#!/usr/bin/env python3
"""Tabbed Settings Dialog & Live Video Filter Preview for SNES Randomizer Launcher."""

import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QRadialGradient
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
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

APP_DIR = Path(__file__).resolve().parent
_PARENT_MARKERS = (
    "A Link to the Past",
    "launcher-prefs.json",
    "machine_paths.json",
    "roller-prefs.json",
    "tools",
    "bin",
    ".venv",
    "Rando Launcher.exe",
    "Install-Windows.bat",
    "install-linux.sh",
)
BASE_DIR = (
    APP_DIR.parent
    if APP_DIR.name in ("snes-randomizer-launcher", "randolauncher")
    and any((APP_DIR.parent / m).exists() for m in _PARENT_MARKERS)
    else APP_DIR
)
MACHINE_PATHS_FILE = BASE_DIR / "machine_paths.json"
LINK_SPRITE_PATH = APP_DIR / "assets" / "link-preview.png"
LINK_SPRITE_URL = "https://alttpr-assets.s3.us-east-2.amazonaws.com/001.link.1.zspr.png"

LOGICAL_EMULATOR_KEYS = (
    "snes9x_nwa",
    "retroarch_bsnes_mercury",
    "retroarch_bsnes",
    "retroarch_snes9x",
    "bizhawk",
)


def detect_os_profile() -> str:
    """Return the logical OS/device profile: 'windows', 'macos', 'steamos', 'bazzite', or 'linux'."""
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    try:
        os_rel = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        os_rel = ""
    if "bazzite" in os_rel:
        return "bazzite"
    if "steamos" in os_rel or "steamdeck" in os_rel or os.environ.get("USER") == "deck":
        return "steamos"
    return "linux"


def _detect_macos_retroarch_bin() -> Path:
    for cand in (
        Path("/Applications/RetroArch.app/Contents/MacOS/RetroArch"),
        Path.home() / "Applications" / "RetroArch.app" / "Contents" / "MacOS" / "RetroArch",
    ):
        if cand.is_file():
            return cand
    which_ra = shutil.which("retroarch")
    return Path(which_ra) if which_ra else Path("/Applications/RetroArch.app/Contents/MacOS/RetroArch")


def _detect_linux_retroarch_root() -> Path:
    """Detect whether RetroArch uses Flatpak config dir or native ~/.config/retroarch."""
    fp_root = Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch"
    native_root = Path.home() / ".config" / "retroarch"
    if fp_root.is_dir():
        return fp_root
    if native_root.is_dir() and shutil.which("retroarch"):
        return native_root
    return fp_root if shutil.which("flatpak") else native_root


def build_retroarch_launch_cmd(bg_gamepad_input: bool = True) -> list[str]:
    """Build the OS-appropriate RetroArch base command (Windows, macOS, Linux Flatpak or native)."""
    if os.name == "nt":
        ra_exe = resolve_logical_path("retroarch")
        return [str(ra_exe)]
    if sys.platform == "darwin":
        ra_exe = resolve_logical_path("retroarch")
        if not ra_exe.is_file():
            ra_exe = _detect_macos_retroarch_bin()
        return [str(ra_exe)]
    # Linux: prefer Flatpak if installed, otherwise native retroarch binary
    configured = str(resolve_logical_path("retroarch"))
    if configured.startswith("flatpak:") or (shutil.which("flatpak") and not Path(configured).is_file()):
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
        if has_fp_ra or not shutil.which("retroarch"):
            cmd = ["flatpak", "run"]
            if bg_gamepad_input:
                cmd.append("--env=SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1")
            cmd.append("org.libretro.RetroArch")
            return cmd
    native = shutil.which("retroarch") or (configured if Path(configured).is_file() else "retroarch")
    return [native]


