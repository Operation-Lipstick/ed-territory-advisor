// Smooth territory surfaces for the map, built off the page's thread.
//
// Every controlled system adds a soft blob to a 3D field for its owner (a
// power, or our faction or the target): k = (1 - (d/R)^2)^3 within R. The
// surface is where the summed field crosses a threshold, so neighbouring
// systems of the same owner melt into one rounded region and a lone system
// becomes a 15 ly bubble. The surface is extracted per 100 ly chunk with
// surface nets (one vertex per grid cube, placed at the average of its edge
// crossings), and normals come from the field's gradient, so there are no
// facets and no seams between chunks.
//
// Each chunk is built twice: fine (4 ly grid) for close views and coarse
// (10 ly grid) for far ones. The page keeps one mesh per chunk, so chunks off
// screen are culled and far chunks draw the coarse mesh.
//
// Input:  { id, groups: [{ key, pos: Float32Array(3n, Elite x y z), inf, run, age: Float32Array(n) }] }
// Output: one message per group { id, key, ms, chunks: [{ c: [cx, cy, cz], fine, coarse }] } where fine and
//         coarse are { pos, nrm, inf, run, age, idx } in world space (x, y, -z) (coarse may be null),
//         then { id, done: true }.
'use strict';

const CH = 100;                    // ly per chunk side
const R = 24;                      // ly reach of one system's blob
const R2 = R * R;
const LONE = 15;                   // ly radius of a lone system's bubble
const T = Math.pow(1 - (LONE * LONE) / R2, 3);
const PAD = 2;                     // extra samples around a chunk for neighbour cubes and gradients

const LEVELS = [4, 10].map((cell) => {
  const NC = CH / cell, NS = NC + 1 + 2 * PAD, NS3 = NS * NS * NS;
  return {
    cell, NC, NS, NS2: NS * NS, F: new Float32Array(NS3), WI: new Float32Array(NS3), WR: new Float32Array(NS3),
    WA: new Float32Array(NS3), VID: new Int32Array(NS3),
  };
});
// Cube corner offsets and the 12 cube edges as corner pairs.
const CORNER = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1]];
const EDGES = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
const ck = (x, y, z) => `${x},${y},${z}`;

// Systems by home chunk, and every chunk a blob reaches.
function chunksOf(g) {
  const n = g.inf.length, P = g.pos;
  const home = new Map(), active = new Map();
  for (let s = 0; s < n; s++) {
    const x = P[s * 3], y = P[s * 3 + 1], z = P[s * 3 + 2];
    const hk = ck(Math.floor(x / CH), Math.floor(y / CH), Math.floor(z / CH));
    if (!home.has(hk)) home.set(hk, []);
    home.get(hk).push(s);
    for (let cx = Math.floor((x - R) / CH); cx <= Math.floor((x + R) / CH); cx++)
      for (let cy = Math.floor((y - R) / CH); cy <= Math.floor((y + R) / CH); cy++)
        for (let cz = Math.floor((z - R) / CH); cz <= Math.floor((z + R) / CH); cz++)
          active.set(ck(cx, cy, cz), [cx, cy, cz]);
  }
  return { home, active: [...active.values()] };
}

