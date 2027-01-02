"""Thread-safe asyncio WebSocket client bridge for the pygame UI thread.

Official documentation reference (ao-plan-source verified for Python 3.12.3 / websockets 17.4):
- websockets asyncio client API (`connect`, `ClientConnection`):
  https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import queue
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from websockets.asyncio.client import ClientConnection, connect, get_proxy
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.uri import parse_uri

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
_WEBRTC_UPGRADE_TIMEOUT_SEC = 6.0
_WEBRTC_GATHER_TIMEOUT_SEC = 2.5
_PING_INTERVAL_SEC = 2.0
_WS_KEEPALIVE_INTERVAL_SEC = 25.0
_RTC_DC_MAX_BUFFERED_BYTES = 65536
_CLIENT_OUTBOX_MAXSIZE = 128
_COALESCABLE_CLIENT_TYPES = frozenset({"AIM", protocol.MOVE_POS})

# 1 MB incoming frame cap on client so 100x100 GAME_START wall grids pass cleanly.
CLIENT_MAX_FRAME_BYTES = 1_048_576

_HOSTNAME_RE = re.compile(
    r"\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z"
)
_DOH_ENDPOINTS = (
    "https://1.1.1.1/dns-query",
    "https://dns.google/resolve",
    "https://dns.alidns.com/resolve",
)
_DOH_MAX_RESPONSE_BYTES = 65_536
_DOH_RETRY_BACKOFFS_SEC = (0.4, 0.7, 1.0)
_DNS_ERRNOS = frozenset(
    code
    for code in (
        11001,  # Windows WSAHOST_NOT_FOUND
        11002,  # Windows WSATRY_AGAIN
        11004,  # Windows WSANO_DATA
        getattr(socket, "EAI_NONAME", None),
        getattr(socket, "EAI_AGAIN", None),
        getattr(socket, "EAI_NODATA", None),
        getattr(socket, "EAI_FAIL", None),
    )
    if isinstance(code, int)
)


def _is_valid_dns_hostname(hostname: str) -> bool:
    """Return True only for strict public-style FQDN hostnames (never IP literals or localhost)."""
    if not isinstance(hostname, str):
        return False
    host = hostname.strip().rstrip(".").lower()
    if not host or len(host) > 253 or host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return bool(_HOSTNAME_RE.match(host))


def _is_dns_error(exc: BaseException) -> bool:
    """Detect OS getaddrinfo / DNS resolution failures across Windows and POSIX."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, socket.gaierror):
            return True
        if isinstance(cur, OSError) and getattr(cur, "errno", None) in _DNS_ERRNOS:
            return True
        cur = cur.__cause__
    return False


def _parse_doh_ips(payload: bytes | str | dict[str, Any], expected_version: int | None = None) -> list[str]:
    """Parse RFC 8484 / Google JSON DoH answers and return validated, deduplicated routable IP strings."""
    if isinstance(payload, (bytes, bytearray)):
        try:
            data = json.loads(bytes(payload).decode("utf-8", errors="strict"))
        except Exception:
            return []
    elif isinstance(payload, str):
        try:
            data = json.loads(payload)
        except Exception:
            return []
    elif isinstance(payload, dict):
        data = payload
    else:
        return []

    if not isinstance(data, dict) or data.get("Status") != 0:
        return []
    answers = data.get("Answer")
    if not isinstance(answers, list):
        return []

    results: list[str] = []
    seen: set[str] = set()
    for record in answers:
        if not isinstance(record, dict):
            continue
        rtype = record.get("type")
        if rtype == 1:
            record_version = 4
        elif rtype == 28:
            record_version = 6
        else:
            continue
        if expected_version is not None and record_version != expected_version:
            continue
        raw_ip = record.get("data")
        if not isinstance(raw_ip, str):
            continue
        try:
            ip_obj = ipaddress.ip_address(raw_ip.strip())
        except ValueError:
            continue
        if ip_obj.version != record_version:
            continue
        if (not ip_obj.is_global) or ip_obj.is_multicast or ip_obj.is_reserved:
            continue
        ip_str = str(ip_obj)
        if ip_str not in seen:
            seen.add(ip_str)
            results.append(ip_str)
    return results


