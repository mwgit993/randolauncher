#!/usr/bin/env python3
"""Archipelago APWorld Manager & Solo / Multi-Game AP Tab for Rando Launcher."""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from base_rom_vault import pick_files_native, sync_vault_to_ap_host_yaml
from core.paths import APP_DIR, open_path_native
from game_catalog import SNES_CATALOG, load_favorite_ids
from seed_roller import (
    AP_CUSTOM_WORLDS_DIR,
    CUSTOM_APWORLD_URLS,
    ROLLER_SPECS,
    _ensure_custom_apworld,
    _format_yaml_value,
    field_visible_in_tier,
    find_archipelago_appimage,
    get_ap_spec,
)

AP_ROOMS_DIR = APP_DIR / "AP Rooms"
AP_SOLO_RUNS_PATH = APP_DIR / "ap-solo-runs.json"
YAML_PRESETS_PATH = APP_DIR / "yaml-presets.json"


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    open_path_native(str(path))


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


def _read_apworld_version(apworld_path: Path) -> str:
    """Read version string from archipelago.json inside an .apworld zip, if present."""
    if not apworld_path.is_file():
        return ""
    try:
        with zipfile.ZipFile(apworld_path, "r") as zf:
            for name in zf.namelist():
                if name.endswith("archipelago.json"):
                    meta = json.loads(zf.read(name).decode("utf-8", errors="ignore"))
                    v = meta.get("world_version") or meta.get("version") or ""
                    if v:
                        return str(v)
    except Exception:
        pass
    return "installed"


