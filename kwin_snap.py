#!/usr/bin/env python3
"""KDE Plasma 6 (Wayland) KWin window snapper for SNES Randomizer Launcher.

Supports:
- Docked external monitors (>= 1600px wide): 61% Emulator / 39% PopTracker
- Handheld 1280x800: 800x800 Emulator + 480x800 PopTracker, or Fullscreen + Quick-Switch
- Either Emulator-Left or PopTracker-Left layouts
- RetroArch (Flatpak), BizHawk (Distrobox/Mono), and Snes9x
- Transparent floating timer anchored to the bottom-right of the Emulator window
"""

import json
import os
import subprocess
import sys
import tempfile
import time

PLUGIN_NAME = "snes_rando_deck_snapper"
PIN_PLUGIN_NAME = "snes_rando_timer_pin"
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE_DIR = (
    os.path.dirname(_SCRIPT_DIR)
    if os.path.basename(_SCRIPT_DIR) == "snes-randomizer-launcher"
    and os.path.isdir(os.path.join(os.path.dirname(_SCRIPT_DIR), "A Link to the Past"))
    else _SCRIPT_DIR
)
TASKBAR_MARKER = os.path.join(_BASE_DIR, ".taskbar-restore")
PREFS_FILE = os.path.join(_BASE_DIR, "launcher-prefs.json")


def _win32_get_taskbar_autohide() -> bool:
    import ctypes
    from ctypes import wintypes

    class APPBARDATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uCallbackMessage", wintypes.UINT),
            ("uEdge", wintypes.UINT),
            ("rc", wintypes.RECT),
            ("lParam", ctypes.c_ssize_t),
        ]

    abd = APPBARDATA()
    abd.cbSize = ctypes.sizeof(APPBARDATA)
    state = ctypes.windll.shell32.SHAppBarMessage(0x00000004, ctypes.byref(abd))
    return bool(state & 0x01)


def _win32_set_taskbar_autohide(auto_hide: bool) -> None:
    import ctypes
    from ctypes import wintypes

    class APPBARDATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uCallbackMessage", wintypes.UINT),
            ("uEdge", wintypes.UINT),
            ("rc", wintypes.RECT),
            ("lParam", ctypes.c_ssize_t),
        ]

    tray = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
    abd = APPBARDATA()
    abd.cbSize = ctypes.sizeof(APPBARDATA)
    abd.hWnd = tray
    abd.lParam = 1 if auto_hide else 0
    ctypes.windll.shell32.SHAppBarMessage(0x0000000A, ctypes.byref(abd))


