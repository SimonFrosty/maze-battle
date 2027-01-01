"""Authoritative asyncio WebSocket host and Cloudflare Worker Relay bridge.

Official documentation references (ao-plan-source verified for Python 3.12.3 / websockets 17.4):
- websockets asyncio server API (`serve`, `broadcast`, `ServerConnection`):
  https://websockets.readthedocs.io/en/stable/reference/asyncio/server.html
- websockets asyncio client API (`connect`, `ClientConnection`):
  https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html
"""
from __future__ import annotations

import asyncio
import atexit
from dataclasses import dataclass, field
import hmac
import http
import json
import re
import secrets
import socket
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

from websockets.asyncio.client import ClientConnection, connect as ws_connect
from websockets.asyncio.server import Server, ServerConnection, broadcast, serve
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.http11 import Request, Response

import protocol

try:
    from aiortc import (
        RTCConfiguration,
        RTCIceServer,
        RTCPeerConnection,
        RTCSessionDescription,
    )
    from aiortc.sdp import candidate_from_sdp

    HAS_WEBRTC = True
except Exception:
    HAS_WEBRTC = False

_WEBRTC_STUN_URLS = (
    "stun:stun.cloudflare.com:3478",
    "stun:stun.l.google.com:19302",
)
_WEBRTC_GATHER_TIMEOUT_SEC = 2.5
_MAX_PENDING_RTC_ICE = 64

_ALLOWED_ORIGIN_RE = re.compile(
    r"\A(?:https://simonfrosty\.github\.io|http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?|null)\Z",
    re.IGNORECASE,
)
_HANDSHAKE_TIMEOUT_SEC = 4.0
_TICK_INTERVAL_SEC = 0.05       # 20 Hz authoritative simulation loop
_HEARTBEAT_INTERVAL_SEC = 0.10  # 10 Hz timer/state heartbeat
_MIN_STATE_BROADCAST_INTERVAL_SEC = 1.0 / 30.0  # 30 Hz coalesced STATE_UPDATE cap
_RELAY_OUTBOX_MAXSIZE = 32
_MAX_CONCURRENT_SOCKETS = 24
_MAX_CLIENT_FRAMES_PER_SEC = 100
_RELAY_MAX_FRAME_BYTES = 1_048_576


class _RelayPeerConnection:
    """Adapter presenting a multiplexed Cloudflare Worker Relay guest as a peer socket."""

    is_relay: bool = True

    def __init__(self, cid: str, host: GameHostServer) -> None:
        self.cid = cid
        self._host = host
        self._closed = False
        self._handshake_task: asyncio.Task[None] | None = None

    async def send(self, raw: str) -> None:
        if self._closed:
            return
        self._host._enqueue_relay_envelope({"relay": "send", "cid": self.cid, "data": raw})

    async def close(self, code: int = 4000, reason: str = "") -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_handshake_timer()
        self._host._enqueue_relay_envelope(
            {"relay": "kick", "cid": self.cid, "code": code, "reason": reason}
        )

    def _cancel_handshake_timer(self) -> None:
        task = self._handshake_task
        self._handshake_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()


@dataclass(slots=True)
class _ClientSession:
    ws: ServerConnection | _RelayPeerConnection
    player_id: str
    username: str
    slot: int
    is_host: bool
    window_start: float = 0.0
    frame_count: int = 0
    rtc_pc: Any = None
    rtc_dc: Any = None
    rtc_fast_dc: Any = None
    rtc_remote_desc_set: bool = False
    rtc_pending_ice: list[dict[str, Any]] = field(default_factory=list)


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


