# Maze Battle (v1.5.0)

A stateless top-down 2D multiplayer maze game (**2–6 players** in **Tiles Coloring**, **2–9 players** in **Escape Master**, **1–9 players** co-op in **Ground Defense**, plus upcoming **Bullet Attack** and **Hide and Seek** lobby previews) built with Python 3.12, `pygame-ce`, and `websockets`, plus a zero-install browser edition. Styled with bundled **8-bit pixel fonts** and minimalist retro CLI aesthetics (connected white-line walls, 9 distinct colored player shapes, softer painted trails with standing-tile highlights, an osu!-style animated right-hand live leaderboard, host mid-match `[ ABORT GAME ]`, 3-second animated countdown, red `YOU` spawn callout, DaVinci-style AI/pulse animations, and cascading tile-rip destruction). Supports zero-account overseas play over TLS-encrypted Cloudflare Quick Tunnels (`wss://`) as well as instant Local/LAN rooms.

---

## Play in Browser (Zero Install)

Play directly in your browser with zero downloads via GitHub Pages:
- **Web Edition:** https://simonfrosty.github.io/maze-battle/

---

## Desktop Quick Start & Auto-Update

1. **Windows Start Menu / Taskbar Search:** Press the **Windows Key** and type **`Maze Battle`**.
2. **From Folder (or Fresh PC Zip):** Double-click **`run.bat`** (or **`setup.bat`** on a brand-new Windows 10 22H2+ / Windows 11 64-bit PC to auto-install Python 3.12, `cloudflared`, dependencies, and the Start Menu shortcut).
3. **Auto-Update (`update.bat` + Automatic Startup Check):**
   - Both **`run.bat`** and the **Windows Start Menu shortcut** (`main.py`) automatically check GitHub (`SimonFrosty/maze-battle`) for a newer release before launching (with a fast `2.5s` offline/timeout fallback so the game always launches offline, and automatic re-launch if an update is applied).
   - To check manually anytime, double-click **`update.bat`** (works even before Python is installed via `update.ps1`).
   - Dirty `.git` working trees with uncommitted edits are detected and skipped automatically so local development work is never overwritten.

---

## Hosting & Joining (Overseas Ready)

Every launch starts fresh (stateless):
1. Enter a **Username** (`1–16` characters).
2. **Host a Room:** Click **`[ HOST NEW ROOM ]`**.
   - Automatically spins up a localhost-only WebSocket server (`127.0.0.1`) and an outbound TLS 1.3 Cloudflare Quick Tunnel (`MB1-<slug>-<token>`). Zero router port-forwarding and zero cloud account required.
   - Click **`[ COPY CODE ]`** and send the Room Code to friends (`2–6` players for Tiles Coloring, `2–9` for Escape Master, `1–9` for Ground Defense).
   - *(Testing 2+ windows on the same PC? Toggle/copy the `MBL-127.0.0.1:<port>-<token>` Local Code shown in the lobby.)*
3. **Join a Room:** Paste the host's Room Code into **`ROOM CODE`** (`Ctrl+V` or **`[ PASTE ]`**) and click **`[ JOIN ROOM ]`**.

---

## Gamemodes & Controls

- **Movement, Zoom, Fullscreen & Settings:** **`W A S D`** (rebindable via the new **`[ SETTINGS ]`** screen, persisted locally) — tap for crisp 1-tile steps or hold (`0.18s` delay → **`7 tiles/s`**) across all gamemodes. **Scroll wheel** (or `-`/`+`/`0`) zooms smoothly in/out up to `4.0×` with **Lock on Player** (`F` to toggle Full Maze vs. Lock on Player) and an automatic corner minimap when zoomed `> 1.4×`. Press **`F11`** on Desktop for fullscreen, or **`ESC` twice** quickly to leave an active match (single `ESC` closes Settings). Players can pass through each other so narrow 1-tile corridors never deadlock.
- **Countdown, Spawn Callout & Live Leaderboard:** Every match opens with a **3-second animated countdown** and a bold **red `YOU` spawn callout** highlighting your starting tile before movement unlocks, while a minimalist **osu!-style right-hand live leaderboard** smoothly animates rank swaps and scores (`1st` Gold, `2nd` Silver, `3rd` Bronze, `4th+` White).
- **Player Identities & Edge-Wall Grid:** Every cell in the `N x N` table is walkable and evenly sized, with fully connected white walls along tile borders. All 9 player shapes render with team-color fill and a crisp white outline over softer (`0.42`) painted color trails.

