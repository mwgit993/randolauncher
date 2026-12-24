#!/usr/bin/env python3
"""3-Tab Archipelago Hub for Rando Launcher.

Tabs:
1. Create YAML      — Pick a game, enter Player Name, choose preset/options, export .yaml for Discord
2. Host Multiworld  — Collect friends' .yaml files (drag-and-drop or browse), zip for archipelago.gg or generate locally
3. Join Multiworld  — Paste an archipelago.gg/room/... link, pick your name, auto-download & patch ROM from Base ROM Vault, and launch!
"""

from __future__ import annotations

import datetime
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ap_manager import (
    AP_SOLO_RUNS_PATH,
    YAML_PRESETS_PATH,
    ApWorldManagerDialog,
    SoloApTab,
)
from base_rom_vault import (
    BaseRomVaultDialog,
    ToolStatusStrip,
    find_vault_slot_for_ap_game,
    pick_file_native,
    pick_files_native,
    sync_vault_to_ap_host_yaml,
)
from core.paths import (
    APP_DIR,
    IS_MACOS,
    IS_WINDOWS,
    SCRIPT_DIR,
    _popen_detached,
    _win_pythonw,
    open_path_native,
    safe_game_folder_name,
)
from game_catalog import GameCatalogDialog, SNES_CATALOG, load_favorite_ids
from kwin_snap import compute_geometries, detect_screen_size
from seed_roller import (
    ROLLER_SPECS,
    _format_yaml_value,
    field_visible_in_tier,
    find_archipelago_appimage,
    get_ap_spec,
    load_roller_prefs,
)

AP_ROOMS_PATH = APP_DIR / "ap-rooms.json"
AP_ROOMS_DIR = APP_DIR / "AP Rooms"
AP_YAMLS_DIR = APP_DIR / "Archipelago YAMLs"
AP_OVERLAY_PATH = SCRIPT_DIR / "ap-overlay.py"
PREFS_PATH = APP_DIR / "launcher-prefs.json"


def _open_folder_native(path: Path) -> None:
    open_path_native(str(path))


# ---------------------------------------------------------------------------
# Archipelago Game Mapping (Catalog -> Official AP Game Name)
# ---------------------------------------------------------------------------

AP_GAME_NAME_MAP: dict[str, str] = {
    "alttp": "A Link to the Past",
    "super_metroid": "Super Metroid",
    "smz3": "SMZ3",
    "smw": "Super Mario World",
    "soul_blazer": "Soul Blazer",
    "dkc3": "Donkey Kong Country 3",
    "dkc2": "Donkey Kong Country 2",
    "ffmq": "Final Fantasy Mystic Quest",
    "kirby_dl3": "Kirby's Dream Land 3",
    "lufia2": "Lufia II Ancient Cave",
    "secret_of_evermore": "Secret of Evermore",
    "yoshis_island": "Yoshi's Island",
    "earthbound": "EarthBound",
    "terranigma": "Terranigma",
    "mmx": "Mega Man X",
    "mmx2": "Mega Man X2",
    "mmx3": "Mega Man X3",
    "sm64": "Super Mario 64",
    "paper_mario": "Paper Mario",
    "pokemon_emerald": "Pokemon Emerald",
    "pokemon_firered": "Pokemon FireRed",
    "minish_cap": "The Minish Cap",
    "metroid_zm": "Metroid Zero Mission",
    "metroid_fusion": "Metroid Fusion",
    "mlss": "Mario & Luigi Superstar Saga",
    "pokemon_red": "Pokemon Red and Blue",
    "pokemon_crystal": "Pokemon Crystal",
    "ladx": "Links Awakening DX",
    "zelda1": "The Legend of Zelda",
    "ff1": "Final Fantasy",
    "castlevania_sotn": "Castlevania - Symphony of the Night",
}


def _load_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _parse_yaml_summary(path: Path) -> tuple[str, str]:
    """Quickly extract (player_name, game_name) from an Archipelago .yaml file."""
    player = path.stem
    game = "Unknown"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        m_name = re.search(r"^\s*name\s*:\s*['\"]?([^'\"\r\n#]+)['\"]?", text, re.MULTILINE)
        if m_name:
            player = m_name.group(1).strip()
        m_game = re.search(r"^\s*game\s*:\s*['\"]?([^'\"\r\n#]+)['\"]?", text, re.MULTILINE)
        if m_game:
            game = m_game.group(1).strip()
    except Exception:
        pass
    return player, game


