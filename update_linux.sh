#!/usr/bin/env bash
set -uo pipefail

# Rando Launcher — Linux / Steam Deck / Bazzite Updater
# Safe to invoke directly or via symlink (e.g. ~/.local/bin/update-rando-launcher.sh).

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
REPO_DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
BRANCH="main"
TITLE="Rando Launcher Updater"

has_gui() {
    command -v kdialog >/dev/null 2>&1 && { [[ -n "${DISPLAY:-}" ]] || [[ -n "${WAYLAND_DISPLAY:-}" ]]; }
}

info_msg() {
    if has_gui; then
        kdialog --title "$TITLE" --msgbox "$1"
    else
        echo -e "$1"
    fi
}

error_msg() {
    if has_gui; then
        kdialog --title "$TITLE" --error "$1"
    else
        echo -e "ERROR: $1" >&2
    fi
}

ask_yesno() {
    if has_gui; then
        kdialog --title "$TITLE" --yesno "$1"
        return $?
    else
        read -r -p "$1 [y/N] " ans
        [[ "$ans" =~ ^[Yy]$ ]]
    fi
}

resolve_venv_dir() {
    if [[ -x "$REPO_DIR/.venv/bin/python" ]]; then
        echo "$REPO_DIR/.venv"
    elif [[ -x "$(dirname "$REPO_DIR")/.venv/bin/python" ]]; then
        echo "$(dirname "$REPO_DIR")/.venv"
    else
        echo "$REPO_DIR/.venv"
    fi
}

launch_app() {
    local vdir
    vdir="$(resolve_venv_dir)"
    local py="$vdir/bin/python"
    [[ -x "$py" ]] || py="$(command -v python3)"
    nohup "$py" "$REPO_DIR/rando_launcher.py" >/dev/null 2>&1 &
}

post_update_sync() {
    local old_head="${1:-}"
    local new_head="${2:-}"
    local vdir
    vdir="$(resolve_venv_dir)"

    # Ensure venv exists and install/update requirements when changed (or venv missing)
    if [[ ! -x "$vdir/bin/python" ]]; then
        "$REPO_DIR/install_linux.sh" >/dev/null 2>&1 || true
        return
    fi

    if [[ -f "$REPO_DIR/requirements.txt" ]]; then
        if [[ -z "$old_head" || -z "$new_head" ]] || git diff --name-only "$old_head" "$new_head" | grep -qx "requirements.txt"; then
            if [[ -x "$vdir/bin/pip" ]]; then
                "$vdir/bin/pip" install -r "$REPO_DIR/requirements.txt" >/dev/null 2>&1 || true
            fi
        fi
    fi

    # Always refresh .desktop shortcuts & permissions so entrypoint/icon changes never break launching
    if [[ -x "$REPO_DIR/install_linux.sh" ]]; then
        "$REPO_DIR/install_linux.sh" --shortcuts-only >/dev/null 2>&1 || true
    fi
}

if [[ ! -d "$REPO_DIR/.git" ]]; then
    error_msg "Could not find git repository at:\n$REPO_DIR"
    exit 1
fi

cd "$REPO_DIR" || exit 1

if ! fetch_err=$(git fetch origin "$BRANCH" 2>&1); then
    error_msg "Failed to check for updates from GitHub:\n\n$fetch_err"
    exit 1
fi

LOCAL_HEAD=$(git rev-parse HEAD)
REMOTE_HEAD=$(git rev-parse "origin/$BRANCH")

if ! git diff --quiet || ! git diff --cached --quiet; then
    if ask_yesno "Local changes were detected in:\n$REPO_DIR\n\nDiscard local code changes and sync to the latest version from GitHub?\n(Your ROMs, saves, and preferences will NOT be touched.)"; then
        if ! reset_err=$(git reset --hard "origin/$BRANCH" 2>&1); then
            error_msg "Failed to reset to origin/$BRANCH:\n\n$reset_err"
            exit 1
        fi
        NEW_HEAD=$(git rev-parse HEAD)
        post_update_sync "$LOCAL_HEAD" "$NEW_HEAD"
        COMMITS=$(git log --oneline -n 5 "$NEW_HEAD")
        if ask_yesno "Synced to latest version on GitHub!\n\nRecent commits:\n$COMMITS\n\nLaunch Rando Launcher now?"; then
            launch_app
        fi
        exit 0
    else
        info_msg "Update cancelled."
        exit 0
    fi
fi

if [[ "$LOCAL_HEAD" == "$REMOTE_HEAD" ]]; then
    post_update_sync "$LOCAL_HEAD" "$LOCAL_HEAD"
    LATEST=$(git log -1 --format="%h - %s (%cr)")
    if ask_yesno "Rando Launcher is already up to date!\n\nCurrent version:\n$LATEST\n\nLaunch it now?"; then
        launch_app
    fi
    exit 0
fi

COMMIT_LIST=$(git log --oneline "$LOCAL_HEAD..$REMOTE_HEAD")
COMMIT_COUNT=$(git rev-list --count "$LOCAL_HEAD..$REMOTE_HEAD")

if ! pull_err=$(git pull --ff-only origin "$BRANCH" 2>&1); then
    error_msg "Update failed (branch may have diverged):\n\n$pull_err"
    exit 1
fi

post_update_sync "$LOCAL_HEAD" "$REMOTE_HEAD"

if ask_yesno "Updated Rando Launcher ($COMMIT_COUNT new commit(s)):\n\n$COMMIT_LIST\n\nLaunch Rando Launcher now?"; then
    launch_app
fi
