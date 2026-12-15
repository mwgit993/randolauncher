#!/usr/bin/env python3
"""Visual SNES Randomizer Game Catalog with Boxart Grid & Auto-PopTracker Installer."""

import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from seed_roller import can_roll_game

SCRIPT_DIR = Path(__file__).resolve().parent
APP_DIR = (
    SCRIPT_DIR.parent
    if SCRIPT_DIR.name == "snes-randomizer-launcher" and (SCRIPT_DIR.parent / "A Link to the Past").is_dir()
    else SCRIPT_DIR
)
PREFS_PATH = APP_DIR / "launcher-prefs.json"
BOXART_DIR = SCRIPT_DIR / "assets" / "boxart"


def load_favorite_ids() -> set[str]:
    if PREFS_PATH.is_file():
        try:
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8-sig"))
            favs = data.get("favorite_games", [])
            if isinstance(favs, list):
                return {str(x) for x in favs}
        except Exception:
            pass
    return set()


def save_favorite_ids(favs: set[str]) -> None:
    data = {}
    if PREFS_PATH.is_file():
        try:
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    data["favorite_games"] = sorted(favs)
    PREFS_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
if os.name == "nt":
    POPTRACKER_BIN = APP_DIR / "tools" / "poptracker" / "poptracker.exe"
    POPTRACKER_PACKS_DIR = APP_DIR / "tools" / "poptracker" / "packs"
else:
    POPTRACKER_BIN = APP_DIR / "bin" / "PopTracker.AppImage"
    POPTRACKER_PACKS_DIR = Path.home() / "PopTracker" / "packs"

LIBRETRO_BOXART_BASE = (
    "https://raw.githubusercontent.com/libretro-thumbnails/"
    "Nintendo_-_Super_Nintendo_Entertainment_System/master/Named_Boxarts/"
)

CONSOLE_FILTERS = ["All", "SNES", "N64", "GBA", "NES", "GB/GBC", "Genesis", "PS1", "PC"]

CONSOLE_META: dict[str, dict] = {
    "SNES": {
        "repo": "Nintendo_-_Super_Nintendo_Entertainment_System",
        "core": "bsnes_mercury_balanced_libretro.so",
        "exts": (".sfc", ".smc"),
    },
    "N64": {
        "repo": "Nintendo_-_Nintendo_64",
        "core": "mupen64plus_next_libretro.so",
        "exts": (".z64", ".n64", ".v64"),
    },
    "GBA": {
        "repo": "Nintendo_-_Game_Boy_Advance",
        "core": "mgba_libretro.so",
        "exts": (".gba",),
    },
    "NES": {
        "repo": "Nintendo_-_Nintendo_Entertainment_System",
        "core": "mesen_libretro.so",
        "exts": (".nes",),
    },
    "GB/GBC": {
        "repo": "Nintendo_-_Game_Boy_Color",
        "core": "gambatte_libretro.so",
        "exts": (".gbc", ".gb"),
    },
    "Genesis": {
        "repo": "Sega_-_Mega_Drive_-_Genesis",
        "core": "genesis_plus_gx_libretro.so",
        "exts": (".md", ".gen", ".bin"),
    },
    "PS1": {
        "repo": "Sony_-_PlayStation",
        "core": "swanstation_libretro.so",
        "exts": (".chd", ".cue", ".bin", ".iso", ".pbp"),
    },
    "PC": {
        "repo": "",
        "core": "",
        "exts": (),
    },
}


@dataclass
class SnesRandoGame:
    id: str
    title: str
    category: str
    tagline: str
    web_url: str
    web_label: str
    boxart_name: str  # Exact Libretro Named_Boxarts filename (without .png)
    accent: str
    console: str = "SNES"
    libretro_repo: str = ""
    has_builtin_roller: bool = False
    supports_msu1: bool = True
    steam_appid: str = ""             # Steam AppID for PC/Steam games (e.g. "504230" for Celeste)
    overlay_tracker_left: bool = False  # Float translucent PopTracker on left edge over fullscreen game
    pack_keywords: tuple[str, ...] = ()
    poptracker_uid: str = ""          # Official PopTracker --install-pack UID
    github_pack_repo: str = ""        # Fallback GitHub owner/repo for latest .zip release
    pack_browse_url: str = ""         # Fallback web page if no direct auto-download


def libretro_boxart_url(game: SnesRandoGame) -> str:
    repo = game.libretro_repo or CONSOLE_META.get(game.console, CONSOLE_META["SNES"])["repo"]
    return f"https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/Named_Boxarts/" + urllib.parse.quote(f"{game.boxart_name}.png")


def rom_exts_for_game(game: SnesRandoGame | None) -> tuple[str, ...]:
    if not game:
        return (".sfc", ".smc", ".nes", ".gb", ".gbc", ".gba", ".z64", ".n64", ".v64", ".md", ".gen", ".chd", ".cue", ".iso", ".pbp")
    return CONSOLE_META.get(game.console, CONSOLE_META["SNES"])["exts"]


def default_core_for_game(game: SnesRandoGame | None) -> str:
    if not game:
        return "bsnes_mercury_balanced_libretro.so"
    return CONSOLE_META.get(game.console, CONSOLE_META["SNES"])["core"]