def _extract_room_id(raw: str) -> str:
    """Extract room ID from either a full archipelago.gg/room/XXXX URL or a bare room ID."""
    s = raw.strip()
    m = re.search(r"/room/([A-Za-z0-9_-]+)", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", s):
        return s
    return ""


def fetch_archipelago_room(url_or_id: str) -> dict[str, Any]:
    """Fetch room server port, player list, and .ap* patch links from archipelago.gg."""
    room_id = _extract_room_id(url_or_id)
    if not room_id:
        raise ValueError("Please paste a valid archipelago.gg/room/... link.")

    room_url = f"https://archipelago.gg/room/{room_id}"
    api_url = f"https://archipelago.gg/api/room_status/{room_id}"

    headers = {"User-Agent": "Rando-Launcher/1.0"}
    api_data: dict[str, Any] = {}
    try:
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            api_data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        api_data = {}

    html_text = ""
    try:
        req2 = urllib.request.Request(room_url, headers=headers)
        with urllib.request.urlopen(req2, timeout=15) as resp2:
            html_text = resp2.read().decode("utf-8", errors="replace")
    except Exception as exc:
        if not api_data:
            raise RuntimeError(f"Could not reach archipelago.gg for room {room_id}: {exc}")

    port = api_data.get("last_port")
    if not port and html_text:
        m_port = re.search(r"archipelago\.gg:(\d{4,5})", html_text)
        if m_port:
            port = int(m_port.group(1))
    host = f"archipelago.gg:{port}" if port else "archipelago.gg"

    # Build slot -> download URL map from API downloads list & HTML fallback
    dl_map: dict[int, str] = {}
    for entry in api_data.get("downloads", []) or []:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            try:
                slot_num = int(entry[0])
                dl_path = str(entry[1])
                if dl_path.startswith("/"):
                    dl_path = "https://archipelago.gg" + dl_path
                dl_map[slot_num] = dl_path
            except Exception:
                pass

    if not dl_map and html_text:
        for m in re.finditer(r'href="(/dl_patch/[^"]+)"', html_text):
            p_url = "https://archipelago.gg" + m.group(1)
            # Slot number is often at the end of /dl_patch/<seed>/<slot>
            m_slot = re.search(r"/(\d+)$", m.group(1))
            if m_slot:
                dl_map[int(m_slot.group(1))] = p_url

    players: list[dict[str, Any]] = []
    raw_players = api_data.get("players", []) or []
    for idx, item in enumerate(raw_players, start=1):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            players.append(
                {
                    "slot": idx,
                    "name": str(item[0]),
                    "game": str(item[1]),
                    "patch_url": dl_map.get(idx, ""),
                }
            )

    if not players and html_text:
        # Fallback regex parse of room table rows
        for m in re.finditer(
            r"<tr[^>]*>\s*<td[^>]*>\s*(\d+)\s*</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>",
            html_text,
            re.DOTALL | re.IGNORECASE,
        ):
            slot_num = int(m.group(1))
            p_name = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            g_name = re.sub(r"<[^>]+>", "", m.group(3)).strip()
            if p_name:
                players.append(
                    {
                        "slot": slot_num,
                        "name": p_name,
                        "game": g_name,
                        "patch_url": dl_map.get(slot_num, ""),
                    }
                )

    return {
        "room_id": room_id,
        "room_url": room_url,
        "host": host,
        "port": port,
        "players": players,
    }


def _client_kind_for_ap_game(ap_game: str) -> str:
    """Resolve the Archipelago client kind ('sni'|'bizhawk'|'zelda1'|'launcher') for an AP game name."""
    g_low = (ap_game or "").strip().lower()
    for spec in ROLLER_SPECS.values():
        if (spec.ap_game_name or "").strip().lower() == g_low or spec.title.strip().lower() == g_low:
            return (spec.ap_client or "sni").lower()
    return "sni"


def ensure_local_ap_server_running(archipelago_file: Path, port: int = 38281, wait_sec: float = 15.0) -> bool:
    """Start ArchipelagoServer in the background for a local .archipelago file and wait until port is listening."""
    import socket

    def _port_open() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.35):
                return True
        except OSError:
            return False

    if _port_open():
        return True

    ap_bin = find_archipelago_appimage()
    if ap_bin is None:
        try:
            from core.paths import ARCHIPELAGO_BIN
            if ARCHIPELAGO_BIN.is_file():
                ap_bin = ARCHIPELAGO_BIN
        except Exception:
            pass
    if ap_bin is None or not archipelago_file.is_file():
        return False

    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    log_path = Path(tempfile.gettempdir()) / "rando-ap-server.log"
    win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
    if IS_WINDOWS:
        srv_exe = ap_bin.parent / "ArchipelagoServer.exe"
        if not srv_exe.is_file():
            srv_exe = ap_bin
        cmd = [str(srv_exe), "--port", str(port), str(archipelago_file)]
        with open(log_path, "wb") as log_fh:
            subprocess.Popen(cmd, env=env, cwd=str(archipelago_file.parent), stdout=log_fh, stderr=subprocess.STDOUT, creationflags=win_flags)
    else:
        # Keep stdin open via POSIX-universal `tail -f /dev/null` (works on Linux AND macOS BSD,
        # unlike GNU-only `sleep infinity`) so MultiServer doesn't exit on EOF after launcher quits.
        sh_script = 'tail -f /dev/null | "$1" Host -- --port "$2" "$3"'
        with open(log_path, "wb") as log_fh:
            subprocess.Popen(
                ["/bin/sh", "-c", sh_script, "_", str(ap_bin), str(port), str(archipelago_file)],
                env=env,
                cwd=str(archipelago_file.parent),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    deadline = time.monotonic() + wait_sec
    while time.monotonic() < deadline:
        if _port_open():
            return True
        time.sleep(0.25)
    return _port_open()


def patch_ap_file_sync(
    patch_file: Path,
    ap_game: str,
    output_dir: Path,
    slot_name: str = "",
) -> Path:
    """Patch a downloaded/local .ap* file using the appropriate multi-console Archipelago client."""
    ap_bin = find_archipelago_appimage()
    if ap_bin is None:
        raise FileNotFoundError("Archipelago not found. Click 'Setup Check' above to download it.")

    # Make sure Base ROM Vault paths are synced into Archipelago's host.yaml
    sync_vault_to_ap_host_yaml()

    client_kind = _client_kind_for_ap_game(ap_game)
    win_client_map = {
        "sni": "ArchipelagoSNIClient.exe",
        "bizhawk": "ArchipelagoBizHawkClient.exe",
        "zelda1": "ArchipelagoZelda1Client.exe",
        "launcher": "ArchipelagoLauncher.exe",
    }
    linux_client_map = {
        "sni": "SNI Client",
        "bizhawk": "BizHawk Client",
        "zelda1": "Zelda 1 Client",
        "launcher": "",
    }

    with tempfile.TemporaryDirectory(prefix="rando_ap_patch_") as tmp_str:
        tmp = Path(tmp_str)
        work_patch = tmp / patch_file.name
        shutil.copy2(patch_file, work_patch)

        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        if os.name == "nt":
            cli_exe = ap_bin.parent / win_client_map.get(client_kind, "ArchipelagoSNIClient.exe")
            if not cli_exe.is_file():
                cli_exe = ap_bin
            if cli_exe.name.lower() == "archipelagolauncher.exe":
                patch_cmd = [str(cli_exe), str(work_patch)]
            else:
                patch_cmd = [str(cli_exe), "--nogui", str(work_patch)]
        else:
            # No-op shims so Archipelago never auto-opens the temp ROM during patching
            noop_bin = tmp / "noop_bin"
            noop_bin.mkdir(exist_ok=True)
            shim_names = ["xdg-open", "kde-open", "kde-open5", "kioclient", "kioclient5", "kioclient6"]
            if IS_MACOS:
                shim_names.append("open")
            for cmd_name in shim_names:
                shim = noop_bin / cmd_name
                shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(shim, 0o755)
            env["PATH"] = f"{noop_bin}:{env.get('PATH', '')}"
            sub = linux_client_map.get(client_kind, "SNI Client")
            if sub:
                patch_cmd = [str(ap_bin), sub, "--", "--nogui", str(work_patch)]
            else:
                patch_cmd = [str(ap_bin), str(work_patch)]

        proc = subprocess.Popen(
            patch_cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=win_flags,
        )
        patched_rom: Path | None = None
        captured: list[str] = []
        rom_exts = {
            ".sfc", ".smc", ".gba", ".nds", ".gb", ".gbc",
            ".nes", ".z64", ".n64", ".v64", ".md", ".gen", ".sms", ".bin", ".cue",
        }

        def _scan_roms() -> list[Path]:
            cands = [f for f in tmp.iterdir() if f.is_file() and f.suffix.lower() in rom_exts]
            cands.sort(key=lambda p: (p.suffix.lower() == ".cue", -p.stat().st_size))
            return cands

        line_q: queue.Queue[str | None] = queue.Queue()

        def _drain_stdout() -> None:
            try:
                assert proc.stdout is not None
                for ln in iter(proc.stdout.readline, ""):
                    line_q.put(ln)
            except Exception:
                pass
            finally:
                line_q.put(None)

        threading.Thread(target=_drain_stdout, daemon=True).start()
        eof_seen = False
        deadline = time.monotonic() + 60.0
        try:
            while time.monotonic() < deadline:
                try:
                    line = line_q.get(timeout=0.15)
                except queue.Empty:
                    cands = _scan_roms()
                    if cands and cands[0].stat().st_size > 16384:
                        patched_rom = cands[0]
                        break
                    if eof_seen or proc.poll() is not None:
                        break
                    continue
                if line is None:
                    eof_seen = True
                    if proc.poll() is not None:
                        break
                    continue
                s = line.strip()
                if s:
                    captured.append(s)
                if "Wrote rom file to " in s:
                    cand = s.split("Wrote rom file to ", 1)[1].strip()
                    if os.path.isfile(cand):
                        patched_rom = Path(cand)
                        break
                if "Please connect to an Archipelago server" in s:
                    break
                cands = _scan_roms()
                if cands and cands[0].stat().st_size > 16384:
                    patched_rom = cands[0]
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        if patched_rom is None:
            cands = _scan_roms()
            if cands:
                patched_rom = cands[0]

        if patched_rom is None or not patched_rom.is_file():
            tail = "\n".join(captured[-10:]) or "No output from Archipelago patcher."
            raise RuntimeError(
                f"Could not patch {patch_file.name}.\n"
                f"Make sure your clean base ROM for '{ap_game}' is linked in Base ROM Vault.\n\n{tail}"
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.date.today().strftime("%Y-%m-%d")
        safe_game = re.sub(r'[<>:"/\\|?*]', "", ap_game or "Archipelago").strip()
        safe_slot = re.sub(r'[<>:"/\\|?*]', "", slot_name).strip()
        tag = f" - {safe_slot}" if safe_slot else ""
        final_name = f"{today} - {safe_game}{tag} AP{patched_rom.suffix.lower()}"
        final_path = output_dir / final_name
        shutil.copy2(patched_rom, final_path)

        if patched_rom.suffix.lower() == ".bin":
            cues = list(tmp.glob("*.cue"))
            if cues:
                cue_dst = final_path.with_suffix(".cue")
                try:
                    cue_txt = cues[0].read_text(encoding="utf-8", errors="replace").replace(patched_rom.name, final_path.name)
                    cue_dst.write_text(cue_txt, encoding="utf-8")
                except Exception:
                    shutil.copy2(cues[0], cue_dst)
        return final_path


# ---------------------------------------------------------------------------
# Background Workers
# ---------------------------------------------------------------------------

class _FetchRoomWorker(QObject):
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, url_or_id: str) -> None:
        super().__init__()
        self.url_or_id = url_or_id

    def run(self) -> None:
        try:
            self.finished.emit(fetch_archipelago_room(self.url_or_id))
        except Exception as exc:
            self.failed.emit(str(exc))


class _DownloadAndPatchWorker(QObject):
    status = Signal(str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, patch_url: str, local_patch: Path | None, ap_game: str, slot_name: str, out_dir: Path) -> None:
        super().__init__()
        self.patch_url = patch_url
        self.local_patch = local_patch
        self.ap_game = ap_game
        self.slot_name = slot_name
        self.out_dir = out_dir

    def run(self) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="rando_dl_patch_") as tmp_str:
                tmp = Path(tmp_str)
                if self.local_patch and self.local_patch.is_file():
                    patch_path = self.local_patch
                else:
                    self.status.emit("Downloading patch file from archipelago.gg...")
                    req = urllib.request.Request(self.patch_url, headers={"User-Agent": "Rando-Launcher/1.0"})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        cd = resp.headers.get("Content-Disposition", "")
                        m_fn = re.search(r'filename="?([^";]+)"?', cd)
                        fname = m_fn.group(1) if m_fn else f"{self.slot_name or 'player'}.apbp"
                        patch_path = tmp / fname
                        patch_path.write_bytes(resp.read())

                self.status.emit(f"Patching ROM for {self.ap_game} using Base ROM Vault...")
                final_rom = patch_ap_file_sync(
                    patch_file=patch_path,
                    ap_game=self.ap_game,
                    output_dir=self.out_dir,
                    slot_name=self.slot_name,
                )
                self.finished.emit(str(final_rom))
        except Exception as exc:
            self.failed.emit(str(exc))


