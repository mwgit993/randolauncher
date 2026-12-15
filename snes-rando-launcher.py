#!/usr/bin/env python3
"""SNES Randomizer Launcher — Steam Deck (SteamOS / KDE Plasma 6) Port.

Features:
- Dark obsidian (#10131B) + card (#191E2A) + SNES indigo (#8B7CF6) Qt6 UI
- Auto-discovers installed PopTracker packs (.zip & folders, JSONC-safe)
- RetroArch (Flatpak/EmuDeck) + Linux SNI UDP 55355 zero-Lua auto-tracking (plus BizHawk option)
- Docked (>=1600px) & Handheld (1280x800) layout presets + KWin 6 Wayland snapping
- Transparent floating 00:00 timer with tap-to-start/pause & retro SNES × Close All button
- One-click ALTTPR Seed Roller (roll_alttpr.py + pyz3r, Celes sprite default)
- Run History & PB Tracker (runs.json)
- MSU-1 Custom Soundtrack selector (zero-space symlinks via .msu-active.json)
- Archipelago Multiworld Quick-Launcher (ap-rooms.json + Archipelago AppImage SNI Client)
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from archipelago_hub import ArchipelagoHubDialog
from base_rom_vault import BaseRomVaultDialog, check_celeste_everest_status
from emulator_settings import TabbedSettingsDialog, write_retroarch_rando_cfg
from game_catalog import (
    GameCatalogDialog,
    SNES_CATALOG,
    boxart_cache_path,
    default_core_for_game,
    make_fallback_boxart,
    rom_exts_for_game,
)
from kwin_snap import compute_geometries, detect_screen_size
from rando_sync import DEFAULT_SYNC_DIR, get_syncthing_status, run_sync
from seed_roller import (
    can_roll_game,
    detect_default_base_rom,
    get_roller_spec,
    load_roller_prefs,
    roll_game_seed,
    save_roller_prefs,
)

SCRIPT_DIR = Path(__file__).resolve().parent
APP_DIR = (
    SCRIPT_DIR.parent
    if SCRIPT_DIR.name == "snes-randomizer-launcher" and (SCRIPT_DIR.parent / "A Link to the Past").is_dir()
    else SCRIPT_DIR
)
BIN_DIR = APP_DIR / "bin"
PREFS_PATH = APP_DIR / "launcher-prefs.json"
RUNS_PATH = APP_DIR / "runs.json"
STATE_PATH = APP_DIR / "timer-state.json"
AP_ROOMS_PATH = APP_DIR / "ap-rooms.json"
MSU_DIR = APP_DIR / "MSU-1 Packs"
MSU_ACTIVE_PATH = APP_DIR / ".msu-active.json"
PRESETS_TRACKED_PATH = SCRIPT_DIR / "alttpr-presets.json"
PRESETS_DECK_PATH = APP_DIR / "alttpr-presets-deck.json"
RA_APPEND_CFG = APP_DIR / "retroarch-rando.cfg"
ICON_PATH = SCRIPT_DIR / ("snes-rando.ico" if os.name == "nt" else "snes-rando.png")
TIMER_PATH = SCRIPT_DIR / "snes-timer.py"
AP_OVERLAY_PATH = SCRIPT_DIR / "ap-overlay.py"
SPLIT_EDITOR_PATH = SCRIPT_DIR / "split_editor.py"
SNAPPER_PATH = SCRIPT_DIR / "kwin_snap.py"
ROLLER_PATH = SCRIPT_DIR / "roll_alttpr.py"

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

BIZHAWK_CMD = [
    str(Path.home() / ".local" / "bin" / "distrobox-enter"),
    "BizHawkDistro",
    "--",
    str(Path.home() / "Games" / "BizHawk" / "EmuHawkMono.sh"),
]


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

GAME_FILTERS = [
    "All SNES Games",
    "A Link to the Past",
    "Super Metroid",
    "SMZ3",
    "Super Mario World",
    "Super Mario RPG",
    "Soul Blazer",
    "Mega Man X",
    "Illusion of Gaia",
    "Secret of Mana",
]

LAYOUT_OPTIONS = [
    ("auto", "Auto (PopTracker Left 39% | Game Right 61%)"),
    ("handheld_tracker_left", "Handheld Split — PopTracker Left (376) | Emulator Right (904)"),
    ("handheld_emu_left", "Handheld Split — Emulator Left (904) | PopTracker Right (376)"),
    ("docked_emu_left", "Docked Side-by-Side — Emulator Left (61%) | PopTracker Right (39%)"),
    ("docked_tracker_left", "Docked Side-by-Side — PopTracker Left (39%) | Emulator Right (61%)"),
    ("handheld_fullscreen", "Handheld Fullscreen + Quick-Switch (1280×800 Emu, Tracker behind)"),
    ("split_50_tracker_left", "50 / 50 Split — PopTracker Left | Emulator Right"),
    ("split_50_emu_left", "50 / 50 Split — Emulator Left | PopTracker Right"),
]

EMULATOR_OPTIONS = (
    [
        ("snes9x_nwa", "Snes9x-nwa (SNI Auto-Tracking, Recommended)"),
        ("retroarch_bsnes_mercury", "RetroArch — bsnes-mercury"),
        ("retroarch_snes9x", "RetroArch — snes9x"),
    ]
    if os.name == "nt"
    else [
        ("retroarch_bsnes_mercury", "RetroArch — bsnes-mercury (SNI Auto-Tracking, Recommended)"),
        ("retroarch_bsnes", "RetroArch — bsnes"),
        ("retroarch_snes9x", "RetroArch — snes9x"),
        ("bizhawk", "BizHawk (Distrobox)"),
    ]
)

DARK_QSS = """
* {
    outline: none;
}
QWidget {
    background-color: #0E1118;
    color: #EAECEF;
    font-family: "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #161B26;
    border: 1px solid #263044;
    border-radius: 12px;
}
QLabel {
    background-color: transparent;
}
QLabel#Title {
    font-size: 19px;
    font-weight: 700;
    color: #F4F6FB;
    letter-spacing: 0.2px;
}
QLabel#Subtitle {
    font-size: 11px;
    color: #8895B0;
}
QLabel#FieldLabel {
    color: #AEB9CE;
    font-weight: 600;
    font-size: 12px;
    padding-right: 4px;
}
QComboBox, QLineEdit {
    background-color: #10141E;
    color: #EEF1F8;
    border: 1px solid #2B354B;
    border-radius: 8px;
    padding: 7px 11px;
    min-height: 22px;
}
QComboBox:hover, QLineEdit:hover, QComboBox:focus, QLineEdit:focus {
    border-color: #8B7CF6;
    background-color: #131825;
}
QComboBox:disabled, QLineEdit:disabled {
    background-color: #0D1018;
    color: #556078;
    border: 1px solid #1E2536;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border-left: 1px solid #232C3F;
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
    background-color: #171D2B;
}
QComboBox::down-arrow {
    width: 0px;
    height: 0px;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid #9AA7C2;
}
QComboBox QAbstractItemView {
    background-color: #161B26;
    color: #EEF1F8;
    selection-background-color: #7C6CF6;
    selection-color: #FFFFFF;
    border: 1px solid #35415C;
    border-radius: 6px;
    padding: 4px;
}
QPushButton {
    background-color: #202738;
    color: #E5E9F4;
    border: 1px solid #323D57;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2A3349;
    border-color: #8B7CF6;
    color: #FFFFFF;
}
QPushButton:pressed {
    background-color: #1B2130;
}
QPushButton#Primary {
    background-color: #7C6CF6;
    color: #FFFFFF;
    border: 1px solid #9B8EFA;
    border-radius: 9px;
    padding: 10px 24px;
    font-size: 14px;
    font-weight: 700;
}
QPushButton#Primary:hover {
    background-color: #8F81FA;
    border-color: #B4AAFC;
}
QPushButton#Primary:pressed {
    background-color: #6B5CE0;
}
QPushButton#Danger {
    background-color: #3D1922;
    color: #FF9AA6;
    border: 1px solid #8A2C3B;
    border-radius: 9px;
    padding: 10px 18px;
    font-weight: 700;
}
QPushButton#Danger:hover {
    background-color: #C4303E;
    color: #FFFFFF;
    border-color: #EB5462;
}
QPushButton#Danger:pressed {
    background-color: #9E2430;
}
QPushButton#HeaderBtn {
    background-color: #1A2030;
    color: #D7DEF0;
    border: 1px solid #2E3850;
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#HeaderBtn:hover {
    background-color: #262F45;
    border-color: #8B7CF6;
    color: #FFFFFF;
}
QPushButton#HeaderBtn:disabled {
    background-color: #131722;
    color: #556078;
    border: 1px solid #202738;
}
QSpinBox {
    background-color: #10141E;
    color: #EAECEF;
    border: 1px solid #2D364D;
    border-radius: 7px;
    padding: 5px 10px;
}
QSpinBox:focus {
    border-color: #8B7CF6;
}
QCheckBox {
    spacing: 9px;
    color: #D5DCEA;
    background-color: transparent;
    padding: 2px 0px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #3D4966;
    background-color: #10141E;
}
QCheckBox::indicator:hover {
    border-color: #8B7CF6;
}
QCheckBox::indicator:checked {
    background-color: #7C6CF6;
    border-color: #9B8EFA;
}
QTableWidget {
    background-color: #10141E;
    alternate-background-color: #151A26;
    color: #EAECEF;
    gridline-color: #232B3D;
    border: 1px solid #263044;
    border-radius: 8px;
}
QHeaderView::section {
    background-color: #1A2030;
    color: #AEB9CE;
    padding: 7px;
    border: none;
    border-bottom: 1px solid #263044;
    font-weight: 600;
}
QDialog {
    background-color: #0E1118;
}
QTabWidget::pane {
    border: 1px solid #263044;
    border-radius: 8px;
    background-color: #121622;
    padding: 4px;
}
QTabBar::tab {
    background-color: #10141E;
    color: #9AA7C2;
    border: 1px solid #263044;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 8px 16px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #161B26;
    color: #F4F6FB;
    border-color: #8B7CF6;
}
"""


def strip_jsonc(raw: str) -> str:
    """Strip // and /* */ comments and trailing commas from JSONC manifests."""
    # Remove block comments
    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
    # Remove // comments not inside quotes
    lines = []
    for line in raw.splitlines():
        in_str = False
        esc = False
        out = []
        i = 0
        while i < len(line):
            ch = line[i]
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\" and in_str:
                out.append(ch)
                esc = True
            elif ch == '"':
                in_str = not in_str
                out.append(ch)
            elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                break
            else:
                out.append(ch)
            i += 1
        lines.append("".join(out))
    cleaned = "\n".join(lines)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned


