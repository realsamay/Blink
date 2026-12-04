"""
Cross-distribution Linux Screen Lock and Wake Monitor via D-Bus, X11 idle detection, and systemd-logind.
Supports Linux Mint (Cinnamon), Ubuntu (GNOME X11/Wayland), Kali Linux (XFCE/xfce4-screensaver/light-locker),
Lubuntu (LXQt/XScreenSaver), KDE Plasma, MATE, Wayland lockers, and systemd-logind sleep/wake sessions.
"""

from __future__ import annotations

import ctypes
import glob
import os
import shutil
import subprocess
import threading
import time
from typing import Callable, Dict, Optional, Tuple, List

from blink.system.platform_info import IS_WINDOWS


_SCREEN_LOCKER_PROCS: Tuple[str, ...] = (
    "xscreensaver-auth",
    "i3lock",
    "slock",
    "swaylock",
    "waylock",
    "xlock",
)


def is_wayland_session() -> bool:
    return (
        os.environ.get("XDG_SESSION_TYPE", "").strip().lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY", "").strip())
    )


def resolve_x11_env() -> Dict[str, str]:
    """Ensures DISPLAY and XAUTHORITY (including SDDM /tmp/xauth_*) are available for X11 tools."""
    env = os.environ.copy()
    uid = os.getuid()

    if not env.get("DISPLAY"):
        # Check systemd --user environment first, then X11 sockets
        if shutil.which("systemctl"):
            try:
                res = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=0.3)
                for line in res.stdout.splitlines():
                    if line.startswith(("DISPLAY=", "XAUTHORITY=", "WAYLAND_DISPLAY=", "XDG_SESSION_TYPE=")):
                        k, v = line.split("=", 1)
                        if v and not env.get(k):
                            env[k] = v
                            os.environ[k] = v
            except Exception:
                pass
        if not env.get("DISPLAY"):
            sockets = sorted(glob.glob("/tmp/.X11-unix/X*"))
            if sockets:
                disp_num = sockets[0].rsplit("X", 1)[-1]
                if disp_num.isdigit():
                    env["DISPLAY"] = f":{disp_num}"
                    os.environ["DISPLAY"] = env["DISPLAY"]

    xauth = env.get("XAUTHORITY", "")
    if not xauth or not os.path.exists(xauth):
        candidates = (
            [f"/run/user/{uid}/gdm/Xauthority"]
            + sorted(glob.glob(f"/run/user/{uid}/xauth_*"))
            + sorted(glob.glob("/tmp/xauth_*"))
            + [os.path.expanduser("~/.Xauthority")]
        )
        for cand in candidates:
            try:
                if os.path.isfile(cand) and os.stat(cand).st_uid == uid:
                    env["XAUTHORITY"] = cand
                    os.environ["XAUTHORITY"] = cand
                    break
            except OSError:
                continue
    return env


def _has_active_locker_process() -> bool:
    """Checks /proc/<pid>/comm in pure Python (~1ms) for standalone locker binaries."""
    uid = os.getuid()
    try:
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                if entry.stat().st_uid != uid:
                    continue
                with open(f"{entry.path}/comm", "r", encoding="utf-8", errors="ignore") as f:
                    if f.read().strip() in _SCREEN_LOCKER_PROCS:
                        return True
            except OSError:
                continue
    except OSError:
        pass
    return False


if IS_WINDOWS:
    from blink.system.lock_monitor_win import (
        WindowsLockMonitor as LockMonitor,
        get_system_idle_ms,
    )
