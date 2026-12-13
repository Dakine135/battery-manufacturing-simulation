// Shared helpers for the playground pages. Values from the API are treated as text, never markup.
const $ = (s, r = document) => r.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? '–' : Number(v).toFixed(d);
var STATIC_SITE = false; // export_static.py sets this to true in the hosted copy, which has no Python server
async function api(path, opts) {
  if (STATIC_SITE) return (await import('/static/static-api.js')).api(path, opts);
  const r = await fetch(path, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m } catch (e) { } throw new Error(m) }
  return r.json();
}
function nav(active) {
  const links = [['/', 'Home'], ['/docs-site/overview/index.html', 'Overview'], ['/docs-site/overview/index.html#glossary', 'Glossary'], ['/designer', 'Cell Designer'], ['/factory', 'Factory'], ['/trace', 'Trace'], ['/inside', 'Inside the cell'], ['/xray', 'Cell X-ray'], ['/line', 'Factory line'], ['http://127.0.0.1:7474', 'Neo4j Browser ↗']];
  if (STATIC_SITE) links.pop(); // no Neo4j Browser in the hosted copy
  $('#top').innerHTML = '<b>Battery Thread</b>' + links.map(([h, t]) => `<a href="${h}" class="${h === active ? 'on' : ''}"${h.startsWith('http') ? ' target="_blank" rel="noopener"' : ''}>${t}</a>`).join('');
  if (STATIC_SITE) $('#top').insertAdjacentHTML('afterend', '<div class="static-banner" style="padding:6px 20px;font-size:13px;background:color-mix(in srgb,var(--cu,#b5541f) 14%,transparent)">Hosted copy, with no server behind it: graph queries were run against Neo4j in advance and saved, and physics runs snap to the nearest of a grid solved in advance. The surrogate runs live in your browser. The full live app runs locally.</div>');
  // Hover definitions for battery terms, from the same list as the overview's glossary.
  if (!document.getElementById('bt-glossary')) document.head.append(Object.assign(document.createElement('script'), { id: 'bt-glossary', src: '/docs-site/glossary.js' }));
}
// Resolve a CSS colour variable to rgb(): canvas cannot parse light-dark() expressions.
const _css = {};
function css(name) {
  if (_css[name]) return _css[name];
  const el = document.createElement('span'); el.style.color = `var(${name})`; el.style.display = 'none'; document.body.appendChild(el);
  const v = getComputedStyle(el).color; el.remove(); return (_css[name] = v);
}
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { for (const k in _css) delete _css[k] });
// Diverging/sequential colour ramp: t in [0,1]
function ramp(t, stops = [[43, 76, 126], [143, 177, 217], [240, 217, 181], [200, 16, 46]]) {
  t = Math.max(0, Math.min(1, t)); const k = Math.min(stops.length - 2, Math.floor(t * (stops.length - 1))); const f = t * (stops.length - 1) - k;
  const a = stops[k], b = stops[k + 1]; return `rgb(${a.map((c, i) => Math.round(c + (b[i] - c) * f)).join(',')})`;
}
// Simple line chart into an <svg>. series: [{x:[], y:[], color, width, dash, label}]
function lineChart(svg, series, o = {}) {
  const W = svg.clientWidth || 600, H = o.height || 240; svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.style.height = H + 'px';
  const m = { l: 52, r: o.right ?? 16, t: 14, b: 34 };
  const xs = series.flatMap(s => s.x), ys = series.flatMap(s => s.y).concat(o.hlines ? o.hlines.map(h => h.y) : []);
  let x0 = o.xmin ?? Math.min(...xs), x1 = o.xmax ?? Math.max(...xs), y0 = o.ymin ?? Math.min(...ys), y1 = o.ymax ?? Math.max(...ys);
  if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1 } const pad = (y1 - y0) * 0.08; y0 -= pad; y1 += pad;
  const X = v => m.l + (v - x0) / (x1 - x0 || 1) * (W - m.l - m.r), Y = v => H - m.b - (v - y0) / (y1 - y0) * (H - m.t - m.b);
  const ticks = (a, b, n) => { const st = Math.pow(10, Math.floor(Math.log10((b - a) / n))); const s = [1, 2, 5, 10].map(k => k * st).find(k => (b - a) / k <= n); const out = []; for (let v = Math.ceil(a / s) * s; v <= b + 1e-9; v += s) out.push(+v.toFixed(10)); return out };
  let g = '';
  (o.bands || []).forEach(b => { g += `<rect x="${X(b.x0)}" y="${m.t}" width="${X(b.x1) - X(b.x0)}" height="${H - m.t - m.b}" fill="${b.color}" opacity=".5"/>` });
  ticks(y0, y1, W < 520 ? 4 : 6).forEach(v => { g += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="currentColor" stroke-opacity=".1"/><text x="${m.l - 6}" y="${Y(v) + 4}" text-anchor="end" font-size="12" fill-opacity=".7">${v}</text>` });
  ticks(x0, x1, W < 520 ? 4 : 8).forEach(v => { g += `<text x="${X(v)}" y="${H - m.b + 18}" text-anchor="middle" font-size="12" fill-opacity=".7">${v}</text>` });
  (o.hlines || []).forEach(h => { g += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(h.y)}" y2="${Y(h.y)}" stroke="${h.color}" stroke-dasharray="5 4" stroke-width="1.5"/><text x="${h.left ? m.l + 6 : W - m.r - 4}" y="${Y(h.y) + (h.below ? 15 : -5)}" text-anchor="${h.left ? 'start' : 'end'}" font-size="12" fill="${h.color}">${esc(h.label)}</text>` });
  const cid = 'c' + Math.random().toString(36).slice(2, 8); g += `<clipPath id="${cid}"><rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}"/></clipPath>`;
  series.forEach(s => { const d = s.x.map((v, i) => `${i ? 'L' : 'M'}${X(v).toFixed(1)} ${Y(s.y[i]).toFixed(1)}`).join(''); g += `<path clip-path="url(#${cid})" d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} stroke-linejoin="round"/>` });
  if (o.xlabel) g += `<text x="${W - m.r}" y="${H - 4}" text-anchor="end" font-size="12" fill-opacity=".7">${esc(o.xlabel)}</text>`;
  if (o.ylabel) g += `<text x="${m.l}" y="${m.t - 2}" font-size="12" fill-opacity=".7" dy="-2">${esc(o.ylabel)}</text>`;
  svg.innerHTML = g; return { X, Y };
}
