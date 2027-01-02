"""Authoritative Ground Defense co-op PvE engine: symmetric equal-distance maze, supply lines, neoplasm, and AI flow-fields."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import heapq
import math
import random
import time
from typing import Any, Iterable

import protocol

_INF = 1_000_000
_CARDINAL_STEPS = ((0, -1), (0, 1), (-1, 0), (1, 0))
_STEP_BITS = (
    (0, -1, protocol.WALL_UP, protocol.WALL_DOWN),
    (1, 0, protocol.WALL_RIGHT, protocol.WALL_LEFT),
    (0, 1, protocol.WALL_DOWN, protocol.WALL_UP),
    (-1, 0, protocol.WALL_LEFT, protocol.WALL_RIGHT),
)

_LIVES_BY_DIFF = {
    protocol.GD_DIFF_EASY: 3,
    protocol.GD_DIFF_MEDIUM: 2,
    protocol.GD_DIFF_HARD: 1,
    protocol.GD_DIFF_INSANE: 1,
}
_MAX_POI_ENEMY_LEVEL = 5
_POI_LEVEL_STEPS_BY_DIFF = {
    protocol.GD_DIFF_EASY: (15.0, 30.0, 40.0, 60.0),
    protocol.GD_DIFF_MEDIUM: (10.0, 20.0, 30.0, 40.0),
    protocol.GD_DIFF_HARD: (10.0, 15.0, 20.0, 20.0),
    protocol.GD_DIFF_INSANE: (10.0, 15.0, 20.0, 20.0),
}
_STRAY_BATCH_MAX = 60
_STRAY_BATCH_BOUNDS_BY_DIFF = {
    protocol.GD_DIFF_EASY: (5, 10),
    protocol.GD_DIFF_MEDIUM: (8, 15),
    protocol.GD_DIFF_HARD: (10, 25),
    protocol.GD_DIFF_INSANE: (10, 25),
}
_MEDKIT_YELLOW_COST = 100.0
_ALLY_REINFORCE_YELLOW_COST = 200.0
_CAPTURER_ALLY_POI_DMG_BY_DIFF = {
    protocol.GD_DIFF_EASY: 40.0,
    protocol.GD_DIFF_MEDIUM: 50.0,
    protocol.GD_DIFF_HARD: 100.0,
    protocol.GD_DIFF_INSANE: 100.0,
}
_SPEED_MULT_BY_DIFF = {
    protocol.GD_DIFF_EASY: 1.5,
    protocol.GD_DIFF_MEDIUM: 1.5,
    protocol.GD_DIFF_HARD: 3.0,
    protocol.GD_DIFF_INSANE: 3.0,
}
_ALLY_CAPTURE_FIRST_SPAWN_DELAY = 5.0
_ENEMY_POI_UNIT_CAP_PER_POI = 2
_ENEMY_SPAWN_BOUNDS_BY_DIFF = {
    protocol.GD_DIFF_EASY: (8.0, 4.0),
    protocol.GD_DIFF_MEDIUM: (7.0, 3.0),
    protocol.GD_DIFF_HARD: (5.0, 2.0),
    protocol.GD_DIFF_INSANE: (5.0, 2.0),
}
_PULSE_CAP_BY_DIFF = {
    protocol.GD_DIFF_EASY: 3,
    protocol.GD_DIFF_MEDIUM: 4,
    protocol.GD_DIFF_HARD: 4,
    protocol.GD_DIFF_INSANE: 4,
}
_PULSE_COOLDOWN_BY_DIFF = {
    protocol.GD_DIFF_EASY: 0.5,
    protocol.GD_DIFF_MEDIUM: 0.3,
    protocol.GD_DIFF_HARD: 0.1,
    protocol.GD_DIFF_INSANE: 0.1,
}
_ASSASSIN_CHANCE_BY_DIFF = {
    protocol.GD_DIFF_EASY: 0.50,
    protocol.GD_DIFF_MEDIUM: 0.50,
    protocol.GD_DIFF_HARD: 0.75,
    protocol.GD_DIFF_INSANE: 0.75,
}
_ASSASSIN_TRIGGER_SEC = 2.0
_ASSASSIN_COOLDOWN_BY_DIFF = {
    protocol.GD_DIFF_EASY: 20.0,
    protocol.GD_DIFF_MEDIUM: 15.0,
    protocol.GD_DIFF_HARD: 10.0,
    protocol.GD_DIFF_INSANE: 10.0,
}
_RED_COIN_BLINK_SEC = 60.0
_RED_COIN_DESPAWN_SEC = 63.0
_RED_COIN_RESPAWN_DELAY_SEC = 5.0
_RED_COIN_FILL_SEC = 240.0
_MAX_TICK_DT = 0.25
_MIN_FLOW_FIELD_INTERVAL_SEC = 0.30
_MIN_ASSASSIN_FIELD_INTERVAL_SEC = 0.25
_MIN_FLANKER_FIELD_INTERVAL_SEC = 1.2
_MAX_FLANKER_REBUILDS_PER_TICK = 2
_TEAMMATE_REVIVE_SEC = 3.0
_MAX_REMOVED_DELTA_PER_PAYLOAD = 320
_MAX_NEW_PULSES_PER_TICK = 2
_MAX_GLOBAL_ACTIVE_PULSES = 28


def _morton_key(pos: tuple[int, int]) -> int:
    x, y = pos
    res = 0
    for bit in range(8):
        res |= ((x >> bit) & 1) << (2 * bit)
        res |= ((y >> bit) & 1) << (2 * bit + 1)
    return res


@dataclass
class POIState:
    id: int
    x: int
    y: int
    span: int
    is_center: bool
    owner: str  # "ALLY" | "ENEMY" | "NEUTRAL"
    hp: float = 100.0
    capture_progress: float = 0.0
    capturing_team: str | None = None
    spawn_timer: float = 0.0
    capture_spawn_delay: float = 0.0
    pulse_cooldown: float = 0.0
    enemy_level: int = 1
    level_timer: float = 0.0
    neutralize_timer: float = 0.0
    assassin_cooldown: float = 0.0

    def zone_tiles(self) -> set[tuple[int, int]]:
        half = self.span // 2
        return {
            (tx, ty)
            for ty in range(self.y - half, self.y + half + 1)
            for tx in range(self.x - half, self.x + half + 1)
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "x": self.x,
            "y": self.y,
            "span": self.span,
            "is_center": self.is_center,
            "owner": self.owner,
            "hp": round(self.hp, 1),
            "capture_progress": round(self.capture_progress, 1),
            "capturing_team": self.capturing_team,
        }


@dataclass
class GDPlayerState:
    player_id: str
    username: str
    slot: int
    x: int
    y: int
    home_x: int
    home_y: int
    hp: float = 100.0
    max_hp: float = 100.0
    lives: int = 2
    knocked_out: bool = False
    revive_progress: float = 0.0
    aim_dir: str = "RIGHT"
    reload_cd: float = 0.0
    yellow_coins: float = 0.0
    red_coins: int = 0
    medkit_cd: float = 0.0
    ally_buy_cd: float = 0.0
    can_paint: bool = True
    kills: int = 0
    tiles_cleansed: int = 0
    pois_captured: int = 0
    revives: int = 0
    move_tokens: float = 6.0
    last_move_at: float | None = None
    last_move_seq: int = 0


@dataclass
class AIUnit:
    uid: int
    team: str  # "ALLY" | "ENEMY"
    level: int
    role: str  # "ALLY" | "ATTACKER" | "CAPTURER"
    source: str  # "poi" | "stray" | "bought" | "assassin"
    x: int
    y: int
    prev_x: int
    prev_y: int
    speed: float
    move_accum: float = 0.0
    cleansed: int = 0
    home_x: int = 0
    home_y: int = 0
    is_assassin: bool = False
    target_player_id: str | None = None
    flanker: bool = False
    target_poi_id: int | None = None
    chokepoint_cutter: bool = False


@dataclass
class HealBubble:
    x: int
    y: int
    radius: int = 2
    remaining_sec: float = 10.0
    heal_per_sec: float = 22.5
    created_at: float = 0.0


@dataclass
class NeoplasmPulse:
    pid: int
    poi_id: int
    path: list[tuple[int, int]]
    flat_path: list[int]
    target: tuple[int, int]
    start_at: float
    duration: float
    checked_idx: int = 0


def _open_border(walls: list[list[int]], x1: int, y1: int, x2: int, y2: int) -> None:
    if x2 == x1 + 1:
        walls[y1][x1] &= ~protocol.WALL_RIGHT
        walls[y2][x2] &= ~protocol.WALL_LEFT
    elif x2 == x1 - 1:
        walls[y1][x1] &= ~protocol.WALL_LEFT
        walls[y2][x2] &= ~protocol.WALL_RIGHT
    elif y2 == y1 + 1:
        walls[y1][x1] &= ~protocol.WALL_DOWN
        walls[y2][x2] &= ~protocol.WALL_UP
    elif y2 == y1 - 1:
        walls[y1][x1] &= ~protocol.WALL_UP
        walls[y2][x2] &= ~protocol.WALL_DOWN


def _bfs_flat(walls: list[list[int]], start: tuple[int, int]) -> list[int]:
    n = len(walls)
    dist = [_INF] * (n * n)
    sx, sy = start
    s_idx = sy * n + sx
    dist[s_idx] = 0
    q = deque([s_idx])
    while q:
        idx = q.popleft()
        nd = dist[idx] + 1
        y, x = divmod(idx, n)
        mask = walls[y][x]
        if not (mask & protocol.WALL_UP) and y > 0:
            ni = idx - n
            if dist[ni] == _INF:
                dist[ni] = nd
                q.append(ni)
        if not (mask & protocol.WALL_RIGHT) and x + 1 < n:
            ni = idx + 1
            if dist[ni] == _INF:
                dist[ni] = nd
                q.append(ni)
        if not (mask & protocol.WALL_DOWN) and y + 1 < n:
            ni = idx + n
            if dist[ni] == _INF:
                dist[ni] = nd
                q.append(ni)
        if not (mask & protocol.WALL_LEFT) and x > 0:
            ni = idx - 1
            if dist[ni] == _INF:
                dist[ni] = nd
                q.append(ni)
    return dist


def _resolve_target_ratio(settings: dict[str, Any], rng: random.Random) -> float:
    mode = settings.get("density_mode", protocol.DENSITY_SPARSE)
    if mode == protocol.DENSITY_SPARSE:
        return rng.uniform(0.30, 0.35)
    if mode == protocol.DENSITY_DENSE:
        return rng.uniform(0.50, 0.70)
    if mode == protocol.DENSITY_CUSTOM:
        return min(0.85, max(0.05, float(settings.get("custom_density", 35)) / 100.0))
    return 0.32


def _clear_room_interior(walls: list[list[int]], cx: int, cy: int, span: int) -> None:
    half = span // 2
    for ty in range(cy - half, cy + half + 1):
        for tx in range(cx - half, cx + half + 1):
            if tx + 1 <= cx + half:
                _open_border(walls, tx, ty, tx + 1, ty)
            if ty + 1 <= cy + half:
                _open_border(walls, tx, ty, tx, ty + 1)


def generate_ground_defense_maze(
    grid_size: int,
    settings: dict[str, Any],
    rng: random.Random,
) -> tuple[list[list[int]], list[POIState]]:
    """Generate a non-mirrored V2 wide-avenue maze across all difficulties, picking the fairest of 4 candidates."""
    import maze_engine

    n = int(grid_size)
    if not (protocol.GD_MIN_GRID <= n <= 100):
        raise ValueError(f"Ground Defense grid_size must be {protocol.GD_MIN_GRID}..100, got {n}")

    difficulty = settings.get("gd_difficulty", protocol.GD_DIFF_MEDIUM)
    n_stray = int(settings.get("gd_neutral_pois", 5))
    maze_gen = settings.get("maze_gen", protocol.MAZE_GEN_V1)
    mid = n // 2
    lo, hi = 2, n - 3
    corner_idxs = (lo * n + lo, lo * n + hi, hi * n + lo, hi * n + hi)

    # Sample up to 8 non-mirrored candidates (V1 default or V2 experimental) and pick the lowest corner distance spread
    best_walls: list[list[int]] | None = None
    best_spread = float("inf")
    for _ in range(8):
        target_ratio = _resolve_target_ratio(settings, rng)
        cand_walls = maze_engine.generate_maze(n, target_ratio, rng, maze_gen=maze_gen)
        _clear_room_interior(cand_walls, mid, mid, 5)
        for cx, cy in ((lo, lo), (hi, lo), (lo, hi), (hi, hi)):
            _clear_room_interior(cand_walls, cx, cy, 3)
        dists = _bfs_flat(cand_walls, (mid, mid))
        c_dists = [dists[i] for i in corner_idxs]
        lo_d, hi_d = min(c_dists), max(c_dists)
        spread = (hi_d - lo_d) / max(1, lo_d)
        if spread < best_spread:
            best_spread = spread
            best_walls = cand_walls
            if spread <= 0.20:
                break

    assert best_walls is not None
    walls = best_walls
    pois: list[POIState] = [
        POIState(id=0, x=mid, y=mid, span=5, is_center=True, owner="NEUTRAL", hp=0.0),
    ]
    next_id = 1

    if difficulty in (protocol.GD_DIFF_HARD, protocol.GD_DIFF_INSANE):
        corner_specs = {
            "TL": (lo, lo, 1, 1),
            "TR": (hi, lo, -1, 1),
            "BL": (lo, hi, 1, -1),
            "BR": (hi, hi, -1, -1),
        }
        ally_corner = rng.choice(("TL", "TR", "BL", "BR"))
        abx, aby, adx, ady = corner_specs[ally_corner]
        a1x = abx + adx * rng.randint(0, 2)
        a1y = aby + ady * rng.randint(0, 2)
        if rng.random() < 0.5:
            a2x = a1x + adx * rng.randint(5, 7)
            a2y = a1y + ady * rng.randint(0, 2)
        else:
            a2x = a1x + adx * rng.randint(0, 2)
            a2y = a1y + ady * rng.randint(5, 7)

        for ax, ay in ((a1x, a1y), (a2x, a2y)):
            _clear_room_interior(walls, ax, ay, 3)
            pois.append(POIState(id=next_id, x=ax, y=ay, span=3, is_center=False, owner="ALLY", hp=100.0))
            next_id += 1

        for cname in ("TL", "TR", "BL", "BR"):
            if cname == ally_corner:
                continue
            ebx, eby, edx, edy = corner_specs[cname]
            ex = ebx + edx * rng.randint(0, 4)
            ey = eby + edy * rng.randint(0, 4)
            _clear_room_interior(walls, ex, ey, 3)
            pois.append(POIState(id=next_id, x=ex, y=ey, span=3, is_center=False, owner="ENEMY", hp=100.0))
            next_id += 1

        def _prefer_neutral(cx: int, cy: int) -> bool:
            in_x = (cx < mid) if ally_corner.endswith("L") else (cx >= mid)
            in_y = (cy < mid) if ally_corner.startswith("T") else (cy >= mid)
            return not (in_x and in_y)

        bias_prob = 0.80
    else:
        ally_side = rng.choice(("LEFT", "RIGHT", "TOP", "BOTTOM"))
        c_off = 5
        if ally_side == "LEFT":
            ally_coords = ((lo, mid - c_off), (lo, mid), (lo, mid + c_off))
            opp_corners = ((hi, lo), (hi, hi))
            opp_center = (hi, mid)
        elif ally_side == "RIGHT":
            ally_coords = ((hi, mid - c_off), (hi, mid), (hi, mid + c_off))
            opp_corners = ((lo, lo), (lo, hi))
            opp_center = (lo, mid)
        elif ally_side == "TOP":
            ally_coords = ((mid - c_off, lo), (mid, lo), (mid + c_off, lo))
            opp_corners = ((lo, hi), (hi, hi))
            opp_center = (mid, hi)
        else:
            ally_coords = ((mid - c_off, hi), (mid, hi), (mid + c_off, hi))
            opp_corners = ((lo, lo), (hi, lo))
            opp_center = (mid, lo)

        if difficulty == protocol.GD_DIFF_EASY:
            enemy_coords: tuple[tuple[int, int], ...] = (rng.choice((opp_corners[0], opp_center, opp_corners[1])),)
        else:
            enemy_coords = opp_corners

        for ax, ay in ally_coords:
            _clear_room_interior(walls, ax, ay, 3)
            pois.append(POIState(id=next_id, x=ax, y=ay, span=3, is_center=False, owner="ALLY", hp=100.0))
            next_id += 1
        for ex, ey in enemy_coords:
            _clear_room_interior(walls, ex, ey, 3)
            pois.append(POIState(id=next_id, x=ex, y=ey, span=3, is_center=False, owner="ENEMY", hp=100.0))
            next_id += 1

        def _prefer_neutral(cx: int, cy: int) -> bool:
            if ally_side == "LEFT":
                return cx > mid
            if ally_side == "RIGHT":
                return cx < mid
            if ally_side == "TOP":
                return cy > mid
            return cy < mid

        bias_prob = 0.65 if difficulty == protocol.GD_DIFF_MEDIUM else 0.0

    all_cands = [(cx, cy) for cy in range(lo, hi + 1) for cx in range(lo, hi + 1)]
    rng.shuffle(all_cands)

    def _can_place_neutral(cx: int, cy: int) -> bool:
        return all(max(abs(cx - p.x), abs(cy - p.y)) >= (5 if p.is_center else 4) for p in pois)

    for _ in range(n_stray):
        use_bias = bias_prob > 0.0 and rng.random() < bias_prob
        placed = False
        if use_bias:
            for cx, cy in all_cands:
                if _prefer_neutral(cx, cy) and _can_place_neutral(cx, cy):
                    _clear_room_interior(walls, cx, cy, 3)
                    pois.append(POIState(id=next_id, x=cx, y=cy, span=3, is_center=False, owner="NEUTRAL", hp=0.0))
                    next_id += 1
                    placed = True
                    break
        if not placed:
            for cx, cy in all_cands:
                if _can_place_neutral(cx, cy):
                    _clear_room_interior(walls, cx, cy, 3)
                    pois.append(POIState(id=next_id, x=cx, y=cy, span=3, is_center=False, owner="NEUTRAL", hp=0.0))
                    next_id += 1
                    placed = True
                    break
        if not placed:
            break

    # Guarantee fair <= 50% center-to-4-corner spread (even on Dense V2) via minimal single-doorway shortcuts
    corner_coords = ((lo, lo), (hi, lo), (lo, hi), (hi, hi))
    for _ in range(24):
        dists = _bfs_flat(walls, (mid, mid))
        c_dists = [dists[cy * n + cx] for cx, cy in corner_coords]
        min_d, max_d = min(c_dists), max(c_dists)
        if max_d <= min_d * 1.45:
            break
        far_pos = corner_coords[c_dists.index(max_d)]
        d_far = _bfs_flat(walls, far_pos)
        target_d = min_d * 1.25
        best_wall: tuple[int, int, int, int] | None = None
        best_score = float("inf")
        for y in range(n):
            row = walls[y]
            for x in range(n):
                u = y * n + x
                du, dfu = dists[u], d_far[u]
                if x + 1 < n and (row[x] & protocol.WALL_RIGHT):
                    v = u + 1
                    new_d = min(du + 1 + d_far[v], dists[v] + 1 + dfu)
                    if new_d < max_d:
                        score = abs(new_d - target_d) + (50.0 if new_d < min_d else 0.0)
                        if score < best_score:
                            best_score = score
                            best_wall = (x, y, x + 1, y)
                if y + 1 < n and (row[x] & protocol.WALL_DOWN):
                    v = u + n
                    new_d = min(du + 1 + d_far[v], dists[v] + 1 + dfu)
                    if new_d < max_d:
                        score = abs(new_d - target_d) + (50.0 if new_d < min_d else 0.0)
                        if score < best_score:
                            best_score = score
                            best_wall = (x, y, x, y + 1)
        if best_wall is None:
            fx, fy = far_pos
            step_x = 1 if mid > fx else (-1 if mid < fx else 0)
            step_y = 1 if mid > fy else (-1 if mid < fy else 0)
            for cx, cy in ((fx, fy), (fx + step_x, fy), (fx, fy + step_y)):
                if not (0 <= cx < n and 0 <= cy < n):
                    continue
                if step_x != 0 and 0 <= cx + step_x < n:
                    bit = protocol.WALL_RIGHT if step_x > 0 else protocol.WALL_LEFT
                    if walls[cy][cx] & bit:
                        best_wall = (cx, cy, cx + step_x, cy)
                        break
                if step_y != 0 and 0 <= cy + step_y < n:
                    bit = protocol.WALL_DOWN if step_y > 0 else protocol.WALL_UP
                    if walls[cy][cx] & bit:
                        best_wall = (cx, cy, cx, cy + step_y)
                        break
            if best_wall is None:
                break
        _open_border(walls, *best_wall)

    return walls, pois


class GroundDefenseMatch:
    """Authoritative co-op PvE state machine for Ground Defense (1..9 players)."""

    def __init__(
        self,
        settings: dict[str, Any],
        players: list[dict[str, Any]],
        seed: int | None = None,
        countdown_sec: float | None = None,
    ) -> None:
        self.rng = random.Random(seed)
        self.settings = dict(settings)
        self.gamemode = protocol.MODE_GROUND
        if not (1 <= len(players) <= protocol.MAX_PLAYERS):
            raise ValueError(f"GroundDefenseMatch requires 1..{protocol.MAX_PLAYERS} players.")

        self.difficulty: str = self.settings.get("gd_difficulty", protocol.GD_DIFF_MEDIUM)
        if self.difficulty not in protocol.VALID_GD_DIFFICULTIES:
            raise ValueError(f"Unsupported gd_difficulty: {self.difficulty!r}")
        self._insane_ai: bool = self.difficulty == protocol.GD_DIFF_INSANE
        self.maze_gen: str = self.settings.get("maze_gen", protocol.MAZE_GEN_V1)
        self.maze_kind: str = "V2-EXP" if self.maze_gen == protocol.MAZE_GEN_V2 else "V1-ASYM"
        self._last_stray_batch_count: int = 0
        self._last_tick_ms: float = 0.0

        self.width = self.height = int(self.settings.get("grid_size", protocol.GD_MIN_GRID))
        self.total_floor_tiles = self.width * self.height
        self.walls, self.pois = generate_ground_defense_maze(self.width, self.settings, self.rng)
        self._neighbors: list[tuple[int, ...]] = []
        self._rebuild_neighbors()

        self._poi_by_tile: dict[tuple[int, int], POIState] = {}
        self._poi_by_core: dict[tuple[int, int], POIState] = {}
        self._poi_by_id: dict[int, POIState] = {}
        self._rebuild_poi_caches()

        self.start_time = time.monotonic()
        self.countdown_total = max(
            0.0,
            float(countdown_sec if countdown_sec is not None else self.settings.get("countdown_sec", 0.0)),
        )
        self.play_start_time = self.start_time + self.countdown_total
        self._last_now = self.start_time
        self._last_sim_now = self.start_time
        self.finished = False
        self.finish_reason: str | None = None
        self.winner: str | None = None

        self.ally_tiles: set[tuple[int, int]] = set()
        self.enemy_tiles: set[tuple[int, int]] = set()
        self._delta_ally_added: set[tuple[int, int]] = set()
        self._delta_ally_removed: set[tuple[int, int]] = set()
        self._delta_enemy_added: set[tuple[int, int]] = set()
        self._delta_enemy_removed: set[tuple[int, int]] = set()

        self.max_enemy_level: int = _MAX_POI_ENEMY_LEVEL
        self.initial_enemy_pois: int = sum(1 for p in self.pois if p.owner == "ENEMY")

        ally_pois = [p for p in self.pois if p.owner == "ALLY"]
        for poi in ally_pois:
            for ty in range(poi.y - 2, poi.y + 3):
                if not (0 <= ty < self.height):
                    continue
                for tx in range(poi.x - 2, poi.x + 3):
                    if not (0 <= tx < self.width):
                        continue
                    pos = (tx, ty)
                    if pos not in self._poi_by_tile:
                        self.ally_tiles.add(pos)
        start_lives = _LIVES_BY_DIFF[self.difficulty]
        self.players: list[GDPlayerState] = []
        for idx, p_info in enumerate(players):
            home = ally_pois[idx % len(ally_pois)]
            self.players.append(
                GDPlayerState(
                    player_id=str(p_info["player_id"]),
                    username=str(p_info["username"]),
                    slot=int(p_info["slot"]),
                    x=home.x,
                    y=home.y,
                    home_x=home.x,
                    home_y=home.y,
                    lives=start_lives,
                )
            )
        self._players_by_id: dict[str, GDPlayerState] = {p.player_id: p for p in self.players}
        self._initial_player_count = len(self.players)

        self.units: list[AIUnit] = []
        self._next_unit_id = 1
        self.pulses: list[NeoplasmPulse] = []
        self._next_pulse_id = 1
        self._sent_pulse_ids: set[int] = set()
        self.red_coins: dict[tuple[int, int], int] = {}
        self.red_coin_spawned_at: dict[int, float] = {}
        self._red_coin_respawn_timers: list[float] = []
        self._next_coin_id = 1
        self._red_coin_timer = 0.0
        self.heal_bubbles: list[HealBubble] = []

        # All starting Ally & Enemy POIs spawn 1 unit immediately when play begins (after countdown).
        # Enemy POIs stagger initial pulse cooldowns; Ally POIs start fresh on the 20s cycle.
        enemy_seq = 0
        for poi in self.pois:
            if poi.owner == "ALLY":
                poi.spawn_timer = 0.0
            elif poi.owner == "ENEMY":
                poi.pulse_cooldown = (enemy_seq % 5) * 0.1
                enemy_seq += 1

        self._enemy_spawn_timer: float = self._roll_enemy_spawn_interval(self.initial_enemy_pois)
        self._last_enemy_poi_count: int = self.initial_enemy_pois
        self._stray_spawn_timer = self.rng.uniform(45.0, 60.0)
        self._ff_age = 99.0
        self._ff_dirty = True
        self._ff_has_built = False
        self._ff_living_players: list[int] | None = None
        self._ff_non_enemy_pois: list[int] | None = None
        self._ff_ally_targets: list[int] | None = None
        self._ff_target_cache: dict[str, tuple[int, int, float, list[int]]] = {}
        self._ff_flanker_cache: dict[int, tuple[float, tuple[int, int, tuple[int, ...]], list[int]]] = {}
        self._ally_tile_version: int = 0
        self._enemy_tile_version: int = 0
        self._flanker_rebuilds_this_tick: int = 0
        self._ff_ally_chokepoints: list[int] | None = None
        self._ff_ally_chokepoints_built_at: float = -99.0
        self._ff_ally_chokepoints_sig: tuple[int, int, tuple[int, ...]] | None = None
        self._ff_heavy_capturers: list[int] | None = None
        self._ff_heavy_capturers_built_at: float = -99.0
        self._ff_heavy_capturers_sig: tuple[tuple[int, int, tuple[int, ...]], tuple[int, ...], int] | None = None
        self._insane_heavy_rebuilt_this_tick: bool = False
        self._insane_atk_rr: int = 0
        self._insane_cap_rr: int = 0
        self._ff_poi_cache: dict[int, list[int]] = {}
        self._laser_danger_tiles: set[int] = set()
        self._in_tick: bool = False
        self._need_ally_prune: bool = False
        self._need_enemy_prune: bool = False
        self._units_by_pos: dict[tuple[int, int], list[AIUnit]] | None = None
        self._dead_uids: set[int] = set()
        self._pulse_rr_offset: int = 0

        # Seed initial red coins on neutral non-POI floor tiles (bounded by maze-size red coin cap)
        for _ in range(min(max(2, len(self.players)), self._red_coin_cap())):
            self._spawn_red_coin()

        self._initial_units_spawned: bool = False
        if self.countdown_total <= 0.0:
            self._spawn_initial_units()

    def _rebuild_neighbors(self) -> None:
        n = self.width
        nb_list: list[tuple[int, ...]] = []
        for y in range(n):
            row = self.walls[y]
            for x in range(n):
                mask = row[x]
                idx = y * n + x
                nbs: list[int] = []
                if not (mask & protocol.WALL_UP) and y > 0:
                    nbs.append(idx - n)
                if not (mask & protocol.WALL_RIGHT) and x + 1 < n:
                    nbs.append(idx + 1)
                if not (mask & protocol.WALL_DOWN) and y + 1 < n:
                    nbs.append(idx + n)
                if not (mask & protocol.WALL_LEFT) and x > 0:
                    nbs.append(idx - 1)
                nb_list.append(tuple(nbs))
        self._neighbors = nb_list
        if hasattr(self, "_ff_target_cache"):
            self._ff_target_cache.clear()
        if hasattr(self, "_ff_flanker_cache"):
            self._ff_flanker_cache.clear()
        if hasattr(self, "_ff_poi_cache"):
            self._ff_poi_cache.clear()
        if hasattr(self, "_ff_ally_chokepoints_sig"):
            self._ff_ally_chokepoints = None
            self._ff_ally_chokepoints_sig = None
            self._ff_heavy_capturers = None
            self._ff_heavy_capturers_sig = None

    def _rebuild_poi_caches(self) -> None:
        self._poi_by_tile = {}
        self._poi_by_core = {}
        self._poi_by_id = {}
        for poi in self.pois:
            self._poi_by_id[poi.id] = poi
            self._poi_by_core[(poi.x, poi.y)] = poi
            for pos in poi.zone_tiles():
                self._poi_by_tile[pos] = poi

    def _sync_clock(self, now: float | None) -> float:
        current = time.monotonic() if now is None else float(now)
        if current > self._last_now:
            self._last_now = current
        return self._last_now

    def _countdown_remaining(self) -> float:
        return max(0.0, self.play_start_time - self._last_now)

    def _elapsed_ms(self) -> int:
        if self._countdown_remaining() > 0.0:
            return 0
        return max(0, int((self._last_now - self.play_start_time) * 1000 + 1e-6))

    def _effective_players(self) -> int:
        return max(1, min(5, len(self.players)))

    def _stray_batch_bounds(self) -> tuple[int, int]:
        base_lo, base_hi = _STRAY_BATCH_BOUNDS_BY_DIFF[self.difficulty]
        mult = 1.0 + 0.5 * (self._effective_players() - 1)
        lo = min(_STRAY_BATCH_MAX, int(round(base_lo * mult)))
        hi = min(_STRAY_BATCH_MAX, int(round(base_hi * mult)))
        return lo, hi

    def _stray_unit_cap(self) -> int:
        _, hi = self._stray_batch_bounds()
        return 2 * hi

    def _neoplasm_pulse_cap(self) -> int:
        base = _PULSE_CAP_BY_DIFF[self.difficulty]
        p_eff = self._effective_players()
        return base + int(round(3.0 * math.log2(p_eff) / math.log2(5.0)))

    def _neoplasm_pulse_cooldown(self) -> float:
        return _PULSE_COOLDOWN_BY_DIFF[self.difficulty]

    def _neoplasm_pulse_speed(self) -> float:
        return protocol.GD_PULSE_SPEED_BY_DIFF[self.difficulty]

    def _ally_spawn_interval(self, ally_poi_count: int | None = None) -> float:
        if ally_poi_count is None:
            ally_poi_count = sum(1 for p in self.pois if p.owner == "ALLY")
        half_max = max(2.0, len(self.pois) / 2.0)
        k = max(1, int(ally_poi_count))
        u = min(1.0, max(0.0, (k - 1) / (half_max - 1.0)))
        return 5.0 * (6.0 ** u)

    def _red_coin_cap(self) -> int:
        return int(protocol.gd_red_coin_cap(self.width, self._effective_players()))

    def _red_coin_spawn_interval(self) -> float:
        return _RED_COIN_FILL_SEC / max(1, self._red_coin_cap())

    def _enemy_spawn_window(self, enemy_poi_count: int) -> tuple[float, float]:
        base_slow, base_fast = _ENEMY_SPAWN_BOUNDS_BY_DIFF[self.difficulty]
        t = ((self._effective_players() - 1) / 4.0) ** 0.7
        slow = base_slow * (1.0 - 0.40 * t)
        fast = base_fast * (1.0 - 0.50 * t)
        u = min(1.0, max(0.0, (enemy_poi_count - 1) / 5.0))
        lam = 2.0
        factor = (1.0 - math.exp(-lam * u)) / (1.0 - math.exp(-lam))
        base = fast + (slow - fast) * factor
        jitter = 1.0 + 1.0 * factor
        return base, jitter

    def _roll_enemy_spawn_interval(self, enemy_poi_count: int) -> float:
        base, jitter = self._enemy_spawn_window(enemy_poi_count)
        return max(0.5, self.rng.uniform(base - jitter, base + jitter))

    def _clamp_enemy_spawn_timer(self, enemy_poi_count: int | None = None) -> None:
        if enemy_poi_count is None:
            enemy_poi_count = sum(1 for p in self.pois if p.owner == "ENEMY")
        prev_count = self._last_enemy_poi_count
        self._last_enemy_poi_count = enemy_poi_count
        if enemy_poi_count <= 0:
            return
        if prev_count <= 0:
            self._enemy_spawn_timer = self._roll_enemy_spawn_interval(enemy_poi_count)
            return
        base, jitter = self._enemy_spawn_window(enemy_poi_count)
        if self._enemy_spawn_timer > base + jitter:
            self._enemy_spawn_timer = base + jitter

    def attacker_probability(self) -> float:
        enemy_count = sum(1 for p in self.pois if p.owner == "ENEMY")
        max_extra = max(1, (len(self.pois) - 1) - self.initial_enemy_pois)
        extra_held = max(0, enemy_count - self.initial_enemy_pois)
        return min(0.70, 0.10 + 0.60 * min(1.0, extra_held / max_extra))

    def _add_ally_tile(self, pos: tuple[int, int]) -> None:
        if pos not in self.ally_tiles:
            self.ally_tiles.add(pos)
            self._ally_tile_version += 1
            self._delta_ally_removed.discard(pos)
            self._delta_ally_added.add(pos)

    def _remove_ally_tile(self, pos: tuple[int, int]) -> None:
        if pos in self.ally_tiles:
            self.ally_tiles.remove(pos)
            self._ally_tile_version += 1
            self._delta_ally_added.discard(pos)
            self._delta_ally_removed.add(pos)

    def _add_enemy_tile(self, pos: tuple[int, int]) -> None:
        if pos not in self.enemy_tiles:
            self.enemy_tiles.add(pos)
            self._enemy_tile_version += 1
            self._delta_enemy_removed.discard(pos)
            self._delta_enemy_added.add(pos)

    def _remove_enemy_tile(self, pos: tuple[int, int]) -> None:
        if pos in self.enemy_tiles:
            self.enemy_tiles.remove(pos)
            self._enemy_tile_version += 1
            self._delta_enemy_added.discard(pos)
            self._delta_enemy_removed.add(pos)

    def _is_ally_territory(self, pos: tuple[int, int]) -> bool:
        if pos in self.ally_tiles:
            return True
        poi = self._poi_by_tile.get(pos)
        return poi is not None and poi.owner == "ALLY"

    def _is_adjacent_open_to_ally(self, pos: tuple[int, int]) -> bool:
        n = self.width
        idx = pos[1] * n + pos[0]
        for nb_idx in self._neighbors[idx]:
            ny, nx = divmod(nb_idx, n)
            if self._is_ally_territory((nx, ny)):
                return True
        return False

    def _prune_disconnected_ally_tiles(self) -> None:
        if not self.ally_tiles:
            for p in self.players:
                if not self._is_ally_territory((p.x, p.y)):
                    p.can_paint = False
            return

        n = self.width
        visited: set[int] = set()
        q: deque[int] = deque()
        for poi in self.pois:
            if poi.owner == "ALLY":
                for tx, ty in poi.zone_tiles():
                    idx = ty * n + tx
                    if idx not in visited:
                        visited.add(idx)
                        q.append(idx)

        ally_idxs = {y * n + x for x, y in self.ally_tiles}
        while q:
            cur = q.popleft()
            for nb in self._neighbors[cur]:
                if nb not in visited and nb in ally_idxs:
                    visited.add(nb)
                    q.append(nb)

        for pos in list(self.ally_tiles):
            if (pos[1] * n + pos[0]) not in visited:
                self._remove_ally_tile(pos)

        for p in self.players:
            if not self._is_ally_territory((p.x, p.y)):
                p.can_paint = False

    def _flush_pending_prunes(self) -> None:
        if self._need_ally_prune:
            self._need_ally_prune = False
            self._prune_disconnected_ally_tiles()
        if self._need_enemy_prune:
            self._need_enemy_prune = False
            self._prune_disconnected_enemy_tiles()

    def _destroy_ally_tile(self, pos: tuple[int, int]) -> None:
        if pos in self.ally_tiles:
            self._remove_ally_tile(pos)
            if self._in_tick:
                self._need_ally_prune = True
            else:
                self._prune_disconnected_ally_tiles()

    def _prune_disconnected_enemy_tiles(self) -> None:
        if not self.enemy_tiles:
            return
        n = self.width
        visited: set[int] = set()
        q: deque[int] = deque()
        for poi in self.pois:
            if poi.owner == "ENEMY":
                for tx, ty in poi.zone_tiles():
                    idx = ty * n + tx
                    if idx not in visited:
                        visited.add(idx)
                        q.append(idx)

        enemy_idxs = {y * n + x for x, y in self.enemy_tiles}
        while q:
            cur = q.popleft()
            for nb in self._neighbors[cur]:
                if nb not in visited and nb in enemy_idxs:
                    visited.add(nb)
                    q.append(nb)

        for pos in list(self.enemy_tiles):
            if (pos[1] * n + pos[0]) not in visited:
                self._remove_enemy_tile(pos)
        self._ff_dirty = True

    def _destroy_enemy_tile(self, pos: tuple[int, int]) -> None:
        if pos in self.enemy_tiles:
            self._remove_enemy_tile(pos)
            if self._in_tick:
                self._need_enemy_prune = True
            else:
                self._prune_disconnected_enemy_tiles()

    def _is_enemy_network_tile(self, pos: tuple[int, int]) -> bool:
        if pos in self.enemy_tiles:
            return True
        poi = self._poi_by_tile.get(pos)
        return poi is not None and poi.owner == "ENEMY"

    def _launch_neoplasm_pulse(self, poi: POIState, now: float) -> bool:
        n = self.width
        start_idx = poi.y * n + poi.x
        active_targets = {pl.target for pl in self.pulses}
        parent: dict[int, int] = {start_idx: -1}
        q: deque[int] = deque([start_idx])
        frontier_deg: dict[int, int] = {}
        frontier_par: dict[int, int] = {}
        neighbors = self._neighbors
        enemy_tiles = self.enemy_tiles
        ally_tiles = self.ally_tiles
        poi_by_tile = self._poi_by_tile

        while q:
            cur = q.popleft()
            for nb in neighbors[cur]:
                if nb in parent:
                    continue
                ny, nx = divmod(nb, n)
                nb_pos = (nx, ny)
                nb_poi = poi_by_tile.get(nb_pos)
                if nb_pos in enemy_tiles or (nb_poi is not None and nb_poi.owner == "ENEMY"):
                    parent[nb] = cur
                    q.append(nb)
                elif (
                    nb_pos not in ally_tiles
                    and nb_poi is None
                    and nb_pos not in active_targets
                ):
                    frontier_deg[nb] = frontier_deg.get(nb, 0) + 1
                    if nb not in frontier_par:
                        frontier_par[nb] = cur

        if not frontier_deg:
            return False

        cands = list(frontier_deg.keys())
        weights = [4 if frontier_deg[c] == 1 else (2 if frontier_deg[c] == 2 else 1) for c in cands]
        target_idx = self.rng.choices(cands, weights=weights, k=1)[0]

        rev_idxs = [target_idx]
        walk = frontier_par[target_idx]
        while walk != -1:
            rev_idxs.append(walk)
            walk = parent[walk]
        rev_idxs.reverse()

        path: list[tuple[int, int]] = []
        flat_path: list[int] = []
        for idx in rev_idxs:
            py, px = divmod(idx, n)
            path.append((px, py))
            flat_path.append(px)
            flat_path.append(py)

        steps = max(1, len(path) - 1)
        dur = steps / self._neoplasm_pulse_speed()
        pid = self._next_pulse_id
        self._next_pulse_id += 1
        self.pulses.append(
            NeoplasmPulse(
                pid=pid,
                poi_id=poi.id,
                path=path,
                flat_path=flat_path,
                target=path[-1],
                start_at=now,
                duration=dur,
                checked_idx=0,
            )
        )
        return True

    def _spawn_unit(
        self,
        team: str,
        x: int,
        y: int,
        level: int,
        role: str,
        source: str,
        speed: float | None = None,
        is_assassin: bool = False,
        target_player_id: str | None = None,
        flanker: bool = False,
        target_poi_id: int | None = None,
        chokepoint_cutter: bool = False,
    ) -> AIUnit:
        uid = self._next_unit_id
        self._next_unit_id += 1
        if speed is not None:
            unit_speed = speed
        else:
            mult = _SPEED_MULT_BY_DIFF[self.difficulty]
            if team == "ALLY":
                unit_speed = 0.75 * mult
            else:
                base_speed = self.rng.uniform(1.10, 1.50) if source == "stray" else self.rng.uniform(0.25, 1.50)
                unit_speed = base_speed * mult * 1.5
        unit = AIUnit(
            uid=uid,
            team=team,
            level=max(1, int(level)),
            role=role,
            source=source,
            x=x,
            y=y,
            prev_x=x,
            prev_y=y,
            speed=unit_speed,
            home_x=x,
            home_y=y,
            is_assassin=is_assassin,
            target_player_id=target_player_id,
            flanker=bool(flanker),
            target_poi_id=target_poi_id,
            chokepoint_cutter=bool(chokepoint_cutter),
        )
        self.units.append(unit)
        return unit

    def _configure_insane_enemy_spawn(
        self,
        unit: AIUnit,
        *,
        allow_chokepoint: bool = True,
    ) -> None:
        if not self._insane_ai or unit.team != "ENEMY" or unit.is_assassin:
            return
        if unit.role == "ATTACKER":
            living = [p for p in self.players if not p.knocked_out]
            if len(living) >= 2 and unit.target_player_id is None:
                unit.target_player_id = living[self._insane_atk_rr % len(living)].player_id
                self._insane_atk_rr += 1
        elif unit.role == "CAPTURER" and not unit.flanker:
            if allow_chokepoint and unit.level <= 2 and self.rng.random() < 0.30:
                unit.chokepoint_cutter = True
            elif unit.level <= 2 and unit.target_poi_id is None:
                non_enemy = [p for p in self.pois if p.owner != "ENEMY"]
                if len(non_enemy) >= 2:
                    unit.target_poi_id = non_enemy[self._insane_cap_rr % len(non_enemy)].id
                    self._insane_cap_rr += 1

    def _spawn_initial_units(self, events: list[dict[str, Any]] | None = None) -> None:
        if self._initial_units_spawned:
            return
        self._initial_units_spawned = True
        ally_poi_count = sum(1 for p in self.pois if p.owner == "ALLY")
        enemy_poi_count = sum(1 for p in self.pois if p.owner == "ENEMY")
        ally_unit_count = sum(1 for u in self.units if u.team == "ALLY")
        poi_enemy_count = sum(1 for u in self.units if u.team == "ENEMY" and u.source == "poi")
        atk_prob = self.attacker_probability()
        for poi in self.pois:
            if self.finished:
                break
            if poi.owner == "ALLY":
                poi.spawn_timer = 0.0
                poi.capture_spawn_delay = 0.0
                if ally_unit_count < 5 * max(1, ally_poi_count):
                    unit = self._spawn_unit(team="ALLY", x=poi.x, y=poi.y, level=1, role="ALLY", source="poi")
                    self._resolve_unit_interactions(unit, events)
                    ally_unit_count += 1
            elif poi.owner == "ENEMY":
                if poi_enemy_count < _ENEMY_POI_UNIT_CAP_PER_POI * enemy_poi_count:
                    role = "ATTACKER" if self.rng.random() < atk_prob else "CAPTURER"
                    unit = self._spawn_unit(
                        team="ENEMY",
                        x=poi.x,
                        y=poi.y,
                        level=poi.enemy_level,
                        role=role,
                        source="poi",
                    )
                    self._configure_insane_enemy_spawn(unit)
                    self._resolve_unit_interactions(unit, events)
                    poi_enemy_count += 1

    def _spawn_red_coin(self) -> None:
        n = self.width
        occupied = {(p.x, p.y) for p in self.players} | set(self.red_coins.keys())
        for _ in range(40):
            rx = self.rng.randrange(n)
            ry = self.rng.randrange(n)
            pos = (rx, ry)
            if pos in occupied or pos in self._poi_by_tile:
                continue
            cid = self._next_coin_id
            self._next_coin_id += 1
            self.red_coins[pos] = cid
            self.red_coin_spawned_at[cid] = max(self._last_now, self.play_start_time)
            return

    def _flip_poi_to_neutral(self, poi: POIState, events: list[dict[str, Any]] | None = None) -> None:
        prev_owner = poi.owner
        poi.owner = "NEUTRAL"
        poi.hp = 0.0
        poi.capture_progress = 0.0
        poi.capturing_team = None
        poi.spawn_timer = 0.0
        poi.capture_spawn_delay = 0.0
        poi.pulse_cooldown = 0.0
        poi.enemy_level = 1
        poi.level_timer = 0.0
        poi.neutralize_timer = 0.0
        poi.assassin_cooldown = 0.0
        self.pulses = [pl for pl in self.pulses if pl.poi_id != poi.id]
        if prev_owner == "ALLY":
            if self._in_tick:
                self._need_ally_prune = True
            else:
                self._prune_disconnected_ally_tiles()
        elif prev_owner == "ENEMY":
            if self._in_tick:
                self._need_enemy_prune = True
            else:
                self._prune_disconnected_enemy_tiles()
            self._clamp_enemy_spawn_timer()
        self._ff_heavy_capturers = None
        self._ff_heavy_capturers_sig = None
        self._ff_ally_chokepoints_sig = None
        self._ff_dirty = True
        if events is not None:
            events.append({"kind": "POI_NEUTRALIZED", "poi_id": poi.id, "prev_owner": prev_owner, "x": poi.x, "y": poi.y})

    def _flip_poi_to_enemy(self, poi: POIState, events: list[dict[str, Any]] | None = None) -> None:
        was_ally = poi.owner == "ALLY"
        poi.owner = "ENEMY"
        poi.hp = 100.0
        poi.capture_progress = 0.0
        poi.capturing_team = None
        poi.spawn_timer = 0.0
        poi.capture_spawn_delay = 0.0
        poi.pulse_cooldown = 0.0
        poi.enemy_level = 1
        poi.level_timer = 0.0
        poi.neutralize_timer = 0.0
        poi.assassin_cooldown = 0.0
        if was_ally:
            if self._in_tick:
                self._need_ally_prune = True
            else:
                self._prune_disconnected_ally_tiles()
        self._ff_flanker_cache.pop(poi.id, None)
        self._ff_heavy_capturers = None
        self._ff_heavy_capturers_sig = None
        self._ff_ally_chokepoints_sig = None
        self._clamp_enemy_spawn_timer()
        self._ff_dirty = True
        if events is not None:
            events.append({"kind": "POI_CAPTURED", "poi_id": poi.id, "owner": "ENEMY", "x": poi.x, "y": poi.y})
        self._check_end_conditions()

    def _flip_poi_to_ally(
        self,
        poi: POIState,
        capturers: list[GDPlayerState],
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        was_enemy = poi.owner == "ENEMY"
        poi.owner = "ALLY"
        poi.hp = 100.0
        poi.capture_progress = 0.0
        poi.capturing_team = None
        poi.spawn_timer = 0.0
        poi.capture_spawn_delay = _ALLY_CAPTURE_FIRST_SPAWN_DELAY
        poi.pulse_cooldown = 0.0
        poi.enemy_level = 1
        poi.level_timer = 0.0
        poi.neutralize_timer = 0.0
        poi.assassin_cooldown = 0.0
        for p in capturers:
            p.pois_captured += 1
            p.yellow_coins += 20.0
            p.can_paint = True
        poi_zone = poi.zone_tiles()
        for p in self.players:
            if not p.knocked_out and (p.x, p.y) in poi_zone:
                p.can_paint = True
        if was_enemy:
            self.pulses = [pl for pl in self.pulses if pl.poi_id != poi.id]
            if self._in_tick:
                self._need_enemy_prune = True
            else:
                self._prune_disconnected_enemy_tiles()
            self._clamp_enemy_spawn_timer()
        self._ff_heavy_capturers = None
        self._ff_heavy_capturers_sig = None
        self._ff_ally_chokepoints_sig = None
        self._ff_dirty = True
        if events is not None:
            events.append({"kind": "POI_CAPTURED", "poi_id": poi.id, "owner": "ALLY", "x": poi.x, "y": poi.y})
        self._check_end_conditions()

    def _damage_player(self, p: GDPlayerState, dmg: float, events: list[dict[str, Any]] | None = None) -> None:
        if p.knocked_out:
            return
        p.hp = max(0.0, p.hp - dmg)
        if p.hp <= 0.0:
            p.knocked_out = True
            p.revive_progress = 0.0
            p.can_paint = False
            self._ff_dirty = True
            if events is not None:
                events.append({"kind": "PLAYER_KO", "player_id": p.player_id, "slot": p.slot})
            self._check_end_conditions()

    def _is_unit_alive(self, unit: AIUnit) -> bool:
        if self._units_by_pos is not None:
            return unit.uid not in self._dead_uids
        return unit in self.units

    def _kill_unit(self, unit: AIUnit) -> None:
        if self._units_by_pos is not None:
            if unit.uid in self._dead_uids:
                return
            self._dead_uids.add(unit.uid)
            pos = (unit.x, unit.y)
            bucket = self._units_by_pos.get(pos)
            if bucket is not None:
                try:
                    bucket.remove(unit)
                except ValueError:
                    pass
                if not bucket:
                    self._units_by_pos.pop(pos, None)
            return
        if unit in self.units:
            self.units.remove(unit)

    def _index_move_unit(self, unit: AIUnit, old_pos: tuple[int, int], new_pos: tuple[int, int]) -> None:
        by_pos = self._units_by_pos
        if by_pos is None or old_pos == new_pos:
            return
        old_bucket = by_pos.get(old_pos)
        if old_bucket is not None:
            try:
                old_bucket.remove(unit)
            except ValueError:
                pass
            if not old_bucket:
                by_pos.pop(old_pos, None)
        by_pos.setdefault(new_pos, []).append(unit)

    def _resolve_unit_interactions(self, unit: AIUnit, events: list[dict[str, Any]] | None = None) -> None:
        if not self._is_unit_alive(unit):
            return
        pos = (unit.x, unit.y)

        if unit.team == "ENEMY":
            # 1. Living player on same tile -> instant hit & enemy dies
            for p in self.players:
                if not p.knocked_out and (p.x, p.y) == pos:
                    dmg = 25.0 if unit.is_assassin else (20.0 + 5.0 * (unit.level - 1))
                    self._kill_unit(unit)
                    self._damage_player(p, dmg, events)
                    return

            # 2. Ally AI unit on same tile -> Ally dies, Enemy loses 1 level
            #    (Assassins are immune to Ally AI units — skip unit-vs-unit combat)
            if not unit.is_assassin:
                if self._units_by_pos is not None:
                    same_tile = list(self._units_by_pos.get(pos, ()))
                else:
                    same_tile = [u for u in self.units if (u.x, u.y) == pos]
                for other in same_tile:
                    if other.team == "ALLY" and self._is_unit_alive(other):
                        self._kill_unit(other)
                        unit.level -= 1
                        if unit.level <= 0:
                            self._kill_unit(unit)
                            return

            # 3. Any Enemy unit reaching a Neutral or Ally POI flag center (poi.x, poi.y)
            poi = self._poi_by_core.get(pos)
            if poi is not None and poi.owner == "NEUTRAL":
                self._kill_unit(unit)
                if events is not None:
                    events.append({"kind": "ENEMY_HIT_POI", "poi_id": poi.id, "x": poi.x, "y": poi.y})
                self._flip_poi_to_enemy(poi, events)
                return
            if poi is not None and poi.owner == "ALLY":
                self._kill_unit(unit)
                if events is not None:
                    events.append({"kind": "ENEMY_HIT_POI", "poi_id": poi.id, "x": poi.x, "y": poi.y})
                dmg = _CAPTURER_ALLY_POI_DMG_BY_DIFF[self.difficulty]
                poi.hp = max(0.0, poi.hp - dmg)
                if poi.hp <= 0.0:
                    self._flip_poi_to_neutral(poi, events)
                elif events is not None:
                    events.append({"kind": "POI_DAMAGED", "poi_id": poi.id, "hp": round(poi.hp, 1)})
                return

            # 4. Enemy stepping on Ally blue tile -> destroys tile + supply cut-off + enemy loses 1 level
            #    (Assassins are immune to Ally blue tiles and glide over them untouched)
            if pos in self.ally_tiles and not unit.is_assassin:
                self._destroy_ally_tile(pos)
                unit.level -= 1
                if unit.level <= 0:
                    self._kill_unit(unit)
                return
        else:
            # ALLY unit: 1. Collide with Enemy AI unit (Assassins are immune to Ally AI units)
            if self._units_by_pos is not None:
                same_tile = list(self._units_by_pos.get(pos, ()))
            else:
                same_tile = [u for u in self.units if (u.x, u.y) == pos]
            for other in same_tile:
                if other.team == "ENEMY" and not other.is_assassin and self._is_unit_alive(other):
                    self._kill_unit(unit)
                    other.level -= 1
                    if other.level <= 0:
                        self._kill_unit(other)
                    return

            # 2. Capture Neutral POI center flag immediately OR attack Enemy POI center flag (-25 HP & Ally dies)
            poi = self._poi_by_core.get(pos)
            if poi is not None and poi.owner == "NEUTRAL":
                self._kill_unit(unit)
                if events is not None:
                    events.append({"kind": "ALLY_HIT_POI", "poi_id": poi.id, "x": poi.x, "y": poi.y})
                self._flip_poi_to_ally(poi, [], events)
                return
            if poi is not None and poi.owner == "ENEMY":
                self._kill_unit(unit)
                if events is not None:
                    events.append({"kind": "ALLY_HIT_POI", "poi_id": poi.id, "x": poi.x, "y": poi.y})
                poi.hp = max(0.0, poi.hp - 25.0)
                if poi.hp <= 0.0:
                    self._flip_poi_to_neutral(poi, events)
                elif events is not None:
                    events.append({"kind": "POI_DAMAGED", "poi_id": poi.id, "hp": round(poi.hp, 1)})
                return

            # 3. Cleanse Enemy infected tile (disappears after 3 cleanses)
            if pos in self.enemy_tiles:
                self._destroy_enemy_tile(pos)
                unit.cleansed += 1
                if unit.cleansed >= 3:
                    self._kill_unit(unit)

    def _multi_bfs(self, sources: Iterable[int]) -> list[int]:
        nn = self.width * self.height
        dist = [_INF] * nn
        q: deque[int] = deque()
        for s in sources:
            if dist[s] == _INF:
                dist[s] = 0
                q.append(s)
        neighbors = self._neighbors
        while q:
            cur = q.popleft()
            nd = dist[cur] + 1
            for nb in neighbors[cur]:
                if dist[nb] == _INF:
                    dist[nb] = nd
                    q.append(nb)
        return dist

    def _refresh_flow_fields(self, dt: float) -> None:
        self._ff_age += dt
        if self._ff_has_built:
            if self._ff_age < _MIN_FLOW_FIELD_INTERVAL_SEC:
                return
            if not self._ff_dirty and self._ff_age < 0.40:
                return
        self._ff_has_built = True
        self._ff_age = 0.0
        self._ff_dirty = False
        n = self.width

        living_src = [p.y * n + p.x for p in self.players if not p.knocked_out]
        self._ff_living_players = self._multi_bfs(living_src) if living_src else None

        poi_src: list[int] = [poi.y * n + poi.x for poi in self.pois if poi.owner != "ENEMY"]
        self._ff_non_enemy_pois = self._multi_bfs(poi_src) if poi_src else None

        ally_target_src: list[int] = [y * n + x for x, y in self.enemy_tiles]
        ally_target_src.extend(u.y * n + u.x for u in self.units if u.team == "ENEMY" and not u.is_assassin)
        ally_target_src.extend(poi.y * n + poi.x for poi in self.pois if poi.owner != "ALLY")
        self._ff_ally_targets = self._multi_bfs(ally_target_src) if ally_target_src else None

    def _poi_ally_resistance(self, poi: POIState) -> int:
        ally_tiles = self.ally_tiles
        if not ally_tiles:
            return 0
        cnt = 0
        px, py = poi.x, poi.y
        for ty in range(py - 3, py + 4):
            for tx in range(px - 3, px + 4):
                if (tx, ty) in ally_tiles:
                    cnt += 1
        return cnt

    def _pick_flanker_target_poi_id(self) -> int | None:
        scored = [
            (poi, self._poi_ally_resistance(poi))
            for poi in self.pois
            if poi.owner in ("ALLY", "NEUTRAL")
        ]
        if not scored:
            return None
        min_res = min(res for _, res in scored)
        least_defended = [poi.id for poi, res in scored if res <= min_res + 4]
        return self.rng.choice(least_defended)

    def _build_flanker_dijkstra(self, target_poi: POIState) -> list[int]:
        """Weighted Dijkstra from target_poi where entering Ally blue tiles or other Ally POI 3x3 zones costs max(25, N)."""
        n = self.width
        nn = n * n
        blue_weight = max(25, n)
        weights = [1] * nn
        for ax, ay in self.ally_tiles:
            weights[ay * n + ax] = blue_weight
        for poi in self.pois:
            if poi.owner == "ALLY" and poi.id != target_poi.id:
                for zx, zy in poi.zone_tiles():
                    weights[zy * n + zx] = blue_weight
        target_idx = target_poi.y * n + target_poi.x
        weights[target_idx] = 1

        dist = [_INF] * nn
        dist[target_idx] = 0
        pq: list[int] = [target_idx]  # packed (d << 14) | idx since nn <= 10000 < 16384
        neighbors = self._neighbors
        heappop = heapq.heappop
        heappush = heapq.heappush
        while pq:
            entry = heappop(pq)
            d = entry >> 14
            cur = entry & 0x3FFF
            if d > dist[cur]:
                continue
            for nb in neighbors[cur]:
                nd = d + weights[nb]
                if nd < dist[nb]:
                    dist[nb] = nd
                    heappush(pq, (nd << 14) | nb)
        return dist

    def _ally_territory_signature(self) -> tuple[int, int, tuple[int, ...]]:
        return (
            len(self.ally_tiles),
            self._ally_tile_version,
            tuple(p.id for p in self.pois if p.owner == "ALLY"),
        )

    def _get_flanker_field(self, unit: AIUnit) -> list[int] | None:
        target_poi = self._poi_by_id.get(unit.target_poi_id) if unit.target_poi_id is not None else None
        if target_poi is None or target_poi.owner == "ENEMY":
            if unit.target_poi_id is not None:
                self._ff_flanker_cache.pop(unit.target_poi_id, None)
            unit.target_poi_id = self._pick_flanker_target_poi_id()
            target_poi = self._poi_by_id.get(unit.target_poi_id) if unit.target_poi_id is not None else None
            if target_poi is None:
                return self._ff_non_enemy_pois
        sig = self._ally_territory_signature()
        cached = self._ff_flanker_cache.get(target_poi.id)
        if cached is not None:
            built_at, cached_sig, cached_field = cached
            if cached_sig == sig or (self._last_now - built_at) < _MIN_FLANKER_FIELD_INTERVAL_SEC:
                return cached_field
            if self._flanker_rebuilds_this_tick >= _MAX_FLANKER_REBUILDS_PER_TICK:
                return cached_field
        elif self._flanker_rebuilds_this_tick >= _MAX_FLANKER_REBUILDS_PER_TICK:
            return self._ff_non_enemy_pois
        self._flanker_rebuilds_this_tick += 1
        field = self._build_flanker_dijkstra(target_poi)
        self._ff_flanker_cache[target_poi.id] = (self._last_now, sig, field)
        return field

    def _get_assassin_field(self, unit: AIUnit) -> list[int] | None:
        target_pid = unit.target_player_id
        target_p = self._players_by_id.get(target_pid) if target_pid is not None else None
        if target_p is not None and not target_p.knocked_out:
            cached = self._ff_target_cache.get(target_pid)
            if cached is None:
                field = self._multi_bfs([target_p.y * self.width + target_p.x])
                self._ff_target_cache[target_pid] = (target_p.x, target_p.y, self._last_now, field)
                return field
            if (cached[0] != target_p.x or cached[1] != target_p.y) and (
                self._last_now - cached[2] >= _MIN_ASSASSIN_FIELD_INTERVAL_SEC
            ):
                field = self._multi_bfs([target_p.y * self.width + target_p.x])
                self._ff_target_cache[target_pid] = (target_p.x, target_p.y, self._last_now, field)
                return field
            return cached[3]
        return self._ff_living_players if self._ff_living_players is not None else self._ff_non_enemy_pois

    def _find_ally_chokepoints(self) -> list[int]:
        """Single-pass iterative Tarjan articulation-point + subtree-size scan over ally_tiles rooted at Ally POIs."""
        if len(self.ally_tiles) < 6:
            return []
        n = self.width
        ally_idxs = {y * n + x for x, y in self.ally_tiles}
        ally_poi_zone_idxs: set[int] = set()
        for poi in self.pois:
            if poi.owner == "ALLY":
                for zx, zy in poi.zone_tiles():
                    ally_poi_zone_idxs.add(zy * n + zx)
        if not ally_poi_zone_idxs:
            return []

        neighbors = self._neighbors
        root_nbs: list[int] = []
        root_nb_set: set[int] = set()
        for idx in ally_idxs:
            for nb in neighbors[idx]:
                if nb in ally_poi_zone_idxs:
                    root_nbs.append(idx)
                    root_nb_set.add(idx)
                    break
        if not root_nbs:
            return []

        def _graph_nbs(u: int) -> list[int]:
            if u == -1:
                return root_nbs
            out = [nb for nb in neighbors[u] if nb in ally_idxs]
            if u in root_nb_set:
                out.append(-1)
            return out

        disc: dict[int, int] = {-1: 0}
        low: dict[int, int] = {-1: 0}
        sub: dict[int, int] = {-1: 0}
        cut: dict[int, int] = {}
        timer = 1
        stack: list[list[Any]] = [[-1, -2, _graph_nbs(-1), 0]]

        while stack:
            frame = stack[-1]
            u: int = frame[0]
            parent: int = frame[1]
            nb_list: list[int] = frame[2]
            ni: int = frame[3]
            if ni < len(nb_list):
                frame[3] = ni + 1
                nb = nb_list[ni]
                if nb == parent:
                    continue
                if nb not in disc:
                    disc[nb] = timer
                    low[nb] = timer
                    timer += 1
                    sub[nb] = 1
                    stack.append([nb, u, _graph_nbs(nb), 0])
                elif disc[nb] < low[u]:
                    low[u] = disc[nb]
            else:
                stack.pop()
                if u != -1 and parent != -1:
                    sub[parent] += sub[u]
                    if low[u] < low[parent]:
                        low[parent] = low[u]
                    if low[u] >= disc[parent]:
                        cut[parent] = cut.get(parent, 0) + sub[u]

        ranked = sorted(((-c, idx) for idx, c in cut.items() if c >= 3))
        return [idx for _, idx in ranked[:12]]

    def _get_chokepoint_field(self) -> list[int] | None:
        if len(self.ally_tiles) < 6:
            return None
        sig = self._ally_territory_signature()
        if self._ff_ally_chokepoints_sig == sig:
            return self._ff_ally_chokepoints
        interval = 1.2 if self.width >= 70 else 0.8
        if self._ff_ally_chokepoints_sig is not None and (self._last_now - self._ff_ally_chokepoints_built_at) < interval:
            return self._ff_ally_chokepoints
        if self._insane_heavy_rebuilt_this_tick:
            return self._ff_ally_chokepoints
        self._insane_heavy_rebuilt_this_tick = True
        self._ff_ally_chokepoints_built_at = self._last_now
        self._ff_ally_chokepoints_sig = sig
        chokepoints = self._find_ally_chokepoints()
        self._ff_ally_chokepoints = self._multi_bfs(chokepoints) if chokepoints else None
        return self._ff_ally_chokepoints

    def _build_heavy_capturer_dijkstra(self) -> list[int] | None:
        """Shared multi-source weighted Dijkstra from all non-Enemy POIs (green=2, neutral=3, ally blue=10)."""
        sources = [poi.y * self.width + poi.x for poi in self.pois if poi.owner != "ENEMY"]
        if not sources:
            return None
        n = self.width
        nn = n * n
        weights = [3] * nn
        for ex, ey in self.enemy_tiles:
            weights[ey * n + ex] = 2
        for poi in self.pois:
            if poi.owner == "ENEMY":
                for zx, zy in poi.zone_tiles():
                    weights[zy * n + zx] = 2
        for ax, ay in self.ally_tiles:
            weights[ay * n + ax] = 10
        dist = [_INF] * nn
        pq: list[int] = []
        heappush = heapq.heappush
        heappop = heapq.heappop
        for s in sources:
            weights[s] = 1
            if dist[s] == _INF:
                dist[s] = 0
                heappush(pq, s)
        neighbors = self._neighbors
        while pq:
            entry = heappop(pq)
            d = entry >> 14
            cur = entry & 0x3FFF
            if d > dist[cur]:
                continue
            for nb in neighbors[cur]:
                nd = d + weights[nb]
                if nd < dist[nb]:
                    dist[nb] = nd
                    heappush(pq, (nd << 14) | nb)
        return dist

    def _get_heavy_capturer_field(self) -> list[int] | None:
        sig = (
            self._ally_territory_signature(),
            tuple(p.id for p in self.pois if p.owner != "ENEMY"),
            self._enemy_tile_version,
        )
        if self._ff_heavy_capturers_sig == sig:
            return self._ff_heavy_capturers
        interval = 1.5 if self.width >= 70 else 0.8
        if self._ff_heavy_capturers is not None and (self._last_now - self._ff_heavy_capturers_built_at) < interval:
            return self._ff_heavy_capturers
        if self._insane_heavy_rebuilt_this_tick:
            return self._ff_heavy_capturers if self._ff_heavy_capturers is not None else self._ff_non_enemy_pois
        self._insane_heavy_rebuilt_this_tick = True
        self._ff_heavy_capturers_built_at = self._last_now
        self._ff_heavy_capturers_sig = sig
        self._ff_heavy_capturers = self._build_heavy_capturer_dijkstra()
        return self._ff_heavy_capturers

    def _get_poi_bfs_field(self, poi: POIState) -> list[int]:
        cached = self._ff_poi_cache.get(poi.id)
        if cached is None:
            cached = self._multi_bfs([poi.y * self.width + poi.x])
            self._ff_poi_cache[poi.id] = cached
        return cached

    def _get_poi_static_field(self, poi_id: int) -> list[int] | None:
        poi = self._poi_by_id.get(poi_id)
        if poi is None:
            return None
        return self._get_poi_bfs_field(poi)

    def _get_split_capturer_field(self, unit: AIUnit) -> list[int] | None:
        target_poi = self._poi_by_id.get(unit.target_poi_id) if unit.target_poi_id is not None else None
        if target_poi is None or target_poi.owner == "ENEMY":
            non_enemy = [p for p in self.pois if p.owner != "ENEMY"]
            if len(non_enemy) >= 2:
                chosen = non_enemy[self._insane_cap_rr % len(non_enemy)]
                self._insane_cap_rr += 1
                unit.target_poi_id = chosen.id
                return self._get_poi_bfs_field(chosen)
            unit.target_poi_id = None
            return self._ff_non_enemy_pois
        return self._get_poi_bfs_field(target_poi)

    def _should_grab_nearby_poi(self, unit: AIUnit) -> bool:
        """O(1) check: grab any nearby undefended Ally/Neutral flag within <=4 wall-aware steps (<=5 for Center HQ)."""
        ff = self._ff_non_enemy_pois
        if ff is None:
            return False
        n = self.width
        cur = unit.y * n + unit.x
        d_flag = ff[cur]
        if d_flag <= 0 or d_flag > 5:
            return False
        neighbors = self._neighbors
        ally_tiles = self.ally_tiles
        blue_steps = 0
        rem = d_flag
        while rem > 0:
            next_idx = -1
            for nb in neighbors[cur]:
                if ff[nb] == rem - 1:
                    ny, nx = divmod(nb, n)
                    if (nx, ny) not in ally_tiles:
                        next_idx = nb
                        break
                    if next_idx == -1:
                        next_idx = nb
            if next_idx == -1:
                return False
            ny, nx = divmod(next_idx, n)
            if (nx, ny) in ally_tiles:
                blue_steps += 1
                if blue_steps >= unit.level:
                    return False
            cur = next_idx
            rem -= 1
        ty, tx = divmod(cur, n)
        poi = self._poi_by_core.get((tx, ty))
        if poi is None or poi.owner == "ENEMY":
            return False
        if d_flag > (5 if poi.is_center else 4) or blue_steps >= unit.level:
            return False
        # Preserve blue-tile avoidance for Heavy (L3-L5) & Flanker Capturers outside the POI zone
        if (
            blue_steps > 0
            and unit.role == "CAPTURER"
            and (unit.level >= 3 or unit.flanker)
            and (unit.x, unit.y) not in self._poi_by_tile
        ):
            return False
        return True

    def _rebuild_laser_danger_tiles(self) -> None:
        danger: set[int] = set()
        n = self.width
        walls = self.walls
        opp_bits = {
            protocol.WALL_UP: protocol.WALL_DOWN,
            protocol.WALL_DOWN: protocol.WALL_UP,
            protocol.WALL_LEFT: protocol.WALL_RIGHT,
            protocol.WALL_RIGHT: protocol.WALL_LEFT,
        }
        for p in self.players:
            if p.knocked_out:
                continue
            delta = protocol.DIRECTIONS.get(p.aim_dir)
            wall_bit = protocol.DIR_WALL_BITS.get(p.aim_dir)
            if delta is None or wall_bit is None:
                continue
            opp_wall_bit = opp_bits[wall_bit]
            dx, dy = delta
            cx, cy = p.x, p.y
            for _ in range(8):
                if walls[cy][cx] & wall_bit:
                    break
                nx, ny = cx + dx, cy + dy
                if not (0 <= nx < n and 0 <= ny < n):
                    break
                if walls[ny][nx] & opp_wall_bit:
                    break
                cx, cy = nx, ny
                danger.add(cy * n + cx)
        self._laser_danger_tiles = danger

    def _same_team_occupancy(self, idx: int, team: str) -> int:
        by_pos = self._units_by_pos
        if by_pos is None:
            return 0
        ny, nx = divmod(idx, self.width)
        bucket = by_pos.get((nx, ny))
        if not bucket:
            return 0
        dead = self._dead_uids
        return sum(1 for u in bucket if u.team == team and u.uid not in dead)

    def _is_green_cover_idx(self, idx: int) -> bool:
        ny, nx = divmod(idx, self.width)
        return self._is_enemy_network_tile((nx, ny))

    def _spawn_insane_tactical_stray_batch(
        self,
        to_spawn: int,
        frontline: list[tuple[int, int]],
        events: list[dict[str, Any]],
    ) -> int:
        """Dynamic 100% CAPTURER tactical stray batch (Weak-Point Strikers + Quiet-Zone Multi-Front / Chokepoint Cutters)."""
        n = self.width
        non_enemy_pois = [p for p in self.pois if p.owner != "ENEMY"]
        scored_pois = [(poi, self._poi_ally_resistance(poi)) for poi in non_enemy_pois]
        weak_poi_count = sum(1 for _, res in scored_pois if res <= 4)

        living_players = [p for p in self.players if not p.knocked_out]
        enemy_tiles = self.enemy_tiles

        # Prebuild player-proximity exclusion sets in O(P) local box sweeps (only tracking tiles in enemy_tiles)
        blocked_10: set[tuple[int, int]] = set()
        blocked_8: set[tuple[int, int]] = set()
        blocked_5: set[tuple[int, int]] = set()
        for pl in living_players:
            px0, py0 = pl.x, pl.y
            for by in range(max(0, py0 - 9), min(n, py0 + 10)):
                dy_abs = abs(by - py0)
                for bx in range(max(0, px0 - 9), min(n, px0 + 10)):
                    pos = (bx, by)
                    if pos not in enemy_tiles:
                        continue
                    blocked_10.add(pos)
                    dx_abs = abs(bx - px0)
                    if dy_abs <= 7 and dx_abs <= 7:
                        blocked_8.add(pos)
                        if dy_abs <= 4 and dx_abs <= 4:
                            blocked_5.add(pos)

        # Dynamic 2-squad split: Weak-Point Strikers (0.25 if fortified, 0.45..0.65 when weak POIs exist) vs Pressure/Chokepoints
        if not scored_pois:
            w_weak = 0.0
        elif weak_poi_count == 0:
            w_weak = 0.25
        elif weak_poi_count == 1:
            w_weak = 0.45
        elif weak_poi_count == 2:
            w_weak = 0.55
        else:
            w_weak = 0.65

        weak_count = max(0, min(to_spawn, round(to_spawn * w_weak)))
        pressure_count = to_spawn - weak_count

        spawned_count = 0
        enemy_tiles_sorted: list[tuple[int, int]] | None = None

        # 1. Weak-Point Strikers (CAPTURER, flanker=True): round-robin across 2..4 weakest POIs from quiet nearby green tiles
        if weak_count > 0 and scored_pois:
            ranked_pois = sorted(scored_pois, key=lambda item: (item[1], self.rng.random()))
            k_targets = min(len(ranked_pois), max(2, min(4, weak_poi_count if weak_poi_count >= 2 else len(ranked_pois))))
            target_pois = [poi for poi, _ in ranked_pois[:k_targets]]
            poi_pools: dict[int, list[tuple[int, int]]] = {}
            for poi in target_pois:
                ff = self._get_poi_static_field(poi.id)
                if ff is None:
                    if enemy_tiles_sorted is None:
                        enemy_tiles_sorted = sorted(enemy_tiles)
                    pool = list(enemy_tiles_sorted)
                else:
                    # Single +/-18 local box sweep collecting Tier 1 (>=10 from players) and Tier 2 (>=5 from players)
                    t_quiet: list[tuple[int, int]] = []
                    t_safe: list[tuple[int, int]] = []
                    x0 = max(0, poi.x - 18)
                    x1 = min(n, poi.x + 19)
                    y0 = max(0, poi.y - 18)
                    y1 = min(n, poi.y + 19)
                    for ty in range(y0, y1):
                        row_off = ty * n
                        for tx in range(x0, x1):
                            pos = (tx, ty)
                            if pos in enemy_tiles and 6 <= ff[row_off + tx] <= 18:
                                if pos not in blocked_10:
                                    t_quiet.append(pos)
                                elif pos not in blocked_5:
                                    t_safe.append(pos)
                    if t_quiet:
                        pool = t_quiet
                    elif t_safe:
                        pool = t_safe
                    else:
                        t_mid: list[tuple[int, int]] = []
                        x0 = max(0, poi.x - 28)
                        x1 = min(n, poi.x + 29)
                        y0 = max(0, poi.y - 28)
                        y1 = min(n, poi.y + 29)
                        for ty in range(y0, y1):
                            row_off = ty * n
                            for tx in range(x0, x1):
                                pos = (tx, ty)
                                if pos in enemy_tiles and ff[row_off + tx] <= 28 and pos not in blocked_5:
                                    t_mid.append(pos)
                        if t_mid:
                            pool = t_mid
                        else:
                            if enemy_tiles_sorted is None:
                                enemy_tiles_sorted = sorted(enemy_tiles)
                            by_dist = sorted(enemy_tiles_sorted, key=lambda pos: ff[pos[1] * n + pos[0]])
                            top_n = max(1, (len(by_dist) * 15 + 99) // 100)
                            closest = by_dist[:top_n]
                            safe_closest = [pos for pos in closest if pos not in blocked_5]
                            pool = safe_closest or closest
                self.rng.shuffle(pool)
                poi_pools[poi.id] = pool

            poi_cursors: dict[int, int] = {poi.id: 0 for poi in target_pois}
            for i in range(weak_count):
                if self.finished:
                    break
                poi = target_pois[i % len(target_pois)]
                pool = poi_pools[poi.id]
                cur_i = poi_cursors[poi.id]
                sx, sy = pool[cur_i % len(pool)]
                poi_cursors[poi.id] = cur_i + 1
                unit = self._spawn_unit(
                    team="ENEMY",
                    x=sx,
                    y=sy,
                    level=1,
                    role="CAPTURER",
                    source="stray",
                    flanker=True,
                    target_poi_id=poi.id,
                )
                self._resolve_unit_interactions(unit, events)
                spawned_count += 1

        # 2. Multi-Front Pressure & Chokepoint Cutters (100% CAPTURER)
        if pressure_count > 0:
            quiet_front = [pos for pos in frontline if pos not in blocked_8]
            choke_ff = self._get_chokepoint_field()
            choke_count = 0
            if choke_ff is not None:
                choke_count = max(1, min(pressure_count, round(pressure_count * 0.30)))
                c_quiet: list[tuple[int, int]] = []
                c_safe: list[tuple[int, int]] = []
                for pos in enemy_tiles:
                    if choke_ff[pos[1] * n + pos[0]] <= 14:
                        if pos not in blocked_8:
                            c_quiet.append(pos)
                        elif pos not in blocked_5:
                            c_safe.append(pos)
                choke_pool = c_quiet or c_safe or quiet_front or frontline
                if not choke_pool:
                    if enemy_tiles_sorted is None:
                        enemy_tiles_sorted = sorted(enemy_tiles)
                    choke_pool = list(enemy_tiles_sorted)
                else:
                    choke_pool = list(choke_pool)
                self.rng.shuffle(choke_pool)
                for i in range(choke_count):
                    if self.finished:
                        break
                    sx, sy = choke_pool[i % len(choke_pool)]
                    unit = self._spawn_unit(
                        team="ENEMY",
                        x=sx,
                        y=sy,
                        level=1,
                        role="CAPTURER",
                        source="stray",
                        chokepoint_cutter=True,
                    )
                    self._resolve_unit_interactions(unit, events)
                    spawned_count += 1

            front_count = pressure_count - choke_count
            if front_count > 0:
                q_count = round(front_count * 0.75) if quiet_front else 0
                g_count = front_count - q_count
                front_spots: list[tuple[int, int]] = []
                gen_src = frontline if frontline else (enemy_tiles_sorted or sorted(enemy_tiles))
                if g_count > 0:
                    gen_src = sorted(gen_src, key=_morton_key)
                    if q_count > 0:
                        quiet_sorted = [pos for pos in gen_src if pos not in blocked_8]
                        qlen = len(quiet_sorted)
                        if qlen > 0:
                            q_base = self.rng.randrange(qlen)
                            front_spots.extend(quiet_sorted[(q_base + (i * qlen) // q_count) % qlen] for i in range(q_count))
                        else:
                            g_count = front_count
                    glen = len(gen_src)
                    g_base = self.rng.randrange(glen)
                    front_spots.extend(gen_src[(g_base + (i * glen) // g_count) % glen] for i in range(g_count))
                elif q_count > 0:
                    quiet_front.sort(key=_morton_key)
                    qlen = len(quiet_front)
                    q_base = self.rng.randrange(qlen)
                    front_spots.extend(quiet_front[(q_base + (i * qlen) // q_count) % qlen] for i in range(q_count))
                for sx, sy in front_spots:
                    if self.finished:
                        break
                    unit = self._spawn_unit(team="ENEMY", x=sx, y=sy, level=1, role="CAPTURER", source="stray")
                    self._configure_insane_enemy_spawn(unit, allow_chokepoint=(choke_count == 0))
                    self._resolve_unit_interactions(unit, events)
                    spawned_count += 1

        return spawned_count

    def _step_unit_on_field(
        self,
        unit: AIUnit,
        field: list[int] | None,
        *,
        direct_grab: bool = False,
    ) -> None:
        n = self.width
        cur_idx = unit.y * n + unit.x
        nbs = self._neighbors[cur_idx]
        if not nbs:
            return
        if field is not None and field[cur_idx] < _INF:
            cur_d = field[cur_idx]
            best_d = cur_d
            best_nbs: list[int] = []
            for nb in nbs:
                d = field[nb]
                if d < best_d:
                    best_d = d
                    best_nbs = [nb]
                elif d == best_d:
                    best_nbs.append(nb)

            if self._insane_ai and unit.team == "ENEMY" and not direct_grab and best_nbs and best_d > 0:
                # #3 Anti-clumping + Green-Tile Cover tie-breaking: prefer (same_team_occupancy, 0 if green_cover else 1);
                # if all best_d tiles have >= 2 units, prefer an alternate tile with < 2 units within best_d + 1.
                scored_best = [
                    (nb, self._same_team_occupancy(nb, "ENEMY"), 0 if self._is_green_cover_idx(nb) else 1)
                    for nb in best_nbs
                ]
                min_occ = min(occ for _, occ, _ in scored_best)
                if min_occ >= 2:
                    alt_tol = (
                        2
                        if (unit.role == "CAPTURER" and unit.level >= 3 and not unit.flanker and not unit.chokepoint_cutter)
                        else 1
                    )
                    alt_cands = [
                        (field[nb], occ, 0 if self._is_green_cover_idx(nb) else 1, nb)
                        for nb in nbs
                        if field[nb] <= best_d + alt_tol and (occ := self._same_team_occupancy(nb, "ENEMY")) < 2
                    ]
                    if alt_cands:
                        min_key = min((c[0], c[1], c[2]) for c in alt_cands)
                        pool = [c[3] for c in alt_cands if (c[0], c[1], c[2]) == min_key]
                        chosen = pool[0] if len(pool) == 1 else self.rng.choice(pool)
                    else:
                        min_best_key = min((occ, g) for _, occ, g in scored_best)
                        pool = [nb for nb, occ, g in scored_best if (occ, g) == min_best_key]
                        chosen = pool[0] if len(pool) == 1 else self.rng.choice(pool)
                else:
                    min_best_key = min((occ, g) for _, occ, g in scored_best)
                    pool = [nb for nb, occ, g in scored_best if (occ, g) == min_best_key]
                    chosen = pool[0] if len(pool) == 1 else self.rng.choice(pool)

                # #4 Laser-Line Dodge: Assassins & L3-L5 Attackers sidestep active player laser rays into green cover
                # while avoiding 2-tile oscillation back to prev_idx unless strictly closer.
                if (
                    (unit.is_assassin or (unit.role == "ATTACKER" and unit.level >= 3))
                    and chosen in self._laser_danger_tiles
                ):
                    prev_idx = unit.prev_y * n + unit.prev_x
                    safe_cands = [
                        (
                            field[nb],
                            1 if nb == prev_idx else 0,
                            0 if self._is_green_cover_idx(nb) else 1,
                            self._same_team_occupancy(nb, "ENEMY"),
                            nb,
                        )
                        for nb in nbs
                        if nb not in self._laser_danger_tiles and field[nb] <= cur_d + 1
                    ]
                    if safe_cands:
                        min_key = min((c[0], c[1], c[2], c[3]) for c in safe_cands)
                        safe_pool = [c[4] for c in safe_cands if (c[0], c[1], c[2], c[3]) == min_key]
                        chosen = safe_pool[0] if len(safe_pool) == 1 else self.rng.choice(safe_pool)
            elif direct_grab and best_nbs:
                if len(best_nbs) > 1:
                    ally_tiles = self.ally_tiles
                    non_blue = [nb for nb in best_nbs if (nb % n, nb // n) not in ally_tiles]
                    pool = non_blue or best_nbs
                    chosen = pool[0] if len(pool) == 1 else self.rng.choice(pool)
                else:
                    chosen = best_nbs[0]
            else:
                chosen = best_nbs[0] if len(best_nbs) == 1 else (self.rng.choice(best_nbs) if best_nbs else self.rng.choice(nbs))
        else:
            chosen = self.rng.choice(nbs)
        unit.prev_x, unit.prev_y = unit.x, unit.y
        ny, nx = divmod(chosen, n)
        unit.x, unit.y = nx, ny

    def _check_end_conditions(self) -> None:
        if self.finished:
            return
        if all(p.owner == "ALLY" for p in self.pois):
            self.finished = True
            self.finish_reason = "ALLY_VICTORY"
            self.winner = "ALLY"
            return
        if all(p.owner == "ENEMY" for p in self.pois):
            self.finished = True
            self.finish_reason = "ENEMY_VICTORY"
            self.winner = "ENEMY"
            return
        if self.players and all(p.knocked_out and p.lives <= 0 for p in self.players):
            self.finished = True
            self.finish_reason = "SQUAD_WIPED"
            self.winner = "ENEMY"

    def remove_player(self, player_id: str) -> bool:
        removed = self._players_by_id.pop(player_id, None)
        if removed is None:
            return False
        self.players = [p for p in self.players if p.player_id != player_id]
        self._ff_target_cache.pop(player_id, None)
        self._ff_dirty = True
        if self.players:
            self._check_end_conditions()
        return True

    def _can_step(self, x1: int, y1: int, x2: int, y2: int) -> bool:
        if not (0 <= x2 < self.width and 0 <= y2 < self.height):
            return False
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) + abs(dy) != 1:
            return False
        mask = self.walls[y1][x1]
        if dx == 1:
            return (mask & protocol.WALL_RIGHT) == 0
        if dx == -1:
            return (mask & protocol.WALL_LEFT) == 0
        if dy == 1:
            return (mask & protocol.WALL_DOWN) == 0
        return (mask & protocol.WALL_UP) == 0

    def _bfs_bridge_path(
        self,
        start: tuple[int, int],
        goal: tuple[int, int],
        max_dist: int = 12,
    ) -> list[tuple[int, int]] | None:
        if start == goal:
            return []
        parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
        q: deque[tuple[int, int, int]] = deque([(start[0], start[1], 0)])
        while q:
            cx, cy, d = q.popleft()
            if d >= max_dist:
                continue
            mask = self.walls[cy][cx]
            for dx, dy, bit, opp_bit in _STEP_BITS:
                if mask & bit:
                    continue
                nx, ny = cx + dx, cy + dy
                if (
                    0 <= nx < self.width
                    and 0 <= ny < self.height
                    and not (self.walls[ny][nx] & opp_bit)
                    and (nx, ny) not in parent
                ):
                    parent[(nx, ny)] = (cx, cy)
                    if (nx, ny) == goal:
                        path: list[tuple[int, int]] = []
                        cur: tuple[int, int] | None = goal
                        while cur is not None and cur != start:
                            path.append(cur)
                            cur = parent[cur]
                        path.reverse()
                        return path
                    q.append((nx, ny, d + 1))
        return None

    def _apply_step_effects(self, player: GDPlayerState, nx: int, ny: int) -> list[dict[str, Any]]:
        player.x, player.y = nx, ny
        pos = (nx, ny)
        events: list[dict[str, Any]] = []

        # Supply-line tile painting
        poi = self._poi_by_tile.get(pos)
        if (poi is not None and poi.owner == "ALLY") or pos in self.ally_tiles:
            player.can_paint = True
        elif pos in self.enemy_tiles or poi is not None:
            player.can_paint = False
        elif self._is_adjacent_open_to_ally(pos):
            self._add_ally_tile(pos)
            player.can_paint = True
        else:
            player.can_paint = False

        # Red coin pickup
        cid = self.red_coins.pop(pos, None)
        if cid is not None:
            self.red_coin_spawned_at.pop(cid, None)
            player.red_coins += 1
            events.append({"kind": "RED_COIN_COLLECTED", "player_id": player.player_id, "coin_id": cid, "x": nx, "y": ny})

        # Walking directly into Enemy AI units resolves combat immediately
        for unit in list(self.units):
            if unit.team == "ENEMY" and (unit.x, unit.y) == pos:
                self._resolve_unit_interactions(unit, events)
                if player.knocked_out or self.finished:
                    break

        return events

    def apply_move(
        self,
        player_id: str,
        direction: str,
        now: float | None = None,
        enforce_cooldown: bool = False,
        seq: int | None = None,
    ) -> list[dict[str, Any]]:
        player = self._players_by_id.get(player_id)
        if player is not None and isinstance(seq, int) and not isinstance(seq, bool) and seq > 0:
            if seq <= player.last_move_seq:
                return []
            player.last_move_seq = seq
        if self.finished:
            return []
        self._sync_clock(now)
        if self._countdown_remaining() > 0.0:
            return []

        delta = protocol.DIRECTIONS.get(direction)
        if player is None or delta is None or player.knocked_out:
            return []

        nx = player.x + delta[0]
        ny = player.y + delta[1]
        if not self._can_step(player.x, player.y, nx, ny):
            return []

        if enforce_cooldown:
            if player.last_move_at is not None:
                dt = max(0.0, self._last_now - player.last_move_at)
                player.move_tokens = min(6.0, player.move_tokens + dt * 15.0)
            player.last_move_at = self._last_now
            if player.move_tokens < 1.0:
                return []
            player.move_tokens -= 1.0

        return self._apply_step_effects(player, nx, ny)

    def apply_move_pos(
        self,
        player_id: str,
        x: int,
        y: int,
        seq: int,
        steps: list[list[int]] | None = None,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        player = self._players_by_id.get(player_id)
        if player is None or not isinstance(seq, int) or isinstance(seq, bool) or seq <= 0:
            return []
        if seq <= player.last_move_seq:
            return []
        player.last_move_seq = seq

        if self.finished:
            return []
        self._sync_clock(now)
        if self._countdown_remaining() > 0.0 or player.knocked_out:
            return []
        if (
            not isinstance(x, int) or isinstance(x, bool)
            or not isinstance(y, int) or isinstance(y, bool)
            or not (0 <= x < self.width and 0 <= y < self.height)
        ):
            return []

        raw_steps: list[tuple[int, int]] = []
        if isinstance(steps, (list, tuple)):
            for pair in steps[:16]:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    continue
                if isinstance(pair[0], bool) or isinstance(pair[1], bool):
                    continue
                try:
                    sx, sy = int(pair[0]), int(pair[1])
                except (TypeError, ValueError):
                    continue
                if 0 <= sx < self.width and 0 <= sy < self.height:
                    if not raw_steps or raw_steps[-1] != (sx, sy):
                        raw_steps.append((sx, sy))
        if not raw_steps or raw_steps[-1] != (x, y):
            raw_steps.append((x, y))

        cur = (player.x, player.y)
        for idx in range(len(raw_steps) - 1, -1, -1):
            if raw_steps[idx] == cur:
                raw_steps = raw_steps[idx + 1:]
                break
        if not raw_steps:
            return []

        fx, fy = raw_steps[0]
        if not self._can_step(player.x, player.y, fx, fy):
            manhattan = abs(fx - player.x) + abs(fy - player.y)
            if manhattan <= 1:
                return []
            bridge = self._bfs_bridge_path((player.x, player.y), (fx, fy), max_dist=12)
            if bridge is None:
                return []
            raw_steps = bridge + raw_steps[1:]

        if player.last_move_at is None:
            player.move_tokens = max(player.move_tokens, 16.0)
        else:
            dt = max(0.0, self._last_now - player.last_move_at)
            player.move_tokens = min(16.0, player.move_tokens + dt * 20.0)
        player.last_move_at = self._last_now

        events: list[dict[str, Any]] = []
        for tx, ty in raw_steps:
            if (tx, ty) == (player.x, player.y):
                continue
            if not self._can_step(player.x, player.y, tx, ty):
                break
            if player.move_tokens < 1.0:
                break
            player.move_tokens -= 1.0
            events.extend(self._apply_step_effects(player, tx, ty))
            if self.finished or player.knocked_out:
                break
        return events

    def apply_aim(self, player_id: str, direction: str) -> bool:
        if self.finished or direction not in protocol.DIRECTIONS:
            return False
        player = self._players_by_id.get(player_id)
        if player is None or player.knocked_out or player.aim_dir == direction:
            return False
        player.aim_dir = direction
        return True

    def apply_shoot(
        self,
        player_id: str,
        direction: str | None = None,
        now: float | None = None,
        shooter_x: int | None = None,
        shooter_y: int | None = None,
        target_unit_id: int | None = None,
    ) -> list[dict[str, Any]]:
        if self.finished:
            return []
        self._sync_clock(now)
        if self._countdown_remaining() > 0.0:
            return []
        player = self._players_by_id.get(player_id)
        if player is None or player.knocked_out or player.reload_cd > 0.0:
            return []

        origin_x, origin_y = player.x, player.y
        if (
            isinstance(shooter_x, int)
            and not isinstance(shooter_x, bool)
            and isinstance(shooter_y, int)
            and not isinstance(shooter_y, bool)
            and 0 <= shooter_x < self.width
            and 0 <= shooter_y < self.height
            and (shooter_x, shooter_y) != (player.x, player.y)
        ):
            if self._bfs_bridge_path((player.x, player.y), (shooter_x, shooter_y), max_dist=2) is not None:
                origin_x, origin_y = shooter_x, shooter_y

        if (origin_x, origin_y) in self.enemy_tiles:
            return []

        if direction is not None:
            if direction not in protocol.DIRECTIONS:
                return []
            player.aim_dir = direction

        player.reload_cd = 0.10
        dx, dy = protocol.DIRECTIONS[player.aim_dir]
        wall_bit = protocol.DIR_WALL_BITS[player.aim_dir]
        opp_wall_bit = {
            protocol.WALL_UP: protocol.WALL_DOWN,
            protocol.WALL_DOWN: protocol.WALL_UP,
            protocol.WALL_LEFT: protocol.WALL_RIGHT,
            protocol.WALL_RIGHT: protocol.WALL_LEFT,
        }[wall_bit]
        cx, cy = origin_x, origin_y
        hit_kind: str | None = None
        ray_reached_steps = 0

        # Index enemy units by tile for fast lookup
        enemy_by_pos: dict[tuple[int, int], list[AIUnit]] = {}
        for u in self.units:
            if u.team == "ENEMY":
                enemy_by_pos.setdefault((u.x, u.y), []).append(u)

        for _ in range(8):
            if self.walls[cy][cx] & wall_bit:
                break
            nx, ny = cx + dx, cy + dy
            if not (0 <= nx < self.width and 0 <= ny < self.height):
                break
            if self.walls[ny][nx] & opp_wall_bit:
                break
            cx, cy = nx, ny
            ray_reached_steps += 1
            pos = (cx, cy)

            # Priority 1: Enemy AI unit
            e_list = enemy_by_pos.get(pos)
            if e_list:
                target = e_list[0]
                target.level -= 1
                if target.level <= 0 and target in self.units:
                    self.units.remove(target)
                    player.kills += 1
                    player.yellow_coins += 5.0
                hit_kind = "enemy_unit"
                break

            # Priority 2: Enemy POI core tile (HP floor = 40.0 -> 2.0s standing reclaim)
            poi = self._poi_by_core.get(pos)
            if poi is not None and poi.owner == "ENEMY":
                if poi.hp > 40.0:
                    poi.hp = max(40.0, poi.hp - 15.0)
                hit_kind = "enemy_poi"
                break

            # Priority 3: Enemy infected tile (destroys + Enemy supply cut-off BFS)
            if pos in self.enemy_tiles:
                self._destroy_enemy_tile(pos)
                player.tiles_cleansed += 1
                player.yellow_coins += 1.0
                hit_kind = "enemy_tile"
                break

        # Favor-the-Shooter assist: strictly straight-line along the exact cardinal laser ray (perp == 0, no diagonal/off-axis hits).
        if (
            hit_kind is None
            and isinstance(target_unit_id, int)
            and not isinstance(target_unit_id, bool)
            and target_unit_id >= 0
        ):
            target = next((u for u in self.units if u.team == "ENEMY" and u.uid == target_unit_id), None)
            if target is not None:
                rx = target.x - origin_x
                ry = target.y - origin_y
                along = rx * dx + ry * dy
                perp = abs(rx * dy - ry * dx)
                if perp == 0 and 0 <= along <= ray_reached_steps:
                    target.level -= 1
                    if target.level <= 0 and target in self.units:
                        self.units.remove(target)
                        player.kills += 1
                        player.yellow_coins += 5.0
                    hit_kind = "enemy_unit"
                    cx, cy = target.x, target.y

        return [
            {
                "kind": "LASER_FIRED",
                "player_id": player.player_id,
                "x0": origin_x,
                "y0": origin_y,
                "x1": cx,
                "y1": cy,
                "hit": hit_kind,
            }
        ]

    def apply_use_medkit(self, player_id: str, now: float | None = None) -> list[dict[str, Any]]:
        if self.finished:
            return []
        self._sync_clock(now)
        if self._countdown_remaining() > 0.0:
            return []
        player = self._players_by_id.get(player_id)
        if (
            player is None
            or player.knocked_out
            or player.medkit_cd > 0.0
            or player.yellow_coins < _MEDKIT_YELLOW_COST
            or player.red_coins < 1
        ):
            return []
        ally_pois = [p for p in self.pois if p.owner == "ALLY"]
        if not ally_pois:
            return []

        nearest = min(ally_pois, key=lambda p: (abs(p.x - player.x) + abs(p.y - player.y), p.id))
        player.yellow_coins -= _MEDKIT_YELLOW_COST
        player.red_coins -= 1
        player.medkit_cd = 30.0
        self.heal_bubbles.append(
            HealBubble(x=nearest.x, y=nearest.y, radius=2, remaining_sec=10.0, heal_per_sec=22.5, created_at=self._last_now)
        )
        return [{"kind": "MEDKIT_USED", "player_id": player.player_id, "x": nearest.x, "y": nearest.y, "poi_id": nearest.id}]

    def apply_buy_ally_unit(self, player_id: str, now: float | None = None) -> list[dict[str, Any]]:
        if self.finished:
            return []
        self._sync_clock(now)
        if self._countdown_remaining() > 0.0:
            return []
        player = self._players_by_id.get(player_id)
        if (
            player is None
            or player.knocked_out
            or player.ally_buy_cd > 0.0
            or player.yellow_coins < _ALLY_REINFORCE_YELLOW_COST
        ):
            return []

        blue_tiles: set[tuple[int, int]] = set(self.ally_tiles)
        for poi in self.pois:
            if poi.owner == "ALLY":
                blue_tiles.update(poi.zone_tiles())
        if not blue_tiles:
            return []

        bought_cap = max(30, 6 * max(1, len(self.players)))
        bought_count = sum(1 for u in self.units if u.team == "ALLY" and u.source == "bought")
        remaining_bought = max(0, bought_cap - bought_count)
        if remaining_bought <= 0:
            return []
        spawn_count = min(6, remaining_bought)

        ordered_blue = sorted(
            blue_tiles,
            key=lambda pos: (abs(pos[0] - player.x) + abs(pos[1] - player.y), pos[0], pos[1]),
        )
        spawn_spots = [ordered_blue[i % len(ordered_blue)] for i in range(spawn_count)]

        player.yellow_coins -= _ALLY_REINFORCE_YELLOW_COST
        player.ally_buy_cd = 10.0
        events: list[dict[str, Any]] = [
            {
                "kind": "ALLY_BOUGHT",
                "player_id": player.player_id,
                "count": spawn_count,
                "x": ordered_blue[0][0],
                "y": ordered_blue[0][1],
            }
        ]
        for sx, sy in spawn_spots:
            unit = self._spawn_unit(team="ALLY", x=sx, y=sy, level=1, role="ALLY", source="bought")
            self._resolve_unit_interactions(unit, events)
        self._check_end_conditions()
        return events

    def apply_revive(self, player_id: str, now: float | None = None) -> list[dict[str, Any]]:
        if self.finished:
            return []
        self._sync_clock(now)
        player = self._players_by_id.get(player_id)
        if player is None or not player.knocked_out or player.lives <= 0:
            return []

        ally_pois = [p for p in self.pois if p.owner == "ALLY"]
        if ally_pois:
            dest = min(ally_pois, key=lambda p: (abs(p.x - player.x) + abs(p.y - player.y), p.id))
            player.x, player.y = dest.x, dest.y
        else:
            player.x, player.y = player.home_x, player.home_y

        player.lives -= 1
        player.knocked_out = False
        player.revive_progress = 0.0
        player.hp = player.max_hp
        player.can_paint = self._is_ally_territory((player.x, player.y))
        self._ff_dirty = True
        return [{"kind": "PLAYER_REVIVED", "player_id": player.player_id, "mode": "life"}]

    def tick(self, now: float | None = None, *, max_dt: float | None = None) -> list[dict[str, Any]]:
        t_perf = time.perf_counter()
        try:
            return self._tick_impl(now, max_dt=max_dt)
        finally:
            self._last_tick_ms = (time.perf_counter() - t_perf) * 1000.0

    def _tick_impl(self, now: float | None = None, *, max_dt: float | None = None) -> list[dict[str, Any]]:
        if self.finished:
            return []
        cur = self._sync_clock(now)
        if self._countdown_remaining() > 0.0:
            self._last_sim_now = cur
            return []
        prev_sim = max(self._last_sim_now, self.play_start_time)
        raw_dt = max(0.0, cur - prev_sim)
        if max_dt is not None:
            dt = min(max(0.0, float(max_dt)), raw_dt)
        elif now is None:
            dt = min(_MAX_TICK_DT, raw_dt)
        else:
            dt = raw_dt
        self._last_sim_now = cur

        self._in_tick = True
        try:
            return self._tick_body(cur, prev_sim, dt)
        finally:
            self._in_tick = False
            self._flush_pending_prunes()

    def _tick_body(self, cur: float, prev_sim: float, dt: float) -> list[dict[str, Any]]:
        self._flanker_rebuilds_this_tick = 0
        self._insane_heavy_rebuilt_this_tick = False
        events: list[dict[str, Any]] = []
        if not self._initial_units_spawned:
            self._spawn_initial_units(events)
            if self.finished:
                return events

        if dt <= 0.0:
            self._check_end_conditions()
            return events

        ally_poi_count = sum(1 for p in self.pois if p.owner == "ALLY")
        enemy_poi_count = sum(1 for p in self.pois if p.owner == "ENEMY")

        # 1. Player cooldowns, split passive yellow coin pool (center POI = 2/s, other Ally POIs = 1/s), enemy-tile DoT
        yellow_pool_rate = sum(2.0 if poi.is_center else 1.0 for poi in self.pois if poi.owner == "ALLY")
        per_player_yellow_rate = yellow_pool_rate / max(1, len(self.players))
        for p in self.players:
            if p.reload_cd > 0.0:
                p.reload_cd = max(0.0, p.reload_cd - dt)
            if p.medkit_cd > 0.0:
                p.medkit_cd = max(0.0, p.medkit_cd - dt)
            if p.ally_buy_cd > 0.0:
                p.ally_buy_cd = max(0.0, p.ally_buy_cd - dt)
            if not p.knocked_out:
                p.yellow_coins += per_player_yellow_rate * dt
                if (p.x, p.y) in self.enemy_tiles:
                    self._damage_player(p, 20.0 * dt, events)

        if self.finished:
            return events

        active_bubbles: list[HealBubble] = []
        for b in self.heal_bubbles:
            bubble_dt = max(0.0, cur - max(prev_sim, b.created_at))
            eff_dt = min(bubble_dt, b.remaining_sec)
            if eff_dt > 0.0:
                for p in self.players:
                    if not p.knocked_out and max(abs(p.x - b.x), abs(p.y - b.y)) <= b.radius:
                        p.hp = min(p.max_hp, p.hp + b.heal_per_sec * eff_dt)
            b.remaining_sec -= bubble_dt
            if b.remaining_sec > 1e-6:
                active_bubbles.append(b)
        self.heal_bubbles = active_bubbles

        # 1b. 3.0-second teammate stand-on revive (free of life cost; resets if no living teammate stands on the tile)
        for p in self.players:
            if not p.knocked_out:
                p.revive_progress = 0.0
                continue
            rescuers = [
                mate
                for mate in self.players
                if mate.player_id != p.player_id and not mate.knocked_out and (mate.x, mate.y) == (p.x, p.y)
            ]
            if rescuers:
                p.revive_progress = min(_TEAMMATE_REVIVE_SEC, p.revive_progress + dt)
                if p.revive_progress >= _TEAMMATE_REVIVE_SEC - 1e-9:
                    p.knocked_out = False
                    p.hp = p.max_hp
                    p.revive_progress = 0.0
                    p.can_paint = self._is_ally_territory((p.x, p.y))
                    rescuer = rescuers[0]
                    rescuer.revives += 1
                    self._ff_dirty = True
                    events.append(
                        {
                            "kind": "PLAYER_REVIVED",
                            "player_id": p.player_id,
                            "rescuer_id": rescuer.player_id,
                            "x": p.x,
                            "y": p.y,
                            "method": "teammate",
                            "mode": "rescue",
                        }
                    )
            else:
                p.revive_progress = 0.0

        # 2. Standing POI capture & per-POI AI spawn timers
        living_by_poi: dict[int, list[GDPlayerState]] = {}
        for p in self.players:
            if not p.knocked_out:
                poi = self._poi_by_tile.get((p.x, p.y))
                if poi is not None:
                    living_by_poi.setdefault(poi.id, []).append(p)

        ally_unit_count = sum(1 for u in self.units if u.team == "ALLY")
        poi_enemy_count = sum(1 for u in self.units if u.team == "ENEMY" and u.source == "poi")
        stray_enemy_count = sum(1 for u in self.units if u.team == "ENEMY" and u.source == "stray")
        assassin_cap = max(6, 3 * max(1, len(self.players)))
        active_assassins = sum(1 for u in self.units if u.is_assassin)

        for poi in self.pois:
            if poi.assassin_cooldown > 0.0:
                poi.assassin_cooldown = max(0.0, poi.assassin_cooldown - dt)

        for poi in self.pois:
            capturers = [p for p in living_by_poi.get(poi.id, []) if not p.knocked_out]
            if poi.owner == "NEUTRAL":
                if capturers:
                    poi.capturing_team = "ALLY"
                    poi.capture_progress = min(100.0, poi.capture_progress + 20.0 * dt)
                    if poi.capture_progress >= 100.0:
                        self._flip_poi_to_ally(poi, capturers, events)
                        ally_poi_count += 1
                        ally_unit_count = sum(1 for u in self.units if u.team == "ALLY")
                else:
                    poi.capturing_team = None
            elif poi.owner == "ENEMY":
                if capturers:
                    poi.hp = max(0.0, poi.hp - 20.0 * dt)
                    if poi.hp <= 0.0:
                        self._flip_poi_to_neutral(poi, events)
                        enemy_poi_count -= 1
                        continue
                    poi.neutralize_timer += dt
                    if poi.neutralize_timer >= _ASSASSIN_TRIGGER_SEC - 1e-9:
                        poi.neutralize_timer = 0.0
                        other_enemy_pois = [p for p in self.pois if p.owner == "ENEMY" and p.id != poi.id]
                        other_enemy_pois.sort(key=lambda p: ((p.x - poi.x) ** 2 + (p.y - poi.y) ** 2, p.id))
                        cd = _ASSASSIN_COOLDOWN_BY_DIFF[self.difficulty]
                        chance = _ASSASSIN_CHANCE_BY_DIFF[self.difficulty]
                        assassin_speed = 2.0 * (1.50 * _SPEED_MULT_BY_DIFF[self.difficulty] * 1.5)
                        target_pid = capturers[0].player_id
                        for src_poi in other_enemy_pois[:3]:
                            if self.finished or active_assassins >= assassin_cap:
                                break
                            if src_poi.assassin_cooldown > 0.0:
                                continue
                            src_poi.assassin_cooldown = cd
                            if self.rng.random() < chance:
                                unit = self._spawn_unit(
                                    team="ENEMY",
                                    x=src_poi.x,
                                    y=src_poi.y,
                                    level=1,
                                    role="ATTACKER",
                                    source="assassin",
                                    speed=assassin_speed,
                                    is_assassin=True,
                                    target_player_id=target_pid,
                                )
                                active_assassins += 1
                                events.append(
                                    {
                                        "kind": "ASSASSIN_SPAWNED",
                                        "poi_id": src_poi.id,
                                        "target_poi_id": poi.id,
                                        "x": src_poi.x,
                                        "y": src_poi.y,
                                        "target_player_id": target_pid,
                                    }
                                )
                                self._resolve_unit_interactions(unit, events)
                else:
                    poi.neutralize_timer = 0.0
                # Per-POI time-based leveling (L1 -> L5)
                if poi.enemy_level < _MAX_POI_ENEMY_LEVEL:
                    level_steps = _POI_LEVEL_STEPS_BY_DIFF[self.difficulty]
                    poi.level_timer += dt
                    while poi.enemy_level < _MAX_POI_ENEMY_LEVEL:
                        need = level_steps[poi.enemy_level - 1]
                        if poi.level_timer + 1e-9 >= need:
                            poi.level_timer = max(0.0, poi.level_timer - need)
                            poi.enemy_level += 1
                        else:
                            break
                    if poi.enemy_level >= _MAX_POI_ENEMY_LEVEL:
                        poi.level_timer = 0.0
            elif poi.owner == "ALLY":
                if poi.capture_spawn_delay > 0.0:
                    poi.capture_spawn_delay = max(0.0, poi.capture_spawn_delay - dt)
                    if poi.capture_spawn_delay <= 1e-9:
                        poi.capture_spawn_delay = 0.0
                        poi.spawn_timer = 0.0
                        if ally_unit_count < 5 * max(1, ally_poi_count):
                            unit = self._spawn_unit(team="ALLY", x=poi.x, y=poi.y, level=1, role="ALLY", source="poi")
                            self._resolve_unit_interactions(unit, events)
                            ally_unit_count += 1
                else:
                    ally_interval = self._ally_spawn_interval(ally_poi_count)
                    poi.spawn_timer += dt
                    if poi.spawn_timer >= ally_interval:
                        poi.spawn_timer = max(0.0, min(dt, poi.spawn_timer - ally_interval))
                        if ally_unit_count < 5 * max(1, ally_poi_count):
                            unit = self._spawn_unit(team="ALLY", x=poi.x, y=poi.y, level=1, role="ALLY", source="poi")
                            self._resolve_unit_interactions(unit, events)
                            ally_unit_count += 1

        if self.finished:
            return events

        # 2b. Global dynamic Enemy respawn timer (scales exponentially from 6+ POIs down to 1 POI)
        enemy_pois = [p for p in self.pois if p.owner == "ENEMY"]
        if len(enemy_pois) != self._last_enemy_poi_count:
            self._clamp_enemy_spawn_timer(len(enemy_pois))
        if enemy_pois:
            self._enemy_spawn_timer -= dt
            if self._enemy_spawn_timer <= 0.0:
                self._enemy_spawn_timer = self._roll_enemy_spawn_interval(len(enemy_pois))
                if poi_enemy_count < _ENEMY_POI_UNIT_CAP_PER_POI * len(enemy_pois):
                    chosen_poi = self.rng.choice(enemy_pois)
                    role = "ATTACKER" if self.rng.random() < self.attacker_probability() else "CAPTURER"
                    unit = self._spawn_unit(
                        team="ENEMY",
                        x=chosen_poi.x,
                        y=chosen_poi.y,
                        level=chosen_poi.enemy_level,
                        role=role,
                        source="poi",
                    )
                    self._configure_insane_enemy_spawn(unit)
                    self._resolve_unit_interactions(unit, events)
                    poi_enemy_count += 1

        if self.finished:
            return events

        # Flush POI-flip tile prunes before Phase 3 pulses / Phase 4 stray spawns
        self._flush_pending_prunes()

        # 3. Per-POI neoplasm pulses: advance constant-speed step progress (with mid-path fallback infection), then launch new pulses
        speed_tps = self._neoplasm_pulse_speed()
        remaining_pulses: list[NeoplasmPulse] = []
        for pl in self.pulses:
            last_idx = len(pl.path) - 1
            at_end = cur >= pl.start_at + pl.duration
            cur_idx = last_idx if at_end else min(last_idx, int(max(0.0, cur - pl.start_at) * speed_tps))
            finished_pulse = False
            for k in range(pl.checked_idx + 1, cur_idx + 1):
                tile_k = pl.path[k]
                if self._is_enemy_network_tile(tile_k):
                    continue
                if (
                    self._is_enemy_network_tile(pl.path[k - 1])
                    and tile_k not in self.ally_tiles
                    and tile_k not in self._poi_by_tile
                ):
                    self._add_enemy_tile(tile_k)
                    self._ff_dirty = True
                finished_pulse = True
                break
            pl.checked_idx = cur_idx
            if not finished_pulse and not at_end:
                remaining_pulses.append(pl)
        self.pulses = remaining_pulses

        pulse_cap = self._neoplasm_pulse_cap()
        pulse_cd = self._neoplasm_pulse_cooldown()
        active_by_poi: dict[int, int] = {}
        for pl in self.pulses:
            active_by_poi[pl.poi_id] = active_by_poi.get(pl.poi_id, 0) + 1

        launched_this_tick = 0
        enemy_pulse_pois = [p for p in self.pois if p.owner == "ENEMY"]
        for poi in enemy_pulse_pois:
            if poi.pulse_cooldown > 0.0:
                poi.pulse_cooldown = max(0.0, poi.pulse_cooldown - dt)
        if enemy_pulse_pois:
            start_rr = self._pulse_rr_offset % len(enemy_pulse_pois)
            ordered_pulse_pois = enemy_pulse_pois[start_rr:] + enemy_pulse_pois[:start_rr]
            self._pulse_rr_offset = (start_rr + 1) % len(enemy_pulse_pois)
            for poi in ordered_pulse_pois:
                if launched_this_tick >= _MAX_NEW_PULSES_PER_TICK or len(self.pulses) >= _MAX_GLOBAL_ACTIVE_PULSES:
                    break
                active_for_poi = active_by_poi.get(poi.id, 0)
                if active_for_poi < pulse_cap and poi.pulse_cooldown <= 0.0:
                    if self._launch_neoplasm_pulse(poi, cur):
                        active_by_poi[poi.id] = active_for_poi + 1
                        launched_this_tick += 1
                    poi.pulse_cooldown = pulse_cd

        # 4. Stray infected-tile batch spawn (Level 1 CAPTURER only, Ally-POI & player scaled, 50% stratified frontline / 50% random, every 45..60s)
        self._stray_spawn_timer -= dt
        if self._stray_spawn_timer <= 0.0:
            self._stray_spawn_timer = self.rng.uniform(45.0, 60.0)
            stray_cap = self._stray_unit_cap()
            if self.enemy_tiles and stray_enemy_count < stray_cap:
                min_b, max_b = self._stray_batch_bounds()
                cur_ally_pois = sum(1 for p in self.pois if p.owner == "ALLY")
                frac = min(1.0, cur_ally_pois / max(1, len(self.pois) - 1))
                batch = max(min_b, min(max_b, round(min_b + (max_b - min_b) * frac)))
                to_spawn = min(batch, stray_cap - stray_enemy_count)

                n = self.width
                neighbors = self._neighbors
                frontline: list[tuple[int, int]] = []
                for pos in self.enemy_tiles:
                    idx = pos[1] * n + pos[0]
                    for nb_idx in neighbors[idx]:
                        ny, nx = divmod(nb_idx, n)
                        if not self._is_enemy_network_tile((nx, ny)):
                            frontline.append(pos)
                            break

                if self._insane_ai:
                    spawned_count = self._spawn_insane_tactical_stray_batch(to_spawn, frontline, events)
                    stray_enemy_count += spawned_count
                else:
                    front_count = (to_spawn // 2 + (1 if (to_spawn % 2 == 1 and self.rng.random() < 0.5) else 0)) if frontline else 0
                    front_spots: list[tuple[int, int]] = []
                    if front_count > 0:
                        frontline.sort(key=_morton_key)
                        flen = len(frontline)
                        base_idx = self.rng.randrange(flen)
                        front_spots = [
                            frontline[(base_idx + (i * flen) // front_count) % flen]
                            for i in range(front_count)
                        ]

                    rand_count = to_spawn - len(front_spots)
                    all_enemy_tiles = sorted(self.enemy_tiles)
                    if rand_count <= 0:
                        rand_spots: list[tuple[int, int]] = []
                    elif len(all_enemy_tiles) >= rand_count:
                        rand_spots = self.rng.sample(all_enemy_tiles, rand_count)
                    else:
                        rand_spots = [self.rng.choice(all_enemy_tiles) for _ in range(rand_count)]

                    spawned_count = 0
                    for sx, sy in front_spots:
                        if self.finished:
                            break
                        unit = self._spawn_unit(team="ENEMY", x=sx, y=sy, level=1, role="CAPTURER", source="stray")
                        self._resolve_unit_interactions(unit, events)
                        stray_enemy_count += 1
                        spawned_count += 1
                    for sx, sy in rand_spots:
                        if self.finished:
                            break
                        unit = self._spawn_unit(
                            team="ENEMY",
                            x=sx,
                            y=sy,
                            level=1,
                            role="CAPTURER",
                            source="stray",
                            flanker=True,
                            target_poi_id=self._pick_flanker_target_poi_id(),
                        )
                        self._resolve_unit_interactions(unit, events)
                        stray_enemy_count += 1
                        spawned_count += 1
                if spawned_count > 0:
                    self._last_stray_batch_count = spawned_count
                    events.append({"kind": "STRAY_BATCH_SPAWN", "count": spawned_count})

        # 5. Red coin despawn (60s + 3s blink = 63s lifetime), 5s delayed respawn on timeout, & periodic spawns (240s / cap)
        red_coin_cap = self._red_coin_cap()
        remaining_respawns: list[float] = []
        for rem in self._red_coin_respawn_timers:
            rem -= dt
            if rem <= 1e-9:
                if len(self.red_coins) < red_coin_cap:
                    self._spawn_red_coin()
            else:
                remaining_respawns.append(rem)
        self._red_coin_respawn_timers = remaining_respawns

        expired_coin_positions = [
            pos
            for pos, cid in self.red_coins.items()
            if cid in self.red_coin_spawned_at and (cur - self.red_coin_spawned_at[cid]) >= _RED_COIN_DESPAWN_SEC
        ]
        for pos in expired_coin_positions:
            cid = self.red_coins.pop(pos, None)
            if cid is not None:
                self.red_coin_spawned_at.pop(cid, None)
                self._red_coin_respawn_timers.append(_RED_COIN_RESPAWN_DELAY_SEC)

        red_coin_interval = self._red_coin_spawn_interval()
        self._red_coin_timer += dt
        if self._red_coin_timer >= red_coin_interval:
            self._red_coin_timer = max(0.0, self._red_coin_timer - red_coin_interval)
            if len(self.red_coins) < red_coin_cap:
                self._spawn_red_coin()

        # 6. Refresh multi-source BFS flow fields & step active AI units in O(1) each with spatial indexing
        if self._insane_ai:
            self._rebuild_laser_danger_tiles()
        if self.units:
            self._refresh_flow_fields(dt)
            by_pos: dict[tuple[int, int], list[AIUnit]] = {}
            for u in self.units:
                by_pos.setdefault((u.x, u.y), []).append(u)
            self._units_by_pos = by_pos
            self._dead_uids.clear()
            try:
                for unit in self.units:
                    if unit.uid in self._dead_uids or self.finished:
                        continue
                    unit.move_accum += dt * unit.speed
                    while unit.move_accum >= 1.0 and unit.uid not in self._dead_uids and not self.finished:
                        unit.move_accum -= 1.0
                        old_pos = (unit.x, unit.y)
                        if unit.team == "ALLY":
                            self._step_unit_on_field(unit, self._ff_ally_targets)
                        elif unit.is_assassin:
                            self._step_unit_on_field(unit, self._get_assassin_field(unit))
                        elif self._insane_ai and unit.team == "ENEMY" and self._should_grab_nearby_poi(unit):
                            self._step_unit_on_field(unit, self._ff_non_enemy_pois, direct_grab=True)
                        elif unit.role == "CAPTURER" and unit.flanker:
                            self._step_unit_on_field(unit, self._get_flanker_field(unit))
                        elif self._insane_ai and unit.team == "ENEMY":
                            if unit.role == "ATTACKER":
                                field = (
                                    self._get_assassin_field(unit)
                                    if unit.target_player_id is not None
                                    else (self._ff_living_players if self._ff_living_players is not None else self._ff_non_enemy_pois)
                                )
                            elif unit.level >= 3:
                                field = self._get_heavy_capturer_field() or self._ff_non_enemy_pois
                            elif unit.chokepoint_cutter:
                                field = self._get_chokepoint_field() or self._get_split_capturer_field(unit)
                            else:
                                field = self._get_split_capturer_field(unit)
                            self._step_unit_on_field(unit, field)
                        else:
                            if unit.role == "ATTACKER":
                                field = self._ff_living_players if self._ff_living_players is not None else self._ff_non_enemy_pois
                            else:
                                field = self._ff_non_enemy_pois
                            self._step_unit_on_field(unit, field)
                        new_pos = (unit.x, unit.y)
                        if new_pos != old_pos:
                            self._index_move_unit(unit, old_pos, new_pos)
                        self._resolve_unit_interactions(unit, events)
            finally:
                if self._dead_uids:
                    dead = self._dead_uids
                    self.units = [u for u in self.units if u.uid not in dead]
                self._dead_uids.clear()
                self._units_by_pos = None

        self._flush_pending_prunes()
        self._check_end_conditions()
        return events

    def get_dev_stats_payload(self) -> dict[str, Any]:
        atk_pct = int(round(self.attacker_probability() * 100))
        enemy_poi_levels = [p.enemy_level for p in self.pois if p.owner == "ENEMY"]
        enemy_poi_count = len(enemy_poi_levels)
        ally_poi_count = sum(1 for p in self.pois if p.owner == "ALLY")
        pulse_cap = self._neoplasm_pulse_cap()
        pulse_cd = self._neoplasm_pulse_cooldown()
        enemy_next_spawn = round(max(0.0, self._enemy_spawn_timer), 1) if enemy_poi_count > 0 else None
        ally_interval = self._ally_spawn_interval(ally_poi_count) if ally_poi_count > 0 else 0.0
        ally_next_spawn = (
            round(
                min(
                    p.capture_spawn_delay if p.capture_spawn_delay > 0.0 else max(0.0, ally_interval - p.spawn_timer)
                    for p in self.pois
                    if p.owner == "ALLY"
                ),
                1,
            )
            if ally_poi_count > 0
            else None
        )
        return {
            "atk_pct": atk_pct,
            "cap_pct": 100 - atk_pct,
            "enemy_level": max(enemy_poi_levels, default=0),
            "enemy_level_min": min(enemy_poi_levels, default=0),
            "enemy_poi_levels": enemy_poi_levels,
            "max_enemy_level": _MAX_POI_ENEMY_LEVEL,
            "unique_enemy_pois": enemy_poi_count,
            "last_stray_batch": self._last_stray_batch_count,
            "next_stray_sec": round(max(0.0, self._stray_spawn_timer), 1),
            "enemy_poi_units": sum(1 for u in self.units if u.team == "ENEMY" and u.source == "poi"),
            "enemy_poi_cap": _ENEMY_POI_UNIT_CAP_PER_POI * enemy_poi_count,
            "stray_units": sum(1 for u in self.units if u.team == "ENEMY" and u.source == "stray"),
            "stray_cap": self._stray_unit_cap(),
            "ally_units": sum(1 for u in self.units if u.team == "ALLY"),
            "ally_poi_cap": 5 * ally_poi_count,
            "ally_buy_cap": 0,
            "pulse_cap": int(pulse_cap),
            "pulse_cd": float(pulse_cd),
            "pulse_rate": round(1.0 / pulse_cd, 2),
            "pulse_speed": float(protocol.GD_PULSE_SPEED_BY_DIFF[self.difficulty]),
            "active_pulses": len(self.pulses),
            "enemy_next_spawn": enemy_next_spawn,
            "ally_next_spawn": ally_next_spawn,
            "next_enemy_poi_spawn": enemy_next_spawn if enemy_next_spawn is not None else 0.0,
            "next_ally_poi_spawn": ally_next_spawn if ally_next_spawn is not None else 0.0,
            "enemy_tile_pct": round(100.0 * len(self.enemy_tiles) / max(1, self.total_floor_tiles), 1),
            "ally_tile_pct": round(100.0 * len(self.ally_tiles) / max(1, self.total_floor_tiles), 1),
            "yellow_pool_rate": round(sum(2.0 if p.is_center else 1.0 for p in self.pois if p.owner == "ALLY"), 1),
            "next_red_coin_sec": round(max(0.0, self._red_coin_spawn_interval() - self._red_coin_timer), 1),
            "tick_ms": round(self._last_tick_ms, 2),
            "maze_kind": self.maze_kind,
        }

    def get_initial_payload(self) -> dict[str, Any]:
        return {
            "type": "GAME_START",
            "gamemode": self.gamemode,
            "grid_size": self.width,
            "walls": self.walls,
            "start_tile": None,
            "exit_tile": None,
            "duration_sec": 0,
            "countdown_sec": round(self._countdown_remaining(), 2),
            "initial_painted": [],
            "gd_init": {
                "difficulty": self.difficulty,
                "pois": [poi.to_dict() for poi in self.pois],
                "ally_tiles": [[x, y] for x, y in sorted(self.ally_tiles)],
                "enemy_tiles": [[x, y] for x, y in sorted(self.enemy_tiles)],
                "max_enemy_level": self.max_enemy_level,
            },
            "state": self.get_state_payload(clear_deltas=True, full_pulses=True),
        }

    def get_state_payload(
        self,
        events: list[dict[str, Any]] | None = None,
        clear_deltas: bool = True,
        full_pulses: bool = False,
    ) -> dict[str, Any]:
        ally_added = [[x, y] for x, y in sorted(self._delta_ally_added)]
        enemy_added = [[x, y] for x, y in sorted(self._delta_enemy_added)]
        ally_removed_pts = sorted(self._delta_ally_removed)[:_MAX_REMOVED_DELTA_PER_PAYLOAD]
        enemy_removed_pts = sorted(self._delta_enemy_removed)[:_MAX_REMOVED_DELTA_PER_PAYLOAD]
        ally_removed = [[x, y] for x, y in ally_removed_pts]
        enemy_removed = [[x, y] for x, y in enemy_removed_pts]
        if clear_deltas:
            self._delta_ally_added.clear()
            self._delta_enemy_added.clear()
            if ally_removed_pts:
                self._delta_ally_removed.difference_update(ally_removed_pts)
            if enemy_removed_pts:
                self._delta_enemy_removed.difference_update(enemy_removed_pts)

        active_pulse_ids: set[int] = set()
        serialized_pulses: list[list[Any]] = []
        for pl in self.pulses:
            active_pulse_ids.add(pl.pid)
            prog = round(max(0.0, min(1.0, (self._last_now - pl.start_at) / pl.duration)), 3)
            if full_pulses or pl.pid not in self._sent_pulse_ids:
                serialized_pulses.append([pl.pid, prog, pl.flat_path])
            else:
                serialized_pulses.append([pl.pid, prog])
        if clear_deltas:
            self._sent_pulse_ids = active_pulse_ids

        return {
            "type": "STATE_UPDATE",
            "remaining_sec": 0.0,
            "countdown_sec": round(self._countdown_remaining(), 2),
            "elapsed_ms": self._elapsed_ms(),
            "players": [
                {
                    "player_id": p.player_id,
                    "username": p.username,
                    "slot": p.slot,
                    "x": p.x,
                    "y": p.y,
                    "score": p.kills * 10 + p.pois_captured * 25 + p.tiles_cleansed + p.revives * 15,
                    "escaped": False,
                    "escape_ms": None,
                    "hp": round(p.hp, 1),
                    "lives": p.lives,
                    "knocked_out": p.knocked_out,
                    "revive_progress": round(p.revive_progress, 2),
                    "aim_dir": p.aim_dir,
                    "reload_cd": round(p.reload_cd, 2),
                    "yellow_coins": int(p.yellow_coins),
                    "red_coins": p.red_coins,
                    "medkit_cd": round(p.medkit_cd, 1),
                    "ally_buy_cd": round(p.ally_buy_cd, 2),
                    "can_paint": p.can_paint,
                    "kills": p.kills,
                    "tiles_cleansed": p.tiles_cleansed,
                    "pois_captured": p.pois_captured,
                    "revives": p.revives,
                    "last_move_seq": p.last_move_seq,
                }
                for p in self.players
            ],
            "fruits": [],
            "waves_left": 0,
            "unpainted_left": 0,
            "finished": self.finished,
            "finish_reason": self.finish_reason,
            "events": list(events or []),
            "gd": {
                "pois": [poi.to_dict() for poi in self.pois],
                "ally_added": ally_added,
                "ally_removed": ally_removed,
                "enemy_added": enemy_added,
                "enemy_removed": enemy_removed,
                "units": [
                    [
                        u.uid,
                        0 if u.team == "ALLY" else 1,
                        u.level,
                        u.x,
                        u.y,
                        u.prev_x,
                        u.prev_y,
                        round(u.speed, 2),
                        1 if u.is_assassin else 0,
                    ]
                    for u in self.units
                ],
                "red_coins": [
                    [
                        cid,
                        cx,
                        cy,
                        1 if (cid in self.red_coin_spawned_at and (self._last_now - self.red_coin_spawned_at[cid]) >= _RED_COIN_BLINK_SEC) else 0,
                    ]
                    for (cx, cy), cid in sorted(self.red_coins.items(), key=lambda kv: kv[1])
                ],
                "heal_bubbles": [
                    [b.x, b.y, b.radius, round(b.remaining_sec, 1)]
                    for b in self.heal_bubbles
                ],
                "pulses": serialized_pulses,
                "enemy_level": max((p.enemy_level for p in self.pois if p.owner == "ENEMY"), default=0),
                "attacker_pct": int(round(self.attacker_probability() * 100)),
                "max_enemy_level": _MAX_POI_ENEMY_LEVEL,
            },
        }

    def get_game_over_payload(self) -> dict[str, Any]:
        ordered = sorted(
            self.players,
            key=lambda p: (
                -(p.kills * 10 + p.pois_captured * 25 + p.tiles_cleansed + p.revives * 15),
                p.username,
                p.slot,
            ),
        )
        leaderboard = [
            {
                "rank": idx,
                "player_id": p.player_id,
                "username": p.username,
                "slot": p.slot,
                "score": p.kills * 10 + p.pois_captured * 25 + p.tiles_cleansed + p.revives * 15,
                "kills": p.kills,
                "tiles_cleansed": p.tiles_cleansed,
                "pois_captured": p.pois_captured,
                "revives": p.revives,
                "hp": round(p.hp, 1),
                "knocked_out": p.knocked_out,
            }
            for idx, p in enumerate(ordered, start=1)
        ]
        return {
            "type": "GAME_OVER",
            "gamemode": self.gamemode,
            "reason": self.finish_reason,
            "winner": self.winner or "ENEMY",
            "duration_sec": round(self._elapsed_ms() / 1000.0, 2),
            "leaderboard": leaderboard,
        }
