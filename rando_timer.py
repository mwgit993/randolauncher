#!/usr/bin/env python3
"""Transparent always-on-top SNES Randomizer Floating Timer (PySide6 / Steam Deck).

Features:
- 100% transparent background, bold black-outlined monospace 00:00 (H:MM:SS >= 1h)
- White (idle), Green (#4ADE80 running), Amber (#FBBF24 paused), Gold (#E5B84B saved flash)
- Tap/click digits to Start/Pause, double-tap to Reset, drag to move
- Right-click context menu + F6 (Start/Pause), F7 (Reset), F8 (Save Run to runs.json)
- Retro 16-bit SNES purple beveled × Close All button (hover crimson) that shuts down
  RetroArch, BizHawk, Snes9x, PopTracker, Archipelago, SNI, backdrop, and Timer
- Persists in-progress timer to timer-state.json and auto-closes when emulator exits
"""

import argparse
import datetime
import glob
import json
import os
import select
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, SLOT, Qt, QTimer, Signal, Slot
try:
    from PySide6.QtDBus import QDBusConnection, QDBusInterface
except ImportError:
    QDBusConnection = None
    QDBusInterface = None
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QWidget

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

SCRIPT_DIR = Path(__file__).resolve().parent
try:
    from core.paths import APP_DIR, PREFS_PATH, SNAPPER_PATH, _popen_detached, _win_pythonw
except Exception:
    APP_DIR = SCRIPT_DIR
    PREFS_PATH = APP_DIR / "launcher-prefs.json"
    SNAPPER_PATH = SCRIPT_DIR / "kwin_snap.py"

    def _win_pythonw() -> str:
        if IS_WINDOWS:
            pw = Path(sys.executable).with_name("pythonw.exe")
            if pw.is_file():
                return str(pw)
        return sys.executable

    def _popen_detached(cmd: list[str], **extra) -> subprocess.Popen:
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        kwargs.update(extra)
        if IS_WINDOWS:
            kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            kwargs.setdefault("start_new_session", True)
        return subprocess.Popen(cmd, **kwargs)


def _should_auto_sync() -> bool:
    try:
        if PREFS_PATH.is_file():
            prefs = json.loads(PREFS_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(prefs, dict):
                return bool(prefs.get("sync_enabled", bool(prefs.get("sync_dir")))) and bool(prefs.get("auto_sync", True))
    except Exception:
        pass
    return False


def _trigger_sync_if_enabled() -> None:
    if not _should_auto_sync():
        return
    sync_py = SCRIPT_DIR / "rando_sync.py"
    if sync_py.is_file():
        try:
            _popen_detached([_win_pythonw(), str(sync_py)])
        except Exception:
            pass


def _run_quiet(cmd: list[str], timeout: float = 4.0, creationflags: int = 0) -> None:
    try:
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": timeout,
        }
        if IS_WINDOWS and creationflags:
            kwargs["creationflags"] = creationflags
        subprocess.run(cmd, **kwargs)
    except Exception:
        pass


