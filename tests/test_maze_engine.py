from collections import deque
import unittest

import maze_engine
import protocol


def _make_players(count: int = 4) -> list[dict]:
    names = ["Alice", "Bob", "Charlie", "Dana", "Eve", "Frank", "Grace", "Heidi", "Ivan", "Judy"]
    return [
        {"player_id": f"p{i}", "username": names[i], "slot": i}
        for i in range(count)
    ]


def _bfs_from(walls: list[list[int]], start: tuple[int, int]) -> dict[tuple[int, int], int]:
    h = len(walls)
    w = len(walls[0])
    sx, sy = start
    if not (0 <= sx < w and 0 <= sy < h):
        return {}
    dist = {start: 0}
    q = deque([start])
    while q:
        x, y = q.popleft()
        cell_mask = walls[y][x]
        for dir_name, (dx, dy) in protocol.DIRECTIONS.items():
            if cell_mask & protocol.DIR_WALL_BITS[dir_name]:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in dist:
                dist[(nx, ny)] = dist[(x, y)] + 1
                q.append((nx, ny))
    return dist


def _shortest_direction_path(
    walls: list[list[int]],
    start: tuple[int, int],
    goal: tuple[int, int],
) -> list[str]:
    if start == goal:
        return []
    h = len(walls)
    w = len(walls[0])
    parent: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
    q = deque([start])
    while q:
        x, y = q.popleft()
        if (x, y) == goal:
            break
        cell_mask = walls[y][x]
        for dir_name, (dx, dy) in protocol.DIRECTIONS.items():
            if cell_mask & protocol.DIR_WALL_BITS[dir_name]:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in parent:
                parent[(nx, ny)] = ((x, y), dir_name)
                q.append((nx, ny))
    if goal not in parent:
        raise AssertionError(f"Goal {goal} is unreachable from {start}")
    steps: list[str] = []
    cur = goal
    while parent[cur] is not None:
        prev, dir_name = parent[cur]  # type: ignore[misc]
        steps.append(dir_name)
        cur = prev
    steps.reverse()
    return steps


def _count_interior_wall_edges(walls: list[list[int]]) -> int:
    n = len(walls)
    cnt = 0
    for y in range(n):
        for x in range(n):
            if y > 0 and (walls[y][x] & protocol.WALL_UP):
                cnt += 1
            if x > 0 and (walls[y][x] & protocol.WALL_LEFT):
                cnt += 1
    return cnt


