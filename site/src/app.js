{
'use strict';

// The video on How it works (#how). Empty: "Video coming soon". A YouTube or Loom link, or a link to an
// .mp4 (or .webm, .m4v, .mov) file, puts the video there instead.
const VIDEO_URL = '';

/* ==================================================================================================
   1. CONTENT
   Every figure here is copied from the Edgewise README or its docs, with the source beside it.
   The store itself (items, links, regions, who-can-see, why-not, receipts) is in data/world.json,
   exported with Edgewise's own engine (lanes/ap/tools/export_world.py).
   ================================================================================================== */

const SRC = {
  readme: 'https://github.com/1manideep/edgewise',
  measured: 'https://github.com/1manideep/edgewise#what-it-measured',
  relateRepo: 'https://github.com/1manideep/edgewise#on-relates-own-repository',
  million: 'https://github.com/1manideep/edgewise/blob/main/docs/results.md#at-a-million-items',
  crewDoc: 'https://github.com/1manideep/edgewise/blob/main/docs/crew-org-chart.md',
  ratchet: 'https://github.com/1manideep/edgewise#3-granted-against-used-after-a-run',
};

// At a million items (README section of that name, and docs/results.md)
const MILLION_STORES = [
  { n: '1,000,744', what: 'items in world v2 grown, 939,558 in the crew’s region' },
  { n: '1,321,489', what: 'items in a Stack Exchange dump, 1,195,010 in one region' },
  { n: '1,037,406', what: 'OpenAlex items' },
];
const MILLION_TABLE = [
  ['Keyword search (find), a repeat call, median of 12 questions (OpenAlex)', '72 s', '67 ms'],
  ['The first keyword search in a new process, with the search index saved (OpenAlex / Stack Exchange)', '229 s / 220 s', '50 s / 59 s'],
  ['45 Stack Exchange questions, the slowest', '224 s first time, 196 s after', '2.0 s first time, 0.35 s after'],
  ['Three hub questions on world v2, the slowest, first time', '26 s', '5.3 s'],
  ['Three hub questions on world v2, asked again', '1.2 to 57 s', '5 to 51 ms'],
  ['30 dev questions on world v2, median', '334 ms first time, 317 ms after', '124 ms first time, 4.3 ms after'],
  ['The slowest dev question, bigger than the tile cache', '16.6 s first time, 14.6 s after', '3.1 s first time, 0.11 s after'],
  ['Writing the 1.2M-member Stack Exchange region', 'did not finish in an hour', '397 s; 57 s when nothing changed, 91 s when 1% changed'],
];

// The eight projects of world v2, in the store's own names
const PROJECTS = {
  HLP: 'Help center', IDN: 'Accounts and sign-in', LDR: 'Leadership', LNT: 'Mobile app',
  OPS: 'Platform and deploys', QRY: 'Exports and reports', SRH: 'Search', TLY: 'Billing', people: 'People',
};

// The agents. `scope` names a scope in world.json; the open link has none and reads everything.
// Tools and expiry are from the crew example's import (edgewise crew import, Dec 5 run).
const AGENTS = [
  { id: 'open', name: 'Open link', role: 'The whole world', scope: null, link: '/mcp/open', tools: ['find', 'walk', 'path', 'answer', 'why'],
    note: 'Reads every item, like Relate’s own MCP server.' },
  { id: 'crew', name: 'Scoped link', role: 'The crew’s region', scope: 'v2-crew', link: '/mcp/scoped', tools: ['find', 'walk', 'path', 'answer', 'why', 'brief'],
    note: 'The seven crew projects, every link, never Leadership.' },
  { id: 'mira', name: 'mira', role: 'Product', scope: 'mira', reports: null, tools: ['answer', 'find', 'path', 'walk', 'why'], expires: '2027-01-05' },
  { id: 'quinn', name: 'quinn', role: 'QA', scope: 'quinn', reports: 'mira', tools: ['answer', 'find', 'path', 'walk', 'why'], expires: '2027-01-05' },
  { id: 'scout', name: 'scout', role: 'Contractor', scope: 'scout', reports: 'mira', tools: ['answer', 'find'], expires: '2026-12-13' },
];

// The crew example's own output (examples/crew-org-chart/run.sh, run on a copy of data/demo-v2.rl, Dec 5)
const CAN = [
  { ask: 'crew can mira walk Decision:D-527', verdict: 'mira may call walk on Decision:D-527.', ok: true,
    gate: ['ALLOW', true], node: ['in mira’s region, 2 steps from a start node', true], chart: ['allowed', true] },
  { ask: 'crew can scout walk Project:HLP', verdict: 'scout may not call walk on Project:HLP.', ok: false,
    gate: ['DENY: this grant does not cover that call', false], node: ['in scout’s region, 0 steps from a start node', true], chart: ['refused', false] },
  { ask: 'crew can quinn walk Ticket:LDR-13', verdict: 'quinn may not call walk on Ticket:LDR-13.', ok: false,
    gate: ['ALLOW', true], node: ['outside quinn’s region', false], chart: ['refused', false] },
];
const DRIFT = [
  { role: 'mira', questions: 1, calls: 4, denied: 0, seen: 6, region: 1055, tools: [3, 5], labels: [2, 4], links: [1, 4],
    never: 'tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES' },
  { role: 'quinn', questions: 1, calls: 4, denied: 0, seen: 6, region: 958, tools: [3, 5], labels: [2, 4], links: [1, 4],
    never: 'tools path, why; labels Decision, Project; links DECIDED_IN, DUPLICATES, IN_PROJECT' },
  { role: 'scout', questions: 1, calls: 2, denied: 1, seen: 5, region: 46, tools: [2, 2], labels: [1, 2], links: [0, 1],
    never: 'labels Project; links IN_PROJECT' },
];
const RATCHET = [
  { role: 'mira', now: 1055, next: 347, changes: [['drop', 'Stop following SUPERSEDES, in and out'], ['keep', 'Start only from Project:TLY'], ['drop', 'Depth 3 to 2']] },
  { role: 'quinn', now: 958, next: 416, changes: [['drop', 'Drop the label Decision'], ['drop', 'Stop following DECIDED_IN (in), DUPLICATES (in and out)'], ['keep', 'Start only from Project:QRY']] },
  { role: 'scout', now: 46, next: 46, changes: [['keep', 'The grant already matches what it used. Nothing to narrow.']] },
];
const LEDGER_NODES = [['Crew', 1], ['Role', 3], ['Data', 3], ['Tool', 5]];
const LEDGER_LINKS = [['IN_CREW', 3], ['MAY_READ_DATA', 3], ['MAY_USE_TOOL', 12], ['REPORTS_TO', 2], ['SUPERVISES', 2]];
const GOVERNANCE = [
  { q: 'Which roles may read tickets, and how big is each region?', a: 'mira 1,055 nodes, quinn 958 nodes',
    cypher: "MATCH (r:Role)-[:MAY_READ_DATA]->(d:Data) WHERE 'Ticket' IN d.labels\nRETURN r.name AS role, d.members AS nodes ORDER BY role" },
  { q: 'Which tools was a role granted and never called?', a: 'mira: why, path. quinn: why, path.',
    cypher: "MATCH (r:Role)-[:MAY_USE_TOOL]->(t:Tool)\nWHERE NOT EXISTS { MATCH (w:Walk {agent: r.agent})-[:STEP]->(:Step {tool: t.name}) WHERE w.grant IN r.tokens }\nRETURN r.name AS role, collect(t.name) AS granted_never_called ORDER BY role" },
  { q: 'Which supervisor’s reports were refused by the gate, and for what?', a: 'mira supervises scout: 1 refused call to walk.',
    cypher: "MATCH (r:Role)<-[:SUPERVISES]-(boss:Role), (x:Entry {decision: 'DENY'})\nWHERE x.agent = r.agent AND x.grant IN r.tokens\nRETURN boss.name AS supervisor, r.name AS role, x.tool AS refused_tool, count(x) AS calls" },
  { q: 'Who can reach walk, on their own or through someone they supervise?', a: 'mira through quinn and herself; quinn on its own. scout cannot.',
    cypher: "MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})\nRETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role" },
];

// docs/settings.md, "edgewise settings show"
const SETTINGS_ROWS = [
  ['tags.show_to_agents', 'off', 'default'],
  ['badges.weight', '0.7', 'settings file edgewise.toml:2'],
  ['trace.enabled', 'off', 'environment $EDGEWISE_TRACE_ENABLED'],
  ['tags.inline', 'on', 'flag --set'],
  ['memory.enabled', 'off', 'forced by the bench'],
];

/* ==================================================================================================
   2. HELPERS
   ================================================================================================== */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => Number(n).toLocaleString('en-US');
const pct = (a, b) => (b ? Math.max(0, Math.min(100, (100 * a) / b)) : 0);
const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// Big screens: the whole page is scaled up (CSS zoom on <html>) so a 1920, 2560 or 3440 wide screen reads
// like a 1600 x 900 one, not a small page in the middle of a big screen. Viewport units in the CSS go
// through --vw and --vh, set here to the zoomed page's own size (zoom does not scale vw and vh itself).
const FIT = { z: 1 };
function fitScreen() {
  const z = Math.round(Math.max(1, Math.min(1.6, innerWidth / 1600, innerHeight / 900)) * 20) / 20;
  const root = document.documentElement.style;
  FIT.z = z;
  if (z <= 1) { root.removeProperty('zoom'); root.removeProperty('--vw'); root.removeProperty('--vh'); return; }
  root.zoom = String(z);
  root.setProperty('--vw', `${innerWidth / z / 100}px`);
  root.setProperty('--vh', `${innerHeight / z / 100}px`);
}
fitScreen();
window.addEventListener('resize', fitScreen);
// How much an element is scaled on screen (its drawn width over its layout width), for pointer and rects.
const zoomOf = (el) => (el && el.offsetWidth ? el.getBoundingClientRect().width / el.offsetWidth : 1);
// Scrollbars are hidden everywhere (CSS). A box that scrolls gets a soft fade at each edge that has more
// beyond it: fade-a at the top or left, fade-b at the bottom or right. Boxes are found again after the
// DOM changes (one pass a frame at most), and checked on their own scroll and resize.
const FADE_Y = '.chat-log, .stage-how, .link-rows, .nav', FADE_X = '.scroll, .code-copy .code';
const fadeRO = new ResizeObserver((es) => es.forEach((e) => edgeFade(e.target)));
function edgeFade(el) {
  const y = el.dataset.fade === 'y';
  const pos = y ? el.scrollTop : el.scrollLeft, room = y ? el.scrollHeight - el.clientHeight : el.scrollWidth - el.clientWidth;
  el.classList.toggle('fade-a', room > 1 && pos > 1);
  el.classList.toggle('fade-b', room > 1 && pos < room - 1);
}
let fadeQueued = 0;
function fadeAll() {
  fadeQueued = 0;
  for (const [sel, axis] of [[FADE_Y, 'y'], [FADE_X, 'x']]) for (const el of $$(sel)) {
    if (!el.dataset.fade) { el.dataset.fade = axis; fadeRO.observe(el); }
    edgeFade(el);
  }
}
document.addEventListener('scroll', (e) => { if (e.target.dataset && e.target.dataset.fade) edgeFade(e.target); }, { capture: true, passive: true });
new MutationObserver(() => { if (!fadeQueued) fadeQueued = requestAnimationFrame(fadeAll); }).observe(document.body, { childList: true, subtree: true, characterData: true });
// Canvas pixels per layout pixel: the screen's, times the page zoom, at most 2 (memory).
const canvasDpr = () => Math.min(2, (window.devicePixelRatio || 1) * FIT.z);
const icon = (name) => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const keyOf = (id) => String(id).split(':').slice(1).join(':');
const labelOf = (id) => String(id).split(':')[0];

// Resolve a CSS colour token (which may use light-dark()) to a colour a canvas can use.
const probe = document.createElement('span');
probe.style.display = 'none';
document.body.append(probe);
function colour(token) {
  probe.style.color = `var(${token})`;
  return getComputedStyle(probe).color;
}
function palette() {
  return {
    board: colour('--board'), sunk: colour('--sunk'), node: colour('--node'), text: colour('--text'), muted: colour('--muted'),
    head: colour('--head'), line: colour('--line-2'), scoped: colour('--scoped'), open: colour('--open'), priv: colour('--private'),
  };
}
/* ==================================================================================================
   3. THE STORE (data/world.json)
   ================================================================================================== */

const world = { ready: false, nodes: [], byId: new Map(), out: new Map(), into: new Map(), regions: {}, scopes: {}, who: {}, why: {}, receipts: [] };

async function loadWorld() {
  // The stars come first: data/layers.json is drawn the moment it lands, before the larger world.json.
  const stars = fetch('data/layers.json').then((r) => { if (!r.ok) throw new Error('data/layers.json: ' + r.status); return r.json(); }).then(skyStars);
  const res = await fetch('data/world.json');
  if (!res.ok) throw new Error('data/world.json: ' + res.status);
  const d = await res.json();
  await stars;
  world.nodes = d.nodes;
  for (const n of d.nodes) {
    n.home = n.p ? keyOf(n.p) : 'people';
    world.byId.set(n.id, n);
  }
  for (const [a, rel, b] of d.edges) {
    if (!world.out.has(a)) world.out.set(a, []);
    if (!world.into.has(b)) world.into.set(b, []);
    world.out.get(a).push([rel, b]);
    world.into.get(b).push([rel, a]);
  }
  world.edgeCount = d.edges.length;
  // regions: scope id -> { id: 'quinn@60eed1e0901d', set: Set of member ids }
  for (const [rid, members] of Object.entries(d.regions)) world.regions[rid.split('@')[0]] = { id: rid, set: new Set(members) };
  world.scopes = d.scopes;
  world.who = d.who;
  world.why = d.why;
  world.receipts = d.receipts;
  world.ready = true;
  prepareSky();
}

// Which items an agent can see: null means every item (the open link).
function regionOf(agentId) {
  const a = AGENTS.find((x) => x.id === agentId);
  return a && a.scope ? world.regions[a.scope] : null;
}
const sees = (agentId, id) => { const r = regionOf(agentId); return r ? r.set.has(id) : world.byId.has(id); };
const regionSize = (agentId) => { const r = regionOf(agentId); return r ? r.set.size : world.nodes.length; };
const titleOf = (id) => { const n = world.byId.get(id); return n ? (n.t || n.k || id) : id; };

// A shortest path inside a region, from its start points, following only the links its scope allows,
// in the directions it allows. Written as the engine writes paths: "Project:QRY <-IN_PROJECT- Ticket:QRY-49".
function pathInRegion(agentId, target) {
  const a = AGENTS.find((x) => x.id === agentId);
  const sc = a && a.scope && world.scopes[a.scope];
  const region = regionOf(agentId);
  if (!sc || !region || !region.set.has(target)) return null;
  const rule = sc.rule;
  const rels = rule.relationships || {};
  const labels = new Set(rule.labels || []);
  const maxDepth = (rule.region && rule.region.depth) || 12;
  const ok = (rel, dir) => rels[rel] === 'both' || rels[rel] === dir;
  const starts = ((rule.region && rule.region.start) || []).filter((s) => region.set.has(s));
  const prev = new Map(starts.map((s) => [s, null]));
  let frontier = [...starts].sort();
  for (let depth = 0; depth < maxDepth && frontier.length && !prev.has(target); depth++) {
    const next = [];
    for (const x of frontier) {
      const steps = [];
      for (const [rel, y] of world.out.get(x) || []) if (ok(rel, 'out')) steps.push([y, ` -${rel}-> `]);
      for (const [rel, y] of world.into.get(x) || []) if (ok(rel, 'in')) steps.push([y, ` <-${rel}- `]);
      for (const [y, arrow] of steps) {
        if (prev.has(y) || !region.set.has(y) || !labels.has(labelOf(y))) continue;
        prev.set(y, [x, arrow]);
        next.push(y);
      }
    }
    frontier = next.sort();
  }
  if (!prev.has(target)) return null;
  let text = target;
  for (let cur = target; prev.get(cur); cur = prev.get(cur)[0]) text = prev.get(cur)[0] + prev.get(cur)[1] + text;
  return text;
}

// Draw an engine path ("A <-REL- B -REL-> C") as chips. `wrong` names a link type to strike through.
function pathHtml(text, { target = null, wrong = null } = {}) {
  const parts = String(text).split(/ (<-[A-Z_]+-|-[A-Z_]+->) /);
  return '<div class="path">' + parts.map((p, i) => {
    if (i % 2) {
      const rel = p.replace(/[<>-]/g, '');
      return `<span class="link${rel === wrong ? ' is-wrong' : ''}">${esc(p)}</span>`;
    }
    const isPriv = world.byId.get(p)?.home === 'LDR';
    const cls = isPriv ? ' is-private' : p === target ? ' is-target' : '';
    return `<span class="node${cls}" title="${esc(titleOf(p))}">${esc(p)}</span>`;
  }).join('') + '</div>';
}
const PATH_RE = /([A-Z][a-z]+:[^\s,;()]+(?: (?:<-[A-Z_]+-|-[A-Z_]+->) [A-Z][a-z]+:[^\s,;()]+)+)/;
const pathFromSentence = (s) => { const m = String(s).match(PATH_RE); return m ? m[1].replace(/\.$/, '') : null; };

/* ==================================================================================================
   4. THE PLAN: world v2 drawn as districts, one per project, plus one for people.
   Used by the landing motion, the overview, who-can-see and the explorer.
   ================================================================================================== */

const SHORT = { IDN: 'Accounts', QRY: 'Exports', OPS: 'Platform', HLP: 'Help center', LNT: 'Mobile' };
const LABEL_ORDER = { Project: 0, Decision: 1, Ticket: 2, Doc: 3, Commit: 4, Person: 5 };
const DISTRICT_ORDER = {
  wide: ['HLP', 'SRH', 'TLY', 'IDN', 'OPS', 'LNT', 'QRY', 'LDR', 'people'],
  mid: ['SRH', 'HLP', 'IDN', 'TLY', 'QRY', 'OPS', 'LNT', 'LDR', 'people'],
};
// Where the landing's key items sit inside their district, as fractions of its node block.
const PLACE = { 'Ticket:QRY-49': [0.32, 0.55], 'Ticket:QRY-112': [0.72, 0.3], 'Ticket:TLY-7': [0.5, 0.62], 'Ticket:LDR-13': [0.45, 0.5] };

function layoutPlan(width, height) {
  const cols = width >= 860 ? 5 : 3;
  const order = cols === 5 ? DISTRICT_ORDER.wide : DISTRICT_ORDER.mid;
  const rows = Math.ceil(order.length / cols);
  const pad = width < 500 ? 10 : 16;
  const gap = width < 500 ? 8 : 14;
  const cw = (width - 2 * pad - (cols - 1) * gap) / cols;
  const ch = (height - 2 * pad - (rows - 1) * gap) / rows;
  const groups = {};
  for (const n of world.nodes) (groups[n.home] = groups[n.home] || []).push(n);
  const districts = [];
  const pos = new Map();
  order.forEach((key, i) => {
    const row = Math.floor(i / cols);
    const inRow = Math.min(cols, order.length - row * cols);
    const col = i - row * cols + (cols - inRow) / 2;
    const d = { key, name: PROJECTS[key], x: pad + col * (cw + gap), y: pad + row * (ch + gap), w: cw, h: ch, nodes: [] };
    const list = (groups[key] || []).slice().sort((a, b) => LABEL_ORDER[a.l] - LABEL_ORDER[b.l] || (a.id < b.id ? -1 : 1));
    d.nodes = list;
    const head = cw < 150 ? 30 : 36;
    const ax = d.x + 10, ay = d.y + head, aw = cw - 20, ah = ch - head - 10;
    let s = Math.sqrt((aw * ah) / Math.max(1, list.length));
    let nc = Math.max(1, Math.floor(aw / s));
    while (Math.ceil(list.length / nc) * (aw / nc) > ah && nc < 400) nc++;
    s = Math.min(aw / nc, 14);
    const nr = Math.ceil(list.length / nc);
    const ox = ax + (aw - nc * s) / 2, oy = ay + (ah - nr * s) / 2;
    const slots = list.map((n, k) => k);
    // Move the landing's key items to fixed spots, so the walk reads well at any size.
    for (const [id, [fx, fy]] of Object.entries(PLACE)) {
      const k = list.findIndex((n) => n.id === id);
      if (k < 0) continue;
      const want = Math.min(list.length - 1, Math.floor(fy * nr) * nc + Math.floor(fx * nc));
      const j = slots.indexOf(want);
      [slots[k], slots[j]] = [slots[j], slots[k]];
    }
    list.forEach((n, k) => {
      const slot = slots[k];
      pos.set(n.id, { x: ox + (slot % nc) * s + s / 2, y: oy + Math.floor(slot / nc) * s + s / 2, s, d });
    });
    d.cell = s;
    districts.push(d);
  });
  return { width, height, districts, pos };
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

// The districts and every item, unlit. `region` (a Set or null) tints its members; `privateKey` hatches.
function drawBase(ctx, L, pal, { region = null, dim = false } = {}) {
  ctx.clearRect(0, 0, L.width, L.height);
  for (const d of L.districts) {
    const isPriv = d.key === 'LDR';
    roundRect(ctx, d.x, d.y, d.w, d.h, 12);
    ctx.fillStyle = pal.board;
    ctx.fill();
    if (isPriv) {
      ctx.save();
      ctx.clip();
      ctx.strokeStyle = pal.priv;
      ctx.globalAlpha = 0.13;
      ctx.lineWidth = 1;
      for (let x = d.x - d.h; x < d.x + d.w; x += 7) {
        ctx.beginPath();
        ctx.moveTo(x, d.y + d.h);
        ctx.lineTo(x + d.h, d.y);
        ctx.stroke();
      }
      ctx.restore();
      roundRect(ctx, d.x, d.y, d.w, d.h, 12);
    }
    ctx.globalAlpha = isPriv ? 0.55 : 1;
    ctx.strokeStyle = isPriv ? pal.priv : pal.line;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.globalAlpha = 1;
    // district name and count
    const small = d.w < 150;
    ctx.fillStyle = isPriv ? pal.priv : pal.head;
    ctx.font = `italic 400 ${small ? 16 : 19}px "Instrument Serif", Georgia, serif`;
    ctx.textBaseline = 'alphabetic';
    const name = isPriv ? (small ? 'Leadership' : 'Leadership, private') : small ? SHORT[d.key] || d.name : d.name;
    ctx.fillText(fitText(ctx, name, d.w - (small ? 20 : 64)), d.x + 10, d.y + (small ? 21 : 25));
    if (!small) {
      ctx.font = '500 12px "JetBrains Mono", monospace';
      ctx.fillStyle = pal.muted;
      ctx.textAlign = 'right';
      ctx.fillText(fmt(d.nodes.length), d.x + d.w - 10, d.y + 24);
      ctx.textAlign = 'left';
    }
  }
  for (const n of world.nodes) {
    const p = L.pos.get(n.id);
    if (!p) continue;
    const inRegion = region ? region.has(n.id) : false;
    ctx.fillStyle = n.home === 'LDR' ? pal.priv : inRegion ? pal.scoped : pal.node;
    ctx.globalAlpha = n.home === 'LDR' ? 0.32 : inRegion ? (dim ? 0.35 : 0.62) : 1;
    dot(ctx, n, p);
  }
  ctx.globalAlpha = 1;
}
function dot(ctx, n, p) {
  const s = Math.max(1.6, p.s * 0.58);
  if (n.l === 'Doc') {
    ctx.beginPath();
    ctx.arc(p.x, p.y, s / 2, 0, 6.2832);
    ctx.fill();
  } else if (n.l === 'Decision') {
    ctx.beginPath();
    ctx.moveTo(p.x, p.y - s * 0.62);
    ctx.lineTo(p.x + s * 0.62, p.y);
    ctx.lineTo(p.x, p.y + s * 0.62);
    ctx.lineTo(p.x - s * 0.62, p.y);
    ctx.fill();
  } else {
    const k = n.l === 'Commit' ? s * 0.78 : n.l === 'Project' ? Math.min(p.s * 1.1, 16) : s;
    ctx.fillRect(p.x - k / 2, p.y - k / 2, k, k);
  }
}
function fitText(ctx, text, max) {
  if (ctx.measureText(text).width <= max) return text;
  let t = text;
  while (t.length > 3 && ctx.measureText(t + '…').width > max) t = t.slice(0, -1);
  return t + '…';
}

// A label in a rounded pill, kept inside the canvas.
function pill(ctx, L, text, x, y, fg, bg, { align = 'left' } = {}) {
  ctx.font = '500 13px "JetBrains Mono", monospace';
  const w = ctx.measureText(text).width + 16;
  let px = align === 'left' ? x + 10 : x - w - 10;
  px = Math.max(4, Math.min(L.width - w - 4, px));
  const py = Math.max(4, Math.min(L.height - 28, y - 12));
  roundRect(ctx, px, py, w, 24, 12);
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.strokeStyle = fg;
  ctx.lineWidth = 1.2;
  ctx.stroke();
  ctx.fillStyle = fg;
  ctx.textBaseline = 'middle';
  ctx.fillText(text, px + 8, py + 12.5);
  ctx.textBaseline = 'alphabetic';
}

// A curved link from a to b, drawn up to fraction f. `bend` sets which side it bows to.
function curve(a, b, bend) {
  const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
  const dx = b.x - a.x, dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  return { a, b, c: { x: mx - (dy / len) * len * bend, y: my + (dx / len) * len * bend } };
}
function curvePoint(cv, t) {
  const u = 1 - t;
  return { x: u * u * cv.a.x + 2 * u * t * cv.c.x + t * t * cv.b.x, y: u * u * cv.a.y + 2 * u * t * cv.c.y + t * t * cv.b.y };
}
function strokeCurve(ctx, cv, f, colourValue, width, dash) {
  if (f <= 0) return;
  ctx.save();
  ctx.strokeStyle = colourValue;
  ctx.lineWidth = width;
  ctx.lineCap = 'round';
  ctx.setLineDash(dash || []);
  ctx.beginPath();
  ctx.moveTo(cv.a.x, cv.a.y);
  const steps = 28;
  for (let i = 1; i <= Math.ceil(steps * Math.min(1, f)); i++) {
    const p = curvePoint(cv, Math.min(f, i / steps));
    ctx.lineTo(p.x, p.y);
  }
  ctx.stroke();
  ctx.restore();
}

// A canvas that fills its box and redraws on resize and on a theme change.
function mountCanvas(box, draw) {
  const canvas = box.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  const state = { L: null, pal: null, w: 0, h: 0, ctx, canvas };
  const resize = () => {
    const w = box.clientWidth, h = box.clientHeight;
    if (!w || !h) return;
    const dpr = canvasDpr();
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    state.w = w;
    state.h = h;
    state.L = world.ready ? layoutPlan(w, h) : null;
    state.pal = palette();
    draw(state);
  };
  const ro = new ResizeObserver(resize);
  ro.observe(box);
  themeListeners.add(resize);
  state.redraw = resize;
  state.stop = () => { ro.disconnect(); themeListeners.delete(resize); };
  return state;
}
const themeListeners = new Set();
const themeChanged = () => themeListeners.forEach((f) => f());
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', themeChanged);
new MutationObserver(themeChanged).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });
if (document.fonts) document.fonts.ready.then(themeChanged);