else:
    import pydbus
    from gi.repository import GLib

    SCREENSAVER_SERVICES: List[Tuple[str, str]] = [
        ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver"),
        ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
        ("org.xfce.ScreenSaver", "/org/xfce/ScreenSaver"),
        ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
        ("org.freedesktop.ScreenSaver", "/ScreenSaver"),
        ("org.kde.screensaver", "/ScreenSaver"),
        ("org.mate.ScreenSaver", "/org/mate/ScreenSaver"),
    ]

    SCREENSAVER_INTERFACES: Tuple[str, ...] = (
        "org.cinnamon.ScreenSaver",
        "org.gnome.ScreenSaver",
        "org.xfce.ScreenSaver",
        "org.freedesktop.ScreenSaver",
        "org.mate.ScreenSaver",
        "org.kde.screensaver",
    )

    class XScreenSaverInfo(ctypes.Structure):
        _fields_ = [
            ("window", ctypes.c_ulong),
            ("state", ctypes.c_int),
            ("kind", ctypes.c_int),
            ("til_or_since", ctypes.c_ulong),
            ("idle", ctypes.c_ulong),
            ("eventMask", ctypes.c_ulong),
        ]

    try:
        _x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
        _xss = ctypes.cdll.LoadLibrary("libXss.so.1")
        _x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        _x11.XOpenDisplay.restype = ctypes.c_void_p
        _x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        _x11.XDefaultRootWindow.restype = ctypes.c_ulong
        _xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
        resolve_x11_env()
        _x11_dpy = _x11.XOpenDisplay(None)
        _x11_root = _x11.XDefaultRootWindow(_x11_dpy) if _x11_dpy else None
    except Exception:
        _x11 = None
        _xss = None
        _x11_dpy = None
        _x11_root = None

    def _ensure_x11_display() -> bool:
        global _x11_dpy, _x11_root
        if _x11_dpy:
            return True
        if not _x11 or is_wayland_session():
            return False
        resolve_x11_env()
        try:
            _x11_dpy = _x11.XOpenDisplay(None)
            _x11_root = _x11.XDefaultRootWindow(_x11_dpy) if _x11_dpy else None
            return bool(_x11_dpy)
        except Exception:
            return False

    def get_system_idle_ms() -> int:
        """Returns user idle time in milliseconds via XScreenSaverQueryInfo (<0.01ms on X11)."""
        if not _xss or not _ensure_x11_display() or not _x11_root:
            return 0
        try:
            info = XScreenSaverInfo()
            _xss.XScreenSaverQueryInfo(_x11_dpy, _x11_root, ctypes.byref(info))
            return int(info.idle)
        except Exception:
            return 0


