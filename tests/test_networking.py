from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import ssl
import threading
import time
import unittest
from typing import Any
from unittest import mock

from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidStatus

import net_client
import net_host
import protocol


class FakeMatch:
    """Deterministic MazeMatch test double matching MazeMatch's exact wire schema."""

    def __init__(self, settings: dict[str, Any], players: list[dict[str, Any]]) -> None:
        self.settings = dict(settings)
        self.players_meta = [dict(p) for p in players]
        self.finished = False
        self.finish_reason = ""
        self.tick_count = 0
        self.positions = {p["player_id"]: [0, idx] for idx, p in enumerate(players)}
        self.scores = {p["player_id"]: 1 for p in players}
        self.escaped = {p["player_id"]: False for p in players}
        self.escape_ms: dict[str, int | None] = {p["player_id"]: None for p in players}

    def remove_player(self, player_id: str) -> bool:
        before = len(self.players_meta)
        self.players_meta = [p for p in self.players_meta if p["player_id"] != player_id]
        self.positions.pop(player_id, None)
        self.scores.pop(player_id, None)
        self.escaped.pop(player_id, None)
        self.escape_ms.pop(player_id, None)
        if self.settings["gamemode"] == protocol.MODE_ESCAPE and self.escaped and all(self.escaped.values()):
            self.finished = True
            self.finish_reason = "ALL_ESCAPED"
        return len(self.players_meta) != before

    def _player_states(self) -> list[dict[str, Any]]:
        out = []
        for p in self.players_meta:
            pid = p["player_id"]
            pos = self.positions[pid]
            out.append(
                {
                    "player_id": pid,
                    "username": p["username"],
                    "slot": p["slot"],
                    "x": pos[0],
                    "y": pos[1],
                    "score": self.scores[pid],
                    "escaped": self.escaped[pid],
                    "escape_ms": self.escape_ms[pid],
                }
            )
        return out

    def get_initial_payload(self) -> dict[str, Any]:
        n = self.settings["grid_size"]
        return {
            "type": "GAME_START",
            "gamemode": self.settings["gamemode"],
            "grid_size": n,
            "walls": [[0] * n for _ in range(n)],
            "start_tile": [0, 0] if self.settings["gamemode"] == protocol.MODE_ESCAPE else None,
            "exit_tile": [2, 0] if self.settings["gamemode"] == protocol.MODE_ESCAPE else None,
            "duration_sec": self.settings["duration_sec"],
            "initial_painted": [[0, idx, p["slot"]] for idx, p in enumerate(self.players_meta)],
            "state": self.get_state_payload([]),
        }

    def apply_move(self, player_id: str, direction: str) -> list[dict[str, Any]]:
        if self.finished or player_id not in self.positions or self.escaped.get(player_id):
            return []
        dx, dy = protocol.DIRECTIONS[direction]
        pos = self.positions[player_id]
        pos[0] = max(0, pos[0] + dx)
        pos[1] = max(0, pos[1] + dy)
        slot = next(p["slot"] for p in self.players_meta if p["player_id"] == player_id)
        events: list[dict[str, Any]] = []

        if self.settings["gamemode"] == protocol.MODE_ESCAPE:
            if pos[0] >= 2:
                self.escaped[player_id] = True
                self.escape_ms[player_id] = 1500
                events.append({"kind": "PLAYER_ESCAPED", "player_id": player_id, "slot": slot, "escape_ms": 1500})
                if all(self.escaped.values()):
                    self.finished = True
                    self.finish_reason = "ALL_ESCAPED"
        else:
            self.scores[player_id] += 1
            events.append({"kind": "TILE_PAINTED", "x": pos[0], "y": pos[1], "slot": slot})
            if self.scores[player_id] >= 3:
                self.finished = True
                self.finish_reason = "BOARD_CLEARED"
        return events

    def tick(self) -> list[dict[str, Any]]:
        self.tick_count += 1
        return []

    def get_state_payload(self, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "type": "STATE_UPDATE",
            "remaining_sec": max(0.0, float(self.settings["duration_sec"]) - self.tick_count * 0.05),
            "elapsed_ms": self.tick_count * 50,
            "players": self._player_states(),
            "fruits": [],
            "waves_left": 0,
            "unpainted_left": 10,
            "finished": self.finished,
            "finish_reason": self.finish_reason,
            "events": list(events or []),
        }

    def get_game_over_payload(self) -> dict[str, Any]:
        ordered = sorted(self._player_states(), key=lambda item: (-item["score"], item["slot"]))
        leaderboard = [dict(item, rank=idx + 1) for idx, item in enumerate(ordered)]
        return {
            "type": "GAME_OVER",
            "gamemode": self.settings["gamemode"],
            "reason": self.finish_reason or "BOARD_CLEARED",
            "leaderboard": leaderboard,
        }


