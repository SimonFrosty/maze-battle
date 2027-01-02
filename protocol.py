"""Shared wire contract, Room Code codec, and strict boundary validators for Maze Battle."""
from __future__ import annotations

import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
from typing import Any
from urllib.parse import urlparse

PROTOCOL_VERSION = 1
MAX_PACKET_BYTES = 4096
MAX_SIGNAL_PACKET_BYTES = 65536
MIN_PLAYERS = 2
TILES_MAX_PLAYERS = 6
MAX_PLAYERS = 9
COUNTDOWN_SEC = 3.0


def _read_app_version() -> str:
    try:
        raw = (Path(__file__).resolve().parent / "VERSION").read_text(encoding="utf-8").strip()
        if raw:
            return raw if raw.lower().startswith("v") else f"v{raw}"
    except Exception:
        pass
    return "v1.2.0"


APP_VERSION = _read_app_version()

MODE_TILES = "TILES_COLORING"
MODE_ESCAPE = "ESCAPE_MASTER"
MODE_BULLET = "BULLET_ATTACK"
MODE_HIDE = "HIDE_AND_SEEK"
MODE_GROUND = "GROUND_DEFENSE"

GAMEMODE_CATALOG = (
    {
        "id": MODE_TILES,
        "name": "TILES COLORING",
        "playable": True,
        "min_players": MIN_PLAYERS,
        "max_players": TILES_MAX_PLAYERS,
        "summary": "Paint floor tiles & collect fruit waves.",
    },
    {
        "id": MODE_ESCAPE,
        "name": "ESCAPE MASTER",
        "playable": True,
        "min_players": MIN_PLAYERS,
        "max_players": MAX_PLAYERS,
        "summary": "Race from BLUE start to GREEN exit.",
    },
    {
        "id": MODE_BULLET,
        "name": "BULLET ATTACK",
        "playable": False,
        "min_players": MIN_PLAYERS,
        "max_players": MAX_PLAYERS,
        "summary": "Coming soon — unplayable in this version.",
    },
    {
        "id": MODE_HIDE,
        "name": "HIDE AND SEEK",
        "playable": False,
        "min_players": MIN_PLAYERS,
        "max_players": MAX_PLAYERS,
        "summary": "Coming soon — unplayable in this version.",
    },
    {
        "id": MODE_GROUND,
        "name": "GROUND DEFENSE",
        "playable": True,
        "min_players": 1,
        "max_players": MAX_PLAYERS,
        "summary": "Co-op PvE base defense against spreading neoplasm & AI waves.",
    },
)

VALID_GAMEMODES = {m["id"] for m in GAMEMODE_CATALOG}
PLAYABLE_GAMEMODES = {m["id"] for m in GAMEMODE_CATALOG if m["playable"]}
GAMEMODE_MIN_PLAYERS = {m["id"]: m["min_players"] for m in GAMEMODE_CATALOG}
GAMEMODE_MAX_PLAYERS = {m["id"]: m["max_players"] for m in GAMEMODE_CATALOG}

GD_DIFF_EASY = "EASY"
GD_DIFF_MEDIUM = "MEDIUM"
GD_DIFF_HARD = "HARD"
GD_DIFF_INSANE = "INSANE"
VALID_GD_DIFFICULTIES = {GD_DIFF_EASY, GD_DIFF_MEDIUM, GD_DIFF_HARD, GD_DIFF_INSANE}
GD_PULSE_SPEED_BY_DIFF = {
    GD_DIFF_EASY: 3.0,
    GD_DIFF_MEDIUM: 4.0,
    GD_DIFF_HARD: 5.0,
    GD_DIFF_INSANE: 5.0,
}
GD_UNIT_KIND_NORMAL = 0
GD_UNIT_KIND_ASSASSIN = 1
GD_MIN_GRID = 35
GD_MIN_NEUTRAL_POIS = 3
GD_MAX_NEUTRAL_POIS = 32
GD_NEUTRAL_LOW = "LOW"
GD_NEUTRAL_NORMAL = "NORMAL"
GD_NEUTRAL_HIGH = "HIGH"
GD_NEUTRAL_PRESETS = (GD_NEUTRAL_LOW, GD_NEUTRAL_NORMAL, GD_NEUTRAL_HIGH)
_GD_NEUTRAL_BASE_BY_PRESET = {
    GD_NEUTRAL_LOW: 4,
    GD_NEUTRAL_NORMAL: 6,
    GD_NEUTRAL_HIGH: 8,
}


