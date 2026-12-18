# SNES Randomizer Launcher — Cross-Device ROM & Save Sync Setup (Syncthing)

> **How to use this file on your Steam Deck or Windows PC:**
> - **Fresh setup:** Tell Antigravity: *"Pull the latest changes in my `randolauncher` repo, read `SYNC_SETUP_SPEC.md`, and set up Syncthing + ROM/Save sync to pair with my Bazzite PC."*
> - **Updating an existing machine (`SNES Rando Sync` → `Rando Sync`):** Read **[UPDATE_EXISTING_MACHINE.md](UPDATE_EXISTING_MACHINE.md)** for the 1-minute migration steps.

---

## 1. Architecture (Zero-Clunk Single Folder)
Instead of syncing 6 scattered folders in Syncthing, **all devices sync ONE single folder** with Syncthing folder ID **`snes-rando-sync`** (Label: **`Rando Sync`**):

```text
Rando Sync/
├── ROMs/
│   ├── A Link to the Past/   (.sfc / .smc)
│   ├── Soul Blazer/
│   ├── Mega Man X/
│   ├── Super Mario World/
│   ├── Illusion of Gaia/
│   └── Base ROMs/            (optional base JP v1.0 ROMs)
├── Saves/                    (.srm saves matching your SNES rando ROMs)
├── Launcher Data/            (smart-merged runs.json, timer-state.json, ap-rooms.json)
└── PopTracker Packs/         (shared .zip tracker packs)
```

