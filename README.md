# Rando Launcher

Cross-platform, multi-console randomizer launcher for **Windows**, **Bazzite (Linux / KDE Plasma 6)**, and **Steam Deck (SteamOS)** — built with **PySide6 (Qt6)**.

Supports **82 retro randomizer games across 9 consoles** (**SNES, N64, GBA, Nintendo DS, NES, GB/GBC, Sega Genesis, Master System, and PlayStation 1**) with **67 built-in Seed Rollers**, a full **4-tab Archipelago Multiworld & Solo Hub**, **RetroArch** auto-core management, **PopTracker** auto-tracking, **SNI** integration, side-by-side window snapping, a transparent **`00:00`** floating timer, and optional cross-device save/ROM sync.

---

## Key Features

### Multi-Console Game Library & Seed Rolling
- **82 Games Across 9 Consoles:** Visual box-art library with console filter pills, search, and **★ Favorites** pinned to the top.
- **67 Built-in Roll Seed Dialogs:**
  - **A Link to the Past** (`alttpr.com` via `pyz3r`) with all **513 official custom sprites** in a searchable dropdown, Quickswap, MSU-1 resume, and customizer options.
  - **Super Metroid** (VARIA Randomizer via `pyz3r` + built-in pure-Python IPS patcher).
  - **65 Archipelago Games** (bundled + 38 custom `.apworld` worlds with automatic on-demand download & multi-console ROM patching).
- **Simple / More Options / All Options:** Every Roll Seed and Archipelago YAML dialog groups options cleanly into **Simple**, **More Options**, and **All Options** detail tiers, plus **Reset Defaults**.
- **Base ROM Vault:** Link your clean base ROMs once per game (with automatic folder scanner and Archipelago `host.yaml` sync) for one-click patching across all consoles.

### 4-Tab Archipelago Hub (`archipelago_hub.py` + `ap_manager.py`)
1. **Create YAML:** Pick any of the 67 AP-ready games using the visual **Browse AP Games** box-art picker, configure **Simple / More Options / All Options**, save/load reusable **YAML Presets**, and export `.yaml` files for friends.
2. **Host Multiworld:** Drag-and-drop friends' `.yaml` files to zip for `archipelago.gg` or generate locally with Archipelago.
3. **Join Multiworld:** Auto-detects `archipelago.gg/room/...` links from your clipboard, fetches players, highlights your saved slot, auto-picks the matching PopTracker pack & RetroArch core, and offers 1-click **Patch & Launch**.
4. **Solo / Multi-Game AP:** Play Archipelago completely solo — check **1 game** for a pure 1-person solo AP run, or **2–4+ games** for your own linked **Solo Multiworld** with per-game option customization and automatic background `ArchipelagoServer` (`localhost:38281`).
- **Built-in `.apworld` Manager:** View installed custom worlds & versions, 1-click **Install / Update**, **Install All Missing**, or drag-and-drop local `.apworld` files.
- **Live Archipelago Overlay (`ap-overlay.py`):** Translucent click-through item/hint toast stack with a live check-progress bar (`64 / 216 checks`), configurable corner (**Top-Right / Top-Left / Bottom-Right / Bottom-Left / Off**) and message duration (**2–30s**), plus `!hint` IPC (`ap-overlay.py --send-hint`).

### Emulator, Tracker & Layout Stack
- **RetroArch (`bsnes-mercury`) Default on All Platforms:** Automatically selects and downloads the matching Libretro core per console (`bsnes_mercury_balanced`, `mupen64plus_next`, `mgba`, `melonds`, `mesen`, `gambatte`, `genesis_plus_gx`, `swanstation`), with live shader/video filter preview in **Settings → Video & Filters**. (Also supports Snes9x-nwa and BizHawk.)
- **PopTracker & SNI Auto-Tracking:** Auto-discovers installed PopTracker packs (`.zip` & folders, JSONC-safe), remembers per-game pack preferences, and auto-installs missing packs directly from the Game Library.
- **MSU-1 Custom Soundtracks:** Zero-space hardlinked MSU-1 pack switching (`None`, `Random`, or any installed pack).
- **Side-by-Side Window Snapping (`kwin_snap.py` + `split_editor.py`):** Interactive drag-to-resize split barrier for Handheld (1280×800), Docked, and Desktop monitors, automatically keeping Archipelago clients tucked behind PopTracker & RetroArch.
- **Transparent Floating Timer (`rando_timer.py`):** Always-on-top `00:00` timer (`F6` Start/Pause, `F7` Reset, `F8` Save Run to PB History, Steam Deck grip hotkeys, and a retro `×` **Close All** button).
- **Couch & Steam Deck CLI Flags:**
  - `rando_launcher.py --resume-last` — one-click jump back into your most recent active run.
  - `rando_launcher.py --close-all` — tear down the entire stack, wait for SRAM flush, and sync saves.

