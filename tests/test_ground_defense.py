"""TDD test suite and 120-unit performance benchmark for Ground Defense co-op PvE engine."""
from __future__ import annotations

from collections import deque
import math
import time
import unittest
from unittest import mock

import ground_defense_engine as gd
import protocol


def _make_players(count: int = 2) -> list[dict]:
    names = ["Alice", "Bob", "Cara", "Dan", "Eve", "Frank", "Grace", "Heidi", "Ivan"]
    return [{"player_id": f"p{i+1}", "username": names[i], "slot": i} for i in range(count)]


def _bfs(walls: list[list[int]], start: tuple[int, int]) -> dict[tuple[int, int], int]:
    n = len(walls)
    dist = {start: 0}
    q = deque([start])
    while q:
        x, y = q.popleft()
        mask = walls[y][x]
        for d, (dx, dy) in protocol.DIRECTIONS.items():
            if mask & protocol.DIR_WALL_BITS[d]:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < n and 0 <= ny < n and (nx, ny) not in dist:
                dist[(nx, ny)] = dist[(x, y)] + 1
                q.append((nx, ny))
    return dist


def _gd_settings(
    grid_size: int = 35,
    difficulty: str = protocol.GD_DIFF_MEDIUM,
    density_mode: str = protocol.DENSITY_SPARSE,
    neutral_pois: int = 5,
    maze_gen: str = protocol.MAZE_GEN_V1,
) -> dict:
    return protocol.validate_lobby_settings(
        {
            "gamemode": protocol.MODE_GROUND,
            "grid_size": grid_size,
            "density_mode": density_mode,
            "gd_difficulty": difficulty,
            "gd_neutral_pois": neutral_pois,
            "maze_gen": maze_gen,
        },
        dev_mode=(grid_size > 50 or density_mode == protocol.DENSITY_CUSTOM or maze_gen == protocol.MAZE_GEN_V2),
    )


class GroundDefenseMazeGeneratorTests(unittest.TestCase):
    def test_non_mirrored_v1_default_and_v2_experimental_mazes_fair_corner_spread(self) -> None:
        # Easy (3 Ally, 1 Enemy) & Medium (3 Ally, 2 Enemy) use non-mirrored V1 default (V2-EXP in dev mode) with <=50% corner spread
        cases = [
            (35, protocol.DENSITY_SPARSE, protocol.GD_DIFF_EASY, 5, protocol.MAZE_GEN_V1),
            (40, protocol.DENSITY_SPARSE, protocol.GD_DIFF_MEDIUM, 5, protocol.MAZE_GEN_V1),
            (40, protocol.DENSITY_DENSE, protocol.GD_DIFF_MEDIUM, 6, protocol.MAZE_GEN_V2),
            (50, protocol.DENSITY_DENSE, protocol.GD_DIFF_EASY, 3, protocol.MAZE_GEN_V2),
        ]
        saw_non_mirrored = False
        for idx, (size, density, diff, n_stray, mgen) in enumerate(cases):
            with self.subTest(size=size, density=density, diff=diff, n_stray=n_stray, maze_gen=mgen):
                match = gd.GroundDefenseMatch(
                    _gd_settings(size, diff, density, n_stray, maze_gen=mgen),
                    _make_players(2),
                    seed=100 + idx,
                )
                n = match.width
                mid = n // 2
                lo, hi = 2, n - 3
                self.assertEqual(n, size)
                self.assertEqual(match.maze_kind, "V2-EXP" if mgen == protocol.MAZE_GEN_V2 else "V1-ASYM")

                expected_enemy = 1 if diff == protocol.GD_DIFF_EASY else 2
                self.assertEqual(len(match.pois), 1 + 3 + expected_enemy + n_stray)

                # Wall symmetry invariant across adjacent borders
                for y in range(n):
                    for x in range(n):
                        if x + 1 < n:
                            self.assertEqual(
                                bool(match.walls[y][x] & protocol.WALL_RIGHT),
                                bool(match.walls[y][x + 1] & protocol.WALL_LEFT),
                            )
                        if y + 1 < n:
                            self.assertEqual(
                                bool(match.walls[y][x] & protocol.WALL_DOWN),
                                bool(match.walls[y + 1][x] & protocol.WALL_UP),
                            )

                # Non-mirrored check across left/right halves
                for y in range(1, mid):
                    for x in range(1, mid):
                        if bool(match.walls[y][x] & protocol.WALL_RIGHT) != bool(match.walls[y][n - 1 - x] & protocol.WALL_LEFT):
                            saw_non_mirrored = True
                            break
                    if saw_non_mirrored:
                        break

                # 100% of n^2 cells are reachable; Center POI strictly fixed at (mid, mid)
                center_poi = next(p for p in match.pois if p.is_center)
                self.assertEqual((center_poi.x, center_poi.y), (mid, mid))
                self.assertEqual(center_poi.span, 5)
                dists = _bfs(match.walls, (center_poi.x, center_poi.y))
                self.assertEqual(len(dists), n * n)

                # Center 5x5 room and all 3x3 POI rooms have zero interior walls & non-overlapping zones
                seen_zone_tiles: set[tuple[int, int]] = set()
                for poi in match.pois:
                    half = poi.span // 2
                    for ty in range(poi.y - half, poi.y + half + 1):
                        for tx in range(poi.x - half, poi.x + half + 1):
                            self.assertNotIn((tx, ty), seen_zone_tiles, f"Overlapping POI zone at {(tx, ty)}")
                            seen_zone_tiles.add((tx, ty))
                            if tx + 1 <= poi.x + half:
                                self.assertFalse(match.walls[ty][tx] & protocol.WALL_RIGHT)
                            if ty + 1 <= poi.y + half:
                                self.assertFalse(match.walls[ty][tx] & protocol.WALL_DOWN)

                # Center-to-4-corner distances stay roughly fair (<= 50% spread: max <= 1.5 * min)
                corner_dists = [dists[(lo, lo)], dists[(hi, lo)], dists[(lo, hi)], dists[(hi, hi)]]
                self.assertLessEqual(
                    max(corner_dists),
                    min(corner_dists) * 1.5,
                    f"Corner distance spread exceeded 50%: {corner_dists}",
                )

                ally_pois = [p for p in match.pois if p.owner == "ALLY"]
                enemy_pois = [p for p in match.pois if p.owner == "ENEMY"]
                self.assertEqual(len(ally_pois), 3)
                self.assertEqual(len(enemy_pois), expected_enemy)
                self.assertEqual(match.initial_enemy_pois, expected_enemy)

                # 3 Ally POIs are clustered tightly together (pairwise Chebyshev <= 12)
                for i in range(len(ally_pois)):
                    for j in range(i + 1, len(ally_pois)):
                        self.assertLessEqual(
                            max(abs(ally_pois[i].x - ally_pois[j].x), abs(ally_pois[i].y - ally_pois[j].y)),
                            12,
                        )

                # On Medium, 2 Enemy POIs are far apart at opposite corners
                if diff == protocol.GD_DIFF_MEDIUM:
                    e0, e1 = enemy_pois[0], enemy_pois[1]
                    self.assertGreaterEqual(max(abs(e0.x - e1.x), abs(e0.y - e1.y)), hi - lo - 2)

        self.assertTrue(saw_non_mirrored, "Easy/Medium Ground Defense mazes must be non-mirrored")

        # Multi-seed V2 corner-spread outlier check (SPARSE & DENSE)
        for density in (protocol.DENSITY_SPARSE, protocol.DENSITY_DENSE):
            for seed in range(200, 212):
                m = gd.GroundDefenseMatch(
                    _gd_settings(40, protocol.GD_DIFF_MEDIUM, density, 5, maze_gen=protocol.MAZE_GEN_V2),
                    _make_players(1),
                    seed=seed,
                )
                mid = m.width // 2
                lo, hi = 2, m.width - 3
                d = _bfs(m.walls, (mid, mid))
                cd = [d[(lo, lo)], d[(hi, lo)], d[(lo, hi)], d[(hi, hi)]]
                self.assertLessEqual(max(cd), min(cd) * 1.5, f"V2 {density} seed={seed} spread >50%: {cd}")

        # Across multiple seeds, Ally team randomly spawns on different map sides (not locked to LEFT)
        sides_seen: set[str] = set()
        for seed in range(1, 25):
            m = gd.GroundDefenseMatch(
                _gd_settings(35, protocol.GD_DIFF_MEDIUM, protocol.DENSITY_SPARSE, 4),
                _make_players(1),
                seed=seed,
            )
            a0 = next(p for p in m.pois if p.owner == "ALLY")
            if a0.x <= 5:
                sides_seen.add("LEFT")
            elif a0.x >= m.width - 6:
                sides_seen.add("RIGHT")
            elif a0.y <= 5:
                sides_seen.add("TOP")
            elif a0.y >= m.height - 6:
                sides_seen.add("BOTTOM")
        self.assertGreaterEqual(len(sides_seen), 3, f"Expected randomized Ally sides, saw {sides_seen}")

    def test_hard_asymmetric_maze_two_ally_corner_cluster_and_three_enemy_corners(self) -> None:
        ally_corners_seen: set[str] = set()
        non_ally_neutral = 0
        total_neutral = 0
        saw_asymmetric = False
        for seed in range(1, 16):
            size = 35 if seed % 2 == 1 else 40
            density = protocol.DENSITY_SPARSE if seed % 3 != 0 else protocol.DENSITY_DENSE
            match = gd.GroundDefenseMatch(
                _gd_settings(size, protocol.GD_DIFF_HARD, density, 6),
                _make_players(3),
                seed=seed,
            )
            n = match.width
            mid = n // 2
            self.assertEqual(match.maze_kind, "V1-ASYM")
            self.assertEqual(len(match.pois), 1 + 2 + 3 + 6)

            center_poi = next(p for p in match.pois if p.is_center)
            self.assertEqual((center_poi.x, center_poi.y), (mid, mid))
            dists = _bfs(match.walls, (mid, mid))
            self.assertEqual(len(dists), n * n)

            corner_dists = [dists[(2, 2)], dists[(n - 3, 2)], dists[(2, n - 3)], dists[(n - 3, n - 3)]]
            self.assertLessEqual(max(corner_dists), min(corner_dists) * 1.5)

            # Check non-symmetric wall matrix on Hard
            for y in range(1, mid):
                for x in range(1, mid):
                    if bool(match.walls[y][x] & protocol.WALL_RIGHT) != bool(match.walls[y][n - 1 - x] & protocol.WALL_LEFT):
                        saw_asymmetric = True
                        break
                if saw_asymmetric:
                    break

            ally_pois = [p for p in match.pois if p.owner == "ALLY"]
            enemy_pois = [p for p in match.pois if p.owner == "ENEMY"]
            self.assertEqual(len(ally_pois), 2)
            self.assertEqual(len(enemy_pois), 3)
            self.assertEqual(match.initial_enemy_pois, 3)

            # 2 Ally POIs clustered close together near 1 corner (Chebyshev 4..9)
            d_allies = max(abs(ally_pois[0].x - ally_pois[1].x), abs(ally_pois[0].y - ally_pois[1].y))
            self.assertTrue(4 <= d_allies <= 9, f"Ally cluster spread out of range: {d_allies}")

            def _quad(p: gd.POIState) -> str:
                return ("T" if p.y < mid else "B") + ("L" if p.x < mid else "R")

            a_quad = _quad(ally_pois[0])
            self.assertEqual(a_quad, _quad(ally_pois[1]))
            ally_corners_seen.add(a_quad)

            # 3 Enemy POIs occupy the other 3 distinct corners
            e_quads = {_quad(p) for p in enemy_pois}
            self.assertEqual(len(e_quads), 3)
            self.assertNotIn(a_quad, e_quads)

            # Players spawn across the 2 Ally starter POIs
            ally_coords = {(p.x, p.y) for p in ally_pois}
            for pl in match.players:
                self.assertIn((pl.x, pl.y), ally_coords)

            # Stray Neutral POIs biased toward non-Ally quadrants
            for poi in match.pois:
                if poi.owner == "NEUTRAL" and not poi.is_center:
                    total_neutral += 1
                    if _quad(poi) != a_quad:
                        non_ally_neutral += 1

        self.assertTrue(saw_asymmetric, "Hard maze must be asymmetric")
        self.assertGreaterEqual(len(ally_corners_seen), 3, f"Expected randomized Ally corners, saw {ally_corners_seen}")
        self.assertGreater(non_ally_neutral / max(1, total_neutral), 0.70)


