// The galaxy map: the page on its own (map.html) and the dashboard's Galaxy section.
// Talks only to the local advisor server. Every name from the game, the feed,
// a dump or teammates is shown with textContent, never as HTML.
//
// Elite coordinates (x, y, z) become world (x, y, -z), so the galactic centre (+z) is up on screen.
import * as THREE from './vendor/three.module.js';
import { OrbitControls } from './vendor/OrbitControls.js';
import { openSystemView } from './systemview.js';
// The dashboard's root path: "" on the PC, the .../ta prefix inside the EDRC phone remote.
const ROOT = new URL('../', import.meta.url).pathname.replace(/\/$/, '');

const SAFE = /^[A-Za-z0-9 '\-.+()]{1,64}$/;
const GALAXY_AT = 2600;            // camera distance shown as GALAXY in the corner readout
const SYSTEM_DIST = 120;           // ly framing distance for one system
const FLY_MS = 800;
const MIN_DIST = 20;               // ly: the camera never gets closer than this
const FAR_PX = 2.5;                // a chunk swaps to its coarse mesh once a fine 4 ly cell would be smaller than this on screen
// Quality levels, cheapest change first. The frame cap stays at 60; on a device that cannot
// hold it (a weak GPU, or none, where the browser renders on the CPU) Auto steps down a
// level at a time until frames keep up, and back up when there is room again.
//   dpr: pixel ratio cap when still, dprMove: while the camera moves (sharpens once it stops)
//   farPx: coarse mesh threshold (Infinity: coarse everywhere), names: most ordinary labels,
//   fx: animated effects (wisps, pulses), still: draw regions only once the camera rests
const QUALITY = [
  { name: 'Full', dpr: 2, dprMove: 2, farPx: FAR_PX, names: 45, fx: 1, still: false },
  { name: 'Balanced', dpr: 1.25, dprMove: 1, farPx: 6, names: 32, fx: 1, still: false },
  { name: 'Light', dpr: 1, dprMove: 0.75, farPx: Infinity, names: 20, fx: 0, still: false },
  { name: 'Lite', dpr: 0.85, dprMove: 0.6, farPx: Infinity, names: 12, fx: 0, still: true },
];
const SMALL = window.matchMedia('(max-width: 760px), (max-height: 520px)');   // the same sizes as in map.css
const SOFTWARE_GL = /swiftshader|basic render|llvmpipe|softpipe|software|warp/i;
const NO_POWER_RGB = [0.78, 0.74, 0.68];
const UNKNOWN_RGB = [0.30, 0.30, 0.30];
const NO_OWNER_RGB = [0.42, 0.42, 0.42];
const FAR_PICK = 600;              // ly: beyond this a click over a shell picks the shell, not a star
const RANGES = [0, 10, 25, 50, 75, 100, 150, 250, 500, 1000];   // view distances, ly around the centre of view; 0 shows everything
const SHELL = 15;                  // ly radius of a system's territory, for "inside its shells"
const LEVEL = { galaxy: 0, power: 1, faction: 1, sector: 1, system: 2, region: 2 };   // Back steps out one level at a time
const PP_CODES = [...Array(12).keys(), -1, -2];   // every power, then no power and not known yet
// Powerplay state ring colors for the overlay, by kind.
function ppKind(state) {
  const s = String(state || '').toLowerCase();
  if (s.includes('stronghold')) return 3;
  if (s.includes('fortified')) return 2;
  if (s.includes('exploited')) return 1;
  if (s.includes('contested')) return 4;
  return 0;
}

const TEMPLATE = `
<canvas class="m-canvas" aria-label="Territory map"></canvas>
<div class="m-labels" aria-hidden="true"></div>
<div class="m-tip" hidden></div>
<div class="m-level">SECTOR</div>
<nav class="m-top" aria-label="Galaxy options">
  <input class="m-search" type="search" placeholder="Find a system or market" title="Type a system, station or faction name, or paste a map link" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="2000"
    role="combobox" aria-expanded="false" aria-controls="m-found" aria-autocomplete="list">
  <label class="m-distl" title="Show only what is within this many light years of the centre of view, in every direction (d)">Distance <select class="m-dist m-pick" aria-label="View distance">
    ${RANGES.map((r) => `<option value="${r}">${r ? `${r} ly` : 'Everything'}</option>`).join('')}</select></label>
  <button type="button" class="m-tb" data-p="view" aria-expanded="false">View</button>
  <button type="button" class="m-tb" data-p="layers" aria-expanded="false">Layers</button>
  <button type="button" class="m-tb" data-p="powers" aria-expanded="false">Powers</button>
  <button type="button" class="m-tb" data-p="routes" aria-expanded="false">Routes</button>
  <button type="button" class="m-tb" data-p="recs" aria-expanded="false">Recommended <span class="m-rccount"></span></button>
  <button type="button" class="m-tb" data-p="region" aria-expanded="false">Region plan <span class="m-rgcount"></span></button>
  <button type="button" class="m-tb" data-p="bms" aria-expanded="false">Bookmarks <span class="m-bmcount"></span></button>
  <button type="button" class="m-tb" data-p="data" aria-expanded="false">Map data</button>
</nav>
<div class="m-found" id="m-found" role="listbox" aria-label="Matches" hidden></div>
<aside class="m-menu" aria-label="Options" hidden>
  <section class="m-sec" data-p="view" hidden>
    <div class="m-row"><span class="m-lbl">View</span><span class="m-seg"><button type="button" data-view="3d" class="on">3D</button><button type="button" data-view="flat">Flat</button></span></div>
    <div class="m-row"><span class="m-lbl">Camera</span><span class="m-seg"><button type="button" data-cam="free" class="on" title="Move freely around the map">Free</button><button type="button" data-cam="me" title="Keep the camera on your ship as you jump (m)">On me</button></span></div>
    <div class="m-row"><span class="m-lbl">Color</span><span class="m-seg"><button type="button" data-color="power">Power</button><button type="button" data-color="faction">Faction</button></span></div>
    <div class="m-row"><span class="m-lbl">Opacity</span><span class="m-seg"><button type="button" data-op="inf" class="on">Influence</button><button type="button" data-op="lead">Lead</button></span></div>
    <div class="m-row"><span class="m-lbl">Quality</span><select class="m-quality" aria-label="Map quality">
      <option value="auto">Auto</option><option value="0">Full</option><option value="1">Balanced</option>
      <option value="2">Light</option><option value="3">Lite</option></select><span class="m-qnow"></span></div>
    <div class="m-row"><button type="button" class="m-link" data-act="galaxy">Show the whole galaxy</button></div>
  </section>
  <section class="m-sec" data-p="layers" hidden>
    <div class="m-row m-focus" hidden><span class="m-lbl">Focus</span><span class="m-focus-name"></span><button type="button" class="m-link m-focus-clear">Clear</button></div>
    <h3 class="m-h">Your campaign</h3>
    <ul class="m-checks">
      <li><label><input type="checkbox" data-ov="targets" checked> Campaign targets</label></li>
      <li><label><input type="checkbox" data-ov="recs" checked> Recommended for your goals</label></li>
      <li><label><input type="checkbox" data-ov="team" checked> Teammates</label></li>
    </ul>
    <h3 class="m-h">Systems</h3>
    <ul class="m-checks">
      <li><label><input type="checkbox" data-ov="systems" checked> Systems</label></li>
      <li><label><input type="checkbox" data-ov="conflicts" checked> Wars and elections</label></li>
      <li><label><input type="checkbox" data-ov="states"> Boom and trouble states</label></li>
      <li><label><input type="checkbox" data-ov="pp"> Powerplay state</label></li>
      <li><label><input type="checkbox" data-ov="changes" checked> Control changes, last 24 h</label></li>
    </ul>
    <h3 class="m-h">Finding your way</h3>
    <ul class="m-checks">
      <li><label><input type="checkbox" data-ov="you" checked> Your position</label></li>
      <li><label><input type="checkbox" data-ov="route" checked> Plotted route</label></li>
      <li><label><input type="checkbox" data-ov="grid" checked> 100 ly grid</label></li>
    </ul>
    <h3 class="m-h">Back in time</h3>
    <div class="m-row m-hist"><input type="range" class="m-hist-range" min="-90" max="0" step="0.25" value="0" aria-label="Time slider, days back"><span class="m-hist-text">now</span></div>
  </section>
  <section class="m-sec m-powers" data-p="powers" hidden>
    <p class="m-hint">Tick the powers to show. A power's name shows only its territory.</p>
    <div class="m-powers-links"><button type="button" class="m-link" data-pw="all">All</button><button type="button" class="m-link" data-pw="none">None</button></div>
    <ul class="m-powers-rows"></ul>
  </section>
  <section class="m-sec" data-p="routes" hidden>
    <p class="m-hint m-noroute">No route is plotted. Select a system and press Plot route.</p>
    <div class="m-row m-route" hidden><span class="m-lbl">Route</span><span class="m-route-text"></span><button type="button" class="m-link m-route-show">Show</button></div>
    <div class="m-row m-trip" hidden><span class="m-lbl">Trip</span><span class="m-trip-text"></span><button type="button" class="m-link m-trip-show">Show</button></div>
    <div class="m-row m-safe-row"><label class="m-safe-lbl"><input type="checkbox" class="m-safe-on"> Safe routes</label><button type="button" class="m-sub m-safe-sub" aria-expanded="false">settings</button></div>
    <p class="m-safe-warn" hidden></p>
    <div class="m-safe-set" hidden>
      <div class="m-row"><span class="m-lbl">Avoid</span><select class="m-safe-pw m-pick" aria-label="Powers to avoid">
        <option value="rivals">Every power but ours</option><option value="enemy">The enemy power only</option><option value="none">No powers</option></select></div>
      <label class="m-safe-chk"><input type="checkbox" class="m-safe-fac" checked> Campaign enemy factions</label>
      <div class="m-row"><span class="m-lbl">Jump</span><input type="number" class="m-safe-jump" min="5" max="120" step="0.1" placeholder="ship" aria-label="Jump range in light years"><span class="m-safe-ship"></span></div>
      <p class="m-safe-avoid"></p>
      <div class="m-safe-stand"></div>
    </div>
    <div class="m-safe-route" hidden>
      <div class="m-row"><span class="m-lbl">Safe</span><span class="m-safe-text"></span><button type="button" class="m-link m-safe-show">Show</button><button type="button" class="m-link m-safe-clear">Clear</button><button type="button" class="m-link m-safe-trip" title="Make this route a trip: with Follow on, each leg is plotted after you arrive">Follow as a trip</button></div>
      <p class="m-safe-sum"></p>
      <div class="m-row"><button type="button" class="m-safe-next">Plot next leg</button><span class="m-safe-legname"></span></div>
      <ol class="m-safe-legs"></ol>
    </div>
  </section>
  <section class="m-sec m-recs" data-p="recs" hidden><p class="m-rcbasis"></p><ul class="m-rcrows"></ul>
    <div class="m-rcsec" hidden><div class="m-squadhead">Busiest sectors</div><ul class="m-rcsrows"></ul></div></section>
  <section class="m-sec m-rg" data-p="region" hidden>
    <p class="m-rg-intro">Uncolonised systems around a centre, ranked for taking the area. Distances are yours to set.</p>
    <label class="m-safe-chk"><input type="checkbox" class="m-rg-on"> Show on the map</label>
    <label class="m-safe-chk"><input type="checkbox" class="m-rg-only"> Only the region (hide the territory layer)</label>
    <div class="m-row"><span class="m-lbl">Centre</span><input type="text" class="m-rg-center" placeholder="home system" maxlength="64" spellcheck="false" autocomplete="off" aria-label="Centre system"></div>
    <div class="m-row"><span class="m-lbl">Radius</span><input type="range" class="m-rg-radius" min="10" max="100" step="5" value="40" aria-label="Region radius in light years"><span class="m-rg-rv">40 ly</span></div>
    <div class="m-row"><span class="m-lbl">Claim</span><input type="number" class="m-rg-claim" min="1" max="50" step="0.5" value="15" aria-label="Claim range in light years"><span class="m-rg-unit">ly from a colony</span></div>
    <div class="m-row"><span class="m-lbl">Arrival</span><input type="number" class="m-rg-ls" min="10" max="1000000" step="100" value="5000" aria-label="Arrival distance limit in light seconds"><span class="m-rg-unit">ls from the star</span></div>
    <div class="m-row"><button type="button" class="m-rg-go">Plan the region</button><button type="button" class="m-link m-rg-fly">Fly there</button><button type="button" class="m-link m-rg-refresh" title="Download the region again from Spansh">Refresh data</button></div>
    <p class="m-rg-sum"></p>
    <ol class="m-rg-rows"></ol>
    <p class="m-rg-key">Colours as in the game's System Colonisation map: <span class="k-open">Unclaimed, in reach</span> <span class="k-far">Unclaimed, out of reach</span> <span class="k-permit">Can't be colonised</span> <span class="k-ours">Ours</span> <span class="k-col">Inhabited</span> <span class="k-rival">Rival (inhabited)</span> <span class="k-claimed">Being built</span> <span class="k-pick">Pick</span></p>
    <p class="m-rg-basis"></p>
  </section>
  <section class="m-sec m-bms" data-p="bms" hidden><ul class="m-bmrows"></ul><p class="m-bmempty">No bookmarks yet. Select something and press Bookmark.</p>
    <div class="m-squadbm" hidden><div class="m-squadhead">Shared by squadron</div><ul class="m-sqrows"></ul><p class="m-sqempty">Nothing shared yet.</p></div></section>
  <section class="m-sec m-data" data-p="data" hidden><p class="m-seedline"></p><button type="button" class="m-link" data-act="seed">Download or refresh the map data</button></section>
</aside>
<aside class="m-panel" hidden aria-live="polite">
  <div class="m-panel-top"><button type="button" class="m-back">Back to previous view</button><button type="button" class="m-close">Close</button></div>
  <div class="m-locked"></div>
  <h2 class="m-title"></h2>
  <div class="m-actions"></div>
  <div class="m-body"></div>
  <div class="m-note"></div>
</aside>
<section class="m-legend" aria-label="Legend">
  <div class="m-legend-list">
    <div class="m-legend-head"></div>
    <ul class="m-legend-rows"></ul>
    <div class="m-legend-foot"></div>
  </div>
</section>
<footer class="m-status"><span class="m-bar"><button type="button" data-sheet="legend" aria-expanded="false">Legend</button><button type="button" data-sheet="info" aria-expanded="false">Info</button></span><span class="m-status-text">Loading map data</span><span class="m-live"></span><span class="m-credit"></span><span class="m-fps" hidden></span><button type="button" class="m-fpsbtn" aria-pressed="false" title="Show the frame rate">fps</button></footer>
<div class="m-seed" hidden role="dialog" aria-label="Fill the map">
  <h2>Fill the map</h2>
  <p>The map fills from the live feed, your journals and your squadron as you play. A one-time download gives it the whole populated galaxy now. Nothing downloads until you pick it and press Start.</p>
  <ul class="m-choices"></ul>
  <label class="m-keep"><input type="checkbox"> Keep the downloaded file (off saves disk space)</label>
  <div class="m-seed-buttons"><button type="button" class="m-go">Start</button><button type="button" class="m-stop" hidden>Cancel import</button><button type="button" class="m-later">Close</button></div>
  <div class="m-progress" hidden><i></i></div>
  <div class="m-seed-note"></div>
  <div class="m-seed-current" hidden>
    <h3>Current seed</h3>
    <div class="m-seed-info"></div>
    <div class="m-seed-buttons"><button type="button" class="m-refresh">Refresh from the same source</button><button type="button" class="m-remove">Remove seed data</button></div>
  </div>
</div>`;

const instances = new WeakMap();

export function mount(root, opts = {}) {
  if (instances.has(root)) { instances.get(root).wake(); return instances.get(root); }
  const inst = createMap(root, opts);
  instances.set(root, inst);
  return inst;
}

let linkView = null;
function readKey() {
  const v = /[#&/]view=([A-Za-z0-9_-]{8,2000})/.exec(location.hash);
  if (v) linkView = v[1];
  const m = /[#&]k=([A-Za-z0-9_-]{32,})/.exec(location.hash);
  if (m) {
    try { sessionStorage.setItem('edt-key', m[1]); } catch (e) { /* private window */ }
    history.replaceState(null, '', location.pathname);
    return m[1];
  }
  if (v) history.replaceState(null, '', location.pathname);
  try {
    return sessionStorage.getItem('edt-key') ||
      (location.protocol === 'https:' ? localStorage.getItem('edt-key') || '' : '');   // phone access keeps it
  } catch (e) { return ''; }
}

// Map links carry a view as base64url JSON: '#map/view=<code>'.
function encodeView(v) {
  const bytes = new TextEncoder().encode(JSON.stringify(v));
  let bin = '';
  bytes.forEach((b) => { bin += String.fromCharCode(b); });
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function decodeView(code) {
  try {
    const b = atob(code.replace(/-/g, '+').replace(/_/g, '/'));
    return JSON.parse(new TextDecoder().decode(Uint8Array.from(b, (c) => c.charCodeAt(0))));
  } catch (e) { return null; }
}

function store(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } }
function recall(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }

const hex = (h) => [parseInt(h.slice(1, 3), 16) / 255, parseInt(h.slice(3, 5), 16) / 255, parseInt(h.slice(5, 7), 16) / 255];
const fmt = (n) => Number(n || 0).toLocaleString('en-US');
const ease = (k) => (k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2);

function createMap(root, opts) {
  const KEY = opts.key || readKey();
  const embedded = !!opts.embedded;
  root.classList.add('edmap');
  root.innerHTML = TEMPLATE;   // constant markup; data is added with textContent only
  const q = (s) => root.querySelector(s);
  const qa = (s) => Array.from(root.querySelectorAll(s));
  const canvas = q('.m-canvas');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');

  async function api(path, body) {
    const o = { headers: { 'X-ED-Key': KEY } };
    if (body !== undefined) { o.method = 'POST'; o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(body); }
    const r = await fetch(ROOT + path, o);
    if (r.status === 401) throw new Error('This window has no access key. Open the map from the dashboard, COVAS:NEXT or the command line again.');
    const j = await r.json();
    if (j && j.error && body !== undefined) throw new Error(j.error);
    return j;
  }

  // ---------------------------------------------------------------- state ---
  const st = {
    view: '3d', flat: 0, color: recall('edmap-color') === 'faction' ? 'faction' : 'power', op: 'inf',
    sel: null, hover: -1, saved: null, stack: [], terr: -1, focus: null, dist: 0, c: new THREE.Vector3(),   // dist: view distance, c: its centre (scene axes, never flattened)
    ov: { targets: true, recs: true, conflicts: true, states: false, pp: false, changes: true, you: true, team: true, route: true, grid: true, systems: true },
    hidden: new Set((() => { try { return JSON.parse(recall('edmap-hidden-powers') || '[]'); } catch (e) { return []; } })()
      .filter((v) => PP_CODES.includes(v))),
  };
  let vis = new Uint8Array(0), inTerr = null, visRev = 0, here = -1, team = [], recent = 0, loadT = performance.now();
  // The plotted route from the game's NavRoute.json: hops with their own positions (a hop
  // may be an unpopulated system that is not in the map data), and where you are along it.
  let route = { hops: [], at: -1, stamp: null, key: '' }, hereName = '', covas = null;
  // Where the ship is (from the journal; it may be a system that is not in the map data),
  // whether the camera follows it, and the safe route from the last request.
  let herePos = null, cam = recall('edmap-cam') === 'me' ? 'me' : 'free';
  let safe = null;
  const safeCfg = (() => {
    let c = {};
    try { c = JSON.parse(recall('edmap-safe') || '{}') || {}; } catch (e) { c = {}; }
    return { on: c.on === true, powers: ['rivals', 'enemy', 'none'].includes(c.powers) ? c.powers : 'rivals',
      factions: c.factions !== false, jump: Number.isFinite(c.jump) && c.jump >= 5 && c.jump <= 120 ? c.jump : null };
  })();
  // Live updates and history: pulseAt holds, per system, the clock second a live update
  // changed it (0 never); hist is the control change log, liveCols the present-day power
  // and controller columns while the time slider shows the past.
  let pulseAt = new Float32Array(0), pulseEnd = 0, facIdx = new Map(), hist = null, liveCols = null, histTimer = 0, lastLive = '';
  const clock = () => performance.now() / 1000;
  let sysv = null;                 // the open system view
  let snap = null, N = 0, dirty = true, flight = null, alive = true;
  let facRGB = [], powRGB = [], ageDays = new Float32Array(0), targetIdx = [], tset = new Set();
  let nameIdx = new Map();

  // ------------------------------------------------------------- renderer ---
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  // Which GPU draws the map. A software renderer starts Auto at the lightest level.
  const glName = (() => {
    try {
      const gl = renderer.getContext(), ext = gl.getExtension('WEBGL_debug_renderer_info');
      return String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    } catch (e) { return ''; }
  })();
  const software = SOFTWARE_GL.test(glName);
  const qs = {
    setting: ['auto', '0', '1', '2', '3'].includes(recall('edmap-quality')) ? recall('edmap-quality') : 'auto',
    level: 0, floor: 0, moving: false, lastMove: 0, dprNow: 0,
    samples: [], lastDraw: 0, busyPrev: false, hold: 0, good: 0, upAt: 0, changes: 0, warm: 0, log: [],
    camKey: '',
  };
  qs.level = qs.setting === 'auto' ? (software ? 3 : 0) : Number(qs.setting);
  const Q = () => QUALITY[qs.level];
  function applyDpr() {
    const d = Math.min(window.devicePixelRatio || 1, qs.moving ? Q().dprMove : Q().dpr);
    if (Math.abs(d - qs.dprNow) < 0.01) return;
    qs.dprNow = d;
    renderer.setPixelRatio(d);
    if (canvas.clientWidth && canvas.clientHeight) renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
  }
  applyDpr();
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, 1, 0.5, 400000);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.minDistance = MIN_DIST;
  controls.zoomToCursor = true;    // with nothing selected, the wheel zooms toward the point under the cursor
  controls.maxDistance = 120000;
  controls.zoomSpeed = 1.4;
  controls.addEventListener('change', () => { dirty = true; });
  controls.addEventListener('start', () => { flight = null; });   // the user takes over mid-flight
  camera.position.set(0, 420, 420);
  controls.target.set(0, 0, 0);

  // ------------------------------------------------------------ the grid ---
  const planeGeo = new THREE.PlaneGeometry(1, 1);
  planeGeo.rotateX(-Math.PI / 2);
  const planeMat = new THREE.ShaderMaterial({
    uniforms: { uGrid: { value: 1 }, uFill: { value: 1 } },
    // The galactic plane: a translucent disc around the view centre carrying the 100 ly grid,
    // fading out toward its rim like the in-game map's plane.
    vertexShader: /* glsl */`
      varying vec2 vW; varying vec2 vL;
      void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = vec2(w.x, -w.z); vL = position.xz * 2.0; gl_Position = projectionMatrix * viewMatrix * w; }`,
    fragmentShader: /* glsl */`
      uniform float uGrid; uniform float uFill;
      varying vec2 vW; varying vec2 vL;
      void main() {
        float r = length(vL);
        if (r > 1.0) discard;
        float edge = 1.0 - smoothstep(0.55, 1.0, r);
        vec2 q = vW / 100.0;
        vec2 g = abs(fract(q - 0.5) - 0.5) / fwidth(q);
        float line = (1.0 - min(min(g.x, g.y), 1.0)) * 0.12 * uGrid;
        float fill = 0.035 * uFill * (1.0 - smoothstep(0.2, 1.0, r));
        gl_FragColor = vec4(1.0, 0.48, 0.07, (line + fill) * edge);
      }`,
    transparent: true, depthWrite: false, side: THREE.DoubleSide,
  });
  const plane = new THREE.Mesh(planeGeo, planeMat);
  plane.renderOrder = 0;
  scene.add(plane);

  // ------------------------------------------------- territory surfaces ---
  // One smooth surface per power (or per campaign faction), built by the worker.
  // Rim glow by view angle, a thin fill and faint wisps; colors stay pure.
  const surfVert = /* glsl */`
    attribute float aInf; attribute float aRun; attribute float aAge;
    uniform float uFlat; uniform float uMode;
    varying vec3 vN; varying vec3 vV; varying vec3 vP; varying float vA; varying float vAge;
    void main() {
      vec3 p = position; p.y *= (1.0 - uFlat);
      vN = normalize(normal);   // unsquashed on purpose: seen from above, the rim then traces where each region is widest
      vec4 w = modelMatrix * vec4(p, 1.0);
      vV = cameraPosition - w.xyz; vP = position;
      float v = uMode < 0.5 ? smoothstep(0.15, 0.70, aInf) : smoothstep(0.0, 0.40, aInf - aRun);
      vA = mix(0.25, 1.0, v); vAge = aAge;
      gl_Position = projectionMatrix * viewMatrix * w;
    }`;
  const surfFrag = /* glsl */`
    uniform vec3 uColor; uniform float uDim; uniform float uFlat; uniform float uRange; uniform vec3 uCentre; uniform float uFx;
    varying vec3 vN; varying vec3 vV; varying vec3 vP; varying float vA; varying float vAge;
    void main() {
      if (uRange > 0.0 && distance(vP, uCentre) > uRange) discard;      // view distance
      vec3 n = normalize(vN); vec3 v = normalize(vV);
      float f = 1.0 - abs(dot(n, v));
      float rim = f * f * (3.0 - 2.0 * f);           // smooth fade by view angle, no hard silhouette line
      rim = pow(rim, 1.8);
      float wisp = 0.0;
      if (uFx > 0.5) {
        float w = sin(dot(vP, vec3(0.110, 0.071, 0.093)) + 2.2 * sin(dot(vP, vec3(-0.047, 0.131, 0.038))));
        wisp = smoothstep(0.86, 1.0, w) * (0.30 + rim);
      }
      float l = dot(uColor, vec3(0.299, 0.587, 0.114));
      vec3 col = clamp(mix(vec3(l), uColor, 1.8), 0.0, 1.0);          // vivid, like the Powerplay map
      col = mix(col, vec3(l * 0.55), smoothstep(2.0, 45.0, vAge) * 0.8);   // older data fades toward gray
      col *= mix(0.8, 1.15, rim);                                     // brighter rim in the same hue
      float a = (mix(0.10, 0.04, uFlat) + 0.55 * rim + 0.15 * wisp) * vA * uDim;   // thinner fill flat, where layers stack
      a *= smoothstep(12.0, 70.0, length(vV));                         // fade surfaces right around the camera so close views stay clear
      gl_FragColor = vec4(col, min(a, 0.85));
    }`;
  const surfaces = new Map();      // key -> mesh
  let worker = null, buildId = 0, building = 0;

  function surfaceMesh(m, mat) {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(m.pos, 3));
    g.setAttribute('normal', new THREE.BufferAttribute(m.nrm, 3));
    g.setAttribute('aInf', new THREE.BufferAttribute(m.inf, 1));
    g.setAttribute('aRun', new THREE.BufferAttribute(m.run, 1));
    g.setAttribute('aAge', new THREE.BufferAttribute(m.age, 1));
    g.setIndex(new THREE.BufferAttribute(m.idx, 1));
    g.computeBoundingSphere();
    const mesh = new THREE.Mesh(g, mat);
    mesh.renderOrder = 0.5;
    mesh.matrixAutoUpdate = false;
    return mesh;
  }

  function surfaceMaterial(rgb) {
    return new THREE.ShaderMaterial({
      vertexShader: surfVert, fragmentShader: surfFrag,
      uniforms: { uColor: { value: new THREE.Vector3(...rgb) }, uFlat: { value: 0 }, uMode: { value: 0 }, uDim: { value: 1 }, uRange: { value: 0 }, uCentre: { value: st.c }, uFx: { value: 1 } },
      transparent: true, depthWrite: false, side: THREE.DoubleSide,
    });
  }

  // surfaces: key -> { mat, chunks: [{ center, fine, coarse }] }
  function removeSurface(key) {
    const s = surfaces.get(key);
    if (!s) return;
    for (const c of s.chunks) for (const m of [c.fine, c.coarse]) if (m) { scene.remove(m); m.geometry.dispose(); }
    s.mat.dispose();
    surfaces.delete(key);
  }
  function clearSurfaces() { for (const k of [...surfaces.keys()]) removeSurface(k); }

  // Which surfaces show: the focus faction alone while focus is on; otherwise the powers
  // the Systems filter keeps, narrowed to the selected power's territory.
  function surfaceOn(key) {
    if (key === 'focus') return !!st.focus;
    if (st.focus || !st.ov.systems) return false;
    if (key[0] === 'p') { const k = Number(key.slice(1)); return !st.hidden.has(k) && (st.terr < 0 || st.terr === k); }
    return st.terr < 0;
  }

  // Per frame: far chunks draw their coarse mesh, near ones the fine mesh. Chunks off
  // screen are culled by three.js; in flat view the shader moves every vertex onto the
  // plane, so the 3D bounds no longer hold and culling waits until the switch is done.
  const tmpV = new THREE.Vector3();
  function updateChunks() {
    const fy = 1 - st.flat, cull = st.flat < 0.001;
    const px = canvas.clientHeight / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));   // pixels per ly at 1 ly away
    const far = 4 * px / Q().farPx, rest = Q().still && qs.moving;   // Lite: regions only once the camera rests
    let tris = 0;
    for (const [key, s] of surfaces) {
      const on = surfaceOn(key) && !rest;
      for (const c of s.chunks) {
        if (!on) { c.fine.visible = false; if (c.coarse) c.coarse.visible = false; continue; }
        tmpV.set(c.center.x, c.center.y * fy, c.center.z);
        const useCoarse = c.coarse && tmpV.distanceTo(camera.position) - 87 > far;   // 87 ly: half a chunk's diagonal
        c.fine.visible = !useCoarse;
        if (c.coarse) c.coarse.visible = useCoarse;
        c.fine.frustumCulled = cull;
        if (c.coarse) c.coarse.frustumCulled = cull;
        tris += useCoarse ? c.coarseTris : c.fineTris;
      }
    }
    lastTris = tris;
  }
  let lastTris = 0;

  function surfaceGroups() {
    const S = snap.sys, groups = [];
    const make = (key, pick, rgb) => {
      const list = [];
      for (let i = 0; i < N; i++) if (pick(i)) list.push(i);
      if (!list.length) return;
      const pos = new Float32Array(list.length * 3), inf = new Float32Array(list.length),
        run = new Float32Array(list.length), age = new Float32Array(list.length);
      list.forEach((i, j) => {
        pos[j * 3] = S.x[i]; pos[j * 3 + 1] = S.y[i]; pos[j * 3 + 2] = S.z[i];
        inf[j] = S.inf[i]; run[j] = S.run[i]; age[j] = ageDays[i];
      });
      groups.push({ key, rgb, count: list.length, pos, inf, run, age });
    };
    if (st.color === 'power') {
      for (let p = 0; p < powRGB.length; p++) make(`p${p}`, (i) => S.pp[i] === p, powRGB[p]);
    } else {
      const c = snap.campaign || {};
      for (const [key, name, rgb] of [['our', c.our_faction, [0.227, 0.843, 1]], ['target', c.target_faction, [1, 0.165, 0.165]]]) {
        if (!name) continue;
        const fi = snap.factions.name.findIndex((n) => n.toLowerCase() === name.toLowerCase());
        if (fi >= 0) make(key, (i) => S.c[i] === fi, rgb);
      }
    }
    return groups;
  }

  // Each group is built under the id of the request that asked for it, so a newer request
  // for the same key (a rebuild, or a new focus faction) wins over an older one.
  function ensureWorker() {
    if (worker) return;
    worker = new Worker(window.EDT_WORKER || ROOT + '/map/surface-worker.js');
    worker.onmessage = (ev) => {
      const m = ev.data;
      if (m.done) return;
      const want = pending.get(m.key);
      if (!want || want.id !== m.id) return;
      pending.delete(m.key);
      building = pending.size;
      const g = want.g;
      removeSurface(m.key);
      {
        const mat = surfaceMaterial(g.rgb), chunks = [];
        let fineTris = 0, coarseTris = 0;
        for (const ch of m.chunks) {
          const c = {
            center: new THREE.Vector3((ch.c[0] + 0.5) * 100, (ch.c[1] + 0.5) * 100, -(ch.c[2] + 0.5) * 100),
            fine: surfaceMesh(ch.fine, mat), coarse: ch.coarse ? surfaceMesh(ch.coarse, mat) : null,
            fineTris: ch.fine.idx.length / 3, coarseTris: ch.coarse ? ch.coarse.idx.length / 3 : 0,
          };
          scene.add(c.fine);
          if (c.coarse) { c.coarse.visible = false; scene.add(c.coarse); }
          fineTris += c.fineTris; coarseTris += c.coarseTris;
          chunks.push(c);
        }
        buildStats.groups[m.key] = { ms: m.ms, chunks: chunks.length, fineTris, coarseTris };
        surfaces.set(m.key, { mat, chunks });
      }
      if (!pending.size) { buildStats.total = Math.round(performance.now() - buildStats.t0); updateStatus(); }
      dirty = true;
    };
  }

  function postGroups(groups) {
    if (!groups.length) return;
    ensureWorker();
    buildId += 1;
    for (const g of groups) pending.set(g.key, { id: buildId, g });
    building = pending.size;
    buildStats = { t0: performance.now(), total: 0, groups: buildStats.groups };
    updateStatus();
    worker.postMessage({ id: buildId, groups: groups.map(({ key, pos, inf, run, age }) => ({ key, pos, inf, run, age })) });
  }

  function buildSurfaces() {
    clearSurfaces();
    pending.clear();
    building = 0;
    buildStats.groups = {};
    if (!snap || !N) return;
    const groups = surfaceGroups();
    if (st.focus) groups.push(focusGroup());
    postGroups(groups);
  }

  // Focus mode: one surface over every system the faction is in, controlled or not,
  // with its own influence there setting the opacity.
  function focusGroup() {
    const f = st.focus, list = [...f.inf.keys()], S = snap.sys;
    const pos = new Float32Array(list.length * 3), inf = new Float32Array(list.length),
      run = new Float32Array(list.length), age = new Float32Array(list.length);
    list.forEach((i, j) => {
      pos[j * 3] = S.x[i]; pos[j * 3 + 1] = S.y[i]; pos[j * 3 + 2] = S.z[i];
      inf[j] = f.inf.get(i); run[j] = 0; age[j] = ageDays[i];
    });
    return { key: 'focus', rgb: f.rgb, count: list.length, pos, inf, run, age };
  }
  let pending = new Map();
  let buildStats = { t0: 0, total: 0, groups: {} };

  // ---------------------------------------------------------------- stars ---
  const starMat = new THREE.ShaderMaterial({
    uniforms: { uFlat: { value: 0 }, uScale: { value: 1 }, uConf: { value: 1 }, uStates: { value: 0 }, uTgt: { value: 1 }, uFar: { value: 0 }, uNear: { value: 1 },
      uPP: { value: 0 }, uChg: { value: 1 }, uNow: { value: 0 }, uTime: { value: 0 }, uRange: { value: 0 }, uCentre: { value: st.c }, uClock: { value: 0 } },
    vertexShader: /* glsl */`
      attribute vec3 aCol; attribute float aSrc; attribute float aFl; attribute float aTgt; attribute float aOn;
      attribute float aPs; attribute float aCc; attribute float aPu;
      uniform float uFlat; uniform float uScale; uniform float uTgt; uniform float uFar;
      uniform float uChg; uniform float uNow; uniform float uTime; uniform float uRange; uniform vec3 uCentre; uniform float uClock;
      varying vec3 vCol; varying float vSrc; varying float vFl; varying float vTgt; varying float vPs; varying float vChg;
      void main() {
        vec3 p = position; p.y *= (1.0 - uFlat);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        float big = (aTgt > 0.5 && uTgt > 0.5) ? 2.2 : 1.0;
        gl_PointSize = clamp(900.0 * uScale / -mv.z, mix(2.2, 1.6, uFar), 13.0) * big;
        vChg = (uChg > 0.5 && aCc + uNow < 24.0) ? 1.0 : 0.0;           // control changed in the last day: pulse
        if (aPu > 0.0 && uClock - aPu < 8.0) vChg = 1.0;                  // changed by a live update just now
        if (vChg > 0.5) gl_PointSize = max(gl_PointSize, 7.0) * (1.25 + 0.5 * sin(uTime * 4.0));
        if (aOn < 0.5 || (uRange > 0.0 && distance(position, uCentre) > uRange)) { gl_PointSize = 0.0; gl_Position = vec4(2.0, 2.0, 2.0, 1.0); }   // off screen: some GPUs still draw a zero-size point
        vCol = aCol; vSrc = aSrc; vFl = aFl; vTgt = aTgt * uTgt; vPs = aPs;
      }`,
    fragmentShader: /* glsl */`
      uniform float uConf; uniform float uStates; uniform float uFar; uniform float uNear; uniform float uPP;
      varying vec3 vCol; varying float vSrc; varying float vFl; varying float vTgt; varying float vPs; varying float vChg;
      void main() {
        vec2 q = gl_PointCoord * 2.0 - 1.0;
        float r = length(q);
        if (r > 1.0) discard;
        float core = smoothstep(0.45, 0.0, r);
        float ring = smoothstep(0.16, 0.0, abs(r - 0.78));
        if (vSrc < 2.5 && sin(atan(q.y, q.x) * 6.0) < 0.0) ring *= 0.25;   // dashed ring: unverified source
        float l = dot(vCol, vec3(0.299, 0.587, 0.114));
        vec3 c = mix(clamp(mix(vec3(l), vCol, 1.6), 0.0, 1.0), vec3(1.0), core * 0.15);
        float a = max(core * 0.75, ring * uNear * 0.9) * mix(1.0, 0.45, uFar);
        bool conf = uConf > 0.5 && mod(vFl, 2.0) > 0.5;
        bool boom = uStates > 0.5 && mod(floor(vFl / 2.0), 2.0) > 0.5;
        bool trouble = uStates > 0.5 && floor(vFl / 4.0) > 0.5;
        if (conf || boom || trouble) {
          vec3 rc = conf ? vec3(1.0, 0.28, 0.12) : (boom ? vec3(0.55, 0.9, 0.4) : vec3(1.0, 0.75, 0.2));
          c = mix(c, rc, ring); a = max(a, ring);
        }
        if (uPP > 0.5 && vPs > 0.5) {
          vec3 pc = vPs > 3.5 ? vec3(1.0, 0.35, 0.9) : (vPs > 2.5 ? vec3(1.0, 0.85, 0.3) : (vPs > 1.5 ? vec3(0.55, 0.85, 1.0) : vec3(0.7)));
          c = mix(c, pc, ring); a = max(a, ring);
        }
        if (vChg > 0.5) { c = mix(c, vec3(1.0), ring); a = max(a, ring); }
        if (vTgt > 0.5) { c = mix(c, vec3(1.0), ring * 0.6); a = max(a, ring); }
        gl_FragColor = vec4(c, a);
      }`,
    transparent: true, depthWrite: false,
  });
  let stars = null;
  const sectorGeo = new THREE.BufferGeometry();
  sectorGeo.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(12), 3));
  const sectorLine = new THREE.LineLoop(sectorGeo, new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.9 }));
  sectorLine.visible = false;
  sectorLine.renderOrder = 2;
  scene.add(sectorLine);
  // Route line and jump dots. Drawn over the regions (no depth test) so a route through
  // a power's territory stays readable; the flat view squashes heights like the stars.
  const routeMat = new THREE.ShaderMaterial({
    transparent: true, depthTest: false, depthWrite: false,
    uniforms: { uFlat: { value: 0 }, uSize: { value: 6 } },
    vertexShader: /* glsl */`
      attribute float aDone; uniform float uFlat; uniform float uSize; varying float vDone;
      void main() {
        vec3 p = position; p.y *= 1.0 - uFlat;
        vDone = aDone;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        gl_PointSize = uSize;
      }`,
    fragmentShader: /* glsl */`
      varying float vDone;
      void main() { gl_FragColor = vec4(mix(vec3(0.49, 0.95, 1.0), vec3(0.45), vDone), mix(0.95, 0.45, vDone)); }`,
  });
  const routeDotMat = routeMat.clone();
  routeDotMat.fragmentShader = /* glsl */`
    varying float vDone;
    void main() {
      vec2 c = gl_PointCoord - 0.5; float r = length(c);
      if (r > 0.5) discard;
      gl_FragColor = vec4(mix(vec3(0.49, 0.95, 1.0), vec3(0.45), vDone), (1.0 - smoothstep(0.3, 0.5, r)) * mix(1.0, 0.5, vDone));
    }`;
  const routeGeo = new THREE.BufferGeometry();
  const routeLine = new THREE.Line(routeGeo, routeMat);
  const routeDots = new THREE.Points(routeGeo, routeDotMat);
  for (const o of [routeLine, routeDots]) { o.visible = false; o.frustumCulled = false; o.renderOrder = 3; scene.add(o); }
  // The safe route, coloured by each jump's threat: green low, yellow high, red extreme.
  const safeMat = routeMat.clone();
  safeMat.fragmentShader = /* glsl */`
    varying float vDone;
    void main() { vec3 c = vDone < 0.5 ? mix(vec3(0.45, 1.0, 0.55), vec3(1.0, 0.85, 0.3), vDone * 2.0) : mix(vec3(1.0, 0.85, 0.3), vec3(1.0, 0.3, 0.25), vDone * 2.0 - 1.0); gl_FragColor = vec4(c, 0.9); }`;
  const safeDotMat = routeMat.clone();
  safeDotMat.fragmentShader = /* glsl */`
    varying float vDone;
    void main() {
      vec2 c = gl_PointCoord - 0.5; float r = length(c);
      if (r > 0.5) discard;
      vec3 col = vDone < 0.5 ? mix(vec3(0.45, 1.0, 0.55), vec3(1.0, 0.85, 0.3), vDone * 2.0) : mix(vec3(1.0, 0.85, 0.3), vec3(1.0, 0.3, 0.25), vDone * 2.0 - 1.0);
      gl_FragColor = vec4(col, 1.0 - smoothstep(0.3, 0.5, r));
    }`;
  const safeGeo = new THREE.BufferGeometry();
  const safeLine = new THREE.Line(safeGeo, safeMat);
  const safeDots = new THREE.Points(safeGeo, safeDotMat);
  for (const o of [safeLine, safeDots]) { o.visible = false; o.frustumCulled = false; o.renderOrder = 3.1; scene.add(o); }
  // The trip from the Trips tab (Spansh or safe route stops): amber, stops passed are grey.
  const tripMat = routeMat.clone();
  tripMat.fragmentShader = /* glsl */`
    varying float vDone;
    void main() { gl_FragColor = vec4(mix(vec3(1.0, 0.62, 0.12), vec3(0.45), vDone), mix(0.95, 0.4, vDone)); }`;
  const tripDotMat = routeMat.clone();
  tripDotMat.fragmentShader = /* glsl */`
    varying float vDone;
    void main() {
      vec2 c = gl_PointCoord - 0.5; float r = length(c);
      if (r > 0.5) discard;
      gl_FragColor = vec4(mix(vec3(1.0, 0.62, 0.12), vec3(0.45), vDone), (1.0 - smoothstep(0.3, 0.5, r)) * mix(1.0, 0.5, vDone));
    }`;
  const tripGeo = new THREE.BufferGeometry();
  const tripLine = new THREE.Line(tripGeo, tripMat);
  const tripDots = new THREE.Points(tripGeo, tripDotMat);
  for (const o of [tripLine, tripDots]) { o.visible = false; o.frustumCulled = false; o.renderOrder = 3.2; scene.add(o); }
  let trip = { stops: [], next: 0, key: '' };
  // The edge of the view distance: three faint circles, one level and two upright.
  const ball = (() => {
    const a = [], n = 96, at = (k) => [Math.cos(k / n * Math.PI * 2), Math.sin(k / n * Math.PI * 2)];
    for (let k = 0; k < n; k++) {
      const [c, s0] = at(k), [c1, s1] = at(k + 1);
      a.push(c, 0, s0, c1, 0, s1, c, s0, 0, c1, s1, 0, 0, c, s0, 0, c1, s1);
    }
    const geo = new THREE.BufferGeometry(); geo.setAttribute('position', new THREE.Float32BufferAttribute(a, 3));
    const o = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.28, depthWrite: false }));
    o.visible = false; o.renderOrder = 2; scene.add(o);
    return o;
  })();
  const dropGeo = new THREE.BufferGeometry();
  const drops = new THREE.LineSegments(dropGeo, new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.55 }));
  drops.renderOrder = 2;
  scene.add(drops);
  const recSecGeo = new THREE.BufferGeometry();
  const recSecLines = new THREE.LineSegments(recSecGeo, new THREE.LineBasicMaterial({ color: 0xffb020, transparent: true, opacity: 0.8, depthTest: false }));
  recSecLines.renderOrder = 2; recSecLines.frustumCulled = false; recSecLines.visible = false;
  scene.add(recSecLines);
  // Region plan: every system around the centre by status, the picks larger, our claim reach as rings.
  const dotTex = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 64;
    const g = c.getContext('2d'); g.fillStyle = '#fff'; g.beginPath(); g.arc(32, 32, 28, 0, Math.PI * 2); g.fill();
    const t = new THREE.CanvasTexture(c); return t;
  })();
  const ringTex = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 64;
    const g = c.getContext('2d'); g.strokeStyle = '#fff'; g.lineWidth = 7; g.beginPath(); g.arc(32, 32, 26, 0, Math.PI * 2); g.stroke();
    return new THREE.CanvasTexture(c);
  })();
  const rgGeo = new THREE.BufferGeometry(), rgPickGeo = new THREE.BufferGeometry(), rgRingGeo = new THREE.BufferGeometry();
  const rgDots = new THREE.Points(rgGeo, new THREE.PointsMaterial({ size: 8, sizeAttenuation: false, vertexColors: true, map: dotTex, transparent: true, alphaTest: 0.3, depthTest: false }));
  const rgPicks = new THREE.Points(rgPickGeo, new THREE.PointsMaterial({ size: 20, sizeAttenuation: false, color: 0x46d6ff, map: ringTex, transparent: true, alphaTest: 0.3, depthTest: false }));
  const rgRivalGeo = new THREE.BufferGeometry();
  const rgRival = new THREE.Points(rgRivalGeo, new THREE.PointsMaterial({ size: 15, sizeAttenuation: false, color: 0xff4a3a, map: ringTex, transparent: true, alphaTest: 0.3, depthTest: false }));
  const rgHoverGeo = new THREE.BufferGeometry();
  const rgHover = new THREE.Points(rgHoverGeo, new THREE.PointsMaterial({ size: 26, sizeAttenuation: false, color: 0xffffff, map: ringTex, transparent: true, alphaTest: 0.3, depthTest: false }));
  const rgRings = new THREE.LineSegments(rgRingGeo, new THREE.LineBasicMaterial({ color: 0xffc83a, transparent: true, opacity: 0.3, depthTest: false }));
  for (const o of [rgDots, rgPicks, rgRival, rgHover, rgRings]) { o.visible = false; o.frustumCulled = false; o.renderOrder = 4; scene.add(o); }

  function buildStars() {
    if (stars) { scene.remove(stars); stars.geometry.dispose(); stars = null; }
    if (!N) return;
    const S = snap.sys;
    const g = new THREE.BufferGeometry();
    const pos = new Float32Array(N * 3), src = new Float32Array(N), fl = new Float32Array(N), tg = new Float32Array(N), on = new Float32Array(N);
    const ps = new Float32Array(N), cc = new Float32Array(N);
    const kinds = (snap.pp_states || []).map(ppKind), now = Date.parse(snap.t) / 1000 || Date.now() / 1000;
    recent = 0;
    for (let i = 0; i < N; i++) {
      pos[i * 3] = S.x[i]; pos[i * 3 + 1] = S.y[i]; pos[i * 3 + 2] = -S.z[i];
      src[i] = S.src[i]; fl[i] = S.fl[i]; tg[i] = tset.has(S.n[i].toLowerCase()) ? 1 : 0; on[i] = vis[i] === undefined ? 1 : vis[i];
      ps[i] = S.ps[i] >= 0 ? kinds[S.ps[i]] : 0;
      cc[i] = S.cc && S.cc[i] ? Math.max(0, (now - S.cc[i]) / 3600) : 1e6;   // hours since the last control change
      if (cc[i] < 24) recent += 1;
    }
    loadT = performance.now();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('aCol', new THREE.BufferAttribute(new Float32Array(N * 3), 3));
    g.setAttribute('aSrc', new THREE.BufferAttribute(src, 1));
    g.setAttribute('aFl', new THREE.BufferAttribute(fl, 1));
    g.setAttribute('aTgt', new THREE.BufferAttribute(tg, 1));
    g.setAttribute('aOn', new THREE.BufferAttribute(on, 1));
    g.setAttribute('aPs', new THREE.BufferAttribute(ps, 1));
    g.setAttribute('aCc', new THREE.BufferAttribute(cc, 1));
    if (pulseAt.length !== N) { const a = new Float32Array(N); a.set(pulseAt.subarray(0, Math.min(N, pulseAt.length))); pulseAt = a; }
    g.setAttribute('aPu', new THREE.BufferAttribute(pulseAt.slice(), 1));
    stars = new THREE.Points(g, starMat);
    stars.frustumCulled = false;
    stars.renderOrder = 1;
    scene.add(stars);
    colorStars();
  }

  function colorStars() {
    if (!stars) return;
    const S = snap.sys, a = stars.geometry.attributes.aCol;
    for (let i = 0; i < N; i++) {
      let c;
      if (st.focus && st.focus.inf.has(i)) c = st.focus.rgb;
      else if (st.color === 'power') c = S.pp[i] >= 0 ? powRGB[S.pp[i]] : (S.pp[i] === -1 ? NO_POWER_RGB : UNKNOWN_RGB);
      else c = S.c[i] >= 0 ? facRGB[S.c[i]] : NO_OWNER_RGB;
      a.array[i * 3] = c[0]; a.array[i * 3 + 1] = c[1]; a.array[i * 3 + 2] = c[2];
    }
    a.needsUpdate = true;
    dirty = true;
  }

  // ---------------------------------------------------------- visibility ---
  // One mask says which systems are shown: the Systems toggle, the Systems-by-power
  // filter, a selected power's territory and focus mode all narrow it. The view
  // distance runs in the shaders and in inRange.
  function computeVis() {
    if (!snap) return;
    const S = snap.sys;
    vis = new Uint8Array(N);
    for (let i = 0; i < N; i++) {
      vis[i] = st.ov.systems && !st.hidden.has(S.pp[i]) && (!inTerr || inTerr[i]) && (!st.focus || st.focus.inf.has(i)) ? 1 : 0;
    }
    if (stars) { const a = stars.geometry.attributes.aOn; a.array.set(vis); a.needsUpdate = true; }
    visRev += 1;
    dirty = true;
  }
  const inRange = (i) => st.dist <= 0 || Math.hypot(snap.sys.x[i] - st.c.x, snap.sys.y[i] - st.c.y, -snap.sys.z[i] - st.c.z) <= st.dist;
  const shown = (i) => vis[i] === 1 && inRange(i);

  // A power's territory: the systems it controls and every system inside its shells.
  function territory(p) {
    const S = snap.sys, grid = new Map(), t = new Uint8Array(N);
    const key = (a, b, c) => `${a},${b},${c}`;
    for (let i = 0; i < N; i++) {
      if (S.pp[i] !== p) continue;
      t[i] = 1;
      const k = key(Math.floor(S.x[i] / SHELL), Math.floor(S.y[i] / SHELL), Math.floor(S.z[i] / SHELL));
      if (!grid.has(k)) grid.set(k, []);
      grid.get(k).push(i);
    }
    for (let i = 0; i < N; i++) {
      if (t[i]) continue;
      const cx = Math.floor(S.x[i] / SHELL), cy = Math.floor(S.y[i] / SHELL), cz = Math.floor(S.z[i] / SHELL);
      search: for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) for (let dz = -1; dz <= 1; dz++) {
        const list = grid.get(key(cx + dx, cy + dy, cz + dz));
        if (!list) continue;
        for (const j of list) {
          const ex = S.x[i] - S.x[j], ey = S.y[i] - S.y[j], ez = S.z[i] - S.z[j];
          if (ex * ex + ey * ey + ez * ez <= SHELL * SHELL) { t[i] = 1; break search; }
        }
      }
    }
    return t;
  }

  function saveHidden() { store('edmap-hidden-powers', JSON.stringify([...st.hidden])); }

  // The power list shows the powers that are on. Ones turned off fold away behind a
  // "Show all" line under the list, so unused powers don't fill the menu. A power's name
  // selects it (its territory only); the box turns it on or off.
  let showOff = false;
  function renderPowerFilter() {
    const ul = q('.m-powers-rows');
    ul.textContent = '';
    if (!snap) return;
    const c = counts();
    const off = PP_CODES.filter((code) => st.hidden.has(code));
    if (!off.length) showOff = false;
    PP_CODES.forEach((code) => {
      const hidden = st.hidden.has(code);
      if (hidden && !showOff) return;
      const li = document.createElement('li');
      if (hidden) li.className = 'off';
      if (st.sel && st.sel.kind === 'power' && st.sel.p === code) li.classList.add('on');
      const lab = document.createElement('label');
      const box = document.createElement('input'); box.type = 'checkbox'; box.checked = !hidden;
      const name = code >= 0 ? snap.powers.name[code] : (code === -1 ? 'No power' : 'Powerplay not known yet');
      box.setAttribute('aria-label', `Show ${name}`);
      box.addEventListener('change', () => { if (box.checked) st.hidden.delete(code); else st.hidden.add(code); filterChanged(); });
      lab.append(box);
      const rgb = code >= 0 ? powRGB[code] : (code === -1 ? NO_POWER_RGB : UNKNOWN_RGB);
      let nm;
      if (code >= 0) {
        nm = document.createElement('button'); nm.type = 'button'; nm.title = 'Show only this power\'s territory';
        nm.addEventListener('click', () => selectPower(code));
      } else nm = document.createElement('span');
      nm.className = 'nm'; nm.textContent = name;
      const ct = document.createElement('span'); ct.className = 'ct'; ct.textContent = fmt(code >= 0 ? c.per[code] : (code === -1 ? c.none : c.unknown));
      li.append(lab, swatch(rgb, code >= 0 ? 'sw' : 'sw dot'), nm, ct);
      ul.append(li);
    });
    if (off.length) {
      const li = document.createElement('li'); li.className = 'm-pmore';
      const b = document.createElement('button'); b.type = 'button'; b.className = 'm-link';
      b.textContent = showOff ? 'Fold away the ones turned off' : `Show all (${off.length} turned off)`;
      b.setAttribute('aria-expanded', String(showOff));
      b.addEventListener('click', () => { showOff = !showOff; renderPowerFilter(); });
      li.append(b);
      ul.append(li);
    }
  }

  function filterChanged() {
    saveHidden();
    computeVis();
    renderPowerFilter();
    renderLegend();
  }

  // ------------------------------------------------------------ data load ---
  async function loadSnapshot() { useSnapshot(await api('/api/map/snapshot')); }

  const CELL = 25;   // light years per grid cell
  let cells = new Map(), emptyCells = new Map(), popOrder = new Int32Array(0);
  // Recommendations from the advisor (where to work for the campaign, goals and power), by system index.
  let recs = { recs: [], sectors: [], basis: [], hint: null }, recIdx = new Map();
  const cellKey = (cx, cz) => (cx + 8192) * 16384 + (cz + 8192);
  function indexSnap() {
    const S = snap.sys;
    N = S.n.length;
    facRGB = snap.factions.color.map(hex);
    powRGB = snap.powers.color.map(hex);
    facIdx = new Map(snap.factions.name.map((n, k) => [n.toLowerCase(), k]));
    const now = Date.parse(snap.t) / 1000 || Date.now() / 1000;
    ageDays = new Float32Array(N);
    for (let i = 0; i < N; i++) ageDays[i] = S.upd[i] ? Math.max(0, (now - S.upd[i]) / 86400) : 999;
    tset = new Set(((snap.campaign || {}).targets || []).map((t) => String(t).toLowerCase()));
    nameIdx = new Map();
    targetIdx = [];
    for (let i = 0; i < N; i++) {
      const lc = S.n[i].toLowerCase();
      if (!nameIdx.has(lc)) nameIdx.set(lc, i);
      if (tset.has(lc)) targetIdx.push(i);
    }
    // A flat grid over the galaxy plane, so finding the systems near the view never walks all of them.
    // Populated and empty systems sit in separate cells: most seed systems are empty and are only
    // looked at when there are too few populated ones nearby.
    cells = new Map(); emptyCells = new Map();
    for (let i = 0; i < N; i++) {
      const k = cellKey(Math.floor(S.x[i] / CELL), Math.floor(-S.z[i] / CELL)), m = S.pop[i] > 0 ? cells : emptyCells;
      const c = m.get(k);
      if (c) c.push(i); else m.set(k, [i]);
    }
    const pops = [];
    for (let i = 0; i < N; i++) if (S.pop[i] > 0) pops.push(i);
    popOrder = Int32Array.from(pops.sort((a, b) => S.pop[b] - S.pop[a]));
    indexRecs();
  }

  function useSnapshot(s) {
    snap = s;
    liveCols = null; hist = null;
    q('.m-hist-range').value = '0'; q('.m-hist-text').textContent = 'now';
    pulseAt = new Float32Array(0);
    indexSnap();
    if (st.terr >= 0) inTerr = territory(st.terr);
    vis = new Uint8Array(N).fill(1);
    buildStars();
    computeVis();
    buildSurfaces();
    renderLegend();
    renderPowerFilter();
    updateStatus();
    loadExtras();
    dirty = true;
  }

  // Your position and teammates' last known systems, refreshed every minute.
  async function loadExtras() {
    await loadRoute();
    loadTrip();
    loadRecs();
    try {
      const t = await api('/api/map/team');
      team = ((t && t.team) || []).map((m) => ({ i: nameIdx.get(String(m.system).toLowerCase()), who: String(m.commander || '') }))
        .filter((m) => m.i !== undefined && m.who);
    } catch (e) { team = []; }
    dirty = true;
  }

  async function loadRoute() {
    let r;
    try { r = await api('/api/map/route'); } catch (e) { return; }
    if (!r) return;
    if (covas !== !!r.covas) { covas = !!r.covas; if (st.sel && st.sel.kind === 'system') renderPanel(st.sel); }
    const wasName = hereName;
    hereName = r.here && r.here.name ? String(r.here.name) : '';
    const h = hereName ? nameIdx.get(hereName.toLowerCase()) : undefined;
    here = h === undefined ? -1 : h;
    herePos = r.here && [r.here.x, r.here.y, r.here.z].every(Number.isFinite) ? [r.here.x, r.here.y, r.here.z] : null;
    if (hereName !== wasName) {
      if (cam === 'me' && herePos) followMe(wasName ? FLY_MS : 0);
      if (safe) renderSafe();
    }
    const hops = (r.route || []).filter((p) => p && typeof p.name === 'string' && [p.x, p.y, p.z].every(Number.isFinite));
    const at = hops.findIndex((p) => p.name.toLowerCase() === hereName.toLowerCase());
    const key = `${r.timestamp}|${hops.length}|${at}`;
    if (key === route.key) return;
    route = { hops, at, stamp: r.timestamp, key };
    drawRoute();
  }

  function drawRoute() {
    const n = route.hops.length;
    const pos = new Float32Array(n * 3), done = new Float32Array(n);
    route.hops.forEach((p, k) => { pos[k * 3] = p.x; pos[k * 3 + 1] = p.y; pos[k * 3 + 2] = -p.z; done[k] = route.at >= 0 && k < route.at ? 1 : 0; });
    routeGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    routeGeo.setAttribute('aDone', new THREE.BufferAttribute(done, 1));
    routeGeo.setDrawRange(0, n);
    routeGeo.computeBoundingSphere();
    routeLine.visible = routeDots.visible = st.ov.route && n > 1;
    const row = q('.m-route');
    row.hidden = n < 2;
    q('.m-noroute').hidden = n >= 2;
    if (n >= 2) {
      const left = route.at >= 0 ? n - 1 - route.at : n - 1, dest = route.hops[n - 1].name;
      q('.m-route-text').textContent = left > 0 ? `${left} ${left === 1 ? 'jump' : 'jumps'} to ${dest}` : `arrived at ${dest}`;
    }
    dirty = true;
  }

  async function loadTrip() {
    let r;
    try { r = await api('/api/trip'); } catch (e) { return; }
    const t = r && r.trip;
    const stops = t ? (t.stops || []).filter((p) => p && typeof p.name === 'string' && [p.x, p.y, p.z].every(Number.isFinite)) : [];
    const key = t ? `${t.created}|${stops.length}|${t.next}` : '';
    if (key === trip.key) return;
    trip = { stops, next: t ? t.next : 0, key, label: t ? t.label : '' };
    const n = stops.length;
    const pos = new Float32Array(n * 3), done = new Float32Array(n);
    stops.forEach((p, k) => { pos[k * 3] = p.x; pos[k * 3 + 1] = p.y; pos[k * 3 + 2] = -p.z; done[k] = k < trip.next - 1 ? 1 : 0; });
    tripGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    tripGeo.setAttribute('aDone', new THREE.BufferAttribute(done, 1));
    tripGeo.setDrawRange(0, n);
    tripGeo.computeBoundingSphere();
    tripLine.visible = n > 1;
    tripDots.visible = n > 0;
    const row = q('.m-trip');
    row.hidden = n < 1;
    if (n) {
      const nx = stops[trip.next];
      q('.m-trip-text').textContent = `${trip.label}, ${n} stops` + (nx ? `, next ${nx.name}` : ', finished');
    }
    dirty = true;
  }

  function showTrip() {
    if (!trip.stops.length) return;
    const box = new THREE.Box3();
    for (const p of trip.stops) box.expandByPoint(new THREE.Vector3(p.x, p.y * (1 - st.flat), -p.z));
    const sph = box.getBoundingSphere(new THREE.Sphere());
    if (cam === 'me') setCam('free', true);
    unlockControls();
    flyTo(sph.center, Math.max(SYSTEM_DIST, (sph.radius + 25) / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2))), finishView);
  }

  function showRoute() {
    if (route.hops.length < 2) return;
    const box = new THREE.Box3();
    for (const p of route.hops) box.expandByPoint(new THREE.Vector3(p.x, p.y * (1 - st.flat), -p.z));
    const sph = box.getBoundingSphere(new THREE.Sphere());
    flyTo(sph.center, Math.max(SYSTEM_DIST, (sph.radius + 25) / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2))), finishView);
  }

  // ------------------------------------------------------ live updates ---
  // Every 30 seconds while the map shows (and the time slider is at now): fetch what
  // changed since the last snapshot, merge it, pulse the systems that changed and rebuild
  // only the regions they touch.
  async function pollLive() {
    if (!snap || liveCols) return;
    let dl;
    try { dl = await api(`/api/map/snapshot?since=${encodeURIComponent(snap.t)}&epoch=${encodeURIComponent(snap.epoch)}`); }
    catch (e) { return; }
    if (!dl || !dl.sys || liveCols) return;
    if (dl.full) { useSnapshot(dl); return; }
    const r = mergeDelta(dl);
    if (!r.changed.length) return;
    const was = N;
    indexSnap();
    const now = clock();
    if (pulseAt.length !== N) { const a = new Float32Array(N); a.set(pulseAt.subarray(0, Math.min(N, pulseAt.length))); pulseAt = a; }
    for (const i of r.changed) pulseAt[i] = now;
    pulseEnd = now + 8;
    if (st.terr >= 0) inTerr = territory(st.terr);
    if (vis.length !== N) { const v = new Uint8Array(N).fill(1); v.set(vis.subarray(0, Math.min(N, vis.length))); vis = v; }
    buildStars();
    computeVis();
    const groups = surfaceGroups(), keys = new Set(groups.map((g) => g.key));
    for (const k of r.affected) if (!keys.has(k)) removeSurface(k);
    postGroups(groups.filter((g) => r.affected.has(g.key)));
    renderLegend(); renderPowerFilter(); updateStatus();
    lastLive = `Live update ${new Date().toTimeString().slice(0, 5)}: ${fmt(r.changed.length)} ${r.changed.length === 1 ? 'system' : 'systems'} changed${N > was ? `, ${fmt(N - was)} new` : ''}.`;
    q('.m-live').textContent = lastLive;
    dirty = true;
  }

  // Merge a delta snapshot (its own faction and Powerplay state tables) into snap.
  function mergeDelta(dl) {
    const S = snap.sys, D = dl.sys, keys = Object.keys(S), changed = [], affected = new Set(['our', 'target']);
    const fmap = (dl.factions.name || []).map((name, k) => {
      const lc = name.toLowerCase();
      let fi = facIdx.get(lc);
      if (fi === undefined) {
        fi = snap.factions.name.length;
        for (const f of ['name', 'color', 'allegiance', 'government']) snap.factions[f].push((dl.factions[f] || [])[k] ?? null);
        facIdx.set(lc, fi);
      } else snap.factions.color[fi] = dl.factions.color[k];
      return fi;
    });
    snap.pp_states = snap.pp_states || [];
    const smap = (dl.pp_states || []).map((name) => {
      let k = snap.pp_states.indexOf(name);
      if (k < 0) { k = snap.pp_states.length; snap.pp_states.push(name); }
      return k;
    });
    for (let k = 0; k < D.n.length; k++) {
      let i = nameIdx.get(String(D.n[k]).toLowerCase());
      if (i === undefined) {
        i = S.n.length;
        for (const key of keys) S[key].push(0);
        nameIdx.set(String(D.n[k]).toLowerCase(), i);
      } else if (S.pp[i] >= 0) affected.add(`p${S.pp[i]}`);
      for (const key of keys) {
        if (!(key in D)) continue;
        let v = D[key][k];
        if (key === 'c') v = v >= 0 ? fmap[v] : -1;
        else if (key === 'ps') v = v >= 0 ? smap[v] : -1;
        S[key][i] = v;
      }
      if (S.pp[i] >= 0) affected.add(`p${S.pp[i]}`);
      changed.push(i);
    }
    snap.t = dl.t;
    return { changed, affected };
  }

  // ------------------------------------------------------------ history ---
  // The time slider puts the power and controller columns back to what they were
  // `days` ago, from the change log: every system that changed after that moment takes
  // its value from before its first such change. Live updates pause while it is not at now.
  async function setHistory(days) {
    const S = snap.sys, text = q('.m-hist-text');
    if (days < 0 && !hist) {
      text.textContent = 'loading...';
      try { hist = await api('/api/map/history?days=90'); } catch (e) { text.textContent = e.message; return; }
      const fi = (hist.fac.name || []).map((name, k) => {
        const lc = name.toLowerCase();
        let f = facIdx.get(lc);
        if (f === undefined) {
          f = snap.factions.name.length;
          snap.factions.name.push(name); snap.factions.color.push(hist.fac.color[k]);
          snap.factions.allegiance.push(null); snap.factions.government.push(null);
          facIdx.set(lc, f); facRGB.push(hex(hist.fac.color[k]));
        }
        return f;
      });
      hist.ci = hist.pc.map((c) => (c >= 0 ? fi[c] : c));
      hist.ii = hist.n.map((n) => { const i = nameIdx.get(String(n).toLowerCase()); return i === undefined ? -1 : i; });
    }
    if (days >= 0) {
      if (liveCols) { S.pp = liveCols.pp; S.c = liveCols.c; liveCols = null; }
      text.textContent = 'now';
      q('.m-live').textContent = lastLive;
    } else {
      if (!liveCols) liveCols = { pp: S.pp.slice(), c: S.c.slice() };
      const pp = liveCols.pp.slice(), c = liveCols.c.slice(), T = Date.parse(snap.t) / 1000 + days * 86400, seen = new Set();
      for (let j = 0; j < hist.at.length; j++) {
        const i = hist.ii[j];
        if (hist.at[j] <= T || i < 0 || seen.has(i)) continue;
        seen.add(i);
        if (hist.pp[j] !== -9) pp[i] = hist.pp[j];
        if (hist.ci[j] !== -9) c[i] = hist.ci[j];
      }
      S.pp = pp; S.c = c;
      const when = new Date(T * 1000).toISOString().slice(0, 10);
      text.textContent = `${when}, ${fmt(seen.size)} changed since`;
      q('.m-live').textContent = !hist.at.length ? 'No control changes recorded yet: the slider fills in as the live feed reports them.'
        : `Showing ${when}. Changes recorded since ${String(hist.from).slice(0, 10)}. Live updates pause until the slider is back at now.`;
    }
    colorStars();
    if (st.terr >= 0) inTerr = territory(st.terr);
    computeVis(); renderLegend(); renderPowerFilter();
    if (st.sel && st.sel.kind !== 'system') renderPanel(st.sel);
    clearTimeout(histTimer);
    histTimer = setTimeout(buildSurfaces, 350);   // regions rebuild once the slider rests
    dirty = true;
    if (days >= 0) pollLive();
  }

  function startView() {
    const c = snap.campaign || {};
    for (const name of [c.home_system, ...(c.targets || [])]) {
      const i = name ? nameIdx.get(String(name).toLowerCase()) : undefined;
      if (i !== undefined) { placeCamera(sysPoint(i), 420); return; }
    }
    placeCamera(new THREE.Vector3(0, 0, 0), 700);
  }

  // -------------------------------------------------------------- legend ---
  function counts() {
    const S = snap.sys, per = new Array(powRGB.length).fill(0);
    let none = 0, unknown = 0;
    for (let i = 0; i < N; i++) {
      const p = S.pp[i];
      if (p >= 0) per[p] += 1; else if (p === -1) none += 1; else unknown += 1;
    }
    return { per, none, unknown };
  }

  function swatch(rgb, cls) {
    const i = document.createElement('i');
    i.className = cls || 'sw';
    i.style.background = `rgb(${rgb.map((v) => Math.round(v * 255)).join(',')})`;
    return i;
  }

  function legendRow(sw, name, count) {
    const li = document.createElement('li');
    const n = document.createElement('span'); n.className = 'nm'; n.textContent = name;
    const c = document.createElement('span'); c.className = 'ct'; c.textContent = count === null ? '' : fmt(count);
    li.append(sw, n, c);
    return li;
  }

  // A ring as the map draws it around a star, a line for a route, and a small heading between groups.
  function ringKey(rgb) { const i = swatch(rgb, 'sw ring'); i.style.borderColor = i.style.background; i.style.background = 'none'; return i; }
  function legendHead(text) { const li = document.createElement('li'); li.className = 'hd'; li.textContent = text; return li; }
  const legendRegion = () => region.on && !!region.plan;

  // The legend names what the map draws now: the region plan while it is on, else the powers or
  // factions the filters leave, then the marks and lines of the layers that are switched on.
  function renderLegend() {
    const ul = q('.m-legend-rows'), head = q('.m-legend-head'), foot = q('.m-legend-foot');
    ul.textContent = ''; foot.textContent = '';
    if (!snap) return;
    const stars = st.ov.systems, add = (sw, name, count = null) => ul.append(legendRow(sw, name, count));
    if (legendRegion()) {
      const P = region.plan, n = { ours: 0, rival: 0, col: 0, claimed: 0, permit: 0, open: 0, far: 0 };
      for (const s of P.systems) { const k = s.k === 'open' && !s.now ? 'far' : s.k; if (k in n) n[k] += 1; }
      head.textContent = 'Region plan';
      if (P.picks.length) add(ringKey([0.275, 0.839, 1]), 'Best picks', Math.min(P.picks.length, REGION_LABELS));
      for (const [k, name] of [['open', 'Unclaimed, in reach'], ['far', 'Unclaimed, out of reach'], ['ours', 'Ours'], ['col', 'Inhabited'],
        ['rival', `${P.rival || 'Rival'} (rival)`], ['claimed', 'Being built'], ['permit', "Can't be colonised"]]) {
        if (!n[k]) continue;
        const sw = swatch(RG_COLOR[k], 'sw dot');
        if (k === 'rival') sw.style.boxShadow = '0 0 0 2px #ff4a3a';
        add(sw, name, n[k]);
      }
      add(swatch([1, 0.784, 0.227], 'sw line'), `Claim range (${P.claim} ly) and the region's edge`);
    } else if (!stars) {
      head.textContent = 'Systems are switched off';
    } else if (st.focus) {
      head.textContent = 'Focus';
      add(swatch(st.focus.rgb), st.focus.name, st.focus.inf.size);
      foot.textContent = 'Every system it is in, controlled or not. Opacity is its influence there.';
    } else if (st.color === 'power') {
      head.textContent = 'Powers';
      const S = snap.sys, per = new Map();
      for (let i = 0; i < N; i++) if (vis[i] === 1) per.set(S.pp[i], (per.get(S.pp[i]) || 0) + 1);
      for (const code of PP_CODES) {
        if (!per.get(code)) continue;
        if (code >= 0) add(swatch(powRGB[code]), snap.powers.name[code], per.get(code));
        else add(swatch(code === -1 ? NO_POWER_RGB : UNKNOWN_RGB, 'sw dot'), code === -1 ? 'No power' : 'Powerplay not known yet', per.get(code));
      }
      const seed = snap.seed;
      if (seed && seed.powerplay && seed.at) foot.textContent = `Seed from ${String(seed.at).slice(0, 10)}. Powerplay changes every week; live data replaces it as it arrives.`;
      else if (per.get(-2)) foot.textContent = 'Powerplay fills in as the live feed, your journals and your squadron report systems.';
    } else {
      head.textContent = 'Factions';
      const camp = snap.campaign || {};
      add(swatch([0.227, 0.843, 1]), camp.our_faction || 'Our faction (not set)');
      add(swatch([1, 0.165, 0.165]), camp.target_faction || 'Target (not set)');
      add(swatch(NO_OWNER_RGB, 'sw dot'), 'Other factions: stars in their own color');
    }
    const marks = [];
    if (stars) {
      if (st.ov.targets && targetIdx.length) marks.push([ringKey([1, 1, 1]), 'Campaign target']);
      if (st.ov.conflicts) marks.push([ringKey([1, 0.28, 0.12]), 'War or election']);
      if (st.ov.states) marks.push([ringKey([0.55, 0.9, 0.4]), 'Boom'], [ringKey([1, 0.75, 0.2]), 'Trouble']);
      if (st.ov.pp) marks.push([ringKey([1, 0.85, 0.3]), 'Stronghold'], [ringKey([0.55, 0.85, 1]), 'Fortified'], [ringKey([0.7, 0.7, 0.7]), 'Exploited'], [ringKey([1, 0.35, 0.9]), 'Contested']);
      if (st.ov.changes && recent) marks.push([ringKey([1, 1, 1]), Q().fx ? 'Pulsing: control changed in the last 24 h' : 'Larger: control changed in the last 24 h']);
    }
    if (st.ov.recs && recIdx.size) marks.push([swatch([1, 0.76, 0.29], 'sw line'), 'Recommended for your goals']);
    if (st.ov.team && team.length) marks.push([swatch([0.616, 1, 0.541], 'sw line'), 'Teammate']);
    if (st.ov.you && (here >= 0 || herePos)) marks.push([swatch([0.486, 0.953, 1], 'sw dot'), 'You']);
    if (st.ov.route && route.hops.length > 1) marks.push([swatch([0.49, 0.95, 1], 'sw line'), 'Plotted route']);
    if (safeLine.visible) {
      const i = swatch([0.45, 1, 0.55], 'sw line'); i.style.background = 'linear-gradient(90deg, #73ff8c, #ffd94d, #ff4d40)';
      marks.push([i, 'Safe route: green is calm, red is risky']);
    }
    if (tripLine.visible) marks.push([swatch([1, 0.62, 0.12], 'sw line'), 'Your trip']);
    if (marks.length) { ul.append(legendHead('On the map')); for (const [sw, name] of marks) add(sw, name); }
    if (!stars) return;
    const keys = document.createElement('div'); keys.className = 'm-keys';
    for (const [cls, txt] of [['k solid', 'Verified (own or squadron)'], ['k dash', 'Unverified (feed or dump)'], ['k fade', 'Older data fades to gray']]) {
      const s = document.createElement('span'); const i = document.createElement('i'); i.className = cls;
      s.append(i, txt); keys.append(s);
    }
    foot.append(keys);
  }
  // Checked on every drawn frame, so no switch, filter or route has to remember to update the legend.
  let legendKey = '';
  function legendSync() {
    const P = region.plan;
    const key = [st.color, visRev, JSON.stringify(st.ov), st.focus ? st.focus.name : '', legendRegion() ? `${P.center.n}:${P.radius}:${P.claim}:${P.ls}:${P.fetched}` : '',
      route.hops.length > 1, safeLine.visible, tripLine.visible, team.length > 0, recIdx.size > 0, targetIdx.length > 0, recent > 0, Q().fx, here >= 0 || !!herePos].join('|');
    if (key === legendKey) return;
    legendKey = key; renderLegend();
  }

  function setSheet(name) {
    root.dataset.sheet = name;
    qa('[data-sheet]').forEach((b) => { const on = b.dataset.sheet === name; b.classList.toggle('on', on); b.setAttribute('aria-expanded', String(on)); });
  }

  function updateStatus() {
    const t = q('.m-status-text'), credit = q('.m-credit');
    if (!snap) return;
    root.classList.add('ready');   // small screens show the data line only until the map has loaded
    const S = snap.sys;
    const by = [0, 0, 0, 0, 0];
    for (let i = 0; i < N; i++) if (S.src[i] >= 0) by[S.src[i]] += 1;
    t.textContent = `${fmt(N)} systems. Seed ${fmt(by[0])}, live feed ${fmt(by[1] + by[2])} (${fmt(by[2])} confirmed), `
      + `squadron ${fmt(by[3])}, your journal ${fmt(by[4])}.${building ? ' Building territory...' : ''}`;
    credit.textContent = snap.seed && snap.seed.credit ? snap.seed.credit : '';
    const line = q('.m-seedline');
    line.textContent = snap.seed ? `The map was filled from ${snap.seed.source === 'spansh' ? 'Spansh' : 'EDSM'}; the live feed keeps it current.` : 'Nothing downloaded: the map holds live data only.';
  }

  // ------------------------------------------------------------- camera ---
  const sysPoint = (i) => new THREE.Vector3(snap.sys.x[i], snap.sys.y[i] * (1 - st.flat), -snap.sys.z[i]);

  function viewDir() {
    if (st.view === 'flat') return new THREE.Vector3(0, 1, 0.0001).normalize();
    const d = camera.position.clone().sub(controls.target);
    return d.lengthSq() > 1e-6 ? d.normalize() : new THREE.Vector3(0, 0.7, 0.7).normalize();
  }

  function placeCamera(center, dist) {
    const dir = st.view === 'flat' ? new THREE.Vector3(0, 1, 0.0001).normalize() : new THREE.Vector3(0.25, 0.78, 0.58).normalize();
    controls.target.copy(center);
    camera.position.copy(center).addScaledVector(dir, dist);
    camera.lookAt(center);
    dirty = true;
  }

  function saveView() {
    return { pos: camera.position.clone(), tgt: controls.target.clone(), view: st.view, flat: st.flat };
  }

  function flyTo(center, dist, then) {
    const to = { tgt: center.clone(), pos: center.clone().addScaledVector(viewDir(), dist), flat: st.flat };
    startFlight(to, FLY_MS, then);
  }

  // The ship's position in scene space (flat view squashes heights like the stars).
  const hereVec = () => (herePos ? new THREE.Vector3(herePos[0], herePos[1] * (1 - st.flat), -herePos[2]) : null);

  // Camera modes: Free moves anywhere; On me keeps the view centred on the ship, orbit and
  // zoom pivot on it (no pan), and the camera follows each jump. Selecting something, a map
  // link or a bookmark goes back to Free; On me (or m) comes back.
  function setCam(mode, quiet) {
    if (mode === 'me' && !herePos) {
      if (!quiet) note('Your position is not known yet. It shows once the journal has a jump or a login.');
      mode = 'free';
    }
    const was = cam;
    cam = mode;
    store('edmap-cam', mode);
    qa('[data-cam]').forEach((b) => b.classList.toggle('on', b.dataset.cam === mode));
    if (mode === 'me') {
      if (!q('.m-panel').hidden) { q('.m-panel').hidden = true; root.classList.remove('panel-open'); st.saved = null; st.stack = []; setSel(null); }
      followMe(FLY_MS);
    } else if (was === 'me') finishView();
  }
  function followMe(ms) {
    const c = hereVec();
    if (!c) return;
    const d = camera.position.distanceTo(controls.target);
    const dist = Math.min(Math.max(d, 60), 2500);
    unlockControls();
    startFlight({ tgt: c, pos: c.clone().addScaledVector(viewDir(), dist), flat: st.flat }, ms, finishView);
  }

  function startFlight(to, ms, then) {
    const from = { pos: camera.position.clone(), tgt: controls.target.clone(), flat: st.flat };
    if (reduced.matches || !ms) {
      camera.position.copy(to.pos); controls.target.copy(to.tgt); st.flat = to.flat;
      flight = null; dirty = true;
      if (then) then();
      return;
    }
    flight = { t0: performance.now(), ms, from, to, then };
  }

  function stepFlight(now) {
    if (!flight) return;
    const k = Math.min(1, (now - flight.t0) / flight.ms), e = ease(k);
    // Position and target move together on the same curve.
    camera.position.lerpVectors(flight.from.pos, flight.to.pos, e);
    controls.target.lerpVectors(flight.from.tgt, flight.to.tgt, e);
    st.flat = flight.from.flat + (flight.to.flat - flight.from.flat) * e;
    camera.lookAt(controls.target);
    dirty = true;
    if (k >= 1) { const then = flight.then; flight = null; finishView(); if (then) then(); }
  }

  function setView(v) {
    if (v === st.view) return;
    st.view = v;
    qa('[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === v));
    const dist = camera.position.distanceTo(controls.target);
    const dir = v === 'flat' ? new THREE.Vector3(0, 1, 0.0001).normalize() : new THREE.Vector3(0.25, 0.78, 0.58).normalize();
    unlockControls();
    startFlight({ tgt: controls.target.clone(), pos: controls.target.clone().addScaledVector(dir, dist), flat: v === 'flat' ? 1 : 0 }, 650);
  }

  function unlockControls() {
    controls.minPolarAngle = 0; controls.maxPolarAngle = Math.PI;
  }

  // While something is selected the camera is locked on it: orbit and zoom pivot on it,
  // zoom-to-cursor is off and dragging orbits instead of panning. In flat view a locked
  // drag spins the map around the selection without tilting it.
  function finishView() {
    const locked = !!st.sel || cam === 'me';
    controls.zoomToCursor = !locked;
    controls.enablePan = !locked;
    if (st.view === 'flat') {
      controls.screenSpacePanning = true;
      controls.minPolarAngle = 0; controls.maxPolarAngle = locked ? 0.0002 : Math.PI;
      controls.enableRotate = locked;
      controls.mouseButtons = locked
        ? { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE }
        : { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
    } else {
      controls.enableRotate = true;
      controls.minPolarAngle = 0.05; controls.maxPolarAngle = 1.5;
      controls.screenSpacePanning = false;
      controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: locked ? THREE.MOUSE.ROTATE : THREE.MOUSE.PAN };
    }
  }

  // ---------------------------------------------------------- selection ---
  // Anything that opens the panel flies the camera to it first. The view is
  // saved only when the panel opens from closed, so Back always returns to
  // where the commander was before they started looking.
  // Going deeper (galaxy, then a power, faction or sector, then a system) remembers the
  // level above, so Back steps out one level at a time and finally to the view before.
  function select(sel, center, dist) {
    if (cam === 'me') setCam('free', true);
    const panel = q('.m-panel');
    if (panel.hidden) { st.saved = saveView(); st.stack = []; }
    else if (st.sel) {
      while (st.stack.length && LEVEL[st.stack[st.stack.length - 1].sel.kind] >= LEVEL[sel.kind]) st.stack.pop();
      if (LEVEL[sel.kind] > LEVEL[st.sel.kind]) st.stack.push({ sel: st.sel, view: saveView() });
    }
    setSel(sel);
    panel.hidden = false; root.classList.add('panel-open'); setSheet('');
    if (SMALL.matches) openPanel('');
    unlockControls();
    flyTo(center, dist, finishView);
    renderPanel(sel);
  }

  // Selection side effects: the territory filter follows a selected power, also while
  // drilling into one of its systems; the sector square shows for a sector.
  function setSel(sel) {
    st.sel = sel;
    let terr = -1;
    if (sel && sel.kind === 'power') terr = sel.p;
    else if (sel && st.stack.some((x) => x.sel.kind === 'power')) terr = st.stack.find((x) => x.sel.kind === 'power').sel.p;
    if (terr !== st.terr) { st.terr = terr; inTerr = terr >= 0 ? territory(terr) : null; computeVis(); }
    sectorLine.visible = !!sel && sel.kind === 'sector';
    if (sectorLine.visible) {
      const x0 = sel.ix * 100, z0 = sel.iz * 100, a = sectorLine.geometry.attributes.position;
      a.setXYZ(0, x0, 0, -z0); a.setXYZ(1, x0 + 100, 0, -z0); a.setXYZ(2, x0 + 100, 0, -(z0 + 100)); a.setXYZ(3, x0, 0, -(z0 + 100));
      a.needsUpdate = true; sectorLine.geometry.computeBoundingSphere();
    }
    q('.m-locked').textContent = sel ? `Locked on: ${sel.name}` : '';
    if (snap) { renderLegend(); renderPowerFilter(); }
    dirty = true;
  }

  function closePanel() {
    q('.m-panel').hidden = true; root.classList.remove('panel-open');
    st.saved = null; st.stack = [];
    setSel(null);
    if (!flight) finishView();
  }

  function back() {
    if (st.stack.length) {
      const prev = st.stack.pop();
      setSel(prev.sel);
      renderPanel(prev.sel);
      st.view = prev.view.view;
      qa('[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === st.view));
      unlockControls();
      startFlight({ pos: prev.view.pos, tgt: prev.view.tgt, flat: prev.view.flat }, FLY_MS, finishView);
      return;
    }
    const saved = st.saved;
    if (!saved) { closePanel(); return; }
    st.view = saved.view;
    qa('[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === saved.view));
    unlockControls();
    startFlight({ pos: saved.pos, tgt: saved.tgt, flat: saved.flat }, FLY_MS, () => { finishView(); });
    closePanel();
  }

  function selectSystem(i) {
    if (!Number.isInteger(i) || i < 0 || i >= N) return;
    select({ kind: 'system', i, name: snap.sys.n[i] }, sysPoint(i), SYSTEM_DIST);
  }

  function selectFaction(fname) {
    const S = snap.sys;
    const fi = snap.factions.name.findIndex((n) => n.toLowerCase() === fname.toLowerCase());
    const pts = [];
    for (let i = 0; i < N; i++) if (S.c[i] === fi) pts.push(sysPoint(i));
    if (!pts.length) return false;
    const box = new THREE.Box3().setFromPoints(pts);
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const dist = Math.max(SYSTEM_DIST, (sphere.radius + 20) / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)));
    select({ kind: 'faction', fi, name: snap.factions.name[fi], count: pts.length }, sphere.center, dist);
    return true;
  }

  // Frame a set of points: centre and a distance that fits them on screen.
  function frameOf(idx) {
    if (!idx.length) return null;
    const box = new THREE.Box3();
    for (const i of idx) box.expandByPoint(sysPoint(i));
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const dist = Math.max(SYSTEM_DIST, (sphere.radius + 20) / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)));
    return { center: sphere.center, dist: Math.min(dist, 60000) };
  }

  function selectPower(p) {
    if (!snap) return;
    if (st.sel && st.sel.kind === 'power' && st.sel.p === p) { back(); return; }
    const S = snap.sys, idx = [];
    for (let i = 0; i < N; i++) if (S.pp[i] === p) idx.push(i);
    const f = frameOf(idx);
    if (!f) { note(`No systems for ${snap.powers.name[p]} in the map data yet.`); return; }
    select({ kind: 'power', p, name: snap.powers.name[p], count: idx.length }, f.center, f.dist);
  }

  function selectGalaxy() {
    if (!snap || !N) return;
    const idx = [];
    for (let i = 0; i < N; i++) if (vis[i]) idx.push(i);
    const f = frameOf(idx.length ? idx : [...Array(N).keys()]);
    select({ kind: 'galaxy', name: 'Whole galaxy' }, f.center, f.dist);
  }

  function selectSector(ix, iz) {
    const x0 = ix * 100, z0 = iz * 100;
    select({ kind: 'sector', ix, iz, name: `Sector x ${x0} to ${x0 + 100}, z ${z0} to ${z0 + 100}` },
      new THREE.Vector3(x0 + 50, 0, -(z0 + 50)), 190);
  }

  // The point on the galactic plane under the cursor, in Elite x and z.
  const ray = new THREE.Raycaster();
  const planeY0 = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  function planeHit(px, py) {
    ray.setFromCamera(new THREE.Vector2(px / canvas.clientWidth * 2 - 1, 1 - py / canvas.clientHeight * 2), camera);
    const hit = ray.ray.intersectPlane(planeY0, new THREE.Vector3());
    return hit ? { x: hit.x, z: -hit.z } : null;
  }

  // The shown controlled system whose shell the cursor is over, nearest the camera.
  function shellHit(px, py) {
    ray.setFromCamera(new THREE.Vector2(px / canvas.clientWidth * 2 - 1, 1 - py / canvas.clientHeight * 2), camera);
    const o = ray.ray.origin, d = ray.ray.direction, S = snap.sys, fy = 1 - st.flat, c = snap.campaign || {};
    const ours = new Set([c.our_faction, c.target_faction].filter(Boolean).map((n) => n.toLowerCase()));
    let best = -1, bt = Infinity;
    for (let i = 0; i < N; i++) {
      if (!shown(i)) continue;
      if (st.focus ? !st.focus.inf.has(i) : (st.color === 'power' ? S.pp[i] < 0 : !(S.c[i] >= 0 && ours.has(snap.factions.name[S.c[i]].toLowerCase())))) continue;
      const ex = S.x[i] - o.x, ey = S.y[i] * fy - o.y, ez = -S.z[i] - o.z;
      const t = ex * d.x + ey * d.y + ez * d.z;
      if (t <= 0 || t >= bt) continue;
      if (ex * ex + ey * ey + ez * ez - t * t <= SHELL * SHELL) { bt = t; best = i; }
    }
    return best;
  }

  async function setFocus(name) {
    if (!name) {
      st.focus = null;
      removeSurface('focus'); pending.delete('focus');
    } else {
      let d;
      try { d = await api(`/api/map/faction?name=${encodeURIComponent(name)}`); } catch (e) { note(e.message); return; }
      const inf = new Map();
      (d.n || []).forEach((n, k) => { const i = nameIdx.get(String(n).toLowerCase()); if (i !== undefined) inf.set(i, Number(d.inf[k]) || 0); });
      if (!inf.size) { note(`No presence data for ${name} yet.`); return; }
      st.focus = { name: d.faction || name, rgb: hex(d.color || '#ffffff'), inf };
      postGroups([focusGroup()]);
    }
    q('.m-focus').hidden = !st.focus;
    q('.m-focus-name').textContent = st.focus ? st.focus.name : '';
    computeVis(); colorStars(); renderLegend();
    if (st.sel) renderPanel(st.sel);
  }

  async function setFactionColor(name, color) {
    try {
      const r = await api('/api/map/color', { faction: name, color });
      const fi = snap.factions.name.findIndex((n) => n.toLowerCase() === name.toLowerCase());
      if (fi >= 0 && r.color) { snap.factions.color[fi] = r.color; facRGB[fi] = hex(r.color); colorStars(); }
      note(color ? `${name} is now drawn in ${r.color}.` : `${name} is back to its own color.`);
    } catch (e) { note(e.message); }
  }

  function colorControl(name, current) {
    const wrap = document.createElement('span'); wrap.className = 'm-colorctl';
    const inp = document.createElement('input'); inp.type = 'color'; inp.value = /^#[0-9a-f]{6}$/i.test(current || '') ? current : '#888888';
    inp.title = `Color for ${name}`;
    inp.addEventListener('change', () => setFactionColor(name, inp.value));
    const reset = document.createElement('button'); reset.type = 'button'; reset.className = 'm-link'; reset.textContent = 'Reset';
    reset.addEventListener('click', () => setFactionColor(name, null));
    wrap.append(inp, reset);
    return wrap;
  }

  function focusButton(name) {
    const on = st.focus && st.focus.name.toLowerCase() === name.toLowerCase();
    return button(on ? 'Stop focus' : 'Focus', () => setFocus(on ? null : name));
  }

  // ---------------------------------------------------- bookmarks, sharing ---
  let bookmarks = [], squad = { linked: false, bookmarks: [] };

  // What a bookmark or a map link remembers: the selection, the camera and the filters.
  function currentView() {
    const sel = st.sel;
    let s = null;
    if (sel) {
      if (sel.kind === 'system' || sel.kind === 'faction') s = { kind: sel.kind, name: sel.name };
      else if (sel.kind === 'power') s = { kind: 'power', name: sel.name };
      else if (sel.kind === 'sector') s = { kind: 'sector', ix: sel.ix, iz: sel.iz };
      else if (sel.kind === 'galaxy') s = { kind: 'galaxy' };
    }
    const r = (v) => [v.x, v.y, v.z].map((n) => Math.round(n * 100) / 100);
    return { v: 1, sel: s, cam: { pos: r(camera.position), tgt: r(controls.target) }, view: st.view, color: st.color, op: st.op,
      hidden: [...st.hidden], dist: st.dist, ov: { ...st.ov } };
  }

  function applyView(v) {
    if (cam === 'me') setCam('free', true);
    if (!v || !v.cam || !Array.isArray(v.cam.pos) || !Array.isArray(v.cam.tgt)) { note('That map link is not valid.'); return false; }
    const num = (a) => a.length === 3 && a.every((n) => Number.isFinite(n) && Math.abs(n) <= 100000);
    if (!num(v.cam.pos) || !num(v.cam.tgt)) { note('That map link is not valid.'); return false; }
    if (v.color === 'power' || v.color === 'faction') setColor(v.color);
    if (v.op === 'inf' || v.op === 'lead') { st.op = v.op; qa('[data-op]').forEach((b) => b.classList.toggle('on', b.dataset.op === st.op)); }
    if (v.ov && typeof v.ov === 'object') {
      for (const k of Object.keys(st.ov)) if (k in v.ov) st.ov[k] = !!v.ov[k];
      qa('[data-ov]').forEach((c) => { c.checked = !!st.ov[c.dataset.ov]; });
      routeLine.visible = routeDots.visible = st.ov.route && route.hops.length > 1;
    }
    if (Array.isArray(v.hidden)) { st.hidden = new Set(v.hidden.filter((h) => PP_CODES.includes(h))); filterChanged(); }
    if (RANGES.includes(v.dist)) setDist(v.dist, true);
    const s = v.sel;
    let ok = true;
    if (s && s.kind === 'system') { const i = nameIdx.get(String(s.name || '').toLowerCase()); if (i !== undefined) selectSystem(i); else ok = false; }
    else if (s && s.kind === 'faction') ok = !!selectFaction(String(s.name || ''));
    else if (s && s.kind === 'power') { const p = snap.powers.name.findIndex((n) => n === s.name); if (p >= 0) selectPower(p); else ok = false; }
    else if (s && s.kind === 'sector' && Number.isInteger(s.ix) && Number.isInteger(s.iz)) selectSector(s.ix, s.iz);
    else if (s && s.kind === 'galaxy') selectGalaxy();
    else if (!q('.m-panel').hidden) closePanel();
    if (!ok) note(`${s.name || 'That selection'} is not in your map data; showing the same place instead.`);
    const view = v.view === 'flat' ? 'flat' : '3d';
    st.view = view;
    qa('[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === view));
    startFlight({ pos: new THREE.Vector3(...v.cam.pos), tgt: new THREE.Vector3(...v.cam.tgt), flat: view === 'flat' ? 1 : 0 }, FLY_MS, finishView);
    return true;
  }

  function mapLink() { return `#map/view=${encodeView(currentView())}`; }

  // A short text for Discord or in-game chat. Names are the data's own.
  function shareText(sel) {
    if (sel.kind === 'region') return `${sel.name} (x ${Math.round(sel.rs.x)}, y ${Math.round(sel.rs.y)}, z ${Math.round(sel.rs.z)}), ${regionWhat(sel.rs)}`;
    const S = snap.sys, at = (i) => `(x ${Math.round(S.x[i])}, y ${Math.round(S.y[i])}, z ${Math.round(S.z[i])})`;
    const pw = (i) => (S.pp[i] >= 0 ? snap.powers.name[S.pp[i]] : (S.pp[i] === -1 ? 'none' : 'not known'));
    if (sel.kind === 'system') {
      const i = sel.i, c = S.c[i] >= 0 ? snap.factions.name[S.c[i]] : 'no controlling faction';
      return `${S.n[i]} ${at(i)}, controlled by ${c}, Power: ${pw(i)}`;
    }
    if (sel.kind === 'sector') {
      const a = sectorAnchor(sel);
      if (a < 0) return `Sector x ${sel.ix * 100} to ${sel.ix * 100 + 100}, z ${sel.iz * 100} to ${sel.iz * 100 + 100}, 100 ly, no systems`;
      const per = new Map();
      for (let i = 0; i < N; i++) if (inSector(sel, i) && S.pp[i] >= 0) per.set(S.pp[i], (per.get(S.pp[i]) || 0) + 1);
      const top = [...per].sort((x, y) => y[1] - x[1])[0];
      return `Sector around ${S.n[a]} ${at(a)}, 100 ly, Power: ${top ? snap.powers.name[top[0]] : 'none'}`;
    }
    if (sel.kind === 'power') return `${sel.name}: ${fmt(sel.count)} systems controlled`;
    if (sel.kind === 'faction') return `${sel.name}: controls ${fmt(sel.count)} systems`;
    return `Whole galaxy: ${fmt(N)} systems in the map data`;
  }
  const inSector = (sel, i) => { const S = snap.sys; return S.x[i] >= sel.ix * 100 && S.x[i] < sel.ix * 100 + 100 && S.z[i] >= sel.iz * 100 && S.z[i] < sel.iz * 100 + 100; };
  function sectorAnchor(sel) {
    let best = -1;
    for (let i = 0; i < N; i++) if (inSector(sel, i) && (best < 0 || snap.sys.pop[i] > snap.sys.pop[best])) best = i;
    return best;
  }

  async function copy(text, what) {
    try { await navigator.clipboard.writeText(text); note(`${what} copied.`); }
    catch (e) { note(`Could not use the clipboard. ${what}: ${text}`); }
  }

  function shareActions(sel) {
    const acts = q('.m-actions');
    acts.append(button('Bookmark', () => addBookmark(sel)));
    if (squad.linked) acts.append(button('Share to squadron', async () => {
      const r = await bookmarkAction({ action: 'add', name: sel.name, view: currentView() });
      if (r) { openPanel('bms'); await squadAction({ action: 'share', id: r.bookmark.id }); }
    }));
    acts.append(button('Copy share text', () => copy(shareText(sel), 'Share text')));
    acts.append(button('Copy map link', () => copy(mapLink(), 'Map link (paste it into the map search to open it)')));
    const anchor = sel.kind === 'system' ? snap.sys.n[sel.i] : (sel.kind === 'sector' ? (sectorAnchor(sel) >= 0 ? snap.sys.n[sectorAnchor(sel)] : null) : null);
    if (anchor) acts.append(button('Ask the advisor', () => ask(anchor)));
  }

  async function ask(name) {
    if (!SAFE.test(name)) { note('Refused: not a plain system name.'); return; }
    try {
      const d = await api('/api/map/ask', { system: name });
      if (!d.ok) { note(d.error || 'Refused.'); return; }
      if (d.mode === 'covas') { note(`Sent to COVAS:NEXT: "Brief me on the sector around ${d.system}."`); return; }
      note(d.reply || 'No brief.');
    } catch (e) { note(e.message); }
  }

  async function loadBookmarks(refresh) {
    try {
      const r = (await api(`/api/map/bookmarks${refresh ? '?refresh=1' : ''}`)) || {};
      bookmarks = r.bookmarks || [];
      if (r.squad) squad = r.squad;
      if (r.squad && r.squad.note) note(r.squad.note);
    } catch (e) { bookmarks = []; }
    renderBookmarks();
  }

  async function squadAction(body) {
    try {
      const r = await api('/api/map/bookmarks', body);
      if (!r.ok) { note(r.error || 'Not done.'); return; }
      squad = { linked: r.linked, bookmarks: r.bookmarks || [], can_remove_any: r.can_remove_any };
      note(r.note || '');
      renderBookmarks();
    } catch (e) { note(e.message); }
  }

  async function bookmarkAction(body) {
    try {
      const r = await api('/api/map/bookmarks', body);
      if (!r.ok) { note(r.error || 'Not saved.'); return null; }
      bookmarks = r.bookmarks || [];
      renderBookmarks();
      return r;
    } catch (e) { note(e.message); return null; }
  }

  async function addBookmark(sel) {
    const r = await bookmarkAction({ action: 'add', name: sel.name, view: currentView() });
    if (!r) return;
    openPanel('bms');
    note(`Bookmarked as "${r.bookmark.name}". Rename it in the Bookmarks list.`);
  }

  const KIND_TEXT = { system: 'system', faction: 'faction', power: 'power', sector: 'sector', galaxy: 'galaxy' };
  function renderBookmarks() {
    const ul = q('.m-bmrows');
    ul.textContent = '';
    q('.m-bmcount').textContent = bookmarks.length ? `(${bookmarks.length})` : '';
    q('.m-bmempty').hidden = bookmarks.length > 0;
    for (const b of bookmarks) {
      const li = document.createElement('li');
      const go = document.createElement('button'); go.type = 'button'; go.className = 'm-link nm'; go.textContent = b.name;
      go.title = 'Fly there';
      go.addEventListener('click', () => applyView(b.view));
      const meta = document.createElement('span'); meta.className = 'meta';
      meta.textContent = `${b.view.sel ? KIND_TEXT[b.view.sel.kind] : 'view'}, ${b.saved ? b.saved.slice(0, 10) : ''}`;
      const ren = document.createElement('button'); ren.type = 'button'; ren.className = 'm-link'; ren.textContent = 'Rename';
      ren.addEventListener('click', () => {
        const inp = document.createElement('input'); inp.type = 'text'; inp.maxLength = 60; inp.value = b.name; inp.className = 'm-bmname';
        go.replaceWith(inp); inp.focus(); inp.select();
        const done = (save) => { if (save && inp.value.trim() && inp.value.trim() !== b.name) bookmarkAction({ action: 'rename', id: b.id, name: inp.value.trim() }); else renderBookmarks(); };
        inp.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') done(true); else if (ev.key === 'Escape') done(false); ev.stopPropagation(); });
        inp.addEventListener('blur', () => done(true));
      });
      const del = document.createElement('button'); del.type = 'button'; del.className = 'm-link'; del.textContent = 'Delete';
      del.addEventListener('click', () => bookmarkAction({ action: 'delete', id: b.id }));
      const tools = document.createElement('span'); tools.className = 'tools'; tools.append(ren, del);
      if (squad.linked) {
        const shared = squad.bookmarks.find((x) => x.mine && x.id === b.id);
        const sh = document.createElement('button'); sh.type = 'button'; sh.className = 'm-link';
        sh.textContent = shared ? 'Unshare' : 'Share';
        sh.title = shared ? 'Take it back from the squadron' : 'Share to squadron';
        sh.addEventListener('click', () => squadAction(shared ? { action: 'unshare', seq: shared.seq } : { action: 'share', id: b.id }));
        tools.prepend(sh);
      }
      li.append(go, meta, tools);
      ul.append(li);
    }
    // Shared by squadron: other people's names, rendered as text; their views were checked by the plugin.
    const box = q('.m-squadbm'), sq = q('.m-sqrows');
    box.hidden = !squad.linked;
    sq.textContent = '';
    const theirs = (squad.bookmarks || []).filter((x) => !x.mine);
    q('.m-sqempty').hidden = theirs.length > 0;
    for (const b of theirs) {
      const li = document.createElement('li');
      const go = document.createElement('button'); go.type = 'button'; go.className = 'm-link nm'; go.textContent = b.name;
      go.title = 'Fly there';
      go.addEventListener('click', () => applyView(b.view));
      const meta = document.createElement('span'); meta.className = 'meta';
      meta.textContent = `${b.view.sel ? KIND_TEXT[b.view.sel.kind] : 'view'}, shared by ${b.commander}${b.shared ? `, ${b.shared.slice(0, 10)}` : ''}`;
      const tools = document.createElement('span'); tools.className = 'tools';
      const keep = document.createElement('button'); keep.type = 'button'; keep.className = 'm-link'; keep.textContent = 'Keep';
      keep.title = 'Copy into your own bookmarks';
      keep.addEventListener('click', () => bookmarkAction({ action: 'add', name: b.name, view: b.view }).then((r) => { if (r) note(`Kept "${b.name}" in your bookmarks.`); }));
      tools.append(keep);
      if (squad.can_remove_any) {
        const rm = document.createElement('button'); rm.type = 'button'; rm.className = 'm-link'; rm.textContent = 'Remove';
        rm.title = 'Remove it from the squadron (owner and officers)';
        rm.addEventListener('click', () => squadAction({ action: 'unshare', seq: b.seq }));
        tools.append(rm);
      }
      li.append(go, meta, tools);
      sq.append(li);
    }
  }
  // ------------------------------------------------------ recommendations ---
  const REC_LABELS = 12;   // the best few get a name on the map; the menu lists the rest
  function indexRecs() {
    recIdx = new Map();
    if (!snap) return;
    for (const r of recs.recs || []) {
      const i = nameIdx.get(String(r.name || '').toLowerCase());
      if (i !== undefined && !recIdx.has(i)) recIdx.set(i, r);
    }
  }
  async function loadRecs() {
    let d;
    try { d = await api('/api/map/recs'); } catch (e) { return; }
    if (!d || !Array.isArray(d.recs)) return;
    recs = { recs: d.recs, sectors: Array.isArray(d.sectors) ? d.sectors : [], basis: Array.isArray(d.basis) ? d.basis : [], hint: d.hint || null };
    indexRecs();
    renderRecs();
    const a = [];
    for (const sc of recs.sectors) {
      if (!Number.isInteger(sc.ix) || !Number.isInteger(sc.iz)) continue;
      const x0 = sc.ix * 100, x1 = x0 + 100, z0 = -sc.iz * 100, z1 = z0 - 100;   // the map's z runs the other way
      a.push(x0, 0, z0, x1, 0, z0, x1, 0, z0, x1, 0, z1, x1, 0, z1, x0, 0, z1, x0, 0, z1, x0, 0, z0);
    }
    recSecGeo.setAttribute('position', new THREE.Float32BufferAttribute(a, 3));
    dirty = true;
  }
  function renderRecs() {
    q('.m-rccount').textContent = recs.recs.length ? `(${recs.recs.length})` : '';
    q('.m-rcbasis').textContent = recs.hint || (recs.basis.length ? `For ${recs.basis.join('; ')}.` : '');
    const ul = q('.m-rcrows');
    ul.textContent = '';
    for (const r of recs.recs.slice(0, 30)) {
      const li = document.createElement('li');
      const go = document.createElement('button'); go.type = 'button'; go.className = 'm-link nm';
      const tag = document.createElement('span'); tag.className = 'm-rctag'; tag.textContent = r.verb;
      go.append(tag, ` ${r.name}`);
      go.title = (r.missions || []).join('\n');
      go.addEventListener('click', () => {
        const i = nameIdx.get(String(r.name).toLowerCase());
        if (i !== undefined) selectSystem(i); else note(`${r.name} is not in the map data yet.`);
      });
      const why = document.createElement('div'); why.className = 'meta'; why.textContent = (r.reasons || [])[0] || '';
      li.append(go, why);
      ul.append(li);
    }
    const sec = q('.m-rcsec'), su = q('.m-rcsrows');
    su.textContent = '';
    sec.hidden = !recs.sectors.length;
    for (const sc of recs.sectors) {
      const li = document.createElement('li');
      const go = document.createElement('button'); go.type = 'button'; go.className = 'm-link nm';
      go.textContent = `Around ${sc.top}`;
      go.addEventListener('click', () => selectSector(sc.ix, sc.iz));
      const ct = document.createElement('span'); ct.className = 'ct'; ct.textContent = `${sc.n} picks`;
      li.append(go, ct);
      su.append(li);
    }
  }
  function recSection(list) {
    // Why and what to do, as a heading and plain lists (no box), for the panel.
    const wrap = document.createElement('div'); wrap.className = 'm-rec';
    for (const r of list) {
      const h = document.createElement('div'); h.className = 'm-rechead';
      const tag = document.createElement('span'); tag.className = 'm-rctag'; tag.textContent = r.verb;
      h.append(tag, list.length > 1 ? ` ${r.name}` : ' What to do here');
      const why = document.createElement('p'); why.textContent = (r.reasons || []).join(' ');
      const ul = document.createElement('ul');
      for (const m of r.missions || []) { const li = document.createElement('li'); li.textContent = m; ul.append(li); }
      wrap.append(h, why, ul);
    }
    return wrap;
  }

  // ------------------------------------------------------------- region plan ---
  const REGION_LABELS = 10;
  // The game's System Colonisation colours: grey unclaimed, red can't be colonised, yellow your colonies,
  // pink inhabited. Out of reach is a darker grey, being built a darker pink; rivals are pink with a red ring.
  const RG_COLOR = { ours: [1.0, 0.82, 0.22], rival: [1.0, 0.45, 0.78], col: [1.0, 0.45, 0.78],
    claimed: [0.62, 0.30, 0.50], permit: [0.95, 0.22, 0.18], open: [0.86, 0.86, 0.86], far: [0.40, 0.40, 0.40] };
  const RG_WORDS = { ours: 'Ours', rival: 'Rival, inhabited', col: 'Inhabited', claimed: 'Being built (claimed)',
    permit: "Can't be colonised (permit locked)", open: 'Unclaimed' };
  const region = { on: recall('edmap-rg-on') === '1', plan: null, flat: -1, busy: false, open: -1, hover: -1 };
  function regionParams() {
    const v = (sel) => q(sel).value.trim();
    return { center: v('.m-rg-center'), radius: v('.m-rg-radius'), claim: v('.m-rg-claim'), ls: v('.m-rg-ls') };
  }
  function saveRegionParams() { store('edmap-rg', JSON.stringify(regionParams())); }
  function restoreRegionParams() {
    let p = {};
    try { p = JSON.parse(recall('edmap-rg') || '{}') || {}; } catch (e) { p = {}; }
    if (typeof p.center === 'string') q('.m-rg-center').value = p.center.slice(0, 64);
    for (const [k, sel] of [['radius', '.m-rg-radius'], ['claim', '.m-rg-claim'], ['ls', '.m-rg-ls']]) if (p[k]) q(sel).value = p[k];
    q('.m-rg-rv').textContent = `${q('.m-rg-radius').value} ly`;
    q('.m-rg-on').checked = region.on;
  }
  const rgVec = (p) => new THREE.Vector3(p.x, p.y * (1 - st.flat), -p.z);
  function buildRegion() {
    const P = region.plan;
    region.flat = st.flat;
    if (!P) return;
    const pos = [], col = [];
    for (const s of P.systems) {
      const k = s.k === 'open' && !s.now ? 'far' : s.k;
      pos.push(s.x, s.y * (1 - st.flat), -s.z); col.push(...(RG_COLOR[k] || RG_COLOR.col));
    }
    rgGeo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    rgGeo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    const pp = [];
    for (const pk of P.picks.slice(0, REGION_LABELS)) pp.push(pk.x, pk.y * (1 - st.flat), -pk.z);
    rgPickGeo.setAttribute('position', new THREE.Float32BufferAttribute(pp, 3));
    const rv = [];
    for (const s of P.systems) if (s.k === 'rival') rv.push(s.x, s.y * (1 - st.flat), -s.z);
    rgRivalGeo.setAttribute('position', new THREE.Float32BufferAttribute(rv, 3));
    rgHover.userData.n = null;
    // Claim reach: a flat circle of the claim range around each of our systems, and the region's edge.
    const seg = [], ring = (cx, cy, cz, r, n) => {
      for (let i = 0; i < n; i++) {
        const a0 = i / n * Math.PI * 2, a1 = (i + 1) / n * Math.PI * 2;
        seg.push(cx + r * Math.cos(a0), cy, cz + r * Math.sin(a0), cx + r * Math.cos(a1), cy, cz + r * Math.sin(a1));
      }
    };
    for (const s of P.systems) if (s.k === 'ours') ring(s.x, s.y * (1 - st.flat), -s.z, P.claim, 48);
    ring(P.center.x, P.center.y * (1 - st.flat), -P.center.z, P.radius, 128);
    rgRingGeo.setAttribute('position', new THREE.Float32BufferAttribute(seg, 3));
    dirty = true;
  }
  async function planRegion(refresh) {
    if (region.busy) return;
    region.busy = true;
    const go = q('.m-rg-go');
    go.disabled = true;
    q('.m-rg-sum').textContent = 'Planning... the first time for a centre downloads the area from Spansh (a few seconds).';
    saveRegionParams();
    const p = regionParams();
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(p)) if (v) qs.set(k, v);
    if (refresh) qs.set('refresh', '1');
    try {
      const d = await api('/api/map/region?' + qs.toString());
      if (!d || !d.ok) { q('.m-rg-sum').textContent = (d && d.error) || 'The plan failed.'; return; }
      region.plan = d; region.open = -1;
      if (!q('.m-rg-center').value.trim()) q('.m-rg-center').placeholder = d.center.n;
      buildRegion(); renderRegion();
      if (!region.on) setRegionOn(true);
    } catch (e) {
      q('.m-rg-sum').textContent = e.message;
    } finally {
      region.busy = false; go.disabled = false;
    }
  }
  function renderRegion() {
    const P = region.plan;
    if (!P) return;
    const c = P.counts;
    q('.m-rgcount').textContent = `(${c.claimable})`;
    q('.m-rg-sum').textContent = `Within ${P.radius} ly of ${P.center.n}: ${c.open} unclaimed systems, ${c.claimable} in reach now `
      + `(a colony within ${P.claim} ly). Ours ${c.ours}, ${P.rival || 'rival'} ${c.rival}, others ${c.col}, being built ${c.claimed}, permit locked ${c.permit || 0}. `
      + `Data from ${P.fetched}.`;
    q('.m-rg-basis').textContent = `${P.basis} ${P.credit}`;
    const ol = q('.m-rg-rows');
    ol.textContent = '';
    P.picks.forEach((pk, k) => {
      const li = document.createElement('li');
      const go = document.createElement('button'); go.type = 'button'; go.className = 'm-link nm';
      go.textContent = `${pk.name}`;
      go.title = 'Fly the map there and show why';
      const meta = document.createElement('div'); meta.className = 'meta';
      meta.textContent = `${pk.now ? 'Claimable now' : (pk.via ? 'After ' + pk.via : 'Out of reach')}. Score ${pk.score}, ${pk.dist} ly from the centre, ${pk.bodies_in} of ${pk.bodies_all} bodies within ${P.ls} ls.`;
      const more = document.createElement('div'); more.className = 'm-rg-more'; more.hidden = region.open !== k;
      for (const w of pk.why) { const pp = document.createElement('p'); pp.textContent = w; more.append(pp); }
      if (pk.unlocks.length) { const pp = document.createElement('p'); pp.textContent = 'Brings into reach: ' + pk.unlocks.join(', ') + '.'; more.append(pp); }
      const tools = document.createElement('div'); tools.className = 'm-rg-tools';
      const plotB = document.createElement('button'); plotB.type = 'button'; plotB.className = 'm-link'; plotB.textContent = 'Plot route';
      plotB.addEventListener('click', () => plot(pk.name));
      const copyB = document.createElement('button'); copyB.type = 'button'; copyB.className = 'm-link'; copyB.textContent = 'Copy name';
      copyB.addEventListener('click', async () => { try { await navigator.clipboard.writeText(pk.name); note(`${pk.name} copied.`); } catch (e) { note(pk.name); } });
      tools.append(plotB, copyB); more.append(tools);
      go.addEventListener('click', () => {
        region.open = region.open === k ? -1 : k;
        for (const [j, el] of [...ol.querySelectorAll('.m-rg-more')].entries()) el.hidden = j !== region.open;
        if (!region.on) setRegionOn(true);
        const k2 = region.plan.systems.findIndex((x) => x.n === pk.name);
        if (k2 >= 0) selectRegion(k2); else { if (cam === 'me') setCam('free', true); flyTo(rgVec(pk), 70); }
      });
      li.append(go, meta, more);
      ol.append(li);
    });
  }
  function setRegionOn(on) {
    region.on = on;
    q('.m-rg-on').checked = on;
    store('edmap-rg-on', on ? '1' : '0');
    if (on && !region.plan && !region.busy) planRegion(false);
    dirty = true;
  }
  function flyRegion() {
    const P = region.plan;
    if (!P) { planRegion(false).then(() => { if (region.plan) flyRegion(); }); return; }
    if (cam === 'me') setCam('free', true);
    flyTo(rgVec(P.center), Math.max(120, P.radius * 2.6));
  }
  function regionWhat(s) {
    const P = region.plan;
    let w = RG_WORDS[s.k] || s.k;
    if (s.k === 'open') w += s.now ? `, in reach (a colony within ${P.claim} ly)` : ', out of reach';
    if (s.rank) w += `. Pick ${s.rank}`;
    if (s.ctl && s.k !== 'open') w += `. ${s.ctl}`;
    return w;
  }
  function selectRegion(k) {
    const s = region.plan && region.plan.systems[k];
    if (!s) return;
    select({ kind: 'region', name: s.n, rs: s }, rgVec(s), Math.min(SYSTEM_DIST, 70));
  }
  async function renderRegionPanel(sel, gen) {
    const body = q('.m-body'), acts = q('.m-actions'), s = sel.rs, P = region.plan;
    const kv = (a, b) => { if (b !== null && b !== undefined && b !== '') body.append(row(a, b)); };
    kv('Status', regionWhat(s));
    const dc = Math.hypot(s.x - P.center.x, s.y - P.center.y, s.z - P.center.z);
    kv('Distance', `${dc.toFixed(2)} ly from ${P.center.n}` + (herePos ? `, ${Math.hypot(s.x - herePos[0], s.y - herePos[1], s.z - herePos[2]).toFixed(2)} ly from you` : ''));
    if (s.pop) kv('Population', fmt(s.pop));
    if (s.ctl) kv('Controlling faction', s.ctl);
    acts.append(button('Plot route', () => plot(s.n), true));
    acts.append(button('System view', () => openSystem(s.n)));
    acts.append(button('Copy name', async () => { try { await navigator.clipboard.writeText(s.n); note(`${s.n} copied.`); } catch (e) { note(s.n); } }));
    const i = nameIdx.get(s.n.toLowerCase());
    if (i !== undefined) acts.append(button('Factions and Powerplay', () => selectSystem(i)));
    const pk = s.rank ? P.picks[s.rank - 1] : null;
    if (pk) {
      const h = document.createElement('div'); h.className = 'm-rechead'; h.textContent = `Pick ${s.rank} of ${P.picks.length}, score ${pk.score}`;
      const ul = document.createElement('ul'); ul.className = 'm-rg-why';
      for (const w of pk.why) { const li = document.createElement('li'); li.textContent = w; ul.append(li); }
      if (pk.unlocks.length) { const li = document.createElement('li'); li.textContent = 'Brings into reach: ' + pk.unlocks.join(', ') + '.'; ul.append(li); }
      body.append(h, ul);
    }
    let d;
    try { d = await api(`/api/map/region/system?name=${encodeURIComponent(s.n)}`); } catch (e) { note(e.message); return; }
    if (st.sel !== sel || gen !== panelGen || !d || !d.ok) return;
    const inf = d.info || {};
    kv('Allegiance', inf.allegiance); kv('Government', inf.government);
    kv('Economy', [inf.economy, inf.economy2].filter(Boolean).join(', '));
    kv('Security', inf.security); kv('Power', [inf.power, inf.power_state].filter(Boolean).join(', '));
    if (d.permit) kv('Permit', 'needed');
    kv('Region', inf.region);
    const main = d.bodies.find((b) => b.main);
    kv('Arrival star', main ? main.sub : null);
    const hb = document.createElement('div'); hb.className = 'm-rechead';
    hb.textContent = d.bodies.length ? `Bodies (${d.bodies.length + d.more_bodies}), nearest the arrival star first` : 'Bodies: none scanned yet';
    body.append(hb);
    if (d.bodies.length) {
      const ul = document.createElement('ul'); ul.className = 'm-rg-bodies';
      for (const b of d.bodies) {
        const li = document.createElement('li');
        const n = document.createElement('span'); n.textContent = (b.sub || b.type) + (b.terra ? ', terraformable' : '');
        const ls = document.createElement('span'); ls.className = 'ls';
        ls.textContent = b.ls === null || b.ls === undefined ? '' : `${fmt(Math.round(b.ls))} ls`;
        if (b.ls !== null && b.ls > P.ls) li.className = 'far';
        li.append(n, ls); ul.append(li);
      }
      body.append(ul);
      if (d.more_bodies) body.append(row('More', `${d.more_bodies} more bodies`));
    }
    const cr = document.createElement('p'); cr.className = 'm-rg-credit'; cr.textContent = d.credit + (d.updated ? ` Spansh updated ${d.updated.slice(0, 10)}.` : '');
    body.append(cr);
  }
  // Hover: the nearest region system within a few pixels of the pointer, before ordinary stars.
  function regionPick(at = pointer, reach = 12) {
    if (!region.on || !region.plan || !at) return -1;
    const L = region.plan.systems, m = new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const e = m.elements, w = canvas.clientWidth, h = canvas.clientHeight, fy = 1 - st.flat;
    let best = -1, bd = reach * reach;
    for (let k = 0; k < L.length; k++) {
      const x = L[k].x, y = L[k].y * fy, z = -L[k].z;
      const cw = e[3] * x + e[7] * y + e[11] * z + e[15];
      if (cw <= 0) continue;
      const sx = ((e[0] * x + e[4] * y + e[8] * z + e[12]) / cw + 1) / 2 * w - at[0];
      const sy = (1 - (e[1] * x + e[5] * y + e[9] * z + e[13]) / cw) / 2 * h - at[1];
      const d = sx * sx + sy * sy;
      if (d < bd) { bd = d; best = k; }
    }
    return best;
  }
  // The options bar: each button opens its panel under the bar, one at a time.
  function openPanel(name) {
    q('.m-menu').hidden = !name;
    q('.m-menu').dataset.p = name;
    qa('.m-sec').forEach((x) => { x.hidden = x.dataset.p !== name; });
    qa('.m-tb').forEach((b) => { const on = b.dataset.p === name; b.classList.toggle('on', on); b.setAttribute('aria-expanded', String(on)); });
    if (name) { setSheet(''); q('.m-menu').scrollTop = 0; }
    if (name === 'bms') loadBookmarks(true);
  }

  function row(label, value) {
    const d = document.createElement('div'); d.className = 'kv';
    const k = document.createElement('span'); k.className = 'k'; k.textContent = label;
    const v = document.createElement('span'); v.className = 'v'; v.textContent = value;
    d.append(k, v);
    return d;
  }

  function button(text, fn, primary) {
    const b = document.createElement('button');
    b.type = 'button'; b.textContent = text; if (primary) b.className = 'primary';
    b.addEventListener('click', fn);
    return b;
  }

  const note = (t) => { if (sysv) sysv.say(t || ''); q('.m-note').textContent = t || ''; };

  // The system view covers the map until it is closed; the map stops drawing meanwhile.
  function openSystem(name, station) {
    if (sysv) sysv.close();
    openPanel('');
    sysv = openSystemView(root, { name, pick: typeof station === 'string' ? station : '', api, plot, star: addFavourite,
      action: embedded ? (action, detail) => root.dispatchEvent(new CustomEvent('edmap:action', { bubbles: true, detail: { action, system: name, ...detail } })) : null,
      close: () => { sysv = null; dirty = true; } });
    return sysv;
  }
  // A favourite system in the Trips page, to plot again with one press.
  async function addFavourite(name) {
    try { note((await api('/api/routes', { action: 'fav', system: name })).text); } catch (e) { note(e.message); }
  }

  // A panel can be redrawn while an earlier draw still waits on the server (the COVAS
  // status changing, say); only the newest draw may fill it, or its buttons show twice.
  let panelGen = 0, openAt = '';           // openAt: the station a search was for, to show in the panel
  async function renderPanel(sel) {
    const gen = ++panelGen;
    await renderPanelBody(sel, gen);
    if (st.sel === sel && gen === panelGen && sel.kind !== 'region') shareActions(sel);
  }

  async function renderPanelBody(sel, gen) {
    const title = q('.m-title'), body = q('.m-body'), acts = q('.m-actions');
    title.textContent = sel.name; body.textContent = ''; acts.textContent = ''; note('');
    if (sel.kind === 'region') { await renderRegionPanel(sel, gen); return; }
    const S = snap.sys;
    if (sel.kind === 'faction') {
      body.append(row('Controls', `${fmt(sel.count)} systems in the map data`));
      acts.append(focusButton(sel.name));
      if (st.color === 'faction') {
        const fi = snap.factions.name.findIndex((n) => n.toLowerCase() === sel.name.toLowerCase());
        const r = row('Color', ''); r.querySelector('.v').append(colorControl(sel.name, fi >= 0 ? snap.factions.color[fi] : null)); body.append(r);
      }
      try {
        const d = await api(`/api/map/faction?name=${encodeURIComponent(sel.name)}`);
        if (st.sel !== sel || gen !== panelGen) return;
        body.append(row('Present in', `${fmt(d.n.length)} systems`));
      } catch (e) { note(e.message); }
      return;
    }
    if (sel.kind === 'power') {
      body.append(row('Controls', `${fmt(sel.count)} systems in the map data`));
      body.append(row('Shown', 'only systems inside its territory. Back steps out.'));
      try {
        const d = await api(`/api/map/power?name=${encodeURIComponent(sel.name)}`);
        if (st.sel !== sel || gen !== panelGen || !d || d.error) return;
        body.append(row('Population', fmt(d.population)));
        for (const [state, n] of Object.entries(d.states || {})) body.append(row(state, `${fmt(n)} systems`));
        body.append(row('This cycle', d.cycle_systems
          ? `reinforcement ${fmt(d.reinforcement)}, undermining ${fmt(d.undermining)} (live feed, ${fmt(d.cycle_systems)} systems)`
          : 'not reported yet: the dumps don\'t carry it, the live feed fills it in'));
      } catch (e) { note(e.message); }
      return;
    }
    if (sel.kind === 'galaxy') {
      const c = counts();
      let pop = 0, shownN = 0;
      for (let i = 0; i < N; i++) if (vis[i]) { pop += S.pop[i]; shownN += 1; }
      body.append(row('Systems', `${fmt(N)} in the map data, ${fmt(shownN)} shown`));
      body.append(row('Population', fmt(pop)));
      body.append(row('No power', `${fmt(c.none)} systems`));
      if (c.unknown) body.append(row('Powerplay not known', `${fmt(c.unknown)} systems`));
      const order = [...Array(12).keys()].sort((a, b) => c.per[b] - c.per[a]);
      const ol = document.createElement('ol'); ol.className = 'm-list';
      for (const k of order) {
        const li = document.createElement('li');
        const b = document.createElement('button'); b.type = 'button'; b.className = 'm-link';
        b.append(swatch(powRGB[k]), ` ${snap.powers.name[k]}`);
        b.addEventListener('click', () => selectPower(k));
        const ct = document.createElement('span'); ct.className = 'ct'; ct.textContent = `${fmt(c.per[k])} systems`;
        li.append(b, ct); ol.append(li);
      }
      body.append(ol);
      return;
    }
    if (sel.kind === 'sector') {
      const x0 = sel.ix * 100, z0 = sel.iz * 100, idx = [], per = new Map();
      let pop = 0, conf = 0;
      for (let i = 0; i < N; i++) {
        if (S.x[i] < x0 || S.x[i] >= x0 + 100 || S.z[i] < z0 || S.z[i] >= z0 + 100 || !shown(i)) continue;
        idx.push(i); pop += S.pop[i];
        if (S.fl[i] & 1) conf += 1;
        if (S.pp[i] >= 0) per.set(S.pp[i], (per.get(S.pp[i]) || 0) + 1);
      }
      body.append(row('Systems', `${fmt(idx.length)}${st.dist > 0 ? ` within ${st.dist} ly of the centre of view` : ''}`));
      body.append(row('Population', fmt(pop)));
      body.append(row('Wars and elections', fmt(conf)));
      const inRecs = st.ov.recs ? idx.filter((i) => recIdx.has(i)).map((i) => recIdx.get(i)) : [];
      if (inRecs.length) body.append(recSection(inRecs.sort((a, b) => b.score - a.score).slice(0, 6)));
      for (const [k, n] of [...per].sort((a, b) => b[1] - a[1])) body.append(row(snap.powers.name[k], `${fmt(n)} systems`));
      idx.sort((a, b) => S.pop[b] - S.pop[a]);
      if (idx.length) {
        const ol = document.createElement('ol'); ol.className = 'm-list';
        for (const i of idx.slice(0, 8)) {
          const li = document.createElement('li');
          const b = document.createElement('button'); b.type = 'button'; b.className = 'm-link'; b.textContent = S.n[i];
          b.addEventListener('click', () => selectSystem(i));
          const ct = document.createElement('span'); ct.className = 'ct'; ct.textContent = fmt(S.pop[i]);
          li.append(b, ct); ol.append(li);
        }
        body.append(row('Biggest', ''), ol);
      }
      return;
    }
    let d;
    try { d = await api(`/api/map/system?name=${encodeURIComponent(sel.name)}`); } catch (e) { note(e.message); return; }
    if (st.sel !== sel || gen !== panelGen) return;
    if (!d || d.error) { note('No details for this system.'); return; }
    const pp = d.powerplay || {};
    const rec = st.ov.recs && recIdx.get(sel.i);
    if (rec) body.append(recSection([rec]));
    body.append(row('Controlled by', d.controller || 'nobody yet'));
    body.append(row('Population', fmt(d.population)));
    body.append(row('Powerplay', !pp.known ? 'not known yet' : (pp.power ? `${pp.power}${pp.state ? `, ${pp.state}` : ''}` : `no power${pp.state ? `, ${pp.state}` : ''}`)));
    if (pp.known) body.append(row('Powerplay data', `${pp.source}, ${pp.age}`));
    if (pp.control_progress !== undefined && pp.control_progress !== null) body.append(row('Control progress', `${Math.round(pp.control_progress * 100)}%`));
    if (pp.reinforcement || pp.undermining) body.append(row('This cycle', `reinforcement ${fmt(pp.reinforcement)}, undermining ${fmt(pp.undermining)}`));
    body.append(row('Faction data', `${d.source}, ${d.age}`));
    body.append(row('Position', `${d.x.toFixed(1)}, ${d.y.toFixed(1)}, ${d.z.toFixed(1)} ly from Sol`));
    const ol = document.createElement('ol'); ol.className = 'm-facs';
    for (const f of d.factions || []) {
      const li = document.createElement('li');
      const top = document.createElement('div'); top.className = 'n';
      const nm = document.createElement('span'); nm.textContent = f.name;
      if (d.controller && f.name.toLowerCase() === d.controller.toLowerCase()) {
        const c = document.createElement('span'); c.className = 'c'; c.textContent = 'CONTROLS'; nm.append(c);
      }
      const pc = document.createElement('span'); pc.textContent = `${Number(f.influence || 0).toFixed(1)}%`;
      top.append(nm, pc);
      const tools = document.createElement('div'); tools.className = 'tools';
      const fb = focusButton(f.name); fb.className = 'm-link'; tools.append(fb);
      if (st.color === 'faction') tools.append(colorControl(f.name, f.color));
      const bar = document.createElement('div'); bar.className = 'bar';
      const fill = document.createElement('i');
      fill.style.width = `${Math.max(Number(f.influence || 0), 0.5)}%`;
      fill.style.background = f.color;
      bar.append(fill);
      li.append(top, bar, tools);
      if (f.states && f.states.length) { const s = document.createElement('div'); s.className = 'st'; s.textContent = f.states.join(', '); li.append(s); }
      ol.append(li);
    }
    body.append(section(`Factions (${(d.factions || []).length})`, [ol], true));
    for (const c of d.conflicts || []) {
      if (!c || !c.a) continue;
      body.append(row(String(c.type || 'Conflict'), `${c.a} ${c.a_days ?? 0} against ${c.b} ${c.b_days ?? 0} days won`));
    }
    // Always "Plot route": the app plots in the game itself; with no game window it copies the name for the
    // galaxy map search instead, and the note under the panel says so.
    const pb = button(safeCfg.on ? 'Safe route' : 'Plot route',
      () => (safeCfg.on ? safeRoute(d.name) : plot(d.name)), true);
    acts.append(pb);
    if (safeCfg.on) acts.append(button('Plot direct', () => plot(d.name)));
    acts.append(button('System view', () => openSystem(d.name)));
    acts.append(button('Add to favourites', () => addFavourite(d.name)));
    acts.append(button(d.is_target ? 'Already a target' : 'Add to targets', () => addTarget(d.name)));
    if (embedded) {
      acts.append(button('Brief', () => root.dispatchEvent(new CustomEvent('edmap:action', { bubbles: true, detail: { action: 'brief', system: d.name } }))));
      acts.append(button('Simulate', () => root.dispatchEvent(new CustomEvent('edmap:action', { bubbles: true, detail: { action: 'simulate', system: d.name } }))));
    }
    renderKnown(sel, gen, body, d.name);
  }

  // A part of the panel that folds: what it holds is in its title, so nothing is hidden by surprise.
  function section(title, nodes, open) {
    const s = document.createElement('details'); s.className = 'm-more'; s.open = !!open;
    const t = document.createElement('summary'); t.textContent = title;
    s.append(t, ...nodes);
    return s;
  }
  const say = (t, cls) => { const p = document.createElement('p'); p.className = cls || 'm-hint'; p.textContent = t; return p; };
  const count = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many || `${one}s`}`;
  // Everything else known about the system: Spansh, EDSM and the player's own journals (/api/sysinfo).
  async function renderKnown(sel, gen, body, name) {
    const wait = say('Reading Spansh, EDSM and your journals.');
    body.append(wait);
    const want = openAt; openAt = '';
    await new Promise((r) => setTimeout(r, 350));       // hopping from system to system asks nothing about the ones passed
    if (st.sel !== sel || gen !== panelGen) return;
    let d;
    try { d = await api(`/api/sysinfo?name=${encodeURIComponent(name)}`); } catch (e) { wait.textContent = e.message; return; }
    if (st.sel !== sel || gen !== panelGen) return;
    wait.remove();
    if (d.error) { body.append(say(d.error)); return; }
    const facts = [], add = (k, v) => { if (v) facts.push(row(k, String(v))); };
    add('Allegiance', d.allegiance); add('Government', d.government); add('Security', d.security);
    add('Economy', [d.economy, d.economy2].filter((x) => x && x !== 'None').join(', '));
    add('State', d.state); add('Reserves', d.reserve); add('Permit', d.permit);
    if (d.traffic) add('Ships seen', `${count(d.traffic.day, 'ship')} today, ${fmt(d.traffic.week)} this week, ${fmt(d.traffic.total)} in all (EDSM)`);
    if (d.deaths) add('Ships lost', `${fmt(d.deaths.day)} today, ${fmt(d.deaths.week)} this week, ${fmt(d.deaths.total)} in all (EDSM)`);
    if (d.discovered) add('First on EDSM', `${d.discovered.by}, ${d.discovered.on}`);
    if (d.map_value) add('Worth to map', `${fmt(d.map_value)} cr, ${fmt(d.scan_value)} cr by scanner alone`);

    const stars = d.bodies.filter((b) => b.kind === 'star'), worlds = d.bodies.filter((b) => b.kind === 'planet'), kinds = new Map();
    for (const b of worlds) kinds.set(b.sub || 'Unknown', (kinds.get(b.sub || 'Unknown') || 0) + 1);
    const bodies = [], put = (k, v) => { if (v) bodies.push(row(k, String(v))); };
    put('Stars', stars.map((b) => b.spectral || b.sub).join(', '));
    for (const [k, n] of [...kinds].sort((a, b) => b[1] - a[1])) put(k, fmt(n));
    put('Landable', fmt(worlds.filter((b) => b.landable).length));
    put('Can be terraformed', fmt(worlds.filter((b) => /terraform/i.test(b.terraforming || '') && !/not terraform/i.test(b.terraforming)).length));
    put('With rings', worlds.filter((b) => b.rings).map((b) => `${b.name.replace(`${d.name} `, '')} (${[...new Set(b.rings.map((r) => r.type))].filter(Boolean).join(', ')})`).join(', '));
    const life = worlds.filter((b) => b.signals && Object.keys(b.signals).some((k) => /biological/i.test(k)));
    put('Signs of life', life.map((b) => b.name.replace(`${d.name} `, '')).join(', '));
    for (const b of d.valuable || []) put(b.name.replace(`${d.name} `, ''), `worth ${fmt(b.value)} cr`);
    const all = button('Open the system view', () => openSystem(name)); all.className = 'm-link'; bodies.push(all);
    const known = stars.length + worlds.length, most = Math.max(d.body_count || 0, known);

    const list = document.createElement('ul'); list.className = 'm-places';
    const order = [...d.stations].sort((a, b) => !!a.surface - !!b.surface || (a.ls ?? 1e9) - (b.ls ?? 1e9) || a.name.localeCompare(b.name));
    for (const s of order) {
      const li = document.createElement('li'), top = document.createElement('div'), where = d.bodies.find((b) => b.id === s.body);
      const n = button(s.name, () => openSystem(name, s.name)); n.className = 'm-link nm'; top.append(n);
      if (s.market && s.market_id && embedded) { const b = button('Market', () => root.dispatchEvent(new CustomEvent('edmap:action', { bubbles: true, detail: { action: 'market', system: name, market_id: s.market_id, station: s.name } }))); b.className = 'm-link'; top.append(b); }
      li.append(top, say([s.type, s.pad && `${s.pad.toLowerCase()} pads`, s.ls !== undefined && `${fmt(Math.round(s.ls))} ls`, where && s.surface && `on ${where.name.replace(`${d.name} `, '')}`].filter(Boolean).join(', '), 'meta'),
        say([s.economy, s.faction].filter(Boolean).join(', '), 'meta'));
      if (s.services && s.services.length) li.append(say(s.services.join(', '), 'meta sv'));
      if (s.name === want) li.className = 'on';
      list.append(li);
    }
    const y = d.yours || {}, mine = [];
    if (y.trips) mine.push(row('Trips here', `${fmt(y.trips)}, last on ${new Date(y.last * 1000).toLocaleDateString()}`));
    for (const t of y.missions || []) mine.push(row('Mission', t));
    for (const t of y.sites || []) mine.push(row('Building', t));
    for (const t of y.trouble || []) mine.push(row(t.t, t.what.replace(/([a-z])([A-Z])/g, '$1 $2') + (t.n > 1 ? `, ${t.n} times` : '')));

    const links = document.createElement('p'); links.className = 'm-out';
    links.append('More on ');
    d.links.forEach(([n, u], k) => { const x = document.createElement('a'); x.href = u; x.target = '_blank'; x.rel = 'noopener noreferrer'; x.textContent = n; links.append(k ? (k === d.links.length - 1 ? ' and ' : ', ') : '', x); });
    links.append('.');
    const first = body.querySelector('.m-more');
    for (const f of facts) body.insertBefore(f, first);
    body.append(section(`Stations and settlements (${d.stations.length})`, d.stations.length ? [list] : [say('None known.')], d.stations.length < 7 || !!want),
      section(most > known ? `Bodies (${known} of ${most} known)` : `Bodies (${known})`, bodies, false));
    if (mine.length) body.append(section('From your journals', mine, true));
    if (d.note) body.append(say(d.note));
    body.append(links, say(`From ${d.sources.join(', ')}.`));
    const hit = want && list.querySelector('.on');
    if (hit) hit.scrollIntoView({ block: 'center' });
  }

  async function plot(name) {
    if (!SAFE.test(name)) { note('Refused: not a plain system name.'); return; }
    try {
      note(`Plotting ${name} in the galaxy map...`);
      const d = await api('/api/map/plot', { system: name });
      if (d.mode === 'game') { note(d.text); if (d.ok) loadRoute(); return; }
      const why = d.note ? d.note + ' ' : '';
      try { await navigator.clipboard.writeText(d.system); note(`${why}${d.waiting ? 'It is also copied, if you would rather paste it yourself.' : d.system + ' was copied: paste it into the galaxy map search.'}`); }
      catch (e) { note(`${why}Type ${d.system} into the galaxy map search.`); }
    } catch (e) { note(e.message); }
  }

  // ---------------------------------------------------------- safe routes ---
  function saveSafe() { store('edmap-safe', JSON.stringify(safeCfg)); }
  const SAFE_WARN = 'Safe routes try to avoid enemy factions and powers. They can take more jumps, and safety is not '
    + 'guaranteed: it is space after all. Sometimes there is no way round.';
  async function loadSafeInfo() {
    try {
      const r = await api(`/api/map/saferoute?powers=${safeCfg.powers}&factions=${safeCfg.factions ? 1 : 0}`);
      renderStanding(r.standing);
      q('.m-safe-ship').textContent = r.jump_ship ? `ship ${r.jump_ship} ly` : 'ship not known';
      const a = r.avoid || {};
      const parts = [];
      if (a.powers && a.powers.length) parts.push(a.powers.length > 3 ? `${a.powers.length} powers (all but ${a.our_power})` : a.powers.join(', '));
      if (safeCfg.factions && a.factions && a.factions.length) parts.push(a.factions.join(', '));
      q('.m-safe-avoid').textContent = (parts.length ? `Avoiding: ${parts.join('; ')}.` : 'Nothing to avoid is set yet.')
        + (a.notes && a.notes.length ? ` ${a.notes.join(' ')}.` : '');
    } catch (e) { q('.m-safe-avoid').textContent = e.message; }
  }
  // Your standing, as the threat scores see it: built from text nodes only (names come from the journal).
  function renderStanding(s) {
    const box = q('.m-safe-stand');
    box.replaceChildren();
    if (!s) return;
    const head = (t) => { const h = document.createElement('p'); h.className = 'm-safe-sh'; h.textContent = t; box.append(h); };
    const line = (t, cls) => { const p = document.createElement('p'); p.textContent = t; if (cls) p.className = cls; box.append(p); };
    head('Your standing');
    if (s.pledged) {
      line(`Pledged to ${s.pledged}` + (s.rank ? `, rank ${s.rank}` : '') + (Number.isFinite(s.merits) ? `, ${s.merits.toLocaleString()} merits` : '')
        + (s.pledge_from === 'campaign' ? ' (from the campaign; no pledge in your journal)' : '') + '.');
      const rivals = (s.powers || []).filter((p) => p.relation === 'rival');
      const av = rivals.filter((p) => p.avoided).map((p) => p.power);
      line(`${rivals.length} rival powers can hunt you in their territory` + (av.length ? `; avoiding ${av.length > 3 ? av.length + ' of them' : av.join(', ')}.` : '; none avoided.'));
    } else {
      line('Not pledged to a power: power agents mostly leave you alone, so power territory counts for little.');
    }
    const sp = Object.entries(s.superpower || {});
    if (sp.length) line('Superpowers: ' + sp.map(([k, v]) => `${k} ${v}`).join(', ') + '.');
    if ((s.hostile_factions || []).length) {
      line('Factions against you: ' + s.hostile_factions.slice(0, 6).map((f) => `${f.name} (${f.level}, ${f.rep})`).join(', ')
        + (s.hostile_factions.length > 6 ? `, and ${s.hostile_factions.length - 6} more.` : '.'), 'bad');
    }
    if ((s.wanted || []).length) {
      line('Unpaid: ' + s.wanted.slice(0, 6).map((w) => `${w.name} (${w.bounty ? w.bounty.toLocaleString() + ' Cr bounty' : w.fine.toLocaleString() + ' Cr fine'})`).join(', ') + '.', 'bad');
    }
    if ((s.incidents || []).length) {
      line('Trouble in the last 30 days: ' + s.incidents.slice(0, 5).map((i) => {
        const bits = ['interdicted', 'attacked', 'died'].filter((k) => i[k]).map((k) => `${i[k]} ${k}`);
        return `${i.system} (${bits.join(', ')})`;
      }).join(', ') + '.');
    }
    if (!s.journals) line('No journals found, so only the campaign settings count.');
  }
  function setSafeOn(on) {
    safeCfg.on = on; saveSafe();
    q('.m-safe-on').checked = on;
    q('.m-safe-warn').hidden = !on;
    if (on) { note(SAFE_WARN); loadSafeInfo(); }
    if (st.sel && st.sel.kind === 'system') renderPanel(st.sel);
  }
  async function safeRoute(name) {
    if (!SAFE.test(name)) { note('Refused: not a plain system name.'); return; }
    note(`Looking for a safe route to ${name}.`);
    let r;
    try {
      r = await api('/api/map/saferoute', { system: name, powers: safeCfg.powers, factions: safeCfg.factions, jump: safeCfg.jump || 0 });
    } catch (e) { note(e.message); return; }
    if (!r.ok) { note(r.error || 'No route.'); return; }
    safe = r;
    renderSafe();
    note(`${r.summary} ${SAFE_WARN}`);
    if (r.hops && r.hops.length) showSafe();
  }
  function safePoints() {
    const pts = [];
    if (herePos) pts.push({ name: hereName || 'You', x: herePos[0], y: herePos[1], z: herePos[2], enemy: false, start: true });
    return pts.concat(safe ? safe.hops : []);
  }
  // Which leg comes next: the first leg end past the hop you are in now.
  function nextLeg() {
    if (!safe || !safe.legs || !safe.legs.length) return null;
    const at = safe.hops.findIndex((h) => h.name.toLowerCase() === hereName.toLowerCase());
    if (at === safe.hops.length - 1) return null;
    const idx = (n) => safe.hops.findIndex((h) => h.name === n.name);
    return safe.legs.find((l) => idx(l) > at) || null;
  }
  function renderSafe() {
    const box = q('.m-safe-route');
    box.hidden = !safe;
    if (!safe) { safeLine.visible = safeDots.visible = false; dirty = true; return; }
    const pts = safePoints(), n = pts.length;
    const pos = new Float32Array(n * 3), bad = new Float32Array(n);
    pts.forEach((p, k) => { pos[k * 3] = p.x; pos[k * 3 + 1] = p.y; pos[k * 3 + 2] = -p.z; bad[k] = Math.min(1, (p.threat || 0) / 50); });
    safeGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    safeGeo.setAttribute('aDone', new THREE.BufferAttribute(bad, 1));
    safeGeo.setDrawRange(0, n);
    safeGeo.computeBoundingSphere();
    safeLine.visible = safeDots.visible = n > 1;
    const word = { safe: 'safe', exposed: 'least exposed', direct: 'ordinary', here: 'here' }[safe.mode] || safe.mode;
    q('.m-safe-text').textContent = `${safe.jumps} ${safe.jumps === 1 ? 'jump' : 'jumps'} to ${safe.system}, ${word}`;
    q('.m-safe-sum').textContent = `${safe.summary} Jump range ${safe.jump_ly} ly (${{ ship: 'from your ship', set: 'set here', default: 'default, ship not known' }[safe.jump_from] || ''}).`;
    // Every jump with its threat and why; the ends of the legs you plot are marked.
    const ol = q('.m-safe-legs');
    ol.replaceChildren();
    const nx = nextLeg();
    const ends = new Set((safe.legs || []).map((l) => l.name));
    const at = safe.hops.findIndex((h) => h.name.toLowerCase() === hereName.toLowerCase());
    safe.hops.forEach((h, k) => {
      const li = document.createElement('li');
      li.className = `lv-${h.level || 'low'}` + (k <= at ? ' done' : '') + (ends.has(h.name) ? ' end' : '') + (nx && h.name === nx.name ? ' next' : '');
      const nm = document.createElement('span');
      nm.className = 'm-safe-hop';
      nm.textContent = h.name;
      const lv = document.createElement('span');
      lv.className = 'm-safe-lv';
      lv.textContent = `${h.level || 'low'} ${h.threat || 0}` + (ends.has(h.name) ? ', leg end' : '');
      li.append(nm, lv);
      if (h.why && h.why.length) {
        const why = document.createElement('span');
        why.className = 'm-safe-why';
        why.textContent = h.why.join('; ');
        li.append(why);
      }
      li.addEventListener('click', () => { const i = nameIdx.get(h.name.toLowerCase()); if (i !== undefined) selectSystem(i); });
      ol.append(li);
    });
    const nb = q('.m-safe-next');
    nb.disabled = !nx;
    nb.textContent = 'Plot next leg';
    q('.m-safe-legname').textContent = nx ? nx.name : (safe.mode === 'here' ? '' : 'arrived');
    dirty = true;
  }
  function showSafe() {
    const pts = safePoints();
    if (pts.length < 1) return;
    const box = new THREE.Box3();
    for (const p of pts) box.expandByPoint(new THREE.Vector3(p.x, p.y * (1 - st.flat), -p.z));
    const sph = box.getBoundingSphere(new THREE.Sphere());
    if (cam === 'me') setCam('free', true);
    unlockControls();
    flyTo(sph.center, Math.max(SYSTEM_DIST, (sph.radius + 25) / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2))), finishView);
  }

  async function addTarget(name) {
    try {
      const o = await api('/api/overview');
      const list = (o.targets || []).slice();
      if (list.some((t) => String(t).toLowerCase() === name.toLowerCase())) { note(`${name} is already a target.`); return; }
      list.push(name);
      const r = await api('/api/targets', { targets: list });
      note(r.note || 'Added.');
      tset.add(name.toLowerCase());
      const i = nameIdx.get(name.toLowerCase());
      if (i !== undefined && stars) { targetIdx.push(i); stars.geometry.attributes.aTgt.array[i] = 1; stars.geometry.attributes.aTgt.needsUpdate = true; dirty = true; }
    } catch (e) { note(e.message); }
  }

  // ------------------------------------------------------ labels, drops ---
  const labelPool = [];
  const labelsEl = q('.m-labels');
  // Labels are reused and only touched when something about them changed; they move by
  // transform, which needs no layout.
  function label(i, n, cls, x, y, text, pick) {
    let el = labelPool[n];
    if (!el) { el = document.createElement('span'); labelsEl.appendChild(el); labelPool[n] = el; }
    const t = text || snap.sys.n[i];
    if (el._t !== t) { el.textContent = t; el._t = t; }
    if (el.className !== cls) el.className = cls;
    if (el.hidden) el.hidden = false;
    el._i = i; el._pick = cls === 'rg' ? pick : null;
    el.style.transform = `translate(${(x + 10).toFixed(1)}px, ${y.toFixed(1)}px) translateY(-50%)`;
    return el;
  }
  // Screen position of system i, written into out; false when behind the camera.
  const VP = new THREE.Matrix4();
  function screenInto(i, out, w, h) {
    const S = snap.sys, e = VP.elements;
    const x = S.x[i], y = S.y[i] * (1 - st.flat), z = -S.z[i];
    const cw = e[3] * x + e[7] * y + e[11] * z + e[15];
    if (cw <= 0) return false;
    out[0] = ((e[0] * x + e[4] * y + e[8] * z + e[12]) / cw + 1) / 2 * w;
    out[1] = (1 - (e[1] * x + e[5] * y + e[9] * z + e[13]) / cw) / 2 * h;
    return true;
  }
  function screenXYZ(x, y, z, out, w, h) {
    const e = VP.elements;
    y *= 1 - st.flat; z = -z;
    const cw = e[3] * x + e[7] * y + e[11] * z + e[15];
    if (cw <= 0) return false;
    out[0] = ((e[0] * x + e[4] * y + e[8] * z + e[12]) / cw + 1) / 2 * w;
    out[1] = (1 - (e[1] * x + e[5] * y + e[9] * z + e[13]) / cw) / 2 * h;
    return true;
  }
  function screenOf(i) {
    VP.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const p = [0, 0];
    return screenInto(i, p, canvas.clientWidth, canvas.clientHeight) ? p : null;
  }
  const MAX_TRIES = 400;           // ordinary names tried per frame, biggest population first
  const NEAR_MAX = 2000;           // candidates kept for those tries
  let nearCache = { key: '', list: [], at: 0 };
  const maxNames = () => Q().names;
  function updateLabels() {
    const S = snap.sys;
    const dist = camera.position.distanceTo(controls.target);
    const show = [];
    const recShown = [];
    // Campaign targets keep their own TARGET label; the other recommendations get one each.
    const tgtOn = st.ov.targets ? new Set(targetIdx) : null;
    if (st.ov.recs) for (const i of recIdx.keys()) { if (recShown.length >= REC_LABELS) break; if (inRange(i) && (!tgtOn || !tgtOn.has(i))) recShown.push(i); }
    if (st.ov.targets) for (const i of targetIdx) if (inRange(i)) show.push([i, 't']);
    if (st.sel && st.sel.kind === 'system') show.push([st.sel.i, 'sel']);
    if (st.ov.you && here >= 0) show.push([here, 'me', `YOU  ${S.n[here]}`]);
    if (st.ov.route && route.hops.length > 1) {
      const n = route.hops.length, end = route.hops[n - 1], next = route.at >= 0 && route.at < n - 2 ? route.hops[route.at + 1] : null;
      if (st.ov.you && here < 0 && route.at >= 0) { const p = route.hops[route.at]; show.push([-1, 'me', `YOU  ${p.name}`, p]); }
      if (next) show.push([-1, 'rt', `NEXT  ${next.name}`, next]);
      show.push([-1, 'rt', `ROUTE END  ${end.name}`, end]);
    }
    if (st.ov.team) for (const m of team) if (inRange(m.i)) show.push([m.i, 'tm', `${m.who}  ${S.n[m.i]}`]);
    if (st.hover >= 0) show.push([st.hover, 'hv']);
    // Recommendation names come after the fixed labels and step aside when they would overlap one.
    for (const i of recShown) show.push([i, 'rc', `${recIdx.get(i).verb}  ${S.n[i]}`]);
    if (st.sel && st.sel.kind === 'region') show.push([-1, 'sel', st.sel.name, st.sel.rs]);
    if (region.on && region.plan && region.hover >= 0) { const h = region.plan.systems[region.hover]; show.push([-1, 'hv', h.n, h]); }
    if (region.on && region.plan) {
      region.plan.picks.slice(0, REGION_LABELS).forEach((pk, k) => show.push([-1, 'rg', `${k + 1}  ${pk.name}`, pk]));
    }
    if (st.ov.systems && dist < 300) {
      // The grid scan reruns only when the view moved a real step (a quarter of the view's
      // size) and, mid-flight, at most five times a second. Close to Sol a seed can hold over
      // 100,000 systems in range, so only populated ones are sorted and the list stops at NEAR_MAX.
      const step = Math.max(4, dist * 0.25), now = performance.now();
      const key = `${Math.round(controls.target.x / step)}:${Math.round(controls.target.z / step)}:${Math.round(Math.log2(dist) * 4)}:${st.flat}:${visRev}:${st.dist}:${st.dist ? [st.c.x, st.c.y, st.c.z].map((v) => Math.round(v / Math.max(1, st.dist * 0.04))).join(':') : ''}`;
      if (key !== nearCache.key && (!flight || now - nearCache.at > 200 || !nearCache.key)) {
        const r = dist * 1.2 + step, r2 = r * r, tx = controls.target.x, tz = controls.target.z, list = [], empty = [];
        const x0 = Math.floor((tx - r) / CELL), x1 = Math.floor((tx + r) / CELL);
        const z0 = Math.floor((tz - r) / CELL), z1 = Math.floor((tz + r) / CELL);
        const gather = (m, out, cap) => {
          for (let cx = x0; cx <= x1; cx++) {
            for (let cz = z0; cz <= z1; cz++) {
              const c = m.get(cellKey(cx, cz));
              if (c) for (const i of c) {
                if (!shown(i)) continue;
                const dx = S.x[i] - tx, dz = -S.z[i] - tz;
                if (dx * dx + dz * dz < r2) { out.push(i); if (out.length >= cap) return; }
              }
            }
          }
        };
        if ((x1 - x0 + 1) * (z1 - z0 + 1) > 150) {
          // A wide view over the bubble: walk systems from the biggest population down and stop
          // once enough are in range, instead of gathering tens of thousands and sorting them.
          for (const i of popOrder) {
            if (!shown(i)) continue;
            const dx = S.x[i] - tx, dz = -S.z[i] - tz;
            if (dx * dx + dz * dz < r2 && list.push(i) >= NEAR_MAX) break;
          }
        } else {
          gather(cells, list, Infinity);
          list.sort((a, b) => S.pop[b] - S.pop[a]);
          if (list.length > NEAR_MAX) list.length = NEAR_MAX;
        }
        if (list.length < NEAR_MAX) { gather(emptyCells, empty, NEAR_MAX - list.length); list.push(...empty); }
        nearCache = { key, list, at: now };
        fps.nearMs = performance.now() - now; fps.nearN = list.length;
      }
    }
    // Systems in view get their name unless it would overlap one already placed, biggest
    // population first, up to the level's most names; special labels (targets, selection, hover) always show.
    let n = 0, plain = 0, tries = 0;
    const seen = new Set(), boxes = [], w = canvas.clientWidth, h = canvas.clientHeight, p = [0, 0];
    VP.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const most = maxNames();
    function place(i, cls, text, pt) {
      if (!text && seen.has(i)) return;
      if (!text) seen.add(i);
      if (!(pt ? screenXYZ(pt.x, pt.y, pt.z, p, w, h) : screenInto(i, p, w, h)) || p[0] < 0 || p[1] < 0 || p[0] > w || p[1] > h) return;
      if (!cls) tries++;
      // Ordinary names keep a margin around them and stop at the level's most, so the view stays readable.
      const b = [p[0] - 18, p[1] - 22, p[0] + 30 + (text || S.n[i]).length * 6.6, p[1] + 22];
      if ((!cls || cls === 'rc' || cls === 'rg' || (cls === 't' && SMALL.matches)) && boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return;
      if (!cls) plain++;
      boxes.push(b);
      label(i, n++, cls, p[0], p[1], text, pt);
    }
    if (SMALL.matches) show.sort((a, b) => (a[1] === 't') - (b[1] === 't'));   // little room: your own label first, targets where they fit
    for (const [i, cls, text, pt] of show) place(i, cls, text, pt);
    if (st.ov.systems && dist < 300) {
      for (const i of nearCache.list) {
        if (plain >= most || tries >= MAX_TRIES) break;
        place(i, '');
      }
    }
    for (let k = n; k < labelPool.length; k++) if (!labelPool[k].hidden) labelPool[k].hidden = true;
    const ids = new Set();
    if (st.ov.targets) targetIdx.forEach((i) => { if (inRange(i)) ids.add(i); });
    recShown.forEach((i) => ids.add(i));
    if (st.sel && st.sel.kind === 'system') ids.add(st.sel.i);
    if (st.hover >= 0) ids.add(st.hover);
    if (st.ov.you && here >= 0) ids.add(here);
    if (st.ov.team) team.forEach((m) => { if (inRange(m.i)) ids.add(m.i); });
    const arr = [], ring = Math.max(1.2, dist * 0.012);
    for (const i of ids) {
      const x = S.x[i], z = -S.z[i], y = S.y[i] * (1 - st.flat);
      arr.push(x, y, z, x, 0, z);
      for (let k = 0; k < 16; k++) {
        const a0 = (k / 16) * Math.PI * 2, a1 = ((k + 1) / 16) * Math.PI * 2;
        arr.push(x + Math.cos(a0) * ring, 0, z + Math.sin(a0) * ring, x + Math.cos(a1) * ring, 0, z + Math.sin(a1) * ring);
      }
    }
    dropGeo.setAttribute('position', new THREE.Float32BufferAttribute(arr, 3));
  }

  // -------------------------------------------------------------- picking ---
  let pointer = null, pickQueued = false;
  const tip = q('.m-tip');
  const SRC = ['seed dump', 'live feed', 'live feed, confirmed', 'squadron', 'your journal'];
  // The shown system nearest to a point on the screen, within reach pixels; -1 for none.
  function starAt(at, reach) {
    const S = snap.sys, m = new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const e = m.elements, w = canvas.clientWidth, h = canvas.clientHeight, fy = 1 - st.flat;
    let best = -1, bd = reach * reach;
    for (let i = 0; i < N; i++) {
      if (!shown(i)) continue;
      const x = S.x[i], y = S.y[i] * fy, z = -S.z[i];
      const cw = e[3] * x + e[7] * y + e[11] * z + e[15];
      if (cw <= 0) continue;
      const sx = ((e[0] * x + e[4] * y + e[8] * z + e[12]) / cw + 1) / 2 * w - at[0];
      const sy = (1 - (e[1] * x + e[5] * y + e[9] * z + e[13]) / cw) / 2 * h - at[1];
      const d = sx * sx + sy * sy;
      if (d < bd) { bd = d; best = i; }
    }
    return best;
  }
  // The name under a point of the window, with a little room around it and around its star, which
  // is drawn 10 px to its left: a system's, or a region plan pick's.
  function nameAt(x, y) {
    for (const el of labelPool) {
      if (el.hidden || !(el._i >= 0 || el._pick)) continue;
      const b = el.getBoundingClientRect();
      if (x >= b.left - 2 && x <= b.right + 4 && y >= b.top - 5 && y <= b.bottom + 5) return el;
      if (Math.hypot(x - b.left + 10, y - (b.top + b.bottom) / 2) <= 14) return el;
    }
    return null;
  }
  function pick() {
    pickQueued = false;
    if (pointer && !down) {
      const k = regionPick();
      if (k !== region.hover) { region.hover = k; dirty = true; }
      if (k >= 0) {
        if (st.hover !== -1) { st.hover = -1; dirty = true; }
        const s = region.plan.systems[k];
        tip.textContent = '';
        const d = document.createElement('span'); d.className = 'd'; d.textContent = regionWhat(s);
        tip.append(s.n, document.createElement('br'), d);
        tip.style.left = `${pointer[0] + 14}px`; tip.style.top = `${pointer[1] + 12}px`;
        tip.hidden = false;
        return;
      }
    }
    if (!pointer || !snap || !N || !st.ov.systems || down) { if (region.hover < 0) tip.hidden = true; return; }   // no picking while dragging
    const S = snap.sys, best = starAt(pointer, 10);
    if (best !== st.hover) { st.hover = best; dirty = true; }
    if (best < 0) { tip.hidden = true; return; }
    const owner = S.c[best] >= 0 ? snap.factions.name[S.c[best]] : 'no controlling faction';
    const pw = S.pp[best] >= 0 ? snap.powers.name[S.pp[best]] : (S.pp[best] === -1 ? 'no power' : 'Powerplay not known');
    tip.textContent = '';
    const d = document.createElement('span'); d.className = 'd';
    const age = ageDays[best] >= 999 ? 'age unknown' : `${ageDays[best] < 1 ? 'today' : `${Math.round(ageDays[best])} days old`}`;
    d.textContent = `${owner}, ${Math.round(S.inf[best] * 100)}%. ${pw}. ${SRC[S.src[best]] || 'unknown source'}, ${age}`;
    tip.append(S.n[best], document.createElement('br'), d);
    tip.style.left = `${pointer[0] + 14}px`; tip.style.top = `${pointer[1] + 12}px`;
    tip.hidden = false;
  }
  canvas.addEventListener('pointermove', (ev) => {
    pointer = [ev.offsetX, ev.offsetY];
    if (!pickQueued) { pickQueued = true; requestAnimationFrame(pick); }
  });
  canvas.addEventListener('pointerleave', () => { pointer = null; st.hover = -1; region.hover = -1; tip.hidden = true; dirty = true; });
  let down = null;
  let fingers = false;               // a second finger came down: a pinch or a turn, never a tap
  // A finger never hovers, covers more than a mouse and is less steady. What it means is what lies under it when it
  // lands: the slip before it lifts already moves the map a little, and names come and go with that.
  let tapped = null;
  function under(ev) {
    const at = [ev.offsetX, ev.offsetY], el = nameAt(ev.clientX, ev.clientY);
    if (el && el._i >= 0) return { sys: el._i, rk: -1, named: true };        // a name wins over a star that happens to lie under it
    const pk = el && region.plan ? region.plan.systems.findIndex((x) => x.n === el._pick.name) : -1;
    const rk = pk >= 0 ? pk : regionPick(at, 24);
    return { sys: rk < 0 && st.ov.systems ? starAt(at, 24) : -1, rk, named: false };
  }
  canvas.addEventListener('pointerdown', (ev) => {
    if (!ev.isPrimary) { fingers = true; return; }
    fingers = false; down = [ev.offsetX, ev.offsetY]; tapped = ev.pointerType === 'mouse' || !snap ? null : under(ev);
  });
  canvas.addEventListener('pointercancel', () => { down = null; });
  // The browser follows a tap with a click at the same spot. By then the system's panel is open there, so the
  // click pressed its Close button or a link in it. The tap was handled already; the search field still lets go.
  canvas.addEventListener('touchend', (ev) => {
    if (ev.cancelable) ev.preventDefault();
    if (document.activeElement && root.contains(document.activeElement)) document.activeElement.blur();
  }, { passive: false });
  // A click on a star selects the system; on a shell, its power (or our or the target
  // faction in Faction mode); on empty space twice, lets go. Zoomed out past FAR_PICK ly
  // a star is under every pixel, so there a click over a shell picks the shell. Clicks
  // that are not on a star wait a moment, so a double click (select the 100 ly sector
  // under the cursor) can win.
  let emptyClicks = 0, clickTimer = 0, lastTap = 0;
  canvas.addEventListener('pointerup', (ev) => {
    if (!ev.isPrimary) return;
    const touch = ev.pointerType !== 'mouse', at = [ev.offsetX, ev.offsetY], t = tapped;
    const click = down && !fingers && Math.hypot(at[0] - down[0], at[1] - down[1]) < (touch ? 12 : 4);
    down = null; tapped = null;
    if (!click || !snap || (touch && !t)) return;
    const rk = touch ? t.rk : region.hover, hit = touch ? t.sys : st.hover;
    if (rk >= 0 && region.plan && region.plan.systems[rk]) { emptyClicks = 0; selectRegion(rk); return; }
    if (touch && t.named) { emptyClicks = 0; selectSystem(hit); return; }
    const far = camera.position.distanceTo(controls.target) > FAR_PICK && !(st.sel && st.sel.kind === 'power');
    if (hit >= 0 && !far) { emptyClicks = 0; selectSystem(hit); return; }
    const px = at[0], py = at[1], star = hit;
    clearTimeout(clickTimer);
    if (touch && performance.now() - lastTap < 260) { lastTap = 0; sectorAt(px, py); return; }   // a double tap
    lastTap = performance.now();
    clickTimer = setTimeout(() => {
      const i = shellHit(px, py);
      if (i < 0 && star >= 0) { emptyClicks = 0; selectSystem(star); return; }
      if (i >= 0) {
        emptyClicks = 0;
        if (st.focus) selectSystem(i);
        else if (st.color === 'power') { if (!(st.sel && st.sel.kind === 'power' && st.sel.p === snap.sys.pp[i])) selectPower(snap.sys.pp[i]); }
        else selectFaction(snap.factions.name[snap.sys.c[i]]);
        return;
      }
      if (st.sel && ++emptyClicks >= 2) { emptyClicks = 0; back(); }
    }, 260);
  });
  canvas.addEventListener('dblclick', (ev) => {
    clearTimeout(clickTimer);
    if (!snap || (st.hover >= 0 && camera.position.distanceTo(controls.target) <= FAR_PICK)) return;
    sectorAt(ev.offsetX, ev.offsetY);
  });
  function sectorAt(x, y) {
    const h = planeHit(x, y);
    if (h) selectSector(Math.floor(h.x / 100), Math.floor(h.z / 100));
  }

  // ------------------------------------------------------------- controls ---
  qa('[data-view]').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
  function setColor(c) {
    st.color = c;
    store('edmap-color', c);
    qa('[data-color]').forEach((b) => b.classList.toggle('on', b.dataset.color === c));
    if (!snap) return;
    colorStars();
    buildSurfaces();
    renderLegend();
  }
  qa('[data-color]').forEach((b) => b.addEventListener('click', () => setColor(b.dataset.color)));
  qa('[data-color]').forEach((b) => b.classList.toggle('on', b.dataset.color === st.color));
  qa('[data-op]').forEach((b) => b.addEventListener('click', () => {
    st.op = b.dataset.op;
    qa('[data-op]').forEach((x) => x.classList.toggle('on', x === b));
    dirty = true;
  }));
  try {
    const kept = JSON.parse(recall('edmap-ov') || '{}') || {};
    for (const k of Object.keys(st.ov)) if (k !== 'systems' && typeof kept[k] === 'boolean') st.ov[k] = kept[k];
  } catch (e) { /* keep the defaults */ }
  qa('[data-ov]').forEach((c) => {
    c.checked = !!st.ov[c.dataset.ov];
    c.addEventListener('change', () => {
      st.ov[c.dataset.ov] = c.checked;
      const { systems, ...keep } = st.ov;   // Systems off is not kept: the map would open empty
      store('edmap-ov', JSON.stringify(keep));
      if (c.dataset.ov === 'systems') computeVis();
      if (c.dataset.ov === 'route') routeLine.visible = routeDots.visible = c.checked && route.hops.length > 1;
      dirty = true;
    });
  });
  qa('[data-pw]').forEach((b) => b.addEventListener('click', () => {
    st.hidden = b.dataset.pw === 'all' ? new Set() : new Set(PP_CODES);
    filterChanged();
  }));
  q('.m-dist').addEventListener('change', (ev) => setDist(Number(ev.target.value) || 0));
  // View distance: only what lies within this many light years of the centre of view shows, in every direction.
  // Picking one also brings the camera in until the sphere fills the view.
  function setDist(d, still) {
    st.dist = RANGES.includes(d) ? d : 0;
    q('.m-dist').value = String(st.dist);
    store('edmap-dist', String(st.dist));
    nearCache.key = '';
    if (snap) st.c.copy(rangeCentre());
    dirty = true;
    if (still || !snap) return;
    if (st.dist) {
      const half = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * Math.min(1, camera.aspect);
      const fit = Math.max(MIN_DIST, st.dist * 1.12 / Math.sin(Math.atan(half)));
      if (camera.position.distanceTo(controls.target) > fit) { unlockControls(); flyTo(controls.target.clone(), fit, finishView); }
    }
    if (st.sel && st.sel.kind === 'sector') renderPanel(st.sel);
  }
  // The centre of that sphere: the selected system, the ship while the camera is on it, else the point the camera
  // turns around. The flat view has no height of its own, so it keeps the last one.
  function rangeCentre() {
    if (st.sel && st.sel.kind === 'system') { const S = snap.sys, i = st.sel.i; return new THREE.Vector3(S.x[i], S.y[i], -S.z[i]); }
    if (st.sel && st.sel.kind === 'region') return new THREE.Vector3(st.sel.rs.x, st.sel.rs.y, -st.sel.rs.z);
    if (cam === 'me' && herePos) return new THREE.Vector3(herePos[0], herePos[1], -herePos[2]);
    const t = controls.target;
    return new THREE.Vector3(t.x, st.flat < 0.5 ? t.y / (1 - st.flat) : st.c.y, t.z);
  }
  q('.m-focus-clear').addEventListener('click', () => setFocus(null));
  q('.m-route-show').addEventListener('click', showRoute);
  qa('[data-cam]').forEach((b) => b.addEventListener('click', () => (b.dataset.cam === 'me' && cam === 'me' ? followMe(FLY_MS) : setCam(b.dataset.cam))));
  q('.m-safe-on').addEventListener('change', (ev) => setSafeOn(ev.target.checked));
  q('.m-safe-warn').textContent = SAFE_WARN;
  const safeSub = q('.m-safe-sub');
  safeSub.addEventListener('click', () => {
    const open = q('.m-safe-set').hidden;
    q('.m-safe-set').hidden = !open; safeSub.classList.toggle('open', open); safeSub.setAttribute('aria-expanded', String(open));
    if (open) loadSafeInfo();
  });
  q('.m-safe-pw').value = safeCfg.powers;
  q('.m-safe-fac').checked = safeCfg.factions;
  if (safeCfg.jump) q('.m-safe-jump').value = String(safeCfg.jump);
  q('.m-safe-pw').addEventListener('change', (ev) => { safeCfg.powers = ev.target.value; saveSafe(); loadSafeInfo(); });
  q('.m-safe-fac').addEventListener('change', (ev) => { safeCfg.factions = ev.target.checked; saveSafe(); loadSafeInfo(); });
  q('.m-safe-jump').addEventListener('change', (ev) => {
    const v = Number(ev.target.value);
    safeCfg.jump = ev.target.value === '' || !Number.isFinite(v) ? null : Math.min(120, Math.max(5, v));
    ev.target.value = safeCfg.jump ? String(safeCfg.jump) : '';
    saveSafe();
  });
  q('.m-safe-show').addEventListener('click', showSafe);
  q('.m-safe-clear').addEventListener('click', () => { safe = null; renderSafe(); });
  q('.m-safe-next').addEventListener('click', () => { const l = nextLeg(); if (l) plot(l.name); });
  q('.m-trip-show').addEventListener('click', showTrip);
  q('.m-safe-trip').addEventListener('click', async () => {
    if (!safe) return;
    try {
      const r = await api('/api/trip', { action: 'plan', kind: 'safe', params: { to: safe.system, powers: safeCfg.powers, factions: safeCfg.factions, range: safeCfg.jump || '' } });
      note(`${(r.job && r.job.note) || 'Trip made.'} Switch Follow on in the Trips page to plot each leg as you arrive.`);
      loadTrip();
    } catch (e) { note(e.message); }
  });
  if (safeCfg.on) setSafeOn(true);
  qa('.m-tb').forEach((b) => b.addEventListener('click', () => openPanel(b.classList.contains('on') ? '' : b.dataset.p)));
  restoreRegionParams();
  q('.m-rg-on').addEventListener('change', (e) => setRegionOn(e.target.checked));
  q('.m-rg-go').addEventListener('click', () => planRegion(false));
  q('.m-rg-refresh').addEventListener('click', () => planRegion(true));
  q('.m-rg-fly').addEventListener('click', flyRegion);
  // Only the region: turns the Systems layer off (and back on), so the plan's dots and rings stand alone.
  q('.m-rg-only').addEventListener('change', (e) => {
    const cb = q('[data-ov=systems]');
    if (cb && cb.checked === e.target.checked) { cb.checked = !e.target.checked; cb.dispatchEvent(new Event('change', { bubbles: true })); }
    if (e.target.checked && !region.on) setRegionOn(true);
  });
  q('.m-rg-radius').addEventListener('input', (e) => { q('.m-rg-rv').textContent = `${e.target.value} ly`; });
  for (const sel of ['.m-rg-radius', '.m-rg-claim', '.m-rg-ls']) q(sel).addEventListener('change', () => { if (region.plan) planRegion(false); else saveRegionParams(); });
  q('.m-rg-center').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); planRegion(false); } });
  if (region.on) planRegion(false);
  q('.m-hist-range').addEventListener('input', (ev) => setHistory(Number(ev.target.value) || 0));
  q('[data-act="galaxy"]').addEventListener('click', selectGalaxy);
  q('.m-back').addEventListener('click', back);
  q('.m-close').addEventListener('click', closePanel);
  // Small screens: the legend and the data line each open over the map from the bar at the bottom, one at a time.
  qa('[data-sheet]').forEach((b) => b.addEventListener('click', () => { const name = root.dataset.sheet === b.dataset.sheet ? '' : b.dataset.sheet; openPanel(''); setSheet(name); }));
  q('.m-menu').addEventListener('click', (ev) => { if (SMALL.matches && ev.target.closest('.m-route-show, .m-safe-show, .m-trip-show, .m-rg-fly, [data-act]')) openPanel(''); });
  // ------------------------------------------------------------- search ---
  // Systems come from the map data as you type; stations (their markets) and systems the map lacks come from the PC a
  // moment later. Best match first (the whole name, its start, the start of a word, anywhere), and among equals the
  // nearest to the ship. Empty, it shows the last ten things you went to.
  const findEl = q('.m-search'), foundEl = q('.m-found');
  let names = null, namesOf = null, found = [], at = -1, askNo = 0, askTimer = 0, remote = { markets: { s: '', rows: [] }, systems: { s: '', rows: [] } };
  const recents = () => { try { return (JSON.parse(recall('edmap-recent') || '[]') || []).filter((r) => r && typeof r.name === 'string' && typeof r.kind === 'string').slice(0, 10); } catch (e) { return []; } };
  function remember(r) {
    const e = { kind: r.kind, name: r.name, system: r.system || '' };
    store('edmap-recent', JSON.stringify([e, ...recents().filter((x) => x.kind !== e.kind || x.name !== e.name || x.system !== e.system)].slice(0, 10)));
  }
  const tier = (n, s) => (n === s ? 0 : n.startsWith(s) ? 1 : n.includes(` ${s}`) ? 2 : n.includes(s) ? 3 : 4);
  const from = () => herePos || [controls.target.x, controls.target.y / Math.max(1 - st.flat, 0.05), -controls.target.z];
  const lyOf = (i) => { const h = from(); return Math.hypot(snap.sys.x[i] - h[0], snap.sys.y[i] - h[1], snap.sys.z[i] - h[2]); };
  const lyTo = (p) => { const h = from(); return Array.isArray(p) && p.every(Number.isFinite) ? Math.hypot(p[0] - h[0], p[1] - h[1], p[2] - h[2]) : null; };
  function nearSystems(s, most) {
    if (namesOf !== snap) { namesOf = snap; names = snap.sys.n.map((n) => n.toLowerCase()); }
    const best = [];                       // [tier, ly, index], kept sorted and short
    for (let i = 0; i < N; i++) {
      const t = tier(names[i], s);
      if (t > 3 || (best.length === most && t > best[most - 1][0])) continue;
      const e = [t, lyOf(i), i];
      if (best.length === most && t === best[most - 1][0] && e[1] >= best[most - 1][1]) continue;
      let k = best.length; while (k && (best[k - 1][0] > t || (best[k - 1][0] === t && best[k - 1][1] > e[1]))) k--;
      best.splice(k, 0, e); if (best.length > most) best.pop();
    }
    return best.map(([t, ly, i]) => ({ kind: 'system', name: snap.sys.n[i], ly, t, what: snap.sys.pop[i] > 0 ? 'System' : 'Empty system' }));
  }
  function matches(s) {
    const out = nearSystems(s, 10), have = new Set(out.map((r) => r.name.toLowerCase()));
    for (const got of Object.values(remote)) {
      if (got.s && s.startsWith(got.s)) for (const r of got.rows) { const t = tier(r.name.toLowerCase(), s); if (t < 4 && !(r.kind === 'system' && have.has(r.name.toLowerCase()))) out.push({ ...r, t }); }
    }
    let n = 0;
    for (const f of snap.factions.name) { const t = tier(f.toLowerCase(), s); if (t < 3 && n++ < 3) out.push({ kind: 'faction', name: f, ly: null, t, what: 'Faction' }); }
    return out.sort((a, b) => a.t - b.t || (a.ly ?? 1e9) - (b.ly ?? 1e9)).slice(0, 14);
  }
  function showFound() {
    const s = findEl.value.trim().toLowerCase(), old = !s;
    if (!snap || document.activeElement !== findEl || /view=/.test(s)) { hideFound(); return; }
    found = old ? recents().map((r) => { const i = r.kind === 'system' ? nameIdx.get(r.name.toLowerCase()) : r.kind === 'market' ? nameIdx.get(r.system.toLowerCase()) : undefined;
      return { ...r, ly: i === undefined ? null : lyOf(i), what: r.kind === 'market' ? 'Market' : r.kind === 'faction' ? 'Faction' : 'System' }; }) : matches(s);
    at = old ? -1 : 0;
    foundEl.textContent = '';
    if (old && found.length) {
      const top = document.createElement('div'); top.className = 'm-foundh';
      const t = document.createElement('span'); t.textContent = 'Recent searches';
      const b = button('Clear', () => { store('edmap-recent', '[]'); showFound(); }); b.className = 'm-link'; b.addEventListener('pointerdown', (e) => e.preventDefault());
      top.append(t, b); foundEl.append(top);
    }
    found.forEach((r, k) => {
      const o = document.createElement('button'); o.type = 'button'; o.className = 'm-hit'; o.id = `m-hit-${k}`; o.tabIndex = -1; o.setAttribute('role', 'option');
      const n = document.createElement('span'); n.className = 'nm';
      const cutAt = old ? -1 : r.name.toLowerCase().indexOf(s);
      if (cutAt >= 0) { const b = document.createElement('b'); b.textContent = r.name.slice(cutAt, cutAt + s.length); n.append(r.name.slice(0, cutAt), b, r.name.slice(cutAt + s.length)); } else n.textContent = r.name;
      const w = document.createElement('span'); w.className = 'wh'; w.textContent = r.kind === 'market' ? `${r.what} in ${r.system}` : r.what;
      const ly = document.createElement('span'); ly.className = 'ct'; ly.textContent = r.ly === null || r.ly === undefined ? '' : r.ly < 0.05 ? 'here' : `${r.ly < 100 ? r.ly.toFixed(1) : fmt(Math.round(r.ly))} ly`;
      o.append(n, ly, w);
      o.addEventListener('pointerdown', (e) => e.preventDefault());       // the field keeps the keyboard until the choice is made
      o.addEventListener('click', () => choose(r));
      foundEl.append(o);
    });
    if (!found.length && !old) { const p = document.createElement('p'); p.className = 'm-hint'; p.textContent = askTimer ? 'Looking further.' : 'Nothing by that name.'; foundEl.append(p); }
    foundEl.hidden = !foundEl.childNodes.length;
    findEl.setAttribute('aria-expanded', String(!foundEl.hidden));
    mark();
  }
  function mark() {
    foundEl.querySelectorAll('.m-hit').forEach((o, k) => { o.classList.toggle('on', k === at); o.setAttribute('aria-selected', String(k === at)); if (k === at) o.scrollIntoView({ block: 'nearest' }); });
    if (at >= 0) findEl.setAttribute('aria-activedescendant', `m-hit-${at}`); else findEl.removeAttribute('aria-activedescendant');
  }
  function hideFound() { foundEl.hidden = true; findEl.setAttribute('aria-expanded', 'false'); }
  function choose(r) {
    remember(r);
    findEl.value = r.name; findEl.blur(); hideFound(); openPanel('');
    if (r.kind === 'faction') { if (!selectFaction(r.name)) setFocus(r.name); return; }
    const sys = r.kind === 'market' ? r.system : r.name, i = nameIdx.get(sys.toLowerCase());
    if (i === undefined) openSystem(sys, r.kind === 'market' ? r.name : '');       // not on this map: its system view still opens
    else { openAt = r.kind === 'market' ? r.name : ''; selectSystem(i); }
  }
  findEl.addEventListener('focus', () => { openPanel(''); findEl.select(); showFound(); });
  findEl.addEventListener('blur', hideFound);
  findEl.addEventListener('input', () => {
    clearTimeout(askTimer); askTimer = 0;
    const s = findEl.value.trim().toLowerCase(), no = ++askNo;
    if (s.length >= 3 && !/view=/.test(s)) askTimer = setTimeout(async () => {
      // The map knows most systems; Spansh is only asked when it has too few by this name.
      const kinds = ['markets', ...(nearSystems(s, 4).filter((r) => r.t < 2).length < 3 ? ['systems'] : [])];
      await Promise.all(kinds.map(async (kind) => {
        let d = {};
        try { d = await api(`/api/find?kind=${kind}&q=${encodeURIComponent(s)}`); } catch (e) { /* the systems on the map still show */ }
        if (no !== askNo) return;          // typed on: a newer question is on its way
        remote[kind] = { s, rows: (d.rows || []).map((r) => (kind === 'markets' ? { kind: 'market', name: r.name, system: r.system, ly: lyTo(r.pos), what: r.type || 'Market' } : { kind: 'system', name: r.name, ly: lyTo(r.pos), what: 'System' })) };
        const keep = at > 0 ? found[at] : null;
        showFound();
        if (keep) { const k = found.findIndex((x) => x.name === keep.name && x.kind === keep.kind); if (k >= 0) { at = k; mark(); } }
      }));
      if (no === askNo) { askTimer = 0; if (!found.length) showFound(); }
    }, 180);
    showFound();
  });
  findEl.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      if (foundEl.hidden) showFound(); else if (found.length) { at = (at + (ev.key === 'ArrowDown' ? 1 : -1) + found.length) % found.length; mark(); }
      return;
    }
    if (ev.key === 'Escape') { if (!foundEl.hidden) { ev.preventDefault(); ev.stopPropagation(); hideFound(); } return; }
    if (ev.key !== 'Enter' || !snap) return;
    const link = /view=([A-Za-z0-9_-]{8,2000})/.exec(ev.target.value);
    if (link) { if (applyView(decodeView(link[1]))) ev.target.value = ''; return; }
    if (found[at]) choose(found[at]);
  });
  const onKey = (ev) => {
    if ((!root.offsetParent && !opts.standalone) || sysv) return;
    if (ev.target && (ev.target.tagName === 'INPUT' || ev.target.tagName === 'TEXTAREA')) return;
    flight = null;   // any key takes over from a flight
    if (ev.key === 'Escape' && !q('.m-panel').hidden) back();
    else if (ev.key === 'f') setView(st.view === 'flat' ? '3d' : 'flat');
    else if (ev.key === 'p') setColor('power');
    else if (ev.key === 'c') setColor('faction');
    else if (ev.key === 'g') selectGalaxy();
    else if (ev.key === 'r') showRoute();
    else if (ev.key === 'm') setCam(cam === 'me' ? 'free' : 'me');
    else if (ev.key === 'b' && st.sel) addBookmark(st.sel);
    else if (ev.key === 'd') setDist(RANGES[(RANGES.indexOf(st.dist) + 1) % RANGES.length]);
    else if (ev.key === 'x' && st.focus) setFocus(null);
  };
  window.addEventListener('keydown', onKey);
  canvas.addEventListener('wheel', () => { flight = null; }, { passive: true });

  // ------------------------------------------------------------- seeding ---
  const seedEl = q('.m-seed');
  let seedPoll = 0, removeArmed = false;
  async function openSeed() {
    seedEl.hidden = false;
    let s;
    try { s = await api('/api/map/seed'); } catch (e) { q('.m-seed-note').textContent = e.message; return; }
    const ul = q('.m-choices');
    ul.textContent = '';
    const current = s.seed && s.seed.source;
    for (const c of s.choices || []) {
      const li = document.createElement('li');
      const lab = document.createElement('label');
      const r = document.createElement('input'); r.type = 'radio'; r.name = 'edmap-seed'; r.value = c.id;
      r.checked = current ? c.id === current : !!c.recommended;
      const t = document.createElement('span'); t.className = 'nm'; t.textContent = c.label + (c.recommended ? ' (recommended for Power mode)' : '');
      const z = document.createElement('span'); z.className = 'ct'; z.textContent = c.size;
      lab.append(r, t, z); li.append(lab); ul.append(li);
    }
    const cur = q('.m-seed-current');
    cur.hidden = !s.seed;
    if (s.seed) {
      const info = q('.m-seed-info');
      info.textContent = '';
      info.append(row('Source', s.seed.source === 'spansh' ? 'Spansh, full' : (s.seed.source === 'edsm' ? 'EDSM' : 'unknown')));
      if (s.seed.at) info.append(row('Imported', String(s.seed.at).replace('T', ' ').slice(0, 16) + ' UTC'));
      info.append(row('Seed rows still in use', fmt(s.seed.seed_rows)));
    }
    showJob(s.job);
    if (s.job && s.job.state === 'running') pollSeed();
  }
  function showJob(j) {
    const bar = q('.m-progress'), txt = q('.m-seed-note');
    const running = j && j.state === 'running';
    q('.m-go').disabled = !!running;
    q('.m-stop').hidden = !running;
    bar.hidden = !running;
    if (!j) { txt.textContent = ''; return; }
    if (running) {
      bar.firstChild.style.width = `${Math.round((j.progress || 0) * 100)}%`;
      const phase = { starting: 'Starting', downloading: 'Downloading and reading', reading: 'Reading', saving: 'Saving' }[j.phase] || j.phase;
      txt.textContent = `${phase}: ${fmt(j.systems)} systems so far.${j.phase === 'saving' ? ' Almost done; this step cannot be cancelled.' : ''}`;
    } else {
      txt.textContent = j.note || j.error || '';
    }
  }
  function pollSeed() {
    clearTimeout(seedPoll);
    seedPoll = setTimeout(async () => {
      let s;
      try { s = await api('/api/map/seed'); } catch (e) { return; }
      showJob(s.job);
      if (s.job && s.job.state === 'running') pollSeed();
      else if (s.job && s.job.state === 'done') { await loadSnapshot(); openSeed(); }
    }, 1000);
  }
  q('.m-go').addEventListener('click', async () => {
    const pick = root.querySelector('input[name="edmap-seed"]:checked');
    if (!pick) return;
    if (pick.value === 'live') { store('edmap-seed-choice', 'live'); seedEl.hidden = true; return; }
    try {
      const r = await api('/api/map/seed', { action: 'start', source: pick.value, keep: q('.m-keep input').checked });
      store('edmap-seed-choice', pick.value);
      showJob(r.job); pollSeed();
    } catch (e) { q('.m-seed-note').textContent = e.message; }
  });
  q('.m-stop').addEventListener('click', async () => {
    try { await api('/api/map/seed', { action: 'cancel' }); } catch (e) { q('.m-seed-note').textContent = e.message; }
  });
  q('.m-later').addEventListener('click', () => { seedEl.hidden = true; if (!recall('edmap-seed-choice')) store('edmap-seed-choice', 'later'); });
  q('.m-refresh').addEventListener('click', async () => {
    try {
      const s = await api('/api/map/seed');
      if (!s.seed || !s.seed.source) return;
      const r = await api('/api/map/seed', { action: 'start', source: s.seed.source });
      showJob(r.job); pollSeed();
    } catch (e) { q('.m-seed-note').textContent = e.message; }
  });
  q('.m-remove').addEventListener('click', async () => {
    const b = q('.m-remove');
    if (!removeArmed) {
      removeArmed = true;
      b.textContent = 'Press again to remove seed data (live, journal and squadron data stay)';
      setTimeout(() => { removeArmed = false; b.textContent = 'Remove seed data'; }, 6000);
      return;
    }
    removeArmed = false; b.textContent = 'Remove seed data';
    try { const r = await api('/api/map/seed', { action: 'remove' }); q('.m-seed-note').textContent = r.note; await loadSnapshot(); openSeed(); }
    catch (e) { q('.m-seed-note').textContent = e.message; }
  });
  q('[data-act="seed"]').addEventListener('click', openSeed);

  // ----------------------------------------------------------------- loop ---
  function resize() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h; camera.updateProjectionMatrix();
    starMat.uniforms.uScale.value = h / 900;
    dirty = true;
  }
  new ResizeObserver(resize).observe(root);
  resize();

  // Frames are drawn at most FPS_CAP times a second (60, or more if asked), and only when
  // something changed. The next slot advances by whole frame times, so a 120 or 144 Hz
  // screen still gets an even 60 and a 60 Hz screen never drops to 30 from timer jitter.
  const FPS_CAP = Math.max(60, Number(opts.fps) || 60);
  const FRAME_MS = 1000 / FPS_CAP;
  let nextDraw = 0;
  const fps = { frames: 0, since: performance.now(), value: 0, drawMs: 0 };
  function frame(now) {
    if (!alive) return;
    requestAnimationFrame(frame);
    if (!snap || sysv || !root.offsetParent && !opts.standalone) return;   // hidden, or under the system view
    if (now < nextDraw - 2) return;
    nextDraw = Math.max(nextDraw + FRAME_MS, now - FRAME_MS);
    stepFlight(now);
    if (controls.update() || flight) { dirty = true; qs.lastMove = now; }
    // Any camera change counts as motion, whatever moved it (controls, flights, links, scripts).
    const ck = `${camera.position.x},${camera.position.y},${camera.position.z},${controls.target.x},${controls.target.z}`;
    if (ck !== qs.camKey) { qs.camKey = ck; qs.lastMove = now; dirty = true; }
    const moving = now - qs.lastMove < 180;
    if (moving !== qs.moving) { qs.moving = moving; applyDpr(); dirty = true; }   // sharpen (and Lite: draw regions) once it rests
    if (!dirty) return;
    dirty = false;
    const dist = camera.position.distanceTo(controls.target);
    // Close in, the camera sits inside the bubble and looks through every region to the
    // horizon, so the surfaces step back to let the stars and names read.
    const near = THREE.MathUtils.smoothstep(dist, 60, 320);
    if (st.dist > 0) st.c.copy(rangeCentre());
    ball.visible = st.dist > 0;
    if (ball.visible) { ball.position.set(st.c.x, st.c.y * (1 - st.flat), st.c.z); ball.scale.set(st.dist, st.dist * Math.max(1 - st.flat, 0.001), st.dist); }
    for (const s of surfaces.values()) {
      s.mat.uniforms.uRange.value = st.dist;
      s.mat.uniforms.uDim.value = 0.35 + 0.65 * near;
      s.mat.uniforms.uFlat.value = st.flat;
      s.mat.uniforms.uMode.value = st.op === 'lead' ? 1 : 0;
      s.mat.uniforms.uFx.value = Q().fx;
    }
    starMat.uniforms.uFlat.value = st.flat;
    routeMat.uniforms.uFlat.value = routeDotMat.uniforms.uFlat.value = safeMat.uniforms.uFlat.value = safeDotMat.uniforms.uFlat.value = st.flat;
    routeDotMat.uniforms.uSize.value = 7 * renderer.getPixelRatio();
    safeDotMat.uniforms.uSize.value = 8 * renderer.getPixelRatio();
    starMat.uniforms.uPP.value = st.ov.pp ? 1 : 0;
    starMat.uniforms.uChg.value = st.ov.changes ? 1 : 0;
    starMat.uniforms.uNow.value = (performance.now() - loadT) / 3600000;
    if (Q().fx) starMat.uniforms.uTime.value = now / 1000;   // pulses hold still on the light levels
    starMat.uniforms.uRange.value = st.dist;
    starMat.uniforms.uClock.value = clock();
    if (Q().fx && pulseEnd > clock()) dirty = true;   // live update pulses
    if (Q().fx && st.ov.changes && recent) dirty = true;   // keep the pulses moving (still capped at FPS_CAP)
    starMat.uniforms.uConf.value = st.ov.conflicts ? 1 : 0;
    starMat.uniforms.uStates.value = st.ov.states ? 1 : 0;
    starMat.uniforms.uTgt.value = st.ov.targets ? 1 : 0;
    starMat.uniforms.uFar.value = THREE.MathUtils.clamp((dist - 500) / 2500, 0, 1);
    starMat.uniforms.uNear.value = THREE.MathUtils.clamp((260 - dist) / 140, 0, 1);
    if (stars) stars.visible = st.ov.systems;
    plane.visible = st.ov.grid;
    recSecLines.visible = st.ov.recs && recs.sectors.length > 0;
    if (region.on && region.plan && region.flat !== st.flat) buildRegion();
    rgDots.visible = rgPicks.visible = rgRival.visible = rgRings.visible = region.on && !!region.plan;
    const rh = rgDots.visible && (region.hover >= 0 || (st.sel && st.sel.kind === 'region')) ? (region.hover >= 0 ? region.plan.systems[region.hover] : st.sel.rs) : null;
    rgHover.visible = !!rh;
    legendSync();
    if (rh && rgHover.userData.n !== rh.n + st.flat) {
      rgHoverGeo.setAttribute('position', new THREE.Float32BufferAttribute([rh.x, rh.y * (1 - st.flat), -rh.z], 3));
      rgHover.userData.n = rh.n + st.flat;
    }
    const size = Math.min(Math.max(dist * 8, 400), 200000);
    plane.position.set(controls.target.x, 0, controls.target.z); plane.scale.set(size, 1, size);
    plane.updateMatrixWorld();
    planeMat.uniforms.uGrid.value = THREE.MathUtils.clamp(1.6 - dist / 900, 0, 1);
    const lvl = dist > GALAXY_AT ? 'GALAXY' : (st.sel && st.sel.kind === 'system' && dist < 160 ? 'SYSTEM' : 'SECTOR');
    if (levelEl.textContent !== lvl) levelEl.textContent = lvl;
    planeMat.uniforms.uFill.value = 1 - st.flat;
    camera.updateMatrixWorld();
    const tc = performance.now();
    updateChunks();
    const tl = performance.now();
    updateLabels();
    const t0 = performance.now();
    renderer.render(scene, camera);
    fps.drawMs = performance.now() - t0; fps.labelMs = t0 - tl; fps.chunkMs = tl - tc;
    fps.frames += 1;
    if (now - fps.since >= 1000) { fps.value = Math.round(fps.frames * 1000 / (now - fps.since)); fps.frames = 0; fps.since = now; }
    adapt(now, moving);
  }

  // Auto quality: time between frames while the camera keeps moving (the only time every
  // frame is drawn). A median slower than 1.3 frame times steps down a level; ten seconds
  // of frames on time steps back up, unless that level already failed this session.
  function adapt(now, moving) {
    if (!qs.warm) qs.warm = now + 3000;   // shaders compile and buffers upload over the first frames
    if (building || now < qs.warm) { qs.busyPrev = false; qs.samples.length = 0; return; }   // one-off work, not the device's pace
    if (qs.busyPrev) {
      const dt = now - qs.lastDraw;
      if (dt < 1000) { qs.samples.push(dt); if (qs.samples.length > 40) qs.samples.shift(); }
    }
    qs.busyPrev = moving;
    qs.lastDraw = now;
    if (qs.setting !== 'auto' || now < qs.hold || qs.samples.length < 30) return;
    // The median, so a single hitch (garbage collection, a new region uploading) never costs a level.
    const sorted = [...qs.samples].sort((a, b) => a - b);
    const avg = sorted[sorted.length >> 1];
    if (avg > FRAME_MS * 1.3 && qs.level < QUALITY.length - 1) {
      if (now - qs.upAt < 5000) qs.floor = qs.level + 1;   // the step up did not hold: stay at or below the level it came from
      qs.log.push({ t: Math.round(now), down: qs.level + 1, ms: Math.round(avg * 10) / 10, worst: Math.round(sorted[sorted.length - 1]) });
      setLevel(qs.level + 1, now);
    } else if (avg < FRAME_MS * 1.08 && qs.level > qs.floor) {
      qs.good += avg * qs.samples.length;
      qs.samples.length = 0;
      if (qs.good > 10000) { qs.upAt = now; qs.log.push({ t: Math.round(now), up: qs.level - 1 }); setLevel(qs.level - 1, now); }
    } else if (avg >= FRAME_MS * 1.08) qs.good = 0;
  }

  function setLevel(level, now = performance.now()) {
    qs.level = Math.max(0, Math.min(QUALITY.length - 1, level));
    qs.samples.length = 0; qs.good = 0; qs.hold = now + 1500; qs.changes += 1;
    if (qs.log.length > 20) qs.log.shift();
    applyDpr();
    nearCache.key = '';
    showQuality();
    dirty = true;
  }

  function showQuality() {
    q('.m-quality').value = qs.setting;
    q('.m-qnow').textContent = qs.setting === 'auto' ? `now ${Q().name}${software ? ', no GPU' : ''}` : (software ? 'no GPU found' : '');
  }

  // The frame rate readout lives in the status bar, which the map never covers; the fps
  // button next to it turns it on and off (remembered).
  const fpsEl = q('.m-fps'), fpsBtn = q('.m-fpsbtn'), levelEl = q('.m-level');
  function setFpsShown(on) {
    fpsEl.hidden = !on;
    fpsBtn.setAttribute('aria-pressed', String(on));
    fpsBtn.classList.toggle('on', on);
    store('edmap-fps', on ? '1' : '0');
    updateFps();
  }
  function updateFps() {
    if (fpsEl.hidden) return;
    const idle = performance.now() - qs.lastDraw > 1100;
    const avg = qs.samples.length ? qs.samples.reduce((a, b) => a + b, 0) / qs.samples.length : 0;
    fpsEl.textContent = idle ? `idle, cap ${FPS_CAP}, ${Q().name}`
      : `${fps.value} fps${avg ? `, ${avg.toFixed(1)} ms` : ''}, ${Q().name}`;
  }
  fpsBtn.addEventListener('click', () => setFpsShown(fpsEl.hidden));
  setFpsShown(recall('edmap-fps') === '1');
  const fpsTimer = setInterval(updateFps, 500);
  q('.m-quality').addEventListener('change', (ev) => {
    qs.setting = ev.target.value;
    store('edmap-quality', qs.setting);
    qs.floor = 0;
    setLevel(qs.setting === 'auto' ? (software ? 3 : 0) : Number(qs.setting));
  });
  showQuality();

  const inst = {
    wake() { resize(); dirty = true; },
    // The dashboard's mission board: show a system, or route to it (safe when the toggle is on).
    showSystem(name) { const i = nameIdx.get(String(name).toLowerCase()); if (i === undefined) return false; selectSystem(i); return true; },
    openSystem: (name) => openSystem(name),
    routeTo(name) { if (safeCfg.on) safeRoute(String(name)); else plot(String(name)); },
    safeOn: () => safeCfg.on,
    ready: () => !!snap,
    showTrip: async () => { await loadTrip(); showTrip(); },
    // Show only these powers (by name), hiding every other one plus "no power" and
    // "not known yet", so a feed alert opens on a quiet map. Unknown names change nothing.
    onlyPowers(names) {
      if (!snap) return false;
      const want = new Set((names || []).map((n) => String(n).toLowerCase()));
      const keep = PP_CODES.filter((c) => c >= 0 && want.has(String(snap.powers.name[c]).toLowerCase()));
      if (!keep.length) return true;
      st.hidden = new Set(PP_CODES.filter((c) => !keep.includes(c)));
      filterChanged();
      return true;
    },
    destroy() { alive = false; clearInterval(routeTimer); clearInterval(liveTimer); clearInterval(fpsTimer); clearInterval(recTimer); window.removeEventListener('keydown', onKey); if (worker) worker.terminate(); renderer.dispose(); },
    // For tests and screenshots.
    debug: {
      state: st, camera, controls,
      select: (name) => { const i = nameIdx.get(String(name).toLowerCase()); if (i !== undefined) selectSystem(i); return i !== undefined; },
      selectFaction, back, setView, setColor, surfaces, saveView: () => saveView(),
      frame: (name, dist) => { const i = nameIdx.get(String(name).toLowerCase()); if (i !== undefined) placeCamera(sysPoint(i), dist); },
      building: () => building,
      buildStats: () => buildStats,
      fps: () => ({ cap: FPS_CAP, fps: fps.value, drawMs: +fps.drawMs.toFixed(2), labelMs: +(fps.labelMs || 0).toFixed(2), chunkMs: +(fps.chunkMs || 0).toFixed(2), tris: lastTris, calls: renderer.info.render.calls, nearMs: +(fps.nearMs || 0).toFixed(2), nearN: fps.nearN || 0 }),
      redraw: () => { dirty = true; },
      selectPower, selectGalaxy, selectSector, setFocus, setDist, computeVis, selectSystem,
      setHidden: (codes) => { st.hidden = new Set(codes); filterChanged(); },
      shownCount: () => { let n = 0; for (let i = 0; i < N; i++) if (shown(i)) n++; return n; },
      surfacesOn: () => [...surfaces.keys()].filter(surfaceOn),
      stack: () => st.stack.map((x) => x.sel.kind),
      route: () => ({ hops: route.hops.length, at: route.at, covas, visible: routeLine.visible }), loadRoute, showRoute,
      trip: () => ({ stops: trip.stops.length, next: trip.next, visible: tripLine.visible }), loadTrip, showTrip,
      pollLive, setHistory, mergeDelta, currentView, applyView, mapLink, shareText: () => st.sel && shareText(st.sel),
      encodeView, decodeView, bookmarks: () => bookmarks, loadBookmarks, squad: () => squad, squadAction,
      recs: () => recs, loadRecs,
      cam: () => ({ mode: cam, here: herePos, hereName, pan: controls.enablePan }), setCam, followMe,
      safe: () => safe, safeRoute, safeCfg, nextLeg, setSafeOn,
      quality: () => ({ setting: qs.setting, level: qs.level, name: Q().name, floor: qs.floor, dpr: qs.dprNow, software, gl: glName, changes: qs.changes, log: qs.log }),
      setQuality: (v) => { qs.setting = String(v); qs.floor = 0; setLevel(qs.setting === 'auto' ? (software ? 3 : 0) : Number(v)); }, live: () => ({ t: snap.t, N, lastLive, pulsing: pulseEnd > clock(), history: !!liveCols }),
      // Time n full frames including the GPU (render, then wait for it to finish).
      gpuFrameMs: (n = 30) => {
        const gl = renderer.getContext(); camera.updateMatrixWorld(); updateChunks();
        renderer.render(scene, camera); gl.finish();
        const t0 = performance.now();
        for (let k = 0; k < n; k++) { renderer.render(scene, camera); gl.finish(); }
        return +((performance.now() - t0) / n).toFixed(2);
      },
    },
  };

  // The route file changes when the game plots or you jump; poll it while the map shows.
  const showing = () => alive && snap && (opts.standalone || root.offsetParent) && !document.hidden;
  const routeTimer = setInterval(() => { if (showing()) { loadRoute(); loadTrip(); } }, 10000);
  const liveTimer = setInterval(() => { if (showing()) pollLive(); }, 30000);
  const recTimer = setInterval(() => { if (showing()) loadRecs(); }, 120000);   // the plugin caches them two minutes

  finishView();
  loadSnapshot()
    .then(() => {
      startView();
      setDist(Number(recall('edmap-dist')) || 0);
      loadBookmarks();
      if (cam === 'me') loadRoute().then(() => setCam(herePos ? 'me' : 'free', true));
      if (linkView) { const v = decodeView(linkView); linkView = null; if (v) setTimeout(() => applyView(v), 300); }
      requestAnimationFrame(frame);
      if (!N && !snap.seed && !recall('edmap-seed-choice')) openSeed();
    })
    .catch((e) => { q('.m-status-text').textContent = `Could not load the map: ${e.message}`; });
  return inst;
}