def libretro_buildbot_platform_slug() -> tuple[str, str]:
    """Return (buildbot_platform_slug, core_extension) for Windows, macOS (arm64/x86_64), or Linux."""
    arch = platform.machine().lower()
    if os.name == "nt":
        return "windows/x86_64", ".dll"
    if sys.platform == "darwin":
        if "arm" in arch or "aarch64" in arch:
            return "apple/osx/arm64", ".dylib"
        return "apple/osx/x86_64", ".dylib"
    if "aarch64" in arch or "arm64" in arch:
        return "linux/aarch64", ".so"
    return "linux/x86_64", ".so"


def _detect_windows_retroarch_dir() -> Path:
    """Locate RetroArch installation directory on Windows across common install paths."""
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    prog_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    candidates = [
        Path(r"C:\RetroArch-Win64"),
        Path(r"C:\RetroArch"),
        prog_files / "RetroArch",
        local_app / "RetroArch",
        prog_x86 / "Steam" / "steamapps" / "common" / "RetroArch",
        BASE_DIR / "tools" / "RetroArch",
    ]
    which_ra = shutil.which("retroarch")
    if which_ra:
        candidates.insert(0, Path(which_ra).resolve().parent)
    for d in candidates:
        if (d / "retroarch.exe").is_file():
            return d
    return Path(r"C:\RetroArch-Win64")


def _detect_default_saves_dir(profile: str) -> str:
    if profile == "windows":
        ra_saves = _detect_windows_retroarch_dir() / "saves"
        if ra_saves.is_dir():
            return str(ra_saves)
        for pattern in ("tools/snes9x-*/Saves", "snes9x-*/Saves"):
            for cand in sorted(BASE_DIR.glob(pattern)):
                if cand.is_dir():
                    return str(cand)
        return str(ra_saves)
    if profile == "macos":
        return str(Path.home() / "Library" / "Application Support" / "RetroArch" / "saves")
    return str(_detect_linux_retroarch_root() / "saves")


def _detect_default_packs_dir(profile: str) -> str:
    if profile == "windows":
        local_tools = BASE_DIR / "tools" / "poptracker" / "packs"
        if local_tools.is_dir():
            return str(local_tools)
        return str(Path.home() / "Documents" / "My Games" / "emu" / "poptracker" / "packs")
    if profile == "macos":
        mac_packs = Path.home() / "Library" / "Application Support" / "PopTracker" / "packs"
        if mac_packs.is_dir():
            return str(mac_packs)
        return str(Path.home() / "PopTracker" / "packs")
    return str(Path.home() / "PopTracker" / "packs")


def _detect_default_archipelago(profile: str) -> str:
    if profile == "windows":
        cands = [
            Path(r"C:\ProgramData\Archipelago\ArchipelagoSNIClient.exe"),
            Path(r"C:\ProgramData\Archipelago\ArchipelagoLauncher.exe"),
        ]
    elif profile == "macos":
        cands = [
            Path("/Applications/Archipelago.app/Contents/MacOS/ArchipelagoLauncher"),
            Path.home() / "Applications" / "Archipelago.app" / "Contents" / "MacOS" / "ArchipelagoLauncher",
        ]
    else:
        cands = [
            Path.home() / "Games" / "Archipelago.AppImage",
            Path.home() / "Applications" / "Archipelago_0.6.6_linux-x86_64.AppImage",
            *sorted((Path.home() / "Applications").glob("Archipelago*.AppImage")),
            *sorted((Path.home() / "Games").glob("Archipelago*.AppImage")),
        ]
    found = next((p for p in cands if p.is_file()), cands[0])
    return str(found)


