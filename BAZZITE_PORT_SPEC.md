# SNES Randomizer Launcher — Bazzite (Linux / KDE Plasma) Port Blueprint

> **How to use this file on your Bazzite PC:**
> Copy this file (or paste its contents) into Antigravity on your Bazzite machine and say:
> *"Read `BAZZITE_PORT_SPEC.md` and build this SNES Randomizer Launcher setup for my Bazzite PC, adapting the Windows-specific parts to Linux/KDE Plasma."*

---

## 1. Goal & Overview
A sleek, all-in-one **SNES Randomizer Launcher** that lets you pick any SNES randomizer ROM (`.sfc` / `.smc`), automatically picks the matching **PopTracker** pack, launches your SNES emulator + **SNI** auto-tracking + **PopTracker** + a **transparent floating timer**, snaps everything cleanly side-by-side on screen, and lets you close the entire stack in one click.

**Target SNES Games (extensible to any SNES pack dropped into PopTracker):**
- *A Link to the Past Randomizer* (ALTTPR — Keysanity, Standard, Open, etc.)
- *Soul Blazer*
- *Mega Man X* series (e.g., Mega Man X3 Archipelago/Randomizer)
- *Super Mario World* / Mario randomizers
- *Illusion of Gaia* (and any future SNES PopTracker packs auto-discovered on launch)

---

## 2. Reference Windows Implementation (What Was Built Here)
Located in `C:\Users\Work9\Documents\SNES Randomizers\`:
- **`SNES-Rando-Launcher.ps1`** — Dark obsidian/SNES-indigo GUI launcher with:
  - Custom SNES 4-button diamond icon (`snes-rando.ico`) embedded in a compiled launcher (`SNES Randomizer Launcher.exe`) so File Explorer and the taskbar show the custom icon (not a generic terminal/script icon).
  - **Game Filter** dropdown (`All SNES Games`, `A Link to the Past`, `Soul Blazer`, `Mega Man X`, `Super Mario World`, `Illusion of Gaia`) + **ROM Folder** button.
  - **ROM File** dropdown scanning subfolders for `.sfc`/`.smc` sorted newest-first + **Browse...** button.
  - **PopTracker Pack** dropdown that **auto-discovers** all installed SNES packs from PopTracker's `packs/` directory (both folders and `.zip` files, stripping `//` JSONC comments from `manifest.json`), remembers last-used pack per game in `launcher-prefs.json`, and auto-matches based on ROM filename/folder.
  - **Window Layout** selector (default ~61% Emulator left + ~39% PopTracker right; plus 50/50 and PopTracker-left options).
  - **Toggles:**
    1. Launch transparent floating timer (`F6` Start/Pause · `F7` Reset)
    2. Enable SNES Auto-Tracking (SNI)
  - **Bottom Action Bar:** `Close All` (red-tinted dark button), `Cancel`, `Launch & Snap` (SNES indigo-violet `#8B7CF6` primary button).
- **`SNES-Timer.ps1`** — Standalone transparent floating timer:
  - Borderless, always-on-top, 100% transparent background, bold outlined `Consolas`/monospace digits (`00:00`, switching to `H:MM:SS` at 1 hour; **no tenths of a second**).
  - Color states: **White** at `00:00`, **Green** (`#4ADE80`) while running, **Amber** (`#FBBF24`) when paused.
  - Global hotkeys: **`F6`** Start/Pause, **`F7`** Reset.
  - Compact **retro 16-bit SNES purple beveled `×` button** directly beside the digits (hover turns crimson `#C43038`, tooltip simply reads `Close All`) — clicking it shuts down Emulator + PopTracker + SNI + Timer all at once.
  - Left-click drag to reposition; right-click menu (`Start / Pause (F6)`, `Reset (F7)`, `Snap to Emulator Bottom-Right`, `Close All`, `Close Timer Only`).
  - Auto-closes when the emulator exits so no orphan timer lingers.

---