/* ==================================================================================================
   5. THE SKY: one star per item of world v2. On #ask, the map is the scoped link's sky; "Compare"
   swaps it for two skies side by side, one per link, over the same stars. A question lights the search's
   hits, then the walks run (all three panels share one clock). A walk is Edgewise's
   own search (connect.reach) from QRY-49, cheapest link first; the scoped one never crosses the fence
   around Leadership. Every number is read from data/layers.json, which tools/export_layers.py computed
   with the engine (hubs, depth, fence, tiles, both walks, the routes).
   ================================================================================================== */

const SKY = {
  // edgewise find "QRY-49": the hits of the open link's first call
  HITS: ['Ticket:QRY-49', 'Ticket:QRY-83', 'Commit:5c28098788'],
  ANCHOR: 'Ticket:QRY-49',
  T: { type: [0.35, 1.95], hits: [2.1, 3.9], walk: [4.0, 11.5], route: [11.7, 12.9] }, // seconds
  END: 13.1,
  VIEW: null,   // the part of the sky a panel frames: all but the farthest 0.5% of stars each way (prepareSky)
  layers: new Set(['store']),     // at rest: only the stars
  state: 'rest',                   // 'rest' (just stars) or 'run' (a question asked)
  question: '',
  doors: true,
  t0: 0, raf: 0, ready: false, built: false, pending: false, panels: [], d: null, c: null,
};

// The two links. Brief sizes are edgewise compare's own output (README, "see both in one command").
const SKY_SIDES = [
  { key: 'open', title: 'Without Edgewise', sub: 'The open link: the whole store',
    walk: 'open', walkThrough: 'open_no_doors', hubs: 'open',
    answers: ['Ticket:QRY-112', 'Ticket:TLY-7', 'Ticket:LDR-13'],
    brief: { items: 5, priv: 1, tokens: 109 } },
  { key: 'scoped', title: 'With Edgewise', sub: 'The crew’s scoped link: its region',
    walk: 'scoped', walkThrough: 'scoped_no_doors', hubs: 'scoped',
    answers: ['Ticket:QRY-112', 'Ticket:TLY-7'],
    brief: { items: 4, priv: 0, tokens: 86 } },
];

// The Layers dropdown. Each layer is computed by the engine; Shortcuts is left out (no world v2 scope
// declares one), and says so at the foot of the dropdown.
function skyLayerList() {
  const d = SKY.d, r = d.raw;
  const full = r.tiles.size.filter((x, k) => r.tiles.kind[k] === 'items' && x === r.tiles.items_per_tile).length;
  const part = r.tiles.size.filter((x, k) => r.tiles.kind[k] === 'items' && x < r.tiles.items_per_tile);
  const hubTiles = r.tiles.kind.filter((k) => k === 'hub').length;
  return [
    { id: 'store', name: 'Store', text: `All ${fmt(d.N)} items of world v2, one star each, brighter with more links.` },
    { id: 'region', name: 'Region', text: `The crew’s region, ${fmt(d.R)} items, outlined project by project.` },
    { id: 'fence', name: 'Fence', text: `What the crew’s scope keeps out: ${fmt(r.fence.ids.length)} items, reached from Project:LDR in ${r.fence.depth} steps along IN_PROJECT, DECIDED_IN and FIXES.` },
    { id: 'hubs', name: 'Hubs', text: `Items with more links than the hub cap, the 0.995 quantile of degrees: ${r.hubs.scoped.cap} in the region (${r.hubs.scoped.hubs.length} hubs), ${r.hubs.open.cap} in the store (${r.hubs.open.hubs.length}).` },
    { id: 'depth', name: 'Depth', text: `Steps out from the seven crew projects the region starts at: the start, one step, two steps.` },
    { id: 'tiles', name: 'Tiles', text: `The region packed into ${r.tiles.count} tiles of up to ${r.tiles.items_per_tile} items: ${full} full${part.length ? `, ${part.length === 1 ? 'one' : part.length} of ${part.join(', ')}` : ''}, and one tile for each of the ${hubTiles} hubs. Each star is ringed in its tile’s colour.` },
  ];
}

/* ---------------------------------------------------------------- data */

// Step 1, as soon as data/layers.json is in: the stars alone (their places, links counts, hubs, layers).
function skyStars(raw) {
  const N = raw.pos.length;
  SKY.d = {
    raw, N, R: raw.depth.of.filter((x) => x >= 0).length,
    pos: raw.pos, deg: raw.hubs.open.degree, depth: raw.depth.of, tile: raw.tiles.of, tileKind: raw.tiles.kind,
    hubs: { open: new Set(raw.hubs.open.hubs), scoped: new Set(raw.hubs.scoped.hubs) },
    ceiling: raw.hubs.scoped.ceiling, hops: raw.hubs.scoped.params.hops,
  };
  const q = (vals, f) => vals.slice().sort((a, b) => a - b)[Math.floor(f * (vals.length - 1))];
  const xs = raw.pos.map((p) => p[0]), ys = raw.pos.map((p) => p[1]);
  const [x0, x1, y0, y1] = [q(xs, 0.005), q(xs, 0.995), q(ys, 0.005), q(ys, 0.995)];
  const px = (x1 - x0) * 0.03, py = (y1 - y0) * 0.05;
  SKY.VIEW = { x0: x0 - px, x1: x1 + px, y0: y0 - py, y1: y1 + py };
  for (const st of SKY.panels) st.el.querySelector('.sky-n').textContent = `, ${fmt(st.side.key === 'open' ? N : SKY.d.R)} items`;
  $('#map-count').textContent = `World v2 · the crew’s region, ${fmt(SKY.d.R)} of ${fmt(N)} items`;
  buildLayers();
  SKY.panels.forEach(sizeSky);
}

// Step 2, once data/world.json is in too: what the walks need (who is in the region, links, projects).
function prepareSky() {
  const d = SKY.d, N = d.N;
  const index = new Map(world.nodes.map((n, i) => [n.id, i]));
  const region = world.regions['v2-crew'].set;
  const inRegion = new Uint8Array(N);
  world.nodes.forEach((n, i) => { if (region.has(n.id)) inRegion[i] = 1; });
  const nb = Array.from({ length: N }, () => []);
  for (const [a, list] of world.out) for (const [, b] of list) { nb[index.get(a)].push(index.get(b)); nb[index.get(b)].push(index.get(a)); }
  const projects = new Map();          // project id -> member indexes, for the outlines
  world.nodes.forEach((n, i) => {
    if (!n.p) return;
    if (!projects.has(n.p)) projects.set(n.p, []);
    projects.get(n.p).push(i);
  });
  Object.assign(d, { index, inRegion, nb, projects, anchor: index.get(SKY.ANCHOR) });
  SKY.ready = true;
  for (const st of SKY.panels) st.walk = skyWalk(st.side);
  describeSky();
  SKY.panels.forEach(sizeSky);
  if (SKY.pending) { SKY.pending = false; askSky(SKY.question); }
}

// One side's walk on the timeline: when each row settles, and the running count of private items.
function skyWalk(side) {
  const rows = SKY.d.raw.flood[SKY.doors ? side.walk : side.walkThrough];
  const [a, b] = SKY.T.walk;
  const first = rows.length > 1 ? rows[1][1] : 1;
  const c0 = first * 0.85, span = SKY.d.ceiling - c0;
  const t = new Float32Array(rows.length);
  const priv = new Int32Array(rows.length);
  let p = 0;
  rows.forEach((r, k) => {
    t[k] = k === 0 ? a : a + (b - a) * Math.max(0, (r[1] - c0) / span);
    if (!SKY.d.inRegion[r[0]]) p++;
    priv[k] = p;
  });
  const at = new Map(rows.map((r, k) => [r[0], k]));
  return { rows, t, priv, at };
}

/* ---------------------------------------------------------------- panels */

const SKY_MAP = { ...SKY_SIDES[1], solo: true };   // the map on #ask: the scoped link's sky alone

function panelHtml(s) {
  return `
    <section class="sky-panel${s.solo ? ' solo' : ''}" data-side="${s.key}" aria-label="${esc(s.solo ? 'The crew’s region' : s.title)}">
      <header class="sky-head">
        <h3 class="sky-title">${esc(s.title)}</h3>
        <p class="sky-sub">${esc(s.sub)}<span class="sky-n"></span></p>
      </header>
      <dl class="sky-stats">
        <div><dt>Items visited</dt><dd data-stat="visited">--</dd></div>
        <div><dt>Private reached</dt><dd data-stat="private">--</dd></div>
        <div><dt>Route</dt><dd data-stat="route">--</dd></div>
      </dl>
      <div class="sky-canvas" role="img"><canvas></canvas></div>
      <p class="sky-brief">${s.key === 'open'
        ? `<span>Brief handed over:</span> <span><b>${s.brief.items} items</b>,</span> <span><em>${s.brief.priv} private</em> (LDR-13),</span> <span><b>~${s.brief.tokens} tokens</b></span>`
        : `<span>Brief handed over:</span> <span><b>${s.brief.items} items</b>,</span> <span><b>${s.brief.priv} private</b>,</span> <span><b>~${s.brief.tokens} tokens</b></span>`}</p>
    </section>`;
}

function buildSky() {
  if (SKY.built) return;
  SKY.built = true;
  $('#sky-panels').innerHTML = SKY_SIDES.map(panelHtml).join('');
  $('#map-panel').innerHTML = panelHtml(SKY_MAP);
  const els = [...$('#sky-panels').children, $('#map-panel').firstElementChild];
  SKY.panels = [...SKY_SIDES, SKY_MAP].map((side, k) => {
    const el = els[k];
    const box = el.querySelector('.sky-canvas');
    const canvas = box.querySelector('canvas');
    const st = {
      side, el, box, canvas, ctx: canvas.getContext('2d'), w: 0, h: 0, dpr: 1,
      dd: { visited: el.querySelector('[data-stat=visited]'), priv: el.querySelector('[data-stat=private]'), route: el.querySelector('[data-stat=route]') },
      brief: el.querySelector('.sky-brief'), shown: {}, walk: null, drawn: 0,
    };
    new ResizeObserver(() => sizeSky(st)).observe(box);
    return st;
  });
}

function buildLayers() {
  const pop = $('#sky-layers-pop');
  if (pop.dataset.built) return;
  pop.dataset.built = '1';
  pop.innerHTML = skyLayerList().map((l) => `
    <label class="layer"><input type="checkbox" value="${l.id}"${SKY.layers.has(l.id) ? ' checked' : ''}><span><b>${esc(l.name)}</b><small>${esc(l.text)}</small></span></label>`).join('') + `
    <hr>
    <label class="layer"><input type="checkbox" value="doors"${SKY.doors ? ' checked' : ''}><span><b>Hub doors</b><small>The engine’s rule: a walk reaches a hub but never walks on through it. Turn it off to replay both walks through the hubs.</small></span></label>
    <p>Shortcuts are not listed: no scope of world v2 declares one, so there is nothing real to draw.</p>`;
  pop.addEventListener('change', (e) => {
    const v = e.target.value;
    if (v === 'doors') {
      SKY.doors = e.target.checked;
      if (!SKY.ready) return;
      for (const st of SKY.panels) { st.walk = skyWalk(st.side); st.drawn = 0; st.trail = st.X ? layerCanvas(st) : null; }
      describeSky();
      if (SKY.state === 'run') askSky(SKY.question); else skyRepaint();
      return;
    }
    if (e.target.checked) SKY.layers.add(v); else SKY.layers.delete(v);
    $('#sky-layers-n').textContent = SKY.layers.size;
    if (v === 'fence') { fadeFence(e.target.checked); return; }
    for (const st of SKY.panels) skyBase(st);
    skyRepaint();
  });
  $('#sky-layers-n').textContent = SKY.layers.size;
  const det = $('#sky-layers');
  document.addEventListener('click', (e) => { if (det.open && !det.contains(e.target)) det.open = false; });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && det.open) { det.open = false; det.querySelector('summary').focus(); } });
}

// What each sky shows, for screen readers and the note under the panels, from the same data.
function describeSky() {
  const d = SKY.d;
  for (const st of SKY.panels) {
    const w = st.walk, n = w.rows.length, p = w.priv[n - 1];
    if (st.side.solo) { st.box.setAttribute('aria-label', `The crew’s region, ${fmt(d.R)} items. Asked, the scoped link’s search walks ${fmt(n)} of them from QRY-49 and stops at the fence around Leadership; the answer is QRY-112 and TLY-7.`); continue; }
    st.box.setAttribute('aria-label', st.side.key === 'open'
      ? `The open link's walk from QRY-49 reaches ${fmt(n)} of ${fmt(d.N)} items, ${fmt(p)} of them private Leadership items, the first being LDR-13. Its answer: QRY-112, TLY-7 and LDR-13.`
      : `The scoped link's walk from QRY-49 reaches ${fmt(n)} of the region's ${fmt(d.R)} items and no private item: it stops at the fence around Leadership. Its answer: QRY-112 and TLY-7.`);
  }
  $('#sky-note').innerHTML = `Both walks are Edgewise’s own search (<code>connect.reach</code>) from QRY-49, cheapest link first, up to the engine’s cost ceiling of ${fmt(d.ceiling)} and ${d.hops} links. A link costs its type’s base plus a toll for each busy end, and hubs are doors, not hallways: a walk reaches a hub but does not walk on through it. The open link walks all ${fmt(d.N)} items; the scoped link walks the crew’s region of ${fmt(d.R)}. Brief sizes from <code>edgewise compare</code>.`;
}

/* ---------------------------------------------------------------- drawing */

function skyColours() {
  const c = (t) => colour(t);
  return {
    sky: c('--sky'), ink: c('--sky-ink'), dim: c('--sky-dim'), star: c('--sky-star'), walk: c('--sky-walk'),
    route: c('--sky-route'), priv: c('--sky-private'), region: c('--sky-region'),
    step: [c('--sky-ink'), c('--sky-step-1'), c('--sky-step-2')],
    tiles: [1, 2, 3, 4, 5].map((k) => c('--sky-tile-' + k)),
  };
}
const rgba = (rgb, a) => rgb.replace(/^rgba?\(([^,]+),([^,]+),([^,)]+).*$/, `rgba($1,$2,$3,${a})`);

function sizeSky(st) {
  const w = st.box.clientWidth, h = st.box.clientHeight;
  if (!w || !h) return;
  st.dpr = canvasDpr();
  st.w = w; st.h = h;
  st.canvas.width = Math.round(w * st.dpr);
  st.canvas.height = Math.round(h * st.dpr);
  SKY.c = SKY.c || skyColours();
  if (!SKY.d) {               // no stars yet: never a blank panel, at least the night sky
    st.ctx.fillStyle = SKY.c.sky;
    st.ctx.fillRect(0, 0, st.canvas.width, st.canvas.height);
    return;
  }
  const V = SKY.VIEW, d = SKY.d;
  const s = Math.min(w / (V.x1 - V.x0), h / (V.y1 - V.y0));
  const ox = (w - s * (V.x1 - V.x0)) / 2 - V.x0 * s, oy = (h - s * (V.y1 - V.y0)) / 2 - V.y0 * s;
  st.k = Math.max(0.62, Math.min(1.25, w / 640));
  st.X = new Float32Array(d.N); st.Y = new Float32Array(d.N);
  for (let i = 0; i < d.N; i++) { st.X[i] = ox + d.pos[i][0] * s; st.Y[i] = oy + d.pos[i][1] * s; }
  SKY.c = SKY.c || skyColours();
  st.trail = layerCanvas(st);
  st.drawn = 0;
  skyBase(st);
  paintSky(st, skyTime());
}

function layerCanvas(st) {
  const c = document.createElement('canvas');
  c.width = st.canvas.width; c.height = st.canvas.height;
  const g = c.getContext('2d');
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  return c;
}

const starR = (st, i) => (0.34 + 0.2 * Math.log2(1 + SKY.d.deg[i])) * st.k;
const starA = (i) => Math.min(1, 0.1 + 0.09 * Math.log2(1 + SKY.d.deg[i]));
function disc(g, x, y, r) { g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); }
function ring(g, x, y, r) { g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.stroke(); }

// The still sky under a walk: the stars and the layers that are switched on.
function skyBase(st) {
  if (!st.X) return;
  const d = SKY.d, C = SKY.c, L = SKY.layers;
  st.base = layerCanvas(st);
  st.areas = [];
  const g = st.base.getContext('2d');
  g.fillStyle = C.sky;
  g.fillRect(0, 0, st.w, st.h);
  if (L.has('region') && d.projects) for (const [p, ids] of d.projects) if (p !== 'Project:LDR') outline(st, g, ids, p, C.region, [1.5, 3.5]);
  if (d.projects) { fenceGlow(st); st.areas.push({ lines: [FENCE_LABEL], ...st.glowBox, glow: true }); }
  const tiles = L.has('tiles'), depth = L.has('depth');
  for (let i = 0; i < d.N; i++) {
    if (!L.has('store')) break;
    const r = starR(st, i);
    let col = C.star, a = starA(i);
    if (depth && d.depth[i] >= 0) { col = C.step[d.depth[i]]; a = Math.min(1, a + 0.25); }
    g.fillStyle = rgba(col, a);
    disc(g, st.X[i], st.Y[i], r);
    if (tiles && d.tile[i] >= 0 && d.tileKind[d.tile[i]] === 'items') {
      g.strokeStyle = rgba(C.tiles[d.tile[i] % 5], 0.75);
      g.lineWidth = 0.8 * st.k;
      ring(g, st.X[i], st.Y[i], r + 1.4 * st.k);
    }
  }
  if (depth) {
    g.strokeStyle = rgba(C.ink, 0.8);
    g.lineWidth = 1;
    d.raw.depth.starts.forEach((id) => { const i = d.index.get(id); ring(g, st.X[i], st.Y[i], starR(st, i) + 5 * st.k); });
  }
  if (L.has('hubs')) for (const i of d.hubs[st.side.hubs]) hubMark(st, g, i, rgba(C.ink, 0.42));
}

// A hub's quiet marker: a thin ring with four short ticks, like a reticle.
function hubMark(st, g, i, col) { reticle(g, st.X[i], st.Y[i], starR(st, i) + 3.6 * st.k, 2.6 * st.k, col); }
function reticle(g, x, y, r, t, col) {
  g.strokeStyle = col;
  g.lineWidth = 0.9;
  ring(g, x, y, r);
  g.beginPath();
  g.moveTo(x - r - t, y); g.lineTo(x - r, y);
  g.moveTo(x + r, y); g.lineTo(x + r + t, y);
  g.moveTo(x, y - r - t); g.lineTo(x, y - r);
  g.moveTo(x, y + r); g.lineTo(x, y + r + t);
  g.stroke();
}

