#!/usr/bin/env python3
"""Base ROM Vault & Tool Readiness Checker for Rando Launcher.

Provides:
- Shared native KDE Dolphin file/folder pickers (kdialog with Qt fallback)
- Persistent Base ROM Vault (stored in roller-prefs.json under "base_roms")
  with folder auto-scanner, custom entries, and automatic Archipelago host.yaml sync
- Tool Readiness Checker (RetroArch, PopTracker, SNI, Archipelago) with
  one-click download/install helpers for new users
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.paths import (
    APP_DIR,
    BIN_DIR,
    IS_LINUX,
    IS_MACOS,
    IS_WINDOWS,
    POPTRACKER_BIN,
    SCRIPT_DIR,
    SNES9X_BIN,
    SNI_BIN,
    open_path_native,
)
from seed_roller import (
    ROLLER_SPECS,
    _update_ap_host_yaml_rom,
    find_archipelago_appimage,
    load_roller_prefs,
    save_roller_prefs,
)


# ---------------------------------------------------------------------------
# Native KDE Dolphin File & Folder Pickers (shared across dialogs)
# ---------------------------------------------------------------------------

def pick_file_native(
    parent,
    title: str,
    start_dir: str,
    qt_filter: str,
    kdialog_filter: str | None = None,
) -> str:
    """Open native KDE Dolphin file picker via kdialog on Linux when available, else QFileDialog."""
    if IS_LINUX and shutil.which("kdialog"):
        cmd = ["kdialog", "--title", title, "--getopenfilename", start_dir]
        if kdialog_filter:
            cmd.append(kdialog_filter)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if res.returncode == 0:
                return res.stdout.strip()
            return ""
        except Exception:
            pass
    path, _ = QFileDialog.getOpenFileName(parent, title, start_dir, qt_filter)
    return path


def pick_files_native(
    parent,
    title: str,
    start_dir: str,
    qt_filter: str,
    kdialog_filter: str | None = None,
) -> list[str]:
    """Open native KDE Dolphin multi-file picker via kdialog on Linux when available, else QFileDialog."""
    if IS_LINUX and shutil.which("kdialog"):
        cmd = ["kdialog", "--title", title, "--multiple", "--separate-output", "--getopenfilename", start_dir]
        if kdialog_filter:
            cmd.append(kdialog_filter)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if res.returncode == 0:
                return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            return []
        except Exception:
            pass
    paths, _ = QFileDialog.getOpenFileNames(parent, title, start_dir, qt_filter)
    return list(paths)


def pick_dir_native(parent, title: str, start_dir: str) -> str:
    """Open native KDE Dolphin folder picker via kdialog on Linux when available, else QFileDialog."""
    if IS_LINUX and shutil.which("kdialog"):
        try:
            res = subprocess.run(
                ["kdialog", "--title", title, "--getexistingdirectory", start_dir],
                capture_output=True,
                text=True,
                timeout=600,
            )
            if res.returncode == 0:
                return res.stdout.strip()
            return ""
        except Exception:
            pass
    return QFileDialog.getExistingDirectory(parent, title, start_dir)


# ---------------------------------------------------------------------------
# Base ROM Vault Catalog & Helpers
# ---------------------------------------------------------------------------

@dataclass
class VaultSlot:
    key: str
    label: str
    console: str
    ap_game: str = ""
    host_yaml_section: str = ""
    exts: tuple[str, ...] = (".sfc", ".smc")
    match_tokens: tuple[str, ...] = ()
    hint: str = ""


def _build_default_vault_slots() -> list[VaultSlot]:
    slots: list[VaultSlot] = []
    seen: set[str] = set()

    console_ext_map = {
        "SNES": (".sfc", ".smc"),
        "N64": (".z64", ".n64", ".v64"),
        "GBA": (".gba",),
        "DS": (".nds",),
        "NES": (".nes",),
        "GB/GBC": (".gbc", ".gb"),
        "Genesis": (".md", ".gen", ".bin"),
        "Master System": (".sms",),
        "PS1": (".bin", ".cue", ".chd"),
    }

    # 1. Include every RomRequirement from seed_roller.ROLLER_SPECS first
    for spec in ROLLER_SPECS.values():
        spec_console = getattr(spec, "console", "SNES") or "SNES"
        spec_exts = console_ext_map.get(spec_console, (".sfc", ".smc"))
        for req in spec.rom_requirements:
            if req.key in seen:
                continue
            seen.add(req.key)
            # Clean label
            clean_lbl = req.label.rstrip(":").replace("Base ", "").strip()
            if spec.title.lower() not in clean_lbl.lower():
                clean_lbl = f"{spec.title} ({clean_lbl})"
            tokens = tuple(
                w.lower()
                for w in re.split(r"[^a-zA-Z0-9]+", f"{spec.title} {req.default_filename}")
                if len(w) >= 3 and w.lower() not in ("usa", "sfc", "smc", "rom", "the", "and")
            )
            slots.append(
                VaultSlot(
                    key=req.key,
                    label=clean_lbl,
                    console=spec_console,
                    ap_game=spec.ap_game_name or spec.title,
                    host_yaml_section=req.host_yaml_section,
                    exts=spec_exts,
                    match_tokens=tokens,
                    hint=req.placeholder,
                )
            )

    # 2. Additional popular multi-console Archipelago / randomizer base ROMs
    extras = [
        VaultSlot("alttp_ap", "The Legend of Zelda: A Link to the Past (AP JP 1.0)", "SNES", "A Link to the Past", "lttp_options", (".sfc", ".smc"), ("kamigami", "triforce", "alttp"), "Zelda no Densetsu - Kamigami no Triforce (Japan).sfc"),
        VaultSlot("dkc2_us", "Donkey Kong Country 2 (USA)", "SNES", "Donkey Kong Country 2", "dkc2_options", (".sfc", ".smc"), ("donkey", "kong", "country", "2"), "Donkey Kong Country 2 (USA).sfc"),
        VaultSlot("smrpg_us", "Super Mario RPG (USA)", "SNES", "Super Mario RPG", "", (".sfc", ".smc"), ("mario", "rpg"), "Super Mario RPG (USA).sfc"),
        VaultSlot("chrono_trigger_us", "Chrono Trigger (USA)", "SNES", "Chrono Trigger", "", (".sfc", ".smc"), ("chrono", "trigger"), "Chrono Trigger (USA).sfc"),
        VaultSlot("ff6_us", "Final Fantasy VI / III (USA)", "SNES", "Final Fantasy 6 Worlds Collide", "", (".sfc", ".smc"), ("final", "fantasy", "iii"), "Final Fantasy III (USA).sfc"),
        VaultSlot("earthbound_us", "EarthBound (USA)", "SNES", "EarthBound", "earthbound_options", (".sfc", ".smc"), ("earthbound",), "EarthBound (USA).sfc"),
        VaultSlot("terranigma_eu", "Terranigma (Europe)", "SNES", "Terranigma", "terranigma_options", (".sfc", ".smc"), ("terranigma",), "Terranigma (Europe).sfc"),
        VaultSlot("mmx_us", "Mega Man X (USA)", "SNES", "Mega Man X", "mmx_options", (".sfc", ".smc"), ("mega", "man", "x"), "Mega Man X (USA).sfc"),
        VaultSlot("mmx2_us", "Mega Man X2 (USA)", "SNES", "Mega Man X2", "mmx2_options", (".sfc", ".smc"), ("mega", "man", "x2"), "Mega Man X2 (USA).sfc"),
        VaultSlot("mmx3_us", "Mega Man X3 (USA)", "SNES", "Mega Man X3", "mmx3_options", (".sfc", ".smc"), ("mega", "man", "x3"), "Mega Man X3 (USA).sfc"),
        VaultSlot("sm64_us", "Super Mario 64 (USA)", "N64", "Super Mario 64", "sm64_options", (".z64", ".n64", ".v64"), ("mario", "64"), "Super Mario 64 (USA).z64"),
        VaultSlot("bk_us", "Banjo-Kazooie (USA)", "N64", "Banjo-Kazooie", "", (".z64", ".n64", ".v64"), ("banjo", "kazooie"), "Banjo-Kazooie (USA).z64"),
        VaultSlot("paper_mario_us", "Paper Mario (USA)", "N64", "Paper Mario", "paper_mario_options", (".z64", ".n64", ".v64"), ("paper", "mario"), "Paper Mario (USA).z64"),
        VaultSlot("pokemon_emerald_us", "Pokémon Emerald (USA)", "GBA", "Pokemon Emerald", "pokemon_emerald_options", (".gba",), ("pokemon", "emerald"), "Pokemon - Emerald Version (USA, Europe).gba"),
        VaultSlot("pokemon_firered_us", "Pokémon FireRed (USA)", "GBA", "Pokemon FireRed", "pokemon_firered_options", (".gba",), ("pokemon", "firered"), "Pokemon - FireRed Version (USA).gba"),
        VaultSlot("minish_cap_eu", "The Legend of Zelda: The Minish Cap (Europe)", "GBA", "The Minish Cap", "tmc_options", (".gba",), ("minish", "cap"), "Legend of Zelda, The - The Minish Cap (Europe).gba"),
        VaultSlot("metroid_zm_us", "Metroid: Zero Mission (USA)", "GBA", "Metroid Zero Mission", "mzm_options", (".gba",), ("zero", "mission"), "Metroid - Zero Mission (USA).gba"),
        VaultSlot("metroid_fusion_us", "Metroid Fusion (USA)", "GBA", "Metroid Fusion", "metroid_fusion_options", (".gba",), ("metroid", "fusion"), "Metroid Fusion (USA).gba"),
        VaultSlot("mlss_us", "Mario & Luigi: Superstar Saga (USA)", "GBA", "Mario & Luigi Superstar Saga", "mlss_options", (".gba",), ("superstar", "saga"), "Mario & Luigi - Superstar Saga (USA).gba"),
        VaultSlot("castlevania_aos_us", "Castlevania: Aria of Sorrow (USA)", "GBA", "Castlevania - Aria of Sorrow", "", (".gba",), ("aria", "sorrow"), "Castlevania - Aria of Sorrow (USA).gba"),
        VaultSlot("pokemon_red_us", "Pokémon Red (USA)", "GB/GBC", "Pokemon Red and Blue", "pokemon_rb_options", (".gb", ".gbc"), ("pokemon", "red"), "Pokemon - Red Version (USA, Europe).gb"),
        VaultSlot("pokemon_crystal_us", "Pokémon Crystal (USA)", "GB/GBC", "Pokemon Crystal", "pokemon_crystal_options", (".gbc", ".gb"), ("pokemon", "crystal"), "Pokemon - Crystal Version (USA).gbc"),
        VaultSlot("ladx_us", "The Legend of Zelda: Link's Awakening DX (USA)", "GB/GBC", "Links Awakening DX", "ladx_options", (".gbc", ".gb"), ("awakening",), "Legend of Zelda, The - Link's Awakening DX (USA).gbc"),
        VaultSlot("zelda1_us", "The Legend of Zelda (NES)", "NES", "The Legend of Zelda", "tloz_options", (".nes",), ("legend", "zelda"), "Legend of Zelda, The (USA).nes"),
        VaultSlot("smb3_us", "Super Mario Bros. 3 (NES)", "NES", "Super Mario Bros. 3", "", (".nes",), ("mario", "bros", "3"), "Super Mario Bros. 3 (USA).nes"),
        VaultSlot("ff1_us", "Final Fantasy (NES)", "NES", "Final Fantasy", "ff1_options", (".nes",), ("final", "fantasy"), "Final Fantasy (USA).nes"),
        VaultSlot("sotn_us", "Castlevania: Symphony of the Night (PS1)", "PS1", "Castlevania - Symphony of the Night", "", (".bin", ".cue", ".chd"), ("symphony", "night"), "Castlevania - Symphony of the Night (USA).bin"),
    ]
    for ex in extras:
        if ex.key not in seen and ex.key != "alttp_ap":
            seen.add(ex.key)
            slots.append(ex)

    slots.sort(key=lambda s: (s.console != "SNES", s.label.lower()))
    return slots


# Canonical No-Intro unheadered MD5 / SHA-1 hashes for common randomizer base ROMs
KNOWN_ROM_HASHES: dict[str, dict[str, set[str]]] = {
    "alttp_jp": {
        "md5": {"03a63945398191337e896e5771f77173"},
        "sha1": {"6d4f10a8b10e10dbe624cb23cf03b88bb8252973"},
    },
    "sm_ju": {
        "md5": {"21f3e98df4780ee1c667b84e57d88675"},
        "sha1": {"da957f0d63d14cb441d215462904c4fa8519c613"},
    },
    "smw_us": {
        "md5": {"cdd3c8c37322978ca8669b34bc89c804"},
        "sha1": {"6b47bb75d16514b6a476aa0c73a683a2a4c18765"},
    },
    "soul_blazer_us": {
        "md5": {"83cf41d53a1b94a59c2f2d215d2d2c0b"},
        "sha1": {"c803d3c01e6b6229723681808239784839481557"},
    },
    "dkc2_us": {
        "md5": {"392822f46a52041f8665f54c469a4999", "f3b0c430e04f1e2e89d2213f683a44a5"},
        "sha1": {"8f6c504556982b15c82e78b7e9045a9e91952874", "c28c0687d434338156369951b504457350452383"},
    },
    "dkc3_us": {
        "md5": {"1208297254e2715471c68c94b2d53197"},
        "sha1": {"572191292241485c372185305749194037448905"},
    },
    "ffmq_us": {
        "md5": {"f7faeae5a847c098d677070920769ca2", "65987c1a54596f715d53184995679109"},
        "sha1": {"553314c70360341a647a912a98817c424295c488"},
    },
    "ff6_us": {
        "md5": {"e986575b98300f721ce27c180264d890", "f4149a900a06f3598229785c51b269a5"},
        "sha1": {"4f37e4274ac3b2ea1bedb08aa149d8fc5bb676e7", "a54a683566a352087353988190531521a9785966"},
    },
    "kdl3_us": {
        "md5": {"485b2c59881d18414d9f1b682c816434"},
        "sha1": {"9150275948271900244869712854994025558636"},
    },
    "lufia2_us": {
        "md5": {"6efc477d6202a14d124124739a83457c"},
        "sha1": {"0217121749272985525092466527948169087851"},
    },
    "evermore_us": {
        "md5": {"6e9c94511d04fac6e0a1e582c170be3a"},
        "sha1": {"0247228949191688891820714084699591947120"},
    },
    "yi_us": {
        "md5": {"0476999c18a391811340487872665893", "7006d80c122026c0c7b405a659283610"},
        "sha1": {"8f13143451751351477293681866944744181931"},
    },
    "earthbound_us": {
        "md5": {"a864b2e5c141d2dec1c4cbed75a42a85"},
        "sha1": {"236034c788369221849302685420312143118824"},
    },
    "chrono_trigger_us": {
        "md5": {"a2bc447961e52fd2227baed164f729dc"},
        "sha1": {"0460287518915111035681611744019804731100"},
    },
    "sm64_us": {
        "md5": {"20b854b239203baf6c961b850a4a51a2"},
        "sha1": {"9bef1128717f958171a4afac3ed78ee2bb4e86ce"},
    },
    "pokemon_emerald_us": {
        "md5": {"605b89b67018abcea91e693a4dd25be3"},
        "sha1": {"f3ae088181bf583e55daf962a92bb46f4f1d07b7"},
    },
    "minish_cap_eu": {
        "md5": {"2af78edbe244b5de44471368ae2b6f0b"},
        "sha1": {"cff2004628733071525500557181948195186910"},
    },
    "metroid_zm_us": {
        "md5": {"ebbce5a54cf3dfe0907754f259217284"},
        "sha1": {"5de8536afe1f0078ee6fe1089f890e8c7aa0a6e8"},
    },
    "pokemon_crystal_us": {
        "md5": {"9f2922b235a5eeb78d65594e82ef5dde", "301899b8087289a6436b0a241fbbb474"},
        "sha1": {"f4cd194bdee0d04ca4eac29e09b8e4e9d818c133", "f2f52230b536214ef7c9924f483392993e226cfb"},
    },
    "ladx_us": {
        "md5": {"07c211479386825042efb4ad31bb525f", "7351daa3c0a91d8f6fe2fbcca6182478"},
        "sha1": {"d90ac17e9bf17b6c61624ad9f05447bdb5efc01a", "1c091225688d966928cc74336dbef2e07d12a47c"},
    },
}


@dataclass
class RomVerification:
    status: str  # "verified" | "headered_verified" | "headered" | "mismatch" | "present" | "missing"
    md5: str = ""
    sha1: str = ""
    has_snes_header: bool = False
    badge_text: str = "○ Not Set"
    badge_color: str = "#6E7B96"
    tooltip: str = ""


_VERIFY_CACHE: dict[tuple[str, str, int, int], RomVerification] = {}


def has_snes_copier_header(path: Path, console: str = "SNES") -> bool:
    """Return True if a SNES .sfc/.smc file carries a 512-byte SMC copier header."""
    if console != "SNES" and path.suffix.lower() not in (".sfc", ".smc"):
        return False
    try:
        sz = path.stat().st_size
        return sz >= 512 and (sz % 1024) == 512
    except OSError:
        return False


def verify_rom_file(slot_key: str, rom_path: str | Path, console: str = "SNES") -> RomVerification:
    """Compute MD5/SHA-1 and detect SNES 512-byte copier headers (cached by path+mtime+size)."""
    if not rom_path:
        return RomVerification(status="missing", badge_text="○ Not Set", badge_color="#6E7B96")
    p = Path(rom_path)
    if not p.is_file():
        return RomVerification(status="missing", badge_text="⚠ Missing", badge_color="#FBBF24", tooltip=f"File not found:\n{p}")

    st = p.stat()
    cache_key = (slot_key, str(p), st.st_size, int(st.st_mtime))
    cached = _VERIFY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    headered = has_snes_copier_header(p, console)
    h_md5 = hashlib.md5()
    h_sha1 = hashlib.sha1()
    with open(p, "rb") as fh:
        if headered:
            fh.seek(512)
        while True:
            chunk = fh.read(131072)
            if not chunk:
                break
            h_md5.update(chunk)
            h_sha1.update(chunk)
    md5_hex = h_md5.hexdigest().lower()
    sha1_hex = h_sha1.hexdigest().lower()

    expected = KNOWN_ROM_HASHES.get(slot_key)
    hash_info = f"MD5:  {md5_hex}\nSHA1: {sha1_hex}"
    if expected:
        matched = (md5_hex in expected.get("md5", set())) or (sha1_hex in expected.get("sha1", set()))
        if matched and not headered:
            res = RomVerification(
                status="verified",
                md5=md5_hex,
                sha1=sha1_hex,
                has_snes_header=False,
                badge_text="✓ Verified",
                badge_color="#4ADE80",
                tooltip=f"Hash verified (unheadered)\n{hash_info}",
            )
        elif matched and headered:
            res = RomVerification(
                status="headered_verified",
                md5=md5_hex,
                sha1=sha1_hex,
                has_snes_header=True,
                badge_text="⚠ Headered",
                badge_color="#FBBF24",
                tooltip=f"512-byte SNES copier header detected (unheadered hash matches!).\nAuto-stripped before patching, or click Strip 512B to save a clean .sfc.\n{hash_info}",
            )
        else:
            extra_hint = "Check region/revision if patching fails."
            if slot_key == "alttp_jp":
                if md5_hex == "608c22b8ff930c62dc2de54bcd6eba72":
                    extra_hint = (
                        "This is the USA version of A Link to the Past.\n"
                        "ALTTPR requires the Japan 1.0 ROM: 'Zelda no Densetsu - Kamigami no Triforce (Japan).sfc'."
                    )
                else:
                    extra_hint = (
                        "ALTTPR requires the Japan 1.0 ROM ('Zelda no Densetsu - Kamigami no Triforce (Japan).sfc')."
                    )
            elif slot_key == "sm_ju":
                extra_hint = "Super Metroid randomizers require the Japan/USA (JU) unheadered ROM."
            res = RomVerification(
                status="mismatch",
                md5=md5_hex,
                sha1=sha1_hex,
                has_snes_header=headered,
                badge_text="⚠ Wrong ROM?",
                badge_color="#FB923C",
                tooltip=f"Hash does not match expected clean ROM.\n{extra_hint}\n\n{hash_info}",
            )
    else:
        if headered:
            res = RomVerification(
                status="headered",
                md5=md5_hex,
                sha1=sha1_hex,
                has_snes_header=True,
                badge_text="⚠ Headered",
                badge_color="#FBBF24",
                tooltip=f"512-byte SNES copier header detected.\nAuto-stripped before patching, or click Strip 512B.\n{hash_info}",
            )
        else:
            res = RomVerification(
                status="present",
                md5=md5_hex,
                sha1=sha1_hex,
                has_snes_header=False,
                badge_text="✓ Ready",
                badge_color="#4ADE80",
                tooltip=f"Unheadered ROM ready\n{hash_info}",
            )

    _VERIFY_CACHE[cache_key] = res
    return res


def ensure_unheadered_snes_rom(rom_path: str | Path) -> tuple[Path, bool]:
    """Return an unheadered SNES ROM path. If input has a 512B copier header, strip it into a cached temp .sfc."""
    p = Path(rom_path)
    if not p.is_file() or not has_snes_copier_header(p, "SNES"):
        return p, False
    cache_dir = Path(tempfile.gettempdir()) / "rando_unheadered_roms"
    cache_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        fh.seek(512)
        while True:
            chunk = fh.read(131072)
            if not chunk:
                break
            h.update(chunk)
    clean_path = cache_dir / f"{p.stem}.{h.hexdigest()[:10]}.sfc"
    if not clean_path.is_file() or clean_path.stat().st_size != (p.stat().st_size - 512):
        with open(p, "rb") as src, open(clean_path, "wb") as dst:
            src.seek(512)
            shutil.copyfileobj(src, dst, length=131072)
    return clean_path, True


def strip_snes_header_to_sfc(rom_path: Path) -> Path:
    """Create a clean unheadered .sfc next to a headered .smc/.sfc ROM and return its path."""
    if not has_snes_copier_header(rom_path, "SNES"):
        return rom_path
    dest = rom_path.with_name(f"{rom_path.stem} (unheadered).sfc")
    if rom_path.suffix.lower() == ".smc" and not rom_path.with_suffix(".sfc").exists():
        dest = rom_path.with_suffix(".sfc")
    with open(rom_path, "rb") as src, open(dest, "wb") as dst:
        src.seek(512)
        shutil.copyfileobj(src, dst, length=131072)
    return dest


# Strict regex patterns per vault slot so Scan ROM Folder never false-matches sequels or unrelated games
SLOT_MATCH_REGEX: dict[str, str] = {
    "alttp_jp": r"(kamigami no triforce|link to the past.*(japan|\(j\)))",
    "sm_ju": r"\bsuper metroid\b",
    "smw_us": r"\bsuper mario world\b(?!\s*2)",
    "soul_blazer_us": r"\bsoul blazer\b",
    "dkc2_us": r"\bdonkey kong country\s*2\b",
    "dkc3_us": r"\bdonkey kong country\s*3\b",
    "ffmq_us": r"\bfinal fantasy\b.*\bmystic quest\b",
    "ff6_us": r"\bfinal fantasy\s*(iii|vi|3|6)\b",
    "kdl3_us": r"\bkirby'?s?\s+dream\s+land\s*3\b",
    "lufia2_us": r"\blufia\s*(ii|2)\b",
    "evermore_us": r"\bsecret of evermore\b",
    "yi_us": r"(yoshi'?s\s+island|super mario world\s*2)",
    "smrpg_us": r"\bsuper mario rpg\b",
    "chrono_trigger_us": r"\bchrono trigger\b",
    "earthbound_us": r"\bearthbound\b",
    "terranigma_eu": r"\bterranigma\b",
    "mmx_us": r"\bmega man x\b(?!\s*[23])",
    "mmx2_us": r"\bmega man x\s*2\b",
    "mmx3_us": r"\bmega man x\s*3\b",
    "sm64_us": r"\bsuper mario 64\b",
    "bk_us": r"\bbanjo[-\s]*kazooie\b",
    "paper_mario_us": r"\bpaper mario\b",
    "pokemon_emerald_us": r"\bpok[eé]mon\b.*\bemerald\b",
    "pokemon_firered_us": r"\bpok[eé]mon\b.*\bfire\s*red\b",
    "minish_cap_eu": r"\bminish cap\b",
    "metroid_zm_us": r"\bmetroid\b.*\bzero mission\b",
    "metroid_fusion_us": r"\bmetroid\s+fusion\b",
    "mlss_us": r"\bsuperstar saga\b",
    "castlevania_aos_us": r"\baria of sorrow\b",
    "pokemon_red_us": r"\bpok[eé]mon\b.*\bred\b(?!.*fire)",
    "pokemon_crystal_us": r"\bpok[eé]mon\b.*\bcrystal\b",
    "ladx_us": r"\blink'?s\s+awakening\s*dx\b",
    "zelda1_us": r"\blegend of zelda\b(?!.*(link|adventure|ocarina|majora|minish|oracle|phantom|spirit|wind|twilight|skyward))",
    "smb3_us": r"\bsuper mario bros\.?\s*3\b",
    "ff1_us": r"\bfinal fantasy\b(?!\s*(ii|iii|iv|v|vi|2|3|4|5|6|mystic|tactics|adventure|legend))",
    "sotn_us": r"\bsymphony of the night\b",
}


def _match_slot_candidate(slot: VaultSlot, candidates: list[Path]) -> Path | None:
    """Return the best clean ROM match for a VaultSlot, or None if no strict match exists."""
    pat = SLOT_MATCH_REGEX.get(slot.key)
    if not pat:
        return None
    rx = re.compile(pat, re.IGNORECASE)
    matches: list[tuple[int, Path]] = []
    for cand in candidates:
        if slot.exts and cand.suffix.lower() not in slot.exts:
            continue
        nm = cand.stem
        low = nm.lower()
        if not rx.search(nm):
            continue
        # Score: prefer clean (USA)/(Japan)/(Europe) dumps over betas/protos/hacks/revs
        score = 0
        if any(bad in low for bad in ("(beta", "(proto", "(demo", "(sample", "[h", "[b", "hack", "randomizer")):
            score -= 50
        if slot.key == "alttp_jp":
            if "(japan)" in low and "(rev" not in low:
                score += 20
        elif slot.key.endswith("_eu"):
            if "(europe)" in low:
                score += 15
        else:
            if "(usa" in low:
                score += 15
        if "(rev" not in low:
            score += 3
        matches.append((score, cand))
    if not matches:
        return None
    matches.sort(key=lambda t: (-t[0], len(t[1].name)))
    return matches[0][1]


CLEAN_BASE_ROMS_DIR = APP_DIR / "Clean Base ROMs"

ALL_ROM_EXTS = {
    ".sfc", ".smc", ".nes", ".gb", ".gbc", ".gba", ".nds",
    ".z64", ".n64", ".v64", ".md", ".gen", ".sms", ".bin", ".cue", ".chd", ".iso",
}


def extract_rom_from_zip_if_needed(path: Path, allowed_exts: tuple[str, ...] | set[str] | None = None) -> Path | None:
    """If path is a .zip containing a ROM, extract it into Clean Base ROMs/ and return the extracted path."""
    if path.suffix.lower() != ".zip":
        return path
    exts = {e.lower() for e in (allowed_exts or ALL_ROM_EXTS)}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            rom_infos = [
                info
                for info in zf.infolist()
                if not info.is_dir() and Path(info.filename).suffix.lower() in exts
            ]
            if not rom_infos:
                return None
            # Prefer largest ROM inside the archive
            rom_infos.sort(key=lambda i: -i.file_size)
            chosen = rom_infos[0]
            CLEAN_BASE_ROMS_DIR.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r'[<>:"/\\|?*]+', "_", Path(chosen.filename).name).strip()
            dest = CLEAN_BASE_ROMS_DIR / safe_name
            if not dest.is_file() or dest.stat().st_size != chosen.file_size:
                with zf.open(chosen, "r") as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, length=131072)
            return dest
    except Exception:
        return None


def count_vault_roms(prefs: dict | None = None) -> tuple[int, int]:
    """Return (linked_count, total_slots) for the Clean Base ROMs vault."""
    if prefs is None:
        prefs = load_roller_prefs()
    base_roms = prefs.get("base_roms", {})
    all_slots = get_all_vault_slots(prefs)
    linked = sum(1 for s in all_slots if os.path.isfile(str(base_roms.get(s.key, ""))))
    return linked, len(all_slots)


def format_friendly_error(raw_msg: str) -> tuple[str, str]:
    """Translate raw technical errors into plain-English guidance + suggested action ('setup'|'vault'|'')."""
    msg = (raw_msg or "").strip()
    low = msg.lower()
    if any(k in low for k in ("retroarch", "not installed", "archipelago not found", "snes9x-nwa", "poptracker executable")):
        return (
            "One of the required tools isn't installed or configured yet.\n\n"
            "Click 'Open Setup Check' to install everything automatically in one click.",
            "setup",
        )
    if any(k in low for k in ("checksum", "md5", "sha1", "hash", "base rom missing", "required base rom", "invalid rom", "kamigami")):
        return (
            "Your clean base ROM either isn't linked yet or doesn't match the expected version/region.\n\n"
            "Tip: A Link to the Past requires the Japan 1.0 ROM, and most other games use clean USA ROMs "
            "(.zip files are unzipped automatically!).",
            "vault",
        )
    if "errno 111" in low or "connection refused" in low or "could not reach archipelago" in low:
        return (
            "Couldn't connect to the Archipelago server.\n\n"
            "Check that the room is active (or wait a few seconds for the local Solo server to start) and try again.",
            "",
        )
    if "timed out" in low or "timeout" in low:
        return (
            "The operation took too long and timed out.\n\n"
            "Check your internet connection and try again — seed servers can occasionally be busy.",
            "",
        )
    if "duplicate key" in low and "yaml" in low:
        return (
            "One of the Archipelago settings (.yaml) files had a duplicate option.\n\n"
            "Try clicking 'Reset Defaults' or regenerating your YAML file.",
            "",
        )
    return (msg, "")


def scan_folder_into_vault(folder: Path, prefs: dict, overwrite: bool = False) -> int:
    """Scan a folder (depth <= 3) for clean ROMs (including inside .zip archives) and auto-match them."""
    all_exts = {e for s in VAULT_SLOTS for e in s.exts}
    candidates: list[Path] = []
    zip_candidates: list[tuple[Path, str]] = []  # (zip_path, inner_rom_name)
    base_depth = len(folder.parts)
    for dirpath, dirnames, filenames in os.walk(folder):
        depth = len(Path(dirpath).parts) - base_depth
        if depth >= 3:
            dirnames[:] = []
        for fn in filenames:
            p = Path(dirpath) / fn
            suf = p.suffix.lower()
            if suf in all_exts:
                candidates.append(p)
            elif suf == ".zip":
                try:
                    with zipfile.ZipFile(p, "r") as zf:
                        for zi in zf.infolist():
                            if not zi.is_dir() and Path(zi.filename).suffix.lower() in all_exts:
                                zip_candidates.append((p, Path(zi.filename).name))
                                break
                except Exception:
                    continue

    # Build virtual candidate paths for zipped ROMs so _match_slot_candidate can score them identically
    zip_map: dict[Path, Path] = {}
    all_cands = list(candidates)
    for zp, inner_name in zip_candidates:
        virt = zp.parent / inner_name
        if virt not in all_cands:
            zip_map[virt] = zp
            all_cands.append(virt)

    base_roms = prefs.setdefault("base_roms", {})
    matched = 0
    for slot in VAULT_SLOTS:
        if not overwrite and os.path.isfile(str(base_roms.get(slot.key, ""))):
            continue
        best = _match_slot_candidate(slot, all_cands)
        if best is not None:
            if best in zip_map:
                extracted = extract_rom_from_zip_if_needed(zip_map[best], slot.exts or all_exts)
                if extracted is None or not extracted.is_file():
                    continue
                best = extracted
            base_roms[slot.key] = str(best)
            matched += 1
    return matched


VAULT_SLOTS: list[VaultSlot] = _build_default_vault_slots()


def get_all_vault_slots(prefs: dict | None = None) -> list[VaultSlot]:
    """Return built-in vault slots plus any custom slots added by the user."""
    if prefs is None:
        prefs = load_roller_prefs()
    slots = list(VAULT_SLOTS)
    known_keys = {s.key for s in slots}
    custom_meta = prefs.get("custom_vault_labels", {})
    for k, path in prefs.get("base_roms", {}).items():
        if k not in known_keys:
            lbl = custom_meta.get(k) or k.replace("_", " ").title()
            slots.append(VaultSlot(key=k, label=lbl, console="Custom", exts=()))
    return slots


def find_vault_slot_for_ap_game(ap_game: str) -> VaultSlot | None:
    """Find the best matching VaultSlot for an Archipelago game name."""
    g = (ap_game or "").strip().lower()
    if not g:
        return None
    for s in VAULT_SLOTS:
        if s.ap_game.lower() == g:
            return s
    for s in VAULT_SLOTS:
        if g in s.ap_game.lower() or g in s.label.lower():
            return s
    return None


def sync_vault_to_ap_host_yaml(prefs: dict | None = None) -> None:
    """Push any configured base ROMs with host_yaml_section into Archipelago's host.yaml."""
    if prefs is None:
        prefs = load_roller_prefs()
    base_roms = prefs.get("base_roms", {})
    for slot in VAULT_SLOTS:
        if slot.host_yaml_section:
            rp = str(base_roms.get(slot.key, "")).strip()
            if rp and os.path.isfile(rp):
                try:
                    _update_ap_host_yaml_rom(slot.host_yaml_section, rp)
                except Exception:
                    pass