def format_elapsed(total_seconds: float) -> str:
    sec = max(0, int(total_seconds))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def any_emulator_running() -> bool:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.windll.kernel32
            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            if snap == wintypes.HANDLE(-1).value:
                return False
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                targets = {"snes9x-x64.exe", "snes9x.exe", "retroarch.exe", "emuhawk.exe"}
                if k32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        if pe.szExeFile.lower() in targets:
                            return True
                        if not k32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
            return False
        except Exception:
            return False
    for pat in ("[r]etroarch", "[E]muHawk.exe", "[s]nes9x"):
        try:
            res = subprocess.run(
                ["pgrep", "-fi", pat],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if res.returncode == 0:
                return True
        except Exception:
            continue
    return False


def _graceful_close_apps() -> None:
    """Ask KWin to close PopTracker & Archipelago windows cleanly (avoids SDL2/Kivy/SIGBUS crash dialogs)."""
    if not IS_LINUX or not shutil.which("qdbus6"):
        return
    try:
        from core.backend import _graceful_close_kwin_windows
        _graceful_close_kwin_windows(wait_secs=0.6)
        return
    except Exception:
        pass
    import tempfile
    js = """
(function() {
    const wins = workspace.windowList();
    for (let i = 0; i < wins.length; i++) {
        const w = wins[i];
        if (!w) continue;
        const cls = String(w.resourceClass || "").toLowerCase();
        const cap = String(w.caption || "").toLowerCase();
        if (
            cls.indexOf("poptracker") !== -1 || cap.indexOf("poptracker") !== -1 ||
            cls.indexOf("archipelago") !== -1 || cap.indexOf("archipelago") !== -1 ||
            cap.indexOf("sni client") !== -1 || cls.indexOf("kivy") !== -1
        ) {
            w.closeWindow();
        }
    }
})();
"""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".js", prefix="kwin_close_apps_", delete=False) as f:
            f.write(js)
            tmp = f.name
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"], timeout=2)
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "loadScript", tmp, "snes_close_pt"], timeout=2)
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "start"], timeout=2)
        time.sleep(0.6)
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"], timeout=2)
    except Exception:
        pass
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def close_all_stack() -> None:
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for img in (
            "snes9x-x64.exe",
            "snes9x.exe",
            "retroarch.exe",
            "EmuHawk.exe",
            "poptracker.exe",
            "ArchipelagoSNIClient.exe",
            "ArchipelagoLauncher.exe",
            "ArchipelagoBizHawkClient.exe",
            "ArchipelagoZelda1Client.exe",
            "ArchipelagoServer.exe",
        ):
            _run_quiet(["taskkill", "/IM", img], timeout=5, creationflags=flags)
        time.sleep(0.35)
        for img in (
            "snes9x-x64.exe",
            "snes9x.exe",
            "retroarch.exe",
            "EmuHawk.exe",
            "poptracker.exe",
            "ArchipelagoSNIClient.exe",
            "ArchipelagoLauncher.exe",
            "ArchipelagoBizHawkClient.exe",
            "ArchipelagoZelda1Client.exe",
            "ArchipelagoServer.exe",
            "sni.exe",
        ):
            _run_quiet(["taskkill", "/F", "/IM", img], timeout=5, creationflags=flags)
        # Wait ~500ms so emulator flushes SRAM to disk before pushing saves
        time.sleep(0.5)
        try:
            from kwin_snap import restore_plasma_panel
            restore_plasma_panel()
        except Exception:
            pass
        _trigger_sync_if_enabled()
        return

    if IS_LINUX:
        # Close PopTracker & Archipelago gracefully via KWin first so SDL2/Kivy/Qt exit cleanly without a crash report
        _graceful_close_apps()
        # Safely close any remaining Archipelago / PopTracker AppImage children BEFORE their FUSE mount wrapper
        try:
            from core.backend import terminate_appimage_safely
            terminate_appimage_safely("archipelago", wait_secs=2.0)
            terminate_appimage_safely("poptracker", wait_secs=1.5)
        except Exception:
            pass
    elif IS_MACOS:
        _run_quiet(["pkill", "-fi", "[A]rchipelago"], timeout=4)
        _run_quiet(["pkill", "-fi", "[P]opTracker"], timeout=4)

    patterns = [
        "[k]win_snap.py",
        "[a]p-overlay.py",
        "[r]etroarch",
        "[E]muHawk.exe",
        "[s]nes9x",
    ]
    for pat in patterns:
        _run_quiet(["pkill", "-fi", pat], timeout=4)
    # Use exact comm match (-x) for SNI so we NEVER match ArchipelagoSNIClient or its AppImage FUSE wrapper
    _run_quiet(["pkill", "-x", "sni"], timeout=4)
    # Unload KWin timer-pin hook and restore KDE taskbar panel cleanly
    if IS_LINUX and shutil.which("qdbus6"):
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_rando_timer_pin"], timeout=3)
    marker = APP_DIR / ".taskbar-restore"
    if marker.is_file():
        if IS_LINUX and shutil.which("qdbus6"):
            _run_quiet(
                ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
                 "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'none';"],
                timeout=3,
            )
        try:
            marker.unlink()
        except OSError:
            pass
    # Also close retroarch flatpak cleanly if still alive
    if IS_LINUX and shutil.which("flatpak"):
        _run_quiet(["flatpak", "kill", "org.libretro.RetroArch"], timeout=4)
    # Wait ~500ms so emulator flushes SRAM to disk, then auto-push updated save + timer state (if opt-in sync enabled)
    time.sleep(0.5)
    _trigger_sync_if_enabled()