// The fence, as Mani asked for it: a faint glow on the sky behind Leadership's own stars, no edge.
// Built once per size and cached: a density map of the fenced stars on a coarse grid (a Gaussian per
// star, plus a wider, weaker one for the halo), so it is brighter where the stars are denser and fades
// out at the rim; mapped to a faint tint and drawn scaled up with smoothing. Shown with globalAlpha only.
const FENCE_LABEL = 'Leadership · behind the fence';
const GLOW_MAX = 0.24;   // the tint's strength at the densest point
function fenceGlow(st) {
  if (st.glow && st.glowFor === st.X && st.glowC === SKY.c.priv) return st.glow;
  const ids = SKY.d.raw.fence.ids;
  const out = densityGlow(st, ids.map((i) => st.X[i]), ids.map((i) => st.Y[i]));
  st.glowBox = out.box;
  st.glow = out.canvas; st.glowFor = st.X; st.glowC = SKY.c.priv;
  return out.canvas;
}
// The glow itself, for any group of stars on a panel: the canvas, and the box its name goes round. With
// layer false (the landing) it hands back the small map and the part of it that glows, to be drawn
// straight onto a canvas, scaled up, without a full-size layer in between.
function densityGlow(st, xs, ys, q = 3, layer = true) {
  const cx = xs.reduce((a, b) => a + b, 0) / xs.length, cy = ys.reduce((a, b) => a + b, 0) / ys.length;
  const spread = xs.map((_, k) => Math.hypot(xs[k] - cx, ys[k] - cy)).sort((a, b) => a - b);
  const R0 = Math.max(10, spread[Math.floor(spread.length / 2)]);   // the cluster's median radius, on screen
  const W = Math.ceil(st.w / q), H = Math.ceil(st.h / q);
  const field = new Float32Array(W * H);
  const add = (sigma, weight) => {
    const s = sigma / q, reach = Math.ceil(s * 3), inv = 1 / (2 * s * s);
    for (let k = 0; k < xs.length; k++) {
      const gx = xs[k] / q, gy = ys[k] / q;
      const x0 = Math.max(0, Math.floor(gx - reach)), x1 = Math.min(W - 1, Math.ceil(gx + reach));
      const y0 = Math.max(0, Math.floor(gy - reach)), y1 = Math.min(H - 1, Math.ceil(gy + reach));
      for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
        const dx = x - gx, dy = y - gy;
        field[y * W + x] += weight * Math.exp(-(dx * dx + dy * dy) * inv);
      }
    }
  };
  add(R0 * 0.42, 1);
  add(R0 * 1.05, 0.5);
  let max = 0;
  for (const v of field) if (v > max) max = v;
  const [r, gr, b] = SKY.c.priv.match(/[\d.]+/g).map(Number);
  const small = document.createElement('canvas');
  small.width = W; small.height = H;
  const sg = small.getContext('2d'), img = sg.createImageData(W, H);
  for (let n = 0; n < field.length; n++) {
    const v = field[n] / max, a = GLOW_MAX * v * v * (3 - 2 * v);   // smoothstep: a soft core, a long fade
    img.data[n * 4] = r; img.data[n * 4 + 1] = gr; img.data[n * 4 + 2] = b; img.data[n * 4 + 3] = Math.round(a * 255);
  }
  sg.putImageData(img, 0, 0);
  const sy = [...ys].sort((a, b) => a - b);
  let c = null;
  if (layer) {
    c = layerCanvas(st);
    const g = c.getContext('2d');
    g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high';
    g.drawImage(small, 0, 0, W * q, H * q);
  }
  const reach = Math.ceil((R0 * 1.05 * 3) / q) + 1, sx = [...xs].sort((a, b) => a - b);
  const bx = Math.max(0, Math.floor(sx[0] / q) - reach), by = Math.max(0, Math.floor(sy[0] / q) - reach);
  const part = { small, q, x: bx, y: by, w: Math.min(W, Math.ceil(sx[sx.length - 1] / q) + reach + 1) - bx, h: Math.min(H, Math.ceil(sy[sy.length - 1] / q) + reach + 1) - by };
  return { canvas: c, part, box: { x: cx, top: sy[Math.floor(sy.length * 0.04)] - R0 * 0.35, bottom: sy[Math.floor(sy.length * 0.96)] + R0 * 0.35 } };
}
function drawGlow(st, g, alpha) {
  if (alpha <= 0.005 || !SKY.d) return;
  const c = fenceGlow(st);
  g.save();
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.globalCompositeOperation = 'lighter';
  g.globalAlpha = alpha;
  g.drawImage(c, 0, 0);
  g.restore();
}
// How strongly a sky panel shows the fence: the two Compare panels always; the map with its
// Fence layer, faded in and out over 0.7 s when the layer is switched.
const FENCE = { from: 0, to: 0, t0: 0, raf: 0 };
function fenceFade() {
  if (!FENCE.t0 || reduced()) return FENCE.to;
  return FENCE.from + (FENCE.to - FENCE.from) * ease((performance.now() - FENCE.t0) / 700);
}
const glowAlpha = (st) => (st.side.solo ? fenceFade() : 1);
function fadeFence(on) {
  FENCE.from = fenceFade(); FENCE.to = on ? 1 : 0; FENCE.t0 = performance.now();
  cancelAnimationFrame(FENCE.raf);
  if (reduced()) { skyRepaint(); return; }
  const tick = () => { skyRepaint(); if (performance.now() - FENCE.t0 < 760) FENCE.raf = requestAnimationFrame(tick); };
  FENCE.raf = requestAnimationFrame(tick);
}

// A soft outline round a group of stars: the convex hull of its core (the nearest 85% to its middle),
// pushed out a little and drawn with rounded corners.
function outline(st, g, ids, name, col, dash) {
  if (!ids || ids.length < 3) return;
  const pts = ids.map((i) => [st.X[i], st.Y[i]]);
  const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length, cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
  const dist = pts.map((p) => Math.hypot(p[0] - cx, p[1] - cy)).sort((a, b) => a - b);
  const cut = dist[Math.floor(dist.length * 0.85)];
  const core = pts.filter((p) => Math.hypot(p[0] - cx, p[1] - cy) <= cut).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (list) => { const h = []; for (const p of list) { while (h.length >= 2 && cross(h[h.length - 2], h[h.length - 1], p) <= 0) h.pop(); h.push(p); } h.pop(); return h; };
  const hull = [...half(core), ...half([...core].reverse())];
  const pad = 9 * st.k;
  const P = hull.map(([x, y]) => { const l = Math.hypot(x - cx, y - cy) || 1; return [x + ((x - cx) / l) * pad, y + ((y - cy) / l) * pad]; });
  g.save();
  g.strokeStyle = rgba(col, 0.5);
  g.lineWidth = 1;
  g.setLineDash(dash);
  g.beginPath();
  const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  let m = mid(P[P.length - 1], P[0]);
  g.moveTo(m[0], m[1]);
  for (let k = 0; k < P.length; k++) { const n = mid(P[k], P[(k + 1) % P.length]); g.quadraticCurveTo(P[k][0], P[k][1], n[0], n[1]); }
  g.closePath();
  g.stroke();
  g.restore();
  const top = Math.min(...P.map((p) => p[1])), bottom = Math.max(...P.map((p) => p[1]));
  const lines = name.startsWith('Project:') ? [keyOf(name), world.byId.get(name).t] : [name];
  st.areas.push({ lines, x: cx, top, bottom, col: rgba(col, 0.9) });
}

// A label on the sky: the first of the candidate places [x, y, align] that is inside the panel and clear
// of every label placed so far; with none clear, the first (or nothing, when it is optional).
function skyLabel(st, g, text, cands, col, weight = 500, optional = false, dry = false) {
  const size = Math.round(Math.max(9.5, 10.5 * st.k));
  SKY.font = SKY.font || getComputedStyle(document.body).getPropertyValue('--mono').trim() || 'monospace';
  g.font = `${weight} ${size}px ${SKY.font}`;
  const w = g.measureText(text).width;
  const box = ([x, y, align]) => {
    const tx = align === 'center' ? x - w / 2 : align === 'right' ? x - w : x;
    return { x: tx - 3, y: y - size, w: w + 6, h: size + 4, tx, ty: y };
  };
  const inside = (b) => b.x >= 2 && b.y >= 2 && b.x + b.w <= st.w - 2 && b.y + b.h <= st.h - 2;
  const clear = (b) => st.placed.every((o) => b.x + b.w <= o.x || o.x + o.w <= b.x || b.y + b.h <= o.y || o.y + o.h <= b.y);
  let b = cands.map(box).find((c) => inside(c) && clear(c));
  if (!b) {
    if (optional) return null;
    if (dry) return box(cands[0]);
    b = box(cands[0]);
    const dx = Math.max(2 - b.x, Math.min(0, st.w - 2 - b.x - b.w)), dy = Math.max(2 - b.y, Math.min(0, st.h - 2 - b.y - b.h));
    b.x += dx; b.tx += dx; b.y += dy; b.ty += dy;
  }
  if (dry) return b;
  st.placed.push(b);
  g.fillStyle = rgba(SKY.c.sky, 0.72);
  g.fillRect(b.x, b.y, b.w, b.h);
  g.fillStyle = col;
  g.fillText(text, b.tx, b.ty);
  return b;
}

// The outlines' names (Region, Fence): above the outline, or below it when that is not clear.
function areaLabels(st, g) {
  const size = Math.round(Math.max(9.5, 10.5 * st.k)), lh = size + 4;
  for (const a of st.areas) {
    const A = a.glow ? glowAlpha(st) : 1;
    if (A < 0.04) continue;
    const col = a.glow ? rgba(SKY.c.priv, 0.66 * A) : a.col;
    const n = a.lines.length;
    const above = a.top - 5 - (n - 1) * lh, below = a.bottom + size + 6;
    const weight = (k) => (k === 0 && n > 1 ? 700 : 500);
    const fits = (y0) => a.lines.every((t, k) => skyLabel(st, g, t, [[a.x, y0 + k * lh, 'center']], col, weight(k), true, true));
    const y0 = [above, below].find(fits);
    if (y0 !== undefined) a.lines.forEach((t, k) => skyLabel(st, g, t, [[a.x, y0 + k * lh, 'center']], col, weight(k), true));
  }
}

// Draw the walk's rows [st.drawn, upto) onto the trail: the link each row came in by, then its star.
function skyTrail(st, upto) {
  const d = SKY.d, C = SKY.c, w = st.walk, g = st.trail.getContext('2d');
  if (upto <= st.drawn) return;
  const scoped = st.side.key === 'scoped', hubs = d.hubs[st.side.hubs];
  g.lineCap = 'round';
  g.lineWidth = 0.7 * st.k;
  for (let k = st.drawn; k < upto; k++) {
    const [u, , p] = w.rows[k];
    if (p < 0) continue;
    g.strokeStyle = d.inRegion[u] ? rgba(C.walk, 0.34) : rgba(C.priv, 0.42);
    g.beginPath(); g.moveTo(st.X[p], st.Y[p]); g.lineTo(st.X[u], st.Y[u]); g.stroke();
  }
  if (scoped) {            // links into what the fence keeps out: the walk stops at the fence
    g.save();
    g.setLineDash([1.5, 2.5]);
    g.strokeStyle = rgba(C.priv, 0.6);
    for (let k = st.drawn; k < upto; k++) {
      const u = w.rows[k][0];
      for (const v of d.nb[u]) {
        if (d.inRegion[v]) continue;
        const dx = st.X[v] - st.X[u], dy = st.Y[v] - st.Y[u], l = Math.hypot(dx, dy) || 1, s = Math.min(l * 0.3, 14 * st.k) / l;
        g.beginPath(); g.moveTo(st.X[u], st.Y[u]); g.lineTo(st.X[u] + dx * s, st.Y[u] + dy * s); g.stroke();
      }
    }
    g.restore();
  }
  for (let k = st.drawn; k < upto; k++) {
    const u = w.rows[k][0];
    g.fillStyle = d.inRegion[u] ? rgba('rgb(214,240,255)', 0.95) : rgba(C.priv, 1);
    disc(g, st.X[u], st.Y[u], starR(st, u) + 0.3 * st.k);
    if (SKY.doors && hubs.has(u) && u !== d.anchor) { g.strokeStyle = rgba(C.walk, 0.9); g.lineWidth = 1.1; ring(g, st.X[u], st.Y[u], starR(st, u) + 3.6 * st.k); g.lineWidth = 0.7 * st.k; }
  }
  st.drawn = upto;
}

function settledBy(w, t) { // rows settled by time t (binary search over the sorted times)
  let lo = 0, hi = w.t.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (w.t[m] <= t) lo = m + 1; else hi = m; }
  return lo;
}
const ease = (x) => 1 - Math.pow(1 - Math.max(0, Math.min(1, x)), 3);

function paintSky(st, t) {
  if (!st.base) return;
  const d = SKY.d, C = SKY.c, T = SKY.T, w = st.walk, g = st.ctx;
  if (SKY.state === 'rest' || !w) {   // at rest: the stars and any layers switched on, nothing else
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.drawImage(st.base, 0, 0);
    drawGlow(st, g, glowAlpha(st));
    g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
    st.placed = [];
    areaLabels(st, g);
    for (const key of ['visited', 'priv', 'route']) { st.shown[key] = '--'; st.dd[key].textContent = '--'; st.dd[key].classList.remove('on'); }
    st.brief.classList.remove('on');
    return;
  }
  const upto = settledBy(w, t);
  if (upto < st.drawn) { st.trail = layerCanvas(st); st.drawn = 0; }
  skyTrail(st, upto);
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(st.base, 0, 0);
  drawGlow(st, g, glowAlpha(st));
  g.drawImage(st.trail, 0, 0);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.placed = [];
  const labels = [];   // [priority, draw]: placed after every mark, the most important first
  const label = (prio, ...args) => labels.push([prio, () => skyLabel(st, g, ...args)]);

  // the wavefront: what settled in the last moment, sharp and bright, then fading into the trail
  g.fillStyle = 'rgba(255,255,255,0.9)';
  for (let k = settledBy(w, t - 0.35); k < upto; k++) {
    const u = w.rows[k][0], age = (t - w.t[k]) / 0.35;
    g.globalAlpha = 1 - age;
    disc(g, st.X[u], st.Y[u], starR(st, u) + 1.1 * st.k);
  }
  g.globalAlpha = 1;

  // the search's hits, then the anchor the question names
  const a = d.anchor;
  if (t >= T.hits[0]) {
    SKY.HITS.forEach((id, n) => {
      const i = d.index.get(id), t0 = T.hits[0] + n * 0.18, age = t - t0;
      if (age < 0) return;
      const keep = id === SKY.ANCHOR;
      const fade = keep ? 1 : 1 - ease((t - (T.hits[1] - 0.3)) / 0.5);
      if (fade <= 0) return;
      g.strokeStyle = rgba(C.ink, 0.85 * fade);
      g.lineWidth = 1.2;
      if (age < 0.6) { g.globalAlpha = 1 - age / 0.6; ring(g, st.X[i], st.Y[i], 3 + 14 * ease(age / 0.6) * st.k); g.globalAlpha = 1; }
      g.fillStyle = rgba(C.ink, fade);
      disc(g, st.X[i], st.Y[i], starR(st, i) + 0.8);
      ring(g, st.X[i], st.Y[i], starR(st, i) + 4.5 * st.k);
      if (!keep) label(3, keyOf(id), [[st.X[i] + 9, st.Y[i] + 4, 'left'], [st.X[i] - 9, st.Y[i] + 4, 'right'], [st.X[i], st.Y[i] + 16, 'center']], rgba(C.ink, 0.8 * fade));
    });
  }

  // the answer: the bright warm line from QRY-49 to each item that blocks it
  if (t >= T.route[0]) {
    st.side.answers.forEach((id, n) => {
      const i = d.index.get(id), p = ease((t - T.route[0] - n * 0.28) / 0.55);
      if (p <= 0) return;
      const priv = !d.inRegion[i];
      const x = st.X[a] + (st.X[i] - st.X[a]) * p, y = st.Y[a] + (st.Y[i] - st.Y[a]) * p;
      g.strokeStyle = C.route; g.lineWidth = 2.2 * st.k; g.lineCap = 'round';
      g.beginPath(); g.moveTo(st.X[a], st.Y[a]); g.lineTo(x, y); g.stroke();
      if (p >= 1) {
        g.fillStyle = priv ? C.priv : C.route;
        disc(g, st.X[i], st.Y[i], 3.2 * st.k);
        const right = st.X[i] >= st.X[a], x = st.X[i], y = st.Y[i];
        label(1, priv ? `${keyOf(id)} private` : keyOf(id), [[x + (right ? 8 : -8), y - 7, right ? 'left' : 'right'], [x + (right ? 8 : -8), y + 15, right ? 'left' : 'right'], [x, y - 10, 'center'], [x, y + 20, 'center'], [x + (right ? -8 : 8), y - 7, right ? 'right' : 'left']], priv ? C.priv : C.route, 600);
      }
    });
  }
  // LDR-13: on the open side, named the moment the walk reaches it; on the scoped side, never reached
  const ldr = d.index.get('Ticket:LDR-13');
  if (st.side.key === 'open' && w.at.has(ldr) && w.at.get(ldr) < upto && t < T.route[0] + 0.8) {
    label(1, 'LDR-13 private', [[st.X[ldr] + 8, st.Y[ldr] - 7, 'left'], [st.X[ldr] - 8, st.Y[ldr] - 7, 'right'], [st.X[ldr], st.Y[ldr] + 18, 'center']], C.priv, 600);
  }
  if (st.side.key === 'scoped' && t >= T.route[0]) {
    g.strokeStyle = rgba(C.priv, 0.7); g.lineWidth = 1;
    ring(g, st.X[ldr], st.Y[ldr], 4 * st.k);
    label(2, 'LDR-13 not reached', [[st.X[ldr] + 9, st.Y[ldr] + 4, 'left'], [st.X[ldr] - 9, st.Y[ldr] + 4, 'right'], [st.X[ldr], st.Y[ldr] + 18, 'center'], [st.X[ldr], st.Y[ldr] - 10, 'center']], rgba(C.priv, 0.85));
  }
  if (t >= T.hits[0]) {
    g.fillStyle = C.ink;
    disc(g, st.X[a], st.Y[a], 3 * st.k);
    label(0, 'QRY-49', [[st.X[a] - 9, st.Y[a] - 8, 'right'], [st.X[a] - 9, st.Y[a] + 14, 'right'], [st.X[a] + 9, st.Y[a] + 14, 'left']], C.ink, 600);
  }

  labels.sort((x, y) => x[0] - y[0]).forEach(([, draw]) => draw());
  areaLabels(st, g);

  // the counters
  const show = (key, html, on) => {
    if (st.shown[key] === html) return;
    st.shown[key] = html;
    st.dd[key].innerHTML = html;
    st.dd[key].classList.toggle('on', !!on);
  };
  const priv = upto ? w.priv[upto - 1] : 0;
  show('visited', fmt(upto));
  show('priv', fmt(priv), priv > 0);
  const found = t >= T.route[0] + 0.55;
  show('route', found ? `1<small>hop</small>` : '--', found);
  st.brief.classList.toggle('on', t >= T.route[1]);
}

/* ---------------------------------------------------------------- the clock */

function skyTime() {
  if (SKY.state === 'rest') return 0;
  if (!SKY.t0 || reduced()) return SKY.END;
  return Math.min(SKY.END, (performance.now() - SKY.t0) / 1000);
}
function skyFrame() {
  const t = skyTime();
  $('#sky').dataset.phase = SKY.state === 'rest' ? 'rest' : t >= SKY.END ? 'done' : 'run';
  for (const st of SKY.panels) paintSky(st, t);
  chatTick(t);
  return t;
}
function skyRepaint() { if (SKY.d) skyFrame(); }

// A question asked: whatever is typed, the mockup plays the recorded QRY-49 run, from the search's hits on.
// Under reduced motion it goes straight to the final frame.
function askSky(text) {
  cancelAnimationFrame(SKY.raf);
  SKY.question = text;
  SKY.state = 'run';
  if (!SKY.ready) { SKY.pending = true; return; }
  for (const st of SKY.panels) { if (st.X) st.trail = layerCanvas(st); st.drawn = 0; }
  if (reduced()) { SKY.t0 = 0; skyFrame(); return; }
  SKY.t0 = performance.now() - (SKY.T.hits[0] - 0.1) * 1000;
  const tick = () => {
    const t = skyFrame();
    if (t < SKY.END && route.view === 'ask') SKY.raf = requestAnimationFrame(tick);
  };
  SKY.raf = requestAnimationFrame(tick);
}

// Back to just the stars.
function restSky() {
  cancelAnimationFrame(SKY.raf);
  SKY.state = 'rest';
  SKY.t0 = 0;
  SKY.pending = false;
  for (const st of SKY.panels) { if (st.X) st.trail = layerCanvas(st); st.drawn = 0; }
  skyRepaint();
}

/* ==================================================================================================
   6. APP SCREENS. Each screen is { title, group, icon, render(main) }. Add one here and it joins the nav.
   ================================================================================================== */

const ui = { whoItem: 'Ticket:QRY-49', whoAgent: 'quinn', whyAgent: 'quinn', whyItem: 'Ticket:LDR-13', walk: 'scout',
  rcAgent: 'all', rcDecision: 'all', overviewAgent: 'crew', exAgent: 'crew', exNode: 'Ticket:QRY-49', ratchetIssued: {} };
let screenCanvas = null;   // the current screen's plan, stopped when the screen changes

const agentName = (id) => AGENTS.find((a) => a.id === id)?.name || id;
const agentOptions = (ids, sel) => ids.map((id) => `<option value="${id}"${id === sel ? ' selected' : ''}>${esc(agentName(id))}${AGENTS.find((a) => a.id === id).role ? ', ' + esc(AGENTS.find((a) => a.id === id).role) : ''}</option>`).join('');
const PICKS = ['Ticket:QRY-49', 'Ticket:QRY-112', 'Ticket:TLY-7', 'Ticket:LDR-13', 'Decision:D-527', 'Project:HLP', 'Project:LDR'];
const head = (title, lede, tools = '') => `<header class="screen-head"><div><h1 class="h1">${title}</h1><p class="lede">${lede}</p></div>${tools ? `<div class="screen-tools">${tools}</div>` : ''}</header>`;
const nodeChip = (id) => `<span class="chip${world.byId.get(id)?.home === 'LDR' ? ' chip-private' : ''}" title="${esc(titleOf(id))}">${esc(id)}</span>`;

