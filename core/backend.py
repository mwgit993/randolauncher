#!/usr/bin/env python3
"""Headless backend logic: JSON/JSONC I/O, PopTracker discovery, ROM scanning, MSU-1, and process control."""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import signal
import subprocess
import time
import zipfile
from pathlib import Path

from core.paths import (
    APP_DIR,
    ARCHIPELAGO_BIN,
    BIN_DIR,
    BIZHAWK_BIN,
    IS_LINUX,
    IS_MACOS,
    IS_WINDOWS,
    MSU_ACTIVE_PATH,
    MSU_DIR,
    POPTRACKER_BIN,
    POPTRACKER_CFG,
    PREFS_PATH,
    PRESETS_DECK_PATH,
    PRESETS_TRACKED_PATH,
    SCRIPT_DIR,
    SNES9X_BIN,
    SNI_BIN,
    safe_game_folder_name,
)
from game_catalog import SNES_CATALOG
from rando_sync import DEFAULT_SYNC_DIR, run_sync

GAME_FILTERS = [
    "All SNES Games",
    "A Link to the Past",
    "Super Metroid",
    "SMZ3",
    "Super Mario World",
    "Super Mario RPG",
    "Soul Blazer",
    "Mega Man X",
    "Illusion of Gaia",
    "Secret of Mana",
]


def strip_jsonc(raw: str) -> str:
    """Strip // and /* */ comments and trailing commas from JSONC manifests."""
    # Remove block comments
    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
    # Remove // comments not inside quotes
    lines = []
    for line in raw.splitlines():
        in_str = False
        esc = False
        out = []
        i = 0
        while i < len(line):
            ch = line[i]
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\" and in_str:
                out.append(ch)
                esc = True
            elif ch == '"':
                in_str = not in_str
                out.append(ch)
            elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                break
            else:
                out.append(ch)
            i += 1
        lines.append("".join(out))
    cleaned = "\n".join(lines)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned


def load_json_file(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def save_json_file(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data
    # Never let a stale in-memory prefs dict clobber favorite_games saved by GameCatalogDialog
    try:
        if isinstance(data, dict) and path.resolve() == PREFS_PATH.resolve() and path.is_file():
            disk = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(disk, dict) and "favorite_games" in disk:
                payload = dict(data)
                payload["favorite_games"] = disk["favorite_games"]
    except Exception:
        pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def discover_poptracker_packs() -> list[dict]:
    """Auto-discover PopTracker packs (.zip and directories) across standard locations."""
    search_dirs = [
        APP_DIR / "tools" / "poptracker" / "packs",
        Path.home() / "Documents" / "My Games" / "emu" / "poptracker" / "packs",
        Path.home() / "PopTracker" / "packs",
        Path.home() / "Library" / "Application Support" / "PopTracker" / "packs",
        Path.home() / ".local" / "share" / "PopTracker" / "packs",
        BIN_DIR / "packs",
    ]
    found: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    def _detect_autotracking(all_files: list[str], variant_flags: list[str]) -> tuple[bool, list[str]]:
        modes: list[str] = []
        flags_low = {str(fl).lower() for fl in variant_flags}
        lua_files = [f.lower() for f in all_files if f.lower().endswith(".lua")]
        has_ap = ("ap" in flags_low) or any("archipelago" in f for f in lua_files)
        has_snes = bool(flags_low & {"snes", "sni", "usb2snes"}) or any(
            any(tok in f for tok in ("snes.lua", "sni.lua", "usb2snes", "u2s")) for f in lua_files
        )
        has_uat = ("uat" in flags_low) or any("uat" in f for f in lua_files)
        has_generic = any("autotracking" in f or "autotracker" in f for f in lua_files)
        if has_ap:
            modes.append("Archipelago")
        if has_snes:
            modes.append("SNES / SNI")
        if has_uat:
            modes.append("UAT")
        if has_generic and not modes:
            modes.append("Lua Auto-Tracking")
        return bool(modes), modes

    def parse_manifest(raw_bytes: bytes, pack_path: Path, all_files: list[str]) -> None:
        try:
            text = strip_jsonc(raw_bytes.decode("utf-8-sig", errors="replace"))
            m = json.loads(text)
        except Exception:
            return
        name = m.get("name") or pack_path.stem
        uid = m.get("package_uid") or m.get("uid") or pack_path.stem
        version = str(m.get("package_version") or m.get("version") or "")
        variants = m.get("variants") or {}
        if isinstance(variants, dict) and variants:
            for vkey, vmeta in variants.items():
                disp = vmeta.get("display_name", vkey) if isinstance(vmeta, dict) else str(vkey)
                vflags = vmeta.get("flags", []) if isinstance(vmeta, dict) and isinstance(vmeta.get("flags"), list) else []
                at_ok, at_modes = _detect_autotracking(all_files, vflags)
                dedup = (str(pack_path.resolve()), vkey)
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                label = f"{name} — {disp}" if disp != name else name
                found.append({
                    "label": label,
                    "name": name,
                    "path": str(pack_path),
                    "uid": uid,
                    "variant": vkey,
                    "version": version,
                    "tracking_verified": True,
                    "autotracking_verified": at_ok,
                    "autotracking_modes": at_modes,
                })
        else:
            at_ok, at_modes = _detect_autotracking(all_files, [])
            dedup = (str(pack_path.resolve()), "")
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                found.append({
                    "label": name,
                    "name": name,
                    "path": str(pack_path),
                    "uid": uid,
                    "variant": "",
                    "version": version,
                    "tracking_verified": True,
                    "autotracking_verified": at_ok,
                    "autotracking_modes": at_modes,
                })

    for d in search_dirs:
        if not d.is_dir():
            continue
        for entry in sorted(d.iterdir()):
            if entry.is_file() and entry.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(entry, "r") as z:
                        znames = z.namelist()
                        manifests = [n for n in znames if n.endswith("manifest.json")]
                        if manifests:
                            manifests.sort(key=len)
                            parse_manifest(z.read(manifests[0]), entry, znames)
                except Exception:
                    continue
            elif entry.is_dir():
                mf = entry / "manifest.json"
                if mf.is_file():
                    dnames = [str(f.relative_to(entry)) for f in entry.rglob("*") if f.is_file()]
                    parse_manifest(mf.read_bytes(), entry, dnames)

    found.sort(key=lambda p: p["label"].lower())
    return found


def infer_game_from_rom(rom_path: Path) -> str:
    low = str(rom_path).lower()
    if any(k in low for k in ("link to the past", "alttp", "keysanity", "ganon", "zelda")):
        return "A Link to the Past"
    if "soul blazer" in low or "soulblazer" in low:
        return "Soul Blazer"
    if "mega man" in low or "megaman" in low or "mmx" in low:
        return "Mega Man X"
    if "mario" in low or "smw" in low:
        return "Super Mario World"
    if "gaia" in low:
        return "Illusion of Gaia"
    return "All SNES Games"


def best_pack_for_game(game: str, packs: list[dict], prefs: dict) -> int:
    if not packs:
        return -1
    # Check remembered preference first
    saved = prefs.get("game_packs", {}).get(game)
    if saved:
        for i, p in enumerate(packs):
            if p["path"] == saved.get("path") and p["variant"] == saved.get("variant"):
                return i

    # Smart auto-match
    g = game.lower()
    keywords = {
        "a link to the past": ["link to the past", "alttp"],
        "soul blazer": ["soul blazer", "soulblazer"],
        "mega man x": ["mega man", "mmx"],
        "super mario world": ["mario world", "smw"],
        "illusion of gaia": ["gaia"],
    }.get(g, [])

    candidates = []
    for i, p in enumerate(packs):
        hay = f"{p['label']} {p['uid']} {p['path']}".lower()
        if any(k in hay for k in keywords):
            score = 10
            if g == "a link to the past" and "snes" in p["variant"].lower() and "race" not in p["variant"].lower():
                score += 20
            if g == "soul blazer" and "items_equipment-map_simple" == p["variant"]:
                score += 15
            candidates.append((score, i))
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][1]
    return 0



def scan_roms(game_filter: str) -> list[Path]:
    exts = {
        ".sfc", ".smc", ".nes", ".gb", ".gbc", ".gba", ".nds",
        ".z64", ".n64", ".v64", ".md", ".gen", ".sms",
        ".chd", ".cue", ".iso", ".pbp",
    }
    dirs: list[Path] = []
    if game_filter == "All SNES Games":
        for g in GAME_FILTERS[1:]:
            d = APP_DIR / safe_game_folder_name(g)
            try:
                if d.is_dir():
                    dirs.append(d)
            except OSError:
                pass
        # Also include Desktop ALttP folder if present
        desk_alttp = Path.home() / "Desktop" / "Emulation & Randomizers" / "A Link to the Past Randomizer ROMs"
        if desk_alttp.is_dir():
            dirs.append(desk_alttp)
    else:
        cand_names: list[str] = []
        for raw_name in (game_filter, safe_game_folder_name(game_filter)):
            if raw_name and raw_name not in cand_names:
                cand_names.append(raw_name)
        for entry in SNES_CATALOG:
            if entry.title.lower() == game_filter.lower() or entry.category.lower() == game_filter.lower():
                for candidate in (
                    entry.category,
                    safe_game_folder_name(entry.category),
                    entry.title,
                    safe_game_folder_name(entry.title),
                ):
                    if candidate and candidate not in cand_names:
                        cand_names.append(candidate)
        for cname in cand_names:
            try:
                d = APP_DIR / cname
                if d.is_dir() and d not in dirs:
                    dirs.append(d)
            except OSError:
                continue
        if any("link to the past" in c.lower() for c in cand_names):
            desk_alttp = Path.home() / "Desktop" / "Emulation & Randomizers" / "A Link to the Past Randomizer ROMs"
            if desk_alttp.is_dir():
                dirs.append(desk_alttp)

    roms: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        for root_dir, _, files in os.walk(d):
            for fn in files:
                p = Path(root_dir) / fn
                if p.suffix.lower() in exts:
                    key = str(p.resolve())
                    if key not in seen:
                        seen.add(key)
                        roms.append(p)
    roms.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return roms


def list_msu_packs() -> list[Path]:
    if not MSU_DIR.is_dir():
        return []
    packs = []
    for d in sorted(MSU_DIR.iterdir()):
        if d.is_dir() and any(f.suffix.lower() == ".pcm" for f in d.iterdir() if f.is_file()):
            packs.append(d)
    return packs


def cleanup_msu_links() -> None:
    active = load_json_file(MSU_ACTIVE_PATH, [])
    for p_str in active:
        p = Path(p_str)
        try:
            if p.is_symlink() or p.is_file():
                p.unlink()
        except OSError:
            pass
    try:
        if MSU_ACTIVE_PATH.is_file():
            MSU_ACTIVE_PATH.unlink()
    except OSError:
        pass


def _link_or_copy_msu_file(src: Path, dst: Path) -> bool:
    """Create symlink, falling back to hardlink (no admin needed on Windows) or copy."""
    try:
        os.symlink(src, dst)
        return True
    except OSError:
        pass
    try:
        os.link(src, dst)
        return True
    except OSError:
        pass
    try:
        shutil.copy2(src, dst)
        return True
    except OSError:
        return False


def apply_msu_pack(rom_path: Path, msu_choice: str) -> None:
    cleanup_msu_links()
    if not msu_choice or msu_choice == "None":
        return
    packs = list_msu_packs()
    if not packs:
        return
    if msu_choice == "Random Installed Pack":
        pack_dir = random.choice(packs)
    else:
        pack_dir = MSU_DIR / msu_choice
        if not pack_dir.is_dir():
            return

    rom_dir = rom_path.parent
    rom_base = rom_path.stem
    created: list[str] = []

    # Create empty <RomBase>.msu if pack has one or touch a marker
    msu_target = rom_dir / f"{rom_base}.msu"
    src_msus = [f for f in pack_dir.iterdir() if f.is_file() and f.suffix.lower() == ".msu"]
    if not msu_target.exists():
        if src_msus:
            if _link_or_copy_msu_file(src_msus[0], msu_target):
                created.append(str(msu_target))
        else:
            try:
                msu_target.write_bytes(b"")
                created.append(str(msu_target))
            except OSError:
                pass

    for f in pack_dir.iterdir():
        if f.is_file() and f.suffix.lower() == ".pcm":
            m = re.search(r"-(\d+)\.pcm$", f.name, re.IGNORECASE)
            if not m:
                continue
            track_num = m.group(1)
            dst = rom_dir / f"{rom_base}-{track_num}.pcm"
            if not dst.exists():
                if _link_or_copy_msu_file(f, dst):
                    created.append(str(dst))

    save_json_file(MSU_ACTIVE_PATH, created)


def update_poptracker_config(pack: dict | None, at_uri: str | None = None, at_slot: str | None = None) -> None:
    cfg = load_json_file(POPTRACKER_CFG, {})
    if pack:
        cfg["pack"] = {
            "path": pack["path"],
            "uid": pack["uid"],
            "variant": pack["variant"],
            "version": pack["version"],
        }
    if at_uri is not None:
        cfg["at_uri"] = at_uri
    if at_slot is not None:
        cfg["at_slot"] = at_slot
    save_json_file(POPTRACKER_CFG, cfg)


def _kill_windows_helper_scripts(script_names: tuple[str, ...]) -> None:
    """Terminate leftover Windows python/pythonw processes running any of the given helper scripts."""
    if os.name != "nt" or not script_names:
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    my_pid = os.getpid()
    conds = " -or ".join(f"$_.CommandLine -like '*{name}*'" for name in script_names)
    ps_cmd = (
        f"Get-CimInstance Win32_Process | "
        f"Where-Object {{ $_.ProcessId -ne {my_pid} -and $_.CommandLine -and ({conds}) }} | "
        f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            timeout=4,
        )
    except Exception:
        pass


def preflight_check_launch(
    rom_path: Path | None,
    emu_key: str,
    pack: dict | None = None,
    use_sni: bool = True,
    ap_room: dict | None = None,
) -> tuple[list[str], list[str]]:
    """Run pre-flight health checks before launching the emulator stack.

    Returns (errors, warnings):
      - errors: blocking issues (missing/empty ROM, missing emulator binary)
      - warnings: non-blocking issues (missing PopTracker pack/binary, missing SNI/AP client)
    """
    errors: list[str] = []
    warnings: list[str] = []

    if rom_path is None:
        errors.append("No ROM file is selected.")
    elif not rom_path.is_file():
        errors.append(f"ROM file not found:\n{rom_path}")
    else:
        try:
            if rom_path.stat().st_size == 0:
                errors.append(f"ROM file is empty (0 bytes):\n{rom_path}")
        except OSError as exc:
            errors.append(f"ROM file cannot be read:\n{rom_path}\n({exc})")

    if IS_WINDOWS:
        if emu_key == "snes9x_nwa":
            if not SNES9X_BIN.is_file():
                errors.append(f"Snes9x-nwa executable not found:\n{SNES9X_BIN}")
        elif emu_key.startswith("retroarch"):
            try:
                from emulator_settings import resolve_logical_path
                ra_exe = resolve_logical_path("retroarch")
            except Exception:
                ra_exe = Path(r"C:\RetroArch-Win64\retroarch.exe")
            if not ra_exe.is_file():
                errors.append(f"RetroArch executable not found:\n{ra_exe}")
        elif emu_key == "bizhawk":
            if not BIZHAWK_BIN.is_file():
                errors.append(f"BizHawk executable not found:\n{BIZHAWK_BIN}")
    elif IS_MACOS:
        if emu_key.startswith("retroarch"):
            try:
                from emulator_settings import _detect_macos_retroarch_bin, resolve_logical_path
                ra_exe = resolve_logical_path("retroarch")
                if not ra_exe.is_file():
                    ra_exe = _detect_macos_retroarch_bin()
            except Exception:
                ra_exe = Path("/Applications/RetroArch.app/Contents/MacOS/RetroArch")
            if not ra_exe.is_file() and not shutil.which("retroarch"):
                errors.append(f"RetroArch not found on macOS:\n{ra_exe}")
        elif emu_key == "bizhawk":
            if not BIZHAWK_BIN.exists():
                errors.append(f"BizHawk not found:\n{BIZHAWK_BIN}")
    else:
        if emu_key.startswith("retroarch"):
            has_fp_ra = False
            if shutil.which("flatpak"):
                try:
                    r = subprocess.run(
                        ["flatpak", "info", "org.libretro.RetroArch"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                    )
                    has_fp_ra = r.returncode == 0
                except Exception:
                    pass
            if not has_fp_ra and not shutil.which("retroarch"):
                errors.append("RetroArch not found (neither Flatpak org.libretro.RetroArch nor native retroarch is installed).")
        elif emu_key == "bizhawk":
            if not BIZHAWK_BIN.is_file():
                errors.append(f"BizHawk script not found:\n{BIZHAWK_BIN}")

    if pack:
        pack_path = Path(str(pack.get("path", "")))
        if not str(pack.get("path", "")).strip() or not pack_path.exists():
            warnings.append(f"Selected PopTracker pack is missing on disk:\n{pack.get('label', pack_path)}")
        if not POPTRACKER_BIN.is_file():
            warnings.append(f"PopTracker executable not found:\n{POPTRACKER_BIN}")

    if use_sni and not SNI_BIN.is_file():
        warnings.append(f"SNI auto-tracking executable not found:\n{SNI_BIN}")

    if ap_room and not ARCHIPELAGO_BIN.is_file():
        warnings.append(f"Archipelago client not found:\n{ARCHIPELAGO_BIN}")

    return errors, warnings


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _graceful_close_kwin_windows(wait_secs: float = 0.6) -> None:
    """Ask KWin to close PopTracker and Archipelago windows cleanly so SDL2/Kivy/Qt exit with no crash report."""
    if not IS_LINUX or not shutil.which("qdbus6"):
        return
    import tempfile
    js = """
(function() {
    const wins = workspace.windowList();
    for (let i = 0; i < wins.length; i++) {
        const w = wins[i];
        if (!w) continue;
        const cls = String(w.resourceClass || "").toLowerCase();
        const cap = String(w.caption || "").toLowerCase();
        if (
            cls.indexOf("poptracker") !== -1 || cap.indexOf("poptracker") !== -1 ||
            cls.indexOf("archipelago") !== -1 || cap.indexOf("archipelago") !== -1 ||
            cap.indexOf("sni client") !== -1 || cls.indexOf("kivy") !== -1
        ) {
            w.closeWindow();
        }
    }
})();
"""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".js", prefix="kwin_close_apps_", delete=False) as f:
            f.write(js)
            tmp = f.name
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "loadScript", tmp, "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "start"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        time.sleep(wait_secs)
        subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_close_pt"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except Exception:
        pass
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def terminate_appimage_safely(keyword: str, wait_secs: float = 3.0) -> None:
    """Terminate an AppImage's inner processes bottom-up BEFORE AppRun / FUSE mount so Linux never raises SIGBUS."""
    if not IS_LINUX:
        return
    kw = keyword.lower()
    self_pid = os.getpid()
    parent_pid = os.getppid()
    own_scripts = ("rando_launcher.py", "rando_timer.py", "ap-overlay.py", "kwin_snap.py", "rando_sync.py")

    def _read_ppid(pid: int) -> int:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat.rfind(")")
            if rparen != -1:
                fields = stat[rparen + 2:].split()
                if len(fields) >= 2:
                    return int(fields[1])
        except (OSError, ValueError):
            pass
        return 0

    def _scan() -> tuple[dict[int, int], list[int]]:
        """Return ({inner_pid: ppid}, [wrapper_pids]).
        Wrappers include both the .AppImage FUSE daemon AND AppRun — killing AppRun early causes
        the FUSE daemon to unmount /tmp/.mount_* immediately, hitting still-exiting children with SIGBUS!
        """
        inner: dict[int, int] = {}
        wrappers: list[int] = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return inner, wrappers
        for name in entries:
            if not name.isdigit():
                continue
            pid = int(name)
            if pid in (self_pid, parent_pid):
                continue
            try:
                raw_cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                continue
            if not raw_cmd:
                continue
            argv = [part.decode("utf-8", errors="ignore") for part in raw_cmd.split(b"\x00") if part]
            if not argv:
                continue
            joined = " ".join(argv).lower()
            if any(s in joined for s in own_scripts):
                continue
            try:
                exe = os.readlink(f"/proc/{pid}/exe").lower()
            except OSError:
                exe = ""
            if kw not in joined and kw not in exe:
                continue
            try:
                comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
            except OSError:
                comm = ""
            argv0 = argv[0].lower()
            is_apprun = comm == "apprun" or any(a.lower().endswith("/apprun") for a in argv[:2])
            is_fuse = argv0.endswith(".appimage") or exe.endswith(".appimage")
            if is_fuse or is_apprun:
                wrappers.append(pid)
            else:
                inner[pid] = _read_ppid(pid)
        return inner, wrappers

    def _stop_pids(pids: list[int], timeout: float) -> None:
        alive = [p for p in pids if _pid_alive(p)]
        if not alive:
            return
        for pid in alive:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.monotonic() + timeout
        while alive and time.monotonic() < deadline:
            alive = [p for p in alive if _pid_alive(p)]
            if not alive:
                return
            time.sleep(0.1)
        if alive:
            for pid in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            kill_deadline = time.monotonic() + 0.5
            while alive and time.monotonic() < kill_deadline:
                alive = [p for p in alive if _pid_alive(p)]
                if not alive:
                    return
                time.sleep(0.05)

    # 1. Terminate inner processes strictly bottom-up (leaves like ArchipelagoSNIClient before ArchipelagoLauncher)
    for _ in range(5):
        inner, _ = _scan()
        if not inner:
            break
        parent_set = set(inner.values())
        leaves = [pid for pid in inner if pid not in parent_set]
        wave = leaves if leaves else list(inner.keys())
        _stop_pids(wave, wait_secs)

    # 2. Wait for AppRun and the AppImage FUSE wrapper to unmount & exit naturally now that all inner apps are gone
    _, wrappers = _scan()
    fuse_deadline = time.monotonic() + 1.0
    while wrappers and time.monotonic() < fuse_deadline:
        wrappers = [pid for pid in wrappers if _pid_alive(pid)]
        if not wrappers:
            return
        time.sleep(0.05)

    # 3. Only if all inner processes are confirmed gone, gently terminate any lingering wrapper
    inner, wrappers = _scan()
    if not inner and wrappers:
        for pid in wrappers:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _run_quiet(cmd: list[str], timeout: float = 4.0, creationflags: int = 0) -> None:
    """Run a helper command safely with a timeout, never raising if the binary is absent or slow."""
    try:
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": timeout,
        }
        if IS_WINDOWS and creationflags:
            kwargs["creationflags"] = creationflags
        subprocess.run(cmd, **kwargs)
    except Exception:
        pass


