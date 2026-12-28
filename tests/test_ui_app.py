"""Headless pygame UI regression tests for Maze Battle (SDL_VIDEODRIVER=dummy)."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import protocol
import ui_app


class HeadlessUIAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ui_app.MazeBattleApp()

    def tearDown(self) -> None:
        self.app.shutdown()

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
        # Verify incremental painted cache surface exists and HUD right strip does not overlap center timer
        self.assertIsNotNone(getattr(self.app, "_painted_cache_surf", None))
        self.assertGreaterEqual(getattr(self.app, "_last_hud_right_strip_left", 0), self.app.win_w // 2 + 105)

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

        # 3. Prediction drift test (Audit #3): suppose continuous RIGHT taps at t=5.00, 5.15, 5.28, 5.40 are all dropped by server
        # (server stays at (0,0)). Old sliding window drifted to x=4; fixed-expiry _pred_chain auto-resets when 5.00 expires at 5.25!
        self.app._countdown_end_at = 0.0
        for tap_t in (5.00, 5.15, 5.28, 5.40):
            self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_d, mod=0, unicode="d"), now=tap_t)
        self.assertLessEqual(self.app._pred_chain[-1][0], 2)
        # Once 0.25s passes after the last unconfirmed tap, STATE_UPDATE clears _pred_chain back to (0, 0)
        self.app._apply_state_update(
            {
                "type": "STATE_UPDATE",
                "remaining_sec": 115.0,
                "countdown_sec": 0.0,
                "elapsed_ms": 5000,
                "players": [
                    {"player_id": "p1", "username": "Alice", "slot": 0, "x": 0, "y": 0, "score": 1, "escaped": False, "escape_ms": None},
                ],
                "fruits": [],
                "waves_left": 0,
                "unpainted_left": 24,
                "events": [],
            },
            now=5.66,
        )
        played.clear()
        # Pressing DOWN at (0, 0) where WALL_DOWN exists MUST play "move_fail" (not ghost-step from (1, 0)!)
        self.app._handle_keydown(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s, mod=0, unicode="s"), now=5.68)
        self.assertEqual(played, ["move_fail"])


if __name__ == "__main__":
    unittest.main()
