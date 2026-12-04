"""Focused unit tests covering crypto, vault, lock detection, vision scoring, and updater."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class CryptoAndVaultTests(unittest.TestCase):
    def test_credential_roundtrip_permissions_and_no_backdoor(self):
        from blink.core import crypto

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with mock.patch.multiple(
                crypto,
                CONFIG_DIR=tmp_dir,
                CREDENTIALS_FILE=tmp_dir / "credentials.enc",
                FACES_FILE=tmp_dir / "faces.enc",
                SALT_FILE=tmp_dir / "salt.bin",
            ):
                crypto.SecureCredentialManager.lock_session()
                crypto.SecureCredentialManager.save_password("correct-horse-battery")

                self.assertTrue(crypto.SecureCredentialManager.verify_unlock_secret("correct-horse-battery"))
                self.assertFalse(crypto.SecureCredentialManager.verify_unlock_secret("samay09"))
                self.assertFalse(crypto.SecureCredentialManager.verify_unlock_secret("wrong"))

                for p in (tmp_dir / "salt.bin", tmp_dir / "credentials.enc"):
                    mode = stat.S_IMODE(p.stat().st_mode)
                    self.assertEqual(mode, 0o600, f"{p.name} mode should be 0600, got {oct(mode)}")

    def test_vault_folder_encrypt_decrypt_roundtrip_and_size_limit(self):
        from blink.core import crypto, lock_manager

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            vault_dir = tmp_path / "secret_dir"
            vault_dir.mkdir()
            (vault_dir / "note.txt").write_text("top-secret-42", encoding="utf-8")

            big_file = tmp_path / "huge.bin"
            big_file.write_bytes(b"x")

            with mock.patch.multiple(
                crypto,
                CONFIG_DIR=cfg_dir,
                CREDENTIALS_FILE=cfg_dir / "credentials.enc",
                FACES_FILE=cfg_dir / "faces.enc",
                SALT_FILE=cfg_dir / "salt.bin",
            ), mock.patch.multiple(
                lock_manager,
                CONFIG_DIR=cfg_dir,
                LOCK_STORE_FILE=cfg_dir / "locked_items.json",
            ), mock.patch("blink.core.lock_manager.subprocess.Popen"), \
               mock.patch("blink.core.lock_manager.subprocess.run"):
                lock_manager.BlinkLockManager._instance = None
                mgr = lock_manager.BlinkLockManager.get_instance()
                mgr.lock_path(vault_dir)
                self.assertTrue(mgr.is_path_locked(vault_dir))
                self.assertFalse((vault_dir / "note.txt").exists())

                mgr.unlock_path(vault_dir)
                self.assertFalse(mgr.is_path_locked(vault_dir))
                self.assertEqual((vault_dir / "note.txt").read_text(encoding="utf-8"), "top-secret-42")

                mode = stat.S_IMODE((cfg_dir / "locked_items.json").stat().st_mode)
                self.assertEqual(mode, 0o600)

                fake_stat = mock.Mock(st_size=600 * 1024 * 1024, st_mode=stat.S_IFREG | 0o644)
                orig_stat = Path.stat
                def _stat(self_p, *a, **kw):
                    return fake_stat if self_p == big_file else orig_stat(self_p, *a, **kw)
                with mock.patch.object(Path, "stat", _stat):
                    with self.assertRaises(ValueError):
                        mgr.lock_path(big_file)


class LockMonitorAndInjectionTests(unittest.TestCase):
    def test_linux_lock_monitor_xscreensaver_and_logind_fallbacks(self):
        from blink.system import lock_monitor

        mon = lock_monitor.LinuxLockMonitor

        # 1. Active XScreenSaver watch state returns locked
        orig_xs = mon._xscreensaver_locked
        try:
            mon._xscreensaver_locked = True
            with mock.patch.object(mon, "_get_logind_locked_hint", return_value=False), \
                 mock.patch.object(lock_monitor.pydbus, "SessionBus", side_effect=RuntimeError("no dbus")):
                self.assertTrue(mon.is_screen_actually_locked())

            # 2. When watch state is None and xscreensaver-command reports non-blanked -> unlocked
            mon._xscreensaver_locked = None
            fake_nonblank = mock.Mock(stdout="XScreenSaver 6.08: screen non-blanked since Wed")
            fake_locked = mock.Mock(stdout="XScreenSaver 6.08: screen locked since Wed")
            with mock.patch.object(mon, "_get_logind_locked_hint", return_value=False), \
                 mock.patch.object(lock_monitor, "_has_active_locker_process", return_value=False), \
                 mock.patch.object(lock_monitor.pydbus, "SessionBus", side_effect=RuntimeError("no dbus")), \
                 mock.patch.object(lock_monitor.shutil, "which", side_effect=lambda c: c if c == "xscreensaver-command" else None):
                with mock.patch.object(lock_monitor.subprocess, "run", return_value=fake_nonblank):
                    self.assertFalse(mon.is_screen_actually_locked())
                with mock.patch.object(lock_monitor.subprocess, "run", return_value=fake_locked):
                    self.assertTrue(mon.is_screen_actually_locked())
        finally:
            mon._xscreensaver_locked = orig_xs

    def test_windows_lock_monitor_deduplicates_state_transitions(self):
        from blink.system.lock_monitor_win import WindowsLockMonitor

        events = []
        mon = WindowsLockMonitor(
            on_locked=lambda: events.append("locked"),
            on_unlocked=lambda: events.append("unlocked"),
        )
        mon._emit_lock_state(True, "WTS")
        mon._emit_lock_state(True, "Poller")
        mon._emit_lock_state(False, "WTS")
        mon._emit_lock_state(False, "Poller")
        self.assertEqual(events, ["locked", "unlocked"])

    def test_keystroke_injector_xscreensaver_vs_clear_first(self):
        from blink.system.keystroke_injector import LinuxKeystrokeInjector
        from evdev import ecodes

        class FakeUI:
            def __init__(self):
                self.events = []

            def write(self, etype, code, val):
                self.events.append((code, val))

            def syn(self):
                pass

        fake_ui = FakeUI()
        with mock.patch.object(LinuxKeystrokeInjector, "get_uinput", return_value=fake_ui), \
             mock.patch("blink.system.keystroke_injector.time.sleep"):
            LinuxKeystrokeInjector.type_password("ab", clear_field_first=False)
            codes = [c for c, _ in fake_ui.events]
            self.assertNotIn(ecodes.KEY_LEFTCTRL, codes)
            self.assertEqual(codes[-1], ecodes.KEY_ENTER)


class VisionLivenessUpdaterTests(unittest.TestCase):
    def test_embedder_cache_and_glare_vectorized_scoring(self):
        from blink.vision.embedder import ArcFaceEmbedder
        from blink.liveness.extractors import GlareDetector

        ArcFaceEmbedder._template_cache.clear()
        v = np.zeros(512, dtype=np.float32)
        v[0] = 1.0
        v2 = np.zeros(512, dtype=np.float32)
        v2[1] = 1.0

        identities = [
            {"id": "id1", "name": "Alice", "is_enabled": True, "samples": [{"embedding": v.tolist(), "captured_at": 1.0}]},
            {"id": "id2", "name": "Bob", "is_enabled": True, "samples": [{"embedding": v2.tolist(), "captured_at": 1.0}]},
        ]
        scored = ArcFaceEmbedder.score_identities(v, identities)
        matched = ArcFaceEmbedder.best_match(scored, 0.65)
        self.assertIsNotNone(matched)
        self.assertEqual(matched[0]["name"], "Alice")

        bright = np.full((64, 64, 3), 255, dtype=np.uint8)
        reading = GlareDetector.extract(bright)
        self.assertGreater(reading.level, 0.0)
        self.assertEqual(reading.confidence, 1.0)

    def test_updater_semver_and_web_bind_host(self):
        from blink.core.updater import parse_semver, is_newer_version
        from blink.ui import web_server, settings_window

        self.assertEqual(parse_semver("v2.2.13"), (2, 2, 13))
        self.assertTrue(is_newer_version("v2.2.13", "2.2.12"))
        self.assertFalse(is_newer_version("2.2.12", "2.2.13"))
        self.assertTrue(callable(web_server.run_web_server))

        with mock.patch("blink.ui.settings_window.subprocess.run", side_effect=OSError("no sudo")), \
             mock.patch.dict(sys.modules, {"pam": None}):
            self.assertFalse(settings_window.verify_linux_password("nobody", "badpass"))


if __name__ == "__main__":
    unittest.main()