class MazeGenerationAndReachabilityTests(unittest.TestCase):
    def test_bfs_reachability_across_grid_sizes_and_densities_up_to_85_percent(self):
        cases = [
            (10, protocol.DENSITY_CUSTOM, 5, 0.04, 0.06),
            (10, protocol.DENSITY_CUSTOM, 85, 0.42, 0.46),
            (20, protocol.DENSITY_SPARSE, 35, 0.29, 0.36),
            (20, protocol.DENSITY_DENSE, 60, 0.43, 0.48),
            (25, protocol.DENSITY_SPARSE, 35, 0.29, 0.36),
            (25, protocol.DENSITY_DENSE, 60, 0.44, 0.49),
            (50, protocol.DENSITY_SPARSE, 35, 0.29, 0.36),
            (50, protocol.DENSITY_DENSE, 60, 0.45, 0.50),
            (50, protocol.DENSITY_CUSTOM, 85, 0.48, 0.50),
            (100, protocol.DENSITY_CUSTOM, 32, 0.31, 0.33),
            (100, protocol.DENSITY_CUSTOM, 70, 0.47, 0.50),
            (100, protocol.DENSITY_CUSTOM, 85, 0.49, 0.50),
        ]
        for idx, (size, density_mode, custom_pct, min_ratio, max_ratio) in enumerate(cases):
            with self.subTest(size=size, density_mode=density_mode, custom_pct=custom_pct):
                settings = {
                    "gamemode": protocol.MODE_TILES,
                    "grid_size": size,
                    "density_mode": density_mode,
                    "custom_density": custom_pct,
                    "duration_sec": 120,
                    "respawn_fruits": False,
                }
                match = maze_engine.MazeMatch(settings, _make_players(4), seed=100 + idx)
                self.assertEqual(match.width, size)
                self.assertEqual(match.height, size)
                self.assertEqual(match.total_floor_tiles, size * size)

                # Symmetry invariant across shared cell borders
                for y in range(size):
                    for x in range(size):
                        if x + 1 < size:
                            self.assertEqual(
                                bool(match.walls[y][x] & protocol.WALL_RIGHT),
                                bool(match.walls[y][x + 1] & protocol.WALL_LEFT),
                            )
                        if y + 1 < size:
                            self.assertEqual(
                                bool(match.walls[y][x] & protocol.WALL_DOWN),
                                bool(match.walls[y + 1][x] & protocol.WALL_UP),
                            )

                # Every single one of the N*N table tiles must be 100% reachable (zero blocked-off tiles!)
                all_tiles = {(x, y) for y in range(size) for x in range(size)}
                reachable = _bfs_from(match.walls, (0, 0))
                self.assertEqual(set(reachable.keys()), all_tiles)

                e_total = 2 * size * (size - 1)
                e_max = (size - 1) * (size - 1)
                wall_edges = _count_interior_wall_edges(match.walls)
                self.assertLessEqual(wall_edges, e_max)
                edge_ratio = wall_edges / e_total
                self.assertGreaterEqual(edge_ratio, min_ratio - 0.015)
                self.assertLessEqual(edge_ratio, max_ratio + 0.015)

                state = match.get_state_payload()
                for fruit in state["fruits"]:
                    self.assertIn((fruit["x"], fruit["y"]), reachable)

    def test_every_interior_wall_segment_connects_physically_to_outer_border_frame(self):
        cases = [
            (10, protocol.DENSITY_SPARSE, 32),
            (10, protocol.DENSITY_DENSE, 65),
            (25, protocol.DENSITY_SPARSE, 32),
            (25, protocol.DENSITY_DENSE, 65),
            (50, protocol.DENSITY_SPARSE, 32),
            (50, protocol.DENSITY_DENSE, 65),
            (30, protocol.DENSITY_CUSTOM, 15),
            (30, protocol.DENSITY_CUSTOM, 70),
            (30, protocol.DENSITY_CUSTOM, 85),
        ]
        for idx, (size, mode, custom_pct) in enumerate(cases):
            with self.subTest(size=size, mode=mode, custom_pct=custom_pct):
                settings = {
                    "gamemode": protocol.MODE_TILES,
                    "grid_size": size,
                    "density_mode": mode,
                    "custom_density": custom_pct,
                    "duration_sec": 120,
                    "respawn_fruits": False,
                }
                match = maze_engine.MazeMatch(settings, _make_players(2), seed=600 + idx)
                adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
                segments: list[tuple[tuple[int, int], tuple[int, int]]] = []
                for y in range(size):
                    for x in range(size):
                        if y > 0 and (match.walls[y][x] & protocol.WALL_UP):
                            u, v = (x, y), (x + 1, y)
                            segments.append((u, v))
                            adj.setdefault(u, []).append(v)
                            adj.setdefault(v, []).append(u)
                        if x > 0 and (match.walls[y][x] & protocol.WALL_LEFT):
                            u, v = (x, y), (x, y + 1)
                            segments.append((u, v))
                            adj.setdefault(u, []).append(v)
                            adj.setdefault(v, []).append(u)

                self.assertGreater(len(segments), 0)
                border_Queue = deque(
                    v for v in adj if v[0] in (0, size) or v[1] in (0, size)
                )
                connected_vertices = set(border_Queue)
                while border_Queue:
                    cur = border_Queue.popleft()
                    for nxt in adj.get(cur, ()):
                        if nxt not in connected_vertices:
                            connected_vertices.add(nxt)
                            border_Queue.append(nxt)

                detached = [seg for seg in segments if seg[0] not in connected_vertices or seg[1] not in connected_vertices]
                self.assertEqual(
                    len(detached),
                    0,
                    f"Found {len(detached)} detached floating wall segments on {size}x{size} ({mode})",
                )

    def test_generate_maze_v2_low_intersections_long_unbranched_runs_and_outer_connectivity(self):
        import random

        def _count_3x3_open_plazas(walls: list[list[int]]) -> int:
            n = len(walls)
            plazas = 0
            for y in range(n - 2):
                for x in range(n - 2):
                    all_open = True
                    for ty in range(y, y + 3):
                        for tx in range(x, x + 3):
                            if tx < x + 2 and (walls[ty][tx] & protocol.WALL_RIGHT):
                                all_open = False
                                break
                            if ty < y + 2 and (walls[ty][tx] & protocol.WALL_DOWN):
                                all_open = False
                                break
                        if not all_open:
                            break
                    if all_open:
                        plazas += 1
            return plazas

        def _corridor_metrics(walls: list[list[int]]) -> tuple[int, float]:
            """Return (num_intersections_deg_ge_3, mean_unbranched_run_length)."""
            n = len(walls)
            deg = [[0] * n for _ in range(n)]
            nbs: dict[tuple[int, int], list[tuple[int, int]]] = {}
            intersections = 0
            for y in range(n):
                for x in range(n):
                    m = walls[y][x]
                    adj = []
                    if y > 0 and not (m & protocol.WALL_UP):
                        adj.append((x, y - 1))
                    if x + 1 < n and not (m & protocol.WALL_RIGHT):
                        adj.append((x + 1, y))
                    if y + 1 < n and not (m & protocol.WALL_DOWN):
                        adj.append((x, y + 1))
                    if x > 0 and not (m & protocol.WALL_LEFT):
                        adj.append((x - 1, y))
                    deg[y][x] = len(adj)
                    nbs[(x, y)] = adj
                    if len(adj) >= 3:
                        intersections += 1

            # Measure lengths of maximal unbranched paths (edges between non-deg-2 nodes)
            visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
            runs: list[int] = []
            for y in range(n):
                for x in range(n):
                    if deg[y][x] == 2:
                        continue
                    for nxt in nbs[(x, y)]:
                        e = ((x, y), nxt) if (x, y) < nxt else (nxt, (x, y))
                        if e in visited_edges:
                            continue
                        length = 0
                        prev = (x, y)
                        cur = nxt
                        visited_edges.add(e)
                        length += 1
                        while deg[cur[1]][cur[0]] == 2:
                            nn = [u for u in nbs[cur] if u != prev]
                            if not nn:
                                break
                            nxt2 = nn[0]
                            e2 = (cur, nxt2) if cur < nxt2 else (nxt2, cur)
                            if e2 in visited_edges:
                                break
                            visited_edges.add(e2)
                            prev, cur = cur, nxt2
                            length += 1
                        runs.append(length)
            return intersections, (sum(runs) / max(1, len(runs)))

        # V2 must have significantly fewer intersections (deg>=3) and longer unbranched runs (>=3.0) than V1!
        for ratio in (0.33, 0.60):
            v1_ints, v1_runs = zip(*(_corridor_metrics(maze_engine.generate_maze(30, ratio, random.Random(20 + s))) for s in range(6)))
            v2_ints, v2_runs = zip(*(_corridor_metrics(maze_engine.generate_maze_v2(30, ratio, random.Random(20 + s))) for s in range(6)))
            mean_v1_i = sum(v1_ints) / len(v1_ints)
            mean_v2_i = sum(v2_ints) / len(v2_ints)
            mean_v1_r = sum(v1_runs) / len(v1_runs)
            mean_v2_r = sum(v2_runs) / len(v2_runs)
            self.assertLess(mean_v2_i, mean_v1_i * 0.78, f"V2 intersections {mean_v2_i:.1f} not much lower than V1 {mean_v1_i:.1f}")
            self.assertGreaterEqual(mean_v2_r, 3.0, f"V2 mean unbranched run {mean_v2_r:.2f} < 3.0")
            self.assertGreater(mean_v2_r, mean_v1_r, f"V2 run {mean_v2_r:.2f} should exceed V1 {mean_v1_r:.2f}")

        # V2 SPARSE must be genuinely sparser than V2 DENSE (fewer interior wall edges)
        sparse_edges = sum(_count_interior_wall_edges(maze_engine.generate_maze_v2(35, 0.33, random.Random(40 + s))) for s in range(6)) / 6
        dense_edges = sum(_count_interior_wall_edges(maze_engine.generate_maze_v2(35, 0.60, random.Random(40 + s))) for s in range(6)) / 6
        self.assertLess(sparse_edges, dense_edges - 5, f"V2 SPARSE ({sparse_edges:.1f}) should be sparser than V2 DENSE ({dense_edges:.1f})")

        # V2 across sizes/densities: 100% reachable, 100% outer-frame wall connected, ZERO 3x3 wide plazas!
        for idx, (size, density_mode) in enumerate(
            [(20, protocol.DENSITY_SPARSE), (25, protocol.DENSITY_DENSE), (35, protocol.DENSITY_SPARSE)]
        ):
            with self.subTest(size=size, density_mode=density_mode):
                settings = {
                    "gamemode": protocol.MODE_TILES,
                    "grid_size": size,
                    "density_mode": density_mode,
                    "duration_sec": 120,
                    "respawn_fruits": False,
                    "maze_gen": protocol.MAZE_GEN_V2,
                }
                match = maze_engine.MazeMatch(settings, _make_players(2), seed=800 + idx)
                self.assertEqual(len(_bfs_from(match.walls, (0, 0))), size * size)
                self.assertEqual(_count_3x3_open_plazas(match.walls), 0)

                adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
                segments: list[tuple[tuple[int, int], tuple[int, int]]] = []
                for y in range(size):
                    for x in range(size):
                        if y > 0 and (match.walls[y][x] & protocol.WALL_UP):
                            u, v = (x, y), (x + 1, y)
                            segments.append((u, v))
                            adj.setdefault(u, []).append(v)
                            adj.setdefault(v, []).append(u)
                        if x > 0 and (match.walls[y][x] & protocol.WALL_LEFT):
                            u, v = (x, y), (x, y + 1)
                            segments.append((u, v))
                            adj.setdefault(u, []).append(v)
                            adj.setdefault(v, []).append(u)
                bq = deque(v for v in adj if v[0] in (0, size) or v[1] in (0, size))
                conn = set(bq)
                while bq:
                    cur = bq.popleft()
                    for nxt in adj.get(cur, ()):
                        if nxt not in conn:
                            conn.add(nxt)
                            bq.append(nxt)
                detached = [seg for seg in segments if seg[0] not in conn or seg[1] not in conn]
                self.assertEqual(len(detached), 0)