`rando_sync.py` (included in this repo) bridges that single folder with each machine's local emulator saves, ROM folders, PopTracker packs, and launcher JSON files:
- **Newest-wins** by file mtime (2s tolerance, timestamps preserved via `shutil.copy2`)
- **Automatic `.bak` backups** in `<SyncDir>/.backups/` before overwriting any older `.srm` save
- **Smart JSON union/newest merge** for `runs.json`, `timer-state.json`, and `ap-rooms.json`
- **Auto-syncs** on Launcher open and when a game session closes (plus manual **Sync Now** in the Launcher's **Sync** dialog)

---

## 2. Primary Hub Device & Paired Devices
- **Primary Hub — Bazzite PC:**
  - **Device Name:** `Bazzite PC`
  - **Syncthing Device ID:** `5GKNAJ5-GY7BAPR-XQBTF7H-IDZCEJ4-ORXMPK5-KAUEF4Z-XRNTPQX-LUZMGQG`
  - **Syncthing Folder ID:** `snes-rando-sync`
  - **Syncthing Folder Label:** `Rando Sync`
  - **Bazzite Local Path:** `~/Games/Rando Sync`
- **Paired Device — Steam Deck (Ready to Accept on Bazzite):**
  - **Device Name:** `Steam Deck`
  - **Syncthing Device ID:** `VEF6HWQ-UDUIMO2-IJUI67B-II2CSKG-FBA22MN-HCFXAEQ-ZBJVOPG-4HCLDAK`
  - **Steam Deck Local Path:** `~/Games/Rando Sync`
  - **Quick pair command on Bazzite PC:**
    ```bash
    syncthing cli config devices add --device-id "VEF6HWQ-UDUIMO2-IJUI67B-II2CSKG-FBA22MN-HCFXAEQ-ZBJVOPG-4HCLDAK" --name "Steam Deck"
    syncthing cli config folders snes-rando-sync devices add --device-id "VEF6HWQ-UDUIMO2-IJUI67B-II2CSKG-FBA22MN-HCFXAEQ-ZBJVOPG-4HCLDAK"
    ```
- **Paired Device — Home Windows PC (Ready to Accept on Bazzite):**
  - **Device Name:** `Windows PC`
  - **Syncthing Device ID:** `MUIAHQB-5X37ZXI-ECTAQ6Y-JIKNB6F-6FXIEDB-6XIE7F2-ZTAZE47-4OZYBQN`
  - **Windows Local Path:** `C:\Users\matth\Documents\Rando Sync`
  - **Quick pair command on Bazzite PC:**
    ```bash
    syncthing cli config devices add --device-id "MUIAHQB-5X37ZXI-ECTAQ6Y-JIKNB6F-6FXIEDB-6XIE7F2-ZTAZE47-4OZYBQN" --name "Windows PC"
    syncthing cli config folders snes-rando-sync devices add --device-id "MUIAHQB-5X37ZXI-ECTAQ6Y-JIKNB6F-6FXIEDB-6XIE7F2-ZTAZE47-4OZYBQN"
    ```

---

## 3. Setup Instructions for Steam Deck (SteamOS / KDE Plasma 6)
1. **Pull latest repo updates** into `~/Games/SNES Randomizers` (brings in `rando_sync.py`, `ap-overlay.py`, updated `rando_launcher.py`, `rando_timer.py`, and `kwin_snap.py`) and run `./install_linux.sh`.
2. **Install `websockets`** into the launcher's `.venv` (`pip install websockets`) so `ap-overlay.py` works too.
3. **Install & enable Syncthing** (via `syncthing` binary, `brew`, or Flatpak `me.kozec.syncthingtk` / user systemd service `syncthing.service` running `syncthing serve --no-browser --no-restart`).
4. **Create & register the single folder** `~/Games/Rando Sync` with exact folder ID `snes-rando-sync` and label `Rando Sync`:
   ```bash
   mkdir -p ~/Games/"Rando Sync"
   syncthing cli config folders add --id "snes-rando-sync" --label "Rando Sync" --path "$HOME/Games/Rando Sync"
   ```
5. **Pair with the Bazzite PC:**
   ```bash
   syncthing cli config devices add --device-id "5GKNAJ5-GY7BAPR-XQBTF7H-IDZCEJ4-ORXMPK5-KAUEF4Z-XRNTPQX-LUZMGQG" --name "Bazzite PC"
   syncthing cli config folders snes-rando-sync devices add --device-id "5GKNAJ5-GY7BAPR-XQBTF7H-IDZCEJ4-ORXMPK5-KAUEF4Z-XRNTPQX-LUZMGQG"
   ```
6. **Print this Steam Deck's Device ID** (`syncthing cli show system`) so the user can accept the connection on Bazzite (or in Syncthing Web UI at `http://127.0.0.1:8384` -> Accept Bazzite/Deck prompt).
7. **Run initial sync:** `python3 ~/Games/"SNES Randomizers"/rando_sync.py` and verify it completes cleanly.

---

## 4. Setup Instructions for Windows PC
1. **Pull latest repo updates** into `C:\Users\<User>\Documents\SNES Randomizers` (brings in `rando_sync.py` and `ap-overlay.py`).
2. **Install Syncthing for Windows** (`winget install Syncthing.Syncthing` or SyncTrayzor) and configure it to start automatically on login (silent background service).
3. **Create & register the single folder** `C:\Users\<User>\Documents\Rando Sync` with exact folder ID `snes-rando-sync` and label `Rando Sync`.
4. **Pair with the Bazzite PC** using Device ID:
   `5GKNAJ5-GY7BAPR-XQBTF7H-IDZCEJ4-ORXMPK5-KAUEF4Z-XRNTPQX-LUZMGQG`
   and share folder `snes-rando-sync` with it.
5. **Verify `rando_sync.py` on Windows:**
   - `rando_sync.py` automatically detects Windows `Documents\Rando Sync` and Snes9x-nwa's `Saves` directory (`snes9x-*/Saves`).
   - Optionally wire a `Sync` button / auto-sync call (`python rando_sync.py`) into `SNES-Rando-Launcher.ps1` on open and on Close All.
6. **Print the Windows PC's Device ID** so the user can accept the pairing on Bazzite (`http://127.0.0.1:8384`).

---

## 5. Also Included in This Update (Bonus)
- **`ap-overlay.py`:** Live click-through transparent Archipelago item & hint toast overlay integrated into the launcher's **Archipelago** dialog (with **Preview Toasts** button and filter options).
- **Global KDE Plasma 6 timer hotkeys (`F6` / `F7` / `F8`)** via `org.kde.kglobalaccel` D-Bus in `rando_timer.py` + HiDPI crisp font rendering.
- **PopTracker ALttP `user-override`** notes: right-justified horizontal Items + stacked full-size Light World / Dark World maps with Settings in its own tab.
