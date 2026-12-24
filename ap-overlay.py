#!/usr/bin/env python3
"""Archipelago Multiworld Live Item & Hint Overlay (PySide6 / KDE Plasma 6 Wayland).

Features:
- 100% transparent, click-through, always-on-top corner toast stack
- Connects directly to Archipelago WebSocket (wss:// with ws:// fallback) using TextOnly+Tracker tags
  so it works for ANY Archipelago game without conflicting with ArchipelagoSNIClient or PopTracker
- Color-coded toasts: Progression (violet/gold), Useful (sky), Trap (red), Sent (teal), Hint (amber), Goal (emerald)
- Filter modes: mine (default: items to/from you + your hints + goals), progression, all
- Auto-closes when RetroArch / emulator exits (unless launched with --standalone or --test)
- Built-in --test preview mode to inspect toasts anytime
"""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

try:
    import websockets
except ImportError:
    websockets = None

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")

OVERLAY_W = 390
OVERLAY_H = 384
OVERLAY_IPC_PORT = 47291
MAX_TOASTS = 4
TOAST_LIFETIME = 6.5
FADE_IN_SEC = 0.25
FADE_OUT_SEC = 0.65

# Archipelago ItemFlags bitmask
FLAG_PROGRESSION = 0x01
FLAG_USEFUL = 0x02
FLAG_TRAP = 0x04

STYLE_PALETTES = {
    "progression": ("★", QColor("#FBBF24"), QColor("#A78BFA"), QColor(24, 20, 44, 228)),
    "useful":      ("◆", QColor("#38BDF8"), QColor("#38BDF8"), QColor(16, 24, 38, 224)),
    "normal":      ("•", QColor("#CBD5E1"), QColor("#64748B"), QColor(16, 20, 30, 220)),
    "trap":        ("!", QColor("#F87171"), QColor("#EF4444"), QColor(38, 16, 20, 228)),
    "sent":        ("↗", QColor("#2DD4BF"), QColor("#14B8A6"), QColor(14, 30, 32, 222)),
    "hint":        ("?", QColor("#F59E0B"), QColor("#F59E0B"), QColor(34, 26, 14, 226)),
    "goal":        ("♛", QColor("#4ADE80"), QColor("#22C55E"), QColor(14, 34, 22, 232)),
    "status":      ("●", QColor("#8B7CF6"), QColor("#8B7CF6"), QColor(16, 20, 32, 218)),
}


@dataclass
class ToastItem:
    title: str
    subtitle: str
    kind: str
    created_at: float
    lifetime: float = TOAST_LIFETIME