class TilesColoringModeTests(unittest.TestCase):
    def test_initial_corners_permanent_painting_and_non_blocking_overlap(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 12,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 120,
            "respawn_fruits": False,
        }
        players = _make_players(4)
        match = maze_engine.MazeMatch(settings, players, seed=7)
        init_pkt = match.get_initial_payload()

        self.assertEqual(init_pkt["type"], "GAME_START")
        self.assertEqual(init_pkt["gamemode"], protocol.MODE_TILES)
        self.assertEqual(init_pkt["grid_size"], 12)
        self.assertIsNone(init_pkt["start_tile"])
        self.assertIsNone(init_pkt["exit_tile"])
        self.assertEqual(len(init_pkt["initial_painted"]), 4)

        p_states = {p["player_id"]: p for p in init_pkt["state"]["players"]}
        self.assertEqual(
            {(p["x"], p["y"]) for p in p_states.values()},
            {(0, 0), (11, 11), (11, 0), (0, 11)},
        )
        for pid in ("p0", "p1", "p2", "p3"):
            self.assertEqual(p_states[pid]["score"], 1)

        origin_pid = next(pid for pid, p in p_states.items() if (p["x"], p["y"]) == (0, 0))
        walker_pid = next(pid for pid in p_states if pid != origin_pid)
        walker_start = (p_states[walker_pid]["x"], p_states[walker_pid]["y"])

        # Out-of-bounds move from (0, 0) is rejected cleanly
        self.assertEqual(match.apply_move(origin_pid, "UP"), [])
        self.assertEqual(match.apply_move(origin_pid, "LEFT"), [])

        # Walk another player onto origin_pid's starting corner (0, 0): non-blocking overlap AND permanent color
        path_to_origin = _shortest_direction_path(match.walls, walker_start, (0, 0))
        for step in path_to_origin[:-1]:
            match.apply_move(walker_pid, step)
        score_before_last = {p["player_id"]: p["score"] for p in match.get_state_payload()["players"]}
        last_events = match.apply_move(walker_pid, path_to_origin[-1])

        # (0, 0) was already painted by origin_pid and corners have no initial fruits
        self.assertFalse(any(e["kind"] == "TILE_PAINTED" for e in last_events))
        after_states = {p["player_id"]: p for p in match.get_state_payload()["players"]}
        self.assertEqual((after_states[walker_pid]["x"], after_states[walker_pid]["y"]), (0, 0))
        self.assertEqual((after_states[origin_pid]["x"], after_states[origin_pid]["y"]), (0, 0))
        self.assertEqual(after_states[walker_pid]["score"], score_before_last[walker_pid])
        self.assertEqual(after_states[origin_pid]["score"], score_before_last[origin_pid])

    def test_fruit_area_scaling_and_player_count_points(self):
        # Verify points per fruit by player count: 2 -> 10, 3 -> 7, 4..6 -> 5
        expected_points = {2: 10, 3: 7, 4: 5, 5: 5, 6: 5}
        for p_count, pts in expected_points.items():
            with self.subTest(player_count=p_count):
                settings = {
                    "gamemode": protocol.MODE_TILES,
                    "grid_size": 20,
                    "density_mode": protocol.DENSITY_SPARSE,
                    "duration_sec": 120,
                    "respawn_fruits": False,
                }
                match = maze_engine.MazeMatch(settings, _make_players(p_count), seed=55)
                state = match.get_state_payload()
                # On 20x20 (area=400), initial_count == base == p_count
                self.assertEqual(len(state["fruits"]), p_count)

                target_fruit = state["fruits"][0]
                fx, fy, fid = target_fruit["x"], target_fruit["y"], target_fruit["id"]
                p0_start = next((p["x"], p["y"]) for p in state["players"] if p["player_id"] == "p0")
                path = _shortest_direction_path(match.walls, p0_start, (fx, fy))
                collected_evt = None
                for step in path:
                    evts = match.apply_move("p0", step)
                    for e in evts:
                        if e["kind"] == "FRUIT_COLLECTED" and e["fruit_id"] == fid:
                            collected_evt = e
                self.assertIsNotNone(collected_evt)
                self.assertEqual(collected_evt["points"], pts)
                self.assertEqual(collected_evt["slot"], 0)

        # Area scaling checks: 50x50 with 4 players -> round(4 * 2500 / 400) = 25; 100x100 -> capped at 50
        m50 = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_TILES, "grid_size": 50, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(4),
            seed=12,
        )
        self.assertEqual(len(m50.get_state_payload()["fruits"]), 25)

        m100 = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_TILES, "grid_size": 100, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(4),
            seed=12,
        )
        self.assertEqual(len(m100.get_state_payload()["fruits"]), 50)

    def test_tiles_dice_pattern_spawns_1_to_6_and_rejects_7(self):
        size = 25
        r = b = size - 1
        mx = my = size // 2
        expected = {
            1: [(mx, my)],
            2: [(0, 0), (r, b)],
            3: [(0, 0), (mx, my), (r, b)],
            4: [(0, 0), (r, b), (r, 0), (0, b)],
            5: [(0, 0), (r, b), (r, 0), (0, b), (mx, my)],
            6: [(0, 0), (0, my), (0, b), (r, 0), (r, my), (r, b)],
        }
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": size,
            "density_mode": protocol.DENSITY_SPARSE,
            "duration_sec": 120,
            "respawn_fruits": False,
        }
        for count, coords in expected.items():
            with self.subTest(player_count=count):
                match = maze_engine.MazeMatch(settings, _make_players(count), seed=200 + count)
                state = match.get_state_payload()
                actual = [(p["x"], p["y"]) for p in state["players"]]
                self.assertEqual(len(actual), count)
                self.assertEqual(set(actual), set(coords))
                fruit_coords = {(f["x"], f["y"]) for f in state["fruits"]}
                for spawn in coords:
                    self.assertNotIn(spawn, fruit_coords)

        # Across multiple seeds on 3-player matches, center spawn (mx, my) rotates across slots instead of locking to slot 1
        center_slots = {
            next(p["slot"] for p in maze_engine.MazeMatch(settings, _make_players(3), seed=300 + s).get_state_payload()["players"] if (p["x"], p["y"]) == (mx, my))
            for s in range(12)
        }
        self.assertGreater(len(center_slots), 1)

        with self.assertRaises(ValueError):
            maze_engine.MazeMatch(settings, _make_players(7), seed=207)

    def test_pre_match_countdown_freezes_moves_and_offsets_timers_and_waves(self):
        tiles_settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 12,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 60,
            "respawn_fruits": True,
            "respawn_interval_sec": 20,
            "fruits_per_wave": 1,
            "max_waves": 5,
        }
        match = maze_engine.MazeMatch(tiles_settings, _make_players(2), seed=42, countdown_sec=3.0)
        match.walls = [[0] * 12 for _ in range(12)]
        t0 = match.start_time

        init_pkt = match.get_initial_payload()
        self.assertEqual(init_pkt["countdown_sec"], 3.0)
        self.assertEqual(init_pkt["state"]["countdown_sec"], 3.0)
        self.assertEqual(init_pkt["state"]["remaining_sec"], 60.0)
        self.assertEqual(init_pkt["state"]["elapsed_ms"], 0)
        p0_init = next((p["x"], p["y"]) for p in init_pkt["state"]["players"] if p["player_id"] == "p0")
        open_dir = "RIGHT" if p0_init[0] == 0 else "LEFT"

        # Frozen during countdown
        self.assertEqual(match.apply_move("p0", open_dir, now=t0 + 1.5), [])
        st_mid = match.get_state_payload()
        self.assertEqual(st_mid["countdown_sec"], 1.5)
        self.assertEqual(st_mid["remaining_sec"], 60.0)
        self.assertEqual(st_mid["elapsed_ms"], 0)
        p0 = next(p for p in st_mid["players"] if p["player_id"] == "p0")
        self.assertEqual((p0["x"], p0["y"]), p0_init)

        # Still frozen at 2.95s
        self.assertEqual(match.apply_move("p0", open_dir, now=t0 + 2.95), [])

        # Unlocked at t0 + 3.0s
        evts = match.apply_move("p0", open_dir, now=t0 + 3.0)
        self.assertTrue(any(e["kind"] == "TILE_PAINTED" for e in evts))
        st_go = match.get_state_payload()
        self.assertEqual(st_go["countdown_sec"], 0.0)
        self.assertEqual(st_go["remaining_sec"], 60.0)
        self.assertEqual(st_go["elapsed_ms"], 0)

        # At t0 + 20.0s (17s of play), wave 1 must NOT have spawned yet (duration=60, interval=20 -> 2 reachable waves)
        self.assertEqual(match.tick(now=t0 + 20.0), [])
        self.assertEqual(match.get_state_payload()["waves_left"], 2)
        self.assertEqual(match.get_state_payload()["remaining_sec"], 43.0)
        self.assertEqual(match.get_state_payload()["elapsed_ms"], 17000)

        # At t0 + 23.0s (20s of play), wave 1 spawns
        wave_evts = match.tick(now=t0 + 23.0)
        self.assertTrue(any(e["kind"] == "FRUIT_SPAWNED" for e in wave_evts))
        self.assertEqual(match.get_state_payload()["waves_left"], 1)

        # Escape Master: escape_ms excludes 3.0s countdown
        esc_settings = {
            "gamemode": protocol.MODE_ESCAPE,
            "grid_size": 12,
            "density_mode": protocol.DENSITY_SPARSE,
            "duration_sec": 60,
        }
        esc = maze_engine.MazeMatch(esc_settings, _make_players(2), seed=43, countdown_sec=3.0)
        et0 = esc.start_time
        init_esc = esc.get_initial_payload()
        path = _shortest_direction_path(esc.walls, tuple(init_esc["start_tile"]), tuple(init_esc["exit_tile"]))
        self.assertEqual(esc.apply_move("p0", path[0], now=et0 + 2.0), [])
        for step in path[:-1]:
            esc.apply_move("p0", step, now=et0 + 3.5)
        finish_evts = esc.apply_move("p0", path[-1], now=et0 + 5.25)
        self.assertEqual(finish_evts[0]["kind"], "PLAYER_ESCAPED")
        self.assertEqual(finish_evts[0]["escape_ms"], 2250)

    def test_early_end_board_cleared_without_respawn(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 75,
            "duration_sec": 180,
            "respawn_fruits": False,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=99)
        t0 = match.start_time

        # Tour every reachable floor cell with p0 so all tiles are painted and all initial fruits collected
        reachable = list(_bfs_from(match.walls, (0, 0)).keys())
        cur = next((p["x"], p["y"]) for p in match.get_state_payload()["players"] if p["player_id"] == "p0")
        for target in reachable:
            if match.finished:
                break
            for step in _shortest_direction_path(match.walls, cur, target):
                match.apply_move("p0", step, now=t0 + 5.0)
                if match.finished:
                    break
            st = {p["player_id"]: p for p in match.get_state_payload()["players"]}
            cur = (st["p0"]["x"], st["p0"]["y"])

        state = match.get_state_payload()
        self.assertTrue(state["finished"])
        self.assertEqual(state["finish_reason"], "BOARD_CLEARED")
        self.assertEqual(state["unpainted_left"], 0)
        self.assertEqual(state["fruits"], [])

        game_over = match.get_game_over_payload()
        self.assertEqual(game_over["type"], "GAME_OVER")
        self.assertEqual(game_over["reason"], "BOARD_CLEARED")
        self.assertEqual(game_over["leaderboard"][0]["player_id"], "p0")
        self.assertEqual(game_over["leaderboard"][0]["rank"], 1)
        self.assertGreater(game_over["leaderboard"][0]["score"], game_over["leaderboard"][1]["score"])

    def test_five_wave_fruit_respawn_blocks_early_end_until_final_wave_cleared(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 75,
            "duration_sec": 180,
            "respawn_fruits": True,
            "respawn_interval_sec": 20,
            "fruits_per_wave": 2,
            "max_waves": 5,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=123)
        t0 = match.start_time
        self.assertEqual(match.get_state_payload()["waves_left"], 5)

        # Paint every floor tile and eat every initial fruit at t0 + 5s (before wave 1)
        reachable = list(_bfs_from(match.walls, (0, 0)).keys())
        cur = next((p["x"], p["y"]) for p in match.get_state_payload()["players"] if p["player_id"] == "p0")
        for target in reachable:
            for step in _shortest_direction_path(match.walls, cur, target):
                match.apply_move("p0", step, now=t0 + 5.0)
            st = {p["player_id"]: p for p in match.get_state_payload()["players"]}
            cur = (st["p0"]["x"], st["p0"]["y"])

        # All tiles painted and 0 active fruits, MUST NOT end early because 5 waves remain
        mid_state = match.get_state_payload()
        self.assertEqual(mid_state["unpainted_left"], 0)
        self.assertEqual(mid_state["fruits"], [])
        self.assertEqual(mid_state["waves_left"], 5)
        self.assertFalse(mid_state["finished"])

        # Spawn and collect all 5 waves (even on already-painted floor tiles)
        for wave_idx in range(1, 6):
            wave_time = t0 + wave_idx * 20.0
            evts = match.tick(now=wave_time)
            spawned = [e for e in evts if e["kind"] == "FRUIT_SPAWNED"]
            self.assertEqual(len(spawned), 2)
            self.assertEqual(match.get_state_payload()["waves_left"], 5 - wave_idx)
            self.assertFalse(match.finished)

            for sf in spawned:
                goal = (sf["x"], sf["y"])
                for step in _shortest_direction_path(match.walls, cur, goal):
                    match.apply_move("p0", step, now=wave_time + 1.0)
                st = {p["player_id"]: p for p in match.get_state_payload()["players"]}
                cur = (st["p0"]["x"], st["p0"]["y"])

        # Immediately after the last fruit of wave 5 is collected, match ends with BOARD_CLEARED
        final_state = match.get_state_payload()
        self.assertTrue(final_state["finished"])
        self.assertEqual(final_state["finish_reason"], "BOARD_CLEARED")
        self.assertEqual(final_state["waves_left"], 0)
        self.assertEqual(final_state["fruits"], [])

    def test_respawn_fruit_waves_sample_uniformly_across_claimed_and_unclaimed_tiles(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_SPARSE,
            "duration_sec": 120,
            "respawn_fruits": True,
            "respawn_interval_sec": 10,
            "fruits_per_wave": 10,
            "max_waves": 5,
        }
        on_painted = 0
        on_unpainted = 0
        for seed in range(1, 6):
            match = maze_engine.MazeMatch(settings, _make_players(2), seed=seed)
            # Initial t=0 fruits must not land on player spawn coordinates
            spawn_coords = {(p.x, p.y) for p in match.players}
            for pos in match.fruits:
                self.assertNotIn(pos, spawn_coords)

            # Paint half the board while leaving half unpainted
            for pos in match.floor_tiles[:50]:
                match.painted[pos] = 0
            evts = match.tick(now=match.start_time + 10.0)
            spawned = [(e["x"], e["y"]) for e in evts if e["kind"] == "FRUIT_SPAWNED"]
            self.assertEqual(len(spawned), 10)
            for pos in spawned:
                if pos in match.painted:
                    on_painted += 1
                else:
                    on_unpainted += 1

        # With 50% painted and 50 spawned fruits, both pools must receive substantial spawns
        self.assertGreater(on_painted, 5)
        self.assertGreater(on_unpainted, 5)

    def test_tiles_coloring_clamps_unreachable_waves_and_finishes_board_cleared(self):
        # Case 1: interval >= duration -> 0 reachable waves, ends immediately when board & initial fruits cleared
        zero_wave_settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 60,
            "respawn_fruits": True,
            "respawn_interval_sec": 60,
            "fruits_per_wave": 1,
            "max_waves": 5,
        }
        m_zero = maze_engine.MazeMatch(zero_wave_settings, _make_players(2), seed=401)
        self.assertEqual(m_zero.max_waves, 0)
        self.assertEqual(m_zero.get_state_payload()["waves_left"], 0)
        m_zero.fruits.clear()
        for pos in m_zero.floor_tiles:
            m_zero.painted[pos] = 0
        # Calling tick() when all tiles painted, no fruits, 0 waves left finishes with BOARD_CLEARED
        m_zero.tick(now=m_zero.start_time + 5.0)
        self.assertTrue(m_zero.finished)
        self.assertEqual(m_zero.finish_reason, "BOARD_CLEARED")

        # Case 2: duration=60, interval=25 -> only 2 reachable waves (25s, 50s); clears immediately after wave 2
        two_wave_settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 60,
            "respawn_fruits": True,
            "respawn_interval_sec": 25,
            "fruits_per_wave": 1,
            "max_waves": 5,
        }
        m_two = maze_engine.MazeMatch(two_wave_settings, _make_players(2), seed=402)
        self.assertEqual(m_two.max_waves, 2)
        t0 = m_two.start_time
        m_two.fruits.clear()
        for pos in m_two.floor_tiles:
            m_two.painted[pos] = 0
        m_two.tick(now=t0 + 10.0)
        self.assertFalse(m_two.finished)

        for wave_num in (1, 2):
            wt = t0 + wave_num * 25.0
            evts = m_two.tick(now=wt)
            sf = next(e for e in evts if e["kind"] == "FRUIT_SPAWNED")
            p0 = next(p for p in m_two.players if p.player_id == "p0")
            for step in _shortest_direction_path(m_two.walls, (p0.x, p0.y), (sf["x"], sf["y"])):
                m_two.apply_move("p0", step, now=wt + 1.0)
        self.assertTrue(m_two.finished)
        self.assertEqual(m_two.finish_reason, "BOARD_CLEARED")
        self.assertEqual(m_two.get_state_payload()["waves_left"], 0)

        # Case 3: remove_player() also re-evaluates BOARD_CLEARED cleanly
        m_rem = maze_engine.MazeMatch(zero_wave_settings, _make_players(2), seed=403)
        m_rem.fruits.clear()
        for pos in m_rem.floor_tiles:
            m_rem.painted[pos] = 0
        m_rem.remove_player("p1")
        self.assertTrue(m_rem.finished)
        self.assertEqual(m_rem.finish_reason, "BOARD_CLEARED")

    def test_unplayable_coming_soon_gamemodes_raise_value_error(self):
        for mode in (protocol.MODE_BULLET, protocol.MODE_HIDE, protocol.MODE_GROUND):
            with self.subTest(gamemode=mode):
                settings = {
                    "gamemode": mode,
                    "grid_size": 20,
                    "density_mode": protocol.DENSITY_SPARSE,
                    "duration_sec": 120,
                }
                with self.assertRaises(ValueError):
                    maze_engine.MazeMatch(settings, _make_players(2), seed=404)

    def test_takeover_tiles_true_steals_opponent_tiles_emits_delta_and_noop_on_own_tile(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 120,
            "respawn_fruits": False,
            "takeover_tiles": True,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=510)
        match.walls = [[0] * 10 for _ in range(10)]
        match.fruits.clear()
        match.painted.clear()

        p0 = next(p for p in match.players if p.player_id == "p0")
        p1 = next(p for p in match.players if p.player_id == "p1")
        p0.x, p0.y, p0.score = 0, 0, 1
        p1.x, p1.y, p1.score = 2, 0, 1
        match.painted[(0, 0)] = p0.slot
        match.painted[(2, 0)] = p1.slot

        init_pkt = match.get_initial_payload()
        self.assertIs(init_pkt["takeover_tiles"], True)

        # p0 moves RIGHT onto unpainted (1, 0): paints it, +1 score
        ev_paint = match.apply_move("p0", "RIGHT")
        self.assertEqual(match.painted[(1, 0)], p0.slot)
        self.assertEqual(p0.score, 2)
        self.assertEqual(p1.score, 1)
        self.assertTrue(any(e["kind"] == "TILE_PAINTED" and (e["x"], e["y"]) == (1, 0) and e["slot"] == p0.slot for e in ev_paint))

        # p0 moves LEFT back onto own tile (0, 0): no-op, no score change, no TILE_PAINTED
        ev_own = match.apply_move("p0", "LEFT")
        self.assertEqual(p0.score, 2)
        self.assertEqual(p1.score, 1)
        self.assertFalse(any(e["kind"] == "TILE_PAINTED" for e in ev_own))

        # p0 moves RIGHT to (1, 0) (own), then RIGHT to (2, 0) (p1's tile): steals it!
        match.apply_move("p0", "RIGHT")
        ev_steal = match.apply_move("p0", "RIGHT")
        self.assertEqual(match.painted[(2, 0)], p0.slot)
        self.assertEqual(p0.score, 3)
        self.assertEqual(p1.score, 0)
        steal_evts = [e for e in ev_steal if e["kind"] == "TILE_PAINTED"]
        self.assertEqual(len(steal_evts), 1)
        self.assertEqual((steal_evts[0]["x"], steal_evts[0]["y"]), (2, 0))
        self.assertEqual(steal_evts[0]["slot"], p0.slot)
        self.assertEqual(steal_evts[0]["prev_slot"], p1.slot)

        # Stealing another tile from a 0-score victim clamps victim score at >= 0
        match.painted[(3, 0)] = p1.slot
        ev_clamp = match.apply_move("p0", "RIGHT")
        self.assertEqual(match.painted[(3, 0)], p0.slot)
        self.assertEqual(p0.score, 4)
        self.assertEqual(p1.score, 0)
        self.assertTrue(any(e["kind"] == "TILE_PAINTED" and (e["x"], e["y"]) == (3, 0) and e["slot"] == p0.slot for e in ev_clamp))

    def test_takeover_tiles_true_does_not_end_on_board_cleared_only_time_up(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 60,
            "respawn_fruits": False,
            "takeover_tiles": True,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=511)
        match.walls = [[0] * 10 for _ in range(10)]
        match.fruits.clear()
        t0 = match.start_time

        # Paint every tile except (1, 0)
        for pos in match.floor_tiles:
            if pos != (1, 0):
                match.painted[pos] = 1
        p0 = next(p for p in match.players if p.player_id == "p0")
        p0.x, p0.y = 0, 0

        # Painting the very last unpainted tile with 0 fruits & 0 waves left MUST NOT end early
        match.apply_move("p0", "RIGHT", now=t0 + 10.0)
        st = match.get_state_payload()
        self.assertEqual(st["unpainted_left"], 0)
        self.assertEqual(st["fruits"], [])
        self.assertEqual(st["waves_left"], 0)
        self.assertFalse(match.finished)
        self.assertIsNone(match.finish_reason)

        # Mid-match tick also keeps match running
        match.tick(now=t0 + 30.0)
        self.assertFalse(match.finished)

        # Only TIME_UP ends the match
        match.tick(now=t0 + 60.0)
        self.assertTrue(match.finished)
        self.assertEqual(match.finish_reason, "TIME_UP")

    def test_takeover_tiles_false_preserves_no_steal_and_board_cleared_end(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 10,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 60,
            "respawn_fruits": False,
            "takeover_tiles": False,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=512)
        match.walls = [[0] * 10 for _ in range(10)]
        match.fruits.clear()
        t0 = match.start_time

        self.assertIs(match.get_initial_payload()["takeover_tiles"], False)

        p0 = next(p for p in match.players if p.player_id == "p0")
        p1 = next(p for p in match.players if p.player_id == "p1")
        p0.x, p0.y, p0.score = 0, 0, 1
        p1.x, p1.y, p1.score = 1, 0, 1
        match.painted.clear()
        match.painted[(0, 0)] = p0.slot
        match.painted[(1, 0)] = p1.slot

        # Stepping on p1's tile does NOT steal it
        ev = match.apply_move("p0", "RIGHT", now=t0 + 5.0)
        self.assertEqual(match.painted[(1, 0)], p1.slot)
        self.assertEqual(p0.score, 1)
        self.assertEqual(p1.score, 1)
        self.assertFalse(any(e["kind"] == "TILE_PAINTED" for e in ev))

        # Painting the last unpainted tile still ends immediately with BOARD_CLEARED
        for pos in match.floor_tiles:
            if pos != (2, 0):
                match.painted[pos] = p1.slot
        match.apply_move("p0", "RIGHT", now=t0 + 6.0)
        self.assertTrue(match.finished)
        self.assertEqual(match.finish_reason, "BOARD_CLEARED")