def _win32_configure_user32():
    """Return user32 with 64-bit safe argtypes so HWND_TOPMOST (-1) and HWND_NOTOPMOST (-2) never fail."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        wintypes.COLORREF,
        ctypes.c_ubyte,
        wintypes.DWORD,
    ]
    user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    return user32


def _win32_make_borderless_fullscreen(hwnd: int, x: int, y: int, width: int, height: int) -> None:
    """Turn a windowed PC/Steam game into borderless fullscreen behind topmost overlays."""
    import ctypes
    from ctypes import wintypes

    user32 = _win32_configure_user32()
    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_BORDER = 0x00800000
    WS_DLGFRAME = 0x00400000
    WS_EX_DLGMODALFRAME = 0x00000001
    WS_EX_WINDOWEDGE = 0x00000100
    WS_EX_CLIENTEDGE = 0x00000200

    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    new_style = style & ~(WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_BORDER | WS_DLGFRAME)
    if new_style != style:
        user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)

    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_ex = ex & ~(WS_EX_DLGMODALFRAME | WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE)
    if new_ex != ex:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)

    HWND_NOTOPMOST = wintypes.HWND(-2)
    SWP_FRAMECHANGED = 0x0020
    SWP_SHOWWINDOW = 0x0040
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, x, y, width, height, SWP_FRAMECHANGED | SWP_SHOWWINDOW)


def _win32_find_overlay_windows() -> tuple[int | None, int | None, int | None]:
    """Return (pc_game_hwnd, poptracker_hwnd, timer_hwnd) on Windows."""
    import ctypes
    from ctypes import wintypes

    user32 = _win32_configure_user32()
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    game_hwnd = trk_hwnd = timer_hwnd = None

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        nonlocal game_hwnd, trk_hwnd, timer_hwnd
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        title_low = title_buf.value.lower().strip()
        if timer_hwnd is None and title_low == "snes_rando_timer":
            timer_hwnd = hwnd
            return True
        if game_hwnd is None and title_low == "celeste":
            game_hwnd = hwnd
            return True
        if trk_hwnd is None and title_low.startswith("poptracker"):
            trk_hwnd = hwnd
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        hproc = kernel32.OpenProcess(0x0410, False, pid.value)
        if hproc:
            try:
                buf = ctypes.create_unicode_buffer(260)
                if psapi.GetModuleBaseNameW(hproc, None, buf, 260):
                    proc_name = buf.value.lower()
            finally:
                kernel32.CloseHandle(hproc)
        if trk_hwnd is None and proc_name == "poptracker.exe":
            trk_hwnd = hwnd
        elif game_hwnd is None and proc_name in ("celeste.exe",):
            game_hwnd = hwnd
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return game_hwnd, trk_hwnd, timer_hwnd


def _win32_snap_overlay_tracker(hwnd: int, x: int, y: int, width: int, height: int, alpha: int = 210) -> None:
    """Float PopTracker on top of a borderless fullscreen game with translucent opacity."""
    import ctypes
    from ctypes import wintypes

    user32 = _win32_configure_user32()
    dwmapi = ctypes.windll.dwmapi
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE

    # Enable WS_EX_LAYERED (0x00080000) and apply alpha transparency (0..255)
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    LWA_ALPHA = 0x00000002
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if not (ex_style & WS_EX_LAYERED):
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED)
    user32.SetLayeredWindowAttributes(hwnd, 0, max(80, min(255, int(alpha))), LWA_ALPHA)

    win_rect = wintypes.RECT()
    ext_rect = wintypes.RECT()
    pad_l = pad_t = pad_r = pad_b = 0
    if user32.GetWindowRect(hwnd, ctypes.byref(win_rect)) and dwmapi.DwmGetWindowAttribute(
        hwnd, 9, ctypes.byref(ext_rect), ctypes.sizeof(ext_rect)
    ) == 0:
        pad_l = max(0, ext_rect.left - win_rect.left)
        pad_t = max(0, ext_rect.top - win_rect.top)
        pad_r = max(0, win_rect.right - ext_rect.right)
        pad_b = max(0, win_rect.bottom - ext_rect.bottom)

    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_SHOWWINDOW = 0x0040
    SWP_NOACTIVATE = 0x0010
    user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        x - pad_l,
        y - pad_t,
        width + pad_l + pad_r,
        height + pad_t + pad_b,
        SWP_SHOWWINDOW | SWP_NOACTIVATE,
    )


def _win32_snap_window(hwnd: int, x: int, y: int, width: int, height: int) -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    win_rect = wintypes.RECT()
    ext_rect = wintypes.RECT()
    pad_l = pad_t = pad_r = pad_b = 0
    if user32.GetWindowRect(hwnd, ctypes.byref(win_rect)) and dwmapi.DwmGetWindowAttribute(
        hwnd, 9, ctypes.byref(ext_rect), ctypes.sizeof(ext_rect)
    ) == 0:
        pad_l = max(0, ext_rect.left - win_rect.left)
        pad_t = max(0, ext_rect.top - win_rect.top)
        pad_r = max(0, win_rect.right - ext_rect.right)
        pad_b = max(0, win_rect.bottom - ext_rect.bottom)
    user32.SetWindowPos(
        hwnd, 0, x - pad_l, y - pad_t, width + pad_l + pad_r, height + pad_t + pad_b, 0x0044
    )


def _win32_find_windows() -> tuple[int | None, int | None]:
    """Return (emu_hwnd, poptracker_hwnd) on Windows."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    emu_hwnd = None
    trk_hwnd = None

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        nonlocal emu_hwnd, trk_hwnd
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        hproc = kernel32.OpenProcess(0x0410, False, pid.value)
        if hproc:
            try:
                buf = ctypes.create_unicode_buffer(260)
                if psapi.GetModuleBaseNameW(hproc, None, buf, 260):
                    proc_name = buf.value.lower()
            finally:
                kernel32.CloseHandle(hproc)
        if not proc_name:
            return True
        if emu_hwnd is None and proc_name in ("snes9x-x64.exe", "snes9x.exe", "retroarch.exe", "emuhawk.exe"):
            emu_hwnd = hwnd
        elif trk_hwnd is None and proc_name == "poptracker.exe":
            trk_hwnd = hwnd
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return emu_hwnd, trk_hwnd


