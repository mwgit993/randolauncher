#!/usr/bin/env python3
"""Secondary PySide6 dialogs for Rando Launcher (Seed Roller, History, Archipelago, Sync, Settings)."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from base_rom_vault import BaseRomVaultDialog, SetupChecklistDialog, format_friendly_error
from core.backend import (
    ensure_deck_presets,
    list_msu_packs,
    load_json_file,
    save_json_file,
)
from core.paths import (
    AP_OVERLAY_PATH,
    AP_ROOMS_PATH,
    APP_DIR,
    PREFS_PATH,
    PRESETS_DECK_PATH,
    ROLLER_PATH,
    RUNS_PATH,
    STATE_PATH,
    _popen_detached,
    _win_pythonw,
    open_path_native,
    safe_game_folder_name,
)
from kwin_snap import compute_geometries, detect_screen_size
from rando_sync import DEFAULT_SYNC_DIR, get_syncthing_status, run_sync
from seed_roller import (
    can_roll_game,
    detect_default_base_rom,
    field_visible_in_tier,
    get_roller_spec,
    load_roller_prefs,
    roll_game_seed,
    save_roller_prefs,
)
from ui.theme import (
    EMULATOR_OPTIONS,
    LAYOUT_OPTIONS,
    pick_dir_native,
    pick_file_native,
)

class RollWorker(QObject):
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        game_id: str,
        base_roms: dict[str, str],
        settings_values: dict,
        output_dir: Path,
        file_tag: str = "",
    ) -> None:
        super().__init__()
        self.game_id = game_id
        self.base_roms = base_roms
        self.settings_values = settings_values
        self.output_dir = output_dir
        self.file_tag = file_tag

    def run(self) -> None:
        try:
            data = roll_game_seed(
                game_id=self.game_id,
                base_roms=self.base_roms,
                settings_values=self.settings_values,
                output_dir=self.output_dir,
                file_tag=self.file_tag,
            )
            self.finished.emit(data)
        except Exception as exc:
            self.failed.emit(str(exc))


PLAIN_ENGLISH_TOOLTIPS: dict[str, str] = {
    "progression_balancing": "How strongly Archipelago moves key items earlier so you spend less time stuck waiting. 50 is balanced; 75+ is friendlier for beginners.",
    "accessibility": "Items = every item can be reached. Locations = every chest/check can be reached. Minimal = just enough to beat the game.",
    "mode": "Open starts with Link's House & Sanctuary unlocked right away (easiest for beginners). Standard plays the short Zelda rescue intro first.",
    "goal": "What you need to accomplish to finish the run (e.g., Defeat Ganon, Triforce Hunt).",
    "dungeon_items": "Standard keeps keys & maps inside their own dungeons (easiest). Keysanity shuffles all dungeon keys anywhere in the world.",
    "weapons": "Assured guarantees a sword early. Randomized shuffles swords anywhere in the world. Swordless removes swords entirely.",
    "entrances": "None keeps normal doors (recommended for beginners). Shuffled randomizes where doors and caves lead.",
    "starting_boots": "Start with Pegasus Boots right away so you can dash faster from minute one.",
    "tower_open": "How many Crystals you need to enter Ganon's Tower at the end of the game.",
    "ganon_open": "How many Crystals you need to make Ganon vulnerable in the final fight.",
    "death_link": "If enabled in multiworld, dying kills everyone else with Death Link on. Keep off for relaxed runs.",
    "glitches_required": "No Glitches means the game is 100% beatable with normal intended gameplay.",
    "quickswap": "Press L/R in-game to cycle through inventory items without opening the menu.",
    "msu1_resume": "Remembers where custom soundtrack songs left off when switching screens.",
    "sprite": "Cosmetic character appearance in-game — pick from 500+ community sprites!",
    "hints": "Controls whether in-game telepathic tiles and NPCs give useful item hints.",
}


class ControlsHelpDialog(QDialog):
    """Clean 1-page beginner cheat sheet for Timer, RetroArch, Controller & Archipelago hotkeys."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Controls & Hotkeys — Quick Guide")
        self.setMinimumSize(560, 470)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        intro = QLabel(
            "Everything you need to know while playing. Controllers work automatically when plugged in or paired."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(intro)

        sections = [
            (
                "PLAYING & CLOSING SAFELY",
                "#C4BBFF",
                [
                    ("Purple × next to Timer", "Close Game & All Apps cleanly (waits for your save file to flush & sync)"),
                    ("F1  or  L3 + R3", "Open / close the RetroArch quick menu"),
                    ("Space  (Keyboard)", "Toggle Fast-Forward — press Space once if your game ever runs too fast!"),
                    ("F2  /  F4", "Quick Save State / Load State (RetroArch)"),
                ],
            ),
            (
                "FLOATING TIMER",
                "#4ADE80",
                [
                    ("Click Digits  /  F6  /  Deck R4", "Start or Pause the timer"),
                    ("Double-Click  /  F7  /  Deck R5", "Reset timer back to 00:00"),
                    ("F8  /  Deck L4", "Save finished run to History & Personal Bests"),
                    ("Drag / Right-Click", "Move the timer anywhere or open its quick menu"),
                ],
            ),
            (
                "TRACKER & ARCHIPELAGO",
                "#38BDF8",
                [
                    ("✓  and  ⚡ Badges", "✓ = Map tracker installed  ·  ⚡ = Items auto-check themselves as you play"),
                    ("!hint <item>", "Ask Archipelago where a progression item is located"),
                    ("!missing", "List remaining checks in your world"),
                    ("Solo AP Local Server", "Starts automatically when you click Play — no manual setup needed"),
                ],
            ),
        ]

        for title, color, rows in sections:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #141925; border: 1px solid #263044; border-radius: 9px; }"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 9, 12, 10)
            cl.setSpacing(6)
            hdr = QLabel(title)
            hdr.setStyleSheet(f"color: {color}; font-size: 10.5px; font-weight: 700; letter-spacing: 0.7px; border: none;")
            cl.addWidget(hdr)

            form = QFormLayout()
            form.setSpacing(5)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            for key_txt, desc_txt in rows:
                k_lbl = QLabel(f"<b>{key_txt}</b>")
                k_lbl.setStyleSheet("color: #F4F6FB; font-size: 12px; border: none; min-width: 195px;")
                d_lbl = QLabel(desc_txt)
                d_lbl.setWordWrap(True)
                d_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px; border: none;")
                form.addRow(k_lbl, d_lbl)
            cl.addLayout(form)
            lay.addWidget(card)

        lay.addStretch(1)
        bot = QHBoxLayout()
        bot.addStretch(1)
        btn_ok = QPushButton("Got It")
        btn_ok.setObjectName("Primary")
        btn_ok.clicked.connect(self.accept)
        bot.addWidget(btn_ok)
        lay.addLayout(bot)


class RollSeedDialog(QDialog):
    def __init__(
        self,
        game_id: str,
        game_title: str,
        web_url: str = "",
        web_label: str = "",
        needs_tracker_pack: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        spec = get_roller_spec(game_id)
        if spec is None:
            raise ValueError(f"No seed roller spec for {game_id}")
        self.spec = spec
        self.game_id = game_id
        self.game_title = game_title or spec.title
        self.web_url = web_url
        self.web_label = web_label or "Open Website"
        self.needs_tracker_pack = needs_tracker_pack
        self.rolled_rom: str | None = None
        self.launch_immediately: bool = False
        self.install_tracker_after: bool = False
        self.roller_prefs = load_roller_prefs()
        self.alttp_cfg = ensure_deck_presets() if game_id == "alttp" else {}

        self.setWindowTitle(f"New Seed — {self.spec.title}")
        self.setMinimumSize(620, 560)
        self.resize(660, 660)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        sub = QLabel(self.spec.subtitle)
        sub.setObjectName("Subtitle")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        # Clean Base ROMs status strip
        vault_bar = QFrame()
        vault_bar.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        vb_lay = QHBoxLayout(vault_bar)
        vb_lay.setContentsMargins(10, 7, 10, 7)
        vb_lay.setSpacing(8)
        self.vault_status_lbl = QLabel("")
        self.vault_status_lbl.setWordWrap(True)
        self.vault_status_lbl.setStyleSheet("border: none; font-size: 12px;")
        vb_lay.addWidget(self.vault_status_lbl, 1)
        btn_vault = QPushButton("Clean Base ROMs...")
        btn_vault.clicked.connect(self._open_vault)
        vb_lay.addWidget(btn_vault)
        lay.addWidget(vault_bar)

        self._refresh_vault_status()

        # Quick-Start Style Bar (Beginner Friendly / Standard / Spicy) + Plain-English Summary
        style_card = QFrame()
        style_card.setStyleSheet(
            "QFrame { background-color: #131826; border: 1px solid #2B354B; border-radius: 9px; }"
        )
        st_vlay = QVBoxLayout(style_card)
        st_vlay.setContentsMargins(10, 8, 10, 8)
        st_vlay.setSpacing(5)
        st_row = QHBoxLayout()
        st_row.setSpacing(7)
        st_lbl = QLabel("Quick Style:")
        st_lbl.setStyleSheet("color: #C4BBFF; font-weight: 700; font-size: 12px; border: none;")
        st_row.addWidget(st_lbl)

        style_pill_qss = """
            QPushButton {
                background-color: #1A2133; color: #C2CCE0;
                border: 1px solid #2B354B; border-radius: 6px;
                padding: 4px 10px; font-size: 11.5px; font-weight: 600;
            }
            QPushButton:hover { background-color: #25304A; color: #FFFFFF; border-color: #7C6CF6; }
        """
        for skey, slabel, stip in (
            ("beginner", "Beginner Friendly", "Forgiving defaults, helpful starting gear, standard keys, no glitches"),
            ("standard", "Standard", "Classic balanced randomizer settings"),
            ("spicy", "Spicy / All Shuffled", "More shuffled items, keys, and extra challenge"),
        ):
            sbtn = QPushButton(slabel)
            sbtn.setStyleSheet(style_pill_qss)
            sbtn.setToolTip(stip)
            sbtn.clicked.connect(lambda _=False, k=skey: self._apply_quick_style(k))
            st_row.addWidget(sbtn)
        st_row.addStretch(1)
        st_vlay.addLayout(st_row)

        self.style_summary_lbl = QLabel(
            "New to randomizers? Click 'Beginner Friendly' for a smooth, glitch-free first run — or customize below."
        )
        self.style_summary_lbl.setWordWrap(True)
        self.style_summary_lbl.setStyleSheet("color: #8895B0; font-size: 11.5px; border: none;")
        st_vlay.addWidget(self.style_summary_lbl)
        lay.addWidget(style_card)

        # Options Detail Menu: Few Options | A Bit More | Everything
        detail_bar = QFrame()
        detail_bar.setStyleSheet(
            "QFrame { background-color: #131826; border: 1px solid #2B354B; border-radius: 9px; }"
        )
        db_lay = QHBoxLayout(detail_bar)
        db_lay.setContentsMargins(10, 7, 10, 7)
        db_lay.setSpacing(8)

        db_lbl = QLabel("Options Detail:")
        db_lbl.setStyleSheet("color: #C4BBFF; font-weight: 700; font-size: 12px; border: none;")
        db_lay.addWidget(db_lbl)

        cnt_basic = sum(1 for f in self.spec.fields if field_visible_in_tier(f, "basic"))
        cnt_std = sum(1 for f in self.spec.fields if field_visible_in_tier(f, "standard"))
        cnt_all = len(self.spec.fields)

        self.detail_tier = str(self.roller_prefs.get("detail_tier", "basic"))
        if self.detail_tier not in ("basic", "standard", "all"):
            self.detail_tier = "basic"

        tier_pill_qss = """
            QPushButton {
                background-color: #1A2133;
                color: #A8B3C9;
                border: 1px solid #2B354B;
                border-radius: 6px;
                padding: 5px 11px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #232C44;
                color: #F4F6FB;
            }
            QPushButton:checked {
                background-color: #7C6CF6;
                color: #FFFFFF;
                border-color: #9A8CFF;
            }
        """
        self.tier_group = QButtonGroup(self)
        self.tier_group.setExclusive(True)
        self.tier_buttons: dict[str, QPushButton] = {}
        for tkey, tlabel in (
            ("basic", f"Simple ({cnt_basic})"),
            ("standard", f"More Options ({cnt_std})"),
            ("all", f"All Options ({cnt_all})"),
        ):
            btn = QPushButton(tlabel)
            btn.setCheckable(True)
            btn.setChecked(tkey == self.detail_tier)
            btn.setStyleSheet(tier_pill_qss)
            btn.clicked.connect(lambda _chk, k=tkey: self._set_detail_tier(k))
            self.tier_group.addButton(btn)
            self.tier_buttons[tkey] = btn
            db_lay.addWidget(btn)
        db_lay.addStretch(1)
        lay.addWidget(detail_bar)

        # Scrollable options container with grouped sections
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            """
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: #10141E; width: 10px; border-radius: 5px; margin: 2px;
            }
            QScrollBar::handle:vertical {
                background: #33405E; min-height: 28px; border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover { background: #7C6CF6; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            """
        )
        scroll_inner = QWidget()
        scroll_inner.setStyleSheet("background: transparent;")
        inner_lay = QVBoxLayout(scroll_inner)
        inner_lay.setContentsMargins(2, 2, 8, 4)
        inner_lay.setSpacing(10)

        # For ALTTPR, include a quick Preset picker above the sections
        self.preset_combo: QComboBox | None = None
        self.preset_keys: list[str] = []
        if self.game_id == "alttp":
            p_form = QFormLayout()
            p_form.setSpacing(8)
            p_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.preset_combo = QComboBox()
            for k, v in self.alttp_cfg.get("presets", {}).items():
                self.preset_keys.append(k)
                self.preset_combo.addItem(v.get("label", k))
            self.preset_combo.addItem("Custom Settings")
            self.preset_combo.currentIndexChanged.connect(self._on_alttp_preset_changed)
            p_form.addRow("Quick Preset:", self.preset_combo)
            inner_lay.addLayout(p_form)

        # Group fields by section (preserving first-seen section order)
        saved_vals = self.roller_prefs.get("game_settings", {}).get(self.game_id, {})
        self.field_widgets: dict[str, QWidget] = {}
        self._field_rows: list[tuple[object, QWidget, QWidget | None]] = []
        self._section_frames: list[tuple[QFrame, list[object]]] = []

        sections_order: list[str] = []
        sections_map: dict[str, list] = {}
        for fld in self.spec.fields:
            sec = fld.section or "Core"
            if sec not in sections_map:
                sections_order.append(sec)
                sections_map[sec] = []
            sections_map[sec].append(fld)

        for sec_name in sections_order:
            sec_fields = sections_map[sec_name]
            sec_card = QFrame()
            sec_card.setStyleSheet(
                "QFrame { background-color: #141925; border: 1px solid #242E42; border-radius: 8px; }"
            )
            sec_lay = QVBoxLayout(sec_card)
            sec_lay.setContentsMargins(12, 8, 12, 10)
            sec_lay.setSpacing(6)

            sec_hdr = QLabel(sec_name.upper())
            sec_hdr.setStyleSheet(
                "color: #9AA7C2; font-size: 10.5px; font-weight: 700; letter-spacing: 0.7px; border: none;"
            )
            sec_lay.addWidget(sec_hdr)

            sec_form = QFormLayout()
            sec_form.setSpacing(7)
            sec_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            for fld in sec_fields:
                val = saved_vals.get(fld.key, fld.default)
                if self.game_id == "alttp" and fld.key == "sprite" and fld.key not in saved_vals:
                    val = self.alttp_cfg.get("default_sprite", fld.default)

                tip_text = fld.tooltip or PLAIN_ENGLISH_TOOLTIPS.get(fld.key, "")
                lbl_widget: QWidget | None = None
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
                    elif cb.isEditable():
                        cb.setCurrentText(str(val))
                    if tip_text:
                        cb.setToolTip(tip_text)
                    lbl_widget = QLabel(fld.label)
                    lbl_widget.setStyleSheet("border: none;")
                    if tip_text:
                        lbl_widget.setToolTip(tip_text)
                    sec_form.addRow(lbl_widget, cb)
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
                    if tip_text:
                        sb.setToolTip(tip_text)
                    lbl_widget = QLabel(fld.label)
                    lbl_widget.setStyleSheet("border: none;")
                    if tip_text:
                        lbl_widget.setToolTip(tip_text)
                    sec_form.addRow(lbl_widget, sb)
                    widget = sb
                elif fld.kind == "bool":
                    chk = QCheckBox(fld.label)
                    chk.setChecked(bool(val))
                    if tip_text:
                        chk.setToolTip(tip_text)
                    sec_form.addRow("", chk)
                    widget = chk
                else:
                    le = QLineEdit(str(val if val is not None else fld.default))
                    if tip_text:
                        le.setToolTip(tip_text)
                    lbl_widget = QLabel(fld.label)
                    lbl_widget.setStyleSheet("border: none;")
                    if tip_text:
                        lbl_widget.setToolTip(tip_text)
                    sec_form.addRow(lbl_widget, le)
                    widget = le

                self.field_widgets[fld.key] = widget
                self._field_rows.append((fld, widget, lbl_widget))

            sec_lay.addLayout(sec_form)
            inner_lay.addWidget(sec_card)
            self._section_frames.append((sec_card, sec_fields))

        inner_lay.addStretch(1)
        scroll.setWidget(scroll_inner)
        lay.addWidget(scroll, 1)

        if self.game_id == "alttp" and self.preset_combo is not None and not saved_vals and self.preset_keys:
            self._on_alttp_preset_changed(0)

        self._apply_detail_tier()

        self.chk_auto_tracker: QCheckBox | None = None
        if self.needs_tracker_pack:
            self.chk_auto_tracker = QCheckBox(f"Also auto-install the PopTracker map pack for {self.spec.title}")
            self.chk_auto_tracker.setChecked(True)
            self.chk_auto_tracker.setStyleSheet("color: #C4BBFF; font-size: 12px;")
            lay.addWidget(self.chk_auto_tracker)

        self.status_lbl = QLabel(f"Saves into {APP_DIR / safe_game_folder_name(self.game_title)}")
        self.status_lbl.setObjectName("Subtitle")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        if self.web_url:
            btn_web = QPushButton(f"{self.web_label} ↗")
            btn_web.setToolTip(self.web_url)
            btn_web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.web_url)))
            btns.addWidget(btn_web)
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.setToolTip("Reset all options for this game back to their defaults")
        btn_reset.clicked.connect(self._reset_defaults)
        btns.addWidget(btn_reset)
        btns.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_roll = QPushButton("Roll && Patch Seed")
        self.btn_roll.setObjectName("Primary")
        self.btn_roll.clicked.connect(self._start_roll)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_roll)
        lay.addLayout(btns)

    def _set_detail_tier(self, tier: str) -> None:
        self.detail_tier = tier
        self.roller_prefs["detail_tier"] = tier
        try:
            save_roller_prefs(self.roller_prefs)
        except Exception:
            pass
        self._apply_detail_tier()

    def _apply_detail_tier(self) -> None:
        for fld, widget, lbl_widget in self._field_rows:
            vis = field_visible_in_tier(fld, self.detail_tier)
            widget.setVisible(vis)
            if lbl_widget is not None:
                lbl_widget.setVisible(vis)
        for sec_card, sec_fields in self._section_frames:
            any_vis = any(field_visible_in_tier(f, self.detail_tier) for f in sec_fields)
            sec_card.setVisible(any_vis)

    def _set_widget_value(self, key: str, value) -> bool:
        w = self.field_widgets.get(key)
        if w is None:
            return False
        if isinstance(w, QComboBox):
            ci = w.findData(str(value))
            if ci >= 0:
                w.setCurrentIndex(ci)
                return True
            return False
        if isinstance(w, QSpinBox):
            try:
                w.setValue(max(w.minimum(), min(w.maximum(), int(value))))
                return True
            except (TypeError, ValueError):
                return False
        if isinstance(w, QCheckBox):
            w.setChecked(bool(value))
            return True
        if isinstance(w, QLineEdit):
            w.setText(str(value))
            return True
        return False

    def _apply_quick_style(self, style: str) -> None:
        self._reset_defaults()
        if style == "beginner":
            overrides = {
                "mode": "open",
                "dungeon_items": "standard",
                "weapons": "assured",
                "entrances": "none",
                "starting_boots": True,
                "progression_balancing": 75,
                "accessibility": "items",
                "death_link": False,
                "glitches_required": "no_glitches",
                "hints": "on",
                "tower_open": 5,
                "ganon_open": 7,
                "preset": "newbie",
            }
            for k, v in overrides.items():
                self._set_widget_value(k, v)
            self.style_summary_lbl.setStyleSheet("color: #4ADE80; font-size: 11.5px; border: none;")
            self.style_summary_lbl.setText(
                "✓ Beginner Friendly applied: forgiving progression, standard dungeon keys, helpful starting gear, and no glitches."
            )
        elif style == "standard":
            overrides = {
                "mode": "open",
                "dungeon_items": "standard",
                "weapons": "randomized",
                "entrances": "none",
                "progression_balancing": 50,
                "accessibility": "items",
                "death_link": False,
                "preset": "regular",
            }
            for k, v in overrides.items():
                self._set_widget_value(k, v)
            self.style_summary_lbl.setStyleSheet("color: #C4BBFF; font-size: 11.5px; border: none;")
            self.style_summary_lbl.setText(
                "✓ Standard applied: classic community randomizer ruleset with balanced item placement."
            )
        else:  # spicy
            overrides = {
                "mode": "open",
                "dungeon_items": "full",
                "weapons": "randomized",
                "progression_balancing": 25,
                "accessibility": "locations",
                "preset": "veteran",
            }
            for k, v in overrides.items():
                self._set_widget_value(k, v)
            self.style_summary_lbl.setStyleSheet("color: #FBBF24; font-size: 11.5px; border: none;")
            self.style_summary_lbl.setText(
                "✓ Spicy / All Shuffled applied: keys & extra progression shuffled wider for a bigger puzzle!"
            )

    def _reset_defaults(self) -> None:
        for fld in self.spec.fields:
            w = self.field_widgets.get(fld.key)
            if isinstance(w, QComboBox):
                ci = w.findData(str(fld.default))
                if ci >= 0:
                    w.setCurrentIndex(ci)
            elif isinstance(w, QSpinBox):
                w.setValue(int(fld.default))
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(fld.default))
            elif isinstance(w, QLineEdit):
                w.setText(str(fld.default))

    def _on_alttp_preset_changed(self, idx: int) -> None:
        if not (0 <= idx < len(self.preset_keys)):
            return
        preset = self.alttp_cfg.get("presets", {}).get(self.preset_keys[idx], {})
        if not preset:
            return
        for key in ("mode", "goal", "dungeon_items", "weapons"):
            w = self.field_widgets.get(key)
            if isinstance(w, QComboBox) and key in preset:
                ci = w.findData(str(preset[key]))
                if ci >= 0:
                    w.setCurrentIndex(ci)
        for key in ("tower_open", "ganon_open"):
            w = self.field_widgets.get(key)
            if isinstance(w, QSpinBox) and key in preset:
                try:
                    w.setValue(int(preset[key]))
                except (TypeError, ValueError):
                    pass
        w_boots = self.field_widgets.get("starting_boots")
        if isinstance(w_boots, QCheckBox) and "starting_boots" in preset:
            w_boots.setChecked(bool(preset["starting_boots"]))

    def _resolve_base_roms(self) -> tuple[dict[str, str], list]:
        self.roller_prefs = load_roller_prefs()
        found: dict[str, str] = {}
        missing = []
        for req in self.spec.rom_requirements:
            rp = detect_default_base_rom(req, self.roller_prefs).strip()
            if rp and os.path.isfile(rp):
                found[req.key] = rp
            else:
                missing.append(req)
        return found, missing

    def _refresh_vault_status(self) -> None:
        found, missing = self._resolve_base_roms()
        if not missing:
            names = ", ".join(Path(p).name for p in found.values())
            self.vault_status_lbl.setStyleSheet("color: #4ADE80; font-weight: 600; font-size: 12px; border: none;")
            self.vault_status_lbl.setText(f"✓ Base ROM ready: {names}")
        else:
            need = ", ".join(r.label.rstrip(":") for r in missing)
            self.vault_status_lbl.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 12px; border: none;")
            self.vault_status_lbl.setText(f"⚠ Base ROM not linked yet: {need}")

    def _open_vault(self) -> None:
        _found, missing = self._resolve_base_roms()
        focus_key = missing[0].key if missing else (self.spec.rom_requirements[0].key if self.spec.rom_requirements else "")
        BaseRomVaultDialog(focus_key=focus_key, parent=self).exec()
        self._refresh_vault_status()

    def _collect_settings(self) -> dict:
        out: dict = {}
        for fld in self.spec.fields:
            w = self.field_widgets[fld.key]
            if isinstance(w, QComboBox):
                cdata = w.currentData()
                if cdata is None and w.isEditable():
                    txt = w.currentText().strip()
                    idx = w.findText(txt, Qt.MatchFlag.MatchFixedString)
                    out[fld.key] = w.itemData(idx) if idx >= 0 else txt
                else:
                    out[fld.key] = cdata
            elif isinstance(w, QSpinBox):
                out[fld.key] = w.value()
            elif isinstance(w, QCheckBox):
                out[fld.key] = w.isChecked()
            elif isinstance(w, QLineEdit):
                out[fld.key] = w.text().strip()
        return out

    def _start_roll(self) -> None:
        base_roms, missing = self._resolve_base_roms()
        if missing:
            ans = QMessageBox.question(
                self,
                "Base ROM Required",
                f"To roll {self.spec.title}, link your clean {missing[0].label.rstrip(':')} in the Base ROM Vault once.\n\n"
                "Open Base ROM Vault now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._open_vault()
                base_roms, missing = self._resolve_base_roms()
            if missing:
                return

        settings_values = self._collect_settings()

        # Persist base ROMs & game settings for next time
        self.roller_prefs.setdefault("base_roms", {}).update(base_roms)
        self.roller_prefs.setdefault("game_settings", {})[self.game_id] = settings_values
        save_roller_prefs(self.roller_prefs)

        out_dir = APP_DIR / safe_game_folder_name(self.game_title)
        file_tag = ""
        if self.game_id == "alttp":
            self.alttp_cfg["base_rom"] = base_roms["alttp_jp"]
            self.alttp_cfg["default_sprite"] = settings_values.get("sprite") or "Celes"
            self.alttp_cfg["default_quickswap"] = bool(settings_values.get("quickswap", True))
            self.alttp_cfg["default_msu1_resume"] = bool(settings_values.get("msu1_resume", True))
            self.alttp_cfg["output_dir"] = str(out_dir)
            save_json_file(PRESETS_DECK_PATH, self.alttp_cfg)
            if self.preset_combo is not None and 0 <= self.preset_combo.currentIndex() < len(self.preset_keys):
                pk = self.preset_keys[self.preset_combo.currentIndex()]
                file_tag = self.alttp_cfg.get("presets", {}).get(pk, {}).get("file_tag", "")

        self.btn_roll.setEnabled(False)
        if self.spec.backend == "alttpr":
            self.status_lbl.setText("Rolling seed on alttpr.com and patching ROM... (10-20s)")
        elif self.spec.backend == "varia":
            self.status_lbl.setText("Rolling seed on VARIA Randomizer and applying IPS patch... (5-15s)")
        else:
            self.status_lbl.setText(f"Generating solo {self.spec.title} seed via Archipelago and patching ROM...")

        self.worker = RollWorker(
            game_id=self.game_id,
            base_roms=base_roms,
            settings_values=settings_values,
            output_dir=out_dir,
            file_tag=file_tag,
        )
        self.worker.finished.connect(self._on_done)
        self.worker.failed.connect(self._on_err)
        threading.Thread(target=self.worker.run, daemon=True).start()

    def _on_done(self, data: dict) -> None:
        self.rolled_rom = data.get("rom_path")
        self.install_tracker_after = bool(self.chk_auto_tracker and self.chk_auto_tracker.isChecked())
        lines = [f"<b>Ready to play!</b>", f"Saved: {data.get('filename')}"]
        if data.get("hash"):
            lines.append(f"Seed / Hash: {data.get('hash')}")
        if data.get("summary"):
            lines.append(data["summary"])
        if data.get("url"):
            lines.append(f"Permalink: {data.get('url')}")
        box = QMessageBox(self)
        box.setWindowTitle("Seed Rolled!")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("<br>".join(lines))
        btn_play = box.addButton("Launch Now ▶", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Done", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_play)
        box.exec()
        self.launch_immediately = (box.clickedButton() == btn_play)
        self.accept()

    def _on_err(self, msg: str) -> None:
        self.btn_roll.setEnabled(True)
        self.status_lbl.setText("Error rolling seed.")
        friendly, action = format_friendly_error(msg)
        box = QMessageBox(self)
        box.setWindowTitle("Couldn't Roll Seed")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(friendly)
        if friendly != msg:
            box.setDetailedText(msg)
        btn_fix = None
        if action == "setup":
            btn_fix = box.addButton("Open Setup Check", QMessageBox.ButtonRole.ActionRole)
        elif action == "vault":
            btn_fix = box.addButton("Open Clean Base ROMs", QMessageBox.ButtonRole.ActionRole)
        box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if btn_fix is not None and box.clickedButton() == btn_fix:
            if action == "setup":
                SetupChecklistDialog(self).exec()
            elif action == "vault":
                self._open_vault()


class HistoryDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Run History & PB Tracker")
        self.resize(700, 480)
        self.runs = load_json_file(RUNS_PATH, [])
        self.in_progress = load_json_file(STATE_PATH, {})
        if not isinstance(self.in_progress, dict):
            self.in_progress = {}

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # In-Progress Timers section (synced across devices via timer-state.json)
        if self.in_progress:
            ip_card = QFrame()
            ip_card.setStyleSheet(
                "QFrame { background-color: #161B26; border: 1px solid #3B3363; border-radius: 8px; }"
            )
            ip_lay = QVBoxLayout(ip_card)
            ip_lay.setContentsMargins(12, 8, 12, 8)
            ip_lay.setSpacing(4)
            ip_hdr = QLabel("IN-PROGRESS TIMERS  (synced across devices)")
            ip_hdr.setStyleSheet("color: #FBBF24; font-size: 10.5px; font-weight: 700; letter-spacing: 0.5px; border: none;")
            ip_lay.addWidget(ip_hdr)
            for seed, info in sorted(
                self.in_progress.items(),
                key=lambda kv: str(kv[1].get("updated", "")) if isinstance(kv[1], dict) else "",
                reverse=True,
            ):
                if not isinstance(info, dict):
                    continue
                t_str = info.get("formatted") or f"{int(info.get('seconds', 0)) // 60:02d}:{int(info.get('seconds', 0)) % 60:02d}"
                g_str = info.get("game", "SNES")
                u_str = info.get("updated", "")
                row_lbl = QLabel(f"<b>{t_str}</b>  ·  [{g_str}]  {seed}  <span style='color:#8895B0;'>(saved {u_str})</span>")
                row_lbl.setStyleSheet("color: #EAECEF; font-size: 12px; border: none;")
                ip_lay.addWidget(row_lbl)
            lay.addWidget(ip_card)

        top = QHBoxLayout()
        top.addWidget(QLabel("Filter Game:"))
        self.game_combo = QComboBox()
        games = ["All Games"] + sorted({r.get("game", "Unknown") for r in self.runs})
        self.game_combo.addItems(games)
        self.game_combo.currentTextChanged.connect(self._refresh)
        top.addWidget(self.game_combo)
        top.addStretch(1)
        self.stats_lbl = QLabel("")
        self.stats_lbl.setObjectName("FieldLabel")
        top.addWidget(self.stats_lbl)
        lay.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Game", "Seed", "Time"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        self._refresh()

    def _refresh(self) -> None:
        filt = self.game_combo.currentText()
        items = [r for r in self.runs if filt == "All Games" or r.get("game") == filt]
        items = list(reversed(items))
        self.table.setRowCount(len(items))
        secs = [int(r.get("seconds", 0)) for r in items if int(r.get("seconds", 0)) > 0]
        if secs:
            pb = min(secs)
            avg = sum(secs) // len(secs)
            def fmt(s):
                h, m, sc = s // 3600, (s % 3600) // 60, s % 60
                return f"{h}:{m:02d}:{sc:02d}" if h else f"{m:02d}:{sc:02d}"
            self.stats_lbl.setText(f"Runs: {len(items)}  ·  PB: {fmt(pb)}  ·  Avg: {fmt(avg)}")
        else:
            self.stats_lbl.setText(f"Runs: {len(items)}")

        for row, r in enumerate(items):
            self.table.setItem(row, 0, QTableWidgetItem(str(r.get("date", ""))))
            self.table.setItem(row, 1, QTableWidgetItem(str(r.get("game", ""))))
            self.table.setItem(row, 2, QTableWidgetItem(str(r.get("seed", ""))))
            self.table.setItem(row, 3, QTableWidgetItem(str(r.get("time", ""))))


class ArchipelagoDialog(QDialog):
    def __init__(self, packs: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Archipelago Multiworld Quick-Launcher")
        self.resize(620, 440)
        self.packs = packs
        self.rooms: list[dict] = load_json_file(AP_ROOMS_PATH, [])
        self.selected_room: dict | None = None

        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Saved Room:"))
        self.room_combo = QComboBox()
        self.room_combo.currentIndexChanged.connect(self._load_selected)
        top.addWidget(self.room_combo, 1)
        btn_new = QPushButton("+ New")
        btn_new.clicked.connect(self._new_room)
        btn_del = QPushButton("Delete")
        btn_del.clicked.connect(self._delete_room)
        top.addWidget(btn_new)
        top.addWidget(btn_del)
        lay.addLayout(top)

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("archipelago.gg:38281")
        self.slot_edit = QLineEdit()
        self.pw_edit = QLineEdit()
        self.pw_edit.setPlaceholderText("Optional")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Optional Web Room / Tracker URL (opens in browser)")

        rom_row = QHBoxLayout()
        self.rom_edit = QLineEdit()
        btn_rom = QPushButton("Browse...")
        btn_rom.clicked.connect(self._browse_rom)
        rom_row.addWidget(self.rom_edit, 1)
        rom_row.addWidget(btn_rom)

        self.pack_combo = QComboBox()
        for p in self.packs:
            self.pack_combo.addItem(p["label"])

        self.msu_combo = QComboBox()
        self.msu_combo.addItem("None")
        self.msu_combo.addItem("Random Installed Pack")
        for mp in list_msu_packs():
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
        form.addRow("Slot Name:", self.slot_edit)
        form.addRow("Password:", self.pw_edit)
        form.addRow("ROM File:", rom_row)
        form.addRow("AP PopTracker Pack:", self.pack_combo)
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

        self._rebuild_combo()

    def _rebuild_combo(self) -> None:
        self.room_combo.blockSignals(True)
        self.room_combo.clear()
        for r in self.rooms:
            self.room_combo.addItem(r.get("name") or r.get("host", "Unnamed Room"))
        self.room_combo.blockSignals(False)
        if self.rooms:
            self.room_combo.setCurrentIndex(0)
            self._load_selected(0)

    def _load_selected(self, idx: int) -> None:
        if not (0 <= idx < len(self.rooms)):
            return
        r = self.rooms[idx]
        self.name_edit.setText(r.get("name", ""))
        self.host_edit.setText(r.get("host", ""))
        self.slot_edit.setText(r.get("slot", ""))
        self.pw_edit.setText(r.get("password", ""))
        self.rom_edit.setText(r.get("rom", ""))
        self.url_edit.setText(r.get("url", ""))
        p_label = r.get("pack_label", "")
        pi = self.pack_combo.findText(p_label)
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
        self.name_edit.clear()
        self.host_edit.clear()
        self.slot_edit.clear()
        self.pw_edit.clear()
        self.rom_edit.clear()
        self.url_edit.clear()
        self.name_edit.setFocus()

    def _delete_room(self) -> None:
        idx = self.room_combo.currentIndex()
        if 0 <= idx < len(self.rooms):
            self.rooms.pop(idx)
            save_json_file(AP_ROOMS_PATH, self.rooms)
            self._rebuild_combo()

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
            _popen_detached(
                [
                    _win_pythonw(),
                    str(AP_OVERLAY_PATH),
                    "--test",
                    "--anchor-right",
                    str(geo["emu"][0] + geo["emu"][2]),
                    "--anchor-top",
                    str(geo["emu"][1]),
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
        save_json_file(AP_ROOMS_PATH, self.rooms)
        self._rebuild_combo()
        idx = next((i for i, r in enumerate(self.rooms) if r.get("name") == room["name"]), 0)
        self.room_combo.setCurrentIndex(idx)
        return room

    def _launch_room(self) -> None:
        room = self._save_room()
        if not room["host"] or not room["slot"]:
            QMessageBox.warning(self, "Missing Fields", "Please enter both Host:Port and Slot Name.")
            return
        self.selected_room = room
        self.accept()


class SyncDialog(QDialog):
    def __init__(self, prefs: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ROM & Save Sync")
        self.setMinimumWidth(560)
        self.prefs = prefs
        self.synced = False

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        info = QLabel(
            "Keep your randomizer ROMs, RetroArch saves (.srm), Run History, Timer State, "
            "and Archipelago rooms in sync across devices using ONE folder (Syncthing, Google Drive, OneDrive, or USB)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(prefs.get("sync_dir") or DEFAULT_SYNC_DIR))
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_dir)
        btn_open = QPushButton("Open")
        btn_open.clicked.connect(lambda: open_path_native(self.dir_edit.text().strip() or str(DEFAULT_SYNC_DIR)))
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(btn_browse)
        dir_row.addWidget(btn_open)
        form.addRow("Sync Folder:", dir_row)

        self.auto_chk = QCheckBox("Auto-sync when Launcher opens and when games close")
        self.auto_chk.setChecked(bool(prefs.get("auto_sync", True)))
        form.addRow("", self.auto_chk)

        # Syncthing live status & one-click Device ID copy
        st = get_syncthing_status()
        if st["running"] and st["device_id"]:
            st_text = f"Running  ·  {st['peers']} connected peer(s)"
            st_color = "#4ADE80"
        elif st["installed"]:
            st_text = "Installed (not running)"
            st_color = "#FBBF24"
        else:
            st_text = "Not installed (you can still use any cloud folder)"
            st_color = "#9AA7C2"

        lbl_st = QLabel(st_text)
        lbl_st.setStyleSheet(f"color: {st_color}; font-weight: 600;")
        form.addRow("Syncthing:", lbl_st)

        if st["device_id"]:
            id_row = QHBoxLayout()
            self.id_edit = QLineEdit(st["device_id"])
            self.id_edit.setReadOnly(True)
            btn_copy = QPushButton("Copy ID")
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(st["device_id"]))
            btn_ui = QPushButton("Web UI")
            btn_ui.clicked.connect(lambda: open_path_native(st["gui_url"]))
            id_row.addWidget(self.id_edit, 1)
            id_row.addWidget(btn_copy)
            id_row.addWidget(btn_ui)
            form.addRow("Device ID:", id_row)

        lay.addLayout(form)

        self.status_lbl = QLabel("Ready — newest-wins sync with automatic .bak save backups.")
        self.status_lbl.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self._save_and_close)
        btn_sync = QPushButton("Sync Now")
        btn_sync.setObjectName("Primary")
        btn_sync.clicked.connect(self._do_sync)
        btns.addWidget(btn_close)
        btns.addWidget(btn_sync)
        lay.addLayout(btns)

    def _browse_dir(self) -> None:
        d = pick_dir_native(self, "Choose Sync Folder", self.dir_edit.text().strip() or str(Path.home()))
        if d:
            self.dir_edit.setText(d)

    def _save_settings(self) -> Path:
        sdir = Path(self.dir_edit.text().strip() or str(DEFAULT_SYNC_DIR)).expanduser()
        self.prefs["sync_dir"] = str(sdir)
        self.prefs["sync_enabled"] = True
        self.prefs["auto_sync"] = self.auto_chk.isChecked()
        save_json_file(PREFS_PATH, self.prefs)
        return sdir

    def _do_sync(self) -> None:
        sdir = self._save_settings()
        rep = run_sync(sdir)
        self.synced = True
        if rep.errors:
            self.status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            self.status_lbl.setText(f"{rep.summary()}  (Errors: {'; '.join(rep.errors[:2])})")
        else:
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.status_lbl.setText(f"Synced cleanly!  {rep.summary()}")

    def _save_and_close(self) -> None:
        self._save_settings()
        self.accept()


class SettingsDialog(QDialog):
    """Setup & preferences dialog (Emulator, Layout, Split Barrier, Sync, Timer/SNI/Borderless toggles)."""

    def __init__(self, prefs: dict, on_edit_split, on_open_sync, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Launcher Settings")
        self.setMinimumWidth(540)
        self.prefs = prefs
        self.on_edit_split = on_edit_split
        self.on_open_sync = on_open_sync

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        info = QLabel("Configure your emulator, screen layout, sync, and auto-tracking once—they stay saved for every launch.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #9AA7C2; font-size: 12px;")
        lay.addWidget(info)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.emu_combo = QComboBox()
        emu_key = prefs.get("emulator", "retroarch_bsnes_mercury")
        for i, (k, label) in enumerate(EMULATOR_OPTIONS):
            self.emu_combo.addItem(label, k)
            if k == emu_key:
                self.emu_combo.setCurrentIndex(i)
        form.addRow("Emulator:", self.emu_combo)

        self.layout_combo = QComboBox()
        lay_key = prefs.get("layout", "auto")
        for i, (k, label) in enumerate(LAYOUT_OPTIONS):
            self.layout_combo.addItem(label, k)
            if k == lay_key:
                self.layout_combo.setCurrentIndex(i)
        form.addRow("Window Layout:", self.layout_combo)

        split_row = QHBoxLayout()
        ratio = float(prefs.get("emu_split_ratio", 0.631))
        self.split_lbl = QLabel(f"Game {round(ratio * 100)}%  |  Tracker {round((1.0 - ratio) * 100)}%")
        self.split_lbl.setStyleSheet("color: #C4BBFF; font-weight: 600;")
        btn_split = QPushButton("Edit Split Barrier...")
        btn_split.clicked.connect(self._launch_split_editor)
        split_row.addWidget(self.split_lbl, 1)
        split_row.addWidget(btn_split)
        form.addRow("Screen Split:", split_row)

        sync_row = QHBoxLayout()
        st = get_syncthing_status()
        sync_txt = f"Syncthing active · {st['peers']} peer(s)" if st["running"] else "Configure folder / Syncthing"
        lbl_sync = QLabel(sync_txt)
        lbl_sync.setStyleSheet(f"color: {'#4ADE80' if st['running'] else '#9AA7C2'}; font-weight: 600;")
        btn_sync = QPushButton("ROM && Save Sync...")
        btn_sync.clicked.connect(self._launch_sync)
        lay.addLayout(form)

        self.chk_timer = QCheckBox("Launch transparent floating timer (Tap/F6 Start·Pause · F7 Reset · F8 Save)")
        self.chk_timer.setChecked(bool(prefs.get("launch_timer", True)))
        self.chk_sni = QCheckBox("Enable SNES Auto-Tracking (SNI)")
        self.chk_sni.setChecked(bool(prefs.get("enable_sni", True)))
        self.chk_borderless = QCheckBox("Borderless fullscreen (hide KDE taskbar)")
        self.chk_borderless.setChecked(bool(prefs.get("borderless", True)))
        lay.addWidget(self.chk_timer)
        lay.addWidget(self.chk_sni)
        lay.addWidget(self.chk_borderless)

        sync_on = bool(prefs.get("sync_enabled", bool(prefs.get("sync_dir"))))
        self.chk_sync_enabled = QCheckBox("Enable Cross-Device ROM && Save Sync (Syncthing / Cloud Folder)")
        self.chk_sync_enabled.setChecked(sync_on)
        lay.addWidget(self.chk_sync_enabled)

        self.sync_panel = QFrame()
        self.sync_panel.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        sp_lay = QHBoxLayout(self.sync_panel)
        sp_lay.setContentsMargins(10, 8, 10, 8)
        sp_lay.addWidget(lbl_sync, 1)
        sp_lay.addWidget(btn_sync)
        self.sync_panel.setVisible(sync_on)
        lay.addWidget(self.sync_panel)
        self.chk_sync_enabled.toggled.connect(self._on_sync_toggled)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

    def _launch_split_editor(self) -> None:
        self.accept()
        self.on_edit_split()

    def _launch_sync(self) -> None:
        self.on_open_sync()

    def _on_sync_toggled(self, checked: bool) -> None:
        self.sync_panel.setVisible(checked)
        self.prefs["sync_enabled"] = checked
        if checked:
            self.prefs.setdefault("auto_sync", True)
            self._launch_sync()

    def _save(self) -> None:
        self.prefs["emulator"] = self.emu_combo.currentData() or "retroarch_bsnes_mercury"
        self.prefs["layout"] = self.layout_combo.currentData() or "auto"
        self.prefs["launch_timer"] = self.chk_timer.isChecked()
        self.prefs["enable_sni"] = self.chk_sni.isChecked()
        self.prefs["borderless"] = self.chk_borderless.isChecked()
        self.prefs["sync_enabled"] = self.chk_sync_enabled.isChecked()
        if not self.prefs["sync_enabled"]:
            self.prefs["auto_sync"] = False
        save_json_file(PREFS_PATH, self.prefs)
        self.accept()