class GroundDefenseMechanicsTests(unittest.TestCase):
    def _open_match(
        self,
        num_players: int = 2,
        difficulty: str = protocol.GD_DIFF_MEDIUM,
        seed: int = 1,
    ) -> gd.GroundDefenseMatch:
        match = gd.GroundDefenseMatch(
            _gd_settings(35, difficulty, protocol.DENSITY_SPARSE, 3),
            _make_players(num_players),
            seed=seed,
            countdown_sec=0.0,
        )
        # Clear walls for deterministic unit tests of mechanics
        match.walls = [[0] * match.width for _ in range(match.height)]
        match._rebuild_neighbors()
        return match

    def test_supply_line_painting_cutoff_collapse_and_stalemate(self) -> None:
        match = self._open_match(num_players=1)
        p1 = match.players[0]
        # Pick an Ally POI and walk outward along an open inward axis clear of other POIs
        mid = match.width // 2
        ally_poi = next(p for p in match.pois if p.owner == "ALLY")
        if abs(ally_poi.x - mid) >= abs(ally_poi.y - mid):
            step_dir, back_dir = ("RIGHT", "LEFT") if ally_poi.x < mid else ("LEFT", "RIGHT")
            perp_dir = "DOWN" if ally_poi.y < mid else "UP"
        else:
            step_dir, back_dir = ("DOWN", "UP") if ally_poi.y < mid else ("UP", "DOWN")
            perp_dir = "RIGHT" if ally_poi.x < mid else "LEFT"
        dx, dy = protocol.DIRECTIONS[step_dir]
        pdx, pdy = protocol.DIRECTIONS[perp_dir]
        start_edge = (ally_poi.x + dx, ally_poi.y + dy)
        t1 = (ally_poi.x + 2 * dx, ally_poi.y + 2 * dy)
        t2 = (ally_poi.x + 3 * dx, ally_poi.y + 3 * dy)
        t3 = (ally_poi.x + 4 * dx, ally_poi.y + 4 * dy)
        t4 = (ally_poi.x + 5 * dx, ally_poi.y + 5 * dy)
        p1.x, p1.y = start_edge
        p1.can_paint = True

        # Walk 3 steps into neutral floor t1 -> t2 -> t3: paints connected Ally supply line
        match.apply_move("p1", step_dir)
        match.apply_move("p1", step_dir)
        match.apply_move("p1", step_dir)
        self.assertEqual((p1.x, p1.y), t3)
        self.assertTrue({t1, t2, t3}.issubset(match.ally_tiles))
        self.assertTrue(p1.can_paint)

        # Enemy infected tile at t4: player CANNOT paint/overwrite it (stalemate)
        match._add_enemy_tile(t4)
        match.apply_move("p1", step_dir)
        self.assertEqual((p1.x, p1.y), t4)
        self.assertIn(t4, match.enemy_tiles)
        self.assertNotIn(t4, match.ally_tiles)

        # Walk back to t3 then sever supply line at t1 -> t2 and t3 collapse & p1.can_paint becomes False
        match.apply_move("p1", back_dir)
        self.assertEqual((p1.x, p1.y), t3)
        match._destroy_ally_tile(t1)
        self.assertNotIn(t2, match.ally_tiles)
        self.assertNotIn(t3, match.ally_tiles)
        self.assertFalse(p1.can_paint)

        # Moving while can_paint is False does NOT paint new neutral tiles
        match.apply_move("p1", perp_dir)
        self.assertNotIn((t3[0] + pdx, t3[1] + pdy), match.ally_tiles)

        # Returning to Ally POI zone re-enables can_paint
        p1.x, p1.y = t1
        match.apply_move("p1", back_dir)
        self.assertTrue(p1.can_paint)

        # Stalemate for neoplasm: Enemy pulses cannot overwrite Ally blue tiles
        match.units.clear()
        for e_poi in [p for p in match.pois if p.owner == "ENEMY"]:
            zone = e_poi.zone_tiles()
            for zx, zy in zone:
                for ddx, ddy in protocol.DIRECTIONS.values():
                    nb = (zx + ddx, zy + ddy)
                    if 0 <= nb[0] < match.width and 0 <= nb[1] < match.height and nb not in zone:
                        match._add_ally_tile(nb)
        # Also surround the lone test enemy tile t4 with Ally tiles
        for ddx, ddy in protocol.DIRECTIONS.values():
            match._add_ally_tile((t4[0] + ddx, t4[1] + ddy))
        before_enemy = set(match.enemy_tiles)
        match.tick(now=match.start_time + 2.0)
        self.assertEqual(match.enemy_tiles, before_enemy)
        self.assertEqual(match.pulses, [])

    def test_laser_range_wall_block_priority_reload_enemy_cutoff_and_poi_floor(self) -> None:
        match = self._open_match(num_players=2)
        t0 = match.start_time
        p1, p2 = match.players[0], match.players[1]
        mid = match.width // 2

        # Attach an enemy tile chain directly off an Enemy POI along an open axis
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        # Clear any non-e_poi POIs out of the local test strip so coordinates are deterministic
        e_poi.x, e_poi.y = 30, 5
        for poi in match.pois:
            if poi.id != e_poi.id and max(abs(poi.x - 30), abs(poi.y - 5)) <= 8:
                poi.x, poi.y = 5, 30
        match._rebuild_poi_caches()
        # e_poi at (30, 5), zone [29..31] x [4..6]; chain (30, 7) -> (30, 8) -> (31, 8) -> (32, 8)
        p1.x, p1.y = 26, 8
        p2.x, p2.y = 28, 8  # Teammate in line of fire -> no friendly fire!
        match._add_enemy_tile((30, 7))
        match._add_enemy_tile((30, 8))
        match._add_enemy_tile((31, 8))
        match._add_enemy_tile((32, 8))
        enemy = match._spawn_unit(team="ENEMY", x=30, y=8, level=2, role="ATTACKER", source="poi", speed=0.0)

        # Shot 1: passes through teammate p2 (no friendly fire!), hits Enemy unit FIRST (not tile), reduces lvl 2->1
        evts1 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.0)
        self.assertEqual(p2.hp, 100.0)
        self.assertEqual(enemy.level, 1)
        self.assertIn((30, 8), match.enemy_tiles)
        self.assertEqual(evts1[0]["kind"], "LASER_FIRED")
        self.assertEqual((evts1[0]["x1"], evts1[0]["y1"]), (30, 8))
        self.assertEqual(evts1[0]["hit"], "enemy_unit")

        # Reload cooldown (0.10s = 10 shots/sec) blocks immediate shot at +0.05s, allows shot at +0.12s
        self.assertAlmostEqual(p1.reload_cd, 0.10, places=3)
        self.assertEqual(match.apply_shoot("p1", "RIGHT", now=t0 + 1.05), [])

        # Shot 2 after 0.10s reload kills lvl-1 enemy unit
        match.tick(now=t0 + 1.12)
        match.pulses.clear()
        match.enemy_tiles.intersection_update({(30, 7), (30, 8), (31, 8), (32, 8)})
        evts2 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.12)
        self.assertEqual(evts2[0]["hit"], "enemy_unit")
        self.assertNotIn(enemy.uid, {u.uid for u in match.units})
        self.assertEqual(p1.kills, 1)

        # Shot 3 hits Enemy tile (30, 8) -> destroys (30, 8) AND cuts off (31, 8) & (32, 8)!
        match.tick(now=t0 + 1.25)
        match.pulses.clear()
        match.enemy_tiles.intersection_update({(30, 7), (30, 8), (31, 8), (32, 8)})
        evts3 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.25)
        self.assertEqual(evts3[0]["hit"], "enemy_tile")
        self.assertNotIn((30, 8), match.enemy_tiles)
        self.assertNotIn((31, 8), match.enemy_tiles)
        self.assertNotIn((32, 8), match.enemy_tiles)
        self.assertIn((30, 7), match.enemy_tiles)  # Still connected to Enemy POI!

        # Wall blocks laser before reaching target
        p1.x, p1.y = 10, 10
        match.walls[10][11] |= protocol.WALL_RIGHT
        match.walls[10][12] |= protocol.WALL_LEFT
        match._rebuild_neighbors()
        match._add_enemy_tile((13, 10))
        match.tick(now=t0 + 4.3)
        evts_wall = match.apply_shoot("p1", "RIGHT", now=t0 + 4.3)
        self.assertEqual((evts_wall[0]["x1"], evts_wall[0]["y1"]), (11, 10))
        self.assertIsNone(evts_wall[0]["hit"])
        self.assertIn((13, 10), match.enemy_tiles)

        # Range limit = 8 tiles (target at 9 tiles away is NOT hit)
        match.walls[10][11] = 0
        match.walls[10][12] = 0
        match._rebuild_neighbors()
        match.enemy_tiles.clear()
        match._add_enemy_tile((19, 10))  # 9 tiles from x=10
        match.tick(now=t0 + 5.4)
        evts_range = match.apply_shoot("p1", "RIGHT", now=t0 + 5.4)
        self.assertEqual((evts_range[0]["x1"], evts_range[0]["y1"]), (18, 10))
        self.assertIn((19, 10), match.enemy_tiles)

        # Laser vs Enemy POI core tile: -15 HP per shot, flatlines at 40 HP (2.0s standing reclaim!)
        match.units.clear()
        p1.x, p1.y = e_poi.x - 3, e_poi.y
        e_poi.hp = 100.0
        for step in range(6):
            t_shot = t0 + 7.0 + step * 1.1
            match.tick(now=t_shot)
            match.units.clear()
            match.enemy_tiles.clear()
            evts_poi = match.apply_shoot("p1", "RIGHT", now=t_shot)
            self.assertEqual(evts_poi[0]["hit"], "enemy_poi")
        self.assertEqual(e_poi.owner, "ENEMY")
        self.assertEqual(e_poi.hp, 40.0)

        # Standing inside laser-weakened (40 HP) Enemy POI neutralizes it in 2.0s, then 5.0s more captures NEUTRAL -> ALLY!
        match.tick(now=t0 + 14.5)
        p1.x, p1.y = e_poi.x, e_poi.y
        match.tick(now=t0 + 15.5)  # 1.0s inside -> 20 HP
        self.assertEqual(e_poi.owner, "ENEMY")
        neut_evts = match.tick(now=t0 + 16.55)  # >2.0s inside -> flips to NEUTRAL first!
        self.assertEqual(e_poi.owner, "NEUTRAL")
        self.assertEqual(e_poi.hp, 0.0)
        self.assertTrue(
            any(e["kind"] == "POI_NEUTRALIZED" and e["poi_id"] == e_poi.id and e["prev_owner"] == "ENEMY" for e in neut_evts)
        )
        # Stay inside for 5.0s more -> captures NEUTRAL -> ALLY!
        cap_evts = match.tick(now=t0 + 21.6)
        self.assertEqual(e_poi.owner, "ALLY")
        self.assertEqual(e_poi.hp, 100.0)
        self.assertTrue(
            any(
                e["kind"] == "POI_CAPTURED"
                and e["poi_id"] == e_poi.id
                and e["owner"] == "ALLY"
                and e["x"] == e_poi.x
                and e["y"] == e_poi.y
                for e in cap_evts
            )
        )

        # Shooting while standing on an Enemy infected tile is blocked without spending reload cooldown
        p1.reload_cd = 0.0
        p1.x, p1.y = 15, 15
        match._add_enemy_tile((15, 15))
        self.assertEqual(match.apply_shoot("p1", "RIGHT", now=t0 + 17.0), [])
        self.assertEqual(p1.reload_cd, 0.0)

    def test_enemy_capturer_poi_damage_per_poi_time_leveling_and_atk_cap_ratio(self) -> None:
        step_schedules = {
            protocol.GD_DIFF_EASY: (15.0, 30.0, 40.0, 60.0),
            protocol.GD_DIFF_MEDIUM: (10.0, 20.0, 30.0, 40.0),
            protocol.GD_DIFF_HARD: (10.0, 15.0, 20.0, 20.0),
        }
        for diff, expected_dmg in (
            (protocol.GD_DIFF_EASY, 40.0),
            (protocol.GD_DIFF_MEDIUM, 50.0),
            (protocol.GD_DIFF_HARD, 100.0),
        ):
            with self.subTest(difficulty=diff):
                match = self._open_match(num_players=1, difficulty=diff)
                self.assertEqual(match.max_enemy_level, 5)
                self.assertAlmostEqual(match.attacker_probability(), 0.10, places=5)

                # Starting Enemy POIs begin at L1 and do NOT expose enemy_level/level_timer in public to_dict()
                e_poi = next(p for p in match.pois if p.owner == "ENEMY")
                self.assertEqual(e_poi.enemy_level, 1)
                self.assertEqual(e_poi.level_timer, 0.0)
                pub_dict = e_poi.to_dict()
                self.assertNotIn("enemy_level", pub_dict)
                self.assertNotIn("level_timer", pub_dict)

                # Time-based per-POI leveling L1 -> L2 -> L3 -> L4 -> L5 (capped at 5)
                t = match.start_time
                match.players[0].x, match.players[0].y = 0, 0
                match.units.clear()
                for p in match.pois:
                    p.spawn_timer = -9999.0  # Keep AI from capturing POIs during the 120s leveling check
                match._enemy_spawn_timer = 9999.0
                match._stray_spawn_timer = 9999.0
                for target_lvl, step_sec in enumerate(step_schedules[diff], start=2):
                    t += step_sec - 0.25
                    match.tick(now=t)
                    self.assertEqual(e_poi.enemy_level, target_lvl - 1)
                    t += 0.26
                    match.tick(now=t)
                    self.assertEqual(e_poi.enemy_level, target_lvl)
                # Further time keeps enemy_level capped at 5
                t += 120.0
                match.tick(now=t)
                self.assertEqual(e_poi.enemy_level, 5)

                # Unit spawned via global enemy respawn timer inherits the chosen POI's enemy_level (L5)
                match._enemy_spawn_timer = 0.05
                match.units.clear()
                t += 0.1
                match.tick(now=t)
                spawned = [u for u in match.units if u.team == "ENEMY" and u.source == "poi"]
                self.assertEqual(len(spawned), 1)
                self.assertEqual(spawned[0].level, 5)

                # Neutralizing and re-capturing resets poi.enemy_level back to 1
                match._flip_poi_to_neutral(e_poi, [])
                self.assertEqual(e_poi.enemy_level, 1)
                self.assertEqual(e_poi.level_timer, 0.0)
                match._flip_poi_to_enemy(e_poi, [])
                self.assertEqual(e_poi.enemy_level, 1)

                # Enemy Capturer hitting Ally POI deals -40 / -50 / -100 HP and dies; at <=0 flips to NEUTRAL first!
                match.units.clear()
                ally_poi = next(p for p in match.pois if p.owner == "ALLY" and (p.x, p.y) != (match.players[0].x, match.players[0].y))
                cap2 = match._spawn_unit(
                    team="ENEMY",
                    x=ally_poi.x,
                    y=ally_poi.y,
                    level=1,
                    role="CAPTURER",
                    source="poi",
                )
                match._resolve_unit_interactions(cap2)
                if expected_dmg >= 100.0:
                    self.assertEqual(ally_poi.owner, "NEUTRAL")
                    self.assertEqual(ally_poi.hp, 0.0)
                    cap2_fin = match._spawn_unit("ENEMY", ally_poi.x, ally_poi.y, 1, "CAPTURER", "poi")
                    match._resolve_unit_interactions(cap2_fin)
                    self.assertEqual(ally_poi.owner, "ENEMY")
                else:
                    self.assertEqual(ally_poi.owner, "ALLY")
                    self.assertEqual(ally_poi.hp, 100.0 - expected_dmg)

        # Verify dynamic ATK/CAP ratio scales linearly from 10% (initial) to 70% (total_pois - 1) and drops back
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        total = len(match.pois)
        self.assertAlmostEqual(match.attacker_probability(), 0.10, places=5)
        # Flip POIs until Enemy holds total - 1 POIs
        for poi in match.pois:
            if poi.owner != "ENEMY" and sum(1 for p in match.pois if p.owner == "ENEMY") < total - 1:
                poi.owner = "ENEMY"
        self.assertAlmostEqual(match.attacker_probability(), 0.70, places=5)
        # Midpoint check: holding half of extra POIs yields ~40%
        for poi in match.pois:
            poi.owner = "NEUTRAL"
        for poi in match.pois[: match.initial_enemy_pois]:
            poi.owner = "ENEMY"
        self.assertAlmostEqual(match.attacker_probability(), 0.10, places=5)
        half_extra = (total - 1 - match.initial_enemy_pois) // 2
        for poi in match.pois[match.initial_enemy_pois : match.initial_enemy_pois + half_extra]:
            poi.owner = "ENEMY"
        expected_mid = 0.10 + 0.60 * (half_extra / max(1, total - 1 - match.initial_enemy_pois))
        self.assertAlmostEqual(match.attacker_probability(), expected_mid, places=5)

    def test_ally_ai_cleanse_limit_and_unit_collision(self) -> None:
        match = self._open_match(num_players=1)
        match.units.clear()
        ally = match._spawn_unit(team="ALLY", x=10, y=10, level=1, role="ALLY", source="poi")
        # 3 infected tiles cleansed -> Ally AI disappears on 3rd cleanse
        for i in range(3):
            pos = (11 + i, 10)
            match._add_enemy_tile(pos)
            ally.x, ally.y = pos
            match._resolve_unit_interactions(ally)
            self.assertNotIn(pos, match.enemy_tiles)
        self.assertNotIn(ally.uid, {u.uid for u in match.units})

        # Ally AI hitting Enemy POI flag center deals -25 HP & dies; 4 hits neutralize it, 5th hit captures to ALLY!
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        e_poi.hp = 100.0
        for hit_num in range(1, 5):
            a_hit = match._spawn_unit(team="ALLY", x=e_poi.x, y=e_poi.y, level=1, role="ALLY", source="poi")
            evts_hit: list[dict] = []
            match._resolve_unit_interactions(a_hit, evts_hit)
            self.assertNotIn(a_hit.uid, {u.uid for u in match.units})
            if hit_num < 4:
                self.assertEqual(e_poi.owner, "ENEMY")
                self.assertEqual(e_poi.hp, 100.0 - 25.0 * hit_num)
            else:
                self.assertEqual(e_poi.owner, "NEUTRAL")
                self.assertEqual(e_poi.hp, 0.0)
                self.assertTrue(
                    any(e["kind"] == "POI_NEUTRALIZED" and e["poi_id"] == e_poi.id and e["prev_owner"] == "ENEMY" for e in evts_hit)
                )
        # 5th Ally AI hitting the now-NEUTRAL flag captures it to ALLY!
        a_cap = match._spawn_unit(team="ALLY", x=e_poi.x, y=e_poi.y, level=1, role="ALLY", source="poi")
        evts_cap: list[dict] = []
        match._resolve_unit_interactions(a_cap, evts_cap)
        self.assertEqual(e_poi.owner, "ALLY")
        self.assertEqual(e_poi.hp, 100.0)
        self.assertTrue(any(e["kind"] == "POI_CAPTURED" and e["poi_id"] == e_poi.id and e["owner"] == "ALLY" for e in evts_cap))

        # Ally AI colliding with lvl-2 Enemy AI -> Ally dies, Enemy drops to lvl 1
        ally2 = match._spawn_unit(team="ALLY", x=15, y=15, level=1, role="ALLY", source="poi")
        enemy2 = match._spawn_unit(team="ENEMY", x=15, y=15, level=2, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(ally2)
        self.assertNotIn(ally2.uid, {u.uid for u in match.units})
        self.assertIn(enemy2.uid, {u.uid for u in match.units})
        self.assertEqual(enemy2.level, 1)

    def test_player_damage_ko_rescue_revive_and_squad_wipe_defeat(self) -> None:
        match = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_HARD)  # 1 life each
        t0 = match.start_time
        p1, p2 = match.players[0], match.players[1]
        self.assertEqual(p1.lives, 1)
        p1.x, p1.y = 12, 12
        p2.x, p2.y = 10, 12
        match.units.clear()

        # Level-3 Enemy hits p1 -> deals 20 + 5*(3-1) = 30 damage & enemy dies
        e3 = match._spawn_unit(team="ENEMY", x=12, y=12, level=3, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e3)
        self.assertEqual(p1.hp, 70.0)
        self.assertNotIn(e3.uid, {u.uid for u in match.units})
        self.assertFalse(p1.knocked_out)

        # Level-5 Enemy hits p1 -> deals 40 damage -> 30 HP left
        e5 = match._spawn_unit(team="ENEMY", x=12, y=12, level=5, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e5)
        self.assertEqual(p1.hp, 30.0)
        self.assertFalse(p1.knocked_out)

        # Another Level-3 Enemy hits p1 -> deals 30 damage -> p1 is knocked out (hp=0)
        e3b = match._spawn_unit(team="ENEMY", x=12, y=12, level=3, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e3b)
        self.assertTrue(p1.knocked_out)
        self.assertEqual(p1.hp, 0.0)
        self.assertFalse(match.finished)

        # Teammate p2 walks onto p1 -> NOT instant; requires 3.0s stand-on revive for full 100 HP & 0 lives!
        match.apply_move("p2", "RIGHT", now=t0 + 0.15)
        match.tick(now=t0 + 0.2)
        match.apply_move("p2", "RIGHT", now=t0 + 0.2)
        self.assertTrue(p1.knocked_out)
        match.tick(now=t0 + 1.7)
        self.assertTrue(p1.knocked_out)
        self.assertAlmostEqual(p1.revive_progress, 1.5, places=2)
        evts = match.tick(now=t0 + 3.25)
        self.assertFalse(p1.knocked_out)
        self.assertEqual(p1.hp, 100.0)
        self.assertEqual(p1.revive_progress, 0.0)
        self.assertEqual(p1.lives, 1)
        self.assertEqual(p2.revives, 1)
        self.assertTrue(
            any(
                e["kind"] == "PLAYER_REVIVED"
                and e["player_id"] == "p1"
                and e.get("method") == "teammate"
                and (e.get("x"), e.get("y")) == (12, 12)
                for e in evts
            )
        )

        # Knock out p1 again and self-revive using 1 life -> instant 100 HP at nearest Ally POI
        p1.hp = 0.0
        p1.knocked_out = True
        p1.revive_progress = 1.2
        rev_evts = match.apply_revive("p1", now=t0 + 3.5)
        self.assertTrue(any(e["kind"] == "PLAYER_REVIVED" for e in rev_evts))
        self.assertFalse(p1.knocked_out)
        self.assertEqual(p1.hp, 100.0)
        self.assertEqual(p1.revive_progress, 0.0)
        self.assertEqual(p1.lives, 0)
        ally_centers = {(poi.x, poi.y) for poi in match.pois if poi.owner == "ALLY"}
        self.assertIn((p1.x, p1.y), ally_centers)

        # Knock out both players with 0 lives -> SQUAD_WIPED defeat!
        p2.lives = 0
        p2.hp = 40.0
        p1.hp = 0.0
        p1.knocked_out = True
        e_kill = match._spawn_unit(team="ENEMY", x=p2.x, y=p2.y, level=5, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e_kill)
        self.assertTrue(match.finished)
        self.assertEqual(match.finish_reason, "SQUAD_WIPED")
        over = match.get_game_over_payload()
        self.assertEqual(over["winner"], "ENEMY")

    def test_economy_medkit_through_wall_heal_and_no_ally_poi_healing(self) -> None:
        match = self._open_match(num_players=1)
        t0 = match.start_time
        p1 = match.players[0]
        ally_poi = next(p for p in match.pois if p.owner == "ALLY")
        ally_poi.hp = 60.0  # Damaged Ally POI must NOT heal!

        # Pickup a red coin on the board
        p1.x, p1.y = 5, 5
        match.red_coins[(6, 5)] = 999
        coin_evts = match.apply_move("p1", "RIGHT", now=t0 + 1.0)
        self.assertEqual(p1.red_coins, 1)
        self.assertTrue(any(e["kind"] == "RED_COIN_COLLECTED" for e in coin_evts))

        # Insufficient yellow coins (< 100) -> medkit rejected
        p1.yellow_coins = 99.0
        self.assertEqual(match.apply_use_medkit("p1", now=t0 + 1.5), [])

        # Grant 100 yellow coins, put wall between player and POI center, stay inside 5x5 Chebyshev radius 2
        p1.yellow_coins = 100.0
        p1.hp = 40.0
        in_dx = 1 if ally_poi.x < match.width // 2 else -1
        p1.x, p1.y = ally_poi.x + 2 * in_dx, ally_poi.y
        if in_dx == 1:
            match.walls[p1.y][p1.x] |= protocol.WALL_LEFT
            match.walls[p1.y][p1.x - 1] |= protocol.WALL_RIGHT
        else:
            match.walls[p1.y][p1.x] |= protocol.WALL_RIGHT
            match.walls[p1.y][p1.x + 1] |= protocol.WALL_LEFT
        match._rebuild_neighbors()

        mk_evts = match.apply_use_medkit("p1", now=t0 + 2.0)
        self.assertTrue(any(e["kind"] == "MEDKIT_USED" for e in mk_evts))
        self.assertEqual(p1.yellow_coins, 0.0)
        self.assertEqual(p1.red_coins, 0)
        self.assertAlmostEqual(p1.medkit_cd, 30.0, places=2)

        # After 2.0s inside 5x5 bubble (even behind a wall), heals +45 HP at 22.5 HP/s (40 -> 85), Ally POI stays 60 HP
        match.tick(now=t0 + 4.0)
        self.assertAlmostEqual(p1.hp, 85.0, places=1)
        self.assertEqual(ally_poi.hp, 60.0)

        # Medkit cooldown blocks immediate reuse even with coins
        p1.yellow_coins = 200.0
        p1.red_coins = 2
        self.assertEqual(match.apply_use_medkit("p1", now=t0 + 5.0), [])

        # Buy Ally Reinforcement: 200Y, 10.0s cooldown, spawns 6 Lvl-1 Ally AI on nearest blue tiles, NO unit cap!
        p1.yellow_coins = 199.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=t0 + 5.0), [])
        p1.yellow_coins = 200.0
        match.units.clear()
        buy_evts = match.apply_buy_ally_unit("p1", now=t0 + 5.0)
        self.assertEqual(len(buy_evts), 1)
        self.assertEqual(buy_evts[0]["kind"], "ALLY_BOUGHT")
        self.assertEqual(buy_evts[0]["count"], 6)
        self.assertEqual(p1.yellow_coins, 0.0)
        self.assertAlmostEqual(p1.ally_buy_cd, 10.0, places=2)
        self.assertEqual(match.get_state_payload()["players"][0]["ally_buy_cd"], 10.0)
        self.assertEqual(sum(1 for u in match.units if u.team == "ALLY"), 6)

        # Blocked by 10s cooldown even with enough yellow coins
        p1.yellow_coins = 300.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=t0 + 10.0), [])

        # After 10.0s cooldown expires, can buy again EVEN WHEN Ally units exceed 10 * num_ally_pois (no cap!)
        match.tick(now=t0 + 15.2)
        ally_pois_count = sum(1 for p in match.pois if p.owner == "ALLY")
        while sum(1 for u in match.units if u.team == "ALLY") < 10 * ally_pois_count + 5:
            match._spawn_unit("ALLY", ally_poi.x, ally_poi.y, 1, "ALLY", "poi", speed=0.0)
        before_buy = sum(1 for u in match.units if u.team == "ALLY")
        p1.yellow_coins = 200.0
        buy_evts2 = match.apply_buy_ally_unit("p1", now=t0 + 15.2)
        self.assertTrue(any(e["kind"] == "ALLY_BOUGHT" and e["count"] == 6 for e in buy_evts2))
        self.assertEqual(sum(1 for u in match.units if u.team == "ALLY"), before_buy + 6)

    def test_reinforcement_spawns_six_allies_on_nearest_blue_tiles_near_and_far(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        p1 = match.players[0]
        match.units.clear()

        # Case 1: Player standing ON a blue Ally painted trail far from POI -> 6 Allies spawn on nearest blue tiles
        ally_poi = next(p for p in match.pois if p.owner == "ALLY")
        in_dx = 1 if ally_poi.x < match.width // 2 else -1
        trail = [(ally_poi.x + in_dx * k, ally_poi.y) for k in range(2, 10)]
        for pos in trail:
            match._add_ally_tile(pos)
        p1.x, p1.y = trail[-1]
        p1.yellow_coins = 400.0
        evts1 = match.apply_buy_ally_unit("p1", now=match.start_time + 1.0)
        self.assertEqual(evts1[0]["count"], 6)
        self.assertEqual((evts1[0]["x"], evts1[0]["y"]), trail[-1])
        all_blue = set(match.ally_tiles) | {pos for p in match.pois if p.owner == "ALLY" for pos in p.zone_tiles()}
        spawned_pos1 = [(u.x, u.y) for u in match.units if u.team == "ALLY"]
        self.assertEqual(len(spawned_pos1), 6)
        for pos in spawned_pos1:
            self.assertIn(pos, all_blue)
            self.assertLessEqual(abs(pos[0] - p1.x) + abs(pos[1] - p1.y), 5)

        # Case 2: Player standing far from ANY blue tile -> spawns on the 6 nearest blue tiles to the player
        match.units.clear()
        p1.ally_buy_cd = 0.0
        p1.x, p1.y = match.width // 2, match.height // 2
        evts2 = match.apply_buy_ally_unit("p1", now=match.start_time + 2.0)
        self.assertEqual(evts2[0]["count"], 6)
        expected_nearest_6 = sorted(all_blue, key=lambda pos: (abs(pos[0] - p1.x) + abs(pos[1] - p1.y), pos[0], pos[1]))[:6]
        spawned_pos2 = [(u.x, u.y) for u in match.units if u.team == "ALLY"]
        self.assertEqual(spawned_pos2, expected_nearest_6)

        # Case 3: 0 blue tiles owned -> returns [] and does NOT spend yellow coins
        for poi in match.pois:
            if poi.owner == "ALLY":
                poi.owner = "NEUTRAL"
        match.ally_tiles.clear()
        p1.ally_buy_cd = 0.0
        p1.yellow_coins = 200.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=match.start_time + 3.0), [])
        self.assertEqual(p1.yellow_coins, 200.0)

    def test_victory_and_enemy_victory_end_conditions(self) -> None:
        m_win = self._open_match(num_players=1)
        for poi in m_win.pois:
            poi.owner = "ALLY"
            poi.hp = 100.0
        m_win.tick(now=m_win.start_time + 1.0)
        self.assertTrue(m_win.finished)
        self.assertEqual(m_win.finish_reason, "ALLY_VICTORY")
        self.assertEqual(m_win.get_game_over_payload()["winner"], "ALLY")

        m_lose = self._open_match(num_players=1)
        for poi in m_lose.pois:
            poi.owner = "ENEMY"
            poi.hp = 100.0
        m_lose.tick(now=m_lose.start_time + 1.0)
        self.assertTrue(m_lose.finished)
        self.assertEqual(m_lose.finish_reason, "ENEMY_VICTORY")
        self.assertEqual(m_lose.get_game_over_payload()["winner"], "ENEMY")

    def test_poi_timers_stray_batch_spawns_and_neutral_capture(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        t0 = match.start_time

        # Neutral POI capture takes 5.0s at 20%/s
        center = next(p for p in match.pois if p.is_center)
        p1 = match.players[0]
        p1.x, p1.y = center.x, center.y
        match.tick(now=t0 + 2.5)
        self.assertEqual(center.owner, "NEUTRAL")
        self.assertAlmostEqual(center.capture_progress, 50.0, places=1)
        match.tick(now=t0 + 5.05)
        self.assertEqual(center.owner, "ALLY")
        self.assertEqual(center.hp, 100.0)
        self.assertEqual(p1.pois_captured, 1)

        # Ally POIs spawn on dynamic exponential interval; Enemy units spawn via global timer respecting 2 * len(enemy_pois) cap
        p1.x, p1.y = 0, 0
        match.units.clear()
        ally_iv = match._ally_spawn_interval()
        for poi in match.pois:
            if poi.owner == "ALLY":
                poi.capture_spawn_delay = 0.0
                poi.spawn_timer = ally_iv - 0.05
        match._enemy_spawn_timer = 0.05
        match.tick(now=t0 + 5.15)
        ally_units = [u for u in match.units if u.team == "ALLY"]
        poi_enemies = [u for u in match.units if u.team == "ENEMY" and u.source == "poi"]
        self.assertGreaterEqual(len(ally_units), 1)
        self.assertEqual(len(poi_enemies), 1)

        # Stray infected-tile batch spawns Level-1 CAPTURER-only units, scales with Ally POIs (8..15 Med P=1), and respects dynamic cap 2*15=30
        match.units.clear()
        for poi in match.pois:
            if poi.owner == "ENEMY":
                poi.enemy_level = 5
        match._stray_spawn_timer = 0.02
        for i in range(10):
            match._add_enemy_tile((20 + i, 20))
        match.tick(now=t0 + 5.20)
        stray_enemies = [u for u in match.units if u.team == "ENEMY" and u.source == "stray"]
        self.assertTrue(8 <= len(stray_enemies) <= 15, f"Medium stray batch {len(stray_enemies)} outside [8, 15]")
        self.assertTrue(all(u.level == 1 for u in stray_enemies))
        self.assertTrue(all(u.role == "CAPTURER" for u in stray_enemies))

        # Fill stray units up to 28, trigger another batch -> capped at exactly 30 (2 * hi_batch=15 at Med P=1)
        while len([u for u in match.units if u.team == "ENEMY" and u.source == "stray"]) < 28:
            match._spawn_unit("ENEMY", 20, 20, 1, "CAPTURER", "stray", speed=0.0)
        match._stray_spawn_timer = 0.01
        match.tick(now=t0 + 5.25)
        self.assertEqual(len([u for u in match.units if u.team == "ENEMY" and u.source == "stray"]), 30)

    def test_stray_batch_ally_scaling_and_frontier_biased_spawns(self) -> None:
        bounds = {
            protocol.GD_DIFF_EASY: (5, 10),
            protocol.GD_DIFF_MEDIUM: (8, 15),
            protocol.GD_DIFF_HARD: (10, 25),
        }
        for diff, (min_b, max_b) in bounds.items():
            with self.subTest(difficulty=diff):
                # 0 Ally POIs -> min_b
                m_low = self._open_match(num_players=1, difficulty=diff)
                m_low.players[0].x, m_low.players[0].y = 0, 0
                for poi in m_low.pois:
                    if poi.owner == "ALLY":
                        poi.owner = "NEUTRAL"
                m_low.units.clear()
                m_low._add_enemy_tile((20, 20))
                m_low._stray_spawn_timer = 0.01
                evts_low = m_low.tick(now=m_low.start_time + 0.02)
                cnt_low = next(e["count"] for e in evts_low if e["kind"] == "STRAY_BATCH_SPAWN")
                self.assertEqual(cnt_low, min_b)

                # total - 1 Ally POIs -> max_b
                m_high = self._open_match(num_players=1, difficulty=diff)
                m_high.players[0].x, m_high.players[0].y = 0, 0
                kept_enemy = next(p for p in m_high.pois if p.owner == "ENEMY")
                for poi in m_high.pois:
                    if poi.id != kept_enemy.id:
                        poi.owner = "ALLY"
                m_high.units.clear()
                m_high._add_enemy_tile((20, 20))
                m_high._stray_spawn_timer = 0.01
                evts_high = m_high.tick(now=m_high.start_time + 0.02)
                cnt_high = next(e["count"] for e in evts_high if e["kind"] == "STRAY_BATCH_SPAWN")
                self.assertEqual(cnt_high, max_b)

        # Reworked stray placement: 50% stratified across ALL frontline tiles + 50% random across ALL enemy_tiles
        # (no longer restricted to closest 30% band near Ally POIs!)
        m_fb = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD, seed=77)
        for poi in m_fb.pois:
            poi.owner = "NEUTRAL"
        m_fb.pois[0].owner = "ALLY"
        m_fb.pois[0].x, m_fb.pois[0].y = 2, 17
        m_fb.pois[1].owner = "ENEMY"
        m_fb.pois[1].x, m_fb.pois[1].y = 32, 17
        m_fb._rebuild_poi_caches()
        m_fb.players[0].x, m_fb.players[0].y = 0, 0
        m_fb.units.clear()
        m_fb.enemy_tiles.clear()
        # Two far-apart infected blocks (one west x=8..11, one east x=24..27) so frontline spans both sides
        for x in range(8, 12):
            for y in range(10, 14):
                m_fb._add_enemy_tile((x, y))
        for x in range(24, 28):
            for y in range(22, 26):
                m_fb._add_enemy_tile((x, y))
        # Identify exact frontline vs interior tiles
        frontline_set: set[tuple[int, int]] = set()
        for pos in m_fb.enemy_tiles:
            idx = pos[1] * m_fb.width + pos[0]
            if any(not m_fb._is_enemy_network_tile((nb % m_fb.width, nb // m_fb.width)) for nb in m_fb._neighbors[idx]):
                frontline_set.add(pos)
        interior_set = m_fb.enemy_tiles - frontline_set
        self.assertGreater(len(frontline_set), 0)
        self.assertGreater(len(interior_set), 0)

        m_fb._stray_spawn_timer = 0.01
        m_fb.tick(now=m_fb.start_time + 0.02)
        strays = [u for u in m_fb.units if u.team == "ENEMY" and u.source == "stray"]
        self.assertGreaterEqual(len(strays), 10)
        west_hits = sum(1 for u in strays if u.home_x <= 11)
        east_hits = sum(1 for u in strays if u.home_x >= 24)
        self.assertGreater(west_hits, 0, "Stray spawns should hit west frontline/tiles")
        self.assertGreater(east_hits, 0, "Stray spawns must also reach east frontline/tiles far from Ally POI")
        front_hits = sum(1 for u in strays if (u.home_x, u.home_y) in frontline_set)
        self.assertGreaterEqual(front_hits, len(strays) // 2, "At least 50% of stray batch must land on frontline")

    def test_per_poi_neoplasm_pulses_cap_cooldown_travel_infect_and_fizzle_when_severed(self) -> None:
        for diff, expected_cap, expected_cd in (
            (protocol.GD_DIFF_EASY, 3, 0.5),
            (protocol.GD_DIFF_MEDIUM, 4, 0.3),
            (protocol.GD_DIFF_HARD, 4, 0.1),
        ):
            expected_spd = protocol.GD_PULSE_SPEED_BY_DIFF[diff]
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=1, difficulty=diff)
                m.units.clear()
                self.assertEqual(m._neoplasm_pulse_cap(), expected_cap)
                self.assertAlmostEqual(m._neoplasm_pulse_cooldown(), expected_cd, places=5)
                self.assertAlmostEqual(m._neoplasm_pulse_speed(), expected_spd, places=5)

                # Isolate 1 Enemy POI with a long tendril so pulses stay in-flight long enough to hit the cap
                e_poi = next(p for p in m.pois if p.owner == "ENEMY")
                for p in m.pois:
                    if p.owner == "ENEMY" and p.id != e_poi.id:
                        p.owner = "NEUTRAL"
                m.enemy_tiles.clear()
                m.pulses.clear()
                in_dx = -1 if e_poi.x > m.width // 2 else 1
                for step in range(2, 22):
                    tx = e_poi.x + in_dx * step
                    if 1 <= tx < m.width - 1 and (tx, e_poi.y) not in m._poi_by_tile:
                        m._add_enemy_tile((tx, e_poi.y))
                # Surround e_poi's close neighbors with ally tiles except along the tendril so all pulses travel far
                e_zone = e_poi.zone_tiles()
                tendril_entry = (e_poi.x + 2 * in_dx, e_poi.y)
                for zx, zy in e_zone:
                    for ddx, ddy in protocol.DIRECTIONS.values():
                        nb = (zx + ddx, zy + ddy)
                        if 0 <= nb[0] < m.width and 0 <= nb[1] < m.height and nb not in e_zone and nb != tendril_entry:
                            m._add_ally_tile(nb)

                # Tick in 0.05s steps over 3.0s: active pulses for e_poi NEVER exceed cap,
                # and consecutive launches respect cooldown!
                t = m.start_time
                launch_times: list[float] = []
                seen_pids: set[int] = set()
                for _ in range(60):
                    t += 0.05
                    m.tick(now=t)
                    active_for_poi = [pl for pl in m.pulses if pl.poi_id == e_poi.id]
                    self.assertLessEqual(
                        len(active_for_poi),
                        expected_cap,
                        f"{diff} exceeded active pulse cap {expected_cap}",
                    )
                    for pl in active_for_poi:
                        if pl.pid not in seen_pids:
                            seen_pids.add(pl.pid)
                            launch_times.append(pl.start_at)
                self.assertGreaterEqual(len(launch_times), expected_cap)
                for t_prev, t_next in zip(launch_times, launch_times[1:]):
                    self.assertGreaterEqual(t_next - t_prev, expected_cd - 1e-6)

        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        t0 = match.start_time
        # On first tick after GO, Enemy POI fires 1 pulse immediately (cooldown=0) and enters 0.5s cooldown
        match.tick(now=t0 + 0.05)
        self.assertEqual(len(match.pulses), 1)
        state = match.get_state_payload()
        self.assertIn("pulses", state["gd"])
        self.assertEqual(len(state["gd"]["pulses"]), 1)
        pl0 = state["gd"]["pulses"][0]
        self.assertEqual(len(pl0), 3)
        self.assertTrue(0.0 <= pl0[1] <= 1.0)
        self.assertGreaterEqual(len(pl0[2]), 4)  # flat [x0, y0, x1, y1, ...]

        # Verify constant-speed pulse duration = steps / speed_tps and infects target upon arrival
        first_pulse = match.pulses[0]
        expected_dur = max(1, len(first_pulse.path) - 1) / protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_EASY]
        self.assertAlmostEqual(first_pulse.duration, expected_dur, places=5)
        target = first_pulse.target
        match.tick(now=first_pulse.start_at + first_pulse.duration + 0.05)
        self.assertIn(target, match.enemy_tiles)

        # Mid-path break-point fallback infection: T2 broken while heading to T4 -> pulse infects T2 and stops!
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        in_dx = 1 if e_poi.x < match.width // 2 else -1
        t_edge = (e_poi.x + in_dx, e_poi.y)
        t1 = (e_poi.x + 2 * in_dx, e_poi.y)
        t2 = (e_poi.x + 3 * in_dx, e_poi.y)
        t3 = (e_poi.x + 4 * in_dx, e_poi.y)
        t4 = (e_poi.x + 5 * in_dx, e_poi.y)
        match.pulses.clear()
        match.enemy_tiles.clear()
        match._add_enemy_tile(t1)
        match._add_enemy_tile(t2)
        match._add_enemy_tile(t3)
        path = [(e_poi.x, e_poi.y), t_edge, t1, t2, t3, t4]
        speed_tps = protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_EASY]
        pulse_start = t0 + 5.0
        match.pulses.append(
            gd.NeoplasmPulse(
                pid=999,
                poi_id=e_poi.id,
                path=path,
                flat_path=[c for pt in path for c in pt],
                target=t4,
                start_at=pulse_start,
                duration=(len(path) - 1) / speed_tps,
            )
        )
        # Destroy T2 (which also collapses T3, leaving T1 connected!)
        match._destroy_enemy_tile(t2)
        self.assertNotIn(t2, match.enemy_tiles)
        self.assertNotIn(t3, match.enemy_tiles)
        # Advance pulse to reach index 3 -> T2 at t = pulse_start + 3 / speed_tps
        match.tick(now=pulse_start + 3.05 / speed_tps)
        self.assertIn(t2, match.enemy_tiles)
        self.assertNotIn(t4, match.enemy_tiles)
        self.assertNotIn(999, {pl.pid for pl in match.pulses})

    def test_pulse_speed_dot_events_and_sound_cues(self) -> None:
        # 1. Direct pulse launches have no artificial radius/step caps and use GD_PULSE_SPEED_BY_DIFF (5.0 on HARD)
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD)
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        match.enemy_tiles.clear()
        match.pulses.clear()
        in_dx = -1 if e_poi.x > match.width // 2 else 1
        for dist_step in range(2, 26):
            tx = e_poi.x + in_dx * dist_step
            if 1 <= tx < match.width - 1 and (tx, e_poi.y) not in match._poi_by_tile:
                match._add_enemy_tile((tx, e_poi.y))
        for _ in range(12):
            if not match._launch_neoplasm_pulse(e_poi, match.start_time + 1.0):
                break
        self.assertGreater(len(match.pulses), 8)
        for pl in match.pulses:
            self.assertAlmostEqual(
                pl.duration,
                (len(pl.path) - 1) / protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_HARD],
                places=5,
            )

        # 2. Infected green tile DoT is doubled to 20.0 HP/s
        p1 = match.players[0]
        p1.x, p1.y = 15, 15
        p1.hp = 100.0
        match.pulses.clear()
        match.enemy_tiles.clear()
        match.units.clear()
        match._add_enemy_tile((15, 15))
        match.tick(now=match.start_time + 1.0)
        p1.hp = 100.0
        match.units.clear()
        match.tick(now=match.start_time + 2.0)
        self.assertAlmostEqual(p1.hp, 80.0, places=1)

        # 3. Explicit events: ALLY_HIT_POI, ENEMY_HIT_POI, and STRAY_BATCH_SPAWN
        evts_ally: list[dict] = []
        a_unit = match._spawn_unit("ALLY", e_poi.x, e_poi.y, 1, "ALLY", "poi", speed=0.0)
        match._resolve_unit_interactions(a_unit, evts_ally)
        self.assertTrue(
            any(e["kind"] == "ALLY_HIT_POI" and e["poi_id"] == e_poi.id for e in evts_ally),
            f"Missing ALLY_HIT_POI in {evts_ally}",
        )

        ally_poi = next(p for p in match.pois if p.owner == "ALLY")
        evts_enemy: list[dict] = []
        e_unit = match._spawn_unit("ENEMY", ally_poi.x, ally_poi.y, 1, "CAPTURER", "poi", speed=0.0)
        match._resolve_unit_interactions(e_unit, evts_enemy)
        self.assertTrue(
            any(e["kind"] == "ENEMY_HIT_POI" and e["poi_id"] == ally_poi.id for e in evts_enemy),
            f"Missing ENEMY_HIT_POI in {evts_enemy}",
        )

        neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
        evts_neutral: list[dict] = []
        e_unit2 = match._spawn_unit("ENEMY", neutral_poi.x, neutral_poi.y, 1, "CAPTURER", "poi", speed=0.0)
        match._resolve_unit_interactions(e_unit2, evts_neutral)
        self.assertTrue(
            any(e["kind"] == "ENEMY_HIT_POI" and e["poi_id"] == neutral_poi.id for e in evts_neutral),
            f"Missing ENEMY_HIT_POI for Neutral capture in {evts_neutral}",
        )

        match.units.clear()
        match._add_enemy_tile((20, 20))
        match._stray_spawn_timer = 0.01
        stray_evts = match.tick(now=match.start_time + 2.05)
        batch_evts = [e for e in stray_evts if e["kind"] == "STRAY_BATCH_SPAWN"]
        self.assertEqual(len(batch_evts), 1)
        self.assertGreaterEqual(batch_evts[0]["count"], 3)

        # 4. SoundBank has stray_spawn, ally_hit_poi, enemy_hit_poi, player_hurt cues & volumes
        import sound_fx

        for cue in ("stray_spawn", "ally_hit_poi", "enemy_hit_poi", "player_hurt"):
            self.assertIn(cue, sound_fx.SoundBank._VOLUMES)
        self.assertAlmostEqual(sound_fx.SoundBank._VOLUMES["stray_spawn"], 0.38, places=2)
        bank = sound_fx.SoundBank()
        if bank.enabled:
            for cue in ("stray_spawn", "ally_hit_poi", "enemy_hit_poi", "player_hurt"):
                self.assertIn(cue, bank.sounds)

    def test_yellow_currency_pool_split_and_center_poi_double_rate(self) -> None:
        # 1 player: 3 side Ally POIs -> 3.0 Y/s; capturing Center POI adds +2.0 Y/s -> 5.0 Y/s
        m1 = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        p1 = m1.players[0]
        p1.x, p1.y = 0, 0
        p1.yellow_coins = 0.0
        m1.tick(now=m1.start_time + 1.0)
        self.assertAlmostEqual(p1.yellow_coins, 3.0, places=2)

        center = next(p for p in m1.pois if p.is_center)
        center.owner = "ALLY"
        p1.yellow_coins = 0.0
        m1.tick(now=m1.start_time + 2.0)
        self.assertAlmostEqual(p1.yellow_coins, 5.0, places=2)

        # 2 players: pool of 5.0 Y/s splits evenly -> 2.5 Y/s each
        m2 = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_EASY)
        next(p for p in m2.pois if p.is_center).owner = "ALLY"
        for p in m2.players:
            p.x, p.y = 0, 0
            p.yellow_coins = 0.0
        m2.tick(now=m2.start_time + 1.0)
        for p in m2.players:
            self.assertAlmostEqual(p.yellow_coins, 2.5, places=2)

        # 4 players: 3 side Ally POIs (3.0 Y/s) splits evenly -> 0.75 Y/s each
        m4 = self._open_match(num_players=4, difficulty=protocol.GD_DIFF_EASY)
        for p in m4.players:
            p.x, p.y = 0, 0
            p.yellow_coins = 0.0
        m4.tick(now=m4.start_time + 2.0)
        for p in m4.players:
            self.assertAlmostEqual(p.yellow_coins, 1.5, places=2)

    def test_ally_ai_targets_and_captures_neutral_poi_with_5s_delay_and_no_enemy_capture_spawn(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        t0 = match.start_time
        match.players[0].x, match.players[0].y = 0, 0
        match.units.clear()
        match.enemy_tiles.clear()
        # Suppress other Ally POIs & global Enemy timer so we isolate the captured POI
        for poi in match.pois:
            if poi.owner == "ALLY":
                poi.spawn_timer = -9999.0
        match._enemy_spawn_timer = 9999.0
        match._stray_spawn_timer = 9999.0

        # Verify _ff_ally_targets includes Neutral POI center flag
        neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
        match._ff_dirty = True
        match._refresh_flow_fields(1.0)
        self.assertIsNotNone(match._ff_ally_targets)
        self.assertEqual(match._ff_ally_targets[neutral_poi.y * match.width + neutral_poi.x], 0)

        # Ally AI stepping on Neutral POI center flag: emits ALLY_HIT_POI, flips to ALLY, dies,
        # spawns 0 immediate Ally units, and sets capture_spawn_delay = 5.0 (waits exact 5.0s for first unit)!
        evts: list[dict] = []
        ally = match._spawn_unit("ALLY", neutral_poi.x, neutral_poi.y, 1, "ALLY", "poi", speed=0.0)
        match._resolve_unit_interactions(ally, evts)
        self.assertEqual(neutral_poi.owner, "ALLY")
        self.assertEqual(neutral_poi.hp, 100.0)
        self.assertAlmostEqual(neutral_poi.capture_spawn_delay, 5.0, places=5)
        self.assertEqual(neutral_poi.spawn_timer, 0.0)
        self.assertAlmostEqual(match.get_dev_stats_payload()["ally_next_spawn"], 5.0, places=1)
        self.assertNotIn(ally.uid, {u.uid for u in match.units})
        self.assertTrue(any(e["kind"] == "ALLY_HIT_POI" and e["poi_id"] == neutral_poi.id for e in evts))
        self.assertTrue(any(e["kind"] == "POI_CAPTURED" and e["poi_id"] == neutral_poi.id and e["owner"] == "ALLY" for e in evts))
        self.assertEqual([u for u in match.units if u.team == "ALLY"], [])

        # At +4.9s: still 0 Ally units spawned; at +5.05s: 1st Ally unit spawns, capture_spawn_delay == 0.0, spawn_timer == 0.0!
        match.tick(now=t0 + 4.9)
        self.assertEqual([u for u in match.units if u.team == "ALLY"], [])
        match.tick(now=t0 + 5.05)
        spawned_allies = [u for u in match.units if u.team == "ALLY"]
        self.assertEqual(len(spawned_allies), 1)
        self.assertEqual((spawned_allies[0].home_x, spawned_allies[0].home_y), (neutral_poi.x, neutral_poi.y))
        self.assertEqual(neutral_poi.capture_spawn_delay, 0.0)
        self.assertEqual(neutral_poi.spawn_timer, 0.0)

        # Next spawn uses dynamic exponential _ally_spawn_interval (not 5.0s!)
        dyn_iv = match._ally_spawn_interval()
        self.assertGreater(dyn_iv, 10.0)
        match.units.clear()
        match.tick(now=t0 + 5.05 + dyn_iv - 0.15)
        self.assertEqual([u for u in match.units if u.team == "ALLY"], [])
        match.tick(now=t0 + 5.05 + dyn_iv + 0.10)
        self.assertEqual(len([u for u in match.units if u.team == "ALLY"]), 1)

        # Enemy capture does NOT spawn an instant Enemy unit (Enemy spawns come only from global timer / stray / Assassin)
        match.units.clear()
        ally_poi = next(p for p in match.pois if p.owner == "ALLY" and p.id != neutral_poi.id)
        match._flip_poi_to_enemy(ally_poi, [])
        self.assertEqual(ally_poi.spawn_timer, 0.0)
        self.assertEqual(ally_poi.capture_spawn_delay, 0.0)
        self.assertEqual([u for u in match.units if u.team == "ENEMY"], [])

        # Cap enforcement: when Ally units are already at 5 * ally_poi_count, delayed 5s spawn does NOT exceed cap
        match.units.clear()
        next_neutral = next(p for p in match.pois if p.owner == "NEUTRAL")
        future_ally_pois = sum(1 for p in match.pois if p.owner == "ALLY") + 1
        for _ in range(5 * future_ally_pois):
            match._spawn_unit("ALLY", 0, 0, 1, "ALLY", "poi", speed=0.0)
        before_cnt = sum(1 for u in match.units if u.team == "ALLY")
        match._flip_poi_to_ally(next_neutral, [], [])
        match.tick(now=t0 + 5.05 + dyn_iv + 5.20)
        self.assertEqual(sum(1 for u in match.units if u.team == "ALLY"), before_cnt)

    def test_mandatory_neutral_transition_prunes_tiles_clears_pulses_and_delayed_ally_spawn(self) -> None:
        # 1. Player draining Enemy POI -> NEUTRAL prunes enemy tiles & pulses, spawns 0 defenders;
        #    5s later -> ALLY sets 5.0s delayed first-unit spawn (0 instant units, 1 unit 5.0s later)
        m_e = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        t0 = m_e.start_time
        e_poi = next(p for p in m_e.pois if p.owner == "ENEMY")
        p1 = m_e.players[0]
        m_e.units.clear()
        m_e.enemy_tiles.clear()
        m_e.pulses.clear()
        for poi in m_e.pois:
            if poi.owner == "ALLY":
                poi.spawn_timer = -9999.0
        m_e._enemy_spawn_timer = 9999.0
        m_e._stray_spawn_timer = 9999.0
        # Attach enemy tile & active pulse to e_poi (inward so always inside board)
        e_in = -1 if e_poi.x > m_e.width // 2 else 1
        e_tile = (e_poi.x + 2 * e_in, e_poi.y)
        m_e._add_enemy_tile(e_tile)
        m_e.pulses.append(
            gd.NeoplasmPulse(
                pid=77,
                poi_id=e_poi.id,
                path=[(e_poi.x, e_poi.y), (e_poi.x + e_in, e_poi.y), e_tile],
                flat_path=[e_poi.x, e_poi.y, e_poi.x + e_in, e_poi.y, e_tile[0], e_tile[1]],
                target=e_tile,
                start_at=t0,
                duration=2.0,
            )
        )
        e_poi.hp = 20.0
        p1.x, p1.y = e_poi.x, e_poi.y
        evts_n = m_e.tick(now=t0 + 1.05)
        self.assertEqual(e_poi.owner, "NEUTRAL")
        self.assertEqual(e_poi.hp, 0.0)
        self.assertEqual(e_poi.capture_progress, 0.0)
        self.assertEqual(e_poi.spawn_timer, 0.0)
        self.assertNotIn(e_tile, m_e.enemy_tiles)
        self.assertFalse(any(pl.poi_id == e_poi.id for pl in m_e.pulses))
        self.assertEqual([u for u in m_e.units if (u.x, u.y) == (e_poi.x, e_poi.y)], [])
        self.assertTrue(
            any(
                e["kind"] == "POI_NEUTRALIZED"
                and e["poi_id"] == e_poi.id
                and e["prev_owner"] == "ENEMY"
                and e["x"] == e_poi.x
                and e["y"] == e_poi.y
                for e in evts_n
            )
        )
        # Keep standing 5.0s -> NEUTRAL -> ALLY: 0 instant units, capture_spawn_delay = 5.0, spawns 1 Ally unit 5.0s later!
        m_e.tick(now=t0 + 6.00)  # 4.95s -> 99% neutral
        self.assertEqual(e_poi.owner, "NEUTRAL")
        m_e.units.clear()
        evts_a = m_e.tick(now=t0 + 6.10)  # +0.10s -> 100% ALLY!
        self.assertEqual(e_poi.owner, "ALLY")
        self.assertAlmostEqual(e_poi.capture_spawn_delay, 5.0, places=5)
        self.assertEqual(e_poi.spawn_timer, 0.0)
        self.assertTrue(any(e["kind"] == "POI_CAPTURED" and e["owner"] == "ALLY" and e["poi_id"] == e_poi.id for e in evts_a))
        self.assertEqual(len([u for u in m_e.units if u.team == "ALLY"]), 0)
        m_e.tick(now=t0 + 11.15)  # +5.05s after capture -> spawns 1 Ally defender
        self.assertEqual(len([u for u in m_e.units if u.team == "ALLY" and (u.home_x, u.home_y) == (e_poi.x, e_poi.y)]), 1)

        # 2. Enemy AI draining Ally POI across Easy (3+1), Medium (2+1), Hard (1+1)
        for diff, hits_to_neut in (
            (protocol.GD_DIFF_EASY, 3),
            (protocol.GD_DIFF_MEDIUM, 2),
            (protocol.GD_DIFF_HARD, 1),
        ):
            with self.subTest(difficulty=diff, hits_to_neut=hits_to_neut):
                m = self._open_match(num_players=1, difficulty=diff)
                m.players[0].x, m.players[0].y = 15, 15
                m.units.clear()
                m.ally_tiles.clear()
                ally_poi = next(p for p in m.pois if p.owner == "ALLY")
                # Attach an Ally tile exclusively to ally_poi along inward axis
                a_in = 1 if ally_poi.x < m.width // 2 else -1
                test_tile = (ally_poi.x + 2 * a_in, ally_poi.y)
                if test_tile in m._poi_by_tile:
                    a_in_y = 1 if ally_poi.y < m.height // 2 else -1
                    test_tile = (ally_poi.x, ally_poi.y + 2 * a_in_y)
                m._add_ally_tile(test_tile)
                last_evts: list[dict] = []
                for h in range(hits_to_neut):
                    last_evts = []
                    u = m._spawn_unit("ENEMY", ally_poi.x, ally_poi.y, 1, "CAPTURER", "poi", speed=0.0)
                    m._resolve_unit_interactions(u, last_evts)
                    if h < hits_to_neut - 1:
                        self.assertEqual(ally_poi.owner, "ALLY")
                # After hits_to_neut: NEUTRAL, ally tile pruned, 0 Enemy defenders spawned!
                self.assertEqual(ally_poi.owner, "NEUTRAL")
                self.assertNotIn(test_tile, m.ally_tiles)
                self.assertEqual(len([u for u in m.units if u.team == "ENEMY" and (u.x, u.y) == (ally_poi.x, ally_poi.y)]), 0)
                self.assertTrue(
                    any(e["kind"] == "POI_NEUTRALIZED" and e["prev_owner"] == "ALLY" and e["poi_id"] == ally_poi.id for e in last_evts)
                )

                # 1 additional Enemy hit captures NEUTRAL -> ENEMY and spawns 0 instant Enemy units!
                cap_evts: list[dict] = []
                u_fin = m._spawn_unit("ENEMY", ally_poi.x, ally_poi.y, 1, "CAPTURER", "poi", speed=0.0)
                m._resolve_unit_interactions(u_fin, cap_evts)
                self.assertEqual(ally_poi.owner, "ENEMY")
                self.assertTrue(
                    any(
                        e["kind"] == "POI_CAPTURED"
                        and e["owner"] == "ENEMY"
                        and e["poi_id"] == ally_poi.id
                        and e["x"] == ally_poi.x
                        and e["y"] == ally_poi.y
                        for e in cap_evts
                    )
                )
                self.assertEqual(len([u for u in m.units if u.team == "ENEMY"]), 0)

    def test_sound_bank_split_ally_and_enemy_capture_cues_and_compat_alias(self) -> None:
        import sound_fx

        self.assertAlmostEqual(sound_fx.SoundBank._VOLUMES["stray_spawn"], 0.38, places=2)
        for cue in ("poi_capture_ally", "poi_capture_enemy", "poi_capture"):
            self.assertIn(cue, sound_fx.SoundBank._VOLUMES)
        bank = sound_fx.SoundBank()
        if bank.enabled:
            self.assertIn("poi_capture_ally", bank.sounds)
            self.assertIn("poi_capture_enemy", bank.sounds)
            self.assertIn("poi_capture", bank.sounds)
            self.assertIs(bank.sounds["poi_capture"], bank.sounds["poi_capture_ally"])
            self.assertNotEqual(
                bank.sounds["poi_capture_ally"].get_raw(),
                bank.sounds["poi_capture_enemy"].get_raw(),
            )

    def test_dev_stats_payload_keys_values_and_stray_tick_tracking(self) -> None:
        m = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_HARD)
        m._add_enemy_tile((15, 15))
        m._stray_spawn_timer = 0.01
        m.tick(now=m.start_time + 0.05)

        stats = m.get_dev_stats_payload()
        expected_keys = {
            "atk_pct",
            "cap_pct",
            "enemy_level",
            "enemy_level_min",
            "enemy_poi_levels",
            "max_enemy_level",
            "unique_enemy_pois",
            "last_stray_batch",
            "next_stray_sec",
            "enemy_poi_units",
            "enemy_poi_cap",
            "stray_units",
            "stray_cap",
            "ally_units",
            "ally_poi_cap",
            "ally_buy_cap",
            "pulse_cap",
            "pulse_cd",
            "pulse_rate",
            "pulse_speed",
            "active_pulses",
            "enemy_next_spawn",
            "ally_next_spawn",
            "next_enemy_poi_spawn",
            "next_ally_poi_spawn",
            "enemy_tile_pct",
            "ally_tile_pct",
            "yellow_pool_rate",
            "next_red_coin_sec",
            "tick_ms",
            "maze_kind",
        }
        self.assertEqual(set(stats.keys()), expected_keys)
        self.assertEqual(stats["atk_pct"] + stats["cap_pct"], 100)
        self.assertEqual(stats["maze_kind"], "V1-ASYM")
        self.assertEqual(stats["max_enemy_level"], 5)
        self.assertEqual(stats["enemy_level_min"], 1)
        self.assertEqual(stats["enemy_poi_levels"], [1, 1, 1])
        self.assertEqual(stats["stray_cap"], 76)      # Hard P=2: hi_batch=round(25*1.5)=38 -> 2*38=76
        self.assertEqual(stats["enemy_poi_cap"], 6)   # 3 Enemy POIs * 2
        self.assertEqual(stats["ally_poi_cap"], 10)   # 2 Ally POIs * 5
        self.assertEqual(stats["ally_buy_cap"], 0)    # Unlimited Reinforcement buy
        self.assertGreaterEqual(stats["last_stray_batch"], 15)
        self.assertEqual(stats["pulse_cap"], 5)       # Hard P=2: 4 + round(3*log2(2)/log2(5)) = 5
        self.assertAlmostEqual(stats["pulse_cd"], 0.1, places=2)
        self.assertAlmostEqual(stats["pulse_rate"], 10.0, places=2)
        self.assertAlmostEqual(stats["pulse_speed"], protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_HARD], places=2)
        self.assertIsNotNone(stats["enemy_next_spawn"])
        self.assertIsNotNone(stats["ally_next_spawn"])
        self.assertEqual(stats["next_enemy_poi_spawn"], stats["enemy_next_spawn"])
        self.assertEqual(stats["next_ally_poi_spawn"], stats["ally_next_spawn"])
        self.assertGreaterEqual(stats["tick_ms"], 0.0)
        # Verify JSON serializable
        protocol.encode_packet(stats)

        # When 0 Enemy POIs remain, enemy_next_spawn is None while next_enemy_poi_spawn stays 0.0
        for p in m.pois:
            if p.owner == "ENEMY":
                p.owner = "NEUTRAL"
        stats_no_e = m.get_dev_stats_payload()
        self.assertIsNone(stats_no_e["enemy_next_spawn"])
        self.assertEqual(stats_no_e["next_enemy_poi_spawn"], 0.0)

        m_v2 = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_EASY, protocol.DENSITY_SPARSE, 3, maze_gen=protocol.MAZE_GEN_V2),
            _make_players(1),
            seed=9,
            countdown_sec=0.0,
        )
        self.assertEqual(m_v2.get_dev_stats_payload()["maze_kind"], "V2-EXP")

    def test_flag_center_only_ai_hits_and_attacker_flag_capture(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        match.players[0].x, match.players[0].y = 15, 15  # Move player away from POIs
        neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
        ally_poi = next(p for p in match.pois if p.owner == "ALLY")

        # Outer 3x3 ring of Neutral POI does NOT trigger AI capture!
        cap_ring = match._spawn_unit("ENEMY", neutral_poi.x - 1, neutral_poi.y, 1, "CAPTURER", "poi", speed=0.0)
        match._resolve_unit_interactions(cap_ring)
        self.assertEqual(neutral_poi.owner, "NEUTRAL")
        self.assertIn(cap_ring.uid, {u.uid for u in match.units})

        # Outer 3x3 ring of Ally POI does NOT trigger AI damage!
        cap_ring2 = match._spawn_unit("ENEMY", ally_poi.x + 1, ally_poi.y, 1, "CAPTURER", "poi", speed=0.0)
        match._resolve_unit_interactions(cap_ring2)
        self.assertEqual(ally_poi.hp, 100.0)
        self.assertIn(cap_ring2.uid, {u.uid for u in match.units})

        # Exact flag center (poi.x, poi.y) DOES trigger capture/damage even for an ATTACKER!
        atk_flag = match._spawn_unit("ENEMY", neutral_poi.x, neutral_poi.y, 1, "ATTACKER", "poi", speed=0.0)
        match._resolve_unit_interactions(atk_flag)
        self.assertEqual(neutral_poi.owner, "ENEMY")
        self.assertNotIn(atk_flag.uid, {u.uid for u in match.units})

    def test_game_start_all_poi_unit_spawn_after_countdown_and_difficulty_speed_buffs(self) -> None:
        # 1. With countdown_sec=0.0: every starting Ally & Enemy POI immediately spawns 1 unit at match start
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        ally_pois = [p for p in match.pois if p.owner == "ALLY"]
        enemy_pois = [p for p in match.pois if p.owner == "ENEMY"]
        self.assertTrue(match._initial_units_spawned)
        init_allies = [u for u in match.units if u.team == "ALLY"]
        init_enemies = [u for u in match.units if u.team == "ENEMY" and u.source == "poi"]
        self.assertEqual(len(init_allies), len(ally_pois))
        self.assertEqual(len(init_enemies), len(enemy_pois))
        self.assertEqual({(u.x, u.y) for u in init_allies}, {(p.x, p.y) for p in ally_pois})
        self.assertEqual({(u.x, u.y) for u in init_enemies}, {(p.x, p.y) for p in enemy_pois})
        for p in ally_pois:
            self.assertEqual(p.spawn_timer, 0.0)

        # 2. With countdown_sec=3.0: 0 units during countdown; spawns 1 per Ally & Enemy POI right when countdown hits 0
        m_cd = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_HARD, protocol.DENSITY_SPARSE, 3),
            _make_players(1),
            seed=55,
            countdown_sec=3.0,
        )
        self.assertFalse(m_cd._initial_units_spawned)
        self.assertEqual(len(m_cd.units), 0)
        m_cd.tick(now=m_cd.start_time + 1.0)
        m_cd.tick(now=m_cd.start_time + 2.9)
        self.assertFalse(m_cd._initial_units_spawned)
        self.assertEqual(len(m_cd.units), 0)
        # First tick right at play_start_time (countdown == 0) triggers the one-time initial spawn
        m_cd.tick(now=m_cd.play_start_time)
        self.assertTrue(m_cd._initial_units_spawned)
        cd_ally_pois = [p for p in m_cd.pois if p.owner == "ALLY"]
        cd_enemy_pois = [p for p in m_cd.pois if p.owner == "ENEMY"]
        self.assertEqual(len([u for u in m_cd.units if u.team == "ALLY"]), len(cd_ally_pois))
        self.assertEqual(len([u for u in m_cd.units if u.team == "ENEMY" and u.source == "poi"]), len(cd_enemy_pois))
        for p in cd_ally_pois:
            self.assertEqual(p.spawn_timer, 0.0)
        # Subsequent immediate tick does NOT double-spawn
        m_cd.tick(now=m_cd.play_start_time + 0.05)
        self.assertEqual(len([u for u in m_cd.units if u.team == "ALLY"]), len(cd_ally_pois))
        self.assertEqual(len([u for u in m_cd.units if u.team == "ENEMY" and u.source == "poi"]), len(cd_enemy_pois))

        # 3. Speed multipliers: Ally unchanged (1.125 Easy/Med, 2.25 Hard);
        # POI Enemy uses full range [0.25..1.50]*mult*1.5; Stray Enemy uses high-end [1.10..1.50]*mult*1.5!
        for diff, ally_spd, min_e, max_e, min_stray in (
            (protocol.GD_DIFF_EASY, 1.125, 0.5625, 3.375, 2.475),
            (protocol.GD_DIFF_MEDIUM, 1.125, 0.5625, 3.375, 2.475),
            (protocol.GD_DIFF_HARD, 2.25, 1.125, 6.75, 4.95),
        ):
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=1, difficulty=diff)
                a = m._spawn_unit("ALLY", 5, 5, 1, "ALLY", "poi")
                self.assertAlmostEqual(a.speed, ally_spd, places=5)
                for _ in range(15):
                    e = m._spawn_unit("ENEMY", 25, 25, 1, "ATTACKER", "poi")
                    self.assertTrue(min_e - 1e-6 <= e.speed <= max_e + 1e-6, f"Enemy speed {e.speed} outside [{min_e}, {max_e}]")
                for _ in range(15):
                    s = m._spawn_unit("ENEMY", 25, 25, 1, "ATTACKER", "stray")
                    self.assertTrue(
                        min_stray - 1e-6 <= s.speed <= max_e + 1e-6,
                        f"Stray speed {s.speed} outside high-end [{min_stray}, {max_e}]",
                    )

    def test_multi_poi_shared_supply_line_survives_single_poi_loss(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        # Position two Ally POIs at (4, 4) & (4, 16) and two Enemy POIs at (30, 4) & (30, 16) cleanly
        a1, a2 = [p for p in match.pois if p.owner == "ALLY"][:2]
        e1, e2 = [p for p in match.pois if p.owner == "ENEMY"][:2]
        a1.x, a1.y = 4, 4
        a2.x, a2.y = 4, 16
        e1.x, e1.y = 30, 4
        e2.x, e2.y = 30, 16
        for poi in match.pois:
            if poi.id not in (a1.id, a2.id, e1.id, e2.id) and not poi.is_center:
                poi.x, poi.y = 17, 30
        match._rebuild_poi_caches()

        ally_chain = [(4, y) for y in range(6, 15)]
        for pos in ally_chain:
            match._add_ally_tile(pos)

        # Lose Ally POI 1 -> chain MUST survive because Ally POI 2 still feeds it!
        match._flip_poi_to_enemy(a1)
        for pos in ally_chain:
            self.assertIn(pos, match.ally_tiles)

        # Lose Ally POI 2 as well -> now disconnected from ALL Ally POIs -> entire chain collapses!
        match._flip_poi_to_enemy(a2)
        for pos in ally_chain:
            self.assertNotIn(pos, match.ally_tiles)

        enemy_chain = [(30, y) for y in range(6, 15)]
        for pos in enemy_chain:
            match._add_enemy_tile(pos)

        # Reclaim Enemy POI 1 -> chain survives via Enemy POI 2!
        match._flip_poi_to_ally(e1, [])
        for pos in enemy_chain:
            self.assertIn(pos, match.enemy_tiles)

        # Reclaim Enemy POI 2 -> now disconnected from ALL Enemy POIs -> chain collapses!
        match._flip_poi_to_ally(e2, [])
        for pos in enemy_chain:
            self.assertNotIn(pos, match.enemy_tiles)

    def test_spawned_units_resolve_collision_on_spawn_tile_immediately(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        p1 = match.players[0]
        t0 = match.start_time

        # 1. Stray Enemy spawns directly on player's tile -> damages player & dies immediately
        match.units.clear()
        match.enemy_tiles.clear()
        match._add_enemy_tile((15, 15))
        p1.x, p1.y = 15, 15
        p1.hp = 100.0
        match._stray_spawn_timer = 0.01
        match.tick(now=t0 + 0.02)
        self.assertLess(p1.hp, 100.0, "Stray enemy spawning on player tile must damage player immediately")

        # 2. Bought Ally unit spawns on Ally POI occupied by an Enemy unit -> resolves collision immediately
        a_poi = next(p for p in match.pois if p.owner == "ALLY")
        match.units.clear()
        enemy = match._spawn_unit("ENEMY", a_poi.x, a_poi.y, level=1, role="ATTACKER", source="poi", speed=0.0)
        p1.x, p1.y = a_poi.x, a_poi.y
        p1.hp = 100.0
        p1.knocked_out = False
        p1.yellow_coins = 200.0
        p1.ally_buy_cd = 0.0
        evts = match.apply_buy_ally_unit("p1", now=t0 + 0.1)
        self.assertTrue(any(e["kind"] == "ALLY_BOUGHT" for e in evts))
        self.assertNotIn(enemy, match.units, "Bought Ally spawning on Enemy unit must collide immediately")

    def test_first_tick_after_countdown_does_not_leak_countdown_into_dt(self) -> None:
        match = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_EASY, protocol.DENSITY_SPARSE, 3),
            _make_players(1),
            seed=42,
            countdown_sec=3.0,
        )
        # No intermediate ticks during the 3s countdown; first tick is 0.1s after play_start_time
        p1 = match.players[0]
        p1.yellow_coins = 0.0
        match.tick(now=match.play_start_time + 0.1)
        # With 3 Ally POIs, 0.1s yields 0.3 yellow coins (if 3s countdown leaked, it would be ~9.3)
        self.assertLess(p1.yellow_coins, 1.0, f"Countdown leaked into dt: yellow_coins={p1.yellow_coins}")

    def test_revive_with_zero_ally_pois_sets_can_paint_false(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        p1 = match.players[0]
        for poi in match.pois:
            if poi.owner == "ALLY":
                poi.owner = "NEUTRAL"
        match.ally_tiles.clear()
        p1.knocked_out = True
        p1.hp = 0.0
        p1.lives = 2
        evts = match.apply_revive("p1", now=match.start_time + 1.0)
        self.assertTrue(any(e["kind"] == "PLAYER_REVIVED" for e in evts))
        self.assertFalse(p1.can_paint, "Reviving onto non-ally territory must keep can_paint=False")

    def test_neoplasm_pulse_infinite_range_and_spread_radius(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD)
        n = match.width  # 35 -> old max_radius=42, old max_steps=49; now infinite!

        # Isolate one Enemy POI at (2, 2); move all other POIs far away into bottom-right corner
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        e_poi.x, e_poi.y = 2, 2
        for idx, poi in enumerate(match.pois):
            if poi.id != e_poi.id:
                poi.x, poi.y = n - 3, n - 3 - (idx % 2) * 5
        match._rebuild_poi_caches()
        match.enemy_tiles.clear()
        match.ally_tiles.clear()
        match.pulses.clear()

        # Seal the entire grid and carve a single 1-tile-wide snake corridor from (2, 2) of length 65+ steps
        all_walls = protocol.WALL_UP | protocol.WALL_RIGHT | protocol.WALL_DOWN | protocol.WALL_LEFT
        match.walls = [[all_walls] * n for _ in range(n)]
        corridor: list[tuple[int, int]] = [(2, 2)]
        for x in range(3, 30):
            corridor.append((x, 2))
        corridor.append((29, 3))
        corridor.append((29, 4))
        for x in range(28, 1, -1):
            corridor.append((x, 4))
        corridor.append((2, 5))
        corridor.append((2, 6))
        for x in range(3, 15):
            corridor.append((x, 6))
        self.assertGreater(len(corridor), 65)

        for (x1, y1), (x2, y2) in zip(corridor, corridor[1:]):
            gd._open_border(match.walls, x1, y1, x2, y2)
        # Open a side-pocket neutral tile at step 60 (well beyond old max_steps=49!)
        far_parent = corridor[59]
        far_target = (far_parent[0], far_parent[1] + 1)
        gd._open_border(match.walls, far_parent[0], far_parent[1], far_target[0], far_target[1])
        match._rebuild_neighbors()

        # Infect the entire corridor so ONLY far_target is a neutral frontier candidate
        e_zone = e_poi.zone_tiles()
        for pt in corridor:
            if pt not in e_zone:
                match._add_enemy_tile(pt)

        launched = match._launch_neoplasm_pulse(e_poi, match.start_time + 1.0)
        self.assertTrue(launched, "Infinite-range pulse must reach frontier >60 steps away")
        self.assertEqual(match.pulses[0].target, far_target)
        self.assertEqual(len(match.pulses[0].path) - 1, 60)

    def test_dynamic_global_enemy_spawn_scaling_clamping_cap_and_20s_ally_cycle(self) -> None:
        # Verify exponential Enemy spawn timer formula across Easy (8->4), Med (7->3), Hard (5->2)
        bounds_by_diff = {
            protocol.GD_DIFF_EASY: (8.0, 4.0),
            protocol.GD_DIFF_MEDIUM: (7.0, 3.0),
            protocol.GD_DIFF_HARD: (5.0, 2.0),
        }
        lam = 2.0
        denom = 1.0 - math.exp(-lam)
        for diff, (slow, fast) in bounds_by_diff.items():
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=1, difficulty=diff, seed=42)
                bases: list[float] = []
                for cnt in (1, 2, 3, 4, 5, 6, 8):
                    u = min(1.0, max(0.0, (cnt - 1) / 5.0))
                    factor = (1.0 - math.exp(-lam * u)) / denom
                    exp_base = fast + (slow - fast) * factor
                    exp_jit = 1.0 + 1.0 * factor
                    base, jit = m._enemy_spawn_window(cnt)
                    self.assertAlmostEqual(base, exp_base, places=5)
                    self.assertAlmostEqual(jit, exp_jit, places=5)
                    if cnt <= 6:
                        bases.append(base)
                    for _ in range(20):
                        iv = m._roll_enemy_spawn_interval(cnt)
                        self.assertTrue(exp_base - exp_jit - 1e-6 <= iv <= exp_base + exp_jit + 1e-6)
                # Endpoints exact: k=1 -> (fast, 1.0), k=6 -> (slow, 2.0)
                self.assertAlmostEqual(bases[0], fast, places=5)
                self.assertAlmostEqual(bases[-1], slow, places=5)
                # Strictly concave (steeper drop near 1 POI): deltas strictly decrease from k=1..5
                deltas = [bases[i + 1] - bases[i] for i in range(len(bases) - 1)]
                for d_lo, d_hi in zip(deltas, deltas[1:]):
                    self.assertGreater(d_lo, d_hi, f"{diff} curve not strictly concave: deltas={deltas}")

        # Verify Hard curve exact checkpoints: 2.00, 3.14, 3.91, 4.42, 4.77, 5.00
        m_hard = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD, seed=1)
        hard_vals = [round(m_hard._enemy_spawn_window(k)[0], 2) for k in range(1, 7)]
        self.assertEqual(hard_vals, [2.0, 3.14, 3.91, 4.42, 4.77, 5.0])

        # Verify clamping when Enemy POI count drops (6 -> 1 on Medium: max drops 9.0s -> 4.0s!)
        m_clamp = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM, seed=9)
        for idx, p in enumerate(m_clamp.pois):
            p.owner = "ENEMY" if idx < 6 else "ALLY"
        m_clamp._last_enemy_poi_count = 6
        m_clamp._enemy_spawn_timer = 8.5
        for p in [p for p in m_clamp.pois if p.owner == "ENEMY"][1:]:
            m_clamp._flip_poi_to_neutral(p, [])
        self.assertEqual(sum(1 for p in m_clamp.pois if p.owner == "ENEMY"), 1)
        self.assertLessEqual(m_clamp._enemy_spawn_timer, 4.0 + 1e-6)

        # Verify 0 -> 1 Enemy POI transition re-rolls global timer instead of keeping a stale ~0 residual
        m_zero = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM, seed=19)
        m_zero.players[0].x, m_zero.players[0].y = 0, 0
        m_zero.units.clear()
        m_zero._enemy_spawn_timer = 0.05
        for p in [p for p in m_zero.pois if p.owner == "ENEMY"]:
            m_zero._flip_poi_to_neutral(p, [])
        self.assertEqual(m_zero._last_enemy_poi_count, 0)
        neutral_target = next(p for p in m_zero.pois if p.owner == "NEUTRAL")
        m_zero._flip_poi_to_enemy(neutral_target, [])
        self.assertEqual(m_zero._last_enemy_poi_count, 1)
        base1, jit1 = m_zero._enemy_spawn_window(1)
        self.assertTrue(
            base1 - jit1 - 1e-6 <= m_zero._enemy_spawn_timer <= base1 + jit1 + 1e-6,
            f"0->1 transition must re-roll timer into [{base1 - jit1}, {base1 + jit1}], got {m_zero._enemy_spawn_timer}",
        )

        # Verify initial Enemy POI pulse_cooldown staggering on HARD (3 Enemy POIs -> 0.0, 0.1, 0.2)
        m_stag = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD, seed=21)
        e_cds = [round(p.pulse_cooldown, 3) for p in m_stag.pois if p.owner == "ENEMY"]
        self.assertEqual(e_cds, [0.0, 0.1, 0.2])

        # Verify 2 * len(enemy_pois) cap + level inheritance on global enemy spawn
        m_cap = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY, seed=11)
        e_poi = next(p for p in m_cap.pois if p.owner == "ENEMY")
        e_poi.enemy_level = 4
        m_cap.units.clear()
        m_cap.players[0].x, m_cap.players[0].y = 0, 0
        t = m_cap.start_time
        for step in range(4):
            m_cap._enemy_spawn_timer = 0.01
            t += 0.05
            m_cap.tick(now=t)
        poi_enemies = [u for u in m_cap.units if u.team == "ENEMY" and u.source == "poi"]
        self.assertEqual(len(poi_enemies), 2, "POI enemy unit count must cap at 2 * len(enemy_pois)")
        self.assertTrue(all(u.level == 4 for u in poi_enemies))

        # Verify dynamic exponential Ally spawn timer (5.0s at 1 POI -> ~8-10s at 2 POIs -> 30.0s at MAX_POIs/2+)
        half_max = max(2.0, len(m_cap.pois) / 2.0)
        self.assertAlmostEqual(m_cap._ally_spawn_interval(1), 5.0, places=5)
        iv2 = m_cap._ally_spawn_interval(2)
        self.assertTrue(7.5 <= iv2 <= 10.5, f"2-POI Ally interval {iv2:.2f}s outside ~8-10s band")
        self.assertAlmostEqual(m_cap._ally_spawn_interval(math.ceil(half_max)), 30.0, places=5)
        self.assertAlmostEqual(m_cap._ally_spawn_interval(len(m_cap.pois)), 30.0, places=5)
        # Strictly increasing exponential ratios up to half_max
        prev_iv = m_cap._ally_spawn_interval(1)
        for k in range(2, math.ceil(half_max) + 1):
            cur_iv = m_cap._ally_spawn_interval(k)
            self.assertGreater(cur_iv, prev_iv)
            prev_iv = cur_iv
        # Same formula across Easy/Medium/Hard (with equal total POI count)
        for diff in (protocol.GD_DIFF_EASY, protocol.GD_DIFF_MEDIUM, protocol.GD_DIFF_HARD):
            md = self._open_match(num_players=1, difficulty=diff, seed=3)
            hm = max(2.0, len(md.pois) / 2.0)
            self.assertAlmostEqual(md._ally_spawn_interval(1), 5.0, places=5)
            self.assertAlmostEqual(md._ally_spawn_interval(math.ceil(hm)), 30.0, places=5)

        # Live tick check with 1 Ally POI (5.0s cycle) and MAX_POIs/2 Ally POIs (30.0s cycle)
        ally_pois_all = [p for p in m_cap.pois if p.owner == "ALLY"]
        for p in ally_pois_all[1:]:
            p.owner = "NEUTRAL"
        a_poi = ally_pois_all[0]
        a_poi.spawn_timer = 0.0
        a_poi.capture_spawn_delay = 0.0
        m_cap.units.clear()
        t += 4.8
        m_cap.tick(now=t)
        self.assertEqual(sum(1 for u in m_cap.units if u.team == "ALLY"), 0)
        self.assertAlmostEqual(m_cap.get_dev_stats_payload()["ally_next_spawn"], 0.2, places=1)
        t += 0.3
        m_cap.tick(now=t)
        self.assertEqual(sum(1 for u in m_cap.units if u.team == "ALLY"), 1)
        self.assertLess(a_poi.spawn_timer, 0.35)

        # Raise to ceil(half_max) Ally POIs -> 30.0s cycle (does NOT spawn at 29.5s, DOES spawn at 30.1s)
        for p in m_cap.pois:
            if sum(1 for q in m_cap.pois if q.owner == "ALLY") >= math.ceil(half_max):
                break
            if p.owner == "NEUTRAL":
                p.owner = "ALLY"
                p.hp = 100.0
        for p in m_cap.pois:
            if p.owner == "ALLY":
                p.spawn_timer = 0.0
                p.capture_spawn_delay = 0.0
        m_cap.units.clear()
        t += 29.5
        m_cap.tick(now=t)
        self.assertEqual(sum(1 for u in m_cap.units if u.team == "ALLY"), 0)
        t += 0.6
        m_cap.tick(now=t)
        self.assertEqual(sum(1 for u in m_cap.units if u.team == "ALLY"), sum(1 for p in m_cap.pois if p.owner == "ALLY"))

    def test_red_coin_60s_blink_63s_despawn_5s_respawn_and_dual_scaled_cap(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY, seed=33)
        match.players[0].x, match.players[0].y = 0, 0
        t0 = match.start_time
        # Replace initial red coins with 1 known coin spawned at t0
        match.red_coins.clear()
        match.red_coin_spawned_at.clear()
        match._red_coin_respawn_timers.clear()
        match._red_coin_timer = 0.0
        match._spawn_red_coin()
        self.assertEqual(len(match.red_coins), 1)
        pos0, cid0 = next(iter(match.red_coins.items()))
        self.assertIn(cid0, match.red_coin_spawned_at)

        # At t0 + 59.0s: coin is NOT blinking (flag == 0)
        match._red_coin_timer = -999.0  # suppress periodic spawns during blink/despawn check
        match.tick(now=t0 + 59.0)
        rc_59 = [rc for rc in match.get_state_payload()["gd"]["red_coins"] if rc[0] == cid0]
        self.assertEqual(len(rc_59), 1)
        self.assertEqual(rc_59[0], [cid0, pos0[0], pos0[1], 0])

        # At t0 + 60.5s: coin IS blinking (flag == 1) and still present (60s + 3s blink = 63s)
        match.tick(now=t0 + 60.5)
        rc_60 = [rc for rc in match.get_state_payload()["gd"]["red_coins"] if rc[0] == cid0]
        self.assertEqual(len(rc_60), 1)
        self.assertEqual(rc_60[0], [cid0, pos0[0], pos0[1], 1])

        # At t0 + 62.9s: still present and blinking
        match.tick(now=t0 + 62.9)
        self.assertIn(cid0, match.red_coins.values())

        # Fill red coins to cap (4 for 35x35 P=1), then expire cid0 at t0 + 63.1s -> queues 5.0s delayed respawn!
        while len(match.red_coins) < 4:
            match._spawn_red_coin()
        self.assertEqual(len(match.red_coins), 4)
        match.tick(now=t0 + 63.1)
        self.assertNotIn(cid0, match.red_coins.values())
        self.assertNotIn(cid0, match.red_coin_spawned_at)
        self.assertEqual(len(match.red_coins), 3)
        self.assertEqual(len(match._red_coin_respawn_timers), 1)
        self.assertAlmostEqual(match._red_coin_respawn_timers[0], 5.0, places=5)

        # At +4.9s after despawn (t0 + 68.0s): replacement has NOT spawned yet
        match.tick(now=t0 + 68.0)
        self.assertEqual(len(match.red_coins), 3)
        self.assertEqual(len(match._red_coin_respawn_timers), 1)

        # At +5.05s after despawn (t0 + 68.15s): replacement coin spawns and fills cap back to 4!
        match.tick(now=t0 + 68.15)
        self.assertEqual(len(match.red_coins), 4)
        self.assertEqual(match._red_coin_respawn_timers, [])
        self.assertTrue(any(cid > cid0 for cid in match.red_coins.values()))

        # Picking up a red coin cleans up red_coin_spawned_at and does NOT queue a 5s despawn respawn
        pick_pos, pick_cid = next(iter(match.red_coins.items()))
        p1 = match.players[0]
        p1.x, p1.y = (pick_pos[0] - 1, pick_pos[1]) if pick_pos[0] > 0 else (pick_pos[0] + 1, pick_pos[1])
        move_dir = "RIGHT" if pick_pos[0] > 0 else "LEFT"
        match.apply_move("p1", move_dir, now=t0 + 68.2)
        self.assertNotIn(pick_pos, match.red_coins)
        self.assertNotIn(pick_cid, match.red_coin_spawned_at)
        self.assertEqual(match._red_coin_respawn_timers, [])

        # With countdown_sec=3.0, initial red coins measure age from play_start_time (not start_time):
        # they must NOT blink at start_time + 60.5s, and MUST blink at play_start_time + 60.1s!
        m_cd = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_EASY, protocol.DENSITY_SPARSE, 3),
            _make_players(1),
            seed=44,
            countdown_sec=3.0,
        )
        m_cd.players[0].x, m_cd.players[0].y = 0, 0
        m_cd._red_coin_timer = -999.0
        init_cids = set(m_cd.red_coins.values())
        self.assertGreaterEqual(len(init_cids), 2)
        m_cd.tick(now=m_cd.start_time + 60.5)
        rc_pre = [rc for rc in m_cd.get_state_payload()["gd"]["red_coins"] if rc[0] in init_cids]
        self.assertEqual(len(rc_pre), len(init_cids))
        self.assertTrue(all(rc[3] == 0 for rc in rc_pre), f"Coins blinked too early during countdown: {rc_pre}")
        m_cd.tick(now=m_cd.play_start_time + 60.1)
        rc_blink = [rc for rc in m_cd.get_state_payload()["gd"]["red_coins"] if rc[0] in init_cids]
        self.assertEqual(len(rc_blink), len(init_cids))
        self.assertTrue(all(rc[3] == 1 for rc in rc_blink), f"Coins failed to blink at play_start+60s: {rc_blink}")

        # Dual-scaled maze-size & player-count red coin cap + 240s / cap periodic spawn interval:
        # 35x35: 4 at P=1, 7 at P=5..9; 100x100: 15 at P=1, 26 at P=5..9 (and flat 60s+3s lifetime on 100x100!)
        for grid_size, p_cnt, expected_cap in (
            (35, 1, 4),
            (35, 5, 7),
            (35, 9, 7),
            (100, 1, 15),
            (100, 5, 26),
            (100, 9, 26),
        ):
            with self.subTest(grid_size=grid_size, players=p_cnt):
                m_cap = gd.GroundDefenseMatch(
                    _gd_settings(grid_size, protocol.GD_DIFF_EASY, protocol.DENSITY_SPARSE, 3),
                    _make_players(p_cnt),
                    seed=71 + grid_size + p_cnt,
                    countdown_sec=0.0,
                )
                self.assertEqual(m_cap._red_coin_cap(), expected_cap)
                self.assertEqual(protocol.gd_red_coin_cap(grid_size, p_cnt), expected_cap)
                self.assertAlmostEqual(m_cap._red_coin_spawn_interval(), 240.0 / expected_cap, places=5)
                self.assertLessEqual(len(m_cap.red_coins), expected_cap)

        # Verify 240/cap periodic interval actually spawns coins and respects cap on 35x35 P=1 (interval=60s, cap=4)
        m_iv = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY, seed=73)
        m_iv.red_coins.clear()
        m_iv.red_coin_spawned_at.clear()
        m_iv._red_coin_respawn_timers.clear()
        m_iv._red_coin_timer = 0.0
        t_iv = m_iv.start_time
        m_iv.tick(now=t_iv + 59.9)
        self.assertEqual(len(m_iv.red_coins), 0)
        self.assertAlmostEqual(m_iv.get_dev_stats_payload()["next_red_coin_sec"], 0.1, places=1)
        m_iv.tick(now=t_iv + 60.05)
        self.assertEqual(len(m_iv.red_coins), 1)

        # Verify 100x100 still uses flat 60s blink / 63s despawn (no maze-size scaling of lifetime)
        m_100 = gd.GroundDefenseMatch(
            _gd_settings(100, protocol.GD_DIFF_EASY, protocol.DENSITY_SPARSE, 3),
            _make_players(1),
            seed=72,
            countdown_sec=0.0,
        )
        m_100.red_coins.clear()
        m_100.red_coin_spawned_at.clear()
        m_100._red_coin_respawn_timers.clear()
        m_100._red_coin_timer = -999.0
        m_100._spawn_red_coin()
        _, c100 = next(iter(m_100.red_coins.items()))
        m_100.tick(now=m_100.start_time + 60.2)
        rc100 = [rc for rc in m_100.get_state_payload()["gd"]["red_coins"] if rc[0] == c100]
        self.assertEqual(rc100[0][3], 1)
        m_100.tick(now=m_100.start_time + 63.1)
        self.assertNotIn(c100, m_100.red_coins.values())
        self.assertEqual(len(m_100._red_coin_respawn_timers), 1)

    def test_adjacent_open_passage_paints_and_reenables_can_paint_after_leaving_territory(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        p1 = match.players[0]

        # Isolate one Ally POI at (6, 6) [zone 5..7 x 5..7] and move all other POIs far away
        ally_poi = next(p for p in match.pois if p.owner == "ALLY")
        ally_poi.x, ally_poi.y = 6, 6
        neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
        neutral_poi.x, neutral_poi.y = 14, 6
        for idx, poi in enumerate(match.pois):
            if poi.id not in (ally_poi.id, neutral_poi.id):
                poi.x, poi.y = 28, 4 + (idx % 5) * 6
        match._rebuild_poi_caches()
        match.ally_tiles.clear()
        match.enemy_tiles.clear()

        # Paint a 2-tile blue stub east of Ally POI: (8, 6) and (9, 6)
        match._add_ally_tile((8, 6))
        match._add_ally_tile((9, 6))

        # 1. Step onto enemy tile (10, 6) -> sets can_paint=False and does NOT paint
        match._add_enemy_tile((10, 6))
        p1.x, p1.y = 9, 6
        p1.can_paint = True
        match.apply_move("p1", "RIGHT")
        self.assertEqual((p1.x, p1.y), (10, 6))
        self.assertFalse(p1.can_paint)
        self.assertNotIn((10, 6), match.ally_tiles)

        # 2. Step south to (10, 7) (not adjacent to blue) -> still False, does NOT paint
        match.apply_move("p1", "DOWN")
        self.assertEqual((p1.x, p1.y), (10, 7))
        self.assertFalse(p1.can_paint)
        self.assertNotIn((10, 7), match.ally_tiles)

        # 3. Step west to (9, 7), open-passage adjacent to blue tile (9, 6), WITHOUT stepping onto blue first
        #    -> MUST paint (9, 7) blue AND set can_paint=True!
        match.apply_move("p1", "LEFT")
        self.assertEqual((p1.x, p1.y), (9, 7))
        self.assertIn((9, 7), match.ally_tiles)
        self.assertTrue(p1.can_paint)

        # 4. Continue walking south to (9, 8) -> continues painting seamlessly
        match.apply_move("p1", "DOWN")
        self.assertEqual((p1.x, p1.y), (9, 8))
        self.assertIn((9, 8), match.ally_tiles)
        self.assertTrue(p1.can_paint)

        # 5. Wall-blocked adjacency: place a wall between blue tile (9, 8) and (10, 8), and between (9, 7) and (10, 7)
        #    Walk around to (10, 8) with can_paint=False -> MUST NOT paint and keeps can_paint=False
        match.walls[8][9] |= protocol.WALL_RIGHT
        match.walls[8][10] |= protocol.WALL_LEFT
        match._rebuild_neighbors()
        p1.x, p1.y = 11, 8
        p1.can_paint = False
        match.apply_move("p1", "LEFT")
        self.assertEqual((p1.x, p1.y), (10, 8))
        self.assertNotIn((10, 8), match.ally_tiles)
        self.assertFalse(p1.can_paint)

        # 6. Stepping onto a non-Ally POI sets can_paint=False and does NOT paint even if adjacent to blue
        match.ally_tiles.clear()
        match.enemy_tiles.clear()
        match._add_ally_tile((8, 6))
        match._add_ally_tile((9, 6))
        match._add_ally_tile((10, 6))
        match._add_ally_tile((11, 6))
        match._add_ally_tile((12, 6))
        # (13, 6) is inside neutral_poi [13..15 x 5..7] and open-adjacent to blue (12, 6)
        p1.x, p1.y = 12, 6
        p1.can_paint = True
        match.apply_move("p1", "RIGHT")
        self.assertEqual((p1.x, p1.y), (13, 6))
        self.assertFalse(p1.can_paint)
        self.assertNotIn((13, 6), match.ally_tiles)

        # 7. Stepping from off-territory (can_paint=False) onto a neutral tile open-adjacent to Ally POI paints & enables
        p1.x, p1.y = 6, 3
        p1.can_paint = False
        match.apply_move("p1", "DOWN")  # moves to (6, 4), open-adjacent to Ally POI zone tile (6, 5)
        self.assertEqual((p1.x, p1.y), (6, 4))
        self.assertIn((6, 4), match.ally_tiles)
        self.assertTrue(p1.can_paint)

    def test_assassin_trigger_cooldown_rolls_blue_immunity_chase_1hp_and_serialization(self) -> None:
        # 1. Trigger timing (2.0s), 3-nearest-OTHER-Enemy-POI selection, per-POI cooldown (20/15/10s),
        #    cap bypass, speed, events, wire format
        for diff, expected_chance, expected_cd, expected_spd in (
            (protocol.GD_DIFF_EASY, 0.50, 20.0, 6.75),
            (protocol.GD_DIFF_MEDIUM, 0.50, 15.0, 6.75),
            (protocol.GD_DIFF_HARD, 0.75, 10.0, 13.5),
        ):
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=2, difficulty=diff, seed=101)
                t0 = m.start_time
                m.units.clear()
                m.pulses.clear()
                m.enemy_tiles.clear()
                m._enemy_spawn_timer = 9999.0
                m._stray_spawn_timer = 9999.0
                for poi in m.pois:
                    poi.owner = "NEUTRAL"
                    poi.spawn_timer = -9999.0

                # Lay out 1 target Enemy POI + 4 other Enemy POIs at known distances + 1 Ally POI
                target_poi = m.pois[0]
                target_poi.owner = "ENEMY"
                target_poi.hp = 100.0
                target_poi.x, target_poi.y = 5, 5

                near1, near2, near3, far4 = m.pois[1], m.pois[2], m.pois[3], m.pois[4]
                for p, coords in (
                    (near1, (12, 5)),   # dist 7
                    (near2, (5, 14)),   # dist 9
                    (near3, (16, 16)),  # dist ~15.6
                    (far4, (32, 32)),   # dist ~38.2 (4th farthest -> MUST NOT roll!)
                ):
                    p.owner = "ENEMY"
                    p.hp = 100.0
                    p.x, p.y = coords
                ally_poi = m.pois[5]
                ally_poi.owner = "ALLY"
                ally_poi.hp = 100.0
                ally_poi.x, ally_poi.y = 30, 5
                for idx, extra in enumerate(m.pois[6:]):
                    extra.x, extra.y = 20, 20 + idx * 4
                m._rebuild_poi_caches()

                # Fill normal POI enemy units to cap (2 * 5 = 10) -> Assassins MUST still ignore cap!
                for _ in range(10):
                    m._spawn_unit("ENEMY", 32, 32, 1, "CAPTURER", "poi", speed=0.0)

                p1, p2 = m.players[0], m.players[1]
                p1.x, p1.y = target_poi.x, target_poi.y
                p2.x, p2.y = 30, 5

                # Standing 1.90s does NOT trigger yet (2.0s required)
                evts_pre = m.tick(now=t0 + 1.90)
                self.assertFalse(any(e["kind"] == "ASSASSIN_SPAWNED" for e in evts_pre))
                self.assertAlmostEqual(target_poi.neutralize_timer, 1.90, places=5)
                self.assertEqual(target_poi.assassin_cooldown, 0.0)

                # Stepping out resets neutralize_timer to 0.0
                p1.x, p1.y = 0, 0
                m.tick(now=t0 + 1.95)
                self.assertEqual(target_poi.neutralize_timer, 0.0)

                # Run 40 seeded trigger cycles to verify independent per-POI probability, 3-nearest restriction,
                # per-SPAWNER cooldown (20/15/10s), speed, 1 HP, event payload, and wire tuple 9th element == 1
                total_rolls = 0
                total_spawns = 0
                counts_seen: set[int] = set()
                near_ids = {near1.id, near2.id, near3.id}
                cur_t = t0 + 1.95
                for _ in range(40):
                    target_poi.owner = "ENEMY"
                    target_poi.hp = 100.0
                    target_poi.neutralize_timer = 0.0
                    target_poi.assassin_cooldown = 0.0
                    for sp in (near1, near2, near3, far4):
                        sp.assassin_cooldown = 0.0
                    m.units = [u for u in m.units if not u.is_assassin]
                    p1.x, p1.y = target_poi.x, target_poi.y
                    p1.hp = 100.0
                    p1.knocked_out = False
                    cur_t += 1.95
                    m.tick(now=cur_t)
                    cur_t += 0.06
                    evts = m.tick(now=cur_t)
                    spawn_evts = [e for e in evts if e["kind"] == "ASSASSIN_SPAWNED"]
                    counts_seen.add(len(spawn_evts))
                    total_rolls += 3
                    total_spawns += len(spawn_evts)
                    # Cooldown is placed on each of the 3 closest SPAWNING POIs (even if their roll failed!),
                    # NOT on target_poi and NEVER on far4.
                    self.assertEqual(target_poi.assassin_cooldown, 0.0)
                    self.assertEqual(target_poi.neutralize_timer, 0.0)
                    for sp in (near1, near2, near3):
                        self.assertAlmostEqual(sp.assassin_cooldown, expected_cd, places=5)
                    self.assertEqual(far4.assassin_cooldown, 0.0)
                    for e in spawn_evts:
                        self.assertIn(e["poi_id"], near_ids)
                        self.assertNotEqual(e["poi_id"], far4.id)
                        self.assertNotEqual(e["poi_id"], target_poi.id)
                        self.assertEqual(e["target_poi_id"], target_poi.id)
                        self.assertEqual(e["target_player_id"], p1.player_id)

                    assassins = [u for u in m.units if u.is_assassin]
                    self.assertEqual(len(assassins), len(spawn_evts))
                    for a in assassins:
                        self.assertEqual(a.team, "ENEMY")
                        self.assertEqual(a.level, 1)
                        self.assertEqual(a.source, "assassin")
                        self.assertAlmostEqual(a.speed, expected_spd, places=5)
                        self.assertEqual(a.target_player_id, p1.player_id)

                    if assassins:
                        state_units = m.get_state_payload()["gd"]["units"]
                        a_uids = {a.uid for a in assassins}
                        for u_arr in state_units:
                            self.assertEqual(len(u_arr), 9)
                            if u_arr[0] in a_uids:
                                self.assertEqual(u_arr[8], 1)
                            else:
                                self.assertEqual(u_arr[8], 0)

                    # Cooldown check: 2.0s later while near1..3 are on cooldown -> 0 spawns, far4 NOT substituted!
                    target_poi.hp = 100.0
                    cur_t += 2.0
                    evts_cd = m.tick(now=cur_t)
                    self.assertFalse(any(e["kind"] == "ASSASSIN_SPAWNED" for e in evts_cd))
                    self.assertEqual(target_poi.neutralize_timer, 0.0)
                    for sp in (near1, near2, near3):
                        self.assertAlmostEqual(sp.assassin_cooldown, expected_cd - 2.0, places=5)
                    self.assertEqual(far4.assassin_cooldown, 0.0)

                empirical = total_spawns / total_rolls
                self.assertTrue(
                    abs(empirical - expected_chance) <= 0.14,
                    f"{diff} Assassin roll rate {empirical:.2f} too far from {expected_chance}",
                )
                self.assertGreaterEqual(len(counts_seen), 2, f"Expected variable 0..3 spawns, saw {counts_seen}")

                # Verify neutralize/flip resets both neutralize_timer and assassin_cooldown
                near1.neutralize_timer = 1.7
                near1.assassin_cooldown = 12.0
                m._flip_poi_to_neutral(near1, [])
                self.assertEqual(near1.neutralize_timer, 0.0)
                self.assertEqual(near1.assassin_cooldown, 0.0)

        # 2. Simultaneous 2-player capture of 2 different Enemy POIs on opposite map sides ->
        #    Each target's 3 closest distinct spawners enter cooldown independently and target their respective player,
        #    while a shared spawner cannot double-spawn in the same tick!
        m_dual = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_HARD, seed=777)
        t_d = m_dual.start_time
        m_dual.units.clear()
        m_dual.pulses.clear()
        m_dual.enemy_tiles.clear()
        m_dual._enemy_spawn_timer = 9999.0
        m_dual._stray_spawn_timer = 9999.0
        for poi in m_dual.pois:
            poi.owner = "NEUTRAL"
            poi.spawn_timer = -9999.0
        ep_west, ep_east, w_s1, w_s2, w_s3, e_s1, e_s2, e_s3 = m_dual.pois[:8]
        for p, coords in (
            (ep_west, (4, 4)),
            (w_s1, (9, 4)),
            (w_s2, (4, 9)),
            (w_s3, (9, 9)),
            (ep_east, (30, 30)),
            (e_s1, (25, 30)),
            (e_s2, (30, 25)),
            (e_s3, (25, 25)),
        ):
            p.owner = "ENEMY"
            p.hp = 100.0
            p.x, p.y = coords
        m_dual.pois[8].owner = "ALLY"
        m_dual.pois[8].x, m_dual.pois[8].y = 17, 4
        m_dual._rebuild_poi_caches()

        dp1, dp2 = m_dual.players[0], m_dual.players[1]
        dp1.x, dp1.y = ep_west.x, ep_west.y
        dp2.x, dp2.y = ep_east.x, ep_east.y
        m_dual.tick(now=t_d + 1.95)
        for sp in (w_s1, w_s2, w_s3, e_s1, e_s2, e_s3):
            self.assertEqual(sp.assassin_cooldown, 0.0)
        m_dual.rng.seed(42)
        dual_evts = m_dual.tick(now=t_d + 2.01)
        # All 6 spawners entered HARD 10.0s cooldown on the exact same tick; targets themselves stay at 0.0!
        self.assertEqual(ep_west.assassin_cooldown, 0.0)
        self.assertEqual(ep_east.assassin_cooldown, 0.0)
        for sp in (w_s1, w_s2, w_s3, e_s1, e_s2, e_s3):
            self.assertAlmostEqual(sp.assassin_cooldown, 10.0, places=5)
        west_spawns = [e for e in dual_evts if e["kind"] == "ASSASSIN_SPAWNED" and e["target_poi_id"] == ep_west.id]
        east_spawns = [e for e in dual_evts if e["kind"] == "ASSASSIN_SPAWNED" and e["target_poi_id"] == ep_east.id]
        self.assertGreaterEqual(len(west_spawns), 1)
        self.assertGreaterEqual(len(east_spawns), 1)
        self.assertTrue(all(e["target_player_id"] == dp1.player_id for e in west_spawns))
        self.assertTrue(all(e["target_player_id"] == dp2.player_id for e in east_spawns))
        targets_spawned = {u.target_player_id for u in m_dual.units if u.is_assassin}
        self.assertEqual(targets_spawned, {dp1.player_id, dp2.player_id})

        # 3. Immunity to BOTH Ally blue tiles AND Ally AI units, 1 HP laser kill, and chasing target_player_id with fallback
        m2 = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_MEDIUM, seed=7)
        t0 = m2.start_time
        m2.units.clear()
        m2.ally_tiles.clear()
        m2.enemy_tiles.clear()
        m2._enemy_spawn_timer = 9999.0
        m2._stray_spawn_timer = 9999.0
        for poi in m2.pois:
            poi.spawn_timer = -9999.0
            poi.x, poi.y = 32, 32
        m2.pois[0].owner = "ALLY"
        m2.pois[0].x, m2.pois[0].y = 2, 2
        m2._rebuild_poi_caches()

        # Paint a connected blue Ally bridge across (10, 10)..(16, 10)
        for bx in range(3, 17):
            m2._add_ally_tile((bx, 2))
        for by in range(3, 11):
            m2._add_ally_tile((16, by))
        for bx in range(10, 16):
            m2._add_ally_tile((bx, 10))
        blue_bridge = {(bx, 10) for bx in range(10, 17)}
        self.assertTrue(blue_bridge.issubset(m2.ally_tiles))

        # p1 (target) is WEST at (8, 10); p2 (non-target) is MUCH CLOSER EAST at (18, 10)
        p1, p2 = m2.players[0], m2.players[1]
        p1.x, p1.y = 8, 10
        p2.x, p2.y = 18, 10
        assassin = m2._spawn_unit(
            team="ENEMY",
            x=15,
            y=10,
            level=1,
            role="ATTACKER",
            source="assassin",
            speed=6.75,
            is_assassin=True,
            target_player_id=p1.player_id,
        )

        # Tick 0.50s (~3 steps): Assassin MUST move WEST toward p1 over the blue bridge (not EAST toward closer p2),
        # staying at 1 HP and leaving EVERY blue tile intact!
        m2.tick(now=t0 + 0.50)
        self.assertIn(assassin, m2.units)
        self.assertEqual(assassin.level, 1)
        self.assertLess(assassin.x, 15, f"Assassin should chase p1 WEST, not p2 EAST (x={assassin.x})")
        self.assertTrue(blue_bridge.issubset(m2.ally_tiles), "Assassin must NOT destroy Ally blue tiles")

        # Knock out p1 -> Assassin falls back to chasing nearest living player (p2 EAST)!
        p1.knocked_out = True
        p1.hp = 0.0
        m2._ff_dirty = True
        x_before = assassin.x
        m2.tick(now=t0 + 1.00)
        self.assertIn(assassin, m2.units)
        self.assertGreater(assassin.x, x_before, f"Assassin should fall back to living p2 EAST (was {x_before}, now {assassin.x})")

        # 1 laser hit kills Assassin immediately (1 HP)
        p2.x, p2.y = assassin.x + 2, assassin.y
        p2.reload_cd = 0.0
        kills_before = p2.kills
        coins_before = p2.yellow_coins
        shot_evts = m2.apply_shoot("p2", "LEFT", now=t0 + 1.05)
        self.assertEqual(shot_evts[0]["hit"], "enemy_unit")
        self.assertNotIn(assassin, m2.units)
        self.assertEqual(p2.kills, kills_before + 1)
        self.assertAlmostEqual(p2.yellow_coins, coins_before + 5.0, places=3)

        # Assassin is IMMUNE to Ally AI units (from both Assassin step & Ally AI step — neither dies or takes damage!)
        assassin2 = m2._spawn_unit(
            team="ENEMY",
            x=20,
            y=20,
            level=1,
            role="ATTACKER",
            source="assassin",
            speed=6.75,
            is_assassin=True,
            target_player_id=p2.player_id,
        )
        ally_unit = m2._spawn_unit(team="ALLY", x=20, y=20, level=1, role="ALLY", source="poi", speed=0.0)
        m2._resolve_unit_interactions(ally_unit)
        self.assertIn(assassin2, m2.units)
        self.assertEqual(assassin2.level, 1)
        self.assertIn(ally_unit, m2.units)
        m2._resolve_unit_interactions(assassin2)
        self.assertIn(assassin2, m2.units)
        self.assertEqual(assassin2.level, 1)
        self.assertIn(ally_unit, m2.units)

    def test_move_token_bucket_burst_cap_6_and_pulse_path_delta_pruning(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY, seed=88)
        t0 = match.start_time
        p1 = match.players[0]
        p1.x, p1.y = 2, 17
        self.assertAlmostEqual(p1.move_tokens, 6.0, places=5)

        # 1. A 5-move jitter burst arriving within 5ms executes with 0 drops; 6th executes; 7th is rate-limited
        for i in range(5):
            match.apply_move("p1", "RIGHT", now=t0 + 0.001 * (i + 1), enforce_cooldown=True)
        self.assertEqual((p1.x, p1.y), (7, 17))
        match.apply_move("p1", "RIGHT", now=t0 + 0.006, enforce_cooldown=True)
        self.assertEqual((p1.x, p1.y), (8, 17))
        match.apply_move("p1", "RIGHT", now=t0 + 0.007, enforce_cooldown=True)
        self.assertEqual((p1.x, p1.y), (8, 17))

        # After 1.0s idle, bucket refills capped at 6.0
        for i in range(7):
            match.apply_move("p1", "RIGHT", now=t0 + 1.100 + 0.001 * i, enforce_cooldown=True)
        self.assertEqual((p1.x, p1.y), (14, 17))

        # 2. Pulse path delta optimization: 1st STATE_UPDATE includes flat_path (len 3),
        #    2nd sends compact [pid, prog] (len 2), retired pulse IDs are pruned, and GAME_START sends full paths.
        match.pulses.clear()
        match._sent_pulse_ids.clear()
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        pl1 = gd.NeoplasmPulse(
            pid=101,
            poi_id=e_poi.id,
            path=[(e_poi.x, e_poi.y), (e_poi.x - 1, e_poi.y), (e_poi.x - 2, e_poi.y)],
            flat_path=[e_poi.x, e_poi.y, e_poi.x - 1, e_poi.y, e_poi.x - 2, e_poi.y],
            target=(e_poi.x - 2, e_poi.y),
            start_at=t0 + 1.0,
            duration=2.0,
        )
        pl2 = gd.NeoplasmPulse(
            pid=102,
            poi_id=e_poi.id,
            path=[(e_poi.x, e_poi.y), (e_poi.x, e_poi.y + 1)],
            flat_path=[e_poi.x, e_poi.y, e_poi.x, e_poi.y + 1],
            target=(e_poi.x, e_poi.y + 1),
            start_at=t0 + 1.0,
            duration=2.0,
        )
        match.pulses.extend([pl1, pl2])
        match._sync_clock(t0 + 1.2)

        # First STATE_UPDATE: full 3-element tuples with flat_path
        st1 = match.get_state_payload()
        self.assertEqual(len(st1["gd"]["pulses"]), 2)
        self.assertEqual(len(st1["gd"]["pulses"][0]), 3)
        self.assertEqual(len(st1["gd"]["pulses"][1]), 3)
        self.assertEqual(st1["gd"]["pulses"][0][2], pl1.flat_path)
        self.assertEqual(match._sent_pulse_ids, {101, 102})

        # Second STATE_UPDATE while both still active: compact 2-element [pid, prog] tuples
        match._sync_clock(t0 + 1.4)
        st2 = match.get_state_payload()
        self.assertEqual(len(st2["gd"]["pulses"]), 2)
        self.assertEqual(len(st2["gd"]["pulses"][0]), 2)
        self.assertEqual(len(st2["gd"]["pulses"][1]), 2)
        self.assertEqual(st2["gd"]["pulses"][0][0], 101)
        self.assertGreater(st2["gd"]["pulses"][0][1], st1["gd"]["pulses"][0][1])

        # Retire pl1 and introduce pl3: pl2 stays len 2, pl3 is len 3, and 101 is pruned from _sent_pulse_ids
        pl3 = gd.NeoplasmPulse(
            pid=103,
            poi_id=e_poi.id,
            path=[(e_poi.x, e_poi.y), (e_poi.x + 1, e_poi.y)],
            flat_path=[e_poi.x, e_poi.y, e_poi.x + 1, e_poi.y],
            target=(e_poi.x + 1, e_poi.y),
            start_at=t0 + 1.4,
            duration=2.0,
        )
        match.pulses = [pl2, pl3]
        # Peek with clear_deltas=False must NOT consume pl3's first-send path
        peek = match.get_state_payload(clear_deltas=False)
        self.assertEqual(len(peek["gd"]["pulses"][1]), 3)
        self.assertNotIn(103, match._sent_pulse_ids)

        st3 = match.get_state_payload()
        by_pid = {p[0]: p for p in st3["gd"]["pulses"]}
        self.assertEqual(len(by_pid[102]), 2)
        self.assertEqual(len(by_pid[103]), 3)
        self.assertEqual(by_pid[103][2], pl3.flat_path)
        self.assertEqual(match._sent_pulse_ids, {102, 103})
        self.assertNotIn(101, match._sent_pulse_ids)

        # GAME_START (get_initial_payload) always sends full 3-element tuples for any active pulses
        init_p = match.get_initial_payload()
        self.assertTrue(all(len(p) == 3 for p in init_p["state"]["gd"]["pulses"]))

    def test_assassin_per_spawner_cooldown_failed_roll_no_fourth_substitute_and_shared_spawner(self) -> None:
        m = self._open_match(num_players=2, difficulty=protocol.GD_DIFF_MEDIUM, seed=505)
        t0 = m.start_time
        m.units.clear()
        m.pulses.clear()
        m.enemy_tiles.clear()
        m._enemy_spawn_timer = 9999.0
        m._stray_spawn_timer = 9999.0
        for poi in m.pois:
            poi.owner = "NEUTRAL"
            poi.spawn_timer = -9999.0

        target_a, target_b, near1, near2, near3, far4 = m.pois[:6]
        for p, coords in (
            (target_a, (5, 5)),
            (near1, (10, 5)),   # dist 5
            (near2, (5, 11)),   # dist 6
            (near3, (12, 12)),  # dist ~9.9
            (far4, (28, 28)),   # dist ~32.5 (4th farthest from target_a)
            (target_b, (16, 5)),
        ):
            p.owner = "ENEMY"
            p.hp = 100.0
            p.x, p.y = coords
        target_b.owner = "NEUTRAL"  # enabled in step 4 for shared-spawner check
        m.pois[6].owner = "ALLY"
        m.pois[6].x, m.pois[6].y = 32, 3
        m._rebuild_poi_caches()

        # 1. Forced failed roll (rng.random -> 0.99 >= 0.50): all 3 closest spawners STILL get 15.0s cooldown!
        p1, p2 = m.players[0], m.players[1]
        p1.x, p1.y = target_a.x, target_a.y
        p2.x, p2.y = 32, 3
        with mock.patch.object(m.rng, "random", return_value=0.99):
            evts_fail = m.tick(now=t0 + 2.05)
        self.assertEqual([e for e in evts_fail if e["kind"] == "ASSASSIN_SPAWNED"], [])
        self.assertEqual(target_a.neutralize_timer, 0.0)
        self.assertEqual(target_a.assassin_cooldown, 0.0)
        for sp in (near1, near2, near3):
            self.assertAlmostEqual(sp.assassin_cooldown, 15.0, places=5)
        self.assertEqual(far4.assassin_cooldown, 0.0)

        # 2. Partial readiness: near1 & near2 on cooldown, near3 ready, far4 ready ->
        #    ONLY near3 rolls & spawns; far4 is NOT substituted and remains at cooldown 0.0!
        near1.assassin_cooldown = 8.0
        near2.assassin_cooldown = 8.0
        near3.assassin_cooldown = 0.0
        far4.assassin_cooldown = 0.0
        target_a.hp = 100.0
        target_a.neutralize_timer = 0.0
        with mock.patch.object(m.rng, "random", return_value=0.01):
            evts_partial = m.tick(now=t0 + 4.10)
        spawned = [e for e in evts_partial if e["kind"] == "ASSASSIN_SPAWNED"]
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0]["poi_id"], near3.id)
        self.assertAlmostEqual(near3.assassin_cooldown, 15.0, places=5)
        self.assertEqual(far4.assassin_cooldown, 0.0)
        self.assertAlmostEqual(near1.assassin_cooldown, 8.0 - 2.05, places=5)
        self.assertAlmostEqual(near2.assassin_cooldown, 8.0 - 2.05, places=5)

        # 3. Single player neutralizing a full 100 HP flag continuously (5.0s):
        #    Triggers at 2.0s (spawns from near1..3, resets neutralize_timer=0),
        #    then at 4.0s spawners are still on cooldown so NO second wave spawns!
        m.units.clear()
        p1.x, p1.y = 0, 0
        p1.hp = 100.0
        p1.knocked_out = False
        cur_t = t0 + 10.0
        m.tick(now=cur_t)  # sync clock with p1 away from target_a
        for sp in (near1, near2, near3, far4, target_a):
            sp.owner = "ENEMY"
            sp.assassin_cooldown = 0.0
            sp.neutralize_timer = 0.0
            sp.hp = 100.0
        p1.x, p1.y = target_a.x, target_a.y
        total_wave_events: list[dict] = []
        with mock.patch.object(m.rng, "random", return_value=0.01):
            for _ in range(52):  # 5.2s in 0.1s steps -> neutralizes 100 HP flag at 5.0s
                cur_t += 0.1
                total_wave_events.extend(m.tick(now=cur_t))
        self.assertEqual(target_a.owner, "NEUTRAL")
        wave_spawns = [e for e in total_wave_events if e["kind"] == "ASSASSIN_SPAWNED"]
        self.assertEqual(len(wave_spawns), 3, "Single 5s neutralization must only trigger each of the 3 spawners once")
        self.assertEqual({e["poi_id"] for e in wave_spawns}, {near1.id, near2.id, near3.id})

        # 4. Shared spawner across two simultaneously neutralized Enemy POIs:
        #    near1/near2/near3 are shared top-3 for both target_a and target_b -> each spawner fires AT MOST ONCE!
        m.units.clear()
        p1.hp = 100.0
        p1.knocked_out = False
        p2.hp = 100.0
        p2.knocked_out = False
        target_a.owner = "ENEMY"
        target_b.owner = "ENEMY"
        for sp in (target_a, target_b, near1, near2, near3, far4):
            sp.hp = 100.0
            sp.neutralize_timer = 0.0
            sp.assassin_cooldown = 0.0
        p1.x, p1.y = target_a.x, target_a.y
        p2.x, p2.y = target_b.x, target_b.y
        cur_t += 2.05
        with mock.patch.object(m.rng, "random", return_value=0.01):
            shared_evts = m.tick(now=cur_t)
        shared_spawns = [e for e in shared_evts if e["kind"] == "ASSASSIN_SPAWNED"]
        spawn_sources = [e["poi_id"] for e in shared_spawns]
        self.assertEqual(len(spawn_sources), len(set(spawn_sources)), "No spawner POI may fire twice in one tick")
        self.assertNotIn(far4.id, spawn_sources, "Far 4th POI must not be substituted when shared spawners enter cooldown")

    def test_dynamic_connected_player_scaling_p1_p3_p5_p9_and_capturer_only_strays(self) -> None:
        # 1. Stray batch bounds, dynamic stray cap (2 * hi_batch), pulse cap, and enemy spawn interval across P=1,3,5,9
        expected_stray = {
            protocol.GD_DIFF_EASY: {1: (5, 10, 20), 3: (10, 20, 40), 5: (15, 30, 60), 9: (15, 30, 60)},
            protocol.GD_DIFF_MEDIUM: {1: (8, 15, 30), 3: (16, 30, 60), 5: (24, 45, 90), 9: (24, 45, 90)},
            protocol.GD_DIFF_HARD: {1: (10, 25, 50), 3: (20, 50, 100), 5: (30, 60, 120), 9: (30, 60, 120)},
        }
        expected_pulse_cap = {
            protocol.GD_DIFF_EASY: {1: 3, 3: 5, 5: 6, 9: 6},
            protocol.GD_DIFF_MEDIUM: {1: 4, 3: 6, 5: 7, 9: 7},
            protocol.GD_DIFF_HARD: {1: 4, 3: 6, 5: 7, 9: 7},
        }
        expected_spawn_endpoints = {
            protocol.GD_DIFF_EASY: {1: (8.0, 4.0), 5: (4.8, 2.0), 9: (4.8, 2.0)},
            protocol.GD_DIFF_MEDIUM: {1: (7.0, 3.0), 5: (4.2, 1.5), 9: (4.2, 1.5)},
            protocol.GD_DIFF_HARD: {1: (5.0, 2.0), 5: (3.0, 1.0), 9: (3.0, 1.0)},
        }

        for diff in (protocol.GD_DIFF_EASY, protocol.GD_DIFF_MEDIUM, protocol.GD_DIFF_HARD):
            for p_cnt in (1, 3, 5, 9):
                with self.subTest(difficulty=diff, players=p_cnt):
                    m = self._open_match(num_players=p_cnt, difficulty=diff, seed=300 + p_cnt)
                    lo, hi, exp_cap = expected_stray[diff][p_cnt]
                    self.assertEqual(m._stray_batch_bounds(), (lo, hi))
                    self.assertEqual(m._stray_unit_cap(), exp_cap)
                    self.assertEqual(m.get_dev_stats_payload()["stray_cap"], exp_cap)
                    self.assertEqual(m._neoplasm_pulse_cap(), expected_pulse_cap[diff][p_cnt])

                    base_slow, base_fast = gd._ENEMY_SPAWN_BOUNDS_BY_DIFF[diff]
                    t_scale = ((min(5, p_cnt) - 1) / 4.0) ** 0.7
                    exp_slow = base_slow * (1.0 - 0.40 * t_scale)
                    exp_fast = base_fast * (1.0 - 0.50 * t_scale)
                    self.assertAlmostEqual(m._enemy_spawn_window(1)[0], exp_fast, places=5)
                    self.assertAlmostEqual(m._enemy_spawn_window(6)[0], exp_slow, places=5)
                    if p_cnt in expected_spawn_endpoints[diff]:
                        ep_slow, ep_fast = expected_spawn_endpoints[diff][p_cnt]
                        self.assertAlmostEqual(m._enemy_spawn_window(1)[0], ep_fast, places=5)
                        self.assertAlmostEqual(m._enemy_spawn_window(6)[0], ep_slow, places=5)

        # 2. KO'd players STILL count as connected; remove_player reduces P dynamically
        m_dyn = self._open_match(num_players=5, difficulty=protocol.GD_DIFF_HARD, seed=310)
        self.assertEqual(m_dyn._effective_players(), 5)
        self.assertEqual(m_dyn._stray_unit_cap(), 120)
        self.assertEqual(m_dyn._neoplasm_pulse_cap(), 7)
        m_dyn.players[0].knocked_out = True
        m_dyn.players[1].knocked_out = True
        self.assertEqual(m_dyn._effective_players(), 5)
        self.assertEqual(m_dyn._stray_unit_cap(), 120)

        for pid in ("p5", "p4", "p3", "p2"):
            self.assertTrue(m_dyn.remove_player(pid))
        self.assertEqual(m_dyn._effective_players(), 1)
        self.assertEqual(m_dyn._stray_batch_bounds(), (10, 25))
        self.assertEqual(m_dyn._stray_unit_cap(), 50)
        self.assertEqual(m_dyn._neoplasm_pulse_cap(), 4)
        self.assertAlmostEqual(m_dyn._enemy_spawn_window(6)[0], 5.0, places=5)
        self.assertAlmostEqual(m_dyn._enemy_spawn_window(1)[0], 2.0, places=5)

        # 3. 100% of stray batch enemies are CAPTURER (even when attacker_probability() == 0.70),
        #    while POI-spawned enemies still obey attacker_probability()!
        m_cap = self._open_match(num_players=5, difficulty=protocol.GD_DIFF_HARD, seed=320)
        for p in m_cap.players:
            p.x, p.y = 0, 0
        # Give Enemy max POIs so attacker_probability() == 0.70
        for idx, poi in enumerate(m_cap.pois):
            poi.owner = "ALLY" if idx == 0 else "ENEMY"
        self.assertAlmostEqual(m_cap.attacker_probability(), 0.70, places=5)
        m_cap.units.clear()
        m_cap.enemy_tiles.clear()
        for x in range(10, 22):
            for y in range(10, 15):
                m_cap._add_enemy_tile((x, y))
        m_cap._stray_spawn_timer = 0.01
        m_cap._enemy_spawn_timer = 9999.0
        m_cap.tick(now=m_cap.start_time + 0.02)
        strays = [u for u in m_cap.units if u.team == "ENEMY" and u.source == "stray"]
        self.assertGreaterEqual(len(strays), 30)
        self.assertTrue(all(u.role == "CAPTURER" for u in strays), "All stray batch units must be CAPTURER")

        # POI spawns still roll ATTACKER at ~70%
        m_cap.units.clear()
        t_p = m_cap.start_time + 1.0
        poi_roles: list[str] = []
        for _ in range(30):
            m_cap.units.clear()
            m_cap._enemy_spawn_timer = 0.01
            m_cap._stray_spawn_timer = 9999.0
            t_p += 0.02
            m_cap.tick(now=t_p)
            poi_roles.extend(u.role for u in m_cap.units if u.team == "ENEMY" and u.source == "poi")
        self.assertIn("ATTACKER", poi_roles, "POI-spawned enemies must still use attacker_probability()")

    def test_starting_ally_pois_seed_one_tile_blue_border_ring(self) -> None:
        for diff in (protocol.GD_DIFF_EASY, protocol.GD_DIFF_MEDIUM, protocol.GD_DIFF_HARD):
            with self.subTest(difficulty=diff):
                match = gd.GroundDefenseMatch(
                    _gd_settings(35, diff, protocol.DENSITY_SPARSE, 5),
                    _make_players(2),
                    seed=146,
                    countdown_sec=0.0,
                )
                ally_pois = [p for p in match.pois if p.owner == "ALLY"]
                self.assertGreaterEqual(len(ally_pois), 2)

                expected_ring: set[tuple[int, int]] = set()
                for poi in ally_pois:
                    poi_zone = poi.zone_tiles()
                    ring_for_poi = {
                        (tx, ty)
                        for ty in range(poi.y - 2, poi.y + 3)
                        for tx in range(poi.x - 2, poi.x + 3)
                        if 0 <= tx < match.width
                        and 0 <= ty < match.height
                        and (tx, ty) not in match._poi_by_tile
                    }
                    # Every 3x3 Ally POI (placed inside lo..hi = 2..N-3) has a complete 16-tile outer border ring
                    self.assertEqual(len(ring_for_poi), 16)
                    self.assertTrue(ring_for_poi.isdisjoint(poi_zone))
                    self.assertTrue(ring_for_poi.issubset(match.ally_tiles))
                    # Combined 5x5 footprint (3x3 POI zone + 1-tile blue ring) is 100% Ally territory
                    for ty in range(poi.y - 2, poi.y + 3):
                        for tx in range(poi.x - 2, poi.x + 3):
                            if 0 <= tx < match.width and 0 <= ty < match.height:
                                self.assertTrue(match._is_ally_territory((tx, ty)))
                    expected_ring.update(ring_for_poi)

                # Initial ally_tiles contains exactly the seeded 1-tile border rings (no POI zones, no enemy POI overlap)
                self.assertEqual(match.ally_tiles, expected_ring)
                enemy_zones = {pos for p in match.pois if p.owner == "ENEMY" for pos in p.zone_tiles()}
                self.assertTrue(match.ally_tiles.isdisjoint(enemy_zones))

                # GAME_START payload includes all seeded ally_tiles in gd_init without duplicating into ally_added
                init_payload = match.get_initial_payload()
                init_ally_tiles = {(int(x), int(y)) for x, y in init_payload["gd_init"]["ally_tiles"]}
                self.assertEqual(init_ally_tiles, expected_ring)
                self.assertEqual(init_payload["state"]["gd"]["ally_added"], [])


