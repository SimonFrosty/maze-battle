# Changelog

## [1.5.0] - 2027-01-02

### Added
- **Ground Defense `INSANE` Difficulty & Tactical Enemy AI (`protocol.py`, `ground_defense_engine.py`, `ui_app.py`, `ui_gd_render.py`, `docs/index.html`):**
  - Added purple **`INSANE`** difficulty (`GD_DIFF_INSANE`) matching `HARD` numeric stats, lives (`1`), pulse speed (`5.0` tiles/s), and map generation while unlocking a full suite of `INSANE`-only tactical Enemy AI upgrades (leaving `EASY`, `MEDIUM`, and `HARD` behaviour untouched, with `0` extra wire bytes):
    1. **Supply-Line Chokepoint Cutting:** `30%` of non-flanker L1–L2 Capturers target high-impact Ally blue supply bridges (`>= 3` downstream tiles) detected via cached single-pass iterative Tarjan articulation-point scanning rooted at all Ally POIs.
    2. **Green-Cover & Blue-Avoidance Heavy Capturers (`L3–L5`):** Shared multi-source packed-heap Dijkstra (`2` green cover / `3` exposed dark floor / `10` Ally blue tiles) so high-level Capturers hug infected corridors and detour around blue territory, paired with `O(1)` green-cover tie-breaking for all `INSANE` units.
    3. **Target-Splitting & Anti-Clumping:** Round-robin player splitting for Attackers and per-POI static-BFS splitting for Capturers, plus `_units_by_pos` lane spreading (`< 2` same-team units within `+1` / `+2` detour) instead of single-file clumping.
    4. **Laser-Line Dodge (Assassins & `L3–L5` Attackers):** Per-tick unobstructed 8-tile player `aim_dir` danger set with `prev_pos` anti-oscillation and green-cover dodge preference.
    5. **Opportunistic Nearby Undefended Flag Grab:** Any non-Assassin `INSANE` Enemy within `4` real maze steps of an Ally/Neutral `3×3` flag core (`5` for `5×5` center HQ) immediately dives onto the flag (preferring non-blue doorways) whenever `blue_steps < unit.level`.
    6. **Dynamic Situation-Aware Tactical Stray Batches (`100% CAPTURER`):** Scales dynamically between **Weak-Point Strikers** (hitting `2–4` weakest POIs simultaneously from quiet low-player-activity green pockets `6–18` steps away), **Chokepoint Cutters** (staged `<= 14` steps from Ally bridges), and **Quiet-Frontline Capturers** (Morton-spread focusing on unwatched fronts).
- **Per-Difficulty Theme Colors & Hover `+` Corner Toggle (`ui_app.py`, `docs/index.html`):**
  - Selected Lobby difficulty buttons now highlight in distinct colors on both Desktop and Web: **`EASY`** (green), **`MEDIUM`** (yellow), **`HARD`** (red), and **`INSANE`** (purple).
  - Hovering the 3rd difficulty button as host reveals a compact top-right **`+`** corner toggle (neutral grey on `HARD`, golden **`+`** on `INSANE`) to switch between `HARD` and `INSANE` (hidden immediately when mouse leaves; touch-device fallback on Web).

## [1.4.8] - 2027-01-02

