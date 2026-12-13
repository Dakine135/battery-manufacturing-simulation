/* Battery Thread glossary: one list of terms shared by the overview (docs/overview) and the app pages.
   On the overview it fills #gloss and turns the first use of each term in every section into a link to its entry.
   On the app pages it marks the first use of each term on the page, including text the page renders later.
   Hovering or focusing a marked term shows its definition. */
(function () {
// Listed in matching order: a term whose words start another term's (anode / anode overhang, plating / plating
// margin) comes after it. `re` is a regex source with no capturing groups; the glossary shows them sorted.
const G=[
 {n:'Active learning',re:'active learning',d:'Choosing the next expensive physics run where the surrogate is least sure, so each run teaches it the most.'},
 {n:'Active material',re:'active materials?',d:'The part of an electrode that stores lithium: graphite (anode) or a metal oxide such as NMC811 (cathode).'},
 {n:'Anode overhang',re:'(?:anode )?overhang',d:'How far the anode extends past the cathode at the edges, typically ~0.5 mm. Too little invites plating at the edge. Measured here by CT.'},
 {n:'Anode potential',re:'anode(?: surface)?(?:’s|\'s)?(?: local)? potential',d:'The voltage at the anode surface, measured against lithium metal. If it drops below 0 V while charging, lithium comes out as metal instead of going into the graphite.'},
 {n:'Plating margin',re:'plating margin',d:'The lowest anode potential the physics model predicts during the fast-charge check. Above 0 mV is safe; below 0 mV lithium can plate.'},
 {n:'Lithium plating',re:'(?:lithium )?plating',d:'Lithium depositing as metal on the anode surface instead of entering it. It loses capacity and can grow into internal shorts. Fast charging, cold and dense electrodes all make it more likely.'},
 {n:'Solid electrolyte interphase (SEI)',re:'SEI|solid electrolyte interphase',d:'A thin film that grows on the anode during formation. It protects the anode from the electrolyte, but uses up some lithium for good.'},
 {n:'Anode / cathode',re:'anodes?|cathodes?',d:'The negative / positive electrode. Charging moves lithium into the anode (graphite here); discharging moves it back to the cathode (NMC811 here).'},
 {n:'Electrode',re:'electrodes?',d:'A metal foil (copper for the anode, aluminium for the cathode) coated on both sides with a thin porous layer of active material, binder and conductive carbon.'},
 {n:'Electrolyte',re:'electrolytes?',d:'The liquid, a lithium salt dissolved in organic solvents, that fills the pores and separator and carries lithium ions between the electrodes.'},
 {n:'Separator',re:'separators?',d:'A thin porous plastic film between anode and cathode. It keeps them from touching while letting ions through.'},
 {n:'Slurry',re:'slurr(?:y|ies)',d:'The wet paste of active material, binder, conductive carbon and solvent that is mixed in batches and coated onto foil.'},
 {n:'Slot-die coating',re:'slot-die(?: coat(?:ing|ers?))?',d:'Pumping slurry through a precise slot onto moving foil. Edges tend to come out slightly heavy.'},
 {n:'Calendering',re:'calender(?:ing|ed|s)?',d:'Pressing the dried coating between two heavy steel rollers to a set thickness, which compacts it to a target porosity. The word comes from paper and textile mills. With a fixed gap between the rollers, every part of the web comes out at nearly the same thickness, so places that were coated heavier come out denser (lower porosity). A pressure-controlled calender would keep density even and let thickness vary instead.'},
 {n:'Cross-web / machine direction',re:'cross-web|machine direction',d:'Across the roll width / along its length.'},
 {n:'Web',re:'webs?',d:'The continuous sheet of coated foil as it runs through coating, drying and calendering, before it is slit into lanes.'},
 {n:'Drive side / operator side',re:'drive[- ]side|operator[- ]side',d:'The two edges of the web, named for the side of the machine with the motors and the side the operator works from. In this simulation the drive-side edge is the heavier one.'},
 {n:'Edge trim',re:'edge trim(?:med)?',d:'A strip cut off each web edge and scrapped at slitting (15 mm a side here), because the coating is least even there.'},
 {n:'Slitting',re:'slit(?:ting|ter|s)?',d:'Cutting the wide coated web lengthwise into narrow lanes.'},
 {n:'Lane',re:'lanes?',d:'One of the eight narrow strips the web is slit into, each as wide as one cell’s electrode is tall (65 mm). Lane 8 sits on the heavy drive-side edge.'},
 {n:'Strip',re:'strips?',d:'A length of one lane cut to make one cell’s electrode (1.58 m here).'},
 {n:'Jellyroll',re:'jelly ?rolls?',d:'Anode, separator and cathode strips wound together into a tight spiral. In a cylindrical cell it goes into a round can.'},
 {n:'Winding',re:'winding|wound',d:'Rolling the anode, separator and cathode strips into a jellyroll.'},
 {n:'21700',re:'21700',d:'A cylindrical cell 21 mm across and 70 mm tall. The physics parameters here come from a published study of one (Chen et al. 2020, an LG M50 cell).'},
 {n:'Tab weld',re:'tab[- ]weld(?:s|ing)?|weld stations?',d:'The weld joining a metal tab on the electrode to the cell’s terminal. A poor weld adds resistance. Here weld station W-3 slowly drifts.'},
 {n:'Encoder',re:'encoders?',d:'A sensor on a roller that counts turns, giving position along the web so time-stamped readings can be mapped to meters.'},
 {n:'Excursion',re:'excursions?',d:'A short stretch where a process leaves its normal range. Here a coating-weight dip mid-roll on roll A-003 makes cells with too little anode.'},
 {n:'Mass loading',re:'(?:mass )?loading|coating weight',d:'Grams (or mAh) of active material per square centimeter of electrode. Also called coating weight.'},
 {n:'Porosity',re:'porosity',d:'Fraction of the coating volume that is pore space filled with electrolyte. Written ε.'},
 {n:'Tortuosity',re:'tortuosity',d:'How winding the ion paths through the pores are, relative to a straight line.'},
 {n:'N/P ratio',re:'N/P(?: ratio)?',d:'Negative-to-positive capacity ratio, usually ~1.05–1.2, so the anode can always take the cathode’s lithium.'},
 {n:'NMC811',re:'NMC ?811|NMC',d:'A cathode material: lithium nickel manganese cobalt oxide, in an 8 : 1 : 1 ratio of those metals. High energy; used in the cell this model is based on.'},
 {n:'C-rate',re:'C-rate',d:'Current relative to capacity. 1C empties the cell in an hour; 3C in 20 minutes.'},
 {n:'Formation',re:'formation',d:'The first slow charges after assembly, which grow the protective SEI film on the anode.'},
 {n:'CT (X-ray computed tomography)',re:'CT',d:'X-ray scans that image the inside of a finished cell without opening it. Used here to measure anode overhang.'},
 {n:'End-of-line test (EOL)',re:'end-of-line(?: tests?)?|EOL',d:'The last electrical test each finished cell gets (here capacity and DCIR) before it ships or is scrapped.'},
 {n:'DCIR',re:'DCIR',d:'DC internal resistance: the voltage drop during a short current pulse, divided by the current.'},
 {n:'DFN / P2D',re:'DFN|P2D|Doyle–Fuller–Newman',d:'Doyle–Fuller–Newman model, the standard “pseudo-two-dimensional” lithium-ion physics model.'},
 {n:'SPMe',re:'SPMe',d:'Single particle model with electrolyte: a faster, simpler physics model than DFN that cannot resolve position through the electrode as well.'},
 {n:'PyBaMM',re:'PyBaMM',d:'Python Battery Mathematical Modelling: an open-source library that solves lithium-ion physics models such as DFN and SPMe.'},
 {n:'Guard band',re:'guard band',d:'The line the plating check uses: −10 mV rather than 0 mV, because in this model even a nominal cell dips to about −6 mV right at the end of the fast charge. Cells predicted below it are flagged.'},
 {n:'Virtual sensor',re:'virtual sensors?',d:'A model’s prediction used in place of a measurement nobody can take on the line, such as plating risk.'},
 {n:'Surrogate',re:'surrogates?',d:'A fast model trained to imitate a slow one.'},
 {n:'Gaussian process',re:'Gaussian process(?:es)?|GPs?',d:'A regression model that predicts a mean and an uncertainty, strong with small datasets.'},
 {n:'Residual / model discrepancy',re:'(?:model )?discrepancy|residuals?',d:'The difference between what was measured and what the model predicted.'},
 {n:'Grey-box / hybrid model',re:'grey-box|hybrid model',d:'A physics model with a data-driven correction on top.'},
 {n:'Golden window',re:'golden window',d:'The first 30 % of production, assumed healthy. The calibration is fitted on it and the control limits are set from it.'},
 {n:'EWMA chart',re:'EWMA(?: control)?(?: charts?)?',d:'Exponentially weighted moving average control chart: a running average that forgets slowly, so a small steady drift crosses its limit sooner than single points would.'},
 {n:'Control limit',re:'control limits?',d:'The line on a control chart that marks more than ordinary variation. Here 3 standard deviations, set from the golden window.'},
 {n:'Confounder',re:'confounders?',d:'A hidden factor that affects two things at once, so they look related when neither causes the other.'},
 {n:'Digital thread',re:'digital thread',d:'The linked record of a product from raw material to test, so any result can be traced to its causes.'},
 {n:'Graph database',re:'graph database|Neo4j',d:'A database that stores things as nodes and the links between them as relationships, so multi-hop questions (“which roll did this cell come from?”) are one query. Neo4j here.'},
 {n:'Cypher',re:'Cypher',d:'Neo4j’s query language: you write the pattern of nodes and arrows you are looking for.'},
 {n:'Ontology',re:'ontolog(?:y|ies)',d:'A shared, formal vocabulary of what things are and how they relate.'},
 {n:'BattINFO',re:'BattINFO',d:'An open ontology for describing batteries, their materials and their tests the same way across organizations.'},
 {n:'Parquet',re:'parquet',d:'A column-based file format for large tables. The roll maps and cell data are stored in it.'},
 {n:'Capacity',re:'capacity',d:'The charge a cell delivers in one full discharge, in amp-hours (Ah). Spec here: at least 4.65 Ah.'},
 {n:'Contact resistance',re:'contact resistance',d:'Extra resistance where a tab is welded. The physics model assumes perfect welds (zero); the simulated factory adds it, and it drifts on weld station W-3.'},
 {n:'Roll map',re:'roll maps?',d:'The coating weight and porosity measured at every point of a roll: a grid 0.5 m along by 5 mm across.'},
];
G.forEach(t => t.id = 'g-' + t.n.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''));
const esc = s => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const RX = new RegExp(G.map(t => `(?<![\\w-])(${t.re})(?![\\w-])`).join('|'), 'gi');
const SKIP = 'a,code,pre,h1,h2,h3,svg,canvas,script,style,button,label,select,option,textarea,summary,dt,.tag,.copy,.chip,.top,.hud,.labels,#labels,#static-note,.static-banner,.term,[data-noterm]';

document.head.insertAdjacentHTML('beforeend', `<style>
.term{color:inherit;text-decoration:underline dotted color-mix(in srgb,var(--cu,#b5541f) 75%,transparent);text-decoration-thickness:1.5px;text-underline-offset:3px;cursor:help}
.term:hover,.term:focus-visible{color:var(--cu,#b5541f)}
#bt-tip{position:fixed;z-index:50;max-width:min(360px,calc(100vw - 24px));background:#1b1e24;color:#e3e5ea;font:14px/1.45 Inter,system-ui,sans-serif;padding:10px 12px;border-radius:8px;box-shadow:0 6px 24px rgb(0 0 0/.28);pointer-events:none;opacity:0;transition:opacity .12s;left:0;top:0}
#bt-tip.on{opacity:1}
#bt-tip b{display:block;color:#e08a52;font:600 15px "Space Grotesk",Inter,sans-serif;margin-bottom:2px}
@media print{.term{text-decoration:none;color:inherit}#bt-tip{display:none}}
</style>`);

// Wrap matches in the text under `root`. `used` maps a term to the element marking it, so each term is marked once.
function mark(root, used, make) {
  const nodes = [], fresh = new Set(); // fresh: marked in this pass, not yet in the document
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => n.parentElement.closest(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  while (w.nextNode()) nodes.push(w.currentNode);
  for (const node of nodes) {
    const s = node.nodeValue; let m, last = 0; const frag = document.createDocumentFragment(); RX.lastIndex = 0;
    while ((m = RX.exec(s))) {
      const i = m.slice(1).findIndex(x => x !== undefined), t = G[i];
      if (fresh.has(t) || used.get(t)?.isConnected) continue;
      fresh.add(t);
      frag.append(s.slice(last, m.index));
      const el = make(t); el.className = 'term'; el.textContent = m[0]; el.dataset.g = i;
      frag.append(el); used.set(t, el); last = m.index + m[0].length;
    }
    if (last) { frag.append(s.slice(last)); node.replaceWith(frag) }
  }
}

function tooltip() {
  const tip = document.createElement('div'); tip.id = 'bt-tip'; tip.setAttribute('role', 'tooltip'); document.body.append(tip);
  let at = null;
  const show = el => {
    const t = G[el.dataset.g]; tip.innerHTML = `<b>${esc(t.n)}</b>${esc(t.d)}`; tip.classList.add('on'); at = el; el.setAttribute('aria-describedby', 'bt-tip');
    const r = el.getBoundingClientRect(), tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = Math.max(12, Math.min(r.left, innerWidth - tw - 12)) + 'px';
    tip.style.top = (r.bottom + 8 + th > innerHeight ? r.top - 8 - th : r.bottom + 8) + 'px';
  };
  const hide = () => { tip.classList.remove('on'); at?.removeAttribute('aria-describedby'); at = null };
  const term = e => e.target.closest?.('.term');
  document.addEventListener('mouseover', e => { const el = term(e); if (el) show(el); else if (at) hide() });
  document.addEventListener('focusin', e => { const el = term(e); if (el) show(el); else hide() });
  document.addEventListener('focusout', hide);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hide() });
  addEventListener('scroll', hide, { passive: true, capture: true });
  // Overview links jump to the entry; app-page terms toggle the definition on tap (touch screens have no hover).
  document.addEventListener('click', e => { const el = term(e); if (!el) return; if (el.tagName === 'A') hide(); else if (at === el) hide(); else show(el) });
}

