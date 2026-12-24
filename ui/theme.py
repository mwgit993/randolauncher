#!/usr/bin/env python3
"""Dark obsidian / SNES-indigo Qt6 theme, layout/emulator options, and native file pickers."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_CHEVRON_DOWN_URL = (_ASSETS_DIR / "chevron-down.svg").as_posix()
_CHEVRON_UP_URL = (_ASSETS_DIR / "chevron-up.svg").as_posix()

LAYOUT_OPTIONS = [
    ("auto", "Auto (PopTracker Left 39% | Game Right 61%)"),
    ("handheld_tracker_left", "Handheld Split — PopTracker Left (376) | Emulator Right (904)"),
    ("handheld_emu_left", "Handheld Split — Emulator Left (904) | PopTracker Right (376)"),
    ("docked_emu_left", "Docked Side-by-Side — Emulator Left (61%) | PopTracker Right (39%)"),
    ("docked_tracker_left", "Docked Side-by-Side — PopTracker Left (39%) | Emulator Right (61%)"),
    ("handheld_fullscreen", "Handheld Fullscreen + Quick-Switch (1280×800 Emu, Tracker behind)"),
    ("split_50_tracker_left", "50 / 50 Split — PopTracker Left | Emulator Right"),
    ("split_50_emu_left", "50 / 50 Split — Emulator Left | PopTracker Right"),
]

EMULATOR_OPTIONS = (
    [
        ("retroarch_bsnes_mercury", "RetroArch — bsnes-mercury (SNI Auto-Tracking, Recommended)"),
        ("retroarch_bsnes", "RetroArch — bsnes"),
        ("retroarch_snes9x", "RetroArch — snes9x"),
        ("snes9x_nwa", "Snes9x-nwa (Alternative)"),
        ("bizhawk", "BizHawk"),
    ]
    if os.name == "nt"
    else (
        [
            ("retroarch_bsnes_mercury", "RetroArch — bsnes-mercury (SNI Auto-Tracking, Recommended)"),
            ("retroarch_bsnes", "RetroArch — bsnes"),
            ("retroarch_snes9x", "RetroArch — snes9x"),
            ("bizhawk", "BizHawk"),
        ]
        if sys.platform == "darwin"
        else [
            ("retroarch_bsnes_mercury", "RetroArch — bsnes-mercury (SNI Auto-Tracking, Recommended)"),
            ("retroarch_bsnes", "RetroArch — bsnes"),
            ("retroarch_snes9x", "RetroArch — snes9x"),
            ("bizhawk", "BizHawk (Distrobox)"),
        ]
    )
)

DARK_QSS = """
* {
    outline: none;
}
QWidget {
    background-color: #0E1118;
    color: #EAECEF;
    font-family: "Noto Sans", "DejaVu Sans", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #161B26;
    border: 1px solid #263044;
    border-radius: 12px;
}
QLabel {
    background-color: transparent;
}
QLabel#Title {
    font-size: 19px;
    font-weight: 700;
    color: #F4F6FB;
    letter-spacing: 0.2px;
}
QLabel#Subtitle {
    font-size: 11px;
    color: #8895B0;
}
QLabel#FieldLabel {
    color: #AEB9CE;
    font-weight: 600;
    font-size: 12px;
    padding-right: 4px;
}
QComboBox, QLineEdit, QSpinBox {
    background-color: #10141E;
    color: #EEF1F8;
    border: 1px solid #2B354B;
    border-radius: 8px;
    padding: 7px 11px;
    min-height: 22px;
}
QSpinBox {
    padding-right: 30px;
}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QComboBox:focus, QLineEdit:focus, QSpinBox:focus {
    border-color: #8B7CF6;
    background-color: #131825;
}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {
    background-color: #0D1018;
    color: #556078;
    border: 1px solid #1E2536;
}
QComboBox::drop-down {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 28px;
    border-left: 1px solid #232C3F;
    border-top-right-radius: 7px;
    border-bottom-right-radius: 7px;
    background-color: #171D2B;
}
QComboBox::drop-down:hover {
    background-color: #242D44;
}
QComboBox::down-arrow {
    image: url("__CHEVRON_DOWN__");
    width: 12px;
    height: 12px;
}
QSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 26px;
    border-left: 1px solid #232C3F;
    border-bottom: 1px solid #232C3F;
    border-top-right-radius: 7px;
    background-color: #171D2B;
}
QSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 26px;
    border-left: 1px solid #232C3F;
    border-bottom-right-radius: 7px;
    background-color: #171D2B;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background-color: #242D44;
}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
    background-color: #7C6CF6;
}
QSpinBox::up-arrow {
    image: url("__CHEVRON_UP__");
    width: 10px;
    height: 10px;
}
QSpinBox::down-arrow {
    image: url("__CHEVRON_DOWN__");
    width: 10px;
    height: 10px;
}
QComboBox QAbstractItemView {
    background-color: #161B26;
    color: #EEF1F8;
    selection-background-color: #7C6CF6;
    selection-color: #FFFFFF;
    border: 1px solid #35415C;
    border-radius: 6px;
    padding: 4px;
}
QPushButton {
    background-color: #202738;
    color: #E5E9F4;
    border: 1px solid #323D57;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2A3349;
    border-color: #8B7CF6;
    color: #FFFFFF;
}
QPushButton:pressed {
    background-color: #1B2130;
}
QPushButton#Primary {
    background-color: #7C6CF6;
    color: #FFFFFF;
    border: 1px solid #9B8EFA;
    border-radius: 9px;
    padding: 10px 24px;
    font-size: 14px;
    font-weight: 700;
}
QPushButton#Primary:hover {
    background-color: #8F81FA;
    border-color: #B4AAFC;
}
QPushButton#Primary:pressed {
    background-color: #6B5CE0;
}
QPushButton#Danger {
    background-color: #3D1922;
    color: #FF9AA6;
    border: 1px solid #8A2C3B;
    border-radius: 9px;
    padding: 10px 18px;
    font-weight: 700;
}
QPushButton#Danger:hover {
    background-color: #C4303E;
    color: #FFFFFF;
    border-color: #EB5462;
}
QPushButton#Danger:pressed {
    background-color: #9E2430;
}
QPushButton#HeaderBtn {
    background-color: #1A2030;
    color: #D7DEF0;
    border: 1px solid #2E3850;
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#HeaderBtn:hover {
    background-color: #262F45;
    border-color: #8B7CF6;
    color: #FFFFFF;
}
QPushButton#HeaderBtn:disabled {
    background-color: #131722;
    color: #556078;
    border: 1px solid #202738;
}
QSpinBox {
    background-color: #10141E;
    color: #EAECEF;
    border: 1px solid #2D364D;
    border-radius: 7px;
    padding: 5px 10px;
}
QSpinBox:focus {
    border-color: #8B7CF6;
}
QCheckBox {
    spacing: 9px;
    color: #D5DCEA;
    background-color: transparent;
    padding: 2px 0px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #3D4966;
    background-color: #10141E;
}
QCheckBox::indicator:hover {
    border-color: #8B7CF6;
}
QCheckBox::indicator:checked {
    background-color: #7C6CF6;
    border-color: #9B8EFA;
}
QTableWidget {
    background-color: #10141E;
    alternate-background-color: #151A26;
    color: #EAECEF;
    gridline-color: #232B3D;
    border: 1px solid #263044;
    border-radius: 8px;
}
QHeaderView::section {
    background-color: #1A2030;
    color: #AEB9CE;
    padding: 7px;
    border: none;
    border-bottom: 1px solid #263044;
    font-weight: 600;
}
QScrollBar:vertical {
    background: #0E1118;
    width: 10px;
    margin: 2px 0px 2px 0px;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background: #2C3752;
    min-height: 36px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover {
    background: #7C6CF6;
}
QScrollBar::handle:vertical:pressed {
    background: #9B8CFF;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: #0E1118;
    height: 10px;
    margin: 0px 2px 0px 2px;
    border-radius: 5px;
}
QScrollBar::handle:horizontal {
    background: #2C3752;
    min-width: 36px;
    border-radius: 5px;
}
QScrollBar::handle:horizontal:hover {
    background: #7C6CF6;
}
QScrollBar::handle:horizontal:pressed {
    background: #9B8CFF;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QDialog {
    background-color: #0E1118;
}
QTabWidget::pane {
    border: 1px solid #263044;
    border-radius: 8px;
    background-color: #121622;
    padding: 4px;
}
QTabBar::tab {
    background-color: #10141E;
    color: #9AA7C2;
    border: 1px solid #263044;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 8px 16px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #161B26;
    color: #F4F6FB;
    border-color: #8B7CF6;
}
""".replace("__CHEVRON_DOWN__", _CHEVRON_DOWN_URL).replace("__CHEVRON_UP__", _CHEVRON_UP_URL)

def pick_file_native(parent, title: str, start_dir: str, qt_filter: str, kdialog_filter: str = "") -> str:
    """Use KDE's native Dolphin file picker (kdialog) on Linux so all drives & Places show up."""
    if sys.platform.startswith("linux"):
        kdialog = shutil.which("kdialog")
        if kdialog:
            try:
                cmd = [kdialog, "--title", title, "--getopenfilename", start_dir]
                if kdialog_filter:
                    cmd.append(kdialog_filter)
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                if res.returncode == 0:
                    return res.stdout.strip()
                return ""
            except Exception:
                pass
    path, _ = QFileDialog.getOpenFileName(parent, title, start_dir, qt_filter)
    return path or ""


def pick_dir_native(parent, title: str, start_dir: str) -> str:
    """Use KDE's native Dolphin folder picker (kdialog) on Linux so all drives & Places show up."""
    if sys.platform.startswith("linux"):
        kdialog = shutil.which("kdialog")
        if kdialog:
            try:
                res = subprocess.run(
                    [kdialog, "--title", title, "--getexistingdirectory", start_dir],
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
                if res.returncode == 0:
                    return res.stdout.strip()
                return ""
            except Exception:
                pass
    return QFileDialog.getExistingDirectory(parent, title, start_dir) or ""