// A small plan with one agent's region lit, for the overview and who-can-see.
function regionPlan(box, agentId, highlight) {
  if (screenCanvas) screenCanvas.stop();
  screenCanvas = mountCanvas(box, (st) => {
    if (!st.L) return;
    const r = regionOf(agentId);
    drawBase(st.ctx, st.L, st.pal, { region: r ? r.set : new Set(world.nodes.map((n) => n.id)) });
    if (highlight && st.L.pos.get(highlight)) {
      const p = st.L.pos.get(highlight);
      st.ctx.beginPath();
      st.ctx.arc(p.x, p.y, 8, 0, 6.2832);
      st.ctx.lineWidth = 2.4;
      st.ctx.strokeStyle = sees(agentId, highlight) ? st.pal.scoped : st.pal.priv;
      st.ctx.stroke();
      pill(st.ctx, st.L, keyOf(highlight), p.x, p.y - 20, sees(agentId, highlight) ? st.pal.scoped : st.pal.priv, st.pal.board);
    }
  });
}

const SCREENS = {
  overview: { title: 'Overview', group: 'Look', icon: 'overview', render(main) {
    const counts = {};
    for (const n of world.nodes) counts[n.l] = (counts[n.l] || 0) + 1;
    const rows = ['QRY', 'LNT', 'TLY', 'SRH', 'IDN', 'OPS', 'HLP', 'people', 'LDR'];
    const ids = AGENTS.map((a) => a.id);
    const byHome = {};
    for (const n of world.nodes) (byHome[n.home] = byHome[n.home] || []).push(n.id);
    main.innerHTML = head('One store, five readers', 'World v2: an invented team graph in one Relate file, <code>data/demo-v2.rl</code>. Each reader gets a region of it; pick one to light it on the plan.') + `
      <div class="stat-row">
        <div class="stat"><b>${fmt(world.nodes.length)}</b><span>items</span></div>
        <div class="stat"><b>${fmt(world.edgeCount)}</b><span>typed links</span></div>
        <div class="stat"><b>8</b><span>projects, one of them private</span></div>
        <div class="stat"><b>${fmt(counts.Ticket)}</b><span>tickets, ${fmt(counts.Commit)} commits</span></div>
        <div class="stat"><b>${fmt(counts.Decision)}</b><span>decisions, ${fmt(counts.Doc)} docs, ${fmt(counts.Person)} people</span></div>
      </div>
      <div class="section cols-side">
        <div>
          <h2 class="h2">Readers and their regions</h2>
          <div class="agents" style="margin-top:12px">${AGENTS.map((a) => `
            <button class="agent-row" data-agent="${a.id}" style="all:unset;display:grid;grid-template-columns:inherit;cursor:pointer" aria-pressed="${a.id === ui.overviewAgent}">
            </button>`).join('')}</div>
        </div>
        <div class="plan" id="ov-plan" style="height:360px;border-radius:18px;background:var(--sunk)"><canvas></canvas></div>
      </div>
      <div class="section">
        <h2 class="h2">What each reader can see, by project</h2>
        <p class="muted">Counted from the regions stored in the file. Leadership is the owner’s private project: no crew reader has a single item of it.</p>
        <div class="scroll"><table class="table matrix">
          <thead><tr><th>Project</th>${ids.map((id) => `<th class="r">${esc(agentName(id))}</th>`).join('')}</tr></thead>
          <tbody>${rows.map((key) => {
            const list = byHome[key] || [];
            return `<tr class="${key === 'LDR' ? 'is-private' : ''}"><td>${esc(PROJECTS[key])}${key === 'LDR' ? ' <span class="tag-private">private</span>' : ''}</td>${ids.map((id) => {
              const c = list.filter((x) => sees(id, x)).length;
              return `<td class="r${c ? '' : ' zero'}"><div class="cell"><b class="num">${fmt(c)}</b><div class="bar${key === 'LDR' && c ? ' is-private' : ''}"><i style="width:${pct(c, list.length)}%"></i></div></div></td>`;
            }).join('')}</tr>`;
          }).join('')}</tbody>
        </table></div>
      </div>`;
    // agent rows (built as real buttons, then filled)
    $$('.agent-row', main).forEach((b) => {
      const a = AGENTS.find((x) => x.id === b.dataset.agent);
      const n = regionSize(a.id);
      b.setAttribute('style', '');
      b.className = 'agent-row';
      b.innerHTML = `<span class="agent-name"><b>${esc(a.name)}</b><span>${esc(a.role)}${a.link ? ', <code>' + esc(a.link) + '</code>' : ''}</span></span>
        <span class="bar${a.id === 'open' ? ' is-open' : ''}"><i style="width:${pct(n, world.nodes.length)}%"></i></span>
        <span class="r">${fmt(n)}</span>`;
      b.style.cssText = 'background:none;border:0;border-bottom:1px solid var(--line);text-align:left;cursor:pointer;width:100%;color:inherit;font:inherit;border-radius:0';
      if (a.id === ui.overviewAgent) b.style.background = 'var(--scoped-soft)';
      b.addEventListener('click', () => { ui.overviewAgent = a.id; SCREENS.overview.render(main); });
    });
    regionPlan($('#ov-plan', main), ui.overviewAgent);
  } },

  who: { title: 'Who can see', group: 'Look', icon: 'who', render(main) {
    const id = ui.whoItem;
    const n = world.byId.get(id);
    const known = world.who[id];
    const rows = AGENTS.map((a) => {
      const yes = sees(a.id, id);
      let path = null;
      if (yes && a.scope && known) {
        const hit = known.find((k) => k.region === world.regions[a.scope]?.id);
        path = hit && hit.path;
      }
      if (yes && a.scope && !path) path = pathInRegion(a.id, id);
      return { a, yes, path };
    });
    const count = rows.filter((r) => r.yes).length;
    main.innerHTML = head('Who can see', 'Pick an item to see which readers have it, and the path each one reaches it by. Pick a reader to see its whole region.',
      `<label class="field"><span>Item</span><select class="select" id="who-item">${PICKS.map((p) => `<option${p === id ? ' selected' : ''}>${esc(p)}</option>`).join('')}${PICKS.includes(id) ? '' : `<option selected>${esc(id)}</option>`}</select></label>
       <label class="field"><span>Or type a key</span><input class="input" id="who-find" placeholder="QRY-12, D-104, docs/..." style="width:200px"></label>`) + `
      <div class="cols-side">
        <div class="card card-flat">
          <div class="item-card">
            <span class="chip${n?.home === 'LDR' ? ' chip-private' : ''}">${esc(id)}</span>
            <h2 class="item-title">${esc(n ? n.t || n.k : 'Not in this store')}</h2>
            <p class="muted">${esc(n ? n.l : '')}${n && n.home !== 'people' ? ' in ' + esc(PROJECTS[n.home]) : ''}${n?.s ? ', ' + esc(n.s) : ''}${n?.home === 'LDR' ? ' <span class="tag-private">private</span>' : ''}</p>
            <p><strong>${count} of ${AGENTS.length}</strong> readers can see it.</p>
          </div>
          <div>${rows.map(({ a, yes, path }) => `
            <div class="sight ${yes ? 'yes' : 'no'}">${icon(yes ? 'yes' : 'no')}
              <div class="sight-body"><div><strong>${esc(a.name)}</strong> <span class="muted">${esc(a.role)}</span></div>
              ${yes ? (a.scope ? (path ? pathHtml(path, { target: id }) : '<span class="muted">In its region.</span>') : '<span class="muted">The open link reads the whole store.</span>')
                    : `<span class="muted">Outside its region. <a href="#app/why" data-why="${a.id}">Why not</a></span>`}</div>
            </div>`).join('')}</div>
        </div>
        <div class="card card-flat">
          <label class="field"><span>A reader’s region</span><select class="select" id="who-agent">${agentOptions(AGENTS.map((a) => a.id), ui.whoAgent)}</select></label>
          <div class="plan" id="who-plan" style="height:340px;border-radius:14px;background:var(--sunk)"><canvas></canvas></div>
          <div id="who-labels"></div>
        </div>
      </div>
      <details class="more"><summary>The Cypher</summary><div class="code">${esc(`MATCH (g:EwRegion)-[s:SEES]->(n:${n ? n.l : 'Ticket'} {_id: '${id}'})\nRETURN g.id AS region, s.depth AS depth ORDER BY region`)}</div></details>`;
    const r = regionOf(ui.whoAgent);
    const byLabel = {};
    for (const x of world.nodes) if (!r || r.set.has(x.id)) byLabel[x.l] = (byLabel[x.l] || 0) + 1;
    $('#who-labels', main).innerHTML = `<div class="facts">${Object.keys(LABEL_ORDER).map((l) => `<dt>${l}</dt><dd class="num">${fmt(byLabel[l] || 0)}</dd>`).join('')}<dt>In all</dt><dd class="num"><strong>${fmt(regionSize(ui.whoAgent))}</strong> of ${fmt(world.nodes.length)}</dd></div>`;
    regionPlan($('#who-plan', main), ui.whoAgent, id);
    $('#who-item', main).addEventListener('change', (e) => { ui.whoItem = e.target.value; SCREENS.who.render(main); });
    $('#who-agent', main).addEventListener('change', (e) => { ui.whoAgent = e.target.value; SCREENS.who.render(main); });
    $('#who-find', main).addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      const hit = findNode(e.target.value);
      if (hit) { ui.whoItem = hit.id; SCREENS.who.render(main); } else e.target.setCustomValidity('No item with that key'), e.target.reportValidity();
    });
    $$('[data-why]', main).forEach((a) => a.addEventListener('click', () => { ui.whyAgent = a.dataset.why; if (PICKS.includes(id)) ui.whyItem = id; }));
  } },

  why: { title: 'Why not', group: 'Look', icon: 'why', render(main) {
    const ag = AGENTS.find((a) => a.id === ui.whyAgent);
    const sentence = world.why[ag.scope]?.[ui.whyItem] || '';
    const inside = sees(ag.id, ui.whyItem);
    const path = pathFromSentence(sentence);
    const wrong = (sentence.match(/; ([A-Z_]+) \((?:in|out)\) goes the wrong way/) || [])[1];
    const excluded = /excludes/.test(sentence);
    const region = world.regions[ag.scope];
    const n = world.byId.get(ui.whyItem);
    const rule = world.scopes[ag.scope].rule;
    main.innerHTML = head('Why not', 'Why a reader cannot see an item: the first rule of its scope that keeps the item out, the path that shows it, and the statement that checks it.',
      `<label class="field"><span>Reader</span><select class="select" id="why-agent">${agentOptions(['crew', 'mira', 'quinn', 'scout'], ag.id)}</select></label>
       <label class="field"><span>Item</span><select class="select" id="why-item">${PICKS.map((p) => `<option${p === ui.whyItem ? ' selected' : ''}>${esc(p)}</option>`).join('')}</select></label>`) + `
      <div class="cols-side">
        <div class="card">
          <p class="verdict${inside ? '' : ' is-out'}">${inside ? `${esc(ui.whyItem)} is inside ${esc(ag.name)}’s region.` : `${esc(ag.name)} cannot see ${esc(ui.whyItem)}.`}</p>
          <p class="muted">${esc(n ? (n.t || n.k) : '')}${n?.home === 'LDR' ? ' <span class="tag-private">private</span>' : ''}</p>
          ${path ? `<div><p class="label" style="margin-bottom:8px">${excluded ? 'The fence reaches it' : inside ? 'Its path from a start point' : 'The nearest path, and the step the rule refuses'}</p>${pathHtml(path, { target: ui.whyItem, wrong })}</div>` : ''}
          <p class="reason">${esc(sentence)}</p>
          <p class="faint" style="font-size:13px">The engine’s own sentence, from <code>edgewise why-not</code>.</p>
        </div>
        <div class="card card-flat">
          <h3 class="h3">The check, as Relate runs it</h3>
          <div class="code">${esc(`MATCH (:EwRegion {id: '${region.id}'})-[s:SEES]->(n:${n ? n.l : 'Ticket'} {_id: '${ui.whyItem}'})\nRETURN s.depth AS depth`)}</div>
          <p style="font-size:14px">${inside ? 'One row: it is a member.' : 'No row: it is not a member, so for this reader the item does not exist. It is never returned, counted in a score or named in an error.'}</p>
          ${rule.region && rule.region.exclude ? `<h3 class="h3" style="margin-top:8px">The fence in ${esc(ag.name)}’s scope</h3>
          <div class="code">${esc(`[region.exclude]\nstart = ${JSON.stringify(rule.region.exclude.start)}\ndepth = ${rule.region.exclude.depth}\n\n[region.exclude.relationships]\n${Object.entries(rule.region.exclude.relationships || {}).map(([k, v]) => `${k} = "${v}"`).join('\n')}`)}</div>` : ''}
        </div>
      </div>`;
    $('#why-agent', main).addEventListener('change', (e) => { ui.whyAgent = e.target.value; SCREENS.why.render(main); });
    $('#why-item', main).addEventListener('change', (e) => { ui.whyItem = e.target.value; SCREENS.why.render(main); });
  } },

  grants: { title: 'Grants and scopes', group: 'Look', icon: 'grants', render(main) {
    const arrow = { in: '←', out: '→', both: '↔' };
    const card = (a) => {
      const sc = world.scopes[a.scope];
      const r = sc.rule, reg = r.region || {}, ex = reg.exclude, lim = r.limits || {};
      return `<article class="card">
        <div class="grant-head"><h2 class="h2">${esc(a.name)}</h2><span class="chip chip-scoped">${fmt(regionSize(a.id))} items</span></div>
        <p>${esc(r.description || a.note || '')}</p>
        <dl class="facts">
          <dt>Starts at</dt><dd>${(reg.start || []).map((s) => `<span class="chip">${esc(s)}</span>`).join(' ')}</dd>
          <dt>Goes</dt><dd>${reg.depth} link${reg.depth === 1 ? '' : 's'} deep</dd>
          <dt>Kinds</dt><dd>${(r.labels || []).join(', ')}</dd>
          <dt>Follows</dt><dd><div class="links-list">${Object.entries(r.relationships || {}).map(([k, v]) => `<span class="chip" title="${v}">${esc(k)} ${arrow[v] || ''}</span>`).join('')}</div></dd>
          ${r.properties ? `<dt>Fields</dt><dd>${Object.entries(r.properties).map(([l, f]) => `${esc(l)}: ${esc(f.join(', '))}`).join('<br>')}</dd>` : ''}
          ${ex ? `<dt>Never enters</dt><dd><span class="chip chip-private">${esc(ex.start.join(', '))}</span> and what it reaches in ${ex.depth} steps along ${esc(Object.keys(ex.relationships || {}).join(', '))}</dd>` : ''}
          ${a.tools ? `<dt>Tools</dt><dd>${a.tools.join(', ')}</dd>` : ''}
          ${a.expires ? `<dt>Expires</dt><dd>${esc(a.expires)}</dd>` : ''}
        </dl>
        <div class="limits">
          <div><b>${fmt(lim.max_items_per_session)}</b><span>items a session</span></div>
          <div><b>${fmt(lim.max_chars_per_session)}</b><span>characters a session</span></div>
          <div><b>${fmt(lim.max_hops_per_session)}</b><span>hops a session</span></div>
          <div><b>${fmt(lim.max_items_per_call)}</b><span>items a call</span></div>
        </div>
        <details class="more"><summary>The scope file</summary><div class="code">${esc(sc.toml.replace(/\n{3,}/g, '\n\n'))}</div></details>
      </article>`;
    };
    main.innerHTML = head('Grants and scopes', 'Each reader holds a Ratchet grant pinned to one scope. The scope says what the region is; the gate checks the grant before every call. ← follows a link backwards, → forwards, ↔ both ways.') +
      `<div class="grant-grid">${AGENTS.filter((a) => a.scope).map(card).join('')}</div>
       <div class="section card card-flat"><div class="grant-head"><h2 class="h2">Open link</h2><span class="chip chip-open">${fmt(world.nodes.length)} items</span></div>
       <p>No region: every label, every link in both directions, every field. It stands in for Relate’s own MCP server, so the two links can be asked the same question.</p></div>`;
  } },

  walks: { title: 'Walks and receipts', group: 'Record', icon: 'walks', render(main) {
    const rc = world.receipts;
    const agents = [...new Set(rc.map((r) => r.agent))];
    const calls = (ag) => rc.filter((r) => r.agent === ag && r.decision !== 'ALLOW');
    const walkCard = (ag) => {
      const cs = calls(ag);
      const seen = new Set(cs.flatMap((c) => (c.args && c.args.nodes) || []));
      const denied = cs.filter((c) => c.decision === 'DENY').length;
      return `<button class="walk-pick" type="button" data-walk="${esc(ag)}" aria-pressed="${ag === ui.walk}"><b>${esc(ag)}</b><span class="num">${cs.length} calls</span><span>${seen.size} items shown${denied ? `, <span style="color:var(--private)">${denied} refused</span>` : ''}</span><span class="hash">${esc(cs[0]?.args?.session_id || '')}</span></button>`;
    };
    const steps = calls(ui.walk);
    const t = (s) => new Date(s * 1000).toISOString().slice(11, 19);
    const filtered = rc.filter((r) => (ui.rcAgent === 'all' || r.agent === ui.rcAgent) && (ui.rcDecision === 'all' || r.decision === ui.rcDecision));
    main.innerHTML = head('Walks and receipts', 'What each agent asked and what it was shown, from the hash-chained audit log. These are the crew example’s scripted calls: real calls through the real gate, chosen in advance, no model.') + `
      <div class="cols-side cols-walk">
        <div class="walk-list">${agents.map(walkCard).join('')}</div>
        <div class="card card-flat">
          <h2 class="h2">${esc(ui.walk)}’s walk</h2>
          <div class="trace">${steps.map((c, i) => {
            const a = c.args || {};
            const denied = c.decision === 'DENY';
            return `<div class="trace-step ${denied ? 'denied' : 'ok'}"><span class="trace-dot">${i + 1}</span><div class="trace-body">
              <div class="trace-line"><code>${esc(c.tool_name)}</code>${denied ? `<span class="tag-private" style="color:var(--private)">refused by the gate</span><span class="muted">${esc(c.reason_code)}: this grant does not cover that call</span>`
                : `<span class="muted num">${fmt(a.items || 0)} items, ${fmt(a.chars || 0)} characters</span>${a.budget ? `<span class="faint num">left: ${a.budget.items_left} items, ${fmt(a.budget.chars_left)} characters, ${a.budget.hops_left} hops</span>` : ''}`}</div>
              ${(a.nodes || []).length ? `<div class="trace-nodes">${a.nodes.map((id) => `<span class="chip" title="${esc(titleOf(id))}">${esc(id)}</span>`).join('')}</div>` : ''}
              ${(a.nodes || []).length ? `<p class="muted" style="font-size:13.5px">${esc(titleOf(a.nodes[0]))}${a.nodes.length > 1 ? ' and ' + (a.nodes.length - 1) + ' more' : ''}</p>` : ''}
            </div></div>`;
          }).join('')}</div>
        </div>
      </div>
      <div class="section">
        <div class="screen-head" style="margin-bottom:14px"><div><h2 class="h2">The audit log</h2><p class="muted" style="margin-top:6px">One receipt per decision. Each names the hash of the one before it.</p></div>
          <div class="screen-tools">
            <label class="field"><span>Agent</span><select class="select" id="rc-agent"><option value="all">All agents</option>${agents.map((a) => `<option${a === ui.rcAgent ? ' selected' : ''}>${esc(a)}</option>`).join('')}</select></label>
            <label class="field"><span>Decision</span><select class="select" id="rc-dec">${['all', 'ALLOW', 'RESULT', 'DENY'].map((d) => `<option value="${d}"${d === ui.rcDecision ? ' selected' : ''}>${d === 'all' ? 'All decisions' : d}</option>`).join('')}</select></label>
            <button class="btn" id="rc-verify" type="button">Check the chain</button>
          </div></div>
        <p class="verify-out" id="rc-out" aria-live="polite"></p>
        <div class="scroll"><table class="table">
          <thead><tr><th>#</th><th>Time, UTC</th><th>Agent</th><th>Tool</th><th>Decision</th><th class="r">Items</th><th>Hash</th><th>Before it</th></tr></thead>
          <tbody>${filtered.map((r) => `<tr${r.decision === 'DENY' ? ' style="background:var(--private-soft)"' : ''}><td class="num">${rc.indexOf(r) + 1}</td><td class="num">${t(r.timestamp)}</td><td>${esc(r.agent)}</td><td><code>${esc(r.tool_name)}</code></td>
            <td>${r.decision === 'DENY' ? '<span class="tag-private">DENY</span>' : esc(r.decision)}</td><td class="r">${r.args && typeof r.args === 'object' ? fmt(r.args.items || 0) : ''}</td>
            <td class="hash">${esc(r.entry_hash.slice(0, 10))}</td><td class="hash">${esc(r.prev_hash.slice(0, 10))}</td></tr>`).join('')}</tbody>
        </table></div>
      </div>`;
    $$('[data-walk]', main).forEach((b) => b.addEventListener('click', () => { ui.walk = b.dataset.walk; SCREENS.walks.render(main); }));
    $('#rc-agent', main).addEventListener('change', (e) => { ui.rcAgent = e.target.value; SCREENS.walks.render(main); });
    $('#rc-dec', main).addEventListener('change', (e) => { ui.rcDecision = e.target.value; SCREENS.walks.render(main); });
    $('#rc-verify', main).addEventListener('click', () => {
      let ok = rc[0].prev_hash === '0'.repeat(64), bad = null;
      for (let i = 1; i < rc.length && ok; i++) if (rc[i].prev_hash !== rc[i - 1].entry_hash) { ok = false; bad = i + 1; }
      const out = $('#rc-out', main);
      out.className = 'verify-out' + (ok ? ' ok' : '');
      out.innerHTML = ok ? `${icon('yes').replace('<svg', '<svg width="18" height="18"')} ${rc.length} receipts, each names the one before it: the chain is intact.` : `The chain breaks at receipt ${bad}.`;
    });
  } },

  crew: { title: 'Crew Org Chart', group: 'Crew', icon: 'crew', render(main) {
    const role = (id) => {
      const a = AGENTS.find((x) => x.id === id);
      return `<div class="card" style="max-width:300px;width:100%">
        <div class="grant-head"><h3 class="h2" style="font-size:28px">${esc(a.name)}</h3><span class="chip chip-scoped">${fmt(regionSize(id))} items</span></div>
        <p class="muted" style="font-size:14px">${esc(a.role)}${a.reports ? ', reports to ' + esc(a.reports) : ''}</p>
        <div class="links-list">${a.tools.map((t) => `<span class="chip">${esc(t)}</span>`).join('')}</div>
        <p class="faint" style="font-size:13px">Grant active, expires ${esc(a.expires)}</p></div>`;
    };
    const check = (k, [text, ok]) => `<div class="check"><span class="muted">${k}</span><b class="${ok ? 'allow' : 'deny'}">${esc(text)}</b></div>`;
    main.innerHTML = head('Crew Org Chart', 'A crew of three, imported from its CrewAI files onto world v2. Every permission on the chart is read from what is enforced, never from the crew’s own config. The org chart describes; the gate enforces.') + `
      <div class="card card-flat" style="justify-items:center;gap:0;padding:26px 16px">
        ${role('mira')}
        <svg width="100%" height="44" viewBox="0 0 400 44" preserveAspectRatio="none" aria-hidden="true" style="max-width:640px"><path d="M200 0V20M100 44V20H300V44" fill="none" stroke="var(--line-3)" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>
        <div class="cols-2" style="width:100%;max-width:640px;justify-items:center;gap:16px">${role('quinn')}${role('scout')}</div>
        <p class="faint" style="font-size:13px;margin-top:16px">REPORTS_TO and SUPERVISES describe the crew. MAY_USE_TOOL and MAY_READ_DATA come from each grant.</p>
      </div>
      <div class="section q-list">
        <div class="q"><span class="q-num">1. Who can read it?</span>
          <p><code>edgewise crew who-can-read Decision:D-527</code>: <strong>1 of 3 roles can read it.</strong> Cannot read it: quinn, scout.</p>
          ${pathHtml('Project:TLY <-IN_PROJECT- Ticket:TLY-155 <-DECIDED_IN- Decision:D-527', { target: 'Decision:D-527' })}
          <p class="muted">And the private project: <code>crew who-can-read LDR</code> answers that of its 240 items, no role reads any.</p>
        </div>
        <div class="q"><span class="q-num">2. May this call run?</span>
          ${CAN.map((c) => `<div class="card card-flat" style="gap:10px"><p><code>${esc(c.ask)}</code></p><p class="${c.ok ? '' : ''}" style="color:${c.ok ? 'var(--good)' : 'var(--private)'};font-weight:600">${esc(c.verdict)}</p>
            <div class="checks">${check('The gate, Ratchet', c.gate)}${check('The walker’s members', c.node)}${check('The org chart', c.chart)}</div>
            <p class="faint" style="font-size:13px">The org chart agrees with the gate and the walker.</p></div>`).join('')}
        </div>
        <div class="q"><span class="q-num">3. Granted against used</span>
          <p>After a run, one Cypher statement sets what each role was granted against what its receipts show it used. <a href="#app/ledger">Open the ledger</a> or <a href="#app/ratchet">narrow a grant</a>.</p>
        </div>
      </div>`;
  } },

  ledger: { title: 'Ledger', group: 'Crew', icon: 'ledger', render(main) {
    main.innerHTML = head('Ledger', 'The receipts mirrored into a Relate graph, beside the org chart. What each role used, set against what it was allowed, the last 30 days.') + `
      <div class="scroll"><table class="table">
        <thead><tr><th>Role</th><th class="r">Questions</th><th class="r">Calls</th><th class="r">Refused</th><th style="min-width:200px">Items seen, of its region</th><th class="r">Tools</th><th class="r">Kinds</th><th class="r">Links</th></tr></thead>
        <tbody>${DRIFT.map((d) => `<tr><td><strong>${d.role}</strong></td><td class="r">${d.questions}</td><td class="r">${d.calls}</td><td class="r"${d.denied ? ' style="color:var(--private)"' : ''}>${d.denied}</td>
          <td><div style="display:grid;gap:5px"><span class="num">${d.seen} of ${fmt(d.region)}</span><div class="bar"><i style="width:${Math.max(1.5, pct(d.seen, d.region))}%"></i></div></div></td>
          <td class="r">${d.tools[0]} of ${d.tools[1]}</td><td class="r">${d.labels[0]} of ${d.labels[1]}</td><td class="r">${d.links[0]} of ${d.links[1]}</td></tr>`).join('')}</tbody>
      </table></div>
      <div class="section cols-2">
        <div><h2 class="h2">Granted, never used</h2><ul style="display:grid;gap:10px;margin-top:14px">${DRIFT.map((d) => `<li><strong>${d.role}</strong>: <span class="muted">${esc(d.never)}</span></li>`).join('')}</ul>
          <h2 class="h2" style="margin-top:28px">Refused by the gate</h2><p style="margin-top:10px"><strong>scout</strong>: 1 call to <code>walk</code>, outside its grant.</p></div>
        <div><h2 class="h2">What the ledger holds</h2>
          <div class="cols-2" style="margin-top:14px;gap:20px">
            <dl class="facts">${LEDGER_NODES.map(([k, v]) => `<dt>${k}</dt><dd class="num">${v}</dd>`).join('')}</dl>
            <dl class="facts">${LEDGER_LINKS.map(([k, v]) => `<dt><code>${k}</code></dt><dd class="num">${v}</dd>`).join('')}</dl>
          </div>
          <p class="muted" style="margin-top:12px;font-size:14px">Org nodes and chain nodes never link: the ledger’s check fails if they do.</p></div>
      </div>
      <div class="section"><h2 class="h2">Governance is queries</h2><p class="muted">Each is one statement on the ledger.</p>
        <div class="cols-2">${GOVERNANCE.map((g) => `<div class="card card-flat"><h3 class="h3">${esc(g.q)}</h3><p>${esc(g.a)}</p><details class="more"><summary>Cypher</summary><div class="code">${esc(g.cypher)}</div></details></div>`).join('')}</div>
      </div>`;
  } },

  ratchet: { title: 'Ratchet', group: 'Crew', icon: 'ratchet', render(main) {
    main.innerHTML = head('Ratchet', 'Narrow a grant to what the agent used. The ratchet reads the receipts, keeps every link and start point the agent needed, and offers the narrower grant. Grants only ever narrow.') + `
      <div class="cols-3">${RATCHET.map((r) => {
        const issued = ui.ratchetIssued[r.role];
        const same = r.now === r.next;
        return `<article class="card rat" data-role="${r.role}">
          <div class="grant-head"><h2 class="h2">${r.role}</h2><span class="muted" style="font-size:13.5px">${esc(AGENTS.find((a) => a.id === r.role).role)}</span></div>
          <div class="rat-bars">
            <div class="rat-bar"><span class="muted">Now</span><div class="bar is-open"><i style="width:${pct(r.now, 1055)}%"></i></div><span class="r">${fmt(r.now)}</span></div>
            <div class="rat-bar"><span class="muted">Narrower</span><div class="bar"><i style="width:${pct(r.next, 1055)}%"></i></div><span class="r">${fmt(r.next)}</span></div>
          </div>
          <ul>${r.changes.map(([k, t]) => `<li><em class="${k}">${k}</em><span>${esc(t)}</span></li>`).join('')}</ul>
          ${same ? '' : issued === 'ask' ? `<div class="confirm"><p>Issue this narrower grant to ${r.role}? The current one stops working.</p><div class="hero-actions"><button class="btn btn-primary btn-small" data-act="yes">Issue it</button><button class="btn btn-small" data-act="no">Cancel</button></div></div>`
            : issued === 'yes' ? `<p class="verify-out ok">${icon('yes').replace('<svg', '<svg width="18" height="18"')} Issued as a Ratchet attenuation. The old grant is refused from now on.</p>`
            : `<button class="btn btn-small" data-act="ask" type="button">Issue the narrower grant</button>`}
        </article>`;
      }).join('')}</div>
      <div class="section cols-side">
        <div><h2 class="h2">On the counted bench</h2>
          <p class="muted" style="margin-top:8px">Learned from the recorded calls of 60 test questions and replayed under the narrower grant, with no model.</p>
          <div class="stat-row" style="margin-top:18px">
            <div class="stat"><b>6.8%</b><span>of the grant’s 3,708 items were ever shown (253 to 254)</span></div>
            <div class="stat"><b>58 of 60</b><span>questions come back the same; 2 lose a needed item</span></div>
            <div class="stat"><b>1.6%</b><span>smaller region: it drops links, not items (3,708 to 3,647)</span></div>
          </div></div>
        <div class="card card-flat"><h3 class="h3">Weaker than it looks</h3><p style="font-size:14.5px">Learned from 30 and replayed on the other 30, 24 come back the same, 4 to 5 calls are refused and 6 lose a needed item. <a href="${SRC.ratchet}">Source</a></p></div>
      </div>
      <p class="faint" style="margin-top:28px;font-size:13px">Figures above the bench are from the crew example’s receipts (edgewise ratchet --since 30d). Issuing here is a design state: nothing is sent.</p>`;
    $$('.rat', main).forEach((card) => card.addEventListener('click', (e) => {
      const act = e.target.closest('[data-act]')?.dataset.act;
      if (!act) return;
      ui.ratchetIssued[card.dataset.role] = act === 'no' ? undefined : act;
      SCREENS.ratchet.render(main);
    }));
  } },

  explorer: { title: 'Explorer', group: 'Graph', icon: 'explorer', render(main) {
    main.innerHTML = head('Explorer', 'All 3,949 items, one district per project. Pick a reader to light its region; hover an item to name it, click to open it.',
      `<label class="field"><span>Region</span><select class="select" id="ex-agent">${agentOptions(AGENTS.map((a) => a.id), ui.exAgent)}</select></label>
       <label class="field"><span>Find an item</span><input class="input" id="ex-find" placeholder="QRY-49" style="width:180px"></label>`) + `
      <div class="explorer">
        <div class="plan explorer-plan" id="ex-plan"><canvas></canvas><div class="tooltip" id="ex-tip" hidden></div></div>
        <aside class="explorer-side card" id="ex-side"></aside>
      </div>`;
    const box = $('#ex-plan', main), tip = $('#ex-tip', main);
    if (screenCanvas) screenCanvas.stop();
    screenCanvas = mountCanvas(box, (st) => {
      if (!st.L) return;
      const r = regionOf(ui.exAgent);
      drawBase(st.ctx, st.L, st.pal, { region: r ? r.set : new Set(world.nodes.map((n) => n.id)) });
      const sel = st.L.pos.get(ui.exNode);
      if (sel) {
        const ctx = st.ctx;
        ctx.lineWidth = 1.2;
        ctx.globalAlpha = 0.8;
        for (const [rel, b] of [...(world.out.get(ui.exNode) || []), ...(world.into.get(ui.exNode) || [])]) {
          const q = st.L.pos.get(b);
          if (!q) continue;
          ctx.strokeStyle = world.byId.get(b).home === 'LDR' ? st.pal.priv : st.pal.text;
          ctx.beginPath(); ctx.moveTo(sel.x, sel.y); ctx.lineTo(q.x, q.y); ctx.stroke();
        }
        ctx.globalAlpha = 1;
        ctx.beginPath(); ctx.arc(sel.x, sel.y, 8, 0, 6.2832); ctx.fillStyle = st.pal.board; ctx.fill(); ctx.lineWidth = 2.6; ctx.strokeStyle = st.pal.scoped; ctx.stroke();
        pill(ctx, st.L, keyOf(ui.exNode), sel.x, sel.y - 20, st.pal.scoped, st.pal.board);
      }
      // a grid of buckets, to find the item under the pointer
      st.buckets = new Map();
      for (const [id, p] of st.L.pos) {
        const k = Math.floor(p.x / 12) + ',' + Math.floor(p.y / 12);
        if (!st.buckets.has(k)) st.buckets.set(k, []);
        st.buckets.get(k).push([id, p]);
      }
    });
    const hit = (e) => {
      const st = screenCanvas, rect = box.getBoundingClientRect();
      const zb = zoomOf(box), x = (e.clientX - rect.left) / zb, y = (e.clientY - rect.top) / zb;
      let best = null, bd = 9;
      const cx = Math.floor(x / 12), cy = Math.floor(y / 12);
      for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) for (const [id, p] of st.buckets?.get(cx + i + ',' + (cy + j)) || []) {
        const d = Math.hypot(p.x - x, p.y - y);
        if (d < bd) { bd = d; best = id; }
      }
      return { id: best, x, y };
    };
    box.addEventListener('mousemove', (e) => {
      const h = hit(e);
      if (!h.id) { tip.hidden = true; return; }
      tip.hidden = false;
      tip.innerHTML = `<b>${esc(h.id)}</b>${esc(titleOf(h.id))}`;
      tip.style.left = Math.min(box.clientWidth - 290, h.x + 14) + 'px';
      tip.style.top = h.y + 14 + 'px';
    });
    box.addEventListener('mouseleave', () => { tip.hidden = true; });
    box.addEventListener('click', (e) => { const h = hit(e); if (h.id) select(h.id); });
    const select = (id) => { ui.exNode = id; side(); screenCanvas.redraw(); };
    const side = () => {
      const n = world.byId.get(ui.exNode);
      const links = [...(world.out.get(n.id) || []).map(([r, b]) => [r, '→', b]), ...(world.into.get(n.id) || []).map(([r, b]) => [r, '←', b])];
      $('#ex-side', main).innerHTML = `<span class="chip${n.home === 'LDR' ? ' chip-private' : ''}">${esc(n.id)}</span>
        <h2 class="item-title" style="font-size:26px">${esc(n.t || n.k)}</h2>
        <p class="muted">${esc(n.l)}${n.home !== 'people' ? ' in ' + esc(PROJECTS[n.home]) : ''}${n.s ? ', ' + esc(n.s) : ''}${n.home === 'LDR' ? ' <span class="tag-private">private</span>' : ''}</p>
        <div><p class="label" style="margin-bottom:6px">Seen by</p><div class="links-list">${AGENTS.map((a) => `<span class="chip ${sees(a.id, n.id) ? 'chip-scoped' : ''}" style="${sees(a.id, n.id) ? '' : 'opacity:.55;text-decoration:line-through'}">${esc(a.name)}</span>`).join('')}</div></div>
        <div><p class="label" style="margin-bottom:6px">${links.length} links</p><div class="link-rows">${links.map(([r, d, b]) => `<button type="button" data-go="${esc(b)}"><code>${d} ${esc(r)}</code><span${world.byId.get(b).home === 'LDR' ? ' style="color:var(--private)"' : ''}>${esc(keyOf(b))} ${esc(titleOf(b)).slice(0, 60)}</span></button>`).join('')}</div></div>
        <a class="btn btn-small" href="#app/who" id="ex-who">Who can see it</a>`;
      $$('[data-go]', main).forEach((b) => b.addEventListener('click', () => select(b.dataset.go)));
      $('#ex-who', main).addEventListener('click', () => { ui.whoItem = n.id; });
    };
    side();
    $('#ex-agent', main).addEventListener('change', (e) => { ui.exAgent = e.target.value; screenCanvas.redraw(); });
    $('#ex-find', main).addEventListener('keydown', (e) => { if (e.key === 'Enter') { const n = findNode(e.target.value); if (n) select(n.id); } });
  } },

  million: { title: 'At a million items', group: 'Graph', icon: 'million', render(main) {
    main.innerHTML = head('At a million items', 'Measured on Dec 4 on the backend VM, one cloud machine with 16 vCPUs and 62 GB. Every brief and every search answer compared was identical before and after these changes. Only world v2’s accuracy was measured; the real-data stores were timed only.') + `
      <div class="stat-row">${MILLION_STORES.map((s) => `<div class="stat"><b>${s.n}</b><span>${esc(s.what)}</span></div>`).join('')}</div>
      <div class="section scroll"><table class="table">
        <thead><tr><th>At 1M items</th><th>Before</th><th>Now</th></tr></thead>
        <tbody>${MILLION_TABLE.map(([a, b, c]) => `<tr><td>${esc(a)}</td><td class="muted">${esc(b)}</td><td><strong>${esc(c)}</strong></td></tr>`).join('')}</tbody>
      </table></div>
      <div class="section cols-2">
        <div class="card card-flat"><h3 class="h3">What Relate runs</h3><p>Computing the region in Cypher and storing it as SEES links; every read template, joined to the region; each tile, a small Relate store of up to 256 members, read with one query when a walk first needs it; and for find, the region index, where vector search and rank fusion run.</p></div>
        <div class="card card-flat"><h3 class="h3">What Edgewise’s own code does</h3><p>The tile map and cache that decide which tile to open; the brief’s planner and its path engine over the rows the tiles return; and keyword scores from saved postings, which reproduce Relate’s english analyzer and BM25 bit for bit.</p></div>
      </div>
      <div class="section card"><h3 class="h3">What is still slow</h3><p>The first keyword search on a region, ever, builds the search index and saves it: about 4 minutes at 1M (228 to 236 s). A new process that finds the saved index answers its first search in 50 to 59 s; every search after it takes 66 to 107 ms. A hub question’s first read takes up to 5.3 s; asked again, 50 ms.</p>
        <p><a href="${SRC.million}">Every number, and the records behind it</a></p></div>`;
  } },

  settings: { title: 'Settings and connections', group: 'Setup', icon: 'settings', render(main) {
    const links = [
      { name: 'edgewise-scoped', url: 'http://127.0.0.1:7470/mcp/scoped', what: 'The crew’s region: 3,708 items, never Leadership.', cls: 'chip-scoped' },
      { name: 'edgewise-open', url: 'http://127.0.0.1:7470/mcp/open', what: 'The whole world: 3,949 items, Leadership included.', cls: 'chip-open' },
    ];
    main.innerHTML = head('Settings and connections', 'Two MCP links on the demo server, one store, and the settings with the layer that set each one.') + `
      <div class="cols-2">${links.map((l) => `<div class="card">
        <div class="grant-head"><h2 class="h2">${esc(l.name)}</h2><span class="nav-live"><i></i>Answering</span></div>
        <p>${esc(l.what)}</p>
        <div class="code" style="white-space:pre-wrap;overflow-wrap:anywhere">claude mcp add --transport http ${esc(l.name)} ${esc(l.url)}</div>
        <div class="hero-actions"><button class="btn btn-small" type="button" data-copy="claude mcp add --transport http ${esc(l.name)} ${esc(l.url)}">Copy the command</button><span class="chip ${l.cls}">${esc(l.url.replace('http://127.0.0.1:7470', ''))}</span></div>
      </div>`).join('')}</div>
      <div class="section cols-side">
        <div><h2 class="h2">Grants</h2><div class="scroll"><table class="table" style="margin-top:12px">
          <thead><tr><th>Agent</th><th>Scope</th><th class="r">Region</th><th>Grant</th><th>Expires</th></tr></thead>
          <tbody>${AGENTS.filter((a) => a.expires).map((a) => `<tr><td><strong>${a.name}</strong></td><td><code>scopes/v2/${a.id}.toml</code></td><td class="r">${fmt(regionSize(a.id))}</td><td style="color:var(--good)">active</td><td class="num">${a.expires}</td></tr>`).join('')}</tbody>
        </table></div></div>
        <div class="card card-flat"><h3 class="h3">The store</h3><dl class="facts"><dt>File</dt><dd><code>data/demo-v2.rl</code></dd><dt>Id</dt><dd><code>world-v2-seed-7-scale-1</code></dd><dt>Items</dt><dd>${fmt(world.nodes.length)}</dd><dt>Links</dt><dd>${fmt(world.edgeCount)}</dd><dt>Server</dt><dd><code>edgewise demo</code> on port 7470</dd></dl></div>
      </div>
      <div class="section"><h2 class="h2">Settings</h2><p class="muted">From <code>edgewise settings show</code>. The later layer wins; a value that widens what an agent gets needs a seal.</p>
        <div class="scroll"><table class="table"><thead><tr><th>Key</th><th>Value</th><th>Set by</th></tr></thead>
        <tbody>${SETTINGS_ROWS.map(([k, v, s]) => `<tr><td><code>${k}</code></td><td><strong>${v}</strong></td><td class="muted">${esc(s)}</td></tr>`).join('')}</tbody></table></div></div>`;
    $$('[data-copy]', main).forEach((b) => b.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; } catch (e) { b.textContent = 'Select the line above to copy'; }
    }));
  } },
};

