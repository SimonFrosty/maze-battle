import { DurableObject } from "cloudflare:workers";

const SERVICE_NAME = "maze-battle-relay";
const VERSION = "1.4.4";

// Uppercase 6-char Crockford Base32 (excludes I, L, O, U)
const ROOM_ID_RE = /^[0-9A-HJKMNP-TV-Z]{6}$/;

// Allowed browser Origin values (absent Origin header is allowed for desktop clients)
const ALLOWED_ORIGIN_RE =
  /^(?:https:\/\/simonfrosty\.github\.io|http:\/\/(?:localhost|127\.0\.0\.1)(?::\d{1,5})?|null)$/;

const MIN_HOST_SECRET_LEN = 16;
const MAX_HOST_SECRET_LEN = 128;
const MAX_GUESTS = 12;
const MAX_GUEST_BYTES = 4096;
const MAX_GUEST_SIGNAL_BYTES = 65536; // 64 KB cap for WebRTC SDP/ICE signaling
const MAX_HOST_BYTES = 1048576; // 1 MB
const GUEST_RATE_LIMIT_MAX = 120;
const GUEST_RATE_LIMIT_WINDOW_MS = 1000;
const MAX_CLOSE_REASON_BYTES = 123;
const HOST_GRACE_MS = 15000;
const HOST_SECRET_HASH_KEY = "hostSecretHash";
const HOST_ENDED_ROOM_REASON = "Host ended room";
const RTC_SIGNAL_TYPES = new Set(["RTC_OFFER", "RTC_ANSWER", "RTC_ICE"]);

const textEncoder = new TextEncoder();

async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", textEncoder.encode(value));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function timingSafeEqualHex(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

function isRtcSignalingMessage(message) {
  try {
    const parsed = JSON.parse(message);
    return (
      parsed !== null &&
      typeof parsed === "object" &&
      typeof parsed.type === "string" &&
      RTC_SIGNAL_TYPES.has(parsed.type)
    );
  } catch {
    return false;
  }
}

function isAllowedOrigin(origin) {
  return ALLOWED_ORIGIN_RE.test(origin);
}

function isValidKickCloseCode(code) {
  return Number.isInteger(code) && (code === 1000 || (code >= 4000 && code <= 4999));
}

function truncateUtf8(str, maxBytes) {
  if (typeof str !== "string" || str.length === 0) return "";
  if (textEncoder.encode(str).byteLength <= maxBytes) return str;

  let out = "";
  let bytes = 0;
  for (const ch of str) {
    const chBytes = textEncoder.encode(ch).byteLength;
    if (bytes + chBytes > maxBytes) break;
    out += ch;
    bytes += chBytes;
  }
  return out;
}

