from __future__ import annotations

import asyncio
import http
import importlib.util
import json
import os
import socket
import ssl
import threading
import time
import unittest
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

from websockets.asyncio.client import connect as ws_connect
from websockets.asyncio.server import ServerConnection, serve as ws_serve
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.http11 import Request, Response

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
        self.assertFalse(hasattr(net_host, "find_cloudflared_exe"))
        # Bind and immediately close an ephemeral port so the relay URL is guaranteed unreachable.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
            probe_sock.bind(("127.0.0.1", 0))
            dead_port = probe_sock.getsockname()[1]
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": f"ws://127.0.0.1:{dead_port}"}):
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
            self.assertIn("lobby", over)
            self.assertEqual(over["lobby"]["type"], "LOBBY_STATE")
            self.assertEqual(len(over["lobby"]["players"]), 3)
            self.assertEqual(over["lobby"]["room_code"], info["room_code"])

        # Late join during POST_GAME Leaderboard must be rejected (Quality Finding 2)
        late_post = self._make_client()
        with self.assertRaises(protocol.ProtocolError) as ctx:
            late_post.connect(info["room_code"], "PostJoiner", timeout=3.0)
        self.assertEqual(ctx.exception.code, "GAME_IN_PROGRESS")

        c1.send_return_lobby()
        for cli in (c1, c2, c3):
            lobby = wait_for_event(cli, "LOBBY_STATE")
            self.assertEqual(len(lobby["players"]), 3)
            self.assertTrue(lobby.get("post_game_ready"))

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

        # Grant coins on host match and verify USE_MEDKIT (100Y + 1R) & BUY_ALLY_UNIT (200Y -> 6 Allies) round-trips
        p1_obj = host.match._players_by_id["p1"]
        p1_obj.yellow_coins = 300.0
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

    def test_host_coalesces_aim_and_move_bursts_to_30hz_without_dropping_events(self) -> None:
        host = self._make_host("Alice", use_tunnel=False, dev_mode=False, match_factory=None)
        info = host.start()
        c_host = self._make_client()
        c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])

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

        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.05):
            c_host.send_start_game()
            wait_for_event(c_host, "GAME_START", timeout=4.0)

        time.sleep(0.10)
        # Clear walls around player so a 4-move burst is guaranteed walkable
        host.match.walls = [[0] * host.match.width for _ in range(host.match.height)]
        host.match._rebuild_neighbors()
        p1 = host.match._players_by_id["p1"]
        p1.x, p1.y = 10, 10
        p1.move_tokens = 6.0
        c_host.poll_events()

        # 1. Rapid AIM burst (16 direction flips): must NOT emit 16 immediate STATE_UPDATEs,
        #    and final aim_dir ("UP") arrives cleanly on the next coalesced flush/heartbeat.
        dirs = ("UP", "RIGHT", "DOWN", "LEFT")
        for i in range(16):
            c_host.send_aim(dirs[i % 4])
        c_host.send_aim("UP")
        time.sleep(0.18)
        aim_updates = [e for e in c_host.poll_events() if e.get("type") == "STATE_UPDATE"]
        self.assertGreaterEqual(len(aim_updates), 1)
        self.assertLessEqual(len(aim_updates), 4, f"AIM burst should not flood STATE_UPDATEs: got {len(aim_updates)}")
        self.assertEqual(aim_updates[-1]["players"][0]["aim_dir"], "UP")

        # 2. Rapid burst of 4 MOVEs + 1 SHOOT within a single coalescing window:
        #    coalesces to <= 30 Hz (<= 3 STATE_UPDATEs in 90ms) while preserving final position AND LASER_FIRED!
        c_host.poll_events()
        for _ in range(4):
            c_host.send_move("RIGHT")
        c_host.send_shoot("DOWN")
        time.sleep(0.09)
        burst_updates = [e for e in c_host.poll_events() if e.get("type") == "STATE_UPDATE"]
        self.assertGreaterEqual(len(burst_updates), 1)
        self.assertLessEqual(len(burst_updates), 4, f"MOVE+SHOOT burst exceeded 30 Hz cap: got {len(burst_updates)}")
        self.assertEqual(burst_updates[-1]["players"][0]["x"], 14)
        all_events = [ev for upd in burst_updates for ev in upd.get("events", [])]
        self.assertTrue(
            any(ev.get("kind") == "LASER_FIRED" for ev in all_events),
            f"Coalesced flush dropped LASER_FIRED event: {all_events}",
        )

    def test_relay_outbox_bounded_drops_stale_state_updates_and_preserves_critical_frames(self) -> None:
        host = net_host.GameHostServer("Alice", use_tunnel=False)
        outbox: asyncio.Queue[tuple[str, bool] | None] = asyncio.Queue(maxsize=net_host._RELAY_OUTBOX_MAXSIZE)
        host._relay_outbox = outbox
        host._relay_ws = object()  # type: ignore[assignment]

        # 1. Enqueue more than maxsize droppable STATE_UPDATE broadcasts -> bounded at maxsize (256), keeping the newest frames!
        total_enq = net_host._RELAY_OUTBOX_MAXSIZE + 28
        for seq in range(total_enq):
            host._enqueue_relay_envelope(
                {"relay": "broadcast", "cids": ["c1"], "data": json.dumps({"type": "STATE_UPDATE", "seq": seq})},
                droppable=True,
            )
        self.assertEqual(outbox.qsize(), net_host._RELAY_OUTBOX_MAXSIZE)

        # 2. Enqueue critical non-droppable frames (send WELCOME, kick, GAME_OVER broadcast) onto the full queue:
        #    they MUST evict stale STATE_UPDATEs instead of being dropped!
        host._enqueue_relay_envelope(
            {"relay": "send", "cid": "c1", "data": json.dumps({"type": "WELCOME"})},
            droppable=False,
        )
        host._enqueue_relay_envelope(
            {"relay": "kick", "cid": "c2", "code": 4000, "reason": "Rate limited"},
            droppable=False,
        )
        host._enqueue_relay_envelope(
            {"relay": "broadcast", "cids": ["c1"], "data": json.dumps({"type": "GAME_OVER"})},
            droppable=False,
        )
        self.assertEqual(outbox.qsize(), net_host._RELAY_OUTBOX_MAXSIZE)

        drained: list[dict[str, Any]] = []
        while not outbox.empty():
            entry = outbox.get_nowait()
            assert entry is not None
            drained.append(json.loads(entry[0]))

        self.assertTrue(any(env.get("relay") == "send" and "WELCOME" in env.get("data", "") for env in drained))
        self.assertTrue(any(env.get("relay") == "kick" and env.get("cid") == "c2" for env in drained))
        self.assertTrue(any(env.get("relay") == "broadcast" and "GAME_OVER" in env.get("data", "") for env in drained))
        seqs = [json.loads(env["data"])["seq"] for env in drained if env.get("relay") == "broadcast" and "STATE_UPDATE" in env.get("data", "")]
        self.assertEqual(seqs[-1], total_enq - 1)
        self.assertGreaterEqual(seqs[0], 31)

        # 3. When queue is completely full of non-droppable critical frames, a droppable STATE_UPDATE is skipped
        for i in range(net_host._RELAY_OUTBOX_MAXSIZE):
            host._enqueue_relay_envelope({"relay": "send", "cid": f"k{i}", "data": "{}"}, droppable=False)
        self.assertEqual(outbox.qsize(), net_host._RELAY_OUTBOX_MAXSIZE)
        host._enqueue_relay_envelope({"relay": "broadcast", "cids": ["c1"], "data": '{"type":"STATE_UPDATE"}'}, droppable=True)
        self.assertEqual(outbox.qsize(), net_host._RELAY_OUTBOX_MAXSIZE)
        all_critical = []
        while not outbox.empty():
            entry = outbox.get_nowait()
            assert entry is not None
            all_critical.append(json.loads(entry[0]))
        self.assertTrue(all(env.get("relay") == "send" for env in all_critical))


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

