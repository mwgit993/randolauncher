# Windows Setup Guide (Rando Launcher)

This guide walks you through setting up **Rando Launcher** on Windows 10 or 11 from scratch — no coding experience required.

---

## Step 1: Install Python
1. Download **Python 3.12** from [python.org/downloads](https://www.python.org/downloads/).
2. Run the installer.
3. **Important:** On the very first screen, check the box at the bottom that says **"Add python.exe to PATH"**, then click **Install Now**.

---

## Step 2: Download Rando Launcher
Pick whichever option is easiest for you:

### Option A — Download ZIP (No Git needed)
1. Go to [github.com/mwgit993/randolauncher](https://github.com/mwgit993/randolauncher).
2. Click the green **`<> Code`** button → **Download ZIP**.
3. Extract the zip into `Documents\Rando Launcher\randolauncher`.

### Option B — Clone with Git (Easy 1-command updates later)
Open **PowerShell** (Start Menu → type `PowerShell`) and run:
```powershell
mkdir "$HOME\Documents\Rando Launcher" -Force
cd "$HOME\Documents\Rando Launcher"
git clone https://github.com/mwgit993/randolauncher.git
```
*(To update later, just open PowerShell in that folder and run `git pull`.)*

---

## Step 3: Install Required Python Packages
Open **PowerShell** and run:
```powershell
pip install PySide6 pyz3r websockets
```

---

## Step 4: First Launch & 1-Click Tool Setup
1. In PowerShell, start the launcher:
   ```powershell
   cd "$HOME\Documents\Rando Launcher\randolauncher"
   python rando_launcher.py
   ```
2. Click **Settings** (gear icon) → click **Install Missing...** (or **Setup Check**).
3. Click **Download** next to any tool without a green checkmark:
   - **RetroArch** *(Recommended emulator — handles all 9 consoles and downloads cores automatically)*
   - **PopTracker** *(Item & map tracker)*
   - **SNI Auto-Tracker** *(Connects SNES games to PopTracker & Archipelago)*
   - **Archipelago** *(Needed for Archipelago solo & multiworld games)*
4. When installers finish, click **Re-Check** until everything shows a green **✓ Ready**.

---

## Step 5: Link Your Clean Base ROMs (One Time)
To roll randomizer seeds or patch Archipelago games automatically:
1. Click **Base ROM Vault...** on the main screen (or inside the **Archipelago** window).
2. Click **Scan Folder...** and pick the folder where you keep your clean, unpatched ROMs (or click **Browse...** next to individual games).
3. That's it! Rando Launcher saves your base ROM paths and syncs them with Archipelago automatically.

---

## Optional: Create a Clean Desktop Shortcut (No Black Terminal Window)
1. Right-click your Desktop → **New → Shortcut**.
2. Paste this as the location (adjust the folder path if you put it elsewhere):
   ```text
   pythonw.exe "%USERPROFILE%\Documents\Rando Launcher\randolauncher\rando_launcher.py"
   ```
3. Name it **Rando Launcher** and click **Finish**.
4. Right-click the new shortcut → **Properties** → **Change Icon...** → browse to `rando-launcher.ico` inside the `randolauncher` folder.

---

## Optional: Cross-Device Save & ROM Sync
Only needed if you play on multiple machines (e.g., Windows PC + Steam Deck / Bazzite):
- Open **Settings → General**, check **Enable Cross-Device ROM & Save Sync**, and follow [SYNC_SETUP_SPEC.md](SYNC_SETUP_SPEC.md).