class EscapeMasterModeTests(unittest.TestCase):
    def test_escape_master_opposite_quadrant_exit_timer_ranking_and_all_escaped(self):
        settings = {
            "gamemode": protocol.MODE_ESCAPE,
            "grid_size": 20,
            "density_mode": protocol.DENSITY_DENSE,
            "duration_sec": 120,
        }
        players = _make_players(3)
        match = maze_engine.MazeMatch(settings, players, seed=321)
        t0 = match.start_time
        init_pkt = match.get_initial_payload()

        start_tile = tuple(init_pkt["start_tile"])
        exit_tile = tuple(init_pkt["exit_tile"])
        corners = {(0, 0), (19, 0), (0, 19), (19, 19)}
        self.assertIn(start_tile, corners)
        self.assertNotEqual(start_tile, exit_tile)
        self.assertTrue(0 <= exit_tile[0] < 20 and 0 <= exit_tile[1] < 20)

        # Verify exit_tile is in the opposite quadrant and maximizes BFS shortest-path distance there
        sx, sy = start_tile
        ex, ey = exit_tile
        if sx == 0:
            self.assertGreaterEqual(ex, 10)
        else:
            self.assertLess(ex, 10)
        if sy == 0:
            self.assertGreaterEqual(ey, 10)
        else:
            self.assertLess(ey, 10)

        dists = _bfs_from(match.walls, start_tile)
        opp_quadrant_dists = [
            d
            for (x, y), d in dists.items()
            if ((x >= 10) if sx == 0 else (x < 10))
            and ((y >= 10) if sy == 0 else (y < 10))
        ]
        self.assertEqual(dists[exit_tile], max(opp_quadrant_dists))

        # All 3 players spawn together on start_tile
        for p in init_pkt["state"]["players"]:
            self.assertEqual((p["x"], p["y"]), start_tile)
            self.assertFalse(p["escaped"])
            self.assertIsNone(p["escape_ms"])

        path = _shortest_direction_path(match.walls, start_tile, exit_tile)

        # Bob (p1) escapes fastest at 3.450s
        for step in path[:-1]:
            match.apply_move("p1", step, now=t0 + 2.0)
        evts_p1 = match.apply_move("p1", path[-1], now=t0 + 3.45)
        self.assertEqual(len(evts_p1), 1)
        self.assertEqual(evts_p1[0]["kind"], "PLAYER_ESCAPED")
        self.assertEqual(evts_p1[0]["player_id"], "p1")
        self.assertEqual(evts_p1[0]["escape_ms"], 3450)
        self.assertFalse(match.finished)

        # Escaped player ignores all further move commands
        for dir_name in protocol.DIRECTIONS:
            self.assertEqual(match.apply_move("p1", dir_name, now=t0 + 4.0), [])
        p1_after = next(p for p in match.get_state_payload()["players"] if p["player_id"] == "p1")
        self.assertEqual((p1_after["x"], p1_after["y"]), exit_tile)

        # Alice (p0) escapes second at 6.100s
        for step in path:
            match.apply_move("p0", step, now=t0 + 6.1)
        self.assertFalse(match.finished)

        # Charlie (p2) escapes third at 8.900s -> triggers ALL_ESCAPED immediately
        for step in path:
            match.apply_move("p2", step, now=t0 + 8.9)
        self.assertTrue(match.finished)
        self.assertEqual(match.finish_reason, "ALL_ESCAPED")

        board = match.get_game_over_payload()["leaderboard"]
        self.assertEqual([row["player_id"] for row in board], ["p1", "p0", "p2"])
        self.assertEqual([row["escape_ms"] for row in board], [3450, 6100, 8900])
        self.assertEqual([row["rank"] for row in board], [1, 2, 3])

    def test_escape_master_time_up_places_dnf_players_after_escaped_players(self):
        settings = {
            "gamemode": protocol.MODE_ESCAPE,
            "grid_size": 20,
            "density_mode": protocol.DENSITY_SPARSE,
            "duration_sec": 60,
        }
        match = maze_engine.MazeMatch(settings, _make_players(3), seed=777)
        t0 = match.start_time
        init_pkt = match.get_initial_payload()
        path = _shortest_direction_path(
            match.walls,
            tuple(init_pkt["start_tile"]),
            tuple(init_pkt["exit_tile"]),
        )

        # Only Charlie (p2) escapes before time runs out
        for step in path:
            match.apply_move("p2", step, now=t0 + 12.25)
        self.assertFalse(match.finished)

        # Countdown hits 0
        match.tick(now=t0 + 60.0)
        state = match.get_state_payload()
        self.assertTrue(state["finished"])
        self.assertEqual(state["finish_reason"], "TIME_UP")
        self.assertEqual(state["remaining_sec"], 0.0)

        game_over = match.get_game_over_payload()
        self.assertEqual(game_over["reason"], "TIME_UP")
        board = game_over["leaderboard"]
        self.assertEqual(board[0]["player_id"], "p2")
        self.assertTrue(board[0]["escaped"])
        self.assertEqual(board[0]["escape_ms"], 12250)
        for dnf_row in board[1:]:
            self.assertFalse(dnf_row["escaped"])
            self.assertIsNone(dnf_row["escape_ms"])

    def test_escape_master_remove_player_allows_remaining_player_to_finish_match(self):
        settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_ESCAPE, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=77)
        init_pkt = match.get_initial_payload()
        path = _shortest_direction_path(match.walls, tuple(init_pkt["start_tile"]), tuple(init_pkt["exit_tile"]))

        # Player 1 ("p1") disconnects BEFORE Player 0 ("p0") reaches the exit (Finding 1 regression test)
        self.assertTrue(match.remove_player("p1"))
        self.assertFalse(match.finished)

        # Player 0 ("p0") now reaches the exit -> match MUST finish immediately with ALL_ESCAPED
        t0 = match.start_time
        for step in path:
            match.apply_move("p0", step, now=t0 + 4.5)
        self.assertTrue(match.finished)
        self.assertEqual(match.finish_reason, "ALL_ESCAPED")

    def test_remove_player_preserves_already_escaped_player_on_final_leaderboard(self):
        settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_ESCAPE, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        match = maze_engine.MazeMatch(settings, _make_players(3), seed=88)
        t0 = match.start_time
        init_pkt = match.get_initial_payload()
        path = _shortest_direction_path(match.walls, tuple(init_pkt["start_tile"]), tuple(init_pkt["exit_tile"]))

        for step_idx, step in enumerate(path):
            match.apply_move("p1", step, now=t0 + 1.0 + step_idx * 0.1)
        self.assertFalse(match.finished)

        # Escaped p1 disconnects while spectating p0 and p2
        self.assertTrue(match.remove_player("p1"))

        for step_idx, step in enumerate(path):
            match.apply_move("p0", step, now=t0 + 10.0 + step_idx * 0.1)
            match.apply_move("p2", step, now=t0 + 15.0 + step_idx * 0.1)
        self.assertTrue(match.finished)
        board = match.get_game_over_payload()["leaderboard"]
        self.assertEqual(board[0]["player_id"], "p1")
        self.assertTrue(board[0]["escaped"])

    def test_per_player_move_rate_cap_allows_corner_burst_but_blocks_macro_flood(self):
        settings = {
            "gamemode": protocol.MODE_TILES,
            "grid_size": 30,
            "density_mode": protocol.DENSITY_CUSTOM,
            "custom_density": 5,
            "duration_sec": 120,
            "respawn_fruits": False,
        }
        match = maze_engine.MazeMatch(settings, _make_players(2), seed=19)
        match.walls = [[0] * 30 for _ in range(30)]
        p0_obj = next(p for p in match.players if p.player_id == "p0")
        p0_obj.x, p0_obj.y = 0, 0
        t0 = match.start_time

        # Fast human 2-key corner tap (15ms apart) is NOT dropped
        match.apply_move("p0", "RIGHT", now=t0 + 0.010, enforce_cooldown=True)
        match.apply_move("p0", "DOWN", now=t0 + 0.025, enforce_cooldown=True)
        p0 = next(p for p in match.get_state_payload()["players"] if p["player_id"] == "p0")
        self.assertEqual((p0["x"], p0["y"]), (1, 1))

        # Macro flooding 25 RIGHT commands within 0.10s is capped instead of teleporting across board
        for i in range(25):
            match.apply_move("p0", "RIGHT", now=t0 + 0.030 + i * 0.004, enforce_cooldown=True)
        p0_after = next(p for p in match.get_state_payload()["players"] if p["player_id"] == "p0")
        self.assertLessEqual(p0_after["x"], 6)

    def test_escape_master_supports_9_players_and_rejects_10(self):
        settings = {
            "gamemode": protocol.MODE_ESCAPE,
            "grid_size": 20,
            "density_mode": protocol.DENSITY_SPARSE,
            "duration_sec": 120,
        }
        match = maze_engine.MazeMatch(settings, _make_players(9), seed=909)
        init_pkt = match.get_initial_payload()
        self.assertEqual(len(init_pkt["state"]["players"]), 9)
        start_tile = tuple(init_pkt["start_tile"])
        for p in init_pkt["state"]["players"]:
            self.assertEqual((p["x"], p["y"]), start_tile)

        with self.assertRaises(ValueError):
            maze_engine.MazeMatch(settings, _make_players(10), seed=910)

    def test_tied_scores_and_escape_times_share_competition_rank(self):
        tiles_match = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_TILES, "grid_size": 12, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(3),
            seed=501,
        )
        # Force a 1st-place tie between Alice (p0) and Charlie (p2) at 42 pts, Bob (p1) at 10 pts
        for p in tiles_match.players:
            p.score = 42 if p.player_id in ("p0", "p2") else 10
        board = tiles_match.get_game_over_payload()["leaderboard"]
        self.assertEqual([r["rank"] for r in board], [1, 1, 3])

        esc_match = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_ESCAPE, "grid_size": 12, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(3),
            seed=502,
        )
        esc_match.players[0].escaped = True
        esc_match.players[0].escape_ms = 5000
        esc_match.players[2].escaped = True
        esc_match.players[2].escape_ms = 5000
        esc_board = esc_match.get_game_over_payload()["leaderboard"]
        self.assertEqual([r["rank"] for r in esc_board], [1, 1, 3])

    def test_wall_bumps_do_not_consume_move_rate_limit_tokens(self):
        match = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_TILES, "grid_size": 10, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(2),
            seed=503,
        )
        match.walls = [[0] * 10 for _ in range(10)]
        p0 = next(p for p in match.players if p.player_id == "p0")
        p0.x, p0.y = 0, 0
        t0 = match.start_time

        # Bump outer UP/LEFT boundary 4 times in 4ms -> must NOT spend any of the 3 burst tokens
        for i in range(4):
            self.assertEqual(match.apply_move("p0", "UP", now=t0 + 0.001 * (i + 1), enforce_cooldown=True), [])

        # All 6 burst tokens remain available for 6 immediate valid RIGHT steps; 7th is rate-limited
        for i in range(6):
            match.apply_move("p0", "RIGHT", now=t0 + 0.006 + 0.001 * i, enforce_cooldown=True)
        self.assertEqual((p0.x, p0.y), (6, 0))
        match.apply_move("p0", "RIGHT", now=t0 + 0.012, enforce_cooldown=True)
        self.assertEqual((p0.x, p0.y), (6, 0))

    def test_move_token_bucket_burst_cap_6_accepts_5_move_jitter_burst_without_drops(self):
        match = maze_engine.MazeMatch(
            {"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
            _make_players(2),
            seed=504,
        )
        match.walls = [[0] * 20 for _ in range(20)]
        p0 = next(p for p in match.players if p.player_id == "p0")
        p0.x, p0.y = 0, 0
        self.assertAlmostEqual(p0.move_tokens, 6.0, places=5)
        t0 = match.start_time

        # A 5-move relay jitter burst arriving within 5ms must execute with 0 drops
        for i in range(5):
            match.apply_move("p0", "RIGHT", now=t0 + 0.001 * (i + 1), enforce_cooldown=True)
        self.assertEqual((p0.x, p0.y), (5, 0))

        # After 1.0s idle, bucket refills at 15/s capped at 6.0 (allows 6 rapid steps, blocks 7th)
        for i in range(7):
            match.apply_move("p0", "RIGHT", now=t0 + 1.100 + 0.001 * i, enforce_cooldown=True)
        self.assertEqual((p0.x, p0.y), (11, 0))


if __name__ == "__main__":
    unittest.main()