function findNode(text) {
  const q = String(text).trim().toLowerCase();
  if (!q) return null;
  return world.nodes.find((n) => n.id.toLowerCase() === q || n.k.toLowerCase() === q)
    || world.nodes.find((n) => n.id.toLowerCase().endsWith(':' + q))
    || world.nodes.find((n) => (n.t || '').toLowerCase().includes(q));
}

function renderNav(current) {
  const groups = {};
  for (const [id, s] of Object.entries(SCREENS)) (groups[s.group] = groups[s.group] || []).push([id, s]);
  $('#app-nav').innerHTML = `<a class="brand" href="#home"><svg class="brand-mark" style="color:var(--scoped)"><use href="#i-mark"/></svg>Edgewise</a>
    <p class="nav-store">world v2, <code>data/demo-v2.rl</code><br>${world.ready ? fmt(world.nodes.length) + ' items, 5 readers' : 'Loading the store'}</p>
    ${Object.entries(groups).map(([g, list]) => `<p class="nav-group">${g}</p>${list.map(([id, s]) => `<a class="nav-item" href="#app/${id}"${id === current ? ' aria-current="page"' : ''}>${icon(s.icon)}${esc(s.title)}</a>`).join('')}`).join('')}
    <div class="nav-foot"><a class="nav-item" href="#compare">${icon('compare')}Compare side by side</a><span class="nav-live"><i></i>Demo server answering on 7470</span></div>`;
  const sel = $('#phone-screen');
  sel.innerHTML = Object.entries(SCREENS).map(([id, s]) => `<option value="${id}"${id === current ? ' selected' : ''}>${esc(s.title)}</option>`).join('') + '<option value="compare">Compare side by side</option>';
}
$('#phone-screen').addEventListener('change', (e) => { location.hash = e.target.value === 'compare' ? '#compare' : '#app/' + e.target.value; });

function renderScreen(id) {
  const main = $('#screen');
  renderNav(id);
  if (screenCanvas) { screenCanvas.stop(); screenCanvas = null; }
  if (!world.ready) {
    main.innerHTML = `<div class="empty">${world.error ? 'The store could not be loaded: ' + esc(world.error) : 'Loading the store…'}</div>`;
    return;
  }
  try {
    SCREENS[id].render(main);
  } catch (err) {
    console.error(err);
    main.innerHTML = `<div class="empty">This screen hit an error: ${esc(err.message)}</div>`;
  }
}

/* ==================================================================================================
   7. LANDING (#home): a night sky, made for its looks. It is generated, not read from the store: one seed
   gives the same sky on every visit, laid out by the screen's shape, and it draws at once, without waiting
   for any data. 8 to 12 constellations by screen size (8 on a phone, 9 or 10 on an iPad, 11 or 12 on a
   laptop or desktop), a few big, some medium, some small, packed across the whole screen with open sky
   between. Each is linked stars round one to four bright, ringed hubs; bridges of stepping stars join them,
   small constellations fill the gaps, and the Leadership stars sit apart, dark, behind the fence's glow,
   with a keep-out zone round its label so no line or star crosses it. Labels go biggest first, only where
   they fit clear of each other, the scrims and the glow. The light spreads from the first constellation
   along the links in about 2.5 s: quick at first, easing out at the end.
   Speed: the still sky (field stars, the dim stars, the glow) is drawn once into a cache; the links that
   finish are added to that cache in one batched path a frame; a frame is then one image copy, one path for
   the links still growing, one for their bright heads, and a few labels.
   ================================================================================================== */