def default_machine_paths(profile: str | None = None) -> dict[str, str]:
    """Return auto-detected executable and directory mappings for this OS/device profile."""
    prof = profile or detect_os_profile()
    if prof == "windows":
        ra_dir = _detect_windows_retroarch_dir()
        appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        return {
            "snes9x_nwa": str(BASE_DIR / "tools" / "snes9x-1.63-nwa-win32-x64" / "snes9x-x64.exe"),
            "retroarch": str(ra_dir / "retroarch.exe"),
            "retroarch_cores": str(ra_dir / "cores"),
            "retroarch_shaders": str(ra_dir / "shaders" / "shaders_slang"),
            "bizhawk": str(BASE_DIR / "tools" / "BizHawk" / "EmuHawk.exe"),
            "poptracker": str(BASE_DIR / "tools" / "poptracker" / "poptracker.exe"),
            "poptracker_packs": _detect_default_packs_dir(prof),
            "poptracker_cfg": str(appdata / "PopTracker" / "PopTracker.json"),
            "sni": str(BASE_DIR / "tools" / "sni" / "sni.exe"),
            "archipelago": _detect_default_archipelago(prof),
            "saves_dir": _detect_default_saves_dir(prof),
            "sync_dir": str(Path.home() / "Documents" / "Rando Sync"),
        }
    if prof == "macos":
        mac_sup = Path.home() / "Library" / "Application Support"
        ra_cfg_root = mac_sup / "RetroArch"
        bin_dir = BASE_DIR / "bin"
        pt_cands = [
            Path("/Applications/PopTracker.app/Contents/MacOS/PopTracker"),
            Path.home() / "Applications" / "PopTracker.app" / "Contents" / "MacOS" / "PopTracker",
            bin_dir / "poptracker",
        ]
        pt_bin = next((p for p in pt_cands if p.is_file()), pt_cands[0])
        return {
            "snes9x_nwa": "/Applications/Snes9x.app/Contents/MacOS/Snes9x",
            "retroarch": str(_detect_macos_retroarch_bin()),
            "retroarch_cores": str(ra_cfg_root / "cores"),
            "retroarch_shaders": str(ra_cfg_root / "shaders" / "shaders_slang"),
            "bizhawk": "/Applications/BizHawk.app",
            "poptracker": str(pt_bin),
            "poptracker_packs": _detect_default_packs_dir(prof),
            "poptracker_cfg": str(mac_sup / "PopTracker" / "PopTracker.json"),
            "sni": str(bin_dir / "sni"),
            "archipelago": _detect_default_archipelago(prof),
            "saves_dir": _detect_default_saves_dir(prof),
            "sync_dir": str(Path.home() / "Documents" / "Rando Sync"),
        }
    ra_cfg_root = _detect_linux_retroarch_root()
    bin_dir = BASE_DIR / "bin"
    return {
        "snes9x_nwa": str(bin_dir / "snes9x"),
        "retroarch": "flatpak:org.libretro.RetroArch" if shutil.which("flatpak") else (shutil.which("retroarch") or "retroarch"),
        "retroarch_cores": str(ra_cfg_root / "cores"),
        "retroarch_shaders": str(ra_cfg_root / "shaders" / "shaders_slang"),
        "bizhawk": str(Path.home() / "Games" / "BizHawk" / "EmuHawkMono.sh"),
        "poptracker": str(bin_dir / "PopTracker.AppImage"),
        "poptracker_packs": _detect_default_packs_dir(prof),
        "poptracker_cfg": str(Path.home() / ".config" / "PopTracker" / "PopTracker.json"),
        "sni": str(bin_dir / "sni"),
        "archipelago": _detect_default_archipelago(prof),
        "saves_dir": _detect_default_saves_dir(prof),
        "sync_dir": str(Path.home() / "Games" / "Rando Sync"),
    }


def load_machine_paths(create_if_missing: bool = True, path_file: Path | None = None) -> dict:
    """Load local git-ignored machine_paths.json, populating any missing logical keys."""
    target = path_file or MACHINE_PATHS_FILE
    profile = detect_os_profile()
    defaults = default_machine_paths(profile)
    data: dict = {}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    paths = data.get("paths")
    if not isinstance(paths, dict):
        paths = {}

    changed = not target.is_file() or data.get("profile") != profile
    merged_paths = dict(defaults)
    for k, v in paths.items():
        if isinstance(v, str) and v.strip():
            merged_paths[k] = v
    if set(merged_paths.keys()) != set(paths.keys()):
        changed = True

    result = {"profile": profile, "paths": merged_paths}
    if create_if_missing and changed:
        try:
            save_machine_paths(result, path_file=target)
        except Exception:
            pass
    return result


