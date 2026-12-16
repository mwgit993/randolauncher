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
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
APP_DIR = (
    SCRIPT_DIR.parent
    if SCRIPT_DIR.name in ("snes-randomizer-launcher", "randolauncher") and (SCRIPT_DIR.parent / "A Link to the Past").is_dir()
    else SCRIPT_DIR
)
ROLLER_PREFS_PATH = APP_DIR / "roller-prefs.json"
PRESETS_TRACKED_PATH = SCRIPT_DIR / "alttpr-presets.json"
PRESETS_DECK_PATH = APP_DIR / "alttpr-presets-deck.json"
AP_DATA_DIR = (
    Path(r"C:\ProgramData\Archipelago")
    if os.name == "nt"
    else Path.home() / ".local" / "share" / "Archipelago"
)
AP_HOST_YAML = AP_DATA_DIR / "host.yaml"
AP_TEMPLATES_DIR = AP_DATA_DIR / "Players" / "Templates"
AP_WORLDS_DIR = AP_DATA_DIR / "worlds"


@dataclass
class RomRequirement:
    key: str
    label: str
    placeholder: str
    host_yaml_section: str = ""
    default_filename: str = ""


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


def find_archipelago_appimage() -> Path | None:
    if os.name == "nt":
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
    # Check custom .apworld or generated template
    if (AP_TEMPLATES_DIR / f"{spec.ap_game_name}.yaml").is_file():
        return True
    if AP_WORLDS_DIR.is_dir():
        for f in AP_WORLDS_DIR.iterdir():
            if f.name.lower().startswith(spec.ap_requires_world.lower()):
                return True
    return False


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
            SettingField(
                key="mode",
                label="World State:",
                kind="choice",
                default="open",
                choices=[("open", "Open"), ("standard", "Standard"), ("inverted", "Inverted"), ("retro", "Retro")],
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
                ],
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
            ),
            SettingField(
                key="tower_open",
                label="Ganon's Tower Crystals:",
                kind="int",
                default=3,
                min_val=0,
                max_val=7,
            ),
            SettingField(
                key="ganon_open",
                label="Ganon Vulnerable Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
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
            ),
            SettingField(
                key="starting_boots",
                label="Start with Pegasus Boots",
                kind="bool",
                default=True,
            ),
            SettingField(
                key="sprite",
                label="Sprite:",
                kind="text",
                default="Celes",
            ),
            SettingField(
                key="quickswap",
                label="Quickswap (L/R item cycling)",
                kind="bool",
                default=True,
            ),
            SettingField(
                key="msu1_resume",
                label="MSU-1 Track Resume",
                kind="bool",
                default=True,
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
            ),
            SettingField(
                key="race",
                label="Race Mode (hide spoilers)",
                kind="bool",
                default=False,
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
            ),
            SettingField(
                key="key_shuffle",
                label="Key Shuffle:",
                kind="choice",
                default="none",
                choices=[("none", "Standard"), ("keysanity", "Keysanity")],
            ),
            SettingField(
                key="open_tower",
                label="Open Ganon's Tower Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
            ),
            SettingField(
                key="ganon_vulnerable",
                label="Ganon Vulnerable Crystals:",
                kind="int",
                default=7,
                min_val=0,
                max_val=7,
            ),
            SettingField(
                key="open_tourian",
                label="Open Tourian Bosses:",
                kind="int",
                default=4,
                min_val=0,
                max_val=4,
            ),
            SettingField(
                key="sword_location",
                label="First Sword:",
                kind="choice",
                default="randomized",
                choices=[("randomized", "Randomized"), ("early", "Early"), ("uncle", "Uncle")],
            ),
            SettingField(
                key="morph_location",
                label="Morph Ball:",
                kind="choice",
                default="randomized",
                choices=[("randomized", "Randomized"), ("early", "Early"), ("original", "Original")],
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
            ),
            SettingField(
                key="bosses_required",
                label="Bosses Required:",
                kind="int",
                default=7,
                min_val=0,
                max_val=11,
            ),
            SettingField(key="level_shuffle", label="Shuffle Levels", kind="bool", default=False),
            SettingField(key="dragon_coin_checks", label="Dragon Coin Checks", kind="bool", default=False),
            SettingField(key="moon_checks", label="3-Up Moon Checks", kind="bool", default=False),
            SettingField(key="blocksanity", label="Blocksanity", kind="bool", default=False),
            SettingField(key="early_climb", label="Early Climb", kind="bool", default=False),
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
            SettingField(
                key="goal",
                label="Goal:",
                kind="choice",
                default="deathtoll",
                choices=[("deathtoll", "Defeat Deathtoll"), ("emblem_hunt", "Emblem Hunt")],
            ),
            SettingField(
                key="act_progression",
                label="Act Progression:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("open", "Open")],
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
            ),
            SettingField(
                key="stones_count",
                label="Stones Required:",
                kind="int",
                default=6,
                min_val=0,
                max_val=6,
            ),
            SettingField(key="open_deathtoll", label="Open Deathtoll", kind="bool", default=False),
            SettingField(
                key="starting_sword",
                label="Starting Sword:",
                kind="choice",
                default="vanilla",
                choices=[
                    ("vanilla", "Vanilla (None)"),
                    ("randomized", "Randomized"),
                    ("psycho_sword", "Psycho Sword"),
                    ("critical_sword", "Critical Sword"),
                    ("lucky_blade", "Lucky Blade"),
                    ("zantetsu_sword", "Zantetsu Sword"),
                    ("spirit_sword", "Spirit Sword"),
                    ("recovery_sword", "Recovery Sword"),
                    ("soul_blade", "Soul Blade"),
                ],
            ),
            SettingField(
                key="magician_item",
                label="Magician Item:",
                kind="choice",
                default="random_spell",
                choices=[
                    ("random_spell", "Random Spell"),
                    ("vanilla", "Vanilla"),
                    ("totally_random", "Totally Random"),
                ],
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
            ),
            SettingField(
                key="difficulty",
                label="Difficulty:",
                kind="choice",
                default="norml",
                choices=[("norml", "Normal"), ("hardr", "Hard (HARDR)"), ("tufst", "Toughest (TUFST)")],
            ),
            SettingField(key="level_shuffle", label="Shuffle Levels", kind="bool", default=False),
            SettingField(key="kongsanity", label="Kongsanity (K-O-N-G Letters)", kind="bool", default=False),
            SettingField(
                key="krematoa_bonus_coin_cost",
                label="Krematoa Bonus Coin Cost:",
                kind="int",
                default=15,
                min_val=1,
                max_val=17,
            ),
            SettingField(
                key="number_of_banana_birds",
                label="Banana Birds:",
                kind="int",
                default=15,
                min_val=5,
                max_val=15,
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
            ),
            SettingField(
                key="brown_boxes",
                label="Brown Boxes:",
                kind="choice",
                default="include",
                choices=[("include", "Include"), ("shuffle", "Shuffle"), ("exclude", "Exclude")],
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
            ),
            SettingField(key="progressive_gear", label="Progressive Gear", kind="bool", default=False),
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
            ),
            SettingField(
                key="goal_speed",
                label="Goal Speed:",
                kind="choice",
                default="normal",
                choices=[("normal", "Normal"), ("fast", "Fast")],
            ),
            SettingField(
                key="heart_stars_required",
                label="Heart Stars Required (%):",
                kind="int",
                default=50,
                min_val=1,
                max_val=100,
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
            ),
            SettingField(key="open_world", label="Open World", kind="bool", default=True),
            SettingField(key="strict_bosses", label="Strict Bosses", kind="bool", default=True),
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
            ),
            SettingField(
                key="blue_chest_count",
                label="Blue Chest Count:",
                kind="int",
                default=25,
                min_val=10,
                max_val=100,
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
            ),
            SettingField(
                key="enemy_floor_numbers",
                label="Enemy Floor Scaling:",
                kind="choice",
                default="vanilla",
                choices=[("vanilla", "Vanilla"), ("shuffle", "Shuffle"), ("randomize", "Randomize")],
            ),
            SettingField(
                key="iris_floor_chance",
                label="Iris Treasure Floor Chance:",
                kind="int",
                default=5,
                min_val=5,
                max_val=255,
            ),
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
            ),
            SettingField(
                key="energy_core",
                label="Energy Core:",
                kind="choice",
                default="shuffle",
                choices=[("vanilla", "Vanilla"), ("shuffle", "Shuffle"), ("fragments", "Fragments")],
            ),
            SettingField(
                key="required_fragments",
                label="Required Fragments:",
                kind="int",
                default=10,
                min_val=1,
                max_val=99,
            ),
            SettingField(
                key="money_modifier",
                label="Money Modifier (%):",
                kind="int",
                default=200,
                min_val=1,
                max_val=2500,
            ),
            SettingField(
                key="exp_modifier",
                label="EXP Modifier (%):",
                kind="int",
                default=200,
                min_val=1,
                max_val=2500,
            ),
            SettingField(
                key="sequence_breaks",
                label="Sequence Breaks:",
                kind="choice",
                default="off",
                choices=[("off", "Off"), ("on", "On"), ("logic", "In Logic")],
            ),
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
            ),
            SettingField(
                key="stage_logic",
                label="Stage Logic:",
                kind="choice",
                default="strict",
                choices=[("strict", "Strict"), ("loose", "Loose"), ("expert", "Expert")],
            ),
            SettingField(
                key="luigi_pieces_required",
                label="Luigi Pieces Required:",
                kind="int",
                default=25,
                min_val=1,
                max_val=100,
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
            ),
            SettingField(key="extras_enabled", label="Include Extra Stages", kind="bool", default=False),
        ],
    ),
}


