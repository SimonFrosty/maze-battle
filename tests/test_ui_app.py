"""Headless pygame UI regression tests for Maze Battle (SDL_VIDEODRIVER=dummy)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import protocol
import settings_store
import ui_app


class HeadlessUIAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_settings_dir = tempfile.TemporaryDirectory()
        self._settings_file = Path(self._tmp_settings_dir.name) / "settings.json"
        self.app = ui_app.MazeBattleApp(settings_path=self._settings_file)

    def tearDown(self) -> None:
        self.app.shutdown()
        self._tmp_settings_dir.cleanup()

    def test_developer_key_sequence_unlocks_session_dev_mode(self) -> None:
        self.assertFalse(self.app.dev_mode)
        self.app.focused_id = None  # unfocused outside text input
        for ch in "randomDEVELOPER":
            self.app._feed_secret_char(ch)
        self.assertTrue(self.app.dev_mode)

    def test_lobby_and_all_four_screens_render_without_hud_overlap_or_errors(self) -> None:
        # 1. Title screen render
        self.app.render_frame(1.0)
        self.assertEqual(self.app.screen, "TITLE")

        # 2. Lobby screen with dev_mode + 4 players
        self.app.dev_mode = True
        self.app.is_host = True
        self.app.local_player_id = "p1"
        players = [
            {"player_id": f"p{i+1}", "username": f"PlayerLong{i+1}", "slot": i, "is_host": i == 0}
            for i in range(4)
        ]
        settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_TILES,
                "grid_size": 100,
                "density_mode": protocol.DENSITY_CUSTOM,
                "custom_density": 80,
                "duration_sec": 180,
                "respawn_fruits": True,
                "respawn_interval_sec": 15,
                "fruits_per_wave": 3,
            },
            dev_mode=True,
        )
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-calm-fox-moon-ABCDEF1234567890",
                "local_room_code": "MBL-127.0.0.1:8765-ABCDEF1234567890",
                "tunnel_active": True,
                "players": players,
                "settings": settings,
                "dev_mode": True,
            }
        )
        self.app.render_frame(2.0)
        self.assertEqual(self.app.screen, "LOBBY")

        # 3. 100x100 Tiles Coloring in-game render + fruit bump animations + 4-player HUD non-overlap
        walls_100 = [[0] * 100 for _ in range(100)]
        walls_100[1][1] = 1
        game_players = [
            {"player_id": f"p{i+1}", "username": f"PlayerLong{i+1}", "slot": i, "x": i * 2, "y": 0, "score": 25 * (i + 1), "escaped": False, "escape_ms": None}
            for i in range(4)
        ]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 100,
                "walls": walls_100,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 180,
                "initial_painted": [[0, 0, 0], [2, 0, 1], [4, 0, 2], [6, 0, 3]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 175.0,
                    "elapsed_ms": 5000,
                    "players": game_players,
                    "fruits": [{"id": 1, "x": 10, "y": 10}],
                    "waves_left": 5,
                    "unpainted_left": 9990,
                    "finished": False,
                    "finish_reason": "",
                    "events": [],
                },
            },
            now=3.0,
        )
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 174.0,
                "elapsed_ms": 6000,
                "players": game_players,
                "fruits": [{"id": 2, "x": 15, "y": 15}],
                "waves_left": 4,
                "unpainted_left": 9989,
                "events": [
                    {"kind": "TILE_PAINTED", "x": 1, "y": 0, "slot": 0},
                    {"kind": "FRUIT_COLLECTED", "x": 10, "y": 10, "slot": 0, "points": 5, "fruit_id": 1},
                    {"kind": "FRUIT_SPAWNED", "x": 15, "y": 15, "fruit_id": 2},
                ],
            },
            now=3.1,
        )
        self.app.render_frame(3.15)
        self.assertEqual(self.app.screen, "GAME")
        # Verify incremental painted cache surface exists and right-hand leaderboard does not overlap board or HUD
        self.assertIsNotNone(getattr(self.app, "_painted_cache_surf", None))
        bx, by, board_px = self.app._last_board_rect
        lb_rect = getattr(self.app, "_last_leaderboard_rect", None)
        self.assertIsNotNone(lb_rect)
        self.assertGreaterEqual(lb_rect.left, bx + board_px)
        self.assertGreater(lb_rect.top, 54)

        # 4. Escape Master spectator HUD ("ESCAPED" + "Waiting for other players") & Leaderboard
        esc_players = [
            {"player_id": "p1", "username": "Alice", "slot": 0, "x": 19, "y": 19, "score": 0, "escaped": True, "escape_ms": 12340},
            {"player_id": "p2", "username": "Bob", "slot": 1, "x": 5, "y": 5, "score": 0, "escaped": False, "escape_ms": None},
        ]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_ESCAPE,
                "grid_size": 20,
                "walls": [[0] * 20 for _ in range(20)],
                "start_tile": [0, 0],
                "exit_tile": [19, 19],
                "duration_sec": 120,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 107.6,
                    "elapsed_ms": 12340,
                    "players": esc_players,
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                },
            },
            now=4.0,
        )
        self.app.render_frame(4.1)

        # 5. Game Over Leaderboard
        self.app.game_over_data = {
            "type": "GAME_OVER",
            "gamemode": protocol.MODE_ESCAPE,
            "reason": "ALL_ESCAPED",
            "leaderboard": [
                {"rank": 1, "player_id": "p1", "username": "Alice", "slot": 0, "score": 0, "escaped": True, "escape_ms": 12340},
                {"rank": 2, "player_id": "p2", "username": "Bob", "slot": 1, "score": 0, "escaped": False, "escape_ms": None},
            ],
        }
        self.app.screen = "LEADERBOARD"
        self.app.render_frame(5.0)

    def test_app_ico_loads_cleanly_in_pygame(self) -> None:
        from pathlib import Path
        import pygame

        ico_path = Path(ui_app.__file__).resolve().parent / "app.ico"
        surf = pygame.image.load(str(ico_path))
        self.assertGreaterEqual(surf.get_width(), 16)

    def test_tap_only_movement_and_double_tap_esc_and_safe_local_player_lookup(self) -> None:
        import pygame

        moves_sent: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                moves_sent.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.screen = "GAME"
        self.app.gamemode = protocol.MODE_ESCAPE
        self.app.local_player_id = "p2"
        # p1 already escaped, p2 missing transiently -> must NOT fall back to p1 or block p2 moves
        self.app.game_players = [
            {"player_id": "p1", "username": "Host", "slot": 0, "x": 5, "y": 5, "score": 0, "escaped": True, "escape_ms": 1000}
        ]
        self.assertIsNone(self.app._local_game_player())

        # Single tap sends 1 move; key repeat is strictly disabled for tap-only movement
        self.assertEqual(pygame.key.get_repeat(), (0, 0))
        kd_right = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d")
        self.app._handle_keydown(kd_right, now=10.0)
        self.assertEqual(moves_sent, ["RIGHT"])

        # Single ESC in GAME warns instead of immediately killing the room; second ESC within 1.5s leaves
        esc_evt = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="\x1b")
        self.app._handle_keydown(esc_evt, now=12.0)
        self.assertEqual(self.app.screen, "GAME")
        self.app._handle_keydown(esc_evt, now=12.8)
        self.assertEqual(self.app.screen, "TITLE")

    def test_edge_wall_surface_renders_on_tile_borders(self) -> None:
        walls = [[0] * 4 for _ in range(4)]
        # Put a vertical wall between (0, 0) and (1, 0) at x = 25px on a 100px 4x4 board
        walls[0][0] |= protocol.WALL_RIGHT
        walls[0][1] |= protocol.WALL_LEFT
        surf = ui_app.build_wall_surface(walls, 4, 100)
        # Pixel right on the shared border x=25, y=12 must be WALL_WHITE, while cell centers (12, 12) and (37, 12) stay transparent black
        self.assertEqual(surf.get_at((25, 12))[:3], ui_app.WALL_WHITE)
        self.assertEqual(surf.get_at((12, 12))[:3], (0, 0, 0))
        self.assertEqual(surf.get_at((37, 12))[:3], (0, 0, 0))

    def test_client_only_move_wall_bump_button_fruit_and_win_sfx_triggers(self) -> None:
        import pygame
        import sound_fx

        bank = sound_fx.SoundBank()
        for cue in ("move", "move_fail", "button", "fruit", "wave_spawn", "game_start", "escaped", "win", "game_over", "dev_unlock"):
            self.assertIn(cue, bank.sounds)

        played: list[str] = []
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]

        # 1. Clicking an enabled button plays erase1 ("button")
        self.app.render_frame(1.0)
        host_btn = next(c for c in self.app.controls if c.cid == "btn_host")
        self.app.username_input = ""  # empty username keeps _start_host_flow local without spawning threads
        self.app._handle_mouse_click(host_btn.rect.center)
        self.assertIn("button", played)
        played.clear()

        # 2. Local move across open border plays "move" (harddrop.wav); move into wall plays "move_fail" (movefail.wav)
        class StubClient:
            def send_move(self, direction: str) -> None:
                pass

            def close(self) -> None:
                pass

        walls = [[0] * 4 for _ in range(4)]
        walls[0][0] |= protocol.WALL_DOWN
        walls[1][0] |= protocol.WALL_UP
        self.app.client = StubClient()
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 4,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [[0, 0, 0], [3, 3, 1]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None},
                        {"player_id": "p2", "username": "Bob", "slot": 1, "x": 3, "y": 3, "score": 1, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [{"id": 1, "x": 1, "y": 0}],
                    "waves_left": 0,
                    "unpainted_left": 14,
                    "events": [],
                },
            },
            now=2.0,
        )
        self.assertIn("game_start", played)
        played.clear()

        # Blocked by WALL_DOWN at (0,0) -> "move_fail", and outer UP border at (0,0) -> "move_fail"
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=2.1)
        self.assertEqual(played, ["move_fail"])
        played.clear()

        # Open RIGHT border from (0,0) -> (1,0) -> "move" (harddrop.wav)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=2.2)
        self.assertEqual(played, ["move"])
        played.clear()

        # 3. Opponent Bob moving does NOT play "move" or "move_fail" on Alice's client; fruit pickup plays "fruit"
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 119.0,
                "elapsed_ms": 1000,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 0, "score": 12, "escaped": False, "escape_ms": None},
                    {"player_id": "p2", "username": "Bob", "slot": 1, "x": 2, "y": 3, "score": 2, "escaped": False, "escape_ms": None},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 12,
                "events": [
                    {"kind": "TILE_PAINTED", "x": 2, "y": 3, "slot": 1},
                    {"kind": "FRUIT_COLLECTED", "x": 1, "y": 0, "slot": 0, "points": 10, "fruit_id": 1},
                ],
            },
            now=2.3,
        )
        self.assertNotIn("move", played)
        self.assertNotIn("move_fail", played)
        self.assertIn("fruit", played)

    def test_bundled_8bit_fonts_window_size_and_countdown_sfx(self) -> None:
        import sound_fx

        self.assertEqual((self.app.win_w, self.app.win_h), (1120, 820))
        self.assertTrue(getattr(self.app.fonts, "uses_bundled_fonts", False))
        ui_font = self.app.fonts.get(16, bold=False)
        bold_font = self.app.fonts.get(16, bold=True)
        display_font = self.app.fonts.get(28, display=True)
        self.assertGreater(ui_font.get_height(), 0)
        self.assertGreater(bold_font.get_height(), 0)
        self.assertGreater(display_font.get_height(), 0)

        bank = sound_fx.SoundBank()
        self.assertIn("countdown_tick", bank.sounds)
        self.assertIn("countdown_go", bank.sounds)

    def test_all_nine_shapes_team_color_fill_and_standing_tile_highlight(self) -> None:
        import pygame

        # Verify all 9 shapes render cleanly with team-color fill and white outline
        canvas = pygame.Surface((480, 120))
        for idx, meta in enumerate(protocol.PLAYER_SLOTS):
            cx = 26 + idx * 50
            cy = 60
            canvas.fill((0, 0, 0))
            ui_app.draw_player_shape(
                canvas,
                meta["shape"],
                meta["rgb"],
                cx,
                cy,
                16,
                outline_rgb=ui_app.BORDER_BRIGHT,
                outline_width=2,
            )
            center_rgb = canvas.get_at((cx, cy))[:3]
            self.assertEqual(center_rgb, meta["rgb"], f"Shape {meta['shape']} center should be filled with team color")

        # In-game Tiles Coloring: non-local Yellow Triangle (slot 1) must have yellow interior fill,
        # and standing on a painted tile must brighten that tile compared to an unoccupied painted trail tile.
        self.app.local_player_id = "p1"
        walls = [[0] * 5 for _ in range(5)]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 5,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [
                    [0, 0, 0],  # Cyan standing here (p1)
                    [1, 0, 0],  # Cyan unoccupied trail
                    [3, 3, 1],  # Yellow standing here (p2, non-local)
                    [4, 3, 1],  # Yellow unoccupied trail
                ],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 2, "escaped": False, "escape_ms": None},
                        {"player_id": "p2", "username": "Bob", "slot": 1, "x": 3, "y": 3, "score": 2, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 21,
                    "events": [],
                },
            },
            now=10.0,
        )
        self.app.render_frame(10.1)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 5) for i in range(6)]

        # Check slot 1 Yellow Triangle (non-local) interior center pixel is Yellow, NOT white
        p2_cx = bx + (edges[3] + edges[4]) // 2
        p2_cy = by + (edges[3] + edges[4]) // 2 + 4
        yellow_rgb = protocol.PLAYER_SLOTS[1]["rgb"]
        self.assertEqual(self.app.surface.get_at((p2_cx, p2_cy))[:3], yellow_rgb)

        # Check standing tile corner vs unoccupied painted trail tile corner (slot 0 Cyan)
        standing_px = self.app.surface.get_at((bx + edges[0] + 6, by + edges[0] + 6))[:3]
        trail_px = self.app.surface.get_at((bx + edges[1] + 6, by + edges[0] + 6))[:3]
        self.assertGreater(sum(standing_px), sum(trail_px))

    def test_three_second_countdown_blocks_moves_and_renders_you_callout(self) -> None:
        import pygame

        moves_sent: list[str] = []
        played: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                moves_sent.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 5,
                "walls": [[0] * 5 for _ in range(5)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 3.0,
                "initial_painted": [[0, 0, 0]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None},
                        {"player_id": "p2", "username": "Bob", "slot": 1, "x": 4, "y": 4, "score": 1, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 23,
                    "events": [],
                },
            },
            now=10.0,
        )
        played.clear()

        # During countdown (10.5 < 13.0): movement is ignored silently without move_fail
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.5)
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_d))
        self.assertEqual(moves_sent, [])
        self.assertNotIn("move_fail", played)
        self.assertNotIn("move", played)

        # Render across 3, 2, 1, GO!, and YOU fade-out window
        self.app.render_frame(10.1)  # 3
        self.app.render_frame(11.1)  # 2
        self.app.render_frame(12.1)  # 1
        self.app.render_frame(13.05)  # GO!
        self.app.render_frame(13.8)  # YOU fade-out
        self.assertEqual(played.count("countdown_tick"), 3)
        self.assertEqual(played.count("countdown_go"), 1)

        # After countdown ends, movement works again
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=13.2)
        self.assertEqual(moves_sent, ["RIGHT"])

    def test_nine_player_lobby_hud_and_leaderboard_render_cleanly(self) -> None:
        self.app.is_host = True
        self.app.local_player_id = "p1"
        nine_lobby = [
            {"player_id": f"p{i+1}", "username": f"Runner{i+1}", "slot": i, "is_host": i == 0}
            for i in range(9)
        ]

        # In TILES_COLORING with 9 players (>6 max), Start button must be disabled
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-nine-room-ABCDEF1234567890",
                "local_room_code": "MBL-127.0.0.1:8765-ABCDEF1234567890",
                "tunnel_active": True,
                "players": nine_lobby,
                "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES}),
                "dev_mode": False,
            }
        )
        self.app.render_frame(1.0)
        start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
        self.assertFalse(start_btn.enabled)

        # In ESCAPE_MASTER with 9 players (<=9 max), Start button must be enabled
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-nine-room-ABCDEF1234567890",
                "players": nine_lobby,
                "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_ESCAPE}),
                "dev_mode": False,
            }
        )
        self.app.render_frame(1.5)
        start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
        self.assertTrue(start_btn.enabled)

        # 9-player in-game HUD
        nine_game = [
            {"player_id": f"p{i+1}", "username": f"Runner{i+1}", "slot": i, "x": i, "y": 0, "score": i * 3, "escaped": i == 0, "escape_ms": 5000 if i == 0 else None}
            for i in range(9)
        ]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_ESCAPE,
                "grid_size": 20,
                "walls": [[0] * 20 for _ in range(20)],
                "start_tile": [0, 0],
                "exit_tile": [19, 19],
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 100.0,
                    "elapsed_ms": 20000,
                    "players": nine_game,
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                },
            },
            now=2.0,
        )
        self.app.render_frame(2.1)

        # 9-player Leaderboard
        self.app.game_over_data = {
            "type": "GAME_OVER",
            "gamemode": protocol.MODE_ESCAPE,
            "reason": "TIME_UP",
            "leaderboard": [
                {"rank": i + 1, "player_id": f"p{i+1}", "username": f"Runner{i+1}", "slot": i, "score": 0, "escaped": i < 4, "escape_ms": 5000 + i * 1000 if i < 4 else None}
                for i in range(9)
            ],
        }
        self.app.screen = "LEADERBOARD"
        self.app.render_frame(3.0)
        self.assertEqual(self.app.screen, "LEADERBOARD")

    def test_host_clicking_tiles_coloring_with_7_players_does_not_desync_local_lobby_settings(self) -> None:
        sent_updates: list[dict] = []

        class StubHostClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_updates.append(settings)

            def close(self) -> None:
                pass

        self.app.client = StubHostClient()
        self.app.is_host = True
        self.app.local_player_id = "p1"
        seven_players = [
            {"player_id": f"p{i+1}", "username": f"P{i+1}", "slot": i, "is_host": i == 0}
            for i in range(7)
        ]
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-seven-room-ABCDEF1234567890",
                "players": seven_players,
                "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_ESCAPE}),
                "dev_mode": False,
            }
        )
        self.app._update_setting(gamemode=protocol.MODE_TILES)
        self.assertEqual(self.app.lobby_settings["gamemode"], protocol.MODE_ESCAPE)
        self.assertEqual(sent_updates, [])

    def test_prediction_expires_dropped_step_under_continuous_taps_and_dev_unlock_guards_non_lobby(self) -> None:
        import pygame

        sent_settings: list[dict] = []
        sent_moves: list[str] = []
        played: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                sent_moves.append(direction)

            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_settings.append(settings)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]

        # 1. Unlocking DEVELOPER on LEADERBOARD must NOT send UPDATE_SETTINGS (Audit #5)
        self.app.screen = "LEADERBOARD"
        self.app._unlock_developer_mode()
        self.assertEqual(sent_settings, [])

        # 2. Match with countdown_sec > 0 must NOT play "game_start" on top of "countdown_tick" (Audit #14)
        # Grid: row 0 is open horizontally, (0, 0) has WALL_DOWN, (1, 0) is open DOWN
        walls = [[0] * 5 for _ in range(5)]
        walls[0][0] |= protocol.WALL_DOWN
        walls[1][0] |= protocol.WALL_UP
        played.clear()
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 5,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 3.0,
                "initial_painted": [[0, 0, 0]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "countdown_sec": 3.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 24,
                    "events": [],
                },
            },
            now=1.0,
        )
        self.assertNotIn("game_start", played)

        # 3. Client-owned movement stays rock-steady with ZERO snap-back under high-RTT / stale STATE_UPDATE
        self.app._countdown_end_at = 0.0
        # Pressing DOWN at (0, 0) into WALL_DOWN plays "move_fail" without changing _local_owned_pos
        played.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=4.95)
        self.assertEqual(played, ["move_fail"])
        self.assertEqual(self.app._local_owned_pos, (0, 0))

        # Four RIGHT taps advance _local_owned_pos to (4, 0); stale server STATE_UPDATE at (0,0) does NOT snap back
        for tap_t in (5.00, 5.15, 5.28, 5.40):
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=tap_t)
        self.assertEqual(len(self.app._unacked_steps), 4)
        self.assertEqual(self.app._local_owned_pos, (4, 0))
        self.assertEqual(self.app._predicted_local_pos(self.app._local_game_player(), 5.41), (4, 0))
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 115.0,
                "countdown_sec": 0.0,
                "elapsed_ms": 5000,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None, "last_move_seq": 0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 24,
                "events": [],
            },
            now=6.95,
        )
        self.assertEqual(self.app._local_owned_pos, (4, 0))
        self.assertEqual(self.app._predicted_local_pos(self.app._local_game_player(), 6.96), (4, 0))
        played.clear()
        # Pressing RIGHT at x=4 outer boundary plays "move_fail" without changing _local_owned_pos
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=6.96)
        self.assertEqual(played, ["move_fail"])
        self.assertEqual(self.app._local_owned_pos, (4, 0))

    def test_dim_tile_opacity_reduced_and_bright_standing_tile_pops(self) -> None:
        self.assertAlmostEqual(ui_app.DIM_TILE_WEIGHT, 0.42, places=3)
        for slot_meta in protocol.PLAYER_SLOTS:
            slot = slot_meta["slot"]
            expected_dim = ui_app.dim_tile_rgb(slot_meta["rgb"], weight=0.42)
            self.assertEqual(ui_app.DIM_SLOT_COLORS[slot], expected_dim)
            bright = ui_app.BRIGHT_SLOT_COLORS[slot]
            self.assertGreater(sum(bright), sum(expected_dim) + 150)

    def test_host_abort_game_button_visible_only_for_host_non_overlapping_and_triggers_abort(self) -> None:
        import pygame

        aborted: list[bool] = []
        played: list[str] = []

        class StubClient:
            def send_abort_game(self) -> None:
                aborted.append(True)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app.is_host = True
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 20,
                "walls": [[0] * 20 for _ in range(20)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [[0, 0, 0]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 115.0,
                    "elapsed_ms": 5000,
                    "players": [
                        {"player_id": "p1", "username": "Host", "slot": 0, "x": 0, "y": 0, "score": 10, "escaped": False, "escape_ms": None},
                        {"player_id": "p2", "username": "Guest", "slot": 1, "x": 19, "y": 19, "score": 8, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 398,
                    "events": [],
                },
            },
            now=1.0,
        )

        # Check layout at both default 1120x820 and minimum 840x640
        for w, h in ((1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app.render_frame(1.1)
            abort_btn = next((c for c in self.app.controls if c.cid == "btn_abort_game"), None)
            self.assertIsNotNone(abort_btn, f"Host must see btn_abort_game at {w}x{h}")
            assert abort_btn is not None
            self.assertTrue(abort_btn.enabled)
            self.assertLessEqual(abort_btn.rect.left, 24)
            self.assertGreaterEqual(abort_btn.rect.bottom, h - 20)
            bx, by, board_px = self.app._last_board_rect
            board_rect = pygame.Rect(bx, by, board_px, board_px)
            self.assertFalse(abort_btn.rect.colliderect(board_rect), f"Abort button overlaps maze board at {w}x{h}")
            self.assertFalse(abort_btn.rect.colliderect(self.app._last_leaderboard_rect), f"Abort button overlaps leaderboard at {w}x{h}")

        # Clicking abort button invokes client.send_abort_game() and plays "button" SFX
        played.clear()
        abort_btn = next(c for c in self.app.controls if c.cid == "btn_abort_game")
        self.app._handle_mouse_click(abort_btn.rect.center)
        self.assertEqual(aborted, [True])
        self.assertIn("button", played)

        # Guest must NOT see btn_abort_game
        self.app.is_host = False
        self.app.render_frame(1.2)
        self.assertIsNone(next((c for c in self.app.controls if c.cid == "btn_abort_game"), None))

    def test_osu_right_hand_leaderboard_ranks_medals_and_smooth_animations(self) -> None:
        import pygame

        # 1. Ordinals and medal colors (1st Gold, 2nd Silver, 3rd Bronze, 4th+ White)
        self.assertEqual([ui_app.format_ordinal(i) for i in range(1, 10)], ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th"])
        self.assertEqual(ui_app.medal_color_for_rank(1), (250, 204, 21))
        self.assertEqual(ui_app.medal_color_for_rank(2), (192, 202, 216))
        self.assertEqual(ui_app.medal_color_for_rank(3), (234, 136, 58))
        self.assertEqual(ui_app.medal_color_for_rank(4), ui_app.TEXT_PRIMARY)
        self.assertEqual(ui_app.medal_color_for_rank(9), ui_app.TEXT_PRIMARY)

        # 2. Competition ranking on ties (1, 1, 3) for Tiles Coloring and Escape Master
        tiles_tied = ui_app.compute_live_rankings(
            [
                {"player_id": "p1", "username": "Alpha", "slot": 0, "score": 50},
                {"player_id": "p2", "username": "Beta", "slot": 1, "score": 50},
                {"player_id": "p3", "username": "Gamma", "slot": 2, "score": 30},
            ],
            protocol.MODE_TILES,
        )
        self.assertEqual([(r["player_id"], r["rank"]) for r in tiles_tied], [("p1", 1), ("p2", 1), ("p3", 3)])

        esc_tied = ui_app.compute_live_rankings(
            [
                {"player_id": "p1", "username": "Slow", "slot": 0, "escaped": False, "escape_ms": None},
                {"player_id": "p2", "username": "FastA", "slot": 1, "escaped": True, "escape_ms": 8000},
                {"player_id": "p3", "username": "FastB", "slot": 2, "escaped": True, "escape_ms": 8000},
                {"player_id": "p4", "username": "Mid", "slot": 3, "escaped": True, "escape_ms": 12000},
            ],
            protocol.MODE_ESCAPE,
        )
        self.assertEqual([(r["player_id"], r["rank"]) for r in esc_tied], [("p2", 1), ("p3", 1), ("p4", 3), ("p1", 4)])

        # 3. 9-player layout fits cleanly on right-hand side at both 1120x820 and 840x640, with smooth overtake + rolling score
        self.app.is_host = True
        self.app.local_player_id = "p2"
        nine_players = [
            {"player_id": f"p{i+1}", "username": f"Player{i+1}", "slot": i, "x": i, "y": 0, "score": 90 - i * 10, "escaped": False, "escape_ms": None}
            for i in range(9)
        ]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 20,
                "walls": [[0] * 20 for _ in range(20)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 110.0,
                    "elapsed_ms": 10000,
                    "players": nine_players,
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 380,
                    "events": [],
                },
            },
            now=10.0,
        )
        for w, h in ((1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app.render_frame(10.0)
            bx, by, board_px = self.app._last_board_rect
            lb = self.app._last_leaderboard_rect
            self.assertGreaterEqual(lb.width, 210)
            self.assertLessEqual(lb.width, 236)
            self.assertGreaterEqual(lb.left, bx + board_px)
            self.assertLessEqual(lb.bottom, h)

        # Back to 1120x820: verify initial state matches targets, then overtake p1 with p2 (+40 fruit jump)
        self.app.win_w, self.app.win_h = 1120, 820
        self.app.surface = pygame.display.set_mode((1120, 820), pygame.RESIZABLE)
        self.app._lb_anim_state.clear()
        self.app._lb_last_render_t = None
        self.app.render_frame(20.0)
        p2_start_y = self.app._lb_anim_state["p2"]["display_y"]
        self.assertGreater(p2_start_y, 0.0)
        self.assertAlmostEqual(self.app._lb_anim_state["p2"]["display_score"], 80.0, places=2)

        # p2 jumps from 80 -> 130, overtaking p1 (90) to become 1st (target_y == 0)
        nine_players[1]["score"] = 130
        self.app.render_frame(20.05)  # 50ms later: mid-flight
        p2_mid = self.app._lb_anim_state["p2"]
        self.assertGreater(p2_mid["display_y"], 0.0)
        self.assertLess(p2_mid["display_y"], p2_start_y)
        self.assertGreater(p2_mid["display_score"], 80.0)
        self.assertLess(p2_mid["display_score"], 130.0)

        # Advance 1.0s at 60 FPS -> settles cleanly on target_y=0.0 and display_score=130.0
        t = 20.05
        for _ in range(60):
            t += 1.0 / 60.0
            self.app.render_frame(t)
        p2_end = self.app._lb_anim_state["p2"]
        self.assertAlmostEqual(p2_end["display_y"], 0.0, places=1)
        self.assertAlmostEqual(p2_end["display_score"], 130.0, places=1)

    def test_lobby_displays_all_five_gamemodes_and_disables_start_for_unplayable(self) -> None:
        import pygame

        sent_updates: list[dict] = []
        started: list[bool] = []

        class StubHostClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_updates.append(dict(settings))

            def send_start_game(self) -> None:
                started.append(True)

            def close(self) -> None:
                pass

        self.app.client = StubHostClient()
        self.app.is_host = True
        self.app.dev_mode = True
        self.app.local_player_id = "p1"
        players = [
            {"player_id": "p1", "username": "Host", "slot": 0, "is_host": True},
            {"player_id": "p2", "username": "Guest", "slot": 1, "is_host": False},
        ]
        dev_tiles_settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_TILES,
                "grid_size": 30,
                "density_mode": protocol.DENSITY_CUSTOM,
                "custom_density": 45,
                "duration_sec": 180,
                "respawn_fruits": True,
                "respawn_interval_sec": 20,
                "fruits_per_wave": 3,
            },
            dev_mode=True,
        )
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-five-modes-ABCDEF1234567890",
                "players": players,
                "settings": dev_tiles_settings,
                "dev_mode": True,
            }
        )

        expected_mode_cids = ("set_gm_tiles", "set_gm_escape", "set_gm_bullet", "set_gm_hide", "set_gm_ground")
        # Check all 5 mode buttons render and NO settings control overflows into bottom bar at both 1120x820 and 840x640
        for w, h in ((1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app.render_frame(1.0)
            for cid in expected_mode_cids:
                ctrl = next((c for c in self.app.controls if c.cid == cid), None)
                self.assertIsNotNone(ctrl, f"Missing gamemode button {cid} at {w}x{h}")
                assert ctrl is not None
                self.assertTrue(ctrl.enabled)
            for ctrl in self.app.controls:
                if ctrl.cid.startswith("set_"):
                    self.assertLessEqual(ctrl.rect.bottom, h - 80, f"Settings control {ctrl.cid} overflows settings panel at {w}x{h}")

        # Host clicks each unplayable mode -> selectable, sends update, disables Start Match button
        for cid, mode_id in (
            ("set_gm_bullet", protocol.MODE_BULLET),
            ("set_gm_hide", protocol.MODE_HIDE),
        ):
            self.app.render_frame(1.5)
            btn = next(c for c in self.app.controls if c.cid == cid)
            self.app._handle_mouse_click(btn.rect.center)
            self.assertEqual(self.app.lobby_settings["gamemode"], mode_id)
            self.assertEqual(sent_updates[-1]["gamemode"], mode_id)
            self.app.render_frame(1.6)
            start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
            self.assertFalse(start_btn.enabled, f"Start button must be disabled for unplayable mode {mode_id}")
            self.app._on_click_start_match()
            self.assertEqual(started, [])

        # Switching back to Escape Master re-enables Start Match button
        esc_btn = next(c for c in self.app.controls if c.cid == "set_gm_escape")
        self.app._handle_mouse_click(esc_btn.rect.center)
        self.app.render_frame(1.7)
        start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
        self.assertTrue(start_btn.enabled)

    def test_title_screen_decluttered_labels(self) -> None:
        drawn_texts: list[str] = []
        orig_draw_text = self.app._draw_text

        def _capture_text(text: str, *args, **kwargs):
            drawn_texts.append(text)
            return orig_draw_text(text, *args, **kwargs)

        self.app._draw_text = _capture_text  # type: ignore[method-assign]
        self.app.render_frame(1.0)
        joined = "\n".join(drawn_texts)
        self.assertIn("USERNAME:", drawn_texts)
        self.assertIn("ROOM CODE:", drawn_texts)
        self.assertNotIn("1-16 CHARS", joined)
        self.assertNotIn("Zero port-forwarding", joined)
        self.assertNotIn("Overseas & LAN ready", joined)
        self.assertNotIn("MB1- OR MBL-", joined)
        self.assertNotIn("Tip: CTRL+V inside code box.", joined)

    def test_ground_defense_lobby_controls_grid_clamp_and_solo_start(self) -> None:
        import pygame

        sent_updates: list[dict] = []

        class StubHostClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_updates.append(dict(settings))

            def close(self) -> None:
                pass

        self.app.client = StubHostClient()
        self.app.is_host = True
        self.app.dev_mode = True
        self.app.local_player_id = "p1"
        solo_player = [{"player_id": "p1", "username": "SoloHost", "slot": 0, "is_host": True}]

        # Start in 25x25 Tiles Coloring (solo cannot start Tiles Coloring)
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-gd-solo-ABCDEF1234567890",
                "players": solo_player,
                "settings": protocol.default_lobby_settings(),
                "dev_mode": True,
            }
        )
        self.app.render_frame(1.0)
        start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
        self.assertFalse(start_btn.enabled)

        # Click GROUND DEFENSE -> auto-clamps grid_size from 25 -> 35 and enables solo Start Match!
        gd_btn = next(c for c in self.app.controls if c.cid == "set_gm_ground")
        self.app._handle_mouse_click(gd_btn.rect.center)
        self.assertEqual(self.app.lobby_settings["gamemode"], protocol.MODE_GROUND)
        self.assertEqual(self.app.lobby_settings["grid_size"], protocol.GD_MIN_GRID)
        self.assertEqual(sent_updates[-1]["grid_size"], protocol.GD_MIN_GRID)

        for w, h in ((1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app._lobby_settings_scroll_y = 0.0
            self.app.render_frame(1.2)
            # Scroll to bottom when compact so all lower rows (NEUTRAL FLAGS presets) become visible
            if self.app._lobby_settings_scroll_max > 0:
                self.app._lobby_settings_scroll_y = self.app._lobby_settings_scroll_max
                self.app.render_frame(1.25)
            cids = {c.cid for c in self.app.controls}
            for expected_cid in ("set_gd_nf_low", "set_gd_nf_normal", "set_gd_nf_high"):
                self.assertIn(expected_cid, cids, f"Missing {expected_cid} at {w}x{h}")
            # Scroll back to top to verify DIFFICULTY buttons
            self.app._lobby_settings_scroll_y = 0.0
            self.app.render_frame(1.28)
            cids_top = {c.cid for c in self.app.controls}
            for expected_cid in ("set_gd_diff_easy", "set_gd_diff_medium", "set_gd_diff_hard"):
                self.assertIn(expected_cid, cids_top, f"Missing {expected_cid} at {w}x{h}")
            self.assertNotIn("set_t_1", cids, "Ground Defense lobby must not show Match Timer")
            self.assertNotIn("set_respawn", cids, "Ground Defense lobby must not show Fruit Waves")
            start_btn = next(c for c in self.app.controls if c.cid == "btn_start_match")
            self.assertTrue(start_btn.enabled, "Ground Defense must allow solo (1 player) start")
            for ctrl in self.app.controls:
                if ctrl.cid.startswith("set_"):
                    self.assertLessEqual(ctrl.rect.bottom, h - 80, f"{ctrl.cid} overflows settings panel at {w}x{h}")

    def test_ground_defense_wasd_move_arrows_aim_space_shoot_and_sfx(self) -> None:
        import pygame
        import sound_fx

        bank = sound_fx.SoundBank()
        for cue in ("laser", "medkit", "coin", "poi_capture", "ko", "revive", "defeat"):
            self.assertIn(cue, bank.sounds, f"Missing Ground Defense SFX cue {cue!r}")

        moves: list[str] = []
        aims: list[str] = []
        shoots: list[str | None] = []
        played: list[str] = []

        class StubGDClient:
            def send_move(self, direction: str) -> None:
                moves.append(direction)

            def send_aim(self, direction: str) -> None:
                aims.append(direction)

            def send_shoot(self, direction: str | None = None) -> None:
                shoots.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "walls": [[0] * 35 for _ in range(35)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [{"id": 0, "x": 2, "y": 17, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}],
                    "ally_tiles": [],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1", "username": "Simon", "slot": 0, "x": 2, "y": 17, "score": 0,
                            "escaped": False, "escape_ms": None, "hp": 100.0, "lives": 2, "knocked_out": False,
                            "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0,
                            "can_paint": True, "kills": 0, "tiles_cleansed": 0, "pois_captured": 0, "revives": 0,
                        }
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"pois": [], "ally_added": [], "ally_removed": [], "enemy_added": [], "enemy_removed": [], "units": [], "red_coins": [], "heal_bubbles": [], "enemy_level": 1, "attacker_pct": 20, "max_enemy_level": 5},
                },
            },
            now=5.0,
        )
        played.clear()

        # WASD moves
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=5.1)
        self.assertEqual(moves, ["RIGHT"])
        self.assertEqual(aims, [])

        # Arrow keys ONLY aim (do NOT send MOVE!)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, mod=0, unicode=""), now=5.2)
        self.assertEqual(moves, ["RIGHT"])
        self.assertEqual(aims, ["UP"])
        self.assertEqual(self.app._gd_local_aim_dir, "UP")

        # Space fires instant laser in aimed direction and plays "laser"
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=5.3)
        self.assertEqual(shoots, ["UP"])
        self.assertIn("laser", played)

        # Knocked out player cannot move or shoot
        self.app.game_players[0]["knocked_out"] = True
        moves.clear()
        shoots.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=0, unicode="w"), now=6.0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=6.1)
        self.assertEqual(moves, [])
        self.assertEqual(shoots, [])

    def test_ground_defense_ingame_hud_medkit_revive_events_and_postgame(self) -> None:
        import pygame
        import ground_defense_engine

        medkits: list[bool] = []
        revives: list[bool] = []
        played: list[str] = []

        class StubGDClient:
            def send_use_medkit(self) -> None:
                medkits.append(True)

            def send_revive(self) -> None:
                revives.append(True)

            def poll_events(self) -> list[dict]:
                return []

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.is_host = True
        self.app.local_player_id = "p1"

        nine_players = [
            {"player_id": f"p{i+1}", "username": f"Squad{i+1}", "slot": i}
            for i in range(9)
        ]
        settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_difficulty": protocol.GD_DIFF_MEDIUM, "gd_neutral_pois": 5}
        )
        match = ground_defense_engine.GroundDefenseMatch(settings, nine_players, seed=7, countdown_sec=0.0)
        init_pkt = match.get_initial_payload()
        self.app._handle_game_start(init_pkt, now=10.0)

        # Give p1 coins to enable BOTH Medkit (100Y + 1R) and Ally Buy (200Y), make p2 KO
        self.app.game_players[0]["yellow_coins"] = 260
        self.app.game_players[0]["red_coins"] = 3
        self.app.game_players[0]["hp"] = 75.0
        self.app.game_players[1]["knocked_out"] = True
        self.app.game_players[1]["hp"] = 0.0

        # Render at 1120x820, 1280x720, and minimum 840x640 -> zero overlap, Medkit & Buy Ally enabled, Revive hidden while alive
        for w, h in ((1120, 820), (1280, 720), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app.render_frame(10.2)
            bx, by, board_px = self.app._last_board_rect
            board_r = pygame.Rect(bx, by, board_px, board_px)
            med_btn = next((c for c in self.app.controls if c.cid == "btn_medkit"), None)
            ally_btn = next((c for c in self.app.controls if c.cid == "btn_buy_ally"), None)
            abort_btn = next((c for c in self.app.controls if c.cid == "btn_abort_game"), None)
            rev_btn = next((c for c in self.app.controls if c.cid == "btn_gd_revive"), None)
            self.assertIsNotNone(med_btn)
            self.assertIsNotNone(ally_btn)
            self.assertIsNotNone(abort_btn)
            self.assertIsNone(rev_btn, "Revive button must be hidden while local player is alive")
            assert med_btn is not None and ally_btn is not None and abort_btn is not None
            self.assertTrue(med_btn.enabled)
            self.assertTrue(ally_btn.enabled)
            self.assertFalse(med_btn.rect.colliderect(ally_btn.rect), "Shop cards must sit side-by-side cleanly")
            self.assertFalse(board_r.colliderect(med_btn.rect))
            self.assertFalse(board_r.colliderect(ally_btn.rect))
            self.assertFalse(board_r.colliderect(abort_btn.rect))
            self.assertFalse(board_r.colliderect(self.app._last_gd_squad_rect))
            # Dual Shop now sits cleanly at bottom-left right beside the HP bar (above ABORT GAME)
            self.assertGreater(med_btn.rect.left, self.app._last_gd_hp_bar_rect.right)
            self.assertFalse(med_btn.rect.colliderect(self.app._last_gd_hp_bar_rect))
            self.assertFalse(med_btn.rect.colliderect(abort_btn.rect))
            self.assertFalse(ally_btn.rect.colliderect(abort_btn.rect))
            if w >= 1120:
                self.assertGreaterEqual(self.app._last_gd_squad_rect.width, 260, f"SQUAD sidebar should scale up at {w}x{h}")
                self.assertGreaterEqual(self.app._last_gd_hp_bar_rect.height, 210, f"HP bar should scale up at {w}x{h}")
                self.assertFalse(board_r.colliderect(self.app._last_gd_hp_bar_rect))
                self.assertFalse(abort_btn.rect.colliderect(self.app._last_gd_hp_bar_rect))

        # Clicking Medkit triggers send_use_medkit
        med_btn = next(c for c in self.app.controls if c.cid == "btn_medkit")
        self.app._handle_mouse_click(med_btn.rect.center)
        self.assertEqual(medkits, [True])

        # Put Medkit on cooldown (18s) -> disabled, PvZ overlay renders cleanly; KO local player with lives > 0 -> Revive visible
        self.app.game_players[0]["medkit_cd"] = 18.0
        self.app.game_players[0]["knocked_out"] = True
        self.app.game_players[0]["lives"] = 2
        self.app.render_frame(10.4)
        med_btn = next(c for c in self.app.controls if c.cid == "btn_medkit")
        self.assertFalse(med_btn.enabled)
        rev_btn = next((c for c in self.app.controls if c.cid == "btn_gd_revive"), None)
        self.assertIsNotNone(rev_btn)
        assert rev_btn is not None
        self.app._handle_mouse_click(rev_btn.rect.center)
        self.assertEqual(revives, [True])

        # Verify GD event SFX cues
        played.clear()
        state_pkt = match.get_state_payload(
            events=[
                {"kind": "LASER_FIRED", "player_id": "p2", "x0": 2, "y0": 17, "x1": 6, "y1": 17, "hit": True},
                {"kind": "RED_COIN_COLLECTED", "player_id": "p1", "coin_id": 1, "x": 5, "y": 5},
                {"kind": "MEDKIT_USED", "player_id": "p1", "x": 2, "y": 17, "poi_id": 0},
                {"kind": "POI_CAPTURED", "poi_id": 1, "owner": "ALLY"},
                {"kind": "PLAYER_KO", "player_id": "p2", "slot": 1},
                {"kind": "PLAYER_REVIVED", "player_id": "p2", "mode": "SELF"},
            ]
        )
        self.app._apply_state_update(state_pkt, now=11.0)
        for cue in ("laser", "coin", "medkit", "poi_capture_ally", "ko", "revive"):
            self.assertIn(cue, played, f"Expected SFX {cue!r} to trigger on GD event")

        # Post-game Ground Defense victory and defeat screens render cleanly
        for reason, winner in (("ALLY_VICTORY", "ALLY"), ("SQUAD_WIPED", "ENEMY"), ("ENEMY_VICTORY", "ENEMY")):
            self.app.game_over_data = {
                "type": "GAME_OVER",
                "gamemode": protocol.MODE_GROUND,
                "reason": reason,
                "winner": winner,
                "duration_sec": 142.5,
                "leaderboard": [
                    {
                        "rank": i + 1, "player_id": f"p{i+1}", "username": f"Squad{i+1}", "slot": i,
                        "score": 100 - i * 10, "kills": 12 - i, "tiles_cleansed": 30 + i,
                        "pois_captured": 2, "revives": 1, "hp": 80.0, "knocked_out": False,
                    }
                    for i in range(9)
                ],
            }
            self.app.screen = "LEADERBOARD"
            self.app.render_frame(12.0)

    def test_gd_pulses_instant_blip_spawn_anim_jammed_shoot_and_dual_shop(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        shoots: list[str | None] = []
        bought_ally: list[bool] = []
        played: list[str] = []

        class StubGDClient:
            def send_shoot(self, direction: str | None = None) -> None:
                shoots.append(direction)

            def send_buy_ally_unit(self) -> None:
                bought_ally.append(True)

            def send_use_medkit(self) -> None:
                pass

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {"id": 0, "x": 1, "y": 5, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        {"id": 1, "x": 8, "y": 5, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                    ],
                    "ally_tiles": [[3, 5]],
                    "enemy_tiles": [[3, 5], [4, 5], [5, 5], [6, 5], [7, 5]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1", "username": "Simon", "slot": 0, "x": 6, "y": 5, "score": 0,
                            "escaped": False, "escape_ms": None, "hp": 100.0, "lives": 2, "knocked_out": False,
                            "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 120, "red_coins": 1,
                            "medkit_cd": 0.0, "ally_buy_cd": 0.0, "can_paint": True,
                            "kills": 0, "tiles_cleansed": 0, "pois_captured": 0, "revives": 0,
                        }
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "pois": [
                            {"id": 0, "x": 1, "y": 5, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                            {"id": 1, "x": 8, "y": 5, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        ],
                        "ally_added": [],
                        "ally_removed": [],
                        "enemy_added": [],
                        "enemy_removed": [],
                        "units": [[101, 0, 1, 4, 2, 1, 2, 0.5]],
                        "pulses": [[1, 0.5, [7, 5, 6, 5, 5, 5]]],
                        "red_coins": [],
                        "heal_bubbles": [],
                        "enemy_level": 1,
                        "attacker_pct": 20,
                        "max_enemy_level": 5,
                    },
                },
            },
            now=20.0,
        )

        # 1. Shooting while standing on green infected tile (6, 5) is blocked locally with "move_fail"
        played.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=20.1)
        self.assertEqual(shoots, [])
        self.assertEqual(played, ["move_fail"])

        # 2. Spawn animation recorded for unit 101; after 0.583s spawn completes (now=20.65), unit draws at (4, 2)
        self.assertIn(101, self.app._gd_unit_spawn_at)
        self.assertAlmostEqual(self.app._gd_unit_spawn_at[101], 20.0, places=3)
        self.app.game_players[0]["x"] = 1
        self.app.game_players[0]["y"] = 1
        # Pulse at (3,5) head on 5-tile path: (3,5) & (4,5) glow with rolling afterglow while (7,5) (lag=4 & in POI) stays GREEN_BASE
        self.app.gd_pulses = [[1, 1.0, [7, 5, 6, 5, 5, 5, 4, 5, 3, 5]]]
        self.app._gd_pulses_updated_at = 20.65
        self.app.render_frame(20.65)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 10) for i in range(11)]

        # Unit 101 at (4, 2) center must show Ally AI fill color, whereas prev cell (1, 2) center must stay FLOOR_BG
        u_cx = bx + (edges[4] + edges[5]) // 2
        u_cy = by + (edges[2] + edges[3]) // 2
        prev_cx = bx + (edges[1] + edges[2]) // 2
        prev_cy = by + (edges[2] + edges[3]) // 2
        self.assertEqual(self.app.surface.get_at((u_cx, u_cy))[:3], gd_gfx.GD_ALLY_AI_FILL)
        self.assertEqual(self.app.surface.get_at((prev_cx, prev_cy))[:3], ui_app.FLOOR_BG)

        # Rolling pulse wave: head (3,5) and trailing afterglow (4,5) are brighter green than base, while (7,5) (inside POI) does not pulse
        head_px = self.app.surface.get_at((bx + edges[3] + 6, by + edges[5] + 6))[:3]
        trail_px = self.app.surface.get_at((bx + edges[4] + 6, by + edges[5] + 6))[:3]
        base_px = self.app.surface.get_at((bx + edges[7] + 6, by + edges[5] + 6))[:3]
        self.assertGreater(head_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 40)
        self.assertGreater(trail_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 20)
        self.assertLess(base_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 45)

        # 3. Dual Shop gating: 120Y + 1R -> Medkit (needs 100Y) ENABLED, Buy Ally (needs 200Y) DISABLED
        med_btn = next(c for c in self.app.controls if c.cid == "btn_medkit")
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertTrue(med_btn.enabled, "Medkit requires 100 Yellow + 1 Red")
        self.assertFalse(ally_btn.enabled, "Buy Ally requires 200 Yellow")

        # At 200Y + 0 cooldown: Buy Ally ENABLED (even with >=10*ally_pois Ally units — unlimited cap!)
        self.app.game_players[0]["yellow_coins"] = 200
        self.app.gd_units = [[200 + i, 0, 1, 1, 5, 1, 5, 0.0] for i in range(15)]
        self.app.render_frame(20.70)
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertTrue(ally_btn.enabled, "Buy Ally has no unit cap when >= 200Y and blue tiles exist")
        self.app._handle_mouse_click(ally_btn.rect.center)
        self.assertEqual(bought_ally, [True])

        # Buy Ally disabled on 10s cooldown, at < 200Y, or when 0 blue tiles & 0 Ally POIs exist
        self.app.game_players[0]["ally_buy_cd"] = 9.5
        self.app.render_frame(20.75)
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertFalse(ally_btn.enabled)
        self.app.game_players[0]["ally_buy_cd"] = 0.0
        self.app.game_players[0]["yellow_coins"] = 199
        self.app.render_frame(20.80)
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertFalse(ally_btn.enabled)

        self.app.game_players[0]["yellow_coins"] = 500
        saved_pois, saved_ally = list(self.app.gd_pois), set(self.app.gd_ally_tiles)
        self.app.gd_pois = [{"id": 1, "x": 8, "y": 5, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}]
        self.app.gd_ally_tiles.clear()
        self.app.render_frame(20.85)
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertFalse(ally_btn.enabled, "Buy Ally must disable when 0 blue tiles and 0 Ally POIs exist")
        self.app.gd_pois, self.app.gd_ally_tiles = saved_pois, saved_ally
        self.app.gd_units = []

        played.clear()
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 500,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [{"kind": "ALLY_BOUGHT", "player_id": "p1", "poi_id": 0, "x": 1, "y": 5}],
                "gd": {"units": []},
            },
            now=20.6,
        )
        self.assertTrue(any(c in ("coin", "button") for c in played))
        # Despawned unit 101 pruned from _gd_unit_spawn_at
        self.assertNotIn(101, self.app._gd_unit_spawn_at)

    def test_single_tile_pulse_constant_speed_and_hidden_inside_poi_zones(self) -> None:
        import ui_gd_render as gd_gfx

        self.app.local_player_id = "p1"
        path_flat = []
        enemy_tiles = []
        for x in range(12):
            path_flat.extend([x, 5])
            enemy_tiles.append([x, 5])

        # 3x3 POI at (1, 5) covers x=0..2; 5x5 center POI at (6, 5) covers x=4..8; x=3 and x=9..11 are outside POI zones.
        # EASY speed = 3.0 tiles/sec, 11 steps -> est_dur = 11 / 3.0 = 3.6667s.
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 12,
                "walls": [[0] * 12 for _ in range(12)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_EASY,
                    "pois": [
                        {"id": 0, "x": 1, "y": 5, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        {"id": 1, "x": 6, "y": 5, "span": 5, "is_center": True, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                    ],
                    "ally_tiles": [],
                    "enemy_tiles": enemy_tiles,
                    "max_enemy_level": 4,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "P1", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 3, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"pulses": [[1, 0.0, path_flat]]},
                },
            },
            now=10.0,
        )
        # dt=0.67s at 3.0 tiles/sec -> head at x=2.01 (inside 3x3 POI zone) -> HIDDEN (no pulse peak inside POI)
        self.app.render_frame(10.67)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 12) for i in range(13)]
        self.assertLess(self.app.surface.get_at((bx + edges[2] + 6, by + edges[5] + 6))[:3][1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 45)

        # dt=1.05s at 3.0 tiles/sec -> head at x=3.15 (just exited 3x3 POI zone, peak glow=1.0 & swell~1.12x)
        self.app.render_frame(11.05)
        x3_px = self.app.surface.get_at((bx + edges[3] + 6, by + edges[5] + 6))[:3]
        self.assertGreater(x3_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 60)
        # Verify 1.12x swell overflows at least 1px above row 5 into empty FLOOR_BG row 4
        above_x3 = self.app.surface.get_at((bx + (edges[3] + edges[4]) // 2, by + edges[5] - 2))[:3]
        self.assertGreater(above_x3[1], ui_app.FLOOR_BG[1] + 50, "Expected 1.12x swelled pulse tile to bulge above cell border")
        self.assertLess(self.app.surface.get_at((bx + edges[2] + 6, by + edges[5] + 6))[:3][1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 45)

        # dt=1.67s at 3.0 tiles/sec -> head at x=5.01 (inside 5x5 center POI zone) -> HIDDEN
        self.app.render_frame(11.67)
        self.assertLess(self.app.surface.get_at((bx + edges[5] + 6, by + edges[5] + 6))[:3][1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 45)

        # dt=3.40s at 3.0 tiles/sec -> head at x=10.2 (exited 5x5 center POI zone) -> x=10 peaks & x=9 has trailing afterglow, x=8 (in POI) stays non-pulsing
        self.app.render_frame(13.40)
        x10_px = self.app.surface.get_at((bx + edges[10] + 6, by + edges[5] + 6))[:3]
        x9_px = self.app.surface.get_at((bx + edges[9] + 6, by + edges[5] + 6))[:3]
        self.assertGreater(x10_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 60)
        self.assertGreater(x9_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 25)
        self.assertLess(self.app.surface.get_at((bx + edges[8] + 6, by + edges[5] + 6))[:3][1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 45)

    def test_uniform_poi_flag_icon_size_across_alternating_cell_widths(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        # 35x35 grid on 610px board -> edges alternate between 17px and 18px per cell
        n = 35
        board_px = 610
        edges = [round(i * board_px / n) for i in range(n + 1)]
        x_17 = next(i for i in range(3, n - 3) if edges[i + 1] - edges[i] == 17)
        x_18 = next(i for i in range(3, n - 3) if edges[i + 1] - edges[i] == 18)

        def _measure_flag_bbox(gx: int, gy: int) -> tuple[int, int]:
            surf = pygame.Surface((board_px, board_px))
            surf.fill((0, 0, 0))
            poi = {"id": 0, "x": gx, "y": gy, "span": 3, "is_center": False, "owner": "NEUTRAL", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}
            gd_gfx.draw_poi_overlay(surf, 0, 0, edges, n, poi)
            xs, ys = [], []
            for py in range(max(0, edges[gy] - 8), min(board_px, edges[gy + 1] + 8)):
                for px in range(max(0, edges[gx] - 8), min(board_px, edges[gx + 1] + 8)):
                    c = surf.get_at((px, py))[:3]
                    if c in (gd_gfx.GD_NEUTRAL_FLAG, gd_gfx.GD_POLE_WHITE):
                        xs.append(px)
                        ys.append(py)
            self.assertTrue(xs and ys, f"Flag pixels missing at ({gx}, {gy})")
            return (max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

        bbox_17 = _measure_flag_bbox(x_17, x_17)
        bbox_18 = _measure_flag_bbox(x_18, x_18)
        self.assertEqual(bbox_17, bbox_18, f"Flag size drifted across 17px vs 18px cell: {bbox_17} != {bbox_18}")

    def test_hold_to_move_across_tiles_coloring_and_ground_defense_stops_on_keyup(self) -> None:
        import pygame

        moves: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                moves.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.local_player_id = "p1"
        self.assertEqual(pygame.key.get_repeat(), (0, 0))

        # 1. Tiles Coloring (Arrows + WASD both hold-move: immediate tap, 0.12s delay, then 1/8.4s = 8.4 tiles/s interval)
        self.assertAlmostEqual(ui_app.HOLD_MOVE_INITIAL_DELAY_SEC, 0.12, places=6)
        self.assertAlmostEqual(ui_app.HOLD_MOVE_INTERVAL_SEC, 1.0 / 8.4, places=6)
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 5, "score": 1, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 99,
                    "events": [],
                },
            },
            now=1.0,
        )
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT, mod=0, unicode=""), now=2.0)
        self.assertEqual(moves, ["RIGHT"])
        # Before 0.12s initial delay -> no repeat yet
        self.app.render_frame(2.10)
        self.assertEqual(moves, ["RIGHT"])
        # At 0.12s -> 2nd move fires
        self.app.game_players[0]["x"] = 2
        self.app.render_frame(2.12)
        self.assertEqual(moves, ["RIGHT", "RIGHT"])
        # Before next 1/8.4s (~0.1190s -> 2.22 < 2.2390) -> no move yet
        self.app.render_frame(2.22)
        self.assertEqual(moves, ["RIGHT", "RIGHT"])
        # At 2.24 (>= 2.12 + 1/8.4) -> 3rd move fires (8.4 tiles/s)
        self.app.game_players[0]["x"] = 3
        self.app.render_frame(2.24)
        self.assertEqual(moves, ["RIGHT", "RIGHT", "RIGHT"])
        # KEYUP stops hold-to-move cleanly
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_RIGHT, mod=0))
        self.app.render_frame(3.50)
        self.assertEqual(moves, ["RIGHT", "RIGHT", "RIGHT"])

        # 2. Ground Defense: WASD hold-to-move works (latest held key wins, 8.4 tiles/s) and stops on KEYUP
        moves.clear()
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "x": 5, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=5.0,
        )
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=6.0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=0, unicode="w"), now=6.1)
        self.assertEqual(moves, ["RIGHT", "UP"])
        self.app.game_players[0]["x"] = 6
        self.app.game_players[0]["y"] = 4
        # 0.12s after pressing W -> repeats UP
        self.app.render_frame(6.22)
        self.assertEqual(moves, ["RIGHT", "UP", "UP"])
        # Release W while still holding D -> resumes RIGHT on next 1/8.4s beat (~6.34)
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_w, mod=0))
        self.app.game_players[0]["y"] = 3
        self.app.render_frame(6.34)
        self.assertEqual(moves, ["RIGHT", "UP", "UP", "RIGHT"])
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_d, mod=0))
        self.app.render_frame(7.50)
        self.assertEqual(moves, ["RIGHT", "UP", "UP", "RIGHT"])

    def test_rapid_tap_space_10_per_sec_vs_held_space_3_per_sec(self) -> None:
        import pygame

        shoots: list[str | None] = []

        class StubGDClient:
            def send_shoot(self, direction: str | None = None) -> None:
                shoots.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "x": 2, "y": 2, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=1.0,
        )

        # Rapid tapping every 0.10s fires 10 shots/sec
        for i in range(10):
            tap_t = 2.0 + i * 0.10
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=tap_t)
            self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_SPACE, mod=0))
        self.assertEqual(len(shoots), 10)

        # Holding Space fires immediately at 4.0, then every 1/6s (~4.17, ~4.34) = 6 shots/sec
        self.assertAlmostEqual(ui_app.HOLD_SHOOT_INTERVAL_SEC, 1.0 / 6.0, places=6)
        shoots.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=4.0)
        self.assertEqual(len(shoots), 1)
        self.app.render_frame(4.15)
        self.assertEqual(len(shoots), 1)
        self.app.render_frame(4.17)
        self.assertEqual(len(shoots), 2)
        self.app.render_frame(4.32)
        self.assertEqual(len(shoots), 2)
        self.app.render_frame(4.34)
        self.assertEqual(len(shoots), 3)
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_SPACE, mod=0))
        self.app.render_frame(6.00)
        self.assertEqual(len(shoots), 3)

    def test_ground_defense_mouse_aim_and_lmb_shoot_respecting_ui_buttons(self) -> None:
        import pygame

        aims: list[str] = []
        shoots: list[str | None] = []
        bought_ally: list[bool] = []

        class StubGDClient:
            def send_aim(self, direction: str) -> None:
                aims.append(direction)

            def send_shoot(self, direction: str | None = None) -> None:
                shoots.append(direction)

            def send_buy_ally_unit(self) -> None:
                bought_ally.append(True)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [{"id": 0, "x": 1, "y": 5, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}],
                    "ally_tiles": [],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "x": 5, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 200, "red_coins": 1, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"units": []},
                },
            },
            now=1.0,
        )
        self.app.render_frame(1.0)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 10) for i in range(11)]
        p_cx = bx + (edges[5] + edges[6]) // 2
        p_cy = by + (edges[5] + edges[6]) // 2

        # 1. Mouse motion aims in all 4 cardinal directions and deduplicates unchanged direction
        self.app._handle_mouse_motion((p_cx, p_cy - 60), now=1.1)
        self.app._handle_mouse_motion((p_cx + 2, p_cy - 80), now=1.12)  # still UP -> deduped!
        self.app._handle_mouse_motion((p_cx - 60, p_cy), now=1.14)
        self.app._handle_mouse_motion((p_cx, p_cy + 60), now=1.16)
        self.app._handle_mouse_motion((p_cx + 60, p_cy), now=1.18)
        self.assertEqual(aims, ["UP", "LEFT", "DOWN", "RIGHT"])

        # 2. Stationary mouse does NOT override Arrow-key aiming
        aims.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_UP, mod=0, unicode=""), now=1.2)
        self.app._handle_mouse_motion((p_cx + 60, p_cy), now=1.25)  # same pos -> ignored!
        self.assertEqual(self.app._gd_local_aim_dir, "UP")
        self.assertEqual(aims, ["UP"])

        # 3. Clicking a shop button buys instead of shooting
        ally_btn = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.app._handle_mouse_click(ally_btn.rect.center, now=1.3)
        self.assertEqual(bought_ally, [True])
        self.assertEqual(shoots, [])
        self.assertFalse(self.app._lmb_shoot_held)

        # 4. Clicking on the board shoots (10/s rapid clicks + 6/s held LMB, stops on MOUSEBUTTONUP)
        board_pt = (p_cx + 40, p_cy)
        for i in range(5):
            t_click = 2.0 + i * 0.10
            self.app._handle_mouse_click(board_pt, now=t_click)
            self.app._handle_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=board_pt))
        self.assertEqual(len(shoots), 5)

        shoots.clear()
        self.app._handle_mouse_click(board_pt, now=3.0)
        self.assertEqual(len(shoots), 1)
        self.app.render_frame(3.15)
        self.assertEqual(len(shoots), 1)
        self.app.render_frame(3.17)
        self.assertEqual(len(shoots), 2)
        self.app.render_frame(3.34)
        self.assertEqual(len(shoots), 3)
        self.app._handle_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=board_pt))
        self.app.render_frame(5.0)
        self.assertEqual(len(shoots), 3)

    def test_ground_defense_shop_hotkeys_1_and_2_with_eligibility_gates(self) -> None:
        import pygame

        medkits: list[bool] = []
        allies: list[bool] = []
        played: list[str] = []

        class StubGDClient:
            def send_use_medkit(self) -> None:
                medkits.append(True)

            def send_buy_ally_unit(self) -> None:
                allies.append(True)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [{"id": 0, "x": 1, "y": 5, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}],
                    "ally_tiles": [],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 200, "red_coins": 1, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"units": []},
                },
            },
            now=1.0,
        )
        played.clear()

        # Eligible at 200Y + 1R: K_1 and K_KP1 trigger Medkit; K_2 and K_KP2 trigger Buy Ally (even with 15 Ally units)
        self.app.gd_units = [[300 + i, 0, 1, 1, 5, 1, 5, 0.0] for i in range(15)]
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_1, mod=0, unicode="1"), now=2.0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_KP1, mod=0, unicode="1"), now=2.1)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_2, mod=0, unicode="2"), now=2.2)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_KP2, mod=0, unicode="2"), now=2.3)
        self.assertEqual(len(medkits), 2)
        self.assertEqual(len(allies), 2)
        self.assertEqual(played.count("button"), 4)

        # Ineligible states: <100Y for medkit, <200Y for buy ally
        medkits.clear()
        allies.clear()
        played.clear()
        self.app.game_players[0]["yellow_coins"] = 99  # <100 for medkit
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_1, mod=0, unicode="1"), now=2.4)
        self.assertEqual(medkits, [])

        self.app.game_players[0]["yellow_coins"] = 199  # <200 for buy ally
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_2, mod=0, unicode="2"), now=2.6)
        self.assertEqual(allies, [])
        self.assertEqual(played, [])

    def test_smooth_animated_hp_bar_rolling_numbers_and_new_combat_sfx(self) -> None:
        played: list[str] = []
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"

        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 1, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                        {"player_id": "p2", "username": "Bob", "slot": 1, "x": 2, "y": 2, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=10.0,
        )
        played.clear()

        # First frame initializes display_hp to 100.0
        self.app.render_frame(10.0)
        self.assertAlmostEqual(self.app._gd_display_hp["p1"], 100.0, places=2)
        self.assertAlmostEqual(self.app._gd_display_hp["p2"], 100.0, places=2)

        # Teammate Bob takes damage + new POI/stray events -> NO local player_hurt, YES combat/spawn SFX
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 1, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    {"player_id": "p2", "username": "Bob", "slot": 1, "x": 2, "y": 2, "hp": 80.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [
                    {"kind": "ALLY_HIT_POI", "poi_id": 1},
                    {"kind": "ENEMY_HIT_POI", "poi_id": 0},
                    {"kind": "STRAY_BATCH_SPAWN", "count": 3},
                ],
                "gd": {},
            },
            now=10.2,
        )
        self.assertNotIn("player_hurt", played)
        for cue in ("ally_hit_poi", "enemy_hit_poi", "stray_spawn"):
            self.assertIn(cue, played)

        # Local player Alice drops 100 -> 80 -> triggers local "player_hurt" (rate-limited >= 0.18s)
        played.clear()
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 300,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 1, "hp": 80.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    {"player_id": "p2", "username": "Bob", "slot": 1, "x": 2, "y": 2, "hp": 80.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=10.3,
        )
        self.assertEqual(played, ["player_hurt"])
        # Another immediate tick 0.05s later is rate-limited
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 350,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 1, "y": 1, "hp": 79.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    {"player_id": "p2", "username": "Bob", "slot": 1, "x": 2, "y": 2, "hp": 80.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=10.35,
        )
        self.assertEqual(played, ["player_hurt"])

        # Smooth HP animation: reset Alice target to 80 and advance dt=0.08s -> intermediate value strictly between 80 and 100
        self.app.game_players[0]["hp"] = 80.0
        self.app._gd_display_hp["p1"] = 100.0
        self.app._gd_hp_anim_last_ts = 10.3
        drawn_texts: list[str] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            drawn_texts.append(text)
            return orig_draw_text(text, *args, **kwargs)

        self.app._draw_text = _cap  # type: ignore[method-assign]
        self.app.render_frame(10.38)
        mid_hp = self.app._gd_display_hp["p1"]
        self.assertGreater(mid_hp, 80.0)
        self.assertLess(mid_hp, 100.0)
        self.assertIn(f"{int(round(mid_hp))}%", drawn_texts)

        # Advance 0.5s at 60 FPS -> settles cleanly on 80.0
        t = 10.38
        for _ in range(30):
            t += 1.0 / 60.0
            self.app.render_frame(t)
        self.assertAlmostEqual(self.app._gd_display_hp["p1"], 80.0, places=2)

    def test_split_poi_capture_ally_vs_enemy_sfx(self) -> None:
        played: list[str] = []
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "P1", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=1.0,
        )
        played.clear()
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [
                    {"kind": "POI_CAPTURED", "poi_id": 1, "owner": "ALLY", "x": 5, "y": 5},
                    {"kind": "POI_CAPTURED", "poi_id": 2, "owner": "ENEMY", "x": 8, "y": 5},
                ],
                "gd": {},
            },
            now=1.2,
        )
        self.assertEqual(played, ["poi_capture_ally", "poi_capture_enemy"])

    def test_ai_unit_spawn_shockwave_fast_out_move_zip_and_death_ghost(self) -> None:
        import ui_gd_render as gd_gfx

        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "P1", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "units": [
                            [501, 0, 1, 3, 5, 3, 5, 3.0],  # Ally at (3,5)
                            [502, 1, 2, 7, 5, 7, 5, 3.0],  # Enemy at (7,5)
                        ]
                    },
                },
            },
            now=10.0,
        )
        # Phase 1 (t=0.05s): scaled larger (2.26x -> 1.0x) and faded in
        self.app.render_frame(10.05)
        bx, by, board_px = self.app._last_board_rect
        cell_px = board_px / 10.0
        ally_r = max(3, int(round(cell_px * 0.28)))
        enemy_r = max(4, int(round(cell_px * 0.34)))

        # Phase 2 (t=0.35s, v=(0.35-0.233)/0.35=0.334): expanding white ring for Ally & red ring for Enemy
        self.app.render_frame(10.35)
        a_cx = bx + int(round(3.5 * cell_px))
        a_cy = by + int(round(5.5 * cell_px))
        e_cx = bx + int(round(7.5 * cell_px))
        e_cy = by + int(round(5.5 * cell_px))
        v = (0.35 - 0.233) / 0.350
        a_ring_r = int(round(ally_r * (1.0 + 2.2 * v)))
        e_ring_r = int(round(enemy_r * (1.0 + 2.2 * v)))
        # Sample ring perimeter horizontally right of center (within +/- 1px)
        a_ring_hit = any(
            self.app.surface.get_at((a_cx + a_ring_r + d, a_cy))[:3][0] > 80
            and self.app.surface.get_at((a_cx + a_ring_r + d, a_cy))[:3][1] > 80
            and self.app.surface.get_at((a_cx + a_ring_r + d, a_cy))[:3][2] > 80
            for d in (-1, 0, 1)
        )
        e_ring_hit = any(
            self.app.surface.get_at((e_cx + e_ring_r + d, e_cy))[:3][0] > 90
            and self.app.surface.get_at((e_cx + e_ring_r + d, e_cy))[:3][1] < 70
            for d in (-1, 0, 1)
        )
        self.assertTrue(a_ring_hit, "Expected expanding white shockwave ring around Ally unit in spawn Phase 2")
        self.assertTrue(e_ring_hit, "Expected expanding red shockwave ring around Enemy unit in spawn Phase 2")

        # Movement zip: unit 501 moves (3,5) -> (5,5) at t=11.0 (dur = 0.85/3.0 = 0.2833s)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 1000,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"units": [[501, 0, 1, 5, 5, 3, 5, 3.0], [502, 1, 2, 7, 5, 7, 5, 3.0]]},
            },
            now=11.0,
        )
        rx_mid, _ = self.app._gd_unit_render_pos(self.app._gd_unit_motion[501], 11.07)
        # Fast-out quartic ease: at ~25% of duration, unit has already crossed well past 50% of distance!
        self.assertGreater(rx_mid, 4.0)
        self.assertLess(rx_mid, 5.0)
        rx_end, _ = self.app._gd_unit_render_pos(self.app._gd_unit_motion[501], 11.35)
        self.assertAlmostEqual(rx_end, 5.0, places=3)

        # Death ghost: remove unit 502 at t=12.0 -> spawns 0.333s death ghost, rendered mid-fade and pruned after 0.333s
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 2000,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"units": [[501, 0, 1, 5, 5, 5, 5, 3.0]]},
            },
            now=12.0,
        )
        self.assertEqual(len(self.app._gd_unit_deaths), 1)
        self.assertEqual(self.app._gd_unit_deaths[0]["team"], 1)
        self.assertAlmostEqual(self.app._gd_unit_deaths[0]["dur"], 0.333, places=3)
        self.app.render_frame(12.10)  # mid-death: ghost still alive and visible at (7,5)
        self.assertEqual(len(self.app._gd_unit_deaths), 1)
        ghost_px = self.app.surface.get_at((e_cx, e_cy))[:3]
        self.assertGreater(ghost_px[1], ui_app.FLOOR_BG[1] + 25, "Expected fading death ghost at unit's death position")
        self.app.render_frame(12.40)  # past 0.333s -> pruned
        self.assertEqual(len(self.app._gd_unit_deaths), 0)

    def test_cascading_tile_rip_bfs_stagger_for_enemy_and_ally_tiles(self) -> None:
        import ui_gd_render as gd_gfx

        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [],
                    "ally_tiles": [[1, 2], [2, 2], [3, 2], [4, 2], [5, 2]],
                    "enemy_tiles": [[1, 7], [2, 7], [3, 7], [4, 7], [5, 7]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "P1", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=5.0,
        )
        # Sever chains after (1,2) for Ally and after (1,7) for Enemy: tiles x=2,3,4,5 removed in one batch!
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 500,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {
                    "ally_removed": [[5, 2], [3, 2], [4, 2], [2, 2]],
                    "enemy_removed": [[5, 7], [4, 7], [2, 7], [3, 7]],
                },
            },
            now=6.0,
        )
        rips_by_key = {(r["team"], r["x"], r["y"]): r for r in self.app._gd_tile_rips}
        self.assertEqual(len(rips_by_key), 8)
        # Break-point hop 0 (adjacent to remaining x=1) rips strictly before hop 1, hop 2, hop 3!
        for team, y in (("ALLY", 2), ("ENEMY", 7)):
            self.assertEqual(rips_by_key[(team, 2, y)]["dist"], 0)
            self.assertEqual(rips_by_key[(team, 3, y)]["dist"], 1)
            self.assertEqual(rips_by_key[(team, 4, y)]["dist"], 2)
            self.assertEqual(rips_by_key[(team, 5, y)]["dist"], 3)
            self.assertLess(rips_by_key[(team, 2, y)]["start_at"], rips_by_key[(team, 5, y)]["start_at"])

        # At t=6.01s: hop 3 tile (5, 7) is still pending (start_at=6.066s), so it renders statically in GREEN_BASE
        self.app.render_frame(6.01)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 10) for i in range(11)]
        pending_enemy_px = self.app.surface.get_at((bx + edges[5] + 6, by + edges[7] + 6))[:3]
        pending_ally_px = self.app.surface.get_at((bx + edges[5] + 6, by + edges[2] + 6))[:3]
        self.assertEqual(pending_enemy_px, gd_gfx.GD_ENEMY_GREEN_BASE)
        self.assertEqual(pending_ally_px, gd_gfx.GD_ALLY_TILE_RGB)

        # Mid-rip at t=6.20s: all chips are actively flying/spinning without errors
        self.app.render_frame(6.20)
        self.assertGreater(len(self.app._gd_tile_rips), 0)

        # Past max delay + dur (6.0 + 0.066 + 0.42 = 6.486s) -> all rip records cleaned up
        self.app.render_frame(6.60)
        self.assertEqual(len(self.app._gd_tile_rips), 0)

    def test_gd_graceful_pulse_afterglow_finish_and_prune(self) -> None:
        import ui_gd_render as gd_gfx

        self.app.local_player_id = "p1"
        path_flat = [3, 5, 4, 5, 5, 5, 6, 5]  # 4 pts (indices 0..3)
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,  # 3.0 tiles/s
                    "pois": [],
                    "ally_tiles": [],
                    "enemy_tiles": [[3, 5], [4, 5], [5, 5]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "P1", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"pulses": [[42, 0.90, path_flat]]},
                },
            },
            now=10.0,
        )
        # Pulse 42 finishes at t=10.10 -> (6,5) infected and pulse 42 disappears from active gd["pulses"]
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 100,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"enemy_added": [[6, 5]], "pulses": []},
            },
            now=10.10,
        )
        self.assertEqual(len(self.app._gd_fading_pulses), 1)
        self.assertEqual(self.app._gd_fading_pulses[0]["pid"], 42)

        # Right after finish (t=10.15): final tile (6,5) still glows brightly with rolling afterglow
        self.app.render_frame(10.15)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 10) for i in range(11)]
        tip_px = self.app.surface.get_at((bx + edges[6] + 6, by + edges[5] + 6))[:3]
        self.assertGreater(tip_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 50)

        # Once head_f > (num_pts - 1) + 3.05 (at 3.0 tiles/s, +1.2s advances +3.6 tiles) -> pruned & returns to base green
        self.app.render_frame(11.40)
        self.assertEqual(len(self.app._gd_fading_pulses), 0)
        cooled_px = self.app.surface.get_at((bx + edges[6] + 6, by + edges[5] + 6))[:3]
        self.assertEqual(cooled_px, gd_gfx.GD_ENEMY_GREEN_BASE)

    def test_gd_dev_mode_stats_console_toggle_hotkeys_checkboxes_and_no_lmb_shoot(self) -> None:
        import pygame

        shoots: list[str | None] = []

        class StubGDClient:
            def send_shoot(self, direction: str | None = None) -> None:
                shoots.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "P1", "slot": 0, "x": 5, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=1.0,
        )

        # 1. Hidden when dev_mode=False and no dev_stats
        self.app.render_frame(1.1)
        self.assertIsNone(next((c for c in self.app.controls if c.cid == "btn_dev_console"), None))
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F3, mod=0, unicode=""), now=1.2)
        self.assertFalse(self.app._dev_console_open)

        # 2. Visible when dev_mode=True + live dev_stats payload
        self.app.dev_mode = True
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 500,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
                "dev_stats": {
                    "atk_pct": 40,
                    "cap_pct": 60,
                    "enemy_level": 3,
                    "enemy_level_min": 1,
                    "max_enemy_level": 5,
                    "enemy_poi_levels": [1, 2, 3],
                    "last_stray_batch": 4,
                    "next_stray_sec": 8.2,
                    "enemy_poi_units": 6,
                    "enemy_poi_cap": 15,
                    "stray_units": 4,
                    "stray_cap": 50,
                    "ally_units": 5,
                    "ally_poi_cap": 10,
                    "ally_buy_cap": 10,
                    "pulse_rate": 1.5,
                    "pulse_speed": 3.0,
                    "active_pulses": 2,
                    "next_enemy_poi_spawn": 4.3,
                    "next_ally_poi_spawn": 5.1,
                    "enemy_tile_pct": 22.4,
                    "ally_tile_pct": 14.8,
                    "yellow_pool_rate": 6.5,
                    "next_red_coin_sec": 12.0,
                    "tick_ms": 1.25,
                    "maze_kind": "V2-ASYM",
                },
            },
            now=1.5,
        )

        # Collapsed pinned readout shows only the 4 default checked stats
        drawn_texts: list[str] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            drawn_texts.append(text)
            return orig_draw_text(text, *args, **kwargs)

        self.app._draw_text = _cap  # type: ignore[method-assign]
        self.app.render_frame(1.6)
        dev_btn = next((c for c in self.app.controls if c.cid == "btn_dev_console"), None)
        self.assertIsNotNone(dev_btn)
        joined = "\n".join(drawn_texts)
        self.assertIn("ATK 40% / CAP 60%", joined)
        self.assertIn("L1-L3/5 (3P)", joined)
        self.assertIn("LAST 4 | NEXT 8.2s", joined)
        self.assertIn("POI 6/15 | STR 4/50", joined)
        self.assertNotIn("1.25ms | V2-ASYM", joined)

        # Verify single-level, zero-level, and V2-ASYM formatter cases directly
        self.assertEqual(
            ui_app._format_gd_dev_stat("enemy_lvl", {"enemy_level": 0, "enemy_level_min": 0, "max_enemy_level": 5, "enemy_poi_levels": []}),
            "NONE",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat("enemy_lvl", {"enemy_level": 2, "enemy_level_min": 2, "max_enemy_level": 5, "enemy_poi_levels": [2, 2]}),
            "L2/5 (2P)",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat("enemy_lvl", {"enemy_level": None, "enemy_level_min": None, "max_enemy_level": None, "enemy_poi_levels": None}),
            "NONE",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat("enemy_lvl", {"enemy_level": 2, "enemy_level_min": None, "max_enemy_level": None, "enemy_poi_levels": [2]}),
            "L2/5 (1P)",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat("server_perf", {"tick_ms": 1.25, "maze_kind": "V2-EXP"}),
            "1.25ms | V2-EXP",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat("ally_units", {"ally_units": 12, "ally_poi_cap": 10, "ally_buy_cap": 0}),
            "12/10 (UNL)",
        )

        # 3. F3 and backquote toggle drawer open/closed; button toggles too
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F3, mod=0, unicode=""), now=1.7)
        self.assertTrue(self.app._dev_console_open)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_BACKQUOTE, mod=0, unicode="`"), now=1.8)
        self.assertFalse(self.app._dev_console_open)
        assert dev_btn is not None
        self.app._handle_mouse_click(dev_btn.rect.center, now=1.9)
        self.assertTrue(self.app._dev_console_open)
        self.assertEqual(shoots, [])

        # 4. Open drawer renders all 10 checkboxes + ALL/NONE, and fits cleanly above left HUD at 1280x720, 1120x820, and 840x640
        for w, h in ((1280, 720), (1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app.render_frame(2.0)
            cids = {c.cid for c in self.app.controls}
            self.assertIn("btn_dev_all", cids)
            self.assertIn("btn_dev_none", cids)
            for key in ("atk_cap", "enemy_lvl", "stray_wave", "enemy_units", "ally_units", "pulses", "poi_timers", "coverage", "economy", "server_perf"):
                self.assertIn(f"btn_dev_stat_{key}", cids)
            self.assertLessEqual(self.app._last_dev_panel_rect.bottom, self.app._last_gd_hearts_top, f"Dev panel overlaps left HUD at {w}x{h}")

        # 5. Clicking checkbox, ALL, NONE, or empty interior of open panel does NOT trigger LMB shoot
        pulse_cb = next(c for c in self.app.controls if c.cid == "btn_dev_stat_pulses")
        self.assertFalse(self.app._dev_stat_toggles["pulses"])
        self.app._handle_mouse_click(pulse_cb.rect.center, now=2.1)
        self.assertTrue(self.app._dev_stat_toggles["pulses"])
        # Click empty interior corner inside _last_dev_panel_rect
        self.app._handle_mouse_click((self.app._last_dev_panel_rect.left + 2, self.app._last_dev_panel_rect.top + 2), now=2.2)
        self.assertEqual(shoots, [])
        self.assertFalse(self.app._lmb_shoot_held)

        all_btn = next(c for c in self.app.controls if c.cid == "btn_dev_all")
        self.app._handle_mouse_click(all_btn.rect.center, now=2.3)
        self.assertTrue(all(self.app._dev_stat_toggles.values()))

        none_btn = next(c for c in self.app.controls if c.cid == "btn_dev_none")
        self.app._handle_mouse_click(none_btn.rect.center, now=2.4)
        self.assertFalse(any(self.app._dev_stat_toggles.values()))
        self.assertEqual(shoots, [])

    def test_lobby_dev_maze_gen_v1_v2_toggle_visibility_and_layout(self) -> None:
        import pygame

        sent_updates: list[dict] = []

        class StubHostClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_updates.append(dict(settings))

            def close(self) -> None:
                pass

        self.app.client = StubHostClient()
        self.app.is_host = True
        self.app.local_player_id = "p1"
        players = [
            {"player_id": "p1", "username": "Host", "slot": 0, "is_host": True},
            {"player_id": "p2", "username": "Guest", "slot": 1, "is_host": False},
        ]

        # 1. Hidden when dev_mode is False
        self.app.dev_mode = False
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-mg-test-ABCDEF1234567890",
                "players": players,
                "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES}),
                "dev_mode": False,
            }
        )
        self.app.render_frame(1.0)
        cids_non_dev = {c.cid for c in self.app.controls}
        self.assertNotIn("btn_maze_gen_v1", cids_non_dev)
        self.assertNotIn("btn_maze_gen_v2", cids_non_dev)

        # 2. Visible when dev_mode=True in Tiles Coloring (with all dev rows expanded) & Escape Master, zero overlap at 840x640 & 1280x720
        self.app.dev_mode = True
        full_dev_tiles = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_TILES,
                "grid_size": 30,
                "density_mode": protocol.DENSITY_CUSTOM,
                "custom_density": 45,
                "duration_sec": 180,
                "respawn_fruits": True,
                "respawn_interval_sec": 20,
                "fruits_per_wave": 3,
                "maze_gen": protocol.MAZE_GEN_V1,
            },
            dev_mode=True,
        )
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-mg-test-ABCDEF1234567890",
                "players": players,
                "settings": full_dev_tiles,
                "dev_mode": True,
            }
        )
        for w, h in ((840, 640), (1280, 720)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app._lobby_settings_scroll_y = 0.0
            self.app.render_frame(1.2)
            # Scroll down if Match Settings overflows vertically so MAZE GEN is visible
            if next((c for c in self.app.controls if c.cid == "btn_maze_gen_v1"), None) is None and self.app._lobby_settings_scroll_max > 0:
                self.app._scroll_lobby_settings(self.app._lobby_settings_scroll_max * 0.5)
                self.app.render_frame(1.25)
            v1_btn = next((c for c in self.app.controls if c.cid == "btn_maze_gen_v1"), None)
            v2_btn = next((c for c in self.app.controls if c.cid == "btn_maze_gen_v2"), None)
            self.assertIsNotNone(v1_btn, f"Missing btn_maze_gen_v1 at {w}x{h}")
            self.assertIsNotNone(v2_btn, f"Missing btn_maze_gen_v2 at {w}x{h}")
            assert v1_btn is not None and v2_btn is not None
            self.assertFalse(v1_btn.rect.colliderect(v2_btn.rect))
            settings_ctrls = [c for c in self.app.controls if c.cid.startswith("set_") or c.cid.startswith("btn_maze_gen_")]
            for i, c1 in enumerate(settings_ctrls):
                self.assertLessEqual(c1.rect.bottom, h - 80, f"{c1.cid} overflows settings panel at {w}x{h}")
                for c2 in settings_ctrls[i + 1 :]:
                    self.assertFalse(c1.rect.colliderect(c2.rect), f"{c1.cid} overlaps {c2.cid} at {w}x{h}")

        # 3. Clicking [ V2 ] sends UPDATE_SETTINGS with maze_gen="V2"
        v2_btn = next(c for c in self.app.controls if c.cid == "btn_maze_gen_v2")
        self.app._handle_mouse_click(v2_btn.rect.center, now=1.4)
        self.assertEqual(self.app.lobby_settings["maze_gen"], protocol.MAZE_GEN_V2)
        self.assertEqual(sent_updates[-1]["maze_gen"], protocol.MAZE_GEN_V2)

        # 4. Visible in Escape Master AND Ground Defense (all 3 playable modes) with zero overlap at 840x640 & 1280x720
        for target_gm in (protocol.MODE_ESCAPE, protocol.MODE_GROUND):
            self.app._update_setting(gamemode=target_gm)
            for w, h in ((840, 640), (1280, 720)):
                self.app.win_w, self.app.win_h = w, h
                self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
                self.app._lobby_settings_scroll_y = 0.0
                self.app.render_frame(1.6)
                if "btn_maze_gen_v1" not in {c.cid for c in self.app.controls} and self.app._lobby_settings_scroll_max > 0:
                    self.app._scroll_lobby_settings(self.app._lobby_settings_scroll_max)
                    self.app.render_frame(1.65)
                cids_gm = {c.cid for c in self.app.controls}
                self.assertIn("btn_maze_gen_v1", cids_gm, f"Missing btn_maze_gen_v1 in {target_gm} at {w}x{h}")
                self.assertIn("btn_maze_gen_v2", cids_gm, f"Missing btn_maze_gen_v2 in {target_gm} at {w}x{h}")
                settings_ctrls = [c for c in self.app.controls if c.cid.startswith("set_") or c.cid.startswith("btn_maze_gen_")]
                for i, c1 in enumerate(settings_ctrls):
                    self.assertLessEqual(c1.rect.bottom, h - 80, f"{c1.cid} overflows in {target_gm} at {w}x{h}")
                    for c2 in settings_ctrls[i + 1 :]:
                        self.assertFalse(c1.rect.colliderect(c2.rect), f"{c1.cid} overlaps {c2.cid} in {target_gm} at {w}x{h}")

        # Ground Defense directly accepts V1 and V2 in Dev Mode
        self.app._update_setting(maze_gen=protocol.MAZE_GEN_V1)
        self.assertEqual(self.app.lobby_settings["maze_gen"], protocol.MAZE_GEN_V1)
        self.app._update_setting(maze_gen=protocol.MAZE_GEN_V2)
        self.assertEqual(self.app.lobby_settings["maze_gen"], protocol.MAZE_GEN_V2)

    def test_f11_fullscreen_toggle_across_screens_and_text_input_isolation(self) -> None:
        import pygame

        f11_evt = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0, unicode="")

        # Initial windowed state
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual(self.app._windowed_size, (1120, 820))

        # 1. TITLE with text input focused: toggles fullscreen without inserting stray text or touching DEVELOPER buffer
        self.app.screen = "TITLE"
        self.app.focused_id = "input_username"
        self.app.username_input = "Hero"
        self.app._secret_buffer = "DEV"
        self.app._handle_keydown(f11_evt, now=1.0)
        self.assertTrue(self.app._is_fullscreen)
        self.assertEqual(self.app._windowed_size, (1120, 820))
        self.assertTrue(bool(self.app.surface.get_flags() & pygame.FULLSCREEN))
        self.assertEqual(self.app.username_input, "Hero")
        self.assertEqual(self.app._secret_buffer, "DEV")
        self.assertGreaterEqual(self.app.win_w, 840)
        self.assertGreaterEqual(self.app.win_h, 640)
        self.app.render_frame(1.1)

        # Toggle back to windowed: restores exact saved _windowed_size with pygame.RESIZABLE
        self.app._handle_keydown(f11_evt, now=1.2)
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual((self.app.win_w, self.app.win_h), (1120, 820))
        self.assertEqual(self.app.surface.get_size(), (1120, 820))
        self.assertTrue(bool(self.app.surface.get_flags() & pygame.RESIZABLE))
        self.assertFalse(bool(self.app.surface.get_flags() & pygame.FULLSCREEN))

        # 2. Custom windowed resize via VIDEORESIZE is preserved across F11 enter + exit
        pygame.event.clear()
        pygame.event.post(pygame.event.Event(pygame.VIDEORESIZE, w=1280, h=760))
        self.app._process_pygame_events(now=1.3)
        self.assertEqual((self.app.win_w, self.app.win_h), (1280, 760))
        self.assertEqual(self.app._windowed_size, (1280, 760))

        # 3. LOBBY screen F11 toggle + render
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB1-fs-test-ABCDEF1234567890",
                "players": [
                    {"player_id": "p1", "username": "Host", "slot": 0, "is_host": True},
                    {"player_id": "p2", "username": "Guest", "slot": 1, "is_host": False},
                ],
                "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_GROUND}),
                "dev_mode": False,
            }
        )
        self.app._handle_keydown(f11_evt, now=2.0)
        self.assertTrue(self.app._is_fullscreen)
        self.assertEqual(self.app._windowed_size, (1280, 760))
        self.app.render_frame(2.1)

        # 4. In-Game (Tiles Coloring & Ground Defense) F11 toggle + cache invalidation + render
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [[0, 0, 0]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 118.0,
                    "elapsed_ms": 2000,
                    "players": [
                        {"player_id": "p1", "username": "Host", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 99,
                    "events": [],
                },
            },
            now=3.0,
        )
        self.app.render_frame(3.1)
        self.assertIsNotNone(self.app._wall_cache_surf)
        self.assertIsNotNone(self.app._painted_cache_surf)

        # Exit fullscreen in-game -> caches invalidated and custom windowed size (1280, 760) restored
        self.app._handle_keydown(f11_evt, now=3.2)
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual((self.app.win_w, self.app.win_h), (1280, 760))
        self.assertEqual(self.app.surface.get_size(), (1280, 760))
        self.assertIsNone(self.app._wall_cache_surf)
        self.assertIsNone(self.app._painted_cache_surf)
        self.app.render_frame(3.3)
        self.assertIsNotNone(self.app._wall_cache_surf)
        self.assertIsNotNone(self.app._painted_cache_surf)

        # 5. LEADERBOARD (Game Over) F11 toggle + render
        self.app.game_over_data = {
            "type": "GAME_OVER",
            "gamemode": protocol.MODE_TILES,
            "reason": "TIME_UP",
            "leaderboard": [
                {"rank": 1, "player_id": "p1", "username": "Host", "slot": 0, "score": 10, "escaped": False, "escape_ms": None},
            ],
        }
        self.app.screen = "LEADERBOARD"
        self.app._handle_keydown(f11_evt, now=4.0)
        self.assertTrue(self.app._is_fullscreen)
        self.app.render_frame(4.1)

    def test_videoresize_in_fullscreen_does_not_clobber_windowed_size_or_exit_fullscreen(self) -> None:
        import pygame

        f11_evt = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0, unicode="")
        self.app._handle_keydown(f11_evt, now=1.0)
        self.assertTrue(self.app._is_fullscreen)
        saved_windowed = self.app._windowed_size
        fs_size = (self.app.win_w, self.app.win_h)
        self.assertEqual(saved_windowed, (1120, 820))

        # Simulate transitional / stray VIDEORESIZE while in fullscreen
        pygame.event.clear()
        pygame.event.post(pygame.event.Event(pygame.VIDEORESIZE, w=900, h=700))
        self.app._process_pygame_events(now=1.1)

        self.assertTrue(self.app._is_fullscreen)
        self.assertTrue(bool(self.app.surface.get_flags() & pygame.FULLSCREEN))
        self.assertEqual(self.app._windowed_size, saved_windowed)
        self.assertEqual((self.app.win_w, self.app.win_h), fs_size)

        # Exiting fullscreen still restores the original (1120, 820) size
        self.app._handle_keydown(f11_evt, now=1.2)
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual((self.app.win_w, self.app.win_h), (1120, 820))
        self.assertEqual(self.app.surface.get_size(), (1120, 820))
        self.assertTrue(bool(self.app.surface.get_flags() & pygame.RESIZABLE))

    def test_fullscreen_high_resolution_ground_defense_layout_and_mouse_aim(self) -> None:
        import pygame

        aims: list[str] = []

        class StubClient:
            def send_aim(self, direction: str) -> None:
                aims.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 25,
                "walls": [[0] * 25 for _ in range(25)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "gd_difficulty": protocol.GD_DIFF_MEDIUM,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 1000,
                    "players": [
                        {"player_id": "p1", "username": "Alpha", "slot": 0, "x": 12, "y": 12, "hp": 80, "lives": 2, "yellow_coins": 5, "red_coins": 1, "knocked_out": False, "aim_dir": "RIGHT", "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                        {"player_id": "p2", "username": "Bravo", "slot": 1, "x": 10, "y": 10, "hp": 100, "lives": 2, "yellow_coins": 2, "red_coins": 0, "knocked_out": False, "aim_dir": "UP", "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "pois": [{"id": 1, "x": 5, "y": 5, "owner": "ALLY", "level": 1}],
                        "ally_tiles": [[5, 5], [6, 5]],
                        "enemy_tiles": [[20, 20]],
                    },
                },
            },
            now=1.0,
        )

        # Render in fullscreen at 1920x1080 and 2560x1440 (simulating desktop monitors)
        for fw, fh in ((1920, 1080), (2560, 1440)):
            self.app._is_fullscreen = True
            self.app.win_w, self.app.win_h = fw, fh
            self.app.surface = pygame.Surface((fw, fh))
            self.app._invalidate_render_caches()
            self.app.render_frame(1.5)
            bx, by, board_px = self.app._last_board_rect
            board_rect = pygame.Rect(bx, by, board_px, board_px)
            self.assertGreater(board_px, 800)
            self.assertFalse(self.app._last_gd_hp_bar_rect.colliderect(board_rect))
            self.assertFalse(self.app._last_gd_squad_rect.colliderect(board_rect))
            self.assertFalse(self.app._last_gd_medkit_rect.colliderect(board_rect))
            self.assertFalse(self.app._last_gd_ally_btn_rect.colliderect(board_rect))
            self.assertIsNotNone(self.app._gd_ally_cache_surf)
            self.assertIsNotNone(self.app._wall_cache_surf)

            # Mouse aim relative to fullscreen board center maps accurately
            aims.clear()
            self.app._gd_local_aim_dir = "RIGHT"
            p_cx = bx + board_px // 2
            p_cy = by + board_px // 2
            self.app._handle_mouse_motion((p_cx, p_cy - 180), now=2.0)
            self.assertEqual(self.app._gd_local_aim_dir, "UP")
            self.assertEqual(aims, ["UP"])

    def test_fullscreen_error_fallback_and_clamped_long_toast_at_840x640(self) -> None:
        from unittest import mock
        import pygame

        # 1. Entering fullscreen when pygame.display.set_mode raises pygame.error stays windowed without desync
        orig_size = self.app.surface.get_size()
        with mock.patch("pygame.display.set_mode", side_effect=pygame.error("driver failure")):
            self.app._toggle_fullscreen()
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual((self.app.win_w, self.app.win_h), orig_size)
        self.assertEqual(self.app.surface.get_size(), orig_size)

        # 2. Tiny fullscreen surface (< 840x640) retries with desktop fallback size; if still tiny, aborts cleanly
        tiny_surf = pygame.Surface((640, 480))
        desktop_surf = pygame.Surface((1920, 1080))
        calls: list[tuple[tuple[int, int], int]] = []

        def _tiny_then_desktop(size, flags=0):
            calls.append((size, flags))
            return tiny_surf if size == (0, 0) else desktop_surf

        with mock.patch("pygame.display.get_desktop_sizes", return_value=[(1920, 1080)]), mock.patch(
            "pygame.display.set_mode", side_effect=_tiny_then_desktop
        ):
            self.app._toggle_fullscreen()
        self.assertTrue(self.app._is_fullscreen)
        self.assertEqual(calls[-1][0], (1920, 1080))
        self.assertEqual((self.app.win_w, self.app.win_h), (1920, 1080))

        # Exiting fullscreen when set_mode raises pygame.error does not crash
        with mock.patch("pygame.display.set_mode", side_effect=pygame.error("exit failure")):
            self.app._toggle_fullscreen()
        self.assertTrue(self.app._is_fullscreen)

        # Restore windowed state and verify tiny-retry failure aborts cleanly without desyncing win_w/win_h
        self.app._is_fullscreen = False
        self.app.surface = pygame.display.set_mode((1120, 820), pygame.RESIZABLE)
        self.app.win_w, self.app.win_h = self.app.surface.get_size()
        restored_surf = pygame.Surface((1120, 820))

        def _always_tiny_fs(size, flags=0):
            if flags & pygame.FULLSCREEN:
                return tiny_surf
            return restored_surf

        with mock.patch("pygame.display.set_mode", side_effect=_always_tiny_fs):
            self.app._toggle_fullscreen()
        self.assertFalse(self.app._is_fullscreen)
        self.assertEqual((self.app.win_w, self.app.win_h), self.app.surface.get_size())

        # 3. Long toast at 840x640 is clamped within window width and passes max_width
        self.app.win_w, self.app.win_h = 840, 640
        self.app.surface = pygame.display.set_mode((840, 640), pygame.RESIZABLE)
        self.app.status_toast = "TUNNEL_CLOSED: Cloudflare Relay unexpectedly disconnected — switch to LOCAL / LAN code or restart host room immediately"
        self.app.status_toast_until = 10.0

        toast_rects: list[pygame.Rect] = []
        orig_draw_text = self.app._draw_text

        def _spy_draw_text(text: str, *args, **kwargs):
            r = orig_draw_text(text, *args, **kwargs)
            if text.startswith("[!] TUNNEL_CLOSED"):
                self.assertIsNotNone(kwargs.get("max_width"))
                self.assertLessEqual(int(kwargs["max_width"]), 840 - 24 - 16)
                toast_rects.append(r)
            return r

        self.app._draw_text = _spy_draw_text  # type: ignore[method-assign]
        self.app.render_frame(5.0)
        self.assertEqual(len(toast_rects), 1)
        self.assertGreaterEqual(toast_rects[0].left, 12)
        self.assertLessEqual(toast_rects[0].right, 828)

    def test_gd_red_coin_blink_warning_and_solid_legacy_rendering(self) -> None:
        self.app.is_host = True
        self.app.local_player_id = "p1"
        n = 15
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "gd_difficulty": protocol.GD_DIFF_MEDIUM,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 1000,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Alpha",
                            "slot": 0,
                            "x": 0,
                            "y": 0,
                            "hp": 100,
                            "lives": 2,
                            "yellow_coins": 0,
                            "red_coins": 0,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "pois": [],
                        "ally_tiles": [],
                        "enemy_tiles": [],
                        "red_coins": [
                            [1, 3, 5, 1],  # blinking warning coin (60s-63s)
                            [2, 7, 5, 0],  # solid non-blinking coin
                            [3, 11, 5],    # legacy 3-element coin
                        ],
                    },
                },
            },
            now=10.0,
        )

        # Render blink-ON phase (int(floor(10.02 * 10)) == 100 -> even -> visible flash)
        self.app.render_frame(10.02)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / n) for i in range(n + 1)]

        def _coin_center_rgb(gx: int, gy: int) -> tuple[int, int, int]:
            cx = bx + (edges[gx] + edges[gx + 1]) // 2
            cy = by + (edges[gy] + edges[gy + 1]) // 2
            return self.app.surface.get_at((cx, cy))[:3]

        blink_on_px = _coin_center_rgb(3, 5)
        solid_on_px = _coin_center_rgb(7, 5)
        legacy_on_px = _coin_center_rgb(11, 5)
        self.assertNotEqual(blink_on_px, ui_app.FLOOR_BG)
        self.assertNotEqual(solid_on_px, ui_app.FLOOR_BG)
        self.assertEqual(solid_on_px, legacy_on_px)
        self.assertNotEqual(blink_on_px, solid_on_px)

        # Render blink-OFF phase (int(floor(10.12 * 10)) == 101 -> odd -> hidden)
        self.app.render_frame(10.12)
        blink_off_px = _coin_center_rgb(3, 5)
        solid_off_px = _coin_center_rgb(7, 5)
        legacy_off_px = _coin_center_rgb(11, 5)
        self.assertEqual(blink_off_px, ui_app.FLOOR_BG)
        self.assertEqual(solid_off_px, solid_on_px)
        self.assertEqual(legacy_off_px, legacy_on_px)

        # Next blink-ON cycle (int(floor(10.22 * 10)) == 102 -> even -> visible again)
        self.app.render_frame(10.22)
        self.assertEqual(_coin_center_rgb(3, 5), blink_on_px)

    def test_gd_dev_console_pulses_cap_cd_and_global_spawn_timers(self) -> None:
        # 1. New pulse_cap / pulse_cd telemetry formatting across difficulty tiers
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "pulses",
                {"pulse_cap": 2, "pulse_cd": 0.75, "pulse_speed": 2.5, "active_pulses": 1},
            ),
            "CAP 2 \u00b7 0.75s @ 2.5 | ACT 1",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "pulses",
                {"pulse_cap": 3, "pulse_cd": 0.5, "pulse_speed": 4.0, "active_pulses": 3},
            ),
            "CAP 3 \u00b7 0.5s @ 4 | ACT 3",
        )
        # Fallback to legacy pulse_rate format when pulse_cap/pulse_cd are absent
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "pulses",
                {"pulse_rate": 1.5, "pulse_speed": 3.0, "active_pulses": 2},
            ),
            "1.5/s @ 3 | ACT 2",
        )

        # 2. Global enemy_next_spawn / ally_next_spawn timers + legacy fallback
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "poi_timers",
                {"enemy_next_spawn": 7.4, "ally_next_spawn": 12.0},
            ),
            "E 7.4s | A 12.0s",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "poi_timers",
                {"next_enemy_poi_spawn": 4.3, "next_ally_poi_spawn": 5.1},
            ),
            "E 4.3s | A 5.1s",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "poi_timers",
                {
                    "enemy_next_spawn": 6.2,
                    "ally_next_spawn": 9.8,
                    "next_enemy_poi_spawn": 1.1,
                    "next_ally_poi_spawn": 2.2,
                },
            ),
            "E 6.2s | A 9.8s",
        )

        # 3. End-to-end render in open Dev Console drawer renders new strings cleanly
        self.app.dev_mode = True
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 15,
                "walls": [[0] * 15 for _ in range(15)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 1000,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Host",
                            "slot": 0,
                            "x": 7,
                            "y": 7,
                            "hp": 100,
                            "lives": 3,
                            "yellow_coins": 10,
                            "red_coins": 0,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                    "dev_stats": {
                        "pulse_cap": 2,
                        "pulse_cd": 0.75,
                        "pulse_speed": 2.5,
                        "active_pulses": 1,
                        "enemy_next_spawn": 7.4,
                        "ally_next_spawn": 12.0,
                    },
                },
            },
            now=1.0,
        )
        self.app._dev_console_open = True
        drawn_texts: list[str] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            drawn_texts.append(text)
            return orig_draw_text(text, *args, **kwargs)

        self.app._draw_text = _cap  # type: ignore[method-assign]
        self.app.render_frame(1.1)
        self.assertIn("CAP 2 \u00b7 0.75s @ 2.5 | ACT 1", drawn_texts)
        self.assertIn("E 7.4s | A 12.0s", drawn_texts)

    def test_mb2_relay_title_lobby_badges_copy_join_and_840x640_bounds(self) -> None:
        import pygame

        # 1. Title screen at 840x640: Host card copy, MB2-XXXXXX placeholder, error banners, no overflow
        self.app.win_w, self.app.win_h = 840, 640
        self.app.surface = pygame.display.set_mode((840, 640), pygame.RESIZABLE)
        self.app.focused_id = "input_username"  # keep input_room_code unfocused so placeholder renders
        self.app.room_code_input = ""
        self.app.error_text = "ROOM_NOT_FOUND: Room MB2-7K9P2Q was not found on relay."

        drawn: list[tuple[str, pygame.Rect]] = []
        orig_draw_text = self.app._draw_text

        def _spy(text: str, *args, **kwargs):
            r = orig_draw_text(text, *args, **kwargs)
            drawn.append((text, r))
            return r

        self.app._draw_text = _spy  # type: ignore[method-assign]
        self.app.render_frame(1.0)

        texts = [t for t, _ in drawn]
        joined_lower = "\n".join(texts).lower()
        self.assertNotIn("cloudflared", joined_lower)
        self.assertNotIn("quick tunnel", joined_lower)
        self.assertIn("Spawns local server +", texts)
        self.assertIn("short MB2 room code", texts)
        self.assertIn("(Cloudflare Relay).", texts)
        self.assertIn("MB2-XXXXXX", texts)
        self.assertTrue(any("ROOM_NOT_FOUND" in t for t in texts))

        # Verify Host card copy fits inside 840x640 host panel and never overlaps btn_host
        host_btn = next(c for c in self.app.controls if c.cid == "btn_host")
        for label in ("Spawns local server +", "short MB2 room code", "(Cloudflare Relay)."):
            rect = next(r for t, r in drawn if t == label)
            self.assertGreaterEqual(rect.left, host_btn.rect.left)
            self.assertLessEqual(rect.right, host_btn.rect.right)
            self.assertLess(rect.bottom, host_btn.rect.top)

        # Verify error banner text stays inside 840x640 window
        err_rect = next(r for t, r in drawn if "ROOM_NOT_FOUND" in t)
        self.assertGreaterEqual(err_rect.left, 24)
        self.assertLessEqual(err_rect.right, 816)

        # 2. Joining with MB2-, MB1-, and MBL- sets tunnel_active accurately via worker queue
        for code, expected_tunnel in (
            ("MB2-7K9P2Q", True),
            ("MB1-calm-fox-ABCDEF1234567890", True),
            ("MBL-127.0.0.1:8765-ABCDEF1234567890", False),
        ):
            self.app._op_seq += 1
            self.app._worker_queue.put((self.app._op_seq, "JOIN_OK", (None, code, {})))
            self.app._drain_worker_queue()
            self.assertEqual(self.app.room_code, code)
            self.assertEqual(self.app.tunnel_active, expected_tunnel)
            self.assertEqual(self.app.screen, "LOBBY")

        # 3. Lobby screen at 840x640: relay active (MB2-7K9P2Q) + copy button
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB2-7K9P2Q",
                "local_room_code": "MBL-127.0.0.1:8765-ABCDEF1234567890",
                "tunnel_active": True,
                "players": [{"player_id": "p1", "username": "Host", "slot": 0, "is_host": True}],
                "settings": protocol.default_lobby_settings(),
                "dev_mode": False,
            }
        )
        drawn.clear()
        self.app.render_frame(2.0)
        texts = [t for t, _ in drawn]
        self.assertIn("MB2-7K9P2Q", texts)
        self.assertIn("[ PUBLIC RELAY ACTIVE ]", texts)
        self.assertNotIn("cloudflared", "\n".join(texts).lower())

        code_rect = next(r for t, r in drawn if t == "MB2-7K9P2Q")
        pill_rect = next(r for t, r in drawn if t == "[ PUBLIC RELAY ACTIVE ]")
        copy_btn = next(c for c in self.app.controls if c.cid == "btn_copy_code")
        self.assertLess(code_rect.right, pill_rect.left)
        self.assertFalse(code_rect.colliderect(copy_btn.rect))

        # Clicking copy button copies MB2-7K9P2Q to clipboard
        self.app._handle_mouse_click(copy_btn.rect.center)
        self.assertEqual(ui_app.clipboard_get(), "MB2-7K9P2Q")

        # 4. Lobby screen at 840x640: relay offline fallback (MBL-...) badge + no overlap
        fallback_code = "MBL-192.168.1.42:8765-ABCDEF1234567890"
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": fallback_code,
                "local_room_code": fallback_code,
                "tunnel_active": False,
                "players": [{"player_id": "p1", "username": "Host", "slot": 0, "is_host": True}],
                "settings": protocol.default_lobby_settings(),
                "dev_mode": False,
            }
        )
        drawn.clear()
        self.app.render_frame(3.0)
        texts = [t for t, _ in drawn]
        self.assertIn("[ LOCAL LAN ONLY (RELAY OFFLINE) ]", texts)
        self.assertNotIn("cloudflared", "\n".join(texts).lower())

        fb_code_rect = next(r for t, r in drawn if t.startswith("MBL-192.168."))
        fb_pill_rect = next(r for t, r in drawn if t == "[ LOCAL LAN ONLY (RELAY OFFLINE) ]")
        fb_copy_btn = next(c for c in self.app.controls if c.cid == "btn_copy_code")
        self.assertLess(fb_code_rect.right, fb_pill_rect.left)
        self.assertFalse(fb_code_rect.colliderect(fb_copy_btn.rect))

    def test_v140_gd_hazard_stripes_tile_grow_assassin_star_and_sfx(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        played: list[str] = []
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        n = 12
        walls = [[0] * n for _ in range(n)]
        # Wall running through 3x3 POI zone at (2, 2) on cell (1, 2) (clear of center flag/bar)
        walls[2][1] |= protocol.WALL_UP
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {"id": 0, "x": 2, "y": 2, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        {"id": 1, "x": 8, "y": 2, "span": 3, "is_center": False, "owner": "NEUTRAL", "hp": 100.0, "capture_progress": 50.0, "capturing_team": "ENEMY"},
                    ],
                    "ally_tiles": [],
                    "enemy_tiles": [[5, 8]],  # initial enemy tile -> must NOT animate grow!
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Host", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"units": []},
                },
            },
            now=10.0,
        )
        # Initial GAME_START enemy tiles must NOT trigger tile-grow
        self.assertEqual(self.app._gd_tile_grow, {})
        played.clear()

        # ASSASSIN_SPAWNED targeting a DIFFERENT player must stay SILENT locally
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 150,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [{"kind": "ASSASSIN_SPAWNED", "poi_id": 1, "target_poi_id": 0, "target_player_id": "p2"}],
                "gd": {},
            },
            now=10.8,
        )
        self.assertNotIn("assassin_spawn", played)

        # STATE_UPDATE adds new enemy tile (6, 8), spawns Enemy Assassin (u[8] == 1) at (6, 5), and emits ASSASSIN_SPAWNED for local player p1
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [{"kind": "ASSASSIN_SPAWNED", "poi_id": 1, "target_poi_id": 0, "target_player_id": "p1"}],
                "gd": {
                    "enemy_added": [[6, 8]],
                    "units": [[901, 1, 2, 6, 5, 6, 5, 2.5, protocol.GD_UNIT_KIND_ASSASSIN]],
                },
            },
            now=11.0,
        )
        self.assertIn("assassin_spawn", played)
        self.assertIn((6, 8), self.app._gd_tile_grow)
        self.assertNotIn((5, 8), self.app._gd_tile_grow)
        self.assertAlmostEqual(gd_gfx.GD_ASSASSIN_INNER_SHARPNESS, 0.36, places=2)

        # Render at dt = 0.04s after tile added: growing tile (6, 8) center is green while corner stays FLOOR_BG
        self.app.render_frame(11.04)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / n) for i in range(n + 1)]
        grow_cx = bx + (edges[6] + edges[7]) // 2
        grow_cy = by + (edges[8] + edges[9]) // 2
        self.assertEqual(self.app.surface.get_at((grow_cx, grow_cy))[:3], gd_gfx.GD_ENEMY_GREEN_BASE)
        self.assertEqual(self.app.surface.get_at((bx + edges[6] + 3, by + edges[8] + 3))[:3], ui_app.FLOOR_BG)

        # Hazard-stripe POI at (2, 2): crisp white wall on top of stripes, NO bright cyan solid square border on outer rim
        wall_px = self.app.surface.get_at((bx + (edges[1] + edges[2]) // 2, by + edges[2]))[:3]
        self.assertEqual(wall_px, ui_app.WALL_WHITE)
        zone_colors_t1 = {
            self.app.surface.get_at((bx + edges[1] + dx, by + edges[1] + 8))[:3]
            for dx in range(4, min(40, edges[4] - edges[1] - 4), 2)
        }
        self.assertGreater(len(zone_colors_t1), 1, "Hazard-stripe POI should alternate colored stripes and gaps")

        # Bottom-to-top capture fill on Neutral POI (8, 2) at 50% ENEMY capture: bottom half has green tint > top half
        top_poi_g = sum(self.app.surface.get_at((bx + edges[7] + dx, by + edges[1] + 8))[1] for dx in range(6, 36, 3))
        bot_poi_g = sum(self.app.surface.get_at((bx + edges[7] + dx, by + edges[4] - 8))[1] for dx in range(6, 36, 3))
        self.assertGreater(bot_poi_g, top_poi_g, "Capturing team bottom-to-top fill should tint bottom half green")

        # Render past grow duration (0.40s) + unit spawn duration (0.583s) at t=11.70
        self.app.render_frame(11.70)
        self.assertNotIn((6, 8), self.app._gd_tile_grow)
        self.assertEqual(self.app.surface.get_at((bx + edges[6] + 3, by + edges[8] + 3))[:3], gd_gfx.GD_ENEMY_GREEN_BASE)

        # Enemy Assassin 4-pointed star at (6, 5): center is green fill (46, 204, 113) — NO white core!
        acx = bx + (edges[6] + edges[7]) // 2
        acy = by + (edges[5] + edges[6]) // 2
        self.assertEqual(self.app.surface.get_at((acx, acy))[:3], gd_gfx.GD_ASSASSIN_FILL)
        # Verify red outline exists on star cardinal spike and no pure white core pixels
        cell_px = board_px / n
        outer_r = int(round(max(4, int(round(cell_px * 0.34))) * gd_gfx.GD_ASSASSIN_SIZE_SCALE))
        spike_colors = [
            self.app.surface.get_at((acx, acy - dy))[:3]
            for dy in range(max(1, outer_r - 3), outer_r + 3)
        ]
        self.assertIn(gd_gfx.GD_ASSASSIN_RIM, spike_colors)

    def test_v140_settings_modal_tabs_rebind_persistence_audio_and_esc_isolation(self) -> None:
        import pygame

        # 1. Open Settings from Title screen via [ SETTINGS ] button
        self.app.render_frame(1.0)
        set_btn = next((c for c in self.app.controls if c.cid == "btn_settings"), None)
        self.assertIsNotNone(set_btn)
        assert set_btn is not None
        self.app._handle_mouse_click(set_btn.rect.center)
        self.assertTrue(self.app._settings_open)

        # Capture all drawn texts across all 3 tabs to verify ZERO removed clutter strings
        all_drawn: list[str] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            all_drawn.append(text)
            return orig_draw_text(text, *args, **kwargs)

        self.app._draw_text = _cap  # type: ignore[method-assign]

        # Tab 1: AUDIO — click Mute, Test SFX, verify EFFECTIVE OUTPUT readout
        self.app.render_frame(1.1)
        self.assertIn("EFFECTIVE OUTPUT: 100%", all_drawn)
        mute_btn = next(c for c in self.app.controls if c.cid == "btn_set_mute")
        self.app._handle_mouse_click(mute_btn.rect.center)
        self.app.render_frame(1.2)
        self.assertIn("EFFECTIVE OUTPUT: 0%", all_drawn)
        self.assertAlmostEqual(self.app.sfx._gain, 0.0, places=3)
        # Unmute & set master volume to 50%
        mute_btn = next(c for c in self.app.controls if c.cid == "btn_set_mute")
        self.app._handle_mouse_click(mute_btn.rect.center)
        self.app._settings_draft["audio"]["master_volume"] = 50
        test_btn = next(c for c in self.app.controls if c.cid == "btn_set_test_sfx")
        self.app._handle_mouse_click(test_btn.rect.center)
        self.assertAlmostEqual(self.app.sfx._gain, 0.5, places=3)

        # Tab 2: CONTROLS — rebind camera_mode -> C and move_up -> I, verify conflict highlight
        tab_ctrl = next(c for c in self.app.controls if c.cid == "btn_set_tab_controls")
        self.app._handle_mouse_click(tab_ctrl.rect.center)
        self.app.render_frame(1.3)
        cam_rebind = next(c for c in self.app.controls if c.cid == "btn_rebind_camera_mode")
        self.app._handle_mouse_click(cam_rebind.rect.center)
        self.assertEqual(self.app._settings_rebind_action, "camera_mode")
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c, mod=0, unicode="c"), now=1.35)
        self.assertEqual(self.app._settings_draft["controls"]["camera_mode"], "C")

        up_rebind = next(c for c in self.app.controls if c.cid == "btn_rebind_move_up")
        self.app._handle_mouse_click(up_rebind.rect.center)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_i, mod=0, unicode="i"), now=1.40)
        self.assertEqual(self.app._settings_draft["controls"]["move_up"], "I")

        # Tab 3: CAMERA & DISPLAY — select 115% font scale & smooth follow OFF
        tab_cam = next(c for c in self.app.controls if c.cid == "btn_set_tab_camera")
        self.app._handle_mouse_click(tab_cam.rect.center)
        self.app.render_frame(1.45)
        f115 = next(c for c in self.app.controls if c.cid == "btn_set_font_115")
        self.app._handle_mouse_click(f115.rect.center)
        smooth_off = next(c for c in self.app.controls if c.cid == "btn_set_smooth_off")
        self.app._handle_mouse_click(smooth_off.rect.center)
        self.app.render_frame(1.50)

        joined_upper = "\n".join(all_drawn).upper()
        for forbidden in ("DEV CONSOLE", "REAL-TIME WEB AUDIO SYNTH", "AFFECTS ARENA VIEWPORT", "SILKSCREEN 400 REGULAR"):
            self.assertNotIn(forbidden, joined_upper, f"Forbidden clutter string rendered in Settings: {forbidden!r}")

        # Apply & Back persists to settings.json
        apply_btn = next(c for c in self.app.controls if c.cid == "btn_set_apply")
        self.app._handle_mouse_click(apply_btn.rect.center)
        self.assertFalse(self.app._settings_open)
        persisted = settings_store.load_settings(self._settings_file)
        self.assertEqual(persisted["audio"]["master_volume"], 50)
        self.assertEqual(persisted["controls"]["camera_mode"], "C")
        self.assertEqual(persisted["controls"]["move_up"], "I")
        self.assertEqual(persisted["display"]["font_scale"], 115)
        self.assertFalse(persisted["camera"]["smooth_follow"])

        # 2. Verify Settings opens in Lobby and In-Game, rebound keys work live, and single ESC closes modal without leaving match!
        moves: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                moves.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.local_player_id = "p1"
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB2-7K9P2Q",
                "players": [{"player_id": "p1", "username": "Host", "slot": 0, "is_host": True}],
                "settings": protocol.default_lobby_settings(),
                "dev_mode": False,
            }
        )
        self.app.render_frame(2.0)
        self.assertIsNotNone(next((c for c in self.app.controls if c.cid == "btn_settings"), None))

        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Host", "slot": 0, "x": 5, "y": 5, "score": 1, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 99,
                    "events": [],
                },
            },
            now=3.0,
        )
        self.app.render_frame(3.1)
        # Rebound move_up='I' sends UP, rebound camera_mode='C' toggles camera mode
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_i, mod=0, unicode="i"), now=3.2)
        self.assertEqual(moves, ["UP"])
        self.assertEqual(self.app._cam_mode, "lock_player")
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c, mod=0, unicode="c"), now=3.3)
        self.assertEqual(self.app._cam_mode, "full_maze")

        # Open Settings in-game -> single ESC closes Settings WITHOUT leaving match or arming leave confirm
        set_btn = next(c for c in self.app.controls if c.cid == "btn_settings")
        self.app._handle_mouse_click(set_btn.rect.center)
        self.assertTrue(self.app._settings_open)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="\x1b"), now=3.4)
        self.assertFalse(self.app._settings_open)
        self.assertEqual(self.app.screen, "GAME")
        self.assertEqual(self.app._esc_confirm_until, 0.0)

    def test_v140_camera_zoom_player_lock_minimap_and_zoomed_mouse_aim(self) -> None:
        import pygame

        aims: list[str] = []

        class StubGDClient:
            def send_aim(self, direction: str) -> None:
                aims.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubGDClient()
        self.app.local_player_id = "p1"
        n = 20
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [{"id": 0, "x": 2, "y": 2, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}],
                    "ally_tiles": [[1, 1], [2, 1]],
                    "enemy_tiles": [[15, 15]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alpha", "slot": 0, "x": 1, "y": 1, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=5.0,
        )
        # Default 1.0x: minimap hidden, viewport equals centered board rect
        self.app.render_frame(5.0)
        self.assertEqual(self.app._last_minimap_rect.width, 0)
        bx0, by0, bpx0 = self.app._last_board_rect
        self.assertEqual(self.app._last_viewport_rect, pygame.Rect(bx0, by0, bpx0, bpx0))

        # Scroll up via MOUSEWHEEL twice (1.0 -> 1.25 -> 1.50 > 1.4x) -> full-viewport zoomed board + bottom-right minimap!
        pygame.event.clear()
        pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1))
        pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1))
        self.app._process_pygame_events(now=5.1)
        self.assertAlmostEqual(self.app._cam_zoom, 1.5, places=2)
        self.app.render_frame(5.1)
        vp = self.app._last_viewport_rect
        self.assertEqual(vp.left, 0)
        self.assertEqual(vp.width, self.app.win_w)
        self.assertEqual(vp.bottom, self.app.win_h)
        self.assertGreater(self.app._last_minimap_rect.width, 60)
        self.assertTrue(vp.contains(self.app._last_minimap_rect))
        # Minimap is at bottom-right (below SQUAD); Shop is at bottom-left beside HP bar
        self.assertGreaterEqual(self.app._last_minimap_rect.right, self.app.win_w - 20)
        self.assertGreaterEqual(self.app._last_minimap_rect.bottom, self.app.win_h - 20)
        self.assertGreaterEqual(self.app._last_minimap_rect.top, self.app._last_gd_squad_rect.bottom)
        self.assertGreater(self.app._last_gd_medkit_rect.left, self.app._last_gd_hp_bar_rect.right)
        self.assertLess(self.app._last_gd_ally_btn_rect.right, self.app.win_w // 2)

        # True Center at corner (1, 1) with zoom=2.5x: player renders at dead-center of FULL viewport!
        self.app._cam_zoom = 2.5
        self.app.render_frame(5.2)
        vp = self.app._last_viewport_rect
        draw_bx, draw_by, scaled_px, eff_z = self.app._last_cam_transform
        self.assertAlmostEqual(eff_z, 2.5, places=2)
        edges = [round(i * scaled_px / n) for i in range(n + 1)]
        p_screen_x = draw_bx + (edges[1] + edges[2]) // 2
        p_screen_y = draw_by + (edges[1] + edges[2]) // 2
        self.assertLessEqual(abs(p_screen_x - vp.centerx), 2, "True Center must place corner player at full viewport center X")
        self.assertLessEqual(abs(p_screen_y - vp.centery), 2, "True Center must place corner player at full viewport center Y")

        # Mouse aim at 2.5x zoom works relative to zoomed screen center (NOT unzoomed corner!)
        aims.clear()
        self.app._gd_local_aim_dir = "RIGHT"
        self.app._handle_mouse_motion((vp.centerx - 80, vp.centery), now=5.3)
        self.assertEqual(self.app._gd_local_aim_dir, "LEFT")
        self.assertEqual(aims, ["LEFT"])

        # Press F to toggle to full_maze -> effective zoom becomes 1.0x and minimap hides
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_f, mod=0, unicode="f"), now=5.4)
        self.assertEqual(self.app._cam_mode, "full_maze")
        self.app.render_frame(5.4)
        self.assertAlmostEqual(self.app._last_cam_transform[3], 1.0, places=2)
        self.assertEqual(self.app._last_minimap_rect.width, 0)

        # Toggle back to lock_player with F, then press 0 -> resets zoom to 1.0x
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_f, mod=0, unicode="f"), now=5.5)
        self.assertEqual(self.app._cam_mode, "lock_player")
        self.assertGreater(self.app._cam_zoom, 1.4)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_0, mod=0, unicode="0"), now=5.6)
        self.assertAlmostEqual(self.app._cam_zoom, 1.0, places=2)

    def test_v140_lobby_takeover_tiles_toggle_and_restyled_layout_at_840x640(self) -> None:
        import pygame

        sent_updates: list[dict] = []

        class StubHostClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_updates.append(dict(settings))

            def close(self) -> None:
                pass

        self.app.client = StubHostClient()
        self.app.is_host = True
        self.app.dev_mode = True
        self.app.local_player_id = "p1"
        self.app._font_scale_pct = 130  # stress-test max font scale at 840x640
        players = [
            {"player_id": "p1", "username": "HostOne", "slot": 0, "is_host": True},
            {"player_id": "p2", "username": "GuestTwo", "slot": 1, "is_host": False},
        ]
        full_tiles = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_TILES,
                "grid_size": 30,
                "density_mode": protocol.DENSITY_CUSTOM,
                "custom_density": 40,
                "duration_sec": 180,
                "respawn_fruits": True,
                "respawn_interval_sec": 20,
                "fruits_per_wave": 2,
                "takeover_tiles": False,
            },
            dev_mode=True,
        )
        self.app._handle_lobby_state(
            {
                "type": "LOBBY_STATE",
                "room_code": "MB2-7K9P2Q",
                "local_room_code": "MBL-127.0.0.1:8765-ABCDEF1234567890",
                "tunnel_active": True,
                "players": players,
                "settings": full_tiles,
                "dev_mode": True,
            }
        )

        for w, h in ((840, 640), (1120, 820)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            self.app._lobby_settings_scroll_y = 0.0
            self.app.render_frame(1.0)
            self.assertGreater(self.app._lobby_settings_scroll_max, 0.0, f"2x spaced Match Settings should scroll at {w}x{h}")
            # Scroll via MOUSEWHEEL while hovering over Match Settings viewport
            self.app.mouse_pos = self.app._lobby_settings_viewport_rect.center
            pygame.event.clear()
            for _ in range(12):
                pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=-1))
            self.app._process_pygame_events(now=1.05)
            self.assertGreater(self.app._lobby_settings_scroll_y, 0.0)
            # Scroll to reveal TAKE OVER TILES row
            self.app._lobby_settings_scroll_y = min(self.app._lobby_settings_scroll_max, self.app._lobby_settings_scroll_y)
            self.app.render_frame(1.1)
            if next((c for c in self.app.controls if c.cid == "set_takeover_off"), None) is None:
                self.app._lobby_settings_scroll_y = self.app._lobby_settings_scroll_max * 0.65
                self.app.render_frame(1.15)
            off_btn = next((c for c in self.app.controls if c.cid == "set_takeover_off"), None)
            on_btn = next((c for c in self.app.controls if c.cid == "set_takeover_on"), None)
            self.assertIsNotNone(off_btn, f"Missing set_takeover_off at {w}x{h}")
            self.assertIsNotNone(on_btn, f"Missing set_takeover_on at {w}x{h}")
            settings_ctrls = [c for c in self.app.controls if c.cid.startswith("set_") or c.cid.startswith("btn_maze_gen_")]
            for i, c1 in enumerate(settings_ctrls):
                self.assertLessEqual(c1.rect.bottom, h - 80, f"{c1.cid} overflows settings panel at {w}x{h}")
                for c2 in settings_ctrls[i + 1 :]:
                    self.assertFalse(c1.rect.colliderect(c2.rect), f"{c1.cid} overlaps {c2.cid} at {w}x{h}")

        # Clicking [ ON ] updates takeover_tiles=True and broadcasts via send_update_settings
        on_btn = next(c for c in self.app.controls if c.cid == "set_takeover_on")
        self.app._handle_mouse_click(on_btn.rect.center)
        self.assertTrue(self.app.lobby_settings["takeover_tiles"])
        self.assertTrue(sent_updates[-1]["takeover_tiles"])

        # Clicking [ OFF ] resets takeover_tiles=False
        off_btn = next(c for c in self.app.controls if c.cid == "set_takeover_off")
        self.app._handle_mouse_click(off_btn.rect.center)
        self.assertFalse(self.app.lobby_settings["takeover_tiles"])
        self.assertFalse(sent_updates[-1]["takeover_tiles"])

        # Ground Defense shows NEUTRAL FLAGS presets (LOW / NORMAL / HIGH) with live dynamic counts for Maze Size
        self.app._update_setting(gamemode=protocol.MODE_GROUND, grid_size=35)
        self.app._lobby_settings_scroll_y = 0.0
        drawn_gd: list[str] = []
        orig_draw = self.app._draw_text
        self.app._draw_text = lambda text, *a, **kw: (drawn_gd.append(text), orig_draw(text, *a, **kw))[1]  # type: ignore[method-assign]
        self.app.render_frame(1.4)
        if self.app._lobby_settings_scroll_max > 0:
            self.app._lobby_settings_scroll_y = self.app._lobby_settings_scroll_max
            drawn_gd.clear()
            self.app.render_frame(1.45)
        self.assertIn("NEUTRAL FLAGS:", drawn_gd)
        self.assertIn("LOW (4)", drawn_gd)
        self.assertIn("NORMAL (6)", drawn_gd)
        self.assertIn("HIGH (8)", drawn_gd)
        high_btn = next(c for c in self.app.controls if c.cid == "set_gd_nf_high")
        self.app._handle_mouse_click(high_btn.rect.center)
        self.assertEqual(self.app.lobby_settings["gd_neutral_preset"], protocol.GD_NEUTRAL_HIGH)
        self.assertEqual(self.app.lobby_settings["gd_neutral_pois"], 8)

        # Changing Maze Size to 50 dynamically updates preset counts to 6/9/12 and active gd_neutral_pois to 12!
        self.app._update_setting(grid_size=50)
        self.assertEqual(self.app.lobby_settings["gd_neutral_pois"], 12)
        drawn_gd.clear()
        self.app.render_frame(1.48)
        self.assertTrue(any("LOW (6)" in t for t in drawn_gd))
        self.assertTrue(any("NORMAL (9)" in t for t in drawn_gd))
        self.assertTrue(any("HIGH (12)" in t for t in drawn_gd))
        self.app._draw_text = orig_draw  # type: ignore[method-assign]

        # Escape Master & Ground Defense hide TAKE OVER TILES buttons
        for gm in (protocol.MODE_ESCAPE, protocol.MODE_GROUND):
            self.app._update_setting(gamemode=gm)
            self.app.render_frame(1.5)
            cids = {c.cid for c in self.app.controls}
            self.assertNotIn("set_takeover_on", cids)
            self.assertNotIn("set_takeover_off", cids)

    def test_v140_review_fixes_no_phantom_ally_tile_cancelable_reset_and_dirty_dedup(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        # 1. Ground Defense: tile added AND removed while zoomed > 1.4x must NOT appear blue on zoom-out to 1.0x
        self.app.local_player_id = "p1"
        n = 12
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [],
                    "ally_tiles": [[1, 1]],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Alpha", "slot": 0, "x": 1, "y": 1, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=1.0,
        )
        # Prime the 1.0x cache
        self.app.render_frame(1.0)
        self.assertIsNotNone(self.app._gd_ally_cache_surf)

        # Zoom in (> 1.4x), add ally tile (5, 5), then remove ally tile (5, 5) while still zoomed
        self.app._cam_zoom = 2.0
        self.app.render_frame(1.1)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 100,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"ally_added": [[5, 5]]},
            },
            now=1.2,
        )
        self.app.render_frame(1.2)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"ally_removed": [[5, 5]]},
            },
            now=1.3,
        )
        self.app.render_frame(1.3)

        # Zoom back out to 1.0x past rip duration (0.42s) -> (5, 5) MUST be FLOOR_BG, NOT phantom blue!
        self.app._cam_zoom = 1.0
        self.app.render_frame(2.0)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / n) for i in range(n + 1)]
        cx = bx + (edges[5] + edges[6]) // 2
        cy = by + (edges[5] + edges[6]) // 2
        self.assertEqual(self.app.surface.get_at((cx, cy))[:3], ui_app.FLOOR_BG)
        self.assertNotEqual(self.app.surface.get_at((cx, cy))[:3], gd_gfx.GD_ALLY_TILE_RGB)

        # 2. [ RESET ALL ] in Settings is draft-only and cancelable via ESC (only [ APPLY & BACK ] persists)
        self.app.screen = "TITLE"
        self.app.render_frame(2.5)
        self.app._open_settings()
        self.app._settings_draft["audio"]["master_volume"] = 40
        self.app._settings_draft["controls"]["camera_mode"] = "G"
        self.app._close_settings(apply_changes=True)
        self.assertEqual(settings_store.load_settings(self._settings_file)["audio"]["master_volume"], 40)
        self.assertEqual(settings_store.load_settings(self._settings_file)["controls"]["camera_mode"], "G")

        # Re-open, click [ RESET ALL ], then press ESC -> draft discarded, persisted custom settings untouched!
        self.app._open_settings()
        self.app.render_frame(2.6)
        reset_btn = next(c for c in self.app.controls if c.cid == "btn_set_reset_all")
        self.app._handle_mouse_click(reset_btn.rect.center)
        self.assertEqual(self.app._settings_draft["audio"]["master_volume"], 100)
        self.assertEqual(self.app._settings_draft["controls"]["camera_mode"], "F")
        self.assertEqual(self.app.user_settings["audio"]["master_volume"], 40)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="\x1b"), now=2.7)
        self.assertFalse(self.app._settings_open)
        self.assertEqual(self.app.user_settings["audio"]["master_volume"], 40)
        self.assertEqual(self.app.user_settings["controls"]["camera_mode"], "G")
        self.assertAlmostEqual(self.app.sfx._gain, 0.4, places=3)
        self.assertEqual(settings_store.load_settings(self._settings_file)["audio"]["master_volume"], 40)

        # Clicking [ RESET ALL ] followed by [ APPLY & BACK ] DOES commit & persist defaults
        self.app._open_settings()
        self.app.render_frame(2.8)
        reset_btn = next(c for c in self.app.controls if c.cid == "btn_set_reset_all")
        self.app._handle_mouse_click(reset_btn.rect.center)
        apply_btn = next(c for c in self.app.controls if c.cid == "btn_set_apply")
        self.app._handle_mouse_click(apply_btn.rect.center)
        self.assertEqual(settings_store.load_settings(self._settings_file)["audio"]["master_volume"], 100)
        self.assertEqual(settings_store.load_settings(self._settings_file)["controls"]["camera_mode"], "F")

        # 3. Tiles Coloring: repeated steals on the same tile while zoomed deduplicate in _painted_dirty_queue
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "A", "slot": 0, "x": 0, "y": 0, "score": 0, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 100,
                    "events": [],
                },
            },
            now=3.0,
        )
        self.app.render_frame(3.0)
        self.app._cam_zoom = 2.0
        for i in range(50):
            self.app._apply_state_update(
                {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 119.0,
                    "elapsed_ms": 100 + i,
                    "players": self.app.game_players,
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 99,
                    "events": [{"kind": "TILE_PAINTED", "x": 3, "y": 4, "slot": i % 3}],
                },
                now=3.1 + i * 0.01,
            )
        self.assertEqual(len(self.app._painted_dirty_queue), 1)
        self.assertEqual(self.app._painted_dirty_queue[(3, 4)], 49 % 3)
        # Zoom back to 1.0x flushes cleanly
        self.app._cam_zoom = 1.0
        self.app.render_frame(4.0)
        self.assertEqual(len(self.app._painted_dirty_queue), 0)

    def test_v143_never_drop_move_compact_pulse_cache_and_lobby_none_hardening(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        # 1. _send_move_key NEVER drops MOVE packets when _pred_chain is full (len == 3) or predicts wall on L-turn
        moves_sent: list[str] = []
        played: list[str] = []

        class StubClient:
            def send_move(self, direction: str) -> None:
                moves_sent.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.sfx.play = lambda name, volume_scale=1.0: played.append(name)  # type: ignore[method-assign]
        self.app.local_player_id = "p1"
        walls = [[0] * 6 for _ in range(6)]
        # Put a wall below (0, 0) so predicted wall-bump plays "move_fail", yet still sends MOVE to host!
        walls[0][0] |= protocol.WALL_DOWN
        walls[1][0] |= protocol.WALL_UP
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 6,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Guest", "slot": 0, "x": 0, "y": 0, "score": 0, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 36,
                    "events": [],
                },
            },
            now=10.0,
        )
        played.clear()
        moves_sent.clear()
        # Tap DOWN into WALL_DOWN at (0,0) -> plays move_fail without mutating position; then 3 RIGHT + DOWN + RIGHT all send!
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=10.05)
        self.assertIn("move_fail", played)
        self.assertEqual(self.app._local_owned_pos, (0, 0))
        for i in range(3):
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.1 + i * 0.03)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=10.20)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.23)
        self.assertEqual(len(self.app._unacked_steps), 5)
        self.assertEqual(self.app._local_owned_pos, (4, 1))
        self.assertEqual(moves_sent, ["RIGHT", "RIGHT", "RIGHT", "DOWN", "RIGHT"])

        # 2. Compact 2-element [pid, prog] Ground Defense pulse updates reuse cached flat_path and render properly
        path_flat = [2, 5, 3, 5, 4, 5, 5, 5, 6, 5]
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [],
                    "ally_tiles": [],
                    "enemy_tiles": [[2, 5], [3, 5], [4, 5], [5, 5], [6, 5]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Host", "slot": 0, "x": 0, "y": 0, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {"pulses": [[77, 0.0, path_flat]]},
                },
            },
            now=20.0,
        )
        self.assertEqual(self.app._gd_pulse_paths.get(77), path_flat)

        # Follow-up tick sends compact 2-element [77, 0.5] without flat_path -> reconstructed & rendered at x=4!
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 500,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"pulses": [[77, 0.5]]},
            },
            now=20.5,
        )
        self.assertEqual(len(self.app.gd_pulses), 1)
        self.assertEqual(self.app.gd_pulses[0][2], path_flat)
        self.app.render_frame(20.5)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / 10) for i in range(11)]
        mid_px = self.app.surface.get_at((bx + edges[4] + 6, by + edges[5] + 6))[:3]
        self.assertGreater(mid_px[1], gd_gfx.GD_ENEMY_GREEN_BASE[1] + 50)

        # Pulse completes (disappears) -> transitions into _gd_fading_pulses, then prunes from _gd_pulse_paths once finished
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 1000,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"pulses": []},
            },
            now=21.0,
        )
        self.assertEqual(len(self.app._gd_fading_pulses), 1)
        self.assertIn(77, self.app._gd_pulse_paths)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 4000,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"pulses": []},
            },
            now=24.0,
        )
        self.assertNotIn(77, self.app._gd_pulse_paths)

        # 3. Minimap background surface caching (reuses surface within 10 Hz window) + snappier 12.0 camera follow
        self.app._cam_zoom = 2.0
        self.app.render_frame(24.1)
        bg_surf_1 = self.app._mm_bg_surf
        self.assertIsNotNone(bg_surf_1)
        self.app._mm_dirty = True
        self.app.render_frame(24.14)  # 40ms later (< 100ms 10 Hz cap) -> reuses cached surface
        self.assertIs(self.app._mm_bg_surf, bg_surf_1)
        self.app.render_frame(24.25)  # > 100ms later with dirty flag -> rebuilds cleanly
        self.assertIsNot(self.app._mm_bg_surf, bg_surf_1)

        # 4. _extract_welcome_identity sets local_player_id BEFORE _handle_lobby_state; Lobby survives None fields!
        self.app.local_player_id = None
        self.app.is_host = False
        self.app._extract_welcome_identity(
            {
                "type": "WELCOME",
                "player_id": "p_host",
                "lobby": {
                    "type": "LOBBY_STATE",
                    "room_code": "MB2-HARDEN",
                    "players": [
                        {"player_id": "p_host", "username": "Boss", "slot": None, "is_host": True},
                        None,
                        {"player_id": "p_guest", "username": "Ally", "slot": 1, "is_host": False},
                    ],
                    "settings": {"gamemode": None, "grid_size": None, "gd_difficulty": None},
                },
            },
            None,
        )
        self.assertEqual(self.app.local_player_id, "p_host")
        self.assertTrue(self.app.is_host)
        self.assertEqual(len(self.app.lobby_players), 2)
        self.assertEqual(self.app.lobby_settings["gamemode"], protocol.MODE_TILES)
        self.assertEqual(self.app.lobby_settings["grid_size"], 25)
        self.app.render_frame(25.0)
        self.assertEqual(self.app.screen, "LOBBY")

        # players: None and settings: None must also not crash
        self.app._handle_lobby_state({"type": "LOBBY_STATE", "room_code": None, "players": None, "settings": None})
        self.assertEqual(self.app.lobby_players, [])
        self.app.render_frame(25.1)

    def test_v144_you_callout_alpha_clamp_never_crashes_and_countdown_snap(self) -> None:
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": [[0] * 10 for _ in range(10)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 3.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "countdown_sec": 3.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Guest", "slot": 0, "x": 2, "y": 2, "score": 0, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 100,
                    "events": [],
                },
            },
            now=10.0,
        )
        # Replicate guest-join countdown snap: server reports countdown_sec=0 while local _countdown_end_at=13.0 > now=10.5
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 119.5,
                "countdown_sec": 0.0,
                "elapsed_ms": 500,
                "players": [{"player_id": "p1", "username": "Guest", "slot": 0, "x": 2, "y": 2, "score": 0, "escaped": False, "escape_ms": None}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 100,
                "events": [],
            },
            now=10.5,
        )
        self.assertAlmostEqual(self.app._you_callout_fade_end, 10.5 + 1.6, places=4)

        # Directly force extreme out-of-range fade_end (> 1.6s ahead and < 0) and verify _render_you_callout never raises ValueError
        me = self.app._local_game_player()
        edges = [round(i * 400 / 10) for i in range(11)]
        self.app._countdown_end_at = 10.0
        self.app._you_callout_fade_end = 15.0  # fade_rem = (15.0 - 10.5) / 1.6 = 2.8125 -> previously alpha=717 -> ValueError!
        self.app._render_you_callout(me, 20, 80, edges, 10, 40.0, 60, 700, now=10.5)
        self.app._you_callout_fade_end = 9.0  # < 0
        self.app._render_you_callout(me, 20, 80, edges, 10, 40.0, 60, 700, now=10.5)
        self.app._you_callout_fade_end = 11.3  # mid-fade
        self.app._render_you_callout(me, 20, 80, edges, 10, 40.0, 60, 700, now=10.5)

    def test_v144_seq_prediction_reconciliation_camera_and_subtile_glide(self) -> None:
        import pygame

        sent_moves: list[tuple[str, int | None]] = []

        class SeqStubClient:
            def __init__(self) -> None:
                self.rtt_ms = 42.0
                self.transport_mode = "P2P"

            def send_move(self, direction: str, seq: int | None = None) -> None:
                sent_moves.append((direction, seq))

            def close(self) -> None:
                pass

        self.app.client = SeqStubClient()
        self.app.local_player_id = "p1"
        self.app.user_settings["camera"]["mode"] = "lock_player"
        self.app.user_settings["camera"]["default_zoom"] = 2.0
        self.app.user_settings["camera"]["smooth_follow"] = False

        walls = [[0] * 10 for _ in range(10)]
        walls[1][1] |= protocol.WALL_RIGHT
        walls[1][2] |= protocol.WALL_LEFT
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 10,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "Guest", "slot": 0, "x": 0, "y": 0, "score": 0, "escaped": False, "escape_ms": None, "last_move_seq": 0},
                        {"player_id": "p2", "username": "Host", "slot": 1, "x": 5, "y": 5, "score": 0, "escaped": False, "escape_ms": None, "last_move_seq": 0},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 100,
                    "events": [],
                },
            },
            now=20.0,
        )
        self.assertEqual(self.app._move_seq, 0)
        self.assertEqual(self.app._unacked_steps, [])
        self.assertEqual(self.app._local_owned_pos, (0, 0))
        self.assertEqual(self.app._vis_player_pos, {})

        # First render seeds visual positions at (0.0, 0.0) and (5.0, 5.0)
        self.app.render_frame(20.0)
        self.assertEqual(self.app._vis_player_pos["p1"], (0.0, 0.0))
        self.assertEqual(self.app._vis_player_pos["p2"], (5.0, 5.0))

        # Send RIGHT (seq=1) then DOWN (seq=2) then RIGHT into wall at (1,1) (blocked locally, no invalid step sent)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=20.02)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=20.04)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=20.06)
        self.assertEqual(sent_moves, [("RIGHT", 1), ("DOWN", 2)])
        # Wall at (1,1) blocks RIGHT, so client-owned tile stays (1, 1)
        self.assertEqual(self.app._predicted_local_pos(self.app._local_game_player(), 20.06), (1, 1))

        # Render 16ms later: sub-tile glide moves smoothly between (0,0) and (1,1), camera follows predicted (1.5, 1.5)
        self.app.render_frame(20.076)
        vx, vy = self.app._vis_player_pos["p1"]
        self.assertGreater(vx, 0.0)
        self.assertLess(vx, 1.0)
        self.assertGreater(vy, 0.0)
        self.assertLess(vy, 1.0)
        self.assertAlmostEqual(self.app._cam_x, 1.5, places=3)
        self.assertAlmostEqual(self.app._cam_y, 1.5, places=3)

        # Partial ack (last_move_seq=1, state_seq=5, authoritative=(1, 0)): seq=1 pruned, seq=2 kept -> _local_owned_pos stays (1, 1) (zero rubberband!)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "state_seq": 5,
                "remaining_sec": 119.8,
                "elapsed_ms": 200,
                "players": [
                    {"player_id": "p1", "username": "Guest", "slot": 0, "x": 1, "y": 0, "score": 1, "escaped": False, "escape_ms": None, "last_move_seq": 1},
                    {"player_id": "p2", "username": "Host", "slot": 1, "x": 9, "y": 5, "score": 1, "escaped": False, "escape_ms": None, "last_move_seq": 1},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 98,
                "events": [],
            },
            now=20.10,
        )
        self.assertEqual(self.app._last_state_seq, 5)
        self.assertEqual([s for s, _, _, _ in self.app._unacked_steps], [2])
        self.assertEqual(self.app._predicted_local_pos(self.app._local_game_player(), 20.10), (1, 1))

        # Stale out-of-order STATE_UPDATE (state_seq=3 <= 5) must be dropped completely
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "state_seq": 3,
                "remaining_sec": 119.9,
                "elapsed_ms": 100,
                "players": [
                    {"player_id": "p1", "username": "Guest", "slot": 0, "x": 0, "y": 0, "score": 0, "escaped": False, "escape_ms": None, "last_move_seq": 0},
                    {"player_id": "p2", "username": "Host", "slot": 1, "x": 5, "y": 5, "score": 0, "escaped": False, "escape_ms": None, "last_move_seq": 0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 100,
                "events": [],
            },
            now=20.11,
        )
        self.assertEqual(self.app._last_state_seq, 5)
        self.assertEqual(self.app._local_game_player()["x"], 1)

        # Remote player jumped 4 tiles (>2.5) -> snaps immediately on next render
        self.app.render_frame(20.12)
        self.assertEqual(self.app._vis_player_pos["p2"], (9.0, 5.0))

        # Unacked steps window keeps the newest 16 open moves while every open step sends cleanly
        for i in range(20):
            key = pygame.K_s if (i % 2 == 0) else pygame.K_w
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=""), now=20.2 + i * 0.01)
        self.assertEqual(len(self.app._unacked_steps), 16)
        self.assertEqual(self.app._unacked_steps[0][0], 7)
        self.assertEqual(self.app._unacked_steps[-1][0], 22)
        self.assertEqual(len(sent_moves), 22)
        self.assertEqual(sent_moves[-1][1], 22)

        # Returning to lobby resets client-owned pos, unacked steps, state_seq & visual glide state
        self.app._handle_lobby_state({"type": "LOBBY_STATE", "room_code": "MB2-TEST01", "players": [], "settings": protocol.default_lobby_settings()})
        self.assertEqual(self.app._move_seq, 0)
        self.assertEqual(self.app._last_state_seq, 0)
        self.assertIsNone(self.app._local_owned_pos)
        self.assertEqual(self.app._unacked_steps, [])
        self.assertEqual(self.app._vis_player_pos, {})

    def test_v144_dev_hud_live_ping_and_transport_telemetry(self) -> None:
        class TelemetryStubClient:
            def __init__(self, rtt_ms: float | None, transport_mode: str) -> None:
                self.rtt_ms = rtt_ms
                self.transport_mode = transport_mode

            def close(self) -> None:
                pass

        self.assertEqual(ui_app._format_net_telemetry(TelemetryStubClient(42.2, "P2P")), "42MS [P2P]")
        self.assertEqual(ui_app._format_net_telemetry(TelemetryStubClient(107.0, "RELAY")), "107MS [RELAY]")
        self.assertEqual(ui_app._format_net_telemetry(TelemetryStubClient(0.4, "LOCAL")), "<1MS [LOCAL]")
        self.assertEqual(ui_app._format_net_telemetry(TelemetryStubClient(None, "LOCAL")), "<1MS [LOCAL]")
        self.assertEqual(ui_app._format_net_telemetry(TelemetryStubClient(None, "RELAY")), "-- [RELAY]")

        # Ground Defense [ DEV ] panel displays NET row in both collapsed and open views
        self.app.client = TelemetryStubClient(42.0, "P2P")
        self.app.dev_mode = True
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 15,
                "walls": [[0] * 15 for _ in range(15)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "gd_difficulty": protocol.GD_DIFF_MEDIUM,
                "initial_painted": [],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 1000,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Host",
                            "slot": 0,
                            "x": 7,
                            "y": 7,
                            "hp": 100,
                            "lives": 3,
                            "yellow_coins": 0,
                            "red_coins": 0,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                    "dev_stats": {"atk_pct": 50, "cap_pct": 50},
                },
            },
            now=1.0,
        )
        drawn_texts: list[str] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            drawn_texts.append(text)
            return orig_draw_text(text, *args, **kwargs)

        setattr(self.app, "_draw_text", _cap)
        self.app._dev_console_open = False
        self.app.render_frame(1.1)
        self.assertIn("NET", drawn_texts)
        self.assertIn("42MS [P2P]", drawn_texts)

        drawn_texts.clear()
        self.app._dev_console_open = True
        self.app.render_frame(1.2)
        self.assertIn("NET", drawn_texts)
        self.assertIn("42MS [P2P]", drawn_texts)

    def test_v145_gd_shop_costs_and_dynamic_stray_cap_dev_hud(self) -> None:
        # 1. Dynamic stray_cap formatting in [ DEV ] HUD (live player-scaled caps + 50 fallback)
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "enemy_units",
                {"enemy_poi_units": 5, "enemy_poi_cap": 16, "stray_units": 12, "stray_cap": 30},
            ),
            "POI 5/16 | STR 12/30",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "enemy_units",
                {"enemy_poi_units": 8, "enemy_poi_cap": 24, "stray_units": 41, "stray_cap": 80},
            ),
            "POI 8/24 | STR 41/80",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "enemy_units",
                {"enemy_poi_units": 2, "enemy_poi_cap": 8, "stray_units": 7},
            ),
            "POI 2/8 | STR 7/50",
        )
        self.assertEqual(
            ui_app._format_gd_dev_stat(
                "enemy_units",
                {"enemy_poi_units": 2, "enemy_poi_cap": 8, "stray_units": 7, "stray_cap": None},
            ),
            "POI 2/8 | STR 7/50",
        )

        # 2. Shop cards display 100 (+1 red) and 200 and highlight affordability at exact thresholds
        self.app.dev_mode = True
        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 15,
                "walls": [[0] * 15 for _ in range(15)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "gd_difficulty": protocol.GD_DIFF_MEDIUM,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {
                            "id": 0,
                            "x": 2,
                            "y": 7,
                            "span": 3,
                            "is_center": False,
                            "owner": "ALLY",
                            "hp": 100.0,
                            "capture_progress": 0.0,
                            "capturing_team": None,
                        },
                    ],
                    "ally_tiles": [[2, 7]],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 1000,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Host",
                            "slot": 0,
                            "x": 2,
                            "y": 7,
                            "hp": 100,
                            "lives": 2,
                            "yellow_coins": 99,
                            "red_coins": 1,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                    "dev_stats": {
                        "enemy_poi_units": 3,
                        "enemy_poi_cap": 16,
                        "stray_units": 9,
                        "stray_cap": 30,
                    },
                },
            },
            now=1.0,
        )

        drawn: list[tuple[str, tuple[int, int, int]]] = []
        orig_draw_text = self.app._draw_text

        def _cap(text: str, *args, **kwargs):
            col = kwargs.get("color", ui_app.TEXT_PRIMARY)
            drawn.append((text, col))
            return orig_draw_text(text, *args, **kwargs)

        setattr(self.app, "_draw_text", _cap)

        # At 99Y + 1R: Medkit ("100") and Reinforcement ("200") are dimmed and disabled
        self.app.render_frame(1.1)
        self.assertIn(("100", ui_app.BORDER_DIM), drawn)
        self.assertIn(("200", ui_app.BORDER_DIM), drawn)
        self.assertIn(("POI 3/16 | STR 9/30", ui_app.TEXT_PRIMARY), drawn)
        self.assertFalse(self.app._can_buy_gd_medkit())
        self.assertFalse(self.app._can_buy_gd_ally())

        # At 100Y + 1R: Medkit highlights TEXT_WARN and enables; Reinforcement stays dimmed/disabled
        drawn.clear()
        self.app.game_players[0]["yellow_coins"] = 100
        self.app.render_frame(1.2)
        self.assertIn(("100", ui_app.TEXT_WARN), drawn)
        self.assertIn(("200", ui_app.BORDER_DIM), drawn)
        self.assertTrue(self.app._can_buy_gd_medkit())
        self.assertFalse(self.app._can_buy_gd_ally())

        # At 200Y + 1R: Both highlight TEXT_WARN and enable
        drawn.clear()
        self.app.game_players[0]["yellow_coins"] = 200
        self.app.render_frame(1.3)
        self.assertIn(("100", ui_app.TEXT_WARN), drawn)
        self.assertIn(("200", ui_app.TEXT_WARN), drawn)
        self.assertTrue(self.app._can_buy_gd_medkit())
        self.assertTrue(self.app._can_buy_gd_ally())

    def test_v146_gd_guided_tutorial_autostart_skip_complete_replay_settings_and_all_7_slides(self) -> None:
        import pygame

        self.assertEqual(len(ui_app.GD_TUTORIAL_SLIDES), 7)
        self.assertAlmostEqual(ui_app.GD_TUTORIAL_CAMERA_PAN_SPEED, 7.0, places=3)
        self.assertAlmostEqual(ui_app.GD_TUTORIAL_TEXT_FADE_SEC, 0.68, places=3)
        self.assertEqual(ui_app.GD_TUTORIAL_BACKDROP_ALPHA, 153)
        self.assertAlmostEqual(ui_app.GD_TUTORIAL_SLIDE_DURATION_SEC, 5.0, places=3)
        self.assertEqual(ui_app.GD_TUTORIAL_SPOTLIGHT_GLOW_PX, 14)

        def _make_gd_start_pkt(countdown_sec: float) -> dict:
            n = 25
            return {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": countdown_sec,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {"id": 0, "x": 3, "y": 12, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        {"id": 1, "x": 21, "y": 12, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                    ],
                    "ally_tiles": [[3, 12], [11, 12]],
                    "enemy_tiles": [[12, 12], [21, 12]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Commander",
                            "slot": 0,
                            "x": 3,
                            "y": 12,
                            "hp": 100.0,
                            "lives": 2,
                            "yellow_coins": 150,
                            "red_coins": 1,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "reload_cd": 0.0,
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "units": [
                            [401, 1, 2, 18, 10, 18, 10, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                            [402, 1, 4, 15, 14, 15, 14, 0.0, protocol.GD_UNIT_KIND_ASSASSIN],
                        ],
                    },
                },
            }

        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.assertTrue(self.app.user_settings["display"]["show_gd_tutorial"])

        # 1. Auto-starts right after 3-2-1 countdown finishes (NOT before)
        self.app._handle_game_start(_make_gd_start_pkt(countdown_sec=3.0), now=10.0)
        self.app.render_frame(11.5)
        self.assertFalse(self.app._gd_tutorial_active)
        self.assertFalse(self.app._gd_tutorial_auto_ran_match)

        self.app.render_frame(13.0)
        self.assertTrue(self.app._gd_tutorial_active)
        self.assertTrue(self.app._gd_tutorial_auto_ran_match)
        self.assertEqual(self.app._gd_tutorial_slide_idx, 0)

        # Camera pans smoothly toward Slide 1 (your-base, zoom 2.6)
        self.app.render_frame(13.1)
        self.assertGreater(self.app._gd_tutorial_cam_zoom, 1.5)
        self.assertLess(self.app._gd_tutorial_cam_zoom, 2.7)

        # 2. Temporary [ SKIP ] via ESC closes tutorial, restores camera, preserves show_gd_tutorial=True, does NOT arm leave-confirm
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="\x1b"), now=13.2)
        self.assertFalse(self.app._gd_tutorial_active)
        self.assertTrue(self.app._gd_tutorial_restoring)
        self.assertEqual(self.app.screen, "GAME")
        self.assertEqual(self.app._esc_confirm_until, 0.0)
        self.assertTrue(self.app.user_settings["display"]["show_gd_tutorial"])
        self.assertFalse(self.app._settings_open)

        # Smooth camera restore finishes back to normal view
        for step in range(1, 25):
            self.app.render_frame(13.2 + step * 0.08)
        self.assertFalse(self.app._gd_tutorial_restoring)

        # 3. Top-bar [ ? ] button replays tutorial from Slide 1; clicking [ SKIP ] button also preserves show_gd_tutorial=True
        replay_btn = next((c for c in self.app.controls if c.cid == "btn_gd_tutorial"), None)
        self.assertIsNotNone(replay_btn)
        assert replay_btn is not None
        self.app._handle_mouse_click(replay_btn.rect.center, now=16.0)
        self.assertTrue(self.app._gd_tutorial_active)
        self.assertEqual(self.app._gd_tutorial_slide_idx, 0)
        self.app.render_frame(16.1)
        skip_btn = next((c for c in self.app.controls if c.cid == "btn_gd_tut_skip"), None)
        self.assertIsNotNone(skip_btn)
        assert skip_btn is not None
        self.app._handle_mouse_click(skip_btn.rect.center, now=16.2)
        self.assertFalse(self.app._gd_tutorial_active)
        self.assertTrue(self.app.user_settings["display"]["show_gd_tutorial"])

        # 4. Replay & render ALL 7 slides at 1120x820 and 840x640 across fade-in (0ms, 340ms, 680ms) + target verification
        self.app._start_gd_tutorial(now=20.0)
        me = self.app._local_game_player()
        # Slide 3 prefers Assassin at (15, 14) over closer/other Normal unit at (18, 10)
        tx3, ty3, tz3 = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[2], 25, me, 20.0)
        self.assertAlmostEqual(tx3, 15.5, places=2)
        self.assertAlmostEqual(ty3, 14.5, places=2)
        self.assertAlmostEqual(tz3, 3.0, places=2)
        # Slide 4 finds blue/green frontier between (11,12) and (12,12)
        tx4, ty4, tz4 = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[3], 25, me, 20.0)
        self.assertAlmostEqual(tx4, 12.0, places=2)
        self.assertAlmostEqual(ty4, 12.5, places=2)
        self.assertAlmostEqual(tz4, 2.5, places=2)
        # Slide 7 (camera-good-luck) centers full-arena overview at (n/2, n/2) with zoom=1.0
        tx7, ty7, tz7 = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[6], 25, me, 20.0)
        self.assertAlmostEqual(tx7, 12.5, places=2)
        self.assertAlmostEqual(ty7, 12.5, places=2)
        self.assertAlmostEqual(tz7, 1.0, places=2)

        # Regression: clicking inside tutorial card body (outside btn_gd_tut_*) over enabled btn_medkit / btn_buy_ally does NOT click through
        shop_hits: list[str] = []

        class _ShopTrapClient:
            def send_use_medkit(self) -> None:
                shop_hits.append("medkit")

            def send_buy_ally_unit(self) -> None:
                shop_hits.append("ally")

            def send_shoot(self, direction: str | None = None) -> None:
                shop_hits.append("shoot")

            def close(self) -> None:
                pass

        self.app.client = _ShopTrapClient()
        self.app.game_players[0]["yellow_coins"] = 250
        self.app.game_players[0]["red_coins"] = 2
        self.app.render_frame(20.5)
        card_r = self.app._last_gd_tutorial_card_rect
        body_pt = (card_r.x + 20, card_r.y + 20)
        med_ctrl = next(c for c in self.app.controls if c.cid == "btn_medkit")
        ally_ctrl = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.assertTrue(med_ctrl.enabled)
        self.assertTrue(ally_ctrl.enabled)
        # Simulate card overlapping both enabled shop buttons directly beneath body_pt
        med_ctrl.rect = pygame.Rect(body_pt[0] - 10, body_pt[1] - 10, 40, 40)
        ally_ctrl.rect = pygame.Rect(body_pt[0] - 10, body_pt[1] - 10, 40, 40)
        self.app._handle_mouse_click(body_pt, now=20.6)
        self.assertEqual(shop_hits, [])
        self.assertTrue(self.app._gd_tutorial_active)
        self.app.client = None

        for w, h in ((1120, 820), (840, 640)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            t_base = 30.0 if w == 1120 else 80.0
            self.app._start_gd_tutorial(now=t_base)
            for s_idx in range(7):
                self.assertEqual(self.app._gd_tutorial_slide_idx, s_idx)
                t_slide = self.app._gd_tutorial_slide_started_at
                for dt_fade in (0.0, 0.34, 0.68, 1.2):
                    self.app.render_frame(t_slide + dt_fade)
                    self.assertTrue(self.app._gd_tutorial_active)
                    self.assertFalse(
                        self.app._last_gd_tutorial_card_rect.colliderect(self.app._last_gd_tutorial_spotlight_rect),
                        f"Tutorial card overlapped spotlight on slide {s_idx + 1} at {w}x{h}",
                    )
                if s_idx < 6:
                    # Verify 5.0s auto-advance moves to next slide cleanly
                    self.app.render_frame(t_slide + 5.05)
                    self.assertEqual(self.app._gd_tutorial_slide_idx, s_idx + 1)

        # Verify PREV/LEFT and NEXT/RIGHT navigation on Slide 7 -> Slide 6 -> Slide 7
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT, mod=0, unicode=""), now=120.0)
        self.assertEqual(self.app._gd_tutorial_slide_idx, 5)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT, mod=0, unicode=""), now=120.1)
        self.assertEqual(self.app._gd_tutorial_slide_idx, 6)

        # 5. Completing Slide 7 via [ FINISH ] persists show_gd_tutorial=False to settings.json
        self.app.render_frame(120.2)
        finish_btn = next(c for c in self.app.controls if c.cid == "btn_gd_tut_next")
        self.app._handle_mouse_click(finish_btn.rect.center, now=120.3)
        self.assertFalse(self.app._gd_tutorial_active)
        self.assertFalse(self.app.user_settings["display"]["show_gd_tutorial"])
        persisted = settings_store.load_settings(self._settings_file)
        self.assertFalse(persisted["display"]["show_gd_tutorial"])

        # 6. Next match does NOT auto-start tutorial when show_gd_tutorial=False
        self.app._handle_game_start(_make_gd_start_pkt(countdown_sec=3.0), now=200.0)
        self.app.render_frame(203.5)
        self.assertTrue(self.app._gd_tutorial_auto_ran_match)
        self.assertFalse(self.app._gd_tutorial_active)

        # 7. Settings -> Camera & Display tab toggle re-enables show_gd_tutorial and Reset All keeps True
        self.app._open_settings()
        self.app._settings_tab = "CAMERA"
        self.app.render_frame(204.0)
        tut_on = next((c for c in self.app.controls if c.cid == "btn_set_gd_tut_on"), None)
        tut_off = next((c for c in self.app.controls if c.cid == "btn_set_gd_tut_off"), None)
        self.assertIsNotNone(tut_on)
        self.assertIsNotNone(tut_off)
        assert tut_on is not None and tut_off is not None
        self.assertFalse(self.app._settings_draft["display"]["show_gd_tutorial"])
        self.app._handle_mouse_click(tut_on.rect.center, now=204.1)
        self.assertTrue(self.app._settings_draft["display"]["show_gd_tutorial"])
        self.app.render_frame(204.2)
        apply_btn = next(c for c in self.app.controls if c.cid == "btn_set_apply")
        self.app._handle_mouse_click(apply_btn.rect.center, now=204.3)
        self.assertTrue(self.app.user_settings["display"]["show_gd_tutorial"])
        self.assertTrue(settings_store.load_settings(self._settings_file)["display"]["show_gd_tutorial"])

        # Toggle OFF then RESET ALL -> restores True
        self.app._open_settings()
        self.app._settings_tab = "CAMERA"
        self.app.render_frame(204.4)
        tut_off = next(c for c in self.app.controls if c.cid == "btn_set_gd_tut_off")
        self.app._handle_mouse_click(tut_off.rect.center, now=204.5)
        self.assertFalse(self.app._settings_draft["display"]["show_gd_tutorial"])
        reset_btn = next(c for c in self.app.controls if c.cid == "btn_set_reset_all")
        self.app._handle_mouse_click(reset_btn.rect.center, now=204.6)
        self.assertTrue(self.app._settings_draft["display"]["show_gd_tutorial"])
        self.app._close_settings(apply_changes=False)

        # 8. Tutorial closes cleanly on GAME_OVER, lobby return, and disconnect
        class _GameOverStubClient:
            def __init__(self, packets: list[dict]) -> None:
                self._packets = packets

            def poll_events(self) -> list[dict]:
                out = list(self._packets)
                self._packets.clear()
                return out

            def close(self) -> None:
                pass

        self.app._start_gd_tutorial(now=210.0)
        self.assertTrue(self.app._gd_tutorial_active)
        self.app.client = _GameOverStubClient(
            [{"type": "GAME_OVER", "gamemode": protocol.MODE_GROUND, "reason": "ALLY_VICTORY", "winner": "ALLY", "leaderboard": []}]
        )
        self.app._poll_network_events(now=210.5)
        self.assertFalse(self.app._gd_tutorial_active)
        self.assertEqual(self.app.screen, "LEADERBOARD")

        self.app._handle_game_start(_make_gd_start_pkt(countdown_sec=0.0), now=220.0)
        self.app._start_gd_tutorial(now=220.1)
        self.assertTrue(self.app._gd_tutorial_active)
        self.app._handle_lobby_state({"type": "LOBBY_STATE", "room_code": "MB2-ABCD12", "players": [], "settings": protocol.default_lobby_settings()})
        self.assertFalse(self.app._gd_tutorial_active)

        self.app._handle_game_start(_make_gd_start_pkt(countdown_sec=0.0), now=230.0)
        self.app._start_gd_tutorial(now=230.1)
        self.assertTrue(self.app._gd_tutorial_active)
        self.app._leave_room("Disconnected")
        self.assertFalse(self.app._gd_tutorial_active)

    def test_v146_polish_button_widths_locked_targets_slide4_blue_tile_and_slide7_clean_overview(self) -> None:
        from unittest import mock
        import pygame

        n = 25
        ally_poi = {"id": 0, "x": 3, "y": 12, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}
        far_enemy_poi = {"id": 1, "x": 21, "y": 12, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}
        mid_neutral_poi = {"id": 2, "x": 10, "y": 12, "span": 3, "is_center": False, "owner": "NEUTRAL", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None}
        # Starting Ally POI has a 1-tile ring of Ally blue tiles at max(|dx|,|dy|) == 2; enemy tiles are far away
        ring_blue_tiles = [
            [3 + dx, 12 + dy]
            for dy in range(-2, 3)
            for dx in range(-2, 3)
            if max(abs(dx), abs(dy)) == 2
        ]
        enemy_far_tiles = [[21 + dx, 12 + dy] for dy in (-2, 2) for dx in (-2, 2)]

        self.app.is_host = True
        self.app.local_player_id = "p1"
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [ally_poi, far_enemy_poi, mid_neutral_poi],
                    "ally_tiles": ring_blue_tiles,
                    "enemy_tiles": enemy_far_tiles,
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Commander",
                            "slot": 0,
                            "x": 3,
                            "y": 12,
                            "hp": 100.0,
                            "lives": 2,
                            "yellow_coins": 150,
                            "red_coins": 1,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "reload_cd": 0.0,
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "units": [
                            [501, 1, 2, 18, 12, 18, 12, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                            [502, 1, 3, 20, 14, 20, 14, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                        ],
                    },
                },
            },
            now=10.0,
        )

        # 1. No truncated buttons across 100% / 115% / 130% font scales at 840x640 and 1120x820 (even when focused!)
        for scale_pct in (100, 115, 130):
            self.app._font_scale_pct = scale_pct
            for w, h in ((840, 640), (1120, 820)):
                self.app.win_w, self.app.win_h = w, h
                self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
                self.app._start_gd_tutorial(now=11.0)
                for focus_cid, slide_idx, expected_label in (
                    ("btn_gd_tutorial", 0, "> [ HOW TO PLAY ] <"),
                    ("btn_settings", 0, "> [ SETTINGS ] <"),
                    ("btn_gd_tut_next", 0, "> [ NEXT ] <"),
                    ("btn_gd_tut_next", 6, "> [ FINISH ] <"),
                ):
                    self.app._gd_tutorial_slide_idx = slide_idx
                    self.app.focused_id = focus_cid
                    self.app.render_frame(11.5)
                    ctrl = next(c for c in self.app.controls if c.cid == focus_cid)
                    font = self.app.fonts.get(self.app._scaled_font_size(11), bold=False)
                    self.assertGreaterEqual(
                        ctrl.rect.width - 10,
                        font.size(expected_label)[0],
                        f"{focus_cid} truncated {expected_label!r} at scale={scale_pct}% {w}x{h} (w={ctrl.rect.width})",
                    )
        self.app._font_scale_pct = 100
        self.app.focused_id = None

        # 2. Bottom-left HUD draws ONLY the Lives hearts row above HP (no extra decorative heart beside "HP")
        self.app._close_gd_tutorial(restore_smooth=False)
        import ui_gd_render as gd_gfx

        with mock.patch.object(gd_gfx, "draw_pixel_heart", wraps=gd_gfx.draw_pixel_heart) as heart_spy:
            self.app.render_frame(12.0)
            # Medium difficulty has 2 max lives -> exactly 2 hearts drawn, not 3
            self.assertEqual(heart_spy.call_count, 2)

        # 3. Slide 2 target locks on entry so flipping a closer Neutral POI to Enemy mid-slide does NOT jump the camera
        self.app._start_gd_tutorial(now=20.0)
        self.app._gd_tutorial_next(now=20.1)  # Slide 2 (enemy-bases)
        self.assertEqual(self.app._gd_tutorial_slide_idx, 1)
        me = self.app._local_game_player()
        tx2_a, ty2_a, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[1], n, me, 20.2)
        self.assertAlmostEqual(tx2_a, 21.5, places=2)
        self.assertAlmostEqual(ty2_a, 12.5, places=2)
        # Flip closer mid_neutral_poi (10, 12) to ENEMY mid-slide -> Slide 2 MUST stay locked at (21.5, 12.5)!
        mid_neutral_poi["owner"] = "ENEMY"
        tx2_b, ty2_b, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[1], n, me, 20.4)
        self.assertEqual((tx2_b, ty2_b), (tx2_a, ty2_a))

        # 4. Slide 3 locks onto enemy unit 501, follows its movement, and only re-picks if 501 dies
        self.app._gd_tutorial_next(now=20.5)  # Slide 3 (enemy-units)
        tx3_a, ty3_a, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[2], n, me, 20.6)
        self.assertEqual(self.app._gd_tutorial_locked_unit_id, 501)
        self.assertAlmostEqual(tx3_a, 18.5, places=2)
        # Move unit 501 to (17, 12) and spawn a closer enemy 503 at (5, 12) via STATE_UPDATE -> still tracks 501!
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {
                    "units": [
                        [501, 1, 2, 17, 12, 18, 12, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                        [502, 1, 3, 20, 14, 20, 14, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                        [503, 1, 1, 5, 12, 5, 12, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                    ],
                },
            },
            now=20.7,
        )
        tx3_b, ty3_b, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[2], n, me, 21.0)
        self.assertEqual(self.app._gd_tutorial_locked_unit_id, 501)
        self.assertAlmostEqual(tx3_b, 17.5, places=2)
        # Kill unit 501 -> cleanly re-picks nearest surviving enemy unit 503 at (5, 12)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 400,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {
                    "units": [
                        [502, 1, 3, 20, 14, 20, 14, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                        [503, 1, 1, 5, 12, 5, 12, 0.0, protocol.GD_UNIT_KIND_NORMAL],
                    ],
                },
            },
            now=21.1,
        )
        tx3_c, ty3_c, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[2], n, me, 21.2)
        self.assertEqual(self.app._gd_tutorial_locked_unit_id, 503)
        self.assertAlmostEqual(tx3_c, 5.5, places=2)

        # 5. Slide 4 (territory) targets a real Ally blue tile on the max(|dx|,|dy|) == 2 ring around Ally POI (NEVER empty black space!)
        self.app._gd_tutorial_next(now=21.0)  # Slide 4 (territory)
        tx4, ty4, _ = self.app._resolve_gd_tutorial_target(ui_app.GD_TUTORIAL_SLIDES[3], n, me, 21.1)
        grid_t4 = (int(tx4), int(ty4))
        self.assertIn(grid_t4, self.app.gd_ally_tiles, f"Slide 4 targeted non-blue tile {grid_t4}")
        self.assertEqual(max(abs(grid_t4[0] - 3), abs(grid_t4[1] - 12)), 2)

        # 6. Slide 7 (camera-good-luck) renders full-map overview at zoom=1.0 with NO backdrop dim and NO spotlight cutout/box
        self.app._gd_tutorial_slide_idx = 6
        self.app._gd_tutorial_slide_started_at = 30.0
        self.app._clear_gd_tutorial_lock()
        # Converge camera smoothly to zoom=1.0
        for step in range(30):
            self.app.render_frame(30.0 + step * 0.08)
        self.assertTrue(self.app._gd_tutorial_active)
        self.assertEqual(self.app._last_gd_tutorial_spotlight_rect.width, 0)
        self.assertEqual(self.app._last_gd_tutorial_spotlight_rect.height, 0)
        self.assertEqual(self.app._last_gd_tutorial_backdrop_alpha, 0)
        self.assertAlmostEqual(self.app._last_cam_transform[3], 1.0, places=2)
        self.assertGreater(self.app._last_gd_tutorial_card_rect.height, 0)
        self.assertGreater(self.app._last_gd_tutorial_card_rect.top, self.app.win_h // 2)

    def test_v147_client_owned_move_pos_optimistic_tiles_instant_laser_and_p2p_udp_hud(self) -> None:
        import pygame
        import ui_gd_render as gd_gfx

        move_pos_calls: list[tuple[int, int, int, list[list[int]]]] = []
        shoot_calls: list[tuple[str | None, int | None, int | None, int | None]] = []
        played: list[str] = []

        class V147StubClient:
            def __init__(self, rtt_ms: float | None = 1.8, transport_mode: str = "P2P-UDP") -> None:
                self.rtt_ms = rtt_ms
                self.transport_mode = transport_mode

            def send_move_pos(self, x: int, y: int, seq: int, steps: list[list[int]] | None = None) -> None:
                move_pos_calls.append((x, y, seq, list(steps or [])))

            def send_shoot(
                self,
                direction: str | None = None,
                x: int | None = None,
                y: int | None = None,
                target_unit_id: int | None = None,
            ) -> None:
                shoot_calls.append((direction, x, y, target_unit_id))

            def close(self) -> None:
                pass

        # 1. [P2P-UDP] HUD telemetry formatting
        self.assertEqual(ui_app._format_net_telemetry(V147StubClient(1.8, "P2P-UDP")), "2MS [P2P-UDP]")
        self.assertEqual(ui_app._format_net_telemetry(V147StubClient(0.4, "P2P-UDP")), "<1MS [P2P-UDP]")
        self.assertEqual(ui_app._format_net_telemetry(V147StubClient(None, "P2P-UDP")), "-- [P2P-UDP]")

        # 2. Ground Defense: MOVE_POS + zero snap-back + optimistic Ally blue tiles + instant laser + Favor-the-Shooter + dedup
        self.app.client = V147StubClient(2.0, "P2P-UDP")
        setattr(self.app.sfx, "play", lambda name, volume_scale=1.0: played.append(name))
        self.app.local_player_id = "p1"
        n = 16
        walls = [[0] * n for _ in range(n)]
        # Put a vertical wall between (6, 5) and (7, 5) to verify wall-blocked optimistic paint & laser wall-stop
        walls[5][6] |= protocol.WALL_RIGHT
        walls[5][7] |= protocol.WALL_LEFT
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {"id": 0, "x": 2, "y": 5, "span": 3, "is_center": False, "owner": "ALLY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                        {"id": 1, "x": 13, "y": 5, "span": 3, "is_center": False, "owner": "ENEMY", "hp": 100.0, "capture_progress": 0.0, "capturing_team": None},
                    ],
                    "ally_tiles": [[4, 5]],
                    "enemy_tiles": [[11, 5]],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Ace",
                            "slot": 0,
                            "x": 4,
                            "y": 5,
                            "hp": 100.0,
                            "lives": 2,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "reload_cd": 0.0,
                            "yellow_coins": 0,
                            "red_coins": 0,
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                            "last_move_seq": 0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {
                        "units": [
                            [701, 1, 2, 5, 8, 5, 8, 0.0, protocol.GD_UNIT_KIND_NORMAL],  # exact DOWN ray from (5,5)
                            [702, 1, 3, 6, 9, 6, 9, 0.0, protocol.GD_UNIT_KIND_NORMAL],  # 1-tile perp from DOWN ray
                        ],
                    },
                },
            },
            now=10.0,
        )
        self.assertEqual(self.app._local_owned_pos, (4, 5))

        # Step RIGHT to (5, 5): immediate _local_owned_pos=(5,5), sends MOVE_POS with steps, optimistically paints (5,5) blue!
        played.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.1)
        self.assertEqual(self.app._local_owned_pos, (5, 5))
        self.assertIn((5, 5), self.app._optimistic_ally_tiles)
        self.assertEqual(move_pos_calls[-1], (5, 5, 1, [[5, 5]]))
        self.assertEqual(played, ["move"])

        # Step RIGHT again to (6, 5): chains off optimistic (5,5) -> optimistically paints (6,5) blue too!
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.2)
        self.assertEqual(self.app._local_owned_pos, (6, 5))
        self.assertIn((6, 5), self.app._optimistic_ally_tiles)
        self.assertEqual(move_pos_calls[-1], (6, 5, 2, [[5, 5], [6, 5]]))

        # Step RIGHT into wall between (6,5)-(7,5): blocked -> move_fail, stays (6,5), no invalid MOVE_POS sent
        played.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=10.25)
        self.assertEqual(played, ["move_fail"])
        self.assertEqual(self.app._local_owned_pos, (6, 5))
        self.assertEqual(len(move_pos_calls), 2)

        # Render frame -> optimistic tile (5, 5) visibly renders as GD_ALLY_TILE_RGB even before server ally_added!
        self.app._cam_mode = "full_maze"
        self.app._cam_zoom = 1.0
        self.app.render_frame(10.3)
        bx, by, board_px = self.app._last_board_rect
        edges = [round(i * board_px / n) for i in range(n + 1)]
        opt_px = self.app.surface.get_at((bx + edges[5] + 4, by + edges[5] + 4))[:3]
        self.assertEqual(opt_px, gd_gfx.GD_ALLY_TILE_RGB)

        # Server confirms ally_added (5,5) and acks seq=1 while player still at (6,5): no snap-back, (5,5) pruned from optimistic!
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 400,
                "players": [
                    {**self.app.game_players[0], "x": 5, "y": 5, "last_move_seq": 1},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"ally_added": [[5, 5]]},
            },
            now=10.4,
        )
        self.assertEqual(self.app._local_owned_pos, (6, 5))
        self.assertNotIn((5, 5), self.app._optimistic_ally_tiles)
        self.assertIn((6, 5), self.app._optimistic_ally_tiles)
        self.assertEqual([s for s, _, _, _ in self.app._unacked_steps], [2])

        # Optimistic tile (6, 5) expires cleanly after 1.5s TTL if unconfirmed
        self.app._prune_optimistic_ally_tiles(11.8)
        self.assertNotIn((6, 5), self.app._optimistic_ally_tiles)

        # Step LEFT back to (5, 5) and aim DOWN -> exact ray hits unit 701 at (5, 8)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a, mod=0, unicode="a"), now=12.0)
        self.assertEqual(self.app._local_owned_pos, (5, 5))
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0, unicode=""), now=12.05)
        played.clear()
        self.app.gd_lasers.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=12.1)
        self.assertEqual(shoot_calls[-1], ("DOWN", 5, 5, 701))
        self.assertEqual(len(self.app.gd_lasers), 1)
        self.assertEqual(self.app.gd_lasers[0][:4], (5, 5, 5, 8))
        self.assertTrue(self.app.gd_lasers[0][5])
        self.assertEqual(played, ["laser"])

        # Host echoes matching LASER_FIRED for p1 within 0.30s -> deduplicated (no double beam or double SFX!)
        played.clear()
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 2200,
                "players": [{**self.app.game_players[0], "x": 5, "y": 5, "aim_dir": "DOWN", "last_move_seq": 3}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [
                    {"kind": "LASER_FIRED", "player_id": "p1", "x0": 5, "y0": 5, "x1": 5, "y1": 8, "hit": "enemy_unit"},
                    {"kind": "LASER_FIRED", "player_id": "p2", "x0": 2, "y0": 5, "x1": 2, "y1": 8, "hit": None},
                ],
                "gd": {"units": [[702, 1, 3, 6, 9, 6, 9, 0.0, protocol.GD_UNIT_KIND_NORMAL]]},
            },
            now=12.2,
        )
        # Only remote p2's beam was added (total 2 beams, not 3), and SFX played once (for p2)
        self.assertEqual(len(self.app.gd_lasers), 2)
        self.assertEqual(played, ["laser"])

        # Shoot DOWN again when only off-axis unit 702 at (6, 9) (perp=1, along=4) remains -> straight ray ONLY (no diagonal lock!)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=12.35)
        self.assertEqual(shoot_calls[-1], ("DOWN", 5, 5, None))
        self.assertEqual(self.app.gd_lasers[-1][:4], (5, 5, 5, 13))
        self.assertFalse(self.app.gd_lasers[-1][5])
        self.assertEqual(self.app._gd_pending_local_shots, 1)

        # High-RTT (>300 ms) host echo for p1's shot at now=12.80 (dt=0.45s > 0.30s) is STILL deduplicated via _gd_pending_local_shots > 0!
        lasers_before = len(self.app.gd_lasers)
        played.clear()
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 2800,
                "players": [{**self.app.game_players[0], "x": 5, "y": 5, "aim_dir": "DOWN", "last_move_seq": 3}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [
                    {"kind": "LASER_FIRED", "player_id": "p1", "x0": 5, "y0": 5, "x1": 5, "y1": 13, "hit": None},
                ],
                "gd": {},
            },
            now=12.80,
        )
        self.assertEqual(len(self.app.gd_lasers), lasers_before)
        self.assertEqual(played, [])
        self.assertEqual(self.app._gd_pending_local_shots, 0)

        # Idle drift healing: when not moving for >2.0s with empty _unacked_steps, even a 1-tile discrepancy heals cleanly
        self.app._local_owned_pos = (6, 5)
        self.app._unacked_steps.clear()
        self.app._last_local_move_ts = 10.0
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 2900,
                "players": [{**self.app.game_players[0], "x": 5, "y": 5, "last_move_seq": 3}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=12.85,
        )
        self.assertEqual(self.app._local_owned_pos, (5, 5))

        # KO & Revive resync _local_owned_pos to server position cleanly
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 3000,
                "players": [{**self.app.game_players[0], "x": 2, "y": 5, "knocked_out": True, "last_move_seq": 3}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=13.0,
        )
        self.assertEqual(self.app._local_owned_pos, (2, 5))
        self.app._local_owned_pos = (9, 9)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 3500,
                "players": [{**self.app.game_players[0], "x": 2, "y": 5, "knocked_out": False, "last_move_seq": 3}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=13.5,
        )
        self.assertEqual(self.app._local_owned_pos, (2, 5))

        # 3. Tiles Coloring optimistic painting (respects takeover_tiles=False vs True)
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_TILES,
                "grid_size": 8,
                "walls": [[0] * 8 for _ in range(8)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 120,
                "countdown_sec": 0.0,
                "takeover_tiles": False,
                "initial_painted": [[0, 0, 0], [2, 0, 1]],
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 120.0,
                    "elapsed_ms": 0,
                    "players": [{"player_id": "p1", "username": "Ace", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None}],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 62,
                    "events": [],
                },
            },
            now=20.0,
        )
        # Step onto unpainted (1, 0) -> painted slot 0 immediately; step onto opponent (2, 0) with takeover=False -> stays slot 1
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=20.1)
        self.assertEqual(self.app.painted.get((1, 0)), 0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=20.2)
        self.assertEqual(self.app.painted.get((2, 0)), 1)

        # With takeover_tiles=True: stepping onto opponent tile overwrites optimistically with slot 0!
        self.app.takeover_tiles = True
        self.app.painted[(3, 0)] = 2
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=20.3)
        self.assertEqual(self.app.painted.get((3, 0)), 0)

    def test_stuck_movement_cleared_on_settings_f11_focus_ko_rebind_keyup_and_os_watchdog(self) -> None:
        from unittest import mock
        import pygame

        moves: list[tuple[int, int, int]] = []
        shoots: list[str | None] = []

        class StubClient:
            def send_move_pos(self, x: int, y: int, seq: int, steps: list[list[int]] | None = None) -> None:
                moves.append((x, y, seq))

            def send_shoot(
                self,
                direction: str | None = None,
                x: int | None = None,
                y: int | None = None,
                target_unit_id: int | None = None,
            ) -> None:
                shoots.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.local_player_id = "p1"
        n = 16
        gd_start_pkt = {
            "type": "GAME_START",
            "gamemode": protocol.MODE_GROUND,
            "grid_size": n,
            "walls": [[0] * n for _ in range(n)],
            "start_tile": None,
            "exit_tile": None,
            "duration_sec": 0,
            "countdown_sec": 0.0,
            "initial_painted": [],
            "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
            "state": {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 0,
                "players": [
                    {
                        "player_id": "p1",
                        "username": "Alice",
                        "slot": 0,
                        "x": 8,
                        "y": 8,
                        "hp": 100.0,
                        "lives": 2,
                        "knocked_out": False,
                        "aim_dir": "RIGHT",
                        "reload_cd": 0.0,
                        "yellow_coins": 0,
                        "red_coins": 0,
                        "medkit_cd": 0.0,
                        "ally_buy_cd": 0.0,
                        "last_move_seq": 0,
                    },
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
        }
        self.app._handle_game_start(gd_start_pkt, now=1.0)

        def _hold_all(ts: float) -> None:
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=0, unicode="w"), now=ts)
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=ts)
            self.app._lmb_shoot_held = True
            self.assertEqual(self.app._held_move_keys, [pygame.K_w])
            self.assertTrue(self.app._space_held)
            self.assertTrue(self.app._lmb_shoot_held)

        def _assert_all_cleared() -> None:
            self.assertEqual(self.app._held_move_keys, [])
            self.assertFalse(self.app._space_held)
            self.assertFalse(self.app._lmb_shoot_held)
            self.assertEqual(self.app._next_move_repeat_at, 0.0)
            self.assertEqual(self.app._next_shoot_repeat_at, 0.0)

        # 1. Opening Settings clears held inputs; releasing W while Settings is open is NEVER swallowed
        _hold_all(2.0)
        self.app._open_settings()
        _assert_all_cleared()
        # Even if a held key existed while _settings_open is True, KEYUP via _process_pygame_events removes it
        self.app._held_move_keys = [pygame.K_w]
        self.app._space_held = True
        with mock.patch("pygame.event.get", return_value=[
            pygame.event.Event(pygame.KEYUP, key=pygame.K_w, mod=0),
            pygame.event.Event(pygame.KEYUP, key=pygame.K_SPACE, mod=0),
        ]):
            self.app._process_pygame_events(2.1)
        self.assertEqual(self.app._held_move_keys, [])
        self.assertFalse(self.app._space_held)

        # Entering keybind rebind & closing Settings clear held inputs
        self.app._held_move_keys = [pygame.K_d]
        self.app._begin_rebind("move_up")
        self.assertEqual(self.app._held_move_keys, [])
        self.assertEqual(self.app._settings_rebind_action, "move_up")
        self.app._held_move_keys = [pygame.K_a]
        self.app._close_settings(apply_changes=False)
        _assert_all_cleared()

        # 2. Toggling fullscreen (F11) clears held inputs so dropped Windows KEYUP never sticks
        _hold_all(3.0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0, unicode=""), now=3.05)
        _assert_all_cleared()
        self.app._toggle_fullscreen()  # restore windowed

        # 3. Mouse leaving window (APPMOUSEFOCUS) must NOT cancel held movement/shooting
        _hold_all(3.5)
        with mock.patch("pygame.event.get", return_value=[
            pygame.event.Event(pygame.ACTIVEEVENT, gain=0, state=pygame.APPMOUSEFOCUS),
        ]):
            self.app._process_pygame_events(3.55)
        self.assertEqual(self.app._held_move_keys, [pygame.K_w])
        self.assertTrue(self.app._space_held)
        self.assertTrue(self.app._lmb_shoot_held)

        # Focus/window loss events (APPINPUTFOCUS, APPACTIVE, WINDOWFOCUSLOST, WINDOWMINIMIZED, WINDOWHIDDEN, KEYMAPCHANGED)
        focus_events = [
            pygame.event.Event(pygame.ACTIVEEVENT, gain=0, state=pygame.APPINPUTFOCUS),
            pygame.event.Event(pygame.ACTIVEEVENT, gain=0, state=pygame.APPACTIVE),
        ]
        for ev_name in ("WINDOWFOCUSLOST", "WINDOWMINIMIZED", "WINDOWHIDDEN", "KEYMAPCHANGED"):
            ev_type = getattr(pygame, ev_name, None)
            if ev_type is not None:
                focus_events.append(pygame.event.Event(ev_type))
        for idx, ev in enumerate(focus_events):
            _hold_all(4.0 + idx * 0.5)
            with mock.patch("pygame.event.get", return_value=[ev]):
                self.app._process_pygame_events(4.1 + idx * 0.5)
            _assert_all_cleared()

        # 4. Player KO clears held inputs and blocks latching new held keys while KO'd
        _hold_all(8.0)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 1000,
                "players": [{**self.app.game_players[0], "knocked_out": True, "hp": 0.0}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=8.1,
        )
        _assert_all_cleared()
        # Pressing W / Space while KO'd must NOT latch into _held_move_keys or _space_held
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=0, unicode="w"), now=8.2)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=8.2)
        self.assertEqual(self.app._held_move_keys, [])
        self.assertFalse(self.app._space_held)
        # Revive: no phantom auto-walk/auto-shoot
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 1500,
                "players": [{**self.app.game_players[0], "knocked_out": False, "hp": 100.0}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=8.5,
        )
        moves_before = len(moves)
        shoots_before = len(shoots)
        self.app.render_frame(9.0)
        self.assertEqual(len(moves), moves_before)
        self.assertEqual(len(shoots), shoots_before)

        # 5. Live OS key-state watchdog (non-dummy driver): prunes released keys/LMB and clears on unfocused
        _hold_all(10.0)
        self.app._held_move_keys = [pygame.K_w, pygame.K_d]
        with mock.patch.dict(os.environ, {"SDL_VIDEODRIVER": "windows"}):
            # 5a. Focused: K_w released in OS, K_d still held, Space released, LMB released outside window
            fake_pressed = {pygame.K_w: False, pygame.K_d: True, pygame.K_SPACE: False}
            with mock.patch("pygame.key.get_focused", return_value=True), \
                 mock.patch("pygame.key.get_pressed", return_value=fake_pressed), \
                 mock.patch("pygame.mouse.get_pressed", return_value=(False, False, False)):
                self.app._sync_live_os_held_inputs()
            self.assertEqual(self.app._held_move_keys, [pygame.K_d])
            self.assertFalse(self.app._space_held)
            self.assertFalse(self.app._lmb_shoot_held)

            # 5b. Unfocused window clears all held inputs immediately
            self.app._space_held = True
            self.app._lmb_shoot_held = True
            with mock.patch("pygame.key.get_focused", return_value=False):
                self.app._sync_live_os_held_inputs()
            _assert_all_cleared()

        # 6. GD tutorial start, GAME_OVER, lobby return, and disconnect all clear held inputs
        _hold_all(11.0)
        self.app._start_gd_tutorial(now=11.05)
        _assert_all_cleared()
        self.app._close_gd_tutorial(restore_smooth=False)

        _hold_all(12.0)
        self.app._handle_lobby_state({"type": "LOBBY_STATE", "players": [], "settings": protocol.default_lobby_settings()})
        _assert_all_cleared()

        self.app._handle_game_start(gd_start_pkt, now=13.0)
        _hold_all(13.1)
        self.app._leave_room()
        _assert_all_cleared()

    def test_modifier_combos_countdown_hold_and_rapid_direction_switch_at_tuned_rates(self) -> None:
        import pygame

        move_pos_log: list[tuple[int, int, int]] = []
        shoots: list[str | None] = []

        class StubClient:
            def send_move_pos(self, x: int, y: int, seq: int, steps: list[list[int]] | None = None) -> None:
                move_pos_log.append((x, y, seq))

            def send_shoot(
                self,
                direction: str | None = None,
                x: int | None = None,
                y: int | None = None,
                target_unit_id: int | None = None,
            ) -> None:
                shoots.append(direction)

            def close(self) -> None:
                pass

        self.app.client = StubClient()
        self.app.local_player_id = "p1"
        n = 20
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 3.0,
                "initial_painted": [],
                "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "countdown_sec": 3.0,
                    "elapsed_ms": 0,
                    "players": [
                        {
                            "player_id": "p1",
                            "username": "Ace",
                            "slot": 0,
                            "x": 10,
                            "y": 10,
                            "hp": 100.0,
                            "lives": 2,
                            "knocked_out": False,
                            "aim_dir": "RIGHT",
                            "reload_cd": 0.0,
                            "yellow_coins": 0,
                            "red_coins": 0,
                            "medkit_cd": 0.0,
                            "ally_buy_cd": 0.0,
                            "last_move_seq": 0,
                        },
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=10.0,
        )
        # Disable auto-tutorial for this movement test
        self.app.user_settings["display"]["show_gd_tutorial"] = False

        # 1. Modifier combos (Alt+W, Ctrl+D, Win/Meta+D, Alt+Space) are NEVER added to held inputs
        for key, mod in (
            (pygame.K_w, pygame.KMOD_LALT),
            (pygame.K_d, pygame.KMOD_LCTRL),
            (pygame.K_d, pygame.KMOD_LMETA),
            (pygame.K_SPACE, pygame.KMOD_LALT),
            (pygame.K_w, pygame.KMOD_RCTRL),
        ):
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode=""), now=10.5)
        self.assertEqual(self.app._held_move_keys, [])
        self.assertFalse(self.app._space_held)
        self.assertEqual(move_pos_log, [])
        self.assertEqual(shoots, [])

        # 2. Holding D during countdown then server snapping countdown_sec=0.0 early starts moving immediately!
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=12.2)
        self.assertEqual(self.app._held_move_keys, [pygame.K_d])
        self.assertEqual(move_pos_log, [])
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "countdown_sec": 0.0,
                "elapsed_ms": 0,
                "players": self.app.game_players,
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=12.6,
        )
        self.app.render_frame(12.6)
        self.assertEqual(move_pos_log, [(11, 10, 1)])
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_d, mod=0))

        # 3. Shift+W (non-blocking modifier) still moves normally; rapid W held -> D tap -> D up -> W resumes cleanly
        move_pos_log.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_w, mod=pygame.KMOD_LSHIFT, unicode="W"), now=14.00)
        self.assertEqual(self.app._local_owned_pos, (11, 9))
        # Tap D while holding W
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=14.05)
        self.assertEqual(self.app._local_owned_pos, (12, 9))
        self.assertEqual(self.app._held_move_keys, [pygame.K_w, pygame.K_d])
        # Release D -> W stays held and resumes UP after 0.12s (at 14.17), then repeats every 1/8.4s (~14.29)
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_d, mod=0))
        self.assertEqual(self.app._held_move_keys, [pygame.K_w])
        self.app.render_frame(14.15)
        self.assertEqual(self.app._local_owned_pos, (12, 9))
        self.app.render_frame(14.17)
        self.assertEqual(self.app._local_owned_pos, (12, 8))
        self.app.render_frame(14.29)
        self.assertEqual(self.app._local_owned_pos, (12, 7))
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_w, mod=0))
        self.app.render_frame(15.0)
        self.assertEqual(self.app._local_owned_pos, (12, 7))

        # 4. Sustained 1/6s hold shooting fires cleanly above LOCAL_SHOOT_COOLDOWN_SEC (0.10s)
        shoots.clear()
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=16.00)
        for step_i in range(1, 7):
            self.app.render_frame(16.00 + step_i * (1.0 / 6.0) + 0.002)
        self.assertEqual(len(shoots), 7)
        self.app._handle_keyup(pygame.event.Event(pygame.KEYUP, key=pygame.K_SPACE, mod=0))

    def test_gd_damage_hit_flash_and_low_hp_creeping_vignette(self) -> None:
        # 1. Verify exact user-approved preset constants
        self.assertEqual(ui_app.GD_HIT_FLASH_COLOR, (239, 68, 68))
        self.assertAlmostEqual(ui_app.GD_HIT_FLASH_PEAK_OPACITY, 0.43, places=4)
        self.assertAlmostEqual(ui_app.GD_HIT_FLASH_FADE_IN_SEC, 0.050, places=4)
        self.assertAlmostEqual(ui_app.GD_HIT_FLASH_HOLD_SEC, 0.025, places=4)
        self.assertAlmostEqual(ui_app.GD_HIT_FLASH_FADE_OUT_SEC, 0.590, places=4)
        self.assertEqual(ui_app.GD_HIT_FLASH_SPREAD_PCT, 23)
        self.assertAlmostEqual(ui_app.GD_LOW_HP_THRESHOLD_PCT, 49.0, places=4)
        self.assertAlmostEqual(ui_app.GD_LOW_HP_MAX_OPACITY, 0.81, places=4)
        self.assertEqual(ui_app.GD_LOW_HP_CREEP_SPREAD_PCT, 52)
        self.assertFalse(ui_app.GD_LOW_HP_HEARTBEAT_PULSE)

        # 2. Damage scaling (monotonic, clamped <= 0.85)
        p10 = self.app._compute_gd_hit_peak_alpha(10.0)
        p20 = self.app._compute_gd_hit_peak_alpha(20.0)
        p30 = self.app._compute_gd_hit_peak_alpha(30.0)
        p99 = self.app._compute_gd_hit_peak_alpha(99.0)
        self.assertLess(p10, p20)
        self.assertLess(p20, p30)
        self.assertAlmostEqual(p20, 0.43, places=4)
        self.assertLessEqual(p99, 0.85)

        n = 16
        self.app.local_player_id = "p1"
        self.app.user_settings["display"]["show_gd_tutorial"] = False

        def _make_state(hp: float, ko: bool = False) -> dict:
            return {
                "type": "STATE_UPDATE",
                "remaining_sec": 0.0,
                "elapsed_ms": 1000,
                "players": [
                    {
                        "player_id": "p1",
                        "username": "Alice",
                        "slot": 0,
                        "x": 8,
                        "y": 8,
                        "hp": hp,
                        "lives": 2,
                        "knocked_out": ko,
                        "aim_dir": "RIGHT",
                        "reload_cd": 0.0,
                        "yellow_coins": 0,
                        "red_coins": 0,
                        "medkit_cd": 0.0,
                        "ally_buy_cd": 0.0,
                    },
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            }

        gd_start_pkt = {
            "type": "GAME_START",
            "gamemode": protocol.MODE_GROUND,
            "grid_size": n,
            "walls": [[0] * n for _ in range(n)],
            "start_tile": None,
            "exit_tile": None,
            "duration_sec": 0,
            "countdown_sec": 0.0,
            "initial_painted": [],
            "gd_init": {"difficulty": protocol.GD_DIFF_MEDIUM, "pois": [], "ally_tiles": [], "enemy_tiles": [], "max_enemy_level": 5},
            "state": _make_state(100.0),
        }
        self.app._handle_game_start(gd_start_pkt, now=1.0)
        self.assertFalse(self.app._gd_hit_flash_active)
        self.assertEqual(self.app._sample_gd_hit_flash_alpha(1.0), 0.0)

        # 3. Taking 20 dmg triggers hit flash and follows 0ms -> 50ms -> 75ms -> 665ms -> 0 envelope
        self.app._apply_state_update(_make_state(80.0), now=2.000)
        self.assertTrue(self.app._gd_hit_flash_active)
        self.assertAlmostEqual(self.app._sample_gd_hit_flash_alpha(2.000), 0.0, places=4)
        a_mid_in = self.app._sample_gd_hit_flash_alpha(2.025)
        self.assertGreater(a_mid_in, 0.20)
        self.assertLess(a_mid_in, p20)
        self.assertAlmostEqual(self.app._sample_gd_hit_flash_alpha(2.050), p20, places=4)
        self.assertAlmostEqual(self.app._sample_gd_hit_flash_alpha(2.075), p20, places=4)
        a_mid_out = self.app._sample_gd_hit_flash_alpha(2.350)
        self.assertGreater(a_mid_out, 0.05)
        self.assertLess(a_mid_out, p20)
        self.assertEqual(self.app._sample_gd_hit_flash_alpha(2.665), 0.0)
        self.assertFalse(self.app._gd_hit_flash_active)

        # 4. Rapid hit refresh (inside 0.18s hurt SFX cooldown) smoothly boosts flash without dropping
        self.app._apply_state_update(_make_state(70.0), now=3.000)
        a_before = self.app._sample_gd_hit_flash_alpha(3.060)
        self.app._apply_state_update(_make_state(60.0), now=3.060)
        self.assertTrue(self.app._gd_hit_flash_active)
        self.assertGreaterEqual(self.app._gd_hit_flash_peak_alpha, a_before)
        self.assertAlmostEqual(self.app._sample_gd_hit_flash_alpha(3.060), a_before, places=4)

        # 5. Low-HP creeping vignette: off at >= 49%, active below 49%, monotonic up to 0.81 / 52%, zero heartbeat pulse
        self.assertEqual(self.app._compute_gd_low_hp_target({"hp": 100.0, "knocked_out": False}), (0.0, 0.0, 0.0))
        self.assertEqual(self.app._compute_gd_low_hp_target({"hp": 49.0, "knocked_out": False}), (0.0, 0.0, 0.0))
        a40, sp40, _ = self.app._compute_gd_low_hp_target({"hp": 40.0, "knocked_out": False})
        a20, sp20, _ = self.app._compute_gd_low_hp_target({"hp": 20.0, "knocked_out": False})
        a01, sp01, _ = self.app._compute_gd_low_hp_target({"hp": 1.0, "knocked_out": False})
        self.assertGreater(a40, 0.0)
        self.assertLess(a40, a20)
        self.assertLess(a20, a01)
        self.assertLessEqual(a01, 0.81)
        self.assertGreater(a01, 0.75)
        self.assertGreaterEqual(sp40, 12.0)
        self.assertLess(sp40, sp20)
        self.assertLess(sp20, sp01)
        self.assertLessEqual(sp01, 52.0)
        self.assertGreater(sp01, 50.0)

        # Steady over time (no heartbeat oscillation) & headless rendering with cached textures
        self.app._apply_state_update(_make_state(15.0), now=5.0)
        for step in range(40):
            self.app.render_frame(5.0 + step * 0.05)
        steady_a1 = self.app._gd_low_hp_disp_alpha
        steady_sp1 = self.app._gd_low_hp_disp_spread
        self.app.render_frame(7.5)
        self.app.render_frame(7.8)
        self.assertAlmostEqual(self.app._gd_low_hp_disp_alpha, steady_a1, places=3)
        self.assertAlmostEqual(self.app._gd_low_hp_disp_spread, steady_sp1, places=3)
        self.assertGreater(len(self.app._gd_vignette_cache), 0)
        self.assertLessEqual(len(self.app._gd_vignette_cache), ui_app._GD_VIGNETTE_CACHE_MAX)

        # Corner pixel visibly tinted red when low-HP creep is active
        corner_r, corner_g, corner_b = self.app.surface.get_at((2, 2))[:3]
        self.assertGreater(corner_r, corner_g + 40)
        self.assertGreater(corner_r, corner_b + 40)

        # Verify 4-strip edge vignette helper tints corners cleanly while leaving center 100% untouched & fast (< 2ms/frame)
        import time as _time
        import pygame

        blank = pygame.Surface((self.app.win_w, self.app.win_h))
        blank.fill((0, 0, 0))
        top_s, bot_s, left_s, right_s, bw, bh = ui_app.build_edge_vignette_strips(
            self.app.win_w, self.app.win_h, ui_app.GD_LOW_HP_CREEP_COLOR, 52.0, 0.81
        )
        self.assertLess(bw, self.app.win_w // 2)
        self.assertLess(bh, self.app.win_h // 2)
        blank.blit(top_s, (0, 0))
        blank.blit(bot_s, (0, self.app.win_h - bh))
        blank.blit(left_s, (0, 0))
        blank.blit(right_s, (self.app.win_w - bw, 0))
        self.assertEqual(blank.get_at((self.app.win_w // 2, self.app.win_h // 2))[:3], (0, 0, 0))
        cr, cg, cb = blank.get_at((2, 2))[:3]
        self.assertGreater(cr, cg + 40)
        self.assertGreater(cr, cb + 40)
        me_low = self.app._local_game_player()
        t_bench0 = _time.perf_counter()
        for idx_b in range(30):
            self.app._render_gd_damage_overlay(me_low, 7.85 + idx_b * 0.016)
        avg_ms = ((_time.perf_counter() - t_bench0) / 30.0) * 1000.0
        self.assertLess(avg_ms, 5.0, f"4-strip cached damage overlay too slow: {avg_ms:.2f}ms/frame")

        # Settings modal renders cleanly on top without errors
        self.app._open_settings()
        self.app.render_frame(8.0)
        self.app._close_settings(apply_changes=False)

        # Healing above 49% eases low-HP creep cleanly back to 0.0
        self.app._apply_state_update(_make_state(85.0), now=9.0)
        for step in range(40):
            self.app.render_frame(9.0 + step * 0.05)
        self.assertEqual(self.app._gd_low_hp_disp_alpha, 0.0)
        self.assertEqual(self.app._gd_low_hp_disp_spread, 0.0)

        # 6. Clears cleanly on KO, GAME_OVER, lobby return, GAME_START, and disconnect
        self.app._apply_state_update(_make_state(20.0), now=12.0)
        self.app.render_frame(12.05)
        self.assertTrue(self.app._gd_hit_flash_active)
        self.assertGreater(self.app._gd_low_hp_disp_alpha, 0.0)
        self.app._apply_state_update(_make_state(0.0, ko=True), now=12.1)
        self.assertFalse(self.app._gd_hit_flash_active)
        self.assertEqual(self.app._gd_low_hp_disp_alpha, 0.0)

        # GAME_OVER clears indicators
        self.app._handle_game_start(gd_start_pkt, now=13.0)
        self.app._apply_state_update(_make_state(20.0), now=13.1)
        self.app.render_frame(13.15)
        self.assertTrue(self.app._gd_hit_flash_active)

        class _GameOverClient:
            def poll_events(self) -> list[dict]:
                return [{"type": "GAME_OVER", "gamemode": protocol.MODE_GROUND, "winner": "ALLY", "reason": "ALLY_VICTORY", "leaderboard": []}]

            def close(self) -> None:
                pass

        self.app.client = _GameOverClient()
        self.app._poll_network_events(13.2)
        self.assertFalse(self.app._gd_hit_flash_active)
        self.assertEqual(self.app._gd_low_hp_disp_alpha, 0.0)

        # Lobby return & disconnect clear indicators
        self.app._handle_game_start(gd_start_pkt, now=14.0)
        self.app._apply_state_update(_make_state(25.0), now=14.1)
        self.app.render_frame(14.15)
        self.app._handle_lobby_state({"type": "LOBBY_STATE", "players": [], "settings": protocol.default_lobby_settings()})
        self.assertFalse(self.app._gd_hit_flash_active)
        self.assertEqual(self.app._gd_low_hp_disp_alpha, 0.0)

        self.app._handle_game_start(gd_start_pkt, now=15.0)
        self.app._apply_state_update(_make_state(25.0), now=15.1)
        self.app.render_frame(15.15)
        self.app._leave_room()
        self.assertFalse(self.app._gd_hit_flash_active)
        self.assertEqual(self.app._gd_low_hp_disp_alpha, 0.0)

    def test_match_id_gate_leaderboard_to_lobby_reset_and_fault_isolation(self) -> None:
        from unittest import mock
        import pygame

        temp_crash_log = Path(self._tmp_settings_dir.name) / "crash.log"
        self.app._crash_log_path = temp_crash_log
        self.app.local_player_id = "p1"
        self.app.user_settings["display"]["show_gd_tutorial"] = False

        # 1. Start Game 2 (match_id=2, state_seq=1)
        n = 12
        game2_start = {
            "type": "GAME_START",
            "match_id": 2,
            "gamemode": protocol.MODE_GROUND,
            "grid_size": n,
            "walls": [[1] * n for _ in range(n)],
            "start_tile": None,
            "exit_tile": None,
            "duration_sec": 0,
            "countdown_sec": 0.0,
            "initial_painted": [[0, 0, 0]],
            "gd_init": {
                "difficulty": protocol.GD_DIFF_MEDIUM,
                "pois": [{"id": 0, "x": 2, "y": 2, "span": 3, "owner": "ALLY", "hp": 100.0}],
                "ally_tiles": [[2, 2], [3, 2]],
                "enemy_tiles": [[9, 9]],
                "max_enemy_level": 5,
            },
            "state": {
                "type": "STATE_UPDATE",
                "match_id": 2,
                "state_seq": 1,
                "remaining_sec": 0.0,
                "elapsed_ms": 0,
                "players": [
                    {
                        "player_id": "p1",
                        "username": "Alice",
                        "slot": 0,
                        "x": 2,
                        "y": 2,
                        "hp": 100.0,
                        "lives": 2,
                        "knocked_out": False,
                        "aim_dir": "RIGHT",
                        "reload_cd": 0.0,
                        "yellow_coins": 0,
                        "red_coins": 0,
                        "medkit_cd": 0.0,
                        "ally_buy_cd": 0.0,
                    },
                ],
                "fruits": [{"id": 1, "x": 4, "y": 4}],
                "waves_left": 1,
                "unpainted_left": 10,
                "events": [],
                "gd": {"units": [[10, 1, 1, 8, 8, 8, 8, 1.0, protocol.GD_UNIT_KIND_NORMAL]]},
            },
        }
        self.app._handle_game_start(game2_start, now=10.0)
        self.assertEqual(self.app.screen, "GAME")
        self.assertEqual(self.app._active_match_id, 2)
        self.assertEqual(self.app._last_state_seq, 1)

        # Stale Game-1 STATE_UPDATE (match_id=1, state_seq=500) must be dropped without poisoning _last_state_seq
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "match_id": 1,
                "state_seq": 500,
                "remaining_sec": 99.0,
                "elapsed_ms": 99999,
                "players": [{**self.app.game_players[0], "x": 11, "y": 11, "hp": 10.0}],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {},
            },
            now=10.1,
        )
        self.assertEqual(self.app._last_state_seq, 1)
        self.assertEqual(self.app.game_players[0]["x"], 2)
        self.assertEqual(self.app.game_players[0]["hp"], 100.0)

        # Legitimate Game-2 STATE_UPDATE (match_id=2, state_seq=2) is applied normally
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "match_id": 2,
                "state_seq": 2,
                "remaining_sec": 0.0,
                "elapsed_ms": 200,
                "players": [{**self.app.game_players[0], "x": 3, "y": 2, "hp": 90.0}],
                "fruits": [{"id": 1, "x": 4, "y": 4}],
                "waves_left": 1,
                "unpainted_left": 10,
                "events": [],
                "gd": {},
            },
            now=10.2,
        )
        self.assertEqual(self.app._last_state_seq, 2)
        self.assertEqual(self.app.game_players[0]["x"], 3)

        # 2. GAME_OVER -> LEADERBOARD drops late STATE_UPDATEs, then LEADERBOARD -> LOBBY wipes all GD & match state
        class _EndClient:
            def __init__(self, pkts: list[dict]) -> None:
                self._pkts = list(pkts)

            def poll_events(self) -> list[dict]:
                out, self._pkts = self._pkts, []
                return out

            def close(self) -> None:
                pass

        self.app.client = _EndClient(
            [{"type": "GAME_OVER", "gamemode": protocol.MODE_GROUND, "winner": "ALLY", "reason": "ALLY_VICTORY", "leaderboard": []}]
        )
        self.app._poll_network_events(11.0)
        self.assertEqual(self.app.screen, "LEADERBOARD")
        self.assertEqual(self.app._active_match_id, 0)
        self.assertEqual(self.app._last_state_seq, 0)

        # Late STATE_UPDATE while on LEADERBOARD is ignored and does not touch _last_state_seq
        self.app._apply_state_update(
            {"type": "STATE_UPDATE", "match_id": 2, "state_seq": 777, "players": [{"player_id": "p1", "x": 9, "y": 9}]},
            now=11.1,
        )
        self.assertEqual(self.app._last_state_seq, 0)

        # Incoming LOBBY_STATE while on LEADERBOARD caches silently without yanking off Leaderboard;
        # clicking [ RETURN TO LOBBY ] transitions LEADERBOARD -> LOBBY and wipes all GD & match state
        self.app._local_owned_pos = (5, 5)
        self.app._handle_lobby_state(
            {"type": "LOBBY_STATE", "players": [{"player_id": "p1", "username": "Alice", "slot": 0, "is_host": True}], "settings": protocol.default_lobby_settings()}
        )
        self.assertEqual(self.app.screen, "LEADERBOARD")
        self.app._on_click_return_lobby()
        self.assertEqual(self.app.screen, "LOBBY")
        self.assertEqual(self.app._active_match_id, 0)
        self.assertEqual(self.app._last_state_seq, 0)
        self.assertIsNone(self.app._local_owned_pos)
        self.assertEqual(self.app.gd_pois, [])
        self.assertEqual(self.app.gd_ally_tiles, set())
        self.assertEqual(self.app.gd_enemy_tiles, set())
        self.assertEqual(self.app.gd_units, [])
        self.assertEqual(self.app.walls, [])
        self.assertEqual(self.app.painted, {})
        self.assertEqual(self.app.fruits, [])
        self.assertEqual(self.app.game_players, [])

        # Late STATE_UPDATE while in LOBBY is also dropped
        self.app._apply_state_update(
            {"type": "STATE_UPDATE", "state_seq": 888, "players": [{"player_id": "p1", "x": 1, "y": 1}]},
            now=11.5,
        )
        self.assertEqual(self.app._last_state_seq, 0)
        self.assertEqual(self.app.game_players, [])

        # 3. VIDEORESIZE pygame.error is caught cleanly without crashing or clobbering window state
        prev_w, prev_h = self.app.win_w, self.app.win_h
        prev_surf = self.app.surface
        with mock.patch("pygame.event.get", return_value=[pygame.event.Event(pygame.VIDEORESIZE, w=1280, h=760)]), \
             mock.patch("pygame.display.set_mode", side_effect=pygame.error("display lost")):
            self.app._process_pygame_events(20.0)
        self.assertEqual((self.app.win_w, self.app.win_h), (prev_w, prev_h))
        self.assertIs(self.app.surface, prev_surf)
        self.assertTrue(temp_crash_log.exists())
        self.assertIn("VIDEORESIZE", temp_crash_log.read_text(encoding="utf-8"))

        # 4. Malformed packet fault inside _poll_network_events is isolated; next valid packet still processes
        self.app._last_fault_log_ts = -100.0
        self.app.client = _EndClient(
            [
                {"type": "GAME_START", "match_id": "bad_int_crash"},
                {"type": "ERROR", "message": "Still alive after bad packet"},
            ]
        )
        self.app._poll_network_events(25.0)
        self.assertEqual(self.app.status_toast, "Still alive after bad packet")
        self.assertIn("PACKET:GAME_START", temp_crash_log.read_text(encoding="utf-8"))

        # 5. Fault inside run() frame rendering is isolated and logged instead of crashing host app
        self.app._last_fault_log_ts = -100.0
        self.app.running = True
        calls = {"n": 0}

        def _flaky_render(now_arg: float) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient render boom")
            self.app.running = False

        with mock.patch.object(self.app, "_process_pygame_events"), \
             mock.patch.object(self.app, "_drain_worker_queue"), \
             mock.patch.object(self.app, "_poll_network_events"), \
             mock.patch.object(self.app, "render_frame", side_effect=_flaky_render), \
             mock.patch.object(self.app, "shutdown"), \
             mock.patch("pygame.display.flip"), \
             mock.patch.object(self.app, "clock", mock.MagicMock()):
            self.app.run()
        self.assertEqual(calls["n"], 2)
        self.assertIn("RENDER", temp_crash_log.read_text(encoding="utf-8"))

    def test_phase_b_2page_leaderboard_timelapse_victory_flood_gif_export_and_independent_lobby(self) -> None:
        import io
        import pygame

        n = 10
        walls = [[0] * n for _ in range(n)]
        walls[5][4] |= protocol.WALL_RIGHT
        walls[5][5] |= protocol.WALL_LEFT
        self.app.local_player_id = "p2"
        self.app.is_host = False
        self.app.user_settings["display"]["show_gd_tutorial"] = False
        self.app._timelapse_dir = Path(self._tmp_settings_dir.name) / "timelapses"

        def _gd_state(elapsed_ms: int, ally_add: list[list[int]], enemy_add: list[list[int]]) -> dict:
            return {
                "type": "STATE_UPDATE",
                "match_id": 1,
                "remaining_sec": 0.0,
                "elapsed_ms": elapsed_ms,
                "players": [
                    {"player_id": "p1", "username": "Host", "slot": 0, "x": 1, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    {"player_id": "p2", "username": "Guest", "slot": 1, "x": 2, "y": 5, "hp": 100.0, "lives": 2, "knocked_out": False, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 0,
                "events": [],
                "gd": {"ally_added": ally_add, "enemy_added": enemy_add},
            }

        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "match_id": 1,
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": walls,
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [
                        {"id": 0, "x": 1, "y": 5, "span": 3, "owner": "ALLY", "hp": 100.0},
                        {"id": 1, "x": 8, "y": 5, "span": 3, "owner": "ENEMY", "hp": 100.0},
                    ],
                    "ally_tiles": [[1, 5], [2, 5]],
                    "enemy_tiles": [[8, 5], [7, 5]],
                    "max_enemy_level": 5,
                },
                "state": _gd_state(0, [], []),
            },
            now=10.0,
        )
        # Initial t=0 snapshot recorded
        self.assertEqual(len(self.app._tl_frames), 1)
        # Sub-1s tick does not add snapshot; >=1.0s ticks do
        self.app._apply_state_update(_gd_state(500, [[3, 5]], []), now=10.5)
        self.assertEqual(len(self.app._tl_frames), 1)
        self.app._apply_state_update(_gd_state(1100, [[4, 5]], [[6, 5]]), now=11.1)
        self.assertEqual(len(self.app._tl_frames), 2)
        self.app._apply_state_update(_gd_state(2200, [[4, 4]], []), now=12.2)
        self.assertEqual(len(self.app._tl_frames), 3)

        # GAME_OVER appends final snapshot + 16 progressive BFS Victory Flood frames filling 100% of board
        cached_lobby = {
            "type": "LOBBY_STATE",
            "room_code": "MB2-TEST-1234",
            "players": [
                {"player_id": "p1", "username": "Host", "slot": 0, "is_host": True},
                {"player_id": "p2", "username": "Guest", "slot": 1, "is_host": False},
            ],
            "settings": protocol.default_lobby_settings(),
            "post_game_ready": True,
        }
        return_calls: list[bool] = []

        class _StubClient:
            def __init__(self, pkts: list[dict]) -> None:
                self._pkts = list(pkts)

            def poll_events(self) -> list[dict]:
                out, self._pkts = self._pkts, []
                return out

            def send_return_lobby(self) -> None:
                return_calls.append(True)

            def close(self) -> None:
                pass

        self.app.client = _StubClient([
            {
                "type": "GAME_OVER",
                "gamemode": protocol.MODE_GROUND,
                "winner": "ALLY",
                "reason": "ALLY_VICTORY",
                "duration_sec": 3.0,
                "leaderboard": [
                    {"rank": 1, "player_id": "p1", "username": "Host", "slot": 0, "kills": 5, "tiles_cleansed": 12, "pois_captured": 1, "revives": 1},
                    {"rank": 2, "player_id": "p2", "username": "Guest", "slot": 1, "kills": 3, "tiles_cleansed": 8, "pois_captured": 0, "revives": 0},
                ],
                "lobby": cached_lobby,
            }
        ])
        self.app._poll_network_events(13.0)
        self.assertEqual(self.app.screen, "LEADERBOARD")
        self.assertEqual(self.app._tl_page, 0)
        self.assertEqual(self.app._tl_speed, 5)
        self.assertTrue(self.app._tl_show_walls)
        flood_frames = [f for f in self.app._tl_frames if f.get("is_flood")]
        self.assertEqual(len(flood_frames), 16)
        self.assertEqual(len(flood_frames[-1]["ally"]), n * n)
        self.assertEqual(len(flood_frames[-1]["enemy"]), 0)
        # Progressive wave growth across flood frames
        self.assertLess(len(flood_frames[0]["ally"]), len(flood_frames[-1]["ally"]))

        # Page 1 render: has [ VIEW TERRITORY TIMELAPSE -> ] and individual [ RETURN TO LOBBY ] even for Guest
        self.app.render_frame(13.1)
        cids_p1 = {c.cid for c in self.app.controls}
        self.assertIn("btn_view_timelapse", cids_p1)
        self.assertIn("btn_back_lobby", cids_p1)
        self.assertIn("btn_leave_end", cids_p1)
        self.assertNotIn("btn_tl_walls", cids_p1)

        # post_game_ready LOBBY_STATE arriving while Guest is viewing Leaderboard MUST NOT yank screen!
        updated_lobby = dict(cached_lobby, players=cached_lobby["players"] + [{"player_id": "p3", "username": "NewGuy", "slot": 2, "is_host": False}])
        self.app._handle_lobby_state(updated_lobby)
        self.assertEqual(self.app.screen, "LEADERBOARD")
        self.assertEqual(len(self.app.lobby_players), 3)

        # Switch to Page 2 via [ VIEW TERRITORY TIMELAPSE -> ] button, verify controls, [ WALLS: ON/OFF ], 5x default, Space play/pause
        tl_btn = next(c for c in self.app.controls if c.cid == "btn_view_timelapse")
        self.app._handle_mouse_click(tl_btn.rect.center, now=13.2)
        self.assertEqual(self.app._tl_page, 1)
        self.app.render_frame(13.3)
        cids_p2 = {c.cid for c in self.app.controls}
        for req_cid in ("btn_tl_play", "btn_tl_walls", "btn_tl_gif", "btn_tl_back", "btn_back_lobby", "btn_tl_speed_5", "btn_tl_speed_20"):
            self.assertIn(req_cid, cids_p2)

        # Toggle [ WALLS: ON ] -> [ WALLS: OFF ] and verify speed switch + Spacebar pause + Left/Tab back to Page 1
        walls_btn = next(c for c in self.app.controls if c.cid == "btn_tl_walls")
        self.app._handle_mouse_click(walls_btn.rect.center, now=13.4)
        self.assertFalse(self.app._tl_show_walls)
        self.app.render_frame(13.5)

        # Plain LOBBY_STATE (WITHOUT post_game_ready, e.g. host UPDATE_SETTINGS in lobby) while on Page 2 Timelapse
        # MUST NOT yank the guest off Page 2 Timelapse while still updating cached lobby settings!
        plain_settings_update = {
            "type": "LOBBY_STATE",
            "room_code": "MB2-TEST-1234",
            "players": updated_lobby["players"],
            "settings": protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES, "grid_size": 30}),
        }
        self.app._handle_lobby_state(plain_settings_update)
        self.assertEqual(self.app.screen, "LEADERBOARD")
        self.assertEqual(self.app._tl_page, 1)
        self.assertEqual(self.app.lobby_settings["grid_size"], 30)

        self.assertTrue(self.app._tl_playing)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE, mod=0, unicode=" "), now=13.6)
        self.assertFalse(self.app._tl_playing)

        # Pure-Python zero-dep GIF89a export produces a real decodable animated GIF with exact 512x536 dimensions
        gif_out = self.app._timelapse_dir / "test_export.gif"
        saved = ui_app.export_timelapse_gif(
            out_path=gif_out,
            frames=self.app._tl_frames[:4] + self.app._tl_frames[-2:],
            walls=self.app._tl_walls,
            speed=5,
            show_walls=True,
            show_pois=True,
            show_bar=True,
            size=512,
        )
        raw_gif = saved.read_bytes()
        self.assertTrue(raw_gif.startswith(b"GIF89a"))
        self.assertTrue(raw_gif.endswith(b"\x3b"))
        self.assertIn(b"NETSCAPE2.0", raw_gif)
        decoded = pygame.image.load(io.BytesIO(raw_gif))
        self.assertEqual(decoded.get_size(), (512, 536))

        # Switching pages with Left/Right/Tab works cleanly
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT, mod=0, unicode=""), now=13.7)
        self.assertEqual(self.app._tl_page, 0)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0, unicode="\t"), now=13.8)
        self.assertEqual(self.app._tl_page, 1)

        # Guest clicking [ RETURN TO LOBBY ] switches locally to LOBBY immediately without calling send_return_lobby
        self.app.render_frame(13.9)
        ret_btn = next(c for c in self.app.controls if c.cid == "btn_back_lobby")
        self.app._handle_mouse_click(ret_btn.rect.center, now=14.0)
        self.assertEqual(self.app.screen, "LOBBY")
        self.assertEqual(return_calls, [])
        self.assertEqual(len(self.app.lobby_players), 3)

        # Host clicking [ RETURN TO LOBBY ] sends RETURN_LOBBY and transitions to LOBBY
        self.app.is_host = True
        self.app.screen = "LEADERBOARD"
        self.app._on_click_return_lobby()
        self.assertEqual(return_calls, [True])
        self.assertEqual(self.app.screen, "LOBBY")

    def test_phase_b_ko_revive_chevrons_3s_bar_and_20pct_dim_hover_tooltips(self) -> None:
        self.assertEqual(ui_app.GD_REVIVE_BAR_COLOR, (250, 204, 21))
        self.assertEqual(ui_app.GD_REVIVE_BAR_WIDTH_PX, 50)
        self.assertAlmostEqual(ui_app.GD_TEAMMATE_REVIVE_SEC, 3.0, places=4)
        self.assertEqual(ui_app.GD_TOOLTIP_DIM_ALPHA, 51)
        self.assertAlmostEqual(ui_app.GD_TOOLTIP_FADE_SEC, 0.30, places=4)

        # Verify exact user-approved tooltip copy for all 3 buttons
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_medkit"]["title"], "FIELD MEDKIT")
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_medkit"]["tag"], "[1] · 100Y + 1R")
        self.assertEqual(
            ui_app.GD_HOVER_TOOLTIPS["btn_medkit"]["desc"],
            "DEPLOYS A 5X5 HEALING RANGE AT THE NEAREST FLAG, LASTS FOR 10 SECONDS.",
        )
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_buy_ally"]["title"], "ALLY REINFORCEMENT")
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_buy_ally"]["tag"], "[2] · 200Y · x6")
        self.assertEqual(
            ui_app.GD_HOVER_TOOLTIPS["btn_buy_ally"]["desc"],
            "DEPLOY 6 ALLY COMBAT UNITS ON BLUE TILES AT YOUR DISPOSAL.",
        )
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_gd_revive"]["title"], "INSTANT SELF-REVIVE")
        self.assertEqual(ui_app.GD_HOVER_TOOLTIPS["btn_gd_revive"]["tag"], "CLICK · -1 HEART")
        self.assertEqual(
            ui_app.GD_HOVER_TOOLTIPS["btn_gd_revive"]["desc"],
            "INSTANTLY REVIVES YOU AT AN ALLY FLAG, BUT CONSUMES -1 LIFE.",
        )

        actions: list[str] = []

        class _GDStub:
            def send_use_medkit(self) -> None:
                actions.append("medkit")

            def send_buy_ally_unit(self) -> None:
                actions.append("ally")

            def send_revive(self) -> None:
                actions.append("revive")

            def close(self) -> None:
                pass

        self.app.client = _GDStub()
        self.app.local_player_id = "p1"
        self.app.user_settings["display"]["show_gd_tutorial"] = False
        n = 16
        self.app._handle_game_start(
            {
                "type": "GAME_START",
                "gamemode": protocol.MODE_GROUND,
                "grid_size": n,
                "walls": [[0] * n for _ in range(n)],
                "start_tile": None,
                "exit_tile": None,
                "duration_sec": 0,
                "countdown_sec": 0.0,
                "initial_painted": [],
                "gd_init": {
                    "difficulty": protocol.GD_DIFF_MEDIUM,
                    "pois": [{"id": 0, "x": 3, "y": 8, "span": 3, "owner": "ALLY", "hp": 100.0}],
                    "ally_tiles": [[3, 8], [4, 8]],
                    "enemy_tiles": [],
                    "max_enemy_level": 5,
                },
                "state": {
                    "type": "STATE_UPDATE",
                    "remaining_sec": 0.0,
                    "elapsed_ms": 0,
                    "players": [
                        {"player_id": "p1", "username": "P1", "slot": 0, "x": 4, "y": 8, "hp": 100.0, "lives": 2, "knocked_out": False, "revive_progress": 0.0, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 300, "red_coins": 2, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                        {"player_id": "p2", "username": "P2", "slot": 1, "x": 5, "y": 8, "hp": 0.0, "lives": 2, "knocked_out": True, "revive_progress": 0.0, "aim_dir": "RIGHT", "reload_cd": 0.0, "yellow_coins": 0, "red_coins": 0, "medkit_cd": 0.0, "ally_buy_cd": 0.0},
                    ],
                    "fruits": [],
                    "waves_left": 0,
                    "unpainted_left": 0,
                    "events": [],
                    "gd": {},
                },
            },
            now=1.0,
        )

        # 1. Render downed P2 waiting (revive_progress=0.0 -> REVIVE + 3 pulsing chevrons) and reviving (revive_progress=1.5 -> 50px #facc15 bar)
        self.app.render_frame(1.1)
        self.app.render_frame(1.3)
        self.app.game_players[1]["revive_progress"] = 1.5
        self.app.render_frame(1.5)
        self.app.game_players[1]["revive_progress"] = 2.95
        self.app.render_frame(1.7)

        # 2. Hover over btn_medkit -> 300ms fade-in to 20% dim (alpha=51) + tooltip rect on screen + click works immediately!
        med_ctrl = next(c for c in self.app.controls if c.cid == "btn_medkit")
        ally_ctrl = next(c for c in self.app.controls if c.cid == "btn_buy_ally")
        self.app.mouse_pos = med_ctrl.rect.center
        self.app.render_frame(2.00)
        self.assertEqual(self.app._gd_hover_tooltip_cid, "btn_medkit")
        self.assertEqual(self.app._last_gd_tooltip_dim_alpha, 0)
        self.app.render_frame(2.15)
        self.assertGreater(self.app._last_gd_tooltip_dim_alpha, 20)
        self.assertLess(self.app._last_gd_tooltip_dim_alpha, 35)
        self.app.render_frame(2.35)
        self.assertEqual(self.app._last_gd_tooltip_dim_alpha, 51)
        self.assertGreater(self.app._last_gd_tooltip_rect.width, 100)
        self.assertFalse(self.app._last_gd_tooltip_rect.colliderect(med_ctrl.rect))
        # Clicking hovered medkit works immediately with no obstruction
        self.app._handle_mouse_click(med_ctrl.rect.center, now=2.36)
        self.assertEqual(actions, ["medkit"])

        # Hover over btn_buy_ally
        self.app.mouse_pos = ally_ctrl.rect.center
        self.app.render_frame(2.50)
        self.assertEqual(self.app._gd_hover_tooltip_cid, "btn_buy_ally")
        self.assertEqual(self.app._last_gd_tooltip_dim_alpha, 51)
        self.assertFalse(self.app._last_gd_tooltip_rect.colliderect(ally_ctrl.rect))

        # Hover over btn_gd_revive when local player is KO with lives > 0
        self.app.game_players[0]["knocked_out"] = True
        self.app.game_players[0]["hp"] = 0.0
        self.app.mouse_pos = (0, 0)
        self.app.render_frame(3.0)
        self.assertIsNone(self.app._gd_hover_tooltip_cid)
        rev_ctrl = next(c for c in self.app.controls if c.cid == "btn_gd_revive")
        self.app.mouse_pos = rev_ctrl.rect.center
        self.app.render_frame(3.10)
        self.app.render_frame(3.45)
        self.assertEqual(self.app._gd_hover_tooltip_cid, "btn_gd_revive")
        self.assertEqual(self.app._last_gd_tooltip_dim_alpha, 51)
        self.assertFalse(self.app._last_gd_tooltip_rect.colliderect(rev_ctrl.rect))
        self.app._handle_mouse_click(rev_ctrl.rect.center, now=3.46)
        self.assertEqual(actions, ["medkit", "revive"])

        # Settings modal suppresses hover tooltip cleanly
        self.app._open_settings()
        self.app.render_frame(3.60)
        self.assertIsNone(self.app._gd_hover_tooltip_cid)
        self.assertEqual(self.app._last_gd_tooltip_dim_alpha, 0)
        self.app._close_settings(apply_changes=False)

        # 3. Left HUD yellow & red coin numbers NEVER overlap coin icons, each other, or shop cards
        # across 840x640 / 1120x820 and 100% / 115% / 130% font scales
        import pygame

        self.app.game_players[0]["knocked_out"] = False
        self.app.game_players[0]["hp"] = 100.0
        self.app.game_players[0]["yellow_coins"] = 804
        self.app.game_players[0]["red_coins"] = 12
        self.app.mouse_pos = (0, 0)
        for w, h in ((840, 640), (1120, 820)):
            self.app.win_w, self.app.win_h = w, h
            self.app.surface = pygame.display.set_mode((w, h), pygame.RESIZABLE)
            for fscale in (100, 115, 130):
                self.app._font_scale_pct = fscale
                self.app.render_frame(4.0)
                y_txt_r, y_ico_r, r_txt_r, r_ico_r = self.app._last_gd_coin_rects
                self.assertFalse(y_txt_r.colliderect(y_ico_r), f"Yellow coin text overlapped icon at {w}x{h} {fscale}%")
                self.assertFalse(r_txt_r.colliderect(r_ico_r), f"Red coin text overlapped icon at {w}x{h} {fscale}%")
                self.assertFalse(y_txt_r.colliderect(r_txt_r), f"Yellow and red coin texts overlapped at {w}x{h} {fscale}%")
                self.assertLessEqual(y_txt_r.bottom, y_ico_r.top - 4)
                self.assertLessEqual(r_txt_r.bottom, r_ico_r.top - 4)
                self.assertFalse(y_ico_r.colliderect(self.app._last_gd_medkit_rect))
                self.assertFalse(r_ico_r.colliderect(self.app._last_gd_ally_btn_rect))

    def test_gd_insane_difficulty_colors_and_hover_corner_toggle(self) -> None:
        import ui_gd_render as gd_gfx

        sent_diffs: list[str] = []

        class _LobbyStubClient:
            def send_update_settings(self, settings: dict, dev_mode: bool = False) -> None:
                sent_diffs.append(str(settings.get("gd_difficulty")))

            def close(self) -> None:
                pass

        # 1. Verify INSANE lives & pulse speed parity in UI render helper
        self.assertEqual(gd_gfx.GD_DIFFICULTY_MAX_LIVES[protocol.GD_DIFF_INSANE], 1)
        self.assertAlmostEqual(protocol.GD_PULSE_SPEED_BY_DIFF[protocol.GD_DIFF_INSANE], 5.0, places=3)

        self.app.client = _LobbyStubClient()
        self.app.is_host = True
        self.app.local_player_id = "p1"
        base_players = [{"player_id": "p1", "username": "Host", "slot": 0, "is_host": True}]

        def _enter_gd_lobby(diff: str, is_host: bool = True) -> None:
            self.app.is_host = is_host
            self.app._handle_lobby_state(
                {
                    "type": "LOBBY_STATE",
                    "room_code": "MB2-DIFF-1234",
                    "players": base_players if is_host else [{"player_id": "p1", "username": "Guest", "slot": 1, "is_host": False}],
                    "settings": protocol.validate_lobby_settings(
                        {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_difficulty": diff}
                    ),
                }
            )
            self.app._lobby_settings_scroll_y = 0.0

        # 2. Verify each selected difficulty renders with its own exact theme (border & fill), NEVER blue, even when focused
        expected_themes = {
            protocol.GD_DIFF_EASY: ("set_gd_diff_easy", (34, 197, 94), (15, 42, 29)),
            protocol.GD_DIFF_MEDIUM: ("set_gd_diff_medium", (250, 204, 21), (42, 36, 14)),
            protocol.GD_DIFF_HARD: ("set_gd_diff_hard", (239, 68, 68), (44, 18, 21)),
            protocol.GD_DIFF_INSANE: ("set_gd_diff_hard", (168, 85, 247), (36, 18, 54)),
        }
        self.app.mouse_pos = (0, 0)
        for diff_id, (cid, exp_border, exp_fill) in expected_themes.items():
            _enter_gd_lobby(diff_id, is_host=True)
            self.app.focused_id = cid  # Focus must NOT turn selected difficulty blue!
            self.app.render_frame(1.0)
            btn = next(c for c in self.app.controls if c.cid == cid)
            # Sample top-left border and interior fill pixel away from centered text
            border_px = self.app.surface.get_at((btn.rect.left + 4, btn.rect.top))[:3]
            fill_px = self.app.surface.get_at((btn.rect.left + 5, btn.rect.centery))[:3]
            self.assertEqual(border_px, exp_border, f"{diff_id} border color mismatch: {border_px} != {exp_border}")
            self.assertEqual(fill_px, exp_fill, f"{diff_id} fill color mismatch: {fill_px} != {exp_fill}")
            # Strictly mouse-hover only: even while focused on 3rd button, moving mouse away hides corner '+'
            self.assertIsNone(next((c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle"), None))

        # 3. Host hover on 3rd button from EASY: clicking main body selects HARD (NOT INSANE); clicking '+' selects INSANE!
        _enter_gd_lobby(protocol.GD_DIFF_EASY, is_host=True)
        self.app.render_frame(2.0)
        btn3 = next(c for c in self.app.controls if c.cid == "set_gd_diff_hard")
        # Hover 3rd button -> neutral grey '+' badge appears in top-right corner
        self.app.mouse_pos = btn3.rect.center
        self.app.render_frame(2.1)
        toggle_ctrl = next((c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle"), None)
        self.assertIsNotNone(toggle_ctrl)
        assert toggle_ctrl is not None
        self.assertEqual(toggle_ctrl.rect.right, btn3.rect.right)
        self.assertEqual(toggle_ctrl.rect.top, btn3.rect.top)
        self.assertEqual(self.app.surface.get_at((toggle_ctrl.rect.left + 2, toggle_ctrl.rect.top))[:3], (148, 163, 184))
        self.assertEqual(self.app.surface.get_at((toggle_ctrl.rect.left + 3, toggle_ctrl.rect.top + 3))[:3], (12, 13, 16))
        # Verify vertical stem of '+' glyph is drawn in neutral grey-white
        self.assertEqual(self.app.surface.get_at((toggle_ctrl.rect.centerx, toggle_ctrl.rect.centery - 3))[:3], (203, 213, 225))

        # Clicking main body (left of corner badge) selects HARD, never INSANE directly
        sent_diffs.clear()
        self.app._handle_mouse_click((btn3.rect.left + 12, btn3.rect.centery), now=2.2)
        self.assertEqual(sent_diffs, [protocol.GD_DIFF_HARD])
        self.assertEqual(self.app.lobby_settings["gd_difficulty"], protocol.GD_DIFF_HARD)
        self.assertEqual(self.app.focused_id, "set_gd_diff_hard")
        # Moving mouse away after clicking HARD immediately hides the corner '+' even while focused!
        self.app.mouse_pos = (0, 0)
        self.app.render_frame(2.25)
        self.assertIsNone(next((c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle"), None))

        # Clicking top-right '+' corner badge switches to INSANE (and does NOT also fire HARD!)
        sent_diffs.clear()
        self.app.mouse_pos = toggle_ctrl.rect.center
        self.app.render_frame(2.3)
        toggle_ctrl = next(c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle")
        self.app._handle_mouse_click(toggle_ctrl.rect.center, now=2.4)
        self.assertEqual(sent_diffs, [protocol.GD_DIFF_INSANE])
        self.assertEqual(self.app.lobby_settings["gd_difficulty"], protocol.GD_DIFF_INSANE)

        # 4. On INSANE, hovering 3rd button reveals golden '+' corner badge (still '+'); clicking returns to HARD
        self.app.mouse_pos = btn3.rect.center
        self.app.render_frame(2.5)
        toggle_gold = next((c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle"), None)
        self.assertIsNotNone(toggle_gold)
        assert toggle_gold is not None
        self.assertEqual(self.app.surface.get_at((toggle_gold.rect.left + 2, toggle_gold.rect.top))[:3], (250, 204, 21))
        self.assertEqual(self.app.surface.get_at((toggle_gold.rect.left + 3, toggle_gold.rect.top + 3))[:3], (43, 33, 8))
        # Verify vertical stem of '+' glyph is STILL drawn (always '+') in golden yellow
        self.assertEqual(self.app.surface.get_at((toggle_gold.rect.centerx, toggle_gold.rect.centery - 3))[:3], (253, 224, 71))

        sent_diffs.clear()
        self.app._handle_mouse_click(toggle_gold.rect.center, now=2.6)
        self.assertEqual(sent_diffs, [protocol.GD_DIFF_HARD])
        self.assertEqual(self.app.lobby_settings["gd_difficulty"], protocol.GD_DIFF_HARD)

        # Clicking EASY/MEDIUM from INSANE switches away cleanly
        _enter_gd_lobby(protocol.GD_DIFF_INSANE, is_host=True)
        self.app.render_frame(2.7)
        med_btn = next(c for c in self.app.controls if c.cid == "set_gd_diff_medium")
        sent_diffs.clear()
        self.app._handle_mouse_click(med_btn.rect.center, now=2.8)
        self.assertEqual(sent_diffs, [protocol.GD_DIFF_MEDIUM])
        self.assertEqual(self.app.lobby_settings["gd_difficulty"], protocol.GD_DIFF_MEDIUM)

        # 5. Guest (is_host=False): sees INSANE in purple, NEVER sees or triggers the '+'/'-' corner toggle
        _enter_gd_lobby(protocol.GD_DIFF_INSANE, is_host=False)
        self.app.mouse_pos = btn3.rect.center
        self.app.render_frame(3.0)
        btn3_guest = next(c for c in self.app.controls if c.cid == "set_gd_diff_hard")
        self.assertFalse(btn3_guest.enabled)
        self.assertIsNone(next((c for c in self.app.controls if c.cid == "set_gd_diff_insane_toggle"), None))
        self.assertEqual(self.app.surface.get_at((btn3_guest.rect.left + 4, btn3_guest.rect.top))[:3], (168, 85, 247))
        self.assertEqual(self.app.surface.get_at((btn3_guest.rect.left + 5, btn3_guest.rect.centery))[:3], (36, 18, 54))


if __name__ == "__main__":
    unittest.main()
