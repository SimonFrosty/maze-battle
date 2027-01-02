"""Authoritative Maze Battle game engine: BFS-guaranteed maze generation, Tiles Coloring, and Escape Master."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import random
import time
from typing import Any

import protocol

_CARDINAL_STEPS = ((0, -1), (0, 1), (-1, 0), (1, 0))
_STEP_BITS = (
    (0, -1, protocol.WALL_UP, protocol.WALL_DOWN),
    (1, 0, protocol.WALL_RIGHT, protocol.WALL_LEFT),
    (0, 1, protocol.WALL_DOWN, protocol.WALL_UP),
    (-1, 0, protocol.WALL_LEFT, protocol.WALL_RIGHT),
)


@dataclass
class PlayerState:
    player_id: str
    username: str
    slot: int
    x: int
    y: int
    score: int = 0
    escaped: bool = False
    escape_ms: int | None = None
    move_tokens: float = 6.0
    last_move_at: float | None = None
    last_move_seq: int = 0


def bfs_distances(walls: list[list[int]], start: tuple[int, int]) -> dict[tuple[int, int], int]:
    """Return 4-directional shortest-path distances across open cell borders on an N x N edge-wall table."""
    h = len(walls)
    w = len(walls[0]) if h else 0
    sx, sy = start
    if not (0 <= sx < w and 0 <= sy < h):
        return {}
    dist: dict[tuple[int, int], int] = {start: 0}
    queue = deque([start])
    while queue:
        x, y = queue.popleft()
        next_d = dist[(x, y)] + 1
        mask = walls[y][x]
        for dx, dy, bit, _ in _STEP_BITS:
            if mask & bit:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in dist:
                dist[(nx, ny)] = next_d
                queue.append((nx, ny))
    return dist


def fruit_points_for_players(num_players: int) -> int:
    """Points per collected fruit scaled by player count (2->10, 3->7, 4->5)."""
    return {2: 10, 3: 7, 4: 5}.get(num_players, max(5, 12 - 2 * num_players))


def initial_fruit_count(width: int, height: int, num_players: int) -> int:
    """Area-scaled initial fruit count clamped to [base, 50]."""
    base = max(2, min(6, num_players))
    return max(base, min(50, round(base * (width * height) / 400)))


def _tiles_spawn_coords(w: int, h: int, count: int) -> list[tuple[int, int]]:
    """Dice-face spawn coordinates across a w x h grid for 1..6 players."""
    r, b = w - 1, h - 1
    mx, my = w // 2, h // 2
    patterns = {
        1: [(mx, my)],
        2: [(0, 0), (r, b)],
        3: [(0, 0), (mx, my), (r, b)],
        4: [(0, 0), (r, b), (r, 0), (0, b)],
        5: [(0, 0), (r, b), (r, 0), (0, b), (mx, my)],
        6: [(0, 0), (0, my), (0, b), (r, 0), (r, my), (r, b)],
    }
    return patterns[count]


def resolve_target_wall_ratio(settings: dict[str, Any], rng: random.Random) -> float:
    """Determine target interior edge-wall ratio from Sparse (30-35%), Dense (50-70% capped), or Custom."""
    mode = settings.get("density_mode", protocol.DENSITY_SPARSE)
    if mode == protocol.DENSITY_SPARSE:
        return rng.uniform(0.30, 0.35)
    if mode == protocol.DENSITY_DENSE:
        return rng.uniform(0.50, 0.70)
    if mode == protocol.DENSITY_CUSTOM:
        custom_pct = float(settings.get("custom_density", 35))
        return min(0.85, max(0.05, custom_pct / 100.0))
    raise ValueError(f"Unsupported density_mode: {mode!r}")


def generate_maze_v2(
    grid_size: int,
    target_wall_ratio: float,
    rng: random.Random,
) -> list[list[int]]:
    """Generate an N x N experimental V2 maze: strictly 1-tile corridors with long unbranched runs and low intersection clutter."""
    n = int(grid_size)
    if not (10 <= n <= 100):
        raise ValueError(f"grid_size must be 10..100, got {n}")

    clamped_ratio = min(0.85, max(0.05, float(target_wall_ratio)))
    e_total = 2 * n * (n - 1)
    e_max = (n - 1) * (n - 1)
    max_ratio = e_max / e_total

    if clamped_ratio <= max_ratio * 0.92:
        target_walls = round(e_total * clamped_ratio)
    else:
        span = max(1e-6, 0.85 - max_ratio * 0.92)
        t = min(1.0, max(0.0, (clamped_ratio - max_ratio * 0.92) / span))
        target_walls = round(e_max * (0.92 + 0.08 * t))
    target_walls = max(1, min(e_max, target_walls))

    walls = [[0] * n for _ in range(n)]
    for y in range(n):
        mask_row = walls[y]
        for x in range(n):
            m = 0
            if y > 0:
                m |= protocol.WALL_UP
            if x + 1 < n:
                m |= protocol.WALL_RIGHT
            if y + 1 < n:
                m |= protocol.WALL_DOWN
            if x > 0:
                m |= protocol.WALL_LEFT
            mask_row[x] = m

    cell_deg = [[0] * n for _ in range(n)]

    def open_border(x1: int, y1: int, x2: int, y2: int) -> None:
        if x2 == x1 + 1:
            if walls[y1][x1] & protocol.WALL_RIGHT:
                walls[y1][x1] &= ~protocol.WALL_RIGHT
                walls[y2][x2] &= ~protocol.WALL_LEFT
                cell_deg[y1][x1] += 1
                cell_deg[y2][x2] += 1
        elif x2 == x1 - 1:
            if walls[y1][x1] & protocol.WALL_LEFT:
                walls[y1][x1] &= ~protocol.WALL_LEFT
                walls[y2][x2] &= ~protocol.WALL_RIGHT
                cell_deg[y1][x1] += 1
                cell_deg[y2][x2] += 1
        elif y2 == y1 + 1:
            if walls[y1][x1] & protocol.WALL_DOWN:
                walls[y1][x1] &= ~protocol.WALL_DOWN
                walls[y2][x2] &= ~protocol.WALL_UP
                cell_deg[y1][x1] += 1
                cell_deg[y2][x2] += 1
        elif y2 == y1 - 1:
            if walls[y1][x1] & protocol.WALL_UP:
                walls[y1][x1] &= ~protocol.WALL_UP
                walls[y2][x2] &= ~protocol.WALL_DOWN
                cell_deg[y1][x1] += 1
                cell_deg[y2][x2] += 1

    # Phase A: Pure LIFO recursive backtracker (produces long unbranched 3-5+ tile runs with minimal branching)
    visited = [[False] * n for _ in range(n)]
    sx0, sy0 = rng.randrange(n), rng.randrange(n)
    visited[sy0][sx0] = True
    stack: list[tuple[int, int]] = [(sx0, sy0)]
    while stack:
        cx, cy = stack[-1]
        cands = [
            (cx + dx, cy + dy)
            for dx, dy in _CARDINAL_STEPS
            if 0 <= cx + dx < n and 0 <= cy + dy < n and not visited[cy + dy][cx + dx]
        ]
        if cands:
            nx, ny = cands[0] if len(cands) == 1 else rng.choice(cands)
            visited[ny][nx] = True
            open_border(cx, cy, nx, ny)
            stack.append((nx, ny))
        else:
            stack.pop()

    # Phase B: Dual-tree pruning enforcing intersection spacing (>=3 steps) and zero 2x3/3x3 open pockets
    def has_vertex_wall(vx1: int, vy1: int, vx2: int, vy2: int) -> bool:
        if vy1 == vy2:
            lo_x = vx1 if vx1 < vx2 else vx2
            return 0 <= lo_x < n and 0 < vy1 < n and bool(walls[vy1][lo_x] & protocol.WALL_UP)
        lo_y = vy1 if vy1 < vy2 else vy2
        return 0 < vx1 < n and 0 <= lo_y < n and bool(walls[lo_y][vx1] & protocol.WALL_LEFT)

    def wall_cells(vx1: int, vy1: int, vx2: int, vy2: int) -> tuple[tuple[int, int], tuple[int, int]]:
        if vy1 == vy2:
            lo_x = vx1 if vx1 < vx2 else vx2
            return (lo_x, vy1 - 1), (lo_x, vy1)
        lo_y = vy1 if vy1 < vy2 else vy2
        return (vx1 - 1, lo_y), (vx1, lo_y)

    seen_v = [[False] * (n + 1) for _ in range(n + 1)]
    parent_v: list[list[tuple[int, int] | None]] = [[None] * (n + 1) for _ in range(n + 1)]
    child_cnt = [[0] * (n + 1) for _ in range(n + 1)]
    alive = [[False] * (n + 1) for _ in range(n + 1)]
    dq: deque[tuple[int, int]] = deque()

    for i in range(n + 1):
        for bx, by in ((i, 0), (i, n), (0, i), (n, i)):
            if not seen_v[by][bx]:
                seen_v[by][bx] = True
                alive[by][bx] = True
                dq.append((bx, by))

    while dq:
        vx, vy = dq.popleft()
        for dx, dy in _CARDINAL_STEPS:
            ux, uy = vx + dx, vy + dy
            if 0 < ux < n and 0 < uy < n and not seen_v[uy][ux] and has_vertex_wall(vx, vy, ux, uy):
                seen_v[uy][ux] = True
                alive[uy][ux] = True
                parent_v[uy][ux] = (vx, vy)
                child_cnt[vy][vx] += 1
                dq.append((ux, uy))

    def _is_comb_stub(vx: int, vy: int) -> bool:
        par = parent_v[vy][vx]
        if par is None:
            return False
        px, py = par
        if px in (0, n) or py in (0, n) or child_cnt[py][px] >= 2:
            return True
        gpar = parent_v[py][px]
        return gpar is not None and ((vx - px) != (px - gpar[0]) or (vy - py) != (py - gpar[1]))

    def _near_existing_intersection(start: tuple[int, int], max_depth: int = 2) -> bool:
        if cell_deg[start[1]][start[0]] >= 3:
            return True
        seen = {start}
        q_loc = deque([(start[0], start[1], 0)])
        while q_loc:
            cx, cy, d = q_loc.popleft()
            if d >= max_depth:
                continue
            m = walls[cy][cx]
            for dx, dy, bit, _ in _STEP_BITS:
                if m & bit:
                    continue
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < n and 0 <= ny < n and (nx, ny) not in seen:
                    if cell_deg[ny][nx] >= 3:
                        return True
                    seen.add((nx, ny))
                    q_loc.append((nx, ny, d + 1))
        return False

    def _adjacent_dead_vertex(vx: int, vy: int) -> bool:
        for dx, dy in _CARDINAL_STEPS:
            ux, uy = vx + dx, vy + dy
            if 0 < ux < n and 0 < uy < n and not alive[uy][ux]:
                return True
        return False

    comb_leaves: list[tuple[int, int]] = []
    other_leaves: list[tuple[int, int]] = []
    for vy in range(1, n):
        for vx in range(1, n):
            if parent_v[vy][vx] is not None and child_cnt[vy][vx] == 0:
                (comb_leaves if _is_comb_stub(vx, vy) else other_leaves).append((vx, vy))

    wall_edges = e_max
    deferred_comb: list[tuple[int, int]] = []
    deferred_other: list[tuple[int, int]] = []

    def _peel_pass(
        c_pool: list[tuple[int, int]],
        o_pool: list[tuple[int, int]],
        spacing_depth: int,
        defer: bool,
    ) -> None:
        nonlocal wall_edges
        while wall_edges > target_walls and (c_pool or o_pool):
            pool = c_pool if c_pool else o_pool
            idx = rng.randrange(len(pool))
            lx, ly = pool[idx]
            pool[idx] = pool[-1]
            pool.pop()

            par = parent_v[ly][lx]
            if par is None or child_cnt[ly][lx] != 0:
                continue
            # Block adjacent dead vertices (prevents 2x3 / 3x3 open pockets & wide avenues)
            if _adjacent_dead_vertex(lx, ly):
                continue
            c1, c2 = wall_cells(lx, ly, par[0], par[1])
            # Block peels that create closely spaced degree >= 3 intersections
            if (cell_deg[c1[1]][c1[0]] >= 2 or cell_deg[c2[1]][c2[0]] >= 2) and (
                _near_existing_intersection(c1, spacing_depth) or _near_existing_intersection(c2, spacing_depth)
            ):
                if defer:
                    (deferred_comb if _is_comb_stub(lx, ly) else deferred_other).append((lx, ly))
                continue

            parent_v[ly][lx] = None
            alive[ly][lx] = False
            px, py = par
            open_border(c1[0], c1[1], c2[0], c2[1])
            wall_edges -= 1
            if 0 < px < n and 0 < py < n:
                child_cnt[py][px] -= 1
                if child_cnt[py][px] == 0 and parent_v[py][px] is not None:
                    (c_pool if _is_comb_stub(px, py) else o_pool).append((px, py))

    _peel_pass(comb_leaves, other_leaves, spacing_depth=2, defer=(clamped_ratio < 0.40))
    if clamped_ratio < 0.40 and wall_edges > target_walls and (deferred_comb or deferred_other):
        _peel_pass(deferred_comb, deferred_other, spacing_depth=1, defer=False)

    return walls


def generate_maze(
    grid_size: int,
    target_wall_ratio: float,
    rng: random.Random,
    maze_gen: str = protocol.MAZE_GEN_V1,
) -> list[list[int]]:
    """Generate an N x N edge-wall bitmask maze where 100% of N^2 tiles are reachable and 100% of walls connect to the outer frame."""
    if maze_gen == protocol.MAZE_GEN_V2:
        return generate_maze_v2(grid_size, target_wall_ratio, rng)
    n = int(grid_size)
    if not (10 <= n <= 100):
        raise ValueError(f"grid_size must be 10..100, got {n}")

    clamped_ratio = min(0.85, max(0.05, float(target_wall_ratio)))
    e_total = 2 * n * (n - 1)
    e_max = (n - 1) * (n - 1)  # Exact maximum interior wall edges before any tile gets boxed off
    max_ratio = e_max / e_total

    if clamped_ratio <= max_ratio * 0.92:
        target_walls = round(e_total * clamped_ratio)
    else:
        # Smoothly map high densities (e.g. Dense 50-70% and Custom up to 85%) to 92%..100% of e_max (zero blocked-off tiles)
        span = max(1e-6, 0.85 - max_ratio * 0.92)
        t = min(1.0, max(0.0, (clamped_ratio - max_ratio * 0.92) / span))
        target_walls = round(e_max * (0.92 + 0.08 * t))
    target_walls = max(1, min(e_max, target_walls))

    # Start with every interior cell border closed
    walls = [[0] * n for _ in range(n)]
    for y in range(n):
        mask_row = walls[y]
        for x in range(n):
            m = 0
            if y > 0:
                m |= protocol.WALL_UP
            if x + 1 < n:
                m |= protocol.WALL_RIGHT
            if y + 1 < n:
                m |= protocol.WALL_DOWN
            if x > 0:
                m |= protocol.WALL_LEFT
            mask_row[x] = m

    def open_border(x1: int, y1: int, x2: int, y2: int) -> None:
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

    # Phase A: Carve a winding spanning-tree floor labyrinth across all N^2 tiles (leaves exact e_max interior walls).
    visited = [[False] * n for _ in range(n)]
    sx0, sy0 = rng.randrange(n), rng.randrange(n)
    visited[sy0][sx0] = True
    active = [(sx0, sy0)]
    while active:
        idx = len(active) - 1 if rng.random() < 0.80 else rng.randrange(len(active))
        cx, cy = active[idx]
        cands = [
            (cx + dx, cy + dy)
            for dx, dy in _CARDINAL_STEPS
            if 0 <= cx + dx < n and 0 <= cy + dy < n and not visited[cy + dy][cx + dx]
        ]
        if cands:
            nx, ny = cands[0] if len(cands) == 1 else rng.choice(cands)
            visited[ny][nx] = True
            open_border(cx, cy, nx, ny)
            active.append((nx, ny))
        else:
            active[idx] = active[-1]
            active.pop()

    wall_edges = e_max
    if wall_edges <= target_walls:
        return walls

    # Phase B: Planar dual-tree leaf peeling from interior grid vertices (1..n-1, 1..n-1).
    # Because the floor graph is a spanning tree, the dual wall graph is an exact tree rooted at the outer frame (0/n).
    # Peeling leaf tips opens extra loop routes while keeping 100% of remaining walls physically attached to the outer border!
    def has_vertex_wall(vx1: int, vy1: int, vx2: int, vy2: int) -> bool:
        if vy1 == vy2:
            lo_x = vx1 if vx1 < vx2 else vx2
            return 0 <= lo_x < n and 0 < vy1 < n and bool(walls[vy1][lo_x] & protocol.WALL_UP)
        lo_y = vy1 if vy1 < vy2 else vy2
        return 0 < vx1 < n and 0 <= lo_y < n and bool(walls[lo_y][vx1] & protocol.WALL_LEFT)

    def erase_vertex_wall(vx1: int, vy1: int, vx2: int, vy2: int) -> None:
        if vy1 == vy2:
            lo_x = vx1 if vx1 < vx2 else vx2
            open_border(lo_x, vy1 - 1, lo_x, vy1)
        else:
            lo_y = vy1 if vy1 < vy2 else vy2
            open_border(vx1 - 1, lo_y, vx1, lo_y)

    seen_v = [[False] * (n + 1) for _ in range(n + 1)]
    parent_v: list[list[tuple[int, int] | None]] = [[None] * (n + 1) for _ in range(n + 1)]
    child_cnt = [[0] * (n + 1) for _ in range(n + 1)]
    dq: deque[tuple[int, int]] = deque()

    for i in range(n + 1):
        for bx, by in ((i, 0), (i, n), (0, i), (n, i)):
            if not seen_v[by][bx]:
                seen_v[by][bx] = True
                dq.append((bx, by))

    while dq:
        vx, vy = dq.popleft()
        for dx, dy in _CARDINAL_STEPS:
            ux, uy = vx + dx, vy + dy
            if 0 < ux < n and 0 < uy < n and not seen_v[uy][ux] and has_vertex_wall(vx, vy, ux, uy):
                seen_v[uy][ux] = True
                parent_v[uy][ux] = (vx, vy)
                child_cnt[vy][vx] += 1
                dq.append((ux, uy))

    # Protect 5 arterial wall spines reaching from outer borders into the 4 quadrants & center so Sparse keeps interior walls
    protected = [[False] * (n + 1) for _ in range(n + 1)]
    anchors = (
        (max(1, n // 3), max(1, n // 3)),
        (min(n - 1, (2 * n) // 3), max(1, n // 3)),
        (max(1, n // 3), min(n - 1, (2 * n) // 3)),
        (min(n - 1, (2 * n) // 3), min(n - 1, (2 * n) // 3)),
        (n // 2, n // 2),
    )
    for ax, ay in anchors:
        cur: tuple[int, int] | None = (ax, ay)
        while cur is not None:
            cx, cy = cur
            if not (0 < cx < n and 0 < cy < n) or protected[cy][cx]:
                break
            protected[cy][cx] = True
            cur = parent_v[cy][cx]

    def _v1_is_comb_stub(vx: int, vy: int) -> bool:
        par = parent_v[vy][vx]
        if par is None:
            return False
        px, py = par
        if px in (0, n) or py in (0, n) or child_cnt[py][px] >= 2:
            return True
        gpar = parent_v[py][px]
        return gpar is not None and ((vx - px) != (px - gpar[0]) or (vy - py) != (py - gpar[1]))

    comb_leaves: list[tuple[int, int]] = []
    free_leaves: list[tuple[int, int]] = []
    spine_leaves: list[tuple[int, int]] = []
    for vy in range(1, n):
        for vx in range(1, n):
            if parent_v[vy][vx] is not None and child_cnt[vy][vx] == 0:
                if protected[vy][vx]:
                    spine_leaves.append((vx, vy))
                elif _v1_is_comb_stub(vx, vy):
                    comb_leaves.append((vx, vy))
                else:
                    free_leaves.append((vx, vy))

    while wall_edges > target_walls and (comb_leaves or free_leaves or spine_leaves):
        pool = comb_leaves if comb_leaves else (free_leaves if free_leaves else spine_leaves)
        idx = rng.randrange(len(pool))
        lx, ly = pool[idx]
        pool[idx] = pool[-1]
        pool.pop()
        par = parent_v[ly][lx]
        if par is None:
            continue
        parent_v[ly][lx] = None
        px, py = par
        erase_vertex_wall(lx, ly, px, py)
        wall_edges -= 1
        if 0 < px < n and 0 < py < n:
            child_cnt[py][px] -= 1
            if child_cnt[py][px] == 0 and parent_v[py][px] is not None:
                if protected[py][px]:
                    spine_leaves.append((px, py))
                elif _v1_is_comb_stub(px, py):
                    comb_leaves.append((px, py))
                else:
                    free_leaves.append((px, py))

    return walls


class MazeMatch:
    """Authoritative state machine for one Maze Battle match (MODE_TILES or MODE_ESCAPE)."""

    def __init__(
        self,
        settings: dict[str, Any],
        players: list[dict[str, Any]],
        seed: int | None = None,
        countdown_sec: float | None = None,
    ) -> None:
        self.rng = random.Random(seed)
        self.settings = dict(settings)
        self.gamemode: str = self.settings.get("gamemode", protocol.MODE_TILES)
        if self.gamemode not in (protocol.MODE_TILES, protocol.MODE_ESCAPE):
            raise ValueError(f"Unsupported or unplayable gamemode for MazeMatch: {self.gamemode!r}")

        max_players = protocol.max_players_for_gamemode(self.gamemode)
        if not (1 <= len(players) <= max_players):
            raise ValueError(f"MazeMatch requires 1..{max_players} players for {self.gamemode}.")

        self.width = self.height = int(self.settings["grid_size"])
        self.duration_sec = int(self.settings.get("duration_sec", 120))
        self.takeover_tiles = bool(self.settings.get("takeover_tiles", False))
        self.maze_gen: str = self.settings.get("maze_gen", protocol.MAZE_GEN_V1)
        target_ratio = resolve_target_wall_ratio(self.settings, self.rng)
        self.walls = generate_maze(
            self.width,
            target_ratio,
            self.rng,
            maze_gen=self.maze_gen,
        )

        reachable = bfs_distances(self.walls, (0, 0))
        self.floor_tiles: list[tuple[int, int]] = sorted(reachable.keys())
        self.total_floor_tiles = len(self.floor_tiles)

        self.start_time = time.monotonic()
        self.countdown_total = max(
            0.0,
            float(countdown_sec if countdown_sec is not None else self.settings.get("countdown_sec", 0.0)),
        )
        self.play_start_time = self.start_time + self.countdown_total
        self._last_now = self.start_time
        self.finished = False
        self.finish_reason: str | None = None

        self.painted: dict[tuple[int, int], int] = {}
        self.fruits: dict[tuple[int, int], int] = {}
        self._next_fruit_id = 1
        self.fruit_points = fruit_points_for_players(len(players))

        self.start_tile: tuple[int, int] | None = None
        self.exit_tile: tuple[int, int] | None = None
        self.waves_spawned = 0
        self.max_waves = 0
        self.respawn_interval_sec = float(
            self.settings.get("respawn_interval_sec", max(10, self.duration_sec // 6))
        )
        self.fruits_per_wave = int(self.settings.get("fruits_per_wave", 1))

        w, h = self.width, self.height
        corners = [(0, 0), (w - 1, h - 1), (w - 1, 0), (0, h - 1)]

        if self.gamemode == protocol.MODE_TILES:
            if bool(self.settings.get("respawn_fruits", False)):
                raw_waves = self.settings.get("max_waves", 5)
                raw_max = int(raw_waves) if isinstance(raw_waves, int) and not isinstance(raw_waves, bool) and raw_waves > 0 else 5
                reachable_waves = (
                    max(0, int((self.duration_sec - 1e-6) // self.respawn_interval_sec))
                    if self.respawn_interval_sec > 0
                    else 0
                )
                self.max_waves = min(raw_max, reachable_waves)

            spawns = list(_tiles_spawn_coords(w, h, len(players)))
            self.rng.shuffle(spawns)
            self.players: list[PlayerState] = []
            for idx, p_info in enumerate(players):
                sx, sy = spawns[idx]
                slot = int(p_info["slot"])
                self.painted[(sx, sy)] = slot
                self.players.append(
                    PlayerState(
                        player_id=str(p_info["player_id"]),
                        username=str(p_info["username"]),
                        slot=slot,
                        x=sx,
                        y=sy,
                        score=1,
                    )
                )

            spawn_set = set(spawns)
            candidates = [
                pos for pos in self.floor_tiles if pos not in spawn_set and pos not in self.painted
            ]
            count = min(initial_fruit_count(w, h, len(self.players)), len(candidates))
            for pos in self.rng.sample(candidates, count):
                self.fruits[pos] = self._next_fruit_id
                self._next_fruit_id += 1
        else:
            self.start_tile = self.rng.choice(corners)
            self.exit_tile = self._pick_escape_exit(self.start_tile)
            sx, sy = self.start_tile
            self.players = [
                PlayerState(
                    player_id=str(p_info["player_id"]),
                    username=str(p_info["username"]),
                    slot=int(p_info["slot"]),
                    x=sx,
                    y=sy,
                    score=0,
                )
                for p_info in players
            ]

        self._players_by_id = {p.player_id: p for p in self.players}
        self._escaped_disconnected: list[PlayerState] = []

    def _pick_escape_exit(self, start: tuple[int, int]) -> tuple[int, int]:
        dists = bfs_distances(self.walls, start)
        sx, sy = start
        half_x = self.width // 2
        half_y = self.height // 2
        in_opp_x = (lambda x: x >= half_x) if sx == 0 else (lambda x: x < half_x)
        in_opp_y = (lambda y: y >= half_y) if sy == 0 else (lambda y: y < half_y)

        opp_quadrant = [
            pos for pos in dists if pos != start and in_opp_x(pos[0]) and in_opp_y(pos[1])
        ]
        pool = opp_quadrant or [pos for pos in dists if pos != start]
        max_d = max(dists[pos] for pos in pool)
        best = [pos for pos in pool if dists[pos] == max_d]
        return self.rng.choice(best)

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

    def _remaining_sec(self) -> float:
        if self.finish_reason == "TIME_UP":
            return 0.0
        if self._countdown_remaining() > 0.0:
            return float(self.duration_sec)
        return max(0.0, self.duration_sec - max(0.0, self._last_now - self.play_start_time))

    def _unpainted_count(self) -> int:
        if self.gamemode != protocol.MODE_TILES:
            return 0
        return max(0, self.total_floor_tiles - len(self.painted))

    def _check_end_conditions(self) -> None:
        if self.finished:
            return
        if self._remaining_sec() <= 0.0:
            self.finished = True
            self.finish_reason = "TIME_UP"
            return
        if self.gamemode == protocol.MODE_TILES:
            if (
                not self.takeover_tiles
                and self._unpainted_count() == 0
                and len(self.fruits) == 0
                and self.waves_spawned >= self.max_waves
            ):
                self.finished = True
                self.finish_reason = "BOARD_CLEARED"
        elif self.gamemode == protocol.MODE_ESCAPE:
            if self.players and all(p.escaped for p in self.players):
                self.finished = True
                self.finish_reason = "ALL_ESCAPED"

    def remove_player(self, player_id: str) -> bool:
        """Remove a disconnected player and immediately re-evaluate match completion."""
        removed = self._players_by_id.pop(player_id, None)
        if removed is None:
            return False
        if self.gamemode == protocol.MODE_ESCAPE and removed.escaped:
            self._escaped_disconnected.append(removed)
        self.players = [p for p in self.players if p.player_id != player_id]
        if self.players:
            self._check_end_conditions()
        return True

    def _spawn_fruit_wave(self) -> list[dict[str, Any]]:
        occupied = {(p.x, p.y) for p in self.players} | set(self.fruits.keys())
        pool = [pos for pos in self.floor_tiles if pos not in occupied]
        self.rng.shuffle(pool)

        events: list[dict[str, Any]] = []
        for _ in range(self.fruits_per_wave):
            if not pool:
                break
            pos = pool.pop()
            fid = self._next_fruit_id
            self._next_fruit_id += 1
            self.fruits[pos] = fid
            events.append({"kind": "FRUIT_SPAWNED", "x": pos[0], "y": pos[1], "fruit_id": fid})

        self.waves_spawned += 1
        return events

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
            for dx, dy, bit, _ in _STEP_BITS:
                if mask & bit:
                    continue
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < self.width and 0 <= ny < self.height and (nx, ny) not in parent:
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

    def _apply_step_effects(self, player: PlayerState, nx: int, ny: int) -> list[dict[str, Any]]:
        player.x = nx
        player.y = ny
        events: list[dict[str, Any]] = []

        if self.gamemode == protocol.MODE_TILES:
            prev_slot = self.painted.get((nx, ny))
            if prev_slot is None:
                self.painted[(nx, ny)] = player.slot
                player.score += 1
                events.append({"kind": "TILE_PAINTED", "x": nx, "y": ny, "slot": player.slot})
            elif self.takeover_tiles and prev_slot != player.slot:
                self.painted[(nx, ny)] = player.slot
                player.score += 1
                for other in self.players:
                    if other.slot == prev_slot:
                        other.score = max(0, other.score - 1)
                        break
                events.append(
                    {
                        "kind": "TILE_PAINTED",
                        "x": nx,
                        "y": ny,
                        "slot": player.slot,
                        "prev_slot": prev_slot,
                    }
                )

            fid = self.fruits.pop((nx, ny), None)
            if fid is not None:
                player.score += self.fruit_points
                events.append(
                    {
                        "kind": "FRUIT_COLLECTED",
                        "x": nx,
                        "y": ny,
                        "slot": player.slot,
                        "points": self.fruit_points,
                        "fruit_id": fid,
                    }
                )
        elif self.gamemode == protocol.MODE_ESCAPE:
            if self.exit_tile is not None and (nx, ny) == self.exit_tile:
                elapsed_ms = max(1, self._elapsed_ms())
                player.escaped = True
                player.escape_ms = elapsed_ms
                events.append(
                    {
                        "kind": "PLAYER_ESCAPED",
                        "player_id": player.player_id,
                        "slot": player.slot,
                        "escape_ms": elapsed_ms,
                    }
                )

        self._check_end_conditions()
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
        if self._remaining_sec() <= 0.0:
            self.finished = True
            self.finish_reason = "TIME_UP"
            return []

        delta = protocol.DIRECTIONS.get(direction)
        if player is None or delta is None or player.escaped:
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
        if self._countdown_remaining() > 0.0:
            return []
        if self._remaining_sec() <= 0.0:
            self.finished = True
            self.finish_reason = "TIME_UP"
            return []
        if player.escaped:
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
            if self.finished or player.escaped:
                break
        return events

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        if self.finished:
            return []
        self._sync_clock(now)
        if self._remaining_sec() <= 0.0:
            self.finished = True
            self.finish_reason = "TIME_UP"
            return []

        events: list[dict[str, Any]] = []
        if self.gamemode == protocol.MODE_TILES and self.max_waves > 0:
            elapsed = max(0.0, self._last_now - self.play_start_time)
            while (
                not self.finished
                and self.waves_spawned < self.max_waves
                and elapsed + 1e-9 >= (self.waves_spawned + 1) * self.respawn_interval_sec
            ):
                events.extend(self._spawn_fruit_wave())

        self._check_end_conditions()
        return events

    def get_initial_payload(self) -> dict[str, Any]:
        return {
            "type": "GAME_START",
            "gamemode": self.gamemode,
            "grid_size": self.width,
            "walls": self.walls,
            "start_tile": list(self.start_tile) if self.start_tile is not None else None,
            "exit_tile": list(self.exit_tile) if self.exit_tile is not None else None,
            "duration_sec": self.duration_sec,
            "takeover_tiles": self.takeover_tiles,
            "countdown_sec": round(self._countdown_remaining(), 2),
            "initial_painted": [[x, y, slot] for (x, y), slot in self.painted.items()],
            "state": self.get_state_payload(),
        }

    def get_state_payload(self, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        elapsed_ms = self._elapsed_ms()
        return {
            "type": "STATE_UPDATE",
            "remaining_sec": round(self._remaining_sec(), 2),
            "countdown_sec": round(self._countdown_remaining(), 2),
            "elapsed_ms": elapsed_ms,
            "players": [
                {
                    "player_id": p.player_id,
                    "username": p.username,
                    "slot": p.slot,
                    "x": p.x,
                    "y": p.y,
                    "score": p.score,
                    "escaped": p.escaped,
                    "escape_ms": p.escape_ms,
                    "last_move_seq": p.last_move_seq,
                }
                for p in self.players
            ],
            "fruits": [
                {"id": fid, "x": fx, "y": fy}
                for (fx, fy), fid in sorted(self.fruits.items(), key=lambda kv: kv[1])
            ],
            "waves_left": max(0, self.max_waves - self.waves_spawned),
            "unpainted_left": self._unpainted_count(),
            "finished": self.finished,
            "finish_reason": self.finish_reason,
            "events": list(events or []),
        }

    def get_game_over_payload(self) -> dict[str, Any]:
        all_entries = list(self.players) + self._escaped_disconnected
        if self.gamemode == protocol.MODE_TILES:
            ordered = sorted(all_entries, key=lambda p: (-p.score, p.username, p.slot))
            tie_key = lambda p: (p.score,)
        else:
            ordered = sorted(
                all_entries,
                key=lambda p: (
                    0 if p.escaped else 1,
                    p.escape_ms if p.escaped and p.escape_ms is not None else float("inf"),
                    p.username,
                    p.slot,
                ),
            )
            tie_key = lambda p: (0, p.escape_ms) if (p.escaped and p.escape_ms is not None) else (1, None)

        leaderboard: list[dict[str, Any]] = []
        current_rank = 1
        for idx, p in enumerate(ordered, start=1):
            if idx > 1 and tie_key(p) != tie_key(ordered[idx - 2]):
                current_rank = idx
            leaderboard.append(
                {
                    "rank": current_rank,
                    "player_id": p.player_id,
                    "username": p.username,
                    "slot": p.slot,
                    "score": p.score,
                    "escaped": p.escaped,
                    "escape_ms": p.escape_ms,
                    "last_move_seq": p.last_move_seq,
                }
            )
        return {
            "type": "GAME_OVER",
            "gamemode": self.gamemode,
            "reason": self.finish_reason,
            "leaderboard": leaderboard,
        }
