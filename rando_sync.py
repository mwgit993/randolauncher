#!/usr/bin/env python3
"""Smart ROM, Save, and Launcher Data Sync for SNES Randomizer Launcher.

Designed around ONE clean sync folder (e.g. ~/Games/Rando Sync/ synced via
Syncthing, Google Drive, OneDrive, Dropbox, or USB):
  <SyncDir>/
  ├── ROMs/<Game>/        (.sfc / .smc randomizer ROMs)
  ├── Saves/              (RetroArch .srm saves matching your SNES rando ROMs)
  ├── Launcher Data/      (smart-merged runs.json, timer-state.json, ap-rooms.json)
  └── PopTracker Packs/   (shared .zip tracker packs)

Safety guarantees:
- Newest-wins by file mtime (with 2s tolerance to avoid filesystem rounding loops)
- Preserves timestamps via shutil.copy2
- Always backs up an older save into <SyncDir>/.backups/ before overwriting
- Smart JSON merging for runs.json, timer-state.json, and ap-rooms.json so runs
  completed on different devices never clobber each other
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

APP_DIR = Path(__file__).resolve().parent
try:
    from core.paths import resolve_app_dir, safe_game_folder_name
    BASE_DIR = resolve_app_dir(APP_DIR)
except Exception:
    _PARENT_MARKERS = (
        "A Link to the Past",
        "launcher-prefs.json",
        "machine_paths.json",
        "roller-prefs.json",
        "tools",
        "bin",
        ".venv",
    )
    BASE_DIR = (
        APP_DIR.parent
        if APP_DIR.name in ("snes-randomizer-launcher", "randolauncher")
        and any((APP_DIR.parent / m).exists() for m in _PARENT_MARKERS)
        else APP_DIR
    )

    def safe_game_folder_name(game: str) -> str:
        g = (game or "").strip()
        if not g:
            return "A Link to the Past"
        if g.lower() == "the legend of zelda: a link to the past":
            return "A Link to the Past"
        return re.sub(r'[<>:"/\\|?*]+', "", g).strip().rstrip(".") or "A Link to the Past"

MANIFEST_PATH = BASE_DIR / ".sync-manifest.json"
LAST_SESSION_PATH = BASE_DIR / "last-session.json"


def _read_machine_path(key: str) -> Path | None:
    mp = BASE_DIR / "machine_paths.json"
    if not mp.is_file():
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8-sig"))
        val = (data.get("paths") or {}).get(key)
        if isinstance(val, str) and val.strip():
            return Path(val).expanduser()
    except Exception:
        pass
    return None


def _detect_default_sync_dir() -> Path:
    custom = _read_machine_path("sync_dir")
    if custom is not None:
        return custom
    if IS_WINDOWS or IS_MACOS:
        return Path.home() / "Documents" / "Rando Sync"
    return Path.home() / "Games" / "Rando Sync"


DEFAULT_SYNC_DIR = _detect_default_sync_dir()


def _detect_saves_dir() -> Path:
    custom = _read_machine_path("saves_dir")
    if custom is not None:
        return custom
    if IS_WINDOWS:
        try:
            from emulator_settings import _detect_windows_retroarch_dir
            ra_saves = _detect_windows_retroarch_dir() / "saves"
            if ra_saves.is_dir():
                return ra_saves
        except Exception:
            pass
        for pattern in ("tools/snes9x-*/Saves", "snes9x-*/Saves"):
            for cand in sorted(BASE_DIR.glob(pattern)):
                if cand.is_dir():
                    return cand
        return BASE_DIR / "Saves"
    if IS_MACOS:
        return Path.home() / "Library" / "Application Support" / "RetroArch" / "saves"
    fp_saves = Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "saves"
    native_saves = Path.home() / ".config" / "retroarch" / "saves"
    if fp_saves.is_dir():
        return fp_saves
    if native_saves.is_dir():
        return native_saves
    return fp_saves if shutil.which("flatpak") else native_saves


def _detect_poptracker_packs_dir() -> Path:
    custom = _read_machine_path("poptracker_packs")
    if custom is not None:
        return custom
    if IS_WINDOWS:
        local_tools = BASE_DIR / "tools" / "poptracker" / "packs"
        if local_tools.is_dir():
            return local_tools
        return Path.home() / "Documents" / "My Games" / "emu" / "poptracker" / "packs"
    if IS_MACOS:
        mac_packs = Path.home() / "Library" / "Application Support" / "PopTracker" / "packs"
        if mac_packs.is_dir():
            return mac_packs
        return Path.home() / "PopTracker" / "packs"
    return Path.home() / "PopTracker" / "packs"


RA_SAVES_DIR = _detect_saves_dir()
POPTRACKER_PACKS_DIR = _detect_poptracker_packs_dir()

SYNC_ROM_EXTS = {
    ".sfc", ".smc", ".nes", ".gb", ".gbc", ".gba", ".nds",
    ".z64", ".n64", ".v64", ".md", ".gen", ".sms",
    ".chd", ".cue", ".bin", ".iso", ".pbp",
}
SYNC_SAVE_EXTS = {".srm", ".sav", ".eep", ".fla", ".mpk", ".mcr", ".dsv"}


def _discover_sync_game_folders(sync_root: Path) -> list[str]:
    """Return all sanitized game folder names across GAME_FOLDERS, games.json catalog, and sync_root/ROMs."""
    folders: list[str] = list(GAME_FOLDERS)
    seen = {f.lower() for f in folders}
    games_json = APP_DIR / "games.json"
    if games_json.is_file():
        try:
            raw = json.loads(games_json.read_text(encoding="utf-8-sig"))
            for item in raw.get("games", []):
                for key in ("category", "title"):
                    val = safe_game_folder_name(str(item.get(key, "")))
                    if val and val.lower() not in seen:
                        seen.add(val.lower())
                        folders.append(val)
        except Exception:
            pass
    remote_roms = sync_root / "ROMs"
    if remote_roms.is_dir():
        for entry in remote_roms.iterdir():
            if entry.is_dir() and entry.name != "Base ROMs" and entry.name.lower() not in seen:
                seen.add(entry.name.lower())
                folders.append(entry.name)
    return folders

GAME_FOLDERS = [
    "A Link to the Past",
    "Soul Blazer",
    "Mega Man X",
    "Super Mario World",
    "Illusion of Gaia",
    "Super Metroid",
    "SMZ3",
    "Super Mario RPG",
    "Donkey Kong Country",
    "Kirby Super Star",
    "Secret of Mana",
]

MTIME_EPSILON = 2.0


@dataclass
class SyncReport:
    roms_pushed: int = 0
    roms_pulled: int = 0
    saves_pushed: int = 0
    saves_pulled: int = 0
    packs_pushed: int = 0
    packs_pulled: int = 0
    data_merged: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = []
        if self.roms_pushed or self.roms_pulled:
            parts.append(f"ROMs: ↑{self.roms_pushed} ↓{self.roms_pulled}")
        if self.saves_pushed or self.saves_pulled:
            parts.append(f"Saves: ↑{self.saves_pushed} ↓{self.saves_pulled}")
        if self.packs_pushed or self.packs_pulled:
            parts.append(f"Packs: ↑{self.packs_pushed} ↓{self.packs_pulled}")
        if self.data_merged:
            parts.append(f"Data: {', '.join(self.data_merged)}")
        if not parts:
            return "Everything is already up to date."
        return "  ·  ".join(parts)


def ensure_sync_layout(sync_dir: Path) -> None:
    for g in GAME_FOLDERS[:5]:
        (sync_dir / "ROMs" / g).mkdir(parents=True, exist_ok=True)
    (sync_dir / "ROMs" / "Base ROMs").mkdir(parents=True, exist_ok=True)
    (sync_dir / "Saves").mkdir(parents=True, exist_ok=True)
    (sync_dir / "Launcher Data").mkdir(parents=True, exist_ok=True)
    (sync_dir / "PopTracker Packs").mkdir(parents=True, exist_ok=True)
    (sync_dir / "Active Sessions").mkdir(parents=True, exist_ok=True)
    (sync_dir / "Archipelago Worlds").mkdir(parents=True, exist_ok=True)
    (sync_dir / "AP Rooms").mkdir(parents=True, exist_ok=True)


def _sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _load_manifest(manifest_path: Path | None = None) -> dict:
    p = manifest_path or MANIFEST_PATH
    data = _load_json(p, {})
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("saves"), dict):
        data["saves"] = {}
    return data


def _save_manifest(data: dict, manifest_path: Path | None = None) -> None:
    _save_json(manifest_path or MANIFEST_PATH, data)


def _record_synced_save(save_name: str, file_path: Path, manifest_path: Path | None = None) -> None:
    if not file_path.is_file():
        return
    try:
        st = file_path.stat()
        manifest = _load_manifest(manifest_path)
        manifest["saves"][save_name] = {
            "sha1": _sha1_file(file_path),
            "mtime": st.st_mtime,
            "size": st.st_size,
            "synced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_manifest(manifest, manifest_path)
    except Exception:
        pass


def find_local_save_for_rom(rom_path: Path, saves_dir: Path | None = None) -> Path:
    """Locate the local .srm/.sav file for a ROM (checking saves_dir and beside ROM)."""
    sdir = saves_dir or _detect_saves_dir()
    stem = rom_path.stem
    for ext in (".srm", ".sav"):
        cand = sdir / f"{stem}{ext}"
        if cand.is_file():
            return cand
    for ext in (".srm", ".sav"):
        beside = rom_path.parent / f"{stem}{ext}"
        if beside.is_file():
            return beside
    return sdir / f"{stem}.srm"


def detect_save_conflict(
    rom_path: Path,
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    saves_dir: Path | None = None,
    manifest_path: Path | None = None,
) -> dict | None:
    """Check if both local and cloud .srm saves diverged since last sync.

    Returns a conflict descriptor dict when user input is needed, or None when
    automatic sync is safe.
    """
    sync_root = Path(sync_dir).expanduser()
    local_save = find_local_save_for_rom(rom_path, saves_dir=saves_dir)
    remote_save = sync_root / "Saves" / local_save.name
    if not remote_save.is_file():
        bundle_save = sync_root / "Active Sessions" / rom_path.stem / local_save.name
        if bundle_save.is_file():
            remote_save = bundle_save

    if not local_save.is_file() or not remote_save.is_file():
        return None

    local_sha1 = _sha1_file(local_save)
    remote_sha1 = _sha1_file(remote_save)
    if local_sha1 == remote_sha1:
        _record_synced_save(local_save.name, local_save, manifest_path=manifest_path)
        return None

    manifest = _load_manifest(manifest_path)
    base_entry = manifest.get("saves", {}).get(local_save.name)
    base_sha1 = str(base_entry.get("sha1", "")) if isinstance(base_entry, dict) else ""

    # If one side matches the last synced hash, only the other side changed -> safe auto-sync!
    if base_sha1 and (local_sha1 == base_sha1 or remote_sha1 == base_sha1):
        return None

    l_stat = local_save.stat()
    r_stat = remote_save.stat()
    return {
        "save_name": local_save.name,
        "local_path": local_save,
        "remote_path": remote_save,
        "local_mtime": l_stat.st_mtime,
        "remote_mtime": r_stat.st_mtime,
        "local_size": l_stat.st_size,
        "remote_size": r_stat.st_size,
        "local_sha1": local_sha1,
        "remote_sha1": remote_sha1,
        "base_sha1": base_sha1,
        "reason": "both_modified" if base_sha1 else "untracked_divergence",
    }


def resolve_save_conflict(
    conflict: dict,
    choice: str,
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    manifest_path: Path | None = None,
) -> str:
    """Resolve a save conflict with automatic .bak backup.

    choice: 'local' (keep local and overwrite cloud) or 'cloud' (pull cloud and overwrite local).
    """
    sync_root = Path(sync_dir).expanduser()
    backup_dir = sync_root / ".backups"
    local_path = Path(conflict["local_path"])
    remote_path = Path(conflict["remote_path"])
    save_name = str(conflict.get("save_name") or local_path.name)

    if choice == "local":
        _copy_with_backup(local_path, remote_path, backup_dir=backup_dir)
        # Also mirror into <SyncDir>/Saves/ if remote_path was inside Active Sessions
        std_remote = sync_root / "Saves" / save_name
        if std_remote.resolve() != remote_path.resolve():
            _copy_with_backup(local_path, std_remote, backup_dir=backup_dir)
        _record_synced_save(save_name, local_path, manifest_path=manifest_path)
        return "pushed"
    if choice == "cloud":
        _copy_with_backup(remote_path, local_path, backup_dir=backup_dir)
        _record_synced_save(save_name, local_path, manifest_path=manifest_path)
        return "pulled"
    raise ValueError(f"Unknown conflict resolution choice: {choice!r}")


def _sanitize_ap_room(ap_room: dict | None) -> dict | None:
    """Return a portable Archipelago room dict (no hardcoded OS paths)."""
    if not isinstance(ap_room, dict):
        return None
    return {
        "name": str(ap_room.get("name", "")),
        "host": str(ap_room.get("host", "")),
        "slot": str(ap_room.get("slot", "")),
        "password": str(ap_room.get("password", "")),
        "url": str(ap_room.get("url", "")),
        "overlay": bool(ap_room.get("overlay", True)),
        "overlay_filter": str(ap_room.get("overlay_filter", "mine")),
        "pack_label": str(ap_room.get("pack_label", "")),
        "msu": str(ap_room.get("msu", "None")),
    }


def save_active_session_bundle(
    rom_path: Path,
    game: str,
    emulator_key: str,
    pack: dict | None = None,
    msu_choice: str = "None",
    ap_room: dict | None = None,
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    saves_dir: Path | None = None,
    last_session_path: Path | None = None,
) -> dict:
    """Bundle patched ROM + patch + AP room config + SRAM save + logical keys for cross-device resume."""
    sync_root = Path(sync_dir).expanduser()
    ensure_sync_layout(sync_root)

    seed_stem = rom_path.stem
    bundle_dir = sync_root / "Active Sessions" / seed_stem
    bundle_dir.mkdir(parents=True, exist_ok=True)

    # Copy patched ROM into bundle (newest-wins)
    if rom_path.is_file():
        try:
            _sync_pair_newest(rom_path, bundle_dir / rom_path.name)
        except Exception:
            pass
        # Copy matching .archipelago / .apsnes / .bps patch beside ROM if present
        for ext in (".archipelago", ".apsnes", ".bps", ".ips"):
            patch_file = rom_path.with_suffix(ext)
            if patch_file.is_file():
                try:
                    _sync_pair_newest(patch_file, bundle_dir / patch_file.name)
                except Exception:
                    pass

    # Copy current SRAM save into bundle if present
    local_save = find_local_save_for_rom(rom_path, saves_dir=saves_dir)
    if local_save.is_file():
        try:
            _sync_pair_newest(local_save, bundle_dir / local_save.name, backup_dir=sync_root / ".backups")
        except Exception:
            pass

    now_ts = time.time()
    session = {
        "seed_stem": seed_stem,
        "rom_filename": rom_path.name,
        "game": game,
        "emulator_key": emulator_key,
        "pack_uid": str(pack.get("uid", "")) if isinstance(pack, dict) else "",
        "pack_variant": str(pack.get("variant", "")) if isinstance(pack, dict) else "",
        "pack_label": str(pack.get("label", "")) if isinstance(pack, dict) else "",
        "msu_choice": msu_choice or "None",
        "ap_room": _sanitize_ap_room(ap_room),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
        "updated_ts": now_ts,
    }
    _save_json(bundle_dir / "session.json", session)
    _save_json(sync_root / "Launcher Data" / "latest-session.json", session)
    _save_json(last_session_path or LAST_SESSION_PATH, session)
    return session


def _safe_game_folder_name(game: str) -> str:
    """Sanitize a game title into a cross-platform folder name (safe on Windows & Linux)."""
    g = (game or "").strip()
    if not g:
        return "A Link to the Past"
    if g.lower() == "the legend of zelda: a link to the past":
        return "A Link to the Past"
    import re as _re
    cleaned = _re.sub(r'[<>:"/\\|?*]+', "", g).strip().rstrip(".")
    return cleaned or "A Link to the Past"


def resolve_session_rom_path(
    session: dict,
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    base_dir: Path | None = None,
) -> Path | None:
    """Locate (or pull from Active Sessions bundle) the local ROM for a synced session."""
    if not isinstance(session, dict):
        return None
    rom_name = str(session.get("rom_filename", "")).strip()
    game = str(session.get("game", "")).strip()
    safe_game = _safe_game_folder_name(game)
    seed_stem = str(session.get("seed_stem", "")).strip() or Path(rom_name).stem
    if not rom_name:
        return None

    bdir = base_dir or BASE_DIR
    sync_root = Path(sync_dir).expanduser()

    # 1. Check local game folder (both sanitized and raw on POSIX)
    for gname in dict.fromkeys([safe_game, game]):
        if not gname:
            continue
        try:
            cand = bdir / gname / rom_name
            if cand.is_file():
                return cand
        except OSError:
            pass

    # 2. Check any local game folder
    for g in GAME_FOLDERS:
        cand = bdir / g / rom_name
        if cand.is_file():
            return cand

    # 3. Check synced Active Sessions bundle or Sync/ROMs and pull into local game folder
    bundle_rom = sync_root / "Active Sessions" / seed_stem / rom_name
    sync_rom = None
    for gname in dict.fromkeys([safe_game, game]):
        if not gname:
            continue
        try:
            cand = sync_root / "ROMs" / gname / rom_name
            if cand.is_file():
                sync_rom = cand
                break
        except OSError:
            pass
    src = bundle_rom if bundle_rom.is_file() else sync_rom
    if src is not None:
        dst_dir = bdir / safe_game
        try:
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / rom_name
            shutil.copy2(src, dst)
            return dst
        except Exception:
            return src
    return None


def get_last_active_session(
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    last_session_path: Path | None = None,
    base_dir: Path | None = None,
) -> dict | None:
    """Return the most recent active session metadata (merging local + synced), with resolved_rom."""
    sync_root = Path(sync_dir).expanduser()
    local_meta = _load_json(last_session_path or LAST_SESSION_PATH, None)
    remote_meta = _load_json(sync_root / "Launcher Data" / "latest-session.json", None)

    cands = [m for m in (local_meta, remote_meta) if isinstance(m, dict) and m.get("rom_filename")]
    if not cands:
        return None
    cands.sort(key=lambda m: float(m.get("updated_ts", 0.0)), reverse=True)
    best = dict(cands[0])
    resolved = resolve_session_rom_path(best, sync_dir=sync_root, base_dir=base_dir)
    best["resolved_rom"] = str(resolved) if resolved else ""
    return best


def _copy_with_backup(src: Path, dst: Path, backup_dir: Path | None = None) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if backup_dir is not None and dst.is_file():
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bak_name = f"{dst.stem}.{stamp}{dst.suffix}.bak"
        shutil.copy2(dst, backup_dir / bak_name)
    shutil.copy2(src, dst)


def _sync_pair_newest(local_file: Path, remote_file: Path, backup_dir: Path | None = None) -> str:
    """Sync a single file pair newest-wins. Returns 'pushed', 'pulled', or 'same'."""
    l_exists = local_file.is_file()
    r_exists = remote_file.is_file()
    if l_exists and not r_exists:
        _copy_with_backup(local_file, remote_file, backup_dir=None)
        return "pushed"
    if r_exists and not l_exists:
        _copy_with_backup(remote_file, local_file, backup_dir=None)
        return "pulled"
    if not l_exists and not r_exists:
        return "same"

    l_stat = local_file.stat()
    r_stat = remote_file.stat()
    if l_stat.st_size == r_stat.st_size and abs(l_stat.st_mtime - r_stat.st_mtime) <= MTIME_EPSILON:
        return "same"
    if l_stat.st_mtime > r_stat.st_mtime + MTIME_EPSILON:
        _copy_with_backup(local_file, remote_file, backup_dir=backup_dir)
        return "pushed"
    if r_stat.st_mtime > l_stat.st_mtime + MTIME_EPSILON:
        _copy_with_backup(remote_file, local_file, backup_dir=backup_dir)
        return "pulled"
    return "same"


def _load_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _merge_runs(local_path: Path, remote_path: Path) -> bool:
    l_runs = _load_json(local_path, [])
    r_runs = _load_json(remote_path, [])
    if not isinstance(l_runs, list):
        l_runs = []
    if not isinstance(r_runs, list):
        r_runs = []
    seen = set()
    merged = []
    for item in l_runs + r_runs:
        if not isinstance(item, dict):
            continue
        key = (str(item.get("date", "")), str(item.get("seed", "")), int(item.get("seconds", 0)))
        if key not in seen:
            seen.add(key)
            merged.append(item)
    merged.sort(key=lambda r: str(r.get("date", "")), reverse=True)
    if merged != l_runs or merged != r_runs:
        _save_json(local_path, merged)
        _save_json(remote_path, merged)
        return True
    return False


def _merge_timer_state(local_path: Path, remote_path: Path) -> bool:
    l_map = _load_json(local_path, {})
    r_map = _load_json(remote_path, {})
    if not isinstance(l_map, dict):
        l_map = {}
    if not isinstance(r_map, dict):
        r_map = {}
    merged = dict(l_map)
    for seed, r_val in r_map.items():
        if seed not in merged:
            merged[seed] = r_val
        elif isinstance(r_val, dict) and isinstance(merged[seed], dict):
            if str(r_val.get("updated", "")) > str(merged[seed].get("updated", "")):
                merged[seed] = r_val
    if merged != l_map or merged != r_map:
        _save_json(local_path, merged)
        _save_json(remote_path, merged)
        return True
    return False


def _merge_ap_rooms(local_path: Path, remote_path: Path) -> bool:
    l_rooms = _load_json(local_path, [])
    r_rooms = _load_json(remote_path, [])
    if not isinstance(l_rooms, list):
        l_rooms = []
    if not isinstance(r_rooms, list):
        r_rooms = []
    by_name: dict[str, dict] = {}
    for rm in r_rooms + l_rooms:
        if isinstance(rm, dict):
            k = str(rm.get("name") or rm.get("host") or "")
            if k:
                by_name[k] = rm
    merged = list(by_name.values())
    if merged != l_rooms or merged != r_rooms:
        _save_json(local_path, merged)
        _save_json(remote_path, merged)
        return True
    return False


def run_sync(
    sync_dir: Path | str = DEFAULT_SYNC_DIR,
    skip_saves: set[str] | None = None,
    saves_dir: Path | None = None,
    manifest_path: Path | None = None,
) -> SyncReport:
    sync_root = Path(sync_dir).expanduser()
    local_saves_dir = saves_dir or _detect_saves_dir()
    skip_set = set(skip_saves or ())
    report = SyncReport()
    ensure_sync_layout(sync_root)
    backup_dir = sync_root / ".backups"

    # 1. Sync multi-console ROMs per game folder (newest-wins)
    all_rom_stems: set[str] = set()
    for game in _discover_sync_game_folders(sync_root):
        local_dir = BASE_DIR / game
        remote_dir = sync_root / "ROMs" / game
        try:
            has_local = local_dir.is_dir()
            has_remote = remote_dir.is_dir()
        except OSError:
            continue
        if not has_local and not has_remote:
            continue
        names: set[str] = set()
        if has_local:
            for f in local_dir.iterdir():
                if f.is_file() and f.suffix.lower() in SYNC_ROM_EXTS:
                    names.add(f.name)
        if has_remote:
            for f in remote_dir.iterdir():
                if f.is_file() and f.suffix.lower() in SYNC_ROM_EXTS:
                    names.add(f.name)
        for name in sorted(names):
            all_rom_stems.add(Path(name).stem)
            try:
                res = _sync_pair_newest(local_dir / name, remote_dir / name)
                if res == "pushed":
                    report.roms_pushed += 1
                elif res == "pulled":
                    report.roms_pulled += 1
            except Exception as exc:
                report.errors.append(f"ROM {name}: {exc}")

    # 2. Sync RetroArch / emulator saves matching any synced/local randomizer ROM
    remote_saves_dir = sync_root / "Saves"
    save_names: set[str] = set()
    if remote_saves_dir.is_dir():
        for f in remote_saves_dir.iterdir():
            if f.is_file() and f.suffix.lower() in SYNC_SAVE_EXTS:
                save_names.add(f.name)
    if local_saves_dir.is_dir():
        for f in local_saves_dir.iterdir():
            if f.is_file() and f.suffix.lower() in SYNC_SAVE_EXTS and f.stem in all_rom_stems:
                save_names.add(f.name)

    for sname in sorted(save_names):
        if sname in skip_set:
            continue
        try:
            local_f = local_saves_dir / sname
            remote_f = remote_saves_dir / sname
            res = _sync_pair_newest(local_f, remote_f, backup_dir=backup_dir)
            if res == "pushed":
                report.saves_pushed += 1
            elif res == "pulled":
                report.saves_pulled += 1
            if local_f.is_file():
                _record_synced_save(sname, local_f, manifest_path=manifest_path)
                # Keep Active Session bundle .srm in sync too if a bundle exists for this seed
                bundle_dir = sync_root / "Active Sessions" / local_f.stem
                if bundle_dir.is_dir():
                    _sync_pair_newest(local_f, bundle_dir / sname, backup_dir=backup_dir)
        except Exception as exc:
            report.errors.append(f"Save {sname}: {exc}")

    # 3. Smart-merge Launcher Data (runs.json, timer-state.json, ap-rooms.json, latest-session.json)
    data_dir = sync_root / "Launcher Data"
    try:
        if _merge_runs(BASE_DIR / "runs.json", data_dir / "runs.json"):
            report.data_merged.append("runs.json")
    except Exception as exc:
        report.errors.append(f"runs.json: {exc}")
    try:
        if _merge_timer_state(BASE_DIR / "timer-state.json", data_dir / "timer-state.json"):
            report.data_merged.append("timer-state.json")
    except Exception as exc:
        report.errors.append(f"timer-state.json: {exc}")
    try:
        if _merge_ap_rooms(BASE_DIR / "ap-rooms.json", data_dir / "ap-rooms.json"):
            report.data_merged.append("ap-rooms.json")
    except Exception as exc:
        report.errors.append(f"ap-rooms.json: {exc}")
    try:
        l_sess = _load_json(LAST_SESSION_PATH, None)
        r_sess = _load_json(data_dir / "latest-session.json", None)
        l_ts = float(l_sess.get("updated_ts", 0.0)) if isinstance(l_sess, dict) else 0.0
        r_ts = float(r_sess.get("updated_ts", 0.0)) if isinstance(r_sess, dict) else 0.0
        if l_ts > r_ts and isinstance(l_sess, dict):
            _save_json(data_dir / "latest-session.json", l_sess)
            report.data_merged.append("latest-session.json")
        elif r_ts > l_ts and isinstance(r_sess, dict):
            _save_json(LAST_SESSION_PATH, r_sess)
            report.data_merged.append("latest-session.json")
    except Exception as exc:
        report.errors.append(f"latest-session.json: {exc}")

    # 4. Sync .zip PopTracker packs
    remote_packs_dir = sync_root / "PopTracker Packs"
    pack_zips: set[str] = set()
    if remote_packs_dir.is_dir():
        for f in remote_packs_dir.iterdir():
            if f.is_file() and f.suffix.lower() == ".zip":
                pack_zips.add(f.name)
    if POPTRACKER_PACKS_DIR.is_dir():
        for f in POPTRACKER_PACKS_DIR.iterdir():
            if f.is_file() and f.suffix.lower() == ".zip":
                pack_zips.add(f.name)
    for zp in sorted(pack_zips):
        try:
            res = _sync_pair_newest(POPTRACKER_PACKS_DIR / zp, remote_packs_dir / zp)
            if res == "pushed":
                report.packs_pushed += 1
            elif res == "pulled":
                report.packs_pulled += 1
        except Exception as exc:
            report.errors.append(f"Pack {zp}: {exc}")

    # 5. Sync saved YAML presets & Solo/Multi-Game AP runs metadata
    for jname in ("yaml-presets.json", "ap-solo-runs.json"):
        try:
            res = _sync_pair_newest(BASE_DIR / jname, data_dir / jname)
            if res:
                report.data_merged.append(jname)
        except Exception as exc:
            report.errors.append(f"{jname}: {exc}")

    # 6. Sync custom .apworld files across devices (Archipelago/custom_worlds <-> Rando Sync/Archipelago Worlds)
    if IS_WINDOWS:
        ap_custom_dir = Path(r"C:\ProgramData\Archipelago\custom_worlds")
    elif IS_MACOS:
        mac_ap = Path.home() / "Library" / "Application Support" / "Archipelago" / "custom_worlds"
        xdg_ap = Path.home() / ".local" / "share" / "Archipelago" / "custom_worlds"
        ap_custom_dir = mac_ap if (mac_ap.parent.is_dir() or not xdg_ap.parent.is_dir()) else xdg_ap
    else:
        ap_custom_dir = Path.home() / ".local" / "share" / "Archipelago" / "custom_worlds"
    remote_apw_dir = sync_root / "Archipelago Worlds"
    apw_names: set[str] = set()
    if remote_apw_dir.is_dir():
        for f in remote_apw_dir.iterdir():
            if f.is_file() and f.suffix.lower() == ".apworld":
                apw_names.add(f.name)
    if ap_custom_dir.is_dir():
        for f in ap_custom_dir.iterdir():
            if f.is_file() and f.suffix.lower() == ".apworld":
                apw_names.add(f.name)
    apw_changed = 0
    for nm in sorted(apw_names):
        try:
            res = _sync_pair_newest(ap_custom_dir / nm, remote_apw_dir / nm)
            if res:
                apw_changed += 1
        except Exception as exc:
            report.errors.append(f"APWorld {nm}: {exc}")
    if apw_changed:
        report.data_merged.append(f"{apw_changed} .apworld(s)")

    # 7. Sync local Solo/Multi-Game Archipelago server files (.archipelago / .apsave) in AP Rooms/
    local_ap_rooms = BASE_DIR / "AP Rooms"
    remote_ap_rooms = sync_root / "AP Rooms"
    ap_room_rels: set[Path] = set()
    for root_dir in (local_ap_rooms, remote_ap_rooms):
        if root_dir.is_dir():
            for f in root_dir.rglob("*"):
                if f.is_file() and f.suffix.lower() in (".archipelago", ".apsave"):
                    ap_room_rels.add(f.relative_to(root_dir))
    ap_saves_changed = 0
    for rel in sorted(ap_room_rels):
        try:
            res = _sync_pair_newest(local_ap_rooms / rel, remote_ap_rooms / rel, backup_dir=backup_dir)
            if res:
                ap_saves_changed += 1
        except Exception as exc:
            report.errors.append(f"AP Room {rel}: {exc}")
    if ap_saves_changed:
        report.data_merged.append(f"{ap_saves_changed} AP server save(s)")

    return report


def _find_syncthing_bin() -> str | None:
    cands = [
        shutil.which("syncthing"),
        str(Path.home() / ".local" / "bin" / "syncthing"),
        str(Path.home() / "bin" / "syncthing"),
        str(Path.home() / "Games" / "bin" / "syncthing"),
        "/opt/homebrew/bin/syncthing",
        "/Applications/Syncthing.app/Contents/Resources/syncthing/syncthing",
        "/home/linuxbrew/.linuxbrew/bin/syncthing",
        "/usr/local/bin/syncthing",
        "/usr/bin/syncthing",
    ]
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        if local_app:
            cands.insert(1, str(Path(local_app) / "Programs" / "Syncthing" / "syncthing.exe"))
        cands.append(str(Path(prog_files) / "Syncthing" / "syncthing.exe"))
    for cand in cands:
        if cand and os.path.isfile(cand):
            return cand
    return None


def _probe_syncthing_http(gui_url: str = "http://127.0.0.1:8384") -> bool:
    """Check if Syncthing's local REST/Web UI is responding (works for Flatpak & systemd installs)."""
    import urllib.request
    for path in ("/rest/noauth/health", "/"):
        try:
            req = urllib.request.Request(f"{gui_url}{path}", headers={"User-Agent": "RandoLauncher"})
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            pass
    return False