function overview(dl) {
  dl.innerHTML = [...G].sort((a, b) => a.n.localeCompare(b.n, 'en', { numeric: true })).map(t => `<dt id="${t.id}">${esc(t.n)}</dt><dd>${esc(t.d)}</dd>`).join('');
  for (const sec of document.querySelectorAll('main section:not(#glossary):not(#status)'))
    mark(sec, new Map(), t => { const a = document.createElement('a'); a.href = '#' + t.id; return a });
}

function app() {
  const root = document.querySelector('.page') || document.body, used = new Map();
  const make = () => { const s = document.createElement('span'); s.tabIndex = 0; return s };
  mark(root, used, make);
  // Pages render most of their text after loading data, so mark new text too (at most a few times a second).
  const pending = new Set(); let timer = 0;
  const mo = new MutationObserver(recs => {
    for (const r of recs) { const n = r.target.nodeType === 3 ? r.target.parentElement : r.target; if (n) pending.add(n) }
    timer ||= setTimeout(() => {
      timer = 0;
      for (const n of pending) if (n.isConnected && !n.closest(SKIP)) mark(n, used, make);
      pending.clear(); mo.takeRecords(); // drop the records our own edits made
    }, 300);
  });
  mo.observe(root, { childList: true, subtree: true, characterData: true });
}

function init() {
  tooltip();
  const dl = document.getElementById('gloss');
  if (dl) overview(dl); else app();
}
window.BTGlossary = G;
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