def get_roller_spec(game_id: str) -> GameRollerSpec | None:
    return ROLLER_SPECS.get(game_id)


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

    # Check host.yaml for an absolute or AP-relative rom_file path
    if req.host_yaml_section and AP_HOST_YAML.is_file():
        try:
            text = AP_HOST_YAML.read_text(encoding="utf-8")
            m = re.search(
                rf"^{re.escape(req.host_yaml_section)}:\s*\n(?:[ \t]+.*\n)*?[ \t]+rom_file:\s*\"?([^\"\n]+)\"?",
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
    mode = str(settings_values.get("mode", "open"))
    goal = str(settings_values.get("goal", "ganon"))
    dungeon_items = str(settings_values.get("dungeon_items", "full"))
    tower_open = str(settings_values.get("tower_open", 3))
    ganon_open = str(settings_values.get("ganon_open", 7))
    weapons = str(settings_values.get("weapons", "randomized"))
    sprite = str(settings_values.get("sprite", "Celes") or "Celes").strip()
    quickswap = bool(settings_values.get("quickswap", True))
    msu1_resume = bool(settings_values.get("msu1_resume", True))

    if starting_boots:
        payload = copy.deepcopy(BASE_CUSTOMIZER_PAYLOAD)
        payload["glitches"] = "none"
        payload["item_placement"] = "advanced"
        payload["dungeon_items"] = dungeon_items
        payload["accessibility"] = "items"
        payload["goal"] = goal
        payload["crystals"]["tower"] = tower_open
        payload["crystals"]["ganon"] = ganon_open
        payload["mode"] = mode
        payload["weapons"] = weapons
        payload["hints"] = "on"
        payload["spoilers"] = "on"
        payload["tournament"] = False
        if "PegasusBoots" not in payload["eq"]:
            payload["eq"].append("PegasusBoots")
        if "PegasusBoots" in payload["custom"]["item"]["count"]:
            payload["custom"]["item"]["count"]["PegasusBoots"] = 0
        endpoint = "/api/customizer"
    else:
        payload = {
            "glitches": "none",
            "item_placement": "advanced",
            "dungeon_items": dungeon_items,
            "accessibility": "items",
            "goal": goal,
            "crystals": {"ganon": ganon_open, "tower": tower_open},
            "mode": mode,
            "entrances": "none",
            "hints": "on",
            "weapons": weapons,
            "item": {"pool": "normal", "functionality": "normal"},
            "tournament": False,
            "spoilers": "on",
            "lang": "en",
            "enemizer": {
                "boss_shuffle": "none",
                "enemy_shuffle": "none",
                "enemy_damage": "default",
                "enemy_health": "default",
            },
        }
        endpoint = "/api/randomizer"

    output_dir.mkdir(parents=True, exist_ok=True)
    game = await pyz3r.ALTTPR.generate(settings=payload, endpoint=endpoint)

    today = datetime.date.today().strftime("%Y-%m-%d")
    if not file_tag:
        parts = [mode.title(), dungeon_items.title() if dungeon_items != "full" else "Keysanity"]
        if starting_boots:
            parts.append("Boots")
        if quickswap:
            parts.append("Quickswap")
        file_tag = " - ".join(parts)
    filename = f"{today} - {file_tag} ({game.hash}).sfc"
    out_path = output_dir / filename

    await game.create_patched_game(
        input_filename=base_rom,
        output_filename=str(out_path),
        heartspeed="half",
        heartcolor="red",
        quickswap=quickswap,
        menu_speed="normal",
        spritename=sprite,
        music=True,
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

    seed = await pyz3r.SuperMetroidVaria.create(
        skills_preset=skills,
        settings_preset=settings_preset,
        race=race,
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

def _update_ap_host_yaml_rom(section: str, rom_path: str) -> None:
    """Update or insert `<section>:\n  rom_file: "<rom_path>"` in ~/.local/share/Archipelago/host.yaml."""
    if not section or not rom_path:
        return
    AP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    escaped = rom_path.replace("\\", "\\\\").replace('"', '\\"')
    if not AP_HOST_YAML.is_file():
        AP_HOST_YAML.write_text(f'{section}:\n  rom_file: "{escaped}"\n', encoding="utf-8")
        return

    lines = AP_HOST_YAML.read_text(encoding="utf-8").splitlines()
    in_sec = False
    sec_idx = -1
    updated = False
    for i, line in enumerate(lines):
        if re.match(r"^[A-Za-z0-9_]+:\s*$", line):
            if in_sec and not updated:
                lines.insert(i, f'  rom_file: "{escaped}"')
                updated = True
                break
            in_sec = line.strip() == f"{section}:"
            if in_sec:
                sec_idx = i
        elif in_sec and re.match(r"^[ \t]+rom_file:", line):
            lines[i] = f'  rom_file: "{escaped}"'
            updated = True
            break

    if not updated:
        if sec_idx >= 0:
            lines.insert(sec_idx + 1, f'  rom_file: "{escaped}"')
        else:
            lines.append("")
            lines.append(f"{section}:")
            lines.append(f'  rom_file: "{escaped}"')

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
        raise FileNotFoundError("Archipelago AppImage not found in ~/Applications/ or ~/Games/.")

    for req in spec.rom_requirements:
        rp = base_roms.get(req.key, "").strip()
        if not rp or not os.path.isfile(rp):
            raise FileNotFoundError(f"Required base ROM missing ({req.label.rstrip(':')}): {rp or '(not set)'}")
        if req.host_yaml_section:
            _update_ap_host_yaml_rom(req.host_yaml_section, rp)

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

        # 1. Generate seed
        gen = subprocess.run(
            [
                str(ap_bin),
                "Generate",
                "--",
                "--player_files_path",
                str(players_dir),
                "--outputpath",
                str(out_zip_dir),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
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

        # Find the .ap* patch file (exclude .archipelago and .txt)
        patch_files = [
            p
            for p in extract_dir.iterdir()
            if p.is_file() and p.suffix.lower().startswith(".ap") and p.suffix.lower() != ".archipelago"
        ]
        if not patch_files:
            raise RuntimeError("Archipelago generated a seed zip, but no .ap* ROM patch file was found inside.")
        patch_file = patch_files[0]

        # 2. Patch ROM using Archipelago SNI Client in --nogui mode, stopping right after ROM is written
        # Prepend a no-op xdg-open shim on PATH so Archipelago doesn't try to auto-launch the temp .sfc
        # via KDE's kio-client right as we clean up the temp folder.
        noop_bin = tmp / "noop_bin"
        noop_bin.mkdir(exist_ok=True)
        for cmd_name in ("xdg-open", "kde-open", "kde-open5", "kioclient", "kioclient5", "kioclient6"):
            shim = noop_bin / cmd_name
            shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(shim, 0o755)
        patch_env = dict(env)
        patch_env["PATH"] = f"{noop_bin}:{env.get('PATH', '')}"

        proc = subprocess.Popen(
            [str(ap_bin), "SNI Client", "--", "--nogui", str(patch_file)],
            env=patch_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        patched_rom_path: Path | None = None
        captured_lines: list[str] = []
        deadline = time.monotonic() + 45.0
        try:
            assert proc.stdout is not None
            while time.monotonic() < deadline:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)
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
                # Check if an .sfc/.smc appeared in extract_dir
                sfcs = list(extract_dir.glob("*.sfc")) + list(extract_dir.glob("*.smc"))
                if sfcs and sfcs[0].stat().st_size > 100000:
                    patched_rom_path = sfcs[0]
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

        if patched_rom_path is None:
            sfcs = list(extract_dir.glob("*.sfc")) + list(extract_dir.glob("*.smc"))
            if sfcs:
                patched_rom_path = sfcs[0]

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
        filename = f"{today} - {safe_title} AP ({short_seed}).sfc"
        final_path = output_dir / filename
        shutil.copy2(patched_rom_path, final_path)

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
    dest_dir = output_dir or (APP_DIR / spec.title)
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