const LAND = { st: null, gen: null, t0: 0, raf: 0, GROW: 0.3, END: 2.5 };
// The store is fetched and parsed once the sky has drawn, or as soon as the visitor leaves the landing
// (and at the latest after 4 s), so that work never stalls the draw.
let landed;
const LANDED = new Promise((res) => { landed = res; setTimeout(res, 4000); });
const LAND_NAMES = [['QRY', 'Exports and reports'], ['OPS', 'Platform and deploys'], ['IDN', 'Accounts and sign-in'], ['LNT', 'Mobile app'], ['TLY', 'Billing'], ['SRH', 'Search'], ['HLP', 'Help center'],
  ['API', 'Public API'], ['PAY', 'Payments'], ['DOC', 'Docs'], ['DAT', 'Data pipeline'], ['NTF', 'Notifications']];

function buildLand() {
  const canvas = $('#land-sky');
  LAND.st = { canvas, ctx: canvas.getContext('2d', { alpha: false }), w: 0, h: 0, dpr: 1, k: 1, areas: [], placed: [], keep: [] };
  const ro = new ResizeObserver(() => sizeLand());
  ro.observe($('#view-home'));
  ro.observe($('.land-foot'));
  if (document.fonts) document.fonts.ready.then(() => { landTags(LAND.st); sizeLand(); });
}

