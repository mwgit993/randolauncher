# Updating Existing Machines (`SNES Rando Sync` → `Rando Sync`)

> **Copy-paste prompt for Antigravity on any existing machine (Bazzite PC, Steam Deck, or Windows PC):**
> *"Pull the latest changes in my `randolauncher` repo, read `UPDATE_EXISTING_MACHINE.md`, and migrate this machine's sync folder from `SNES Rando Sync` to `Rando Sync` (including Syncthing, `machine_paths.json`, and `launcher-prefs.json`) without losing any saves."*

---

## What Changed
- The default sync folder name is now **`Rando Sync`** instead of `SNES Rando Sync`:
  - **Bazzite / Steam Deck:** `~/Games/Rando Sync`
  - **Windows:** `C:\Users\<User>\Documents\Rando Sync`
- The Syncthing **Folder ID** stays **`snes-rando-sync`** so all paired devices stay connected without re-pairing! Only the local folder path and display label (`Rando Sync`) change.
- **Default Emulator:** RetroArch (`bsnes-mercury`) is now the recommended default on all platforms (including Windows).
- **82 Catalog Games & 67 Built-in Roll Seed Dialogs:** Custom `.apworld` files auto-download on demand when you roll a seed.
- **Renamed Main Entrypoints (no longer SNES-specific):**
  - `snes-rando-launcher.py` → **`rando_launcher.py`**
  - `snes-timer.py` → **`rando_timer.py`**
  - `snes-rando.ico` / `snes-rando.png` → **`rando-launcher.ico`** / **`rando-launcher.png`**
  - On Bazzite / Steam Deck, update any `.desktop` or non-Steam shortcut `Exec=` and `Icon=` lines from `snes-rando-launcher.py` / `snes-rando.png` to **`rando_launcher.py`** / **`rando-launcher.png`**.

---

## Steps on Bazzite / Steam Deck (Linux)

1. **Pull latest repo updates:**
   ```bash
   cd ~/Games/"SNES Randomizers"/randolauncher   # or snes-randomizer-launcher
   git pull origin main
   ```

2. **Pause Syncthing briefly, rename the folder on disk, and update Syncthing's path & label:**
   ```bash
   # Rename existing folder (if it exists and target doesn't)
   if [ -d "$HOME/Games/SNES Rando Sync" ] && [ ! -d "$HOME/Games/Rando Sync" ]; then
     mv "$HOME/Games/SNES Rando Sync" "$HOME/Games/Rando Sync"
   fi

   # Update Syncthing folder path & label (keeps existing folder ID 'snes-rando-sync' & all paired devices)
   syncthing cli config folders snes-rando-sync path set "$HOME/Games/Rando Sync"
   syncthing cli config folders snes-rando-sync label set "Rando Sync"
   ```

3. **Update local launcher config files (`machine_paths.json` and `launcher-prefs.json`):**
   - Replace any `"SNES Rando Sync"` string in `machine_paths.json` and `launcher-prefs.json` with `"Rando Sync"` (or open **Settings → Sync** in the launcher and point it to `~/Games/Rando Sync`).
   ```bash
   python3 -c '
   from pathlib import Path
   for p in [
       Path.home() / "Games/SNES Randomizers/machine_paths.json",
       Path.home() / "Games/SNES Randomizers/launcher-prefs.json",
   ]:
       if p.is_file():
           txt = p.read_text(encoding="utf-8")
           if "SNES Rando Sync" in txt:
               p.write_text(txt.replace("SNES Rando Sync", "Rando Sync"), encoding="utf-8")
               print("Updated:", p)
   '
   ```

4. **Verify sync:**
   ```bash
   python3 rando_sync.py
   ```

---

## Steps on Windows (Desktop / Work PC)

1. **Pull latest repo updates:**
   ```powershell
   cd "$HOME\OneDrive\Documents\SNES Randomizers\snes-randomizer-launcher"  # or your randolauncher folder
   git pull origin main
   ```

2. **Rename the sync folder on disk:**
   ```powershell
   if ((Test-Path "$HOME\Documents\SNES Rando Sync") -and -not (Test-Path "$HOME\Documents\Rando Sync")) {
       Rename-Item "$HOME\Documents\SNES Rando Sync" "Rando Sync"
   }
   ```

3. **Update Syncthing (if installed on this PC):**
   - Open Syncthing Web UI (`http://127.0.0.1:8384`) → **Edit** the `snes-rando-sync` folder → set **Folder Label** to `Rando Sync` and **Folder Path** to `C:\Users\<User>\Documents\Rando Sync` → **Save**.
   - *(Or via CLI: `syncthing cli config folders snes-rando-sync path set "$HOME\Documents\Rando Sync"` and `syncthing cli config folders snes-rando-sync label set "Rando Sync"`.)*

4. **Update local launcher config files (`machine_paths.json` and `launcher-prefs.json`):**
   - Replace `"SNES Rando Sync"` with `"Rando Sync"` in `machine_paths.json` and `launcher-prefs.json` (in the launcher's parent folder), or update it in **Settings → Sync**.
   - Also check **Settings → Emulator** and select **RetroArch — bsnes-mercury (SNI Auto-Tracking, Recommended)** if it was previously saved as Snes9x-nwa.

5. **Verify sync:**
   ```powershell
   python rando_sync.py
   ```
