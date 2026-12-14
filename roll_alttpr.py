#!/usr/bin/env python3
"""One-click ALTTPR seed roller & ROM patcher (Celes sprite + Quickswap + MSU-1 Resume)."""

import argparse
import asyncio
import copy
import datetime
import json
import os
import sys

import pyz3r
from pyz3r.customizer import BASE_CUSTOMIZER_PAYLOAD


def load_config(config_path: str) -> dict:
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_settings(preset: dict) -> tuple[dict, str]:
    if preset.get("customizer", False) or preset.get("starting_boots", False):
        settings = copy.deepcopy(BASE_CUSTOMIZER_PAYLOAD)
        settings["glitches"] = "none"
        settings["item_placement"] = "advanced"
        settings["dungeon_items"] = preset.get("dungeon_items", "standard")
        settings["accessibility"] = "items"
        settings["goal"] = preset.get("goal", "ganon")
        settings["crystals"]["tower"] = str(preset.get("tower_open", "7"))
        settings["crystals"]["ganon"] = str(preset.get("ganon_open", "7"))
        settings["mode"] = preset.get("mode", "open")
        settings["weapons"] = preset.get("weapons", "randomized")
        settings["hints"] = "on"
        settings["spoilers"] = "on"
        settings["tournament"] = False
        if preset.get("starting_boots", False):
            # Ensure PegasusBoots is in starting equipment and removed from pool count
            if "PegasusBoots" not in settings["eq"]:
                settings["eq"].append("PegasusBoots")
            if "PegasusBoots" in settings["custom"]["item"]["count"]:
                settings["custom"]["item"]["count"]["PegasusBoots"] = 0
        return settings, "/api/customizer"
    else:
        settings = {
            "glitches": "none",
            "item_placement": "advanced",
            "dungeon_items": preset.get("dungeon_items", "standard"),
            "accessibility": "items",
            "goal": preset.get("goal", "ganon"),
            "crystals": {
                "ganon": str(preset.get("ganon_open", "7")),
                "tower": str(preset.get("tower_open", "7")),
            },
            "mode": preset.get("mode", "open"),
            "entrances": "none",
            "hints": "on",
            "weapons": preset.get("weapons", "randomized"),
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
        return settings, "/api/randomizer"


async def roll_seed(config: dict, preset_key: str, sprite_override: str | None = None) -> dict:
    presets = config["presets"]
    if preset_key not in presets:
        raise ValueError(f"Unknown preset '{preset_key}'. Available: {', '.join(presets.keys())}")

    preset = presets[preset_key]
    base_rom = config["base_rom"]
    output_dir = config["output_dir"]
    sprite = sprite_override or config.get("default_sprite", "Celes")
    quickswap = bool(config.get("default_quickswap", True))
    msu1_resume = bool(config.get("default_msu1_resume", True))

    if not os.path.isfile(base_rom):
        raise FileNotFoundError(f"Base ALttP JP v1.0 ROM not found at: {base_rom}")

    os.makedirs(output_dir, exist_ok=True)
    settings, endpoint = build_settings(preset)

    game = await pyz3r.ALTTPR.generate(settings=settings, endpoint=endpoint)
    today = datetime.date.today().strftime("%Y-%m-%d")
    tag = preset.get("file_tag", preset_key)
    filename = f"{today} - {tag} ({game.hash}).sfc"
    out_path = os.path.join(output_dir, filename)

    await game.create_patched_game(
        input_filename=base_rom,
        output_filename=out_path,
        heartspeed="half",
        heartcolor="red",
        quickswap=quickswap,
        menu_speed="normal",
        spritename=sprite,
        music=True,
        msu1_resume=msu1_resume,
    )

    return {
        "rom_path": out_path,
        "filename": filename,
        "hash": game.hash,
        "url": game.url,
        "preset": preset["label"],
        "sprite": sprite,
        "quickswap": quickswap,
    }


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_cfg = os.path.join(script_dir, "alttpr-presets.json")

    parser = argparse.ArgumentParser(description="Roll and patch an ALTTPR seed.")
    parser.add_argument("--preset", default="keysanity-3gt-boots", help="Preset key from alttpr-presets.json")
    parser.add_argument("--sprite", default=None, help="Override sprite name (default: Celes)")
    parser.add_argument("--config", default=default_cfg, help="Path to alttpr-presets.json")
    parser.add_argument("--list", action="store_true", help="List available presets as JSON")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.list:
        print(json.dumps(cfg["presets"], indent=2))
        return

    result = asyncio.run(roll_seed(cfg, args.preset, args.sprite))
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