// The surface of one chunk at one detail level, or null when it has none.
function buildChunk(g, L, home, cx, cy, cz) {
  const { cell: CELL, NC, NS, NS2, F, WI, WR, WA, VID } = L;
  const at = (i, j, k) => i + j * NS + k * NS2;
  const P = g.pos;
  const ox = cx * CH - PAD * CELL, oy = cy * CH - PAD * CELL, oz = cz * CH - PAD * CELL;
  F.fill(0); WI.fill(0); WR.fill(0); WA.fill(0);
  let any = false;
  for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) for (let dz = -1; dz <= 1; dz++) {
    const list = home.get(ck(cx + dx, cy + dy, cz + dz));
    if (!list) continue;
    for (const s of list) {
      const x = P[s * 3], y = P[s * 3 + 1], z = P[s * 3 + 2];
      const i0 = Math.max(0, Math.ceil((x - R - ox) / CELL)), i1 = Math.min(NS - 1, Math.floor((x + R - ox) / CELL));
      const j0 = Math.max(0, Math.ceil((y - R - oy) / CELL)), j1 = Math.min(NS - 1, Math.floor((y + R - oy) / CELL));
      const k0 = Math.max(0, Math.ceil((z - R - oz) / CELL)), k1 = Math.min(NS - 1, Math.floor((z + R - oz) / CELL));
      if (i0 > i1 || j0 > j1 || k0 > k1) continue;
      const si = g.inf[s], sr = g.run[s], sa = g.age[s];
      for (let k = k0; k <= k1; k++) {
        const ez = oz + k * CELL - z, ez2 = ez * ez;
        for (let j = j0; j <= j1; j++) {
          const ey = oy + j * CELL - y, eyz = ey * ey + ez2;
          if (eyz >= R2) continue;
          for (let i = i0; i <= i1; i++) {
            const ex = ox + i * CELL - x, d2 = ex * ex + eyz;
            if (d2 >= R2) continue;
            const q = 1 - d2 / R2, w = q * q * q, c = at(i, j, k);
            F[c] += w; WI[c] += w * si; WR[c] += w * sr; WA[c] += w * sa;
            any = true;
          }
        }
      }
    }
  }
  if (!any) return null;
  const grad = (i, j, k, out) => {
    // Central differences; callers stay at least one sample inside the padded grid.
    out[0] = F[at(i + 1, j, k)] - F[at(i - 1, j, k)];
    out[1] = F[at(i, j + 1, k)] - F[at(i, j - 1, k)];
    out[2] = F[at(i, j, k + 1)] - F[at(i, j, k - 1)];
  };
  const pos = [], nrm = [], inf = [], run = [], age = [], idx = [];
  const g0 = [0, 0, 0], g1 = [0, 0, 0];
  // Vertices: every cube the chunk's owned edges touch, with mixed corners.
  const c0 = PAD - 1, c1 = PAD + NC - 1;
  for (let k = c0; k <= c1; k++) for (let j = c0; j <= c1; j++) for (let i = c0; i <= c1; i++) {
    const id = at(i, j, k);
    VID[id] = -1;
    let mask = 0;
    for (let c = 0; c < 8; c++) if (F[at(i + CORNER[c][0], j + CORNER[c][1], k + CORNER[c][2])] >= T) mask |= 1 << c;
    if (mask === 0 || mask === 255) continue;
    let px = 0, py = 0, pz = 0, nx = 0, ny = 0, nz = 0, vi = 0, vr = 0, va = 0, cnt = 0;
    for (const [a, b] of EDGES) {
      const ia = (mask >> a) & 1, ib = (mask >> b) & 1;
      if (ia === ib) continue;
      const A = CORNER[a], B = CORNER[b];
      const ca = at(i + A[0], j + A[1], k + A[2]), cb = at(i + B[0], j + B[1], k + B[2]);
      const fa = F[ca], fb = F[cb];
      const t = (T - fa) / (fb - fa);
      px += A[0] + (B[0] - A[0]) * t; py += A[1] + (B[1] - A[1]) * t; pz += A[2] + (B[2] - A[2]) * t;
      grad(i + A[0], j + A[1], k + A[2], g0); grad(i + B[0], j + B[1], k + B[2], g1);
      nx += g0[0] + (g1[0] - g0[0]) * t; ny += g0[1] + (g1[1] - g0[1]) * t; nz += g0[2] + (g1[2] - g0[2]) * t;
      const wa = fa > 1e-9 ? 1 / fa : 0, wb = fb > 1e-9 ? 1 / fb : 0;
      vi += WI[ca] * wa + (WI[cb] * wb - WI[ca] * wa) * t;
      vr += WR[ca] * wa + (WR[cb] * wb - WR[ca] * wa) * t;
      va += WA[ca] * wa + (WA[cb] * wb - WA[ca] * wa) * t;
      cnt++;
    }
    const x = ox + (i + px / cnt) * CELL, y = oy + (j + py / cnt) * CELL, z = oz + (k + pz / cnt) * CELL;
    const l = Math.hypot(nx, ny, nz) || 1;
    VID[id] = pos.length / 3;
    pos.push(x, y, -z);
    nrm.push(-nx / l, -ny / l, nz / l);        // the field grows inward, so the outward normal is minus the gradient
    inf.push(vi / cnt); run.push(vr / cnt); age.push(va / cnt);
  }
  const quad = (a, b, c, d, flip) => {
    const va = VID[a], vb = VID[b], vc = VID[c], vd = VID[d];
    if (va < 0 || vb < 0 || vc < 0 || vd < 0) return;
    if (flip) idx.push(va, vb, vc, va, vc, vd); else idx.push(va, vc, vb, va, vd, vc);
  };
  // Faces: one quad per owned grid edge whose ends straddle the surface.
  const e0 = PAD, e1 = PAD + NC - 1;
  for (let k = e0; k <= e1; k++) for (let j = e0; j <= e1; j++) for (let i = e0; i <= e1; i++) {
    const inside = F[at(i, j, k)] >= T;
    if ((F[at(i + 1, j, k)] >= T) !== inside) quad(at(i, j - 1, k - 1), at(i, j, k - 1), at(i, j, k), at(i, j - 1, k), inside);
    if ((F[at(i, j + 1, k)] >= T) !== inside) quad(at(i - 1, j, k - 1), at(i - 1, j, k), at(i, j, k), at(i, j, k - 1), inside);
    if ((F[at(i, j, k + 1)] >= T) !== inside) quad(at(i - 1, j - 1, k), at(i, j - 1, k), at(i, j, k), at(i - 1, j, k), inside);
  }
  if (!idx.length) return null;
  const nv = pos.length / 3;
  return {
    pos: new Float32Array(pos), nrm: new Float32Array(nrm), inf: new Float32Array(inf),
    run: new Float32Array(run), age: new Float32Array(age), idx: nv > 65535 ? new Uint32Array(idx) : new Uint16Array(idx),
  };
}

const buffers = (m) => [m.pos.buffer, m.nrm.buffer, m.inf.buffer, m.run.buffer, m.age.buffer, m.idx.buffer];

self.onmessage = (ev) => {
  const { id, groups } = ev.data || {};
  if (!Array.isArray(groups)) return;
  for (const g of groups) {
    const t0 = Date.now();
    const { home, active } = chunksOf(g);
    const chunks = [], transfer = [];
    for (const [cx, cy, cz] of active) {
      const fine = buildChunk(g, LEVELS[0], home, cx, cy, cz);
      if (!fine) continue;
      const coarse = buildChunk(g, LEVELS[1], home, cx, cy, cz);
      chunks.push({ c: [cx, cy, cz], fine, coarse });
      transfer.push(...buffers(fine));
      if (coarse) transfer.push(...buffers(coarse));
    }
    self.postMessage({ id, key: g.key, ms: Date.now() - t0, chunks }, transfer);
  }
  self.postMessage({ id, done: true });
};