def save_machine_paths(data: dict, path_file: Path | None = None) -> None:
    target = path_file or MACHINE_PATHS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def resolve_logical_path(key: str, fallback: str | Path | None = None, path_file: Path | None = None) -> Path:
    """Resolve a logical tool/directory key (e.g. 'poptracker', 'sni', 'saves_dir') to a local Path."""
    data = load_machine_paths(create_if_missing=True, path_file=path_file)
    val = data.get("paths", {}).get(key)
    if val:
        return Path(val).expanduser()
    if fallback is not None:
        return Path(fallback).expanduser()
    return BASE_DIR


def resolve_emulator_for_host(logical_emu_key: str) -> str:
    """Map a synced logical emulator key cleanly to the best executable key for this OS."""
    key = (logical_emu_key or "").strip()
    if not key:
        return "retroarch_bsnes_mercury"
    if os.name != "nt" and key == "snes9x_nwa":
        return "retroarch_bsnes_mercury"
    return key


RA_SHADERS_DIR = resolve_logical_path("retroarch_shaders")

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
    """Load the actual 16x24 ALttP Link sprite on a clean dark-obsidian backdrop for filter previews."""
    if not LINK_SPRITE_PATH.is_file():
        try:
            LINK_SPRITE_PATH.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(LINK_SPRITE_URL, headers={"User-Agent": "SNES-Randomizer-Launcher"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            if len(data) > 100:
                LINK_SPRITE_PATH.write_bytes(data)
        except Exception:
            pass

    sprite = QImage(str(LINK_SPRITE_PATH)) if LINK_SPRITE_PATH.is_file() else QImage()
    # Place native 16x24 Link sprite centered on a compact 48x32 native-pixel canvas
    w, h = 48, 32
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor("#141926"))
    if not sprite.isNull():
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        sx = (w - sprite.width()) // 2
        sy = (h - sprite.height()) // 2
        p.drawImage(sx, sy, sprite)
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
        lines.append(f'video_shader = "{shader_path.as_posix()}"')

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


def reset_retroarch_stuck_defaults(ra_cfg_path: Path, prefs: dict) -> str:
    """Fix common RetroArch issues (stuck Fast-Forward, audio/vsync off) without touching saves or controllers."""
    prefs["fastforward_ratio"] = "3.0"
    prefs["vsync"] = True
    prefs["audio_mute"] = False
    write_retroarch_rando_cfg(ra_cfg_path, prefs)

    # Also patch RetroArch's main retroarch.cfg if found so stuck fast-forward / vsync settings clear cleanly
    candidates: list[Path] = []
    if os.name == "nt":
        candidates.append(_detect_windows_retroarch_dir() / "retroarch.cfg")
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Application Support" / "RetroArch" / "config" / "retroarch.cfg")
        candidates.append(Path.home() / "Library" / "Application Support" / "RetroArch" / "retroarch.cfg")
    else:
        candidates.append(_detect_linux_retroarch_root() / "retroarch.cfg")

    patched_main = False
    fixes = {
        "video_vsync": '"true"',
        "audio_sync": '"true"',
        "fastforward_ratio": '"3.000000"',
        "fastforward_frameskip": '"true"',
        "audio_fastforward_mute": '"false"',
    }
    for cfg in candidates:
        if not cfg.is_file():
            continue
        try:
            lines = cfg.read_text(encoding="utf-8", errors="replace").splitlines()
            seen: set[str] = set()
            new_lines: list[str] = []
            for ln in lines:
                stripped = ln.strip()
                matched_key = None
                for k in fixes:
                    if stripped.startswith(f"{k} ") or stripped.startswith(f"{k}="):
                        matched_key = k
                        break
                if matched_key:
                    new_lines.append(f"{matched_key} = {fixes[matched_key]}")
                    seen.add(matched_key)
                else:
                    new_lines.append(ln)
            for k, v in fixes.items():
                if k not in seen:
                    new_lines.append(f"{k} = {v}")
            tmp = cfg.with_suffix(".cfg.tmp")
            tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
            os.replace(tmp, cfg)
            patched_main = True
            break
        except Exception:
            continue

    if patched_main:
        return "Reset RetroArch VSync, audio sync, and Fast-Forward settings (your saves & controls were untouched!)."
    return "Reset Rando Launcher's RetroArch config (press Space in-game if Fast-Forward was toggled on)."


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
        self.setWindowTitle("Rando Launcher Settings")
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

        ap_ov_row = QHBoxLayout()
        ap_ov_row.setSpacing(8)
        self.ap_corner_combo = QComboBox()
        ap_corners = [
            ("top_right", "Top-Right (Default)"),
            ("top_left", "Top-Left"),
            ("bottom_right", "Bottom-Right"),
            ("bottom_left", "Bottom-Left"),
            ("off", "Off"),
        ]
        saved_corner = str(prefs.get("ap_overlay_corner", "top_right"))
        for i, (ck, clbl) in enumerate(ap_corners):
            self.ap_corner_combo.addItem(clbl, ck)
            if ck == saved_corner:
                self.ap_corner_combo.setCurrentIndex(i)
        self.ap_dur_spin = QSpinBox()
        self.ap_dur_spin.setRange(2, 30)
        self.ap_dur_spin.setSuffix(" s")
        try:
            self.ap_dur_spin.setValue(max(2, min(30, int(round(float(prefs.get("ap_overlay_duration", 6)))))))
        except (TypeError, ValueError):
            self.ap_dur_spin.setValue(6)
        self.ap_dur_spin.setToolTip("How many seconds each Archipelago message stays on screen")
        ap_ov_row.addWidget(self.ap_corner_combo, 1)
        ap_ov_row.addWidget(QLabel("Stay:"))
        ap_ov_row.addWidget(self.ap_dur_spin)
        g_form.addRow("AP Overlay:", ap_ov_row)

        g_lay.addLayout(g_form)

        try:
            from base_rom_vault import ToolStatusStrip
            self.tool_strip = ToolStatusStrip(self)
            g_lay.addWidget(self.tool_strip)
        except Exception:
            pass

        self.chk_timer = QCheckBox("Show floating timer (Click digits or F6 to Start/Pause · F7 Reset · F8 Save)")
        self.chk_timer.setChecked(bool(prefs.get("launch_timer", True)))
        self.chk_sni = QCheckBox("Auto-check items on tracker as you play (SNI)")
        self.chk_sni.setChecked(bool(prefs.get("enable_sni", True)))
        self.chk_borderless = QCheckBox("Fullscreen borderless layout (auto-hide taskbar)")
        self.chk_borderless.setChecked(bool(prefs.get("borderless", True)))
        g_lay.addWidget(self.chk_timer)
        g_lay.addWidget(self.chk_sni)
        g_lay.addWidget(self.chk_borderless)

        # Opt-in Cross-Device Sync checkbox (stays checked on existing machines that already configured sync_dir)
        sync_on = bool(prefs.get("sync_enabled", bool(prefs.get("sync_dir"))))
        self.chk_sync_enabled = QCheckBox("Enable Cross-Device ROM && Save Sync (Syncthing / Cloud Folder)")
        self.chk_sync_enabled.setChecked(sync_on)
        g_lay.addWidget(self.chk_sync_enabled)

        self.sync_panel = QFrame()
        self.sync_panel.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        sp_lay = QHBoxLayout(self.sync_panel)
        sp_lay.setContentsMargins(10, 8, 10, 8)
        sp_lay.setSpacing(10)
        sync_txt = (
            f"Syncthing active · {syncthing_status['peers']} peer(s)"
            if syncthing_status.get("running")
            else "Configure Rando Sync folder & Syncthing"
        )
        self.lbl_sync_status = QLabel(sync_txt)
        self.lbl_sync_status.setStyleSheet(
            f"color: {'#4ADE80' if syncthing_status.get('running') else '#9AA7C2'}; font-weight: 600; border: none;"
        )
        btn_sync = QPushButton("Sync Settings && Setup...")
        btn_sync.clicked.connect(self.on_open_sync)
        sp_lay.addWidget(self.lbl_sync_status, 1)
        sp_lay.addWidget(btn_sync)
        self.sync_panel.setVisible(sync_on)
        g_lay.addWidget(self.sync_panel)

        self.chk_sync_enabled.toggled.connect(self._on_sync_toggled)
        g_lay.addStretch(1)
        tabs.addTab(t_gen, "General")

        # --- TAB 2: Video & Filters (with Quick Presets + Live Preview!) ---
        t_vid = QWidget()
        v_lay = QVBoxLayout(t_vid)
        v_lay.setSpacing(10)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        p_lbl = QLabel("Quick Look:")
        p_lbl.setStyleSheet("color: #C4BBFF; font-weight: 700; font-size: 12px;")
        preset_row.addWidget(p_lbl)
        for pkey, plbl in (("sharp", "Sharp Pixels"), ("smooth", "Smooth"), ("crt_lottes", "Classic CRT TV")):
            pbtn = QPushButton(plbl)
            pbtn.setStyleSheet("padding: 4px 10px; font-size: 11.5px;")
            pbtn.clicked.connect(lambda _=False, fk=pkey: self._select_video_preset(fk))
            preset_row.addWidget(pbtn)
        preset_row.addStretch(1)
        v_lay.addLayout(preset_row)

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
        tabs.addTab(t_vid, "Video")

        # --- TAB 3: Audio & Advanced Performance ---
        t_perf = QWidget()
        p_lay = QVBoxLayout(t_perf)
        p_lay.setSpacing(10)
        p_form = QFormLayout()
        p_form.setSpacing(10)
        p_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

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

        self.chk_rewind = QCheckBox("Enable Rewind (hold hotkey to undo mistakes — great for learning!)")
        self.chk_rewind.setChecked(bool(prefs.get("rewind", False)))
        p_lay.addWidget(self.chk_rewind)

        # Collapsible Advanced Emulator Options (hidden by default so beginners aren't overwhelmed)
        self.btn_adv_perf = QPushButton("▸ Advanced Emulator Settings (Fast-Forward, Run-Ahead, Focus)")
        self.btn_adv_perf.setCheckable(True)
        self.btn_adv_perf.setChecked(False)
        self.btn_adv_perf.setStyleSheet(
            "QPushButton { text-align: left; background: #10141E; color: #9AA7C2; border: 1px solid #263044; border-radius: 7px; padding: 6px 10px; font-weight: 600; }"
            "QPushButton:checked { color: #C4BBFF; border-color: #7C6CF6; }"
        )
        p_lay.addWidget(self.btn_adv_perf)

        self.adv_perf_frame = QFrame()
        self.adv_perf_frame.setStyleSheet(
            "QFrame { background-color: #10141E; border: 1px solid #263044; border-radius: 8px; }"
        )
        ap_lay = QVBoxLayout(self.adv_perf_frame)
        ap_lay.setContentsMargins(10, 8, 10, 8)
        ap_lay.setSpacing(8)
        ap_form = QFormLayout()
        ap_form.setSpacing(8)
        ap_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.ff_combo = QComboBox()
        cur_ff = str(prefs.get("fastforward_ratio", "3.0"))
        for i, (k, label) in enumerate(FASTFORWARD_OPTIONS):
            self.ff_combo.addItem(label, k)
            if k == cur_ff:
                self.ff_combo.setCurrentIndex(i)
        ap_form.addRow("Fast-Forward Speed:", self.ff_combo)

        self.ra_combo = QComboBox()
        cur_ra = str(prefs.get("runahead_frames", "0"))
        for i, (k, label) in enumerate(RUNAHEAD_OPTIONS):
            self.ra_combo.addItem(label, k)
            if k == cur_ra:
                self.ra_combo.setCurrentIndex(i)
        ap_form.addRow("Run-Ahead Latency:", self.ra_combo)
        ap_lay.addLayout(ap_form)

        self.chk_pause_unfocus = QCheckBox("Pause game when clicking outside RetroArch (keep off to click tracker freely)")
        self.chk_pause_unfocus.setChecked(bool(prefs.get("pause_nonactive", False)))
        ap_lay.addWidget(self.chk_pause_unfocus)

        self.adv_perf_frame.setVisible(False)
        self.btn_adv_perf.toggled.connect(self._toggle_adv_perf)
        p_lay.addWidget(self.adv_perf_frame)
        p_lay.addStretch(1)
        tabs.addTab(t_perf, "Audio")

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
        def _open_ra_remap() -> None:
            cmd = build_retroarch_launch_cmd(bg_gamepad_input=False)
            if os.name == "nt":
                if cmd and Path(cmd[0]).is_file():
                    subprocess.Popen(cmd, cwd=str(Path(cmd[0]).parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                try:
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                except Exception:
                    pass
        btn_ra_in.clicked.connect(_open_ra_remap)
        i_lay.addWidget(btn_ra_in)

        trouble_row = QHBoxLayout()
        trouble_row.setSpacing(8)
        btn_fix_ra = QPushButton("Fix Fast-Forward / Reset RetroArch Defaults")
        btn_fix_ra.setToolTip("Fixes stuck Fast-Forward or VSync issues in RetroArch without touching your saves or controls")
        btn_fix_ra.clicked.connect(self._fix_retroarch_defaults)
        trouble_row.addWidget(btn_fix_ra, 1)
        i_lay.addLayout(trouble_row)

        self.trouble_lbl = QLabel("")
        self.trouble_lbl.setWordWrap(True)
        self.trouble_lbl.setStyleSheet("color: #4ADE80; font-size: 11.5px;")
        i_lay.addWidget(self.trouble_lbl)

        i_lay.addStretch(1)
        tabs.addTab(t_in, "Controls & Fix")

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

    def _select_video_preset(self, filter_key: str) -> None:
        idx = self.filter_combo.findData(filter_key)
        if idx >= 0:
            self.filter_combo.setCurrentIndex(idx)

    def _toggle_adv_perf(self, checked: bool) -> None:
        self.adv_perf_frame.setVisible(checked)
        arrow = "▾" if checked else "▸"
        self.btn_adv_perf.setText(f"{arrow} Advanced Emulator Settings (Fast-Forward, Run-Ahead, Focus)")

    def _fix_retroarch_defaults(self) -> None:
        msg = reset_retroarch_stuck_defaults(self.ra_cfg_path, self.prefs)
        self.ff_combo.setCurrentIndex(max(0, self.ff_combo.findData("3.0")))
        self.chk_vsync.setChecked(True)
        self.chk_mute.setChecked(False)
        self.trouble_lbl.setText(f"✓ {msg}")

    def _on_filter_changed(self) -> None:
        idx = self.filter_combo.currentIndex()
        if 0 <= idx < len(VIDEO_FILTERS):
            key, _, desc, _ = VIDEO_FILTERS[idx]
            self.preview.set_filter(key)
            self.filter_desc.setText(desc)

    def _launch_split_editor(self) -> None:
        self.accept()
        self.on_edit_split()

    def _on_sync_toggled(self, checked: bool) -> None:
        self.sync_panel.setVisible(checked)
        self.prefs["sync_enabled"] = checked
        if checked:
            self.prefs.setdefault("auto_sync", True)
            if self.on_open_sync:
                self.on_open_sync()

    def _save(self) -> None:
        self.prefs["emulator"] = self.emu_combo.currentData() or "retroarch_bsnes_mercury"
        self.prefs["layout"] = self.layout_combo.currentData() or "auto"
        self.prefs["ap_overlay_corner"] = self.ap_corner_combo.currentData() or "top_right"
        self.prefs["ap_overlay_duration"] = int(self.ap_dur_spin.value())
        self.prefs["launch_timer"] = self.chk_timer.isChecked()
        self.prefs["enable_sni"] = self.chk_sni.isChecked()
        self.prefs["borderless"] = self.chk_borderless.isChecked()
        self.prefs["sync_enabled"] = self.chk_sync_enabled.isChecked()
        if not self.prefs["sync_enabled"]:
            self.prefs["auto_sync"] = False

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