class DeckGripListener(QObject):
    """Reads Steam Deck raw HID reports (if02-hidraw) for global R4/R5/L4 grip presses.

    Bit positions from Linux kernel drivers/hid/hid-steam.c (steam_deck_button_mappings):
      - R4 (BTN_GRIPR):  data[13] & (1 << 2) -> Start / Pause
      - R5 (BTN_GRIPR2): data[10] & (1 << 0) -> Reset
      - L4 (BTN_GRIPL):  data[13] & (1 << 1) -> Save Run
    """

    r4_pressed = Signal()
    r5_pressed = Signal()
    l4_pressed = Signal()
    any_input = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not IS_LINUX:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _find_deck_hidraw(self) -> str | None:
        matches = sorted(glob.glob("/dev/input/by-id/*Steam_Deck*if02-hidraw"))
        if matches:
            return os.path.realpath(matches[0])
        return None

    def _loop(self) -> None:
        path = self._find_deck_hidraw()
        if not path:
            return
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            return

        prev_r4 = False
        prev_r5 = False
        prev_l4 = False
        try:
            while not self._stop.is_set():
                rlist, _, _ = select.select([fd], [], [], 0.2)
                if not rlist:
                    continue
                try:
                    data = os.read(fd, 64)
                except BlockingIOError:
                    continue
                except OSError:
                    break
                if len(data) < 15:
                    continue
                # Valve Steam Deck input report: data[0]==0x01, data[2]==0x09 (ID_CONTROLLER_DECK_STATE)
                if data[0] != 0x01 or data[2] != 0x09:
                    continue

                r4 = bool(data[13] & (1 << 2))
                r5 = bool(data[10] & (1 << 0))
                l4 = bool(data[13] & (1 << 1))

                # Detect any physical Steam Deck face/dpad/shoulder button press for instant cursor hide
                if data[8] != 0 or (data[9] & 0x7F) != 0 or r4 or r5 or l4:
                    self.any_input.emit()

                if r4 and not prev_r4:
                    self.r4_pressed.emit()
                if r5 and not prev_r5:
                    self.r5_pressed.emit()
                if l4 and not prev_l4:
                    self.l4_pressed.emit()

                prev_r4, prev_r5, prev_l4 = r4, r5, l4
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