def gd_neutral_flag_count(maze_size: int, preset: str = GD_NEUTRAL_NORMAL) -> int:
    """Compute non-linearly scaled Ground Defense neutral flag count for maze_size and preset."""
    base = _GD_NEUTRAL_BASE_BY_PRESET.get(str(preset).upper(), 6)
    n = max(GD_MIN_GRID, int(maze_size))
    return max(1, int(round(base * ((n / 35.0) ** 1.15))))


def gd_red_coin_cap(maze_size: int, player_count: int = 1) -> int:
    """Compute dual-scaled Ground Defense simultaneous red coin cap for maze_size and connected player_count."""
    n = max(GD_MIN_GRID, int(maze_size))
    base_maze_cap = max(4, int(round(4.0 * ((n / 35.0) ** 1.26))))
    p_eff = max(1, min(5, int(player_count)))
    return max(4, int(round(base_maze_cap * (1.0 + 0.75 * (((p_eff - 1) / 4.0) ** 0.7)))))


def is_playable_gamemode(gamemode: str) -> bool:
    """Return True only for gamemodes playable in this version."""
    return gamemode in PLAYABLE_GAMEMODES


def min_players_for_gamemode(gamemode: str) -> int:
    """Return per-gamemode minimum player count (1 for Ground Defense, 2 for others)."""
    return GAMEMODE_MIN_PLAYERS.get(gamemode, MIN_PLAYERS)


def max_players_for_gamemode(gamemode: str) -> int:
    """Return per-gamemode player cap (6 for Tiles Coloring, 9 for Escape Master / others)."""
    return GAMEMODE_MAX_PLAYERS.get(gamemode, MAX_PLAYERS)


DENSITY_SPARSE = "SPARSE"
DENSITY_DENSE = "DENSE"
DENSITY_CUSTOM = "CUSTOM"
VALID_DENSITY_MODES = {DENSITY_SPARSE, DENSITY_DENSE, DENSITY_CUSTOM}

MAZE_GEN_V1 = "V1"
MAZE_GEN_V2 = "V2"
VALID_MAZE_GENS = (MAZE_GEN_V1, MAZE_GEN_V2)

# 9 distinct player shapes & colors (Blue & Bright Green remain reserved for Escape Master start/exit tiles)
PLAYER_SLOTS = (
    {"slot": 0, "shape": "CIRCLE", "color_name": "CYAN", "rgb": (56, 189, 248)},
    {"slot": 1, "shape": "TRIANGLE", "color_name": "YELLOW", "rgb": (250, 204, 21)},
    {"slot": 2, "shape": "SQUARE", "color_name": "MAGENTA", "rgb": (232, 121, 249)},
    {"slot": 3, "shape": "DIAMOND", "color_name": "ORANGE", "rgb": (251, 146, 60)},
    {"slot": 4, "shape": "PENTAGON", "color_name": "LIME", "rgb": (163, 230, 53)},
    {"slot": 5, "shape": "HEXAGON", "color_name": "VIOLET", "rgb": (167, 139, 250)},
    {"slot": 6, "shape": "STAR", "color_name": "CORAL", "rgb": (251, 113, 133)},
    {"slot": 7, "shape": "CROSS", "color_name": "TEAL", "rgb": (45, 212, 191)},
    {"slot": 8, "shape": "OCTAGON", "color_name": "SILVER", "rgb": (226, 232, 240)},
)

START_TILE_RGB = (37, 99, 235)   # Reserved BLUE start tile (Escape Master)
EXIT_TILE_RGB = (34, 197, 94)    # Reserved GREEN exit tile (Escape Master)
FRUIT_RGB = (244, 63, 94)        # Fruit accent color

