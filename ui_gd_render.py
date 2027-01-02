"""Dedicated 8-bit pixel sprites and lightweight helpers for Ground Defense mode."""
from __future__ import annotations

import math
from typing import Any

import pygame

import protocol

# Approved v2 palette (exact match to ground_defense_hud_mockup_v2.png)
GD_ALLY_TILE_RGB = (27, 83, 108)       # Soft 0.42 blue ally supply line
GD_ENEMY_GREEN_BASE = (36, 98, 44)     # Shade 1: calm zombie green neoplasm
GD_ENEMY_GREEN_PULSE = (88, 206, 76)   # Shade 2: vibrant rolling wave peak
GD_ALLY_OUTLINE = (56, 189, 248)
GD_ENEMY_OUTLINE = (134, 239, 128)
GD_NEUTRAL_OUTLINE = (182, 190, 200)
GD_NEUTRAL_FLAG = (244, 48, 48)
GD_POLE_WHITE = (226, 232, 240)
GD_ZOMBIE_FILL = (134, 239, 128)
GD_ZOMBIE_RIM = (185, 38, 48)
GD_ASSASSIN_FILL = (46, 204, 113)      # Crisp green fill (NO white core)
GD_ASSASSIN_RIM = (239, 68, 68)        # Crisp red outline
GD_ASSASSIN_SIZE_SCALE = 1.4
GD_ASSASSIN_INNER_SHARPNESS = 0.36
GD_HAZARD_STRIPE_WIDTH_PX = 11
GD_HAZARD_STRIPE_OPACITY = 0.32
GD_HAZARD_STRIPE_ANGLE_DEG = 45
GD_HAZARD_SCROLL_SPEED_PX = 20.0
GD_HAZARD_ENEMY_RGB = (34, 197, 94)    # #22c55e
GD_HAZARD_ALLY_RGB = (56, 189, 248)    # #38bdf8
GD_HAZARD_NEUTRAL_RGB = (148, 163, 184)  # #94a3b8
GD_TILE_GROW_DURATION = 0.40
GD_TILE_GROW_START_SCALE = 0.10
GD_ALLY_AI_FILL = (56, 189, 248)
GD_ALLY_AI_RIM = (186, 230, 253)
GD_HEAL_GREEN = (74, 222, 128)
GD_JAMMED_CARET_RGB = (248, 113, 113)
GD_SPAWN_RING_ALLY_RGB = (255, 255, 255)
GD_SPAWN_RING_ENEMY_RGB = (255, 68, 68)
GD_LASER_DURATION = 0.18
GD_UNIT_SPAWN_PHASE1_SEC = 0.233
GD_UNIT_SPAWN_PHASE2_SEC = 0.350
GD_UNIT_SPAWN_SEC = 0.583
GD_UNIT_DEATH_SEC = 0.333
GD_RED_COIN_BLINK_TOGGLE_HZ = 10.0
GD_MEDKIT_CD_MAX = 30.0
GD_ALLY_BUY_CD_MAX = 10.0
GD_MEDKIT_YELLOW_COST = 100
GD_MEDKIT_RED_COST = 1
GD_ALLY_YELLOW_COST = 200

GD_DIFFICULTY_MAX_LIVES = {
    protocol.GD_DIFF_EASY: 3,
    protocol.GD_DIFF_MEDIUM: 2,
    protocol.GD_DIFF_HARD: 1,
    protocol.GD_DIFF_INSANE: 1,
}

_HEART_GRID = (
    ".RR.RR.",
    "RRRRRRR",
    "RRRRRRR",
    ".RRRRR.",
    "..RRR..",
    "...R...",
)

_FLAG_ART = (
    "....FF...",
    "..FFFF...",
    ".FFFFF...",
    "..FFFF...",
    "....FF...",
    ".....P...",
    ".....P...",
    "...PPPP..",
    ".PPPPPPPP",
    ".PPPPPPPP",
)