class ControllerCursorHider:
    """Instantly hides the KDE Plasma 6 Wayland cursor on any gamepad/controller input.

    Watches /dev/input/js* for any button press or stick movement beyond deadzone and emits
    a silent unassigned KEY_F24 tap via /dev/uinput, triggering KWin's built-in hidecursor
    effect (HideOnTyping=true) immediately without affecting any app.
    """

    UI_SET_EVBIT = 0x40045564
    UI_SET_KEYBIT = 0x40045565
    UI_DEV_CREATE = 0x5501
    UI_DEV_DESTROY = 0x5502
    EV_SYN = 0x00
    EV_KEY = 0x01
    KEY_F24 = 194

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ufd: int | None = None
        self._last_pulse = 0.0

    def start(self) -> None:
        if not IS_LINUX or fcntl is None:
            return
        # Ensure KDE Plasma 6's built-in hidecursor effect is loaded with HideOnTyping enabled
        if shutil.which("kwriteconfig6") and shutil.which("qdbus6"):
            for cmd in (
                ["kwriteconfig6", "--file", "kwinrc", "--group", "Plugins", "--key", "hidecursorEnabled", "true"],
                ["kwriteconfig6", "--file", "kwinrc", "--group", "Effect-hidecursor", "--key", "HideOnTyping", "true"],
                ["kwriteconfig6", "--file", "kwinrc", "--group", "Effect-hidecursor", "--key", "InactivityDuration", "2"],
                ["qdbus6", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects.loadEffect", "hidecursor"],
                ["qdbus6", "org.kde.KWin", "/Effects", "org.kde.kwin.Effects.reconfigureEffect", "hidecursor"],
            ):
                _run_quiet(cmd, timeout=2)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _open_uinput(self) -> int | None:
        try:
            fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd, self.UI_SET_EVBIT, self.EV_SYN)
            fcntl.ioctl(fd, self.UI_SET_EVBIT, self.EV_KEY)
            # Register standard keyboard keys (KEY_ESC..KEY_Z + KEY_F24) so libinput
            # classifies this virtual uinput device as a real keyboard for KWin HideOnTyping!
            for kc in range(1, 58):
                fcntl.ioctl(fd, self.UI_SET_KEYBIT, kc)
            fcntl.ioctl(fd, self.UI_SET_KEYBIT, self.KEY_F24)
            # struct uinput_user_dev: 80-byte name + 4*uint16 id + ff_effects_max + 4*64*int32 abs
            name = b"snes-rando-cursor-hider".ljust(80, b"\x00")
            uinput_dev = name + struct.pack("<HHHHi", 0x03, 0x1234, 0x5678, 1, 0) + b"\x00" * (4 * 64 * 4)
            os.write(fd, uinput_dev)
            fcntl.ioctl(fd, self.UI_DEV_CREATE)
            return fd
        except OSError:
            return None

    def pulse_hide(self) -> None:
        self._pulse_hide()

    def _pulse_hide(self) -> None:
        now = time.monotonic()
        if now - self._last_pulse < 0.45 or self._ufd is None:
            return
        self._last_pulse = now
        try:
            # struct input_event on 64-bit Linux: (tv_sec: q, tv_usec: q, type: H, code: H, value: i)
            ev_down = struct.pack("qqHHi", 0, 0, self.EV_KEY, self.KEY_F24, 1)
            ev_syn = struct.pack("qqHHi", 0, 0, self.EV_SYN, 0, 0)
            ev_up = struct.pack("qqHHi", 0, 0, self.EV_KEY, self.KEY_F24, 0)
            os.write(self._ufd, ev_down + ev_syn + ev_up + ev_syn)
        except OSError:
            pass

    def _loop(self) -> None:
        self._ufd = self._open_uinput()
        if self._ufd is None:
            return
        js_fd = None
        try:
            while not self._stop.is_set():
                if js_fd is None:
                    js_paths = sorted(glob.glob("/dev/input/js*"))
                    if js_paths:
                        try:
                            js_fd = os.open(js_paths[0], os.O_RDONLY | os.O_NONBLOCK)
                        except OSError:
                            js_fd = None
                    if js_fd is None:
                        time.sleep(0.5)
                        continue
                rlist, _, _ = select.select([js_fd], [], [], 0.25)
                if not rlist:
                    continue
                try:
                    raw = os.read(js_fd, 64)
                except BlockingIOError:
                    continue
                except OSError:
                    try:
                        os.close(js_fd)
                    except OSError:
                        pass
                    js_fd = None
                    continue
                # Linux joystick event: 8 bytes (uint32 time, int16 value, uint8 type, uint8 number)
                for off in range(0, len(raw) - 7, 8):
                    _, val, ev_type, _ = struct.unpack_from("<IhBB", raw, off)
                    # Ignore synthetic initial-state events (bit 0x80)
                    if ev_type & 0x80:
                        continue
                    if (ev_type == 1 and val != 0) or (ev_type == 2 and abs(val) > 9000):
                        self._pulse_hide()
        finally:
            if js_fd is not None:
                try:
                    os.close(js_fd)
                except OSError:
                    pass
            if self._ufd is not None:
                try:
                    fcntl.ioctl(self._ufd, self.UI_DEV_DESTROY)
                except OSError:
                    pass
                try:
                    os.close(self._ufd)
                except OSError:
                    pass
                self._ufd = None


