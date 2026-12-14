# SNES Randomizer Launcher — Home Windows PC Setup Spec

> **How to use this file on your home Windows PC:**
> Clone this repo (`git clone https://github.com/mwgit993/snes-randomizer-launcher.git`), open it in Antigravity, and say:
> *"Read `WINDOWS_SETUP_SPEC.md` and set up this SNES Randomizer Launcher on my home Windows PC."*

---

## 1. What's Already Ready in This Repo
- `SNES-Rando-Launcher.ps1` — Dark obsidian / SNES-indigo WinForms launcher with custom dark title bar, auto-discovery of all installed SNES PopTracker packs, smart ROM-to-pack matching, and remembered per-game pack preferences (`launcher-prefs.json`).
- `SNES-Timer.ps1` — Borderless transparent always-on-top `00:00` (`H:MM:SS` ≥ 1h) timer with `F6` Start/Pause, `F7` Reset, and a retro 16-bit SNES beveled `×` **Close All** button.
- `snes-rando.ico` — Custom 64×64 SNES 4-button diamond icon.

## 2. Machine-Specific Setup Steps for Antigravity
1. **Locate or Install Core Tools on This PC:**
   - **Snes9x-nwa** (`snes9x-emunwa` x64 from `https://github.com/Skarsnik/snes9x-emunwa/releases`):
     - In `snes9x.conf`, ensure `[EmuNetworkAccess]` has **`Enabled = ON`** (listens on port `48879` / `0xbeef` for zero-Lua SNI auto-tracking).
     - After mapping a controller D-pad (`POV`), also map all 4 diagonals (`Joypad1:Left+Up = (J1)POV Up Left`, `Right+Up = (J1)POV Up Right`, `Right+Down = (J1)POV Dn Right`, `Left+Down = (J1)POV Dn Left`) so 8-way movement works cleanly.
   - **PopTracker** (`https://github.com/black-sliver/PopTracker/releases`, `v0.36.0+`).
     - Recommended native ALTTPR pack: [`StripesOO7/alttp-ap-poptracker-pack`](https://github.com/StripesOO7/alttp-ap-poptracker-pack/releases) (`uid: ap_alltp`, variant **`Map Tracker - SNES`**) — true No Glitches logic, Keysanity, zero Lua errors, native SNI auto-tracking.
     - Drop any additional SNES packs (Soul Blazer, Mega Man X, Super Mario World, Illusion of Gaia, etc.) into `PopTracker/packs/` — the launcher auto-discovers them automatically.
   - **SNI** (`sni.exe` from `https://github.com/alttpo/sni/releases` or Archipelago's `SNI` folder).
   - **DS4Windows** *(only needed if using a Bluetooth PS4/DualShock 4 controller with Snes9x)*: `schmaldeo/DS4Windows` x64 + one-time ViGEmBus driver install.
2. **Update Paths & Monitor Split in `SNES-Rando-Launcher.ps1`:**
   - Update `$BaseDir`, `$EmuExe`, `$PopTrackerExe`, `$PopPacksDir`, `$EmoPacksDir`, `$SniExe`, and `$Ds4Exe` to match this PC's paths.
   - Detect the primary monitor's `WorkingArea` and adjust the default left/right split width (on `2560×1400`, `1569px` Snes9x + `991px` PopTracker; on `1920×1080`, ~`1170px` Snes9x + ~`750px` PopTracker keeps the same clean SNES aspect ratio).
   - Update `$AnchorRight` / `$AnchorBottom` default in `SNES-Timer.ps1` to match.
3. **Compile Native `SNES Randomizer Launcher.exe` (Zero Console Flash + Custom Taskbar Icon):**
   - Compile a lightweight C# WinExe stub with `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe /optimize+ /win32icon:snes-rando.ico /out:"SNES Randomizer Launcher.exe"` that invokes `powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "SNES-Rando-Launcher.ps1"` (passing `-RomPath "<arg>" -NoDialog` when a `.sfc`/`.smc` is dropped onto it).
   - `SNES-Rando-Launcher.ps1` already calls `SetCurrentProcessExplicitAppUserModelID("SNES.Randomizer.Launcher")` + `WM_SETICON` so the taskbar shows the custom SNES icon instead of PowerShell.
4. **Create Clean Game Subfolders:**
   - `A Link to the Past/`, `Soul Blazer/`, `Mega Man X/`, `Super Mario World/`, `Illusion of Gaia/`.


---

## 5. Latest Features Included in Repo (Keep All of These!)
- **One-Click ALTTPR Seed Roller (`roll_alttpr.py` + `alttpr-presets.json`):** Uses `pyz3r` to roll seeds on `alttpr.com` and patch the base JP v1.0 ROM with **Celes (FF6)** default sprite, **Item Quickswap**, and **MSU-1 Resume** (`Roll Seed` button in launcher header).
- **Run History & PB Tracker (`runs.json`):** Press **`F8`** (or right-click timer → *Save Run*) to log clear times with a gold flash; **`History`** button in launcher shows total runs, fastest PB, average time, and run table.
- **MSU-1 Custom Soundtrack Selector (`MSU-1 Packs/`):** Dropdown with `None`, `Random Installed Pack`, or any subfolder containing `.pcm` tracks—injects via zero-disk-space NTFS hardlinks and auto-cleans old links.
- **Archipelago Multiworld Quick-Launcher (`Archipelago` button + `ap-rooms.json`):** Saves multiple AP rooms (`host:port`, slot name, optional password, ROM, AP PopTracker pack, MSU-1 pack, and optional **Web Room / Tracker URL** that opens in your browser on launch), launches `ArchipelagoSNIClient` pre-connected, and pre-fills `at_uri` + `at_slot` in `PopTracker.json`.
