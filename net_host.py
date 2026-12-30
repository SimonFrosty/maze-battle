"""Authoritative asyncio WebSocket host and Cloudflare Quick Tunnel lifecycle manager.

Official documentation references (ao-plan-source verified for Python 3.12.3 / websockets 17.4):
- websockets asyncio server API (`serve`, `broadcast`, `ServerConnection`):
  https://websockets.readthedocs.io/en/stable/reference/asyncio/server.html
- Cloudflare Quick Tunnels (`cloudflared tunnel --url http://127.0.0.1:<port>`):
  https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/
"""
from __future__ import annotations

import asyncio
import atexit
from dataclasses import dataclass
import hmac
import http
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from typing import Any, Callable

from websockets.asyncio.server import Server, ServerConnection, broadcast, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

import net_client
import protocol

_TRYCF_STDERR_RE = re.compile(r"https://([a-z0-9\-]+)\.trycloudflare\.com", re.IGNORECASE)
_ALLOWED_ORIGIN_RE = re.compile(
    r"\A(?:https://simonfrosty\.github\.io|http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?|null)\Z",
    re.IGNORECASE,
)
_HANDSHAKE_TIMEOUT_SEC = 4.0
_TICK_INTERVAL_SEC = 0.05       # 20 Hz authoritative simulation loop
_HEARTBEAT_INTERVAL_SEC = 0.10  # 10 Hz timer/state heartbeat
_MAX_CONCURRENT_SOCKETS = 24
_MAX_CLIENT_FRAMES_PER_SEC = 100
_DNS_READY_MAX_WAIT_SEC = 7.0
_DNS_READY_POLL_INTERVAL_SEC = 0.5


@dataclass(slots=True)
class _ClientSession:
    ws: ServerConnection
    player_id: str
    username: str
    slot: int
    is_host: bool
    window_start: float = 0.0
    frame_count: int = 0


