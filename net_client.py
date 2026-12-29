"""Thread-safe asyncio WebSocket client bridge for the pygame UI thread.

Official documentation reference (ao-plan-source verified for Python 3.12.3 / websockets 17.4):
- websockets asyncio client API (`connect`, `ClientConnection`):
  https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import urllib.parse
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

import protocol

# 1 MB incoming frame cap on client so 100x100 GAME_START wall grids pass cleanly.
CLIENT_MAX_FRAME_BYTES = 1_048_576


def _parse_server_packet(raw: str | bytes) -> dict[str, Any]:
    raw_bytes = raw.encode("utf-8", errors="strict") if isinstance(raw, str) else bytes(raw)
    if len(raw_bytes) > CLIENT_MAX_FRAME_BYTES:
        raise protocol.ProtocolError("PAYLOAD_TOO_LARGE", "Server frame exceeded 1 MB safety limit.")
    try:
        data = json.loads(raw_bytes.decode("utf-8"), parse_constant=protocol._reject_json_constant)
    except protocol.ProtocolError:
        raise
    except Exception as exc:
        raise protocol.ProtocolError("VALIDATION_ERROR", "Malformed JSON received from server.") from exc
    if not isinstance(data, dict) or data.get("type") not in protocol.ALLOWED_SERVER_TYPES:
        raise protocol.ProtocolError("VALIDATION_ERROR", f"Unexpected server packet type: {data!r}")

    if data["type"] == "GAME_START":
        n = data.get("grid_size")
        walls = data.get("walls")
        if not isinstance(n, int) or isinstance(n, bool) or not (10 <= n <= 100):
            raise protocol.ProtocolError("VALIDATION_ERROR", "Server sent out-of-range grid_size.")
        if not isinstance(walls, list) or len(walls) != n or any(not isinstance(r, list) or len(r) != n for r in walls):
            raise protocol.ProtocolError("VALIDATION_ERROR", "Server sent malformed walls matrix.")
    return data


class GameClient:
    """Non-blocking thread-safe wrapper around an asyncio WebSocket client session."""

    def __init__(self) -> None:
        self.player_id: str | None = None
        self.slot: int | None = None
        self.is_host: bool = False
        self.room_code: str = ""
        self.local_room_code: str = ""
        self.connected: bool = False

        self._incoming: queue.Queue[dict[str, Any]] = queue.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._outbox: asyncio.Queue[str | None] | None = None
        self._ws: ClientConnection | None = None
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._lock = threading.Lock()

    def connect(
        self,
        room_code_or_ws_url: str,
        username: str,
        token: str | None = None,
        timeout: float = 10.0,
        host_secret: str | None = None,
    ) -> dict[str, Any]:
        """Connect to a host, complete JOIN/WELCOME handshake, and return the WELCOME payload."""
        if self._thread is not None:
            self.close()

        clean_username = protocol.sanitize_username(username)
        target = (room_code_or_ws_url or "").strip()

        if token is None:
            decoded = protocol.decode_room_code(target)
            ws_url = decoded["ws_url"]
            clean_token = decoded["token"]
        elif target.lower().startswith(("ws://", "wss://")):
            ws_url = target
            clean_token = token.strip().upper()
        else:
            decoded = protocol.decode_room_code(target)
            ws_url = decoded["ws_url"]
            clean_token = token.strip().upper()

        with self._lock:
            self._closed = False
            self.connected = False
            self._incoming = queue.Queue()

        handshake_evt = threading.Event()
        handshake_box: dict[str, Any] = {}

        self._thread = threading.Thread(
            target=self._run_loop,
            args=(ws_url, clean_username, clean_token, host_secret, timeout, handshake_evt, handshake_box),
            name="MazeBattleClientLoop",
            daemon=True,
        )
        self._thread.start()

        if not handshake_evt.wait(timeout=max(1.0, timeout) + 2.0):
            self.close()
            raise protocol.ProtocolError("CONNECTION_TIMEOUT", "Timed out waiting for host response.")

        if "error" in handshake_box:
            err = handshake_box["error"]
            self.close()
            raise err

        return handshake_box["welcome"]

    def send_move(self, direction: str) -> None:
        if direction not in protocol.DIRECTIONS:
            raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid move direction: {direction!r}")
        self._enqueue({"type": "MOVE", "direction": direction})

    def send_aim(self, direction: str) -> None:
        if direction not in protocol.DIRECTIONS:
            raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid aim direction: {direction!r}")
        self._enqueue({"type": "AIM", "direction": direction})

    def send_shoot(self, direction: str | None = None) -> None:
        pkt: dict[str, Any] = {"type": "SHOOT"}
        if direction is not None:
            if direction not in protocol.DIRECTIONS:
                raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid shoot direction: {direction!r}")
            pkt["direction"] = direction
        self._enqueue(pkt)

    def send_use_medkit(self) -> None:
        self._enqueue({"type": "USE_MEDKIT"})

    def send_buy_ally_unit(self) -> None:
        self._enqueue({"type": "BUY_ALLY_UNIT"})

    def send_revive(self) -> None:
        self._enqueue({"type": "REVIVE"})

    def send_update_settings(self, settings: dict[str, Any], dev_mode: bool = False) -> None:
        self._enqueue({"type": "UPDATE_SETTINGS", "settings": settings, "dev_mode": bool(dev_mode)})

    def send_start_game(self) -> None:
        self._enqueue({"type": "START_GAME"})

    def send_return_lobby(self) -> None:
        self._enqueue({"type": "RETURN_LOBBY"})

    def send_abort_game(self) -> None:
        self._enqueue({"type": "ABORT_GAME"})

    def poll_events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        while True:
            try:
                events.append(self._incoming.get_nowait())
            except queue.Empty:
                break
        return events

    def close(self) -> None:
        """Idempotently close the WebSocket connection and stop the background thread."""
        with self._lock:
            if self._closed and self._thread is None:
                return
            self._closed = True
            self.connected = False
            loop = self._loop
            outbox = self._outbox
            thread = self._thread
            self._thread = None

        if loop is not None and outbox is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(outbox.put_nowait, None)
            except RuntimeError:
                pass

        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2.5)

    def _enqueue(self, packet: dict[str, Any]) -> None:
        encoded = protocol.encode_packet(packet)
        if len(encoded.encode("utf-8")) > protocol.MAX_PACKET_BYTES:
            raise protocol.ProtocolError("PAYLOAD_TOO_LARGE", "Client packet exceeds 4 KB limit.")
        loop = self._loop
        outbox = self._outbox
        if self._closed or not self.connected or loop is None or outbox is None or not loop.is_running():
            return
        try:
            loop.call_soon_threadsafe(outbox.put_nowait, encoded)
        except RuntimeError:
            pass

    def _run_loop(
        self,
        ws_url: str,
        username: str,
        token: str,
        host_secret: str | None,
        timeout: float,
        handshake_evt: threading.Event,
        handshake_box: dict[str, Any],
    ) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(
                self._session_async(ws_url, username, token, host_secret, timeout, handshake_evt, handshake_box)
            )
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _session_async(
        self,
        ws_url: str,
        username: str,
        token: str,
        host_secret: str | None,
        timeout: float,
        handshake_evt: threading.Event,
        handshake_box: dict[str, Any],
    ) -> None:
        outbox: asyncio.Queue[str | None] = asyncio.Queue()
        self._outbox = outbox
        hostname = (urllib.parse.urlparse(ws_url).hostname or "").lower()
        is_loopback = hostname in ("127.0.0.1", "localhost", "::1")
        proxy_opt: bool | None = None if is_loopback else True

        # websockets 17.4 asyncio client:
        # Source: https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html#websockets.asyncio.client.connect
        try:
            async with connect(
                ws_url,
                max_size=CLIENT_MAX_FRAME_BYTES,
                ping_interval=15,
                ping_timeout=15,
                open_timeout=max(1.0, timeout),
                close_timeout=2,
                proxy=proxy_opt,
            ) as ws:
                self._ws = ws
                join_payload: dict[str, Any] = {
                    "type": "JOIN",
                    "username": username,
                    "token": token,
                    "version": protocol.PROTOCOL_VERSION,
                }
                if host_secret:
                    join_payload["host_secret"] = host_secret
                join_frame = protocol.encode_packet(join_payload)
                await ws.send(join_frame)
                raw_reply = await asyncio.wait_for(ws.recv(), timeout=max(1.0, timeout))
                first_pkt = _parse_server_packet(raw_reply)

                if first_pkt["type"] == "ERROR":
                    err_obj = first_pkt.get("error") if isinstance(first_pkt.get("error"), dict) else {}
                    handshake_box["error"] = protocol.ProtocolError(
                        str(err_obj.get("code", "SERVER_ERROR")),
                        str(err_obj.get("message", "Rejected by host server.")),
                    )
                    handshake_evt.set()
                    return

                if first_pkt["type"] != "WELCOME":
                    handshake_box["error"] = protocol.ProtocolError(
                        "PROTOCOL_ERROR",
                        f"Expected WELCOME packet from host, received {first_pkt.get('type')!r}.",
                    )
                    handshake_evt.set()
                    return

                self.player_id = first_pkt.get("player_id")
                self.slot = first_pkt.get("slot")
                self.is_host = bool(first_pkt.get("is_host"))
                self.room_code = str(first_pkt.get("room_code", ""))
                self.local_room_code = str(first_pkt.get("local_room_code", ""))
                self.connected = True
                handshake_box["welcome"] = first_pkt
                handshake_evt.set()

                await asyncio.gather(
                    self._reader_loop(ws, outbox),
                    self._writer_loop(ws, outbox),
                )
        except protocol.ProtocolError as exc:
            if not handshake_evt.is_set():
                handshake_box["error"] = exc
                handshake_evt.set()
        except asyncio.TimeoutError as exc:
            if not handshake_evt.is_set():
                handshake_box["error"] = protocol.ProtocolError(
                    "CONNECTION_TIMEOUT", "Timed out connecting or authenticating with host."
                )
                handshake_evt.set()
            elif not self._closed:
                self._push_disconnected(str(exc) or "Connection timed out.")
        except (ConnectionClosed, WebSocketException, OSError) as exc:
            if not handshake_evt.is_set():
                handshake_box["error"] = protocol.ProtocolError(
                    "CONNECTION_FAILED", f"Unable to connect to room host: {exc}"
                )
                handshake_evt.set()
            elif not self._closed:
                self._push_disconnected(str(exc) or "Connection closed by host.")
        finally:
            self._ws = None
            self.connected = False
            if not handshake_evt.is_set():
                handshake_box["error"] = protocol.ProtocolError("CONNECTION_FAILED", "Connection closed unexpectedly.")
                handshake_evt.set()

    async def _reader_loop(self, ws: ClientConnection, outbox: asyncio.Queue[str | None]) -> None:
        disconnect_reason = "Connection closed by host."
        try:
            async for raw in ws:
                if self._closed:
                    break
                try:
                    pkt = _parse_server_packet(raw)
                except protocol.ProtocolError:
                    continue
                self._incoming.put(pkt)
        except ConnectionClosed as exc:
            disconnect_reason = exc.reason or f"Connection closed (code {exc.code})."
        except OSError as exc:
            disconnect_reason = str(exc) or "Network connection lost."
        finally:
            self.connected = False
            outbox.put_nowait(None)
            if not self._closed:
                self._push_disconnected(disconnect_reason)

    async def _writer_loop(self, ws: ClientConnection, outbox: asyncio.Queue[str | None]) -> None:
        while True:
            msg = await outbox.get()
            if msg is None:
                try:
                    await ws.close()
                except Exception:
                    pass
                return
            try:
                await ws.send(msg)
            except (ConnectionClosed, OSError):
                return

    def _push_disconnected(self, reason: str) -> None:
        self._incoming.put({"type": "DISCONNECTED", "reason": reason})
