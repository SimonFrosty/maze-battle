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

    def test_move_pos_and_extended_shoot_protocol_validation(self) -> None:
        # Valid MOVE_POS with steps
        raw_ok = protocol.encode_packet(
            {"type": protocol.MOVE_POS, "x": 4, "y": 5, "seq": 10, "steps": [[3, 5], [4, 5]]}
        )
        pkt = protocol.parse_packet(raw_ok, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(pkt["type"], protocol.MOVE_POS)
        self.assertEqual(pkt["seq"], 10)

        # Invalid MOVE_POS cases (seq=0, out-of-range x, >16 steps)
        for bad in (
            {"type": protocol.MOVE_POS, "x": 4, "y": 5, "seq": 0},
            {"type": protocol.MOVE_POS, "x": 300, "y": 5, "seq": 1},
            {"type": protocol.MOVE_POS, "x": 4, "y": 5, "seq": 1, "steps": [[0, 0]] * 17},
            {"type": protocol.MOVE_POS, "x": True, "y": 5, "seq": 1},
        ):
            with self.assertRaises(protocol.ProtocolError):
                protocol.parse_packet(protocol.encode_packet(bad), protocol.ALLOWED_CLIENT_TYPES)

        # Valid extended SHOOT with x, y, target_unit_id
        shoot_ok = protocol.encode_packet(
            {"type": "SHOOT", "direction": "RIGHT", "x": 10, "y": 12, "target_unit_id": 42}
        )
        parsed_shoot = protocol.parse_packet(shoot_ok, protocol.ALLOWED_CLIENT_TYPES)
        self.assertEqual(parsed_shoot["target_unit_id"], 42)

        # Invalid extended SHOOT cases
        for bad_s in (
            {"type": "SHOOT", "direction": "RIGHT", "x": -1, "y": 5},
            {"type": "SHOOT", "direction": "RIGHT", "target_unit_id": -3},
            {"type": "SHOOT", "direction": "RIGHT", "target_unit_id": True},
        ):
            with self.assertRaises(protocol.ProtocolError):
                protocol.parse_packet(protocol.encode_packet(bad_s), protocol.ALLOWED_CLIENT_TYPES)

    def test_move_pos_bfs_bridging_stale_drop_and_anti_wallhack_both_engines(self) -> None:
        # 1. MazeMatch (Tiles Coloring)
        m_settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        m_players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        m = maze_engine.MazeMatch(m_settings, m_players, seed=55, countdown_sec=0.0)
        p1 = m._players_by_id["p1"]
        # Carve an open 4-tile horizontal corridor from (2, 2) -> (6, 2) and place p1 at (2, 2)
        p1.x, p1.y = 2, 2
        for x in range(2, 6):
            m.walls[2][x] &= ~protocol.WALL_RIGHT
            m.walls[2][x + 1] &= ~protocol.WALL_LEFT
        m.painted.clear()
        m.painted[(2, 2)] = p1.slot
        # Place a fruit at intermediate tile (4, 2) to verify dropped-packet BFS collects it
        m.fruits[(4, 2)] = 999

        t0 = m.play_start_time + 0.1
        # Simulate dropped UDP packets: client jumps straight to (6, 2) without intermediate steps!
        evs = m.apply_move_pos("p1", 6, 2, seq=10, steps=None, now=t0)
        self.assertEqual((p1.x, p1.y), (6, 2))
        self.assertEqual(p1.last_move_seq, 10)
        # All 4 intermediate tiles (3,2), (4,2), (5,2), (6,2) painted with zero gaps, and fruit at (4,2) collected!
        for x in (3, 4, 5, 6):
            self.assertEqual(m.painted.get((x, 2)), p1.slot, f"Tile ({x}, 2) left unpainted during BFS bridge")
        self.assertNotIn((4, 2), m.fruits)
        self.assertTrue(any(e.get("kind") == "FRUIT_COLLECTED" for e in evs))

        # Stale seq <= 10 is dropped immediately
        self.assertEqual(m.apply_move_pos("p1", 5, 2, seq=9, now=t0 + 0.05), [])
        self.assertEqual((p1.x, p1.y), (6, 2))

        # Anti-wallhack: set WALL_DOWN on (6, 2) and attempt 1-tile step to (6, 3) -> rejected!
        m.walls[2][6] |= protocol.WALL_DOWN
        m.walls[3][6] |= protocol.WALL_UP
        self.assertEqual(m.apply_move_pos("p1", 6, 3, seq=11, steps=[[6, 3]], now=t0 + 0.1), [])
        self.assertEqual((p1.x, p1.y), (6, 2))
        self.assertEqual(p1.last_move_seq, 11)

        # Anti-teleport: jump > 12 tiles away -> rejected!
        self.assertEqual(m.apply_move_pos("p1", 19, 19, seq=12, now=t0 + 0.15), [])
        self.assertEqual((p1.x, p1.y), (6, 2))

        # 2. GroundDefenseMatch: dropped packet bridges ally blue tiles and collects red coin with zero gaps
        gd_settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        gd = ground_defense_engine.GroundDefenseMatch(gd_settings, [m_players[0]], seed=55, countdown_sec=0.0)
        gp1 = gd._players_by_id["p1"]
        # Ensure clean 4-tile horizontal corridor right of gp1
        bx, by = 10, 10
        gp1.x, gp1.y = bx, by
        gd.ally_tiles.add((bx, by))
        for x in range(bx, bx + 4):
            gd.walls[by][x] &= ~protocol.WALL_RIGHT
            gd.walls[by][x + 1] &= ~protocol.WALL_LEFT
            gd.enemy_tiles.discard((x + 1, by))
            gd._poi_by_tile.pop((x + 1, by), None)
        gd._rebuild_neighbors()
        gd.red_coins[(bx + 2, by)] = 777
        before_red = gp1.red_coins

        gt0 = gd.play_start_time + 0.1
        gd_evs = gd.apply_move_pos("p1", bx + 4, by, seq=5, steps=None, now=gt0)
        self.assertEqual((gp1.x, gp1.y), (bx + 4, by))
        for x in range(bx + 1, bx + 5):
            self.assertIn((x, by), gd.ally_tiles, f"GD ally supply line gap at ({x}, {by})")
        self.assertEqual(gp1.red_coins, before_red + 1)
        self.assertTrue(any(e.get("kind") == "RED_COIN_COLLECTED" for e in gd_evs))

    def test_favor_the_shooter_hit_assist_and_wall_rejection(self) -> None:
        gd_settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        players = [{"player_id": "p1", "username": "Alice", "slot": 0}]
        gd = ground_defense_engine.GroundDefenseMatch(gd_settings, players, seed=12, countdown_sec=0.0)
        p1 = gd._players_by_id["p1"]
        gd.units.clear()

        # Clear an open 12x6 arena around (10, 10)
        for y in range(8, 14):
            for x in range(10, 22):
                gd.walls[y][x] = 0
                gd.enemy_tiles.discard((x, y))
        p1.x, p1.y = 10, 10

        # Case 1a: Straight-line lag-compensated hit (perp == 0, valid open-wall shooter origin shift <= 2 steps) works!
        u_straight = gd._spawn_unit(team="ENEMY", x=15, y=10, level=1, role="ATTACKER", source="poi")
        t0 = gd.play_start_time + 0.2
        evs_hit = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0, shooter_x=11, shooter_y=10, target_unit_id=u_straight.uid
        )
        self.assertEqual(len(evs_hit), 1)
        self.assertEqual(evs_hit[0]["hit"], "enemy_unit")
        self.assertEqual((evs_hit[0]["x0"], evs_hit[0]["y0"]), (11, 10))
        self.assertEqual((evs_hit[0]["x1"], evs_hit[0]["y1"]), (15, 10))
        self.assertNotIn(u_straight, gd.units)
        self.assertEqual(p1.kills, 1)

        # Case 1b: Straight-line Favor-the-Shooter along exact cardinal ray (along == 0, perp == 0) still works!
        p1.reload_cd = 0.0
        u_origin = gd._spawn_unit(team="ENEMY", x=10, y=10, level=1, role="ATTACKER", source="poi")
        evs_origin = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0 + 0.15, shooter_x=10, shooter_y=10, target_unit_id=u_origin.uid
        )
        self.assertEqual(len(evs_origin), 1)
        self.assertEqual(evs_origin[0]["hit"], "enemy_unit")
        self.assertEqual((evs_origin[0]["x1"], evs_origin[0]["y1"]), (10, 10))
        self.assertNotIn(u_origin, gd.units)
        self.assertEqual(p1.kills, 2)

        # Case 2: Any diagonal / off-axis target (perp >= 1, even with open tiles next to the ray) MUST be rejected!
        for idx, (ux, uy) in enumerate(((14, 11), (11, 11), (12, 12))):
            p1.reload_cd = 0.0
            u_off = gd._spawn_unit(team="ENEMY", x=ux, y=uy, level=1, role="ATTACKER", source="poi")
            evs_off = gd.apply_shoot(
                "p1",
                direction="RIGHT",
                now=t0 + 0.30 + idx * 0.15,
                shooter_x=10,
                shooter_y=10,
                target_unit_id=u_off.uid,
            )
            self.assertIsNone(evs_off[0]["hit"], f"Off-axis target at ({ux}, {uy}) must NOT be hit")
            self.assertIn(u_off, gd.units)
            self.assertEqual(u_off.level, 1)
        self.assertEqual(p1.kills, 2)
        gd.units.clear()

        # Case 3: Wall-blocked straight target (perp == 0 behind solid wall at x=11|12) MUST be rejected,
        # even if client attempts to override shooter_x across the wall!
        for y in range(8, 14):
            gd.walls[y][11] |= protocol.WALL_RIGHT
            gd.walls[y][12] |= protocol.WALL_LEFT
        u_wall = gd._spawn_unit(team="ENEMY", x=13, y=10, level=1, role="ATTACKER", source="poi")

        p1.reload_cd = 0.0
        evs_wall = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0 + 0.80, shooter_x=10, shooter_y=10, target_unit_id=u_wall.uid
        )
        self.assertIsNone(evs_wall[0]["hit"])
        self.assertIn(u_wall, gd.units)
        self.assertEqual(u_wall.level, 1)

        p1.reload_cd = 0.0
        evs_wall_spoof = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0 + 0.95, shooter_x=12, shooter_y=10, target_unit_id=u_wall.uid
        )
        self.assertIsNone(evs_wall_spoof[0]["hit"])
        self.assertEqual((evs_wall_spoof[0]["x0"], evs_wall_spoof[0]["y0"]), (10, 10))
        self.assertIn(u_wall, gd.units)
        self.assertEqual(u_wall.level, 1)
        gd.units.clear()

        # Case 4: Straight target out of max range (along == 9 > 8) MUST be rejected!
        p1.reload_cd = 0.0
        for y in range(8, 14):
            gd.walls[y][11] &= ~protocol.WALL_RIGHT
            gd.walls[y][12] &= ~protocol.WALL_LEFT
        u_far = gd._spawn_unit(team="ENEMY", x=19, y=10, level=1, role="ATTACKER", source="poi")
        evs_far = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0 + 1.10, shooter_x=10, shooter_y=10, target_unit_id=u_far.uid
        )
        self.assertIsNone(evs_far[0]["hit"])
        self.assertIn(u_far, gd.units)
        self.assertEqual(u_far.level, 1)

        # Case 5: Anti-wall-bending — player aims RIGHT directly into a solid wall at distance 0;
        # enemy tucked diagonally around the open corner at (11, 11) MUST NOT be hit!
        p1.reload_cd = 0.0
        gd.walls[10][10] |= protocol.WALL_RIGHT
        gd.walls[10][11] |= protocol.WALL_LEFT
        u_corner = gd._spawn_unit(team="ENEMY", x=11, y=11, level=1, role="ATTACKER", source="poi")
        evs_corner = gd.apply_shoot(
            "p1", direction="RIGHT", now=t0 + 1.25, shooter_x=10, shooter_y=10, target_unit_id=u_corner.uid
        )
        self.assertIsNone(evs_corner[0]["hit"])
        self.assertIn(u_corner, gd.units)
        self.assertEqual(u_corner.level, 1)

    def test_move_pos_streaming_overlapping_unacked_steps_zero_backtrack(self) -> None:
        """Regression test: overlapping unacked_steps under >150ms RTT must slice past current pos with zero backtrack."""
        m_settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 25, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        m_players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        m = maze_engine.MazeMatch(m_settings, m_players, seed=77, countdown_sec=0.0)
        p1 = m._players_by_id["p1"]
        p1.x, p1.y = 2, 5
        for x in range(2, 13):
            m.walls[5][x] &= ~protocol.WALL_RIGHT
            m.walls[5][x + 1] &= ~protocol.WALL_LEFT

        # Simulate 9 consecutive moves spaced 143ms apart where each MOVE_POS includes the full unacked trail
        # (because RTT > 150ms hasn't acked earlier steps yet!).
        trail: list[list[int]] = []
        t = m.play_start_time + 0.1
        prev_x = p1.x
        for seq in range(1, 10):
            target_x = 2 + seq
            trail.append([target_x, 5])
            m.apply_move_pos("p1", target_x, 5, seq=seq, steps=list(trail), now=t)
            self.assertEqual((p1.x, p1.y), (target_x, 5), f"Step {seq} backtracked or stalled at ({p1.x}, {p1.y})")
            self.assertGreater(p1.x, prev_x)
            prev_x = p1.x
            t += 0.143
        self.assertGreater(p1.move_tokens, 5.0, "Token bucket should not drain from replaying already-walked steps")

    def test_dual_datachannel_routing_and_ice_gathering_before_answer(self) -> None:
        # 1. Host & Client dual DataChannel routing: FAST_CHANNEL_TYPES -> rtc_fast_dc, reliable cmds -> rtc_dc
        class _DummyDC:
            def __init__(self, label: str) -> None:
                self.label = label
                self.readyState = "open"
                self.sent: list[str] = []

            def send(self, raw: str) -> None:
                self.sent.append(raw)

            def close(self) -> None:
                self.readyState = "closed"

        class _DummyWS:
            def __init__(self) -> None:
                self.sent: list[str] = []

            async def send(self, raw: str) -> None:
                self.sent.append(raw)

            async def close(self) -> None:
                pass

        # Client routing test
        cli = net_client.GameClient()
        fast_dc = _DummyDC("maze-fast")
        rel_dc = _DummyDC("maze-battle")
        cli._rtc_dc = rel_dc
        cli._rtc_fast_dc = fast_dc
        cli._update_transport_mode()
        self.assertEqual(cli.transport_mode, "P2P-UDP")

        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.MOVE_POS, "x": 1, "y": 2, "seq": 1})), "fast")
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.PING, "t": 1.0})), "fast")
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": "SHOOT", "direction": "RIGHT"})), "reliable")
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": "BUY_ALLY_UNIT"})), "reliable")
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.RTC_ICE, "candidate": "c"})), "ws")
        self.assertEqual(len(fast_dc.sent), 2)
        self.assertEqual(len(rel_dc.sent), 2)

        # Closing fast_dc downgrades to "P2P" and falls back cleanly to reliable dc
        fast_dc.close()
        cli._update_transport_mode()
        self.assertEqual(cli.transport_mode, "P2P")
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.MOVE_POS, "x": 2, "y": 2, "seq": 2})), "reliable")

        # Host routing test
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        h_ws: Any = _DummyWS()
        h_fast = _DummyDC("maze-fast")
        h_rel = _DummyDC("maze-battle")
        sess = net_host._ClientSession(
            ws=h_ws, player_id="p2", username="Bob", slot=1, is_host=False, rtc_dc=h_rel, rtc_fast_dc=h_fast
        )
        host._clients[h_ws] = sess

        host._broadcast_json({"type": "STATE_UPDATE", "players": []})
        host._broadcast_json({"type": "GAME_OVER", "leaderboard": []})
        asyncio.run(host._send_session_json(sess, {"type": protocol.PONG, "t": 1.0}))
        asyncio.run(host._send_session_json(sess, protocol.make_error_packet("FORBIDDEN", "no")))

        self.assertEqual([json.loads(s)["type"] for s in h_fast.sent], ["PONG"])
        self.assertEqual([json.loads(s)["type"] for s in h_rel.sent], ["STATE_UPDATE", "GAME_OVER", "ERROR"])

        # 2. Verify host ICE gathering waits for "complete" BEFORE emitting RTC_ANSWER and passes both STUN servers
        seen_stun_urls: list[Any] = []
        answer_sent_at_state: list[str] = []

        class _AsyncGatherPC:
            def __init__(self, configuration: Any = None) -> None:
                self.iceGatheringState = "new"
                self.localDescription: Any = None
                self._handlers: dict[str, list[Any]] = {}

            def on(self, event: str):
                def _dec(fn):
                    self._handlers.setdefault(event, []).append(fn)
                    return fn
                return _dec

            async def setRemoteDescription(self, _desc: Any) -> None:
                pass

            async def createAnswer(self) -> Any:
                return type("_Desc", (), {"sdp": "v=0\r\na=candidate:1 1 udp 1 1.2.3.4 5000 typ srflx\r\n", "type": "answer"})()

            async def setLocalDescription(self, desc: Any) -> None:
                self.localDescription = desc
                self.iceGatheringState = "gathering"

                async def _finish_gather() -> None:
                    await asyncio.sleep(0.03)
                    self.iceGatheringState = "complete"
                    for fn in self._handlers.get("icegatheringstatechange", []):
                        fn()

                asyncio.create_task(_finish_gather())

            async def close(self) -> None:
                pass

        class _RecordWS:
            async def send(self, raw: str) -> None:
                pkt = json.loads(raw)
                if pkt.get("type") == protocol.RTC_ANSWER:
                    answer_sent_at_state.append(sess2.rtc_pc.iceGatheringState)

            async def close(self) -> None:
                pass

        r_ws: Any = _RecordWS()
        sess2 = net_host._ClientSession(ws=r_ws, player_id="p3", username="Cara", slot=2, is_host=False)
        host._clients[r_ws] = sess2

        def _capture_ice_server(urls: Any) -> dict[str, Any]:
            seen_stun_urls.append(urls)
            return {"urls": urls}

        with (
            mock.patch.object(net_host, "HAS_WEBRTC", True),
            mock.patch.object(net_host, "RTCPeerConnection", _AsyncGatherPC, create=True),
            mock.patch.object(net_host, "RTCConfiguration", lambda **kw: kw, create=True),
            mock.patch.object(net_host, "RTCIceServer", side_effect=_capture_ice_server, create=True),
            mock.patch.object(net_host, "RTCSessionDescription", lambda **kw: kw, create=True),
        ):
            asyncio.run(host._handle_rtc_offer(sess2, "v=0\r\noffer", "offer"))

        self.assertEqual(seen_stun_urls, list(net_host._WEBRTC_STUN_URLS))
        self.assertEqual(answer_sent_at_state, ["complete"])

    def test_host_exempt_from_rate_limit_and_guest_ping_ice_aim_handling(self) -> None:
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        dummy_ws: Any = object()
        host_sess = net_host._ClientSession(ws=dummy_ws, player_id="p1", username="Alice", slot=0, is_host=True)
        guest_sess = net_host._ClientSession(ws=dummy_ws, player_id="p2", username="Bob", slot=1, is_host=False)

        move_raw = protocol.encode_packet({"type": "MOVE", "direction": "RIGHT", "seq": 1})
        aim_raw = protocol.encode_packet({"type": "AIM", "direction": "UP"})
        ping_raw = protocol.encode_packet({"type": protocol.PING, "t": 1.0})
        ice_raw = protocol.encode_packet({"type": protocol.RTC_ICE, "candidate": "candidate:1"})

        # 1. Host is NEVER kicked even under a heavy burst (> 150 frames/sec)
        for _ in range(150):
            self.assertEqual(host._check_rate_limit(host_sess, move_raw), "allow")

        # 2. Guest PING and RTC_ICE are excluded from rate-limit counting
        for _ in range(150):
            self.assertEqual(host._check_rate_limit(guest_sess, ping_raw), "allow")
            self.assertEqual(host._check_rate_limit(guest_sess, ice_raw), "allow")
        self.assertEqual(guest_sess.frame_count, 0)

        # 3. Guest normal frames up to cap are allowed; excess AIM is dropped (not kicked); excess MOVE kicks
        for _ in range(net_host._MAX_CLIENT_FRAMES_PER_SEC):
            self.assertEqual(host._check_rate_limit(guest_sess, move_raw), "allow")
        self.assertEqual(host._check_rate_limit(guest_sess, aim_raw), "drop")
        self.assertEqual(host._check_rate_limit(guest_sess, move_raw), "kick")

    def test_match_id_monotonic_across_games_and_host_relay_reconnect(self) -> None:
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
            gs1 = wait_for_event(c1, "GAME_START", timeout=3.0)
            self.assertEqual(gs1.get("match_id"), 1)
            self.assertEqual(gs1["state"].get("match_id"), 1)
            su1 = wait_for_event(c1, "STATE_UPDATE", timeout=3.0)
            self.assertEqual(su1.get("match_id"), 1)

            c1.send_return_lobby()
            wait_for_event(c1, "LOBBY_STATE", timeout=3.0)
            c1.poll_events()

            c1.send_start_game()
            gs2 = wait_for_event(c1, "GAME_START", timeout=3.0)
            self.assertEqual(gs2.get("match_id"), 2)
            self.assertEqual(gs2["state"].get("match_id"), 2)
            su2 = wait_for_event(c1, "STATE_UPDATE", timeout=3.0)
            self.assertEqual(su2.get("match_id"), 2)

        # Verify transient relay host drop auto-reconnects when relay stays reachable
        relay = _MockRelayServer()
        relay.start()
        self._relays.append(relay)
        with (
            mock.patch.dict(os.environ, {"MAZE_BATTLE_RELAY_URL": relay.base_url}),
            mock.patch.object(net_host, "_RELAY_RECONNECT_BACKOFFS_SEC", (0.05, 0.1)),
        ):
            rhost = net_host.GameHostServer("Alice", use_tunnel=True, match_factory=None)
            self._hosts.append(rhost)
            rinfo = rhost.start(timeout=4.0)
            self.assertTrue(rinfo["tunnel_active"])
            orig_code = rhost.room_code

            relay.drop_host(rhost.relay_room_id)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and rhost._relay_ws is None:
                time.sleep(0.02)
            self.assertIsNotNone(rhost._relay_ws)
            self.assertTrue(rhost.tunnel_active)
            self.assertEqual(rhost.room_code, orig_code)

    def test_ws_only_keepalive_bypasses_p2p_and_backpressure_fallback(self) -> None:
        class _DummyDC:
            def __init__(self, label: str, buffered: int = 0) -> None:
                self.label = label
                self.readyState = "open"
                self.bufferedAmount = buffered
                self.sent: list[str] = []

            def send(self, raw: str) -> None:
                self.sent.append(raw)

            def close(self) -> None:
                self.readyState = "closed"

        cli = net_client.GameClient()
        fast_dc = _DummyDC("maze-fast")
        rel_dc = _DummyDC("maze-battle")
        cli._rtc_dc = rel_dc
        cli._rtc_fast_dc = fast_dc
        cli._update_transport_mode()
        self.assertEqual(cli.transport_mode, "P2P-UDP")

        # Normal PING goes over fast P2P, whereas ws_keepalive=True MUST route strictly over WS!
        self.assertEqual(cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.PING, "t": 1.0})), "fast")
        self.assertEqual(
            cli._route_outgoing_msg(protocol.encode_packet({"type": protocol.PING, "t": 1.0, "ws_keepalive": True})),
            "ws",
        )
        self.assertEqual(len(fast_dc.sent), 1)
        self.assertEqual(len(rel_dc.sent), 0)

        # Verify _ping_loop emits a ws_keepalive PING when P2P is active
        async def run_ping_once() -> list[dict[str, Any]]:
            cli.connected = True
            cli._closed = False
            outbox: asyncio.Queue[str | None] = asyncio.Queue()
            with (
                mock.patch.object(net_client, "_WS_KEEPALIVE_INTERVAL_SEC", 0.0),
                mock.patch.object(net_client, "_PING_INTERVAL_SEC", 0.02),
            ):
                task = asyncio.create_task(cli._ping_loop(outbox))
                await asyncio.sleep(0.05)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            items: list[dict[str, Any]] = []
            while not outbox.empty():
                raw = outbox.get_nowait()
                if raw is not None:
                    items.append(json.loads(raw))
            return items

        pings = asyncio.run(run_ping_once())
        self.assertTrue(any(p.get("type") == protocol.PING and p.get("ws_keepalive") is True for p in pings))

        # Backpressure: bufferedAmount > 65536 on both DCs falls back cleanly to WS
        fast_dc.bufferedAmount = 70_000
        rel_dc.bufferedAmount = 70_000
        self.assertEqual(
            cli._route_outgoing_msg(protocol.encode_packet({"type": "SHOOT", "direction": "RIGHT"})),
            "ws",
        )

    def test_ws_keepalive_pong_non_pollution_peer_sync_pruning_and_relay_closed_p2p_cleanup(self) -> None:
        class _DummyDC:
            def __init__(self, label: str) -> None:
                self.label = label
                self.readyState = "open"
                self.bufferedAmount = 0
                self.sent: list[str] = []

            def send(self, raw: str) -> None:
                self.sent.append(raw)

            def close(self) -> None:
                self.readyState = "closed"

        class _DummyPC:
            def __init__(self) -> None:
                self.connectionState = "connected"
                self.closed = False

            async def close(self) -> None:
                self.closed = True
                self.connectionState = "closed"

        class _RecordWS:
            def __init__(self) -> None:
                self.sent: list[dict[str, Any]] = []

            async def send(self, raw: str) -> None:
                self.sent.append(json.loads(raw))

            async def close(self) -> None:
                pass

        # 1. Host echoes ws_keepalive=True directly on WS (bypassing P2P), and client ignores it for rtt_ms EWMA while P2P is open
        host = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
        ws_rec: Any = _RecordWS()
        p2p_dc = _DummyDC("maze-battle")
        p2p_fast = _DummyDC("maze-fast")
        sess = net_host._ClientSession(
            ws=ws_rec,
            player_id="p2",
            username="Bob",
            slot=1,
            is_host=False,
            rtc_dc=p2p_dc,
            rtc_fast_dc=p2p_fast,
        )
        host._clients[ws_rec] = sess
        asyncio.run(
            host._on_client_frame(
                sess,
                protocol.encode_packet({"type": protocol.PING, "t": 12.5, "ws_keepalive": True}),
            )
        )
        self.assertEqual(len(ws_rec.sent), 1)
        self.assertEqual(ws_rec.sent[0]["type"], protocol.PONG)
        self.assertTrue(ws_rec.sent[0].get("ws_keepalive"))
        self.assertEqual(len(p2p_dc.sent), 0)
        self.assertEqual(len(p2p_fast.sent), 0)

        cli = net_client.GameClient()
        cli._rtc_dc = _DummyDC("maze-battle")
        cli._rtc_fast_dc = _DummyDC("maze-fast")
        cli.rtt_ms = 8.0
        now_t = time.monotonic()
        # Slow 500ms WS keepalive PONG must NOT pollute P2P rtt_ms!
        cli._handle_incoming_raw(
            protocol.encode_packet({"type": protocol.PONG, "t": now_t - 0.500, "ws_keepalive": True})
        )
        self.assertEqual(cli.rtt_ms, 8.0)
        # Normal P2P PONG still updates rtt_ms
        cli._handle_incoming_raw(protocol.encode_packet({"type": protocol.PONG, "t": now_t - 0.020}))
        self.assertNotEqual(cli.rtt_ms, 8.0)

        # 2. peer_sync prunes ghost relay-only peer while preserving healthy open P2P peer with relay_closed=True,
        #    and closing that P2P session (or 2.5s disconnected teardown) cleanly disconnects without zombie sessions.
        async def run_peer_sync_and_p2p_cleanup() -> None:
            h = net_host.GameHostServer("Alice", use_tunnel=False, match_factory=None)
            p_live = net_host._RelayPeerConnection("c_live", h)
            p_ghost = net_host._RelayPeerConnection("c_ghost", h)
            p_p2p = net_host._RelayPeerConnection("c_p2p", h)
            for p in (p_live, p_ghost, p_p2p):
                h._relay_peers[p.cid] = p
                h._active_sockets += 1

            s_live = net_host._ClientSession(ws=p_live, player_id="p1", username="Live", slot=0, is_host=False)
            s_ghost = net_host._ClientSession(ws=p_ghost, player_id="p2", username="Ghost", slot=1, is_host=False)
            pc_p2p = _DummyPC()
            dc_p2p = _DummyDC("maze-battle")
            s_p2p = net_host._ClientSession(
                ws=p_p2p,
                player_id="p3",
                username="P2P",
                slot=2,
                is_host=False,
                rtc_pc=pc_p2p,
                rtc_dc=dc_p2p,
            )
            h._clients[p_live] = s_live
            h._clients[p_ghost] = s_ghost
            h._clients[p_p2p] = s_p2p

            await h._on_relay_peer_sync(["c_live"])
            # c_live untouched, c_ghost removed completely, c_p2p kept alive on P2P with relay_closed=True
            self.assertIn(p_live, h._clients)
            self.assertNotIn(p_ghost, h._clients)
            self.assertNotIn("c_ghost", h._relay_peers)
            self.assertIn(p_p2p, h._clients)
            self.assertTrue(s_p2p.relay_closed)
            self.assertNotIn("c_p2p", h._relay_peers)

            # Teardown timer fires if pc remains "disconnected" -> closes pc and removes relay_closed zombie session!
            pc_p2p.connectionState = "disconnected"
            with mock.patch.object(net_host, "_RTC_DISCONNECT_TEARDOWN_SEC", 0.02):
                await h._rtc_disconnect_teardown_after(s_p2p, pc_p2p)
            self.assertTrue(pc_p2p.closed)
            self.assertNotIn(p_p2p, h._clients)

        asyncio.run(run_peer_sync_and_p2p_cleanup())

    def test_ground_defense_dt_clamp_deferred_prune_and_chunked_removed_le_12kb(self) -> None:
        settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 50,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_HARD,
                "gd_neutral_pois": 6,
            }
        )
        players = [{"player_id": "p1", "username": "Alice", "slot": 0}]
        match = ground_defense_engine.GroundDefenseMatch(settings, players, seed=19, countdown_sec=0.0)
        p1 = match._players_by_id["p1"]
        match.units.clear()
        match.pulses.clear()

        # 1. Wall-clock dt clamping (now=None): a +5.0s stall clamps dt to 0.25s -> player on enemy tile loses <= 5.0 HP (not 100 HP KO)
        p1.hp = 100.0
        p1.x, p1.y = 25, 25
        match._add_enemy_tile((25, 25))
        base_now = match._last_sim_now
        with mock.patch.object(ground_defense_engine.time, "monotonic", return_value=base_now + 5.0):
            match.tick()
        self.assertFalse(p1.knocked_out)
        self.assertGreaterEqual(p1.hp, 94.9)

        # 2. Deferred pruning: multiple unit tile destructions inside one tick trigger at most 1 prune pass!
        match.ally_tiles.clear()
        match.enemy_tiles.clear()
        for x in range(10, 16):
            match.walls[20][x] = 0
            match.ally_tiles.add((x, 20))
        for x in range(10, 14):
            match._spawn_unit("ENEMY", x=x, y=20, level=1, role="CAPTURER", source="stray", speed=20.0)
        orig_prune_ally = match._prune_disconnected_ally_tiles
        prune_calls = 0

        def spy_prune_ally() -> None:
            nonlocal prune_calls
            prune_calls += 1
            orig_prune_ally()

        with mock.patch.object(match, "_prune_disconnected_ally_tiles", side_effect=spy_prune_ally):
            match.tick(now=match._last_sim_now + 0.1)
        self.assertLessEqual(prune_calls, 1, f"Expected <= 1 deferred ally prune per tick, got {prune_calls}")

        # 3. Huge supply-line cut (900 enemy tiles disconnected at once) chunks enemy_removed <= 320/tick and keeps JSON <= 12 KB
        match.get_state_payload(clear_deltas=True)
        match._delta_enemy_removed.clear()
        for i in range(900):
            match._delta_enemy_removed.add((i % 50, i // 50))

        total_drained = 0
        chunks = 0
        while match._delta_enemy_removed:
            payload = match.get_state_payload(clear_deltas=True)
            encoded = protocol.encode_packet(payload).encode("utf-8")
            self.assertLessEqual(len(encoded), 12 * 1024, f"Chunked STATE_UPDATE exceeded 12 KB: {len(encoded)} bytes")
            er = payload["gd"]["enemy_removed"]
            self.assertLessEqual(len(er), 320)
            self.assertFalse(net_host._is_droppable_state_update(payload))
            total_drained += len(er)
            chunks += 1
            self.assertLessEqual(chunks, 5)
        self.assertEqual(total_drained, 900)
        self.assertEqual(chunks, 3)

        # Idle STATE_UPDATE with no deltas, no events, and no 3-element pulses IS droppable
        idle_payload = match.get_state_payload(clear_deltas=True)
        self.assertTrue(net_host._is_droppable_state_update(idle_payload))

    def test_malformed_move_pos_steps_safely_ignored_in_both_engines(self) -> None:
        bad_steps: Any = ["not_a_pair", [1], [1, 2, 3], [True, 2], ["bad", 2], None, {"x": 1}]

        m_settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_TILES, "grid_size": 20, "density_mode": protocol.DENSITY_SPARSE, "duration_sec": 120}
        )
        m_players = [
            {"player_id": "p1", "username": "Alice", "slot": 0},
            {"player_id": "p2", "username": "Bob", "slot": 1},
        ]
        m = maze_engine.MazeMatch(m_settings, m_players, seed=31, countdown_sec=0.0)
        mp1 = m._players_by_id["p1"]
        mp1.x, mp1.y = 5, 5
        m.walls[5][5] = 0
        m.walls[5][6] = 0
        m.apply_move_pos("p1", 6, 5, seq=1, steps=bad_steps, now=m.play_start_time + 0.1)
        self.assertEqual((mp1.x, mp1.y), (6, 5))

        gd_settings = protocol.validate_lobby_settings(
            {
                "gamemode": protocol.MODE_GROUND,
                "grid_size": 35,
                "density_mode": protocol.DENSITY_SPARSE,
                "gd_difficulty": protocol.GD_DIFF_EASY,
                "gd_neutral_pois": 4,
            }
        )
        gd = ground_defense_engine.GroundDefenseMatch(gd_settings, [m_players[0]], seed=31, countdown_sec=0.0)
        gp1 = gd._players_by_id["p1"]
        gp1.x, gp1.y = 10, 10
        gd.walls[10][10] = 0
        gd.walls[10][11] = 0
        gd.apply_move_pos("p1", 11, 10, seq=1, steps=bad_steps, now=gd.play_start_time + 0.1)
        self.assertEqual((gp1.x, gp1.y), (11, 10))


if __name__ == "__main__":
    unittest.main()
