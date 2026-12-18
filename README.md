# SNES Randomizer Launcher

Universal launcher for SNES randomizers (**A Link to the Past**, **Soul Blazer**, **Mega Man X**, **Super Mario World**, **Illusion of Gaia**, and any other SNES PopTracker pack) with automatic **PopTracker** pack discovery, **SNI** SNES auto-tracking, side-by-side window snapping, a transparent **`00:00`** floating timer with a retro SNES **`×` Close All** button, and one-click shutdown of the entire stack.

---

## Copy-Paste Antigravity Prompts

Click the copy icon in the top-right corner of any box below and paste it into a new Antigravity chat on that machine:

### Home Bazzite PC
```text
Clone my private repo https://github.com/mwgit993/randolauncher.git into ~/Games/SNES Randomizers, read BAZZITE_PORT_SPEC.md and the reference Windows scripts in the repo, and build the full SNES Randomizer Launcher setup for my Bazzite PC (native Qt launcher UI with the custom SNES icon & .desktop entry, PopTracker pack auto-discovery, RetroArch or Snes9x-nwa + Linux SNI auto-tracking, KWin side-by-side window snapping for my monitor, and the transparent 00:00 floating timer with the retro SNES Close All button).
```

### Home Windows PC
```text
Clone my private repo https://github.com/mwgit993/randolauncher.git into my Documents\SNES Randomizers folder, read WINDOWS_SETUP_SPEC.md, and set up the SNES Randomizer Launcher on this PC—detect my monitor size and existing emulator/PopTracker/SNI paths (installing any missing pieces like Snes9x-nwa, PopTracker, SNI, or the native ALTTPR pack), update the launcher & timer scripts for this machine, and compile SNES Randomizer Launcher.exe with the custom snes-rando.ico icon.
```

### Home Steam Deck
```text
Clone my private repo https://github.com/mwgit993/randolauncher.git into ~/Games/SNES Randomizers, read STEAM_DECK_PORT_SPEC.md, and run ./install_linux.sh to set up Rando Launcher for my Steam Deck (supporting both docked external monitor side-by-side and handheld 1280x800 layouts, RetroArch/EmuDeck + Linux SNI auto-tracking, PopTracker AppImage pack auto-discovery, KWin snapping, .desktop shortcuts with the custom icon, and the transparent 00:00 floating timer with tap-to-start/pause and the retro Close All button).
```

---

## Setup & Port Specs
- **[WINDOWS_SETUP_SPEC.md](WINDOWS_SETUP_SPEC.md)** — For setting up / adapting on your **home Windows PC**
- **[BAZZITE_PORT_SPEC.md](BAZZITE_PORT_SPEC.md)** — For porting to your **home Bazzite PC** (KDE Plasma 6 / Wayland)
- **[STEAM_DECK_PORT_SPEC.md](STEAM_DECK_PORT_SPEC.md)** — For porting to your **home Steam Deck** (SteamOS Handheld & Docked)

## Included Windows Files
- `SNES-Rando-Launcher.ps1` — Dark obsidian / SNES-indigo GUI launcher with:
  - Auto-discovery of all installed SNES PopTracker packs (`.zip` & folders, handling `//` and `/* */` JSONC comments) + per-game remembered pack preferences
  - One-click **Roll Seed** dialog (`roll_alttpr.py` + `alttpr-presets.json`, default **Celes (FF6)** sprite, Quickswap, MSU-1 Resume)
  - **Run History & PB Tracker** (`F8` on timer to save run with gold flash + `History` table showing PBs & averages)
  - **MSU-1 Custom Soundtrack Selector** (`MSU-1 Packs/` with `None`, `Random`, or any pack via zero-space NTFS hardlinks)
  - **Archipelago Multiworld Launcher** (saved rooms, `ArchipelagoSNIClient` auto-connect via `--connect`, PopTracker `at_uri`/`at_slot` pre-fill, optional Web Room URL auto-open, **New AP Room** YAML builder & auto-packager for `archipelago.gg/generate` or local `ArchipelagoGenerate.exe`, and **Export Friend Kit** `.zip` generator with Windows auto-bootstrapper + macOS quick-start)
  - One-click **Close All** (shuts down Snes9x-nwa, PopTracker, ArchipelagoSNIClient, SNI, DS4Windows, and Floating Timer)
- `SNES-Timer.ps1` — Transparent always-on-top `00:00` (`H:MM:SS` ≥ 1h) timer (`F6` Start/Pause, `F7` Reset, `F8` Save Run, retro 16-bit SNES `×` Close All button, auto-closes with emulator)
- `roll_alttpr.py` & `alttpr-presets.json` — `pyz3r`-powered ALTTPR seed roller & ROM patcher (Celes sprite default)
- `rando-launcher.ico` / `rando-launcher.png` — Custom 64×64 launcher icon
- `install_linux.sh` / `update_linux.sh` / `requirements.txt` — One-command Linux/Steam Deck/Bazzite setup and self-healing updater (keeps `.venv` and `.desktop` shortcuts synced on every update)
