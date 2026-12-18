# Linux Setup Guide (Steam Deck, Bazzite & KDE Plasma)

**Steam Deck (SteamOS)** and **Bazzite** use the exact same setup — both are KDE Plasma 6 Linux systems with Flatpak. Follow these steps once and you're ready to play across all 9 consoles.

---

## Step 1: Download Rando Launcher from Releases
- **Steam Deck:** Hold the Power button → **Switch to Desktop** first.
1. Open your browser and go to the **[Releases Page](https://github.com/mwgit993/randolauncher/releases/latest)**.
2. Download **`Rando-Launcher-v0.1-Linux.tar.gz`** (or the latest Linux `.tar.gz`).
3. Extract it into `~/Games/Rando Launcher` (right-click the archive in Dolphin → **Extract → Extract archive here**, then move the folder to `Games/Rando Launcher`).

---

## Step 2: Run the 1-Click Installer
Open **Konsole** in your extracted `Rando Launcher` folder (in Dolphin, right-click inside the folder → **Open Terminal Here**) and run:
```bash
bash install-linux.sh
```
This automatically:
- Creates a self-contained Python `.venv` (survives SteamOS / Bazzite OS updates)
- Installs `PySide6`, `pyz3r`, and `websockets`
- Adds **Rando Launcher** (with its custom icon) to your **Desktop** and **Application Menu**
- Launches **Rando Launcher**!

---

## Step 3: Install Emulator & Tools (1-Click Setup Check)
1. Inside Rando Launcher, click **Settings** → **Install Missing...** (or **Setup Check**).
2. Click the install button next to any tool without a green checkmark:
   - **RetroArch** *(Installs via Flatpak — cores for SNES, N64, GBA, DS, NES, GB/GBC, Genesis, Master System, and PS1 download automatically on first launch!)*
   - **PopTracker** *(Downloads the Linux AppImage)*
   - **SNI Auto-Tracker** *(Downloads the Linux SNI binary)*
   - **Archipelago** *(Downloads the Linux AppImage)*
3. Click **Re-Check** until all 4 tools show a green **✓ Ready**.

---

## Step 4: Link Your Clean Base ROMs (One Time)
1. Click **Base ROM Vault...** on the main screen (or inside the **Archipelago** window).
2. Click **Scan Folder...** and pick the folder where your clean base ROMs are stored.
3. Click **Done** — you can now roll seeds and patch Archipelago games with 1 click!

---

## Optional Steam Deck & Couch Tips
- **Add to Steam Gaming Mode:** In Desktop Mode, open **Steam → Games → Add a Non-Steam Game...** and pick **Rando Launcher**.
- **One-Click Resume Shortcut:** Add `--resume-last` to the shortcut's Launch Options to boot straight back into your most recent seed.
- **Controller Close-All Chord:** Bind a back paddle or Steam chord to run:
  ```bash
  "$HOME/Games/Rando Launcher/.venv/bin/python" "$HOME/Games/Rando Launcher/randolauncher/rando_launcher.py" --close-all
  ```
- **Steam Deck Timer Grips:** While playing, **R4** starts/pauses the floating timer, **R5** resets it, and **L4** saves your run to PB History.
- **Cross-Device Save & ROM Sync:** Only needed if you switch between multiple PCs/Deck — enable it in **Settings → General → Enable Cross-Device ROM & Save Sync** and see [SYNC_SETUP_SPEC.md](SYNC_SETUP_SPEC.md).