def wait_for_event(
    client: net_client.GameClient,
    event_type: str,
    timeout: float = 3.0,
    predicate=None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for evt in client.poll_events():
            if evt.get("type") == event_type and (predicate is None or predicate(evt)):
                return evt
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for event {event_type!r}")


class NetworkingIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._hosts: list[net_host.GameHostServer] = []
        self._clients: list[net_client.GameClient] = []

    def tearDown(self) -> None:
        for cli in reversed(self._clients):
            cli.close()
        for host in reversed(self._hosts):
            host.stop()

    def _make_host(self, username: str = "Alice", use_tunnel: bool = False, dev_mode: bool = False, match_factory=FakeMatch) -> net_host.GameHostServer:
        host = net_host.GameHostServer(
            host_username=username,
            use_tunnel=use_tunnel,
            dev_mode=dev_mode,
            match_factory=match_factory,
        )
        self._hosts.append(host)
        return host

    def _make_client(self) -> net_client.GameClient:
        cli = net_client.GameClient()
        self._clients.append(cli)
        return cli

    def test_host_start_local_fallback_and_idempotent_stop(self) -> None:
        self.assertIsInstance(net_host.find_cloudflared_exe(), str)
        with mock.patch("net_host.find_cloudflared_exe", return_value=""):
            host = self._make_host("Alice", use_tunnel=True)
            info = host.start(timeout=2.0)
        self.assertFalse(info["tunnel_active"])
        self.assertTrue(info["room_code"].startswith("MBL-127.0.0.1:"))
        self.assertIn("host_secret", info)
        self.assertNotIn(info["host_secret"], info["room_code"])
        host.stop()
        host.stop()

    def test_bad_token_and_non_join_first_packet_rejected(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        bad_cli = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx:
            bad_cli.connect(info["local_ws_url"], "Intruder", token="WRONGTOKEN1", timeout=3.0)
        self.assertEqual(ctx.exception.code, "AUTH_FAILED")

        async def send_non_join() -> dict[str, Any]:
            async with ws_connect(info["local_ws_url"], proxy=None) as ws:
                await ws.send(protocol.encode_packet({"type": "PING"}))
                raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                return protocol.parse_packet(raw, protocol.ALLOWED_SERVER_TYPES)

        pkt = asyncio.run(send_non_join())
        self.assertEqual(pkt["type"], "ERROR")
        self.assertEqual(pkt["error"]["code"], "AUTH_FAILED")

    def test_proxy_127_0_0_1_guest_cannot_spoof_is_host_without_host_secret(self) -> None:
        """Regression test for Security C1: remote tunnel client connecting via 127.0.0.1 before host cannot claim is_host."""
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        # Remote guest connects FIRST from 127.0.0.1 and even spoofs username "Alice", but lacks host_secret
        spoof_guest = self._make_client()
        w_guest = spoof_guest.connect(info["room_code"], "Alice")
        self.assertFalse(w_guest["is_host"])

        # True local host connects WITH host_secret -> gets is_host=True
        true_host = self._make_client()
        w_host = true_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        self.assertTrue(w_host["is_host"])

        # Spoof guest cannot update settings or start game
        spoof_guest.send_start_game()
        err = wait_for_event(spoof_guest, "ERROR")
        self.assertEqual(err["error"]["code"], "FORBIDDEN")

    def test_start_game_requires_at_least_two_players(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        c1 = self._make_client()
        welcome = c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        self.assertTrue(welcome["is_host"])

        c1.send_start_game()
        err = wait_for_event(c1, "ERROR")
        self.assertEqual(err["error"]["code"], "NEED_MORE_PLAYERS")

    def test_per_gamemode_player_caps_6_tiles_9_escape_and_switch_guard(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        # Default MODE_TILES allows up to 6 players (slots 0..5)
        clients: list[net_client.GameClient] = []
        for idx, name in enumerate(("Alice", "Bob", "Cara", "Dan", "Eve", "Frank")):
            cli = self._make_client()
            secret = info["host_secret"] if idx == 0 else None
            w = cli.connect(info["local_ws_url"], name, token=info["token"], host_secret=secret)
            self.assertEqual(w["slot"], idx)
            self.assertEqual(w["is_host"], idx == 0)
            clients.append(cli)

        # 7th player rejected in Tiles Coloring
        seventh = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx:
            seventh.connect(info["room_code"], "Grace", timeout=3.0)
        self.assertEqual(ctx.exception.code, "ROOM_FULL")

        # Host switches to Escape Master -> 7th, 8th, 9th players can join
        clients[0].send_update_settings({"gamemode": protocol.MODE_ESCAPE, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        wait_for_event(clients[0], "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_ESCAPE)

        for idx, name in enumerate(("Grace", "Heidi", "Ivan"), start=6):
            cli = self._make_client()
            w = cli.connect(info["room_code"], name, timeout=3.0)
            self.assertEqual(w["slot"], idx)
            clients.append(cli)

        # 10th player rejected in Escape Master
        tenth = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx10:
            tenth.connect(info["room_code"], "Judy", timeout=3.0)
        self.assertEqual(ctx10.exception.code, "ROOM_FULL")

        # Switching back to Tiles Coloring while 9 players are in lobby is rejected
        clients[0].send_update_settings({"gamemode": protocol.MODE_TILES, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        err = wait_for_event(clients[0], "ERROR")
        self.assertEqual(err["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(host.settings["gamemode"], protocol.MODE_ESCAPE)

    def test_browser_origin_allowlist_and_third_party_rejection(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        async def probe_origin(origin: str) -> str:
            async with ws_connect(info["local_ws_url"], origin=origin, proxy=None) as ws:
                await ws.send(protocol.encode_packet({"type": "JOIN", "username": "WebUser", "token": info["token"]}))
                raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                return protocol.parse_packet(raw, protocol.ALLOWED_SERVER_TYPES)["type"]

        for allowed in (
            "https://simonfrosty.github.io",
            "HTTPS://SIMONFROSTY.GITHUB.IO",
            "http://localhost:8000",
            "http://127.0.0.1:5173",
            "null",
        ):
            with self.subTest(allowed_origin=allowed):
                self.assertEqual(asyncio.run(probe_origin(allowed)), "WELCOME")

        for blocked in (
            "https://evil.example.com",
            "https://simonfrosty.github.io.evil.com",
            "http://localhost.evil.com",
        ):
            with self.subTest(blocked_origin=blocked):
                with self.assertRaises(InvalidStatus) as ctx:
                    asyncio.run(probe_origin(blocked))
                self.assertEqual(ctx.exception.response.status_code, 403)

    def test_host_only_settings_and_100x100_game_start_and_in_game_join_block(self) -> None:
        host = self._make_host("Alice", use_tunnel=False, dev_mode=False)
        info = host.start()

        c_host = self._make_client()
        c_guest = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c_guest.connect(info["room_code"], "Bob")

        c_guest.send_update_settings({"grid_size": 30})
        err_guest = wait_for_event(c_guest, "ERROR")
        self.assertEqual(err_guest["error"]["code"], "FORBIDDEN")

        c_host.send_update_settings({"grid_size": 100})
        err_host = wait_for_event(c_host, "ERROR")
        self.assertEqual(err_host["error"]["code"], "VALIDATION_ERROR")

        c_host.send_update_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 100, "density_mode": protocol.DENSITY_CUSTOM, "custom_density": 80, "duration_sec": 120},
            dev_mode=True,
        )
        wait_for_event(c_guest, "LOBBY_STATE", predicate=lambda e: e["settings"]["grid_size"] == 100)

        c_host.send_start_game()
        gs_host = wait_for_event(c_host, "GAME_START")
        gs_guest = wait_for_event(c_guest, "GAME_START")
        self.assertEqual(gs_host["grid_size"], 100)
        self.assertEqual(len(gs_guest["walls"]), 100)

        late = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx:
            late.connect(info["room_code"], "LateComer", timeout=3.0)
        self.assertEqual(ctx.exception.code, "GAME_IN_PROGRESS")

    def test_three_client_multiplayer_post_game_join_block_and_return_lobby(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        c1 = self._make_client()
        c2 = self._make_client()
        c3 = self._make_client()
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")
        c3.connect(info["room_code"], "Cara")

        c1.send_start_game()
        for cli in (c1, c2, c3):
            gs = wait_for_event(cli, "GAME_START")
            self.assertEqual(len(gs["state"]["players"]), 3)

        hb = wait_for_event(c3, "STATE_UPDATE", timeout=1.5)
        self.assertIn("remaining_sec", hb)

        c2.send_move("RIGHT")
        upd = wait_for_event(
            c1,
            "STATE_UPDATE",
            predicate=lambda e: any(p["player_id"] == "p2" and p["x"] == 1 for p in e.get("players", [])),
        )
        self.assertEqual(next(p for p in upd["players"] if p["player_id"] == "p2")["x"], 1)

        c1.send_move("RIGHT")
        c1.send_move("RIGHT")
        for cli in (c1, c2, c3):
            over = wait_for_event(cli, "GAME_OVER")
            self.assertEqual(over["leaderboard"][0]["player_id"], "p1")

        # Late join during POST_GAME Leaderboard must be rejected (Quality Finding 2)
        late_post = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx:
            late_post.connect(info["room_code"], "PostJoiner", timeout=3.0)
        self.assertEqual(ctx.exception.code, "GAME_IN_PROGRESS")

        c1.send_return_lobby()
        for cli in (c1, c2, c3):
            lobby = wait_for_event(cli, "LOBBY_STATE")
            self.assertEqual(len(lobby["players"]), 3)

    def test_mid_game_disconnect_escape_master_ends_both_orders(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        c1 = self._make_client()
        c2 = self._make_client()
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")

        c1.send_update_settings({"gamemode": protocol.MODE_ESCAPE, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        wait_for_event(c1, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_ESCAPE)
        c1.send_start_game()
        wait_for_event(c1, "GAME_START")
        wait_for_event(c2, "GAME_START")

        # Bob disconnects BEFORE Alice reaches the exit -> when Alice reaches x=2, match ends immediately!
        c2.close()
        time.sleep(0.1)
        c1.send_move("RIGHT")
        c1.send_move("RIGHT")
        over = wait_for_event(c1, "GAME_OVER", timeout=3.0)
        self.assertEqual(over["gamemode"], protocol.MODE_ESCAPE)
        self.assertEqual(over["reason"], "ALL_ESCAPED")

    def test_real_maze_engine_integration_when_present(self) -> None:
        if importlib.util.find_spec("maze_engine") is None:
            self.skipTest("maze_engine not yet present")
        host = self._make_host("Alice", use_tunnel=False, dev_mode=True, match_factory=None)
        info = host.start()
        c1 = self._make_client()
        c2 = self._make_client()
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")
        c1.send_update_settings({"gamemode": protocol.MODE_TILES, "grid_size": 10, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 60}, dev_mode=True)
        wait_for_event(c2, "LOBBY_STATE", predicate=lambda e: e["settings"]["grid_size"] == 10)
        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.25):
            c1.send_start_game()
            gs1 = wait_for_event(c1, "GAME_START")
            gs2 = wait_for_event(c2, "GAME_START")
        self.assertEqual(gs1["grid_size"], 10)
        self.assertEqual(len(gs2["walls"]), 10)
        self.assertGreater(gs1["countdown_sec"], 0.0)
        self.assertGreater(gs2["state"]["countdown_sec"], 0.0)

        p1_init = next((p["x"], p["y"]) for p in gs1["state"]["players"] if p["player_id"] == "p1")
        open_dir = next(
            d
            for d, bit in protocol.DIR_WALL_BITS.items()
            if not (gs1["walls"][p1_init[1]][p1_init[0]] & bit)
            and 0 <= p1_init[0] + protocol.DIRECTIONS[d][0] < 10
            and 0 <= p1_init[1] + protocol.DIRECTIONS[d][1] < 10
        )

        # Move during countdown is frozen
        c1.send_move(open_dir)
        time.sleep(0.08)
        st_frozen = wait_for_event(c2, "STATE_UPDATE")
        p1_frozen = next(p for p in st_frozen["players"] if p["player_id"] == "p1")
        self.assertEqual((p1_frozen["x"], p1_frozen["y"]), p1_init)

        # After countdown expires, movement unlocks cleanly
        time.sleep(0.25)
        c1.send_move(open_dir)
        upd = wait_for_event(
            c2,
            "STATE_UPDATE",
            predicate=lambda e: any(p["player_id"] == "p1" and (p["x"], p["y"]) != p1_init for p in e.get("players", [])),
        )
        p1 = next(p for p in upd["players"] if p["player_id"] == "p1")
        self.assertGreaterEqual(p1["score"], 2)

    def test_guest_packets_omit_host_private_local_room_code_and_1v1_tiles_drop_ends_match(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()
        c_host = self._make_client()
        c_guest = self._make_client()

        w_host = c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        w_guest = c_guest.connect(info["room_code"], "Bob")

        self.assertTrue(w_host["local_room_code"].startswith("MBL-"))
        self.assertEqual(w_guest.get("local_room_code", ""), "")
        self.assertEqual(w_guest["lobby"].get("local_room_code", ""), "")

        c_host.send_start_game()
        wait_for_event(c_host, "GAME_START")
        wait_for_event(c_guest, "GAME_START")

        # Only opponent disconnects mid-game in 1v1 Tiles Coloring -> match ends cleanly to Leaderboard
        c_guest.close()
        over = wait_for_event(c_host, "GAME_OVER", timeout=3.0)
        self.assertEqual(over["reason"], "OPPONENT_LEFT")

    def test_non_ascii_host_secret_safe_and_escape_to_tiles_reseats_high_slots(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()

        c_host = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])

        # Non-ASCII host_secret must NOT raise TypeError in hmac.compare_digest
        c_non_ascii = self._make_client()
        w_na = c_non_ascii.connect(info["local_ws_url"], "Nora", token=info["token"], host_secret="é-secret")
        self.assertFalse(w_na["is_host"])

        # Switch to ESCAPE_MASTER, fill up to 8 players (slots 0..7), drop slots 1..2 (leaving 6 players including slots 6, 7),
        # then switch back to TILES_COLORING -> all 6 remaining players must be compacted into slots 0..5!
        c_host.send_update_settings({"gamemode": protocol.MODE_ESCAPE, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_ESCAPE)

        extra = [c_non_ascii]
        for idx in range(6):
            cli = self._make_client()
            cli.connect(info["room_code"], f"Guest{idx}")
            extra.append(cli)

        # Disconnect 2 middle guests so 6 players remain with high slot numbers (6, 7)
        extra[0].close()
        extra[1].close()
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 6)

        c_host.send_update_settings({"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        lobby_tiles = wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_TILES)
        slots = sorted(p["slot"] for p in lobby_tiles["players"])
        self.assertEqual(slots, [0, 1, 2, 3, 4, 5])

        # Switch back to ESCAPE_MASTER and join a new 7th player -> player_ids MUST remain 100% unique (Audit #1)
        c_host.send_update_settings({"gamemode": protocol.MODE_ESCAPE, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120})
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_ESCAPE)
        newcomer = self._make_client()
        newcomer.connect(info["room_code"], "NewSeventh")
        lobby_esc = wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 7)
        pids = [p["player_id"] for p in lobby_esc["players"]]
        self.assertEqual(len(set(pids)), 7, f"Duplicate player_ids assigned after slot compaction: {pids}")

    def test_post_game_rejects_update_settings_until_return_lobby(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()
        c1 = self._make_client()
        c2 = self._make_client()
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")

        c1.send_start_game()
        wait_for_event(c1, "GAME_START")
        c1.send_move("RIGHT")
        c1.send_move("RIGHT")
        wait_for_event(c1, "GAME_OVER")
        self.assertEqual(host.state, "POST_GAME")

        # Sending UPDATE_SETTINGS during POST_GAME (e.g. unlocking DEVELOPER on Leaderboard) must NOT yank room to LOBBY
        c1.send_update_settings(protocol.default_lobby_settings(), dev_mode=True)
        err = wait_for_event(c1, "ERROR")
        self.assertEqual(host.state, "POST_GAME")
        self.assertIn(err["error"]["code"], ("GAME_IN_PROGRESS", "VALIDATION_ERROR"))

    def test_host_only_abort_game_returns_all_clients_to_lobby_without_game_over(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()
        c_host = self._make_client()
        c_guest = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c_guest.connect(info["room_code"], "Bob")

        # Drain initial LOBBY_STATE events
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 2)
        wait_for_event(c_guest, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 2)

        # In LOBBY: guest gets FORBIDDEN, host gets VALIDATION_ERROR
        c_guest.send_abort_game()
        err_g_lobby = wait_for_event(c_guest, "ERROR")
        self.assertEqual(err_g_lobby["error"]["code"], "FORBIDDEN")

        c_host.send_abort_game()
        err_h_lobby = wait_for_event(c_host, "ERROR")
        self.assertEqual(err_h_lobby["error"]["code"], "VALIDATION_ERROR")

        # Start match
        c_host.send_start_game()
        wait_for_event(c_host, "GAME_START")
        wait_for_event(c_guest, "GAME_START")
        self.assertEqual(host.state, "IN_GAME")

        # Guest cannot abort mid-match
        c_guest.send_abort_game()
        err_g_game = wait_for_event(c_guest, "ERROR")
        self.assertEqual(err_g_game["error"]["code"], "FORBIDDEN")
        self.assertEqual(host.state, "IN_GAME")

        # Host aborts mid-match -> both clients receive LOBBY_STATE immediately with NO GAME_OVER
        c_host.poll_events()
        c_guest.poll_events()
        c_host.send_abort_game()
        lobby_h = wait_for_event(c_host, "LOBBY_STATE")
        lobby_g = wait_for_event(c_guest, "LOBBY_STATE")
        self.assertEqual(len(lobby_h["players"]), 2)
        self.assertEqual(len(lobby_g["players"]), 2)
        self.assertEqual(host.state, "LOBBY")
        self.assertIsNone(host.match)

        time.sleep(0.12)
        leftover_h = c_host.poll_events()
        leftover_g = c_guest.poll_events()
        self.assertFalse(any(e["type"] == "GAME_OVER" for e in leftover_h + leftover_g))

        # Room can start another match cleanly after abort; POST_GAME rejects ABORT_GAME
        c_host.send_start_game()
        wait_for_event(c_host, "GAME_START")
        wait_for_event(c_guest, "GAME_START")
        c_host.send_move("RIGHT")
        c_host.send_move("RIGHT")
        wait_for_event(c_host, "GAME_OVER")
        self.assertEqual(host.state, "POST_GAME")
        c_host.send_abort_game()
        err_post = wait_for_event(c_host, "ERROR")
        self.assertEqual(err_post["error"]["code"], "VALIDATION_ERROR")

    def test_coming_soon_gamemodes_selectable_in_lobby_but_blocked_on_start_game(self) -> None:
        host = self._make_host("Alice", use_tunnel=False)
        info = host.start()
        c_host = self._make_client()
        c_guest = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c_guest.connect(info["room_code"], "Bob")

        for mode in (protocol.MODE_BULLET, protocol.MODE_HIDE):
            with self.subTest(gamemode=mode):
                c_host.send_update_settings(
                    {"gamemode": mode, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
                )
                lobby_g = wait_for_event(c_guest, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == mode)
                self.assertEqual(lobby_g["settings"]["gamemode"], mode)

                c_host.send_start_game()
                err = wait_for_event(c_host, "ERROR")
                self.assertEqual(err["error"]["code"], "MODE_UNAVAILABLE")
                self.assertEqual(host.state, "LOBBY")
                self.assertIsNone(host.match)

        # Switching back to a playable mode starts cleanly
        c_host.send_update_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_TILES)
        c_host.send_start_game()
        wait_for_event(c_host, "GAME_START")

    def test_ground_defense_solo_start_actions_and_abort_roundtrip(self) -> None:
        host = self._make_host("Alice", use_tunnel=False, dev_mode=False, match_factory=None)
        info = host.start()
        c_host = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])

        # Switch to Ground Defense (grid >= 35) and start SOLO with 1 player
        c_host.send_update_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_GROUND)

        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.1):
            c_host.send_start_game()
            gs = wait_for_event(c_host, "GAME_START", timeout=4.0)

        self.assertEqual(gs["gamemode"], protocol.MODE_GROUND)
        self.assertEqual(gs["grid_size"], 35)
        self.assertIn("gd_init", gs)
        self.assertEqual(len(gs["gd_init"]["pois"]), 9)  # 1 Center + 3 Ally + 1 Enemy + 4 Neutral
        self.assertNotIn("dev_stats", gs["state"])

        # Wait for short countdown to expire
        time.sleep(0.15)
        c_host.poll_events()

        # AIM + SHOOT round-trip
        c_host.send_aim("DOWN")
        upd_aim = wait_for_event(
            c_host,
            "STATE_UPDATE",
            predicate=lambda e: any(p["player_id"] == "p1" and p.get("aim_dir") == "DOWN" for p in e.get("players", [])),
        )
        self.assertEqual(upd_aim["players"][0]["aim_dir"], "DOWN")

        c_host.send_shoot("RIGHT")
        upd_shoot = wait_for_event(
            c_host,
            "STATE_UPDATE",
            predicate=lambda e: any(ev.get("kind") == "LASER_FIRED" for ev in e.get("events", [])),
        )
        self.assertTrue(any(ev.get("kind") == "LASER_FIRED" for ev in upd_shoot["events"]))

        # Grant coins on host match and verify USE_MEDKIT (50Y + 1R) & BUY_ALLY_UNIT (120Y -> 6 Allies) round-trips
        p1_obj = host.match._players_by_id["p1"]
        p1_obj.yellow_coins = 200.0
        p1_obj.red_coins = 1
        c_host.send_use_medkit()
        upd_mk = wait_for_event(
            c_host,
            "STATE_UPDATE",
            predicate=lambda e: any(ev.get("kind") == "MEDKIT_USED" for ev in e.get("events", [])),
        )
        self.assertGreaterEqual(len(upd_mk["gd"]["heal_bubbles"]), 1)

        c_host.send_buy_ally_unit()
        upd_buy = wait_for_event(
            c_host,
            "STATE_UPDATE",
            predicate=lambda e: any(ev.get("kind") == "ALLY_BOUGHT" for ev in e.get("events", [])),
        )
        self.assertTrue(any(ev.get("kind") == "ALLY_BOUGHT" and ev.get("count") == 6 for ev in upd_buy["events"]))
        self.assertGreater(upd_buy["players"][0]["ally_buy_cd"], 0.0)

        # Knock out p1 and verify REVIVE round-trip
        p1_obj.hp = 0.0
        p1_obj.knocked_out = True
        c_host.send_revive()
        upd_rev = wait_for_event(
            c_host,
            "STATE_UPDATE",
            predicate=lambda e: any(ev.get("kind") == "PLAYER_REVIVED" for ev in e.get("events", [])),
        )
        self.assertFalse(upd_rev["players"][0]["knocked_out"])
        self.assertEqual(upd_rev["players"][0]["hp"], 100.0)

        # ABORT_GAME returns cleanly to lobby
        c_host.send_abort_game()
        lobby = wait_for_event(c_host, "LOBBY_STATE")
        self.assertEqual(len(lobby["players"]), 1)
        self.assertEqual(host.state, "LOBBY")

    def test_ground_defense_dev_stats_attached_only_when_dev_mode_enabled(self) -> None:
        host = self._make_host("Alice", use_tunnel=False, dev_mode=True, match_factory=None)
        info = host.start()
        c_host = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])

        c_host.send_update_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_HARD,
                "gd_neutral_pois": 4,
                "maze_gen": protocol.MAZE_GEN_V2,
            },
            dev_mode=True,
        )
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: e["settings"]["gamemode"] == protocol.MODE_GROUND)

        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.05):
            c_host.send_start_game()
            gs = wait_for_event(c_host, "GAME_START", timeout=4.0)

        self.assertIn("dev_stats", gs["state"])
        self.assertEqual(gs["state"]["dev_stats"]["maze_kind"], "V2-EXP")
        upd = wait_for_event(c_host, "STATE_UPDATE", timeout=2.0)
        self.assertIn("dev_stats", upd)
        self.assertIn("tick_ms", upd["dev_stats"])
        self.assertEqual(upd["dev_stats"]["enemy_poi_cap"], 6)
        self.assertEqual(upd["dev_stats"]["stray_cap"], 50)
        self.assertEqual(upd["dev_stats"]["ally_buy_cap"], 0)
        self.assertIn("enemy_poi_levels", upd["dev_stats"])


class _FakeWebSocket:
    """Minimal async WebSocket test double for GameClient handshake tests."""

    def __init__(self, welcome_pkt: dict[str, Any]) -> None:
        self._welcome = protocol.encode_packet(welcome_pkt)
        self.sent: list[str] = []
        self._sent_welcome = False
        self._closed = asyncio.Event()

    async def __aenter__(self) -> "_FakeWebSocket":
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    async def send(self, payload: str) -> None:
        self.sent.append(payload)

    async def recv(self) -> str:
        if not self._sent_welcome:
            self._sent_welcome = True
            return self._welcome
        await self._closed.wait()
        raise StopAsyncIteration

    def __aiter__(self) -> "_FakeWebSocket":
        return self

    async def __anext__(self) -> str:
        await self._closed.wait()
        raise StopAsyncIteration

    async def close(self) -> None:
        self._closed.set()


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        return None

    def read(self, _limit: int = -1) -> bytes:
        return self._body


class DnsFallbackAndTunnelHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._hosts: list[net_host.GameHostServer] = []
        self._clients: list[net_client.GameClient] = []

    def tearDown(self) -> None:
        for cli in reversed(self._clients):
            cli.close()
        for host in reversed(self._hosts):
            host.stop()

    def test_doh_json_parser_and_ip_validation(self) -> None:
        # Hostname validator accepts public FQDNs and rejects IP literals, localhost, and injection chars
        self.assertTrue(net_client._is_valid_dns_hostname("cool-fox.trycloudflare.com"))
        self.assertTrue(net_client._is_valid_dns_hostname("Cool-Fox.TryCloudflare.Com."))
        for bad_host in (
            "",
            "localhost",
            "foo.localhost",
            "127.0.0.1",
            "104.18.32.7",
            "::1",
            "singlelabel",
            "bad..host.com",
            "bad.com?name=evil",
            "bad.com/path",
            "-leading.trycloudflare.com",
        ):
            with self.subTest(bad_host=bad_host):
                self.assertFalse(net_client._is_valid_dns_hostname(bad_host))

        # Cloudflare DoH response with CNAME + valid/invalid/private/loopback/duplicate A records
        cf_payload = {
            "Status": 0,
            "Answer": [
                {"name": "room.trycloudflare.com.", "type": 5, "TTL": 60, "data": "edge.trycloudflare.com."},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "127.0.0.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "0.0.0.0"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "10.0.0.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "172.16.0.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "192.168.1.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "100.64.0.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "169.254.169.254"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "224.0.0.1"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "not-an-ip"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "2606:4700::6812:2007"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "104.18.32.7"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "104.18.32.7"},
                {"name": "edge.trycloudflare.com.", "type": 1, "TTL": 60, "data": "172.64.155.249"},
            ],
        }
        self.assertEqual(net_client._parse_doh_ips(cf_payload, expected_version=4), ["104.18.32.7", "172.64.155.249"])

        # Google DoH response with AAAA records + private ULA / loopback / link-local / IPv4-mapped filtering
        google_payload = json.dumps(
            {
                "Status": 0,
                "Answer": [
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "::1"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "fe80::1"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "fc00::1"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "::ffff:127.0.0.1"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "::ffff:169.254.169.254"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "104.18.32.7"},
                    {"name": "room.trycloudflare.com.", "type": 28, "TTL": 60, "data": "2606:4700::6812:2007"},
                ],
            }
        )
        self.assertEqual(net_client._parse_doh_ips(google_payload, expected_version=6), ["2606:4700::6812:2007"])

        # NXDOMAIN / SERVFAIL / malformed JSON return empty list
        self.assertEqual(net_client._parse_doh_ips({"Status": 3, "Answer": [{"type": 1, "data": "104.18.32.7"}]}), [])
        self.assertEqual(net_client._parse_doh_ips(b"{broken-json"), [])

        # resolve_host_doh tries 1.1.1.1 -> dns.google -> dns.alidns.com for A, rescuing cached NXDOMAIN
        seen_urls_alidns: list[str] = []

        def fake_urlopen_alidns_rescues(req, timeout=None, context=None):
            seen_urls_alidns.append(req.full_url)
            self.assertEqual(req.get_header("Accept"), "application/dns-json")
            self.assertIsInstance(context, ssl.SSLContext)
            if "1.1.1.1" in req.full_url:
                return _FakeHTTPResponse({"Status": 3})  # Cached NXDOMAIN on 1.1.1.1
            if "dns.google" in req.full_url:
                return _FakeHTTPResponse({"Status": 3})  # Cached NXDOMAIN on dns.google
            if "dns.alidns.com" in req.full_url:
                return _FakeHTTPResponse({"Status": 0, "Answer": [{"type": 1, "data": "104.18.32.7"}]})
            return _FakeHTTPResponse({"Status": 3})

        with mock.patch("net_client.urllib.request.urlopen", side_effect=fake_urlopen_alidns_rescues):
            ips_ali = net_client.resolve_host_doh("fresh-fox.trycloudflare.com", timeout=2.0)

        self.assertEqual(ips_ali, ["104.18.32.7"])
        self.assertEqual(
            seen_urls_alidns,
            [
                "https://1.1.1.1/dns-query?name=fresh-fox.trycloudflare.com&type=A",
                "https://dns.google/resolve?name=fresh-fox.trycloudflare.com&type=A",
                "https://dns.alidns.com/resolve?name=fresh-fox.trycloudflare.com&type=A",
            ],
        )

        # resolve_host_doh falls back across all 3 DoH endpoints (1.1.1.1 -> dns.google -> dns.alidns.com) from A to AAAA
        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=None, context=None):
            seen_urls.append(req.full_url)
            self.assertEqual(req.get_header("Accept"), "application/dns-json")
            self.assertIsInstance(context, ssl.SSLContext)
            if "1.1.1.1" in req.full_url and "type=A" in req.full_url and "AAAA" not in req.full_url:
                raise OSError("1.1.1.1 blocked")
            if "dns.google" in req.full_url and "type=A" in req.full_url and "AAAA" not in req.full_url:
                return _FakeHTTPResponse({"Status": 0, "Answer": []})
            if "dns.alidns.com" in req.full_url and "type=A" in req.full_url and "AAAA" not in req.full_url:
                return _FakeHTTPResponse({"Status": 3})
            if "1.1.1.1" in req.full_url and "type=AAAA" in req.full_url:
                return _FakeHTTPResponse({"Status": 0, "Answer": [{"type": 28, "data": "2606:4700::6812:2007"}]})
            return _FakeHTTPResponse({"Status": 3})

        with mock.patch("net_client.urllib.request.urlopen", side_effect=fake_urlopen):
            ips = net_client.resolve_host_doh("quick-fox.trycloudflare.com", timeout=2.0)

        self.assertEqual(ips, ["2606:4700::6812:2007"])
        self.assertEqual(
            seen_urls,
            [
                "https://1.1.1.1/dns-query?name=quick-fox.trycloudflare.com&type=A",
                "https://dns.google/resolve?name=quick-fox.trycloudflare.com&type=A",
                "https://dns.alidns.com/resolve?name=quick-fox.trycloudflare.com&type=A",
                "https://1.1.1.1/dns-query?name=quick-fox.trycloudflare.com&type=AAAA",
            ],
        )

        # Verify query_host_doh reports (ips=[], doh_reachable=True) on HTTP 200 NXDOMAIN
        with mock.patch("net_client.urllib.request.urlopen", return_value=_FakeHTTPResponse({"Status": 3})):
            ips_nx, reachable_nx = net_client.query_host_doh("nx-room.trycloudflare.com", timeout=1.0)
        self.assertEqual(ips_nx, [])
        self.assertTrue(reachable_nx)

    def test_client_doh_fallback_on_os_dns_failure_preserves_tls_and_host(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []
        welcome_pkt = {
            "type": "WELCOME",
            "player_id": "p2",
            "slot": 1,
            "is_host": False,
            "room_code": "MB1-quick-test-ABCDEF12",
            "local_room_code": "",
            "lobby": {"type": "LOBBY_STATE", "players": []},
        }

        async def fake_connect(uri: str, **kwargs: Any) -> _FakeWebSocket:
            calls.append((uri, dict(kwargs)))
            if "host" not in kwargs:
                raise socket.gaierror(11001, "getaddrinfo failed")
            return _FakeWebSocket(welcome_pkt)

        cli = net_client.GameClient()
        self._clients.append(cli)
        with (
            mock.patch("net_client._has_configured_proxy", return_value=False),
            mock.patch("net_client.resolve_host_doh", return_value=["104.18.32.7"]) as mock_doh,
            mock.patch("net_client.connect", side_effect=fake_connect),
        ):
            welcome = cli.connect("MB1-quick-test-ABCDEF12", "Bob", timeout=3.0)

        self.assertEqual(welcome["player_id"], "p2")
        mock_doh.assert_called_once()
        self.assertEqual(len(calls), 2)
        # First call used normal URI without host override
        self.assertEqual(calls[0][0], "wss://quick-test.trycloudflare.com")
        self.assertNotIn("host", calls[0][1])
        # Second call preserved original wss:// URI (Host header), strict TLS, SNI server_hostname, and direct IP
        uri2, kwargs2 = calls[1]
        self.assertEqual(uri2, "wss://quick-test.trycloudflare.com")
        self.assertEqual(kwargs2["host"], "104.18.32.7")
        self.assertEqual(kwargs2["server_hostname"], "quick-test.trycloudflare.com")
        self.assertIsNone(kwargs2["proxy"])
        self.assertNotIn("ssl", kwargs2)  # Never disabled; websockets enforces default verified SSLContext for wss://

    def test_client_dns_retry_backoff_proxy_guard_and_clear_error(self) -> None:
        welcome_pkt = {
            "type": "WELCOME",
            "player_id": "p2",
            "slot": 1,
            "is_host": False,
            "room_code": "MB1-retry-room-ABCDEF12",
            "local_room_code": "",
            "lobby": {"type": "LOBBY_STATE", "players": []},
        }

        # Subtest 1: DoH returns empty first, then resolves on retry -> connects cleanly
        doh_results = iter([[], ["104.18.32.7"]])

        async def connect_succeeds_with_ip(uri: str, **kwargs: Any) -> _FakeWebSocket:
            if "host" not in kwargs:
                raise socket.gaierror(11001, "getaddrinfo failed")
            return _FakeWebSocket(welcome_pkt)

        cli_retry = net_client.GameClient()
        self._clients.append(cli_retry)
        with (
            mock.patch.object(net_client, "_DOH_RETRY_BACKOFFS_SEC", (0.02, 0.02)),
            mock.patch("net_client._has_configured_proxy", return_value=False),
            mock.patch("net_client.resolve_host_doh", side_effect=lambda _h, _t: next(doh_results, [])),
            mock.patch("net_client.connect", side_effect=connect_succeeds_with_ip),
        ):
            w = cli_retry.connect("MB1-retry-room-ABCDEF12", "Bob", timeout=3.0)
        self.assertEqual(w["player_id"], "p2")

        # Subtest 2: Both OS DNS and DoH fail -> clear user-facing DNS error without hanging
        async def always_gaierror(uri: str, **kwargs: Any) -> Any:
            raise socket.gaierror(11001, "getaddrinfo failed")

        cli_fail = net_client.GameClient()
        self._clients.append(cli_fail)
        t0 = time.monotonic()
        with (
            mock.patch.object(net_client, "_DOH_RETRY_BACKOFFS_SEC", (0.02, 0.02)),
            mock.patch("net_client._has_configured_proxy", return_value=False),
            mock.patch("net_client.resolve_host_doh", return_value=[]),
            mock.patch("net_client.connect", side_effect=always_gaierror),
        ):
            with self.assertRaises(protocol.ProtocolError) as ctx:
                cli_fail.connect("MB1-dead-room-ABCDEF12", "Bob", timeout=2.0)
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertEqual(ctx.exception.code, "CONNECTION_FAILED")
        self.assertIn("DNS lookup failed", ctx.exception.message)
        self.assertIn("closed", ctx.exception.message.lower())

        # Subtest 3: When a system proxy is configured, direct-IP DoH fallback does NOT bypass proxy
        cli_proxy = net_client.GameClient()
        self._clients.append(cli_proxy)
        with (
            mock.patch("net_client._has_configured_proxy", return_value=True),
            mock.patch("net_client.resolve_host_doh", return_value=["104.18.32.7"]) as mock_doh_proxy,
            mock.patch("net_client.connect", side_effect=always_gaierror) as mock_conn_proxy,
        ):
            with self.assertRaises(protocol.ProtocolError) as ctx_proxy:
                cli_proxy.connect("MB1-proxy-room-ABCDEF12", "Bob", timeout=2.0)
        self.assertEqual(ctx_proxy.exception.code, "CONNECTION_FAILED")
        mock_doh_proxy.assert_not_called()
        self.assertEqual(mock_conn_proxy.call_count, 1)

        # Broken/unparseable proxy lookup fails closed (True) so direct-IP fallback never bypasses proxy enforcement
        with mock.patch("net_client.get_proxy", side_effect=RuntimeError("broken proxy config")):
            self.assertTrue(net_client._has_configured_proxy("wss://proxy-room.trycloudflare.com", True))

        # Subtest 4: TLS certificate errors during DoH IP connect abort immediately (never downgraded)
        async def ssl_fail_on_ip(uri: str, **kwargs: Any) -> Any:
            if "host" not in kwargs:
                raise socket.gaierror(11001, "getaddrinfo failed")
            raise ssl.SSLCertVerificationError("certificate verify failed")

        cli_ssl = net_client.GameClient()
        self._clients.append(cli_ssl)
        with (
            mock.patch("net_client._has_configured_proxy", return_value=False),
            mock.patch("net_client.resolve_host_doh", return_value=["104.18.32.7", "172.64.155.249"]),
            mock.patch("net_client.connect", side_effect=ssl_fail_on_ip) as mock_conn_ssl,
        ):
            with self.assertRaises(protocol.ProtocolError) as ctx_ssl:
                cli_ssl.connect("MB1-ssl-room-ABCDEF12", "Bob", timeout=2.0)
        self.assertEqual(ctx_ssl.exception.code, "CONNECTION_FAILED")
        self.assertIn("certificate verify failed", ctx_ssl.exception.message)
        self.assertEqual(mock_conn_ssl.call_count, 2)  # 1 OS attempt + 1 IP attempt, immediately aborted on SSLError

    def test_host_ignores_api_trycloudflare_and_non_tunnel_urls(self) -> None:
        # Regex must ignore api.trycloudflare.com, www.trycloudflare.com, and suffix-spoofed hosts
        for ignored_line in (
            'ERR Post "https://api.trycloudflare.com/tunnel": dial tcp: lookup api.trycloudflare.com: no such host',
            "https://API.TRYCLOUDFLARE.COM/tunnel",
            "https://www.trycloudflare.com",
            "https://sunny-otter.trycloudflare.com.evil.com",
            "https://-bad.trycloudflare.com",
        ):
            with self.subTest(ignored_line=ignored_line):
                self.assertIsNone(net_host._TRYCF_STDERR_RE.search(ignored_line))

        m_valid = net_host._TRYCF_STDERR_RE.search("INF |  https://sunny-otter-blue.trycloudflare.com  |")
        self.assertIsNotNone(m_valid)
        assert m_valid is not None
        self.assertEqual(m_valid.group(0), "https://sunny-otter-blue.trycloudflare.com")

        # Subtest 1: Offline cloudflared printing only api.trycloudflare.com error falls back to local room
        class _OfflineProc:
            def __init__(self) -> None:
                self._rc: int | None = None
                self.stderr = self._iter_lines()

            def _iter_lines(self):
                yield 'ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel": no such host\n'
                self._rc = 1

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                self._rc = 1
                return 1

            def terminate(self) -> None:
                self._rc = 0

            def kill(self) -> None:
                self._rc = -9

        with (
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=_OfflineProc()),
        ):
            host_offline = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host_offline)
            info_offline = host_offline.start(timeout=3.0)

        self.assertFalse(info_offline["tunnel_active"])
        self.assertTrue(info_offline["room_code"].startswith("MBL-"))
        self.assertNotIn("api", info_offline["room_code"].lower())

        # Subtest 2: Transient api.trycloudflare.com error followed by real quick tunnel URL activates cleanly
        release_live = threading.Event()

        class _RetryStderr:
            def __init__(self) -> None:
                self._lines = iter(
                    [
                        'WRN Post "https://api.trycloudflare.com/tunnel": temporary error\n',
                        "INF |  https://real-otter.trycloudflare.com  |\n",
                        "INF Registered tunnel connection connIndex=0 connection=abc\n",
                    ]
                )

            def __iter__(self):
                return self

            def __next__(self) -> str:
                try:
                    return next(self._lines)
                except StopIteration:
                    release_live.wait(timeout=5.0)
                    raise

            def close(self) -> None:
                release_live.set()

        class _RetryProc:
            def __init__(self) -> None:
                self.stderr = _RetryStderr()
                self._rc: int | None = None

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                release_live.wait(timeout=timeout)
                if self._rc is None:
                    self._rc = 0
                return self._rc

            def terminate(self) -> None:
                self._rc = 0
                release_live.set()

            def kill(self) -> None:
                self._rc = -9
                release_live.set()

        with (
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=_RetryProc()),
        ):
            host_retry = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host_retry)
            info_retry = host_retry.start(timeout=3.0)

        self.assertTrue(info_retry["tunnel_active"])
        self.assertTrue(info_retry["room_code"].startswith("MB1-real-otter-"))

    def test_host_waits_for_registered_connection_without_dns_and_fails_open(self) -> None:
        # Premature host-side DNS polling must be completely removed
        self.assertFalse(hasattr(net_host, "_wait_for_tunnel_dns_ready"))

        real_getaddrinfo = socket.getaddrinfo
        trycf_dns_queries: list[str] = []

        def guard_getaddrinfo(host, *args, **kwargs):
            if isinstance(host, str) and "trycloudflare.com" in host.lower():
                trycf_dns_queries.append(host)
            return real_getaddrinfo(host, *args, **kwargs)

        # Subtest 1: Waits for "Registered tunnel connection" fast with ZERO DNS/DoH queries
        release_fast = threading.Event()
        reg_seen_at: list[float] = []

        class _FastRegStderr:
            def __init__(self) -> None:
                self._step = 0

            def __iter__(self):
                return self

            def __next__(self) -> str:
                if self._step == 0:
                    self._step = 1
                    return "INF | https://fast-otter.trycloudflare.com |\n"
                if self._step == 1:
                    self._step = 2
                    time.sleep(0.06)
                    reg_seen_at.append(time.monotonic())
                    return "INF Registered tunnel connection connIndex=0\n"
                release_fast.wait(timeout=5.0)
                raise StopIteration

            def close(self) -> None:
                release_fast.set()

        class _LiveProc:
            def __init__(self, stderr_obj: Any, release_evt: threading.Event) -> None:
                self.stderr = stderr_obj
                self._release_evt = release_evt
                self._rc: int | None = None

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                self._release_evt.wait(timeout=timeout)
                if self._rc is None:
                    self._rc = 0
                return self._rc

            def terminate(self) -> None:
                self._rc = 0
                self._release_evt.set()

            def kill(self) -> None:
                self._rc = -9
                self._release_evt.set()

        t0 = time.monotonic()
        with (
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=_LiveProc(_FastRegStderr(), release_fast)),
            mock.patch("net_client.query_host_doh", side_effect=AssertionError("Host must never call query_host_doh")),
            mock.patch("net_client.resolve_host_doh", side_effect=AssertionError("Host must never call resolve_host_doh")),
            mock.patch("socket.getaddrinfo", side_effect=guard_getaddrinfo),
        ):
            host_fast = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host_fast)
            info_fast = host_fast.start(timeout=5.0)
        elapsed_fast = time.monotonic() - t0

        self.assertTrue(info_fast["tunnel_active"])
        self.assertTrue(info_fast["room_code"].startswith("MB1-fast-otter-"))
        self.assertEqual(len(reg_seen_at), 1)
        self.assertLess(elapsed_fast, 1.5)
        self.assertEqual(trycf_dns_queries, [])

        # Subtest 2: Fails open cleanly when URL is captured and process stays alive without registration line
        release_failopen = threading.Event()

        class _UrlOnlyStderr:
            def __init__(self) -> None:
                self._yielded = False

            def __iter__(self):
                return self

            def __next__(self) -> str:
                if not self._yielded:
                    self._yielded = True
                    return "INF | https://fail-open.trycloudflare.com |\n"
                release_failopen.wait(timeout=5.0)
                raise StopIteration

            def close(self) -> None:
                release_failopen.set()

        t1 = time.monotonic()
        with (
            mock.patch.object(net_host, "_TUNNEL_REGISTER_MAX_WAIT_SEC", 0.15),
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=_LiveProc(_UrlOnlyStderr(), release_failopen)),
            mock.patch("net_client.query_host_doh", side_effect=AssertionError("Host must never call query_host_doh")),
            mock.patch("socket.getaddrinfo", side_effect=guard_getaddrinfo),
        ):
            host_fo = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host_fo)
            info_fo = host_fo.start(timeout=5.0)
        elapsed_fo = time.monotonic() - t1

        self.assertTrue(info_fo["tunnel_active"])
        self.assertTrue(info_fo["room_code"].startswith("MB1-fail-open-"))
        self.assertGreaterEqual(elapsed_fo, 0.12)
        self.assertLess(elapsed_fo, 1.5)
        self.assertEqual(trycf_dns_queries, [])

        # Subtest 3: Aborts early if cloudflared exits before registration completes
        class _CrashBeforeRegProc:
            def __init__(self) -> None:
                self._rc: int | None = None
                self.stderr = self._iter_lines()

            def _iter_lines(self):
                yield "INF | https://crash-early.trycloudflare.com |\n"
                time.sleep(0.05)
                self._rc = 1

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                self._rc = 1
                return 1

            def terminate(self) -> None:
                self._rc = 0

            def kill(self) -> None:
                self._rc = -9

        t2 = time.monotonic()
        with (
            mock.patch.object(net_host, "_TUNNEL_REGISTER_MAX_WAIT_SEC", 3.0),
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=_CrashBeforeRegProc()),
        ):
            host_crash = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host_crash)
            info_crash = host_crash.start(timeout=5.0)
        elapsed_crash = time.monotonic() - t2

        self.assertFalse(info_crash["tunnel_active"])
        self.assertTrue(info_crash["room_code"].startswith("MBL-"))
        self.assertLess(elapsed_crash, 1.0)

    def test_host_tunnel_registers_and_detects_unexpected_exit(self) -> None:
        release_exit = threading.Event()

        class _FakeStderr:
            def __init__(self) -> None:
                self._lines = iter(
                    [
                        "INF | https://sunny-otter.trycloudflare.com |\n",
                        "INF Registered tunnel connection connIndex=0\n",
                    ]
                )

            def __iter__(self):
                return self

            def __next__(self) -> str:
                try:
                    return next(self._lines)
                except StopIteration:
                    release_exit.wait(timeout=5.0)
                    raise

            def close(self) -> None:
                release_exit.set()

        class _FakeProc:
            def __init__(self) -> None:
                self.stderr = _FakeStderr()
                self._rc: int | None = None

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                release_exit.wait(timeout=timeout)
                if self._rc is None:
                    self._rc = 1
                return self._rc

            def terminate(self) -> None:
                self._rc = 0
                release_exit.set()

            def kill(self) -> None:
                self._rc = -9
                release_exit.set()

        fake_proc = _FakeProc()

        with (
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=fake_proc),
            mock.patch("net_client.query_host_doh", side_effect=AssertionError("Host must not poll DoH")),
        ):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

        self.assertTrue(info["tunnel_active"])
        self.assertTrue(info["room_code"].startswith("MB1-sunny-otter-"))

        cli = net_client.GameClient()
        self._clients.append(cli)
        cli.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        wait_for_event(cli, "LOBBY_STATE", predicate=lambda e: e.get("tunnel_active") is True)

        # Simulate cloudflared crashing mid-session (e.g., after a 5-10 min match)
        fake_proc._rc = 1
        release_exit.set()

        lobby_after: dict[str, Any] | None = None
        err_after: dict[str, Any] | None = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (lobby_after is None or err_after is None):
            for evt in cli.poll_events():
                if evt.get("type") == "LOBBY_STATE" and evt.get("tunnel_active") is False:
                    lobby_after = evt
                elif evt.get("type") == "ERROR" and evt.get("error", {}).get("code") == "TUNNEL_CLOSED":
                    err_after = evt
            if lobby_after is None or err_after is None:
                time.sleep(0.01)

        self.assertIsNotNone(lobby_after)
        self.assertIsNotNone(err_after)
        assert lobby_after is not None and err_after is not None
        self.assertFalse(host.tunnel_active)
        self.assertEqual(host.room_code, host.local_room_code)
        self.assertEqual(lobby_after["room_code"], host.local_room_code)
        self.assertIn("tunnel closed", err_after["error"]["message"].lower())

    def test_host_mid_game_tunnel_exit_delivers_pending_notice_on_return_lobby(self) -> None:
        release_exit = threading.Event()

        class _FakeStderr:
            def __init__(self) -> None:
                self._lines = iter(
                    [
                        "INF | https://midgame-drop.trycloudflare.com |\n",
                        "INF Registered tunnel connection connIndex=0\n",
                    ]
                )

            def __iter__(self):
                return self

            def __next__(self) -> str:
                try:
                    return next(self._lines)
                except StopIteration:
                    release_exit.wait(timeout=5.0)
                    raise

            def close(self) -> None:
                release_exit.set()

        class _FakeProc:
            def __init__(self) -> None:
                self.stderr = _FakeStderr()
                self._rc: int | None = None

            def poll(self) -> int | None:
                return self._rc

            def wait(self, timeout: float | None = None) -> int:
                release_exit.wait(timeout=timeout)
                if self._rc is None:
                    self._rc = 1
                return self._rc

            def terminate(self) -> None:
                self._rc = 0
                release_exit.set()

            def kill(self) -> None:
                self._rc = -9
                release_exit.set()

        fake_proc = _FakeProc()
        with (
            mock.patch("net_host.find_cloudflared_exe", return_value="fake-cloudflared.exe"),
            mock.patch("net_host.subprocess.Popen", return_value=fake_proc),
        ):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

        c_host = net_client.GameClient()
        c_guest = net_client.GameClient()
        self._clients.extend([c_host, c_guest])
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c_guest.connect(info["local_ws_url"], "Bob", token=info["token"])
        wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 2)

        c_host.send_start_game()
        wait_for_event(c_host, "GAME_START")
        self.assertEqual(host.state, "IN_GAME")
        c_host.poll_events()

        # Crash cloudflared mid-match -> tunnel flips inactive & pending notice is queued until return to LOBBY
        fake_proc._rc = 1
        release_exit.set()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (host.tunnel_active or not host._tunnel_lost_notice_pending):
            time.sleep(0.01)

        self.assertFalse(host.tunnel_active)
        self.assertEqual(host.room_code, host.local_room_code)
        self.assertTrue(host._tunnel_lost_notice_pending)

        # Returning to lobby (via ABORT_GAME or RETURN_LOBBY) delivers updated LOBBY_STATE + TUNNEL_CLOSED toast once
        c_host.poll_events()
        c_host.send_abort_game()

        lobby_after: dict[str, Any] | None = None
        err_after: dict[str, Any] | None = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (lobby_after is None or err_after is None):
            for evt in c_host.poll_events():
                if evt.get("type") == "LOBBY_STATE" and evt.get("tunnel_active") is False:
                    lobby_after = evt
                elif evt.get("type") == "ERROR" and evt.get("error", {}).get("code") == "TUNNEL_CLOSED":
                    err_after = evt
            if lobby_after is None or err_after is None:
                time.sleep(0.01)

        self.assertIsNotNone(lobby_after)
        self.assertIsNotNone(err_after)
        assert lobby_after is not None and err_after is not None
        self.assertEqual(lobby_after["room_code"], host.local_room_code)
        self.assertFalse(host._tunnel_lost_notice_pending)

        # Subsequent RETURN_LOBBY does not re-send duplicate TUNNEL_CLOSED notice
        c_host.send_return_lobby()
        wait_for_event(c_host, "LOBBY_STATE")
        time.sleep(0.05)
        self.assertFalse(
            any(e.get("type") == "ERROR" and e.get("error", {}).get("code") == "TUNNEL_CLOSED" for e in c_host.poll_events())
        )


if __name__ == "__main__":
    unittest.main()
