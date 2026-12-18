// System map for the Pilot tab: the system the ship is in, in 3D, like the galaxy map.
// Every scanned body where its orbit puts it now, each orbit's track, the known stations,
// the system's fixed 3D grid (equal cubes out from the centre, body 0, to the edge), the
// trip from where the ship started to its locked destination marked where it crosses each
// grid plane, and the ship along it.
// Data: GET /api/pilot/map (ed_territory_pilot.system_map). Reads only; sends no keys.
import * as THREE from './vendor/three.module.js';
import { OrbitControls } from './vendor/OrbitControls.js';
// The dashboard's root path: "" on the PC, the .../ta prefix inside the EDRC phone remote.
const ROOT = new URL('../', import.meta.url).pathname.replace(/\/$/, '');

const POLL_MS = 2000;
// Map frame (x, y in the orbital plane, z up out of it) to three.js (y up). Units: ls / U.
const U = 10;
const toV = (x, y, z) => new THREE.Vector3(x / U, z / U, -y / U);
const fmtLs = (ls) => Math.abs(ls) < 0.01 ? `${Math.round(ls * 299792)} km` : `${Number(ls).toLocaleString(undefined, { maximumFractionDigits: Math.abs(ls) < 10 ? 2 : 0 })} ls`;
// Grid coordinates: light seconds from the centre divided by the cube size.
let gridStep = 0;
const gridText = (x, y, z) => gridStep ? `x ${(x / gridStep).toFixed(3)}, y ${(y / gridStep).toFixed(3)}, z ${(z / gridStep).toFixed(3)}` : '';
const COL = { star: 0xffd9b0, planet: 0xff9a3c, landable: 0x8ee06a, moon: 0xff9a3c, station: 0x6fd2ff, belt: 0x7a3a08, ship: 0x6fd2ff };

