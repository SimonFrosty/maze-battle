# Maze Battle (v1.2.0)

A stateless top-down 2D multiplayer maze game (**2–6 players** in **Tiles Coloring**, **2–9 players** in **Escape Master**, plus upcoming **Bullet Attack**, **Hide and Seek**, and **Ground Defense** lobby previews) built with Python 3.12, `pygame-ce`, and `websockets`, plus an instant browser edition. Styled with an **8-bit pixel font** and minimalist retro CLI aesthetics (connected white-line walls, distinct colored geometric player shapes, softer painted trails with standing-tile highlights, an osu!-style animated right-hand live leaderboard, host mid-match `[ ABORT GAME ]`, 3-second animated countdown, red `YOU` spawn callout, and snappy fruit spawn/pickup bump animations). Supports zero-account overseas play over TLS-encrypted Cloudflare Quick Tunnels (`wss://`) as well as instant Local/LAN rooms.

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
   - Click **`[ COPY CODE ]`** and send the Room Code to friends (`2–6` players for Tiles Coloring, `2–9` players for Escape Master).
   - *(Testing 2+ windows on the same PC? Toggle/copy the `MBL-127.0.0.1:<port>-<token>` Local Code shown in the lobby.)*
3. **Join a Room:** Paste the host's Room Code into **`ROOM CODE`** (`Ctrl+V` or **`[ PASTE ]`**) and click **`[ JOIN ROOM ]`**.

---

## Gamemodes & Controls

- **Movement:** **`W A S D`** or **Arrow Keys** (**tap-only**: 1 key tap moves 1 tile; holding a key does not auto-repeat). Press **`ESC` twice** quickly to leave an active match (or, as Host, click the bottom-left **`[ ABORT GAME ]`** button to cancel the match and send everyone straight back to the Room Lobby). Players can pass through each other so narrow 1-tile corridors never deadlock.
- **Countdown, Spawn Callout & Live Leaderboard:** Every match opens with a **3-second animated countdown** and a bold **red `YOU` spawn callout** highlighting your starting tile before movement unlocks, while a minimalist **osu!-style right-hand live leaderboard** smoothly animates rank swaps and scores (`1st` Gold, `2nd` Silver, `3rd` Bronze, `4th+` White).
- **Player Identities & Edge-Wall Grid:** Every cell in the `N x N` table is walkable and evenly sized, with fully connected white walls along tile borders. All 9 player shapes render with team-color fill and a crisp white outline over softer (`0.42`) painted color trails.

### 1. Tiles Coloring (2–6 Players)
- Players spawn across randomized **dice-style spread positions**; every uncolored floor tile you step on is **permanently painted** in your color (`+1` point; other players can walk over it, and its color never changes) with a **brightened standing-tile highlight** under active players.
- **Fruits:** Scale automatically with maze area (`2–6` base on `20x20`, up to `50` on huge grids) and award `10` pts (2 players), `7` pts (3 players), or `5` pts (4+ players), with a pop/ring bump animation.
- **Respawnable Fruits (Host Toggle):** Optional **up to 5 spawn waves** (`1` fruit/wave by default, sampling uniformly across both claimed and unclaimed tiles).
- **Winning:** Match ends immediately to the Leaderboard when **100% of reachable tiles are colored, all active fruits are collected, and all reachable waves have finished** — or when the `1–5m` countdown hits `0`.

### 2. Escape Master (2–9 Players)
- All `2–9` players spawn together on a single **BLUE** corner tile and race to reach an unobstructed **GREEN** exit tile near the opposite side of the maze.
- Every maze (**Sparse `30–35%`**, **Dense `50–70%`** capped at the exact non-blocking labyrinth ceiling, and Developer Custom up to `85%`) is **100% BFS path-verified** so every single tile in the `N x N` grid is reachable and every wall line connects to the outer frame.
- An upward timer runs hidden in the background. When you reach the GREEN exit, bold green **`ESCAPED`** and smaller yellow **`Waiting for other players`** appear at the top while you spectate remaining players live.
- Match ends when all active players escape or time expires, revealing exact escape times fastest-first on the Leaderboard (with shared competition ranks on ties).

### 3. Upcoming Gamemodes (`[ COMING SOON ]`)
- **Bullet Attack**, **Hide and Seek**, and **Ground Defense** appear in the Lobby gamemode selector as unplayable previews while their rules are being designed.

### Secret `DEVELOPER` Mode
Type **`DEVELOPER`** while on the Title or Lobby screen (outside active text typing, e.g., click the background or lobby and type `D-E-V-E-L-O-P-E-R`) to unlock Developer Mode for the rest of that session:
- Maze sizes from **`10x10` up to `100x100`**
- Custom wall density up to **`85%`** hard cap (still 100% path-guaranteed)
- Custom fruit respawn interval (**`10s` to `5m`**) and fruits per wave (**`1` to `10`**)

---

## Commands & Sharing

| Task | Command |
|---|---|
| Run game | `cmd /c "D:\antigravity\maze battle\run.bat"` |
| Check for updates manually | `cmd /c "D:\antigravity\maze battle\update.bat"` |
| Run full test suite (75 tests) | `D:\antigravity\shared_env\Scripts\python.exe -m unittest discover -s "D:\antigravity\maze battle\tests" -t "D:\antigravity\maze battle" -p "test_*.py" -v` |

## Architecture
- `protocol.py` — Room Code (`MB1-` / `MBL-`) codec, 64-bit HMAC token auth, strict `4 KB` finite-JSON packet validator, and `VERSION` reader.
- `maze_engine.py` — Steiner-backbone + Growing-Tree maze generator with 100% BFS reachability and dual-gamemode state machine.
- `net_host.py` / `net_client.py` — Authoritative 20 Hz `websockets.asyncio` localhost host, `host_secret` privilege separation, connection/rate caps, and `cloudflared` Quick Tunnel manager.
- `auto_updater.py` / `update.ps1` / `update.bat` — Hardened GitHub release checker & ZipSlip-safe updater with `2.5s` offline fallback and dirty-repo guard.
- `ui_app.py` / `main.py` — 60 FPS CLI/8-bit-styled `pygame` renderer with cached wall & painted-tile surfaces and pre-launch update check.
- Architecture rationale: see [ADR-001](docs/decisions/ADR-001-quick-tunnel-room-code-networking.md) and [SPEC.md](SPEC.md).
