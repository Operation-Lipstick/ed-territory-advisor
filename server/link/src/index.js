// The advisor's pairing service. It introduces the player's phone to the advisor on their PC and passes data between the
// two. It cannot read, change or repeat that data: phone and PC encrypt it with a key from the QR code, which is never
// sent here (covas-plugin/EDTerritory/ed_territory_link.py says how).
//
// Each PC has one room. Stored: a hash of the PC's secret, a hash of the one-time link, and per phone a hash of its
// secret, its 4-digit number and whether the PC approved it. No names, no addresses, nothing about the game.
//
//   POST /api/pc/new              a new room                                        -> { pair, secret }
//   POST /api/room/<pair>/pc      PC: { secret, do: link|approve|remove|removeall, id? }
//   GET  /api/room/<pair>         WebSocket. First message:
//                                   PC:     { t: "hello", role: "pc", secret }
//                                   phone:  { t: "hello", role: "phone", link }            first time, from the QR code
//                                           { t: "hello", role: "phone", phone, secret }   afterwards
//   Then: text { t: "msg", ... } either way (the PC's with "to"), and binary frames, encrypted. The PC's binary frames
//   start with the phone's 8-byte id; a phone's get its id put in front here, so a phone cannot speak for another.
import { DurableObject } from "cloudflare:workers";

const LINK_LIFE = 10 * 60 * 1000;          // a QR code works once, for this long
const MAX_PHONES = 5, MAX_PAIRED = 20;     // connected at once; paired or waiting in all
const MAX_WAITING = 12, MAX_WAITING_EACH = 3, HELLO_MS = 15000;   // connections that have not said who they are
const MAX_REQUEST = 4096, MAX_FRAME = 200_000;
const NEW_LIMIT = 10, NEW_WINDOW = 10 * 60 * 1000;
const IDLE_ROOM = 7 * 24 * 3600 * 1000;    // a room without an approved phone is dropped after this
const HOUR = 3600 * 1000, MAX_HOUR = 1_000_000_000, KEEP_EVERY = 500_000;               // bytes one room may pass in an hour
const SAFE = { "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
  "Strict-Transport-Security": "max-age=31536000" };