def query_host_doh(hostname: str, timeout: float = 2.5) -> tuple[list[str], bool]:
    """Resolve a public FQDN via DNS-over-HTTPS (1.1.1.1, dns.google, then dns.alidns.com).

    Returns ``(ips, doh_reachable)`` where ``doh_reachable`` is True if at least one DoH
    endpoint returned a valid DNS JSON response (including NXDOMAIN / empty NOERROR).
    Tries IPv4 (A) records first, falling back to IPv6 (AAAA) only if no A records are returned.
    Uses stdlib urllib with strict default TLS certificate verification.
    """
    if not _is_valid_dns_hostname(hostname):
        return [], False
    clean_host = hostname.strip().rstrip(".").lower()
    deadline = time.monotonic() + max(0.3, float(timeout))
    ssl_ctx = ssl.create_default_context()
    quoted_host = urllib.parse.quote(clean_host, safe=".-")
    doh_reachable = False

    for rtype, version in (("A", 4), ("AAAA", 6)):
        for endpoint in _DOH_ENDPOINTS:
            remaining = deadline - time.monotonic()
            if remaining <= 0.15:
                return [], doh_reachable
            per_req_timeout = max(0.25, min(1.5, remaining))
            url = f"{endpoint}?name={quoted_host}&type={rtype}"
            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/dns-json",
                    "User-Agent": "MazeBattle-Client",
                },
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=per_req_timeout, context=ssl_ctx) as resp:
                    if getattr(resp, "status", 200) != 200:
                        continue
                    body = resp.read(_DOH_MAX_RESPONSE_BYTES)
            except (urllib.error.URLError, OSError, TimeoutError, ValueError):
                continue
            try:
                parsed_json = json.loads(body.decode("utf-8", errors="strict"))
            except Exception:
                continue
            if not isinstance(parsed_json, dict) or not isinstance(parsed_json.get("Status"), int):
                continue
            doh_reachable = True
            ips = _parse_doh_ips(parsed_json, expected_version=version)
            if ips:
                return ips, True
    return [], doh_reachable


def resolve_host_doh(hostname: str, timeout: float = 2.5) -> list[str]:
    """Resolve a public FQDN via DNS-over-HTTPS (1.1.1.1, dns.google, then dns.alidns.com)."""
    return query_host_doh(hostname, timeout=timeout)[0]


def _is_loopback_host(hostname: str) -> bool:
    return hostname in ("127.0.0.1", "localhost", "::1")


