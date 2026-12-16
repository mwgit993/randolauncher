#!/usr/bin/env python3
"""Rando Launcher — Cross-Platform PySide6 Multi-Console Randomizer Suite.

Entry point for the main launcher window. Core backend logic lives in `core/`
(`core/paths.py`, `core/backend.py`), secondary dialogs & theme live in `ui/`
(`ui/theme.py`, `ui/dialogs.py`), and the 42-game catalog lives in `games.json`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from archipelago_hub import ArchipelagoHubDialog
from base_rom_vault import BaseRomVaultDialog
from core.backend import (
    GAME_FILTERS,
    apply_msu_pack,
    best_pack_for_game,
    cleanup_msu_links,
    close_all_apps,
    discover_poptracker_packs,
    ensure_deck_presets,
    filter_packs_for_game,
    infer_game_from_rom,
    list_msu_packs,
    load_json_file,
    save_json_file,
    scan_roms,
    strip_jsonc,
    update_poptracker_config,
)
from core.paths import (
    AP_OVERLAY_PATH,
    AP_ROOMS_PATH,
    APP_DIR,
    ARCHIPELAGO_BIN,
    BIN_DIR,
    BIZHAWK_CMD,
    ICON_PATH,
    MSU_ACTIVE_PATH,
    MSU_DIR,
    POPTRACKER_BIN,
    POPTRACKER_CFG,
    PREFS_PATH,
    PRESETS_DECK_PATH,
    PRESETS_TRACKED_PATH,
    RA_APPEND_CFG,
    RA_CORES_DIR,
    ROLLER_PATH,
    RUNS_PATH,
    SCRIPT_DIR,
    SNAPPER_PATH,
    SNES9X_BIN,
    SNI_BIN,
    SPLIT_EDITOR_PATH,
    STATE_PATH,
    TIMER_PATH,
    _popen_detached,
    _win_pythonw,
    open_path_native,
)
from emulator_settings import TabbedSettingsDialog, write_retroarch_rando_cfg
from game_catalog import (
    GameCatalogDialog,
    SNES_CATALOG,
    boxart_cache_path,
    default_core_for_game,
    make_fallback_boxart,
    rom_exts_for_game,
)
from kwin_snap import compute_geometries, detect_screen_size
from rando_sync import DEFAULT_SYNC_DIR, get_syncthing_status, run_sync
from seed_roller import can_roll_game, get_roller_spec
from ui.dialogs import (
    ArchipelagoDialog,
    HistoryDialog,
    RollSeedDialog,
    RollWorker,
    SettingsDialog,
    SyncDialog,
)
from ui.theme import (
    DARK_QSS,
    EMULATOR_OPTIONS,
    LAYOUT_OPTIONS,
    pick_dir_native,
    pick_file_native,
)

class SNESRandomizerLauncher(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.prefs = load_json_file(PREFS_PATH, {})
        self.packs = discover_poptracker_packs()
        self.filtered_packs: list[dict] = []
        self.roms: list[Path] = []
        self.screen_w, self.screen_h = detect_screen_size()

        saved_game = self.prefs.get("selected_game") or self.prefs.get("game_filter") or "A Link to the Past"
        if saved_game == "All SNES Games":
            saved_game = "A Link to the Past"
        self.selected_game = saved_game

        self.setWindowTitle("Rando Launcher")
        if ICON_PATH.is_file():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setMinimumSize(720, 385)
        self.resize(760, 405)

        self._build_ui()
        self._restore_prefs()
        if self.prefs.get("auto_sync", True):
            try:
                run_sync(self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR)
            except Exception:
                pass
        self._update_selected_game_ui()
        self._refresh_roms()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Header (only Roll Seed, Archipelago, History — plenty of room so title never clips!)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        if ICON_PATH.is_file():
            ico_lbl = QLabel()
            ico_lbl.setFixedSize(36, 36)
            ico_lbl.setPixmap(QIcon(str(ICON_PATH)).pixmap(36, 36))
            hdr.addWidget(ico_lbl)

        t_lbl = QLabel("Rando Launcher")
        t_lbl.setObjectName("Title")
        t_lbl.setMinimumWidth(260)
        hdr.addWidget(t_lbl, 1)

        self.btn_roll = QPushButton("Roll Seed")
        self.btn_roll.setObjectName("HeaderBtn")
        self.btn_roll.clicked.connect(self._open_roll_seed)
        btn_ap = QPushButton("Archipelago")
        btn_ap.setObjectName("HeaderBtn")
        btn_ap.clicked.connect(self._open_archipelago)
        btn_hist = QPushButton("History")
        btn_hist.setObjectName("HeaderBtn")
        btn_hist.clicked.connect(self._open_history)
        hdr.addWidget(self.btn_roll)
        hdr.addWidget(btn_ap)
        hdr.addWidget(btn_hist)
        root.addLayout(hdr)

        # Main Card (clean, compact, zero wasted vertical space)
        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(12)

        # Selected Game Banner (compact fixed height, rich meta subtitle, no empty void)
        game_bar = QFrame()
        game_bar.setFixedHeight(66)
        game_bar.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #2B354B; border-radius: 10px; }"
        )
        gb_lay = QHBoxLayout(game_bar)
        gb_lay.setContentsMargins(10, 8, 10, 8)
        gb_lay.setSpacing(12)

        self.game_icon_lbl = QLabel()
        self.game_icon_lbl.setFixedSize(48, 48)
        self.game_icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.game_icon_lbl.setStyleSheet("border: none; background: #0B0E16; border-radius: 6px;")
        gb_lay.addWidget(self.game_icon_lbl)

        g_text = QVBoxLayout()
        g_text.setSpacing(2)
        self.game_title_lbl = QLabel(self.selected_game)
        self.game_title_lbl.setStyleSheet("color: #F4F6FB; font-size: 15px; font-weight: 700; border: none;")
        self.game_meta_lbl = QLabel("")
        self.game_meta_lbl.setStyleSheet("color: #8895B0; font-size: 11.5px; border: none;")
        g_text.addWidget(self.game_title_lbl)
        g_text.addWidget(self.game_meta_lbl)
        gb_lay.addLayout(g_text, 1)

        btn_change_game = QPushButton("Change Game...")
        btn_change_game.setObjectName("HeaderBtn")
        btn_change_game.clicked.connect(self._open_game_catalog)
        btn_folder = QPushButton("ROM Folder")
        btn_folder.clicked.connect(self._open_rom_folder)
        gb_lay.addWidget(btn_change_game)
        gb_lay.addWidget(btn_folder)
        c_lay.addWidget(game_bar)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # ROM File
        rom_row = QHBoxLayout()
        self.rom_combo = QComboBox()
        self.rom_combo.currentIndexChanged.connect(self._on_rom_changed)
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_rom)
        rom_row.addWidget(self.rom_combo, 1)
        rom_row.addWidget(btn_browse)
        form.addRow(self._lbl("ROM File:"), rom_row)

        # PopTracker Pack (filtered strictly to selected game!)
        self.pack_combo = QComboBox()
        self.pack_combo.currentIndexChanged.connect(self._on_pack_changed)
        form.addRow(self._lbl("PopTracker Pack:"), self.pack_combo)

        # MSU-1 Soundtrack + clickable Google Sheet link
        msu_col = QVBoxLayout()
        msu_col.setSpacing(3)
        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        for mp in list_msu_packs():
            self.msu_combo.addItem(mp.name)
        msu_col.addWidget(self.msu_combo)

        self.msu_link = QLabel(
            '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
            'style="color:#A498FF; text-decoration:none; font-size:11px;">'
            'Browse ALTTPR MSU-1 Soundtrack Packs (Google Sheet) ↗</a>'
        )
        self.msu_link.setOpenExternalLinks(True)
        self.msu_link.setCursor(Qt.CursorShape.PointingHandCursor)
        msu_col.addWidget(self.msu_link)
        self.msu_label = self._lbl("MSU-1 Soundtrack:")
        form.addRow(self.msu_label, msu_col)

        c_lay.addLayout(form)
        root.addWidget(card)
        root.addStretch(1)

        # Bottom Action Bar: Close (closes all apps + launcher) | Settings | Launch
        bot = QHBoxLayout()
        bot.setSpacing(8)
        btn_close = QPushButton("Close")
        btn_close.setObjectName("Danger")
        btn_close.setToolTip("Close Emulator, PopTracker, SNI, Overlay, Timer, and Launcher")
        btn_close.clicked.connect(self._on_close_all)
        bot.addWidget(btn_close)

        bot.addStretch(1)

        btn_vault = QPushButton("Base ROM Vault")
        btn_vault.setToolTip("Manage your clean base ROMs for seed rolling and Archipelago patching")
        btn_vault.clicked.connect(self._open_base_rom_vault)
        bot.addWidget(btn_vault)

        btn_settings = QPushButton("Settings")
        btn_settings.clicked.connect(self._open_settings)
        bot.addWidget(btn_settings)

        btn_launch = QPushButton("Launch")
        btn_launch.setObjectName("Primary")
        btn_launch.clicked.connect(self._on_launch)
        bot.addWidget(btn_launch)

        root.addLayout(bot)

    def _lbl(self, text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("FieldLabel")
        return l

    def _find_catalog_entry(self, game_name: str):
        g = game_name.lower()
        for entry in SNES_CATALOG:
            if entry.title.lower() == g or entry.category.lower() == g:
                return entry
        return None

    def _update_selected_game_ui(self) -> None:
        self.game_title_lbl.setText(self.selected_game)
        entry = self._find_catalog_entry(self.selected_game)
        pix = None
        if entry:
            cached = boxart_cache_path(entry)
            if cached.is_file():
                from PySide6.QtGui import QPixmap
                raw = QPixmap(str(cached))
                if not raw.isNull():
                    pix = raw.scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            if pix is None:
                pix = make_fallback_boxart(entry, 42, 42)
        if pix is None and ICON_PATH.is_file():
            pix = QIcon(str(ICON_PATH)).pixmap(36, 36)
        if pix is not None:
            self.game_icon_lbl.setPixmap(pix)

        # Enable Roll Seed if game has a built-in roller or a web randomizer; grey out only if neither exists
        can_roll = bool(entry and can_roll_game(entry.id))
        has_web = bool(entry and entry.web_url)
        self.btn_roll.setEnabled(can_roll or has_web)
        if can_roll:
            self.btn_roll.setToolTip(f"Roll a new {self.selected_game} seed with game-specific settings")
        elif has_web:
            self.btn_roll.setToolTip(f"Open {self.selected_game} web randomizer ({entry.web_url})")
        else:
            self.btn_roll.setToolTip(f"Seed rolling is not available for {self.selected_game}")

        # Grey out MSU-1 selector when the selected game doesn't support MSU-1
        supports_msu = bool(entry.supports_msu1) if entry else True
        self.msu_combo.setEnabled(supports_msu)
        self.msu_label.setEnabled(supports_msu)
        self.msu_link.setEnabled(supports_msu)
        if supports_msu:
            self.msu_label.setStyleSheet("")
            self.msu_combo.setToolTip("Optional custom MSU-1 soundtrack")
            self.msu_link.setText(
                '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
                'style="color:#A498FF; text-decoration:none; font-size:11px;">'
                'Browse ALTTPR MSU-1 Soundtrack Packs (Google Sheet) ↗</a>'
            )
        else:
            self.msu_combo.setCurrentIndex(0)
            self.msu_label.setStyleSheet("color: #556078;")
            self.msu_combo.setToolTip(f"{self.selected_game} does not support MSU-1 custom soundtracks")
            self.msu_link.setText(
                f'<span style="color:#556078; font-size:11px;">MSU-1 custom soundtracks are not available for {self.selected_game}.</span>'
            )

        self._rebuild_pack_combo()
        self._update_game_meta()

    def _update_game_meta(self) -> None:
        rom_cnt = len(self.roms)
        pk_cnt = len(self.filtered_packs)
        rom_word = "ROM" if rom_cnt == 1 else "ROMs"
        pk_word = "tracker variant" if pk_cnt == 1 else "tracker variants"
        self.game_meta_lbl.setText(f"{rom_cnt} {rom_word} ready  ·  {pk_cnt} {pk_word}")

    def _rebuild_pack_combo(self) -> None:
        self.filtered_packs = filter_packs_for_game(self.selected_game, self.packs)
        self.pack_combo.blockSignals(True)
        self.pack_combo.clear()
        if self.filtered_packs:
            for p in self.filtered_packs:
                self.pack_combo.addItem(p["label"])
            pi = best_pack_for_game(self.selected_game, self.filtered_packs, self.prefs)
            if 0 <= pi < self.pack_combo.count():
                self.pack_combo.setCurrentIndex(pi)
        else:
            self.pack_combo.addItem(f"(No PopTracker pack installed for {self.selected_game} — click Change Game)")
        self.pack_combo.blockSignals(False)

    def _restore_prefs(self) -> None:
        msu = self.prefs.get("msu", "None")
        mi = self.msu_combo.findText(msu)
        if mi >= 0:
            self.msu_combo.setCurrentIndex(mi)

    def _save_prefs(self) -> None:
        self.prefs["selected_game"] = self.selected_game
        self.prefs["game_filter"] = self.selected_game
        self.prefs["msu"] = self.msu_combo.currentText()
        save_json_file(PREFS_PATH, self.prefs)

    def _refresh_roms(self, select_path: str | None = None) -> None:
        self.roms = scan_roms(self.selected_game)
        self.rom_combo.blockSignals(True)
        self.rom_combo.clear()
        if self.roms:
            for r in self.roms:
                self.rom_combo.addItem(r.name, str(r))
            if select_path:
                for i, r in enumerate(self.roms):
                    if str(r.resolve()) == str(Path(select_path).resolve()):
                        self.rom_combo.setCurrentIndex(i)
                        break
        else:
            self.rom_combo.addItem("(No .sfc/.smc ROMs found — click Browse... or Roll Seed)", "")
        self.rom_combo.blockSignals(False)
        self._update_game_meta()
        self._on_rom_changed()

    def _select_game(self, game_name: str) -> None:
        if not game_name or game_name == "All SNES Games":
            return
        self.selected_game = game_name
        self._save_prefs()
        self._update_selected_game_ui()
        self._refresh_roms()

    def _on_rom_changed(self) -> None:
        pi = best_pack_for_game(self.selected_game, self.filtered_packs, self.prefs)
        if 0 <= pi < self.pack_combo.count() and self.filtered_packs:
            self.pack_combo.blockSignals(True)
            self.pack_combo.setCurrentIndex(pi)
            self.pack_combo.blockSignals(False)

    def _on_pack_changed(self) -> None:
        idx = self.pack_combo.currentIndex()
        if not (0 <= idx < len(self.filtered_packs)):
            return
        gp = self.prefs.setdefault("game_packs", {})
        gp[self.selected_game] = {"path": self.filtered_packs[idx]["path"], "variant": self.filtered_packs[idx]["variant"]}
        save_json_file(PREFS_PATH, self.prefs)

    def _open_rom_folder(self) -> None:
        target = APP_DIR / self.selected_game if (APP_DIR / self.selected_game).is_dir() else APP_DIR
        open_path_native(str(target))

    def _browse_rom(self) -> None:
        path = pick_file_native(
            self,
            "Select Randomizer ROM",
            str(APP_DIR),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.z64 *.n64 *.v64 *.md *.gen *.chd *.cue *.iso *.pbp)|All Files (*)",
        )
        if path:
            p = Path(path)
            inferred = infer_game_from_rom(p)
            if inferred != "All SNES Games" and inferred != self.selected_game:
                self.selected_game = inferred
                self._update_selected_game_ui()
            self.roms.insert(0, p)
            self.rom_combo.blockSignals(True)
            self.rom_combo.insertItem(0, p.name, str(p))
            self.rom_combo.setCurrentIndex(0)
            self.rom_combo.blockSignals(False)
            self._on_rom_changed()

    def _open_roll_seed(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        if not entry:
            return
        if can_roll_game(entry.id):
            dlg = RollSeedDialog(
                entry.id,
                entry.title,
                web_url=entry.web_url,
                web_label=entry.web_label,
                parent=self,
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.rolled_rom:
                self._select_game(entry.title)
                self._refresh_roms(select_path=dlg.rolled_rom)
        elif entry.web_url:
            box = QMessageBox(self)
            box.setWindowTitle(f"Roll {entry.title} Seed")
            box.setText(
                f"Built-in seed rolling isn't available for {entry.title}.\n\n"
                f"Would you like to open its web randomizer instead?\n\n{entry.web_url}"
            )
            b_web = box.addButton(f"{entry.web_label} ↗", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == b_web:
                QDesktopServices.openUrl(QUrl(entry.web_url))

    def _open_history(self) -> None:
        HistoryDialog(self).exec()

    def _open_settings(self) -> None:
        dlg = TabbedSettingsDialog(
            prefs=self.prefs,
            emulator_options=EMULATOR_OPTIONS,
            layout_options=LAYOUT_OPTIONS,
            syncthing_status=get_syncthing_status(),
            ra_cfg_path=RA_APPEND_CFG,
            on_save_prefs=lambda p: save_json_file(PREFS_PATH, p),
            on_edit_split=self._open_split_editor,
            on_open_sync=self._open_sync,
            parent=self,
        )
        dlg.exec()

    def _open_split_editor(self) -> None:
        if SPLIT_EDITOR_PATH.is_file():
            _popen_detached([_win_pythonw(), str(SPLIT_EDITOR_PATH)])

    def _open_game_catalog(self) -> None:
        def _reload_packs() -> list[dict]:
            self.packs = discover_poptracker_packs()
            self._rebuild_pack_combo()
            self._update_game_meta()
            return self.packs

        dlg = GameCatalogDialog(
            installed_packs=self.packs,
            on_roll_alttp=self._open_roll_seed,
            on_select_category=self._select_game,
            on_packs_changed=_reload_packs,
            parent=self,
        )
        dlg.exec()

    def _open_sync(self) -> None:
        dlg = SyncDialog(self.prefs, self)
        dlg.exec()
        if dlg.synced:
            self.packs = discover_poptracker_packs()
            self._rebuild_pack_combo()
            self._refresh_roms()

    def _open_base_rom_vault(self) -> None:
        BaseRomVaultDialog(parent=self).exec()

    def _open_archipelago(self) -> None:
        dlg = ArchipelagoHubDialog(
            self.packs,
            list_msu_packs(),
            selected_game=self.selected_game,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_room:
            room = dlg.selected_room
            pack = next((p for p in self.packs if p["label"] == room.get("pack_label")), None)
            rom_path = Path(room["rom"]) if room.get("rom") else None
            self._launch_stack(
                rom_path=rom_path,
                pack=pack,
                msu_choice=room.get("msu", "None"),
                ap_room=room,
            )

    def _on_close_all(self) -> None:
        close_all_apps()
        self.close()

    def _on_launch(self) -> None:
        rom_str = self.rom_combo.currentData()
        if not rom_str or not os.path.isfile(rom_str):
            QMessageBox.warning(self, "No ROM Selected", "Please select a SNES ROM (or click Roll Seed / Browse...).")
            return
        pack = (
            self.filtered_packs[self.pack_combo.currentIndex()]
            if 0 <= self.pack_combo.currentIndex() < len(self.filtered_packs)
            else None
        )
        msu_choice = self.msu_combo.currentText() if self.msu_combo.isEnabled() else "None"
        self._launch_stack(rom_path=Path(rom_str), pack=pack, msu_choice=msu_choice)

    def _launch_stack(
        self,
        rom_path: Path | None,
        pack: dict | None,
        msu_choice: str = "None",
        ap_room: dict | None = None,
    ) -> None:
        self._save_prefs()
        # Reload prefs in case Edit Split updated layout/emu_split_ratio while launcher was open
        self.prefs = load_json_file(PREFS_PATH, self.prefs)
        default_emu = "snes9x_nwa" if os.name == "nt" else "retroarch_bsnes_mercury"
        emu_key = self.prefs.get("emulator", default_emu)
        if os.name == "nt" and emu_key == "retroarch_bsnes_mercury" and SNES9X_BIN.is_file():
            emu_key = "snes9x_nwa"
        layout_key = self.prefs.get("layout", "auto")
        cover_taskbar = bool(self.prefs.get("borderless", True))
        use_sni = bool(self.prefs.get("enable_sni", True))
        use_timer = bool(self.prefs.get("launch_timer", True))

        # 1. Apply MSU-1 symlinks/hardlinks if requested
        if rom_path and rom_path.is_file():
            apply_msu_pack(rom_path, msu_choice)

        # 2. Update PopTracker.json before launch
        update_poptracker_config(
            pack,
            at_uri=ap_room["host"] if ap_room else None,
            at_slot=ap_room["slot"] if ap_room else None,
        )

        # 3. Launch Emulator FIRST (critical for EmuNWA / SNI!)
        if os.name == "nt" and emu_key == "snes9x_nwa":
            if not SNES9X_BIN.is_file():
                QMessageBox.warning(self, "Snes9x-nwa Not Found", f"Snes9x-nwa not found at:\n{SNES9X_BIN}")
                return
            emu_cmd = [str(SNES9X_BIN)]
            if rom_path and rom_path.is_file():
                emu_cmd.append(str(rom_path))
            subprocess.Popen(emu_cmd, cwd=str(SNES9X_BIN.parent))
        elif emu_key.startswith("retroarch"):
            write_retroarch_rando_cfg(RA_APPEND_CFG, self.prefs)
            core_map = {
                "retroarch_bsnes_mercury": "bsnes_mercury_balanced_libretro.so",
                "retroarch_bsnes": "bsnes_libretro.so",
                "retroarch_snes9x": "snes9x_libretro.so",
            }
            entry = self._find_catalog_entry(self.selected_game)
            if entry and entry.console != "SNES":
                core_name = default_core_for_game(entry)
            else:
                core_name = core_map.get(emu_key, "bsnes_mercury_balanced_libretro.so")
            core_path = RA_CORES_DIR / core_name
            if not core_path.is_file():
                # Auto-download missing RetroArch core from Libretro buildbot
                try:
                    import urllib.request
                    RA_CORES_DIR.mkdir(parents=True, exist_ok=True)
                    tmp_zip = Path("/tmp") / f"{core_name}.zip"
                    url = f"https://buildbot.libretro.com/nightly/linux/x86_64/latest/{core_name}.zip"
                    req = urllib.request.Request(url, headers={"User-Agent": "SNES-Randomizer-Launcher"})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        tmp_zip.write_bytes(resp.read())
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        zf.extractall(RA_CORES_DIR)
                    tmp_zip.unlink(missing_ok=True)
                    if core_path.is_file():
                        os.chmod(core_path, 0o755)
                except Exception:
                    pass
            ra_cmd = ["flatpak", "run"]
            if self.prefs.get("bg_gamepad_input", True):
                ra_cmd.append("--env=SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1")
            ra_cmd.append("org.libretro.RetroArch")
            if RA_APPEND_CFG.is_file() and layout_key != "handheld_fullscreen":
                ra_cmd.extend(["--appendconfig", str(RA_APPEND_CFG)])
            if core_path.is_file():
                ra_cmd.extend(["-L", str(core_path)])
            if rom_path and rom_path.is_file():
                ra_cmd.append(str(rom_path))
            subprocess.Popen(ra_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            bh_cmd = list(BIZHAWK_CMD)
            if rom_path and rom_path.is_file():
                bh_cmd.append(str(rom_path))
            subprocess.Popen(bh_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        # 4. Hide launcher immediately, wait ~1.5s for RetroArch UDP 55355 to open,
        # then restart SNI fresh + launch PopTracker + Timer + KWin Snapper before exiting.
        self.hide()

        def _finish_launch() -> None:
            import tempfile
            win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if use_sni and SNI_BIN.is_file():
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/IM", "sni.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags)
                else:
                    subprocess.run(["pkill", "-fi", "[s]ni"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                _popen_detached([str(SNI_BIN)], cwd=str(SNI_BIN.parent))
                time.sleep(0.4)

            if ap_room and ARCHIPELAGO_BIN.is_file():
                if os.name == "nt":
                    ap_cmd = [str(ARCHIPELAGO_BIN), "--connect", ap_room["host"]]
                else:
                    ap_cmd = [
                        str(ARCHIPELAGO_BIN),
                        "SNI Client",
                        "--",
                        "--connect",
                        ap_room["host"],
                    ]
                if ap_room.get("password"):
                    ap_cmd.extend(["--password", ap_room["password"]])
                _popen_detached(ap_cmd, cwd=str(ARCHIPELAGO_BIN.parent))
                if ap_room.get("url"):
                    open_path_native(ap_room["url"])

            if ap_room and ap_room.get("overlay", True) and AP_OVERLAY_PATH.is_file():
                geo_ov = compute_geometries(self.screen_w, self.screen_h, layout_key)
                ov_cmd = [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--host",
                    ap_room["host"],
                    "--slot",
                    ap_room["slot"],
                    "--filter",
                    ap_room.get("overlay_filter", "mine"),
                    "--anchor-right",
                    str(geo_ov["emu"][0] + geo_ov["emu"][2]),
                    "--anchor-top",
                    str(geo_ov["emu"][1]),
                ]
                if ap_room.get("password"):
                    ov_cmd.extend(["--password", ap_room["password"]])
                _popen_detached(ov_cmd)

            if POPTRACKER_BIN.is_file():
                if os.name == "nt":
                    subprocess.run(["taskkill", "/IM", "poptracker.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags)
                    time.sleep(0.25)
                else:
                    subprocess.run(["pkill", "-fi", "[p]optracker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(0.15)
                pop_cmd = [str(POPTRACKER_BIN)]
                if os.name != "nt":
                    if pack and pack.get("variant"):
                        pop_cmd.extend(["--pack-variant", pack["variant"]])
                    if pack and pack.get("path"):
                        pop_cmd.append(pack["path"])
                pop_env = os.environ.copy()
                pop_env.pop("VIRTUAL_ENV", None)
                pop_log = open(os.path.join(tempfile.gettempdir(), "snes-rando-poptracker.log"), "wb")
                pop_cwd = str(POPTRACKER_BIN.parent) if os.name == "nt" else str(Path.home())
                _popen_detached(pop_cmd, cwd=pop_cwd, env=pop_env, stdout=pop_log, stderr=subprocess.STDOUT)

            if use_timer and TIMER_PATH.is_file():
                geo = compute_geometries(self.screen_w, self.screen_h, layout_key)
                game_name = infer_game_from_rom(rom_path) if rom_path else self.selected_game
                if game_name == "All SNES Games":
                    game_name = "SNES Randomizer"
                seed_name = rom_path.stem if rom_path else "Manual Run"
                saved_states = load_json_file(STATE_PATH, {})
                start_sec = float(saved_states.get(seed_name, {}).get("seconds", 0.0))
                timer_cmd = [
                    _win_pythonw(),
                    str(TIMER_PATH),
                    "--anchor-right",
                    str(geo["timer_anchor_right"]),
                    "--anchor-bottom",
                    str(geo["timer_anchor_bottom"]),
                    "--game",
                    game_name,
                    "--seed",
                    seed_name,
                    "--runs-file",
                    str(RUNS_PATH),
                    "--state-file",
                    str(STATE_PATH),
                    "--start-seconds",
                    str(start_sec),
                    "--layout",
                    layout_key,
                ]
                _popen_detached(timer_cmd)

            if SNAPPER_PATH.is_file():
                snap_cmd = [_win_pythonw(), str(SNAPPER_PATH), layout_key, "--watch", "16"]
                if not cover_taskbar:
                    snap_cmd.append("--windowed")
                _popen_detached(snap_cmd)

            QApplication.instance().quit()

        QTimer.singleShot(1500, _finish_launch)


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SNES.Randomizer.Launcher")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#0E1118"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#10141E"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#161B26"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#202738"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#EAECEF"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#7C6CF6"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    app.setPalette(pal)
    app.setDesktopFileName("snes-rando-launcher")
    app.setStyleSheet(DARK_QSS)
    if ICON_PATH.is_file():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    win = SNESRandomizerLauncher()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
