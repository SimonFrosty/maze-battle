import json
import os
import unittest
from unittest import mock

import protocol


class ProtocolContractTests(unittest.TestCase):
    def test_tunnel_room_code_roundtrip(self):
        token = protocol.generate_room_token()
        code = protocol.encode_tunnel_room_code("https://calm-river-fox-moon.trycloudflare.com", token)
        self.assertEqual(code, f"MB1-calm-river-fox-moon-{token}")
        parsed = protocol.decode_room_code(code)
        self.assertEqual(parsed["kind"], "tunnel")
        self.assertEqual(parsed["ws_url"], "wss://calm-river-fox-moon.trycloudflare.com")
        self.assertTrue(protocol.verify_room_token(token, parsed["token"]))
        self.assertFalse(protocol.verify_room_token(token, "WRONGTOKEN"))

    def test_local_room_code_roundtrip(self):
        code = protocol.encode_local_room_code("127.0.0.1", 8765, "ABCDEF1234")
        parsed = protocol.decode_room_code(code)
        self.assertEqual(parsed["kind"], "local")
        self.assertEqual(parsed["ws_url"], "ws://127.0.0.1:8765")
        self.assertEqual(parsed["token"], "ABCDEF1234")

    def test_invalid_room_codes_raise_consistent_protocol_error(self):
        for bad in ("", "RANDOM", "MB1-bad_slug!-TOKEN12345", "MBL-127.0.0.1:99999-TOK", "MB1--TOK"):
            with self.subTest(bad=bad):
                with self.assertRaises(protocol.ProtocolError) as ctx:
                    protocol.decode_room_code(bad)
                self.assertEqual(ctx.exception.code, "INVALID_ROOM_CODE")
        with self.assertRaises(protocol.ProtocolError) as ctx:
            protocol.decode_room_code("UNKNOWN-123456")
        self.assertIn("MB2-", ctx.exception.message)
        self.assertIn("MB1-", ctx.exception.message)
        self.assertIn("MBL-", ctx.exception.message)

    def test_generate_mb2_room_id_format_and_alphabet(self):
        self.assertEqual(len(protocol.MB2_ALPHABET), 32)
        self.assertEqual(protocol.MB2_ROOM_ID_LEN, 6)
        forbidden = set("ILOU")
        self.assertTrue(forbidden.isdisjoint(protocol.MB2_ALPHABET))
        for _ in range(200):
            room_id = protocol.generate_mb2_room_id()
            self.assertEqual(len(room_id), 6)
            self.assertTrue(all(ch in protocol.MB2_ALPHABET for ch in room_id))
            self.assertTrue(forbidden.isdisjoint(room_id))

    def test_relay_room_code_roundtrip_and_lookalike_normalization(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAZE_BATTLE_RELAY_URL", None)
            room_id = protocol.generate_mb2_room_id()
            code = protocol.encode_relay_room_code(room_id)
            self.assertEqual(code, f"MB2-{room_id}")

            parsed = protocol.decode_room_code(code)
            self.assertEqual(parsed["kind"], "relay")
            self.assertEqual(parsed["room_code"], f"MB2-{room_id}")
            self.assertEqual(parsed["room_id"], room_id)
            self.assertEqual(parsed["ws_url"], f"{protocol.DEFAULT_RELAY_URL}/room/{room_id}")
            self.assertEqual(parsed["token"], room_id)

            # Lowercase prefix + Crockford lookalikes I/L -> 1, O -> 0 + whitespace
            norm = protocol.decode_room_code("  mb2-i1lo23  ")
            self.assertEqual(norm["kind"], "relay")
            self.assertEqual(norm["room_code"], "MB2-111023")
            self.assertEqual(norm["room_id"], "111023")
            self.assertEqual(norm["token"], "111023")
            self.assertEqual(norm["ws_url"], f"{protocol.DEFAULT_RELAY_URL}/room/111023")

            # encode_relay_room_code also normalizes lookalikes
            self.assertEqual(protocol.encode_relay_room_code("i1lo23"), "MB2-111023")

        # Invalid lengths and disallowed characters (including 'U') rejected
        for bad in ("MB2-", "MB2-12345", "MB2-1234567", "MB2-12345U", "MB2-12345!", "MB2-123 45"):
            with self.subTest(bad=bad):
                with self.assertRaises(protocol.ProtocolError) as ctx:
                    protocol.decode_room_code(bad)
                self.assertEqual(ctx.exception.code, "INVALID_ROOM_CODE")

    def test_relay_url_env_override_and_validation(self):
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": "ws://127.0.0.1:8787/"}):
            self.assertEqual(protocol.get_relay_base_url(), "ws://127.0.0.1:8787")
            parsed = protocol.decode_room_code("MB2-7K9P2M")
            self.assertEqual(parsed["ws_url"], "ws://127.0.0.1:8787/room/7K9P2M")

        for bad_url in ("http://127.0.0.1:8787", "https://relay.example.com", "wss://", "not-a-url"):
            with self.subTest(bad_url=bad_url):
                with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": bad_url}):
                    with self.assertRaises(protocol.ProtocolError) as ctx:
                        protocol.get_relay_base_url()
                    self.assertEqual(ctx.exception.code, "INVALID_RELAY_URL")

    def test_join_packet_accepts_mb2_and_hex_tokens(self):
        mb2_token = protocol.generate_mb2_room_id()
        pkt_mb2 = protocol.parse_packet(
            json.dumps({"type": "JOIN", "username": "Alice", "token": mb2_token}),
            protocol.ALLOWED_CLIENT_TYPES,
        )
        self.assertEqual(pkt_mb2["token"], mb2_token)

        hex_token = protocol.generate_room_token()
        pkt_hex = protocol.parse_packet(
            json.dumps({"type": "JOIN", "username": "Bob", "token": hex_token}),
            protocol.ALLOWED_CLIENT_TYPES,
        )
        self.assertEqual(pkt_hex["token"], hex_token)

        with self.assertRaises(protocol.ProtocolError) as ctx:
            protocol.parse_packet(
                json.dumps({"type": "JOIN", "username": "Eve", "token": "SHORT"}),
                protocol.ALLOWED_CLIENT_TYPES,
            )
        self.assertEqual(ctx.exception.code, "AUTH_FAILED")

    def test_sanitize_username_enforces_bounds(self):
        self.assertEqual(protocol.sanitize_username("  Alice_01  "), "Alice_01")
        self.assertEqual(len(protocol.sanitize_username("X" * 30)), 16)
        with self.assertRaises(protocol.ProtocolError):
            protocol.sanitize_username("   \n\t  ")

    def test_lobby_settings_normal_vs_developer_caps(self):
        # Normal mode rejects >50 grid or custom density
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings(
                {"gamemode": protocol.MODE_TILES, "grid_size": 80, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120},
                dev_mode=False,
            )
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings(
                {"gamemode": protocol.MODE_TILES, "grid_size": 30, "density_mode": protocol.DENSITY_CUSTOM, "custom_density": 70, "duration_sec": 120},
                dev_mode=False,
            )

        # Developer mode allows up to 100x100, custom density capped at 85%, custom fruit wave interval & count
        cfg = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_TILES,
                "grid_size": 100,
                "density_mode": protocol.DENSITY_CUSTOM,
                "custom_density": 85,
                "duration_sec": 180,
                "respawn_fruits": True,
                "respawn_interval_sec": 15,
                "fruits_per_wave": 4,
            },
            dev_mode=True,
        )
        self.assertEqual(cfg["grid_size"], 100)
        self.assertEqual(cfg["custom_density"], 85)
        self.assertEqual(cfg["respawn_interval_sec"], 15)
        self.assertEqual(cfg["fruits_per_wave"], 4)
        self.assertEqual(cfg["max_waves"], 5)

        # Even developer mode enforces hard cap <=85% density and >100 grid rejection
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings(
                {"gamemode": protocol.MODE_ESCAPE, "grid_size": 101, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 60},
                dev_mode=True,
            )
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings(
                {"gamemode": protocol.MODE_ESCAPE, "grid_size": 40, "density_mode": protocol.DENSITY_CUSTOM, "custom_density": 95, "duration_sec": 60},
                dev_mode=True,
            )

    def test_packet_boundary_validation_and_size_cap(self):
        valid_move = json.dumps({"type": "MOVE", "direction": "UP", "seq": 1})
        pkt = protocol.parse_packet(valid_move, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(pkt["direction"], "UP")

        # Reject >4KB packet
        huge = json.dumps({"type": "PING", "pad": "A" * 5000})
        with self.assertRaises(protocol.ProtocolError) as ctx:
            protocol.parse_packet(huge, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(ctx.exception.code, "PAYLOAD_TOO_LARGE")

        # Reject invalid move direction
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_packet(json.dumps({"type": "MOVE", "direction": "TELEPORT"}), protocol.ALLOWED_CLIENT_TYPES)

        # Reject NaN / Infinity JSON constants cleanly as ProtocolError (Security M1)
        for non_finite in ('{"type":"UPDATE_SETTINGS","settings":{"custom_density":NaN}}', '{"type":"PING","ts":Infinity}'):
            with self.assertRaises(protocol.ProtocolError):
                protocol.parse_packet(non_finite, protocol.ALLOWED_CLIENT_TYPES)

    def test_player_slots_do_not_clash_with_escape_blue_or_green(self):
        self.assertEqual(protocol.TILES_MAX_PLAYERS, 6)
        self.assertEqual(protocol.MAX_PLAYERS, 9)
        self.assertEqual(protocol.COUNTDOWN_SEC, 3.0)
        self.assertEqual(protocol.max_players_for_gamemode(protocol.MODE_TILES), 6)
        self.assertEqual(protocol.max_players_for_gamemode(protocol.MODE_ESCAPE), 9)
        self.assertEqual(len(protocol.PLAYER_SLOTS), 9)
        shapes = {s["shape"] for s in protocol.PLAYER_SLOTS}
        colors = {s["color_name"] for s in protocol.PLAYER_SLOTS}
        rgbs = {s["rgb"] for s in protocol.PLAYER_SLOTS}
        self.assertEqual(len(shapes), 9)
        self.assertEqual(len(colors), 9)
        self.assertEqual(len(rgbs), 9)
        for s in protocol.PLAYER_SLOTS:
            self.assertNotEqual(s["rgb"], protocol.START_TILE_RGB)
            self.assertNotEqual(s["rgb"], protocol.EXIT_TILE_RGB)
        self.assertEqual(protocol.DIR_WALL_BITS["UP"], protocol.WALL_UP)
        self.assertEqual(protocol.DIR_WALL_BITS["RIGHT"], protocol.WALL_RIGHT)
        self.assertEqual(protocol.DIR_WALL_BITS["DOWN"], protocol.WALL_DOWN)
        self.assertEqual(protocol.DIR_WALL_BITS["LEFT"], protocol.WALL_LEFT)
        self.assertEqual(protocol.default_lobby_settings()["custom_density"], 35)

    def test_gamemode_catalog_five_modes_order_playability_and_caps(self):
        expected_ids = [
            protocol.MODE_TILES,
            protocol.MODE_ESCAPE,
            protocol.MODE_BULLET,
            protocol.MODE_HIDE,
            protocol.MODE_GROUND,
        ]
        self.assertEqual(
            expected_ids,
            ["TILES_COLORING", "ESCAPE_MASTER", "BULLET_ATTACK", "HIDE_AND_SEEK", "GROUND_DEFENSE"],
        )
        self.assertEqual([m["id"] for m in protocol.GAMEMODE_CATALOG], expected_ids)
        self.assertEqual(
            [m["name"] for m in protocol.GAMEMODE_CATALOG],
            ["TILES COLORING", "ESCAPE MASTER", "BULLET ATTACK", "HIDE AND SEEK", "GROUND DEFENSE"],
        )
        self.assertEqual(protocol.VALID_GAMEMODES, set(expected_ids))
        self.assertEqual(
            protocol.PLAYABLE_GAMEMODES,
            {protocol.MODE_TILES, protocol.MODE_ESCAPE, protocol.MODE_GROUND},
        )

        self.assertTrue(protocol.is_playable_gamemode(protocol.MODE_TILES))
        self.assertTrue(protocol.is_playable_gamemode(protocol.MODE_ESCAPE))
        self.assertTrue(protocol.is_playable_gamemode(protocol.MODE_GROUND))
        for mode in (protocol.MODE_BULLET, protocol.MODE_HIDE, "UNKNOWN_MODE"):
            self.assertFalse(protocol.is_playable_gamemode(mode))

        self.assertEqual(protocol.min_players_for_gamemode(protocol.MODE_GROUND), 1)
        for mode in (protocol.MODE_TILES, protocol.MODE_ESCAPE, protocol.MODE_BULLET, protocol.MODE_HIDE):
            self.assertEqual(protocol.min_players_for_gamemode(mode), 2)

        self.assertEqual(protocol.max_players_for_gamemode(protocol.MODE_TILES), 6)
        for mode in (protocol.MODE_ESCAPE, protocol.MODE_BULLET, protocol.MODE_HIDE, protocol.MODE_GROUND):
            self.assertEqual(protocol.max_players_for_gamemode(mode), 9)
            cfg = protocol.validate_lobby_settings({"gamemode": mode})
            self.assertEqual(cfg["gamemode"], mode)

    def test_validate_lobby_settings_clamps_max_waves_to_reachable_waves(self):
        cases = [
            (60, False, 20, False, 0),
            (60, True, None, False, 5),   # normal interval = 10 -> (60-1)//10 = 5
            (60, True, 20, True, 2),      # waves at 20s, 40s (60s unreachable)
            (60, True, 30, True, 1),      # wave at 30s (60s unreachable)
            (60, True, 60, True, 0),      # 60s >= duration_sec -> 0 waves
            (60, True, 300, True, 0),     # 300s >= duration_sec -> 0 waves
            (180, True, 15, True, 5),     # 11 reachable, capped at 5
        ]
        for duration, respawn, interval, dev_mode, expected_waves in cases:
            with self.subTest(duration=duration, respawn=respawn, interval=interval, dev_mode=dev_mode):
                raw = {"gamemode": protocol.MODE_TILES, "duration_sec": duration, "respawn_fruits": respawn}
                if interval is not None:
                    raw["respawn_interval_sec"] = interval
                cfg = protocol.validate_lobby_settings(raw, dev_mode=dev_mode)
                self.assertEqual(cfg["max_waves"], expected_waves)

    def test_abort_game_is_allowed_client_packet(self):
        self.assertIn("ABORT_GAME", protocol.ALLOWED_CLIENT_TYPES)
        pkt = protocol.parse_packet(json.dumps({"type": "ABORT_GAME"}), protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(pkt["type"], "ABORT_GAME")

    def test_ground_defense_lobby_settings_and_packet_validation(self):
        self.assertEqual(protocol.GD_MIN_GRID, 35)
        self.assertEqual(protocol.GD_MIN_NEUTRAL_POIS, 3)
        self.assertEqual(protocol.GD_MAX_NEUTRAL_POIS, 32)
        self.assertEqual(
            protocol.GD_NEUTRAL_PRESETS,
            (protocol.GD_NEUTRAL_LOW, protocol.GD_NEUTRAL_NORMAL, protocol.GD_NEUTRAL_HIGH),
        )
        self.assertEqual(
            protocol.VALID_GD_DIFFICULTIES,
            {protocol.GD_DIFF_EASY, protocol.GD_DIFF_MEDIUM, protocol.GD_DIFF_HARD, protocol.GD_DIFF_INSANE},
        )
        self.assertEqual(
            protocol.GD_PULSE_SPEED_BY_DIFF,
            {
                protocol.GD_DIFF_EASY: 3.0,
                protocol.GD_DIFF_MEDIUM: 4.0,
                protocol.GD_DIFF_HARD: 5.0,
                protocol.GD_DIFF_INSANE: 5.0,
            },
        )
        self.assertEqual(protocol.GD_UNIT_KIND_NORMAL, 0)
        self.assertEqual(protocol.GD_UNIT_KIND_ASSASSIN, 1)
        defaults = protocol.default_lobby_settings()
        self.assertEqual(defaults["gd_difficulty"], protocol.GD_DIFF_MEDIUM)
        self.assertEqual(defaults["gd_neutral_preset"], protocol.GD_NEUTRAL_NORMAL)
        self.assertEqual(defaults["gd_neutral_pois"], 6)
        self.assertIs(defaults["takeover_tiles"], False)

        # Ground Defense enforces grid_size >= 35 (up to 50 normal, 100 dev)
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings({"gamemode": protocol.MODE_GROUND, "grid_size": 34}, dev_mode=False)
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings({"gamemode": protocol.MODE_GROUND, "grid_size": 34}, dev_mode=True)
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_lobby_settings({"gamemode": protocol.MODE_GROUND, "grid_size": 51}, dev_mode=False)

        cfg = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 40,
                "gd_difficulty": protocol.GD_DIFF_HARD,
                "gd_neutral_pois": 7,
            },
            dev_mode=False,
        )
        self.assertEqual(cfg["grid_size"], 40)
        self.assertEqual(cfg["gd_difficulty"], protocol.GD_DIFF_HARD)
        self.assertEqual(cfg["gd_neutral_pois"], 7)

        cfg_insane = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 50,
                "gd_difficulty": protocol.GD_DIFF_INSANE,
                "gd_neutral_pois": 6,
            },
            dev_mode=False,
        )
        self.assertEqual(cfg_insane["gd_difficulty"], protocol.GD_DIFF_INSANE)
        self.assertEqual(cfg_insane["grid_size"], 50)

        cfg_dev = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_GROUND, "grid_size": 80, "gd_difficulty": protocol.GD_DIFF_EASY, "gd_neutral_pois": 3},
            dev_mode=True,
        )
        self.assertEqual(cfg_dev["grid_size"], 80)

        for bad_raw in (
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_difficulty": "NIGHTMARE"},
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_neutral_preset": "EXTREME"},
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_neutral_pois": 2},
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_neutral_pois": 33},
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_neutral_pois": True},
        ):
            with self.subTest(bad_raw=bad_raw):
                with self.assertRaises(protocol.ProtocolError):
                    protocol.validate_lobby_settings(bad_raw)

        # Ground Defense client packets: AIM, SHOOT, USE_MEDKIT, REVIVE, BUY_ALLY_UNIT
        for pkt_type in ("AIM", "SHOOT", "USE_MEDKIT", "REVIVE", "BUY_ALLY_UNIT"):
            self.assertIn(pkt_type, protocol.ALLOWED_CLIENT_TYPES)

        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "AIM", "direction": "LEFT"}), protocol.ALLOWED_CLIENT_TYPES)["direction"],
            "LEFT",
        )
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_packet(json.dumps({"type": "AIM", "direction": "DIAGONAL"}), protocol.ALLOWED_CLIENT_TYPES)
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_packet(json.dumps({"type": "AIM"}), protocol.ALLOWED_CLIENT_TYPES)

        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "SHOOT"}), protocol.ALLOWED_CLIENT_TYPES)["type"],
            "SHOOT",
        )
        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "SHOOT", "direction": "UP"}), protocol.ALLOWED_CLIENT_TYPES)["direction"],
            "UP",
        )
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_packet(json.dumps({"type": "SHOOT", "direction": "INVALID"}), protocol.ALLOWED_CLIENT_TYPES)

        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "USE_MEDKIT"}), protocol.ALLOWED_CLIENT_TYPES)["type"],
            "USE_MEDKIT",
        )
        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "REVIVE"}), protocol.ALLOWED_CLIENT_TYPES)["type"],
            "REVIVE",
        )
        self.assertEqual(
            protocol.parse_packet(json.dumps({"type": "BUY_ALLY_UNIT"}), protocol.ALLOWED_CLIENT_TYPES)["type"],
            "BUY_ALLY_UNIT",
        )

    def test_maze_gen_v1_v2_setting_validation_rules(self):
        self.assertEqual(protocol.MAZE_GEN_V1, "V1")
        self.assertEqual(protocol.MAZE_GEN_V2, "V2")
        self.assertEqual(protocol.VALID_MAZE_GENS, ("V1", "V2"))
        self.assertEqual(protocol.default_lobby_settings()["maze_gen"], protocol.MAZE_GEN_V1)

        # Normal mode (dev_mode=False): ALL gamemodes (including Ground Defense) default & force V1
        for mode, grid in ((protocol.MODE_TILES, 25), (protocol.MODE_ESCAPE, 25), (protocol.MODE_GROUND, 35)):
            cfg_default = protocol.validate_lobby_settings({"gamemode": mode, "grid_size": grid}, dev_mode=False)
            self.assertEqual(cfg_default["maze_gen"], protocol.MAZE_GEN_V1)
            cfg_forced = protocol.validate_lobby_settings(
                {"gamemode": mode, "grid_size": grid, "maze_gen": protocol.MAZE_GEN_V2},
                dev_mode=False,
            )
            self.assertEqual(cfg_forced["maze_gen"], protocol.MAZE_GEN_V1)

            # Dev mode (dev_mode=True): allows V1 or V2 (default V1) for ALL gamemodes, rejects invalid values
            cfg_dev_default = protocol.validate_lobby_settings({"gamemode": mode, "grid_size": grid}, dev_mode=True)
            self.assertEqual(cfg_dev_default["maze_gen"], protocol.MAZE_GEN_V1)
            cfg_dev_v2 = protocol.validate_lobby_settings(
                {"gamemode": mode, "grid_size": grid, "maze_gen": protocol.MAZE_GEN_V2},
                dev_mode=True,
            )
            self.assertEqual(cfg_dev_v2["maze_gen"], protocol.MAZE_GEN_V2)
            with self.assertRaises(protocol.ProtocolError):
                protocol.validate_lobby_settings({"gamemode": mode, "grid_size": grid, "maze_gen": "V99"}, dev_mode=True)

    def test_takeover_tiles_setting_default_and_boolean_validation(self):
        defaults = protocol.default_lobby_settings()
        self.assertIn("takeover_tiles", defaults)
        self.assertIs(defaults["takeover_tiles"], False)

        cfg_default = protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES})
        self.assertIs(cfg_default["takeover_tiles"], False)

        cfg_true = protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES, "takeover_tiles": True})
        self.assertIs(cfg_true["takeover_tiles"], True)

        cfg_false = protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES, "takeover_tiles": False})
        self.assertIs(cfg_false["takeover_tiles"], False)

        # Truthy / falsy non-bool inputs normalize cleanly to bool
        cfg_truthy = protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES, "takeover_tiles": 1})
        self.assertIs(cfg_truthy["takeover_tiles"], True)
        cfg_falsy = protocol.validate_lobby_settings({"gamemode": protocol.MODE_TILES, "takeover_tiles": 0})
        self.assertIs(cfg_falsy["takeover_tiles"], False)

    def test_gd_neutral_flag_count_red_coin_cap_and_preset_validation(self):
        # Neutral flag scaling across sizes and presets
        expected_flags = {
            35: (4, 6, 8),
            50: (6, 9, 12),
            70: (9, 13, 18),
            100: (13, 20, 27),
        }
        for size, (low_n, norm_n, high_n) in expected_flags.items():
            with self.subTest(maze_size=size):
                self.assertEqual(protocol.gd_neutral_flag_count(size, protocol.GD_NEUTRAL_LOW), low_n)
                self.assertEqual(protocol.gd_neutral_flag_count(size, protocol.GD_NEUTRAL_NORMAL), norm_n)
                self.assertEqual(protocol.gd_neutral_flag_count(size, protocol.GD_NEUTRAL_HIGH), high_n)
                # Unknown preset falls back cleanly to NORMAL base
                self.assertEqual(protocol.gd_neutral_flag_count(size, "UNKNOWN"), norm_n)

        # Grids below GD_MIN_GRID clamp to 35
        self.assertEqual(protocol.gd_neutral_flag_count(20, protocol.GD_NEUTRAL_NORMAL), 6)

        # Simultaneous red coin cap scaling across maze sizes
        self.assertEqual(protocol.gd_red_coin_cap(35), 4)
        self.assertEqual(protocol.gd_red_coin_cap(50), 6)
        self.assertEqual(protocol.gd_red_coin_cap(100), 15)
        self.assertEqual(protocol.gd_red_coin_cap(20), 4)

        # validate_lobby_settings resolves gd_neutral_preset -> gd_neutral_pois across maze sizes
        for size, preset, expected in (
            (35, protocol.GD_NEUTRAL_LOW, 4),
            (35, protocol.GD_NEUTRAL_NORMAL, 6),
            (35, protocol.GD_NEUTRAL_HIGH, 8),
            (50, protocol.GD_NEUTRAL_LOW, 6),
            (50, protocol.GD_NEUTRAL_NORMAL, 9),
            (50, protocol.GD_NEUTRAL_HIGH, 12),
            (100, protocol.GD_NEUTRAL_LOW, 13),
            (100, protocol.GD_NEUTRAL_NORMAL, 20),
            (100, protocol.GD_NEUTRAL_HIGH, 27),
        ):
            with self.subTest(size=size, preset=preset):
                cfg = protocol.validate_lobby_settings(
                    {
                        "gamemode": protocol.MODE_GROUND,
                        "grid_size": size,
                        "gd_neutral_preset": preset,
                    },
                    dev_mode=(size > 50),
                )
                self.assertEqual(cfg["gd_neutral_preset"], preset)
                self.assertEqual(cfg["gd_neutral_pois"], expected)

        # When gd_neutral_preset is passed alongside a stale gd_neutral_pois, preset recomputes it
        cfg_recompute = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 50,
                "gd_neutral_preset": protocol.GD_NEUTRAL_HIGH,
                "gd_neutral_pois": 5,
            },
            dev_mode=False,
        )
        self.assertEqual(cfg_recompute["gd_neutral_pois"], 12)

        # When gd_neutral_pois is omitted without preset, default NORMAL scales with maze size
        cfg_omitted = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_GROUND, "grid_size": 50},
            dev_mode=False,
        )
        self.assertEqual(cfg_omitted["gd_neutral_preset"], protocol.GD_NEUTRAL_NORMAL)
        self.assertEqual(cfg_omitted["gd_neutral_pois"], 9)

        # Legacy explicit gd_neutral_pois without gd_neutral_preset preserves explicit count up to 32
        cfg_legacy = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_GROUND, "grid_size": 100, "gd_neutral_pois": 27},
            dev_mode=True,
        )
        self.assertEqual(cfg_legacy["gd_neutral_pois"], 27)


if __name__ == "__main__":
    unittest.main()