DIRECTIONS = {
    "UP": (0, -1),
    "DOWN": (0, 1),
    "LEFT": (-1, 0),
    "RIGHT": (1, 0),
}

# Per-cell 4-bit edge-wall bitmask flags (walls live on tile borders, every N x N cell is walkable)
WALL_UP = 1
WALL_RIGHT = 2
WALL_DOWN = 4
WALL_LEFT = 8

DIR_WALL_BITS = {
    "UP": WALL_UP,
    "RIGHT": WALL_RIGHT,
    "DOWN": WALL_DOWN,
    "LEFT": WALL_LEFT,
}

PING = "PING"
PONG = "PONG"
MOVE_POS = "MOVE_POS"
RTC_OFFER = "RTC_OFFER"
RTC_ANSWER = "RTC_ANSWER"
RTC_ICE = "RTC_ICE"
RTC_SIGNAL_TYPES = frozenset({RTC_OFFER, RTC_ANSWER, RTC_ICE})
FAST_CHANNEL_TYPES = frozenset({MOVE_POS, "MOVE", "AIM", PING, PONG})

ALLOWED_CLIENT_TYPES = {
    "JOIN",
    "MOVE",
    MOVE_POS,
    "AIM",
    "SHOOT",
    "USE_MEDKIT",
    "BUY_ALLY_UNIT",
    "REVIVE",
    "UPDATE_SETTINGS",
    "START_GAME",
    "RETURN_LOBBY",
    "ABORT_GAME",
    PING,
    RTC_OFFER,
    RTC_ANSWER,
    RTC_ICE,
}
ALLOWED_SERVER_TYPES = {
    "WELCOME",
    "LOBBY_STATE",
    "GAME_START",
    "STATE_UPDATE",
    "GAME_OVER",
    "ERROR",
    PONG,
    RTC_OFFER,
    RTC_ANSWER,
    RTC_ICE,
}

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TOKEN_RE = re.compile(r"^[A-Z0-9]{6,32}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.\-]+$")
_TRYCF_URL_RE = re.compile(r"(?:https?|wss?)://([a-z0-9\-]+)\.trycloudflare\.com", re.IGNORECASE)

DEFAULT_RELAY_URL = "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev"
MB2_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
MB2_ROOM_ID_LEN = 6
_MB2_ALPHABET_SET = frozenset(MB2_ALPHABET)
_MB2_LOOKALIKE_TABLE = str.maketrans({"I": "1", "L": "1", "O": "0"})