class _LocalGenerateWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, yaml_paths: list[Path], output_dir: Path) -> None:
        super().__init__()
        self.yaml_paths = yaml_paths
        self.output_dir = output_dir

    def run(self) -> None:
        try:
            ap_bin = find_archipelago_appimage()
            if ap_bin is None:
                raise FileNotFoundError("Archipelago not found. Use 'Setup Check' above to download it.")
            sync_vault_to_ap_host_yaml()
            self.output_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="rando_ap_gen_") as tmp_str:
                pdir = Path(tmp_str) / "Players"
                pdir.mkdir()
                for idx, yp in enumerate(self.yaml_paths, start=1):
                    shutil.copy2(yp, pdir / f"{idx:02d}_{yp.name}")
                env = os.environ.copy()
                env.pop("VIRTUAL_ENV", None)
                before = {p.name for p in self.output_dir.glob("AP_*.zip")}
                win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                if os.name == "nt":
                    gen_exe = ap_bin.parent / "ArchipelagoGenerate.exe"
                    if not gen_exe.is_file():
                        gen_exe = ap_bin
                    gen_cmd = [str(gen_exe), "--player_files_path", str(pdir), "--outputpath", str(self.output_dir)]
                else:
                    gen_cmd = [str(ap_bin), "Generate", "--", "--player_files_path", str(pdir), "--outputpath", str(self.output_dir)]
                res = subprocess.run(
                    gen_cmd,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    creationflags=win_flags,
                )
                after = sorted(self.output_dir.glob("AP_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
                new_zips = [p for p in after if p.name not in before]
                if res.returncode != 0 or not (new_zips or after):
                    msg = (res.stderr or res.stdout or "Archipelago Generate failed.").strip()
                    raise RuntimeError("\n".join(msg.splitlines()[-12:]))
                self.finished.emit(str((new_zips or after)[0]))
        except Exception as exc:
            self.failed.emit(str(exc))


# ---------------------------------------------------------------------------
# Drag-and-Drop YAML Table for Host Tab
# ---------------------------------------------------------------------------

class YamlDropTable(QTableWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(0, 3, parent)
        self.setAcceptDrops(True)
        self.setHorizontalHeaderLabels(["Player Name", "Game", "YAML File"])
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        hdr = self.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 150)
        self.setColumnWidth(1, 210)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        paths = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith((".yaml", ".yml")):
                    paths.append(p)
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


# ---------------------------------------------------------------------------
# 3-Tab Archipelago Hub Dialog
# ---------------------------------------------------------------------------

class ArchipelagoHubDialog(QDialog):
    """Unified 3-tab Archipelago Multiworld Hub: Create YAML | Host | Join."""

    def __init__(
        self,
        packs: list[dict],
        msu_packs: list[Path],
        selected_game: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Archipelago Multiworld")
        self.resize(740, 620)
        self.packs = packs
        self.msu_packs = msu_packs
        self.selected_game = selected_game
        self.rooms: list[dict] = _load_json(AP_ROOMS_PATH, [])
        self.prefs: dict = _load_json(PREFS_PATH, {})
        self.selected_room: dict | None = None
        self.latest_yaml_path: Path | None = None
        self.host_yamls: list[Path] = []
        self.fetched_room: dict[str, Any] | None = None
        self.yaml_field_widgets: dict[str, QWidget] = {}
        self.yaml_row_meta: list[tuple[Any, QWidget, QWidget | None, QWidget]] = []
        self.yaml_section_widgets: dict[str, QWidget] = {}
        self.yaml_tier_buttons: dict[str, QPushButton] = {}
        self.yaml_detail_tier: str = "basic"
        self.yaml_presets_db: dict[str, dict[str, dict[str, Any]]] = _load_json(YAML_PRESETS_PATH, {})
        if not isinstance(self.yaml_presets_db, dict):
            self.yaml_presets_db = {}
        self._auto_launch_after_patch: bool = False

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # Shared Top Bar: Tool Readiness Strip + APWorlds + Base ROM Vault buttons
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.tool_strip = ToolStatusStrip(self)
        top_row.addWidget(self.tool_strip, 1)

        btn_apworlds = QPushButton("Advanced: .apworlds")
        btn_apworlds.setToolTip("Optional: manage custom/unofficial .apworld files (most games auto-download automatically)")
        btn_apworlds.clicked.connect(self._open_apworld_manager)
        top_row.addWidget(btn_apworlds)

        btn_vault = QPushButton("Clean Base ROMs...")
        btn_vault.setToolTip("Link your original unmodified ROMs once for automatic patching")
        btn_vault.clicked.connect(self._open_vault)
        top_row.addWidget(btn_vault)
        root.addLayout(top_row)

        # 4 Plain-English Goal Tabs (Solo & Join first for beginners!)
        self.tabs = QTabWidget()
        self.solo_tab = SoloApTab(
            patch_fn=patch_ap_file_sync,
            player_name_getter=lambda: (
                self.yaml_player_edit.text().strip()
                if getattr(self, "yaml_player_edit", None) is not None
                else ""
            ) or str(self.prefs.get("ap_player_name") or "Player1"),
            parent=self,
        )
        self.solo_tab.launch_slot_requested.connect(self._launch_solo_slot)
        self.tabs.addTab(self.solo_tab, "Play Solo / Cross-Game")
        self.tabs.addTab(self._build_join_tab(), "Join a Friend's Room")
        self.tabs.addTab(self._build_yaml_tab(), "Create My Settings (.yaml)")
        self.tabs.addTab(self._build_host_tab(), "Host for Friends")
        # Default to Join a Friend's Room if saved rooms exist, otherwise Play Solo
        if self.rooms:
            self.tabs.setCurrentIndex(1)
        root.addWidget(self.tabs, 1)

        # Auto-detect an archipelago.gg/room/... link on the clipboard for 1-click Join
        QTimer.singleShot(150, self._check_clipboard_room_link)

    def _open_vault(self, focus_key: str = "") -> None:
        dlg = BaseRomVaultDialog(focus_key=focus_key, parent=self)
        dlg.exec()

    def _open_apworld_manager(self) -> None:
        dlg = ApWorldManagerDialog(parent=self)
        dlg.exec()

    def _check_clipboard_room_link(self) -> None:
        try:
            clip = (QApplication.clipboard().text() or "").strip()
        except Exception:
            return
        if "archipelago.gg/room/" in clip and not self.room_link_edit.text().strip():
            self.room_link_edit.setText(clip)
            self.tabs.setCurrentIndex(1)
            self._fetch_room()

    def _launch_solo_slot(self, room: dict) -> None:
        # Auto-select matching PopTracker pack if available
        g_low = str(room.get("name", "")).lower()
        for pk in self.packs:
            hay = f"{pk.get('label', '')} {pk.get('name', '')} {pk.get('uid', '')}".lower()
            if any(tok in hay for tok in g_low.split() if len(tok) >= 4):
                room["pack_label"] = pk.get("label", "")
                break
        self.rooms = [r for r in self.rooms if r.get("name") != room["name"]]
        self.rooms.insert(0, room)
        _save_json(AP_ROOMS_PATH, self.rooms)
        self.selected_room = room
        self.accept()

    # =======================================================================
    # TAB 1: CREATE YAML
    # =======================================================================

    def _build_yaml_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(10)

        info = QLabel(
            "Step 1 for every player: pick your game and options, then save your .yaml file and send it to the host."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        top_form = QFormLayout()
        top_form.setSpacing(8)
        top_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.yaml_player_edit = QLineEdit(str(self.prefs.get("ap_player_name") or ""))
        self.yaml_player_edit.setMaxLength(16)
        self.yaml_player_edit.setPlaceholderText("Your Player / Slot Name (max 16 chars, e.g. Mike)")
        top_form.addRow("Player Name:", self.yaml_player_edit)

        # Build AP-ready game list (favorites first) and use a Browse AP Games button instead of a tall dropdown
        self._ap_game_entries: list[tuple[str, str, str]] = []  # (catalog_id, display_title, ap_game_name)
        self._ap_game_map: dict[str, tuple[str, str]] = {}  # catalog_id -> (display_title, ap_game_name)
        fav_ids = load_favorite_ids()
        fav_items: list[tuple[str, str, str]] = []
        other_items: list[tuple[str, str, str]] = []
        for entry in sorted(SNES_CATALOG, key=lambda e: e.title.lower()):
            spec = ROLLER_SPECS.get(entry.id)
            ap_name = (spec.ap_game_name if spec and spec.ap_game_name else "") or AP_GAME_NAME_MAP.get(entry.id)
            if not ap_name:
                continue
            item = (entry.id, entry.title, ap_name)
            self._ap_game_map[entry.id] = (entry.title, ap_name)
            if entry.id in fav_ids:
                fav_items.append(item)
            else:
                other_items.append(item)
        self._ap_game_entries = fav_items + other_items
        self._selected_ap_game: tuple[str, str] | None = (
            (self._ap_game_entries[0][0], self._ap_game_entries[0][2]) if self._ap_game_entries else None
        )

        # Pre-select the launcher's currently selected game if present
        if self.selected_game:
            sg = self.selected_game.lower()
            for cid, title, ap_nm in self._ap_game_entries:
                if title.lower() == sg or ap_nm.lower() == sg:
                    self._selected_ap_game = (cid, ap_nm)
                    break

        game_row = QHBoxLayout()
        game_row.setSpacing(8)
        self.yaml_game_label = QLabel("")
        self.yaml_game_label.setStyleSheet(
            "background-color: #10141E; color: #F4F6FB; border: 1px solid #2B354B; "
            "border-radius: 8px; padding: 6px 11px; font-weight: 600;"
        )
        self.btn_browse_ap_games = QPushButton("Browse AP Games...")
        self.btn_browse_ap_games.clicked.connect(self._browse_ap_games)
        game_row.addWidget(self.yaml_game_label, 1)
        game_row.addWidget(self.btn_browse_ap_games)
        top_form.addRow("Game:", game_row)
        self._update_yaml_game_label()

        preset_row = QHBoxLayout()
        self.yaml_preset_combo = QComboBox()
        self.yaml_preset_combo.addItem("Standard (Recommended)", "standard")
        self.yaml_preset_combo.addItem("Beginner Friendly (Higher Progression Balancing)", "beginner")
        self.yaml_preset_combo.addItem("Spicy / Fast (Lower Balancing, Minimal Access)", "spicy")
        self.yaml_preset_combo.currentIndexChanged.connect(self._apply_yaml_preset)
        preset_row.addWidget(self.yaml_preset_combo, 1)

        btn_web_opts = QPushButton("Web Options ↗")
        btn_web_opts.setToolTip("Open this game's full official options page on archipelago.gg")
        btn_web_opts.clicked.connect(self._open_web_options)
        preset_row.addWidget(btn_web_opts)
        top_form.addRow("Style:", preset_row)

        # Saved YAML Presets row (synced across devices via yaml-presets.json)
        saved_row = QHBoxLayout()
        self.saved_preset_combo = QComboBox()
        self.saved_preset_combo.currentIndexChanged.connect(self._load_saved_yaml_preset)
        btn_save_preset = QPushButton("Save Preset...")
        btn_save_preset.clicked.connect(self._save_yaml_preset)
        btn_del_preset = QPushButton("Delete")
        btn_del_preset.clicked.connect(self._delete_yaml_preset)
        saved_row.addWidget(self.saved_preset_combo, 1)
        saved_row.addWidget(btn_save_preset)
        saved_row.addWidget(btn_del_preset)
        top_form.addRow("Saved Preset:", saved_row)
        lay.addLayout(top_form)

        # Detail Tier bar: Simple | More Options | All Options + Reset Defaults
        tier_row = QHBoxLayout()
        tier_row.setSpacing(6)
        tier_lbl = QLabel("Options Detail:")
        tier_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px; font-weight: 600;")
        tier_row.addWidget(tier_lbl)
        self.yaml_tier_buttons = {}
        for tkey, tlbl in (("basic", "Simple"), ("standard", "More Options"), ("all", "All Options")):
            b = QPushButton(tlbl)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, tk=tkey: self._set_yaml_detail_tier(tk))
            self.yaml_tier_buttons[tkey] = b
            tier_row.addWidget(b)
        tier_row.addStretch(1)
        btn_reset_yaml = QPushButton("Reset Defaults")
        btn_reset_yaml.clicked.connect(self._reset_yaml_defaults)
        tier_row.addWidget(btn_reset_yaml)
        lay.addLayout(tier_row)

        # Scrollable Game Options Area
        self.yaml_scroll = QScrollArea()
        self.yaml_scroll.setWidgetResizable(True)
        self.yaml_scroll.setStyleSheet(
            "QScrollArea { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        self.yaml_opts_host = QWidget()
        self.yaml_opts_host.setStyleSheet("background-color: #10141E;")
        self.yaml_opts_form = QFormLayout(self.yaml_opts_host)
        self.yaml_opts_form.setContentsMargins(14, 12, 14, 12)
        self.yaml_opts_form.setSpacing(8)
        self.yaml_opts_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.yaml_scroll.setWidget(self.yaml_opts_host)
        lay.addWidget(self.yaml_scroll, 1)

        self.yaml_status = QLabel(f"Saves into {AP_YAMLS_DIR}")
        self.yaml_status.setStyleSheet("color: #8895B0; font-size: 11.5px;")
        lay.addWidget(self.yaml_status)

        btns = QHBoxLayout()
        btn_open_dir = QPushButton("Open YAMLs Folder")
        btn_open_dir.clicked.connect(self._open_yamls_folder)
        btn_copy = QPushButton("Copy YAML Text")
        btn_copy.clicked.connect(self._copy_yaml_text)
        btn_save = QPushButton("Save YAML File")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save_yaml_file)
        btns.addWidget(btn_open_dir)
        btns.addWidget(btn_copy)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

        self._rebuild_yaml_options()
        return w

    def _update_yaml_game_label(self) -> None:
        if not self._selected_ap_game:
            self.yaml_game_label.setText("(Select an Archipelago game)")
            return
        cid, ap_nm = self._selected_ap_game
        title = self._ap_game_map.get(cid, (ap_nm, ap_nm))[0]
        entry = next((e for e in SNES_CATALOG if e.id == cid), None)
        con_tag = f"  [{entry.console}]" if entry else ""
        star = "★ " if cid in load_favorite_ids() else ""
        self.yaml_game_label.setText(f"{star}{title}{con_tag}")

    def _browse_ap_games(self) -> None:
        ap_ids = set(self._ap_game_map.keys())
        dlg = GameCatalogDialog(
            installed_packs=self.packs,
            parent=self,
            allowed_game_ids=ap_ids,
            pick_only=True,
            title_override="Pick an Archipelago Game",
            subtitle_override=f"Showing all {len(ap_ids)} Archipelago-ready games — star favorites to pin them to the top.",
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.picked_game is not None:
            cid = dlg.picked_game.id
            if cid in self._ap_game_map:
                _title, ap_nm = self._ap_game_map[cid]
                self._selected_ap_game = (cid, ap_nm)
                self._update_yaml_game_label()
                self._rebuild_yaml_options()

    def _rebuild_yaml_options(self) -> None:
        while self.yaml_opts_form.rowCount() > 0:
            self.yaml_opts_form.removeRow(0)
        self.yaml_field_widgets.clear()
        self.yaml_row_meta.clear()
        self.yaml_section_widgets.clear()

        data = self._selected_ap_game
        if not data:
            return
        cat_id, ap_game = data

        # Universal AP options (always visible)
        sb_pb = QSpinBox()
        sb_pb.setRange(0, 99)
        sb_pb.setValue(50)
        sb_pb.setToolTip("Higher values smooth out early-game progression (50 = standard, 75 = beginner friendly)")
        self.yaml_opts_form.addRow("Progression Balancing:", sb_pb)
        self.yaml_field_widgets["progression_balancing"] = sb_pb

        cb_acc = QComboBox()
        cb_acc.addItem("Full (100% locations reachable)", "full")
        cb_acc.addItem("Items (All items obtainable)", "items")
        cb_acc.addItem("Minimal (Only beat-the-game required)", "minimal")
        cb_acc.setCurrentIndex(1)
        self.yaml_opts_form.addRow("Accessibility:", cb_acc)
        self.yaml_field_widgets["accessibility"] = cb_acc

        spec = get_ap_spec(cat_id)
        if spec and spec.fields:
            filtered_fields = [
                fld for fld in spec.fields
                if fld.key not in ("progression_balancing", "accessibility")
            ]
            # Group by section preserving first-seen order
            sec_order: list[str] = []
            by_sec: dict[str, list[Any]] = {}
            for fld in filtered_fields:
                sname = fld.section or "Options"
                if sname not in by_sec:
                    sec_order.append(sname)
                    by_sec[sname] = []
                by_sec[sname].append(fld)

            for sname in sec_order:
                sec_hdr = QLabel(f"  {sname}")
                sec_hdr.setStyleSheet("color: #C4BBFF; font-weight: 700; font-size: 12px; padding-top: 8px;")
                self.yaml_opts_form.addRow(sec_hdr)
                self.yaml_section_widgets[sname] = sec_hdr
                for fld in by_sec[sname]:
                    lbl_w: QWidget | None = None
                    if fld.kind == "choice":
                        cb = QComboBox()
                        for opt_val, opt_lbl in fld.choices:
                            cb.addItem(opt_lbl, opt_val)
                        idx = cb.findData(str(fld.default))
                        if idx >= 0:
                            cb.setCurrentIndex(idx)
                        if fld.tooltip:
                            cb.setToolTip(fld.tooltip)
                        lbl_w = QLabel(fld.label)
                        self.yaml_opts_form.addRow(lbl_w, cb)
                        widget: QWidget = cb
                    elif fld.kind == "int":
                        sb = QSpinBox()
                        lo_i = max(-2147483647, int(fld.min_val))
                        hi_i = min(2147483647, int(fld.max_val))
                        sb.setRange(lo_i, hi_i)
                        sb.setValue(max(lo_i, min(hi_i, int(fld.default))))
                        if fld.tooltip:
                            sb.setToolTip(fld.tooltip)
                        lbl_w = QLabel(fld.label)
                        self.yaml_opts_form.addRow(lbl_w, sb)
                        widget = sb
                    elif fld.kind == "bool":
                        chk = QCheckBox(fld.label)
                        chk.setChecked(bool(fld.default))
                        if fld.tooltip:
                            chk.setToolTip(fld.tooltip)
                        self.yaml_opts_form.addRow("", chk)
                        widget = chk
                    else:
                        le = QLineEdit(str(fld.default))
                        if fld.tooltip:
                            le.setToolTip(fld.tooltip)
                        lbl_w = QLabel(fld.label)
                        self.yaml_opts_form.addRow(lbl_w, le)
                        widget = le
                    self.yaml_field_widgets[fld.key] = widget
                    self.yaml_row_meta.append((fld, widget, lbl_w, sec_hdr))

            # Update tier button counts
            c_b = sum(1 for f in filtered_fields if field_visible_in_tier(f, "basic"))
            c_s = sum(1 for f in filtered_fields if field_visible_in_tier(f, "standard"))
            c_a = len(filtered_fields)
            self.yaml_tier_buttons["basic"].setText(f"Simple ({c_b})")
            self.yaml_tier_buttons["standard"].setText(f"More Options ({c_s})")
            self.yaml_tier_buttons["all"].setText(f"All Options ({c_a})")
            self._set_yaml_detail_tier(self.yaml_detail_tier)
        else:
            self.yaml_tier_buttons["basic"].setText("Simple")
            self.yaml_tier_buttons["standard"].setText("More Options")
            self.yaml_tier_buttons["all"].setText("All Options")
            note = QLabel(
                f"Uses standard Archipelago defaults for {ap_game}.\n"
                "Want every game-specific option? Click 'Web Options ↗' above to customize on archipelago.gg."
            )
            note.setWordWrap(True)
            note.setStyleSheet("color: #8895B0; font-size: 11.5px; padding-top: 6px;")
            self.yaml_opts_form.addRow(note)

        self._rebuild_saved_presets_combo(cat_id)
        self._apply_yaml_preset()

    def _set_yaml_detail_tier(self, tier: str) -> None:
        self.yaml_detail_tier = tier
        for tkey, btn in self.yaml_tier_buttons.items():
            btn.setChecked(tkey == tier)
        sec_visible: dict[int, bool] = {}
        for fld, widget, lbl_w, sec_hdr in self.yaml_row_meta:
            vis = field_visible_in_tier(fld, tier)
            widget.setVisible(vis)
            if lbl_w is not None:
                lbl_w.setVisible(vis)
            if vis:
                sec_visible[id(sec_hdr)] = True
        for sec_hdr in self.yaml_section_widgets.values():
            sec_hdr.setVisible(sec_visible.get(id(sec_hdr), False))

    def _reset_yaml_defaults(self) -> None:
        for fld, widget, _lbl_w, _sec_hdr in self.yaml_row_meta:
            if isinstance(widget, QComboBox):
                idx = widget.findData(str(fld.default))
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif isinstance(widget, QSpinBox):
                widget.setValue(max(widget.minimum(), min(widget.maximum(), int(fld.default))))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(fld.default))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(fld.default))

    def _rebuild_saved_presets_combo(self, cat_id: str) -> None:
        self.saved_preset_combo.blockSignals(True)
        self.saved_preset_combo.clear()
        self.saved_preset_combo.addItem("(Default / Custom)", "")
        g_presets = self.yaml_presets_db.get(cat_id, {})
        if isinstance(g_presets, dict):
            for pname in sorted(g_presets.keys(), key=str.lower):
                self.saved_preset_combo.addItem(pname, pname)
        self.saved_preset_combo.blockSignals(False)

    def _save_yaml_preset(self) -> None:
        data = self._selected_ap_game
        if not data:
            return
        cat_id, ap_game = data
        name, ok = QInputDialog.getText(self, "Save YAML Preset", f"Preset name for {ap_game}:")
        name = name.strip()
        if not ok or not name:
            return
        vals: dict[str, Any] = {}
        for key, widget in self.yaml_field_widgets.items():
            if isinstance(widget, QComboBox):
                vals[key] = widget.currentData()
            elif isinstance(widget, QSpinBox):
                vals[key] = widget.value()
            elif isinstance(widget, QCheckBox):
                vals[key] = widget.isChecked()
            elif isinstance(widget, QLineEdit):
                vals[key] = widget.text().strip()
        self.yaml_presets_db.setdefault(cat_id, {})[name] = vals
        _save_json(YAML_PRESETS_PATH, self.yaml_presets_db)
        self._rebuild_saved_presets_combo(cat_id)
        idx = self.saved_preset_combo.findData(name)
        if idx >= 0:
            self.saved_preset_combo.setCurrentIndex(idx)
        self.yaml_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.yaml_status.setText(f"✓ Saved YAML preset '{name}' (synced via Rando Sync/Launcher Data/yaml-presets.json).")

    def _load_saved_yaml_preset(self) -> None:
        pname = self.saved_preset_combo.currentData()
        data = self._selected_ap_game
        if not pname or not data:
            return
        cat_id, _ = data
        vals = self.yaml_presets_db.get(cat_id, {}).get(pname)
        if not isinstance(vals, dict):
            return
        for key, val in vals.items():
            widget = self.yaml_field_widgets.get(key)
            if isinstance(widget, QComboBox):
                idx = widget.findData(str(val))
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif isinstance(widget, QSpinBox):
                try:
                    widget.setValue(max(widget.minimum(), min(widget.maximum(), int(val))))
                except (TypeError, ValueError):
                    pass
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(val))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(val))

    def _delete_yaml_preset(self) -> None:
        pname = self.saved_preset_combo.currentData()
        data = self._selected_ap_game
        if not pname or not data:
            return
        cat_id, _ = data
        if cat_id in self.yaml_presets_db and pname in self.yaml_presets_db[cat_id]:
            del self.yaml_presets_db[cat_id][pname]
            _save_json(YAML_PRESETS_PATH, self.yaml_presets_db)
            self._rebuild_saved_presets_combo(cat_id)

    def _apply_yaml_preset(self) -> None:
        preset = self.yaml_preset_combo.currentData() or "standard"
        pb = self.yaml_field_widgets.get("progression_balancing")
        acc = self.yaml_field_widgets.get("accessibility")
        if isinstance(pb, QSpinBox):
            pb.setValue(75 if preset == "beginner" else (25 if preset == "spicy" else 50))
        if isinstance(acc, QComboBox):
            target = "full" if preset == "beginner" else ("minimal" if preset == "spicy" else "items")
            idx = acc.findData(target)
            if idx >= 0:
                acc.setCurrentIndex(idx)

    def _open_web_options(self) -> None:
        data = self._selected_ap_game
        if not data:
            return
        _cat_id, ap_game = data
        slug = urllib.parse.quote(ap_game)
        QDesktopServices.openUrl(QUrl(f"https://archipelago.gg/games/{slug}/player-options"))

    def _build_yaml_text(self) -> tuple[str, str, str]:
        player = self.yaml_player_edit.text().strip() or "Player1"
        data = self._selected_ap_game
        ap_game = data[1] if data else "A Link to the Past"

        # Save player name preference (merge with latest disk prefs so favorites are preserved)
        disk_prefs = _load_json(PREFS_PATH, {})
        if not isinstance(disk_prefs, dict):
            disk_prefs = {}
        disk_prefs["ap_player_name"] = player
        self.prefs = disk_prefs
        _save_json(PREFS_PATH, disk_prefs)

        lines = [
            f"# Generated by Rando Launcher on {datetime.date.today().isoformat()}",
            f"name: {player}",
            f"description: {player} - {ap_game}",
            f"game: {ap_game}",
            f"{ap_game}:",
        ]
        for key, widget in self.yaml_field_widgets.items():
            if isinstance(widget, QComboBox):
                val = widget.currentData()
            elif isinstance(widget, QSpinBox):
                val = widget.value()
            elif isinstance(widget, QCheckBox):
                val = widget.isChecked()
            elif isinstance(widget, QLineEdit):
                val = widget.text().strip()
            else:
                continue
            lines.append(f"  {key}: {_format_yaml_value(val)}")
        return player, ap_game, "\n".join(lines) + "\n"

    def _save_yaml_file(self) -> None:
        player = self.yaml_player_edit.text().strip()
        if not player:
            QMessageBox.warning(self, "Player Name Required", "Please enter your Player / Slot Name first.")
            self.yaml_player_edit.setFocus()
            return
        player, ap_game, content = self._build_yaml_text()
        AP_YAMLS_DIR.mkdir(parents=True, exist_ok=True)
        safe_p = re.sub(r'[<>:"/\\|?*\s]+', "_", player).strip("_")
        safe_g = re.sub(r'[<>:"/\\|?*\s]+', "_", ap_game).strip("_")
        out_path = AP_YAMLS_DIR / f"{safe_p}_{safe_g}.yaml"
        out_path.write_text(content, encoding="utf-8")
        self.latest_yaml_path = out_path
        self.yaml_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.yaml_status.setText(f"✓ Saved {out_path.name} — send it to your host (or add it in Tab 2: Host Multiworld)!")

    def _copy_yaml_text(self) -> None:
        _p, _g, content = self._build_yaml_text()
        QApplication.clipboard().setText(content)
        self.yaml_status.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.yaml_status.setText("Copied YAML text to clipboard!")

    def _open_yamls_folder(self) -> None:
        AP_YAMLS_DIR.mkdir(parents=True, exist_ok=True)
        _open_folder_native(AP_YAMLS_DIR)

    # =======================================================================
    # TAB 2: HOST MULTIWORLD
    # =======================================================================

    def _build_host_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(10)

        info = QLabel(
            "Step 2 for the host: drop everyone's .yaml files here, then zip them for archipelago.gg "
            "(easiest — no port forwarding!) or generate locally."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        btn_add = QPushButton("+ Add YAML Files...")
        btn_add.clicked.connect(self._host_add_yamls)
        btn_add_mine = QPushButton("+ Add My Latest YAML")
        btn_add_mine.clicked.connect(self._host_add_latest)
        btn_rm = QPushButton("Remove Selected")
        btn_rm.clicked.connect(self._host_remove_selected)
        btn_clr = QPushButton("Clear")
        btn_clr.clicked.connect(self._host_clear)
        toolbar.addWidget(btn_add)
        toolbar.addWidget(btn_add_mine)
        toolbar.addStretch(1)
        toolbar.addWidget(btn_rm)
        toolbar.addWidget(btn_clr)
        lay.addLayout(toolbar)

        self.host_table = YamlDropTable(self)
        self.host_table.files_dropped.connect(self._host_ingest_paths)
        lay.addWidget(self.host_table, 1)

        self.host_status = QLabel("Tip: You can drag and drop .yaml files from Discord / Dolphin straight onto the list above.")
        self.host_status.setWordWrap(True)
        self.host_status.setStyleSheet("color: #8895B0; font-size: 11.5px;")
        lay.addWidget(self.host_status)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_gen_local = QPushButton("Generate Locally (Archipelago)")
        self.btn_gen_local.clicked.connect(self._host_generate_local)
        actions.addWidget(self.btn_gen_local)
        actions.addStretch(1)

        btn_zip_web = QPushButton("Zip YAMLs && Open archipelago.gg ↗")
        btn_zip_web.setObjectName("Primary")
        btn_zip_web.clicked.connect(self._host_zip_and_open_web)
        actions.addWidget(btn_zip_web)
        lay.addLayout(actions)
        return w

    def _host_add_yamls(self) -> None:
        start_dir = str(AP_YAMLS_DIR if AP_YAMLS_DIR.is_dir() else Path.home() / "Downloads")
        paths = pick_files_native(
            self,
            "Select Player YAML Files",
            start_dir,
            "Archipelago YAMLs (*.yaml *.yml);;All Files (*)",
            "Archipelago YAMLs (*.yaml *.yml)|All Files (*)",
        )
        if paths:
            self._host_ingest_paths(paths)

    def _host_add_latest(self) -> None:
        cand = self.latest_yaml_path
        if not cand or not cand.is_file():
            if AP_YAMLS_DIR.is_dir():
                yamls = sorted(AP_YAMLS_DIR.glob("*.yaml"), key=lambda p: p.stat().st_mtime, reverse=True)
                if yamls:
                    cand = yamls[0]
        if cand and cand.is_file():
            self._host_ingest_paths([str(cand)])
        else:
            QMessageBox.information(self, "No YAML Yet", "Create and save a YAML in Tab 1 first.")

    def _host_ingest_paths(self, paths: list[str]) -> None:
        existing = {str(p.resolve()) for p in self.host_yamls}
        for s in paths:
            p = Path(s)
            if p.is_file() and str(p.resolve()) not in existing:
                self.host_yamls.append(p)
                existing.add(str(p.resolve()))
        self._rebuild_host_table()

    def _host_remove_selected(self) -> None:
        rows = sorted({idx.row() for idx in self.host_table.selectedIndexes()}, reverse=True)
        for r in rows:
            if 0 <= r < len(self.host_yamls):
                self.host_yamls.pop(r)
        self._rebuild_host_table()

    def _host_clear(self) -> None:
        self.host_yamls.clear()
        self._rebuild_host_table()

    def _rebuild_host_table(self) -> None:
        self.host_table.setRowCount(len(self.host_yamls))
        seen_names: set[str] = set()
        dups: set[str] = set()
        for row, yp in enumerate(self.host_yamls):
            player, game = _parse_yaml_summary(yp)
            if player.lower() in seen_names:
                dups.add(player)
            seen_names.add(player.lower())

            p_item = QTableWidgetItem(player)
            g_item = QTableWidgetItem(game)
            f_item = QTableWidgetItem(yp.name)
            f_item.setToolTip(str(yp))
            for it in (p_item, g_item, f_item):
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.host_table.setItem(row, 0, p_item)
            self.host_table.setItem(row, 1, g_item)
            self.host_table.setItem(row, 2, f_item)

        if dups:
            self.host_status.setStyleSheet("color: #FBBF24; font-size: 12px;")
            self.host_status.setText(f"⚠ Duplicate player name(s): {', '.join(sorted(dups))} — each player needs a unique name!")
        elif self.host_yamls:
            self.host_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.host_status.setText(f"✓ {len(self.host_yamls)} player YAML(s) ready to host.")
        else:
            self.host_status.setStyleSheet("color: #8895B0; font-size: 11.5px;")
            self.host_status.setText("Tip: Drag and drop .yaml files from Discord / Dolphin straight onto the list above.")

    def _host_zip_and_open_web(self) -> None:
        if not self.host_yamls:
            QMessageBox.warning(self, "No YAMLs Added", "Add at least one player .yaml file first.")
            return
        AP_YAMLS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
        zip_path = AP_YAMLS_DIR / f"Multiworld_{stamp}_{len(self.host_yamls)}p.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, yp in enumerate(self.host_yamls, start=1):
                zf.write(yp, arcname=f"{idx:02d}_{yp.name}")

        self.host_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.host_status.setText(
            f"✓ Created {zip_path.name}! Upload it on archipelago.gg → Generate → Create New Room → send the room link to your friends."
        )
        _open_folder_native(AP_YAMLS_DIR)
        QDesktopServices.openUrl(QUrl("https://archipelago.gg/uploads"))

    def _host_generate_local(self) -> None:
        if not self.host_yamls:
            QMessageBox.warning(self, "No YAMLs Added", "Add at least one player .yaml file first.")
            return
        self.btn_gen_local.setEnabled(False)
        self.host_status.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.host_status.setText(f"Generating local multiworld for {len(self.host_yamls)} player(s)...")
        self._gen_worker = _LocalGenerateWorker(list(self.host_yamls), AP_ROOMS_DIR)
        self._gen_worker.finished.connect(self._on_local_gen_done)
        self._gen_worker.failed.connect(self._on_local_gen_err)
        threading.Thread(target=self._gen_worker.run, daemon=True).start()

    def _on_local_gen_done(self, zip_str: str) -> None:
        self.btn_gen_local.setEnabled(True)
        zp = Path(zip_str)
        self.host_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.host_status.setText(f"✓ Generated local multiworld: {zp.name} (in AP Rooms/)")
        box = QMessageBox(self)
        box.setWindowTitle("Multiworld Generated!")
        box.setText(
            f"Saved: {zp.name}\n\n"
            "You can upload this .zip on archipelago.gg/uploads to host it in the cloud, "
            "or open AP Rooms to share patch files directly."
        )
        b_open = box.addButton("Open AP Rooms Folder", QMessageBox.ButtonRole.ActionRole)
        b_web = box.addButton("Upload to archipelago.gg ↗", QMessageBox.ButtonRole.ActionRole)
        box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() == b_open:
            _open_folder_native(AP_ROOMS_DIR)
        elif box.clickedButton() == b_web:
            QDesktopServices.openUrl(QUrl("https://archipelago.gg/uploads"))

    def _on_local_gen_err(self, msg: str) -> None:
        self.btn_gen_local.setEnabled(True)
        self.host_status.setStyleSheet("color: #F87171; font-size: 12px;")
        self.host_status.setText("Local generation failed.")
        QMessageBox.critical(self, "Generate Failed", msg)

    # =======================================================================
    # TAB 3: JOIN MULTIWORLD
    # =======================================================================

    def _build_join_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(10)

        # Quick-Join Paste Link Card
        qj_card = QFrame()
        qj_card.setStyleSheet(
            "QFrame { background-color: #161B26; border: 1px solid #3B3363; border-radius: 10px; }"
        )
        qj_lay = QVBoxLayout(qj_card)
        qj_lay.setContentsMargins(12, 10, 12, 10)
        qj_lay.setSpacing(8)

        qj_hdr = QLabel("QUICK JOIN — PASTE ROOM LINK")
        qj_hdr.setStyleSheet("color: #C4BBFF; font-size: 10.5px; font-weight: 700; letter-spacing: 0.6px; border: none;")
        qj_lay.addWidget(qj_hdr)

        link_row = QHBoxLayout()
        self.room_link_edit = QLineEdit()
        self.room_link_edit.setPlaceholderText("Paste https://archipelago.gg/room/... link from your host")
        self.btn_fetch_room = QPushButton("Fetch Room")
        self.btn_fetch_room.setObjectName("Primary")
        self.btn_fetch_room.clicked.connect(self._fetch_room)
        link_row.addWidget(self.room_link_edit, 1)
        link_row.addWidget(self.btn_fetch_room)
        qj_lay.addLayout(link_row)

        who_row = QHBoxLayout()
        self.who_lbl = QLabel("Who are you?")
        self.who_lbl.setStyleSheet("color: #AEB9CE; font-weight: 600; font-size: 12px; border: none;")
        self.who_combo = QComboBox()
        self.who_combo.addItem("(Paste a room link & click Fetch Room)")
        self.who_combo.setEnabled(False)
        self.who_combo.currentIndexChanged.connect(self._on_who_selected)
        self.btn_dl_patch = QPushButton("Download && Patch ROM")
        self.btn_dl_patch.setEnabled(False)
        self.btn_dl_patch.clicked.connect(lambda: self._download_and_patch(auto_launch=False))
        self.btn_dl_patch_launch = QPushButton("Patch && Launch")
        self.btn_dl_patch_launch.setObjectName("Primary")
        self.btn_dl_patch_launch.setEnabled(False)
        self.btn_dl_patch_launch.clicked.connect(lambda: self._download_and_patch(auto_launch=True))
        who_row.addWidget(self.who_lbl)
        who_row.addWidget(self.who_combo, 1)
        who_row.addWidget(self.btn_dl_patch)
        who_row.addWidget(self.btn_dl_patch_launch)
        qj_lay.addLayout(who_row)

        self.qj_status = QLabel("")
        self.qj_status.setWordWrap(True)
        self.qj_status.setStyleSheet("color: #8895B0; font-size: 11.5px; border: none;")
        qj_lay.addWidget(self.qj_status)
        lay.addWidget(qj_card)

        # Saved Rooms Row
        saved_row = QHBoxLayout()
        self.room_combo = QComboBox()
        self.room_combo.currentIndexChanged.connect(self._load_selected_room)
        btn_new = QPushButton("New")
        btn_new.clicked.connect(self._new_room)
        btn_del = QPushButton("Delete")
        btn_del.clicked.connect(self._delete_room)
        saved_row.addWidget(QLabel("Saved Room:"))
        saved_row.addWidget(self.room_combo, 1)
        saved_row.addWidget(btn_new)
        saved_row.addWidget(btn_del)
        lay.addLayout(saved_row)

        # Connection & Launch Form
        form = QFormLayout()
        form.setSpacing(7)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Friday Night Multiworld")
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("archipelago.gg:54321")
        self.slot_edit = QLineEdit()
        self.slot_edit.setPlaceholderText("Must match your name in the room (e.g. Player1)")
        self.pw_edit = QLineEdit()
        self.pw_edit.setPlaceholderText("Optional room password")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Optional Web Room / Tracker URL")

        rom_row = QHBoxLayout()
        self.rom_edit = QLineEdit()
        self.rom_edit.setPlaceholderText("Auto-filled when patched, or browse for your patched ROM")
        btn_rom = QPushButton("Browse...")
        btn_rom.clicked.connect(self._browse_rom)
        btn_patch_local = QPushButton("Patch .ap*...")
        btn_patch_local.setToolTip("Patch a local .ap* file sent directly over Discord")
        btn_patch_local.clicked.connect(self._patch_local_file)
        rom_row.addWidget(self.rom_edit, 1)
        rom_row.addWidget(btn_rom)
        rom_row.addWidget(btn_patch_local)

        self.pack_combo = QComboBox()
        for p in self.packs:
            self.pack_combo.addItem(p["label"])

        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        for mp in self.msu_packs:
            self.msu_combo.addItem(mp.name)

        self.overlay_chk = QCheckBox("Show live Archipelago item & hint overlay (top-right toasts)")
        self.overlay_chk.setChecked(True)
        self.overlay_filter = QComboBox()
        self.overlay_filter.addItem("My Items & Hints", "mine")
        self.overlay_filter.addItem("Progression Items Only", "progression")
        self.overlay_filter.addItem("All Room Activity", "all")

        overlay_row = QHBoxLayout()
        overlay_row.addWidget(self.overlay_filter, 1)
        btn_test_ov = QPushButton("Preview Toasts")
        btn_test_ov.clicked.connect(self._preview_overlay)
        overlay_row.addWidget(btn_test_ov)

        form.addRow("Room Name:", self.name_edit)
        form.addRow("Host : Port:", self.host_edit)
        form.addRow("Your Player Name (Slot):", self.slot_edit)
        form.addRow("Password:", self.pw_edit)
        form.addRow("Patched ROM:", rom_row)
        form.addRow("PopTracker Pack:", self.pack_combo)
        form.addRow("MSU-1 Pack:", self.msu_combo)
        form.addRow("Web Room URL:", self.url_edit)
        form.addRow("Live Overlay:", self.overlay_chk)
        form.addRow("Overlay Filter:", overlay_row)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btn_save = QPushButton("Save Room")
        btn_save.clicked.connect(self._save_room)
        btns.addWidget(btn_save)
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_go = QPushButton("Launch AP Room")
        btn_go.setObjectName("Primary")
        btn_go.clicked.connect(self._launch_room)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_go)
        lay.addLayout(btns)

        self._rebuild_room_combo()
        return w

    def _fetch_room(self) -> None:
        raw = self.room_link_edit.text().strip()
        if not raw:
            QMessageBox.warning(self, "Missing Link", "Paste an archipelago.gg/room/... link first.")
            return
        self.btn_fetch_room.setEnabled(False)
        self.qj_status.setStyleSheet("color: #C4BBFF; font-size: 11.5px; border: none;")
        self.qj_status.setText("Fetching room info from archipelago.gg...")
        self._fetch_worker = _FetchRoomWorker(raw)
        self._fetch_worker.finished.connect(self._on_room_fetched)
        self._fetch_worker.failed.connect(self._on_room_fetch_err)
        threading.Thread(target=self._fetch_worker.run, daemon=True).start()

    def _on_room_fetched(self, data: dict) -> None:
        self.btn_fetch_room.setEnabled(True)
        self.fetched_room = data
        self.host_edit.setText(data.get("host", ""))
        self.url_edit.setText(data.get("room_url", ""))
        if not self.name_edit.text().strip():
            self.name_edit.setText(f"AP Room {data.get('room_id', '')[:8]}")

        players = data.get("players", [])
        self.who_combo.blockSignals(True)
        self.who_combo.clear()
        if players:
            for p in players:
                self.who_combo.addItem(f"Slot {p['slot']}: {p['name']} — {p['game']}", p)
            self.who_combo.setEnabled(True)
            # Auto-select saved player name if found!
            saved_me = str(self.prefs.get("ap_player_name") or "").strip().lower()
            if saved_me:
                for i, p in enumerate(players):
                    if p["name"].lower() == saved_me:
                        self.who_combo.setCurrentIndex(i)
                        break
            self.qj_status.setStyleSheet("color: #4ADE80; font-size: 11.5px; border: none;")
            self.qj_status.setText(f"✓ Connected to room ({data.get('host')}) — {len(players)} player(s) found. Pick your name!")
        else:
            self.who_combo.addItem("(Server found — enter your Slot Name below)")
            self.who_combo.setEnabled(False)
            self.qj_status.setStyleSheet("color: #FBBF24; font-size: 11.5px; border: none;")
            self.qj_status.setText(f"Found server {data.get('host')}, but couldn't read player list automatically.")
        self.who_combo.blockSignals(False)
        if players:
            self._on_who_selected(self.who_combo.currentIndex())

    def _on_room_fetch_err(self, msg: str) -> None:
        self.btn_fetch_room.setEnabled(True)
        self.qj_status.setStyleSheet("color: #F87171; font-size: 11.5px; border: none;")
        self.qj_status.setText(f"Fetch failed: {msg}")

    def _on_who_selected(self, idx: int) -> None:
        p = self.who_combo.itemData(idx)
        if not isinstance(p, dict):
            self.btn_dl_patch.setEnabled(False)
            self.btn_dl_patch_launch.setEnabled(False)
            return
        self.slot_edit.setText(p.get("name", ""))
        self.name_edit.setText(f"{p.get('game', 'AP')} ({p.get('name', '')})")
        has_url = bool(p.get("patch_url"))
        self.btn_dl_patch.setEnabled(has_url)
        self.btn_dl_patch_launch.setEnabled(has_url)

        # Auto-select matching PopTracker pack
        g_low = str(p.get("game", "")).lower()
        for i, pk in enumerate(self.packs):
            hay = f"{pk.get('label', '')} {pk.get('name', '')} {pk.get('uid', '')}".lower()
            if g_low and (g_low in hay or any(tok in hay for tok in g_low.split() if len(tok) >= 4)):
                self.pack_combo.setCurrentIndex(i)
                break

    def _ensure_vault_rom_for_game(self, ap_game: str) -> bool:
        """Check Base ROM Vault for ap_game; if missing, prompt user to set it right away."""
        slot = find_vault_slot_for_ap_game(ap_game)
        if slot is None:
            return True
        prefs = load_roller_prefs()
        rp = str(prefs.get("base_roms", {}).get(slot.key, "")).strip()
        if rp and os.path.isfile(rp):
            return True
        ans = QMessageBox.question(
            self,
            "Base ROM Needed",
            f"To patch your {ap_game} seed, link your clean {slot.label} base ROM in the Base ROM Vault once.\n\n"
            "Open Base ROM Vault now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._open_vault(focus_key=slot.key)
            prefs2 = load_roller_prefs()
            return os.path.isfile(str(prefs2.get("base_roms", {}).get(slot.key, "")))
        return False

    def _download_and_patch(self, auto_launch: bool = False) -> None:
        p = self.who_combo.currentData()
        if not isinstance(p, dict) or not p.get("patch_url"):
            return
        ap_game = str(p.get("game", "Archipelago"))
        if not self._ensure_vault_rom_for_game(ap_game):
            return
        self._auto_launch_after_patch = auto_launch
        self._run_patch_worker(
            patch_url=str(p["patch_url"]),
            local_patch=None,
            ap_game=ap_game,
            slot_name=str(p.get("name", "")),
        )

    def _patch_local_file(self) -> None:
        path = pick_file_native(
            self,
            "Select Archipelago Patch File (.ap*)",
            str(Path.home() / "Downloads"),
            "Archipelago Patches (*.ap* *.bmbp);;All Files (*)",
            "Archipelago Patches (*.ap* *.bmbp)|All Files (*)",
        )
        if not path:
            return
        p = self.who_combo.currentData()
        ap_game = str(p.get("game", "")) if isinstance(p, dict) else (self.selected_game or "Archipelago")
        slot_name = self.slot_edit.text().strip()
        self._run_patch_worker(
            patch_url="",
            local_patch=Path(path),
            ap_game=ap_game,
            slot_name=slot_name,
        )

    def _run_patch_worker(self, patch_url: str, local_patch: Path | None, ap_game: str, slot_name: str) -> None:
        self.btn_dl_patch.setEnabled(False)
        self.qj_status.setStyleSheet("color: #C4BBFF; font-size: 11.5px; border: none;")
        self.qj_status.setText("Preparing ROM patch...")
        safe_folder = safe_game_folder_name(ap_game or "AP Rooms")
        out_dir = APP_DIR / safe_folder
        self._patch_worker = _DownloadAndPatchWorker(patch_url, local_patch, ap_game, slot_name, out_dir)
        self._patch_worker.status.connect(self.qj_status.setText)
        self._patch_worker.finished.connect(self._on_patch_done)
        self._patch_worker.failed.connect(self._on_patch_err)
        threading.Thread(target=self._patch_worker.run, daemon=True).start()

    def _on_patch_done(self, rom_path: str) -> None:
        self.btn_dl_patch.setEnabled(True)
        self.btn_dl_patch_launch.setEnabled(True)
        self.rom_edit.setText(rom_path)
        self.qj_status.setStyleSheet("color: #4ADE80; font-size: 11.5px; border: none;")
        self.qj_status.setText(f"✓ Patched & ready: {Path(rom_path).name} — click 'Launch AP Room' to play!")
        if self._auto_launch_after_patch:
            self._auto_launch_after_patch = False
            self._launch_room()

    def _on_patch_err(self, msg: str) -> None:
        self._auto_launch_after_patch = False
        self.btn_dl_patch.setEnabled(True)
        self.btn_dl_patch_launch.setEnabled(True)
        self.qj_status.setStyleSheet("color: #F87171; font-size: 11.5px; border: none;")
        self.qj_status.setText("ROM patching failed.")
        QMessageBox.critical(self, "Patch Failed", msg)

    def _rebuild_room_combo(self) -> None:
        self.room_combo.blockSignals(True)
        self.room_combo.clear()
        for r in self.rooms:
            self.room_combo.addItem(r.get("name") or r.get("host", "Unnamed Room"))
        self.room_combo.blockSignals(False)
        if self.rooms:
            self.room_combo.setCurrentIndex(0)
            self._load_selected_room(0)

    def _load_selected_room(self, idx: int) -> None:
        if not (0 <= idx < len(self.rooms)):
            return
        r = self.rooms[idx]
        self.name_edit.setText(r.get("name", ""))
        self.host_edit.setText(r.get("host", ""))
        self.slot_edit.setText(r.get("slot", ""))
        self.pw_edit.setText(r.get("password", ""))
        self.rom_edit.setText(r.get("rom", ""))
        self.url_edit.setText(r.get("url", ""))
        pi = self.pack_combo.findText(r.get("pack_label", ""))
        if pi >= 0:
            self.pack_combo.setCurrentIndex(pi)
        mi = self.msu_combo.findText(r.get("msu", "None"))
        if mi >= 0:
            self.msu_combo.setCurrentIndex(mi)
        self.overlay_chk.setChecked(bool(r.get("overlay", True)))
        fi = self.overlay_filter.findData(r.get("overlay_filter", "mine"))
        if fi >= 0:
            self.overlay_filter.setCurrentIndex(fi)

    def _new_room(self) -> None:
        for e in (self.room_link_edit, self.name_edit, self.host_edit, self.slot_edit, self.pw_edit, self.rom_edit, self.url_edit):
            e.clear()
        self.room_link_edit.setFocus()

    def _delete_room(self) -> None:
        idx = self.room_combo.currentIndex()
        if 0 <= idx < len(self.rooms):
            self.rooms.pop(idx)
            _save_json(AP_ROOMS_PATH, self.rooms)
            self._rebuild_room_combo()

    def _browse_rom(self) -> None:
        path = pick_file_native(
            self,
            "Select Archipelago ROM",
            str(APP_DIR),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.chd *.cue *.iso *.pbp);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.chd *.cue *.iso *.pbp)|All Files (*)",
        )
        if path:
            self.rom_edit.setText(path)

    def _preview_overlay(self) -> None:
        if AP_OVERLAY_PATH.is_file():
            sw, sh = detect_screen_size()
            geo = compute_geometries(sw, sh, "auto")
            ex, ey, ew, eh = geo["emu"]
            cur_prefs = _load_json(PREFS_PATH, {})
            corner = str(cur_prefs.get("ap_overlay_corner", "top_right"))
            if corner == "off":
                corner = "top_right"
            dur = str(cur_prefs.get("ap_overlay_duration", 6))
            _popen_detached(
                [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--test",
                    "--corner",
                    corner,
                    "--duration",
                    dur,
                    "--anchor-left",
                    str(ex),
                    "--anchor-right",
                    str(ex + ew),
                    "--anchor-top",
                    str(ey),
                    "--anchor-bottom",
                    str(ey + eh),
                ]
            )

    def _collect_room(self) -> dict:
        return {
            "name": self.name_edit.text().strip() or self.host_edit.text().strip(),
            "host": self.host_edit.text().strip(),
            "slot": self.slot_edit.text().strip(),
            "password": self.pw_edit.text().strip(),
            "rom": self.rom_edit.text().strip(),
            "pack_label": self.pack_combo.currentText(),
            "msu": self.msu_combo.currentText(),
            "url": self.url_edit.text().strip(),
            "overlay": self.overlay_chk.isChecked(),
            "overlay_filter": self.overlay_filter.currentData() or "mine",
        }

    def _save_room(self) -> dict:
        room = self._collect_room()
        existing = next((i for i, r in enumerate(self.rooms) if r.get("name") == room["name"]), -1)
        if existing >= 0:
            self.rooms[existing] = room
        else:
            self.rooms.append(room)
        _save_json(AP_ROOMS_PATH, self.rooms)
        self._rebuild_room_combo()
        idx = next((i for i, r in enumerate(self.rooms) if r.get("name") == room["name"]), 0)
        self.room_combo.setCurrentIndex(idx)
        return room

    def _launch_room(self) -> None:
        room = self._save_room()
        if not room["host"] or not room["slot"]:
            QMessageBox.warning(self, "Missing Fields", "Please enter both Host:Port and Slot Name (or paste a Room Link above).")
            return
        self.selected_room = room
        self.accept()
