// Hosted (static) copy only: answers the pages' /api/... calls without the Python server.
// - Data endpoints read JSON files exported by export_static.py into /data/.
// - The Gaussian-process surrogate runs here in JavaScript, from the fitted model's own numbers
//   (training inputs, weights, Cholesky factor and kernel hyperparameters), so it gives the same
//   mean and uncertainty as scikit-learn.
// - Physics runs cannot happen in a browser: they snap to the nearest of a grid of PyBaMM runs
//   done in advance, and say so in a small note.

const cache = {};
const get = (url) => (cache[url] ||= fetch(url).then(async r => {
  if (!r.ok) { delete cache[url]; throw new Error(r.status === 404 ? 'not found in the hosted copy' : r.statusText) }
  return r.json();
}));

export async function api(path, opts = {}) {
  const u = new URL(path, location.origin), p = u.pathname, q = u.searchParams;
  const body = opts.body ? JSON.parse(opts.body) : null;
  let m;
  if (p === '/api/summary' || p === '/api/stations' || p === '/api/line' || p === '/api/queries' || p === '/api/meta') return get(`/data/${p.slice(5)}.json`);
  if (p === '/api/cells') { const c = await get('/data/cells.json'); const r = q.get('roll_id'); return r ? c.filter(x => x.anode_roll === r) : c }
  if ((m = p.match(/^\/api\/cell\/(.+)$/))) return get(`/data/cell/${encodeURIComponent(safe(m[1]))}.json`).catch(() => { throw new Error('no such cell') });
  if ((m = p.match(/^\/api\/trace\/(.+)$/))) return get(`/data/trace/${encodeURIComponent(safe(m[1]))}.json`).catch(() => { throw new Error('no such cell') });
  if ((m = p.match(/^\/api\/query\/(\w+)$/))) return get(`/data/query/${m[1]}.json`);
  if ((m = p.match(/^\/api\/rollmap\/(.+)$/))) return get(`/data/rollmap/${safe(m[1])}_${q.get('field') === 'porosity' ? 'porosity' : 'loading_ratio'}.json`);
  if (p === '/api/surrogate') return surrogatePoint(+q.get('loading_ratio'), +q.get('porosity'), +q.get('fc_c_rate'));
  if (p === '/api/surrogate/grid') return surrogateGrid(q.get('output'), +q.get('fc_c_rate'), +(q.get('n') || 36));
  if (p === '/api/physics') return physics(body);
  if (p === '/api/physics/fields') return fields(body);
  throw new Error('not available in the hosted copy');
}
const safe = s => decodeURIComponent(s).replace(/[^A-Za-z0-9_.-]/g, '');

// ---- Gaussian-process surrogate -------------------------------------------------------------------
let GP = null;
async function gp() {
  if (GP) return GP;
  const [meta, buf] = await Promise.all([get('/data/gp.json'), fetch('/data/gp.bin').then(r => r.arrayBuffer())]);
  const f = new Float64Array(buf), models = {};
  for (const [k, o] of Object.entries(meta.models)) models[k] = { ...o, X: f.subarray(o.x_at, o.x_at + o.n * 3), alpha: f.subarray(o.a_at, o.a_at + o.n), L: f.subarray(o.l_at, o.l_at + o.n * (o.n + 1) / 2) };
  return (GP = { ...meta, models });
}
// Mean and standard deviation of one output at many points (raw inputs, not normalised).
function predict(G, out, pts, wantSd = true) {
  const M = G.models[out], n = M.n, X = M.X, ls = M.ls, k = new Float64Array(n), v = new Float64Array(n);
  const mean = new Float64Array(pts.length), sd = new Float64Array(pts.length);
  for (let t = 0; t < pts.length; t++) {
    const z = pts[t].map((x, d) => (x - G.x_lo[d]) / G.x_span[d]);
    let mu = 0;
    for (let i = 0; i < n; i++) {
      let s = 0; for (let d = 0; d < 3; d++) { const e = (z[d] - X[i * 3 + d]) / ls[d]; s += e * e }
      k[i] = M.c * Math.exp(-0.5 * s); mu += k[i] * M.alpha[i];
    }
    mean[t] = mu * M.y_sd + M.y_mu;
    if (wantSd) { // forward substitution v = L^-1 k on the packed lower triangle; var = c + noise - v.v
      let vv = 0, row = 0;
      for (let i = 0; i < n; i++) { let s = k[i]; for (let j = 0; j < i; j++) s -= M.L[row + j] * v[j]; v[i] = s / M.L[row + i]; vv += v[i] * v[i]; row += i + 1 }
      sd[t] = Math.sqrt(Math.max(0, M.c + M.w - vv)) * M.y_sd;
    }
  }
  return { mean, sd };
}
const r5 = x => Math.round(x * 1e5) / 1e5, r4 = x => Math.round(x * 1e4) / 1e4;
async function surrogatePoint(l, p, c) {
  const G = await gp(), o = {};
  for (const k of G.outputs) { const r = predict(G, k, [[l, p, c]]); o[k] = { mean: r5(r.mean[0]), sd: r5(r.sd[0]) } }
  return o;
}
async function surrogateGrid(out, c, n) {
  const G = await gp(); if (!G.models[out]) throw new Error('unknown output');
  n = Math.max(8, Math.min(n || 36, 60));
  const lin = ([a, b]) => Array.from({ length: n }, (_, i) => a + (b - a) * i / (n - 1));
  const L = lin(G.bounds.loading_ratio), P = lin(G.bounds.porosity), pts = [];
  for (const l of L) for (const p of P) pts.push([l, p, c]);
  const r = predict(G, out, pts), M = [], S = [];
  for (let i = 0; i < n; i++) { M.push(Array.from(r.mean.subarray(i * n, i * n + n), r4)); S.push(Array.from(r.sd.subarray(i * n, i * n + n), r4)) }
  return { loading: L.map(r4), porosity: P.map(r4), mean: M, sd: S, train: G.train.filter(t => Math.abs(t[2] - c) < 0.1).map(t => ({ l: t[0], p: t[1] })) };
}

