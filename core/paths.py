#!/usr/bin/env python3
"""Cross-platform path constants and detached process helpers for Rando Launcher."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_VERSION = "0.1"

SCRIPT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = (
    SCRIPT_DIR.parent
    if SCRIPT_DIR.name in ("snes-randomizer-launcher", "randolauncher") and (SCRIPT_DIR.parent / "A Link to the Past").is_dir()
    else SCRIPT_DIR
)
BIN_DIR = APP_DIR / "bin"
PREFS_PATH = APP_DIR / "launcher-prefs.json"
MACHINE_PATHS_PATH = APP_DIR / "machine_paths.json"
SYNC_MANIFEST_PATH = APP_DIR / ".sync-manifest.json"
LAST_SESSION_PATH = APP_DIR / "last-session.json"
RUNS_PATH = APP_DIR / "runs.json"
STATE_PATH = APP_DIR / "timer-state.json"
AP_ROOMS_PATH = APP_DIR / "ap-rooms.json"
MSU_DIR = APP_DIR / "MSU-1 Packs"
MSU_ACTIVE_PATH = APP_DIR / ".msu-active.json"
PRESETS_TRACKED_PATH = SCRIPT_DIR / "alttpr-presets.json"
PRESETS_DECK_PATH = APP_DIR / "alttpr-presets-deck.json"
RA_APPEND_CFG = APP_DIR / "retroarch-rando.cfg"
ICON_PATH = SCRIPT_DIR / ("rando-launcher.ico" if os.name == "nt" else "rando-launcher.png")
TIMER_PATH = SCRIPT_DIR / "rando_timer.py"
AP_OVERLAY_PATH = SCRIPT_DIR / "ap-overlay.py"
SPLIT_EDITOR_PATH = SCRIPT_DIR / "split_editor.py"
SNAPPER_PATH = SCRIPT_DIR / "kwin_snap.py"
ROLLER_PATH = SCRIPT_DIR / "seed_roller.py"

try:
    from emulator_settings import detect_os_profile, load_machine_paths, resolve_logical_path
    _MACHINE_PATHS = load_machine_paths(create_if_missing=True, path_file=MACHINE_PATHS_PATH)
    OS_PROFILE = _MACHINE_PATHS.get("profile", detect_os_profile())
    POPTRACKER_CFG = resolve_logical_path("poptracker_cfg", path_file=MACHINE_PATHS_PATH)
    POPTRACKER_BIN = resolve_logical_path("poptracker", path_file=MACHINE_PATHS_PATH)
    SNI_BIN = resolve_logical_path("sni", path_file=MACHINE_PATHS_PATH)
    SNES9X_BIN = resolve_logical_path("snes9x_nwa", path_file=MACHINE_PATHS_PATH)
    ARCHIPELAGO_BIN = resolve_logical_path("archipelago", path_file=MACHINE_PATHS_PATH)
    RA_CORES_DIR = resolve_logical_path("retroarch_cores", path_file=MACHINE_PATHS_PATH)
    BIZHAWK_BIN = resolve_logical_path("bizhawk", path_file=MACHINE_PATHS_PATH)
except Exception:
    OS_PROFILE = "windows" if os.name == "nt" else "linux"
    if os.name == "nt":
        POPTRACKER_CFG = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "PopTracker" / "PopTracker.json"
        POPTRACKER_BIN = APP_DIR / "tools" / "poptracker" / "poptracker.exe"
        SNI_BIN = APP_DIR / "tools" / "sni" / "sni.exe"
        SNES9X_BIN = APP_DIR / "tools" / "snes9x-1.63-nwa-win32-x64" / "snes9x-x64.exe"
        _AP_CANDIDATES = [
            Path(r"C:\ProgramData\Archipelago\ArchipelagoSNIClient.exe"),
            Path(r"C:\ProgramData\Archipelago\ArchipelagoLauncher.exe"),
        ]
        ARCHIPELAGO_BIN = next((p for p in _AP_CANDIDATES if p.is_file()), _AP_CANDIDATES[0])
        RA_CORES_DIR = Path(r"C:\RetroArch-Win64\cores")
        BIZHAWK_BIN = APP_DIR / "tools" / "BizHawk" / "EmuHawk.exe"
    else:
        POPTRACKER_CFG = Path.home() / ".config" / "PopTracker" / "PopTracker.json"
        POPTRACKER_BIN = BIN_DIR / "PopTracker.AppImage"
        SNI_BIN = BIN_DIR / "sni"
        SNES9X_BIN = BIN_DIR / "snes9x"
        _AP_CANDIDATES = [
            Path.home() / "Games" / "Archipelago.AppImage",
            Path.home() / "Applications" / "Archipelago_0.6.6_linux-x86_64.AppImage",
            *sorted((Path.home() / "Applications").glob("Archipelago*.AppImage")),
            *sorted((Path.home() / "Games").glob("Archipelago*.AppImage")),
        ]
        ARCHIPELAGO_BIN = next((p for p in _AP_CANDIDATES if p.is_file()), _AP_CANDIDATES[0])
        RA_CORES_DIR = Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "cores"
        BIZHAWK_BIN = Path.home() / "Games" / "BizHawk" / "EmuHawkMono.sh"

BIZHAWK_CMD = (
    [str(BIZHAWK_BIN)]
    if os.name == "nt"
    else [
        str(Path.home() / ".local" / "bin" / "distrobox-enter"),
        "BizHawkDistro",
        "--",
        str(BIZHAWK_BIN),
    ]
)


def _win_pythonw() -> str:
    if os.name == "nt":
        pw = Path(sys.executable).with_name("pythonw.exe")
        if pw.is_file():
            return str(pw)
    return sys.executable


def _popen_detached(cmd: list[str], **extra) -> subprocess.Popen:
    kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    kwargs.update(extra)
    if os.name == "nt":
        kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        kwargs.setdefault("start_new_session", True)
    return subprocess.Popen(cmd, **kwargs)


def open_path_native(target: str) -> None:
    if os.name == "nt":
        os.startfile(target)
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