class GameHostServer:
    """Authoritative Maze Battle room host with optional Cloudflare Worker Relay bridge."""

    def __init__(
        self,
        host_username: str,
        use_tunnel: bool = True,
        dev_mode: bool = False,
        match_factory: Callable[[dict[str, Any], list[dict[str, Any]]], Any] | None = None,
        bind_host: str = "127.0.0.1",
    ) -> None:
        self.host_username = protocol.sanitize_username(host_username)
        self.use_tunnel = bool(use_tunnel)
        self.dev_mode = bool(dev_mode)
        self._match_factory = match_factory
        self.bind_host = "127.0.0.1" if self.use_tunnel else (bind_host or "127.0.0.1")

        self.relay_room_id: str = protocol.generate_mb2_room_id() if self.use_tunnel else ""
        self.token = self.relay_room_id if self.use_tunnel else protocol.generate_room_token()
        # Host-only local secret prevents any remote or local non-host peer from spoofing is_host.
        self._host_secret = secrets.token_hex(16)
        self.settings = protocol.validate_lobby_settings(protocol.default_lobby_settings(), dev_mode=self.dev_mode)

        self.port: int = 0
        self.tunnel_active: bool = False
        self.local_ws_url: str = ""
        self._local_advertise_ws_url: str = ""
        self.ws_url: str = ""
        self.local_room_code: str = ""
        self.room_code: str = ""

        self.state: str = "LOBBY"
        self.match: Any = None

        self._clients: dict[ServerConnection | _RelayPeerConnection, _ClientSession] = {}
        self._relay_peers: dict[str, _RelayPeerConnection] = {}
        self._relay_ws: ClientConnection | None = None
        self._relay_outbox: asyncio.Queue[tuple[str, bool] | None] | None = None
        self._relay_reader_task: asyncio.Task[None] | None = None
        self._relay_writer_task: asyncio.Task[None] | None = None
        self._next_player_seq: int = 0
        self._active_sockets: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: Server | None = None
        self._stop_event: asyncio.Event | None = None
        self._tick_task: asyncio.Task[None] | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._pending_state_events: list[dict[str, Any]] = []
        self._state_dirty: bool = False
        self._thread: threading.Thread | None = None
        self._tunnel_lost_notice_pending: bool = False
        self._last_state_broadcast: float = 0.0
        self._state_seq: int = 0
        self._stopping: bool = False
        self._stopped: bool = False
        self._stop_signal = threading.Event()
        self._lock = threading.Lock()

    def start(self, timeout: float = 15.0) -> dict[str, Any]:
        """Start the background asyncio WebSocket server and optional Cloudflare Worker Relay bridge."""
        atexit.register(self.stop)
        ready_evt = threading.Event()
        startup_err: list[BaseException] = []

        self._thread = threading.Thread(
            target=self._run_loop,
            args=(ready_evt, startup_err),
            name="MazeBattleHostLoop",
            daemon=True,
        )
        self._thread.start()

        if not ready_evt.wait(timeout=max(2.0, min(timeout, 10.0))):
            self.stop()
            raise RuntimeError("Timed out starting local WebSocket host server.")
        if startup_err:
            self.stop()
            raise RuntimeError(f"Failed to start WebSocket server: {startup_err[0]}") from startup_err[0]

        advertise_host = _detect_lan_ip() if self.bind_host in ("0.0.0.0", "::", "") else self.bind_host
        self.local_ws_url = f"ws://127.0.0.1:{self.port}"
        self.local_room_code = protocol.encode_local_room_code(advertise_host, self.port, self.token)
        self.room_code = self.local_room_code
        self._local_advertise_ws_url = f"ws://{advertise_host}:{self.port}"
        self.ws_url = self._local_advertise_ws_url
        self.tunnel_active = False

        if self.use_tunnel and not self._stopping and self._loop is not None and self._loop.is_running():
            open_budget = max(0.5, min(float(timeout), 8.0))
            fut = asyncio.run_coroutine_threadsafe(self._connect_relay_async(open_budget), self._loop)
            try:
                fut.result(timeout=open_budget + 2.0)
            except Exception:
                pass

        room_code, ws_url, tunnel_active = self._snapshot_tunnel_state()
        return {
            "room_code": room_code,
            "local_room_code": self.local_room_code,
            "ws_url": ws_url,
            "local_ws_url": self.local_ws_url,
            "token": self.token,
            "host_secret": self._host_secret,
            "port": self.port,
            "tunnel_active": tunnel_active,
        }

    def set_dev_mode(self, enabled: bool) -> None:
        self.dev_mode = bool(enabled)
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._broadcast_lobby_if_idle)

    def stop(self) -> None:
        """Idempotently stop tick loop, relay bridge, WebSocket server, and thread."""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._stopping = True
        self._stop_signal.set()

        try:
            atexit.unregister(self.stop)
        except Exception:
            pass

        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._signal_loop_stop)
            except RuntimeError:
                pass

        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=3.0)

    async def _connect_relay_async(self, open_timeout: float) -> None:
        if self._stopping or not self.relay_room_id:
            return
        try:
            base_url = protocol.get_relay_base_url()
        except protocol.ProtocolError:
            return

        host_relay_url = f"{base_url}/room/{self.relay_room_id}?role=host"
        guest_relay_url = f"{base_url}/room/{self.relay_room_id}"
        hostname = (urlparse(base_url).hostname or "").lower()
        is_loopback = hostname in ("127.0.0.1", "localhost", "::1")
        proxy_opt: bool | None = None if is_loopback else True

        try:
            ws = await ws_connect(
                host_relay_url,
                additional_headers={"X-Host-Secret": self._host_secret},
                max_size=_RELAY_MAX_FRAME_BYTES,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=2,
                open_timeout=open_timeout,
                proxy=proxy_opt,
            )
        except (ConnectionClosed, WebSocketException, OSError, asyncio.TimeoutError):
            return

        if self._stopping:
            await self._safe_close(ws)
            return

        outbox: asyncio.Queue[tuple[str, bool] | None] = asyncio.Queue(maxsize=_RELAY_OUTBOX_MAXSIZE)
        self._relay_ws = ws
        self._relay_outbox = outbox
        with self._lock:
            if self._stopping:
                self._relay_ws = None
                self._relay_outbox = None
                await self._safe_close(ws)
                return
            self.room_code = protocol.encode_relay_room_code(self.relay_room_id)
            self.ws_url = guest_relay_url
            self.tunnel_active = True

        self._relay_writer_task = asyncio.create_task(self._relay_writer_loop(ws, outbox))
        self._relay_reader_task = asyncio.create_task(self._relay_reader_loop(ws))

    def _enqueue_relay_envelope(self, envelope: dict[str, Any], droppable: bool = False) -> None:
        outbox = self._relay_outbox
        if outbox is None or self._relay_ws is None:
            return
        try:
            raw = json.dumps(envelope, separators=(",", ":"))
        except Exception:
            return
        item = (raw, bool(droppable))
        if not outbox.full():
            try:
                outbox.put_nowait(item)
                return
            except asyncio.QueueFull:
                pass
        # Backpressure: drain into a short buffer (<= maxsize), evict the oldest droppable STATE_UPDATE broadcast.
        buffered: list[tuple[str, bool] | None] = []
        while True:
            try:
                buffered.append(outbox.get_nowait())
            except asyncio.QueueEmpty:
                break
        evict_idx = next(
            (idx for idx, entry in enumerate(buffered) if entry is not None and entry[1]),
            None,
        )
        if evict_idx is not None:
            buffered.pop(evict_idx)
            buffered.append(item)
        elif not droppable:
            # Never drop critical send/kick/GAME_OVER frames; if queue is somehow full of non-droppable items,
            # only drop if still full to preserve newest critical frame without blocking.
            if len(buffered) >= _RELAY_OUTBOX_MAXSIZE:
                buffered.pop(0)
            buffered.append(item)
        for entry in buffered:
            try:
                outbox.put_nowait(entry)
            except asyncio.QueueFull:
                break

    def _close_relay_outbox(self, outbox: asyncio.Queue[tuple[str, bool] | None] | None) -> None:
        if outbox is None:
            return
        if outbox.full():
            try:
                outbox.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            outbox.put_nowait(None)
        except Exception:
            pass

    async def _relay_writer_loop(
        self,
        ws: ClientConnection,
        outbox: asyncio.Queue[tuple[str, bool] | None],
    ) -> None:
        try:
            while True:
                item = await outbox.get()
                if item is None:
                    return
                await ws.send(item[0])
        except (ConnectionClosed, OSError, asyncio.CancelledError):
            return

    async def _relay_reader_loop(self, ws: ClientConnection) -> None:
        try:
            async for raw in ws:
                if self._stopping:
                    break
                if not isinstance(raw, str):
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("relay")
                if kind == "peer_open":
                    await self._on_relay_peer_open(msg.get("cid"))
                elif kind == "peer_msg":
                    await self._on_relay_peer_msg(msg.get("cid"), msg.get("data"))
                elif kind == "peer_close":
                    await self._on_relay_peer_close(msg.get("cid"))
                elif kind == "pong":
                    pass
        except (ConnectionClosed, OSError, asyncio.CancelledError):
            pass
        finally:
            await self._on_relay_disconnected(ws)

    def _remove_relay_peer(self, peer: _RelayPeerConnection) -> bool:
        peer._cancel_handshake_timer()
        if self._relay_peers.pop(peer.cid, None) is not None:
            self._active_sockets = max(0, self._active_sockets - 1)
            return True
        return False

    async def _relay_handshake_timeout(self, peer: _RelayPeerConnection) -> None:
        try:
            await asyncio.sleep(_HANDSHAKE_TIMEOUT_SEC)
        except asyncio.CancelledError:
            return
        if peer._closed or peer in self._clients:
            return
        await peer.close(4000, "Handshake timeout")
        self._remove_relay_peer(peer)

    async def _on_relay_peer_open(self, cid: Any) -> None:
        if not isinstance(cid, str) or not cid or cid in self._relay_peers:
            return
        if self._active_sockets >= _MAX_CONCURRENT_SOCKETS:
            self._enqueue_relay_envelope({"relay": "kick", "cid": cid, "code": 4000, "reason": "Too many connections"})
            return
        peer = _RelayPeerConnection(cid, self)
        self._relay_peers[cid] = peer
        self._active_sockets += 1
        peer._handshake_task = asyncio.create_task(self._relay_handshake_timeout(peer))

    async def _on_relay_peer_msg(self, cid: Any, data: Any) -> None:
        if not isinstance(cid, str) or not cid:
            return
        peer = self._relay_peers.get(cid)
        if peer is None or peer._closed:
            return
        if not isinstance(data, str):
            await peer.close(4000, "Invalid frame")
            self._remove_relay_peer(peer)
            await self._on_client_disconnect(peer)
            return

        session = self._clients.get(peer)
        if session is None:
            peer._cancel_handshake_timer()
            authed = await self._authenticate_client(peer, data)
            if authed is None:
                self._remove_relay_peer(peer)
            return

        if len(data.encode("utf-8")) > protocol.MAX_SIGNAL_PACKET_BYTES:
            await self._send_json(peer, protocol.make_error_packet("PAYLOAD_TOO_LARGE", f"Packet exceeds {protocol.MAX_SIGNAL_PACKET_BYTES} byte limit."))
            return

        now = time.monotonic()
        if now - session.window_start >= 1.0:
            session.window_start = now
            session.frame_count = 0
        session.frame_count += 1
        if session.frame_count > _MAX_CLIENT_FRAMES_PER_SEC:
            await self._send_json(peer, protocol.make_error_packet("RATE_LIMITED", "Message rate limit exceeded."))
            await peer.close(4000, "Rate limited")
            self._remove_relay_peer(peer)
            await self._on_client_disconnect(peer)
            return

        await self._on_client_frame(session, data)

    async def _on_relay_peer_close(self, cid: Any) -> None:
        if not isinstance(cid, str) or not cid:
            return
        peer = self._relay_peers.get(cid)
        if peer is None:
            return
        peer._closed = True
        self._remove_relay_peer(peer)
        await self._on_client_disconnect(peer)

    async def _on_relay_disconnected(self, ws: ClientConnection) -> None:
        outbox = self._relay_outbox
        if outbox is not None:
            self._close_relay_outbox(outbox)
        if self._relay_ws is ws:
            self._relay_ws = None
            self._relay_outbox = None

        peers = list(self._relay_peers.values())
        for peer in peers:
            peer._closed = True
            self._remove_relay_peer(peer)
            await self._on_client_disconnect(peer)

        if self._stopping:
            return

        should_notify = False
        with self._lock:
            if not self._stopping and self.tunnel_active:
                self.tunnel_active = False
                self.room_code = self.local_room_code
                self.ws_url = self._local_advertise_ws_url or self.local_ws_url
                should_notify = True
        if should_notify:
            self._notify_tunnel_lost()

    def _snapshot_tunnel_state(self) -> tuple[str, str, bool]:
        with self._lock:
            return self.room_code, self.ws_url, self.tunnel_active

    def _broadcast_tunnel_closed_notice(self) -> None:
        self._broadcast_json(
            protocol.make_error_packet(
                "TUNNEL_CLOSED",
                "Public relay disconnected. Re-host to create a new MB2 room code.",
            )
        )

    def _notify_tunnel_lost(self) -> None:
        if self._stopping:
            return
        if self.state == "LOBBY":
            self._tunnel_lost_notice_pending = False
            self._broadcast_json(self._lobby_payload())
            self._broadcast_tunnel_closed_notice()
        else:
            self._tunnel_lost_notice_pending = True

    def _flush_pending_tunnel_lost_notice(self) -> None:
        if self._tunnel_lost_notice_pending and not self._stopping and self.state == "LOBBY":
            self._tunnel_lost_notice_pending = False
            self._broadcast_tunnel_closed_notice()

    def _check_http_upgrade(self, connection: ServerConnection, request: Request) -> Response | None:
        # Allow desktop Python clients (no Origin) and allowlisted web origins (GitHub Pages, localhost, local file://).
        origins = request.headers.get_all("Origin") if hasattr(request.headers, "get_all") else [request.headers.get("Origin")]
        for origin in origins:
            if origin is not None and not _ALLOWED_ORIGIN_RE.match(origin.strip()):
                return connection.respond(http.HTTPStatus.FORBIDDEN, "Browser Origin rejected.\n")
        if self._active_sockets >= _MAX_CONCURRENT_SOCKETS:
            return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "Too many connections.\n")
        return None

    def _run_loop(self, ready_evt: threading.Event, startup_err: list[BaseException]) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve_async(ready_evt, startup_err))
        except BaseException as exc:
            if not ready_evt.is_set():
                startup_err.append(exc)
                ready_evt.set()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _serve_async(self, ready_evt: threading.Event, startup_err: list[BaseException]) -> None:
        self._stop_event = asyncio.Event()
        try:
            async with serve(
                self._handle_client,
                self.bind_host,
                0,
                max_size=protocol.MAX_SIGNAL_PACKET_BYTES,
                open_timeout=_HANDSHAKE_TIMEOUT_SEC,
                ping_interval=15,
                ping_timeout=15,
                close_timeout=2,
                process_request=self._check_http_upgrade,
            ) as server:
                self._server = server
                self.port = int(server.sockets[0].getsockname()[1])
                ready_evt.set()
                await self._stop_event.wait()
                await self._cleanup_async()
        except BaseException as exc:
            if not ready_evt.is_set():
                startup_err.append(exc)
                ready_evt.set()

    def _signal_loop_stop(self) -> None:
        if self._stop_event is not None and not self._stop_event.is_set():
            self._stop_event.set()

    async def _cleanup_async(self) -> None:
        self._cancel_tick_task()
        self.match = None

        relay_ws = self._relay_ws
        self._relay_ws = None
        if self._relay_outbox is not None:
            self._close_relay_outbox(self._relay_outbox)
            self._relay_outbox = None

        for task in (self._relay_reader_task, self._relay_writer_task):
            if task is not None and not task.done():
                task.cancel()
        self._relay_reader_task = None
        self._relay_writer_task = None

        for peer in list(self._relay_peers.values()):
            peer._closed = True
            peer._cancel_handshake_timer()
        self._relay_peers.clear()

        if relay_ws is not None:
            await self._safe_close(relay_ws)

        sessions = list(self._clients.values())
        sockets = [ws for ws in self._clients.keys() if not getattr(ws, "is_relay", False)]
        self._clients.clear()
        if sessions:
            await asyncio.gather(*(self._close_session_rtc(s) for s in sessions), return_exceptions=True)
        if sockets:
            await asyncio.gather(*(self._safe_close(ws) for ws in sockets), return_exceptions=True)

    def _players_list(self) -> list[dict[str, Any]]:
        ordered = sorted(self._clients.values(), key=lambda c: c.slot)
        result: list[dict[str, Any]] = []
        for c in ordered:
            slot_info = protocol.PLAYER_SLOTS[c.slot]
            result.append(
                {
                    "player_id": c.player_id,
                    "username": c.username,
                    "slot": c.slot,
                    "is_host": c.is_host,
                    "shape": slot_info["shape"],
                    "color_name": slot_info["color_name"],
                    "rgb": list(slot_info["rgb"]),
                }
            )
        return result

    def _lobby_payload(self) -> dict[str, Any]:
        room_code, _ws_url, tunnel_active = self._snapshot_tunnel_state()
        return {
            "type": "LOBBY_STATE",
            "room_code": room_code,
            "local_room_code": "",
            "tunnel_active": tunnel_active,
            "players": self._players_list(),
            "settings": dict(self.settings),
            "dev_mode": self.dev_mode,
        }

    def _broadcast_lobby_if_idle(self) -> None:
        if not self._stopping and self.state == "LOBBY":
            self._broadcast_json(self._lobby_payload())

    def _session_dc_open(self, session: _ClientSession) -> bool:
        dc = session.rtc_dc
        return dc is not None and getattr(dc, "readyState", None) == "open"

    def _session_fast_dc_open(self, session: _ClientSession) -> bool:
        dc = session.rtc_fast_dc
        return dc is not None and getattr(dc, "readyState", None) == "open"

    async def _close_session_rtc(self, session: _ClientSession) -> None:
        dc = session.rtc_dc
        fast_dc = session.rtc_fast_dc
        pc = session.rtc_pc
        session.rtc_dc = None
        session.rtc_fast_dc = None
        session.rtc_pc = None
        session.rtc_remote_desc_set = False
        session.rtc_pending_ice.clear()
        for ch in (fast_dc, dc):
            if ch is not None:
                try:
                    ch.close()
                except Exception:
                    pass
        if pc is not None:
            try:
                await pc.close()
            except Exception:
                pass

    def _broadcast_json(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        raw = protocol.encode_packet(payload)
        is_fast = payload.get("type") in protocol.FAST_CHANNEL_TYPES
        local_sockets: list[ServerConnection] = []
        relay_cids: list[str] = []
        for ws, session in list(self._clients.items()):
            if is_fast and self._session_fast_dc_open(session):
                try:
                    session.rtc_fast_dc.send(raw)
                    continue
                except Exception:
                    session.rtc_fast_dc = None
            if self._session_dc_open(session):
                try:
                    session.rtc_dc.send(raw)
                    continue
                except Exception:
                    session.rtc_dc = None
            if isinstance(ws, _RelayPeerConnection):
                relay_cids.append(ws.cid)
            else:
                local_sockets.append(ws)
        if local_sockets:
            broadcast(local_sockets, raw)
        if relay_cids and self._relay_ws is not None:
            droppable = payload.get("type") == "STATE_UPDATE"
            self._enqueue_relay_envelope(
                {"relay": "broadcast", "cids": relay_cids, "data": raw},
                droppable=droppable,
            )

    async def _send_json(self, ws: ServerConnection | _RelayPeerConnection, payload: dict[str, Any]) -> None:
        try:
            await ws.send(protocol.encode_packet(payload))
        except (ConnectionClosed, OSError):
            pass

    async def _send_session_json(self, session: _ClientSession, payload: dict[str, Any]) -> None:
        raw = protocol.encode_packet(payload)
        is_fast = payload.get("type") in protocol.FAST_CHANNEL_TYPES
        if is_fast and self._session_fast_dc_open(session):
            try:
                session.rtc_fast_dc.send(raw)
                return
            except Exception:
                session.rtc_fast_dc = None
        if self._session_dc_open(session):
            try:
                session.rtc_dc.send(raw)
                return
            except Exception:
                session.rtc_dc = None
        try:
            await session.ws.send(raw)
        except (ConnectionClosed, OSError):
            pass

    async def _on_dc_message(self, session: _ClientSession, raw: str | bytes) -> None:
        if self._stopping or self._clients.get(session.ws) is not session:
            return
        raw_bytes = raw.encode("utf-8", errors="ignore") if isinstance(raw, str) else bytes(raw)
        if len(raw_bytes) > protocol.MAX_PACKET_BYTES:
            await self._send_session_json(
                session,
                protocol.make_error_packet("PAYLOAD_TOO_LARGE", f"Packet exceeds {protocol.MAX_PACKET_BYTES} byte limit."),
            )
            return
        now = time.monotonic()
        if now - session.window_start >= 1.0:
            session.window_start = now
            session.frame_count = 0
        session.frame_count += 1
        if session.frame_count > _MAX_CLIENT_FRAMES_PER_SEC:
            await self._send_session_json(session, protocol.make_error_packet("RATE_LIMITED", "Message rate limit exceeded."))
            await self._close_session_rtc(session)
            return
        await self._on_client_frame(session, raw)

    async def _handle_rtc_offer(self, session: _ClientSession, sdp: str, sdp_type: str) -> None:
        if not HAS_WEBRTC or self._stopping or self._clients.get(session.ws) is not session:
            return
        # Close any prior peer connection while preserving any trickle ICE candidates that arrived early.
        prev_dc = session.rtc_dc
        prev_fast_dc = session.rtc_fast_dc
        prev_pc = session.rtc_pc
        session.rtc_dc = None
        session.rtc_fast_dc = None
        session.rtc_pc = None
        session.rtc_remote_desc_set = False
        for ch in (prev_fast_dc, prev_dc):
            if ch is not None:
                try:
                    ch.close()
                except Exception:
                    pass
        if prev_pc is not None:
            try:
                await prev_pc.close()
            except Exception:
                pass

        pc: Any = None
        try:
            config = RTCConfiguration(iceServers=[RTCIceServer(urls=u) for u in _WEBRTC_STUN_URLS])
            pc = RTCPeerConnection(configuration=config)
            session.rtc_pc = pc

            @pc.on("datachannel")
            def _on_datachannel(channel: Any) -> None:
                label = getattr(channel, "label", "")
                if label not in ("maze-battle", "maze-fast"):
                    return
                is_fast_ch = label == "maze-fast"
                if getattr(channel, "readyState", None) == "open":
                    if is_fast_ch:
                        session.rtc_fast_dc = channel
                    else:
                        session.rtc_dc = channel

                @channel.on("open")
                def _on_open() -> None:
                    if self._clients.get(session.ws) is session and session.rtc_pc is pc:
                        if is_fast_ch:
                            session.rtc_fast_dc = channel
                        else:
                            session.rtc_dc = channel

                @channel.on("close")
                def _on_close() -> None:
                    if is_fast_ch:
                        if session.rtc_fast_dc is channel:
                            session.rtc_fast_dc = None
                    else:
                        if session.rtc_dc is channel:
                            session.rtc_dc = None

                @channel.on("message")
                def _on_message(message: str | bytes) -> None:
                    if self._loop is not None and not self._stopping:
                        asyncio.create_task(self._on_dc_message(session, message))

            @pc.on("connectionstatechange")
            def _on_state_change() -> None:
                if getattr(pc, "connectionState", "") in ("failed", "closed", "disconnected"):
                    if session.rtc_pc is pc:
                        session.rtc_dc = None
                        session.rtc_fast_dc = None

            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=sdp_type or "offer"))
            if self._stopping or self._clients.get(session.ws) is not session or session.rtc_pc is not pc:
                await pc.close()
                return

            session.rtc_remote_desc_set = True
            pending_ice = session.rtc_pending_ice[:]
            session.rtc_pending_ice.clear()
            for ice_pkt in pending_ice:
                await self._handle_rtc_ice(session, ice_pkt)

            gathered = asyncio.Event()

            @pc.on("icegatheringstatechange")
            def _on_gather() -> None:
                if getattr(pc, "iceGatheringState", "") == "complete":
                    gathered.set()

            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)

            if getattr(pc, "iceGatheringState", "complete") != "complete":
                try:
                    await asyncio.wait_for(gathered.wait(), timeout=_WEBRTC_GATHER_TIMEOUT_SEC)
                except asyncio.TimeoutError:
                    pass

            if self._stopping or self._clients.get(session.ws) is not session or session.rtc_pc is not pc:
                await pc.close()
                return

            local_desc = pc.localDescription
            if local_desc is not None and local_desc.sdp:
                await self._send_json(
                    session.ws,
                    {
                        "type": protocol.RTC_ANSWER,
                        "sdp": local_desc.sdp,
                        "sdp_type": local_desc.type,
                    },
                )
        except Exception:
            if session.rtc_pc is pc:
                await self._close_session_rtc(session)
            elif pc is not None:
                try:
                    await pc.close()
                except Exception:
                    pass

    async def _handle_rtc_ice(self, session: _ClientSession, pkt: dict[str, Any]) -> None:
        if not HAS_WEBRTC:
            return
        if (not session.rtc_remote_desc_set) or session.rtc_pc is None:
            if len(session.rtc_pending_ice) < _MAX_PENDING_RTC_ICE:
                session.rtc_pending_ice.append(dict(pkt))
            return
        cand_raw = pkt.get("candidate")
        if not isinstance(cand_raw, str) or not cand_raw.strip():
            return
        try:
            cand_sdp = cand_raw[len("candidate:"):] if cand_raw.startswith("candidate:") else cand_raw
            cand = candidate_from_sdp(cand_sdp)
            cand.sdpMid = pkt.get("sdpMid")
            cand.sdpMLineIndex = pkt.get("sdpMLineIndex")
            await session.rtc_pc.addIceCandidate(cand)
        except Exception:
            pass

    async def _safe_close(self, ws: ServerConnection | ClientConnection | _RelayPeerConnection) -> None:
        try:
            await ws.close()
        except Exception:
            pass

    async def _authenticate_client(
        self,
        ws: ServerConnection | _RelayPeerConnection,
        raw_first: str | bytes,
    ) -> _ClientSession | None:
        try:
            first_pkt = protocol.parse_packet(raw_first, protocol.ALLOWED_CLIENT_TYPES)
        except protocol.ProtocolError:
            await self._send_json(ws, protocol.make_error_packet("AUTH_FAILED", "Invalid Room Code token."))
            await self._safe_close(ws)
            return None

        if first_pkt.get("type") != "JOIN" or not protocol.verify_room_token(self.token, first_pkt.get("token", "")):
            await self._send_json(ws, protocol.make_error_packet("AUTH_FAILED", "Invalid Room Code token."))
            await self._safe_close(ws)
            return None

        if self.state != "LOBBY":
            await self._send_json(ws, protocol.make_error_packet("GAME_IN_PROGRESS", "Room is not currently accepting new players."))
            await self._safe_close(ws)
            return None

        cap = protocol.max_players_for_gamemode(self.settings["gamemode"])
        if len(self._clients) >= cap:
            mode_suffix = " for Tiles Coloring" if self.settings["gamemode"] == protocol.MODE_TILES else ""
            await self._send_json(
                ws,
                protocol.make_error_packet("ROOM_FULL", f"Room is full (maximum {cap} players{mode_suffix})."),
            )
            await self._safe_close(ws)
            return None

        username = protocol.sanitize_username(first_pkt["username"])
        used_slots = {c.slot for c in self._clients.values()}
        slot = next(s for s in range(protocol.MAX_PLAYERS) if s not in used_slots)
        self._next_player_seq += 1
        pid = f"p{self._next_player_seq}"

        # SECURITY INVARIANT: Relay peers can NEVER claim is_host, even if they supply host_secret.
        is_relay = bool(getattr(ws, "is_relay", False))
        has_host = any(c.is_host for c in self._clients.values())
        provided_secret = first_pkt.get("host_secret", "")
        is_host = (
            (not is_relay)
            and (not has_host)
            and isinstance(provided_secret, str)
            and bool(provided_secret)
            and hmac.compare_digest(self._host_secret.encode("utf-8"), provided_secret.encode("utf-8"))
        )

        session = _ClientSession(ws=ws, player_id=pid, username=username, slot=slot, is_host=is_host)
        self._clients[ws] = session

        lobby_pkt = self._lobby_payload()
        welcome_pkt = {
            "type": "WELCOME",
            "player_id": pid,
            "slot": slot,
            "is_host": is_host,
            "room_code": lobby_pkt["room_code"],
            "local_room_code": self.local_room_code if is_host else "",
            "webrtc": HAS_WEBRTC,
            "lobby": lobby_pkt,
        }
        await self._send_json(ws, welcome_pkt)
        self._broadcast_json(lobby_pkt)
        return session

    async def _handle_client(self, ws: ServerConnection) -> None:
        if self._active_sockets >= _MAX_CONCURRENT_SOCKETS:
            await self._safe_close(ws)
            return
        self._active_sockets += 1
        try:
            try:
                raw_first = await asyncio.wait_for(ws.recv(), timeout=_HANDSHAKE_TIMEOUT_SEC)
            except (asyncio.TimeoutError, ConnectionClosed, OSError):
                await self._safe_close(ws)
                return

            session = await self._authenticate_client(ws, raw_first)
            if session is None:
                return

            try:
                async for raw in ws:
                    if self._stopping:
                        break
                    now = time.monotonic()
                    if now - session.window_start >= 1.0:
                        session.window_start = now
                        session.frame_count = 0
                    session.frame_count += 1
                    if session.frame_count > _MAX_CLIENT_FRAMES_PER_SEC:
                        await self._send_json(ws, protocol.make_error_packet("RATE_LIMITED", "Message rate limit exceeded."))
                        await self._safe_close(ws)
                        break
                    await self._on_client_frame(session, raw)
            except (ConnectionClosed, OSError):
                pass
            finally:
                await self._on_client_disconnect(ws)
        finally:
            self._active_sockets = max(0, self._active_sockets - 1)

    async def _on_client_frame(self, session: _ClientSession, raw: str | bytes) -> None:
        try:
            pkt = protocol.parse_packet(raw, protocol.ALLOWED_CLIENT_TYPES)
        except protocol.ProtocolError as exc:
            await self._send_json(session.ws, protocol.make_error_packet(exc.code, exc.message))
            return

        pkt_type = pkt["type"]

        if pkt_type == protocol.PING:
            pong: dict[str, Any] = {"type": protocol.PONG}
            if "t" in pkt:
                pong["t"] = pkt.get("t")
            if "ts" in pkt:
                pong["ts"] = pkt.get("ts")
            await self._send_session_json(session, pong)
            return

        if pkt_type == protocol.RTC_OFFER:
            if HAS_WEBRTC and not session.is_host:
                sdp = pkt.get("sdp")
                if isinstance(sdp, str) and sdp.strip():
                    asyncio.create_task(
                        self._handle_rtc_offer(session, sdp, str(pkt.get("sdp_type", "offer")))
                    )
            return

        if pkt_type == protocol.RTC_ICE:
            if HAS_WEBRTC and not session.is_host:
                await self._handle_rtc_ice(session, pkt)
            return

        if pkt_type == "UPDATE_SETTINGS":
            if not session.is_host:
                await self._send_json(session.ws, protocol.make_error_packet("FORBIDDEN", "Only the host may update settings."))
                return
            if self.state != "LOBBY":
                await self._send_json(session.ws, protocol.make_error_packet("GAME_IN_PROGRESS", "Cannot update settings outside the room lobby."))
                return
            effective_dev = self.dev_mode or bool(pkt.get("dev_mode"))
            try:
                validated = protocol.validate_lobby_settings(pkt["settings"], dev_mode=effective_dev)
            except protocol.ProtocolError as exc:
                await self._send_json(session.ws, protocol.make_error_packet(exc.code, exc.message))
                return
            new_cap = protocol.max_players_for_gamemode(validated["gamemode"])
            if len(self._clients) > new_cap:
                await self._send_json(
                    session.ws,
                    protocol.make_error_packet(
                        "VALIDATION_ERROR",
                        f"Tiles Coloring supports at most {new_cap} players (currently {len(self._clients)} in lobby).",
                    ),
                )
                return
            if pkt.get("dev_mode"):
                self.dev_mode = True
            # Re-seat any connected players holding slots >= new_cap into open slots 0..new_cap-1
            used_low = {c.slot for c in self._clients.values() if c.slot < new_cap}
            for c in sorted(self._clients.values(), key=lambda item: item.slot):
                if c.slot >= new_cap:
                    free_slot = next((s for s in range(new_cap) if s not in used_low), c.slot)
                    used_low.add(free_slot)
                    c.slot = free_slot
            self.settings = validated
            self.state = "LOBBY"
            self._broadcast_json(self._lobby_payload())
            return

        if pkt_type == "START_GAME":
            if not session.is_host:
                await self._send_json(session.ws, protocol.make_error_packet("FORBIDDEN", "Only the host may start the match."))
                return
            if self.state == "IN_GAME":
                await self._send_json(session.ws, protocol.make_error_packet("GAME_IN_PROGRESS", "Match is already active."))
                return
            if not protocol.is_playable_gamemode(self.settings["gamemode"]):
                await self._send_json(
                    session.ws,
                    protocol.make_error_packet("MODE_UNAVAILABLE", "Selected gamemode is coming soon and not playable yet."),
                )
                return
            min_p = protocol.min_players_for_gamemode(self.settings["gamemode"])
            cap = protocol.max_players_for_gamemode(self.settings["gamemode"])
            if not (min_p <= len(self._clients) <= cap):
                await self._send_json(
                    session.ws,
                    protocol.make_error_packet(
                        "NEED_MORE_PLAYERS",
                        f"{min_p} to {cap} connected players are required to start.",
                    ),
                )
                return
            self._start_match()
            return

        if pkt_type == "RETURN_LOBBY":
            if not session.is_host:
                await self._send_json(session.ws, protocol.make_error_packet("FORBIDDEN", "Only the host may return to lobby."))
                return
            self._cancel_tick_task()
            self.match = None
            self.state = "LOBBY"
            self._broadcast_json(self._lobby_payload())
            self._flush_pending_tunnel_lost_notice()
            return

        if pkt_type == "ABORT_GAME":
            if not session.is_host:
                await self._send_json(session.ws, protocol.make_error_packet("FORBIDDEN", "Only the host may abort the match."))
                return
            if self.state != "IN_GAME":
                await self._send_json(session.ws, protocol.make_error_packet("VALIDATION_ERROR", "No active match to abort."))
                return
            self._cancel_tick_task()
            self.match = None
            self.state = "LOBBY"
            self._broadcast_json(self._lobby_payload())
            self._flush_pending_tunnel_lost_notice()
            return

        if pkt_type == "MOVE":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            p_map = getattr(self.match, "_players_by_id", None)
            p_obj = p_map.get(session.player_id) if isinstance(p_map, dict) else None
            before_xy = (p_obj.x, p_obj.y) if p_obj is not None else None
            before_seq = getattr(p_obj, "last_move_seq", 0) if p_obj is not None else 0
            seq = pkt.get("seq")
            try:
                events = self.match.apply_move(
                    session.player_id, pkt["direction"], enforce_cooldown=True, seq=seq
                )
            except TypeError:
                try:
                    events = self.match.apply_move(
                        session.player_id, pkt["direction"], enforce_cooldown=True
                    )
                except TypeError:
                    events = self.match.apply_move(session.player_id, pkt["direction"])
            after_xy = (p_obj.x, p_obj.y) if p_obj is not None else object()
            after_seq = getattr(p_obj, "last_move_seq", 0) if p_obj is not None else 0
            finished = self.match is not None and self.match.finished
            if events or before_xy != after_xy or before_seq != after_seq or finished:
                self._mark_state_dirty(events, force=finished)
            if finished:
                self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == protocol.MOVE_POS:
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if not hasattr(self.match, "apply_move_pos"):
                return
            p_map = getattr(self.match, "_players_by_id", None)
            p_obj = p_map.get(session.player_id) if isinstance(p_map, dict) else None
            before_xy = (p_obj.x, p_obj.y) if p_obj is not None else None
            before_seq = getattr(p_obj, "last_move_seq", 0) if p_obj is not None else 0
            events = self.match.apply_move_pos(
                session.player_id,
                pkt["x"],
                pkt["y"],
                pkt["seq"],
                steps=pkt.get("steps"),
            )
            after_xy = (p_obj.x, p_obj.y) if p_obj is not None else object()
            after_seq = getattr(p_obj, "last_move_seq", 0) if p_obj is not None else 0
            finished = self.match is not None and self.match.finished
            if events or before_xy != after_xy or before_seq != after_seq or finished:
                self._mark_state_dirty(events, force=finished)
            if finished:
                self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == "AIM":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            # Coalesced: update authoritative aim_dir without triggering an immediate full STATE_UPDATE.
            if hasattr(self.match, "apply_aim"):
                self.match.apply_aim(session.player_id, pkt["direction"])
            return

        if pkt_type == "SHOOT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_shoot"):
                try:
                    events = self.match.apply_shoot(
                        session.player_id,
                        pkt.get("direction"),
                        shooter_x=pkt.get("x"),
                        shooter_y=pkt.get("y"),
                        target_unit_id=pkt.get("target_unit_id"),
                    )
                except TypeError:
                    events = self.match.apply_shoot(session.player_id, pkt.get("direction"))
                finished = self.match is not None and self.match.finished
                if events or finished:
                    self._mark_state_dirty(events, force=finished)
                if finished:
                    self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == "USE_MEDKIT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_use_medkit"):
                events = self.match.apply_use_medkit(session.player_id)
                if events:
                    self._mark_state_dirty(events)
            return

        if pkt_type == "BUY_ALLY_UNIT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_buy_ally_unit"):
                events = self.match.apply_buy_ally_unit(session.player_id)
                finished = self.match is not None and self.match.finished
                if events or finished:
                    self._mark_state_dirty(events, force=finished)
                if finished:
                    self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == "REVIVE":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_revive"):
                events = self.match.apply_revive(session.player_id)
                finished = self.match is not None and self.match.finished
                if events or finished:
                    self._mark_state_dirty(events, force=finished)
                if finished:
                    self._finish_active_match(broadcast_game_over=True)

    def _start_match(self) -> None:
        self._cancel_tick_task()
        players = self._players_list()
        if self._match_factory is not None:
            match = self._match_factory(dict(self.settings), players)
        elif self.settings["gamemode"] == protocol.MODE_GROUND:
            import ground_defense_engine

            match = ground_defense_engine.GroundDefenseMatch(
                dict(self.settings),
                players,
                countdown_sec=protocol.COUNTDOWN_SEC,
            )
        else:
            import maze_engine

            match = maze_engine.MazeMatch(
                dict(self.settings),
                players,
                countdown_sec=protocol.COUNTDOWN_SEC,
            )

        self.match = match
        self.state = "IN_GAME"
        self._state_seq = 0
        init_payload = match.get_initial_payload()
        if isinstance(init_payload.get("state"), dict):
            self._state_seq += 1
            init_payload["state"]["state_seq"] = self._state_seq
            self._attach_dev_stats(init_payload["state"])
        self._broadcast_json(init_payload)
        self._last_state_broadcast = time.monotonic()
        self._tick_task = asyncio.create_task(self._tick_loop())

    def _attach_dev_stats(self, state_payload: dict[str, Any]) -> dict[str, Any]:
        if self.dev_mode and self.match is not None and hasattr(self.match, "get_dev_stats_payload"):
            state_payload["dev_stats"] = self.match.get_dev_stats_payload()
        return state_payload

    def _mark_state_dirty(self, events: list[dict[str, Any]] | None = None, force: bool = False) -> None:
        if self.match is None:
            return
        if events:
            self._pending_state_events.extend(events)
        self._state_dirty = True
        self._flush_state_if_dirty(time.monotonic(), force=force)

    def _flush_state_if_dirty(self, now: float | None = None, force: bool = False) -> bool:
        if self.match is None:
            self._state_dirty = False
            self._pending_state_events.clear()
            return False
        if not self._state_dirty and not force:
            return False
        cur = time.monotonic() if now is None else float(now)
        elapsed = cur - self._last_state_broadcast
        if force or elapsed >= _MIN_STATE_BROADCAST_INTERVAL_SEC:
            self._cancel_flush_task(clear_pending=False)
            events = self._pending_state_events
            self._pending_state_events = []
            self._state_dirty = False
            self._last_state_broadcast = cur
            self._state_seq += 1
            state_payload = self.match.get_state_payload(events)
            state_payload["state_seq"] = self._state_seq
            self._attach_dev_stats(state_payload)
            self._broadcast_json(state_payload)
            return True
        if self._flush_task is None or self._flush_task.done():
            delay = max(0.001, _MIN_STATE_BROADCAST_INTERVAL_SEC - elapsed)
            self._flush_task = asyncio.create_task(self._delayed_flush_state(delay))
        return False

    async def _delayed_flush_state(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        finally:
            if self._flush_task is asyncio.current_task():
                self._flush_task = None
        if self._stopping or self.state != "IN_GAME" or self.match is None:
            return
        self._flush_state_if_dirty(time.monotonic(), force=False)

    def _broadcast_state(self, events: list[dict[str, Any]] | None = None) -> None:
        self._mark_state_dirty(events, force=True)

    def _finish_active_match(self, broadcast_game_over: bool) -> None:
        if self.state != "IN_GAME" or self.match is None:
            return
        over_payload = self.match.get_game_over_payload() if broadcast_game_over else None
        self.match = None
        self.state = "POST_GAME" if broadcast_game_over and self._clients else "LOBBY"
        self._cancel_tick_task()
        if over_payload is not None:
            self._broadcast_json(over_payload)

    def _cancel_flush_task(self, clear_pending: bool = True) -> None:
        task = self._flush_task
        self._flush_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        if clear_pending:
            self._state_dirty = False
            self._pending_state_events.clear()

    def _cancel_tick_task(self) -> None:
        self._cancel_flush_task(clear_pending=True)
        task = self._tick_task
        self._tick_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _tick_loop(self) -> None:
        try:
            while not self._stopping and self.state == "IN_GAME" and self.match is not None:
                await asyncio.sleep(_TICK_INTERVAL_SEC)
                if self._stopping or self.state != "IN_GAME" or self.match is None:
                    break
                events = self.match.tick()
                now = time.monotonic()
                finished = self.match.finished
                if events:
                    self._pending_state_events.extend(events)
                    self._state_dirty = True
                heartbeat_due = (now - self._last_state_broadcast) >= _HEARTBEAT_INTERVAL_SEC
                if finished or heartbeat_due:
                    self._state_dirty = True
                    self._flush_state_if_dirty(now, force=True)
                elif self._state_dirty:
                    self._flush_state_if_dirty(now, force=False)
                if finished:
                    self._finish_active_match(broadcast_game_over=True)
                    break
        except asyncio.CancelledError:
            return

    async def _on_client_disconnect(self, ws: ServerConnection | _RelayPeerConnection) -> None:
        removed = self._clients.pop(ws, None)
        if removed is None:
            return
        await self._close_session_rtc(removed)
        if self._stopping:
            return

        # Never promote remote guests to host; if the local host leaves, close the room cleanly.
        if removed.is_host:
            self._cancel_tick_task()
            self.match = None
            self.state = "LOBBY"
            guest_sessions = list(self._clients.values())
            guests = list(self._clients.keys())
            self._clients.clear()
            if guest_sessions:
                await asyncio.gather(*(self._close_session_rtc(s) for s in guest_sessions), return_exceptions=True)
            for g in guests:
                if isinstance(g, _RelayPeerConnection):
                    self._remove_relay_peer(g)
            if guests:
                await asyncio.gather(*(self._safe_close(g) for g in guests), return_exceptions=True)
            return

        if self.state == "LOBBY":
            self._broadcast_json(self._lobby_payload())
            return

        if self.state == "IN_GAME" and self.match is not None:
            if hasattr(self.match, "remove_player"):
                self.match.remove_player(removed.player_id)

            if len(self._clients) < 1:
                self._finish_active_match(broadcast_game_over=False)
                return

            gm = getattr(self.match, "gamemode", self.settings.get("gamemode"))
            if not self.match.finished and len(self._clients) < protocol.MIN_PLAYERS and gm == protocol.MODE_TILES:
                self.match.finished = True
                self.match.finish_reason = "OPPONENT_LEFT"

            self._mark_state_dirty([], force=bool(self.match.finished))
            if self.match.finished:
                self._finish_active_match(broadcast_game_over=True)