SNES_CATALOG: list[SnesRandoGame] = [
    SnesRandoGame(
        id="celeste",
        title="Celeste",
        category="Celeste",
        tagline="Open World Archipelago randomizer — climb Mount Celeste in any order! (Steam + Everest)",
        web_url="https://archipelago.gg/games/Celeste%20(Open%20World)/info/en",
        web_label="Open Celeste AP Guide",
        boxart_name="Celeste",
        accent="#F472B6",
        console="PC",
        supports_msu1=False,
        steam_appid="504230",
        overlay_tracker_left=True,
        pack_keywords=("celeste", "celeste_poptracker", "celeste_ow"),
        poptracker_uid="celeste_poptracker",
        github_pack_repo="Zeeveez/CelesteOpenWorldPoptracker",
    ),
    SnesRandoGame(
        id="alttp",
        title="The Legend of Zelda: A Link to the Past",
        category="A Link to the Past",
        tagline="The classic Zelda rando — built-in 1-click seed roller!",
        web_url="https://alttpr.com/en/start",
        web_label="Open alttpr.com",
        boxart_name="Legend of Zelda, The - A Link to the Past (USA)",
        accent="#4ADE80",
        has_builtin_roller=True,
        pack_keywords=("alttp", "ap_alltp", "link to the past"),
        poptracker_uid="ap_alltp",
        github_pack_repo="StripesOO7/alttp-ap-poptracker-pack",
    ),
    SnesRandoGame(
        id="super_metroid",
        title="Super Metroid",
        category="Super Metroid",
        tagline="VARIA & Map Randomizer — explore Zebes in any order.",
        web_url="https://randommetroidsolver.pythonanywhere.com/randomizer",
        web_label="Open VARIA Randomizer",
        boxart_name="Super Metroid (Japan, USA) (En,Ja)",
        accent="#F97316",
        pack_keywords=("super metroid", "smrando", "sm_ap", "varia"),
        poptracker_uid="smrando_ap_cyb3r",
        github_pack_repo="Cyb3RGER/sm_ap_tracker",
    ),
    SnesRandoGame(
        id="smz3",
        title="Super Metroid + A Link to the Past",
        category="SMZ3",
        tagline="Super Metroid + A Link to the Past linked in one world!",
        web_url="https://samus.link",
        web_label="Open samus.link",
        boxart_name="Super Metroid (USA, Europe)",
        accent="#A78BFA",
        pack_keywords=("smz3", "combo"),
        pack_browse_url="https://github.com/search?q=smz3+poptracker&type=repositories",
    ),
    SnesRandoGame(
        id="smw",
        title="Super Mario World",
        category="Super Mario World",
        tagline="Randomized exits, switches, and abilities across Dinosaur Land.",
        web_url="https://archipelago.gg/games/Super%20Mario%20World/info/en",
        web_label="Open SMW Archipelago",
        boxart_name="Super Mario World (USA)",
        accent="#FACC15",
        pack_keywords=("mario world", "smw"),
        poptracker_uid="super_mario_world_randomizer_porygone",
    ),
    SnesRandoGame(
        id="smrpg",
        title="Super Mario RPG: Legend of the Seven Stars",
        category="Super Mario RPG",
        tagline="Shuffled Star Pieces, bosses, spells, and party members.",
        web_url="https://randomizer.smrpgspeedruns.com",
        web_label="Open SMRPG Randomizer",
        boxart_name="Super Mario RPG - Legend of the Seven Stars (USA)",
        accent="#38BDF8",
        pack_keywords=("mario rpg", "smrpg"),
        github_pack_repo="seto10987/SMRPG-AP-Tracker",
    ),
    SnesRandoGame(
        id="chrono_trigger",
        title="Chrono Trigger",
        category="Other SNES",
        tagline="Open-world time travel with randomized characters & key items.",
        web_url="https://ctjot.com",
        web_label="Open ctjot.com",
        boxart_name="Chrono Trigger (USA)",
        accent="#60A5FA",
        pack_keywords=("chrono", "ctjot"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=chrono+trigger",
    ),
    SnesRandoGame(
        id="ff6",
        title="Final Fantasy VI",
        category="Other SNES",
        tagline="Open-world FF6 — recruit heroes & espers to take on Kefka.",
        web_url="https://ff6worldscollide.com",
        web_label="Open ff6worldscollide.com",
        boxart_name="Final Fantasy III (USA)",
        accent="#C084FC",
        pack_keywords=("ff6", "worlds collide", "final fantasy"),
        github_pack_repo="Llisandur/FF6-Worlds-Collide-PopTracker-pack",
    ),
    SnesRandoGame(
        id="soul_blazer",
        title="Soul Blazer",
        category="Soul Blazer",
        tagline="Action-RPG lair & soul randomizer with full map auto-tracking.",
        web_url="https://github.com/Orphis/SoulBlazerRandomizer/releases",
        web_label="Open Soul Blazer Rando",
        boxart_name="Soul Blazer (USA)",
        accent="#F472B6",
        supports_msu1=False,
        pack_keywords=("soul blazer", "soulblazer"),
        poptracker_uid="soulblazer-wolfman",
    ),
    SnesRandoGame(
        id="iogr",
        title="Illusion of Gaia",
        category="Illusion of Gaia",
        tagline="Shuffled Red Jewels, dark spaces, and abilities across the globe.",
        web_url="https://iogr.net",
        web_label="Open iogr.net",
        boxart_name="Illusion of Gaia (USA)",
        accent="#2DD4BF",
        supports_msu1=False,
        pack_keywords=("illusion of gaia", "iogr", "gaia"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=illusion+of+gaia",
    ),
    SnesRandoGame(
        id="som",
        title="Secret of Mana",
        category="Secret of Mana",
        tagline="Open-world Mana Seeds, weapons, and magic spirits randomized.",
        web_url="https://secretofmana.randomizer.app",
        web_label="Open Secret of Mana Rando",
        boxart_name="Secret of Mana (USA)",
        accent="#34D399",
        pack_keywords=("secret of mana", "som_open"),
        poptracker_uid="som_open_mode_map",
    ),
    SnesRandoGame(
        id="earthbound",
        title="EarthBound",
        category="Other SNES",
        tagline="Quirky RPG randomizer with shuffled sanctuaries & key items.",
        web_url="https://archipelago.gg/games/EarthBound/info/en",
        web_label="Open EarthBound AP",
        boxart_name="EarthBound (USA)",
        accent="#FB7185",
        pack_keywords=("earthbound", "ebpoptracker"),
        github_pack_repo="PinkSwitch/earthbound_poptracker",
    ),
    SnesRandoGame(
        id="mmx",
        title="Mega Man X",
        category="Mega Man X",
        tagline="Shuffled Maverick weapons, armor capsules, and Heart Tanks.",
        web_url="https://archipelago.gg/games/Mega%20Man%20X/info/en",
        web_label="Open Mega Man X AP",
        boxart_name="Mega Man X (USA)",
        accent="#3B82F6",
        pack_keywords=("mega man x", "megamanx-", "mmx1", "mmx_"),
        github_pack_repo="BrianCumminger/megamanx-ap-poptracker",
    ),
    SnesRandoGame(
        id="mmx2",
        title="Mega Man X2",
        category="Mega Man X",
        tagline="X-Hunters, Zero parts, and armor upgrades randomized across stages.",
        web_url="https://archipelago.gg/games/Mega%20Man%20X2/info/en",
        web_label="Open Mega Man X2 AP",
        boxart_name="Mega Man X2 (USA)",
        accent="#2563EB",
        pack_keywords=("mega man x2", "megamanx2", "mmx2"),
        github_pack_repo="BrianCumminger/megamanx2-ap-poptracker",
    ),
    SnesRandoGame(
        id="mmx3",
        title="Mega Man X3",
        category="Mega Man X",
        tagline="Ride Armors, Hyper Chips, and Maverick stages shuffled in AP.",
        web_url="https://archipelago.gg/games/Mega%20Man%20X3/info/en",
        web_label="Open Mega Man X3 AP",
        boxart_name="Mega Man X3 (USA)",
        accent="#60A5FA",
        pack_keywords=("mega man x3", "megamanx3", "mmx3"),
        github_pack_repo="BrianCumminger/megamanx3-ap-poptracker",
    ),
    SnesRandoGame(
        id="ff4fe",
        title="Final Fantasy IV",
        category="Other SNES",
        tagline="Open-world FF4 — find key items, party members, and beat Zeromus.",
        web_url="https://ff4fe.com",
        web_label="Open ff4fe.com",
        boxart_name="Final Fantasy II (USA)",
        accent="#818CF8",
        pack_keywords=("ff4", "free enterprise", "ff4fe"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=ff4fe",
    ),
    SnesRandoGame(
        id="ffmq",
        title="Final Fantasy Mystic Quest",
        category="Other SNES",
        tagline="Fast, approachable RPG randomizer with shuffled Focus Towers & gear.",
        web_url="https://ffmqrando.net",
        web_label="Open ffmqrando.net",
        boxart_name="Final Fantasy - Mystic Quest (USA)",
        accent="#A3E635",
        supports_msu1=False,
        pack_keywords=("mystic quest", "ffmq"),
        github_pack_repo="D-Skye/ffmq-ap-poptracker",
    ),
    SnesRandoGame(
        id="dkc1",
        title="Donkey Kong Country",
        category="Donkey Kong Country",
        tagline="Shuffled Kong buddies, animal crates, and levels across DK Island.",
        web_url="https://archipelago.gg/games",
        web_label="Open Archipelago Games",
        boxart_name="Donkey Kong Country (USA)",
        accent="#EAB308",
        pack_keywords=("dkc1", "donkey kong country ("),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=donkey+kong+country",
    ),
    SnesRandoGame(
        id="dkc2",
        title="Donkey Kong Country 2: Diddy's Kong Quest",
        category="Donkey Kong Country",
        tagline="Randomized Kremkoins, DK Coins, and Crocodile Isle stages.",
        web_url="https://archipelago.gg/games",
        web_label="Open Archipelago Games",
        boxart_name="Donkey Kong Country 2 - Diddy's Kong Quest (USA) (En,Fr)",
        accent="#F97316",
        pack_keywords=("dkc2", "diddy"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=dkc2",
    ),
    SnesRandoGame(
        id="dkc3",
        title="Donkey Kong Country 3: Dixie Kong's Double Trouble!",
        category="Donkey Kong Country",
        tagline="Shuffled Bonus Coins, Banana Birds, and boss worlds in Archipelago.",
        web_url="https://archipelago.gg/games/Donkey%20Kong%20Country%203/info/en",
        web_label="Open DKC3 Archipelago",
        boxart_name="Donkey Kong Country 3 - Dixie Kong's Double Trouble! (USA) (En,Fr)",
        accent="#F59E0B",
        pack_keywords=("donkey kong country 3", "dkc3"),
        github_pack_repo="PoryGone/DKC3_AP_Tracker",
    ),
    SnesRandoGame(
        id="yoshis_island",
        title="Super Mario World 2: Yoshi's Island",
        category="Super Mario World",
        tagline="Randomized stages, castles, and collectibles across all 6 worlds.",
        web_url="https://archipelago.gg/games/Yoshi's%20Island/info/en",
        web_label="Open Yoshi's Island AP",
        boxart_name="Super Mario World 2 - Yoshi's Island (USA)",
        accent="#4ADE80",
        pack_keywords=("yoshi",),
        github_pack_repo="Radagast81/yoshis-island-tracker",
    ),
    SnesRandoGame(
        id="lufia2",
        title="Lufia II: Rise of the Sinistrals",
        category="Other SNES",
        tagline="Endless 99-floor roguelike dungeon randomizer with Iris Treasures.",
        web_url="https://archipelago.gg/games/Lufia%20II%20Ancient%20Cave/info/en",
        web_label="Open Lufia II AP",
        boxart_name="Lufia II - Rise of the Sinistrals (USA)",
        accent="#38BDF8",
        supports_msu1=False,
        pack_keywords=("lufia", "ancient cave"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=lufia",
    ),
    SnesRandoGame(
        id="evermore",
        title="Secret of Evermore",
        category="Secret of Mana",
        tagline="Evermizer — randomized Alchemy formulas, bosses, and call beads.",
        web_url="https://evermizer.com",
        web_label="Open evermizer.com",
        boxart_name="Secret of Evermore (USA)",
        accent="#FB923C",
        supports_msu1=False,
        pack_keywords=("evermore", "evermizer"),
        poptracker_uid="evermizer",
    ),
    SnesRandoGame(
        id="kss",
        title="Kirby Super Star",
        category="Other SNES",
        tagline="Shuffled Copy Abilities, Treasures, and sub-games across Dream Land.",
        web_url="https://archipelago.gg/games",
        web_label="Open Archipelago Games",
        boxart_name="Kirby Super Star (USA)",
        accent="#F472B6",
        pack_keywords=("kirby super star", "kss"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=kirby+super+star",
    ),
    SnesRandoGame(
        id="kdl3",
        title="Kirby's Dream Land 3",
        category="Other SNES",
        tagline="Official Archipelago rando — Heart Stars, animal friends & stages.",
        web_url="https://archipelago.gg/games/Kirby's%20Dream%20Land%203/info/en",
        web_label="Open Kirby DL3 AP",
        boxart_name="Kirby's Dream Land 3 (USA)",
        accent="#EC4899",
        supports_msu1=False,
        pack_keywords=("dream land 3", "kirbydl3", "kdl3"),
        github_pack_repo="ZobeePlays/KirbyDL3-Archipelago-Tracker",
    ),
    # --- N64 ---
    SnesRandoGame(
        id="sm64",
        title="Super Mario 64",
        category="Super Mario 64",
        tagline="Randomized Power Stars, caps, cannons, and castle doors.",
        web_url="https://archipelago.gg/games/Super%20Mario%2064/info/en",
        web_label="Open SM64 Archipelago",
        boxart_name="Super Mario 64 (USA)",
        accent="#EF4444",
        console="N64",
        supports_msu1=False,
        pack_keywords=("super mario 64", "sm64"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=super+mario+64",
    ),
    SnesRandoGame(
        id="paper_mario",
        title="Paper Mario",
        category="Paper Mario",
        tagline="Shuffled Star Spirits, partners, badges, and key items across Mushroom Kingdom.",
        web_url="https://pm64randomizer.com",
        web_label="Open pm64randomizer.com",
        boxart_name="Paper Mario (USA)",
        accent="#F97316",
        console="N64",
        supports_msu1=False,
        pack_keywords=("paper mario", "pm64"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=paper+mario",
    ),
    SnesRandoGame(
        id="banjo_kazooie",
        title="Banjo-Kazooie",
        category="Banjo-Kazooie",
        tagline="Randomized Jiggies, Notes, Mumbo tokens, and moves in Spiral Mountain.",
        web_url="https://archipelago.gg/games",
        web_label="Open Archipelago Games",
        boxart_name="Banjo-Kazooie (USA)",
        accent="#FACC15",
        console="N64",
        supports_msu1=False,
        pack_keywords=("banjo", "kazooie"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=banjo+kazooie",
    ),
    # --- GBA ---
    SnesRandoGame(
        id="pokemon_emerald",
        title="Pokémon Emerald",
        category="Pokémon Emerald",
        tagline="Massive Archipelago & standalone rando — gyms, HMs, and wild encounters.",
        web_url="https://archipelago.gg/games/Pokemon%20Emerald/info/en",
        web_label="Open Pokémon Emerald AP",
        boxart_name="Pokemon - Emerald Version (USA, Europe)",
        accent="#10B981",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("emerald", "pokeemerald"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=pokemon+emerald",
    ),
    SnesRandoGame(
        id="minish_cap",
        title="The Legend of Zelda: The Minish Cap",
        category="The Minish Cap",
        tagline="Shuffled Elements, Kinstones, and dungeon items across Hyrule.",
        web_url="https://tmcr.app",
        web_label="Open Minish Cap Rando",
        boxart_name="Legend of Zelda, The - The Minish Cap (USA)",
        accent="#4ADE80",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("minish cap", "tmc"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=minish+cap",
    ),
    SnesRandoGame(
        id="metroid_zm",
        title="Metroid: Zero Mission",
        category="Metroid Zero Mission",
        tagline="Fast-paced GBA Metroid item & area randomizer.",
        web_url="https://archipelago.gg/games",
        web_label="Open Zero Mission AP",
        boxart_name="Metroid - Zero Mission (USA)",
        accent="#FB923C",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("zero mission", "mzm"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=zero+mission",
    ),
    SnesRandoGame(
        id="metroid_fusion",
        title="Metroid Fusion",
        category="Metroid Fusion",
        tagline="Open-sector BSL Station randomizer with shuffled beam & suit upgrades.",
        web_url="https://archipelago.gg/games",
        web_label="Open Metroid Fusion AP",
        boxart_name="Metroid Fusion (USA)",
        accent="#38BDF8",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("metroid fusion", "mars"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=metroid+fusion",
    ),
    SnesRandoGame(
        id="aria_of_sorrow",
        title="Castlevania: Aria of Sorrow",
        category="Aria of Sorrow",
        tagline="Shuffled Tactical Souls, weapons, and boss relics across Dracula's Castle.",
        web_url="https://aosrando.surge.sh",
        web_label="Open Aria of Sorrow Rando",
        boxart_name="Castlevania - Aria of Sorrow (USA)",
        accent="#A855F7",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("aria of sorrow", "aos"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=aria+of+sorrow",
    ),
    SnesRandoGame(
        id="mlss",
        title="Mario & Luigi: Superstar Saga",
        category="Superstar Saga",
        tagline="Randomized Beanstar pieces, Bros. Moves, and Beanbean Kingdom treasures.",
        web_url="https://archipelago.gg/games/Mario%20&%20Luigi%20Superstar%20Saga/info/en",
        web_label="Open Superstar Saga AP",
        boxart_name="Mario _ Luigi - Superstar Saga (USA)",
        accent="#22C55E",
        console="GBA",
        supports_msu1=False,
        pack_keywords=("superstar saga", "mlss"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=superstar+saga",
    ),
    # --- NES ---
    SnesRandoGame(
        id="zelda_nes",
        title="The Legend of Zelda",
        category="Zelda 1 (NES)",
        tagline="The original 8-bit Zelda randomizer — overworld & 9 dungeons shuffled.",
        web_url="https://archipelago.gg/games/The%20Legend%20of%20Zelda/info/en",
        web_label="Open Zelda 1 AP",
        boxart_name="Legend of Zelda, The (USA)",
        accent="#EAB308",
        console="NES",
        supports_msu1=False,
        pack_keywords=("zelda 1", "z1r", "the legend of zelda"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=zelda+1",
    ),
    SnesRandoGame(
        id="ff1_nes",
        title="Final Fantasy",
        category="Final Fantasy (NES)",
        tagline="Classic 4-Light-Warriors randomizer — shuffled key items, shops, and orbs.",
        web_url="https://finalfantasyrandomizer.com",
        web_label="Open finalfantasyrandomizer.com",
        boxart_name="Final Fantasy (USA)",
        accent="#60A5FA",
        console="NES",
        supports_msu1=False,
        pack_keywords=("final fantasy 1", "ff1", "ffr"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=final+fantasy+randomizer",
    ),
    SnesRandoGame(
        id="smb3",
        title="Super Mario Bros. 3",
        category="Super Mario Bros. 3",
        tagline="Shuffled stages, world maps, power-ups, and fortress keys.",
        web_url="https://archipelago.gg/games",
        web_label="Open SMB3 Archipelago",
        boxart_name="Super Mario Bros. 3 (USA)",
        accent="#F59E0B",
        console="NES",
        supports_msu1=False,
        pack_keywords=("smb3", "mario bros. 3", "mario bros 3"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=smb3",
    ),
    SnesRandoGame(
        id="mm2_nes",
        title="Mega Man 2",
        category="Mega Man 2",
        tagline="Randomized Robot Master weapons, items 1-3, and Wily Fortress stages.",
        web_url="https://archipelago.gg/games/Mega%20Man%202/info/en",
        web_label="Open Mega Man 2 AP",
        boxart_name="Mega Man 2 (USA)",
        accent="#3B82F6",
        console="NES",
        supports_msu1=False,
        pack_keywords=("mega man 2", "mm2"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=mega+man+2",
    ),
    # --- GB / GBC ---
    SnesRandoGame(
        id="ladx",
        title="The Legend of Zelda: Link's Awakening DX",
        category="Link's Awakening DX",
        tagline="Shuffled Instruments of the Sirens, dungeon keys, and Koholint treasures.",
        web_url="https://ladxr.daid.eu",
        web_label="Open ladxr.daid.eu",
        boxart_name="Legend of Zelda, The - Link's Awakening DX (USA, Europe) (SGB Enhanced) (GB Compatible)",
        accent="#34D399",
        console="GB/GBC",
        supports_msu1=False,
        pack_keywords=("awakening", "ladx"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=links+awakening",
    ),
    SnesRandoGame(
        id="pokemon_crystal",
        title="Pokémon Crystal",
        category="Pokémon Crystal",
        tagline="Johto & Kanto randomized — badges, HMs, trainers, and Pokégear cards.",
        web_url="https://archipelago.gg/games",
        web_label="Open Pokémon Crystal AP",
        boxart_name="Pokemon - Crystal Version (USA)",
        accent="#38BDF8",
        console="GB/GBC",
        supports_msu1=False,
        pack_keywords=("crystal", "pokecrystal"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=pokemon+crystal",
    ),
    # --- Genesis ---
    SnesRandoGame(
        id="sonic1",
        title="Sonic the Hedgehog",
        category="Sonic the Hedgehog",
        tagline="Shuffled Chaos Emeralds, zones, and acts across South Island.",
        web_url="https://archipelago.gg/games",
        web_label="Open Archipelago Games",
        boxart_name="Sonic The Hedgehog (USA, Europe)",
        accent="#2563EB",
        console="Genesis",
        supports_msu1=False,
        pack_keywords=("sonic 1", "sonic the hedgehog"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=sonic",
    ),
    SnesRandoGame(
        id="landstalker",
        title="Landstalker: The Treasures of King Nole",
        category="Landstalker",
        tagline="Randstalker — isometric Genesis action-RPG randomizer with Archipelago.",
        web_url="https://randstalker.com",
        web_label="Open randstalker.com",
        boxart_name="Landstalker (USA)",
        accent="#2DD4BF",
        console="Genesis",
        supports_msu1=False,
        pack_keywords=("landstalker", "randstalker"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=landstalker",
    ),
    # --- PS1 ---
    SnesRandoGame(
        id="sotn",
        title="Castlevania: Symphony of the Night",
        category="Symphony of the Night",
        tagline="Classic Metroidvania randomizer — shuffled relics, equipment, and bosses.",
        web_url="https://sotn.io",
        web_label="Open sotn.io",
        boxart_name="Castlevania - Symphony of the Night (USA)",
        accent="#C084FC",
        console="PS1",
        supports_msu1=False,
        pack_keywords=("symphony of the night", "sotn"),
        pack_browse_url="https://github.com/topics/poptracker-pack?q=symphony+of+the+night",
    ),
]


def has_pack_for_game(game: SnesRandoGame, installed_packs: list[dict]) -> bool:
    for p in installed_packs:
        hay = f"{p.get('uid', '')} {p.get('name', '')} {p.get('label', '')} {p.get('path', '')}".lower()
        if game.poptracker_uid and game.poptracker_uid.lower() in hay:
            return True
        if any(k in hay for k in game.pack_keywords):
            return True
    return False


def boxart_cache_path(game: SnesRandoGame) -> Path:
    return BOXART_DIR / f"{game.id}.png"


def make_fallback_boxart(game: SnesRandoGame, w: int = 210, h: int = 148) -> QPixmap:
    """Clean retro-SNES styled fallback art shown while boxart downloads or offline."""
    pix = QPixmap(w, h)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    grad = QLinearGradient(0, 0, w, h)
    grad.setColorAt(0.0, QColor("#1D2336"))
    grad.setColorAt(1.0, QColor("#0F1320"))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), 8, 8)
    p.fillPath(path, grad)

    accent = QColor(game.accent)
    p.fillRect(QRectF(0, 0, w, 5), accent)

    p.setPen(QColor("#F1F5F9"))
    f = QFont("Noto Sans", 12, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(QRectF(12, 22, w - 24, h - 44), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, game.title)

    p.setPen(QColor("#94A3B8"))
    f2 = QFont("Noto Sans", 8, QFont.Weight.Bold)
    p.setFont(f2)
    p.drawText(QRectF(12, h - 24, w - 24, 16), Qt.AlignmentFlag.AlignCenter, game.console.upper())
    p.end()
    return pix


class BoxartFetcher(QThread):
    """Downloads missing SNES boxart thumbnails in the background and caches them locally."""

    art_ready = Signal(str, str)  # game_id, local_path

    def __init__(self, games: list[SnesRandoGame]) -> None:
        super().__init__()
        self.games = games

    def run(self) -> None:
        BOXART_DIR.mkdir(parents=True, exist_ok=True)
        for g in self.games:
            if self.isInterruptionRequested():
                return
            dest = boxart_cache_path(g)
            if dest.is_file() and dest.stat().st_size > 1000:
                self.art_ready.emit(g.id, str(dest))
                continue
            if g.id == "smz3":
                # Composite half Super Metroid + half ALttP boxart
                sm_p = BOXART_DIR / "super_metroid.png"
                al_p = BOXART_DIR / "alttp.png"
                if sm_p.is_file() and al_p.is_file():
                    sm_img = QImage(str(sm_p))
                    al_img = QImage(str(al_p))
                    if not sm_img.isNull() and not al_img.isNull():
                        w, h = 408, 280
                        combo = QImage(w, h, QImage.Format.Format_ARGB32)
                        combo.fill(QColor("#0E1118"))
                        p = QPainter(combo)
                        p.drawImage(0, 0, sm_img.scaled(w // 2, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation), 0, 0, w // 2, h)
                        p.drawImage(w // 2, 0, al_img.scaled(w // 2, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation), 0, 0, w // 2, h)
                        p.setPen(QPen(QColor("#A78BFA"), 4))
                        p.drawLine(w // 2, 0, w // 2, h)
                        p.end()
                        combo.save(str(dest), "PNG")
                        self.art_ready.emit(g.id, str(dest))
                        continue
            url = libretro_boxart_url(g)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = resp.read()
                if len(data) > 1000:
                    dest.write_bytes(data)
                    self.art_ready.emit(g.id, str(dest))
            except Exception:
                continue


class PackInstallerWorker(QThread):
    """Installs a game's PopTracker pack via PopTracker CLI or verified GitHub releases/branches."""

    progress = Signal(int, str)  # pct (0..100, or -1 for indeterminate), status text
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, game: SnesRandoGame) -> None:
        super().__init__()
        self.game = game

    def _download_valid_pack_zip(self, url: str, dest: Path, label: str = "") -> bool:
        req = urllib.request.Request(url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
        tmp = dest.with_suffix(".zip.tmp")
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                total_hdr = resp.headers.get("Content-Length")
                total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
                downloaded = 0
                chunks: list[bytes] = []
                while True:
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = min(95, int((downloaded / total) * 95))
                        self.progress.emit(pct, f"Downloading {label or dest.name}... {pct}%")
                    else:
                        kb = downloaded // 1024
                        self.progress.emit(-1, f"Downloading {label or dest.name}... ({kb} KB)")
                data = b"".join(chunks)
            if len(data) < 2000:
                return False
            self.progress.emit(98, f"Verifying {label or dest.name}...")
            tmp.write_bytes(data)
            if not zipfile.is_zipfile(tmp):
                return False
            with zipfile.ZipFile(tmp, "r") as zf:
                names = [n.lower() for n in zf.namelist()]
                has_manifest = any(n == "manifest.json" or n.endswith("/manifest.json") for n in names)
                if not has_manifest:
                    return False
            os.replace(tmp, dest)
            self.progress.emit(100, f"Installed {dest.name}!")
            return True
        except Exception:
            return False
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _find_github_release_zips(self, repo: str) -> list[tuple[str, str]]:
        """Find release .zip URLs without hitting GitHub API rate limits (falls back to API)."""
        results: list[tuple[str, str]] = []
        # 1. HTML redirect from /releases/latest -> /releases/tag/<tag> -> /releases/expanded_assets/<tag>
        try:
            req = urllib.request.Request(
                f"https://github.com/{repo}/releases/latest",
                headers={"User-Agent": "SNES-Randomizer-Launcher"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                final_url = resp.geturl()
            if "/releases/tag/" in final_url:
                tag = final_url.split("/releases/tag/", 1)[1].split("?", 1)[0].strip("/")
                assets_url = f"https://github.com/{repo}/releases/expanded_assets/{tag}"
                req2 = urllib.request.Request(assets_url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
                with urllib.request.urlopen(req2, timeout=12) as resp2:
                    html = resp2.read().decode("utf-8", "replace")
                matches = re.findall(r'href="(/[^"]+/releases/download/[^"]+\.zip)"', html, flags=re.IGNORECASE)
                for m in matches:
                    full = "https://github.com" + m
                    fname = urllib.parse.unquote(m.rsplit("/", 1)[-1])
                    results.append((full, fname))
        except Exception:
            pass

        if results:
            return results

        # 2. GitHub API fallback
        try:
            api_url = f"https://api.github.com/repos/{repo}/releases/latest"
            req = urllib.request.Request(api_url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                rel = json.loads(resp.read().decode("utf-8"))
            for a in rel.get("assets", []):
                name = str(a.get("name", ""))
                if name.lower().endswith(".zip") and a.get("browser_download_url"):
                    results.append((a["browser_download_url"], name))
        except Exception:
            pass

        return results

    def run(self) -> None:
        # 1. Try PopTracker's official built-in --install-pack CLI first
        if self.game.poptracker_uid and POPTRACKER_BIN.is_file():
            self.progress.emit(15, f"Installing {self.game.title} via PopTracker...")
            try:
                env = os.environ.copy()
                env.pop("VIRTUAL_ENV", None)
                res = subprocess.run(
                    [str(POPTRACKER_BIN), "--yes", "--install-pack", self.game.poptracker_uid],
                    cwd=str(Path.home()),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                if res.returncode == 0:
                    self.progress.emit(100, f"Installed {self.game.title} PopTracker pack!")
                    self.finished_ok.emit(f"Installed {self.game.title} PopTracker pack ({self.game.poptracker_uid})!")
                    return
            except Exception:
                pass

        # 2. Download from verified GitHub repo (latest release asset, then main/master branch archive)
        if self.game.github_pack_repo:
            repo = self.game.github_pack_repo
            self.progress.emit(5, f"Finding latest {self.game.title} tracker release...")
            POPTRACKER_PACKS_DIR.mkdir(parents=True, exist_ok=True)
            candidates = self._find_github_release_zips(repo)
            candidates.extend(
                [
                    (f"https://github.com/{repo}/archive/refs/heads/main.zip", f"{self.game.id}-poptracker.zip"),
                    (f"https://github.com/{repo}/archive/refs/heads/master.zip", f"{self.game.id}-poptracker.zip"),
                ]
            )
            for dl_url, fname in candidates:
                safe_name = re.sub(r'[<>:"/\\|?*]', "_", fname)
                if not safe_name.lower().endswith(".zip"):
                    safe_name += ".zip"
                dest = POPTRACKER_PACKS_DIR / safe_name
                if self._download_valid_pack_zip(dl_url, dest, label=safe_name):
                    self.finished_ok.emit(f"Installed {safe_name} into {POPTRACKER_PACKS_DIR}!")
                    return
            self.failed.emit(
                f"Could not download a valid PopTracker pack from github.com/{repo}.\n"
                "Check your internet connection or try again later."
            )
            return

        self.failed.emit(f"No automatic PopTracker pack is available for {self.game.title}.")


class FavoriteStarButton(QPushButton):
    """Crisp antialiased vector 5-point star button with pop-in/pop-out animation."""

    def __init__(self, is_fav: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._is_fav = is_fav
        self._hovered = False
        self._star_scale = 1.0
        self._ring_progress = 0.0  # 0.0 -> 1.0 expanding golden burst on favorite
        self._pop_anim: QVariantAnimation | None = None
        self.setFixedSize(28, 28)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setToolTip("Favorite (pin to top)")
        self.setFlat(True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")

    def set_favorite(self, is_fav: bool, animate: bool = False) -> None:
        self._is_fav = is_fav
        if animate:
            if self._pop_anim is not None:
                self._pop_anim.stop()
            anim = QVariantAnimation(self)
            if is_fav:
                anim.setDuration(260)
                anim.setKeyValueAt(0.0, 0.55)
                anim.setKeyValueAt(0.45, 1.38)
                anim.setKeyValueAt(0.75, 0.92)
                anim.setKeyValueAt(1.0, 1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            else:
                anim.setDuration(200)
                anim.setKeyValueAt(0.0, 1.0)
                anim.setKeyValueAt(0.4, 0.65)
                anim.setKeyValueAt(0.8, 1.12)
                anim.setKeyValueAt(1.0, 1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)

            def _on_val(val) -> None:
                self._star_scale = float(val)
                if is_fav:
                    self._ring_progress = min(1.0, anim.currentTime() / max(1, anim.duration()))
                else:
                    self._ring_progress = 0.0
                self.update()

            def _on_done() -> None:
                self._star_scale = 1.0
                self._ring_progress = 0.0
                self.update()

            anim.valueChanged.connect(_on_val)
            anim.finished.connect(_on_done)
            self._pop_anim = anim
            anim.start()
        else:
            self._star_scale = 1.0
            self._ring_progress = 0.0
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Circular dark glass badge
        bg = QColor(24, 30, 48, 235) if self._hovered else QColor(14, 18, 28, 210)
        border = QColor("#F59E0B") if self._is_fav else (QColor("#FBBF24") if self._hovered else QColor(56, 68, 98, 210))
        p.setBrush(bg)
        p.setPen(QPen(border, 1.25))
        p.drawEllipse(QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0))

        cx, cy = self.width() / 2.0, self.height() / 2.0 + 0.4

        # Subtle expanding golden ring when popping in
        if 0.0 < self._ring_progress < 1.0:
            ring_r = 4.5 + self._ring_progress * 8.5
            ring_alpha = int((1.0 - self._ring_progress) * 210)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(251, 191, 36, ring_alpha), 1.6))
            p.drawEllipse(QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0))

        # Vector 5-point star with pop scale transform
        p.save()
        p.translate(cx, cy)
        p.scale(self._star_scale, self._star_scale)
        p.translate(-cx, -cy)

        r_outer = 7.4
        r_inner = 3.2
        star = QPainterPath()
        for i in range(10):
            angle = math.radians(-90 + i * 36)
            r = r_outer if i % 2 == 0 else r_inner
            x = cx + r * math.cos(angle)
            y = cy + r * math.sin(angle)
            if i == 0:
                star.moveTo(x, y)
            else:
                star.lineTo(x, y)
        star.closeSubpath()

        if self._is_fav:
            p.setBrush(QColor("#FBBF24"))
            p.setPen(QPen(QColor("#F59E0B"), 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        else:
            stroke = QColor("#FBBF24") if self._hovered else QColor("#94A3B8")
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(stroke, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(star)
        p.restore()
        p.end()


class GameCard(QFrame):
    clicked = Signal(object)       # SnesRandoGame
    fav_toggled = Signal(str)      # game.id

    def __init__(self, game: SnesRandoGame, tracker_installed: bool, is_favorite: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.game = game
        self._img_path: str | None = None
        self._art_w = 204
        self._art_h = 140
        self._is_fav = is_favorite
        self.setObjectName("GameCard")
        self.setMinimumSize(210, 244)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setStyleSheet(
            f"""
            QFrame#GameCard {{
                background-color: #161B26;
                border: 1px solid #2A344B;
                border-radius: 10px;
            }}
            QFrame#GameCard:hover {{
                background-color: #1C2333;
                border: 1px solid {game.accent};
            }}
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.art_lbl = QLabel()
        self.art_lbl.setMinimumSize(190, 132)
        self.art_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art_lbl.setStyleSheet("background-color: #0E1118; border-radius: 6px;")
        self.set_boxart(None)
        lay.addWidget(self.art_lbl, 1)

        # Floating top-right favorite star button (antialiased vector)
        self.star_btn = FavoriteStarButton(is_favorite, parent=self)
        self.star_btn.clicked.connect(lambda: self.fav_toggled.emit(self.game.id))
        self.star_btn.raise_()

        title_lbl = QLabel(game.title)
        title_lbl.setStyleSheet("color: #F4F6FB; font-size: 13.5px; font-weight: 700; background: transparent;")
        lay.addWidget(title_lbl)

        tag_lbl = QLabel(game.tagline)
        tag_lbl.setWordWrap(True)
        tag_lbl.setStyleSheet("color: #94A3B8; font-size: 11px; background: transparent;")
        tag_lbl.setMinimumHeight(30)
        lay.addWidget(tag_lbl)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        b_con = QLabel(game.console)
        b_con.setStyleSheet(
            "background-color: #1D2538; color: #CBD5E1; font-size: 9px; font-weight: 700; "
            "padding: 2px 6px; border-radius: 4px;"
        )
        badge_row.addWidget(b_con)
        self.badge_lbl = QLabel()
        self.set_tracker_installed(tracker_installed)
        badge_row.addWidget(self.badge_lbl)

        if can_roll_game(game.id):
            b_roll = QLabel("Built-in Roller")
            b_roll.setStyleSheet(
                "background-color: #2A244A; color: #C4BBFF; font-size: 10px; font-weight: 700; "
                "padding: 2px 7px; border-radius: 4px;"
            )
            badge_row.addWidget(b_roll)
        badge_row.addStretch()
        lay.addLayout(badge_row)

    def set_favorite(self, is_fav: bool, animate: bool = False) -> None:
        self._is_fav = is_fav
        self.star_btn.set_favorite(is_fav, animate=animate)

    def apply_card_size(self, card_w: int) -> None:
        art_w = max(180, card_w - 20)
        art_h = int(round(art_w * 0.68))
        card_h = art_h + 108
        self._art_w = art_w
        self._art_h = art_h
        self.setFixedSize(card_w, card_h)
        self.art_lbl.setFixedSize(art_w, art_h)
        self.star_btn.move(card_w - 38, 14)
        self.star_btn.raise_()
        self._render_boxart()

    def set_boxart(self, img_path: str | None) -> None:
        self._img_path = img_path
        self._render_boxart()

    def _render_boxart(self) -> None:
        if self._img_path and os.path.isfile(self._img_path):
            pix = QPixmap(self._img_path)
            if not pix.isNull():
                scaled = pix.scaled(
                    self._art_w,
                    self._art_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.art_lbl.setPixmap(scaled)
                return
        self.art_lbl.setPixmap(make_fallback_boxart(self.game, self._art_w, self._art_h))

    def set_tracker_installed(self, installed: bool) -> None:
        if installed:
            self.badge_lbl.setText("✓ Tracker Ready")
            self.badge_lbl.setStyleSheet(
                "background-color: #133126; color: #4ADE80; font-size: 9.5px; font-weight: 700; "
                "padding: 2px 6px; border-radius: 4px;"
            )
        elif self.game.poptracker_uid or self.game.github_pack_repo:
            self.badge_lbl.setText("+ Install Tracker")
            self.badge_lbl.setStyleSheet(
                "background-color: #1F293B; color: #94A3B8; font-size: 9.5px; font-weight: 700; "
                "padding: 2px 6px; border-radius: 4px;"
            )
        else:
            self.badge_lbl.setText("No Auto-Pack")
            self.badge_lbl.setStyleSheet(
                "background-color: #161C29; color: #556078; font-size: 9.5px; font-weight: 600; "
                "padding: 2px 6px; border-radius: 4px;"
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.game)
        super().mousePressEvent(event)


class GameCatalogDialog(QDialog):
    """Visual boxart browser for popular SNES randomizer games."""

    def __init__(self, installed_packs: list[dict], on_roll_alttp, on_select_category, on_packs_changed, parent=None) -> None:
        super().__init__(parent)
        self.installed_packs = installed_packs
        self.on_roll_alttp = on_roll_alttp
        self.on_select_category = on_select_category
        self.on_packs_changed = on_packs_changed
        self.cards: dict[str, GameCard] = {}
        self.installer: PackInstallerWorker | None = None
        self._zip_group: QParallelAnimationGroup | None = None

        self.setWindowTitle("Rando Launcher — Game Library")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(968, 660)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hdr = QVBoxLayout()
        hdr.setSpacing(2)
        t = QLabel("Pick a Randomizer")
        t.setStyleSheet("color: #F4F6FB; font-size: 18px; font-weight: 800;")
        s = QLabel("Star your favorites to pin them to the top — click any game to select it and install its tracker.")
        s.setStyleSheet("color: #94A3B8; font-size: 12px;")
        hdr.addWidget(t)
        hdr.addWidget(s)
        root.addLayout(hdr)

        # Console filter pills (All | SNES | N64 | GBA | NES | GB/GBC | Genesis | PS1)
        self._active_console = "All"
        self._console_btns: dict[str, QPushButton] = {}
        pill_row = QHBoxLayout()
        pill_row.setSpacing(6)
        for con in CONSOLE_FILTERS:
            btn = QPushButton(con)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.setCheckable(True)
            btn.setChecked(con == "All")
            btn.clicked.connect(lambda checked=False, c=con: self._set_console_filter(c))
            self._console_btns[con] = btn
            pill_row.addWidget(btn)
        pill_row.addStretch(1)
        root.addLayout(pill_row)
        self._style_console_pills()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            """
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: #0E1118;
                width: 10px;
                margin: 2px 0px 2px 0px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical {
                background: #2C3752;
                min-height: 36px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical:hover {
                background: #7C6CF6;
            }
            QScrollBar::handle:vertical:pressed {
                background: #9B8CFF;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
                background: none;
                border: none;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: transparent;
            }
            QScrollBar:horizontal {
                background: #0E1118;
                height: 10px;
                margin: 0px 2px 0px 2px;
                border-radius: 5px;
            }
            QScrollBar::handle:horizontal {
                background: #2C3752;
                min-width: 36px;
                border-radius: 5px;
            }
            QScrollBar::handle:horizontal:hover {
                background: #7C6CF6;
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 0px;
                background: none;
                border: none;
            }
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
                background: transparent;
            }
            """
        )

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 2, 10, 2)
        self.grid.setSpacing(14)

        self._favorites: set[str] = load_favorite_ids()
        self._ordered_cards: list[GameCard] = []
        self._current_cols = 0
        self._current_card_w = 0
        for game in SNES_CATALOG:
            installed = has_pack_for_game(game, self.installed_packs)
            card = GameCard(game, installed, is_favorite=(game.id in self._favorites), parent=self.grid_host)
            cached = boxart_cache_path(game)
            if cached.is_file():
                card.set_boxart(str(cached))
            card.clicked.connect(self._on_game_clicked)
            card.fav_toggled.connect(self._on_fav_toggled)
            self.cards[game.id] = card
            self._ordered_cards.append(card)

        self._sort_cards()
        self.scroll.setWidget(self.grid_host)
        root.addWidget(self.scroll, 1)
        self._reflow_grid(968, force=True)

        bot = QHBoxLayout()
        bot.setSpacing(10)
        self.status_lbl = QLabel(f"Tip: Drop downloaded seed ROMs into {APP_DIR}/<Game>/.  (F11 for Fullscreen)")
        self.status_lbl.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        bot.addWidget(self.status_lbl, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(210)
        self.progress_bar.setFixedHeight(20)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setStyleSheet(
            """
            QProgressBar {
                background-color: #10141E;
                border: 1px solid #2B354B;
                border-radius: 6px;
                color: #F4F6FB;
                font-size: 11px;
                font-weight: 700;
                text-align: center;
            }
            QProgressBar::chunk {
                background-color: #7C6CF6;
                border-radius: 5px;
            }
            """
        )
        self.progress_bar.hide()
        bot.addWidget(self.progress_bar)

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        bot.addWidget(btn_close)
        root.addLayout(bot)

        # Fetch any uncached boxart thumbnails in the background
        missing = [g for g in SNES_CATALOG if not (boxart_cache_path(g).is_file() and boxart_cache_path(g).stat().st_size > 1000)]
        self.fetcher: BoxartFetcher | None = None
        if missing:
            self.fetcher = BoxartFetcher(missing)
            self.fetcher.art_ready.connect(self._on_art_ready)
            self.fetcher.start()

    def _style_console_pills(self) -> None:
        for con, btn in self._console_btns.items():
            active = con == self._active_console
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    "QPushButton { background-color: #7C6CF6; color: #FFFFFF; border: 1px solid #A498FF; "
                    "border-radius: 14px; padding: 4px 13px; font-size: 11.5px; font-weight: 700; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #161B26; color: #94A3B8; border: 1px solid #2A344B; "
                    "border-radius: 14px; padding: 4px 13px; font-size: 11.5px; font-weight: 600; }"
                    "QPushButton:hover { color: #F4F6FB; border-color: #8B7CF6; }"
                )

    def _set_console_filter(self, console: str) -> None:
        self._active_console = console
        self._style_console_pills()
        self._reflow_grid(self.width(), force=True)

    @staticmethod
    def _sort_title_key(title: str) -> str:
        t = title.strip().lower()
        for prefix in ("the ", "a ", "an "):
            if t.startswith(prefix):
                t = t[len(prefix):]
                break
        return t

    def _sort_cards(self) -> None:
        self._ordered_cards.sort(
            key=lambda c: (0 if c.game.id in self._favorites else 1, self._sort_title_key(c.game.title))
        )

    def _on_fav_toggled(self, game_id: str) -> None:
        is_now_fav = game_id not in self._favorites
        if is_now_fav:
            self._favorites.add(game_id)
        else:
            self._favorites.discard(game_id)
        save_favorite_ids(self._favorites)
        if game_id in self.cards:
            self.cards[game_id].set_favorite(is_now_fav, animate=True)
        # Brief 140ms beat so the star pop registers, then smoothly zip cards into their new slots
        QTimer.singleShot(140, lambda gid=game_id: self._animate_resort(gid))

    def _animate_resort(self, focus_game_id: str) -> None:
        if self._zip_group is not None:
            self._zip_group.stop()
            self._zip_group = None

        # FIRST: capture current positions of visible cards
        old_pos: dict[str, object] = {}
        for card in self._ordered_cards:
            if card.isVisible():
                old_pos[card.game.id] = card.pos()

        # LAST: re-sort and compute new target positions
        self._sort_cards()
        self._reflow_grid(self.width(), force=True)
        self.grid.activate()

        # INVERT & PLAY: animate every moved card from old_pos -> new_pos
        group = QParallelAnimationGroup(self)
        focus_card = self.cards.get(focus_game_id)
        if focus_card is not None:
            focus_card.raise_()

        for card in self._ordered_cards:
            if not card.isVisible():
                continue
            start_pt = old_pos.get(card.game.id)
            end_pt = card.pos()
            if start_pt is None or start_pt == end_pt:
                continue
            card.move(start_pt)
            anim = QPropertyAnimation(card, b"pos", group)
            anim.setStartValue(start_pt)
            anim.setEndValue(end_pt)
            anim.setDuration(340 if card.game.id == focus_game_id else 290)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(anim)

        if group.animationCount() > 0:
            self._zip_group = group
            group.start()

    def _reflow_grid(self, total_w: int, force: bool = False) -> None:
        avail_w = max(680, total_w - 64)
        spacing = self.grid.spacing()
        # Pick 4 cols in normal window, scaling smoothly up to 6 cols when maximized/fullscreen
        if avail_w >= 1750:
            cols = 6
        elif avail_w >= 1320:
            cols = 5
        elif avail_w >= 860:
            cols = 4
        else:
            cols = 3
        card_w = max(210, (avail_w - spacing * (cols - 1)) // cols)
        if not force and cols == self._current_cols and abs(card_w - self._current_card_w) < 6:
            return
        self._current_cols = cols
        self._current_card_w = card_w
        self.grid_host.setUpdatesEnabled(False)
        try:
            while self.grid.count():
                self.grid.takeAt(0)
            visible_idx = 0
            for card in self._ordered_cards:
                show = self._active_console == "All" or card.game.console == self._active_console
                if show:
                    card.apply_card_size(card_w)
                    self.grid.addWidget(card, visible_idx // cols, visible_idx % cols)
                    card.setVisible(True)
                    visible_idx += 1
                else:
                    card.setVisible(False)
        finally:
            self.grid_host.setUpdatesEnabled(True)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F11:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.showFullScreen()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_grid(self.width())

    def closeEvent(self, event) -> None:
        if self.fetcher and self.fetcher.isRunning():
            self.fetcher.requestInterruption()
            self.fetcher.wait(1500)
        super().closeEvent(event)

    def _on_art_ready(self, game_id: str, path: str) -> None:
        card = self.cards.get(game_id)
        if card:
            card.set_boxart(path)

    def _on_game_clicked(self, game: SnesRandoGame) -> None:
        # 1. If a verified auto-installable PopTracker pack is available and not installed yet, offer to install it
        if not has_pack_for_game(game, self.installed_packs) and (game.poptracker_uid or game.github_pack_repo):
            ans = QMessageBox.question(
                self,
                f"Download {game.title} Tracker?",
                f"You don't have a PopTracker pack installed for {game.title} yet.\n\n"
                f"Would you like to automatically download and install the recommended PopTracker pack now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._install_pack(game)
                return

        # 2. Select the game and return to the launcher
        self._open_game_action(game)

    def _install_pack(self, game: SnesRandoGame) -> None:
        self.status_lbl.setStyleSheet("color: #A79BFF; font-size: 12px;")
        self.status_lbl.setText(f"Downloading PopTracker pack for {game.title}...")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.scroll.setEnabled(False)

        self.installer = PackInstallerWorker(game)

        def _on_prog(pct: int, msg: str) -> None:
            self.status_lbl.setText(msg)
            if pct < 0:
                self.progress_bar.setRange(0, 0)
            else:
                if self.progress_bar.maximum() == 0:
                    self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(pct)

        def _ok(msg: str) -> None:
            self.scroll.setEnabled(True)
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_bar.hide()
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.status_lbl.setText(msg)
            self.installed_packs = self.on_packs_changed()
            if game.id in self.cards:
                self.cards[game.id].set_tracker_installed(True)
            self._open_game_action(game)

        def _fail(err: str) -> None:
            self.scroll.setEnabled(True)
            self.progress_bar.hide()
            self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            self.status_lbl.setText(err)
            QMessageBox.warning(self, "PopTracker Download", err)
            self._open_game_action(game)

        self.installer.progress.connect(_on_prog)
        self.installer.finished_ok.connect(_ok)
        self.installer.failed.connect(_fail)
        self.installer.start()

    def _open_game_action(self, game: SnesRandoGame) -> None:
        self.on_select_category(game.title)
        self.accept()
