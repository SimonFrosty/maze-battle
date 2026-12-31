from __future__ import annotations

import asyncio
import json
import os
import random
import time
import unittest
from typing import Any
from unittest import mock

import ground_defense_engine
import maze_engine
import net_client
import net_host
import protocol
from tests.test_networking import _MockRelayServer, wait_for_event


def _step_tile(walls: list[list[int]], x: int, y: int, direction: str) -> tuple[int, int]:
    """Deterministic client-side wall-aware step matching MazeMatch / GroundDefenseMatch."""
    n = len(walls)
    dx, dy = protocol.DIRECTIONS[direction]
    nx, ny = x + dx, y + dy
    wall_bit = protocol.DIR_WALL_BITS[direction]
    if 0 <= nx < n and 0 <= ny < n and (walls[y][x] & wall_bit) == 0:
        return nx, ny
    return x, y


class NetLatencyAndConstraintBudgetTests(unittest.TestCase):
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

    def test_last_move_seq_advances_on_valid_wall_countdown_and_cooldown_moves_maze_engine(self) -> None:
        settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        match = maze_engine.MazeMatch(settings, players, seed=42, countdown_sec=3.0)
        p1 = match._players_by_id["p1"]
        self.assertEqual(p1.last_move_seq, 0)

        # Countdown-blocked move still advances last_move_seq
        match.apply_move("p1", "RIGHT", now=match.start_time + 0.5, seq=1)
        self.assertEqual(p1.last_move_seq, 1)

        t_play = match.play_start_time + 0.1
        # Wall-blocked move still advances last_move_seq
        sx, sy = p1.x, p1.y
        orig_wall = match.walls[sy][sx]
        match.walls[sy][sx] |= protocol.WALL_UP
        match.apply_move("p1", "UP", now=t_play, seq=2)
        self.assertEqual((p1.x, p1.y), (sx, sy))
        self.assertEqual(p1.last_move_seq, 2)
        match.walls[sy][sx] = orig_wall

        # Find an open direction from (sx, sy) and execute a valid move
        open_dir = next(
            d
            for d, bit in protocol.DIR_WALL_BITS.items()
            if not (match.walls[sy][sx] & bit)
            and 0 <= sx + protocol.DIRECTIONS[d][0] < match.width
            and 0 <= sy + protocol.DIRECTIONS[d][1] < match.height
        )
        match.apply_move("p1", open_dir, now=t_play + 0.05, enforce_cooldown=True, seq=3)
        self.assertEqual(p1.last_move_seq, 3)

        # Cooldown-blocked burst (exhaust 6 tokens) still advances last_move_seq
        p1.move_tokens = 0.0
        match.apply_move("p1", open_dir, now=t_play + 0.05, enforce_cooldown=True, seq=4)
        self.assertEqual(p1.last_move_seq, 4)

        # Out-of-order smaller seq never regresses last_move_seq
        match.apply_move("p1", open_dir, now=t_play + 0.05, seq=2)
        self.assertEqual(p1.last_move_seq, 4)

        state = match.get_state_payload()
        p1_dict = next(p for p in state["players"] if p["player_id"] == "p1")
        self.assertEqual(p1_dict["last_move_seq"], 4)

    def test_last_move_seq_advances_on_valid_and_blocked_moves_ground_defense(self) -> None:
        settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        players = [{"player_id": "p1", "username": "Alice", "slot": 0}]
        match = ground_defense_engine.GroundDefenseMatch(settings, players, seed=99, countdown_sec=2.0)
        p1 = match._players_by_id["p1"]
        self.assertEqual(p1.last_move_seq, 0)

        # Countdown-blocked move advances last_move_seq
        match.apply_move("p1", "RIGHT", now=match.start_time + 0.2, seq=1)
        self.assertEqual(p1.last_move_seq, 1)

        t_play = match.play_start_time + 0.1
        # Valid move inside cleared 3x3 POI room
        match.apply_move("p1", "RIGHT", now=t_play, enforce_cooldown=True, seq=2)
        self.assertEqual(p1.last_move_seq, 2)

        # Force wall-blocked move
        match.walls[p1.y][p1.x] |= protocol.WALL_UP
        before = (p1.x, p1.y)
        match.apply_move("p1", "UP", now=t_play + 0.05, enforce_cooldown=True, seq=3)
        self.assertEqual((p1.x, p1.y), before)
        self.assertEqual(p1.last_move_seq, 3)

        # Cooldown-blocked move advances last_move_seq
        p1.move_tokens = 0.0
        match.apply_move("p1", "LEFT", now=t_play + 0.05, enforce_cooldown=True, seq=4)
        self.assertEqual(p1.last_move_seq, 4)

        state = match.get_state_payload()
        self.assertEqual(state["players"][0]["last_move_seq"], 4)

    def test_ping_pong_updates_rtt_ms_and_transport_mode(self) -> None:
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        self._hosts.append(host)
        info = host.start(timeout=3.0)

        cli = net_client.GameClient()
        self._clients.append(cli)
        welcome = cli.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        self.assertIn("webrtc", welcome)
        self.assertEqual(cli.transport_mode, "LOCAL")

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and cli.rtt_ms is None:
            time.sleep(0.01)

        self.assertIsNotNone(cli.rtt_ms)
        assert cli.rtt_ms is not None
        self.assertGreaterEqual(cli.rtt_ms, 0.0)
        self.assertLess(cli.rtt_ms, 500.0)

    def test_host_state_update_broadcast_rate_coalesced_le_30hz(self) -> None:
        """CONSTRAINTS.md: Host STATE_UPDATE coalesced <= 30 Hz (>= 33ms interval)."""
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        self._hosts.append(host)
        info = host.start(timeout=3.0)

        c1 = net_client.GameClient()
        c2 = net_client.GameClient()
        self._clients.extend([c1, c2])
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")

        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.0):
            c1.send_start_game()
            wait_for_event(c1, "GAME_START", timeout=3.0)
            wait_for_event(c2, "GAME_START", timeout=3.0)

        emit_timestamps: list[float] = []
        orig_broadcast_json = host._broadcast_json

        def spy_broadcast(payload: dict[str, Any]) -> None:
            if payload.get("type") == "STATE_UPDATE":
                emit_timestamps.append(time.monotonic())
            orig_broadcast_json(payload)

        with mock.patch.object(host, "_broadcast_json", side_effect=spy_broadcast):
            # Fire a dense burst of 30 MOVE packets over ~0.35s (~85 moves/sec)
            dirs = ("RIGHT", "LEFT", "DOWN", "UP")
            for seq in range(1, 31):
                c1.send_move(dirs[seq % 4], seq=seq)
                c2.send_move(dirs[(seq + 1) % 4], seq=seq)
                time.sleep(0.012)
            time.sleep(0.08)

        self.assertGreaterEqual(len(emit_timestamps), 3)
        # Every consecutive STATE_UPDATE interval must respect the 30 Hz coalescing cap (~33.3ms, allowing 3ms OS timer jitter)
        intervals_ms = [(b - a) * 1000.0 for a, b in zip(emit_timestamps, emit_timestamps[1:])]
        min_interval_ms = min(intervals_ms)
        self.assertGreaterEqual(
            min_interval_ms,
            30.0,
            f"STATE_UPDATE emitted faster than 30 Hz cap: min_interval={min_interval_ms:.1f}ms, intervals={intervals_ms}",
        )
        span_sec = emit_timestamps[-1] - emit_timestamps[0]
        if span_sec > 0.1:
            avg_hz = (len(emit_timestamps) - 1) / span_sec
            self.assertLessEqual(avg_hz, 31.0, f"Average STATE_UPDATE rate {avg_hz:.1f} Hz exceeded 30 Hz cap")

    def test_ground_defense_state_update_payload_budget_le_12kb(self) -> None:
        """CONSTRAINTS.md: Normal STATE_UPDATE JSON <= 12 KB (cached pulse deltas)."""
        settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 50,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_HARD,
                "gd_neutral_pois": 9,
            }
        )
        players = [
            {"player_id": f"p{i + 1}", "username": f"Player{i + 1}", "slot": i}
            for i in range(4)
        ]
        match = ground_defense_engine.GroundDefenseMatch(settings, players, seed=7, countdown_sec=0.0)
        # Prime initial payload so initial pulses are cached
        _ = match.get_initial_payload()

        # Advance 15 seconds of active gameplay (units, pulses, red coins, territory growth)
        t = match.play_start_time
        max_bytes = 0
        for step in range(150):
            t += 0.1
            events = match.tick(now=t)
            payload = match.get_state_payload(events)
            encoded = protocol.encode_packet(payload).encode("utf-8")
            max_bytes = max(max_bytes, len(encoded))

        self.assertLessEqual(
            max_bytes,
            12 * 1024,
            f"Ground Defense STATE_UPDATE exceeded 12 KB budget: {max_bytes} bytes",
        )

    def test_sequence_numbered_reconciliation_zero_snapbacks_under_180ms_rtt_and_jitter(self) -> None:
        """CONSTRAINTS.md: 0 snap-backs / desyncs under simulated 180 ms RTT + jitter + reversals + wall hits."""
        rng = random.Random(1337)
        settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        match = maze_engine.MazeMatch(settings, players, seed=1337, countdown_sec=0.0)
        walls = match.walls

        # Client local prediction state
        pred_x, pred_y = match._players_by_id["p1"].x, match._players_by_id["p1"].y
        pending: list[tuple[int, str]] = []
        next_seq = 1

        # Network queues: (deliver_at_ms, payload)
        to_server: list[tuple[float, int, str]] = []
        to_client: list[tuple[float, int, int, int]] = []  # (deliver_at, srv_x, srv_y, last_move_seq)

        snap_backs = 0
        sim_ms = 0.0
        base_t = match.play_start_time + 0.1
        dirs = ("UP", "DOWN", "LEFT", "RIGHT")
        last_dir = "RIGHT"
        opposite = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}

        # Simulate 60 client inputs spaced 85ms apart (~11.7 moves/sec, well within 15/sec token bucket)
        # including intentional reversals and wall hits, under 180ms +/- 40ms RTT.
        for step in range(60):
            sim_ms = step * 85.0

            # Deliver any server->client snapshots due by sim_ms
            due_cli = [item for item in to_client if item[0] <= sim_ms]
            to_client = [item for item in to_client if item[0] > sim_ms]
            for _t_del, srv_x, srv_y, ack_seq in sorted(due_cli, key=lambda x: x[0]):
                pending = [(s, d) for (s, d) in pending if s > ack_seq]
                rx, ry = srv_x, srv_y
                for _s, d in pending:
                    rx, ry = _step_tile(walls, rx, ry, d)
                if (rx, ry) != (pred_x, pred_y):
                    snap_backs += 1
                    pred_x, pred_y = rx, ry

            # Pick direction: mix valid moves, deliberate reversals, and deliberate wall hits
            if step % 7 == 0:
                direction = opposite[last_dir]
            elif step % 5 == 0:
                # Deliberately try a walled direction if one exists
                walled = [d for d, bit in protocol.DIR_WALL_BITS.items() if (walls[pred_y][pred_x] & bit) != 0]
                direction = rng.choice(walled) if walled else rng.choice(dirs)
            else:
                open_dirs = [
                    d
                    for d, bit in protocol.DIR_WALL_BITS.items()
                    if (walls[pred_y][pred_x] & bit) == 0
                    and 0 <= pred_x + protocol.DIRECTIONS[d][0] < match.width
                    and 0 <= pred_y + protocol.DIRECTIONS[d][1] < match.height
                ]
                direction = rng.choice(open_dirs) if open_dirs else rng.choice(dirs)
            last_dir = direction

            # Client predicts immediately and enqueues MOVE with seq
            seq = next_seq
            next_seq += 1
            pred_x, pred_y = _step_tile(walls, pred_x, pred_y, direction)
            pending.append((seq, direction))

            one_way_up = 90.0 + rng.uniform(-20.0, 20.0)
            to_server.append((sim_ms + one_way_up, seq, direction))

            # Deliver any client->server MOVEs due by sim_ms (in arrival order; TCP/WS preserves order)
            due_srv = [item for item in to_server if item[0] <= sim_ms]
            to_server = [item for item in to_server if item[0] > sim_ms]
            for t_arr, s_seq, s_dir in sorted(due_srv, key=lambda x: x[1]):
                match.apply_move("p1", s_dir, now=base_t + t_arr / 1000.0, enforce_cooldown=True, seq=s_seq)
                p1_srv = match._players_by_id["p1"]
                one_way_down = 90.0 + rng.uniform(-20.0, 20.0)
                to_client.append((t_arr + one_way_down, p1_srv.x, p1_srv.y, p1_srv.last_move_seq))

        # Drain all remaining in-flight packets
        for t_arr, s_seq, s_dir in sorted(to_server, key=lambda x: x[1]):
            match.apply_move("p1", s_dir, now=base_t + t_arr / 1000.0, enforce_cooldown=True, seq=s_seq)
            p1_srv = match._players_by_id["p1"]
            to_client.append((t_arr + 90.0, p1_srv.x, p1_srv.y, p1_srv.last_move_seq))

        for _t_del, srv_x, srv_y, ack_seq in sorted(to_client, key=lambda x: x[3]):
            pending = [(s, d) for (s, d) in pending if s > ack_seq]
            rx, ry = srv_x, srv_y
            for _s, d in pending:
                rx, ry = _step_tile(walls, rx, ry, d)
            if (rx, ry) != (pred_x, pred_y):
                snap_backs += 1
                pred_x, pred_y = rx, ry

        p1_final = match._players_by_id["p1"]
        self.assertEqual(snap_backs, 0, f"Expected 0 snap-backs under 180ms RTT + jitter, got {snap_backs}")
        self.assertEqual(pending, [], "Pending input queue must drain completely after all acks arrive")
        self.assertEqual((pred_x, pred_y), (p1_final.x, p1_final.y), "Predicted position desynced from server")

    def test_optional_webrtc_missing_and_p2p_failure_silently_fallback_to_relay(self) -> None:
        """CONSTRAINTS.md: Missing aiortc or blocked UDP silently falls back to MB2- WS (0 crashes)."""
        relay = _MockRelayServer()
        relay.start()
        self._relays.append(relay)

        # Subtest 1: HAS_WEBRTC=False on both host and client -> connects cleanly on RELAY with webrtc=False
        with (
            mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}),
            mock.patch.object(net_host, "HAS_WEBRTC", False),
            mock.patch.object(net_client, "HAS_WEBRTC", False),
        ):
            host = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=None)
            self._hosts.append(host)
            info = host.start(timeout=4.0)

            c_host = net_client.GameClient()
            c_guest = net_client.GameClient()
            self._clients.extend([c_host, c_guest])
            w_host = c_host.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
            w_guest = c_guest.connect(info["room_code"], "Bob", timeout=4.0)

            self.assertFalse(w_host["webrtc"])
            self.assertFalse(w_guest["webrtc"])
            self.assertEqual(c_host.transport_mode, "LOCAL")
            self.assertEqual(c_guest.transport_mode, "RELAY")

            # Verify PING/PONG works over RELAY too
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and c_guest.rtt_ms is None:
                time.sleep(0.01)
            self.assertIsNotNone(c_guest.rtt_ms)

        # Subtest 2: P2P upgrade fails/throws (simulating blocked UDP / broken ICE) -> zero crash, stays RELAY, game works
        class _BrokenPC:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError("Simulated UDP/ICE failure")

        with (
            mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}),
            mock.patch.object(net_host, "HAS_WEBRTC", True),
            mock.patch.object(net_client, "HAS_WEBRTC", True),
            mock.patch.object(
                net_client.GameClient,
                "_should_attempt_p2p",
                lambda self, _lb, w: bool(w.get("webrtc")) and not self.is_host,
            ),
            mock.patch.object(net_client, "RTCPeerConnection", _BrokenPC, create=True),
            mock.patch.object(net_client, "RTCConfiguration", lambda **kw: kw, create=True),
            mock.patch.object(net_client, "RTCIceServer", lambda **kw: kw, create=True),
        ):
            host2 = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=None)
            self._hosts.append(host2)
            info2 = host2.start(timeout=4.0)

            c_host2 = net_client.GameClient()
            c_guest2 = net_client.GameClient()
            self._clients.extend([c_host2, c_guest2])
            c_host2.connect(info2["local_ws_url"], "Alice", token=info2["token"], host_secret=info2["host_secret"])
            w_g2 = c_guest2.connect(info2["room_code"], "Bob", timeout=4.0)
            self.assertTrue(w_g2["webrtc"])

            # Give background P2P upgrade task a moment to fail and recover silently
            time.sleep(0.1)
            self.assertTrue(c_guest2.connected)
            self.assertEqual(c_guest2.transport_mode, "RELAY")

            # Verify gameplay over WS relay is completely undisturbed
            with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.0):
                c_host2.send_start_game()
                gs = wait_for_event(c_guest2, "GAME_START", timeout=3.0)
            self.assertEqual(gs["type"], "GAME_START")
            c_guest2.send_move("RIGHT", seq=1)
            upd = wait_for_event(
                c_guest2,
                "STATE_UPDATE",
                timeout=3.0,
                predicate=lambda e: any(
                    p["player_id"] == w_g2["player_id"] and p.get("last_move_seq", 0) >= 1
                    for p in e.get("players", [])
                ),
            )
            p_g2 = next(p for p in upd["players"] if p["player_id"] == w_g2["player_id"])
            self.assertEqual(p_g2["last_move_seq"], 1)

    def test_large_webrtc_signaling_allowed_up_to_64kb_but_large_move_rejected(self) -> None:
        # 1. protocol.parse_packet: >4 KB RTC_OFFER accepted, >4 KB MOVE rejected, >64 KB RTC_OFFER rejected
        large_sdp = "v=0\r\n" + ("a=candidate:1 1 udp 2122260223 192.168.1.2 50000 typ host\r\n" * 100)
        offer_raw = protocol.encode_packet({"type": protocol.RTC_OFFER, "sdp": large_sdp, "sdp_type": "offer"})
        self.assertGreater(len(offer_raw.encode("utf-8")), protocol.MAX_PACKET_BYTES)
        self.assertLessEqual(len(offer_raw.encode("utf-8")), protocol.MAX_SIGNAL_PACKET_BYTES)
        parsed_offer = protocol.parse_packet(offer_raw, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(parsed_offer["type"], protocol.RTC_OFFER)

        huge_move_raw = protocol.encode_packet({"type": "MOVE", "direction": "RIGHT", "pad": "x" * 5000})
        with self.assertRaises(protocol.ProtocolError) as ctx_move:
            protocol.parse_packet(huge_move_raw, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(ctx_move.exception.code, "PAYLOAD_TOO_LARGE")

        too_huge_offer = protocol.encode_packet({"type": protocol.RTC_OFFER, "sdp": "x" * 70_000})
        with self.assertRaises(protocol.ProtocolError) as ctx_sig:
            protocol.parse_packet(too_huge_offer, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(ctx_sig.exception.code, "PAYLOAD_TOO_LARGE")

        # 2. Host WS server accepts >4 KB RTC_OFFER without kicking or sending PAYLOAD_TOO_LARGE,
        #    while rejecting >4 KB MOVE with PAYLOAD_TOO_LARGE.
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        self._hosts.append(host)
        info = host.start(timeout=3.0)

        from websockets.asyncio.client import connect as ws_connect

        async def probe_host() -> tuple[str, str]:
            async with ws_connect(info["local_ws_url"], proxy=None) as ws:
                await ws.send(protocol.encode_packet({"type": "JOIN", "username": "Bob", "token": info["token"]}))
                w_raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                self.assertEqual(json.loads(w_raw)["type"], "WELCOME")
                # Drain initial LOBBY_STATE
                _ = await asyncio.wait_for(ws.recv(), timeout=2.0)

                # Send >4 KB RTC_OFFER (with HAS_WEBRTC=False so no actual PC spawned) -> should NOT error
                await ws.send(offer_raw)
                await ws.send(protocol.encode_packet({"type": protocol.PING, "t": 1.0}))
                pong_raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                pong_type = json.loads(pong_raw)["type"]

                # Send >4 KB MOVE -> must receive PAYLOAD_TOO_LARGE error
                await ws.send(huge_move_raw)
                err_raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                err_code = json.loads(err_raw).get("error", {}).get("code", "")
                return pong_type, err_code

        with mock.patch.object(net_host, "HAS_WEBRTC", False):
            pong_type, err_code = asyncio.run(probe_host())
        self.assertEqual(pong_type, protocol.PONG)
        self.assertEqual(err_code, "PAYLOAD_TOO_LARGE")

    def test_out_of_order_stale_move_seq_ignored_in_both_engines(self) -> None:
        # MazeMatch
        m_settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        m_players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        m = maze_engine.MazeMatch(m_settings, m_players, seed=7, countdown_sec=0.0)
        p1 = m._players_by_id["p1"]
        open_dir = next(
            d
            for d, bit in protocol.DIR_WALL_BITS.items()
            if not (m.walls[p1.y][p1.x] & bit)
            and 0 <= p1.x + protocol.DIRECTIONS[d][0] < m.width
            and 0 <= p1.y + protocol.DIRECTIONS[d][1] < m.height
        )
        t0 = m.play_start_time + 0.1
        m.apply_move("p1", open_dir, now=t0, seq=5)
        self.assertEqual(p1.last_move_seq, 5)
        pos_after_5 = (p1.x, p1.y)
        score_after_5 = p1.score

        # Stale seq=3 and duplicate seq=5 must be ignored completely (no movement, no events)
        opposite = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}[open_dir]
        ev3 = m.apply_move("p1", opposite, now=t0 + 0.05, seq=3)
        ev5 = m.apply_move("p1", opposite, now=t0 + 0.06, seq=5)
        self.assertEqual(ev3, [])
        self.assertEqual(ev5, [])
        self.assertEqual((p1.x, p1.y), pos_after_5)
        self.assertEqual(p1.score, score_after_5)
        self.assertEqual(p1.last_move_seq, 5)

        # GroundDefenseMatch
        gd_settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        gd = ground_defense_engine.GroundDefenseMatch(gd_settings, [m_players[0]], seed=7, countdown_sec=0.0)
        gp1 = gd._players_by_id["p1"]
        gt0 = gd.play_start_time + 0.1
        gd.apply_move("p1", "RIGHT", now=gt0, seq=4)
        self.assertEqual(gp1.last_move_seq, 4)
        gpos_4 = (gp1.x, gp1.y)

        # Stale seq=2 and duplicate seq=4 must be ignored completely
        self.assertEqual(gd.apply_move("p1", "LEFT", now=gt0 + 0.05, seq=2), [])
        self.assertEqual(gd.apply_move("p1", "LEFT", now=gt0 + 0.06, seq=4), [])
        self.assertEqual((gp1.x, gp1.y), gpos_4)
        self.assertEqual(gp1.last_move_seq, 4)

    def test_state_update_includes_monotonic_state_seq(self) -> None:
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        self._hosts.append(host)
        info = host.start(timeout=3.0)

        c1 = net_client.GameClient()
        c2 = net_client.GameClient()
        self._clients.extend([c1, c2])
        c1.connect(info["local_ws_url"], "Alice", token=info["token"], host_secret=info["host_secret"])
        c2.connect(info["room_code"], "Bob")

        with mock.patch.object(protocol, "COUNTDOWN_SEC", 0.0):
            c1.send_start_game()
            gs = wait_for_event(c1, "GAME_START", timeout=3.0)
        self.assertEqual(gs["state"].get("state_seq"), 1)

        seen_seqs: list[int] = [gs["state"]["state_seq"]]
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and len(seen_seqs) < 4:
            for evt in c1.poll_events():
                if evt.get("type") == "STATE_UPDATE":
                    self.assertIn("state_seq", evt)
                    seen_seqs.append(evt["state_seq"])
            time.sleep(0.02)

        self.assertGreaterEqual(len(seen_seqs), 4)
        self.assertEqual(seen_seqs, sorted(seen_seqs))
        self.assertEqual(len(set(seen_seqs)), len(seen_seqs))

    def test_rtc_ice_buffered_before_set_remote_description_and_flushed(self) -> None:
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        sent_packets: list[dict[str, Any]] = []
        added_candidates: list[Any] = []
        remote_set_order: list[str] = []

        class _DummyWS:
            async def send(self, raw: str) -> None:
                sent_packets.append(json.loads(raw))

            async def close(self) -> None:
                pass

        class _FakeDesc:
            def __init__(self, sdp: str, type: str) -> None:
                self.sdp = sdp
                self.type = type

        class _FakeCand:
            def __init__(self, raw: str) -> None:
                self.raw = raw
                self.sdpMid: Any = None
                self.sdpMLineIndex: Any = None

        class _FakePC:
            def __init__(self, configuration: Any = None) -> None:
                self.iceGatheringState = "complete"
                self.localDescription: _FakeDesc | None = None

            def on(self, _event: str):
                def _dec(fn):
                    return fn
                return _dec

            async def setRemoteDescription(self, desc: _FakeDesc) -> None:
                remote_set_order.append("setRemoteDescription")

            async def createAnswer(self) -> _FakeDesc:
                return _FakeDesc("v=0\r\nanswer", "answer")

            async def setLocalDescription(self, desc: _FakeDesc) -> None:
                self.localDescription = desc

            async def addIceCandidate(self, cand: Any) -> None:
                remote_set_order.append("addIceCandidate")
                added_candidates.append(cand)

            async def close(self) -> None:
                pass

        dummy_ws: Any = _DummyWS()
        session = net_host._ClientSession(
            ws=dummy_ws,
            player_id="p2",
            username="Bob",
            slot=1,
            is_host=False,
        )
        host._clients[dummy_ws] = session

        async def run_scenario() -> None:
            # 1. Two trickle ICE candidates arrive BEFORE RTC_OFFER / setRemoteDescription
            await host._handle_rtc_ice(
                session,
                {"type": protocol.RTC_ICE, "candidate": "candidate:1 1 udp 1 1.2.3.4 5000 typ host", "sdpMid": "0", "sdpMLineIndex": 0},
            )
            await host._handle_rtc_ice(
                session,
                {"type": protocol.RTC_ICE, "candidate": "candidate:2 1 udp 1 1.2.3.4 5001 typ host", "sdpMid": "0", "sdpMLineIndex": 0},
            )
            self.assertEqual(len(session.rtc_pending_ice), 2)
            self.assertEqual(len(added_candidates), 0)

            # 2. RTC_OFFER arrives -> sets remote description, flushes both buffered candidates, sends RTC_ANSWER
            await host._handle_rtc_offer(session, "v=0\r\noffer", "offer")
            self.assertTrue(session.rtc_remote_desc_set)
            self.assertEqual(len(session.rtc_pending_ice), 0)
            self.assertEqual(len(added_candidates), 2)
            self.assertEqual(remote_set_order, ["setRemoteDescription", "addIceCandidate", "addIceCandidate"])
            self.assertEqual(len(sent_packets), 1)
            self.assertEqual(sent_packets[0]["type"], protocol.RTC_ANSWER)

        with (
            mock.patch.object(net_host, "HAS_WEBRTC", True),
            mock.patch.object(net_host, "RTCPeerConnection", _FakePC, create=True),
            mock.patch.object(net_host, "RTCConfiguration", lambda **kw: kw, create=True),
            mock.patch.object(net_host, "RTCIceServer", lambda **kw: kw, create=True),
            mock.patch.object(net_host, "RTCSessionDescription", _FakeDesc, create=True),
            mock.patch.object(net_host, "candidate_from_sdp", _FakeCand, create=True),
        ):
            asyncio.run(run_scenario())


if __name__ == "__main__":
    unittest.main()