class KGlobalAccelBridge(QObject):
    """Registers global F6/F7/F8 shortcuts on KDE Plasma 6 Wayland via org.kde.kglobalaccel."""

    toggle_pressed = Signal()
    reset_pressed = Signal()
    save_pressed = Signal()

    COMPONENT = "snes_rando_timer"
    FRIENDLY = "Rando Launcher Timer"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.bus = QDBusConnection.sessionBus()
        self.registered: list[list[str]] = []
        self._register_all()

    def _register_all(self) -> None:
        if not self.bus.isConnected():
            return
        iface = QDBusInterface("org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel", self.bus)
        if not iface.isValid():
            return
        actions = [
            ("toggle_timer", "Start / Pause Timer", 16777269),  # Qt.Key_F6
            ("reset_timer", "Reset Timer", 16777270),           # Qt.Key_F7
            ("save_run", "Save Run to History", 16777271),      # Qt.Key_F8
        ]
        for action_id, friendly, keycode in actions:
            aid = [self.COMPONENT, action_id, self.FRIENDLY, friendly]
            try:
                iface.call("doRegister", aid)
                subprocess.run(
                    [
                        "gdbus", "call", "--session",
                        "--dest", "org.kde.kglobalaccel",
                        "--object-path", "/kglobalaccel",
                        "--method", "org.kde.KGlobalAccel.setShortcut",
                        f"['{self.COMPONENT}', '{action_id}', '{self.FRIENDLY}', '{friendly}']",
                        f"[{keycode}]",
                        "2",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
                self.registered.append(aid)
            except Exception:
                pass
        try:
            comp = iface.call("getComponent", self.COMPONENT)
            if comp.arguments():
                comp_obj = comp.arguments()[0]
                comp_path = comp_obj.path() if hasattr(comp_obj, "path") else str(comp_obj)
                if comp_path and comp_path.startswith("/"):
                    self.bus.connect(
                        "org.kde.kglobalaccel",
                        comp_path,
                        "org.kde.kglobalaccel.Component",
                        "globalShortcutPressed",
                        self,
                        SLOT("_on_shortcut(QString,QString,qlonglong)"),
                    )
        except Exception:
            pass

    @Slot(str, str, "qlonglong")
    def _on_shortcut(self, component: str, action: str, _timestamp: int) -> None:
        if component != self.COMPONENT:
            return
        if action == "toggle_timer":
            self.toggle_pressed.emit()
        elif action == "reset_timer":
            self.reset_pressed.emit()
        elif action == "save_run":
            self.save_pressed.emit()

    def cleanup(self) -> None:
        if not self.bus.isConnected():
            return
        iface = QDBusInterface("org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel", self.bus)
        if not iface.isValid():
            return
        for aid in self.registered:
            try:
                iface.call("setInactive", aid)
            except Exception:
                pass
        self.registered.clear()


class FloatingTimerWindow(QWidget):
    def __init__(
        self,
        anchor_right: int,
        anchor_bottom: int,
        game_name: str,
        seed_name: str,
        runs_file: Path,
        state_file: Path,
        start_seconds: float = 0.0,
        layout_mode: str = "auto",
    ) -> None:
        super().__init__()
        self.anchor_right = anchor_right
        self.anchor_bottom = anchor_bottom
        self.game_name = game_name or "SNES Randomizer"
        self.seed_name = seed_name or "Manual Run"
        self.runs_file = runs_file
        self.state_file = state_file
        self.layout_mode = layout_mode

        self.base_seconds = float(start_seconds) if start_seconds >= 1.0 else 0.0
        self.running = False
        self.run_start_mono = 0.0
        self.has_started = self.base_seconds >= 1.0
        self.run_completed = False
        self.saved_flash_until = 0.0
        self.last_persist = 0.0
        self.saw_emulator = any_emulator_running()
        self.launch_mono = time.monotonic()
        self._last_emu_poll = self.launch_mono

        self.close_rect = QRect(262, 21, 22, 22)
        self.hover_close = False
        self._press_pos: QPoint | None = None
        self._drag_offset: QPoint | None = None
        self._did_drag = False

        # Pick an actually-installed crisp monospace font (DejaVu Sans Mono isn't on Bazzite)
        avail_fonts = set(QFontDatabase.families())
        chosen_font = next(
            (f for f in ("Hack", "Liberation Mono", "DejaVu Sans Mono", "Fira Code", "Adwaita Mono", "Consolas") if f in avail_fonts),
            "Monospace",
        )
        self.digit_font = QFont(chosen_font)
        self.digit_font.setStyleHint(QFont.StyleHint.Monospace)
        self.digit_font.setWeight(QFont.Weight.Bold)
        self.digit_font.setPixelSize(34)

        self.setWindowTitle("SNES_RANDO_TIMER")
        self.setFixedSize(296, 64)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        # Position initially at anchor bottom-right
        self.move(max(0, anchor_right - self.width() - 12), max(0, anchor_bottom - self.height() - 14))

        # Global shortcuts: Win32 RegisterHotKey on Windows, KDE KGlobalAccel on Linux
        self.global_hotkeys = None
        self.grip_listener = None
        self.cursor_hider = None
        self._win_hotkeys_registered = False
        self._closing_all = False
        if IS_WINDOWS:
            try:
                import ctypes
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                user32.RegisterHotKey(hwnd, 1, 0, 0x75)  # F6
                user32.RegisterHotKey(hwnd, 2, 0, 0x76)  # F7
                user32.RegisterHotKey(hwnd, 3, 0, 0x77)  # F8
                self._win_hotkeys_registered = True
            except Exception:
                pass
        elif IS_LINUX:
            if QDBusConnection is not None and QDBusInterface is not None:
                self.global_hotkeys = KGlobalAccelBridge(self)
                self.global_hotkeys.toggle_pressed.connect(self.toggle_start_pause)
                self.global_hotkeys.reset_pressed.connect(self.reset_timer)
                self.global_hotkeys.save_pressed.connect(self.save_run)

            # Global Steam Deck back-grip listener (R4=Start/Pause, R5=Reset, L4=Save)
            self.grip_listener = DeckGripListener()
            self.grip_listener.r4_pressed.connect(self.toggle_start_pause)
            self.grip_listener.r5_pressed.connect(self.reset_timer)
            self.grip_listener.l4_pressed.connect(self.save_run)
            self.grip_listener.start()

            # Instantly hide mouse cursor on any controller button/stick input
            self.cursor_hider = ControllerCursorHider()
            self.grip_listener.any_input.connect(self.cursor_hider.pulse_hide)
            self.cursor_hider.start()

        # Keyboard shortcuts (when focused fallback)
        QShortcut(QKeySequence("F6"), self, activated=self.toggle_start_pause)
        QShortcut(QKeySequence("F7"), self, activated=self.reset_timer)
        QShortcut(QKeySequence("F8"), self, activated=self.save_run)

        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(200)
        self.tick_timer.timeout.connect(self._on_tick)
        self.tick_timer.start()

    def get_total_seconds(self) -> float:
        if self.running:
            return self.base_seconds + (time.monotonic() - self.run_start_mono)
        return self.base_seconds

    def _on_tick(self) -> None:
        now = time.monotonic()
        if (now - self._last_emu_poll) >= 1.5:
            self._last_emu_poll = now
            emu_up = any_emulator_running()
            if emu_up:
                self.saw_emulator = True
            elif self.saw_emulator and (now - self.launch_mono > 4.0):
                self.close()
                return

        if self.running and (now - self.last_persist) >= 5.0:
            self.persist_state(clear=False)
            self.last_persist = now

        self.update()

    def persist_state(self, clear: bool = False) -> None:
        if not self.seed_name:
            return
        try:
            data = {}
            if self.state_file.is_file():
                raw = self.state_file.read_text(encoding="utf-8").strip()
                if raw:
                    data = json.loads(raw)
            total = self.get_total_seconds()
            if clear or total < 1.0:
                data.pop(self.seed_name, None)
            else:
                data[self.seed_name] = {
                    "seconds": round(total, 1),
                    "formatted": format_elapsed(total),
                    "game": self.game_name,
                    "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
            self.state_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass

    def toggle_start_pause(self) -> None:
        if self.running:
            self.base_seconds = self.get_total_seconds()
            self.running = False
            self.persist_state(clear=False)
        else:
            self.has_started = True
            self.run_completed = False
            self.run_start_mono = time.monotonic()
            self.running = True
            self.last_persist = time.monotonic()
        self.update()

    def reset_timer(self) -> None:
        self.running = False
        self.base_seconds = 0.0
        self.has_started = False
        self.run_completed = False
        self.persist_state(clear=True)
        self.update()

    def save_run(self) -> None:
        total = self.get_total_seconds()
        if total < 1.0:
            return
        if self.running:
            self.base_seconds = total
            self.running = False
        try:
            runs = []
            if self.runs_file.is_file():
                raw = self.runs_file.read_text(encoding="utf-8").strip()
                if raw:
                    runs = json.loads(raw)
            entry = {
                "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "game": self.game_name,
                "seed": self.seed_name,
                "seconds": int(round(total)),
                "time": format_elapsed(total),
            }
            runs.append(entry)
            self.runs_file.write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
            self.run_completed = True
            self.persist_state(clear=True)
            self.saved_flash_until = time.monotonic() + 2.0
            QToolTip.showText(self.mapToGlobal(QPoint(80, -24)), f"Run saved: {format_elapsed(total)}", self)
        except Exception:
            pass
        self.update()

    def snap_to_emulator(self) -> None:
        if SNAPPER_PATH.is_file():
            _popen_detached([_win_pythonw(), str(SNAPPER_PATH), self.layout_mode])

    def trigger_close_all(self) -> None:
        self._closing_all = True
        if not self.run_completed and self.get_total_seconds() >= 1.0:
            self.base_seconds = self.get_total_seconds()
            self.running = False
            self.persist_state(clear=False)
        close_all_stack()
        self.close()

    def nativeEvent(self, eventType, message):
        if os.name == "nt" and eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                import ctypes
                from ctypes import wintypes

                class MSG(ctypes.Structure):
                    _fields_ = [
                        ("hwnd", wintypes.HWND),
                        ("message", wintypes.UINT),
                        ("wParam", wintypes.WPARAM),
                        ("lParam", wintypes.LPARAM),
                        ("time", wintypes.DWORD),
                        ("pt", wintypes.POINT),
                    ]

                msg = MSG.from_address(int(message))
                if msg.message == 0x0312:  # WM_HOTKEY
                    hk_id = int(msg.wParam)
                    if hk_id == 1:
                        self.toggle_start_pause()
                    elif hk_id == 2:
                        self.reset_timer()
                    elif hk_id == 3:
                        self.save_run()
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def closeEvent(self, event) -> None:
        if self._win_hotkeys_registered and os.name == "nt":
            try:
                import ctypes
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                for hk_id in (1, 2, 3):
                    user32.UnregisterHotKey(hwnd, hk_id)
            except Exception:
                pass
            self._win_hotkeys_registered = False
        if self.global_hotkeys is not None:
            self.global_hotkeys.cleanup()
        if self.grip_listener is not None:
            self.grip_listener.stop()
        if self.cursor_hider is not None:
            self.cursor_hider.stop()
        if not self.run_completed and self.get_total_seconds() >= 1.0:
            self.base_seconds = self.get_total_seconds()
            self.running = False
            self.persist_state(clear=False)
        try:
            from kwin_snap import restore_plasma_panel
            restore_plasma_panel()
        except Exception:
            pass
        # Auto-sync ROMs, saves, and timer state after session ends (skip if close_all_stack already synced)
        if not self._closing_all:
            _trigger_sync_if_enabled()
        super().closeEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = pos - self._press_pos
            if delta.manhattanLength() > 6:
                self._did_drag = True
            if self._did_drag:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
                return

        over = self.close_rect.contains(pos)
        if over != self.hover_close:
            self.hover_close = over
            self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor))
            if over:
                QToolTip.showText(self.mapToGlobal(QPoint(self.close_rect.left() - 32, -22)), "Close All", self)
            else:
                QToolTip.hideText()
            self.update()

    def leaveEvent(self, event) -> None:
        if self.hover_close:
            self.hover_close = False
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            QToolTip.hideText()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            if self.close_rect.contains(pos):
                self.trigger_close_all()
                return
            self._press_pos = pos
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._did_drag = False
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._did_drag and self._press_pos is not None and not self.close_rect.contains(event.position().toPoint()):
                # Tap/click on timer digits toggles Start / Pause (great for Steam Deck touchscreen!)
                self.toggle_start_pause()
            self._press_pos = None
            self._drag_offset = None
            self._did_drag = False

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.close_rect.contains(event.position().toPoint()):
            self.reset_timer()

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #191E2A; color: #EAECEF; border: 1px solid #353E54; padding: 4px; }
            QMenu::item { padding: 6px 14px; border-radius: 4px; }
            QMenu::item:selected { background: #8B7CF6; color: #FFFFFF; }
            QMenu::separator { height: 1px; background: #2D3548; margin: 4px 6px; }
        """)
        a_toggle = QAction("Start / Pause (Tap / F6)", self)
        a_toggle.triggered.connect(self.toggle_start_pause)
        menu.addAction(a_toggle)

        a_reset = QAction("Reset (Double-Tap / F7)", self)
        a_reset.triggered.connect(self.reset_timer)
        menu.addAction(a_reset)

        a_save = QAction("Save Run to History (F8)", self)
        a_save.triggered.connect(self.save_run)
        menu.addAction(a_save)

        a_snap = QAction("Snap to Emulator Bottom-Right", self)
        a_snap.triggered.connect(self.snap_to_emulator)
        menu.addAction(a_snap)

        menu.addSeparator()

        a_close_all = QAction("Close All", self)
        a_close_all.triggered.connect(self.trigger_close_all)
        menu.addAction(a_close_all)

        a_close_only = QAction("Close Timer Only", self)
        a_close_only.triggered.connect(self.close)
        menu.addAction(a_close_only)

        menu.exec(global_pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        # Clear translucent Wayland buffer cleanly to prevent fractional-HiDPI ghosting
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        text = format_elapsed(self.get_total_seconds())
        now = time.monotonic()
        if now < self.saved_flash_until:
            fill_color = QColor(229, 184, 75)   # Gold flash on save
        elif self.running:
            fill_color = QColor(74, 222, 128)   # Green running
        elif self.has_started:
            fill_color = QColor(251, 191, 36)   # Amber paused
        else:
            fill_color = QColor(255, 255, 255)  # White idle

        painter.setFont(self.digit_font)
        raw_path = QPainterPath()
        raw_path.addText(0.0, 0.0, self.digit_font, text)
        br = raw_path.boundingRect()
        dx = (self.close_rect.left() - 12.0) - br.right()
        dy = (self.height() / 2.0) - (br.top() + br.height() / 2.0)
        path = raw_path.translated(dx, dy)

        outline_pen = QPen(QColor(0, 0, 0), 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(outline_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill_color)
        painter.drawPath(path)

        # Retro 16-bit SNES purple beveled Close All button (crisp at 1.75x fractional HiDPI)
        r = QRectF(self.close_rect)
        if self.hover_close:
            face = QColor(196, 48, 56)
            hi = QColor(245, 132, 138)
            sh = QColor(118, 22, 28)
        else:
            face = QColor(98, 86, 178)
            hi = QColor(168, 158, 232)
            sh = QColor(52, 44, 106)

        painter.fillRect(r, face)
        painter.setPen(QPen(hi, 1.8))
        painter.drawLine(r.left() + 2, r.top() + 2, r.right() - 2, r.top() + 2)
        painter.drawLine(r.left() + 2, r.top() + 2, r.left() + 2, r.bottom() - 2)
        painter.setPen(QPen(sh, 1.8))
        painter.drawLine(r.left() + 2, r.bottom() - 2, r.right() - 2, r.bottom() - 2)
        painter.drawLine(r.right() - 2, r.top() + 2, r.right() - 2, r.bottom() - 2)
        painter.setPen(QPen(QColor(0, 0, 0), 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(r)

        painter.setPen(QPen(QColor(242, 240, 250), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        pad = 6.0
        painter.drawLine(r.left() + pad, r.top() + pad, r.right() - pad, r.bottom() - pad)
        painter.drawLine(r.right() - pad, r.top() + pad, r.left() + pad, r.bottom() - pad)


def main() -> None:
    parser = argparse.ArgumentParser(description="SNES Randomizer Transparent Floating Timer")
    parser.add_argument("--anchor-right", type=int, default=1280)
    parser.add_argument("--anchor-bottom", type=int, default=800)
    parser.add_argument("--game", default="SNES Randomizer")
    parser.add_argument("--seed", default="Manual Run")
    parser.add_argument("--runs-file", default=str(APP_DIR / "runs.json"))
    parser.add_argument("--state-file", default=str(APP_DIR / "timer-state.json"))
    parser.add_argument("--start-seconds", type=float, default=0.0)
    parser.add_argument("--layout", default="auto")
    args = parser.parse_args()

    # Ensure only one timer instance runs at a time
    if not IS_WINDOWS:
        my_pid = os.getpid()
        try:
            out = subprocess.check_output(["pgrep", "-f", "rando_timer.py"], text=True, timeout=2)
            for line in out.splitlines():
                pid = int(line.strip())
                if pid != my_pid:
                    os.kill(pid, 15)
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setDesktopFileName("rando-timer")
    win = FloatingTimerWindow(
        anchor_right=args.anchor_right,
        anchor_bottom=args.anchor_bottom,
        game_name=args.game,
        seed_name=args.seed,
        runs_file=Path(args.runs_file),
        state_file=Path(args.state_file),
        start_seconds=args.start_seconds,
        layout_mode=args.layout,
    )
    win.show()
    rc = app.exec()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if IS_LINUX:
        os._exit(rc)
    sys.exit(rc)


if __name__ == "__main__":
    main()
