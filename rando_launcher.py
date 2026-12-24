#!/usr/bin/env python3
"""Rando Launcher — Cross-Platform PySide6 Multi-Console Randomizer Suite.

Entry point for the main launcher window. Core backend logic lives in `core/`
(`core/paths.py`, `core/backend.py`), secondary dialogs & theme live in `ui/`
(`ui/theme.py`, `ui/dialogs.py`), and the 42-game catalog lives in `games.json`.
"""

from __future__ import annotations

import argparse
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
    QDialog,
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
from base_rom_vault import (
    BaseRomVaultDialog,
    SetupChecklistDialog,
    check_tools_status,
    count_vault_roms,
    format_friendly_error,
    scan_folder_into_vault,
    sync_vault_to_ap_host_yaml,
)
from core.backend import (
    GAME_FILTERS,
    apply_msu_pack,
    best_pack_for_game,
    cleanup_msu_links,
    cleanup_stale_processes,
    close_all_apps,
    terminate_appimage_safely,
    discover_poptracker_packs,
    ensure_deck_presets,
    filter_packs_for_game,
    infer_game_from_rom,
    list_msu_packs,
    load_json_file,
    preflight_check_launch,
    save_json_file,
    scan_roms,
    strip_jsonc,
    update_poptracker_config,
)
from core.paths import (
    AP_OVERLAY_PATH,
    AP_ROOMS_PATH,
    APP_DIR,
    APP_VERSION,
    ARCHIPELAGO_BIN,
    BIN_DIR,
    BIZHAWK_CMD,
    ICON_PATH,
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
    safe_game_folder_name,
)
from emulator_settings import (
    TabbedSettingsDialog,
    build_retroarch_launch_cmd,
    libretro_buildbot_platform_slug,
    resolve_emulator_for_host,
    resolve_logical_path,
    write_retroarch_rando_cfg,
)
from game_catalog import (
    GameCatalogDialog,
    PackInstallerWorker,
    SNES_CATALOG,
    boxart_cache_path,
    default_core_for_game,
    make_fallback_boxart,
    rom_exts_for_game,
)
from kwin_snap import compute_geometries, detect_screen_size
from rando_sync import (
    DEFAULT_SYNC_DIR,
    detect_save_conflict,
    get_last_active_session,
    get_syncthing_status,
    resolve_save_conflict,
    run_sync,
    save_active_session_bundle,
)
from seed_roller import can_roll_game, get_roller_spec, load_roller_prefs, save_roller_prefs
from ui.dialogs import (
    ArchipelagoDialog,
    ControlsHelpDialog,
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
    def __init__(self, initial_rom: str | None = None) -> None:
        super().__init__()
        self.prefs = load_json_file(PREFS_PATH, {})
        self.packs = discover_poptracker_packs()
        self.filtered_packs: list[dict] = []
        self.roms: list[Path] = []
        self.last_session: dict | None = None
        self.screen_w, self.screen_h = detect_screen_size()

        saved_game = self.prefs.get("selected_game") or self.prefs.get("game_filter") or "A Link to the Past"
        if saved_game == "All SNES Games":
            saved_game = "A Link to the Past"
        self.selected_game = saved_game

        self.setWindowTitle(f"Rando Launcher v{APP_VERSION}")
        if ICON_PATH.is_file():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setMinimumSize(740, 440)
        self.resize(780, 480)
        self._pack_install_worker: PackInstallerWorker | None = None

        self._build_ui()
        self._restore_prefs()
        if self.prefs.get("sync_enabled", bool(self.prefs.get("sync_dir"))) and self.prefs.get("auto_sync", True):
            try:
                run_sync(self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR)
            except Exception:
                pass
        self._update_selected_game_ui()
        self._refresh_roms(select_path=initial_rom)
        self._refresh_resume_banner()
        self._refresh_readiness_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Header (Archipelago, History — New Seed sits right next to the selected game!)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        if ICON_PATH.is_file():
            ico_lbl = QLabel()
            ico_lbl.setFixedSize(36, 36)
            ico_lbl.setPixmap(QIcon(str(ICON_PATH)).pixmap(36, 36))
            hdr.addWidget(ico_lbl)

        t_lbl = QLabel(f"Rando Launcher <span style='color:#8895B0; font-size:12px; font-weight:600;'>v{APP_VERSION}</span>")
        t_lbl.setObjectName("Title")
        t_lbl.setTextFormat(Qt.TextFormat.RichText)
        t_lbl.setMinimumWidth(260)
        hdr.addWidget(t_lbl, 1)

        btn_ap = QPushButton("Archipelago")
        btn_ap.setObjectName("HeaderBtn")
        btn_ap.clicked.connect(self._open_archipelago)
        btn_hist = QPushButton("History")
        btn_hist.setObjectName("HeaderBtn")
        btn_hist.clicked.connect(self._open_history)
        btn_help = QPushButton("Help")
        btn_help.setObjectName("HeaderBtn")
        btn_help.setToolTip("Controls, Hotkeys & Quick Tips")
        btn_help.clicked.connect(self._open_controls_help)
        hdr.addWidget(btn_ap)
        hdr.addWidget(btn_hist)
        hdr.addWidget(btn_help)
        root.addLayout(hdr)

        # Dismissible First-Run Getting Started Checklist (auto-hides once ready!)
        self.onboarding_card = QFrame()
        self.onboarding_card.setStyleSheet(
            "QFrame { background-color: #141A2A; border: 1px solid #3B356B; border-radius: 10px; }"
        )
        ob_lay = QVBoxLayout(self.onboarding_card)
        ob_lay.setContentsMargins(12, 9, 12, 9)
        ob_lay.setSpacing(6)
        ob_top = QHBoxLayout()
        ob_hdr = QLabel("GETTING STARTED — 3 QUICK STEPS")
        ob_hdr.setStyleSheet("color: #C4BBFF; font-size: 10.5px; font-weight: 700; letter-spacing: 0.6px; border: none;")
        ob_top.addWidget(ob_hdr, 1)
        btn_ob_dismiss = QPushButton("Dismiss ×")
        btn_ob_dismiss.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #8895B0; font-size: 11px; padding: 1px 6px; }"
            "QPushButton:hover { color: #EAECEF; }"
        )
        btn_ob_dismiss.clicked.connect(self._dismiss_onboarding)
        ob_top.addWidget(btn_ob_dismiss)
        ob_lay.addLayout(ob_top)

        ob_steps = QHBoxLayout()
        ob_steps.setSpacing(8)
        self.ob_step1_btn = QPushButton("1. Install Tools")
        self.ob_step1_btn.clicked.connect(self._open_setup_check)
        self.ob_step2_btn = QPushButton("2. Scan Clean ROMs Folder")
        self.ob_step2_btn.clicked.connect(self._quick_scan_base_roms)
        self.ob_step3_btn = QPushButton("3. Roll Your First Seed")
        self.ob_step3_btn.clicked.connect(self._open_roll_seed)
        for b in (self.ob_step1_btn, self.ob_step2_btn, self.ob_step3_btn):
            b.setStyleSheet("padding: 5px 10px; font-size: 11.5px; font-weight: 600;")
            ob_steps.addWidget(b, 1)
        ob_lay.addLayout(ob_steps)
        self.onboarding_card.hide()
        root.addWidget(self.onboarding_card)

        # Compact "Resume Last Run" Quick-Launch Card (hidden when no previous active seed exists)
        self.resume_card = QFrame()
        self.resume_card.setFixedHeight(60)
        self.resume_card.setStyleSheet(
            "QFrame { background-color: #141A2A; border: 1px solid #3B356B; border-radius: 10px; }"
        )
        rc_lay = QHBoxLayout(self.resume_card)
        rc_lay.setContentsMargins(10, 7, 10, 7)
        rc_lay.setSpacing(10)

        self.resume_art_lbl = QLabel()
        self.resume_art_lbl.setFixedSize(40, 40)
        self.resume_art_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.resume_art_lbl.setStyleSheet("border: none; background: #0B0E16; border-radius: 6px;")
        rc_lay.addWidget(self.resume_art_lbl)

        rc_text = QVBoxLayout()
        rc_text.setSpacing(1)
        self.resume_title_lbl = QLabel("Resume Last Run")
        self.resume_title_lbl.setStyleSheet("color: #C4BBFF; font-size: 11.5px; font-weight: 700; border: none;")
        self.resume_sub_lbl = QLabel("")
        self.resume_sub_lbl.setStyleSheet("color: #E2E8F0; font-size: 12.5px; font-weight: 600; border: none;")
        rc_text.addWidget(self.resume_title_lbl)
        rc_text.addWidget(self.resume_sub_lbl)
        rc_lay.addLayout(rc_text, 1)

        btn_resume = QPushButton("Resume ▶")
        btn_resume.setObjectName("Primary")
        btn_resume.setFixedHeight(34)
        btn_resume.setToolTip("One-click resume your most recent active seed (same as --resume-last)")
        btn_resume.clicked.connect(self._on_resume_last)
        rc_lay.addWidget(btn_resume)
        self.resume_card.hide()
        root.addWidget(self.resume_card)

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

        self.btn_roll = QPushButton("New Seed")
        self.btn_roll.setObjectName("HeaderBtn")
        self.btn_roll.clicked.connect(self._open_roll_seed)
        btn_change_game = QPushButton("Change Game...")
        btn_change_game.setObjectName("HeaderBtn")
        btn_change_game.clicked.connect(self._open_game_catalog)
        btn_folder = QPushButton("ROM Folder")
        btn_folder.clicked.connect(self._open_rom_folder)
        gb_lay.addWidget(self.btn_roll)
        gb_lay.addWidget(btn_change_game)
        gb_lay.addWidget(btn_folder)
        c_lay.addWidget(game_bar)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Randomized Seed (ROM File)
        rom_row = QHBoxLayout()
        self.rom_combo = QComboBox()
        self.rom_combo.setToolTip("Your randomized game file. Need one? Click New Seed above!")
        self.rom_combo.currentIndexChanged.connect(self._on_rom_changed)
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_rom)
        rom_row.addWidget(self.rom_combo, 1)
        rom_row.addWidget(btn_browse)
        form.addRow(self._lbl("Randomized Seed:"), rom_row)

        # PopTracker Pack (filtered strictly to selected game + inline Install Tracker + ✓ / ⚡ badges!)
        pack_row = QHBoxLayout()
        pack_row.setSpacing(6)
        self.pack_combo = QComboBox()
        self.pack_combo.currentIndexChanged.connect(self._on_pack_changed)
        self.btn_install_tracker = QPushButton("Install Tracker")
        self.btn_install_tracker.setStyleSheet(
            "QPushButton { background-color: #26204A; color: #E2DCFF; border: 1px solid #7C6CF6; "
            "border-radius: 6px; padding: 4px 10px; font-size: 11.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #362D66; }"
        )
        self.btn_install_tracker.setToolTip("Download & install the PopTracker map pack for this game in 1 click")
        self.btn_install_tracker.clicked.connect(self._install_tracker_inline)
        self.btn_install_tracker.hide()
        self.trk_badge = QLabel("✓")
        self.trk_badge.setFixedSize(28, 28)
        self.trk_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.autotracking_badge = QLabel("⚡")
        self.autotracking_badge.setFixedSize(28, 28)
        self.autotracking_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pack_row.addWidget(self.pack_combo, 1)
        pack_row.addWidget(self.btn_install_tracker)
        pack_row.addWidget(self.trk_badge)
        pack_row.addWidget(self.autotracking_badge)
        form.addRow(self._lbl("PopTracker Pack:"), pack_row)

        # MSU-1 Soundtrack (hidden automatically when unsupported; compact link when no packs installed!)
        self.msu_widget = QWidget()
        msu_col = QVBoxLayout(self.msu_widget)
        msu_col.setContentsMargins(0, 0, 0, 0)
        msu_col.setSpacing(3)
        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        self._installed_msu_packs = list_msu_packs()
        for mp in self._installed_msu_packs:
            self.msu_combo.addItem(mp.name)
        msu_col.addWidget(self.msu_combo)

        self.msu_link = QLabel(
            '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
            'style="color:#A498FF; text-decoration:none; font-size:11px;">'
            'Optional: Browse custom MSU-1 soundtrack packs (Google Sheet) ↗</a>'
        )
        self.msu_link.setOpenExternalLinks(True)
        self.msu_link.setCursor(Qt.CursorShape.PointingHandCursor)
        msu_col.addWidget(self.msu_link)
        self.msu_label = self._lbl("MSU-1 Soundtrack:")
        form.addRow(self.msu_label, self.msu_widget)

        c_lay.addLayout(form)
        root.addWidget(card)
        root.addStretch(1)

        # Bottom Action Bar: Close Game & Apps | Ready Pill | Clean Base ROMs | Settings | Launch
        bot = QHBoxLayout()
        bot.setSpacing(8)
        btn_close = QPushButton("Close Game && Apps")
        btn_close.setObjectName("Danger")
        btn_close.setToolTip("Safely close Emulator, PopTracker, SNI, Overlay, Timer, and Launcher (syncs saves)")
        btn_close.clicked.connect(self._on_close_all)
        bot.addWidget(btn_close)

        self.ready_pill = QPushButton("● Checking tools...")
        self.ready_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ready_pill.setToolTip("Click to open Setup Check and install any missing tools")
        self.ready_pill.clicked.connect(self._open_setup_check)
        bot.addWidget(self.ready_pill)

        bot.addStretch(1)

        self.btn_vault = QPushButton("Clean Base ROMs")
        self.btn_vault.setToolTip("Link your original unmodified ROMs once — used to generate randomized seeds")
        self.btn_vault.clicked.connect(self._open_base_rom_vault)
        bot.addWidget(self.btn_vault)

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

        # Hide MSU-1 completely when the selected game doesn't support it; keep minimal when 0 packs installed
        supports_msu = bool(entry.supports_msu1) if entry else True
        has_msu_packs = bool(getattr(self, "_installed_msu_packs", []))
        self.msu_label.setVisible(supports_msu)
        self.msu_widget.setVisible(supports_msu)
        if supports_msu:
            self.msu_combo.setVisible(has_msu_packs)
            self.msu_combo.setEnabled(has_msu_packs)
            self.msu_label.setText("MSU-1 Soundtrack:" if has_msu_packs else "Custom Music:")
            if not has_msu_packs:
                self.msu_combo.setCurrentIndex(0)
            self.msu_link.setText(
                '<a href="https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit" '
                'style="color:#A498FF; text-decoration:none; font-size:11px;">'
                'Optional: Browse custom MSU-1 soundtrack packs ↗</a>'
            )
        else:
            self.msu_combo.setCurrentIndex(0)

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
        entry = self._find_catalog_entry(self.selected_game)
        can_auto_pack = bool(entry and (entry.poptracker_uid or entry.github_pack_repo))
        if self.filtered_packs:
            for p in self.filtered_packs:
                self.pack_combo.addItem(p["label"])
            pi = best_pack_for_game(self.selected_game, self.filtered_packs, self.prefs)
            if 0 <= pi < self.pack_combo.count():
                self.pack_combo.setCurrentIndex(pi)
            self.btn_install_tracker.hide()
        else:
            self.pack_combo.addItem(f"(No PopTracker pack installed for {self.selected_game})")
            self.btn_install_tracker.setVisible(can_auto_pack)
            self.btn_install_tracker.setEnabled(True)
            self.btn_install_tracker.setText("Install Tracker")
        self.pack_combo.blockSignals(False)
        self._update_tracker_badges()

    def _install_tracker_inline(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        if not entry or not (entry.poptracker_uid or entry.github_pack_repo):
            return
        self.btn_install_tracker.setEnabled(False)
        self.btn_install_tracker.setText("Installing...")
        self._pack_install_worker = PackInstallerWorker(entry)
        self._pack_install_worker.progress.connect(
            lambda pct, _msg: self.btn_install_tracker.setText(f"Installing {pct}%" if pct >= 0 else "Downloading...")
        )
        self._pack_install_worker.finished_ok.connect(self._on_inline_tracker_done)
        self._pack_install_worker.failed.connect(self._on_inline_tracker_err)
        threading.Thread(target=self._pack_install_worker.run, daemon=True).start()

    def _on_inline_tracker_done(self, _msg: str) -> None:
        self.packs = discover_poptracker_packs()
        self._rebuild_pack_combo()
        self._update_game_meta()

    def _on_inline_tracker_err(self, msg: str) -> None:
        self.btn_install_tracker.setEnabled(True)
        self.btn_install_tracker.setText("Install Tracker")
        QMessageBox.warning(self, "Tracker Install Failed", msg)

    def _update_tracker_badges(self) -> None:
        idx = self.pack_combo.currentIndex()
        pack = self.filtered_packs[idx] if (0 <= idx < len(self.filtered_packs)) else None
        if pack and pack.get("tracking_verified", True):
            self.trk_badge.setText("✓")
            self.trk_badge.setStyleSheet(
                "background-color: #132A1E; color: #4ADE80; border: 1px solid #22C55E; "
                "border-radius: 7px; font-size: 13px; font-weight: 800;"
            )
            self.trk_badge.setToolTip(f"Tracking: Verified ({pack.get('label', 'PopTracker Pack')})")
        else:
            self.trk_badge.setText("✗")
            self.trk_badge.setStyleSheet(
                "background-color: #24191B; color: #F87171; border: 1px solid #7F1D1D; "
                "border-radius: 7px; font-size: 12px; font-weight: 800;"
            )
            self.trk_badge.setToolTip("Tracking: Not verified (No PopTracker pack installed for this game)")

        if pack and pack.get("autotracking_verified"):
            modes = ", ".join(pack.get("autotracking_modes") or ["Supported"])
            self.autotracking_badge.setText("⚡")
            self.autotracking_badge.setStyleSheet(
                "background-color: #1C1838; color: #C4BBFF; border: 1px solid #8B7CF6; "
                "border-radius: 7px; font-size: 13px; font-weight: 800;"
            )
            self.autotracking_badge.setToolTip(f"Auto Tracking: Verified ({modes})")
        else:
            self.autotracking_badge.setText("⚡")
            self.autotracking_badge.setStyleSheet(
                "background-color: #141824; color: #556078; border: 1px solid #263044; "
                "border-radius: 7px; font-size: 13px; font-weight: 700;"
            )
            self.autotracking_badge.setToolTip("Auto Tracking: Not verified")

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
            self.rom_combo.addItem("(No seeds rolled yet — click New Seed or Browse...)", "")
        self.rom_combo.blockSignals(False)
        self._update_game_meta()
        self._on_rom_changed()
        if hasattr(self, "onboarding_card"):
            self._refresh_readiness_ui()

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
        self._update_tracker_badges()

    def _on_pack_changed(self) -> None:
        self._update_tracker_badges()
        idx = self.pack_combo.currentIndex()
        if not (0 <= idx < len(self.filtered_packs)):
            return
        gp = self.prefs.setdefault("game_packs", {})
        gp[self.selected_game] = {"path": self.filtered_packs[idx]["path"], "variant": self.filtered_packs[idx]["variant"]}
        save_json_file(PREFS_PATH, self.prefs)

    def _open_rom_folder(self) -> None:
        entry = self._find_catalog_entry(self.selected_game)
        candidates = [
            safe_game_folder_name(self.selected_game),
            self.selected_game,
        ]
        if entry:
            candidates.insert(0, safe_game_folder_name(entry.category))
            candidates.insert(1, entry.category)
        target = APP_DIR
        for cname in candidates:
            try:
                cand = APP_DIR / cname
                if cand.is_dir():
                    target = cand
                    break
            except OSError:
                continue
        open_path_native(str(target))

    def _browse_rom(self) -> None:
        path = pick_file_native(
            self,
            "Select Randomizer ROM",
            str(APP_DIR),
            "All Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.chd *.cue *.iso *.pbp);;All Files (*)",
            "Retro ROMs (*.sfc *.smc *.nes *.gb *.gbc *.gba *.nds *.z64 *.n64 *.v64 *.md *.gen *.sms *.chd *.cue *.iso *.pbp)|All Files (*)",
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
            can_auto_pack = bool(not self.filtered_packs and (entry.poptracker_uid or entry.github_pack_repo))
            dlg = RollSeedDialog(
                entry.id,
                entry.title,
                web_url=entry.web_url,
                web_label=entry.web_label,
                needs_tracker_pack=can_auto_pack,
                parent=self,
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.rolled_rom:
                self._select_game(entry.title)
                self._refresh_roms(select_path=dlg.rolled_rom)
                self._refresh_readiness_ui()
                if dlg.install_tracker_after and not self.filtered_packs:
                    self._install_tracker_inline()
                if dlg.launch_immediately:
                    self._on_launch()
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

    def _open_controls_help(self) -> None:
        ControlsHelpDialog(self).exec()

    def _open_setup_check(self) -> None:
        SetupChecklistDialog(self).exec()
        self._refresh_readiness_ui()

    def _quick_scan_base_roms(self) -> None:
        folder = pick_dir_native(self, "Choose Folder of Your Clean ROMs to Auto-Match", str(Path.home()))
        if not folder:
            self._open_base_rom_vault()
            return
        root = Path(folder)
        if not root.is_dir():
            return
        rprefs = load_roller_prefs()
        matched = scan_folder_into_vault(root, rprefs, overwrite=False)
        if matched > 0:
            save_roller_prefs(rprefs)
            sync_vault_to_ap_host_yaml(rprefs)
            QMessageBox.information(
                self,
                "Clean ROMs Linked!",
                f"Automatically matched {matched} clean base ROM(s) (including any .zip files)!\n\n"
                "You can view or add more anytime under 'Clean Base ROMs'.",
            )
        else:
            QMessageBox.information(
                self,
                "No Auto-Matches Found",
                "Opening Clean Base ROMs so you can link your ROMs manually.",
            )
            self._open_base_rom_vault()
        self._refresh_readiness_ui()

    def _dismiss_onboarding(self) -> None:
        self.prefs["onboarding_dismissed"] = True
        save_json_file(PREFS_PATH, self.prefs)
        self.onboarding_card.hide()

    def _refresh_readiness_ui(self) -> None:
        try:
            statuses = check_tools_status()
            missing_n = sum(1 for s in statuses if not s.ok)
        except Exception:
            missing_n = 0
        try:
            vault_ready, _ = count_vault_roms()
        except Exception:
            vault_ready = 0

        # Update Clean Base ROMs button badge
        self.btn_vault.setText(f"Clean Base ROMs ({vault_ready})" if vault_ready > 0 else "Clean Base ROMs")

        # Update bottom ready status pill
        if missing_n == 0:
            self.ready_pill.setText("● All Tools Ready")
            self.ready_pill.setStyleSheet(
                "QPushButton { background-color: #12261C; color: #4ADE80; border: 1px solid #22C55E; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { background-color: #183526; }"
            )
        else:
            word = "Tool" if missing_n == 1 else "Tools"
            self.ready_pill.setText(f"⚠ {missing_n} {word} Missing — Setup")
            self.ready_pill.setStyleSheet(
                "QPushButton { background-color: #2A2213; color: #FBBF24; border: 1px solid #D97706; "
                "border-radius: 11px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { background-color: #3A2E17; }"
            )

        # Update First-Run Onboarding Card visibility & step checkmarks
        has_seed = bool(self.roms) or bool(self.last_session)
        all_done = (missing_n == 0) and (vault_ready > 0) and has_seed
        dismissed = bool(self.prefs.get("onboarding_dismissed", False))
        show_ob = (not dismissed) and (not all_done) and ((missing_n > 0) or (vault_ready == 0 and not has_seed))
        self.onboarding_card.setVisible(show_ob)
        if show_ob:
            done_qss = (
                "QPushButton { background-color: #132A1E; color: #4ADE80; border: 1px solid #22C55E; "
                "border-radius: 6px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; }"
            )
            todo_qss = (
                "QPushButton { background-color: #202738; color: #F4F6FB; border: 1px solid #3B4664; "
                "border-radius: 6px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; }"
                "QPushButton:hover { border-color: #7C6CF6; background-color: #283148; }"
            )
            self.ob_step1_btn.setText("✓ 1. Tools Ready" if missing_n == 0 else f"1. Install Tools ({missing_n} left)")
            self.ob_step1_btn.setStyleSheet(done_qss if missing_n == 0 else todo_qss)
            self.ob_step2_btn.setText(f"✓ 2. {vault_ready} Clean ROM(s)" if vault_ready > 0 else "2. Scan Clean ROMs Folder")
            self.ob_step2_btn.setStyleSheet(done_qss if vault_ready > 0 else todo_qss)
            self.ob_step3_btn.setText("✓ 3. Seed Ready" if has_seed else "3. Roll Your First Seed")
            self.ob_step3_btn.setStyleSheet(done_qss if has_seed else todo_qss)

    def _show_friendly_error(self, title: str, raw_msg: str) -> None:
        friendly, action = format_friendly_error(raw_msg)
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(friendly)
        if friendly != raw_msg:
            box.setDetailedText(raw_msg)
        btn_fix = None
        if action == "setup":
            btn_fix = box.addButton("Open Setup Check", QMessageBox.ButtonRole.ActionRole)
        elif action == "vault":
            btn_fix = box.addButton("Open Clean Base ROMs", QMessageBox.ButtonRole.ActionRole)
        box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if btn_fix is not None and box.clickedButton() == btn_fix:
            if action == "setup":
                self._open_setup_check()
            elif action == "vault":
                self._open_base_rom_vault()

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
        self._refresh_readiness_ui()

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
        from game_catalog import load_favorite_ids
        self.prefs["favorite_games"] = sorted(load_favorite_ids())

    def _open_sync(self) -> None:
        dlg = SyncDialog(self.prefs, self)
        dlg.exec()
        if dlg.synced:
            self.packs = discover_poptracker_packs()
            self._rebuild_pack_combo()
            self._refresh_roms()
            self._refresh_resume_banner()

    def _open_base_rom_vault(self) -> None:
        BaseRomVaultDialog(parent=self).exec()
        self._refresh_readiness_ui()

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

    def _refresh_resume_banner(self) -> None:
        sync_dir = self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR
        try:
            session = get_last_active_session(sync_dir=sync_dir)
        except Exception:
            session = None
        if not session or not session.get("resolved_rom") or not Path(session["resolved_rom"]).is_file():
            self.last_session = None
            self.resume_card.hide()
            return
        self.last_session = session
        game = str(session.get("game") or "SNES Randomizer")
        rom_name = str(session.get("rom_filename") or Path(session["resolved_rom"]).name)
        is_ap = bool(session.get("ap_room"))
        updated = str(session.get("updated") or "")
        tag = "  ·  Archipelago" if is_ap else ""
        ts_txt = f"  ·  {updated}" if updated else ""
        self.resume_title_lbl.setText(f"RESUME LAST RUN{tag}{ts_txt}")
        short_rom = rom_name if len(rom_name) <= 46 else f"{rom_name[:43]}..."
        self.resume_sub_lbl.setText(f"{game}  —  {short_rom}")

        entry = self._find_catalog_entry(game)
        pix = None
        if entry:
            cached = boxart_cache_path(entry)
            if cached.is_file():
                from PySide6.QtGui import QPixmap
                raw = QPixmap(str(cached))
                if not raw.isNull():
                    pix = raw.scaled(36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            if pix is None:
                pix = make_fallback_boxart(entry, 36, 36)
        if pix is None and ICON_PATH.is_file():
            pix = QIcon(str(ICON_PATH)).pixmap(32, 32)
        if pix is not None:
            self.resume_art_lbl.setPixmap(pix)
        self.resume_card.show()

    def _match_pack_from_session(self, session: dict) -> dict | None:
        uid = str(session.get("pack_uid") or "")
        variant = str(session.get("pack_variant") or "")
        label = str(session.get("pack_label") or "")
        if uid:
            for p in self.packs:
                if p.get("uid") == uid and p.get("variant", "") == variant:
                    return p
            for p in self.packs:
                if p.get("uid") == uid:
                    return p
        if label:
            for p in self.packs:
                if p.get("label") == label:
                    return p
        game = str(session.get("game") or self.selected_game)
        filtered = filter_packs_for_game(game, self.packs)
        pi = best_pack_for_game(game, filtered, self.prefs)
        if 0 <= pi < len(filtered):
            return filtered[pi]
        return None

    def _on_resume_last(self, headless: bool = False) -> bool:
        sync_dir = self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR
        session = self.last_session or get_last_active_session(sync_dir=sync_dir)
        if not session or not session.get("resolved_rom") or not Path(session["resolved_rom"]).is_file():
            if not headless:
                QMessageBox.information(
                    self,
                    "No Previous Session",
                    "No previous active seed was found to resume. Launch a seed once and it will appear here.",
                )
            return False
        rom_path = Path(session["resolved_rom"])
        game = str(session.get("game") or infer_game_from_rom(rom_path))
        if game and game != "All SNES Games":
            self.selected_game = game
        pack = self._match_pack_from_session(session)
        msu_choice = str(session.get("msu_choice") or "None")
        ap_room = session.get("ap_room") if isinstance(session.get("ap_room"), dict) else None
        return self._launch_stack(
            rom_path=rom_path,
            pack=pack,
            msu_choice=msu_choice,
            ap_room=ap_room,
            override_emu=str(session.get("emulator_key") or ""),
            headless=headless,
        )

    def _prompt_save_conflict(self, conflict: dict) -> str | None:
        """Ask the user whether to keep local or pull cloud SRAM when both diverged."""
        l_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(conflict["local_mtime"]))
        r_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(conflict["remote_mtime"]))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Save File Conflict Detected")
        box.setText(
            f"Both your local save and cloud save for <b>{conflict['save_name']}</b> changed since the last sync.\n\n"
            f"• <b>Local Save:</b>  {l_ts}  ({conflict['local_size']:,} bytes)\n"
            f"• <b>Cloud Save:</b>  {r_ts}  ({conflict['remote_size']:,} bytes)\n\n"
            "Choose which save to keep (a backup of the replaced file will be saved in .backups/):"
        )
        btn_local = box.addButton("Keep Local Save", QMessageBox.ButtonRole.AcceptRole)
        btn_cloud = box.addButton("Pull Cloud Save", QMessageBox.ButtonRole.ActionRole)
        btn_cancel = box.addButton("Cancel Launch", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_cloud if conflict["remote_mtime"] > conflict["local_mtime"] else btn_local)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_local:
            return "local"
        if clicked == btn_cloud:
            return "cloud"
        return None

    def _on_close_all(self) -> None:
        close_all_apps()
        self.close()

    def _on_launch(self) -> None:
        rom_str = self.rom_combo.currentData()
        if not rom_str or not os.path.isfile(rom_str):
            QMessageBox.warning(self, "No ROM Selected", "Please select a ROM (or click New Seed / Browse...).")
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
        override_emu: str = "",
        headless: bool = False,
    ) -> bool:
        self._save_prefs()
        # Reload prefs in case Edit Split updated layout/emu_split_ratio while launcher was open
        self.prefs = load_json_file(PREFS_PATH, self.prefs)
        default_emu = "retroarch_bsnes_mercury"
        raw_emu = override_emu or self.prefs.get("emulator", default_emu)
        emu_key = resolve_emulator_for_host(raw_emu)
        layout_key = self.prefs.get("layout", "auto")
        cover_taskbar = bool(self.prefs.get("borderless", True))
        use_sni = bool(self.prefs.get("enable_sni", True))
        use_timer = bool(self.prefs.get("launch_timer", True))
        sync_dir = self.prefs.get("sync_dir") or DEFAULT_SYNC_DIR
        auto_sync = bool(self.prefs.get("sync_enabled", bool(self.prefs.get("sync_dir")))) and bool(self.prefs.get("auto_sync", True))

        # 0a. Pre-flight health checks (confirm ROM, emulator, and optional tools/packs exist)
        pf_errors, pf_warnings = preflight_check_launch(
            rom_path=rom_path,
            emu_key=emu_key,
            pack=pack,
            use_sni=use_sni,
            ap_room=ap_room,
        )
        if pf_errors:
            self._show_friendly_error("Cannot Launch Yet", "\n\n".join(pf_errors))
            return False
        if pf_warnings and not headless:
            res = QMessageBox.question(
                self,
                "Pre-Flight Warning",
                "Some optional components were not found:\n\n• "
                + "\n• ".join(pf_warnings)
                + "\n\nContinue launching anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if res != QMessageBox.StandardButton.Yes:
                return False

        # 0b. Auto-Pull on Launch + Save-Conflict Guardrail
        if auto_sync and rom_path and rom_path.is_file():
            try:
                conflict = detect_save_conflict(rom_path, sync_dir=sync_dir)
                if conflict is not None:
                    choice = self._prompt_save_conflict(conflict)
                    if choice is None:
                        return False
                    resolve_save_conflict(conflict, choice, sync_dir=sync_dir)
                run_sync(sync_dir)
            except Exception:
                pass

        # 0c. Clean up any leftover zombie SNI / Archipelago / timer / overlay / snapper processes
        cleanup_stale_processes()

        # 0d. Save Active Session Bundle (using portable logical keys for cross-device resume)
        if rom_path and rom_path.is_file():
            try:
                sess_game = self.selected_game or infer_game_from_rom(rom_path)
                save_active_session_bundle(
                    rom_path=rom_path,
                    game=sess_game,
                    emulator_key=emu_key,
                    pack=pack,
                    msu_choice=msu_choice,
                    ap_room=ap_room,
                    sync_dir=sync_dir,
                )
            except Exception:
                pass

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
                return False
            emu_cmd = [str(SNES9X_BIN)]
            if rom_path and rom_path.is_file():
                emu_cmd.append(str(rom_path))
            subprocess.Popen(emu_cmd, cwd=str(SNES9X_BIN.parent))
        elif emu_key.startswith("retroarch"):
            write_retroarch_rando_cfg(RA_APPEND_CFG, self.prefs)
            plat_slug, core_ext = libretro_buildbot_platform_slug()
            core_map = {
                "retroarch_bsnes_mercury": f"bsnes_mercury_balanced_libretro{core_ext}",
                "retroarch_bsnes": f"bsnes_libretro{core_ext}",
                "retroarch_snes9x": f"snes9x_libretro{core_ext}",
            }
            entry = self._find_catalog_entry(self.selected_game)
            ext_core_map = {
                ".z64": f"mupen64plus_next_libretro{core_ext}",
                ".n64": f"mupen64plus_next_libretro{core_ext}",
                ".v64": f"mupen64plus_next_libretro{core_ext}",
                ".gba": f"mgba_libretro{core_ext}",
                ".nds": f"melonds_libretro{core_ext}",
                ".nes": f"mesen_libretro{core_ext}",
                ".gb": f"gambatte_libretro{core_ext}",
                ".gbc": f"gambatte_libretro{core_ext}",
                ".md": f"genesis_plus_gx_libretro{core_ext}",
                ".gen": f"genesis_plus_gx_libretro{core_ext}",
                ".sms": f"genesis_plus_gx_libretro{core_ext}",
                ".chd": f"swanstation_libretro{core_ext}",
                ".cue": f"swanstation_libretro{core_ext}",
                ".bin": f"swanstation_libretro{core_ext}",
                ".iso": f"swanstation_libretro{core_ext}",
                ".pbp": f"swanstation_libretro{core_ext}",
            }
            rom_ext = rom_path.suffix.lower() if rom_path else ""
            if rom_ext in ext_core_map:
                core_name = ext_core_map[rom_ext]
            elif entry and entry.console != "SNES":
                core_name = default_core_for_game(entry)
                if core_name.endswith(".so") and core_ext != ".so":
                    core_name = core_name[:-3] + core_ext
            else:
                core_name = core_map.get(emu_key, f"bsnes_mercury_balanced_libretro{core_ext}")
            core_path = RA_CORES_DIR / core_name
            if not core_path.is_file():
                # Auto-download missing RetroArch core from Libretro buildbot (Windows, Linux, macOS)
                try:
                    import tempfile as _tf
                    import urllib.request
                    RA_CORES_DIR.mkdir(parents=True, exist_ok=True)
                    tmp_zip = Path(_tf.gettempdir()) / f"{core_name}.zip"
                    url = f"https://buildbot.libretro.com/nightly/{plat_slug}/latest/{core_name}.zip"
                    req = urllib.request.Request(url, headers={"User-Agent": "Rando-Launcher"})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        tmp_zip.write_bytes(resp.read())
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        zf.extractall(RA_CORES_DIR)
                    tmp_zip.unlink(missing_ok=True)
                    if not IS_WINDOWS and core_path.is_file():
                        os.chmod(core_path, 0o755)
                except Exception:
                    pass
            ra_cmd = build_retroarch_launch_cmd(bg_gamepad_input=bool(self.prefs.get("bg_gamepad_input", True)))
            if RA_APPEND_CFG.is_file() and layout_key != "handheld_fullscreen":
                ra_cmd.extend(["--appendconfig", str(RA_APPEND_CFG)])
            if core_path.is_file():
                ra_cmd.extend(["-L", str(core_path)])
            if rom_path and rom_path.is_file():
                ra_cmd.append(str(rom_path))
            if IS_WINDOWS:
                subprocess.Popen(ra_cmd, cwd=str(Path(ra_cmd[0]).parent))
            else:
                ra_env = os.environ.copy()
                if self.prefs.get("bg_gamepad_input", True) and ra_cmd and ra_cmd[0] != "flatpak":
                    ra_env["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
                subprocess.Popen(
                    ra_cmd,
                    env=ra_env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        else:
            bh_cmd = list(BIZHAWK_CMD)
            if rom_path and rom_path.is_file():
                bh_cmd.append(str(rom_path))
            if os.name == "nt":
                subprocess.Popen(bh_cmd, cwd=str(Path(bh_cmd[0]).parent))
            else:
                subprocess.Popen(bh_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        # 4. Hide launcher immediately, wait ~1.5s for RetroArch UDP 55355 to open,
        # then restart SNI fresh + launch PopTracker + Timer + KWin Snapper before exiting.
        self.hide()

        def _finish_launch() -> None:
            import tempfile
            win_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if use_sni and SNI_BIN.is_file():
                try:
                    if IS_WINDOWS:
                        subprocess.run(["taskkill", "/F", "/IM", "sni.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags, timeout=5)
                    else:
                        subprocess.run(["pkill", "-x", "sni"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
                except Exception:
                    pass
                time.sleep(0.2)
                _popen_detached([str(SNI_BIN)], cwd=str(SNI_BIN.parent))
                time.sleep(0.4)

            if ap_room:
                # Auto-start local ArchipelagoServer for Solo / Multi-Game local runs
                srv_file = str(ap_room.get("local_server_file") or "").strip()
                if srv_file and os.path.isfile(srv_file):
                    try:
                        from archipelago_hub import ensure_local_ap_server_running
                        host_str = str(ap_room.get("host") or "localhost:38281")
                        port_num = 38281
                        if ":" in host_str:
                            try:
                                port_num = int(host_str.rsplit(":", 1)[1])
                            except ValueError:
                                port_num = 38281
                        ensure_local_ap_server_running(Path(srv_file), port=port_num)
                        time.sleep(0.8)
                    except Exception:
                        pass

                if ARCHIPELAGO_BIN.is_file():
                    client_kind = str(ap_room.get("ap_client") or "").lower()
                    if not client_kind and rom_path:
                        rext = rom_path.suffix.lower()
                        if rext in (".sfc", ".smc"):
                            client_kind = "sni"
                        elif rext == ".nes" and "zelda" in str(ap_room.get("name", "")).lower():
                            client_kind = "zelda1"
                        else:
                            client_kind = "bizhawk"
                    client_kind = client_kind or "sni"
                    win_clients = {
                        "sni": "ArchipelagoSNIClient.exe",
                        "bizhawk": "ArchipelagoBizHawkClient.exe",
                        "zelda1": "ArchipelagoZelda1Client.exe",
                        "launcher": "ArchipelagoLauncher.exe",
                    }
                    lin_clients = {
                        "sni": "SNI Client",
                        "bizhawk": "BizHawk Client",
                        "zelda1": "Zelda 1 Client",
                        "launcher": "",
                    }
                    if os.name == "nt":
                        cli_exe = ARCHIPELAGO_BIN.parent / win_clients.get(client_kind, "ArchipelagoSNIClient.exe")
                        if not cli_exe.is_file():
                            cli_exe = ARCHIPELAGO_BIN
                        ap_cmd = [str(cli_exe), "--connect", ap_room["host"]]
                    else:
                        sub = lin_clients.get(client_kind, "SNI Client")
                        if sub:
                            ap_cmd = [str(ARCHIPELAGO_BIN), sub, "--", "--connect", ap_room["host"]]
                        else:
                            ap_cmd = [str(ARCHIPELAGO_BIN), "--connect", ap_room["host"]]
                    if ap_room.get("password"):
                        ap_cmd.extend(["--password", ap_room["password"]])
                    _popen_detached(ap_cmd, cwd=str(ARCHIPELAGO_BIN.parent))
                    if ap_room.get("url"):
                        open_path_native(ap_room["url"])

            ov_corner = str(self.prefs.get("ap_overlay_corner", "top_right"))
            ov_dur = str(self.prefs.get("ap_overlay_duration", 6))
            if ap_room and ap_room.get("overlay", True) and ov_corner != "off" and AP_OVERLAY_PATH.is_file():
                geo_ov = compute_geometries(self.screen_w, self.screen_h, layout_key)
                ex, ey, ew, eh = geo_ov["emu"]
                ov_cmd = [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--host",
                    ap_room["host"],
                    "--slot",
                    ap_room["slot"],
                    "--filter",
                    ap_room.get("overlay_filter", "mine"),
                    "--corner",
                    ov_corner,
                    "--duration",
                    ov_dur,
                    "--anchor-left",
                    str(ex),
                    "--anchor-right",
                    str(ex + ew),
                    "--anchor-top",
                    str(ey),
                    "--anchor-bottom",
                    str(ey + eh),
                ]
                if ap_room.get("password"):
                    ov_cmd.extend(["--password", ap_room["password"]])
                _popen_detached(ov_cmd)

            if POPTRACKER_BIN.is_file():
                try:
                    if IS_WINDOWS:
                        subprocess.run(["taskkill", "/IM", "poptracker.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=win_flags, timeout=5)
                        time.sleep(0.25)
                    elif IS_LINUX:
                        terminate_appimage_safely("poptracker", wait_secs=1.5)
                        time.sleep(0.15)
                    elif IS_MACOS:
                        subprocess.run(["pkill", "-fi", "[P]opTracker"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
                        time.sleep(0.2)
                except Exception:
                    pass
                pop_cmd = [str(POPTRACKER_BIN)]
                if not IS_WINDOWS:
                    if pack and pack.get("variant"):
                        pop_cmd.extend(["--pack-variant", pack["variant"]])
                    if pack and pack.get("path"):
                        pop_cmd.append(pack["path"])
                pop_env = os.environ.copy()
                pop_env.pop("VIRTUAL_ENV", None)
                pop_cwd = str(POPTRACKER_BIN.parent) if IS_WINDOWS else str(Path.home())
                with open(os.path.join(tempfile.gettempdir(), "snes-rando-poptracker.log"), "wb") as pop_log:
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
        return True


def _parse_cli_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="rando_launcher",
        description="Rando Launcher — Cross-Platform Multi-Console Randomizer Suite",
    )
    parser.add_argument(
        "--resume-last",
        action="store_true",
        help="Immediately launch your most recent active seed (ideal for Steam Deck / couch shortcuts)",
    )
    parser.add_argument(
        "--close-all",
        action="store_true",
        help="Close emulator, tracker, SNI, overlay, and timer, wait 500ms for SRAM flush, sync saves, and exit",
    )
    parser.add_argument(
        "rom_path",
        nargs="?",
        default=None,
        help="Optional ROM file path to pre-select in the launcher",
    )
    args, _ = parser.parse_known_args(argv)
    return args


def main() -> None:
    cli = _parse_cli_args(sys.argv[1:])

    # Fast headless controller/chord teardown (--close-all)
    if cli.close_all:
        close_all_apps()
        sys.exit(0)

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Rando.Launcher")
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
    app.setDesktopFileName("rando-launcher")
    app.setStyleSheet(DARK_QSS)
    if ICON_PATH.is_file():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    win = SNESRandomizerLauncher(initial_rom=cli.rom_path)
    if cli.resume_last and win._on_resume_last(headless=True):
        rc = app.exec()
    else:
        win.show()
        rc = app.exec()

    # On Linux/Wayland, exit immediately after flushing I/O to avoid the known
    # PySide6/Qt6 Wayland C++ destructor SIGSEGV (KDE DrKonqi crash popup).
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if IS_LINUX:
        os._exit(rc)
    sys.exit(rc)


if __name__ == "__main__":
    main()
