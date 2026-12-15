#!/usr/bin/env python3
"""Tabbed Settings Dialog & Live Video Filter Preview for SNES Randomizer Launcher."""

import subprocess
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

RA_SHADERS_DIR = Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "shaders" / "shaders_slang"

VIDEO_FILTERS = [
    ("smooth", "Clean Smooth (Bilinear — Soft, No Scanlines)", "Gentle bilinear smoothing with zero scanlines. Crisp & easy on the eyes.", None),
    ("raw", "Crisp Raw Pixels (Nearest Neighbor)", "Razor-sharp 16-bit pixel edges with zero blur.", None),
    ("scanlines", "Sharp Pixels + Subtle Scanlines", "Clean pixel edges with light retro horizontal scanlines.", "scanlines/scanline.slangp"),
    ("crt_easymode", "CRT EasyMode (Balanced Retro TV)", "Warm CRT scanlines & subtle phosphor mask — very readable HUD text.", "crt/crt-easymode.slangp"),
    ("crt_lottes", "CRT Lottes (Classic Arcade / Bloom)", "Nostalgic CRT shadow mask, subtle curvature, and phosphor glow.", "crt/crt-lottes.slangp"),
]

ASPECT_RATIOS = [
    ("21", "1:1 PAR — Native SNES 8:7 (Recommended)"),
    ("0", "4:3 — Classic CRT TV"),
    ("22", "Core Provided"),
    ("23", "Stretch to Fill Pane"),
]

FASTFORWARD_OPTIONS = [
    ("0.0", "Unlimited"),
    ("2.0", "2× Speed"),
    ("3.0", "3× Speed (Recommended)"),
    ("4.0", "4× Speed"),
    ("1.5", "1.5× Speed"),
]

RUNAHEAD_OPTIONS = [
    ("0", "Off (Default)"),
    ("1", "1 Frame (-16ms input lag)"),
    ("2", "2 Frames (-33ms input lag)"),
]


def _build_snes_sprite_scene() -> QImage:
    """Create a 96x60 16-bit SNES-style pixel-art scene for accurate filter previews."""
    w, h = 96, 60
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor("#228B44"))  # Classic Hyrule grass green

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    # Sky / dark castle stone top band
    p.fillRect(0, 0, w, 14, QColor("#182038"))
    # Stone brick parapet
    for bx in range(0, w, 12):
        p.fillRect(bx, 11, 10, 4, QColor("#64748B"))
        p.fillRect(bx, 11, 10, 1, QColor("#94A3B8"))
    # Dirt path
    p.fillRect(36, 16, 24, 44, QColor("#C8A26A"))
    p.fillRect(38, 16, 20, 44, QColor("#DFBE82"))

    # Grass tuft pixels
    for gx, gy in ((10, 24), (22, 34), (14, 46), (72, 26), (82, 42), (68, 50)):
        p.fillRect(gx, gy, 3, 2, QColor("#166534"))
        p.fillRect(gx + 1, gy - 1, 2, 1, QColor("#4ADE80"))

    # Trees on sides
    for tx, ty in ((8, 18), (74, 18)):
        p.fillRect(tx, ty + 6, 12, 10, QColor("#14532D"))
        p.fillRect(tx + 1, ty + 2, 10, 10, QColor("#15803D"))
        p.fillRect(tx + 3, ty, 6, 6, QColor("#22C55E"))

    # Golden Triforce emblem in center of path
    p.fillRect(46, 22, 4, 4, QColor("#FACC15"))
    p.fillRect(45, 24, 6, 2, QColor("#EAB308"))
    p.fillRect(42, 27, 4, 4, QColor("#FACC15"))
    p.fillRect(41, 29, 6, 2, QColor("#EAB308"))
    p.fillRect(50, 27, 4, 4, QColor("#FACC15"))
    p.fillRect(49, 29, 6, 2, QColor("#EAB308"))

    # Mini 16-bit hero sprite (green tunic + golden hair + shield)
    p.fillRect(45, 38, 6, 3, QColor("#FDE047"))  # Hair/cap trim
    p.fillRect(44, 41, 8, 4, QColor("#FDBA74"))  # Face
    p.fillRect(45, 42, 1, 1, QColor("#111827"))  # Eye
    p.fillRect(49, 42, 1, 1, QColor("#111827"))  # Eye
    p.fillRect(44, 45, 8, 7, QColor("#22C55E"))  # Green tunic
    p.fillRect(44, 49, 8, 1, QColor("#78350F"))  # Belt
    p.fillRect(41, 45, 3, 6, QColor("#3B82F6"))  # Shield
    p.fillRect(42, 46, 1, 4, QColor("#FACC15"))  # Shield trim
    p.fillRect(52, 41, 2, 8, QColor("#E2E8F0"))  # Sword blade

    # HUD Hearts top-left (shows text/HUD crispness!)
    for i in range(4):
        hx = 4 + i * 7
        p.fillRect(hx, 3, 2, 2, QColor("#EF4444"))
        p.fillRect(hx + 3, 3, 2, 2, QColor("#EF4444"))
        p.fillRect(hx, 5, 5, 2, QColor("#DC2626"))
        p.fillRect(hx + 1, 7, 3, 1, QColor("#B91C1C"))

    # Magic bar & rupee counter top-right
    p.fillRect(72, 3, 18, 5, QColor("#0F172A"))
    p.fillRect(73, 4, 13, 3, QColor("#4ADE80"))

    p.end()
    return img