class _MockRelayServer:
    """In-process asyncio Mock Relay WebSocket Server speaking the exact Cloudflare Worker Relay protocol."""

    def __init__(self, max_guests: int = 12) -> None:
        self.max_guests = max_guests
        self.force_guest_status: int | None = None
        self.reject_host: bool = False
        self.port: int = 0
        self.base_url: str = ""
        self.host_envelopes: list[dict[str, Any]] = []

        self._rooms_host: dict[str, ServerConnection] = {}
        self._rooms_guests: dict[str, dict[str, ServerConnection]] = {}
        self._cid_seq: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        ready = threading.Event()
        err_box: list[BaseException] = []
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(ready, err_box),
            name="MockRelayServerLoop",
            daemon=True,
        )
        self._thread.start()
        if not ready.wait(timeout=5.0):
            raise RuntimeError("Timed out starting MockRelayServer")
        if err_box:
            raise RuntimeError(f"MockRelayServer failed to start: {err_box[0]}") from err_box[0]
        self.base_url = f"ws://127.0.0.1:{self.port}"
        return self.base_url

    def stop(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running() and self._stop_event is not None:
            try:
                loop.call_soon_threadsafe(self._stop_event.set)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def drop_host(self, room_id: str) -> None:
        """Forcefully close the host's relay WebSocket to simulate an unexpected relay disconnect."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return

        async def _close_host() -> None:
            ws = self._rooms_host.get(room_id)
            if ws is not None:
                await ws.close(1011, "Simulated relay drop")

        fut = asyncio.run_coroutine_threadsafe(_close_host(), loop)
        fut.result(timeout=3.0)

    def _run_loop(self, ready: threading.Event, err_box: list[BaseException]) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve(ready, err_box))
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        parsed = urlparse(request.path)
        if not parsed.path.startswith("/room/"):
            return connection.respond(http.HTTPStatus.NOT_FOUND, "Not Found\n")
        room_id = parsed.path[len("/room/"):]
        qs = parse_qs(parsed.query)
        role = (qs.get("role") or [""])[0]

        if role == "host":
            if self.reject_host:
                return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "Relay unavailable\n")
            secret = request.headers.get("X-Host-Secret") or ""
            if len(secret) < 16 or len(secret) > 128:
                return connection.respond(http.HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
            if room_id in self._rooms_host:
                return connection.respond(http.HTTPStatus.CONFLICT, "Host already connected\n")
            return None

        if self.force_guest_status is not None:
            return connection.respond(http.HTTPStatus(self.force_guest_status), "Forced status\n")
        if room_id not in self._rooms_host:
            return connection.respond(http.HTTPStatus.NOT_FOUND, "Room not found or host offline\n")
        guests = self._rooms_guests.get(room_id, {})
        if len(guests) >= self.max_guests:
            return connection.respond(http.HTTPStatus.TOO_MANY_REQUESTS, "Room relay is full\n")
        return None

    async def _serve(self, ready: threading.Event, err_box: list[BaseException]) -> None:
        self._stop_event = asyncio.Event()
        try:
            async with ws_serve(
                self._handle_ws,
                "127.0.0.1",
                0,
                max_size=1_048_576,
                process_request=self._process_request,
            ) as server:
                self.port = int(server.sockets[0].getsockname()[1])
                ready.set()
                await self._stop_event.wait()
                # Close all active sockets on stop
                all_ws = list(self._rooms_host.values())
                for gmap in self._rooms_guests.values():
                    all_ws.extend(gmap.values())
                if all_ws:
                    await asyncio.gather(*(w.close() for w in all_ws), return_exceptions=True)
        except BaseException as exc:
            if not ready.is_set():
                err_box.append(exc)
                ready.set()

    async def _handle_ws(self, ws: ServerConnection) -> None:
        req = ws.request
        parsed = urlparse(req.path if req is not None else "/")
        room_id = parsed.path[len("/room/"):]
        qs = parse_qs(parsed.query)
        role = (qs.get("role") or [""])[0]

        if role == "host":
            await self._handle_host_ws(ws, room_id)
        else:
            await self._handle_guest_ws(ws, room_id)

    async def _handle_host_ws(self, ws: ServerConnection, room_id: str) -> None:
        self._rooms_host[room_id] = ws
        self._rooms_guests.setdefault(room_id, {})
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                msg = json.loads(raw)
                self.host_envelopes.append(msg)
                kind = msg.get("relay")
                guests = self._rooms_guests.get(room_id, {})
                if kind == "send":
                    gws = guests.get(msg.get("cid", ""))
                    if gws is not None:
                        try:
                            await gws.send(msg["data"])
                        except (ConnectionClosed, OSError):
                            pass
                elif kind == "broadcast":
                    data = msg["data"]
                    cids = msg.get("cids")
                    if isinstance(cids, list):
                        targets = [guests[cid] for cid in cids if isinstance(cid, str) and cid in guests]
                    else:
                        targets = list(guests.values())
                    for gws in targets:
                        try:
                            await gws.send(data)
                        except (ConnectionClosed, OSError):
                            pass
                elif kind == "kick":
                    gws = guests.get(msg.get("cid", ""))
                    if gws is not None:
                        try:
                            await gws.close(int(msg.get("code", 4000)), str(msg.get("reason", "")))
                        except Exception:
                            pass
                elif kind == "ping":
                    await ws.send(json.dumps({"relay": "pong"}))
        except (ConnectionClosed, OSError):
            pass
        finally:
            if self._rooms_host.get(room_id) is ws:
                self._rooms_host.pop(room_id, None)
            guests = self._rooms_guests.pop(room_id, {})
            for gws in list(guests.values()):
                try:
                    await gws.close(1001, "Host closed room")
                except Exception:
                    pass

    async def _handle_guest_ws(self, ws: ServerConnection, room_id: str) -> None:
        self._cid_seq += 1
        cid = f"c{self._cid_seq:07d}"
        guests = self._rooms_guests.setdefault(room_id, {})
        guests[cid] = ws
        host_ws = self._rooms_host.get(room_id)
        if host_ws is not None:
            try:
                await host_ws.send(json.dumps({"relay": "peer_open", "cid": cid}))
            except (ConnectionClosed, OSError):
                pass
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                host_ws = self._rooms_host.get(room_id)
                if host_ws is None:
                    break
                try:
                    await host_ws.send(json.dumps({"relay": "peer_msg", "cid": cid, "data": raw}))
                except (ConnectionClosed, OSError):
                    break
        except (ConnectionClosed, OSError):
            pass
        finally:
            guests.pop(cid, None)
            host_ws = self._rooms_host.get(room_id)
            if host_ws is not None:
                try:
                    await host_ws.send(json.dumps({"relay": "peer_close", "cid": cid}))
                except (ConnectionClosed, OSError):
                    pass


class RelayBridgeIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._hosts: list[net_host.GameHostServer] = []
        self._clients: list[net_client.GameClient] = []
        self._relays: list[_MockRelayServer] = []

    def tearDown(self) -> None:
        for cli in reversed(self._clients):
            cli.close()
        for host in reversed(self._hosts):
            host.stop()
        for relay in reversed(self._relays):
            relay.stop()

    def _start_relay(self, max_guests: int = 12) -> _MockRelayServer:
        relay = _MockRelayServer(max_guests=max_guests)
        relay.start()
        self._relays.append(relay)
        return relay

    def test_relay_end_to_end_host_and_guests_broadcast_move_and_disconnect(self) -> None:
        relay = self._start_relay()
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            self.assertTrue(info["tunnel_active"])
            self.assertTrue(info["room_code"].startswith("MB2-"))
            self.assertEqual(info["token"], host.relay_room_id)
            self.assertEqual(info["ws_url"], f"{relay.base_url}/room/{host.relay_room_id}")

            # Host's own desktop window connects locally at 0 ms latency
            c_host = net_client.GameClient()
            self._clients.append(c_host)
            w_host = c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            self.assertTrue(w_host["is_host"])
            self.assertEqual(w_host["room_code"], info["room_code"])
            self.assertTrue(w_host["local_room_code"].startswith("MBL-"))

            # Two remote guests join via MB2-XXXXXX room code
            c_g1 = net_client.GameClient()
            c_g2 = net_client.GameClient()
            self._clients.extend([c_g1, c_g2])
            w_g1 = c_g1.connect(info["room_code"], "Bob", timeout=4.0)
            w_g2 = c_g2.connect(info["room_code"], "Cara", timeout=4.0)

            self.assertFalse(w_g1["is_host"])
            self.assertFalse(w_g2["is_host"])
            self.assertEqual(w_g1.get("local_room_code", ""), "")
            self.assertEqual(w_g2.get("local_room_code", ""), "")

            lobby_h = wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 3)
            lobby_g1 = wait_for_event(c_g1, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 3)
            self.assertTrue(lobby_h["tunnel_active"])
            self.assertEqual(len(lobby_g1["players"]), 3)

            # Verify broadcast fan-out optimization: relay received broadcast envelopes (not N unicast sends for LOBBY_STATE)
            bcast_envelopes = [env for env in relay.host_envelopes if env.get("relay") == "broadcast"]
            self.assertGreaterEqual(len(bcast_envelopes), 1)

            # Start game + move + broadcast across local host and relay guests
            relay.host_envelopes.clear()
            c_host.send_start_game()
            for cli in (c_host, c_g1, c_g2):
                gs = wait_for_event(cli, "GAME_START", timeout=4.0)
                self.assertEqual(len(gs["state"]["players"]), 3)

            game_start_bcasts = [
                env
                for env in relay.host_envelopes
                if env.get("relay") == "broadcast" and json.loads(env["data"]).get("type") == "GAME_START"
            ]
            game_start_sends = [
                env
                for env in relay.host_envelopes
                if env.get("relay") == "send" and json.loads(env["data"]).get("type") == "GAME_START"
            ]
            self.assertEqual(len(game_start_bcasts), 1)
            self.assertEqual(len(game_start_sends), 0)

            c_g1.send_move("RIGHT")
            upd = wait_for_event(
                c_host,
                "STATE_UPDATE",
                predicate=lambda e: any(p["player_id"] == w_g1["player_id"] and p["x"] == 1 for p in e.get("players", [])),
            )
            self.assertEqual(next(p for p in upd["players"] if p["player_id"] == w_g1["player_id"])["x"], 1)

            # Guest disconnects -> peer_close removes player cleanly
            c_g2.close()
            upd_after_drop = wait_for_event(
                c_host,
                "STATE_UPDATE",
                predicate=lambda e: len(e.get("players", [])) == 2,
                timeout=3.0,
            )
            remaining_ids = {p["player_id"] for p in upd_after_drop["players"]}
            self.assertNotIn(w_g2["player_id"], remaining_ids)

    def test_relay_guest_cannot_spoof_is_host_even_with_host_secret(self) -> None:
        relay = self._start_relay()
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            # Relay guest connects BEFORE real host and even supplies the exact host_secret -> MUST NOT get is_host=True
            spoof_guest = net_client.GameClient()
            self._clients.append(spoof_guest)
            w_spoof = spoof_guest.connect(
                info["room_code"],
                "Alice",
                host_secret=info["host_secret"],
                timeout=4.0,
            )
            self.assertFalse(w_spoof["is_host"])
            self.assertEqual(w_spoof.get("local_room_code", ""), "")

            spoof_guest.send_start_game()
            err = wait_for_event(spoof_guest, "ERROR", timeout=3.0)
            self.assertEqual(err["error"]["code"], "FORBIDDEN")

            # Real host connects on 127.0.0.1 with host_secret -> gets is_host=True
            c_host = net_client.GameClient()
            self._clients.append(c_host)
            w_host = c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            self.assertTrue(w_host["is_host"])

    def test_relay_broadcast_targets_only_authenticated_cids(self) -> None:
        """Regression test: unauthenticated relay guests must never receive broadcasts before WELCOME."""
        relay = self._start_relay()
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            c_host = net_client.GameClient()
            c_g1 = net_client.GameClient()
            self._clients.extend([c_host, c_g1])
            c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            c_g1.connect(info["room_code"], "Bob", timeout=4.0)
            wait_for_event(c_g1, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 2)

            async def connect_unauth_during_broadcast() -> dict[str, Any]:
                async with ws_connect(info["ws_url"], proxy=None) as unauth_ws:
                    # Wait briefly so peer_open reaches host while unauth_ws has NOT sent JOIN yet
                    await asyncio.sleep(0.08)
                    relay.host_envelopes.clear()

                    # Trigger a LOBBY_STATE broadcast while unauth_ws is unauthenticated
                    c_host.send_update_settings(
                        {
                            "gamemode": protocol.MODE_TILES,
                            "grid_size": 30,
                            "density_mode": protocol.DENSITY_SPARSE,
                            "duration_sec": 120,
                        }
                    )
                    await asyncio.to_thread(
                        wait_for_event,
                        c_g1,
                        "LOBBY_STATE",
                        3.0,
                        lambda e: e["settings"]["grid_size"] == 30,
                    )

                    # Verify the broadcast envelope explicitly listed only the 1 authenticated relay cid
                    bcasts = [
                        env
                        for env in relay.host_envelopes
                        if env.get("relay") == "broadcast"
                        and json.loads(env["data"]).get("type") == "LOBBY_STATE"
                        and json.loads(env["data"])["settings"]["grid_size"] == 30
                    ]
                    self.assertEqual(len(bcasts), 1)
                    self.assertIsInstance(bcasts[0].get("cids"), list)
                    self.assertEqual(len(bcasts[0]["cids"]), 1)

                    # Now send JOIN on unauth_ws; its very first frame MUST be WELCOME (not LOBBY_STATE)
                    await unauth_ws.send(
                        protocol.encode_packet({"type": "JOIN", "username": "Cara", "token": info["token"]})
                    )
                    first_raw = await asyncio.wait_for(unauth_ws.recv(), timeout=3.0)
                    return protocol.parse_packet(first_raw, protocol.ALLOWED_SERVER_TYPES)

            first_pkt = asyncio.run(connect_unauth_during_broadcast())
            self.assertEqual(first_pkt["type"], "WELCOME")
            self.assertFalse(first_pkt["is_host"])

    def test_relay_unexpected_drop_in_lobby_notifies_host_and_cleans_up_peers(self) -> None:
        relay = self._start_relay()
        with (
            mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}),
            mock.patch.object(net_host, "_RELAY_RECONNECT_BACKOFFS_SEC", (0.05, 0.05)),
        ):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            c_host = net_client.GameClient()
            c_guest = net_client.GameClient()
            self._clients.extend([c_host, c_guest])
            c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            c_guest.connect(info["room_code"], "Bob", timeout=4.0)
            wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 2 and e.get("tunnel_active") is True)

            # Simulate permanent relay loss: reject host reconnect and drop host WS
            relay.reject_host = True
            relay.drop_host(host.relay_room_id)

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
            self.assertFalse(host.tunnel_active)
            self.assertEqual(host.room_code, host.local_room_code)
            self.assertEqual(lobby_after["room_code"], host.local_room_code)
            self.assertEqual(len(lobby_after["players"]), 1)
            self.assertIn("relay", err_after["error"]["message"].lower())

    def test_relay_mid_game_drop_queues_tunnel_closed_for_return_lobby(self) -> None:
        relay = self._start_relay()
        with (
            mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}),
            mock.patch.object(net_host, "_RELAY_RECONNECT_BACKOFFS_SEC", (0.05, 0.05)),
        ):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            c_host = net_client.GameClient()
            c_local_guest = net_client.GameClient()
            c_relay_guest = net_client.GameClient()
            self._clients.extend([c_host, c_local_guest, c_relay_guest])
            c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            c_local_guest.connect(info["local_ws_url"], "Bob", token=info["token"])
            c_relay_guest.connect(info["room_code"], "Cara", timeout=4.0)
            wait_for_event(c_host, "LOBBY_STATE", predicate=lambda e: len(e["players"]) == 3)

            c_host.send_start_game()
            wait_for_event(c_host, "GAME_START")
            self.assertEqual(host.state, "IN_GAME")
            c_host.poll_events()

            # Simulate permanent relay loss mid-match -> reconnect exhausts, tunnel_active flips False, notice deferred until RETURN_LOBBY
            relay.reject_host = True
            relay.drop_host(host.relay_room_id)

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and (host.tunnel_active or not host._tunnel_lost_notice_pending):
                time.sleep(0.01)

            self.assertFalse(host.tunnel_active)
            self.assertEqual(host.room_code, host.local_room_code)
            self.assertTrue(host._tunnel_lost_notice_pending)

            # Returning to lobby delivers updated LOBBY_STATE + TUNNEL_CLOSED notice once
            c_host.poll_events()
            c_host.send_return_lobby()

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

    def test_client_relay_http_error_mapping_404_429_403(self) -> None:
        relay = self._start_relay(max_guests=1)
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}):
            # 404: Room not found / host offline
            c_404 = net_client.GameClient()
            self._clients.append(c_404)
            with self.assertRaises(protocol.ProtocolError) as ctx_404:
                c_404.connect("MB2-234567", "Bob", timeout=3.0)
            self.assertEqual(ctx_404.exception.code, "ROOM_NOT_FOUND")
            self.assertIn("not found", ctx_404.exception.message.lower())

            # Start host and fill the 1-guest mock relay to trigger HTTP 429
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=5.0)

            c_ok = net_client.GameClient()
            self._clients.append(c_ok)
            c_ok.connect(info["room_code"], "Bob", timeout=3.0)

            c_429 = net_client.GameClient()
            self._clients.append(c_429)
            with self.assertRaises(protocol.ProtocolError) as ctx_429:
                c_429.connect(info["room_code"], "Cara", timeout=3.0)
            self.assertEqual(ctx_429.exception.code, "ROOM_FULL")
            self.assertIn("full", ctx_429.exception.message.lower())

            # 403: Origin rejected by relay
            relay.force_guest_status = 403
            c_403 = net_client.GameClient()
            self._clients.append(c_403)
            with self.assertRaises(protocol.ProtocolError) as ctx_403:
                c_403.connect(info["room_code"], "Dan", timeout=3.0)
            self.assertEqual(ctx_403.exception.code, "ORIGIN_REJECTED")
            self.assertIn("rejected", ctx_403.exception.message.lower())

    def test_host_relay_unreachable_fails_open_to_local_mbl(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
            probe_sock.bind(("127.0.0.1", 0))
            dead_port = probe_sock.getsockname()[1]
        with mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": f"ws://127.0.0.1:{dead_port}"}):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=FakeMatch)
            self._hosts.append(host)
            info = host.start(timeout=2.0)

        self.assertFalse(info["tunnel_active"])
        self.assertTrue(info["room_code"].startswith("MBL-"))
        self.assertEqual(info["room_code"], info["local_room_code"])


if __name__ == "__main__":
    unittest.main()