class LinuxLockMonitor:
    _lock = threading.Lock()
    _cached_session_bus = None
    _cached_system_bus = None
    _cached_session_path: Optional[str] = None
    _xscreensaver_locked: Optional[bool] = None

    def __init__(
        self,
        on_locked: Optional[Callable[[], None]] = None,
        on_unlocked: Optional[Callable[[], None]] = None,
        on_wake: Optional[Callable[[], None]] = None,
        on_sleep: Optional[Callable[[], None]] = None,
        on_activity: Optional[Callable[[], None]] = None,
    ):
        self.on_locked = on_locked
        self.on_unlocked = on_unlocked
        self.on_wake = on_wake
        self.on_sleep = on_sleep
        self.on_activity = on_activity

        self.is_screen_locked: bool = False
        self.is_sleeping: bool = False
        self._loop: Optional[GLib.MainLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._watch_thread: Optional[threading.Thread] = None
        self._watch_proc: Optional[subprocess.Popen] = None
        self._running = False
        self._subscriptions = []

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.is_screen_locked = self.is_screen_actually_locked()

        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="BlinkLockMonitor")
        self._thread.start()

        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True, name="BlinkLockPoller")
        self._poll_thread.start()

        if not is_wayland_session() and shutil.which("xscreensaver-command"):
            self._watch_thread = threading.Thread(target=self._watch_xscreensaver, daemon=True, name="BlinkXScreenSaverWatch")
            self._watch_thread.start()

    def stop(self) -> None:
        self._running = False
        if self._watch_proc and self._watch_proc.poll() is None:
            try:
                self._watch_proc.terminate()
            except Exception:
                pass
        if self._loop and self._loop.is_running():
            self._loop.quit()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=0.5)
        if self._watch_thread and self._watch_thread.is_alive():
            self._watch_thread.join(timeout=0.5)

    @classmethod
    def _resolve_active_session_path(cls, sys_bus) -> Optional[str]:
        """Resolves the user's graphical logind session path cleanly even inside systemd --user."""
        target_uid = os.getuid()
        best_path: Optional[str] = None
        try:
            mgr = sys_bus.get("org.freedesktop.login1", "/org/freedesktop/login1")
            sessions = mgr.ListSessions()
            env_sid = os.environ.get("XDG_SESSION_ID", "").strip()
            for sid, uid, _user, seat, obj_path in sessions:
                if uid != target_uid:
                    continue
                if env_sid and sid == env_sid:
                    return str(obj_path)
                try:
                    sess_obj = sys_bus.get("org.freedesktop.login1", str(obj_path))
                    s_type = getattr(sess_obj, "Type", "")
                    s_class = getattr(sess_obj, "Class", "")
                    s_active = bool(getattr(sess_obj, "Active", False))
                    if s_class == "user" and s_type in ("x11", "wayland", "mir"):
                        if s_active or seat:
                            return str(obj_path)
                        best_path = str(obj_path)
                except Exception:
                    if seat:
                        best_path = str(obj_path)
        except Exception:
            pass
        return best_path

    @classmethod
    def _get_logind_locked_hint(cls) -> Optional[bool]:
        """Checks systemd-logind LockedHint via D-Bus (<1ms) without failing on 'self' in systemd --user."""
        try:
            if cls._cached_system_bus is None:
                cls._cached_system_bus = pydbus.SystemBus()
            if cls._cached_session_path is None:
                cls._cached_session_path = cls._resolve_active_session_path(cls._cached_system_bus)
            if cls._cached_session_path:
                sess = cls._cached_system_bus.get("org.freedesktop.login1", cls._cached_session_path)
                return bool(sess.LockedHint)
        except Exception:
            cls._cached_system_bus = None
            cls._cached_session_path = None

        # Subprocess fallback resolving XDG_SESSION_ID first (avoid 'self' inside user service)
        sid = os.environ.get("XDG_SESSION_ID", "").strip()
        if not sid and shutil.which("loginctl"):
            try:
                uid_str = str(os.getuid())
                res_ls = subprocess.run(
                    ["loginctl", "list-sessions", "--no-legend"],
                    capture_output=True,
                    text=True,
                    timeout=0.25,
                )
                for line in res_ls.stdout.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == uid_str:
                        sid = parts[0]
                        break
            except Exception:
                pass
        if sid and shutil.which("loginctl"):
            try:
                res = subprocess.run(
                    ["loginctl", "show-session", sid, "-p", "LockedHint"],
                    capture_output=True,
                    text=True,
                    timeout=0.2,
                )
                if "LockedHint=yes" in res.stdout:
                    return True
                if "LockedHint=no" in res.stdout:
                    return False
            except Exception:
                pass
        return None

    @classmethod
    def is_xscreensaver_locked(cls) -> bool:
        """Returns True if XScreenSaver is currently locking the screen."""
        if cls._xscreensaver_locked is True:
            return True
        if shutil.which("xscreensaver-command"):
            try:
                res = subprocess.run(
                    ["xscreensaver-command", "-time"],
                    env=resolve_x11_env(),
                    capture_output=True,
                    text=True,
                    timeout=0.25,
                )
                if "screen locked" in (res.stdout or "").lower():
                    return True
            except Exception:
                pass
        return False

    @classmethod
    def is_screen_actually_locked(cls) -> bool:
        """Authoritatively checks screen lock state across Cinnamon, GNOME, XFCE, light-locker, XScreenSaver, KDE & logind."""
        with cls._lock:
            # 1. Fast D-Bus screensaver queries: return True immediately if ANY active screensaver reports locked.
            # If one returns False, keep checking remaining services & logind (e.g. Kali light-locker!).
            try:
                if cls._cached_session_bus is None:
                    cls._cached_session_bus = pydbus.SessionBus()
                for service, path in SCREENSAVER_SERVICES:
                    try:
                        obj = cls._cached_session_bus.get(service, path)
                        if hasattr(obj, "GetActive") and bool(obj.GetActive()):
                            return True
                    except Exception:
                        continue
            except Exception:
                cls._cached_session_bus = None

            # 2. Check systemd-logind LockedHint (covers GNOME Shield, light-locker VT switches, Sway/Wayland)
            logind_locked = cls._get_logind_locked_hint()
            if logind_locked is True:
                return True

        # 3. Live XScreenSaver watch state + process checks + CLI fallbacks
        if cls._xscreensaver_locked is True or _has_active_locker_process():
            return True

        x11_env = resolve_x11_env()
        for cmd, active_marker in [
            (["cinnamon-screensaver-command", "-q"], "the screensaver is active"),
            (["xfce4-screensaver-command", "-q"], "the screensaver is active"),
            (["xscreensaver-command", "-time"], "screen locked"),
        ]:
            if shutil.which(cmd[0]):
                try:
                    res = subprocess.run(cmd, env=x11_env, capture_output=True, text=True, timeout=0.25)
                    if active_marker in (res.stdout or "").lower():
                        return True
                except Exception:
                    pass

        return False

    def _watch_xscreensaver(self) -> None:
        """Streams instant LOCK/UNBLANK events from XScreenSaver (Lubuntu/LXQt)."""
        while self._running:
            proc: Optional[subprocess.Popen] = None
            try:
                proc = subprocess.Popen(
                    ["xscreensaver-command", "-watch"],
                    env=resolve_x11_env(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                self._watch_proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    if not self._running:
                        break
                    token = line.strip().split(None, 1)[0].upper() if line.strip() else ""
                    if token == "LOCK":
                        LinuxLockMonitor._xscreensaver_locked = True
                        self._on_screensaver_active_changed(True)
                    elif token == "UNBLANK":
                        LinuxLockMonitor._xscreensaver_locked = False
                        self._on_screensaver_active_changed(False)
            except Exception:
                pass
            finally:
                self._watch_proc = None
                if proc and proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            if self._running:
                time.sleep(3.0)

    def _poll_loop(self) -> None:
        """Background watchdog tracking screen lock state and Super/idle wakeups."""
        was_idle_while_locked = False
        win_key_was_down = False
        wayland = is_wayland_session()

        while self._running:
            time.sleep(0.08 if self.is_screen_locked else 0.35)
            try:
                locked = self.is_screen_actually_locked()
                if locked != self.is_screen_locked:
                    self._on_screensaver_active_changed(locked)
                    was_idle_while_locked = False
                    win_key_was_down = False

                if self.is_screen_locked and not wayland and _ensure_x11_display() and _x11 and _x11_dpy:
                    # 1. Windows (Super) or Space key instant wake-up via XQueryKeymap (<0.01ms on X11)
                    keymap = (ctypes.c_char * 32)()
                    _x11.XQueryKeymap(_x11_dpy, keymap)
                    super_l = bool(keymap.raw[133 // 8] & (1 << (133 % 8)))
                    super_r = bool(keymap.raw[134 // 8] & (1 << (134 % 8)))
                    win_pressed = super_l or super_r
                    if win_pressed and not win_key_was_down:
                        win_key_was_down = True
                        print("[LockMonitor] Windows / Super key pressed on lockscreen! Waking Face ID...")
                        if self.on_activity:
                            self.on_activity()
                    elif not win_pressed:
                        win_key_was_down = False

                    # 2. General mouse/keyboard idle reset on X11
                    idle_ms = get_system_idle_ms()
                    if idle_ms > 2500:
                        was_idle_while_locked = True
                    elif was_idle_while_locked and idle_ms < 600:
                        was_idle_while_locked = False
                        print("[LockMonitor] User activity detected on lockscreen (mouse/keyboard wake).")
                        if self.on_activity:
                            self.on_activity()
            except Exception:
                pass

    def _run_loop(self) -> None:
        try:
            session_bus = pydbus.SessionBus()
        except Exception as e:
            print(f"[LockMonitor] SessionBus connection failed: {e}")
            session_bus = None

        try:
            system_bus = pydbus.SystemBus()
        except Exception as e:
            print(f"[LockMonitor] SystemBus connection failed: {e}")
            system_bus = None

        # 1. Listen for Screensaver ActiveChanged across Cinnamon, GNOME, XFCE, MATE, KDE, FreeDesktop
        if session_bus is not None:
            def handle_active_changed(*args):
                try:
                    active = None
                    if len(args) > 4 and isinstance(args[4], (list, tuple)) and len(args[4]) > 0:
                        active = bool(args[4][0])
                    elif len(args) > 0 and isinstance(args[0], bool):
                        active = args[0]

                    if active is not None:
                        self._on_screensaver_active_changed(active)
                    else:
                        confirmed = self.is_screen_actually_locked()
                        self._on_screensaver_active_changed(confirmed)
                except Exception:
                    pass

            for iface in SCREENSAVER_INTERFACES:
                try:
                    sub = session_bus.subscribe(
                        interface=iface,
                        signal="ActiveChanged",
                        signal_fired=handle_active_changed,
                    )
                    self._subscriptions.append(sub)
                except Exception:
                    pass

        # 2. Listen for systemd PrepareForSleep AND active session Lock/Unlock/LockedHint/IdleHint
        if system_bus is not None:
            try:
                def handle_sleep(sleeping: bool):
                    if sleeping:
                        self.is_sleeping = True
                        print("[LockMonitor] System preparing for sleep.")
                        if self.on_sleep:
                            self.on_sleep()
                    else:
                        self.is_sleeping = False
                        print("[LockMonitor] System woke from sleep.")
                        time.sleep(0.3)
                        if self.on_wake:
                            self.on_wake()

                sub_sleep = system_bus.subscribe(
                    sender="org.freedesktop.login1",
                    signal="PrepareForSleep",
                    signal_fired=lambda *args: handle_sleep(bool(args[4][0])),
                )
                self._subscriptions.append(sub_sleep)
            except Exception as e:
                print(f"[LockMonitor] Failed to subscribe to PrepareForSleep: {e}")

            try:
                sess_path = self._resolve_active_session_path(system_bus)
                if sess_path:
                    def _on_sess_props(*args):
                        try:
                            if len(args) > 4 and isinstance(args[4], (list, tuple)) and len(args[4]) >= 2:
                                changed = args[4][1]
                                if isinstance(changed, dict):
                                    if "LockedHint" in changed:
                                        self._on_screensaver_active_changed(bool(changed["LockedHint"]))
                                    if "IdleHint" in changed and not bool(changed["IdleHint"]) and self.is_screen_locked:
                                        print("[LockMonitor] logind session became active while locked; waking Face ID...")
                                        if self.on_activity:
                                            self.on_activity()
                        except Exception:
                            pass

                    self._subscriptions.append(
                        system_bus.subscribe(
                            sender="org.freedesktop.login1",
                            object=sess_path,
                            iface="org.freedesktop.DBus.Properties",
                            signal="PropertiesChanged",
                            signal_fired=_on_sess_props,
                        )
                    )
                    self._subscriptions.append(
                        system_bus.subscribe(
                            sender="org.freedesktop.login1",
                            object=sess_path,
                            iface="org.freedesktop.login1.Session",
                            signal="Lock",
                            signal_fired=lambda *args: self._on_screensaver_active_changed(True),
                        )
                    )
                    self._subscriptions.append(
                        system_bus.subscribe(
                            sender="org.freedesktop.login1",
                            object=sess_path,
                            iface="org.freedesktop.login1.Session",
                            signal="Unlock",
                            signal_fired=lambda *args: self._on_screensaver_active_changed(False),
                        )
                    )
            except Exception as e:
                print(f"[LockMonitor] Session lock signal setup notice: {e}")

        self._loop = GLib.MainLoop()
        try:
            self._loop.run()
        except Exception as e:
            print(f"[LockMonitor] MainLoop terminated: {e}")

    def _on_screensaver_active_changed(self, active: bool) -> None:
        if self.is_screen_locked == active:
            return
        self.is_screen_locked = active
        if active:
            print("[LockMonitor] Screen locked.")
            if self.on_locked:
                self.on_locked()
        else:
            print("[LockMonitor] Screen unlocked.")
            if self.on_unlocked:
                self.on_unlocked()


if not IS_WINDOWS:
    LockMonitor = LinuxLockMonitor
