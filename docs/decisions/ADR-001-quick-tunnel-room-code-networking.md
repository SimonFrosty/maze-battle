# ADR-001: Zero-Account Overseas Multiplayer via Cloudflare Quick Tunnels and Host-Secret Separation

## Status
Superseded in v1.3.11 by Cloudflare Workers + SQLite Durable Objects WebSocket Hibernation Relay (`MB2-XXXXXX`)

## Date
2026-12-25 (Superseded 2026-12-30)

## v1.3.11 Addendum — Migration from `trycloudflare.com` to Cloudflare Workers + Durable Objects Relay (`MB2-XXXXXX`)
Live playtesting confirmed that Cloudflare Quick Tunnels (`*.trycloudflare.com`) suffer intermittent upstream authoritative DNS provisioning lag (`NXDOMAIN` / `[Errno 11001] getaddrinfo failed` even 10–30s+ after `Registered tunnel connection`), breaking both Desktop and Web joins and requiring `cloudflared.exe` on every host PC.

In `v1.3.11`, Maze Battle replaced `trycloudflare.com` as the default public transport with a permanent `$0` free-tier **Cloudflare Workers + SQLite Durable Objects WebSocket Hibernation Relay** (`workers/relay/`, `wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev`):
- **Instant short room codes (`MB2-XXXXXX`):** 6-char Crockford Base32 room IDs with zero per-room DNS provisioning (`~0.5s` room creation) and zero `cloudflared.exe` dependency for hosts or friends.
- **Authoritative host PC + `0 ms` local fast-path:** `GameHostServer` keeps its local `ws://127.0.0.1:<port>` server for the host's own desktop window (`MBL-` offline fallback) and opens 1 outbound multiplexed WebSocket (`?role=host`, `X-Host-Secret`) to the `MazeRoom` Durable Object, bridging remote Desktop & Web guests via `_RelayPeerConnection` (`cids`-scoped `broadcast` fan-out).
- **Security guardrails:** Origin allowlist, `X-Host-Secret` (`401`/`409` anti-spoof; relay peers can never claim `is_host=True`), guest cap (`12`, `429`), `4 KB` guest / `1 MB` host size limits, `120 msg/s` guest rate limit (`1008`), reciprocal `webSocketClose` handshake, and preserved `MB1-` client-side decode compatibility.

## Context
Maze Battle needs 2–4 player real-time multiplayer across residential and overseas networks for at most 5 private users, packaged as a 1-click shareable zip with:
- Zero router port-forwarding (must work behind home NAT and ISP CGNAT)
- Zero cloud account signup or embedded API keys inside the shareable zip
- Encrypted transport and strong host-PC device safety

## Decision
1. Bind `GameHostServer` (`websockets.asyncio.server.serve`) strictly to `127.0.0.1:<ephemeral>` when hosting over the internet, and expose it temporarily through an outbound `cloudflared tunnel --url http://127.0.0.1:<port> --no-autoupdate` Quick Tunnel (`wss://<slug>.trycloudflare.com`, TLS 1.3).
2. Encode the tunnel slug and a 64-bit random Room Token into a stateless Room Code (`MB1-<slug>-<token>`), verified via `hmac.compare_digest` on the first `JOIN` frame within 4 seconds (`max_size=4096`, finite-JSON schema allowlist, browser `Origin` rejection, 16-socket & 50-msg/s rate caps).
3. Authenticate host privileges (`is_host`) using a separate in-memory `host_secret` never included in the Room Code, preventing remote guests proxied through `cloudflared` (`127.0.0.1`) from claiming host controls.

## Alternatives Considered

### Direct P2P TCP/UDP or STUN Hole-Punching Only
- **Pros:** Lowest theoretical raw UDP latency; no relay binary.
- **Cons:** Fails completely without router port-forwarding or when peers sit behind Symmetric NAT / ISP CGNAT (~15–25% of overseas residential/mobile links), and still requires an external signaling server to resolve a short Room Code to an IP.
- **Rejected:** Unreliable for overseas friends out of a zip file.

### Shared Cloud Lobby Server / Database (Supabase / Firebase / Custom VPS)
- **Pros:** Enables a global auto-updating server browser list.
- **Cons:** Requires embedding project API keys/URLs in the shareable zip or maintaining an online server account.
- **Rejected:** Overkill for <=5 private friends who already share a Room Code over chat.

### Custom Application-Layer AES-GCM Packet Encryption on Top of `wss://`
- **Pros:** Encrypts coordinate payloads from Cloudflare's edge proxy.
- **Cons:** `wss://` already provides TLS 1.3 transport encryption, and payloads only carry non-sensitive `{username, x, y, score}` game coordinates.
- **Rejected:** Adds key-derivation complexity without meaningful security gain over TLS 1.3 + `hmac.compare_digest` Room Token + `host_secret`.

## Consequences
- Any friend on Windows 10/11 can unzip and host or join overseas rooms with zero router or account setup (joining clients do not even need `cloudflared` installed).
- Quick Tunnel adds ~20–40 ms edge relay latency over raw UDP, which is imperceptible for cell-by-cell 2D grid movement at 20 Hz ticks.
- If `cloudflared` is offline or unavailable, `GameHostServer` falls back cleanly to local/LAN Room Codes (`MBL-<ip>:<port>-<token>`).