class ProtocolError(ValueError):
    """Consistent structured error raised at protocol and input boundaries."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def make_error_packet(code: str, message: str) -> dict[str, Any]:
    return {"type": "ERROR", "error": {"code": code, "message": message}}


def generate_room_token() -> str:
    return secrets.token_hex(8).upper()


def verify_room_token(expected: str, provided: str) -> bool:
    if not isinstance(expected, str) or not isinstance(provided, str):
        return False
    return hmac.compare_digest(expected.strip().upper().encode("utf-8"), provided.strip().upper().encode("utf-8"))


def get_relay_base_url() -> str:
    raw = os.environ.get("MAZE_BATTLE_RELAY_URL", "").strip() or DEFAULT_RELAY_URL
    url = raw.rstrip("/")
    parsed = urlparse(url)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ProtocolError("INVALID_RELAY_URL", f"Invalid relay URL port: {url!r}") from exc
    if parsed.scheme.lower() not in ("ws", "wss") or not parsed.hostname:
        raise ProtocolError("INVALID_RELAY_URL", "Relay URL must use ws:// or wss:// with a valid hostname.")
    return url


def generate_mb2_room_id() -> str:
    return "".join(secrets.choice(MB2_ALPHABET) for _ in range(MB2_ROOM_ID_LEN))


def normalize_mb2_room_id(raw: str) -> str:
    if not isinstance(raw, str):
        raise ProtocolError("INVALID_ROOM_CODE", "Relay room ID must be text.")
    cleaned = raw.strip().upper().translate(_MB2_LOOKALIKE_TABLE)
    if len(cleaned) != MB2_ROOM_ID_LEN or any(ch not in _MB2_ALPHABET_SET for ch in cleaned):
        raise ProtocolError("INVALID_ROOM_CODE", "Relay room ID must be 6 Crockford Base32 characters.")
    return cleaned


def encode_relay_room_code(room_id: str) -> str:
    norm = normalize_mb2_room_id(room_id)
    return f"MB2-{norm}"


def encode_tunnel_room_code(tunnel_url_or_slug: str, token: str) -> str:
    raw = (tunnel_url_or_slug or "").strip()
    m = _TRYCF_URL_RE.search(raw)
    slug = m.group(1).lower() if m else raw.lower()
    clean_token = (token or "").strip().upper()
    if not _SLUG_RE.match(slug) or not _TOKEN_RE.match(clean_token):
        raise ProtocolError("INVALID_ROOM_CODE", "Invalid tunnel slug or room token.")
    return f"MB1-{slug}-{clean_token}"


def encode_local_room_code(host: str, port: int, token: str) -> str:
    clean_host = (host or "").strip()
    clean_token = (token or "").strip().upper()
    if not _HOST_RE.match(clean_host) or not isinstance(port, int) or not (1 <= port <= 65535) or not _TOKEN_RE.match(clean_token):
        raise ProtocolError("INVALID_ROOM_CODE", "Invalid local host, port, or room token.")
    return f"MBL-{clean_host}:{port}-{clean_token}"


def decode_room_code(code: str) -> dict[str, Any]:
    raw = (code or "").strip()
    if raw.upper().startswith("MB2-"):
        room_id = normalize_mb2_room_id(raw[4:])
        return {
            "kind": "relay",
            "room_code": f"MB2-{room_id}",
            "room_id": room_id,
            "ws_url": f"{get_relay_base_url()}/room/{room_id}",
            "token": room_id,
        }

    if raw.upper().startswith("MB1-"):
        body = raw[4:]
        if "-" not in body:
            raise ProtocolError("INVALID_ROOM_CODE", "Malformed tunnel Room Code.")
        slug_part, token_part = body.rsplit("-", 1)
        slug = slug_part.lower()
        token = token_part.upper()
        if not slug or not _SLUG_RE.match(slug) or not _TOKEN_RE.match(token):
            raise ProtocolError("INVALID_ROOM_CODE", "Invalid tunnel Room Code format.")
        return {
            "kind": "tunnel",
            "slug": slug,
            "ws_url": f"wss://{slug}.trycloudflare.com",
            "token": token,
        }

    if raw.upper().startswith("MBL-"):
        body = raw[4:]
        if "-" not in body or ":" not in body:
            raise ProtocolError("INVALID_ROOM_CODE", "Malformed local Room Code.")
        addr_part, token_part = body.rsplit("-", 1)
        if ":" not in addr_part:
            raise ProtocolError("INVALID_ROOM_CODE", "Missing port in local Room Code.")
        host_part, port_str = addr_part.rsplit(":", 1)
        token = token_part.upper()
        try:
            port = int(port_str)
        except ValueError as exc:
            raise ProtocolError("INVALID_ROOM_CODE", "Port must be an integer.") from exc
        if not host_part or not _HOST_RE.match(host_part) or not (1 <= port <= 65535) or not _TOKEN_RE.match(token):
            raise ProtocolError("INVALID_ROOM_CODE", "Invalid local Room Code host, port, or token.")
        return {
            "kind": "local",
            "host": host_part,
            "port": port,
            "ws_url": f"ws://{host_part}:{port}",
            "token": token,
        }

    raise ProtocolError("INVALID_ROOM_CODE", "Room Code must start with MB2-, MB1-, or MBL-.")


def sanitize_username(name: str) -> str:
    if not isinstance(name, str):
        raise ProtocolError("VALIDATION_ERROR", "Username must be text.")
    cleaned = "".join(ch for ch in name.strip() if ch.isprintable() and ch not in "\r\n\t")[:16].strip()
    if not cleaned:
        raise ProtocolError("VALIDATION_ERROR", "Username cannot be empty.")
    return cleaned


def default_lobby_settings() -> dict[str, Any]:
    return {
        "gamemode": MODE_TILES,
        "grid_size": 25,
        "density_mode": DENSITY_SPARSE,
        "custom_density": 35,
        "duration_sec": 120,
        "respawn_fruits": False,
        "respawn_interval_sec": 20,
        "fruits_per_wave": 1,
        "max_waves": 0,
        "takeover_tiles": False,
        "gd_difficulty": GD_DIFF_MEDIUM,
        "gd_neutral_preset": GD_NEUTRAL_NORMAL,
        "gd_neutral_pois": gd_neutral_flag_count(GD_MIN_GRID, GD_NEUTRAL_NORMAL),
        "maze_gen": MAZE_GEN_V1,
    }


def validate_lobby_settings(raw: dict[str, Any], dev_mode: bool = False) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ProtocolError("VALIDATION_ERROR", "Settings must be a JSON object.")

    base = default_lobby_settings()
    gamemode = raw.get("gamemode", base["gamemode"])
    if gamemode not in VALID_GAMEMODES:
        raise ProtocolError("VALIDATION_ERROR", f"Unsupported gamemode: {gamemode}")

    default_grid = max(GD_MIN_GRID, base["grid_size"]) if gamemode == MODE_GROUND else base["grid_size"]
    grid_size = raw.get("grid_size", default_grid)
    if not isinstance(grid_size, int) or isinstance(grid_size, bool):
        raise ProtocolError("VALIDATION_ERROR", "grid_size must be an integer.")
    if gamemode == MODE_GROUND:
        min_grid, max_grid = (GD_MIN_GRID, 100) if dev_mode else (GD_MIN_GRID, 50)
    else:
        min_grid, max_grid = (10, 100) if dev_mode else (20, 50)
    if not (min_grid <= grid_size <= max_grid):
        raise ProtocolError("VALIDATION_ERROR", f"grid_size must be between {min_grid} and {max_grid}.")

    density_mode = raw.get("density_mode", base["density_mode"])
    if density_mode not in VALID_DENSITY_MODES:
        raise ProtocolError("VALIDATION_ERROR", f"Invalid density_mode: {density_mode}")
    if density_mode == DENSITY_CUSTOM and not dev_mode:
        raise ProtocolError("VALIDATION_ERROR", "Custom wall density requires DEVELOPER mode.")

    custom_density = raw.get("custom_density", base["custom_density"])
    if not isinstance(custom_density, (int, float)) or isinstance(custom_density, bool) or not math.isfinite(custom_density):
        raise ProtocolError("VALIDATION_ERROR", "custom_density must be a finite number.")
    custom_density_int = int(round(custom_density))
    if density_mode == DENSITY_CUSTOM and not (5 <= custom_density_int <= 85):
        raise ProtocolError("VALIDATION_ERROR", "Custom wall density must be between 5% and 85%.")

    duration_sec = raw.get("duration_sec", base["duration_sec"])
    if not isinstance(duration_sec, int) or isinstance(duration_sec, bool) or not (60 <= duration_sec <= 300):
        raise ProtocolError("VALIDATION_ERROR", "duration_sec must be between 60 and 300 seconds (1-5 minutes).")

    respawn_fruits = bool(raw.get("respawn_fruits", False))
    takeover_tiles = bool(raw.get("takeover_tiles", False))
    if dev_mode and "respawn_interval_sec" in raw:
        interval = raw["respawn_interval_sec"]
        if not isinstance(interval, int) or isinstance(interval, bool) or not (10 <= interval <= 300):
            raise ProtocolError("VALIDATION_ERROR", "Developer respawn_interval_sec must be 10..300 seconds.")
    else:
        interval = max(10, duration_sec // 6)

    if dev_mode and "fruits_per_wave" in raw:
        per_wave = raw["fruits_per_wave"]
        if not isinstance(per_wave, int) or isinstance(per_wave, bool) or not (1 <= per_wave <= 10):
            raise ProtocolError("VALIDATION_ERROR", "Developer fruits_per_wave must be 1..10.")
    else:
        per_wave = 1

    gd_difficulty = raw.get("gd_difficulty", base["gd_difficulty"])
    if gd_difficulty not in VALID_GD_DIFFICULTIES:
        raise ProtocolError("VALIDATION_ERROR", f"Invalid gd_difficulty: {gd_difficulty}")

    has_preset = "gd_neutral_preset" in raw and raw["gd_neutral_preset"] is not None
    gd_neutral_preset_raw = raw.get("gd_neutral_preset", base["gd_neutral_preset"])
    if not isinstance(gd_neutral_preset_raw, str) or gd_neutral_preset_raw.upper() not in GD_NEUTRAL_PRESETS:
        raise ProtocolError("VALIDATION_ERROR", f"Invalid gd_neutral_preset: {gd_neutral_preset_raw}")
    gd_neutral_preset = gd_neutral_preset_raw.upper()

    if has_preset or "gd_neutral_pois" not in raw:
        gd_neutral_pois = gd_neutral_flag_count(max(GD_MIN_GRID, grid_size), gd_neutral_preset)
    else:
        gd_neutral_pois = raw["gd_neutral_pois"]
        if (
            not isinstance(gd_neutral_pois, int)
            or isinstance(gd_neutral_pois, bool)
            or not (GD_MIN_NEUTRAL_POIS <= gd_neutral_pois <= GD_MAX_NEUTRAL_POIS)
        ):
            raise ProtocolError(
                "VALIDATION_ERROR",
                f"gd_neutral_pois must be an integer between {GD_MIN_NEUTRAL_POIS} and {GD_MAX_NEUTRAL_POIS}.",
            )

    if dev_mode:
        maze_gen = raw.get("maze_gen", MAZE_GEN_V1)
        if maze_gen not in VALID_MAZE_GENS:
            raise ProtocolError("VALIDATION_ERROR", f"Invalid maze_gen: {maze_gen}")
    else:
        maze_gen = MAZE_GEN_V1

    return {
        "gamemode": gamemode,
        "grid_size": grid_size,
        "density_mode": density_mode,
        "custom_density": max(5, min(85, custom_density_int)),
        "duration_sec": duration_sec,
        "respawn_fruits": respawn_fruits,
        "respawn_interval_sec": interval,
        "fruits_per_wave": per_wave,
        "max_waves": min(5, max(0, (duration_sec - 1) // interval)) if respawn_fruits else 0,
        "takeover_tiles": takeover_tiles,
        "gd_difficulty": gd_difficulty,
        "gd_neutral_preset": gd_neutral_preset,
        "gd_neutral_pois": gd_neutral_pois,
        "maze_gen": maze_gen,
    }


def encode_packet(packet: dict[str, Any]) -> str:
    return json.dumps(packet, separators=(",", ":"))


def _reject_json_constant(constant: str) -> Any:
    raise ProtocolError("VALIDATION_ERROR", f"Non-finite JSON constant {constant!r} is disallowed.")


def parse_packet(raw: str | bytes, allowed_types: set[str]) -> dict[str, Any]:
    if isinstance(raw, str):
        raw_bytes = raw.encode("utf-8", errors="strict")
    elif isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    else:
        raise ProtocolError("VALIDATION_ERROR", "Packet must be str or bytes.")

    if len(raw_bytes) > MAX_SIGNAL_PACKET_BYTES:
        raise ProtocolError("PAYLOAD_TOO_LARGE", f"Packet exceeds {MAX_SIGNAL_PACKET_BYTES} byte limit.")

    try:
        data = json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_json_constant)
    except ProtocolError:
        raise
    except Exception as exc:
        if len(raw_bytes) > MAX_PACKET_BYTES:
            raise ProtocolError("PAYLOAD_TOO_LARGE", f"Packet exceeds {MAX_PACKET_BYTES} byte limit.") from exc
        raise ProtocolError("VALIDATION_ERROR", "Invalid JSON payload.") from exc

    if not isinstance(data, dict):
        if len(raw_bytes) > MAX_PACKET_BYTES:
            raise ProtocolError("PAYLOAD_TOO_LARGE", f"Packet exceeds {MAX_PACKET_BYTES} byte limit.")
        raise ProtocolError("VALIDATION_ERROR", "Packet root must be a JSON object.")

    pkt_type = data.get("type")
    if len(raw_bytes) > MAX_PACKET_BYTES and pkt_type not in RTC_SIGNAL_TYPES:
        raise ProtocolError("PAYLOAD_TOO_LARGE", f"Packet exceeds {MAX_PACKET_BYTES} byte limit.")
    if not isinstance(pkt_type, str) or pkt_type not in allowed_types:
        raise ProtocolError("VALIDATION_ERROR", f"Disallowed packet type: {pkt_type!r}")

    if pkt_type == "JOIN":
        sanitize_username(data.get("username", ""))
        token = data.get("token", "")
        if not isinstance(token, str) or not _TOKEN_RE.match(token.strip().upper()):
            raise ProtocolError("AUTH_FAILED", "Missing or malformed room token.")
    elif pkt_type == "MOVE":
        if data.get("direction") not in DIRECTIONS:
            raise ProtocolError("VALIDATION_ERROR", "Invalid move direction.")
        if "seq" in data and data["seq"] is not None:
            seq = data["seq"]
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0 or seq > 2_147_483_647:
                raise ProtocolError("VALIDATION_ERROR", "Invalid move sequence number.")
    elif pkt_type == MOVE_POS:
        x = data.get("x")
        y = data.get("y")
        seq = data.get("seq")
        if (
            not isinstance(x, int) or isinstance(x, bool) or not (0 <= x <= 255)
            or not isinstance(y, int) or isinstance(y, bool) or not (0 <= y <= 255)
        ):
            raise ProtocolError("VALIDATION_ERROR", "MOVE_POS requires integer x and y in 0..255.")
        if not isinstance(seq, int) or isinstance(seq, bool) or not (1 <= seq <= 2_147_483_647):
            raise ProtocolError("VALIDATION_ERROR", "MOVE_POS requires integer seq in 1..2147483647.")
        if "steps" in data and data["steps"] is not None:
            steps = data["steps"]
            if not isinstance(steps, list) or len(steps) > 16:
                raise ProtocolError("VALIDATION_ERROR", "MOVE_POS steps must be a list of at most 16 coordinate pairs.")
            for pair in steps:
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not isinstance(pair[0], int) or isinstance(pair[0], bool) or not (0 <= pair[0] <= 255)
                    or not isinstance(pair[1], int) or isinstance(pair[1], bool) or not (0 <= pair[1] <= 255)
                ):
                    raise ProtocolError("VALIDATION_ERROR", "MOVE_POS steps entries must be [int, int] in 0..255.")
    elif pkt_type == "AIM":
        if data.get("direction") not in DIRECTIONS:
            raise ProtocolError("VALIDATION_ERROR", "Invalid aim direction.")
    elif pkt_type == "SHOOT":
        if "direction" in data and data["direction"] is not None and data["direction"] not in DIRECTIONS:
            raise ProtocolError("VALIDATION_ERROR", "Invalid shoot direction.")
        for coord_key in ("x", "y"):
            if coord_key in data and data[coord_key] is not None:
                val = data[coord_key]
                if not isinstance(val, int) or isinstance(val, bool) or not (0 <= val <= 255):
                    raise ProtocolError("VALIDATION_ERROR", f"SHOOT {coord_key} must be an integer in 0..255.")
        if "target_unit_id" in data and data["target_unit_id"] is not None:
            tid = data["target_unit_id"]
            if not isinstance(tid, int) or isinstance(tid, bool) or tid < 0:
                raise ProtocolError("VALIDATION_ERROR", "SHOOT target_unit_id must be a non-negative integer.")
    elif pkt_type == "UPDATE_SETTINGS":
        if not isinstance(data.get("settings"), dict):
            raise ProtocolError("VALIDATION_ERROR", "UPDATE_SETTINGS requires a settings object.")

    return data
