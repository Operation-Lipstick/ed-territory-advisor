// The system view of the Galaxy page, laid out like the game's system map: each star down the left with its planets in a
// row to the right, moons and orbital stations in a column under their planet, moons of moons to the right of theirs.
// Data from /api/sysview (Spansh, plus the player's own journals). Names are only ever shown as text.
//
// One canvas, drawn when something changes. Bodies are painted once each into a small sprite.

const GAP = 26;
const FONT = '"Bahnschrift SemiCondensed", "Bahnschrift", "Arial Narrow", "Segoe UI", sans-serif';
const fmt = (n, d = 0) => Number(n).toLocaleString('en-US', { maximumFractionDigits: d });
const plain = (s) => String(s).replace(/^\$|;$/g, '').replace(/^(SAA_SignalType_|SAA_|FSS_)/, '').replace(/_Name$/i, '').replace(/_/g, ' ')
  .replace(/([a-z])([A-Z])/g, '$1 $2').trim();

// ------------------------------------------------------------------ colours ---
const STAR = { O: '#9db8ff', B: '#b4caff', A: '#dfe8ff', F: '#fff6df', G: '#ffe49a', K: '#ffb45e', M: '#ff7a3c', L: '#d8435a', T: '#b03a86', Y: '#7a3a8c',
  N: '#cfe4ff', D: '#eef4ff', H: '#000000', C: '#ff5a30', S: '#ff8a50', W: '#a8c4ff' };
const STAR_WORD = [[/black hole/i, 'H'], [/neutron/i, 'N'], [/white dwarf/i, 'D'], [/wolf/i, 'W'], [/tauri/i, 'K'], [/herbig/i, 'A']];
// Each world: three colours from low ground to high, then how the surface is drawn.
const WORLD = [
  [/earth-like/i, ['#12386e', '#2f6b3a', '#a08a58'], { sea: 0.52, cloud: 0.45, air: '#7fc0ff' }],
  [/water world/i, ['#0f3f7a', '#1c6aa6', '#4f9ec4'], { sea: 0.7, cloud: 0.5, air: '#7fc0ff' }],
  [/ammonia world/i, ['#5a3a22', '#a8763f', '#d9b070'], { cloud: 0.35, air: '#e0b070' }],
  [/high metal/i, ['#3a2418', '#7a4a2c', '#b98a5c'], {}],
  [/metal.rich/i, ['#2a2422', '#5e4a40', '#a08872'], {}],
  [/rocky ice/i, ['#56606a', '#8e989e', '#cfd6d8'], {}],
  [/icy/i, ['#7f97a8', '#b9ccd6', '#f2f8fb'], {}],
  [/rocky/i, ['#3c342c', '#75685a', '#aa9c8a'], {}],
  [/water.*life/i, ['#28604e', '#6fae8a', '#d3e6cc'], { bands: 1 }],
  [/ammonia.*life/i, ['#7a4a2a', '#c08a50', '#ecd2a0'], { bands: 1 }],
  [/water giant/i, ['#174a78', '#3d86ad', '#a5d3e0'], { bands: 1 }],
  [/helium/i, ['#8a7a5a', '#c6b88e', '#efe8cc'], { bands: 1 }],
  [/class iii/i, ['#17356e', '#2f61a8', '#6f9fd6'], { bands: 1 }],
  [/class ii\b/i, ['#8f8a80', '#cfc8ba', '#f6f2e8'], { bands: 1 }],
  [/class iv/i, ['#2a1c18', '#5c3a2c', '#8f6248'], { bands: 1 }],
  [/class v/i, ['#2a0f0c', '#6e2418', '#c25a30'], { bands: 1 }],
  [/giant/i, ['#7a4a28', '#c48a54', '#f0d2a4'], { bands: 1 }],
];
const RING = [[/icy/i, '190,215,230'], [/metal.?rich/i, '175,150,125'], [/metallic/i, '205,170,95'], [/./, '150,125,100']];
const rgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const starKey = (b) => { for (const [re, k] of STAR_WORD) if (re.test(b.sub || '')) return k; return String(b.spectral || b.sub || 'M')[0].toUpperCase(); };
const isGiant = (b) => /giant/i.test(b.sub || '') && b.kind === 'planet';