def cleanup_stale_processes() -> None:
    """Terminate leftover zombie SNI, Archipelago, timer, overlay, and snapper processes before launch."""
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for img in (
            "sni.exe",
            "ArchipelagoSNIClient.exe",
            "ArchipelagoLauncher.exe",
            "ArchipelagoBizHawkClient.exe",
            "ArchipelagoZelda1Client.exe",
            "ArchipelagoServer.exe",
        ):
            _run_quiet(["taskkill", "/F", "/IM", img], timeout=5, creationflags=flags)
        _kill_windows_helper_scripts(("rando_timer.py", "ap-overlay.py", "kwin_snap.py"))
        return

    if IS_LINUX:
        _graceful_close_kwin_windows(wait_secs=0.45)
        terminate_appimage_safely("archipelago", wait_secs=1.5)
    elif IS_MACOS:
        _run_quiet(["pkill", "-fi", "[A]rchipelago"], timeout=4)

    for pat in (
        "[k]win_snap.py",
        "[r]ando_timer.py",
        "[a]p-overlay.py",
    ):
        _run_quiet(["pkill", "-fi", pat], timeout=4)
    # Use exact comm match (-x) for SNI so we NEVER match ArchipelagoSNIClient or its AppImage FUSE wrapper
    _run_quiet(["pkill", "-x", "sni"], timeout=4)
    if IS_LINUX and shutil.which("qdbus6"):
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_rando_timer_pin"], timeout=3)


