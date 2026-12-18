# SNES Randomizer Launcher — Steam Deck (SteamOS) Port Spec

> **How to use this file on your Steam Deck:**
> Clone this repo (`git clone https://github.com/mwgit993/randolauncher.git`), open it in Antigravity on your Steam Deck (Desktop Mode), and say:
> *"Read `STEAM_DECK_PORT_SPEC.md` and build this SNES Randomizer Launcher for my Steam Deck."*

---

## 1. Goal & Steam Deck Context
Port the **SNES Randomizer Launcher** (dark obsidian + SNES-indigo UI, auto-discovered SNES PopTracker packs, SNI auto-tracking, transparent `00:00` floating timer with retro SNES `×` Close All button, one-click Close All) to **SteamOS (Arch-based immutable Linux + KDE Plasma Desktop Mode + Steam Gaming Mode)**.

**Important Steam Deck Differences vs. Desktop PC:**
- **Display modes:**
  - **Docked (1080p / 1440p external monitor):** Exact same side-by-side layout as desktop (~61% Emulator left + ~39% PopTracker right + transparent `00:00` timer in bottom-right of emulator).
  - **Handheld (`1280×800` built-in screen):** Side-by-side is tight at `1280×800`, so offer two layout presets in the launcher:
    1. **Docked Side-by-Side** (~61% Emulator + ~39% PopTracker) — auto-selected when screen width ≥ `1600px`!
    2. **Handheld Split (`800×800` Emulator + `480×800` Compact/Item-Only PopTracker)** OR **Handheld Fullscreen + Quick-Switch** (emulator fullscreen with PopTracker behind/on toggle).
- **Controls:** Built-in Steam Deck controls & Bluetooth PS4/DualSense controllers work **natively** via Steam Input / Linux `hid-playstation` — **no DS4Windows needed**.
- **Immutable OS:** Do NOT rely on `pacman` system packages (wiped on SteamOS updates). Put everything in user space (`~/Applications/` or `~/Games/SNES Randomizers/`), using **Flatpak** (RetroArch via EmuDeck/Discover), **AppImage** (PopTracker), static Linux binaries (**SNI**), and a self-contained **Python venv** (`PySide6`/`PyQt6`) or system Python if available.

---

## 2. Recommended Steam Deck Stack
1. **Emulator (Zero Lua Scripts!):**
   - **RetroArch (Flatpak / EmuDeck)** with the **`bsnes-mercury`** or **`snes9x`** core:
     - Enable `network_cmd_enable = "true"` and `network_cmd_port = "55355"` in RetroArch's `retroarch.cfg` (`~/.var/app/org.libretro.RetroArch/config/retroarch/retroarch.cfg`).
     - SNI connects to RetroArch natively over UDP `55355` with zero Lua scripts!
   - *(Alternative: Linux `snes9x-nwa` build with `[EmuNetworkAccess] Enabled = ON` on port `48879`.)*
2. **SNI (`alttpo/sni` Linux `x86_64` binary):**
   - Place in `~/Games/SNES Randomizers/bin/sni` (`chmod +x`).
   - **Startup order (critical!):** Launch Emulator first → wait ~1.5s for port `55355`/`48879` → restart/start `sni` fresh → launch PopTracker (prevents stale detector sockets).
