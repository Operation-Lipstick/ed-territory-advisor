// ED Territory Advisor squadron sync server (Cloudflare Worker + D1).
//
// One campaign is shared by a group of commanders. The owner creates it and
// gets a join code; anyone with the code can join. Each member gets a private
// token that the plugin stores locally. Only in-game commander names and
// campaign data are stored: no emails, accounts or IP addresses.

const MAX_BODY = 256 * 1024;
const MAX_BATCH = 500;
const MAX_ROW = 4000;
const MAX_MEMBERS = 100;
const MAX_ROWS_PER_DAY = 5000;   // per member, across work, observations, outcomes and bookmarks
const MAX_BOOKMARKS = 300;        // shared map bookmarks per campaign
const MAX_MY_BOOKMARKS = 50;      // of those, per member
const VIEW_KINDS = ["system", "faction", "power", "sector", "galaxy"];
const VIEW_OVERLAYS = ["targets", "recs", "conflicts", "states", "pp", "changes", "you", "team", "route", "grid", "systems"];
const CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"; // no 0/O, 1/I/L
const SHARED_FIELDS = [
  "our_faction", "target_faction", "our_power", "target_power", "goal",
  "home_system", "targets", "strategy", "strategy_started", "squad_goal",
];

class HttpError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

const now = () => new Date().toISOString().slice(0, 16).replace("T", " ");

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status, headers: { "content-type": "application/json; charset=utf-8" },
  });
}

function randomToken(bytes = 32) {
  const b = crypto.getRandomValues(new Uint8Array(bytes));
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function randomCode() {
  const b = crypto.getRandomValues(new Uint8Array(8));
  const c = [...b].map((x) => CODE_ALPHABET[x % CODE_ALPHABET.length]).join("");
  return `${c.slice(0, 4)}-${c.slice(4)}`;
}

function normCode(code) {
  const c = String(code || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  return c.length === 8 ? `${c.slice(0, 4)}-${c.slice(4)}` : "";
}

async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, "0")).join("");
}

function clip(v, n = 120) {
  return v == null ? null : String(v).slice(0, n);
}

function commanderName(v) {
  const s = String(v || "").trim().replace(/\s+/g, " ").slice(0, 40);
  if (!s) throw new HttpError(400, "Commander name is required.");
  return s;
}

function cleanSettings(input) {
  const out = {};
  for (const k of SHARED_FIELDS) {
    if (!(k in (input || {}))) continue;
    const v = input[k];
    if (k === "targets") {
      out[k] = Array.isArray(v) ? v.slice(0, 200).map((s) => clip(s, 80)).filter(Boolean) : [];
    } else if (k === "squad_goal") {
      if (v && typeof v === "object") {
        out[k] = {
          activity: clip(v.activity, 20), count: Math.max(1, Math.min(100000, parseInt(v.count) || 1)),
          faction: clip(v.faction, 80) || "", system: clip(v.system, 80) || "",
          started: clip(v.started, 16) || now(),
        };
      } else out[k] = null;
    } else {
      out[k] = v == null || v === "" ? null : clip(v, 200);
    }
  }
  return out;
}

// Keep only flat, short fields so every stored row parses back and stays small.
function cleanRow(r) {
  if (!r || typeof r !== "object" || Array.isArray(r)) return null;
  const out = {};
  for (const [k, v] of Object.entries(r).slice(0, 30)) {
    const key = String(k).slice(0, 30);
    if (key === "effects" && v && typeof v === "object" && !Array.isArray(v)) {
      const eff = {};
      for (const [f, n] of Object.entries(v).slice(0, 20)) {
        if (Number.isFinite(n)) eff[String(f).slice(0, 80)] = n;
      }
      out[key] = eff;
    } else if (typeof v === "string") {
      out[key] = v.slice(0, 200);
    } else if ((typeof v === "number" && Number.isFinite(v)) || typeof v === "boolean" || v === null) {
      out[key] = v;
    }
  }
  return out;
}

