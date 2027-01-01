"""Stdlib-only JSON persistence and validation for Maze Battle desktop settings."""
from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

SETTINGS_FILENAME = "settings.json"

VALID_AIM_MODES: tuple[str, ...] = ("mouse_and_arrows", "arrows_only")
VALID_CAMERA_MODES: tuple[str, ...] = ("full_maze", "lock_player")
VALID_FONT_SCALES: tuple[int, ...] = (100, 115, 130)

CONTROL_BIND_KEYS: tuple[str, ...] = (
    "move_up",
    "move_down",
    "move_left",
    "move_right",
    "shoot",
    "medkit",
    "reinforcement",
    "fullscreen",
    "camera_mode",
)

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "audio": {
        "master_volume": 100,   # int 0..100
        "sfx_volume": 100,      # int 0..100
        "muted": False,         # bool
    },
    "controls": {
        "move_up": "W",
        "move_down": "S",
        "move_left": "A",
        "move_right": "D",
        "shoot": "SPACE",       # plus LMB always supported when aim_mode allows
        "medkit": "1",
        "reinforcement": "2",
        "fullscreen": "F11",
        "camera_mode": "F",
        "aim_mode": "mouse_and_arrows",  # "mouse_and_arrows" | "arrows_only"
    },
    "camera": {
        "mode": "lock_player",           # "full_maze" | "lock_player"
        "default_zoom": 1.0,             # float 1.0..3.0 (in 0.1 steps)
        "scroll_step_pct": 25,           # int 5..35
        "max_zoom": 4.0,                 # float 2.5..5.0
        "smooth_follow": True,           # bool (True -> lerp=4.0, False -> instant snap)
    },
    "display": {
        "font_scale": 100,               # int: 100 | 115 | 130
        "show_gd_tutorial": True,        # bool: show Ground Defense tutorial overlay
    },
}