export class MazeRoom extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    /** @type {Map<string, number[]>} */
    this.guestRateWindows = new Map();
    /** @type {Set<string>} */
    this.closedGuestCids = new Set();

    if (
      typeof this.ctx.setWebSocketAutoResponse === "function" &&
      typeof WebSocketRequestResponsePair === "function"
    ) {
      this.ctx.setWebSocketAutoResponse(
        new WebSocketRequestResponsePair('{"relay":"ping"}', '{"relay":"pong"}')
      );
    }
  }

  async fetch(request) {
    const upgrade = request.headers.get("Upgrade");
    if (!upgrade || upgrade.toLowerCase() !== "websocket") {
      return new Response("Expected Upgrade: websocket", { status: 426 });
    }

    const url = new URL(request.url);
    const role = url.searchParams.get("role");

    if (role === "host") {
      return this.#handleHostUpgrade(request);
    }
    return this.#handleGuestUpgrade();
  }

  async #handleHostUpgrade(request) {
    const secret = request.headers.get("X-Host-Secret") ?? "";
    if (secret.length < MIN_HOST_SECRET_LEN || secret.length > MAX_HOST_SECRET_LEN) {
      return new Response("Unauthorized: invalid X-Host-Secret", { status: 401 });
    }

    const incomingHash = await sha256Hex(secret);
    const storedHash = await this.ctx.storage.get(HOST_SECRET_HASH_KEY);
    const existingHosts = this.ctx.getWebSockets("host");
    let isReconnect = false;

    if (typeof storedHash === "string") {
      if (
        existingHosts.length === 0 &&
        this.ctx.getWebSockets("guest").length === 0 &&
        (await this.ctx.storage.getAlarm()) === null
      ) {
        // Stale hash left behind after ungraceful DO eviction -> reuse as fresh room
        await this.ctx.storage.put(HOST_SECRET_HASH_KEY, incomingHash);
      } else if (!timingSafeEqualHex(incomingHash, storedHash)) {
        if (existingHosts.length > 0) {
          return new Response("Conflict: host already connected", { status: 409 });
        }
        return new Response("Unauthorized: invalid X-Host-Secret", { status: 401 });
      } else {
        isReconnect = true;
        // Matching secret: gracefully supersede any stale host socket without kicking guests
        for (const oldHost of existingHosts) {
          oldHost.serializeAttachment({ role: "host", superseded: true });
          this.#safeClose(oldHost, 1000, "Host reconnected");
        }
        await this.ctx.storage.deleteAlarm();
      }
    } else {
      if (existingHosts.length > 0) {
        return new Response("Conflict: host already connected", { status: 409 });
      }
      await this.ctx.storage.put(HOST_SECRET_HASH_KEY, incomingHash);
    }

    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);

    this.ctx.acceptWebSocket(server, ["host"]);
    server.serializeAttachment({ role: "host" });

    // Re-announce any still-connected guests so the reconnected host restores its peer table
    const liveCids = [];
    let sendFailed = false;
    for (const guestWs of this.ctx.getWebSockets("guest")) {
      const guestMeta = guestWs.deserializeAttachment?.();
      if (guestMeta && typeof guestMeta.cid === "string") {
        liveCids.push(guestMeta.cid);
        try {
          server.send(JSON.stringify({ relay: "peer_open", cid: guestMeta.cid }));
        } catch {
          sendFailed = true;
          break;
        }
      }
    }
    if (isReconnect && !sendFailed) {
      try {
        server.send(JSON.stringify({ relay: "peer_sync", cids: liveCids }));
      } catch {
        // Ignore if host socket closed immediately
      }
    }

    return new Response(null, { status: 101, webSocket: client });
  }

  #handleGuestUpgrade() {
    const hosts = this.ctx.getWebSockets("host");
    if (hosts.length !== 1) {
      return new Response("Room not found or host offline", { status: 404 });
    }

    if (this.ctx.getWebSockets("guest").length >= MAX_GUESTS) {
      return new Response("Room relay is full", { status: 429 });
    }

    let cid = crypto.randomUUID().slice(0, 8);
    while (this.ctx.getWebSockets(`cid:${cid}`).length > 0) {
      cid = crypto.randomUUID().slice(0, 8);
    }

    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);

    this.ctx.acceptWebSocket(server, ["guest", `cid:${cid}`]);
    server.serializeAttachment({ role: "guest", cid });

    try {
      hosts[0].send(JSON.stringify({ relay: "peer_open", cid }));
    } catch {
      this.#safeClose(server, 1001, "Host offline");
      return new Response("Room not found or host offline", { status: 404 });
    }

    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, message) {
    const meta = ws.deserializeAttachment?.();
    if (!meta || !meta.role) return;

    if (typeof message !== "string") {
      if (meta.role === "guest" && typeof meta.cid === "string") {
        this.#safeClose(ws, 1003, "Text frames only");
        this.#notifyGuestClosed(meta.cid);
      }
      return;
    }

    if (meta.role === "guest") {
      this.#handleGuestMessage(ws, meta.cid, message);
    } else if (meta.role === "host") {
      this.#handleHostMessage(ws, message);
    }
  }

  async webSocketClose(ws, code, reason) {
    const closeCode =
      Number.isInteger(code) && code !== 1005 && code !== 1006 && code !== 1015
        ? code
        : 1000;
    const safeReason = truncateUtf8(reason, MAX_CLOSE_REASON_BYTES);
    this.#safeClose(ws, closeCode, safeReason);
    await this.#handleDisconnect(ws, code, safeReason);
  }

  async webSocketError(ws) {
    this.#safeClose(ws, 1011, "WebSocket error");
    await this.#handleDisconnect(ws, 1011, "WebSocket error");
  }

  async alarm() {
    if (this.ctx.getWebSockets("host").length > 0) {
      return;
    }
    await this.#closeRoomPermanently();
  }

  #handleGuestMessage(ws, cid, message) {
    if (typeof cid !== "string" || cid.length === 0) return;

    const byteLength = textEncoder.encode(message).byteLength;
    if (byteLength > MAX_GUEST_BYTES) {
      if (byteLength > MAX_GUEST_SIGNAL_BYTES || !isRtcSignalingMessage(message)) {
        this.#safeClose(ws, 1009, "Message too large");
        this.#notifyGuestClosed(cid);
        return;
      }
    }

    const now = Date.now();
    let timestamps = this.guestRateWindows.get(cid);
    if (!timestamps) {
      timestamps = [];
      this.guestRateWindows.set(cid, timestamps);
    }

    const cutoff = now - GUEST_RATE_LIMIT_WINDOW_MS;
    while (timestamps.length > 0 && timestamps[0] <= cutoff) {
      timestamps.shift();
    }

    if (timestamps.length >= GUEST_RATE_LIMIT_MAX) {
      this.#safeClose(ws, 1008, "Rate limit exceeded");
      this.#notifyGuestClosed(cid);
      return;
    }
    timestamps.push(now);

    const hostWs = this.ctx.getWebSockets("host")[0];
    if (!hostWs) {
      // Host is temporarily in reconnect grace window; drop frame until host returns or alarm fires
      return;
    }

    try {
      hostWs.send(JSON.stringify({ relay: "peer_msg", cid, data: message }));
    } catch {
      // Ignore send errors if host is closing
    }
  }

  #handleHostMessage(ws, message) {
    const byteLength = textEncoder.encode(message).byteLength;
    if (byteLength > MAX_HOST_BYTES) return;

    let payload;
    try {
      payload = JSON.parse(message);
    } catch {
      return;
    }
    if (!payload || typeof payload !== "object") return;

    switch (payload.relay) {
      case "send": {
        if (typeof payload.cid !== "string" || payload.cid.length === 0) return;
        if (typeof payload.data !== "string") return;
        for (const guestWs of this.ctx.getWebSockets(`cid:${payload.cid}`)) {
          try {
            guestWs.send(payload.data);
          } catch {
            // Ignore per-socket errors
          }
        }
        break;
      }

      case "broadcast": {
        if (typeof payload.data !== "string") return;
        const allowedCids = Array.isArray(payload.cids) ? new Set(payload.cids) : null;
        for (const guestWs of this.ctx.getWebSockets("guest")) {
          if (allowedCids) {
            const guestMeta = guestWs.deserializeAttachment?.();
            if (!guestMeta || !allowedCids.has(guestMeta.cid)) continue;
          }
          try {
            guestWs.send(payload.data);
          } catch {
            // One broken guest must never block others
          }
        }
        break;
      }

      case "kick": {
        if (typeof payload.cid !== "string" || payload.cid.length === 0) return;
        const code = isValidKickCloseCode(payload.code) ? payload.code : 4000;
        const reason = truncateUtf8(payload.reason, MAX_CLOSE_REASON_BYTES);
        for (const guestWs of this.ctx.getWebSockets(`cid:${payload.cid}`)) {
          this.#safeClose(guestWs, code, reason);
        }
        break;
      }

      case "ping": {
        try {
          ws.send(JSON.stringify({ relay: "pong" }));
        } catch {
          // Ignore if host socket already closed
        }
        break;
      }

      default:
        break;
    }
  }

  async #handleDisconnect(ws, code, reason) {
    const meta = ws.deserializeAttachment?.();
    if (!meta || !meta.role) return;

    if (meta.role === "guest" && typeof meta.cid === "string") {
      this.#notifyGuestClosed(meta.cid);
    } else if (meta.role === "host") {
      if (meta.superseded) return;
      if (this.ctx.getWebSockets("host").some((h) => h !== ws)) return;

      const guests = this.ctx.getWebSockets("guest");
      const isCleanRoomEnd = code === 1000 && reason === HOST_ENDED_ROOM_REASON;
      if (isCleanRoomEnd || guests.length === 0) {
        await this.#closeRoomPermanently();
        return;
      }

      // Transient host disconnect with connected guests: allow 15s grace window to reconnect
      await this.ctx.storage.setAlarm(Date.now() + HOST_GRACE_MS);
    }
  }

  async #closeRoomPermanently() {
    for (const guestWs of this.ctx.getWebSockets("guest")) {
      this.#safeClose(guestWs, 1001, "Host closed room");
    }
    this.guestRateWindows.clear();
    this.closedGuestCids.clear();
    await this.ctx.storage.deleteAlarm();
    await this.ctx.storage.delete(HOST_SECRET_HASH_KEY);
  }

  #notifyGuestClosed(cid) {
    if (this.closedGuestCids.has(cid)) return;
    if (this.closedGuestCids.size >= 512) {
      const oldest = this.closedGuestCids.values().next().value;
      this.closedGuestCids.delete(oldest);
    }
    this.closedGuestCids.add(cid);
    this.guestRateWindows.delete(cid);

    const hostWs = this.ctx.getWebSockets("host")[0];
    if (hostWs) {
      try {
        hostWs.send(JSON.stringify({ relay: "peer_close", cid }));
      } catch {
        // Ignore if host is already closing
      }
    }
  }

  #safeClose(ws, code, reason) {
    try {
      ws.close(code, reason);
    } catch {
      // Ignore close errors on already-closed sockets
    }
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return Response.json(
        { ok: true, service: SERVICE_NAME, version: VERSION },
        { status: 200 }
      );
    }

    if (url.pathname.startsWith("/room/")) {
      if (request.method !== "GET") {
        return new Response("Method Not Allowed", { status: 405 });
      }

      const roomId = url.pathname.slice("/room/".length);
      if (!ROOM_ID_RE.test(roomId)) {
        return new Response("Invalid room ID", { status: 400 });
      }

      const origin = request.headers.get("Origin");
      if (origin !== null && !isAllowedOrigin(origin)) {
        return new Response("Forbidden origin", { status: 403 });
      }

      const upgrade = request.headers.get("Upgrade");
      if (!upgrade || upgrade.toLowerCase() !== "websocket") {
        return new Response("Expected Upgrade: websocket", { status: 426 });
      }

      const id = env.MAZE_ROOMS.idFromName(roomId);
      return env.MAZE_ROOMS.get(id, { locationHint: "apac" }).fetch(request);
    }

    return new Response("Not Found", { status: 404 });
  },
};