def _win32_screen_rect(cover_taskbar: bool) -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    if cover_taskbar:
        return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    wa = wintypes.RECT()
    if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0):  # SPI_GETWORKAREA
        return wa.left, wa.top, wa.right - wa.left, wa.bottom - wa.top
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def get_saved_emu_ratio() -> float:
    """Read user-configured emulator width ratio (default 0.631) from launcher-prefs.json."""
    try:
        if os.path.isfile(PREFS_FILE):
            with open(PREFS_FILE, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            val = float(data.get("emu_split_ratio", 0.631))
            if 0.30 <= val <= 0.80:
                return val
    except Exception:
        pass
    return 0.631


def hide_plasma_panel() -> None:
    """Switch KDE Plasma panel (or Windows taskbar) to autohide during fullscreen borderless sessions."""
    if os.name == "nt":
        try:
            if not _win32_get_taskbar_autohide():
                with open(TASKBAR_MARKER, "w", encoding="utf-8") as f:
                    f.write("restore\n")
                _win32_set_taskbar_autohide(True)
                time.sleep(0.3)
        except Exception:
            pass
        return
    try:
        cur = subprocess.check_output(
            ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
             "if (panelIds.length > 0) print(panelById(panelIds[0]).hiding);"],
            text=True, stderr=subprocess.DEVNULL, timeout=3,
        ).strip()
        if cur == "none":
            with open(TASKBAR_MARKER, "w", encoding="utf-8") as f:
                f.write("none\n")
            subprocess.run(
                ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
                 "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'autohide';"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
            )
    except Exception:
        pass


def restore_plasma_panel() -> None:
    """Restore KDE Plasma panel (or Windows taskbar) hiding if we hid it."""
    if not os.path.isfile(TASKBAR_MARKER):
        return
    if os.name == "nt":
        try:
            _win32_set_taskbar_autohide(False)
        except Exception:
            pass
        try:
            os.remove(TASKBAR_MARKER)
        except OSError:
            pass
        return
    try:
        subprocess.run(
            ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
             "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'none';"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        )
    except Exception:
        pass
    try:
        os.remove(TASKBAR_MARKER)
    except OSError:
        pass


def detect_screen_size() -> tuple[int, int]:
    """Detect primary screen width and height."""
    if os.name == "nt":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        except Exception:
            return 1920, 1080
    try:
        out = subprocess.check_output(["kscreen-doctor", "-o"], text=True, stderr=subprocess.DEVNULL, timeout=3)
        for line in out.splitlines():
            if "Geometry:" in line:
                # Example: Geometry: 0,0 1280x800
                parts = line.split("Geometry:", 1)[1].strip().split()
                if len(parts) >= 2 and "x" in parts[1]:
                    w, h = parts[1].split("x", 1)
                    return int(w), int(h)
    except Exception:
        pass
    try:
        out = subprocess.check_output(["xrandr"], text=True, stderr=subprocess.DEVNULL, timeout=3)
        for line in out.splitlines():
            if " connected" in line:
                for tok in line.split():
                    if "x" in tok and "+" in tok:
                        wh = tok.split("+", 1)[0]
                        w, h = wh.split("x", 1)
                        return int(w), int(h)
    except Exception:
        pass
    return 1280, 800