// A map view as the plugin's map sends it: selection, camera and filters, nothing else.
function cleanView(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const vec = (a) => (Array.isArray(a) && a.length === 3 &&
    a.every((n) => typeof n === "number" && Number.isFinite(n) && Math.abs(n) <= 100000)
    ? a.map((n) => Math.round(n * 100) / 100) : null);
  const cam = v.cam && typeof v.cam === "object" ? v.cam : {};
  const pos = vec(cam.pos), tgt = vec(cam.tgt);
  if (!pos || !tgt) return null;
  const out = {
    v: 1, cam: { pos, tgt }, view: v.view === "flat" ? "flat" : "3d", color: v.color === "faction" ? "faction" : "power",
    op: v.op === "lead" ? "lead" : "inf", height: [0, 25, 50, 100, 250].includes(v.height) ? v.height : 0,
    hidden: Array.isArray(v.hidden) ? [...new Set(v.hidden.filter((h) => Number.isInteger(h) && h >= -2 && h < 12))].slice(0, 14) : [],
    ov: {}, sel: null,
  };
  if (v.ov && typeof v.ov === "object") for (const k of VIEW_OVERLAYS) if (k in v.ov) out.ov[k] = !!v.ov[k];
  const s = v.sel;
  if (s && typeof s === "object" && VIEW_KINDS.includes(s.kind)) {
    if (s.kind === "sector") {
      if (Number.isInteger(s.ix) && Number.isInteger(s.iz) && Math.abs(s.ix) <= 1000 && Math.abs(s.iz) <= 1000) {
        out.sel = { kind: "sector", ix: s.ix, iz: s.iz };
      }
    } else if (s.kind === "galaxy") out.sel = { kind: "galaxy" };
    else {
      const name = String(s.name || "").trim().slice(0, 80);
      if (name) out.sel = { kind: s.kind, name };
    }
  }
  return out;
}

async function sameSecret(a, b) {
  return (await sha256(String(a || ""))) === (await sha256(String(b || "")));
}

// Rate limits use Cloudflare's rate limiting binding when it is configured.
// Counters live in Cloudflare's memory only; nothing is written to the database.
async function limit(binding, key) {
  if (!binding || !key) return;
  const { success } = await binding.limit({ key });
  if (!success) throw new HttpError(429, "Too many requests. Try again in a minute.");
}

function clientKey(request) {
  return request.headers.get("cf-connecting-ip") || "";
}

function isNameClash(e) {
  return /UNIQUE constraint failed: .*members/i.test(String(e && e.message));
}

async function readBody(request) {
  // Refuse a declared oversize body before reading it into memory.
  const declared = parseInt(request.headers.get("content-length") || "0");
  if (declared > MAX_BODY) throw new HttpError(413, "Request too large.");
  const text = await request.text();
  if (text.length > MAX_BODY) throw new HttpError(413, "Request too large.");
  if (!text) return {};
  try { return JSON.parse(text); } catch { throw new HttpError(400, "Body must be JSON."); }
}

async function auth(request, env) {
  const h = request.headers.get("authorization") || "";
  const token = h.startsWith("Bearer ") ? h.slice(7).trim() : "";
  if (!token) throw new HttpError(401, "Missing token.");
  const me = await env.DB.prepare(
    "SELECT m.*, c.name AS campaign_name FROM members m JOIN campaigns c ON c.id = m.campaign_id " +
    "WHERE m.token_hash = ? AND m.removed = 0").bind(await sha256(token)).first();
  if (!me) throw new HttpError(401, "Not a member of this campaign (removed, or the token is wrong).");
  await limit(env.MEMBER_LIMIT, me.id);
  // Only write when the minute changed, to keep database writes low.
  await env.DB.prepare("UPDATE members SET last_seen = ? WHERE id = ? AND last_seen != ?").bind(now(), me.id, now()).run();
  return me;
}

function requireRole(me, roles) {
  if (!roles.includes(me.role)) throw new HttpError(403, `Only the ${roles.join(" or ")} can do that.`);
}

async function newMember(env, campaignId, commander, role) {
  const token = randomToken();
  const id = randomToken(9);
  await env.DB.prepare(
    "INSERT INTO members (id, campaign_id, commander, role, token_hash, joined, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?)")
    .bind(id, campaignId, commander, role, await sha256(token), now(), now()).run();
  return { id, token };
}

async function goalProgress(env, campaignId, settings) {
  const g = settings.squad_goal;
  if (!g || !g.activity) return null;
  const rows = await env.DB.prepare(
    "SELECT w.faction, w.system, m.commander FROM work w JOIN members m ON m.id = w.member_id " +
    "WHERE w.campaign_id = ? AND w.kind = ? AND w.time >= ?").bind(campaignId, g.activity, g.started || "").all();
  const per = {};
  let done = 0;
  for (const r of rows.results) {
    if (g.faction && !(r.faction || "").toLowerCase().includes(g.faction.toLowerCase())) continue;
    if (g.system && (r.system || "").toLowerCase() !== g.system.toLowerCase()) continue;
    done += 1;
    per[r.commander] = (per[r.commander] || 0) + 1;
  }
  return { ...g, done, by_commander: per };
}