### 1. Tiles Coloring (2–6 Players)
- **Players & Tile Takeover:** Players spawn across randomized **dice-style spread positions**; every uncolored floor tile you step on is painted in your color (`+1` point) with a **brightened standing-tile highlight** under active players. Enable the **`TAKE OVER TILES`** lobby toggle to let players steal opponents' tiles (`+1` / `-1`) and battle all the way until `TIME_UP`!
- **Fruits:** Scale automatically with maze area (`2–6` base on `20x20`, up to `50` on huge grids) and award `10` pts (2 players), `7` pts (3 players), or `5` pts (4+ players), with a pop/ring bump animation.
- **Respawnable Fruits (Host Toggle):** Optional **up to 5 spawn waves** (`1` fruit/wave by default, sampling uniformly across both claimed and unclaimed tiles).
- **Winning:** Match ends immediately to the Leaderboard when **100% of reachable tiles are colored, all active fruits are collected, and all reachable waves have finished** — or when the `1–5m` countdown hits `0`.

### 2. Escape Master (2–9 Players)
- All `2–9` players spawn together on a single **BLUE** corner tile and race to reach an unobstructed **GREEN** exit tile near the opposite side of the maze.
- Every maze (**Sparse `30–35%`**, **Dense `50–70%`** capped at the exact non-blocking labyrinth ceiling, and Developer Custom up to `85%`) is **100% BFS path-verified** so every single tile in the `N x N` grid is reachable and every wall line connects to the outer frame.
- An upward timer runs hidden in the background. When you reach the GREEN exit, bold green **`ESCAPED`** and smaller yellow **`Waiting for other players`** appear at the top while you spectate remaining players live.
- Match ends when all active players escape or time expires, revealing exact escape times fastest-first on the Leaderboard (with shared competition ranks on ties).

### 3. Ground Defense (1–9 Players Co-Op)
- **Co-Op Territory & Base Defense (`35×35+`):** Team up across **Easy (`3v1`)**, **Medium (`3v2`)**, **Hard (`2v3`)**, and hidden purple **Insane (`2v3` with smarter tactical Enemy AI — unlocked via the hover `+` corner button on Hard)** non-mirrored mazes with a central `5×5` HQ and `3×3` bases. Capturing any Enemy or Ally base passes through a mandatory **`NEUTRAL`** state first, pruning severed supply lines immediately.
- **Combat Controls:** Move with **`W A S D`** (`0.18s → 7 tiles/s` hold), aim with **Mouse Aim** (or **Arrow Keys**), and fire your laser with **Left Mouse Button** or **`Space`** (rapid tap/click up to `10 shots/s`, held auto-fire `3 shots/s`; jammed while standing on green infected tiles).
- **Enemy AI, Assassins, Pulses & Visuals:** Multi-source O(1) flow-field AI units feature all-POI match-start spawns, `5s` Ally capture spawn delay (`20s` cycle), independent **per-POI timed leveling (`L1 → L5`)**, an **exponential global Enemy respawn timer** (`Easy 8→4s`, `Normal 7→3s`, `Hard 5→2s`), a dynamic **`10% → 70%`** Attacker/Capturer pressure ratio, **50/50 frontline+map-wide high-speed stray waves** (cap `50`), and **4-pointed star Enemy Assassins** (`1 HP`, `2×` max speed, Ally-tile immune, triggered after `1s` neutralizing an Enemy POI with `15s` cooldown from up to 3 nearest Enemy POIs at `50/50/75%`). POI zones use **scrolling diagonal team-colored hazard stripes** (no square border), and Enemy bases emit capped (`3/4/4` active, `0.5/0.3/0.1s` delay) infinite-range rolling **`1.12×` swell** neoplasm pulses (`3 / 4 / 5` tiles/s) with `400ms` tile-grow spread, graceful afterglow tail-outs, and cascading BFS tile-rip destruction on both Desktop and Web.
- **Shared Economy, Shop & Squad HUD:** Passive yellow coins (`+1/s` per Ally POI, `+2/s` for center HQ, split evenly across squad) plus red coin waves (blinking for `5s` after `60s` uncollected before despawning) fund the **Medkit** (`50Y + 1R`, `30s` cooldown, `22.5 HP/s` through-wall heal, hotkey **`1`**) and uncapped **Reinforcement** (`120Y`, `10s` cooldown, drops **`×6` Level-1 Ally units** on the nearest owned blue tiles around you, hotkey **`2`**), backed by KO/rescue, life-based `[ REVIVE ]`, enlarged 8-bit HP bars, and a responsive `SQUAD` sidebar.