### Optional Cross-Device Sync (`rando_sync.py`)
- **Opt-in via Settings → General** (`Enable Cross-Device ROM & Save Sync`).
- Bridges one single **`Rando Sync`** folder (via Syncthing, OneDrive, Google Drive, or USB) across Windows, Bazzite, and Steam Deck:
  - Auto-pull on Launch with a **Save-Conflict Guardrail** (`Keep Local Save` vs. `Pull Cloud Save`).
  - Auto-push on **Close All** (after a 500 ms SRAM flush delay).
  - Syncs patched ROMs, `.srm`/`.sav` saves (with `.backups/`), Active Session Bundles, PopTracker packs, custom `.apworld` files, saved YAML presets, local `.archipelago`/`.apsave` server saves, and run history.

---

## Quick Start

### Requirements
- **Python 3.11+** with **PySide6**, **pyz3r**, and **websockets**:
  ```bash
  pip install PySide6 pyz3r websockets
  ```
- **Tools** (auto-checked & 1-click downloadable from **Settings → Setup Check**):
  - **RetroArch** (Recommended on Windows, Bazzite, and Steam Deck)
  - **PopTracker**
  - **SNI** (for SNES auto-tracking)
  - **Archipelago** (for solo & multiworld AP rolling/patching)

### Launch
```bash
python rando_launcher.py
```
On Windows, you can also launch via the compiled **`Rando Launcher.exe`** wrapper (uses `rando-launcher.ico`).

---

## Project Structure

| File | Purpose |
|---|---|
| `rando_launcher.py` | Main PySide6 launcher UI, `--resume-last` / `--close-all` CLI, and stack orchestrator |
| `rando_timer.py` | Transparent always-on-top floating timer with PB saving & Close All |
| `game_catalog.py` & `games.json` | 82-game / 9-console visual box-art catalog, favorites, and PopTracker pack installer |
| `seed_roller.py` & `ap_roller_specs.json` | 67 built-in Seed Rollers (ALTTPR, VARIA, and multi-console Archipelago) + `alttpr_sprites.json` |
| `archipelago_hub.py` & `ap_manager.py` | 4-tab Archipelago Hub (Create YAML, Host, Join, Solo / Multi-Game AP) & `.apworld` Manager |
| `ap-overlay.py` | Live transparent Archipelago toast overlay, check progress bar, and `!hint` IPC |
| `base_rom_vault.py` | Base ROM Vault, folder auto-scanner, and Setup Check tool installer |
| `emulator_settings.py` | Tabbed Settings dialog, live video filter preview, and `machine_paths.json` OS abstraction |
| `kwin_snap.py` & `split_editor.py` | Side-by-side window snapping (KDE Plasma 6 / Wayland & Windows) and visual split editor |
| `rando_sync.py` | Opt-in cross-device ROM, save, Active Session Bundle, and `.apworld` sync engine |
| `core/` & `ui/` | Shared paths, process/launch backend, dark obsidian theme (`DARK_QSS`), and secondary dialogs |

---

## Platform & Sync Guides
- **[WINDOWS_SETUP_SPEC.md](WINDOWS_SETUP_SPEC.md)** — Windows desktop setup
- **[BAZZITE_PORT_SPEC.md](BAZZITE_PORT_SPEC.md)** — Bazzite (KDE Plasma 6 / Wayland) setup
- **[STEAM_DECK_PORT_SPEC.md](STEAM_DECK_PORT_SPEC.md)** — Steam Deck (Handheld & Docked) setup
- **[SYNC_SETUP_SPEC.md](SYNC_SETUP_SPEC.md)** — Fresh Syncthing + `Rando Sync` setup across devices
- **[UPDATE_EXISTING_MACHINE.md](UPDATE_EXISTING_MACHINE.md)** — Migrating existing machines (`SNES Rando Sync` → `Rando Sync` and updated shortcuts)
