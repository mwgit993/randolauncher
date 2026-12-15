#!/usr/bin/env python3
"""Smart ROM, Save, and Launcher Data Sync for SNES Randomizer Launcher.

Designed around ONE clean sync folder (e.g. ~/Games/SNES Rando Sync/ synced via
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

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = (
    APP_DIR.parent
    if APP_DIR.name == "snes-randomizer-launcher" and (APP_DIR.parent / "A Link to the Past").is_dir()
    else APP_DIR
)
DEFAULT_SYNC_DIR = (
    (Path.home() / "Documents" / "SNES Rando Sync")
    if os.name == "nt"
    else (Path.home() / "Games" / "SNES Rando Sync")
)


def _detect_saves_dir() -> Path:
    if os.name == "nt":
        for pattern in ("tools/snes9x-*/Saves", "snes9x-*/Saves"):
            for cand in sorted(BASE_DIR.glob(pattern)):
                if cand.is_dir():
                    return cand
        return BASE_DIR / "Saves"
    return Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "saves"


def _detect_poptracker_packs_dir() -> Path:
    if os.name == "nt":
        local_tools = BASE_DIR / "tools" / "poptracker" / "packs"
        if local_tools.is_dir():
            return local_tools
        return Path.home() / "Documents" / "My Games" / "emu" / "poptracker" / "packs"
    return Path.home() / "PopTracker" / "packs"


RA_SAVES_DIR = _detect_saves_dir()
POPTRACKER_PACKS_DIR = _detect_poptracker_packs_dir()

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


def run_sync(sync_dir: Path | str = DEFAULT_SYNC_DIR) -> SyncReport:
    sync_root = Path(sync_dir).expanduser()
    report = SyncReport()
    ensure_sync_layout(sync_root)
    backup_dir = sync_root / ".backups"

    # 1. Sync ROMs per game folder (newest-wins)
    all_rom_stems: set[str] = set()
    for game in GAME_FOLDERS:
        local_dir = BASE_DIR / game
        remote_dir = sync_root / "ROMs" / game
        if not local_dir.is_dir() and not remote_dir.is_dir():
            continue
        names: set[str] = set()
        if local_dir.is_dir():
            for f in local_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".sfc", ".smc"):
                    names.add(f.name)
        if remote_dir.is_dir():
            for f in remote_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".sfc", ".smc"):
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

    # 2. Sync RetroArch .srm/.sav saves matching any synced/local SNES randomizer ROM
    remote_saves_dir = sync_root / "Saves"
    save_names: set[str] = set()
    if remote_saves_dir.is_dir():
        for f in remote_saves_dir.iterdir():
            if f.is_file() and f.suffix.lower() in (".srm", ".sav"):
                save_names.add(f.name)
    if RA_SAVES_DIR.is_dir():
        for f in RA_SAVES_DIR.iterdir():
            if f.is_file() and f.suffix.lower() in (".srm", ".sav") and f.stem in all_rom_stems:
                save_names.add(f.name)

    for sname in sorted(save_names):
        try:
            res = _sync_pair_newest(RA_SAVES_DIR / sname, remote_saves_dir / sname, backup_dir=backup_dir)
            if res == "pushed":
                report.saves_pushed += 1
            elif res == "pulled":
                report.saves_pulled += 1
        except Exception as exc:
            report.errors.append(f"Save {sname}: {exc}")

    # 3. Smart-merge Launcher Data (runs.json, timer-state.json, ap-rooms.json)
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

    return report


def _find_syncthing_bin() -> str | None:
    cands = [
        shutil.which("syncthing"),
        "/home/linuxbrew/.linuxbrew/bin/syncthing",
        "/usr/bin/syncthing",
    ]
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            cands.insert(1, str(Path(local_app) / "Programs" / "Syncthing" / "syncthing.exe"))
    for cand in cands:
        if cand and os.path.isfile(cand):
            return cand
    return None


def get_syncthing_status() -> dict:
    st_bin = _find_syncthing_bin()
    info = {
        "installed": bool(st_bin),
        "running": False,
        "device_id": "",
        "gui_url": "http://127.0.0.1:8384",
        "peers": 0,
    }
    if not st_bin:
        return info
    try:
        out = subprocess.check_output([st_bin, "cli", "show", "system"], text=True, stderr=subprocess.DEVNULL, timeout=3)
        data = json.loads(out)
        info["running"] = True
        info["device_id"] = str(data.get("myID", ""))
    except Exception:
        return info
    try:
        out_c = subprocess.check_output([st_bin, "cli", "show", "connections"], text=True, stderr=subprocess.DEVNULL, timeout=3)
        cdata = json.loads(out_c)
        conns = cdata.get("connections") or {}
        info["peers"] = sum(1 for v in conns.values() if isinstance(v, dict) and v.get("connected"))
    except Exception:
        pass
    return info


if __name__ == "__main__":
    rep = run_sync()
    print(rep.summary())
    if rep.errors:
        for e in rep.errors:
            print("ERR:", e)
