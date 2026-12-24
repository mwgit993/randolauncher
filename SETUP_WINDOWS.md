# Windows Setup Guide (Rando Launcher)

This guide walks you through installing **Rando Launcher** on Windows 10 or 11 — no coding experience required.

---

## Step 1: Install Python
1. Download **Python 3.12** from [python.org/downloads](https://www.python.org/downloads/).
2. Run the installer.
3. **Important:** On the very first screen, check the box at the bottom that says **"Add python.exe to PATH"**, then click **Install Now**.

---

## Step 2: Download Rando Launcher from Releases
1. Go to the **[Releases Page](https://github.com/mwgit993/randolauncher/releases/latest)**.
2. Download **`Rando-Launcher-v0.2-Windows.zip`** (or the latest Windows `.zip`).
3. Right-click the `.zip` → **Extract All...** and extract it to `Documents\Rando Launcher` (or any folder you like).

---

## Step 3: Run the 1-Click Installer
1. Open the extracted folder and double-click **`Install-Windows.bat`**.
2. It will automatically install the required Python packages (`PySide6`, `pyz3r`, `websockets`) and open **Rando Launcher**!
3. Going forward, just double-click **`Rando Launcher.exe`** (you can right-click it → **Send to → Desktop (create shortcut)** for easy access).

---

## Step 4: Install Emulator & Tools (1-Click Setup Check)
1. Inside Rando Launcher, click **Settings** (gear icon) → **Install Missing...** (or **Setup Check**).
2. Click **Download** next to any tool without a green checkmark:
   - **RetroArch** *(Recommended emulator — handles all 9 consoles and downloads cores automatically)*
   - **PopTracker** *(Item & map tracker)*
   - **SNI Auto-Tracker** *(Connects SNES games to PopTracker & Archipelago)*
   - **Archipelago** *(Needed for Archipelago solo & multiworld games)*
3. When installers finish, click **Re-Check** until everything shows a green **✓ Ready**.

---

## Step 5: Link Your Clean Base ROMs (One Time)
To roll randomizer seeds or patch Archipelago games automatically:
1. Click **Base ROM Vault...** on the main screen (or inside the **Archipelago** window).
2. Click **Scan Folder...** and pick the folder where you keep your clean, unpatched ROMs (or click **Browse...** next to individual games).
3. Click **Done** — you're ready to play!

---

## Optional: Cross-Device Save & ROM Sync
Only needed if you play on multiple machines (e.g., Windows PC + Steam Deck / Bazzite):
- Open **Settings → General**, check **Enable Cross-Device ROM & Save Sync**, and follow [SYNC_SETUP_SPEC.md](SYNC_SETUP_SPEC.md).
