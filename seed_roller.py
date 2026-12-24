#!/usr/bin/env python3
"""Multi-game SNES Randomizer Seed Roller & ROM Patcher.

Supports:
- A Link to the Past (alttpr.com via pyz3r)
- Super Metroid (VARIA Randomizer via pyz3r + built-in IPS patcher)
- Archipelago solo seed rolling + ROM patching for:
  SMZ3 Combo, Super Mario World, Soul Blazer, Donkey Kong Country 3,
  Final Fantasy Mystic Quest, Kirby's Dream Land 3, Lufia II (Ancient Cave),
  Secret of Evermore, and Yoshi's Island.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import datetime
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import IS_LINUX, IS_MACOS, IS_WINDOWS, resolve_app_dir, safe_game_folder_name

SCRIPT_DIR = Path(__file__).resolve().parent
APP_DIR = resolve_app_dir(SCRIPT_DIR)
ROLLER_PREFS_PATH = APP_DIR / "roller-prefs.json"
PRESETS_TRACKED_PATH = SCRIPT_DIR / "alttpr-presets.json"
PRESETS_DECK_PATH = APP_DIR / "alttpr-presets-deck.json"


def _detect_ap_data_dir() -> Path:
    if IS_WINDOWS:
        return Path(r"C:\ProgramData\Archipelago")
    if IS_MACOS:
        mac_dir = Path.home() / "Library" / "Application Support" / "Archipelago"
        xdg_dir = Path.home() / ".local" / "share" / "Archipelago"
        if mac_dir.is_dir() or not xdg_dir.is_dir():
            return mac_dir
        return xdg_dir
    return Path.home() / ".local" / "share" / "Archipelago"


AP_DATA_DIR = _detect_ap_data_dir()
AP_HOST_YAML = AP_DATA_DIR / "host.yaml"
AP_TEMPLATES_DIR = AP_DATA_DIR / "Players" / "Templates"
AP_WORLDS_DIR = AP_DATA_DIR / "worlds"
AP_CUSTOM_WORLDS_DIR = AP_DATA_DIR / "custom_worlds"
AP_LIB_WORLDS_DIR = AP_DATA_DIR / "lib" / "worlds"

CUSTOM_APWORLD_URLS: dict[str, str] = {
    "soulblazer": "https://github.com/Tranquilite0/Archipelago-SoulBlazer/releases/download/v0.7.0/soulblazer.apworld",
}


@dataclass
class RomRequirement:
    key: str
    label: str
    placeholder: str
    host_yaml_section: str = ""
    default_filename: str = ""
    host_yaml_key: str = "rom_file"


@dataclass
class SettingField:
    key: str
    label: str
    kind: str  # "choice" | "bool" | "int" | "text"
    default: Any
    choices: list[tuple[str, str]] = field(default_factory=list)  # (value, display_label)
    min_val: int = 0
    max_val: int = 100
    tooltip: str = ""
    tier: str = "basic"  # "basic" (Few) | "standard" (A Bit More) | "all" (Everything)
    section: str = "Core"


TIER_ORDER = {"basic": 0, "standard": 1, "all": 2}


def field_visible_in_tier(fld: SettingField, selected_tier: str) -> bool:
    return TIER_ORDER.get(fld.tier, 0) <= TIER_ORDER.get(selected_tier, 0)


@dataclass
class GameRollerSpec:
    game_id: str
    title: str
    backend: str  # "alttpr" | "varia" | "archipelago"
    subtitle: str
    rom_requirements: list[RomRequirement]
    fields: list[SettingField]
    ap_game_name: str = ""
    ap_requires_world: str = ""  # Optional custom .apworld filename prefix
    ap_client: str = "sni"  # "sni" | "bizhawk" | "zelda1" | "launcher"
    console: str = "SNES"


def find_archipelago_appimage() -> Path | None:
    if IS_WINDOWS:
        candidates = [
            Path(r"C:\ProgramData\Archipelago\ArchipelagoLauncher.exe"),
            Path(r"C:\ProgramData\Archipelago\ArchipelagoSNIClient.exe"),
            Path(r"C:\ProgramData\Archipelago\ArchipelagoGenerate.exe"),
            Path(r"C:\Program Files\Archipelago\ArchipelagoLauncher.exe"),
            APP_DIR / "tools" / "Archipelago" / "ArchipelagoLauncher.exe",
        ]
        for c in candidates:
            if c.is_file():
                return c
        return None
    if IS_MACOS:
        candidates = [
            Path("/Applications/Archipelago.app/Contents/MacOS/ArchipelagoLauncher"),
            Path.home() / "Applications" / "Archipelago.app" / "Contents" / "MacOS" / "ArchipelagoLauncher",
            Path("/Applications/Archipelago.app/Contents/MacOS/Archipelago"),
            Path.home() / "Applications" / "Archipelago.app" / "Contents" / "MacOS" / "Archipelago",
        ]
        for c in candidates:
            if c.is_file():
                return c
        return None
    candidates = [
        Path.home() / "Applications" / "Archipelago.AppImage",
        Path.home() / "Games" / "Archipelago.AppImage",
        *sorted((Path.home() / "Applications").glob("Archipelago*.AppImage"), reverse=True),
        *sorted((Path.home() / "Games").glob("Archipelago*.AppImage"), reverse=True),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _ap_world_available(spec: GameRollerSpec) -> bool:
    if find_archipelago_appimage() is None:
        return False
    if not spec.ap_requires_world:
        return True
    # Check custom_worlds, worlds, lib/worlds, or generated template
    if (AP_TEMPLATES_DIR / f"{spec.ap_game_name}.yaml").is_file():
        return True
    for wdir in (AP_CUSTOM_WORLDS_DIR, AP_WORLDS_DIR, AP_LIB_WORLDS_DIR):
        if wdir.is_dir():
            for f in wdir.iterdir():
                if f.name.lower().startswith(spec.ap_requires_world.lower()):
                    return True
    # Also allow rolling if we know how to auto-download the custom .apworld on demand
    if spec.ap_requires_world.lower() in CUSTOM_APWORLD_URLS:
        return True
    return False


def _ensure_custom_apworld(world_prefix: str) -> None:
    """Download a required custom .apworld into Archipelago's custom_worlds/ if missing."""
    if not world_prefix:
        return
    for wdir in (AP_CUSTOM_WORLDS_DIR, AP_WORLDS_DIR, AP_LIB_WORLDS_DIR):
        if wdir.is_dir():
            for f in wdir.iterdir():
                if f.name.lower().startswith(world_prefix.lower()):
                    return
    url = CUSTOM_APWORLD_URLS.get(world_prefix.lower())
    if not url:
        return
    import urllib.request
    AP_CUSTOM_WORLDS_DIR.mkdir(parents=True, exist_ok=True)
    dst = AP_CUSTOM_WORLDS_DIR / f"{world_prefix.lower()}.apworld"
    req = urllib.request.Request(url, headers={"User-Agent": "RandoLauncher"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        dst.write_bytes(resp.read())


def _load_alttpr_sprite_choices() -> list[tuple[str, str]]:
    """Load all official ALTTPR custom sprites from alttpr_sprites.json."""
    sp_path = SCRIPT_DIR / "alttpr_sprites.json"
    names: list[str] = []
    if sp_path.is_file():
        try:
            loaded = json.loads(sp_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, list):
                names = [str(x).strip() for x in loaded if str(x).strip()]
        except Exception:
            names = []
    if not names:
        names = ["Celes", "Link", "Samus", "Zelda", "Mario", "Chrono", "Kirby", "Terra"]
    pinned = [n for n in ("Celes", "Link") if n in names]
    rest = [n for n in names if n not in pinned]
    return [(n, n) for n in (pinned + rest)]


ALTTPR_SPRITE_CHOICES = _load_alttpr_sprite_choices()


# ---------------------------------------------------------------------------
# Declarative per-game roller specifications
# ---------------------------------------------------------------------------

ROLLER_SPECS: dict[str, GameRollerSpec] = {
    "alttp": GameRollerSpec(
        game_id="alttp",
        title="A Link to the Past",
        backend="alttpr",
        subtitle="Rolls on alttpr.com and patches your JP v1.0 ROM locally.",
        rom_requirements=[
            RomRequirement(
                key="alttp_jp",
                label="Base JP v1.0 ROM:",
                placeholder="Zelda no Densetsu - Kamigami no Triforce (Japan).sfc",
                host_yaml_section="lttp_options",
                default_filename="Zelda no Densetsu - Kamigami no Triforce (Japan).sfc",
            )
        ],
        fields=[
            # --- Core (Few Options) ---
            SettingField(
                key="mode",
                label="World State:",
                kind="choice",
                default="open",
                choices=[("open", "Open"), ("standard", "Standard"), ("inverted", "Inverted"), ("retro", "Retro")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="ganon",
                choices=[
                    ("ganon", "Defeat Ganon"),
                    ("fast_ganon", "Fast Ganon"),
                    ("dungeons", "All Dungeons"),
                    ("pedestal", "Master Sword Pedestal"),
                    ("triforce-hunt", "Triforce Pieces"),
                    ("ganonhunt", "Ganon Triforce Hunt"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="dungeon_items",
                label="Dungeon Items:",
                kind="choice",
                default="full",
                choices=[
                    ("standard", "Standard"),
                    ("mc", "Maps / Compasses"),
                    ("mcs", "Maps / Compasses / Small Keys"),
                    ("full", "Keysanity (Full)"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="tower_open",
                label="Ganon's Tower Crystals:",
                kind="int",
                default=3,
                min_val=0,
                max_val=7,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="ganon_open",
                label="Ganon Vulnerable Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="weapons",
                label="Swords:",
                kind="choice",
                default="randomized",
                choices=[
                    ("randomized", "Randomized"),
                    ("assured", "Assured"),
                    ("vanilla", "Vanilla"),
                    ("swordless", "Swordless"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="starting_boots",
                label="Start with Pegasus Boots",
                kind="bool",
                default=True,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="sprite",
                label="Sprite:",
                kind="choice",
                default="Celes",
                choices=ALTTPR_SPRITE_CHOICES,
                tooltip="Pick any official ALTTPR custom sprite (scroll or type to filter all 513 sprites).",
                tier="basic",
                section="Cosmetics & QoL",
            ),
            # --- Logic & Shuffles (A Bit More) ---
            SettingField(
                key="entrances",
                label="Entrance Shuffle:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "None"),
                    ("simple", "Simple"),
                    ("restricted", "Restricted"),
                    ("full", "Full"),
                    ("crossed", "Crossed"),
                    ("insanity", "Insanity"),
                ],
                tooltip="Note: Entrance Shuffle uses /api/randomizer (starting equipment overrides are skipped when active).",
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="item_placement",
                label="Item Placement:",
                kind="choice",
                default="advanced",
                choices=[("basic", "Basic"), ("advanced", "Advanced")],
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="accessibility",
                label="Accessibility:",
                kind="choice",
                default="items",
                choices=[("items", "100% Inventory"), ("locations", "100% Locations"), ("none", "Beatable Only")],
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="glitches",
                label="Glitches Required:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "No Glitches"),
                    ("overworld_glitches", "Overworld Glitches"),
                    ("hybrid_major_glitches", "Hybrid Major Glitches"),
                    ("major_glitches", "Major Glitches"),
                    ("no_logic", "No Logic"),
                ],
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="item_pool",
                label="Item Pool:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("hard", "Hard"), ("expert", "Expert"), ("crowd_control", "Crowd Control")],
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="item_functionality",
                label="Item Functionality:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("hard", "Hard"), ("expert", "Expert")],
                tier="standard",
                section="Logic & Shuffles",
            ),
            SettingField(
                key="hints",
                label="Hints (Telepathic Tiles):",
                kind="choice",
                default="on",
                choices=[("on", "On"), ("off", "Off")],
                tier="standard",
                section="Logic & Shuffles",
            ),
            # --- Enemizer (A Bit More / Everything) ---
            SettingField(
                key="boss_shuffle",
                label="Boss Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("simple", "Simple"), ("full", "Full"), ("random", "Random")],
                tier="standard",
                section="Enemizer",
            ),
            SettingField(
                key="enemy_shuffle",
                label="Enemy Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("shuffled", "Shuffled"), ("random", "Random")],
                tier="standard",
                section="Enemizer",
            ),
            SettingField(
                key="enemy_damage",
                label="Enemy Damage:",
                kind="choice",
                default="default",
                choices=[("default", "Default"), ("shuffled", "Shuffled"), ("random", "Random")],
                tier="all",
                section="Enemizer",
            ),
            SettingField(
                key="enemy_health",
                label="Enemy Health:",
                kind="choice",
                default="default",
                choices=[("default", "Default"), ("easy", "Easy"), ("hard", "Hard"), ("expert", "Expert")],
                tier="all",
                section="Enemizer",
            ),
            SettingField(
                key="pot_shuffle",
                label="Pot Shuffle:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on", "On")],
                tier="all",
                section="Enemizer",
            ),
            # --- Cosmetics & QoL (A Bit More / Everything) ---
            SettingField(
                key="quickswap",
                label="Quickswap (L/R item cycling)",
                kind="bool",
                default=True,
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="msu1_resume",
                label="MSU-1 Track Resume",
                kind="bool",
                default=True,
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="menu_speed",
                label="Menu Speed:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("instant", "Instant"), ("fast", "Fast"), ("half", "Half"), ("quarter", "Quarter")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="heart_speed",
                label="Low-Health Beep:",
                kind="choice",
                default="half",
                choices=[("off", "Off"), ("quarter", "Quarter"), ("half", "Half"), ("normal", "Normal"), ("double", "Double")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="heart_color",
                label="Heart Color:",
                kind="choice",
                default="red",
                choices=[("red", "Red"), ("blue", "Blue"), ("green", "Green"), ("yellow", "Yellow")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="music",
                label="Enable In-Game Music",
                kind="bool",
                default=True,
                tier="all",
                section="Cosmetics & QoL",
            ),
            # --- Advanced / Customizer (Everything) ---
            SettingField(
                key="spoilers",
                label="Spoilers:",
                kind="choice",
                default="on",
                choices=[("on", "On"), ("off", "Off"), ("generate", "On Generate"), ("mystery", "Mystery")],
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="tournament",
                label="Race ROM (disable spoilers & cheats)",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="allow_quickswap",
                label="Allow Quickswap in Race ROM",
                kind="bool",
                default=True,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="starting_flute",
                label="Start with Ocarina / Flute",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="starting_moon_pearl",
                label="Start with Moon Pearl",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="starting_flippers",
                label="Start with Zora's Flippers",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="rupee_bow",
                label="Rupee Bow (Retro Arrows)",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="generic_keys",
                label="Generic Small Keys (Universal)",
                kind="bool",
                default=False,
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="timer_mode",
                label="In-Game Timer Mode:",
                kind="choice",
                default="off",
                choices=[
                    ("off", "Off"),
                    ("stopwatch", "Stopwatch"),
                    ("countdown-ohko", "Countdown OHKO"),
                    ("timed-ohko", "Timed OHKO"),
                    ("timed-countdown", "Timed Countdown"),
                ],
                tier="all",
                section="Advanced & Customizer",
            ),
            SettingField(
                key="triforce_goal",
                label="Triforce Pieces Required:",
                kind="int",
                default=20,
                min_val=1,
                max_val=50,
                tooltip="Only applies when Goal is Triforce Pieces or Ganon Triforce Hunt.",
                tier="all",
                section="Advanced & Customizer",
            ),
        ],
    ),
    "super_metroid": GameRollerSpec(
        game_id="super_metroid",
        title="Super Metroid",
        backend="varia",
        subtitle="Rolls via VARIA Randomizer and applies the IPS patch locally.",
        rom_requirements=[
            RomRequirement(
                key="sm_ju",
                label="Base Super Metroid ROM:",
                placeholder="Super Metroid (Japan, USA) (En,Ja).sfc",
                host_yaml_section="sm_options",
                default_filename="Super Metroid (JU).sfc",
            )
        ],
        fields=[
            SettingField(
                key="skills_preset",
                label="Skills Preset:",
                kind="choice",
                default="regular",
                choices=[
                    ("newbie", "Newbie"),
                    ("casual", "Casual"),
                    ("regular", "Regular"),
                    ("veteran", "Veteran"),
                    ("expert", "Expert"),
                    ("master", "Master"),
                    ("samus", "Samus (Insane)"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="settings_preset",
                label="Settings Preset:",
                kind="choice",
                default="default",
                choices=[
                    ("default", "Default (Standard)"),
                    ("standard", "Standard"),
                    ("full_randomization", "Full Randomization"),
                    ("area_randomization", "Area Randomization"),
                    ("minimizer", "Minimizer"),
                    ("Chozo", "Chozo"),
                    ("Season_Races", "Season Races"),
                    ("casual", "Casual"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="race",
                label="Race Mode (hide spoilers)",
                kind="bool",
                default=False,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="progressionSpeed",
                label="Progression Speed:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("slowest", "Slowest"),
                    ("slow", "Slow"),
                    ("medium", "Medium"),
                    ("fast", "Fast"),
                    ("fastest", "Fastest"),
                    ("basic", "Basic"),
                    ("VARIAble", "VARIAble"),
                    ("speedrun", "Speedrun"),
                ],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="progressionDifficulty",
                label="Progression Difficulty:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("easier", "Easier"), ("normal", "Normal"), ("harder", "Harder")],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="morphPlacement",
                label="Morph Ball Placement:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("early", "Early"), ("normal", "Normal"), ("late", "Late")],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="majorsSplit",
                label="Item Split:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("Full", "Full"),
                    ("FullWithHUD", "Full With HUD"),
                    ("Major", "Major / Minor"),
                    ("Chozo", "Chozo"),
                    ("Scavenger", "Scavenger"),
                ],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="areaRandomization",
                label="Area Randomization:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("light", "Light"), ("full", "Full")],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="bossRandomization",
                label="Boss Randomization:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="startLocation",
                label="Start Location:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("Landing Site", "Landing Site"),
                    ("Ceres", "Ceres"),
                    ("Gauntlet Top", "Gauntlet Top"),
                    ("Green Brinstar Elevator", "Green Brinstar Elevator"),
                    ("Big Pink", "Big Pink"),
                    ("Etecoons Supers", "Etecoons Supers"),
                    ("Wrecked Ship Main", "Wrecked Ship Main"),
                    ("Business Center", "Business Center"),
                    ("Bubble Mountain", "Bubble Mountain"),
                    ("Firefleas Top", "Firefleas Top"),
                    ("Red Brinstar Elevator", "Red Brinstar Elevator"),
                    ("random", "Random"),
                ],
                tier="standard",
                section="Progression & Randomization",
            ),
            SettingField(
                key="energyQty",
                label="Energy Quantity:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("ultra sparse", "Ultra Sparse"),
                    ("sparse", "Sparse"),
                    ("medium", "Medium"),
                    ("vanilla", "Vanilla"),
                ],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="minorQty",
                label="Minor Ammo Quantity:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("100", "100%"),
                    ("75", "75%"),
                    ("50", "50%"),
                    ("25", "25%"),
                    ("7", "7%"),
                ],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="maxDifficulty",
                label="Max Difficulty:",
                kind="choice",
                default="preset",
                choices=[
                    ("preset", "(Use Preset Default)"),
                    ("easy", "Easy"),
                    ("medium", "Medium"),
                    ("hard", "Hard"),
                    ("harder", "Harder"),
                    ("hardcore", "Hardcore"),
                    ("mania", "Mania"),
                ],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="doorsColorsRando",
                label="Door Color Randomization:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="escapeRando",
                label="Escape Randomization:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="funCombat",
                label="Super Fun Combat:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="funMovement",
                label="Super Fun Movement:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="all",
                section="Items, Doors & Fun",
            ),
            SettingField(
                key="funSuits",
                label="Super Fun Suits:",
                kind="choice",
                default="preset",
                choices=[("preset", "(Use Preset Default)"), ("off", "Off"), ("on", "On")],
                tier="all",
                section="Items, Doors & Fun",
            ),
        ],
    ),
    "smz3": GameRollerSpec(
        game_id="smz3",
        title="SMZ3 Combo",
        backend="archipelago",
        ap_game_name="SMZ3",
        subtitle="Rolls a solo SMZ3 Combo seed via Archipelago and patches the combined ROM.",
        rom_requirements=[
            RomRequirement(
                key="alttp_jp",
                label="Base ALttP JP v1.0 ROM:",
                placeholder="Zelda no Densetsu - Kamigami no Triforce (Japan).sfc",
                host_yaml_section="lttp_options",
                default_filename="Zelda no Densetsu - Kamigami no Triforce (Japan).sfc",
            ),
            RomRequirement(
                key="sm_ju",
                label="Base Super Metroid ROM:",
                placeholder="Super Metroid (JU).sfc",
                host_yaml_section="sm_options",
                default_filename="Super Metroid (JU).sfc",
            ),
        ],
        fields=[
            SettingField(
                key="sm_logic",
                label="Super Metroid Logic:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("hard", "Hard")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="defeatboth",
                choices=[
                    ("defeatboth", "Defeat Ganon & Mother Brain"),
                    ("fastganondefeatmotherbrain", "Fast Ganon & Mother Brain"),
                    ("alldungeonsdefeatmotherbrain", "All Dungeons & Mother Brain"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="key_shuffle",
                label="Key Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "Standard"), ("keysanity", "Keysanity")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="open_tower",
                label="Open Ganon's Tower Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="ganon_vulnerable",
                label="Ganon Vulnerable Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="open_tourian",
                label="Open Tourian Bosses:",
                kind="int",
                default=4,
                min_val=0,
                max_val=4,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="sword_location",
                label="First Sword:",
                kind="choice",
                default="randomized",
                choices=[("randomized", "Randomized"), ("early", "Early"), ("uncle", "Uncle")],
                tier="standard",
                section="Item Placement",
            ),
            SettingField(
                key="morph_location",
                label="Morph Ball:",
                kind="choice",
                default="randomized",
                choices=[("randomized", "Randomized"), ("early", "Early"), ("original", "Original")],
                tier="standard",
                section="Item Placement",
            ),
            SettingField(
                key="quick_swap",
                label="Quickswap (L/R item cycling)",
                kind="bool",
                default=True,
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="heart_beep_speed",
                label="Low-Health Beep:",
                kind="choice",
                default="half",
                choices=[("off", "Off"), ("quarter", "Quarter"), ("half", "Half"), ("normal", "Normal"), ("double", "Double")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="heart_color",
                label="Heart Color:",
                kind="choice",
                default="red",
                choices=[("red", "Red"), ("green", "Green"), ("blue", "Blue"), ("yellow", "Yellow")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="spin_jumps_animation",
                label="Separate Space/Screw Attack Animation",
                kind="bool",
                default=False,
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="energy_beep",
                label="Super Metroid Low Energy Beep",
                kind="bool",
                default=True,
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="accessibility",
                label="Accessibility:",
                kind="choice",
                default="full",
                choices=[("full", "Full"), ("minimal", "Minimal")],
                tier="all",
                section="Advanced",
            ),
        ],
    ),
    "smw": GameRollerSpec(
        game_id="smw",
        title="Super Mario World",
        backend="archipelago",
        ap_game_name="Super Mario World",
        subtitle="Rolls a solo Super Mario World seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="smw_us",
                label="Base SMW (USA) ROM:",
                placeholder="Super Mario World (USA).sfc",
                host_yaml_section="smw_options",
                default_filename="Super Mario World (USA).sfc",
            )
        ],
        fields=[
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="bowser",
                choices=[("bowser", "Defeat Bowser"), ("yoshi_egg_hunt", "Yoshi Egg Hunt")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="bosses_required",
                label="Bosses Required:",
                kind="int",
                default=7,
                min_val=0,
                max_val=11,
                tier="basic",
                section="Core",
            ),
            SettingField(key="level_shuffle", label="Shuffle Levels", kind="bool", default=False, tier="basic", section="Core"),
            SettingField(key="dragon_coin_checks", label="Dragon Coin Checks", kind="bool", default=False, tier="basic", section="Core"),
            SettingField(key="moon_checks", label="3-Up Moon Checks", kind="bool", default=False, tier="basic", section="Core"),
            # --- A Bit More ---
            SettingField(key="blocksanity", label="Blocksanity", kind="bool", default=False, tier="standard", section="Checks & Progression"),
            SettingField(key="hidden_1up_checks", label="Hidden 1-Up Checks", kind="bool", default=False, tier="standard", section="Checks & Progression"),
            SettingField(key="bonus_block_checks", label="Bonus Block Checks", kind="bool", default=False, tier="standard", section="Checks & Progression"),
            SettingField(key="early_climb", label="Early Climb", kind="bool", default=False, tier="standard", section="Checks & Progression"),
            SettingField(key="exclude_special_zone", label="Exclude Special Zone", kind="bool", default=False, tier="standard", section="Checks & Progression"),
            SettingField(
                key="boss_shuffle",
                label="Boss Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("simple", "Simple"), ("full", "Full"), ("singularity", "Singularity")],
                tier="standard",
                section="World & Bowser's Castle",
            ),
            SettingField(
                key="bowser_castle_doors",
                label="Bowser's Castle Doors:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("fast", "Fast"), ("slow", "Slow")],
                tier="standard",
                section="World & Bowser's Castle",
            ),
            SettingField(
                key="bowser_castle_rooms",
                label="Bowser's Castle Rooms:",
                kind="choice",
                default="random_two_room",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("random_two_room", "Random 2 Rooms"),
                    ("random_five_room", "Random 5 Rooms"),
                    ("gauntlet", "Gauntlet"),
                    ("labyrinth", "Labyrinth"),
                ],
                tier="standard",
                section="World & Bowser's Castle",
            ),
            SettingField(key="autosave", label="Autosave After Levels", kind="bool", default=True, tier="standard", section="Cosmetics & QoL"),
            SettingField(
                key="overworld_speed",
                label="Overworld Speed:",
                kind="choice",
                default="vanilla",
                choices=[("slow", "Slow"), ("vanilla", "Vanilla"), ("fast", "Fast")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="mario_palette",
                label="Mario Palette:",
                kind="choice",
                default="mario",
                choices=[
                    ("mario", "Mario"),
                    ("luigi", "Luigi"),
                    ("wario", "Wario"),
                    ("waluigi", "Waluigi"),
                    ("geno", "Geno"),
                    ("princess", "Princess"),
                    ("dark", "Dark"),
                    ("sponge", "Sponge"),
                ],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            # --- Everything ---
            SettingField(key="max_yoshi_egg_cap", label="Max Yoshi Egg Cap:", kind="int", default=50, min_val=1, max_val=255, tier="all", section="Checks & Progression"),
            SettingField(key="percentage_of_yoshi_eggs", label="Yoshi Eggs Required (%):", kind="int", default=100, min_val=1, max_val=100, tier="all", section="Checks & Progression"),
            SettingField(key="swap_donut_gh_exits", label="Swap Donut Ghost House Exits", kind="bool", default=False, tier="all", section="World & Bowser's Castle"),
            SettingField(key="starting_life_count", label="Starting Lives:", kind="int", default=5, min_val=1, max_val=99, tier="all", section="Cosmetics & QoL"),
            SettingField(key="junk_fill_percentage", label="Junk Fill (%):", kind="int", default=0, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(key="trap_fill_percentage", label="Trap Fill (%):", kind="int", default=0, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(
                key="ice_trap_weight",
                label="Ice Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="stun_trap_weight",
                label="Stun Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="literature_trap_weight",
                label="Literature Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="timer_trap_weight",
                label="Timer Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="reverse_trap_weight",
                label="Reverse Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="thwimp_trap_weight",
                label="Thwimp Trap Weight:",
                kind="choice",
                default="medium",
                choices=[("none", "None"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
                tier="all",
                section="Traps & Filler",
            ),
            SettingField(
                key="display_received_item_popups",
                label="Item Popups:",
                kind="choice",
                default="progression_minus_yoshi_eggs",
                choices=[
                    ("none", "None"),
                    ("all", "All"),
                    ("progression", "Progression"),
                    ("progression_minus_yoshi_eggs", "Progression (No Eggs)"),
                ],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="music_shuffle",
                label="Music Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("consistent", "Consistent"), ("full", "Full"), ("singularity", "Singularity")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="sfx_shuffle",
                label="SFX Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("full", "Full"), ("singularity", "Singularity")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="level_palette_shuffle",
                label="Level Palette Shuffle:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on_legacy", "On (Legacy)"), ("on_curated", "On (Curated)")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="overworld_palette_shuffle",
                label="Overworld Palette Shuffle:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on_legacy", "On (Legacy)"), ("on_curated", "On (Curated)")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Multiplayer & Links"),
            SettingField(key="ring_link", label="Ring Link", kind="bool", default=False, tier="all", section="Multiplayer & Links"),
            SettingField(key="trap_link", label="Trap Link", kind="bool", default=False, tier="all", section="Multiplayer & Links"),
        ],
    ),
    "soul_blazer": GameRollerSpec(
        game_id="soul_blazer",
        title="Soul Blazer",
        backend="archipelago",
        ap_game_name="Soul Blazer",
        ap_requires_world="soulblazer",
        subtitle="Rolls a solo Soul Blazer seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="soul_blazer_us",
                label="Base Soul Blazer (USA) ROM:",
                placeholder="Soul Blazer (USA).sfc",
                host_yaml_section="soulblazer_options",
                default_filename="Soul Blazer (USA).sfc",
            )
        ],
        fields=[
            # --- Simple ---
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="deathtoll",
                choices=[("deathtoll", "Defeat Deathtoll"), ("emblem_hunt", "Emblem Hunt")],
                tier="basic",
                section="World Options",
            ),
            SettingField(
                key="act_progression",
                label="Act Progression:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("open", "Open")],
                tier="basic",
                section="World Options",
            ),
            SettingField(
                key="stones_placement",
                label="Stones Placement:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("bosses", "Bosses"),
                    ("totally_random", "Totally Random"),
                ],
                tier="basic",
                section="World Options",
            ),
            SettingField(
                key="stones_count",
                label="Stones Required:",
                kind="int",
                default=6,
                min_val=0,
                max_val=6,
                tier="basic",
                section="World Options",
            ),
            SettingField(key="open_deathtoll", label="Open Deathtoll", kind="bool", default=False, tier="basic", section="World Options"),
            # --- More Options ---
            SettingField(
                key="starting_sword",
                label="Starting Sword:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla (Sword of Life)"),
                    ("randomized", "Randomized"),
                    ("psycho_sword", "Psycho Sword"),
                    ("critical_sword", "Critical Sword"),
                    ("lucky_blade", "Lucky Blade"),
                    ("zantetsu_sword", "Zantetsu Sword"),
                    ("spirit_sword", "Spirit Sword"),
                    ("recovery_sword", "Recovery Sword"),
                    ("soul_blade", "Soul Blade"),
                ],
                tier="standard",
                section="World Options",
            ),
            SettingField(
                key="magician_item",
                label="Magician's Item:",
                kind="choice",
                default="random_spell",
                choices=[
                    ("random_spell", "Random Spell"),
                    ("vanilla", "Vanilla (Flame Ball)"),
                    ("totally_random", "Totally Random"),
                ],
                tier="standard",
                section="World Options",
            ),
            SettingField(
                key="magician_soul",
                label="Magician's Soul:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla (Soul of Magician)"),
                    ("random_soul", "Random Progression Soul"),
                    ("totally_random", "Totally Random"),
                ],
                tier="standard",
                section="World Options",
            ),
            SettingField(
                key="text_speed",
                label="Text Speed:",
                kind="choice",
                default="instant",
                choices=[("instant", "Instant"), ("fast", "Fast (JP Speed)")],
                tier="standard",
                section="QoL Options",
            ),
            SettingField(
                key="release_cutscenes",
                label="Release Cutscenes:",
                kind="choice",
                default="show",
                choices=[("show", "Show"), ("skip", "Skip")],
                tier="standard",
                section="QoL Options",
            ),
            SettingField(
                key="equipment_stats",
                label="Equipment Stats:",
                kind="choice",
                default="semi_progressive",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("semi_progressive", "Semi-Progressive"),
                    ("shuffle", "Shuffle"),
                ],
                tier="standard",
                section="QoL Options",
            ),
            SettingField(
                key="equipment_scaling",
                label="Equipment Scaling:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("improved", "Improved"),
                    ("strong", "Strong"),
                    ("weak", "Weak"),
                    ("broken", "Broken (All 1s)"),
                ],
                tier="standard",
                section="QoL Options",
            ),
            SettingField(
                key="gem_exp_pool",
                label="Gem / EXP Pool:",
                kind="choice",
                default="random_range",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("improved", "Improved (2x Gems / 10x EXP)"),
                    ("random_range", "Random Range"),
                ],
                tier="standard",
                section="QoL Options",
            ),
            # --- All Options (Enemizer & Advanced) ---
            SettingField(key="randomize_lair_enemies", label="Randomize Lair Enemies", kind="bool", default=False, tier="all", section="Enemizer"),
            SettingField(key="randomize_lair_type", label="Randomize Lair Type", kind="bool", default=False, tier="all", section="Enemizer"),
            SettingField(key="randomize_lair_number_of_enemies", label="Randomize Lair Enemy Count", kind="bool", default=False, tier="all", section="Enemizer"),
            SettingField(key="randomize_lair_spawn_rate", label="Randomize Lair Spawn Rate", kind="bool", default=False, tier="all", section="Enemizer"),
            SettingField(key="randomize_pre_spawned_enemies", label="Randomize Pre-Spawned Enemies", kind="bool", default=False, tier="all", section="Enemizer"),
            SettingField(
                key="accessibility",
                label="Accessibility:",
                kind="choice",
                default="full",
                choices=[("full", "Full"), ("minimal", "Minimal")],
                tier="all",
                section="Advanced",
            ),
            SettingField(
                key="progression_balancing",
                label="Progression Balancing:",
                kind="int",
                default=50,
                min_val=0,
                max_val=99,
                tier="all",
                section="Advanced",
            ),
        ],
    ),
    "dkc3": GameRollerSpec(
        game_id="dkc3",
        title="Donkey Kong Country 3",
        backend="archipelago",
        ap_game_name="Donkey Kong Country 3",
        subtitle="Rolls a solo DKC3 seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="dkc3_us",
                label="Base DKC3 (USA) ROM:",
                placeholder="Donkey Kong Country 3 - Dixie Kong's Double Trouble! (USA) (En,Fr).sfc",
                host_yaml_section="dkc3_options",
                default_filename="Donkey Kong Country 3 - Dixie Kong's Double Trouble! (USA) (En,Fr).sfc",
            )
        ],
        fields=[
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="knautilus",
                choices=[("knautilus", "Knautilus"), ("banana_bird_hunt", "Banana Bird Hunt")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="difficulty",
                label="Difficulty:",
                kind="choice",
                default="norml",
                choices=[("norml", "Normal"), ("hardr", "Hard (HARDR)"), ("tufst", "Toughest (TUFST)")],
                tier="basic",
                section="Core",
            ),
            SettingField(key="level_shuffle", label="Shuffle Levels", kind="bool", default=False, tier="basic", section="Core"),
            SettingField(key="kongsanity", label="Kongsanity (K-O-N-G Letters)", kind="bool", default=False, tier="basic", section="Core"),
            SettingField(
                key="krematoa_bonus_coin_cost",
                label="Krematoa Bonus Coin Cost:",
                kind="int",
                default=15,
                min_val=1,
                max_val=17,
                tier="standard",
                section="Progression",
            ),
            SettingField(
                key="number_of_banana_birds",
                label="Banana Birds:",
                kind="int",
                default=15,
                min_val=5,
                max_val=15,
                tier="standard",
                section="Progression",
            ),
            SettingField(
                key="percentage_of_banana_birds",
                label="Banana Birds Required (%):",
                kind="int",
                default=100,
                min_val=20,
                max_val=100,
                tier="standard",
                section="Progression",
            ),
            SettingField(
                key="music_shuffle",
                label="Music Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("levels", "Levels"), ("full", "Full")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(key="autosave", label="Autosave", kind="bool", default=True, tier="all", section="Cosmetics & QoL"),
            SettingField(key="starting_life_count", label="Starting Lives:", kind="int", default=5, min_val=1, max_val=99, tier="all", section="Cosmetics & QoL"),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Advanced"),
            SettingField(
                key="accessibility",
                label="Accessibility:",
                kind="choice",
                default="full",
                choices=[("full", "Full"), ("minimal", "Minimal")],
                tier="all",
                section="Advanced",
            ),
        ],
    ),
    "ffmq": GameRollerSpec(
        game_id="ffmq",
        title="Final Fantasy Mystic Quest",
        backend="archipelago",
        ap_game_name="Final Fantasy Mystic Quest",
        subtitle="Rolls a solo FFMQ seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="ffmq_us",
                label="Base FFMQ (USA v1.1) ROM:",
                placeholder="Final Fantasy - Mystic Quest (USA) (Rev 1).sfc",
                host_yaml_section="ffmq_options",
                default_filename="Final Fantasy - Mystic Quest (USA) (Rev 1).sfc",
            )
        ],
        fields=[
            SettingField(
                key="logic",
                label="Logic:",
                kind="choice",
                default="standard",
                choices=[("friendly", "Friendly"), ("standard", "Standard"), ("expert", "Expert")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="sky_coin_mode",
                label="Sky Coin Mode:",
                kind="choice",
                default="standard",
                choices=[
                    ("standard", "Standard"),
                    ("start_with", "Start With Sky Coin"),
                    ("save_the_crystals", "Save the Crystals"),
                    ("shattered_sky_coin", "Shattered Sky Coin"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="brown_boxes",
                label="Brown Boxes:",
                kind="choice",
                default="include",
                choices=[("include", "Include"), ("shuffle", "Shuffle"), ("exclude", "Exclude")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="starting_weapon",
                label="Starting Weapon:",
                kind="choice",
                default="random",
                choices=[
                    ("random", "Random"),
                    ("steel_sword", "Steel Sword"),
                    ("axe", "Axe"),
                    ("cat_claw", "Cat Claw"),
                    ("bomb", "Bomb"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="leveling_curve",
                label="Leveling Curve:",
                kind="choice",
                default="double_and_half",
                choices=[
                    ("half", "0.5x"),
                    ("normal", "1x (Normal)"),
                    ("one_and_half", "1.5x"),
                    ("double", "2x"),
                    ("double_and_half", "2.5x"),
                    ("triple", "3x"),
                    ("quadruple", "4x"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="enemies_density",
                label="Enemy Density:",
                kind="choice",
                default="all",
                choices=[
                    ("all", "100% (All)"),
                    ("three_quarter", "75%"),
                    ("half", "50%"),
                    ("quarter", "25%"),
                    ("none", "0% (None)"),
                ],
                tier="basic",
                section="Core",
            ),
            # --- A Bit More ---
            SettingField(key="progressive_gear", label="Progressive Gear", kind="bool", default=False, tier="standard", section="Progression & Dungeons"),
            SettingField(
                key="shattered_sky_coin_quantity",
                label="Shattered Sky Coin Qty:",
                kind="choice",
                default="mid_24",
                choices=[
                    ("low_16", "Low (16)"),
                    ("mid_24", "Mid (24)"),
                    ("high_32", "High (32)"),
                    ("random_narrow", "Random Narrow"),
                    ("random_wide", "Random Wide"),
                ],
                tier="standard",
                section="Progression & Dungeons",
            ),
            SettingField(
                key="doom_castle_mode",
                label="Doom Castle Mode:",
                kind="choice",
                default="standard",
                choices=[("standard", "Standard"), ("boss_rush", "Boss Rush"), ("dark_king_only", "Dark King Only")],
                tier="standard",
                section="Progression & Dungeons",
            ),
            SettingField(key="doom_castle_shortcut", label="Doom Castle Shortcut", kind="bool", default=False, tier="standard", section="Progression & Dungeons"),
            SettingField(key="tweak_frustrating_dungeons", label="Tweak Frustrating Dungeons", kind="bool", default=False, tier="standard", section="Progression & Dungeons"),
            SettingField(
                key="map_shuffle",
                label="Map Shuffle:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "None"),
                    ("overworld", "Overworld"),
                    ("dungeons", "Dungeons"),
                    ("overworld_and_dungeons", "Overworld & Dungeons"),
                    ("everything", "Everything"),
                ],
                tier="standard",
                section="Progression & Dungeons",
            ),
            SettingField(key="crest_shuffle", label="Crest Shuffle", kind="bool", default=False, tier="standard", section="Progression & Dungeons"),
            SettingField(
                key="starting_companion",
                label="Starting Companion:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "None"),
                    ("kaeli", "Kaeli"),
                    ("tristam", "Tristam"),
                    ("phoebe", "Phoebe"),
                    ("reuben", "Reuben"),
                    ("random_companion", "Random Companion"),
                    ("random_plus_none", "Random (incl. None)"),
                ],
                tier="standard",
                section="Companions",
            ),
            SettingField(key="available_companions", label="Available Companions:", kind="int", default=4, min_val=0, max_val=4, tier="standard", section="Companions"),
            SettingField(
                key="companions_locations",
                label="Companion Locations:",
                kind="choice",
                default="standard",
                choices=[("standard", "Standard"), ("shuffled", "Shuffled"), ("shuffled_extended", "Shuffled Extended")],
                tier="standard",
                section="Companions",
            ),
            # --- Everything ---
            SettingField(
                key="companion_leveling_type",
                label="Companion Leveling:",
                kind="choice",
                default="quests",
                choices=[
                    ("quests", "Quests"),
                    ("quests_extended", "Quests Extended"),
                    ("save_crystals_individual", "Save Crystals (Individual)"),
                    ("save_crystals_all", "Save Crystals (All)"),
                    ("benjamin_level", "Benjamin Level"),
                    ("benjamin_level_plus_5", "Benjamin + 5"),
                    ("benjamin_level_plus_10", "Benjamin + 10"),
                ],
                tier="all",
                section="Companions",
            ),
            SettingField(
                key="companion_spellbook_type",
                label="Companion Spellbooks:",
                kind="choice",
                default="standard",
                choices=[("standard", "Standard"), ("extended", "Extended"), ("random_balanced", "Random Balanced"), ("random_chaos", "Random Chaos")],
                tier="all",
                section="Companions",
            ),
            SettingField(key="kaelis_mom_fight_minotaur", label="Kaeli's Mom Fights Minotaur", kind="bool", default=False, tier="all", section="Companions"),
            SettingField(
                key="enemies_scaling_lower",
                label="Enemy Scaling (Lower):",
                kind="choice",
                default="quarter",
                choices=[("quarter", "25%"), ("half", "50%"), ("three_quarter", "75%"), ("normal", "100%"), ("one_and_quarter", "125%"), ("one_and_half", "150%"), ("double", "200%")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(
                key="enemies_scaling_upper",
                label="Enemy Scaling (Upper):",
                kind="choice",
                default="one_and_quarter",
                choices=[("quarter", "25%"), ("half", "50%"), ("three_quarter", "75%"), ("normal", "100%"), ("one_and_quarter", "125%"), ("one_and_half", "150%"), ("double", "200%")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(
                key="bosses_scaling_lower",
                label="Boss Scaling (Lower):",
                kind="choice",
                default="quarter",
                choices=[("quarter", "25%"), ("half", "50%"), ("three_quarter", "75%"), ("normal", "100%"), ("one_and_quarter", "125%"), ("one_and_half", "150%"), ("double", "200%")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(
                key="bosses_scaling_upper",
                label="Boss Scaling (Upper):",
                kind="choice",
                default="one_and_quarter",
                choices=[("quarter", "25%"), ("half", "50%"), ("three_quarter", "75%"), ("normal", "100%"), ("one_and_quarter", "125%"), ("one_and_half", "150%"), ("double", "200%")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(
                key="enemizer_attacks",
                label="Enemizer Attacks:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("safe", "Safe"), ("chaos", "Chaos"), ("self_destruct", "Self-Destruct"), ("simple_shuffle", "Simple Shuffle")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(
                key="enemizer_groups",
                label="Enemizer Groups:",
                kind="choice",
                default="mobs_and_bosses",
                choices=[("mobs_only", "Mobs Only"), ("mobs_and_bosses", "Mobs & Bosses"), ("mobs_bosses_and_dark_king", "Mobs, Bosses & Dark King")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(key="shuffle_res_weak_types", label="Shuffle Resistances/Weaknesses", kind="bool", default=False, tier="all", section="Enemies & Battlefields"),
            SettingField(key="shuffle_enemies_position", label="Shuffle Enemy Positions", kind="bool", default=True, tier="all", section="Enemies & Battlefields"),
            SettingField(
                key="progressive_formations",
                label="Progressive Formations:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("regions_strict", "Regions Strict"), ("regions_keep_type", "Regions Keep Type")],
                tier="all",
                section="Enemies & Battlefields",
            ),
            SettingField(key="shuffle_battlefield_rewards", label="Shuffle Battlefield Rewards", kind="bool", default=False, tier="all", section="Enemies & Battlefields"),
            SettingField(
                key="battlefields_battles_quantities",
                label="Battlefield Battles:",
                kind="choice",
                default="ten",
                choices=[
                    ("ten", "10"),
                    ("seven", "7"),
                    ("five", "5"),
                    ("three", "3"),
                    ("one", "1"),
                    ("random_one_through_five", "Random 1–5"),
                    ("random_one_through_ten", "Random 1–10"),
                ],
                tier="all",
                section="Enemies & Battlefields",
            ),
        ],
    ),
    "kdl3": GameRollerSpec(
        game_id="kdl3",
        title="Kirby's Dream Land 3",
        backend="archipelago",
        ap_game_name="Kirby's Dream Land 3",
        subtitle="Rolls a solo Kirby's Dream Land 3 seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="kdl3_us",
                label="Base KDL3 ROM:",
                placeholder="Kirby's Dream Land 3.sfc",
                host_yaml_section="kdl3_options",
                default_filename="Kirby's Dream Land 3.sfc",
            )
        ],
        fields=[
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="zero",
                choices=[
                    ("zero", "Defeat Zero"),
                    ("boss_butch", "Boss Butch"),
                    ("mg5", "MG5 Minigames"),
                    ("jumping", "Jumping"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="goal_speed",
                label="Goal Speed:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("fast", "Fast")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="heart_stars_required",
                label="Heart Stars Required (%):",
                kind="int",
                default=50,
                min_val=1,
                max_val=100,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="stage_shuffle",
                label="Stage Shuffle:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "None"),
                    ("same_world", "Same World"),
                    ("pattern", "Pattern"),
                    ("shuffled", "Fully Shuffled"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(key="open_world", label="Open World", kind="bool", default=True, tier="basic", section="Core"),
            SettingField(key="strict_bosses", label="Strict Bosses", kind="bool", default=True, tier="basic", section="Core"),
            # --- A Bit More ---
            SettingField(key="max_heart_stars", label="Max Heart Stars:", kind="int", default=30, min_val=5, max_val=99, tier="standard", section="Progression & Shuffles"),
            SettingField(key="ow_boss_requirement", label="Open World Boss Req:", kind="int", default=3, min_val=1, max_val=6, tier="standard", section="Progression & Shuffles"),
            SettingField(
                key="boss_shuffle",
                label="Boss Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("shuffled", "Shuffled"), ("full", "Full"), ("singularity", "Singularity")],
                tier="standard",
                section="Progression & Shuffles",
            ),
            SettingField(
                key="animal_randomization",
                label="Animal Friend Rando:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("shuffled", "Shuffled"), ("full", "Full")],
                tier="standard",
                section="Progression & Shuffles",
            ),
            SettingField(
                key="copy_ability_randomization",
                label="Copy Ability Rando:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("enabled", "Enabled"), ("enabled_plus_minus", "Enabled (+/-)")],
                tier="standard",
                section="Progression & Shuffles",
            ),
            SettingField(key="consumables", label="Consumables Checks", kind="bool", default=False, tier="standard", section="Progression & Shuffles"),
            SettingField(key="starsanity", label="Starsanity", kind="bool", default=False, tier="standard", section="Progression & Shuffles"),
            SettingField(
                key="kirby_flavor_preset",
                label="Kirby Color:",
                kind="choice",
                default="default",
                choices=[
                    ("default", "Default"),
                    ("bubblegum", "Bubblegum"),
                    ("cherry", "Cherry"),
                    ("blueberry", "Blueberry"),
                    ("lemon", "Lemon"),
                    ("kiwi", "Kiwi"),
                    ("grape", "Grape"),
                    ("chocolate", "Chocolate"),
                ],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="music_shuffle",
                label="Music Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "None"), ("shuffled", "Shuffled"), ("full", "Full")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            # --- Everything ---
            SettingField(key="jumping_target", label="Jumping Target:", kind="int", default=10, min_val=1, max_val=25, tier="all", section="Progression & Shuffles"),
            SettingField(key="boss_requirement_random", label="Random Boss Requirements", kind="bool", default=False, tier="all", section="Progression & Shuffles"),
            SettingField(key="filler_percentage", label="Filler (%):", kind="int", default=50, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(key="trap_percentage", label="Traps (%):", kind="int", default=50, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(key="gooey_trap_weight", label="Gooey Trap Weight:", kind="int", default=50, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(key="slow_trap_weight", label="Slow Trap Weight:", kind="int", default=50, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(key="ability_trap_weight", label="Ability Trap Weight:", kind="int", default=50, min_val=0, max_val=100, tier="all", section="Traps & Filler"),
            SettingField(
                key="gooey_flavor_preset",
                label="Gooey Color:",
                kind="choice",
                default="default",
                choices=[
                    ("default", "Default"),
                    ("bubblegum", "Bubblegum"),
                    ("cherry", "Cherry"),
                    ("blueberry", "Blueberry"),
                    ("lemon", "Lemon"),
                    ("kiwi", "Kiwi"),
                    ("grape", "Grape"),
                    ("chocolate", "Chocolate"),
                ],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="allow_bb",
                label="Boss Butch:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("enabled", "Enabled"), ("enforced", "Enforced")],
                tier="all",
                section="Advanced",
            ),
            SettingField(
                key="game_language",
                label="Game Language:",
                kind="choice",
                default="english",
                choices=[("english", "English"), ("japanese", "Japanese")],
                tier="all",
                section="Advanced",
            ),
            SettingField(
                key="virtual_console",
                label="Virtual Console Tweaks:",
                kind="choice",
                default="flash_reduction",
                choices=[("none", "None"), ("flash_reduction", "Flash Reduction"), ("color_changes", "Color Changes"), ("both", "Both")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Advanced"),
        ],
    ),
    "lufia2": GameRollerSpec(
        game_id="lufia2",
        title="Lufia II (Ancient Cave)",
        backend="archipelago",
        ap_game_name="Lufia II Ancient Cave",
        subtitle="Rolls a solo Lufia II Ancient Cave seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="lufia2_us",
                label="Base Lufia II (USA) ROM:",
                placeholder="Lufia II - Rise of the Sinistrals (USA).sfc",
                host_yaml_section="lufia2ac_options",
                default_filename="Lufia II - Rise of the Sinistrals (USA).sfc",
            )
        ],
        fields=[
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="boss",
                choices=[
                    ("boss", "Defeat Boss"),
                    ("iris_treasure_hunt", "Iris Treasure Hunt"),
                    ("boss_iris_treasure_hunt", "Boss + Iris Treasures"),
                    ("final_floor", "Reach Final Floor"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="boss",
                label="Final Boss:",
                kind="choice",
                default="master",
                choices=[
                    ("master", "Master Jelly (Vanilla)"),
                    ("egg_dragon", "Egg Dragon"),
                    ("gades_c", "Gades"),
                    ("amon", "Amon"),
                    ("erim", "Erim"),
                    ("daos", "Daos"),
                    ("random-low", "Random (Low)"),
                    ("random-middle", "Random (Middle)"),
                    ("random-high", "Random (High)"),
                    ("random-sinistral", "Random Sinistral"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="blue_chest_count",
                label="Blue Chest Count:",
                kind="int",
                default=25,
                min_val=10,
                max_val=100,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="default_party",
                label="Default Party:",
                kind="choice",
                default="m",
                choices=[
                    ("m", "Maxim Solo"),
                    ("random-2p", "Random 2-Person"),
                    ("random-3p", "Random 3-Person"),
                    ("random-4p", "Random 4-Person"),
                    ("ms", "Maxim + Selan"),
                    ("mg", "Maxim + Guy"),
                    ("ma", "Maxim + Artea"),
                    ("md", "Maxim + Dekar"),
                    ("mt", "Maxim + Tia"),
                    ("ml", "Maxim + Lexis"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="enemy_floor_numbers",
                label="Enemy Floor Scaling:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("shuffle", "Shuffle"), ("randomize", "Randomize")],
                tier="basic",
                section="Core",
            ),
            # --- A Bit More ---
            SettingField(key="initial_floor", label="Starting Floor:", kind="int", default=1, min_val=1, max_val=98, tier="standard", section="Floors & Treasures"),
            SettingField(key="final_floor", label="Final Floor:", kind="int", default=99, min_val=2, max_val=99, tier="standard", section="Floors & Treasures"),
            SettingField(key="iris_treasures_required", label="Iris Treasures Required:", kind="int", default=9, min_val=1, max_val=9, tier="standard", section="Floors & Treasures"),
            SettingField(key="iris_floor_chance", label="Iris Floor Chance:", kind="int", default=5, min_val=5, max_val=255, tier="standard", section="Floors & Treasures"),
            SettingField(key="blue_chest_chance", label="Blue Chest Chance:", kind="int", default=25, min_val=5, max_val=75, tier="standard", section="Floors & Treasures"),
            SettingField(key="exp_modifier", label="EXP Modifier (%):", kind="int", default=100, min_val=100, max_val=500, tier="standard", section="Party & Scaling"),
            SettingField(key="gold_modifier", label="Gold Modifier (%):", kind="int", default=100, min_val=25, max_val=400, tier="standard", section="Party & Scaling"),
            SettingField(
                key="run_speed",
                label="Run Speed:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("double", "2x"), ("triple", "3x"), ("quadruple", "4x")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(key="shuffle_party_members", label="Shuffle Party Members", kind="bool", default=False, tier="standard", section="Party & Scaling"),
            SettingField(key="shuffle_capsule_monsters", label="Shuffle Capsule Monsters", kind="bool", default=False, tier="standard", section="Party & Scaling"),
            # --- Everything ---
            SettingField(
                key="default_capsule",
                label="Default Capsule Monster:",
                kind="choice",
                default="jelze",
                choices=[("jelze", "Jelze"), ("flash", "Flash"), ("gusto", "Gusto"), ("zeppy", "Zeppy"), ("darbi", "Darbi"), ("sully", "Sully"), ("blaze", "Blaze")],
                tier="all",
                section="Party & Scaling",
            ),
            SettingField(key="party_starting_level", label="Party Starting Level:", kind="int", default=1, min_val=1, max_val=99, tier="all", section="Party & Scaling"),
            SettingField(key="master_hp", label="Master Jelly HP:", kind="int", default=9980, min_val=1, max_val=9980, tier="all", section="Floors & Treasures"),
            SettingField(key="healing_floor_chance", label="Healing Floor Chance:", kind="int", default=16, min_val=0, max_val=255, tier="all", section="Floors & Treasures"),
            SettingField(key="crowded_floor_chance", label="Crowded Floor Chance:", kind="int", default=16, min_val=0, max_val=255, tier="all", section="Floors & Treasures"),
            SettingField(
                key="inactive_exp_gain",
                label="Inactive Party EXP:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("half", "Half"), ("full", "Full")],
                tier="all",
                section="Party & Scaling",
            ),
            SettingField(key="gear_variety_after_b9", label="Gear Variety After B9", kind="bool", default=False, tier="all", section="Floors & Treasures"),
            SettingField(
                key="enemy_movement_patterns",
                label="Enemy Movement:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla"),
                    ("shuffle_by_pattern", "Shuffle by Pattern"),
                    ("randomize_by_pattern", "Randomize by Pattern"),
                    ("shuffle_by_sprite", "Shuffle by Sprite"),
                    ("randomize_by_sprite", "Randomize by Sprite"),
                    ("singularity", "Singularity"),
                ],
                tier="all",
                section="Enemies",
            ),
            SettingField(
                key="enemy_sprites",
                label="Enemy Sprites:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("shuffle", "Shuffle"), ("randomize", "Randomize"), ("singularity", "Singularity")],
                tier="all",
                section="Enemies",
            ),
            SettingField(key="capsule_cravings_jp_style", label="JP Capsule Cravings", kind="bool", default=False, tier="all", section="Cosmetics & QoL"),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Advanced"),
        ],
    ),
    "evermore": GameRollerSpec(
        game_id="evermore",
        title="Secret of Evermore",
        backend="archipelago",
        ap_game_name="Secret of Evermore",
        subtitle="Rolls a solo Secret of Evermore seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="evermore_us",
                label="Base Secret of Evermore (USA) ROM:",
                placeholder="Secret of Evermore (USA).sfc",
                host_yaml_section="soe_options",
                default_filename="Secret of Evermore (USA).sfc",
            )
        ],
        fields=[
            SettingField(
                key="difficulty",
                label="Difficulty:",
                kind="choice",
                default="normal",
                choices=[("easy", "Easy"), ("normal", "Normal"), ("hard", "Hard"), ("mystery", "Mystery")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="energy_core",
                label="Energy Core:",
                kind="choice",
                default="shuffle",
                choices=[("vanilla", "Vanilla"), ("shuffle", "Shuffle"), ("fragments", "Fragments")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="required_fragments",
                label="Required Fragments:",
                kind="int",
                default=10,
                min_val=1,
                max_val=99,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="money_modifier",
                label="Money Modifier (%):",
                kind="int",
                default=200,
                min_val=1,
                max_val=2500,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="exp_modifier",
                label="EXP Modifier (%):",
                kind="int",
                default=200,
                min_val=1,
                max_val=2500,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="sequence_breaks",
                label="Sequence Breaks:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on", "On"), ("logic", "In Logic")],
                tier="basic",
                section="Core",
            ),
            # --- A Bit More ---
            SettingField(key="available_fragments", label="Available Fragments:", kind="int", default=11, min_val=1, max_val=99, tier="standard", section="Progression & QoL"),
            SettingField(key="shorter_dialogs", label="Shorter Dialogs", kind="bool", default=True, tier="standard", section="Progression & QoL"),
            SettingField(key="short_boss_rush", label="Short Boss Rush", kind="bool", default=True, tier="standard", section="Progression & QoL"),
            SettingField(
                key="ingredienizer",
                label="Ingredienizer:",
                kind="choice",
                default="on",
                choices=[("off", "Off"), ("on", "On"), ("full", "Full")],
                tier="standard",
                section="Randomizers",
            ),
            SettingField(
                key="sniffamizer",
                label="Sniffamizer:",
                kind="choice",
                default="shuffle",
                choices=[("off", "Off"), ("shuffle", "Shuffle"), ("everywhere", "Everywhere")],
                tier="standard",
                section="Randomizers",
            ),
            SettingField(
                key="callbeadamizer",
                label="Callbeadamizer:",
                kind="choice",
                default="on",
                choices=[("off", "Off"), ("on", "On"), ("full", "Full")],
                tier="standard",
                section="Randomizers",
            ),
            SettingField(
                key="doggomizer",
                label="Doggomizer:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on", "On"), ("full", "Full"), ("pupdunk", "Pupdunk")],
                tier="standard",
                section="Randomizers",
            ),
            SettingField(key="musicmizer", label="Musicmizer", kind="bool", default=False, tier="standard", section="Randomizers"),
            # --- Everything ---
            SettingField(
                key="out_of_bounds",
                label="Out of Bounds:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on", "On"), ("logic", "In Logic")],
                tier="all",
                section="Glitches & Fixes",
            ),
            SettingField(
                key="sniff_ingredients",
                label="Sniff Ingredients:",
                kind="choice",
                default="vanilla_ingredients",
                choices=[("vanilla_ingredients", "Vanilla"), ("random_ingredients", "Random")],
                tier="all",
                section="Randomizers",
            ),
            SettingField(key="turdo_mode", label="Turdo Mode (1-Damage Spells)", kind="bool", default=False, tier="all", section="Randomizers"),
            SettingField(key="fix_cheats", label="Fix Cheats", kind="bool", default=True, tier="all", section="Glitches & Fixes"),
            SettingField(key="fix_infinite_ammo", label="Fix Infinite Ammo", kind="bool", default=False, tier="all", section="Glitches & Fixes"),
            SettingField(key="fix_atlas_glitch", label="Fix Atlas Glitch", kind="bool", default=False, tier="all", section="Glitches & Fixes"),
            SettingField(key="fix_wings_glitch", label="Fix Wings Glitch", kind="bool", default=False, tier="all", section="Glitches & Fixes"),
            SettingField(key="trap_count", label="Trap Count (%):", kind="int", default=0, min_val=0, max_val=100, tier="all", section="Traps & Links"),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Traps & Links"),
        ],
    ),
    "yoshis_island": GameRollerSpec(
        game_id="yoshis_island",
        title="Yoshi's Island",
        backend="archipelago",
        ap_game_name="Yoshi's Island",
        subtitle="Rolls a solo Yoshi's Island seed via Archipelago and patches the ROM.",
        rom_requirements=[
            RomRequirement(
                key="yi_us",
                label="Base Yoshi's Island (USA) ROM:",
                placeholder="Super Mario World 2 - Yoshi's Island (U).sfc",
                host_yaml_section="yoshisisland_options",
                default_filename="Super Mario World 2 - Yoshi's Island (U).sfc",
            )
        ],
        fields=[
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="bowser",
                choices=[("bowser", "Defeat Bowser"), ("luigi_hunt", "Luigi Piece Hunt")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="starting_world",
                label="Starting World:",
                kind="choice",
                default="world_1",
                choices=[
                    ("world_1", "World 1"),
                    ("world_2", "World 2"),
                    ("world_3", "World 3"),
                    ("world_4", "World 4"),
                    ("world_5", "World 5"),
                    ("world_6", "World 6"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="stage_logic",
                label="Stage Logic:",
                kind="choice",
                default="strict",
                choices=[("strict", "Strict"), ("loose", "Loose"), ("expert", "Expert")],
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="luigi_pieces_required",
                label="Luigi Pieces Required:",
                kind="int",
                default=25,
                min_val=1,
                max_val=100,
                tier="basic",
                section="Core",
            ),
            SettingField(
                key="minigame_checks",
                label="Minigame Checks:",
                kind="choice",
                default="none",
                choices=[
                    ("none", "None"),
                    ("bandit_games", "Bandit Games"),
                    ("bonus_games", "Bonus Games"),
                    ("both", "Both"),
                ],
                tier="basic",
                section="Core",
            ),
            SettingField(key="extras_enabled", label="Include Extra Stages", kind="bool", default=False, tier="basic", section="Core"),
            # --- A Bit More ---
            SettingField(key="luigi_pieces_in_pool", label="Luigi Pieces in Pool:", kind="int", default=50, min_val=1, max_val=100, tier="standard", section="Stages & Progression"),
            SettingField(
                key="level_shuffle",
                label="Level Shuffle:",
                kind="choice",
                default="disabled",
                choices=[("disabled", "Disabled"), ("bosses_guaranteed", "Bosses Guaranteed"), ("full", "Full")],
                tier="standard",
                section="Stages & Progression",
            ),
            SettingField(key="boss_shuffle", label="Boss Shuffle", kind="bool", default=False, tier="standard", section="Stages & Progression"),
            SettingField(
                key="bowser_door_mode",
                label="Bowser Door Mode:",
                kind="choice",
                default="manual",
                choices=[("manual", "Manual"), ("door_1", "Door 1"), ("door_2", "Door 2"), ("door_3", "Door 3"), ("door_4", "Door 4"), ("gauntlet", "Gauntlet")],
                tier="standard",
                section="Stages & Progression",
            ),
            SettingField(key="castle_open_condition", label="Castles to Open 6-8:", kind="int", default=5, min_val=0, max_val=11, tier="standard", section="Stages & Progression"),
            SettingField(key="shuffle_midrings", label="Shuffle Middle Rings", kind="bool", default=False, tier="standard", section="Stages & Progression"),
            SettingField(
                key="hidden_object_visibility",
                label="Hidden Objects:",
                kind="choice",
                default="coins_only",
                choices=[("none", "None"), ("coins_only", "Coins Only"), ("clouds_only", "Clouds Only"), ("full", "Full")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            SettingField(key="disable_autoscroll", label="Disable Autoscroll", kind="bool", default=False, tier="standard", section="Cosmetics & QoL"),
            SettingField(key="softlock_prevention", label="Softlock Prevention", kind="bool", default=True, tier="standard", section="Cosmetics & QoL"),
            SettingField(
                key="yoshi_colors",
                label="Yoshi Colors:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("random_order", "Random Order"), ("random_color", "Random Color"), ("singularity", "Singularity")],
                tier="standard",
                section="Cosmetics & QoL",
            ),
            # --- Everything ---
            SettingField(key="starting_lives", label="Starting Lives:", kind="int", default=3, min_val=1, max_val=999, tier="all", section="Cosmetics & QoL"),
            SettingField(key="split_extras", label="Split Extra Stages", kind="bool", default=False, tier="all", section="Stages & Progression"),
            SettingField(key="split_bonus", label="Split Bonus Games", kind="bool", default=False, tier="all", section="Stages & Progression"),
            SettingField(key="add_secretlens", label="Add Secret Lens Item", kind="bool", default=False, tier="all", section="Stages & Progression"),
            SettingField(key="item_logic", label="Item Logic", kind="bool", default=False, tier="all", section="Stages & Progression"),
            SettingField(key="castle_clear_condition", label="Bosses to Beat 6-8:", kind="int", default=0, min_val=0, max_val=11, tier="all", section="Stages & Progression"),
            SettingField(
                key="yoshi_singularity_color",
                label="Singularity Color:",
                kind="choice",
                default="green",
                choices=[
                    ("green", "Green"),
                    ("pink", "Pink"),
                    ("cyan", "Cyan"),
                    ("yellow", "Yellow"),
                    ("purple", "Purple"),
                    ("brown", "Brown"),
                    ("red", "Red"),
                    ("blue", "Blue"),
                ],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(
                key="baby_mario_sound",
                label="Baby Mario Sound:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("disabled", "Disabled"), ("random_sound_effect", "Random SFX")],
                tier="all",
                section="Cosmetics & QoL",
            ),
            SettingField(key="traps_enabled", label="Enable Traps", kind="bool", default=False, tier="all", section="Traps & Links"),
            SettingField(key="trap_percent", label="Trap Percentage (%):", kind="int", default=10, min_val=0, max_val=100, tier="all", section="Traps & Links"),
            SettingField(key="death_link", label="Death Link", kind="bool", default=False, tier="all", section="Traps & Links"),
        ],
    ),
}


AP_ONLY_SPECS: dict[str, GameRollerSpec] = {}


def _load_external_ap_specs() -> None:
    """Load additional Archipelago game specs from ap_roller_specs.json into ROLLER_SPECS / AP_ONLY_SPECS."""
    specs_path = SCRIPT_DIR / "ap_roller_specs.json"
    if not specs_path.is_file():
        return
    try:
        entries = json.loads(specs_path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(entries, list):
        return
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        gid = str(entry.get("game_id", "")).strip()
        is_ap_only = bool(entry.get("ap_only", False))
        if not gid or (not is_ap_only and gid in ROLLER_SPECS):
            continue
        apworld_url = str(entry.get("apworld_url", "")).strip()
        req_world = str(entry.get("ap_requires_world", "")).strip()
        if req_world and apworld_url:
            CUSTOM_APWORLD_URLS.setdefault(req_world.lower(), apworld_url)
        reqs = [
            RomRequirement(
                key=str(r.get("key", "")),
                label=str(r.get("label", "")),
                placeholder=str(r.get("placeholder", "")),
                host_yaml_section=str(r.get("host_yaml_section", "")),
                default_filename=str(r.get("default_filename", "")),
                host_yaml_key=str(r.get("host_yaml_key", "rom_file")),
            )
            for r in entry.get("rom_requirements", [])
            if isinstance(r, dict)
        ]
        fields = [
            SettingField(
                key=str(f.get("key", "")),
                label=str(f.get("label", "")),
                kind=str(f.get("kind", "choice")),
                default=f.get("default"),
                choices=[(str(c[0]), str(c[1])) for c in f.get("choices", []) if isinstance(c, (list, tuple)) and len(c) >= 2],
                min_val=int(f.get("min_val", 0)),
                max_val=int(f.get("max_val", 100)),
                tooltip=str(f.get("tooltip", "")),
                tier=str(f.get("tier", "basic")),
                section=str(f.get("section", "Core")),
            )
            for f in entry.get("fields", [])
            if isinstance(f, dict) and f.get("key")
        ]
        spec_obj = GameRollerSpec(
            game_id=gid,
            title=str(entry.get("title", gid)),
            backend=str(entry.get("backend", "archipelago")),
            subtitle=str(entry.get("subtitle", "")),
            rom_requirements=reqs,
            fields=fields,
            ap_game_name=str(entry.get("ap_game_name", "")),
            ap_requires_world=req_world,
            ap_client=str(entry.get("ap_client", "sni")),
            console=str(entry.get("console", "SNES")),
        )
        if is_ap_only:
            AP_ONLY_SPECS[gid] = spec_obj
        else:
            ROLLER_SPECS[gid] = spec_obj


_load_external_ap_specs()


def get_roller_spec(game_id: str) -> GameRollerSpec | None:
    return ROLLER_SPECS.get(game_id)


def get_ap_spec(game_id: str) -> GameRollerSpec | None:
    """Return the official Archipelago YAML spec for a game (prefers AP_ONLY_SPECS for ALttP / Super Metroid)."""
    return AP_ONLY_SPECS.get(game_id) or ROLLER_SPECS.get(game_id)


def can_roll_game(game_id: str) -> bool:
    spec = ROLLER_SPECS.get(game_id)
    if spec is None:
        return False
    if spec.backend == "archipelago":
        return _ap_world_available(spec)
    return True


def load_roller_prefs() -> dict:
    if ROLLER_PREFS_PATH.is_file():
        try:
            with open(ROLLER_PREFS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {"base_roms": {}, "game_settings": {}}


def save_roller_prefs(prefs: dict) -> None:
    tmp = ROLLER_PREFS_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(prefs, f, indent=2)
    os.replace(tmp, ROLLER_PREFS_PATH)


def detect_default_base_rom(req: RomRequirement, prefs: dict) -> str:
    """Find a saved or auto-detected base ROM path for a requirement."""
    saved = prefs.get("base_roms", {}).get(req.key, "")
    if saved and os.path.isfile(saved):
        return saved

    # For ALttP, also check alttpr-presets-deck.json
    if req.key == "alttp_jp" and PRESETS_DECK_PATH.is_file():
        try:
            with open(PRESETS_DECK_PATH, "r", encoding="utf-8") as f:
                alttp_cfg = json.load(f)
            br = alttp_cfg.get("base_rom", "")
            if br and os.path.isfile(br):
                return br
        except Exception:
            pass

    # Check Archipelago data directory for existing base ROMs
    if req.default_filename:
        cand = AP_DATA_DIR / req.default_filename
        if cand.is_file():
            return str(cand)

    # Check host.yaml for an absolute or AP-relative rom_file (or audio_file) path
    if req.host_yaml_section and AP_HOST_YAML.is_file():
        try:
            text = AP_HOST_YAML.read_text(encoding="utf-8")
            ykey = req.host_yaml_key or "rom_file"
            m = re.search(
                rf"^{re.escape(req.host_yaml_section)}:\s*\n(?:[ \t]+.*\n)*?[ \t]+{re.escape(ykey)}:\s*\"?([^\"\n]+)\"?",
                text,
                flags=re.MULTILINE,
            )
            if m:
                raw = m.group(1).strip()
                p = Path(raw)
                if p.is_file():
                    return str(p)
                p2 = AP_DATA_DIR / raw
                if p2.is_file():
                    return str(p2)
        except Exception:
            pass

    return saved or ""


# ---------------------------------------------------------------------------
# Pure-Python IPS patcher (used for Super Metroid VARIA)
# ---------------------------------------------------------------------------

def apply_ips_patch(rom_bytes: bytes, ips_bytes: bytes) -> bytes:
    """Apply a standard IPS patch to an unheadered SNES ROM."""
    # Strip 512-byte SMC copier header if present
    if len(rom_bytes) % 1024 == 512:
        rom_bytes = rom_bytes[512:]
    if not ips_bytes.startswith(b"PATCH"):
        raise ValueError("Invalid IPS patch data (missing PATCH header).")

    out = bytearray(rom_bytes)
    pos = 5
    n = len(ips_bytes)

    while pos < n:
        if ips_bytes[pos : pos + 3] == b"EOF":
            pos += 3
            if pos + 3 <= n:
                trunc_size = int.from_bytes(ips_bytes[pos : pos + 3], "big")
                out = out[:trunc_size]
            break
        if pos + 5 > n:
            raise ValueError("Unexpected end of IPS patch.")
        offset = int.from_bytes(ips_bytes[pos : pos + 3], "big")
        size = int.from_bytes(ips_bytes[pos + 3 : pos + 5], "big")
        pos += 5

        if size == 0:
            # RLE record
            if pos + 3 > n:
                raise ValueError("Unexpected end of IPS RLE record.")
            rle_len = int.from_bytes(ips_bytes[pos : pos + 2], "big")
            rle_val = ips_bytes[pos + 2]
            pos += 3
            end = offset + rle_len
            if end > len(out):
                out.extend(b"\x00" * (end - len(out)))
            out[offset:end] = bytes([rle_val]) * rle_len
        else:
            if pos + size > n:
                raise ValueError("Unexpected end of IPS data record.")
            chunk = ips_bytes[pos : pos + size]
            pos += size
            end = offset + size
            if end > len(out):
                out.extend(b"\x00" * (end - len(out)))
            out[offset:end] = chunk

    return bytes(out)


# ---------------------------------------------------------------------------
# Backend 1: ALTTPR (alttpr.com via pyz3r)
# ---------------------------------------------------------------------------

async def _roll_alttpr_async(
    base_rom: str,
    settings_values: dict[str, Any],
    output_dir: Path,
    file_tag: str = "",
) -> dict[str, Any]:
    import pyz3r
    from pyz3r.customizer import BASE_CUSTOMIZER_PAYLOAD

    if not os.path.isfile(base_rom):
        raise FileNotFoundError(f"Base ALttP JP v1.0 ROM not found: {base_rom}")

    starting_boots = bool(settings_values.get("starting_boots", True))
    starting_flute = bool(settings_values.get("starting_flute", False))
    starting_moon_pearl = bool(settings_values.get("starting_moon_pearl", False))
    starting_flippers = bool(settings_values.get("starting_flippers", False))
    rupee_bow = bool(settings_values.get("rupee_bow", False))
    generic_keys = bool(settings_values.get("generic_keys", False))
    timer_mode = str(settings_values.get("timer_mode", "off"))
    triforce_goal = int(settings_values.get("triforce_goal", 20))

    mode = str(settings_values.get("mode", "open"))
    goal = str(settings_values.get("goal", "ganon"))
    dungeon_items = str(settings_values.get("dungeon_items", "full"))
    tower_open = str(settings_values.get("tower_open", 3))
    ganon_open = str(settings_values.get("ganon_open", 7))
    weapons = str(settings_values.get("weapons", "randomized"))
    entrances = str(settings_values.get("entrances", "none"))
    item_placement = str(settings_values.get("item_placement", "advanced"))
    accessibility = str(settings_values.get("accessibility", "items"))
    glitches = str(settings_values.get("glitches", "none"))
    item_pool = str(settings_values.get("item_pool", "normal"))
    item_functionality = str(settings_values.get("item_functionality", "normal"))
    hints = str(settings_values.get("hints", "on"))
    spoilers = str(settings_values.get("spoilers", "on"))
    tournament = bool(settings_values.get("tournament", False))
    allow_quickswap = bool(settings_values.get("allow_quickswap", True))

    boss_shuffle = str(settings_values.get("boss_shuffle", "none"))
    enemy_shuffle = str(settings_values.get("enemy_shuffle", "none"))
    enemy_damage = str(settings_values.get("enemy_damage", "default"))
    enemy_health = str(settings_values.get("enemy_health", "default"))
    pot_shuffle = str(settings_values.get("pot_shuffle", "off"))

    sprite = str(settings_values.get("sprite", "Celes") or "Celes").strip()
    quickswap = bool(settings_values.get("quickswap", True))
    msu1_resume = bool(settings_values.get("msu1_resume", True))
    menu_speed = str(settings_values.get("menu_speed", "normal"))
    heart_speed = str(settings_values.get("heart_speed", "half"))
    heart_color = str(settings_values.get("heart_color", "red"))
    music = bool(settings_values.get("music", True))

    needs_customizer = (
        entrances == "none"
        and (
            starting_boots
            or starting_flute
            or starting_moon_pearl
            or starting_flippers
            or rupee_bow
            or generic_keys
            or timer_mode != "off"
            or pot_shuffle == "on"
            or (goal in ("triforce-hunt", "ganonhunt") and triforce_goal != 20)
        )
    )

    if needs_customizer:
        payload = copy.deepcopy(BASE_CUSTOMIZER_PAYLOAD)
        payload["glitches"] = glitches
        payload["item_placement"] = item_placement
        payload["dungeon_items"] = dungeon_items
        payload["accessibility"] = accessibility
        payload["goal"] = goal
        payload["crystals"]["tower"] = tower_open
        payload["crystals"]["ganon"] = ganon_open
        payload["mode"] = mode
        payload["weapons"] = weapons
        payload["hints"] = hints
        payload["spoilers"] = spoilers
        payload["tournament"] = tournament
        payload["allow_quickswap"] = allow_quickswap
        payload["item"] = {"pool": item_pool, "functionality": item_functionality}
        payload["enemizer"] = {
            "boss_shuffle": boss_shuffle,
            "enemy_shuffle": enemy_shuffle,
            "enemy_damage": enemy_damage,
            "enemy_health": enemy_health,
            "pot_shuffle": pot_shuffle,
        }
        start_items = [
            (starting_boots, "PegasusBoots"),
            (starting_flute, "OcarinaInactive"),
            (starting_moon_pearl, "MoonPearl"),
            (starting_flippers, "Flippers"),
        ]
        for enabled, item_key in start_items:
            if enabled:
                if item_key not in payload["eq"]:
                    payload["eq"].append(item_key)
                if item_key in payload["custom"]["item"]["count"]:
                    payload["custom"]["item"]["count"][item_key] = 0
        payload["custom"]["rom.rupeeBow"] = rupee_bow
        payload["custom"]["rom.genericKeys"] = generic_keys
        payload["custom"]["rom.timerMode"] = timer_mode
        if goal in ("triforce-hunt", "ganonhunt"):
            payload["custom"]["item.Goal.Required"] = str(triforce_goal)
        endpoint = "/api/customizer"
    else:
        payload = {
            "glitches": glitches,
            "item_placement": item_placement,
            "dungeon_items": dungeon_items,
            "accessibility": accessibility,
            "goal": goal,
            "crystals": {"ganon": ganon_open, "tower": tower_open},
            "mode": mode,
            "entrances": entrances,
            "hints": hints,
            "weapons": weapons,
            "item": {"pool": item_pool, "functionality": item_functionality},
            "tournament": tournament,
            "spoilers": spoilers,
            "allow_quickswap": allow_quickswap,
            "lang": "en",
            "enemizer": {
                "boss_shuffle": boss_shuffle,
                "enemy_shuffle": enemy_shuffle,
                "enemy_damage": enemy_damage,
                "enemy_health": enemy_health,
            },
        }
        endpoint = "/api/randomizer"

    output_dir.mkdir(parents=True, exist_ok=True)
    game = await pyz3r.ALTTPR.generate(settings=payload, endpoint=endpoint)

    today = datetime.date.today().strftime("%Y-%m-%d")
    if not file_tag:
        parts = [mode.title(), dungeon_items.title() if dungeon_items != "full" else "Keysanity"]
        if entrances != "none":
            parts.append(f"ER-{entrances.title()}")
        if starting_boots and needs_customizer:
            parts.append("Boots")
        if quickswap:
            parts.append("Quickswap")
        file_tag = " - ".join(parts)
    filename = f"{today} - {file_tag} ({game.hash}).sfc"
    out_path = output_dir / filename

    await game.create_patched_game(
        input_filename=base_rom,
        output_filename=str(out_path),
        heartspeed=heart_speed,
        heartcolor=heart_color,
        quickswap=quickswap,
        menu_speed=menu_speed,
        spritename=sprite,
        music=music,
        msu1_resume=msu1_resume,
    )

    return {
        "rom_path": str(out_path),
        "filename": filename,
        "hash": game.hash,
        "url": game.url,
        "summary": f"Sprite: {sprite} · Quickswap: {'ON' if quickswap else 'OFF'}",
    }


# ---------------------------------------------------------------------------
# Backend 2: Super Metroid VARIA (pyz3r.SuperMetroidVaria + IPS patch)
# ---------------------------------------------------------------------------

async def _roll_varia_async(
    base_rom: str,
    settings_values: dict[str, Any],
    output_dir: Path,
) -> dict[str, Any]:
    import pyz3r

    if not os.path.isfile(base_rom):
        raise FileNotFoundError(f"Base Super Metroid ROM not found: {base_rom}")

    skills = str(settings_values.get("skills_preset", "regular"))
    settings_preset = str(settings_values.get("settings_preset", "default"))
    race = bool(settings_values.get("race", False))

    varia_override_keys = (
        "progressionSpeed",
        "progressionDifficulty",
        "morphPlacement",
        "majorsSplit",
        "areaRandomization",
        "bossRandomization",
        "startLocation",
        "energyQty",
        "minorQty",
        "maxDifficulty",
        "doorsColorsRando",
        "escapeRando",
        "funCombat",
        "funMovement",
        "funSuits",
    )
    overrides: dict[str, Any] = {}
    for k in varia_override_keys:
        v = str(settings_values.get(k, "preset") or "preset")
        if v != "preset":
            overrides[k] = v

    seed = await pyz3r.SuperMetroidVaria.create(
        skills_preset=skills,
        settings_preset=settings_preset,
        race=race,
        settings_dict=overrides or None,
    )
    if not isinstance(seed.data, dict) or "ips" not in seed.data:
        err = seed.data.get("errorMsg", str(seed.data)) if isinstance(seed.data, dict) else str(seed.data)
        raise RuntimeError(f"VARIA did not return a patch: {err}")

    ips_bytes = base64.b64decode(seed.data["ips"])
    rom_bytes = Path(base_rom).read_bytes()
    patched = apply_ips_patch(rom_bytes, ips_bytes)

    output_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today().strftime("%Y-%m-%d")
    seed_key = str(seed.data.get("seedKey", ""))
    short_id = seed_key[:8] if seed_key else str(int(time.time()))[-6:]
    filename = f"{today} - VARIA {skills.title()} {settings_preset} ({short_id}).sfc"
    out_path = output_dir / filename
    out_path.write_bytes(patched)

    return {
        "rom_path": str(out_path),
        "filename": filename,
        "hash": short_id,
        "url": seed.url,
        "summary": f"VARIA {skills} / {settings_preset}",
    }


# ---------------------------------------------------------------------------
# Backend 3: Archipelago Solo Generator + SNI Client ROM Patcher
# ---------------------------------------------------------------------------

def _update_ap_host_yaml_rom(section: str, rom_path: str, yaml_key: str = "rom_file") -> None:
    """Update or insert `<section>:\n  <yaml_key>: "<rom_path>"` in Archipelago host.yaml."""
    if not section or not rom_path:
        return
    ykey = yaml_key or "rom_file"
    AP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    escaped = rom_path.replace("\\", "\\\\").replace('"', '\\"')
    if not AP_HOST_YAML.is_file():
        AP_HOST_YAML.write_text(f'{section}:\n  {ykey}: "{escaped}"\n', encoding="utf-8")
        return

    lines = AP_HOST_YAML.read_text(encoding="utf-8").splitlines()
    in_sec = False
    sec_idx = -1
    updated = False
    key_pat = re.compile(rf"^[ \t]+{re.escape(ykey)}:")
    for i, line in enumerate(lines):
        if re.match(r"^[A-Za-z0-9_]+:\s*$", line):
            if in_sec and not updated:
                lines.insert(i, f'  {ykey}: "{escaped}"')
                updated = True
                break
            in_sec = line.strip() == f"{section}:"
            if in_sec:
                sec_idx = i
        elif in_sec and key_pat.match(line):
            lines[i] = f'  {ykey}: "{escaped}"'
            updated = True
            break

    if not updated:
        if sec_idx >= 0:
            lines.insert(sec_idx + 1, f'  {ykey}: "{escaped}"')
        else:
            lines.append("")
            lines.append(f"{section}:")
            lines.append(f'  {ykey}: "{escaped}"')

    AP_HOST_YAML.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _format_yaml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "'true'" if val else "'false'"
    if isinstance(val, int):
        return str(val)
    s = str(val)
    if s.lower() in ("true", "false", "on", "off", "yes", "no", "null"):
        return f"'{s}'"
    return s


def _roll_archipelago_sync(
    spec: GameRollerSpec,
    base_roms: dict[str, str],
    settings_values: dict[str, Any],
    output_dir: Path,
) -> dict[str, Any]:
    ap_bin = find_archipelago_appimage()
    if ap_bin is None:
        raise FileNotFoundError("Archipelago is not installed (checked C:\\ProgramData\\Archipelago and ~/Applications/).")

    if spec.ap_requires_world:
        _ensure_custom_apworld(spec.ap_requires_world)

    for req in spec.rom_requirements:
        rp = base_roms.get(req.key, "").strip()
        if not rp or not os.path.isfile(rp):
            raise FileNotFoundError(f"Required base ROM missing ({req.label.rstrip(':')}): {rp or '(not set)'}")
        if req.host_yaml_section:
            _update_ap_host_yaml_rom(req.host_yaml_section, rp, yaml_key=req.host_yaml_key)

    with tempfile.TemporaryDirectory(prefix="snes_rando_ap_") as tmp_str:
        tmp = Path(tmp_str)
        players_dir = tmp / "players"
        out_zip_dir = tmp / "out"
        extract_dir = tmp / "extracted"
        players_dir.mkdir()
        out_zip_dir.mkdir()
        extract_dir.mkdir()

        # Build clean 1-player YAML
        yaml_lines = [
            "name: Player1",
            f"game: {spec.ap_game_name}",
            f"{spec.ap_game_name}:",
        ]
        for fld in spec.fields:
            val = settings_values.get(fld.key, fld.default)
            yaml_lines.append(f"  {fld.key}: {_format_yaml_value(val)}")
        (players_dir / "Player1.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")

        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        # 1. Generate seed (Windows uses ArchipelagoGenerate.exe directly; Linux uses AppImage subcommand)
        if os.name == "nt":
            gen_exe = ap_bin.parent / "ArchipelagoGenerate.exe"
            if not gen_exe.is_file():
                gen_exe = ap_bin
            gen_cmd = [
                str(gen_exe),
                "--player_files_path",
                str(players_dir),
                "--outputpath",
                str(out_zip_dir),
            ]
        else:
            gen_cmd = [
                str(ap_bin),
                "Generate",
                "--",
                "--player_files_path",
                str(players_dir),
                "--outputpath",
                str(out_zip_dir),
            ]
        gen = subprocess.run(
            gen_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            creationflags=win_flags,
        )
        zips = sorted(out_zip_dir.glob("AP_*.zip"))
        if gen.returncode != 0 or not zips:
            msg = (gen.stderr or gen.stdout or "Archipelago Generate failed.").strip()
            tail = "\n".join(msg.splitlines()[-12:])
            raise RuntimeError(f"Archipelago Generate failed:\n{tail}")

        zip_path = zips[0]
        seed_id = zip_path.stem.replace("AP_", "")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        PATCHED_ROM_EXTS = (
            ".sfc", ".smc", ".z64", ".n64", ".v64",
            ".gba", ".nds", ".nes", ".gbc", ".gb",
            ".md", ".gen", ".sms", ".bin", ".cue",
        )

        def _find_patched_roms(folder: Path) -> list[Path]:
            found = [
                p for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() in PATCHED_ROM_EXTS
            ]
            # Prefer .bin/.sfc/.gba/.z64/.gbc/.nes/.md over .cue when both exist
            found.sort(key=lambda p: (p.suffix.lower() == ".cue", -p.stat().st_size))
            return found

        # Find the .ap* patch file (exclude .archipelago and .txt)
        patch_files = [
            p
            for p in extract_dir.iterdir()
            if p.is_file() and p.suffix.lower().startswith(".ap") and p.suffix.lower() != ".archipelago"
        ]
        if not patch_files:
            # Some Archipelago worlds (e.g. SM64EX, Landstalker) output a .archipelago / seed zip
            # without a standalone .ap* ROM patcher file.
            output_dir.mkdir(parents=True, exist_ok=True)
            today = datetime.date.today().strftime("%Y-%m-%d")
            short_seed = seed_id[:10]
            safe_title = re.sub(r'[<>:"/\\|?*]', "", spec.title).strip()
            ap_files = list(extract_dir.glob("*.archipelago"))
            if ap_files:
                filename = f"{today} - {safe_title} AP ({short_seed}).archipelago"
                final_path = output_dir / filename
                shutil.copy2(ap_files[0], final_path)
            else:
                filename = f"{today} - {safe_title} AP ({short_seed}).zip"
                final_path = output_dir / filename
                shutil.copy2(zip_path, final_path)
            return {
                "rom_path": str(final_path),
                "filename": filename,
                "hash": short_seed,
                "url": "",
                "summary": f"Archipelago Seed Package ({spec.ap_game_name})",
            }
        patch_file = patch_files[0]

        # 2. Patch ROM using the appropriate Archipelago client in --nogui mode, stopping right after ROM is written
        patch_env = dict(env)
        client_kind = (spec.ap_client or "sni").lower()
        win_client_map = {
            "sni": "ArchipelagoSNIClient.exe",
            "bizhawk": "ArchipelagoBizHawkClient.exe",
            "zelda1": "ArchipelagoZelda1Client.exe",
            "launcher": "ArchipelagoLauncher.exe",
        }
        linux_client_map = {
            "sni": "SNI Client",
            "bizhawk": "BizHawk Client",
            "zelda1": "Zelda 1 Client",
            "launcher": "",
        }
        if os.name == "nt":
            client_exe = ap_bin.parent / win_client_map.get(client_kind, "ArchipelagoSNIClient.exe")
            if not client_exe.is_file():
                client_exe = ap_bin
            if client_exe.name.lower() == "archipelagolauncher.exe":
                patch_cmd = [str(client_exe), str(patch_file)]
            else:
                patch_cmd = [str(client_exe), "--nogui", str(patch_file)]
        else:
            # Prepend no-op opener shims on PATH so Archipelago doesn't auto-launch the temp ROM
            noop_bin = tmp / "noop_bin"
            noop_bin.mkdir(exist_ok=True)
            shim_names = ["xdg-open", "kde-open", "kde-open5", "kioclient", "kioclient5", "kioclient6"]
            if IS_MACOS:
                shim_names.append("open")
            for cmd_name in shim_names:
                shim = noop_bin / cmd_name
                shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(shim, 0o755)
            patch_env["PATH"] = f"{noop_bin}:{env.get('PATH', '')}"
            subcmd = linux_client_map.get(client_kind, "SNI Client")
            if subcmd:
                patch_cmd = [str(ap_bin), subcmd, "--", "--nogui", str(patch_file)]
            else:
                patch_cmd = [str(ap_bin), str(patch_file)]

        proc = subprocess.Popen(
            patch_cmd,
            env=patch_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=win_flags,
        )
        patched_rom_path: Path | None = None
        captured_lines: list[str] = []
        line_q: queue.Queue[str | None] = queue.Queue()

        def _drain_stdout() -> None:
            try:
                assert proc.stdout is not None
                for ln in iter(proc.stdout.readline, ""):
                    line_q.put(ln)
            except Exception:
                pass
            finally:
                line_q.put(None)

        reader = threading.Thread(target=_drain_stdout, daemon=True)
        reader.start()
        eof_seen = False
        deadline = time.monotonic() + 60.0
        try:
            while time.monotonic() < deadline:
                try:
                    line = line_q.get(timeout=0.15)
                except queue.Empty:
                    found_roms = _find_patched_roms(extract_dir)
                    if found_roms and found_roms[0].stat().st_size > 16384:
                        patched_rom_path = found_roms[0]
                        break
                    if eof_seen or proc.poll() is not None:
                        break
                    continue
                if line is None:
                    eof_seen = True
                    if proc.poll() is not None:
                        break
                    continue
                s = line.strip()
                if s:
                    captured_lines.append(s)
                if "Wrote rom file to " in s:
                    cand = s.split("Wrote rom file to ", 1)[1].strip()
                    if os.path.isfile(cand):
                        patched_rom_path = Path(cand)
                        break
                if "Please connect to an Archipelago server" in s:
                    break
                found_roms = _find_patched_roms(extract_dir)
                if found_roms and found_roms[0].stat().st_size > 16384:
                    patched_rom_path = found_roms[0]
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        if patched_rom_path is None:
            found_roms = _find_patched_roms(extract_dir)
            if found_roms:
                patched_rom_path = found_roms[0]

        if patched_rom_path is None or not patched_rom_path.is_file():
            tail = "\n".join(captured_lines[-12:]) or "No output from Archipelago patcher."
            raise RuntimeError(
                f"Archipelago generated seed {seed_id}, but ROM patching failed.\n"
                f"Check that your base ROM matches the required version/checksum.\n\n{tail}"
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.date.today().strftime("%Y-%m-%d")
        short_seed = seed_id[:10]
        safe_title = re.sub(r'[<>:"/\\|?*]', "", spec.title).strip()
        patched_ext = patched_rom_path.suffix or ".sfc"
        filename = f"{today} - {safe_title} AP ({short_seed}){patched_ext}"
        final_path = output_dir / filename
        shutil.copy2(patched_rom_path, final_path)

        # If a companion .cue sheet was generated (e.g. PS1 SOTN), copy it too
        if patched_ext.lower() == ".bin":
            cues = list(extract_dir.glob("*.cue"))
            if cues:
                cue_dst = final_path.with_suffix(".cue")
                try:
                    cue_txt = cues[0].read_text(encoding="utf-8", errors="replace")
                    cue_txt = cue_txt.replace(patched_rom_path.name, final_path.name)
                    cue_dst.write_text(cue_txt, encoding="utf-8")
                except Exception:
                    shutil.copy2(cues[0], cue_dst)

        return {
            "rom_path": str(final_path),
            "filename": filename,
            "hash": short_seed,
            "url": "",
            "summary": f"Archipelago Solo Seed ({spec.ap_game_name})",
        }


# ---------------------------------------------------------------------------
# Unified entry point
# ---------------------------------------------------------------------------

def _normalize_base_roms(base_roms: dict[str, str]) -> dict[str, str]:
    """Auto-strip 512-byte SNES copier headers into a cached temp .sfc before patching."""
    normalized: dict[str, str] = {}
    for k, rp in base_roms.items():
        if rp and os.path.isfile(rp) and Path(rp).suffix.lower() in (".sfc", ".smc"):
            try:
                from base_rom_vault import ensure_unheadered_snes_rom
                clean_path, _ = ensure_unheadered_snes_rom(rp)
                normalized[k] = str(clean_path)
                continue
            except Exception:
                pass
        normalized[k] = rp
    return normalized


def roll_game_seed(
    game_id: str,
    base_roms: dict[str, str],
    settings_values: dict[str, Any],
    output_dir: Path | None = None,
    file_tag: str = "",
) -> dict[str, Any]:
    spec = ROLLER_SPECS.get(game_id)
    if spec is None:
        raise ValueError(f"Seed rolling is not supported for '{game_id}'.")

    clean_roms = _normalize_base_roms(base_roms)
    dest_dir = output_dir or (APP_DIR / safe_game_folder_name(spec.title))
    if spec.backend == "alttpr":
        return asyncio.run(
            _roll_alttpr_async(
                base_rom=clean_roms.get("alttp_jp", ""),
                settings_values=settings_values,
                output_dir=dest_dir,
                file_tag=file_tag,
            )
        )
    if spec.backend == "varia":
        return asyncio.run(
            _roll_varia_async(
                base_rom=clean_roms.get("sm_ju", ""),
                settings_values=settings_values,
                output_dir=dest_dir,
            )
        )
    if spec.backend == "archipelago":
        return _roll_archipelago_sync(
            spec=spec,
            base_roms=clean_roms,
            settings_values=settings_values,
            output_dir=dest_dir,
        )
    raise ValueError(f"Unknown roller backend: {spec.backend}")


def _cli_main() -> None:
    """Unified CLI entry point (replaces legacy roll_alttpr.py)."""
    import argparse

    parser = argparse.ArgumentParser(description="Roll and patch an ALTTPR seed via seed_roller.")
    parser.add_argument("--preset", default="keysanity-3gt-boots", help="Preset key from alttpr-presets.json")
    parser.add_argument("--sprite", default=None, help="Override sprite name (default: Celes)")
    parser.add_argument("--config", default=str(PRESETS_TRACKED_PATH), help="Path to alttpr-presets.json")
    parser.add_argument("--list", action="store_true", help="List available ALTTPR presets as JSON")
    args = parser.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    presets = cfg.get("presets", {})
    if args.list:
        print(json.dumps(presets, indent=2))
        return
    if args.preset not in presets:
        raise ValueError(f"Unknown preset '{args.preset}'. Available: {', '.join(presets.keys())}")

    preset = dict(presets[args.preset])
    settings_vals = {
        "mode": preset.get("mode", "open"),
        "goal": preset.get("goal", "ganon"),
        "dungeon_items": preset.get("dungeon_items", "standard"),
        "tower_open": preset.get("tower_open", 7),
        "ganon_open": preset.get("ganon_open", 7),
        "weapons": preset.get("weapons", "randomized"),
        "starting_boots": bool(preset.get("starting_boots", False)),
        "sprite": args.sprite or cfg.get("default_sprite", "Celes"),
        "quickswap": bool(cfg.get("default_quickswap", True)),
        "msu1_resume": bool(cfg.get("default_msu1_resume", True)),
    }
    result = roll_game_seed(
        game_id="alttp",
        base_roms={"alttp_jp": str(cfg.get("base_rom", ""))},
        settings_values=settings_vals,
        output_dir=Path(cfg.get("output_dir") or (APP_DIR / "A Link to the Past")),
        file_tag=str(preset.get("file_tag", args.preset)),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        _cli_main()
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