### Added
- **Individual 2-Page Leaderboard & Territory Timelapse + GIF Export (`ui_app.py`, `docs/index.html`, `.gitignore`):**
  - Post-game Leaderboard is now **individual per player** (each player switches pages or returns to Lobby independently without being yanked by the host; incoming `LOBBY_STATE` is cached safely while viewing results).
  - Page 1 keeps standalone `[ VIEW TERRITORY TIMELAPSE -> ]` and `[ RETURN TO LOBBY ]` controls; Page 2 renders a recorded `1s`-interval territory replay (`1x/2x/3x/5x (default)/10x/20x` speeds, scrubber, live `[ WALLS: ON/OFF ]` toggle, Page-2-only key hints, and a 16-frame BFS **Victory Flood** finale filling dark tiles with the winner's territory).
  - Added zero-dependency `512px` animated **GIF89a + LZW** export (Desktop saves under gitignored `timelapses/`, Web triggers direct download).
- **3-Second Teammate Stand-On Revive & Downed Callout (`ground_defense_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Standing on a knocked-out teammate now channels a free **3.0s** revive (resets if the teammate steps off), displayed with a `50px` `#facc15` `solid_neon` progress bar and a raised bold `15px` `REVIVE` callout with 3 stacked downward `v` arrows pointing directly at the downed player. Clicking `[ REVIVE ]` remains instant at `-1` life.
- **Shop & Revive Hover Tooltips (`ui_app.py`, `docs/index.html`):**
  - Hovering Medkit, Reinforcement, or Revive gently dims the backdrop (`20%` opacity, `300ms` fade-in) and displays an 8-bit tactical tooltip card; fixed yellow/red coin count spacing above shop cards.
- **Smarter Backline Flanker AI (`ground_defense_engine.py`):**
  - The 50% random backline stray Capturers now target the least-defended Ally/Neutral POIs anywhere on the map using cached Blue-tile-avoiding weighted Dijkstra (`max(25, N)` penalty, `1.2s` territory-signature cache, `<= 2` rebuilds/tick).

### Changed
- **Enemy Contact Damage (`ground_defense_engine.py`):** Scaled normal Enemy unit player contact damage to **`20 + 5 × (level - 1)`** (`L1=20` → `L5=40`), keeping 4-Star Assassins constant at **`25 HP`**.
- **60 FPS Low-HP Vignette Optimization (`ui_app.py`, `docs/index.html`):** Replaced full-screen per-frame gradient draws with 4 cached `SRCALPHA` edge strips on Desktop (`6×–8×` faster, `< 1.1 ms/frame` at 1080p) and GPU-composited CSS `div` overlays (`#gd-low-hp-layer`, `#gd-hit-flash-layer`) on Web.

### Fixed
- **Multi-Game & High-Player-Count Room Disconnects (`workers/relay/src/index.js`, `net_host.py`, `net_client.py`, `ground_defense_engine.py`, `maze_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Added zero-cost Worker `setWebSocketAutoResponse` ping/pong, **15s host-disconnect grace alarm**, SHA-256 secret-verified host reconnect superseding without kicking guests, `peer_sync` ghost cleanup, and ungraceful DO eviction recovery (deployed live on `maze-battle-relay`).
  - Added 25s host & client WS-only keepalives, bounded host relay auto-reconnect preserving healthy P2P channels, WebRTC `"disconnected"` immediate WS fallback + `2.5s` teardown, `is_host` rate-limit/loopback exemptions, monotonic `match_id` gating on `GAME_START`/`STATE_UPDATE`, `asyncio.to_thread` maze generation, `aiortc` `bufferedAmount` backpressure guards, GD tick CPU/BFS throttling + `<= 320`-tile removal chunking + spatial unit indexing, and `500ms` revive button debounce.

## [1.4.7] - 2027-01-02

### Added
- **Client-Owned `0 ms` Movement Across All Gamemodes (`protocol.py`, `maze_engine.py`, `ground_defense_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Added `MOVE_POS` (stepping trail up to 16 tiles) with zero snap-backs during active play, optimistic local tile painting (Ground Defense Blue tiles & Tiles Coloring), bounded open-wall BFS bridging for dropped packets, and idle drift healing.
- **Dual WebRTC DataChannel & ICE-Gathering Audit (`net_host.py`, `net_client.py`, `docs/index.html`):**
  - Added true-UDP `"maze-fast"` (`ordered: false, maxRetransmits: 0`) for `MOVE_POS`, `MOVE`, `AIM`, `PING`, `PONG` (showing `[P2P-UDP]` in `[ DEV ]`), keeping `STATE_UPDATE`, `SHOOT`, shop, and lifecycle packets on reliable direct P2P `"maze-battle"` / WS.
  - Fixed `aiortc` `icegatheringstatechange` listener registration race and split STUN servers into per-URL `RTCIceServer` entries (`2.5s` gather timeout).
- **Instant Local Laser + Straight-Ray Favor-the-Shooter (`ground_defense_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Instant `0 ms` 8-tile local laser beam & SFX (deduped against host echoes even at `>300 ms` RTT) and reliable `SHOOT` with unobstructed straight cardinal ray (`perp == 0`) lag assist + bidirectional wall-edge checks (diagonal/off-axis hits strictly removed).
- **Ground Defense Damage Hit Flash & Low-HP Creeping Red Vignette (`ui_app.py`, `docs/index.html`):**
  - Cached 60 FPS `edge_vignette` hit flash (`#ef4444`, `0.43` peak, `50/25/590ms`, `23%` spread, damage-scaled) and steady low-HP creeping red screen edges (`<49%` HP, `0.81` max opacity, `52%` spread, zero heartbeat pulse).

### Fixed
- **Stuck-Direction & Movement Audit (`ui_app.py`, `docs/index.html`):** Added Desktop live OS key/mouse watchdog, focus/F11/KO/modal clears (ignoring `APPMOUSEFOCUS` mouse-leave), Web `document.hasFocus()`/`visibilitychange`/`pagehide`/`contextmenu`/`pointercancel`/`dragstart` clears, Shift/layout `keyup` fallbacks (never canceling held WASD on GD arrow-aim), countdown hold-through on `GO!`, and modifier guards preserving rebound keys.

### Changed
- **Hold-Move & Hold-Shoot Tuning (`ui_app.py`, `docs/index.html`):** Faster hold-move delay (`0.18s → 0.12s`), `+20%` faster held WASD (`7.0 → 8.4 tiles/s` with 60 Hz drift-compensated accumulator), and faster hold-shoot (`3 → 6 shots/s`).

## [1.4.6] - 2027-01-01

### Added
- **Animated Ground Defense Guided Camera-Zoom Tutorial (`settings_store.py`, `ui_app.py`, `docs/index.html`):**
  - Purely local, non-blocking 7-slide guided tour (`YOUR BASE`, `ENEMY BASES`, `ENEMY UNITS`, `TERRITORY & INFECTION`, `HP, LIVES & COINS`, `SUPPLY SHOP`, `GAMEPLAY`) with smooth camera pan/zoom (`cameraPanSpeed = 7`), glowing `14px` cutout spotlights (`0.60` backdrop dim) on live map targets & HUD rects, `680ms` Silkscreen fade-in callout cards, and `5s` auto-advance progress bars.
  - Auto-starts right after the `3-2-1` countdown on a player's first Ground Defense match (`show_gd_tutorial = true` by default in `settings.json` / `localStorage`); completing Slide 7 permanently marks it done, while `[ SKIP ]` / `ESC` skips temporarily for the current match only.
  - Added a **`[ HOW TO PLAY ]`** replay button in the Ground Defense top bar and a **`SHOW GD TUTORIAL: [ ON ] / [ OFF ]`** toggle in Settings → Camera & Display (full Desktop & Web parity).
  - Seeded a 1-tile ring of Ally blue tiles surrounding every starting Ally POI at Ground Defense match start (also targeted cleanly by Tutorial Slide 4), locked tutorial slide targets on entry so Slide 2 stays steady, rendered Slide 7 as a clean full-map overview with no dimming/outline, removed the extra decorative heart beside `HP`, and dynamically sized top-bar & tutorial buttons so labels never truncate to `...`.

## [1.4.5] - 2027-01-01

### Fixed
- **Ground Defense Assassin Per-Spawner Cooldown (`ground_defense_engine.py`):**
  - Moved `assassin_cooldown` (`20s` Easy / `15s` Medium / `10s` Hard) check & reset from the target POI being neutralized onto each of the 3 closest other Enemy POIs (`src_poi`, distance order tie-broken by `poi.id`), skipping on-cooldown spawners without substituting a 4th farther base, starting cooldown even on failed `50%/50%/75%` rolls, and resetting `target_poi.neutralize_timer = 0` on trigger.

### Changed
- **Ground Defense Connected-Player & Maze-Size Scaling (`ground_defense_engine.py`, `protocol.py`, `ui_app.py`, `docs/index.html`):**
  - Scales dynamically with connected player count `P_eff = clamp(connected_players, 1, 5)` (KO'd teammates still count; `P = 5..9` stays constant, `P = 1` keeps current baseline):
    - **Stray batches (linear `+50%`/player, max `60`):** Easy `5–10 → 15–30`, Med `8–15 → 24–45`, Hard `10–25 → 30–60`; **global stray cap** = `2 × max_batch` (`50` at Hard `P=1` → `120` at Hard `P=5..9`, displayed live in `[ DEV ]` HUD).
    - **Stray unit role:** All stray batch enemies now spawn as **`CAPTURER`** (POI-spawned enemies keep `attacker_probability()`).
    - **Enemy POI spawn interval (non-linear):** Easy `8→4s` → `4.8→2.0s`, Med `7→3s` → `4.2→1.5s`, Hard `5→2s` → **`3.0→1.0s`** at `P=5..9`.
    - **Pulse cap per POI (non-linear):** Easy `3 → 6`, Med `4 → 7`, Hard `4 → 7` at `P=5..9`.
    - **Red coins:** Flat **`60s`** lifetime + **`3s`** blink (despawns at `63s`), **`5s`** delayed respawn at a new random tile on timeout despawn; cap scales with maze size + `P_eff` (`35×35`: `4` at `P=1` → `7` at `P=5..9`; `100×100`: `15 → 26`) with periodic spawn interval `240s / cap`.
- **Ground Defense Shop Costs (`ground_defense_engine.py`, `ui_app.py`, `ui_gd_render.py`, `docs/index.html`):** Raised Medkit to **`100Y + 1R`** (was `50Y + 1R`) and Reinforcement to **`200Y`** (was `120Y`).

## [1.4.4] - 2026-12-31

### Added
- **Optional WebRTC DataChannel P2P (`net_host.py`, `net_client.py`, `docs/index.html`, `workers/relay/src/index.js`, `setup.ps1`):**
  - Guests automatically upgrade from the double-hop Cloudflare WebSocket relay (`MB2-`) to a direct 1-hop UDP/SCTP WebRTC DataChannel (`"maze-battle"`) using the existing Cloudflare Worker for `RTC_OFFER`/`RTC_ANSWER`/`RTC_ICE` signaling (up to 64 KB signaling envelopes, keeping the strict 4 KB cap for gameplay packets).
  - Cuts real network RTT by **50%+** for regional players (e.g. Vietnam ↔ Singapore) and **~95%** on LAN/same-PC while keeping the Python Host 100% authoritative.
  - Gracefully optional (`aiortc>=1.9,<2` best-effort wheel install in `setup.ps1`, native `RTCPeerConnection` in browsers): if `aiortc` is absent or strict NAT blocks P2P, clients silently stay on the `MB2-` WebSocket relay with zero errors.
  - Buffers trickle `RTC_ICE` candidates on the host until `setRemoteDescription` completes so browser-to-desktop NAT traversal succeeds reliably.
- **Sequence-Numbered Client Prediction, Authoritative Reconciliation & Sub-Tile Glide (`protocol.py`, `maze_engine.py`, `ground_defense_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Clients tag every `MOVE` with monotonic `seq`, servers echo `last_move_seq` per player (even on wall/cooldown/countdown blocks) and drop stale out-of-order `seq <= last_move_seq` moves, and clients replay only unacknowledged moves on top of authoritative `(x, y)` — delivering **`~0 ms` perceived movement latency** with zero rubberbanding or diagonal snap-backs.
  - Added monotonic `state_seq` on `STATE_UPDATE` so late WS frames arriving during a WS → P2P switch never rewind a newer snapshot.
  - Added smooth exponential sub-tile visual interpolation (`1 - exp(-dt * 24)`) for local and remote players, plus predicted local positioning for Ground Defense mouse aim and minimap tracking.
- **Live `PING` / Transport Telemetry (`net_host.py`, `net_client.py`, `ui_app.py`, `docs/index.html`):** Added `PING`/`PONG` EWMA RTT tracking (`2.0s` interval) and compact `NET: <N>MS [P2P|RELAY|LOCAL]` readout inside the `[ DEV ]` HUD.
- **Project Quality Contract (`CONSTRAINTS.md`, `AGENTS.md`, `tests/test_net_latency.py`):** Locked measurable test, latency, payload (`≤ 12 KB`), broadcast rate (`≤ 30 Hz`), prediction reconciliation, and P2P fallback gates.

### Fixed
- **Guest Join / Start Crash (`ui_app.py` — `crash.log`):** Clamped `fade_rem` (`0..1`) and `you_alpha` (`0..255`) in `_render_you_callout` and snapped `_you_callout_fade_end = now + 1.6` when server countdown ends early under network jitter, eliminating `ValueError: invalid color argument` crashes for joining guests.

## [1.4.3] - 2026-12-31

### Fixed
- **Eliminated Guest-Only Lag & 6s Relay Queue Backlog (`net_host.py`, `ground_defense_engine.py`, `ui_app.py`, `docs/index.html`):**
  - Coalesced host `STATE_UPDATE` broadcasts to **`≤ 30 Hz`** (stopped firing full state broadcasts on every `AIM` packet) and bounded `_relay_outbox` (`maxsize=32`, dropping oldest stale `STATE_UPDATE` broadcasts under uplink backpressure while preserving `WELCOME`/`ERROR`/`GAME_OVER`).
  - Added Ground Defense pulse `flat_path` delta caching by `pid` across host, Desktop, and Web (`[pid, progress, flat_path]` sent once on launch, compact `[pid, progress]` thereafter), cutting GD state payload size by **~70%**.
- **Eliminated "Unmovable" Corner Lockouts & Jitter Drops (`ui_app.py`, `docs/index.html`, `maze_engine.py`, `ground_defense_engine.py`):**
  - Stopped `_pred_chain` / `predChain` from ever dropping or blocking `MOVE` packets (strictly audio feedback now, always forwarding `MOVE` to host).
  - Raised server `move_tokens` burst cap from `3.0` → **`6.0`** (keeping `15.0/s` steady limit) so relay jitter bursts never silently drop moves.
- **Zoomed Render Optimization & Snappier Camera (`ui_app.py`, `docs/index.html`):**
  - Viewport-culled zoomed Tiles Coloring cells, Ground Defense enemy/ally tiles, and POI hazard zones; cached the minimap background surface (`≤ 10 Hz` dirty redraws) to restore smooth 60 FPS when zoomed on large maps.
  - Raised Lock-on-Player camera follow smoothing from `4.0` → **`12.0`** (`83 ms` response) on both Desktop and Web.
- **Cloudflare Relay Region Pinning (`workers/relay/src/index.js`):** Added `{ locationHint: "apac" }` to `env.MAZE_ROOMS.get(...)` and redeployed `maze-battle-relay` (`v1.4.3`).
- **Crash Diagnostics & Lobby Hardening (`main.py`, `run.bat`, `ui_app.py`):** Added fatal exception logging to `crash.log` in `main.py` (with `pause` on non-zero exit in `run.bat`), hardened `_handle_lobby_state` / `_render_lobby` against `None`/missing fields, and set `local_player_id` before applying `welcome["lobby"]`.

## [1.4.2] - 2026-12-31

### Fixed
- **Reverted Visual Client-Side Movement Prediction (`ui_app.py`, `docs/index.html`):** The `v1.4.1` visual prediction rendered the local player, aim origin, and camera at an optimistic tile up to 3 steps ahead of the server, which could snap players backwards (teleport / rubberband / diagonal jumps) whenever the prediction chain filled up or desynced under relay latency. Movement rendering is back to authoritative server positions (as in `v1.4.0`); the wall-checked prediction chain once again only drives the instant move / wall-bump sound (`0.25s` expiry).

## [1.4.1] - 2026-12-31

### Fixed
- **Zero-Latency Visual Client-Side Movement Prediction (`ui_app.py`, `docs/index.html`):** Local player rendering, Ground Defense mouse-aim origin, and Lock-on-Player camera tracking now use the wall-checked `predChain` head (`0.35s` reconciliation TTL) so remote Web and Desktop guests see `WASD` movement immediately (`0 ms` perceived latency) while the Host remains 100% authoritative.

## [1.4.0] - 2026-12-31

### Added
- **Persistent Settings Screen (`settings_store.py`, `sound_fx.py`, `ui_app.py`, `docs/index.html`):**
  - Accessible from Title, Lobby, and In-Game (`ESC` closes the modal without leaving an active match), persisted automatically to `settings.json` (Desktop, gitignored) and `localStorage` (Web).
  - **Audio Tab:** Master Volume (`0–100%`) + Mute, SFX Volume (`0–100%`), `[ TEST SFX ]` A-major chime + click, segmented output meter, and `EFFECTIVE OUTPUT: XX%`.
  - **Controls Tab:** Rebindable `Move Up/Down/Left/Right`, `Shoot`, `Medkit`, `Reinforcement`, `Fullscreen` (Desktop), and **`Camera Mode (F)`** with live conflict detection, plus `AIM MODE` (`[ MOUSE + ARROWS ]` / `[ ARROWS ONLY ]`).
  - **Camera & Display Tab:** `Camera Mode` (`Full Maze` / `Lock on Player`), `Default Zoom` (`1.0×–3.0×`), adjustable `Scroll Wheel Zoom Step` (`5%–35%`, default `25%`), `Max Zoom Limit` (`2.5×–5.0×`, default `4.0×`), `Smooth Camera Follow` (`ON` = `lerp 4.0` / `OFF` = instant snap), and `Font Scale` (`100% / 115% / 130%`).
- **In-Game Camera Zoom, Full-Viewport & Minimap (`ui_app.py`, `docs/index.html`):** Works across all playable gamemodes with `Lock on Player` default, `True Center` framing, **full-viewport zoomed map** filling the entire arena below the top bar with HUD layered cleanly on top, scroll wheel & `-`/`+`/`0` quick-zoom, `F` camera-mode toggle, exact screen-to-world mouse aim inversion, crisp pixelated zoom walls, Dual Shop moved to bottom-left beside the HP bar, and an automatic bottom-right minimap overlay when zoomed `> 1.4×`.
- **Tiles Coloring `TAKE OVER TILES` Option (`protocol.py`, `maze_engine.py`, `ui_app.py`, `docs/index.html`):** New host lobby toggle allowing players to steal opponents' colored tiles (`+1` mover / `-1` previous owner, live tile-cache overwrite) and running the match until `TIME_UP` instead of ending early on `BOARD_CLEARED`.
- **New Ground Defense Enemy Unit — Assassin (`ground_defense_engine.py`, `ui_gd_render.py`, `ui_app.py`, `docs/index.html`, `sound_fx.py`):**
  - Fatter 4-pointed star (`1.4×` scale, `0.36` inner sharpness, green fill + `1px` red outline), `1 HP`, **`2×` normal max speed cap**, **immune to both Ally blue tiles and Ally AI units** (only player lasers kill them), and chases the player neutralizing an Enemy POI via cached shortest-path BFS.
  - Local per-Enemy-POI trigger after **`2.0s`** of a player neutralizing an Enemy POI (**`20s / 15s / 10s`** per-POI cooldown on Easy / Medium / Hard, so 2 players capturing 2 opposite POIs can both trigger independent Assassins); up to **3 nearest other Enemy POIs** each roll **`50% / 50% / 75%`** individually, playing `assassin_spawn` SFX **locally to the capturing player only**.

### Changed
- **Typography & Scrollable Restyled Lobby (`ui_app.py`, `docs/index.html`):** Switched body, buttons, inputs, HUD, Squad, Shop, and Dev Console to cleaner, larger `Silkscreen-Regular` (`400`, `20px` body / `12px` HUD / `11px` micro), reserving `Silkscreen-Bold` (`700`, `19px`) for panel headers and `Press Start 2P` (`34px`) for Hero Titles; restructured Lobby into full-width `ROOM CODE` header, 2-column `PLAYERS` + scrollable `MATCH SETTINGS` (`2×` row spacing + vertical scrollbar + `NEUTRAL FLAGS: [ LOW ] [ NORMAL ] [ HIGH ]` scaling non-linearly with maze size), and `[ LEAVE ROOM ]` / `[ START MATCH ]` footer.
- **Ground Defense Visuals (`ui_gd_render.py`, `ui_app.py`, `docs/index.html`):**
  - Replaced solid square POI borders with seamless, edge-to-edge scrolling 45° **team-colored diagonal hazard stripes** (`11px`, `0.32` opacity, Enemy `#22c55e`, Ally `#38bdf8`, Neutral `#94a3b8`, rising capture fill, zero black outer border gap) beneath white maze walls.
  - Added `400ms` `easeOutCubic` center-out **tile-grow animation** (`0.10 → 1.0`) for newly infected Enemy tiles (`enemy_only`).
- **Ground Defense Pacing & Scaling Reworks (`ground_defense_engine.py`, `protocol.py`):**
  - **Game Start, Captures & Exponential Ally Timer:** Every starting Ally & Enemy POI immediately spawns 1 unit right when play begins (after countdown); newly captured Ally POIs wait **`5.0s`** before spawning their first unit, and ongoing Ally POI spawn intervals scale **exponentially** with Ally POIs owned (**`5.0s`** at 1 Ally POI → **`30.0s`** at `MAX_POIs / 2` across all difficulties); Enemy captures rely on the global respawn timer (0 instant extra units).
  - **Non-Linear Maze-Size Scaling:** Red coin cap scales non-linearly (`4` at `35×35` → `15` at `100×100`), and `NEUTRAL FLAGS` (`LOW / NORMAL / HIGH`) scale non-linearly (`4/6/8` at `35×35`, `6/9/12` at `50×50`, `13/20/27` at `100×100`).
  - **Infected Tile Spread:** Per-POI active pulse cap **`3 / 4 / 4`**, shot delay when under cap **`0.5s / 0.3s / 0.1s`**, speed **`3.0 / 4.0 / 5.0` tiles/s** (Easy / Normal / Hard), infinite range.
  - **Exponential Enemy Spawn Timer:** Replaced linear scaling with a concave exponential curve (`lam = 2.0`, steepest drop near 1 POI) — **Easy `8s → 4s`**, **Normal `7s → 3s`**, **Hard `5s → 2s`** (matching `2, 3.1, 3.9, 4.4, 4.8, 5s` on Hard).

## [1.3.11] - 2026-12-30

### Added
- **Permanent Cloudflare Workers + SQLite Durable Objects WebSocket Relay (`workers/relay/`, `protocol.py`, `net_host.py`, `net_client.py`, `ui_app.py`, `docs/index.html`):**
  - Replaced ephemeral `trycloudflare.com` Quick Tunnels (`cloudflared.exe`) as the default public transport with a permanent `$0` free-tier Cloudflare Worker + SQLite-backed `MazeRoom` Durable Object using the WebSocket Hibernation API (`wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev`).
  - Added short 6-character Crockford Base32 room codes (**`MB2-XXXXXX`**) with lookalike normalization (`I`/`L` → `1`, `O` → `0`) across Desktop and Web, reducing room creation to **`~0.5s`** with zero per-room DNS provisioning and zero `cloudflared.exe` required for hosts or friends.
  - Host PC remains 100% authoritative (`maze_engine.py` and `ground_defense_engine.py` untouched) with a `0 ms` localhost fast-path (`127.0.0.1`) for the host's own window, single-envelope authenticated `cids`-scoped `broadcast` fan-out, and automatic `MBL-` local LAN fallback when offline (preserving `MB1-` client-side decode compatibility).
  - Security guardrails on the relay: Origin allowlist (`https://simonfrosty.github.io`, `localhost`, `127.0.0.1`, `null`, desktop clients), `X-Host-Secret` host ownership (`401`/`409` anti-spoof, relay peers can never claim `is_host=True`), guest capacity cap (`12`, `429`), `4 KB` guest / `1 MB` host size limits, `120 msg/s` guest rate limit (`1008`), reciprocal WebSocket close handshake, and clean `404`/`429`/`403` client error messages.

### Changed
- **Zero-`cloudflared` Setup (`setup.ps1`, `ui_app.py`, `docs/index.html`):** Removed `cloudflared.exe` download/install from `setup.ps1`, updated Desktop and Web Title/Lobby copy and `MB2-XXXXXX` placeholders, and updated HTTPS mixed-content hints to reference `MB2-` relay codes.

## [1.3.10] - 2026-12-30

### Changed
- **Dynamic Global Enemy Spawn Timer & 20s Ally POI Spawn (`ground_defense_engine.py`):**
  - Lowered independent Ally POI unit spawn timers from `30s` → **`20s`**.
  - Replaced per-POI `30s` Enemy unit timers with a single **global Enemy respawn timer** that spawns 1 Enemy unit at a random Enemy POI (inheriting that POI's level `L1..L5`, respecting the `2 × enemy_pois` cap). The interval scales linearly with **Enemy POIs owned** from `5+` POIs (`±2s` jitter) down to `1` POI (`±1s` jitter): **Easy `8s → 6s`**, **Medium `8s → 4s`**, **Hard `6s → 4s`**, clamping down immediately when POIs fall and re-rolling cleanly on `0 → 1` transitions.
- **Reworked Infected Tile Spread Mechanic (`ground_defense_engine.py`, `protocol.py`, `docs/index.html`):** Replaced continuous pulse rates with a per-POI active pulse cap (**Easy `2` / Medium `2` / Hard `3`**), per-POI shot cooldown when under cap (**`0.75s` / `0.6s` / `0.5s`**, staggered at match start), updated pulse speeds (**`2.5` / `3.5` / `5.0` tiles/s**), and **infinite** travel range and spread radius across all difficulties.
- **Enemy Stray Batch Spawn Rework (`ground_defense_engine.py`):** Stray waves now spread **50% across the overall green frontline** (Morton-stratified evenly around the infected perimeter instead of clustering near Ally POIs) and **50% uniformly random across all green tiles**, with travel speeds drawn from the **high end** of the enemy speed range (`1.10–1.50` base).
- **Red Coin Despawn & 5-Second Blink Warning (`ground_defense_engine.py`, `ui_app.py`, `ui_gd_render.py`, `docs/index.html`):** Uncollected red coins blink at `5 Hz` after **60 seconds** alive (`60s–65s`) on both Desktop and Web, then despawn at **65 seconds** (`-1` active coin so periodic waves can spawn fresh coins elsewhere).

### Fixed
- **Fast Room Creation & Cloudflare Quick Tunnel DNS Regression (`net_host.py`, `net_client.py`):**
  - Removed premature host-side DNS polling (`_wait_for_tunnel_dns_ready`), which had added ~7s to room creation and poisoned `1.1.1.1` / `dns.google` recursive negative DNS caches (`NXDOMAIN`) before Cloudflare finished publishing new subdomains. Host now waits briefly (up to `3.0s`) for `cloudflared`'s own `Registered tunnel connection` stderr line (zero DNS queries) and excludes `api.trycloudflare.com` / `www.trycloudflare.com` from tunnel URL parsing.
  - Kept DoH fallback strictly client-side (triggered only on OS DNS errors) and added `https://dns.alidns.com/resolve` as a 3rd independent JSON DoH resolver after `1.1.1.1` and `dns.google`.
- **Dev Console Parity (`ui_app.py`, `docs/index.html`):** Synced `CAP/CD` pulse telemetry formatting, `ally_next_spawn` / global `enemy_next_spawn` `SPAWN` row keys, and `3.5` tiles/s default fallback pulse speed across Desktop and Web.

## [1.3.9] - 2026-12-30

### Added
- **Desktop `F11` Fullscreen Toggle (`ui_app.py`):** Press `F11` on any screen (Title, Lobby, In-Game across all modes, or Leaderboard — even while a text input is focused) to toggle borderless desktop fullscreen on/off cleanly while restoring your previous window size, re-applying cached Win32 icons, and invalidating/rebuilding board render caches.

### Changed
- **Ground Defense Extended Infection Range (`ground_defense_engine.py`):** Increased Enemy POI neoplasm pulse reach to `1.4 × N` max travel steps and `1.2 × N` Chebyshev radius (where `N` is the current maze size), allowing unchecked Enemy bases to creep across the full maze along winding corridors.

### Fixed
- **Intermittent `[Errno 11001] getaddrinfo failed` Room-Join Failure (`net_host.py`, `net_client.py`):**
  - Host now waits briefly (up to `7.0s` via DoH, without querying OS DNS on clean `NXDOMAIN` to avoid poisoning Windows's negative DNS cache) for Cloudflare Quick Tunnel DNS propagation before exposing a new `MB1-` room code.
  - Desktop client now retries DNS failures with short backoff and falls back to DNS-over-HTTPS (`1.1.1.1` / `dns.google`, global unicast IPs only, fail-closed proxy guard) while preserving strict TLS certificate verification, SNI, and `Host` headers.
  - Hardened `cloudflared` tunnel lifecycle: unexpected tunnel exits during lobby or mid-match now flip `tunnel_active` atomically under lock and surface a clamped `TUNNEL_CLOSED` warning (queued until returning to Lobby if it dies mid-match).
- **Ground Defense Open-Adjacent Blue-Tile Spread (`ground_defense_engine.py`):** Stepping onto a neutral tile that has an open-passage (no wall) adjacent owned blue tile or Ally POI now immediately paints it blue and restores `can_paint = True`, even after previously stepping off blue territory (still blocked across walls, enemy tiles, and non-Ally POIs).

## [1.3.8] - 2026-12-30

### Changed
- **Maze Generation `V1` Default & `V2 (EXP)` Redesign Across All Playable Modes:** `V1` (non-mirrored in Ground Defense, with comb-stub cleanup to reduce jagged 1-tile walls) is now the default generator across **all 3 playable gamemodes**, and **`MAZE GEN: [ V1 ] [ V2 (EXP) ]`** is exposed under Lobby Developer Mode for all 3 modes on Desktop & Web. `V2 (EXP)` drops `2–3` tile wide avenues in favor of strictly 1-tile-wide pure-DFS recursive-backtracker corridors with intersection spacing (`-58%` crossroads, `3.2–3.6` avg unbranched corridor runs, zero open plazas, 100% reachability & outer-frame connectivity).
- **Reworked Reinforcement Item (`120Y`, `10s` Cooldown, `×6` Uncapped Blue-Tile Drop):** Buying Reinforcement now costs `120` Yellow (`10.0s` cooldown), ignores the Ally unit cap, and immediately deploys **6 Level-1 Ally units** on the nearest owned blue tiles around the player (with an `x6` badge on both Desktop & Web shop cards).
- **Faster Hold-to-Move (`0.18s` → `7 tiles/s`) Across All Gamemodes:** Reduced the initial hold delay (`0.35s → 0.18s`) and raised steady hold speed (`6 → 7 tiles/s`) on both Desktop & Web.
- **Larger Ground Defense HP Bar & `SQUAD` Sidebar:** Enlarged the bottom-left 8-bit HP bar, hearts, coins, and top-right `SQUAD` sidebar (`268px` wide at normal viewports, stepping down cleanly at `<= 1020px` / `840×640`) across Desktop & Web.

### Fixed
- Fixed the `comb_leaves` Python truthiness bug in `generate_maze_v2`, distinguished `V2 SPARSE` vs. `V2 DENSE` density pruning, eliminated rare `>50%` corner-spread outliers on `V2` Ground Defense maps, and added Web `x6` badge + `1020px` responsive sidebar parity.

## [1.3.7] - 2026-12-30

### Added
- **Maze Generation v2 (`maze_engine.py`, `protocol.py`):** Introduced momentum-carved mazes (`3–5+` tile straight corridor runs with `78%` continuation bias) paired with jagged 1-tile comb-stub cleanup. Tiles Coloring & Escape Master enforce strictly 1-tile-wide corridors and expose a Lobby Developer Mode **`MAZE GEN: V1 / V2`** toggle on Desktop & Web (keeping `V1` as default), while Ground Defense adds wider `2–3` tile combat avenues and floating-stick cleanup.

### Changed
- **Non-Mirrored Organic Ground Defense Mazes:** Retired 4-way mirroring across Easy, Medium, and Hard in favor of non-mirrored Maze Gen v2 (`V2-ASYM`), using an 8-candidate spread balancer to keep center-to-corner distances fair without mirror symmetry.
- **Per-POI Time-Based Enemy Leveling (`L1 → L5`):** Replaced global unique-POI leveling with independent hidden per-POI upgrade timers (Easy `15/30/40/60s`, Medium `10/20/30/40s`, Hard `10/15/20/20s`; resets to Level 1 on neutralize/recapture; summarized in the `[ DEV ]` Console `E-LVL` row).
- **Dynamic `ATK/CAP` Ratio (`10% → 70%`):** Scales linearly from `10%` Attacker / `90%` Capturer at match start up to `70%` / `30%` at `total_pois - 1`.
- **Ally-Scaled Frontier Stray Batches (Cap `50`):** Raised the stray Level-1 unit cap (`40 → 50`); batch size now scales with Ally POIs owned (Easy `5–10`, Medium `8–15`, Hard `10–25`) and spawns randomly within the closest `30%` Ally-facing green frontier band (with deterministic tiebreaking).

### Fixed
- Preserved the host's non-Ground `maze_gen` selection when browsing Ground Defense in Developer Mode, hardened Desktop `E-LVL` formatting against `None`, and tightened DENSE corner-distance outliers via 8-candidate sampling.

## [1.3.6] - 2026-12-30

### Added
- **In-Game Developer Mode Live Stats Console (Desktop & Web):** When `DEVELOPER` mode is active in Ground Defense, the host attaches live `dev_stats` telemetry to `STATE_UPDATE` (`0` extra wire bytes in normal games), and both clients render a collapsible **`[ DEV ]`** checklist tab (also toggleable via **`F3`** or **`` ` ``**) to toggle and pin any of 10 live engine metrics (`Enemy ATK/CAP ratio`, `Enemy level & unique POIs`, `Last stray batch count & next batch timer`, `Enemy POI & stray unit counts/caps`, `Ally unit counts/caps`, `Pulse rate/speed/active count`, `Next POI spawn timers`, `Enemy/Ally tile coverage %`, `Yellow coin pool rate & red coin timer`, and `Server tick ms / maze kind`).
- **Dual Maze Structures & Randomized Opposite-Side Starter Layouts:**
  - **Easy (`3 Ally / 1 Enemy`) & Medium (`3 Ally / 2 Enemy`):** Preserves the 4-way equal-distance symmetric maze around the fixed `5×5` center POI while randomly picking one of the 4 map sides (`LEFT`/`RIGHT`/`TOP`/`BOTTOM`) for the 3 clustered Ally starter POIs and placing Enemy starter POIs far apart on the opposite side.
  - **Hard (`2 Ally / 3 Enemy`):** Uses a 100%-reachable **asymmetric** maze with fixed `5×5` center POI, clustering **2 Ally starter POIs** near 1 randomly chosen corner while spreading **3 Enemy starter POIs** across the other 3 corners (with Hard-biased Neutral POIs).

### Changed
- **Enemy AI Speed (`1.5×` Overall):** Multiplied Enemy AI movement speed by `1.5×` across Easy, Medium, and Hard difficulties (`0.5625..3.375` Easy/Medium, `1.125..6.75` Hard; Ally AI speed unchanged).

### Fixed
- **Graceful Pulse Afterglow Tail-Out (Desktop & Web):** Finished neoplasm pulses now transition into a short client-side tail-out (`_gd_fading_pulses` / `state.gdFadingPulses`) so their `1.12×` wave swell and trailing green afterglow roll smoothly off newly infected tiles instead of cutting off abruptly when the server retires the pulse.

## [1.3.5] - 2026-12-29

### Added
- **DaVinci-Matched AI Unit Motion & Combat Animations (Desktop & Web):**
  - **2-Phase Spawn (`0.583s`, all AI units including stray):** Body eases in from `2.26× → 1.0×` with linear `0 → 1` fade over `0.233s`, followed by an expanding `0.35s` hollow shockwave ring (**white** for Ally, **red** for Enemy, `1.0× → 3.2×`, fading `1 → 0`).
  - **Fast-Out Zip Movement:** AI units glide between tiles using a snappy quartic fast-out curve (`1 - (1 - u)^4`, speed-scaled duration) matching `ally ui spawning.comp`.
  - **Death Ghost (`0.333s`):** Defeated AI units shrink smoothly (`1.0× → 0.57×`) and fade out at their final position.
- **Rolling `1.12×` Swell & Afterglow Tile Pulse (Desktop & Web):** Enemy neoplasm pulses now roll across infected corridors at constant `2 / 3 / 5` tiles/s with a `1.12×` scale bulge at the wave head and smooth green afterglow trailing behind (matching `tiles pulsating animation.comp`, strictly masked inside `3×3` / `5×5` POI boxes and limited to live infected tiles).
- **Cascading Minesweeper Tile-Rip Destruction (Desktop & Web):** Severed or destroyed green Enemy tiles and blue Ally tiles now cascade outward sequentially (`22ms/hop` BFS from the break point or neutralized base), peeling off with upward pop, drift, spin, gravity fall, and fade-out (capped at 96 chips while preserving nearest break-point tiles).
- **Split Ally vs. Enemy POI Capture SFX (Desktop & Web):** `POI_CAPTURED` now plays a bright celebratory A-major fanfare (`poi_capture_ally`) when allies capture a base and a deeper ominous horn (`poi_capture_enemy`) when enemies capture one.

### Changed
- **Mandatory `NEUTRAL` POI Transition State (`ALLY ↔ NEUTRAL ↔ ENEMY`):** Draining an Enemy POI (player or Ally AI) or Ally POI (Enemy AI) to `0%` HP now flips it to `NEUTRAL` first (`POI_NEUTRALIZED`), immediately pruning disconnected supply lines and clearing active pulses from neutralized Enemy POIs, while instant defender spawns trigger only when a team completes capturing `NEUTRAL` → `ALLY` or `ENEMY`.
- **Sharper Quiet `stray_spawn.wav` Blare:** Restored the crisp `12ms` attack on `sfx/stray_spawn.wav` + `docs/sfx/stray_spawn.wav` while keeping the lowered `0.38` playback volume.

### Fixed
- **Cascading Rip & Pulse Visual Edge Cases:** Preserved nearest `dist = 0..k` break-point chips when `> 96` tiles collapse at once, canceled pending rip chips whenever a cell is freshly re-painted or re-infected, seeded BFS cascades from `POI_NEUTRALIZED` base zones so neutralized Enemy bases collapse outward instead of backwards, guarded pulse rendering to live infected tiles only, and aligned Web/Desktop pulse peak RGB `(88, 206, 76)`.

## [1.3.2] - 2026-12-29

### Added
- **Playable Ground Defense Co-Op Gamemode (`1–9` Players, Desktop & Web):**
  - **4-Way Symmetric Equal-Distance Maze (`35×35+`):** Generates fair symmetric mazes around a `5×5` central HQ and `3×3` corner/neutral bases (`3–9` configurable neutral POIs, biased right on Hard) across `Easy`, `Medium`, and `Hard` difficulties.
  - **Multi-Source Reverse-BFS AI & Base Capture:** Scalable O(1) flow-field AI units (instant tile-blip movement + `0.28s` drop/fade spawn animation, `1.5×` speed on Easy/Medium and `3.0×` on Hard, immediate staggered first waves, and instant defender spawn on every POI capture). Ally units cleanse up to 3 infected tiles, capture Neutral POIs instantly, and hit Enemy POI center flags for `-25%` HP (flipping straight to Ally at `<= 0`). Enemy Capturers & fallback Attackers strike center flags and scale permanent unit levels on unique POI captures.
  - **Constant-Speed, Range-Capped Neoplasm Pulses & Supply Lines:** Enemy POIs emit single-tile pulses (`2 / 2 / 3` pulses/s launch rate, `2 / 3 / 5` tiles/s constant travel speed, `floor(N/3)` spread radius, `floor(N/2)` max corridor travel, hidden inside `3×3`/`5×5` POI boxes) that regrow from the exact break point when severed mid-flight; multi-POI supply-line pruning preserves any tile still connected to at least one same-team POI.
  - **Split Combat Controls, Dual Shop & Economy:** `WASD` movement, **Mouse Aim** (motion-only, coexisting cleanly with **Arrow keys**), **Left Mouse Button / `Space`** laser fire (up to `10 shots/s` rapid tap/click, `3 shots/s` held auto-fire, jammed on green infected tiles), shared team yellow-coin pool (`+1/s` per Ally POI, `+2/s` for center POI, split evenly across `2+` players), red coin waves, bottom-right **Medkit** (`50Y + 1R`, `30s` PvZ cooldown, `22.5 HP/s` through-wall heal, hotkey `1`/`KP1`) and **Buy Ally Unit** (`20Y`, `2s` cooldown, `10/POI` cap, hotkey `2`/`KP2`), plus KO/rescue & life-based `[ REVIVE ]`.
  - **8-Bit HUD, Smooth HP Bars & Combat Audio:** Compact `212px` static `SQUAD` sidebar, uniform Minesweeper-flag POIs, smooth animated HP bars + rolling HP numbers, trimmed global `stray_spawn.wav` batch-spawn blare (`120ms` fade-in), cheerful Ally-hit-POI chime, deep Enemy-hit-POI warning, and client-only local hurt SFX.
- **Controlled Hold-to-Move Across All Gamemodes (Desktop & Web):** Keeping OS repeat disabled for crisp single taps, holding `WASD` (and Arrows in Tiles Coloring & Escape Master) smoothly engages after `0.35s` at `6 tiles/s`.

### Changed
- **Minimalist Title & Lobby Declutter:** Removed verbose instructional subtext from Title and Room Lobby panels across Desktop and Web.

### Fixed
- **Online Rapid-Fire, Rate Limit & Laser Audio Stability:** Removed stale client `reload_cd` gating so `10/s` rapid fire works cleanly over tunnel RTT, added a `25 Hz` (burst `4`) mouse-aim packet throttle + raised host frame cap (`50 -> 100 frames/s`) to prevent `RATE_LIMITED` disconnects, replaced fixed-window laser SFX dedup with a pending-shot counter to eliminate double laser audio at `>= 90ms` RTT, unified `Space` + LMB hold-fire onto a single `3/s` timer, and allowed pre-holding movement/`Space` keys during the 3-second countdown on Desktop.
- **Uniform POI Flag Sizing & HUD Edge Cases:** Sized POI flags from a single board-wide cell scale on both Desktop and Web (fixing alternating `17px`/`18px` 1×-vs-2× flag jumps), enforced immediate spawn-tile AI collisions, clamped post-countdown `dt`, gated `apply_revive` `can_paint` on Ally territory, disabled Buy-Ally at the `10/POI` cap, and enabled scrollable Web `SQUAD` rows with clean `minHeight` resets between modes.

## [1.2.0] - 2026-12-29

### Added
- **Minimalist osu!-Style Right-Hand Live Leaderboard (Desktop & Web):** Replaced the top player score strip with an animated right-hand rankings column featuring `1st/2nd/3rd` Gold/Silver/Bronze medal colors (White for `4th+`), competition tie-ranking (`1, 1, 3`), smooth vertical rank-swap gliding, and rolling score counters.
- **Host-Only Mid-Match `[ ABORT GAME ]` Button (Desktop & Web):** Added a bottom-left `[ ABORT GAME ]` control visible only to the host during active matches (`ABORT_GAME` wire packet) that immediately cancels the match and returns every connected player straight back to the Room Lobby.
- **Scalable 5-Gamemode Lobby Selector (Desktop & Web):** Expanded the lobby gamemode catalog to 5 modes — `Tiles Coloring`, `Escape Master`, plus upcoming `[ COMING SOON ]` previews for `Bullet Attack`, `Hide and Seek`, and `Ground Defense` (selectable in lobby, safely blocked from starting on both client and server).
- **Automated Web Client Test Suite (`tests/test_web_client.py`):** Added Node.js-backed tests verifying `docs/index.html` JS syntax, zero unsafe HTML sinks, catalog parity, trail opacity, abort teardown, and live leaderboard animation math.

### Changed
- **Softer Tiles Coloring Trail Opacity:** Lowered painted trail blend weight by ~25% (`0.56 -> 0.42`) across Desktop and Web while preserving the brighter standing-tile highlight under crisp white walls.
- **Randomized Dice Spawns:** Shuffled Tiles Coloring dice-pattern spawns each match so no slot is locked to the center or same corner across rematches.

### Fixed
- **Tiles Coloring Fruit Waves & Board-Cleared End Rule:** Respawned fruit waves now sample uniformly across both claimed/colored and unclaimed tiles, and `max_waves` is clamped strictly to waves reachable before `duration_sec` so `BOARD_CLEARED` triggers cleanly once all tiles are colored, all fruits are collected, and all reachable waves finish.
- **Unique Player IDs After Slot Compaction:** Switched host `player_id` allocation to a monotonic sequence so switching from Escape Master (`>6` slots) to Tiles Coloring and back never assigns duplicate IDs to newcomers.
- **Competition Tie-Ranking:** Tied scores in Tiles Coloring and tied escape times in Escape Master now share the same rank (`1, 1, 3`) instead of breaking ties alphabetically.
- **Movement Responsiveness & Bandwidth:** Wall/boundary checks now run before spending move rate-limit tokens, no-op moves no longer flood the room with redundant `STATE_UPDATE` broadcasts, and fixed-expiry client move prediction prevents drift on rapid taps.
- **Lobby, Countdown & Updater Polish:** Blocked `UPDATE_SETTINGS` outside `LOBBY` (preventing `DEVELOPER` unlock from leaving the Leaderboard), clamped the browser `"YOU"` spawn label inside canvas bounds, fixed browser standing-tile highlight parity and countdown flicker, skipped double start audio on desktop, excluded `docs/` from desktop auto-updates with transactional rollback on locked files, avoided `.bat` self-overwrite in `run.bat`, and aligned Start Menu shortcut Python priority with `setup.ps1`.

## [1.1.0] - 2026-12-27

### Added
- **6-Player Tiles Coloring & 9-Player Escape Master:** Expanded room capacity up to 9 distinct player shapes and colors (`Circle`, `Triangle`, `Square`, `Diamond`, `Pentagon`, `Hexagon`, `Star`, `Cross`, `Octagon`), with balanced dice-face spawn patterns (`2–6` players) in Tiles Coloring.
- **3-Second Pre-Match Countdown & `YOU` Callout:** Server-authoritative `3 -> 2 -> 1 -> GO!` zoom/fade countdown that pauses movement and match timers until start, paired with a red spawn border and **`YOU`** label that gently fades out after launch.
- **GitHub Pages Browser Client (`docs/index.html`):** Zero-install HTML5 Canvas + WebSocket browser client (`https://simonfrosty.github.io/maze-battle/`) with full desktop visual, gameplay, and audio parity plus mobile touch D-pad support.
- **GitHub Auto-Updater (`update.bat`, `update.ps1`, `auto_updater.py`):** Automatic startup version check (`VERSION`) and 1-click `update.bat` pulling newer releases from `SimonFrosty/maze-battle` without requiring `git` on friends' PCs.
- **Bundled 8-Bit Pixel Fonts:** Packaged SIL-OFL `Silkscreen` and `Press Start 2P` pixel fonts with enlarged UI typography across desktop and web clients.

### Changed
- **Standing-Tile Bright Highlight:** In Tiles Coloring, any already-painted tile currently occupied by a player brightens dynamically underneath the crisp white maze walls.

### Fixed
- **Consistent Player Shape Colors:** All 9 player icons now render with their team color as the fill and a crisp white outline (fixing white-filled opponent triangles).
- **7–9 Player Lobby Mode Switch Guard:** Prevented optimistic host UI desync and compacted high player slots (`6..8`) cleanly when switching from Escape Master back to Tiles Coloring.

### Security
- Enforced pre-redirect HTTPS GitHub host/path validation, `25 MB` download / `50 MB` decompression caps, and ZipSlip/symlink guards in both Python and PowerShell auto-updaters.
- Added strict WebSocket `Origin` allowlisting on the host and `1 MB` frame / array-length caps + zero-`innerHTML` rendering in the web client.
