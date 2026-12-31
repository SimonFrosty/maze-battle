import test from "node:test";
import assert from "node:assert/strict";
import { registerHooks } from "node:module";

// Stub `cloudflare:workers` so Node can directly import the production src/index.js
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "cloudflare:workers") {
      return { url: "cloudflare:workers", shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url === "cloudflare:workers") {
      return {
        format: "module",
        shortCircuit: true,
        source: `export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }`,
      };
    }
    return nextLoad(url, context);
  },
});

// Minimal Cloudflare WebSocketPair + 101 Response mock for Node.js tests
class MockWebSocket {
  constructor() {
    this.readyState = 1; // OPEN
    this.sent = [];
    this.closed = null;
    this._attachment = null;
    this._peer = null;
    this.throwOnSend = false;
  }

  send(data) {
    if (this.throwOnSend) {
      throw new Error("Simulated broken socket");
    }
    if (this.readyState !== 1) {
      throw new Error("Socket is not open");
    }
    this.sent.push(data);
  }

  close(code = 1000, reason = "") {
    if (this.readyState === 3) return;
    this.readyState = 3; // CLOSED
    this.closed = { code, reason };
    if (this._onClose) this._onClose();
  }

  serializeAttachment(value) {
    this._attachment = structuredClone(value);
  }

  deserializeAttachment() {
    return this._attachment ? structuredClone(this._attachment) : null;
  }
}

class MockWebSocketPair {
  constructor() {
    const client = new MockWebSocket();
    const server = new MockWebSocket();
    client._peer = server;
    server._peer = client;
    this[0] = client;
    this[1] = server;
  }
}

const NativeResponse = globalThis.Response;
class WorkerResponse extends NativeResponse {
  constructor(body, init) {
    if (init && init.status === 101) {
      super(null, { status: 200, headers: init.headers });
      Object.defineProperty(this, "status", { value: 101 });
      this.webSocket = init.webSocket ?? null;
    } else {
      super(body, init);
    }
  }
}

globalThis.WebSocketPair = MockWebSocketPair;
globalThis.Response = WorkerResponse;

const { default: worker, MazeRoom } = await import("../src/index.js");

class MockDurableObjectState {
  constructor() {
    /** @type {Array<{ ws: MockWebSocket, tags: string[] }>} */
    this._sockets = [];
  }

  acceptWebSocket(ws, tags = []) {
    const entry = { ws, tags: [...tags] };
    this._sockets.push(entry);
    ws._onClose = () => {
      this._sockets = this._sockets.filter((e) => e.ws !== ws);
    };
  }

  getWebSockets(tag) {
    const active = this._sockets.filter((e) => e.ws.readyState === 1);
    if (!tag) return active.map((e) => e.ws);
    return active.filter((e) => e.tags.includes(tag)).map((e) => e.ws);
  }
}

function createEnv() {
  /** @type {Map<string, { ctx: MockDurableObjectState, room: MazeRoom }>} */
  const rooms = new Map();

  const env = {
    MAZE_ROOMS: {
      idFromName(name) {
        return name;
      },
      get(id) {
        if (!rooms.has(id)) {
          const ctx = new MockDurableObjectState();
          const room = new MazeRoom(ctx, env);
          rooms.set(id, { ctx, room });
        }
        return rooms.get(id).room;
      },
    },
    _rooms: rooms,
  };

  return env;
}

const VALID_ROOM = "A2B3C4";
const VALID_SECRET = "super-secret-host-token-1234";

function wsRequest(path, headers = {}) {
  return new Request(`https://relay.example${path}`, {
    method: "GET",
    headers: { Upgrade: "websocket", ...headers },
  });
}

test("GET /health returns 200 JSON service info", async () => {
  const env = createEnv();
  const res = await worker.fetch(new Request("https://relay.example/health"), env);
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.deepEqual(body, {
    ok: true,
    service: "maze-battle-relay",
    version: "1.4.4",
  });
});

test("invalid room IDs return 400 and missing Upgrade returns 426", async () => {
  const env = createEnv();

  // Too short, lowercase, forbidden Crockford chars (I, L, O, U), extra slash
  for (const badId of ["ABC12", "abcdef", "ABCDEI", "ABCDEL", "ABCDEO", "ABCDEU", "A2B3C4/extra"]) {
    const res = await worker.fetch(wsRequest(`/room/${badId}`), env);
    assert.equal(res.status, 400, `expected 400 for roomId=${badId}`);
  }

  // Valid room ID without Upgrade header -> 426
  const noUpgrade = await worker.fetch(new Request(`https://relay.example/room/${VALID_ROOM}`), env);
  assert.equal(noUpgrade.status, 426);
});