def compute_geometries(screen_w: int, screen_h: int, layout: str) -> dict:
    """Compute exact (x, y, w, h) rectangles for emulator, tracker, and timer anchor."""
    if layout == "auto":
        layout = "docked_tracker_left" if screen_w >= 1600 else "handheld_tracker_left"

    emu_ratio = get_saved_emu_ratio()
    if layout == "docked_emu_left":
        emu_w = round(screen_w * emu_ratio)
        trk_w = screen_w - emu_w
        emu = (0, 0, emu_w, screen_h)
        trk = (emu_w, 0, trk_w, screen_h)
        fullscreen_emu = False
    elif layout == "docked_tracker_left":
        emu_w = round(screen_w * emu_ratio)
        trk_w = screen_w - emu_w
        trk = (0, 0, trk_w, screen_h)
        emu = (trk_w, 0, emu_w, screen_h)
        fullscreen_emu = False
    elif layout == "handheld_emu_left":
        emu_w = min(904, round(screen_w * 0.70625))
        trk_w = screen_w - emu_w
        emu = (0, 0, emu_w, screen_h)
        trk = (emu_w, 0, trk_w, screen_h)
        fullscreen_emu = False
    elif layout == "handheld_tracker_left":
        emu_w = min(904, round(screen_w * 0.70625))
        trk_w = screen_w - emu_w
        trk = (0, 0, trk_w, screen_h)
        emu = (trk_w, 0, emu_w, screen_h)
        fullscreen_emu = False
    elif layout == "split_50_emu_left":
        half = screen_w // 2
        emu = (0, 0, half, screen_h)
        trk = (half, 0, screen_w - half, screen_h)
        fullscreen_emu = False
    elif layout == "split_50_tracker_left":
        half = screen_w // 2
        trk = (0, 0, half, screen_h)
        emu = (half, 0, screen_w - half, screen_h)
        fullscreen_emu = False
    elif layout == "handheld_fullscreen":
        emu = (0, 0, screen_w, screen_h)
        trk = (0, 0, screen_w, screen_h)
        fullscreen_emu = True
    else:
        emu_w = round(screen_w * 0.61)
        trk_w = screen_w - emu_w
        emu = (0, 0, emu_w, screen_h)
        trk = (emu_w, 0, trk_w, screen_h)
        fullscreen_emu = False

    return {
        "layout": layout,
        "emu": emu,
        "trk": trk,
        "fullscreen_emu": fullscreen_emu,
        "timer_anchor_right": emu[0] + emu[2],
        "timer_anchor_bottom": emu[1] + emu[3],
    }