3. **PopTracker (Linux `x86_64` AppImage):**
   - Place in `~/Games/SNES Randomizers/bin/PopTracker.AppImage` (`chmod +x`).
   - Config at `~/.config/PopTracker/PopTracker.json` — update `"pack": { path, uid, variant, version }` before launching.
   - Install native ALTTPR pack [`StripesOO7/alttp-ap-poptracker-pack`](https://github.com/StripesOO7/alttp-ap-poptracker-pack/releases) (`uid: ap_alltp`, variant **`Map Tracker - SNES`**) plus Soul Blazer, Mega Man X, Super Mario World, Illusion of Gaia packs in `~/.local/share/PopTracker/packs/` (or alongside the AppImage).
4. **Launcher UI & Transparent Timer (Python + PySide6/PyQt6):**
   - Match the exact dark obsidian (`#10131B`) / card (`#191E2A`) / SNES indigo (`#8B7CF6`) design and custom SNES 4-button icon (`rando-launcher.png` / `rando-launcher.ico`).
   - Auto-discover all installed SNES PopTracker packs (`.zip` & folders, stripping `//` JSONC comments) and remember last-used pack per game in `launcher-prefs.json`.
   - **Transparent Floating Timer:** Borderless, always-on-top (`Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint`, `WA_TranslucentBackground`), `00:00` (`H:MM:SS` ≥ 1h, no tenths), white/green/amber states, retro 16-bit SNES purple beveled `×` **Close All** button (hover crimson, tooltip `Close All`), auto-closes when emulator exits.
   - **Hotkeys on Deck:** Bind `F6` (Start/Pause) and `F7` (Reset) for docked keyboard use, AND allow **tap/click on the timer digits** to Start/Pause and **double-tap / right-click** to Reset (super handy on the Steam Deck touchscreen or trackpad!).
5. **Window Snapping & Desktop / Gaming Mode Integration:**
   - **Desktop Mode (KDE Plasma):** Use KWin Window Rules (`~/.config/kwinrulesrc` + `qdbus org.kde.KWin /KWin reconfigure`) to snap Emulator + PopTracker + Timer cleanly based on detected screen resolution (Docked vs. Handheld).
   - **Desktop Shortcut & Installer:** Run `./install_linux.sh` to create the `.venv`, install `requirements.txt`, and generate `~/.local/share/applications/rando-launcher.desktop` + Desktop shortcuts (`Exec=<repo>/.venv/bin/python <repo>/rando_launcher.py`, `Icon=<repo>/rando-launcher.png`, `StartupWMClass=rando-launcher`) as well as the `Update Rando Launcher` shortcut pointing to `./update_linux.sh` (which automatically keeps `.venv` and `.desktop` shortcuts synced after every update).
   - **Optional Steam Shortcut:** Can also be added as a Non-Steam Game in Steam (with custom SNES artwork) for easy launching when docked.

---

## 3. Folder Structure on Steam Deck
```text
~/Games/SNES Randomizers/
├── A Link to the Past/
├── Soul Blazer/
├── Mega Man X/
├── Super Mario World/
├── Illusion of Gaia/
├── bin/
│   ├── sni
│   └── PopTracker.AppImage
├── rando_launcher.py
├── rando_timer.py
├── rando-launcher.png
├── install_linux.sh
├── update_linux.sh
├── requirements.txt
└── launcher-prefs.json
```


---

## 4. Latest Features to Include in the Steam Deck Port
Make sure to include all 3 phases from the Windows reference scripts (`SNES-Rando-Launcher.ps1`, `SNES-Timer.ps1`, `roll_alttpr.py`, `alttpr-presets.json`):
- **One-Click ALTTPR Seed Roller (`roll_alttpr.py` runs natively on SteamOS Python!):** `pip install pyz3r` in the launcher venv, default sprite **`Celes` (FF6)**, Quickswap ON, MSU-1 Resume ON, triggered from **`Roll Seed`** in the header.
- **Run History & PB Tracker (`runs.json`):** **`F8`** / right-click *Save Run* on the timer (flashes gold) + **`History`** dialog in the launcher showing PB, average, and run log.
- **MSU-1 Custom Soundtrack Selector (`~/Games/SNES Randomizers/MSU-1 Packs/`):** `None`, `Random Installed Pack`, or any subfolder containing `.pcm` tracks—uses zero-space symlinks/hardlinks matching `<RomBase>.msu` / `<RomBase>-<track>.pcm`.
- **Archipelago Multiworld Quick-Launcher (`Archipelago` button + `ap-rooms.json`):** Saves rooms (`host:port`, slot, optional password, ROM, AP PopTracker pack, MSU-1 pack, optional **Web Room / Tracker URL** opened in browser via `xdg-open`), pre-fills `at_uri`/`at_slot` in `~/.config/PopTracker/PopTracker.json`, and launches Linux `ArchipelagoSNIClient` pre-connected.