export function mount(root, opts = {}) {
  root.classList.add('edmap', 'sysmap');
  root.innerHTML = `
<canvas class="m-canvas"></canvas>
<div class="m-labels" aria-hidden="true"></div>
<div class="m-tip" hidden></div>
<div class="m-level">SYSTEM MAP</div>
<div class="m-menu sm-menu">
  <div class="sm-sys"></div>
  <div class="sm-trip"></div>
  <ul class="m-checks">
    <li><label><input type="checkbox" data-o="orbits" checked> Orbits</label></li>
    <li><label><input type="checkbox" data-o="prings" checked> Planetary rings and belts</label></li>
    <li><label><input type="checkbox" data-o="dist"> Distance rings</label></li>
    <li><label><input type="checkbox" data-o="grid" checked> Cube grid</label></li>
    <li><label><input type="checkbox" data-o="lattice"> Cube grid in all directions</label></li>
    <li><label><input type="checkbox" data-o="stalks" checked> Heights to the grid plane</label></li>
    <li><label><input type="checkbox" data-o="labels" checked> Names</label></li>
    <li><label><input type="checkbox" data-o="follow"> Follow the ship</label></li>
  </ul>
  <div class="m-row"><button type="button" class="m-link" data-go="ship">Centre on ship</button></div>
  <div class="m-row"><button type="button" class="m-link" data-go="dest">Centre on destination</button></div>
  <div class="m-row"><button type="button" class="m-link" data-go="all">Whole system</button></div>
  <p class="m-data sm-note"></p>
</div>`;
  const q = (s) => root.querySelector(s);
  const canvas = q('.m-canvas'), labelsEl = q('.m-labels'), tip = q('.m-tip');
  const ov = { orbits: true, prings: true, dist: false, grid: true, lattice: false, stalks: true, labels: true, follow: false };

  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, logarithmicDepthBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, 1, 0.0001, 1e7);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true; controls.dampingFactor = 0.12; controls.zoomSpeed = 1.4;
  controls.minDistance = 0.0005; controls.maxDistance = 5e5;
  camera.position.set(0, 400, 400);
  let dirty = true, alive = true;
  controls.addEventListener('change', () => { dirty = true; });
  controls.addEventListener('start', () => { flight = null; });

  // ---- distance rings: circles on the orbits' plane every decade of light seconds from the centre
  const distRings = new THREE.Group(); scene.add(distRings);
  const distLabels = [];
  {
    const m = new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.22 });
    for (const d of [1, 10, 100, 1000, 10000, 100000]) {
      const pts = [];
      for (let i = 0; i <= 128; i++) { const a = i / 128 * Math.PI * 2; pts.push(toV(Math.cos(a) * d, Math.sin(a) * d, 0)); }
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), m); l.frustumCulled = false; distRings.add(l);
      distLabels.push({ text: fmtLs(d), v: toV(d * Math.SQRT1_2, -d * Math.SQRT1_2, 0) });
    }
    distRings.visible = false;
  }

  // ---- the system grid: equal cubes from the centre (body 0) out to the edge, fixed for the system.
  // The x-y plane (the orbits' plane) is drawn plainly, the rest of the lattice faintly on request, and
  // when zoomed in, the same grid divided by ten (and again) around the view centre, so it stays readable.
  const grid = new THREE.Group(); scene.add(grid);
  const planeMat = new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.2 });
  const latMat = new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.05 });
  const axisMat = new THREE.LineBasicMaterial({ color: 0xffb070, transparent: true, opacity: 0.6 });
  const fineMat = new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.14 });
  const edgeMat = new THREE.LineDashedMaterial({ color: 0xff7a12, transparent: true, opacity: 0.45, dashSize: 1, gapSize: 1 });
  let G = null, gridLabels = [], lattice = null, fine = null, fineKey = '';
  const segs = (pairs, mat) => {
    const a = new Float32Array(pairs.length * 6);
    pairs.forEach(([p, q], i) => { a.set([p.x, p.y, p.z, q.x, q.y, q.z], i * 6); });
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(a, 3));
    const l = new THREE.LineSegments(g, mat); l.frustumCulled = false; return l;
  };
  function buildGrid(g) {
    grid.clear(); G = g; gridLabels = []; fineKey = ''; gridStep = g && g.step_ls ? g.step_ls : 0;
    if (!g || !g.step_ls) return;
    const S = g.step_ls, N = g.cells, R = N * S;
    const plane = [], lat = [], axes = [];
    for (let i = -N; i <= N; i++) {
      plane.push([toV(i * S, -R, 0), toV(i * S, R, 0)], [toV(-R, i * S, 0), toV(R, i * S, 0)]);
      for (let k = -N; k <= N; k++) {
        if (k !== 0) lat.push([toV(i * S, -R, k * S), toV(i * S, R, k * S)], [toV(-R, i * S, k * S), toV(R, i * S, k * S)]);
        lat.push([toV(i * S, k * S, -R), toV(i * S, k * S, R)]);
      }
    }
    axes.push([toV(-R, 0, 0), toV(R, 0, 0)], [toV(0, -R, 0), toV(0, R, 0)], [toV(0, 0, -R), toV(0, 0, R)]);
    grid.add(segs(plane, planeMat)); lattice = segs(lat, latMat); lattice.visible = ov.lattice; grid.add(lattice);
    grid.add(segs(axes, axisMat));
    const ring = []; for (let i = 0; i <= 256; i++) { const a = i / 256 * Math.PI * 2; ring.push(toV(Math.cos(a) * g.edge_ls, Math.sin(a) * g.edge_ls, 0)); }
    const e = new THREE.Line(new THREE.BufferGeometry().setFromPoints(ring), edgeMat); e.computeLineDistances(); e.frustumCulled = false; grid.add(e);
    edgeMat.dashSize = edgeMat.gapSize = g.edge_ls / U / 60;
    fine = new THREE.Group(); grid.add(fine);
    for (let i = 1; i <= N; i++) {
      gridLabels.push({ text: `x ${i}`, v: toV(i * S, 0, 0) }, { text: `y ${i}`, v: toV(0, i * S, 0) }, { text: `z ${i}`, v: toV(0, 0, i * S) });
    }
    gridLabels.push({ text: `edge ${fmtLs(g.edge_ls)}`, v: toV(0, -g.edge_ls, 0) });
  }
  // Finer cubes near the view centre: the cube divided by 10^k so a cube is about a fifth of the view.
  function updateFine() {
    if (!G || !fine) return;
    const S = G.step_ls, view = camera.position.distanceTo(controls.target) * U;
    let k = 0; while (k < 8 && S / Math.pow(10, k + 1) > view / 8) k++;
    if (k === 0) { if (fineKey) { fine.clear(); fineKey = ''; } return; }
    const f = S / Math.pow(10, k), t = controls.target;
    const cx = Math.round(t.x * U / f), cy = Math.round(-t.z * U / f), cz = Math.round(t.y * U / f);
    const key = `${k}:${cx}:${cy}:${cz}:${ov.lattice}`;
    if (key === fineKey) return;
    fineKey = key; fine.clear();
    // One flat layer of squares at the view centre's height; all directions when asked for.
    const n = 8, pairs = [], layers = ov.lattice ? [-3, -2, -1, 0, 1, 2, 3] : [0];
    for (const j of layers) for (let i = -n; i <= n; i++) {
      pairs.push([toV((cx - n) * f, (cy + i) * f, (cz + j) * f), toV((cx + n) * f, (cy + i) * f, (cz + j) * f)]);
      pairs.push([toV((cx + i) * f, (cy - n) * f, (cz + j) * f), toV((cx + i) * f, (cy + n) * f, (cz + j) * f)]);
    }
    if (ov.lattice) for (let i = -n; i <= n; i += 2) for (let j = -n; j <= n; j += 2)
      pairs.push([toV((cx + i) * f, (cy + j) * f, (cz - 3) * f), toV((cx + i) * f, (cy + j) * f, (cz + 3) * f)]);
    fine.add(segs(pairs, fineMat));
    fine.userData.step = f;
  }

  // ---- dynamic objects, rebuilt when the system changes
  const world = new THREE.Group(); scene.add(world);
  const orbitGroup = new THREE.Group(); world.add(orbitGroup);
  const stalkGroup = new THREE.Group(); world.add(stalkGroup);
  const ringGroup = new THREE.Group(); world.add(ringGroup);
  const wayPts = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ color: 0x6fd2ff, size: 5, sizeAttenuation: false, depthTest: false }));
  wayPts.renderOrder = 5; wayPts.frustumCulled = false; world.add(wayPts);
  let wayKey = '';
  const liveLine = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x6fd2ff, transparent: true, opacity: 0.95, depthTest: false }));
  liveLine.renderOrder = 6; liveLine.frustumCulled = false; liveLine.visible = false; world.add(liveLine);
  let bodyPts = null, stationPts = null, items = [], data = null, sysKey = '';
  const tripDone = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x6fd2ff }));
  const tripLeft = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineDashedMaterial({ color: 0x6fd2ff, dashSize: 1, gapSize: 1, transparent: true, opacity: 0.6 }));
  for (const l of [tripDone, tripLeft]) { l.frustumCulled = false; l.renderOrder = 4; l.visible = false; world.add(l); }
  const shipMark = new THREE.Points(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3()]),
    new THREE.PointsMaterial({ color: COL.ship, size: 14, sizeAttenuation: false, depthTest: false }));
  shipMark.renderOrder = 6; shipMark.visible = false; world.add(shipMark);
  const errSphere = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 12), new THREE.MeshBasicMaterial({ color: 0x6fd2ff, wireframe: true, transparent: true, opacity: 0.25 }));
  errSphere.visible = false; world.add(errSphere);

  function pointsOf(list, sizeOf, colorOf) {
    const g = new THREE.BufferGeometry();
    const pos = new Float32Array(list.length * 3), col = new Float32Array(list.length * 3), size = new Float32Array(list.length);
    const c = new THREE.Color();
    list.forEach((b, i) => { const v = toV(b.x, b.y, b.z); pos.set([v.x, v.y, v.z], i * 3); c.setHex(colorOf(b)); col.set([c.r, c.g, c.b], i * 3); size[i] = sizeOf(b); });
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(size, 1));
    const m = new THREE.ShaderMaterial({
      vertexShader: 'attribute float aSize; varying vec3 vC; void main(){ vC = color; gl_PointSize = aSize; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }',
      fragmentShader: 'varying vec3 vC; void main(){ vec2 p = gl_PointCoord - 0.5; float r = length(p); if (r > 0.5) discard; gl_FragColor = vec4(vC, r > 0.36 ? 0.55 : 1.0); }',
      vertexColors: true, transparent: true, depthTest: false });
    const p = new THREE.Points(g, m); p.frustumCulled = false; p.renderOrder = 5;
    return p;
  }

  function build(d) {
    if (bodyPts) { world.remove(bodyPts); bodyPts.geometry.dispose(); }
    if (stationPts) { world.remove(stationPts); stationPts.geometry.dispose(); }
    orbitGroup.clear(); stalkGroup.clear(); ringGroup.clear();
    if (!G || !d.grid || G.step_ls !== d.grid.step_ls || G.edge_ls !== d.grid.edge_ls) buildGrid(d.grid);
    const shown = d.bodies.filter((b) => !b.approx && b.kind !== 'ring');
    const solid = shown.filter((b) => b.kind !== 'barycentre');
    bodyPts = pointsOf(solid, (b) => b.kind === 'star' ? 12 : b.parent !== null && solid.find((p) => p.id === b.parent && p.kind === 'planet') ? 5 : 8,
      (b) => b.kind === 'star' ? COL.star : b.kind === 'belt' ? COL.belt : b.landable ? COL.landable : COL.planet);
    world.add(bodyPts);
    stationPts = pointsOf(d.stations, () => 7, () => COL.station);
    world.add(stationPts);
    for (const b of shown) {
      if (!b.orbit) continue;
      const g = new THREE.BufferGeometry().setFromPoints(b.orbit.map((p) => toV(p[0], p[1], p[2])));
      const l = new THREE.LineLoop(g, new THREE.LineBasicMaterial({ color: b.kind === 'star' ? 0xffd9b0 : 0xff7a12, transparent: true, opacity: b.kind === 'barycentre' ? 0.12 : 0.3 }));
      l.frustumCulled = false; orbitGroup.add(l);
    }
    // Heights: a line from each body straight to the grid plane, so its z on the grid can be read.
    const st = [];
    for (const b of solid) if (Math.abs(b.z) > 1e-3) st.push([toV(b.x, b.y, b.z), toV(b.x, b.y, 0)]);
    if (st.length) stalkGroup.add(segs(st, new THREE.LineBasicMaterial({ color: 0xff7a12, transparent: true, opacity: 0.25 })));
    stalkGroup.visible = ov.stalks; ringGroup.visible = ov.prings;
    // Belts and rings: inner and outer edge as circles round their body, in the orbits' plane.
    for (const b of solid) for (const [, r0, r1, belt] of b.rings || []) for (const r of [r0, r1]) {
      const pts = []; for (let i = 0; i <= 96; i++) { const a = i / 96 * Math.PI * 2; pts.push(toV(b.x + Math.cos(a) * r, b.y + Math.sin(a) * r, b.z)); }
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: belt ? 0xb06a30 : 0x9fc4d8, transparent: true, opacity: 0.35 }));
      l.frustumCulled = false; ringGroup.add(l);
    }
    items = [
      ...solid.map((b) => ({ kind: b.kind, name: b.name, b, v: toV(b.x, b.y, b.z), pri: b.kind === 'star' ? 3 : 1 })),
      ...d.stations.map((s) => ({ kind: 'station', name: s.name, b: s, v: toV(s.x, s.y, s.z), pri: 4 })),
    ];
    labelPool.length = 0; labelsEl.textContent = '';
  }

  // ---- ship and trip, moved every frame from the last poll plus elapsed time
  let polledAt = 0;
  function shipNow() {
    if (!data || !data.ship) return null;
    const t = data.trip;
    if (t && data.supercruise && t.progress !== null && t.expect_s) {
      const p = Math.min(0.97, t.progress + (performance.now() - polledAt) / 1000 / t.expect_s);
      return { p, x: t.from[0] + (t.to[0] - t.from[0]) * p, y: t.from[1] + (t.to[1] - t.from[1]) * p, z: t.from[2] + (t.to[2] - t.from[2]) * p };
    }
    // A fix from body distances moves on by the ship's measured velocity between polls.
    const vl = data.ship.vel_ls_s, dt = (performance.now() - polledAt) / 1000;
    if (vl) return { p: null, x: data.ship.x + vl[0] * dt, y: data.ship.y + vl[1] * dt, z: data.ship.z + vl[2] * dt };
    return { p: t && t.progress !== null ? t.progress : null, x: data.ship.x, y: data.ship.y, z: data.ship.z };
  }
  function placeShip() {
    const s = shipNow();
    shipMark.visible = !!s;
    if (!s) { tripDone.visible = tripLeft.visible = false; return; }
    const v = toV(s.x, s.y, s.z);
    shipMark.geometry.attributes.position.setXYZ(0, v.x, v.y, v.z);
    shipMark.geometry.attributes.position.needsUpdate = true;
    const e = data.ship.error_ls;
    errSphere.visible = !!e && !data.ship.estimated;
    if (errSphere.visible) { errSphere.position.copy(v); errSphere.scale.setScalar(e / U); }
    const t0 = data.trip, live = t0 && t0.live;
    // With a live fix the line is the ship's point now to the destination's point on arrival, redrawn
    // every poll as both move; without one it is the trip from where the ship started.
    const t = live ? { ...t0, from: live.from, to: live.to, path: live.path, ls: live.ls } : t0;
    liveLine.visible = !!live && live.ls > 0.01;
    if (liveLine.visible) liveLine.geometry.setFromPoints([v, toV(...live.to)]);
    const wk = t && t.path ? t.path.length + ':' + t.path[0] + ':' + t.path[t.path.length - 1] : '';
    if (wk !== wayKey) { wayKey = wk; wayPts.geometry.setFromPoints(t && t.path ? t.path.map((p) => toV(p[0], p[1], p[2])) : []); }
    wayPts.visible = !!(t && t.path && t.ls > 0.01);
    if (t && t.ls > 0.01) {
      const a = toV(...t.from), b = toV(...t.to);
      tripDone.geometry.setFromPoints([a, v]);
      tripLeft.geometry.setFromPoints([v, b]);
      tripLeft.computeLineDistances();
      tripLeft.material.dashSize = tripLeft.material.gapSize = Math.max(camera.position.distanceTo(controls.target) / 80, 1e-4);
      tripDone.visible = !live && s.p !== null && s.p > 0; tripLeft.visible = !live;
    } else tripDone.visible = tripLeft.visible = false;
    if (ov.follow) { const dlt = v.clone().sub(controls.target); controls.target.add(dlt); camera.position.add(dlt); }
    return s;
  }

  // ---- camera flights
  let flight = null;
  function flyTo(v, dist) {
    const dir = camera.position.clone().sub(controls.target).normalize();
    flight = { t0: performance.now(), from: controls.target.clone(), to: v.clone(), d0: camera.position.distanceTo(controls.target), d1: dist, dir };
  }
  function stepFlight() {
    if (!flight) return;
    const k = Math.min(1, (performance.now() - flight.t0) / 900), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
    controls.target.lerpVectors(flight.from, flight.to, e);
    const d = Math.exp(Math.log(flight.d0) + (Math.log(flight.d1) - Math.log(flight.d0)) * e);
    camera.position.copy(controls.target).addScaledVector(flight.dir, d);
    dirty = true;
    if (k >= 1) flight = null;
  }
  function extent() {
    let m = 1;
    for (const it of items) m = Math.max(m, it.v.length());
    return m;
  }
  q('.sm-menu').addEventListener('click', (ev) => {
    const go = ev.target.dataset && ev.target.dataset.go;
    if (!go) return;
    if (go === 'all') flyTo(new THREE.Vector3(), Math.max(extent(), G ? G.edge_ls / U : 0) * 2.6);
    if (go === 'ship') { const s = shipNow(); if (s) flyTo(toV(s.x, s.y, s.z), 3 / U); }
    if (go === 'dest' && data && data.trip) flyTo(toV(...data.trip.to), 3 / U);
  });
  q('.sm-menu').addEventListener('change', (ev) => {
    const o = ev.target.dataset && ev.target.dataset.o;
    if (!o) return;
    ov[o] = ev.target.checked;
    grid.visible = ov.grid; orbitGroup.visible = ov.orbits; labelsEl.hidden = !ov.labels;
    if (lattice) lattice.visible = ov.lattice; stalkGroup.visible = ov.stalks;
    ringGroup.visible = ov.prings; distRings.visible = ov.dist; dirty = true;
  });

  // ---- labels: greedy, most important first, none closer than 14 px to another
  const labelPool = [];
  const tmp = new THREE.Vector3();
  function drawLabels(ship) {
    if (!ov.labels) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, placed = [];
    const want = [];
    if (ship) want.push({ name: 'YOU', v: toV(ship.x, ship.y, ship.z), cls: 'you', pri: 9 });
    if (data && data.trip && data.trip.ls > 0.01) want.push({ name: data.trip.to_name || 'Destination', v: toV(...data.trip.to), cls: 'dest', pri: 8 });
    for (const it of items) want.push({ name: it.name, v: it.v, cls: it.kind === 'station' ? 'stn' : it.kind === 'star' ? 'star' : '', pri: it.pri });
    for (const g of gridLabels) if (ov.grid) want.push({ name: g.text, v: g.v, cls: 'ring', pri: 0 });
    for (const g of distLabels) if (ov.dist) want.push({ name: g.text, v: g.v, cls: 'ring', pri: 0 });
    if (ov.grid && fine && fine.userData.step && fineKey) want.push({ name: `cube ${fmtLs(fine.userData.step)}`, v: controls.target.clone(), cls: 'ring', pri: 0 });
    want.sort((a, b) => b.pri - a.pri);
    let n = 0;
    for (const l of want) {
      tmp.copy(l.v).project(camera);
      if (tmp.z > 1 || Math.abs(tmp.x) > 1.05 || Math.abs(tmp.y) > 1.05) continue;
      const x = (tmp.x + 1) / 2 * w, y = (1 - tmp.y) / 2 * h;
      if (placed.some((p) => Math.abs(p[0] - x) < 70 && Math.abs(p[1] - y) < 14)) continue;
      placed.push([x, y]);
      let span = labelPool[n];
      if (!span) { span = document.createElement('span'); labelsEl.append(span); labelPool[n] = span; }
      span.textContent = l.name; span.className = l.cls; span.style.display = '';
      span.style.transform = `translate(${Math.round(x + 7)}px, ${Math.round(y - 7)}px)`;
      n++;
      if (n > 80) break;
    }
    for (let i = n; i < labelPool.length; i++) labelPool[i].style.display = 'none';
  }

  // ---- hover: the nearest body or station on screen
  canvas.addEventListener('mousemove', (ev) => {
    const r = canvas.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
    let best = null, bd = 12;
    for (const it of items) {
      tmp.copy(it.v).project(camera);
      if (tmp.z > 1) continue;
      const x = (tmp.x + 1) / 2 * r.width, y = (1 - tmp.y) / 2 * r.height, d = Math.hypot(x - mx, y - my);
      if (d < bd) { bd = d; best = { it, x, y }; }
    }
    if (!best) { tip.hidden = true; return; }
    const b = best.it.b, s = shipNow();
    const dist = s ? Math.hypot(b.x - s.x, b.y - s.y, b.z - s.z) : null;
    const facts = best.it.kind === 'station' ? [b.type, b.near ? `orbits ${b.near}` : '']
      : [b.class, b.landable ? `landable ${b.gravity_g} g` : '', b.radius_km ? `${Number(b.radius_km).toLocaleString()} km radius` : ''];
    tip.innerHTML = '';
    const head = document.createElement('div'); head.textContent = best.it.name; tip.append(head);
    const sub = document.createElement('div'); sub.className = 'd';
    sub.textContent = [...facts, dist !== null ? `${fmtLs(dist)} from the ship` : ''].filter(Boolean).join(', ');
    tip.append(sub);
    if (gridStep) { const gl = document.createElement('div'); gl.className = 'd'; gl.textContent = 'Grid ' + gridText(b.x, b.y, b.z); tip.append(gl); }
    tip.style.left = `${best.x + 14}px`; tip.style.top = `${best.y + 10}px`; tip.hidden = false;
  });
  canvas.addEventListener('mouseleave', () => { tip.hidden = true; });

  // ---- data
  async function poll() {
    let d;
    try {
      const r = await fetch(ROOT + '/api/pilot/map', { headers: { 'X-ED-Key': opts.key || '' } });
      d = await r.json();
    } catch (e) { q('.sm-note').textContent = 'Could not read the ship: ' + e.message; return; }
    if (!d || !d.ok) { q('.sm-sys').textContent = (d && d.error) || 'No system data.'; return; }
    const key = d.system + ':' + d.bodies.length + ':' + d.stations.length;
    const first = !data;
    data = d; polledAt = performance.now();
    if (key !== sysKey) { sysKey = key; build(d); }
    const sysEl = q('.sm-sys');
    sysEl.innerHTML = '';
    const t1 = document.createElement('div'); t1.className = 'm-title'; t1.textContent = d.system; sysEl.append(t1);
    const t2 = document.createElement('div'); t2.className = 'm-seedline';
    const solidN = d.bodies.filter((b) => !['ring', 'barycentre'].includes(b.kind)).length;
    t2.textContent = `${solidN - d.unplaced} bodies placed${d.unplaced ? `, ${d.unplaced} not (what they orbit is unknown)` : ''}, ${d.stations.length} stations known` +
      (d.spansh && d.spansh.ok ? `; orbits from Spansh (${d.spansh.bodies}), the rest from your scans` : d.spansh ? '; Spansh has none, orbits from your scans' : '; looking it up on Spansh');
    sysEl.append(t2);
    if (d.grid) {
      const t3 = document.createElement('div'); t3.className = 'm-seedline';
      t3.textContent = `Grid: centre ${d.grid.centre_kind === 'barycentre' ? 'the barycentre of the main stars' : (d.grid.centre_name || 'the main star')}, cubes of ${fmtLs(d.grid.step_ls)}, ${d.grid.cells} each way to the edge at ${fmtLs(d.grid.edge_ls)}`;
      sysEl.append(t3);
    }
    const tr = q('.sm-trip'); tr.innerHTML = '';
    const rows = [];
    if (d.ship) rows.push(['Ship', gridText(d.ship.x, d.ship.y, d.ship.z) || `x ${fmtLs(d.ship.x)}, y ${fmtLs(d.ship.y)}, z ${fmtLs(d.ship.z)}`], ['Placed by', d.ship.how + (d.ship.error_ls ? `, within ${fmtLs(d.ship.error_ls)}` : '')]);
    if (d.trip && d.trip.ls > 0.01) {
      rows.push(['Destination', `${d.trip.to_name}, ${fmtLs(d.trip.ls)} from the start`]);
      rows.push(['Arrives at', gridText(...d.trip.to) + ' (where it will be when the ship gets there)']);
      if (d.trip.path) rows.push(['Path', `${d.trip.path.length} grid points, straight from the start`]);
      const L = d.trip.live;
      if (L) {
        rows.push(['Course', `${gridText(...L.from)} to ${gridText(...L.to)}`]);
        rows.push(['Line', `${fmtLs(L.ls)}, arrives in about ${Math.round(L.eta_s / 60)} min; redrawn as the ship and ${d.trip.to_name} move`]);
        if (L.off_line_deg !== undefined) rows.push(['Heading', `${L.off_line_deg.toFixed(1)}° off the line${d.ship && d.ship.heading_err_deg != null ? ` (±${d.ship.heading_err_deg.toFixed(2)}°)` : ''}, closing at ${fmtLs(L.closing_ls_s)} a second`]);
        else rows.push(['Heading', 'one more fix while flying straight gives the heading']);
      }
      if (!L && d.trip.progress !== null && d.trip.progress !== undefined) rows.push(['Progress', `${Math.round(d.trip.progress * 100)}%${d.trip.planned ? ' (not left yet)' : ''}`]);
    } else rows.push(['Destination', d.trip ? `at ${d.trip.to_name}` : 'none locked']);
    for (const [k, v] of rows) {
      const r = document.createElement('div'); r.className = 'kv';
      const a = document.createElement('span'); a.className = 'k'; a.textContent = k;
      const b = document.createElement('span'); b.className = 'v'; b.textContent = v;
      r.append(a, b); tr.append(r);
    }
    q('.sm-note').textContent = d.ship && d.ship.estimated
      ? 'In supercruise the game writes no position, so the ship is drawn along the line by time.'
      : 'Positions from each body\'s orbit in the journal scans.';
    if (first) {
      // Start on the ship, far enough out to see the whole trip (or the bodies around it when docked).
      const s = shipNow();
      const c = d.trip && d.trip.ls > 0.01 ? toV(...d.trip.from).add(toV(...d.trip.to)).multiplyScalar(0.5)
        : s ? toV(s.x, s.y, s.z) : new THREE.Vector3();
      const span = d.trip && d.trip.ls > 0.01 ? d.trip.ls * 0.9 : 40;
      controls.target.copy(c); camera.position.copy(c).add(new THREE.Vector3(0, span / U, span / U));
    }
    dirty = true;
  }

  // ---- loop
  function resize() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); dirty = true;
  }
  const ro = new ResizeObserver(resize); ro.observe(canvas);
  function frame() {
    if (!alive) return;
    requestAnimationFrame(frame);
    if (!root.isConnected || !canvas.clientWidth) return;
    stepFlight();
    controls.update();
    updateFine();
    const s = placeShip();
    renderer.render(scene, camera);
    drawLabels(s);
    dirty = false;
  }
  resize(); frame(); poll();
  const timer = setInterval(() => { if (root.offsetParent !== null) poll(); }, POLL_MS);
  return { stop() { alive = false; clearInterval(timer); ro.disconnect(); renderer.dispose(); }, poll, state: () => ({ data, ship: shipNow() }) };
}