_MEDKIT_ART = (
    "........HHHHHHHH........",
    ".......HH......HH.......",
    "......HH........HH......",
    "..GGGGGGGGGGGGGGGGGGGG..",
    ".GLLLLGGGGGGGGGGGGLLLLG.",
    ".GGGGGGGGGGGGGGGGGGGGGG.",
    ".CCGGGGKKKKKKKKKKGGGGCC.",
    ".CCGGGRRRRRRRRRRRRGGGCC.",
    ".GGGGGRRRRRWWRRRRRGGGGGG",
    ".GGGGGRRRRRWWRRRRRGGGGGG",
    ".GGGGGRRRWWWWWWRRRGGGGGG",
    ".GGGGGRRRWWWWWWRRRGGGGGG",
    ".GGGGGRRRRRWWRRRRRGGGGGG",
    ".GGGGGRRRRRWWRRRRRGGGGGG",
    ".CCGGGRRRRRRRRRRRRGGGCC.",
    ".CCGGGGKKKKKKKKKKGGGGCC.",
    ".GGGGGGGGGGGGGGGGGGGGGG.",
    ".GDDDDGGGGGGGGGGGGDDDDG.",
    "..DDDDDDDDDDDDDDDDDDDD..",
    "........................",
)

_MEDKIT_PAL = {
    "H": (28, 32, 38),
    "G": (58, 104, 44),
    "L": (98, 148, 78),
    "D": (36, 68, 28),
    "C": (132, 118, 84),
    "K": (88, 22, 26),
    "R": (152, 32, 38),
    "W": (242, 245, 250),
}

_MEDKIT_CACHE: dict[int, pygame.Surface] = {}


def regular_polygon_pts(cx: int, cy: int, radius: float, sides: int, start_angle: float = -math.pi / 2) -> list[tuple[int, int]]:
    step = 2.0 * math.pi / sides
    return [
        (round(cx + radius * math.cos(start_angle + i * step)), round(cy + radius * math.sin(start_angle + i * step)))
        for i in range(sides)
    ]


def draw_pixel_heart(surf: pygame.Surface, x: int, y: int, scale: int = 2, filled: bool = True) -> None:
    hi = (255, 160, 175)
    fill = (244, 63, 94) if filled else (45, 50, 60)
    for gy, row in enumerate(_HEART_GRID):
        for gx, ch in enumerate(row):
            if ch == "R":
                col = hi if (filled and gy == 1 and gx in (1, 2)) else fill
                pygame.draw.rect(surf, col, (x + gx * scale, y + gy * scale, scale, scale))


def red_coin_blink_visible(now: float) -> bool:
    """5 Hz crisp visibility toggle (10 toggles/sec) for red-coin despawn warning."""
    return (int(math.floor(float(now) * GD_RED_COIN_BLINK_TOGGLE_HZ)) % 2) == 0


