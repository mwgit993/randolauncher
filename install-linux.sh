#!/usr/bin/env bash
set -e

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$BASE_DIR/randolauncher"
if [ ! -f "$REPO_DIR/rando_launcher.py" ] && [ -f "$BASE_DIR/rando_launcher.py" ]; then
    REPO_DIR="$BASE_DIR"
fi

echo "=================================================="
echo "  Rando Launcher - Linux / Steam Deck Setup"
echo "=================================================="
echo "Install folder: $BASE_DIR"
echo ""

echo "[1/3] Creating local Python virtual environment (.venv)..."
python3 -m venv "$BASE_DIR/.venv"
"$BASE_DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
if [ -f "$REPO_DIR/requirements.txt" ]; then
    "$BASE_DIR/.venv/bin/pip" install -r "$REPO_DIR/requirements.txt"
else
    "$BASE_DIR/.venv/bin/pip" install PySide6 pyz3r websockets Pillow
fi

echo "[2/3] Creating Desktop & Application Menu shortcuts..."
mkdir -p "$HOME/.local/share/applications" "$HOME/Desktop"
DESKTOP_FILE="$HOME/.local/share/applications/rando-launcher.desktop"
cat <<EOF > "$DESKTOP_FILE"
[Desktop Entry]
Type=Application
Name=Rando Launcher
Comment=Multi-Console Randomizer & Archipelago Launcher
Exec="$BASE_DIR/.venv/bin/python" "$REPO_DIR/rando_launcher.py"
Icon=$REPO_DIR/rando-launcher.png
Terminal=false
Categories=Game;
StartupWMClass=rando-launcher
EOF
cp "$DESKTOP_FILE" "$HOME/Desktop/Rando Launcher.desktop"
chmod +x "$DESKTOP_FILE" "$HOME/Desktop/Rando Launcher.desktop"

echo "[3/3] Setup complete! Launching Rando Launcher..."
nohup "$BASE_DIR/.venv/bin/python" "$REPO_DIR/rando_launcher.py" >/dev/null 2>&1 &
echo "Done! You can now launch Rando Launcher from your Desktop or Start Menu."