def _has_configured_proxy(ws_url: str, proxy_opt: bool | None) -> bool:
    if proxy_opt is None:
        return False
    try:
        return get_proxy(parse_uri(ws_url)) is not None
    except Exception:
        return True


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
        self.rtt_ms: float | None = None
        self.transport_mode: str = "RELAY"

        self._incoming: queue.Queue[dict[str, Any]] = queue.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._outbox: asyncio.Queue[str | None] | None = None
        self._ws: ClientConnection | None = None
        self._rtc_pc: Any = None
        self._rtc_dc: Any = None
        self._rtc_fast_dc: Any = None
        self._is_local_direct: bool = False
        self._rtc_answer_future: asyncio.Future[dict[str, Any]] | None = None
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._disconnected_pushed: bool = False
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

        is_relay_target = False
        if token is None:
            decoded = protocol.decode_room_code(target)
            ws_url = decoded["ws_url"]
            clean_token = decoded["token"]
            is_relay_target = decoded.get("kind") == "relay"
        elif target.lower().startswith(("ws://", "wss://")):
            ws_url = target
            clean_token = token.strip().upper()
        else:
            decoded = protocol.decode_room_code(target)
            ws_url = decoded["ws_url"]
            clean_token = token.strip().upper()
            is_relay_target = decoded.get("kind") == "relay"

        with self._lock:
            self._closed = False
            self._disconnected_pushed = False
            self.connected = False
            self.rtt_ms = None
            self.transport_mode = "RELAY"
            self._incoming = queue.Queue()

        handshake_evt = threading.Event()
        handshake_box: dict[str, Any] = {}

        self._thread = threading.Thread(
            target=self._run_loop,
            args=(ws_url, clean_username, clean_token, host_secret, is_relay_target, timeout, handshake_evt, handshake_box),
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

    def send_move(self, direction: str, seq: int | None = None) -> None:
        if direction not in protocol.DIRECTIONS:
            raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid move direction: {direction!r}")
        pkt: dict[str, Any] = {"type": "MOVE", "direction": direction}
        if seq is not None:
            pkt["seq"] = int(seq)
        self._enqueue(pkt)

    def send_move_pos(
        self,
        x: int,
        y: int,
        seq: int,
        steps: list[list[int]] | None = None,
    ) -> None:
        pkt: dict[str, Any] = {
            "type": protocol.MOVE_POS,
            "x": int(x),
            "y": int(y),
            "seq": int(seq),
        }
        if steps:
            pkt["steps"] = [[int(p[0]), int(p[1])] for p in steps[:16]]
        self._enqueue(pkt)

    def send_aim(self, direction: str) -> None:
        if direction not in protocol.DIRECTIONS:
            raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid aim direction: {direction!r}")
        self._enqueue({"type": "AIM", "direction": direction})

    def send_shoot(
        self,
        direction: str | None = None,
        x: int | None = None,
        y: int | None = None,
        target_unit_id: int | None = None,
    ) -> None:
        pkt: dict[str, Any] = {"type": "SHOOT"}
        if direction is not None:
            if direction not in protocol.DIRECTIONS:
                raise protocol.ProtocolError("VALIDATION_ERROR", f"Invalid shoot direction: {direction!r}")
            pkt["direction"] = direction
        if x is not None and y is not None:
            pkt["x"] = int(x)
            pkt["y"] = int(y)
        if target_unit_id is not None:
            pkt["target_unit_id"] = int(target_unit_id)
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

    def _put_outbox_coalesced(
        self,
        outbox: asyncio.Queue[str | None],
        encoded: str,
        pkt_type: str | None = None,
    ) -> None:
        if pkt_type in _COALESCABLE_CLIENT_TYPES or outbox.qsize() >= _CLIENT_OUTBOX_MAXSIZE:
            buffered: list[str | None] = []
            while True:
                try:
                    buffered.append(outbox.get_nowait())
                except asyncio.QueueEmpty:
                    break
            if pkt_type in _COALESCABLE_CLIENT_TYPES:
                kept: list[str | None] = []
                for entry in buffered:
                    if entry is None:
                        kept.append(entry)
                        continue
                    try:
                        etype = json.loads(entry).get("type")
                    except Exception:
                        etype = None
                    if etype == pkt_type:
                        continue
                    kept.append(entry)
                buffered = kept
            while len(buffered) >= _CLIENT_OUTBOX_MAXSIZE:
                evict_idx: int | None = None
                for idx, entry in enumerate(buffered):
                    if entry is None:
                        continue
                    try:
                        etype = json.loads(entry).get("type")
                    except Exception:
                        etype = None
                    if etype in ("AIM", protocol.MOVE_POS, protocol.PING):
                        evict_idx = idx
                        break
                if evict_idx is not None:
                    buffered.pop(evict_idx)
                else:
                    # Drop oldest non-sentinel frame only if full of critical frames
                    drop_idx = next((i for i, e in enumerate(buffered) if e is not None), None)
                    if drop_idx is None:
                        break
                    buffered.pop(drop_idx)
            buffered.append(encoded)
            for entry in buffered:
                outbox.put_nowait(entry)
            return
        outbox.put_nowait(encoded)

    def _enqueue(self, packet: dict[str, Any]) -> None:
        encoded = protocol.encode_packet(packet)
        if len(encoded.encode("utf-8")) > protocol.MAX_PACKET_BYTES:
            raise protocol.ProtocolError("PAYLOAD_TOO_LARGE", "Client packet exceeds 4 KB limit.")
        loop = self._loop
        outbox = self._outbox
        if self._closed or not self.connected or loop is None or outbox is None or not loop.is_running():
            return
        pkt_type = packet.get("type")
        try:
            loop.call_soon_threadsafe(self._put_outbox_coalesced, outbox, encoded, pkt_type)
        except RuntimeError:
            pass

    def _run_loop(
        self,
        ws_url: str,
        username: str,
        token: str,
        host_secret: str | None,
        is_relay_target: bool,
        timeout: float,
        handshake_evt: threading.Event,
        handshake_box: dict[str, Any],
    ) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(
                self._session_async(
                    ws_url, username, token, host_secret, is_relay_target, timeout, handshake_evt, handshake_box
                )
            )
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _connect_websocket(
        self,
        ws_url: str,
        timeout: float,
        proxy_opt: bool | None,
    ) -> ClientConnection:
        parsed = urllib.parse.urlparse(ws_url)
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").lower()
        is_loopback = hostname in ("127.0.0.1", "localhost", "::1")
        has_proxy = _has_configured_proxy(ws_url, proxy_opt)
        can_use_doh = (scheme == "wss") and (not is_loopback) and (not has_proxy) and _is_valid_dns_hostname(hostname)

        budget = max(1.0, float(timeout))
        deadline = time.monotonic() + budget
        base_kwargs: dict[str, Any] = {
            "max_size": CLIENT_MAX_FRAME_BYTES,
            "ping_interval": None if is_loopback else 20,
            "ping_timeout": None if is_loopback else 30,
            "close_timeout": 2,
        }

        try:
            return await connect(ws_url, open_timeout=budget, proxy=proxy_opt, **base_kwargs)
        except BaseException as exc:
            if not _is_dns_error(exc) or not can_use_doh or self._closed:
                raise
            last_exc: BaseException = exc

        # OS getaddrinfo failed on a direct wss:// host (e.g. Windows negative DNS cache or flaky ISP DNS).
        # Retry with short backoff and DNS-over-HTTPS direct-IP fallback while preserving strict TLS/SNI and Host header.
        for attempt_idx, backoff_sec in enumerate(_DOH_RETRY_BACKOFFS_SEC):
            if self._closed:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0.4:
                break

            doh_timeout = max(0.4, min(2.5, remaining * 0.5))
            resolved_ips = await asyncio.to_thread(resolve_host_doh, hostname, doh_timeout)

            for ip in resolved_ips[:3]:
                if self._closed:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0.35:
                    break
                try:
                    return await connect(
                        ws_url,
                        open_timeout=max(0.5, min(remaining, 4.0)),
                        proxy=None,
                        host=ip,
                        server_hostname=hostname,
                        **base_kwargs,
                    )
                except ssl.SSLError:
                    raise
                except (ConnectionClosed, WebSocketException, OSError, asyncio.TimeoutError) as exc:
                    last_exc = exc

            if attempt_idx + 1 >= len(_DOH_RETRY_BACKOFFS_SEC) or self._closed:
                break

            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                break
            await asyncio.sleep(min(backoff_sec, max(0.0, remaining - 0.4)))

            # Also retry OS DNS in case DoH is blocked while normal DNS finished propagating.
            remaining = deadline - time.monotonic()
            if self._closed or remaining <= 0.4:
                break
            try:
                return await connect(
                    ws_url,
                    open_timeout=max(0.5, min(remaining, 3.0)),
                    proxy=proxy_opt,
                    **base_kwargs,
                )
            except BaseException as exc:
                if not _is_dns_error(exc):
                    raise
                last_exc = exc

        raise last_exc

    async def _session_async(
        self,
        ws_url: str,
        username: str,
        token: str,
        host_secret: str | None,
        is_relay_target: bool,
        timeout: float,
        handshake_evt: threading.Event,
        handshake_box: dict[str, Any],
    ) -> None:
        outbox: asyncio.Queue[str | None] = asyncio.Queue()
        self._outbox = outbox
        hostname = (urllib.parse.urlparse(ws_url).hostname or "").lower()
        is_loopback = _is_loopback_host(hostname)
        is_local_direct = is_loopback and not is_relay_target
        proxy_opt: bool | None = None if is_loopback else True
        ping_task: asyncio.Task[None] | None = None
        rtc_task: asyncio.Task[None] | None = None

        # websockets 17.4 asyncio client:
        # Source: https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html#websockets.asyncio.client.connect
        try:
            ws = await self._connect_websocket(ws_url, timeout, proxy_opt)
            async with ws:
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
                self._is_local_direct = is_local_direct
                self._update_transport_mode()
                self.connected = True
                handshake_box["welcome"] = first_pkt
                handshake_evt.set()

                ping_task = asyncio.create_task(self._ping_loop(outbox))
                if self._should_attempt_p2p(is_loopback, first_pkt):
                    rtc_task = asyncio.create_task(self._upgrade_p2p_async(outbox))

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
        except InvalidStatus as exc:
            if not handshake_evt.is_set():
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code == 404:
                    handshake_box["error"] = protocol.ProtocolError(
                        "ROOM_NOT_FOUND",
                        "Room not found or host is offline. Check your MB2 room code.",
                    )
                elif status_code == 429:
                    handshake_box["error"] = protocol.ProtocolError(
                        "ROOM_FULL",
                        "Room relay is full. Please try again later.",
                    )
                elif status_code == 403:
                    handshake_box["error"] = protocol.ProtocolError(
                        "ORIGIN_REJECTED",
                        "Connection rejected by relay server.",
                    )
                else:
                    handshake_box["error"] = protocol.ProtocolError(
                        "CONNECTION_FAILED",
                        f"Unable to connect to room host: {exc}",
                    )
                handshake_evt.set()
            elif not self._closed:
                self._push_disconnected(str(exc) or "Connection closed by host.")
        except (ConnectionClosed, WebSocketException, OSError) as exc:
            if not handshake_evt.is_set():
                if _is_dns_error(exc):
                    msg = (
                        "DNS lookup failed for room host. The room may be closed, "
                        "still starting, or blocked by your DNS — try again in a few seconds."
                    )
                else:
                    msg = f"Unable to connect to room host: {exc}"
                handshake_box["error"] = protocol.ProtocolError("CONNECTION_FAILED", msg)
                handshake_evt.set()
            elif not self._closed:
                self._push_disconnected(str(exc) or "Connection closed by host.")
        finally:
            for task in (ping_task, rtc_task):
                if task is not None and not task.done():
                    task.cancel()
            await self._close_rtc_async()
            self._ws = None
            self.connected = False
            if not handshake_evt.is_set():
                handshake_box["error"] = protocol.ProtocolError("CONNECTION_FAILED", "Connection closed unexpectedly.")
                handshake_evt.set()

    def _should_attempt_p2p(self, is_loopback: bool, welcome_pkt: dict[str, Any]) -> bool:
        return HAS_WEBRTC and (not is_loopback) and bool(welcome_pkt.get("webrtc"))

    def _dc_open(self) -> bool:
        dc = self._rtc_dc
        return dc is not None and getattr(dc, "readyState", None) == "open"

    def _fast_dc_open(self) -> bool:
        dc = self._rtc_fast_dc
        return dc is not None and getattr(dc, "readyState", None) == "open"

    def _update_transport_mode(self) -> None:
        if self._is_local_direct:
            self.transport_mode = "LOCAL"
        elif self._fast_dc_open():
            self.transport_mode = "P2P-UDP"
        elif self._dc_open():
            self.transport_mode = "P2P"
        else:
            self.transport_mode = "RELAY"

    async def _close_rtc_async(self) -> None:
        fut = self._rtc_answer_future
        self._rtc_answer_future = None
        if fut is not None and not fut.done():
            fut.cancel()
        dc = self._rtc_dc
        fast_dc = self._rtc_fast_dc
        pc = self._rtc_pc
        self._rtc_dc = None
        self._rtc_fast_dc = None
        self._rtc_pc = None
        self._update_transport_mode()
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

    async def _ping_loop(self, outbox: asyncio.Queue[str | None]) -> None:
        last_ws_keepalive = time.monotonic()
        try:
            while self.connected and not self._closed:
                now = time.monotonic()
                self._put_outbox_coalesced(
                    outbox,
                    protocol.encode_packet({"type": protocol.PING, "t": now}),
                    protocol.PING,
                )
                if (self._dc_open() or self._fast_dc_open()) and (now - last_ws_keepalive) >= _WS_KEEPALIVE_INTERVAL_SEC:
                    last_ws_keepalive = now
                    self._put_outbox_coalesced(
                        outbox,
                        protocol.encode_packet({"type": protocol.PING, "t": now, "ws_keepalive": True}),
                        protocol.PING,
                    )
                await asyncio.sleep(_PING_INTERVAL_SEC)
        except asyncio.CancelledError:
            return

    async def _upgrade_p2p_async(self, outbox: asyncio.Queue[str | None]) -> None:
        if not HAS_WEBRTC or self._closed:
            return
        pc: Any = None
        try:
            deadline = time.monotonic() + _WEBRTC_UPGRADE_TIMEOUT_SEC
            config = RTCConfiguration(iceServers=[RTCIceServer(urls=u) for u in _WEBRTC_STUN_URLS])
            pc = RTCPeerConnection(configuration=config)
            self._rtc_pc = pc

            dc = pc.createDataChannel("maze-battle", ordered=True)
            fast_dc = pc.createDataChannel("maze-fast", ordered=False, maxRetransmits=0)
            open_evt = asyncio.Event()

            @dc.on("open")
            def _on_open() -> None:
                if not self._closed and self._rtc_pc is pc:
                    self._rtc_dc = dc
                    self._update_transport_mode()
                    open_evt.set()

            @dc.on("close")
            def _on_close() -> None:
                if self._rtc_dc is dc:
                    self._rtc_dc = None
                    self._update_transport_mode()

            @dc.on("message")
            def _on_message(message: str | bytes) -> None:
                if not self._closed:
                    self._handle_incoming_raw(message)

            @fast_dc.on("open")
            def _on_fast_open() -> None:
                if not self._closed and self._rtc_pc is pc:
                    self._rtc_fast_dc = fast_dc
                    self._update_transport_mode()
                    open_evt.set()

            @fast_dc.on("close")
            def _on_fast_close() -> None:
                if self._rtc_fast_dc is fast_dc:
                    self._rtc_fast_dc = None
                    self._update_transport_mode()

            @fast_dc.on("message")
            def _on_fast_message(message: str | bytes) -> None:
                if not self._closed:
                    self._handle_incoming_raw(message)

            @pc.on("connectionstatechange")
            def _on_state_change() -> None:
                st = getattr(pc, "connectionState", "")
                if st in ("failed", "closed"):
                    if self._rtc_pc is pc:
                        self._schedule_close_rtc()
                elif st == "disconnected":
                    if self._rtc_pc is pc:
                        self._rtc_dc = None
                        self._rtc_fast_dc = None
                        self._update_transport_mode()

            gathered = asyncio.Event()

            @pc.on("icegatheringstatechange")
            def _on_gather() -> None:
                if getattr(pc, "iceGatheringState", "") == "complete":
                    gathered.set()

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)

            if getattr(pc, "iceGatheringState", "complete") != "complete":
                rem = max(0.2, deadline - time.monotonic())
                try:
                    await asyncio.wait_for(gathered.wait(), timeout=min(rem, _WEBRTC_GATHER_TIMEOUT_SEC))
                except asyncio.TimeoutError:
                    pass

            if self._closed or not self.connected or pc.localDescription is None:
                await self._close_rtc_async()
                return

            loop = asyncio.get_running_loop()
            ans_fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._rtc_answer_future = ans_fut
            outbox.put_nowait(
                protocol.encode_packet(
                    {
                        "type": protocol.RTC_OFFER,
                        "sdp": pc.localDescription.sdp,
                        "sdp_type": pc.localDescription.type,
                    }
                )
            )

            rem = max(0.1, deadline - time.monotonic())
            ans_pkt = await asyncio.wait_for(ans_fut, timeout=rem)
            ans_sdp = ans_pkt.get("sdp")
            if not isinstance(ans_sdp, str) or not ans_sdp:
                await self._close_rtc_async()
                return

            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=ans_sdp, type=str(ans_pkt.get("sdp_type", "answer")))
            )
            rem = max(0.1, deadline - time.monotonic())
            await asyncio.wait_for(open_evt.wait(), timeout=rem)
        except asyncio.CancelledError:
            await self._close_rtc_async()
            return
        except Exception:
            await self._close_rtc_async()

    async def _add_rtc_ice(self, pkt: dict[str, Any]) -> None:
        if not HAS_WEBRTC or self._rtc_pc is None:
            return
        cand_raw = pkt.get("candidate")
        if not isinstance(cand_raw, str) or not cand_raw.strip():
            return
        try:
            cand_sdp = cand_raw[len("candidate:"):] if cand_raw.startswith("candidate:") else cand_raw
            cand = candidate_from_sdp(cand_sdp)
            cand.sdpMid = pkt.get("sdpMid")
            cand.sdpMLineIndex = pkt.get("sdpMLineIndex")
            await self._rtc_pc.addIceCandidate(cand)
        except Exception:
            pass

    def _handle_incoming_raw(self, raw: str | bytes) -> None:
        try:
            pkt = _parse_server_packet(raw)
        except protocol.ProtocolError:
            return
        pkt_type = pkt["type"]
        if pkt_type == protocol.PONG:
            if pkt.get("ws_keepalive") and (self._dc_open() or self._fast_dc_open()):
                return
            t_val = pkt.get("t")
            if isinstance(t_val, (int, float)) and not isinstance(t_val, bool):
                sample_ms = (time.monotonic() - float(t_val)) * 1000.0
                if 0.0 <= sample_ms < 60_000.0:
                    self.rtt_ms = sample_ms if self.rtt_ms is None else (0.7 * self.rtt_ms + 0.3 * sample_ms)
            return
        if pkt_type == protocol.RTC_ANSWER:
            fut = self._rtc_answer_future
            if fut is not None and not fut.done():
                fut.set_result(pkt)
            return
        if pkt_type == protocol.RTC_ICE:
            if HAS_WEBRTC and self._rtc_pc is not None and self._loop is not None:
                asyncio.create_task(self._add_rtc_ice(pkt))
            return
        self._incoming.put(pkt)

    def _schedule_close_rtc(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.create_task(self._close_rtc_async())
        else:
            self._rtc_dc = None
            self._rtc_fast_dc = None
            self._rtc_pc = None
            self._update_transport_mode()

    async def _reader_loop(self, ws: ClientConnection, outbox: asyncio.Queue[str | None]) -> None:
        disconnect_reason = "Connection closed by host."
        try:
            async for raw in ws:
                if self._closed:
                    break
                self._handle_incoming_raw(raw)
        except ConnectionClosed as exc:
            disconnect_reason = exc.reason or f"Connection closed (code {exc.code})."
        except (WebSocketException, OSError) as exc:
            disconnect_reason = str(exc) or "Network connection lost."
        finally:
            self.connected = False
            outbox.put_nowait(None)
            if not self._closed:
                self._push_disconnected(disconnect_reason)

    def _route_outgoing_msg(self, msg: str) -> str:
        """Send msg over fast or reliable DataChannel if open; returns transport used ('fast', 'reliable', or 'ws')."""
        try:
            parsed = json.loads(msg)
            pkt_type = parsed.get("type") if isinstance(parsed, dict) else None
            ws_keepalive = bool(parsed.get("ws_keepalive")) if isinstance(parsed, dict) else False
        except Exception:
            pkt_type = None
            ws_keepalive = False

        if ws_keepalive or pkt_type in protocol.RTC_SIGNAL_TYPES:
            return "ws"

        if pkt_type in protocol.FAST_CHANNEL_TYPES and self._fast_dc_open():
            fast_dc = self._rtc_fast_dc
            if getattr(fast_dc, "bufferedAmount", 0) <= _RTC_DC_MAX_BUFFERED_BYTES:
                try:
                    fast_dc.send(msg)
                    return "fast"
                except Exception:
                    self._schedule_close_rtc()

        if self._dc_open():
            dc = self._rtc_dc
            if getattr(dc, "bufferedAmount", 0) <= _RTC_DC_MAX_BUFFERED_BYTES:
                try:
                    dc.send(msg)
                    return "reliable"
                except Exception:
                    self._schedule_close_rtc()
            else:
                self._schedule_close_rtc()

        return "ws"

    async def _writer_loop(self, ws: ClientConnection, outbox: asyncio.Queue[str | None]) -> None:
        while True:
            msg = await outbox.get()
            if msg is None:
                try:
                    await ws.close()
                except Exception:
                    pass
                return
            if self._route_outgoing_msg(msg) != "ws":
                continue
            try:
                await ws.send(msg)
            except (ConnectionClosed, WebSocketException, OSError):
                return

    def _push_disconnected(self, reason: str) -> None:
        if self._disconnected_pushed:
            return
        self._disconnected_pushed = True
        self._incoming.put({"type": "DISCONNECTED", "reason": reason})
