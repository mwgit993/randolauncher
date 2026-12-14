# SNES Randomizer Launcher

Universal launcher for SNES randomizers (**A Link to the Past**, **Soul Blazer**, **Mega Man X**, **Super Mario World**, **Illusion of Gaia**, and any other SNES PopTracker pack) with automatic **PopTracker** pack discovery, **SNI** SNES auto-tracking, side-by-side window snapping, a transparent **`00:00`** floating timer with a retro SNES **`×` Close All** button, and one-click shutdown of the entire stack.

---

## Copy-Paste Antigravity Prompts

Click the copy icon in the top-right corner of any box below and paste it into a new Antigravity chat on that machine:

### Home Bazzite PC
```text
Clone my private repo https://github.com/mwgit993/snes-randomizer-launcher.git into ~/Games/SNES Randomizers, read BAZZITE_PORT_SPEC.md and the reference Windows scripts in the repo, and build the full SNES Randomizer Launcher setup for my Bazzite PC (native Qt launcher UI with the custom SNES icon & .desktop entry, PopTracker pack auto-discovery, RetroArch or Snes9x-nwa + Linux SNI auto-tracking, KWin side-by-side window snapping for my monitor, and the transparent 00:00 floating timer with the retro SNES Close All button).
```

### Home Windows PC
```text
Clone my private repo https://github.com/mwgit993/snes-randomizer-launcher.git into my Documents\SNES Randomizers folder, read WINDOWS_SETUP_SPEC.md, and set up the SNES Randomizer Launcher on this PC—detect my monitor size and existing emulator/PopTracker/SNI paths (installing any missing pieces like Snes9x-nwa, PopTracker, SNI, or the native ALTTPR pack), update the launcher & timer scripts for this machine, and compile SNES Randomizer Launcher.exe with the custom snes-rando.ico icon.
```

### Home Steam Deck
```text
Clone my private repo https://github.com/mwgit993/snes-randomizer-launcher.git into ~/Games/SNES Randomizers, read STEAM_DECK_PORT_SPEC.md and the reference scripts, and build the SNES Randomizer Launcher for my Steam Deck (supporting both docked external monitor side-by-side and handheld 1280x800 layouts, RetroArch/EmuDeck + Linux SNI auto-tracking, PopTracker AppImage pack auto-discovery, KWin snapping, a .desktop launcher with the custom SNES icon, and the transparent 00:00 floating timer with tap-to-start/pause and the retro SNES Close All button).
```

---

## Setup & Port Specs
- **[WINDOWS_SETUP_SPEC.md](WINDOWS_SETUP_SPEC.md)** — For setting up / adapting on your **home Windows PC**
- **[BAZZITE_PORT_SPEC.md](BAZZITE_PORT_SPEC.md)** — For porting to your **home Bazzite PC** (KDE Plasma 6 / Wayland)
- **[STEAM_DECK_PORT_SPEC.md](STEAM_DECK_PORT_SPEC.md)** — For porting to your **home Steam Deck** (SteamOS Handheld & Docked)

## Included Windows Files
- `SNES-Rando-Launcher.ps1` — Dark obsidian / SNES-indigo GUI launcher with auto-pack discovery, SNI startup sequencing, window snapping, and DS4Windows integration
- `SNES-Timer.ps1` — Transparent always-on-top `00:00` timer (`F6` Start/Pause, `F7` Reset, retro 16-bit SNES `×` Close All button)
- `snes-rando.ico` — Custom 64×64 SNES 4-button diamond icon