def any_emulator_running() -> bool:
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.windll.kernel32
            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            if snap == wintypes.HANDLE(-1).value:
                return False
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                targets = {"snes9x-x64.exe", "snes9x.exe", "retroarch.exe", "emuhawk.exe"}
                if k32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        if pe.szExeFile.lower() in targets:
                            return True
                        if not k32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
            return False
        except Exception:
            return False
    for pat in ("[r]etroarch", "[E]muHawk.exe", "[s]nes9x"):
        try:
            res = subprocess.run(
                ["pgrep", "-fi", pat],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if res.returncode == 0:
                return True
        except Exception:
            continue
    return False


def send_overlay_command(text: str) -> bool:
    """Send a chat/command string (e.g. '!hint' or '!missing') to the running ap-overlay instance."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.sendto(text.encode("utf-8"), ("127.0.0.1", OVERLAY_IPC_PORT))
        sock.close()
        return True
    except Exception:
        return False


class ArchipelagoListener(QObject):
    """Background asyncio WebSocket client for Archipelago PrintJSON & live check progress."""

    toast_ready = Signal(str, str, str)  # title, subtitle, kind
    progress_updated = Signal(int, int, str)  # checked_count, total_count, slot_label

    def __init__(self, host: str, slot: str, password: str = "", filter_mode: str = "mine") -> None:
        super().__init__()
        self.host = host.strip()
        self.slot = slot.strip()
        self.password = password or ""
        self.filter_mode = filter_mode
        self._stop = False
        self._thread: threading.Thread | None = None
        self._cmd_queue: list[str] = []
        self._cmd_lock = threading.Lock()
        self._checked_locs: set[int] = set()
        self._total_locs: int = 0

        self.my_slot: int = -1
        self.my_team: int = 0
        self.players: dict[tuple[int, int], str] = {}
        self.slot_games: dict[int, str] = {}
        self.item_names: dict[str, dict[int, str]] = {}
        self.loc_names: dict[str, dict[int, str]] = {}

    def queue_chat_command(self, text: str) -> None:
        if text.strip():
            with self._cmd_lock:
                self._cmd_queue.append(text.strip())

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        threading.Thread(target=self._udp_ipc_loop, daemon=True).start()

    def _udp_ipc_loop(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", OVERLAY_IPC_PORT))
            sock.settimeout(0.5)
        except Exception:
            return
        try:
            while not self._stop:
                try:
                    data, _ = sock.recvfrom(1024)
                except socket.timeout:
                    continue
                except Exception:
                    break
                msg = data.decode("utf-8", errors="ignore").strip()
                if msg:
                    self.queue_chat_command(msg)
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop = True

    def _run_loop(self) -> None:
        asyncio.run(self._connect_forever())

    def _candidate_uris(self) -> list[str]:
        h = self.host
        if h.startswith("wss://") or h.startswith("ws://"):
            return [h]
        return [f"wss://{h}", f"ws://{h}"]

    async def _connect_forever(self) -> None:
        if websockets is None:
            self.toast_ready.emit(
                "AP Overlay Unavailable",
                "Missing Python 'websockets' package (pip install websockets)",
                "trap",
            )
            return
        backoff = 2.0
        while not self._stop:
            connected_once = False
            for uri in self._candidate_uris():
                if self._stop:
                    return
                try:
                    async with websockets.connect(
                        uri,
                        open_timeout=8,
                        ping_interval=25,
                        ping_timeout=15,
                        max_size=16 * 1024 * 1024,
                    ) as ws:
                        connected_once = True
                        backoff = 2.0
                        await self._session(ws)
                        break
                except Exception:
                    continue
            if self._stop:
                return
            if not connected_once:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 15.0)
            else:
                await asyncio.sleep(3.0)

    async def _session(self, ws) -> None:
        while not self._stop:
            # Flush any queued chat commands (!hint, !missing, etc.)
            pending: list[str] = []
            with self._cmd_lock:
                if self._cmd_queue:
                    pending = list(self._cmd_queue)
                    self._cmd_queue.clear()
            for cmd_txt in pending:
                try:
                    await ws.send(json.dumps([{"cmd": "Say", "text": cmd_txt}]))
                    self.toast_ready.emit("Sent AP Command", cmd_txt, "status")
                except Exception:
                    pass

            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            except Exception:
                return

            try:
                packets = json.loads(raw)
            except Exception:
                continue
            if not isinstance(packets, list):
                continue

            for pkt in packets:
                cmd = pkt.get("cmd")
                if cmd == "RoomInfo":
                    games = pkt.get("games") or []
                    if games:
                        await ws.send(json.dumps([{"cmd": "GetDataPackage", "games": games}]))
                    connect_pkt = {
                        "cmd": "Connect",
                        "password": self.password,
                        "game": "",
                        "name": self.slot,
                        "uuid": str(uuid.uuid4()),
                        "version": {"major": 0, "minor": 6, "build": 0, "class": "Version"},
                        "items_handling": 0,
                        "tags": ["TextOnly", "Tracker"],
                        "slot_data": False,
                    }
                    await ws.send(json.dumps([connect_pkt]))
                elif cmd == "DataPackage":
                    games_map = (pkt.get("data") or {}).get("games") or {}
                    for gname, gdata in games_map.items():
                        it_map = gdata.get("item_name_to_id") or {}
                        lc_map = gdata.get("location_name_to_id") or {}
                        self.item_names[gname] = {int(v): k for k, v in it_map.items()}
                        self.loc_names[gname] = {int(v): k for k, v in lc_map.items()}
                elif cmd == "Connected":
                    self.my_slot = int(pkt.get("slot", -1))
                    self.my_team = int(pkt.get("team", 0))
                    self.players.clear()
                    for pl in pkt.get("players") or []:
                        t = int(pl.get("team", 0))
                        s = int(pl.get("slot", 0))
                        self.players[(t, s)] = str(pl.get("alias") or pl.get("name") or f"Player {s}")
                    for sid_str, sinfo in (pkt.get("slot_info") or {}).items():
                        try:
                            self.slot_games[int(sid_str)] = str(sinfo.get("game", ""))
                        except Exception:
                            pass
                    checked = [int(x) for x in (pkt.get("checked_locations") or [])]
                    missing = [int(x) for x in (pkt.get("missing_locations") or [])]
                    self._checked_locs = set(checked)
                    self._total_locs = len(self._checked_locs) + len(missing)
                    self.progress_updated.emit(len(self._checked_locs), self._total_locs, self.slot)
                    self.toast_ready.emit(
                        f"AP Overlay Connected",
                        f"{self.slot}  ·  {self.host}",
                        "status",
                    )
                elif cmd == "RoomUpdate":
                    new_checked = pkt.get("checked_locations") or []
                    if new_checked:
                        for loc_id in new_checked:
                            try:
                                self._checked_locs.add(int(loc_id))
                            except Exception:
                                pass
                        if self._total_locs > 0:
                            self.progress_updated.emit(len(self._checked_locs), self._total_locs, self.slot)
                elif cmd == "ConnectionRefused":
                    errs = ", ".join(pkt.get("errors") or ["Connection refused"])
                    self.toast_ready.emit("AP Connection Refused", errs, "trap")
                    self._stop = True
                    return
                elif cmd == "PrintJSON":
                    self._handle_print_json(pkt)

    def _player_name(self, slot_id: int) -> str:
        return self.players.get((self.my_team, slot_id), f"Player {slot_id}")

    def _resolve_item(self, item_id: int, target_slot: int) -> str:
        g = self.slot_games.get(target_slot, "")
        if g and g in self.item_names and item_id in self.item_names[g]:
            return self.item_names[g][item_id]
        for mapping in self.item_names.values():
            if item_id in mapping:
                return mapping[item_id]
        return f"Item #{item_id}"

    def _resolve_location(self, loc_id: int, source_slot: int) -> str:
        g = self.slot_games.get(source_slot, "")
        if g and g in self.loc_names and loc_id in self.loc_names[g]:
            return self.loc_names[g][loc_id]
        for mapping in self.loc_names.values():
            if loc_id in mapping:
                return mapping[loc_id]
        return f"Location #{loc_id}"

    def _handle_print_json(self, pkt: dict) -> None:
        ptype = pkt.get("type", "")
        if ptype in ("ItemSend", "ItemCheat"):
            item = pkt.get("item") or {}
            recv_slot = int(pkt.get("receiving", -1))
            send_slot = int(item.get("player", -1))
            item_id = int(item.get("item", 0))
            loc_id = int(item.get("location", 0))
            flags = int(item.get("flags", 0))

            is_for_me = recv_slot == self.my_slot
            is_from_me = send_slot == self.my_slot
            is_prog = bool(flags & FLAG_PROGRESSION)
            is_useful = bool(flags & FLAG_USEFUL)
            is_trap = bool(flags & FLAG_TRAP)

            if self.filter_mode == "mine" and not (is_for_me or is_from_me):
                return
            if self.filter_mode == "progression" and not is_prog:
                return

            item_name = self._resolve_item(item_id, recv_slot)
            loc_name = self._resolve_location(loc_id, send_slot)
            sender_name = self._player_name(send_slot)
            recv_name = self._player_name(recv_slot)

            if is_for_me and is_from_me:
                kind = "progression" if is_prog else ("trap" if is_trap else ("useful" if is_useful else "normal"))
                self.toast_ready.emit(f"Found {item_name}", loc_name, kind)
            elif is_for_me:
                kind = "progression" if is_prog else ("trap" if is_trap else ("useful" if is_useful else "normal"))
                self.toast_ready.emit(f"Received {item_name}", f"from {sender_name}  ({loc_name})", kind)
            elif is_from_me:
                self.toast_ready.emit(f"Sent {item_name}", f"to {recv_name}  ({loc_name})", "sent")
            else:
                kind = "progression" if is_prog else "normal"
                self.toast_ready.emit(f"{sender_name} → {recv_name}", f"{item_name} ({loc_name})", kind)

        elif ptype == "Hint":
            item = pkt.get("item") or {}
            recv_slot = int(pkt.get("receiving", -1))
            send_slot = int(item.get("player", -1))
            found = bool(pkt.get("found", False))
            if found:
                return
            if self.filter_mode != "all" and recv_slot != self.my_slot and send_slot != self.my_slot:
                return
            item_name = self._resolve_item(int(item.get("item", 0)), recv_slot)
            loc_name = self._resolve_location(int(item.get("location", 0)), send_slot)
            owner = self._player_name(recv_slot)
            finder = self._player_name(send_slot)
            self.toast_ready.emit(f"Hint: {owner}'s {item_name}", f"at {loc_name} ({finder}'s world)", "hint")

        elif ptype == "Goal":
            slot_id = int(pkt.get("slot", -1))
            pname = self._player_name(slot_id)
            self.toast_ready.emit(f"{pname} reached their Goal!", "Archipelago Multiworld", "goal")


class ArchipelagoOverlayWindow(QWidget):
    def __init__(
        self,
        anchor_right: int,
        anchor_top: int,
        anchor_left: int = 0,
        anchor_bottom: int = 800,
        corner: str = "top_right",
        duration: float = TOAST_LIFETIME,
        host: str = "",
        slot: str = "",
        password: str = "",
        filter_mode: str = "mine",
        standalone: bool = False,
        test_mode: bool = False,
    ) -> None:
        super().__init__()
        self.anchor_left = anchor_left
        self.anchor_right = anchor_right
        self.anchor_top = anchor_top
        self.anchor_bottom = anchor_bottom
        self.corner = corner if corner in ("top_right", "top_left", "bottom_right", "bottom_left") else "top_right"
        self.toast_duration = max(2.0, min(60.0, float(duration)))
        self.standalone = standalone
        self.test_mode = test_mode
        self.toasts: list[ToastItem] = []
        self.checked_count: int = 0
        self.total_count: int = 0
        self.slot_label: str = slot or ""
        self.saw_emulator = any_emulator_running()
        self.launch_mono = time.monotonic()
        self._last_emu_poll = self.launch_mono

        self.setWindowTitle("SNES_RANDO_AP_OVERLAY")
        self.setFixedSize(OVERLAY_W, OVERLAY_H)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        if self.corner == "top_left":
            x = max(0, anchor_left + 14)
            y = max(0, anchor_top + 14)
        elif self.corner == "bottom_left":
            x = max(0, anchor_left + 14)
            y = max(0, anchor_bottom - OVERLAY_H - 14)
        elif self.corner == "bottom_right":
            x = max(0, anchor_right - OVERLAY_W - 14)
            y = max(0, anchor_bottom - OVERLAY_H - 14)
        else:  # top_right
            x = max(0, anchor_right - OVERLAY_W - 14)
            y = max(0, anchor_top + 14)
        self.move(x, y)

        self.title_font = QFont("Noto Sans")
        self.title_font.setWeight(QFont.Weight.Bold)
        self.title_font.setPixelSize(14)

        self.sub_font = QFont("Noto Sans")
        self.sub_font.setWeight(QFont.Weight.Medium)
        self.sub_font.setPixelSize(11)

        self.badge_font = QFont("Noto Sans")
        self.badge_font.setWeight(QFont.Weight.Bold)
        self.badge_font.setPixelSize(14)

        self.listener: ArchipelagoListener | None = None
        if test_mode:
            self.checked_count = 64
            self.total_count = 216
            self.slot_label = "Preview"
            QTimer.singleShot(250, lambda: self.add_toast("Received Hookshot", "from Friend1  (Eastern Palace)", "progression"))
            QTimer.singleShot(1100, lambda: self.add_toast("Sent Pegasus Boots", "to Friend2  (Sahasrahla's Hut)", "sent"))
            QTimer.singleShot(2000, lambda: self.add_toast("Hint: Moon Pearl", "at Zora's Ledge (Friend1's world)", "hint"))
            QTimer.singleShot(8500, self.close)
        elif host and slot:
            self.listener = ArchipelagoListener(host, slot, password, filter_mode)
            self.listener.toast_ready.connect(self.add_toast)
            self.listener.progress_updated.connect(self._on_progress_updated)
            self.listener.start()

        self.anim_timer = QTimer(self)
        self.anim_timer.setInterval(33)  # ~30fps smooth fade
        self.anim_timer.timeout.connect(self._on_tick)
        self.anim_timer.start()

    def _on_progress_updated(self, checked: int, total: int, slot_label: str) -> None:
        self.checked_count = checked
        self.total_count = total
        if slot_label:
            self.slot_label = slot_label
        self.update()

    def add_toast(self, title: str, subtitle: str, kind: str = "normal") -> None:
        self.toasts.insert(
            0,
            ToastItem(
                title=title,
                subtitle=subtitle,
                kind=kind,
                created_at=time.monotonic(),
                lifetime=self.toast_duration,
            ),
        )
        if len(self.toasts) > MAX_TOASTS:
            self.toasts = self.toasts[:MAX_TOASTS]
        self.update()

    def _on_tick(self) -> None:
        now = time.monotonic()
        if not self.standalone and not self.test_mode and (now - self._last_emu_poll) >= 2.0:
            self._last_emu_poll = now
            emu_up = any_emulator_running()
            if emu_up:
                self.saw_emulator = True
            elif self.saw_emulator and (now - self.launch_mono > 5.0):
                self.close()
                return

        before = len(self.toasts)
        self.toasts = [t for t in self.toasts if (now - t.created_at) < t.lifetime]
        if self.toasts or before > 0:
            self.update()

    def closeEvent(self, event) -> None:
        if self.listener:
            self.listener.stop()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        if not self.toasts and self.total_count <= 0:
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        now = time.monotonic()
        y = 4.0
        card_h = 64.0
        gap = 8.0
        margin_x = 4.0
        card_w = self.width() - (margin_x * 2)

        # Compact live check progress pill at the top when connected
        if self.total_count > 0:
            pill_h = 30.0
            pill_rect = QRectF(margin_x, y, card_w, pill_h)
            pill_path = QPainterPath()
            pill_path.addRoundedRect(pill_rect, 8.0, 8.0)
            painter.fillPath(pill_path, QColor(16, 20, 32, 210))
            painter.setPen(QPen(QColor(139, 124, 246, 130), 1.0))
            painter.drawPath(pill_path)

            pct = min(1.0, max(0.0, self.checked_count / max(1, self.total_count)))
            bar_w = (card_w - 16.0) * pct
            bar_bg = QPainterPath()
            bar_bg.addRoundedRect(QRectF(margin_x + 8.0, y + pill_h - 6.0, card_w - 16.0, 3.0), 1.5, 1.5)
            painter.fillPath(bar_bg, QColor(45, 55, 80, 180))
            if bar_w > 1.0:
                bar_fg = QPainterPath()
                bar_fg.addRoundedRect(QRectF(margin_x + 8.0, y + pill_h - 6.0, bar_w, 3.0), 1.5, 1.5)
                painter.fillPath(bar_fg, QColor("#8B7CF6"))

            painter.setFont(self.sub_font)
            painter.setPen(QColor("#E2E8F0"))
            pct_int = int(round(pct * 100))
            label_txt = f"AP  ·  {self.checked_count} / {self.total_count} checks ({pct_int}%)"
            painter.drawText(
                QRectF(margin_x + 10.0, y + 3.0, card_w - 20.0, 18.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label_txt,
            )
            y += pill_h + gap

        for toast in self.toasts:
            age = now - toast.created_at
            rem = toast.lifetime - age
            if age < FADE_IN_SEC:
                alpha = max(0.0, min(1.0, age / FADE_IN_SEC))
                slide_x = (1.0 - alpha) * 24.0
            elif rem < FADE_OUT_SEC:
                alpha = max(0.0, min(1.0, rem / FADE_OUT_SEC))
                slide_x = 0.0
            else:
                alpha = 1.0
                slide_x = 0.0

            glyph, accent, border_col, bg_col = STYLE_PALETTES.get(toast.kind, STYLE_PALETTES["normal"])
            painter.save()
            painter.setOpacity(alpha)

            rect = QRectF(margin_x + slide_x, y, card_w, card_h)
            card_path = QPainterPath()
            card_path.addRoundedRect(rect, 9.0, 9.0)

            painter.fillPath(card_path, bg_col)
            b_pen_col = QColor(border_col)
            b_pen_col.setAlpha(150)
            painter.setPen(QPen(b_pen_col, 1.2))
            painter.drawPath(card_path)

            # Left accent bar
            bar_rect = QRectF(rect.left() + 1.0, rect.top() + 8.0, 4.0, card_h - 16.0)
            bar_path = QPainterPath()
            bar_path.addRoundedRect(bar_rect, 2.0, 2.0)
            painter.fillPath(bar_path, accent)

            # Badge icon circle
            cx = rect.left() + 26.0
            cy = rect.top() + card_h / 2.0
            badge_bg = QColor(accent)
            badge_bg.setAlpha(40)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(badge_bg)
            painter.drawEllipse(QRectF(cx - 13.0, cy - 13.0, 26.0, 26.0))

            painter.setFont(self.badge_font)
            painter.setPen(accent)
            painter.drawText(QRectF(cx - 13.0, cy - 13.0, 26.0, 26.0), Qt.AlignmentFlag.AlignCenter, glyph)

            # Title & subtitle (elided cleanly)
            text_x = rect.left() + 48.0
            text_w = card_w - 60.0

            painter.setFont(self.title_font)
            fm_t = QFontMetricsF(self.title_font)
            elided_title = fm_t.elidedText(toast.title, Qt.TextElideMode.ElideRight, text_w)
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(QRectF(text_x, rect.top() + 11.0, text_w, 22.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_title)

            painter.setFont(self.sub_font)
            fm_s = QFontMetricsF(self.sub_font)
            elided_sub = fm_s.elidedText(toast.subtitle, Qt.TextElideMode.ElideRight, text_w)
            painter.setPen(QColor("#CBD5E1"))
            painter.drawText(QRectF(text_x, rect.top() + 34.0, text_w, 20.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_sub)

            painter.restore()
            y += card_h + gap


def main() -> int:
    parser = argparse.ArgumentParser(description="Archipelago Live Item & Hint Overlay")
    parser.add_argument("--host", default="", help="Archipelago server host:port")
    parser.add_argument("--slot", default="", help="Archipelago player slot name")
    parser.add_argument("--password", default="", help="Optional room password")
    parser.add_argument("--filter", default="mine", choices=["mine", "progression", "all"])
    parser.add_argument("--anchor-left", type=int, default=0)
    parser.add_argument("--anchor-right", type=int, default=2194)
    parser.add_argument("--anchor-top", type=int, default=0)
    parser.add_argument("--anchor-bottom", type=int, default=800)
    parser.add_argument("--corner", default="top_right", choices=["top_right", "top_left", "bottom_right", "bottom_left"])
    parser.add_argument("--duration", type=float, default=TOAST_LIFETIME, help="Seconds each toast stays visible")
    parser.add_argument("--standalone", action="store_true", help="Do not auto-close when emulator exits")
    parser.add_argument("--test", action="store_true", help="Show sample toasts for previewing")
    parser.add_argument("--send-hint", nargs="?", const="!hint", default=None, help="Send !hint (or '!hint <item>') to running overlay and exit")
    parser.add_argument("--send-cmd", default=None, help="Send any AP chat command (e.g. '!missing') to running overlay and exit")
    args = parser.parse_args()

    if args.send_hint is not None:
        cmd_str = args.send_hint if args.send_hint.startswith("!") else f"!hint {args.send_hint}"
        return 0 if send_overlay_command(cmd_str) else 1
    if args.send_cmd:
        return 0 if send_overlay_command(args.send_cmd) else 1

    # Single-instance enforcement (Linux & macOS)
    if not IS_WINDOWS:
        my_pid = os.getpid()
        try:
            out = subprocess.check_output(["pgrep", "-f", "ap-overlay.py"], text=True, timeout=2)
            for line in out.splitlines():
                pid = int(line.strip())
                if pid != my_pid:
                    os.kill(pid, 15)
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName("snes-rando-ap-overlay")
    app.setDesktopFileName("snes-rando-ap-overlay")

    win = ArchipelagoOverlayWindow(
        anchor_right=args.anchor_right,
        anchor_top=args.anchor_top,
        anchor_left=args.anchor_left,
        anchor_bottom=args.anchor_bottom,
        corner=args.corner,
        duration=args.duration,
        host=args.host,
        slot=args.slot,
        password=args.password,
        filter_mode=args.filter,
        standalone=args.standalone,
        test_mode=args.test,
    )
    win.show()
    rc = app.exec()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if IS_LINUX:
        os._exit(rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
