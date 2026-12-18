# Linux Setup Guide (Steam Deck, Bazzite & KDE Plasma)

**Steam Deck (SteamOS)** and **Bazzite** use the exact same setup — both are KDE Plasma 6 Linux systems with Flatpak. Follow these steps once and you're ready to play across all 9 consoles.

---

## Step 1: Open a Terminal
- **Steam Deck:** Hold the Power button → **Switch to Desktop**, then open **Konsole** from the Start Menu.
- **Bazzite / Linux Desktop:** Open **Konsole** (or your terminal app).

---

## Step 2: Download Rando Launcher
Run these commands in Konsole:
```bash
mkdir -p "$HOME/Games/Rando Launcher"
cd "$HOME/Games/Rando Launcher"
git clone https://github.com/mwgit993/randolauncher.git
```
*(To update later, run `git -C "$HOME/Games/Rando Launcher/randolauncher" pull`.)*

---

## Step 3: Set Up Python Environment
Using a local `.venv` keeps everything self-contained and survives SteamOS/Bazzite OS updates:
```bash
cd "$HOME/Games/Rando Launcher"
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip PySide6 pyz3r websockets
```

---

## Step 4: First Launch & 1-Click Tool Setup
1. Start the launcher:
   ```bash
   "$HOME/Games/Rando Launcher/.venv/bin/python" "$HOME/Games/Rando Launcher/randolauncher/rando_launcher.py"
   ```
2. Click **Settings** → **Install Missing...** (or **Setup Check**).
3. Click the install button next to any tool without a green checkmark:
   - **RetroArch** *(Installs via Flatpak — cores for SNES, N64, GBA, DS, NES, GB/GBC, Genesis, Master System, and PS1 download automatically on first launch!)*
   - **PopTracker** *(Downloads the Linux AppImage)*
   - **SNI Auto-Tracker** *(Downloads the Linux SNI binary)*
   - **Archipelago** *(Downloads the Linux AppImage)*
4. Click **Re-Check** until all 4 tools show a green **✓ Ready**.

---

## Step 5: Link Your Clean Base ROMs (One Time)
1. Click **Base ROM Vault...** on the main screen (or inside the **Archipelago** window).
2. Click **Scan Folder...** and pick the folder where your clean base ROMs are stored.
3. Click **Done** — you can now roll seeds and patch Archipelago games with 1 click.

---

## Step 6: Create a Desktop & App Menu Shortcut
Paste this block into Konsole to add **Rando Launcher** with its custom icon to your Desktop and Start Menu:
```bash
cat <<EOF > "$HOME/.local/share/applications/rando-launcher.desktop"
[Desktop Entry]
Type=Application
Name=Rando Launcher
Comment=Multi-Console Randomizer & Archipelago Launcher
Exec="$HOME/Games/Rando Launcher/.venv/bin/python" "$HOME/Games/Rando Launcher/randolauncher/rando_launcher.py"
Icon=$HOME/Games/Rando Launcher/randolauncher/rando-launcher.png
Terminal=false
Categories=Game;
StartupWMClass=rando-launcher
EOF
cp "$HOME/.local/share/applications/rando-launcher.desktop" "$HOME/Desktop/Rando Launcher.desktop"
chmod +x "$HOME/.local/share/applications/rando-launcher.desktop" "$HOME/Desktop/Rando Launcher.desktop"
```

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