class GroundDefensePerformanceBenchmarkTests(unittest.TestCase):
    def test_ground_defense_120_unit_tick_performance_and_packet_size(self) -> None:
        match = gd.GroundDefenseMatch(
            _gd_settings(40, protocol.GD_DIFF_HARD, protocol.DENSITY_SPARSE, 5),
            _make_players(4),
            seed=2026,
            countdown_sec=0.0,
        )
        # Populate 80 Enemy units (including 3 Assassins) + 40 Ally units (120 active AI units) and realistic infected frontier
        match.units.clear()
        enemy_pois = [p for p in match.pois if p.owner == "ENEMY"]
        ally_pois = [p for p in match.pois if p.owner == "ALLY"]
        for i in range(77):
            ep = enemy_pois[i % len(enemy_pois)]
            match._spawn_unit(
                team="ENEMY",
                x=ep.x,
                y=ep.y,
                level=1 + (i % 4),
                role="ATTACKER" if i % 2 == 0 else "CAPTURER",
                source="poi" if i < 40 else "stray",
            )
        for i in range(3):
            ep = enemy_pois[i % len(enemy_pois)]
            match._spawn_unit(
                team="ENEMY",
                x=ep.x,
                y=ep.y,
                level=1,
                role="ATTACKER",
                source="assassin",
                speed=13.5,
                is_assassin=True,
                target_player_id=match.players[i % len(match.players)].player_id,
            )
        for i in range(40):
            ap = ally_pois[i % len(ally_pois)]
            match._spawn_unit(team="ALLY", x=ap.x, y=ap.y, level=1, role="ALLY", source="poi")

        self.assertEqual(len(match.units), 120)

        t = match.start_time
        tick_durations_ms: list[float] = []
        max_packet_bytes = 0
        for step in range(20):
            t += 0.05
            t_start = time.perf_counter()
            evts = match.tick(now=t)
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            tick_durations_ms.append(elapsed_ms)
            payload = match.get_state_payload(evts)
            # Units must never leak Attacker vs Capturer role string on wire; 9th element is is_assassin flag (0/1)
            for u_arr in payload["gd"]["units"]:
                self.assertEqual(len(u_arr), 9)
                self.assertIn(u_arr[1], (0, 1))
                self.assertIn(u_arr[8], (0, 1))
            pkt_bytes = len(protocol.encode_packet(payload).encode("utf-8"))
            if pkt_bytes > max_packet_bytes:
                max_packet_bytes = pkt_bytes

        avg_ms = sum(tick_durations_ms) / len(tick_durations_ms)
        self.assertLess(avg_ms, 25.0, f"Average tick too slow: {avg_ms:.2f} ms")
        self.assertLess(max_packet_bytes, 16_384, f"STATE_UPDATE too large: {max_packet_bytes} bytes")

    def test_enemy_contact_damage_rebalance_l1_to_l5_and_constant_25_assassin(self) -> None:
        match = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_EASY), _make_players(1), seed=71, countdown_sec=0.0)
        p1 = match.players[0]
        match.units.clear()
        p1.x, p1.y = 15, 15

        # Normal enemies L1..L5 deal exactly 20, 25, 30, 35, 40 HP
        for lvl, expected_dmg in ((1, 20.0), (2, 25.0), (3, 30.0), (4, 35.0), (5, 40.0)):
            p1.hp = 100.0
            p1.knocked_out = False
            u = match._spawn_unit(team="ENEMY", x=15, y=15, level=lvl, role="ATTACKER", source="poi")
            match._resolve_unit_interactions(u)
            self.assertAlmostEqual(100.0 - p1.hp, expected_dmg, places=3, msg=f"L{lvl} damage mismatch")
            self.assertNotIn(u, match.units)

        # 4-Star Assassin always deals constant 25.0 HP regardless of level
        for lvl in (1, 3, 5):
            p1.hp = 100.0
            p1.knocked_out = False
            assn = match._spawn_unit(
                team="ENEMY",
                x=15,
                y=15,
                level=lvl,
                role="ATTACKER",
                source="assassin",
                is_assassin=True,
                target_player_id=p1.player_id,
            )
            match._resolve_unit_interactions(assn)
            self.assertAlmostEqual(100.0 - p1.hp, 25.0, places=3, msg=f"Assassin L{lvl} must deal constant 25 HP")
            self.assertNotIn(assn, match.units)

    def test_three_second_teammate_stand_on_revive_reset_and_serialization(self) -> None:
        match = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_MEDIUM), _make_players(2), seed=72, countdown_sec=0.0)
        for y in range(match.height):
            for x in range(match.width):
                match.walls[y][x] = 0
        match._rebuild_neighbors()
        match.units.clear()
        match.pulses.clear()
        match._stray_spawn_timer = 9999.0

        p1, p2 = match.players[0], match.players[1]
        p1.x, p1.y = 18, 18
        p2.x, p2.y = 17, 18
        p1.hp = 0.0
        p1.knocked_out = True
        p1.lives = 2
        t = match.start_time

        # Step onto p1 -> no instant revive
        t += 0.1
        match.tick(now=t)
        match.apply_move("p2", "RIGHT", now=t)
        self.assertTrue(p1.knocked_out)
        self.assertEqual(p1.revive_progress, 0.0)

        # Hold for 1.8s -> revive_progress advances and serializes on STATE_UPDATE
        t += 1.8
        match.tick(now=t)
        self.assertTrue(p1.knocked_out)
        self.assertAlmostEqual(p1.revive_progress, 1.8, places=2)
        state_mid = match.get_state_payload()
        p1_wire = next(pl for pl in state_mid["players"] if pl["player_id"] == "p1")
        self.assertAlmostEqual(p1_wire["revive_progress"], 1.8, places=2)

        # Teammate steps off -> revive_progress resets immediately to 0.0 on next tick!
        match.apply_move("p2", "LEFT", now=t + 0.1)
        t += 0.2
        match.tick(now=t)
        self.assertTrue(p1.knocked_out)
        self.assertEqual(p1.revive_progress, 0.0)

        # Teammate steps back on and holds full 3.0s -> revives at (18, 18), 100 HP, 0 lives consumed!
        match.apply_move("p2", "RIGHT", now=t + 0.1)
        t += 3.1
        evts = match.tick(now=t)
        self.assertFalse(p1.knocked_out)
        self.assertEqual((p1.x, p1.y), (18, 18))
        self.assertEqual(p1.hp, 100.0)
        self.assertEqual(p1.lives, 2)
        self.assertEqual(p1.revive_progress, 0.0)
        self.assertEqual(p2.revives, 1)
        self.assertTrue(
            any(
                e["kind"] == "PLAYER_REVIVED"
                and e["player_id"] == "p1"
                and e.get("method") == "teammate"
                and (e.get("x"), e.get("y")) == (18, 18)
                for e in evts
            )
        )

    def test_backline_flanker_capturers_target_least_defended_and_evade_blue_tiles(self) -> None:
        match = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_MEDIUM, protocol.DENSITY_SPARSE, 5),
            _make_players(2),
            seed=73,
            countdown_sec=0.0,
        )
        for y in range(match.height):
            for x in range(match.width):
                match.walls[y][x] = 0
        match._rebuild_neighbors()
        match.units.clear()
        match.pulses.clear()
        match.ally_tiles.clear()
        match.enemy_tiles.clear()

        # Place 2 Ally POIs: defended_poi (surrounded by 20 blue tiles) and distant undefended_poi (0 blue tiles)
        # Turn all other POIs to ENEMY so candidate set is strictly {defended_poi, undefended_poi}
        defended_poi = match.pois[0]
        undefended_poi = match.pois[1]
        enemy_poi = match.pois[2]
        defended_poi.owner = "ALLY"
        defended_poi.x, defended_poi.y = 10, 17
        undefended_poi.owner = "ALLY"
        undefended_poi.x, undefended_poi.y = 30, 17
        enemy_poi.owner = "ENEMY"
        enemy_poi.x, enemy_poi.y = 4, 17
        for p in match.pois[3:]:
            p.owner = "ENEMY"
        match._rebuild_poi_caches()

        # Heavy blue defense around defended_poi (within Chebyshev <= 3)
        for ty in range(defended_poi.y - 3, defended_poi.y + 4):
            for tx in range(defended_poi.x - 3, defended_poi.x + 4):
                if (tx, ty) not in defended_poi.zone_tiles():
                    match.ally_tiles.add((tx, ty))

        # Seed infected tiles near enemy_poi and trigger a stray batch spawn
        for x in range(2, 8):
            for y in range(14, 20):
                if (x, y) not in match._poi_by_tile:
                    match.enemy_tiles.add((x, y))
        match._stray_spawn_timer = 0.01
        t = match.start_time + 0.05
        match.tick(now=t)

        strays = [u for u in match.units if u.team == "ENEMY" and u.source == "stray"]
        flankers = [u for u in strays if u.flanker]
        frontliners = [u for u in strays if not u.flanker]
        self.assertGreater(len(flankers), 0, "50% random stray batch must spawn flanker Capturers")
        self.assertGreater(len(frontliners), 0, "50% frontline stray batch must spawn non-flanker Capturers")
        # Every flanker MUST pick the distant undefended POI (0 blue tiles) over the nearby defended POI!
        self.assertTrue(
            all(u.target_poi_id == undefended_poi.id for u in flankers),
            f"Flankers should target undefended POI {undefended_poi.id}, got {[u.target_poi_id for u in flankers]}",
        )

        # Verify weighted Dijkstra evades a vertical blue wall when an open detour exists around it
        match.units.clear()
        match.ally_tiles.clear()
        for y in range(15, 20):
            match.ally_tiles.add((22, y))  # 5-tile vertical blue barrier at x=22 between x=20 and target x=30
        match._ff_flanker_cache.clear()
        flanker = match._spawn_unit(
            team="ENEMY",
            x=21,
            y=17,
            level=1,
            role="CAPTURER",
            source="stray",
            speed=20.0,
            flanker=True,
            target_poi_id=undefended_poi.id,
        )
        # Step 1 tile: straight RIGHT is blue (22, 17, weight=35); UP/DOWN detour around y=14/20 is much cheaper!
        field = match._get_flanker_field(flanker)
        assert field is not None
        match._step_unit_on_field(flanker, field)
        self.assertNotIn((flanker.x, flanker.y), match.ally_tiles, "Flanker should detour around blue Ally tiles")

        # Verify flipping target POI to ENEMY invalidates cache & causes flanker to re-pick another Ally/Neutral POI
        undefended_poi.owner = "ENEMY"
        match._ff_flanker_cache.pop(undefended_poi.id, None)
        match._flanker_rebuilds_this_tick = 0
        _ = match._get_flanker_field(flanker)
        self.assertEqual(flanker.target_poi_id, defended_poi.id)

        # Verify territory-signature cache reuse (0 rebuilds when unchanged) and <= 2 rebuilds/tick cap
        for p in match.pois[:4]:
            p.owner = "ALLY"
        match._rebuild_poi_caches()
        match._ff_flanker_cache.clear()
        match._flanker_rebuilds_this_tick = 0
        rebuilds = 0
        orig_dijkstra = match._build_flanker_dijkstra

        def spy_dijkstra(poi: gd.POIState) -> list[int]:
            nonlocal rebuilds
            rebuilds += 1
            return orig_dijkstra(poi)

        with mock.patch.object(match, "_build_flanker_dijkstra", side_effect=spy_dijkstra):
            # 4 distinct target POIs in one tick -> capped at <= 2 fresh Dijkstra rebuilds
            for p in match.pois[:4]:
                u = match._spawn_unit("ENEMY", 20, 20, 1, "CAPTURER", "stray", flanker=True, target_poi_id=p.id)
                _ = match._get_flanker_field(u)
            self.assertEqual(rebuilds, 2)

            # Even after > 1.2s, unchanged territory signature triggers 0 rebuilds for cached POIs
            match._flanker_rebuilds_this_tick = 0
            match._last_now += 5.0
            for p in match.pois[:2]:
                u = match._spawn_unit("ENEMY", 20, 20, 1, "CAPTURER", "stray", flanker=True, target_poi_id=p.id)
                _ = match._get_flanker_field(u)
            self.assertEqual(rebuilds, 2)

        # Verify STATE_UPDATE stays <= 12 KB
        payload = match.get_state_payload()
        self.assertLessEqual(len(protocol.encode_packet(payload).encode("utf-8")), 12 * 1024)

    def test_insane_difficulty_hard_numeric_parity_and_zero_extra_wire_bytes(self) -> None:
        # 1. Exact numeric parity across all 10 difficulty tables + protocol pulse speed
        for tbl_name in (
            "_LIVES_BY_DIFF",
            "_POI_LEVEL_STEPS_BY_DIFF",
            "_STRAY_BATCH_BOUNDS_BY_DIFF",
            "_CAPTURER_ALLY_POI_DMG_BY_DIFF",
            "_SPEED_MULT_BY_DIFF",
            "_ENEMY_SPAWN_BOUNDS_BY_DIFF",
            "_PULSE_CAP_BY_DIFF",
            "_PULSE_COOLDOWN_BY_DIFF",
            "_ASSASSIN_CHANCE_BY_DIFF",
            "_ASSASSIN_COOLDOWN_BY_DIFF",
        ):
            tbl = getattr(gd, tbl_name)
            self.assertEqual(
                tbl[protocol.GD_DIFF_INSANE],
                tbl[protocol.GD_DIFF_HARD],
                f"{tbl_name}[INSANE] must match HARD exactly",
            )
        self.assertEqual(
            protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_INSANE],
            protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_HARD],
        )

        # 2. Same seed produces identical maze geometry & 2 Ally / 3 Enemy corner layout, while _insane_ai toggles cleanly
        m_hard = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_HARD, protocol.DENSITY_SPARSE, 5),
            _make_players(2),
            seed=404,
            countdown_sec=0.0,
        )
        m_insane = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 5),
            _make_players(2),
            seed=404,
            countdown_sec=0.0,
        )
        self.assertFalse(m_hard._insane_ai)
        self.assertTrue(m_insane._insane_ai)
        self.assertEqual(m_hard.walls, m_insane.walls)
        self.assertEqual(sum(1 for p in m_insane.pois if p.owner == "ALLY"), 2)
        self.assertEqual(sum(1 for p in m_insane.pois if p.owner == "ENEMY"), 3)
        self.assertEqual(m_insane.players[0].lives, 1)

        # 3. Zero extra wire fields/bytes in STATE_UPDATE compared to HARD
        p_hard = m_hard.get_state_payload(clear_deltas=False)
        p_insane = m_insane.get_state_payload(clear_deltas=False)
        self.assertEqual(set(p_hard.keys()), set(p_insane.keys()))
        self.assertEqual(set(p_hard["gd"].keys()), set(p_insane["gd"].keys()))
        self.assertEqual(set(p_hard["players"][0].keys()), set(p_insane["players"][0].keys()))
        for u_arr in p_insane["gd"]["units"]:
            self.assertEqual(len(u_arr), 9)

    def test_insane_ai_chokepoint_cutting_and_redundant_loop_safety(self) -> None:
        m = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 4),
            _make_players(1),
            seed=501,
            countdown_sec=0.0,
        )
        for y in range(m.height):
            for x in range(m.width):
                m.walls[y][x] = 0
        m._rebuild_neighbors()
        m.ally_tiles.clear()
        m.units.clear()

        # Place two Ally POIs at (5, 10) and (15, 10), others ENEMY
        ally_a, ally_b = m.pois[0], m.pois[1]
        ally_a.owner = "ALLY"
        ally_a.x, ally_a.y = 5, 10
        ally_b.owner = "ALLY"
        ally_b.x, ally_b.y = 15, 10
        for p in m.pois[2:]:
            p.owner = "ENEMY"
        m._rebuild_poi_caches()

        # 1. Redundant blue bridge connecting Ally A (zone x=4..6) to Ally B (zone x=14..16): (7,10)..(13,10) -> NO chokepoints!
        for x in range(7, 14):
            m._add_ally_tile((x, 10))
        self.assertEqual(m._find_ally_chokepoints(), [], "Redundant loop between 2 Ally POIs must NOT be flagged")

        # 2. Hang a 5-tile dead-end supply spur off (10, 10): (10,11)..(10,15) -> (10,10) cuts 5, (10,11) cuts 4, (10,12) cuts 3!
        for y in range(11, 16):
            m._add_ally_tile((10, y))
        chokepoints = m._find_ally_chokepoints()
        top_idx = 10 * m.width + 10
        self.assertIn(top_idx, chokepoints)
        self.assertEqual(chokepoints[0], top_idx, "Highest cut-size chokepoint (10, 10) must rank first")

        # 3. Chokepoint cutter routes toward (10, 10) instead of closer Ally POI core
        m._last_now = m.start_time + 2.0
        m._insane_heavy_rebuilt_this_tick = False
        ff_cp = m._get_chokepoint_field()
        self.assertIsNotNone(ff_cp)
        assert ff_cp is not None
        self.assertEqual(ff_cp[top_idx], 0)

        # 4. Staggering check: #2 heavy capturer does NOT rebuild on the same tick as #1 chokepoint field
        self.assertTrue(m._insane_heavy_rebuilt_this_tick)
        m._ff_heavy_capturers = None
        m._ff_heavy_capturers_sig = None
        with mock.patch.object(m, "_build_heavy_capturer_dijkstra") as spy_heavy:
            _ = m._get_heavy_capturer_field()
            spy_heavy.assert_not_called()

        # 5. HARD never assigns chokepoint_cutter; INSANE assigns ~30% on L1-L2 non-flanker Capturers
        m_hard = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_HARD), _make_players(1), seed=502, countdown_sec=0.0)
        hard_cp = 0
        insane_cp = 0
        for _ in range(80):
            uh = m_hard._spawn_unit("ENEMY", 20, 20, 1, "CAPTURER", "poi")
            m_hard._configure_insane_enemy_spawn(uh)
            if uh.chokepoint_cutter:
                hard_cp += 1
            ui = m._spawn_unit("ENEMY", 20, 20, 1, "CAPTURER", "poi")
            m._configure_insane_enemy_spawn(ui)
            if ui.chokepoint_cutter:
                insane_cp += 1
        self.assertEqual(hard_cp, 0)
        self.assertGreater(insane_cp, 5)
        self.assertLess(insane_cp, 50)

    def test_insane_ai_heavy_capturer_blue_avoidance_vs_hard(self) -> None:
        # Compare INSANE vs HARD with identical open map & single target POI at (25, 17)
        results: dict[str, tuple[int, int]] = {}
        for diff in (protocol.GD_DIFF_HARD, protocol.GD_DIFF_INSANE):
            m = gd.GroundDefenseMatch(_gd_settings(35, diff), _make_players(1), seed=503, countdown_sec=0.0)
            for y in range(m.height):
                for x in range(m.width):
                    m.walls[y][x] = 0
            m._rebuild_neighbors()
            m.units.clear()
            m.pulses.clear()
            m.ally_tiles.clear()
            target_poi = m.pois[0]
            target_poi.owner = "NEUTRAL"
            target_poi.x, target_poi.y = 25, 17
            for p in m.pois[1:]:
                p.owner = "ENEMY"
            m._rebuild_poi_caches()
            m.players[0].x, m.players[0].y = 2, 2

            # Place 1 blue tile directly in front of unit at (21, 17) -> cost 5 vs 3-tile detour around y=16/18!
            m._add_ally_tile((21, 17))
            u = m._spawn_unit("ENEMY", x=20, y=17, level=4, role="CAPTURER", source="poi", speed=21.0)
            m.tick(now=m.start_time + 0.05)
            results[diff] = (u.x, u.y)

        # HARD walks straight onto the blue tile (21, 17); INSANE L4 Capturer sidesteps around it (y != 17)!
        self.assertEqual(results[protocol.GD_DIFF_HARD], (21, 17))
        self.assertNotEqual(results[protocol.GD_DIFF_INSANE], (20, 17))
        self.assertNotEqual(results[protocol.GD_DIFF_INSANE], (21, 17))

    def test_insane_ai_target_splitting_anti_clumping_and_laser_dodge(self) -> None:
        m = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_INSANE), _make_players(2), seed=504, countdown_sec=0.0)
        for y in range(m.height):
            for x in range(m.width):
                m.walls[y][x] = 0
        m._rebuild_neighbors()
        m.units.clear()
        m.pulses.clear()
        p1, p2 = m.players[0], m.players[1]
        p1.x, p1.y = 5, 17
        p2.x, p2.y = 30, 17

        # 1. Target-splitting: Attackers alternate p1 / p2; L1 Capturers alternate across non-Enemy POIs
        atk_targets: list[str | None] = []
        for _ in range(4):
            u = m._spawn_unit("ENEMY", 17, 17, 2, "ATTACKER", "poi")
            m._configure_insane_enemy_spawn(u)
            atk_targets.append(u.target_player_id)
        self.assertEqual(atk_targets, [p1.player_id, p2.player_id, p1.player_id, p2.player_id])

        non_enemy = [p for p in m.pois if p.owner != "ENEMY"]
        self.assertGreaterEqual(len(non_enemy), 2)
        cap_targets: set[int] = set()
        for _ in range(12):
            u = m._spawn_unit("ENEMY", 17, 17, 1, "CAPTURER", "poi")
            m._configure_insane_enemy_spawn(u)
            if not u.chokepoint_cutter and u.target_poi_id is not None:
                cap_targets.add(u.target_poi_id)
        self.assertGreaterEqual(len(cap_targets), 2)

        # 2. Anti-clumping:
        #    (a) Equal-best_d tie-break: from (17, 16) to p1=(5, 17), both (16, 16) & (17, 17) have best_d=12;
        #        with 2 enemies on (16, 16), INSANE must deterministically pick (17, 17) instead of stacking!
        p1.aim_dir = "UP"  # keep laser out of the way
        p2.aim_dir = "UP"
        t_ac = m.start_time
        for trial in range(10):
            m.units.clear()
            m._spawn_unit("ENEMY", 16, 16, 1, "ATTACKER", "poi", speed=0.0, target_player_id=p1.player_id)
            m._spawn_unit("ENEMY", 16, 16, 1, "ATTACKER", "poi", speed=0.0, target_player_id=p1.player_id)
            u_spread = m._spawn_unit("ENEMY", 17, 16, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
            t_ac += 0.05
            m.tick(now=t_ac)
            self.assertEqual((u_spread.x, u_spread.y), (17, 17), f"Trial {trial}: anti-clumping must pick unoccupied best_d tile")

        #    (b) All best_d neighbors have >=2 enemies -> prefers <2-occupied neighbor with field[nb] <= best_d + 1
        m.units.clear()
        n = m.width
        u_a = m._spawn_unit("ENEMY", 16, 17, 1, "CAPTURER", "poi", speed=0.0)
        u_b = m._spawn_unit("ENEMY", 16, 17, 1, "CAPTURER", "poi", speed=0.0)
        u_c = m._spawn_unit("ENEMY", 17, 17, 1, "CAPTURER", "poi", speed=0.0)
        m._units_by_pos = {(16, 17): [u_a, u_b], (17, 17): [u_c]}
        m._dead_uids.clear()
        m._laser_danger_tiles = set()
        custom_field = [100] * (n * n)
        custom_field[17 * n + 17] = 12  # cur
        custom_field[17 * n + 16] = 10  # best_d=10 (occupied by 2 enemies)
        custom_field[16 * n + 17] = 11  # best_d+1=11 (occupied by 0 enemies!)
        m._step_unit_on_field(u_c, custom_field)
        m._units_by_pos = None
        self.assertEqual((u_c.x, u_c.y), (17, 16), "INSANE anti-clumping must pick <2-occupied best_d+1 alternate")

        # 3. Laser-Line Dodge: p1 aims RIGHT along y=17; Assassin & L4 Attacker at (10, 17) sidestep off y=17!
        m.units.clear()
        p1.x, p1.y = 5, 17
        p1.aim_dir = "RIGHT"
        assn = m._spawn_unit(
            "ENEMY", 10, 17, 1, "ATTACKER", "assassin", speed=21.0, is_assassin=True, target_player_id=p1.player_id
        )
        heavy_atk = m._spawn_unit(
            "ENEMY", 11, 17, 4, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id
        )
        t_ac += 0.05
        m.tick(now=t_ac)
        self.assertNotEqual(assn.y, 17, "INSANE Assassin must sidestep active laser line")
        self.assertNotEqual(heavy_atk.y, 17, "INSANE L4 Attacker must sidestep active laser line")

        # 4. Laser-dodge anti-oscillation: with two equal-cost safe dodge tiles, prefer non-prev_pos over bouncing back
        m.units.clear()
        m.enemy_tiles.clear()
        p1.x, p1.y = 5, 17
        p1.aim_dir = "RIGHT"  # danger line covers y=17, x=6..13
        for trial in range(10):
            m.units.clear()
            u_osc = m._spawn_unit(
                "ENEMY", 10, 17, 4, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id
            )
            # Mark (10, 16) as previous tile; both (10, 16) and (10, 18) are equal-distance safe dodge tiles
            u_osc.prev_x, u_osc.prev_y = 10, 16
            t_ac += 0.05
            m.tick(now=t_ac)
            self.assertEqual(
                (u_osc.x, u_osc.y),
                (10, 18),
                f"Trial {trial}: laser dodge must prefer non-prev_pos tile to avoid 2-tile oscillation",
            )

        # 5. Never freeze in a 1-tile corridor when no safe alternate exists
        m.units.clear()
        for x in range(5, 12):
            m.walls[17][x] = protocol.WALL_UP | protocol.WALL_DOWN
        m._rebuild_neighbors()
        assn_corr = m._spawn_unit(
            "ENEMY", 10, 17, 1, "ATTACKER", "assassin", speed=21.0, is_assassin=True, target_player_id=p1.player_id
        )
        t_ac += 0.05
        m.tick(now=t_ac)
        self.assertEqual((assn_corr.x, assn_corr.y), (9, 17), "Unit must advance and never freeze in 1-tile corridor")

    def test_insane_flag_spawned_units_move_immediately_no_rally_freeze(self) -> None:
        m = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_INSANE), _make_players(1), seed=505, countdown_sec=0.0)
        for y in range(m.height):
            for x in range(m.width):
                m.walls[y][x] = 0
        m._rebuild_neighbors()
        m.units.clear()
        m.pulses.clear()
        m._stray_spawn_timer = 9999.0
        m._enemy_spawn_timer = 9999.0

        ep = next(p for p in m.pois if p.owner == "ENEMY")
        ep.x, ep.y = 20, 20
        m._rebuild_poi_caches()
        p1 = m.players[0]
        # Player within 6 tiles (previously triggered threatened-POI rally freeze)
        p1.x, p1.y = 15, 20
        p1.aim_dir = "UP"

        self.assertFalse(hasattr(ep, "rally_timer"), "POIState must not have removed rally_timer field")
        u_atk = m._spawn_unit("ENEMY", ep.x, ep.y, 1, "ATTACKER", "poi", speed=21.0)
        m._configure_insane_enemy_spawn(u_atk)
        u_cap = m._spawn_unit("ENEMY", ep.x, ep.y, 1, "CAPTURER", "poi", speed=21.0)
        m._configure_insane_enemy_spawn(u_cap)
        self.assertFalse(hasattr(u_atk, "rally_poi_id"), "AIUnit must not have removed rally_poi_id field")

        # First step moves both flag-spawned units immediately with zero freezing
        m.tick(now=m.start_time + 0.05)
        self.assertNotEqual((u_atk.x, u_atk.y), (ep.x, ep.y), "INSANE POI-spawned ATTACKER must move immediately")
        self.assertNotEqual((u_cap.x, u_cap.y), (ep.x, ep.y), "INSANE POI-spawned CAPTURER must move immediately")

    def test_insane_35x35_and_50x50_tick_performance_budget(self) -> None:
        for size in (35, 50):
            with self.subTest(grid_size=size):
                m = gd.GroundDefenseMatch(
                    _gd_settings(size, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 6),
                    _make_players(4),
                    seed=600 + size,
                    countdown_sec=0.0,
                )
                # Populate active INSANE mix (chokepoint cutters, L3-L5 capturers, split attackers, flankers, assassins)
                enemy_pois = [p for p in m.pois if p.owner == "ENEMY"]
                for i in range(40):
                    ep = enemy_pois[i % len(enemy_pois)]
                    role = "ATTACKER" if i % 3 == 0 else "CAPTURER"
                    lvl = 1 + (i % 5)
                    u = m._spawn_unit("ENEMY", ep.x, ep.y, lvl, role, "poi", flanker=(i % 7 == 0 and role == "CAPTURER"))
                    m._configure_insane_enemy_spawn(u)
                t = m.start_time
                max_ms = 0.0
                for _ in range(20):
                    t += 0.05
                    t0 = time.perf_counter()
                    evts = m.tick(now=t)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    max_ms = max(max_ms, dt_ms)
                    payload = m.get_state_payload(evts)
                    self.assertLessEqual(len(protocol.encode_packet(payload).encode("utf-8")), 12 * 1024)
                self.assertLess(max_ms, 50.0, f"INSANE {size}x{size} max tick {max_ms:.2f}ms exceeded 50ms budget")

    def test_insane_cache_invalidation_on_neutral_to_enemy_and_shared_ally_poi_flip(self) -> None:
        m = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 4),
            _make_players(1),
            seed=707,
            countdown_sec=0.0,
        )
        for y in range(m.height):
            for x in range(m.width):
                m.walls[y][x] = 0
        m._rebuild_neighbors()
        m.ally_tiles.clear()
        m.units.clear()

        ally_a, ally_b, neutral_p = m.pois[1], m.pois[2], m.pois[3]
        ally_a.owner = "ALLY"
        ally_a.x, ally_a.y = 5, 10
        ally_b.owner = "ALLY"
        ally_b.x, ally_b.y = 15, 10
        neutral_p.owner = "NEUTRAL"
        neutral_p.x, neutral_p.y = 25, 25
        for p in m.pois:
            if p not in (ally_a, ally_b, neutral_p):
                p.owner = "ENEMY"
        m._rebuild_poi_caches()

        # 1. Heavy Capturer cache invalidates immediately when NEUTRAL POI flips to ENEMY
        m._insane_heavy_rebuilt_this_tick = False
        ff_before = m._get_heavy_capturer_field()
        self.assertIsNotNone(ff_before)
        assert ff_before is not None
        neut_idx = neutral_p.y * m.width + neutral_p.x
        self.assertEqual(ff_before[neut_idx], 0, "NEUTRAL POI must start at dist == 0 in heavy capturer field")

        m._flip_poi_to_enemy(neutral_p)
        m._insane_heavy_rebuilt_this_tick = False
        ff_after = m._get_heavy_capturer_field()
        self.assertIsNotNone(ff_after)
        assert ff_after is not None
        self.assertGreater(
            ff_after[neut_idx],
            0,
            "Newly ENEMY POI must immediately stop having dist == 0 in heavy capturer field",
        )

        # 2. Chokepoint BFS cache invalidates when 1 of 2 Ally POIs on a shared blue bridge flips (0 tiles pruned!)
        for x in range(7, 14):  # 7 blue tiles bridging Ally A (x=4..6) <-> Ally B (x=14..16)
            m._add_ally_tile((x, 10))
        tiles_before = set(m.ally_tiles)
        m._insane_heavy_rebuilt_this_tick = False
        cp_before = m._get_chokepoint_field()
        self.assertIsNone(cp_before, "Shared 2-POI blue bridge has no chokepoints while both Ally POIs stand")

        # Flip Ally B -> NEUTRAL: all 7 blue tiles stay connected to Ally A (0 tiles pruned!), yet bridge is now a 7-tile dead end!
        m._flip_poi_to_neutral(ally_b)
        self.assertEqual(m.ally_tiles, tiles_before, "0 blue tiles should be pruned since Ally A still supplies them")
        m._insane_heavy_rebuilt_this_tick = False
        cp_after = m._get_chokepoint_field()
        self.assertIsNotNone(
            cp_after,
            "Chokepoint cache must invalidate when Ally B flips even with 0 pruned blue tiles",
        )
        assert cp_after is not None
        root_bridge_idx = 10 * m.width + 7
        self.assertEqual(cp_after[root_bridge_idx], 0, "Newly exposed root tile (7, 10) must be targeted as chokepoint")

    def test_insane_opportunistic_poi_flag_grab_vs_assassin_and_hard(self) -> None:
        # 1. INSANE ATTACKER grabs undefended 3x3 POI from up to 4 steps away (1-2+ tiles outside border),
        #    and 5x5 Center HQ from up to 5 steps away; L1 skips if a blue tile blocks the only short path
        #    while L2+ smashes through; direct_grab prefers open non-blue doorway; Assassins stay locked on player!
        m_ins = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_INSANE), _make_players(1), seed=801, countdown_sec=0.0)
        for y in range(m_ins.height):
            for x in range(m_ins.width):
                m_ins.walls[y][x] = 0
        m_ins._rebuild_neighbors()
        m_ins.units.clear()
        m_ins.pulses.clear()
        m_ins.ally_tiles.clear()
        m_ins._stray_spawn_timer = 9999.0
        m_ins._enemy_spawn_timer = 9999.0

        # Move all POIs except pois[1] (3x3) away as ENEMY
        target_poi = m_ins.pois[1]  # 3x3 POI (is_center=False)
        target_poi.owner = "ALLY"
        target_poi.hp = 100.0
        target_poi.x, target_poi.y = 20, 20
        for p in m_ins.pois:
            if p is not target_poi:
                p.owner = "ENEMY"
                p.x, p.y = 32, 32
        m_ins._rebuild_poi_caches()

        p1 = m_ins.players[0]
        p1.x, p1.y = 10, 20
        p1.aim_dir = "RIGHT"  # laser ray covers (11..18, 20)

        # (a) 4 steps outside 3x3 flag core -> (16, 20) is 2 tiles outside border (x=19); ATTACKER turns EAST to grab!
        atk_near = m_ins._spawn_unit("ENEMY", 16, 20, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
        # 5 steps from 3x3 flag -> (15, 20) exceeds <=4 threshold; ATTACKER keeps chasing player WEST!
        atk_far = m_ins._spawn_unit("ENEMY", 15, 20, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
        t = m_ins.start_time + 0.05
        m_ins.tick(now=t)
        self.assertEqual((atk_near.x, atk_near.y), (17, 20), "INSANE ATTACKER at d=4 from 3x3 flag must turn toward flag")
        self.assertNotEqual((atk_far.x, atk_far.y), (16, 20), "INSANE ATTACKER at d=5 from 3x3 flag must not grab")

        # Assassin right next to core (19, 20) with clear path to p1 still ignores flag and hunts player WEST!
        p1.aim_dir = "UP"
        m_ins.units.clear()
        assn = m_ins._spawn_unit(
            "ENEMY", 19, 20, 1, "ATTACKER", "assassin", speed=21.0, is_assassin=True, target_player_id=p1.player_id
        )
        t += 0.05
        m_ins.tick(now=t)
        self.assertIn(assn, m_ins.units)
        self.assertEqual((assn.x, assn.y), (18, 20), "INSANE Assassin must ignore nearby flag and hunt player")

        # (b) 5x5 Center HQ (pois[0], is_center=True) allows grab at d=5 (1 tile outside 5x5 border)
        center_poi = m_ins.pois[0]
        center_poi.owner = "NEUTRAL"
        center_poi.x, center_poi.y = 20, 10
        target_poi.owner = "ENEMY"
        m_ins._rebuild_poi_caches()
        m_ins._refresh_flow_fields(1.0)
        p1.x, p1.y = 10, 10
        p1.aim_dir = "UP"
        m_ins.units.clear()
        atk_hq = m_ins._spawn_unit("ENEMY", 15, 10, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
        t += 0.05
        m_ins.tick(now=t)
        self.assertEqual((atk_hq.x, atk_hq.y), (16, 10), "INSANE ATTACKER at d=5 from 5x5 Center HQ must grab")

        # (c) Blue-tile blocking: 1-tile corridor to 3x3 flag has a blue tile at (18, 20);
        #     L1 skips (1 >= 1 -> chases player WEST), L2 smashes through (1 < 2 -> steps EAST toward flag)!
        center_poi.owner = "ENEMY"
        target_poi.owner = "ALLY"
        target_poi.x, target_poi.y = 20, 20
        m_ins._rebuild_poi_caches()
        m_ins._refresh_flow_fields(1.0)
        for x in range(16, 21):
            m_ins.walls[20][x] = protocol.WALL_UP | protocol.WALL_DOWN
        m_ins._rebuild_neighbors()
        m_ins.ally_tiles.clear()
        m_ins._add_ally_tile((18, 20))
        p1.x, p1.y = 10, 20
        p1.aim_dir = "UP"
        m_ins.units.clear()
        u_l1 = m_ins._spawn_unit("ENEMY", 17, 20, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
        u_l2 = m_ins._spawn_unit("ENEMY", 17, 20, 2, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
        t += 0.05
        m_ins.tick(now=t)
        self.assertEqual((u_l1.x, u_l1.y), (16, 20), "L1 must skip blue-blocked flag grab and chase player")
        self.assertEqual((u_l2.x, u_l2.y), (18, 20), "L2 must smash through 1 blocking blue tile to grab flag")

        # (d) Direct-grab non-blue doorway preference: from (18, 19) to (20, 20), both (19, 19) & (18, 20) have d=2;
        #     with (18, 20) blue and (19, 19) open, L1 must deterministically pick (19, 19)!
        for x in range(16, 21):
            m_ins.walls[20][x] = 0
        m_ins._rebuild_neighbors()
        m_ins.ally_tiles.clear()
        m_ins._add_ally_tile((18, 20))
        for trial in range(10):
            m_ins.units.clear()
            u_door = m_ins._spawn_unit("ENEMY", 18, 19, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
            t += 0.05
            m_ins.tick(now=t)
            self.assertEqual((u_door.x, u_door.y), (19, 19), f"Trial {trial}: direct_grab must prefer non-blue doorway")

        # 2. HARD ATTACKER inside Ally POI zone keeps chasing player (HARD behavior unchanged!)
        m_hard = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_HARD), _make_players(1), seed=801, countdown_sec=0.0)
        for y in range(m_hard.height):
            for x in range(m_hard.width):
                m_hard.walls[y][x] = 0
        m_hard._rebuild_neighbors()
        m_hard.units.clear()
        m_hard.pulses.clear()
        m_hard._stray_spawn_timer = 9999.0
        m_hard._enemy_spawn_timer = 9999.0
        h_poi = m_hard.pois[1]
        h_poi.owner = "ALLY"
        h_poi.hp = 100.0
        h_poi.x, h_poi.y = 20, 20
        m_hard._rebuild_poi_caches()
        hp1 = m_hard.players[0]
        hp1.x, hp1.y = 14, 20
        h_atk = m_hard._spawn_unit("ENEMY", 19, 20, 4, "ATTACKER", "poi", speed=21.0)
        m_hard.tick(now=m_hard.start_time + 0.05)
        self.assertEqual((h_atk.x, h_atk.y), (18, 20), "HARD ATTACKER must remain unchanged and walk WEST toward player")
        self.assertEqual(h_poi.owner, "ALLY")

    def test_insane_green_tile_cover_hugging_dijkstra_tiebreak_and_laser_dodge(self) -> None:
        m = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_INSANE), _make_players(1), seed=802, countdown_sec=0.0)
        for y in range(m.height):
            for x in range(m.width):
                m.walls[y][x] = 0
        m._rebuild_neighbors()
        m.units.clear()
        m.pulses.clear()
        m.ally_tiles.clear()
        m.enemy_tiles.clear()
        m._stray_spawn_timer = 9999.0
        m._enemy_spawn_timer = 9999.0

        target_poi = m.pois[1]
        target_poi.owner = "NEUTRAL"
        target_poi.x, target_poi.y = 20, 17
        for p in m.pois:
            if p is not target_poi:
                p.owner = "ENEMY"
                p.x, p.y = 30, 30
        m._rebuild_poi_caches()
        p1 = m.players[0]
        p1.x, p1.y = 2, 2
        p1.aim_dir = "UP"

        # 1. Heavy Capturer Dijkstra (2/3/10): parallel green corridor at y=16 (9 tiles -> cost ~20) beats exposed neutral y=17 (9 tiles -> cost 27)!
        for x in range(10, 21):
            m._add_enemy_tile((x, 16))
        m._ff_heavy_capturers = None
        m._ff_heavy_capturers_sig = None
        heavy_u = m._spawn_unit("ENEMY", 10, 17, 4, "CAPTURER", "poi", speed=21.0)
        t = m.start_time + 0.05
        m.tick(now=t)
        self.assertEqual((heavy_u.x, heavy_u.y), (10, 16), "L4 Capturer must step into green cover corridor (cost 2 vs 3)")

        # 2. Equal-distance best_d tie-break prefers green cover over exposed dark floor deterministically
        #    Keep target_poi ALLY far away at (2, 32) so game stays live and u_tie isn't near a flag
        target_poi.owner = "ALLY"
        target_poi.x, target_poi.y = 2, 32
        m._rebuild_poi_caches()
        m._refresh_flow_fields(1.0)
        p1.x, p1.y = 5, 17
        p1.aim_dir = "UP"
        m.enemy_tiles.clear()
        m._add_enemy_tile((16, 16))  # Green cover on (16, 16), exposed dark floor on (17, 17); both best_d=12 from (17, 16)
        for trial in range(10):
            m.units.clear()
            u_tie = m._spawn_unit("ENEMY", 17, 16, 1, "ATTACKER", "poi", speed=21.0, target_player_id=p1.player_id)
            t += 0.05
            m.tick(now=t)
            self.assertEqual((u_tie.x, u_tie.y), (16, 16), f"Trial {trial}: tie-break must prefer green cover tile")

        # 3. Laser-Line Dodge ducks into green cover (10, 16) over exposed floor (10, 18)
        p1.x, p1.y = 5, 17
        p1.aim_dir = "RIGHT"
        m.enemy_tiles.clear()
        m._add_enemy_tile((10, 16))
        for trial in range(10):
            m.units.clear()
            assn = m._spawn_unit(
                "ENEMY", 10, 17, 1, "ATTACKER", "assassin", speed=21.0, is_assassin=True, target_player_id=p1.player_id
            )
            t += 0.05
            m.tick(now=t)
            self.assertEqual((assn.x, assn.y), (10, 16), f"Trial {trial}: laser dodge must prefer green cover")

    def test_insane_dynamic_tactical_stray_batch_vs_hard(self) -> None:
        # Scenario A: 4 weak undefended POIs -> 100% CAPTURER, high Weak-Point Striker share hitting >= 2 weak POIs,
        #             staged in quiet low-player-activity green tiles (>= 10 Chebyshev from players when available)
        m_a = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 5),
            _make_players(2),
            seed=803,
            countdown_sec=0.0,
        )
        for y in range(m_a.height):
            for x in range(m_a.width):
                m_a.walls[y][x] = 0
        m_a._rebuild_neighbors()
        m_a.units.clear()
        m_a.pulses.clear()
        m_a.ally_tiles.clear()
        m_a.enemy_tiles.clear()
        m_a._enemy_spawn_timer = 9999.0

        coords = ((28, 8), (28, 26), (12, 28), (18, 6))
        for idx, (px, py) in enumerate(coords):
            m_a.pois[idx + 1].owner = "ALLY" if idx < 2 else "NEUTRAL"
            m_a.pois[idx + 1].x, m_a.pois[idx + 1].y = px, py
        for p in m_a.pois[5:]:
            p.owner = "ENEMY"
        m_a.pois[0].owner = "ENEMY"
        m_a.pois[0].x, m_a.pois[0].y = 18, 18
        m_a._rebuild_poi_caches()
        # Even with low-HP players near green edge (10, 18), INSANE stray batch MUST stay 100% CAPTURER!
        m_a.players[0].x, m_a.players[0].y, m_a.players[0].hp = 10, 18, 35.0
        m_a.players[1].x, m_a.players[1].y, m_a.players[1].hp = 11, 18, 40.0
        for x in range(15, 26):
            for y in range(14, 24):
                if (x, y) not in m_a._poi_by_tile:
                    m_a._add_enemy_tile((x, y))

        m_a._stray_spawn_timer = 0.01
        m_a.tick(now=m_a.start_time + 0.05)
        strays_a = [u for u in m_a.units if u.source == "stray"]
        self.assertGreater(len(strays_a), 0)
        self.assertTrue(
            all(u.role == "CAPTURER" for u in strays_a),
            "INSANE stray batch must be 100% CAPTURER (0 ATTACKER strays even with low-HP players)",
        )
        strikers_a = [u for u in strays_a if u.flanker]
        self.assertGreaterEqual(len(strikers_a), len(strays_a) // 2, "Many weak POIs must boost Weak-Point Strikers")
        distinct_targets = {u.target_poi_id for u in strikers_a if u.target_poi_id is not None}
        self.assertGreaterEqual(len(distinct_targets), 2, "Strikers must split across multiple weak POIs simultaneously")
        for u in strikers_a:
            ff = m_a._get_poi_static_field(u.target_poi_id) if u.target_poi_id is not None else None
            self.assertIsNotNone(ff)
            assert ff is not None
            self.assertLessEqual(ff[u.home_y * m_a.width + u.home_x], 18, "Strikers should stage on nearby green tiles")
            # Quiet-zone Tier 1 (>= 10 Chebyshev from players) exists for all targets here
            for pl in m_a.players:
                self.assertGreaterEqual(
                    max(abs(u.home_x - pl.x), abs(u.home_y - pl.y)),
                    10,
                    f"Striker at ({u.home_x},{u.home_y}) should prefer quiet zone >=10 from player ({pl.x},{pl.y})",
                )

        # Scenario B: All POIs heavily fortified + Ally blue chokepoint bridge + low-HP players near west frontline ->
        #             0 ATTACKER strays; Chokepoint Cutters staged near chokepoint (choke_ff <= 14, >= 8 from players);
        #             Multi-Front Capturers focus on quiet low-player-activity frontline (>= 8 from players)
        m_b = gd.GroundDefenseMatch(
            _gd_settings(35, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 4),
            _make_players(2),
            seed=804,
            countdown_sec=0.0,
        )
        for y in range(m_b.height):
            for x in range(m_b.width):
                m_b.walls[y][x] = 0
        m_b._rebuild_neighbors()
        m_b.units.clear()
        m_b.pulses.clear()
        m_b.ally_tiles.clear()
        m_b.enemy_tiles.clear()
        m_b._enemy_spawn_timer = 9999.0

        fort_poi = m_b.pois[1]
        fort_poi.owner = "ALLY"
        fort_poi.x, fort_poi.y = 5, 5
        for p in m_b.pois:
            if p is not fort_poi:
                p.owner = "ENEMY"
                p.x, p.y = 32, 32
        m_b._rebuild_poi_caches()
        # Fortify around fort_poi AND extend a 1-tile-wide blue supply bridge down to (5, 16) -> clear chokepoint!
        for ty in range(fort_poi.y - 3, fort_poi.y + 4):
            for tx in range(fort_poi.x - 3, fort_poi.x + 4):
                if (tx, ty) not in fort_poi.zone_tiles():
                    m_b._add_ally_tile((tx, ty))
        for ty in range(9, 17):
            m_b._add_ally_tile((5, ty))

        p1, p2 = m_b.players[0], m_b.players[1]
        p1.x, p1.y, p1.hp = 26, 26, 30.0
        p2.x, p2.y, p2.hp = 28, 26, 35.0
        # Green patch near chokepoint (x=8..14, y=10..16, quiet >= 10 from players) AND busy patch near players (x=22..29, y=22..29)
        for x in range(8, 15):
            for y in range(10, 17):
                m_b._add_enemy_tile((x, y))
        for x in range(22, 30):
            for y in range(22, 30):
                if (x, y) not in m_b._poi_by_tile:
                    m_b._add_enemy_tile((x, y))

        m_b._stray_spawn_timer = 0.01
        m_b.tick(now=m_b.start_time + 0.05)
        strays_b = [u for u in m_b.units if u.source == "stray"]
        self.assertGreater(len(strays_b), 0)
        self.assertTrue(
            all(u.role == "CAPTURER" for u in strays_b),
            "INSANE fortified/low-HP stray batch must still be 100% CAPTURER (0 ATTACKER strays)",
        )
        cutters_b = [u for u in strays_b if u.chokepoint_cutter]
        self.assertGreater(len(cutters_b), 0, "Fortified map with blue bridge must spawn Chokepoint Cutters")
        choke_ff = m_b._get_chokepoint_field()
        self.assertIsNotNone(choke_ff)
        assert choke_ff is not None
        for c in cutters_b:
            self.assertLessEqual(
                choke_ff[c.home_y * m_b.width + c.home_x],
                14,
                "Chokepoint Cutters must stage near detected Ally chokepoints (choke_ff <= 14)",
            )
            for pl in m_b.players:
                self.assertGreaterEqual(max(abs(c.home_x - pl.x), abs(c.home_y - pl.y)), 8)

        # Scenario C: HARD stray batch stays 100% CAPTURER (untouched!)
        m_h = gd.GroundDefenseMatch(_gd_settings(35, protocol.GD_DIFF_HARD), _make_players(2), seed=804, countdown_sec=0.0)
        m_h.units.clear()
        m_h._enemy_spawn_timer = 9999.0
        for x in range(10, 25):
            if (x, 17) not in m_h._poi_by_tile:
                m_h._add_enemy_tile((x, 17))
        m_h._stray_spawn_timer = 0.01
        m_h.tick(now=m_h.start_time + 0.05)
        hard_strays = [u for u in m_h.units if u.source == "stray"]
        self.assertGreater(len(hard_strays), 0)
        self.assertTrue(all(u.role == "CAPTURER" for u in hard_strays), "HARD stray batch must remain 100% CAPTURER")

        # Scenario D: 100x100 9-player dense INSANE stray batch stays < 10ms and 100% CAPTURER
        m_big = gd.GroundDefenseMatch(
            _gd_settings(100, protocol.GD_DIFF_INSANE, protocol.DENSITY_SPARSE, 6),
            _make_players(9),
            seed=805,
            countdown_sec=0.0,
        )
        m_big.units.clear()
        for y in range(25, 90):
            for x in range(25, 95):
                if (x, y) not in m_big._poi_by_tile and (x, y) not in m_big.ally_tiles:
                    m_big._add_enemy_tile((x, y))
        # Warm static per-POI BFS cache (populated once per match during early ticks before first 45-60s stray wave)
        for p in m_big.pois:
            if p.owner != "ENEMY":
                m_big._get_poi_static_field(p.id)
        # Real frontline border tiles (tiles adjacent to non-enemy tiles)
        et = m_big.enemy_tiles
        frontline_big = [
            (x, y)
            for (x, y) in et
            if (x + 1, y) not in et or (x - 1, y) not in et or (x, y + 1) not in et or (x, y - 1) not in et
        ]
        t0 = time.perf_counter()
        m_big._spawn_insane_tactical_stray_batch(60, frontline_big, [])
        batch_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(batch_ms, 10.0, f"100x100 9P INSANE stray batch took {batch_ms:.2f}ms (budget < 10ms)")
        self.assertTrue(all(u.role == "CAPTURER" for u in m_big.units if u.source == "stray"))


if __name__ == "__main__":
    unittest.main()