class VideoFilterPreview(QFrame):
    """Live rendered preview of the selected RetroArch video filter."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.filter_key = "smooth"
        self._scene = _build_snes_sprite_scene()
        self.setFixedHeight(176)
        self.setStyleSheet("QFrame { background-color: #0B0E16; border: 1px solid #2B354B; border-radius: 8px; }")

    def set_filter(self, key: str) -> None:
        self.filter_key = key
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect().adjusted(6, 6, -6, -6)

        # Render scaled 16-bit scene with Nearest vs Smooth transformation
        smooth_mode = self.filter_key in ("smooth", "crt_easymode", "crt_lottes")
        tx = Qt.TransformationMode.SmoothTransformation if smooth_mode else Qt.TransformationMode.FastTransformation
        scaled = QPixmap.fromImage(self._scene).scaled(
            r.width(), r.height(), Qt.AspectRatioMode.KeepAspectRatio, tx
        )
        dx = r.x() + (r.width() - scaled.width()) // 2
        dy = r.y() + (r.height() - scaled.height()) // 2
        img_rect = QRectF(dx, dy, scaled.width(), scaled.height())
        p.drawPixmap(dx, dy, scaled)

        # Apply scanlines / CRT mask overlays to preview
        if self.filter_key == "scanlines":
            p.setPen(QPen(QColor(0, 0, 0, 82), 1))
            y = int(img_rect.top())
            while y < int(img_rect.bottom()):
                p.drawLine(int(img_rect.left()), y, int(img_rect.right()), y)
                y += 3
        elif self.filter_key == "crt_easymode":
            p.setPen(QPen(QColor(0, 0, 0, 105), 1))
            y = int(img_rect.top())
            while y < int(img_rect.bottom()):
                p.drawLine(int(img_rect.left()), y, int(img_rect.right()), y)
                y += 3
            # Subtle RGB aperture vertical mask
            p.setPen(QPen(QColor(255, 255, 255, 14), 1))
            x = int(img_rect.left())
            while x < int(img_rect.right()):
                p.drawLine(x, int(img_rect.top()), x, int(img_rect.bottom()))
                x += 4
        elif self.filter_key == "crt_lottes":
            p.setPen(QPen(QColor(0, 0, 0, 125), 1))
            y = int(img_rect.top())
            while y < int(img_rect.bottom()):
                p.drawLine(int(img_rect.left()), y, int(img_rect.right()), y)
                y += 3
            # Subtle CRT glass vignette & warm bloom
            vig = QRadialGradient(img_rect.center(), img_rect.width() * 0.65)
            vig.setColorAt(0.0, QColor(255, 240, 200, 18))
            vig.setColorAt(0.7, QColor(0, 0, 0, 0))
            vig.setColorAt(1.0, QColor(0, 0, 0, 125))
            p.fillRect(img_rect, vig)

        # Crisp border around preview image
        p.setPen(QPen(QColor("#323D57"), 1))
        p.drawRect(img_rect)
        p.end()


def write_retroarch_rando_cfg(cfg_path: Path, prefs: dict) -> None:
    """Generate retroarch-rando.cfg from saved launcher preferences (always preserving SNI UDP 55355)."""
    vfilter = prefs.get("video_filter", "smooth")
    aspect = str(prefs.get("aspect_ratio", "21"))
    integer_scale = "true" if prefs.get("integer_scale", False) else "false"
    vsync = "true" if prefs.get("vsync", True) else "false"
    rewind = "true" if prefs.get("rewind", False) else "false"
    ff_ratio = str(prefs.get("fastforward_ratio", "3.0"))
    runahead = int(prefs.get("runahead_frames", 0))
    pause_unfocus = "true" if prefs.get("pause_nonactive", False) else "false"
    audio_mute = "true" if prefs.get("audio_mute", False) else "false"
    audio_vol = float(prefs.get("audio_volume", 0.0))
    swap_ab = "true" if prefs.get("swap_ok_cancel", False) else "false"

    smooth = "true" if vfilter in ("smooth", "crt_easymode", "crt_lottes") else "false"
    shader_rel = next((s for k, _, _, s in VIDEO_FILTERS if k == vfilter), None)
    shader_path = (RA_SHADERS_DIR / shader_rel) if shader_rel else None
    use_shader = bool(shader_path and shader_path.is_file())

    lines = [
        'network_cmd_enable = "true"',
        'network_cmd_port = "55355"',
        'video_fullscreen = "false"',
        'video_windowed_fullscreen = "false"',
        'video_window_decorations = "false"',
        f'pause_nonactive = "{pause_unfocus}"',
        f'aspect_ratio_index = "{aspect}"',
        f'video_scale_integer = "{integer_scale}"',
        f'video_vsync = "{vsync}"',
        f'video_smooth = "{smooth}"',
        f'video_shader_enable = "{"true" if use_shader else "false"}"',
    ]
    if use_shader and shader_path:
        lines.append(f'video_shader = "{shader_path}"')

    lines.extend([
        f'rewind_enable = "{rewind}"',
        f'fastforward_ratio = "{ff_ratio}"',
        f'run_ahead_enabled = "{"true" if runahead > 0 else "false"}"',
        f'run_ahead_frames = "{max(1, runahead)}"',
        f'audio_mute_enable = "{audio_mute}"',
        f'audio_volume = "{audio_vol:.1f}"',
        f'menu_swap_ok_cancel_buttons = "{swap_ab}"',
    ])
    cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TabbedSettingsDialog(QDialog):
    """Comprehensive, beginner-friendly tabbed Settings dialog."""

    def __init__(
        self,
        prefs: dict,
        emulator_options: list[tuple[str, str]],
        layout_options: list[tuple[str, str]],
        syncthing_status: dict,
        ra_cfg_path: Path,
        on_save_prefs,
        on_edit_split,
        on_open_sync,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Launcher & Emulator Settings")
        self.setMinimumSize(580, 490)
        self.prefs = prefs
        self.ra_cfg_path = ra_cfg_path
        self.on_save_prefs = on_save_prefs
        self.on_edit_split = on_edit_split
        self.on_open_sync = on_open_sync

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            """
            QTabWidget::pane {
                border: 1px solid #263044;
                border-radius: 8px;
                background-color: #161B26;
                padding: 8px;
            }
            QTabBar::tab {
                background-color: #121622;
                color: #9AA7C2;
                border: 1px solid #263044;
                border-bottom: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                padding: 7px 14px;
                margin-right: 3px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background-color: #161B26;
                color: #F4F6FB;
                border-color: #8B7CF6;
            }
            """
        )

        # --- TAB 1: General & Layout ---
        t_gen = QWidget()
        g_lay = QVBoxLayout(t_gen)
        g_lay.setSpacing(10)
        g_form = QFormLayout()
        g_form.setSpacing(10)
        g_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.emu_combo = QComboBox()
        emu_key = prefs.get("emulator", "retroarch_bsnes_mercury")
        for i, (k, label) in enumerate(emulator_options):
            self.emu_combo.addItem(label, k)
            if k == emu_key:
                self.emu_combo.setCurrentIndex(i)
        g_form.addRow("Emulator:", self.emu_combo)

        self.layout_combo = QComboBox()
        lay_key = prefs.get("layout", "auto")
        for i, (k, label) in enumerate(layout_options):
            self.layout_combo.addItem(label, k)
            if k == lay_key:
                self.layout_combo.setCurrentIndex(i)
        g_form.addRow("Window Layout:", self.layout_combo)

        split_row = QHBoxLayout()
        ratio = float(prefs.get("emu_split_ratio", 0.631))
        lbl_split = QLabel(f"Game {round(ratio * 100)}%  |  Tracker {round((1.0 - ratio) * 100)}%")
        lbl_split.setStyleSheet("color: #C4BBFF; font-weight: 600;")
        btn_split = QPushButton("Edit Split Barrier...")
        btn_split.clicked.connect(self._launch_split_editor)
        split_row.addWidget(lbl_split, 1)
        split_row.addWidget(btn_split)
        g_form.addRow("Screen Split:", split_row)

        sync_row = QHBoxLayout()
        sync_txt = f"Syncthing active · {syncthing_status['peers']} peer(s)" if syncthing_status.get("running") else "Configure folder / Syncthing"
        lbl_sync = QLabel(sync_txt)
        lbl_sync.setStyleSheet(f"color: {'#4ADE80' if syncthing_status.get('running') else '#9AA7C2'}; font-weight: 600;")
        btn_sync = QPushButton("ROM && Save Sync...")
        btn_sync.clicked.connect(self.on_open_sync)
        sync_row.addWidget(lbl_sync, 1)
        sync_row.addWidget(btn_sync)
        g_form.addRow("Cross-Device Sync:", sync_row)

        g_lay.addLayout(g_form)

        self.chk_timer = QCheckBox("Launch transparent floating timer (F6 Start/Pause · F7 Reset · F8 Save)")
        self.chk_timer.setChecked(bool(prefs.get("launch_timer", True)))
        self.chk_sni = QCheckBox("Enable SNES Auto-Tracking (SNI)")
        self.chk_sni.setChecked(bool(prefs.get("enable_sni", True)))
        self.chk_borderless = QCheckBox("Borderless fullscreen (auto-hide KDE taskbar)")
        self.chk_borderless.setChecked(bool(prefs.get("borderless", True)))
        g_lay.addWidget(self.chk_timer)
        g_lay.addWidget(self.chk_sni)
        g_lay.addWidget(self.chk_borderless)
        g_lay.addStretch(1)
        tabs.addTab(t_gen, "General")

        # --- TAB 2: Video & Filters (with Live Preview!) ---
        t_vid = QWidget()
        v_lay = QVBoxLayout(t_vid)
        v_lay.setSpacing(10)

        self.preview = VideoFilterPreview()
        v_lay.addWidget(self.preview)

        self.filter_desc = QLabel("")
        self.filter_desc.setStyleSheet("color: #9AA7C2; font-size: 11.5px;")
        self.filter_desc.setWordWrap(True)
        v_lay.addWidget(self.filter_desc)

        v_form = QFormLayout()
        v_form.setSpacing(8)
        v_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.filter_combo = QComboBox()
        cur_f = prefs.get("video_filter", "smooth")
        for i, (k, label, _, _) in enumerate(VIDEO_FILTERS):
            self.filter_combo.addItem(label, k)
            if k == cur_f:
                self.filter_combo.setCurrentIndex(i)
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        v_form.addRow("Video Filter:", self.filter_combo)

        self.aspect_combo = QComboBox()
        cur_ar = str(prefs.get("aspect_ratio", "21"))
        for i, (k, label) in enumerate(ASPECT_RATIOS):
            self.aspect_combo.addItem(label, k)
            if k == cur_ar:
                self.aspect_combo.setCurrentIndex(i)
        v_form.addRow("Aspect Ratio:", self.aspect_combo)
        v_lay.addLayout(v_form)

        chk_row = QHBoxLayout()
        self.chk_int_scale = QCheckBox("Integer Scaling (exact pixel grid)")
        self.chk_int_scale.setChecked(bool(prefs.get("integer_scale", False)))
        self.chk_vsync = QCheckBox("VSync (prevent screen tearing)")
        self.chk_vsync.setChecked(bool(prefs.get("vsync", True)))
        chk_row.addWidget(self.chk_int_scale)
        chk_row.addWidget(self.chk_vsync)
        v_lay.addLayout(chk_row)
        v_lay.addStretch(1)
        tabs.addTab(t_vid, "Video & Filters")

        # --- TAB 3: Performance & Audio ---
        t_perf = QWidget()
        p_lay = QVBoxLayout(t_perf)
        p_lay.setSpacing(10)
        p_form = QFormLayout()
        p_form.setSpacing(10)
        p_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.ff_combo = QComboBox()
        cur_ff = str(prefs.get("fastforward_ratio", "3.0"))
        for i, (k, label) in enumerate(FASTFORWARD_OPTIONS):
            self.ff_combo.addItem(label, k)
            if k == cur_ff:
                self.ff_combo.setCurrentIndex(i)
        p_form.addRow("Fast-Forward Speed:", self.ff_combo)

        self.ra_combo = QComboBox()
        cur_ra = str(prefs.get("runahead_frames", "0"))
        for i, (k, label) in enumerate(RUNAHEAD_OPTIONS):
            self.ra_combo.addItem(label, k)
            if k == cur_ra:
                self.ra_combo.setCurrentIndex(i)
        p_form.addRow("Run-Ahead Latency:", self.ra_combo)

        vol_row = QHBoxLayout()
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(-24, 6)
        self.vol_slider.setValue(int(round(float(prefs.get("audio_volume", 0.0)))))
        self.vol_lbl = QLabel(f"{self.vol_slider.value():+d} dB")
        self.vol_lbl.setFixedWidth(48)
        self.vol_slider.valueChanged.connect(lambda v: self.vol_lbl.setText(f"{v:+d} dB"))
        self.chk_mute = QCheckBox("Mute")
        self.chk_mute.setChecked(bool(prefs.get("audio_mute", False)))
        vol_row.addWidget(self.vol_slider, 1)
        vol_row.addWidget(self.vol_lbl)
        vol_row.addWidget(self.chk_mute)
        p_form.addRow("Audio Volume:", vol_row)

        p_lay.addLayout(p_form)

        self.chk_rewind = QCheckBox("Enable Rewind (hold R-trigger / hotkey to undo mistakes — great for practice)")
        self.chk_rewind.setChecked(bool(prefs.get("rewind", False)))
        self.chk_pause_unfocus = QCheckBox("Pause game when clicking outside RetroArch (off = keep playing while using tracker)")
        self.chk_pause_unfocus.setChecked(bool(prefs.get("pause_nonactive", False)))
        p_lay.addWidget(self.chk_rewind)
        p_lay.addWidget(self.chk_pause_unfocus)
        p_lay.addStretch(1)
        tabs.addTab(t_perf, "Performance & Audio")

        # --- TAB 4: Input (Auto-configured for normal users!) ---
        t_in = QWidget()
        i_lay = QVBoxLayout(t_in)
        i_lay.setSpacing(10)

        note = QLabel(
            "Controllers (DualSense, DualShock 4, Xbox, Steam Deck, 8BitDo) are auto-configured automatically "
            "when plugged in or paired over Bluetooth—normal players never need to change anything here."
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            "background-color: #10141E; border: 1px solid #2B354B; border-radius: 8px; padding: 10px; color: #C4BBFF; font-size: 12px;"
        )
        i_lay.addWidget(note)

        self.chk_bg_input = QCheckBox("Allow controller input while focused in PopTracker (Recommended)")
        self.chk_bg_input.setChecked(bool(prefs.get("bg_gamepad_input", True)))
        self.chk_swap_ab = QCheckBox("Swap RetroArch Menu Confirm / Cancel (Nintendo vs Xbox A/B)")
        self.chk_swap_ab.setChecked(bool(prefs.get("swap_ok_cancel", False)))
        i_lay.addWidget(self.chk_bg_input)
        i_lay.addWidget(self.chk_swap_ab)

        hk_box = QLabel(
            "<b>Handy Default Hotkeys:</b><br>"
            "• <b>F6 / F7 / F8</b> — Timer Start·Pause / Reset / Save Run<br>"
            "• <b>F1</b> — RetroArch Quick Menu   ·   <b>Space</b> — Fast-Forward<br>"
            "• <b>F2 / F4</b> — Save State / Load State"
        )
        hk_box.setStyleSheet("color: #9AA7C2; font-size: 12px; padding: 6px 2px;")
        i_lay.addWidget(hk_box)

        btn_ra_in = QPushButton("Open RetroArch for Custom Button Remapping...")
        btn_ra_in.clicked.connect(
            lambda: subprocess.Popen(
                ["flatpak", "run", "org.libretro.RetroArch"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        )
        i_lay.addWidget(btn_ra_in)
        i_lay.addStretch(1)
        tabs.addTab(t_in, "Input")

        root.addWidget(tabs, 1)

        # Bottom Save / Cancel bar
        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        root.addLayout(btns)

        self._on_filter_changed()

    def _on_filter_changed(self) -> None:
        idx = self.filter_combo.currentIndex()
        if 0 <= idx < len(VIDEO_FILTERS):
            key, _, desc, _ = VIDEO_FILTERS[idx]
            self.preview.set_filter(key)
            self.filter_desc.setText(desc)

    def _launch_split_editor(self) -> None:
        self.accept()
        self.on_edit_split()

    def _save(self) -> None:
        self.prefs["emulator"] = self.emu_combo.currentData() or "retroarch_bsnes_mercury"
        self.prefs["layout"] = self.layout_combo.currentData() or "auto"
        self.prefs["launch_timer"] = self.chk_timer.isChecked()
        self.prefs["enable_sni"] = self.chk_sni.isChecked()
        self.prefs["borderless"] = self.chk_borderless.isChecked()

        self.prefs["video_filter"] = self.filter_combo.currentData() or "smooth"
        self.prefs["aspect_ratio"] = self.aspect_combo.currentData() or "21"
        self.prefs["integer_scale"] = self.chk_int_scale.isChecked()
        self.prefs["vsync"] = self.chk_vsync.isChecked()

        self.prefs["fastforward_ratio"] = self.ff_combo.currentData() or "3.0"
        self.prefs["runahead_frames"] = int(self.ra_combo.currentData() or "0")
        self.prefs["audio_volume"] = float(self.vol_slider.value())
        self.prefs["audio_mute"] = self.chk_mute.isChecked()
        self.prefs["rewind"] = self.chk_rewind.isChecked()
        self.prefs["pause_nonactive"] = self.chk_pause_unfocus.isChecked()

        self.prefs["bg_gamepad_input"] = self.chk_bg_input.isChecked()
        self.prefs["swap_ok_cancel"] = self.chk_swap_ab.isChecked()

        self.on_save_prefs(self.prefs)
        write_retroarch_rando_cfg(self.ra_cfg_path, self.prefs)
        self.accept()
