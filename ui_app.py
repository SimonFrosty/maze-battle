"""Retro minimalist CLI-styled pygame UI for Maze Battle."""
from __future__ import annotations

import copy
import ctypes
import math
import os
import queue
import struct
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pygame

import protocol
import settings_store
import sound_fx
import ui_gd_render as gd_gfx

# Design tokens — flat retro CLI aesthetic (no gradients, no rounded-2xl, high contrast)
BG_MAIN = (10, 10, 12)
BG_PANEL = (16, 18, 22)
BG_INPUT = (12, 13, 16)
BG_HOVER = (28, 33, 42)
BG_ACTIVE = (22, 36, 48)
FLOOR_BG = (6, 7, 10)

BORDER_DIM = (72, 82, 96)
BORDER_DEFAULT = (182, 190, 200)
BORDER_BRIGHT = (242, 245, 250)
BORDER_FOCUS = (56, 189, 248)

TEXT_PRIMARY = (242, 245, 250)
TEXT_MUTED = (148, 163, 184)
TEXT_ACCENT = (56, 189, 248)
TEXT_SUCCESS = (74, 222, 128)
TEXT_WARN = (250, 204, 21)
TEXT_ERROR = (248, 113, 113)
WALL_WHITE = (238, 242, 246)

RANK_GOLD = (250, 204, 21)
RANK_SILVER = (192, 202, 216)
RANK_BRONZE = (234, 136, 58)
DIM_TILE_WEIGHT = 0.42

GD_DIFFICULTY_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    protocol.GD_DIFF_EASY: {
        "border": (34, 197, 94),
        "fill": (15, 42, 29),
        "text": (134, 239, 172),
    },
    protocol.GD_DIFF_MEDIUM: {
        "border": (250, 204, 21),
        "fill": (42, 36, 14),
        "text": (253, 224, 71),
    },
    protocol.GD_DIFF_HARD: {
        "border": (239, 68, 68),
        "fill": (44, 18, 21),
        "text": (252, 165, 165),
    },
    protocol.GD_DIFF_INSANE: {
        "border": (168, 85, 247),
        "fill": (36, 18, 54),
        "text": (216, 180, 254),
    },
}


def gd_difficulty_theme(diff: str) -> dict[str, tuple[int, int, int]]:
    """Return clamped (border, fill, text) RGB theme colors for a Ground Defense difficulty."""
    raw = GD_DIFFICULTY_THEMES.get(str(diff or "").upper(), GD_DIFFICULTY_THEMES[protocol.GD_DIFF_MEDIUM])
    return {
        k: (_clamp_u8(v[0]), _clamp_u8(v[1]), _clamp_u8(v[2]))
        for k, v in raw.items()
    }

_GAMEMODE_CIDS = {
    protocol.MODE_TILES: "set_gm_tiles",
    protocol.MODE_ESCAPE: "set_gm_escape",
    protocol.MODE_BULLET: "set_gm_bullet",
    protocol.MODE_HIDE: "set_gm_hide",
    protocol.MODE_GROUND: "set_gm_ground",
}

_SETTINGS_CONTROL_ROWS: tuple[tuple[str, str], ...] = (
    ("move_up", "MOVE UP"),
    ("move_down", "MOVE DOWN"),
    ("move_left", "MOVE LEFT"),
    ("move_right", "MOVE RIGHT"),
    ("shoot", "SHOOT"),
    ("medkit", "MEDKIT"),
    ("reinforcement", "REINFORCEMENT"),
    ("fullscreen", "FULLSCREEN"),
    ("camera_mode", "CAMERA MODE"),
)

_GD_DEV_STAT_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("net_ping", "NET", True),
    ("atk_cap", "RATIO", True),
    ("enemy_lvl", "E-LVL", True),
    ("stray_wave", "BATCH", True),
    ("enemy_units", "E-AI", True),
    ("ally_units", "A-AI", False),
    ("pulses", "PULSE", False),
    ("poi_timers", "SPAWN", False),
    ("coverage", "TILES", False),
    ("economy", "ECON", False),
    ("server_perf", "ENG", False),
)


def _format_net_telemetry(client: Any) -> str:
    if client is None:
        return "<1MS [LOCAL]"
    mode = str(getattr(client, "transport_mode", "LOCAL") or "LOCAL").upper()
    rtt = getattr(client, "rtt_ms", None)
    if rtt is None:
        return "<1MS [LOCAL]" if mode == "LOCAL" else f"-- [{mode}]"
    rtt_val = float(rtt)
    if rtt_val < 1.0:
        return f"<1MS [{mode}]"
    return f"{int(round(rtt_val))}MS [{mode}]"


def _format_gd_dev_stat(key: str, stats: dict[str, Any] | None, client: Any = None) -> str:
    if key == "net_ping":
        return _format_net_telemetry(client)
    if not isinstance(stats, dict):
        return "--"
    if key == "atk_cap":
        return f"ATK {int(stats.get('atk_pct', 0))}% / CAP {int(stats.get('cap_pct', 0))}%"
    if key == "enemy_lvl":
        hi = int(stats.get("enemy_level") or 0)
        raw_lo = stats.get("enemy_level_min")
        lo = hi if raw_lo is None else int(raw_lo)
        mx = int(stats.get("max_enemy_level") or 5)
        lvls = stats.get("enemy_poi_levels")
        if hi <= 0:
            return "NONE"
        suffix = f" ({len(lvls)}P)" if isinstance(lvls, list) else ""
        if lo == hi:
            return f"L{hi}/{mx}{suffix}"
        return f"L{lo}-L{hi}/{mx}{suffix}"
    if key == "stray_wave":
        return f"LAST {int(stats.get('last_stray_batch', 0))} | NEXT {float(stats.get('next_stray_sec', 0.0)):.1f}s"
    if key == "enemy_units":
        raw_stray_cap = stats.get("stray_cap")
        stray_cap = 50 if raw_stray_cap is None else int(raw_stray_cap)
        return f"POI {int(stats.get('enemy_poi_units', 0))}/{int(stats.get('enemy_poi_cap', 0))} | STR {int(stats.get('stray_units', 0))}/{stray_cap}"
    if key == "ally_units":
        buy_cap = int(stats.get("ally_buy_cap", 0))
        cap_tag = "UNL" if buy_cap <= 0 else f"BUY {buy_cap}"
        return f"{int(stats.get('ally_units', 0))}/{int(stats.get('ally_poi_cap', 0))} ({cap_tag})"
    if key == "pulses":
        speed = float(stats.get("pulse_speed", 0.0))
        act = int(stats.get("active_pulses", 0))
        if stats.get("pulse_cap") is not None and stats.get("pulse_cd") is not None:
            cap = int(stats["pulse_cap"])
            cd = float(stats["pulse_cd"])
            return f"CAP {cap} \u00b7 {cd:g}s @ {speed:g} | ACT {act}"
        return f"{float(stats.get('pulse_rate', 0.0)):g}/s @ {speed:g} | ACT {act}"
    if key == "poi_timers":
        e_next = stats.get("enemy_next_spawn")
        if e_next is None:
            e_next = stats.get("next_enemy_poi_spawn", 0.0)
        a_next = stats.get("ally_next_spawn")
        if a_next is None:
            a_next = stats.get("next_ally_poi_spawn", 0.0)
        return f"E {float(e_next):.1f}s | A {float(a_next):.1f}s"
    if key == "coverage":
        return f"E {float(stats.get('enemy_tile_pct', 0.0)):.1f}% | A {float(stats.get('ally_tile_pct', 0.0)):.1f}%"
    if key == "economy":
        return f"{float(stats.get('yellow_pool_rate', 0.0)):.1f}Y/s | RED {float(stats.get('next_red_coin_sec', 0.0)):.1f}s"
    if key == "server_perf":
        return f"{float(stats.get('tick_ms', 0.0)):.2f}ms | {str(stats.get('maze_kind', 'V2'))[:7]}"
    return "--"

GD_TUTORIAL_CAMERA_PAN_SPEED = 7.0
GD_TUTORIAL_TEXT_FADE_SEC = 0.68
GD_TUTORIAL_BACKDROP_ALPHA = 153
GD_TUTORIAL_SLIDE_DURATION_SEC = 5.0
GD_TUTORIAL_SPOTLIGHT_GLOW_PX = 14

GD_TUTORIAL_SLIDES: tuple[dict[str, Any], ...] = (
    {
        "id": "your-base",
        "zoom": 2.6,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "map",
        "accent": TEXT_ACCENT,
        "title": "YOUR BASE",
        "desc": "THIS IS YOUR BASE \u2014 DEFEND IT AT ALL COST.",
    },
    {
        "id": "enemy-bases",
        "zoom": 2.6,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "map",
        "accent": TEXT_ERROR,
        "title": "ENEMY BASES",
        "desc": "ELIMINATE ALL ENEMY BASES AND STOP THEIR INVASION.",
    },
    {
        "id": "enemy-units",
        "zoom": 3.0,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "map",
        "accent": TEXT_ERROR,
        "title": "ENEMY UNITS",
        "desc": "MORE EDGES = MORE POWERFUL. BE WARY OF ASSASSIN.",
    },
    {
        "id": "territory",
        "zoom": 2.5,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "map",
        "accent": TEXT_ACCENT,
        "title": "TERRITORY & INFECTION",
        "desc": "SPREAD BLUE TILES TO FIGHT AND DEFEND. STOP GREEN TILES FROM INVADING.",
    },
    {
        "id": "hud-status",
        "zoom": 1.1,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "hud_status",
        "accent": TEXT_WARN,
        "title": "HP, LIVES & COINS",
        "desc": "THIS IS YOUR HP & LIVES. CAPTURED FLAGS PROVIDE YELLOW COINS, RED COINS CAN ONLY BE COLLECTED.",
    },
    {
        "id": "hud-shop",
        "zoom": 1.1,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "hud_shop",
        "accent": TEXT_SUCCESS,
        "title": "SUPPLY SHOP",
        "desc": "[1] MEDKIT: PROVIDE HEALING AT THE NEAREST FLAG \u00b7 [2] REINFORCE: SPAWNS 6 ALLY UNITS.",
    },
    {
        "id": "camera-good-luck",
        "zoom": 1.0,
        "duration_sec": GD_TUTORIAL_SLIDE_DURATION_SEC,
        "kind": "outro",
        "accent": TEXT_ACCENT,
        "title": "GAMEPLAY",
        "desc": "SCROLL TO ZOOM \u00b7 PRESS [F] FOR CAMERA MODE. GOOD LUCK, COMMANDER!",
    },
)


def _clamp_u8(val: float | int) -> int:
    return max(0, min(255, int(round(val))))


SPAWN_ANIM_SEC = 0.28
COLLECT_ANIM_SEC = 0.25
ESC_CONFIRM_WINDOW_SEC = 1.5
HOLD_MOVE_INITIAL_DELAY_SEC = 0.12
HOLD_MOVE_INTERVAL_SEC = 1.0 / 8.4
HOLD_SHOOT_INTERVAL_SEC = 1.0 / 6.0
LOCAL_SHOOT_COOLDOWN_SEC = 0.10
LOCAL_HURT_SFX_MIN_INTERVAL_SEC = 0.18
APP_USER_MODEL_ID = "Antigravity.MazeBattle.TerminalMultiplayer.1"

# Ground Defense Damage Hit Flash & Low-HP Creeping Red Vignette preset
GD_HIT_FLASH_COLOR = (239, 68, 68)
GD_LOW_HP_CREEP_COLOR = (206, 41, 41)
GD_HIT_FLASH_PEAK_OPACITY = 0.43
GD_HIT_FLASH_FADE_IN_SEC = 0.050
GD_HIT_FLASH_HOLD_SEC = 0.025
GD_HIT_FLASH_FADE_OUT_SEC = 0.590
GD_HIT_FLASH_SPREAD_PCT = 23

GD_LOW_HP_ENABLED = True
GD_LOW_HP_THRESHOLD_PCT = 49.0
GD_LOW_HP_MAX_OPACITY = 0.81
GD_LOW_HP_CREEP_SPREAD_PCT = 52
GD_LOW_HP_MIN_SPREAD_PCT = 12.0
GD_LOW_HP_HEARTBEAT_PULSE = False
_GD_VIGNETTE_CACHE_MAX = 32
_GD_VIGNETTE_GRAD_STEPS = 64

# Teammate stand-on revive bar & downed player indicator
GD_TEAMMATE_REVIVE_SEC = 3.0
GD_REVIVE_BAR_COLOR = (250, 204, 21)
GD_REVIVE_BAR_WIDTH_PX = 50

# Shop & Revive Hover Tooltips + 20% Screen Darken (300ms fade-in)
GD_TOOLTIP_FADE_SEC = 0.30
GD_TOOLTIP_DIM_ALPHA = 51  # round(0.20 * 255)
GD_HOVER_TOOLTIPS: dict[str, dict[str, Any]] = {
    "btn_medkit": {
        "title": "FIELD MEDKIT",
        "tag": "[1] · 100Y + 1R",
        "desc": "DEPLOYS A 5X5 HEALING RANGE AT THE NEAREST FLAG, LASTS FOR 10 SECONDS.",
        "accent": TEXT_SUCCESS,
    },
    "btn_buy_ally": {
        "title": "ALLY REINFORCEMENT",
        "tag": "[2] · 200Y · x6",
        "desc": "DEPLOY 6 ALLY COMBAT UNITS ON BLUE TILES AT YOUR DISPOSAL.",
        "accent": TEXT_ACCENT,
    },
    "btn_gd_revive": {
        "title": "INSTANT SELF-REVIVE",
        "tag": "CLICK · -1 HEART",
        "desc": "INSTANTLY REVIVES YOU AT AN ALLY FLAG, BUT CONSUMES -1 LIFE.",
        "accent": TEXT_WARN,
    },
}

# Post-Game Territory Timelapse & Zero-Dep GIF89a Export
TIMELAPSE_SNAPSHOT_INTERVAL_SEC = 1.0
TIMELAPSE_FLOOD_FRAMES = 16
TIMELAPSE_SPEEDS: tuple[int, ...] = (1, 2, 3, 5, 10, 20)
TIMELAPSE_DEFAULT_SPEED = 5
TIMELAPSE_GIF_SIZE = 512


def _timelapse_gif_palette() -> list[tuple[int, int, int]]:
    """Fixed 16-color (4-bit) GIF89a palette matching GD & 9-player Tiles Coloring."""
    pal: list[tuple[int, int, int]] = [
        FLOOR_BG,                     # 0: dark floor
        WALL_WHITE,                   # 1: white walls / border
        gd_gfx.GD_ALLY_TILE_RGB,      # 2: GD Ally blue tile
        gd_gfx.GD_ENEMY_GREEN_BASE,   # 3: GD Enemy green tile
    ]
    for slot_idx in range(9):
        pal.append(slot_info(slot_idx)["rgb"])  # 4..12: player slots 0..8 (4 = cyan / Ally flag)
    pal.extend([
        gd_gfx.GD_ENEMY_OUTLINE,      # 13: GD Enemy flag bright green
        gd_gfx.GD_NEUTRAL_FLAG,       # 14: GD Neutral flag red
        BG_PANEL,                     # 15: HUD bar panel background
    ])
    return pal[:16]


def _lzw_encode_gif(indices: bytes | bytearray, min_code_size: int = 4) -> bytes:
    """Pure-Python GIF89a LZW compressor returning length-prefixed sub-blocks + 0x00 terminator."""
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1
    code_size = min_code_size + 1
    next_code = eoi_code + 1
    table: dict[int, int] = {}

    raw_bytes = bytearray()
    bit_buf = 0
    bit_count = 0

    def _emit(code: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf |= code << bit_count
        bit_count += code_size
        while bit_count >= 8:
            raw_bytes.append(bit_buf & 0xFF)
            bit_buf >>= 8
            bit_count -= 8

    _emit(clear_code)
    if indices:
        prefix = indices[0]
        for idx_i in range(1, len(indices)):
            sym = indices[idx_i]
            key = (prefix << 8) | sym
            found = table.get(key)
            if found is not None:
                prefix = found
            else:
                _emit(prefix)
                if next_code < 4096:
                    table[key] = next_code
                    if next_code == (1 << code_size) and code_size < 12:
                        code_size += 1
                    next_code += 1
                else:
                    _emit(clear_code)
                    table.clear()
                    code_size = min_code_size + 1
                    next_code = eoi_code + 1
                prefix = sym
        _emit(prefix)
    _emit(eoi_code)
    if bit_count > 0:
        raw_bytes.append(bit_buf & 0xFF)

    out = bytearray()
    out.append(min_code_size)
    pos = 0
    total = len(raw_bytes)
    while pos < total:
        chunk_len = min(255, total - pos)
        out.append(chunk_len)
        out.extend(raw_bytes[pos:pos + chunk_len])
        pos += chunk_len
    out.append(0)
    return bytes(out)


def encode_gif89a(
    width: int,
    height: int,
    palette: list[tuple[int, int, int]],
    frames: list[tuple[bytes | bytearray, int]],
    loop: bool = True,
) -> bytes:
    """Encode indexed 4-bit frames into a standards-compliant animated GIF89a byte stream."""
    w = max(1, int(width))
    h = max(1, int(height))
    out = bytearray(b"GIF89a")
    # Global color table flag=1, color res=7 (3 bits), sort=0, size=3 -> 2^(3+1) = 16 colors
    out.extend(struct.pack("<HHBBB", w, h, 0xF3, 0, 0))
    for i in range(16):
        rgb = palette[i] if i < len(palette) else (0, 0, 0)
        out.append(_clamp_u8(rgb[0]))
        out.append(_clamp_u8(rgb[1]))
        out.append(_clamp_u8(rgb[2]))
    if loop:
        # NETSCAPE2.0 infinite loop application extension
        out.extend(b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00")
    for pix, delay_cs in frames:
        d_cs = max(2, min(65535, int(delay_cs)))
        # Graphic Control Extension (no disposal needed; full opaque frame overwrite)
        out.extend(struct.pack("<BBBBHBB", 0x21, 0xF9, 4, 0x04, d_cs, 0, 0))
        # Image Descriptor (full canvas)
        out.extend(struct.pack("<BHHHHB", 0x2C, 0, 0, w, h, 0))
        out.extend(_lzw_encode_gif(pix, min_code_size=4))
    out.append(0x3B)
    return bytes(out)


def _rasterize_timelapse_frame_indices(
    frame: dict[str, Any],
    walls: list[list[int]],
    size: int = TIMELAPSE_GIF_SIZE,
    show_walls: bool = True,
    show_pois: bool = True,
    show_bar: bool = True,
) -> tuple[bytearray, int, int]:
    """Rasterize one territory timelapse frame into a 4-bit palette index buffer."""
    w = max(32, int(size))
    bar_h = 24 if show_bar else 0
    h = w + bar_h
    buf = bytearray(w * h)  # default 0 = FLOOR_BG

    n = max(1, int(frame.get("grid_size", 25)))
    gm = str(frame.get("gamemode", protocol.MODE_GROUND))
    edges = [round(i * w / n) for i in range(n + 1)]

    def _fill_rect(x0: int, y0: int, x1: int, y1: int, cidx: int) -> None:
        rx0 = max(0, min(w, x0))
        rx1 = max(rx0, min(w, x1))
        ry0 = max(0, min(h, y0))
        ry1 = max(ry0, min(h, y1))
        rw = rx1 - rx0
        if rw <= 0 or ry1 <= ry0:
            return
        row_seg = bytes([cidx]) * rw
        for ry in range(ry0, ry1):
            base = ry * w + rx0
            buf[base:base + rw] = row_seg

    if gm == protocol.MODE_GROUND:
        ally_tiles = frame.get("ally") or ()
        enemy_tiles = frame.get("enemy") or ()
        for tx, ty in ally_tiles:
            if 0 <= tx < n and 0 <= ty < n:
                _fill_rect(edges[tx], edges[ty], edges[tx + 1], edges[ty + 1], 2)
        for tx, ty in enemy_tiles:
            if 0 <= tx < n and 0 <= ty < n:
                _fill_rect(edges[tx], edges[ty], edges[tx + 1], edges[ty + 1], 3)
        if show_pois:
            for poi in frame.get("pois") or ():
                if len(poi) < 4:
                    continue
                px, py, owner, rad = int(poi[0]), int(poi[1]), str(poi[2]).upper(), int(poi[3])
                ox0 = edges[max(0, px - rad)]
                oy0 = edges[max(0, py - rad)]
                ox1 = edges[min(n, px + rad + 1)]
                oy1 = edges[min(n, py + rad + 1)]
                pcol = 4 if owner == "ALLY" else (13 if owner == "ENEMY" else 14)
                # Outline POI zone + center flag marker
                _fill_rect(ox0, oy0, ox1, oy0 + 2, pcol)
                _fill_rect(ox0, oy1 - 2, ox1, oy1, pcol)
                _fill_rect(ox0, oy0, ox0 + 2, oy1, pcol)
                _fill_rect(ox1 - 2, oy0, ox1, oy1, pcol)
                if 0 <= px < n and 0 <= py < n:
                    cx = (edges[px] + edges[px + 1]) // 2
                    cy = (edges[py] + edges[py + 1]) // 2
                    fr = max(3, (edges[px + 1] - edges[px]) // 3)
                    _fill_rect(cx - fr, cy - fr, cx + fr, cy + fr, pcol)
                    _fill_rect(cx - fr, cy - fr, cx - fr + 2, cy + fr + 2, 1)
    else:
        painted = frame.get("painted") or {}
        for (tx, ty), slot in painted.items():
            if 0 <= tx < n and 0 <= ty < n:
                cidx = 4 + (int(slot) % 9)
                _fill_rect(edges[tx], edges[ty], edges[tx + 1], edges[ty + 1], cidx)

    if show_walls and walls:
        cell_px = w / n
        lw = max(1, min(3, round(cell_px * 0.10)))
        half = lw // 2
        h_rows = min(n, len(walls))
        for y in range(h_rows):
            row = walls[y]
            w_cols = min(n, len(row))
            ey0 = edges[y]
            ey1 = edges[y + 1]
            for x in range(w_cols):
                mask = row[x]
                if not mask:
                    continue
                ex0 = edges[x]
                ex1 = edges[x + 1]
                if y > 0 and (mask & protocol.WALL_UP):
                    _fill_rect(ex0 - half, ey0 - half, ex1 - half + lw, ey0 - half + lw, 1)
                if x > 0 and (mask & protocol.WALL_LEFT):
                    _fill_rect(ex0 - half, ey0 - half, ex0 - half + lw, ey1 - half + lw, 1)
        # Outer white border
        _fill_rect(0, 0, w, 2, 1)
        _fill_rect(0, w - 2, w, w, 1)
        _fill_rect(0, 0, 2, w, 1)
        _fill_rect(w - 2, 0, w, w, 1)

    if show_bar and bar_h > 0:
        _fill_rect(0, w, w, h, 15)
        total_tiles = max(1, n * n)
        bar_y0 = w + 5
        bar_y1 = h - 5
        inner_x0 = 6
        inner_w = max(8, w - 12)
        _fill_rect(inner_x0 - 1, bar_y0 - 1, inner_x0 + inner_w + 1, bar_y1 + 1, 1)
        _fill_rect(inner_x0, bar_y0, inner_x0 + inner_w, bar_y1, 0)
        if gm == protocol.MODE_GROUND:
            ally_cnt = len(frame.get("ally") or ())
            enemy_cnt = len(frame.get("enemy") or ())
            aw = int(round(inner_w * (ally_cnt / total_tiles)))
            ew = int(round(inner_w * (enemy_cnt / total_tiles)))
            if aw > 0:
                _fill_rect(inner_x0, bar_y0, inner_x0 + min(inner_w, aw), bar_y1, 4)
            if ew > 0:
                ex_start = max(inner_x0 + aw, inner_x0 + inner_w - ew)
                _fill_rect(ex_start, bar_y0, inner_x0 + inner_w, bar_y1, 13)
        else:
            counts: dict[int, int] = {}
            for slot in (frame.get("painted") or {}).values():
                s_i = int(slot) % 9
                counts[s_i] = counts.get(s_i, 0) + 1
            cur_x = inner_x0
            for s_i, cnt in sorted(counts.items(), key=lambda kv: -kv[1]):
                sw = int(round(inner_w * (cnt / total_tiles)))
                if sw > 0 and cur_x < inner_x0 + inner_w:
                    _fill_rect(cur_x, bar_y0, min(inner_x0 + inner_w, cur_x + sw), bar_y1, 4 + s_i)
                    cur_x += sw

    return (buf, w, h)


def export_timelapse_gif(
    out_path: Path,
    frames: list[dict[str, Any]],
    walls: list[list[int]],
    speed: float = TIMELAPSE_DEFAULT_SPEED,
    show_walls: bool = True,
    show_pois: bool = True,
    show_bar: bool = True,
    size: int = TIMELAPSE_GIF_SIZE,
) -> Path:
    """Export territory timelapse frames to an animated GIF89a file on disk (zero third-party deps)."""
    if not frames:
        raise ValueError("No timelapse frames to export.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spd = max(0.5, float(speed))
    # Subsample cleanly if extremely long match (>160 frames) while preserving final Victory Flood intact
    normal_frames = [f for f in frames if not f.get("is_flood")]
    flood_frames = [f for f in frames if f.get("is_flood")]
    max_normal = 120
    if len(normal_frames) > max_normal:
        stride = len(normal_frames) / float(max_normal)
        sampled = [normal_frames[min(len(normal_frames) - 1, int(i * stride))] for i in range(max_normal - 1)]
        sampled.append(normal_frames[-1])
        chosen = sampled + flood_frames
    else:
        chosen = list(normal_frames) + list(flood_frames)

    gif_frames: list[tuple[bytearray, int]] = []
    gif_w = size
    gif_h = size + (24 if show_bar else 0)
    for idx, fr in enumerate(chosen):
        pix, fw, fh = _rasterize_timelapse_frame_indices(
            fr,
            walls,
            size=size,
            show_walls=show_walls,
            show_pois=show_pois,
            show_bar=show_bar,
        )
        gif_w, gif_h = fw, fh
        if idx == len(chosen) - 1:
            delay_cs = 140  # 1.4s hold on final frame before looping
        elif fr.get("is_flood"):
            delay_cs = max(4, int(round((10.0 / max(1.0, spd / 2.0)))))
        else:
            delay_cs = max(3, int(round(100.0 / spd)))
        gif_frames.append((pix, delay_cs))

    raw = encode_gif89a(gif_w, gif_h, _timelapse_gif_palette(), gif_frames, loop=True)
    out_path.write_bytes(raw)
    return out_path


def build_edge_vignette_strips(
    width: int,
    height: int,
    color_rgb: tuple[int, int, int],
    spread_pct: float,
    opacity: float = 1.0,
) -> tuple[pygame.Surface, pygame.Surface, pygame.Surface, pygame.Surface, int, int]:
    """Build 4 ultra-fast pure-SRCALPHA edge gradient strips (top, bottom, left, right).

    Uses a 64-step 1D RGBA ramp (no 2D Python loops) with opacity pre-baked into the
    alpha channel so SDL2 stays on its vectorized SRCALPHA fast path (no set_alpha penalty)
    and never overdraws the transparent screen center.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    r = _clamp_u8(color_rgb[0])
    g = _clamp_u8(color_rgb[1])
    b = _clamp_u8(color_rgb[2])
    spread_frac = max(0.06, min(0.75, float(spread_pct) / 100.0))
    op = max(0.0, min(1.0, float(opacity)))

    band_h = max(1, min(h, max(16, int(h * spread_frac * 0.55))))
    band_w = max(1, min(w, max(16, int(w * spread_frac * 0.55))))

    steps = _GD_VIGNETTE_GRAD_STEPS
    fwd = bytearray(steps * 4)
    rev = bytearray(steps * 4)
    inv_max = 1.0 / float(steps - 1)
    for i in range(steps):
        u = i * inv_max
        a = _clamp_u8(((1.0 - u) ** 2.15) * op * 255.0)
        off = i * 4
        fwd[off] = r
        fwd[off + 1] = g
        fwd[off + 2] = b
        fwd[off + 3] = a
        roff = (steps - 1 - i) * 4
        rev[roff] = r
        rev[roff + 1] = g
        rev[roff + 2] = b
        rev[roff + 3] = a

    fwd_bytes = bytes(fwd)
    rev_bytes = bytes(rev)
    has_disp = pygame.display.get_init() and pygame.display.get_surface() is not None

    def _to_surf(raw: bytes, size: tuple[int, int]) -> pygame.Surface:
        s = pygame.image.frombuffer(raw, size, "RGBA")
        return s.convert_alpha() if has_disp else s.copy()

    top_base = _to_surf(fwd_bytes, (1, steps))
    bot_base = _to_surf(rev_bytes, (1, steps))
    left_base = _to_surf(fwd_bytes, (steps, 1))
    right_base = _to_surf(rev_bytes, (steps, 1))

    top_strip = pygame.transform.scale(top_base, (w, band_h))
    bot_strip = pygame.transform.scale(bot_base, (w, band_h))
    left_strip = pygame.transform.scale(left_base, (band_w, h))
    right_strip = pygame.transform.scale(right_base, (band_w, h))
    return (top_strip, bot_strip, left_strip, right_strip, band_w, band_h)


def build_edge_vignette_surface(
    width: int,
    height: int,
    color_rgb: tuple[int, int, int],
    spread_pct: float,
    opacity: float = 1.0,
) -> pygame.Surface:
    """Backward-compatible single-surface wrapper built from the 4 fast edge strips."""
    w = max(1, int(width))
    h = max(1, int(height))
    top_s, bot_s, left_s, right_s, bw, bh = build_edge_vignette_strips(w, h, color_rgb, spread_pct, opacity)
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    surf.blit(top_s, (0, 0))
    surf.blit(bot_s, (0, h - bh))
    surf.blit(left_s, (0, 0))
    surf.blit(right_s, (w - bw, 0))
    return surf

_BLOCKING_MOD_MASK = pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_META


def _has_blocking_modifier(key: int, mod: int) -> bool:
    """Return True when Ctrl/Alt/Meta is held alongside a non-matching key (blocks OS shortcuts)."""
    mask = _BLOCKING_MOD_MASK
    if key in (pygame.K_LCTRL, pygame.K_RCTRL):
        mask &= ~pygame.KMOD_CTRL
    elif key in (pygame.K_LALT, pygame.K_RALT):
        mask &= ~pygame.KMOD_ALT
    elif key in (pygame.K_LMETA, pygame.K_RMETA):
        mask &= ~pygame.KMOD_META
    return bool(mod & mask)


def _is_key_pressed_in_snapshot(pressed: Any, key: int) -> bool:
    """Safely check whether a pygame keycode is currently pressed in a key-state snapshot."""
    try:
        if isinstance(pressed, dict):
            return bool(pressed.get(key, False))
        return bool(pressed[key])
    except (IndexError, KeyError, TypeError):
        return False

WASD_TO_DIRECTION = {
    pygame.K_w: "UP",
    pygame.K_s: "DOWN",
    pygame.K_a: "LEFT",
    pygame.K_d: "RIGHT",
}

ARROW_TO_DIRECTION = {
    pygame.K_UP: "UP",
    pygame.K_DOWN: "DOWN",
    pygame.K_LEFT: "LEFT",
    pygame.K_RIGHT: "RIGHT",
}

KEY_TO_DIRECTION = {
    **WASD_TO_DIRECTION,
    **ARROW_TO_DIRECTION,
}

_INTERNAL_CLIPBOARD = ""


def _setup_win32_clipboard() -> tuple[Any, Any] | None:
    if sys.platform != "win32":
        return None
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
        u32.OpenClipboard.restype = ctypes.c_int
        u32.CloseClipboard.argtypes = []
        u32.CloseClipboard.restype = ctypes.c_int
        u32.EmptyClipboard.argtypes = []
        u32.EmptyClipboard.restype = ctypes.c_int
        u32.GetClipboardData.argtypes = [ctypes.c_uint]
        u32.GetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalFree.argtypes = [ctypes.c_void_p]
        k32.GlobalFree.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.restype = ctypes.c_int
        return u32, k32
    except Exception:
        return None


_WIN32_CLIP = _setup_win32_clipboard()


def clipboard_set(text: str) -> bool:
    """Copy plain text to OS clipboard (64-bit Win32 safe + tkinter/in-memory fallback)."""
    global _INTERNAL_CLIPBOARD
    _INTERNAL_CLIPBOARD = text or ""
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        return True
    if _WIN32_CLIP is not None:
        u32, k32 = _WIN32_CLIP
        raw = (_INTERNAL_CLIPBOARD + "\x00").encode("utf-16-le")
        if u32.OpenClipboard(None):
            try:
                u32.EmptyClipboard()
                h_mem = k32.GlobalAlloc(0x0002, len(raw))
                if h_mem:
                    ptr = k32.GlobalLock(h_mem)
                    if ptr:
                        ctypes.memmove(ptr, raw, len(raw))
                        k32.GlobalUnlock(h_mem)
                        if u32.SetClipboardData(13, h_mem):
                            return True
                    k32.GlobalFree(h_mem)
            finally:
                u32.CloseClipboard()
    return False


def clipboard_get() -> str:
    """Read plain text from OS clipboard without crashing on empty/non-text data."""
    if os.environ.get("SDL_VIDEODRIVER") == "dummy" and _INTERNAL_CLIPBOARD:
        return _INTERNAL_CLIPBOARD
    if _WIN32_CLIP is not None:
        u32, k32 = _WIN32_CLIP
        if u32.OpenClipboard(None):
            try:
                h_data = u32.GetClipboardData(13)
                if h_data:
                    ptr = k32.GlobalLock(h_data)
                    if ptr:
                        try:
                            return ctypes.wstring_at(ptr)
                        finally:
                            k32.GlobalUnlock(h_data)
            finally:
                u32.CloseClipboard()
    return _INTERNAL_CLIPBOARD


def slot_info(slot: int) -> dict[str, Any]:
    idx = slot if isinstance(slot, int) and 0 <= slot < len(protocol.PLAYER_SLOTS) else 0
    return protocol.PLAYER_SLOTS[idx]


def dim_tile_rgb(rgb: tuple[int, int, int], weight: float = DIM_TILE_WEIGHT) -> tuple[int, int, int]:
    return (
        int(FLOOR_BG[0] * (1.0 - weight) + rgb[0] * weight),
        int(FLOOR_BG[1] * (1.0 - weight) + rgb[1] * weight),
        int(FLOOR_BG[2] * (1.0 - weight) + rgb[2] * weight),
    )


def bright_tile_rgb(rgb: tuple[int, int, int], lift: float = 0.18) -> tuple[int, int, int]:
    return (
        min(255, int(rgb[0] + (255 - rgb[0]) * lift)),
        min(255, int(rgb[1] + (255 - rgb[1]) * lift)),
        min(255, int(rgb[2] + (255 - rgb[2]) * lift)),
    )


DIM_SLOT_COLORS = {s["slot"]: dim_tile_rgb(s["rgb"], weight=DIM_TILE_WEIGHT) for s in protocol.PLAYER_SLOTS}
BRIGHT_SLOT_COLORS = {s["slot"]: bright_tile_rgb(s["rgb"], lift=0.18) for s in protocol.PLAYER_SLOTS}


def format_ordinal(rank: int) -> str:
    n = max(1, int(rank))
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def medal_color_for_rank(rank: int) -> tuple[int, int, int]:
    if rank == 1:
        return RANK_GOLD
    if rank == 2:
        return RANK_SILVER
    if rank == 3:
        return RANK_BRONZE
    return TEXT_PRIMARY


def compute_live_rankings(players: list[dict[str, Any]], gamemode: str) -> list[dict[str, Any]]:
    """Sort active players and assign competition ranks (1, 1, 3 on ties) matching maze_engine."""
    if gamemode == protocol.MODE_TILES:
        ordered = sorted(
            players,
            key=lambda p: (-int(p.get("score", 0)), str(p.get("username", "")), int(p.get("slot", 0))),
        )
        tie_key = lambda p: (int(p.get("score", 0)),)
    else:
        ordered = sorted(
            players,
            key=lambda p: (
                0 if p.get("escaped") else 1,
                float(p["escape_ms"]) if (p.get("escaped") and p.get("escape_ms") is not None) else float("inf"),
                str(p.get("username", "")),
                int(p.get("slot", 0)),
            ),
        )
        tie_key = lambda p: (0, p.get("escape_ms")) if (p.get("escaped") and p.get("escape_ms") is not None) else (1, None)

    ranked: list[dict[str, Any]] = []
    current_rank = 1
    for idx, p in enumerate(ordered, start=1):
        if idx > 1 and tie_key(p) != tie_key(ordered[idx - 2]):
            current_rank = idx
        row = dict(p)
        row["rank"] = current_rank
        ranked.append(row)
    return ranked


def format_countdown(seconds: float) -> str:
    sec = max(0, int(math.ceil(seconds)))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def format_escape_ms(escape_ms: int | float | None, escaped: bool = True) -> str:
    if not escaped or escape_ms is None:
        return "DNF"
    total_cs = max(0, int(round(float(escape_ms) / 10.0)))
    minutes = total_cs // 6000
    rem_cs = total_cs % 6000
    secs = rem_cs // 100
    cs = rem_cs % 100
    return f"{minutes:02d}:{secs:02d}.{cs:02d}"


def format_interval_label(sec: int) -> str:
    if sec < 60:
        return f"{sec}s"
    m, r = divmod(sec, 60)
    return f"{m}m" if r == 0 else f"{m}m {r:02d}s"


def format_gameover_header(reason: str, gamemode: str) -> str:
    key = (reason or "").strip().upper()
    if gamemode == protocol.MODE_GROUND:
        if key == "ALLY_VICTORY":
            return "VICTORY — ALL BASES CAPTURED!"
        if key == "SQUAD_WIPED":
            return "DEFEAT — SQUAD WIPED!"
        if key == "ENEMY_VICTORY":
            return "DEFEAT — ENEMY CONQUERED ALL BASES!"
        return key or "MISSION COMPLETE!"
    if any(tok in key for tok in ("LEFT", "DISCONNECT")):
        return "OPPONENT DISCONNECTED!"
    if any(tok in key for tok in ("CLEAR", "PAINT", "COMPLETE")):
        return "BOARD CLEARED!"
    if "ESCAPE" in key:
        return "ALL PLAYERS ESCAPED!"
    if any(tok in key for tok in ("TIME", "EXPIRE")):
        return "TIME'S UP!"
    if gamemode == protocol.MODE_ESCAPE:
        return "TIME'S UP!"
    return key or "MATCH COMPLETE!"


def _regular_polygon(cx: int, cy: int, radius: float, sides: int, start_angle: float = -math.pi / 2) -> list[tuple[int, int]]:
    step = 2.0 * math.pi / sides
    return [
        (int(round(cx + radius * math.cos(start_angle + i * step))), int(round(cy + radius * math.sin(start_angle + i * step))))
        for i in range(sides)
    ]


def _star_polygon(cx: int, cy: int, outer_r: float, inner_ratio: float = 0.46) -> list[tuple[int, int]]:
    inner_r = max(1.0, outer_r * inner_ratio)
    pts: list[tuple[int, int]] = []
    for i in range(10):
        ang = -math.pi / 2 + i * (math.pi / 5)
        rad = outer_r if i % 2 == 0 else inner_r
        pts.append((int(round(cx + rad * math.cos(ang))), int(round(cy + rad * math.sin(ang)))))
    return pts


def _cross_polygon(cx: int, cy: int, r: int) -> list[tuple[int, int]]:
    t = max(1, int(round(r * 0.36)))
    return [
        (cx - t, cy - r), (cx + t, cy - r), (cx + t, cy - t),
        (cx + r, cy - t), (cx + r, cy + t), (cx + t, cy + t),
        (cx + t, cy + r), (cx - t, cy + r), (cx - t, cy + t),
        (cx - r, cy + t), (cx - r, cy - t), (cx - t, cy - t),
    ]


def draw_player_shape(
    surface: pygame.Surface,
    shape: str,
    rgb: tuple[int, int, int],
    cx: int,
    cy: int,
    radius: int,
    outline_rgb: tuple[int, int, int] | None = None,
    outline_width: int = 2,
) -> None:
    """Render one of the 9 distinct geometric player icons with optional crisp outline."""
    r = max(2, int(radius))
    kind = (shape or "CIRCLE").upper()
    if kind == "CIRCLE":
        pygame.draw.circle(surface, rgb, (cx, cy), r)
        if outline_rgb:
            pygame.draw.circle(surface, outline_rgb, (cx, cy), r + 1, outline_width)
    elif kind == "TRIANGLE":
        pts = [(cx, cy - r), (cx - r, cy + r), (cx + r, cy + r)]
        pygame.draw.polygon(surface, rgb, pts)
        if outline_rgb:
            out_pts = [(cx, cy - r - 1), (cx - r - 1, cy + r + 1), (cx + r + 1, cy + r + 1)]
            pygame.draw.polygon(surface, outline_rgb, out_pts, outline_width)
    elif kind == "SQUARE":
        rect = pygame.Rect(cx - r, cy - r, r * 2, r * 2)
        pygame.draw.rect(surface, rgb, rect)
        if outline_rgb:
            pygame.draw.rect(surface, outline_rgb, rect.inflate(2, 2), outline_width)
    elif kind == "PENTAGON":
        pygame.draw.polygon(surface, rgb, _regular_polygon(cx, cy, r, 5))
        if outline_rgb:
            pygame.draw.polygon(surface, outline_rgb, _regular_polygon(cx, cy, r + 1, 5), outline_width)
    elif kind == "HEXAGON":
        pygame.draw.polygon(surface, rgb, _regular_polygon(cx, cy, r, 6, start_angle=0.0))
        if outline_rgb:
            pygame.draw.polygon(surface, outline_rgb, _regular_polygon(cx, cy, r + 1, 6, start_angle=0.0), outline_width)
    elif kind == "STAR":
        pygame.draw.polygon(surface, rgb, _star_polygon(cx, cy, r))
        if outline_rgb:
            pygame.draw.polygon(surface, outline_rgb, _star_polygon(cx, cy, r + 1), outline_width)
    elif kind == "CROSS":
        pygame.draw.polygon(surface, rgb, _cross_polygon(cx, cy, r))
        if outline_rgb:
            pygame.draw.polygon(surface, outline_rgb, _cross_polygon(cx, cy, r + 1), outline_width)
    elif kind == "OCTAGON":
        pygame.draw.polygon(surface, rgb, _regular_polygon(cx, cy, r, 8, start_angle=math.pi / 8))
        if outline_rgb:
            pygame.draw.polygon(surface, outline_rgb, _regular_polygon(cx, cy, r + 1, 8, start_angle=math.pi / 8), outline_width)
    else:  # DIAMOND
        pts = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
        pygame.draw.polygon(surface, rgb, pts)
        if outline_rgb:
            out_pts = [(cx, cy - r - 1), (cx + r + 1, cy), (cx, cy + r + 1), (cx - r - 1, cy)]
            pygame.draw.polygon(surface, outline_rgb, out_pts, outline_width)


def build_wall_surface(walls: list[list[int]], grid_size: int, board_px: int) -> pygame.Surface:
    """Pre-render edge-wall lines directly along N x N tile borders + flush outer border."""
    surf = pygame.Surface((board_px, board_px))
    surf.fill((0, 0, 0))
    surf.set_colorkey((0, 0, 0))

    n = max(1, grid_size)
    cell_px = board_px / n
    lw = max(1, min(4, round(cell_px * 0.11)))
    half = lw // 2
    edges = [round(i * board_px / n) for i in range(n + 1)]
    h_rows = min(n, len(walls))

    for y in range(h_rows):
        row = walls[y]
        w_cols = min(n, len(row))
        ey0 = edges[y]
        ey1 = edges[y + 1]
        for x in range(w_cols):
            mask = row[x]
            if not mask:
                continue
            ex0 = edges[x]
            ex1 = edges[x + 1]
            if y > 0 and (mask & protocol.WALL_UP):
                x_start = max(0, ex0 - half)
                x_end = min(board_px, ex1 - half + lw)
                y_start = max(0, ey0 - half)
                pygame.draw.rect(surf, WALL_WHITE, pygame.Rect(x_start, y_start, max(lw, x_end - x_start), lw))
            if x > 0 and (mask & protocol.WALL_LEFT):
                x_start = max(0, ex0 - half)
                y_start = max(0, ey0 - half)
                y_end = min(board_px, ey1 - half + lw)
                pygame.draw.rect(surf, WALL_WHITE, pygame.Rect(x_start, y_start, lw, max(lw, y_end - y_start)))

    pygame.draw.rect(surf, WALL_WHITE, pygame.Rect(0, 0, board_px, board_px), max(2, lw))
    return surf


def draw_visible_walls(
    surf: pygame.Surface,
    walls: list[list[int]],
    grid_size: int,
    draw_bx: int,
    draw_by: int,
    scaled_px: int,
    edges: list[int],
    viewport: pygame.Rect,
) -> None:
    """Draw razor-sharp maze edge walls only within the visible zoomed viewport."""
    n = max(1, grid_size)
    cell_px = scaled_px / n
    lw = max(1, min(6, round(cell_px * 0.11)))
    half = lw // 2
    vx0 = max(0, int(math.floor((viewport.left - draw_bx) / cell_px)) - 1)
    vx1 = min(n, int(math.ceil((viewport.right - draw_bx) / cell_px)) + 1)
    vy0 = max(0, int(math.floor((viewport.top - draw_by) / cell_px)) - 1)
    vy1 = min(n, int(math.ceil((viewport.bottom - draw_by) / cell_px)) + 1)
    h_rows = min(vy1, len(walls))

    for y in range(vy0, h_rows):
        row = walls[y]
        w_cols = min(vx1, len(row))
        ey0 = draw_by + edges[y]
        ey1 = draw_by + edges[y + 1]
        for x in range(vx0, w_cols):
            mask = row[x]
            if not mask:
                continue
            ex0 = draw_bx + edges[x]
            ex1 = draw_bx + edges[x + 1]
            if y > 0 and (mask & protocol.WALL_UP):
                pygame.draw.rect(
                    surf,
                    WALL_WHITE,
                    pygame.Rect(ex0 - half, ey0 - half, max(lw, (ex1 - ex0) + lw), lw),
                )
            if x > 0 and (mask & protocol.WALL_LEFT):
                pygame.draw.rect(
                    surf,
                    WALL_WHITE,
                    pygame.Rect(ex0 - half, ey0 - half, lw, max(lw, (ey1 - ey0) + lw)),
                )

    pygame.draw.rect(surf, WALL_WHITE, pygame.Rect(draw_bx, draw_by, scaled_px, scaled_px), max(2, lw))


@dataclass
class UIControl:
    cid: str
    rect: pygame.Rect
    kind: str  # "button" | "input"
    enabled: bool = True
    on_activate: Callable[[], None] | None = None


class FontBank:
    """Loads bundled 8-bit pixel fonts (Silkscreen + PressStart2P) with graceful SysFont fallback."""

    def __init__(self, fonts_dir: Path | None = None) -> None:
        self._cache: dict[tuple[int, bool, bool], pygame.font.Font] = {}
        base = fonts_dir or (Path(__file__).resolve().parent / "fonts")
        self._regular_path = base / "Silkscreen-Regular.ttf"
        self._bold_path = base / "Silkscreen-Bold.ttf"
        self._display_path = base / "PressStart2P-Regular.ttf"
        self.uses_bundled_fonts = (
            self._regular_path.is_file()
            and self._bold_path.is_file()
            and self._display_path.is_file()
        )

    def get(self, size: int, bold: bool = False, display: bool = False) -> pygame.font.Font:
        key = (size, bold, display)
        if key not in self._cache:
            target = self._display_path if display else (self._bold_path if bold else self._regular_path)
            font: pygame.font.Font | None = None
            if target.is_file():
                try:
                    font = pygame.font.Font(str(target), size)
                except Exception:
                    font = None
            if font is None:
                font = pygame.font.SysFont("Consolas,Courier New,Lucida Console,monospace", size, bold=bold or display)
            self._cache[key] = font
        return self._cache[key]


class MazeBattleApp:
    """Main CLI-styled pygame application controller across Title, Lobby, In-Game, and Leaderboard."""

    def __init__(
        self,
        width: int = 1120,
        height: int = 820,
        host_factory: Callable[..., Any] | None = None,
        client_factory: Callable[[], Any] | None = None,
        settings_path: str | Path | None = None,
    ) -> None:
        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
            except Exception:
                pass
        sound_fx.pre_init_mixer()
        if not pygame.get_init():
            pygame.init()
        if not pygame.font.get_init():
            pygame.font.init()
        pygame.key.set_repeat(0)
        self.sfx = sound_fx.SoundBank()

        self._settings_path: Path | None = Path(settings_path) if settings_path is not None else None
        self.user_settings: dict[str, dict[str, Any]] = settings_store.load_settings(self._settings_path)
        self.sfx.apply_audio_settings(self.user_settings["audio"])
        self._font_scale_pct: int = int(self.user_settings["display"]["font_scale"])

        self.win_w = width
        self.win_h = height
        self._is_fullscreen: bool = False
        self._windowed_size: tuple[int, int] = (self.win_w, self.win_h)
        self._win32_hicons: list[int] = []
        self._load_window_icon()
        self.surface = pygame.display.set_mode((self.win_w, self.win_h), pygame.RESIZABLE)
        pygame.display.set_caption("MAZE BATTLE // TERMINAL MULTIPLAYER")
        self._apply_win32_hwnd_icon()

        self.clock = pygame.time.Clock()
        self.fonts = FontBank()
        self._host_factory = host_factory
        self._client_factory = client_factory

        self.running = True
        self._shutting_down = False
        self.screen = "TITLE"  # TITLE | LOBBY | GAME | LEADERBOARD
        self._crash_log_path: Path = Path(__file__).resolve().parent / "crash.log"
        self._last_fault_log_ts: float = -100.0

        # Session-wide DEVELOPER unlock state
        self.dev_mode = False
        self._secret_buffer = ""

        # Title / Connect form state (stateless per launch)
        self.username_input = ""
        self.room_code_input = ""
        self.error_text = ""
        self.status_toast = ""
        self.status_toast_until = 0.0
        self.status_toast_color: tuple[int, int, int] = TEXT_WARN
        self.copy_feedback_kind = ""
        self.copy_feedback_until = 0.0
        self.show_local_code = False

        # Async worker bridge for non-blocking host/join
        self.busy = False
        self.busy_text = ""
        self._op_seq = 0
        self._worker_queue: queue.Queue[tuple[int, str, Any]] = queue.Queue()

        # Active network handles & lobby state
        self.host: Any = None
        self._pending_host: Any = None
        self.client: Any = None
        self.local_player_id: str | None = None
        self.connected_username = ""
        self.is_host = False
        self.room_code = ""
        self.local_room_code = ""
        self.tunnel_active = False
        self.lobby_dev_mode = False
        self.lobby_players: list[dict[str, Any]] = []
        self.lobby_settings: dict[str, Any] = protocol.default_lobby_settings()

        # Active match state
        self._active_match_id: int = 0
        self.gamemode = protocol.MODE_TILES
        self.grid_size = 25
        self.walls: list[list[int]] = []
        self.start_tile: tuple[int, int] | None = None
        self.exit_tile: tuple[int, int] | None = None
        self.duration_sec = 120
        self.takeover_tiles: bool = False
        self.painted: dict[tuple[int, int], int] = {}
        self.remaining_sec = 120.0
        self.elapsed_ms = 0
        self.game_players: list[dict[str, Any]] = []
        self.fruits: list[dict[str, Any]] = []
        self.waves_left = 0
        self.unpainted_left = 0
        self.game_over_data: dict[str, Any] | None = None

        # Animations & cached wall/painted surfaces
        self.fruit_spawn_anims: dict[tuple[int, int], float] = {}
        self.fruit_collect_anims: list[tuple[int, int, float, tuple[int, int, int]]] = []
        self._wall_cache_key: tuple[int, int, int] | None = None
        self._wall_cache_surf: pygame.Surface | None = None
        self._painted_cache_key: tuple[int, int] | None = None
        self._painted_cache_surf: pygame.Surface | None = None
        self._painted_dirty_queue: dict[tuple[int, int], int] = {}
        self._last_leaderboard_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_board_rect: tuple[int, int, int] = (0, 0, 0)
        self._lb_anim_state: dict[str, dict[str, float]] = {}
        self._lb_last_render_t: float | None = None

        # Ground Defense live state & visual caches
        self.gd_difficulty: str = protocol.GD_DIFF_MEDIUM
        self.gd_pois: list[dict[str, Any]] = []
        self.gd_ally_tiles: set[tuple[int, int]] = set()
        self.gd_enemy_tiles: set[tuple[int, int]] = set()
        self.gd_pulses: list[list[Any]] = []
        self._gd_pulse_paths: dict[int, list[int]] = {}
        self._gd_pulses_updated_at: float = 0.0
        self._gd_fading_pulses: list[dict[str, Any]] = []
        self.gd_dev_stats: dict[str, Any] | None = None
        self._dev_console_open: bool = False
        self._dev_stat_toggles: dict[str, bool] = {k: default_on for k, _, default_on in _GD_DEV_STAT_SPECS}
        self._last_dev_panel_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self.gd_units: list[list[Any]] = []
        self._gd_unit_spawn_at: dict[int, float] = {}
        self._gd_unit_motion: dict[int, dict[str, Any]] = {}
        self._gd_unit_deaths: list[dict[str, Any]] = []
        self._gd_tile_rips: list[dict[str, Any]] = []
        self._gd_tile_grow: dict[tuple[int, int], float] = {}
        self.gd_red_coins: list[list[Any]] = []
        self.gd_heal_bubbles: list[list[Any]] = []
        self.gd_lasers: list[tuple[int, int, int, int, float, bool]] = []
        self._gd_local_aim_dir: str = "RIGHT"
        self._gd_local_aim_ts: float = 0.0
        self._gd_last_local_shot_t: float = -10.0
        self._last_opt_laser_at: float = -10.0
        self._gd_pending_local_shots: int = 0
        self._gd_aim_tokens: float = 4.0
        self._gd_aim_token_ts: float = 0.0
        self._gd_ally_cache_key: tuple[int, int] | None = None
        self._gd_ally_cache_surf: pygame.Surface | None = None
        self._gd_ally_dirty_add: set[tuple[int, int]] = set()
        self._gd_ally_dirty_rem: set[tuple[int, int]] = set()
        self._optimistic_ally_tiles: dict[tuple[int, int], float] = {}
        self._last_gd_squad_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_medkit_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_ally_btn_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_hp_bar_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_status_hud_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_shop_hud_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_hearts_top: int = 0
        self._gd_tutorial_active: bool = False
        self._gd_tutorial_slide_idx: int = 0
        self._gd_tutorial_slide_started_at: float = 0.0
        self._gd_tutorial_auto_ran_match: bool = False
        self._gd_tutorial_cam_x: float = 0.0
        self._gd_tutorial_cam_y: float = 0.0
        self._gd_tutorial_cam_zoom: float = 1.0
        self._gd_tutorial_cam_initialized: bool = False
        self._gd_tutorial_restoring: bool = False
        self._gd_tutorial_locked_slide_id: str | None = None
        self._gd_tutorial_locked_target: tuple[float, float] | None = None
        self._gd_tutorial_locked_unit_id: int | None = None
        self._last_gd_tutorial_card_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_spotlight_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_backdrop_alpha: int = 0
        self._last_frame_now: float = 0.0
        self._gd_display_hp: dict[str, float] = {}
        self._gd_hp_anim_last_ts: float | None = None
        self._gd_last_local_hp: float | None = None
        self._gd_last_hurt_sfx_at: float = -10.0
        self._gd_last_mouse_aim_pos: tuple[int, int] | None = None
        self._gd_hit_flash_active: bool = False
        self._gd_hit_flash_start_at: float = 0.0
        self._gd_hit_flash_start_alpha: float = 0.0
        self._gd_hit_flash_peak_alpha: float = 0.0
        self._gd_low_hp_disp_alpha: float = 0.0
        self._gd_low_hp_disp_spread: float = 0.0
        self._gd_low_hp_disp_sev: float = 0.0
        self._gd_low_hp_last_ts: float | None = None
        self._gd_vignette_cache: dict[
            tuple[int, int, int, int, str],
            tuple[pygame.Surface, pygame.Surface, pygame.Surface, pygame.Surface, int, int],
        ] = {}
        self._gd_hover_tooltip_cid: str | None = None
        self._gd_hover_tooltip_started_at: float = 0.0
        self._gd_hover_tooltip_alpha_t: float = 0.0
        self._last_gd_tooltip_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tooltip_dim_alpha: int = 0

        # Post-game 2-page Leaderboard, Territory Timelapse & GIF export state
        self._tl_frames: list[dict[str, Any]] = []
        self._tl_walls: list[list[int]] = []
        self._tl_grid_size: int = 25
        self._tl_gamemode: str = protocol.MODE_TILES
        self._tl_last_snap_at: float = -10.0
        self._tl_match_start_at: float = 0.0
        self._tl_page: int = 0
        self._tl_playing: bool = True
        self._tl_speed: int = TIMELAPSE_DEFAULT_SPEED
        self._tl_show_walls: bool = True
        self._tl_show_pois: bool = True
        self._tl_cursor: float = 0.0
        self._tl_last_tick_at: float | None = None
        self._tl_dragging_scrub: bool = False
        self._tl_scrub_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._tl_exporting_gif: bool = False
        self._tl_last_gif_path: str = ""
        self._tl_cached_key: tuple[Any, ...] | None = None
        self._tl_cached_surf: pygame.Surface | None = None
        self._cached_postgame_lobby: dict[str, Any] | None = None
        self._timelapse_dir: Path = Path(__file__).resolve().parent / "timelapses"

        # Pre-match 3-second countdown + red YOU callout fade state
        self._countdown_end_at: float = 0.0
        self._go_flash_until: float = 0.0
        self._you_callout_fade_end: float = 0.0
        self._last_countdown_int: int | None = None
        self._countdown_go_played: bool = True

        # Interactive focus & input state
        self.controls: list[UIControl] = []
        self.focused_id: str | None = "input_username"
        self.mouse_pos = (0, 0)
        self._esc_confirm_until = 0.0
        self._move_seq: int = 0
        self._last_state_seq: int = 0
        self._local_owned_pos: tuple[int, int] | None = None
        self._unacked_steps: list[tuple[int, int, int, float]] = []
        self._last_local_move_ts: float = 0.0
        self._prev_local_ko: bool = False
        self._vis_player_pos: dict[str, tuple[float, float]] = {}
        self._vis_pos_last_ts: float | None = None
        self._held_move_keys: list[int] = []
        self._next_move_repeat_at: float = 0.0
        self._space_held: bool = False
        self._next_shoot_repeat_at: float = 0.0
        self._lmb_shoot_held: bool = False
        self._lmb_shoot_next_at: float = 0.0

        # Minimalist Settings modal state
        self._settings_open: bool = False
        self._settings_tab: str = "AUDIO"
        self._settings_draft: dict[str, dict[str, Any]] = copy.deepcopy(self.user_settings)
        self._settings_rebind_action: str | None = None
        self._settings_dragging_slider: str | None = None
        self._settings_slider_rects: dict[str, pygame.Rect] = {}
        self._settings_modal_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)

        # In-game Camera zoom / lock-on-player / minimap state
        cam_cfg = self.user_settings["camera"]
        self._cam_mode: str = str(cam_cfg.get("mode", "lock_player"))
        self._cam_zoom: float = float(cam_cfg.get("default_zoom", 1.0)) if self._cam_mode == "lock_player" else 1.0
        self._cam_saved_zoom: float = max(1.0, float(cam_cfg.get("default_zoom", 1.0)))
        self._cam_x: float = 0.0
        self._cam_y: float = 0.0
        self._cam_initialized: bool = False
        self._cam_last_ts: float | None = None
        self._last_cam_transform: tuple[int, int, int, float] = (0, 0, 0, 1.0)
        self._last_viewport_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._last_minimap_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._mm_bg_surf: pygame.Surface | None = None
        self._mm_bg_key: tuple[Any, ...] | None = None
        self._mm_bg_last_t: float = -10.0
        self._mm_dirty: bool = True

        # Scrollable Lobby [ MATCH SETTINGS ] state
        self._lobby_settings_scroll_y: float = 0.0
        self._lobby_settings_scroll_max: float = 0.0
        self._lobby_settings_viewport_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._lobby_settings_sb_track_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._lobby_settings_sb_thumb_rect: pygame.Rect = pygame.Rect(0, 0, 0, 0)
        self._lobby_settings_dragging_sb: bool = False
        self._lobby_settings_drag_offset: int = 0

    def _load_window_icon(self) -> None:
        icon_path = Path(__file__).resolve().parent / "app.ico"
        if icon_path.exists():
            try:
                icon_surf = pygame.image.load(str(icon_path))
                pygame.display.set_icon(icon_surf)
            except Exception:
                pass

    def _apply_win32_hwnd_icon(self) -> None:
        if sys.platform != "win32" or os.environ.get("SDL_VIDEODRIVER") == "dummy":
            return
        icon_path = Path(__file__).resolve().parent / "app.ico"
        if not icon_path.exists():
            return
        try:
            hwnd = pygame.display.get_wm_info().get("window")
            if not hwnd:
                return
            u32 = ctypes.windll.user32
            u32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            u32.LoadImageW.restype = ctypes.c_void_p
            u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
            if not self._win32_hicons:
                h_small = u32.LoadImageW(None, str(icon_path), 1, 16, 16, 0x0010)
                h_big = u32.LoadImageW(None, str(icon_path), 1, 48, 48, 0x0010)
                self._win32_hicons = [h_small, h_big]
            h_small, h_big = self._win32_hicons[0], self._win32_hicons[1]
            if h_small:
                u32.SendMessageW(hwnd, 0x0080, 0, h_small)
            if h_big:
                u32.SendMessageW(hwnd, 0x0080, 1, h_big)
        except Exception:
            pass

    def _invalidate_render_caches(self) -> None:
        self._wall_cache_key = None
        self._wall_cache_surf = None
        self._painted_cache_key = None
        self._painted_cache_surf = None
        self._gd_ally_cache_key = None
        self._gd_ally_cache_surf = None
        self._gd_last_mouse_aim_pos = None
        self._mm_bg_surf = None
        self._mm_bg_key = None
        self._mm_dirty = True
        self._gd_vignette_cache.clear()
        self._tl_cached_key = None
        self._tl_cached_surf = None

    def _desktop_fallback_size(self) -> tuple[int, int]:
        fb_w, fb_h = self._windowed_size
        if hasattr(pygame.display, "get_desktop_sizes"):
            try:
                sizes = pygame.display.get_desktop_sizes()
                if sizes and sizes[0][0] >= 840 and sizes[0][1] >= 640:
                    fb_w, fb_h = int(sizes[0][0]), int(sizes[0][1])
            except Exception:
                pass
        return (max(840, int(fb_w)), max(640, int(fb_h)))

    def _toggle_fullscreen(self) -> None:
        self._clear_held_inputs()
        if not self._is_fullscreen:
            prev_windowed = (max(840, int(self.win_w)), max(640, int(self.win_h)))
            self._windowed_size = prev_windowed
            try:
                surf = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            except pygame.error:
                fb_w, fb_h = self._desktop_fallback_size()
                try:
                    surf = pygame.display.set_mode((fb_w, fb_h), pygame.FULLSCREEN)
                except pygame.error:
                    return
            sw, sh = surf.get_size()
            if sw < 840 or sh < 640:
                fb_w, fb_h = self._desktop_fallback_size()
                try:
                    surf = pygame.display.set_mode((fb_w, fb_h), pygame.FULLSCREEN)
                    sw, sh = surf.get_size()
                except pygame.error:
                    sw, sh = 0, 0
                if sw < 840 or sh < 640:
                    try:
                        restored = pygame.display.set_mode(prev_windowed, pygame.RESIZABLE)
                        if restored.get_size() != prev_windowed:
                            restored = pygame.display.set_mode(prev_windowed, pygame.RESIZABLE)
                        self.surface = restored
                        self.win_w, self.win_h = restored.get_size()
                    except pygame.error:
                        self.surface = surf
                        self.win_w, self.win_h = surf.get_size()
                    self._is_fullscreen = False
                    self._apply_win32_hwnd_icon()
                    self._invalidate_render_caches()
                    pygame.event.clear(pygame.VIDEORESIZE)
                    return
            self.surface = surf
            self.win_w, self.win_h = sw, sh
            self._is_fullscreen = True
        else:
            rw = max(840, int(self._windowed_size[0]))
            rh = max(640, int(self._windowed_size[1]))
            try:
                surf = pygame.display.set_mode((rw, rh), pygame.RESIZABLE)
                if surf.get_size() != (rw, rh):
                    surf = pygame.display.set_mode((rw, rh), pygame.RESIZABLE)
            except pygame.error:
                return
            sw, sh = surf.get_size()
            self.surface = surf
            self.win_w, self.win_h = (sw, sh) if (sw > 0 and sh > 0) else (rw, rh)
            self._is_fullscreen = False
        self._apply_win32_hwnd_icon()
        self._invalidate_render_caches()
        pygame.event.clear(pygame.VIDEORESIZE)

    def _make_host(self, username: str, use_tunnel: bool, dev_mode: bool) -> Any:
        if self._host_factory is not None:
            return self._host_factory(host_username=username, use_tunnel=use_tunnel, dev_mode=dev_mode)
        from net_host import GameHostServer

        return GameHostServer(host_username=username, use_tunnel=use_tunnel, dev_mode=dev_mode)

    def _make_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        from net_client import GameClient

        return GameClient()

    # ------------------------------------------------------------------
    # Lifecycle & Cleanup
    # ------------------------------------------------------------------

    def _cleanup_network(self) -> None:
        self._op_seq += 1
        self.busy = False
        self.busy_text = ""
        self._esc_confirm_until = 0.0

        client, self.client = self.client, None
        host, self.host = self.host, None
        pending_host, self._pending_host = self._pending_host, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        for h in (host, pending_host):
            if h is not None:
                try:
                    h.stop()
                except Exception:
                    pass

        self.local_player_id = None
        self.is_host = False
        self.lobby_players = []
        self.room_code = ""
        self.local_room_code = ""
        self._active_match_id = 0
        self.walls = []
        self.painted.clear()
        self.fruits = []
        self.game_players = []
        self.fruit_spawn_anims.clear()
        self.fruit_collect_anims.clear()
        self._painted_dirty_queue.clear()
        self._lb_anim_state.clear()
        self._lb_last_render_t = None
        self._reset_move_prediction()
        self._clear_held_inputs()
        self._reset_gd_state()
        self._reset_timelapse()
        self._cached_postgame_lobby = None
        self._invalidate_render_caches()
        self._sync_camera_from_settings(reset_live=True)

    def _reset_timelapse(self) -> None:
        self._tl_frames = []
        self._tl_walls = []
        self._tl_grid_size = self.grid_size
        self._tl_gamemode = self.gamemode
        self._tl_last_snap_at = -10.0
        self._tl_match_start_at = 0.0
        self._tl_page = 0
        self._tl_playing = True
        self._tl_speed = TIMELAPSE_DEFAULT_SPEED
        self._tl_show_walls = True
        self._tl_show_pois = True
        self._tl_cursor = 0.0
        self._tl_last_tick_at = None
        self._tl_dragging_scrub = False
        self._tl_scrub_rect = pygame.Rect(0, 0, 0, 0)
        self._tl_cached_key = None
        self._tl_cached_surf = None

    def _reset_move_prediction(self) -> None:
        self._move_seq = 0
        self._last_state_seq = 0
        self._local_owned_pos = None
        self._unacked_steps.clear()
        self._last_local_move_ts = 0.0
        self._prev_local_ko = False
        self._vis_player_pos.clear()
        self._vis_pos_last_ts = None

    def _clear_held_inputs(self) -> None:
        self._held_move_keys.clear()
        self._next_move_repeat_at = 0.0
        self._space_held = False
        self._next_shoot_repeat_at = 0.0
        self._lmb_shoot_held = False
        self._lmb_shoot_next_at = 0.0
        self._settings_dragging_slider = None
        self._lobby_settings_dragging_sb = False
        self._tl_dragging_scrub = False

    def _clear_gd_damage_indicators(self) -> None:
        self._gd_hit_flash_active = False
        self._gd_hit_flash_start_at = 0.0
        self._gd_hit_flash_start_alpha = 0.0
        self._gd_hit_flash_peak_alpha = 0.0
        self._gd_low_hp_disp_alpha = 0.0
        self._gd_low_hp_disp_spread = 0.0
        self._gd_low_hp_disp_sev = 0.0
        self._gd_low_hp_last_ts = None

    def _reset_gd_state(self) -> None:
        self.gd_difficulty = protocol.GD_DIFF_MEDIUM
        self.gd_pois = []
        self.gd_ally_tiles.clear()
        self.gd_enemy_tiles.clear()
        self.gd_pulses = []
        self._gd_pulse_paths.clear()
        self._gd_pulses_updated_at = 0.0
        self._gd_fading_pulses.clear()
        self.gd_dev_stats = None
        self._last_dev_panel_rect = pygame.Rect(0, 0, 0, 0)
        self.gd_units = []
        self._gd_unit_spawn_at.clear()
        self._gd_unit_motion.clear()
        self._gd_unit_deaths.clear()
        self._gd_tile_rips.clear()
        self._gd_tile_grow.clear()
        self.gd_red_coins = []
        self.gd_heal_bubbles = []
        self.gd_lasers = []
        self._gd_local_aim_dir = "RIGHT"
        self._gd_local_aim_ts = 0.0
        self._gd_last_local_shot_t = -10.0
        self._last_opt_laser_at = -10.0
        self._gd_pending_local_shots = 0
        self._gd_aim_tokens = 4.0
        self._gd_aim_token_ts = 0.0
        self._gd_ally_cache_key = None
        self._gd_ally_cache_surf = None
        self._gd_ally_dirty_add.clear()
        self._gd_ally_dirty_rem.clear()
        self._optimistic_ally_tiles.clear()
        self._gd_display_hp.clear()
        self._gd_hp_anim_last_ts = None
        self._gd_last_local_hp = None
        self._gd_last_hurt_sfx_at = -10.0
        self._gd_last_mouse_aim_pos = None
        self._clear_gd_damage_indicators()
        self._gd_hover_tooltip_cid = None
        self._gd_hover_tooltip_started_at = 0.0
        self._gd_hover_tooltip_alpha_t = 0.0
        self._last_gd_tooltip_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tooltip_dim_alpha = 0
        self._gd_tutorial_active = False
        self._gd_tutorial_slide_idx = 0
        self._gd_tutorial_slide_started_at = 0.0
        self._gd_tutorial_auto_ran_match = False
        self._gd_tutorial_cam_initialized = False
        self._gd_tutorial_restoring = False
        self._gd_tutorial_locked_slide_id = None
        self._gd_tutorial_locked_target = None
        self._gd_tutorial_locked_unit_id = None
        self._last_gd_status_hud_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_shop_hud_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_card_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_spotlight_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_backdrop_alpha = 0

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self.running = False
        self._cleanup_network()
        if pygame.get_init():
            pygame.quit()

    def _log_nonfatal_fault(self, context: str, exc: BaseException, now: float | None = None) -> None:
        """Rate-limited fault logger to crash.log + non-fatal warning toast to keep host sessions alive."""
        ts = time.monotonic() if now is None else float(now)
        if (ts - self._last_fault_log_ts) < 2.0:
            return
        self._last_fault_log_ts = ts
        try:
            iso_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            header = (
                f"=== Maze Battle Non-Fatal UI Fault ({iso_now}) [{context}] ===\n"
                f"App: {protocol.APP_VERSION} | Screen: {self.screen} | Match: {self._active_match_id}\n"
            )
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            with self._crash_log_path.open("a", encoding="utf-8") as fh:
                fh.write(header + tb + "\n")
        except Exception:
            pass
        try:
            self._show_toast(f"Recovered UI error ({context}) — check crash.log", 3.5)
        except Exception:
            pass

    def run(self) -> None:
        try:
            while self.running:
                now = time.monotonic()
                try:
                    self._process_pygame_events(now)
                except Exception as exc:
                    self._log_nonfatal_fault("EVENTS", exc, now)
                if not self.running:
                    break
                try:
                    self._drain_worker_queue()
                except Exception as exc:
                    self._log_nonfatal_fault("WORKER", exc, now)
                try:
                    self._poll_network_events(now)
                except Exception as exc:
                    self._log_nonfatal_fault("NETWORK", exc, now)
                try:
                    self.render_frame(now)
                    pygame.display.flip()
                except Exception as exc:
                    self._log_nonfatal_fault("RENDER", exc, now)
                self.clock.tick(60)
        finally:
            self.shutdown()

    # ------------------------------------------------------------------
    # Actions (Host, Join, Settings, Copy/Paste, Secret Unlock)
    # ------------------------------------------------------------------

    def _show_toast(
        self,
        message: str,
        duration: float = 3.5,
        color: tuple[int, int, int] = TEXT_WARN,
    ) -> None:
        self.status_toast = message
        self.status_toast_until = time.monotonic() + duration
        self.status_toast_color = color

    def _is_text_input_focused(self) -> bool:
        return self.screen == "TITLE" and self.focused_id in ("input_username", "input_room_code")

    def _feed_secret_char(self, ch: str) -> None:
        if not ch or not ch.isalpha():
            return
        self._secret_buffer = (self._secret_buffer + ch.upper())[-16:]
        if self._secret_buffer.endswith("DEVELOPER") and not self.dev_mode:
            self._unlock_developer_mode()

    def _unlock_developer_mode(self) -> None:
        self.dev_mode = True
        self.sfx.play("dev_unlock")
        self._show_toast("DEVELOPER MODE UNLOCKED FOR THIS SESSION", 4.0)
        if self.host is not None:
            try:
                self.host.set_dev_mode(True)
            except Exception:
                pass
        if self.client is not None and self.is_host and self.screen == "LOBBY":
            try:
                self.client.send_update_settings(self.lobby_settings, dev_mode=True)
            except Exception:
                pass

    def _start_host_flow(self) -> None:
        if self.busy:
            return
        try:
            clean_user = protocol.sanitize_username(self.username_input)
        except protocol.ProtocolError as exc:
            self.error_text = exc.message
            self.focused_id = "input_username"
            return

        self.username_input = clean_user
        self.connected_username = clean_user
        self.error_text = ""
        self.busy = True
        self.busy_text = "Connecting to Cloudflare relay..."
        self._op_seq += 1
        op_id = self._op_seq
        dev_flag = self.dev_mode

        def _worker() -> None:
            host_obj = None
            client_obj = None
            try:
                host_obj = self._make_host(username=clean_user, use_tunnel=True, dev_mode=dev_flag)
                self._pending_host = host_obj
                info = host_obj.start(timeout=15.0)
                if op_id != self._op_seq or self._shutting_down:
                    host_obj.stop()
                    return
                client_obj = self._make_client()
                welcome = client_obj.connect(
                    info["local_ws_url"],
                    clean_user,
                    token=info["token"],
                    host_secret=info.get("host_secret"),
                )
                self._pending_host = None
                self._worker_queue.put((op_id, "HOST_OK", (host_obj, client_obj, info, welcome)))
            except Exception as exc:
                self._pending_host = None
                if client_obj is not None:
                    try:
                        client_obj.close()
                    except Exception:
                        pass
                if host_obj is not None:
                    try:
                        host_obj.stop()
                    except Exception:
                        pass
                msg = exc.message if isinstance(exc, protocol.ProtocolError) else str(exc) or "Failed to start room."
                self._worker_queue.put((op_id, "ERR", msg))

        threading.Thread(target=_worker, daemon=True, name="maze-host-start").start()

    def _start_join_flow(self) -> None:
        if self.busy:
            return
        try:
            clean_user = protocol.sanitize_username(self.username_input)
        except protocol.ProtocolError as exc:
            self.error_text = exc.message
            self.focused_id = "input_username"
            return

        raw_code = self.room_code_input.strip()
        try:
            protocol.decode_room_code(raw_code)
        except protocol.ProtocolError as exc:
            self.error_text = exc.message
            self.focused_id = "input_room_code"
            return

        self.username_input = clean_user
        self.connected_username = clean_user
        self.error_text = ""
        self.busy = True
        self.busy_text = "Connecting to encrypted room..."
        self._op_seq += 1
        op_id = self._op_seq

        def _worker() -> None:
            client_obj = None
            try:
                client_obj = self._make_client()
                welcome = client_obj.connect(raw_code, clean_user)
                self._worker_queue.put((op_id, "JOIN_OK", (client_obj, raw_code, welcome)))
            except Exception as exc:
                if client_obj is not None:
                    try:
                        client_obj.close()
                    except Exception:
                        pass
                msg = exc.message if isinstance(exc, protocol.ProtocolError) else str(exc) or "Unable to connect to room."
                self._worker_queue.put((op_id, "ERR", msg))

        threading.Thread(target=_worker, daemon=True, name="maze-client-join").start()

    def _drain_worker_queue(self) -> None:
        while True:
            try:
                op_id, status, payload = self._worker_queue.get_nowait()
            except queue.Empty:
                break

            if status == "GIF_OK":
                self._tl_exporting_gif = False
                saved_path = str(payload)
                self._tl_last_gif_path = saved_path
                self._show_toast(f"GIF SAVED: {Path(saved_path).name}", 4.5, color=TEXT_SUCCESS)
                continue
            if status == "GIF_ERR":
                self._tl_exporting_gif = False
                self._show_toast(f"GIF EXPORT FAILED: {payload}", 4.0, color=TEXT_ERROR)
                continue

            if op_id != self._op_seq or self._shutting_down:
                if status == "HOST_OK":
                    h_obj, c_obj, _, _ = payload
                    try:
                        c_obj.close()
                    except Exception:
                        pass
                    try:
                        h_obj.stop()
                    except Exception:
                        pass
                elif status == "JOIN_OK":
                    c_obj, _, _ = payload
                    try:
                        c_obj.close()
                    except Exception:
                        pass
                continue

            self.busy = False
            self.busy_text = ""

            if status == "ERR":
                self.error_text = str(payload)
            elif status == "HOST_OK":
                host_obj, client_obj, info, welcome = payload
                self.host = host_obj
                self.client = client_obj
                self.is_host = True
                if self.dev_mode:
                    try:
                        self.host.set_dev_mode(True)
                    except Exception:
                        pass
                self.room_code = info.get("room_code", "")
                self.local_room_code = info.get("local_room_code", "")
                self.tunnel_active = bool(info.get("tunnel_active", False))
                self.show_local_code = not self.tunnel_active
                self.lobby_settings = protocol.default_lobby_settings()
                self._extract_welcome_identity(welcome, client_obj)
                self.screen = "LOBBY"
                self.focused_id = "btn_copy_code"
            elif status == "JOIN_OK":
                client_obj, raw_code, welcome = payload
                self.host = None
                self.client = client_obj
                self.is_host = False
                self.room_code = raw_code
                self.local_room_code = ""
                self.tunnel_active = raw_code.upper().startswith(("MB2-", "MB1-"))
                self._extract_welcome_identity(welcome, client_obj)
                self.screen = "LOBBY"
                self.focused_id = "btn_copy_code"

    def _extract_welcome_identity(self, welcome: Any, client_obj: Any) -> None:
        pid = None
        if isinstance(welcome, dict):
            pid = welcome.get("player_id")
        if not pid:
            pid = getattr(client_obj, "player_id", None)
        if pid:
            self.local_player_id = str(pid)
        if isinstance(welcome, dict) and isinstance(welcome.get("lobby"), dict):
            self._handle_lobby_state(welcome["lobby"])

    def _leave_room(self, error_msg: str = "") -> None:
        self._cleanup_network()
        self.screen = "TITLE"
        self.error_text = error_msg
        self.focused_id = "input_username"

    def _paste_room_code(self) -> None:
        raw = clipboard_get()
        cleaned = "".join(ch for ch in raw.strip() if ch.isprintable() and not ch.isspace())[:96]
        if cleaned:
            self.room_code_input = cleaned
            self.error_text = ""

    def _copy_code(self, code_text: str, kind: str) -> None:
        if not code_text:
            return
        clipboard_set(code_text)
        self.copy_feedback_kind = kind
        self.copy_feedback_until = time.monotonic() + 1.8

    def _update_setting(self, **changes: Any) -> None:
        if not self.is_host or self.client is None:
            return
        eff_dev = self.dev_mode or self.lobby_dev_mode
        draft = dict(self.lobby_settings)
        prev_gm = draft.get("gamemode")
        draft.update(changes)
        if draft.get("gamemode") == protocol.MODE_GROUND:
            if "grid_size" not in changes:
                draft["grid_size"] = max(protocol.GD_MIN_GRID, int(draft.get("grid_size", protocol.GD_MIN_GRID)))
            preset = str(draft.get("gd_neutral_preset", protocol.GD_NEUTRAL_NORMAL)).upper()
            if preset not in protocol.GD_NEUTRAL_PRESETS:
                preset = protocol.GD_NEUTRAL_NORMAL
            draft["gd_neutral_preset"] = preset
            if "gd_neutral_pois" not in changes or "grid_size" in changes or "gd_neutral_preset" in changes:
                draft["gd_neutral_pois"] = protocol.gd_neutral_flag_count(int(draft["grid_size"]), preset)
        try:
            validated = protocol.validate_lobby_settings(draft, dev_mode=eff_dev)
        except protocol.ProtocolError as exc:
            self._show_toast(exc.message)
            return
        new_cap = protocol.max_players_for_gamemode(validated["gamemode"])
        if len(self.lobby_players) > new_cap:
            self._show_toast(f"Tiles Coloring supports at most {new_cap} players (currently {len(self.lobby_players)} in lobby).")
            return
        self.lobby_settings = validated
        if validated.get("gamemode") != prev_gm:
            self._lobby_settings_scroll_y = 0.0
        try:
            self.client.send_update_settings(validated, dev_mode=eff_dev)
        except Exception as exc:
            self._show_toast(str(exc))

    # ------------------------------------------------------------------
    # Server Packet Handling
    # ------------------------------------------------------------------

    def _poll_network_events(self, now: float) -> None:
        if self.client is None:
            return
        try:
            packets = self.client.poll_events()
        except Exception as exc:
            self._leave_room(f"Disconnected: {exc}")
            return

        for pkt in packets or ():
            if not isinstance(pkt, dict):
                continue
            ptype = pkt.get("type")
            try:
                if ptype == "WELCOME":
                    self._extract_welcome_identity(pkt, self.client)
                elif ptype == "LOBBY_STATE":
                    self._handle_lobby_state(pkt)
                elif ptype == "GAME_START":
                    self._handle_game_start(pkt, now)
                elif ptype == "STATE_UPDATE":
                    self._apply_state_update(pkt, now, initial=False)
                elif ptype == "GAME_OVER":
                    if self.gamemode in (protocol.MODE_GROUND, protocol.MODE_TILES):
                        end_sec = float(pkt.get("duration_sec") or 0.0)
                        if end_sec <= 0.0 and self.elapsed_ms > 0:
                            end_sec = self.elapsed_ms / 1000.0
                        elif end_sec <= 0.0 and self._tl_match_start_at > 0.0:
                            end_sec = max(0.0, now - self._tl_match_start_at)
                        self._record_timelapse_snapshot(end_sec, now, is_flood=False)
                        self._append_victory_flood_frames(pkt, end_sec)
                    if isinstance(pkt.get("lobby"), dict):
                        self._cached_postgame_lobby = dict(pkt["lobby"])
                    self.game_over_data = pkt
                    self._active_match_id = 0
                    self._esc_confirm_until = 0.0
                    self._reset_move_prediction()
                    self._gd_pulse_paths.clear()
                    self._clear_held_inputs()
                    self._clear_gd_damage_indicators()
                    self._close_gd_tutorial(restore_smooth=False)
                    self._gd_tutorial_auto_ran_match = False
                    self._tl_page = 0
                    self._tl_playing = True
                    self._tl_speed = TIMELAPSE_DEFAULT_SPEED
                    self._tl_show_walls = True
                    self._tl_cursor = 0.0
                    self._tl_last_tick_at = None
                    self._tl_cached_key = None
                    self._tl_cached_surf = None
                    gm = pkt.get("gamemode", self.gamemode)
                    board = pkt.get("leaderboard") or []
                    if gm == protocol.MODE_GROUND:
                        won = str(pkt.get("winner", "")).upper() == "ALLY"
                        self.sfx.play("win" if won else "defeat")
                    else:
                        won = any(
                            isinstance(row, dict)
                            and int(row.get("rank", 99)) == 1
                            and row.get("player_id") == self.local_player_id
                            and (gm == protocol.MODE_TILES or bool(row.get("escaped")))
                            for row in board
                        )
                        self.sfx.play("win" if won else "game_over")
                    self.screen = "LEADERBOARD"
                    self.focused_id = "btn_back_lobby"
                elif ptype == "ERROR":
                    err = pkt.get("error") if isinstance(pkt.get("error"), dict) else {}
                    msg = err.get("message") or pkt.get("message") or "Server error."
                    self._show_toast(str(msg))
                elif ptype == "DISCONNECTED":
                    reason = pkt.get("reason") or "Connection closed by host."
                    self._leave_room(f"Disconnected: {reason}")
                    return
            except Exception as exc:
                self._log_nonfatal_fault(f"PACKET:{ptype}", exc, now)

    def _handle_lobby_state(self, pkt: dict[str, Any]) -> None:
        if isinstance(pkt.get("room_code"), str):
            self.room_code = pkt["room_code"]
        if pkt.get("local_room_code"):
            self.local_room_code = str(pkt["local_room_code"])
        if "tunnel_active" in pkt and pkt["tunnel_active"] is not None:
            self.tunnel_active = bool(pkt["tunnel_active"])
        self.lobby_players = [p for p in (pkt.get("players") or []) if isinstance(p, dict)]
        raw_settings = pkt.get("settings")
        if isinstance(raw_settings, dict):
            merged = protocol.default_lobby_settings()
            for k, v in raw_settings.items():
                if v is not None:
                    merged[k] = v
            self.lobby_settings = merged
        self.lobby_dev_mode = bool(pkt.get("dev_mode", False))

        if not self.local_player_id and self.client is not None and getattr(self.client, "player_id", None):
            self.local_player_id = self.client.player_id

        self.is_host = self.host is not None or any(
            p.get("player_id") == self.local_player_id and p.get("is_host") for p in self.lobby_players
        )
        if self.screen == "LEADERBOARD":
            self._cached_postgame_lobby = dict(pkt)
            return
        if self.screen != "LOBBY":
            self._cached_postgame_lobby = None
            self._reset_match_state_for_lobby()
            self.screen = "LOBBY"
            self.focused_id = "btn_copy_code"

    def _reset_match_state_for_lobby(self) -> None:
        self._clear_held_inputs()
        self._clear_gd_damage_indicators()
        self._active_match_id = 0
        self._esc_confirm_until = 0.0
        self._reset_move_prediction()
        self._countdown_end_at = 0.0
        self._go_flash_until = 0.0
        self._you_callout_fade_end = 0.0
        self._lb_anim_state.clear()
        self._lb_last_render_t = None
        self._reset_gd_state()
        self._reset_timelapse()
        self.walls = []
        self.painted.clear()
        self.fruits = []
        self.game_players = []
        self.fruit_spawn_anims.clear()
        self.fruit_collect_anims.clear()
        self._painted_dirty_queue.clear()
        self._invalidate_render_caches()

    def _record_timelapse_snapshot(self, elapsed_sec: float, now: float, is_flood: bool = False) -> None:
        if self.gamemode not in (protocol.MODE_GROUND, protocol.MODE_TILES):
            return
        self._tl_last_snap_at = float(now)
        n = max(1, int(self.grid_size))
        if self.gamemode == protocol.MODE_GROUND:
            pois_snap: list[tuple[int, int, str, int]] = []
            for p in self.gd_pois:
                if not isinstance(p, dict):
                    continue
                rad = (
                    max(0, int(p["radius"]))
                    if "radius" in p
                    else (max(0, int(p["span"]) // 2) if "span" in p else (2 if p.get("is_center") else 1))
                )
                pois_snap.append((int(p.get("x", 0)), int(p.get("y", 0)), str(p.get("owner", "NEUTRAL")).upper(), rad))
            self._tl_frames.append({
                "t": max(0.0, float(elapsed_sec)),
                "is_flood": bool(is_flood),
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "ally": frozenset(self.gd_ally_tiles),
                "enemy": frozenset(self.gd_enemy_tiles),
                "pois": pois_snap,
            })
        else:
            self._tl_frames.append({
                "t": max(0.0, float(elapsed_sec)),
                "is_flood": bool(is_flood),
                "gamemode": protocol.MODE_TILES,
                "grid_size": n,
                "painted": dict(self.painted),
            })

    def _append_victory_flood_frames(self, pkt: dict[str, Any], end_sec: float) -> None:
        """Append 16 progressive multi-source BFS wave frames filling remaining tiles with victor color."""
        if not self._tl_frames or self.gamemode not in (protocol.MODE_GROUND, protocol.MODE_TILES):
            return
        reason = str(pkt.get("reason", "")).strip().upper()
        if any(tok in reason for tok in ("ABORT", "LEFT", "DISCONNECT")):
            return

        n = max(1, int(self._tl_grid_size or self.grid_size))
        walls = self._tl_walls if self._tl_walls else self.walls
        base_frame = self._tl_frames[-1]

        def _can_pass(x0: int, y0: int, d_name: str) -> bool:
            dx, dy = protocol.DIRECTIONS[d_name]
            nx, ny = x0 + dx, y0 + dy
            if not (0 <= nx < n and 0 <= ny < n):
                return False
            bit = protocol.DIR_WALL_BITS[d_name]
            if 0 <= y0 < len(walls) and 0 <= x0 < len(walls[y0]):
                return (walls[y0][x0] & bit) == 0
            return True

        def _bfs_distances(seeds: set[tuple[int, int]], targets: set[tuple[int, int]]) -> list[tuple[int, int]]:
            if not targets:
                return []
            dist: dict[tuple[int, int], int] = {}
            q: deque[tuple[int, int]] = deque()
            start_seeds = seeds if seeds else {(n // 2, n // 2)}
            for s in start_seeds:
                if 0 <= s[0] < n and 0 <= s[1] < n and s not in dist:
                    dist[s] = 0
                    q.append(s)
            while q:
                cx, cy = q.popleft()
                cd = dist[(cx, cy)]
                for d_name, (dx, dy) in protocol.DIRECTIONS.items():
                    if not _can_pass(cx, cy, d_name):
                        continue
                    nb = (cx + dx, cy + dy)
                    if nb not in dist:
                        dist[nb] = cd + 1
                        q.append(nb)
            max_d = max(dist.values(), default=0) + 1
            ordered = sorted(
                targets,
                key=lambda pt: (dist.get(pt, max_d + abs(pt[0] - n // 2) + abs(pt[1] - n // 2)), pt[1], pt[0]),
            )
            return ordered

        if self.gamemode == protocol.MODE_GROUND:
            winner_raw = str(pkt.get("winner", "")).strip().upper()
            if winner_raw == "ALLY" or reason == "ALLY_VICTORY":
                victor = "ALLY"
            elif winner_raw == "ENEMY" or reason in ("ENEMY_VICTORY", "SQUAD_WIPED"):
                victor = "ENEMY"
            else:
                return

            cur_ally = set(base_frame.get("ally") or ())
            cur_enemy = set(base_frame.get("enemy") or ())
            base_pois = list(base_frame.get("pois") or ())
            seeds = set(cur_ally if victor == "ALLY" else cur_enemy)
            for px, py, owner, rad in base_pois:
                if owner == victor:
                    for dy_p in range(-rad, rad + 1):
                        for dx_p in range(-rad, rad + 1):
                            if 0 <= px + dx_p < n and 0 <= py + dy_p < n:
                                seeds.add((px + dx_p, py + dy_p))
            all_cells = {(x, y) for y in range(n) for x in range(n)}
            targets = all_cells - (cur_ally if victor == "ALLY" else cur_enemy)
            ordered = _bfs_distances(seeds, targets)
            total_t = len(ordered)
            for step in range(1, TIMELAPSE_FLOOD_FRAMES + 1):
                take = total_t if step == TIMELAPSE_FLOOD_FRAMES else int(round(total_t * (step / float(TIMELAPSE_FLOOD_FRAMES))))
                batch = set(ordered[:take])
                if victor == "ALLY":
                    next_ally = cur_ally | batch
                    next_enemy = cur_enemy - batch
                else:
                    next_enemy = cur_enemy | batch
                    next_ally = cur_ally - batch
                next_pois = [
                    (px, py, victor if step == TIMELAPSE_FLOOD_FRAMES else owner, rad)
                    for (px, py, owner, rad) in base_pois
                ]
                self._tl_frames.append({
                    "t": end_sec + step * 0.15,
                    "is_flood": True,
                    "gamemode": protocol.MODE_GROUND,
                    "grid_size": n,
                    "ally": frozenset(next_ally),
                    "enemy": frozenset(next_enemy),
                    "pois": next_pois,
                })
        else:
            board = pkt.get("leaderboard") or []
            winner_row = next((r for r in board if isinstance(r, dict) and int(r.get("rank", 99)) == 1), None)
            if winner_row is None:
                return
            victor_slot = int(winner_row.get("slot", 0))
            cur_painted = dict(base_frame.get("painted") or {})
            seeds = {pos for pos, sl in cur_painted.items() if int(sl) == victor_slot}
            all_cells = {(x, y) for y in range(n) for x in range(n)}
            dark_targets = all_cells - set(cur_painted.keys())
            ordered = _bfs_distances(seeds, dark_targets)
            total_t = len(ordered)
            for step in range(1, TIMELAPSE_FLOOD_FRAMES + 1):
                take = total_t if step == TIMELAPSE_FLOOD_FRAMES else int(round(total_t * (step / float(TIMELAPSE_FLOOD_FRAMES))))
                next_painted = dict(cur_painted)
                for pt in ordered[:take]:
                    next_painted[pt] = victor_slot
                self._tl_frames.append({
                    "t": end_sec + step * 0.15,
                    "is_flood": True,
                    "gamemode": protocol.MODE_TILES,
                    "grid_size": n,
                    "painted": next_painted,
                })

    def _handle_game_start(self, pkt: dict[str, Any], now: float) -> None:
        self._active_match_id = int(pkt.get("match_id", 0) or 0)
        self.gamemode = pkt.get("gamemode", protocol.MODE_TILES)
        self.grid_size = int(pkt.get("grid_size", 25))
        self.walls = pkt.get("walls", [])
        st = pkt.get("start_tile")
        ex = pkt.get("exit_tile")
        self.start_tile = (int(st[0]), int(st[1])) if isinstance(st, (list, tuple)) and len(st) == 2 else None
        self.exit_tile = (int(ex[0]), int(ex[1])) if isinstance(ex, (list, tuple)) and len(ex) == 2 else None
        self.duration_sec = int(pkt.get("duration_sec", 120))
        self.takeover_tiles = bool(
            pkt.get("takeover_tiles", self.lobby_settings.get("takeover_tiles", False))
        )

        self.painted.clear()
        for item in pkt.get("initial_painted", []):
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                self.painted[(int(item[0]), int(item[1]))] = int(item[2])

        self.fruit_spawn_anims.clear()
        self.fruit_collect_anims.clear()
        self._wall_cache_key = None
        self._wall_cache_surf = None
        self._painted_cache_key = None
        self._painted_cache_surf = None
        self._painted_dirty_queue.clear()
        self._mm_bg_surf = None
        self._mm_bg_key = None
        self._mm_dirty = True
        self._esc_confirm_until = 0.0
        self._reset_move_prediction()
        self._lb_anim_state.clear()
        self._lb_last_render_t = None
        self._clear_held_inputs()
        self._reset_gd_state()
        self._reset_timelapse()
        self._cached_postgame_lobby = None
        self._tl_walls = [list(r) for r in self.walls]
        self._tl_grid_size = self.grid_size
        self._tl_gamemode = self.gamemode
        self._tl_match_start_at = now
        self._sync_camera_from_settings(reset_live=True)

        if self.gamemode == protocol.MODE_GROUND:
            gd_init = pkt.get("gd_init") if isinstance(pkt.get("gd_init"), dict) else {}
            self.gd_difficulty = str(gd_init.get("difficulty", protocol.GD_DIFF_MEDIUM))
            self.gd_pois = list(gd_init.get("pois", []))
            for item in gd_init.get("ally_tiles", []):
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    self.gd_ally_tiles.add((int(item[0]), int(item[1])))
            for item in gd_init.get("enemy_tiles", []):
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    self.gd_enemy_tiles.add((int(item[0]), int(item[1])))

        cd = float(pkt.get("countdown_sec", protocol.COUNTDOWN_SEC))
        if cd > 0.0:
            self._countdown_end_at = now + cd
            self._go_flash_until = now + cd + 0.45
            self._you_callout_fade_end = now + cd + 1.6
            self._last_countdown_int = None
            self._countdown_go_played = False
        else:
            self._countdown_end_at = 0.0
            self._go_flash_until = 0.0
            self._you_callout_fade_end = 0.0
            self._last_countdown_int = None
            self._countdown_go_played = True

        self.screen = "GAME"
        self.focused_id = None
        state = pkt.get("state")
        if isinstance(state, dict):
            self._apply_state_update(state, now, initial=True)
        for f in self.fruits:
            self.fruit_spawn_anims[(int(f["x"]), int(f["y"]))] = now
        self._record_timelapse_snapshot(0.0, now, is_flood=False)

        if cd <= 0.0:
            self.sfx.play("game_start")

    def _apply_state_update(self, pkt: dict[str, Any], now: float, initial: bool = False) -> None:
        if not initial and self.screen != "GAME":
            return
        raw_mid = pkt.get("match_id")
        if raw_mid is not None and self._active_match_id > 0:
            try:
                if int(raw_mid) != self._active_match_id:
                    return
            except (TypeError, ValueError):
                return
        sseq = int(pkt.get("state_seq", 0) or 0)
        if sseq > 0:
            if sseq <= self._last_state_seq:
                return
            self._last_state_seq = sseq

        prev_fruit_coords = {(int(f["x"]), int(f["y"])) for f in self.fruits if "x" in f and "y" in f}

        self.remaining_sec = float(pkt.get("remaining_sec", self.remaining_sec))
        self.elapsed_ms = int(pkt.get("elapsed_ms", self.elapsed_ms))
        self.game_players = list(pkt.get("players", self.game_players))
        self.fruits = list(pkt.get("fruits", self.fruits))
        self.waves_left = int(pkt.get("waves_left", self.waves_left))
        self.unpainted_left = int(pkt.get("unpainted_left", self.unpainted_left))

        if not initial and "countdown_sec" in pkt:
            srv_cd = float(pkt.get("countdown_sec") or 0.0)
            if srv_cd <= 0.0 and self._countdown_end_at > now:
                old_cd_end = self._countdown_end_at
                self._countdown_end_at = now
                self._go_flash_until = now + 0.45
                self._you_callout_fade_end = now + 1.6
                if self._held_move_keys and self._next_move_repeat_at >= old_cd_end - 1e-6:
                    self._next_move_repeat_at = now
                if (self._space_held or self._lmb_shoot_held) and self._next_shoot_repeat_at >= old_cd_end - 1e-6:
                    self._next_shoot_repeat_at = now
            elif srv_cd > 0.0 and abs((now + srv_cd) - self._countdown_end_at) > 0.10:
                old_cd_end = self._countdown_end_at
                new_cd_end = now + srv_cd
                self._countdown_end_at = new_cd_end
                self._go_flash_until = new_cd_end + 0.45
                self._you_callout_fade_end = new_cd_end + 1.6
                if self._held_move_keys and old_cd_end > 0.0 and self._next_move_repeat_at >= old_cd_end - 1e-6:
                    self._next_move_repeat_at = new_cd_end
                if (self._space_held or self._lmb_shoot_held) and old_cd_end > 0.0 and self._next_shoot_repeat_at >= old_cd_end - 1e-6:
                    self._next_shoot_repeat_at = new_cd_end

        pid_to_slot = {p.get("player_id"): int(p.get("slot", 0)) for p in self.game_players}
        me_after = self._local_game_player()
        my_slot = int(me_after["slot"]) if me_after and "slot" in me_after else None
        if me_after:
            mx = int(me_after.get("x", 0))
            my = int(me_after.get("y", 0))
            is_ko = bool(me_after.get("knocked_out", False))
            is_esc = bool(me_after.get("escaped", False))
            just_revived = self._prev_local_ko and not is_ko
            self._prev_local_ko = is_ko

            ack_seq = int(me_after.get("last_move_seq", 0) or 0)
            if self._unacked_steps:
                self._unacked_steps = [
                    step for step in self._unacked_steps if step[0] > ack_seq
                ]

            if initial or self._local_owned_pos is None or is_ko or is_esc or just_revived:
                self._local_owned_pos = (mx, my)
                self._unacked_steps.clear()
                if is_ko or is_esc:
                    self._clear_held_inputs()
                if is_ko:
                    self._optimistic_ally_tiles.clear()
            elif not self._unacked_steps and (now - self._last_local_move_ts) > 2.0:
                if self._local_owned_pos != (mx, my):
                    self._local_owned_pos = (mx, my)
        if self.gamemode == protocol.MODE_GROUND and me_after:
            srv_aim = me_after.get("aim_dir")
            if isinstance(srv_aim, str) and srv_aim in protocol.DIRECTIONS and (now - self._gd_local_aim_ts) > 0.15:
                self._gd_local_aim_dir = srv_aim
            is_ko_gd = bool(me_after.get("knocked_out", False))
            cur_hp = 0.0 if is_ko_gd else float(me_after.get("hp", 100.0))
            if not initial and self._gd_last_local_hp is not None:
                dmg = self._gd_last_local_hp - cur_hp
                if dmg >= 0.5:
                    if not is_ko_gd:
                        self._trigger_gd_hit_flash(dmg, now)
                    if (now - self._gd_last_hurt_sfx_at) >= LOCAL_HURT_SFX_MIN_INTERVAL_SEC:
                        self.sfx.play("player_hurt")
                        self._gd_last_hurt_sfx_at = now
            if is_ko_gd:
                self._clear_gd_damage_indicators()
            self._gd_last_local_hp = cur_hp

        dev_stats_pkt = pkt.get("dev_stats")
        if isinstance(dev_stats_pkt, dict):
            self.gd_dev_stats = dict(dev_stats_pkt)

        gd_pkt = pkt.get("gd")
        if self.gamemode == protocol.MODE_GROUND and isinstance(gd_pkt, dict):
            self._apply_gd_state(gd_pkt, now, initial=initial, events=pkt.get("events"))

        spawned_this_tick: set[tuple[int, int]] = set()
        collected_this_tick: set[tuple[int, int]] = set()
        played_wave_sfx = False

        for ev in pkt.get("events", []) or ():
            if not isinstance(ev, dict):
                continue
            kind = ev.get("kind")
            ex, ey = ev.get("x"), ev.get("y")
            if kind == "TILE_PAINTED" and isinstance(ex, int) and isinstance(ey, int):
                slot = ev.get("slot")
                if slot is None:
                    slot = pid_to_slot.get(ev.get("player_id"), 0)
                is_lot = int(slot)
                self.painted[(ex, ey)] = is_lot
                self._painted_dirty_queue[(ex, ey)] = is_lot
                self._mm_dirty = True
            elif kind == "FRUIT_SPAWNED" and isinstance(ex, int) and isinstance(ey, int):
                coord = (ex, ey)
                self.fruit_spawn_anims[coord] = now
                spawned_this_tick.add(coord)
                if not initial and not played_wave_sfx:
                    self.sfx.play("wave_spawn")
                    played_wave_sfx = True
            elif kind == "FRUIT_COLLECTED" and isinstance(ex, int) and isinstance(ey, int):
                coord = (ex, ey)
                if coord not in collected_this_tick:
                    slot = ev.get("slot")
                    if slot is None:
                        slot = pid_to_slot.get(ev.get("player_id"))
                    ring_rgb = slot_info(int(slot))["rgb"] if isinstance(slot, int) else protocol.FRUIT_RGB
                    self.fruit_collect_anims.append((ex, ey, now, ring_rgb))
                    collected_this_tick.add(coord)
                    if not initial:
                        is_mine = my_slot is None or slot == my_slot
                        self.sfx.play("fruit", volume_scale=1.0 if is_mine else 0.35)
            elif kind == "PLAYER_ESCAPED" and not initial:
                if ev.get("player_id") == self.local_player_id or (my_slot is not None and ev.get("slot") == my_slot):
                    self.sfx.play("escaped")
            elif kind == "LASER_FIRED":
                is_mine = ev.get("player_id") == self.local_player_id
                is_opt_dup = (not initial) and is_mine and (
                    (now - self._last_opt_laser_at) <= 0.30 or self._gd_pending_local_shots > 0
                )
                x0, y0 = ev.get("x0"), ev.get("y0")
                x1, y1 = ev.get("x1"), ev.get("y1")
                if not is_opt_dup and all(isinstance(v, int) for v in (x0, y0, x1, y1)):
                    self.gd_lasers.append((int(x0), int(y0), int(x1), int(y1), now, bool(ev.get("hit"))))
                if not initial:
                    if is_opt_dup:
                        if self._gd_pending_local_shots > 0:
                            self._gd_pending_local_shots -= 1
                    else:
                        self.sfx.play("laser", volume_scale=1.0 if is_mine else 0.40)
            elif kind == "POI_CAPTURED":
                if not initial:
                    if str(ev.get("owner", "")).upper() == "ENEMY":
                        self.sfx.play("poi_capture_enemy")
                    else:
                        self.sfx.play("poi_capture_ally")
            elif kind == "ALLY_HIT_POI" and not initial:
                self.sfx.play("ally_hit_poi")
            elif kind == "ENEMY_HIT_POI" and not initial:
                self.sfx.play("enemy_hit_poi")
            elif kind == "STRAY_BATCH_SPAWN" and not initial:
                self.sfx.play("stray_spawn")
            elif kind == "ASSASSIN_SPAWNED" and not initial:
                if self.local_player_id is not None and ev.get("target_player_id") == self.local_player_id:
                    self.sfx.play("assassin_spawn")
            elif kind == "RED_COIN_COLLECTED" and not initial:
                is_mine = ev.get("player_id") == self.local_player_id
                self.sfx.play("coin", volume_scale=1.0 if is_mine else 0.40)
            elif kind == "ALLY_BOUGHT" and not initial:
                is_mine = ev.get("player_id") == self.local_player_id
                self.sfx.play("coin", volume_scale=1.0 if is_mine else 0.40)
            elif kind == "MEDKIT_USED" and not initial:
                is_mine = ev.get("player_id") == self.local_player_id
                self.sfx.play("medkit", volume_scale=1.0 if is_mine else 0.45)
            elif kind == "PLAYER_KO" and not initial:
                self.sfx.play("ko")
            elif kind == "PLAYER_REVIVED" and not initial:
                self.sfx.play("revive")

        if self.gamemode == protocol.MODE_TILES:
            for p in self.game_players:
                px, py = p.get("x"), p.get("y")
                if isinstance(px, int) and isinstance(py, int) and (px, py) not in self.painted:
                    if 0 <= py < self.grid_size and 0 <= px < self.grid_size:
                        is_lot = int(p.get("slot", 0))
                        self.painted[(px, py)] = is_lot
                        self._painted_dirty_queue[(px, py)] = is_lot
                        self._mm_dirty = True

        if not initial:
            new_coords = {(int(f["x"]), int(f["y"])) for f in self.fruits if "x" in f and "y" in f}
            for coord in new_coords - prev_fruit_coords - spawned_this_tick:
                self.fruit_spawn_anims[coord] = now
            for coord in prev_fruit_coords - new_coords - collected_this_tick:
                self.fruit_collect_anims.append((coord[0], coord[1], now, protocol.FRUIT_RGB))
            if (
                self.gamemode in (protocol.MODE_GROUND, protocol.MODE_TILES)
                and now >= self._countdown_end_at
                and (now - self._tl_last_snap_at) >= TIMELAPSE_SNAPSHOT_INTERVAL_SEC
            ):
                snap_t = (self.elapsed_ms / 1000.0) if self.elapsed_ms > 0 else max(0.0, now - self._tl_match_start_at)
                self._record_timelapse_snapshot(snap_t, now, is_flood=False)

    def _gd_unit_render_pos(self, m: dict[str, Any], now: float) -> tuple[float, float]:
        dur = float(m.get("dur", 0.0))
        if dur <= 1e-6:
            return (float(m["to_x"]), float(m["to_y"]))
        u = max(0.0, min(1.0, (now - float(m["start_at"])) / dur))
        ease = 1.0 - (1.0 - u) ** 4
        return (
            float(m["from_x"]) + (float(m["to_x"]) - float(m["from_x"])) * ease,
            float(m["from_y"]) + (float(m["to_y"]) - float(m["from_y"])) * ease,
        )

    def _spawn_gd_tile_rips(
        self,
        removed: list[tuple[int, int]],
        team: str,
        remaining_tiles: set[tuple[int, int]],
        now: float,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        if not removed:
            return
        rem_set = set(removed)
        neutralized_poi_ids = {
            int(ev["poi_id"])
            for ev in (events or ())
            if isinstance(ev, dict)
            and ev.get("kind") == "POI_NEUTRALIZED"
            and str(ev.get("prev_owner", "")).upper() == team
            and "poi_id" in ev
        }
        team_poi_tiles: set[tuple[int, int]] = set()
        for poi in self.gd_pois:
            if not isinstance(poi, dict):
                continue
            poi_owner = str(poi.get("owner", "")).upper()
            poi_id = int(poi.get("id", -1)) if "id" in poi else -1
            if poi_owner != team and poi_id not in neutralized_poi_ids:
                continue
            gx_p, gy_p = int(poi.get("x", -100)), int(poi.get("y", -100))
            rad_p = max(0, int(poi["radius"])) if "radius" in poi else (max(0, int(poi["span"]) // 2) if "span" in poi else (2 if poi.get("is_center") else 1))
            for dy_p in range(-rad_p, rad_p + 1):
                for dx_p in range(-rad_p, rad_p + 1):
                    team_poi_tiles.add((gx_p + dx_p, gy_p + dy_p))

        seeds = [
            pos
            for pos in rem_set
            if any(
                (pos[0] + dx, pos[1] + dy) in remaining_tiles or (pos[0] + dx, pos[1] + dy) in team_poi_tiles
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            )
        ]
        if not seeds:
            hit_pt: tuple[int, int] | None = None
            for ev in reversed(events or ()):
                if isinstance(ev, dict) and ev.get("kind") == "LASER_FIRED" and isinstance(ev.get("x1"), int) and isinstance(ev.get("y1"), int):
                    hit_pt = (int(ev["x1"]), int(ev["y1"]))
                    break
            if hit_pt is not None:
                min_d = min(abs(p[0] - hit_pt[0]) + abs(p[1] - hit_pt[1]) for p in rem_set)
                seeds = [p for p in rem_set if abs(p[0] - hit_pt[0]) + abs(p[1] - hit_pt[1]) == min_d]
            else:
                seeds = [removed[0]]

        dist_map: dict[tuple[int, int], int] = {s: 0 for s in seeds}
        q = list(seeds)
        qi = 0
        while qi < len(q):
            cx_t, cy_t = q[qi]
            qi += 1
            cd = dist_map[(cx_t, cy_t)]
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (cx_t + dx, cy_t + dy)
                if nb in rem_set and nb not in dist_map:
                    dist_map[nb] = cd + 1
                    q.append(nb)

        # Cover any disconnected removed islands starting from hop 0
        if len(dist_map) < len(rem_set):
            for pos in sorted(rem_set):
                if pos in dist_map:
                    continue
                dist_map[pos] = 0
                q = [pos]
                qi = 0
                while qi < len(q):
                    cx_t, cy_t = q[qi]
                    qi += 1
                    cd = dist_map[(cx_t, cy_t)]
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nb = (cx_t + dx, cy_t + dy)
                        if nb in rem_set and nb not in dist_map:
                            dist_map[nb] = cd + 1
                            q.append(nb)

        # Prune expired chips first, keep nearest break-point tiles up to 96
        existing = [r for r in self._gd_tile_rips if now < float(r["start_at"]) + float(r["dur"])]
        salt = 0x517CC1B7 if team == "ALLY" else 0x9E3779B9
        ordered_pts = sorted(rem_set, key=lambda p: (dist_map[p], p[0], p[1]))[:96]
        new_rips: list[dict[str, Any]] = []
        for tx, ty in ordered_pts:
            d = dist_map[(tx, ty)]
            delay = min(0.42, d * 0.022)
            h = ((tx * 73856093) ^ (ty * 19349663) ^ salt) & 0xFFFFFFFF
            u1 = (h & 0xFF) / 255.0
            u2 = ((h >> 8) & 0xFF) / 255.0
            u3 = ((h >> 16) & 0xFF) / 255.0
            new_rips.append(
                {
                    "x": tx,
                    "y": ty,
                    "team": team,
                    "dist": d,
                    "start_at": now + delay,
                    "dur": 0.42,
                    "vx": -22.0 + 44.0 * u1,
                    "vy": -60.0 + 25.0 * u2,
                    "spin": -220.0 + 440.0 * u3,
                }
            )
        keep_old = max(0, 96 - len(new_rips))
        self._gd_tile_rips = (existing[-keep_old:] if keep_old > 0 else []) + new_rips

    def _apply_gd_state(
        self,
        gd: dict[str, Any],
        now: float,
        initial: bool = False,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        new_pois = gd.get("pois")
        if isinstance(new_pois, list) and new_pois:
            self.gd_pois = new_pois
            self._mm_dirty = True

        readded_pts: set[tuple[int, int]] = set()
        for item in gd.get("ally_added", []) or ():
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pos = (int(item[0]), int(item[1]))
                readded_pts.add(pos)
                self._optimistic_ally_tiles.pop(pos, None)
                if pos not in self.gd_ally_tiles:
                    self.gd_ally_tiles.add(pos)
                    self._gd_ally_dirty_add.add(pos)
                    self._mm_dirty = True
        ally_removed_pts: list[tuple[int, int]] = []
        for item in gd.get("ally_removed", []) or ():
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pos = (int(item[0]), int(item[1]))
                if pos in self.gd_ally_tiles:
                    self.gd_ally_tiles.discard(pos)
                    self._gd_ally_dirty_rem.add(pos)
                    ally_removed_pts.append(pos)
                    self._mm_dirty = True

        for item in gd.get("enemy_added", []) or ():
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pos = (int(item[0]), int(item[1]))
                readded_pts.add(pos)
                is_new = pos not in self.gd_enemy_tiles
                self.gd_enemy_tiles.add(pos)
                if is_new:
                    self._mm_dirty = True
                if not initial and is_new:
                    self._gd_tile_grow[pos] = now
        if readded_pts and self._gd_tile_rips:
            self._gd_tile_rips = [
                r for r in self._gd_tile_rips
                if not (now < float(r["start_at"]) and (int(r["x"]), int(r["y"])) in readded_pts)
            ]
        if ally_removed_pts and not initial:
            self._spawn_gd_tile_rips(ally_removed_pts, "ALLY", self.gd_ally_tiles, now, events=events)
        enemy_removed_pts: list[tuple[int, int]] = []
        for item in gd.get("enemy_removed", []) or ():
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pos = (int(item[0]), int(item[1]))
                self._gd_tile_grow.pop(pos, None)
                if pos in self.gd_enemy_tiles:
                    self.gd_enemy_tiles.discard(pos)
                    enemy_removed_pts.append(pos)
                    self._mm_dirty = True
        if enemy_removed_pts and not initial:
            self._spawn_gd_tile_rips(enemy_removed_pts, "ENEMY", self.gd_enemy_tiles, now, events=events)

        if isinstance(gd.get("pulses"), list):
            resolved_pulses: list[list[Any]] = []
            for p in gd["pulses"]:
                if not isinstance(p, (list, tuple)) or len(p) < 2:
                    continue
                pid = int(p[0])
                prog = float(p[1])
                if len(p) >= 3 and isinstance(p[2], (list, tuple)) and len(p[2]) >= 2:
                    coords = list(p[2])
                    self._gd_pulse_paths[pid] = coords
                    resolved_pulses.append([pid, prog, coords])
                else:
                    cached_coords = self._gd_pulse_paths.get(pid)
                    if cached_coords is not None:
                        resolved_pulses.append([pid, prog, cached_coords])

            new_pids = {int(p[0]) for p in resolved_pulses}
            speed_tps = protocol.GD_PULSE_SPEED_BY_DIFF.get(self.gd_difficulty, 4.0)
            if not initial and self.gd_pulses:
                dt_prev = max(0.0, now - self._gd_pulses_updated_at)
                for old_p in self.gd_pulses:
                    if not isinstance(old_p, (list, tuple)) or len(old_p) < 3:
                        continue
                    old_pid = int(old_p[0])
                    if old_pid in new_pids:
                        continue
                    coords = old_p[2]
                    if not isinstance(coords, (list, tuple)):
                        continue
                    num_pts = len(coords) // 2
                    if num_pts >= 2:
                        head0 = min(float(num_pts - 1), float(old_p[1]) * (num_pts - 1) + dt_prev * speed_tps)
                        self._gd_fading_pulses.append(
                            {
                                "pid": old_pid,
                                "head0": head0,
                                "start_at": now,
                                "coords": list(coords),
                            }
                        )
            if self._gd_fading_pulses:
                self._gd_fading_pulses = [
                    fp
                    for fp in self._gd_fading_pulses
                    if float(fp["head0"]) + max(0.0, now - float(fp["start_at"])) * speed_tps
                    <= (len(fp["coords"]) // 2 - 1) + 3.05
                ][-64:]
            self.gd_pulses = resolved_pulses
            self._gd_pulses_updated_at = now
            live_path_pids = new_pids | {int(fp["pid"]) for fp in self._gd_fading_pulses if "pid" in fp}
            for stale_pid in [pid for pid in self._gd_pulse_paths if pid not in live_path_pids]:
                self._gd_pulse_paths.pop(stale_pid, None)

        units = gd.get("units")
        if isinstance(units, list):
            self.gd_units = units
            alive_uids: set[int] = set()
            for u in units:
                if not isinstance(u, (list, tuple)) or len(u) < 5:
                    continue
                uid = int(u[0])
                team_int = int(u[1])
                lvl = int(u[2])
                nx = float(u[3])
                ny = float(u[4])
                spd = float(u[7]) if len(u) >= 8 else 1.0
                ukind = int(u[8]) if len(u) >= 9 else protocol.GD_UNIT_KIND_NORMAL
                alive_uids.add(uid)
                if uid not in self._gd_unit_spawn_at:
                    self._gd_unit_spawn_at[uid] = now
                motion = self._gd_unit_motion.get(uid)
                if motion is None:
                    self._gd_unit_motion[uid] = {
                        "from_x": nx,
                        "from_y": ny,
                        "to_x": nx,
                        "to_y": ny,
                        "start_at": now,
                        "dur": 0.0,
                        "team": team_int,
                        "level": lvl,
                        "speed": spd,
                        "kind": ukind,
                    }
                else:
                    motion["team"] = team_int
                    motion["level"] = lvl
                    motion["speed"] = spd
                    motion["kind"] = ukind
                    if nx != motion["to_x"] or ny != motion["to_y"]:
                        rx, ry = self._gd_unit_render_pos(motion, now)
                        motion["from_x"] = rx
                        motion["from_y"] = ry
                        motion["to_x"] = nx
                        motion["to_y"] = ny
                        motion["start_at"] = now
                        motion["dur"] = min(0.30, max(0.10, 0.85 / max(0.5, spd)))

            for stale in [k for k in self._gd_unit_motion if k not in alive_uids]:
                m = self._gd_unit_motion.pop(stale)
                self._gd_unit_spawn_at.pop(stale, None)
                if not initial:
                    rx, ry = self._gd_unit_render_pos(m, now)
                    self._gd_unit_deaths.append(
                        {
                            "x": rx,
                            "y": ry,
                            "team": int(m["team"]),
                            "level": int(m["level"]),
                            "kind": int(m.get("kind", protocol.GD_UNIT_KIND_NORMAL)),
                            "start_at": now,
                            "dur": gd_gfx.GD_UNIT_DEATH_SEC,
                        }
                    )
            if len(self._gd_unit_deaths) > 60:
                self._gd_unit_deaths = self._gd_unit_deaths[-60:]
            for stale in [k for k in self._gd_unit_spawn_at if k not in alive_uids]:
                self._gd_unit_spawn_at.pop(stale, None)

        if isinstance(gd.get("red_coins"), list):
            self.gd_red_coins = gd["red_coins"]
        if isinstance(gd.get("heal_bubbles"), list):
            self.gd_heal_bubbles = gd["heal_bubbles"]

    def _local_game_player(self) -> dict[str, Any] | None:
        if not self.local_player_id:
            return None
        for p in self.game_players:
            if p.get("player_id") == self.local_player_id:
                return p
        return None

    # ------------------------------------------------------------------
    # Settings, Keybinds & Camera Controls
    # ------------------------------------------------------------------

    def _action_key_code(self, action: str) -> int | None:
        name = self.user_settings["controls"].get(action)
        if not isinstance(name, str):
            return None
        return settings_store.key_name_to_pygame_code(name)

    def _move_key_map(self) -> dict[int, str]:
        mapping: dict[int, str] = {}
        for action, direction in (
            ("move_up", "UP"),
            ("move_down", "DOWN"),
            ("move_left", "LEFT"),
            ("move_right", "RIGHT"),
        ):
            code = self._action_key_code(action)
            if code is not None:
                mapping[code] = direction
        if self.gamemode != protocol.MODE_GROUND:
            for k_arrow, direction in ARROW_TO_DIRECTION.items():
                if k_arrow not in mapping:
                    mapping[k_arrow] = direction
        return mapping

    def _aim_mode(self) -> str:
        return str(self.user_settings["controls"].get("aim_mode", "mouse_and_arrows"))

    def _sync_camera_from_settings(self, reset_live: bool = False) -> None:
        cam_cfg = self.user_settings["camera"]
        max_z = float(cam_cfg.get("max_zoom", 4.0))
        def_z = max(1.0, min(max_z, float(cam_cfg.get("default_zoom", 1.0))))
        cfg_mode = str(cam_cfg.get("mode", "lock_player"))
        if reset_live:
            self._cam_mode = cfg_mode
            self._cam_zoom = def_z if cfg_mode == "lock_player" else 1.0
            self._cam_saved_zoom = def_z
            self._cam_initialized = False
            self._cam_last_ts = None
            self._last_cam_transform = (0, 0, 0, 1.0)
            self._last_minimap_rect = pygame.Rect(0, 0, 0, 0)
            return
        prev_mode = self._cam_mode
        self._cam_mode = cfg_mode
        if cfg_mode == "full_maze":
            self._cam_zoom = 1.0
        else:
            if prev_mode == "full_maze":
                self._cam_zoom = max(1.0, min(max_z, max(self._cam_saved_zoom, def_z)))
            else:
                self._cam_zoom = max(1.0, min(max_z, self._cam_zoom))
                if self._cam_zoom <= 1.001 and def_z > 1.0:
                    self._cam_zoom = def_z
            self._cam_saved_zoom = self._cam_zoom

    def _open_settings(self) -> None:
        self._clear_held_inputs()
        self._settings_draft = copy.deepcopy(self.user_settings)
        self._settings_rebind_action = None
        self._settings_dragging_slider = None
        self._settings_open = True

    def _begin_rebind(self, action: str) -> None:
        self._clear_held_inputs()
        self._settings_rebind_action = action

    def _close_settings(self, apply_changes: bool = False) -> None:
        if apply_changes:
            self.user_settings = settings_store.sanitize_settings(self._settings_draft)
            settings_store.save_settings(self.user_settings, self._settings_path)
            self.sfx.apply_audio_settings(self.user_settings["audio"])
            self._font_scale_pct = int(self.user_settings["display"]["font_scale"])
            self._sync_camera_from_settings(reset_live=False)
        else:
            self.sfx.apply_audio_settings(self.user_settings["audio"])
        self._settings_open = False
        self._settings_rebind_action = None
        self._clear_held_inputs()

    def _reset_all_settings(self) -> None:
        self._settings_draft = settings_store.default_settings()
        self.sfx.apply_audio_settings(self._settings_draft["audio"])
        self._settings_rebind_action = None

    def _toggle_camera_mode(self) -> None:
        self._gd_tutorial_restoring = False
        cam_cfg = self.user_settings["camera"]
        max_z = float(cam_cfg.get("max_zoom", 4.0))
        def_z = max(1.0, min(max_z, float(cam_cfg.get("default_zoom", 1.0))))
        if self._cam_mode == "lock_player":
            self._cam_saved_zoom = max(1.0, self._cam_zoom)
            self._cam_mode = "full_maze"
            self._cam_zoom = 1.0
            self._show_toast("CAMERA: FULL MAZE (FIXED)", 1.6)
        else:
            self._cam_mode = "lock_player"
            self._cam_zoom = max(1.0, min(max_z, max(self._cam_saved_zoom, def_z)))
            self._cam_initialized = False
            self._show_toast(f"CAMERA: LOCK ON PLAYER ({self._cam_zoom:.2f}x)", 1.6)

    def _adjust_camera_zoom(self, delta_steps: float) -> None:
        if self.screen != "GAME" or self._settings_open:
            return
        self._gd_tutorial_restoring = False
        if self._cam_mode != "lock_player":
            self._cam_zoom = 1.0
            return
        cam_cfg = self.user_settings["camera"]
        step = max(0.05, min(0.35, float(cam_cfg.get("scroll_step_pct", 25)) / 100.0))
        max_z = float(cam_cfg.get("max_zoom", 4.0))
        self._cam_zoom = max(1.0, min(max_z, round(self._cam_zoom + float(delta_steps) * step, 3)))
        self._cam_saved_zoom = self._cam_zoom

    def _reset_camera_zoom(self) -> None:
        if self.screen != "GAME" or self._settings_open:
            return
        self._gd_tutorial_restoring = False
        self._cam_zoom = 1.0
        self._cam_saved_zoom = 1.0

    # ------------------------------------------------------------------
    # Ground Defense Guided Camera-Zoom Tutorial
    # ------------------------------------------------------------------

    def _clear_gd_tutorial_lock(self) -> None:
        self._gd_tutorial_locked_slide_id = None
        self._gd_tutorial_locked_target = None
        self._gd_tutorial_locked_unit_id = None

    def _start_gd_tutorial(self, now: float | None = None) -> None:
        if self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        self._clear_held_inputs()
        ts = self._last_frame_now if (now is None and self._last_frame_now > 0.0) else (time.monotonic() if now is None else float(now))
        self._gd_tutorial_active = True
        self._gd_tutorial_restoring = False
        self._gd_tutorial_slide_idx = 0
        self._gd_tutorial_slide_started_at = ts
        self._gd_tutorial_cam_initialized = False
        self._clear_gd_tutorial_lock()

    def _close_gd_tutorial(self, restore_smooth: bool = True) -> None:
        was_active = self._gd_tutorial_active
        self._gd_tutorial_active = False
        self._clear_gd_tutorial_lock()
        self._last_gd_tutorial_card_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_spotlight_rect = pygame.Rect(0, 0, 0, 0)
        self._last_gd_tutorial_backdrop_alpha = 0
        if was_active and restore_smooth and self._gd_tutorial_cam_initialized:
            self._gd_tutorial_restoring = True
        else:
            self._gd_tutorial_restoring = False
            self._gd_tutorial_cam_initialized = False

    def _skip_gd_tutorial(self) -> None:
        """Temporary skip for this match only; preserves display.show_gd_tutorial in settings."""
        self._close_gd_tutorial(restore_smooth=True)

    def _complete_gd_tutorial(self) -> None:
        """Mark tutorial completed and persist show_gd_tutorial=False so future matches skip auto-start."""
        self._close_gd_tutorial(restore_smooth=True)
        disp = self.user_settings.setdefault("display", {})
        disp["show_gd_tutorial"] = False
        self._settings_draft.setdefault("display", {})["show_gd_tutorial"] = False
        settings_store.save_settings(self.user_settings, self._settings_path)

    def _gd_tutorial_next(self, now: float | None = None) -> None:
        if not self._gd_tutorial_active:
            return
        ts = self._last_frame_now if (now is None and self._last_frame_now > 0.0) else (time.monotonic() if now is None else float(now))
        if self._gd_tutorial_slide_idx + 1 >= len(GD_TUTORIAL_SLIDES):
            self._complete_gd_tutorial()
        else:
            self._gd_tutorial_slide_idx += 1
            self._gd_tutorial_slide_started_at = ts
            self._clear_gd_tutorial_lock()

    def _gd_tutorial_prev(self, now: float | None = None) -> None:
        if not self._gd_tutorial_active or self._gd_tutorial_slide_idx <= 0:
            return
        ts = self._last_frame_now if (now is None and self._last_frame_now > 0.0) else (time.monotonic() if now is None else float(now))
        self._gd_tutorial_slide_idx -= 1
        self._gd_tutorial_slide_started_at = ts
        self._clear_gd_tutorial_lock()

    def _tick_gd_tutorial(self, now: float) -> None:
        if self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        if (
            self._countdown_end_at > 0.0
            and now >= self._countdown_end_at
            and not self._gd_tutorial_auto_ran_match
        ):
            self._gd_tutorial_auto_ran_match = True
            if bool(self.user_settings.get("display", {}).get("show_gd_tutorial", True)):
                self._start_gd_tutorial(now)
        if self._gd_tutorial_active:
            slide = GD_TUTORIAL_SLIDES[max(0, min(len(GD_TUTORIAL_SLIDES) - 1, self._gd_tutorial_slide_idx))]
            dur = float(slide.get("duration_sec", GD_TUTORIAL_SLIDE_DURATION_SEC))
            if (now - self._gd_tutorial_slide_started_at) >= dur:
                self._gd_tutorial_next(now)

    def _resolve_gd_tutorial_target(
        self,
        slide: dict[str, Any],
        n: int,
        me: dict[str, Any] | None,
        now: float,
    ) -> tuple[float, float, float]:
        sid = str(slide.get("id", ""))
        target_zoom = float(slide.get("zoom", 1.1))
        if self._gd_tutorial_locked_slide_id != sid:
            self._gd_tutorial_locked_slide_id = sid
            self._gd_tutorial_locked_target = None
            self._gd_tutorial_locked_unit_id = None

        if sid in ("your-base", "enemy-bases", "territory") and self._gd_tutorial_locked_target is not None:
            return (self._gd_tutorial_locked_target[0], self._gd_tutorial_locked_target[1], target_zoom)

        if me is not None:
            px, py = self._predicted_local_pos(me, now)
            ref_x, ref_y = float(px) + 0.5, float(py) + 0.5
        else:
            ref_x, ref_y = n / 2.0, n / 2.0

        def _nearest_poi(owner_name: str) -> tuple[float, float] | None:
            best: tuple[float, float] | None = None
            best_d2 = float("inf")
            for p in self.gd_pois:
                if not isinstance(p, dict):
                    continue
                if str(p.get("owner", "")).upper() != owner_name:
                    continue
                gx = float(p.get("x", 0)) + 0.5
                gy = float(p.get("y", 0)) + 0.5
                d2 = (gx - ref_x) ** 2 + (gy - ref_y) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best = (gx, gy)
            return best

        def _unit_pos(u: list[Any] | tuple[Any, ...]) -> tuple[float, float]:
            uid = int(u[0])
            motion = self._gd_unit_motion.get(uid)
            if motion is not None:
                rx, ry = self._gd_unit_render_pos(motion, now)
            else:
                rx, ry = float(u[3]), float(u[4])
            return (rx + 0.5, ry + 0.5)

        if sid == "your-base":
            ally_p = _nearest_poi("ALLY")
            tx, ty = ally_p if ally_p is not None else (ref_x, ref_y)
            self._gd_tutorial_locked_target = (tx, ty)
            return (tx, ty, target_zoom)

        if sid == "enemy-bases":
            enemy_p = _nearest_poi("ENEMY")
            if enemy_p is None:
                enemy_p = _nearest_poi("NEUTRAL")
            tx, ty = enemy_p if enemy_p is not None else (n / 2.0, n / 2.0)
            self._gd_tutorial_locked_target = (tx, ty)
            return (tx, ty, target_zoom)

        if sid == "enemy-units":
            if self._gd_tutorial_locked_unit_id is not None:
                for u in self.gd_units:
                    if isinstance(u, (list, tuple)) and len(u) >= 5 and int(u[1]) != 0 and int(u[0]) == self._gd_tutorial_locked_unit_id:
                        ux, uy = _unit_pos(u)
                        self._gd_tutorial_locked_target = (ux, uy)
                        return (ux, uy, target_zoom)
                self._gd_tutorial_locked_unit_id = None

            best_assassin: tuple[int, float, float] | None = None
            best_assassin_d2 = float("inf")
            best_enemy: tuple[int, float, float] | None = None
            best_enemy_d2 = float("inf")
            for u in self.gd_units:
                if not isinstance(u, (list, tuple)) or len(u) < 5:
                    continue
                uid, team_int = int(u[0]), int(u[1])
                if team_int == 0:
                    continue
                ux, uy = _unit_pos(u)
                d2 = (ux - ref_x) ** 2 + (uy - ref_y) ** 2
                ukind = int(u[8]) if len(u) >= 9 else protocol.GD_UNIT_KIND_NORMAL
                if ukind == protocol.GD_UNIT_KIND_ASSASSIN and d2 < best_assassin_d2:
                    best_assassin_d2 = d2
                    best_assassin = (uid, ux, uy)
                if d2 < best_enemy_d2:
                    best_enemy_d2 = d2
                    best_enemy = (uid, ux, uy)
            chosen_u = best_assassin or best_enemy
            if chosen_u is not None:
                self._gd_tutorial_locked_unit_id = chosen_u[0]
                self._gd_tutorial_locked_target = (chosen_u[1], chosen_u[2])
                return (chosen_u[1], chosen_u[2], target_zoom)
            if self._gd_tutorial_locked_target is not None:
                return (self._gd_tutorial_locked_target[0], self._gd_tutorial_locked_target[1], target_zoom)
            fallback = _nearest_poi("ENEMY")
            tx, ty = fallback if fallback is not None else (n / 2.0, n / 2.0)
            self._gd_tutorial_locked_target = (tx, ty)
            return (tx, ty, target_zoom)

        if sid == "territory":
            # 1. Direct touching blue/green frontier tile if one exists
            if self.gd_ally_tiles and self.gd_enemy_tiles:
                best_f: tuple[float, float] | None = None
                best_d2 = float("inf")
                for ax, ay in self.gd_ally_tiles:
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        if (ax + dx, ay + dy) in self.gd_enemy_tiles:
                            fx = ax + 0.5 + dx * 0.5
                            fy = ay + 0.5 + dy * 0.5
                            d2 = (fx - ref_x) ** 2 + (fy - ref_y) ** 2
                            if d2 < best_d2:
                                best_d2 = d2
                                best_f = (fx, fy)
                if best_f is not None:
                    self._gd_tutorial_locked_target = best_f
                    return (best_f[0], best_f[1], target_zoom)

            # 2. Ally blue tile on the ring right outside the player's nearest Ally POI (max(|dx|,|dy|) == 2)
            enemy_anchor = _nearest_poi("ENEMY") or (n / 2.0, n / 2.0)
            ally_p = _nearest_poi("ALLY")
            if self.gd_ally_tiles and ally_p is not None:
                apx, apy = int(ally_p[0]), int(ally_p[1])
                ring_tiles = [
                    (ax, ay)
                    for ax, ay in self.gd_ally_tiles
                    if max(abs(ax - apx), abs(ay - apy)) == 2
                ]
                if ring_tiles:
                    chosen_t = min(
                        ring_tiles,
                        key=lambda t: (t[0] + 0.5 - enemy_anchor[0]) ** 2 + (t[1] + 0.5 - enemy_anchor[1]) ** 2,
                    )
                    tx, ty = chosen_t[0] + 0.5, chosen_t[1] + 0.5
                    self._gd_tutorial_locked_target = (tx, ty)
                    return (tx, ty, target_zoom)

            # 3. Any real Ally blue tile (closest toward enemy), else any Enemy green tile — never empty black space
            if self.gd_ally_tiles:
                chosen_a = min(
                    self.gd_ally_tiles,
                    key=lambda t: (t[0] + 0.5 - enemy_anchor[0]) ** 2 + (t[1] + 0.5 - enemy_anchor[1]) ** 2,
                )
                tx, ty = chosen_a[0] + 0.5, chosen_a[1] + 0.5
                self._gd_tutorial_locked_target = (tx, ty)
                return (tx, ty, target_zoom)
            if self.gd_enemy_tiles:
                chosen_e = min(
                    self.gd_enemy_tiles,
                    key=lambda t: (t[0] + 0.5 - ref_x) ** 2 + (t[1] + 0.5 - ref_y) ** 2,
                )
                tx, ty = chosen_e[0] + 0.5, chosen_e[1] + 0.5
                self._gd_tutorial_locked_target = (tx, ty)
                return (tx, ty, target_zoom)

            fallback_t = ally_p or _nearest_poi("ENEMY") or (n / 2.0, n / 2.0)
            self._gd_tutorial_locked_target = fallback_t
            return (fallback_t[0], fallback_t[1], target_zoom)

        # hud-status / hud-shop / camera-good-luck: keep full arena centered cleanly
        return (n / 2.0, n / 2.0, target_zoom)

    def _apply_settings_slider_at(self, slider_id: str, mouse_x: int) -> None:
        rect = self._settings_slider_rects.get(slider_id)
        if rect is None or rect.width <= 0:
            return
        frac = max(0.0, min(1.0, (mouse_x - rect.left) / float(rect.width)))
        if slider_id == "master_volume":
            self._settings_draft["audio"]["master_volume"] = int(round(frac * 100.0))
            self.sfx.apply_audio_settings(self._settings_draft["audio"])
        elif slider_id == "sfx_volume":
            self._settings_draft["audio"]["sfx_volume"] = int(round(frac * 100.0))
            self.sfx.apply_audio_settings(self._settings_draft["audio"])
        elif slider_id == "default_zoom":
            max_z = min(3.0, float(self._settings_draft["camera"].get("max_zoom", 4.0)))
            val = round((1.0 + frac * (max_z - 1.0)) * 10.0) / 10.0
            self._settings_draft["camera"]["default_zoom"] = max(1.0, min(max_z, val))
        elif slider_id == "scroll_step_pct":
            self._settings_draft["camera"]["scroll_step_pct"] = int(round(5.0 + frac * 30.0))
        elif slider_id == "max_zoom":
            val = round((2.5 + frac * 2.5) * 10.0) / 10.0
            val = max(2.5, min(5.0, val))
            self._settings_draft["camera"]["max_zoom"] = val
            if float(self._settings_draft["camera"].get("default_zoom", 1.0)) > val:
                self._settings_draft["camera"]["default_zoom"] = min(3.0, val)

    def _gd_aim_from_mouse(self, pos: tuple[int, int], now: float | None = None) -> str | None:
        me = self._local_game_player()
        if me is None or me.get("knocked_out"):
            return None
        n = self.grid_size
        if n <= 0:
            return None
        ts = now if now is not None else (self._vis_pos_last_ts if self._vis_pos_last_ts is not None else time.monotonic())
        px, py = self._predicted_local_pos(me, ts)
        if not (0 <= px < n and 0 <= py < n):
            return None
        draw_bx, draw_by, scaled_px, _ = self._last_cam_transform
        if scaled_px <= 0:
            draw_bx, draw_by, scaled_px = self._last_board_rect
        if scaled_px <= 0:
            return None
        p_cx = draw_bx + (round(px * scaled_px / n) + round((px + 1) * scaled_px / n)) // 2
        p_cy = draw_by + (round(py * scaled_px / n) + round((py + 1) * scaled_px / n)) // 2
        dx = pos[0] - p_cx
        dy = pos[1] - p_cy
        if abs(dx) < 2 and abs(dy) < 2:
            return None
        return ("RIGHT" if dx >= 0 else "LEFT") if abs(dx) >= abs(dy) else ("DOWN" if dy >= 0 else "UP")

    # ------------------------------------------------------------------
    # Input & Event Processing
    # ------------------------------------------------------------------

    def _scroll_lobby_settings(self, delta_px: float) -> None:
        if self._lobby_settings_scroll_max <= 0.0:
            self._lobby_settings_scroll_y = 0.0
            return
        self._lobby_settings_scroll_y = max(
            0.0,
            min(self._lobby_settings_scroll_max, self._lobby_settings_scroll_y + float(delta_px)),
        )

    def _update_lobby_scrollbar_drag(self, mouse_y: int) -> None:
        track = self._lobby_settings_sb_track_rect
        thumb = self._lobby_settings_sb_thumb_rect
        if track.height <= thumb.height or self._lobby_settings_scroll_max <= 0.0:
            self._lobby_settings_scroll_y = 0.0
            return
        travel = float(track.height - thumb.height)
        target_top = max(track.top, min(track.bottom - thumb.height, mouse_y - self._lobby_settings_drag_offset))
        frac = (target_top - track.top) / max(1.0, travel)
        self._lobby_settings_scroll_y = max(0.0, min(self._lobby_settings_scroll_max, frac * self._lobby_settings_scroll_max))

    def _process_pygame_events(self, now: float) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
                return
            if event.type == pygame.VIDEORESIZE:
                if self._is_fullscreen:
                    continue
                new_w = max(840, int(event.w))
                new_h = max(640, int(event.h))
                try:
                    surf = pygame.display.set_mode((new_w, new_h), pygame.RESIZABLE)
                except pygame.error as exc:
                    self._log_nonfatal_fault("VIDEORESIZE", exc, now)
                    continue
                sw, sh = surf.get_size()
                self.surface = surf
                self.win_w = max(840, sw) if sw > 0 else new_w
                self.win_h = max(640, sh) if sh > 0 else new_h
                self._windowed_size = (self.win_w, self.win_h)
                self._apply_win32_hwnd_icon()
                self._invalidate_render_caches()
            elif event.type == pygame.MOUSEMOTION:
                self.mouse_pos = event.pos
                if self._settings_open:
                    if self._settings_dragging_slider:
                        self._apply_settings_slider_at(self._settings_dragging_slider, event.pos[0])
                elif self.screen == "LOBBY" and self._lobby_settings_dragging_sb:
                    self._update_lobby_scrollbar_drag(event.pos[1])
                elif self.screen == "LEADERBOARD" and self._tl_page == 1 and self._tl_dragging_scrub:
                    self._scrub_timelapse_at(event.pos[0])
                else:
                    self._handle_mouse_motion(event.pos, now)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                self.mouse_pos = event.pos
                self._handle_mouse_click(event.pos, now)
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self._handle_mouse_up(event)
            elif hasattr(pygame, "MOUSEWHEEL") and event.type == pygame.MOUSEWHEEL:
                wy = getattr(event, "y", 0)
                if wy != 0 and not self._settings_open:
                    if self.screen == "GAME":
                        self._adjust_camera_zoom(float(wy))
                    elif self.screen == "LOBBY" and self._lobby_settings_viewport_rect.collidepoint(self.mouse_pos):
                        self._scroll_lobby_settings(-float(wy) * 38.0)
            elif event.type == pygame.KEYDOWN:
                self._handle_keydown(event, now)
            elif event.type == pygame.KEYUP:
                self._handle_keyup(event)
            elif event.type in (
                getattr(pygame, "WINDOWFOCUSLOST", -1),
                getattr(pygame, "WINDOWMINIMIZED", -1),
                getattr(pygame, "WINDOWHIDDEN", -1),
                getattr(pygame, "KEYMAPCHANGED", -1),
            ):
                self._clear_held_inputs()
            elif event.type == pygame.ACTIVEEVENT and getattr(event, "gain", 1) == 0 and (
                getattr(event, "state", 0) & (pygame.APPINPUTFOCUS | pygame.APPACTIVE)
            ):
                self._clear_held_inputs()

    def _handle_mouse_motion(self, pos: tuple[int, int], now: float) -> None:
        if self._settings_open:
            if self._settings_dragging_slider:
                self._apply_settings_slider_at(self._settings_dragging_slider, pos[0])
            return
        if self.client is None or self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        if self._aim_mode() == "arrows_only":
            return
        if now < self._countdown_end_at or pos == self._gd_last_mouse_aim_pos:
            return
        self._gd_last_mouse_aim_pos = pos
        me = self._local_game_player()
        if me is None or me.get("knocked_out"):
            return
        direction = self._gd_aim_from_mouse(pos)
        if direction is None or direction == self._gd_local_aim_dir:
            return
        self._gd_local_aim_dir = direction
        self._gd_local_aim_ts = now
        me["aim_dir"] = direction
        # Refill mouse-AIM token bucket (burst 4, steady 25 Hz) so flicks are instant while helicopter spinning never floods
        if self._gd_aim_token_ts > 0.0:
            self._gd_aim_tokens = min(4.0, self._gd_aim_tokens + max(0.0, now - self._gd_aim_token_ts) * 25.0)
        self._gd_aim_token_ts = now
        if self._gd_aim_tokens >= 1.0:
            self._gd_aim_tokens -= 1.0
            try:
                self.client.send_aim(direction)
            except Exception:
                pass

    def _handle_mouse_up(self, event: pygame.event.Event) -> None:
        if getattr(event, "button", 1) == 1:
            self._lmb_shoot_held = False
            self._settings_dragging_slider = None
            self._lobby_settings_dragging_sb = False
            self._tl_dragging_scrub = False

    def _handle_keyup(self, event: pygame.event.Event) -> None:
        if event.key in self._held_move_keys:
            self._held_move_keys = [k for k in self._held_move_keys if k != event.key]
        shoot_code = self._action_key_code("shoot")
        if event.key == shoot_code or (shoot_code is None and event.key == pygame.K_SPACE):
            self._space_held = False

    def _sync_live_os_held_inputs(self) -> None:
        """Prune phantom held keys/buttons against live OS state when not under SDL dummy driver."""
        if os.environ.get("SDL_VIDEODRIVER", "").lower() == "dummy":
            return
        if not pygame.get_init():
            return
        try:
            if not pygame.key.get_focused():
                self._clear_held_inputs()
                return
        except Exception:
            return
        if self._held_move_keys or self._space_held:
            try:
                pressed = pygame.key.get_pressed()
            except Exception:
                pressed = None
            if pressed is not None:
                if self._held_move_keys:
                    self._held_move_keys = [
                        k for k in self._held_move_keys
                        if _is_key_pressed_in_snapshot(pressed, k)
                    ]
                if self._space_held:
                    shoot_code = self._action_key_code("shoot")
                    shoot_key = shoot_code if shoot_code is not None else pygame.K_SPACE
                    if not _is_key_pressed_in_snapshot(pressed, shoot_key):
                        self._space_held = False
        if self._lmb_shoot_held:
            try:
                if not pygame.mouse.get_pressed(3)[0]:
                    self._lmb_shoot_held = False
            except Exception:
                pass

    def _process_held_inputs(self, now: float) -> None:
        if self._settings_open or self.screen != "GAME" or self.client is None:
            return
        self._sync_live_os_held_inputs()
        me = self._local_game_player()
        if me is not None and (me.get("knocked_out") or me.get("escaped")):
            if self._held_move_keys or self._space_held or self._lmb_shoot_held:
                self._clear_held_inputs()
            return
        if now < self._countdown_end_at:
            return
        if self._held_move_keys:
            key_map = self._move_key_map()
            self._held_move_keys = [k for k in self._held_move_keys if k in key_map]
            if self._held_move_keys and now >= self._next_move_repeat_at:
                active_key = self._held_move_keys[-1]
                self._send_move_key(active_key, now)
                next_move = self._next_move_repeat_at + HOLD_MOVE_INTERVAL_SEC
                self._next_move_repeat_at = next_move if next_move > now else (now + HOLD_MOVE_INTERVAL_SEC)
        if self.gamemode == protocol.MODE_GROUND:
            if (self._space_held or self._lmb_shoot_held) and now >= self._next_shoot_repeat_at:
                self._send_shoot_key(now)
                next_shoot = self._next_shoot_repeat_at + HOLD_SHOOT_INTERVAL_SEC
                self._next_shoot_repeat_at = next_shoot if next_shoot > now else (now + HOLD_SHOOT_INTERVAL_SEC)

    def _handle_mouse_click(self, pos: tuple[int, int], now: float | None = None) -> None:
        if self._settings_open:
            self._settings_rebind_action = None
            for slider_id, srect in self._settings_slider_rects.items():
                if srect.inflate(10, 12).collidepoint(pos):
                    self._settings_dragging_slider = slider_id
                    self._apply_settings_slider_at(slider_id, pos[0])
                    return
            for ctrl in self.controls:
                if ctrl.rect.collidepoint(pos):
                    if not ctrl.enabled:
                        return
                    self.focused_id = ctrl.cid
                    if ctrl.kind == "button" and ctrl.on_activate is not None:
                        self.sfx.play("button")
                        ctrl.on_activate()
                    return
            return

        if self.screen == "LOBBY" and self._lobby_settings_scroll_max > 0.0:
            if self._lobby_settings_sb_thumb_rect.inflate(6, 4).collidepoint(pos):
                self._lobby_settings_dragging_sb = True
                self._lobby_settings_drag_offset = pos[1] - self._lobby_settings_sb_thumb_rect.y
                return
            if self._lobby_settings_sb_track_rect.inflate(6, 2).collidepoint(pos):
                self._lobby_settings_dragging_sb = True
                self._lobby_settings_drag_offset = self._lobby_settings_sb_thumb_rect.height // 2
                self._update_lobby_scrollbar_drag(pos[1])
                return

        if self.screen == "LEADERBOARD" and self._tl_page == 1 and self._tl_scrub_rect.width > 0:
            if self._tl_scrub_rect.inflate(4, 12).collidepoint(pos):
                self._tl_dragging_scrub = True
                self._tl_playing = False
                self._scrub_timelapse_at(pos[0])
                return

        if self._gd_tutorial_active and self._last_gd_tutorial_card_rect.collidepoint(pos):
            for ctrl in reversed(self.controls):
                if ctrl.cid.startswith("btn_gd_tut_") and ctrl.rect.collidepoint(pos):
                    if not ctrl.enabled:
                        return
                    self.focused_id = ctrl.cid
                    if ctrl.kind == "button" and ctrl.on_activate is not None:
                        self.sfx.play("button")
                        ctrl.on_activate()
                    return
            return

        for ctrl in reversed(self.controls):
            if ctrl.rect.collidepoint(pos):
                if not ctrl.enabled:
                    return
                self.focused_id = ctrl.cid
                if ctrl.kind == "button" and ctrl.on_activate is not None:
                    self.sfx.play("button")
                    ctrl.on_activate()
                return
        if self.screen == "GAME" and self.gamemode == protocol.MODE_GROUND:
            if self._aim_mode() == "arrows_only":
                return
            if self._dev_console_open and self._last_dev_panel_rect.collidepoint(pos):
                return
            ts = time.monotonic() if now is None else now
            if self.client is not None and ts >= self._countdown_end_at:
                me = self._local_game_player()
                if me is not None and not me.get("knocked_out"):
                    self._lmb_shoot_held = True
                    self._send_shoot_key(ts)
                    self._next_shoot_repeat_at = ts + HOLD_SHOOT_INTERVAL_SEC
            return
        # Clicking outside interactive controls clears text-input focus so DEVELOPER can be typed anywhere
        if self._is_text_input_focused():
            self.focused_id = None

    def _cycle_focus(self, backwards: bool = False) -> None:
        enabled_ctrls = [c for c in self.controls if c.enabled]
        if not enabled_ctrls:
            self.focused_id = None
            return
        ids = [c.cid for c in enabled_ctrls]
        if self.focused_id not in ids:
            self.focused_id = ids[-1 if backwards else 0]
            return
        idx = ids.index(self.focused_id)
        step = -1 if backwards else 1
        self.focused_id = ids[(idx + step) % len(ids)]

    def _handle_keydown(self, event: pygame.event.Event, now: float) -> None:
        if self._settings_open:
            if self._settings_rebind_action is not None:
                if event.key == pygame.K_ESCAPE:
                    self._settings_rebind_action = None
                    return
                key_name = settings_store.pygame_code_to_key_name(event.key)
                if key_name:
                    self._settings_draft["controls"][self._settings_rebind_action] = key_name
                    self.sfx.play("button")
                self._settings_rebind_action = None
                return
            if event.key == pygame.K_ESCAPE:
                self._close_settings(apply_changes=False)
                return
            fs_code = self._action_key_code("fullscreen")
            if event.key == fs_code:
                self._toggle_fullscreen()
                return
            return

        fs_code = self._action_key_code("fullscreen")
        if event.key == fs_code:
            self._toggle_fullscreen()
            return

        mods = event.mod
        ctrl_held = bool(mods & pygame.KMOD_CTRL)
        mod_combo = _has_blocking_modifier(event.key, mods)

        if self.screen == "GAME":
            if self.gamemode == protocol.MODE_GROUND and self._gd_tutorial_active:
                if event.key == pygame.K_ESCAPE:
                    self._skip_gd_tutorial()
                    return
                if event.key in (pygame.K_SPACE, pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_RIGHT):
                    self.sfx.play("button")
                    self._gd_tutorial_next(now)
                    return
                if event.key == pygame.K_LEFT:
                    if self._gd_tutorial_slide_idx > 0:
                        self.sfx.play("button")
                        self._gd_tutorial_prev(now)
                    return

            if event.key == pygame.K_ESCAPE:
                if now <= self._esc_confirm_until:
                    self._esc_confirm_until = 0.0
                    self._leave_room()
                else:
                    self._esc_confirm_until = now + ESC_CONFIRM_WINDOW_SEC
                    self._show_toast("Press ESC again to leave match", 1.6)
                return

            if mod_combo:
                return

            cam_code = self._action_key_code("camera_mode")
            if cam_code is not None and event.key == cam_code:
                self._toggle_camera_mode()
                return
            if event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                self._adjust_camera_zoom(1.0)
                return
            if event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                self._adjust_camera_zoom(-1.0)
                return
            if event.key in (pygame.K_0, pygame.K_KP0):
                self._reset_camera_zoom()
                return

            me = self._local_game_player()
            local_inactive = me is not None and bool(me.get("knocked_out") or me.get("escaped"))
            move_map = self._move_key_map()
            if self.gamemode == protocol.MODE_GROUND:
                if self._is_gd_dev_console_available() and event.key in (pygame.K_F3, pygame.K_BACKQUOTE):
                    self._dev_console_open = not self._dev_console_open
                    return
                shoot_code = self._action_key_code("shoot")
                med_code = self._action_key_code("medkit")
                reinf_code = self._action_key_code("reinforcement")
                if event.key in move_map:
                    if not local_inactive:
                        if event.key in self._held_move_keys:
                            self._held_move_keys.remove(event.key)
                        self._held_move_keys.append(event.key)
                        if now >= self._countdown_end_at:
                            self._send_move_key(event.key, now)
                            self._next_move_repeat_at = now + HOLD_MOVE_INITIAL_DELAY_SEC
                        else:
                            self._next_move_repeat_at = self._countdown_end_at
                elif event.key in ARROW_TO_DIRECTION:
                    if not local_inactive:
                        self._send_aim_key(event.key, now)
                elif shoot_code is not None and event.key == shoot_code:
                    if not local_inactive:
                        self._space_held = True
                        if now >= self._countdown_end_at:
                            self._send_shoot_key(now)
                            self._next_shoot_repeat_at = now + HOLD_SHOOT_INTERVAL_SEC
                        else:
                            self._next_shoot_repeat_at = self._countdown_end_at
                elif (med_code is not None and event.key == med_code) or (med_code == pygame.K_1 and event.key == pygame.K_KP1):
                    if self._can_buy_gd_medkit():
                        self.sfx.play("button")
                        self._on_click_use_medkit()
                elif (reinf_code is not None and event.key == reinf_code) or (reinf_code == pygame.K_2 and event.key == pygame.K_KP2):
                    if self._can_buy_gd_ally():
                        self.sfx.play("button")
                        self._on_click_buy_ally()
            elif event.key in move_map:
                if not local_inactive:
                    if event.key in self._held_move_keys:
                        self._held_move_keys.remove(event.key)
                    self._held_move_keys.append(event.key)
                    if now >= self._countdown_end_at:
                        self._send_move_key(event.key, now)
                        self._next_move_repeat_at = now + HOLD_MOVE_INITIAL_DELAY_SEC
                    else:
                        self._next_move_repeat_at = self._countdown_end_at
            if not ctrl_held and event.unicode:
                self._feed_secret_char(event.unicode)
            return

        if self.screen == "LEADERBOARD" and not self._settings_open:
            if self._has_timelapse() and event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_TAB):
                self.sfx.play("button")
                self._set_timelapse_page(1 if self._tl_page == 0 else 0, now)
                return
            if self._tl_page == 1 and event.key == pygame.K_SPACE:
                self.sfx.play("button")
                self._toggle_timelapse_play(now)
                return

        if event.key == pygame.K_TAB:
            self._cycle_focus(backwards=bool(mods & pygame.KMOD_SHIFT))
            return

        if event.key == pygame.K_ESCAPE:
            if self._is_text_input_focused():
                self.focused_id = None
            return

        if self.screen == "LOBBY" and ctrl_held and event.key == pygame.K_c:
            self.sfx.play("button")
            self._copy_code(self.room_code or self.local_room_code, "MAIN")
            return

        if self._is_text_input_focused():
            self._handle_text_input_key(event, ctrl_held)
            return

        # Outside active text inputs: track DEVELOPER sequence + keyboard button activation
        if not ctrl_held and event.unicode:
            self._feed_secret_char(event.unicode)

        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
            for ctrl in self.controls:
                if ctrl.cid == self.focused_id and ctrl.enabled and ctrl.kind == "button" and ctrl.on_activate:
                    self.sfx.play("button")
                    ctrl.on_activate()
                    return

    def _handle_text_input_key(self, event: pygame.event.Event, ctrl_held: bool) -> None:
        is_user = self.focused_id == "input_username"
        current = self.username_input if is_user else self.room_code_input
        max_len = 16 if is_user else 96

        if ctrl_held and event.key == pygame.K_v:
            pasted = clipboard_get()
            if is_user:
                clean = "".join(c for c in pasted if c.isprintable() and c not in "\r\n\t")
            else:
                clean = "".join(c for c in pasted if c.isprintable() and not c.isspace())
            updated = (current + clean)[:max_len]
            if is_user:
                self.username_input = updated
            else:
                self.room_code_input = updated
            self.error_text = ""
            return

        if event.key == pygame.K_BACKSPACE:
            updated = current[:-1] if not ctrl_held else ""
            if is_user:
                self.username_input = updated
            else:
                self.room_code_input = updated
            return

        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.sfx.play("button")
            if is_user and not self.room_code_input.strip():
                self._start_host_flow()
            else:
                self._start_join_flow()
            return

        ch = event.unicode
        if ch and ch.isprintable() and ch not in "\r\n\t" and not ctrl_held:
            if not is_user and ch.isspace():
                return
            if len(current) < max_len:
                if is_user:
                    self.username_input = current + ch
                else:
                    self.room_code_input = current + ch
                self.error_text = ""

    def _can_step_from(self, x0: int, y0: int, direction: str) -> bool:
        delta = protocol.DIRECTIONS.get(direction)
        bit = protocol.DIR_WALL_BITS.get(direction, 0)
        if delta is None or not (0 <= x0 < self.grid_size and 0 <= y0 < self.grid_size):
            return False
        nx, ny = x0 + delta[0], y0 + delta[1]
        if not (0 <= nx < self.grid_size and 0 <= ny < self.grid_size):
            return False
        if 0 <= y0 < len(self.walls) and 0 <= x0 < len(self.walls[y0]):
            return (self.walls[y0][x0] & bit) == 0
        return True

    def _predicted_local_pos(self, me: dict[str, Any] | None, now: float) -> tuple[int, int]:
        if me is None:
            return (0, 0)
        if (
            self._local_owned_pos is not None
            and now >= self._countdown_end_at
            and not me.get("escaped")
            and not me.get("knocked_out")
        ):
            lx, ly = self._local_owned_pos
            n = max(1, self.grid_size)
            if 0 <= lx < n and 0 <= ly < n:
                return (lx, ly)
        return (int(me.get("x", 0)), int(me.get("y", 0)))

    def _update_vis_player_positions(self, n: int, now: float) -> dict[str, tuple[float, float]]:
        if self._vis_pos_last_ts is None:
            dt = 0.0
        else:
            dt = max(0.0, min(0.1, now - self._vis_pos_last_ts))
        self._vis_pos_last_ts = now

        alpha = (1.0 - math.exp(-dt * 24.0)) if dt > 0.0 else 0.0
        active_pids: set[str] = set()
        for p in self.game_players:
            pid = str(p.get("player_id", ""))
            if not pid:
                continue
            if pid == self.local_player_id:
                tx_i, ty_i = self._predicted_local_pos(p, now)
            else:
                tx_i, ty_i = int(p.get("x", -1)), int(p.get("y", -1))
            if not (0 <= tx_i < n and 0 <= ty_i < n):
                continue
            active_pids.add(pid)
            tx, ty = float(tx_i), float(ty_i)
            cur = self._vis_player_pos.get(pid)
            if cur is None:
                self._vis_player_pos[pid] = (tx, ty)
            else:
                dx = tx - cur[0]
                dy = ty - cur[1]
                dist = math.hypot(dx, dy)
                if dist > 2.5 or dist < 0.005:
                    self._vis_player_pos[pid] = (tx, ty)
                elif alpha > 0.0:
                    nx = cur[0] + dx * alpha
                    ny = cur[1] + dy * alpha
                    if math.hypot(tx - nx, ty - ny) < 0.005:
                        self._vis_player_pos[pid] = (tx, ty)
                    else:
                        self._vis_player_pos[pid] = (nx, ny)
        for stale_pid in [k for k in self._vis_player_pos if k not in active_pids]:
            self._vis_player_pos.pop(stale_pid, None)
        return self._vis_player_pos

    def _prune_optimistic_ally_tiles(self, now: float) -> None:
        if not self._optimistic_ally_tiles:
            return
        stale = [
            pos
            for pos, ts in self._optimistic_ally_tiles.items()
            if (now - ts) >= 1.5 or pos in self.gd_ally_tiles or pos in self.gd_enemy_tiles
        ]
        for pos in stale:
            self._optimistic_ally_tiles.pop(pos, None)

    def _gd_poi_owner_at(self, tx: int, ty: int) -> str | None:
        for poi in self.gd_pois:
            if not isinstance(poi, dict):
                continue
            gx = int(poi.get("x", -100))
            gy = int(poi.get("y", -100))
            if "radius" in poi:
                rad = max(0, int(poi["radius"]))
            elif "span" in poi:
                rad = max(0, int(poi["span"]) // 2)
            else:
                rad = 2 if poi.get("is_center") else 1
            if abs(tx - gx) <= rad and abs(ty - gy) <= rad:
                return str(poi.get("owner", "NEUTRAL")).upper()
        return None

    def _try_optimistic_paint(self, nx: int, ny: int, me: dict[str, Any] | None, ts: float) -> None:
        if self.gamemode == protocol.MODE_GROUND:
            self._prune_optimistic_ally_tiles(ts)
            pos = (nx, ny)
            if pos in self.gd_ally_tiles or pos in self.gd_enemy_tiles:
                return
            if self._gd_poi_owner_at(nx, ny) is not None:
                return
            for d_name, (ddx, ddy) in protocol.DIRECTIONS.items():
                if not self._can_step_from(nx, ny, d_name):
                    continue
                adj = (nx + ddx, ny + ddy)
                if (
                    adj in self.gd_ally_tiles
                    or adj in self._optimistic_ally_tiles
                    or self._gd_poi_owner_at(adj[0], adj[1]) == "ALLY"
                ):
                    self._optimistic_ally_tiles[pos] = ts
                    self._mm_dirty = True
                    return
        elif self.gamemode == protocol.MODE_TILES and me is not None:
            pos = (nx, ny)
            my_slot = int(me.get("slot", 0))
            if pos not in self.painted or (self.takeover_tiles and self.painted.get(pos) != my_slot):
                self.painted[pos] = my_slot
                self._painted_dirty_queue[pos] = my_slot
                self._mm_dirty = True

    def _send_move_key(self, key: int, now: float | None = None) -> None:
        if self.client is None or self.screen != "GAME":
            return
        ts = time.monotonic() if now is None else now
        if ts < self._countdown_end_at:
            return
        me = self._local_game_player()
        if me and (me.get("escaped") or me.get("knocked_out")):
            return
        key_map = self._move_key_map()
        direction = key_map.get(key)
        if not direction:
            return

        if self._local_owned_pos is not None:
            lx, ly = self._local_owned_pos
        elif me is not None:
            lx, ly = int(me.get("x", 0)), int(me.get("y", 0))
            self._local_owned_pos = (lx, ly)
        else:
            self.sfx.play("move")
            self._move_seq += 1
            seq = self._move_seq
            try:
                self.client.send_move(direction, seq=seq)
            except TypeError:
                try:
                    self.client.send_move(direction)
                except Exception:
                    pass
            except Exception:
                pass
            return

        if not self._can_step_from(lx, ly, direction):
            self.sfx.play("move_fail")
            return

        dx, dy = protocol.DIRECTIONS[direction]
        nx, ny = lx + dx, ly + dy
        self._local_owned_pos = (nx, ny)
        self._last_local_move_ts = ts
        self.sfx.play("move")
        self._try_optimistic_paint(nx, ny, me, ts)

        self._move_seq += 1
        seq = self._move_seq
        self._unacked_steps.append((seq, nx, ny, ts))
        if len(self._unacked_steps) > 16:
            self._unacked_steps = self._unacked_steps[-16:]

        steps_payload = [[sx, sy] for _, sx, sy, _ in self._unacked_steps]
        if hasattr(self.client, "send_move_pos"):
            try:
                self.client.send_move_pos(nx, ny, seq, steps=steps_payload)
                return
            except Exception:
                return
        try:
            self.client.send_move(direction, seq=seq)
        except TypeError:
            try:
                self.client.send_move(direction)
            except Exception:
                pass
        except Exception:
            pass

    def _send_aim_key(self, key: int, now: float | None = None) -> None:
        if self.client is None or self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        direction = ARROW_TO_DIRECTION.get(key)
        if not direction:
            return
        ts = time.monotonic() if now is None else now
        self._gd_local_aim_dir = direction
        self._gd_local_aim_ts = ts
        me = self._local_game_player()
        if me is not None:
            me["aim_dir"] = direction
        try:
            self.client.send_aim(direction)
        except Exception:
            pass

    def _scan_local_laser_ray(
        self,
        lx: int,
        ly: int,
        aim_dir: str,
        now: float,
    ) -> tuple[int, int, bool, int | None]:
        dx, dy = protocol.DIRECTIONS.get(aim_dir, (1, 0))
        enemy_by_pos: dict[tuple[int, int], int] = {}
        for u in self.gd_units:
            if not isinstance(u, (list, tuple)) or len(u) < 5 or int(u[1]) != 1:
                continue
            uid = int(u[0])
            motion = self._gd_unit_motion.get(uid)
            if motion is not None:
                rx, ry = self._gd_unit_render_pos(motion, now)
                ux, uy = int(round(rx)), int(round(ry))
            else:
                ux, uy = int(u[3]), int(u[4])
            enemy_by_pos.setdefault((ux, uy), uid)

        enemy_poi_cores: set[tuple[int, int]] = {
            (int(p.get("x", -100)), int(p.get("y", -100)))
            for p in self.gd_pois
            if isinstance(p, dict) and str(p.get("owner", "")).upper() == "ENEMY"
        }

        cx, cy = lx, ly
        beam_x1, beam_y1 = lx, ly
        opt_hit = False
        target_uid: int | None = None

        for step in range(1, 9):
            if not self._can_step_from(cx, cy, aim_dir):
                break
            cx += dx
            cy += dy
            beam_x1, beam_y1 = cx, cy
            pos = (cx, cy)
            hit_uid = enemy_by_pos.get(pos)
            if hit_uid is not None:
                if step <= 6:
                    target_uid = hit_uid
                opt_hit = True
                break
            if pos in enemy_poi_cores or pos in self.gd_enemy_tiles:
                opt_hit = True
                break

        return (beam_x1, beam_y1, opt_hit, target_uid)

    def _send_shoot_key(self, now: float | None = None) -> None:
        if self.client is None or self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        ts = time.monotonic() if now is None else now
        if ts < self._countdown_end_at:
            return
        if (ts - self._gd_last_local_shot_t) < (LOCAL_SHOOT_COOLDOWN_SEC - 1e-6):
            return
        me = self._local_game_player()
        if me and me.get("knocked_out"):
            return
        lx, ly = self._predicted_local_pos(me, ts) if me is not None else (-1, -1)
        if me is not None and (lx, ly) in self.gd_enemy_tiles:
            self.sfx.play("move_fail")
            return
        aim_dir = self._gd_local_aim_dir or (str(me.get("aim_dir", "RIGHT")) if me else "RIGHT")
        beam_x1, beam_y1, opt_hit, target_uid = self._scan_local_laser_ray(lx, ly, aim_dir, ts)

        self._gd_last_local_shot_t = ts
        self._last_opt_laser_at = ts
        self._gd_pending_local_shots = min(8, self._gd_pending_local_shots + 1)
        if 0 <= lx < self.grid_size and 0 <= ly < self.grid_size:
            self.gd_lasers.append((lx, ly, beam_x1, beam_y1, ts, opt_hit))
        self.sfx.play("laser")
        try:
            self.client.send_shoot(aim_dir, x=lx, y=ly, target_unit_id=target_uid)
        except TypeError:
            try:
                self.client.send_shoot(aim_dir)
            except Exception:
                pass
        except Exception:
            pass

    def _is_gd_dev_console_available(self) -> bool:
        return (
            self.screen == "GAME"
            and self.gamemode == protocol.MODE_GROUND
            and (self.dev_mode or self.lobby_dev_mode or self.gd_dev_stats is not None)
        )

    def _can_buy_gd_medkit(self, me: dict[str, Any] | None = None) -> bool:
        target = me if me is not None else self._local_game_player()
        if not target or target.get("knocked_out"):
            return False
        if not any(str(p.get("owner", "")).upper() == "ALLY" for p in self.gd_pois):
            return False
        return (
            float(target.get("medkit_cd", 0.0)) <= 0.0
            and int(target.get("yellow_coins", 0)) >= gd_gfx.GD_MEDKIT_YELLOW_COST
            and int(target.get("red_coins", 0)) >= gd_gfx.GD_MEDKIT_RED_COST
        )

    def _can_buy_gd_ally(self, me: dict[str, Any] | None = None) -> bool:
        target = me if me is not None else self._local_game_player()
        if not target or target.get("knocked_out"):
            return False
        has_blue = bool(self.gd_ally_tiles) or any(
            str(p.get("owner", "")).upper() == "ALLY" for p in self.gd_pois
        )
        if not has_blue:
            return False
        return (
            float(target.get("ally_buy_cd", 0.0)) <= 0.0
            and int(target.get("yellow_coins", 0)) >= gd_gfx.GD_ALLY_YELLOW_COST
        )

    def _on_click_use_medkit(self) -> None:
        if self.client is not None and self.screen == "GAME" and self.gamemode == protocol.MODE_GROUND:
            try:
                self.client.send_use_medkit()
            except Exception as exc:
                self._show_toast(str(exc))

    def _on_click_buy_ally(self) -> None:
        if self.client is not None and self.screen == "GAME" and self.gamemode == protocol.MODE_GROUND:
            try:
                self.client.send_buy_ally_unit()
            except Exception as exc:
                self._show_toast(str(exc))

    def _on_click_revive(self) -> None:
        if self.client is not None and self.screen == "GAME" and self.gamemode == protocol.MODE_GROUND:
            try:
                self.client.send_revive()
            except Exception as exc:
                self._show_toast(str(exc))

    # ------------------------------------------------------------------
    # Primitive Drawing Helpers
    # ------------------------------------------------------------------

    def _scaled_font_size(self, size: int) -> int:
        scale = float(self._font_scale_pct) / 100.0
        if self.win_w <= 900 or self.win_h <= 680:
            scale = min(scale, 1.08)
        return max(9, int(round(size * scale)))

    def _draw_text(
        self,
        text: str,
        x: int,
        y: int,
        size: int = 16,
        color: tuple[int, int, int] = TEXT_PRIMARY,
        bold: bool = False,
        align: str = "left",
        max_width: int | None = None,
        display: bool = False,
        truncate_left: bool = False,
    ) -> pygame.Rect:
        eff_size = self._scaled_font_size(size)
        font = self.fonts.get(eff_size, bold=bold, display=display)
        rendered_str = text
        if max_width is not None and max_width > 20 and font.size(rendered_str)[0] > max_width:
            if truncate_left:
                while len(rendered_str) > 1 and font.size("..." + rendered_str)[0] > max_width:
                    rendered_str = rendered_str[1:]
                rendered_str = "..." + rendered_str
            else:
                while len(rendered_str) > 1 and font.size(rendered_str + "...")[0] > max_width:
                    rendered_str = rendered_str[:-1]
                rendered_str = rendered_str + "..."
        surf = font.render(rendered_str, True, color)
        rect = surf.get_rect()
        if align == "center":
            rect.midtop = (x, y)
        elif align == "right":
            rect.topright = (x, y)
        elif align == "midleft":
            rect.midleft = (x, y)
        elif align == "midright":
            rect.midright = (x, y)
        elif align == "midcenter":
            rect.center = (x, y)
        else:
            rect.topleft = (x, y)
        self.surface.blit(surf, rect)
        return rect

    def _draw_panel(self, rect: pygame.Rect, title: str = "", border: tuple[int, int, int] = BORDER_DEFAULT) -> None:
        pygame.draw.rect(self.surface, BG_PANEL, rect)
        pygame.draw.rect(self.surface, border, rect, 1)
        if title:
            label = f"[ {title} ]"
            hdr_base = 15 if (self.win_w <= 900 or self.win_h <= 680) else 19
            eff_hdr = self._scaled_font_size(hdr_base)
            font = self.fonts.get(eff_hdr, bold=True)
            tw, th = font.size(label)
            tag_w = min(tw + 8, max(40, rect.width - 24))
            tag_rect = pygame.Rect(rect.x + 12, rect.y - th // 2, tag_w, th)
            pygame.draw.rect(self.surface, BG_MAIN, tag_rect)
            self._draw_text(label, rect.x + 16, rect.y - th // 2, size=hdr_base, color=TEXT_ACCENT, bold=True, max_width=max(32, rect.width - 32))

    def _measure_btn_width(
        self,
        label: str,
        font_size: int,
        min_w: int = 0,
        include_focus: bool = True,
        pad: int = 20,
    ) -> int:
        font = self.fonts.get(self._scaled_font_size(font_size), bold=False)
        sample = f"> {label} <" if include_focus else label
        return max(min_w, font.size(sample)[0] + pad)

    def _add_button(
        self,
        cid: str,
        rect: pygame.Rect,
        label: str,
        on_click: Callable[[], None],
        enabled: bool = True,
        selected: bool = False,
        accent: tuple[int, int, int] | None = None,
        font_size: int = 16,
        selected_fill: tuple[int, int, int] | None = None,
        selected_text: tuple[int, int, int] | None = None,
        show_selected_carets: bool = False,
    ) -> None:
        self.controls.append(UIControl(cid=cid, rect=rect, kind="button", enabled=enabled, on_activate=on_click))
        hovered = enabled and rect.collidepoint(self.mouse_pos)
        focused = self.focused_id == cid and enabled

        if selected and selected_fill is not None:
            bg = (_clamp_u8(selected_fill[0]), _clamp_u8(selected_fill[1]), _clamp_u8(selected_fill[2]))
            b_src = accent or TEXT_ACCENT
            border = (_clamp_u8(b_src[0]), _clamp_u8(b_src[1]), _clamp_u8(b_src[2]))
            t_src = selected_text or accent or TEXT_PRIMARY
            fg = (_clamp_u8(t_src[0]), _clamp_u8(t_src[1]), _clamp_u8(t_src[2]))
        else:
            bg = BG_ACTIVE if selected else (BG_HOVER if (hovered or focused) else BG_INPUT)
            if not enabled:
                border = accent if accent in (TEXT_WARN, TEXT_ERROR) else BORDER_DIM
                fg = accent if accent in (TEXT_WARN, TEXT_ERROR) else BORDER_DIM
            elif focused:
                border = BORDER_FOCUS
                fg = TEXT_PRIMARY
            elif selected:
                border = accent or TEXT_ACCENT
                fg = accent or TEXT_ACCENT
            elif hovered:
                border = BORDER_BRIGHT
                fg = accent or TEXT_PRIMARY
            else:
                border = accent or BORDER_DEFAULT
                fg = accent or TEXT_PRIMARY

        pygame.draw.rect(self.surface, bg, rect)
        pygame.draw.rect(self.surface, border, rect, 2 if (focused or selected) else 1)
        text = f"> {label} <" if (focused or (selected and show_selected_carets)) else label
        self._draw_text(text, rect.centerx, rect.centery, size=font_size, color=fg, bold=False, align="midcenter", max_width=max(24, rect.width - 10))

    def _add_input(
        self,
        cid: str,
        rect: pygame.Rect,
        value: str,
        placeholder: str,
        enabled: bool,
        now: float,
    ) -> None:
        self.controls.append(UIControl(cid=cid, rect=rect, kind="input", enabled=enabled))
        focused = self.focused_id == cid and enabled
        hovered = enabled and rect.collidepoint(self.mouse_pos)

        pygame.draw.rect(self.surface, BG_INPUT, rect)
        border = BORDER_FOCUS if focused else (BORDER_BRIGHT if hovered else BORDER_DEFAULT)
        pygame.draw.rect(self.surface, border, rect, 2 if focused else 1)

        cursor = "_" if (focused and int(now * 2.5) % 2 == 0) else ""
        if value or focused:
            shown = value + cursor
            self._draw_text(shown, rect.x + 12, rect.centery, size=18, color=TEXT_PRIMARY, bold=False, align="midleft", max_width=rect.width - 24, truncate_left=True)
        else:
            self._draw_text(placeholder, rect.x + 12, rect.centery, size=16, color=BORDER_DIM, bold=False, align="midleft", max_width=rect.width - 24)

    def _draw_top_bar(self, subtitle: str, show_settings: bool = True) -> None:
        bar_rect = pygame.Rect(16, 12, self.win_w - 32, 40)
        pygame.draw.rect(self.surface, BG_PANEL, bar_rect)
        pygame.draw.rect(self.surface, BORDER_DIM, bar_rect, 1)
        right_edge = bar_rect.right - 8

        if show_settings:
            set_w = self._measure_btn_width("[ SETTINGS ]", 12, min_w=128)
            set_rect = pygame.Rect(right_edge - set_w, bar_rect.y + 6, set_w, 28)
            self._add_button(
                "btn_settings",
                set_rect,
                "[ SETTINGS ]",
                self._open_settings,
                enabled=not self.busy,
                font_size=12,
            )
            right_edge = set_rect.left - 8

        if self.dev_mode or self.lobby_dev_mode:
            badge_text = "[ DEV MODE ]"
            font = self.fonts.get(self._scaled_font_size(12), bold=False)
            bw, _ = font.size(badge_text)
            b_rect = pygame.Rect(right_edge - bw - 14, bar_rect.y + 6, bw + 14, 28)
            pygame.draw.rect(self.surface, (36, 28, 10), b_rect)
            pygame.draw.rect(self.surface, TEXT_WARN, b_rect, 1)
            self._draw_text(badge_text, b_rect.centerx, b_rect.centery, size=12, color=TEXT_WARN, bold=False, align="midcenter")
            right_edge = b_rect.left - 8

        self._draw_text(
            f"MAZE BATTLE {protocol.APP_VERSION} // {subtitle}",
            bar_rect.x + 14,
            bar_rect.centery,
            size=15,
            color=TEXT_MUTED,
            bold=False,
            align="midleft",
            max_width=max(120, right_edge - (bar_rect.x + 14)),
        )

    # ------------------------------------------------------------------
    # Master Render Dispatch
    # ------------------------------------------------------------------

    def render_frame(self, now: float | None = None) -> None:
        if now is None:
            now = time.monotonic()
        self._last_frame_now = now
        self.surface.fill(BG_MAIN)
        self.controls.clear()
        self._settings_slider_rects.clear()

        if self.screen == "TITLE":
            self._render_title(now)
        elif self.screen == "LOBBY":
            self._render_lobby(now)
        elif self.screen == "GAME":
            self._process_held_inputs(now)
            self._render_game(now)
        elif self.screen == "LEADERBOARD":
            self._render_leaderboard(now)

        if self._settings_open:
            # Modal captures all controls on top of the dimmed active screen
            self.controls.clear()
            self._render_settings_modal(now)

        # Transient toast notification overlay (errors / settings / saved GIF messages)
        if self.status_toast and now < self.status_toast_until:
            eff_sz = self._scaled_font_size(13)
            font = self.fonts.get(eff_sz, bold=False)
            msg = f"[!] {self.status_toast}"
            tw, _ = font.size(msg)
            box_w = min(tw + 32, max(120, self.win_w - 24))
            t_rect = pygame.Rect((self.win_w - box_w) // 2, self.win_h - 46, box_w, 32)
            t_col = tuple(_clamp_u8(c) for c in self.status_toast_color)
            t_bg = (14, 28, 20) if t_col == TEXT_SUCCESS else (28, 16, 20)
            pygame.draw.rect(self.surface, t_bg, t_rect)
            pygame.draw.rect(self.surface, t_col, t_rect, 1)
            self._draw_text(
                msg,
                t_rect.centerx,
                t_rect.centery,
                size=13,
                color=t_col,
                bold=False,
                align="midcenter",
                max_width=t_rect.width - 16,
            )

    # ------------------------------------------------------------------
    # Minimalist Settings Modal (Audio / Controls / Camera & Display)
    # ------------------------------------------------------------------

    def _draw_settings_slider(
        self,
        slider_id: str,
        rect: pygame.Rect,
        frac: float,
        value_text: str,
        accent: tuple[int, int, int] = TEXT_ACCENT,
    ) -> None:
        self._settings_slider_rects[slider_id] = rect
        k = max(0.0, min(1.0, float(frac)))
        track_h = 8
        track_rect = pygame.Rect(rect.x, rect.centery - track_h // 2, rect.width, track_h)
        pygame.draw.rect(self.surface, BG_INPUT, track_rect)
        fill_w = max(0, int(round(track_rect.width * k)))
        if fill_w > 0:
            pygame.draw.rect(self.surface, accent, pygame.Rect(track_rect.x, track_rect.y, fill_w, track_h))
        pygame.draw.rect(self.surface, BORDER_DEFAULT, track_rect, 1)
        knob_x = track_rect.x + fill_w
        knob_rect = pygame.Rect(knob_x - 6, rect.centery - 10, 12, 20)
        pygame.draw.rect(self.surface, BORDER_BRIGHT, knob_rect)
        pygame.draw.rect(self.surface, BG_MAIN, knob_rect, 1)
        self._draw_text(value_text, rect.right + 12, rect.centery, size=14, color=TEXT_PRIMARY, bold=False, align="midleft")

    def _render_settings_modal(self, now: float) -> None:
        scrim = pygame.Surface((self.win_w, self.win_h), pygame.SRCALPHA)
        scrim.fill((4, 6, 10, 210))
        self.surface.blit(scrim, (0, 0))

        mw = min(760, self.win_w - 40)
        mh = min(560, self.win_h - 40)
        mx = (self.win_w - mw) // 2
        my = (self.win_h - mh) // 2
        modal = pygame.Rect(mx, my, mw, mh)
        self._settings_modal_rect = modal
        compact = mh < 520 or mw < 720

        pygame.draw.rect(self.surface, BG_PANEL, modal)
        pygame.draw.rect(self.surface, BORDER_BRIGHT, modal, 2)

        # Header
        pad = 20
        self._draw_text("SETTINGS", modal.x + pad, modal.y + 14, size=19, color=TEXT_ACCENT, bold=True)
        self._add_button(
            "btn_set_close_x",
            pygame.Rect(modal.right - pad - 88, modal.y + 12, 88, 28),
            "[ ESC ]",
            lambda: self._close_settings(apply_changes=False),
            accent=TEXT_MUTED,
            font_size=12,
        )

        # 3 Tabs
        tab_y = modal.y + 48
        tab_h = 32
        tab_gap = 8
        tab_w = (mw - pad * 2 - tab_gap * 2) // 3
        for idx, (tid, tlabel) in enumerate((
            ("AUDIO", "AUDIO"),
            ("CONTROLS", "CONTROLS"),
            ("CAMERA", "CAMERA & DISPLAY"),
        )):
            self._add_button(
                f"btn_set_tab_{tid.lower()}",
                pygame.Rect(modal.x + pad + idx * (tab_w + tab_gap), tab_y, tab_w, tab_h),
                tlabel,
                lambda target=tid: (
                    setattr(self, "_settings_tab", target),
                    setattr(self, "_settings_rebind_action", None),
                ),
                selected=(self._settings_tab == tid),
                font_size=13 if compact else 14,
            )

        body_top = tab_y + tab_h + 14
        footer_y = modal.bottom - 52
        pygame.draw.line(self.surface, BORDER_DIM, (modal.x + pad, body_top - 6), (modal.right - pad, body_top - 6), 1)
        pygame.draw.line(self.surface, BORDER_DIM, (modal.x + pad, footer_y - 8), (modal.right - pad, footer_y - 8), 1)

        # Tab Body
        if self._settings_tab == "AUDIO":
            self._render_settings_tab_audio(modal, pad, body_top, compact)
        elif self._settings_tab == "CONTROLS":
            self._render_settings_tab_controls(modal, pad, body_top, footer_y - 12, compact)
        else:
            self._render_settings_tab_camera(modal, pad, body_top, compact)

        # Footer (ONLY [ RESET ALL ] and [ APPLY & BACK ] — NO bottom-left font footer)
        self._add_button(
            "btn_set_reset_all",
            pygame.Rect(modal.x + pad, footer_y, 168, 36),
            "[ RESET ALL ]",
            self._reset_all_settings,
            accent=TEXT_ERROR,
            font_size=13,
        )
        self._add_button(
            "btn_set_apply",
            pygame.Rect(modal.right - pad - 210, footer_y, 210, 36),
            "[ APPLY & BACK ]",
            lambda: self._close_settings(apply_changes=True),
            accent=TEXT_SUCCESS,
            font_size=14,
        )

    def _render_settings_tab_audio(self, modal: pygame.Rect, pad: int, y0: int, compact: bool) -> None:
        audio = self._settings_draft["audio"]
        m_vol = int(audio.get("master_volume", 100))
        s_vol = int(audio.get("sfx_volume", 100))
        muted = bool(audio.get("muted", False))
        eff_pct = int(round(settings_store.effective_volume(audio) * 100.0))

        x0 = modal.x + pad
        lbl_w = 164
        slider_x = x0 + lbl_w
        mute_w = 148
        slider_w = max(140, modal.right - pad - slider_x - mute_w - 78)

        # Row 1: Master Volume + Mute toggle
        y = y0 + 18
        self._draw_text("MASTER VOLUME", x0, y + 14, size=14, color=TEXT_PRIMARY, bold=False, align="midleft")
        self._draw_settings_slider(
            "master_volume",
            pygame.Rect(slider_x, y + 2, slider_w, 24),
            m_vol / 100.0,
            f"{m_vol}%",
            accent=TEXT_ERROR if muted else TEXT_ACCENT,
        )
        self._add_button(
            "btn_set_mute",
            pygame.Rect(modal.right - pad - mute_w, y, mute_w, 30),
            "[ MUTE: ON ]" if muted else "[ MUTE: OFF ]",
            lambda: (
                audio.__setitem__("muted", not muted),
                self.sfx.apply_audio_settings(audio),
            ),
            selected=muted,
            accent=TEXT_ERROR if muted else BORDER_DEFAULT,
            font_size=12,
        )

        # Row 2: SFX Volume
        y += 66
        self._draw_text("SFX VOLUME", x0, y + 14, size=14, color=TEXT_PRIMARY, bold=False, align="midleft")
        self._draw_settings_slider(
            "sfx_volume",
            pygame.Rect(slider_x, y + 2, slider_w, 24),
            s_vol / 100.0,
            f"{s_vol}%",
            accent=TEXT_ERROR if muted else TEXT_SUCCESS,
        )

        # Row 3: Test Bar (ONLY [ TEST SFX ], segmented level meter, EFFECTIVE OUTPUT: XX%)
        y += 78
        bar_rect = pygame.Rect(x0, y, modal.width - pad * 2, 54)
        pygame.draw.rect(self.surface, BG_INPUT, bar_rect)
        pygame.draw.rect(self.surface, BORDER_DIM, bar_rect, 1)

        test_btn_rect = pygame.Rect(bar_rect.x + 12, bar_rect.y + 11, 134, 32)
        self._add_button(
            "btn_set_test_sfx",
            test_btn_rect,
            "[ TEST SFX ]",
            lambda: (self.sfx.apply_audio_settings(audio), self.sfx.play_test_sfx()),
            accent=TEXT_ACCENT,
            font_size=13,
        )

        eff_label = f"EFFECTIVE OUTPUT: {eff_pct}%"
        eff_col = TEXT_ERROR if eff_pct == 0 else TEXT_SUCCESS
        eff_rect = self._draw_text(
            eff_label,
            bar_rect.right - 14,
            bar_rect.centery,
            size=13,
            color=eff_col,
            bold=False,
            align="midright",
        )

        meter_x = test_btn_rect.right + 14
        meter_w = max(60, eff_rect.left - meter_x - 16)
        segs = 16
        seg_gap = 3
        seg_w = max(3, (meter_w - seg_gap * (segs - 1)) // segs)
        filled_segs = int(round((eff_pct / 100.0) * segs))
        for i in range(segs):
            sx = meter_x + i * (seg_w + seg_gap)
            sr = pygame.Rect(sx, bar_rect.centery - 9, seg_w, 18)
            if i < filled_segs:
                scol = TEXT_SUCCESS if i < 11 else (TEXT_WARN if i < 14 else TEXT_ERROR)
            else:
                scol = (32, 36, 44)
            pygame.draw.rect(self.surface, scol, sr)

    def _render_settings_tab_controls(self, modal: pygame.Rect, pad: int, y0: int, y_bottom: int, compact: bool) -> None:
        controls = self._settings_draft["controls"]
        conflicts = settings_store.find_keybind_conflicts(controls)
        conflict_actions = {act for acts in conflicts.values() for act in acts}

        x0 = modal.x + pad
        full_w = modal.width - pad * 2
        col_gap = 18
        col_w = (full_w - col_gap) // 2
        row_h = 30 if compact else 34
        row_gap = 6 if compact else 8
        rows_left = 5  # 5 on left, 4 on right = 9 rebindable actions

        for idx, (act_key, act_label) in enumerate(_SETTINGS_CONTROL_ROWS):
            col_i = 0 if idx < rows_left else 1
            row_i = idx if idx < rows_left else (idx - rows_left)
            rx = x0 + col_i * (col_w + col_gap)
            ry = y0 + 6 + row_i * (row_h + row_gap)
            is_listening = self._settings_rebind_action == act_key
            is_conflict = act_key in conflict_actions
            key_val = str(controls.get(act_key, ""))

            lbl_str = act_label
            if act_key == "shoot" and controls.get("aim_mode", "mouse_and_arrows") == "mouse_and_arrows":
                lbl_str = "SHOOT (+LMB)"
            btn_w = 134 if compact else 148
            self._draw_text(
                lbl_str,
                rx,
                ry + row_h // 2,
                size=12 if compact else 13,
                color=TEXT_ERROR if is_conflict else TEXT_PRIMARY,
                bold=False,
                align="midleft",
                max_width=col_w - btn_w - 8,
            )
            btn_lbl = "[ PRESS KEY ]" if is_listening else f"[ {key_val} ]"
            btn_acc = BORDER_FOCUS if is_listening else (TEXT_ERROR if is_conflict else None)
            self._add_button(
                f"btn_rebind_{act_key}",
                pygame.Rect(rx + col_w - btn_w, ry, btn_w, row_h),
                btn_lbl,
                lambda k=act_key: self._begin_rebind(k),
                selected=is_listening,
                accent=btn_acc,
                font_size=12,
            )

        # Aim Mode row + Reset Defaults button below the 2-column grid
        aim_y = y0 + 6 + rows_left * (row_h + row_gap) + 8
        aim_mode = str(controls.get("aim_mode", "mouse_and_arrows"))
        self._draw_text("AIM MODE", x0, aim_y + 16, size=13, color=TEXT_PRIMARY, bold=False, align="midleft")
        aim_x = x0 + 132
        aim_btn_w = (full_w - 132 - 8) // 2
        self._add_button(
            "btn_set_aim_mouse",
            pygame.Rect(aim_x, aim_y, aim_btn_w, 32),
            "[ MOUSE + ARROWS ]",
            lambda: controls.__setitem__("aim_mode", "mouse_and_arrows"),
            selected=(aim_mode == "mouse_and_arrows"),
            font_size=12,
        )
        self._add_button(
            "btn_set_aim_arrows",
            pygame.Rect(aim_x + aim_btn_w + 8, aim_y, full_w - 132 - aim_btn_w - 8, 32),
            "[ ARROWS ONLY ]",
            lambda: controls.__setitem__("aim_mode", "arrows_only"),
            selected=(aim_mode == "arrows_only"),
            font_size=12,
        )

        # Conflict warning banner (when 2+ actions share a key) + [ RESET DEFAULTS ]
        bottom_row_y = min(y_bottom - 34, aim_y + 44)
        if conflicts:
            first_key = next(iter(conflicts.keys()))
            self._draw_text(
                f"KEY CONFLICT: [ {first_key} ] ASSIGNED TO MULTIPLE ACTIONS",
                x0,
                bottom_row_y + 16,
                size=11,
                color=TEXT_ERROR,
                bold=False,
                align="midleft",
                max_width=full_w - 188,
            )
        self._add_button(
            "btn_set_controls_reset",
            pygame.Rect(modal.right - pad - 178, bottom_row_y, 178, 30),
            "[ RESET DEFAULTS ]",
            lambda: (
                self._settings_draft.__setitem__("controls", settings_store.default_settings()["controls"]),
                setattr(self, "_settings_rebind_action", None),
            ),
            accent=TEXT_WARN,
            font_size=12,
        )

    def _render_settings_tab_camera(self, modal: pygame.Rect, pad: int, y0: int, compact: bool) -> None:
        cam = self._settings_draft["camera"]
        disp = self._settings_draft["display"]
        x0 = modal.x + pad
        full_w = modal.width - pad * 2
        lbl_w = 224 if not compact else 196
        ctrl_x = x0 + lbl_w
        ctrl_w = max(180, full_w - lbl_w)
        step_y = 44 if compact else 48
        y = y0 + (4 if compact else 6)

        # 1. CAMERA MODE
        cam_mode = str(cam.get("mode", "lock_player"))
        self._draw_text("CAMERA MODE", x0, y + 15, size=13, color=TEXT_PRIMARY, bold=False, align="midleft")
        bw2 = (ctrl_w - 8) // 2
        self._add_button(
            "btn_set_cam_full",
            pygame.Rect(ctrl_x, y, bw2, 30),
            "[ FULL MAZE (FIXED) ]",
            lambda: cam.__setitem__("mode", "full_maze"),
            selected=(cam_mode == "full_maze"),
            font_size=11 if compact else 12,
        )
        self._add_button(
            "btn_set_cam_lock",
            pygame.Rect(ctrl_x + bw2 + 8, y, ctrl_w - bw2 - 8, 30),
            "[ LOCK ON PLAYER (ZOOM) ]",
            lambda: cam.__setitem__("mode", "lock_player"),
            selected=(cam_mode == "lock_player"),
            font_size=11 if compact else 12,
        )
        y += step_y

        # 2. DEFAULT ZOOM (1.0x..3.0x)
        max_z = float(cam.get("max_zoom", 4.0))
        def_z = float(cam.get("default_zoom", 1.0))
        max_def_z = min(3.0, max_z)
        self._draw_text("DEFAULT ZOOM", x0, y + 14, size=13, color=TEXT_PRIMARY, bold=False, align="midleft")
        self._draw_settings_slider(
            "default_zoom",
            pygame.Rect(ctrl_x, y + 2, max(120, ctrl_w - 72), 24),
            (def_z - 1.0) / max(0.1, max_def_z - 1.0),
            f"{def_z:.1f}x",
        )
        y += step_y

        # 3. SCROLL WHEEL ZOOM STEP (5%..35%)
        step_pct = int(cam.get("scroll_step_pct", 25))
        self._draw_text("SCROLL WHEEL ZOOM STEP", x0, y + 14, size=13, color=TEXT_PRIMARY, bold=False, align="midleft", max_width=lbl_w - 8)
        self._draw_settings_slider(
            "scroll_step_pct",
            pygame.Rect(ctrl_x, y + 2, max(120, ctrl_w - 72), 24),
            (step_pct - 5.0) / 30.0,
            f"{step_pct}%",
        )
        y += step_y

        # 4. MAX ZOOM LIMIT (2.5x..5.0x)
        self._draw_text("MAX ZOOM LIMIT", x0, y + 14, size=13, color=TEXT_PRIMARY, bold=False, align="midleft")
        self._draw_settings_slider(
            "max_zoom",
            pygame.Rect(ctrl_x, y + 2, max(120, ctrl_w - 72), 24),
            (max_z - 2.5) / 2.5,
            f"{max_z:.1f}x",
        )
        y += step_y

        # 5. SMOOTH CAMERA FOLLOW
        smooth = bool(cam.get("smooth_follow", True))
        self._draw_text("SMOOTH CAMERA FOLLOW", x0, y + 15, size=13, color=TEXT_PRIMARY, bold=False, align="midleft", max_width=lbl_w - 8)
        self._add_button(
            "btn_set_smooth_on",
            pygame.Rect(ctrl_x, y, bw2, 30),
            "[ ON ]",
            lambda: cam.__setitem__("smooth_follow", True),
            selected=smooth,
            font_size=12,
        )
        self._add_button(
            "btn_set_smooth_off",
            pygame.Rect(ctrl_x + bw2 + 8, y, ctrl_w - bw2 - 8, 30),
            "[ OFF ]",
            lambda: cam.__setitem__("smooth_follow", False),
            selected=(not smooth),
            font_size=12,
        )
        y += step_y

        # 6. FONT SCALE (100% / 115% / 130%)
        fscale = int(disp.get("font_scale", 100))
        self._draw_text("FONT SCALE", x0, y + 15, size=13, color=TEXT_PRIMARY, bold=False, align="midleft")
        bw3 = (ctrl_w - 16) // 3
        for idx, pct in enumerate(settings_store.VALID_FONT_SCALES):
            self._add_button(
                f"btn_set_font_{pct}",
                pygame.Rect(ctrl_x + idx * (bw3 + 8), y, bw3, 30),
                f"[ {pct}% ]",
                lambda v=pct: disp.__setitem__("font_scale", v),
                selected=(fscale == pct),
                font_size=12,
            )
        y += step_y

        # 7. SHOW GD TUTORIAL (ON / OFF)
        show_tut = bool(disp.get("show_gd_tutorial", True))
        self._draw_text("SHOW GD TUTORIAL", x0, y + 15, size=13, color=TEXT_PRIMARY, bold=False, align="midleft", max_width=lbl_w - 8)
        self._add_button(
            "btn_set_gd_tut_on",
            pygame.Rect(ctrl_x, y, bw2, 30),
            "[ ON ]",
            lambda: disp.__setitem__("show_gd_tutorial", True),
            selected=show_tut,
            font_size=12,
        )
        self._add_button(
            "btn_set_gd_tut_off",
            pygame.Rect(ctrl_x + bw2 + 8, y, ctrl_w - bw2 - 8, 30),
            "[ OFF ]",
            lambda: disp.__setitem__("show_gd_tutorial", False),
            selected=(not show_tut),
            font_size=12,
        )

    # ------------------------------------------------------------------
    # Screen 1: Title / Connect Screen
    # ------------------------------------------------------------------

    def _render_title(self, now: float) -> None:
        self._draw_top_bar("TERMINAL CONNECT")
        cx = self.win_w // 2
        content_w = min(960, self.win_w - 48)
        left_x = cx - content_w // 2

        hero_sz = 28 if self.win_w <= 900 else 34
        self._draw_text("MAZE BATTLE", cx, 64, size=hero_sz, color=TEXT_PRIMARY, bold=False, align="center", display=True, max_width=content_w)
        self._draw_text("2-9 PLAYER TACTICAL MAZE ARENA // CLOUDFLARE RELAY", cx, 112, size=15, color=TEXT_ACCENT, bold=False, align="center", max_width=content_w)

        # Username Panel
        id_panel = pygame.Rect(left_x, 150, content_w, 104)
        self._draw_panel(id_panel, "1. PLAYER CALLSIGN")
        self._draw_text("USERNAME:", id_panel.x + 20, id_panel.y + 22, size=15, color=TEXT_MUTED)
        self._add_input(
            "input_username",
            pygame.Rect(id_panel.x + 20, id_panel.y + 48, id_panel.width - 40, 40),
            self.username_input,
            "Enter username...",
            enabled=not self.busy,
            now=now,
        )

        # Side-by-side Host & Join panels
        col_gap = 20
        col_w = (content_w - col_gap) // 2
        cards_y = 274
        cards_h = 224

        host_panel = pygame.Rect(left_x, cards_y, col_w, cards_h)
        self._draw_panel(host_panel, "2A. HOST NEW ROOM")
        self._draw_text("Spawns local server +", host_panel.x + 20, host_panel.y + 38, size=14, color=TEXT_MUTED, max_width=col_w - 40)
        self._draw_text("short MB2 room code", host_panel.x + 20, host_panel.y + 62, size=14, color=TEXT_MUTED, max_width=col_w - 40)
        self._draw_text("(Cloudflare Relay).", host_panel.x + 20, host_panel.y + 86, size=14, color=TEXT_MUTED, max_width=col_w - 40)
        self._add_button(
            "btn_host",
            pygame.Rect(host_panel.x + 20, host_panel.bottom - 64, host_panel.width - 40, 44),
            "[ HOST NEW ROOM ]",
            self._start_host_flow,
            enabled=not self.busy,
            accent=TEXT_ACCENT,
            font_size=16,
        )

        join_panel = pygame.Rect(left_x + col_w + col_gap, cards_y, col_w, cards_h)
        self._draw_panel(join_panel, "2B. JOIN WITH CODE")
        self._draw_text("ROOM CODE:", join_panel.x + 20, join_panel.y + 30, size=14, color=TEXT_MUTED, max_width=col_w - 40)
        paste_w = 104
        code_w = join_panel.width - 40 - paste_w - 8
        self._add_input(
            "input_room_code",
            pygame.Rect(join_panel.x + 20, join_panel.y + 58, code_w, 40),
            self.room_code_input,
            "MB2-XXXXXX",
            enabled=not self.busy,
            now=now,
        )
        self._add_button(
            "btn_paste",
            pygame.Rect(join_panel.x + 20 + code_w + 8, join_panel.y + 58, paste_w, 40),
            "[PASTE]",
            self._paste_room_code,
            enabled=not self.busy,
            font_size=14,
        )
        self._add_button(
            "btn_join",
            pygame.Rect(join_panel.x + 20, join_panel.bottom - 64, join_panel.width - 40, 44),
            "[ JOIN ROOM ]",
            self._start_join_flow,
            enabled=not self.busy,
            accent=TEXT_SUCCESS,
            font_size=16,
        )

        # Status / Loading / Error Banner
        status_rect = pygame.Rect(left_x, cards_y + cards_h + 18, content_w, 54)
        if self.busy:
            spinner = ("|", "/", "-", "\\")[int(now * 8) % 4]
            pygame.draw.rect(self.surface, (16, 28, 38), status_rect)
            pygame.draw.rect(self.surface, TEXT_ACCENT, status_rect, 1)
            self._draw_text(
                f"[ {spinner} ] {self.busy_text}",
                status_rect.centerx,
                status_rect.centery,
                size=16,
                color=TEXT_ACCENT,
                bold=True,
                align="midcenter",
            )
        elif self.error_text:
            pygame.draw.rect(self.surface, (36, 14, 18), status_rect)
            pygame.draw.rect(self.surface, TEXT_ERROR, status_rect, 1)
            self._draw_text(
                f"[ERROR] {self.error_text}",
                status_rect.centerx,
                status_rect.centery,
                size=15,
                color=TEXT_ERROR,
                bold=True,
                align="midcenter",
                max_width=status_rect.width - 24,
            )

        # 9-Player Shapes Legend (2 neat rows) + Keyboard Hint
        legend_y1 = self.win_h - 102
        legend_y2 = self.win_h - 72
        row1_slots = protocol.PLAYER_SLOTS[:5]
        row2_slots = protocol.PLAYER_SLOTS[5:]
        col_step = min(186, (self.win_w - 80) // 5)
        for row_idx, group in enumerate((row1_slots, row2_slots)):
            ly = legend_y1 if row_idx == 0 else legend_y2
            start_x = cx - (len(group) * col_step) // 2 + 16
            for i, s in enumerate(group):
                sx = start_x + i * col_step
                draw_player_shape(self.surface, s["shape"], s["rgb"], sx, ly, 8, outline_rgb=BORDER_BRIGHT, outline_width=1)
                self._draw_text(f"P{s['slot'] + 1} {s['color_name']}", sx + 16, ly, size=13, color=TEXT_MUTED, align="midleft")

        self._draw_text(
            "TAB: Cycle  |  ENTER: Confirm  |  CTRL+V: Paste  |  ESC: Clear Focus",
            cx,
            self.win_h - 34,
            size=13,
            color=BORDER_DIM,
            align="center",
        )

    # ------------------------------------------------------------------
    # Screen 2: Lobby Screen (Restyled v1.4.0)
    # ------------------------------------------------------------------

    def _render_lobby(self, now: float) -> None:
        self._draw_top_bar("ROOM LOBBY")
        margin = 20
        content_w = self.win_w - margin * 2
        compact_h = self.win_h < 700

        # Top Full-Width ROOM CODE Panel
        code_h = 84 if compact_h else 98
        code_panel = pygame.Rect(margin, 60, content_w, code_h)
        self._draw_panel(code_panel, "ROOM CODE")

        display_code = self.room_code or self.local_room_code or "Waiting for code..."
        pill_text = "[ PUBLIC RELAY ACTIVE ]" if self.tunnel_active else "[ LOCAL LAN ONLY (RELAY OFFLINE) ]"
        pill_col = TEXT_SUCCESS if self.tunnel_active else TEXT_WARN
        pill_rect = self._draw_text(pill_text, code_panel.right - 16, code_panel.y + 12, size=12, color=pill_col, bold=False, align="right")

        copied_main = self.copy_feedback_kind == "MAIN" and now < self.copy_feedback_until
        copy_btn_w = 196 if compact_h else 218
        copy_btn_y = code_panel.y + (34 if compact_h else 38)
        copy_btn_rect = pygame.Rect(code_panel.right - copy_btn_w - 16, copy_btn_y, copy_btn_w, 28 if compact_h else 32)
        self._add_button(
            "btn_copy_code",
            copy_btn_rect,
            "[ COPIED! ]" if copied_main else "[ COPY CODE ]",
            lambda: self._copy_code(display_code, "MAIN"),
            accent=TEXT_SUCCESS if copied_main else TEXT_ACCENT,
            font_size=13,
        )

        # Big room code on left, guaranteed clear of both status badge and copy button
        code_left = code_panel.x + 18
        code_right_limit = min(pill_rect.left, copy_btn_rect.left) - 16
        code_max_w = max(140, code_right_limit - code_left)
        self._draw_text(
            display_code,
            code_left,
            code_panel.y + (16 if compact_h else 18),
            size=20 if compact_h else 24,
            color=TEXT_PRIMARY,
            bold=False,
            max_width=code_max_w,
        )

        # Secondary Local/LAN Code toggle for same-PC 2-window testing
        local_y = code_panel.bottom - (22 if compact_h else 26)
        if self.local_room_code and self.local_room_code != self.room_code:
            local_line = f"LOCAL CODE: {self.local_room_code}" if self.show_local_code else "Same-PC local test code available"
            loc_btn_w = 144
            loc_copy_w = 166
            loc_right_edge = code_panel.right - 16
            if self.show_local_code:
                copied_loc = self.copy_feedback_kind == "LOCAL" and now < self.copy_feedback_until
                self._add_button(
                    "btn_copy_local",
                    pygame.Rect(loc_right_edge - loc_copy_w, local_y - 4, loc_copy_w, 22),
                    "[ COPIED LOCAL! ]" if copied_loc else "[ COPY LOCAL ]",
                    accent=TEXT_SUCCESS if copied_loc else BORDER_DEFAULT,
                    on_click=lambda: self._copy_code(self.local_room_code, "LOCAL"),
                    font_size=11,
                )
                loc_right_edge -= loc_copy_w + 8
            self._add_button(
                "btn_toggle_local",
                pygame.Rect(loc_right_edge - loc_btn_w, local_y - 4, loc_btn_w, 22),
                "[ HIDE LOCAL ]" if self.show_local_code else "[ SHOW LOCAL ]",
                lambda: setattr(self, "show_local_code", not self.show_local_code),
                font_size=11,
            )
            loc_right_edge -= loc_btn_w + 10
            self._draw_text(local_line, code_left, local_y, size=11, color=TEXT_MUTED, bold=False, max_width=max(100, loc_right_edge - code_left))
        else:
            self._draw_text("CTRL+C to copy room code.", code_left, local_y, size=11, color=TEXT_MUTED, bold=False)

        # Two main columns: Players (left) and Match Settings (right)
        body_y = code_panel.bottom + (12 if compact_h else 16)
        body_h = self.win_h - body_y - 80
        left_w = max(360, int(content_w * 0.40))
        right_w = content_w - left_w - 16

        gm = self.lobby_settings.get("gamemode") or protocol.MODE_TILES
        mode_cap = protocol.max_players_for_gamemode(gm)

        def _safe_slot(p: dict[str, Any], fallback: int) -> int:
            raw_s = p.get("slot")
            if isinstance(raw_s, int) and not isinstance(raw_s, bool):
                return raw_s
            return fallback

        max_occ_slot = max((_safe_slot(p, idx) for idx, p in enumerate(self.lobby_players)), default=-1)
        total_slots = min(protocol.MAX_PLAYERS, max(mode_cap, len(self.lobby_players), max_occ_slot + 1))

        players_panel = pygame.Rect(margin, body_y, left_w, body_h)
        self._draw_panel(players_panel, f"PLAYERS ({len(self.lobby_players)}/{mode_cap})")

        slot_map = {_safe_slot(p, idx): p for idx, p in enumerate(self.lobby_players)}
        use_two_cols = total_slots > 5
        if use_two_cols:
            cols = 2
            rows_per_col = (total_slots + 1) // 2
            card_gap_x = 8
            card_gap_y = 6
            card_w = (players_panel.width - 28 - card_gap_x) // cols
            row_h = min(78, max(46, (body_h - 36 - card_gap_y * (rows_per_col - 1)) // rows_per_col))
        else:
            cols = 1
            rows_per_col = total_slots
            card_gap_x = 0
            card_gap_y = 6
            card_w = players_panel.width - 28
            row_h = min(84, max(50, (body_h - 40 - card_gap_y * max(0, total_slots - 1)) // max(1, total_slots)))

        for slot_idx in range(total_slots):
            col_i = slot_idx // rows_per_col if use_two_cols else 0
            row_i = slot_idx % rows_per_col if use_two_cols else slot_idx
            rx = players_panel.x + 14 + col_i * (card_w + card_gap_x)
            ry = players_panel.y + 22 + row_i * (row_h + card_gap_y)
            row_rect = pygame.Rect(rx, ry, card_w, row_h)
            s_meta = slot_info(slot_idx)
            p_data = slot_map.get(slot_idx)
            is_you = bool(p_data and p_data.get("player_id") == self.local_player_id)
            over_cap = slot_idx >= mode_cap

            bg_col = (34, 16, 20) if over_cap else ((20, 28, 38) if is_you else BG_INPUT)
            bd_col = TEXT_ERROR if over_cap else (s_meta["rgb"] if is_you else BORDER_DIM)
            pygame.draw.rect(self.surface, bg_col, row_rect)
            pygame.draw.rect(self.surface, bd_col, row_rect, 2 if (is_you or over_cap) else 1)

            icon_r = 9 if use_two_cols else 11
            icon_x = row_rect.x + (18 if use_two_cols else 24)
            icon_y = row_rect.centery
            text_x = row_rect.x + (36 if use_two_cols else 48)
            if p_data:
                draw_player_shape(
                    self.surface,
                    s_meta["shape"],
                    s_meta["rgb"],
                    icon_x,
                    icon_y,
                    icon_r,
                    outline_rgb=BORDER_BRIGHT,
                    outline_width=2 if is_you else 1,
                )
                uname = str(p_data.get("username", f"P{slot_idx + 1}"))
                if is_you:
                    title_line = f"{uname} (YOU)"
                else:
                    title_line = uname
                role_status = "HOST \u00b7 READY" if p_data.get("is_host") else "GUEST \u00b7 READY"
                role_col = TEXT_SUCCESS if p_data.get("is_host") else TEXT_MUTED
                if use_two_cols:
                    self._draw_text(
                        title_line,
                        text_x,
                        row_rect.y + 7,
                        size=12,
                        color=TEXT_PRIMARY,
                        bold=False,
                        max_width=row_rect.width - 42,
                    )
                    self._draw_text(
                        "HOST" if p_data.get("is_host") else "GUEST",
                        text_x,
                        row_rect.y + 26,
                        size=11,
                        color=role_col,
                        bold=False,
                        max_width=row_rect.width - 42,
                    )
                else:
                    status_r = self._draw_text(
                        role_status,
                        row_rect.right - 12,
                        row_rect.y + 12,
                        size=12,
                        color=role_col,
                        bold=False,
                        align="right",
                    )
                    self._draw_text(
                        title_line,
                        text_x,
                        row_rect.y + 11,
                        size=16,
                        color=TEXT_PRIMARY,
                        bold=False,
                        max_width=max(60, status_r.left - text_x - 8),
                    )
                    self._draw_text(
                        f"{s_meta['color_name']} {s_meta['shape']}",
                        text_x,
                        row_rect.y + 34,
                        size=12,
                        color=s_meta["rgb"],
                        bold=False,
                        max_width=row_rect.width - 60,
                    )
            else:
                draw_player_shape(self.surface, s_meta["shape"], BORDER_DIM, icon_x, icon_y, max(6, icon_r - 2))
                self._draw_text(
                    f"P{slot_idx + 1}: OPEN" if use_two_cols else f"SLOT {slot_idx + 1}: OPEN",
                    text_x,
                    row_rect.centery,
                    size=12 if use_two_cols else 14,
                    color=BORDER_DIM,
                    bold=False,
                    align="midleft",
                )

        # Match Settings Panel
        settings_panel = pygame.Rect(margin + left_w + 16, body_y, right_w, body_h)
        panel_label = "MATCH SETTINGS" if self.is_host else "MATCH SETTINGS (READ-ONLY)"
        self._draw_panel(settings_panel, panel_label)
        self._render_lobby_settings(settings_panel)

        # Bottom Action Bar
        bar_y = self.win_h - 64
        self._add_button(
            "btn_leave_lobby",
            pygame.Rect(margin, bar_y, 196, 44),
            "[ LEAVE ROOM ]",
            self._leave_room,
            accent=TEXT_ERROR,
            font_size=15,
        )

        is_playable = protocol.is_playable_gamemode(gm)
        min_p = protocol.min_players_for_gamemode(gm)
        player_count = len(self.lobby_players)
        can_start = self.is_host and is_playable and (min_p <= player_count <= mode_cap)
        if self.is_host:
            if not is_playable:
                start_label = "[ COMING SOON — UNPLAYABLE ]"
                start_accent = TEXT_WARN
            elif player_count > mode_cap:
                start_label = f"[ MAX {mode_cap} FOR MODE ({player_count}/{mode_cap}) ]"
                start_accent = TEXT_ERROR
            elif can_start:
                start_label = "[ START MATCH ]"
                start_accent = TEXT_SUCCESS
            else:
                start_label = f"[ NEED {min_p}+ PLAYERS ({player_count}/{min_p}) ]"
                start_accent = BORDER_DIM
            self._add_button(
                "btn_start_match",
                pygame.Rect(self.win_w - margin - 370, bar_y, 370, 44),
                start_label,
                self._on_click_start_match,
                enabled=can_start,
                accent=start_accent,
                font_size=14 if not is_playable else 16,
            )
        else:
            wait_rect = pygame.Rect(self.win_w - margin - 360, bar_y, 360, 44)
            pygame.draw.rect(self.surface, BG_PANEL, wait_rect)
            pygame.draw.rect(self.surface, BORDER_DIM, wait_rect, 1)
            self._draw_text("WAITING FOR HOST TO START...", wait_rect.centerx, wait_rect.centery, size=14, color=TEXT_MUTED, bold=False, align="midcenter")

    def _render_lobby_settings(self, rect: pygame.Rect) -> None:
        s = self.lobby_settings
        eff_dev = self.dev_mode or self.lobby_dev_mode
        editable = self.is_host

        clip_rect = pygame.Rect(rect.x + 2, rect.y + 14, max(40, rect.width - 4), max(40, rect.height - 18))
        self._lobby_settings_viewport_rect = clip_rect
        sb_reserve = 16
        x0 = rect.x + 18
        full_w = max(160, rect.width - 36 - sb_reserve)
        label_col_w = min(184, max(124, int(full_w * 0.32)))
        ctrl_x = x0 + label_col_w
        avail_w = max(136, x0 + full_w - ctrl_x)

        # Generous ~2x vertical row spacing with scrollable body
        row_step = 56
        ctrl_h = 34
        dev_h = 30
        dev_step = 50
        gm_gap_x = 10
        gm_gap_y = 10
        gm_row_h = 32

        scroll_px = int(round(max(0.0, min(self._lobby_settings_scroll_max, self._lobby_settings_scroll_y))))
        start_y = clip_rect.y + 10
        y = start_y - scroll_px

        def _add_scrolled_button(
            cid: str,
            btn_rect: pygame.Rect,
            label: str,
            on_click: Callable[[], None],
            enabled: bool = True,
            selected: bool = False,
            accent: tuple[int, int, int] | None = None,
            font_size: int = 13,
            selected_fill: tuple[int, int, int] | None = None,
            selected_text: tuple[int, int, int] | None = None,
            show_selected_carets: bool = False,
        ) -> None:
            if not btn_rect.colliderect(clip_rect):
                return
            hit_rect = btn_rect.clip(clip_rect)
            if hit_rect.height < 4 or hit_rect.width < 4:
                return
            self._add_button(
                cid,
                btn_rect,
                label,
                on_click,
                enabled=enabled,
                selected=selected,
                accent=accent,
                font_size=font_size,
                selected_fill=selected_fill,
                selected_text=selected_text,
                show_selected_carets=show_selected_carets,
            )
            # Clip interactive hit-rect to scroll viewport so scrolled-out edges never intercept clicks
            self.controls[-1].rect = hit_rect

        def _stepper(
            prefix: str,
            cy: int,
            h: int,
            val_text: str,
            border_col: tuple[int, int, int],
            text_col: tuple[int, int, int],
            left_btns: list[tuple[str, str, bool, Callable[[], None]]],
            right_btns: list[tuple[str, str, bool, Callable[[], None]]],
            fsize: int = 12,
        ) -> None:
            btn_w = 44 if (len(left_btns) > 1 or len(right_btns) > 1) else 52
            gap = 6
            lx = ctrl_x
            for suffix, lbl, en, fn in left_btns:
                _add_scrolled_button(f"{prefix}_{suffix}", pygame.Rect(lx, cy, btn_w, h), lbl, fn, enabled=editable and en, font_size=fsize)
                lx += btn_w + gap
            rw_total = sum(btn_w + gap for _ in right_btns)
            v_rect = pygame.Rect(lx, cy, max(64, ctrl_x + avail_w - lx - rw_total), h)
            pygame.draw.rect(self.surface, BG_INPUT, v_rect)
            pygame.draw.rect(self.surface, border_col, v_rect, 1)
            self._draw_text(val_text, v_rect.centerx, v_rect.centery, size=fsize + 1, color=text_col, bold=False, align="midcenter", max_width=v_rect.width - 6)
            rx = v_rect.right + gap
            for suffix, lbl, en, fn in right_btns:
                _add_scrolled_button(f"{prefix}_{suffix}", pygame.Rect(rx, cy, btn_w, h), lbl, fn, enabled=editable and en, font_size=fsize)
                rx += btn_w + gap

        old_clip = self.surface.get_clip()
        self.surface.set_clip(clip_rect)
        try:
            # 1. Scalable 5-Gamemode Grid (2 columns x 3 rows)
            self._draw_text("GAMEMODE:", x0, y, size=13, color=TEXT_MUTED, bold=False)
            y += 22
            gm = s.get("gamemode", protocol.MODE_TILES)
            over_tiles_cap = len(self.lobby_players) > protocol.TILES_MAX_PLAYERS
            gm_col_w = (full_w - gm_gap_x) // 2
            for idx, meta in enumerate(protocol.GAMEMODE_CATALOG):
                col_i = idx % 2
                row_i = idx // 2
                bx_gm = x0 + col_i * (gm_col_w + gm_gap_x)
                by_gm = y + row_i * (gm_row_h + gm_gap_y)
                mid = meta["id"]
                playable = bool(meta["playable"])
                selected = gm == mid
                if mid == protocol.MODE_TILES and over_tiles_cap:
                    lbl = "TILES (MAX 6)"
                elif playable:
                    lbl = meta["name"]
                else:
                    lbl = f"{meta['name']} [SOON]"
                accent: tuple[int, int, int] | None = None
                if mid == protocol.MODE_TILES and over_tiles_cap and selected:
                    accent = TEXT_WARN
                elif not playable:
                    accent = TEXT_WARN if selected else TEXT_MUTED
                _add_scrolled_button(
                    _GAMEMODE_CIDS.get(mid, f"set_gm_{mid.lower()}"),
                    pygame.Rect(bx_gm, by_gm, gm_col_w, gm_row_h),
                    lbl,
                    lambda target_id=mid: self._update_setting(gamemode=target_id),
                    enabled=editable,
                    selected=selected,
                    accent=accent,
                    font_size=11 if not playable else 12,
                )
            gm_rows = (len(protocol.GAMEMODE_CATALOG) + 1) // 2
            y += gm_rows * (gm_row_h + gm_gap_y) + 14

            # Unplayable mode -> show clean Coming Soon brief instead of inapplicable settings
            if not protocol.is_playable_gamemode(gm):
                gm_meta = next((m for m in protocol.GAMEMODE_CATALOG if m["id"] == gm), None)
                mode_title = gm_meta["name"] if gm_meta else str(gm)
                mode_summary = gm_meta["summary"] if gm_meta else "Coming soon."
                card_h = 132
                card_rect = pygame.Rect(x0, y, full_w, card_h)
                pygame.draw.rect(self.surface, (28, 24, 12), card_rect)
                pygame.draw.rect(self.surface, TEXT_WARN, card_rect, 1)
                self._draw_text(
                    f"[ COMING SOON ]  {mode_title}",
                    card_rect.x + 14,
                    card_rect.y + 14,
                    size=14,
                    color=TEXT_WARN,
                    bold=False,
                    max_width=card_rect.width - 28,
                )
                self._draw_text(
                    mode_summary,
                    card_rect.x + 14,
                    card_rect.y + 42,
                    size=13,
                    color=TEXT_PRIMARY,
                    bold=False,
                    max_width=card_rect.width - 28,
                )
                self._draw_text(
                    "Unplayable in this build — gameplay rules coming soon.",
                    card_rect.x + 14,
                    card_rect.y + 68,
                    size=12,
                    color=TEXT_MUTED,
                    bold=False,
                    max_width=card_rect.width - 28,
                )
                self._draw_text(
                    "Select a playable gamemode above to start a match.",
                    card_rect.x + 14,
                    card_rect.y + 96,
                    size=12,
                    color=TEXT_ACCENT,
                    bold=False,
                    max_width=card_rect.width - 28,
                )
                y += card_h + 10
            else:
                # Ground Defense: Difficulty row first (no Match Timer or Fruit Waves)
                if gm == protocol.MODE_GROUND:
                    gd_diff = str(s.get("gd_difficulty", protocol.GD_DIFF_MEDIUM)).upper()
                    is_insane = gd_diff == protocol.GD_DIFF_INSANE
                    self._draw_text("DIFFICULTY:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft")
                    df_w = (avail_w - 12) // 3
                    for idx_d, (d_id, d_cid) in enumerate((
                        (protocol.GD_DIFF_EASY, "set_gd_diff_easy"),
                        (protocol.GD_DIFF_MEDIUM, "set_gd_diff_medium"),
                    )):
                        d_sel = gd_diff == d_id
                        d_theme = gd_difficulty_theme(d_id)
                        _add_scrolled_button(
                            d_cid,
                            pygame.Rect(ctrl_x + idx_d * (df_w + 6), y, df_w, ctrl_h),
                            d_id,
                            lambda target_d=d_id: self._update_setting(gd_difficulty=target_d),
                            enabled=editable,
                            selected=d_sel,
                            accent=d_theme["border"] if d_sel else None,
                            font_size=12,
                            selected_fill=d_theme["fill"] if d_sel else None,
                            selected_text=d_theme["text"] if d_sel else None,
                            show_selected_carets=True,
                        )

                    # 3rd button: HARD (red) or INSANE (purple) + host-only hover top-right '+' / '-' toggle
                    rect3 = pygame.Rect(ctrl_x + 2 * (df_w + 6), y, avail_w - 2 * (df_w + 6), ctrl_h)
                    diff3_active = protocol.GD_DIFF_INSANE if is_insane else protocol.GD_DIFF_HARD
                    sel3 = gd_diff in (protocol.GD_DIFF_HARD, protocol.GD_DIFF_INSANE)
                    theme3 = gd_difficulty_theme(diff3_active)
                    _add_scrolled_button(
                        "set_gd_diff_hard",
                        rect3,
                        diff3_active,
                        lambda ins=is_insane: (None if ins else self._update_setting(gd_difficulty=protocol.GD_DIFF_HARD)),
                        enabled=editable,
                        selected=sel3,
                        accent=theme3["border"] if sel3 else None,
                        font_size=12,
                        selected_fill=theme3["fill"] if sel3 else None,
                        selected_text=theme3["text"] if sel3 else None,
                        show_selected_carets=True,
                    )

                    if editable and rect3.colliderect(clip_rect):
                        badge_sz = 18
                        corner_rect = pygame.Rect(rect3.right - badge_sz, rect3.y, badge_sz, badge_sz)
                        hit3 = rect3.clip(clip_rect)
                        corner_hit = corner_rect.clip(clip_rect)
                        if corner_hit.width >= 4 and corner_hit.height >= 4 and (
                            hit3.collidepoint(self.mouse_pos)
                            or corner_hit.collidepoint(self.mouse_pos)
                        ):
                            c_hov = corner_hit.collidepoint(self.mouse_pos)
                            if is_insane:
                                c_border = (250, 204, 21)
                                c_fill = (60, 46, 12) if c_hov else (43, 33, 8)
                                c_sym_col = (253, 224, 71)
                                c_action = lambda: self._update_setting(gd_difficulty=protocol.GD_DIFF_HARD)
                            else:
                                c_border = (148, 163, 184)
                                c_fill = (24, 28, 36) if c_hov else (12, 13, 16)
                                c_sym_col = (203, 213, 225)
                                c_action = lambda: self._update_setting(gd_difficulty=protocol.GD_DIFF_INSANE)
                            pygame.draw.rect(self.surface, c_fill, corner_rect)
                            pygame.draw.rect(self.surface, c_border, corner_rect, 2)
                            ccx, ccy = corner_rect.centerx, corner_rect.centery
                            # Crisp pixel-centered '+' symbol (always '+', grey on HARD -> golden on INSANE)
                            pygame.draw.line(self.surface, c_sym_col, (ccx - 4, ccy), (ccx + 4, ccy), 2)
                            pygame.draw.line(self.surface, c_sym_col, (ccx, ccy - 4), (ccx, ccy + 4), 2)
                            # Appended AFTER set_gd_diff_hard so reversed(self.controls) hits corner toggle FIRST
                            self.controls.append(
                                UIControl(
                                    cid="set_gd_diff_insane_toggle",
                                    rect=corner_hit,
                                    kind="button",
                                    enabled=True,
                                    on_activate=c_action,
                                )
                            )
                    y += row_step

                # 2. Maze Size
                if gm == protocol.MODE_GROUND:
                    min_g, max_g = (protocol.GD_MIN_GRID, 100) if eff_dev else (protocol.GD_MIN_GRID, 50)
                    g_val = max(min_g, int(s.get("grid_size", protocol.GD_MIN_GRID)))
                else:
                    min_g, max_g = (10, 100) if eff_dev else (20, 50)
                    g_val = int(s.get("grid_size", 25))
                self._draw_text("MAZE SIZE:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft")
                if eff_dev:
                    _stepper(
                        "set_g", y, ctrl_h, f"{g_val} x {g_val}", BORDER_DIM, TEXT_PRIMARY,
                        [("m10", "-10", g_val > min_g, lambda: self._update_setting(grid_size=max(min_g, g_val - 10))),
                         ("m5", "-5", g_val > min_g, lambda: self._update_setting(grid_size=max(min_g, g_val - 5)))],
                        [("p5", "+5", g_val < max_g, lambda: self._update_setting(grid_size=min(max_g, g_val + 5))),
                         ("p10", "+10", g_val < max_g, lambda: self._update_setting(grid_size=min(max_g, g_val + 10)))],
                        fsize=12,
                    )
                else:
                    _stepper(
                        "set_g", y, ctrl_h, f"{g_val} x {g_val}", BORDER_DIM, TEXT_PRIMARY,
                        [("m5", "-5", g_val > min_g, lambda: self._update_setting(grid_size=max(min_g, g_val - 5)))],
                        [("p5", "+5", g_val < max_g, lambda: self._update_setting(grid_size=min(max_g, g_val + 5)))],
                        fsize=13,
                    )
                y += row_step

                # 3. Wall Density
                d_mode = s.get("density_mode", protocol.DENSITY_SPARSE)
                c_dens = int(s.get("custom_density", 35))
                self._draw_text("WALL DENSITY:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft")
                if eff_dev or d_mode == protocol.DENSITY_CUSTOM:
                    dw = (avail_w - 12) // 3
                    _add_scrolled_button("set_d_sparse", pygame.Rect(ctrl_x, y, dw, ctrl_h), "SPARSE", lambda: self._update_setting(density_mode=protocol.DENSITY_SPARSE), enabled=editable, selected=(d_mode == protocol.DENSITY_SPARSE), font_size=12)
                    _add_scrolled_button("set_d_dense", pygame.Rect(ctrl_x + dw + 6, y, dw, ctrl_h), "DENSE", lambda: self._update_setting(density_mode=protocol.DENSITY_DENSE), enabled=editable, selected=(d_mode == protocol.DENSITY_DENSE), font_size=12)
                    _add_scrolled_button("set_d_custom", pygame.Rect(ctrl_x + (dw + 6) * 2, y, avail_w - (dw + 6) * 2, ctrl_h), f"CUSTOM {c_dens}%", lambda: self._update_setting(density_mode=protocol.DENSITY_CUSTOM), enabled=editable and eff_dev, selected=(d_mode == protocol.DENSITY_CUSTOM), accent=TEXT_WARN if d_mode == protocol.DENSITY_CUSTOM else None, font_size=12)
                else:
                    dw = (avail_w - 8) // 2
                    _add_scrolled_button("set_d_sparse", pygame.Rect(ctrl_x, y, dw, ctrl_h), "SPARSE (30-35%)", lambda: self._update_setting(density_mode=protocol.DENSITY_SPARSE), enabled=editable, selected=(d_mode == protocol.DENSITY_SPARSE), font_size=12)
                    _add_scrolled_button("set_d_dense", pygame.Rect(ctrl_x + dw + 8, y, avail_w - dw - 8, ctrl_h), "DENSE (50-70%)", lambda: self._update_setting(density_mode=protocol.DENSITY_DENSE), enabled=editable, selected=(d_mode == protocol.DENSITY_DENSE), font_size=12)
                y += row_step

                if (eff_dev or d_mode == protocol.DENSITY_CUSTOM) and d_mode == protocol.DENSITY_CUSTOM:
                    self._draw_text("CUSTOM %:", x0, y + dev_h // 2, size=12, color=TEXT_WARN, bold=False, align="midleft")
                    _stepper(
                        "set_cd", y, dev_h, f"{c_dens}% WALLS", TEXT_WARN, TEXT_WARN,
                        [("m5", "-5%", c_dens > 5, lambda: self._update_setting(custom_density=max(5, c_dens - 5))),
                         ("m1", "-1%", c_dens > 5, lambda: self._update_setting(custom_density=max(5, c_dens - 1)))],
                        [("p1", "+1%", c_dens < 85, lambda: self._update_setting(custom_density=min(85, c_dens + 1))),
                         ("p5", "+5%", c_dens < 85, lambda: self._update_setting(custom_density=min(85, c_dens + 5)))],
                        fsize=11,
                    )
                    y += dev_step

                # Dev-only Maze Generator toggle across all 3 playable gamemodes (V1 default, V2 experimental)
                if eff_dev and gm in (protocol.MODE_TILES, protocol.MODE_ESCAPE, protocol.MODE_GROUND):
                    cur_mg = str(s.get("maze_gen", protocol.MAZE_GEN_V1)).upper()
                    self._draw_text("MAZE GEN:", x0, y + dev_h // 2, size=12, color=TEXT_WARN, bold=False, align="midleft")
                    mg_w = (avail_w - 8) // 2
                    _add_scrolled_button(
                        "btn_maze_gen_v1",
                        pygame.Rect(ctrl_x, y, mg_w, dev_h),
                        "[ V1 ]",
                        lambda: self._update_setting(maze_gen=protocol.MAZE_GEN_V1),
                        enabled=editable,
                        selected=(cur_mg == protocol.MAZE_GEN_V1),
                        accent=TEXT_WARN if cur_mg == protocol.MAZE_GEN_V1 else None,
                        font_size=12,
                    )
                    _add_scrolled_button(
                        "btn_maze_gen_v2",
                        pygame.Rect(ctrl_x + mg_w + 8, y, avail_w - mg_w - 8, dev_h),
                        "[ V2 (EXP) ]",
                        lambda: self._update_setting(maze_gen=protocol.MAZE_GEN_V2),
                        enabled=editable,
                        selected=(cur_mg == protocol.MAZE_GEN_V2),
                        accent=TEXT_WARN if cur_mg == protocol.MAZE_GEN_V2 else None,
                        font_size=12,
                    )
                    y += dev_step

                # Ground Defense ends with NEUTRAL FLAGS presets (LOW / NORMAL / HIGH scaled by Maze Size)
                if gm == protocol.MODE_GROUND:
                    cur_preset = str(s.get("gd_neutral_preset", protocol.GD_NEUTRAL_NORMAL)).upper()
                    if cur_preset not in protocol.GD_NEUTRAL_PRESETS:
                        cur_preset = protocol.GD_NEUTRAL_NORMAL
                    self._draw_text("NEUTRAL FLAGS:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft", max_width=label_col_w - 6)
                    nf_w = (avail_w - 12) // 3
                    for idx_p, (p_id, p_cid) in enumerate((
                        (protocol.GD_NEUTRAL_LOW, "set_gd_nf_low"),
                        (protocol.GD_NEUTRAL_NORMAL, "set_gd_nf_normal"),
                        (protocol.GD_NEUTRAL_HIGH, "set_gd_nf_high"),
                    )):
                        cnt = protocol.gd_neutral_flag_count(g_val, p_id)
                        btn_w_p = (avail_w - (nf_w + 6) * 2) if idx_p == 2 else nf_w
                        _add_scrolled_button(
                            p_cid,
                            pygame.Rect(ctrl_x + idx_p * (nf_w + 6), y, btn_w_p, ctrl_h),
                            f"{p_id} ({cnt})",
                            lambda target_p=p_id, target_c=cnt: self._update_setting(gd_neutral_preset=target_p, gd_neutral_pois=target_c),
                            enabled=editable,
                            selected=(cur_preset == p_id),
                            font_size=11,
                        )
                    y += row_step
                else:
                    # 4. Match Timer (1m..5m)
                    dur = int(s.get("duration_sec", 120))
                    self._draw_text("MATCH TIMER:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft")
                    tw = (avail_w - 24) // 5
                    for idx, mins in enumerate((1, 2, 3, 4, 5)):
                        sec_val = mins * 60
                        _add_scrolled_button(
                            f"set_t_{mins}",
                            pygame.Rect(ctrl_x + idx * (tw + 6), y, tw, ctrl_h),
                            f"{mins}m",
                            lambda v=sec_val: self._update_setting(duration_sec=v),
                            enabled=editable,
                            selected=(dur == sec_val),
                            font_size=12,
                        )
                    y += row_step

                    # 5. Tiles Coloring Specific Options (Fruit Waves + Take Over Tiles)
                    if gm == protocol.MODE_TILES:
                        resp = bool(s.get("respawn_fruits", False))
                        self._draw_text("FRUIT WAVES:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft")
                        chk_label = "[x] RESPAWNABLE FRUITS (5 WAVES)" if resp else "[ ] RESPAWNABLE FRUITS (OFF)"
                        _add_scrolled_button(
                            "set_respawn",
                            pygame.Rect(ctrl_x, y, avail_w, ctrl_h),
                            chk_label,
                            lambda: self._update_setting(respawn_fruits=not resp),
                            enabled=editable,
                            selected=resp,
                            font_size=12,
                        )
                        y += row_step

                        # TAKE OVER TILES: [ OFF ] [ ON ] host toggle
                        takeover = bool(s.get("takeover_tiles", False))
                        self._draw_text("TAKE OVER TILES:", x0, y + ctrl_h // 2, size=13, color=TEXT_MUTED, bold=False, align="midleft", max_width=label_col_w - 6)
                        to_w = (avail_w - 8) // 2
                        _add_scrolled_button(
                            "set_takeover_off",
                            pygame.Rect(ctrl_x, y, to_w, ctrl_h),
                            "[ OFF ]",
                            lambda: self._update_setting(takeover_tiles=False),
                            enabled=editable,
                            selected=(not takeover),
                            font_size=12,
                        )
                        _add_scrolled_button(
                            "set_takeover_on",
                            pygame.Rect(ctrl_x + to_w + 8, y, avail_w - to_w - 8, ctrl_h),
                            "[ ON ]",
                            lambda: self._update_setting(takeover_tiles=True),
                            enabled=editable,
                            selected=takeover,
                            accent=TEXT_SUCCESS if takeover else None,
                            font_size=12,
                        )
                        y += row_step

                        if resp and eff_dev:
                            iv = int(s.get("respawn_interval_sec", 20))
                            self._draw_text("WAVE INTERVAL:", x0, y + dev_h // 2, size=12, color=TEXT_WARN, bold=False, align="midleft")
                            _stepper(
                                "set_iv", y, dev_h, format_interval_label(iv), TEXT_WARN, TEXT_WARN,
                                [("m30", "-30s", iv > 10, lambda: self._update_setting(respawn_interval_sec=max(10, iv - 30))),
                                 ("m10", "-10s", iv > 10, lambda: self._update_setting(respawn_interval_sec=max(10, iv - 10)))],
                                [("p10", "+10s", iv < 300, lambda: self._update_setting(respawn_interval_sec=min(300, iv + 10))),
                                 ("p30", "+30s", iv < 300, lambda: self._update_setting(respawn_interval_sec=min(300, iv + 30)))],
                                fsize=11,
                            )
                            y += dev_step

                            fpw = int(s.get("fruits_per_wave", 1))
                            self._draw_text("FRUITS / WAVE:", x0, y + dev_h // 2, size=12, color=TEXT_WARN, bold=False, align="midleft")
                            _stepper(
                                "set_fpw", y, dev_h, f"{fpw} / WAVE", TEXT_WARN, TEXT_WARN,
                                [("m1", "-1", fpw > 1, lambda: self._update_setting(fruits_per_wave=max(1, fpw - 1)))],
                                [("p1", "+1", fpw < 10, lambda: self._update_setting(fruits_per_wave=min(10, fpw + 1)))],
                                fsize=11,
                            )
                            y += dev_step
                    else:
                        info_y = y + 4
                        self._draw_text("MODE BRIEF:", x0, info_y, size=13, color=TEXT_MUTED, bold=False)
                        self._draw_text("All players spawn on BLUE start tile.", ctrl_x, info_y, size=13, color=protocol.START_TILE_RGB, bold=False, max_width=avail_w)
                        self._draw_text("Race to GREEN exit; fastest hidden time wins.", ctrl_x, info_y + 24, size=13, color=protocol.EXIT_TILE_RGB, bold=False, max_width=avail_w)
                        y += 56
        finally:
            self.surface.set_clip(old_clip)

        # Compute scroll bounds and draw clean thin vertical scrollbar when content overflows
        content_h = max(0, (y + scroll_px) - start_y + 12)
        self._lobby_settings_scroll_max = max(0.0, float(content_h - clip_rect.height))
        if self._lobby_settings_scroll_y > self._lobby_settings_scroll_max:
            self._lobby_settings_scroll_y = self._lobby_settings_scroll_max

        if self._lobby_settings_scroll_max > 0.0:
            track_w = 8
            track_rect = pygame.Rect(rect.right - track_w - 6, clip_rect.y + 4, track_w, max(24, clip_rect.height - 8))
            self._lobby_settings_sb_track_rect = track_rect
            thumb_h = max(28, int(round(track_rect.height * (clip_rect.height / max(float(clip_rect.height + 1), float(content_h))))))
            thumb_h = min(track_rect.height, thumb_h)
            travel = max(0, track_rect.height - thumb_h)
            frac = self._lobby_settings_scroll_y / max(1.0, self._lobby_settings_scroll_max)
            thumb_y = track_rect.y + int(round(travel * frac))
            thumb_rect = pygame.Rect(track_rect.x, thumb_y, track_rect.width, thumb_h)
            self._lobby_settings_sb_thumb_rect = thumb_rect

            pygame.draw.rect(self.surface, BG_INPUT, track_rect)
            pygame.draw.rect(self.surface, BORDER_DIM, track_rect, 1)
            thumb_hov = self._lobby_settings_dragging_sb or thumb_rect.inflate(4, 2).collidepoint(self.mouse_pos)
            pygame.draw.rect(self.surface, TEXT_ACCENT if thumb_hov else BORDER_DEFAULT, thumb_rect)
        else:
            self._lobby_settings_sb_track_rect = pygame.Rect(0, 0, 0, 0)
            self._lobby_settings_sb_thumb_rect = pygame.Rect(0, 0, 0, 0)

    def _on_click_start_match(self) -> None:
        if self.client is not None and self.is_host:
            if not protocol.is_playable_gamemode(self.lobby_settings.get("gamemode", "")):
                return
            try:
                self.client.send_start_game()
            except Exception as exc:
                self._show_toast(str(exc))

    def _on_click_abort_game(self) -> None:
        if self.client is not None and self.is_host:
            self._clear_held_inputs()
            try:
                self.client.send_abort_game()
            except Exception as exc:
                self._show_toast(str(exc))

    # ------------------------------------------------------------------
    # Camera Transform & Minimap Overlay (All Playable Modes)
    # ------------------------------------------------------------------

    def _compute_camera_transform(
        self,
        bx: int,
        by: int,
        board_px: int,
        hud_bottom: int,
        n: int,
        me: dict[str, Any] | None,
        now: float,
    ) -> tuple[int, int, int, float, pygame.Rect]:
        if self._cam_last_ts is None:
            dt = 0.0
        else:
            dt = max(0.0, min(0.1, now - self._cam_last_ts))
        self._cam_last_ts = now

        cam_cfg = self.user_settings["camera"]
        max_z = float(cam_cfg.get("max_zoom", 4.0))
        normal_zoom = 1.0 if self._cam_mode == "full_maze" else max(1.0, min(max_z, float(self._cam_zoom)))

        # Ground Defense guided tutorial camera override + smooth restore
        if self.gamemode == protocol.MODE_GROUND and (self._gd_tutorial_active or self._gd_tutorial_restoring):
            if self._gd_tutorial_active:
                slide = GD_TUTORIAL_SLIDES[max(0, min(len(GD_TUTORIAL_SLIDES) - 1, self._gd_tutorial_slide_idx))]
                tx, ty, target_z = self._resolve_gd_tutorial_target(slide, n, me, now)
                if not self._gd_tutorial_cam_initialized:
                    self._gd_tutorial_cam_x = self._cam_x if self._cam_initialized else (n / 2.0)
                    self._gd_tutorial_cam_y = self._cam_y if self._cam_initialized else (n / 2.0)
                    self._gd_tutorial_cam_zoom = normal_zoom
                    self._gd_tutorial_cam_initialized = True
                alpha = 1.0 - math.exp(-dt * GD_TUTORIAL_CAMERA_PAN_SPEED) if dt > 0.0 else 0.0
                if alpha > 0.0:
                    self._gd_tutorial_cam_x += (tx - self._gd_tutorial_cam_x) * alpha
                    self._gd_tutorial_cam_y += (ty - self._gd_tutorial_cam_y) * alpha
                    self._gd_tutorial_cam_zoom += (target_z - self._gd_tutorial_cam_zoom) * alpha
                eff_zoom = max(1.0, self._gd_tutorial_cam_zoom)
                self._cam_x = self._gd_tutorial_cam_x
                self._cam_y = self._gd_tutorial_cam_y
                self._cam_initialized = True
                if str(slide.get("kind", "")) == "outro" and eff_zoom <= 1.005:
                    vp = pygame.Rect(bx, by, board_px, board_px)
                    self._last_viewport_rect = vp
                    self._last_cam_transform = (bx, by, board_px, 1.0)
                    return (bx, by, board_px, 1.0, vp)
                vp = pygame.Rect(0, hud_bottom, self.win_w, max(120, self.win_h - hud_bottom))
                self._last_viewport_rect = vp
                scaled_px = max(board_px, int(round(board_px * eff_zoom)))
                draw_bx = int(round(vp.centerx - (self._gd_tutorial_cam_x / n) * scaled_px))
                draw_by = int(round(vp.centery - (self._gd_tutorial_cam_y / n) * scaled_px))
                self._last_cam_transform = (draw_bx, draw_by, scaled_px, eff_zoom)
                return (draw_bx, draw_by, scaled_px, eff_zoom, vp)
            else:
                if me is not None and normal_zoom > 1.001:
                    pred_x, pred_y = self._predicted_local_pos(me, now)
                    tx, ty = float(pred_x) + 0.5, float(pred_y) + 0.5
                else:
                    tx, ty = n / 2.0, n / 2.0
                alpha = 1.0 - math.exp(-dt * GD_TUTORIAL_CAMERA_PAN_SPEED) if dt > 0.0 else 0.0
                if alpha > 0.0:
                    self._gd_tutorial_cam_x += (tx - self._gd_tutorial_cam_x) * alpha
                    self._gd_tutorial_cam_y += (ty - self._gd_tutorial_cam_y) * alpha
                    self._gd_tutorial_cam_zoom += (normal_zoom - self._gd_tutorial_cam_zoom) * alpha
                if (
                    abs(self._gd_tutorial_cam_zoom - normal_zoom) < 0.015
                    and math.hypot(self._gd_tutorial_cam_x - tx, self._gd_tutorial_cam_y - ty) < 0.05
                ):
                    self._gd_tutorial_restoring = False
                    self._gd_tutorial_cam_initialized = False
                    self._cam_x = tx
                    self._cam_y = ty
                else:
                    eff_zoom = max(1.0, self._gd_tutorial_cam_zoom)
                    self._cam_x = self._gd_tutorial_cam_x
                    self._cam_y = self._gd_tutorial_cam_y
                    self._cam_initialized = True
                    vp = pygame.Rect(0, hud_bottom, self.win_w, max(120, self.win_h - hud_bottom))
                    self._last_viewport_rect = vp
                    scaled_px = max(board_px, int(round(board_px * eff_zoom)))
                    draw_bx = int(round(vp.centerx - (self._gd_tutorial_cam_x / n) * scaled_px))
                    draw_by = int(round(vp.centery - (self._gd_tutorial_cam_y / n) * scaled_px))
                    self._last_cam_transform = (draw_bx, draw_by, scaled_px, eff_zoom)
                    return (draw_bx, draw_by, scaled_px, eff_zoom, vp)

        eff_zoom = normal_zoom

        if eff_zoom <= 1.001 or me is None:
            self._cam_x = n / 2.0
            self._cam_y = n / 2.0
            self._cam_initialized = False
            vp = pygame.Rect(bx, by, board_px, board_px)
            self._last_viewport_rect = vp
            self._last_cam_transform = (bx, by, board_px, 1.0)
            return (bx, by, board_px, 1.0, vp)

        # Full-viewport zoomed arena below top HUD bar (eliminates side black voids)
        vp = pygame.Rect(0, hud_bottom, self.win_w, max(120, self.win_h - hud_bottom))
        self._last_viewport_rect = vp

        # True Center: target player's predicted tile center without clamping to maze corners
        pred_x, pred_y = self._predicted_local_pos(me, now)
        tx = float(pred_x) + 0.5
        ty = float(pred_y) + 0.5
        smooth = bool(cam_cfg.get("smooth_follow", True))
        if not self._cam_initialized or not smooth:
            self._cam_x = tx
            self._cam_y = ty
            self._cam_initialized = True
        elif dt > 0.0:
            alpha = 1.0 - math.exp(-12.0 * dt)
            self._cam_x += (tx - self._cam_x) * alpha
            self._cam_y += (ty - self._cam_y) * alpha
            if abs(tx - self._cam_x) < 1e-4:
                self._cam_x = tx
            if abs(ty - self._cam_y) < 1e-4:
                self._cam_y = ty

        scaled_px = max(board_px, int(round(board_px * eff_zoom)))
        draw_bx = int(round(vp.centerx - (self._cam_x / n) * scaled_px))
        draw_by = int(round(vp.centery - (self._cam_y / n) * scaled_px))
        self._last_cam_transform = (draw_bx, draw_by, scaled_px, eff_zoom)
        return (draw_bx, draw_by, scaled_px, eff_zoom, vp)

    def _render_minimap(
        self,
        viewport_rect: pygame.Rect,
        draw_bx: int,
        draw_by: int,
        scaled_px: int,
        eff_zoom: float,
        n: int,
        now: float = 0.0,
        right_edge_x: int | None = None,
        mm_size: int | None = None,
    ) -> None:
        if self._cam_mode != "lock_player" or eff_zoom <= 1.4 or n <= 0 or scaled_px <= 0:
            self._last_minimap_rect = pygame.Rect(0, 0, 0, 0)
            return

        if mm_size is not None:
            mm_px = max(72, int(mm_size))
        else:
            mm_px = max(92, min(156, int(min(viewport_rect.width, viewport_rect.height) * 0.24)))
        rx = (self.win_w - 16) if right_edge_x is None else right_edge_x
        mm_rect = pygame.Rect(rx - mm_px, self.win_h - 14 - mm_px, mm_px, mm_px)
        self._last_minimap_rect = mm_rect

        scale = mm_px / float(n)
        dot_px = max(1, int(math.ceil(scale)))
        bg_key = (self.gamemode, n, mm_px)
        need_rebuild = (
            self._mm_bg_surf is None
            or self._mm_bg_key != bg_key
            or (self._mm_dirty and (now - self._mm_bg_last_t) >= 0.10)
        )
        if need_rebuild:
            bg_surf = pygame.Surface((mm_px, mm_px), pygame.SRCALPHA)
            bg_surf.fill((8, 10, 14, 232))
            if self.gamemode == protocol.MODE_TILES:
                for (tx, ty), slot in self.painted.items():
                    if 0 <= tx < n and 0 <= ty < n:
                        col = DIM_SLOT_COLORS.get(slot, DIM_SLOT_COLORS[0])
                        bg_surf.fill((*col, 220), pygame.Rect(int(tx * scale), int(ty * scale), dot_px, dot_px))
            elif self.gamemode == protocol.MODE_ESCAPE:
                if self.start_tile is not None:
                    sx, sy = self.start_tile
                    bg_surf.fill((*protocol.START_TILE_RGB, 240), pygame.Rect(int(sx * scale), int(sy * scale), max(3, dot_px), max(3, dot_px)))
                if self.exit_tile is not None:
                    ex, ey = self.exit_tile
                    bg_surf.fill((*protocol.EXIT_TILE_RGB, 240), pygame.Rect(int(ex * scale), int(ey * scale), max(3, dot_px), max(3, dot_px)))
            elif self.gamemode == protocol.MODE_GROUND:
                for tx, ty in self.gd_ally_tiles:
                    if 0 <= tx < n and 0 <= ty < n:
                        bg_surf.fill((*gd_gfx.GD_ALLY_TILE_RGB, 220), pygame.Rect(int(tx * scale), int(ty * scale), dot_px, dot_px))
                for tx, ty in self.gd_enemy_tiles:
                    if 0 <= tx < n and 0 <= ty < n:
                        bg_surf.fill((*gd_gfx.GD_ENEMY_GREEN_BASE, 220), pygame.Rect(int(tx * scale), int(ty * scale), dot_px, dot_px))
                for poi in self.gd_pois:
                    if not isinstance(poi, dict):
                        continue
                    gx, gy = int(poi.get("x", -1)), int(poi.get("y", -1))
                    if 0 <= gx < n and 0 <= gy < n:
                        owner = str(poi.get("owner", "NEUTRAL")).upper()
                        pcol = gd_gfx.GD_HAZARD_ALLY_RGB if owner == "ALLY" else (gd_gfx.GD_HAZARD_ENEMY_RGB if owner == "ENEMY" else gd_gfx.GD_HAZARD_NEUTRAL_RGB)
                        pr = max(2, int(round(scale * 1.1)))
                        pygame.draw.rect(bg_surf, (*pcol, 245), pygame.Rect(int(gx * scale) - pr // 2, int(gy * scale) - pr // 2, pr + 1, pr + 1))
            self._mm_bg_surf = bg_surf
            self._mm_bg_key = bg_key
            self._mm_bg_last_t = now
            self._mm_dirty = False

        assert self._mm_bg_surf is not None
        self.surface.blit(self._mm_bg_surf, mm_rect.topleft)

        old_clip = self.surface.get_clip()
        self.surface.set_clip(mm_rect)
        try:
            # Players (60 FPS live dots)
            for p in self.game_players:
                if self.gamemode == protocol.MODE_ESCAPE and p.get("escaped"):
                    continue
                is_you = p.get("player_id") == self.local_player_id
                if is_you:
                    px, py = self._predicted_local_pos(p, now)
                else:
                    px, py = int(p.get("x", -1)), int(p.get("y", -1))
                if not (0 <= px < n and 0 <= py < n):
                    continue
                s_meta = slot_info(int(p.get("slot", 0)))
                mx_p = mm_rect.x + int(round((px + 0.5) * scale))
                my_p = mm_rect.y + int(round((py + 0.5) * scale))
                if is_you:
                    pygame.draw.circle(self.surface, BORDER_BRIGHT, (mx_p, my_p), 4)
                    pygame.draw.circle(self.surface, s_meta["rgb"], (mx_p, my_p), 2)
                else:
                    pygame.draw.circle(self.surface, s_meta["rgb"], (mx_p, my_p), 2)

            # Yellow viewport rectangle matching the active rectangular/square viewport
            vx0 = mm_rect.x + int(round(((viewport_rect.left - draw_bx) / float(scaled_px)) * mm_px))
            vy0 = mm_rect.y + int(round(((viewport_rect.top - draw_by) / float(scaled_px)) * mm_px))
            vw = max(4, int(round((viewport_rect.width / float(scaled_px)) * mm_px)))
            vh = max(4, int(round((viewport_rect.height / float(scaled_px)) * mm_px)))
            vp_r = pygame.Rect(vx0, vy0, vw, vh).clip(mm_rect)
            if vp_r.width >= 2 and vp_r.height >= 2:
                pygame.draw.rect(self.surface, TEXT_WARN, vp_r, 2)
        finally:
            self.surface.set_clip(old_clip)

        pygame.draw.rect(self.surface, BORDER_DEFAULT, mm_rect, 1)

    # ------------------------------------------------------------------
    # Screen 3: In-Game Stationary / Zoomable Top-Down Maze View
    # ------------------------------------------------------------------

    def _render_game(self, now: float) -> None:
        if self.gamemode == protocol.MODE_GROUND:
            self._render_game_ground_defense(now)
            return
        me = self._local_game_player()
        local_escaped = bool(self.gamemode == protocol.MODE_ESCAPE and me and me.get("escaped"))

        top_y = 8
        # Escape Master requirement: bold green ESCAPED at very top + smaller yellow Waiting for other players directly below
        if local_escaped:
            banner_rect = pygame.Rect(16, top_y, self.win_w - 32, 54)
            pygame.draw.rect(self.surface, (12, 28, 18), banner_rect)
            pygame.draw.rect(self.surface, protocol.EXIT_TILE_RGB, banner_rect, 2)
            self._draw_text("ESCAPED", self.win_w // 2, top_y + 5, size=24, color=protocol.EXIT_TILE_RGB, bold=True, align="center")
            self._draw_text("Waiting for other players", self.win_w // 2, top_y + 32, size=14, color=TEXT_WARN, bold=False, align="center")
            top_y += 60

        # HUD Bar
        hud_rect = pygame.Rect(16, top_y, self.win_w - 32, 54)
        pygame.draw.rect(self.surface, BG_PANEL, hud_rect)
        pygame.draw.rect(self.surface, BORDER_DEFAULT, hud_rect, 1)

        if me:
            my_meta = slot_info(int(me.get("slot", 0)))
            draw_player_shape(self.surface, my_meta["shape"], my_meta["rgb"], hud_rect.x + 22, hud_rect.centery, 9, outline_rgb=BORDER_BRIGHT, outline_width=2)
            self._draw_text(
                f"YOU: {my_meta['color_name']} {my_meta['shape']}",
                hud_rect.x + 40,
                hud_rect.centery,
                size=12,
                color=my_meta["rgb"],
                bold=False,
                align="midleft",
                max_width=hud_rect.width // 3 - 44,
            )

        # Countdown Timer (center)
        timer_col = TEXT_ERROR if self.remaining_sec <= 10 else (TEXT_WARN if self.remaining_sec <= 30 else TEXT_PRIMARY)
        self._draw_text(format_countdown(self.remaining_sec), hud_rect.centerx, hud_rect.y + 4, size=22, color=timer_col, bold=False, align="center")
        if self.gamemode == protocol.MODE_TILES:
            sub = f"TILES LEFT: {self.unpainted_left} | WAVES: {self.waves_left}"
        else:
            escaped_cnt = sum(1 for p in self.game_players if p.get("escaped"))
            sub = f"ESCAPE MASTER | ESCAPED: {escaped_cnt}/{max(1, len(self.game_players))}"
        self._draw_text(sub, hud_rect.centerx, hud_rect.y + 32, size=12, color=TEXT_MUTED, bold=False, align="center")

        # Right-side compact [ SETTINGS ] button (+ optional [DEV] tag)
        hud_right = hud_rect.right - 10
        set_btn_w = self._measure_btn_width("[ SETTINGS ]", 11, min_w=112)
        set_btn_rect = pygame.Rect(hud_right - set_btn_w, hud_rect.y + 11, set_btn_w, 32)
        self._add_button("btn_settings", set_btn_rect, "[ SETTINGS ]", self._open_settings, font_size=11)
        hud_right = set_btn_rect.left - 8
        if self.dev_mode:
            net_txt = _format_net_telemetry(self.client)
            self._draw_text(
                f"NET {net_txt} [DEV]",
                hud_right,
                hud_rect.centery,
                size=11,
                color=TEXT_WARN,
                bold=False,
                align="midright",
                max_width=max(60, hud_right - hud_rect.centerx - 120),
            )

        hud_bottom = hud_rect.bottom

        # Right-hand vertical osu!-style live leaderboard column
        lb_w = 228 if self.win_w >= 920 else 216
        lb_x = self.win_w - 16 - lb_w
        lb_y = hud_bottom + 12
        lb_h = max(140, self.win_h - lb_y - 14)
        lb_rect = pygame.Rect(lb_x, lb_y, lb_w, lb_h)
        self._last_leaderboard_rect = lb_rect

        # Maze Board Viewport centered in remaining left/center area
        top_headroom = 28
        bottom_reserve = 54 if self.is_host else 14
        arena_left = 16
        arena_w = max(120, lb_x - 14 - arena_left)
        avail_h = max(120, self.win_h - hud_bottom - top_headroom - bottom_reserve)
        board_px = max(120, min(arena_w, avail_h))
        bx = arena_left + (arena_w - board_px) // 2
        by = hud_bottom + top_headroom + max(0, (avail_h - board_px) // 2)
        self._last_board_rect = (bx, by, board_px)

        n = max(1, self.grid_size)
        draw_bx, draw_by, scaled_px, eff_zoom, viewport_rect = self._compute_camera_transform(bx, by, board_px, hud_bottom, n, me, now)
        zoomed = eff_zoom > 1.001
        cell_px = scaled_px / n
        edges = [round(i * scaled_px / n) for i in range(n + 1)]

        old_clip = self.surface.get_clip()
        self.surface.set_clip(viewport_rect)
        try:
            # 1. Viewport void + Base Floor
            pygame.draw.rect(self.surface, BG_MAIN, viewport_rect)
            pygame.draw.rect(self.surface, FLOOR_BG, pygame.Rect(draw_bx, draw_by, scaled_px, scaled_px))

            # 2. Claimed Tiles (cached at 1.0x; direct visible-cell draw when zoomed) or Start/Exit Tiles
            if self.gamemode == protocol.MODE_TILES:
                if not zoomed:
                    p_key = (n, board_px)
                    if self._painted_cache_key != p_key or self._painted_cache_surf is None:
                        psurf = pygame.Surface((board_px, board_px))
                        psurf.fill(FLOOR_BG)
                        for (tx, ty), slot in self.painted.items():
                            if 0 <= tx < n and 0 <= ty < n:
                                psurf.fill(
                                    DIM_SLOT_COLORS.get(slot, DIM_SLOT_COLORS[0]),
                                    pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                                )
                        self._painted_cache_surf = psurf
                        self._painted_cache_key = p_key
                        self._painted_dirty_queue.clear()
                    elif self._painted_dirty_queue:
                        for (tx, ty), slot in self._painted_dirty_queue.items():
                            if 0 <= tx < n and 0 <= ty < n:
                                self._painted_cache_surf.fill(
                                    DIM_SLOT_COLORS.get(slot, DIM_SLOT_COLORS[0]),
                                    pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                                )
                        self._painted_dirty_queue.clear()
                    self.surface.blit(self._painted_cache_surf, (draw_bx, draw_by))
                else:
                    vx0 = max(0, int(math.floor((viewport_rect.left - draw_bx) / cell_px)) - 1)
                    vx1 = min(n, int(math.ceil((viewport_rect.right - draw_bx) / cell_px)) + 1)
                    vy0 = max(0, int(math.floor((viewport_rect.top - draw_by) / cell_px)) - 1)
                    vy1 = min(n, int(math.ceil((viewport_rect.bottom - draw_by) / cell_px)) + 1)
                    for ty in range(vy0, vy1):
                        ey0 = draw_by + edges[ty]
                        eh = edges[ty + 1] - edges[ty]
                        for tx in range(vx0, vx1):
                            slot = self.painted.get((tx, ty))
                            if slot is not None:
                                self.surface.fill(
                                    DIM_SLOT_COLORS.get(slot, DIM_SLOT_COLORS[0]),
                                    pygame.Rect(draw_bx + edges[tx], ey0, edges[tx + 1] - edges[tx], eh),
                                )

                # 2b. Brightened Standing-Tile Highlight
                for p in self.game_players:
                    if p.get("player_id") == self.local_player_id:
                        px, py = self._predicted_local_pos(p, now)
                    else:
                        px, py = int(p.get("x", -1)), int(p.get("y", -1))
                    if 0 <= px < n and 0 <= py < n and (px, py) in self.painted:
                        painted_slot = self.painted[(px, py)]
                        self.surface.fill(
                            BRIGHT_SLOT_COLORS.get(painted_slot, BRIGHT_SLOT_COLORS[0]),
                            pygame.Rect(draw_bx + edges[px], draw_by + edges[py], edges[px + 1] - edges[px], edges[py + 1] - edges[py]),
                        )
            else:
                if self.start_tile is not None:
                    sx, sy = self.start_tile
                    if 0 <= sx < n and 0 <= sy < n:
                        self.surface.fill(
                            protocol.START_TILE_RGB,
                            pygame.Rect(draw_bx + edges[sx], draw_by + edges[sy], edges[sx + 1] - edges[sx], edges[sy + 1] - edges[sy]),
                        )
                if self.exit_tile is not None:
                    ex, ey = self.exit_tile
                    if 0 <= ex < n and 0 <= ey < n:
                        ex_rect = pygame.Rect(draw_bx + edges[ex], draw_by + edges[ey], edges[ex + 1] - edges[ex], edges[ey + 1] - edges[ey])
                        self.surface.fill(protocol.EXIT_TILE_RGB, ex_rect)
                        if cell_px >= 6 and int(now * 4) % 2 == 0:
                            pygame.draw.rect(self.surface, BORDER_BRIGHT, ex_rect, 1)

            # 3. Connected White-Line Walls (cached at 1.0x, crisp direct vector draw when zoomed)
            if not zoomed:
                cache_key = (id(self.walls), n, board_px)
                if self._wall_cache_key != cache_key or self._wall_cache_surf is None:
                    self._wall_cache_surf = build_wall_surface(self.walls, n, board_px)
                    self._wall_cache_key = cache_key
                self.surface.blit(self._wall_cache_surf, (draw_bx, draw_by))
            else:
                draw_visible_walls(self.surface, self.walls, n, draw_bx, draw_by, scaled_px, edges, viewport_rect)

            # 4. Fruits + Spawn Pop (1.5x -> 1.0x over 0.28s) + Collect Expanding Ring (0.25s)
            base_fruit_r = max(2.0, cell_px * 0.28)
            for f in self.fruits:
                fx, fy = int(f.get("x", -1)), int(f.get("y", -1))
                if not (0 <= fx < n and 0 <= fy < n):
                    continue
                cx = draw_bx + (edges[fx] + edges[fx + 1]) // 2
                cy = draw_by + (edges[fy] + edges[fy + 1]) // 2
                scale = 1.0
                spawn_t = self.fruit_spawn_anims.get((fx, fy))
                if spawn_t is not None:
                    dt = now - spawn_t
                    if dt < SPAWN_ANIM_SEC:
                        t = max(0.0, dt / SPAWN_ANIM_SEC)
                        ease = 1.0 - (1.0 - t) ** 3
                        scale = 1.5 - 0.5 * ease
                    else:
                        self.fruit_spawn_anims.pop((fx, fy), None)

                fr = max(2, int(round(base_fruit_r * scale)))
                pygame.draw.circle(self.surface, protocol.FRUIT_RGB, (cx, cy), fr)
                if fr >= 4:
                    pygame.draw.circle(self.surface, (255, 210, 220), (cx - fr // 3, cy - fr // 3), max(1, fr // 3))

            alive_collect: list[tuple[int, int, float, tuple[int, int, int]]] = []
            for fx, fy, start_t, ring_rgb in self.fruit_collect_anims:
                dt = now - start_t
                if dt < COLLECT_ANIM_SEC and 0 <= fx < n and 0 <= fy < n:
                    alive_collect.append((fx, fy, start_t, ring_rgb))
                    t = max(0.0, dt / COLLECT_ANIM_SEC)
                    cx = draw_bx + (edges[fx] + edges[fx + 1]) // 2
                    cy = draw_by + (edges[fy] + edges[fy + 1]) // 2
                    ring_r = max(3, int(round(max(4.0, cell_px * 0.35) + t * max(6.0, cell_px * 0.85))))
                    pygame.draw.circle(self.surface, ring_rgb, (cx, cy), ring_r, max(1, 2 - int(t * 1.5)))
            self.fruit_collect_anims = alive_collect

            # 5. Active Players (ALL players use their team color fill + crisp white outline)
            vis_pos = self._update_vis_player_positions(n, now)
            wall_lw = max(1, min(4, round(cell_px * 0.11)))
            outline_w = 1 if cell_px < 11 else max(2, min(4, round(cell_px * 0.085)))
            player_r = max(2, int((cell_px - wall_lw) * 0.42) - (1 if outline_w >= 2 else 0))
            coord_counts: dict[tuple[int, int], int] = {}
            ordered_players = sorted(self.game_players, key=lambda p: 1 if p.get("player_id") == self.local_player_id else 0)

            for p in ordered_players:
                if self.gamemode == protocol.MODE_ESCAPE and p.get("escaped"):
                    continue
                pid = str(p.get("player_id", ""))
                is_you = pid == self.local_player_id
                if is_you:
                    px, py = self._predicted_local_pos(p, now)
                else:
                    px, py = int(p.get("x", -1)), int(p.get("y", -1))
                if not (0 <= px < n and 0 <= py < n):
                    continue
                idx_on_tile = coord_counts.get((px, py), 0)
                coord_counts[(px, py)] = idx_on_tile + 1

                vx, vy = vis_pos.get(pid, (float(px), float(py)))
                cx = draw_bx + int(round((vx + 0.5) * cell_px))
                cy = draw_by + int(round((vy + 0.5) * cell_px))
                if not is_you and idx_on_tile > 0 and cell_px >= 12:
                    offsets = ((-2, -2), (2, -2), (-2, 2), (2, 2))
                    ox, oy = offsets[idx_on_tile % len(offsets)]
                    cx += ox
                    cy += oy

                s_meta = slot_info(int(p.get("slot", 0)))
                draw_player_shape(
                    self.surface,
                    s_meta["shape"],
                    s_meta["rgb"],
                    cx,
                    cy,
                    player_r,
                    outline_rgb=BORDER_BRIGHT,
                    outline_width=outline_w + (1 if is_you and cell_px >= 12 else 0),
                )
                if is_you and n >= 60:
                    pygame.draw.circle(self.surface, BORDER_BRIGHT, (cx, cy), player_r + 3, 1)
        finally:
            self.surface.set_clip(old_clip)

        # 6. Red YOU Spawn Highlight Frame + Text (full brightness during countdown, fades out over 1.6s after)
        if me and not local_escaped and now < self._you_callout_fade_end:
            self._render_you_callout(me, draw_bx, draw_by, edges, n, cell_px, hud_bottom, lb_rect.left - 8, now)

        # 7. Minimalist osu!-Style Right-Hand Live Leaderboard (with subtle dark backing when zoomed)
        if zoomed:
            lb_bg = pygame.Surface((lb_rect.width + 8, lb_rect.height + 8), pygame.SRCALPHA)
            lb_bg.fill((10, 12, 16, 176))
            self.surface.blit(lb_bg, (lb_rect.x - 4, lb_rect.y - 4))
        self._render_live_leaderboard(lb_rect, now)

        # 7b. Minimap overlay when zoom > 1.4x (bottom-right left of leaderboard)
        self._render_minimap(viewport_rect, draw_bx, draw_by, scaled_px, eff_zoom, n, now=now, right_edge_x=lb_rect.left - 10)

        # 8. Host-Only Bottom-Left [ ABORT GAME ] Button
        if self.is_host:
            self._add_button(
                "btn_abort_game",
                pygame.Rect(16, self.win_h - 46, 176, 34),
                "[ ABORT GAME ]",
                self._on_click_abort_game,
                accent=TEXT_ERROR,
                font_size=13,
            )

        # 9. Center 3, 2, 1 (+ brief GO!) Countdown Overlay with Zoom + Fade
        self._render_countdown_overlay(viewport_rect.x if zoomed else bx, viewport_rect.y if zoomed else by, min(viewport_rect.width, viewport_rect.height) if zoomed else board_px, now)

    def _render_you_callout(
        self,
        me: dict[str, Any] | None,
        bx: int,
        by: int,
        edges: list[int],
        n: int,
        cell_px: float,
        hud_bottom: int,
        right_limit_x: int,
        now: float,
    ) -> None:
        if not me or now >= self._you_callout_fade_end:
            return
        mx, my = self._predicted_local_pos(me, now)
        if not (0 <= mx < n and 0 <= my < n):
            return
        if now <= self._countdown_end_at:
            you_alpha = 255
        else:
            fade_rem = max(0.0, min(1.0, (self._you_callout_fade_end - now) / 1.6))
            you_alpha = max(0, min(255, int(round(255 * fade_rem))))
        if you_alpha <= 0:
            return
        tw = max(4, edges[mx + 1] - edges[mx])
        th = max(4, edges[my + 1] - edges[my])
        tx = bx + edges[mx]
        ty = by + edges[my]
        frame_bw = max(3, round(cell_px * 0.14))
        tile_ov = pygame.Surface((tw, th), pygame.SRCALPHA)
        tile_ov.fill((239, 68, 68, you_alpha // 5))
        pygame.draw.rect(tile_ov, (239, 68, 68, you_alpha), tile_ov.get_rect(), frame_bw)
        self.surface.blit(tile_ov, (tx, ty))

        you_font = self.fonts.get(20, bold=True)
        you_surf = you_font.render("YOU", True, (244, 48, 48)).convert_alpha()
        you_surf.set_alpha(you_alpha)
        you_rect = you_surf.get_rect()
        you_rect.midbottom = (tx + tw // 2, max(hud_bottom + you_rect.height + 2, ty - 4))
        you_rect.x = max(16, min(right_limit_x - you_rect.width, you_rect.x))
        shadow_surf = you_font.render("YOU", True, (10, 10, 12)).convert_alpha()
        shadow_surf.set_alpha(you_alpha)
        self.surface.blit(shadow_surf, (you_rect.x + 2, you_rect.y + 2))
        self.surface.blit(you_surf, you_rect)

    def _render_countdown_overlay(self, bx: int, by: int, board_px: int, now: float) -> None:
        if self._countdown_end_at <= 0.0:
            return
        rem = self._countdown_end_at - now
        board_cx = bx + board_px // 2
        board_cy = by + board_px // 2
        if rem > 0.0:
            num = max(1, int(math.ceil(rem)))
            if num != self._last_countdown_int:
                self._last_countdown_int = num
                self.sfx.play("countdown_tick")
            beat_t = max(0.0, min(1.0, num - rem))
            scale = 1.45 - 0.55 * beat_t
            if beat_t < 0.18:
                alpha = int(round(255 * (beat_t / 0.18)))
            elif beat_t > 0.75:
                alpha = int(round(255 * max(0.0, (1.0 - beat_t) / 0.25)))
            else:
                alpha = 255
            self._blit_countdown_text(str(num), board_cx, board_cy, scale, alpha, TEXT_WARN if num == 1 else TEXT_PRIMARY)
        elif now < self._go_flash_until:
            if not self._countdown_go_played:
                self._countdown_go_played = True
                self.sfx.play("countdown_go")
            go_t = max(0.0, min(1.0, (now - self._countdown_end_at) / 0.45))
            scale = 1.25 - 0.25 * go_t
            alpha = int(round(255 * (1.0 - go_t)))
            self._blit_countdown_text("GO!", board_cx, board_cy, scale, alpha, TEXT_SUCCESS)

    def _update_gd_hp_anims(self, now: float) -> None:
        if self._gd_hp_anim_last_ts is None:
            dt = 0.0
        else:
            dt = max(0.0, min(0.1, now - self._gd_hp_anim_last_ts))
        self._gd_hp_anim_last_ts = now

        active_pids: set[str] = set()
        for p in self.game_players:
            pid = str(p.get("player_id", ""))
            active_pids.add(pid)
            target = 0.0 if p.get("knocked_out") else max(0.0, min(100.0, float(p.get("hp", 100.0))))
            if pid not in self._gd_display_hp:
                self._gd_display_hp[pid] = target
            elif dt > 0.0:
                cur = self._gd_display_hp[pid]
                diff = target - cur
                if abs(diff) <= 0.05:
                    self._gd_display_hp[pid] = target
                else:
                    step = max(45.0 * dt, abs(diff) * (1.0 - math.exp(-10.0 * dt)))
                    if abs(diff) <= step:
                        self._gd_display_hp[pid] = target
                    else:
                        self._gd_display_hp[pid] = cur + math.copysign(step, diff)
        for stale_pid in [k for k in self._gd_display_hp if k not in active_pids]:
            self._gd_display_hp.pop(stale_pid, None)

    def _render_game_ground_defense(self, now: float) -> None:
        self._update_gd_hp_anims(now)
        me = self._local_game_player()

        # 1. Minimalist Top HUD Bar (YOU: <username> | BASES: X ALLY | Y NEUTRAL | Z ENEMY | [ REVIVE ] | [ SETTINGS ])
        hud_rect = pygame.Rect(16, 10, self.win_w - 32, 46)
        pygame.draw.rect(self.surface, BG_PANEL, hud_rect)
        pygame.draw.rect(self.surface, BORDER_DEFAULT, hud_rect, 1)

        if me:
            my_meta = slot_info(int(me.get("slot", 0)))
            draw_player_shape(self.surface, my_meta["shape"], my_meta["rgb"], hud_rect.x + 22, hud_rect.centery, 8, outline_rgb=BORDER_BRIGHT, outline_width=2)
            uname = str(me.get("username", self.connected_username or "YOU")).upper()
            self._draw_text(
                f"YOU: {uname}",
                hud_rect.x + 40,
                hud_rect.centery,
                size=12,
                color=my_meta["rgb"],
                bold=False,
                align="midleft",
                max_width=hud_rect.width // 3 - 44,
            )

        ally_cnt = sum(1 for p in self.gd_pois if str(p.get("owner", "")).upper() == "ALLY")
        neut_cnt = sum(1 for p in self.gd_pois if str(p.get("owner", "")).upper() == "NEUTRAL")
        enemy_cnt = sum(1 for p in self.gd_pois if str(p.get("owner", "")).upper() == "ENEMY")
        self._draw_text(
            f"BASES: {ally_cnt} ALLY | {neut_cnt} NEUTRAL | {enemy_cnt} ENEMY",
            hud_rect.centerx,
            hud_rect.centery,
            size=12,
            color=TEXT_PRIMARY,
            bold=False,
            align="midcenter",
        )

        # Top-right compact [ SETTINGS ] + [ ? ] tutorial replay + optional [ REVIVE ] (ONLY when KO & lives > 0) + [DEV]
        gd_hud_right = hud_rect.right - 8
        set_btn_w = self._measure_btn_width("[ SETTINGS ]", 11, min_w=124)
        set_btn_rect = pygame.Rect(gd_hud_right - set_btn_w, hud_rect.y + 8, set_btn_w, 30)
        self._add_button("btn_settings", set_btn_rect, "[ SETTINGS ]", self._open_settings, font_size=11)
        gd_hud_right = set_btn_rect.left - 6

        tut_btn_w = self._measure_btn_width("[ HOW TO PLAY ]", 11, min_w=72)
        tut_btn_rect = pygame.Rect(gd_hud_right - tut_btn_w, hud_rect.y + 8, tut_btn_w, 30)
        self._add_button(
            "btn_gd_tutorial",
            tut_btn_rect,
            "[ HOW TO PLAY ]",
            lambda t=now: self._start_gd_tutorial(t),
            selected=self._gd_tutorial_active,
            accent=TEXT_ACCENT,
            font_size=11,
        )
        gd_hud_right = tut_btn_rect.left - 6

        can_self_revive = bool(me and me.get("knocked_out") and int(me.get("lives", 0)) > 0)
        if can_self_revive:
            rev_w = self._measure_btn_width("[ REVIVE ]", 12, min_w=108)
            self._add_button(
                "btn_gd_revive",
                pygame.Rect(gd_hud_right - rev_w, hud_rect.y + 8, rev_w, 30),
                "[ REVIVE ]",
                self._on_click_revive,
                enabled=True,
                accent=TEXT_SUCCESS,
                font_size=12,
            )
        elif self.dev_mode:
            self._draw_text("[DEV]", gd_hud_right, hud_rect.centery, size=12, color=TEXT_WARN, bold=False, align="midright")

        hud_bottom = hud_rect.bottom

        # 1b. Guided tutorial auto-start (once after 3-2-1 countdown) & 5s slide auto-advance
        self._tick_gd_tutorial(now)

        # 2. Layout Geometry (Responsive Left HUD+Shop gutter + Center Maze Board + Right SQUAD & Bottom-Right Minimap)
        sb_w = 264 if self.win_w >= 1080 else (232 if self.win_w >= 960 else 204)
        sb_x = self.win_w - 16 - sb_w
        left_gutter = 258 if (self.win_w >= 1040 and self.win_h >= 700) else 208
        arena_w = max(120, sb_x - 14 - left_gutter)
        top_headroom = 24
        avail_h = max(120, self.win_h - hud_bottom - top_headroom - 14)
        board_px = max(120, min(arena_w, avail_h))
        bx = left_gutter + (arena_w - board_px) // 2
        by = hud_bottom + top_headroom + max(0, (avail_h - board_px) // 2)
        self._last_board_rect = (bx, by, board_px)

        n = max(1, self.grid_size)
        draw_bx, draw_by, scaled_px, eff_zoom, viewport_rect = self._compute_camera_transform(bx, by, board_px, hud_bottom, n, me, now)
        zoomed = eff_zoom > 1.001
        cell_px = scaled_px / n
        edges = [round(i * scaled_px / n) for i in range(n + 1)]

        old_clip = self.surface.get_clip()
        self.surface.set_clip(viewport_rect)
        try:
            # 3. Viewport void + Maze Floor + Incremental Ally Tile Cache (at 1.0x) or Visible Draw (when zoomed)
            pygame.draw.rect(self.surface, BG_MAIN, viewport_rect)
            pygame.draw.rect(self.surface, FLOOR_BG, pygame.Rect(draw_bx, draw_by, scaled_px, scaled_px))

            vx0 = max(0, int(math.floor((viewport_rect.left - draw_bx) / cell_px)) - 1) if zoomed else 0
            vx1 = min(n, int(math.ceil((viewport_rect.right - draw_bx) / cell_px)) + 1) if zoomed else n
            vy0 = max(0, int(math.floor((viewport_rect.top - draw_by) / cell_px)) - 1) if zoomed else 0
            vy1 = min(n, int(math.ceil((viewport_rect.bottom - draw_by) / cell_px)) + 1) if zoomed else n

            self._prune_optimistic_ally_tiles(now)
            if not zoomed:
                a_key = (n, board_px)
                if self._gd_ally_cache_key != a_key or self._gd_ally_cache_surf is None:
                    asurf = pygame.Surface((board_px, board_px))
                    asurf.fill(FLOOR_BG)
                    for tx, ty in self.gd_ally_tiles:
                        if 0 <= tx < n and 0 <= ty < n:
                            asurf.fill(gd_gfx.GD_ALLY_TILE_RGB, pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]))
                    self._gd_ally_cache_surf = asurf
                    self._gd_ally_cache_key = a_key
                    self._gd_ally_dirty_add.clear()
                    self._gd_ally_dirty_rem.clear()
                else:
                    for tx, ty in self._gd_ally_dirty_rem:
                        if 0 <= tx < n and 0 <= ty < n and (tx, ty) not in self.gd_ally_tiles:
                            self._gd_ally_cache_surf.fill(FLOOR_BG, pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]))
                    for tx, ty in self._gd_ally_dirty_add:
                        if 0 <= tx < n and 0 <= ty < n and (tx, ty) in self.gd_ally_tiles:
                            self._gd_ally_cache_surf.fill(gd_gfx.GD_ALLY_TILE_RGB, pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]))
                    self._gd_ally_dirty_add.clear()
                    self._gd_ally_dirty_rem.clear()
                self.surface.blit(self._gd_ally_cache_surf, (draw_bx, draw_by))
                for tx, ty in self._optimistic_ally_tiles:
                    if 0 <= tx < n and 0 <= ty < n:
                        self.surface.fill(
                            gd_gfx.GD_ALLY_TILE_RGB,
                            pygame.Rect(draw_bx + edges[tx], draw_by + edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                        )
            else:
                for ty in range(vy0, vy1):
                    ey0 = draw_by + edges[ty]
                    eh = edges[ty + 1] - edges[ty]
                    for tx in range(vx0, vx1):
                        if (tx, ty) in self.gd_ally_tiles or (tx, ty) in self._optimistic_ally_tiles:
                            self.surface.fill(
                                gd_gfx.GD_ALLY_TILE_RGB,
                                pygame.Rect(draw_bx + edges[tx], ey0, edges[tx + 1] - edges[tx], eh),
                            )

            # 4. Enemy Infected Tiles (viewport-culled when zoomed + enemy_only tile-grow 0.10->1.0 over 0.40s easeOutCubic)
            if self._gd_tile_grow:
                done_grows = [
                    pos
                    for pos, grow_t in self._gd_tile_grow.items()
                    if pos not in self.gd_enemy_tiles or (now - grow_t) >= gd_gfx.GD_TILE_GROW_DURATION
                ]
                for pos_done in done_grows:
                    self._gd_tile_grow.pop(pos_done, None)

            def _draw_enemy_cell(tx_e: int, ty_e: int) -> None:
                cw = edges[tx_e + 1] - edges[tx_e]
                ch = edges[ty_e + 1] - edges[ty_e]
                grow_t = self._gd_tile_grow.get((tx_e, ty_e))
                if grow_t is not None:
                    u_g = max(0.0, (now - grow_t) / gd_gfx.GD_TILE_GROW_DURATION)
                    ease_g = 1.0 - (1.0 - u_g) ** 3
                    sc_g = gd_gfx.GD_TILE_GROW_START_SCALE + (1.0 - gd_gfx.GD_TILE_GROW_START_SCALE) * ease_g
                    gw = max(2, int(round(cw * sc_g)))
                    gh = max(2, int(round(ch * sc_g)))
                    gcx = draw_bx + edges[tx_e] + cw // 2
                    gcy = draw_by + edges[ty_e] + ch // 2
                    self.surface.fill(gd_gfx.GD_ENEMY_GREEN_BASE, pygame.Rect(gcx - gw // 2, gcy - gh // 2, gw, gh))
                else:
                    self.surface.fill(gd_gfx.GD_ENEMY_GREEN_BASE, pygame.Rect(draw_bx + edges[tx_e], draw_by + edges[ty_e], cw, ch))

            if zoomed:
                for ty in range(vy0, vy1):
                    for tx in range(vx0, vx1):
                        if (tx, ty) in self.gd_enemy_tiles:
                            _draw_enemy_cell(tx, ty)
            else:
                for tx, ty in self.gd_enemy_tiles:
                    if 0 <= tx < n and 0 <= ty < n:
                        _draw_enemy_cell(tx, ty)

            # Pending cascading tile-rip tiles remain visually intact in their cell until their BFS start_at arrives
            alive_rips: list[dict[str, Any]] = []
            active_rips: list[dict[str, Any]] = []
            for r in self._gd_tile_rips:
                start_at = float(r["start_at"])
                dur = float(r["dur"])
                if now >= start_at + dur:
                    continue
                alive_rips.append(r)
                if now < start_at:
                    tx_r, ty_r = int(r["x"]), int(r["y"])
                    if 0 <= tx_r < n and 0 <= ty_r < n and (tx_r, ty_r) not in self.gd_ally_tiles and (tx_r, ty_r) not in self.gd_enemy_tiles:
                        col_r = gd_gfx.GD_ALLY_TILE_RGB if r["team"] == "ALLY" else gd_gfx.GD_ENEMY_GREEN_BASE
                        self.surface.fill(
                            col_r,
                            pygame.Rect(draw_bx + edges[tx_r], draw_by + edges[ty_r], edges[tx_r + 1] - edges[tx_r], edges[ty_r + 1] - edges[ty_r]),
                        )
                else:
                    active_rips.append(r)
            self._gd_tile_rips = alive_rips

            poi_zone_tiles: set[tuple[int, int]] = set()
            for poi in self.gd_pois:
                if not isinstance(poi, dict):
                    continue
                gx_p, gy_p = int(poi.get("x", -100)), int(poi.get("y", -100))
                if "radius" in poi:
                    rad_p = max(0, int(poi["radius"]))
                elif "span" in poi:
                    rad_p = max(0, int(poi["span"]) // 2)
                else:
                    rad_p = 2 if poi.get("is_center") else 1
                for dy_p in range(-rad_p, rad_p + 1):
                    for dx_p in range(-rad_p, rad_p + 1):
                        poi_zone_tiles.add((gx_p + dx_p, gy_p + dy_p))

            pulse_dt = max(0.0, now - self._gd_pulses_updated_at)
            speed_tps = protocol.GD_PULSE_SPEED_BY_DIFF.get(self.gd_difficulty, 4.0)
            pulse_fx: dict[tuple[int, int], tuple[float, float]] = {}

            def _accum_pulse_fx(coords_seq: list[Any] | tuple[Any, ...], head_f_val: float, max_idx_inclusive: int) -> None:
                for idx_pt in range(0, max_idx_inclusive + 1):
                    lag = head_f_val - idx_pt
                    if lag > 3.0 or lag < -0.35:
                        continue
                    px_p = int(coords_seq[idx_pt * 2])
                    py_p = int(coords_seq[idx_pt * 2 + 1])
                    if not (0 <= px_p < n and 0 <= py_p < n) or (px_p, py_p) in poi_zone_tiles or (px_p, py_p) not in self.gd_enemy_tiles:
                        continue
                    if lag <= 0.15:
                        glow = max(0.0, min(1.0, (lag + 0.35) / 0.50))
                    else:
                        glow = max(0.0, min(1.0, 1.0 - (lag - 0.15) / 2.85))
                    if -0.35 <= lag <= 1.15:
                        swell = 1.0 + 0.12 * math.sin(math.pi * (lag + 0.35) / 1.50)
                    else:
                        swell = 1.0
                    prev_g, prev_s = pulse_fx.get((px_p, py_p), (0.0, 1.0))
                    pulse_fx[(px_p, py_p)] = (max(prev_g, glow), max(prev_s, swell))

            for pulse in self.gd_pulses:
                if not isinstance(pulse, (list, tuple)) or len(pulse) < 3:
                    continue
                coords = pulse[2]
                if not isinstance(coords, (list, tuple)) or len(coords) < 2:
                    continue
                num_pts = len(coords) // 2
                steps = max(1, num_pts - 1)
                est_dur = steps / speed_tps
                live_prog = max(0.0, min(1.0, float(pulse[1]) + pulse_dt / est_dur))
                head_f = live_prog * (num_pts - 1)
                _accum_pulse_fx(coords, head_f, min(num_pts - 1, math.ceil(head_f)))

            if self._gd_fading_pulses:
                alive_fading: list[dict[str, Any]] = []
                for fp in self._gd_fading_pulses:
                    coords = fp.get("coords")
                    if not isinstance(coords, (list, tuple)) or len(coords) < 4:
                        continue
                    num_pts = len(coords) // 2
                    head_f = float(fp["head0"]) + max(0.0, now - float(fp["start_at"])) * speed_tps
                    if head_f <= (num_pts - 1) + 3.05:
                        alive_fading.append(fp)
                        _accum_pulse_fx(coords, head_f, num_pts - 1)
                self._gd_fading_pulses = alive_fading

            board_bounds = pygame.Rect(draw_bx, draw_by, scaled_px, scaled_px)
            swelled_tiles: list[tuple[int, int, float, float]] = []
            for (px_p, py_p), (glow, swell) in pulse_fx.items():
                if swell > 1.005:
                    swelled_tiles.append((px_p, py_p, glow, swell))
                elif glow > 0.01:
                    col_g = gd_gfx.lerp_rgb(gd_gfx.GD_ENEMY_GREEN_BASE, gd_gfx.GD_ENEMY_GREEN_PULSE, glow)
                    self.surface.fill(
                        col_g,
                        pygame.Rect(draw_bx + edges[px_p], draw_by + edges[py_p], edges[px_p + 1] - edges[px_p], edges[py_p + 1] - edges[py_p]),
                    )
            for px_p, py_p, glow, swell in swelled_tiles:
                col_g = gd_gfx.lerp_rgb(gd_gfx.GD_ENEMY_GREEN_BASE, gd_gfx.GD_ENEMY_GREEN_PULSE, glow)
                cw = edges[px_p + 1] - edges[px_p]
                ch = edges[py_p + 1] - edges[py_p]
                dx_s = max(1, int(round((swell - 1.0) * cw / 2.0)))
                dy_s = max(1, int(round((swell - 1.0) * ch / 2.0)))
                srect = pygame.Rect(draw_bx + edges[px_p], draw_by + edges[py_p], cw, ch).inflate(dx_s * 2, dy_s * 2).clip(board_bounds)
                self.surface.fill(col_g, srect)

            # 4b. Hazard-Stripe POI Zones rendered UNDER crisp white maze walls (viewport-culled when zoomed)
            visible_pois: list[dict[str, Any]] = []
            for poi in self.gd_pois:
                if not isinstance(poi, dict):
                    continue
                if zoomed:
                    gx_v = int(poi.get("x", 0))
                    gy_v = int(poi.get("y", 0))
                    half_v = max(1, int(poi.get("span", 3))) // 2
                    if (gx_v + half_v + 1) < vx0 or (gx_v - half_v) > vx1 or (gy_v + half_v + 1) < vy0 or (gy_v - half_v) > vy1:
                        continue
                visible_pois.append(poi)
                gd_gfx.draw_poi_hazard_zone(self.surface, draw_bx, draw_by, edges, n, poi, now=now)

            # 5. Connected White-Line Walls (cached at 1.0x, crisp direct draw when zoomed)
            if not zoomed:
                cache_key = (id(self.walls), n, board_px)
                if self._wall_cache_key != cache_key or self._wall_cache_surf is None:
                    self._wall_cache_surf = build_wall_surface(self.walls, n, board_px)
                    self._wall_cache_key = cache_key
                self.surface.blit(self._wall_cache_surf, (draw_bx, draw_by))
            else:
                draw_visible_walls(self.surface, self.walls, n, draw_bx, draw_by, scaled_px, edges, viewport_rect)

            # 5b. Active Ripping Tile Chips (rotating, shrinking, gravity-falling above walls)
            for r in active_rips:
                tx_r, ty_r = int(r["x"]), int(r["y"])
                if not (0 <= tx_r < n and 0 <= ty_r < n):
                    continue
                dt_r = now - float(r["start_at"])
                u_r = max(0.0, min(1.0, dt_r / float(r["dur"])))
                scale_r = 1.0 - 0.28 * u_r
                alpha_r = max(0, min(255, int(round(255.0 * (1.0 - u_r)))))
                if alpha_r <= 2:
                    continue
                cw_r = max(3, int(round((edges[tx_r + 1] - edges[tx_r]) * scale_r)))
                ch_r = max(3, int(round((edges[ty_r + 1] - edges[ty_r]) * scale_r)))
                col_r = gd_gfx.GD_ALLY_TILE_RGB if r["team"] == "ALLY" else gd_gfx.GD_ENEMY_GREEN_BASE
                chip = pygame.Surface((cw_r, ch_r), pygame.SRCALPHA)
                chip.fill((*col_r, 255))
                rot_chip = pygame.transform.rotate(chip, float(r["spin"]) * dt_r)
                rot_chip.set_alpha(alpha_r)
                rcx = draw_bx + (edges[tx_r] + edges[tx_r + 1]) // 2 + int(round(float(r["vx"]) * dt_r))
                rcy = draw_by + (edges[ty_r] + edges[ty_r + 1]) // 2 + int(round(float(r["vy"]) * dt_r + 130.0 * (dt_r ** 2)))
                self.surface.blit(rot_chip, rot_chip.get_rect(center=(rcx, rcy)))

            # 6. 5x5 Green Medkit Healing Bubbles (translucent green over tiles & walls)
            for b in self.gd_heal_bubbles:
                if not isinstance(b, (list, tuple)) or len(b) < 3:
                    continue
                hx, hy, rad = int(b[0]), int(b[1]), int(b[2])
                x0, y0 = max(0, hx - rad), max(0, hy - rad)
                x1, y1 = min(n, hx + rad + 1), min(n, hy + rad + 1)
                if x0 < x1 and y0 < y1:
                    br = pygame.Rect(draw_bx + edges[x0], draw_by + edges[y0], edges[x1] - edges[x0], edges[y1] - edges[y0])
                    ov = pygame.Surface((br.width, br.height), pygame.SRCALPHA)
                    ov.fill((74, 222, 128, 38))
                    self.surface.blit(ov, br.topleft)
                    pygame.draw.rect(self.surface, gd_gfx.GD_HEAL_GREEN, br, 1)

            # 7. Centered Minesweeper Flag + HP/Capture Bar rendered cleanly ON TOP of white walls
            for poi in visible_pois:
                gd_gfx.draw_poi_flag_and_bar(self.surface, draw_bx, draw_by, edges, n, poi)

            # 8. Red Coins on Map (blinking at ~5 Hz when in final 3s despawn warning window)
            coin_r = max(4, min(8, int(round(cell_px * 0.34))))
            blink_on = gd_gfx.red_coin_blink_visible(now)
            for rc in self.gd_red_coins:
                if not isinstance(rc, (list, tuple)) or len(rc) < 3:
                    continue
                is_blinking = len(rc) >= 4 and rc[3] is not None and int(rc[3]) == 1
                if is_blinking and not blink_on:
                    continue
                rx, ry = int(rc[1]), int(rc[2])
                if 0 <= rx < n and 0 <= ry < n:
                    rcx = draw_bx + (edges[rx] + edges[rx + 1]) // 2
                    rcy = draw_by + (edges[ry] + edges[ry + 1]) // 2
                    gd_gfx.draw_pixel_coin(self.surface, rcx, rcy, coin_r, "red", flash=is_blinking)

            # 9. AI Units (Normal + 4-Pointed Star Assassin): Death Ghosts + Fast-Out Zip + 2-Phase Spawn
            ally_r = max(3, int(round(cell_px * 0.28)))
            enemy_r = max(4, int(round(cell_px * 0.34)))

            alive_deaths: list[dict[str, Any]] = []
            for dg in self._gd_unit_deaths:
                dt_d = now - float(dg["start_at"])
                dur_d = float(dg["dur"])
                if 0.0 <= dt_d < dur_d:
                    alive_deaths.append(dg)
                    u_d = dt_d / dur_d
                    scale_d = 1.0 - 0.43 * (1.0 - (1.0 - u_d) ** 2)
                    alpha_d = 1.0 - u_d
                    d_team = int(dg["team"])
                    d_lvl = int(dg["level"])
                    d_kind = int(dg.get("kind", protocol.GD_UNIT_KIND_NORMAL))
                    dcx = draw_bx + int(round((float(dg["x"]) + 0.5) * cell_px))
                    dcy = draw_by + int(round((float(dg["y"]) + 0.5) * cell_px))
                    gd_gfx.draw_ai_unit(
                        self.surface,
                        d_team,
                        d_lvl,
                        dcx,
                        dcy,
                        ally_r if d_team == 0 else enemy_r,
                        scale=scale_d,
                        alpha=alpha_d,
                        unit_kind=d_kind,
                    )
            self._gd_unit_deaths = alive_deaths

            for u in self.gd_units:
                if not isinstance(u, (list, tuple)) or len(u) < 5:
                    continue
                uid, team_int, lvl = int(u[0]), int(u[1]), int(u[2])
                ukind = int(u[8]) if len(u) >= 9 else protocol.GD_UNIT_KIND_NORMAL
                motion = self._gd_unit_motion.get(uid)
                if motion is not None:
                    rx, ry = self._gd_unit_render_pos(motion, now)
                else:
                    rx, ry = float(u[3]), float(u[4])
                if not (-0.5 <= rx < n + 0.5 and -0.5 <= ry < n + 0.5):
                    continue
                ucx = draw_bx + int(round((rx + 0.5) * cell_px))
                ucy = draw_by + int(round((ry + 0.5) * cell_px))
                base_r = ally_r if team_int == 0 else enemy_r
                spawn_t = self._gd_unit_spawn_at.get(uid)
                t_sp = (now - spawn_t) if spawn_t is not None else gd_gfx.GD_UNIT_SPAWN_SEC
                if 0.0 <= t_sp < gd_gfx.GD_UNIT_SPAWN_PHASE1_SEC:
                    u_sp = t_sp / gd_gfx.GD_UNIT_SPAWN_PHASE1_SEC
                    scale_sp = 2.26 + (1.0 - 2.26) * (u_sp ** 3)
                    gd_gfx.draw_ai_unit(self.surface, team_int, lvl, ucx, ucy, base_r, scale=scale_sp, alpha=u_sp, unit_kind=ukind)
                elif gd_gfx.GD_UNIT_SPAWN_PHASE1_SEC <= t_sp < gd_gfx.GD_UNIT_SPAWN_SEC:
                    v_sp = (t_sp - gd_gfx.GD_UNIT_SPAWN_PHASE1_SEC) / gd_gfx.GD_UNIT_SPAWN_PHASE2_SEC
                    gd_gfx.draw_ai_unit(self.surface, team_int, lvl, ucx, ucy, base_r, scale=1.0, alpha=1.0, unit_kind=ukind)
                    ring_col = gd_gfx.GD_SPAWN_RING_ALLY_RGB if team_int == 0 else gd_gfx.GD_SPAWN_RING_ENEMY_RGB
                    gd_gfx.draw_spawn_shockwave_ring(self.surface, ucx, ucy, base_r * (1.0 + 2.2 * v_sp), ring_col, alpha=1.0 - v_sp)
                else:
                    gd_gfx.draw_ai_unit(self.surface, team_int, lvl, ucx, ucy, base_r, scale=1.0, alpha=1.0, unit_kind=ukind)

            # 10. Players (Team Shape + White Outline + Directional '^' Aim Caret, or KO marker)
            vis_pos = self._update_vis_player_positions(n, now)
            wall_lw = max(1, min(4, round(cell_px * 0.11)))
            outline_w = 1 if cell_px < 11 else max(2, min(4, round(cell_px * 0.085)))
            player_r = max(3, int((cell_px - wall_lw) * 0.40) - (1 if outline_w >= 2 else 0))
            ordered_players = sorted(self.game_players, key=lambda p: 1 if p.get("player_id") == self.local_player_id else 0)
            for p in ordered_players:
                pid = str(p.get("player_id", ""))
                is_you = pid == self.local_player_id
                if is_you:
                    px, py = self._predicted_local_pos(p, now)
                else:
                    px, py = int(p.get("x", -1)), int(p.get("y", -1))
                if not (0 <= px < n and 0 <= py < n):
                    continue
                vx, vy = vis_pos.get(pid, (float(px), float(py)))
                cx = draw_bx + int(round((vx + 0.5) * cell_px))
                cy = draw_by + int(round((vy + 0.5) * cell_px))
                s_meta = slot_info(int(p.get("slot", 0)))
                is_ko = bool(p.get("knocked_out", False))
                if is_ko:
                    dim_rgb = dim_tile_rgb(s_meta["rgb"], weight=0.45)
                    draw_player_shape(self.surface, s_meta["shape"], dim_rgb, cx, cy, player_r, outline_rgb=BORDER_DIM, outline_width=1)
                    xr = max(4, player_r + 2)
                    pygame.draw.line(self.surface, TEXT_ERROR, (cx - xr, cy - xr), (cx + xr, cy + xr), 2)
                    pygame.draw.line(self.surface, TEXT_ERROR, (cx + xr, cy - xr), (cx - xr, cy + xr), 2)
                    rev_prog = max(0.0, float(p.get("revive_progress", 0.0) or 0.0))
                    self._draw_gd_ko_revive_indicator(cx, cy, player_r, draw_by, rev_prog, now)
                else:
                    draw_player_shape(
                        self.surface,
                        s_meta["shape"],
                        s_meta["rgb"],
                        cx,
                        cy,
                        player_r,
                        outline_rgb=BORDER_BRIGHT,
                        outline_width=outline_w + (1 if is_you and cell_px >= 12 else 0),
                    )
                    aim_dir = self._gd_local_aim_dir if is_you else str(p.get("aim_dir", "RIGHT"))
                    reload_ready = float(p.get("reload_cd", 0.0)) <= 0.0
                    jammed = (px, py) in self.gd_enemy_tiles
                    gd_gfx.draw_aim_caret(self.surface, cx, cy, player_r, aim_dir, reload_ready=reload_ready, jammed=jammed)

            # 11. Instant Laser Beams (cyan outer + white core + hit spark fading over 0.18s)
            alive_lasers: list[tuple[int, int, int, int, float, bool]] = []
            for x0, y0, x1, y1, start_t, hit in self.gd_lasers:
                dt = now - start_t
                if dt < gd_gfx.GD_LASER_DURATION:
                    alive_lasers.append((x0, y0, x1, y1, start_t, hit))
                    fade = max(0.0, 1.0 - dt / gd_gfx.GD_LASER_DURATION)
                    sx = draw_bx + (edges[max(0, min(n - 1, x0))] + edges[max(0, min(n - 1, x0)) + 1]) // 2
                    sy = draw_by + (edges[max(0, min(n - 1, y0))] + edges[max(0, min(n - 1, y0)) + 1]) // 2
                    ex = draw_bx + (edges[max(0, min(n - 1, x1))] + edges[max(0, min(n - 1, x1)) + 1]) // 2
                    ey = draw_by + (edges[max(0, min(n - 1, y1))] + edges[max(0, min(n - 1, y1)) + 1]) // 2
                    outer_w = max(2, int(round(6 * fade)))
                    inner_w = max(1, int(round(2 * fade)))
                    pygame.draw.line(self.surface, TEXT_ACCENT, (sx, sy), (ex, ey), outer_w)
                    pygame.draw.line(self.surface, BORDER_BRIGHT, (sx, sy), (ex, ey), inner_w)
                    if hit:
                        ring_r = max(3, int(round(4 + (1.0 - fade) * 8)))
                        pygame.draw.circle(self.surface, (254, 240, 138), (ex, ey), ring_r, 2)
            self.gd_lasers = alive_lasers
        finally:
            self.surface.set_clip(old_clip)

        # 12. Bottom-Left HUD (Hearts + Vertical 10-Segment HP Bar + Coins + Dual Shop + Host ABORT)
        self._render_gd_left_hud(me, zoomed=zoomed)

        # 13. Right-Hand Static SQUAD Sidebar + Bottom-Right Minimap (when zoom > 1.4x)
        gd_mm_px = min(sb_w, 152 if self.win_w >= 1080 else 124)
        show_mm = self._cam_mode == "lock_player" and eff_zoom > 1.4
        self._render_gd_right_sidebar(
            sb_x,
            hud_bottom + 10,
            sb_w,
            me,
            zoomed=zoomed,
            bottom_reserve=(gd_mm_px + 24) if show_mm else 14,
        )
        self._render_minimap(
            viewport_rect,
            draw_bx,
            draw_by,
            scaled_px,
            eff_zoom,
            n,
            now=now,
            right_edge_x=self.win_w - 16,
            mm_size=gd_mm_px,
        )

        # 13b. Collapsible In-Game Developer Mode Live Stats Console (top-left below HUD)
        self._render_gd_dev_console(hud_bottom)

        # 14. Red YOU Spawn Callout + 3-2-1-GO Countdown Overlay
        self._render_you_callout(me, draw_bx, draw_by, edges, n, cell_px, hud_bottom, sb_x - 8, now)
        self._render_countdown_overlay(viewport_rect.x if zoomed else bx, viewport_rect.y if zoomed else by, min(viewport_rect.width, viewport_rect.height) if zoomed else board_px, now)

        # 14b. Damage Hit Flash & Low-HP Creeping Red Vignette (over arena/HUD edges, below tutorial/settings)
        self._render_gd_damage_overlay(me, now)

        # 14c. Shop & [ REVIVE ] Hover Tooltips + 20% Screen Darken (300ms fade-in, below tutorial/settings)
        self._render_gd_hover_tooltip(now)

        # 15. Animated Guided Camera-Zoom Tutorial Overlay (purely local, non-blocking)
        if self._gd_tutorial_active:
            self._render_gd_tutorial_overlay(draw_bx, draw_by, scaled_px, viewport_rect, hud_bottom, n, me, now)

    def _draw_gd_ko_revive_indicator(
        self,
        cx: int,
        cy: int,
        player_r: int,
        min_y: int,
        revive_progress: float,
        now: float,
    ) -> None:
        """Draw either the 3s solid_neon #facc15 (50px) revive bar or REVIVE + 3 pulsing 'v' chevrons."""
        bar_col = GD_REVIVE_BAR_COLOR
        if revive_progress > 0.0:
            frac = max(0.0, min(1.0, float(revive_progress) / GD_TEAMMATE_REVIVE_SEC))
            bar_w = GD_REVIVE_BAR_WIDTH_PX
            bar_h = 8
            bar_x = cx - bar_w // 2
            bar_y = max(min_y + 16, cy - player_r - 16)
            # Crisp dark backing pill + REVIVING label above bar
            lbl_font = self.fonts.get(self._scaled_font_size(9), bold=True)
            lbl_surf = lbl_font.render("REVIVING", True, bar_col)
            pill_w = max(bar_w + 6, lbl_surf.get_width() + 8)
            pill_h = lbl_surf.get_height() + 4
            pill_rect = pygame.Rect(cx - pill_w // 2, max(min_y + 2, bar_y - pill_h - 2), pill_w, pill_h)
            pill_ov = pygame.Surface((pill_rect.width, pill_rect.height), pygame.SRCALPHA)
            pill_ov.fill((8, 10, 16, 220))
            self.surface.blit(pill_ov, pill_rect.topleft)
            self.surface.blit(lbl_surf, lbl_surf.get_rect(center=pill_rect.center))
            # Soft neon outer halo + solid_neon #facc15 fill + crisp white leading edge
            halo = pygame.Surface((bar_w + 6, bar_h + 6), pygame.SRCALPHA)
            pygame.draw.rect(halo, (bar_col[0], bar_col[1], bar_col[2], 95), halo.get_rect(), 2)
            self.surface.blit(halo, (bar_x - 3, bar_y - 3))
            bar_rect = pygame.Rect(bar_x, bar_y, bar_w, bar_h)
            pygame.draw.rect(self.surface, (10, 12, 18), bar_rect)
            inner_w = max(0, bar_w - 2)
            fill_w = max(1 if frac > 0.0 else 0, int(round(inner_w * frac)))
            if fill_w > 0:
                pygame.draw.rect(self.surface, bar_col, pygame.Rect(bar_x + 1, bar_y + 1, fill_w, bar_h - 2))
                lead_x = bar_x + 1 + max(0, fill_w - 2)
                pygame.draw.rect(self.surface, BORDER_BRIGHT, pygame.Rect(lead_x, bar_y + 1, min(2, fill_w), bar_h - 2))
            pygame.draw.rect(self.surface, BORDER_BRIGHT, bar_rect, 1)
        else:
            # 3 stacked downward 'v' chevron arrows gently pulsing downward in #facc15 + larger REVIVE text above
            bottom_tip_y = cy - player_r - 5
            arrow_depth = 4
            arrow_half_w = 6
            arrow_step = 7
            top_shoulder_y = bottom_tip_y - arrow_depth - 2 * arrow_step
            rev_font = self.fonts.get(self._scaled_font_size(15), bold=True)
            rev_surf = rev_font.render("REVIVE", True, bar_col)
            rev_shadow = rev_font.render("REVIVE", True, (8, 10, 16))
            rev_rect = rev_surf.get_rect(midbottom=(cx, top_shoulder_y - 4))
            self.surface.blit(rev_shadow, (rev_rect.x + 1, rev_rect.y + 1))
            self.surface.blit(rev_surf, rev_rect)
            for idx_a in range(3):
                # Traveling wave moving top (0) -> bottom (2), bottom tip points directly at player
                wave = 0.5 + 0.5 * math.sin(now * 6.5 - idx_a * 1.15)
                bright = 0.38 + 0.62 * wave
                col = (
                    _clamp_u8(bar_col[0] * bright),
                    _clamp_u8(bar_col[1] * bright),
                    _clamp_u8(bar_col[2] * bright),
                )
                ay = top_shoulder_y + idx_a * arrow_step
                pygame.draw.line(self.surface, col, (cx - arrow_half_w, ay), (cx, ay + arrow_depth), 2)
                pygame.draw.line(self.surface, col, (cx, ay + arrow_depth), (cx + arrow_half_w, ay), 2)

    def _render_gd_hover_tooltip(self, now: float) -> None:
        """Render 20%-dim non-blocking hover tooltip for Shop & [ REVIVE ] buttons (300ms fade-in)."""
        if self._settings_open or self._gd_tutorial_active or self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            self._gd_hover_tooltip_cid = None
            self._gd_hover_tooltip_alpha_t = 0.0
            self._last_gd_tooltip_rect = pygame.Rect(0, 0, 0, 0)
            self._last_gd_tooltip_dim_alpha = 0
            return

        hovered_ctrl: UIControl | None = None
        for ctrl in reversed(self.controls):
            if ctrl.cid in GD_HOVER_TOOLTIPS and ctrl.rect.collidepoint(self.mouse_pos):
                hovered_ctrl = ctrl
                break

        if hovered_ctrl is None:
            self._gd_hover_tooltip_cid = None
            self._gd_hover_tooltip_alpha_t = 0.0
            self._last_gd_tooltip_rect = pygame.Rect(0, 0, 0, 0)
            self._last_gd_tooltip_dim_alpha = 0
            return

        if self._gd_hover_tooltip_cid is None:
            self._gd_hover_tooltip_started_at = float(now)
        self._gd_hover_tooltip_cid = hovered_ctrl.cid

        elapsed = max(0.0, float(now) - self._gd_hover_tooltip_started_at)
        t = 1.0 if GD_TOOLTIP_FADE_SEC <= 0.0 else max(0.0, min(1.0, elapsed / GD_TOOLTIP_FADE_SEC))
        self._gd_hover_tooltip_alpha_t = t
        dim_alpha = _clamp_u8(round(GD_TOOLTIP_DIM_ALPHA * t))
        self._last_gd_tooltip_dim_alpha = dim_alpha

        spec = GD_HOVER_TOOLTIPS[hovered_ctrl.cid]
        accent = tuple(_clamp_u8(c) for c in spec["accent"])

        # Snapshot hovered button pixels so it stays crisp & bright ABOVE the 20% screen dim layer
        surf_bounds = self.surface.get_rect()
        btn_clip = hovered_ctrl.rect.clip(surf_bounds)
        btn_snap = self.surface.subsurface(btn_clip).copy() if btn_clip.width > 0 and btn_clip.height > 0 else None

        if dim_alpha > 0:
            dim_ov = pygame.Surface((self.win_w, self.win_h), pygame.SRCALPHA)
            dim_ov.fill((0, 0, 0, dim_alpha))
            self.surface.blit(dim_ov, (0, 0))

        if btn_snap is not None:
            self.surface.blit(btn_snap, btn_clip.topleft)
            pygame.draw.rect(self.surface, accent, hovered_ctrl.rect, 2)

        # Build crisp Silkscreen retro tooltip card
        pad = 12
        card_w = min(312, max(230, self.win_w - 32))
        title_font = self.fonts.get(self._scaled_font_size(12), bold=True)
        tag_font = self.fonts.get(self._scaled_font_size(10), bold=True)
        desc_font = self.fonts.get(self._scaled_font_size(11), bold=False)

        title_s = title_font.render(str(spec["title"]), True, TEXT_PRIMARY)
        tag_s = tag_font.render(str(spec["tag"]), True, accent)
        tag_pill_w = tag_s.get_width() + 10
        tag_pill_h = tag_s.get_height() + 4
        header_h = max(title_s.get_height(), tag_pill_h) + 6

        desc_lines = self._wrap_text_lines(str(spec["desc"]), desc_font, card_w - pad * 2)
        line_h = desc_font.get_height() + 4
        card_h = pad + header_h + 8 + len(desc_lines) * line_h + pad

        bounds = pygame.Rect(12, 12, max(card_w, self.win_w - 24), max(card_h, self.win_h - 24))
        if hovered_ctrl.cid == "btn_gd_revive":
            cand = pygame.Rect(hovered_ctrl.rect.right - card_w, hovered_ctrl.rect.bottom + 10, card_w, card_h)
        else:
            cand = pygame.Rect(hovered_ctrl.rect.left, hovered_ctrl.rect.top - card_h - 10, card_w, card_h)
        card_rect = cand.clamp(bounds)
        if card_rect.colliderect(hovered_ctrl.rect):
            alt = pygame.Rect(hovered_ctrl.rect.right + 12, hovered_ctrl.rect.top, card_w, card_h).clamp(bounds)
            if not alt.colliderect(hovered_ctrl.rect):
                card_rect = alt
        self._last_gd_tooltip_rect = card_rect

        card_alpha = _clamp_u8(round(255.0 * t))
        if card_alpha > 0:
            card_surf = pygame.Surface((card_rect.width, card_rect.height), pygame.SRCALPHA)
            card_surf.fill((11, 14, 21, 246))
            pygame.draw.rect(card_surf, (accent[0], accent[1], accent[2], 255), card_surf.get_rect(), 2)
            # Title + Hotkey/Cost Pill + Divider + Wrapped Description
            card_surf.blit(title_s, (pad, pad + (header_h - 6 - title_s.get_height()) // 2))
            pill_r = pygame.Rect(card_rect.width - pad - tag_pill_w, pad, tag_pill_w, tag_pill_h)
            pygame.draw.rect(card_surf, (accent[0], accent[1], accent[2], 34), pill_r)
            pygame.draw.rect(card_surf, (accent[0], accent[1], accent[2], 220), pill_r, 1)
            card_surf.blit(tag_s, tag_s.get_rect(center=pill_r.center))
            div_y = pad + header_h
            pygame.draw.line(card_surf, (44, 54, 70, 255), (pad, div_y), (card_rect.width - pad, div_y), 1)
            dy = div_y + 8
            for line in desc_lines:
                ls = desc_font.render(line, True, (206, 216, 232))
                card_surf.blit(ls, (pad, dy))
                dy += line_h
            card_surf.set_alpha(card_alpha)
            self.surface.blit(card_surf, card_rect.topleft)

    def _compute_gd_hit_peak_alpha(self, damage: float) -> float:
        dmg = max(0.0, float(damage))
        scale = max(0.55, min(1.35, 0.55 + 0.45 * (dmg / 20.0)))
        return min(0.85, GD_HIT_FLASH_PEAK_OPACITY * scale)

    def _trigger_gd_hit_flash(self, damage: float, now: float) -> None:
        cur_alpha = self._sample_gd_hit_flash_alpha(now)
        base_peak = self._compute_gd_hit_peak_alpha(damage)
        eff_peak = max(base_peak, min(0.85, cur_alpha + 0.08)) if cur_alpha > 0.002 else base_peak
        self._gd_hit_flash_active = True
        self._gd_hit_flash_start_at = float(now)
        self._gd_hit_flash_start_alpha = min(cur_alpha, eff_peak)
        self._gd_hit_flash_peak_alpha = eff_peak

    def _sample_gd_hit_flash_alpha(self, now: float) -> float:
        if not self._gd_hit_flash_active:
            return 0.0
        elapsed = float(now) - self._gd_hit_flash_start_at
        total = GD_HIT_FLASH_FADE_IN_SEC + GD_HIT_FLASH_HOLD_SEC + GD_HIT_FLASH_FADE_OUT_SEC
        if elapsed < 0.0:
            return max(0.0, min(0.85, self._gd_hit_flash_start_alpha))
        if elapsed >= total:
            self._gd_hit_flash_active = False
            self._gd_hit_flash_start_alpha = 0.0
            self._gd_hit_flash_peak_alpha = 0.0
            return 0.0
        if elapsed < GD_HIT_FLASH_FADE_IN_SEC and GD_HIT_FLASH_FADE_IN_SEC > 0.0:
            t = elapsed / GD_HIT_FLASH_FADE_IN_SEC
            eased = 1.0 - (1.0 - t) ** 2
            return self._gd_hit_flash_start_alpha + (self._gd_hit_flash_peak_alpha - self._gd_hit_flash_start_alpha) * eased
        if elapsed < GD_HIT_FLASH_FADE_IN_SEC + GD_HIT_FLASH_HOLD_SEC:
            return self._gd_hit_flash_peak_alpha
        out_elapsed = elapsed - GD_HIT_FLASH_FADE_IN_SEC - GD_HIT_FLASH_HOLD_SEC
        t = min(1.0, out_elapsed / GD_HIT_FLASH_FADE_OUT_SEC) if GD_HIT_FLASH_FADE_OUT_SEC > 0.0 else 1.0
        return self._gd_hit_flash_peak_alpha * ((1.0 - t) ** 1.85)

    def _compute_gd_low_hp_target(self, me: dict[str, Any] | None) -> tuple[float, float, float]:
        """Return steady (target_alpha, target_spread_pct, severity) for low-HP vignette (no heartbeat pulse)."""
        if not GD_LOW_HP_ENABLED or me is None or me.get("knocked_out"):
            return (0.0, 0.0, 0.0)
        hp_pct = float(me.get("hp", 100.0))
        if hp_pct <= 0.0 or hp_pct >= GD_LOW_HP_THRESHOLD_PCT:
            return (0.0, 0.0, 0.0)
        linear_sev = max(0.0, min(1.0, (GD_LOW_HP_THRESHOLD_PCT - hp_pct) / GD_LOW_HP_THRESHOLD_PCT))
        severity = linear_sev ** 1.15
        alpha = min(GD_LOW_HP_MAX_OPACITY, GD_LOW_HP_MAX_OPACITY * severity)
        max_spread = float(GD_LOW_HP_CREEP_SPREAD_PCT)
        min_spread = float(GD_LOW_HP_MIN_SPREAD_PCT)
        spread_pct = min_spread + (max_spread - min_spread) * (linear_sev ** 0.90)
        return (alpha, spread_pct, severity)

    def _update_gd_low_hp_creep(self, me: dict[str, Any] | None, now: float) -> tuple[float, float, float]:
        if me is None or me.get("knocked_out"):
            self._gd_low_hp_disp_alpha = 0.0
            self._gd_low_hp_disp_spread = 0.0
            self._gd_low_hp_disp_sev = 0.0
            self._gd_low_hp_last_ts = float(now)
            return (0.0, 0.0, 0.0)

        target_alpha, target_spread, target_sev = self._compute_gd_low_hp_target(me)
        if self._gd_low_hp_last_ts is None:
            dt = 0.0
            snap = True
        else:
            dt = max(0.0, min(0.25, float(now) - self._gd_low_hp_last_ts))
            snap = False
        self._gd_low_hp_last_ts = float(now)

        if snap:
            self._gd_low_hp_disp_alpha = target_alpha
            self._gd_low_hp_disp_spread = target_spread
            self._gd_low_hp_disp_sev = target_sev
        elif dt > 0.0:
            k = 1.0 - math.exp(-dt * 9.0)
            if target_alpha > 0.0 and self._gd_low_hp_disp_spread <= 0.0:
                self._gd_low_hp_disp_spread = target_spread
            spread_goal = target_spread if target_alpha > 0.0 else float(GD_LOW_HP_MIN_SPREAD_PCT)
            self._gd_low_hp_disp_alpha += (target_alpha - self._gd_low_hp_disp_alpha) * k
            self._gd_low_hp_disp_spread += (spread_goal - self._gd_low_hp_disp_spread) * k
            self._gd_low_hp_disp_sev += (target_sev - self._gd_low_hp_disp_sev) * k
            if target_alpha <= 0.0 and self._gd_low_hp_disp_alpha < 0.003:
                self._gd_low_hp_disp_alpha = 0.0
                self._gd_low_hp_disp_spread = 0.0
                self._gd_low_hp_disp_sev = 0.0

        return (self._gd_low_hp_disp_alpha, self._gd_low_hp_disp_spread, self._gd_low_hp_disp_sev)

    def _get_cached_vignette_strips(
        self,
        spread_pct: float,
        opacity: float,
        tone: str,
    ) -> tuple[pygame.Surface, pygame.Surface, pygame.Surface, pygame.Surface, int, int]:
        w = max(1, int(self.win_w))
        h = max(1, int(self.win_h))
        spread_bucket = max(12, min(52, int(round(float(spread_pct) / 6.0) * 6)))
        alpha_bucket = max(1, min(16, int(round(max(0.0, min(1.0, float(opacity))) * 16.0))))
        key = (w, h, spread_bucket, alpha_bucket, tone)
        cached = self._gd_vignette_cache.get(key)
        if cached is not None:
            return cached
        if len(self._gd_vignette_cache) >= _GD_VIGNETTE_CACHE_MAX:
            oldest_key = next(iter(self._gd_vignette_cache))
            self._gd_vignette_cache.pop(oldest_key, None)
        color = GD_HIT_FLASH_COLOR if tone == "flash" else GD_LOW_HP_CREEP_COLOR
        strips = build_edge_vignette_strips(w, h, color, float(spread_bucket), alpha_bucket / 16.0)
        self._gd_vignette_cache[key] = strips
        return strips

    def _blit_vignette_strips(
        self,
        strips: tuple[pygame.Surface, pygame.Surface, pygame.Surface, pygame.Surface, int, int],
    ) -> None:
        top_s, bot_s, left_s, right_s, bw, bh = strips
        w = max(1, int(self.win_w))
        h = max(1, int(self.win_h))
        self.surface.blit(top_s, (0, 0))
        self.surface.blit(bot_s, (0, h - bh))
        self.surface.blit(left_s, (0, 0))
        self.surface.blit(right_s, (w - bw, 0))

    def _render_gd_damage_overlay(self, me: dict[str, Any] | None, now: float) -> None:
        if self.screen != "GAME" or self.gamemode != protocol.MODE_GROUND:
            return
        if me is None or me.get("knocked_out"):
            self._clear_gd_damage_indicators()
            return

        creep_alpha, creep_spread, _ = self._update_gd_low_hp_creep(me, now)
        hit_alpha = self._sample_gd_hit_flash_alpha(now)

        if creep_alpha > 0.002 and creep_spread > 0.5:
            self._blit_vignette_strips(self._get_cached_vignette_strips(creep_spread, creep_alpha, "creep"))

        if hit_alpha > 0.002:
            self._blit_vignette_strips(self._get_cached_vignette_strips(float(GD_HIT_FLASH_SPREAD_PCT), hit_alpha, "flash"))

    def _wrap_text_lines(self, text: str, font: pygame.font.Font, max_width: int) -> list[str]:
        words = text.split(" ")
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if font.size(candidate)[0] <= max_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines or [""]

    def _render_gd_tutorial_overlay(
        self,
        draw_bx: int,
        draw_by: int,
        scaled_px: int,
        viewport_rect: pygame.Rect,
        hud_bottom: int,
        n: int,
        me: dict[str, Any] | None,
        now: float,
    ) -> None:
        idx = max(0, min(len(GD_TUTORIAL_SLIDES) - 1, self._gd_tutorial_slide_idx))
        slide = GD_TUTORIAL_SLIDES[idx]
        sid = str(slide["id"])
        kind = str(slide["kind"])
        accent = tuple(_clamp_u8(c) for c in slide["accent"])
        elapsed = max(0.0, now - self._gd_tutorial_slide_started_at)
        dur = max(0.1, float(slide.get("duration_sec", GD_TUTORIAL_SLIDE_DURATION_SEC)))
        fade_t = max(0.0, min(1.0, elapsed / GD_TUTORIAL_TEXT_FADE_SEC))
        progress_frac = max(0.0, min(1.0, elapsed / dur))

        # 1. Determine spotlight hole rect (map target on Slides 1-4, HUD rects on Slides 5-6, NONE on Slide 7 outro)
        cell_px = scaled_px / max(1, n)
        is_outro = kind == "outro"
        if is_outro:
            hole_rect = pygame.Rect(0, 0, 0, 0)
            self._last_gd_tutorial_spotlight_rect = hole_rect
            self._last_gd_tutorial_backdrop_alpha = 0
        else:
            if kind == "hud_status" and self._last_gd_status_hud_rect.width > 0:
                hole_rect = self._last_gd_status_hud_rect.inflate(10, 10)
            elif kind == "hud_shop" and self._last_gd_shop_hud_rect.width > 0:
                hole_rect = self._last_gd_shop_hud_rect.inflate(10, 10)
            else:
                tx, ty, _ = self._resolve_gd_tutorial_target(slide, n, me, now)
                sx = draw_bx + int(round((tx / max(1, n)) * scaled_px))
                sy = draw_by + int(round((ty / max(1, n)) * scaled_px))
                if sid == "enemy-units":
                    spot_sz = max(76, min(180, int(round(cell_px * 2.6))))
                elif sid == "territory":
                    spot_sz = max(100, min(230, int(round(cell_px * 4.0))))
                else:
                    spot_sz = max(84, min(210, int(round(cell_px * 3.6))))
                hole_rect = pygame.Rect(sx - spot_sz // 2, sy - spot_sz // 2, spot_sz, spot_sz)
                hole_rect.clamp_ip(viewport_rect.inflate(-16, -16))
            hole_rect = hole_rect.clip(pygame.Rect(4, 4, max(8, self.win_w - 8), max(8, self.win_h - 8)))
            self._last_gd_tutorial_spotlight_rect = hole_rect

            # 2. Dimmed backdrop (alpha=153) with crystal-clear spotlight cutout + glowing spotlight border
            dim_alpha = _clamp_u8(GD_TUTORIAL_BACKDROP_ALPHA)
            self._last_gd_tutorial_backdrop_alpha = dim_alpha
            backdrop = pygame.Surface((self.win_w, self.win_h), pygame.SRCALPHA)
            backdrop.fill((4, 6, 10, dim_alpha))
            if hole_rect.width > 0 and hole_rect.height > 0:
                backdrop.fill((0, 0, 0, 0), hole_rect)
                glow_steps = 4
                for step in range(glow_steps, 0, -1):
                    inflate_px = int(round((GD_TUTORIAL_SPOTLIGHT_GLOW_PX * step) / glow_steps))
                    glow_alpha = _clamp_u8(22 + (glow_steps - step) * 26)
                    g_rect = hole_rect.inflate(inflate_px * 2, inflate_px * 2)
                    pygame.draw.rect(backdrop, (accent[0], accent[1], accent[2], glow_alpha), g_rect, 2)
                pygame.draw.rect(backdrop, (accent[0], accent[1], accent[2], _clamp_u8(245)), hole_rect, 2)
            self.surface.blit(backdrop, (0, 0))

        # 3. Measure button widths dynamically (safe for focused `> ... <` at 100%/115%/130%) & position callout card
        pad = 16
        is_last = idx + 1 >= len(GD_TUTORIAL_SLIDES)
        next_lbl = "[ FINISH ]" if is_last else "[ NEXT ]"
        prev_w = self._measure_btn_width("[ PREV ]", 11, min_w=96)
        skip_w = self._measure_btn_width("[ SKIP ]", 11, min_w=96)
        next_w = self._measure_btn_width(next_lbl, 11, min_w=112)
        min_btns_card_w = prev_w + skip_w + next_w + 24 + pad * 2
        card_w = min(max(300, self.win_w - 32), max(468, min_btns_card_w))
        title_font = self.fonts.get(self._scaled_font_size(15), bold=True)
        desc_font = self.fonts.get(self._scaled_font_size(11), bold=False)
        desc_lines = self._wrap_text_lines(str(slide["desc"]), desc_font, card_w - pad * 2)
        line_h = desc_font.get_height() + 4
        header_h = max(24, title_font.get_height() + 6)
        btn_row_h = 30
        prog_h = 4
        card_h = pad + header_h + 6 + len(desc_lines) * line_h + 14 + btn_row_h + 12 + prog_h

        bounds = pygame.Rect(16, hud_bottom + 12, max(card_w, self.win_w - 32), max(card_h, self.win_h - hud_bottom - 24))
        if is_outro:
            card_rect = pygame.Rect(bounds.centerx - card_w // 2, bounds.bottom - card_h - 4, card_w, card_h).clamp(bounds)
        else:
            avoid = hole_rect.inflate(18, 18)
            cx_center = max(bounds.left, min(bounds.right - card_w, hole_rect.centerx - card_w // 2))
            if kind in ("hud_status", "hud_shop"):
                candidates = [
                    pygame.Rect(hole_rect.right + 22, min(bounds.bottom - card_h, max(bounds.top, hole_rect.centery - card_h // 2)), card_w, card_h),
                    pygame.Rect(bounds.centerx - card_w // 2, bounds.top + 16, card_w, card_h),
                    pygame.Rect(bounds.right - card_w, bounds.top + 16, card_w, card_h),
                ]
            else:
                candidates = [
                    pygame.Rect(cx_center, hole_rect.bottom + 20, card_w, card_h),
                    pygame.Rect(cx_center, hole_rect.top - card_h - 20, card_w, card_h),
                    pygame.Rect(hole_rect.right + 20, max(bounds.top, min(bounds.bottom - card_h, hole_rect.centery - card_h // 2)), card_w, card_h),
                    pygame.Rect(hole_rect.left - card_w - 20, max(bounds.top, min(bounds.bottom - card_h, hole_rect.centery - card_h // 2)), card_w, card_h),
                ]
            card_rect = None
            for cand in candidates:
                clamped = cand.clamp(bounds)
                if not clamped.colliderect(avoid):
                    card_rect = clamped
                    break
            if card_rect is None:
                card_rect = pygame.Rect(bounds.centerx - card_w // 2, bounds.bottom - card_h, card_w, card_h).clamp(bounds)
        self._last_gd_tutorial_card_rect = card_rect

        # 4. Draw callout card frame + fade-in (680ms) text + 5s auto-advance progress bar
        card_surf = pygame.Surface((card_rect.width, card_rect.height), pygame.SRCALPHA)
        card_bg_alpha = _clamp_u8(236)
        card_surf.fill((12, 15, 21, card_bg_alpha))
        pygame.draw.rect(card_surf, (accent[0], accent[1], accent[2], _clamp_u8(240)), card_surf.get_rect(), 2)
        self.surface.blit(card_surf, card_rect.topleft)

        text_alpha = _clamp_u8(fade_t * 255.0)
        y_slide = int(round((1.0 - fade_t) * 6.0))
        if text_alpha > 0:
            content_surf = pygame.Surface((card_rect.width, card_rect.height), pygame.SRCALPHA)
            title_surf = title_font.render(str(slide["title"]), True, accent)
            content_surf.blit(title_surf, (pad, pad + y_slide))
            step_font = self.fonts.get(self._scaled_font_size(11), bold=False)
            step_surf = step_font.render(f"{idx + 1} / {len(GD_TUTORIAL_SLIDES)}", True, TEXT_MUTED)
            content_surf.blit(step_surf, (card_rect.width - pad - step_surf.get_width(), pad + 2 + y_slide))
            dy = pad + header_h + 6 + y_slide
            for line in desc_lines:
                ls = desc_font.render(line, True, TEXT_PRIMARY)
                content_surf.blit(ls, (pad, dy))
                dy += line_h
            content_surf.set_alpha(text_alpha)
            self.surface.blit(content_surf, card_rect.topleft)

        # Bottom controls: [ PREV ]  [ SKIP ]  [ NEXT ] / [ FINISH ]
        btn_y = card_rect.bottom - prog_h - 10 - btn_row_h
        self._add_button(
            "btn_gd_tut_prev",
            pygame.Rect(card_rect.x + pad, btn_y, prev_w, btn_row_h),
            "[ PREV ]",
            lambda t=now: self._gd_tutorial_prev(t),
            enabled=(idx > 0),
            font_size=11,
        )
        self._add_button(
            "btn_gd_tut_skip",
            pygame.Rect(card_rect.x + pad + prev_w + 8, btn_y, skip_w, btn_row_h),
            "[ SKIP ]",
            self._skip_gd_tutorial,
            accent=TEXT_MUTED,
            font_size=11,
        )
        self._add_button(
            "btn_gd_tut_next",
            pygame.Rect(card_rect.right - pad - next_w, btn_y, next_w, btn_row_h),
            next_lbl,
            lambda t=now: self._gd_tutorial_next(t),
            accent=TEXT_SUCCESS if is_last else accent,
            font_size=11,
        )

        # 5s Auto-Advance Progress Bar
        prog_rect = pygame.Rect(card_rect.x + 2, card_rect.bottom - prog_h - 2, max(1, card_rect.width - 4), prog_h)
        pygame.draw.rect(self.surface, (24, 30, 40), prog_rect)
        fill_w = max(0, int(round(prog_rect.width * progress_frac)))
        if fill_w > 0:
            pygame.draw.rect(self.surface, accent, pygame.Rect(prog_rect.x, prog_rect.y, fill_w, prog_h))

    def _render_gd_dev_console(self, hud_bottom: int) -> None:
        if not self._is_gd_dev_console_available():
            self._last_dev_panel_rect = pygame.Rect(0, 0, 0, 0)
            return

        btn_rect = pygame.Rect(14, hud_bottom + 10, 88, 24)
        self._add_button(
            "btn_dev_console",
            btn_rect,
            "[ DEV ^ ]" if self._dev_console_open else "[ DEV v ]",
            lambda: setattr(self, "_dev_console_open", not self._dev_console_open),
            enabled=True,
            selected=self._dev_console_open,
            accent=TEXT_WARN,
            font_size=11,
        )

        stats = self.gd_dev_stats
        if self._dev_console_open:
            compact = self.win_h < 700
            row_h = 19 if compact else 21
            header_h = 24
            panel_w = 264
            panel_h = header_h + len(_GD_DEV_STAT_SPECS) * row_h + 8
            panel_rect = pygame.Rect(14, btn_rect.bottom + 4, panel_w, panel_h)
            self._last_dev_panel_rect = panel_rect

            ov = pygame.Surface((panel_rect.width, panel_rect.height), pygame.SRCALPHA)
            ov.fill((10, 12, 16, 224))
            self.surface.blit(ov, panel_rect.topleft)
            pygame.draw.rect(self.surface, TEXT_WARN, panel_rect, 1)

            self._draw_text("DEV STATS", panel_rect.x + 8, panel_rect.y + header_h // 2, size=10, color=TEXT_WARN, bold=True, align="midleft")
            self._add_button(
                "btn_dev_all",
                pygame.Rect(panel_rect.right - 108, panel_rect.y + 3, 48, 18),
                "ALL",
                lambda: self._dev_stat_toggles.update({k: True for k, _, _ in _GD_DEV_STAT_SPECS}),
                accent=TEXT_SUCCESS,
                font_size=10,
            )
            self._add_button(
                "btn_dev_none",
                pygame.Rect(panel_rect.right - 56, panel_rect.y + 3, 50, 18),
                "NONE",
                lambda: self._dev_stat_toggles.update({k: False for k, _, _ in _GD_DEV_STAT_SPECS}),
                accent=TEXT_MUTED,
                font_size=10,
            )
            pygame.draw.line(self.surface, BORDER_DIM, (panel_rect.x + 4, panel_rect.y + header_h), (panel_rect.right - 4, panel_rect.y + header_h), 1)

            ry = panel_rect.y + header_h + 4
            for key, lbl, _ in _GD_DEV_STAT_SPECS:
                checked = bool(self._dev_stat_toggles.get(key, False))
                row_rect = pygame.Rect(panel_rect.x + 4, ry, panel_rect.width - 8, row_h - 1)
                self.controls.append(
                    UIControl(
                        cid=f"btn_dev_stat_{key}",
                        rect=row_rect,
                        kind="button",
                        enabled=True,
                        on_activate=lambda k=key: self._dev_stat_toggles.__setitem__(k, not self._dev_stat_toggles.get(k, False)),
                    )
                )
                if row_rect.collidepoint(self.mouse_pos):
                    pygame.draw.rect(self.surface, (24, 30, 40), row_rect)
                box_txt = "[x]" if checked else "[ ]"
                self._draw_text(box_txt, row_rect.x + 4, row_rect.centery, size=11, color=TEXT_SUCCESS if checked else BORDER_DIM, bold=False, align="midleft")
                self._draw_text(lbl, row_rect.x + 28, row_rect.centery, size=11, color=TEXT_ACCENT if checked else TEXT_MUTED, bold=False, align="midleft")
                val_txt = _format_gd_dev_stat(key, stats, client=self.client)
                self._draw_text(
                    val_txt,
                    row_rect.right - 4,
                    row_rect.centery,
                    size=11,
                    color=TEXT_PRIMARY if checked else TEXT_MUTED,
                    bold=False,
                    align="midright",
                    max_width=row_rect.width - 78,
                )
                ry += row_h
        else:
            self._last_dev_panel_rect = pygame.Rect(0, 0, 0, 0)
            pinned = [(k, lbl) for k, lbl, _ in _GD_DEV_STAT_SPECS if self._dev_stat_toggles.get(k, False)]
            if not pinned:
                return
            row_h = 16
            box_w = 244
            box_h = len(pinned) * row_h + 8
            box_rect = pygame.Rect(14, btn_rect.bottom + 4, box_w, box_h)
            ov = pygame.Surface((box_rect.width, box_rect.height), pygame.SRCALPHA)
            ov.fill((10, 12, 16, 185))
            self.surface.blit(ov, box_rect.topleft)
            pygame.draw.rect(self.surface, BORDER_DIM, box_rect, 1)
            ry = box_rect.y + 4
            for key, lbl in pinned:
                cy = ry + row_h // 2
                self._draw_text(lbl, box_rect.x + 6, cy, size=11, color=TEXT_WARN, bold=False, align="midleft")
                val_txt = _format_gd_dev_stat(key, stats, client=self.client)
                self._draw_text(val_txt, box_rect.right - 6, cy, size=11, color=TEXT_PRIMARY, bold=False, align="midright", max_width=box_rect.width - 62)
                ry += row_h

    def _render_gd_left_hud(self, me: dict[str, Any] | None, zoomed: bool = False) -> None:
        hud_x = 16
        abort_top = self.win_h - 46
        large_hud = self.win_w >= 1040 and self.win_h >= 700
        if large_hud:
            bar_w = 48
            bar_h = min(226, max(210, int(self.win_h * 0.28)))
            bar_bottom = abort_top - 36
            bar_top = bar_bottom - bar_h
            hp_label_y = bar_top - 26
            hearts_y = hp_label_y - 26
            heart_scale = 3
            heart_step = 25
            hp_font_sz = 16
            pct_font_sz = 15
            coin_r = 10
            coin_font_sz = 16
            shop_gap = 8
            card_w = 82
            shop_h = 98
        else:
            bar_w = 38
            bar_h = min(168, max(124, self.win_h - 320))
            bar_bottom = abort_top - 32
            bar_top = bar_bottom - bar_h
            hp_label_y = bar_top - 22
            hearts_y = hp_label_y - 22
            heart_scale = 2
            heart_step = 18
            hp_font_sz = 13
            pct_font_sz = 12
            coin_r = 8
            coin_font_sz = 13
            shop_gap = 6
            card_w = 64
            shop_h = 76

        bar_outer = pygame.Rect(hud_x, bar_top, bar_w, bar_h)
        shop_x = bar_outer.right + (12 if large_hud else 10)
        shop_y = bar_bottom - shop_h
        med_rect = pygame.Rect(shop_x, shop_y, card_w, shop_h)
        ally_rect = pygame.Rect(shop_x + card_w + shop_gap, shop_y, card_w, shop_h)
        self._last_gd_hp_bar_rect = bar_outer
        self._last_gd_medkit_rect = med_rect
        self._last_gd_ally_btn_rect = ally_rect
        self._last_gd_hearts_top = hearts_y
        coin_font_h = self.fonts.get(self._scaled_font_size(coin_font_sz), bold=False).get_height()
        coin_y = shop_y - coin_r - (10 if large_hud else 8)
        coin_text_y = coin_y - coin_r - 6 - coin_font_h
        status_left = hud_x - 4
        status_top = hearts_y - 4
        status_right = max(bar_outer.right + 4, ally_rect.right + 2)
        status_bottom = bar_outer.bottom + (22 if large_hud else 18)
        self._last_gd_status_hud_rect = pygame.Rect(
            status_left,
            status_top,
            max(16, status_right - status_left),
            max(16, status_bottom - status_top),
        )
        self._last_gd_shop_hud_rect = med_rect.union(ally_rect)
        # Keep coins visually inside status spotlight (coins sit cleanly above shop cards)
        coins_block = pygame.Rect(
            med_rect.left - 2,
            coin_text_y - 4,
            max(16, ally_rect.right - med_rect.left + 4),
            (coin_y + coin_r + 4) - (coin_text_y - 4),
        )
        self._last_gd_status_hud_rect = self._last_gd_status_hud_rect.union(coins_block)

        # Subtle dark backing behind bottom-left HUD cluster when zoomed over bright map tiles
        if zoomed:
            back_rect = pygame.Rect(
                max(4, hud_x - 8),
                max(60, hearts_y - 8),
                (ally_rect.right + 8) - max(4, hud_x - 8),
                (self.win_h - 8) - max(60, hearts_y - 8),
            )
            back_ov = pygame.Surface((back_rect.width, back_rect.height), pygame.SRCALPHA)
            back_ov.fill((10, 12, 16, 188))
            self.surface.blit(back_ov, back_rect.topleft)
            pygame.draw.rect(self.surface, (42, 50, 62), back_rect, 1)

        max_lives = gd_gfx.GD_DIFFICULTY_MAX_LIVES.get(self.gd_difficulty, 2)
        lives = int(me.get("lives", max_lives)) if me else max_lives
        for i in range(max_lives):
            gd_gfx.draw_pixel_heart(self.surface, hud_x + i * heart_step, hearts_y, scale=heart_scale, filled=(i < lives))

        self._draw_text("HP", hud_x, hp_label_y, size=hp_font_sz, color=TEXT_PRIMARY, bold=False)

        pygame.draw.rect(self.surface, (14, 16, 20), bar_outer)
        pygame.draw.rect(self.surface, BORDER_BRIGHT, bar_outer, 2)

        is_ko = bool(me and me.get("knocked_out"))
        if me is not None:
            pid_me = str(me.get("player_id", ""))
            raw_hp = 0.0 if is_ko else float(me.get("hp", 100.0))
            disp_hp = max(0.0, min(100.0, self._gd_display_hp.get(pid_me, raw_hp)))
        else:
            disp_hp = 100.0
        hp_pct = max(0, min(100, int(round(disp_hp))))
        show_ko = is_ko and disp_hp <= 0.5
        hp_col = TEXT_SUCCESS if hp_pct > 50 else (TEXT_WARN if hp_pct > 25 else TEXT_ERROR)
        hi_col = (180, 255, 205) if hp_pct > 50 else ((254, 240, 138) if hp_pct > 25 else (254, 202, 202))

        segs = 10
        seg_gap = 4 if large_hud else 3
        inner_h = bar_outer.height - 10
        seg_h = max(4, (inner_h - seg_gap * (segs - 1)) // segs)
        for s_idx in range(segs):
            sy = bar_outer.bottom - 5 - (s_idx + 1) * seg_h - s_idx * seg_gap
            s_rect = pygame.Rect(bar_outer.x + 5, sy, bar_outer.width - 10, seg_h)
            threshold = (s_idx + 1) * 10.0
            if disp_hp >= threshold:
                pygame.draw.rect(self.surface, hp_col, s_rect)
                pygame.draw.rect(self.surface, hi_col, (s_rect.x, s_rect.y, s_rect.width, 2))
            elif disp_hp > s_idx * 10.0:
                frac = (disp_hp - s_idx * 10.0) / 10.0
                ph = max(2, round(s_rect.height * frac))
                pygame.draw.rect(self.surface, (32, 36, 44), s_rect)
                pygame.draw.rect(self.surface, hp_col, (s_rect.x, s_rect.bottom - ph, s_rect.width, ph))
            else:
                pygame.draw.rect(self.surface, (26, 30, 36), s_rect)

        self._draw_text("KO" if show_ko else f"{hp_pct}%", bar_outer.centerx, bar_outer.bottom + (6 if large_hud else 5), size=pct_font_sz, color=TEXT_ERROR if show_ko else hp_col, bold=False, align="center")

        # Coins neatly stacked directly above Dual Shop beside the HP bar (measured height -> zero overlap!)
        y_coins = int(me.get("yellow_coins", 0)) if me else 0
        r_coins = int(me.get("red_coins", 0)) if me else 0
        coin_txt_max_w = max(32, card_w + shop_gap - 4)
        y_txt_rect = self._draw_text(
            str(y_coins),
            med_rect.centerx,
            coin_text_y,
            size=coin_font_sz,
            color=TEXT_WARN,
            bold=False,
            align="center",
            max_width=coin_txt_max_w,
        )
        gd_gfx.draw_pixel_coin(self.surface, med_rect.centerx, coin_y, coin_r, "yellow")
        y_icon_rect = pygame.Rect(med_rect.centerx - coin_r, coin_y - coin_r, coin_r * 2, coin_r * 2)

        r_txt_rect = self._draw_text(
            str(r_coins),
            ally_rect.centerx,
            coin_text_y,
            size=coin_font_sz,
            color=protocol.FRUIT_RGB,
            bold=False,
            align="center",
            max_width=coin_txt_max_w,
        )
        gd_gfx.draw_pixel_coin(self.surface, ally_rect.centerx, coin_y, coin_r, "red")
        r_icon_rect = pygame.Rect(ally_rect.centerx - coin_r, coin_y - coin_r, coin_r * 2, coin_r * 2)
        self._last_gd_coin_rects = (y_txt_rect, y_icon_rect, r_txt_rect, r_icon_rect)

        # Dual Shop Cards (Medkit + Reinforcement) positioned right beside the HP bar at bottom-left
        med_cd = max(0.0, float(me.get("medkit_cd", 0.0))) if me else 0.0
        ally_cd = max(0.0, float(me.get("ally_buy_cd", 0.0))) if me else 0.0
        cost_sz = 11 if large_hud else 10
        cy_cost = med_rect.bottom - 14

        can_med = self._can_buy_gd_medkit(me)
        self.controls.append(UIControl(cid="btn_medkit", rect=med_rect, kind="button", enabled=can_med, on_activate=self._on_click_use_medkit))
        med_hov = can_med and med_rect.collidepoint(self.mouse_pos)
        pygame.draw.rect(self.surface, (22, 34, 28) if med_hov else ((16, 22, 20) if can_med else (14, 15, 18)), med_rect)
        pygame.draw.rect(self.surface, BORDER_BRIGHT if med_hov else (TEXT_SUCCESS if can_med else (90, 100, 114)), med_rect, 2 if can_med else 1)

        med_sprite = gd_gfx.get_medkit_sprite(scale=2)
        self.surface.blit(med_sprite, med_sprite.get_rect(center=(med_rect.centerx, med_rect.y + (34 if large_hud else 26))))
        y_med_col = TEXT_WARN if y_coins >= gd_gfx.GD_MEDKIT_YELLOW_COST else BORDER_DIM
        r_med_col = protocol.FRUIT_RGB if r_coins >= gd_gfx.GD_MEDKIT_RED_COST else BORDER_DIM
        gd_gfx.draw_pixel_coin(self.surface, med_rect.x + (11 if large_hud else 9), cy_cost, 4, "yellow")
        self._draw_text(str(gd_gfx.GD_MEDKIT_YELLOW_COST), med_rect.x + (18 if large_hud else 15), cy_cost, size=cost_sz, color=y_med_col, bold=False, align="midleft")
        gd_gfx.draw_pixel_coin(self.surface, med_rect.right - (22 if large_hud else 18), cy_cost, 4, "red")
        self._draw_text(str(gd_gfx.GD_MEDKIT_RED_COST), med_rect.right - (15 if large_hud else 12), cy_cost, size=cost_sz, color=r_med_col, bold=False, align="midleft")
        self._draw_gd_shop_cd_overlay(med_rect, med_cd, gd_gfx.GD_MEDKIT_CD_MAX)

        can_ally = self._can_buy_gd_ally(me)
        self.controls.append(UIControl(cid="btn_buy_ally", rect=ally_rect, kind="button", enabled=can_ally, on_activate=self._on_click_buy_ally))
        ally_hov = can_ally and ally_rect.collidepoint(self.mouse_pos)
        pygame.draw.rect(self.surface, (20, 32, 44) if ally_hov else ((14, 22, 30) if can_ally else (14, 15, 18)), ally_rect)
        pygame.draw.rect(self.surface, BORDER_BRIGHT if ally_hov else (TEXT_ACCENT if can_ally else (90, 100, 114)), ally_rect, 2 if can_ally else 1)

        gd_gfx.draw_ally_shop_icon(self.surface, ally_rect.centerx, ally_rect.y + (34 if large_hud else 26), radius=14 if large_hud else 11)
        self._draw_text("x6", ally_rect.right - 6, ally_rect.y + 6, size=10, color=TEXT_ACCENT if can_ally else TEXT_MUTED, bold=False, align="right")
        y_ally_col = TEXT_WARN if y_coins >= gd_gfx.GD_ALLY_YELLOW_COST else BORDER_DIM
        gd_gfx.draw_pixel_coin(self.surface, ally_rect.centerx - 18, cy_cost, 4, "yellow")
        self._draw_text(str(gd_gfx.GD_ALLY_YELLOW_COST), ally_rect.centerx - 10, cy_cost, size=cost_sz, color=y_ally_col, bold=False, align="midleft")
        self._draw_gd_shop_cd_overlay(ally_rect, ally_cd, gd_gfx.GD_ALLY_BUY_CD_MAX)

        if self.is_host:
            self._add_button(
                "btn_abort_game",
                pygame.Rect(16, abort_top, 174 if large_hud else 152, 34),
                "[ ABORT GAME ]",
                self._on_click_abort_game,
                accent=TEXT_ERROR,
                font_size=13 if large_hud else 12,
            )

    def _draw_gd_shop_cd_overlay(self, rect: pygame.Rect, cd_sec: float, max_cd: float) -> None:
        if cd_sec <= 0.0:
            return
        cd_frac = max(0.0, min(1.0, cd_sec / max(0.1, max_cd)))
        shade_h = max(1, int(round((rect.height - 2) * cd_frac)))
        shade = pygame.Surface((rect.width - 2, shade_h), pygame.SRCALPHA)
        shade.fill((6, 7, 10, 192))
        self.surface.blit(shade, (rect.x + 1, rect.y + 1))
        line_y = min(rect.bottom - 2, rect.y + 1 + shade_h)
        pygame.draw.line(self.surface, BORDER_BRIGHT, (rect.x + 1, line_y), (rect.right - 2, line_y), 1)
        cd_txt = str(max(1, int(math.ceil(cd_sec))))
        self._draw_text(cd_txt, rect.centerx + 2, rect.centery - 2, size=18, color=(10, 10, 12), display=True, align="midcenter")
        self._draw_text(cd_txt, rect.centerx, rect.centery - 4, size=18, color=TEXT_PRIMARY, display=True, align="midcenter")

    def _render_gd_right_sidebar(
        self,
        sb_x: int,
        sb_y: int,
        sb_w: int,
        me: dict[str, Any] | None,
        zoomed: bool = False,
        bottom_reserve: int = 14,
    ) -> None:
        wide_sb = sb_w >= 250
        squad_bottom = max(sb_y + 60, self.win_h - bottom_reserve)
        self._last_gd_squad_rect = pygame.Rect(sb_x, sb_y, sb_w, max(40, squad_bottom - sb_y))

        squad_players = sorted(self.game_players, key=lambda p: int(p.get("slot", 0)))
        rows_top = sb_y + (22 if wide_sb else 18)
        avail_squad_h = max(36, squad_bottom - rows_top)
        count = max(1, len(squad_players))
        max_card_h = 58 if wide_sb else 42
        gap = 6 if (wide_sb and avail_squad_h >= count * 56) else (4 if avail_squad_h >= count * 42 else 2)
        card_h = min(max_card_h, max(30, (avail_squad_h - gap * max(0, count - 1)) // count))
        roomy = wide_sb and card_h >= 46
        compact_card = card_h < 38

        # Subtle dark backing behind SQUAD sidebar when zoomed over bright map tiles
        if zoomed:
            drawn_h = (rows_top - sb_y) + min(count, max(1, avail_squad_h // max(1, card_h + gap))) * (card_h + gap) + 6
            sb_bg = pygame.Surface((sb_w + 10, min(self._last_gd_squad_rect.height + 8, drawn_h + 6)), pygame.SRCALPHA)
            sb_bg.fill((10, 12, 16, 184))
            self.surface.blit(sb_bg, (sb_x - 5, sb_y - 4))

        self._draw_text("SQUAD", sb_x + 2, sb_y, size=15 if wide_sb else 12, color=TEXT_MUTED, bold=True)

        for idx_p, p in enumerate(squad_players):
            ry = rows_top + idx_p * (card_h + gap)
            if ry + card_h > squad_bottom + 2:
                break
            card = pygame.Rect(sb_x, ry, sb_w, card_h)
            s_meta = slot_info(int(p.get("slot", 0)))
            is_you = p.get("player_id") == self.local_player_id
            is_ko = bool(p.get("knocked_out", False))
            pid_p = str(p.get("player_id", ""))
            raw_hp = 0.0 if is_ko else float(p.get("hp", 100.0))
            disp_hp = max(0.0, min(100.0, self._gd_display_hp.get(pid_p, raw_hp)))
            hp = max(0, min(100, int(round(disp_hp))))
            show_ko = is_ko and disp_hp <= 0.5
            rcoins = int(p.get("red_coins", 0))

            pygame.draw.rect(self.surface, (18, 24, 34) if is_you else (14, 16, 20), card)
            pygame.draw.rect(self.surface, s_meta["rgb"] if is_you else (46, 54, 66), card, 1)
            if is_you:
                pygame.draw.rect(self.surface, s_meta["rgb"], (card.x, card.y, 4 if roomy else 3, card.height))

            icx = card.x + (19 if roomy else 15)
            icy = card.y + (18 if roomy else (11 if compact_card else 14))
            draw_player_shape(self.surface, s_meta["shape"], s_meta["rgb"], icx, icy, 7 if roomy else 5, outline_rgb=BORDER_BRIGHT, outline_width=1)

            name_x = card.x + (36 if roomy else 28)
            uname = str(p.get("username", f"P{idx_p + 1}"))[:(12 if roomy else 10)]
            self._draw_text(
                uname,
                name_x,
                card.y + (8 if roomy else (3 if compact_card else 6)),
                size=12 if roomy else (10 if compact_card else 11),
                color=TEXT_ERROR if show_ko else TEXT_PRIMARY,
                bold=False,
                max_width=card.width - (92 if roomy else 74),
            )
            gd_gfx.draw_pixel_coin(self.surface, card.right - (32 if roomy else 26), icy, 6 if roomy else 5, "red")
            self._draw_text(
                str(rcoins),
                card.right - 8,
                card.y + (8 if roomy else (3 if compact_card else 6)),
                size=12 if roomy else (10 if compact_card else 11),
                color=(253, 164, 175),
                bold=False,
                align="right",
            )

            bar_h_sq = 12 if roomy else (7 if compact_card else 9)
            bar_y = card.bottom - (bar_h_sq + (9 if roomy else (5 if compact_card else 7)))
            hbar_w = max(84, card.right - (58 if roomy else 48) - name_x)
            hbar = pygame.Rect(name_x, bar_y, hbar_w, bar_h_sq)
            pygame.draw.rect(self.surface, (26, 30, 38), hbar)
            if disp_hp > 0.5:
                hcol = TEXT_SUCCESS if hp > 50 else (TEXT_WARN if hp > 25 else TEXT_ERROR)
                pygame.draw.rect(self.surface, hcol, (hbar.x + 1, hbar.y + 1, int(round((hbar.width - 2) * (disp_hp / 100.0))), hbar.height - 2))
            pygame.draw.rect(self.surface, BORDER_DIM, hbar, 1)
            status_txt = "KO" if show_ko else f"{hp}%"
            status_col = TEXT_ERROR if (show_ko or hp <= 25) else (TEXT_WARN if hp <= 50 else TEXT_SUCCESS)
            self._draw_text(status_txt, card.right - 8, hbar.centery, size=12 if roomy else (10 if compact_card else 11), color=status_col, bold=False, align="midright")

    def _render_live_leaderboard(self, lb_rect: pygame.Rect, now: float) -> None:
        ranked = compute_live_rankings(self.game_players, self.gamemode)
        self._draw_text("RANKINGS", lb_rect.x + 6, lb_rect.y + 2, size=12, color=TEXT_MUTED, bold=True)
        pygame.draw.line(self.surface, (42, 50, 62), (lb_rect.x + 2, lb_rect.y + 20), (lb_rect.right - 2, lb_rect.y + 20), 1)

        if not ranked:
            return

        rows_top = lb_rect.y + 26
        rows_h = max(48, lb_rect.bottom - rows_top)
        count = len(ranked)
        row_pitch = min(62, max(40, rows_h // max(1, count)))
        row_gap = 4 if row_pitch < 54 else 6
        row_h = max(36, row_pitch - row_gap)
        compact = row_h < 48

        if self._lb_last_render_t is None:
            dt = 0.0
        else:
            dt = max(0.0, min(0.1, now - self._lb_last_render_t))
        self._lb_last_render_t = now

        pos_alpha = 1.0 - math.exp(-12.0 * dt) if dt > 0.0 else 0.0
        score_alpha = 1.0 - math.exp(-14.0 * dt) if dt > 0.0 else 0.0
        active_pids: set[str] = set()
        draw_items: list[tuple[int, dict[str, Any], dict[str, float]]] = []

        for visual_idx, entry in enumerate(ranked):
            pid = str(entry.get("player_id", visual_idx))
            active_pids.add(pid)
            target_y = float(visual_idx * row_pitch)
            target_score = float(entry.get("score", 0))
            st = self._lb_anim_state.get(pid)
            if st is None:
                st = {"display_y": target_y, "display_score": target_score}
                self._lb_anim_state[pid] = st
            elif dt > 0.0:
                ny = st["display_y"] + (target_y - st["display_y"]) * pos_alpha
                st["display_y"] = target_y if abs(target_y - ny) < 0.25 else ny
                ns = st["display_score"] + (target_score - st["display_score"]) * score_alpha
                st["display_score"] = target_score if abs(target_score - ns) < 0.15 else ns
            draw_items.append((visual_idx, entry, st))

        for stale_pid in list(self._lb_anim_state.keys()):
            if stale_pid not in active_pids:
                self._lb_anim_state.pop(stale_pid, None)

        # Draw lower-ranked entries first so overtaking cards and YOU glide cleanly on top
        draw_items.sort(key=lambda item: (1 if item[1].get("player_id") == self.local_player_id else 0, -item[0]))

        old_clip = self.surface.get_clip()
        self.surface.set_clip(pygame.Rect(lb_rect.x, rows_top - 2, lb_rect.width, rows_h + 4))
        try:
            text_sz = 12 if compact else 13
            icon_r = 6 if compact else 7
            for _, entry, st in draw_items:
                ry = int(round(rows_top + st["display_y"]))
                rank = int(entry.get("rank", 1))
                medal_col = medal_color_for_rank(rank)
                s_meta = slot_info(int(entry.get("slot", 0)))
                is_you = entry.get("player_id") == self.local_player_id

                card = pygame.Surface((lb_rect.width, row_h), pygame.SRCALPHA)
                card.fill((24, 34, 48, 195) if is_you else (16, 19, 26, 155))
                if is_you:
                    pygame.draw.rect(card, (*s_meta["rgb"], 235), pygame.Rect(0, 0, 3, row_h))
                    pygame.draw.rect(card, (90, 140, 185, 130), card.get_rect(), 1)
                else:
                    bar_col = (*medal_col, 210) if rank <= 3 else (52, 60, 74, 150)
                    pygame.draw.rect(card, bar_col, pygame.Rect(0, 0, 2, row_h))
                self.surface.blit(card, (lb_rect.x, ry))

                top_cy = ry + max(9, int(round(row_h * 0.28)))
                bot_cy = ry + min(row_h - 9, int(round(row_h * 0.72)))

                # Top line: <ordinal>  <name>
                ord_str = format_ordinal(rank)
                self._draw_text(ord_str, lb_rect.x + 10, top_cy, size=text_sz, color=medal_col, bold=True, align="midleft")
                uname = str(entry.get("username", "P"))
                self._draw_text(
                    uname,
                    lb_rect.x + 48,
                    top_cy,
                    size=text_sz,
                    color=medal_col,
                    bold=(is_you or rank <= 3),
                    align="midleft",
                    max_width=lb_rect.width - 56,
                )

                # Bottom line: [player geometric shape icon]  <points / escape metric>
                draw_player_shape(
                    self.surface,
                    s_meta["shape"],
                    s_meta["rgb"],
                    lb_rect.x + 22,
                    bot_cy,
                    icon_r,
                    outline_rgb=BORDER_BRIGHT,
                    outline_width=1,
                )
                if self.gamemode == protocol.MODE_TILES:
                    metric_str = f"{int(round(st['display_score']))} pts"
                    metric_col = medal_col
                else:
                    escaped = bool(entry.get("escaped", False))
                    metric_str = format_escape_ms(entry.get("escape_ms"), escaped=True) if escaped else "IN MAZE"
                    metric_col = medal_col if escaped else TEXT_MUTED
                self._draw_text(
                    metric_str,
                    lb_rect.x + 42,
                    bot_cy,
                    size=text_sz,
                    color=metric_col,
                    bold=(rank <= 3 and metric_col == medal_col),
                    align="midleft",
                    max_width=lb_rect.width - 50,
                )
        finally:
            self.surface.set_clip(old_clip)

    def _blit_countdown_text(
        self,
        text: str,
        cx: int,
        cy: int,
        scale: float,
        alpha: int,
        color: tuple[int, int, int],
    ) -> None:
        if alpha <= 0:
            return
        font = self.fonts.get(72, display=True)
        fg = font.render(text, True, color)
        bg = font.render(text, True, (10, 10, 12))
        base = pygame.Surface((fg.get_width() + 8, fg.get_height() + 8), pygame.SRCALPHA)
        for ox, oy in ((-3, 0), (3, 0), (0, -3), (0, 3), (4, 4)):
            base.blit(bg, (4 + ox, 4 + oy))
        base.blit(fg, (4, 4))
        w = max(8, int(round(base.get_width() * scale)))
        h = max(8, int(round(base.get_height() * scale)))
        scaled = pygame.transform.smoothscale(base, (w, h))
        scaled.set_alpha(max(0, min(255, alpha)))
        self.surface.blit(scaled, scaled.get_rect(center=(cx, cy)))

    # ------------------------------------------------------------------
    # Screen 4: Individual 2-Page End-Game Leaderboard & Territory Timelapse
    # ------------------------------------------------------------------

    def _has_timelapse(self) -> bool:
        return bool(self._tl_frames) and self._tl_gamemode in (protocol.MODE_GROUND, protocol.MODE_TILES)

    def _set_timelapse_page(self, page: int, now: float | None = None) -> None:
        if page == 1 and not self._has_timelapse():
            self._tl_page = 0
            return
        self._tl_page = 1 if page == 1 else 0
        self._tl_last_tick_at = time.monotonic() if now is None else float(now)
        if self._tl_page == 1 and len(self._tl_frames) > 0:
            if self._tl_cursor >= len(self._tl_frames) - 1:
                self._tl_cursor = 0.0
                self._tl_playing = True

    def _toggle_timelapse_play(self, now: float | None = None) -> None:
        if not self._tl_frames:
            return
        if not self._tl_playing and self._tl_cursor >= len(self._tl_frames) - 1:
            self._tl_cursor = 0.0
        self._tl_playing = not self._tl_playing
        self._tl_last_tick_at = time.monotonic() if now is None else float(now)

    def _scrub_timelapse_at(self, mouse_x: int) -> None:
        if not self._tl_frames or self._tl_scrub_rect.width <= 0:
            return
        frac = max(0.0, min(1.0, (mouse_x - self._tl_scrub_rect.left) / float(self._tl_scrub_rect.width)))
        self._tl_cursor = frac * max(0, len(self._tl_frames) - 1)

    def _start_gif_export(self) -> None:
        if self._tl_exporting_gif or not self._tl_frames:
            return
        self._tl_exporting_gif = True
        frames_copy = list(self._tl_frames)
        walls_copy = [list(r) for r in self._tl_walls]
        speed_val = int(self._tl_speed)
        show_walls = bool(self._tl_show_walls)
        show_pois = bool(self._tl_show_pois)
        ts_str = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = self._timelapse_dir / f"maze-battle-timelapse-{ts_str}-{speed_val}x.gif"

        def _worker() -> None:
            try:
                saved = export_timelapse_gif(
                    out_path=out_path,
                    frames=frames_copy,
                    walls=walls_copy,
                    speed=float(speed_val),
                    show_walls=show_walls,
                    show_pois=show_pois,
                    show_bar=True,
                    size=TIMELAPSE_GIF_SIZE,
                )
                self._worker_queue.put((0, "GIF_OK", str(saved)))
            except Exception as exc:
                self._worker_queue.put((0, "GIF_ERR", str(exc)))

        threading.Thread(target=_worker, daemon=True, name="maze-gif-export").start()

    def _render_timelapse_map_surface(self, frame_idx: int, board_px: int) -> pygame.Surface:
        key = (frame_idx, board_px, self._tl_show_walls, self._tl_show_pois, len(self._tl_frames))
        if self._tl_cached_key == key and self._tl_cached_surf is not None:
            return self._tl_cached_surf

        frame = self._tl_frames[frame_idx]
        n = max(1, int(frame.get("grid_size", self._tl_grid_size or 25)))
        gm = str(frame.get("gamemode", self._tl_gamemode))
        surf = pygame.Surface((board_px, board_px))
        surf.fill(FLOOR_BG)
        edges = [round(i * board_px / n) for i in range(n + 1)]

        if gm == protocol.MODE_GROUND:
            for tx, ty in frame.get("ally") or ():
                if 0 <= tx < n and 0 <= ty < n:
                    pygame.draw.rect(
                        surf,
                        gd_gfx.GD_ALLY_TILE_RGB,
                        pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                    )
            for tx, ty in frame.get("enemy") or ():
                if 0 <= tx < n and 0 <= ty < n:
                    pygame.draw.rect(
                        surf,
                        gd_gfx.GD_ENEMY_GREEN_BASE,
                        pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                    )
        else:
            for (tx, ty), slot in (frame.get("painted") or {}).items():
                if 0 <= tx < n and 0 <= ty < n:
                    col = slot_info(int(slot))["rgb"]
                    pygame.draw.rect(
                        surf,
                        col,
                        pygame.Rect(edges[tx], edges[ty], edges[tx + 1] - edges[tx], edges[ty + 1] - edges[ty]),
                    )

        if self._tl_show_walls and self._tl_walls:
            wall_surf = build_wall_surface(self._tl_walls, n, board_px)
            surf.blit(wall_surf, (0, 0))
        else:
            pygame.draw.rect(surf, BORDER_DEFAULT, pygame.Rect(0, 0, board_px, board_px), 2)

        if gm == protocol.MODE_GROUND and self._tl_show_pois:
            for px, py, owner, rad in frame.get("pois") or ():
                ox0 = edges[max(0, px - rad)]
                oy0 = edges[max(0, py - rad)]
                ox1 = edges[min(n, px + rad + 1)]
                oy1 = edges[min(n, py + rad + 1)]
                pcol = gd_gfx.GD_ALLY_OUTLINE if owner == "ALLY" else (gd_gfx.GD_ENEMY_OUTLINE if owner == "ENEMY" else gd_gfx.GD_NEUTRAL_FLAG)
                pygame.draw.rect(surf, pcol, pygame.Rect(ox0, oy0, max(2, ox1 - ox0), max(2, oy1 - oy0)), 2)
                if 0 <= px < n and 0 <= py < n:
                    fcx = (edges[px] + edges[px + 1]) // 2
                    fcy = (edges[py] + edges[py + 1]) // 2
                    fr = max(3, min(8, (edges[px + 1] - edges[px]) // 3))
                    pygame.draw.line(surf, WALL_WHITE, (fcx - fr // 2, fcy - fr), (fcx - fr // 2, fcy + fr), 2)
                    pygame.draw.polygon(surf, pcol, [(fcx - fr // 2 + 1, fcy - fr), (fcx + fr, fcy - fr // 3), (fcx - fr // 2 + 1, fcy + fr // 3)])

        self._tl_cached_key = key
        self._tl_cached_surf = surf
        return surf

    def _render_leaderboard(self, now: float) -> None:
        if self._tl_page == 1 and self._has_timelapse():
            self._render_leaderboard_timelapse(now)
            return
        self._tl_page = 0

        self._draw_top_bar("MATCH RESULTS")
        data = self.game_over_data or {}
        gm = data.get("gamemode", self.gamemode)
        reason = str(data.get("reason", ""))
        board = list(data.get("leaderboard", []))

        cx = self.win_w // 2
        header = format_gameover_header(reason, gm)
        if gm == protocol.MODE_GROUND:
            won_gd = str(data.get("winner", "")).upper() == "ALLY" or reason.upper() == "ALLY_VICTORY"
            header_col = TEXT_SUCCESS if won_gd else TEXT_ERROR
            dur_sec = float(data.get("duration_sec", 0.0))
            sub_line = f"GAMEMODE: GROUND DEFENSE  |  DURATION: {format_countdown(dur_sec)}"
            panel_title = "SQUAD MISSION REPORT"
        else:
            header_col = TEXT_SUCCESS if "!" in header and "TIME" not in header else TEXT_WARN
            mode_name = "TILES COLORING" if gm == protocol.MODE_TILES else "ESCAPE MASTER"
            sub_line = f"GAMEMODE: {mode_name}"
            panel_title = "FINAL LEADERBOARD"

        self._draw_text(header, cx, 72, size=20 if gm == protocol.MODE_GROUND else 24, color=header_col, bold=True, align="center", display=True, max_width=self.win_w - 48)
        self._draw_text(sub_line, cx, 114, size=15, color=TEXT_ACCENT, bold=True, align="center")

        table_w = min(920, self.win_w - 64)
        table_x = cx - table_w // 2
        table_h = max(300, self.win_h - 238)
        table_rect = pygame.Rect(table_x, 150, table_w, table_h)
        self._draw_panel(table_rect, panel_title)

        entries = board[:protocol.MAX_PLAYERS]
        if not entries:
            self._draw_text("No player results recorded.", cx, table_rect.centery, size=16, color=TEXT_MUTED, align="midcenter")
        elif gm == protocol.MODE_GROUND:
            hy = table_rect.y + 20
            c_player = table_rect.x + 24
            c_kills = table_rect.right - 340
            c_clean = table_rect.right - 220
            c_bases = table_rect.right - 120
            c_rev = table_rect.right - 24
            self._draw_text("PLAYER", c_player, hy, size=13, color=TEXT_MUTED, bold=True)
            self._draw_text("KILLS", c_kills, hy, size=13, color=TEXT_MUTED, bold=True, align="right")
            self._draw_text("CLEANSED", c_clean, hy, size=13, color=TEXT_MUTED, bold=True, align="right")
            self._draw_text("BASES", c_bases, hy, size=13, color=TEXT_MUTED, bold=True, align="right")
            self._draw_text("REVIVES", c_rev, hy, size=13, color=TEXT_MUTED, bold=True, align="right")
            pygame.draw.line(self.surface, BORDER_DIM, (table_rect.x + 18, hy + 22), (table_rect.right - 18, hy + 22), 1)

            avail_rows_h = table_rect.height - 56
            gap = 4 if len(entries) > 6 else 8
            row_h = min(54, max(30, (avail_rows_h - gap * max(0, len(entries) - 1)) // max(1, len(entries))))
            for idx, entry in enumerate(entries):
                ry = hy + 30 + idx * (row_h + gap)
                r_rect = pygame.Rect(table_rect.x + 18, ry, table_rect.width - 36, row_h)
                is_you = entry.get("player_id") == self.local_player_id
                s_meta = slot_info(int(entry.get("slot", 0)))
                pygame.draw.rect(self.surface, (18, 28, 38) if is_you else BG_INPUT, r_rect)
                pygame.draw.rect(self.surface, BORDER_BRIGHT if is_you else BORDER_DIM, r_rect, 2 if is_you else 1)
                draw_player_shape(self.surface, s_meta["shape"], s_meta["rgb"], r_rect.x + 20, r_rect.centery, 8 if row_h < 38 else 10, outline_rgb=BORDER_BRIGHT, outline_width=1)
                uname = str(entry.get("username", f"Player {idx + 1}"))
                name_txt = f"{uname} (YOU)" if is_you else uname
                fsz = 13 if row_h < 38 else 15
                self._draw_text(name_txt, r_rect.x + 42, r_rect.centery, size=fsz, color=TEXT_PRIMARY, bold=is_you, align="midleft", max_width=max(120, c_kills - r_rect.x - 105))
                self._draw_text(str(int(entry.get("kills", 0))), c_kills, r_rect.centery, size=fsz, color=TEXT_WARN, bold=True, align="midright")
                self._draw_text(str(int(entry.get("tiles_cleansed", 0))), c_clean, r_rect.centery, size=fsz, color=TEXT_ACCENT, bold=True, align="midright")
                self._draw_text(str(int(entry.get("pois_captured", 0))), c_bases, r_rect.centery, size=fsz, color=TEXT_SUCCESS, bold=True, align="midright")
                self._draw_text(str(int(entry.get("revives", 0))), c_rev, r_rect.centery, size=fsz, color=protocol.FRUIT_RGB, bold=True, align="midright")
        elif len(entries) > 5 and table_rect.height < len(entries) * 46 + 64:
            cols = 2
            rows_per_col = (len(entries) + 1) // 2
            gap_x, gap_y = 12, 8
            col_w = (table_rect.width - 36 - gap_x) // cols
            row_h = min(62, max(42, (table_rect.height - 36 - gap_y * (rows_per_col - 1)) // rows_per_col))
            for idx, entry in enumerate(entries):
                col_i = idx // rows_per_col
                row_i = idx % rows_per_col
                rx = table_rect.x + 18 + col_i * (col_w + gap_x)
                ry = table_rect.y + 22 + row_i * (row_h + gap_y)
                r_rect = pygame.Rect(rx, ry, col_w, row_h)
                self._draw_leaderboard_row(r_rect, entry, idx, gm, compact=True)
        else:
            hy = table_rect.y + 22
            self._draw_text("RANK", table_rect.x + 24, hy, size=14, color=TEXT_MUTED, bold=True)
            self._draw_text("PLAYER", table_rect.x + 116, hy, size=14, color=TEXT_MUTED, bold=True)
            self._draw_text("ICON / COLOR", table_rect.x + 440, hy, size=14, color=TEXT_MUTED, bold=True)
            metric_title = "TOTAL POINTS" if gm == protocol.MODE_TILES else "ESCAPE TIME"
            self._draw_text(metric_title, table_rect.right - 24, hy, size=14, color=TEXT_MUTED, bold=True, align="right")
            pygame.draw.line(self.surface, BORDER_DIM, (table_rect.x + 18, hy + 24), (table_rect.right - 18, hy + 24), 1)

            avail_rows_h = table_rect.height - 62
            gap = 6 if len(entries) > 5 else 10
            row_h = min(66, max(40, (avail_rows_h - gap * max(0, len(entries) - 1)) // max(1, len(entries))))
            for idx, entry in enumerate(entries):
                ry = hy + 34 + idx * (row_h + gap)
                r_rect = pygame.Rect(table_rect.x + 18, ry, table_rect.width - 36, row_h)
                self._draw_leaderboard_row(r_rect, entry, idx, gm, compact=False)

        # Page 1 Bottom Actions: [ LEAVE ROOM ] | [ VIEW TERRITORY TIMELAPSE -> ] (button only!) | [ RETURN TO LOBBY ]
        by = self.win_h - 68
        leave_w = 186 if table_w < 840 else 204
        ret_w = 224 if table_w < 840 else 248
        self._add_button(
            "btn_leave_end",
            pygame.Rect(table_x, by, leave_w, 46),
            "[ LEAVE ROOM ]",
            self._leave_room,
            accent=TEXT_ERROR,
            font_size=14 if table_w < 840 else 15,
        )
        if self._has_timelapse():
            tl_lbl = "[ VIEW TERRITORY TIMELAPSE -> ]"
            tl_fsz = 12 if table_w < 840 else 13
            max_mid_w = max(180, table_w - leave_w - ret_w - 24)
            tl_w = min(max_mid_w, self._measure_btn_width(tl_lbl, tl_fsz, min_w=240))
            tl_x = table_x + leave_w + (table_w - leave_w - ret_w - tl_w) // 2
            self._add_button(
                "btn_view_timelapse",
                pygame.Rect(tl_x, by, tl_w, 46),
                tl_lbl,
                lambda t=now: self._set_timelapse_page(1, t),
                accent=TEXT_ACCENT,
                font_size=tl_fsz,
            )
        self._add_button(
            "btn_back_lobby",
            pygame.Rect(table_x + table_w - ret_w, by, ret_w, 46),
            "[ RETURN TO LOBBY ]",
            self._on_click_return_lobby,
            accent=TEXT_SUCCESS,
            font_size=14 if table_w < 840 else 15,
        )

    def _render_leaderboard_timelapse(self, now: float) -> None:
        self._draw_top_bar("TERRITORY TIMELAPSE")
        total_frames = len(self._tl_frames)
        if total_frames <= 0:
            self._tl_page = 0
            return

        # Advance playback smoothly according to selected speed (1x..20x; default 5x)
        if self._tl_last_tick_at is None:
            dt = 0.0
        else:
            dt = max(0.0, min(0.1, float(now) - self._tl_last_tick_at))
        self._tl_last_tick_at = float(now)
        if self._tl_playing and not self._tl_dragging_scrub and total_frames > 1:
            cur_idx_pre = max(0, min(total_frames - 1, int(self._tl_cursor)))
            is_flood_cur = bool(self._tl_frames[cur_idx_pre].get("is_flood"))
            rate_fps = max(8.0, float(self._tl_speed) * 2.2) if is_flood_cur else float(self._tl_speed)
            self._tl_cursor += dt * rate_fps
            if self._tl_cursor >= total_frames - 1:
                self._tl_cursor = float(total_frames - 1)
                self._tl_playing = False

        frame_idx = max(0, min(total_frames - 1, int(round(self._tl_cursor))))
        frame = self._tl_frames[frame_idx]
        is_flood = bool(frame.get("is_flood"))
        gm = str(frame.get("gamemode", self._tl_gamemode))
        n = max(1, int(frame.get("grid_size", self._tl_grid_size or 25)))
        total_tiles = max(1, n * n)

        cx = self.win_w // 2
        panel_w = min(920, self.win_w - 48)
        panel_x = cx - panel_w // 2

        # Top telemetry strip: MM:SS clock + VICTORY SWEEP badge + Territory % stacked bar
        top_y = 62
        strip_h = 34
        strip_r = pygame.Rect(panel_x, top_y, panel_w, strip_h)
        pygame.draw.rect(self.surface, BG_PANEL, strip_r)
        pygame.draw.rect(self.surface, BORDER_DIM, strip_r, 1)

        t_sec = max(0, int(round(float(frame.get("t", 0.0)))))
        clock_txt = f"{t_sec // 60:02d}:{t_sec % 60:02d}"
        self._draw_text(clock_txt, strip_r.x + 12, strip_r.centery, size=14, color=TEXT_PRIMARY, bold=True, align="midleft")

        bar_left = strip_r.x + 88
        if is_flood:
            badge_r = pygame.Rect(bar_left, strip_r.y + 5, 136, 24)
            pygame.draw.rect(self.surface, (36, 28, 10), badge_r)
            pygame.draw.rect(self.surface, TEXT_WARN, badge_r, 1)
            self._draw_text("VICTORY SWEEP", badge_r.centerx, badge_r.centery, size=10, color=TEXT_WARN, bold=True, align="midcenter")
            bar_left = badge_r.right + 10

        pct_right_w = 196 if gm == protocol.MODE_GROUND else 120
        bar_rect = pygame.Rect(bar_left, strip_r.y + 9, max(80, strip_r.right - pct_right_w - bar_left - 10), 16)
        pygame.draw.rect(self.surface, FLOOR_BG, bar_rect)
        if gm == protocol.MODE_GROUND:
            ally_cnt = len(frame.get("ally") or ())
            enemy_cnt = len(frame.get("enemy") or ())
            ally_pct = (ally_cnt * 100.0) / total_tiles
            enemy_pct = (enemy_cnt * 100.0) / total_tiles
            aw = int(round(bar_rect.width * (ally_cnt / total_tiles)))
            ew = int(round(bar_rect.width * (enemy_cnt / total_tiles)))
            if aw > 0:
                pygame.draw.rect(self.surface, TEXT_ACCENT, pygame.Rect(bar_rect.x, bar_rect.y, min(bar_rect.width, aw), bar_rect.height))
            if ew > 0:
                ex0 = max(bar_rect.x + aw, bar_rect.right - ew)
                pygame.draw.rect(self.surface, gd_gfx.GD_ENEMY_OUTLINE, pygame.Rect(ex0, bar_rect.y, max(0, bar_rect.right - ex0), bar_rect.height))
            pct_str = f"A {ally_pct:.0f}% | E {enemy_pct:.0f}%"
            pct_col = TEXT_ACCENT if ally_pct >= enemy_pct else gd_gfx.GD_ENEMY_OUTLINE
        else:
            painted_map = frame.get("painted") or {}
            counts: dict[int, int] = {}
            for sl in painted_map.values():
                s_i = int(sl) % 9
                counts[s_i] = counts.get(s_i, 0) + 1
            cur_x = bar_rect.x
            for s_i, cnt in sorted(counts.items(), key=lambda kv: -kv[1]):
                sw = int(round(bar_rect.width * (cnt / total_tiles)))
                if sw > 0 and cur_x < bar_rect.right:
                    pygame.draw.rect(self.surface, slot_info(s_i)["rgb"], pygame.Rect(cur_x, bar_rect.y, min(bar_rect.right - cur_x, sw), bar_rect.height))
                    cur_x += sw
            cov_pct = (len(painted_map) * 100.0) / total_tiles
            pct_str = f"{cov_pct:.0f}% PAINTED"
            pct_col = TEXT_WARN
        pygame.draw.rect(self.surface, BORDER_DEFAULT, bar_rect, 1)
        self._draw_text(pct_str, strip_r.right - 10, strip_r.centery, size=11, color=pct_col, bold=True, align="midright")

        # Bottom controls & hint geometry so the animated map fits cleanly at 840x640 and 1120x820+
        hint_y = self.win_h - 18
        nav_y = self.win_h - 74
        scrub_y = nav_y - 24
        ctrl_y = scrub_y - 40
        map_top = strip_r.bottom + 10
        map_avail_h = max(160, ctrl_y - 10 - map_top)
        board_px = min(panel_w, map_avail_h)
        bx = cx - board_px // 2
        by = map_top + max(0, (map_avail_h - board_px) // 2)

        map_surf = self._render_timelapse_map_surface(frame_idx, board_px)
        self.surface.blit(map_surf, (bx, by))

        # Playback / Speed / Walls / GIF Controls Row
        compact = panel_w < 820
        ctrl_h = 32
        gap = 6
        play_w = 88 if compact else 100
        spd_w = 36 if compact else 42
        walls_w = 114 if compact else 128
        gif_w = 148 if compact else 166
        total_ctrl_w = play_w + gap + len(TIMELAPSE_SPEEDS) * (spd_w + 4) + gap + walls_w + gap + gif_w
        cx_btn = max(panel_x, cx - total_ctrl_w // 2)

        self._add_button(
            "btn_tl_play",
            pygame.Rect(cx_btn, ctrl_y, play_w, ctrl_h),
            "[ PAUSE ]" if self._tl_playing else "[ PLAY ]",
            lambda t=now: self._toggle_timelapse_play(t),
            accent=TEXT_WARN if self._tl_playing else TEXT_SUCCESS,
            font_size=11 if compact else 12,
        )
        cx_btn += play_w + gap

        for spd in TIMELAPSE_SPEEDS:
            self._add_button(
                f"btn_tl_speed_{spd}",
                pygame.Rect(cx_btn, ctrl_y, spd_w, ctrl_h),
                f"{spd}x",
                lambda s=spd: setattr(self, "_tl_speed", s),
                selected=(self._tl_speed == spd),
                accent=TEXT_ACCENT,
                font_size=11,
            )
            cx_btn += spd_w + 4
        cx_btn += gap

        self._add_button(
            "btn_tl_walls",
            pygame.Rect(cx_btn, ctrl_y, walls_w, ctrl_h),
            "[ WALLS: ON ]" if self._tl_show_walls else "[ WALLS: OFF ]",
            lambda: (
                setattr(self, "_tl_show_walls", not self._tl_show_walls),
                setattr(self, "_tl_cached_key", None),
            ),
            selected=self._tl_show_walls,
            accent=TEXT_ACCENT,
            font_size=11,
        )
        cx_btn += walls_w + gap

        self._add_button(
            "btn_tl_gif",
            pygame.Rect(cx_btn, ctrl_y, gif_w, ctrl_h),
            "[ SAVING GIF... ]" if self._tl_exporting_gif else "[ DOWNLOAD GIF ]",
            self._start_gif_export,
            enabled=(not self._tl_exporting_gif),
            accent=TEXT_SUCCESS,
            font_size=11 if compact else 12,
        )

        # Interactive Timeline Scrubber Bar
        scrub_rect = pygame.Rect(panel_x, scrub_y, panel_w, 12)
        self._tl_scrub_rect = scrub_rect
        pygame.draw.rect(self.surface, BG_INPUT, scrub_rect)
        # Highlight Victory Flood tail region in subtle gold
        flood_start_idx = next((i for i, f in enumerate(self._tl_frames) if f.get("is_flood")), None)
        if flood_start_idx is not None and total_frames > 1:
            fx0 = scrub_rect.x + int(round(scrub_rect.width * (flood_start_idx / float(total_frames - 1))))
            pygame.draw.rect(self.surface, (52, 42, 14), pygame.Rect(fx0, scrub_rect.y + 1, max(1, scrub_rect.right - fx0), scrub_rect.height - 2))
        prog_frac = (frame_idx / float(total_frames - 1)) if total_frames > 1 else 1.0
        fill_w = max(0, int(round(scrub_rect.width * prog_frac)))
        if fill_w > 0:
            pygame.draw.rect(self.surface, TEXT_WARN if is_flood else TEXT_ACCENT, pygame.Rect(scrub_rect.x, scrub_rect.y + 1, fill_w, scrub_rect.height - 2))
        pygame.draw.rect(self.surface, BORDER_DEFAULT, scrub_rect, 1)
        knob_x = scrub_rect.x + fill_w
        knob_r = pygame.Rect(knob_x - 5, scrub_rect.centery - 9, 10, 18)
        pygame.draw.rect(self.surface, BORDER_BRIGHT, knob_r)
        pygame.draw.rect(self.surface, BG_MAIN, knob_r, 1)

        # Bottom Navigation Row: [ <- BACK TO STANDINGS ] | [ RETURN TO LOBBY ]
        back_w = 248 if not compact else 224
        ret_w = 236 if not compact else 210
        self._add_button(
            "btn_tl_back",
            pygame.Rect(panel_x, nav_y, back_w, 42),
            "[ <- BACK TO STANDINGS ]",
            lambda t=now: self._set_timelapse_page(0, t),
            accent=TEXT_ACCENT,
            font_size=13 if not compact else 12,
        )
        self._add_button(
            "btn_back_lobby",
            pygame.Rect(panel_x + panel_w - ret_w, nav_y, ret_w, 42),
            "[ RETURN TO LOBBY ]",
            self._on_click_return_lobby,
            accent=TEXT_SUCCESS,
            font_size=14 if not compact else 13,
        )

        # Keyboard Hint Footer (SHOWN ONLY ON PAGE 2!)
        self._draw_text(
            "KEYS: [<- / -> / TAB] SWITCH PAGE · [SPACE] PLAY / PAUSE TIMELAPSE",
            cx,
            hint_y,
            size=10,
            color=TEXT_MUTED,
            bold=False,
            align="midcenter",
        )

    def _draw_leaderboard_row(
        self,
        r_rect: pygame.Rect,
        entry: dict[str, Any],
        idx: int,
        gm: str,
        compact: bool,
    ) -> None:
        rank = int(entry.get("rank", idx + 1))
        is_you = entry.get("player_id") == self.local_player_id
        escaped = bool(entry.get("escaped", False))
        is_winner = rank == 1 and (gm == protocol.MODE_TILES or escaped)

        bg = (32, 28, 12) if is_winner else ((18, 28, 38) if is_you else BG_INPUT)
        border = TEXT_WARN if is_winner else (BORDER_BRIGHT if is_you else BORDER_DIM)
        pygame.draw.rect(self.surface, bg, r_rect)
        pygame.draw.rect(self.surface, border, r_rect, 2 if (is_winner or is_you) else 1)

        s_meta = slot_info(int(entry.get("slot", 0)))
        uname = str(entry.get("username", f"Player {idx + 1}"))
        badges = []
        if is_you:
            badges.append("YOU")
        if is_winner:
            badges.append("WIN")
        name_text = f"{uname} ({'/'.join(badges)})" if badges else uname

        if gm == protocol.MODE_TILES:
            val_str = f"{int(entry.get('score', 0))} PTS"
            val_col = TEXT_WARN if is_winner else TEXT_PRIMARY
        else:
            val_str = format_escape_ms(entry.get("escape_ms"), escaped=escaped)
            val_col = protocol.EXIT_TILE_RGB if escaped else TEXT_ERROR

        if compact:
            self._draw_text(f"#{rank}", r_rect.x + 12, r_rect.centery, size=16, color=TEXT_WARN if is_winner else TEXT_PRIMARY, bold=True, align="midleft")
            draw_player_shape(self.surface, s_meta["shape"], s_meta["rgb"], r_rect.x + 56, r_rect.centery, 8, outline_rgb=BORDER_BRIGHT, outline_width=1)
            self._draw_text(name_text, r_rect.x + 74, r_rect.centery, size=14, color=TEXT_PRIMARY, bold=(is_winner or is_you), align="midleft", max_width=r_rect.width - 180)
            self._draw_text(val_str, r_rect.right - 12, r_rect.centery, size=14, color=val_col, bold=True, align="midright")
        else:
            self._draw_text(f"#{rank}", r_rect.x + 16, r_rect.centery, size=19, color=TEXT_WARN if is_winner else TEXT_PRIMARY, bold=True, align="midleft")
            self._draw_text(name_text, r_rect.x + 98, r_rect.centery, size=16, color=TEXT_PRIMARY, bold=(is_winner or is_you), align="midleft", max_width=305)
            draw_player_shape(self.surface, s_meta["shape"], s_meta["rgb"], r_rect.x + 428, r_rect.centery, 10, outline_rgb=BORDER_BRIGHT, outline_width=2 if is_you else 1)
            self._draw_text(f"{s_meta['color_name']} {s_meta['shape']}", r_rect.x + 448, r_rect.centery, size=13, color=s_meta["rgb"], bold=True, align="midleft")
            self._draw_text(val_str, r_rect.right - 16, r_rect.centery, size=17, color=val_col, bold=True, align="midright")

    def _enter_lobby_from_postgame(self) -> None:
        cached = self._cached_postgame_lobby
        self._cached_postgame_lobby = None
        self._reset_match_state_for_lobby()
        self.screen = "LOBBY"
        self.focused_id = "btn_copy_code"
        if isinstance(cached, dict):
            self._handle_lobby_state(cached)

    def _on_click_return_lobby(self) -> None:
        if self.client is not None and self.is_host:
            try:
                self.client.send_return_lobby()
            except Exception as exc:
                self._show_toast(str(exc))
        self._enter_lobby_from_postgame()