def close_all_apps(sync_dir: Path | str | None = None) -> None:
    prefs = load_json_file(PREFS_PATH, {})
    target_sync = sync_dir or prefs.get("sync_dir") or DEFAULT_SYNC_DIR
    auto_sync = bool(prefs.get("sync_enabled", bool(prefs.get("sync_dir")))) and bool(prefs.get("auto_sync", True))

    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for img in (
            "snes9x-x64.exe",
            "snes9x.exe",
            "retroarch.exe",
            "EmuHawk.exe",
            "poptracker.exe",
            "ArchipelagoSNIClient.exe",
            "ArchipelagoLauncher.exe",
            "ArchipelagoBizHawkClient.exe",
            "ArchipelagoZelda1Client.exe",
            "ArchipelagoServer.exe",
        ):
            _run_quiet(["taskkill", "/IM", img], timeout=5, creationflags=flags)
        time.sleep(0.35)
        for img in (
            "snes9x-x64.exe",
            "snes9x.exe",
            "retroarch.exe",
            "EmuHawk.exe",
            "poptracker.exe",
            "ArchipelagoSNIClient.exe",
            "ArchipelagoLauncher.exe",
            "ArchipelagoBizHawkClient.exe",
            "ArchipelagoZelda1Client.exe",
            "ArchipelagoServer.exe",
            "sni.exe",
        ):
            _run_quiet(["taskkill", "/F", "/IM", img], timeout=5, creationflags=flags)
        _kill_windows_helper_scripts(("rando_timer.py", "ap-overlay.py", "kwin_snap.py"))
        # Wait ~500ms after emulator termination so SRAM flushes cleanly to disk before pushing saves
        time.sleep(0.5)
        try:
            from kwin_snap import restore_plasma_panel
            restore_plasma_panel()
        except Exception:
            pass
        if auto_sync:
            try:
                run_sync(target_sync)
            except Exception:
                pass
        return

    if IS_LINUX:
        # Close PopTracker & Archipelago gracefully via KWin first so SDL2/Kivy/Qt exit cleanly without a crash dialog
        _graceful_close_kwin_windows(wait_secs=0.6)
        # Safely close any remaining Archipelago / PopTracker AppImage children BEFORE their FUSE mount wrapper
        terminate_appimage_safely("archipelago", wait_secs=2.0)
        terminate_appimage_safely("poptracker", wait_secs=1.5)
    elif IS_MACOS:
        _run_quiet(["pkill", "-fi", "[A]rchipelago"], timeout=4)
        _run_quiet(["pkill", "-fi", "[P]opTracker"], timeout=4)

    for pat in (
        "[k]win_snap.py",
        "[r]ando_timer.py",
        "[a]p-overlay.py",
        "[r]etroarch",
        "[E]muHawk.exe",
        "[s]nes9x",
    ):
        _run_quiet(["pkill", "-fi", pat], timeout=4)
    # Use exact comm match (-x) for SNI so we NEVER match ArchipelagoSNIClient or its AppImage FUSE wrapper
    _run_quiet(["pkill", "-x", "sni"], timeout=4)
    if IS_LINUX and shutil.which("flatpak"):
        _run_quiet(["flatpak", "kill", "org.libretro.RetroArch"], timeout=4)
    if IS_LINUX and shutil.which("qdbus6"):
        _run_quiet(["qdbus6", "org.kde.KWin", "/Scripting", "unloadScript", "snes_rando_timer_pin"], timeout=3)
    marker = APP_DIR / ".taskbar-restore"
    if marker.is_file():
        if IS_LINUX and shutil.which("qdbus6"):
            _run_quiet(
                ["qdbus6", "org.kde.plasmashell", "/PlasmaShell", "evaluateScript",
                 "for (var i = 0; i < panelIds.length; i++) panelById(panelIds[i]).hiding = 'none';"],
                timeout=3,
            )
        try:
            marker.unlink()
        except OSError:
            pass
    # Wait ~500ms after emulator termination so SRAM flushes cleanly to disk before pushing saves
    time.sleep(0.5)
    if auto_sync:
        try:
            run_sync(target_sync)
        except Exception:
            pass