const HOME = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Territory Advisor pairing</title></head>
<body><h1>Territory Advisor pairing</h1><p>This only introduces your phone to the advisor on your PC. To pair, open the advisor on the PC, go to Settings, then Phone.</p></body></html>`;

const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ...SAFE } });
const rand = (n) => crypto.getRandomValues(new Uint8Array(n));
const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
const b64url = (b) => btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const sha256 = async (s) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(s)))));
const same = (a, b) => {                   // constant time for equal lengths
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i); return d === 0;
};
const own = (o, k) => (Object.hasOwn(o, k) ? o[k] : undefined);
// One player's address: IPv6 by its /64, since one connection has all of it.
const net = (ip) => (ip.includes(":") ? expand(ip).slice(0, 4).join(":") : ip);
function expand(ip) {
  const [a, b] = ip.split("::"), left = a ? a.split(":") : [], right = b ? b.split(":") : [];
  return b === undefined ? left : [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill("0"), ...right];
}
// A request's JSON ({} when it isn't any), or null when it is too large; it is read no further than that.
async function small(req) {
  if (Number(req.headers.get("Content-Length")) > MAX_REQUEST) return null;
  let size = 0; const parts = [];
  if (req.body) for await (const c of req.body) { if ((size += c.length) > MAX_REQUEST) return null; parts.push(c); }
  try { const v = JSON.parse(await new Blob(parts).text()); return v && typeof v === "object" ? v : {}; } catch { return {}; }
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.protocol === "http:" && !["localhost", "127.0.0.1"].includes(url.hostname)) return json({ error: "https only" }, 403);
    const ip = net(req.headers.get("CF-Connecting-IP") || "local");
    if (url.pathname === "/api/pc/new") return req.method === "POST" ? env.LIMITS.get(env.LIMITS.idFromName("limits")).newRoom(ip) : json({ error: "POST only" }, 405);
    const m = url.pathname.match(/^\/api\/room\/([0-9a-f]{32})(\/pc)?$/);
    if (m) {
      const room = env.ROOM.get(env.ROOM.idFromName(m[1]));
      if (m[2]) {
        if (req.method !== "POST") return json({ error: "POST only" }, 405);
        const body = await small(req);
        return body ? room.pc(body) : json({ error: "too large" }, 413);
      }
      if (req.headers.get("Upgrade") !== "websocket") return json({ error: "WebSocket only" }, 426);
      return room.fetch(req);
    }
    if (url.pathname !== "/") return json({ error: "not found" }, 404);
    return new Response(HOME, { headers: { "Content-Type": "text/html; charset=utf-8", ...SAFE, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'" } });
  },
};

// How many rooms one address may make.
export class Limits extends DurableObject {
  async newRoom(ip) {
    const now = Date.now(), key = "new:" + ip;
    const hits = ((await this.ctx.storage.get(key)) || []).filter((t) => now - t < NEW_WINDOW);
    if (hits.length >= NEW_LIMIT) return json({ error: "Too many new pairings. Try again in a few minutes." }, 429);
    await this.ctx.storage.put(key, [...hits, now]);
    if (!(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(now + NEW_WINDOW);
    const pair = hex(rand(16)), secret = b64url(rand(32));
    await this.env.ROOM.get(this.env.ROOM.idFromName(pair)).init(await sha256(secret));
    return json({ pair, secret });
  }

  async alarm() {
    const now = Date.now(); let left = false;
    for (const [k, v] of await this.ctx.storage.list({ prefix: "new:" }))
      if (v.some((t) => now - t < NEW_WINDOW)) left = true; else await this.ctx.storage.delete(k);
    if (left) await this.ctx.storage.setAlarm(now + NEW_WINDOW);
  }
}

export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.used = { at: 0, n: 0 }; this.kept = 0;
    // The hour's count is stored as it grows: this object leaves memory whenever its room is quiet for a moment.
    ctx.blockConcurrencyWhile(async () => { this.used = (await ctx.storage.get("used")) || this.used; this.kept = this.used.n; });
  }

  async init(pcHash) {
    await this.ctx.storage.deleteAll();
    await this.ctx.storage.put({ pcHash, link: null, phones: {} });
    await this.ctx.storage.setAlarm(Date.now() + IDLE_ROOM);
  }

  async alarm() {
    const phones = (await this.ctx.storage.get("phones")) || {};
    if (!Object.values(phones).some((p) => p.ok)) await this.wipe("the pairing ran out");
  }

  async wipe(why) {
    for (const w of this.ctx.getWebSockets()) try { w.close(4002, why); } catch { }
    await this.ctx.storage.deleteAll();
  }

  async pcOk(secret) {
    const given = await sha256(secret || ""), h = await this.ctx.storage.get("pcHash");
    return !!h && same(given, h);
  }

  socks(role) { return this.ctx.getWebSockets().filter((w) => w.readyState === 1 && (w.deserializeAttachment() || {}).role === role); }
  send(ws, obj) { try { ws && ws.send(typeof obj === "string" || obj instanceof Uint8Array ? obj : JSON.stringify(obj)); } catch { } }
  list(phones) {
    const on = new Set(this.socks("phone").map((w) => w.deserializeAttachment().id));
    return Object.entries(phones).map(([id, p]) => ({ id, code: p.code, approved: !!p.ok, online: on.has(id), made: p.made }));
  }

  // The PC's own requests, each proved with its secret.
  async pc(body) {
    if (!(await this.pcOk(body.secret))) return json({ error: "not this PC's pairing" }, 403);
    const id = String(body.id || "");
    if (body.do === "link") {
      const link = b64url(rand(24)), hash = await sha256(link);
      await this.ctx.storage.put("link", { hash, exp: Date.now() + LINK_LIFE });
      return json({ link, expires_in: LINK_LIFE / 1000 });
    }
    if (body.do === "removeall") { await this.wipe("the PC removed every phone"); return json({ ok: true }); }
    if (body.do !== "approve" && body.do !== "remove") return json({ error: "unknown request" }, 400);
    const phones = (await this.ctx.storage.get("phones")) || {};
    if (body.do === "approve") {
      if (!own(phones, id)) return json({ error: "That phone is gone. Pair it again." }, 404);
      phones[id].ok = true;
      await this.ctx.storage.put("phones", phones);
    } else {
      delete phones[id];
      await this.ctx.storage.put("phones", phones);
      for (const w of this.socks("phone").filter((x) => x.deserializeAttachment().id === id)) w.close(4002, "the PC removed this phone");
    }
    await this.status();
    return json({ phones: this.list(phones) });
  }

  // Anyone who has seen a QR code knows the room's id, so a connection that says nothing is soon closed and only a few
  // may wait at a time. The oldest makes way, so silent ones never keep the PC or a phone out.
  async fetch(req) {
    const at = Date.now(), from = net(req.headers.get("CF-Connecting-IP") || "local");
    const waiting = this.ctx.getWebSockets().filter((w) => w.readyState <= 1).map((w) => ({ w, a: w.deserializeAttachment() || {} }))
      .filter((x) => !x.a.role).sort((x, y) => (x.a.at || 0) - (y.a.at || 0));
    const out = new Set(waiting.filter((x) => at - (x.a.at || 0) > HELLO_MS));
    for (const [list, max] of [[waiting.filter((x) => x.a.from === from), MAX_WAITING_EACH], [waiting, MAX_WAITING]]) {
      const left = list.filter((x) => !out.has(x));
      left.slice(0, Math.max(0, left.length + 1 - max)).forEach((x) => out.add(x));
    }
    for (const { w } of out) try { w.close(4003, "no hello"); } catch { }
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server);
    server.serializeAttachment({ role: null, at, from });
    return new Response(null, { status: 101, webSocket: client });
  }

  async hello(ws, msg) {
    if (msg.t !== "hello") return ws.close(4001, "not paired");
    if (msg.role === "pc") {
      if (!(await this.pcOk(msg.secret))) return ws.close(4001, "not paired");
      for (const old of this.socks("pc")) if (old !== ws) old.close(4000, "replaced by a newer connection");
      ws.serializeAttachment({ role: "pc" });
      return this.status();
    }
    if (msg.role !== "phone") return ws.close(4001, "not paired");
    if (this.socks("phone").filter((w) => w.deserializeAttachment().id !== msg.phone).length >= MAX_PHONES) return ws.close(4003, "too many phones are connected");
    if (msg.link) {
      // The hashes first: between reading the link or the phones and writing them back nothing else may be waited for,
      // or two phones could use one link, or a phone removed meanwhile would come back.
      const id = hex(rand(8)), secret = b64url(rand(32));
      const [asked, hash] = [await sha256(msg.link), await sha256(secret)];
      const st = await this.ctx.storage.get(["link", "phones"]), link = st.get("link"), phones = st.get("phones") || {};
      if (!link || link.exp < Date.now() || !same(asked, link.hash)) return ws.close(4001, "This code was already used or has run out. Make a new one on the PC.");
      const wait = Object.entries(phones).filter(([, p]) => !p.ok).sort((a, b) => a[1].made - b[1].made);
      if (Object.keys(phones).length >= MAX_PAIRED) { if (!wait.length) return ws.close(4001, "This PC has too many phones. Remove one there first."); delete phones[wait[0][0]]; }
      const code = String(1000 + (new Uint32Array(rand(4).buffer)[0] % 9000));
      phones[id] = { hash, code, ok: false, made: Date.now() };
      await this.ctx.storage.put({ link: null, phones });
      ws.serializeAttachment({ role: "phone", id });
      this.send(ws, { t: "welcome", phone: id, secret, code });
      return this.status();
    }
    const given = await sha256(msg.secret || "");
    const p = own((await this.ctx.storage.get("phones")) || {}, String(msg.phone || ""));
    if (!p || !same(given, p.hash)) return ws.close(4001, "not paired");
    for (const old of this.socks("phone")) if (old !== ws && old.deserializeAttachment().id === msg.phone) old.close(4000, "replaced by a newer connection");
    ws.serializeAttachment({ role: "phone", id: msg.phone });
    return this.status();
  }

  // The room's hourly allowance, so nobody can use it as a free tunnel.
  over(n) {
    const now = Date.now();
    if (now - this.used.at > HOUR) { this.used = { at: now, n: 0 }; this.kept = -KEEP_EVERY; }
    this.used.n += n;
    if (this.used.n - this.kept >= KEEP_EVERY) { this.kept = this.used.n; this.ctx.storage.put("used", { ...this.used }); }
    return this.used.n > MAX_HOUR;
  }

  async webSocketMessage(ws, raw) {
    if (ws.readyState !== 1) return;
    const text = typeof raw === "string", me = ws.deserializeAttachment() || {};
    if ((text ? raw.length : raw.byteLength) > MAX_FRAME) return ws.close(1009, "too large");
    if (!me.role && !text) return ws.close(4001, "not paired");
    let msg = null;
    if (text) { try { msg = JSON.parse(raw); } catch { } if (!msg || typeof msg !== "object") return ws.close(1003, "bad message"); }
    if (!me.role) return this.hello(ws, msg);
    if (this.over(text ? raw.length : raw.byteLength)) return ws.close(4003, "too much data this hour");
    const phones = (await this.ctx.storage.get("phones")) || {};
    if (me.role === "phone") {
      const p = own(phones, me.id);
      if (!p) return ws.close(4002, "the PC removed this phone");
      if (text && msg.t === "forget") {    // the phone removes itself
        delete phones[me.id];
        await this.ctx.storage.put("phones", phones);
        ws.close(4002, "pairing removed");
        return this.status();
      }
      const pc = this.socks("pc")[0];
      if (!p.ok || !pc) return this.send(ws, { t: "status", pc: !!pc, approved: !!p.ok, code: p.code });
      if (!text) {
        const out = new Uint8Array(8 + raw.byteLength);
        for (let i = 0; i < 8; i++) out[i] = parseInt(me.id.slice(i * 2, i * 2 + 2), 16);
        out.set(new Uint8Array(raw), 8);
        return this.send(pc, out);
      }
      if (msg.t === "msg") this.send(pc, { ...msg, from: me.id });
      return;
    }
    // From the PC, to one phone it approved.
    const to = text ? String(msg.to || "") : raw.byteLength > 8 ? hex(new Uint8Array(raw, 0, 8)) : "";
    if (!own(phones, to)?.ok || (text && msg.t !== "msg")) return;
    for (const w of this.socks("phone").filter((x) => x.deserializeAttachment().id === to)) this.send(w, text ? { ...msg, to: undefined } : new Uint8Array(raw.slice(8)));
  }

  // The PC hears which phones are paired and here; each phone, whether it is approved and the PC is here.
  async status() {
    const phones = (await this.ctx.storage.get("phones")) || {}, pc = this.socks("pc")[0];
    this.send(pc, { t: "status", phones: this.list(phones) });
    for (const w of this.socks("phone")) {
      const p = own(phones, w.deserializeAttachment().id);
      if (p) this.send(w, { t: "status", pc: !!pc, approved: !!p.ok, code: p.code });
    }
  }

  async webSocketClose(ws) { if ((ws.deserializeAttachment() || {}).role) await this.status(); }
  async webSocketError(ws) { if ((ws.deserializeAttachment() || {}).role) await this.status(); }
}