### 4. Upcoming Gamemodes (`[ COMING SOON ]`)
- **Bullet Attack** and **Hide and Seek** appear in the Lobby gamemode selector as unplayable previews while their rules are being designed.

### Secret `DEVELOPER` Mode
Type **`DEVELOPER`** while on the Title or Lobby screen (outside active text typing, e.g., click the background or lobby and type `D-E-V-E-L-O-P-E-R`) to unlock Developer Mode for the rest of that session:
- Maze sizes from **`10x10` up to `100x100`**
- Custom wall density up to **`85%`** hard cap (still 100% path-guaranteed)
- Lobby **`MAZE GEN: [ V1 ] [ V2 (EXP) ]`** toggle across all 3 playable modes (`V1` default vs. strictly 1-tile-wide low-crossroad pure-DFS experimental generator)
- Collapsible in-game **`[ DEV ]`** (`F3` / `` ` ``) live 10-metric telemetry console in Ground Defense
- Custom fruit respawn interval (**`10s` to `5m`**) and fruits per wave (**`1` to `10`**)

---

## Commands & Sharing

| Task | Command |
|---|---|
| Run game | `cmd /c "D:\antigravity\maze battle\run.bat"` |
| Check for updates manually | `cmd /c "D:\antigravity\maze battle\update.bat"` |
| Run full test suite (260 Python + 17 Worker tests) | `D:\antigravity\shared_env\Scripts\python.exe -m unittest discover -s "D:\antigravity\maze battle\tests" -t "D:\antigravity\maze battle" -p "test_*.py" -v` & `node --test "D:\antigravity\maze battle\workers\relay\test\relay.test.mjs"` |

## Architecture
- `protocol.py` — Room Code (`MB2-XXXXXX` Crockford Base32 relay / `MBL-` local / legacy `MB1-`) codec, token auth, strict `4 KB` finite-JSON packet validator, gamemode catalog, and `VERSION` reader.
- `workers/relay/` — Permanent `$0` Cloudflare Workers + SQLite Durable Objects (`MazeRoom`) WebSocket Hibernation relay (`wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev`) with Origin allowlist, host-secret anti-spoof, capacity/size/rate caps, and `cids`-scoped broadcast fan-out.
- `maze_engine.py` — Edge-wall maze generators (`V1` planar dual-tree + `V2 (EXP)` low-crossroad pure-DFS recursive backtracker, 100% BFS reachability) and Tiles Coloring / Escape Master engines.
- `ground_defense_engine.py` — Co-op Ground Defense engine (non-mirrored `35×35+` balanced mazes, O(1) flow fields, per-POI timed leveling, neoplasm pulses, supply-line pruning, combat, and shop economy).
- `net_host.py` / `net_client.py` — Authoritative 20 Hz `websockets.asyncio` localhost host (`0 ms` host fast-path + outbound Cloudflare Worker Relay bridge with `_RelayPeerConnection` adapter and `MBL-` offline fallback), `host_secret` privilege separation, Origin allowlist, and rate caps.
- `auto_updater.py` / `update.ps1` / `update.bat` — Hardened GitHub release checker & ZipSlip-safe updater with `2.5s` offline fallback, transactional rollback, and dirty-repo guard.
- `settings_store.py` — Stdlib-only atomic JSON settings persistence (`settings.json`), keybind conflict detection, and SDL2/pygame keycode mapping.
- `ui_app.py` / `ui_gd_render.py` / `main.py` — 60 FPS CLI/8-bit-styled `pygame` desktop client with Silkscreen Regular/Bold typography, persistent Settings modal, zoomed player-follow camera + minimap, hazard-stripe POI & Assassin renderer, and pre-launch update check.
- `docs/index.html` — Zero-build HTML5 Canvas + WebSocket browser client served via GitHub Pages with full desktop gameplay, animation, and audio parity.
- Architecture rationale: see [ADR-001](docs/decisions/ADR-001-quick-tunnel-room-code-networking.md).