def ensure_deck_presets() -> dict:
    """Load Steam Deck ALTTPR presets (falling back to tracked alttpr-presets.json with Linux paths)."""
    if PRESETS_DECK_PATH.is_file():
        return load_json_file(PRESETS_DECK_PATH, {})
    base = load_json_file(PRESETS_TRACKED_PATH, {})
    base["output_dir"] = str(APP_DIR / "A Link to the Past")
    if ":\\" in str(base.get("base_rom", "")):
        base["base_rom"] = ""
    save_json_file(PRESETS_DECK_PATH, base)
    return base



def filter_packs_for_game(game: str, all_packs: list[dict]) -> list[dict]:
    """Return only PopTracker packs relevant to the selected SNES game."""
    if not all_packs or not game or game == "All SNES Games":
        return list(all_packs)
    g = game.lower()
    # Check catalog keywords first
    cat_keywords: list[str] = []
    for entry in SNES_CATALOG:
        if entry.title.lower() == g or entry.category.lower() == g:
            cat_keywords.extend(entry.pack_keywords)
            if entry.poptracker_uid:
                cat_keywords.append(entry.poptracker_uid.lower())
    if not cat_keywords:
        cat_keywords = [g]

    matched = []
    for p in all_packs:
        hay = f"{p.get('uid', '')} {p.get('name', '')} {p.get('label', '')} {p.get('path', '')}".lower()
        if any(k in hay for k in cat_keywords):
            matched.append(p)
    return matched