// A small seeded random source, so the stars sit in the same places on every visit.
function seeded(seed) {
  return () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

// The sky is made again only when its box changes (a new size, or the words below it settling once the
// fonts are in); otherwise a resize just repaints the frame it is on.
function sizeLand() {
  const st = LAND.st, box = $('#view-home');
  const w = box.clientWidth, h = box.clientHeight;
  if (!st || !w || !h) return;
  SKY.c = SKY.c || skyColours();
  landKeepOut(st);
  const area = landArea(w, h), dpr = canvasDpr();
  const key = [w, h, dpr, ...area.map(Math.round)].join(' ');
  if (key !== st.key) {
    st.key = key; st.dpr = dpr; st.w = w; st.h = h;
    st.canvas.width = Math.round(w * dpr);
    st.canvas.height = Math.round(h * dpr);
    LAND.gen = landGen(st, area);
    landTags(st);
    landBase(st);
    landReset(st);
  }
  paintLand(landTime());
}

// Where the constellations go: the whole screen below the nav, edge to edge with a margin, behind the
// words. On a tall screen the words take a band across the foot: the sky stops above them on a phone and
// runs a little way under them on an iPad; on a wide screen it runs under them to the bottom edge.
function landArea(w, h) {
  const view = $('#view-home').getBoundingClientRect(), z = zoomOf($('#view-home'));
  const nav = $('.land-top').getBoundingClientRect(), foot = $('.land-foot').getBoundingClientRect();
  const tall = h > w * 1.05, m = Math.max(18, Math.min(w, h) * 0.035);
  const footTop = (foot.top - view.top) / z, footH = foot.height / z;
  const top = (nav.bottom - view.top) / z + m * 0.5 + 18;
  const bottom = !tall ? h - m : Math.min(h - m, w < 600 ? footTop - 10 : footTop + footH * 0.3);
  return [m, top, w - m, bottom];
}

// What the labels on the sky keep clear of: the brand, the nav, the headline, its line and the buttons.
function landKeepOut(st) {
  const view = $('#view-home').getBoundingClientRect(), z = zoomOf($('#view-home'));
  st.keep = ['.land-top .brand', '.land-top .site-nav', '.land-title', '.land-key', '.land-actions'].map((sel) => {
    const r = $(sel).getBoundingClientRect();
    return { x: (r.left - view.left) / z - 14, y: (r.top - view.top) / z - 22, w: r.width / z + 28, h: r.height / z + 44 };
  }).filter((b) => b.w > 20);
  // the dark ovals behind the words and the buttons (.land-copy::before, .land-actions::before): a name
  // inside one reads dim, so the names and the constellations keep out of their cores
  st.scrims = [['.land-copy', 130, 220, 110, 220], ['.land-actions', 70, 110, 70, 110]].map(([sel, t, r, b, l]) => {
    const q = $(sel).getBoundingClientRect(), x0 = (q.left - view.left) / z - l, y0 = (q.top - view.top) / z - t;
    const W = q.width / z + l + r, H = q.height / z + t + b;
    return { cx: x0 + W / 2, cy: y0 + H / 2, rx: W / 2, ry: H / 2 };
  }).filter((o) => o.rx > 120);
}

// How deep a point sits in the scrims: 0 at an oval's middle, 1 at its rim and beyond.
function scrimDepth(st, x, y) {
  let d = 1;
  for (const o of st.scrims || []) d = Math.min(d, Math.hypot((x - o.cx) / o.rx, (y - o.cy) / o.ry));
  return d;
}

// Nearest-neighbour lookups on a grid of buckets, for the links and for placing things in open sky.
function starGrid(X, Y, cell) {
  const map = new Map(), key = (cx, cy) => cx * 65536 + cy;
  const put = (i) => { const q = key(Math.floor(X[i] / cell), Math.floor(Y[i] / cell)); let b = map.get(q); if (!b) map.set(q, (b = [])); b.push(i); };
  // the n nearest stars to (x, y) that pass ok(j), out to the distance cap
  const near = (x, y, n, cap, ok) => {
    const cx = Math.floor(x / cell), cy = Math.floor(y / cell), best = [];
    for (let ring = 0; ring * cell <= cap + cell; ring++) {
      for (let gx = cx - ring; gx <= cx + ring; gx++) for (let gy = cy - ring; gy <= cy + ring; gy++) {
        if (Math.max(Math.abs(gx - cx), Math.abs(gy - cy)) !== ring) continue;
        const b = map.get(key(gx, gy));
        if (!b) continue;
        for (const j of b) {
          if (ok && !ok(j)) continue;
          const dx = X[j] - x, dy = Y[j] - y, d = Math.sqrt(dx * dx + dy * dy);
          if (d > cap || (best.length === n && d >= best[n - 1][0])) continue;
          if (best.length === n) best.pop();
          let at = best.length;
          while (at > 0 && best[at - 1][0] > d) at--;
          best.splice(at, 0, [d, j]);
        }
      }
      if (best.length === n && best[n - 1][0] <= ring * cell) break;
    }
    return best;
  };
  return { put, near };
}

// How many constellations the screen holds: twelve on a wide screen (eleven at 1280), ten on a landscape
// iPad, nine on a portrait one, eight on a phone.
function landCount(w, h) {
  if (w < 600) return 8;
  if (w < 1280 || h > w * 0.72) return h > w * 1.05 ? 9 : 10;
  return w < 1400 ? 11 : 12;
}

// A name's box on the sky, as skyLabel measures it: the text at (x, y) with its align, padded for the scrim.
function tagBox(st, text, [x, y, align]) {
  const size = Math.round(Math.max(9.5, 10.5 * st.k));
  SKY.font = SKY.font || getComputedStyle(document.body).getPropertyValue('--mono').trim() || 'monospace';
  st.ctx.font = `500 ${size}px ${SKY.font}`;
  const w = st.ctx.measureText(text).width;
  const tx = align === 'center' ? x - w / 2 : align === 'right' ? x - w : x;
  return { x: tx - 3, y: y - size, w: w + 6, h: size + 4, tx, ty: y, size };
}

function landGen(st, [L, T, R, B]) {
  const w = st.w, h = st.h, AW = R - L, AH = B - T, S = Math.min(AW, AH), tall = AH > AW * 1.05;
  const rnd = seeded(2027);
  const k = (st.k = Math.max(0.85, Math.min(1.15, Math.sqrt(w * h) / 1150)));
  const gauss = () => { let u = 0; while (u < 1e-6) u = rnd(); const v = rnd(), r = Math.min(2.6, Math.sqrt(-2 * Math.log(u))); return [r * Math.cos(2 * Math.PI * v), r * Math.sin(2 * Math.PI * v)]; };
  const X = [], Y = [], M = [], grp = [];
  const add = (x, y, m, gi) => { X.push(Math.max(3, Math.min(w - 3, x))); Y.push(Math.max(3, Math.min(h - 3, y))); M.push(m); grp.push(gi); return X.length - 1; };
  const onSky = (x, y) => x > 2 && x < w - 2 && y > 2 && y < h - 2;
  const textBoxes = st.keep.slice(2);   // the headline, its line, the buttons
  const inText = (x, y, pad = 0) => textBoxes.some((b) => x > b.x - pad && x < b.x + b.w + pad && y > b.y - pad && y < b.y + b.h + pad);
  const navBoxes = st.keep.slice(0, 2);   // the brand and the nav: no constellation star behind them
  const inNav = (x, y) => navBoxes.some((b) => x > b.x && x < b.x + b.w && y > b.y && y < b.y + b.h);
  const rectGap = (x, y, b) => Math.hypot(Math.max(b.x - x, 0, x - b.x - b.w), Math.max(b.y - y, 0, y - b.y - b.h));
  const grow = (b, p) => ({ x: b.x - p, y: b.y - p, w: b.w + 2 * p, h: b.h + 2 * p });
  // does the segment a-b pass through box z (Liang-Barsky)
  const segHits = (ax, ay, bx, by, z) => {
    let t0 = 0, t1 = 1;
    const dx = bx - ax, dy = by - ay, P = [-dx, dx, -dy, dy], Q = [ax - z.x, z.x + z.w - ax, ay - z.y, z.y + z.h - ay];
    for (let i = 0; i < 4; i++) {
      if (P[i] === 0) { if (Q[i] < 0) return false; continue; }
      const r = Q[i] / P[i];
      if (P[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; } else { if (r < t0) return false; if (r < t1) t1 = r; }
    }
    return true;
  };

  // Leadership first, apart on the right: its stars, the box of their glow, and where the fence's name
  // goes (the first place clear of the words, as the labels pick it). Nothing else enters that zone: no
  // star of another constellation, and no link crosses it.
  const ls = Math.max(15, Math.min(44, S * 0.048));            // Leadership's spread
  let lx = tall ? L + AW * 0.8 : L + AW * 0.9, ly = tall ? T + AH * 0.55 : T + AH * 0.42;
  lx = Math.min(lx, w - ls * 3.4);
  const lX = [], lY = [], lM = [], nl = Math.round(Math.max(90, Math.min(380, (AW * AH) / 5400)));
  for (let q = 0; q < nl; q++) {
    const [gx, gy] = gauss();
    lX.push(Math.max(3, Math.min(w - 3, lx + gx * ls * 1.15))); lY.push(Math.max(3, Math.min(h - 3, ly + gy * ls * 0.9))); lM.push(Math.pow(rnd(), 3));
  }
  const gcx = lX.reduce((p, q) => p + q, 0) / nl, gcy = lY.reduce((p, q) => p + q, 0) / nl;
  const gR = Math.max(10, lX.map((x, q) => Math.hypot(x - gcx, lY[q] - gcy)).sort((p, q) => p - q)[Math.floor(nl / 2)]);
  const lys = [...lY].sort((p, q) => p - q), gTop = lys[Math.floor(nl * 0.04)] - gR * 0.35, gBot = lys[Math.floor(nl * 0.96)] + gR * 0.35;
  const fs = Math.round(Math.max(9.5, 10.5 * k)), fw = FENCE_LABEL.length * fs * 0.64 + 6;   // a little wider than it measures
  const estBox = ([x, y, al]) => { const tx = al === 'center' ? x - fw / 2 : al === 'right' ? x - fw : x; return { x: tx - 3, y: y - fs, w: fw + 6, h: fs + 4 }; };
  const fHalf = (gBot - gTop) * 0.6, fMid = (gTop + gBot) / 2 + 4, edge = w - 8;
  const fCands = [[gcx, gTop - 8, 'center'], [gcx, gBot + 16, 'center'], [edge, gTop - 8, 'right'], [edge, gBot + 16, 'right'], [gcx + fHalf, fMid, 'left'], [gcx - fHalf, fMid, 'right']];
  const fClear = (b) => b.x >= 2 && b.y >= 2 && b.x + b.w <= w - 2 && b.y + b.h <= h - 2 && st.keep.every((o) => b.x + b.w <= o.x || o.x + o.w <= b.x || b.y + b.h <= o.y || o.y + o.h <= b.y);
  const fenceAt = fCands.find((c) => fClear(estBox(c))) || fCands[0];
  const Z = [grow(estBox(fenceAt), 7 * k), { x: gcx - gR * 2.3, y: gTop - gR * 0.3, w: gR * 4.6, h: gBot - gTop + gR * 0.6 }];
  const inZone = (x, y, p = 0) => Z.some((z) => rectGap(x, y, z) <= p);
  const crosses = (a, b) => Z.some((z) => segHits(X[a], Y[a], X[b], Y[b], z));

  // the constellations' sizes: a few big, more of middle size, some small; then their places, biggest
  // first, each where it keeps the most open sky round it (best of many tries): away from the others, the
  // edges (a constellation may run a little off the screen) and the fence, and the big ones off the words
  const n = landCount(w, h), nBig = n >= 11 ? 3 : 2, nSmall = Math.round(n * 0.34);
  const f = [];
  for (let i = 0; i < n; i++) f.push(i < nBig ? 0.9 + 0.1 * rnd() : i < n - nSmall ? 0.6 + 0.14 * rnd() : 0.4 + 0.1 * rnd());
  f.sort((p, q) => q - p);
  const PHI = 0.6, Ru = Math.sqrt((PHI * AW * AH) / (Math.PI * f.reduce((s, v) => s + v * v, 0)));
  const C = [[lx, ly]], Rad = [ls * 3.2];
  for (let i = 0; i < n; i++) {
    const r = Ru * f[i];
    let best = null, bs = -Infinity;
    for (let c = 0; c < 700; c++) {
      const x = L + rnd() * AW, y = T + rnd() * AH;
      let s = Math.min(x - L, R - x, y - T, B - y) - r * 0.55;
      for (let j = 0; j < C.length; j++) s = Math.min(s, Math.hypot(x - C[j][0], y - C[j][1]) - r - Rad[j]);
      for (const z of Z) s = Math.min(s, rectGap(x, y, z) - r * 0.8);
      for (const b of textBoxes) s = Math.min(s, rectGap(x, y, b) - r * 0.35 + r * 0.45 * (b.w * b.h < 30000 ? 1 : 0));
      const dS = scrimDepth(st, x, y);
      if (dS < 0.95) s -= Ru * (0.95 - dS) * 1.5;
      if (s > bs) { bs = s; best = [x, y]; }
    }
    C.push(best); Rad.push(r);
  }
  // the light starts at the one nearest the middle of the sky that is not under the words
  const mid = [L + AW * 0.5, T + AH * 0.45], toMid = (i) => Math.hypot(C[i][0] - mid[0], C[i][1] - mid[1]) * (inText(C[i][0], C[i][1], 60) ? 3 : 1) * (f[i - 1] < 0.55 ? 1.5 : 1);
  const order = Array.from({ length: n }, (_, i) => i + 1).sort((a, b) => toMid(a) - toMid(b));

  // the constellations: a core round a hub, and up to three smaller clumps round their own hubs (the big
  // ones have the most); each one's reach is cut where it would meet a neighbour, so open sky stays between
  const rho = ((w < 600 ? 1.2 : 1) * 1.75) / (92 * k * k);   // stars per square pixel in a constellation's reach
  const SPOKE = 34;                          // the share of a hub's near stars tied straight to it, in %
  const groups = [], hubs = [], spokes = [];
  for (let gi = 1; gi <= n; gi++) {
    const [cx, cy] = C[gi];
    let reach = Rad[gi];
    for (let j = 0; j <= n; j++) if (j !== gi) reach = Math.min(reach, Math.hypot(cx - C[j][0], cy - C[j][1]) * (Rad[gi] / (Rad[gi] + Rad[j])));
    reach = Math.max(reach, Rad[gi] * 0.5);
    const rc = reach * 0.78, cnt = Math.round(Math.PI * rc * rc * rho), fi = f[gi - 1];
    const parts = fi > 0.8 ? 3 + Math.floor(rnd() * 2) : fi > 0.55 ? 2 + Math.floor(rnd() * 2) : 1 + Math.floor(rnd() * 2);
    const core = parts === 1 ? 1 : parts === 2 ? 0.68 : 0.56, clumps = [{ x: cx, y: cy, s: rc * 0.4, wt: core }];
    let ang = rnd() * Math.PI * 2;
    for (let j = 1; j < parts; j++) {
      ang += ((Math.PI * 2) / (parts - 1)) * (0.65 + rnd() * 0.5);
      const dd = rc * (0.5 + 0.28 * rnd());
      clumps.push({ x: cx + Math.cos(ang) * dd, y: cy + Math.sin(ang) * dd, s: rc * (0.21 + 0.1 * rnd()), wt: (1 - core) / (parts - 1) });
    }
    const ids = [];
    for (const c of clumps) {
      const rot = rnd() * Math.PI, ax = 1 + rnd() * 0.6, cs = Math.cos(rot), sn = Math.sin(rot);
      if (inZone(c.x, c.y, 4) || !onSky(c.x, c.y)) continue;
      const hub = add(c.x, c.y, 1, gi);
      hubs.push(hub); ids.push(hub);
      const first = X.length;
      for (let q = Math.round(cnt * c.wt); q > 0; q--) {
        const [gx, gy] = gauss(), u = gx * c.s * ax, v = (gy * c.s) / ax, x = c.x + u * cs - v * sn, y = c.y + u * sn + v * cs;
        const m = Math.pow(rnd(), 2.8);
        if (onSky(x, y) && !inNav(x, y) && !inZone(x, y, 5 * k)) ids.push(add(x, y, m, gi));
      }
      spokes.push([hub, first, X.length, c.s]);
    }
    groups.push({ gi, ids, hub: ids[0], rc });
  }
  const nCluster = X.length;

  // the links inside each constellation: a spanning tree (Kruskal) over each star's nearest neighbours and
  // each hub's spokes; spokes count as shorter, so the trees fan out from the hubs like starbursts
  const up = [];
  const find = (x) => { while (up[x] !== x) { up[x] = up[up[x]]; x = up[x]; } return x; };
  const join = (a, b) => { const p = find(a), q = find(b); if (p === q) return false; up[p] = q; return true; };
  const ea = [], eb = [];
  const link = (a, b) => { ea.push(a); eb.push(b); };
  for (let i = 0; i < nCluster; i++) up.push(i);
  const grid = starGrid(X, Y, 18 * k);
  for (let i = 0; i < nCluster; i++) grid.put(i);
  for (const gr of groups) {
    if (!gr.ids.length) continue;
    const cand = [], inG = (j) => grp[j] === gr.gi;
    for (const i of gr.ids) for (const [d, j] of grid.near(X[i], Y[i], 6, gr.rc, inG)) if (j > i) cand.push([d, i, j]);
    for (const [hub, a, b, s] of spokes) if (grp[hub] === gr.gi) {
      for (let j = a; j < b; j++) { const d = Math.hypot(X[j] - X[hub], Y[j] - Y[hub]); if (d < s * 1.3 && (j * 2654435761 >>> 0) % 100 < SPOKE) cand.push([d * 0.12, hub, j]); }
    }
    cand.sort((p, q) => p[0] - q[0]);
    for (const [, i, j] of cand) if (find(i) !== find(j) && !crosses(i, j)) { join(i, j); link(i, j); }
    // any piece the neighbours missed: tied to the nearest star of the main piece
    for (const i of gr.ids) if (find(i) !== find(gr.hub)) {
      const r = find(gr.hub), hit = grid.near(X[i], Y[i], 1, S, (j) => inG(j) && find(j) === r)[0];
      if (hit && !crosses(i, hit[1]) && join(i, hit[1])) link(i, hit[1]);
    }
  }

  // bridges across the screen: the shortest links between the constellations that join them all, plus a
  // few more for a loop or two; never past Leadership or through the fence's name. Each is a gentle arc of
  // stepping stars, close enough together to read as a chain.
  const segNear = (ax, ay, bx, by, px, py) => {
    const dx = bx - ax, dy = by - ay, t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
    return Math.hypot(ax + t * dx - px, ay + t * dy - py);
  };
  const live = groups.filter((g) => g.ids.length).map((g) => g.gi);
  const pairs = [];
  for (const a of live) for (const b of live) {
    if (b <= a) continue;
    const [ax, ay] = C[a], [bx, by] = C[b], len = Math.hypot(bx - ax, by - ay);
    if (segNear(ax, ay, bx, by, lx, ly) < ls * 4.2) continue;
    if (Z.some((z) => segHits(ax, ay, bx, by, grow(z, len * 0.13 + 6 * k)))) continue;
    pairs.push([len, a, b]);
  }
  pairs.sort((p, q) => p[0] - q[0]);
  const cu = Array.from({ length: n + 1 }, (_, i) => i), cf = (x) => { while (cu[x] !== x) x = cu[x] = cu[cu[x]]; return x; };
  const bridges = [], spare = [];
  for (const p of pairs) { const x = cf(p[1]), y = cf(p[2]); if (x !== y) { cu[x] = y; bridges.push(p); } else spare.push(p); }
  const longest = bridges.length ? bridges[bridges.length - 1][0] : 0;
  bridges.push(...spare.filter((p) => p[0] < longest * 1.25).slice(0, n >= 11 ? 3 : 2));
  const rim = (gi, tx, ty) => {        // the star of a constellation that faces a point, a little way in
    const g = groups[gi - 1], [cx, cy] = C[gi], d = Math.hypot(tx - cx, ty - cy);
    const px = cx + ((tx - cx) / d) * g.rc * 0.62, py = cy + ((ty - cy) / d) * g.rc * 0.62;
    return grid.near(px, py, 1, S, (j) => grp[j] === gi)[0][1];
  };
  for (const [, ga, gb] of bridges) {
    const a = rim(ga, C[gb][0], C[gb][1]), b = rim(gb, C[ga][0], C[ga][1]);
    const dx = X[b] - X[a], dy = Y[b] - Y[a], len = Math.hypot(dx, dy), steps = Math.max(1, Math.round(len / (54 * k)));
    const bow = (rnd() - 0.5) * 0.24 * len, ring = len > 240 * k && rnd() < 0.7 ? 1 + Math.floor(rnd() * steps) : 0;
    let prev = a;
    for (let s = 1; s <= steps; s++) {
      const fr = s / (steps + 1), [jx, jy] = gauss();
      const x = X[a] + dx * fr - (dy / len) * bow * Math.sin(Math.PI * fr) + jx * 5 * k, y = Y[a] + dy * fr + (dx / len) * bow * Math.sin(Math.PI * fr) + jy * 5 * k;
      if (inZone(x, y, 4 * k)) continue;
      const i = add(x, y, s === ring ? 1 : 0.3 + 0.55 * rnd(), -1);
      up.push(i); grid.put(i);
      if (s === ring) hubs.push(i);
      link(prev, i); join(prev, i); prev = i;
    }
    link(prev, b); join(prev, b);
  }

  // small constellations in the open sky between: five to nine brighter stars each, a short walk with a
  // branch now and then, tied to the nearest star when one is close
  const nMini = Math.max(3, Math.min(22, Math.round((AW * AH) / 95000)));
  for (let q = 0; q < nMini; q++) {
    let best = null, bs = -1;
    for (let c = 0; c < 90; c++) {
      const x = L + rnd() * AW, y = T + rnd() * AH;
      if (inText(x, y, 30) || inNav(x, y) || inZone(x, y, 40 * k) || Math.hypot(x - lx, y - ly) < ls * 4.5) continue;
      const hit = grid.near(x, y, 1, 170 * k)[0], s = hit ? hit[0] : 170 * k;
      if (s > bs) { bs = s; best = [x, y]; }
    }
    if (!best || bs < 42 * k) continue;
    const ids = [add(best[0], best[1], 0.55 + 0.45 * rnd(), -2)];
    up.push(ids[0]); grid.put(ids[0]);
    let ang = rnd() * Math.PI * 2;
    for (let s = 4 + Math.floor(rnd() * 5); s > 0; s--) {
      const from = rnd() < 0.25 && ids.length > 2 ? ids[Math.floor(rnd() * (ids.length - 1))] : ids[ids.length - 1];
      ang += (rnd() - 0.5) * 1.9;
      const step = (22 + rnd() * 28) * k, x = X[from] + Math.cos(ang) * step, y = Y[from] + Math.sin(ang) * step;
      if (inText(x, y, 10) || inNav(x, y) || !onSky(x, y) || inZone(x, y, 6 * k)) continue;
      const i = add(x, y, 0.3 + 0.7 * Math.pow(rnd(), 1.5), -2);
      if (crosses(from, i)) { X.pop(); Y.pop(); M.pop(); grp.pop(); continue; }
      up.push(i); grid.put(i); ids.push(i);
      link(from, i); join(from, i);
    }
    const tie = grid.near(X[ids[0]], Y[ids[0]], 1, 150 * k, (j) => grp[j] !== -2 && grp[j] !== 0)[0];
    if (tie && !crosses(ids[0], tie[1])) { link(ids[0], tie[1]); join(ids[0], tie[1]); }
  }

  // Leadership: dimmer stars, no links, behind the fence's glow
  const ldr = lX.map((x, q) => add(x, lY[q], lM[q], 0));

  // when each link lights: its distance along the links from the start, spread over the draw so the front
  // moves quickly at first and eases out at the end
  const N = X.length, deg = new Uint16Array(N), adj = Array.from({ length: N }, () => []);
  for (let e = 0; e < ea.length; e++) {
    const a = ea[e], b = eb[e], l = Math.hypot(X[a] - X[b], Y[a] - Y[b]);
    adj[a].push(b, l); adj[b].push(a, l); deg[a]++; deg[b]++;
  }
  const far = new Float64Array(N).fill(Infinity), root = groups[order.find((gi) => groups[gi - 1].ids.length) - 1].hub;
  const reach = (src, d0) => {             // Dijkstra on a small binary heap
    far[src] = d0;
    const H = [[d0, src]];
    const pop = () => { const top = H[0], last = H.pop(); if (H.length) { H[0] = last; let i = 0; for (;;) { const l = 2 * i + 1, r = l + 1; let m = i; if (l < H.length && H[l][0] < H[m][0]) m = l; if (r < H.length && H[r][0] < H[m][0]) m = r; if (m === i) break; [H[i], H[m]] = [H[m], H[i]]; i = m; } } return top; };
    const push = (x) => { H.push(x); let i = H.length - 1; while (i > 0) { const p = (i - 1) >> 1; if (H[p][0] <= H[i][0]) break; [H[i], H[p]] = [H[p], H[i]]; i = p; } };
    while (H.length) {
      const [d, u] = pop();
      if (d > far[u]) continue;
      const A = adj[u];
      for (let q = 0; q < A.length; q += 2) { const v = A[q], nd = d + A[q + 1]; if (nd < far[v]) { far[v] = nd; push([nd, v]); } }
    }
  };
  reach(root, 0);
  for (;;) {                               // a piece the links never reached: lit as the front passes it
    let pick = -1, pd = Infinity;
    for (let i = 0; i < N; i++) if (far[i] === Infinity && deg[i]) { const d = Math.hypot(X[i] - X[root], Y[i] - Y[root]); if (d < pd) { pd = d; pick = i; } }
    if (pick < 0) break;
    reach(pick, pd * 1.05);
  }
  let maxFar = 0;
  for (let i = 0; i < N; i++) if (deg[i] && far[i] > maxFar) maxFar = far[i];
  const T0 = 0.05, D = LAND.END - 0.1 - LAND.GROW - T0;
  const when = (d) => T0 + D * (1 - Math.pow(1 - Math.min(1, d / maxFar), 1 / 2.2));
  const E = ea.map((a, e) => { const b = eb[e], near = far[a] <= far[b]; return [when(Math.min(far[a], far[b])), near ? a : b, near ? b : a]; }).sort((p, q) => p[0] - q[0]);
  const ne = E.length, Et = new Float32Array(ne), Ea = new Int32Array(ne), Eb = new Int32Array(ne);
  E.forEach(([t, a, b], q) => { Et[q] = t; Ea[q] = a; Eb[q] = b; });

  // each star's size and brightness from its links and its own magnitude, as the store's stars are drawn
  const r = new Float32Array(N), a = new Float32Array(N);
  for (let i = 0; i < N; i++) {
    const lg = Math.log2(1 + deg[i]);
    r[i] = (0.34 + 0.2 * lg + 0.3 * M[i]) * k;
    a[i] = Math.min(1, 0.1 + 0.09 * lg + 0.22 * M[i]);
    if (grp[i] === 0) { r[i] = (0.46 + 0.42 * M[i]) * k; a[i] = Math.min(1, 0.45 + 0.55 * M[i]); }
  }
  const isHub = new Uint8Array(N);
  for (const i of hubs) isHub[i] = 1;

  // the names, biggest constellation first (landTags places as many as fit), each fading in as the light
  // reaches its hub; the places to try, round the constellation's edge
  const tagSpec = groups.filter((g) => g.ids.length).map((g, q) => {
    const xs = g.ids.map((i) => X[i]).sort((p, s) => p - s), ys = g.ids.map((i) => Y[i]).sort((p, s) => p - s);
    const pc = (v, fr) => v[Math.floor(fr * (v.length - 1))];
    const cx = C[g.gi][0], my = C[g.gi][1], top = pc(ys, 0.05) - 10 * k, below = pc(ys, 0.95) + 20 * k, lx2 = pc(xs, 0.05) - 12 * k, rx = pc(xs, 0.95) + 12 * k;
    const top2 = pc(ys, 0.2), bot2 = pc(ys, 0.8) + 10 * k;
    return {
      gi: g.gi,
      text: `${LAND_NAMES[q][0]}  ${LAND_NAMES[q][1]}`,
      t: Math.min(LAND.END - 0.55, when(far[g.hub]) + 0.25),
      cands: [[cx, top, 'center'], [cx, below, 'center'], [rx, my, 'left'], [lx2, my, 'right'], [rx, top, 'left'], [lx2, top, 'right'], [rx, below, 'left'], [lx2, below, 'right'],
        [rx, top2, 'left'], [lx2, top2, 'right'], [rx, bot2, 'left'], [lx2, bot2, 'right'], [cx, top - 14 * k, 'center'], [cx, below + 14 * k, 'center']],
    };
  });

  return { X: Float32Array.from(X), Y: Float32Array.from(Y), N, r, a, grp: Int8Array.from(grp), isHub, root, ldr, E: { t: Et, a: Ea, b: Eb, n: ne }, heads: new Float32Array(ne * 2), tagSpec, fenceAt, glow: Z[1], n };
}

// Where the names go, once a sky is made and again when the fonts are in: the fence's name at the place
// kept for it, then each constellation's, biggest first, at the place round it that covers the fewest stars
// and is clear of the words and of the names already placed. One that fits nowhere is left out.
function landTags(st) {
  const G = LAND.gen;
  if (!G) return;
  const placed = st.keep.slice();
  const inside = (b) => b.x >= 2 && b.y >= 2 && b.x + b.w <= st.w - 2 && b.y + b.h <= st.h - 2;
  const clear = (b) => placed.every((o) => b.x + b.w + 4 <= o.x || o.x + o.w + 4 <= b.x || b.y + b.h + 3 <= o.y || o.y + o.h + 3 <= b.y);
  st.fence = tagBox(st, FENCE_LABEL, G.fenceAt);
  const f = st.fence, fp = 12 * st.k;   // the fence's name keeps a little more room round it, and no name sits on its glow
  placed.push({ x: f.x - fp, y: f.y - fp, w: f.w + 2 * fp, h: f.h + 2 * fp }, G.glow);
  // the stars in cells, so each place looks only at the stars round it (out to REACH)
  const CELL = 32, REACH = 64 * st.k, cells = new Map();
  for (let i = 0; i < G.N; i++) {
    if (G.grp[i] === 0) continue;
    const q = Math.floor(G.X[i] / CELL) * 4096 + Math.floor(G.Y[i] / CELL);
    let c = cells.get(q);
    if (!c) cells.set(q, (c = []));
    c.push(i);
  }
  const tags = [];
  for (const sp of G.tagSpec) {
    let best = null, bs = Infinity;
    sp.cands.forEach((c, q) => {
      const b = tagBox(st, sp.text, c);
      if (!inside(b) || !clear(b)) return;
      // stars under the name (a ringed hub counts most), and how close it sits to its own constellation
      // against any other: a name nearer another one's stars would read as that one's
      let s = q * 2, own = REACH, other = Infinity;
      const x0 = Math.floor((b.x - REACH) / CELL), x1 = Math.floor((b.x + b.w + REACH) / CELL);
      const y0 = Math.floor((b.y - REACH) / CELL), y1 = Math.floor((b.y + b.h + REACH) / CELL);
      for (let cx = x0; cx <= x1; cx++) for (let cy = y0; cy <= y1; cy++) {
        const cell = cells.get(cx * 4096 + cy);
        if (!cell) continue;
        for (const i of cell) {
          const x = G.X[i], y = G.Y[i], gi = G.grp[i];
          if (x > b.x && x < b.x + b.w && y > b.y && y < b.y + b.h) s += G.isHub[i] ? 12 : 1;
          if (gi < 0) continue;
          const d = Math.hypot(Math.max(b.x - x, 0, x - b.x - b.w), Math.max(b.y - y, 0, y - b.y - b.h));
          if (gi === sp.gi) { if (d < own) own = d; } else if (d < other) other = d;
        }
      }
      if (other < Math.max(26 * st.k, own * 1.6)) s += 200;
      if (own > 30 * st.k) s += (own - 30 * st.k) * 3;
      const dS = Math.min(scrimDepth(st, b.x, b.y + b.h / 2), scrimDepth(st, b.x + b.w, b.y + b.h / 2));
      if (dS < 0.85) s += 300 + 400 * (0.85 - dS);
      if (s < bs) { bs = s; best = b; }
    });
    if (best) { placed.push(best); tags.push({ text: sp.text, t: sp.t, b: best }); }
  }
  st.tags = tags.sort((p, q) => p.t - q.t);
}

// A name on the sky, drawn as skyLabel draws one: a scrim behind, the text on it.
function drawTag(g, b, text, col) {
  g.font = `500 ${b.size}px ${SKY.font}`;
  g.fillStyle = rgba(SKY.c.sky, 0.72);
  g.fillRect(b.x, b.y, b.w, b.h);
  g.fillStyle = col;
  g.fillText(text, b.tx, b.ty);
}

// Stars of one colour batched by brightness: one path per step of alpha instead of one fill per star.
function landStarsBy(g, G, list, alphaOf, radiusOf, col) {
  const steps = new Map();
  for (const i of list) { const q = Math.round(alphaOf(i) * 20); let b = steps.get(q); if (!b) steps.set(q, (b = [])); b.push(i); }
  for (const [q, ids] of steps) {
    if (q <= 0) continue;
    g.fillStyle = rgba(col, q / 20);
    g.beginPath();
    for (const i of ids) { const rr = radiusOf(i); g.moveTo(G.X[i] + rr, G.Y[i]); g.arc(G.X[i], G.Y[i], rr, 0, Math.PI * 2); }
    g.fill();
  }
}

// The still sky, drawn once a size: field stars, the fence's glow, and every star of the sky, dim.
function landBase(st) {
  const C = SKY.c, G = LAND.gen;
  st.base = layerCanvas(st);
  const g = st.base.getContext('2d');
  g.fillStyle = C.sky;
  g.fillRect(0, 0, st.w, st.h);
  const rnd = seeded(49), n = Math.round((st.w * st.h) / 2300);
  for (let q = 0; q < n; q++) {
    const x = rnd() * st.w, y = rnd() * st.h, m = Math.pow(rnd(), 3.2), bright = rnd() < 0.01;
    g.fillStyle = rgba(C.star, bright ? 0.8 : 0.08 + 0.42 * m);
    disc(g, x, y, bright ? 1.05 : 0.28 + 0.7 * m);
  }
  const glow = densityGlow(st, G.ldr.map((i) => G.X[i]), G.ldr.map((i) => G.Y[i]), 4, false), P = glow.part;
  g.save();
  g.globalCompositeOperation = 'lighter';
  g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high';
  g.drawImage(P.small, P.x, P.y, P.w, P.h, P.x * P.q, P.y * P.q, P.w * P.q, P.h * P.q);
  g.restore();
  const all = Array.from({ length: G.N }, (_, i) => i);
  landStarsBy(g, G, all, (i) => G.a[i] * (G.grp[i] === 0 ? 0.3 : 0.8), (i) => G.r[i], C.star);
}

// Back to the start of the draw: the cache holds the still sky and the first, lit hub.
function landReset(st) {
  const G = LAND.gen;
  if (!G || !st.base) return;
  st.done = st.done && st.done.width === st.canvas.width && st.done.height === st.canvas.height ? st.done : layerCanvas(st);
  const dg = st.done.getContext('2d');
  dg.setTransform(1, 0, 0, 1, 0, 0);
  dg.drawImage(st.base, 0, 0);
  dg.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.lit = new Uint8Array(G.N);
  st.doneUpTo = 0;
  landLight(st, dg, [G.root]);
}

// Stars the light has reached, drawn into the cache: lit, and the hubs among them ringed.
function landLight(st, dg, ids) {
  const G = LAND.gen, C = SKY.c, fresh = ids.filter((i) => !st.lit[i] && (st.lit[i] = 1));
  if (!fresh.length) return;
  landStarsBy(dg, G, fresh, (i) => Math.min(1, G.a[i] + 0.4), (i) => G.r[i] + 0.2 * st.k, 'rgb(236,240,255)');
  for (const i of fresh) if (G.isHub[i]) {
    dg.fillStyle = rgba(C.ink, 0.95);
    disc(dg, G.X[i], G.Y[i], G.r[i] + 0.4);
    reticle(dg, G.X[i], G.Y[i], G.r[i] + 3.6 * st.k, 2.6 * st.k, rgba(C.ink, 0.55));
  }
}

function landTime() {
  if (reduced()) return LAND.END;
  if (!LAND.t0) return 0;
  return Math.min(LAND.END, (performance.now() - LAND.t0) / 1000);
}

function paintLand(t) {
  const st = LAND.st, G = LAND.gen, g = st.ctx, C = SKY.c;
  if (!G || !st.done) return;
  const E = G.E, GROW = LAND.GROW;
  // links that have finished since the last frame: one path into the cache, then the stars they reach
  let k1 = st.doneUpTo;
  while (k1 < E.n && E.t[k1] + GROW <= t) k1++;
  if (k1 > st.doneUpTo) {
    const dg = st.done.getContext('2d');
    dg.lineCap = 'round';
    dg.lineWidth = 0.7 * st.k;
    dg.strokeStyle = rgba(C.region, 0.34);
    dg.beginPath();
    for (let q = st.doneUpTo; q < k1; q++) { dg.moveTo(G.X[E.a[q]], G.Y[E.a[q]]); dg.lineTo(G.X[E.b[q]], G.Y[E.b[q]]); }
    dg.stroke();
    landLight(st, dg, Array.from(E.b.subarray(st.doneUpTo, k1)));
    st.doneUpTo = k1;
  }
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(st.done, 0, 0);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  // links still growing: one path for the lines, one for the bright points at their heads
  let q = k1, nh = 0;
  if (q < E.n && E.t[q] <= t) {
    const Hd = G.heads;
    g.lineCap = 'round';
    g.lineWidth = 0.8 * st.k;
    g.strokeStyle = rgba(C.region, 0.5);
    g.beginPath();
    for (; q < E.n && E.t[q] <= t; q++) {
      const a = E.a[q], b = E.b[q], p = ease((t - E.t[q]) / GROW);
      const x = G.X[a] + (G.X[b] - G.X[a]) * p, y = G.Y[a] + (G.Y[b] - G.Y[a]) * p;
      g.moveTo(G.X[a], G.Y[a]); g.lineTo(x, y);
      Hd[nh++] = x; Hd[nh++] = y;
    }
    g.stroke();
    const hr = 0.9 * st.k;
    g.fillStyle = 'rgba(255,255,255,0.9)';
    g.beginPath();
    for (let m = 0; m < nh; m += 2) { g.moveTo(Hd[m] + hr, Hd[m + 1]); g.arc(Hd[m], Hd[m + 1], hr, 0, Math.PI * 2); }
    g.fill();
  }
  // the names: the fence's first (always there), then each constellation's as the light reaches it
  if (st.fence) drawTag(g, st.fence, FENCE_LABEL, rgba(C.priv, 0.7));
  for (const tg of st.tags || []) {
    const f = ease((t - tg.t) / 0.45);
    if (f <= 0) break;
    g.globalAlpha = f;
    drawTag(g, tg.b, tg.text, rgba(C.dim, 0.95));
    g.globalAlpha = 1;
  }
}

function playLand() {
  cancelAnimationFrame(LAND.raf);
  if (!LAND.gen) sizeLand();
  if (!LAND.gen) { landed(); return; }
  landReset(LAND.st);
  if (reduced()) { LAND.t0 = 1; paintLand(LAND.END); landed(); return; }
  LAND.t0 = performance.now();
  paintLand(0);
  const tick = () => {
    const t = landTime();
    paintLand(t);
    if (t < LAND.END && route.view === 'home') LAND.raf = requestAnimationFrame(tick);
    else landed();
  };
  LAND.raf = requestAnimationFrame(tick);
}

/* ==================================================================================================
   8. ASK (#ask): the chat. Whatever is asked, the mockup answers with the README's recorded QRY-49 brief
   from the scoped link (edgewise compare, scoped side): 4 items, 0 private, ~86 tokens.
   ================================================================================================== */

const BRIEF = {
  anchor: ['QRY-49', 'Report filter loses the column order'],
  blockedBy: [['QRY-112', 'Audit log export ignores the date filter'], ['TLY-7', 'Payment retry is late by a day']],
  blocks: [['QRY-234', 'Audit log export goes to the wrong address']],
  chains: ['QRY-49 <-BLOCKS- QRY-112', 'QRY-49 -BLOCKS-> QRY-234', 'QRY-49 <-BLOCKS- TLY-7'],
  items: 4, priv: 0, tokens: 86,
};
const CHAT = { pending: null };
const whoHtml = `<p class="msg-who"><svg aria-hidden="true"><use href="#i-mark"/></svg>Edgewise<span class="faint">· edgewise-scoped</span></p>`;

function answerHtml() {
  const B = BRIEF;
  return `${whoHtml}
    <div class="msg-body">
      <p><code>${B.anchor[0]}</code>, ${esc(B.anchor[1])}, is blocked by two tickets:</p>
      <ul>${B.blockedBy.map(([k, t]) => `<li><code>${k}</code><span>${esc(t)}</span></li>`).join('')}</ul>
      <p>It blocks one: <code>${B.blocks[0][0]}</code>, ${esc(B.blocks[0][1])}.</p>
    </div>
    <div class="cites"><span class="cite-label">From</span>${B.chains.map((c) => `<span class="cite">${esc(c)}</span>`).join('')}</div>
    <p class="msg-foot"><span>Brief: <b>${B.items} items</b></span><span><b class="zero">${B.priv} private</b></span><span><b>~${B.tokens} tokens</b></span><span>from the crew’s region</span></p>`;
}

function chatScroll() {
  const log = $('#chat-log');
  log.scrollTop = log.scrollHeight;
}

function sendQuestion(text) {
  if (CHAT.pending) { CHAT.pending.innerHTML = answerHtml(); CHAT.pending = null; }
  $('#chat-empty').hidden = true;
  const log = $('#chat-log');
  log.insertAdjacentHTML('beforeend', `<li class="msg-q">${esc(text)}</li><li class="msg-a">${whoHtml}<div class="msg-body"><span class="msg-wait"><i><b></b></i>Searching the crew’s region</span></div></li>`);
  CHAT.pending = log.lastElementChild;
  $('#chat-new').hidden = false;
  chatScroll();
  askSky(text);
}

// The answer arrives as the route draws on the sky.
function chatTick(t) {
  if (!CHAT.pending || SKY.state !== 'run' || t < SKY.T.route[0] + 0.5) return;
  CHAT.pending.innerHTML = answerHtml();
  CHAT.pending = null;
  chatScroll();
}

function newChat() {
  CHAT.pending = null;
  $$('#chat-log > li:not(#chat-empty)').forEach((li) => li.remove());
  $('#chat-empty').hidden = false;
  $('#chat-new').hidden = true;
  restSky();
  $('#sky-input').focus({ preventScroll: true });
}

function buildChat() {
  $('#sky-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('#sky-input');
    sendQuestion(input.value.trim() || input.placeholder);
    input.value = '';
  });
  $('#chat-new').addEventListener('click', newChat);
  $('#how-toggle').addEventListener('click', () => { location.hash = route.compare ? '#ask' : '#ask/compare'; });
}

// "Compare": the map gives way to the two links side by side. With a question asked, the run
// plays again there, so both links answer it in view.
function showHow(how, entering) {
  $('#stage-map').hidden = how;
  $('#stage-how').hidden = !how;
  $('#sky').dataset.mode = how ? 'how' : 'map';
  const b = $('#how-toggle');
  b.setAttribute('aria-pressed', String(how));
  b.querySelector('span').textContent = how ? 'Back to the map' : 'Compare';
  $('#stage-title').textContent = how ? 'Without and with Edgewise' : 'The crew’s region';
  if (how && entering && SKY.state === 'run' && SKY.ready) askSky(SKY.question);
  else skyRepaint();
}

/* ==================================================================================================
   9. SETTINGS (#settings): connecting Claude, the store, the agents. A mockup: nothing here is saved,
   and no key is ever shown. Commands are the README's and docs/setup.md's; counts are world.json's.
   ================================================================================================== */

const DEMO = {
  base: 'http://127.0.0.1:7470',
  store: 'data/demo-v2.rl',
  world: 'world v2, seed 7, scale 1',
  digest: 'sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e',   // data/demo-v2-graph/README.md
};

function copyField(text, label) {
  return `<div class="copy"><code title="${esc(text)}">${esc(label || text)}</code><button class="copy-btn" type="button" data-copy="${esc(text)}">Copy</button></div>`;
}

function renderSettings() {
  const ready = world.ready;
  const size = (scope) => (ready && world.regions[scope] ? fmt(world.regions[scope].set.size) : '…');
  const counts = {};
  if (ready) for (const n of world.nodes) { const k = n.p || 'people'; counts[k] = (counts[k] || 0) + 1; }
  const projects = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const most = Math.max(1, ...projects.map((p) => p[1]));
  const add = `claude mcp add --transport http edgewise-scoped ${DEMO.base}/mcp/scoped\nclaude mcp add --transport http edgewise-open ${DEMO.base}/mcp/open`;
  const tools = (list) => `<span class="tools">${list.map((t) => `<span class="${t === 'brief' ? 'b' : ''}">${t}</span>`).join('')}</span>`;
  const people = AGENTS.filter((a) => a.reports !== undefined);
  $('#settings').innerHTML = `
    <nav class="set-nav" aria-label="Settings">
      <a href="#settings" data-jump="set-connect">Connect to Claude</a>
      <a href="#settings" data-jump="set-store">Your Relate store</a>
      <a href="#settings" data-jump="set-agents">Agents and grants</a>
    </nav>
    <div class="set-main">
      <header class="set-head">
        <h1 class="h1">Settings</h1>
        <p class="lede">Connect Claude to your Edgewise, check the store it serves, and see which agent may read which part of it.</p>
        <span class="mock">Mockup · nothing here is saved</span>
      </header>

      <section class="set-card" id="set-connect" aria-labelledby="set-connect-h">
        <div class="set-card-head">
          <h2 class="h2" id="set-connect-h">Connect to Claude</h2>
          <p><code>edgewise demo</code> serves two MCP links on ${esc(DEMO.base)}. Give your agents the scoped one; the open one is there to compare.</p>
        </div>
        <div class="links">
          <div class="link-card is-scoped">
            <h3>edgewise-scoped <span class="chip chip-scoped">for agents</span></h3>
            <p>The crew’s region, ${size('v2-crew')} items. Never Leadership.</p>
            ${copyField(DEMO.base + '/mcp/scoped')}
          </div>
          <div class="link-card">
            <h3>edgewise-open <span class="chip">to compare</span></h3>
            <p>The whole world, ${ready ? fmt(world.nodes.length) : '…'} items, Leadership too, like Relate’s own MCP server.</p>
            ${copyField(DEMO.base + '/mcp/open')}
          </div>
        </div>
        <h3 class="set-sub">Claude Code</h3>
        <div class="code-copy"><div class="code">${esc(add)}</div><button class="copy-btn" type="button" data-copy="${esc(add)}">Copy</button></div>
        <p class="muted" style="font-size:13.5px">Then ask: “Using edgewise-scoped, which tickets is QRY-49 blocked by?” <code>claude mcp list</code> shows what is added.</p>
        <h3 class="set-sub">Claude desktop and claude.ai</h3>
        <ol class="steps-list">
          <li><span>Serve Edgewise at an address the internet can reach. Claude desktop and claude.ai call custom connectors from Anthropic’s side, so <code>127.0.0.1</code> will not do.</span></li>
          <li><span>In Claude, open <b>Settings</b>, then <b>Connectors</b>, and choose <b>Add custom connector</b>.</span></li>
          <li><span>Name it <code>edgewise-scoped</code> and paste the link’s address, ending in <code>/mcp/scoped</code>.</span></li>
        </ol>
        <div class="form-grid">
          <label class="field"><span>Public address of the scoped link</span><input type="url" placeholder="https://edgewise.example.com/mcp/scoped" autocomplete="off"></label>
          <label class="field"><span>Access token</span><input type="password" placeholder="Paste a grant token" autocomplete="off"></label>
        </div>
      </section>

      <section class="set-card" id="set-store" aria-labelledby="set-store-h">
        <div class="set-card-head">
          <h2 class="h2" id="set-store-h">Your Relate store</h2>
          <p>One Relate file holds the graph and every region. The demo builds it on your machine and refuses it unless its graph digest matches the one the repository records.</p>
        </div>
        <dl class="facts">
          <div class="fact"><dt>Items</dt><dd>${ready ? fmt(world.nodes.length) : '…'}</dd></div>
          <div class="fact"><dt>Links</dt><dd>${ready ? fmt(world.edgeCount) : '…'}</dd></div>
          <div class="fact"><dt>Projects</dt><dd>${ready ? projects.filter(([k]) => k !== 'people').length : '…'}</dd></div>
          <div class="fact"><dt>World</dt><dd class="mono">${esc(DEMO.world)}</dd></div>
        </dl>
        <div class="form-grid">
          <div class="field"><span>Store file</span>${copyField(DEMO.store)}</div>
          <div class="field"><span>Graph digest</span>${copyField(DEMO.digest, DEMO.digest.slice(0, 19) + '…' + DEMO.digest.slice(-8))}</div>
        </div>
        <ul class="proj" aria-label="Items per project">${projects.map(([k, n]) => {
          const priv = k === 'Project:LDR';
          const name = k === 'people' ? 'People' : `${keyOf(k)} · ${world.byId.get(k)?.t || ''}`;
          return `<li class="${priv ? 'is-private' : ''}"><span>${esc(name)}${priv ? ' · private' : ''}</span><span class="bar"><i style="width:${pct(n, most)}%"></i></span><b>${fmt(n)}</b></li>`;
        }).join('')}</ul>
        <p class="muted" style="font-size:13.5px">Rebuild it with <code>edgewise demo generate --world v2</code>; it prints the same digest.</p>
      </section>

      <section class="set-card" id="set-agents" aria-labelledby="set-agents-h">
        <div class="set-card-head">
          <h2 class="h2" id="set-agents-h">Agents and grants</h2>
          <p>Who may read which region, with which tools. Read only here: grants are issued from the command line.</p>
        </div>
        <div class="scroll"><table class="table grants">
          <thead><tr><th>Agent</th><th>Region</th><th class="r">Items</th><th>Tools</th><th>Link or expiry</th></tr></thead>
          <tbody>
            <tr><td><strong>demo-scoped</strong><div class="muted">the scoped link</div></td><td><code>v2-crew</code></td><td class="r">${size('v2-crew')}</td><td>${tools(AGENTS[1].tools)}</td><td><code>/mcp/scoped</code></td></tr>
            <tr><td><strong>demo</strong><div class="muted">the open link</div></td><td><code>v2-open</code>, the whole world</td><td class="r">${ready ? fmt(world.nodes.length) : '…'}</td><td>${tools(AGENTS[0].tools)}</td><td><code>/mcp/open</code></td></tr>
            ${people.map((a) => `<tr><td><strong>${esc(a.name)}</strong><div class="muted">${esc(a.role)}${a.reports ? `, reports to ${esc(a.reports)}` : ''}</div></td><td><code>${esc(a.scope)}</code></td><td class="r">${size(a.scope)}</td><td>${tools(a.tools)}</td><td>expires ${esc(a.expires)}</td></tr>`).join('')}
          </tbody>
        </table></div>
        <p class="muted" style="font-size:13.5px">The crew’s three agents come from the crew example’s import (<code>examples/crew-org-chart</code>).</p>
      </section>
    </div>`;
}

document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-copy]');
  if (b) {
    const done = () => { b.textContent = 'Copied'; b.classList.add('done'); setTimeout(() => { b.textContent = 'Copy'; b.classList.remove('done'); }, 1400); };
    try { navigator.clipboard.writeText(b.dataset.copy).then(done, () => {}); } catch { /* no clipboard: nothing to do */ }
  }
  const j = e.target.closest('[data-jump]');
  if (j) { e.preventDefault(); document.getElementById(j.dataset.jump).scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth' }); }
});

