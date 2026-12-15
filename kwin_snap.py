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
TASKBAR_MARKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".taskbar-restore")
PREFS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "launcher-prefs.json")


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
    """Switch KDE Plasma panel to autohide during fullscreen borderless sessions (like Windows SetTaskbarAutoHide)."""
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
    """Restore KDE Plasma panel hiding to 'none' if we hid it."""
    if not os.path.isfile(TASKBAR_MARKER):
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
    """Detect primary screen width and height on KDE Plasma 6 Wayland."""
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
