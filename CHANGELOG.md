# Changelog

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