// Smooth value noise on a lattice, seeded by the body so each keeps its own face.
function noiseOf(seed) {
  const h = (x, y, z) => { let n = Math.imul(x, 374761393) ^ Math.imul(y, 668265263) ^ Math.imul(z, 2147483647) ^ seed; n = Math.imul(n ^ (n >>> 13), 1274126177); return ((n ^ (n >>> 16)) >>> 0) / 4294967295; };
  const s = (t) => t * t * (3 - 2 * t), mix = (a, b, t) => a + (b - a) * t;
  const one = (x, y, z) => {
    const X = Math.floor(x), Y = Math.floor(y), Z = Math.floor(z), u = s(x - X), v = s(y - Y), w = s(z - Z);
    const e = (dz) => mix(mix(h(X, Y, Z + dz), h(X + 1, Y, Z + dz), u), mix(h(X, Y + 1, Z + dz), h(X + 1, Y + 1, Z + dz), u), v);
    return mix(e(0), e(1), w);
  };
  return (x, y, z) => one(x, y, z) * 0.53 + one(x * 2.1, y * 2.1, z * 2.1) * 0.27 + one(x * 4.3, y * 4.3, z * 4.3) * 0.13 + one(x * 8.7, y * 8.7, z * 8.7) * 0.07;
}

function sprite(b) {
  const D = b.kind === 'star' || b.r > 24 ? 176 : 96, c = document.createElement('canvas');
  c.width = c.height = D;
  const g = c.getContext('2d'), img = g.createImageData(D, D), px = img.data;
  let seed = 7;
  for (const ch of String(b.name || b.id)) seed = Math.imul(seed ^ ch.charCodeAt(0), 16777619);
  const noise = noiseOf(seed), R = D / 2 - 1;
  const star = b.kind === 'star', base = star ? rgb(STAR[starKey(b)] || STAR.M) : null;
  const world = star ? null : (WORLD.find(([re]) => re.test(b.sub || '')) || [0, ['#3c342c', '#75685a', '#aa9c8a'], {}]);
  const cols = world && world[1].map(rgb), how = world ? world[2] : {}, hot = !star && (b.temp || 0) > 1100 && !how.bands;
  const L = [-0.5, -0.36, 0.79];      // lit from the star's side
  for (let y = 0; y < D; y++) for (let x = 0; x < D; x++) {
    const nx = (x - D / 2 + 0.5) / R, ny = (y - D / 2 + 0.5) / R, d2 = nx * nx + ny * ny, i = (y * D + x) * 4;
    if (d2 > 1) continue;
    const nz = Math.sqrt(1 - d2);
    let col, light;
    if (star) {
      const n = noise(nx * 5 + 9, ny * 5 + 9, nz * 5 + 9), k = 0.72 + 0.5 * n;
      const core = Math.pow(nz, 0.6);
      col = base.map((v) => v * k + (255 - v) * core * 0.45); light = 0.55 + 0.45 * core;
      if (starKey(b) === 'H') { col = [0, 0, 0]; light = 1; }
    } else {
      let n = how.bands ? noise(nx * 0.7 + 3, ny * 6 + noise(nx * 3 + 5, ny * 3 + 5, nz * 3 + 5) * 1.3, nz * 0.7 + 3) : noise(nx * 2.4 + 5, ny * 2.4 + 5, nz * 2.4 + 5);
      n = Math.min(1, Math.max(0, (n - 0.26) / 0.48));
      if (how.sea && n < how.sea) col = cols[0].map((v) => v * (0.8 + 0.4 * n));
      else { const m = how.sea ? (n - how.sea) / (1 - how.sea) : n, [p, q, t] = m < 0.5 ? [cols[0], cols[1], m * 2] : [cols[1], cols[2], m * 2 - 1]; const a = how.sea && m < 0.5 ? cols[1] : p; col = a.map((v, k) => v + (q[k] - v) * t); }
      if (how.cloud) { const w = noise(nx * 3 + 30, ny * 4.5 + 30, nz * 3 + 30); const f = Math.min(1, Math.max(0, (w - 1 + how.cloud) * 6)); col = col.map((v) => v + (238 - v) * f * 0.85); }
      light = 0.1 + Math.pow(Math.max(0, nx * L[0] + ny * L[1] + nz * L[2]), 0.75) * 1.35;
      if (hot) { const f = Math.max(0, 0.36 - n) * 3; col = [col[0] + 255 * f, col[1] + 90 * f, col[2] + 15 * f]; light = Math.max(light, f); }
      const air = how.air || (b.atmosphere && !/^no /i.test(b.atmosphere) ? '#b8cce0' : null);
      if (air) { const a = rgb(air), f = Math.pow(1 - nz, 2.6) * 0.75; col = col.map((v, k) => v + (a[k] - v) * f); }
    }
    px[i] = Math.min(255, col[0] * light); px[i + 1] = Math.min(255, col[1] * light); px[i + 2] = Math.min(255, col[2] * light);
    px[i + 3] = 255 * Math.min(1, (1 - Math.sqrt(d2)) * R);
  }
  g.putImageData(img, 0, 0);
  return c;
}

