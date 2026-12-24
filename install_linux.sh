#!/usr/bin/env bash
set -euo pipefail

# Rando Launcher — Linux / Steam Deck / Bazzite Installer & Shortcut Sync
# Usage:
#   ./install_linux.sh                  # Full setup: venv + deps + .desktop shortcuts
#   ./install_linux.sh --shortcuts-only # Only regenerate .desktop shortcuts & permissions

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
REPO_DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
SHORTCUTS_ONLY=false

if [[ "${1:-}" == "--shortcuts-only" ]]; then
    SHORTCUTS_ONLY=true
fi

LAUNCHER_PY="$REPO_DIR/rando_launcher.py"
ICON_PNG="$REPO_DIR/rando-launcher.png"
VENV_DIR="$REPO_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
VENV_PIP="$VENV_DIR/bin/pip"
UPDATE_SH="$REPO_DIR/update_linux.sh"

# Ensure runnable scripts have +x
chmod +x \
    "$LAUNCHER_PY" \
    "$REPO_DIR/rando_timer.py" \
    "$REPO_DIR/ap-overlay.py" \
    "$REPO_DIR/kwin_snap.py" \
    "$REPO_DIR/install_linux.sh" \
    "$UPDATE_SH" 2>/dev/null || true

if [[ "$SHORTCUTS_ONLY" == false ]]; then
    if [[ ! -x "$VENV_PYTHON" ]]; then
        echo "Creating Python virtual environment at $VENV_DIR..."
        python3 -m venv "$VENV_DIR"
    fi

    if [[ -f "$REPO_DIR/requirements.txt" ]]; then
        echo "Installing Python dependencies from requirements.txt..."
        "$VENV_PIP" install --upgrade pip >/dev/null 2>&1 || true
        "$VENV_PIP" install -r "$REPO_DIR/requirements.txt"
    fi
fi

# Resolve Python binary for .desktop Exec= (prefer repo .venv, then parent .venv, fallback to system python3)
PARENT_VENV_PYTHON="$(dirname "$REPO_DIR")/.venv/bin/python"
if [[ -x "$VENV_PYTHON" ]]; then
    EXEC_PYTHON="$VENV_PYTHON"
elif [[ -x "$PARENT_VENV_PYTHON" ]]; then
    EXEC_PYTHON="$PARENT_VENV_PYTHON"
else
    EXEC_PYTHON="$(command -v python3)"
fi

APPS_DIR="$HOME/.local/share/applications"
LOCAL_BIN="$HOME/.local/bin"
DESKTOP_DIR="$HOME/Desktop"
mkdir -p "$APPS_DIR" "$LOCAL_BIN"

# Keep ~/.local/bin/update-rando-launcher.sh symlinked to the tracked updater
ln -sfn "$UPDATE_SH" "$LOCAL_BIN/update-rando-launcher.sh"

# Remove legacy broken .desktop menu entry if present
rm -f "$APPS_DIR/snes-rando-launcher.desktop"

write_launcher_desktop() {
    local target="$1"
    cat > "$target" <<EOF
[Desktop Entry]
Type=Application
Name=Rando Launcher
Comment=Rando Launcher with PopTracker, SNI Auto-Tracking, and Floating Timer
Exec="$EXEC_PYTHON" "$LAUNCHER_PY"
Path=$REPO_DIR
Icon=$ICON_PNG
StartupWMClass=rando-launcher
Terminal=false
Categories=Game;Emulator;
StartupNotify=true
EOF
    chmod +x "$target"
}

write_updater_desktop() {
    local target="$1"
    cat > "$target" <<EOF
[Desktop Entry]
Type=Application
Name=Update Rando Launcher
Comment=Pull the latest Rando Launcher updates from GitHub
Exec="$UPDATE_SH"
Path=$REPO_DIR
Icon=$ICON_PNG
Terminal=false
Categories=Game;Utility;
StartupNotify=true
EOF
    chmod +x "$target"
}

write_launcher_desktop "$REPO_DIR/Rando Launcher.desktop"
write_launcher_desktop "$APPS_DIR/rando-launcher.desktop"
write_updater_desktop "$APPS_DIR/update-rando-launcher.desktop"

if [[ -d "$DESKTOP_DIR" ]]; then
    ln -sfn "$REPO_DIR/Rando Launcher.desktop" "$DESKTOP_DIR/Rando Launcher.desktop"
    write_updater_desktop "$DESKTOP_DIR/Update Rando Launcher.desktop"
fi

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi

if [[ "$SHORTCUTS_ONLY" == false ]]; then
    echo "Rando Launcher setup complete!"
    echo "Launch from your Desktop / App Menu or run:"
    echo "  \"$EXEC_PYTHON\" \"$LAUNCHER_PY\""
fi