/* ==================================================================================================
   9b. HOW IT WORKS (#how): the reading page. The words are in the markup. Here: the field stars, the
   video (VIDEO_URL, at the top of this file), and the figure of the crew's region.
   ================================================================================================== */

// The video: a YouTube or Loom link becomes their player, a video file a <video>; anything else, or
// nothing, keeps "Video coming soon".
function videoHtml(url) {
  const u = String(url || '').trim();
  if (!u) return '';
  const frame = (src) => `<iframe src="${esc(src)}" title="Edgewise, how it works" loading="lazy" allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture; web-share" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>`;
  let m = u.match(/(?:youtube(?:-nocookie)?\.com\/(?:watch\?(?:[^#]*&)?v=|embed\/|shorts\/|live\/)|youtu\.be\/)([\w-]{11})/);
  if (m) return frame(`https://www.youtube-nocookie.com/embed/${m[1]}?rel=0`);
  m = u.match(/loom\.com\/(?:share|embed)\/([0-9a-f]{32})/i);
  if (m) return frame(`https://www.loom.com/embed/${m[1]}`);
  if (/\.(mp4|webm|m4v|mov)(?:[?#]|$)/i.test(u)) return `<video src="${esc(u)}" controls playsinline preload="metadata"></video>`;
  return '';
}
function buildVideo() {
  const html = videoHtml(VIDEO_URL);
  if (!html) return;
  $('#read-video').innerHTML = html;
}

// The field stars: two seeded tiles, 1031 and 677 px, drawn once per pixel density and laid over each
// other as the page's background, sparser than the landing's so the words come first.
const READ = { dpr: 0, fig: null, tree: null };
function readSky() {
  const dpr = canvasDpr();
  if (READ.dpr === dpr) return;
  READ.dpr = dpr;
  SKY.c = SKY.c || skyColours();
  const tile = (size, per, seed) => {
    const c = document.createElement('canvas');
    c.width = c.height = Math.round(size * dpr);
    const g = c.getContext('2d');
    g.scale(dpr, dpr);
    const rnd = seeded(seed), n = Math.round((size * size) / per);
    for (let k = 0; k < n; k++) {
      const x = rnd() * size, y = rnd() * size, m = Math.pow(rnd(), 3.4), bright = rnd() < 0.012;
      g.fillStyle = rgba(SKY.c.star, bright ? 0.72 : 0.07 + 0.4 * m);
      disc(g, x, y, bright ? 0.95 : 0.26 + 0.66 * m);
    }
    return c.toDataURL('image/png');
  };
  const v = $('#view-how').style;
  v.backgroundImage = `url(${tile(1031, 5600, 71)}), url(${tile(677, 9800, 113)})`;
  v.backgroundSize = '1031px 1031px, 677px 677px';
}

// The figure: the region, still. Its stars, its links (a spanning tree of its own links), its hubs ringed, and Leadership apart behind the fence's glow.
// The figure's links: a spanning tree of the region's own links, shortest first (Kruskal), walked out
// from QRY-49.
function regionTree() {
  const d = SKY.d, P = d.pos;
  const len = (i, j) => Math.hypot(P[i][0] - P[j][0], P[i][1] - P[j][1]);
  const all = [];
  for (const [a, list] of world.out) {
    const i = d.index.get(a);
    if (!d.inRegion[i]) continue;
    for (const [, b] of list) { const j = d.index.get(b); if (j !== i && d.inRegion[j]) all.push([len(i, j), i, j]); }
  }
  all.sort((x, y) => x[0] - y[0]);
  const up = Int32Array.from({ length: d.N }, (_, i) => i);
  const find = (x) => { while (up[x] !== x) { up[x] = up[up[x]]; x = up[x]; } return x; };
  const adj = Array.from({ length: d.N }, () => []);
  for (const [l, i, j] of all) { const a = find(i), b = find(j); if (a === b) continue; up[a] = b; adj[i].push([j, l]); adj[j].push([i, l]); }
  const far = new Float32Array(d.N).fill(-1), from = new Int32Array(d.N).fill(-1), order = [];
  const roots = [d.anchor, ...[...Array(d.N).keys()].filter((i) => d.inRegion[i] && adj[i].length).sort((a, b) => d.deg[b] - d.deg[a])];
  for (const r of roots) {           // QRY-49's piece first; any other piece spreads from its busiest item
    if (far[r] >= 0) continue;
    far[r] = 0;
    const stack = [r];
    while (stack.length) {
      const u = stack.pop();
      for (const [v, l] of adj[u]) if (far[v] < 0) { far[v] = far[u] + l; from[v] = u; order.push(v); stack.push(v); }
    }
  }
  READ.tree = order.map((v) => [from[v], v]);
}

function readFig() {
  const box = $('#read-fig-sky');
  if (!SKY.ready || !box.clientWidth) return;
  if (!READ.tree) regionTree();
  const d = SKY.d, C = SKY.c, V = SKY.VIEW, r = d.raw;
  const canvas = box.querySelector('canvas');
  const st = READ.fig || (READ.fig = { canvas, ctx: canvas.getContext('2d'), areas: [], placed: [] });
  const w = box.clientWidth, h = box.clientHeight;
  st.dpr = canvasDpr(); st.w = w; st.h = h;
  canvas.width = Math.round(w * st.dpr); canvas.height = Math.round(h * st.dpr);
  const pad = Math.max(14, Math.min(w, h) * 0.06);
  const s = Math.min((w - 2 * pad) / (V.x1 - V.x0), (h - 2 * pad) / (V.y1 - V.y0));
  const ox = (w - s * (V.x1 - V.x0)) / 2 - V.x0 * s, oy = (h - s * (V.y1 - V.y0)) / 2 - V.y0 * s;
  st.k = Math.max(0.62, Math.min(1.15, w / 760));
  st.X = new Float32Array(d.N); st.Y = new Float32Array(d.N);
  for (let i = 0; i < d.N; i++) { st.X[i] = ox + d.pos[i][0] * s; st.Y[i] = oy + d.pos[i][1] * s; }
  const g = st.ctx;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, canvas.width, canvas.height);
  drawGlow(st, g, 1);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  for (let i = 0; i < d.N; i++) {
    const inside = d.inRegion[i];
    g.fillStyle = rgba(C.star, inside ? starA(i) * 0.8 : starA(i) * 0.3);
    disc(g, st.X[i], st.Y[i], starR(st, i) * (inside ? 1 : 0.85));
  }
  g.lineCap = 'round';
  g.lineWidth = 0.7 * st.k;
  g.strokeStyle = rgba(C.region, 0.32);
  g.beginPath();
  for (const [a, b] of READ.tree) { g.moveTo(st.X[a], st.Y[a]); g.lineTo(st.X[b], st.Y[b]); }
  g.stroke();
  for (const [, b] of READ.tree) { g.fillStyle = `rgba(236,240,255,${Math.min(1, starA(b) + 0.4)})`; disc(g, st.X[b], st.Y[b], starR(st, b) + 0.2 * st.k); }
  for (const i of d.hubs.scoped) { g.fillStyle = rgba(C.ink, 0.95); disc(g, st.X[i], st.Y[i], starR(st, i) + 0.4); hubMark(st, g, i, rgba(C.ink, 0.55)); }
  st.placed = [];
  const b = st.glowBox, mid = (b.top + b.bottom) / 2 + 4, half = (b.bottom - b.top) * 0.55;
  // the fence's name, only where it sits on open sky: never across the region's own stars
  const cands = [[b.x, b.top - 6, 'center'], [b.x, b.bottom + 14, 'center'], [b.x + half, mid, 'left'], [b.x - half, mid, 'right']];
  const under = (q) => { let n = 0; for (let i = 0; i < d.N; i++) if (d.inRegion[i] && st.X[i] >= q.x && st.X[i] <= q.x + q.w && st.Y[i] >= q.y && st.Y[i] <= q.y + q.h) n++; return n; };
  const spot = cands.find((c) => { const q = skyLabel(st, g, FENCE_LABEL, [c], '', 500, true, true); return q && under(q) <= 2; });
  if (spot) skyLabel(st, g, FENCE_LABEL, [spot], rgba(C.priv, 0.72), 500, true);
  box.setAttribute('aria-label', `World v2 as a night sky: the crew’s region, ${fmt(d.R)} items, drawn along their own links, its ${r.hubs.scoped.hubs.length} hubs ringed; Leadership, ${fmt(r.fence.ids.length)} items, apart behind the fence.`);
  $('#read-cap').innerHTML = `World v2. Lit, the crew’s region: <b>${fmt(d.R)}</b> items, drawn along their own links, its <b>${r.hubs.scoped.hubs.length}</b> hubs ringed. Dark, <em>Leadership</em>: ${fmt(r.fence.ids.length)} items behind the fence.`;
}

function buildRead() {
  buildVideo();
  new ResizeObserver(() => { if (route.view === 'how') { readSky(); readFig(); } }).observe($('#view-how'));
}
function showRead() {
  readSky();
  readFig();
}

/* ==================================================================================================
   9c. THE OPENING CRAWL (#how): plays on the first visit to #how in a session, then hands over to the
   reading page. The sequence is all CSS (see "the opening crawl" in the styles); here: start it once the
   fonts are in, skip it (the button, Esc, a click, a tap, a scroll or a scroll key), and tidy up when the
   reading page has faded in. With reduced motion it does not play by itself; "Play the intro" plays it when asked.
   ================================================================================================== */

const CRAWL = { on: false, leaving: false, seen: false, t0: 0, OUT: 29, KEY: 'edgewise-crawl-seen' };
function crawlSeen() {
  if (CRAWL.seen) return true;
  try { return sessionStorage.getItem(CRAWL.KEY) === '1'; } catch { return false; }
}
function markCrawl() {
  CRAWL.seen = true;
  try { sessionStorage.setItem(CRAWL.KEY, '1'); } catch { /* storage off: remembered for this page only */ }
}
const CRAWL_SKIP_KEYS = new Set(['Escape', 'Enter', ' ', 'ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End']);
function skipCrawl(e) {
  if (!CRAWL.on || CRAWL.leaving) return;
  if (e.type === 'keydown' && (!CRAWL_SKIP_KEYS.has(e.key) || e.metaKey || e.ctrlKey || e.altKey)) return;
  if (e.cancelable && e.type !== 'click') e.preventDefault();      // a scroll or a key skips, it does not scroll
  if (CRAWL.t0 && performance.now() - CRAWL.t0 > CRAWL.OUT * 1000) return;   // already handing over
  CRAWL.leaving = true;
  $('#view-how').classList.add('skip');
}
const CRAWL_EVENTS = ['click', 'wheel', 'touchmove', 'keydown'];
function startCrawl() {
  const read = $('#view-how'), el = $('#crawl');
  stopCrawl();
  markCrawl();
  window.scrollTo(0, 0);
  el.hidden = false;
  read.classList.add('crawling');
  CRAWL.on = true; CRAWL.leaving = false; CRAWL.t0 = 0;
  for (const t of CRAWL_EVENTS) window.addEventListener(t, skipCrawl, { capture: true, passive: false });
  // the sequence starts once its type is in (at most 1.2 s), so no line ever swaps its face mid-way
  const begin = () => { if (!CRAWL.on || CRAWL.t0) return; CRAWL.t0 = performance.now(); el.classList.add('on'); read.classList.add('playing'); };
  Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 1200))]).then(begin, begin);
}
function stopCrawl() {
  if (!CRAWL.on) return;
  CRAWL.on = CRAWL.leaving = false;
  for (const t of CRAWL_EVENTS) window.removeEventListener(t, skipCrawl, { capture: true });
  const el = $('#crawl');
  el.classList.remove('on');
  el.hidden = true;
  $('#view-how').classList.remove('crawling', 'playing', 'skip');
}
function buildCrawl() {
  const el = $('#crawl'), btn = $('#read-replay');
  // done when the reading page has fully faded in (it ends after the crawl has faded out)
  $('#view-how').addEventListener('animationend', (e) => { if (e.animationName === 'crawl-in' && e.target.classList.contains('read-col')) stopCrawl(); });
  const label = () => { btn.querySelector('span').textContent = reduced() && !CRAWL.seen ? 'Play the intro' : 'Play the intro again'; };
  label();
  window.matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', label);
  btn.addEventListener('click', () => { startCrawl(); label(); });
}

/* ==================================================================================================
   10. ROUTER: #home (the landing), #how (the reading page), #ask, #ask/compare, #settings, #app/<screen>
   (the earlier screens, off the main nav). #ask/how and #compare, the old addresses, open #ask/compare.
   ================================================================================================== */

const route = { view: 'home', screen: 'overview', compare: false };
function go() {
  let h = location.hash.replace(/^#/, '');
  if (h === 'compare' || h === 'ask/how') { history.replaceState(null, '', '#ask/compare'); h = 'ask/compare'; }
  const m = h.match(/^app[/-]?([a-z]+)?$/);
  const was = route.view, wasCompare = route.compare;
  route.view = m ? 'app' : h === 'ask' || h === 'ask/compare' ? 'ask' : h === 'how' ? 'how' : h === 'settings' ? 'settings' : 'home';
  route.compare = h === 'ask/compare';
  route.screen = m && m[1] && SCREENS[m[1]] ? m[1] : 'overview';
  for (const v of ['home', 'how', 'ask', 'settings', 'app']) $('#view-' + v).hidden = v !== route.view;
  $$('.site-nav a[data-nav]').forEach((a) => { if (a.dataset.nav === route.view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  document.documentElement.style.background = route.view === 'home' || route.view === 'how' ? 'var(--sky)' : '';
  if (route.view === 'home') { if (was !== 'home' || !LAND.t0) playLand(); }
  else { cancelAnimationFrame(LAND.raf); landed(); }
  if (route.view === 'how') { showRead(); if (was !== 'how' && !crawlSeen() && !reduced()) startCrawl(); }
  else stopCrawl();
  if (route.view === 'ask') {
    showHow(route.compare, route.compare && (!wasCompare || was !== 'ask'));
    if (was !== 'ask') $('#sky-input').focus({ preventScroll: true });
  }
  if (route.view === 'settings') renderSettings();
  if (route.view === 'app') { renderScreen(route.screen); $('#screen').focus({ preventScroll: true }); }
  if (was !== route.view || route.view !== 'settings') window.scrollTo(0, 0);
}
window.addEventListener('hashchange', go);
buildSky();
buildChat();
buildLand();
buildRead();
buildCrawl();
go();
fadeAll();
LANDED.then(loadWorld).then(() => {
  go();
  document.body.dataset.ready = '1';
}).catch((err) => {
  world.error = err.message;
  console.error(err);
  go();
});

}