// ------------------------------------------------------------------- layout ---
function radius(b) {
  if (b.kind === 'star') { const k = starKey(b); return k === 'N' || k === 'H' || k === 'D' ? 24 : Math.min(76, Math.max(32, 46 * Math.pow(b.solar_radius || 0.8, 0.3))); }
  return Math.min(46, Math.max(8, 8 * Math.pow((b.radius_km || 1500) / 1000, 0.42)));
}

// Places every body and station in one flat space; nothing overlaps, whatever the system holds.
function layout(data) {
  const byId = new Map(), kids = new Map(), out = { items: [], lines: [], belts: [], notes: [], w: 0, h: 0 };
  for (const b of data.bodies) { b.r = b.kind === 'barycentre' ? 0 : radius(b); byId.set(b.id, b); }
  for (const b of data.bodies) for (const [i, p] of (b.parents || []).entries()) {   // barycentres nobody listed as a body
    if (!byId.has(p)) byId.set(p, { id: p, kind: 'barycentre', r: 0 });
    const up = byId.get(p);                             // Spansh lists a barycentre without saying what it orbits: its members do
    if (!up.parents && b.parents.length > i + 1) up.parents = b.parents.slice(i + 1);
  }
  const main = data.bodies.find((b) => b.main) || data.bodies.find((b) => b.kind === 'star') || null;
  const roots = [];
  for (const b of byId.values()) {
    let p = (b.parents || [])[0];
    if ((p === undefined || !byId.has(p)) && b.kind === 'planet' && main) p = main.id;   // its parents were never reported
    if (p === undefined || !byId.has(p)) roots.push(b); else kids.set(p, [...(kids.get(p) || []), b]);
  }
  const far = (b) => b.axis_au ?? (b.kind === 'barycentre' ? Math.min(1e12, ...(kids.get(b.id) || []).map((k) => k.ls ?? 1e12)) : b.ls ?? 1e12) / 499;
  const sorted = (id) => (kids.get(id) || []).slice().sort((a, b) => far(a) - far(b) || a.id - b.id);
  const hasStar = (b) => b.kind === 'star' || (b.kind === 'barycentre' && (kids.get(b.id) || []).some(hasStar));
  // A barycentre of planets or moons stands for its members, tied together.
  const flat = (list) => list.flatMap((b) => (b.kind === 'barycentre' ? flat(sorted(b.id)).map((m) => ({ ...m, pair: m.pair ?? b.id })) : [{ b, pair: null }]));
  const orbital = (id) => data.stations.filter((s) => s.body === id && !s.surface).sort((a, b) => a.name.localeCompare(b.name));
  const ground = (id) => data.stations.filter((s) => s.body === id && s.surface).length;

  const put = (b, x, y, row) => { const it = { b, x, y, r: b.r, row: !!row, ground: ground(b.id) }; out.items.push(it); return it; };
  const wide = (b) => b.r * ((b.rings || []).length ? 2.1 : 1);
  const text = (b) => 14 + (short(b, data.name).length * 6.4);
  const pairs = (list, vertical) => {
    for (const p of new Set(list.map((m) => m.pair).filter((v) => v !== null))) {
      const own = list.filter((m) => m.pair === p).map((m) => m.it);
      if (own.length > 1) out.lines.push(vertical ? [own[0].x - 22, own[0].y, own[0].x - 22, own[own.length - 1].y, 'pair'] : [own[0].x, own[0].y - 48, own[own.length - 1].x, own[0].y - 48, 'pair']);
    }
  };
  // The column under a planet: stations first, then moons, each with its own moons to the right.
  function column(id, x, top) {
    let y = top, right = x + 40, last = top;
    const from = top;
    for (const s of orbital(id)) { y += 24; out.items.push({ s, x, y, r: 8 }); right = Math.max(right, x + 18 + s.name.length * 6.2); last = y; y += 10; }
    const moons = flat(sorted(id).filter((k) => !hasStar(k)));
    for (const m of moons) {
      y += m.b.r + 13;
      m.it = put(m.b, x, y); last = y;
      let sx = x + wide(m.b) + text(m.b) + 12;
      right = Math.max(right, sx);
      let low = y + m.b.r;
      for (const s of orbital(m.b.id)) { low += 22; out.items.push({ s, x: x + 24, y: low, r: 7 }); right = Math.max(right, x + 42 + s.name.length * 6.2); low += 8; }
      const subs = flat(sorted(m.b.id));
      const tie = [x + m.b.r, y, 0, y];
      if (subs.length) out.lines.push(tie);
      for (const n of subs) { sx += n.b.r + 8; n.it = put(n.b, sx, y); tie[2] = sx; const c = column(n.b.id, sx, y + n.b.r); low = Math.max(low, c.y); sx = Math.max(sx + n.b.r + text(n.b), c.right) + 8; right = Math.max(right, sx); }
      y = low + 8;
    }
    pairs(moons, true);
    if (last > from) out.lines.push([x, from, x, last]);
    return { y, right };
  }
  let top = 70;
  function row(star, planets, label) {
    const y = top + 60, x0 = 100;
    let x = x0, low = y + 60;
    if (star) { put(star, x0, y, true); low = y + star.r + 34; const c = orbital(star.id); let sy = y + star.r + 26; for (const s of c) { sy += 22; out.items.push({ s, x: x0 - 60, y: sy, r: 8 }); x = Math.max(x, x0 - 40 + s.name.length * 6.2); low = Math.max(low, sy + 20); } x = Math.max(x, x0 + star.r + 46); }
    else { out.notes.push({ x: x0 - 70, y: y + 4, t: label }); x = x0 + 80; }
    const from = star ? x0 + star.r : x0 + 70;
    const list = flat(planets);
    const rocks = ((star && star.belts) || []).map((k) => ({ belt: k, at: k.inner_km / 149597870.7 }));
    let end = from;
    const all = [...list.map((m) => ({ m, at: far(m.b) })), ...rocks].sort((a, b) => a.at - b.at);
    for (const e of all) {
      if (e.belt) { x += 16; out.belts.push({ k: e.belt, x, y }); end = x; x += 26; continue; }
      const b = e.m.b, half = Math.max(wide(b), 14);
      x += half + GAP;
      e.m.it = put(b, x, y, true); end = x;
      const c = column(b.id, x, y + b.r + 20);
      low = Math.max(low, c.y);
      x = Math.max(x + half + 12, x + text(b) / 2, c.right);
    }
    pairs(list, false);
    if (end > from) out.lines.push([from, y, end, y]);
    out.w = Math.max(out.w, x + 40);
    top = low + 26;
  }
  function stars(b) {
    const own = sorted(b.id);
    if (b.kind === 'star') { row(b, own.filter((k) => !hasStar(k))); own.filter(hasStar).forEach(stars); return; }
    own.filter(hasStar).forEach(stars);
    const shared = own.filter((k) => !hasStar(k));
    if (shared.length) {
      const names = []; const walk = (k) => { if (k.kind === 'star') names.push(short(k, data.name)); else sorted(k.id).filter(hasStar).forEach(walk); };
      own.filter(hasStar).forEach(walk);
      row(null, shared, names.length ? `Around ${names.join(' and ')}` : 'No star known');
    }
  }
  const lead = roots.filter(hasStar), rest = roots.filter((b) => !hasStar(b) && (b.kind !== 'barycentre' || kids.has(b.id)));
  lead.sort((a, b) => a.id - b.id).forEach(stars);
  if (rest.length) row(null, rest, 'No star known');
  out.h = top;
  return out;
}