def _install_apworld_from_url(stem: str, url: str) -> Path:
    AP_CUSTOM_WORLDS_DIR.mkdir(parents=True, exist_ok=True)
    dst = AP_CUSTOM_WORLDS_DIR / f"{stem}.apworld"
    req = urllib.request.Request(url, headers={"User-Agent": "RandoLauncher"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        blob = resp.read()
    tmp = dst.with_suffix(".apworld.tmp")
    tmp.write_bytes(blob)
    if not zipfile.is_zipfile(tmp):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Downloaded file for '{stem}' is not a valid .apworld archive.")
    os.replace(tmp, dst)
    return dst


# ---------------------------------------------------------------------------
# APWorld Manager Dialog
# ---------------------------------------------------------------------------

class _ApWorldDownloadWorker(QObject):
    progress = Signal(str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, items: list[tuple[str, str]]) -> None:
        super().__init__()
        self.items = items

    def run(self) -> None:
        try:
            done = 0
            for stem, url in self.items:
                self.progress.emit(f"Downloading {stem}.apworld ({done + 1}/{len(self.items)})...")
                _install_apworld_from_url(stem, url)
                done += 1
            self.finished.emit(f"Installed/updated {done} .apworld file(s) in {AP_CUSTOM_WORLDS_DIR}.")
        except Exception as exc:
            self.failed.emit(str(exc))


class ApWorldManagerDialog(QDialog):
    """Manage custom Archipelago .apworld files (install, update, import, sync)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Archipelago .apworld Manager")
        self.resize(700, 520)
        self.setAcceptDrops(True)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        info = QLabel(
            f"Custom .apworld files are stored in {AP_CUSTOM_WORLDS_DIR} and automatically synced across your devices "
            "via Rando Sync/Archipelago Worlds/. Drag & drop any .apworld file here to install it."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter worlds...")
        self.search_edit.textChanged.connect(self._rebuild_table)
        top.addWidget(self.search_edit, 1)

        self.btn_install_missing = QPushButton("Install All Missing")
        self.btn_install_missing.clicked.connect(self._install_all_missing)
        top.addWidget(self.btn_install_missing)

        btn_import = QPushButton("Import .apworld...")
        btn_import.clicked.connect(self._import_local)
        top.addWidget(btn_import)

        btn_open = QPushButton("Open Folder")
        btn_open.clicked.connect(lambda: _open_folder(AP_CUSTOM_WORLDS_DIR))
        top.addWidget(btn_open)
        lay.addLayout(top)

        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Game", "World ID", "Status", "Action"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.table, 1)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #8895B0; font-size: 12px;")
        lay.addWidget(self.status_lbl)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        btn_done = QPushButton("Done")
        btn_done.setObjectName("Primary")
        btn_done.clicked.connect(self.accept)
        close_row.addWidget(btn_done)
        lay.addLayout(close_row)

        self._rebuild_table()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        paths = [
            u.toLocalFile()
            for u in event.mimeData().urls()
            if u.isLocalFile() and u.toLocalFile().lower().endswith(".apworld")
        ]
        if paths:
            self._copy_local_apworlds(paths)
            event.acceptProposedAction()

    def _gather_worlds(self) -> list[dict[str, str]]:
        # Map ap_requires_world -> title
        stem_to_title: dict[str, str] = {}
        for spec in ROLLER_SPECS.values():
            if spec.ap_requires_world:
                stem_to_title[spec.ap_requires_world.lower()] = spec.title

        installed_files: dict[str, Path] = {}
        if AP_CUSTOM_WORLDS_DIR.is_dir():
            for f in AP_CUSTOM_WORLDS_DIR.iterdir():
                if f.is_file() and f.suffix.lower() == ".apworld":
                    installed_files[f.stem.lower()] = f

        all_stems = sorted(set(CUSTOM_APWORLD_URLS.keys()) | set(installed_files.keys()))
        rows = []
        for stem in all_stems:
            fpath = installed_files.get(stem)
            rows.append({
                "stem": stem,
                "title": stem_to_title.get(stem, stem),
                "url": CUSTOM_APWORLD_URLS.get(stem, ""),
                "installed": "1" if fpath else "",
                "version": _read_apworld_version(fpath) if fpath else "",
            })
        rows.sort(key=lambda r: (not r["installed"], r["title"].lower()))
        return rows

    def _rebuild_table(self) -> None:
        q = self.search_edit.text().strip().lower()
        rows = [
            r for r in self._gather_worlds()
            if not q or q in r["title"].lower() or q in r["stem"].lower()
        ]
        self.table.setRowCount(len(rows))
        missing_count = 0
        for i, r in enumerate(rows):
            if not r["installed"] and r["url"]:
                missing_count += 1
            t_item = QTableWidgetItem(r["title"])
            s_item = QTableWidgetItem(r["stem"])
            st_text = f"✓ {r['version']}" if r["installed"] else "Not installed"
            st_item = QTableWidgetItem(st_text)
            for it in (t_item, s_item, st_item):
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(i, 0, t_item)
            self.table.setItem(i, 1, s_item)
            self.table.setItem(i, 2, st_item)

            if r["url"]:
                btn = QPushButton("Update" if r["installed"] else "Install")
                btn.clicked.connect(lambda _=False, st=r["stem"], u=r["url"]: self._download_items([(st, u)]))
                self.table.setCellWidget(i, 3, btn)
            else:
                lbl = QLabel("Local")
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl.setStyleSheet("color: #8895B0;")
                self.table.setCellWidget(i, 3, lbl)

        self.btn_install_missing.setEnabled(missing_count > 0)
        self.btn_install_missing.setText(f"Install All Missing ({missing_count})" if missing_count else "All Installed ✓")

    def _install_all_missing(self) -> None:
        missing = [(r["stem"], r["url"]) for r in self._gather_worlds() if not r["installed"] and r["url"]]
        if missing:
            self._download_items(missing)

    def _download_items(self, items: list[tuple[str, str]]) -> None:
        self.btn_install_missing.setEnabled(False)
        self.status_lbl.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.status_lbl.setText(f"Downloading {len(items)} .apworld file(s)...")
        self._dl_worker = _ApWorldDownloadWorker(items)
        self._dl_worker.progress.connect(self.status_lbl.setText)
        self._dl_worker.finished.connect(self._on_dl_done)
        self._dl_worker.failed.connect(self._on_dl_err)
        threading.Thread(target=self._dl_worker.run, daemon=True).start()

    def _on_dl_done(self, msg: str) -> None:
        self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.status_lbl.setText(f"✓ {msg}")
        self._rebuild_table()

    def _on_dl_err(self, msg: str) -> None:
        self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
        self.status_lbl.setText(f"Download failed: {msg}")
        self._rebuild_table()

    def _import_local(self) -> None:
        paths = pick_files_native(
            self,
            "Select .apworld File(s)",
            str(Path.home() / "Downloads"),
            "Archipelago Worlds (*.apworld);;All Files (*)",
            "Archipelago Worlds (*.apworld)|All Files (*)",
        )
        if paths:
            self._copy_local_apworlds(paths)

    def _copy_local_apworlds(self, paths: list[str]) -> None:
        AP_CUSTOM_WORLDS_DIR.mkdir(parents=True, exist_ok=True)
        copied = 0
        for s in paths:
            p = Path(s)
            if p.is_file() and zipfile.is_zipfile(p):
                shutil.copy2(p, AP_CUSTOM_WORLDS_DIR / p.name)
                copied += 1
        self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.status_lbl.setText(f"✓ Imported {copied} .apworld file(s) into {AP_CUSTOM_WORLDS_DIR}.")
        self._rebuild_table()


# ---------------------------------------------------------------------------
# Solo / Multi-Game Archipelago Tab (1 Game Solo OR 2-4+ Game Solo Multiworld)
# ---------------------------------------------------------------------------

class _SoloGenerateWorker(QObject):
    status = Signal(str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        run_name: str,
        player_base: str,
        selected_games: list[dict[str, Any]],
        patch_fn: Callable[[Path, str, Path, str], Path],
    ) -> None:
        super().__init__()
        self.run_name = run_name
        self.player_base = player_base
        self.selected_games = selected_games
        self.patch_fn = patch_fn

    def run(self) -> None:
        try:
            ap_bin = find_archipelago_appimage()
            if ap_bin is None:
                raise FileNotFoundError("Archipelago is not installed. Use 'Setup Check' above to install it.")
            sync_vault_to_ap_host_yaml()

            # Ensure all required custom .apworlds are installed
            for g in self.selected_games:
                spec = ROLLER_SPECS.get(g["game_id"])
                if spec and spec.ap_requires_world:
                    self.status.emit(f"Checking .apworld for {spec.title}...")
                    _ensure_custom_apworld(spec.ap_requires_world)

            safe_run = re.sub(r'[<>:"/\\|?*]+', "_", self.run_name).strip("_") or "Solo_AP_Run"
            run_dir = AP_ROOMS_DIR / safe_run
            run_dir.mkdir(parents=True, exist_ok=True)

            with tempfile.TemporaryDirectory(prefix="rando_solo_ap_") as tmp_str:
                tmp = Path(tmp_str)
                pdir = tmp / "Players"
                out_dir = tmp / "Out"
                ext_dir = tmp / "Extracted"
                pdir.mkdir()
                out_dir.mkdir()
                ext_dir.mkdir()

                slot_to_game: dict[str, dict[str, Any]] = {}
                multi = len(self.selected_games) > 1
                for idx, g in enumerate(self.selected_games, start=1):
                    spec = get_ap_spec(g["game_id"])
                    if spec is None:
                        continue
                    ap_game = spec.ap_game_name or spec.title
                    # Keep slot names <= 16 chars and unique across games
                    if multi:
                        short_tag = re.sub(r"[^A-Za-z0-9]", "", g["game_id"])[:6]
                        slot_name = f"{self.player_base[:9]}_{short_tag}"[:16]
                    else:
                        slot_name = self.player_base[:16]
                    slot_to_game[slot_name] = {
                        "slot": slot_name,
                        "game_id": g["game_id"],
                        "title": spec.title,
                        "ap_game": ap_game,
                        "ap_client": spec.ap_client,
                    }

                    opts = dict(g.get("options") or {})
                    lines = [
                        f"name: {slot_name}",
                        f"game: {ap_game}",
                        f"{ap_game}:",
                    ]
                    written_keys: set[str] = set()
                    if "progression_balancing" in opts:
                        lines.append(f"  progression_balancing: {_format_yaml_value(opts['progression_balancing'])}")
                        written_keys.add("progression_balancing")
                    if "accessibility" in opts:
                        lines.append(f"  accessibility: {_format_yaml_value(opts['accessibility'])}")
                        written_keys.add("accessibility")
                    for fld in spec.fields:
                        if fld.key in written_keys:
                            continue
                        written_keys.add(fld.key)
                        val = opts.get(fld.key, fld.default)
                        lines.append(f"  {fld.key}: {_format_yaml_value(val)}")
                    (pdir / f"{idx:02d}_{slot_name}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

                self.status.emit(f"Generating Archipelago seed for {len(self.selected_games)} game(s)...")
                env = os.environ.copy()
                env.pop("VIRTUAL_ENV", None)
                win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                if os.name == "nt":
                    gen_exe = ap_bin.parent / "ArchipelagoGenerate.exe"
                    if not gen_exe.is_file():
                        gen_exe = ap_bin
                    gen_cmd = [str(gen_exe), "--player_files_path", str(pdir), "--outputpath", str(out_dir)]
                else:
                    gen_cmd = [str(ap_bin), "Generate", "--", "--player_files_path", str(pdir), "--outputpath", str(out_dir)]

                res = subprocess.run(gen_cmd, env=env, capture_output=True, text=True, timeout=180, creationflags=win_flags)
                zips = sorted(out_dir.glob("AP_*.zip"))
                if res.returncode != 0 or not zips:
                    msg = (res.stderr or res.stdout or "Archipelago Generate failed.").strip()
                    raise RuntimeError("\n".join(msg.splitlines()[-12:]))

                seed_zip = zips[0]
                with zipfile.ZipFile(seed_zip, "r") as zf:
                    zf.extractall(ext_dir)

                # Copy .archipelago server file into AP Rooms/<run_name>/
                ap_server_files = list(ext_dir.glob("*.archipelago"))
                server_file = ""
                if ap_server_files:
                    dst_srv = run_dir / ap_server_files[0].name
                    shutil.copy2(ap_server_files[0], dst_srv)
                    server_file = str(dst_srv)

                # Patch each .ap* file found in the extracted zip
                patch_files = [
                    p for p in ext_dir.iterdir()
                    if p.is_file() and p.suffix.lower().startswith(".ap") and p.suffix.lower() != ".archipelago"
                ]
                slots_out: list[dict[str, Any]] = []
                for slot_name, info in slot_to_game.items():
                    # Match patch file by slot name or take the only one if 1 game
                    matched_patch = None
                    if len(patch_files) == 1 and len(slot_to_game) == 1:
                        matched_patch = patch_files[0]
                    else:
                        s_low = slot_name.lower()
                        for pf in patch_files:
                            if s_low in pf.name.lower():
                                matched_patch = pf
                                break
                    patched_rom_str = ""
                    if matched_patch:
                        self.status.emit(f"Patching ROM for {info['title']}...")
                        try:
                            patched = self.patch_fn(matched_patch, info["ap_game"], run_dir, slot_name)
                            patched_rom_str = str(patched)
                        except Exception as exc:
                            # Keep patch file in run_dir so user can patch after linking Base ROM
                            fallback_pf = run_dir / matched_patch.name
                            shutil.copy2(matched_patch, fallback_pf)
                            info["patch_error"] = str(exc)
                            info["patch_file"] = str(fallback_pf)
                    slots_out.append({
                        **info,
                        "rom": patched_rom_str,
                    })

                run_record = {
                    "id": f"solo_{int(datetime.datetime.now().timestamp())}",
                    "name": self.run_name,
                    "created_at": datetime.date.today().isoformat(),
                    "host": "localhost:38281",
                    "local_server_file": server_file,
                    "slots": slots_out,
                }
                self.finished.emit(run_record)
        except Exception as exc:
            self.failed.emit(str(exc))


# ---------------------------------------------------------------------------
# Per-Game Options Dialog for Solo / Multi-Game AP
# ---------------------------------------------------------------------------

class SoloGameOptionsDialog(QDialog):
    """Configure Archipelago options for a single game in a Solo / Multi-Game AP run."""

    def __init__(
        self,
        game_id: str,
        initial_options: dict[str, Any] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.game_id = game_id
        spec = get_ap_spec(game_id)
        if spec is None:
            raise ValueError(f"No Archipelago spec for {game_id}")
        self.spec = spec
        self.options_result: dict[str, Any] = dict(initial_options or {})
        self.field_widgets: dict[str, QWidget] = {}
        self.row_meta: list[tuple[Any, QWidget, QWidget | None, QWidget]] = []
        self.section_widgets: dict[str, QWidget] = {}
        self.tier_buttons: dict[str, QPushButton] = {}
        self.detail_tier = "basic"

        self.setWindowTitle(f"Configure Options — {self.spec.title}")
        self.resize(620, 560)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # Saved preset quick-load row
        presets_db = _load_json(YAML_PRESETS_PATH, {})
        g_presets = presets_db.get(game_id, {}) if isinstance(presets_db, dict) else {}
        if isinstance(g_presets, dict) and g_presets:
            pr_row = QHBoxLayout()
            pr_row.addWidget(QLabel("Load Saved YAML Preset:"))
            self.preset_combo = QComboBox()
            self.preset_combo.addItem("(Current / Custom)", "")
            for pname in sorted(g_presets.keys(), key=str.lower):
                self.preset_combo.addItem(pname, g_presets[pname])
            self.preset_combo.currentIndexChanged.connect(self._apply_preset)
            pr_row.addWidget(self.preset_combo, 1)
            lay.addLayout(pr_row)

        # Tier bar: Simple | More Options | All Options + Reset Defaults
        tier_row = QHBoxLayout()
        tier_row.setSpacing(6)
        tier_lbl = QLabel("Options Detail:")
        tier_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px; font-weight: 600;")
        tier_row.addWidget(tier_lbl)
        for tkey, tlbl in (("basic", "Simple"), ("standard", "More Options"), ("all", "All Options")):
            b = QPushButton(tlbl)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, tk=tkey: self._set_tier(tk))
            self.tier_buttons[tkey] = b
            tier_row.addWidget(b)
        tier_row.addStretch(1)
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._reset_defaults)
        tier_row.addWidget(btn_reset)
        lay.addLayout(tier_row)

        # Scrollable grouped options form
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(
            "QScrollArea { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        host = QWidget()
        host.setStyleSheet("background-color: #10141E;")
        form = QFormLayout(host)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Universal AP options
        sb_pb = QSpinBox()
        sb_pb.setRange(0, 99)
        sb_pb.setValue(int(self.options_result.get("progression_balancing", 50)))
        form.addRow("Progression Balancing:", sb_pb)
        self.field_widgets["progression_balancing"] = sb_pb

        cb_acc = QComboBox()
        cb_acc.addItem("Full (100% locations reachable)", "full")
        cb_acc.addItem("Items (All items obtainable)", "items")
        cb_acc.addItem("Minimal (Only beat-the-game required)", "minimal")
        acc_idx = cb_acc.findData(str(self.options_result.get("accessibility", "items")))
        cb_acc.setCurrentIndex(acc_idx if acc_idx >= 0 else 1)
        form.addRow("Accessibility:", cb_acc)
        self.field_widgets["accessibility"] = cb_acc

        filtered_fields = [
            f for f in self.spec.fields
            if not (game_id == "alttp" and f.key in ("sprite", "quickswap", "msu1_resume"))
        ]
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
            form.addRow(sec_hdr)
            self.section_widgets[sname] = sec_hdr
            for fld in by_sec[sname]:
                val = self.options_result.get(fld.key, fld.default)
                lbl_w: QWidget | None = None
                if fld.kind == "choice":
                    cb = QComboBox()
                    cb.setMaxVisibleItems(16)
                    for opt_val, opt_lbl in fld.choices:
                        cb.addItem(opt_lbl, opt_val)
                    if len(fld.choices) > 20:
                        cb.setEditable(True)
                        cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                        comp = QCompleter([opt_lbl for _, opt_lbl in fld.choices], cb)
                        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                        comp.setFilterMode(Qt.MatchFlag.MatchContains)
                        cb.setCompleter(comp)
                    idx = cb.findData(str(val))
                    if idx >= 0:
                        cb.setCurrentIndex(idx)
                    if fld.tooltip:
                        cb.setToolTip(fld.tooltip)
                    lbl_w = QLabel(fld.label)
                    form.addRow(lbl_w, cb)
                    widget: QWidget = cb
                elif fld.kind == "int":
                    sb = QSpinBox()
                    lo_i = max(-2147483647, int(fld.min_val))
                    hi_i = min(2147483647, int(fld.max_val))
                    sb.setRange(lo_i, hi_i)
                    try:
                        sb.setValue(max(lo_i, min(hi_i, int(val))))
                    except (TypeError, ValueError):
                        sb.setValue(max(lo_i, min(hi_i, int(fld.default))))
                    if fld.tooltip:
                        sb.setToolTip(fld.tooltip)
                    lbl_w = QLabel(fld.label)
                    form.addRow(lbl_w, sb)
                    widget = sb
                elif fld.kind == "bool":
                    chk = QCheckBox(fld.label)
                    chk.setChecked(bool(val))
                    if fld.tooltip:
                        chk.setToolTip(fld.tooltip)
                    form.addRow("", chk)
                    widget = chk
                else:
                    le = QLineEdit(str(val))
                    if fld.tooltip:
                        le.setToolTip(fld.tooltip)
                    lbl_w = QLabel(fld.label)
                    form.addRow(lbl_w, le)
                    widget = le
                self.field_widgets[fld.key] = widget
                self.row_meta.append((fld, widget, lbl_w, sec_hdr))

        c_b = sum(1 for f in filtered_fields if field_visible_in_tier(f, "basic"))
        c_s = sum(1 for f in filtered_fields if field_visible_in_tier(f, "standard"))
        self.tier_buttons["basic"].setText(f"Simple ({c_b})")
        self.tier_buttons["standard"].setText(f"More Options ({c_s})")
        self.tier_buttons["all"].setText(f"All Options ({len(filtered_fields)})")
        self._set_tier("basic")

        scroll.setWidget(host)
        lay.addWidget(scroll, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Save Game Options")
        btn_ok.setObjectName("Primary")
        btn_ok.clicked.connect(self._save_and_accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

    def _set_tier(self, tier: str) -> None:
        self.detail_tier = tier
        for tkey, btn in self.tier_buttons.items():
            btn.setChecked(tkey == tier)
        sec_vis: dict[int, bool] = {}
        for fld, widget, lbl_w, sec_hdr in self.row_meta:
            vis = field_visible_in_tier(fld, tier)
            widget.setVisible(vis)
            if lbl_w is not None:
                lbl_w.setVisible(vis)
            if vis:
                sec_vis[id(sec_hdr)] = True
        for sec_hdr in self.section_widgets.values():
            sec_hdr.setVisible(sec_vis.get(id(sec_hdr), False))

    def _apply_preset(self) -> None:
        vals = self.preset_combo.currentData()
        if not isinstance(vals, dict):
            return
        for k, v in vals.items():
            w = self.field_widgets.get(k)
            if isinstance(w, QComboBox):
                idx = w.findData(str(v))
                if idx >= 0:
                    w.setCurrentIndex(idx)
            elif isinstance(w, QSpinBox):
                try:
                    w.setValue(max(w.minimum(), min(w.maximum(), int(v))))
                except (TypeError, ValueError):
                    pass
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QLineEdit):
                w.setText(str(v))

    def _reset_defaults(self) -> None:
        pb = self.field_widgets.get("progression_balancing")
        if isinstance(pb, QSpinBox):
            pb.setValue(50)
        acc = self.field_widgets.get("accessibility")
        if isinstance(acc, QComboBox):
            acc.setCurrentIndex(1)
        for fld, w, _lbl_w, _sec_hdr in self.row_meta:
            if isinstance(w, QComboBox):
                idx = w.findData(str(fld.default))
                if idx >= 0:
                    w.setCurrentIndex(idx)
            elif isinstance(w, QSpinBox):
                w.setValue(max(w.minimum(), min(w.maximum(), int(fld.default))))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(fld.default))
            elif isinstance(w, QLineEdit):
                w.setText(str(fld.default))

    def _save_and_accept(self) -> None:
        out: dict[str, Any] = {}
        for k, w in self.field_widgets.items():
            if isinstance(w, QComboBox):
                out[k] = w.currentData() if w.currentData() is not None else w.currentText().strip()
            elif isinstance(w, QSpinBox):
                out[k] = w.value()
            elif isinstance(w, QCheckBox):
                out[k] = w.isChecked()
            elif isinstance(w, QLineEdit):
                out[k] = w.text().strip()
        self.options_result = out
        self.accept()


class SoloApTab(QWidget):
    """Tab 4: Roll & play a 1-person Solo AP game OR a 2-4+ game Solo Multiworld locally."""

    launch_slot_requested = Signal(dict)

    def __init__(
        self,
        patch_fn: Callable[[Path, str, Path, str], Path],
        player_name_getter: Callable[[], str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.patch_fn = patch_fn
        self.player_name_getter = player_name_getter
        self.runs: list[dict[str, Any]] = _load_json(AP_SOLO_RUNS_PATH, [])
        if not isinstance(self.runs, list):
            self.runs = []
        self.per_game_options: dict[str, dict[str, Any]] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(10)

        info = QLabel(
            "Play Archipelago completely solo! Check 1 game for a classic 1-person solo AP run, "
            "or check 2–4+ games to link them into your own Solo Multiworld (local server starts automatically)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        # Top row: Run Name + Filter
        top_row = QHBoxLayout()
        self.run_name_edit = QLineEdit(f"Solo AP {datetime.date.today().strftime('%b %d')}")
        self.run_name_edit.setPlaceholderText("Run Name (e.g. Solo Soul Blazer or ALttP+SM Multiworld)")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter games...")
        self.filter_edit.textChanged.connect(self._filter_games)
        top_row.addWidget(QLabel("Run Name:"))
        top_row.addWidget(self.run_name_edit, 2)
        top_row.addWidget(self.filter_edit, 1)
        lay.addLayout(top_row)

        # Checklist of all AP games (favorites pinned at top; double-click to configure options)
        self.game_list = QListWidget()
        self.game_list.setStyleSheet(
            "QListWidget { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; padding: 4px; }"
        )
        self.game_list.itemDoubleClicked.connect(lambda _it: self._configure_selected_game())
        self._populate_game_list()
        lay.addWidget(self.game_list, 1)

        # Configure Options + Generate button row
        gen_row = QHBoxLayout()
        self.btn_configure_game = QPushButton("Configure Selected Game...")
        self.btn_configure_game.setToolTip("Customize Simple / More Options / All Options for the highlighted game (or double-click any game)")
        self.btn_configure_game.clicked.connect(self._configure_selected_game)
        gen_row.addWidget(self.btn_configure_game)
        self.use_presets_chk = QCheckBox("Auto-use saved YAML presets")
        self.use_presets_chk.setChecked(True)
        gen_row.addWidget(self.use_presets_chk)
        gen_row.addStretch(1)
        self.btn_generate = QPushButton("Generate && Patch Solo AP Run")
        self.btn_generate.setObjectName("Primary")
        self.btn_generate.clicked.connect(self._generate_solo_run)
        gen_row.addWidget(self.btn_generate)
        lay.addLayout(gen_row)

        self.status_lbl = QLabel("Select 1 game for a solo AP run, or multiple games for a Solo Multiworld.")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #8895B0; font-size: 11.5px;")
        lay.addWidget(self.status_lbl)

        # Active Solo / Multi-Game Runs Switcher Card
        runs_card = QFrame()
        runs_card.setStyleSheet("QFrame { background-color: #161B26; border: 1px solid #263044; border-radius: 10px; }")
        rc_lay = QVBoxLayout(runs_card)
        rc_lay.setContentsMargins(12, 10, 12, 10)
        rc_lay.setSpacing(8)

        rc_hdr = QLabel("ACTIVE SOLO / MULTI-GAME RUNS")
        rc_hdr.setStyleSheet("color: #C4BBFF; font-size: 10.5px; font-weight: 700; letter-spacing: 0.6px; border: none;")
        rc_lay.addWidget(rc_hdr)

        row1 = QHBoxLayout()
        self.runs_combo = QComboBox()
        self.runs_combo.currentIndexChanged.connect(self._on_run_selected)
        self.slot_combo = QComboBox()
        btn_del_run = QPushButton("Delete")
        btn_del_run.clicked.connect(self._delete_selected_run)
        row1.addWidget(self.runs_combo, 2)
        row1.addWidget(self.slot_combo, 2)
        row1.addWidget(btn_del_run)
        rc_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        btn_hint = QPushButton("Ask for !hint...")
        btn_hint.setToolTip("Send a !hint command to your live Archipelago game overlay while playing")
        btn_hint.clicked.connect(self._send_quick_hint)
        btn_missing = QPushButton("Check !missing")
        btn_missing.setToolTip("Ask Archipelago to list remaining unchecked locations")
        btn_missing.clicked.connect(lambda: self._send_live_ap_cmd("!missing"))
        row2.addWidget(btn_hint)
        row2.addWidget(btn_missing)
        row2.addStretch(1)
        self.btn_play_slot = QPushButton("Play Selected Game (Auto-Start Local Server)")
        self.btn_play_slot.setObjectName("Primary")
        self.btn_play_slot.clicked.connect(self._play_selected_slot)
        row2.addWidget(self.btn_play_slot)
        rc_lay.addLayout(row2)
        lay.addWidget(runs_card)

        self._rebuild_runs_combo()

    def _populate_game_list(self) -> None:
        self.game_list.clear()
        fav_ids = load_favorite_ids()
        entries = []
        for entry in SNES_CATALOG:
            spec = ROLLER_SPECS.get(entry.id)
            if not spec or spec.backend != "archipelago" and not spec.ap_game_name:
                # Allow ALttP & Super Metroid too since they have AP names
                if entry.id not in ("alttp", "super_metroid"):
                    continue
            entries.append((entry.id not in fav_ids, entry.title.lower(), entry))
        entries.sort(key=lambda x: (x[0], x[1]))
        for is_not_fav, _, entry in entries:
            prefix = "★ " if not is_not_fav else ""
            item = QListWidgetItem(f"{prefix}{entry.title}  [{entry.console}]")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            self.game_list.addItem(item)

    def _filter_games(self, text: str) -> None:
        q = text.strip().lower()
        for i in range(self.game_list.count()):
            it = self.game_list.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    def _checked_game_ids(self) -> list[str]:
        out = []
        for i in range(self.game_list.count()):
            it = self.game_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(str(it.data(Qt.ItemDataRole.UserRole)))
        return out

    def _configure_selected_game(self) -> None:
        item = self.game_list.currentItem()
        if item is None:
            # Fall back to first checked game if none highlighted
            for i in range(self.game_list.count()):
                cand = self.game_list.item(i)
                if cand.checkState() == Qt.CheckState.Checked:
                    item = cand
                    break
        if item is None:
            QMessageBox.information(self, "Select a Game", "Click or check a game in the list first, then click 'Configure Selected Game...'.")
            return
        gid = str(item.data(Qt.ItemDataRole.UserRole))
        if gid not in ROLLER_SPECS:
            return
        # Auto-check the game when configuring it
        item.setCheckState(Qt.CheckState.Checked)
        init_opts = dict(self.per_game_options.get(gid) or {})
        if not init_opts and self.use_presets_chk.isChecked():
            presets_db = _load_json(YAML_PRESETS_PATH, {})
            if isinstance(presets_db, dict) and isinstance(presets_db.get(gid), dict) and presets_db[gid]:
                first_k = next(iter(presets_db[gid].keys()))
                if isinstance(presets_db[gid][first_k], dict):
                    init_opts = dict(presets_db[gid][first_k])

        dlg = SoloGameOptionsDialog(gid, initial_options=init_opts, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.per_game_options[gid] = dict(dlg.options_result)
            base_txt = item.text().replace("  ✓ Custom", "")
            item.setText(f"{base_txt}  ✓ Custom")
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 11.5px;")
            self.status_lbl.setText(f"✓ Saved custom options for {ROLLER_SPECS[gid].title}.")

    def _generate_solo_run(self) -> None:
        gids = self._checked_game_ids()
        if not gids:
            QMessageBox.warning(self, "No Games Selected", "Check at least 1 game above to generate a Solo AP run.")
            return

        presets_db = _load_json(YAML_PRESETS_PATH, {}) if self.use_presets_chk.isChecked() else {}
        selected_games = []
        for gid in gids:
            opts: dict[str, Any] = dict(self.per_game_options.get(gid) or {})
            if not opts and isinstance(presets_db, dict):
                g_presets = presets_db.get(gid)
                if isinstance(g_presets, dict) and g_presets:
                    first_key = next(iter(g_presets.keys()))
                    if isinstance(g_presets[first_key], dict):
                        opts = dict(g_presets[first_key])
            selected_games.append({"game_id": gid, "options": opts})

        run_name = self.run_name_edit.text().strip() or f"Solo AP {datetime.date.today().isoformat()}"
        player = (self.player_name_getter() or "Player1").strip() or "Player1"

        self.btn_generate.setEnabled(False)
        self.status_lbl.setStyleSheet("color: #C4BBFF; font-size: 12px;")
        self.status_lbl.setText(f"Generating & patching {len(gids)} game(s)...")

        self._worker = _SoloGenerateWorker(run_name, player, selected_games, self.patch_fn)
        self._worker.status.connect(self.status_lbl.setText)
        self._worker.finished.connect(self._on_gen_done)
        self._worker.failed.connect(self._on_gen_err)
        threading.Thread(target=self._worker.run, daemon=True).start()

    def _on_gen_done(self, run_record: dict) -> None:
        self.btn_generate.setEnabled(True)
        self.runs.insert(0, run_record)
        _save_json(AP_SOLO_RUNS_PATH, self.runs)
        self._rebuild_runs_combo()
        patched_n = sum(1 for s in run_record.get("slots", []) if s.get("rom"))
        total_n = len(run_record.get("slots", []))
        self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
        self.status_lbl.setText(
            f"✓ Created '{run_record['name']}' ({patched_n}/{total_n} ROMs patched) — pick a game below and click Play!"
        )

    def _on_gen_err(self, msg: str) -> None:
        self.btn_generate.setEnabled(True)
        self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
        self.status_lbl.setText("Generation failed.")
        QMessageBox.critical(self, "Solo AP Generation Failed", msg)

    def _rebuild_runs_combo(self) -> None:
        self.runs_combo.blockSignals(True)
        self.runs_combo.clear()
        for r in self.runs:
            cnt = len(r.get("slots", []))
            tag = "1-Game Solo" if cnt == 1 else f"{cnt}-Game Multiworld"
            self.runs_combo.addItem(f"{r.get('name', 'Solo Run')} ({tag})", r)
        self.runs_combo.blockSignals(False)
        has_runs = bool(self.runs)
        self.runs_combo.setEnabled(has_runs)
        self.slot_combo.setEnabled(has_runs)
        self.btn_play_slot.setEnabled(has_runs)
        if has_runs:
            self.runs_combo.setCurrentIndex(0)
            self._on_run_selected(0)
        else:
            self.slot_combo.clear()
            self.slot_combo.addItem("(No solo AP runs yet)")

    def _on_run_selected(self, idx: int) -> None:
        self.slot_combo.clear()
        if not (0 <= idx < len(self.runs)):
            return
        r = self.runs[idx]
        for s in r.get("slots", []):
            rom_ok = bool(s.get("rom") and os.path.isfile(s["rom"]))
            mark = "✓" if rom_ok else "⚠ needs ROM"
            self.slot_combo.addItem(f"{s.get('title', s.get('ap_game', 'Game'))} ({s.get('slot', '')}) [{mark}]", s)

    def _send_live_ap_cmd(self, text: str) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.sendto(text.encode("utf-8"), ("127.0.0.1", 47291))
            sock.close()
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 11.5px;")
            self.status_lbl.setText(f"✓ Sent '{text}' to live Archipelago overlay!")
        except Exception as exc:
            self.status_lbl.setStyleSheet("color: #FBBF24; font-size: 11.5px;")
            self.status_lbl.setText(f"Launch a game with the AP overlay first to send '{text}' ({exc}).")

    def _send_quick_hint(self) -> None:
        item, ok = QInputDialog.getText(
            self,
            "Ask Archipelago for a Hint",
            "Item name to hint (leave blank to view your current hints):",
        )
        if not ok:
            return
        cmd = f"!hint {item.strip()}" if item.strip() else "!hint"
        self._send_live_ap_cmd(cmd)

    def _delete_selected_run(self) -> None:
        idx = self.runs_combo.currentIndex()
        if 0 <= idx < len(self.runs):
            self.runs.pop(idx)
            _save_json(AP_SOLO_RUNS_PATH, self.runs)
            self._rebuild_runs_combo()

    def _play_selected_slot(self) -> None:
        r_idx = self.runs_combo.currentIndex()
        if not (0 <= r_idx < len(self.runs)):
            return
        run = self.runs[r_idx]
        slot = self.slot_combo.currentData()
        if not isinstance(slot, dict):
            return
        rom = str(slot.get("rom") or "").strip()
        if not rom or not os.path.isfile(rom):
            QMessageBox.warning(
                self,
                "Patched ROM Missing",
                f"No patched ROM was found for {slot.get('title', 'this game')}.\n"
                "Link your clean base ROM in Base ROM Vault and re-patch or regenerate.",
            )
            return
        room = {
            "name": f"{run.get('name', 'Solo AP')} — {slot.get('title', '')}",
            "host": run.get("host", "localhost:38281"),
            "slot": slot.get("slot", "Player1"),
            "password": "",
            "rom": rom,
            "pack_label": "",
            "msu": "None",
            "url": "",
            "overlay": True,
            "overlay_filter": "mine",
            "ap_client": slot.get("ap_client", "sni"),
            "local_server_file": run.get("local_server_file", ""),
        }
        self.launch_slot_requested.emit(room)