## 3. Exact Lessons Learned (Avoid These Pitfalls!)
1. **Use a Native PopTracker ALTTPR Pack (NOT old EmoTracker packs):**
   - Older EmoTracker ALTTPR packs fail in PopTracker (`alttpr_glitches_deserteagle417` is Overworld Glitches logic—so starting Pegasus Boots falsely shows Dark World access—and checks `_VERSION == "Lua 5.3"` instead of Lua 5.4; older `CodeTracker 3.1.0.1` throws `OBJ_RACEMODE` nil errors).
   - **Recommended ALTTPR pack:** [`StripesOO7/alttp-ap-poptracker-pack`](https://github.com/StripesOO7/alttp-ap-poptracker-pack/releases) (`package_uid: ap_alltp`, variant **`Map Tracker - SNES`**). Native PopTracker `v0.33.1+`, true **No Glitches** logic, Keysanity & GT Crystal settings, zero Lua errors, instant SNI auto-tracking.
2. **Startup Order Matters for SNI Auto-Tracking:**
   - Always start the **emulator first**, wait ~1.5s for its network port to open, then **start/restart SNI fresh**, and **then** start **PopTracker**. Launching them simultaneously or reusing an old SNI process with a dead detector socket causes PopTracker's SNES icon to stay yellow instead of turning green.
3. **PopTracker `user-override` for Stacked Vertical Maps (Optional):**
   - If any pack puts Light World / Dark World side-by-side in a tall pane, create a PopTracker user override at `~/.local/share/PopTracker/user-override/<pack_uid>/...` (or `<AppDir>/user-override/<pack_uid>/...`) using a nested `dock` with a `1px`-wide `canvas` height spacer (`dock: "left"`, `height: <half_map_area>`) inside a `dock: "top"` row for map 1 and map 2 filling the remaining space underneath.

---

## 4. Recommended Bazzite (Linux / KDE Plasma) Adaptations
Bazzite makes several pieces **even cleaner** than Windows:
- **No DS4Windows needed!** Linux's built-in `hid-playstation` kernel driver supports DualShock 4 / DualSense over Bluetooth natively, including all 8 D-pad directions.
- **Emulator Choice (Zero Lua Scripts!):**
  - **RetroArch** (already easy via Flatpak / EmuDeck on Bazzite) with the **`bsnes-mercury`** or **`snes9x`** core and `network_cmd_enable = "true"` (UDP port `55355`, supported natively by Linux **SNI**), **OR**
  - **Snes9x-nwa** Linux build (`[EmuNetworkAccess] Enabled = ON`, port `48879`), also supported natively by Linux **SNI**.
- **SNI on Linux:** Download the Linux `x86_64` release of [`alttpo/sni`](https://github.com/alttpo/sni/releases) (`sni` binary).
- **PopTracker on Linux:** Download the Linux `x86_64` **AppImage** from [`black-sliver/PopTracker`](https://github.com/black-sliver/PopTracker/releases) (or Nix/Flatpak). Config lives at `~/.config/PopTracker/PopTracker.json` (same JSON schema: update `"pack": { path, uid, variant, version }` before launch!).
- **Launcher UI & Floating Timer (Python + PyQt6 / PySide6):**
  - Build both the **Launcher UI** and **Transparent Floating Timer** in **Python + PyQt6 (or PySide6)** so they are native Linux Qt apps matching KDE Plasma cleanly:
    - Same dark obsidian `#10131B` / card `#191E2A` / SNES indigo `#8B7CF6` palette and custom SNES 4-button SVG/PNG icon.
    - Run `./install_linux.sh` to install `~/.local/share/applications/rando-launcher.desktop` with `Icon=<path-to-rando-launcher.png>` and `StartupWMClass=rando-launcher` so the KDE taskbar, app launcher, and Desktop shortcut all show the custom icon!
    - For the transparent floating timer on Wayland/KDE: `Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint` + `WA_TranslucentBackground`, retro SNES beveled `×` Close All button, and KDE Global Shortcuts (or a lightweight `evdev` listener if the user is in the `input` group) for `F6` Start/Pause and `F7` Reset.
- **Window Snapping on Bazzite (KDE Plasma 6 / Wayland):**
  - Use **KWin Window Rules** (`~/.config/kwinrulesrc` + `qdbus6 org.kde.KWin /KWin reconfigure`) or a small KWin script to snap the Emulator to the left ~61% of the primary monitor, PopTracker to the right ~39%, and the Timer to the bottom-right of the Emulator window.

---

## 5. Folder Structure to Create on Bazzite
```text
~/Games/SNES Randomizers/
├── A Link to the Past/
├── Soul Blazer/
├── Mega Man X/
├── Super Mario World/
├── Illusion of Gaia/
├── rando_launcher.py
├── rando_timer.py
├── rando-launcher.png
├── install_linux.sh
├── update_linux.sh
├── requirements.txt
└── launcher-prefs.json
```


---

## 6. Latest Features to Include in the Bazzite Port
Make sure to include all 3 phases from the Windows reference scripts (`SNES-Rando-Launcher.ps1`, `SNES-Timer.ps1`, `roll_alttpr.py`, `alttpr-presets.json`):
- **One-Click ALTTPR Seed Roller (`roll_alttpr.py` works cross-platform on Linux too!):** `pip install pyz3r`, update `base_rom` / `output_dir` in `alttpr-presets.json`, default sprite **`Celes` (FF6)**, Quickswap ON, MSU-1 Resume ON, triggered from a **`Roll Seed`** button in the launcher header.
- **Run History & PB Tracker (`runs.json`):** **`F8`** / right-click *Save Run* on the timer (flashes gold) + **`History`** dialog in the launcher showing PB, average, and full clear log.
- **MSU-1 Custom Soundtrack Selector (`~/Games/SNES Randomizers/MSU-1 Packs/`):** `None`, `Random Installed Pack`, or any pack subfolder—uses zero-space Linux symlinks/hardlinks (`os.symlink`/`os.link`) matching `<RomBase>.msu` and `<RomBase>-<track>.pcm` and cleans up via `.msu-active.json`.
- **Archipelago Multiworld Quick-Launcher (`Archipelago` button + `ap-rooms.json`):** Saves rooms (`host:port`, slot, optional password, ROM, AP PopTracker pack, MSU-1 pack, optional **Web Room / Tracker URL** opened via `xdg-open`), pre-fills `at_uri`/`at_slot` in `~/.config/PopTracker/PopTracker.json`, and launches Linux `ArchipelagoSNIClient` pre-connected.

---

## 7. Proven Linux / KDE Plasma 6 Port & Fixes (Already Included in This Repo!)
The working Linux/KDE Plasma 6 Wayland port (`rando_launcher.py`, `rando_timer.py`, `kwin_snap.py`, `rando-launcher.png`, `install_linux.sh`, `update_linux.sh`) is now committed directly in this repo from the Steam Deck session! When setting up on **Bazzite (KDE Plasma 6 / Wayland)**, reuse those scripts and keep all of these proven fixes:

1. **RetroArch Core MUST Be `bsnes_mercury_balanced_libretro.so` for SNI Auto-Tracking:**
   - Both `snes9x_libretro.so` and regular `bsnes_libretro.so` return `no memory map defined` on RetroArch's `READ_CORE_MEMORY` UDP `55355` command (causing PopTracker's SNES icon to flash green → yellow).
   - Install `bsnes_mercury_balanced_libretro.so` from `https://buildbot.libretro.com/nightly/linux/x86_64/latest/bsnes_mercury_balanced_libretro.so.zip` into `~/.var/app/org.libretro.RetroArch/config/retroarch/cores/`.
2. **RetroArch Side-by-Side Override (`--appendconfig retroarch-rando.cfg`):**
   - Leaves normal RetroArch/EmuDeck settings untouched while applying:
     - `network_cmd_enable = "true"`, `network_cmd_port = "55355"`
     - `video_fullscreen = "false"`, `video_windowed_fullscreen = "false"`, `video_window_decorations = "false"`, `pause_nonactive = "false"`
     - `aspect_ratio_index = "21"` (**1:1 PAR** — native SNES `8:7` proportions so Link is never stretched wide)
     - `video_shader_enable = "false"`, `video_smooth = "true"` (clean bilinear smoothing — slightly softer than raw pixels, **no scanlines**)
3. **Background Gamepad Input (SDL2):**
   - Launch RetroArch Flatpak with `--env=SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` so controller input keeps working even when clicking into PopTracker.
4. **Always-on-Top Timer + KDE Panel Auto-Hide (`kwin_snap.py`):**
   - Do **NOT** set `keepAbove = true` on RetroArch or PopTracker—otherwise clicking RetroArch buries the Timer behind it.
   - Instead, hide the KDE Plasma taskbar via `qdbus6 org.kde.plasmashell /PlasmaShell evaluateScript "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'autohide';"` (restoring `'none'` on exit via `.taskbar-restore`), keep RetroArch & PopTracker on Normal layer (`keepAbove = false`, `noBorder = true`), and put **ONLY** the Floating Timer on `keepAbove = true` (AboveLayer) + a `workspace.windowActivated` KWin hook (`snes_rando_timer_pin`).
   - Do not filter out `normalWindow === false` in KWin if BizHawk/Mono is used.
5. **PySide6 / Qt6 Linux UI Polish (`rando_launcher.py`, `rando_timer.py`):**
   - Call `app.setStyle("Fusion")` + a dark `QPalette` before `app.setStyleSheet(...)` so KDE Breeze does not override QSS button fills (e.g., turning `Close All` white).
   - Escape literal `&` as `&&` in Qt button text (`"Launch && Snap"`, `"Roll && Patch Seed"`) to avoid mnemonic underscores.
   - In `rando_timer.py`'s `paintEvent`, set `painter.setBrush(Qt.BrushStyle.NoBrush)` before `painter.drawRect(r)` on the retro SNES purple `×` button so the timer's text brush doesn't fill over the button face.
   - Use `self.hide()` + `QTimer.singleShot(1500, ...)` before `QApplication.instance().quit()` so the launcher never exits before spawning SNI, PopTracker, Timer, and KWin Snap.
6. **PopTracker `v0.36.0+` & Display Auto-Detection:**
   - Use PopTracker `v0.36.0+` AppImage, launched from `~` with `VIRTUAL_ENV` stripped from env.
   - On Bazzite desktop monitors (`≥ 1600px` wide), `Auto` layout automatically uses **Docked Side-by-Side (`61%` Emulator Left | `39%` PopTracker Right)**; on Steam Deck handheld (`1280×800`), it uses **`376×800` PopTracker Left | `904×800` RetroArch Right** with a vertical stacked ALttP `user-override`.
   - `rando_timer.py` also includes a global Steam Deck raw HID grip listener (`R4` Start/Pause, `R5` Reset, `L4` Save Run) that gracefully no-ops on desktop PCs without a Steam Deck controller.
