"""
FaceUnlockCoordinator: Connects face recognition, liveness, screen lock monitoring,
notch overlay, and keystroke injection into a unified unlock pipeline.
"""

from __future__ import annotations

import gc
import subprocess
import threading
import time
from typing import Optional, Dict, Any, List

import cv2
import numpy as np

from blink.system.platform_info import IS_WINDOWS

if IS_WINDOWS:
    class WinGLib:
        @staticmethod
        def idle_add(func, *args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception:
                return False
    GLib = WinGLib()
    Gtk = None
    Gdk = None
else:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import GLib, Gtk, Gdk

from blink.core.config import BlinkSettings
from blink.core.crypto import SecureCredentialManager, SecureFaceStore
from blink.liveness.analyzer import LivenessAnalyzer
from blink.liveness.cues import LivenessDecisionKind
from blink.system.keystroke_injector import KeystrokeInjector
from blink.system.lock_monitor import LockMonitor
from blink.ui.notch_overlay import NotchOverlayWindow
from blink.vision.aligner import FaceAligner
from blink.vision.camera import CameraManager
from blink.vision.detector import FaceDetector
from blink.vision.embedder import ArcFaceEmbedder


class FaceUnlockCoordinator:
    def __init__(self, overlay: Optional[NotchOverlayWindow] = None):
        self.settings = BlinkSettings.load()
        self.overlay = overlay or NotchOverlayWindow(on_retry_clicked=self.start_scan_cycle)
        self.overlay.on_retry_clicked = self.start_scan_cycle

        self.camera = CameraManager(device_index=self.settings.camera_index)
        self.detector = FaceDetector()
        self.aligner = FaceAligner()
        self.embedder = ArcFaceEmbedder()

        self.lock_monitor = LockMonitor(
            on_locked=self._handle_locked,
            on_unlocked=self._handle_unlocked,
            on_wake=self._handle_wake,
            on_sleep=self._handle_sleep,
            on_activity=self._handle_lockscreen_activity,
        )

        self.scan_generation = 0
        self._scan_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        self.has_armed_for_current_lock = False
        self.has_auto_retried_for_current_lock = False
        self.status_message = "Idle"
        self.last_outcome: Optional[str] = None
        KeystrokeInjector.warmup()

        from blink.core.lock_manager import BlinkLockManager, AppLockWatcher
        self.lock_manager = BlinkLockManager.get_instance()
        self.app_lock_watcher = AppLockWatcher(coordinator=self, lock_manager=self.lock_manager)

    def ensure_overlay(self) -> NotchOverlayWindow:
        if self.overlay is None or getattr(self.overlay, "_is_dead", False):
            if self.overlay is not None:
                try:
                    self.overlay.clean_close()
                except Exception:
                    pass
            if IS_WINDOWS or threading.current_thread() == threading.main_thread():
                self.overlay = NotchOverlayWindow(on_retry_clicked=self.start_scan_cycle)
            else:
                event = threading.Event()
                def _create():
                    try:
                        self.overlay = NotchOverlayWindow(on_retry_clicked=self.start_scan_cycle)
                    except Exception as e:
                        print(f"[Coordinator] Error creating NotchOverlayWindow: {e}")
                    finally:
                        event.set()
                GLib.idle_add(_create)
                event.wait(timeout=1.5)
        return self.overlay

    def stop_all_active(self) -> None:
        self.cancel_scan()
        if self.overlay and not getattr(self.overlay, "_is_dead", False):
            overlay_to_close = self.overlay
            self.overlay = None
            GLib.idle_add(overlay_to_close.clean_close)

    def start(self) -> None:
        self.lock_monitor.start()
        self.app_lock_watcher.start_watcher()
        print("[Coordinator] FaceUnlockCoordinator and AppLockWatcher started.")

    def stop(self) -> None:
        self.lock_monitor.stop()
        self.app_lock_watcher.stop_watcher()
        self.stop_all_active()

    def authenticate_face(
        self,
        purpose: str = "Blink Lock",
        timeout: float = 2.2,
        keep_overlay_on_fail: bool = False,
    ) -> bool:
        """Synchronously triggers desktop Face ID verification with Dynamic Island card animation.
        Returns True if face matches and liveness passes, False otherwise.
        """
        self.settings = BlinkSettings.load()
        identities = SecureFaceStore.load_identities()
        active_identities = [ident for ident in identities if ident.get("is_enabled", True)]
        if not active_identities:
            print("[Coordinator] No enrolled face profiles to verify against.")
            return False

        self.ensure_overlay()
        if self.overlay:
            self.overlay._is_desktop_preview = True
            if not IS_WINDOWS and GLib is not None:
                GLib.idle_add(self.overlay.begin_scanning)
            elif IS_WINDOWS:
                self.overlay.begin_scanning()

        started = self.camera.start(device_index=self.settings.camera_index)
        if not started:
            print("[Coordinator] Could not start camera.")
            if self.overlay and not keep_overlay_on_fail:
                if not IS_WINDOWS and GLib is not None:
                    GLib.idle_add(self.overlay.finish_failure)
                elif IS_WINDOWS:
                    self.overlay.finish_failure()
            return False

        from blink.liveness.analyzer import LivenessAnalyzer
        from blink.liveness.cues import LivenessDecisionKind
        liveness = LivenessAnalyzer()
        t0 = time.time()
        verified = False
        liveness_confirmed = not self.settings.liveness_checks_enabled

        def _pump_events():
            if threading.current_thread() == threading.main_thread():
                if not IS_WINDOWS and Gtk is not None:
                    while Gtk.events_pending():
                        Gtk.main_iteration_do(False)
                elif IS_WINDOWS and self.overlay and hasattr(self.overlay, "root"):
                    try:
                        self.overlay.root.update_idletasks()
                        self.overlay.root.update()
                    except Exception:
                        pass

        try:
            while (time.time() - t0) < timeout:
                _pump_events()
                res = self.camera.get_latest_frame()
                if res is None:
                    time.sleep(0.015)
                    continue

                _, frame = res
                need_106 = (self.settings.liveness_checks_enabled and self.settings.liveness_mode == "heavy")
                frame_h, frame_w = frame.shape[:2]
                max_dim = 480
                if max(frame_h, frame_w) > max_dim:
                    scale = max_dim / float(max(frame_h, frame_w))
                    det_w, det_h = int(frame_w * scale), int(frame_h * scale)
                    det_frame = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_LINEAR)
                    faces = self.detector.detect_faces(det_frame, compute_106_landmarks=need_106)
                    inv_scale = 1.0 / scale
                    for f in faces:
                        bx, by, bw, bh = f.bbox
                        f.bbox = (int(bx * inv_scale), int(by * inv_scale), int(bw * inv_scale), int(bh * inv_scale))
                        f.landmarks_5pt = np.asarray(f.landmarks_5pt, dtype=np.float32) * inv_scale
                        if f.landmarks_106pt is not None:
                            f.landmarks_106pt = f.landmarks_106pt * inv_scale
                else:
                    faces = self.detector.detect_faces(frame, compute_106_landmarks=need_106)

                if faces:
                    dominant = FaceDetector.select_dominant_face(faces, frame_width=frame.shape[1])
                    if dominant is not None:
                        aligned = self.aligner.align(dominant, frame)
                        if aligned is not None:
                            if self.settings.liveness_checks_enabled:
                                fx, fy, fw, fh = dominant.bbox
                                crop = frame[max(0, fy):min(frame.shape[0], fy + fh), max(0, fx):min(frame.shape[1], fx + fw)]
                                decision = liveness.observe(frame, dominant, crop)
                                if decision.kind == LivenessDecisionKind.CONFIRMED:
                                    liveness_confirmed = True
                                elif decision.kind == LivenessDecisionKind.DENIED:
                                    liveness_confirmed = False

                            emb = self.embedder.compute_embedding(aligned, flip_augment=False)
                            scored = self.embedder.score_identities(emb, active_identities)
                            matched = self.embedder.best_match(scored, self.settings.match_threshold)
                            if matched and liveness_confirmed:
                                verified = True
                                break

                time.sleep(0.015)

            if verified:
                print(f"[Coordinator] Biometric authentication confirmed for '{purpose}'.")
                if self.overlay:
                    if not IS_WINDOWS and GLib is not None:
                        GLib.idle_add(self.overlay.finish_success, 340)
                    elif IS_WINDOWS:
                        self.overlay.finish_success()
                # Release camera asynchronously so app/folder unlocks immediately
                threading.Thread(target=self.camera.stop, daemon=True).start()
                t_end = time.time() + (0.14 if not IS_WINDOWS else 0.50)
                while time.time() < t_end:
                    _pump_events()
                    time.sleep(0.012)
            else:
                print(f"[Coordinator] Biometric authentication failed/timed out for '{purpose}'.")
                if keep_overlay_on_fail and not IS_WINDOWS:
                    # Keep overlay visible so it morphs smoothly into expanded password card
                    threading.Thread(target=self.camera.stop, daemon=True).start()
                    _pump_events()
                else:
                    if self.overlay:
                        if not IS_WINDOWS and GLib is not None:
                            GLib.idle_add(self.overlay.finish_failure)
                        elif IS_WINDOWS:
                            self.overlay.finish_failure()
                    t_end = time.time() + 0.80
                    while time.time() < t_end:
                        _pump_events()
                        time.sleep(0.016)

        finally:
            if not (keep_overlay_on_fail and not verified and not IS_WINDOWS) and not verified:
                self.camera.stop()
            if self.overlay and not (keep_overlay_on_fail and not verified and not IS_WINDOWS):
                if verified and not IS_WINDOWS:
                    # Let finish_success auto-dismiss timer close cleanly while app unminimizes immediately
                    pass
                elif not IS_WINDOWS and GLib is not None:
                    GLib.idle_add(self.overlay.clean_close)
                elif IS_WINDOWS:
                    self.overlay.clean_close()
            _pump_events()

        return verified

    def authenticate_with_fallback(
        self,
        target_name: str = "Protected Item",
        target_icon: Optional[str] = None,
        max_attempts: int = 2
    ) -> bool:
        """
        Attempts Face ID with Top Notch Dynamic Island overlay under the camera.
        On Linux, if Face ID fails or cannot detect a face, smoothly expands the
        pill itself into the password entry card instead of spawning a separate popup.
        """
        print(f"[Coordinator] Biometric authentication requested for '{target_name}' (max face attempts: {max_attempts})...")

        if IS_WINDOWS:
            for attempt in range(1, max_attempts + 1):
                print(f"[Coordinator] Face ID attempt {attempt}/{max_attempts} for '{target_name}'...")
                verified = self.authenticate_face(purpose=target_name, timeout=3.0)
                if verified:
                    return True
                if attempt < max_attempts:
                    time.sleep(0.3)
            from blink.ui.password_dialog import BlinkPasswordDialog
            return BlinkPasswordDialog.prompt(target_name=target_name, target_icon=target_icon)

        # Linux: fast single-session biometric scan -> smooth in-pill password expansion
        scan_timeout = min(2.2, max(1.4, float(self.settings.face_detection_seconds)))
        while True:
            try:
                verified = self.authenticate_face(
                    purpose=target_name,
                    timeout=scan_timeout,
                    keep_overlay_on_fail=True,
                )
            except TypeError:
                verified = self.authenticate_face(target_name, scan_timeout)

            if verified:
                print(f"[Coordinator] Face ID verified for '{target_name}'.")
                return True

            print(f"[Coordinator] Face not detected for '{target_name}'. Expanding notch pill to password entry...")
            overlay = self.ensure_overlay()
            if overlay is not None and hasattr(overlay, "prompt_password"):
                outcome = overlay.prompt_password(
                    reason_text="Unable to detect face",
                    target_name=target_name,
                )
                if outcome == "verified":
                    return True
                elif outcome == "retry_face":
                    continue
                else:
                    return False
            else:
                from blink.ui.password_dialog import BlinkPasswordDialog
                return BlinkPasswordDialog.prompt(target_name=target_name, target_icon=target_icon)

    def _handle_locked(self) -> None:
        self.settings = BlinkSettings.load()
        # Smart security: re-lock all temporary app unlock sessions whenever screen locks
        if hasattr(self, "lock_manager") and self.lock_manager:
            self.lock_manager.revoke_all_app_sessions()
            if not IS_WINDOWS and self.lock_manager.get_auto_relock_on_screen_lock():
                threading.Thread(target=self.lock_manager.relock_recent_items, daemon=True).start()

        if not self.settings.is_face_unlock_enabled:
            print("[Coordinator] Screen locked, but Face Unlock is disabled in settings. Skipping.")
            self.stop_all_active()
            return

        print("[Coordinator] Detected screen locked.")
        KeystrokeInjector.warmup()
        self.has_armed_for_current_lock = False
        self.has_auto_retried_for_current_lock = False
        self.cancel_scan()

        if IS_WINDOWS:
            # On Windows 10/11, the initial lock screen displays the clock / wallpaper curtain.
            # The password / PIN credential prompt does NOT exist or accept input until
            # the user presses Enter (or Space / interacts) to dismiss the clock curtain.
            # Therefore, Blink stays idle on the clock screen and only begins
            # face recognition when the user presses Enter to reveal the credential prompt.
            print("[Coordinator] (Windows) Screen locked on clock wallpaper. Awaiting Enter/Space to scan.")
            return

        self._wake_screensaver_dialog()

        if "on_lock" in self.settings.unlock_triggers:
            self.arm_and_scan(auto_scan=True)
        else:
            self.arm_and_scan(auto_scan=False)

    def _handle_unlocked(self) -> None:
        print("[Coordinator] Detected screen unlocked.")
        self.has_armed_for_current_lock = False
        self.has_auto_retried_for_current_lock = False
        self.cancel_scan()
        if self.overlay and not getattr(self.overlay, "_is_dead", False):
            overlay_to_dismiss = self.overlay
            self.overlay = None
            GLib.idle_add(overlay_to_dismiss.dismiss_and_close)

    def _handle_wake(self) -> None:
        self.settings = BlinkSettings.load()
        if not self.settings.is_face_unlock_enabled:
            self.stop_all_active()
            return

        print("[Coordinator] Detected display wake.")
        if self.camera.is_running:
            print("[Coordinator] Camera already running on wake; continuing scan.")
            return

        self.has_armed_for_current_lock = False

        if IS_WINDOWS:
            print("[Coordinator] (Windows) Wake detected. Awaiting Enter/Space on lockscreen to scan.")
            return

        self._wake_screensaver_dialog()

        if "on_wake" in self.settings.unlock_triggers:
            self.arm_and_scan(auto_scan=True)
        else:
            self.arm_and_scan(auto_scan=False)

    def _wake_screensaver_dialog(self) -> None:
        """Simulates activity on lockscreen to wake and focus the password prompt."""
        if IS_WINDOWS:
            try:
                from blink.system.keystroke_injector_win import WindowsKeystrokeInjector
                WindowsKeystrokeInjector.wake_lockscreen()
            except Exception:
                pass
            return

        try:
            import pydbus
            bus = pydbus.SessionBus()
            for service, path in [
                ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver"),
                ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
                ("org.xfce.ScreenSaver", "/org/xfce/ScreenSaver"),
                ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
                ("org.mate.ScreenSaver", "/org/mate/ScreenSaver"),
            ]:
                try:
                    obj = bus.get(service, path)
                    if hasattr(obj, "SimulateUserActivity"):
                        obj.SimulateUserActivity()
                        break
                except Exception:
                    continue
        except Exception:
            pass
        KeystrokeInjector.wake_screen()

    def _handle_sleep(self) -> None:
        self.cancel_scan()

    def _handle_lockscreen_activity(self) -> None:
        """Called when user activity (Windows key/Enter/Space/mouse) is detected on an already locked screen."""
        self.settings = BlinkSettings.load()
        if not self.settings.is_face_unlock_enabled:
            return
        if not LockMonitor.is_screen_actually_locked():
            return
        if self.camera.is_running:
            return
        if not IS_WINDOWS and (
            "on_windows_key" not in self.settings.unlock_triggers
            and "on_space" not in self.settings.unlock_triggers
            and "on_activity" not in self.settings.unlock_triggers
        ):
            print("[Coordinator] Lockscreen activity detected, but Windows key/space trigger is disabled. Ignoring.")
            return

        print("[Coordinator] Detected Windows key / user activity on locked screen. Initiating scan cycle...")
        # Reset armed and retry state so pressing Windows key will ALWAYS wake up and scan,
        # even if previous scan cycles already timed out or failed.
        self.has_armed_for_current_lock = False
        self.has_auto_retried_for_current_lock = False
        self.cancel_scan()

        if IS_WINDOWS:
            # Allow 150ms for Windows lockscreen curtain transition to expose password field
            time.sleep(0.15)
        else:
            self._wake_screensaver_dialog()

        self.arm_and_scan(auto_scan=True)

    def arm_and_scan(self, auto_scan: bool = True) -> None:
        self.settings = BlinkSettings.load()
        if not self.settings.is_face_unlock_enabled:
            return

        if not SecureCredentialManager.has_stored_password():
            self.status_message = "No stored password."
            print("[Coordinator] Screen locked, but no password is stored.")
            return

        identities = SecureFaceStore.load_identities()
        active_identities = [ident for ident in identities if ident.get("is_enabled", True)]
        if not active_identities:
            self.status_message = "No enrolled face identities."
            print("[Coordinator] Screen locked, but no faces are enrolled.")
            return

        self.has_armed_for_current_lock = True
        if auto_scan:
            self.start_scan_cycle()

    def cancel_scan(self) -> None:
        with self._lock:
            self.scan_generation += 1
        self.camera.stop()

    def start_scan_cycle(self, force: bool = False) -> None:
        self.settings = BlinkSettings.load()
        if not force and not self.settings.is_face_unlock_enabled:
            return

        with self._lock:
            self.scan_generation += 1
            gen = self.scan_generation

        self._scan_thread = threading.Thread(
            target=self._run_scan_cycle,
            args=(gen, force),
            daemon=True,
            name=f"BlinkScanCycle-{gen}"
        )
        self._scan_thread.start()

    def test_scan(self) -> None:
        """Demonstration test scan executed on desktop without locking screen."""
        self.start_scan_cycle(force=True)

    def _run_scan_cycle(self, generation: int, force: bool = False) -> None:
        if not force and not LockMonitor.is_screen_actually_locked():
            return

        self.settings = BlinkSettings.load()
        if not force and not self.settings.is_face_unlock_enabled:
            return

        print(f"[Coordinator] Starting scan cycle (generation {generation}, force={force}, camera={self.settings.camera_index})...")

        # 1. Start the camera FIRST
        started = self.camera.start(device_index=self.settings.camera_index)
        if not started:
            for attempt in range(2):
                time.sleep(0.2)
                if self.camera.start(device_index=self.settings.camera_index):
                    started = True
                    break

        if not started:
            self.status_message = "Camera unavailable."
            print("[Coordinator] Camera unavailable.")
            if self.settings.show_unlock_animation:
                self.ensure_overlay()
                if force and self.overlay:
                    self.overlay._is_desktop_preview = True
                if self.overlay:
                    GLib.idle_add(self.overlay.finish_failure, "Camera unavailable", "Face ID")
            return

        # 2. WAIT UNTIL CAMERA IS READY AND ACTUALLY CAPTURING FRAMES!
        camera_ready = self.camera.wait_until_ready(timeout=2.0)
        if not camera_ready:
            print("[Coordinator] Camera timed out waiting for initial frame.")
            self.camera.stop()
            if self.settings.show_unlock_animation:
                self.ensure_overlay()
                if force and self.overlay:
                    self.overlay._is_desktop_preview = True
                if self.overlay:
                    GLib.idle_add(self.overlay.finish_failure, "Camera timeout", "Face ID")
            return

        # 3. Check generation: Did another scan or unlock interrupt us while waiting for camera?
        with self._lock:
            if generation != self.scan_generation:
                self.camera.stop()
                return

        # 4. NOW AND ONLY NOW: The camera is 100% active and seeing frames!
        # Pop out the overlay card with fluid spring animation!
        if self.settings.show_unlock_animation:
            self.ensure_overlay()
            if force and self.overlay:
                self.overlay._is_desktop_preview = True
            elif not IS_WINDOWS and self.overlay:
                ss_xid = NotchOverlayWindow.find_screensaver_window_xid()
                if ss_xid:
                    GLib.idle_add(self.overlay.attach_to_screensaver, ss_xid, False)
            if self.overlay:
                GLib.idle_add(self.overlay.begin_scanning)

        liveness = LivenessAnalyzer(
            mode=self.settings.liveness_mode,
            window_seconds=2.0
        )
        identities = SecureFaceStore.load_identities()
        active_identities = [ident for ident in identities if ident.get("is_enabled", True)]

        if not active_identities:
            self.status_message = "No enrolled face identities."
            print("[Coordinator] No active enrolled identities found.")
            self.camera.stop()
            if self.overlay:
                GLib.idle_add(self.overlay.finish_failure, "No face enrolled", "Face ID")
            return

        cycle_start_time = time.time()
        deadline = cycle_start_time + float(self.settings.face_detection_seconds)
        last_processed_frame_id = -1
        prev_bbox = None
        has_seen_any_face = False
        wrong_face_started_at = None
        wrong_face_grace_seconds = 3.0
        liveness_confirmed = not self.settings.liveness_checks_enabled
        low_light_frame_count = 0
        spoof_first_seen = None

        scan_outcome = "no_resolution"
        consecutive_unlocked_checks = 0

        while time.time() < deadline:
            with self._lock:
                if generation != self.scan_generation:
                    self.camera.stop()
                    return

            if not force and not LockMonitor.is_screen_actually_locked():
                consecutive_unlocked_checks += 1
                if consecutive_unlocked_checks >= 3:
                    scan_outcome = "cancelled"
                    break
            else:
                consecutive_unlocked_checks = 0

            latest = self.camera.get_latest_frame()
            if latest is None or latest[0] == last_processed_frame_id:
                time.sleep(0.015)
                continue

            frame_id, frame_bgr = latest
            last_processed_frame_id = frame_id

            # 1. Low-Light Detection (ambient brightness threshold)
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            brightness = float(np.mean(gray))
            if brightness < 26.0:
                low_light_frame_count += 1
                if low_light_frame_count >= 5:
                    print(f"[Coordinator] Ambient light too low (level: {brightness:.1f} < 26.0).")
                    scan_outcome = "low_light"
                    break
            else:
                low_light_frame_count = 0

            # 2. Fast Face Detection (downscaled 480p max for ~3ms inference)
            frame_h, frame_w = frame_bgr.shape[:2]
            max_dim = 480
            need_106 = (self.settings.liveness_checks_enabled and self.settings.liveness_mode == "heavy")
            if max(frame_h, frame_w) > max_dim:
                scale = max_dim / float(max(frame_h, frame_w))
                det_w, det_h = int(frame_w * scale), int(frame_h * scale)
                det_frame = cv2.resize(frame_bgr, (det_w, det_h), interpolation=cv2.INTER_LINEAR)
                faces = self.detector.detect_faces(det_frame, compute_106_landmarks=need_106)
                inv_scale = 1.0 / scale
                for f in faces:
                    bx, by, bw, bh = f.bbox
                    f.bbox = (int(bx * inv_scale), int(by * inv_scale), int(bw * inv_scale), int(bh * inv_scale))
                    f.landmarks_5pt = np.asarray(f.landmarks_5pt, dtype=np.float32) * inv_scale
                    if f.landmarks_106pt is not None:
                        f.landmarks_106pt = f.landmarks_106pt * inv_scale
            else:
                faces = self.detector.detect_faces(frame_bgr, compute_106_landmarks=need_106)

            dominant = FaceDetector.select_dominant_face(
                faces,
                frame_width=frame_w,
                previous_bbox=prev_bbox,
                min_width_fraction=0.03
            )

            if dominant is None:
                wrong_face_started_at = None
                prev_bbox = None
                # Smart 3.5-second timeout: If no face has been seen within 3.5 seconds, go to sleep
                if not has_seen_any_face and (time.time() - cycle_start_time) >= 3.5:
                    print("[Coordinator] No face detected within 3.5s window. Going to sleep.")
                    scan_outcome = "no_face_timeout"
                    break
                time.sleep(0.02)
                continue
            else:
                has_seen_any_face = True

            prev_bbox = dominant.bbox
            aligned_face = self.aligner.align(dominant, frame_bgr)
            if aligned_face is None:
                continue

            # Extract face crop for glare check
            x, y, w, h = dominant.bbox
            x1, y1 = max(0, x), max(0, y)
            x2, y2 = min(frame_w, x + w), min(frame_h, y + h)
            face_crop = frame_bgr[y1:y2, x1:x2] if (x2 > x1 and y2 > y1) else None

            # Report live scan progress to Dynamic Island
            scan_duration = float(self.settings.face_detection_seconds)
            progress = min(0.95, (scan_duration - max(0.0, deadline - time.time())) / max(scan_duration, 1.0))
            if self.overlay:
                status_msg = "Verifying identity…" if liveness_confirmed else "Scanning your face…"
                GLib.idle_add(self.overlay.set_progress, progress, status_msg)

            # Liveness evaluation
            if self.settings.liveness_checks_enabled:
                decision = liveness.observe(frame_bgr, dominant, face_crop)
                if decision.kind == LivenessDecisionKind.DENIED:
                    # Do not abort immediately on a single transient glitch;
                    # require sustained spoofing for > 1.5 seconds
                    if spoof_first_seen is None:
                        spoof_first_seen = time.time()
                    elif (time.time() - spoof_first_seen) >= 1.5:
                        print(f"[Coordinator] Sustained liveness DENIED: {decision.reason}")
                        scan_outcome = "spoof_suspected"
                        break
                    liveness_confirmed = False
                elif decision.kind == LivenessDecisionKind.CONFIRMED:
                    spoof_first_seen = None
                    liveness_confirmed = True

            # Recognition match scoring
            emb = self.embedder.compute_embedding(aligned_face, flip_augment=False)
            scored = self.embedder.score_identities(emb, active_identities)
            matched = self.embedder.best_match(scored, self.settings.match_threshold)

            if matched:
                wrong_face_started_at = None
                top_identity, centroid_sim, max_sim = matched
                if liveness_confirmed:
                    # Match + Liveness Verified!
                    print(f"[Coordinator] Match confirmed: {top_identity['name']} (sim {centroid_sim:.3f}). Unlocking...")
                    self.status_message = f"Matched {top_identity['name']}"
                    self.last_outcome = f"Matched {top_identity['name']} at {centroid_sim:.3f}"

                    # Trigger unlock animation on overlay card
                    if self.settings.show_unlock_animation and self.overlay and not getattr(self.overlay, "_is_dead", False):
                        GLib.idle_add(self.overlay.finish_success)

                    # Allow the unlock animation to pop up and visibly unlatch (~0.50s)
                    time.sleep(0.50)

                    # Instantly type password the microsecond after the unlock animation blossoms
                    if LockMonitor.is_screen_actually_locked():
                        password = SecureCredentialManager.read_password()
                        if password:
                            # Ensure GNOME/XFCE curtain has revealed & focused the password entry
                            KeystrokeInjector.wake_screen()
                            time.sleep(0.18)
                            KeystrokeInjector.type_password(password)
                    elif force:
                        # For desktop preview test-scan, allow user to admire the completed animation
                        time.sleep(0.70)

                    scan_outcome = "matched"
                    break
            else:
                if wrong_face_started_at is None:
                    wrong_face_started_at = time.time()
                elif (time.time() - wrong_face_started_at) >= wrong_face_grace_seconds:
                    scan_outcome = "consistently_wrong_face"
                    break

            time.sleep(0.015)

        self.camera.stop()
        gc.collect()

        with self._lock:
            if generation != self.scan_generation:
                return

        # Resolve outcome in UI
        if self.settings.show_unlock_animation and self.overlay and not getattr(self.overlay, "_is_dead", False):
            if scan_outcome == "matched":
                pass  # finish_success was triggered immediately upon match
            elif scan_outcome == "low_light":
                GLib.idle_add(self.overlay.finish_failure, "Enter Password", "Low Light", 2200)
            elif scan_outcome == "no_face_timeout":
                GLib.idle_add(self.overlay.finish_failure, "Enter Password", "No Face Detected", 2000)
            elif scan_outcome == "spoof_suspected":
                GLib.idle_add(self.overlay.finish_failure, "Enter Password", "Spoof Rejected", 2000)
            elif scan_outcome == "consistently_wrong_face":
                GLib.idle_add(self.overlay.finish_failure, "Enter Password", "Face Not Recognized", 2000)
            elif scan_outcome == "no_resolution":
                GLib.idle_add(self.overlay.finish_failure, "Enter Password", "No Face Detected", 2000)

        # If scan ended without finding a face or due to light, allow future user activity on lockscreen to arm again
        if scan_outcome in ("no_face_timeout", "low_light", "no_resolution"):
            self.has_armed_for_current_lock = False

        if scan_outcome in ("spoof_suspected", "consistently_wrong_face"):
            self._schedule_auto_retry()

        if force and self.overlay and not getattr(self.overlay, "_is_dead", False):
            time.sleep(0.5)
            GLib.idle_add(self.overlay.clean_close)

    def _schedule_auto_retry(self) -> None:
        self.settings = BlinkSettings.load()
        if not self.settings.is_face_unlock_enabled:
            return
        if self.settings.auto_retry_once and not self.has_auto_retried_for_current_lock:
            self.has_auto_retried_for_current_lock = True
            time.sleep(1.5)
            if LockMonitor.is_screen_actually_locked():
                self.start_scan_cycle()