def draw_pixel_coin(surf: pygame.Surface, cx: int, cy: int, r: int, kind: str = "yellow", flash: bool = False) -> None:
    rad = max(3, int(r))
    if kind == "yellow":
        outer, mid, inner, shine = (180, 120, 10), (250, 204, 21), (254, 240, 138), (255, 255, 255)
    elif flash:
        outer, mid, inner, shine = (255, 245, 248), (255, 86, 112), (255, 255, 255), (255, 255, 255)
    else:
        outer, mid, inner, shine = (145, 24, 48), (244, 63, 94), (253, 164, 175), (255, 240, 245)
    pygame.draw.circle(surf, outer, (cx, cy), rad)
    pygame.draw.circle(surf, mid, (cx, cy), max(2, rad - 2))
    if rad >= 5:
        pygame.draw.rect(surf, inner, (cx - 1, cy - rad + 3, 2, max(2, (rad - 3) * 2)))
        pygame.draw.rect(surf, shine, (cx - rad // 2, cy - rad // 2, 2, 2))


def draw_minesweeper_flag(
    surf: pygame.Surface,
    cx: int,
    cy: int,
    size: int,
    flag_col: tuple[int, int, int] = GD_NEUTRAL_FLAG,
    pole_col: tuple[int, int, int] = GD_POLE_WHITE,
) -> None:
    """Crisp 8-bit Minesweeper flag sprite centered at (cx, cy)."""
    cols = len(_FLAG_ART[0])
    rows = len(_FLAG_ART)
    px = max(1, int(size) // max(cols, rows))
    w, h = cols * px, rows * px
    x0 = cx - w // 2
    y0 = cy - h // 2
    for gy, row in enumerate(_FLAG_ART):
        for gx, ch in enumerate(row):
            if ch == "F":
                pygame.draw.rect(surf, flag_col, (x0 + gx * px, y0 + gy * px, px, px))
            elif ch == "P":
                pygame.draw.rect(surf, pole_col, (x0 + gx * px, y0 + gy * px, px, px))


def get_medkit_sprite(scale: int = 3) -> pygame.Surface:
    """Return cached 24x20 pixel-art green First Aid case scaled by `scale`."""
    sc = max(1, int(scale))
    cached = _MEDKIT_CACHE.get(sc)
    if cached is not None:
        return cached
    w, h = len(_MEDKIT_ART[0]) * sc, len(_MEDKIT_ART) * sc
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    for y, row in enumerate(_MEDKIT_ART):
        for x, ch in enumerate(row):
            col = _MEDKIT_PAL.get(ch)
            if col is not None:
                pygame.draw.rect(s, col, (x * sc, y * sc, sc, sc))
    for rx, ry in ((7, 7), (16, 7), (7, 14), (16, 14)):
        pygame.draw.rect(s, (205, 212, 220), (rx * sc, ry * sc, sc, sc))
    _MEDKIT_CACHE[sc] = s
    return s


def draw_aim_caret(
    surf: pygame.Surface,
    cx: int,
    cy: int,
    radius: int,
    direction: str,
    reload_ready: bool = True,
    jammed: bool = False,
) -> None:
    if jammed:
        col = GD_JAMMED_CARET_RGB
    else:
        col = (242, 245, 250) if reload_ready else (120, 132, 148)
    dist = max(4, radius + max(3, min(6, radius // 2 + 2)))
    arm = max(3, min(5, radius // 2 + 1))
    tip_ext = max(2, min(3, arm - 1))
    d = (direction or "RIGHT").upper()
    if d == "UP":
        tip = (cx, cy - dist - tip_ext)
        p1, p2 = (cx - arm, cy - dist + 2), (cx + arm, cy - dist + 2)
    elif d == "DOWN":
        tip = (cx, cy + dist + tip_ext)
        p1, p2 = (cx - arm, cy + dist - 2), (cx + arm, cy + dist - 2)
    elif d == "LEFT":
        tip = (cx - dist - tip_ext, cy)
        p1, p2 = (cx - dist + 2, cy - arm), (cx - dist + 2, cy + arm)
    else:
        tip = (cx + dist + tip_ext, cy)
        p1, p2 = (cx + dist - 2, cy - arm), (cx + dist - 2, cy + arm)
    pygame.draw.lines(surf, (10, 10, 12), False, [p1, tip, p2], 4)
    pygame.draw.lines(surf, col, False, [p1, tip, p2], 2)


def draw_ally_unit_shape(surf: pygame.Surface, cx: int, cy: int, radius: int) -> None:
    """Smaller Blue Circle with soft ice-blue rim (no aim caret)."""
    r = max(2, int(radius))
    pygame.draw.circle(surf, GD_ALLY_AI_FILL, (cx, cy), r)
    pygame.draw.circle(surf, GD_ALLY_AI_RIM, (cx, cy), r + 1, 1)


def draw_ally_shop_icon(surf: pygame.Surface, cx: int, cy: int, radius: int = 14) -> None:
    """Crisp Blue Circle Ally AI icon with a tiny '+' badge for the Reinforcement shop card."""
    r = max(8, int(radius))
    pygame.draw.circle(surf, GD_ALLY_AI_FILL, (cx, cy), r)
    pygame.draw.circle(surf, GD_ALLY_AI_RIM, (cx, cy), r + 1, 2)
    # Soft inner specular pixel
    pygame.draw.rect(surf, (224, 242, 254), (cx - r // 2, cy - r // 2, 3, 3))
    # Tiny '+' badge at top-right
    bx, by = cx + r - 2, cy - r + 2
    pygame.draw.circle(surf, (12, 24, 18), (bx, by), 7)
    pygame.draw.circle(surf, GD_HEAL_GREEN, (bx, by), 7, 1)
    pygame.draw.rect(surf, (242, 245, 250), (bx - 4, by - 1, 9, 2))
    pygame.draw.rect(surf, (242, 245, 250), (bx - 1, by - 4, 2, 9))


def draw_enemy_unit_shape(surf: pygame.Surface, level: int, cx: int, cy: int, radius: int) -> None:
    """Zombie Light-Green polygon with crimson rim: 1=Circle, 2=Triangle, 3=Square, 4=Pentagon, 5=Hexagon, 6=Heptagon."""
    r = max(2, int(radius))
    lvl = max(1, min(6, int(level)))
    rim_w = 1 if r < 5 else 2
    if lvl == 1:
        pygame.draw.circle(surf, GD_ZOMBIE_FILL, (cx, cy), r)
        pygame.draw.circle(surf, GD_ZOMBIE_RIM, (cx, cy), r + 1, rim_w)
    elif lvl == 2:
        pts = [(cx, cy - r), (cx - r, cy + r), (cx + r, cy + r)]
        out = [(cx, cy - r - 1), (cx - r - 1, cy + r + 1), (cx + r + 1, cy + r + 1)]
        pygame.draw.polygon(surf, GD_ZOMBIE_FILL, pts)
        pygame.draw.polygon(surf, GD_ZOMBIE_RIM, out, rim_w)
    elif lvl == 3:
        rect = pygame.Rect(cx - r, cy - r, r * 2, r * 2)
        pygame.draw.rect(surf, GD_ZOMBIE_FILL, rect)
        pygame.draw.rect(surf, GD_ZOMBIE_RIM, rect.inflate(2, 2), rim_w)
    else:
        sides = lvl + 1  # 4 -> 5 (Pentagon), 5 -> 6 (Hexagon), 6 -> 7 (Heptagon)
        start_a = 0.0 if sides == 6 else -math.pi / 2
        pygame.draw.polygon(surf, GD_ZOMBIE_FILL, regular_polygon_pts(cx, cy, r, sides, start_a))
        pygame.draw.polygon(surf, GD_ZOMBIE_RIM, regular_polygon_pts(cx, cy, r + 1, sides, start_a), rim_w)


def draw_assassin_star(surf: pygame.Surface, cx: int, cy: int, radius: int) -> None:
    """Crisp 4-pointed Enemy Assassin star: fat green fill + 1px red outline ONLY (no spin, no afterimage, no white core)."""
    outer_r = max(3.0, float(max(2, int(radius))) * GD_ASSASSIN_SIZE_SCALE)
    inner_r = max(1.0, outer_r * GD_ASSASSIN_INNER_SHARPNESS)
    pts: list[tuple[int, int]] = []
    for i in range(8):
        ang = -math.pi / 2.0 + i * (math.pi / 4.0)
        rad = outer_r if (i % 2 == 0) else inner_r
        pts.append((int(round(cx + rad * math.cos(ang))), int(round(cy + rad * math.sin(ang)))))
    pygame.draw.polygon(surf, GD_ASSASSIN_FILL, pts)
    pygame.draw.polygon(surf, GD_ASSASSIN_RIM, pts, 1)


def lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    k = max(0.0, min(1.0, float(t)))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * k)),
        int(round(c0[1] + (c1[1] - c0[1]) * k)),
        int(round(c0[2] + (c1[2] - c0[2]) * k)),
    )


def draw_ai_unit(
    surf: pygame.Surface,
    team_int: int,
    level: int,
    cx: int,
    cy: int,
    base_radius: int,
    scale: float = 1.0,
    alpha: float = 1.0,
    unit_kind: int = protocol.GD_UNIT_KIND_NORMAL,
) -> None:
    """Draw an Ally or Enemy AI unit (including 4-pointed star Assassin) with optional scale and alpha blending."""
    a = max(0.0, min(1.0, float(alpha)))
    if a <= 0.005:
        return
    r = max(2, int(round(base_radius * max(0.2, float(scale)))))
    is_assassin = (team_int != 0 and int(unit_kind) == protocol.GD_UNIT_KIND_ASSASSIN)
    if a >= 0.99:
        if team_int == 0:
            draw_ally_unit_shape(surf, cx, cy, r)
        elif is_assassin:
            draw_assassin_star(surf, cx, cy, r)
        else:
            draw_enemy_unit_shape(surf, level, cx, cy, r)
        return
    max_r = int(math.ceil(r * GD_ASSASSIN_SIZE_SCALE)) if is_assassin else r
    spr_sz = max_r * 2 + 12
    spr = pygame.Surface((spr_sz, spr_sz), pygame.SRCALPHA)
    sc = spr_sz // 2
    if team_int == 0:
        draw_ally_unit_shape(spr, sc, sc, r)
    elif is_assassin:
        draw_assassin_star(spr, sc, sc, r)
    else:
        draw_enemy_unit_shape(spr, level, sc, sc, r)
    spr.set_alpha(max(0, min(255, int(round(255.0 * a)))))
    surf.blit(spr, (cx - sc, cy - sc))


def draw_spawn_shockwave_ring(
    surf: pygame.Surface,
    cx: int,
    cy: int,
    radius: float,
    color: tuple[int, int, int],
    alpha: float,
) -> None:
    """Draw a hollow expanding spawn shockwave ring centered at (cx, cy)."""
    a = max(0.0, min(1.0, float(alpha)))
    r = max(2, int(round(radius)))
    if a <= 0.01:
        return
    sz = r * 2 + 6
    sc = sz // 2
    ov = pygame.Surface((sz, sz), pygame.SRCALPHA)
    pygame.draw.circle(ov, (color[0], color[1], color[2], max(0, min(255, int(round(255.0 * a))))), (sc, sc), r, 2)
    surf.blit(ov, (cx - sc, cy - sc))


def _hazard_rgb_for_team(team: str) -> tuple[int, int, int]:
    t = (team or "NEUTRAL").upper()
    if t == "ENEMY":
        return GD_HAZARD_ENEMY_RGB
    if t == "ALLY":
        return GD_HAZARD_ALLY_RGB
    return GD_HAZARD_NEUTRAL_RGB


def _paint_diagonal_stripes(
    target: pygame.Surface,
    color: tuple[int, int, int],
    alpha: int,
    scroll_px: float,
    stripe_w_px: int = GD_HAZARD_STRIPE_WIDTH_PX,
) -> None:
    """Paint seamless edge-to-edge 45-degree scrolling hazard stripes across `target`."""
    w, h = target.get_size()
    if w <= 0 or h <= 0:
        return
    diag_scale = math.sqrt(2.0)
    band_c = max(2.0, float(stripe_w_px) * diag_scale)
    period_c = band_c * 2.0
    phase = (float(scroll_px) * diag_scale) % period_c
    rgba = (color[0], color[1], color[2], max(0, min(255, int(alpha))))
    c = -period_c + phase
    c_end = float(w + h) + period_c + 2.0
    y_top = -1
    y_bot = h + 1
    while c < c_end:
        pts = [
            (int(round(c - y_top)), y_top),
            (int(round(c + band_c - y_top)), y_top),
            (int(round(c + band_c - y_bot)), y_bot),
            (int(round(c - y_bot)), y_bot),
        ]
        pygame.draw.polygon(target, rgba, pts)
        c += period_c


def draw_poi_hazard_zone(
    surf: pygame.Surface,
    bx: int,
    by: int,
    edges: list[int],
    n: int,
    poi: dict[str, Any],
    now: float = 0.0,
) -> None:
    """Render seamless edge-to-edge scrolling 45-deg hazard-stripe POI zone (NO dark outline or square border)."""
    gx = int(poi.get("x", 0))
    gy = int(poi.get("y", 0))
    span = max(1, int(poi.get("span", 3)))
    half = span // 2
    x0 = max(0, gx - half)
    y0 = max(0, gy - half)
    x1 = min(n, gx + half + 1)
    y1 = min(n, gy + half + 1)
    if x0 >= x1 or y0 >= y1:
        return

    zone = pygame.Rect(bx + edges[x0], by + edges[y0], edges[x1] - edges[x0], edges[y1] - edges[y0])
    if zone.width <= 0 or zone.height <= 0:
        return

    owner = str(poi.get("owner", "NEUTRAL")).upper()
    capturing = poi.get("capturing_team")
    cap_team = str(capturing).upper() if capturing else ""
    cap_frac = max(0.0, min(1.0, float(poi.get("capture_progress", 0.0)) / 100.0))

    zone_surf = pygame.Surface((zone.width, zone.height), pygame.SRCALPHA)
    stripe_alpha = max(1, int(round(255.0 * GD_HAZARD_STRIPE_OPACITY)))
    scroll_px = float(now) * GD_HAZARD_SCROLL_SPEED_PX
    base_rgb = _hazard_rgb_for_team(owner)
    _paint_diagonal_stripes(zone_surf, base_rgb, stripe_alpha, scroll_px)

    # Progressive bottom-to-top capture fill using the capturing team's stripe color
    if cap_team in ("ALLY", "ENEMY") and cap_frac > 0.0:
        fill_h = max(1, int(round(zone.height * cap_frac)))
        fill_y = max(0, zone.height - fill_h)
        cap_rgb = _hazard_rgb_for_team(cap_team)
        fill_rect = pygame.Rect(0, fill_y, zone.width, zone.height - fill_y)
        zone_surf.fill((0, 0, 0, 0), fill_rect)
        cap_surf = pygame.Surface((zone.width, zone.height), pygame.SRCALPHA)
        cap_surf.fill((cap_rgb[0], cap_rgb[1], cap_rgb[2], max(18, int(round(255.0 * 0.16)))), fill_rect)
        old_clip = cap_surf.get_clip()
        cap_surf.set_clip(fill_rect)
        _paint_diagonal_stripes(cap_surf, cap_rgb, min(255, int(round(255.0 * 0.44))), scroll_px)
        cap_surf.set_clip(old_clip)
        zone_surf.blit(cap_surf, (0, 0))

    surf.blit(zone_surf, zone.topleft)


def draw_poi_flag_and_bar(
    surf: pygame.Surface,
    bx: int,
    by: int,
    edges: list[int],
    n: int,
    poi: dict[str, Any],
) -> None:
    """Render centered Minesweeper flag and compact HP/capture bar on top of maze walls."""
    gx = int(poi.get("x", 0))
    gy = int(poi.get("y", 0))
    span = max(1, int(poi.get("span", 3)))
    half = span // 2
    x0 = max(0, gx - half)
    y0 = max(0, gy - half)
    x1 = min(n, gx + half + 1)
    y1 = min(n, gy + half + 1)
    if x0 >= x1 or y0 >= y1 or not (0 <= gx < n and 0 <= gy < n):
        return

    owner = str(poi.get("owner", "NEUTRAL")).upper()
    capturing = poi.get("capturing_team")
    cap_team = str(capturing).upper() if capturing else ""

    if owner == "ALLY":
        flag_col = GD_HAZARD_ALLY_RGB
        bar_col = GD_HAZARD_ALLY_RGB
        bar_frac = max(0.0, min(1.0, float(poi.get("hp", 100.0)) / 100.0))
    elif owner == "ENEMY":
        flag_col = GD_HAZARD_ENEMY_RGB
        bar_col = GD_HAZARD_ENEMY_RGB
        bar_frac = max(0.0, min(1.0, float(poi.get("hp", 100.0)) / 100.0))
    else:
        flag_col = GD_NEUTRAL_FLAG
        if cap_team == "ALLY":
            bar_col = GD_HAZARD_ALLY_RGB
        elif cap_team == "ENEMY":
            bar_col = GD_HAZARD_ENEMY_RGB
        else:
            bar_col = GD_HAZARD_NEUTRAL_RGB
        bar_frac = max(0.0, min(1.0, float(poi.get("capture_progress", 0.0)) / 100.0))

    zone = pygame.Rect(bx + edges[x0], by + edges[y0], edges[x1] - edges[x0], edges[y1] - edges[y0])
    board_px = (edges[-1] - edges[0]) if len(edges) >= 2 else n * 16
    uniform_cell = max(4, board_px // max(1, n))
    fcx = bx + (edges[gx] + edges[gx + 1]) // 2
    fcy = by + (edges[gy] + edges[gy + 1]) // 2 + 1
    flag_size = max(10, int(uniform_cell * 1.20))
    draw_minesweeper_flag(surf, fcx, fcy, flag_size, flag_col=flag_col, pole_col=GD_POLE_WHITE)

    # Small simple HP / capture bar directly above flag (no % text)
    bw = max(18, int(uniform_cell * 1.25))
    bh = 5 if uniform_cell < 18 else 6
    bar_y = max(zone.y + 2, by + edges[gy] - bh - 2)
    bar_r = pygame.Rect(fcx - bw // 2, bar_y, bw, bh)
    pygame.draw.rect(surf, (10, 10, 12), bar_r)
    fill_w = max(0, int(round((bw - 2) * bar_frac)))
    if fill_w > 0:
        pygame.draw.rect(surf, bar_col, (bar_r.x + 1, bar_r.y + 1, fill_w, bh - 2))
    pygame.draw.rect(surf, bar_col, bar_r, 1)


def draw_poi_overlay(
    surf: pygame.Surface,
    bx: int,
    by: int,
    edges: list[int],
    n: int,
    poi: dict[str, Any],
    now: float = 0.0,
) -> None:
    """Combined helper rendering hazard-stripe zone + centered Minesweeper flag + HP/capture bar."""
    draw_poi_hazard_zone(surf, bx, by, edges, n, poi, now=now)
    draw_poi_flag_and_bar(surf, bx, by, edges, n, poi)
