# Changelog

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
