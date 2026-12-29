"""Node.js-backed headless verification tests for the Maze Battle web client (docs/index.html)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import protocol

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = REPO_ROOT / "docs" / "index.html"
NODE_EXE = Path(r"D:\antigravity\tools\node\node.exe")


def _extract_inline_script(html: str) -> str:
    match = re.search(r"<script>\s*(.*?)\s*</script>", html, re.DOTALL | re.IGNORECASE)
    if not match:
        raise AssertionError("Could not locate inline <script> block in docs/index.html")
    return match.group(1)


def _run_node_eval(html: str, test_body_js: str) -> dict:
    """Execute docs/index.html's script inside a lightweight mock DOM in Node.js and return JSON result."""
    script_src = _extract_inline_script(html)
    harness = f"""
const sentPackets = [];
const elementsById = new Map();
const classSetOf = (el) => {{
  if (!el._classes) el._classes = new Set();
  return el._classes;
}};

function makeEl(tag, id = "") {{
  const el = {{
    tagName: String(tag || "DIV").toUpperCase(),
    id,
    _classes: new Set(),
    className: "",
    children: [],
    style: {{}},
    attrs: {{}},
    listeners: {{}},
    clientHeight: 540,
    clientWidth: 228,
    width: 0,
    height: 0,
    value: "",
    disabled: false,
    _text: "",
    get textContent() {{ return this._text; }},
    set textContent(v) {{
      this._text = String(v ?? "");
      if (this._text === "") this.children = [];
    }},
    get classList() {{
      const s = classSetOf(this);
      return {{
        add: (...cls) => cls.forEach((c) => s.add(c)),
        remove: (...cls) => cls.forEach((c) => s.delete(c)),
        contains: (c) => s.has(c) || String(this.className || "").split(/\\s+/).includes(c),
        toggle: (c, force) => {{
          const has = force !== undefined ? Boolean(force) : !s.has(c);
          if (has) s.add(c); else s.delete(c);
          return has;
        }},
      }};
    }},
    appendChild(child) {{
      this.children.push(child);
      child.parentNode = this;
      return child;
    }},
    remove() {{
      if (this.parentNode && Array.isArray(this.parentNode.children)) {{
        const i = this.parentNode.children.indexOf(this);
        if (i >= 0) this.parentNode.children.splice(i, 1);
      }}
      this.parentNode = null;
    }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return this.attrs[k] ?? null; }},
    addEventListener(evt, fn) {{
      if (!this.listeners[evt]) this.listeners[evt] = [];
      this.listeners[evt].push(fn);
    }},
    click() {{
      for (const fn of (this.listeners.click || [])) fn({{ preventDefault() {{}} }});
    }},
    focus() {{}},
    getBoundingClientRect() {{ return {{ width: 640, height: 640, top: 0, left: 0 }}; }},
    getContext() {{
      return {{
        save() {{}}, restore() {{}}, scale() {{}}, clearRect() {{}}, fillRect() {{}},
        strokeRect() {{}}, beginPath() {{}}, closePath() {{}}, moveTo() {{}}, lineTo() {{}},
        arc() {{}}, fill() {{}}, stroke() {{}}, drawImage() {{}}, translate() {{}},
        strokeText() {{}}, fillText() {{}}, measureText: (t) => ({{ width: String(t).length * 8 }}),
      }};
    }},
  }};
  if (id) elementsById.set(id, el);
  return el;
}}

const document = {{
  activeElement: null,
  getElementById(id) {{
    if (!elementsById.has(id)) makeEl("div", id);
    return elementsById.get(id);
  }},
  createElement(tag) {{ return makeEl(tag); }},
  querySelectorAll() {{ return []; }},
}};

let nextRafId = 1;
const cancelledRafs = [];
const windowListeners = {{}};
const window = {{
  location: {{ protocol: "http:" }},
  devicePixelRatio: 1,
  addEventListener(evt, fn) {{
    if (!windowListeners[evt]) windowListeners[evt] = [];
    windowListeners[evt].push(fn);
  }},
  getSelection: () => ({{ toString: () => "" }}),
}};
function dispatchWindowKey(code, key = "", repeat = false) {{
  const evt = {{ code, key, repeat, ctrlKey: false, metaKey: false, altKey: false, preventDefault() {{}} }};
  for (const fn of (windowListeners.keydown || [])) fn(evt);
}}
function dispatchWindowKeyUp(code, key = "") {{
  const evt = {{ code, key, preventDefault() {{}} }};
  for (const fn of (windowListeners.keyup || [])) fn(evt);
}}
function dispatchWindowBlur() {{
  for (const fn of (windowListeners.blur || [])) fn({{}});
}}
let fakeNowMs = 1000;
function setNowSec(sec) {{ fakeNowMs = Number(sec) * 1000; }}
const performance = {{ now: () => fakeNowMs }};
const requestAnimationFrame = () => nextRafId++;
const cancelAnimationFrame = (id) => {{ cancelledRafs.push(id); }};
const WebSocket = {{ OPEN: 1, CONNECTING: 0 }};

{script_src}

// Wire stub open websocket for sendPacket tests
state.ws = {{
  readyState: WebSocket.OPEN,
  send(raw) {{ sentPackets.push(JSON.parse(raw)); }},
  close() {{}},
}};

const __result = (() => {{
{test_body_js}
}})();
clearInterval(state.pingTimer);
clearTimeout(state.handshakeTimer);
console.log(JSON.stringify(__result));
process.exit(0);
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(harness)
        tmp_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [str(NODE_EXE), str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            raise AssertionError(f"Node eval failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        return json.loads(lines[-1])
    finally:
        tmp_path.unlink(missing_ok=True)


class WebClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = INDEX_HTML.read_text(encoding="utf-8")

    def test_inline_js_syntax_valid_and_zero_unsafe_dom_html_sinks(self) -> None:
        script_src = _extract_inline_script(self.html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(script_src)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run([str(NODE_EXE), "--check", str(tmp_path)], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"JS syntax check failed:\n{proc.stderr}")
        finally:
            tmp_path.unlink(missing_ok=True)

        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, self.html, f"Unsafe HTML sink {forbidden!r} found in docs/index.html")

        # Old #hud-strip replaced by #live-leaderboard and host-only #btn-abort-game exists
        self.assertNotIn('id="hud-strip"', self.html)
        self.assertIn('id="live-leaderboard"', self.html)
        self.assertIn('id="btn-abort-game"', self.html)
        self.assertIn('id="btn-medkit"', self.html)
        self.assertIn('id="btn-buy-ally"', self.html)
        self.assertIn('id="btn-revive"', self.html)

        # Minimalist Title declutter checks
        self.assertNotIn("(1-16 CHARS)", self.html)
        self.assertNotIn("(MB1-... OR MBL-...)", self.html)
        self.assertNotIn("Tip: Press ENTER or click JOIN ROOM.", self.html)
        self.assertNotIn("WASD / ARROWS: Move 1 Tile (Tap)", self.html)

    def test_dim_slot_colors_opacity_reduced_to_0_42(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const expected = PLAYER_SLOTS.map((s) => mixFloorColor(s.rgb, 0.42));
            const expectedBright = PLAYER_SLOTS.map((s) => brightTileColor(s.rgb, 0.18));
            return {
              dimWeight: typeof DIM_TILE_WEIGHT === "number" ? DIM_TILE_WEIGHT : null,
              dimColors: DIM_SLOT_COLORS,
              expected,
              brightColors: BRIGHT_SLOT_COLORS,
              expectedBright,
            };
            """,
        )
        self.assertAlmostEqual(res["dimWeight"], 0.42, places=3)
        self.assertEqual(res["dimColors"], res["expected"])
        self.assertEqual(res["brightColors"], res["expectedBright"])

    def test_five_gamemode_catalog_parity_and_lobby_coming_soon_ui(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const catalog = GAMEMODE_CATALOG;
            const playableIds = Array.from(PLAYABLE_GAMEMODES);
            const caps = Object.fromEntries(catalog.map((m) => [m.id, maxPlayersForGamemode(m.id)]));
            const playableChecks = Object.fromEntries(catalog.map((m) => [m.id, isPlayableGamemode(m.id)]));

            // Render lobby in playable mode (TILES_COLORING)
            state.localPlayerId = "p2";
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB1-web-test-ABCDEF1234567890",
              tunnel_active: true,
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "WebGuest", slot: 1, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_TILES },
              dev_mode: false,
            });
            const playableWaiting = el.lobbyWaitingMsg.textContent;
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };
            const playableTexts = collectTexts(el.lobbySettings);

            // Host switches to unplayable BULLET_ATTACK
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB1-web-test-ABCDEF1234567890",
              tunnel_active: true,
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "WebGuest", slot: 1, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_BULLET },
              dev_mode: false,
            });
            const soonWaiting = el.lobbyWaitingMsg.textContent;
            const soonTexts = collectTexts(el.lobbySettings);

            return { catalog, playableIds, caps, playableChecks, playableWaiting, playableTexts, soonWaiting, soonTexts };
            """,
        )
        self.assertEqual(res["catalog"], list(protocol.GAMEMODE_CATALOG))
        self.assertEqual(set(res["playableIds"]), protocol.PLAYABLE_GAMEMODES)
        for m in protocol.GAMEMODE_CATALOG:
            self.assertEqual(res["caps"][m["id"]], m["max_players"])
            self.assertEqual(res["playableChecks"][m["id"]], m["playable"])

        joined_playable = " | ".join(res["playableTexts"])
        for m in protocol.GAMEMODE_CATALOG:
            self.assertIn(m["name"], joined_playable)
        self.assertIn("[SOON]", joined_playable)
        self.assertEqual(res["playableWaiting"], "WAITING FOR HOST TO START...")

        joined_soon = " | ".join(res["soonTexts"])
        self.assertIn("COMING SOON", joined_soon.upper())
        self.assertNotIn("MAZE SIZE:", joined_soon)
        self.assertEqual(res["soonWaiting"], "HOST PREVIEWING COMING SOON MODE...")

    def test_host_only_abort_button_and_clean_abort_to_lobby_transition(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            const gameStartPkt = {
              type: "GAME_START",
              gamemode: MODE_ESCAPE,
              grid_size: 10,
              walls,
              start_tile: [0, 0],
              exit_tile: [9, 9],
              duration_sec: 120,
              countdown_sec: 0,
              initial_painted: [],
              state: {
                remaining_sec: 110,
                elapsed_ms: 10000,
                players: [
                  { player_id: "p1", username: "Host", slot: 0, x: 9, y: 9, score: 0, escaped: true, escape_ms: 5000 },
                  { player_id: "p2", username: "Guest", slot: 1, x: 2, y: 2, score: 0, escaped: false, escape_ms: null },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
              },
            };

            // 1. Guest flow: WELCOME with is_host: false -> abort button stays hidden
            handleServerPacket({ type: "WELCOME", player_id: "p2", is_host: false, room_code: "MB1-ab-ABCDEF123456" });
            handleGameStart(gameStartPkt);
            const guestAbortHidden = el.btnAbortGame.classList.contains("hidden");

            // 2. Host flow: WELCOME with is_host: true -> abort button visible & click sends ABORT_GAME
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB1-ab-ABCDEF123456" });
            handleGameStart(gameStartPkt);
            state.escConfirmUntil = 999999;
            state.predChain = [[1, 1, 999]];
            const hostAbortHidden = el.btnAbortGame.classList.contains("hidden");
            const rafBeforeAbort = state.rafId;
            el.btnAbortGame.click();

            // 3. Server broadcasts LOBBY_STATE after abort -> cleans up game state & returns to LOBBY
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB1-ab-ABCDEF123456",
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "Guest", slot: 1, is_host: false },
              ],
              settings: defaultSettings(),
              dev_mode: false,
            });

            return {
              guestAbortHidden,
              hostAbortHidden,
              sentPackets,
              screenAfter: state.screen,
              rafBeforeAbort,
              rafAfter: state.rafId,
              cancelledRafs,
              escAfter: state.escConfirmUntil,
              predLenAfter: state.predChain.length,
              escapeBannerHiddenAfter: el.escapeBanner.classList.contains("hidden"),
              lbAnimSizeAfter: state.lbAnimState.size,
            };
            """,
        )
        self.assertTrue(res["guestAbortHidden"])
        self.assertFalse(res["hostAbortHidden"])
        self.assertIn({"type": "ABORT_GAME"}, res["sentPackets"])
        self.assertEqual(res["screenAfter"], "LOBBY")
        self.assertIsNotNone(res["rafBeforeAbort"])
        self.assertIsNone(res["rafAfter"])
        self.assertIn(res["rafBeforeAbort"], res["cancelledRafs"])
        self.assertEqual(res["escAfter"], 0)
        self.assertEqual(res["predLenAfter"], 0)
        self.assertTrue(res["escapeBannerHiddenAfter"])
        self.assertEqual(res["lbAnimSizeAfter"], 0)

    def test_osu_leaderboard_medals_ties_animations_and_dom_reuse(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const ordinals = [1, 2, 3, 4, 5, 6, 7, 8, 9].map(formatOrdinal);
            const medals = [1, 2, 3, 4, 9].map(medalColorForRank);

            const tilesTied = computeLiveRankings([
              { player_id: "p1", username: "Alpha", slot: 0, score: 50 },
              { player_id: "p2", username: "Beta", slot: 1, score: 50 },
              { player_id: "p3", username: "Gamma", slot: 2, score: 30 },
            ], MODE_TILES).map((r) => [r.player_id, r.rank]);

            const escTied = computeLiveRankings([
              { player_id: "p1", username: "Slow", slot: 0, escaped: false, escape_ms: null },
              { player_id: "p2", username: "FastA", slot: 1, escaped: true, escape_ms: 8000 },
              { player_id: "p3", username: "FastB", slot: 2, escaped: true, escape_ms: 8000 },
              { player_id: "p4", username: "Mid", slot: 3, escaped: true, escape_ms: 12000 },
            ], MODE_ESCAPE).map((r) => [r.player_id, r.rank]);

            // Start 3-player game and check persistent DOM reuse + smooth osu! vertical glide & rolling score
            state.localPlayerId = "p2";
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_TILES,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 120,
              countdown_sec: 0,
              initial_painted: [],
              state: {
                remaining_sec: 115,
                elapsed_ms: 5000,
                players: [
                  { player_id: "p1", username: "Alice", slot: 0, x: 0, y: 0, score: 90, escaped: false, escape_ms: null },
                  { player_id: "p2", username: "Bob", slot: 1, x: 2, y: 2, score: 80, escaped: false, escape_ms: null },
                  { player_id: "p3", username: "Cara", slot: 2, x: 4, y: 4, score: 40, escaped: false, escape_ms: null },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 97,
                events: [],
              },
            });

            resetLiveLeaderboard();
            updateLiveLeaderboard(10.0);
            const p2NodeBefore = state.lbRowNodes.get("p2").row;
            const p2CanvasBefore = state.lbRowNodes.get("p2").badge;
            const p2StartY = state.lbAnimState.get("p2").displayY;
            const p2StartScore = state.lbAnimState.get("p2").displayScore;

            // p2 overtakes p1 (score 80 -> 130)
            state.gamePlayers[1].score = 130;
            updateLiveLeaderboard(10.05);
            const p2MidY = state.lbAnimState.get("p2").displayY;
            const p2MidScore = state.lbAnimState.get("p2").displayScore;
            const p2MidTransform = state.lbRowNodes.get("p2").row.style.transform;

            let t = 10.05;
            for (let i = 0; i < 60; i++) {
              t += 1 / 60;
              updateLiveLeaderboard(t);
            }
            const p2EndY = state.lbAnimState.get("p2").displayY;
            const p2EndScore = state.lbAnimState.get("p2").displayScore;
            const reusedSameRow = state.lbRowNodes.get("p2").row === p2NodeBefore;
            const reusedSameCanvas = state.lbRowNodes.get("p2").badge === p2CanvasBefore;
            const rowCount = el.liveLbRows.children.length;

            return {
              ordinals,
              medals,
              tilesTied,
              escTied,
              p2StartY,
              p2StartScore,
              p2MidY,
              p2MidScore,
              p2MidTransform,
              p2EndY,
              p2EndScore,
              reusedSameRow,
              reusedSameCanvas,
              rowCount,
            };
            """,
        )
        self.assertEqual(res["ordinals"], ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th"])
        self.assertEqual(res["medals"], ["#facc15", "#c0cad8", "#ea883a", "#f2f5fa", "#f2f5fa"])
        self.assertEqual(res["tilesTied"], [["p1", 1], ["p2", 1], ["p3", 3]])
        self.assertEqual(res["escTied"], [["p2", 1], ["p3", 1], ["p4", 3], ["p1", 4]])

        self.assertGreater(res["p2StartY"], 0)
        self.assertAlmostEqual(res["p2StartScore"], 80.0, places=2)
        self.assertGreater(res["p2MidY"], 0)
        self.assertLess(res["p2MidY"], res["p2StartY"])
        self.assertGreater(res["p2MidScore"], 80.0)
        self.assertLess(res["p2MidScore"], 130.0)
        self.assertIn("translate3d(0,", res["p2MidTransform"])
        self.assertAlmostEqual(res["p2EndY"], 0.0, places=1)
        self.assertAlmostEqual(res["p2EndScore"], 130.0, places=1)
        self.assertTrue(res["reusedSameRow"])
        self.assertTrue(res["reusedSameCanvas"])
        self.assertEqual(res["rowCount"], 3)

    def test_ground_defense_lobby_controls_deltas_bfs_medkit_revive_and_postgame(self) -> None:
        import ground_defense_engine

        gd_settings = protocol.validate_lobby_settings(
            {"gamemode": protocol.MODE_GROUND, "grid_size": 35, "gd_difficulty": protocol.GD_DIFF_MEDIUM, "gd_neutral_pois": 5}
        )
        players_spec = [
            {"player_id": "p1", "username": "Simon", "slot": 0},
            {"player_id": "p2", "username": "Akolibed", "slot": 1},
        ]
        match = ground_defense_engine.GroundDefenseMatch(gd_settings, players_spec, seed=11, countdown_sec=0.0)
        t_sim = match.start_time
        for _ in range(5):
            t_sim += 1.0
            match.tick(now=t_sim)
        init_pkt = match.get_initial_payload()
        delta_pkt = match.get_state_payload(
            events=[
                {"kind": "LASER_FIRED", "player_id": "p2", "x0": 2, "y0": 17, "x1": 6, "y1": 17, "hit": True},
                {"kind": "RED_COIN_COLLECTED", "player_id": "p1", "coin_id": 1, "x": 4, "y": 4},
                {"kind": "MEDKIT_USED", "player_id": "p1", "x": 2, "y": 17, "poi_id": 0},
                {"kind": "POI_CAPTURED", "poi_id": 1, "owner": "ALLY"},
                {"kind": "PLAYER_KO", "player_id": "p2", "slot": 1},
                {"kind": "PLAYER_REVIVED", "player_id": "p2", "mode": "SELF"},
            ]
        )

        init_json = json.dumps(init_pkt)
        delta_json = json.dumps(delta_pkt)

        res = _run_node_eval(
            self.html,
            f"""
            const initPkt = {init_json};
            const deltaPkt = {delta_json};
            const playedCues = [];
            sfx.play = (cue) => playedCues.push(cue);

            const collectTexts = (node) => {{
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            }};

            // 1. Lobby display for GROUND_DEFENSE
            handleServerPacket({{ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" }});
            applyLobbyState({{
              type: "LOBBY_STATE",
              room_code: "MB1-gd-ABCDEF123456",
              tunnel_active: true,
              players: [
                {{ player_id: "p1", username: "Simon", slot: 0, is_host: false }},
              ],
              settings: {{ ...defaultSettings(), gamemode: MODE_GROUND, grid_size: 35, gd_difficulty: "HARD", gd_neutral_pois: 7 }},
              dev_mode: false,
            }});
            const gdLobbyTexts = collectTexts(el.lobbySettings).join(" | ");
            const gdMinPlayers = minPlayersForGamemode(MODE_GROUND);

            // 2. Ground Defense GAME_START + controls (WASD move, Arrows aim, Space shoot)
            handleGameStart(initPkt);
            const initEnemyCount = state.gdEnemyTiles.size;
            const bfsRemoved = typeof computeEnemyBfsDistances === "undefined";
            sentPackets.length = 0;
            playedCues.length = 0;

            dispatchWindowKey("ArrowUp", "ArrowUp");
            dispatchWindowKey("Space", " ");
            // Move in an open direction from p1's spawn tile (POI interior is open in all directions)
            dispatchWindowKey("KeyD", "d");

            // Dual shop gating: 150Y + 1R -> Medkit (250Y+1R) DISABLED, Buy Ally (100Y) ENABLED
            const reviveHiddenAlive = el.btnRevive.classList.contains("hidden");
            state.gamePlayers[0].yellow_coins = 150;
            state.gamePlayers[0].red_coins = 2;
            state.gamePlayers[0].medkit_cd = 0;
            state.gamePlayers[0].ally_buy_cd = 0;
            renderHud();
            const medkitDisabledAt150 = el.btnMedkit.disabled;
            const buyAllyDisabledAt150 = el.btnBuyAlly.disabled;
            el.btnBuyAlly.click();

            // 260Y + 2R -> Medkit ENABLED; ally_buy_cd > 0 disables Buy Ally
            state.gamePlayers[0].yellow_coins = 260;
            state.gamePlayers[0].ally_buy_cd = 1.5;
            renderHud();
            const medkitDisabledReady = el.btnMedkit.disabled;
            const buyAllyDisabledCd = el.btnBuyAlly.disabled;
            el.btnMedkit.click();

            state.gamePlayers[0].medkit_cd = 15;
            state.gamePlayers[0].knocked_out = true;
            state.gamePlayers[0].lives = 2;
            renderHud();
            const medkitDisabledCd = el.btnMedkit.disabled;
            const reviveHiddenKo = el.btnRevive.classList.contains("hidden");
            el.btnRevive.click();

            const pktsBeforeKo = sentPackets.length;
            dispatchWindowKey("KeyW", "w");
            dispatchWindowKey("Space", " ");
            const pktsAfterKo = sentPackets.length;

            // 3. Jammed shooting on green infected tile plays move_fail and sends NO SHOOT
            state.gamePlayers[0].knocked_out = false;
            state.gamePlayers[0].reload_cd = 0;
            state.gdEnemyTiles.add("6,6");
            state.gamePlayers[0].x = 6;
            state.gamePlayers[0].y = 6;
            playedCues.length = 0;
            const pktsBeforeJammed = sentPackets.length;
            dispatchWindowKey("Space", " ");
            const jammedBlocked = sentPackets.length === pktsBeforeJammed;
            const jammedCues = playedCues.slice();

            // 4. Apply delta packet with pulses, new unit 505, ALLY_BOUGHT + drawMazeFrame
            playedCues.length = 0;
            deltaPkt.gd.ally_added = [[5, 5]];
            deltaPkt.gd.enemy_added = [[30, 17]];
            deltaPkt.gd.pulses = [[7, 0.5, [31, 17, 30, 17]]];
            deltaPkt.gd.units = [[505, 0, 1, 8, 8, 2, 8, 0.75]];
            deltaPkt.events.push({{ kind: "ALLY_BOUGHT", player_id: "p1", poi_id: 0, x: 2, y: 17 }});
            applyStateUpdate(deltaPkt, false);
            drawMazeFrame();
            updateLiveLeaderboard(12.0);
            const hasAlly55 = state.gdAllyTiles.has("5,5");
            const hasEnemy3017 = state.gdEnemyTiles.has("30,17");
            const pulseCount = state.gdPulses.length;
            const hasSpawn505 = state.gdUnitSpawnAt.has(505);
            const allyBoughtPlayedCoin = playedCues.includes("coin");
            // Despawn unit 505 -> pruned from gdUnitSpawnAt
            applyStateUpdate({{ ...deltaPkt, events: [], gd: {{ ...deltaPkt.gd, units: [] }} }}, false);
            const prunedSpawn505 = !state.gdUnitSpawnAt.has(505);

            // 5. Verify TILES_COLORING still allows Arrow keys to move!
            const tilesPktsStart = sentPackets.length;
            handleGameStart({{
              type: "GAME_START",
              gamemode: MODE_TILES,
              grid_size: 10,
              walls: Array.from({{ length: 10 }}, () => Array(10).fill(0)),
              start_tile: null,
              exit_tile: null,
              duration_sec: 120,
              countdown_sec: 0,
              initial_painted: [],
              state: {{
                remaining_sec: 120,
                elapsed_ms: 0,
                players: [{{ player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, score: 1, escaped: false, escape_ms: null }}],
                fruits: [],
                waves_left: 0,
                unpainted_left: 99,
                events: [],
              }},
            }});
            dispatchWindowKey("ArrowRight", "ArrowRight");
            const tilesArrowPkts = sentPackets.slice(tilesPktsStart);

            // 6. Ground Defense GAME_OVER victory & defeat post-game report
            playedCues.length = 0;
            handleGameOver({{
              type: "GAME_OVER",
              gamemode: MODE_GROUND,
              reason: "ALLY_VICTORY",
              winner: "ALLY",
              duration_sec: 125.0,
              leaderboard: [
                {{ rank: 1, player_id: "p1", username: "Simon", slot: 0, score: 120, kills: 10, tiles_cleansed: 25, pois_captured: 3, revives: 1 }},
              ],
            }});
            const winHeader = el.lbTitle.textContent;
            const winTableTexts = collectTexts(el.lbTable).join(" | ");
            const winCue = playedCues[0];

            playedCues.length = 0;
            handleGameOver({{
              type: "GAME_OVER",
              gamemode: MODE_GROUND,
              reason: "SQUAD_WIPED",
              winner: "ENEMY",
              duration_sec: 95.0,
              leaderboard: [],
            }});
            const defeatHeader = el.lbTitle.textContent;
            const defeatCue = playedCues[0];

            // 7. Verify SoundBank volumes include all 7 new GD cues
            const sfxVolKeys = Object.keys(sfx.volumes);

            return {{
              gdLobbyTexts,
              gdMinPlayers,
              initEnemyCount,
              bfsRemoved,
              sentPackets,
              reviveHiddenAlive,
              medkitDisabledAt150,
              buyAllyDisabledAt150,
              medkitDisabledReady,
              buyAllyDisabledCd,
              medkitDisabledCd,
              reviveHiddenKo,
              koBlockedInputs: pktsAfterKo === pktsBeforeKo,
              jammedBlocked,
              jammedCues,
              hasAlly55,
              hasEnemy3017,
              pulseCount,
              hasSpawn505,
              prunedSpawn505,
              allyBoughtPlayedCoin,
              tilesArrowPkts,
              winHeader,
              winTableTexts,
              winCue,
              defeatHeader,
              defeatCue,
              sfxVolKeys,
            }};
            """,
        )
        self.assertEqual(res["gdMinPlayers"], 1)
        self.assertTrue(res["bfsRemoved"])
        self.assertIn("DIFFICULTY", res["gdLobbyTexts"])
        self.assertIn("HARD", res["gdLobbyTexts"])
        self.assertIn("NEUTRAL BASES", res["gdLobbyTexts"])
        self.assertIn("7", res["gdLobbyTexts"])
        self.assertNotIn("MATCH TIMER:", res["gdLobbyTexts"])
        self.assertNotIn("FRUIT WAVES:", res["gdLobbyTexts"])

        self.assertIn({"type": "AIM", "direction": "UP"}, res["sentPackets"])
        self.assertIn({"type": "SHOOT", "direction": "UP"}, res["sentPackets"])
        self.assertIn({"type": "MOVE", "direction": "RIGHT"}, res["sentPackets"])
        self.assertIn({"type": "BUY_ALLY_UNIT"}, res["sentPackets"])
        self.assertIn({"type": "USE_MEDKIT"}, res["sentPackets"])
        self.assertIn({"type": "REVIVE"}, res["sentPackets"])
        self.assertTrue(res["reviveHiddenAlive"])
        self.assertTrue(res["medkitDisabledAt150"])
        self.assertFalse(res["buyAllyDisabledAt150"])
        self.assertFalse(res["medkitDisabledReady"])
        self.assertTrue(res["buyAllyDisabledCd"])
        self.assertTrue(res["medkitDisabledCd"])
        self.assertFalse(res["reviveHiddenKo"])
        self.assertTrue(res["koBlockedInputs"])
        self.assertTrue(res["jammedBlocked"])
        self.assertEqual(res["jammedCues"], ["move_fail"])
        self.assertTrue(res["hasAlly55"])
        self.assertTrue(res["hasEnemy3017"])
        self.assertEqual(res["pulseCount"], 1)
        self.assertTrue(res["hasSpawn505"])
        self.assertTrue(res["prunedSpawn505"])
        self.assertTrue(res["allyBoughtPlayedCoin"])
        self.assertIn({"type": "MOVE", "direction": "RIGHT"}, res["tilesArrowPkts"])

        self.assertIn("VICTORY — ALL BASES CAPTURED!", res["winHeader"])
        self.assertIn("KILLS", res["winTableTexts"])
        self.assertIn("CLEANSED", res["winTableTexts"])
        self.assertIn("BASES", res["winTableTexts"])
        self.assertIn("REVIVES", res["winTableTexts"])
        self.assertEqual(res["winCue"], "win")
        self.assertIn("DEFEAT — SQUAD WIPED!", res["defeatHeader"])
        self.assertEqual(res["defeatCue"], "defeat")
        for cue in ("laser", "medkit", "coin", "poi_capture", "ko", "revive", "defeat"):
            self.assertIn(cue, res["sfxVolKeys"])

    def test_ground_defense_aim_repeat_dedup_shop_cap_and_lb_minheight_reset(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB1-gd-ABCDEF123456" });
            // Simulate lingering minHeight from a prior Tiles Coloring match
            el.liveLbRows.style.minHeight = "480px";
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: {
                difficulty: "EASY",
                pois: [
                  { id: 0, x: 1, y: 5, radius: 1, is_center: false, owner: "ALLY", hp: 100, capture_progress: 0, capturing_team: null },
                ],
                ally_tiles: [],
                enemy_tiles: [],
                max_enemy_level: 4,
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [
                  {
                    player_id: "p1", username: "Host", slot: 0, x: 1, y: 5,
                    hp: 100, max_hp: 100, lives: 3, knocked_out: false,
                    aim_dir: "RIGHT", yellow_coins: 500, red_coins: 5,
                    reload_cd: 0, medkit_cd: 0, ally_buy_cd: 0,
                  },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: {
                  pois: [
                    { id: 0, x: 1, y: 5, radius: 1, is_center: false, owner: "ALLY", hp: 100, capture_progress: 0, capturing_team: null },
                  ],
                  units: Array.from({ length: 10 }, (_, i) => [300 + i, 0, 1, 1, 5, 1, 5, 0]),
                  pulses: [],
                  ally_tiles_added: [],
                  ally_tiles_removed: [],
                  enemy_tiles_added: [],
                  enemy_tiles_removed: [],
                  heal_bubbles: [],
                  red_coins: [],
                  lasers: [],
                  enemy_level: 1,
                },
              },
            });

            const minHeightCleared = el.liveLbRows.style.minHeight === "";
            const buyAllyDisabledAtCap = el.btnBuyAlly.disabled;

            // Arrow key repeat & duplicate direction must NOT spam AIM packets
            sentPackets.length = 0;
            dispatchWindowKey("ArrowUp", "ArrowUp", false);
            dispatchWindowKey("ArrowUp", "ArrowUp", true);
            dispatchWindowKey("ArrowUp", "ArrowUp", true);
            dispatchWindowKey("ArrowUp", "ArrowUp", false);
            const upAimCount = sentPackets.filter((p) => p.type === "AIM" && p.direction === "UP").length;

            // Switching direction sends exactly one new AIM packet
            dispatchWindowKey("ArrowDown", "ArrowDown", false);
            const downAimCount = sentPackets.filter((p) => p.type === "AIM" && p.direction === "DOWN").length;

            return { minHeightCleared, buyAllyDisabledAtCap, upAimCount, downAimCount };
            """,
        )
        self.assertTrue(res["minHeightCleared"], "resetLiveLeaderboard must clear stale minHeight")
        self.assertTrue(res["buyAllyDisabledAtCap"], "Buy Ally must disable at 10/POI ally unit cap")
        self.assertEqual(res["upAimCount"], 1, "Repeated/duplicate AIM must send only once")
        self.assertEqual(res["downAimCount"], 1)

    def test_v1_3_2_version_and_constant_speed_pulse_trail(self) -> None:
        self.assertNotIn("v1.2.0", self.html, "Stale v1.2.0 string still present in docs/index.html")
        self.assertIn("<title>MAZE BATTLE // WEB CLIENT v1.3.2</title>", self.html)
        self.assertIn("WEB CLIENT v1.3.2", self.html)

        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            const flatPath = [];
            for (let x = 0; x < 10; x++) flatPath.push(x, 5);

            const pulseRects = [];
            const origGetCtx = el.canvas.getContext.bind(el.canvas);
            el.canvas.getContext = () => {
              const ctx = origGetCtx();
              let curFill = "";
              return new Proxy(ctx, {
                set(target, prop, val) {
                  if (prop === "fillStyle") curFill = val;
                  target[prop] = val;
                  return true;
                },
                get(target, prop) {
                  if (prop === "fillRect") {
                    return (x, y, w, h) => {
                      if (curFill === GD_ENEMY_GREEN_PULSE) pulseRects.push([x, y, w, h]);
                    };
                  }
                  return target[prop];
                },
              });
            };

            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 12,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 1, y: 1, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [[1, 0.0, flatPath]], red_coins: [], heal_bubbles: [] },
              },
            });

            // MEDIUM = 3.0 tiles/s; 9 steps -> estDur = 3.0s; at dt=1.0s, liveProg = 1/3 -> headIdx = 3 -> 4 tiles (3,2,1,0)
            pulseRects.length = 0;
            setNowSec(11.0);
            drawMazeFrame();
            const medCount = pulseRects.length;
            const medXs = pulseRects.map((r) => r[0]);

            // HARD = 5.0 tiles/s; 9 steps -> estDur = 1.8s; at dt=1.0s, liveProg = 5/9 -> headIdx = 5 -> 4 tiles (5,4,3,2)
            state.gdDifficulty = "HARD";
            pulseRects.length = 0;
            drawMazeFrame();
            const hardCount = pulseRects.length;
            const hardXs = pulseRects.map((r) => r[0]);

            return {
              appVersion: typeof APP_VERSION !== "undefined" ? APP_VERSION : null,
              pulseSpeeds: typeof GD_PULSE_SPEED_BY_DIFF !== "undefined" ? GD_PULSE_SPEED_BY_DIFF : null,
              medCount,
              hardCount,
              hardFurtherRight: hardXs.length > 0 && medXs.length > 0 && hardXs[0] > medXs[0],
            };
            """,
        )
        self.assertEqual(res["appVersion"], "v1.3.2")
        self.assertEqual(res["pulseSpeeds"], {"EASY": 2.0, "MEDIUM": 3.0, "HARD": 5.0})
        self.assertEqual(res["medCount"], 4)
        self.assertEqual(res["hardCount"], 4)
        self.assertTrue(res["hardFurtherRight"])

    def test_hold_to_move_all_gamemodes_and_keyup_blur_stop(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });

            // 1. Ground Defense: WASD hold-to-move (0.35s delay -> 0.25s interval)
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 12,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            sentPackets.length = 0;

            dispatchWindowKey("KeyD", "d", false);
            dispatchWindowKey("KeyD", "d", true); // OS repeat ignored
            const gdAfterInitial = sentPackets.filter((p) => p.type === "MOVE").map((p) => p.direction);

            setNowSec(10.34);
            processHeldInputs(10.34);
            const gdBeforeDelay = sentPackets.filter((p) => p.type === "MOVE").length;

            setNowSec(10.35);
            processHeldInputs(10.35);
            const gdAtDelay = sentPackets.filter((p) => p.type === "MOVE").length;

            setNowSec(10.59);
            processHeldInputs(10.59);
            const gdBeforeInterval = sentPackets.filter((p) => p.type === "MOVE").length;

            setNowSec(10.60);
            processHeldInputs(10.60);
            const gdAtInterval = sentPackets.filter((p) => p.type === "MOVE").length;

            // Latest held key wins (KeyS over KeyD), releasing KeyS falls back to KeyD
            setNowSec(10.65);
            dispatchWindowKey("KeyS", "s", false);
            dispatchWindowKeyUp("KeyS", "s");
            setNowSec(11.00);
            processHeldInputs(11.00);
            const gdStackDirs = sentPackets.filter((p) => p.type === "MOVE").slice(-2).map((p) => p.direction);

            // Releasing KeyD stops all movement
            dispatchWindowKeyUp("KeyD", "d");
            const gdBeforeStop = sentPackets.filter((p) => p.type === "MOVE").length;
            setNowSec(12.0);
            processHeldInputs(12.0);
            const gdAfterStop = sentPackets.filter((p) => p.type === "MOVE").length;

            // 2. Tiles Coloring: Arrows hold-to-move + blur clears held keys
            setNowSec(20.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_TILES,
              grid_size: 12,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 120,
              countdown_sec: 0,
              initial_painted: [],
              state: {
                remaining_sec: 120,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, score: 1, escaped: false, escape_ms: null }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 143,
                events: [],
              },
            });
            sentPackets.length = 0;

            dispatchWindowKey("ArrowRight", "ArrowRight", false);
            setNowSec(20.35);
            processHeldInputs(20.35);
            setNowSec(20.60);
            processHeldInputs(20.60);
            const tilesCountBeforeBlur = sentPackets.filter((p) => p.type === "MOVE" && p.direction === "RIGHT").length;

            dispatchWindowBlur();
            setNowSec(21.50);
            processHeldInputs(21.50);
            const tilesCountAfterBlur = sentPackets.filter((p) => p.type === "MOVE" && p.direction === "RIGHT").length;

            return {
              gdAfterInitial,
              gdBeforeDelay,
              gdAtDelay,
              gdBeforeInterval,
              gdAtInterval,
              gdStackDirs,
              gdStopped: gdAfterStop === gdBeforeStop,
              tilesCountBeforeBlur,
              tilesStoppedOnBlur: tilesCountAfterBlur === tilesCountBeforeBlur,
            };
            """,
        )
        self.assertEqual(res["gdAfterInitial"], ["RIGHT"])
        self.assertEqual(res["gdBeforeDelay"], 1)
        self.assertEqual(res["gdAtDelay"], 2)
        self.assertEqual(res["gdBeforeInterval"], 2)
        self.assertEqual(res["gdAtInterval"], 3)
        self.assertEqual(res["gdStackDirs"], ["DOWN", "RIGHT"])
        self.assertTrue(res["gdStopped"])
        self.assertEqual(res["tilesCountBeforeBlur"], 3)
        self.assertTrue(res["tilesStoppedOnBlur"])

    def test_rapid_tap_space_vs_held_space_shooting(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT" }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // 1. Rapid-tap Space at 5 shots/sec (every 0.20s)
            sentPackets.length = 0;
            for (let i = 0; i < 5; i++) {
              setNowSec(10.0 + i * 0.20);
              dispatchWindowKey("Space", " ", false);
              dispatchWindowKeyUp("Space", " ");
            }
            const rapidTapShots = sentPackets.filter((p) => p.type === "SHOOT").length;

            // 2. Held Space fires at 2 shots/sec (0.50s interval), ignoring OS key repeat
            sentPackets.length = 0;
            setNowSec(20.0);
            dispatchWindowKey("Space", " ", false);
            dispatchWindowKey("Space", " ", true);
            const heldAfterInitial = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(20.49);
            processHeldInputs(20.49);
            const heldBefore50 = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(20.50);
            processHeldInputs(20.50);
            const heldAt50 = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(21.00);
            processHeldInputs(21.00);
            const heldAt100 = sentPackets.filter((p) => p.type === "SHOOT").length;

            dispatchWindowKeyUp("Space", " ");
            setNowSec(22.00);
            processHeldInputs(22.00);
            const heldAfterRelease = sentPackets.filter((p) => p.type === "SHOOT").length;

            return { rapidTapShots, heldAfterInitial, heldBefore50, heldAt50, heldAt100, heldAfterRelease };
            """,
        )
        self.assertEqual(res["rapidTapShots"], 5)
        self.assertEqual(res["heldAfterInitial"], 1)
        self.assertEqual(res["heldBefore50"], 1)
        self.assertEqual(res["heldAt50"], 2)
        self.assertEqual(res["heldAt100"], 3)
        self.assertEqual(res["heldAfterRelease"], 3)

    def test_gd_shop_hotkeys_digit_and_numpad(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: {
                difficulty: "EASY",
                pois: [{ id: 0, x: 2, y: 2, radius: 1, is_center: false, owner: "ALLY", hp: 100, capture_progress: 0, capturing_team: null }],
                ally_tiles: [],
                enemy_tiles: [],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{
                  player_id: "p1", username: "Host", slot: 0, x: 2, y: 2,
                  hp: 100, lives: 3, knocked_out: false, yellow_coins: 0, red_coins: 0, medkit_cd: 0, ally_buy_cd: 0,
                }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: {
                  pois: [{ id: 0, x: 2, y: 2, radius: 1, is_center: false, owner: "ALLY", hp: 100, capture_progress: 0, capturing_team: null }],
                  units: [], pulses: [], red_coins: [], heal_bubbles: [],
                },
              },
            });

            // Disabled when coins are 0
            sentPackets.length = 0;
            dispatchWindowKey("Digit1", "1", false);
            dispatchWindowKey("Numpad1", "1", false);
            dispatchWindowKey("Digit2", "2", false);
            dispatchWindowKey("Numpad2", "2", false);
            const sentWhenDisabled = sentPackets.length;

            // Enabled when coins are sufficient; OS repeat ignored
            state.gamePlayers[0].yellow_coins = 400;
            state.gamePlayers[0].red_coins = 2;
            renderHud();
            dispatchWindowKey("Digit1", "1", false);
            dispatchWindowKey("Digit1", "1", true);
            dispatchWindowKey("Numpad1", "1", false);
            dispatchWindowKey("Digit2", "2", false);
            dispatchWindowKey("Digit2", "2", true);
            dispatchWindowKey("Numpad2", "2", false);

            return {
              sentWhenDisabled,
              medkitCount: sentPackets.filter((p) => p.type === "USE_MEDKIT").length,
              buyAllyCount: sentPackets.filter((p) => p.type === "BUY_ALLY_UNIT").length,
            };
            """,
        )
        self.assertEqual(res["sentWhenDisabled"], 0)
        self.assertEqual(res["medkitCount"], 2)
        self.assertEqual(res["buyAllyCount"], 2)

    def test_gd_smooth_hp_animation_hud_and_squad_sidebar(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [
                  { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false },
                  { player_id: "p2", username: "Ally", slot: 1, x: 3, y: 2, hp: 100, lives: 2, knocked_out: false },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            stepGdDisplayHp(10.0);
            const startHudText = el.gdHpPct.textContent;
            const startSquadText = state.gdSquadNodes.get("p1").pctEl.textContent;

            // Server hit: 100 -> 80
            state.gamePlayers[0].hp = 80;
            renderHud();
            stepGdDisplayHp(10.05);
            const midDisp = state.gdDisplayHp.get("p1");
            const midHudText = el.gdHpPct.textContent;
            const midSquadText = state.gdSquadNodes.get("p1").pctEl.textContent;
            const midSquadWidth = parseFloat(state.gdSquadNodes.get("p1").fill.style.width);

            let t = 10.05;
            for (let i = 0; i < 30; i++) {
              t += 1 / 60;
              stepGdDisplayHp(t);
            }
            const endHudText = el.gdHpPct.textContent;
            const endSquadText = state.gdSquadNodes.get("p1").pctEl.textContent;

            // Healing glides smoothly upward: 80 -> 100
            state.gamePlayers[0].hp = 100;
            t += 0.05;
            stepGdDisplayHp(t);
            const healMidDisp = state.gdDisplayHp.get("p1");
            for (let i = 0; i < 30; i++) {
              t += 1 / 60;
              stepGdDisplayHp(t);
            }
            const healEndHudText = el.gdHpPct.textContent;

            // KO glides down and displays "KO" once dispHp <= 0.5
            state.gamePlayers[0].hp = 0;
            state.gamePlayers[0].knocked_out = true;
            t += 0.05;
            stepGdDisplayHp(t);
            const koMidText = el.gdHpPct.textContent;
            for (let i = 0; i < 120; i++) {
              t += 1 / 60;
              stepGdDisplayHp(t);
            }
            const koEndHudText = el.gdHpPct.textContent;
            const koEndSquadText = state.gdSquadNodes.get("p1").pctEl.textContent;

            return {
              startHudText,
              startSquadText,
              midDisp,
              midHudText,
              midSquadText,
              midSquadWidth,
              endHudText,
              endSquadText,
              healMidDisp,
              healEndHudText,
              koMidText,
              koEndHudText,
              koEndSquadText,
            };
            """,
        )
        self.assertEqual(res["startHudText"], "100%")
        self.assertEqual(res["startSquadText"], "100%")
        self.assertGreater(res["midDisp"], 80.0)
        self.assertLess(res["midDisp"], 100.0)
        self.assertNotIn(res["midHudText"], ("100%", "80%"))
        self.assertEqual(res["midHudText"], res["midSquadText"])
        self.assertGreater(res["midSquadWidth"], 80.0)
        self.assertLess(res["midSquadWidth"], 100.0)
        self.assertEqual(res["endHudText"], "80%")
        self.assertEqual(res["endSquadText"], "80%")
        self.assertGreater(res["healMidDisp"], 80.0)
        self.assertLess(res["healMidDisp"], 100.0)
        self.assertEqual(res["healEndHudText"], "100%")
        self.assertNotEqual(res["koMidText"], "KO")
        self.assertEqual(res["koEndHudText"], "KO")
        self.assertEqual(res["koEndSquadText"], "KO")

    def test_gd_new_combat_spawn_and_local_only_hurt_sfx(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            const played = [];
            sfx.play = (cue) => played.push(cue);

            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 10,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [
                  { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false },
                  { player_id: "p2", username: "Teammate", slot: 1, x: 3, y: 2, hp: 100, lives: 2, knocked_out: false },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            played.length = 0;

            // 1. New server events trigger ally_hit_poi, enemy_hit_poi, stray_spawn
            setNowSec(11.0);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false },
                { player_id: "p2", username: "Teammate", slot: 1, x: 3, y: 2, hp: 60, lives: 2, knocked_out: false },
              ],
              events: [
                { kind: "ALLY_HIT_POI", poi_id: 1 },
                { kind: "ENEMY_HIT_POI", poi_id: 0 },
                { kind: "STRAY_BATCH_SPAWN", count: 3 },
              ],
            }, false);
            const afterEventsAndTeammateHit = played.slice();

            // 2. Local player HP drop triggers player_hurt
            played.length = 0;
            setNowSec(12.0);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 80, lives: 2, knocked_out: false },
                { player_id: "p2", username: "Teammate", slot: 1, x: 3, y: 2, hp: 60, lives: 2, knocked_out: false },
              ],
              events: [],
            }, false);
            const afterLocalHit1 = played.slice();

            // 3. Drop within < 0.18s is rate-limited
            played.length = 0;
            setNowSec(12.10);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 70, lives: 2, knocked_out: false },
                { player_id: "p2", username: "Teammate", slot: 1, x: 3, y: 2, hp: 60, lives: 2, knocked_out: false },
              ],
              events: [],
            }, false);
            const afterRateLimitedHit = played.slice();

            // 4. Drop after >= 0.18s triggers player_hurt again
            played.length = 0;
            setNowSec(12.20);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Simon", slot: 0, x: 2, y: 2, hp: 50, lives: 2, knocked_out: false },
                { player_id: "p2", username: "Teammate", slot: 1, x: 3, y: 2, hp: 60, lives: 2, knocked_out: false },
              ],
              events: [],
            }, false);
            const afterLocalHit2 = played.slice();

            return {
              volumes: sfx.volumes,
              wavSources: sfx.wavSources || null,
              afterEventsAndTeammateHit,
              afterLocalHit1,
              afterRateLimitedHit,
              afterLocalHit2,
            };
            """,
        )
        for cue in ("stray_spawn", "ally_hit_poi", "enemy_hit_poi", "player_hurt"):
            self.assertIn(cue, res["volumes"])
        self.assertAlmostEqual(res["volumes"]["stray_spawn"], 0.65, places=2)
        self.assertIsNotNone(res["wavSources"])
        self.assertIn("stray_spawn.wav", res["wavSources"].get("stray_spawn", ""))
        self.assertEqual(res["afterEventsAndTeammateHit"], ["ally_hit_poi", "enemy_hit_poi", "stray_spawn"])
        self.assertEqual(res["afterLocalHit1"], ["player_hurt"])
        self.assertEqual(res["afterRateLimitedHit"], [])
        self.assertEqual(res["afterLocalHit2"], ["player_hurt"])


if __name__ == "__main__":
    unittest.main()