// ---- physics: nearest pre-computed run ------------------------------------------------------------
function nearest(index, want) {
  let best = null, bd = Infinity;
  for (const e of index.runs) { let d = 0; index.keys.forEach((k, i) => { const x = typeof want[k] === 'string' ? (want[k] === e.v[i] ? 0 : 1e9) : (want[k] - e.v[i]) / index.span[i]; d += x * x }); if (d < bd) { bd = d; best = e } }
  return best;
}
async function physics(b) {
  const idx = await get('/data/physics/index.json'), e = nearest(idx, b), r = await get(`/data/physics/${e.f}`);
  note(`Hosted copy: physics runs were done in advance. Showing the nearest run: loading ${e.v[0].toFixed(3)}, porosity ${e.v[1].toFixed(3)}, ${e.v[2].toFixed(2)}C, weld contact ${e.v[3].toFixed(1)} mΩ. Its surrogate comparison is at those same inputs.`);
  return r;
}
async function fields(b) {
  const idx = await get('/data/fields/index.json'), e = nearest(idx, { mode: b.mode, c_rate: b.c_rate, loading_ratio: b.loading_ratio, porosity: b.porosity }), r = await get(`/data/fields/${e.f}`);
  const same = Math.abs(e.v[1] - b.c_rate) < 0.02 && Math.abs(e.v[2] - b.loading_ratio) < 0.002 && Math.abs(e.v[3] - b.porosity) < 0.002;
  if (!same) note(`Hosted copy: physics runs were done in advance. Showing the nearest run: ${e.v[1]}C, loading ${e.v[2].toFixed(3)}, porosity ${e.v[3].toFixed(3)}.`);
  return r;
}

// ---- small dismissable note -----------------------------------------------------------------------
function note(text) {
  let el = document.getElementById('static-note');
  if (!el) {
    el = document.createElement('div'); el.id = 'static-note'; el.setAttribute('role', 'status');
    el.style.cssText = 'position:fixed;right:16px;bottom:16px;max-width:min(420px,calc(100vw - 32px));z-index:50;padding:10px 34px 10px 14px;border-radius:10px;font:13.5px/1.45 Inter,system-ui,sans-serif;background:#1d2733;color:#eef2f6;box-shadow:0 6px 24px rgba(0,0,0,.3)';
    const x = document.createElement('button'); x.textContent = '×'; x.setAttribute('aria-label', 'Dismiss');
    x.style.cssText = 'position:absolute;top:4px;right:6px;border:0;background:none;color:inherit;font-size:18px;cursor:pointer';
    x.onclick = () => el.remove(); el.append(document.createElement('span'), x); document.body.append(el);
  }
  el.firstChild.textContent = text; clearTimeout(el._t); el._t = setTimeout(() => el.remove(), 12000);
}
