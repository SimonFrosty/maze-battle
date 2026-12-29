"""TDD test suite and 120-unit performance benchmark for Ground Defense co-op PvE engine."""
from __future__ import annotations

from collections import deque
import time
import unittest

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
) -> dict:
    return protocol.validate_lobby_settings(
        {
            "gamemode": protocol.MODE_GROUND,
            "grid_size": grid_size,
            "density_mode": density_mode,
            "gd_difficulty": difficulty,
            "gd_neutral_pois": neutral_pois,
        },
        dev_mode=(grid_size > 50 or density_mode == protocol.DENSITY_CUSTOM),
    )


class GroundDefenseMazeGeneratorTests(unittest.TestCase):
    def test_symmetric_equal_distance_maze_across_sizes_and_densities(self) -> None:
        cases = [
            (35, protocol.DENSITY_SPARSE, protocol.GD_DIFF_EASY, 5),
            (35, protocol.DENSITY_DENSE, protocol.GD_DIFF_HARD, 7),
            (40, protocol.DENSITY_SPARSE, protocol.GD_DIFF_MEDIUM, 5),
            (40, protocol.DENSITY_DENSE, protocol.GD_DIFF_MEDIUM, 6),
            (50, protocol.DENSITY_SPARSE, protocol.GD_DIFF_HARD, 9),
            (50, protocol.DENSITY_DENSE, protocol.GD_DIFF_EASY, 3),
        ]
        for idx, (size, density, diff, n_stray) in enumerate(cases):
            with self.subTest(size=size, density=density, diff=diff, n_stray=n_stray):
                match = gd.GroundDefenseMatch(
                    _gd_settings(size, diff, density, n_stray),
                    _make_players(2),
                    seed=100 + idx,
                )
                n = match.width
                self.assertEqual(n, size)
                self.assertEqual(len(match.pois), 7 + n_stray)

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

                # 100% of n^2 cells are reachable
                center_poi = next(p for p in match.pois if p.is_center)
                dists = _bfs(match.walls, (center_poi.x, center_poi.y))
                self.assertEqual(len(dists), n * n)

                # Center 5x5 room and all 3x3 POI rooms have zero interior walls
                for poi in match.pois:
                    half = poi.span // 2
                    for ty in range(poi.y - half, poi.y + half + 1):
                        for tx in range(poi.x - half, poi.x + half + 1):
                            if tx + 1 <= poi.x + half:
                                self.assertFalse(match.walls[ty][tx] & protocol.WALL_RIGHT)
                            if ty + 1 <= poi.y + half:
                                self.assertFalse(match.walls[ty][tx] & protocol.WALL_DOWN)

                # Core POIs: exact equal shortest-path distance from Center to all 4 corners & both sides
                tl, ml, bl = match.pois[1], match.pois[2], match.pois[3]
                tr, mr, br = match.pois[4], match.pois[5], match.pois[6]
                corner_dists = [
                    dists[(tl.x, tl.y)],
                    dists[(tr.x, tr.y)],
                    dists[(bl.x, bl.y)],
                    dists[(br.x, br.y)],
                ]
                self.assertEqual(len(set(corner_dists)), 1, f"Corner distances unequal: {corner_dists}")
                self.assertEqual(dists[(ml.x, ml.y)], dists[(mr.x, mr.y)])

                # Difficulty initial Enemy POI counts: Easy=1, Medium=2, Hard=3
                enemy_owners = [p.owner for p in (tr, mr, br)]
                if diff == protocol.GD_DIFF_EASY:
                    self.assertEqual(enemy_owners, ["NEUTRAL", "ENEMY", "NEUTRAL"])
                elif diff == protocol.GD_DIFF_MEDIUM:
                    self.assertEqual(enemy_owners, ["ENEMY", "NEUTRAL", "ENEMY"])
                else:
                    self.assertEqual(enemy_owners, ["ENEMY", "ENEMY", "ENEMY"])

    def test_hard_difficulty_biases_stray_neutral_pois_to_right_half(self) -> None:
        right_count = 0
        total_stray = 0
        for seed in range(1, 16):
            match = gd.GroundDefenseMatch(
                _gd_settings(40, protocol.GD_DIFF_HARD, protocol.DENSITY_SPARSE, 8),
                _make_players(1),
                seed=seed,
            )
            mid = match.width // 2
            for poi in match.pois[7:]:
                total_stray += 1
                if poi.x > mid:
                    right_count += 1
        self.assertGreater(right_count / total_stray, 0.65)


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
        # p1 spawns at Ally POI 1 (2, 2); zone is [1..3] x [1..3]
        p1.x, p1.y = 3, 2
        p1.can_paint = True

        # Walk RIGHT into neutral floor (4,2) -> (5,2) -> (6,2): paints connected Ally supply line
        match.apply_move("p1", "RIGHT")
        match.apply_move("p1", "RIGHT")
        match.apply_move("p1", "RIGHT")
        self.assertEqual((p1.x, p1.y), (6, 2))
        self.assertTrue({(4, 2), (5, 2), (6, 2)}.issubset(match.ally_tiles))
        self.assertTrue(p1.can_paint)

        # Enemy infected tile at (7, 2): player CANNOT paint/overwrite it (stalemate)
        match._add_enemy_tile((7, 2))
        match.apply_move("p1", "RIGHT")
        self.assertEqual((p1.x, p1.y), (7, 2))
        self.assertIn((7, 2), match.enemy_tiles)
        self.assertNotIn((7, 2), match.ally_tiles)

        # Walk back to (6, 2) then sever supply line at (4, 2) -> (5, 2) and (6, 2) collapse & p1.can_paint becomes False
        match.apply_move("p1", "LEFT")
        self.assertEqual((p1.x, p1.y), (6, 2))
        match._destroy_ally_tile((4, 2))
        self.assertNotIn((5, 2), match.ally_tiles)
        self.assertNotIn((6, 2), match.ally_tiles)
        self.assertFalse(p1.can_paint)

        # Moving while can_paint is False does NOT paint new neutral tiles
        match.apply_move("p1", "DOWN")
        self.assertNotIn((6, 3), match.ally_tiles)

        # Returning to Ally POI zone re-enables can_paint
        p1.x, p1.y = 4, 2
        match.apply_move("p1", "LEFT")  # steps into (3, 2) inside Ally POI zone
        self.assertTrue(p1.can_paint)

        # Stalemate for neoplasm: Enemy pulses cannot overwrite Ally blue tiles
        for e_poi in [p for p in match.pois if p.owner == "ENEMY"]:
            zone = e_poi.zone_tiles()
            for zx, zy in zone:
                for dx, dy in protocol.DIRECTIONS.values():
                    nb = (zx + dx, zy + dy)
                    if 0 <= nb[0] < match.width and 0 <= nb[1] < match.height and nb not in zone:
                        match._add_ally_tile(nb)
        # Also surround the lone test enemy tile (7, 2) with Ally tiles
        for dx, dy in protocol.DIRECTIONS.values():
            match._add_ally_tile((7 + dx, 2 + dy))
        before_enemy = set(match.enemy_tiles)
        match.tick(now=match.start_time + 2.0)
        self.assertEqual(match.enemy_tiles, before_enemy)
        self.assertEqual(match.pulses, [])

    def test_laser_range_wall_block_priority_reload_enemy_cutoff_and_poi_floor(self) -> None:
        match = self._open_match(num_players=2)
        t0 = match.start_time
        p1, p2 = match.players[0], match.players[1]
        p1.x, p1.y = 10, 10
        p2.x, p2.y = 12, 10  # Teammate in line of fire -> no friendly fire!

        # Place Enemy unit (lvl 2) at (e_poi.x, 5) and Enemy tile chain attached to e_poi at (32, 2)
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        # e_poi is at (32, 2) with zone [31..33] x [1..3]; connect (32, 4) -> (32, 5) -> (33, 5) -> (34, 5)
        p1.x, p1.y = 28, 5
        p2.x, p2.y = 30, 5  # Teammate in line of fire -> no friendly fire!
        match._add_enemy_tile((32, 4))
        match._add_enemy_tile((32, 5))
        match._add_enemy_tile((33, 5))
        match._add_enemy_tile((34, 5))
        enemy = match._spawn_unit(team="ENEMY", x=32, y=5, level=2, role="ATTACKER", source="poi", speed=0.0)

        # Shot 1: passes through teammate p2 (no friendly fire!), hits Enemy unit FIRST (not tile), reduces lvl 2->1
        evts1 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.0)
        self.assertEqual(p2.hp, 100.0)
        self.assertEqual(enemy.level, 1)
        self.assertIn((32, 5), match.enemy_tiles)
        self.assertEqual(evts1[0]["kind"], "LASER_FIRED")
        self.assertEqual((evts1[0]["x1"], evts1[0]["y1"]), (32, 5))
        self.assertEqual(evts1[0]["hit"], "enemy_unit")

        # Reload cooldown (0.10s = 10 shots/sec) blocks immediate shot at +0.05s, allows shot at +0.12s
        self.assertAlmostEqual(p1.reload_cd, 0.10, places=3)
        self.assertEqual(match.apply_shoot("p1", "RIGHT", now=t0 + 1.05), [])

        # Shot 2 after 0.10s reload kills lvl-1 enemy unit
        match.tick(now=t0 + 1.12)
        match.pulses.clear()
        match.enemy_tiles.intersection_update({(32, 4), (32, 5), (33, 5), (34, 5)})
        evts2 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.12)
        self.assertEqual(evts2[0]["hit"], "enemy_unit")
        self.assertNotIn(enemy.uid, {u.uid for u in match.units})
        self.assertEqual(p1.kills, 1)

        # Shot 3 hits Enemy tile (32, 5) -> destroys (32, 5) AND cuts off (33, 5) & (34, 5)!
        match.tick(now=t0 + 1.25)
        match.pulses.clear()
        match.enemy_tiles.intersection_update({(32, 4), (32, 5), (33, 5), (34, 5)})
        evts3 = match.apply_shoot("p1", "RIGHT", now=t0 + 1.25)
        self.assertEqual(evts3[0]["hit"], "enemy_tile")
        self.assertNotIn((32, 5), match.enemy_tiles)
        self.assertNotIn((33, 5), match.enemy_tiles)
        self.assertNotIn((34, 5), match.enemy_tiles)
        self.assertIn((32, 4), match.enemy_tiles)  # Still connected to Enemy POI!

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
        p1.x, p1.y = e_poi.x - 3, e_poi.y
        e_poi.hp = 100.0
        for step in range(6):
            t_shot = t0 + 7.0 + step * 1.1
            match.tick(now=t_shot)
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

    def test_enemy_capturer_poi_damage_unique_level_scaling_and_ratio(self) -> None:
        for diff, expected_dmg, max_lvl in (
            (protocol.GD_DIFF_EASY, 40.0, 4),
            (protocol.GD_DIFF_MEDIUM, 50.0, 5),
            (protocol.GD_DIFF_HARD, 100.0, 6),
        ):
            with self.subTest(difficulty=diff):
                match = self._open_match(num_players=1, difficulty=diff)
                self.assertEqual(match.enemy_unit_level, 1)
                self.assertEqual(match.max_enemy_level, max_lvl)
                self.assertAlmostEqual(match.attacker_probability(), 0.20, places=5)

                # Enemy Capturer 1-hits Neutral POI on ALL difficulties
                neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
                cap1 = match._spawn_unit(
                    team="ENEMY",
                    x=neutral_poi.x,
                    y=neutral_poi.y,
                    level=1,
                    role="CAPTURER",
                    source="poi",
                )
                match._resolve_unit_interactions(cap1)
                self.assertEqual(neutral_poi.owner, "ENEMY")
                self.assertNotIn(cap1.uid, {u.uid for u in match.units})
                # Unique new POI captured -> enemy_unit_level += 1 and attacker_prob rises to 30%
                self.assertEqual(match.enemy_unit_level, 2)
                self.assertAlmostEqual(match.attacker_probability(), 0.30, places=5)

                # Re-capturing the SAME POI again does NOT double-increment level!
                neutral_poi.owner = "NEUTRAL"
                cap_repeat = match._spawn_unit(
                    team="ENEMY",
                    x=neutral_poi.x,
                    y=neutral_poi.y,
                    level=1,
                    role="CAPTURER",
                    source="poi",
                )
                match._resolve_unit_interactions(cap_repeat)
                self.assertEqual(match.enemy_unit_level, 2)

                # Enemy Capturer hitting Ally POI deals -40 / -50 / -100 HP and dies; at <=0 flips to NEUTRAL first!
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
                    # 1 additional Enemy unit on the NEUTRAL flag captures it to ENEMY
                    cap2_fin = match._spawn_unit(
                        team="ENEMY",
                        x=ally_poi.x,
                        y=ally_poi.y,
                        level=1,
                        role="CAPTURER",
                        source="poi",
                    )
                    match._resolve_unit_interactions(cap2_fin)
                    self.assertEqual(ally_poi.owner, "ENEMY")
                else:
                    self.assertEqual(ally_poi.owner, "ALLY")
                    self.assertEqual(ally_poi.hp, 100.0 - expected_dmg)

        # Verify attacker probability caps at 70% and drops back when Enemy loses POIs
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        for poi in match.pois:
            if poi.owner != "ENEMY":
                match._flip_poi_to_enemy(poi)
                if len([p for p in match.pois if p.owner == "ENEMY"]) >= 8:
                    break
        self.assertLessEqual(match.enemy_unit_level, 4)
        self.assertAlmostEqual(match.attacker_probability(), 0.70, places=5)
        for poi in match.pois:
            if poi.owner == "ENEMY":
                poi.owner = "ALLY"
        self.assertAlmostEqual(match.attacker_probability(), 0.20, places=5)

    def test_ally_ai_cleanse_limit_and_unit_collision(self) -> None:
        match = self._open_match(num_players=1)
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
        p1, p2 = match.players[0], match.players[1]
        self.assertEqual(p1.lives, 1)
        p1.x, p1.y = 12, 12
        p2.x, p2.y = 10, 12

        # Level-3 Enemy hits p1 -> deals 20 + 10*(3-1) = 40 damage & enemy dies
        e3 = match._spawn_unit(team="ENEMY", x=12, y=12, level=3, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e3)
        self.assertEqual(p1.hp, 60.0)
        self.assertNotIn(e3.uid, {u.uid for u in match.units})
        self.assertFalse(p1.knocked_out)

        # Level-5 Enemy hits p1 -> deals 60 damage -> p1 is knocked out (hp=0)
        e5 = match._spawn_unit(team="ENEMY", x=12, y=12, level=5, role="ATTACKER", source="poi")
        match._resolve_unit_interactions(e5)
        self.assertTrue(p1.knocked_out)
        self.assertEqual(p1.hp, 0.0)
        self.assertFalse(match.finished)

        # Teammate p2 walks onto p1 -> free rescue to 50 HP, costs 0 lives!
        match.apply_move("p2", "RIGHT")
        evts = match.apply_move("p2", "RIGHT")
        self.assertFalse(p1.knocked_out)
        self.assertEqual(p1.hp, 50.0)
        self.assertEqual(p1.lives, 1)
        self.assertEqual(p2.revives, 1)
        self.assertTrue(any(e["kind"] == "PLAYER_REVIVED" for e in evts))

        # Knock out p1 again and self-revive using 1 life -> 100 HP at nearest Ally POI
        p1.hp = 0.0
        p1.knocked_out = True
        rev_evts = match.apply_revive("p1")
        self.assertTrue(any(e["kind"] == "PLAYER_REVIVED" for e in rev_evts))
        self.assertFalse(p1.knocked_out)
        self.assertEqual(p1.hp, 100.0)
        self.assertEqual(p1.lives, 0)
        ally_centers = {(poi.x, poi.y) for poi in match.pois if poi.owner == "ALLY"}
        self.assertIn((p1.x, p1.y), ally_centers)

        # Knock out both players with 0 lives -> SQUAD_WIPED defeat!
        p2.lives = 0
        p1.hp = 0.0
        p1.knocked_out = True
        e_kill = match._spawn_unit(team="ENEMY", x=p2.x, y=p2.y, level=9, role="ATTACKER", source="poi")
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

        # Insufficient yellow coins (< 50) -> medkit rejected
        p1.yellow_coins = 49.0
        self.assertEqual(match.apply_use_medkit("p1", now=t0 + 1.5), [])

        # Grant 50 yellow coins, put wall between player and POI center, stay inside 5x5 Chebyshev radius 2
        p1.yellow_coins = 50.0
        p1.hp = 40.0
        p1.x, p1.y = ally_poi.x + 2, ally_poi.y
        match.walls[p1.y][p1.x] |= protocol.WALL_LEFT
        match.walls[p1.y][p1.x - 1] |= protocol.WALL_RIGHT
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
        p1.yellow_coins = 100.0
        p1.red_coins = 2
        self.assertEqual(match.apply_use_medkit("p1", now=t0 + 5.0), [])

        # Buy Ally Reinforcement: 20Y, 2.0s cooldown, spawns Lvl-1 Ally AI at nearest Ally POI, cap 10/POI
        p1.yellow_coins = 19.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=t0 + 5.0), [])
        p1.yellow_coins = 20.0
        buy_evts = match.apply_buy_ally_unit("p1", now=t0 + 5.0)
        self.assertEqual(len(buy_evts), 1)
        self.assertEqual(buy_evts[0]["kind"], "ALLY_BOUGHT")
        self.assertEqual(buy_evts[0]["poi_id"], ally_poi.id)
        self.assertEqual(p1.yellow_coins, 0.0)
        self.assertAlmostEqual(p1.ally_buy_cd, 2.0, places=2)
        self.assertEqual(match.get_state_payload()["players"][0]["ally_buy_cd"], 2.0)

        # Blocked by 2s cooldown even with enough yellow coins
        p1.yellow_coins = 50.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=t0 + 5.5), [])

        # After 2.0s cooldown expires, can buy again (up to 10 * num_ally_pois cap, bypassing 5/POI auto cap)
        match.tick(now=t0 + 7.2)
        ally_pois_count = sum(1 for p in match.pois if p.owner == "ALLY")
        while sum(1 for u in match.units if u.team == "ALLY") < 10 * ally_pois_count - 1:
            match._spawn_unit("ALLY", ally_poi.x, ally_poi.y, 1, "ALLY", "poi", speed=0.0)
        p1.yellow_coins = 100.0
        self.assertTrue(bool(match.apply_buy_ally_unit("p1", now=t0 + 7.2)))
        # Now at 10 * num_ally_pois -> next buy is blocked
        p1.ally_buy_cd = 0.0
        self.assertEqual(match.apply_buy_ally_unit("p1", now=t0 + 7.3), [])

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

        # After 30s, Ally and Enemy POIs spawn units respecting per-POI caps
        p1.x, p1.y = 0, 0
        match.tick(now=t0 + 30.1)
        ally_units = [u for u in match.units if u.team == "ALLY"]
        poi_enemies = [u for u in match.units if u.team == "ENEMY" and u.source == "poi"]
        self.assertGreaterEqual(len(ally_units), 1)
        self.assertGreaterEqual(len(poi_enemies), 1)

        # Stray infected-tile batch spawns Level-1-only units and respects separate cap 40
        match.enemy_unit_level = 5
        match._stray_spawn_timer = 0.05
        # Ensure infected tiles exist
        for i in range(10):
            match._add_enemy_tile((20 + i, 20))
        match.tick(now=t0 + 30.2)
        stray_enemies = [u for u in match.units if u.team == "ENEMY" and u.source == "stray"]
        self.assertGreaterEqual(len(stray_enemies), 3)
        self.assertTrue(all(u.level == 1 for u in stray_enemies))

        # Fill stray units up to 39, trigger another batch -> capped at exactly 40
        while len([u for u in match.units if u.team == "ENEMY" and u.source == "stray"]) < 39:
            match._spawn_unit("ENEMY", 20, 20, 1, "ATTACKER", "stray", speed=0.0)
        match._stray_spawn_timer = 0.01
        match.tick(now=t0 + 30.25)
        self.assertLessEqual(len([u for u in match.units if u.team == "ENEMY" and u.source == "stray"]), 40)

    def test_per_poi_neoplasm_pulses_travel_infect_and_fizzle_when_severed(self) -> None:
        for diff, expected_rate in (
            (protocol.GD_DIFF_EASY, 2.0),
            (protocol.GD_DIFF_MEDIUM, 2.0),
            (protocol.GD_DIFF_HARD, 3.0),
        ):
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=1, difficulty=diff)
                self.assertAlmostEqual(m._neoplasm_pulse_rate(), expected_rate, places=5)

        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        t0 = match.start_time
        # After 0.6s on EASY (2.0/s per Enemy POI), at least 1 active pulse is in-flight and exposed in STATE_UPDATE
        match.tick(now=t0 + 0.6)
        self.assertGreaterEqual(len(match.pulses), 1)
        state = match.get_state_payload()
        self.assertIn("pulses", state["gd"])
        self.assertGreaterEqual(len(state["gd"]["pulses"]), 1)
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
        # e_poi at (32, 17) [zone y=16..18]; trail T1=(32,19), T2=(32,20), T3=(32,21) -> target T4=(32,22)
        match.pulses.clear()
        match.enemy_tiles.clear()
        match._add_enemy_tile((32, 19))
        match._add_enemy_tile((32, 20))
        match._add_enemy_tile((32, 21))
        t4 = (32, 22)
        path = [(e_poi.x, e_poi.y), (32, 18), (32, 19), (32, 20), (32, 21), t4]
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
        # Destroy T2=(32,20) (which also collapses T3=(32,21), leaving T1=(32,19) connected!)
        match._destroy_enemy_tile((32, 20))
        self.assertNotIn((32, 20), match.enemy_tiles)
        self.assertNotIn((32, 21), match.enemy_tiles)
        # Advance pulse to reach index 3 -> (32,20) at t = pulse_start + 3 / speed_tps
        match.tick(now=pulse_start + 3.05 / speed_tps)
        self.assertIn((32, 20), match.enemy_tiles)
        self.assertNotIn(t4, match.enemy_tiles)
        self.assertNotIn(999, {pl.pid for pl in match.pulses})

    def test_pulse_range_caps_dot_events_and_sound_cues(self) -> None:
        # 1. Spread vicinity limit N//3 and max corridor steps N//2 (35x35 -> max_radius=11, max_steps=17)
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_HARD)
        e_poi = next(p for p in match.pois if p.owner == "ENEMY")
        max_radius = match.width // 3
        max_steps = match.width // 2
        # Build a long straight enemy tendril extending beyond max_radius and max_steps from e_poi (32, 2) leftward
        match.enemy_tiles.clear()
        match.pulses.clear()
        for x in range(e_poi.x - 2, 5, -1):
            match._add_enemy_tile((x, e_poi.y))
        for _ in range(30):
            if not match._launch_neoplasm_pulse(e_poi, match.start_time + 1.0):
                break
        self.assertGreater(len(match.pulses), 8, "Artificial 8-pulse cap must be removed")
        for pl in match.pulses:
            tx, ty = pl.target
            self.assertLessEqual(max(abs(tx - e_poi.x), abs(ty - e_poi.y)), max_radius)
            self.assertLessEqual(len(pl.path) - 1, max_steps)
            self.assertAlmostEqual(
                pl.duration,
                (len(pl.path) - 1) / protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_HARD],
                places=5,
            )

        # 2. Infected green tile DoT is doubled to 20.0 HP/s
        p1 = match.players[0]
        p1.x, p1.y = 15, 15
        p1.hp = 100.0
        match.units.clear()
        match._add_enemy_tile((15, 15))
        match.tick(now=match.start_time + 1.0)
        p1.hp = 100.0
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

    def test_ally_ai_targets_and_instantly_captures_neutral_poi_and_capture_spawns_unit(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        match.players[0].x, match.players[0].y = 0, 0
        match.units.clear()
        match.enemy_tiles.clear()
        # Verify _ff_ally_targets includes Neutral POI center flag
        neutral_poi = next(p for p in match.pois if p.owner == "NEUTRAL")
        match._ff_dirty = True
        match._refresh_flow_fields(1.0)
        self.assertIsNotNone(match._ff_ally_targets)
        self.assertEqual(match._ff_ally_targets[neutral_poi.y * match.width + neutral_poi.x], 0)

        # Ally AI stepping on Neutral POI center flag: emits ALLY_HIT_POI, flips to ALLY, dies, AND spawns 1 Ally unit!
        evts: list[dict] = []
        ally = match._spawn_unit("ALLY", neutral_poi.x, neutral_poi.y, 1, "ALLY", "poi", speed=0.0)
        match._resolve_unit_interactions(ally, evts)
        self.assertEqual(neutral_poi.owner, "ALLY")
        self.assertEqual(neutral_poi.hp, 100.0)
        self.assertEqual(neutral_poi.spawn_timer, 0.0)
        self.assertNotIn(ally.uid, {u.uid for u in match.units})
        self.assertTrue(any(e["kind"] == "ALLY_HIT_POI" and e["poi_id"] == neutral_poi.id for e in evts))
        self.assertTrue(any(e["kind"] == "POI_CAPTURED" and e["poi_id"] == neutral_poi.id and e["owner"] == "ALLY" for e in evts))
        # Instant spawn created 1 fresh Ally unit at neutral_poi center
        spawned_allies = [u for u in match.units if u.team == "ALLY" and (u.x, u.y) == (neutral_poi.x, neutral_poi.y)]
        self.assertEqual(len(spawned_allies), 1)

        # Enemy capture also instantly spawns 1 Enemy unit at captured POI center when under cap
        match.units.clear()
        ally_poi = next(p for p in match.pois if p.owner == "ALLY" and p.id != neutral_poi.id)
        match._flip_poi_to_enemy(ally_poi, [])
        self.assertEqual(ally_poi.spawn_timer, 0.0)
        spawned_enemies = [u for u in match.units if u.team == "ENEMY" and (u.x, u.y) == (ally_poi.x, ally_poi.y)]
        self.assertEqual(len(spawned_enemies), 1)

        # Cap enforcement: when Ally units are already at 5 * ally_poi_count, capturing a POI does NOT exceed cap
        match.units.clear()
        next_neutral = next(p for p in match.pois if p.owner == "NEUTRAL")
        future_ally_pois = sum(1 for p in match.pois if p.owner == "ALLY") + 1
        for _ in range(5 * future_ally_pois):
            match._spawn_unit("ALLY", 0, 0, 1, "ALLY", "poi", speed=0.0)
        before_cnt = sum(1 for u in match.units if u.team == "ALLY")
        match._flip_poi_to_ally(next_neutral, [], [])
        self.assertEqual(sum(1 for u in match.units if u.team == "ALLY"), before_cnt)

    def test_mandatory_neutral_transition_prunes_tiles_clears_pulses_and_spawns_only_on_capture(self) -> None:
        # 1. Player draining Enemy POI -> NEUTRAL prunes enemy tiles & pulses, spawns 0 defenders; 5s later -> ALLY spawns 1
        m_e = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_EASY)
        t0 = m_e.start_time
        e_poi = next(p for p in m_e.pois if p.owner == "ENEMY")
        p1 = m_e.players[0]
        m_e.units.clear()
        m_e.enemy_tiles.clear()
        m_e.pulses.clear()
        # Attach enemy tile & active pulse to e_poi
        m_e._add_enemy_tile((e_poi.x - 2, e_poi.y))
        m_e.pulses.append(
            gd.NeoplasmPulse(
                pid=77,
                poi_id=e_poi.id,
                path=[(e_poi.x, e_poi.y), (e_poi.x - 1, e_poi.y), (e_poi.x - 2, e_poi.y)],
                flat_path=[e_poi.x, e_poi.y, e_poi.x - 1, e_poi.y, e_poi.x - 2, e_poi.y],
                target=(e_poi.x - 2, e_poi.y),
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
        self.assertNotIn((e_poi.x - 2, e_poi.y), m_e.enemy_tiles)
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
        # Keep standing 5.0s -> NEUTRAL -> ALLY spawns 1 Ally defender at e_poi
        m_e.tick(now=t0 + 6.00)  # 4.95s -> 99% neutral
        self.assertEqual(e_poi.owner, "NEUTRAL")
        m_e.units.clear()
        evts_a = m_e.tick(now=t0 + 6.10)  # +0.10s -> 100% ALLY!
        self.assertEqual(e_poi.owner, "ALLY")
        self.assertTrue(any(e["kind"] == "POI_CAPTURED" and e["owner"] == "ALLY" and e["poi_id"] == e_poi.id for e in evts_a))
        self.assertEqual(len([u for u in m_e.units if u.team == "ALLY" and (u.x, u.y) == (e_poi.x, e_poi.y)]), 1)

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
                ally_poi = next(p for p in m.pois if p.owner == "ALLY")
                # Attach an Ally tile exclusively to ally_poi (e.g. (2, 2) -> (4, 2))
                test_tile = (ally_poi.x + 2, ally_poi.y)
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

                # 1 additional Enemy hit captures NEUTRAL -> ENEMY and spawns 1 Enemy defender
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
                self.assertEqual(len([u for u in m.units if u.team == "ENEMY" and (u.x, u.y) == (ally_poi.x, ally_poi.y)]), 1)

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

    def test_immediate_staggered_first_wave_and_difficulty_speed_buffs(self) -> None:
        # Starting POIs spawn first wave within 0.5..5.0s after GO (no 30s wait!)
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        t0 = match.start_time
        self.assertEqual(len(match.units), 0)
        match.tick(now=t0 + 5.0)
        self.assertGreaterEqual(sum(1 for u in match.units if u.team == "ALLY"), 3)
        self.assertGreaterEqual(sum(1 for u in match.units if u.team == "ENEMY"), 2)

        # Speed multipliers: 1.5x Easy/Medium, 3.0x Hard for ALL AI units
        for diff, ally_spd, min_e, max_e in (
            (protocol.GD_DIFF_EASY, 1.125, 0.375, 2.25),
            (protocol.GD_DIFF_MEDIUM, 1.125, 0.375, 2.25),
            (protocol.GD_DIFF_HARD, 2.25, 0.75, 4.50),
        ):
            with self.subTest(difficulty=diff):
                m = self._open_match(num_players=1, difficulty=diff)
                a = m._spawn_unit("ALLY", 5, 5, 1, "ALLY", "poi")
                self.assertAlmostEqual(a.speed, ally_spd, places=5)
                for _ in range(10):
                    e = m._spawn_unit("ENEMY", 25, 25, 1, "ATTACKER", "poi")
                    self.assertTrue(min_e - 1e-6 <= e.speed <= max_e + 1e-6)

    def test_multi_poi_shared_supply_line_survives_single_poi_loss(self) -> None:
        match = self._open_match(num_players=1, difficulty=protocol.GD_DIFF_MEDIUM)
        # Bridge Ally POI 1 (2, 2) [zone y=1..3] and Ally POI 2 (2, 17) [zone y=16..18] via column x=2, y=4..15
        ally_chain = [(2, y) for y in range(4, 16)]
        for pos in ally_chain:
            match._add_ally_tile(pos)

        # Lose Ally POI 1 -> chain MUST survive because Ally POI 2 still feeds it!
        match._flip_poi_to_enemy(match.pois[1])
        for pos in ally_chain:
            self.assertIn(pos, match.ally_tiles)

        # Lose Ally POI 2 as well -> now disconnected from ALL Ally POIs -> entire chain collapses!
        match._flip_poi_to_enemy(match.pois[2])
        for pos in ally_chain:
            self.assertNotIn(pos, match.ally_tiles)

        # Same for Enemy chain bridging Enemy POI 4 (32, 2) and Enemy POI 6 (32, 32) via x=32, y=4..30
        # Ensure POI 5 (32, 17) is also Enemy or route around POI 5 at x=30
        match.pois[5].owner = "NEUTRAL"
        enemy_chain = [(31, 4)] + [(30, y) for y in range(4, 31)] + [(31, 30)]
        for pos in enemy_chain:
            match._add_enemy_tile(pos)

        # Reclaim Enemy POI 4 -> chain survives via Enemy POI 6!
        match._flip_poi_to_ally(match.pois[4], [])
        for pos in enemy_chain:
            self.assertIn(pos, match.enemy_tiles)

        # Reclaim Enemy POI 6 -> now disconnected from ALL Enemy POIs -> chain collapses!
        match._flip_poi_to_ally(match.pois[6], [])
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


class GroundDefensePerformanceBenchmarkTests(unittest.TestCase):
    def test_ground_defense_120_unit_tick_performance_and_packet_size(self) -> None:
        match = gd.GroundDefenseMatch(
            _gd_settings(40, protocol.GD_DIFF_HARD, protocol.DENSITY_SPARSE, 5),
            _make_players(4),
            seed=2026,
            countdown_sec=0.0,
        )
        # Populate 80 Enemy units + 40 Ally units (120 active AI units) and realistic infected frontier
        enemy_pois = [p for p in match.pois if p.owner == "ENEMY"]
        ally_pois = [p for p in match.pois if p.owner == "ALLY"]
        for i in range(80):
            ep = enemy_pois[i % len(enemy_pois)]
            match._spawn_unit(
                team="ENEMY",
                x=ep.x,
                y=ep.y,
                level=1 + (i % 4),
                role="ATTACKER" if i % 2 == 0 else "CAPTURER",
                source="poi" if i < 40 else "stray",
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
            # Units must never leak Attacker vs Capturer role string on wire
            for u_arr in payload["gd"]["units"]:
                self.assertEqual(len(u_arr), 8)
                self.assertIn(u_arr[1], (0, 1))
            pkt_bytes = len(protocol.encode_packet(payload).encode("utf-8"))
            if pkt_bytes > max_packet_bytes:
                max_packet_bytes = pkt_bytes

        avg_ms = sum(tick_durations_ms) / len(tick_durations_ms)
        self.assertLess(avg_ms, 25.0, f"Average tick too slow: {avg_ms:.2f} ms")
        self.assertLess(max_packet_bytes, 16_384, f"STATE_UPDATE too large: {max_packet_bytes} bytes")


if __name__ == "__main__":
    unittest.main()
