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
const window = {{
  location: {{ protocol: "http:" }},
  devicePixelRatio: 1,
  addEventListener() {{}},
  getSelection: () => ({{ toString: () => "" }}),
}};
const performance = {{ now: () => 1000 }};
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


if __name__ == "__main__":
    unittest.main()