test("Origin allowlist enforces allowed origins and rejects others with 403", async () => {
  const env = createEnv();

  // Reject disallowed origins
  for (const badOrigin of [
    "https://evil.example.com",
    "http://simonfrosty.github.io",
    "https://simonfrosty.github.io.evil.com",
    "http://localhost.evil.com",
    "https://localhost:3000",
  ]) {
    const res = await worker.fetch(
      wsRequest(`/room/${VALID_ROOM}?role=host`, {
        Origin: badOrigin,
        "X-Host-Secret": VALID_SECRET,
      }),
      env
    );
    assert.equal(res.status, 403, `expected 403 for Origin=${badOrigin}`);
  }

  // Allow each valid Origin (including absent Origin)
  const allowedOrigins = [
    undefined,
    "https://simonfrosty.github.io",
    "http://localhost",
    "http://localhost:8080",
    "http://127.0.0.1",
    "http://127.0.0.1:5173",
    "null",
  ];

  for (let i = 0; i < allowedOrigins.length; i++) {
    const roomId = `A2B3C${i}`;
    const headers = { "X-Host-Secret": VALID_SECRET };
    if (allowedOrigins[i] !== undefined) {
      headers.Origin = allowedOrigins[i];
    }
    const res = await worker.fetch(wsRequest(`/room/${roomId}?role=host`, headers), env);
    assert.equal(res.status, 101, `expected 101 for Origin=${allowedOrigins[i]}`);
    assert.ok(res.webSocket);
  }
});

test("host requires valid X-Host-Secret (401) and blocks duplicate host spoof (409)", async () => {
  const env = createEnv();

  // Missing secret -> 401
  const resMissing = await worker.fetch(wsRequest(`/room/${VALID_ROOM}?role=host`), env);
  assert.equal(resMissing.status, 401);

  // Short secret (<16) -> 401
  const resShort = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": "short-secret-15" }),
    env
  );
  assert.equal(resShort.status, 401);

  // Overlong secret (>128) -> 401
  const resLong = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": "x".repeat(129) }),
    env
  );
  assert.equal(resLong.status, 401);

  // Valid host connects -> 101
  const resHost = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  assert.equal(resHost.status, 101);

  // Second host attempt -> 409 Conflict
  const resDup = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": "another-valid-secret-9999" }),
    env
  );
  assert.equal(resDup.status, 409);
});

test("guest before host returns 404 and capacity cap (>12 guests) returns 429", async () => {
  const env = createEnv();

  // Guest before host -> 404
  const beforeHost = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  assert.equal(beforeHost.status, 404);

  // Connect host
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  assert.equal(hostRes.status, 101);

  // Connect 12 guests -> all 101
  for (let i = 0; i < 12; i++) {
    const gRes = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
    assert.equal(gRes.status, 101, `guest ${i + 1} should connect`);
  }

  // 13th guest -> 429 Too Many Requests
  const overflow = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  assert.equal(overflow.status, 429);
});

test("relay lifecycle: peer_open, peer_msg, send, broadcast, kick, ping, and idempotent peer_close", async () => {
  const env = createEnv();

  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  assert.equal(hostRes.status, 101);
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  // Connect 2 guests
  const g1Res = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  const g2Res = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  assert.equal(g1Res.status, 101);
  assert.equal(g2Res.status, 101);

  const g1ServerWs = g1Res.webSocket._peer;
  const g2ServerWs = g2Res.webSocket._peer;

  // Host received peer_open for both guests
  assert.equal(hostServerWs.sent.length, 2);
  const open1 = JSON.parse(hostServerWs.sent[0]);
  const open2 = JSON.parse(hostServerWs.sent[1]);
  assert.equal(open1.relay, "peer_open");
  assert.equal(open2.relay, "peer_open");
  assert.notEqual(open1.cid, open2.cid);

  // Guest -> Host: peer_msg
  await room.webSocketMessage(g1ServerWs, '{"type":"move","dx":1}');
  const msg1 = JSON.parse(hostServerWs.sent[2]);
  assert.deepEqual(msg1, {
    relay: "peer_msg",
    cid: open1.cid,
    data: '{"type":"move","dx":1}',
  });

  // Host -> Relay: send to g1 only
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "send", cid: open1.cid, data: '{"ok":1}' })
  );
  assert.deepEqual(g1ServerWs.sent, ['{"ok":1}']);
  assert.deepEqual(g2ServerWs.sent, []);

  // Host -> Relay: broadcast (even if g1 throws, g2 must still receive)
  g1ServerWs.throwOnSend = true;
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "broadcast", data: '{"tick":42}' })
  );
  g1ServerWs.throwOnSend = false;
  assert.deepEqual(g2ServerWs.sent, ['{"tick":42}']);

  // Host -> Relay: ping -> pong
  await room.webSocketMessage(hostServerWs, JSON.stringify({ relay: "ping" }));
  assert.deepEqual(JSON.parse(hostServerWs.sent[3]), { relay: "pong" });

  // Host -> Relay: kick g2 with custom 4001 code
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "kick", cid: open2.cid, code: 4001, reason: "Kicked by host" })
  );
  assert.deepEqual(g2ServerWs.closed, { code: 4001, reason: "Kicked by host" });

  // Idempotent peer_close when both webSocketError and webSocketClose fire for g1
  const beforeCloseCount = hostServerWs.sent.length;
  await room.webSocketError(g1ServerWs, new Error("reset"));
  await room.webSocketClose(g1ServerWs, 1006, "", false);
  assert.equal(hostServerWs.sent.length, beforeCloseCount + 1);
  assert.deepEqual(JSON.parse(hostServerWs.sent[beforeCloseCount]), {
    relay: "peer_close",
    cid: open1.cid,
  });
});