def _build_kwin_js(layout: str, cover_taskbar: bool = True) -> str:
    area_enum = "KWin.FullScreenArea" if cover_taskbar else "KWin.MaximizeArea"
    borderless = "true" if cover_taskbar else "false"
    keep_above = "true" if cover_taskbar else "false"
    emu_ratio = get_saved_emu_ratio()

    return f"""
(function() {{
    const wins = workspace.windowList();
    let emuWin = null;
    let trkWin = null;
    let timerWin = null;
    let apOverlayWin = null;
    let backdropWin = null;

    for (let i = 0; i < wins.length; i++) {{
        const w = wins[i];
        if (!w) continue;
        const cls = String(w.resourceClass || "").toLowerCase();
        const name = String(w.resourceName || "").toLowerCase();
        const cap = String(w.caption || "").toLowerCase();

        if (cls === "plasmashell" || name === "plasmashell") continue;

        if (!backdropWin && cap === "snes_rando_backdrop") {{
            backdropWin = w;
            continue;
        }}
        if (!apOverlayWin && (cls.indexOf("snes-rando-ap-overlay") !== -1 || cap === "snes_rando_ap_overlay")) {{
            apOverlayWin = w;
            continue;
        }}
        if (!timerWin && (cls.indexOf("snes-timer") !== -1 || cap === "snes_rando_timer")) {{
            timerWin = w;
            continue;
        }}
        if (!trkWin && (cls.indexOf("poptracker") !== -1 || name.indexOf("poptracker") !== -1 || cap.indexOf("poptracker") !== -1)) {{
            trkWin = w;
            continue;
        }}
        if (!emuWin && (
            cls.indexOf("retroarch") !== -1 ||
            name.indexOf("retroarch") !== -1 ||
            cap.indexOf("retroarch") !== -1 ||
            cls.indexOf("snes9x") !== -1 ||
            cap.indexOf("snes9x") !== -1 ||
            cls.indexOf("emuhawk") !== -1 ||
            cls.indexOf("bizhawk") !== -1 ||
            cap.indexOf("bizhawk") !== -1 ||
            cap.indexOf("emuhawk") !== -1
        )) {{
            emuWin = w;
            continue;
        }}
    }}

    const refWin = emuWin || trkWin || timerWin || backdropWin;
    if (!refWin) return;
    const area = workspace.clientArea({area_enum}, refWin);
    const sw = Math.round(area.width);
    const sh = Math.round(area.height);
    const ax = Math.round(area.x);
    const ay = Math.round(area.y);

    let layout = {json.dumps(layout)};
    if (layout === "auto") {{
        layout = (sw >= 1600) ? "docked_tracker_left" : "handheld_tracker_left";
    }}

    let emuG, trkG, fsEmu = false;
    const emuRatio = {emu_ratio:.4f};
    if (layout === "docked_emu_left") {{
        const ew = Math.round(sw * emuRatio);
        emuG = {{ x: ax, y: ay, width: ew, height: sh }};
        trkG = {{ x: ax + ew, y: ay, width: sw - ew, height: sh }};
    }} else if (layout === "docked_tracker_left") {{
        const ew = Math.round(sw * emuRatio);
        const tw = sw - ew;
        trkG = {{ x: ax, y: ay, width: tw, height: sh }};
        emuG = {{ x: ax + tw, y: ay, width: ew, height: sh }};
    }} else if (layout === "handheld_emu_left") {{
        const ew = Math.min(904, Math.round(sw * 0.70625));
        emuG = {{ x: ax, y: ay, width: ew, height: sh }};
        trkG = {{ x: ax + ew, y: ay, width: sw - ew, height: sh }};
    }} else if (layout === "handheld_tracker_left") {{
        const ew = Math.min(904, Math.round(sw * 0.70625));
        const tw = sw - ew;
        trkG = {{ x: ax, y: ay, width: tw, height: sh }};
        emuG = {{ x: ax + tw, y: ay, width: ew, height: sh }};
    }} else if (layout === "split_50_emu_left") {{
        const hw = Math.floor(sw / 2);
        emuG = {{ x: ax, y: ay, width: hw, height: sh }};
        trkG = {{ x: ax + hw, y: ay, width: sw - hw, height: sh }};
    }} else if (layout === "split_50_tracker_left") {{
        const hw = Math.floor(sw / 2);
        trkG = {{ x: ax, y: ay, width: hw, height: sh }};
        emuG = {{ x: ax + hw, y: ay, width: sw - hw, height: sh }};
    }} else if (layout === "overlay_tracker_left") {{
        const tw = Math.min(360, Math.round(sw * 0.22));
        const th = Math.min(sh - 32, 1080);
        emuG = {{ x: ax, y: ay, width: sw, height: sh }};
        trkG = {{ x: ax + 12, y: ay + 16, width: tw, height: th }};
        if (trkWin) {{
            trkWin.minimized = false;
            trkWin.keepAbove = true;
            trkWin.opacity = 0.82;
            trkWin.frameGeometry = trkG;
            workspace.raiseWindow(trkWin);
        }}
        return;
    }} else if (layout === "handheld_fullscreen") {{
        emuG = {{ x: ax, y: ay, width: sw, height: sh }};
        trkG = {{ x: ax, y: ay, width: sw, height: sh }};
        fsEmu = true;
    }} else {{
        const ew = Math.round(sw * 0.61);
        emuG = {{ x: ax, y: ay, width: ew, height: sh }};
        trkG = {{ x: ax + ew, y: ay, width: sw - ew, height: sh }};
    }}

    if (backdropWin) {{
        const fs = workspace.clientArea(KWin.FullScreenArea, backdropWin);
        backdropWin.minimized = false;
        backdropWin.noBorder = true;
        backdropWin.keepAbove = false;
        backdropWin.keepBelow = true;
        backdropWin.skipTaskbar = true;
        backdropWin.skipPager = true;
        backdropWin.fullScreen = true;
        backdropWin.frameGeometry = {{ x: Math.round(fs.x), y: Math.round(fs.y), width: Math.round(fs.width), height: Math.round(fs.height) }};
    }}

    if (trkWin) {{
        trkWin.minimized = false;
        trkWin.setMaximize(false, false);
        trkWin.noBorder = {borderless};
        trkWin.keepAbove = false;
        const minW = (trkWin.minSize && trkWin.minSize.width) ? Math.round(trkWin.minSize.width) : 0;
        if (!fsEmu && minW > trkG.width && minW < sw - 400) {{
            if (trkG.x > emuG.x) {{
                emuG.width = sw - minW;
                trkG.x = ax + emuG.width;
                trkG.width = minW;
            }} else {{
                trkG.width = minW;
                emuG.x = ax + minW;
                emuG.width = sw - minW;
            }}
        }}
        trkWin.frameGeometry = trkG;
    }}

    if (emuWin) {{
        emuWin.minimized = false;
        emuWin.setMaximize(false, false);
        emuWin.noBorder = {borderless};
        emuWin.keepAbove = false;
        emuWin.frameGeometry = emuG;
        workspace.activeWindow = emuWin;
    }}

    if (timerWin) {{
        const tw = Math.round(timerWin.frameGeometry.width) || 296;
        const th = Math.round(timerWin.frameGeometry.height) || 64;
        timerWin.minimized = false;
        timerWin.noBorder = true;
        timerWin.keepAbove = true;
        timerWin.skipTaskbar = true;
        timerWin.skipPager = true;
        timerWin.frameGeometry = {{
            x: emuG.x + emuG.width - tw - 12,
            y: emuG.y + emuG.height - th - 14,
            width: tw,
            height: th
        }};
        workspace.raiseWindow(timerWin);
    }}

    if (apOverlayWin) {{
        const ow = Math.round(apOverlayWin.frameGeometry.width) || 390;
        const oh = Math.round(apOverlayWin.frameGeometry.height) || 340;
        apOverlayWin.minimized = false;
        apOverlayWin.noBorder = true;
        apOverlayWin.keepAbove = true;
        apOverlayWin.skipTaskbar = true;
        apOverlayWin.skipPager = true;
        apOverlayWin.frameGeometry = {{
            x: emuG.x + emuG.width - ow - 14,
            y: emuG.y + 14,
            width: ow,
            height: oh
        }};
        workspace.raiseWindow(apOverlayWin);
    }}
}})();
"""