def find_cloudflared_exe() -> str:
    """Locate cloudflared executable across shared tools, bundled tools, Program Files, WinGet, and PATH."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        r"D:\antigravity\tools\cloudflared\cloudflared.exe",
        os.path.join(here, "tools", "cloudflared.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "cloudflared", "cloudflared.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "cloudflared", "cloudflared.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links", "cloudflared.exe"),
    ]
    found_on_path = shutil.which("cloudflared")
    if found_on_path:
        candidates.append(found_on_path)

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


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


def _wait_for_tunnel_dns_ready(
    hostname: str,
    max_wait_sec: float = _DNS_READY_MAX_WAIT_SEC,
    poll_interval_sec: float = _DNS_READY_POLL_INTERVAL_SEC,
    stop_event: threading.Event | None = None,
    proc: subprocess.Popen[Any] | None = None,
    doh_resolver: Callable[[str, float], Any] | None = None,
    os_resolver: Callable[[str], Any] | None = None,
) -> bool:
    """Poll public DoH (falling back to OS DNS only when DoH is unreachable) until tunnel DNS resolves.

    Returns True once resolved, or False if the short cap expires / process exits / host stops
    (callers fail open when the tunnel process is still healthy so hosting never hangs offline).
    """
    if not hostname:
        return False
    check_doh = doh_resolver or net_client.query_host_doh
    check_os = os_resolver or (lambda h: socket.getaddrinfo(h, 443, type=socket.SOCK_STREAM))
    deadline = time.monotonic() + max(0.0, float(max_wait_sec))
    interval = max(0.05, float(poll_interval_sec))

    while True:
        if stop_event is not None and stop_event.is_set():
            return False
        if proc is not None and proc.poll() is not None:
            return False

        remaining = deadline - time.monotonic()
        req_timeout = max(0.25, min(1.5, remaining if remaining > 0 else 0.25))
        doh_reachable = False
        try:
            doh_res = check_doh(hostname, req_timeout)
            if isinstance(doh_res, tuple) and len(doh_res) == 2 and isinstance(doh_res[1], bool):
                ips, doh_reachable = doh_res
            elif doh_res is None:
                ips, doh_reachable = [], False
            else:
                ips, doh_reachable = doh_res, True
            if ips:
                return True
        except Exception:
            doh_reachable = False

        if stop_event is not None and stop_event.is_set():
            return False
        if proc is not None and proc.poll() is not None:
            return False

        # Only fall back to OS getaddrinfo when DoH endpoints themselves were unreachable;
        # clean DoH NXDOMAIN must NOT query Windows/router DNS prematurely and poison negative caches.
        if not doh_reachable:
            try:
                if check_os(hostname):
                    return True
            except OSError:
                pass

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        wait_slice = min(interval, remaining)
        if stop_event is not None:
            if stop_event.wait(timeout=wait_slice):
                return False
        else:
            time.sleep(wait_slice)


class GameHostServer:
    """Authoritative Maze Battle room host with optional Cloudflare Quick Tunnel."""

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

        self.token = protocol.generate_room_token()
        # Host-only local secret prevents remote 127.0.0.1 cloudflared proxy peers from spoofing is_host.
        self._host_secret = secrets.token_hex(16)
        self.settings = protocol.validate_lobby_settings(protocol.default_lobby_settings(), dev_mode=self.dev_mode)

        self.port: int = 0
        self.tunnel_active: bool = False
        self.tunnel_url: str = ""
        self.local_ws_url: str = ""
        self._local_advertise_ws_url: str = ""
        self.ws_url: str = ""
        self.local_room_code: str = ""
        self.room_code: str = ""

        self.state: str = "LOBBY"
        self.match: Any = None

        self._clients: dict[ServerConnection, _ClientSession] = {}
        self._next_player_seq: int = 0
        self._active_sockets: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: Server | None = None
        self._stop_event: asyncio.Event | None = None
        self._tick_task: asyncio.Task[None] | None = None
        self._thread: threading.Thread | None = None
        self._tunnel_proc: subprocess.Popen[str] | None = None
        self._tunnel_reader: threading.Thread | None = None
        self._tunnel_lost_notice_pending: bool = False
        self._last_state_broadcast: float = 0.0
        self._stopping: bool = False
        self._stopped: bool = False
        self._stop_signal = threading.Event()
        self._lock = threading.Lock()

    def start(self, timeout: float = 15.0) -> dict[str, Any]:
        """Start the background asyncio WebSocket server and optional cloudflared Quick Tunnel."""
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

        if self.use_tunnel and not self._stopping:
            self._start_quick_tunnel(timeout=timeout)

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
        """Idempotently stop tick loop, WebSocket server, cloudflared subprocess, and thread."""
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

        self._stop_quick_tunnel()

        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._signal_loop_stop)
            except RuntimeError:
                pass

        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=3.0)

    def _start_quick_tunnel(self, timeout: float) -> None:
        exe = find_cloudflared_exe()
        if not exe or self._stopping:
            return

        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

        try:
            proc = subprocess.Popen(
                [exe, "tunnel", "--url", f"http://127.0.0.1:{self.port}", "--no-autoupdate"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
        except OSError:
            return

        with self._lock:
            if self._stopping:
                try:
                    proc.kill()
                except OSError:
                    pass
                return
            self._tunnel_proc = proc

        url_found = threading.Event()
        captured_url: list[str] = []

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            try:
                for line in proc.stderr:
                    if not captured_url:
                        match = _TRYCF_STDERR_RE.search(line)
                        if match:
                            captured_url.append(match.group(0))
                            url_found.set()
            except Exception:
                pass
            finally:
                try:
                    proc.stderr.close()
                except Exception:
                    pass
                url_found.set()
                self._on_tunnel_process_ended(proc)

        self._tunnel_reader = threading.Thread(target=_drain_stderr, name="CloudflaredStderr", daemon=True)
        self._tunnel_reader.start()

        start_mono = time.monotonic()
        url_found.wait(timeout=max(0.5, timeout))
        if not self._stopping and captured_url and proc.poll() is None:
            candidate_url = captured_url[0]
            tunnel_host = (urllib.parse.urlparse(candidate_url).hostname or "").lower()
            remaining_budget = max(0.5, timeout - (time.monotonic() - start_mono))
            dns_wait = min(_DNS_READY_MAX_WAIT_SEC, remaining_budget)
            if tunnel_host:
                _wait_for_tunnel_dns_ready(
                    tunnel_host,
                    max_wait_sec=dns_wait,
                    poll_interval_sec=_DNS_READY_POLL_INTERVAL_SEC,
                    stop_event=self._stop_signal,
                    proc=proc,
                )

        activated = False
        if not self._stopping and captured_url and proc.poll() is None:
            with self._lock:
                if not self._stopping and self._tunnel_proc is proc and proc.poll() is None:
                    self.tunnel_url = captured_url[0]
                    self.room_code = protocol.encode_tunnel_room_code(self.tunnel_url, self.token)
                    self.ws_url = protocol.decode_room_code(self.room_code)["ws_url"]
                    self.tunnel_active = True
                    activated = True
        if not activated:
            self._stop_quick_tunnel()

    def _on_tunnel_process_ended(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                return
        should_notify = False
        with self._lock:
            if self._stopping or self._tunnel_proc is not proc:
                return
            self._tunnel_proc = None
            if self.tunnel_active:
                self.tunnel_active = False
                self.tunnel_url = ""
                self.room_code = self.local_room_code
                self.ws_url = self._local_advertise_ws_url or self.local_ws_url
                should_notify = True
        if should_notify:
            loop = self._loop
            if loop is not None and loop.is_running():
                try:
                    loop.call_soon_threadsafe(self._notify_tunnel_lost)
                except RuntimeError:
                    pass

    def _snapshot_tunnel_state(self) -> tuple[str, str, bool]:
        with self._lock:
            return self.room_code, self.ws_url, self.tunnel_active

    def _broadcast_tunnel_closed_notice(self) -> None:
        self._broadcast_json(
            protocol.make_error_packet(
                "TUNNEL_CLOSED",
                "Public tunnel closed unexpectedly. Re-host to create a new MB1 room code.",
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

    def _stop_quick_tunnel(self) -> None:
        with self._lock:
            proc = self._tunnel_proc
            self._tunnel_proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        except OSError:
            pass
        finally:
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except Exception:
                    pass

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
                max_size=protocol.MAX_PACKET_BYTES,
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
        sockets = list(self._clients.keys())
        self._clients.clear()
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

    def _broadcast_json(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        broadcast(self._clients.keys(), protocol.encode_packet(payload))

    async def _send_json(self, ws: ServerConnection, payload: dict[str, Any]) -> None:
        try:
            await ws.send(protocol.encode_packet(payload))
        except (ConnectionClosed, OSError):
            pass

    async def _safe_close(self, ws: ServerConnection) -> None:
        try:
            await ws.close()
        except Exception:
            pass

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

            try:
                first_pkt = protocol.parse_packet(raw_first, protocol.ALLOWED_CLIENT_TYPES)
            except protocol.ProtocolError:
                await self._send_json(ws, protocol.make_error_packet("AUTH_FAILED", "Invalid Room Code token."))
                await self._safe_close(ws)
                return

            if first_pkt.get("type") != "JOIN" or not protocol.verify_room_token(self.token, first_pkt.get("token", "")):
                await self._send_json(ws, protocol.make_error_packet("AUTH_FAILED", "Invalid Room Code token."))
                await self._safe_close(ws)
                return

            if self.state != "LOBBY":
                await self._send_json(ws, protocol.make_error_packet("GAME_IN_PROGRESS", "Room is not currently accepting new players."))
                await self._safe_close(ws)
                return

            cap = protocol.max_players_for_gamemode(self.settings["gamemode"])
            if len(self._clients) >= cap:
                mode_suffix = " for Tiles Coloring" if self.settings["gamemode"] == protocol.MODE_TILES else ""
                await self._send_json(
                    ws,
                    protocol.make_error_packet("ROOM_FULL", f"Room is full (maximum {cap} players{mode_suffix})."),
                )
                await self._safe_close(ws)
                return

            username = protocol.sanitize_username(first_pkt["username"])
            used_slots = {c.slot for c in self._clients.values()}
            slot = next(s for s in range(protocol.MAX_PLAYERS) if s not in used_slots)
            self._next_player_seq += 1
            pid = f"p{self._next_player_seq}"

            has_host = any(c.is_host for c in self._clients.values())
            provided_secret = first_pkt.get("host_secret", "")
            is_host = (
                (not has_host)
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
                "lobby": lobby_pkt,
            }
            await self._send_json(ws, welcome_pkt)
            self._broadcast_json(lobby_pkt)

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

        if pkt_type == "PING":
            await self._send_json(session.ws, {"type": "PONG", "ts": pkt.get("ts")})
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
            try:
                events = self.match.apply_move(session.player_id, pkt["direction"], enforce_cooldown=True)
            except TypeError:
                events = self.match.apply_move(session.player_id, pkt["direction"])
            after_xy = (p_obj.x, p_obj.y) if p_obj is not None else object()
            if events or before_xy != after_xy or (self.match is not None and self.match.finished):
                self._broadcast_state(events)
            if self.match is not None and self.match.finished:
                self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == "AIM":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_aim") and self.match.apply_aim(session.player_id, pkt["direction"]):
                self._broadcast_state([])
            return

        if pkt_type == "SHOOT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_shoot"):
                events = self.match.apply_shoot(session.player_id, pkt.get("direction"))
                if events or self.match.finished:
                    self._broadcast_state(events)
                if self.match is not None and self.match.finished:
                    self._finish_active_match(broadcast_game_over=True)
            return

        if pkt_type == "USE_MEDKIT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_use_medkit"):
                events = self.match.apply_use_medkit(session.player_id)
                if events:
                    self._broadcast_state(events)
            return

        if pkt_type == "BUY_ALLY_UNIT":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_buy_ally_unit"):
                events = self.match.apply_buy_ally_unit(session.player_id)
                if events:
                    self._broadcast_state(events)
            return

        if pkt_type == "REVIVE":
            if self.state != "IN_GAME" or self.match is None or self.match.finished:
                return
            if hasattr(self.match, "apply_revive"):
                events = self.match.apply_revive(session.player_id)
                if events or self.match.finished:
                    self._broadcast_state(events)
                if self.match is not None and self.match.finished:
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
        init_payload = match.get_initial_payload()
        if isinstance(init_payload.get("state"), dict):
            self._attach_dev_stats(init_payload["state"])
        self._broadcast_json(init_payload)
        self._last_state_broadcast = time.monotonic()
        self._tick_task = asyncio.create_task(self._tick_loop())

    def _attach_dev_stats(self, state_payload: dict[str, Any]) -> dict[str, Any]:
        if self.dev_mode and self.match is not None and hasattr(self.match, "get_dev_stats_payload"):
            state_payload["dev_stats"] = self.match.get_dev_stats_payload()
        return state_payload

    def _broadcast_state(self, events: list[dict[str, Any]] | None = None) -> None:
        if self.match is None:
            return
        self._last_state_broadcast = time.monotonic()
        state_payload = self.match.get_state_payload(events)
        self._attach_dev_stats(state_payload)
        self._broadcast_json(state_payload)

    def _finish_active_match(self, broadcast_game_over: bool) -> None:
        if self.state != "IN_GAME" or self.match is None:
            return
        over_payload = self.match.get_game_over_payload() if broadcast_game_over else None
        self.match = None
        self.state = "POST_GAME" if broadcast_game_over and self._clients else "LOBBY"
        self._cancel_tick_task()
        if over_payload is not None:
            self._broadcast_json(over_payload)

    def _cancel_tick_task(self) -> None:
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
                if events or (now - self._last_state_broadcast) >= _HEARTBEAT_INTERVAL_SEC or self.match.finished:
                    self._broadcast_state(events)
                if self.match is not None and self.match.finished:
                    self._finish_active_match(broadcast_game_over=True)
                    break
        except asyncio.CancelledError:
            return

    async def _on_client_disconnect(self, ws: ServerConnection) -> None:
        removed = self._clients.pop(ws, None)
        if removed is None or self._stopping:
            return

        # Never promote remote guests to host; if the local host leaves, close the room cleanly.
        if removed.is_host:
            self._cancel_tick_task()
            self.match = None
            self.state = "LOBBY"
            guests = list(self._clients.keys())
            self._clients.clear()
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

            self._broadcast_state([])
            if self.match.finished:
                self._finish_active_match(broadcast_game_over=True)