test("guest >4KB message closes with 1009 and non-string binary frame closes with 1003", async () => {
  const env = createEnv();
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  // Oversized message (> 4096 bytes)
  const g1Res = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  const g1ServerWs = g1Res.webSocket._peer;
  const cid1 = JSON.parse(hostServerWs.sent[0]).cid;

  await room.webSocketMessage(g1ServerWs, "a".repeat(4097));
  assert.equal(g1ServerWs.closed?.code, 1009);
  assert.deepEqual(JSON.parse(hostServerWs.sent[1]), { relay: "peer_close", cid: cid1 });

  // Binary frame -> 1003
  const g2Res = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  const g2ServerWs = g2Res.webSocket._peer;
  await room.webSocketMessage(g2ServerWs, new Uint8Array([1, 2, 3]).buffer);
  assert.equal(g2ServerWs.closed?.code, 1003);
});

test("guest rate limit (>120 msgs/sec) closes with 1008", async () => {
  const env = createEnv();
  await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const gRes = await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env);
  const gServerWs = gRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  for (let i = 0; i < 120; i++) {
    await room.webSocketMessage(gServerWs, "ok");
  }
  assert.equal(gServerWs.closed, null);

  // 121st message in the same 1s window triggers 1008
  await room.webSocketMessage(gServerWs, "too-fast");
  assert.equal(gServerWs.closed?.code, 1008);
});

test("host disconnect closes all connected guests with 1001", async () => {
  const env = createEnv();
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  const g1 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const g2 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;

  await room.webSocketClose(hostServerWs, 1000, "bye", true);

  assert.deepEqual(hostServerWs.closed, { code: 1000, reason: "bye" });
  assert.deepEqual(g1.closed, { code: 1001, reason: "Host closed room" });
  assert.deepEqual(g2.closed, { code: 1001, reason: "Host closed room" });
});

test("broadcast with cids delivers only to listed guests and hides from unauthenticated guests", async () => {
  const env = createEnv();
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  const g1 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const g2 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const cid1 = JSON.parse(hostServerWs.sent[0]).cid;

  // Targeted broadcast: only authenticated cid1 should receive it
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "broadcast", cids: [cid1], data: '{"type":"STATE_UPDATE"}' })
  );
  assert.deepEqual(g1.sent, ['{"type":"STATE_UPDATE"}']);
  assert.deepEqual(g2.sent, []);

  // Fallback broadcast without cids: both receive it
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "broadcast", data: '{"type":"ALL"}' })
  );
  assert.deepEqual(g1.sent, ['{"type":"STATE_UPDATE"}', '{"type":"ALL"}']);
  assert.deepEqual(g2.sent, ['{"type":"ALL"}']);
});

test("webSocketClose completes close handshake and normalizes reserved codes to 1000", async () => {
  const env = createEnv();
  await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const { room } = env._rooms.get(VALID_ROOM);

  // Reserved code 1006 -> normalized to 1000
  const g1 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  await room.webSocketClose(g1, 1006, "abnormal", false);
  assert.deepEqual(g1.closed, { code: 1000, reason: "abnormal" });

  // Normal valid code 4002 preserved
  const g2 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  await room.webSocketClose(g2, 4002, "leaving", true);
  assert.deepEqual(g2.closed, { code: 4002, reason: "leaving" });
});