def save_vault_rom(key: str, rom_path: str, custom_label: str = "") -> dict:
    """Persist a base ROM path into roller-prefs.json and sync to AP host.yaml."""
    prefs = load_roller_prefs()
    base_roms = prefs.setdefault("base_roms", {})
    if rom_path:
        base_roms[key] = rom_path
    else:
        base_roms.pop(key, None)
    if custom_label:
        prefs.setdefault("custom_vault_labels", {})[key] = custom_label
    save_roller_prefs(prefs)
    sync_vault_to_ap_host_yaml(prefs)
    return prefs


# ---------------------------------------------------------------------------
# Tool Readiness Checker
# ---------------------------------------------------------------------------

@dataclass
class ToolStatus:
    key: str
    name: str
    ok: bool
    detail: str
    action_label: str = ""
    download_url: str = ""


def check_tools_status() -> list[ToolStatus]:
    """Check whether RetroArch, PopTracker, SNI, and Archipelago are installed and ready."""
    results: list[ToolStatus] = []

    # 1. Emulator (RetroArch on Windows / macOS / Linux)
    ra_ok = False
    ra_detail = "Not installed"
    if IS_WINDOWS:
        try:
            from emulator_settings import (
                _detect_windows_retroarch_dir,
                load_machine_paths,
                resolve_logical_path,
                save_machine_paths,
            )
            ra_exe = resolve_logical_path("retroarch")
            if not ra_exe.is_file():
                detected_dir = _detect_windows_retroarch_dir()
                cand = detected_dir / "retroarch.exe"
                if cand.is_file():
                    ra_exe = cand
                    mp = load_machine_paths(create_if_missing=True)
                    mp["paths"]["retroarch"] = str(cand)
                    mp["paths"]["retroarch_cores"] = str(detected_dir / "cores")
                    mp["paths"]["retroarch_shaders"] = str(detected_dir / "shaders" / "shaders_slang")
                    save_machine_paths(mp)
        except Exception:
            ra_exe = Path(r"C:\RetroArch-Win64\retroarch.exe")
        if ra_exe.is_file():
            ra_ok = True
            ra_detail = f"Ready ({ra_exe})"
        results.append(
            ToolStatus(
                key="retroarch",
                name="RetroArch",
                ok=ra_ok,
                detail=ra_detail,
                action_label="Download" if not ra_ok else "",
                download_url="https://www.retroarch.com/?page=platforms",
            )
        )
    elif IS_MACOS:
        try:
            from emulator_settings import _detect_macos_retroarch_bin, resolve_logical_path
            ra_exe = resolve_logical_path("retroarch")
            if not ra_exe.is_file():
                ra_exe = _detect_macos_retroarch_bin()
        except Exception:
            ra_exe = Path("/Applications/RetroArch.app/Contents/MacOS/RetroArch")
        if ra_exe.is_file():
            ra_ok = True
            ra_detail = f"Ready ({ra_exe})"
        elif shutil.which("retroarch"):
            ra_ok = True
            ra_detail = f"Ready ({shutil.which('retroarch')})"
        results.append(
            ToolStatus(
                key="retroarch",
                name="RetroArch",
                ok=ra_ok,
                detail=ra_detail,
                action_label="Download" if not ra_ok else "",
                download_url="https://www.retroarch.com/?page=platforms",
            )
        )
    else:
        try:
            if shutil.which("flatpak"):
                r = subprocess.run(
                    ["flatpak", "info", "org.libretro.RetroArch"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                if r.returncode == 0:
                    ra_ok = True
                    ra_detail = "Installed (Flatpak)"
        except Exception:
            pass
        if not ra_ok and shutil.which("retroarch"):
            ra_ok = True
            ra_detail = f"Installed ({shutil.which('retroarch')})"
        results.append(
            ToolStatus(
                key="retroarch",
                name="RetroArch",
                ok=ra_ok,
                detail=ra_detail,
                action_label="Install Flatpak" if not ra_ok else "",
                download_url="https://flathub.org/apps/org.libretro.RetroArch",
            )
        )

    # 2. PopTracker
    pt_ok = POPTRACKER_BIN.is_file()
    results.append(
        ToolStatus(
            key="poptracker",
            name="PopTracker",
            ok=pt_ok,
            detail=f"Ready ({POPTRACKER_BIN.name})" if pt_ok else "Missing (needed for map & item tracking)",
            action_label="Download" if not pt_ok else "",
            download_url="https://github.com/black-sliver/PopTracker/releases/latest",
        )
    )

    # 3. SNI
    sni_ok = SNI_BIN.is_file() or bool(shutil.which("sni"))
    results.append(
        ToolStatus(
            key="sni",
            name="SNI Auto-Tracker",
            ok=sni_ok,
            detail="Ready (SNES auto-tracking)" if sni_ok else "Missing (needed for SNES auto-tracking & AP)",
            action_label="Download" if not sni_ok else "",
            download_url="https://github.com/alttpo/sni/releases/latest",
        )
    )

    # 4. Archipelago
    ap_bin = find_archipelago_appimage()
    ap_ok = ap_bin is not None
    results.append(
        ToolStatus(
            key="archipelago",
            name="Archipelago",
            ok=ap_ok,
            detail=f"Ready ({ap_bin.name})" if ap_bin else "Missing (needed for AP multiworld & solo AP seeds)",
            action_label="Download" if not ap_ok else "",
            download_url="https://github.com/ArchipelagoMW/Archipelago/releases/latest",
        )
    )

    return results


def _download_github_release_asset(repo: str, name_matcher: Callable[[str], bool], dest_path: Path, on_progress=None) -> Path:
    """Download the latest matching GitHub release asset to dest_path."""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(api_url, headers={"User-Agent": "Rando-Launcher"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        rel = json.loads(resp.read().decode("utf-8"))
    asset_url = ""
    asset_name = ""
    for a in rel.get("assets", []):
        nm = str(a.get("name", ""))
        if name_matcher(nm):
            asset_url = str(a.get("browser_download_url", ""))
            asset_name = nm
            break
    if not asset_url:
        raise RuntimeError(f"Could not find a matching release asset in {repo}.")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req2 = urllib.request.Request(asset_url, headers={"User-Agent": "Rando-Launcher"})
    with urllib.request.urlopen(req2, timeout=180) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        tmp_dl = dest_path.parent / f".dl_{asset_name}"
        with open(tmp_dl, "wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress and total > 0:
                    on_progress(int(done * 100 / total))
    return tmp_dl


def _merge_move_tree(src_dir: Path, dst_dir: Path) -> None:
    """Move all entries from src_dir into dst_dir, overwriting existing files cleanly (avoids WinError 183)."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in list(src_dir.iterdir()):
        target = dst_dir / item.name
        if item.is_dir():
            _merge_move_tree(item, target)
            try:
                item.rmdir()
            except OSError:
                pass
        else:
            if target.exists() or target.is_symlink():
                target.unlink()
            shutil.move(str(item), str(target))
    try:
        src_dir.rmdir()
    except OSError:
        pass


def install_tool_sync(key: str, on_progress=None) -> str:
    """Download/install a missing tool for the current OS (Windows, macOS, or Linux)."""
    if IS_WINDOWS:
        if key == "poptracker":
            pt_dir = APP_DIR / "tools" / "poptracker"
            tmp = _download_github_release_asset(
                "black-sliver/PopTracker",
                lambda n: "win64" in n.lower() and n.lower().endswith(".zip"),
                pt_dir / "poptracker.zip",
                on_progress=on_progress,
            )
            pt_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp, "r") as zf:
                zf.extractall(pt_dir)
            tmp.unlink(missing_ok=True)
            children = [p for p in pt_dir.iterdir() if p.is_dir() and (p / "poptracker.exe").is_file()]
            if children:
                _merge_move_tree(children[0], pt_dir)
            return f"Installed PopTracker to {POPTRACKER_BIN}"

        if key == "sni":
            sni_dir = APP_DIR / "tools" / "sni"
            tmp = _download_github_release_asset(
                "alttpo/sni",
                lambda n: "windows-amd64" in n.lower() and n.lower().endswith(".zip"),
                sni_dir / "sni.zip",
                on_progress=on_progress,
            )
            sni_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp, "r") as zf:
                zf.extractall(sni_dir)
            tmp.unlink(missing_ok=True)
            children = [p for p in sni_dir.iterdir() if p.is_dir() and (p / "sni.exe").is_file()]
            if children:
                _merge_move_tree(children[0], sni_dir)
            return f"Installed SNI to {SNI_BIN}"

        if key == "archipelago":
            dl_dir = Path.home() / "Downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            tmp = _download_github_release_asset(
                "ArchipelagoMW/Archipelago",
                lambda n: n.lower().endswith(".exe") and ("setup" in n.lower() or "win" in n.lower()),
                dl_dir / "Setup-Archipelago.exe",
                on_progress=on_progress,
            )
            dest = dl_dir / tmp.name.removeprefix(".dl_")
            if dest.exists():
                dest.unlink()
            shutil.move(str(tmp), str(dest))
            os.startfile(str(dest))
            return f"Downloaded Windows installer to {dest} and launched it — finish setup, then click Re-Check."

        if key == "retroarch":
            dl_dir = Path.home() / "Downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(
                "https://api.github.com/repos/libretro/RetroArch/releases/latest",
                headers={"User-Agent": "Rando-Launcher"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                rel = json.loads(resp.read().decode("utf-8"))
            ver = str(rel.get("tag_name", "")).lstrip("v")
            if not ver:
                raise RuntimeError("Could not determine latest RetroArch version.")
            installer_url = f"https://buildbot.libretro.com/stable/{ver}/windows/x86_64/RetroArch-Win64-setup.exe"
            dest = dl_dir / f"RetroArch-{ver}-Win64-setup.exe"
            tmp_dl = dl_dir / f".dl_RetroArch-{ver}-Win64-setup.exe"
            req2 = urllib.request.Request(installer_url, headers={"User-Agent": "Rando-Launcher"})
            with urllib.request.urlopen(req2, timeout=300) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with open(tmp_dl, "wb") as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        if on_progress and total > 0:
                            on_progress(int(done * 100 / total))
            if dest.exists():
                dest.unlink()
            shutil.move(str(tmp_dl), str(dest))
            os.startfile(str(dest))
            return f"Downloaded RetroArch {ver} installer to {dest} and launched it — finish setup, then click Re-Check."

        raise ValueError(f"Unknown tool key: {key}")

    if IS_MACOS:
        dl_dir = Path.home() / "Downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        arch_tok = "arm64" if "arm" in platform.machine().lower() else "amd64"

        if key == "poptracker":
            tmp = _download_github_release_asset(
                "black-sliver/PopTracker",
                lambda n: ("macos" in n.lower() or "osx" in n.lower() or "darwin" in n.lower())
                and n.lower().endswith((".dmg", ".zip", ".tar.gz")),
                dl_dir / "PopTracker-macOS",
                on_progress=on_progress,
            )
            dest = dl_dir / tmp.name.removeprefix(".dl_")
            if dest.exists():
                dest.unlink()
            shutil.move(str(tmp), str(dest))
            open_path_native(str(dest))
            return f"Downloaded PopTracker to {dest} and opened it — drag PopTracker.app into /Applications, then click Re-Check."

        if key == "sni":
            tmp = _download_github_release_asset(
                "alttpo/sni",
                lambda n: f"darwin-{arch_tok}" in n.lower() and n.lower().endswith((".tar.gz", ".tar.xz", ".zip")),
                BIN_DIR / "sni_mac.archive",
                on_progress=on_progress,
            )
            sni_dir = APP_DIR / "tools" / "sni"
            sni_dir.mkdir(parents=True, exist_ok=True)
            if tmp.name.lower().endswith(".zip"):
                with zipfile.ZipFile(tmp, "r") as zf:
                    zf.extractall(sni_dir)
            else:
                with tarfile.open(tmp, "r:*") as tf:
                    tf.extractall(sni_dir)
            tmp.unlink(missing_ok=True)
            found = next((p for p in sni_dir.rglob("sni") if p.is_file()), None)
            if not found:
                raise RuntimeError("Downloaded SNI archive did not contain 'sni' binary.")
            os.chmod(found, 0o755)
            BIN_DIR.mkdir(parents=True, exist_ok=True)
            if SNI_BIN.exists() or SNI_BIN.is_symlink():
                SNI_BIN.unlink()
            SNI_BIN.symlink_to(found)
            return f"Installed SNI to {SNI_BIN}"

        if key == "archipelago":
            tmp = _download_github_release_asset(
                "ArchipelagoMW/Archipelago",
                lambda n: ("macos" in n.lower() or "darwin" in n.lower() or "osx" in n.lower())
                and n.lower().endswith((".dmg", ".pkg", ".zip")),
                dl_dir / "Archipelago-macOS.dmg",
                on_progress=on_progress,
            )
            dest = dl_dir / tmp.name.removeprefix(".dl_")
            if dest.exists():
                dest.unlink()
            shutil.move(str(tmp), str(dest))
            open_path_native(str(dest))
            return f"Downloaded Archipelago to {dest} and opened it — drag Archipelago.app into /Applications, then click Re-Check."

        if key == "retroarch":
            req = urllib.request.Request(
                "https://api.github.com/repos/libretro/RetroArch/releases/latest",
                headers={"User-Agent": "Rando-Launcher"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                rel = json.loads(resp.read().decode("utf-8"))
            ver = str(rel.get("tag_name", "")).lstrip("v")
            if not ver:
                raise RuntimeError("Could not determine latest RetroArch version.")
            dmg_url = f"https://buildbot.libretro.com/stable/{ver}/apple/osx/universal/RetroArch_Metal.dmg"
            dest = dl_dir / f"RetroArch-{ver}-Metal.dmg"
            tmp_dl = dl_dir / f".dl_RetroArch-{ver}-Metal.dmg"
            req2 = urllib.request.Request(dmg_url, headers={"User-Agent": "Rando-Launcher"})
            with urllib.request.urlopen(req2, timeout=300) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with open(tmp_dl, "wb") as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        if on_progress and total > 0:
                            on_progress(int(done * 100 / total))
            if dest.exists():
                dest.unlink()
            shutil.move(str(tmp_dl), str(dest))
            open_path_native(str(dest))
            return f"Downloaded RetroArch {ver} Metal DMG to {dest} — drag RetroArch.app into /Applications, then click Re-Check."

        raise ValueError(f"Unknown tool key: {key}")

    if key == "poptracker":
        tmp = _download_github_release_asset(
            "black-sliver/PopTracker",
            lambda n: n.lower().endswith(".appimage") and "x86_64" in n.lower(),
            POPTRACKER_BIN,
            on_progress=on_progress,
        )
        shutil.move(str(tmp), str(POPTRACKER_BIN))
        os.chmod(POPTRACKER_BIN, 0o755)
        return f"Installed PopTracker to {POPTRACKER_BIN}"

    if key == "sni":
        tmp = _download_github_release_asset(
            "alttpo/sni",
            lambda n: "linux-amd64" in n.lower() and "notray" in n.lower() and n.lower().endswith(".tar.xz"),
            BIN_DIR / "sni.tar.xz",
            on_progress=on_progress,
        )
        sni_dir = APP_DIR / "tools" / "sni"
        sni_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tmp, "r:xz") as tf:
            tf.extractall(sni_dir)
        tmp.unlink(missing_ok=True)
        found = next((p for p in sni_dir.rglob("sni") if p.is_file()), None)
        if not found:
            raise RuntimeError("Downloaded SNI archive did not contain 'sni' binary.")
        os.chmod(found, 0o755)
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        if SNI_BIN.exists() or SNI_BIN.is_symlink():
            SNI_BIN.unlink()
        SNI_BIN.symlink_to(found)
        return f"Installed SNI to {SNI_BIN}"

    if key == "archipelago":
        apps_dir = Path.home() / "Applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        dest = apps_dir / "Archipelago.AppImage"
        tmp = _download_github_release_asset(
            "ArchipelagoMW/Archipelago",
            lambda n: n.lower().endswith(".appimage") and "linux" in n.lower(),
            dest,
            on_progress=on_progress,
        )
        shutil.move(str(tmp), str(dest))
        os.chmod(dest, 0o755)
        return f"Installed Archipelago to {dest}"

    if key == "retroarch":
        if shutil.which("flatpak"):
            r = subprocess.run(
                ["flatpak", "install", "-y", "flathub", "org.libretro.RetroArch"],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if r.returncode == 0:
                return "Installed RetroArch via Flatpak!"
            raise RuntimeError((r.stderr or r.stdout or "Flatpak install failed.").strip()[-400:])
        raise RuntimeError("Flatpak is not available — please install RetroArch from your package manager.")

    raise ValueError(f"Unknown tool key: {key}")


class _ToolInstallWorker(QObject):
    progress = Signal(int)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, key: str) -> None:
        super().__init__()
        self.key = key

    def run(self) -> None:
        try:
            msg = install_tool_sync(self.key, on_progress=self.progress.emit)
            self.finished.emit(msg)
        except Exception as exc:
            self.failed.emit(str(exc))


class _BatchToolInstallWorker(QObject):
    progress = Signal(int)
    status = Signal(str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, items: list[tuple[str, str]]) -> None:
        super().__init__()
        self.items = items

    def run(self) -> None:
        done_msgs: list[str] = []
        errors: list[str] = []
        total = len(self.items)
        for idx, (key, name) in enumerate(self.items, start=1):
            self.status.emit(f"Installing {name} ({idx}/{total})...")
            self.progress.emit(0)
            try:
                msg = install_tool_sync(key, on_progress=self.progress.emit)
                done_msgs.append(f"✓ {name}: {msg}")
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        if errors and not done_msgs:
            self.failed.emit("\n".join(errors))
        elif errors:
            self.finished.emit(f"Installed {len(done_msgs)}/{total} tool(s). Issues: {'; '.join(errors)}")
        else:
            self.finished.emit(f"✓ Finished installing {len(done_msgs)} tool(s)! Finish any open installers, then click Re-Check.")


class ToolStatusStrip(QFrame):
    """Compact horizontal green-checkmark strip showing RetroArch / PopTracker / SNI / Archipelago."""

    clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(10, 6, 10, 6)
        self.lay.setSpacing(12)
        self.refresh()

    def refresh(self) -> bool:
        while self.lay.count():
            item = self.lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        statuses = check_tools_status()
        all_ok = all(s.ok for s in statuses)
        for st in statuses:
            icon = "✓" if st.ok else "✗"
            color = "#4ADE80" if st.ok else "#FBBF24"
            lbl = QLabel(f"{icon} {st.name}")
            lbl.setToolTip(st.detail)
            lbl.setStyleSheet(f"color: {color}; font-size: 11.5px; font-weight: 600; border: none;")
            self.lay.addWidget(lbl)

        self.lay.addStretch(1)
        btn = QPushButton("Setup Check" if all_ok else "Install Missing...")
        btn.setStyleSheet(
            "QPushButton { padding: 3px 10px; font-size: 11px; border-radius: 6px; "
            + ("background-color: #2A2315; border: 1px solid #F59E0B; color: #FDE68A; }" if not all_ok else "}")
        )
        btn.clicked.connect(self._open_checker)
        self.lay.addWidget(btn)
        return all_ok

    def _open_checker(self) -> None:
        dlg = SetupChecklistDialog(self.window())
        dlg.exec()
        self.refresh()
        self.clicked.emit()


class SetupChecklistDialog(QDialog):
    """Friendly First-Run / Setup Checklist with green checkmarks and 1-click installers."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Setup Check — Required Tools")
        self.setMinimumWidth(560)

        self.lay = QVBoxLayout(self)
        self.lay.setSpacing(10)

        intro = QLabel(
            "Rando Launcher needs these tools to play, auto-track, and join Archipelago multiworlds. "
            "Green checkmarks mean you're ready to go!"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        self.lay.addWidget(intro)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(8)
        self.lay.addLayout(self.rows_box)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setVisible(False)
        self.lay.addWidget(self.progress)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        self.status_lbl.setWordWrap(True)
        self.lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        btn_refresh = QPushButton("Re-Check")
        btn_refresh.clicked.connect(self._rebuild)
        btns.addWidget(btn_refresh)
        self.btn_install_all = QPushButton("Install All Missing")
        self.btn_install_all.setObjectName("Primary")
        self.btn_install_all.setToolTip("Automatically download and install every tool that is missing")
        self.btn_install_all.clicked.connect(self._install_all_missing)
        btns.addWidget(self.btn_install_all)
        btns.addStretch(1)
        btn_close = QPushButton("Done")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        self.lay.addLayout(btns)

        self._rebuild()

    def _rebuild(self) -> None:
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        statuses = check_tools_status()
        missing = [(st.key, st.name) for st in statuses if not st.ok]
        self._missing_tools = missing
        self.btn_install_all.setVisible(bool(missing))
        self.btn_install_all.setEnabled(bool(missing))
        if missing:
            self.btn_install_all.setText(f"Install All Missing ({len(missing)})")
        for st in statuses:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #161B26; border: 1px solid #263044; border-radius: 8px; }"
            )
            hl = QHBoxLayout(card)
            hl.setContentsMargins(12, 10, 12, 10)
            hl.setSpacing(10)

            badge = QLabel("✓" if st.ok else "✗")
            badge.setFixedWidth(22)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(
                f"color: {'#4ADE80' if st.ok else '#FBBF24'}; font-size: 16px; font-weight: 700; border: none;"
            )
            hl.addWidget(badge)

            txt = QVBoxLayout()
            txt.setSpacing(2)
            t1 = QLabel(st.name)
            t1.setStyleSheet("color: #F4F6FB; font-weight: 700; font-size: 13px; border: none;")
            t2 = QLabel(st.detail)
            t2.setStyleSheet(f"color: {'#86EFAC' if st.ok else '#9AA7C2'}; font-size: 11.5px; border: none;")
            txt.addWidget(t1)
            txt.addWidget(t2)
            hl.addLayout(txt, 1)

            if not st.ok:
                btn_dl = QPushButton(st.action_label or "Install")
                btn_dl.setObjectName("Primary")
                btn_dl.clicked.connect(lambda _=False, k=st.key, n=st.name: self._install(k, n))
                hl.addWidget(btn_dl)
                if st.download_url:
                    btn_web = QPushButton("Releases ↗")
                    btn_web.clicked.connect(lambda _=False, u=st.download_url: QDesktopServices.openUrl(QUrl(u)))
                    hl.addWidget(btn_web)
            else:
                ok_lbl = QLabel("Ready")
                ok_lbl.setStyleSheet("color: #4ADE80; font-weight: 600; font-size: 12px; border: none;")
                hl.addWidget(ok_lbl)

            self.rows_box.addWidget(card)

    def _install(self, key: str, name: str) -> None:
        self.btn_install_all.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status_lbl.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.status_lbl.setText(f"Downloading & installing {name}...")
        self._worker = _ToolInstallWorker(key)
        self._worker.progress.connect(self.progress.setValue)
        self._worker.finished.connect(self._on_done)
        self._worker.failed.connect(self._on_err)
        threading.Thread(target=self._worker.run, daemon=True).start()

    def _install_all_missing(self) -> None:
        missing = list(getattr(self, "_missing_tools", []))
        if not missing:
            return
        self.btn_install_all.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status_lbl.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.status_lbl.setText(f"Installing {len(missing)} missing tool(s)...")
        self._batch_worker = _BatchToolInstallWorker(missing)
        self._batch_worker.progress.connect(self.progress.setValue)
        self._batch_worker.status.connect(self.status_lbl.setText)
        self._batch_worker.finished.connect(self._on_done)
        self._batch_worker.failed.connect(self._on_err)
        threading.Thread(target=self._batch_worker.run, daemon=True).start()

    def _on_done(self, msg: str) -> None:
        self.progress.setVisible(False)
        self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.status_lbl.setText(msg)
        self._rebuild()

    def _on_err(self, msg: str) -> None:
        self.progress.setVisible(False)
        self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
        self.status_lbl.setText(f"Install failed: {msg}")
        self._rebuild()


# ---------------------------------------------------------------------------
# Clean Base ROMs Dialog (Base ROM Vault)
# ---------------------------------------------------------------------------

class BaseRomVaultDialog(QDialog):
    """Manage clean unmodified base ROMs for seed rolling and Archipelago patching."""

    def __init__(self, focus_key: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Clean Base ROMs")
        self.resize(780, 520)
        self.focus_key = focus_key
        self.prefs = load_roller_prefs()
        self.slots: list[VaultSlot] = []

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        info = QLabel(
            "Link your original, unmodified game ROMs here once (.zip files are automatically unzipped). "
            "New Seed and Archipelago will grab the right ROM automatically whenever creating a randomized game."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter games (e.g. Soul Blazer, Link to the Past, Emerald)...")
        self.search_edit.textChanged.connect(self._rebuild_table)
        top.addWidget(self.search_edit, 1)

        btn_scan = QPushButton("Scan My ROMs Folder...")
        btn_scan.setObjectName("Primary")
        btn_scan.setToolTip("Pick a folder of clean ROMs (including .zip files) to auto-match every game at once")
        btn_scan.clicked.connect(self._scan_folder)
        top.addWidget(btn_scan)

        btn_add = QPushButton("+ Add Custom...")
        btn_add.setToolTip("Add a clean base ROM for any other game not listed below")
        btn_add.clicked.connect(self._add_custom)
        top.addWidget(btn_add)
        lay.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Status", "Game / Base ROM", "Linked File", "Action"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(1, 240)
        lay.addWidget(self.table, 1)

        bot = QHBoxLayout()
        self.summary_lbl = QLabel("")
        self.summary_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        bot.addWidget(self.summary_lbl, 1)

        btn_done = QPushButton("Done")
        btn_done.setObjectName("Primary")
        btn_done.clicked.connect(self.accept)
        bot.addWidget(btn_done)
        lay.addLayout(bot)

        self._rebuild_table()

    def _rebuild_table(self) -> None:
        self.prefs = load_roller_prefs()
        base_roms = self.prefs.get("base_roms", {})
        query = self.search_edit.text().strip().lower()
        all_slots = get_all_vault_slots(self.prefs)

        # Put focus_key first if provided, then linked ROMs, then remaining alphabetically
        def _sort_key(s: VaultSlot):
            is_focus = 0 if (self.focus_key and s.key == self.focus_key) else 1
            rp = str(base_roms.get(s.key, "")).strip()
            has_rom = 0 if (rp and os.path.isfile(rp)) else 1
            return (is_focus, has_rom, s.console != "SNES", s.label.lower())

        filtered = [
            s
            for s in sorted(all_slots, key=_sort_key)
            if not query or query in s.label.lower() or query in s.console.lower() or query in s.ap_game.lower()
        ]
        self.slots = filtered
        self.table.setRowCount(len(filtered))

        ready_count = sum(1 for s in all_slots if os.path.isfile(str(base_roms.get(s.key, ""))))
        self.summary_lbl.setText(f"{ready_count} of {len(all_slots)} base ROMs linked  ·  Saved automatically")

        for row, slot in enumerate(filtered):
            rp = str(base_roms.get(slot.key, "")).strip()
            exists = bool(rp and os.path.isfile(rp))
            ver = verify_rom_file(slot.key, rp, slot.console) if rp else RomVerification(status="missing")

            st_item = QTableWidgetItem(ver.badge_text)
            st_item.setForeground(QColor(ver.badge_color))
            if ver.tooltip:
                st_item.setToolTip(ver.tooltip)
            st_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(row, 0, st_item)

            g_item = QTableWidgetItem(f"{slot.label}  [{slot.console}]")
            g_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            if self.focus_key and slot.key == self.focus_key:
                g_item.setForeground(QColor("#C4BBFF"))
            self.table.setItem(row, 1, g_item)

            f_text = Path(rp).name if rp else (slot.hint or "—")
            f_item = QTableWidgetItem(f_text)
            f_item.setToolTip(ver.tooltip or rp or f"Click Set... to link your {slot.label} base ROM")
            f_item.setForeground(QColor("#EAECEF") if exists else QColor("#6E7B96"))
            f_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(row, 2, f_item)

            act_w = QWidget()
            act_l = QHBoxLayout(act_w)
            act_l.setContentsMargins(4, 2, 4, 2)
            act_l.setSpacing(6)
            if ver.has_snes_header and exists:
                btn_strip = QPushButton("Strip 512B")
                btn_strip.setToolTip("Create a clean unheadered .sfc copy and link it in the Vault")
                btn_strip.setStyleSheet("padding: 3px 8px; font-size: 11px; color: #FBBF24;")
                btn_strip.clicked.connect(lambda _=False, s=slot, p=rp: self._strip_header(s, p))
                act_l.addWidget(btn_strip)
            btn_set = QPushButton("Change..." if exists else "Set...")
            btn_set.setStyleSheet("padding: 3px 10px; font-size: 11.5px;")
            btn_set.clicked.connect(lambda _=False, s=slot: self._set_slot(s))
            act_l.addWidget(btn_set)
            if rp:
                btn_clr = QPushButton("Clear")
                btn_clr.setStyleSheet("padding: 3px 8px; font-size: 11.5px; color: #FCA5A5;")
                btn_clr.clicked.connect(lambda _=False, s=slot: self._clear_slot(s))
                act_l.addWidget(btn_clr)
            self.table.setCellWidget(row, 3, act_w)
            self.table.setRowHeight(row, 38)

    def _strip_header(self, slot: VaultSlot, rom_path: str) -> None:
        try:
            clean = strip_snes_header_to_sfc(Path(rom_path))
            save_vault_rom(slot.key, str(clean))
            self._rebuild_table()
            QMessageBox.information(
                self,
                "Header Stripped",
                f"Created clean unheadered SNES ROM:\n{clean.name}\n\nLinked automatically in your Base ROM Vault.",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Strip Header Failed", str(exc))

    def _set_slot(self, slot: VaultSlot) -> None:
        cur = str(self.prefs.get("base_roms", {}).get(slot.key, "")).strip()
        start_dir = str(Path(cur).parent) if cur and Path(cur).parent.is_dir() else str(Path.home())
        if slot.exts:
            ext_globs = " ".join(f"*{e}" for e in slot.exts) + " *.zip"
            qt_flt = f"{slot.console} ROMs ({ext_globs});;All Files (*)"
            kd_flt = f"{slot.console} ROMs ({ext_globs})|All Files (*)"
        else:
            qt_flt = "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.bin *.cue *.chd *.zip);;All Files (*)"
            kd_flt = "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.bin *.cue *.chd *.zip)|All Files (*)"
        path = pick_file_native(self, f"Select Clean Base ROM — {slot.label}", start_dir, qt_flt, kd_flt)
        if path:
            p = Path(path)
            if p.suffix.lower() == ".zip":
                extracted = extract_rom_from_zip_if_needed(p, slot.exts or ALL_ROM_EXTS)
                if extracted is None:
                    QMessageBox.warning(
                        self,
                        "No Matching ROM in ZIP",
                        f"Could not find a matching {slot.console} ROM inside:\n{p.name}",
                    )
                    return
                path = str(extracted)
            save_vault_rom(slot.key, path)
            self._rebuild_table()

    def _clear_slot(self, slot: VaultSlot) -> None:
        save_vault_rom(slot.key, "")
        self._rebuild_table()

    def _add_custom(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "Add Custom Clean ROM",
            "Game name (e.g. Castlevania: Circle of the Moon):",
        )
        if not ok or not name.strip():
            return
        clean = name.strip()
        key = "custom_" + re.sub(r"[^a-z0-9]+", "_", clean.lower()).strip("_")
        path = pick_file_native(
            self,
            f"Select Clean Base ROM — {clean}",
            str(Path.home()),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.bin *.cue *.chd *.iso *.zip);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.bin *.cue *.chd *.iso *.zip)|All Files (*)",
        )
        if path:
            p = Path(path)
            if p.suffix.lower() == ".zip":
                extracted = extract_rom_from_zip_if_needed(p, ALL_ROM_EXTS)
                if extracted is None:
                    QMessageBox.warning(self, "No ROM Found in ZIP", f"Could not find a ROM inside:\n{p.name}")
                    return
                path = str(extracted)
            save_vault_rom(key, path, custom_label=clean)
            self._rebuild_table()

    def _scan_folder(self) -> None:
        folder = pick_dir_native(self, "Choose Folder of Clean Base ROMs to Scan", str(Path.home()))
        if not folder:
            return
        root = Path(folder)
        if not root.is_dir():
            return

        matched = scan_folder_into_vault(root, self.prefs, overwrite=False)

        if matched > 0:
            save_roller_prefs(self.prefs)
            sync_vault_to_ap_host_yaml(self.prefs)
            self._rebuild_table()
            QMessageBox.information(
                self,
                "Scan Complete",
                f"Auto-matched {matched} base ROM(s) from:\n{folder}\n\n"
                "You can review or change any entry in the table.",
            )
        else:
            QMessageBox.information(
                self,
                "Scan Complete",
                "No additional unlinked base ROMs were auto-matched in that folder.\n"
                "You can still link any game manually with Set... or + Add Custom...",
            )
