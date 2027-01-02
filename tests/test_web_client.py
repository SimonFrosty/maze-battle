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
    _id: id,
    get id() {{ return this._id; }},
    set id(v) {{
      this._id = String(v ?? "");
      if (this._id) elementsById.set(this._id, this);
    }},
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
    closest(selector) {{
      const parts = String(selector || "").split(",").map((s) => s.trim()).filter(Boolean);
      let cur = this;
      while (cur) {{
        for (const p of parts) {{
          if (p.startsWith(".") && cur.classList.contains(p.slice(1))) return cur;
          if (!p.startsWith(".") && cur.tagName === p.toUpperCase()) return cur;
        }}
        cur = cur.parentNode || null;
      }}
      return null;
    }},
    focus() {{}},
    getBoundingClientRect() {{ return {{ width: 640, height: 640, top: 0, left: 0 }}; }},
    getContext() {{
      return {{
        save() {{}}, restore() {{}}, scale() {{}}, clearRect() {{}}, fillRect() {{}},
        strokeRect() {{}}, beginPath() {{}}, closePath() {{}}, moveTo() {{}}, lineTo() {{}},
        arc() {{}}, fill() {{}}, stroke() {{}}, drawImage() {{}}, translate() {{}}, rotate() {{}},
        rect() {{}}, clip() {{}},
        createLinearGradient() {{ return {{ addColorStop() {{}} }}; }},
        createRadialGradient() {{ return {{ addColorStop() {{}} }}; }},
        strokeText() {{}}, fillText() {{}}, measureText: (t) => ({{ width: String(t).length * 8 }}),
      }};
    }},
  }};
  if (id) elementsById.set(id, el);
  return el;
}}

const _localStorageMap = new Map();
const localStorage = {{
  getItem(k) {{ return _localStorageMap.has(String(k)) ? _localStorageMap.get(String(k)) : null; }},
  setItem(k, v) {{ _localStorageMap.set(String(k), String(v)); }},
  removeItem(k) {{ _localStorageMap.delete(String(k)); }},
  clear() {{ _localStorageMap.clear(); }},
}};