async function campaignView(env, me) {
  const c = await env.DB.prepare("SELECT * FROM campaigns WHERE id = ?").bind(me.campaign_id).first();
  const settings = JSON.parse(c.settings || "{}");
  const members = (await env.DB.prepare(
    "SELECT id, commander, role, joined, last_seen FROM members WHERE campaign_id = ? AND removed = 0 ORDER BY joined")
    .bind(me.campaign_id).all()).results;
  return {
    campaign_id: c.id, name: c.name, settings, updated: c.updated, members,
    me: { id: me.id, commander: me.commander, role: me.role },
    join_code: me.role === "member" ? null : c.join_code,
    goal: await goalProgress(env, c.id, settings),
  };
}

// ------------------------------------------------------------------ routes ---

async function createCampaign(request, env) {
  await limit(env.PUBLIC_LIMIT, clientKey(request));
  // With a CREATE_KEY secret set, only people who have the key can create campaigns.
  if (env.CREATE_KEY && !(await sameSecret(request.headers.get("x-create-key"), env.CREATE_KEY))) {
    throw new HttpError(403, "This server needs a create key to start a campaign.");
  }
  const body = await readBody(request);
  const name = clip(String(body.name || "").trim(), 60) || "Campaign";
  const commander = commanderName(body.commander);
  const id = randomToken(12);
  let code = randomCode();
  for (let i = 0; i < 5; i++) {
    const clash = await env.DB.prepare("SELECT 1 FROM campaigns WHERE join_code = ?").bind(code).first();
    if (!clash) break;
    code = randomCode();
  }
  await env.DB.prepare("INSERT INTO campaigns (id, name, join_code, settings, created, updated) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(id, name, code, JSON.stringify(cleanSettings(body.settings)), now(), now()).run();
  const m = await newMember(env, id, commander, "owner");
  return json({ campaign_id: id, name, join_code: code, member_id: m.id, token: m.token, role: "owner" }, 201);
}

async function joinCampaign(request, env) {
  await limit(env.PUBLIC_LIMIT, clientKey(request));
  const body = await readBody(request);
  const code = normCode(body.join_code);
  const commander = commanderName(body.commander);
  const c = code && await env.DB.prepare("SELECT * FROM campaigns WHERE join_code = ?").bind(code).first();
  if (!c) throw new HttpError(404, "No campaign with that join code.");
  const count = await env.DB.prepare("SELECT COUNT(*) AS n FROM members WHERE campaign_id = ? AND removed = 0")
    .bind(c.id).first();
  if (count.n >= MAX_MEMBERS) throw new HttpError(409, "This campaign is full.");
  // Names identify members in remove/promote, so they must be unique per campaign.
  const taken = await env.DB.prepare(
    "SELECT 1 FROM members WHERE campaign_id = ? AND removed = 0 AND lower(commander) = lower(?)")
    .bind(c.id, commander).first();
  if (taken) throw new HttpError(409, "A commander with that name is already in this campaign.");
  let m;
  try {
    m = await newMember(env, c.id, commander, "member");
  } catch (e) {
    if (isNameClash(e)) throw new HttpError(409, "A commander with that name is already in this campaign.");
    throw e;
  }
  return json({ campaign_id: c.id, name: c.name, member_id: m.id, token: m.token, role: "member",
    settings: JSON.parse(c.settings || "{}") }, 201);
}

async function patchCampaign(request, env, me) {
  requireRole(me, ["owner", "officer"]);
  const body = await readBody(request);
  const c = await env.DB.prepare("SELECT settings FROM campaigns WHERE id = ?").bind(me.campaign_id).first();
  const settings = { ...JSON.parse(c.settings || "{}"), ...cleanSettings(body.settings) };
  const name = body.name ? clip(String(body.name).trim(), 60) : null;
  await env.DB.prepare("UPDATE campaigns SET settings = ?, name = COALESCE(?, name), updated = ? WHERE id = ?")
    .bind(JSON.stringify(settings), name, now(), me.campaign_id).run();
  return json(await campaignView(env, me));
}

async function newCode(env, campaignId) {
  let code = randomCode();
  for (let i = 0; i < 5; i++) {
    const clash = await env.DB.prepare("SELECT 1 FROM campaigns WHERE join_code = ?").bind(code).first();
    if (!clash) break;
    code = randomCode();
  }
  await env.DB.prepare("UPDATE campaigns SET join_code = ?, updated = ? WHERE id = ?").bind(code, now(), campaignId).run();
  return code;
}

async function rotateCode(env, me) {
  requireRole(me, ["owner", "officer"]);
  return json({ join_code: await newCode(env, me.campaign_id) });
}

async function findMember(env, me, who) {
  const rows = (await env.DB.prepare(
    "SELECT id, commander, role FROM members WHERE campaign_id = ? AND removed = 0").bind(me.campaign_id).all()).results;
  const w = String(who || "").toLowerCase();
  const byId = rows.find((r) => r.id === who);
  if (byId) return byId;
  const named = rows.filter((r) => r.commander.toLowerCase() === w);
  if (named.length > 1) throw new HttpError(409, "More than one member has that name; use their member id.");
  if (!named.length) throw new HttpError(404, "No member by that name.");
  return named[0];
}

async function removeMember(request, env, me) {
  requireRole(me, ["owner", "officer"]);
  const body = await readBody(request);
  const m = await findMember(env, me, body.member);
  if (m.role === "owner") throw new HttpError(403, "The owner cannot be removed.");
  if (me.role === "officer" && m.role !== "member") throw new HttpError(403, "Officers can only remove members.");
  await env.DB.prepare("UPDATE members SET removed = 1 WHERE id = ?").bind(m.id).run();
  // The removed commander knows the join code, so it is replaced right away.
  return json({ removed: m.commander, join_code: await newCode(env, me.campaign_id) });
}

async function setRole(request, env, me) {
  requireRole(me, ["owner"]);
  const body = await readBody(request);
  const role = String(body.role || "");
  if (!["officer", "member"].includes(role)) throw new HttpError(400, "Role must be officer or member.");
  const m = await findMember(env, me, body.member);
  if (m.role === "owner") throw new HttpError(403, "The owner's role cannot change.");
  await env.DB.prepare("UPDATE members SET role = ? WHERE id = ?").bind(role, m.id).run();
  return json({ commander: m.commander, role });
}

async function leave(env, me) {
  if (me.role === "owner") {
    const other = await env.DB.prepare(
      "SELECT id, commander FROM members WHERE campaign_id = ? AND removed = 0 AND id != ? " +
      "ORDER BY CASE role WHEN 'officer' THEN 0 ELSE 1 END, joined LIMIT 1").bind(me.campaign_id, me.id).first();
    if (other) await env.DB.prepare("UPDATE members SET role = 'owner' WHERE id = ?").bind(other.id).run();
    await env.DB.prepare("UPDATE members SET removed = 1 WHERE id = ?").bind(me.id).run();
    return json({ left: true, new_owner: other ? other.commander : null });
  }
  await env.DB.prepare("UPDATE members SET removed = 1 WHERE id = ?").bind(me.id).run();
  return json({ left: true });
}

async function postRows(request, env, me, table) {
  const body = await readBody(request);
  const rows = Array.isArray(body.rows) ? body.rows.slice(0, MAX_BATCH) : [];
  // Daily row allowance per member, so one member cannot use up the free plan.
  // Check and count in one statement, so parallel requests cannot slip past the cap.
  if (rows.length) {
    const day = now().slice(0, 10);
    const res = await env.DB.prepare(
      "UPDATE members SET rows_today = (CASE WHEN rows_day = ?1 THEN rows_today ELSE 0 END) + ?2, rows_day = ?1 " +
      "WHERE id = ?3 AND (CASE WHEN rows_day = ?1 THEN rows_today ELSE 0 END) + ?2 <= ?4")
      .bind(day, rows.length, me.id, MAX_ROWS_PER_DAY).run();
    if (!res.meta?.changes) {
      throw new HttpError(429, "Daily sync allowance used up for this commander. The rest is sent tomorrow.");
    }
  }
  const stmts = [];
  for (const raw of rows) {
    const r = cleanRow(raw);
    if (!r) continue;
    const data = JSON.stringify(r);
    if (data.length > MAX_ROW) continue;  // never store a cut-off (unparseable) row
    if (table === "work") {
      if (!r.client_id) continue;
      stmts.push(env.DB.prepare(
        "INSERT OR IGNORE INTO work (campaign_id, member_id, client_id, time, system, faction, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
        .bind(me.campaign_id, me.id, clip(r.client_id, 64), clip(r.utc, 16) || now(),
          clip(r.system, 80), clip(r.faction, 80), clip(r.kind, 20), data));
    } else if (table === "observations") {
      if (!r.system || !r.faction) continue;
      stmts.push(env.DB.prepare(
        "INSERT OR IGNORE INTO observations (campaign_id, member_id, system, faction, day, data) VALUES (?, ?, ?, ?, ?, ?)")
        .bind(me.campaign_id, me.id, clip(r.system, 80), clip(r.faction, 80), clip(r.utc || r.time, 10) || now().slice(0, 10), data));
    } else {
      if (!r.client_id) continue;
      stmts.push(env.DB.prepare(
        "INSERT OR IGNORE INTO outcomes (campaign_id, member_id, client_id, data) VALUES (?, ?, ?, ?)")
        .bind(me.campaign_id, me.id, clip(r.client_id, 64), data));
    }
  }
  let added = 0;
  for (let i = 0; i < stmts.length; i += 50) {
    const res = await env.DB.batch(stmts.slice(i, i + 50));
    added += res.reduce((n, r) => n + (r.meta?.changes || 0), 0);
  }
  const out = { received: rows.length, added };
  if (table === "work") {
    const c = await env.DB.prepare("SELECT settings FROM campaigns WHERE id = ?").bind(me.campaign_id).first();
    out.goal = await goalProgress(env, me.campaign_id, JSON.parse(c.settings || "{}"));
  }
  return json(out);
}

async function getRows(url, env, me, table) {
  const after = parseInt(url.searchParams.get("after") || "0") || 0;
  const pageSize = Math.max(1, Math.min(1000, parseInt(url.searchParams.get("limit") || "500") || 500));
  const res = await env.DB.prepare(
    `SELECT t.seq, t.member_id, t.data, m.commander FROM ${table} t LEFT JOIN members m ON m.id = t.member_id ` +
    "WHERE t.campaign_id = ? AND t.seq > ? ORDER BY t.seq LIMIT ?").bind(me.campaign_id, after, pageSize).all();
  const rows = [];
  for (const r of res.results) {
    let data;
    try { data = JSON.parse(r.data); } catch { continue; }  // skip a damaged row instead of failing the sync
    rows.push({ ...data, seq: r.seq, member_id: r.member_id, commander: r.commander });
  }
  const last = res.results.length ? res.results[res.results.length - 1].seq : after;
  return json({ rows, last, more: res.results.length === pageSize });
}

// ------------------------------------------------------------- bookmarks ---

async function shareBookmark(request, env, me) {
  const body = await readBody(request);
  const id = String(body.id || "");
  if (!/^[0-9a-f]{12}$/.test(id)) throw new HttpError(400, "Bookmark id must be 12 hex characters.");
  const name = String(body.name || "").trim().replace(/\s+/g, " ").slice(0, 60) || "Bookmark";
  const view = cleanView(body.view);
  if (!view) throw new HttpError(400, "That map view is not valid.");
  const data = JSON.stringify(view);
  if (data.length > MAX_ROW) throw new HttpError(413, "That map view is too large.");
  const existing = await env.DB.prepare(
    "SELECT seq FROM bookmarks WHERE campaign_id = ? AND member_id = ? AND client_id = ?")
    .bind(me.campaign_id, me.id, id).first();
  if (!existing) {
    const counts = await env.DB.prepare(
      "SELECT COUNT(*) AS n, SUM(CASE WHEN member_id = ? THEN 1 ELSE 0 END) AS mine FROM bookmarks WHERE campaign_id = ?")
      .bind(me.id, me.campaign_id).first();
    if (counts.n >= MAX_BOOKMARKS) throw new HttpError(409, `This campaign already shares ${MAX_BOOKMARKS} bookmarks. Remove some first.`);
    if ((counts.mine || 0) >= MAX_MY_BOOKMARKS) throw new HttpError(409, `You already share ${MAX_MY_BOOKMARKS} bookmarks. Remove some first.`);
  }
  // Counts toward the daily allowance like any other synced row.
  const day = now().slice(0, 10);
  const res = await env.DB.prepare(
    "UPDATE members SET rows_today = (CASE WHEN rows_day = ?1 THEN rows_today ELSE 0 END) + 1, rows_day = ?1 " +
    "WHERE id = ?2 AND (CASE WHEN rows_day = ?1 THEN rows_today ELSE 0 END) + 1 <= ?3")
    .bind(day, me.id, MAX_ROWS_PER_DAY).run();
  if (!res.meta?.changes) throw new HttpError(429, "Daily sync allowance used up for this commander. Try again tomorrow.");
  await env.DB.prepare(
    "INSERT INTO bookmarks (campaign_id, member_id, client_id, name, data, shared) VALUES (?, ?, ?, ?, ?, ?) " +
    "ON CONFLICT (campaign_id, member_id, client_id) DO UPDATE SET name = excluded.name, data = excluded.data, shared = excluded.shared")
    .bind(me.campaign_id, me.id, id, name, data, now()).run();
  const row = await env.DB.prepare(
    "SELECT seq FROM bookmarks WHERE campaign_id = ? AND member_id = ? AND client_id = ?")
    .bind(me.campaign_id, me.id, id).first();
  return json({ shared: true, seq: row.seq, name }, existing ? 200 : 201);
}

async function listBookmarks(env, me) {
  const res = await env.DB.prepare(
    "SELECT b.seq, b.client_id, b.member_id, b.name, b.data, b.shared, m.commander FROM bookmarks b " +
    "LEFT JOIN members m ON m.id = b.member_id WHERE b.campaign_id = ? ORDER BY b.seq DESC LIMIT ?")
    .bind(me.campaign_id, MAX_BOOKMARKS).all();
  const rows = [];
  for (const r of res.results) {
    let view;
    try { view = JSON.parse(r.data); } catch { continue; }
    rows.push({ seq: r.seq, id: r.client_id, name: r.name, view, shared: r.shared,
      commander: r.commander || "a former member", mine: r.member_id === me.id });
  }
  return json({ bookmarks: rows });
}

// The member who shared a bookmark can take it back; the owner and officers can remove any.
async function removeBookmark(request, env, me) {
  const body = await readBody(request);
  const seq = parseInt(body.seq);
  const b = Number.isInteger(seq) && await env.DB.prepare(
    "SELECT seq, member_id FROM bookmarks WHERE seq = ? AND campaign_id = ?").bind(seq, me.campaign_id).first();
  if (!b) throw new HttpError(404, "No such shared bookmark.");
  if (b.member_id !== me.id) requireRole(me, ["owner", "officer"]);
  await env.DB.prepare("DELETE FROM bookmarks WHERE seq = ?").bind(b.seq).run();
  return json({ removed: true, seq: b.seq });
}

const TABLES = { work: "work", observations: "observations", outcomes: "outcomes" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "");
    const method = request.method;
    try {
      if (path === "" || path === "/v1") return json({ service: "ed-territory-sync", version: 1 });
      if (method === "POST" && path === "/v1/campaigns") return await createCampaign(request, env);
      if (method === "POST" && path === "/v1/join") return await joinCampaign(request, env);

      const me = await auth(request, env);
      if (method === "GET" && path === "/v1/campaign") return json(await campaignView(env, me));
      if (method === "PATCH" && path === "/v1/campaign") return await patchCampaign(request, env, me);
      if (method === "POST" && path === "/v1/code") return await rotateCode(env, me);
      if (method === "POST" && path === "/v1/members/remove") return await removeMember(request, env, me);
      if (method === "POST" && path === "/v1/members/role") return await setRole(request, env, me);
      if (method === "POST" && path === "/v1/leave") return await leave(env, me);
      if (method === "GET" && path === "/v1/bookmarks") return await listBookmarks(env, me);
      if (method === "POST" && path === "/v1/bookmarks") return await shareBookmark(request, env, me);
      if (method === "POST" && path === "/v1/bookmarks/remove") return await removeBookmark(request, env, me);
      const m = path.match(/^\/v1\/(work|observations|outcomes)$/);
      if (m && method === "POST") return await postRows(request, env, me, TABLES[m[1]]);
      if (m && method === "GET") return await getRows(url, env, me, TABLES[m[1]]);
      throw new HttpError(404, "Not found.");
    } catch (e) {
      if (e instanceof HttpError) return json({ error: e.message }, e.status);
      console.error(e);
      return json({ error: "Server error." }, 500);
    }
  },
};
