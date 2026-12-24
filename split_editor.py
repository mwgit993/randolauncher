#!/usr/bin/env python3
"""Interactive fullscreen 'Edit Split' barrier editor for SNES Randomizer Launcher.

Lets the user drag the vertical divider between the PopTracker and Emulator panes
left or right in real time, then saves the exact split ratio into launcher-prefs.json
and immediately re-snaps open windows via kwin_snap.py.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from core.paths import PREFS_PATH, SNAPPER_PATH
from kwin_snap import detect_screen_size


def load_prefs() -> dict:
    if PREFS_PATH.is_file():
        try:
            return json.loads(PREFS_PATH.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    return {}


def save_prefs(data: dict) -> None:
    PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PREFS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, PREFS_PATH)


class SplitEditorOverlay(QWidget):
    def __init__(self, tracker_on_left: bool = True, initial_emu_ratio: float = 0.631) -> None:
        super().__init__()
        self.tracker_on_left = tracker_on_left
        self.screen_w, self.screen_h = detect_screen_size()

        # split_x is the X coordinate of the vertical divider
        emu_ratio = max(0.30, min(0.80, float(initial_emu_ratio)))
        if tracker_on_left:
            self.split_x = int(round(self.screen_w * (1.0 - emu_ratio)))
        else:
            self.split_x = int(round(self.screen_w * emu_ratio))

        self.dragging = False
        self.saved_emu_ratio: float | None = None

        self.setWindowTitle("SNES_RANDO_SPLIT_EDITOR")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setGeometry(0, 0, self.screen_w, self.screen_h)

        # Floating Save / Swap / Cancel toolbar centered near the top
        bar = QWidget(self)
        bar.setStyleSheet(
            """
            QWidget {
                background-color: rgba(16, 20, 32, 238);
                border: 1px solid #3B4766;
                border-radius: 10px;
            }
            QPushButton {
                background-color: #202738;
                color: #EAECEF;
                border: 1px solid #323D57;
                border-radius: 7px;
                padding: 8px 16px;
                font-weight: 600;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #2A3349;
                border-color: #8B7CF6;
            }
            QPushButton#SaveBtn {
                background-color: #7C6CF6;
                color: #FFFFFF;
                border: 1px solid #A498FF;
                font-weight: 700;
            }
            QPushButton#SaveBtn:hover {
                background-color: #8B7CF6;
            }
            """
        )
        blay = QHBoxLayout(bar)
        blay.setContentsMargins(12, 8, 12, 8)
        blay.setSpacing(10)

        btn_swap = QPushButton("⇄ Swap Sides")
        btn_swap.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_swap.clicked.connect(self._swap_sides)

        btn_cancel = QPushButton("Cancel (Esc)")
        btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_cancel.clicked.connect(self.close)

        btn_save = QPushButton("Save Split (Enter)")
        btn_save.setObjectName("SaveBtn")
        btn_save.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_save.clicked.connect(self._save_and_close)

        blay.addWidget(btn_swap)
        blay.addWidget(btn_cancel)
        blay.addWidget(btn_save)
        bar.adjustSize()
        bar.move((self.screen_w - bar.width()) // 2, 24)
        self.toolbar = bar

    def _current_emu_ratio(self) -> float:
        if self.tracker_on_left:
            return (self.screen_w - self.split_x) / max(1, self.screen_w)
        return self.split_x / max(1, self.screen_w)

    def _swap_sides(self) -> None:
        emu_ratio = self._current_emu_ratio()
        self.tracker_on_left = not self.tracker_on_left
        if self.tracker_on_left:
            self.split_x = int(round(self.screen_w * (1.0 - emu_ratio)))
        else:
            self.split_x = int(round(self.screen_w * emu_ratio))
        self.update()

    def _save_and_close(self) -> None:
        emu_ratio = round(self._current_emu_ratio(), 4)
        self.saved_emu_ratio = emu_ratio
        prefs = load_prefs()
        prefs["emu_split_ratio"] = emu_ratio
        prefs["layout"] = "docked_tracker_left" if self.tracker_on_left else "docked_emu_left"
        save_prefs(prefs)
        if SNAPPER_PATH.is_file():
            kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen([sys.executable, str(SNAPPER_PATH), prefs["layout"]], **kwargs)
        self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._save_and_close()
        elif event.key() == Qt.Key.Key_Escape:
            self.close()
        elif event.key() == Qt.Key.Key_Left:
            self._set_split_x(self.split_x - 10)
        elif event.key() == Qt.Key.Key_Right:
            self._set_split_x(self.split_x + 10)
        else:
            super().keyPressEvent(event)

    def _set_split_x(self, x: int) -> None:
        min_x = int(self.screen_w * 0.20)
        max_x = int(self.screen_w * 0.80)
        self.split_x = max(min_x, min(max_x, int(x)))
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if abs(pos.x() - self.split_x) <= 28:
                self.dragging = True
                self.setCursor(QCursor(Qt.CursorShape.SplitHCursor))
            else:
                self._set_split_x(pos.x())
                self.dragging = True
                self.setCursor(QCursor(Qt.CursorShape.SplitHCursor))

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self.dragging:
            self._set_split_x(pos.x())
        else:
            if abs(pos.x() - self.split_x) <= 28:
                self.setCursor(QCursor(Qt.CursorShape.SplitHCursor))
            else:
                self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = False

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = self.width(), self.height()
        sx = self.split_x

        left_rect = QRectF(0, 0, sx, h)
        right_rect = QRectF(sx, 0, w - sx, h)

        trk_fill = QColor(42, 34, 78, 125)
        emu_fill = QColor(18, 42, 48, 125)

        if self.tracker_on_left:
            p.fillRect(left_rect, trk_fill)
            p.fillRect(right_rect, emu_fill)
            left_title, right_title = "POPTRACKER", "EMULATOR (GAME)"
            left_col, right_col = QColor("#C4BBFF"), QColor("#6EE7B7")
        else:
            p.fillRect(left_rect, emu_fill)
            p.fillRect(right_rect, trk_fill)
            left_title, right_title = "EMULATOR (GAME)", "POPTRACKER"
            left_col, right_col = QColor("#6EE7B7"), QColor("#C4BBFF")

        # Draw centered labels & live dimensions on each pane
        f_title = QFont("Noto Sans", 22, QFont.Weight.Bold)
        f_dim = QFont("Noto Sans", 14, QFont.Weight.DemiBold)

        for rect, title, col, px_w in (
            (left_rect, left_title, left_col, sx),
            (right_rect, right_title, right_col, w - sx),
        ):
            pct = round((px_w / max(1, w)) * 100.0, 1)
            p.setFont(f_title)
            p.setPen(col)
            p.drawText(QRectF(rect.x(), h * 0.42, rect.width(), 40), Qt.AlignmentFlag.AlignCenter, title)
            p.setFont(f_dim)
            p.setPen(QColor("#F1F5F9"))
            p.drawText(
                QRectF(rect.x(), h * 0.42 + 44, rect.width(), 32),
                Qt.AlignmentFlag.AlignCenter,
                f"{px_w} × {h} px   ({pct}%)",
            )

        # Glowing SNES-indigo draggable divider bar
        p.setPen(QPen(QColor(139, 124, 246, 235), 4))
        p.drawLine(sx, 0, sx, h)

        # Pill drag handle in the middle of the barrier
        handle = QRectF(sx - 16, h / 2 - 42, 32, 84)
        hp = QPainterPath()
        hp.addRoundedRect(handle, 14, 14)
        p.fillPath(hp, QColor("#7C6CF6"))
        p.setPen(QPen(QColor("#E2DEFF"), 2))
        p.drawPath(hp)

        # Grip lines inside handle
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        for dy in (-10, 0, 10):
            p.drawLine(sx - 6, int(h / 2 + dy), sx + 6, int(h / 2 + dy))

        # Bottom hint
        p.setFont(QFont("Noto Sans", 12, QFont.Weight.Medium))
        p.setPen(QColor("#E2E8F0"))
        p.drawText(
            QRectF(0, h - 54, w, 30),
            Qt.AlignmentFlag.AlignCenter,
            "Drag the purple barrier left or right (or use ← / → arrow keys), then click Save Split",
        )


def main() -> int:
    prefs = load_prefs()
    layout = prefs.get("layout", "auto")
    tracker_left = layout in ("auto", "docked_tracker_left", "handheld_tracker_left", "split_50_tracker_left")
    emu_ratio = float(prefs.get("emu_split_ratio", 0.631))

    app = QApplication(sys.argv)
    app.setApplicationName("snes-rando-split-editor")
    win = SplitEditorOverlay(tracker_on_left=tracker_left, initial_emu_ratio=emu_ratio)
    win.showFullScreen()
    rc = app.exec()
    if sys.platform.startswith("linux"):
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