const _rootStyleProps = {{}};
const documentListeners = {{}};
let fakeHasFocus = true;
const document = {{
  activeElement: null,
  hidden: false,
  hasFocus() {{ return fakeHasFocus; }},
  addEventListener(evt, fn) {{
    if (!documentListeners[evt]) documentListeners[evt] = [];
    documentListeners[evt].push(fn);
  }},
  documentElement: {{
    style: {{
      setProperty(k, v) {{ _rootStyleProps[String(k)] = String(v); }},
      getPropertyValue(k) {{ return _rootStyleProps[String(k)] || ""; }},
    }},
  }},
  getElementById(id) {{
    if (!elementsById.has(id)) makeEl(String(id).startsWith("btn-") ? "button" : "div", id);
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
  innerWidth: 1280,
  innerHeight: 720,
  addEventListener(evt, fn) {{
    if (!windowListeners[evt]) windowListeners[evt] = [];
    windowListeners[evt].push(fn);
  }},
  getSelection: () => ({{ toString: () => "" }}),
}};
function dispatchWindowKey(code, key = "", repeat = false, mods = {{}}) {{
  const evt = {{
    code,
    key,
    repeat,
    ctrlKey: Boolean(mods.ctrlKey),
    metaKey: Boolean(mods.metaKey),
    altKey: Boolean(mods.altKey),
    shiftKey: Boolean(mods.shiftKey),
    preventDefault() {{}},
  }};
  for (const fn of (windowListeners.keydown || [])) fn(evt);
}}
function dispatchWindowKeyUp(code, key = "", mods = {{}}) {{
  const evt = {{
    code,
    key,
    ctrlKey: Boolean(mods.ctrlKey),
    metaKey: Boolean(mods.metaKey),
    altKey: Boolean(mods.altKey),
    shiftKey: Boolean(mods.shiftKey),
    preventDefault() {{}},
  }};
  for (const fn of (windowListeners.keyup || [])) fn(evt);
}}
function dispatchWindowBlur() {{
  for (const fn of (windowListeners.blur || [])) fn({{}});
}}
function dispatchWindowEvent(evt, payload = {{}}) {{
  for (const fn of (windowListeners[evt] || [])) fn(payload);
}}
function dispatchVisibilityChange(hidden) {{
  document.hidden = Boolean(hidden);
  for (const fn of (documentListeners.visibilitychange || [])) fn({{}});
}}
function setDocumentFocus(focused) {{
  fakeHasFocus = Boolean(focused);
}}
function dispatchWindowMouseMove(clientX, clientY, extra = {{}}) {{
  const evt = {{ clientX, clientY, ...extra, preventDefault() {{}} }};
  for (const fn of (windowListeners.mousemove || [])) fn(evt);
}}
function dispatchWindowMouseDown(button = 0, target = null) {{
  const evt = {{ button, target, preventDefault() {{}} }};
  for (const fn of (windowListeners.mousedown || [])) fn(evt);
}}
function dispatchWindowMouseUp(button = 0) {{
  const evt = {{ button, preventDefault() {{}} }};
  for (const fn of (windowListeners.mouseup || [])) fn(evt);
}}
function dispatchWindowWheel(deltaY, target = null) {{
  const evt = {{ deltaY, target, preventDefault() {{}} }};
  for (const fn of (windowListeners.wheel || [])) fn(evt);
}}
let fakeNowMs = 1000;
function setNowSec(sec) {{ fakeNowMs = Number(sec) * 1000; }}
const performance = {{ now: () => fakeNowMs }};
let lastRafCallback = null;
const requestAnimationFrame = (cb) => {{ lastRafCallback = cb; return nextRafId++; }};
const cancelAnimationFrame = (id) => {{ cancelledRafs.push(id); }};
const WebSocket = {{ OPEN: 1, CONNECTING: 0 }};

{script_src}

// Wire stub open websocket for sendPacket tests
state.ws = {{
  readyState: WebSocket.OPEN,
  send(raw) {{ sentPackets.push(JSON.parse(raw)); }},
  close() {{}},
}};

Promise.resolve((async () => {{
{test_body_js}
}})()).then((__result) => {{
  clearInterval(state.pingTimer);
  clearInterval(state.wsKeepaliveTimer);
  clearTimeout(state.handshakeTimer);
  clearTimeout(state.rtcTimeout);
  clearTimeout(state.rtcDisconnectTimer);
  clearTimeout(state.reviveDebounceTimer);
  console.log(JSON.stringify(__result));
  process.exit(0);
}}).catch((err) => {{
  console.error(err);
  process.exit(1);
}});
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
            state.pendingMoves = [{ seq: 1, direction: "RIGHT", sentAt: 999 }];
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
              predLenAfter: state.pendingMoves.length,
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

            // Dual shop gating: 99Y + 2R -> Medkit (100Y+1R) DISABLED; 110Y + 2R -> Medkit ENABLED, Buy Ally (200Y) DISABLED
            const reviveHiddenAlive = el.btnRevive.classList.contains("hidden");
            state.gamePlayers[0].yellow_coins = 99;
            state.gamePlayers[0].red_coins = 2;
            state.gamePlayers[0].medkit_cd = 0;
            state.gamePlayers[0].ally_buy_cd = 0;
            renderHud();
            const medkitDisabledAt99 = el.btnMedkit.disabled;

            state.gamePlayers[0].yellow_coins = 110;
            renderHud();
            const medkitDisabledAt110 = el.btnMedkit.disabled;
            const buyAllyDisabledAt110 = el.btnBuyAlly.disabled;
            el.btnMedkit.click();

            // 210Y + 2R -> Buy Ally (200Y) ENABLED; then ally_buy_cd > 0 disables Buy Ally
            state.gamePlayers[0].yellow_coins = 210;
            state.gamePlayers[0].ally_buy_cd = 0;
            renderHud();
            const buyAllyDisabledAt210 = el.btnBuyAlly.disabled;
            el.btnBuyAlly.click();
            state.gamePlayers[0].ally_buy_cd = 5.0;
            renderHud();
            const buyAllyDisabledCd = el.btnBuyAlly.disabled;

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
            setNowSec(2.0);
            state.gamePlayers[0].knocked_out = false;
            state.gamePlayers[0].reload_cd = 0;
            state.gdEnemyTiles.add("6,6");
            state.gamePlayers[0].x = 6;
            state.gamePlayers[0].y = 6;
            state.localOwnedPos = [6, 6];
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
              medkitDisabledAt99,
              medkitDisabledAt110,
              buyAllyDisabledAt110,
              buyAllyDisabledAt210,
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
        self.assertIn("NEUTRAL FLAGS", res["gdLobbyTexts"])
        self.assertIn("NORMAL (6)", res["gdLobbyTexts"])
        self.assertNotIn("MATCH TIMER:", res["gdLobbyTexts"])
        self.assertNotIn("FRUIT WAVES:", res["gdLobbyTexts"])

        self.assertIn({"type": "AIM", "direction": "UP"}, res["sentPackets"])
        self.assertTrue(
            any(p.get("type") == "SHOOT" and p.get("direction") == "UP" and "x" in p and "y" in p for p in res["sentPackets"])
        )
        self.assertTrue(
            any(p.get("type") == "MOVE_POS" and p.get("seq") == 1 and isinstance(p.get("steps"), list) for p in res["sentPackets"])
        )
        self.assertIn({"type": "BUY_ALLY_UNIT"}, res["sentPackets"])
        self.assertIn({"type": "USE_MEDKIT"}, res["sentPackets"])
        self.assertIn({"type": "REVIVE"}, res["sentPackets"])
        self.assertTrue(res["reviveHiddenAlive"])
        self.assertTrue(res["medkitDisabledAt99"])
        self.assertFalse(res["medkitDisabledAt110"])
        self.assertTrue(res["buyAllyDisabledAt110"])
        self.assertFalse(res["buyAllyDisabledAt210"])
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
        self.assertIn({"type": "MOVE_POS", "x": 3, "y": 2, "seq": 1, "steps": [[3, 2]]}, res["tilesArrowPkts"])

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

    def test_ground_defense_aim_repeat_dedup_unlimited_ally_buy_and_lb_minheight_reset(self) -> None:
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
                max_enemy_level: 5,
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
                  units: Array.from({ length: 12 }, (_, i) => [300 + i, 0, 1, 1, 5, 1, 5, 1.5]),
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
            // Unlimited cap: 12 Ally units on 1 Ally POI still allows Buy Ally!
            const buyAllyEnabledAboveOldCap = !el.btnBuyAlly.disabled;

            // Below 200Y -> disabled
            state.gamePlayers[0].yellow_coins = 199;
            renderHud();
            const buyAllyDisabledAt199 = el.btnBuyAlly.disabled;

            // 0 Ally POIs and 0 blue tiles -> disabled; 1 blue tile -> enabled at 200Y
            state.gamePlayers[0].yellow_coins = 200;
            state.gdPois = [{ id: 0, x: 1, y: 5, radius: 1, owner: "ENEMY", hp: 100 }];
            state.gdAllyTiles.clear();
            renderHud();
            const buyAllyDisabledNoBlue = el.btnBuyAlly.disabled;
            state.gdAllyTiles.add("1,5");
            renderHud();
            const buyAllyEnabledWithBlueTile = !el.btnBuyAlly.disabled;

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

            return {
              minHeightCleared,
              buyAllyEnabledAboveOldCap,
              buyAllyDisabledAt199,
              buyAllyDisabledNoBlue,
              buyAllyEnabledWithBlueTile,
              allyBuyCdMax: GD_ALLY_BUY_CD_MAX,
              upAimCount,
              downAimCount,
            };
            """,
        )
        self.assertTrue(res["minHeightCleared"], "resetLiveLeaderboard must clear stale minHeight")
        self.assertTrue(res["buyAllyEnabledAboveOldCap"], "Buy Ally must remain enabled with unlimited cap")
        self.assertTrue(res["buyAllyDisabledAt199"], "Buy Ally must disable below 200Y")
        self.assertTrue(res["buyAllyDisabledNoBlue"], "Buy Ally must disable with 0 Ally POIs and 0 blue tiles")
        self.assertTrue(res["buyAllyEnabledWithBlueTile"], "Buy Ally must enable at 200Y when at least 1 blue tile exists")
        self.assertAlmostEqual(res["allyBuyCdMax"], 10.0, places=2)
        self.assertEqual(res["upAimCount"], 1, "Repeated/duplicate AIM must send only once")
        self.assertEqual(res["downAimCount"], 1)

    def test_v1_5_0_version_and_rolling_swell_afterglow_pulse_hidden_in_pois(self) -> None:
        self.assertNotIn("v1.4.8", self.html, "Stale v1.4.8 string still present in docs/index.html")
        self.assertNotIn("v1.4.7", self.html, "Stale v1.4.7 string still present in docs/index.html")
        self.assertNotIn("v1.4.6", self.html, "Stale v1.4.6 string still present in docs/index.html")
        self.assertNotIn("v1.4.5", self.html, "Stale v1.4.5 string still present in docs/index.html")
        self.assertNotIn("v1.4.4", self.html, "Stale v1.4.4 string still present in docs/index.html")
        self.assertNotIn("v1.4.3", self.html, "Stale v1.4.3 string still present in docs/index.html")
        self.assertNotIn("v1.4.2", self.html, "Stale v1.4.2 string still present in docs/index.html")
        self.assertNotIn("v1.3.11", self.html, "Stale v1.3.11 string still present in docs/index.html")
        self.assertNotIn("v1.3.10", self.html, "Stale v1.3.10 string still present in docs/index.html")
        self.assertNotIn("v1.3.9", self.html, "Stale v1.3.9 string still present in docs/index.html")
        self.assertNotIn("v1.3.8", self.html, "Stale v1.3.8 string still present in docs/index.html")
        self.assertNotIn("v1.3.7", self.html, "Stale v1.3.7 string still present in docs/index.html")
        self.assertNotIn("v1.3.6", self.html, "Stale v1.3.6 string still present in docs/index.html")
        self.assertNotIn("v1.3.5", self.html, "Stale v1.3.5 string still present in docs/index.html")
        self.assertNotIn("v1.3.2", self.html, "Stale v1.3.2 string still present in docs/index.html")
        self.assertNotIn("v1.2.0", self.html, "Stale v1.2.0 string still present in docs/index.html")
        self.assertIn("<title>MAZE BATTLE // WEB CLIENT v1.5.0</title>", self.html)
        self.assertIn("WEB CLIENT v1.5.0", self.html)
        self.assertIn("WEB CLIENT v1.5.0 // UP TO 9 PLAYERS // CLOUDFLARE RELAY", self.html)
        self.assertIn('placeholder="MB2-XXXXXX"', self.html)

        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 14 }, () => Array(14).fill(0));
            const flatPath = [];
            for (let x = 2; x < 12; x++) flatPath.push(x, 5); // 10 pts, 9 steps: (2,5)..(11,5)

            const drawnGreenRects = [];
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
                      if (typeof curFill === "string" && curFill.startsWith("rgb(") && curFill !== GD_ENEMY_GREEN_BASE && curFill !== rgbStr(FLOOR_RGB)) {
                        drawnGreenRects.push({ fill: curFill, x, y, w, h });
                      }
                    };
                  }
                  return target[prop];
                },
              });
            };

            const pois = [
              { id: 0, x: 2, y: 5, radius: 1, span: 3, is_center: false, owner: "ENEMY", hp: 100 }, // 3x3 covers x=1..3
              { id: 1, x: 9, y: 5, radius: 2, span: 5, is_center: true, owner: "NEUTRAL", capture_progress: 0 }, // 5x5 covers x=7..11
            ];

            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 14,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois, ally_tiles: [], enemy_tiles: [[4, 5], [5, 5], [6, 5]] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 1, y: 1, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois, units: [], pulses: [[1, 0.0, flatPath]], red_coins: [], heal_bubbles: [] },
              },
            });

            // At dt=0 (headF=0 -> (2,5), inside 3x3 POI): hidden!
            drawnGreenRects.length = 0;
            setNowSec(10.0);
            drawMazeFrame();
            const hiddenAtCenter = drawnGreenRects.length;

            // At dt=1.00s (MEDIUM=4.0/s -> headF=4.0 -> tile (6,5) with afterglow trailing across (5,5),(4,5)):
            // All three tiles (4,5), (5,5), (6,5) are outside both POIs!
            drawnGreenRects.length = 0;
            setNowSec(11.00);
            drawMazeFrame();
            const br = state.lastBoardRect;
            const baseCell = br.boardPx / br.n;
            const outsideCount = drawnGreenRects.length;
            const maxSwellRatio = drawnGreenRects.reduce((m, r) => Math.max(m, r.w / baseCell), 0);
            const hasBlendedAfterglow = drawnGreenRects.some((r) => r.fill !== GD_ENEMY_GREEN_PULSE);

            // Check that no rect is drawn inside the 3x3 POI (x=1..3) or 5x5 POI (x=7..11) even when pulse enters 5x5 POI at dt=1.8s (headF=7.2)
            drawnGreenRects.length = 0;
            setNowSec(11.8);
            drawMazeFrame();
            const poiX0 = br.bx + Math.round((7 * br.boardPx) / br.n);
            const anyInside5x5 = drawnGreenRects.some((r) => (r.x + r.w / 2) >= poiX0);

            return {
              appVersion: typeof APP_VERSION !== "undefined" ? APP_VERSION : null,
              pulseSpeeds: typeof GD_PULSE_SPEED_BY_DIFF !== "undefined" ? GD_PULSE_SPEED_BY_DIFF : null,
              hiddenAtCenter,
              outsideCount,
              maxSwellRatio,
              hasBlendedAfterglow,
              anyInside5x5,
            };
            """,
        )
        self.assertEqual(res["appVersion"], "v1.5.0")
        self.assertEqual(res["pulseSpeeds"], {"EASY": 3.0, "MEDIUM": 4.0, "HARD": 5.0, "INSANE": 5.0})
        self.assertEqual(res["hiddenAtCenter"], 0)
        self.assertGreaterEqual(res["outsideCount"], 2, "Rolling afterglow should illuminate multiple trailing tiles")
        self.assertGreater(res["maxSwellRatio"], 1.04, "Active wave head should swell up toward 1.12x")
        self.assertLessEqual(res["maxSwellRatio"], 1.18)
        self.assertTrue(res["hasBlendedAfterglow"], "Afterglow tiles should smoothly blend RGB between base and peak")
        self.assertFalse(res["anyInside5x5"], "Pulse tiles inside 5x5 POI zone must stay hidden")

    def test_gd_split_ally_enemy_poi_capture_sfx(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            const played = [];
            sfx.play = (cue) => played.push(cue);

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
            played.length = 0;

            applyStateUpdate({
              events: [
                { kind: "POI_CAPTURED", poi_id: 1, owner: "ALLY", x: 5, y: 5 },
                { kind: "POI_CAPTURED", poi_id: 2, owner: "ENEMY", x: 8, y: 5 },
              ],
            }, false);

            return {
              played,
              hasAllyVol: "poi_capture_ally" in sfx.volumes,
              hasEnemyVol: "poi_capture_enemy" in sfx.volumes,
              hasLegacyVol: "poi_capture" in sfx.volumes,
            };
            """,
        )
        self.assertTrue(res["hasAllyVol"])
        self.assertTrue(res["hasEnemyVol"])
        self.assertTrue(res["hasLegacyVol"])
        self.assertEqual(res["played"], ["poi_capture_ally", "poi_capture_enemy"])

    def test_gd_ai_unit_spawn_motion_and_death_animations(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            const rings = [];
            const arcs = [];
            const origGetCtx = el.canvas.getContext.bind(el.canvas);
            el.canvas.getContext = () => {
              const ctx = origGetCtx();
              let curStroke = "";
              let curAlpha = 1;
              let lastArc = null;
              return new Proxy(ctx, {
                set(target, prop, val) {
                  if (prop === "strokeStyle") curStroke = val;
                  if (prop === "globalAlpha") curAlpha = val;
                  target[prop] = val;
                  return true;
                },
                get(target, prop) {
                  if (prop === "arc") {
                    return (x, y, r, s, e) => {
                      lastArc = { x, y, r, alpha: curAlpha, stroke: curStroke };
                      arcs.push(lastArc);
                    };
                  }
                  if (prop === "stroke") {
                    return () => {
                      if (lastArc && (curStroke === "#ffffff" || curStroke === "#ff4444")) {
                        rings.push({ stroke: curStroke, r: lastArc.r, alpha: curAlpha });
                      }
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
                gd: {
                  pois: [],
                  units: [
                    [101, 0, 1, 2, 5, 2, 5, 3.0],
                    [202, 1, 1, 8, 5, 8, 5, 2.0],
                  ],
                  pulses: [],
                  red_coins: [],
                  heal_bubbles: [],
                },
              },
            });

            // Phase 1 (t=10.10, dt=0.10 < 0.233): body shrinks from 2.26x -> 1.0x, alpha < 1, no shockwave rings yet
            rings.length = 0;
            arcs.length = 0;
            setNowSec(10.10);
            drawMazeFrame();
            const p1Rings = rings.length;
            const p1MaxR = arcs.reduce((m, a) => Math.max(m, a.r), 0);
            const p1HasFade = arcs.some((a) => a.alpha > 0.1 && a.alpha < 0.9);

            // Phase 2 (t=10.35, dt=0.35 in [0.233, 0.583)): white ally ring + red enemy ring
            rings.length = 0;
            setNowSec(10.35);
            drawMazeFrame();
            const p2Colors = rings.map((r) => r.stroke).sort();
            const p2RingAlpha = rings.length ? rings[0].alpha : -1;

            // Movement fast-out zip: move unit 101 from (2,5) -> (3,5) at t=11.0
            setNowSec(11.0);
            applyStateUpdate({
              events: [],
              gd: {
                units: [
                  [101, 0, 1, 3, 5, 2, 5, 3.0],
                  [202, 1, 1, 8, 5, 8, 5, 2.0],
                ],
              },
            }, false);
            const motion101 = state.gdUnitMotion.get(101);
            const [midRx] = getGdUnitRenderPos(motion101, 11.05);
            const [endRx] = getGdUnitRenderPos(motion101, 11.40);

            // Death ghost: remove unit 202 at t=12.0 -> ghost active for 0.333s then pruned
            setNowSec(12.0);
            applyStateUpdate({
              events: [],
              gd: { units: [[101, 0, 1, 3, 5, 2, 5, 3.0]] },
            }, false);
            const deathsAfterDespawn = state.gdUnitDeaths.length;
            setNowSec(12.15);
            drawMazeFrame();
            const deathsMidFade = state.gdUnitDeaths.length;
            setNowSec(12.40);
            drawMazeFrame();
            const deathsAfterExpire = state.gdUnitDeaths.length;

            return {
              p1Rings,
              p1MaxR,
              p1HasFade,
              p2Colors,
              p2RingAlpha,
              midRx,
              endRx,
              deathsAfterDespawn,
              deathsMidFade,
              deathsAfterExpire,
            };
            """,
        )
        self.assertEqual(res["p1Rings"], 0)
        self.assertGreater(res["p1MaxR"], 20.0)
        self.assertTrue(res["p1HasFade"])
        self.assertEqual(res["p2Colors"], ["#ff4444", "#ffffff"])
        self.assertGreater(res["p2RingAlpha"], 0.0)
        self.assertLess(res["p2RingAlpha"], 1.0)
        self.assertGreater(res["midRx"], 2.0)
        self.assertLess(res["midRx"], 3.0)
        self.assertAlmostEqual(res["endRx"], 3.0, places=3)
        self.assertEqual(res["deathsAfterDespawn"], 1)
        self.assertEqual(res["deathsMidFade"], 1)
        self.assertEqual(res["deathsAfterExpire"], 0)

    def test_gd_cascading_tile_rip_bfs_for_enemy_and_ally_tiles(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            let rotateCalls = 0;
            const origGetCtx = el.canvas.getContext.bind(el.canvas);
            el.canvas.getContext = () => {
              const ctx = origGetCtx();
              return new Proxy(ctx, {
                get(target, prop) {
                  if (prop === "rotate") {
                    return () => { rotateCalls += 1; };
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
              gd_init: {
                difficulty: "MEDIUM",
                pois: [],
                ally_tiles: [[2, 2], [3, 2], [4, 2], [5, 2]],
                enemy_tiles: [[2, 5], [3, 5], [4, 5], [5, 5], [6, 5]],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 1, y: 1, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // Sever enemy chain (3,5)..(6,5) next to surviving (2,5), and ally chain (3,2)..(5,2) next to surviving (2,2)
            setNowSec(11.0);
            applyStateUpdate({
              events: [],
              gd: {
                enemy_removed: [[6, 5], [4, 5], [5, 5], [3, 5]],
                ally_removed: [[5, 2], [3, 2], [4, 2]],
              },
            }, false);

            const enemyRips = state.gdTileRips.filter((r) => r.team === "ENEMY");
            const allyRips = state.gdTileRips.filter((r) => r.team === "ALLY");
            const enemyOrder = enemyRips.map((r) => r.x);
            const enemyStarts = enemyRips.map((r) => Number((r.startAt - 11.0).toFixed(4)));
            const allyOrder = allyRips.map((r) => r.x);
            const allyStarts = allyRips.map((r) => Number((r.startAt - 11.0).toFixed(4)));

            // At t=11.01, seed tiles (dist=0, startAt=11.0) are actively ripping (rotated!), later tiles still pending
            rotateCalls = 0;
            setNowSec(11.01);
            drawMazeFrame();
            const rotatesDuringRip = rotateCalls;
            const remainingMidRip = state.gdTileRips.length;

            // At t=12.0, all rips expired and pruned
            setNowSec(12.0);
            drawMazeFrame();
            const remainingAfterExpire = state.gdTileRips.length;

            return {
              enemyOrder,
              enemyStarts,
              allyOrder,
              allyStarts,
              rotatesDuringRip,
              remainingMidRip,
              remainingAfterExpire,
            };
            """,
        )
        self.assertEqual(res["enemyOrder"], [3, 4, 5, 6])
        self.assertEqual(res["allyOrder"], [3, 4, 5])
        self.assertTrue(
            all(res["enemyStarts"][i] < res["enemyStarts"][i + 1] for i in range(len(res["enemyStarts"]) - 1)),
            f"Enemy rip startAt must strictly increase along BFS chain: {res['enemyStarts']}",
        )
        self.assertTrue(
            all(res["allyStarts"][i] < res["allyStarts"][i + 1] for i in range(len(res["allyStarts"]) - 1)),
            f"Ally rip startAt must strictly increase along BFS chain: {res['allyStarts']}",
        )
        self.assertGreaterEqual(res["rotatesDuringRip"], 2)
        self.assertEqual(res["remainingMidRip"], 7)
        self.assertEqual(res["remainingAfterExpire"], 0)

    def test_gd_graceful_pulse_afterglow_tail_out(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            const flatPath = [2, 5, 3, 5, 4, 5, 5, 5, 6, 5, 7, 5]; // 6 pts (5 steps)
            const drawnPulseFills = [];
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
                      if (typeof curFill === "string" && curFill.startsWith("rgb(") && curFill !== GD_ENEMY_GREEN_BASE && curFill !== rgbStr(FLOOR_RGB)) {
                        drawnPulseFills.push({ fill: curFill, x, y, w, h });
                      }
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
              gd_init: {
                difficulty: "MEDIUM",
                pois: [],
                ally_tiles: [],
                enemy_tiles: [[2, 5], [3, 5], [4, 5], [5, 5], [6, 5], [7, 5]],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 1, y: 1, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [[77, 0.8, flatPath]], red_coins: [], heal_bubbles: [] },
              },
            });

            // Pulse 77 finishes on server -> disappears from gd.pulses at t=10.2
            setNowSec(10.2);
            applyStateUpdate({ events: [], gd: { pulses: [] } }, false);
            const fadingCountAfterFinish = state.gdFadingPulses.length;
            const fadingPid = state.gdFadingPulses.length ? state.gdFadingPulses[0].pid : null;

            // At t=10.35, trailing tiles still visibly glow while fading out
            drawnPulseFills.length = 0;
            setNowSec(10.35);
            drawMazeFrame();
            const glowingDuringTailOut = drawnPulseFills.length;
            const fadingStillAlive = state.gdFadingPulses.length;

            // At t=13.0, headF far past (numPts - 1) + 3.05 -> pruned cleanly!
            drawnPulseFills.length = 0;
            setNowSec(13.0);
            drawMazeFrame();
            const fadingAfterPrune = state.gdFadingPulses.length;
            const glowingAfterPrune = drawnPulseFills.length;

            return {
              fadingCountAfterFinish,
              fadingPid,
              glowingDuringTailOut,
              fadingStillAlive,
              fadingAfterPrune,
              glowingAfterPrune,
            };
            """,
        )
        self.assertEqual(res["fadingCountAfterFinish"], 1)
        self.assertEqual(res["fadingPid"], 77)
        self.assertGreaterEqual(res["glowingDuringTailOut"], 2)
        self.assertEqual(res["fadingStillAlive"], 1)
        self.assertEqual(res["fadingAfterPrune"], 0)
        self.assertEqual(res["glowingAfterPrune"], 0)

    def test_gd_dev_mode_stats_console_toggle_formatting_and_lmb_exclusion(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };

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
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false, reload_cd: 0 }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // 1. Hidden in normal non-dev match; F3 does nothing
            const hiddenInNormalMatch = el.gdDevConsole.classList.contains("hidden");
            dispatchWindowKey("F3", "F3", false);
            const openAfterF3NonDev = state.devConsoleOpen;

            // 2. Host sends dev_stats -> console appears collapsed with 4 default pinned stats
            applyStateUpdate({
              events: [],
              dev_stats: {
                atk_pct: 62,
                cap_pct: 38,
                enemy_level: 3,
                enemy_level_min: 1,
                max_enemy_level: 5,
                enemy_poi_levels: [1, 2, 3],
                unique_enemy_pois: 4,
                last_stray_batch: 7,
                next_stray_sec: 12.34,
                enemy_poi_units: 8,
                enemy_poi_cap: 12,
                stray_units: 5,
                stray_cap: 50,
                ally_units: 6,
                ally_poi_cap: 20,
                ally_buy_cap: 0,
                pulse_rate: 2,
                pulse_speed: 3,
                active_pulses: 4,
                next_enemy_poi_spawn: 3.45,
                next_ally_poi_spawn: 1.25,
                enemy_tile_pct: 24.56,
                ally_tile_pct: 31.24,
                yellow_pool_rate: 4.5,
                next_red_coin_sec: 9.8,
                tick_ms: 1.234,
                maze_kind: "V1-ASYM",
              },
            }, false);

            const visibleWithDevStats = !el.gdDevConsole.classList.contains("hidden");
            const collapsedByDefault = !state.devConsoleOpen;
            const defaultPinnedTexts = collectTexts(el.gdDevPinned);

            // 3. F3 opens (repeat ignored), Backquote closes, button click opens
            dispatchWindowKey("F3", "F3", false);
            dispatchWindowKey("F3", "F3", true);
            const openAfterF3 = state.devConsoleOpen;
            const listVisibleWhenOpen = !el.gdDevList.classList.contains("hidden");
            const pinnedHiddenWhenOpen = el.gdDevPinned.classList.contains("hidden");

            dispatchWindowKey("Backquote", "`", false);
            const openAfterBackquote = state.devConsoleOpen;

            el.btnDevConsole.click();
            const openAfterBtnClick = state.devConsoleOpen;

            // 4. [ ALL ] enables all 10 stats; collapsing shows all 10 formatted strings
            el.btnDevAll.click();
            el.btnDevConsole.click();
            const allPinnedTexts = collectTexts(el.gdDevPinned);

            // 5. [ NONE ] hides all pinned stats; toggling one row shows only that stat
            el.btnDevConsole.click();
            el.btnDevNone.click();
            el.btnDevConsole.click();
            const pinnedHiddenAfterNone = el.gdDevPinned.classList.contains("hidden");

            el.btnDevConsole.click();
            // Click the 9th row (economy, index 8)
            el.gdDevList.children[8].click();
            el.btnDevConsole.click();
            const econOnlyPinned = collectTexts(el.gdDevPinned);

            // 6. Clicking inside #gd-dev-console or its non-button child must NOT fire LMB SHOOT
            sentPackets.length = 0;
            setNowSec(25.0);
            dispatchWindowMouseDown(0, el.gdDevConsole);
            dispatchWindowMouseDown(0, el.gdDevPinned);
            const shotsOnDevConsole = sentPackets.filter((p) => p.type === "SHOOT").length;
            const lmbHeldOnDevConsole = state.lmbHeld;

            // 7. Verify equal-level (L2/5 (2P)) and zero-level (NONE) E-LVL formatting
            const eLvlSpec = DEV_STAT_SPECS.find((s) => s.key === "enemy_lvl");
            const eLvlSame = eLvlSpec.fmt({ enemy_level: 2, enemy_level_min: 2, max_enemy_level: 5, enemy_poi_levels: [2, 2] });
            const eLvlNone = eLvlSpec.fmt({ enemy_level: 0, enemy_level_min: 0, max_enemy_level: 5, enemy_poi_levels: [] });

            return {
              hiddenInNormalMatch,
              openAfterF3NonDev,
              visibleWithDevStats,
              collapsedByDefault,
              defaultPinnedTexts,
              openAfterF3,
              listVisibleWhenOpen,
              pinnedHiddenWhenOpen,
              openAfterBackquote,
              openAfterBtnClick,
              allPinnedTexts,
              pinnedHiddenAfterNone,
              econOnlyPinned,
              shotsOnDevConsole,
              lmbHeldOnDevConsole,
              eLvlSame,
              eLvlNone,
            };
            """,
        )
        self.assertTrue(res["hiddenInNormalMatch"])
        self.assertFalse(res["openAfterF3NonDev"])
        self.assertTrue(res["visibleWithDevStats"])
        self.assertTrue(res["collapsedByDefault"])
        self.assertEqual(
            res["defaultPinnedTexts"],
            [
                "RATIO: ATK 62% / CAP 38%",
                "E-LVL: L1-L3/5 (3P)",
                "BATCH: LAST 7 | NEXT 12.3s",
                "E-AI: POI 8/12 | STR 5/50",
                "NET: --MS [RELAY]",
            ],
        )
        self.assertTrue(res["openAfterF3"])
        self.assertTrue(res["listVisibleWhenOpen"])
        self.assertTrue(res["pinnedHiddenWhenOpen"])
        self.assertFalse(res["openAfterBackquote"])
        self.assertTrue(res["openAfterBtnClick"])
        self.assertEqual(
            res["allPinnedTexts"],
            [
                "RATIO: ATK 62% / CAP 38%",
                "E-LVL: L1-L3/5 (3P)",
                "BATCH: LAST 7 | NEXT 12.3s",
                "E-AI: POI 8/12 | STR 5/50",
                "A-AI: 6/20 (UNL)",
                "PULSE: 2/s @ 3 | ACT 4",
                "SPAWN: E 3.5s | A 1.3s",
                "TILES: E 24.6% | A 31.2%",
                "ECON: 4.5Y/s | RED 9.8s",
                "ENG: 1.23ms | V1-ASYM",
                "NET: --MS [RELAY]",
            ],
        )
        self.assertTrue(res["pinnedHiddenAfterNone"])
        self.assertEqual(res["econOnlyPinned"], ["ECON: 4.5Y/s | RED 9.8s"])
        self.assertEqual(res["shotsOnDevConsole"], 0)
        self.assertFalse(res["lmbHeldOnDevConsole"])
        self.assertEqual(res["eLvlSame"], "L2/5 (2P)")
        self.assertEqual(res["eLvlNone"], "NONE")

    def test_lobby_dev_mode_maze_gen_display(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };
            const baseLobby = (gamemode, mazeGen, devMode) => ({
              type: "LOBBY_STATE",
              room_code: "MB1-mg-ABCDEF123456",
              tunnel_active: true,
              players: [{ player_id: "p1", username: "Host", slot: 0, is_host: true }],
              settings: { ...defaultSettings(), gamemode, maze_gen: mazeGen },
              dev_mode: devMode,
            });

            state.localPlayerId = "p1";
            state.devMode = false;

            // 1. Non-dev Tiles Coloring & Ground Defense -> MAZE GEN hidden
            applyLobbyState(baseLobby(MODE_TILES, "V2", false));
            const nonDevTiles = collectTexts(el.lobbySettings).join(" | ");
            applyLobbyState(baseLobby(MODE_GROUND, "V2", false));
            const nonDevGround = collectTexts(el.lobbySettings).join(" | ");

            // 2. Dev Tiles Coloring -> MAZE GEN: V2 (EXP) shown
            applyLobbyState(baseLobby(MODE_TILES, "V2", true));
            const devTilesV2 = collectTexts(el.lobbySettings).join(" | ");

            // 3. Dev Escape Master -> MAZE GEN: V1 shown
            applyLobbyState(baseLobby(MODE_ESCAPE, "V1", true));
            const devEscapeV1 = collectTexts(el.lobbySettings).join(" | ");

            // 4. Dev Ground Defense -> MAZE GEN: V2 (EXP) shown
            applyLobbyState(baseLobby(MODE_GROUND, "V2", true));
            const devGroundV2 = collectTexts(el.lobbySettings).join(" | ");

            return {
              constV1: typeof MAZE_GEN_V1 !== "undefined" ? MAZE_GEN_V1 : null,
              constV2: typeof MAZE_GEN_V2 !== "undefined" ? MAZE_GEN_V2 : null,
              defaultMazeGen: defaultSettings().maze_gen ?? null,
              nonDevTiles,
              nonDevGround,
              devTilesV2,
              devEscapeV1,
              devGroundV2,
            };
            """,
        )
        self.assertEqual(res["constV1"], "V1")
        self.assertEqual(res["constV2"], "V2")
        self.assertEqual(res["defaultMazeGen"], "V1")
        self.assertNotIn("MAZE GEN:", res["nonDevTiles"])
        self.assertNotIn("MAZE GEN:", res["nonDevGround"])
        self.assertIn("MAZE GEN: | V2 (EXP)", res["devTilesV2"])
        self.assertIn("MAZE GEN: | V1", res["devEscapeV1"])
        self.assertIn("MAZE GEN: | V2 (EXP)", res["devGroundV2"])

    def test_uniform_poi_flag_icon_size_and_updated_shop_cost_labels(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 35 }, () => Array(35).fill(0));
            const flagPixelWidths = [];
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
                      if (curFill === GD_NEUTRAL_FLAG) flagPixelWidths.push(w);
                    };
                  }
                  return target[prop];
                },
              });
            };

            // Choose multiple coordinates on 35x35 where per-tile edges[x+1]-edges[x] alternate 17px vs 18px
            const pois = [
              { id: 0, x: 2, y: 2, span: 3, owner: "NEUTRAL", capture_progress: 0 },
              { id: 1, x: 5, y: 7, span: 3, owner: "NEUTRAL", capture_progress: 0 },
              { id: 2, x: 17, y: 17, span: 5, owner: "NEUTRAL", capture_progress: 0 },
              { id: 3, x: 28, y: 30, span: 3, owner: "NEUTRAL", capture_progress: 0 },
            ];
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 35,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois, ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois, units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            flagPixelWidths.length = 0;
            drawMazeFrame();

            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };

            return {
              uniqueFlagPxWidths: Array.from(new Set(flagPixelWidths)),
              medkitCost: GD_MEDKIT_YELLOW_COST,
              allyCost: GD_ALLY_YELLOW_COST,
              medkitCostLabel: collectTexts(el.gdMedkitCostY).join(""),
              allyCostLabel: collectTexts(el.gdAllyCostY).join(""),
            };
            """,
        )
        self.assertEqual(len(res["uniqueFlagPxWidths"]), 1, f"Expected uniform flag pixel size, got {res['uniqueFlagPxWidths']}")
        self.assertEqual(res["medkitCost"], 100)
        self.assertEqual(res["allyCost"], 200)
        self.assertEqual(res["medkitCostLabel"], "100")
        self.assertEqual(res["allyCostLabel"], "200")
        # Enlarged bottom-left HP bar & right-hand SQUAD sidebar CSS rules + compact 1020px breakpoint + x6 badge
        self.assertIn("width: 268px;", self.html)
        self.assertRegex(self.html, r"\.gd-hp-bar\s*\{[^}]*height:\s*216px;")
        self.assertRegex(self.html, r"\.gd-squad-bar\s*\{[^}]*height:\s*12px;")
        self.assertIn('<span class="gd-ally-qty" aria-hidden="true">x6</span>', self.html)
        self.assertIn('aria-label="Spawn 6 Ally Reinforcements"', self.html)
        self.assertIn("@media (max-width: 1020px)", self.html)

    def test_hold_to_move_all_gamemodes_and_keyup_blur_stop(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB1-gd-ABCDEF123456" });

            // 1. Ground Defense: WASD hold-to-move (0.12s delay -> 1/8.4s = 8.4 tiles/s interval)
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
            const gdAfterInitial = sentPackets.filter((p) => p.type === "MOVE_POS").map((p) => [p.x, p.y]);

            setNowSec(10.11);
            processHeldInputs(10.11);
            const gdBeforeDelay = sentPackets.filter((p) => p.type === "MOVE_POS").length;

            setNowSec(10.12);
            processHeldInputs(10.12);
            const gdAtDelay = sentPackets.filter((p) => p.type === "MOVE_POS").length;

            setNowSec(10.12 + 1 / 8.4 - 0.01);
            processHeldInputs(10.12 + 1 / 8.4 - 0.01);
            const gdBeforeInterval = sentPackets.filter((p) => p.type === "MOVE_POS").length;

            setNowSec(10.12 + 1 / 8.4);
            processHeldInputs(10.12 + 1 / 8.4);
            const gdAtInterval = sentPackets.filter((p) => p.type === "MOVE_POS").length;

            // Latest held key wins (KeyS over KeyD), releasing KeyS falls back to KeyD
            setNowSec(10.60);
            dispatchWindowKey("KeyS", "s", false);
            dispatchWindowKeyUp("KeyS", "s");
            setNowSec(10.72);
            processHeldInputs(10.72);
            const gdStackCoords = sentPackets.filter((p) => p.type === "MOVE_POS").slice(-2).map((p) => [p.x, p.y]);

            // Releasing KeyD stops all movement
            dispatchWindowKeyUp("KeyD", "d");
            const gdBeforeStop = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            setNowSec(12.0);
            processHeldInputs(12.0);
            const gdAfterStop = sentPackets.filter((p) => p.type === "MOVE_POS").length;

            // 2. Tiles Coloring: Arrows hold-to-move (0.12s delay -> 8.4 tiles/s) + blur clears held keys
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
            setNowSec(20.12);
            processHeldInputs(20.12);
            setNowSec(20.12 + 1 / 8.4);
            processHeldInputs(20.12 + 1 / 8.4);
            const tilesCountBeforeBlur = sentPackets.filter((p) => p.type === "MOVE_POS" && p.y === 2).length;

            dispatchWindowBlur();
            setNowSec(21.50);
            processHeldInputs(21.50);
            const tilesCountAfterBlur = sentPackets.filter((p) => p.type === "MOVE_POS" && p.y === 2).length;

            return {
              gdAfterInitial,
              gdBeforeDelay,
              gdAtDelay,
              gdBeforeInterval,
              gdAtInterval,
              gdStackCoords,
              gdStopped: gdAfterStop === gdBeforeStop,
              tilesCountBeforeBlur,
              tilesStoppedOnBlur: tilesCountAfterBlur === tilesCountBeforeBlur,
            };
            """,
        )
        self.assertEqual(res["gdAfterInitial"], [[3, 2]])
        self.assertEqual(res["gdBeforeDelay"], 1)
        self.assertEqual(res["gdAtDelay"], 2)
        self.assertEqual(res["gdBeforeInterval"], 2)
        self.assertEqual(res["gdAtInterval"], 3)
        self.assertEqual(res["gdStackCoords"], [[5, 3], [6, 3]])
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

            // 1. Rapid-tap Space at 10 shots/sec (every 0.10s), while 0.05s tap is gated by 0.10s cooldown
            sentPackets.length = 0;
            for (let i = 0; i < 10; i++) {
              setNowSec(10.0 + i * 0.10);
              dispatchWindowKey("Space", " ", false);
              dispatchWindowKeyUp("Space", " ");
            }
            const rapidTapShots = sentPackets.filter((p) => p.type === "SHOOT").length;
            setNowSec(10.95);
            dispatchWindowKey("Space", " ", false);
            dispatchWindowKeyUp("Space", " ");
            const rapidTapBlockedSub100ms = sentPackets.filter((p) => p.type === "SHOOT").length;

            // 2. Held Space fires at 6 shots/sec (1/6s interval), ignoring OS key repeat
            sentPackets.length = 0;
            setNowSec(20.0);
            dispatchWindowKey("Space", " ", false);
            dispatchWindowKey("Space", " ", true);
            const heldAfterInitial = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(20.0 + 1 / 6 - 0.02);
            processHeldInputs(20.0 + 1 / 6 - 0.02);
            const heldBeforeSixth = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(20.0 + 1 / 6);
            processHeldInputs(20.0 + 1 / 6);
            const heldAtSixth = sentPackets.filter((p) => p.type === "SHOOT").length;

            setNowSec(20.0 + 2 / 6);
            processHeldInputs(20.0 + 2 / 6);
            const heldAtTwoSixths = sentPackets.filter((p) => p.type === "SHOOT").length;

            dispatchWindowKeyUp("Space", " ");
            setNowSec(22.00);
            processHeldInputs(22.00);
            const heldAfterRelease = sentPackets.filter((p) => p.type === "SHOOT").length;

            return { rapidTapShots, rapidTapBlockedSub100ms, heldAfterInitial, heldBeforeSixth, heldAtSixth, heldAtTwoSixths, heldAfterRelease };
            """,
        )
        self.assertEqual(res["rapidTapShots"], 10)
        self.assertEqual(res["rapidTapBlockedSub100ms"], 10)
        self.assertEqual(res["heldAfterInitial"], 1)
        self.assertEqual(res["heldBeforeSixth"], 1)
        self.assertEqual(res["heldAtSixth"], 2)
        self.assertEqual(res["heldAtTwoSixths"], 3)
        self.assertEqual(res["heldAfterRelease"], 3)

    def test_gd_mouse_aim_and_lmb_shoot_controls(self) -> None:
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
              gd_init: {
                difficulty: "MEDIUM",
                pois: [{ id: 0, x: 5, y: 5, radius: 1, owner: "ALLY", hp: 100 }],
                ally_tiles: [],
                enemy_tiles: [],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{
                  player_id: "p1", username: "Host", slot: 0, x: 5, y: 5,
                  hp: 100, lives: 2, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT",
                  yellow_coins: 100, red_coins: 2, medkit_cd: 0, ally_buy_cd: 0,
                }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: {
                  pois: [{ id: 0, x: 5, y: 5, radius: 1, owner: "ALLY", hp: 100 }],
                  units: [], pulses: [], red_coins: [], heal_bubbles: [],
                },
              },
            });
            drawMazeFrame();
            const br = state.lastBoardRect;
            const cell = br.boardPx / br.n;
            const pCx = br.bx + 5.5 * cell;
            const pCy = br.by + 5.5 * cell;

            // 1. Mouse move aims toward cursor and deduplicates same direction
            sentPackets.length = 0;
            dispatchWindowMouseMove(pCx, pCy - 120); // UP
            dispatchWindowMouseMove(pCx, pCy - 140); // still UP -> deduped
            dispatchWindowMouseMove(pCx - 120, pCy); // LEFT
            const aimAfterMouse = sentPackets.filter((p) => p.type === "AIM").map((p) => p.direction);

            // 2. Arrow key overrides aim, and stationary mousemove at same coords must NOT override Arrow key
            sentPackets.length = 0;
            dispatchWindowKey("ArrowDown", "ArrowDown", false);
            dispatchWindowMouseMove(pCx - 120, pCy); // identical coords -> ignored!
            const aimAfterArrowAndStationaryMouse = sentPackets.filter((p) => p.type === "AIM").map((p) => p.direction);
            const curAimDir = state.gdLocalAimDir;

            // 3. Clicking a shop button must NOT fire a laser or engage lmbHeld
            sentPackets.length = 0;
            setNowSec(15.0);
            dispatchWindowMouseDown(0, el.btnMedkit);
            const shotsOnShopBtn = sentPackets.filter((p) => p.type === "SHOOT").length;
            const lmbHeldOnShopBtn = state.lmbHeld;

            // 4. Rapid LMB clicks on board fire up to 10 shots/s
            sentPackets.length = 0;
            for (let i = 0; i < 10; i++) {
              setNowSec(20.0 + i * 0.10);
              dispatchWindowMouseDown(0, el.canvas);
              dispatchWindowMouseUp(0);
            }
            const rapidLmbShots = sentPackets.filter((p) => p.type === "SHOOT").length;

            // 5. Holding LMB on board auto-fires at 6 shots/s (1/6s) and stops on mouseup
            sentPackets.length = 0;
            setNowSec(30.0);
            dispatchWindowMouseDown(0, el.canvas);
            const lmbInitial = sentPackets.filter((p) => p.type === "SHOOT").length;
            setNowSec(30.0 + 1 / 6 - 0.02);
            processHeldInputs(30.0 + 1 / 6 - 0.02);
            const lmbBeforeSixth = sentPackets.filter((p) => p.type === "SHOOT").length;
            setNowSec(30.0 + 1 / 6);
            processHeldInputs(30.0 + 1 / 6);
            const lmbAtSixth = sentPackets.filter((p) => p.type === "SHOOT").length;
            dispatchWindowMouseUp(0);
            setNowSec(32.0);
            processHeldInputs(32.0);
            const lmbAfterUp = sentPackets.filter((p) => p.type === "SHOOT").length;

            return {
              aimAfterMouse,
              aimAfterArrowAndStationaryMouse,
              curAimDir,
              shotsOnShopBtn,
              lmbHeldOnShopBtn,
              rapidLmbShots,
              lmbInitial,
              lmbBeforeSixth,
              lmbAtSixth,
              lmbAfterUp,
            };
            """,
        )
        self.assertEqual(res["aimAfterMouse"], ["UP", "LEFT"])
        self.assertEqual(res["aimAfterArrowAndStationaryMouse"], ["DOWN"])
        self.assertEqual(res["curAimDir"], "DOWN")
        self.assertEqual(res["shotsOnShopBtn"], 0)
        self.assertFalse(res["lmbHeldOnShopBtn"])
        self.assertEqual(res["rapidLmbShots"], 10)
        self.assertEqual(res["lmbInitial"], 1)
        self.assertEqual(res["lmbBeforeSixth"], 1)
        self.assertEqual(res["lmbAtSixth"], 2)
        self.assertEqual(res["lmbAfterUp"], 2)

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
        self.assertAlmostEqual(res["volumes"]["stray_spawn"], 0.38, places=2)
        self.assertIsNotNone(res["wavSources"])
        self.assertIn("stray_spawn.wav", res["wavSources"].get("stray_spawn", ""))
        self.assertEqual(res["afterEventsAndTeammateHit"], ["ally_hit_poi", "enemy_hit_poi", "stray_spawn"])
        self.assertEqual(res["afterLocalHit1"], ["player_hurt"])
        self.assertEqual(res["afterRateLimitedHit"], [])
        self.assertEqual(res["afterLocalHit2"], ["player_hurt"])

    def test_gd_blinking_red_coins_and_dev_console_pulses_formatter(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            const drawnRedCoinCenters = [];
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
                  if (prop === "arc") {
                    return (x, y, r, s, e) => {
                      if (curFill === "#911830") {
                        drawnRedCoinCenters.push({ x: Math.round(x), y: Math.round(y) });
                      }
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
                gd: {
                  pois: [],
                  units: [],
                  pulses: [],
                  red_coins: [
                    [1, 3, 4, 1],  // blinking warning window
                    [2, 5, 6, 0],  // solid (explicit 0)
                    [3, 7, 8],     // solid (omitted 4th elem)
                  ],
                  heal_bubbles: [],
                },
              },
            });

            // Even 100ms phase: Math.floor(10.00 * 10) % 2 === 0 -> all 3 coins visible
            drawnRedCoinCenters.length = 0;
            setNowSec(10.00);
            drawMazeFrame();
            const countOnPhase = drawnRedCoinCenters.length;
            const onCenters = drawnRedCoinCenters.slice();

            // Odd 100ms phase: Math.floor(10.10 * 10) % 2 === 1 -> blinking coin hidden, 2 solid coins remain
            drawnRedCoinCenters.length = 0;
            setNowSec(10.10);
            drawMazeFrame();
            const countOffPhase = drawnRedCoinCenters.length;
            const offCenters = drawnRedCoinCenters.slice();

            // Next even phase: Math.floor(10.20 * 10) % 2 === 0 -> all 3 coins visible again
            drawnRedCoinCenters.length = 0;
            setNowSec(10.20);
            drawMazeFrame();
            const countOnPhase2 = drawnRedCoinCenters.length;

            // Verify Dev Console pulses formatter (new CAP/CD format + legacy fallback), global enemy_next_spawn, and dynamic stray_cap
            const pulsesSpec = DEV_STAT_SPECS.find((s) => s.key === "pulses");
            const spawnSpec = DEV_STAT_SPECS.find((s) => s.key === "poi_timers");
            const enemyUnitsSpec = DEV_STAT_SPECS.find((s) => s.key === "enemy_units");
            const pulsesNewFmt = pulsesSpec.fmt({ pulse_cap: 3, pulse_cd: 0.6, pulse_speed: 3.5, active_pulses: 2 });
            const pulsesHardFmt = pulsesSpec.fmt({ pulse_cap: 3, pulse_cd: 0.5, pulse_speed: 4.0, active_pulses: 3 });
            const pulsesLegacyFmt = pulsesSpec.fmt({ pulse_rate: 2, pulse_speed: 3, active_pulses: 4 });
            const spawnGlobalFmt = spawnSpec.fmt({ enemy_next_spawn: 4.2, ally_next_spawn: 1.8, next_ally_poi_spawn: 9.9 });
            const spawnLegacyFmt = spawnSpec.fmt({ next_enemy_poi_spawn: 3.45, next_ally_poi_spawn: 1.25 });
            const enemyUnitsScaledFmt = enemyUnitsSpec.fmt({ enemy_poi_units: 6, enemy_poi_cap: 12, stray_units: 14, stray_cap: 80 });
            const enemyUnitsFallbackFmt = enemyUnitsSpec.fmt({ enemy_poi_units: 4, enemy_poi_cap: 12, stray_units: 3 });

            return {
              countOnPhase,
              countOffPhase,
              countOnPhase2,
              onCenters,
              offCenters,
              pulsesNewFmt,
              pulsesHardFmt,
              pulsesLegacyFmt,
              spawnGlobalFmt,
              spawnLegacyFmt,
              enemyUnitsScaledFmt,
              enemyUnitsFallbackFmt,
            };
            """,
        )
        self.assertEqual(res["countOnPhase"], 3)
        self.assertEqual(res["countOffPhase"], 2)
        self.assertEqual(res["countOnPhase2"], 3)
        # Blinking coin is at (3,4) (first in list, smallest x), so offCenters must match the last 2 solid coins
        self.assertEqual(res["offCenters"], res["onCenters"][1:])
        self.assertEqual(res["pulsesNewFmt"], "CAP 3 · 0.6s @ 3.5 | ACT 2")
        self.assertEqual(res["pulsesHardFmt"], "CAP 3 · 0.5s @ 4 | ACT 3")
        self.assertEqual(res["pulsesLegacyFmt"], "2/s @ 3 | ACT 4")
        self.assertEqual(res["spawnGlobalFmt"], "E 4.2s | A 1.8s")
        self.assertEqual(res["spawnLegacyFmt"], "E 3.5s | A 1.3s")
        self.assertEqual(res["enemyUnitsScaledFmt"], "POI 6/12 | STR 14/80")
        self.assertEqual(res["enemyUnitsFallbackFmt"], "POI 4/12 | STR 3/50")

    def test_mb2_relay_room_code_decode_normalization_and_legacy_compat(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const tryDecode = (raw) => {
              try {
                return { ok: true, value: decodeRoomCode(raw) };
              } catch (err) {
                return { ok: false, error: err.message };
              }
            };

            const mb2Clean = tryDecode("MB2-K7P9QM");
            const mb2Lookalike = tryDecode("  mb2-i1lo23  ");
            const mb2Short = tryDecode("MB2-K7P9");
            const mb2Long = tryDecode("MB2-K7P9QMA");
            const mb2InvalidU = tryDecode("MB2-K7P9QU");
            const badPrefix = tryDecode("XYZ-123456");

            const mb1 = tryDecode("MB1-fast-cat-ABCDEF123456");
            const mbl = tryDecode("MBL-127.0.0.1:8765-ABCDEF123456");

            // Safe ?relay= override tests
            window.location.search = "?relay=ws://127.0.0.1:8787/";
            const relayLocalOverride = decodeRoomCode("MB2-K7P9QM").wsUrl;

            window.location.search = "?relay=wss://custom-relay.example.com/v1/";
            const relayWssOverride = decodeRoomCode("MB2-K7P9QM").wsUrl;

            window.location.search = "?relay=ws://evil.example.com:8787";
            const relayUnsafeWsRejected = decodeRoomCode("MB2-K7P9QM").wsUrl;

            window.location.search = "?relay=wss://user:pass@relay.example.com";
            const relayCredsRejected = decodeRoomCode("MB2-K7P9QM").wsUrl;

            window.location.search = "";

            return {
              defaultRelayUrl: DEFAULT_RELAY_URL,
              mb2Alphabet: MB2_ALPHABET,
              mb2RoomIdLen: MB2_ROOM_ID_LEN,
              mb2Clean,
              mb2Lookalike,
              mb2Short,
              mb2Long,
              mb2InvalidU,
              badPrefix,
              mb1,
              mbl,
              relayLocalOverride,
              relayWssOverride,
              relayUnsafeWsRejected,
              relayCredsRejected,
            };
            """,
        )
        self.assertEqual(res["defaultRelayUrl"], "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev")
        self.assertEqual(res["mb2Alphabet"], "0123456789ABCDEFGHJKMNPQRSTVWXYZ")
        self.assertEqual(res["mb2RoomIdLen"], 6)

        self.assertTrue(res["mb2Clean"]["ok"])
        self.assertEqual(
            res["mb2Clean"]["value"],
            {
                "kind": "relay",
                "roomCode": "MB2-K7P9QM",
                "roomId": "K7P9QM",
                "wsUrl": "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev/room/K7P9QM",
                "token": "K7P9QM",
            },
        )

        self.assertTrue(res["mb2Lookalike"]["ok"])
        self.assertEqual(res["mb2Lookalike"]["value"]["kind"], "relay")
        self.assertEqual(res["mb2Lookalike"]["value"]["roomCode"], "MB2-111023")
        self.assertEqual(res["mb2Lookalike"]["value"]["roomId"], "111023")
        self.assertEqual(res["mb2Lookalike"]["value"]["token"], "111023")
        self.assertEqual(res["mb2Lookalike"]["value"]["wsUrl"], "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev/room/111023")

        for bad_key in ("mb2Short", "mb2Long", "mb2InvalidU"):
            self.assertFalse(res[bad_key]["ok"], f"{bad_key} should fail decode")
            self.assertIn("Crockford Base32", res[bad_key]["error"])

        self.assertFalse(res["badPrefix"]["ok"])
        self.assertIn("MB2-", res["badPrefix"]["error"])
        self.assertIn("MB1-", res["badPrefix"]["error"])
        self.assertIn("MBL-", res["badPrefix"]["error"])

        self.assertTrue(res["mb1"]["ok"])
        self.assertEqual(res["mb1"]["value"]["kind"], "tunnel")
        self.assertEqual(res["mb1"]["value"]["wsUrl"], "wss://fast-cat.trycloudflare.com")
        self.assertEqual(res["mb1"]["value"]["token"], "ABCDEF123456")

        self.assertTrue(res["mbl"]["ok"])
        self.assertEqual(res["mbl"]["value"]["kind"], "local")
        self.assertEqual(res["mbl"]["value"]["wsUrl"], "ws://127.0.0.1:8765")
        self.assertEqual(res["mbl"]["value"]["token"], "ABCDEF123456")

        self.assertEqual(res["relayLocalOverride"], "ws://127.0.0.1:8787/room/K7P9QM")
        self.assertEqual(res["relayWssOverride"], "wss://custom-relay.example.com/v1/room/K7P9QM")
        self.assertEqual(res["relayUnsafeWsRejected"], "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev/room/K7P9QM")
        self.assertEqual(res["relayCredsRejected"], "wss://maze-battle-relay.idkhowmanymailsivemade.workers.dev/room/K7P9QM")

    def test_v1_4_0_typography_settings_persistence_conflicts_and_lobby_takeover(self) -> None:
        # Exact typography spec CSS tokens
        for token in (
            '--font-ui: "Silkscreen", "Consolas", "Courier New", monospace;',
            '--font-head: "Silkscreen", "Consolas", "Courier New", monospace;',
            '--font-hero: "Press Start 2P", "Silkscreen", monospace;',
            "--text-hero: 34px;",
            "--text-panel: 19px;",
            "--text-body: 20px;",
            "--text-hud: 12px;",
            "--weight-body: 400;",
            "--weight-head: 700;",
            "--letter-spacing: 0.0px;",
            "--line-height: 1.55;",
        ):
            self.assertIn(token, self.html)

        # Strictly NO removed clutter strings
        for forbidden in ("REAL-TIME WEB AUDIO SYNTH", "AFFECTS ARENA VIEWPORT", "DEV CONSOLE"):
            self.assertNotIn(forbidden, self.html)

        res = _run_node_eval(
            self.html,
            """
            // 1. Canonical defaults & sanitization + localStorage persistence under maze_battle_settings_v1
            const defs = defaultUserSettings();
            const sanitized = sanitizeUserSettings({
              master_volume: 150,
              sfx_volume: -10,
              muted: false,
              default_zoom: 9.9,
              scroll_step_pct: 99,
              max_zoom: 10.0,
              smooth_follow: false,
              font_scale: 999,
              aim_mode: "arrows_only",
              camera_mode: "full_maze",
              keybinds: { move_up: "KeyI", shoot: "bad key!!" },
            });
            applyUserSettings(sanitized, true);
            const storedRaw = localStorage.getItem("maze_battle_settings_v1");
            const reloaded = loadUserSettings();
            const fontScaleApplied = document.documentElement.style.getPropertyValue("--font-scale");

            // 2. Effective volume math & SoundBank scaling
            const eff80x50 = computeEffectiveOutputPct({ master_volume: 80, sfx_volume: 50, muted: false });
            const effMuted = computeEffectiveOutputPct({ master_volume: 80, sfx_volume: 50, muted: true });
            applyUserSettings({ ...defaultUserSettings(), master_volume: 60, sfx_volume: 50, muted: false, font_scale: 115 }, false);
            const sfxEff = sfx.effectiveVolume();
            const fontScale115 = document.documentElement.style.getPropertyValue("--font-scale");

            // 3. Keybind conflict detection + strictly 8 actions (no dev console)
            const keybindActions = KEYBIND_SPECS.map((s) => s.action);
            const conflictInfo = detectKeybindConflicts({
              ...defaultUserSettings().keybinds,
              move_up: "KeyF",
              camera_mode: "KeyF",
            });
            const conflictList = Array.from(conflictInfo.conflicts).sort();

            // 4. Settings modal Audio/Controls/Camera tabs + in-place slider input (no DOM rebuild) + ESC closes without leaving
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB2-K7P9QM" });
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
                remaining_sec: 120,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, score: 1, escaped: false, escape_ms: null }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 99,
                events: [],
              },
            });
            openSettingsModal("audio");
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };
            const audioTexts = collectTexts(el.settingsBody).join(" | ");
            // Dragging audio slider must update readout & meter in place without replacing slider node
            const masterSliderBefore = document.getElementById("set-master-vol");
            masterSliderBefore.value = "40";
            for (const fn of (masterSliderBefore.listeners.input || [])) fn({});
            const masterSliderKeptSameNode = document.getElementById("set-master-vol") === masterSliderBefore;
            const audioEffAfterDrag = document.getElementById("audio-eff-readout").textContent;

            setSettingsTab("controls");
            const controlsTexts = collectTexts(el.settingsBody).join(" | ");
            setSettingsTab("camera");
            const cameraTexts = collectTexts(el.settingsBody).join(" | ");
            // Dragging camera max-zoom slider must clamp default-zoom in place without replacing slider node
            const dzSliderBefore = document.getElementById("set-default-zoom");
            const mzSliderBefore = document.getElementById("set-max-zoom");
            dzSliderBefore.value = "2.9";
            for (const fn of (dzSliderBefore.listeners.input || [])) fn({});
            mzSliderBefore.value = "2.5";
            for (const fn of (mzSliderBefore.listeners.input || [])) fn({});
            const cameraSlidersKeptSameNodes =
              document.getElementById("set-default-zoom") === dzSliderBefore &&
              document.getElementById("set-max-zoom") === mzSliderBefore;
            const dzClampedReadout = document.getElementById("set-default-zoom-read").textContent;

            // Press ESC while settings modal is open in GAME -> closes modal, stays in GAME, escConfirmUntil stays 0
            dispatchWindowKey("Escape", "Escape", false);
            const modalClosedByEsc = !state.settingsModalOpen;
            const stayedInGame = state.screen === "GAME";
            const escConfirmAfterModalEsc = state.escConfirmUntil;

            // 5. Lobby Tiles Coloring takeover_tiles toggle sends UPDATE_SETTINGS + START_GAME button
            sentPackets.length = 0;
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-K7P9QM",
              tunnel_active: true,
              players: [
                { player_id: "p1", username: "Simon", slot: 0, is_host: true },
                { player_id: "p2", username: "Guest", slot: 1, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_TILES, takeover_tiles: false },
              dev_mode: false,
            });
            const rosterHeader = el.lobbyRosterTitle.textContent;
            const rosterTexts = collectTexts(el.lobbyRoster).join(" | ");
            const onBtn = document.getElementById("btn-takeover-tiles-on");
            onBtn.click();
            const updatePkt = sentPackets.find((p) => p.type === "UPDATE_SETTINGS");
            el.btnStartMatch.click();
            const startPkt = sentPackets.find((p) => p.type === "START_GAME");

            // 6. Ground Defense NEUTRAL FLAGS presets & live scaling with Maze Size
            const flagCounts35 = [GD_NEUTRAL_LOW, GD_NEUTRAL_NORMAL, GD_NEUTRAL_HIGH].map((p) => gdNeutralFlagCount(35, p));
            const flagCounts50 = [GD_NEUTRAL_LOW, GD_NEUTRAL_NORMAL, GD_NEUTRAL_HIGH].map((p) => gdNeutralFlagCount(50, p));
            const flagCounts100 = [GD_NEUTRAL_LOW, GD_NEUTRAL_NORMAL, GD_NEUTRAL_HIGH].map((p) => gdNeutralFlagCount(100, p));
            sentPackets.length = 0;
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-K7P9QM",
              tunnel_active: true,
              players: [{ player_id: "p1", username: "Simon", slot: 0, is_host: true }],
              settings: { ...defaultSettings(), gamemode: MODE_GROUND, grid_size: 50, gd_neutral_preset: GD_NEUTRAL_NORMAL },
              dev_mode: false,
            });
            const gdSettingsTexts50 = collectTexts(el.lobbySettings).join(" | ");
            document.getElementById("btn-gd-neutral-high").click();
            const gdNeutralUpdate = sentPackets.find((p) => p.type === "UPDATE_SETTINGS");

            return {
              defs,
              sanitized,
              storedPresent: Boolean(storedRaw),
              reloaded,
              fontScaleApplied,
              eff80x50,
              effMuted,
              sfxEff,
              fontScale115,
              keybindActions,
              conflictList,
              audioTexts,
              masterSliderKeptSameNode,
              audioEffAfterDrag,
              controlsTexts,
              cameraTexts,
              cameraSlidersKeptSameNodes,
              dzClampedReadout,
              modalClosedByEsc,
              stayedInGame,
              escConfirmAfterModalEsc,
              rosterHeader,
              rosterTexts,
              takeoverSent: updatePkt ? updatePkt.settings.takeover_tiles : null,
              startSent: Boolean(startPkt),
              defaultTakeover: defaultSettings().takeover_tiles,
              flagCounts35,
              flagCounts50,
              flagCounts100,
              gdSettingsTexts50,
              gdNeutralPresetSent: gdNeutralUpdate ? gdNeutralUpdate.settings.gd_neutral_preset : null,
              gdNeutralPoisSent: gdNeutralUpdate ? gdNeutralUpdate.settings.gd_neutral_pois : null,
            };
            """,
        )
        self.assertEqual(res["defs"]["master_volume"], 100)
        self.assertEqual(res["defs"]["sfx_volume"], 100)
        self.assertAlmostEqual(res["defs"]["default_zoom"], 1.0, places=2)
        self.assertEqual(res["sanitized"]["master_volume"], 100)
        self.assertEqual(res["sanitized"]["sfx_volume"], 0)
        self.assertEqual(res["sanitized"]["default_zoom"], 3.0)
        self.assertEqual(res["sanitized"]["scroll_step_pct"], 35)
        self.assertEqual(res["sanitized"]["max_zoom"], 5.0)
        self.assertEqual(res["sanitized"]["font_scale"], 100)
        self.assertEqual(res["sanitized"]["keybinds"]["move_up"], "KeyI")
        self.assertEqual(res["sanitized"]["keybinds"]["shoot"], "Space")
        self.assertTrue(res["storedPresent"])
        self.assertEqual(res["reloaded"]["keybinds"]["move_up"], "KeyI")
        self.assertEqual(res["fontScaleApplied"], "1")
        self.assertEqual(res["eff80x50"], 40)
        self.assertEqual(res["effMuted"], 0)
        self.assertAlmostEqual(res["sfxEff"], 0.30, places=3)
        self.assertEqual(res["fontScale115"], "1.15")
        self.assertEqual(
            res["keybindActions"],
            ["move_up", "move_down", "move_left", "move_right", "shoot", "medkit", "reinforcement", "camera_mode"],
        )
        self.assertEqual(res["conflictList"], ["camera_mode", "move_up"])
        self.assertIn("[ TEST SFX ]", res["audioTexts"])
        self.assertIn("EFFECTIVE OUTPUT: 30%", res["audioTexts"])
        self.assertTrue(res["masterSliderKeptSameNode"])
        self.assertEqual(res["audioEffAfterDrag"], "EFFECTIVE OUTPUT: 20%")
        self.assertIn("CAMERA MODE", res["controlsTexts"])
        self.assertIn("[ F ]", res["controlsTexts"])
        self.assertIn("[ SPACE / LMB ]", res["controlsTexts"])
        self.assertIn("SCROLL WHEEL ZOOM STEP", res["cameraTexts"])
        self.assertIn("25%", res["cameraTexts"])
        self.assertIn("4.0×", res["cameraTexts"])
        self.assertTrue(res["cameraSlidersKeptSameNodes"])
        self.assertEqual(res["dzClampedReadout"], "2.5×")
        self.assertTrue(res["modalClosedByEsc"])
        self.assertTrue(res["stayedInGame"])
        self.assertEqual(res["escConfirmAfterModalEsc"], 0)
        self.assertEqual(res["rosterHeader"], "PLAYERS (2/6)")
        self.assertIn("HOST · READY", res["rosterTexts"])
        self.assertIn("GUEST", res["rosterTexts"])
        self.assertIs(res["defaultTakeover"], False)
        self.assertIs(res["takeoverSent"], True)
        self.assertTrue(res["startSent"])
        self.assertEqual(res["flagCounts35"], [4, 6, 8])
        self.assertEqual(res["flagCounts50"], [6, 9, 12])
        self.assertEqual(res["flagCounts100"], [13, 20, 27])
        self.assertIn("NEUTRAL FLAGS:", res["gdSettingsTexts50"])
        self.assertIn("LOW (6)", res["gdSettingsTexts50"])
        self.assertIn("NORMAL (9)", res["gdSettingsTexts50"])
        self.assertIn("HIGH (12)", res["gdSettingsTexts50"])
        self.assertEqual(res["gdNeutralPresetSent"], "HIGH")
        self.assertEqual(res["gdNeutralPoisSent"], 12)
        self.assertRegex(self.html, r"\.settings-rows\s*\{[^}]*overflow-y:\s*auto;")
        self.assertRegex(self.html, r"\.settings-rows\s*\{[^}]*gap:\s*22px;")

    def test_v1_4_0_camera_zoom_true_center_aim_inversion_and_minimap(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 16 }, () => Array(16).fill(0));
            const minimapStrokes = [];
            const origGetCtx = el.canvas.getContext.bind(el.canvas);
            el.canvas.getContext = () => {
              const ctx = origGetCtx();
              let curStroke = "";
              return new Proxy(ctx, {
                set(target, prop, val) {
                  if (prop === "strokeStyle") curStroke = val;
                  target[prop] = val;
                  return true;
                },
                get(target, prop) {
                  if (prop === "strokeRect") {
                    return (x, y, w, h) => {
                      if (curStroke === "#facc15") minimapStrokes.push({ x, y, w, h });
                    };
                  }
                  return target[prop];
                },
              });
            };

            applyUserSettings(defaultUserSettings(), true);
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 16,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [[1, 1]], enemy_tiles: [[10, 10]] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 0, y: 0, hp: 100, lives: 2, knocked_out: false, aim_dir: "RIGHT" }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // 1. Default lock_player mode starts at canonical 1.0x; zooming in expands to full arena viewport & shows bottom-right minimap (> 1.4x)
            el.gameArena.getBoundingClientRect = () => ({ width: 960, height: 640, top: 0, left: 0 });
            drawMazeFrame();
            const initMode = state.cameraMode;
            const initZoom = getEffectiveCameraZoom();
            const initMinimapAt1x = isMinimapActive();
            const arenaZoomedAt1x = el.gameArena.classList.contains("is-zoomed");
            // Two additive +25% wheel notches: 1.0 -> 1.25 -> 1.50 (> 1.4x)
            dispatchWindowWheel(-100);
            const zoomAfter1Notch = getEffectiveCameraZoom();
            dispatchWindowWheel(-100);
            const zoomAfter2Notches = getEffectiveCameraZoom();
            minimapStrokes.length = 0;
            state.cameraX = null;
            state.cameraY = null;
            drawMazeFrame();
            const arenaZoomedAt15x = el.gameArena.classList.contains("is-zoomed");
            const zoomedCanvasW = el.canvas.width;
            const zoomedCanvasH = el.canvas.height;
            const initMinimapActive = isMinimapActive();
            const initMinimapDrawn = minimapStrokes.length > 0;
            const minimapRect = state.lastMinimapRect;
            const br = state.lastBoardRect;
            const cell = br.boardPx / br.n;
            const cornerWorldX = br.bx + 0.5 * cell;
            const cornerWorldY = br.by + 0.5 * cell;
            const camTrueCenterCornerErr = Math.hypot(state.cameraX - cornerWorldX, state.cameraY - cornerWorldY);

            // 2. Smooth follow lerp (12.0) vs instant snap
            state.gamePlayers[0].x = 8;
            state.gamePlayers[0].y = 8;
            state.localOwnedPos = [8, 8];
            setNowSec(10.08);
            drawMazeFrame();
            const midCamX = state.cameraX;
            const target8X = br.bx + 8.5 * cell;
            const smoothInterpolated = midCamX > cornerWorldX && midCamX < target8X;

            // 3. Zoomed screen-to-world mouse aim inversion at 2.5x while player is at (1, 1)
            applyUserSettings({ ...defaultUserSettings(), smooth_follow: false, default_zoom: 2.5, max_zoom: 4.0 }, true);
            state.gamePlayers[0].x = 1;
            state.gamePlayers[0].y = 1;
            state.localOwnedPos = [1, 1];
            setNowSec(11.0);
            drawMazeFrame();
            const cam = state.lastCameraTransform;
            // Player is at screen center (cam.viewCx, cam.viewCy) because of True Center!
            sentPackets.length = 0;
            dispatchWindowMouseMove(cam.viewCx + 40, cam.viewCy); // RIGHT
            dispatchWindowMouseMove(cam.viewCx, cam.viewCy - 40); // UP
            dispatchWindowMouseMove(cam.viewCx - 40, cam.viewCy); // LEFT
            dispatchWindowMouseMove(cam.viewCx, cam.viewCy + 40); // DOWN
            const zoomedAimDirs = sentPackets.filter((p) => p.type === "AIM").map((p) => p.direction);

            // 4. ARROWS ONLY aim mode ignores BOTH mousemove AND LMB mousedown shoot!
            applyUserSettings({ ...userSettings, aim_mode: "arrows_only" }, false);
            sentPackets.length = 0;
            setNowSec(12.0);
            dispatchWindowMouseMove(cam.viewCx + 80, cam.viewCy);
            dispatchWindowMouseDown(0, el.canvas);
            const arrowsOnlyMouseAims = sentPackets.filter((p) => p.type === "AIM").length;
            const arrowsOnlyLmbShots = sentPackets.filter((p) => p.type === "SHOOT").length;
            const arrowsOnlyLmbHeld = state.lmbHeld;

            // 5. Keybind F toggles Full Maze (1.0x, minimap OFF, wheel stays fixed at 1.0x) <-> Lock on Player (restores zoom)
            dispatchWindowKey("KeyF", "f", false);
            const modeAfterF1 = state.cameraMode;
            const zoomAfterF1 = getEffectiveCameraZoom();
            dispatchWindowWheel(-100);
            const zoomWheelInFullMaze = getEffectiveCameraZoom();
            minimapStrokes.length = 0;
            drawMazeFrame();
            const minimapAt1x = minimapStrokes.length > 0;

            dispatchWindowKey("KeyF", "f", false);
            const modeAfterF2 = state.cameraMode;
            const zoomAfterF2 = getEffectiveCameraZoom();

            // 6. Minimap threshold exact check (1.40 -> OFF, 1.45 -> ON) & wheel zoom clamps to max_zoom
            state.cameraZoom = 1.4;
            const minimapAt140 = isMinimapActive();
            state.cameraZoom = 1.45;
            const minimapAt145 = isMinimapActive();

            for (let i = 0; i < 20; i++) dispatchWindowWheel(-100);
            const clampedMaxZoom = getEffectiveCameraZoom();
            for (let i = 0; i < 20; i++) dispatchWindowWheel(100);
            const clampedMinZoom = getEffectiveCameraZoom();

            // 7. Quick-zoom + / - / 0 keys (additive +0.25 / -0.25; 0 resets to 1.0)
            dispatchWindowKey("Equal", "=", false);
            const zoomAfterPlus = getEffectiveCameraZoom();
            dispatchWindowKey("Digit0", "0", false);
            const zoomAfterZero = getEffectiveCameraZoom();

            return {
              initMode,
              initZoom,
              initMinimapAt1x,
              arenaZoomedAt1x,
              zoomAfter1Notch,
              zoomAfter2Notches,
              arenaZoomedAt15x,
              zoomedCanvasW,
              zoomedCanvasH,
              minimapRect,
              initMinimapActive,
              initMinimapDrawn,
              camTrueCenterCornerErr,
              smoothInterpolated,
              zoomedAimDirs,
              arrowsOnlyMouseAims,
              arrowsOnlyLmbShots,
              arrowsOnlyLmbHeld,
              modeAfterF1,
              zoomAfterF1,
              zoomWheelInFullMaze,
              minimapAt1x,
              modeAfterF2,
              zoomAfterF2,
              minimapAt140,
              minimapAt145,
              clampedMaxZoom,
              clampedMinZoom,
              zoomAfterPlus,
              zoomAfterZero,
              followLerp: CAMERA_FOLLOW_LERP,
            };
            """,
        )
        self.assertEqual(res["initMode"], "lock_player")
        self.assertAlmostEqual(res["initZoom"], 1.0, places=2)
        self.assertFalse(res["initMinimapAt1x"])
        self.assertFalse(res["arenaZoomedAt1x"])
        self.assertAlmostEqual(res["zoomAfter1Notch"], 1.25, places=2)
        self.assertAlmostEqual(res["zoomAfter2Notches"], 1.50, places=2)
        self.assertTrue(res["arenaZoomedAt15x"])
        self.assertEqual(res["zoomedCanvasW"], 960)
        self.assertEqual(res["zoomedCanvasH"], 640)
        self.assertTrue(res["initMinimapActive"])
        self.assertTrue(res["initMinimapDrawn"])
        self.assertIsNotNone(res["minimapRect"])
        self.assertGreater(res["minimapRect"]["x"], 960 / 2)
        self.assertGreater(res["minimapRect"]["y"], 640 / 2)
        # Verify Dual Shop UI is placed inside #gd-left-hud (bottom-left beside HP bar), NOT inside #game-right-col
        left_hud_start = self.html.index('id="gd-left-hud"')
        board_stage_start = self.html.index('id="board-stage"')
        right_col_start = self.html.index('id="game-right-col"')
        shop_pos = self.html.index('id="gd-shop-row"')
        self.assertGreater(shop_pos, left_hud_start)
        self.assertLess(shop_pos, board_stage_start)
        self.assertLess(shop_pos, right_col_start)
        self.assertLess(res["camTrueCenterCornerErr"], 1.5)
        self.assertTrue(res["smoothInterpolated"])
        self.assertEqual(res["zoomedAimDirs"], ["UP", "LEFT", "DOWN"])
        self.assertEqual(res["arrowsOnlyMouseAims"], 0)
        self.assertEqual(res["arrowsOnlyLmbShots"], 0)
        self.assertFalse(res["arrowsOnlyLmbHeld"])
        self.assertEqual(res["modeAfterF1"], "full_maze")
        self.assertAlmostEqual(res["zoomAfterF1"], 1.0, places=2)
        self.assertAlmostEqual(res["zoomWheelInFullMaze"], 1.0, places=2)
        self.assertFalse(res["minimapAt1x"])
        self.assertEqual(res["modeAfterF2"], "lock_player")
        self.assertAlmostEqual(res["zoomAfterF2"], 2.5, places=2)
        self.assertFalse(res["minimapAt140"])
        self.assertTrue(res["minimapAt145"])
        self.assertAlmostEqual(res["clampedMaxZoom"], 4.0, places=2)
        self.assertAlmostEqual(res["clampedMinZoom"], 1.0, places=2)
        self.assertAlmostEqual(res["zoomAfterPlus"], 1.25, places=2)
        self.assertAlmostEqual(res["zoomAfterZero"], 1.0, places=2)
        self.assertAlmostEqual(res["followLerp"], 12.0, places=2)

    def test_v1_4_0_gd_hazard_stripes_enemy_tile_grow_and_assassin_star(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 14 }, () => Array(14).fill(0));
            const played = [];
            sfx.play = (cue) => played.push(cue);

            const drawOps = [];
            const origGetCtx = el.canvas.getContext.bind(el.canvas);
            el.canvas.getContext = () => {
              const ctx = origGetCtx();
              let curFill = "";
              let curStroke = "";
              let curAlpha = 1;
              let curLineW = 1;
              let polyPts = [];
              let vignetteGradients = 0;
              return new Proxy(ctx, {
                set(target, prop, val) {
                  if (prop === "fillStyle") curFill = val;
                  if (prop === "strokeStyle") curStroke = val;
                  if (prop === "globalAlpha") curAlpha = val;
                  if (prop === "lineWidth") curLineW = val;
                  target[prop] = val;
                  return true;
                },
                get(target, prop) {
                  if (prop === "createLinearGradient") {
                    return (...args) => {
                      vignetteGradients += 1;
                      drawOps.push({ kind: "vignette_grad" });
                      return target.createLinearGradient(...args);
                    };
                  }
                  if (prop === "beginPath") return () => { polyPts = []; };
                  if (prop === "moveTo") return (x, y) => { polyPts.push([x, y]); };
                  if (prop === "lineTo") return (x, y) => { polyPts.push([x, y]); };
                  if (prop === "fill") {
                    return () => {
                      if (curFill === GD_ASSASSIN_FILL && polyPts.length === 8) {
                        drawOps.push({ kind: "assassin_fill", fill: curFill, stroke: curStroke, pts: polyPts.length });
                      }
                    };
                  }
                  if (prop === "stroke") {
                    return () => {
                      if (curStroke === GD_ASSASSIN_OUTLINE && polyPts.length === 8) {
                        drawOps.push({ kind: "assassin_stroke", fill: curFill, stroke: curStroke, pts: polyPts.length, lineWidth: curLineW });
                      }
                    };
                  }
                  if (prop === "fillRect") {
                    return (x, y, w, h) => {
                      if (curFill === GD_ENEMY_GREEN_BASE) {
                        drawOps.push({ kind: "enemy_tile", w, h });
                      } else if (
                        (curFill === "#22c55e" || curFill === "#38bdf8" || curFill === "#94a3b8") &&
                        Math.abs(curAlpha - 0.32) < 0.01 &&
                        w === 11
                      ) {
                        drawOps.push({ kind: "hazard_stripe", fill: curFill, w, alpha: curAlpha });
                      }
                    };
                  }
                  if (prop === "strokeRect") {
                    return (x, y, w, h) => {
                      // Record any large strokeRect around POI zone (larger than small HP bar)
                      if (w > 40 && h > 40 && (curStroke === "#22c55e" || curStroke === "#38bdf8" || curStroke === "#94a3b8" || curStroke === GD_ENEMY_OUTLINE)) {
                        drawOps.push({ kind: "poi_square_border", stroke: curStroke, w, h });
                      }
                    };
                  }
                  if (prop === "drawImage") {
                    return (img) => {
                      if (img === state.wallCacheCanvas) drawOps.push({ kind: "walls" });
                    };
                  }
                  return target[prop];
                },
              });
            };

            const pois = [
              { id: 0, x: 2, y: 2, radius: 1, span: 3, owner: "ALLY", hp: 100 },
              { id: 1, x: 7, y: 7, radius: 2, span: 5, owner: "NEUTRAL", capture_progress: 50, capturing_team: "ALLY" },
              { id: 2, x: 11, y: 11, radius: 1, span: 3, owner: "ENEMY", hp: 100 },
            ];

            applyUserSettings({ ...defaultUserSettings(), camera_mode: "full_maze" }, true);
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM" });
            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 14,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois, ally_tiles: [[2, 2]], enemy_tiles: [[11, 11]] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois, units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // Initial GAME_START enemy tiles must NOT animate in gdTileGrow
            const growAfterInit = state.gdTileGrow.size;

            // ASSASSIN_SPAWNED for another player ("p2") or missing target_player_id must stay silent!
            played.length = 0;
            setNowSec(10.8);
            applyStateUpdate({
              events: [
                { kind: "ASSASSIN_SPAWNED", unit_id: 900, x: 10, y: 11, target_player_id: "p2" },
                { kind: "ASSASSIN_SPAWNED", unit_id: 899, x: 10, y: 11 },
              ],
            }, false);
            const assassinSfxForOther = played.includes("assassin_spawn");

            // Delta adds enemy tile (10,11) + ally tile (3,2) + Enemy Assassin u[8] === 1 + ASSASSIN_SPAWNED targeting local player "p1"
            played.length = 0;
            setNowSec(11.0);
            applyStateUpdate({
              events: [{ kind: "ASSASSIN_SPAWNED", unit_id: 901, x: 10, y: 11, target_player_id: "p1" }],
              gd: {
                ally_added: [[3, 2]],
                enemy_added: [[10, 11]],
                units: [[901, 1, 1, 10, 11, 10, 11, 2.5, 1]],
              },
            }, false);
            const assassinSfxPlayed = played.includes("assassin_spawn");
            const growHasEnemy = state.gdTileGrow.has("10,11");
            const growHasAlly = state.gdTileGrow.has("3,2");

            // At t=11.05 (50ms into 400ms grow): tile (10,11) should be smaller than full cell width!
            drawOps.length = 0;
            setNowSec(11.05);
            drawMazeFrame();
            const br = state.lastBoardRect;
            const fullCellW = br.boardPx / br.n;
            const enemyTileWidthsMid = drawOps.filter((o) => o.kind === "enemy_tile").map((o) => o.w);
            const minEnemyWidthMid = Math.min(...enemyTileWidthsMid);
            const firstStripeIdx = drawOps.findIndex((o) => o.kind === "hazard_stripe");
            const wallsIdx = drawOps.findIndex((o) => o.kind === "walls");
            const stripeColors = Array.from(new Set(drawOps.filter((o) => o.kind === "hazard_stripe").map((o) => o.fill))).sort();
            const poiSquareBorders = drawOps.filter((o) => o.kind === "poi_square_border").length;
            const assassinFills = drawOps.filter((o) => o.kind === "assassin_fill");
            const assassinStrokes = drawOps.filter((o) => o.kind === "assassin_stroke");

            // At t=11.45 (> 400ms): gdTileGrow cleaned up & tile full size
            setNowSec(11.45);
            drawMazeFrame();
            const growAfterComplete = state.gdTileGrow.size;

            // Verify Ally dirty-queue guard: tile added then removed between frames must NOT be painted blue on flush
            const allyCacheOps = [];
            const origAllyCtx = state.gdAllyCacheCanvas.getContext.bind(state.gdAllyCacheCanvas);
            state.gdAllyCacheCanvas.getContext = () => {
              const ctx = origAllyCtx();
              let fill = "";
              return new Proxy(ctx, {
                set(target, prop, val) {
                  if (prop === "fillStyle") fill = val;
                  target[prop] = val;
                  return true;
                },
                get(target, prop) {
                  if (prop === "fillRect") {
                    return (x, y, w, h) => allyCacheOps.push({ fill, x, y });
                  }
                  return target[prop];
                },
              });
            };
            applyStateUpdate({ events: [], gd: { ally_added: [[4, 4]] } }, false);
            applyStateUpdate({ events: [], gd: { ally_removed: [[4, 4]] } }, false);
            drawMazeFrame();
            const phantomBluePaints = allyCacheOps.filter((o) => o.fill === GD_ALLY_TILE_COLOR).length;

            return {
              growAfterInit,
              assassinSfxForOther,
              assassinSfxPlayed,
              assassinInnerSharpness: GD_ASSASSIN_INNER_SHARPNESS,
              assassinStrokeLineW: assassinStrokes.length ? assassinStrokes[0].lineWidth : 0,
              vignetteGradCount: drawOps.filter((o) => o.kind === "vignette_grad").length,
              growHasEnemy,
              growHasAlly,
              fullCellW,
              minEnemyWidthMid,
              stripesBeforeWalls: firstStripeIdx >= 0 && wallsIdx > firstStripeIdx,
              stripeColors,
              poiSquareBorders,
              assassinFillCount: assassinFills.length,
              assassinStrokeCount: assassinStrokes.length,
              assassinPts: assassinFills.length ? assassinFills[0].pts : 0,
              growAfterComplete,
              phantomBluePaints,
              assassinHasVol: "assassin_spawn" in sfx.volumes,
            };
            """,
        )
        self.assertEqual(res["growAfterInit"], 0)
        self.assertFalse(res["assassinSfxForOther"])
        self.assertTrue(res["assassinSfxPlayed"])
        self.assertAlmostEqual(res["assassinInnerSharpness"], 0.36, places=2)
        self.assertEqual(res["assassinStrokeLineW"], 1)
        self.assertEqual(res["vignetteGradCount"], 0)
        self.assertTrue(res["assassinHasVol"])
        self.assertTrue(res["growHasEnemy"])
        self.assertFalse(res["growHasAlly"])
        self.assertLess(res["minEnemyWidthMid"], res["fullCellW"] * 0.75)
        self.assertGreater(res["minEnemyWidthMid"], res["fullCellW"] * 0.09)
        self.assertTrue(res["stripesBeforeWalls"])
        self.assertEqual(res["stripeColors"], ["#22c55e", "#38bdf8", "#94a3b8"])
        self.assertEqual(res["poiSquareBorders"], 0)
        self.assertGreaterEqual(res["assassinFillCount"], 1)
        self.assertGreaterEqual(res["assassinStrokeCount"], 1)
        self.assertEqual(res["assassinPts"], 8)
        self.assertEqual(res["growAfterComplete"], 0)
        self.assertEqual(res["phantomBluePaints"], 0)
        self.assertIn("ctx.imageSmoothingEnabled = false;", self.html)

    def test_v1_4_3_send_move_never_dropped_and_compact_pulse_path_cache(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            // 1. Construct a corner wall scenario: player at (2, 2) has a DOWN wall at (2,2),
            //    open corridor right to (5, 2), and an open turn DOWN from (5, 2) -> (5, 3).
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            walls[2][2] = WALL_DOWN; // Turning DOWN at server tile (2,2) looks blocked locally!
            const drawnPulseRects = [];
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
                      if (typeof curFill === "string" && curFill.startsWith("rgb(") && curFill !== GD_ENEMY_GREEN_BASE && curFill !== rgbStr(FLOOR_RGB)) {
                        drawnPulseRects.push({ fill: curFill, x, y, w, h });
                      }
                    };
                  }
                  return target[prop];
                },
              });
            };

            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM" });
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
              gd_init: {
                difficulty: "MEDIUM",
                pois: [],
                ally_tiles: [],
                enemy_tiles: [[2, 5], [3, 5], [4, 5], [5, 5], [6, 5]],
              },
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

            // Fill unackedSteps to 3 entries under lag, then press DOWN at the corner AND another RIGHT
            sentPackets.length = 0;
            sendMove("RIGHT", 10.01);
            sendMove("RIGHT", 10.02);
            sendMove("RIGHT", 10.03);
            const predLenFull = state.unackedSteps.length;
            sendMove("DOWN", 10.04);  // Corner turn while unackedSteps has 3 entries AND server tile (2,2) has WALL_DOWN
            sendMove("RIGHT", 10.05); // Another step while unackedSteps is populated
            const sentMoves = sentPackets.filter((p) => p.type === "MOVE_POS").map((p) => [p.x, p.y]);

            // 2. Pulse flatPath cache: full 3-element pulse caches path; compact 2-element pulse resolves cached path & renders!
            const flatPath = [2, 5, 3, 5, 4, 5, 5, 5, 6, 5];
            setNowSec(11.0);
            applyStateUpdate({
              events: [],
              gd: { pulses: [[42, 0.25, flatPath]] },
            }, false);
            const cachedAfterFull = state.gdPulsePaths.has(42);

            // Next tick sends compact 2-element [42, 0.6] + unknown 2-element [99, 0.5] (must be skipped safely)
            setNowSec(11.1);
            applyStateUpdate({
              events: [],
              gd: { pulses: [[42, 0.6], [99, 0.5]] },
            }, false);
            const resolvedCount = state.gdPulses.length;
            const resolvedPid = resolvedCount ? state.gdPulses[0][0] : null;
            const resolvedProg = resolvedCount ? state.gdPulses[0][1] : null;
            const resolvedFlatLen = resolvedCount && Array.isArray(state.gdPulses[0][2]) ? state.gdPulses[0][2].length : 0;
            const fadingCountWhileCompactActive = state.gdFadingPulses.length;

            drawnPulseRects.length = 0;
            drawMazeFrame();
            const renderedCompactPulseCount = drawnPulseRects.length;

            // Once pulse 42 ends & fades out, gdPulsePaths prunes 42 on subsequent update
            setNowSec(11.2);
            applyStateUpdate({ events: [], gd: { pulses: [] } }, false);
            const keptWhileFading = state.gdPulsePaths.has(42);
            setNowSec(15.0);
            applyStateUpdate({ events: [], gd: { pulses: [] } }, false);
            const prunedAfterFade = !state.gdPulsePaths.has(42);

            // GAME_OVER clears gdPulsePaths
            state.gdPulsePaths.set(77, flatPath);
            handleGameOver({ type: "GAME_OVER", gamemode: MODE_GROUND, reason: "ALLY_VICTORY", winner: "ALLY", duration_sec: 30, leaderboard: [] });
            const clearedOnGameOver = state.gdPulsePaths.size === 0;

            return {
              predLenFull,
              sentMoves,
              cachedAfterFull,
              resolvedCount,
              resolvedPid,
              resolvedProg,
              resolvedFlatLen,
              fadingCountWhileCompactActive,
              renderedCompactPulseCount,
              keptWhileFading,
              prunedAfterFade,
              clearedOnGameOver,
              cameraFollowLerp: CAMERA_FOLLOW_LERP,
            };
            """,
        )
        self.assertEqual(res["predLenFull"], 3)
        self.assertEqual(res["sentMoves"], [[3, 2], [4, 2], [5, 2], [5, 3], [6, 3]])
        self.assertTrue(res["cachedAfterFull"])
        self.assertEqual(res["resolvedCount"], 1)
        self.assertEqual(res["resolvedPid"], 42)
        self.assertAlmostEqual(res["resolvedProg"], 0.6, places=2)
        self.assertEqual(res["resolvedFlatLen"], 10)
        self.assertEqual(res["fadingCountWhileCompactActive"], 0)
        self.assertGreaterEqual(res["renderedCompactPulseCount"], 2)
        self.assertTrue(res["keptWhileFading"])
        self.assertTrue(res["prunedAfterFade"])
        self.assertTrue(res["clearedOnGameOver"])
        self.assertAlmostEqual(res["cameraFollowLerp"], 12.0, places=2)

    def test_v1_4_4_webrtc_signaling_p2p_routing_and_silent_ws_fallback(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const createdPcs = [];
            const dcSent = [];

            class FakeRTCPeerConnection {
              constructor(cfg) {
                this.cfg = cfg;
                this.localDesc = null;
                this.remoteDesc = null;
                this.addedCandidates = [];
                this.closed = false;
                this.connectionState = "new";
                this.channels = [];
                createdPcs.push(this);
              }
              createDataChannel(label, opts) {
                const dc = {
                  label,
                  opts,
                  readyState: "connecting",
                  closed: false,
                  send(raw) { dcSent.push(JSON.parse(raw)); },
                  close() { this.closed = true; this.readyState = "closed"; },
                };
                this.channels.push(dc);
                return dc;
              }
              async createOffer() {
                return { type: "offer", sdp: "v=0\\r\\no=fake-offer" };
              }
              async setLocalDescription(desc) {
                this.localDesc = desc;
              }
              async setRemoteDescription(desc) {
                this.remoteDesc = desc;
              }
              async addIceCandidate(cand) {
                if (cand.candidate === "bad-cand") throw new Error("invalid candidate");
                this.addedCandidates.push(cand);
              }
              close() {
                this.closed = true;
                this.connectionState = "closed";
              }
            }

            globalThis.RTCPeerConnection = FakeRTCPeerConnection;

            // 1. Loopback connection skips WebRTC even when WELCOME has webrtc: true
            state.isLoopbackConn = true;
            state.transportMode = "LOCAL";
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MBL-127.0.0.1:8765-ABCDEF", webrtc: true });
            const loopbackPcCount = createdPcs.length;
            const loopbackMode = state.transportMode;

            // 2. Relay connection with webrtc: true initiates offer + ICE signaling over WS
            state.isLoopbackConn = false;
            state.transportMode = "RELAY";
            sentPackets.length = 0;
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM", webrtc: true });
            await new Promise((r) => setTimeout(r, 0));

            const pc = createdPcs[0];
            const dc = pc ? pc.channels[0] : null;
            const iceServers = pc ? pc.cfg.iceServers : null;
            const dcLabel = dc ? dc.label : null;
            const dcOrdered = dc ? dc.opts.ordered : null;
            const offerPkt = sentPackets.find((p) => p.type === "RTC_OFFER");

            // Emit local ICE candidate -> sent over WS
            pc.onicecandidate({ candidate: { candidate: "candidate:1 1 udp 2122260223 1.2.3.4 5000 typ host", sdpMid: "0", sdpMLineIndex: 0 } });
            const icePkt = sentPackets.find((p) => p.type === "RTC_ICE");

            // Incoming RTC_ANSWER + valid & invalid RTC_ICE
            handleServerPacket({ type: "RTC_ANSWER", sdp: "v=0\\r\\no=fake-answer", sdp_type: "answer" });
            handleServerPacket({ type: "RTC_ICE", candidate: "candidate:2 1 udp 123 5.6.7.8 6000 typ srflx", sdpMid: "0", sdpMLineIndex: 0 });
            handleServerPacket({ type: "RTC_ICE", candidate: "bad-cand", sdpMid: "0", sdpMLineIndex: 0 });
            await new Promise((r) => setTimeout(r, 0));

            // 3. Open DataChannel -> switches to P2P, routes game packets via DC and receives via DC
            dc.readyState = "open";
            dc.onopen();
            const modeAfterOpen = state.transportMode;

            sentPackets.length = 0;
            dcSent.length = 0;
            sendPacket({ type: "PING", t: 1000 });
            const wsCountWhileP2P = sentPackets.length;
            const dcCountWhileP2P = dcSent.length;

            // Incoming PONG over DC updates rttMs
            setNowSec(1.015); // 1015ms
            dc.onmessage({ data: JSON.stringify({ type: "PONG", t: 1000 }) });
            const rttViaDc = state.rttMs;

            // 4. Close DataChannel -> silent fallback to RELAY with zero error banner & WS resumes
            el.titleStatus.textContent = "";
            dc.readyState = "closed";
            dc.onclose();
            const modeAfterClose = state.transportMode;
            const errorBannerAfterClose = el.titleStatus.textContent;
            const pcClosedAfterFallback = pc.closed;

            sentPackets.length = 0;
            dcSent.length = 0;
            sendPacket({ type: "PING", t: 2000 });
            const wsCountAfterFallback = sentPackets.length;
            const dcCountAfterFallback = dcSent.length;

            return {
              loopbackPcCount,
              loopbackMode,
              iceServers,
              dcLabel,
              dcOrdered,
              offerPkt,
              icePkt,
              remoteDesc: pc.remoteDesc,
              addedCandidatesCount: pc.addedCandidates.length,
              modeAfterOpen,
              wsCountWhileP2P,
              dcCountWhileP2P,
              rttViaDc,
              modeAfterClose,
              errorBannerAfterClose,
              pcClosedAfterFallback,
              wsCountAfterFallback,
              dcCountAfterFallback,
            };
            """,
        )
        self.assertEqual(res["loopbackPcCount"], 0)
        self.assertEqual(res["loopbackMode"], "LOCAL")
        self.assertEqual(
            res["iceServers"],
            [{"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.l.google.com:19302"]}],
        )
        self.assertEqual(res["dcLabel"], "maze-battle")
        self.assertTrue(res["dcOrdered"])
        self.assertEqual(res["offerPkt"], {"type": "RTC_OFFER", "sdp": "v=0\r\no=fake-offer", "sdp_type": "offer"})
        self.assertEqual(
            res["icePkt"],
            {
                "type": "RTC_ICE",
                "candidate": "candidate:1 1 udp 2122260223 1.2.3.4 5000 typ host",
                "sdpMid": "0",
                "sdpMLineIndex": 0,
            },
        )
        self.assertEqual(res["remoteDesc"], {"type": "answer", "sdp": "v=0\r\no=fake-answer"})
        self.assertEqual(res["addedCandidatesCount"], 1)
        self.assertEqual(res["modeAfterOpen"], "P2P")
        self.assertEqual(res["wsCountWhileP2P"], 0)
        self.assertEqual(res["dcCountWhileP2P"], 1)
        self.assertAlmostEqual(res["rttViaDc"], 15.0, places=2)
        self.assertEqual(res["modeAfterClose"], "RELAY")
        self.assertEqual(res["errorBannerAfterClose"], "")
        self.assertTrue(res["pcClosedAfterFallback"])
        self.assertEqual(res["wsCountAfterFallback"], 1)
        self.assertEqual(res["dcCountAfterFallback"], 0)

    def test_v1_4_4_ping_pong_ewma_and_net_dev_overlay(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };

            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            state.transportMode = "RELAY";
            state.rttMs = null;
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM" });
            state.devMode = true;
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
                players: [{ player_id: "p1", username: "Guest", slot: 0, x: 2, y: 2, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // Sample 1: 100ms -> rttMs = 100
            setNowSec(2.100);
            handleServerPacket({ type: "PONG", t: 2000 });
            const rtt1 = state.rttMs;
            const netLineRelay = collectTexts(el.gdDevPinned).find((t) => t.startsWith("NET:"));

            // Sample 2: 40ms -> EWMA = 0.7 * 100 + 0.3 * 40 = 82
            state.transportMode = "P2P";
            setNowSec(4.040);
            handleServerPacket({ type: "PONG", t: 4000 });
            const rtt2 = state.rttMs;
            const netLineP2p = collectTexts(el.gdDevPinned).find((t) => t.startsWith("NET:"));

            return {
              pingIntervalMs: PING_INTERVAL_MS,
              rtt1,
              rtt2,
              netLineRelay,
              netLineP2p,
            };
            """,
        )
        self.assertEqual(res["pingIntervalMs"], 2000)
        self.assertAlmostEqual(res["rtt1"], 100.0, places=2)
        self.assertAlmostEqual(res["rtt2"], 82.0, places=2)
        self.assertEqual(res["netLineRelay"], "NET: 100MS [RELAY]")
        self.assertEqual(res["netLineP2p"], "NET: 82MS [P2P]")

    def test_v1_4_4_sequence_prediction_reconciliation_and_sub_tile_glide(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            // Block RIGHT from (4,2) so replay stops at (4,2) on wall collision
            walls[2][4] = WALL_RIGHT;

            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-K7P9QM" });
            setNowSec(10.0);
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
                players: [
                  { player_id: "p1", username: "Local", slot: 0, x: 2, y: 2, last_move_seq: 0, score: 1 },
                  { player_id: "p2", username: "Remote", slot: 1, x: 8, y: 8, last_move_seq: 0, score: 1 },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 142,
                events: [],
              },
            });

            // Initialize visPlayerPos at (2,2)
            drawMazeFrame();
            const visInit = { ...state.visPlayerPos.get("p1") };

            // Queue 3 RIGHT moves: (2,2)->(3,2)->(4,2) and 3rd hits WALL_RIGHT at (4,2) (wall-blocked locally, no packet), then DOWN -> (4,3)
            sentPackets.length = 0;
            setNowSec(10.05);
            sendMove("RIGHT", 10.05); // seq 1 -> (3,2)
            sendMove("RIGHT", 10.05); // seq 2 -> (4,2)
            sendMove("RIGHT", 10.05); // blocked by WALL_RIGHT at (4,2)
            sendMove("DOWN", 10.05);  // seq 3 -> (4,3)
            const sentMovePkts = sentPackets.filter((p) => p.type === "MOVE_POS");
            const predBeforeAck = computePredictedLocalPos(localGamePlayer());

            // Step 1 frame (dt=0.05s) -> visPlayerPos glides smoothly toward (4,3)
            // Note: dist from (2,2) to (4,3) is sqrt(5) = 2.236 <= 2.5, so smooth glide applies!
            setNowSec(10.10);
            drawMazeFrame();
            const visMid = { ...state.visPlayerPos.get("p1") };

            // Server acknowledges seq 2 at authoritative (4,2); seq 3 remains unacked -> localOwnedPos stays (4,3) with ZERO snap-back!
            setNowSec(10.15);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 4, y: 2, last_move_seq: 2, score: 3 },
                { player_id: "p2", username: "Remote", slot: 1, x: 8, y: 8, last_move_seq: 0, score: 1 },
              ],
              events: [],
            }, false);
            const pendingAfterAck2 = state.unackedSteps.map((m) => m.seq);
            const predAfterAck2 = computePredictedLocalPos(localGamePlayer());

            // Server acknowledges all (seq 3) at (4,3) -> unackedSteps becomes empty
            setNowSec(10.20);
            applyStateUpdate({
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 4, y: 3, last_move_seq: 3, score: 4 },
                { player_id: "p2", username: "Remote", slot: 1, x: 8, y: 8, last_move_seq: 0, score: 1 },
              ],
              events: [],
            }, false);
            const pendingAfterAck3 = state.unackedSteps.length;

            // Remote teleport > 2.5 tiles snaps immediately
            state.gamePlayers[1].x = 1;
            state.gamePlayers[1].y = 1;
            setNowSec(10.25);
            drawMazeFrame();
            const remoteAfterSnap = { ...state.visPlayerPos.get("p2") };

            // Unacked steps queue caps at newest 16 without blocking sends, and NEVER snaps back under normal lag
            sentPackets.length = 0;
            const dirsZigZag = ["LEFT", "RIGHT"];
            for (let i = 0; i < 20; i++) sendMove(dirsZigZag[i % 2], 10.25);
            const cappedLen = state.unackedSteps.length;
            const sentWhileCapped = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            const lastSeqSent = state.moveSeq;
            const cappedLastSeq = state.unackedSteps[state.unackedSteps.length - 1].seq;

            // Out-of-order state_seq (9 <= 10) must be dropped cleanly
            setNowSec(12.0);
            applyStateUpdate({
              state_seq: 10,
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 4, y: 3, last_move_seq: lastSeqSent, score: 4 },
                { player_id: "p2", username: "Remote", slot: 1, x: 1, y: 1, last_move_seq: 0, score: 1 },
              ],
              events: [],
            }, false);
            const lenAfterFullAck = state.unackedSteps.length;

            applyStateUpdate({
              state_seq: 9,
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 0, y: 0, last_move_seq: 0, score: 999 },
              ],
              events: [],
            }, false);
            const xAfterStaleStateSeq = localGamePlayer().x;

            // Escaped / knocked_out immediately clears unackedSteps and resyncs localOwnedPos
            setNowSec(12.02);
            sendMove("DOWN", 12.02);
            applyStateUpdate({
              state_seq: 11,
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 4, y: 3, last_move_seq: lastSeqSent, escaped: true, score: 4 },
              ],
              events: [],
            }, false);
            const lenAfterEscaped = state.unackedSteps.length;
            // Restore alive for camera follow check
            applyStateUpdate({
              state_seq: 12,
              players: [
                { player_id: "p1", username: "Local", slot: 0, x: 4, y: 3, last_move_seq: lastSeqSent, escaped: false, score: 4 },
              ],
              events: [],
            }, false);

            // Camera follows client-owned tile when zoomed & lock_player
            state.cameraZoom = 2.0;
            userSettings.smooth_follow = false;
            state.cameraMode = "lock_player";
            setNowSec(12.05);
            sendMove("DOWN", 12.05); // client-owned (4,4) while server still at (4,3)
            drawMazeFrame();
            const cam = state.lastCameraTransform;
            const cellPx = cam.boardPx / cam.n;
            const expectedCamY = cam.by + (4 + 0.5) * cellPx;

            // GD mouse-aim uses client-owned (lx, ly) instead of raw server (x, y)
            state.gamemode = MODE_GROUND;
            state.cameraZoom = 1.0;
            state.cameraMode = "full_maze";
            state.gdLocalAimDir = "UP";
            state.gdLastMouseClient = null;
            // Server at (2, 5), move 4 tiles RIGHT -> (6, 5)
            state.unackedSteps = [];
            state.localOwnedPos = [2, 5];
            state.gamePlayers = [{ player_id: "p1", username: "Local", slot: 0, x: 2, y: 5, last_move_seq: 0, hp: 100, knocked_out: false }];
            drawMazeFrame();
            const brGd = state.lastBoardRect;
            const gdCell = brGd.boardPx / brGd.n;
            sendMove("RIGHT", 12.10);
            sendMove("RIGHT", 12.10);
            sendMove("RIGHT", 12.10);
            sendMove("RIGHT", 12.10); // client-owned (6, 5)
            // Place cursor at tile (4, 5): RIGHT of server (2,5), but LEFT of client-owned (6,5)!
            const cursorX = brGd.bx + (4 + 0.5) * gdCell;
            const cursorY = brGd.by + (5 + 0.5) * gdCell;
            dispatchWindowMouseMove(cursorX, cursorY);
            const aimFromPredicted = state.gdLocalAimDir;

            return {
              visInit,
              sentMovePkts,
              predBeforeAck,
              visMid,
              pendingAfterAck2,
              predAfterAck2,
              pendingAfterAck3,
              remoteAfterSnap,
              cappedLen,
              lastSeqSent,
              cappedLastSeq,
              sentWhileCapped,
              lenAfterFullAck,
              xAfterStaleStateSeq,
              lenAfterEscaped,
              camY: cam.camY,
              expectedCamY,
              aimFromPredicted,
            };
            """,
        )
        self.assertEqual(res["visInit"], {"x": 2, "y": 2})
        self.assertEqual(
            res["sentMovePkts"],
            [
                {"type": "MOVE_POS", "x": 3, "y": 2, "seq": 1, "steps": [[3, 2]]},
                {"type": "MOVE_POS", "x": 4, "y": 2, "seq": 2, "steps": [[3, 2], [4, 2]]},
                {"type": "MOVE_POS", "x": 4, "y": 3, "seq": 3, "steps": [[3, 2], [4, 2], [4, 3]]},
            ],
        )
        self.assertEqual(res["predBeforeAck"], [4, 3])
        self.assertGreater(res["visMid"]["x"], 2.0)
        self.assertLess(res["visMid"]["x"], 4.0)
        self.assertGreater(res["visMid"]["y"], 2.0)
        self.assertLess(res["visMid"]["y"], 3.0)
        self.assertEqual(res["pendingAfterAck2"], [3])
        self.assertEqual(res["predAfterAck2"], [4, 3])
        self.assertEqual(res["pendingAfterAck3"], 0)
        self.assertEqual(res["remoteAfterSnap"], {"x": 1, "y": 1})
        self.assertEqual(res["cappedLen"], 16)
        self.assertEqual(res["cappedLastSeq"], res["lastSeqSent"])
        self.assertEqual(res["sentWhileCapped"], 20)
        self.assertEqual(res["lenAfterFullAck"], 0)
        self.assertEqual(res["xAfterStaleStateSeq"], 4)
        self.assertEqual(res["lenAfterEscaped"], 0)
        self.assertAlmostEqual(res["camY"], res["expectedCamY"], places=2)
        self.assertEqual(res["aimFromPredicted"], "LEFT")

    def test_v1_4_6_gd_guided_camera_zoom_tutorial_settings_and_replay(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 20 }, () => Array(20).fill(0));
            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };

            // 1. Default setting showGdTutorial: true + persistence in localStorage + Settings Camera tab toggle
            localStorage.clear();
            const defShowTut = defaultUserSettings().showGdTutorial;
            applyUserSettings({ ...defaultUserSettings(), showGdTutorial: false }, true);
            const persistedFalse = loadUserSettings().showGdTutorial;
            openSettingsModal("camera");
            const cameraTabTexts = collectTexts(el.settingsBody).join(" | ");
            document.getElementById("set-gd-tutorial-on").click();
            closeSettingsModal(true);
            const persistedTrueAfterToggle = loadUserSettings().showGdTutorial;

            // 2. Non-GD mode hides [ ? ] button and never auto-starts tutorial
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB2-TUT123" });
            setNowSec(5.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_TILES,
              grid_size: 20,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 120,
              countdown_sec: 3,
              initial_painted: [],
              state: {
                remaining_sec: 120,
                elapsed_ms: 0,
                countdown_sec: 3,
                players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 2, y: 2, score: 0, escaped: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 400,
                events: [],
              },
            });
            const helpHiddenInTiles = el.btnGdTutorial.classList.contains("hidden");
            setNowSec(8.5);
            applyStateUpdate({ countdown_sec: 0, events: [] }, false);
            const tutActiveInTiles = state.gdTutorialActive;

            // 3. Ground Defense match with 3-2-1 countdown: does NOT open during countdown, auto-starts Slide 1 on finish!
            const makeGdStart = () => ({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 20,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 3,
              initial_painted: [],
              gd_init: {
                difficulty: "MEDIUM",
                pois: [
                  { id: 0, x: 3, y: 10, radius: 1, span: 3, owner: "ALLY", hp: 100 },
                  { id: 1, x: 16, y: 10, radius: 1, span: 3, owner: "ENEMY", hp: 100 },
                ],
                ally_tiles: [[4, 10], [5, 10], [8, 10]],
                enemy_tiles: [[9, 10], [14, 10], [15, 10]],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                countdown_sec: 3,
                players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 3, y: 10, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: {
                  pois: [
                    { id: 0, x: 3, y: 10, radius: 1, span: 3, owner: "ALLY", hp: 100 },
                    { id: 1, x: 16, y: 10, radius: 1, span: 3, owner: "ENEMY", hp: 100 },
                  ],
                  units: [
                    [10, 1, 1, 14, 10, 14, 10, 2.0, 0],  // regular enemy closer to enemy base
                    [11, 1, 2, 12, 10, 12, 10, 3.0, 1],  // Assassin (preferred on slide 3!)
                  ],
                  pulses: [],
                  red_coins: [],
                  heal_bubbles: [],
                },
              },
            });

            el.gameArena.getBoundingClientRect = () => ({ width: 960, height: 640, top: 0, left: 0 });
            el.gdHeartsRow.getBoundingClientRect = () => ({ left: 16, top: 420, width: 120, height: 24 });
            el.gdHpCol.getBoundingClientRect = () => ({ left: 16, top: 450, width: 64, height: 180 });
            el.gdCoinsRow.getBoundingClientRect = () => ({ left: 90, top: 450, width: 110, height: 32 });
            el.gdShopRow.getBoundingClientRect = () => ({ left: 90, top: 500, width: 140, height: 96 });

            setNowSec(10.0);
            handleGameStart(makeGdStart());
            const helpVisibleInGd = !el.btnGdTutorial.classList.contains("hidden");
            const activeDuringCountdown = state.gdTutorialActive;
            const prevCamZoomBeforeTut = state.cameraZoom;

            // Countdown ends at t=13.0 -> auto-starts Slide 1!
            setNowSec(13.0);
            applyStateUpdate({ countdown_sec: 0, events: [] }, false);
            const autoStartedAfterCd = state.gdTutorialActive;
            const slide1Idx = state.gdTutorialSlideIdx;
            const slide1Title = el.gdTutTitle.textContent;
            const slide1Step = el.gdTutStep.textContent;
            const slide1PrevDisabled = el.btnGdTutPrev.disabled;
            const slide1NextLabel = el.btnGdTutNext.textContent;
            const dotsCount = el.gdTutDots.children.length;

            // Smooth camera zoom lerp toward Slide 1 zoom (2.6) at rate 1 - exp(-dt * 7)
            setNowSec(13.0);
            drawMazeFrame();
            const zoomAtStart = state.lastCameraTransform.zoom;
            setNowSec(13.10);
            drawMazeFrame();
            const zoomAfter100ms = state.lastCameraTransform.zoom;
            const expectedZoom100ms = 1.0 + (2.6 - 1.0) * (1 - Math.exp(-0.10 * 7));

            // Check Slide 3 Assassin preference & Slide 4 frontier target resolution
            const br = state.lastBoardRect;
            const cell = br.boardPx / br.n;
            const tSlide3 = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[2], br.bx, br.by, cell, br.boardPx, br.n, 13.10);
            const tSlide4 = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[3], br.bx, br.by, cell, br.boardPx, br.n, 13.10);

            // Check Slide 4 starting-ring Ally blue tile targeting when no blue/green frontier exists yet
            const savedEnemyTiles = Array.from(state.gdEnemyTiles);
            const savedAllyTiles = Array.from(state.gdAllyTiles);
            state.gdAllyTiles = new Set(["5,10", "5,11", "1,10"]); // ring Chebyshev dist === 2 from Ally POI (3,10)
            state.gdEnemyTiles = new Set(["16,10"]);
            const tSlide4Ring = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[3], br.bx, br.by, cell, br.boardPx, br.n, 13.10);
            state.gdAllyTiles = new Set(savedAllyTiles);
            state.gdEnemyTiles = new Set(savedEnemyTiles);

            // Check Slide 2 locked target does NOT jump when a closer Enemy POI appears mid-slide
            setGdTutorialSlide(1, 13.20);
            const s2LockedBefore = state.gdTutorialLockedTarget ? [state.gdTutorialLockedTarget.tileX, state.gdTutorialLockedTarget.tileY] : null;
            state.gdPois.push({ id: 99, x: 5, y: 10, radius: 1, span: 3, owner: "ENEMY", hp: 100 });
            const s2ResolvedAfterNewPoi = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[1], br.bx, br.by, cell, br.boardPx, br.n, 13.25);
            state.gdPois.pop();

            // Check Slide 3 locks onto unit ID (Assassin 11) and tracks its movement; re-locks if unit 11 dies
            setGdTutorialSlide(2, 13.30);
            const s3LockedUid = state.gdTutorialLockedUnitId;
            state.gdUnits = [
              [10, 1, 1, 14, 10, 14, 10, 2.0, 0],
              [11, 1, 2, 11, 9, 12, 10, 3.0, 1], // moved!
            ];
            state.gdUnitMotion.delete(11);
            const s3TrackedMoved = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[2], br.bx, br.by, cell, br.boardPx, br.n, 13.35);
            state.gdUnits = [[10, 1, 1, 14, 10, 14, 10, 2.0, 0]]; // Assassin 11 died -> falls over to unit 10
            const s3RelockedAfterDeath = resolveGdTutorialTarget(GD_TUTORIAL_SLIDES[2], br.bx, br.by, cell, br.boardPx, br.n, 13.40);
            const s3UidAfterDeath = state.gdTutorialLockedUnitId;

            // Check no extra decorative heart appended beside HP label
            const hpHeadExtraChildren = el.gdHpHead.children.length;

            // Return to Slide 1 before temporary ESC skip check
            setGdTutorialSlide(0, 13.45);

            // 4. Temporary [ SKIP ] / ESC: closes tutorial for this match ONLY, does NOT turn off showGdTutorial or trigger double-ESC leave!
            dispatchWindowKey("Escape", "Escape", false);
            const activeAfterEscSkip = state.gdTutorialActive;
            const showGdAfterEscSkip = userSettings.showGdTutorial;
            const persistedAfterEscSkip = loadUserSettings().showGdTutorial;
            const escConfirmAfterTutEsc = state.escConfirmUntil;
            const camZoomRestoredAfterSkip = state.cameraZoom;

            // Next GD match still auto-starts because [ SKIP ] was temporary
            setNowSec(20.0);
            handleGameStart(makeGdStart());
            setNowSec(23.0);
            applyStateUpdate({ countdown_sec: 0, events: [] }, false);
            const autoStartedNextMatchAfterSkip = state.gdTutorialActive;

            // 5. Auto-advance after 5s moves Slide 1 -> Slide 2, then Space/ArrowRight advances through Slides 3..7, Prev works, Slide 7 shows [ FINISH ]
            setNowSec(28.05);
            drawMazeFrame();
            const idxAfter5sAuto = state.gdTutorialSlideIdx;
            dispatchWindowKey("ArrowLeft", "ArrowLeft", false);
            const idxAfterPrev = state.gdTutorialSlideIdx;
            // Advance to Slide 5 (HUD status) and Slide 6 (HUD shop) and verify HUD cutouts
            setGdTutorialSlide(4, 29.0);
            setNowSec(29.05);
            drawMazeFrame();
            const hudStatusSpot = state.gdTutorialSpotlightRect;
            setGdTutorialSlide(5, 30.0);
            setNowSec(30.05);
            drawMazeFrame();
            const hudShopSpot = state.gdTutorialSpotlightRect;
            // Advance to Slide 7 -> verify NO backdrop dim / NO spotlight box, zoom 1.0, and live scroll zoom & [F] toggle preserved after [ FINISH ]!
            setGdTutorialSlide(6, 31.0);
            setNowSec(31.05);
            drawMazeFrame();
            const slide7SpotHidden = el.gdTutSpotlight.classList.contains("hidden");
            const slide7BoxShadow = el.gdTutSpotlight.style.boxShadow;
            const slide7SpotRect = state.gdTutorialSpotlightRect;
            const slide7NextLabel = el.btnGdTutNext.textContent;
            const slide7Step = el.gdTutStep.textContent;
            dispatchWindowWheel(-100); // zoom in 1.0 -> 1.25 during Slide 7
            const zoomChangedOnSlide7 = state.cameraZoom;
            dispatchWindowKey("KeyF", "f", false); // toggle lock_player -> full_maze during Slide 7
            const modeChangedOnSlide7 = state.cameraMode;
            el.btnGdTutNext.click();
            const activeAfterFinish = state.gdTutorialActive;
            const showGdAfterFinish = userSettings.showGdTutorial;
            const persistedAfterFinish = loadUserSettings().showGdTutorial;
            const modePreservedAfterFinish = state.cameraMode;
            const savedLockZoomPreservedAfterFinish = state.cameraSavedLockZoom;

            // 6. Next GD match does NOT auto-start now that tutorial was completed; [ ? ] replays from Slide 1 anytime!
            setNowSec(40.0);
            handleGameStart(makeGdStart());
            setNowSec(43.0);
            applyStateUpdate({ countdown_sec: 0, events: [] }, false);
            const autoStartedAfterPermanentOptOut = state.gdTutorialActive;

            el.btnGdTutorial.click();
            const replayedActive = state.gdTutorialActive;
            const replayedSlideIdx = state.gdTutorialSlideIdx;

            // 7. Clean close on GAME_OVER & hide [ ? ] button
            handleGameOver({
              type: "GAME_OVER",
              gamemode: MODE_GROUND,
              reason: "ALLY_VICTORY",
              winner: "ALLY",
              duration_sec: 60,
              leaderboard: [],
            });
            const activeAfterGameOver = state.gdTutorialActive;
            const helpHiddenAfterGameOver = el.btnGdTutorial.classList.contains("hidden");

            return {
              config: GD_TUTORIAL_CONFIG,
              slides: GD_TUTORIAL_SLIDES,
              defShowTut,
              persistedFalse,
              cameraTabTexts,
              persistedTrueAfterToggle,
              helpHiddenInTiles,
              tutActiveInTiles,
              helpVisibleInGd,
              activeDuringCountdown,
              prevCamZoomBeforeTut,
              autoStartedAfterCd,
              slide1Idx,
              slide1Title,
              slide1Step,
              slide1PrevDisabled,
              slide1NextLabel,
              dotsCount,
              zoomAtStart,
              zoomAfter100ms,
              expectedZoom100ms,
              tSlide3Tile: [tSlide3.tileX, tSlide3.tileY],
              tSlide4Tile: [tSlide4.tileX, tSlide4.tileY],
              tSlide4RingTile: [tSlide4Ring.tileX, tSlide4Ring.tileY],
              s2LockedBefore,
              s2AfterNewPoiTile: [s2ResolvedAfterNewPoi.tileX, s2ResolvedAfterNewPoi.tileY],
              s3LockedUid,
              s3TrackedMovedTile: [s3TrackedMoved.tileX, s3TrackedMoved.tileY],
              s3RelockedTile: [s3RelockedAfterDeath.tileX, s3RelockedAfterDeath.tileY],
              s3UidAfterDeath,
              hpHeadExtraChildren,
              activeAfterEscSkip,
              showGdAfterEscSkip,
              persistedAfterEscSkip,
              escConfirmAfterTutEsc,
              camZoomRestoredAfterSkip,
              autoStartedNextMatchAfterSkip,
              idxAfter5sAuto,
              idxAfterPrev,
              hudStatusSpot,
              hudShopSpot,
              slide7SpotHidden,
              slide7BoxShadow,
              slide7SpotRect,
              slide7NextLabel,
              slide7Step,
              zoomChangedOnSlide7,
              modeChangedOnSlide7,
              activeAfterFinish,
              showGdAfterFinish,
              persistedAfterFinish,
              modePreservedAfterFinish,
              savedLockZoomPreservedAfterFinish,
              autoStartedAfterPermanentOptOut,
              replayedActive,
              replayedSlideIdx,
              activeAfterGameOver,
              helpHiddenAfterGameOver,
            };
            """,
        )
        self.assertEqual(
            res["config"],
            {
                "cameraPanSpeed": 7,
                "textFadeMs": 680,
                "backdropDimOpacity": 0.6,
                "autoAdvance": True,
                "defaultSlideDurationSec": 5,
                "spotlightGlowPx": 14,
            },
        )
        self.assertEqual(len(res["slides"]), 7)
        expected_slides = [
            ("your-base", 2.6, 5, "YOUR BASE", "THIS IS YOUR BASE — DEFEND IT AT ALL COST."),
            ("enemy-bases", 2.6, 5, "ENEMY BASES", "ELIMINATE ALL ENEMY BASES AND STOP THEIR INVASION."),
            ("enemy-units", 3.0, 5, "ENEMY UNITS", "MORE EDGES = MORE POWERFUL. BE WARY OF ASSASSIN."),
            ("territory", 2.5, 5, "TERRITORY & INFECTION", "SPREAD BLUE TILES TO FIGHT AND DEFEND. STOP GREEN TILES FROM INVADING."),
            ("hud-status", 1.1, 5, "HP, LIVES & COINS", "THIS IS YOUR HP & LIVES. CAPTURED FLAGS PROVIDE YELLOW COINS, RED COINS CAN ONLY BE COLLECTED."),
            ("hud-shop", 1.1, 5, "SUPPLY SHOP", "[1] MEDKIT: PROVIDE HEALING AT THE NEAREST FLAG · [2] REINFORCE: SPAWNS 6 ALLY UNITS."),
            ("camera-good-luck", 1.0, 5, "GAMEPLAY", "SCROLL TO ZOOM · PRESS [F] FOR CAMERA MODE. GOOD LUCK, COMMANDER!"),
        ]
        for actual, (sid, zm, dur, title, desc) in zip(res["slides"], expected_slides):
            self.assertEqual(actual["id"], sid)
            self.assertAlmostEqual(actual["zoom"], zm, places=2)
            self.assertEqual(actual["durationSec"], dur)
            self.assertEqual(actual["title"], title)
            self.assertEqual(actual["desc"], desc)

        self.assertIs(res["defShowTut"], True)
        self.assertIs(res["persistedFalse"], False)
        self.assertIn("SHOW GD TUTORIAL", res["cameraTabTexts"])
        self.assertIs(res["persistedTrueAfterToggle"], True)
        self.assertTrue(res["helpHiddenInTiles"])
        self.assertFalse(res["tutActiveInTiles"])
        self.assertTrue(res["helpVisibleInGd"])
        self.assertFalse(res["activeDuringCountdown"])
        self.assertTrue(res["autoStartedAfterCd"])
        self.assertEqual(res["slide1Idx"], 0)
        self.assertEqual(res["slide1Title"], "YOUR BASE")
        self.assertEqual(res["slide1Step"], "1 / 7")
        self.assertTrue(res["slide1PrevDisabled"])
        self.assertEqual(res["slide1NextLabel"], "[ NEXT ]")
        self.assertEqual(res["dotsCount"], 7)
        self.assertAlmostEqual(res["zoomAtStart"], 1.0, places=3)
        self.assertAlmostEqual(res["zoomAfter100ms"], res["expectedZoom100ms"], places=3)
        self.assertEqual(res["tSlide3Tile"], [12, 10])
        self.assertEqual(res["tSlide4Tile"], [8.5, 10])
        self.assertEqual(res["tSlide4RingTile"], [5, 10])
        self.assertEqual(res["s2LockedBefore"], [16, 10])
        self.assertEqual(res["s2AfterNewPoiTile"], [16, 10])
        self.assertEqual(res["s3LockedUid"], 11)
        self.assertEqual(res["s3TrackedMovedTile"], [11, 9])
        self.assertEqual(res["s3RelockedTile"], [14, 10])
        self.assertEqual(res["s3UidAfterDeath"], 10)
        self.assertEqual(res["hpHeadExtraChildren"], 0)

        self.assertFalse(res["activeAfterEscSkip"])
        self.assertIs(res["showGdAfterEscSkip"], True)
        self.assertIs(res["persistedAfterEscSkip"], True)
        self.assertEqual(res["escConfirmAfterTutEsc"], 0)
        self.assertAlmostEqual(res["camZoomRestoredAfterSkip"], res["prevCamZoomBeforeTut"], places=3)
        self.assertTrue(res["autoStartedNextMatchAfterSkip"])

        self.assertEqual(res["idxAfter5sAuto"], 1)
        self.assertEqual(res["idxAfterPrev"], 0)
        self.assertEqual(res["hudStatusSpot"]["kind"], "hud")
        self.assertEqual(res["hudShopSpot"]["kind"], "hud")
        self.assertLess(res["hudStatusSpot"]["y"], res["hudShopSpot"]["y"])
        self.assertTrue(res["slide7SpotHidden"])
        self.assertEqual(res["slide7BoxShadow"], "none")
        self.assertIsNone(res["slide7SpotRect"])
        self.assertEqual(res["slide7NextLabel"], "[ FINISH ]")
        self.assertEqual(res["slide7Step"], "7 / 7")
        self.assertAlmostEqual(res["zoomChangedOnSlide7"], 1.25, places=2)
        self.assertEqual(res["modeChangedOnSlide7"], "full_maze")
        self.assertFalse(res["activeAfterFinish"])
        self.assertIs(res["showGdAfterFinish"], False)
        self.assertIs(res["persistedAfterFinish"], False)
        self.assertEqual(res["modePreservedAfterFinish"], "full_maze")
        self.assertAlmostEqual(res["savedLockZoomPreservedAfterFinish"], 1.25, places=2)

        self.assertFalse(res["autoStartedAfterPermanentOptOut"])
        self.assertTrue(res["replayedActive"])
        self.assertEqual(res["replayedSlideIdx"], 0)
        self.assertFalse(res["activeAfterGameOver"])
        self.assertTrue(res["helpHiddenAfterGameOver"])

    def test_v1_4_7_client_owned_move_pos_optimistic_tiles_instant_laser_and_udp_fast_dc(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const createdPcs = [];
            const reliableSent = [];
            const fastSent = [];

            class FakeDualRTCPeerConnection {
              constructor(cfg) {
                this.cfg = cfg;
                this.channels = {};
                this.closed = false;
                this.connectionState = "new";
                createdPcs.push(this);
              }
              createDataChannel(label, opts) {
                const bucket = label === "maze-fast" ? fastSent : reliableSent;
                const dc = {
                  label,
                  opts,
                  readyState: "connecting",
                  closed: false,
                  send(raw) { bucket.push(JSON.parse(raw)); },
                  close() { this.closed = true; this.readyState = "closed"; },
                };
                this.channels[label] = dc;
                return dc;
              }
              async createOffer() { return { type: "offer", sdp: "v=0\\r\\no=dual" }; }
              async setLocalDescription() {}
              async setRemoteDescription() {}
              async addIceCandidate() {}
              close() { this.closed = true; this.connectionState = "closed"; }
            }

            globalThis.RTCPeerConnection = FakeDualRTCPeerConnection;

            // 1. Dual WebRTC DataChannels: maze-battle (ordered:true) + maze-fast (ordered:false, maxRetransmits:0)
            state.isLoopbackConn = false;
            state.transportMode = "RELAY";
            state.devMode = true;
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-UDP999", webrtc: true });
            await new Promise((r) => setTimeout(r, 0));

            const pc = createdPcs[0];
            const dcRel = pc.channels["maze-battle"];
            const dcFast = pc.channels["maze-fast"];
            const relOpts = dcRel ? dcRel.opts : null;
            const fastOpts = dcFast ? dcFast.opts : null;

            // Only reliable DC open -> transportMode = "P2P"
            dcRel.readyState = "open";
            dcRel.onopen();
            const modeRelOnly = state.transportMode;

            // Fast UDP DC also open -> transportMode = "P2P-UDP"
            dcFast.readyState = "open";
            dcFast.onopen();
            const modeDualUdp = state.transportMode;

            // Start Ground Defense match to test DEV HUD [P2P-UDP], client-owned MOVE_POS, optimistic blue tiles, & instant laser!
            const walls = Array.from({ length: 16 }, () => Array(16).fill(0));
            // Wall between (3,5) and (3,4) to verify optimistic ally paint respects walls
            walls[5][3] = WALL_UP;
            walls[4][3] = WALL_DOWN;

            const collectTexts = (node) => {
              const out = [];
              if (node.textContent) out.push(node.textContent);
              for (const c of (node.children || [])) out.push(...collectTexts(c));
              return out;
            };

            const playedCues = [];
            sfx.play = (cue) => playedCues.push(cue);

            setNowSec(10.0);
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 16,
              walls,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: {
                difficulty: "MEDIUM",
                pois: [
                  { id: 0, x: 2, y: 5, radius: 1, span: 3, owner: "ALLY", hp: 100 },
                  { id: 1, x: 13, y: 5, radius: 1, span: 3, owner: "ENEMY", hp: 100 },
                ],
                ally_tiles: [[3, 5]],
                enemy_tiles: [],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 3, y: 5, hp: 100, lives: 2, knocked_out: false, aim_dir: "RIGHT" }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: {
                  pois: [
                    { id: 0, x: 2, y: 5, radius: 1, span: 3, owner: "ALLY", hp: 100 },
                    { id: 1, x: 13, y: 5, radius: 1, span: 3, owner: "ENEMY", hp: 100 },
                  ],
                  units: [
                    [77, 1, 2, 7, 5, 7, 5, 2.0, 0], // exact ray enemy at (7,5)
                    [88, 1, 2, 9, 6, 9, 6, 2.0, 0], // +1 perp enemy at (9,6)
                  ],
                  pulses: [],
                  red_coins: [],
                  heal_bubbles: [],
                },
              },
            });

            const netHudUdp = collectTexts(el.gdDevPinned).find((t) => t.startsWith("NET:"));

            // 2. Client-owned MOVE_POS routed over maze-fast UDP + 0ms optimistic Ally blue tile!
            fastSent.length = 0;
            reliableSent.length = 0;
            setNowSec(10.05);
            sendMove("RIGHT", 10.05); // (3,5) -> (4,5), adjacent to ally tile (3,5) -> optimistic blue!
            sendMove("RIGHT", 10.05); // (4,5) -> (5,5), adjacent to optimistic (4,5) -> optimistic blue!
            const ownedAfter2Moves = state.localOwnedPos.slice();
            const fastMovePkts = fastSent.filter((p) => p.type === "MOVE_POS");
            const relMovePkts = reliableSent.filter((p) => p.type === "MOVE_POS");
            const optAlly45 = state.gdOptimisticAllyTiles.has("4,5");
            const optAlly55 = state.gdOptimisticAllyTiles.has("5,5");

            // Host sends lagging state still at (3,5) -> ZERO snap-back!
            setNowSec(10.12);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 3, y: 5, last_move_seq: 0, hp: 100, lives: 2, knocked_out: false }],
              events: [],
              gd: { ally_added: [[4, 5]] },
            }, false);
            const ownedAfterLagUpdate = state.localOwnedPos.slice();
            const opt45ClearedOnConfirm = !state.gdOptimisticAllyTiles.has("4,5");
            const opt55StillPresent = state.gdOptimisticAllyTiles.has("5,5");

            // 3. Instant local laser (0ms beam + SFX) + favor-the-shooter target_unit_id routed over RELIABLE maze-battle DC!
            fastSent.length = 0;
            reliableSent.length = 0;
            playedCues.length = 0;
            state.gdLasers = [];
            state.gdLocalAimDir = "RIGHT";
            setNowSec(10.20);
            sendShoot(10.20); // at (5,5) aiming RIGHT -> hits enemy 77 at (7,5)
            const fastShootCount = fastSent.filter((p) => p.type === "SHOOT").length;
            const relShootPkts = reliableSent.filter((p) => p.type === "SHOOT");
            const optLaserCountBeforeHost = state.gdLasers.length;
            const optLaserCuesBeforeHost = playedCues.slice();

            // Host echoes LASER_FIRED within 0.30s -> deduplicated (no 2nd beam, no 2nd laser SFX)!
            setNowSec(10.30);
            applyStateUpdate({
              events: [{ kind: "LASER_FIRED", player_id: "p1", x0: 5, y0: 5, x1: 7, y1: 5, hit: true }],
            }, false);
            const laserCountAfterHostEcho = state.gdLasers.length;
            const laserCuesAfterHostEcho = playedCues.slice();

            // Remote player's LASER_FIRED is NOT deduplicated
            applyStateUpdate({
              events: [{ kind: "LASER_FIRED", player_id: "p2", x0: 1, y0: 1, x1: 4, y1: 1, hit: false }],
            }, false);
            const laserCountAfterRemote = state.gdLasers.length;

            // Off-axis / diagonal enemy (perp === 1, unit 88 at (9,6)) MUST NOT lock even with zero wall between ray and enemy!
            state.gdUnits = [[88, 1, 2, 9, 6, 9, 6, 2.0, 0]];
            reliableSent.length = 0;
            setNowSec(10.50);
            sendShoot(10.50);
            const perpShootPkt = reliableSent.find((p) => p.type === "SHOOT");

            // Exact-ray enemy (unit 77 at (7,5)) blocked by a straight wall between (6,5) and (7,5) MUST NOT lock!
            state.gdUnits = [[77, 1, 2, 7, 5, 7, 5, 2.0, 0]];
            walls[5][6] = WALL_RIGHT;
            walls[5][7] = WALL_LEFT;
            reliableSent.length = 0;
            setNowSec(10.70);
            sendShoot(10.70);
            const wallBlockedExactShootPkt = reliableSent.find((p) => p.type === "SHOOT");
            walls[5][6] = 0;
            walls[5][7] = 0;

            // Full 8-tile optimistic laser beam visual range (5,5 -> 13,5), while assist target_unit_id stays <= 6 tiles (unit at 12,5 = 7 tiles away -> visual hit at 12,5, NO target_unit_id)
            state.gdUnits = [[99, 1, 2, 12, 5, 12, 5, 2.0, 0]];
            state.gdLasers = [];
            reliableSent.length = 0;
            setNowSec(10.90);
            sendShoot(10.90);
            const farRayLaser = state.gdLasers[state.gdLasers.length - 1];
            const farRayShootPkt = reliableSent.find((p) => p.type === "SHOOT");

            // Clear enemy units -> empty 8-tile beam reaches (13,5) (or stops at enemy POI (12,5))
            state.gdUnits = [];
            state.gdPois = [{ id: 0, x: 2, y: 5, radius: 1, span: 3, owner: "ALLY", hp: 100 }];
            state.gdLasers = [];
            setNowSec(11.10);
            sendShoot(11.10);
            const emptyBeam8End = [state.gdLasers[0].x1, state.gdLasers[0].y1];

            // Verify STATE_UPDATE is NOT in FAST_CHANNEL_TYPES (routes reliably over maze-battle DC, never maze-fast)
            const fastHasStateUpdate = FAST_CHANNEL_TYPES.has("STATE_UPDATE");

            // Verify idle drift resync (>2s idle + no unacked steps resyncs even 1-tile drift!)
            state.unackedSteps = [];
            state.localOwnedPos = [5, 5];
            state.lastLocalMoveAt = 10050;
            setNowSec(12.50); // 12500 - 10050 = 2450ms > 2000ms
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 6, y: 5, last_move_seq: state.moveSeq, hp: 100, lives: 2, knocked_out: false }],
              events: [],
            }, false);
            const ownedAfterIdle1TileResync = state.localOwnedPos.slice();

            // 4. KO -> resyncs to server pos and clears optimistic ally tiles; Revive -> resyncs to server pos
            setNowSec(13.0);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 2, y: 5, hp: 0, lives: 1, knocked_out: true }],
              events: [],
            }, false);
            const ownedOnKo = state.localOwnedPos.slice();
            const optSizeOnKo = state.gdOptimisticAllyTiles.size;
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 2, y: 6, hp: 100, lives: 1, knocked_out: false }],
              events: [],
            }, false);
            const ownedOnRevive = state.localOwnedPos.slice();

            // 5. Fast DC closes -> falls back cleanly to "P2P" (reliable DC stays alive!)
            dcFast.readyState = "closed";
            dcFast.onclose();
            const modeAfterFastClose = state.transportMode;

            // 6. Optimistic Tiles Coloring painting (unpainted + takeoverTiles)
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_TILES,
              grid_size: 12,
              walls: Array.from({ length: 12 }, () => Array(12).fill(0)),
              start_tile: null,
              exit_tile: null,
              duration_sec: 120,
              countdown_sec: 0,
              settings: { takeover_tiles: true },
              initial_painted: [[3, 2, 1]], // owned by slot 1
              state: {
                remaining_sec: 120,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 2, y: 2, score: 1, escaped: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 140,
                events: [],
              },
            });
            setNowSec(12.0);
            sendMove("RIGHT", 12.0); // steps onto slot 1's tile (3,2) with takeover_tiles: true -> optimistically becomes slot 0!
            sendMove("RIGHT", 12.0); // steps onto unpainted (4,2) -> optimistically becomes slot 0!
            const optTiles32 = state.painted.get("3,2");
            const optTiles42 = state.painted.get("4,2");

            // Confirm untouched animation/timing constants
            return {
              relOpts,
              fastOpts,
              modeRelOnly,
              modeDualUdp,
              netHudUdp,
              ownedAfter2Moves,
              fastMoveCount: fastMovePkts.length,
              relMoveCount: relMovePkts.length,
              lastMovePkt: fastMovePkts[fastMovePkts.length - 1],
              optAlly45,
              optAlly55,
              ownedAfterLagUpdate,
              opt45ClearedOnConfirm,
              opt55StillPresent,
              fastShootCount,
              relShootPkt: relShootPkts[0],
              optLaserCountBeforeHost,
              optLaserCuesBeforeHost,
              laserCountAfterHostEcho,
              laserCuesAfterHostEcho,
              laserCountAfterRemote,
              perpShootPkt,
              wallBlockedExactShootPkt,
              farRayLaser,
              farRayShootPkt,
              emptyBeam8End,
              fastHasStateUpdate,
              ownedAfterIdle1TileResync,
              ownedOnKo,
              optSizeOnKo,
              ownedOnRevive,
              modeAfterFastClose,
              optTiles32,
              optTiles42,
              visGlideRate: VIS_GLIDE_RATE,
              camFollowLerp: CAMERA_FOLLOW_LERP,
              holdDelay: HOLD_MOVE_DELAY_SEC,
              holdInterval: HOLD_MOVE_INTERVAL_SEC,
              holdShootInterval: HOLD_SHOOT_INTERVAL_SEC,
            };
            """,
        )
        self.assertEqual(res["relOpts"], {"ordered": True})
        self.assertEqual(res["fastOpts"], {"ordered": False, "maxRetransmits": 0})
        self.assertEqual(res["modeRelOnly"], "P2P")
        self.assertEqual(res["modeDualUdp"], "P2P-UDP")
        self.assertEqual(res["netHudUdp"], "NET: --MS [P2P-UDP]")
        self.assertEqual(res["ownedAfter2Moves"], [5, 5])
        self.assertEqual(res["fastMoveCount"], 2)
        self.assertEqual(res["relMoveCount"], 0)
        self.assertEqual(res["lastMovePkt"], {"type": "MOVE_POS", "x": 5, "y": 5, "seq": 2, "steps": [[4, 5], [5, 5]]})
        self.assertTrue(res["optAlly45"])
        self.assertTrue(res["optAlly55"])
        self.assertEqual(res["ownedAfterLagUpdate"], [5, 5])
        self.assertTrue(res["opt45ClearedOnConfirm"])
        self.assertTrue(res["opt55StillPresent"])
        self.assertEqual(res["fastShootCount"], 0)
        self.assertEqual(res["relShootPkt"], {"type": "SHOOT", "direction": "RIGHT", "x": 5, "y": 5, "target_unit_id": 77})
        self.assertEqual(res["optLaserCountBeforeHost"], 1)
        self.assertEqual(res["optLaserCuesBeforeHost"], ["laser"])
        self.assertEqual(res["laserCountAfterHostEcho"], 1)
        self.assertEqual(res["laserCuesAfterHostEcho"], ["laser"])
        self.assertEqual(res["laserCountAfterRemote"], 2)
        self.assertEqual(res["perpShootPkt"], {"type": "SHOOT", "direction": "RIGHT", "x": 5, "y": 5})
        self.assertEqual(res["wallBlockedExactShootPkt"], {"type": "SHOOT", "direction": "RIGHT", "x": 5, "y": 5})
        self.assertEqual([res["farRayLaser"]["x1"], res["farRayLaser"]["y1"]], [12, 5])
        self.assertTrue(res["farRayLaser"]["hit"])
        self.assertEqual(res["farRayShootPkt"], {"type": "SHOOT", "direction": "RIGHT", "x": 5, "y": 5})
        self.assertEqual(res["emptyBeam8End"], [13, 5])
        self.assertFalse(res["fastHasStateUpdate"])
        self.assertEqual(res["ownedAfterIdle1TileResync"], [6, 5])
        self.assertEqual(res["ownedOnKo"], [2, 5])
        self.assertEqual(res["optSizeOnKo"], 0)
        self.assertEqual(res["ownedOnRevive"], [2, 6])
        self.assertEqual(res["modeAfterFastClose"], "P2P")
        self.assertEqual(res["optTiles32"], 0)
        self.assertEqual(res["optTiles42"], 0)
        self.assertEqual(res["visGlideRate"], 24)
        self.assertAlmostEqual(res["camFollowLerp"], 12.0, places=2)
        self.assertAlmostEqual(res["holdDelay"], 0.12, places=3)
        self.assertAlmostEqual(res["holdInterval"], 1.0 / 8.4, places=4)
        self.assertAlmostEqual(res["holdShootInterval"], 1.0 / 6.0, places=4)

    def test_stuck_direction_guards_focus_watchdog_modifiers_countdown_and_rapid_switching(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 30 }, () => Array(30).fill(0));
            applyUserSettings({ ...defaultUserSettings(), showGdTutorial: false }, true);
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-STK123" });

            const startGd = (cdSec = 0) => {
              handleGameStart({
                type: "GAME_START",
                gamemode: MODE_GROUND,
                grid_size: 30,
                walls,
                start_tile: null,
                exit_tile: null,
                duration_sec: 0,
                countdown_sec: cdSec,
                initial_painted: [],
                gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
                state: {
                  remaining_sec: 0,
                  elapsed_ms: 0,
                  countdown_sec: cdSec,
                  players: [{
                    player_id: "p1", username: "Tester", slot: 0, x: 15, y: 15,
                    hp: 100, lives: 2, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT",
                  }],
                  fruits: [],
                  waves_left: 0,
                  unpainted_left: 0,
                  events: [],
                  gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
                },
              });
            };

            const holdBoth = (t) => {
              setNowSec(t);
              dispatchWindowKey("KeyW", "w", false);
              dispatchWindowKey("Space", " ", false);
              dispatchWindowMouseDown(0, el.canvas);
            };

            // 1. visibilitychange (document.hidden = true) clears held move, space, and LMB
            setNowSec(10.0);
            startGd(0);
            holdBoth(10.0);
            dispatchVisibilityChange(true);
            const afterHidden = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };
            dispatchVisibilityChange(false);

            // 2. contextmenu clears held inputs
            holdBoth(11.0);
            dispatchWindowEvent("contextmenu");
            const afterContextMenu = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };

            // 3. pagehide & pointercancel clear held inputs
            holdBoth(12.0);
            dispatchWindowEvent("pagehide");
            const afterPageHide = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };

            holdBoth(13.0);
            dispatchWindowEvent("pointercancel");
            const afterPointerCancel = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };

            // 4. Live focus watchdog: document.hasFocus() === false inside processHeldInputs clears immediately
            holdBoth(14.0);
            sentPackets.length = 0;
            setDocumentFocus(false);
            setNowSec(14.5);
            processHeldInputs(14.5);
            const afterFocusLost = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
              pktsSent: sentPackets.length,
            };
            setDocumentFocus(true);

            // 5. Opening Settings modal clears held inputs, AND releasing KeyW while Settings is open ALWAYS removes it
            holdBoth(15.0);
            openSettingsModal("controls");
            const afterOpenSettings = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };
            // Simulate a residual held entry while Settings is open -> keyup must NOT be swallowed!
            state.heldMoveKeys.push({ code: "KeyW", dir: "UP" });
            state.spaceHeld = true;
            dispatchWindowKeyUp("KeyW", "w");
            dispatchWindowKeyUp("Space", " ");
            const afterKeyUpInSettings = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
            };
            closeSettingsModal(false);

            // 6. Fallback keyup matching by mapped dir / e.key (Shift/layout mismatch) & shootHeldCode after rebind
            setNowSec(16.0);
            dispatchWindowKey("KeyW", "w", false);
            dispatchWindowKeyUp("", "W", { shiftKey: true }); // code empty, uppercase key W -> removes UP!
            const afterShiftLayoutKeyUp = state.heldMoveKeys.length;

            // Shoot keybind rebind fallback via shootHeldCode
            setNowSec(16.5);
            dispatchWindowKey("Space", " ", false);
            userSettings.keybinds.shoot = "KeyE";
            dispatchWindowKeyUp("Space", " ");
            const spaceClearedAfterRebind = !state.spaceHeld;
            userSettings.keybinds.shoot = "Space";

            // 7. Player KO clears held inputs AND pressing W/Space while KO'd never pollutes held state
            holdBoth(17.0);
            applyStateUpdate({
              players: [{
                player_id: "p1", username: "Tester", slot: 0, x: 15, y: 15,
                hp: 0, lives: 1, knocked_out: true, reload_cd: 0, aim_dir: "RIGHT",
              }],
              events: [],
            }, false);
            const afterKoUpdate = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
              lmb: state.lmbHeld,
            };
            setNowSec(17.2);
            dispatchWindowKey("KeyW", "w", false);
            dispatchWindowKey("Space", " ", false);
            const afterKeysWhileKo = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
            };
            // Revive player
            applyStateUpdate({
              players: [{
                player_id: "p1", username: "Tester", slot: 0, x: 15, y: 15,
                hp: 100, lives: 1, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT",
              }],
              events: [],
            }, false);

            // 8. Modifier combos (Alt+KeyW, Ctrl+KeyD, Meta+KeyA, Ctrl+Space) NEVER enter held state,
            //    and pressing Alt while holding W clears held inputs
            setNowSec(18.0);
            dispatchWindowKey("KeyW", "w", false, { altKey: true });
            dispatchWindowKey("KeyD", "d", false, { ctrlKey: true });
            dispatchWindowKey("KeyA", "a", false, { metaKey: true });
            dispatchWindowKey("Space", " ", false, { ctrlKey: true });
            const afterModCombos = {
              moves: state.heldMoveKeys.length,
              space: state.spaceHeld,
            };
            dispatchWindowKey("KeyW", "w", false);
            const heldBeforeAlt = state.heldMoveKeys.length;
            dispatchWindowKey("AltLeft", "Alt", false, { altKey: true });
            const heldAfterAlt = state.heldMoveKeys.length;

            // 9. mousemove with buttons === 0 self-heals stuck lmbHeld (released outside window)
            setNowSec(19.0);
            dispatchWindowMouseDown(0, el.canvas);
            const lmbBeforeSelfHeal = state.lmbHeld;
            dispatchWindowMouseMove(100, 100, { buttons: 0 });
            const lmbAfterSelfHeal = state.lmbHeld;

            // 10. Holding W across 3-2-1 countdown end moves immediately on GO! (and releasing before GO sends 0)
            setNowSec(20.0);
            startGd(3);
            sentPackets.length = 0;
            setNowSec(22.5);
            dispatchWindowKey("KeyD", "d", false);
            dispatchWindowKeyUp("KeyD", "d"); // released during countdown -> must NOT stick
            setNowSec(22.95);
            dispatchWindowKey("KeyW", "w", false); // held across countdown end
            const movesDuringCd = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            setNowSec(23.0);
            applyStateUpdate({ countdown_sec: 0, events: [] }, false);
            processHeldInputs(23.0);
            const posOnGo = state.localOwnedPos.slice();
            const movesOnGo = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            dispatchWindowKeyUp("KeyW", "w");

            // 11. Rapid direction switch: W held -> D down -> D up -> W resumes cleanly at 0.12s / 1/8.4s
            setNowSec(30.0);
            startGd(0);
            sentPackets.length = 0;
            dispatchWindowKey("KeyW", "w", false); // (15, 14)
            setNowSec(30.05);
            dispatchWindowKey("KeyD", "d", false); // (16, 14), moveRepeatNextAt = 30.17
            setNowSec(30.08);
            dispatchWindowKeyUp("KeyD", "d");      // back to W!
            setNowSec(30.16);
            processHeldInputs(30.16);              // < 30.17 -> no step yet
            const switchBeforeDelay = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            setNowSec(30.17);
            processHeldInputs(30.17);              // (16, 13) W resumes!
            setNowSec(30.17 + 1 / 8.4);
            processHeldInputs(30.17 + 1 / 8.4);    // (16, 12) W continues at 8.4/s!
            const switchTrail = sentPackets.filter((p) => p.type === "MOVE_POS").map((p) => [p.x, p.y]);
            dispatchWindowKeyUp("KeyW", "w");

            // 12. Rapid 8.4/s continuous holding keeps MOVE_POS steps <= 16 cap
            let tHold = 32.0;
            setNowSec(tHold);
            dispatchWindowKey("KeyD", "d", false);
            tHold += 0.12;
            setNowSec(tHold);
            processHeldInputs(tHold);
            for (let i = 0; i < 10; i++) {
              tHold += 1 / 8.4;
              setNowSec(tHold);
              processHeldInputs(tHold);
            }
            const lastRapidPkt = sentPackets.filter((p) => p.type === "MOVE_POS").slice(-1)[0];
            dispatchWindowKeyUp("KeyD", "d");

            // 13. Ground Defense: holding KeyD while tapping/releasing ArrowRight (aim) keeps KeyD held!
            setNowSec(40.0);
            startGd(0);
            sentPackets.length = 0;
            dispatchWindowKey("KeyD", "d", false);
            dispatchWindowKey("ArrowRight", "ArrowRight", false);
            dispatchWindowKeyUp("ArrowRight", "ArrowRight");
            const heldAfterArrowAimUp = state.heldMoveKeys.map((k) => k.code);
            dispatchWindowKeyUp("KeyD", "d");

            // 14. 60 Hz drift-compensated hold-move averages ~8.3-8.4 tiles/s (not quantized down to 7.5/s!)
            const wallsWide = Array.from({ length: 60 }, () => Array(60).fill(0));
            handleGameStart({
              type: "GAME_START",
              gamemode: MODE_GROUND,
              grid_size: 60,
              walls: wallsWide,
              start_tile: null,
              exit_tile: null,
              duration_sec: 0,
              countdown_sec: 0,
              initial_painted: [],
              gd_init: { difficulty: "MEDIUM", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                countdown_sec: 0,
                players: [{
                  player_id: "p1", username: "Tester", slot: 0, x: 1, y: 1,
                  hp: 100, lives: 2, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT",
                }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            sentPackets.length = 0;
            setNowSec(50.0);
            dispatchWindowKey("KeyD", "d", false); // initial step at t=50.0
            const holdStartSec = 50.12;
            let t60 = 50.0;
            const simDurationSec = 5.0; // measure steps during [50.12, 55.12]
            const stepsBeforeWindow = sentPackets.filter((p) => p.type === "MOVE_POS").length;
            while (t60 < holdStartSec + simDurationSec - 1e-9) {
              t60 += 1 / 60;
              setNowSec(t60);
              processHeldInputs(t60);
            }
            const sustainedSteps60Hz = sentPackets.filter((p) => p.type === "MOVE_POS").length - stepsBeforeWindow;
            const sustainedRate60Hz = sustainedSteps60Hz / simDurationSec;
            dispatchWindowKeyUp("KeyD", "d");

            // 15. Rebinding shoot to ControlLeft fires without canceling held movement!
            userSettings.keybinds.shoot = "ControlLeft";
            setNowSec(60.0);
            sentPackets.length = 0;
            dispatchWindowKey("KeyW", "w", false);
            dispatchWindowKey("ControlLeft", "Control", false, { ctrlKey: true });
            const ctrlShootFired = sentPackets.filter((p) => p.type === "SHOOT").length;
            const heldAfterCtrlShoot = state.heldMoveKeys.map((k) => k.code);
            dispatchWindowKeyUp("ControlLeft", "Control");
            dispatchWindowKeyUp("KeyW", "w");
            userSettings.keybinds.shoot = "Space";

            // 16. Ctrl+C in LOBBY still triggers btnCopyCode click cleanly
            let copyClicked = false;
            el.btnCopyCode.addEventListener("click", () => { copyClicked = true; });
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-STK123",
              players: [{ player_id: "p1", username: "Tester", slot: 0, is_host: true }],
              settings: defaultSettings(),
              dev_mode: false,
            });
            dispatchWindowKey("KeyC", "c", false, { ctrlKey: true });

            return {
              afterHidden,
              afterContextMenu,
              afterPageHide,
              afterPointerCancel,
              afterFocusLost,
              afterOpenSettings,
              afterKeyUpInSettings,
              afterShiftLayoutKeyUp,
              spaceClearedAfterRebind,
              afterKoUpdate,
              afterKeysWhileKo,
              afterModCombos,
              heldBeforeAlt,
              heldAfterAlt,
              lmbBeforeSelfHeal,
              lmbAfterSelfHeal,
              movesDuringCd,
              posOnGo,
              movesOnGo,
              switchBeforeDelay,
              switchTrail,
              rapidStepsLen: lastRapidPkt.steps.length,
              rapidPos: [lastRapidPkt.x, lastRapidPkt.y],
              heldAfterArrowAimUp,
              sustainedRate60Hz,
              ctrlShootFired,
              heldAfterCtrlShoot,
              copyClicked,
            };
            """,
        )
        zero_state = {"moves": 0, "space": False, "lmb": False}
        self.assertEqual(res["afterHidden"], zero_state)
        self.assertEqual(res["afterContextMenu"], zero_state)
        self.assertEqual(res["afterPageHide"], zero_state)
        self.assertEqual(res["afterPointerCancel"], zero_state)
        self.assertEqual(res["afterFocusLost"], {"moves": 0, "space": False, "lmb": False, "pktsSent": 0})
        self.assertEqual(res["afterOpenSettings"], zero_state)
        self.assertEqual(res["afterKeyUpInSettings"], {"moves": 0, "space": False})
        self.assertEqual(res["afterShiftLayoutKeyUp"], 0)
        self.assertTrue(res["spaceClearedAfterRebind"])
        self.assertEqual(res["afterKoUpdate"], zero_state)
        self.assertEqual(res["afterKeysWhileKo"], {"moves": 0, "space": False})
        self.assertEqual(res["afterModCombos"], {"moves": 0, "space": False})
        self.assertEqual(res["heldBeforeAlt"], 1)
        self.assertEqual(res["heldAfterAlt"], 0)
        self.assertTrue(res["lmbBeforeSelfHeal"])
        self.assertFalse(res["lmbAfterSelfHeal"])
        self.assertEqual(res["movesDuringCd"], 0)
        self.assertEqual(res["movesOnGo"], 1)
        self.assertEqual(res["posOnGo"], [15, 14])
        self.assertEqual(res["switchBeforeDelay"], 2)
        self.assertEqual(res["switchTrail"], [[15, 14], [16, 14], [16, 13], [16, 12]])
        self.assertLessEqual(res["rapidStepsLen"], 16)
        self.assertEqual(res["rapidPos"], [28, 12])
        self.assertEqual(res["heldAfterArrowAimUp"], ["KeyD"])
        self.assertGreaterEqual(res["sustainedRate60Hz"], 8.2)
        self.assertLessEqual(res["sustainedRate60Hz"], 8.6)
        self.assertEqual(res["ctrlShootFired"], 1)
        self.assertEqual(res["heldAfterCtrlShoot"], ["KeyW"])
        self.assertTrue(res["copyClicked"])

    def test_gd_damage_hit_flash_and_low_hp_creeping_vignette(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            applyUserSettings({ ...defaultUserSettings(), showGdTutorial: false }, true);
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-HIT123" });

            const startGd = (hp = 100) => {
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
                  countdown_sec: 0,
                  players: [{
                    player_id: "p1", username: "Cmdr", slot: 0, x: 5, y: 5,
                    hp, lives: 2, knocked_out: false, reload_cd: 0, aim_dir: "RIGHT",
                  }],
                  fruits: [],
                  waves_left: 0,
                  unpainted_left: 0,
                  events: [],
                  gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
                },
              });
            };

            // 1. Healthy start (100% HP): zero flash, zero low-HP creep, overlay hidden
            setNowSec(10.0);
            startGd(100);
            renderGdHitOverlay(10000);
            const initOverlay = { ...state.gdLastOverlayState, hidden: el.gdHitOverlay.classList.contains("hidden") };

            // 2. Light hit (-10 HP: 100 -> 90) triggers scaled hit flash with exact 50/25/590ms envelope
            setNowSec(11.0);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 5, y: 5, hp: 90, lives: 2, knocked_out: false }],
              events: [],
            }, false);
            const lightPeak = state.gdHitFlashAnim ? state.gdHitFlashAnim.peakAlpha : 0;
            const lightAt25ms = sampleGdHitFlashAlpha(11025);  // mid fade-in
            const lightAt50ms = sampleGdHitFlashAlpha(11050);  // start hold
            const lightAt70ms = sampleGdHitFlashAlpha(11070);  // during hold (50+25=75ms)
            const lightAt370ms = sampleGdHitFlashAlpha(11370); // mid fade-out
            const lightAt665ms = sampleGdHitFlashAlpha(11665); // end of 50+25+590=665ms

            // 3. Heavy hit (-30 HP: 90 -> 60) scales stronger than light hit
            setNowSec(12.0);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 5, y: 5, hp: 60, lives: 2, knocked_out: false }],
              events: [],
            }, false);
            const heavyPeak = state.gdHitFlashAnim ? state.gdHitFlashAnim.peakAlpha : 0;
            renderGdHitOverlay(12060);
            const heavyVisibleDuringHold = !el.gdHitOverlay.classList.contains("hidden");

            // 4. Rapid hit mid-flash (t=12.10s, -10 HP: 60 -> 50) refreshes & boosts smoothly without dipping
            const alphaBeforeRapid = sampleGdHitFlashAlpha(12100);
            setNowSec(12.10);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 5, y: 5, hp: 50, lives: 2, knocked_out: false }],
              events: [],
            }, false);
            const rapidStartAlpha = state.gdHitFlashAnim ? state.gdHitFlashAnim.startAlpha : 0;
            const rapidPeakAlpha = state.gdHitFlashAnim ? state.gdHitFlashAnim.peakAlpha : 0;

            // 5. Low-HP creep: 0 at 49%+, active below 49%, approaches 0.81 opacity & 52% spread near 0%, ZERO heartbeat pulse
            const creepAt49 = sampleGdLowHpCreep(49, false);
            const creepAt30 = sampleGdLowHpCreep(30, false);
            const creepAt10 = sampleGdLowHpCreep(10, false);
            const creepNearZero = sampleGdLowHpCreep(0.01, false);
            const creepWhenKo = sampleGdLowHpCreep(10, true);

            // Verify steady across time (zero pulse), GPU CSS opacity + scale transform, and zero redundant DOM writes at steady HP!
            state.gdHitFlashAnim = null;
            state.gdDisplayHp.set("p1", 15);
            state.gamePlayers[0].hp = 15;
            renderGdHitOverlay(20000);
            const lowHpCssOpacity = Number(el.gdLowHpLayer.style.opacity);
            const lowHpCssTransform = String(el.gdLowHpLayer.style.transform || "");
            const steadyT1 = { ...state.gdLastOverlayState, hidden: el.gdHitOverlay.classList.contains("hidden") };

            // Track DOM style writes on steady second frame (must be 0 writes when delta < 0.005!)
            let steadyOpacityWrites = 0;
            const origLowStyle = el.gdLowHpLayer.style;
            el.gdLowHpLayer.style = new Proxy(origLowStyle, {
              set(target, prop, val) {
                if (prop === "opacity" || prop === "transform") steadyOpacityWrites += 1;
                target[prop] = val;
                return true;
              },
            });
            renderGdHitOverlay(20500);
            el.gdLowHpLayer.style = origLowStyle;
            const steadyT2 = { ...state.gdLastOverlayState, hidden: el.gdHitOverlay.classList.contains("hidden") };

            // Verify critical HP (2%) creeps transform closer to scale(1.000) than mild low HP (40%)
            state.gdDisplayHp.set("p1", 40);
            renderGdHitOverlay(20600);
            const scaleAt40 = state.gdLastOverlayState.creepScale;
            state.gdDisplayHp.set("p1", 2);
            renderGdHitOverlay(20700);
            const scaleAt2 = state.gdLastOverlayState.creepScale;

            // Verify hit flash updates #gd-hit-flash-layer opacity directly without any Canvas2D drawGdVignettePass!
            const canvasDrawRemoved = typeof drawGdVignettePass === "undefined";
            triggerGdHitFlash(25, 20800);
            renderGdHitOverlay(20855);
            const hitLayerCssOpacity = Number(el.gdHitFlashLayer.style.opacity);
            state.gdHitFlashAnim = null;

            // Healing back above 49% eases/clears creep cleanly to 0 and hides overlay
            state.gdDisplayHp.set("p1", 75);
            state.gamePlayers[0].hp = 75;
            renderGdHitOverlay(21000);
            const afterHeal = {
              ...state.gdLastOverlayState,
              hidden: el.gdHitOverlay.classList.contains("hidden"),
              lowOp: el.gdLowHpLayer.style.opacity,
              hitOp: el.gdHitFlashLayer.style.opacity,
            };

            // 6. Clears cleanly on KO, GAME_OVER, GAME_START, LOBBY_STATE, and cleanupConnection
            state.gdDisplayHp.set("p1", 12);
            state.gamePlayers[0].hp = 12;
            triggerGdHitFlash(25, 22000);
            renderGdHitOverlay(22050);
            const visibleBeforeKo = !el.gdHitOverlay.classList.contains("hidden");
            setNowSec(22.1);
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, x: 5, y: 5, hp: 0, lives: 1, knocked_out: true }],
              events: [],
            }, false);
            const afterKoCleared = state.gdHitFlashAnim === null && el.gdHitOverlay.classList.contains("hidden");

            // Revive & re-trigger before GAME_OVER
            startGd(20);
            triggerGdHitFlash(20, 23000);
            renderGdHitOverlay(23050);
            handleGameOver({
              type: "GAME_OVER",
              gamemode: MODE_GROUND,
              reason: "ALLY_VICTORY",
              winner: "ALLY",
              duration_sec: 90,
              leaderboard: [],
            });
            const afterGameOverCleared = state.gdHitFlashAnim === null && el.gdHitOverlay.classList.contains("hidden");

            // Re-trigger before LOBBY_STATE
            startGd(20);
            triggerGdHitFlash(20, 24000);
            renderGdHitOverlay(24050);
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-HIT123",
              players: [{ player_id: "p1", username: "Cmdr", slot: 0, is_host: true }],
              settings: defaultSettings(),
              dev_mode: false,
            });
            const afterLobbyCleared = state.gdHitFlashAnim === null && el.gdHitOverlay.classList.contains("hidden");

            return {
              hitCfg: GD_HIT_FLASH_CONFIG,
              creepCfg: GD_LOW_HP_CREEP_CONFIG,
              initOverlay,
              lightPeak,
              lightAt25ms,
              lightAt50ms,
              lightAt70ms,
              lightAt370ms,
              lightAt665ms,
              heavyPeak,
              heavyVisibleDuringHold,
              alphaBeforeRapid,
              rapidStartAlpha,
              rapidPeakAlpha,
              creepAt49,
              creepAt30,
              creepAt10,
              creepNearZero,
              creepWhenKo,
              steadyT1,
              steadyT2,
              lowHpCssOpacity,
              lowHpCssTransform,
              steadyOpacityWrites,
              scaleAt40,
              scaleAt2,
              canvasDrawRemoved,
              hitLayerCssOpacity,
              afterHeal,
              visibleBeforeKo,
              afterKoCleared,
              afterGameOverCleared,
              afterLobbyCleared,
            };
            """,
        )
        # Exact user-approved preset constants
        self.assertEqual(res["hitCfg"]["style"], "edge_vignette")
        self.assertEqual(res["hitCfg"]["color"], "#ef4444")
        self.assertAlmostEqual(res["hitCfg"]["peakOpacity"], 0.43, places=3)
        self.assertEqual(res["hitCfg"]["fadeInMs"], 50)
        self.assertEqual(res["hitCfg"]["holdMs"], 25)
        self.assertEqual(res["hitCfg"]["fadeOutMs"], 590)
        self.assertEqual(res["hitCfg"]["edgeSpreadPct"], 23)
        self.assertTrue(res["hitCfg"]["scaleWithDamage"])

        self.assertTrue(res["creepCfg"]["enabled"])
        self.assertEqual(res["creepCfg"]["startThresholdPct"], 49)
        self.assertAlmostEqual(res["creepCfg"]["maxOpacity"], 0.81, places=3)
        self.assertEqual(res["creepCfg"]["creepSpreadPct"], 52)
        self.assertFalse(res["creepCfg"]["heartbeatPulse"])
        self.assertAlmostEqual(res["creepCfg"]["pulseSpeedHz"], 0.5, places=2)
        self.assertEqual(res["creepCfg"]["pulseStrength"], 0)

        # Healthy idle state
        self.assertEqual(res["initOverlay"]["hitAlpha"], 0)
        self.assertEqual(res["initOverlay"]["creepAlpha"], 0)
        self.assertTrue(res["initOverlay"]["hidden"])

        # Hit flash 50/25/590ms envelope & damage scaling
        self.assertGreater(res["lightPeak"], 0.25)
        self.assertGreater(res["lightAt25ms"], 0.0)
        self.assertLess(res["lightAt25ms"], res["lightPeak"])
        self.assertAlmostEqual(res["lightAt50ms"], res["lightPeak"], places=4)
        self.assertAlmostEqual(res["lightAt70ms"], res["lightPeak"], places=4)
        self.assertGreater(res["lightAt370ms"], 0.0)
        self.assertLess(res["lightAt370ms"], res["lightPeak"])
        self.assertEqual(res["lightAt665ms"], 0)
        self.assertGreater(res["heavyPeak"], res["lightPeak"])
        self.assertTrue(res["heavyVisibleDuringHold"])

        # Rapid hit refreshes/boosts without dipping
        self.assertAlmostEqual(res["rapidStartAlpha"], res["alphaBeforeRapid"], places=4)
        self.assertGreater(res["rapidPeakAlpha"], res["alphaBeforeRapid"])

        # Low-HP creep progression, exact bounds, zero heartbeat pulse, heal fade-out
        self.assertEqual(res["creepAt49"]["alpha"], 0)
        self.assertGreater(res["creepAt30"]["alpha"], 0)
        self.assertGreater(res["creepAt10"]["alpha"], res["creepAt30"]["alpha"])
        self.assertGreater(res["creepAt10"]["spreadFrac"], res["creepAt30"]["spreadFrac"])
        self.assertAlmostEqual(res["creepNearZero"]["alpha"], 0.81, places=2)
        self.assertAlmostEqual(res["creepNearZero"]["spreadFrac"], 0.52, places=2)
        self.assertEqual(res["creepWhenKo"]["alpha"], 0)
        self.assertFalse(res["steadyT1"]["hidden"])
        self.assertAlmostEqual(res["steadyT1"]["creepAlpha"], res["steadyT2"]["creepAlpha"], places=6)
        self.assertAlmostEqual(res["lowHpCssOpacity"], res["steadyT1"]["creepAlpha"], places=2)
        self.assertTrue(res["lowHpCssTransform"].startswith("scale("))
        self.assertEqual(res["steadyOpacityWrites"], 0)
        self.assertGreater(res["scaleAt40"], res["scaleAt2"])
        self.assertLessEqual(res["scaleAt2"], 1.02)
        self.assertTrue(res["canvasDrawRemoved"])
        self.assertGreater(res["hitLayerCssOpacity"], 0.35)
        self.assertEqual(res["afterHeal"]["creepAlpha"], 0)
        self.assertTrue(res["afterHeal"]["hidden"])
        self.assertEqual(res["afterHeal"]["lowOp"], "0")
        self.assertEqual(res["afterHeal"]["hitOp"], "0")

        # Clean clears on KO / GAME_OVER / LOBBY_STATE
        self.assertTrue(res["visibleBeforeKo"])
        self.assertTrue(res["afterKoCleared"])
        self.assertTrue(res["afterGameOverCleared"])
        self.assertTrue(res["afterLobbyCleared"])

        # GPU-composited CSS overlay layering checks (zero <canvas> vignette, pointer-events: none, z-index: 30)
        self.assertIn('<div id="gd-hit-overlay"', self.html)
        self.assertIn('id="gd-low-hp-layer"', self.html)
        self.assertIn('id="gd-hit-flash-layer"', self.html)
        self.assertNotIn('<canvas id="gd-hit-overlay"', self.html)
        self.assertRegex(self.html, r"\.gd-hit-overlay\s*\{[^}]*pointer-events:\s*none;[^}]*z-index:\s*30;")
        self.assertRegex(self.html, r"\.gd-low-hp-layer\s*\{[^}]*will-change:\s*opacity,\s*transform;")
        self.assertRegex(self.html, r"\.gd-hit-flash-layer\s*\{[^}]*will-change:\s*opacity;")

    def test_connection_and_multi_game_hardening(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const origSetInterval = globalThis.setInterval;
            const origClearInterval = globalThis.clearInterval;
            const origSetTimeout = globalThis.setTimeout;
            const origClearTimeout = globalThis.clearTimeout;
            const intervals = new Map();
            const timeouts = new Map();
            let fakeTimerId = 100;

            globalThis.setInterval = (fn, ms) => {
              const id = fakeTimerId++;
              intervals.set(id, { fn, ms });
              return id;
            };
            globalThis.clearInterval = (id) => { intervals.delete(id); };
            globalThis.setTimeout = (fn, ms) => {
              const id = fakeTimerId++;
              timeouts.set(id, { fn, ms });
              return id;
            };
            globalThis.clearTimeout = (id) => { timeouts.delete(id); };

            const dcSent = [];
            const fastDcSent = [];
            class FakeRTCPeerConnection {
              constructor() {
                this.connectionState = "new";
                this.closed = false;
                this.channels = [];
              }
              createDataChannel(label) {
                const dc = {
                  label,
                  readyState: "connecting",
                  send(raw) {
                    if (label === "maze-fast") fastDcSent.push(JSON.parse(raw));
                    else dcSent.push(JSON.parse(raw));
                  },
                  close() { this.readyState = "closed"; },
                };
                this.channels.push(dc);
                return dc;
              }
              async createOffer() { return { type: "offer", sdp: "v=0" }; }
              async setLocalDescription() {}
              close() { this.closed = true; this.connectionState = "closed"; }
            }
            globalThis.RTCPeerConnection = FakeRTCPeerConnection;

            // 1. 25s WS-only keepalive fires on WS even while WebRTC P2P is open, and clears on cleanupConnection
            state.isLoopbackConn = false;
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB2-HRD123", webrtc: true });
            const pc = state.rtcPc;
            const dcRel = state.rtcDc;
            const dcFast = state.rtcFastDc;
            dcRel.readyState = "open";
            dcFast.readyState = "open";
            pc.connectionState = "connected";
            dcRel.onopen();
            dcFast.onopen();

            const keepaliveEntry = intervals.get(state.wsKeepaliveTimer);
            const keepaliveMs = keepaliveEntry ? keepaliveEntry.ms : null;
            sentPackets.length = 0;
            dcSent.length = 0;
            fastDcSent.length = 0;
            setNowSec(25.0);
            keepaliveEntry.fn();
            const keepaliveWsPkts = sentPackets.slice();
            const keepaliveDcCount = dcSent.length + fastDcSent.length;

            // 2. WebRTC "disconnected" immediately routes sendPacket() over WS (no DC black-hole) + 2500ms teardown timer
            sentPackets.length = 0;
            dcSent.length = 0;
            fastDcSent.length = 0;
            pc.connectionState = "disconnected";
            pc.onconnectionstatechange();
            const modeWhileDisconnected = state.transportMode;
            const disconnectTimerMs = timeouts.get(state.rtcDisconnectTimer) ? timeouts.get(state.rtcDisconnectTimer).ms : null;

            sendPacket({ type: "MOVE_POS", x: 3, y: 3, seq: 1, steps: [[3, 3]] });
            sendPacket({ type: "SHOOT", direction: "RIGHT", x: 3, y: 3 });
            const wsCountWhileRtcDisconnected = sentPackets.length;
            const dcCountWhileRtcDisconnected = dcSent.length + fastDcSent.length;

            // Recovery to "connected" before 2.5s cancels teardown timer cleanly
            pc.connectionState = "connected";
            pc.onconnectionstatechange();
            const timerClearedOnRecovery = state.rtcDisconnectTimer === null && !pc.closed;
            const modeAfterRecovery = state.transportMode;

            // Staying "disconnected" for 2.5s triggers teardownRtc()
            pc.connectionState = "disconnected";
            pc.onconnectionstatechange();
            const tdTimer = timeouts.get(state.rtcDisconnectTimer);
            tdTimer.fn();
            const pcClosedAfter2500ms = pc.closed && state.rtcPc === null;

            // 3. Stale match_id & non-GAME screen gate for STATE_UPDATE
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            const makeStart = (matchId, x0 = 2) => ({
              type: "GAME_START",
              match_id: matchId,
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
                match_id: matchId,
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p1", username: "Host", slot: 0, x: x0, y: 2, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            handleGameStart(makeStart(2, 2));
            const activeMatchIdSet = state.activeMatchId;
            // Stale match_id=1 update MUST be ignored
            applyStateUpdate({
              match_id: 1,
              players: [{ player_id: "p1", username: "Host", slot: 0, x: 9, y: 9, hp: 10, lives: 1, knocked_out: false }],
              events: [],
            }, false);
            const hpAfterStaleMatchId = state.gamePlayers[0].hp;
            // Matching match_id=2 update applies cleanly
            applyStateUpdate({
              match_id: 2,
              players: [{ player_id: "p1", username: "Host", slot: 0, x: 2, y: 2, hp: 80, lives: 2, knocked_out: false }],
              events: [],
            }, false);
            const hpAfterValidMatchId = state.gamePlayers[0].hp;

            // Non-GAME screen (LEADERBOARD / LOBBY) rejects STATE_UPDATE
            handleGameOver({ type: "GAME_OVER", gamemode: MODE_GROUND, reason: "ALLY_VICTORY", winner: "ALLY", duration_sec: 10, leaderboard: [] });
            const activeMatchIdAfterGameOver = state.activeMatchId;
            applyStateUpdate({
              players: [{ player_id: "p1", username: "Host", slot: 0, x: 7, y: 7, hp: 5, lives: 0, knocked_out: true }],
              events: [],
            }, false);
            const hpIgnoredOffGameScreen = state.gamePlayers[0].hp;

            // 4. 7-9 player TILES_COLORING start disabled + host gamemode switch guard
            const sevenPlayers = Array.from({ length: 7 }, (_, i) => ({
              player_id: `p${i + 1}`, username: `P${i + 1}`, slot: i, is_host: i === 0,
            }));
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-HRD123",
              players: sevenPlayers,
              settings: { ...defaultSettings(), gamemode: MODE_TILES },
              dev_mode: false,
            }, true);
            const tiles7StartDisabled = el.btnStartMatch.disabled;

            // Switch to 7-player ESCAPE_MASTER (cap 9) -> Start enabled; attempting to switch back to TILES (cap 6) blocked with toast!
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-HRD123",
              players: sevenPlayers,
              settings: { ...defaultSettings(), gamemode: MODE_ESCAPE },
              dev_mode: false,
            });
            const escape7StartDisabled = el.btnStartMatch.disabled;
            sentPackets.length = 0;
            el.toast.textContent = "";
            sendLobbySettingsUpdate({ gamemode: MODE_TILES });
            const blockedTilesSwitchGamemode = state.lobbySettings.gamemode;
            const blockedTilesSwitchPkts = sentPackets.length;
            const blockedTilesSwitchToast = el.toast.textContent;

            // 5. btnRevive 500ms debounce + outgoing 80/s rate guard (drops AIM spam, NEVER drops reliable SHOOT/REVIVE)
            handleGameStart(makeStart(3, 4));
            state.gamePlayers[0].knocked_out = true;
            state.gamePlayers[0].lives = 2;
            renderHud();
            sentPackets.length = 0;
            el.btnRevive.click();
            const reviveDisabledImmediately = el.btnRevive.disabled;
            el.btnRevive.click(); // debounced!
            const reviveSentCount = sentPackets.filter((p) => p.type === "REVIVE").length;
            const reviveTimer = timeouts.get(state.reviveDebounceTimer);
            const reviveDebounceMs = reviveTimer ? reviveTimer.ms : null;
            if (reviveTimer) reviveTimer.fn();
            const reviveReenabledAfter500ms = !el.btnRevive.disabled;

            // Exhaust 80/s budget with 100 AIM packets at same timestamp -> AIM drops after 80, but SHOOT still succeeds!
            setNowSec(40.0);
            state.outBudgetTokens = OUTGOING_RATE_LIMIT_PER_SEC;
            state.outBudgetLastMs = 40000;
            sentPackets.length = 0;
            let aimAccepted = 0;
            for (let i = 0; i < 100; i++) {
              if (sendPacket({ type: "AIM", direction: i % 2 === 0 ? "LEFT" : "RIGHT" })) aimAccepted += 1;
            }
            const shootAfterExhaustedBudget = sendPacket({ type: "SHOOT", direction: "RIGHT", x: 4, y: 2 });

            // 6. handleIncomingRawFrame & startGameLoop tick() fault isolation
            const origErr = console.error;
            const loggedErrors = [];
            console.error = (...args) => { loggedErrors.push(args.map(String).join(" ")); };

            // Throwing inside handleServerPacket via raw frame does not crash caller
            const savedApplyLobby = applyLobbyState;
            let rawFrameSurvived = true;
            try {
              // Corrupt lobbySettings getter or throw from a packet handler path
              const origPlayers = state.lobbyPlayers;
              handleIncomingRawFrame(JSON.stringify({ type: "GAME_START", grid_size: 10, walls: Array.from({ length: 10 }, () => Array(10).fill(0)) }));
              // Also force an explicit throw in renderDevConsole during PONG
              const origRenderDev = renderDevConsole;
              renderDevConsole = () => { throw new Error("boom-pkt"); };
              handleIncomingRawFrame(JSON.stringify({ type: "PONG", t: 39990 }));
              renderDevConsole = origRenderDev;
              state.lobbyPlayers = origPlayers;
            } catch (e) {
              rawFrameSurvived = false;
            }

            // Throwing inside drawMazeFrame during tick() STILL schedules next requestAnimationFrame in finally!
            handleGameStart(makeStart(4, 4));
            const rafBeforeFault = state.rafId;
            const origDraw = drawMazeFrame;
            drawMazeFrame = () => { throw new Error("boom-frame"); };
            let tickSurvived = true;
            try {
              lastRafCallback();
            } catch (e) {
              tickSurvived = false;
            }
            drawMazeFrame = origDraw;
            const rafAfterFault = state.rafId;

            console.error = origErr;

            // Cleanup clears wsKeepaliveTimer and activeMatchId
            const keepaliveIdBeforeCleanup = state.wsKeepaliveTimer;
            cleanupConnection();
            const keepaliveClearedOnCleanup = state.wsKeepaliveTimer === null && !intervals.has(keepaliveIdBeforeCleanup);
            const activeMatchIdClearedOnCleanup = state.activeMatchId === 0;

            globalThis.setInterval = origSetInterval;
            globalThis.clearInterval = origClearInterval;
            globalThis.setTimeout = origSetTimeout;
            globalThis.clearTimeout = origClearTimeout;

            return {
              keepaliveMs,
              keepaliveWsPkts,
              keepaliveDcCount,
              modeWhileDisconnected,
              disconnectTimerMs,
              wsCountWhileRtcDisconnected,
              dcCountWhileRtcDisconnected,
              timerClearedOnRecovery,
              modeAfterRecovery,
              pcClosedAfter2500ms,
              activeMatchIdSet,
              hpAfterStaleMatchId,
              hpAfterValidMatchId,
              activeMatchIdAfterGameOver,
              hpIgnoredOffGameScreen,
              tiles7StartDisabled,
              escape7StartDisabled,
              blockedTilesSwitchGamemode,
              blockedTilesSwitchPkts,
              blockedTilesSwitchToast,
              reviveDisabledImmediately,
              reviveSentCount,
              reviveDebounceMs,
              reviveReenabledAfter500ms,
              aimAccepted,
              shootAfterExhaustedBudget,
              rawFrameSurvived,
              tickSurvived,
              rafAdvancedAfterFault: rafAfterFault > rafBeforeFault,
              loggedErrorCount: loggedErrors.length,
              keepaliveClearedOnCleanup,
              activeMatchIdClearedOnCleanup,
            };
            """,
        )
        self.assertEqual(res["keepaliveMs"], 25000)
        self.assertEqual(len(res["keepaliveWsPkts"]), 1)
        self.assertEqual(res["keepaliveWsPkts"][0]["type"], "PING")
        self.assertTrue(res["keepaliveWsPkts"][0]["ws_keepalive"])
        self.assertEqual(res["keepaliveDcCount"], 0)

        self.assertEqual(res["modeWhileDisconnected"], "RELAY")
        self.assertEqual(res["disconnectTimerMs"], 2500)
        self.assertEqual(res["wsCountWhileRtcDisconnected"], 2)
        self.assertEqual(res["dcCountWhileRtcDisconnected"], 0)
        self.assertTrue(res["timerClearedOnRecovery"])
        self.assertEqual(res["modeAfterRecovery"], "P2P-UDP")
        self.assertTrue(res["pcClosedAfter2500ms"])

        self.assertEqual(res["activeMatchIdSet"], 2)
        self.assertEqual(res["hpAfterStaleMatchId"], 100)
        self.assertEqual(res["hpAfterValidMatchId"], 80)
        self.assertEqual(res["activeMatchIdAfterGameOver"], 0)
        self.assertEqual(res["hpIgnoredOffGameScreen"], 80)

        self.assertTrue(res["tiles7StartDisabled"])
        self.assertFalse(res["escape7StartDisabled"])
        self.assertEqual(res["blockedTilesSwitchGamemode"], protocol.MODE_ESCAPE)
        self.assertEqual(res["blockedTilesSwitchPkts"], 0)
        self.assertIn("6 players", res["blockedTilesSwitchToast"])

        self.assertTrue(res["reviveDisabledImmediately"])
        self.assertEqual(res["reviveSentCount"], 1)
        self.assertEqual(res["reviveDebounceMs"], 500)
        self.assertTrue(res["reviveReenabledAfter500ms"])
        self.assertEqual(res["aimAccepted"], 80)
        self.assertTrue(res["shootAfterExhaustedBudget"])

        self.assertTrue(res["rawFrameSurvived"])
        self.assertTrue(res["tickSurvived"])
        self.assertTrue(res["rafAdvancedAfterFault"])
        self.assertGreaterEqual(res["loggedErrorCount"], 2)
        self.assertTrue(res["keepaliveClearedOnCleanup"])
        self.assertTrue(res["activeMatchIdClearedOnCleanup"])

    def test_phase_b_timelapse_victory_flood_gif_and_individual_return_to_lobby(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 10 }, () => Array(10).fill(0));
            applyUserSettings({ ...defaultUserSettings(), showGdTutorial: false }, true);
            handleServerPacket({ type: "WELCOME", player_id: "p2", is_host: false, room_code: "MB2-TL1234" });

            // 1. Start GD match -> records initial t=0 snapshot; then 1.0s interval snapshots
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
              gd_init: {
                difficulty: "MEDIUM",
                pois: [
                  { id: 0, x: 1, y: 5, radius: 1, owner: "ALLY", hp: 100 },
                  { id: 1, x: 8, y: 5, radius: 1, owner: "ENEMY", hp: 100 },
                ],
                ally_tiles: [[2, 5]],
                enemy_tiles: [[7, 5]],
              },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p2", username: "Guest", slot: 1, x: 1, y: 5, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [{ id: 0, x: 1, y: 5, radius: 1, owner: "ALLY", hp: 100 }, { id: 1, x: 8, y: 5, radius: 1, owner: "ENEMY", hp: 100 }], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            const snapsAfterStart = state.timelapseSnapshots.length;

            // Update at +0.5s (< 1.0s interval) -> no new snapshot yet
            setNowSec(10.5);
            applyStateUpdate({ elapsed_ms: 500, gd: { ally_added: [[3, 5]] }, events: [] }, false);
            const snapsAtHalfSec = state.timelapseSnapshots.length;

            // Update at +1.0s -> records 2nd snapshot; +2.0s -> records 3rd snapshot
            setNowSec(11.0);
            applyStateUpdate({ elapsed_ms: 1000, gd: { ally_added: [[4, 5]] }, events: [] }, false);
            setNowSec(12.0);
            applyStateUpdate({ elapsed_ms: 2000, gd: { ally_added: [[5, 5]] }, events: [] }, false);
            const snapsAt2Sec = state.timelapseSnapshots.length;

            // 2. GAME_OVER with embedded lobby -> captures final match snapshot + appends 16 BFS Victory Flood frames!
            setNowSec(12.5);
            handleGameOver({
              type: "GAME_OVER",
              gamemode: MODE_GROUND,
              reason: "ALLY_VICTORY",
              winner: "ALLY",
              duration_sec: 12.5,
              leaderboard: [
                { rank: 1, player_id: "p2", username: "Guest", slot: 1, kills: 12, tiles_cleansed: 40, pois_captured: 2, revives: 1 },
              ],
              lobby: {
                type: "LOBBY_STATE",
                room_code: "MB2-TL1234",
                players: [
                  { player_id: "p1", username: "Host", slot: 0, is_host: true },
                  { player_id: "p2", username: "Guest", slot: 1, is_host: false },
                ],
                settings: { ...defaultSettings(), gamemode: MODE_GROUND },
                dev_mode: false,
              },
            });

            const matchSnapCnt = state.timelapseMatchSnapCount;
            const totalSnapCnt = state.timelapseSnapshots.length;
            const floodWaveCnt = totalSnapCnt - matchSnapCnt;
            const finalFloodSnap = state.timelapseSnapshots[totalSnapCnt - 1];
            const defaultSpeed = state.timelapseSpeed;
            const speedButtons = el.tlSpeedGroup.children.map((b) => Number(b.getAttribute("data-speed")));
            const viewBtnVisible = !el.btnViewTimelapse.classList.contains("hidden");
            const page1HiddenInitially = el.lbPageStandings.classList.contains("hidden");
            const page2HiddenInitially = el.lbPageTimelapse.classList.contains("hidden");

            // 3. Switch to Page 2 (Timelapse), toggle WALLS ON -> OFF, test ArrowLeft/Right/Tab/Space
            el.btnViewTimelapse.click();
            const onPage2 = state.timelapsePage === 2 && !el.lbPageTimelapse.classList.contains("hidden") && el.lbPageStandings.classList.contains("hidden");
            const wallsLabelBefore = el.btnTlWalls.textContent;
            el.btnTlWalls.click();
            const wallsLabelAfter = el.btnTlWalls.textContent;
            const showWallsAfterToggle = state.timelapseShowWalls;
            el.btnTlWalls.click(); // back ON

            // Space pauses playback on Page 2
            dispatchWindowKey("Space", " ", false);
            const pausedAfterSpace = !state.timelapsePlaying;
            // ArrowLeft returns to Page 1; Tab toggles back to Page 2
            dispatchWindowKey("ArrowLeft", "ArrowLeft", false);
            const backOnPage1 = state.timelapsePage === 1;
            dispatchWindowKey("Tab", "Tab", false);
            const toggledToPage2 = state.timelapsePage === 2;

            // 4. Verify real GIF89a export bytes (header GIF89a, NETSCAPE2.0 loop, 0x3B trailer)
            const gifBytes = await downloadTimelapseGif();
            const gifHeader = String.fromCharCode(...gifBytes.slice(0, 6));
            const gifTrailer = gifBytes[gifBytes.length - 1];
            const gifStr = Array.from(gifBytes.slice(0, 200)).map((b) => String.fromCharCode(b)).join("");
            const gifHasNetscape = gifStr.includes("NETSCAPE2.0");
            const gifWidth = gifBytes[6] | (gifBytes[7] << 8);

            // 5. ANY LOBBY_STATE (with OR without post_game_ready, e.g. host UPDATE_SETTINGS / join) MUST NOT yank user off LEADERBOARD!
            applyLobbyState({
              type: "LOBBY_STATE",
              post_game_ready: true,
              room_code: "MB2-TL1234",
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "Guest", slot: 1, is_host: false },
                { player_id: "p3", username: "Newcomer", slot: 2, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_GROUND },
              dev_mode: false,
            });
            const stayedOnLeaderboard = state.screen === "LEADERBOARD" && state.timelapsePage === 2;
            const cachedPlayersUpdated = state.lobbyPlayers.length === 3;

            // Regular LOBBY_STATE (without post_game_ready, e.g. host changed difficulty) also stays on LEADERBOARD!
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-TL1234",
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "Guest", slot: 1, is_host: false },
                { player_id: "p3", username: "Newcomer", slot: 2, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_GROUND, gd_difficulty: "HARD" },
              dev_mode: false,
            });
            const stayedOnRegularLobbyUpdate = state.screen === "LEADERBOARD" && state.timelapsePage === 2 && state.lobbySettings.gd_difficulty === "HARD";

            // 5b. Mid-export GAME_START aborts async downloadTimelapseGif() cleanly returning null!
            const exportPromise = downloadTimelapseGif();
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
              gd_init: { difficulty: "HARD", pois: [], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [{ player_id: "p2", username: "Guest", slot: 1, x: 1, y: 5, hp: 100, lives: 2, knocked_out: false }],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });
            const midExportAbortedResult = await exportPromise;
            const midExportFlagCleared = !state.timelapseEncodingGif && state.screen === "GAME";

            // Return to LEADERBOARD state to test individual [ RETURN TO LOBBY ] clicks
            state.screen = "LEADERBOARD";

            // 6. Guest clicking [ RETURN TO LOBBY ] switches locally to LOBBY without sending RETURN_LOBBY
            sentPackets.length = 0;
            el.btnTlReturnLobby.click();
            const guestReturnedToLobby = state.screen === "LOBBY" && state.lobbyPlayers.length === 3;
            const guestSentReturnPkt = sentPackets.some((p) => p.type === "RETURN_LOBBY");

            // 7. Host clicking [ RETURN TO LOBBY ] sends RETURN_LOBBY and switches to LOBBY
            state.isHost = true;
            state.screen = "LEADERBOARD";
            sentPackets.length = 0;
            el.btnReturnLobby.click();
            const hostReturnedToLobby = state.screen === "LOBBY";
            const hostSentReturnPkt = sentPackets.some((p) => p.type === "RETURN_LOBBY");

            return {
              snapsAfterStart,
              snapsAtHalfSec,
              snapsAt2Sec,
              matchSnapCnt,
              floodWaveCnt,
              finalFloodCounts: finalFloodSnap.counts,
              finalFloodFlag: finalFloodSnap.isVictoryFlood,
              defaultSpeed,
              speedButtons,
              viewBtnVisible,
              page1HiddenInitially,
              page2HiddenInitially,
              onPage2,
              wallsLabelBefore,
              wallsLabelAfter,
              showWallsAfterToggle,
              pausedAfterSpace,
              backOnPage1,
              toggledToPage2,
              gifHeader,
              gifTrailer,
              gifHasNetscape,
              gifWidth,
              gifLen: gifBytes.length,
              stayedOnLeaderboard,
              cachedPlayersUpdated,
              stayedOnRegularLobbyUpdate,
              midExportAbortedResult,
              midExportFlagCleared,
              guestReturnedToLobby,
              guestSentReturnPkt,
              hostReturnedToLobby,
              hostSentReturnPkt,
            };
            """,
        )
        self.assertEqual(res["snapsAfterStart"], 1)
        self.assertEqual(res["snapsAtHalfSec"], 1)
        self.assertEqual(res["snapsAt2Sec"], 3)
        self.assertEqual(res["matchSnapCnt"], 4)
        self.assertEqual(res["floodWaveCnt"], 16)
        self.assertTrue(res["finalFloodFlag"])
        self.assertEqual(res["finalFloodCounts"], [100, 0, 0])
        self.assertEqual(res["defaultSpeed"], 5)
        self.assertEqual(res["speedButtons"], [1, 2, 3, 5, 10, 20])
        self.assertTrue(res["viewBtnVisible"])
        self.assertFalse(res["page1HiddenInitially"])
        self.assertTrue(res["page2HiddenInitially"])
        self.assertTrue(res["onPage2"])
        self.assertEqual(res["wallsLabelBefore"], "[ WALLS: ON ]")
        self.assertEqual(res["wallsLabelAfter"], "[ WALLS: OFF ]")
        self.assertFalse(res["showWallsAfterToggle"])
        self.assertTrue(res["pausedAfterSpace"])
        self.assertTrue(res["backOnPage1"])
        self.assertTrue(res["toggledToPage2"])
        self.assertEqual(res["gifHeader"], "GIF89a")
        self.assertEqual(res["gifTrailer"], 0x3B)
        self.assertTrue(res["gifHasNetscape"])
        self.assertEqual(res["gifWidth"], 512)
        self.assertGreater(res["gifLen"], 200)
        self.assertTrue(res["stayedOnLeaderboard"])
        self.assertTrue(res["cachedPlayersUpdated"])
        self.assertTrue(res["stayedOnRegularLobbyUpdate"])
        self.assertIsNone(res["midExportAbortedResult"])
        self.assertTrue(res["midExportFlagCleared"])
        self.assertTrue(res["guestReturnedToLobby"])
        self.assertFalse(res["guestSentReturnPkt"])
        self.assertTrue(res["hostReturnedToLobby"])
        self.assertTrue(res["hostSentReturnPkt"])

        # Exact layout guards: NO top page tab bar, NO banner wrapper, Page-2-only key hint
        self.assertNotIn("[ PAGE 1: STANDINGS ]", self.html)
        self.assertNotIn("TERRITORY TIMELAPSE READY", self.html)
        page1_idx = self.html.index('id="lb-page-standings"')
        page2_idx = self.html.index('id="lb-page-timelapse"')
        hint_idx = self.html.index('id="tl-key-hint"')
        self.assertGreater(hint_idx, page2_idx)
        self.assertLess(page1_idx, page2_idx)

    def test_phase_b_downed_revive_bar_chevrons_and_hover_tooltips(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const walls = Array.from({ length: 12 }, () => Array(12).fill(0));
            applyUserSettings({ ...defaultUserSettings(), showGdTutorial: false }, true);
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: false, room_code: "MB2-REV123" });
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
              gd_init: { difficulty: "MEDIUM", pois: [{ id: 0, x: 2, y: 2, radius: 1, owner: "ALLY", hp: 100 }], ally_tiles: [], enemy_tiles: [] },
              state: {
                remaining_sec: 0,
                elapsed_ms: 0,
                players: [
                  { player_id: "p1", username: "Med", slot: 0, x: 4, y: 4, hp: 100, lives: 2, knocked_out: false, revive_progress: 0 },
                  { player_id: "p2", username: "WaitKO", slot: 1, x: 5, y: 4, hp: 0, lives: 1, knocked_out: true, revive_progress: 0 },
                  { player_id: "p3", username: "RevKO", slot: 2, x: 6, y: 4, hp: 0, lives: 1, knocked_out: true, revive_progress: 1.5 },
                ],
                fruits: [],
                waves_left: 0,
                unpainted_left: 0,
                events: [],
                gd: { pois: [{ id: 0, x: 2, y: 2, radius: 1, owner: "ALLY", hp: 100 }], units: [], pulses: [], red_coins: [], heal_bubbles: [] },
              },
            });

            // 1. Downed indicators: p2 waiting (REVIVE + 3 stacked chevrons), p3 reviving (50px #facc15 bar @ 50%)
            drawMazeFrame();
            const koIndicators = state.gdLastKoIndicators.slice();

            // 2. Hover tooltips on #btn-medkit, #btn-buy-ally, and #btn-revive + 20% dim backdrop
            const triggerHover = (node, evt) => {
              for (const fn of (node.listeners[evt] || [])) fn({});
            };
            el.btnMedkit.classList.remove("hidden");
            el.btnBuyAlly.classList.remove("hidden");
            el.btnRevive.classList.remove("hidden");

            triggerHover(el.btnMedkit, "mouseenter");
            const medTip = {
              title: el.gdTooltipTitle.textContent,
              tag: el.gdTooltipTag.textContent,
              desc: el.gdTooltipDesc.textContent,
              dimVisible: el.gdTooltipDim.classList.contains("is-visible"),
              tipVisible: el.gdHoverTooltip.classList.contains("is-visible"),
              elevated: el.btnMedkit.classList.contains("is-tooltip-elevated"),
            };
            triggerHover(el.btnMedkit, "mouseleave");
            const clearedOnLeave = !el.gdTooltipDim.classList.contains("is-visible") && !el.btnMedkit.classList.contains("is-tooltip-elevated");

            triggerHover(el.btnBuyAlly, "mouseenter");
            const allyTip = {
              title: el.gdTooltipTitle.textContent,
              tag: el.gdTooltipTag.textContent,
              desc: el.gdTooltipDesc.textContent,
              elevated: el.btnBuyAlly.classList.contains("is-tooltip-elevated"),
            };

            triggerHover(el.btnRevive, "mouseenter");
            const revTip = {
              title: el.gdTooltipTitle.textContent,
              tag: el.gdTooltipTag.textContent,
              desc: el.gdTooltipDesc.textContent,
              elevated: el.btnRevive.classList.contains("is-tooltip-elevated"),
            };

            // Opening Settings modal clears hover tooltip cleanly
            openSettingsModal("audio");
            const clearedOnSettings = !el.gdTooltipDim.classList.contains("is-visible") && !el.gdHoverTooltip.classList.contains("is-visible");
            closeSettingsModal(false);

            return { koIndicators, medTip, clearedOnLeave, allyTip, revTip, clearedOnSettings };
            """,
        )
        by_pid = {item["player_id"]: item for item in res["koIndicators"]}
        self.assertEqual(by_pid["p2"]["mode"], "waiting")
        self.assertEqual(by_pid["p2"]["label"], "REVIVE")
        self.assertEqual(by_pid["p2"]["chevronCount"], 3)
        self.assertEqual(by_pid["p2"]["color"], "#facc15")

        self.assertEqual(by_pid["p3"]["mode"], "reviving")
        self.assertEqual(by_pid["p3"]["barWidth"], 50)
        self.assertEqual(by_pid["p3"]["color"], "#facc15")
        self.assertAlmostEqual(by_pid["p3"]["fraction"], 0.5, places=3)

        self.assertEqual(res["medTip"]["title"], "FIELD MEDKIT")
        self.assertEqual(res["medTip"]["tag"], "[1] · 100Y + 1R")
        self.assertEqual(res["medTip"]["desc"], "DEPLOYS A 5X5 HEALING RANGE AT THE NEAREST FLAG, LASTS FOR 10 SECONDS.")
        self.assertTrue(res["medTip"]["dimVisible"])
        self.assertTrue(res["medTip"]["tipVisible"])
        self.assertTrue(res["medTip"]["elevated"])
        self.assertTrue(res["clearedOnLeave"])

        self.assertEqual(res["allyTip"]["title"], "ALLY REINFORCEMENT")
        self.assertEqual(res["allyTip"]["tag"], "[2] · 200Y · x6")
        self.assertEqual(res["allyTip"]["desc"], "DEPLOY 6 ALLY COMBAT UNITS ON BLUE TILES AT YOUR DISPOSAL.")
        self.assertTrue(res["allyTip"]["elevated"])

        self.assertEqual(res["revTip"]["title"], "INSTANT SELF-REVIVE")
        self.assertEqual(res["revTip"]["tag"], "CLICK · -1 HEART")
        self.assertEqual(res["revTip"]["desc"], "INSTANTLY REVIVES YOU AT AN ALLY FLAG, BUT CONSUMES -1 LIFE.")
        self.assertTrue(res["revTip"]["elevated"])
        self.assertTrue(res["clearedOnSettings"])

        # CSS check: 20% dim backdrop with 300ms fade-in transition & pointer-events: none
        self.assertRegex(self.html, r"\.gd-tooltip-dim\s*\{[^}]*rgba\(0,\s*0,\s*0,\s*0\.20\)[^}]*pointer-events:\s*none;[^}]*transition:\s*opacity\s+300ms")
        # Updated KO REVIVE indicator: 15px bold REVIVE + 3 stacked chevrons pointing at downed player
        self.assertIn('700 15px "Silkscreen", monospace', self.html)
        # Non-overlapping coin numbers centered cleanly above the 2 shop cards across all font scales
        self.assertRegex(self.html, r"\.gd-coins-row\s*\{[^}]*display:\s*grid;[^}]*grid-template-columns:\s*1fr\s+1fr;")
        self.assertRegex(self.html, r"\.gd-coin-col\s*\{[^}]*flex-direction:\s*column;[^}]*gap:\s*6px;")
        self.assertRegex(self.html, r"\.gd-coin-col\s+canvas\s*\{[^}]*display:\s*block;")

    def test_gd_insane_difficulty_colors_and_hover_corner_toggle(self) -> None:
        res = _run_node_eval(
            self.html,
            """
            const findById = (root, id) => {
              if (!root) return null;
              if (root.id === id) return root;
              for (const c of (root.children || [])) {
                const hit = findById(c, id);
                if (hit) return hit;
              }
              return null;
            };

            // 1. Constants parity
            const constCheck = {
              insaneConst: GD_DIFF_INSANE,
              validHasInsane: VALID_GD_DIFFICULTIES.has("INSANE"),
              pulseInsane: GD_PULSE_SPEED_BY_DIFF.INSANE,
              livesInsane: GD_DIFF_MAX_LIVES.INSANE,
            };

            // 2. Host Lobby starting on EASY -> per-difficulty color class is-diff-easy; 3rd button is [ HARD ] with '+' corner toggle
            handleServerPacket({ type: "WELCOME", player_id: "p1", is_host: true, room_code: "MB2-INS123" });
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-INS123",
              players: [{ player_id: "p1", username: "Host", slot: 0, is_host: true }],
              settings: { ...defaultSettings(), gamemode: MODE_GROUND, gd_difficulty: "EASY" },
              dev_mode: false,
            });
            const easyBtn1 = findById(el.lobbySettings, "btn-gd-diff-easy");
            const medBtn1 = findById(el.lobbySettings, "btn-gd-diff-med");
            const hardBtn1 = findById(el.lobbySettings, "btn-gd-diff-hard");
            const wrap1 = findById(el.lobbySettings, "gd-diff-third-wrap");
            const corner1 = findById(el.lobbySettings, "btn-gd-diff-corner");
            const easyState = {
              easyCls: easyBtn1.className,
              medCls: medBtn1.className,
              hardCls: hardBtn1.className,
              hardTxt: hardBtn1.textContent,
              wrapCls: wrap1.className,
              cornerTxt: corner1.textContent,
              cornerCls: corner1.className,
              cornerDisabled: corner1.disabled,
              cornerHidden: corner1.classList.contains("hidden"),
            };

            // 3. Clicking main body of 3rd button from EASY -> selects HARD (never enters INSANE directly!)
            sentPackets.length = 0;
            hardBtn1.click();
            const afterHardClickDiff = state.lobbySettings.gd_difficulty;
            const hardPkt = sentPackets.find((p) => p.type === "UPDATE_SETTINGS");
            const hardBtn2 = findById(el.lobbySettings, "btn-gd-diff-hard");
            const corner2 = findById(el.lobbySettings, "btn-gd-diff-corner");
            const hardState = {
              hardCls: hardBtn2.className,
              hardTxt: hardBtn2.textContent,
              cornerTxt: corner2.textContent,
              cornerCls: corner2.className,
            };

            // 4. Clicking '+' corner button calls stopPropagation() and switches cleanly to INSANE (purple) with golden '+' toggle!
            sentPackets.length = 0;
            let stopPropCalled = false;
            for (const fn of (corner2.listeners.click || [])) {
              fn({ preventDefault() {}, stopPropagation() { stopPropCalled = true; } });
            }
            const afterPlusDiff = state.lobbySettings.gd_difficulty;
            const insanePkt = sentPackets.find((p) => p.type === "UPDATE_SETTINGS");
            const hardBtn3 = findById(el.lobbySettings, "btn-gd-diff-hard");
            const corner3 = findById(el.lobbySettings, "btn-gd-diff-corner");
            const insaneState = {
              hardCls: hardBtn3.className,
              hardTxt: hardBtn3.textContent,
              cornerTxt: corner3.textContent,
              cornerCls: corner3.className,
            };

            // 5. Clicking golden '+' corner button calls stopPropagation() and returns cleanly to HARD (red)
            sentPackets.length = 0;
            let backStopProp = false;
            for (const fn of (corner3.listeners.click || [])) {
              fn({ preventDefault() {}, stopPropagation() { backStopProp = true; } });
            }
            const afterBackDiff = state.lobbySettings.gd_difficulty;
            const backHardPkt = sentPackets.find((p) => p.type === "UPDATE_SETTINGS");

            // 6. From INSANE, clicking MEDIUM switches cleanly to MEDIUM (yellow)
            sendLobbySettingsUpdate({ gd_difficulty: "INSANE" });
            const medBtn4 = findById(el.lobbySettings, "btn-gd-diff-med");
            medBtn4.click();
            const afterMedDiff = state.lobbySettings.gd_difficulty;
            const medBtn5 = findById(el.lobbySettings, "btn-gd-diff-med");
            const medClsActive = medBtn5.className;

            // 7. Guest view when host selected INSANE: sees [ INSANE ] in purple, buttons disabled, corner '+' hidden & disabled, no is-host class!
            handleServerPacket({ type: "WELCOME", player_id: "p2", is_host: false, room_code: "MB2-INS123" });
            applyLobbyState({
              type: "LOBBY_STATE",
              room_code: "MB2-INS123",
              players: [
                { player_id: "p1", username: "Host", slot: 0, is_host: true },
                { player_id: "p2", username: "Guest", slot: 1, is_host: false },
              ],
              settings: { ...defaultSettings(), gamemode: MODE_GROUND, gd_difficulty: "INSANE" },
              dev_mode: false,
            });
            const guestWrap = findById(el.lobbySettings, "gd-diff-third-wrap");
            const guestHard = findById(el.lobbySettings, "btn-gd-diff-hard");
            const guestCorner = findById(el.lobbySettings, "btn-gd-diff-corner");
            const guestInsaneState = {
              wrapCls: guestWrap.className,
              hardTxt: guestHard.textContent,
              hardCls: guestHard.className,
              hardDisabled: guestHard.disabled,
              cornerTxt: guestCorner.textContent,
              cornerDisabled: guestCorner.disabled,
              cornerHidden: guestCorner.classList.contains("hidden"),
            };

            return {
              constCheck,
              easyState,
              afterHardClickDiff,
              hardPktDiff: hardPkt ? hardPkt.settings.gd_difficulty : null,
              hardState,
              stopPropCalled,
              afterPlusDiff,
              insanePktDiff: insanePkt ? insanePkt.settings.gd_difficulty : null,
              insaneState,
              backStopProp,
              afterBackDiff,
              backHardPktDiff: backHardPkt ? backHardPkt.settings.gd_difficulty : null,
              afterMedDiff,
              medClsActive,
              guestInsaneState,
            };
            """,
        )
        self.assertEqual(res["constCheck"], {
            "insaneConst": "INSANE",
            "validHasInsane": True,
            "pulseInsane": 5.0,
            "livesInsane": 1,
        })
        self.assertIn("is-diff-easy", res["easyState"]["easyCls"])
        self.assertNotIn("is-diff-", res["easyState"]["medCls"])
        self.assertNotIn("is-diff-", res["easyState"]["hardCls"])
        self.assertIn("is-host", res["easyState"]["wrapCls"])
        self.assertEqual(res["easyState"]["hardTxt"], "[ HARD ]")
        self.assertEqual(res["easyState"]["cornerTxt"], "+")
        self.assertIn("is-insane-plus", res["easyState"]["cornerCls"])
        self.assertFalse(res["easyState"]["cornerDisabled"])
        self.assertFalse(res["easyState"]["cornerHidden"])

        self.assertEqual(res["afterHardClickDiff"], "HARD")
        self.assertEqual(res["hardPktDiff"], "HARD")
        self.assertIn("is-diff-hard", res["hardState"]["hardCls"])
        self.assertEqual(res["hardState"]["hardTxt"], "[ HARD ]")
        self.assertEqual(res["hardState"]["cornerTxt"], "+")
        self.assertIn("is-insane-plus", res["hardState"]["cornerCls"])

        self.assertTrue(res["stopPropCalled"])
        self.assertEqual(res["afterPlusDiff"], "INSANE")
        self.assertEqual(res["insanePktDiff"], "INSANE")
        self.assertIn("is-diff-insane", res["insaneState"]["hardCls"])
        self.assertEqual(res["insaneState"]["hardTxt"], "[ INSANE ]")
        self.assertEqual(res["insaneState"]["cornerTxt"], "+")
        self.assertIn("is-insane-gold", res["insaneState"]["cornerCls"])

        self.assertTrue(res["backStopProp"])
        self.assertEqual(res["afterBackDiff"], "HARD")
        self.assertEqual(res["backHardPktDiff"], "HARD")

        self.assertEqual(res["afterMedDiff"], "MEDIUM")
        self.assertIn("is-diff-medium", res["medClsActive"])

        self.assertNotIn("is-host", res["guestInsaneState"]["wrapCls"])
        self.assertEqual(res["guestInsaneState"]["hardTxt"], "[ INSANE ]")
        self.assertIn("is-diff-insane", res["guestInsaneState"]["hardCls"])
        self.assertTrue(res["guestInsaneState"]["hardDisabled"])
        self.assertEqual(res["guestInsaneState"]["cornerTxt"], "+")
        self.assertTrue(res["guestInsaneState"]["cornerDisabled"])
        self.assertTrue(res["guestInsaneState"]["cornerHidden"])

        # Exact per-difficulty CSS palette checks + hover-only desktop rule (no :focus-within) + grey/golden '+' styles
        self.assertRegex(self.html, r"\.toggle-btn\.is-diff-easy\s*\{[^}]*#22c55e[^}]*#0f2a1d[^}]*#86efac")
        self.assertRegex(self.html, r"\.toggle-btn\.is-diff-medium\s*\{[^}]*#facc15[^}]*#2a240e[^}]*#fde047")
        self.assertRegex(self.html, r"\.toggle-btn\.is-diff-hard\s*\{[^}]*#ef4444[^}]*#2c1215[^}]*#fca5a5")
        self.assertRegex(self.html, r"\.toggle-btn\.is-diff-insane\s*\{[^}]*#a855f7[^}]*#241236[^}]*#d8b4fe")
        self.assertRegex(self.html, r"\.gd-diff-corner-btn\.is-insane-plus\s*\{[^}]*#94a3b8[^}]*#0c0d10[^}]*#cbd5e1")
        self.assertRegex(self.html, r"\.gd-diff-corner-btn\.is-insane-gold\s*\{[^}]*#facc15[^}]*#2b2108[^}]*#fde047")
        self.assertIn(".gd-diff-third-wrap.is-host:hover .gd-diff-corner-btn", self.html)
        self.assertNotIn("focus-within .gd-diff-corner-btn", self.html)
        self.assertNotIn("is-hard-minus", self.html)
        self.assertIn("@media (hover: none), (pointer: coarse)", self.html)


if __name__ == "__main__":
    unittest.main()