def snap_once(layout: str = "auto", cover_taskbar: bool = True) -> bool:
    if os.name == "nt":
        sx, sy, sw, sh = _win32_screen_rect(cover_taskbar)
        emu_hwnd, trk_hwnd = _win32_find_windows()
        if layout == "overlay_tracker_left":
            import ctypes
            from ctypes import wintypes
            user32 = _win32_configure_user32()
            game_hwnd, trk_hwnd, timer_hwnd = _win32_find_overlay_windows()
            if game_hwnd:
                fs_w = user32.GetSystemMetrics(0)
                fs_h = user32.GetSystemMetrics(1)
                _win32_make_borderless_fullscreen(game_hwnd, 0, 0, fs_w, fs_h)
            if trk_hwnd:
                tw = min(340, max(260, int(round(sw * 0.16))))
                th = min(sh - 32, 1080)
                _win32_snap_overlay_tracker(trk_hwnd, sx + 12, sy + 16, tw, th, alpha=210)
            if timer_hwnd:
                user32.SetWindowPos(timer_hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            return bool(game_hwnd or trk_hwnd)
        geo = compute_geometries(sw, sh, layout)
        if emu_hwnd:
            ex, ey, ew, eh = geo["emu"]
            _win32_snap_window(emu_hwnd, sx + ex, sy + ey, ew, eh)
        if trk_hwnd:
            tx, ty, tw, th = geo["trk"]
            _win32_snap_window(trk_hwnd, sx + tx, sy + ty, tw, th)
        return bool(emu_hwnd or trk_hwnd)
    script = _build_kwin_js(layout, cover_taskbar=cover_taskbar)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".js", prefix="kwin_snap_", delete=False) as f:
            f.write(script)
            tmp_path = f.name
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", PLUGIN_NAME],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        res = subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "loadScript", tmp_path, PLUGIN_NAME],
                             capture_output=True, text=True, timeout=5)
        if res.returncode != 0:
            return False
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "start"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        time.sleep(0.15)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", PLUGIN_NAME],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        return True
    except Exception:
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def install_timer_pin() -> bool:
    """Keep a tiny KWin hook loaded so clicking RetroArch/PopTracker immediately re-raises the Timer."""
    if os.name == "nt":
        return True
    pin_js = """
(function() {
    function raiseTimer() {
        const wins = workspace.windowList();
        for (let i = 0; i < wins.length; i++) {
            const w = wins[i];
            if (!w) continue;
            const cls = String(w.resourceClass || "").toLowerCase();
            const cap = String(w.caption || "").toLowerCase();
            if (cls.indexOf("snes-timer") !== -1 || cap === "snes_rando_timer" ||
                cls.indexOf("snes-rando-ap-overlay") !== -1 || cap === "snes_rando_ap_overlay") {
                w.keepAbove = true;
                workspace.raiseWindow(w);
            }
        }
    }
    workspace.windowActivated.connect(raiseTimer);
    raiseTimer();
})();
"""
    pin_path = os.path.join(tempfile.gettempdir(), "kwin_snes_timer_pin.js")
    try:
        with open(pin_path, "w", encoding="utf-8") as f:
            f.write(pin_js)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", PIN_PLUGIN_NAME],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        res = subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "loadScript", pin_path, PIN_PLUGIN_NAME],
                             capture_output=True, text=True, timeout=5)
        if res.returncode != 0:
            return False
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "start"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return True
    except Exception:
        return False


def unload_timer_pin() -> None:
    if os.name == "nt":
        return
    subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", PIN_PLUGIN_NAME],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)


def snap_watch(layout: str = "auto", cover_taskbar: bool = True, duration: float = 20.0, interval: float = 0.8) -> None:
    if cover_taskbar:
        hide_plasma_panel()
    install_timer_pin()
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        snap_once(layout, cover_taskbar=cover_taskbar)
        time.sleep(interval)


if __name__ == "__main__":
    lay = sys.argv[1] if len(sys.argv) > 1 else "auto"
    cover = "--windowed" not in sys.argv
    if "--watch" in sys.argv:
        idx = sys.argv.index("--watch")
        dur = float(sys.argv[idx + 1]) if idx + 1 < len(sys.argv) else 20.0
        snap_watch(lay, cover_taskbar=cover, duration=dur)
    else:
        sys.exit(0 if snap_once(lay, cover_taskbar=cover) else 1)