def load_json_file(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def save_json_file(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def discover_poptracker_packs() -> list[dict]:
    """Auto-discover PopTracker packs (.zip and directories) across standard locations."""
    search_dirs = [
        APP_DIR / "tools" / "poptracker" / "packs",
        Path.home() / "Documents" / "My Games" / "emu" / "poptracker" / "packs",
        Path.home() / "PopTracker" / "packs",
        Path.home() / ".local" / "share" / "PopTracker" / "packs",
        BIN_DIR / "packs",
    ]
    found: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    def parse_manifest(raw_bytes: bytes, pack_path: Path) -> None:
        try:
            text = strip_jsonc(raw_bytes.decode("utf-8-sig", errors="replace"))
            m = json.loads(text)
        except Exception:
            return
        name = m.get("name") or pack_path.stem
        uid = m.get("package_uid") or m.get("uid") or pack_path.stem
        version = str(m.get("package_version") or m.get("version") or "")
        variants = m.get("variants") or {}
        if isinstance(variants, dict) and variants:
            for vkey, vmeta in variants.items():
                disp = vmeta.get("display_name", vkey) if isinstance(vmeta, dict) else str(vkey)
                dedup = (str(pack_path.resolve()), vkey)
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                label = f"{name} — {disp}" if disp != name else name
                found.append({
                    "label": label,
                    "name": name,
                    "path": str(pack_path),
                    "uid": uid,
                    "variant": vkey,
                    "version": version,
                })
        else:
            dedup = (str(pack_path.resolve()), "")
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                found.append({
                    "label": name,
                    "name": name,
                    "path": str(pack_path),
                    "uid": uid,
                    "variant": "",
                    "version": version,
                })

    for d in search_dirs:
        if not d.is_dir():
            continue
        for entry in sorted(d.iterdir()):
            if entry.is_file() and entry.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(entry, "r") as z:
                        manifests = [n for n in z.namelist() if n.endswith("manifest.json")]
                        if manifests:
                            manifests.sort(key=len)
                            parse_manifest(z.read(manifests[0]), entry)
                except Exception:
                    continue
            elif entry.is_dir():
                mf = entry / "manifest.json"
                if mf.is_file():
                    parse_manifest(mf.read_bytes(), entry)

    found.sort(key=lambda p: p["label"].lower())
    return found


def infer_game_from_rom(rom_path: Path) -> str:
    low = str(rom_path).lower()
    if any(k in low for k in ("link to the past", "alttp", "keysanity", "ganon", "zelda")):
        return "A Link to the Past"
    if "soul blazer" in low or "soulblazer" in low:
        return "Soul Blazer"
    if "mega man" in low or "megaman" in low or "mmx" in low:
        return "Mega Man X"
    if "mario" in low or "smw" in low:
        return "Super Mario World"
    if "gaia" in low:
        return "Illusion of Gaia"
    return "All SNES Games"


def best_pack_for_game(game: str, packs: list[dict], prefs: dict) -> int:
    if not packs:
        return -1
    # Check remembered preference first
    saved = prefs.get("game_packs", {}).get(game)
    if saved:
        for i, p in enumerate(packs):
            if p["path"] == saved.get("path") and p["variant"] == saved.get("variant"):
                return i

    # Smart auto-match
    g = game.lower()
    keywords = {
        "a link to the past": ["link to the past", "alttp"],
        "soul blazer": ["soul blazer", "soulblazer"],
        "mega man x": ["mega man", "mmx"],
        "super mario world": ["mario world", "smw"],
        "illusion of gaia": ["gaia"],
    }.get(g, [])

    candidates = []
    for i, p in enumerate(packs):
        hay = f"{p['label']} {p['uid']} {p['path']}".lower()
        if any(k in hay for k in keywords):
            score = 10
            if g == "a link to the past" and "snes" in p["variant"].lower() and "race" not in p["variant"].lower():
                score += 20
            if g == "soul blazer" and "items_equipment-map_simple" == p["variant"]:
                score += 15
            candidates.append((score, i))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][1]
    return 0


def pick_file_native(parent, title: str, start_dir: str, qt_filter: str, kdialog_filter: str = "") -> str:
    """Use KDE's native Dolphin file picker (kdialog) on Linux so all drives & Places show up."""
    kdialog = shutil.which("kdialog")
    if kdialog and os.name != "nt":
        try:
            cmd = [kdialog, "--title", title, "--getopenfilename", start_dir]
            if kdialog_filter:
                cmd.append(kdialog_filter)
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0:
                return res.stdout.strip()
            return ""
        except Exception:
            pass
    path, _ = QFileDialog.getOpenFileName(parent, title, start_dir, qt_filter)
    return path or ""


def pick_dir_native(parent, title: str, start_dir: str) -> str:
    """Use KDE's native Dolphin folder picker (kdialog) on Linux so all drives & Places show up."""
    kdialog = shutil.which("kdialog")
    if kdialog and os.name != "nt":
        try:
            res = subprocess.run([kdialog, "--title", title, "--getexistingdirectory", start_dir], capture_output=True, text=True)
            if res.returncode == 0:
                return res.stdout.strip()
            return ""
        except Exception:
            pass
    return QFileDialog.getExistingDirectory(parent, title, start_dir) or ""


def scan_roms(game_filter: str) -> list[Path]:
    exts = {".sfc", ".smc", ".nes", ".gb", ".gbc", ".gba", ".z64", ".n64", ".v64", ".md", ".gen", ".chd", ".cue", ".iso", ".pbp"}
    dirs: list[Path] = []
    if game_filter == "All SNES Games":
        for g in GAME_FILTERS[1:]:
            d = APP_DIR / g
            if d.is_dir():
                dirs.append(d)
        # Also include Desktop ALttP folder if present
        desk_alttp = Path.home() / "Desktop" / "Emulation & Randomizers" / "A Link to the Past Randomizer ROMs"
        if desk_alttp.is_dir():
            dirs.append(desk_alttp)
    else:
        cand_names = [game_filter]
        for entry in SNES_CATALOG:
            if entry.title.lower() == game_filter.lower() or entry.category.lower() == game_filter.lower():
                if entry.category not in cand_names:
                    cand_names.append(entry.category)
                if entry.title not in cand_names:
                    cand_names.append(entry.title)
        for cname in cand_names:
            d = APP_DIR / cname
            if d.is_dir() and d not in dirs:
                dirs.append(d)
        if any("link to the past" in c.lower() for c in cand_names):
            desk_alttp = Path.home() / "Desktop" / "Emulation & Randomizers" / "A Link to the Past Randomizer ROMs"
            if desk_alttp.is_dir():
                dirs.append(desk_alttp)

    roms: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        for root_dir, _, files in os.walk(d):
            for fn in files:
                p = Path(root_dir) / fn
                if p.suffix.lower() in exts:
                    key = str(p.resolve())
                    if key not in seen:
                        seen.add(key)
                        roms.append(p)
    roms.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return roms


def list_msu_packs() -> list[Path]:
    if not MSU_DIR.is_dir():
        return []
    packs = []
    for d in sorted(MSU_DIR.iterdir()):
        if d.is_dir() and any(f.suffix.lower() == ".pcm" for f in d.iterdir() if f.is_file()):
            packs.append(d)
    return packs


def cleanup_msu_links() -> None:
    active = load_json_file(MSU_ACTIVE_PATH, [])
    for p_str in active:
        p = Path(p_str)
        try:
            if p.is_symlink() or p.is_file():
                p.unlink()
        except OSError:
            pass
    try:
        if MSU_ACTIVE_PATH.is_file():
            MSU_ACTIVE_PATH.unlink()
    except OSError:
        pass


def apply_msu_pack(rom_path: Path, msu_choice: str) -> None:
    cleanup_msu_links()
    if not msu_choice or msu_choice == "None":
        return
    packs = list_msu_packs()
    if not packs:
        return
    if msu_choice == "Random Installed Pack":
        pack_dir = random.choice(packs)
    else:
        pack_dir = MSU_DIR / msu_choice
        if not pack_dir.is_dir():
            return

    rom_dir = rom_path.parent
    rom_base = rom_path.stem
    created: list[str] = []

    # Create empty <RomBase>.msu if pack has one or touch a marker
    msu_target = rom_dir / f"{rom_base}.msu"
    src_msus = [f for f in pack_dir.iterdir() if f.is_file() and f.suffix.lower() == ".msu"]
    if not msu_target.exists():
        if src_msus:
            os.symlink(src_msus[0], msu_target)
        else:
            msu_target.write_bytes(b"")
        created.append(str(msu_target))

    for f in pack_dir.iterdir():
        if f.is_file() and f.suffix.lower() == ".pcm":
            m = re.search(r"-(\d+)\.pcm$", f.name, re.IGNORECASE)
            if not m:
                continue
            track_num = m.group(1)
            dst = rom_dir / f"{rom_base}-{track_num}.pcm"
            if not dst.exists():
                os.symlink(f, dst)
                created.append(str(dst))

    save_json_file(MSU_ACTIVE_PATH, created)


def update_poptracker_config(pack: dict | None, at_uri: str | None = None, at_slot: str | None = None) -> None:
    cfg = load_json_file(POPTRACKER_CFG, {})
    if pack:
        cfg["pack"] = {
            "path": pack["path"],
            "uid": pack["uid"],
            "variant": pack["variant"],
            "version": pack["version"],
        }
    if at_uri is not None:
        cfg["at_uri"] = at_uri
    if at_slot is not None:
        cfg["at_slot"] = at_slot
    save_json_file(POPTRACKER_CFG, cfg)


def close_all_apps() -> None:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for img in ("snes9x-x64.exe", "snes9x.exe", "retroarch.exe", "EmuHawk.exe", "poptracker.exe", "ArchipelagoSNIClient.exe"):
            subprocess.run(["taskkill", "/IM", img], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        time.sleep(0.35)
        for img in ("snes9x-x64.exe", "snes9x.exe", "retroarch.exe", "poptracker.exe", "sni.exe"):
            subprocess.run(["taskkill", "/F", "/IM", img], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        try:
            from kwin_snap import restore_plasma_panel
            restore_plasma_panel()
        except Exception:
            pass
        try:
            run_sync()
        except Exception:
            pass
        return
    # Close PopTracker gracefully via KWin first so SDL2/OpenGL exits cleanly without a crash dialog
    import tempfile
    js = """
(function() {
    const wins = workspace.windowList();
    for (let i = 0; i < wins.length; i++) {
        const w = wins[i];
        if (!w) continue;
        const cls = String(w.resourceClass || "").toLowerCase();
        const cap = String(w.caption || "").toLowerCase();
        if (cls.indexOf("poptracker") !== -1 || cap.indexOf("poptracker") !== -1) {
            w.closeWindow();
        }
    }
})();
"""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".js", prefix="kwin_close_pt_", delete=False) as f:
            f.write(js)
            tmp = f.name
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "loadScript", tmp, "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "start"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        time.sleep(0.45)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except Exception:
        pass
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    for pat in (
        "[k]win_snap.py",
        "[s]nes-timer.py",
        "[a]p-overlay.py",
        "[r]etroarch",
        "[E]muHawk.exe",
        "[s]nes9x",
        "[A]rchipelago",
        "[s]ni",
    ):
        subprocess.run(["pkill", "-fi", pat], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if subprocess.run(["pgrep", "-fi", "[p]optracker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        time.sleep(0.3)
        subprocess.run(["pkill", "-fi", "[p]optracker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["flatpak", "kill", "org.libretro.RetroArch"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_rando_timer_pin"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    marker = APP_DIR / ".taskbar-restore"
    if marker.is_file():
        subprocess.run(
            ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
             "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'none';"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            marker.unlink()
        except OSError:
            pass


def ensure_deck_presets() -> dict:
    """Load Steam Deck ALTTPR presets (falling back to tracked alttpr-presets.json with Linux paths)."""
    if PRESETS_DECK_PATH.is_file():
        return load_json_file(PRESETS_DECK_PATH, {})
    base = load_json_file(PRESETS_TRACKED_PATH, {})
    base["output_dir"] = str(APP_DIR / "A Link to the Past")
    if ":\\" in str(base.get("base_rom", "")):
        base["base_rom"] = ""
    save_json_file(PRESETS_DECK_PATH, base)
    return base


class RollWorker(QObject):
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        game_id: str,
        base_roms: dict[str, str],
        settings_values: dict,
        output_dir: Path,
        file_tag: str = "",
    ) -> None:
        super().__init__()
        self.game_id = game_id
        self.base_roms = base_roms
        self.settings_values = settings_values
        self.output_dir = output_dir
        self.file_tag = file_tag

    def run(self) -> None:
        try:
            data = roll_game_seed(
                game_id=self.game_id,
                base_roms=self.base_roms,
                settings_values=self.settings_values,
                output_dir=self.output_dir,
                file_tag=self.file_tag,
            )
            self.finished.emit(data)
        except Exception as exc:
            self.failed.emit(str(exc))


class RollSeedDialog(QDialog):
    def __init__(
        self,
        game_id: str,
        game_title: str,
        web_url: str = "",
        web_label: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        spec = get_roller_spec(game_id)
        if spec is None:
            raise ValueError(f"No seed roller spec for {game_id}")
        self.spec = spec
        self.game_id = game_id
        self.game_title = game_title or spec.title
        self.web_url = web_url
        self.web_label = web_label or "Open Website"
        self.rolled_rom: str | None = None
        self.roller_prefs = load_roller_prefs()
        self.alttp_cfg = ensure_deck_presets() if game_id == "alttp" else {}

        self.setWindowTitle(f"Roll {self.spec.title} Seed")
        self.setMinimumWidth(560)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        sub = QLabel(self.spec.subtitle)
        sub.setObjectName("Subtitle")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        # Base ROM Vault status strip (replaces manual base ROM input rows)
        vault_bar = QFrame()
        vault_bar.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        vb_lay = QHBoxLayout(vault_bar)
        vb_lay.setContentsMargins(10, 7, 10, 7)
        vb_lay.setSpacing(8)
        self.vault_status_lbl = QLabel("")
        self.vault_status_lbl.setWordWrap(True)
        self.vault_status_lbl.setStyleSheet("border: none; font-size: 12px;")
        vb_lay.addWidget(self.vault_status_lbl, 1)
        btn_vault = QPushButton("Base ROM Vault...")
        btn_vault.clicked.connect(self._open_vault)
        vb_lay.addWidget(btn_vault)
        lay.addWidget(vault_bar)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._refresh_vault_status()

        # For ALTTPR, include a quick Preset picker that populates the game-specific fields below
        self.preset_combo: QComboBox | None = None
        self.preset_keys: list[str] = []
        if self.game_id == "alttp":
            self.preset_combo = QComboBox()
            for k, v in self.alttp_cfg.get("presets", {}).items():
                self.preset_keys.append(k)
                self.preset_combo.addItem(v.get("label", k))
            self.preset_combo.addItem("Custom Settings")
            self.preset_combo.currentIndexChanged.connect(self._on_alttp_preset_changed)
            form.addRow("Preset:", self.preset_combo)

        # Game-specific setting controls
        saved_vals = self.roller_prefs.get("game_settings", {}).get(self.game_id, {})
        self.field_widgets: dict[str, QWidget] = {}
        for fld in self.spec.fields:
            val = saved_vals.get(fld.key, fld.default)
            if self.game_id == "alttp" and fld.key == "sprite" and fld.key not in saved_vals:
                val = self.alttp_cfg.get("default_sprite", fld.default)
            if fld.kind == "choice":
                cb = QComboBox()
                for opt_val, opt_lbl in fld.choices:
                    cb.addItem(opt_lbl, opt_val)
                idx = cb.findData(str(val))
                if idx >= 0:
                    cb.setCurrentIndex(idx)
                if fld.tooltip:
                    cb.setToolTip(fld.tooltip)
                form.addRow(fld.label, cb)
                self.field_widgets[fld.key] = cb
            elif fld.kind == "int":
                sb = QSpinBox()
                sb.setRange(fld.min_val, fld.max_val)
                try:
                    sb.setValue(int(val))
                except (TypeError, ValueError):
                    sb.setValue(int(fld.default))
                if fld.tooltip:
                    sb.setToolTip(fld.tooltip)
                form.addRow(fld.label, sb)
                self.field_widgets[fld.key] = sb
            elif fld.kind == "bool":
                chk = QCheckBox(fld.label)
                chk.setChecked(bool(val))
                if fld.tooltip:
                    chk.setToolTip(fld.tooltip)
                form.addRow("", chk)
                self.field_widgets[fld.key] = chk
            else:
                le = QLineEdit(str(val if val is not None else fld.default))
                if fld.tooltip:
                    le.setToolTip(fld.tooltip)
                form.addRow(fld.label, le)
                self.field_widgets[fld.key] = le

        if self.game_id == "alttp" and self.preset_combo is not None and not saved_vals and self.preset_keys:
            self._on_alttp_preset_changed(0)

        lay.addLayout(form)

        self.status_lbl = QLabel(f"Saves into ~/Games/SNES Randomizers/{self.game_title}/")
        self.status_lbl.setObjectName("Subtitle")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        if self.web_url:
            btn_web = QPushButton(f"{self.web_label} ↗")
            btn_web.setToolTip(self.web_url)
            btn_web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.web_url)))
            btns.addWidget(btn_web)
        btns.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_roll = QPushButton("Roll && Patch Seed")
        self.btn_roll.setObjectName("Primary")
        self.btn_roll.clicked.connect(self._start_roll)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_roll)
        lay.addLayout(btns)

    def _on_alttp_preset_changed(self, idx: int) -> None:
        if not (0 <= idx < len(self.preset_keys)):
            return
        preset = self.alttp_cfg.get("presets", {}).get(self.preset_keys[idx], {})
        if not preset:
            return
        for key in ("mode", "goal", "dungeon_items", "weapons"):
            w = self.field_widgets.get(key)
            if isinstance(w, QComboBox) and key in preset:
                ci = w.findData(str(preset[key]))
                if ci >= 0:
                    w.setCurrentIndex(ci)
        for key in ("tower_open", "ganon_open"):
            w = self.field_widgets.get(key)
            if isinstance(w, QSpinBox) and key in preset:
                try:
                    w.setValue(int(preset[key]))
                except (TypeError, ValueError):
                    pass
        w_boots = self.field_widgets.get("starting_boots")
        if isinstance(w_boots, QCheckBox) and "starting_boots" in preset:
            w_boots.setChecked(bool(preset["starting_boots"]))

    def _resolve_base_roms(self) -> tuple[dict[str, str], list]:
        self.roller_prefs = load_roller_prefs()
        found: dict[str, str] = {}
        missing = []
        for req in self.spec.rom_requirements:
            rp = detect_default_base_rom(req, self.roller_prefs).strip()
            if rp and os.path.isfile(rp):
                found[req.key] = rp
            else:
                missing.append(req)
        return found, missing

    def _refresh_vault_status(self) -> None:
        found, missing = self._resolve_base_roms()
        if not missing:
            names = ", ".join(Path(p).name for p in found.values())
            self.vault_status_lbl.setStyleSheet("color: #4ADE80; font-weight: 600; font-size: 12px; border: none;")
            self.vault_status_lbl.setText(f"✓ Base ROM ready: {names}")
        else:
            need = ", ".join(r.label.rstrip(":") for r in missing)
            self.vault_status_lbl.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 12px; border: none;")
            self.vault_status_lbl.setText(f"⚠ Base ROM not linked yet: {need}")

    def _open_vault(self) -> None:
        _found, missing = self._resolve_base_roms()
        focus_key = missing[0].key if missing else (self.spec.rom_requirements[0].key if self.spec.rom_requirements else "")
        BaseRomVaultDialog(focus_key=focus_key, parent=self).exec()
        self._refresh_vault_status()

    def _collect_settings(self) -> dict:
        out: dict = {}
        for fld in self.spec.fields:
            w = self.field_widgets[fld.key]
            if isinstance(w, QComboBox):
                out[fld.key] = w.currentData()
            elif isinstance(w, QSpinBox):
                out[fld.key] = w.value()
            elif isinstance(w, QCheckBox):
                out[fld.key] = w.isChecked()
            elif isinstance(w, QLineEdit):
                out[fld.key] = w.text().strip()
        return out

    def _start_roll(self) -> None:
        base_roms, missing = self._resolve_base_roms()
        if missing:
            ans = QMessageBox.question(
                self,
                "Base ROM Required",
                f"To roll {self.spec.title}, link your clean {missing[0].label.rstrip(':')} in the Base ROM Vault once.\n\n"
                "Open Base ROM Vault now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._open_vault()
                base_roms, missing = self._resolve_base_roms()
            if missing:
                return

        settings_values = self._collect_settings()

        # Persist base ROMs & game settings for next time
        self.roller_prefs.setdefault("base_roms", {}).update(base_roms)
        self.roller_prefs.setdefault("game_settings", {})[self.game_id] = settings_values
        save_roller_prefs(self.roller_prefs)

        file_tag = ""
        if self.game_id == "alttp":
            self.alttp_cfg["base_rom"] = base_roms["alttp_jp"]
            self.alttp_cfg["default_sprite"] = settings_values.get("sprite") or "Celes"
            self.alttp_cfg["default_quickswap"] = bool(settings_values.get("quickswap", True))
            self.alttp_cfg["default_msu1_resume"] = bool(settings_values.get("msu1_resume", True))
            self.alttp_cfg["output_dir"] = str(APP_DIR / self.game_title)
            save_json_file(PRESETS_DECK_PATH, self.alttp_cfg)
            if self.preset_combo is not None and 0 <= self.preset_combo.currentIndex() < len(self.preset_keys):
                pk = self.preset_keys[self.preset_combo.currentIndex()]
                file_tag = self.alttp_cfg.get("presets", {}).get(pk, {}).get("file_tag", "")

        self.btn_roll.setEnabled(False)
        if self.spec.backend == "alttpr":
            self.status_lbl.setText("Rolling seed on alttpr.com and patching ROM... (10-20s)")
        elif self.spec.backend == "varia":
            self.status_lbl.setText("Rolling seed on VARIA Randomizer and applying IPS patch... (5-15s)")
        else:
            self.status_lbl.setText(f"Generating solo {self.spec.title} seed via Archipelago and patching ROM...")

        self.worker = RollWorker(
            game_id=self.game_id,
            base_roms=base_roms,
            settings_values=settings_values,
            output_dir=APP_DIR / self.game_title,
            file_tag=file_tag,
        )
        self.worker.finished.connect(self._on_done)
        self.worker.failed.connect(self._on_err)
        threading.Thread(target=self.worker.run, daemon=True).start()

    def _on_done(self, data: dict) -> None:
        self.rolled_rom = data.get("rom_path")
        lines = [f"Saved: {data.get('filename')}"]
        if data.get("hash"):
            lines.append(f"Seed / Hash: {data.get('hash')}")
        if data.get("summary"):
            lines.append(data["summary"])
        if data.get("url"):
            lines.append(f"Permalink: {data.get('url')}")
        QMessageBox.information(self, "Seed Rolled!", "\n".join(lines))
        self.accept()

    def _on_err(self, msg: str) -> None:
        self.btn_roll.setEnabled(True)
        self.status_lbl.setText("Error rolling seed.")
        QMessageBox.critical(self, "Roll Failed", msg)


class HistoryDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Run History & PB Tracker")
        self.resize(700, 480)
        self.runs = load_json_file(RUNS_PATH, [])
        self.in_progress = load_json_file(STATE_PATH, {})
        if not isinstance(self.in_progress, dict):
            self.in_progress = {}

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # In-Progress Timers section (synced across devices via timer-state.json)
        if self.in_progress:
            ip_card = QFrame()
            ip_card.setStyleSheet(
                "QFrame { background-color: #161B26; border: 1px solid #3B3363; border-radius: 8px; }"
            )
            ip_lay = QVBoxLayout(ip_card)
            ip_lay.setContentsMargins(12, 8, 12, 8)
            ip_lay.setSpacing(4)
            ip_hdr = QLabel("IN-PROGRESS TIMERS  (synced across devices)")
            ip_hdr.setStyleSheet("color: #FBBF24; font-size: 10.5px; font-weight: 700; letter-spacing: 0.5px; border: none;")
            ip_lay.addWidget(ip_hdr)
            for seed, info in sorted(
                self.in_progress.items(),
                key=lambda kv: str(kv[1].get("updated", "")) if isinstance(kv[1], dict) else "",
                reverse=True,
            ):
                if not isinstance(info, dict):
                    continue
                t_str = info.get("formatted") or f"{int(info.get('seconds', 0)) // 60:02d}:{int(info.get('seconds', 0)) % 60:02d}"
                g_str = info.get("game", "SNES")
                u_str = info.get("updated", "")
                row_lbl = QLabel(f"<b>{t_str}</b>  ·  [{g_str}]  {seed}  <span style='color:#8895B0;'>(saved {u_str})</span>")
                row_lbl.setStyleSheet("color: #EAECEF; font-size: 12px; border: none;")
                ip_lay.addWidget(row_lbl)
            lay.addWidget(ip_card)

        top = QHBoxLayout()
        top.addWidget(QLabel("Filter Game:"))
        self.game_combo = QComboBox()
        games = ["All Games"] + sorted({r.get("game", "Unknown") for r in self.runs})
        self.game_combo.addItems(games)
        self.game_combo.currentTextChanged.connect(self._refresh)
        top.addWidget(self.game_combo)
        top.addStretch(1)
        self.stats_lbl = QLabel("")
        self.stats_lbl.setObjectName("FieldLabel")
        top.addWidget(self.stats_lbl)
        lay.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Game", "Seed", "Time"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        self._refresh()

    def _refresh(self) -> None:
        filt = self.game_combo.currentText()
        items = [r for r in self.runs if filt == "All Games" or r.get("game") == filt]
        items = list(reversed(items))
        self.table.setRowCount(len(items))
        secs = [int(r.get("seconds", 0)) for r in items if int(r.get("seconds", 0)) > 0]
        if secs:
            pb = min(secs)
            avg = sum(secs) // len(secs)
            def fmt(s):
                h, m, sc = s // 3600, (s % 3600) // 60, s % 60
                return f"{h}:{m:02d}:{sc:02d}" if h else f"{m:02d}:{sc:02d}"
            self.stats_lbl.setText(f"Runs: {len(items)}  ·  PB: {fmt(pb)}  ·  Avg: {fmt(avg)}")
        else:
            self.stats_lbl.setText(f"Runs: {len(items)}")

        for row, r in enumerate(items):
            self.table.setItem(row, 0, QTableWidgetItem(str(r.get("date", ""))))
            self.table.setItem(row, 1, QTableWidgetItem(str(r.get("game", ""))))
            self.table.setItem(row, 2, QTableWidgetItem(str(r.get("seed", ""))))
            self.table.setItem(row, 3, QTableWidgetItem(str(r.get("time", ""))))


class ArchipelagoDialog(QDialog):
    def __init__(self, packs: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Archipelago Multiworld Quick-Launcher")
        self.resize(620, 440)
        self.packs = packs
        self.rooms: list[dict] = load_json_file(AP_ROOMS_PATH, [])
        self.selected_room: dict | None = None

        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Saved Room:"))
        self.room_combo = QComboBox()
        self.room_combo.currentIndexChanged.connect(self._load_selected)
        top.addWidget(self.room_combo, 1)
        btn_new = QPushButton("+ New")
        btn_new.clicked.connect(self._new_room)
        btn_del = QPushButton("Delete")
        btn_del.clicked.connect(self._delete_room)
        top.addWidget(btn_new)
        top.addWidget(btn_del)
        lay.addLayout(top)

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("archipelago.gg:38281")
        self.slot_edit = QLineEdit()
        self.pw_edit = QLineEdit()
        self.pw_edit.setPlaceholderText("Optional")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Optional Web Room / Tracker URL (opens in browser)")

        rom_row = QHBoxLayout()
        self.rom_edit = QLineEdit()
        btn_rom = QPushButton("Browse...")
        btn_rom.clicked.connect(self._browse_rom)
        rom_row.addWidget(self.rom_edit, 1)
        rom_row.addWidget(btn_rom)

        self.pack_combo = QComboBox()
        for p in self.packs:
            self.pack_combo.addItem(p["label"])

        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        for mp in list_msu_packs():
            self.msu_combo.addItem(mp.name)

        self.overlay_chk = QCheckBox("Show live Archipelago item & hint overlay (top-right toasts)")
        self.overlay_chk.setChecked(True)
        self.overlay_filter = QComboBox()
        self.overlay_filter.addItem("My Items & Hints", "mine")
        self.overlay_filter.addItem("Progression Items Only", "progression")
        self.overlay_filter.addItem("All Room Activity", "all")

        overlay_row = QHBoxLayout()
        overlay_row.addWidget(self.overlay_filter, 1)
        btn_test_ov = QPushButton("Preview Toasts")
        btn_test_ov.clicked.connect(self._preview_overlay)
        overlay_row.addWidget(btn_test_ov)

        form.addRow("Room Name:", self.name_edit)
        form.addRow("Host : Port:", self.host_edit)
        form.addRow("Slot Name:", self.slot_edit)
        form.addRow("Password:", self.pw_edit)
        form.addRow("ROM File:", rom_row)
        form.addRow("AP PopTracker Pack:", self.pack_combo)
        form.addRow("MSU-1 Pack:", self.msu_combo)
        form.addRow("Web Room URL:", self.url_edit)
        form.addRow("Live Overlay:", self.overlay_chk)
        form.addRow("Overlay Filter:", overlay_row)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btn_save = QPushButton("Save Room")
        btn_save.clicked.connect(self._save_room)
        btns.addWidget(btn_save)
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_go = QPushButton("Launch AP Room")
        btn_go.setObjectName("Primary")
        btn_go.clicked.connect(self._launch_room)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_go)
        lay.addLayout(btns)

        self._rebuild_combo()

    def _rebuild_combo(self) -> None:
        self.room_combo.blockSignals(True)
        self.room_combo.clear()
        for r in self.rooms:
            self.room_combo.addItem(r.get("name") or r.get("host", "Unnamed Room"))
        self.room_combo.blockSignals(False)
        if self.rooms:
            self.room_combo.setCurrentIndex(0)
            self._load_selected(0)

    def _load_selected(self, idx: int) -> None:
        if not (0 <= idx < len(self.rooms)):
            return
        r = self.rooms[idx]
        self.name_edit.setText(r.get("name", ""))
        self.host_edit.setText(r.get("host", ""))
        self.slot_edit.setText(r.get("slot", ""))
        self.pw_edit.setText(r.get("password", ""))
        self.rom_edit.setText(r.get("rom", ""))
        self.url_edit.setText(r.get("url", ""))
        p_label = r.get("pack_label", "")
        pi = self.pack_combo.findText(p_label)
        if pi >= 0:
            self.pack_combo.setCurrentIndex(pi)
        mi = self.msu_combo.findText(r.get("msu", "None"))
        if mi >= 0:
            self.msu_combo.setCurrentIndex(mi)
        self.overlay_chk.setChecked(bool(r.get("overlay", True)))
        fi = self.overlay_filter.findData(r.get("overlay_filter", "mine"))
        if fi >= 0:
            self.overlay_filter.setCurrentIndex(fi)

    def _new_room(self) -> None:
        self.name_edit.clear()
        self.host_edit.clear()
        self.slot_edit.clear()
        self.pw_edit.clear()
        self.rom_edit.clear()
        self.url_edit.clear()
        self.name_edit.setFocus()

    def _delete_room(self) -> None:
        idx = self.room_combo.currentIndex()
        if 0 <= idx < len(self.rooms):
            self.rooms.pop(idx)
            save_json_file(AP_ROOMS_PATH, self.rooms)
            self._rebuild_combo()

    def _browse_rom(self) -> None:
        path = pick_file_native(
            self,
            "Select Archipelago ROM",
            str(APP_DIR),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp)|All Files (*)",
        )
        if path:
            self.rom_edit.setText(path)

    def _preview_overlay(self) -> None:
        if AP_OVERLAY_PATH.is_file():
            sw, sh = detect_screen_size()
            geo = compute_geometries(sw, sh, "auto")
            _popen_detached(
                [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--test",
                    "--anchor-right",
                    str(geo["emu"][0] + geo["emu"][2]),
                    "--anchor-top",
                    str(geo["emu"][1]),
                ]
            )

    def _collect_room(self) -> dict:
        return {
            "name": self.name_edit.text().strip() or self.host_edit.text().strip(),
            "host": self.host_edit.text().strip(),
            "slot": self.slot_edit.text().strip(),
            "password": self.pw_edit.text().strip(),
            "rom": self.rom_edit.text().strip(),
            "pack_label": self.pack_combo.currentText(),
            "msu": self.msu_combo.currentText(),
            "url": self.url_edit.text().strip(),
            "overlay": self.overlay_chk.isChecked(),
            "overlay_filter": self.overlay_filter.currentData() or "mine",
        }

    def _save_room(self) -> dict:
        room = self._collect_room()
        existing = next((i for i, r in enumerate(self.rooms) if r.get("name") == room["name"]), -1)
        if existing >= 0:
            self.rooms[existing] = room
        else:
            self.rooms.append(room)
        save_json_file(AP_ROOMS_PATH, self.rooms)
        self._rebuild_combo()
        idx = next((i for i, r in enumerate(self.rooms) if r.get("name") == room["name"]), 0)
        self.room_combo.setCurrentIndex(idx)
        return room

    def _launch_room(self) -> None:
        room = self._save_room()
        if not room["host"] or not room["slot"]:
            QMessageBox.warning(self, "Missing Fields", "Please enter both Host:Port and Slot Name.")
            return
        self.selected_room = room
        self.accept()


class SyncDialog(QDialog):
    def __init__(self, prefs: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ROM & Save Sync")
        self.setMinimumWidth(560)
        self.prefs = prefs
        self.synced = False

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        info = QLabel(
            "Keep your randomizer ROMs, RetroArch saves (.srm), Run History, Timer State, "
            "and Archipelago rooms in sync across devices using ONE folder (Syncthing, Google Drive, OneDrive, or USB)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(prefs.get("sync_dir") or DEFAULT_SYNC_DIR))
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_dir)
        btn_open = QPushButton("Open")
        btn_open.clicked.connect(lambda: open_path_native(self.dir_edit.text().strip() or str(DEFAULT_SYNC_DIR)))
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(btn_browse)
        dir_row.addWidget(btn_open)
        form.addRow("Sync Folder:", dir_row)

        self.auto_chk = QCheckBox("Auto-sync when Launcher opens and when games close")
        self.auto_chk.setChecked(bool(prefs.get("auto_sync", True)))
        form.addRow("", self.auto_chk)

        # Syncthing live status & one-click Device ID copy
        st = get_syncthing_status()
        if st["running"] and st["device_id"]:
            st_text = f"Running  ·  {st['peers']} connected peer(s)"
            st_color = "#4ADE80"
        elif st["installed"]:
            st_text = "Installed (not running)"
            st_color = "#FBBF24"
        else:
            st_text = "Not installed (you can still use any cloud folder)"
            st_color = "#9AA7C2"

        lbl_st = QLabel(st_text)
        lbl_st.setStyleSheet(f"color: {st_color}; font-weight: 600;")
        form.addRow("Syncthing:", lbl_st)

        if st["device_id"]:
            id_row = QHBoxLayout()
            self.id_edit = QLineEdit(st["device_id"])
            self.id_edit.setReadOnly(True)
            btn_copy = QPushButton("Copy ID")
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(st["device_id"]))
            btn_ui = QPushButton("Web UI")
            btn_ui.clicked.connect(lambda: open_path_native(st["gui_url"]))
            id_row.addWidget(self.id_edit, 1)
            id_row.addWidget(btn_copy)
            id_row.addWidget(btn_ui)
            form.addRow("Device ID:", id_row)

        lay.addLayout(form)

        self.status_lbl = QLabel("Ready — newest-wins sync with automatic .bak save backups.")
        self.status_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self._save_and_close)
        btn_sync = QPushButton("Sync Now")
        btn_sync.setObjectName("Primary")
        btn_sync.clicked.connect(self._do_sync)
        btns.addWidget(btn_close)
        btns.addWidget(btn_sync)
        lay.addLayout(btns)

    def _browse_dir(self) -> None:
        d = pick_dir_native(self, "Choose Sync Folder", self.dir_edit.text().strip() or str(Path.home()))
        if d:
            self.dir_edit.setText(d)

    def _save_settings(self) -> Path:
        sdir = Path(self.dir_edit.text().strip() or str(DEFAULT_SYNC_DIR)).expanduser()
        self.prefs["sync_dir"] = str(sdir)
        self.prefs["auto_sync"] = self.auto_chk.isChecked()
        save_json_file(PREFS_PATH, self.prefs)
        return sdir

    def _do_sync(self) -> None:
        sdir = self._save_settings()
        rep = run_sync(sdir)
        self.synced = True
        if rep.errors:
            self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            self.status_lbl.setText(f"{rep.summary()}  (Errors: {'; '.join(rep.errors[:2])})")
        else:
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.status_lbl.setText(f"Synced cleanly!  {rep.summary()}")

    def _save_and_close(self) -> None:
        self._save_settings()
        self.accept()


class SettingsDialog(QDialog):
    """Setup & preferences dialog (Emulator, Layout, Split Barrier, Sync, Timer/SNI/Borderless toggles)."""

    def __init__(self, prefs: dict, on_edit_split, on_open_sync, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Launcher Settings")
        self.setMinimumWidth(540)
        self.prefs = prefs
        self.on_edit_split = on_edit_split
        self.on_open_sync = on_open_sync

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        info = QLabel("Configure your emulator, screen layout, sync, and auto-tracking once—they stay saved for every launch.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.emu_combo = QComboBox()
        emu_key = prefs.get("emulator", "retroarch_bsnes_mercury")
        for i, (k, label) in enumerate(EMULATOR_OPTIONS):
            self.emu_combo.addItem(label, k)
            if k == emu_key:
                self.emu_combo.setCurrentIndex(i)
        form.addRow("Emulator:", self.emu_combo)

        self.layout_combo = QComboBox()
        lay_key = prefs.get("layout", "auto")
        for i, (k, label) in enumerate(LAYOUT_OPTIONS):
            self.layout_combo.addItem(label, k)
            if k == lay_key:
                self.layout_combo.setCurrentIndex(i)
        form.addRow("Window Layout:", self.layout_combo)

        split_row = QHBoxLayout()
        ratio = float(prefs.get("emu_split_ratio", 0.631))
        self.split_lbl = QLabel(f"Game {round(ratio * 100)}%  |  Tracker {round((1.0 - ratio) * 100)}%")
        self.split_lbl.setStyleSheet("color: #C4BBFF; font-weight: 600;")
        btn_split = QPushButton("Edit Split Barrier...")
        btn_split.clicked.connect(self._launch_split_editor)
        split_row.addWidget(self.split_lbl, 1)
        split_row.addWidget(btn_split)
        form.addRow("Screen Split:", split_row)

        sync_row = QHBoxLayout()
        st = get_syncthing_status()
        sync_txt = f"Syncthing active · {st['peers']} peer(s)" if st["running"] else "Configure folder / Syncthing"
        lbl_sync = QLabel(sync_txt)
        lbl_sync.setStyleSheet(f"color: {'#4ADE80' if st['running'] else '#9AA7C2'}; font-weight: 600;")
        btn_sync = QPushButton("ROM && Save Sync...")
        btn_sync.clicked.connect(self._launch_sync)
        sync_row.addWidget(lbl_sync, 1)
        sync_row.addWidget(btn_sync)
        form.addRow("Cross-Device Sync:", sync_row)

        lay.addLayout(form)

        self.chk_timer = QCheckBox("Launch transparent floating timer (Tap/F6 Start·Pause · F7 Reset · F8 Save)")
        self.chk_timer.setChecked(bool(prefs.get("launch_timer", True)))
        self.chk_sni = QCheckBox("Enable SNES Auto-Tracking (SNI)")
        self.chk_sni.setChecked(bool(prefs.get("enable_sni", True)))
        self.chk_borderless = QCheckBox("Borderless fullscreen (hide KDE taskbar)")
        self.chk_borderless.setChecked(bool(prefs.get("borderless", True)))
        lay.addWidget(self.chk_timer)
        lay.addWidget(self.chk_sni)
        lay.addWidget(self.chk_borderless)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

    def _launch_split_editor(self) -> None:
        self.accept()
        self.on_edit_split()

    def _launch_sync(self) -> None:
        self.on_open_sync()

    def _save(self) -> None:
        self.prefs["emulator"] = self.emu_combo.currentData() or "retroarch_bsnes_mercury"
        self.prefs["layout"] = self.layout_combo.currentData() or "auto"
        self.prefs["launch_timer"] = self.chk_timer.isChecked()
        self.prefs["enable_sni"] = self.chk_sni.isChecked()
        self.prefs["borderless"] = self.chk_borderless.isChecked()
        save_json_file(PREFS_PATH, self.prefs)
        self.accept()


def filter_packs_for_game(game: str, all_packs: list[dict]) -> list[dict]:
    """Return only PopTracker packs relevant to the selected SNES game."""
    if not all_packs or not game or game == "All SNES Games":
        return list(all_packs)
    g = game.lower()
    # Check catalog keywords first
    cat_keywords: list[str] = []
    for entry in SNES_CATALOG:
        if entry.title.lower() == g or entry.category.lower() == g:
            cat_keywords.extend(entry.pack_keywords)
            if entry.poptracker_uid:
                cat_keywords.append(entry.poptracker_uid.lower())
    if not cat_keywords:
        cat_keywords = [g]

    matched = []
    for p in all_packs:
        hay = f"{p.get('uid', '')} {p.get('name', '')} {p.get('label', '')} {p.get('path', '')}".lower()
        if any(k in hay for k in cat_keywords):
            matched.append(p)
    return matched


class SNESRandomizerLauncher(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.prefs = load_json_file(PREFS_PATH, {})
        self.packs = discover_poptracker_packs()
        self.filtered_packs: list[dict] = []
        self.roms: list[Path] = []
        self.screen_w, self.screen_h = detect_screen_size()

        saved_game = self.prefs.get("selected_game") or self.prefs.get("game_filter") or "A Link to the Past"
        if saved_game == "All SNES Games":
            saved_game = "A Link to the Past"
        self.selected_game = saved_game

        self.setWindowTitle("Rando Launcher")
        if ICON_PATH.is_file():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setMinimumSize(720, 385)
        self.resize(760, 405)

        self._build_ui()
        self._restore_prefs()
        if self.prefs.get("auto_sync", True):
            try:
                run_sync(self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR)
            except Exception:
                pass
        self._update_selected_game_ui()
        self._refresh_roms()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Header (only Roll Seed, Archipelago, History — plenty of room so title never clips!)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        if ICON_PATH.is_file():
            ico_lbl = QLabel()
            ico_lbl.setFixedSize(36, 36)
            ico_lbl.setPixmap(QIcon(str(ICON_PATH)).pixmap(36, 36))
            hdr.addWidget(ico_lbl)

        t_lbl = QLabel("Rando Launcher")
        t_lbl.setObjectName("Title")
        t_lbl.setMinimumWidth(260)
        hdr.addWidget(t_lbl, 1)

        self.btn_roll = QPushButton("Roll Seed")
        self.btn_roll.setObjectName("HeaderBtn")
        self.btn_roll.clicked.connect(self._open_roll_seed)
        btn_ap = QPushButton("Archipelago")
        btn_ap.setObjectName("HeaderBtn")
        btn_ap.clicked.connect(self._open_archipelago)
        btn_hist = QPushButton("History")
        btn_hist.setObjectName("HeaderBtn")
        btn_hist.clicked.connect(self._open_history)
        hdr.addWidget(self.btn_roll)
        hdr.addWidget(btn_ap)
        hdr.addWidget(btn_hist)
        root.addLayout(hdr)

        # Main Card (clean, compact, zero wasted vertical space)
        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(12)

        # Selected Game Banner (compact fixed height, rich meta subtitle, no empty void)
        game_bar = QFrame()
        game_bar.setFixedHeight(66)
        game_bar.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #2B354B; border-radius: 10px; }"
        )
        gb_lay = QHBoxLayout(game_bar)
        gb_lay.setContentsMargins(10, 8, 10, 8)
        gb_lay.setSpacing(12)

        self.game_icon_lbl = QLabel()
        self.game_icon_lbl.setFixedSize(48, 48)
        self.game_icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.game_icon_lbl.setStyleSheet("border: none; background: #0B0E16; border-radius: 6px;")
        gb_lay.addWidget(self.game_icon_lbl)

        g_text = QVBoxLayout()
        g_text.setSpacing(2)
        self.game_title_lbl = QLabel(self.selected_game)
        self.game_title_lbl.setStyleSheet("color: #F4F6FB; font-size: 15px; font-weight: 700; border: none;")
        self.game_meta_lbl = QLabel("")
        self.game_meta_lbl.setStyleSheet("color: #8895B0; font-size: 11.5px; border: none;")
        g_text.addWidget(self.game_title_lbl)
        g_text.addWidget(self.game_meta_lbl)
        gb_lay.addLayout(g_text, 1)

        btn_change_game = QPushButton("Change Game...")
        btn_change_game.setObjectName("HeaderBtn")
        btn_change_game.clicked.connect(self._open_game_catalog)
        self.btn_rom_folder = QPushButton("ROM Folder")
        self.btn_rom_folder.clicked.connect(self._open_rom_folder)
        gb_lay.addWidget(btn_change_game)
        gb_lay.addWidget(self.btn_rom_folder)
        c_lay.addWidget(game_bar)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # ROM File / PC Mod Status
        rom_row = QHBoxLayout()
        self.rom_combo = QComboBox()
        self.rom_combo.currentIndexChanged.connect(self._on_rom_changed)
        self.btn_browse_rom = QPushButton("Browse...")
        self.btn_browse_rom.clicked.connect(self._on_rom_action_btn)
        rom_row.addWidget(self.rom_combo, 1)
        rom_row.addWidget(self.btn_browse_rom)
        self.rom_row_lbl = self._lbl("ROM File:")
        form.addRow(self.rom_row_lbl, rom_row)

        # PopTracker Pack (filtered strictly to selected game!)
        self.pack_combo = QComboBox()
        self.pack_combo.currentIndexChanged.connect(self._on_pack_changed)
        form.addRow(self._lbl("PopTracker Pack:"), self.pack_combo)

        # MSU-1 Soundtrack + clickable Google Sheet link
        msu_col = QVBoxLayout()
        msu_col.setSpacing(3)
        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        for mp in list_msu_packs():
            self.msu_combo.addItem(mp.name)
        msu_col.addWidget(self.msu_combo)

        self.msu_link = QLabel(
            '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
            'style="color:#A498FF; text-decoration:none; font-size:11px;">'
            'Browse ALTTPR MSU-1 Soundtrack Packs (Google Sheet) ↗</a>'
        )
        self.msu_link.setOpenExternalLinks(True)
        self.msu_link.setCursor(Qt.CursorShape.PointingHandCursor)
        msu_col.addWidget(self.msu_link)
        self.msu_label = self._lbl("MSU-1 Soundtrack:")
        form.addRow(self.msu_label, msu_col)

        c_lay.addLayout(form)
        root.addWidget(card)
        root.addStretch(1)

        # Bottom Action Bar: Close (closes all apps + launcher) | Settings | Launch
        bot = QHBoxLayout()
        bot.setSpacing(8)
        btn_close = QPushButton("Close")
        btn_close.setObjectName("Danger")
        btn_close.setToolTip("Close Emulator, PopTracker, SNI, Overlay, Timer, and Launcher")
        btn_close.clicked.connect(self._on_close_all)
        bot.addWidget(btn_close)

        bot.addStretch(1)

        btn_vault = QPushButton("Base ROM Vault")
        btn_vault.setToolTip("Manage your clean base ROMs for seed rolling and Archipelago patching")
        btn_vault.clicked.connect(self._open_base_rom_vault)
        bot.addWidget(btn_vault)

        btn_settings = QPushButton("Settings")
        btn_settings.clicked.connect(self._open_settings)
        bot.addWidget(btn_settings)

        btn_launch = QPushButton("Launch")
        btn_launch.setObjectName("Primary")
        btn_launch.clicked.connect(self._on_launch)
        bot.addWidget(btn_launch)

        root.addLayout(bot)

    def _lbl(self, text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("FieldLabel")
        return l

    def _find_catalog_entry(self, game_name: str):
        g = game_name.lower()
        for entry in SNES_CATALOG:
            if entry.title.lower() == g or entry.category.lower() == g:
                return entry
        return None

    def _update_selected_game_ui(self) -> None:
        self.game_title_lbl.setText(self.selected_game)
        entry = self._find_catalog_entry(self.selected_game)
        pix = None
        if entry:
            cached = boxart_cache_path(entry)
            if cached.is_file():
                from PySide6.QtGui import QPixmap
                raw = QPixmap(str(cached))
                if not raw.isNull():
                    pix = raw.scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            if pix is None:
                pix = make_fallback_boxart(entry, 42, 42)
        if pix is None and ICON_PATH.is_file():
            pix = QIcon(str(ICON_PATH)).pixmap(36, 36)
        if pix is not None:
            self.game_icon_lbl.setPixmap(pix)

        # Enable Roll Seed if game has a built-in roller or a web randomizer; grey out only if neither exists
        can_roll = bool(entry and can_roll_game(entry.id))
        has_web = bool(entry and entry.web_url)
        self.btn_roll.setEnabled(can_roll or has_web)
        if can_roll:
            self.btn_roll.setToolTip(f"Roll a new {self.selected_game} seed with game-specific settings")
        elif has_web:
            self.btn_roll.setToolTip(f"Open {self.selected_game} web randomizer ({entry.web_url})")
        else:
            self.btn_roll.setToolTip(f"Seed rolling is not available for {self.selected_game}")

        # Grey out MSU-1 selector when the selected game doesn't support MSU-1
        supports_msu = bool(entry.supports_msu1) if entry else True
        self.msu_combo.setEnabled(supports_msu)
        self.msu_label.setEnabled(supports_msu)
        self.msu_link.setEnabled(supports_msu)
        if supports_msu:
            self.msu_label.setStyleSheet("")
            self.msu_combo.setToolTip("Optional custom MSU-1 soundtrack")
            self.msu_link.setText(
                '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
                'style="color:#A498FF; text-decoration:none; font-size:11px;">'
                'Browse ALTTPR MSU-1 Soundtrack Packs (Google Sheet) ↗</a>'
            )
        else:
            self.msu_combo.setCurrentIndex(0)
            self.msu_label.setStyleSheet("color: #556078;")
            self.msu_combo.setToolTip(f"{self.selected_game} does not support MSU-1 custom soundtracks")
            self.msu_link.setText(
                f'<span style="color:#556078; font-size:11px;">MSU-1 custom soundtracks are not available for {self.selected_game}.</span>'
            )

        self._rebuild_pack_combo()
        self._update_game_meta()

    def _on_rom_action_btn(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        if entry and getattr(entry, "steam_appid", ""):
            if entry.id == "celeste":
                c_ok, _detail, _hc, has_ev, _ha = check_celeste_everest_status()
                if has_ev:
                    for p in (
                        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Celeste\Mods"),
                        Path.home() / ".local" / "share" / "Steam" / "steamapps" / "common" / "Celeste" / "Mods",
                    ):
                        if p.is_dir():
                            open_path_native(str(p))
                            return
                QDesktopServices.openUrl(QUrl("https://everestapi.github.io"))
            return
        self._browse_rom()

    def _update_game_meta(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        pk_cnt = len(self.filtered_packs)
        pk_word = "tracker variant" if pk_cnt == 1 else "tracker variants"
        if entry and getattr(entry, "steam_appid", ""):
            self.game_meta_lbl.setText(f"Steam Game  ·  {pk_cnt} {pk_word}")
            return
        rom_cnt = len(self.roms)
        rom_word = "ROM" if rom_cnt == 1 else "ROMs"
        self.game_meta_lbl.setText(f"{rom_cnt} {rom_word} ready  ·  {pk_cnt} {pk_word}")

    def _rebuild_pack_combo(self) -> None:
        self.filtered_packs = filter_packs_for_game(self.selected_game, self.packs)
        self.pack_combo.blockSignals(True)
        self.pack_combo.clear()
        if self.filtered_packs:
            for p in self.filtered_packs:
                self.pack_combo.addItem(p["label"])
            pi = best_pack_for_game(self.selected_game, self.filtered_packs, self.prefs)
            if 0 <= pi < self.pack_combo.count():
                self.pack_combo.setCurrentIndex(pi)
        else:
            self.pack_combo.addItem(f"(No PopTracker pack installed for {self.selected_game} — click Change Game)")
        self.pack_combo.blockSignals(False)

    def _restore_prefs(self) -> None:
        msu = self.prefs.get("msu", "None")
        mi = self.msu_combo.findText(msu)
        if mi >= 0:
            self.msu_combo.setCurrentIndex(mi)

    def _save_prefs(self) -> None:
        self.prefs["selected_game"] = self.selected_game
        self.prefs["game_filter"] = self.selected_game
        self.prefs["msu"] = self.msu_combo.currentText()
        save_json_file(PREFS_PATH, self.prefs)

    def _refresh_roms(self, select_path: str | None = None) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        if entry and getattr(entry, "steam_appid", ""):
            self.roms = []
            self.rom_combo.blockSignals(True)
            self.rom_combo.clear()
            self.btn_rom_folder.setVisible(False)
            self.rom_row_lbl.setText("Mod Status:")
            if entry.id == "celeste":
                c_ok, c_detail, _hc, has_ev, _ha = check_celeste_everest_status()
                prefix = "✓" if c_ok else "⚠"
                self.rom_combo.addItem(f"{prefix} Steam Celeste — {c_detail}", "")
                self.btn_browse_rom.setText("Open Mods" if has_ev else "Get Everest ↗")
                self.btn_browse_rom.setObjectName("" if c_ok else "Primary")
                self.btn_browse_rom.style().unpolish(self.btn_browse_rom)
                self.btn_browse_rom.style().polish(self.btn_browse_rom)
            else:
                self.rom_combo.addItem(f"Steam Game (AppID {entry.steam_appid}) — Translucent Left Item Tracker", "")
                self.btn_browse_rom.setVisible(False)
            self.rom_combo.setEnabled(False)
            self.rom_combo.blockSignals(False)
            self._update_game_meta()
            self._on_rom_changed()
            return
        self.btn_rom_folder.setVisible(True)
        self.rom_row_lbl.setText("ROM File:")
        self.btn_browse_rom.setVisible(True)
        self.btn_browse_rom.setText("Browse...")
        self.btn_browse_rom.setObjectName("")
        self.btn_browse_rom.style().unpolish(self.btn_browse_rom)
        self.btn_browse_rom.style().polish(self.btn_browse_rom)
        self.rom_combo.setEnabled(True)
        self.roms = scan_roms(self.selected_game)
        self.rom_combo.blockSignals(True)
        self.rom_combo.clear()
        if self.roms:
            for r in self.roms:
                self.rom_combo.addItem(r.name, str(r))
            if select_path:
                for i, r in enumerate(self.roms):
                    if str(r.resolve()) == str(Path(select_path).resolve()):
                        self.rom_combo.setCurrentIndex(i)
                        break
        else:
            self.rom_combo.addItem("(No .sfc/.smc ROMs found — click Browse... or Roll Seed)", "")
        self.rom_combo.blockSignals(False)
        self._update_game_meta()
        self._on_rom_changed()

    def _select_game(self, game_name: str) -> None:
        if not game_name or game_name == "All SNES Games":
            return
        self.selected_game = game_name
        self._save_prefs()
        self._update_selected_game_ui()
        self._refresh_roms()

    def _on_rom_changed(self) -> None:
        pi = best_pack_for_game(self.selected_game, self.filtered_packs, self.prefs)
        if 0 <= pi < self.pack_combo.count() and self.filtered_packs:
            self.pack_combo.blockSignals(True)
            self.pack_combo.setCurrentIndex(pi)
            self.pack_combo.blockSignals(False)

    def _on_pack_changed(self) -> None:
        idx = self.pack_combo.currentIndex()
        if not (0 <= idx < len(self.filtered_packs)):
            return
        gp = self.prefs.setdefault("game_packs", {})
        gp[self.selected_game] = {"path": self.filtered_packs[idx]["path"], "variant": self.filtered_packs[idx]["variant"]}
        save_json_file(PREFS_PATH, self.prefs)

    def _open_rom_folder(self) -> None:
        target = APP_DIR / self.selected_game if (APP_DIR / self.selected_game).is_dir() else APP_DIR
        open_path_native(str(target))

    def _browse_rom(self) -> None:
        path = pick_file_native(
            self,
            "Select Randomizer ROM",
            str(APP_DIR),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp)|All Files (*)",
        )
        if path:
            p = Path(path)
            inferred = infer_game_from_rom(p)
            if inferred != "All SNES Games" and inferred != self.selected_game:
                self.selected_game = inferred
                self._update_selected_game_ui()
            self.roms.insert(0, p)
            self.rom_combo.blockSignals(True)
            self.rom_combo.insertItem(0, p.name, str(p))
            self.rom_combo.setCurrentIndex(0)
            self.rom_combo.blockSignals(False)
            self._on_rom_changed()

    def _open_roll_seed(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        if not entry:
            return
        if can_roll_game(entry.id):
            dlg = RollSeedDialog(
                entry.id,
                entry.title,
                web_url=entry.web_url,
                web_label=entry.web_label,
                parent=self,
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.rolled_rom:
                self._select_game(entry.title)
                self._refresh_roms(select_path=dlg.rolled_rom)
        elif entry.web_url:
            box = QMessageBox(self)
            box.setWindowTitle(f"Roll {entry.title} Seed")
            box.setText(
                f"Built-in seed rolling isn't available for {entry.title}.\n\n"
                f"Would you like to open its web randomizer instead?\n\n{entry.web_url}"
            )
            b_web = box.addButton(f"{entry.web_label} ↗", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == b_web:
                QDesktopServices.openUrl(QUrl(entry.web_url))

    def _open_history(self) -> None:
        HistoryDialog(self).exec()

    def _open_settings(self) -> None:
        dlg = TabbedSettingsDialog(
            prefs=self.prefs,
            emulator_options=EMULATOR_OPTIONS,
            layout_options=LAYOUT_OPTIONS,
            syncthing_status=get_syncthing_status(),
            ra_cfg_path=RA_APPEND_CFG,
            on_save_prefs=lambda p: save_json_file(PREFS_PATH, p),
            on_edit_split=self._open_split_editor,
            on_open_sync=self._open_sync,
            parent=self,
        )
        dlg.exec()

    def _open_split_editor(self) -> None:
        if SPLIT_EDITOR_PATH.is_file():
            _popen_detached([_win_pythonw(), str(SPLIT_EDITOR_PATH)])

    def _open_game_catalog(self) -> None:
        def _reload_packs() -> list[dict]:
            self.packs = discover_poptracker_packs()
            self._rebuild_pack_combo()
            self._update_game_meta()
            return self.packs

        dlg = GameCatalogDialog(
            installed_packs=self.packs,
            on_roll_alttp=self._open_roll_seed,
            on_select_category=self._select_game,
            on_packs_changed=_reload_packs,
            parent=self,
        )
        dlg.exec()

    def _open_sync(self) -> None:
        dlg = SyncDialog(self.prefs, self)
        dlg.exec()
        if dlg.synced:
            self.packs = discover_poptracker_packs()
            self._rebuild_pack_combo()
            self._refresh_roms()

    def _open_base_rom_vault(self) -> None:
        BaseRomVaultDialog(parent=self).exec()

    def _open_archipelago(self) -> None:
        dlg = ArchipelagoHubDialog(
            self.packs,
            list_msu_packs(),
            selected_game=self.selected_game,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_room:
            room = dlg.selected_room
            pack = next((p for p in self.packs if p["label"] == room.get("pack_label")), None)
            rom_path = Path(room["rom"]) if room.get("rom") else None
            self._launch_stack(
                rom_path=rom_path,
                pack=pack,
                msu_choice=room.get("msu", "None"),
                ap_room=room,
            )

    def _on_close_all(self) -> None:
        close_all_apps()
        self.close()

    def _on_launch(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        pack = (
            self.filtered_packs[self.pack_combo.currentIndex()]
            if 0 <= self.pack_combo.currentIndex() < len(self.filtered_packs)
            else None
        )
        if entry and getattr(entry, "steam_appid", ""):
            self._launch_stack(rom_path=None, pack=pack, msu_choice="None")
            return
        rom_str = self.rom_combo.currentData()
        if not rom_str or not os.path.isfile(rom_str):
            QMessageBox.warning(self, "No ROM Selected", "Please select a ROM (or click Roll Seed / Browse...).")
            return
        msu_choice = self.msu_combo.currentText() if self.msu_combo.isEnabled() else "None"
        self._launch_stack(rom_path=Path(rom_str), pack=pack, msu_choice=msu_choice)

    def _launch_stack(
        self,
        rom_path: Path | None,
        pack: dict | None,
        msu_choice: str = "None",
        ap_room: dict | None = None,
    ) -> None:
        self._save_prefs()
        # Reload prefs in case Edit Split updated layout/emu_split_ratio while launcher was open
        self.prefs = load_json_file(PREFS_PATH, self.prefs)
        default_emu = "snes9x_nwa" if os.name == "nt" else "retroarch_bsnes_mercury"
        emu_key = self.prefs.get("emulator", default_emu)
        if os.name == "nt" and emu_key == "retroarch_bsnes_mercury" and SNES9X_BIN.is_file():
            emu_key = "snes9x_nwa"
        layout_key = self.prefs.get("layout", "auto")
        cover_taskbar = bool(self.prefs.get("borderless", True))
        use_sni = bool(self.prefs.get("enable_sni", True))
        use_timer = bool(self.prefs.get("launch_timer", True))

        entry = self._find_catalog_entry(self.selected_game)
        is_steam_game = bool(entry and getattr(entry, "steam_appid", ""))
        if is_steam_game:
            use_sni = False
            if getattr(entry, "overlay_tracker_left", False):
                layout_key = "overlay_tracker_left"
                cover_taskbar = False

        # 1. Apply MSU-1 symlinks/hardlinks if requested
        if rom_path and rom_path.is_file():
            apply_msu_pack(rom_path, msu_choice)

        # 2. Update PopTracker.json before launch
        update_poptracker_config(
            pack,
            at_uri=ap_room["host"] if ap_room else None,
            at_slot=ap_room["slot"] if ap_room else None,
        )

        # 3. Launch Steam Game OR Emulator FIRST (critical for EmuNWA / SNI!)
        if is_steam_game:
            steam_uri = f"steam://rungameid/{entry.steam_appid}"
            open_path_native(steam_uri)
        elif os.name == "nt" and emu_key == "snes9x_nwa":
            if not SNES9X_BIN.is_file():
                QMessageBox.warning(self, "Snes9x-nwa Not Found", f"Snes9x-nwa not found at:\n{SNES9X_BIN}")
                return
            emu_cmd = [str(SNES9X_BIN)]
            if rom_path and rom_path.is_file():
                emu_cmd.append(str(rom_path))
            subprocess.Popen(emu_cmd, cwd=str(SNES9X_BIN.parent))
        elif emu_key.startswith("retroarch"):
            write_retroarch_rando_cfg(RA_APPEND_CFG, self.prefs)
            core_map = {
                "retroarch_bsnes_mercury": "bsnes_mercury_balanced_libretro.so",
                "retroarch_bsnes": "bsnes_libretro.so",
                "retroarch_snes9x": "snes9x_libretro.so",
            }
            entry = self._find_catalog_entry(self.selected_game)
            if entry and entry.console != "SNES":
                core_name = default_core_for_game(entry)
            else:
                core_name = core_map.get(emu_key, "bsnes_mercury_balanced_libretro.so")
            core_path = RA_CORES_DIR / core_name
            if not core_path.is_file():
                # Auto-download missing RetroArch core from Libretro buildbot
                try:
                    import urllib.request
                    RA_CORES_DIR.mkdir(parents=True, exist_ok=True)
                    tmp_zip = Path("/tmp") / f"{core_name}.zip"
                    url = f"https://buildbot.libretro.com/nightly/linux/x86_64/latest/{core_name}.zip"
                    req = urllib.request.Request(url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        tmp_zip.write_bytes(resp.read())
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        zf.extractall(RA_CORES_DIR)
                    tmp_zip.unlink(missing_ok=True)
                    if core_path.is_file():
                        os.chmod(core_path, 0o755)
                except Exception:
                    pass
            ra_cmd = ["flatpak", "run"]
            if self.prefs.get("bg_gamepad_input", True):
                ra_cmd.append("--env=SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1")
            ra_cmd.append("org.libretro.RetroArch")
            if RA_APPEND_CFG.is_file() and layout_key != "handheld_fullscreen":
                ra_cmd.extend(["--appendconfig", str(RA_APPEND_CFG)])
            if core_path.is_file():
                ra_cmd.extend(["-L", str(core_path)])
            if rom_path and rom_path.is_file():
                ra_cmd.append(str(rom_path))
            subprocess.Popen(ra_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            bh_cmd = list(BIZHAWK_CMD)
            if rom_path and rom_path.is_file():
                bh_cmd.append(str(rom_path))
            subprocess.Popen(bh_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        # 4. Hide launcher immediately, wait ~1.5s for RetroArch UDP 55355 to open,
        # then restart SNI fresh + launch PopTracker + Timer + KWin Snapper before exiting.
        self.hide()

        def _finish_launch() -> None:
            import tempfile
            win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if use_sni and SNI_BIN.is_file():
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/IM", "sni.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags)
                else:
                    subprocess.run(["pkill", "-fi", "[s]ni"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                _popen_detached([str(SNI_BIN)], cwd=str(SNI_BIN.parent))
                time.sleep(0.4)

            if ap_room and ARCHIPELAGO_BIN.is_file():
                if os.name == "nt":
                    ap_cmd = [str(ARCHIPELAGO_BIN), "--connect", ap_room["host"]]
                else:
                    ap_cmd = [
                        str(ARCHIPELAGO_BIN),
                        "SNI Client",
                        "--",
                        "--connect",
                        ap_room["host"],
                    ]
                if ap_room.get("password"):
                    ap_cmd.extend(["--password", ap_room["password"]])
                _popen_detached(ap_cmd, cwd=str(ARCHIPELAGO_BIN.parent))
                if ap_room.get("url"):
                    open_path_native(ap_room["url"])

            if ap_room and ap_room.get("overlay", True) and AP_OVERLAY_PATH.is_file():
                geo_ov = compute_geometries(self.screen_w, self.screen_h, layout_key)
                ov_cmd = [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--host",
                    ap_room["host"],
                    "--slot",
                    ap_room["slot"],
                    "--filter",
                    ap_room.get("overlay_filter", "mine"),
                    "--anchor-right",
                    str(geo_ov["emu"][0] + geo_ov["emu"][2]),
                    "--anchor-top",
                    str(geo_ov["emu"][1]),
                ]
                if ap_room.get("password"):
                    ov_cmd.extend(["--password", ap_room["password"]])
                _popen_detached(ov_cmd)

            if POPTRACKER_BIN.is_file():
                if os.name == "nt":
                    subprocess.run(["taskkill", "/IM", "poptracker.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags)
                    time.sleep(0.25)
                else:
                    subprocess.run(["pkill", "-fi", "[p]optracker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(0.15)
                pop_cmd = [str(POPTRACKER_BIN)]
                if os.name != "nt":
                    if pack and pack.get("variant"):
                        pop_cmd.extend(["--pack-variant", pack["variant"]])
                    if pack and pack.get("path"):
                        pop_cmd.append(pack["path"])
                pop_env = os.environ.copy()
                pop_env.pop("VIRTUAL_ENV", None)
                pop_log = open(os.path.join(tempfile.gettempdir(), "snes-rando-poptracker.log"), "wb")
                pop_cwd = str(POPTRACKER_BIN.parent) if os.name == "nt" else str(Path.home())
                _popen_detached(pop_cmd, cwd=pop_cwd, env=pop_env, stdout=pop_log, stderr=subprocess.STDOUT)

            if use_timer and TIMER_PATH.is_file():
                geo = compute_geometries(self.screen_w, self.screen_h, layout_key)
                game_name = infer_game_from_rom(rom_path) if rom_path else self.selected_game
                if game_name == "All SNES Games":
                    game_name = "SNES Randomizer"
                seed_name = rom_path.stem if rom_path else "Manual Run"
                saved_states = load_json_file(STATE_PATH, {})
                start_sec = float(saved_states.get(seed_name, {}).get("seconds", 0.0))
                timer_cmd = [
                    _win_pythonw(),
                    str(TIMER_PATH),
                    "--anchor-right",
                    str(geo["timer_anchor_right"]),
                    "--anchor-bottom",
                    str(geo["timer_anchor_bottom"]),
                    "--game",
                    game_name,
                    "--seed",
                    seed_name,
                    "--runs-file",
                    str(RUNS_PATH),
                    "--state-file",
                    str(STATE_PATH),
                    "--start-seconds",
                    str(start_sec),
                    "--layout",
                    layout_key,
                ]
                _popen_detached(timer_cmd)

            if SNAPPER_PATH.is_file():
                watch_sec = "30" if is_steam_game else "16"
                snap_cmd = [_win_pythonw(), str(SNAPPER_PATH), layout_key, "--watch", watch_sec]
                if not cover_taskbar:
                    snap_cmd.append("--windowed")
                _popen_detached(snap_cmd)

            QApplication.instance().quit()

        QTimer.singleShot(1500, _finish_launch)


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SNES.Randomizer.Launcher")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#0E1118"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#10141E"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#161B26"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#202738"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#7C6CF6"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    app.setPalette(pal)
    app.setDesktopFileName("snes-rando-launcher")
    app.setStyleSheet(DARK_QSS)
    if ICON_PATH.is_file():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    win = SNESRandomizerLauncher()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