def get_syncthing_status() -> dict:
    st_bin = _find_syncthing_bin()
    info = {
        "installed": bool(st_bin),
        "running": False,
        "device_id": "",
        "gui_url": "http://127.0.0.1:8384",
        "peers": 0,
    }
    if st_bin:
        try:
            out = subprocess.check_output([st_bin, "cli", "show", "system"], text=True, stderr=subprocess.DEVNULL, timeout=3)
            data = json.loads(out)
            info["running"] = True
            info["device_id"] = str(data.get("myID", ""))
        except Exception:
            pass
        if info["running"]:
            try:
                out_c = subprocess.check_output([st_bin, "cli", "show", "connections"], text=True, stderr=subprocess.DEVNULL, timeout=3)
                cdata = json.loads(out_c)
                conns = cdata.get("connections") or {}
                info["peers"] = sum(1 for v in conns.values() if isinstance(v, dict) and v.get("connected"))
            except Exception:
                pass
            return info

    # Fallback: detect Flatpak / systemd / custom-path Syncthing listening on 127.0.0.1:8384
    if _probe_syncthing_http(info["gui_url"]):
        info["installed"] = True
        info["running"] = True
    return info


if __name__ == "__main__":
    rep = run_sync()
    print(rep.summary())
    if rep.errors:
        for e in rep.errors:
            print("ERR:", e)