# Canonical display name -> SDL2/pygame K_* keycode (works with or without pygame installed)
_KEY_NAME_TO_CODE: dict[str, int] = {
    **{chr(c).upper(): c for c in range(ord("a"), ord("z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    "SPACE": 32,
    "ENTER": 13,
    "ESC": 27,
    "TAB": 9,
    "BACKSPACE": 8,
    "DELETE": 127,
    "INSERT": 1073741897,
    "HOME": 1073741898,
    "END": 1073741901,
    "PAGEUP": 1073741899,
    "PAGEDOWN": 1073741902,
    "UP": 1073741906,
    "DOWN": 1073741905,
    "LEFT": 1073741904,
    "RIGHT": 1073741903,
    "SHIFT": 1073742049,
    "RSHIFT": 1073742053,
    "CTRL": 1073742048,
    "RCTRL": 1073742052,
    "ALT": 1073742050,
    "RALT": 1073742054,
    "CAPSLOCK": 1073741881,
    "F1": 1073741882,
    "F2": 1073741883,
    "F3": 1073741884,
    "F4": 1073741885,
    "F5": 1073741886,
    "F6": 1073741887,
    "F7": 1073741888,
    "F8": 1073741889,
    "F9": 1073741890,
    "F10": 1073741891,
    "F11": 1073741892,
    "F12": 1073741893,
    "MINUS": 45,
    "EQUALS": 61,
    "LEFTBRACKET": 91,
    "RIGHTBRACKET": 93,
    "SEMICOLON": 59,
    "QUOTE": 39,
    "COMMA": 44,
    "PERIOD": 46,
    "SLASH": 47,
    "BACKSLASH": 92,
    "BACKQUOTE": 96,
    "KP0": 1073741922,
    "KP1": 1073741913,
    "KP2": 1073741914,
    "KP3": 1073741915,
    "KP4": 1073741916,
    "KP5": 1073741917,
    "KP6": 1073741918,
    "KP7": 1073741919,
    "KP8": 1073741920,
    "KP9": 1073741921,
    "KP_ENTER": 1073741912,
    "KP_PLUS": 1073741911,
    "KP_MINUS": 1073741910,
    "KP_MULTIPLY": 1073741909,
    "KP_DIVIDE": 1073741908,
}

_KEY_ALIASES: dict[str, str] = {
    "RETURN": "ENTER",
    "ESCAPE": "ESC",
    "DEL": "DELETE",
    "INS": "INSERT",
    "PGUP": "PAGEUP",
    "PAGE UP": "PAGEUP",
    "PGDN": "PAGEDOWN",
    "PAGE DOWN": "PAGEDOWN",
    "LSHIFT": "SHIFT",
    "LEFT SHIFT": "SHIFT",
    "LEFT_SHIFT": "SHIFT",
    "RIGHT SHIFT": "RSHIFT",
    "RIGHT_SHIFT": "RSHIFT",
    "LCTRL": "CTRL",
    "LEFT CTRL": "CTRL",
    "LEFT_CTRL": "CTRL",
    "CONTROL": "CTRL",
    "RIGHT CTRL": "RCTRL",
    "RIGHT_CTRL": "RCTRL",
    "LALT": "ALT",
    "LEFT ALT": "ALT",
    "LEFT_ALT": "ALT",
    "RIGHT ALT": "RALT",
    "RIGHT_ALT": "RALT",
    "CAPS LOCK": "CAPSLOCK",
    "CAPS_LOCK": "CAPSLOCK",
    "-": "MINUS",
    "=": "EQUALS",
    "[": "LEFTBRACKET",
    "]": "RIGHTBRACKET",
    ";": "SEMICOLON",
    "'": "QUOTE",
    ",": "COMMA",
    ".": "PERIOD",
    "/": "SLASH",
    "\\": "BACKSLASH",
    "`": "BACKQUOTE",
}

_CODE_TO_KEY_NAME: dict[int, str] = {code: name for name, code in _KEY_NAME_TO_CODE.items()}


def default_settings_path() -> Path:
    """Return the default Desktop settings.json path inside the app directory."""
    return Path(__file__).resolve().parent / SETTINGS_FILENAME


def default_settings() -> dict[str, dict[str, Any]]:
    """Return a fresh deep copy of DEFAULT_SETTINGS."""
    return copy.deepcopy(DEFAULT_SETTINGS)


def _normalize_key_token(name: Any) -> str | None:
    if not isinstance(name, str):
        return None
    token = " ".join(name.strip().split()).upper()
    if not token:
        return None
    return _KEY_ALIASES.get(token, token)


def key_name_to_pygame_code(name: str) -> int | None:
    """Map a clean display key name (e.g. 'W', 'SPACE', 'F11', 'SHIFT') to its pygame keycode."""
    canonical = _normalize_key_token(name)
    if canonical is None:
        return None
    code = _KEY_NAME_TO_CODE.get(canonical)
    if code is not None:
        return code
    try:
        import pygame  # type: ignore[import-not-found]

        attr = getattr(pygame, f"K_{canonical}", None)
        if attr is None:
            attr = getattr(pygame, f"K_{canonical.lower()}", None)
        if isinstance(attr, int) and not isinstance(attr, bool):
            return attr
        if pygame.get_init():
            return int(pygame.key.key_code(name.strip().lower()))
    except Exception:
        return None
    return None


def pygame_code_to_key_name(code: int) -> str | None:
    """Map a pygame keycode back to a clean canonical display name without requiring pygame."""
    if isinstance(code, bool) or not isinstance(code, int):
        return None
    known = _CODE_TO_KEY_NAME.get(code)
    if known is not None:
        return known
    try:
        import pygame  # type: ignore[import-not-found]

        if not pygame.get_init():
            return None
        raw_name = pygame.key.name(code)
        if not raw_name or raw_name == "unknown key":
            return None
        return _normalize_key_token(raw_name)
    except Exception:
        return None


def _parse_int_clamped(value: Any, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(low, min(high, int(round(num))))


def _parse_float_clamped(
    value: Any,
    low: float,
    high: float,
    default: float,
    step: float | None = None,
) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    num = max(low, min(high, num))
    if step is not None and step > 0.0:
        num = round(num / step) * step
        num = max(low, min(high, num))
    return round(num, 1)


def _parse_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(float(value)):
            return bool(value)
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    return default


def _parse_keybind(value: Any, default: str) -> str:
    canonical = _normalize_key_token(value)
    if canonical is None:
        return default
    if canonical in _KEY_NAME_TO_CODE:
        return canonical
    code = key_name_to_pygame_code(canonical)
    if code is None:
        return default
    mapped = pygame_code_to_key_name(code)
    return mapped or canonical


def sanitize_settings(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate, coerce, and clamp a raw settings mapping into a safe settings dict."""
    clean = default_settings()
    if not isinstance(raw, dict):
        return clean

    # Audio
    raw_audio = raw.get("audio")
    if isinstance(raw_audio, dict):
        clean["audio"]["master_volume"] = _parse_int_clamped(
            raw_audio.get("master_volume"), 0, 100, DEFAULT_SETTINGS["audio"]["master_volume"]
        )
        clean["audio"]["sfx_volume"] = _parse_int_clamped(
            raw_audio.get("sfx_volume"), 0, 100, DEFAULT_SETTINGS["audio"]["sfx_volume"]
        )
        clean["audio"]["muted"] = _parse_bool(
            raw_audio.get("muted"), DEFAULT_SETTINGS["audio"]["muted"]
        )

    # Controls
    raw_controls = raw.get("controls")
    if isinstance(raw_controls, dict):
        for action in CONTROL_BIND_KEYS:
            clean["controls"][action] = _parse_keybind(
                raw_controls.get(action), DEFAULT_SETTINGS["controls"][action]
            )
        aim_mode = raw_controls.get("aim_mode")
        if isinstance(aim_mode, str) and aim_mode.strip() in VALID_AIM_MODES:
            clean["controls"]["aim_mode"] = aim_mode.strip()

    # Camera
    raw_camera = raw.get("camera")
    if isinstance(raw_camera, dict):
        cam_mode = raw_camera.get("mode")
        if isinstance(cam_mode, str) and cam_mode.strip() in VALID_CAMERA_MODES:
            clean["camera"]["mode"] = cam_mode.strip()
        max_zoom = _parse_float_clamped(
            raw_camera.get("max_zoom"),
            2.5,
            5.0,
            DEFAULT_SETTINGS["camera"]["max_zoom"],
            step=0.1,
        )
        clean["camera"]["max_zoom"] = max_zoom
        clean["camera"]["default_zoom"] = _parse_float_clamped(
            raw_camera.get("default_zoom"),
            1.0,
            min(3.0, max_zoom),
            DEFAULT_SETTINGS["camera"]["default_zoom"],
            step=0.1,
        )
        clean["camera"]["scroll_step_pct"] = _parse_int_clamped(
            raw_camera.get("scroll_step_pct"),
            5,
            35,
            DEFAULT_SETTINGS["camera"]["scroll_step_pct"],
        )
        clean["camera"]["smooth_follow"] = _parse_bool(
            raw_camera.get("smooth_follow"),
            DEFAULT_SETTINGS["camera"]["smooth_follow"],
        )

    # Display
    raw_display = raw.get("display")
    if isinstance(raw_display, dict):
        fs_raw = raw_display.get("font_scale")
        if not isinstance(fs_raw, bool) and fs_raw is not None:
            try:
                fs_float = float(fs_raw)
                if math.isfinite(fs_float) and fs_float.is_integer():
                    fs_int = int(fs_float)
                    if fs_int in VALID_FONT_SCALES:
                        clean["display"]["font_scale"] = fs_int
            except (TypeError, ValueError):
                pass
        clean["display"]["show_gd_tutorial"] = _parse_bool(
            raw_display.get("show_gd_tutorial"),
            DEFAULT_SETTINGS["display"]["show_gd_tutorial"],
        )

    return clean


def load_settings(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Load settings from JSON, failing open to sanitized defaults on any error."""
    target = Path(path) if path is not None else default_settings_path()
    try:
        text = target.read_text(encoding="utf-8")
        raw = json.loads(text)
    except Exception:
        return default_settings()
    return sanitize_settings(raw)


def save_settings(data: Any, path: str | Path | None = None) -> bool:
    """Sanitize and atomically persist settings to JSON via temp file + os.replace."""
    clean = sanitize_settings(data)
    target = Path(path) if path is not None else default_settings_path()
    tmp_path: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            json.dump(clean, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, str(target))
        tmp_path = None
        return True
    except OSError:
        return False
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def effective_volume(settings: dict[str, Any] | None) -> float:
    """Compute effective SFX gain in [0.0, 1.0]: 0.0 if muted else (master/100) * (sfx/100)."""
    if isinstance(settings, dict) and "audio" in settings:
        audio = sanitize_settings(settings)["audio"]
    elif isinstance(settings, dict) and any(
        k in settings for k in ("master_volume", "sfx_volume", "muted")
    ):
        audio = sanitize_settings({"audio": settings})["audio"]
    else:
        audio = default_settings()["audio"]

    if audio["muted"]:
        return 0.0
    gain = (audio["master_volume"] / 100.0) * (audio["sfx_volume"] / 100.0)
    return max(0.0, min(1.0, gain))


def find_keybind_conflicts(controls: dict[str, Any] | None) -> dict[str, list[str]]:
    """Return {key_name: [action1, action2, ...]} for any key assigned to 2+ actions."""
    if not isinstance(controls, dict):
        return {}
    if "controls" in controls and isinstance(controls["controls"], dict):
        controls = controls["controls"]

    key_to_actions: dict[str, list[str]] = {}
    for action in CONTROL_BIND_KEYS:
        if action not in controls:
            continue
        key_name = _normalize_key_token(controls.get(action))
        if not key_name:
            continue
        key_to_actions.setdefault(key_name, []).append(action)

    return {key: actions for key, actions in key_to_actions.items() if len(actions) > 1}