test("WebRTC signaling (RTC_OFFER, RTC_ANSWER, RTC_ICE) and PING/PONG forward untouched up to 64KB", async () => {
  const env = createEnv();
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  const g1 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const g2 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const cid1 = JSON.parse(hostServerWs.sent[0]).cid;

  // Guest -> Host: ~24 KB RTC_OFFER (exceeds 4 KB normal cap, within 64 KB signaling cap)
  const offerPayload = JSON.stringify({
    type: "RTC_OFFER",
    sdp: "v=0\r\n" + "a=candidate:1 1 UDP 2122252543 192.0.2.1 54321 typ host\r\n".repeat(400),
  });
  assert.ok(Buffer.byteLength(offerPayload, "utf8") > 4096);
  assert.ok(Buffer.byteLength(offerPayload, "utf8") < 65536);

  await room.webSocketMessage(g1, offerPayload);
  assert.equal(g1.closed, null);
  assert.deepEqual(JSON.parse(hostServerWs.sent[2]), {
    relay: "peer_msg",
    cid: cid1,
    data: offerPayload,
  });

  // Host -> Guest: ~24 KB RTC_ANSWER targeted to cid1 only
  const answerPayload = JSON.stringify({
    type: "RTC_ANSWER",
    sdp: "v=0\r\n" + "a=candidate:2 1 UDP 2122252543 198.51.100.2 54322 typ host\r\n".repeat(400),
  });
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "send", cid: cid1, data: answerPayload })
  );
  assert.deepEqual(g1.sent, [answerPayload]);
  assert.deepEqual(g2.sent, []);

  // Bidirectional RTC_ICE + PING/PONG pass untouched
  const guestIce = JSON.stringify({
    type: "RTC_ICE",
    candidate: "candidate:1 1 udp 2113937151 192.0.2.1 55555 typ host",
    sdpMid: "0",
    sdpMLineIndex: 0,
  });
  await room.webSocketMessage(g1, guestIce);
  assert.deepEqual(JSON.parse(hostServerWs.sent[3]), {
    relay: "peer_msg",
    cid: cid1,
    data: guestIce,
  });

  const hostIce = JSON.stringify({
    type: "RTC_ICE",
    candidate: "candidate:2 1 udp 2113937151 198.51.100.2 55556 typ host",
    sdpMid: "0",
    sdpMLineIndex: 0,
  });
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "send", cid: cid1, data: hostIce })
  );
  assert.equal(g1.sent[1], hostIce);

  const pingMsg = JSON.stringify({ type: "PING", ts: 123456 });
  const pongMsg = JSON.stringify({ type: "PONG", ts: 123456 });
  await room.webSocketMessage(g1, pingMsg);
  assert.deepEqual(JSON.parse(hostServerWs.sent[4]), {
    relay: "peer_msg",
    cid: cid1,
    data: pingMsg,
  });
  await room.webSocketMessage(
    hostServerWs,
    JSON.stringify({ relay: "send", cid: cid1, data: pongMsg })
  );
  assert.equal(g1.sent[2], pongMsg);
});

test("oversized WebRTC signaling (>64KB) and non-signaling JSON (>4KB) close guest with 1009", async () => {
  const env = createEnv();
  const hostRes = await worker.fetch(
    wsRequest(`/room/${VALID_ROOM}?role=host`, { "X-Host-Secret": VALID_SECRET }),
    env
  );
  const hostServerWs = hostRes.webSocket._peer;
  const { room } = env._rooms.get(VALID_ROOM);

  // Oversized RTC_OFFER (> 64 KB) -> 1009
  const g1 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const cid1 = JSON.parse(hostServerWs.sent[0]).cid;
  const hugeOffer = JSON.stringify({ type: "RTC_OFFER", sdp: "x".repeat(65537) });
  await room.webSocketMessage(g1, hugeOffer);
  assert.equal(g1.closed?.code, 1009);
  assert.deepEqual(JSON.parse(hostServerWs.sent[1]), { relay: "peer_close", cid: cid1 });

  // Non-signaling JSON > 4 KB -> still rejected with 1009
  const g2 = (await worker.fetch(wsRequest(`/room/${VALID_ROOM}`), env)).webSocket._peer;
  const bigMove = JSON.stringify({ type: "MOVE", pad: "x".repeat(4100) });
  await room.webSocketMessage(g2, bigMove);
  assert.equal(g2.closed?.code, 1009);
});