// "Sol 3 a" in Sol is "3 a"; a body with its own name (Earth) keeps it.
function short(b, system) {
  const n = String(b.name || '');
  if (n === system) return n;
  return n.toLowerCase().startsWith(system.toLowerCase() + ' ') ? n.slice(system.length + 1) : n;
}

// -------------------------------------------------------------------- facts ---
const pct = (o) => Object.entries(o || {}).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${fmt(v, 1)}%`).join(', ');
const days = (d) => { const a = Math.abs(d); return a < 2 ? `${fmt(a * 24, 1)} hours` : `${fmt(a, 1)} days`; };
const ls = (v) => `${fmt(v, v < 100 ? 2 : 0)} ls`;
function facts(b) {
  const r = [], add = (k, v) => { if (v !== undefined && v !== null && v !== '') r.push([k, v]); };
  add('Type', b.sub);
  if (b.ls !== undefined) add('Arrival distance', b.main ? 'Arrival star' : ls(b.ls));
  if (b.kind === 'star') {
    add('Spectral class', [b.spectral, b.luminosity].filter(Boolean).join(' '));
    if (b.age) add('Age', `${fmt(b.age)} million years`);
    if (b.solar_masses) add('Solar masses', fmt(b.solar_masses, 4));
    if (b.solar_radius) add('Solar radius', fmt(b.solar_radius, 4));
  } else {
    if (b.earth_masses) add('Earth masses', fmt(b.earth_masses, 4));
    if (b.radius_km) add('Radius', `${fmt(b.radius_km)} km`);
    if (b.gravity) add('Gravity', `${fmt(b.gravity, 2)} g`);
    add('Landable', b.landable === true ? 'Yes' : b.landable === false ? 'No' : null);
  }
  if (b.temp) add('Surface temperature', `${fmt(b.temp)} K`);
  if (b.kind !== 'star') {
    if (b.pressure) add('Surface pressure', `${fmt(b.pressure, 2)} atmospheres`);
    if (!isGiant(b)) add('Volcanism', b.volcanism || 'No volcanism');
    if (!isGiant(b)) add('Atmosphere', b.atmosphere || (b.atmosphere_mix ? 'Yes' : 'No atmosphere'));
    add('Atmosphere makeup', pct(b.atmosphere_mix));
    add('Made of', pct(b.made_of));
    add('Terraforming', b.terraforming);
  }
  if (b.period_d) add('Orbital period', days(b.period_d));
  if (b.axis_au) add('Semi-major axis', b.axis_au < 0.1 ? ls(b.axis_au * 499.005) : `${fmt(b.axis_au, 2)} AU`);
  if (b.ecc !== undefined) add('Orbital eccentricity', fmt(b.ecc, 4));
  if (b.incl !== undefined) add('Orbital inclination', `${fmt(b.incl, 2)} degrees`);
  if (b.peri !== undefined) add('Argument of periapsis', `${fmt(b.peri, 2)} degrees`);
  if (b.rot_d) add('Rotational period', days(b.rot_d) + (b.tidal ? ' (tidally locked)' : ''));
  if (b.tilt !== undefined) add('Axial tilt', `${fmt(b.tilt * 180 / Math.PI, 2)} degrees`);
  add('Reserves', b.reserve);
  for (const k of [...(b.rings || []), ...(b.belts || [])]) {
    add(k.name.split(' ').slice(-2).join(' ') || 'Ring', `${k.type || 'Unknown type'}, ${fmt(k.inner_km)} to ${fmt(k.outer_km)} km`
      + (k.hotspots && Object.keys(k.hotspots).length ? `. Hotspots: ${Object.entries(k.hotspots).map(([n, c]) => `${plain(n)} ${c}`).join(', ')}` : ''));
  }
  if (b.signals) add('Signals', Object.entries(b.signals).map(([n, c]) => `${plain(n)} ${c}`).join(', '));
  if (b.genuses && b.genuses.length) add('Life', b.genuses.map((g) => plain(g).replace(/^Codex Ent /, '').replace(/ Genus$/, '')).join(', '));
  add('Materials', pct(b.materials));
  add('Data from', b.own_scan ? 'your own scan' : b.updated);
  return r;
}

// --------------------------------------------------------------------- view ---
// opts: api(path), name, plot(name), star(name), action(action, detail), close()
export function openSystemView(root, opts) {
  const h = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const btn = (text, fn, cls) => { const b = h('button', cls, text); b.type = 'button'; b.addEventListener('click', fn); return b; };
  const box = h('section', 'sysv'); box.setAttribute('aria-label', `System view of ${opts.name}`);
  const bar = h('header', 'sysv-bar'), canvas = h('canvas', 'sysv-canvas'), side = h('aside', 'sysv-side'), msg = h('p', 'sysv-msg');
  const title = h('h2', 'sysv-title', opts.name), infoBtn = btn('System info', () => pick(null, true));
  msg.setAttribute('role', 'status'); side.setAttribute('aria-live', 'polite');
  bar.append(btn('Back to galaxy', close, 'sysv-back'), title, infoBtn, btn('Fit', () => { fit(); }), btn('Refresh', () => load(true)));
  const main = h('div', 'sysv-main');
  main.append(canvas, side);
  box.append(bar, main, msg);
  root.append(box);
  const g = canvas.getContext('2d'), sprites = new Map();
  let data = null, map = null, sel = null, hover = null, k = 1, ox = 0, oy = 0, queued = false, alive = true;

  function draw() { if (!queued && alive) { queued = true; requestAnimationFrame(paint); } }
  function line(x1, y1, x2, y2) { g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke(); }
  function ring(it, front) {
    const rings = it.b.rings || [];
    rings.forEach((r, i) => {
      const [, c] = RING.find(([re]) => re.test(r.type || 'x')), R = (it.b.radius_km || 1);
      const inner = Math.min(1.9, Math.max(1.18 + i * 0.2, r.inner_km / R * 0.75)), outer = Math.min(2.1, Math.max(inner + 0.12, r.outer_km / R * 0.75));
      const a = front ? 0 : Math.PI, z = a + Math.PI;
      g.fillStyle = `rgba(${c},${0.62 - i * 0.12})`; g.beginPath();
      g.ellipse(it.x, it.y, it.r * outer, it.r * outer * 0.24, -0.16, a, z); g.ellipse(it.x, it.y, it.r * inner, it.r * inner * 0.24, -0.16, z, a, true); g.fill();
    });
  }
  // Station marks: a ring with spokes for starports, a bar for outposts, a dome for places on the ground.
  function station(it) {
    const t = it.s.type || '', { x, y, r } = it;
    g.strokeStyle = it === hover || it === sel ? '#ffffff' : '#6fd2ff'; g.lineWidth = 1.6; g.beginPath();
    if (/outpost/i.test(t)) { g.moveTo(x - r, y); g.lineTo(x + r, y); g.rect(x - 3, y - 5, 6, 10); }
    else if (/ship/i.test(t)) { g.moveTo(x - r, y + 3); g.lineTo(x + r, y); g.lineTo(x - r, y - 3); g.closePath(); }
    else { g.arc(x, y, r - 1, 0, 7); g.moveTo(x - r, y); g.lineTo(x + r, y); g.moveTo(x, y - r); g.lineTo(x, y + r); }
    g.stroke();
  }
  function paint() {
    queued = false;
    const w = canvas.clientWidth, hh = canvas.clientHeight, d = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !hh || !map) return;
    if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(hh * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(hh * d); }
    g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, w, hh);
    g.setTransform(d * k, 0, 0, d * k, d * ox, d * oy);
    for (const [x1, y1, x2, y2, pair] of map.lines) { g.strokeStyle = pair ? 'rgba(111,210,255,0.45)' : 'rgba(255,122,18,0.38)'; g.lineWidth = 1; line(x1, y1, x2, y2); }
    for (const b of map.belts) {
      const on = sel && sel.belt === b; g.fillStyle = on ? '#fff' : 'rgba(190,160,130,0.85)';
      for (let i = 0; i < 34; i++) { const a = Math.sin(i * 12.9898) * 43758.5453, f = a - Math.floor(a); g.fillRect(b.x - 6 + f * 12, b.y - 46 + i * 2.75, 1.5 + f, 1.5 + f); }
    }
    g.textBaseline = 'middle'; g.textAlign = 'left'; g.font = `13px ${FONT}`;
    for (const n of map.notes) { g.fillStyle = '#a4581a'; g.fillText(n.t, n.x, n.y); }
    for (const it of map.items) {
      const on = it === hover || it === sel;
      if (it.s) { station(it); g.fillStyle = on ? '#fff' : '#6fd2ff'; g.textAlign = 'left'; g.fillText(it.s.name, it.x + it.r + 7, it.y); continue; }
      const { b, x, y, r } = it;
      if (b.kind === 'star') {
        const key = starKey(b), c = rgb(key === 'H' ? '#ff9a3c' : STAR[key] || STAR.M).join(','), glow = g.createRadialGradient(x, y, r * 0.8, x, y, r * 1.55);
        glow.addColorStop(0, `rgba(${c},0.55)`); glow.addColorStop(1, `rgba(${c},0)`); g.fillStyle = glow;
        g.beginPath(); g.arc(x, y, r * 1.55, 0, 7); g.fill();
      }
      ring(it, false);
      if (!sprites.has(b.id)) sprites.set(b.id, sprite(b));
      g.drawImage(sprites.get(b.id), x - r, y - r, r * 2, r * 2);
      ring(it, true);
      if (on) { g.strokeStyle = '#ffd9b0'; g.lineWidth = 1.5; g.beginPath(); g.arc(x, y, r + 5, 0, 7); g.stroke(); }
      if (b.landable) { g.strokeStyle = 'rgba(111,210,255,0.75)'; g.lineWidth = 1.3; g.beginPath(); g.arc(x, y, r + 2.5, Math.PI * 0.2, Math.PI * 0.8); g.stroke(); }
      const row = it.row, name = short(b, data.name), extra = it.ground ? `  ${it.ground} on surface` : '';
      g.fillStyle = on ? '#fff' : '#ffd9b0'; g.textAlign = row ? 'center' : 'left';
      if (row) g.fillText(name, x, y - r - (b.kind === 'star' ? 18 : 14)); else g.fillText(name, x + r * ((b.rings || []).length ? 2.1 : 1) + 7, y);
      if (extra) { const off = row ? 0 : g.measureText(name).width; g.fillStyle = '#6fd2ff'; if (row) g.fillText(`${it.ground} on surface`, x, y + r + 11); else g.fillText(extra, x + r * ((b.rings || []).length ? 2.1 : 1) + 7 + off, y); }
    }
  }

  function fit() {
    if (!map) return;
    const w = canvas.clientWidth, hh = canvas.clientHeight;
    // The whole system when that stays readable; otherwise from the main star, with the rest a drag away.
    k = Math.min(1.25, Math.max(narrow() ? 0.62 : 0.7, Math.min(w / (map.w + 20), hh / (map.h + 20))));
    ox = Math.max(0, (w - map.w * k) / 2); oy = Math.max(0, (hh - map.h * k) / 2);
    draw();
  }
  const narrow = () => window.matchMedia('(max-width: 760px), (max-height: 520px)').matches;
  function clampView() {      // some of the system always stays on screen
    const w = canvas.clientWidth, hh = canvas.clientHeight, m = 80;
    ox = Math.min(w - m, Math.max(m - map.w * k, ox)); oy = Math.min(hh - m, Math.max(m - map.h * k, oy));
  }
  function hit(px, py) {
    if (!map) return null;
    const x = (px - ox) / k, y = (py - oy) / k, pad = 8 / k;
    let best = null, bd = Infinity;
    for (const it of map.items) {
      const lx = it.s ? it.x + 7 + it.s.name.length * 6.2 : 0;   // a station's name counts too
      const dx = x < it.x ? it.x - x : it.s ? Math.max(0, x - lx) : x - it.x, dd = Math.hypot(dx, y - it.y) - it.r;
      if (dd < pad && dd < bd) { bd = dd; best = it; }
    }
    if (!best) for (const b of map.belts) if (Math.abs(x - b.x) < 10 + pad && Math.abs(y - b.y) < 50) best = b.pick;
    return best;
  }

  // ------------------------------------------------------------ side panel ---
  const kv = (dl, key, v) => { const r = h('div', 'kv'); r.append(h('span', 'k', key), h('span', 'v', v)); dl.append(r); };
  function stationRows(list, where) {
    const ul = h('ul', 'sysv-list');
    for (const s of list) {
      const li = h('li'), it = map.items.find((x) => x.s === s) || { s, x: 0, y: 0, r: 0 };
      li.append(btn(s.name, () => pick(it), 'm-link'), h('span', 'ct', [s.type, s.pad ? `${s.pad} pads` : ''].filter(Boolean).join(', '))); ul.append(li);
    }
    where.append(ul);
  }
  function pick(it, open) {
    sel = it; side.textContent = '';
    side.hidden = !it && !open && narrow();
    const head = h('div', 'sysv-head'), acts = h('div', 'm-actions'), dl = h('div');
    head.append(h('h3', '', it ? (it.s ? it.s.name : it.belt ? it.belt.k.name : it.b.name) : data.name), btn('Close', () => { side.hidden = true; sel = null; draw(); }));
    side.append(head, acts, dl);
    if (it && it.s) {
      const s = it.s, body = data.bodies.find((b) => b.id === s.body);
      for (const [a, v] of [['Type', s.type], [s.surface ? 'On' : 'Near', body && body.name], ['Arrival distance', s.ls !== undefined && ls(s.ls)], ['Landing pads', s.pad && `Up to ${s.pad.toLowerCase()}`],
        ['Economy', s.economy], ['Controlled by', s.faction], ['Government', s.government], ['Allegiance', s.allegiance], ['Services', (s.services || []).join(', ')], ['Data from', s.own ? `your visit, ${s.updated}` : s.updated]]) if (v) kv(dl, a, v);
      if (s.guessed) dl.append(h('p', 'sysv-dim', 'Placed by its distance from the star.'));
      if (s.market && s.market_id && opts.action) acts.append(btn('Market', () => opts.action('market', { market_id: s.market_id, station: s.name }), 'primary'));
      acts.append(btn('Copy name', () => navigator.clipboard && navigator.clipboard.writeText(s.name).catch(() => {})));
    } else if (it && it.belt) {
      const b = it.belt.k; kv(dl, 'Type', `${b.type || 'Unknown'} belt`); kv(dl, 'Inner edge', ls(b.inner_km / 299792.458)); kv(dl, 'Outer edge', ls(b.outer_km / 299792.458));
    } else if (it) {
      const list = data.stations.filter((s) => s.body === it.b.id);
      if (list.length) { dl.append(h('h4', '', 'Stations and settlements')); stationRows(list, dl); }
      for (const [a, v] of facts(it.b)) kv(dl, a, v);
      acts.append(btn('Copy name', () => navigator.clipboard && navigator.clipboard.writeText(it.b.name).catch(() => {})));
    } else {
      if (opts.plot) acts.append(btn('Plot route', () => opts.plot(data.name), 'primary'));
      if (opts.star) acts.append(btn('Add to favourites', () => opts.star(data.name)));
      const worlds = data.bodies.filter((b) => b.kind === 'planet');
      for (const [a, v] of [['Population', data.population ? fmt(data.population) : 'None'], ['Allegiance', data.allegiance], ['Government', data.government],
        ['Economy', [data.economy, data.economy2].filter(Boolean).join(', ')], ['Security', data.security], ['Controlled by', data.faction], ['Power', data.power && `${data.power}${data.power_state ? `, ${data.power_state}` : ''}`],
        ['Stars', String(data.bodies.filter((b) => b.kind === 'star').length)], ['Planets and moons', String(worlds.length)], ['Landable', String(worlds.filter((b) => b.landable).length)],
        ['Stations', String(data.stations.length)], ['Spansh record', data.updated], ['Fetched', data.fetched && `${data.fetched} UTC`]]) if (v) kv(dl, a, v);
      if (data.note) dl.append(h('p', 'sysv-dim', data.note));
      const ul = h('ul', 'sysv-list');
      for (const x of map.items.filter((i) => i.b)) { const li = h('li'); li.append(btn(short(x.b, data.name), () => { centre(x); pick(x); }, 'm-link'), h('span', 'ct', x.b.sub || '')); ul.append(li); }
      dl.append(h('h4', '', 'Bodies'), ul);
      if (data.stations.length) { dl.append(h('h4', '', 'Stations and settlements')); stationRows(data.stations, dl); }
    }
    side.scrollTop = 0; draw();
  }
  function centre(it) { ox = canvas.clientWidth * (narrow() ? 0.5 : 0.4) - it.x * k; oy = canvas.clientHeight * (narrow() ? 0.25 : 0.4) - it.y * k; clampView(); }

  // --------------------------------------------------------------- pointer ---
  const down = new Map();
  let moved = 0, pinch = 0, slack = 5;               // slack: how far a press may slip and still pick; a finger is less steady than a mouse
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  function zoom(px, py, f) { const n = Math.min(4, Math.max(0.2, k * f)); ox = px - (px - ox) * n / k; oy = py - (py - oy) * n / k; k = n; clampView(); draw(); }
  canvas.addEventListener('pointerdown', (e) => { canvas.setPointerCapture(e.pointerId); down.set(e.pointerId, at(e)); if (down.size === 1) { moved = 0; slack = e.pointerType === 'mouse' ? 5 : 14; } pinch = 0; });
  canvas.addEventListener('pointermove', (e) => {
    if (!map) return;
    const p = at(e), was = down.get(e.pointerId);
    if (!was) { const it = hit(...p); if (it !== hover) { hover = it; canvas.style.cursor = it ? 'pointer' : 'grab'; draw(); } return; }
    down.set(e.pointerId, p);
    if (down.size === 2) {
      const [a, b] = [...down.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (pinch) zoom((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, d / pinch);
      pinch = d; moved = 99; return;
    }
    moved += Math.abs(p[0] - was[0]) + Math.abs(p[1] - was[1]);
    if (moved > slack) { ox += p[0] - was[0]; oy += p[1] - was[1]; clampView(); draw(); }
  });
  const up = (e) => { const p = down.get(e.pointerId); down.delete(e.pointerId); pinch = 0; if (e.type === 'pointerup' && p && moved <= slack && !down.size) { const it = hit(...p); if (it) pick(it); else pick(null); } };
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up);
  canvas.addEventListener('touchend', (e) => { if (e.cancelable) e.preventDefault(); }, { passive: false });   // no second click, on what the tap opened
  canvas.addEventListener('wheel', (e) => { e.preventDefault(); if (map) zoom(...at(e), Math.exp(-e.deltaY * 0.0015)); }, { passive: false });
  const onKey = (e) => { if (e.key !== 'Escape' || !box.offsetParent) return; e.stopImmediatePropagation(); if (sel) pick(null); else close(); };
  window.addEventListener('keydown', onKey, true);
  const size = new ResizeObserver(draw); size.observe(canvas);

  async function load(fresh) {
    msg.hidden = false; msg.textContent = `Reading ${opts.name} from Spansh.`;
    let d;
    try { d = await opts.api(`/api/sysview?name=${encodeURIComponent(opts.name)}${fresh ? '&fresh=1' : ''}`); if (d.error) throw new Error(d.error); }
    catch (e) { if (alive) msg.textContent = e.message; return; }
    if (!alive) return;
    data = d; map = layout(d); sprites.clear(); hover = null;
    map.belts.forEach((b) => { b.pick = { belt: b }; });
    title.textContent = d.name;
    msg.textContent = d.bodies.length ? '' : d.note; msg.hidden = !msg.textContent;
    fit();
    const it = opts.pick && map.items.find((x) => (x.s || x.b).name === opts.pick);
    if (it) { centre(it); pick(it); } else pick(null);
  }
  function close() { alive = false; window.removeEventListener('keydown', onKey, true); size.disconnect(); box.remove(); opts.close(); }
  load(false);
  const say = (t) => { msg.textContent = t; msg.hidden = !t; };
  return { close, say, debug: () => ({ data, map, k, ox, oy }), pick: (name) => { const it = map && map.items.find((x) => (x.s || x.b).name === name); if (it) pick(it); return !!it; } };
}
