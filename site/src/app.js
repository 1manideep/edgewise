{
'use strict';

// The video on How it works (#how). Empty: nothing is shown there. A YouTube or Loom link, or a link to an
// .mp4 (or .webm, .m4v, .mov) file, shows the video.
const VIDEO_URL = 'https://www.youtube.com/watch?v=vVICzqIWlbY';

/* ==================================================================================================
   1. CONTENT
   Every figure here is copied from the Edgewise README or its docs, with the source beside it.
   The store itself (items, links, regions, who-can-see, why-not, receipts) is in data/world.json,
   exported with Edgewise's own engine (site/tools/export_world.py).
   ================================================================================================== */

const SRC = {
  readme: 'https://github.com/1manideep/edgewise',
  measured: 'https://github.com/1manideep/edgewise#results',
  relateRepo: 'https://github.com/1manideep/edgewise#relates-own-repository-the-leak-sweep',
  million: 'https://github.com/1manideep/edgewise/blob/main/docs/results.md#at-a-million-items',
  crewDoc: 'https://github.com/1manideep/edgewise/blob/main/docs/crew-org-chart.md',
  ratchet: 'https://github.com/1manideep/edgewise/blob/main/docs/results.md#granted-against-used-on-the-counted-runs',
  bench: 'https://github.com/1manideep/edgewise/blob/main/docs/results.md#bench-v2-counted-on-the-test-set-dec-3',
  leaks: 'https://github.com/1manideep/edgewise/blob/main/data/relate-repo/leak-check.md',
};

// At a million items (README section of that name, and docs/results.md)
const MILLION_STORES = [
  { n: '1,000,744', what: 'items in world v2 grown, 939,558 in the agents’ shared region' },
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
// The scoped link, the open link, and the three agents of the org chart example (examples/crew-org-chart).
// Tools and expiry are from that example's import (edgewise crew import, Dec 9 run).
const AGENTS = [
  { id: 'open', name: 'Open link', role: 'The whole world', scope: null, link: '/mcp/open', tools: ['find', 'walk', 'path', 'answer', 'why', 'brief'],
    note: 'Reads every item, like Relate’s own MCP server.' },
  { id: 'crew', name: 'Scoped link', role: 'The agents’ shared region', scope: 'v2-crew', link: '/mcp/scoped', tools: ['find', 'walk', 'path', 'answer', 'why', 'brief'],
    note: 'Seven projects, every link, never Leadership.',
    // Shown on the Grants card in place of the bench scope's own description,
    // which is pinned by hash and so keeps its older wording.
    about: 'The agents’ shared region: the seven projects, every kind, every link in both directions, every field, and nothing whose home is the owner’s private Leadership project.' },
  { id: 'product', name: 'Product agent', role: 'Product', scope: 'product', reports: null, tools: ['answer', 'find', 'path', 'walk', 'why'], expires: '2027-01-08' },
  { id: 'qa', name: 'QA agent', role: 'QA', scope: 'qa', reports: 'product', tools: ['answer', 'find', 'path', 'walk', 'why'], expires: '2027-01-08' },
  { id: 'contractor', name: 'Contractor agent', role: 'Contractor', scope: 'contractor', reports: 'product', tools: ['answer', 'find'], expires: '2027-01-06' },
];

// The org chart example's own output (examples/crew-org-chart/run.sh, run on a copy of data/demo-v2.rl, Dec 9).
// `ask` is the command as typed (agent ids); the sentences name the agents.
const CAN = [
  { ask: 'crew can product walk Decision:D-527', verdict: 'Product agent may call walk on Decision:D-527.', ok: true,
    gate: ['ALLOW', true], node: ['in Product agent’s region, 2 steps from a start node', true], chart: ['allowed', true] },
  { ask: 'crew can contractor walk Project:HLP', verdict: 'Contractor agent may not call walk on Project:HLP.', ok: false,
    gate: ['DENY: this grant does not cover that call', false], node: ['in Contractor agent’s region, 0 steps from a start node', true], chart: ['refused', false] },
  { ask: 'crew can qa walk Ticket:LDR-13', verdict: 'QA agent may not call walk on Ticket:LDR-13.', ok: false,
    gate: ['ALLOW', true], node: ['outside QA agent’s region', false], chart: ['refused', false] },
];
const DRIFT = [
  { role: 'product', questions: 1, calls: 4, denied: 0, seen: 6, region: 1055, tools: [3, 5], labels: [2, 4], links: [1, 4],
    never: 'tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES' },
  { role: 'qa', questions: 1, calls: 4, denied: 0, seen: 6, region: 832, tools: [3, 5], labels: [2, 3], links: [1, 3],
    never: 'tools path, why; labels Project; links DUPLICATES, IN_PROJECT' },
  { role: 'contractor', questions: 1, calls: 2, denied: 1, seen: 5, region: 46, tools: [2, 2], labels: [1, 2], links: [0, 1],
    never: 'labels Project; links IN_PROJECT' },
];
const RATCHET = [
  { role: 'product', now: 1055, next: 347, changes: [['drop', 'Stop following SUPERSEDES, in and out'], ['keep', 'Start only from Project:TLY'], ['drop', 'Depth 3 to 2']] },
  { role: 'qa', now: 832, next: 416, changes: [['drop', 'Stop following DUPLICATES, in and out'], ['keep', 'Start only from Project:QRY']] },
  { role: 'contractor', now: 46, next: 46, changes: [['keep', 'The grant already matches what it used. Nothing to narrow.']] },
];
const LEDGER_NODES = [['Crew', 1], ['Role', 3], ['Data', 3], ['Tool', 5]];
const LEDGER_LINKS = [['IN_CREW', 3], ['MAY_READ_DATA', 3], ['MAY_USE_TOOL', 12], ['REPORTS_TO', 2], ['SUPERVISES', 2]];
const GOVERNANCE = [
  { q: 'Which roles may read tickets, and how big is each region?', a: 'Product agent 1,055 nodes, QA agent 832 nodes',
    cypher: "MATCH (r:Role)-[:MAY_READ_DATA]->(d:Data) WHERE 'Ticket' IN d.labels\nRETURN r.name AS role, d.members AS nodes ORDER BY role" },
  { q: 'Which tools was a role granted and never called?', a: 'Product agent: why, path. QA agent: why, path.',
    cypher: "MATCH (r:Role)-[:MAY_USE_TOOL]->(t:Tool)\nWHERE NOT EXISTS { MATCH (w:Walk {agent: r.agent})-[:STEP]->(:Step {tool: t.name}) WHERE w.grant IN r.tokens }\nRETURN r.name AS role, collect(t.name) AS granted_never_called ORDER BY role" },
  { q: 'Which supervisor’s reports were refused by the gate, and for what?', a: 'Product agent supervises Contractor agent: 1 refused call to walk.',
    cypher: "MATCH (r:Role)<-[:SUPERVISES]-(boss:Role), (x:Entry {decision: 'DENY'})\nWHERE x.agent = r.agent AND x.grant IN r.tokens\nRETURN boss.name AS supervisor, r.name AS role, x.tool AS refused_tool, count(x) AS calls" },
  { q: 'Who can reach walk, on their own or through someone they supervise?', a: 'Product agent through QA agent and itself; QA agent on its own. Contractor agent cannot.',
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
// Shown above a wide table only while it runs past its box (CSS: .scroll-hint before a fading .scroll).
const SCROLL_HINT = '<p class="scroll-hint" aria-hidden="true">Scroll sideways for every column<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></p>';
const keyOf = (id) => String(id).split(':').slice(1).join(':');
const labelOf = (id) => String(id).split(':')[0];

// Resolve a CSS colour token to a colour a canvas can use.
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
  // regions: scope id -> { id: 'qa@af1dd51c2eda', set: Set of member ids }
  for (const [rid, members] of Object.entries(d.regions)) world.regions[rid.split('@')[0]] = { id: rid, set: new Set(members) };
  world.scopes = d.scopes;
  world.who = d.who;
  world.why = d.why;
  world.receipts = d.receipts;
  world.ready = true;
  prepareSky();
}

// Where the open view is, said wherever the hosted scoped link is offered: the hosted service has no open link.
const OPEN_WHERE = 'The hosted service has no open link. The open view, the whole store with Leadership, is the Relate side of a <a href="#ask/compare">live Compare</a>, which is Relate’s own MCP server, and <code>/mcp/open</code> on your local <code>edgewise demo</code>.';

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


// A canvas that fills its box and redraws on resize, on a change to the page's zoom and once the fonts are in.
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
  redrawListeners.add(resize);
  state.redraw = resize;
  state.stop = () => { ro.disconnect(); redrawListeners.delete(resize); };
  return state;
}
const redrawListeners = new Set();
const redrawAll = () => redrawListeners.forEach((f) => f());
new MutationObserver(redrawAll).observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
if (document.fonts) document.fonts.ready.then(redrawAll);

/* ==================================================================================================
   5. THE SKY: one star per item of world v2. On #ask, the map is the scoped link's sky; "Compare"
   swaps it for two skies side by side, one per link, over the same stars. A question lights the search's
   hits, then the walks run (all three panels share one clock). A walk is Edgewise's
   own search (connect.reach) from the asked suggestion's start item, cheapest link first; the scoped one
   never crosses the fence around Leadership. The suggestions' walks are data/suggestion-walks.json. Every number is read from data/layers.json, which tools/export_layers.py computed
   with the engine (hubs, depth, fence, tiles, both walks, the routes).
   ================================================================================================== */

const SKY = {
  // the asked suggestion's search hits and start item (sugUse sets both from data/suggestions.json)
  HITS: [],
  ANCHOR: '',
  run: null,    // the suggestion whose recorded run the sky plays
  a: -1,        // its start item's index
  T: { type: [0.35, 1.95], hits: [2.1, 3.7], walk: [3.75, 9.1], route: [9.3, 10.5] }, // seconds
  END: 10.9,
  VIEW: null,   // the part of the sky a panel frames: all but the farthest 0.5% of stars each way (prepareSky)
  layers: new Set(['store']),     // at rest: only the stars
  state: 'rest',                   // 'rest' (just stars) or 'run' (a question asked)
  question: '',
  doors: true,
  t0: 0, raf: 0, ready: false, built: false, pending: false, panels: [], d: null, c: null,
};

// The two links. What each one answers, and its brief, belong to the asked suggestion (runSide).
// sub: whose run Compare's card holds; fig: what the sky under the card draws (an example run: Edgewise's own
// walk; a live run: what that run's calls handed over).
const SKY_SIDES = [
  { key: 'open', title: 'Without Edgewise', sub: 'Claude with Relate’s own MCP server, the whole store',
    fig: 'Edgewise’s walk over the whole store, for comparison',
    figLive: 'What Relate’s MCP server handed Claude, drawn on the whole store',
    figBrief: 'The brief’s items, drawn on the whole store',
    walk: 'open', walkThrough: 'open_no_doors', hubs: 'open' },
  { key: 'scoped', title: 'With Edgewise', sub: 'Claude with Edgewise’s brief from the agents’ shared region',
    fig: 'Edgewise’s walk over the agents’ shared region, where the brief came from',
    figLive: 'What Edgewise handed Claude, drawn on the agents’ shared region',
    figBrief: 'The brief’s items, drawn on the agents’ shared region',
    walk: 'scoped', walkThrough: 'scoped_no_doors', hubs: 'scoped' },
];

// Ask's everyday questions, each with its recorded run: data/suggestions.json (edgewise-suggestions/1,
// written by tools/export_suggestions.py), put inline here by build.sh so no fetch stands between the page
// and its suggestions. Per suggestion: what the map draws (start, hits, each side's answers and brief) and
// the run Compare plays (runs[id], edgewise-compare/1).
const SUGGEST = /* __SUGGESTIONS__ */ null;
// The walks from each suggestion's start item, data/suggestion-walks.json (in layers.json's own format):
// fetched once the world is in, so the first paint never waits for it.
const SUG = { walks: null, loading: null, failed: false };
function sugWalks() {
  if (!SUG.loading) {
    SUG.loading = fetch('data/suggestion-walks.json').then((r) => (r.ok ? r.json() : null))
      .then((w) => { if (w && w.format === 'edgewise-suggestion-walks/1') SUG.walks = w; else SUG.failed = true; })
      .catch(() => { SUG.failed = true; })
      .then(sugReady);
  }
  return SUG.loading;
}
const skyCan = () => SKY.ready && !!(SUG.walks || SUG.failed);
// the walks are in: draw the asked suggestion's, and play a question that was waiting for them
function sugReady() {
  if (!SKY.ready) return;
  skyRewalk();
  SKY.panels.forEach(sizeSky);
  if (SKY.pending && skyCan()) { SKY.pending = false; askSky(SKY.question); }
}
function sugOf(id) { return (SUGGEST && SUGGEST.suggestions.find((x) => x.id === id)) || null; }
// Play a suggestion: its start, hits and answers on every sky, its run in Compare's panes.
function sugUse(id) {
  const s = sugOf(id) || SUGGEST.suggestions[0];
  if (SKY.run === s) return s;
  SKY.run = s;
  SKY.HITS = s.map.hits;
  SKY.ANCHOR = s.map.start;
  for (const st of SKY.panels) st.brief.innerHTML = briefLine(st.side);
  if (SKY.ready) skyRewalk();
  cmpLoad(SUGGEST.runs[s.run]);
  return s;
}
function skyRewalk() {
  SKY.a = SKY.d.index.get(SKY.ANCHOR) ?? -1;
  for (const st of SKY.panels) { st.walk = skyWalk(st.side); st.drawn = 0; if (st.X) st.trail = layerCanvas(st); }
  graphFacts();
  describeSky();
}
// A side of the asked suggestion: { answers, brief }.
function runSide(side) { return SKY.run.map[side.key]; }
// A walk from the asked suggestion's start item; until the walks are in (or if they never come), only the start.
function skyFlood(kind) {
  const w = SUG.walks && SUG.walks.starts[SKY.ANCHOR];
  if (w) return w.flood[kind];
  return SKY.a >= 0 ? [[SKY.a, 0, -1]] : [];
}
// The route the engine found from the start item to an answer (connect.connect), as star indexes.
function routeOf(key, id) {
  const r = SUG.walks && SUG.walks.starts[SKY.ANCHOR] && SUG.walks.starts[SKY.ANCHOR].routes[key];
  const path = ((r && r[id] && r[id].nodes) || [SKY.ANCHOR, id]).map((x) => SKY.d.index.get(x));
  return path.every((x) => x !== undefined) ? path : [SKY.a, SKY.d.index.get(id)];
}
// An item's short name on the sky and in lists: a doc by its file name, anything else by its key.
function shortKey(id) { const k = keyOf(id); return String(id).startsWith('Doc:') ? k.split('/').pop().replace(/\.md$/, '') : k; }
// The routes of n answers leave one after another, all landed before the run ends.
const routeGap = (n) => (n > 1 ? Math.min(0.28, 0.6 / (n - 1)) : 0);

// The Layers dropdown. Each layer is computed by the engine; Shortcuts is left out (no world v2 scope
// declares one), and says so at the foot of the dropdown.
function skyLayerList() {
  const d = SKY.d, r = d.raw;
  const full = r.tiles.size.filter((x, k) => r.tiles.kind[k] === 'items' && x === r.tiles.items_per_tile).length;
  const part = r.tiles.size.filter((x, k) => r.tiles.kind[k] === 'items' && x < r.tiles.items_per_tile);
  const hubTiles = r.tiles.kind.filter((k) => k === 'hub').length;
  return [
    { id: 'store', name: 'Store', text: `All ${fmt(d.N)} items of world v2, one star each, brighter with more links.` },
    { id: 'region', name: 'Region', text: `The agents’ shared region, ${fmt(d.R)} items, each project drawn as the footprint of its stars, as on Agents.` },
    { id: 'fence', name: 'Fence', text: `What the shared region’s scope keeps out: ${fmt(r.fence.ids.length)} items, reached from Project:LDR in ${r.fence.depth} steps along IN_PROJECT, DECIDED_IN and FIXES.` },
    { id: 'hubs', name: 'Hubs', text: `Items with more links than the hub cap, the 0.995 quantile of degrees: ${r.hubs.scoped.cap} in the region (${r.hubs.scoped.hubs.length} hubs), ${r.hubs.open.cap} in the store (${r.hubs.open.hubs.length}).` },
    { id: 'depth', name: 'Depth', text: `Steps out from the seven projects the region starts at: the start, one step, two steps.` },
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
  for (const st of SKY.panels) st.el.querySelector('.sky-n').textContent = `${fmt(st.side.key === 'open' ? N : SKY.d.R)} items`;
  $('#map-count').textContent = `The agents’ shared region: ${fmt(SKY.d.R)} of ${fmt(N)} items in world v2`;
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
  // anchor: the How it works figure's root, layers.json's own start (QRY-49); the asked run's start is SKY.a
  Object.assign(d, { index, inRegion, nb, projects, anchor: index.get(d.raw.anchor) });
  SKY.ready = true;
  sugReady();
  sugWalks();
}

// One side's walk on the timeline: when each row settles, and the running count of private items.
function skyWalk(side) {
  const rows = skyFlood(SKY.doors ? side.walk : side.walkThrough);
  const [a, b] = SKY.T.walk;
  const first = rows.length > 1 ? rows[1][1] : 1;
  const c0 = first * 0.85, span = SKY.d.ceiling - c0;
  const t = new Float32Array(rows.length);
  const priv = new Int32Array(rows.length);
  let p = 0;
  rows.forEach((r, k) => {
    const f = Math.max(0, (r[1] - c0) / span);
    t[k] = k === 0 ? a : a + (b - a) * Math.pow(f, 1.7);
    if (!SKY.d.inRegion[r[0]]) p++;
    priv[k] = p;
  });
  const at = new Map(rows.map((r, k) => [r[0], k]));
  return { rows, t, priv, at };
}

/* ---------------------------------------------------------------- panels */

const SKY_MAP = { ...SKY_SIDES[1], solo: true };   // the map on #ask: the scoped link's sky alone
// Compare's order, left to right and top to bottom on phones: with Edgewise first.
const CMP_ORDER = [SKY_SIDES[1], SKY_SIDES[0]];

// Compare holds, per side, a card with Claude's run alone and under it, apart, a labelled figure: the sky.
// The sky (canvas, counters, brief line) is the same markup on #ask's map, where only the canvas shows.
function panelHtml(s) {
  const fig = `
        <figure class="sky-fig">
          <figcaption class="sky-fig-h"><span class="sky-fig-t">${esc(s.fig)}</span><span class="sky-n"></span></figcaption>
          <div class="sky-canvas" role="img"><canvas></canvas></div>
          <dl class="sky-stats">
            <div><dt>Items walked</dt><dd data-stat="visited">…</dd></div>
            <div><dt>Leadership walked</dt><dd data-stat="private">…</dd></div>
            <div><dt>In the brief</dt><dd data-stat="route">…</dd></div>
          </dl>
          <p class="sky-brief">${briefLine(s)}</p>
        </figure>`;
  if (s.solo) return `
    <section class="sky-panel solo" data-side="${s.key}" aria-label="The agents’ shared region">${fig}
    </section>`;
  return `
    <section class="sky-panel" data-side="${s.key}">
      <article class="cmp-card" aria-label="${esc(s.title)}">
        <header class="sky-head">
          <h3 class="sky-title">${esc(s.title)}</h3>
          <p class="sky-sub">${esc(s.sub)}</p>
        </header>
        <section class="cr" aria-label="${esc('Claude’s run, ' + s.title.toLowerCase())}"></section>
      </article>${fig}
    </section>`;
}

// The brief a side hands over for the asked suggestion, as engine counts (edgewise compare's sizes).
function briefLine(side) {
  if (!SKY.run) return '';
  const b = runSide(side).brief, many = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  return `<span>Brief handed over:</span> <span><b>${many(b.items, 'item')}</b>,</span> ${b.priv
    ? `<span><em>${b.priv} private</em> (${esc(b.private_ids.map(shortKey).join(', '))}),</span>`
    : '<span><b>0 private</b>,</span>'} <span><b>~${b.tokens} tokens</b></span>`;
}

function buildSky() {
  if (SKY.built) return;
  SKY.built = true;
  $('#sky-panels').innerHTML = CMP_ORDER.map(panelHtml).join('');
  $('#map-panel').innerHTML = panelHtml(SKY_MAP);
  const els = [...$('#sky-panels').children, $('#map-panel').firstElementChild];
  SKY.panels = [...CMP_ORDER, SKY_MAP].map((side, k) => {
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
  sugUse(askRuns()[0].id);   // before anything is asked, every sky and Compare hold the first suggestion's run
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
      graphFacts();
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
  const d = SKY.d, from = shortKey(SKY.ANCHOR);
  for (const st of SKY.panels) {
    const w = st.walk, n = w.rows.length, p = leadershipWalked(w, n), ans = runSide(st.side).answers.map(shortKey);
    const to = ans.length ? ` Its answer’s route leads to ${ans.join(', ')}.` : ' No route leads to an answer.';
    st.box.setAttribute('aria-label', st.side.key === 'open'
      ? `${st.side.solo ? 'The whole store. ' : ''}The open link’s walk from ${from} reaches ${fmt(n)} of ${fmt(d.N)} items, ${fmt(p)} of them in the private Leadership project.${to}`
      : `${st.side.solo ? `The agents’ shared region, ${fmt(d.R)} items. ` : ''}The scoped link’s walk from ${from} reaches ${fmt(n)} of the region’s ${fmt(d.R)} items and no private item: it stops at the fence around Leadership.${to}`);
  }
  $('#sky-note').innerHTML = `Both walks are Edgewise’s own search (<code>connect.reach</code>) from ${esc(from)}, cheapest link first, up to the engine’s cost ceiling of ${fmt(d.ceiling)} and ${d.hops} links. A link costs its type’s base plus a toll for each busy end, and hubs are doors, not hallways: a walk reaches a hub but does not walk on through it. The open link walks all ${fmt(d.N)} items; the scoped link walks the agents’ shared region of ${fmt(d.R)}. Brief sizes from <code>edgewise compare</code>.`;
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
  // a new size is a new base: the panel is painted again at once by what holds it. A live run's panel gets
  // its own frame, never the recorded one (its loop may have stopped long ago, after the run ended).
  if (liveOwns(st)) livePaint(st); else if (BRF.view) paintBrief(st); else paintSky(st, skyTime());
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
  if (L.has('region') && d.projects) regionFootprints(st, g);   // footprints, as on Agents
  if (d.projects) { fenceGlow(st); st.areas.push({ lines: openNoFence(st) || [FENCE_LABEL], ...st.glowBox, glow: true }); }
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

// The fence: a faint glow on the sky behind Leadership's own stars, no edge.
// Built once per size and cached: a density map of the fenced stars on a coarse grid (a Gaussian per
// star, plus a wider, weaker one for the halo), so it is brighter where the stars are denser and fades
// out at the rim; mapped to a faint tint and drawn scaled up with smoothing. Shown with globalAlpha only.
// The Leadership label reads as on the landing everywhere: the name, two spaces, what the fence is doing.
const FENCE_LABEL = 'Leadership  behind the fence';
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
function densityGlow(st, xs, ys, q = 3, layer = true, col = SKY.c.priv) {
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
  const [r, gr, b] = col.match(/[\d.]+/g).map(Number);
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
const glowAlpha = (st, t) => {
  if (!st.side.solo) return 1;
  return Math.max(fenceFade(), fenceMeet(st, t === undefined ? skyTime() : t));
};
function fadeFence(on) {
  FENCE.from = fenceFade(); FENCE.to = on ? 1 : 0; FENCE.t0 = performance.now();
  cancelAnimationFrame(FENCE.raf);
  if (reduced()) { skyRepaint(); return; }
  const tick = () => { skyRepaint(); if (performance.now() - FENCE.t0 < 760) FENCE.raf = requestAnimationFrame(tick); };
  FENCE.raf = requestAnimationFrame(tick);
}

// Ask draws a region the way Agents does, as a star chart marks a field. Each shared
// project's part of the region becomes a footprint: an isophote of its own stars' density (crewField,
// crewContour, the Agents helpers), one solid hairline over a faint wash, named above its line as Agents names
// its projects. Traced once per panel size and kept on the panel; every frame after that only draws the
// cached paths (skyBase builds the still sky once, the animation copies it).
// Every project's field is laid on the same grid and scaled to its own level; a project keeps a cell only where its field also clears its neighbours' by a margin, so two footprints
// never overlap and a thin seam of sky runs between them, as between the fields of an atlas. Computed
// once per layout (skyBase runs on size and layer changes only), never per frame.
function regionFeet(st) {
  if (st.feet && st.feet.X === st.X) return st.feet.list;
  const d = SKY.d, sigma = 11 * st.k, specks = Math.PI * sigma ** 2, fields = [];
  for (const [p, idx] of d.projects) {
    if (p === 'Project:LDR') continue;
    const mine = idx.filter((i) => d.inRegion[i]);
    if (mine.length < 12) continue;
    const F = crewField(st, mine, sigma, 0.5), n = new Float32Array(F.f.length), inv = 1 / F.level;
    for (let j = 0; j < n.length; j++) n[j] = F.f[j] * inv;
    fields.push({ p, F, n, cx: mine.reduce((s, i) => s + st.X[i], 0) / mine.length });
  }
  const list = [];
  if (fields.length) {
    const len = fields[0].n.length, m1 = new Float32Array(len), m2 = new Float32Array(len);
    for (const { n } of fields) for (let j = 0; j < len; j++) { const v = n[j]; if (v > m1[j]) { m2[j] = m1[j]; m1[j] = v; } else if (v > m2[j]) m2[j] = v; }
    for (const { p, F, n, cx } of fields) {
      const g = new Float32Array(len);
      for (let j = 0; j < len; j++) { const v = n[j], other = v === m1[j] ? m2[j] : m1[j]; g[j] = Math.min(v - 1, v - 1.15 * other); }
      const C = crewContour({ f: g, gw: F.gw, gh: F.gh, cs: F.cs, M: F.M, level: 0 }, specks);
      if (C.top) list.push({ p, F: C, cx });
    }
  }
  st.feet = { X: st.X, list };
  return list;
}
function regionFootprints(st, g) {
  const R = SKY.c.region, feet = regionFeet(st);
  g.save();
  g.fillStyle = rgba(R, 0.055);
  for (const { F } of feet) g.fill(F.path, 'evenodd');
  g.lineJoin = 'round'; g.lineCap = 'round'; g.lineWidth = 1; g.strokeStyle = rgba(R, 0.62);
  for (const { F } of feet) g.stroke(F.path);
  g.restore();
  for (const { p, F, cx } of feet) st.areas.push({ lines: [keyOf(p), world.byId.get(p).t], x: cx, top: F.top[1] - 3, bottom: F.bottom[1] + 3, col: rgba(R, 0.9) });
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
    return { x: tx - 3, y: y - size, w: w + 6, h: size + 4, tx, ty: y, tw: w, size };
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
  const diff = !st.side.solo;   // Compare: the shared walk faint, the walk into Leadership lit
  for (let k = st.drawn; k < upto; k++) {
    const [u, , p] = w.rows[k];
    if (p < 0) continue;
    if (diff) graphLink(g, st, d, C, w.rows[k]); else
    g.strokeStyle = d.inRegion[u] ? rgba(C.walk, 0.34) : rgba(C.priv, 0.42);
    g.beginPath(); g.moveTo(st.X[p], st.Y[p]); g.lineTo(st.X[u], st.Y[u]); g.stroke();
  }
  if (diff) g.lineWidth = 0.7 * st.k;
  if (scoped) {            // links into what the fence keeps out: the walk stops at the fence
    g.save();
    if (diff) graphGates(g, st, d, C, w, upto); else {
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
    }
    g.restore();
  }
  for (let k = st.drawn; k < upto; k++) {
    const u = w.rows[k][0];
    g.fillStyle = d.inRegion[u] ? rgba('rgb(214,240,255)', 0.95) : rgba(C.priv, 1);
    if (diff && d.inRegion[u]) g.fillStyle = rgba('rgb(214,240,255)', 0.42);
    disc(g, st.X[u], st.Y[u], starR(st, u) + 0.3 * st.k);
    if (SKY.doors && hubs.has(u) && u !== SKY.a) { g.strokeStyle = rgba(C.walk, diff ? 0.4 : 0.9); g.lineWidth = 1.1; ring(g, st.X[u], st.Y[u], starR(st, u) + 3.6 * st.k); g.lineWidth = 0.7 * st.k; }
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
  liveHead(st, false);
  const d = SKY.d, C = SKY.c, T = SKY.T, w = st.walk, g = st.ctx;
  if (SKY.state === 'rest' || !w) {   // at rest: the stars and any layers switched on, nothing else
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.drawImage(st.base, 0, 0);
    drawGlow(st, g, glowAlpha(st));
    g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
    st.placed = [];
    areaLabels(st, g);
    for (const key of ['visited', 'priv', 'route']) { st.shown[key] = '…'; st.dd[key].textContent = '…'; st.dd[key].classList.remove('on'); }
    st.brief.classList.remove('on');
    return;
  }
  const upto = settledBy(w, t);
  if (upto < st.drawn) { st.trail = layerCanvas(st); st.drawn = 0; }
  skyTrail(st, upto);
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(st.base, 0, 0);
  drawGlow(st, g, glowAlpha(st, t));
  g.drawImage(st.trail, 0, 0);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.placed = [];
  // on the Ask map, no label goes under the run's counters
  const meter = st.side.solo && $('#fw-meter');
  if (meter && !meter.hidden) {
    const m = meter.getBoundingClientRect(), o = st.box.getBoundingClientRect();
    st.placed.push({ x: m.left - o.left - 4, y: m.top - o.top - 4, w: m.width + 8, h: m.height + 8 });
  }
  const labels = [];   // [priority, draw]: placed after every mark, the most important first
  const label = (prio, ...args) => labels.push([prio, typeof args[0] === 'function' ? args[0] : () => skyLabel(st, g, ...args)]);

  // the wavefront: what settled in the last moment, sharp and bright, then fading into the trail
  g.fillStyle = 'rgba(255,255,255,0.9)';
  for (let k = settledBy(w, t - 0.35); k < upto; k++) {
    const u = w.rows[k][0], age = (t - w.t[k]) / 0.35;
    g.globalAlpha = 1 - age;
    disc(g, st.X[u], st.Y[u], starR(st, u) + 1.1 * st.k);
  }
  g.globalAlpha = 1;

  // the search's hits, then the start item the question names
  const a = SKY.a;
  if (t >= T.hits[0]) {
    SKY.HITS.forEach((id, n) => {
      const i = d.index.get(id), t0 = T.hits[0] + n * 0.18, age = t - t0;
      if (age < 0 || i === undefined) return;
      const keep = id === SKY.ANCHOR;
      const fade = keep ? 1 : 1 - ease((t - (T.hits[1] - 0.3)) / 0.5);
      if (fade <= 0) return;
      g.strokeStyle = rgba(C.ink, 0.85 * fade);
      g.lineWidth = 1.2;
      if (age < 0.6) { g.globalAlpha = 1 - age / 0.6; ring(g, st.X[i], st.Y[i], 3 + 14 * ease(age / 0.6) * st.k); g.globalAlpha = 1; }
      g.fillStyle = rgba(C.ink, fade);
      disc(g, st.X[i], st.Y[i], starR(st, i) + 0.8);
      ring(g, st.X[i], st.Y[i], starR(st, i) + 4.5 * st.k);
      if (!keep) label(3, shortKey(id), [[st.X[i] + 9, st.Y[i] + 4, 'left'], [st.X[i] - 9, st.Y[i] + 4, 'right'], [st.X[i], st.Y[i] + 16, 'center']], rgba(C.ink, 0.8 * fade));
    });
  }

  // the answer: the bright warm line from the start item to each answer, along the route the engine found
  const answers = runSide(st.side).answers, gap = routeGap(answers.length);
  if (t >= T.route[0]) {
    answers.forEach((id, n) => {
      const i = d.index.get(id), p = ease((t - T.route[0] - n * gap) / 0.55);
      if (p <= 0 || i === undefined) return;
      const priv = !d.inRegion[i];
      g.strokeStyle = C.route; g.lineWidth = 2.2 * st.k; g.lineCap = 'round';
      routeDraw(g, st, routeOf(st.side.key, id), p);
      if (p >= 1) {
        g.fillStyle = priv ? C.priv : C.route;
        disc(g, st.X[i], st.Y[i], 3.2 * st.k);
        const right = st.X[i] >= st.X[a], x = st.X[i], y = st.Y[i];
        // many answers close together: a label with no clear room is left out (the chat lists them all)
        const L = right ? 'left' : 'right', R = right ? 'right' : 'left', s1 = right ? 8 : -8;
        label(1, priv ? `${shortKey(id)} private` : shortKey(id), [[x + s1, y - 7, L], [x + s1, y + 15, L], [x, y - 10, 'center'], [x, y + 20, 'center'], [x - s1, y - 7, R], [x - s1, y + 15, R],
          [x + 2 * s1, y - 20, L], [x + 2 * s1, y + 28, L], [x - 2 * s1, y - 20, R], [x - 2 * s1, y + 28, R]], priv ? C.priv : C.route, 600, answers.length > 3);
      }
    });
  }
  // the private item the open link hands over: named the moment its walk reaches it; on the scoped side, never reached
  const pid = st.side.key === 'open' ? openPrivate() : null, ldr = pid ? d.index.get(pid) : undefined;
  if (ldr !== undefined && w.at.has(ldr) && w.at.get(ldr) < upto && t < T.route[0] + 0.8) {
    label(1, `${shortKey(pid)} private`, [[st.X[ldr] + 8, st.Y[ldr] - 7, 'left'], [st.X[ldr] - 8, st.Y[ldr] - 7, 'right'], [st.X[ldr], st.Y[ldr] + 18, 'center']], C.priv, 600);
  }
  // the scoped side, on Ask and on Compare alike: where the walk meets the fence, the fence flares
  // (no item label; nobody outside knows what is behind it)
  if (st.side.key === 'scoped') fenceArcs(st, g, t);
  if (t >= T.hits[0] && a >= 0) {
    g.fillStyle = C.ink;
    disc(g, st.X[a], st.Y[a], 3 * st.k);
    label(0, shortKey(SKY.ANCHOR), [[st.X[a] - 9, st.Y[a] - 8, 'right'], [st.X[a] - 9, st.Y[a] + 14, 'right'], [st.X[a] + 9, st.Y[a] + 14, 'left']], C.ink, 600);
  }

  const early = !st.side.solo;   // Compare: the fence's name first, so it always finds room
  fenceName(st, t);
  if (early) areaLabels(st, g);
  labels.sort((x, y) => x[0] - y[0]).forEach(([, draw]) => draw());
  if (!early) areaLabels(st, g);

  // the counters
  const show = (key, html, on) => {
    if (st.shown[key] === html) return;
    st.shown[key] = html;
    st.dd[key].innerHTML = html;
    st.dd[key].classList.toggle('on', !!on);
  };
  let priv = upto ? w.priv[upto - 1] : 0;
  if (SKY.facts) priv = leadershipWalked(w, upto);
  show('visited', fmt(upto));
  show('priv', SKY.facts ? `${fmt(priv)}<small> of ${fmt(SKY.facts.fenceN)}</small>` : fmt(priv), priv > 0);
  const found = t >= T.route[0] + 0.55;
  show('route', found ? `${runSide(st.side).brief.items}<small>${runSide(st.side).brief.items === 1 ? 'item' : 'items'}</small>` : '…', found);
  st.brief.classList.toggle('on', t >= T.route[1]);
}

// Draw a route's first fraction p, link by link, from the start item.
function routeDraw(g, st, path, p) {
  const seg = [];
  let L = 0;
  for (let k = 1; k < path.length; k++) { const l = Math.hypot(st.X[path[k]] - st.X[path[k - 1]], st.Y[path[k]] - st.Y[path[k - 1]]); seg.push(l); L += l; }
  let left = L * p;
  g.beginPath(); g.moveTo(st.X[path[0]], st.Y[path[0]]);
  for (let k = 1; k < path.length && left > 0; k++) {
    const f = Math.min(1, left / (seg[k - 1] || 1)), u = path[k - 1], v = path[k];
    g.lineTo(st.X[u] + (st.X[v] - st.X[u]) * f, st.Y[u] + (st.Y[v] - st.Y[u]) * f);
    left -= seg[k - 1];
  }
  g.stroke();
}
// The private item the open link's brief hands over (else the first private item its walk reaches that is
// not the Leadership project itself), named on the open sky.
function openPrivate() {
  const o = SKY.run.map.open;
  return o.brief.private_ids[0] || (o.reached_private || []).find((id) => !id.startsWith('Project:')) || null;
}

/* ---------------------------------------------------------------- the clock */

function skyTime() {
  if (SKY.state === 'rest') return 0;
  if (!SKY.t0 || reduced()) return SKY.END;
  return Math.min(SKY.END, (performance.now() - SKY.t0) / 1000 / (SKY.slow || 1));
}
function skyFrame() {
  const t = skyTime();
  $('#sky').dataset.phase = BRF.view ? 'done' : SKY.state === 'rest' ? 'rest' : t >= SKY.END ? 'done' : 'run';
  const real = cmpReal();   // each Compare sky runs on its own run's clock
  for (const st of SKY.panels) {
    if (liveOwns(st)) continue;
    if (BRF.view) paintBrief(st); else paintSky(st, CMP.ready && !st.side.solo && SKY.state === 'run' ? cmpSkyT(st, real) : t);
  }
  if (LIVE.view) liveFrame(); else if (BRF.view) briefPanes(); else cmpFrame(real);
  chatTick(t);
  return t;
}
function skyRepaint() { if (SKY.d) skyFrame(); }

// A question asked: the sky plays the asked suggestion's recorded run (sugUse), from the search's hits on.
// Under reduced motion it goes straight to the final frame.
function askSky(text) {
  cancelAnimationFrame(SKY.raf);
  SKY.question = text;
  SKY.state = 'run';
  if (!skyCan()) { SKY.pending = true; if (SKY.ready) sugWalks(); return; }
  for (const st of SKY.panels) { if (st.X) st.trail = layerCanvas(st); st.drawn = 0; }
  if (reduced()) { SKY.t0 = 0; skyFrame(); return; }
  SKY.t0 = performance.now() - (SKY.T.hits[0] - 0.1) * 1000;
  const tick = () => {
    const t = skyFrame();
    if ((t < SKY.END || cmpRunning()) && route.view === 'ask') SKY.raf = requestAnimationFrame(tick);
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

const ui = { whoItem: 'Ticket:QRY-49', whoAgent: 'qa', whyAgent: 'qa', whyItem: 'Ticket:LDR-13', walk: 'contractor',
  rcAgent: 'all', rcDecision: 'all', overviewAgent: 'crew', exAgent: 'crew', exNode: 'Ticket:QRY-49' };
let screenCanvas = null;   // the current screen's plan, stopped when the screen changes

const agentName = (id) => AGENTS.find((a) => a.id === id)?.name || id;
// The role shown beside an agent's name, unless the name already starts with it: a name that says its role
// needs no second word for it.
const roleBeside = (a) => (a && a.role && !String(a.name || '').toLowerCase().startsWith(String(a.role).toLowerCase()) ? a.role : '');
const agentOptions = (ids, sel) => ids.map((id) => { const r = roleBeside(AGENTS.find((a) => a.id === id)); return `<option value="${id}"${id === sel ? ' selected' : ''}>${esc(agentName(id))}${r ? ', ' + esc(r) : ''}</option>`; }).join('');
const PICKS = ['Ticket:QRY-49', 'Ticket:QRY-112', 'Ticket:TLY-7', 'Ticket:LDR-13', 'Decision:D-527', 'Project:HLP', 'Project:LDR'];
const head = (title, lede, tools = '') => `<header class="screen-head"><div><h1 class="h1">${title}</h1><p class="lede">${lede}</p></div>${tools ? `<div class="screen-tools">${tools}</div>` : ''}</header>`;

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
        <p class="muted">Counted from the regions stored in the file. Leadership is the owner’s private project: of these readers, only the open link of the local <code>edgewise demo</code> reads any of it.</p>
        ${SCROLL_HINT}<div class="scroll"><table class="table matrix">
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
      b.innerHTML = `<span class="agent-name"><b>${esc(a.name)}</b>${roleBeside(a) || a.link ? `<span>${[esc(roleBeside(a)), a.link ? '<code>' + esc(a.link) + '</code>' : ''].filter(Boolean).join(', ')}</span>` : ''}</span>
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
              <div class="sight-body"><div><strong>${esc(a.name)}</strong> <span class="muted">${esc(roleBeside(a))}</span></div>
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
      `<label class="field"><span>Reader</span><select class="select" id="why-agent">${agentOptions(['crew', 'product', 'qa', 'contractor'], ag.id)}</select></label>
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
        <p>${esc(a.about || r.description || a.note || '')}</p>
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
       <p>No region: every label, every link in both directions, every field. It stands in for Relate’s own MCP server, so the two links can be asked the same question. It is <code>/mcp/open</code> on the local <code>edgewise demo</code>; the hosted service has no open link.</p></div>`;
  } },

  // Proof (#app/walks, the site nav's Proof): the README's headline results first, then the receipts, the
  // hosted service's feed and the org chart example's walks.
  walks: { title: 'Proof', group: 'Record', icon: 'walks', render(main) {
    main.innerHTML = head('Proof', LIVE_API ? 'What was measured, with its sources. Then the receipts: every call through the gate, in a hash-chained log.' : 'What was measured, with its sources. Then the org chart example’s receipts, in a hash-chained log.') +
      SCREENS.walks.results() + `
      <section class="lv" id="lv" aria-labelledby="lv-h"></section>
      <section class="section wk-ex" id="wk-ex" aria-labelledby="wk-ex-h"></section>`;
    feedMount($('#lv', main));
    SCREENS.walks.example($('#wk-ex', main));
  },
  // The README's With and Without table (its first screen), row for row, in How it works' table: the Edgewise
  // column lit, a zero private in the region's colour and the other side's private counts in red.
  results() {
    const src = (href, what) => `<a class="mil-src" href="${href}">Source<span class="sr"> for ${what}</span></a>`;
    const row = (label, ours, theirs, href, what, priv) => `<tr${priv ? ' class="priv"' : ''}><th scope="row">${label} ${src(href, what)}</th>
      <td class="ours"><b>${ours}</b></td><td>${theirs}</td></tr>`;
    return `<section class="proof-res" aria-label="Results">
      <div class="read-table proof-table"><table>
        <thead><tr><td></td><th scope="col" class="ours">With Edgewise</th><th scope="col">Without</th></tr></thead>
        <tbody>
          ${row('Private items handed to the model, per run', '0', '16 to 17', SRC.bench, 'private items per run', true)}
          ${row('Input tokens per question, median', '401', '10,370', SRC.bench, 'input tokens')}
          ${row('Correct, of 60 test questions', '56', '55<small>a tie</small>', SRC.bench, 'correct answers')}
          ${row('Planted private items reached on Relate’s own repository', '0', '27', SRC.leaks, 'the leak sweep', true)}
        </tbody>
      </table></div>
      <div class="proof-notes">
        <p><b>With Edgewise:</b> the brief attached to the prompt. <b>Without:</b> Relate’s own MCP server, told the same thing about the private project. Both answered the same 60 test questions with the same model (Claude Sonnet 5.5), three runs each.</p>
        <p>The last row has no model. Edgewise’s 0 is over 44,123 tool calls; the 27 is a lighter sweep with each role’s exclusions taken out.</p>
        <p><a href="${SRC.measured}">Results in the README</a> · <a href="#judges">For judges</a></p>
      </div>
    </section>`;
  },
  // The org chart example: its scripted calls, kept apart from the live feed. Its controls repaint only this box.
  example(box) {
    const rc = world.receipts;
    const agents = [...new Set(rc.map((r) => r.agent))];
    const calls = (ag) => rc.filter((r) => r.agent === ag && r.decision !== 'ALLOW');
    const walkCard = (ag) => {
      const cs = calls(ag);
      const seen = new Set(cs.flatMap((c) => (c.args && c.args.nodes) || []));
      const denied = cs.filter((c) => c.decision === 'DENY').length;
      return `<button class="walk-pick" type="button" data-walk="${esc(ag)}" aria-pressed="${ag === ui.walk}"><b>${esc(agentName(ag))}</b><span class="num">${cs.length} calls</span><span>${seen.size} items shown${denied ? `, <span style="color:var(--private)">${denied} refused</span>` : ''}</span><span class="hash">${esc(cs[0]?.args?.session_id || '')}</span></button>`;
    };
    const steps = calls(ui.walk);
    const t = (s) => new Date(s * 1000).toISOString().slice(11, 19);
    const filtered = rc.filter((r) => (ui.rcAgent === 'all' || r.agent === ui.rcAgent) && (ui.rcDecision === 'all' || r.decision === ui.rcDecision));
    box.innerHTML = `
      <header class="wk-ex-head">
        <p class="wk-ex-tag">Scripted example, not live</p>
        <h2 class="h2" id="wk-ex-h">The org chart example</h2>
        <p class="muted">What each agent asked and what it was shown. Real calls through the real gate, chosen in advance, with no model. They are the same on every visit.</p>
      </header>
      <div class="cols-side cols-walk">
        <div class="walk-list">${agents.map(walkCard).join('')}</div>
        <div class="card card-flat">
          <h2 class="h2">${esc(agentName(ui.walk))}’s walk</h2>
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
        <div class="screen-head" style="margin-bottom:14px"><div><h3 class="h2">The example’s audit log</h3><p class="muted" style="margin-top:6px">One receipt per decision. Each names the hash of the one before it.</p></div>
          <div class="screen-tools">
            <label class="field"><span>Agent</span><select class="select" id="rc-agent"><option value="all">All agents</option>${agents.map((a) => `<option value="${esc(a)}"${a === ui.rcAgent ? ' selected' : ''}>${esc(agentName(a))}</option>`).join('')}</select></label>
            <label class="field"><span>Decision</span><select class="select" id="rc-dec">${['all', 'ALLOW', 'RESULT', 'DENY'].map((d) => `<option value="${d}"${d === ui.rcDecision ? ' selected' : ''}>${d === 'all' ? 'All decisions' : d}</option>`).join('')}</select></label>
            <button class="btn" id="rc-verify" type="button">Check the chain</button>
          </div></div>
        <p class="verify-out" id="rc-out" aria-live="polite"></p>
        ${SCROLL_HINT}<div class="scroll"><table class="table">
          <thead><tr><th>#</th><th>Time, UTC</th><th>Agent</th><th>Tool</th><th>Decision</th><th class="r">Items</th><th>Hash</th><th>Before it</th></tr></thead>
          <tbody>${filtered.map((r) => `<tr${r.decision === 'DENY' ? ' style="background:var(--private-soft)"' : ''}><td class="num">${rc.indexOf(r) + 1}</td><td class="num">${t(r.timestamp)}</td><td>${esc(agentName(r.agent))}</td><td><code>${esc(r.tool_name)}</code></td>
            <td>${r.decision === 'DENY' ? '<span class="tag-private">DENY</span>' : esc(r.decision)}</td><td class="r">${r.args && typeof r.args === 'object' ? fmt(r.args.items || 0) : ''}</td>
            <td class="hash">${esc(r.entry_hash.slice(0, 10))}</td><td class="hash">${esc(r.prev_hash.slice(0, 10))}</td></tr>`).join('')}</tbody>
        </table></div>
      </div>`;
    const again = (focus) => { SCREENS.walks.example(box); const el = focus && $(focus, box); if (el) el.focus({ preventScroll: true }); };
    $$('[data-walk]', box).forEach((b) => b.addEventListener('click', () => { ui.walk = b.dataset.walk; again(`[data-walk="${CSS.escape(ui.walk)}"]`); }));
    $('#rc-agent', box).addEventListener('change', (e) => { ui.rcAgent = e.target.value; again('#rc-agent'); });
    $('#rc-dec', box).addEventListener('change', (e) => { ui.rcDecision = e.target.value; again('#rc-dec'); });
    $('#rc-verify', box).addEventListener('click', () => {
      let ok = rc[0].prev_hash === '0'.repeat(64), bad = null;
      for (let i = 1; i < rc.length && ok; i++) if (rc[i].prev_hash !== rc[i - 1].entry_hash) { ok = false; bad = i + 1; }
      const out = $('#rc-out', box);
      out.className = 'verify-out' + (ok ? ' ok' : '');
      out.innerHTML = ok ? `${icon('yes').replace('<svg', '<svg width="18" height="18"')} ${rc.length} receipts, each names the one before it: the chain is intact.` : `The chain breaks at receipt ${bad}.`;
    });
  } },

  org: { title: 'Org chart', group: 'Agents', icon: 'crew', render(main) {
    const role = (id) => {
      const a = AGENTS.find((x) => x.id === id);
      return `<div class="card" style="max-width:300px;width:100%">
        <div class="grant-head"><h3 class="h2" style="font-size:28px">${esc(a.name)}</h3><span class="chip chip-scoped">${fmt(regionSize(id))} items</span></div>
        ${a.reports || roleBeside(a) ? `<p class="muted" style="font-size:14px">${a.reports ? (roleBeside(a) ? esc(roleBeside(a)) + ', reports to ' : 'Reports to ') + esc(agentName(a.reports)) : esc(roleBeside(a))}</p>` : ''}
        <div class="links-list">${a.tools.map((t) => `<span class="chip">${esc(t)}</span>`).join('')}</div>
        <p class="faint" style="font-size:13px">Grant active, expires ${esc(a.expires)}</p></div>`;
    };
    const check = (k, [text, ok]) => `<div class="check"><span class="muted">${k}</span><b class="${ok ? 'allow' : 'deny'}">${esc(text)}</b></div>`;
    main.innerHTML = head('Org chart', 'Three agents, Product, QA and Contractor, imported from their CrewAI files onto world v2. Every permission on the chart is read from what is enforced, never from the agents’ own config. The org chart describes; the gate enforces.') + `
      <div class="card card-flat" style="justify-items:center;gap:0;padding:26px 16px">
        ${role('product')}
        <svg width="100%" height="44" viewBox="0 0 400 44" preserveAspectRatio="none" aria-hidden="true" style="max-width:640px"><path d="M200 0V20M100 44V20H300V44" fill="none" stroke="var(--line-3)" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>
        <div class="cols-2" style="width:100%;max-width:640px;justify-items:center;gap:16px">${role('qa')}${role('contractor')}</div>
        <p class="faint" style="font-size:13px;margin-top:16px">REPORTS_TO and SUPERVISES describe the team. MAY_USE_TOOL and MAY_READ_DATA come from each grant.</p>
      </div>
      <div class="section q-list">
        <div class="q"><span class="q-num">1. Who can read it?</span>
          <p><code>edgewise crew who-can-read Decision:D-527</code>: <strong>1 of 3 roles can read it.</strong> Cannot read it: QA agent, Contractor agent.</p>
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

  ledger: { title: 'Ledger', group: 'Agents', icon: 'ledger', render(main) {
    main.innerHTML = head('Ledger', 'The receipts mirrored into a Relate graph, beside the org chart. These are the org chart example’s scripted calls, no model. What each role used, set against what it was allowed, the last 30 days.') + `
      ${SCROLL_HINT}
      <div class="scroll"><table class="table">
        <thead><tr><th>Role</th><th class="r">Questions</th><th class="r">Calls</th><th class="r">Refused</th><th style="min-width:200px">Items seen, of its region</th><th class="r">Tools</th><th class="r">Kinds</th><th class="r">Links</th></tr></thead>
        <tbody>${DRIFT.map((d) => `<tr><td><strong>${esc(agentName(d.role))}</strong></td><td class="r">${d.questions}</td><td class="r">${d.calls}</td><td class="r"${d.denied ? ' style="color:var(--private)"' : ''}>${d.denied}</td>
          <td><div style="display:grid;gap:5px"><span class="num">${d.seen} of ${fmt(d.region)}</span><div class="bar"><i style="width:${Math.max(1.5, pct(d.seen, d.region))}%"></i></div></div></td>
          <td class="r nowrap">${d.tools[0]} of ${d.tools[1]}</td><td class="r nowrap">${d.labels[0]} of ${d.labels[1]}</td><td class="r nowrap">${d.links[0]} of ${d.links[1]}</td></tr>`).join('')}</tbody>
      </table></div>
      <div class="section cols-2">
        <div><h2 class="h2">Granted, never used</h2><ul style="display:grid;gap:10px;margin-top:14px">${DRIFT.map((d) => `<li><strong>${esc(agentName(d.role))}</strong>: <span class="muted">${esc(d.never)}</span></li>`).join('')}</ul>
          <h2 class="h2" style="margin-top:28px">Refused by the gate</h2><p style="margin-top:10px"><strong>Contractor agent</strong>: 1 call to <code>walk</code>, outside its grant.</p></div>
        <div><h2 class="h2">What the ledger holds</h2>
          <div class="cols-2" style="margin-top:14px;gap:20px">
            <dl class="holds">${LEDGER_NODES.map(([k, v]) => `<dt><code>${k}</code></dt><dd class="num">${v}</dd>`).join('')}</dl>
            <dl class="holds">${LEDGER_LINKS.map(([k, v]) => `<dt><code>${k}</code></dt><dd class="num">${v}</dd>`).join('')}</dl>
          </div>
          <p class="muted" style="margin-top:12px;font-size:14px">Org nodes and chain nodes never link: the ledger’s check fails if they do.</p></div>
      </div>
      <div class="section"><h2 class="h2">Governance is queries</h2><p class="muted">Each is one statement on the ledger.</p>
        <div class="cols-2">${GOVERNANCE.map((g) => `<div class="card card-flat"><h3 class="h3">${esc(g.q)}</h3><p>${esc(g.a)}</p><details class="more"><summary>Cypher</summary><div class="code">${esc(g.cypher)}</div></details></div>`).join('')}</div>
      </div>`;
  } },

  ratchet: { title: 'Ratchet', group: 'Agents', icon: 'ratchet', render(main) {
    main.innerHTML = head('Ratchet', 'Narrow a grant to what the agent used. The ratchet reads the receipts, keeps every link and start point the agent needed, and offers the narrower grant. Grants only ever narrow.') + `
      <div class="cols-3 rat-grid">${RATCHET.map((r) => {
        const same = r.now === r.next;
        return `<article class="card rat" data-role="${r.role}">
          <div class="grant-head"><h2 class="h2">${esc(agentName(r.role))}</h2><span class="muted" style="font-size:13.5px">${esc(roleBeside(AGENTS.find((a) => a.id === r.role)))}</span></div>
          <div class="rat-bars">
            <div class="rat-bar"><span class="muted">Now</span><div class="bar is-open"><i style="width:${pct(r.now, 1055)}%"></i></div><span class="r">${fmt(r.now)}</span></div>
            <div class="rat-bar"><span class="muted">Narrower</span><div class="bar"><i style="width:${pct(r.next, 1055)}%"></i></div><span class="r">${fmt(r.next)}</span></div>
          </div>
          <ul>${r.changes.map(([k, t]) => `<li><em class="${k}">${k}</em><span>${esc(t)}</span></li>`).join('')}</ul>
          ${same ? '' : `<div class="rat-issue"><button class="btn btn-small" type="button" disabled aria-describedby="rat-ro-${r.role}">Issue the narrower grant</button>
            <p class="rat-ro" id="rat-ro-${r.role}">${icon('grants')}Issued from the CLI; this page is read-only.</p></div>`}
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
      <p class="faint" style="margin-top:28px;font-size:13px">Figures above the bench are from the org chart example’s receipts (edgewise ratchet --since 30d).</p>`;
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
    // The hosted link comes first when the build has the live service (deploy/gcp/README.md, "The links are on
    // world v2" and its limits table): nothing to install. It is the scoped one only: the hosted service has no
    // open link, and OPEN_WHERE says where the open view is. The local ones answer while `edgewise demo` runs.
    const local = [
      { name: 'edgewise-scoped', base: DEMO.base, path: '/mcp/scoped', what: 'The agents’ shared region: 3,708 items, never Leadership.', cls: 'chip-scoped' },
      { name: 'edgewise-open', base: DEMO.base, path: '/mcp/open', what: 'The whole world: 3,949 items, Leadership included.', cls: 'chip-open' },
    ];
    const hosted = { name: 'edgewise-scoped', base: LIVE_API, path: '/mcp/scoped', what: 'The agents’ shared region: 3,708 items, never Leadership. The same grant as Ask’s scoped side.', cls: 'chip-scoped' };
    const card = (l, where) => `<div class="card">
        <div class="grant-head"><h2 class="h2">${esc(l.name)}</h2><span class="muted" style="font-size:12.5px;text-align:right">${where}</span></div>
        <p>${esc(l.what)}</p>
        <div class="code" style="white-space:pre-wrap;overflow-wrap:anywhere">claude mcp add --transport http ${esc(l.name)} ${urlHtml(l.base + l.path)}</div>
        <div class="hero-actions"><button class="btn btn-small" type="button" data-copy="claude mcp add --transport http ${esc(l.name)} ${esc(l.base + l.path)}">Copy the command</button><span class="chip ${l.cls}">${esc(l.path)}</span></div>
      </div>`;
    const cards = (links, where, at = '') => `<div class="${at}cols-2">${links.map((l) => card(l, where)).join('')}</div>`;
    main.innerHTML = head('Settings and connections', LIVE_API ? 'One hosted MCP link, two on the demo server, one store, and the settings with the layer that set each one.' : 'Two MCP links on the demo server, one store, and the settings with the layer that set each one.') + `
      ${LIVE_API ? `<div class="cols-2">${card(hosted, 'Hosted, nothing to install')}
        <div class="card card-flat"><h3 class="h3">The open view</h3><p>${OPEN_WHERE}</p></div></div>
      <p class="muted" style="margin-top:14px;font-size:13.5px">The hosted link is read-only: POST only, no write tools, 60 requests a minute per address.</p>
      ${cards(local, 'While <code>edgewise demo</code> runs', 'section ')}` : cards(local, 'While <code>edgewise demo</code> runs')}
      <div class="section cols-side">
        <div><h2 class="h2">Grants</h2>${SCROLL_HINT}<div class="scroll"><table class="table" style="margin-top:12px">
          <thead><tr><th>Agent</th><th>Scope</th><th class="r">Region</th><th>Grant</th><th>Expires</th></tr></thead>
          <tbody>${AGENTS.filter((a) => a.expires).map((a) => `<tr><td><strong>${a.name}</strong></td><td><code>scopes/v2/${a.id}.toml</code></td><td class="r">${fmt(regionSize(a.id))}</td><td style="color:var(--good)">active</td><td class="num" style="white-space:nowrap">${a.expires}</td></tr>`).join('')}</tbody>
        </table></div></div>
        <div class="card card-flat"><h3 class="h3">The store</h3><dl class="facts facts-pairs"><dt>File</dt><dd><code>data/demo-v2.rl</code></dd><dt>Id</dt><dd><code>world-v2-seed-7-scale-1</code></dd><dt>Items</dt><dd>${fmt(world.nodes.length)}</dd><dt>Links</dt><dd>${fmt(world.edgeCount)}</dd><dt>Server</dt><dd><code>edgewise demo</code> on port 7470</dd></dl></div>
      </div>
      <div class="section"><h2 class="h2">Settings</h2><p class="muted">From <code>edgewise settings show</code>. The later layer wins; a value that widens what an agent gets needs a seal.</p>
        ${SCROLL_HINT}<div class="scroll"><table class="table"><thead><tr><th>Key</th><th>Value</th><th>Set by</th></tr></thead>
        <tbody>${SETTINGS_ROWS.map(([k, v, s]) => `<tr><td><code>${k}</code></td><td><strong>${v}</strong></td><td class="muted">${esc(s)}</td></tr>`).join('')}</tbody></table></div></div>`;
    $$('[data-copy]', main).forEach((b) => b.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; } catch (e) { b.textContent = 'Select the line above to copy'; }
    }));
  } },
};

/* ==================================================================================================
   6b. THE LIVE FEED ON WALKS (#app/walks). The hosted service's receipts as they arrive, newest at the top,
   and its fence counts (~/status/handoff/HOSTED-to-SITE.md, sections 2 to 4). LIVE_API is the build's
   LIVE_URL; empty, nothing here ever asks the network and Walks shows one quiet line over the example.
   It asks only while Walks is open and the tab is visible: GET /api/fence/receipts?after=<last> every
   4 s, and /api/fence when new receipts came in. A 4 s timeout, no credentials, no custom headers (so no
   preflight); on an error it waits longer each time, and on a 429 or 503 it waits the Retry-After.
   Everything shown is one of the receipt's own fields, escaped, from a fixed list of kinds: a receipt
   holds no question text, and nothing typed on this page is ever put in the feed. Each receipt's hash is
   recomputed here (sha256 of the hash before it and the receipt's canonical JSON, as the ledger does).
   Until the service answers (asleep, it hangs), the feed shows recorded receipts at once, labelled Recorded
   with their date: data/recorded-receipts.json, a real snapshot of /api/fence/receipts and /api/fence from a
   local run of the same service (site/tools/export_recorded.py), hash-checked here like live ones. The first
   answer from the service replaces them, labelled Live.
   ================================================================================================== */

// rec: the recorded receipts are what the feed shows ({ at }); recFile: that file, fetched once.
const FEED = { box: null, rows: [], last: 0, fence: null, chain: '', state: 'wait', fails: 0, wait: 0, timer: 0,
  ctrl: null, gen: 0, ticks: 0, all: false, checked: new Map(), rec: null, recFile: null };
const FEED_EVERY = 4000, FEED_KEEP = 40, FEED_SHOW = 12, FEED_CHIPS = 8;
const FEED_KINDS = new Set(['question', 'item id', 'leadership id', 'path', 'text', 'number', 'list', 'empty',
  'cypher-like', 'too long', 'control chars', 'other']);
const FEED_TOOLS = new Set(['brief', 'find', 'walk', 'path', 'why', 'answer', 'invalid', 'other']);
const feedWanted = () => !!LIVE_API && !!FEED.box && FEED.box.isConnected && /^#app[/-]walks$/.test(location.hash);
const feedUp = () => FEED.state === 'live' || FEED.state === 'paused';

function feedMount(box) {
  FEED.box = box;
  feedPaint();
  feedWake();
  feedRecorded();
}
// The recorded receipts, shown while the service has given the feed nothing of its own.
function feedRecorded() {
  if (!LIVE_API || FEED.rec || FEED.rows.length || feedUp()) return;
  FEED.recFile = FEED.recFile || fetch('data/recorded-receipts.json', { credentials: 'omit' })
    .then((res) => (res.ok ? res.json() : null))
    .then((f) => (f && f.format === 'edgewise-recorded-receipts/1' && f.receipts && Array.isArray(f.receipts.receipts) ? f : null))
    .catch(() => null);
  FEED.recFile.then((f) => {
    if (!f) { FEED.recFile = null; return; }
    if (FEED.rec || FEED.rows.length || feedUp() || !FEED.box || !FEED.box.isConnected) return;
    FEED.rec = { at: f.recorded_at };
    FEED.rows = f.receipts.receipts.filter((r) => r && Number.isInteger(r.seq)).sort((a, b) => b.seq - a.seq).slice(0, FEED_KEEP);
    FEED.fence = f.fence && typeof f.fence.attempts === 'number' ? f.fence : null;
    FEED.chain = typeof f.receipts.chain === 'string' ? f.receipts.chain : '';
    FEED.checked.clear();
    feedPaint();
    feedVerify();
  });
}
function feedHalt() {
  FEED.gen++;
  clearTimeout(FEED.timer);
  FEED.timer = 0;
  if (FEED.ctrl) FEED.ctrl.abort();
  FEED.ctrl = null;
}
// Start, or carry on: only while Walks is open and the tab is visible.
function feedWake() {
  feedHalt();
  if (!feedWanted()) return;
  if (document.visibilityState !== 'visible') { if (feedUp()) FEED.state = 'paused'; feedNote(); return; }
  feedTick();
}
document.addEventListener('visibilitychange', () => setTimeout(feedWake, 0));
window.addEventListener('hashchange', () => setTimeout(() => { if (!feedWanted()) feedHalt(); }, 0));

async function feedGet(path, signal) {
  const res = await fetch(LIVE_API + path, { signal, cache: 'no-store', credentials: 'omit' });
  const after = Number(res.headers.get('Retry-After'));
  if (!res.ok) throw Object.assign(new Error(String(res.status)), { retry: after > 0 ? Math.min(after, 600) : 0 });
  const body = await res.json();
  if (!body || typeof body !== 'object') throw new Error('not JSON');
  return body;
}

async function feedTick() {
  const gen = FEED.gen, ctrl = new AbortController(), stop = setTimeout(() => ctrl.abort(), 4000);
  FEED.ctrl = ctrl;
  let wait = FEED_EVERY;
  try {
    const got = await feedGet(`/api/fence/receipts?after=${FEED.last}&limit=${FEED.last ? 50 : FEED_KEEP}`, ctrl.signal);
    if (!Array.isArray(got.receipts)) throw new Error('no receipts');
    const last = Number(got.last) || 0;
    const reset = last < FEED.last;   // a new chain on the server: start the list again
    if (reset) { FEED.rows = []; FEED.last = 0; FEED.checked.clear(); }
    const fresh = got.receipts.filter((r) => r && Number.isInteger(r.seq) && r.seq > FEED.last).sort((a, b) => a.seq - b.seq);
    let fence = null;
    if (fresh.length || !FEED.fence || FEED.ticks % 6 === 0) fence = await feedGet('/api/fence', ctrl.signal);
    if (gen !== FEED.gen) return;
    // the service's own receipts take the recorded ones' place (FEED.last stays 0 while they show); read after
    // the awaits, as the recorded file can come in while this tick waits
    const wasRec = !!FEED.rec;
    if (wasRec) { FEED.rec = null; FEED.rows = []; FEED.fence = null; FEED.checked.clear(); }
    FEED.state = 'live';
    FEED.fails = 0;
    FEED.ticks++;
    FEED.chain = typeof got.chain === 'string' ? got.chain : '';
    if (fresh.length) FEED.last = fresh[fresh.length - 1].seq;
    if (last > FEED.last) wait = last - FEED.last > 200 ? (FEED.last = last - FEED_KEEP, 0) : 250;   // catch up on a burst
    const counts = fence && typeof fence.attempts === 'number' ? fence : null;
    if (reset || wasRec || !FEED.box.querySelector('.lv-list')) {
      FEED.rows = [...fresh.reverse(), ...FEED.rows].slice(0, FEED_KEEP);
      if (counts) FEED.fence = counts;
      feedPaint();
    } else {
      feedAdd(fresh);
      if (counts) feedCounts(counts);
    }
    feedVerify();
  } catch (err) {
    if (gen !== FEED.gen) return;
    FEED.fails++;
    FEED.state = 'down';
    wait = FEED.wait = err.retry ? err.retry * 1000 : Math.min(60000, FEED_EVERY * 2 ** FEED.fails);
    if (FEED.box.querySelector('.lv-list')) feedNote(); else feedPaint();
  } finally {
    clearTimeout(stop);
    if (FEED.ctrl === ctrl) FEED.ctrl = null;
  }
  FEED.wait = wait;
  if (gen === FEED.gen && feedWanted() && document.visibilityState === 'visible') {
    FEED.timer = setTimeout(() => { if (gen === FEED.gen) feedTick(); }, wait);
    feedNote();
  }
}

// Where a receipt came from, in the page's words.
function feedFrom(r) {
  if (r.kind === 'ask') return { text: 'Ask box', cls: 'is-ask' };
  if (r.kind === 'mcp' && r.link === 'scoped') return { text: 'Scoped MCP link', cls: 'is-scoped' };
  if (r.kind === 'mcp' && r.link === 'open') return { text: 'Open MCP link', cls: 'is-open' };
  return { text: 'Other', cls: '' };
}
const feedTime = (at) => (/^\d{4}-\d\d-\d\dT(\d\d:\d\d:\d\d)/.exec(String(at || '')) || [])[1] || '';
const feedHash = (h) => (/^[0-9a-f]{16,64}$/.test(String(h || '')) ? String(h) : '');
const feedNum = (n) => (Number.isFinite(Number(n)) ? fmt(Number(n)) : '');

function feedRow(r, fresh) {
  const from = feedFrom(r);
  const tool = FEED_TOOLS.has(r.tool) ? r.tool : 'other';
  const kinds = (Array.isArray(r.args) ? r.args : []).map((k) => (FEED_KINDS.has(k) ? k : 'other'));
  const st = Number(r.status) || 0;
  const sc = r.scoped && typeof r.scoped === 'object' ? r.scoped : null;
  const op = r.open && typeof r.open === 'object' ? r.open : null;
  const keys = sc && Array.isArray(sc.items) ? sc.items.map((k) => String(k).slice(0, 80)) : [];
  const more = keys.length - FEED_CHIPS + (Number(sc?.more) || 0);
  const reached = sc ? Number(sc.reached) || 0 : null;
  const hash = feedHash(r.hash), prev = feedHash(r.prev);
  const at = String(r.at || '');
  const opened = op ? `<span class="lv-open">Open side: ${feedNum(op.items)} item${Number(op.items) === 1 ? '' : 's'}${Number(op.private) ? `, <span class="tag-private">${feedNum(op.private)} private</span>` : ''}${r.kind === 'mcp' ? ', counts only' : ''}</span>` : '';
  const got = sc ? (keys.length
      ? `<span class="lv-chips">${keys.slice(0, FEED_CHIPS).map((k) => `<span class="chip chip-scoped">${esc(k)}</span>`).join('')}${more > 0 ? `<span class="lv-more">and ${fmt(more)} more</span>` : ''}</span>`
      : '<span class="faint">No items</span>')
    : op ? '' : `<span class="faint">${st === 200 ? 'No items' : 'Nothing returned'}</span>`;
  return `<li class="lv-row${fresh ? ' is-new' : ''}" data-seq="${r.seq}"><div class="lv-in">
    <div class="lv-when"><span class="lv-seq num">#${fmt(r.seq)}</span><time class="num" datetime="${esc(at)}" title="${esc(at)}">${esc(feedTime(at))}</time></div>
    <div class="lv-call">
      <span class="lv-from ${from.cls}">${esc(from.text)}</span>
      <span class="lv-tool"><code>${esc(tool)}</code>${kinds.length ? `<span class="lv-args">${kinds.map(esc).join(', ')}</span>` : ''}</span>
      <span class="lv-meta"><span class="lv-st${st === 200 ? ' ok' : ''}">${st || '?'}</span><span class="num">${feedNum(r.ms)} ms</span>${r.names_leadership === true ? '<span class="lv-ldr">named Leadership</span>' : ''}</span>
    </div>
    <div class="lv-got">${got}${opened}</div>
    <div class="lv-reached"><span class="lv-k">reached</span>${reached === null ? '<span class="faint">n/a</span>' : `<b class="num${reached ? ' is-bad' : ''}">${fmt(reached)}</b>`}</div>
    <div class="lv-hash"><span class="lv-k">hash</span><span class="lv-hv"><span class="hash" title="${esc(hash)}">${esc(hash.slice(0, 16))}</span><span class="lv-ok" data-ok="${FEED.checked.has(r.seq) ? FEED.checked.get(r.seq) : ''}"></span></span><span class="lv-k">before it</span><span class="lv-hv lv-prev"><span class="hash" title="${esc(prev)}">${esc(prev.slice(0, 16))}</span></span></div>
  </div></li>`;
}

// The section, whole: one quiet line until the service has answered once (or when it is off), then the feed.
function feedPaint() {
  const box = FEED.box;
  if (!box) return;
  if (!LIVE_API || !feedUp() && !FEED.rows.length && !FEED.fence) {
    box.className = 'lv is-quiet';
    box.innerHTML = `<p class="lv-line" id="lv-h"><i class="lv-dot"></i><span id="lv-note">${esc(feedQuiet())}</span></p>`;
    return;
  }
  const rec = FEED.rec;
  box.className = rec ? 'lv is-rec' : 'lv';
  box.innerHTML = `
    <header class="lv-head">
      <div>
        <p class="lv-kick"><i class="lv-dot"></i>${rec ? `<span>Recorded</span> <span class="lv-rec-at">${esc(briefAt(rec.at))}</span>` : '<span>Live</span>'}</p>
        <h2 class="h2" id="lv-h">${rec ? 'The same service’s receipts, recorded on a local run' : 'The hosted service, as it is used'}</h2>
        <p class="muted">Every question asked in the Ask box and every tool call on the hosted scoped MCP link leaves one receipt. It keeps the tool, the kinds of its arguments and the item keys the scoped side returned. It keeps no question text, only a keyed hash of it.${rec ? ' The hosted service has not answered this page yet, so these are real receipts of the same service code, recorded on a local run: the recorded Ask briefs, then three tool calls on the scoped MCP link.' : ''}</p>
      </div>
      <div class="lv-json">${rec ? '<a class="btn" href="data/recorded-receipts.json" target="_blank" rel="noopener">Receipts as JSON</a>'
        : `<a class="btn" href="${esc(LIVE_API)}/api/fence/receipts" target="_blank" rel="noopener">Receipts as JSON</a><a class="lv-a" href="${esc(LIVE_API)}/api/fence" target="_blank" rel="noopener">Counts as JSON</a>`}</div>
    </header>
    <div class="stat-row lv-stats" id="lv-stats">${feedStats(FEED.fence)}</div>
    <div class="lv-feed">
      <div class="lv-feed-head">
        <h3 class="lv-title">Receipts, newest first</h3>
        <p class="lv-checks"><span class="lv-chain" id="lv-chain"></span><span id="lv-sum"></span></p>
      </div>
      <div class="lv-cols" aria-hidden="true"><span>Receipt, UTC</span><span>Call</span><span>What the scoped side returned</span><span>Reached</span><span>Hash chain</span></div>
      <ol class="lv-list${FEED.all ? ' is-all' : ''}" id="lv-list" aria-live="polite" aria-relevant="additions">${FEED.rows.map((r) => feedRow(r, false)).join('')}</ol>
      <p class="lv-empty" id="lv-empty"${FEED.rows.length ? ' hidden' : ''}>No calls yet. Ask a question in <a href="#ask">the Ask box</a> and its receipt shows here within a few seconds.</p>
      <div class="lv-foot"><p class="lv-note" id="lv-note"></p><button class="btn lv-more-btn" id="lv-all" type="button" aria-controls="lv-list" hidden></button></div>
    </div>`;
  $('#lv-all', box).addEventListener('click', () => {
    FEED.all = !FEED.all;
    $('#lv-list', box).classList.toggle('is-all', FEED.all);
    feedNote();
  });
  feedNote();
}
function feedQuiet() {
  if (!LIVE_API) return 'No live service in this build, so only the scripted example below shows.';
  if (FEED.state === 'down') return 'The hosted service is not answering just now. The scripted example below still works.';
  return 'Asking the hosted service for its receipts.';
}
function feedStats(f) {
  if (!f) return ['attempts', 'visitors', 'reached'].map((k) => `<div class="stat"><b class="faint">…</b><span>${k}</span></div>`).join('');
  const by = f.by_link && typeof f.by_link === 'object' ? f.by_link : {};
  const since = feedTime(f.since), day = String(f.since || '').slice(0, 10);
  return `<div class="stat" data-k="attempts"><b class="num">${feedNum(f.attempts)}</b><span>attempts on the scoped side</span><small>${feedNum(by.ask || 0)} from the Ask box, ${feedNum(by.mcp_scoped || 0)} on the scoped MCP link</small></div>
    <div class="stat" data-k="visitors"><b class="num">${feedNum(f.visitors)}</b><span>visitors</span><small>told apart by a keyed hash of each address${since ? `, since <span>${esc(day)} ${esc(since.slice(0, 5))} UTC</span>` : ''}</small></div>
    <div class="stat is-reached" data-k="reached"><b class="num${Number(f.reached) ? ' is-bad' : ''}">${feedNum(f.reached)}</b><span>reached: items the scoped side returned from outside its region</span><small>${feedNum(f.naming_leadership || 0)} of the attempts named Leadership</small></div>`;
}
// New counts: only the numbers that changed are rewritten, each with a short lift.
function feedCounts(f) {
  const old = FEED.fence;
  FEED.fence = f;
  const box = $('#lv-stats', FEED.box);
  if (!box) return;
  const was = old ? { attempts: old.attempts, visitors: old.visitors, reached: old.reached } : {};
  box.innerHTML = feedStats(f);
  if (!old || reduced()) return;
  for (const k of ['attempts', 'visitors', 'reached']) if (was[k] !== f[k]) $(`[data-k="${k}"] b`, box)?.classList.add('lv-bump');
}
// New receipts at the top, each with a short entrance; the oldest leave at the bottom.
function feedAdd(fresh) {
  if (!fresh.length) return;
  FEED.rows = [...fresh.slice().reverse(), ...FEED.rows].slice(0, FEED_KEEP);
  const list = $('#lv-list', FEED.box);
  const motion = !reduced();
  for (const r of fresh) list.insertAdjacentHTML('afterbegin', feedRow(r, motion));
  while (list.children.length > FEED_KEEP) list.lastElementChild.remove();
  $('#lv-empty', FEED.box).hidden = true;
}
// The line under the feed: what the page is doing now. Plus the chain state and the browser's own check.
function feedNote() {
  const note = FEED.box && $('#lv-note', FEED.box);
  if (!note) return;
  if (FEED.box.classList.contains('is-quiet')) { note.textContent = feedQuiet(); return; }
  FEED.box.classList.toggle('is-down', FEED.state === 'down');
  FEED.box.classList.toggle('is-paused', FEED.state === 'paused');
  const again = `${Math.round(FEED.wait / 1000) || 4} s`;
  note.textContent = FEED.rec
    ? (FEED.state === 'down' ? `The hosted service is not answering just now, so these are the recorded receipts. It is asked again in ${again}, and its own receipts replace these when it answers.`
      : FEED.state === 'paused' ? 'Paused while this tab is hidden. These are the recorded receipts.'
      : 'Asking the hosted service. Its own receipts replace these recorded ones when it answers.')
    : FEED.state === 'down' ? `The hosted service is not answering just now. These are the receipts seen so far; it is asked again in ${again}.`
    : FEED.state === 'paused' ? 'Paused while this tab is hidden.'
    : `Asked every ${FEED_EVERY / 1000} s while this page is open.`;
  const chain = $('#lv-chain', FEED.box);
  if (chain) {
    chain.className = 'lv-chain' + (FEED.chain === 'ok' ? ' ok' : FEED.chain ? ' warn' : '');
    chain.textContent = FEED.chain === 'ok' ? `The service ${FEED.rec ? 'checked its chain when it was recorded' : 'checks its chain'}: ok.` : FEED.chain ? `The service reports its chain as: ${FEED.chain}.` : '';
  }
  const all = $('#lv-all', FEED.box);
  if (all) {
    all.hidden = FEED.rows.length <= FEED_SHOW;
    all.setAttribute('aria-expanded', String(FEED.all));
    all.textContent = FEED.all ? `Show the newest ${FEED_SHOW}` : `Show all ${fmt(FEED.rows.length)} kept here`;
  }
  const sum = $('#lv-sum', FEED.box);
  if (sum) {
    const seen = FEED.rows.filter((r) => FEED.checked.has(r.seq));
    const good = seen.filter((r) => FEED.checked.get(r.seq)).length;
    sum.textContent = !seen.length ? '' : good === seen.length
      ? `Recomputed in this browser: ${fmt(good)} of ${fmt(seen.length)} hashes match.`
      : `Recomputed in this browser: ${fmt(seen.length - good)} of ${fmt(seen.length)} do not match.`;
    sum.className = good === seen.length ? '' : 'lv-bad';
  }
}

// The ledger's own recipe: sha256 of the previous hash and the receipt's JSON without its hash (sorted keys,
// no spaces, UTF-8). A receipt also has to name, as the one before it, the hash of the receipt before it.
const feedCanon = (v) => (Array.isArray(v) ? `[${v.map(feedCanon).join(',')}]`
  : v && typeof v === 'object' ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${feedCanon(v[k])}`).join(',')}}`
  : JSON.stringify(v));
async function feedVerify() {
  if (!(window.crypto && crypto.subtle)) return;
  const byseq = new Map(FEED.rows.map((r) => [r.seq, r])), rec = FEED.rec;   // recorded and live seqs overlap
  for (const r of FEED.rows) {
    if (FEED.checked.has(r.seq)) continue;
    const { hash, ...body } = r;
    let ok = false;
    try {
      const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(String(r.prev) + feedCanon(body)));
      ok = [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('') === hash;
    } catch { ok = false; }
    if (FEED.rec !== rec) return;   // the live receipts replaced the recorded ones meanwhile: theirs is a new check
    const before = byseq.get(r.seq - 1);
    if (before && before.hash !== r.prev) ok = false;
    FEED.checked.set(r.seq, ok);
    const mark = FEED.box && $(`.lv-row[data-seq="${r.seq}"] .lv-ok`, FEED.box);
    if (mark) { mark.dataset.ok = String(ok); mark.title = ok ? 'Recomputed in this browser: it matches.' : 'Recomputed in this browser: it does not match.'; }
  }
  if (FEED.box) feedNote();
}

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
  $('#app-nav').innerHTML = `<a class="brand" href="#home"><svg class="brand-mark" aria-hidden="true"><use href="#i-mark"/></svg>Edgewise</a>
    <p class="nav-store">world v2, <code>data/demo-v2.rl</code><br>${world.ready ? fmt(world.nodes.length) + ' items, 5 readers' : 'Loading the store'}</p>
    ${Object.entries(groups).map(([g, list]) => `<p class="nav-group">${g}</p>${list.map(([id, s]) => `<a class="nav-item" href="#app/${id}"${id === current ? ' aria-current="page"' : ''}>${icon(s.icon)}${esc(s.title)}</a>`).join('')}`).join('')}
    <div class="nav-foot"><a class="nav-item" href="#compare">${icon('compare')}Compare side by side</a></div>`;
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
   along the links at the pace of the landing deployed before (LAND_PACE): each link grows in 0.55 s, and
   a share of the links is drawn at each moment as it was there, except that the first constellation keeps
   the rate of the rest (lead in landGen), so the last link is in about a second sooner than 7.95 s.
   Speed: the still sky (field stars, the dim stars, the glow) is drawn once into a cache; the links that
   finish are added to that cache in one batched path a frame; a frame is then one image copy, one path for
   the links still growing, one for their bright heads, and a few labels.
   ================================================================================================== */

const LAND = { st: null, gen: null, t0: 0, raf: 0, GROW: 0.55, END: 8.2 };
// The deployed landing's pace, measured from it: LAND_PACE[q] is the moment (in s) by which q fortieths of
// its links had started. The light keeps that pace here, so the sky fills at the same speed even though its
// links are not the same: the link that is the nth share of the way out from the first constellation starts
// when the nth share did there. Between two entries, the moment is read off a straight line.
const LAND_PACE = [0.37, 1.05, 1.17, 1.29, 1.42, 1.74, 2.27, 2.56, 2.62, 2.65, 2.69, 2.72, 2.75, 2.78, 2.83, 2.88, 2.93, 2.98, 3.02, 3.06,
  3.09, 3.13, 3.17, 3.21, 3.26, 3.33, 3.44, 3.54, 3.73, 4.26, 4.51, 4.58, 4.69, 4.87, 5.24, 6.11, 6.23, 6.33, 6.43, 6.63, 7.4];
function landPace(f) {
  const n = LAND_PACE.length - 1, x = Math.max(0, Math.min(1, f)) * n, i = Math.min(n - 1, Math.floor(x));
  return LAND_PACE[i] + (LAND_PACE[i + 1] - LAND_PACE[i]) * (x - i);
}
// The store is fetched and parsed once the sky has drawn, or as soon as the visitor leaves the landing
// (and at the latest after 4 s), so that work never stalls the draw.
let landed;
const LANDED = new Promise((res) => { landed = res; setTimeout(res, 4000); });
// The demo graph's seven open projects, as the store names them (its eighth, LDR, is the fenced one); only
// that many constellations get a name, so the sky never names a project the graph does not have.
const LAND_NAMES = [['QRY', 'Exports and reports'], ['OPS', 'Platform and deploys'], ['IDN', 'Accounts and sign-in'], ['LNT', 'Mobile app'], ['TLY', 'Billing'], ['SRH', 'Search'], ['HLP', 'Help center']];

function buildLand() {
  const canvas = $('#land-sky');
  LAND.st = { canvas, ctx: canvas.getContext('2d', { alpha: false }), w: 0, h: 0, dpr: 1, k: 1, areas: [], placed: [], keep: [] };
  const ro = new ResizeObserver(() => sizeLand());
  ro.observe($('#view-home'));
  ro.observe($('.land-foot'));
  // once the type is in, the words' boxes are measured again and the names placed clear of them, whether
  // or not the first sizing ran before the fonts arrived
  if (document.fonts) document.fonts.ready.then(() => { landKeepOut(LAND.st); landTags(LAND.st); sizeLand(); });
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

// What the labels on the sky keep clear of: the brand, the nav, the headline, its line, the proof line and the
// buttons (the GitHub one among them).
function landKeepOut(st) {
  const view = $('#view-home').getBoundingClientRect(), z = zoomOf($('#view-home'));
  st.keep = ['.land-top .brand', '.land-top .site-nav', '.land-title', '#land-key', '#land-proof', '.land-actions'].map((sel) => {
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

// The landing's second fenced kind: secrets, such as .env files, in sky blue. It is part of the picture
// only: the real map on Ask has no such region, so nothing there claims one.
const LAND_SECRET = 'rgb(104,196,255)';
const LAND_FENCES = ['Leadership  behind the fence', 'Secrets  .env files'];

function landGen(st, [L, T, R, B]) {
  const w = st.w, h = st.h, AW = R - L, AH = B - T, S = Math.min(AW, AH), tall = AH > AW * 1.05, phone = w < 600;
  const rnd = seeded(2027);
  const k = (st.k = Math.max(0.85, Math.min(1.15, Math.sqrt(w * h) / 1150)));
  const gauss = (cap = 2.6) => { let u = 0; while (u < 1e-6) u = rnd(); const v = rnd(), r = Math.min(cap, Math.sqrt(-2 * Math.log(u))); return [r * Math.cos(2 * Math.PI * v), r * Math.sin(2 * Math.PI * v)]; };
  const X = [], Y = [], M = [], grp = [];
  const add = (x, y, m, gi) => { X.push(x); Y.push(y); M.push(m); grp.push(gi); return X.length - 1; };
  const clampX = (x) => Math.max(3, Math.min(w - 3, x)), clampY = (y) => Math.max(3, Math.min(h - 3, y));
  const onSky = (x, y) => x > 2 && x < w - 2 && y > 2 && y < h - 2;
  const textBoxes = st.keep.slice(2);   // the headline, its line, the proof line, the buttons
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

  // The two fenced kinds first, set apart: Leadership on the right, in red, and the secrets on the left,
  // in sky blue. Each is a loose cloud of dim stars with no links, the box of its glow, and the first place
  // for its name clear of the words. Nothing else enters those zones: no star of a constellation, and no
  // link crosses them.
  const Z = [], fences = [];
  const inZone = (x, y, p = 0) => Z.some((z) => rectGap(x, y, z) <= p);
  const crosses = (a, b) => Z.some((z) => segHits(X[a], Y[a], X[b], Y[b], z));
  const fence = (fx, fy, spread, count, label, col) => {
    const fX = [], fY = [], fM = [];
    for (let q = 0; q < count; q++) { const [gx, gy] = gauss(); fX.push(clampX(fx + gx * spread * 1.15)); fY.push(clampY(fy + gy * spread * 0.9)); fM.push(Math.pow(rnd(), 3)); }
    const gcx = fX.reduce((p, q) => p + q, 0) / count, gcy = fY.reduce((p, q) => p + q, 0) / count;
    const gR = Math.max(10, fX.map((x, q) => Math.hypot(x - gcx, fY[q] - gcy)).sort((p, q) => p - q)[Math.floor(count / 2)]);
    const ys = [...fY].sort((p, q) => p - q), gTop = ys[Math.floor(count * 0.04)] - gR * 0.35, gBot = ys[Math.floor(count * 0.96)] + gR * 0.35;
    const fs = Math.round(Math.max(9.5, 10.5 * k)), fw = label.length * fs * 0.64 + 6;   // a little wider than it measures
    const estBox = ([x, y, al]) => { const tx = al === 'center' ? x - fw / 2 : al === 'right' ? x - fw : x; return { x: tx - 3, y: y - fs, w: fw + 6, h: fs + 4 }; };
    const fHalf = (gBot - gTop) * 0.6, fMid = (gTop + gBot) / 2 + 4, right = fx > w / 2, edge = right ? w - 8 : 8;
    const cands = [[gcx, gTop - 8, 'center'], [gcx, gBot + 16, 'center'], [edge, gTop - 8, right ? 'right' : 'left'], [edge, gBot + 16, right ? 'right' : 'left'],
      [gcx + fHalf, fMid, 'left'], [gcx - fHalf, fMid, 'right']];
    const clear = (b) => b.x >= 2 && b.y >= 2 && b.x + b.w <= w - 2 && b.y + b.h <= h - 2 && st.keep.every((o) => b.x + b.w <= o.x || o.x + o.w <= b.x || b.y + b.h <= o.y || o.y + o.h <= b.y) &&
      Z.every((o) => b.x + b.w <= o.x || o.x + o.w <= b.x || b.y + b.h <= o.y || o.y + o.h <= b.y);
    const at = cands.find((c) => clear(estBox(c))) || cands[0];
    const zone = [grow(estBox(at), 7 * k), { x: gcx - gR * 2.3, y: gTop - gR * 0.3, w: gR * 4.6, h: gBot - gTop + gR * 0.6 }];
    Z.push(...zone);
    fences.push({ fX, fY, fM, gcx, gcy, gR, at, label, col, glow: zone[1], R: gR * 3.2 });
  };
  const ls = Math.max(15, Math.min(44, S * 0.048)), nl = Math.round(Math.max(90, Math.min(380, (AW * AH) / 5400)));
  let lx = tall ? L + AW * 0.8 : L + AW * 0.9, ly = tall ? T + AH * 0.58 : T + AH * 0.42;
  lx = Math.min(lx, w - ls * 3.4);
  fence(lx, ly, ls, nl, LAND_FENCES[0], SKY.c.priv);
  const ss = ls * 0.8;
  let sx = tall ? L + AW * 0.2 : L + AW * 0.075, sy = tall ? T + AH * 0.3 : T + AH * 0.37;
  sx = Math.max(sx, ss * 3.4);
  fence(sx, sy, ss, Math.round(nl * 0.55), LAND_FENCES[1], LAND_SECRET);

  // The open sky the constellations share: a grid of points over the screen below the nav, minus the
  // words (and the cores of their dark ovals), the nav, and the two fences.
  const gs = Math.max(7, Math.sqrt((AW * AH) / 7200));
  const PX = [], PY = [];
  for (let y = T + gs / 2; y < B; y += gs) for (let x = L + gs / 2; x < R; x += gs) {
    if (inText(x, y, 16 * k) || inNav(x, y) || scrimDepth(st, x, y) < 0.72 || inZone(x, y, 24 * k)) continue;
    PX.push(x); PY.push(y);
  }
  const NP = PX.length;

  // Their sizes: a few big, more of middle size, some small. One more, big, sits at the top, half above
  // the screen's edge, between the brand and the nav: its rays come down into the sky from outside it.
  const n = landCount(w, h) + 1, nBig = n >= 11 ? 3 : 2, nSmall = Math.round(n * 0.3);
  const f = [];
  for (let i = 0; i < n; i++) f.push(i < nBig ? 0.92 + 0.08 * rnd() : i < n - nSmall ? 0.64 + 0.14 * rnd() : 0.44 + 0.1 * rnd());
  f.sort((p, q) => q - p);
  const PHI = 0.86, Ru = Math.sqrt((PHI * NP * gs * gs) / (Math.PI * (f.reduce((s, v) => s + v * v, 0) + 0.45)));
  const topR = Ru * (phone ? 0.86 : 0.98);
  const navL = navBoxes[0] ? navBoxes[0].x + navBoxes[0].w : L, navR = navBoxes[1] ? navBoxes[1].x : R;
  const topC = [Math.max(navL + topR * 0.7, Math.min(navR - topR * 0.7, (navL + navR) / 2 - AW * 0.03)), -topR * 0.08];

  // Where they go, laid out like a picture rather than scattered: each first at the place that keeps the
  // most open sky round it, then eased (Lloyd's relaxation, each weighted by its size) until every one sits
  // in the middle of the sky that is nearest to it. The sky is shared out with no big holes, and the shape
  // of each share becomes the shape of its constellation, so they fit together with even gaps between.
  const SX = [topC[0], ...fences.map((q) => q.gcx)], SY = [topC[1], ...fences.map((q) => q.gcy)], SW = [topR, ...fences.map((q) => q.R)];
  const FIXED = SX.length;
  for (let i = 0; i < n; i++) {
    const r = Ru * f[i];
    let best = 0, bs = -Infinity;
    for (let c = 0; c < 260; c++) {
      const p = Math.floor(rnd() * NP), x = PX[p], y = PY[p];
      let s = Math.min(x - L, R - x, y - T, B - y) * 0.6;
      for (let j = 0; j < SX.length; j++) s = Math.min(s, Math.hypot(x - SX[j], y - SY[j]) - r - SW[j]);
      if (s > bs) { bs = s; best = p; }
    }
    SX.push(PX[best]); SY.push(PY[best]); SW.push(r);
  }
  const NS = SX.length, owner = new Int16Array(NP);
  const assign = () => {
    for (let p = 0; p < NP; p++) {
      let bj = 0, bd = Infinity;
      for (let j = 0; j < NS; j++) { const d = Math.hypot(PX[p] - SX[j], PY[p] - SY[j]) / SW[j]; if (d < bd) { bd = d; bj = j; } }
      owner[p] = bj;
    }
  };
  for (let it = 0; it < 9; it++) {
    assign();
    const sx2 = new Float64Array(NS), sy2 = new Float64Array(NS), c2 = new Float64Array(NS);
    for (let p = 0; p < NP; p++) { const j = owner[p]; sx2[j] += PX[p]; sy2[j] += PY[p]; c2[j]++; }
    for (let j = FIXED; j < NS; j++) if (c2[j]) { SX[j] = sx2[j] / c2[j]; SY[j] = sy2[j] / c2[j]; }
  }
  assign();
  // each share's spread and lean (its second moments), for the shape of its constellation
  const mom = Array.from({ length: NS }, () => [0, 0, 0, 0]);
  for (let p = 0; p < NP; p++) { const m = mom[owner[p]], dx = PX[p] - SX[owner[p]], dy = PY[p] - SY[owner[p]]; m[0] += dx * dx; m[1] += dy * dy; m[2] += dx * dy; m[3]++; }

  // The constellations: a core round a bright hub and one to three smaller clumps round their own hubs,
  // filling about four fifths of each share so open sky stays between them.
  const rho = ((phone ? 1.1 : 1) * 1.2) / (92 * k * k);   // stars per square pixel in a constellation
  const groups = [], hubs = [];
  const shape = (cx, cy, A1, A2, th, parts, cnt, gi, keep) => {
    const cs = Math.cos(th), sn = Math.sin(th), at = (u, v) => [cx + u * cs - v * sn, cy + u * sn + v * cs];
    const core = parts === 1 ? 1 : parts === 2 ? 0.66 : 0.54, clumps = [{ x: cx, y: cy, a: A1 * 0.4, b: A2 * 0.4, wt: core }];
    let ang = rnd() * Math.PI * 2;
    for (let j = 1; j < parts; j++) {
      ang += ((Math.PI * 2) / (parts - 1)) * (0.7 + rnd() * 0.4);
      const fr = 0.5 + 0.16 * rnd(), [x, y] = at(Math.cos(ang) * A1 * fr, Math.sin(ang) * A2 * fr), s = Math.sqrt(A1 * A2) * (0.2 + 0.07 * rnd());
      clumps.push({ x, y, a: s, b: s * (0.75 + 0.25 * rnd()), wt: (1 - core) / (parts - 1) });
    }
    const ids = [], hubIds = [];
    for (const c of clumps) {
      if (!keep(c.x, c.y, true)) continue;
      const hub = add(c.x, c.y, 1, gi);
      hubs.push(hub); hubIds.push(hub); ids.push(hub);
      const rot = rnd() * Math.PI, cr = Math.cos(rot), sr = Math.sin(rot), useTh = c.wt === core;
      for (let q = Math.round(cnt * c.wt); q > 0; q--) {
        // a mix of a soft disc and a Gaussian: a denser core without a hard bright knot
        let gx, gy;
        if (rnd() < 0.45) { const rr = 1.75 * Math.sqrt(rnd()), aa = rnd() * Math.PI * 2; gx = rr * Math.cos(aa); gy = rr * Math.sin(aa); } else [gx, gy] = gauss(2.3);
        const u = gx * c.a, v = gy * c.b;
        const x = useTh ? c.x + u * cs - v * sn : c.x + u * cr - v * sr, y = useTh ? c.y + u * sn + v * cs : c.y + u * sr + v * cr;
        if (keep(x, y, false)) ids.push(add(x, y, Math.pow(rnd(), 2.8), gi));
      }
    }
    return { ids, hubIds };
  };
  const free = (x, y) => !inNav(x, y) && !inZone(x, y, 5 * k) && !inText(x, y, 2);
  for (let j = FIXED; j < NS; j++) {
    const gi = groups.length + 2, [mxx, myy, mxy, c] = mom[j], fi = f[j - FIXED];
    if (c < 6) continue;
    const a = mxx / c, b = myy / c, x2 = mxy / c, tr = a + b, dd = Math.sqrt(Math.max(0, (tr * tr) / 4 - (a * b - x2 * x2)));
    const l1 = tr / 2 + dd, l2 = Math.max(tr / 2 - dd, l1 * 0.2), th = 0.5 * Math.atan2(2 * x2, a - b);
    const A1 = 2 * Math.sqrt(l1) * 0.86, A2 = 2 * Math.sqrt(l2) * 0.86, area = c * gs * gs;
    const parts = fi > 0.8 ? 3 + Math.floor(rnd() * 2) : fi > 0.55 ? 2 + Math.floor(rnd() * 2) : 1 + Math.floor(rnd() * 2);
    const out = shape(SX[j], SY[j], A1, A2, th, parts, Math.round(area * 0.62 * rho), gi, (x, y, hub) => onSky(x, y) && free(x, y) && (!hub || !inZone(x, y, 4)));
    if (out.ids.length) groups.push({ gi, ids: out.ids, hubs: out.hubIds, hub: out.hubIds[0], cx: SX[j], cy: SY[j], ext: Math.max(A1, A2), f: fi });
  }
  {   // the one at the top: half of it above the screen; only the stars a little way past the edge are kept
    const gi = 1, out = shape(topC[0], topC[1], topR * 1.18, topR * 0.92, (rnd() - 0.5) * 0.3, 3, Math.round(Math.PI * topR * topR * 0.62 * rho * 0.6), gi,
      (x, y) => y > -topR * 0.3 && x > -10 && x < w + 10 && free(x, y));
    if (out.ids.length) groups.unshift({ gi, ids: out.ids, hubs: out.hubIds, hub: out.hubIds[0], cx: topC[0], cy: topC[1], ext: topR, f: 0.95 });
  }
  const nCluster = X.length;

  // The links, drawn the way the store's own links look: most stars tied straight to a hub, so each
  // constellation fans out in long rays from its bright stars, crossing as they go; the rest tied to a near
  // neighbour already in. Every star is tied once, so the links form a tree the light can travel.
  const ea = [], eb = [];
  const link = (a, b) => { ea.push(a); eb.push(b); };
  const grid = starGrid(X, Y, 18 * k), on = new Uint8Array(nCluster);
  for (let i = 0; i < nCluster; i++) grid.put(i);
  for (const gr of groups) {
    const H = gr.hubs, wt = H.map((_, q) => (q === 0 ? 1 : 0.5));
    for (const hb of H) on[hb] = 1;
    for (let q = 1; q < H.length; q++) if (!crosses(H[q], H[0])) link(H[0], H[q]);
    const near = (i) => Math.min(...H.map((hb) => Math.hypot(X[i] - X[hb], Y[i] - Y[hb])));
    const rest = gr.ids.filter((i) => !on[i]).map((i) => [near(i), i]).sort((p, q) => p[0] - q[0]);
    for (const [, i] of rest) {
      let to = -1;
      if (rnd() < 0.52) {
        let bs = -1;
        H.forEach((hb, q) => { const d = Math.hypot(X[i] - X[hb], Y[i] - Y[hb]), s = (wt[q] / Math.pow(d + 8, 2)) * (0.35 + rnd()); if (d < Math.min(gr.ext * 0.75, 118 * k) && s > bs && !crosses(hb, i)) { bs = s; to = hb; } });
      } else {
        const hit = grid.near(X[i], Y[i], 3, gr.ext, (j) => on[j] && grp[j] === gr.gi && !crosses(j, i));
        if (hit.length) to = hit[Math.floor(rnd() * hit.length)][1];
      }
      if (to < 0) { const hb = H.find((x) => !crosses(x, i)); if (hb !== undefined) to = hb; }
      if (to >= 0) { link(to, i); on[i] = 1; }
    }
  }

  // Between the constellations: the shortest ties that join them all, and a few more for a loop or two,
  // never past a fence. Each is one long straight ray from a hub to a star of its neighbour, and where the
  // gap is wide a ringed star of its own sits in it, with rays out to both sides.
  const segNear = (ax, ay, bx, by, px, py) => {
    const dx = bx - ax, dy = by - ay, t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
    return Math.hypot(ax + t * dx - px, ay + t * dy - py);
  };
  const pairs = [];
  for (let a = 0; a < groups.length; a++) for (let b = a + 1; b < groups.length; b++) {
    const A = groups[a], Bg = groups[b], len = Math.hypot(Bg.cx - A.cx, Bg.cy - A.cy);
    if (fences.some((q) => segNear(A.cx, A.cy, Bg.cx, Bg.cy, q.gcx, q.gcy) < q.R * 1.25)) continue;
    if (Z.some((z) => segHits(A.cx, A.cy, Bg.cx, Bg.cy, grow(z, 6 * k)))) continue;
    pairs.push([len, a, b]);
  }
  pairs.sort((p, q) => p[0] - q[0]);
  const cu = groups.map((_, i) => i), cf = (x) => { while (cu[x] !== x) x = cu[x] = cu[cu[x]]; return x; };
  const bridges = [], spare = [];
  for (const p of pairs) { const x = cf(p[1]), y = cf(p[2]); if (x !== y) { cu[x] = y; bridges.push(p); } else spare.push(p); }
  const longest = bridges.length ? bridges[bridges.length - 1][0] : 0;
  bridges.push(...spare.filter((p) => p[0] < longest * 1.2).slice(0, n >= 11 ? 4 : 2));
  const facing = (g, tx, ty, fr) => {        // a star of a constellation that faces a point, part way out
    const d = Math.hypot(tx - g.cx, ty - g.cy) || 1, px = g.cx + ((tx - g.cx) / d) * g.ext * fr, py = g.cy + ((ty - g.cy) / d) * g.ext * fr;
    const hit = grid.near(px, py, 6, S, (j) => grp[j] === g.gi && on[j]);
    return hit.length ? hit[Math.floor(rnd() * hit.length)][1] : g.hub;
  };
  for (const [len, ga, gb] of bridges) {
    const A = groups[ga], Bg = groups[gb];
    const from = rnd() < 0.5 ? A : Bg, to = from === A ? Bg : A;
    const s = facing(to, from.cx, from.cy, 0.55 + 0.2 * rnd()), hb = from.hubs[Math.floor(rnd() * Math.min(2, from.hubs.length))];
    if (!crosses(hb, s)) link(hb, s);
    if (len < 150 * k) continue;
    // a ringed star in the gap, tied to a few stars on each side
    const a0 = facing(A, Bg.cx, Bg.cy, 0.9), b0 = facing(Bg, A.cx, A.cy, 0.9), t = 0.4 + 0.2 * rnd(), off = (rnd() - 0.5) * 0.3 * len;
    const nx = -(Y[b0] - Y[a0]) / len, ny = (X[b0] - X[a0]) / len;
    const x = X[a0] + (X[b0] - X[a0]) * t + nx * off, y = Y[a0] + (Y[b0] - Y[a0]) * t + ny * off;
    if (!onSky(x, y) || inText(x, y, 20) || inNav(x, y) || inZone(x, y, 16 * k) || grid.near(x, y, 1, 24 * k).length) continue;
    const c = add(x, y, 1, -1);
    grid.put(c); hubs.push(c);
    for (const g of [A, Bg]) for (let q = 1 + Math.floor(rnd() * 3); q > 0; q--) { const j = facing(g, x, y, 0.5 + 0.5 * rnd()); if (!crosses(c, j)) link(c, j); }
  }

  // The fenced stars last: dimmer, no links, behind their glows
  const fenced = fences.map((q, fi) => q.fX.map((x, m) => add(x, q.fY[m], q.fM[m], fi === 0 ? 0 : -4)));

  // when each link lights: its distance along the links from the start, spread over the draw so the front
  // moves quickly at first and eases out at the end
  const N = X.length, deg = new Uint16Array(N), adj = Array.from({ length: N }, () => []);
  for (let e = 0; e < ea.length; e++) {
    const a = ea[e], b = eb[e], l = Math.hypot(X[a] - X[b], Y[a] - Y[b]);
    adj[a].push(b, l); adj[b].push(a, l); deg[a]++; deg[b]++;
  }
  // the light starts at the constellation nearest the middle of the sky that is not under the words
  const mid = [L + AW * 0.5, T + AH * 0.45], toMid = (g) => Math.hypot(g.cx - mid[0], g.cy - mid[1]) * (inText(g.cx, g.cy, 60) ? 3 : 1) * (g.f < 0.55 ? 1.5 : 1) * (g.gi === 1 ? 4 : 1);
  const root = [...groups].sort((a, b) => toMid(a) - toMid(b))[0].hub;
  const far = new Float64Array(N).fill(Infinity);
  const reach = (src, d0) => {             // Dijkstra on a small binary heap
    far[src] = d0;
    const Hp = [[d0, src]];
    const pop = () => { const top = Hp[0], last = Hp.pop(); if (Hp.length) { Hp[0] = last; let i = 0; for (;;) { const l = 2 * i + 1, r = l + 1; let m = i; if (l < Hp.length && Hp[l][0] < Hp[m][0]) m = l; if (r < Hp.length && Hp[r][0] < Hp[m][0]) m = r; if (m === i) break; [Hp[i], Hp[m]] = [Hp[m], Hp[i]]; i = m; } } return top; };
    const push = (x) => { Hp.push(x); let i = Hp.length - 1; while (i > 0) { const p = (i - 1) >> 1; if (Hp[p][0] <= Hp[i][0]) break; [Hp[i], Hp[p]] = [Hp[p], Hp[i]]; i = p; } };
    while (Hp.length) {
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
  // a link starts when the light reaches its nearer star; how far out that is, as a share of all the links,
  // gives the moment on the deployed landing's pace
  const out = Float64Array.from(ea, (a, e) => Math.min(far[a], far[eb[e]])).sort();
  const share = (d) => {
    let lo = 0, hi = out.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (out[m] < d) lo = m + 1; else hi = m; }
    return out.length > 1 ? lo / (out.length - 1) : 0;
  };
  // One pace from the first link to the last: on that pace the first constellation, drawn
  // alone, crawled at about half the rate of the sets after it (a wait after its hub's burst, then its
  // leaves trickling in). Its share of the links now goes at the rate the rest of the sky keeps, in seconds
  // per share of the links, and everything after it keeps its own rhythm, just as much earlier (lead).
  const rootG = grp[root];
  let f1 = 0;
  for (let e = 0; e < ea.length; e++) { const a = ea[e], b = eb[e], near = far[a] <= far[b] ? a : b; if (grp[near] === rootG) f1 = Math.max(f1, share(far[near])); }
  const p0 = landPace(0), p1 = landPace(f1), later = f1 < 1 ? (landPace(1) - p1) / (1 - f1) : 0;
  const lead = f1 > 0 && later > 0 ? Math.max(0, p1 - p0 - f1 * later) : 0;
  const when = (d) => { const f = share(d); return lead && f < f1 ? p0 + f * later : landPace(f) - lead; };
  const E = ea.map((a, e) => { const b = eb[e], near = far[a] <= far[b]; return [when(Math.min(far[a], far[b])), near ? a : b, near ? b : a]; }).sort((p, q) => p[0] - q[0]);
  const ne = E.length, Et = new Float32Array(ne), Ea = new Int32Array(ne), Eb = new Int32Array(ne);
  E.forEach(([t, a, b], q) => { Et[q] = t; Ea[q] = a; Eb[q] = b; });

  // each star's size and brightness from its links and its own magnitude, as the store's stars are drawn
  const r = new Float32Array(N), a = new Float32Array(N);
  for (let i = 0; i < N; i++) {
    const lg = Math.log2(1 + deg[i]);
    r[i] = (0.34 + 0.2 * Math.min(lg, 5.2) + 0.3 * M[i]) * k;
    a[i] = Math.min(1, 0.1 + 0.09 * lg + 0.22 * M[i]);
    if (grp[i] === 0 || grp[i] === -4) { r[i] = (0.46 + 0.42 * M[i]) * k; a[i] = Math.min(1, 0.45 + 0.55 * M[i]); }
  }
  const isHub = new Uint8Array(N);
  for (const i of hubs) isHub[i] = 1;

  // the names, biggest constellation first, one per real project (landTags places as many as fit), each
  // fading in as the light reaches its hub; the places to try, round the constellation's edge
  const named = [...groups].sort((p, q) => q.ids.length - p.ids.length).slice(0, LAND_NAMES.length);
  const tagSpec = named.map((g, q) => {
    const xs = g.ids.map((i) => X[i]).sort((p, s) => p - s), ys = g.ids.map((i) => Y[i]).sort((p, s) => p - s);
    const pc = (v, fr) => v[Math.floor(fr * (v.length - 1))];
    const cx = Math.max(40, Math.min(w - 40, g.cx)), my = Math.max(pc(ys, 0.3), g.cy), top = pc(ys, 0.05) - 10 * k, below = pc(ys, 0.95) + 20 * k, lx2 = pc(xs, 0.05) - 12 * k, rx = pc(xs, 0.95) + 12 * k;
    const top2 = pc(ys, 0.2), bot2 = pc(ys, 0.8) + 10 * k, nm = LAND_NAMES[q];
    return {
      gi: g.gi,
      text: `${nm[0]}  ${nm[1]}`,
      t: Math.min(LAND.END - lead - 0.55, when(far[g.hub]) + 0.25),
      cands: [[cx, top, 'center'], [cx, below, 'center'], [rx, my, 'left'], [lx2, my, 'right'], [rx, top, 'left'], [lx2, top, 'right'], [rx, below, 'left'], [lx2, below, 'right'],
        [rx, top2, 'left'], [lx2, top2, 'right'], [rx, bot2, 'left'], [lx2, bot2, 'right'], [cx, top - 14 * k, 'center'], [cx, below + 14 * k, 'center']],
    };
  });

  const F = fences.map((q, fi) => ({ ids: fenced[fi], at: q.at, label: q.label, col: q.col, glow: q.glow, gcx: q.gcx, gcy: q.gcy, gR: q.gR, zone: Z[fi * 2] }));
  LAND_FENCE.gen = landFenceProbes({ N, deg, grp, far, X, Y, k, Z, when, segHits, fences: F, lead });
  return { X: Float32Array.from(X), Y: Float32Array.from(Y), N, r, a, grp: Int8Array.from(grp), isHub, root, ldr: fenced[0], fences: F, E: { t: Et, a: Ea, b: Eb, n: ne }, heads: new Float32Array(ne * 2), tagSpec, fenceAt: F[0].at, glow: F[0].glow, n };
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
  // the fences' names keep a little more room round them, and no name sits on their glows
  st.fences = G.fences.map((F) => Object.assign(tagBox(st, F.label, F.at), { label: F.label, col: F.col }));
  st.fence = st.fences[0];
  const fp = 12 * st.k;
  st.fences.forEach((f, fi) => placed.push({ x: f.x - fp, y: f.y - fp, w: f.w + 2 * fp, h: f.h + 2 * fp }, G.fences[fi].glow));
  // the stars in cells, so each place looks only at the stars round it (out to REACH)
  const CELL = 32, REACH = 64 * st.k, cells = new Map();
  for (let i = 0; i < G.N; i++) {
    if (G.grp[i] === 0 || G.grp[i] === -4) continue;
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
      if (other < (st.w < 600 ? Math.max(12 * st.k, own * 1.2) : Math.max(26 * st.k, own * 1.6))) s += 200;
      if (own > 30 * st.k) s += (own - 30 * st.k) * 3;
      const dS = Math.min(scrimDepth(st, b.x, b.y + b.h / 2), scrimDepth(st, b.x + b.w, b.y + b.h / 2));
      if (dS < 0.85) s += 300 + 400 * (0.85 - dS);
      if (s < bs) { bs = s; best = b; }
    });
    if (best && bs < 200) { placed.push(best); tags.push({ text: sp.text, t: sp.t, b: best }); }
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
  landField(g, st.w, st.h, n, rnd, seeded(7));
  // each fence's glow, in its own colour
  st.glowParts = G.fences.map((F) => densityGlow(st, F.ids.map((i) => G.X[i]), F.ids.map((i) => G.Y[i]), 4, false, F.col).part);
  const all = Array.from({ length: G.N }, (_, i) => i), fenced = (i) => G.grp[i] === 0 || G.grp[i] === -4;
  landStarsBy(g, G, all, (i) => G.a[i] * (fenced(i) ? 0.3 : 0.8), (i) => G.r[i], C.star);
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
  if (reduced()) return landEnd();
  if (!LAND.t0) return 0;
  return Math.min(landEnd(), (performance.now() - LAND.t0) / 1000);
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
  landFenceGlow(st, g, t);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  landFenceReach(st, g, t);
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
  landFenceName(st, g, t);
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
  if (reduced()) { LAND.t0 = 1; paintLand(landEnd()); landed(); return; }
  LAND.t0 = performance.now();
  paintLand(0);
  const tick = () => {
    const t = landTime();
    paintLand(t);
    if (t < landEnd() && route.view === 'home') LAND.raf = requestAnimationFrame(tick);
    else landed();
  };
  LAND.raf = requestAnimationFrame(tick);
}

/* ==================================================================================================
   8. ASK (#ask): the chat. A question that matches one of the suggestions plays that suggestion's recorded
   run (data/suggestions.json): Claude's answer with the scoped link's brief, the brief's lines and size.
   Anything else gets a live brief from the live service (Live briefs, below), computed by Edgewise on Relate with no
   model; a build without the live service hands over the command that asks it instead.
   ================================================================================================== */

const CHAT = { pending: null };
// Ask's question history (histRead and the rest, after the recorded runs): declared here, before the first route.
const HIST = { KEY: 'edgewise-ask-history', MAX: 20, list: [] };
// Live briefs (the live service, LIVE_API): the question asked last, the brief Compare and the skies show, the
// briefs already in this page (by question) and the ledger checks already done (by run). See "Live briefs".
// TIMEOUT: the first ask's wait; RETRY: the second ask's whole budget (a sleeping service may be starting up).
// rec: the recorded briefs (data/recorded-briefs.json), fetched only once a live brief has failed.
const BRF = { cur: null, view: null, built: null, held: new Map(), checks: new Map(), t0: 0, raf: 0, TIMEOUT: 4000, RETRY: 12000, rec: null };
// The hosted service's state, as this page last learned it (svcAsk, svcLearn, svcShow in "Live briefs"): unknown
// until the health check or a brief answers, then up, starting or down; off in a build without LIVE_API.
// asked: the one health check of this page load is sent. t: when the question that last taught the state was
// asked (svcLearn). says: the dot's accessible name in each state.
const SVC = { state: 'unknown', asked: false, t: -1, says: {
  off: 'No hosted service in this build',
  unknown: 'Checking the hosted service',
  up: 'The hosted service is answering',
  starting: 'The hosted service is starting up',
  down: 'The hosted service is not answering just now',
} };

// A suggestion's answer: Claude's recorded answer with the brief (the run's scoped side), the items its
// route lands on, the brief's own lines, its size, and how Relate answered it.
function answerHtml(s) {
  const R = SUGGEST.runs[s.run], b = s.map.scoped.brief, items = s.map.items;
  const li = (id) => {
    const it = items[id] || { key: keyOf(id), title: titleOf(id), label: '' }, doc = it.label === 'Doc';
    return `<li${doc ? ' class="li-doc"' : ''}><code>${esc(doc ? it.key.split('/').pop() : it.key)}</code><span>${esc(it.title)}</span></li>`;
  };
  // the brief's lines as the cites: no preamble, no "(Label: title)" asides
  const lines = b.text.split('\n').slice(1).filter((l) => !/^No item named/.test(l)).map((l) => l.replace(/\s*\([A-Z][a-z]+: [^)]*\)/g, ''));
  const asked = R.question_recorded && R.question_recorded !== R.question
    ? `<p class="msg-src">${esc(R.label)} on <code>${esc(R.model)}</code>, recorded as “${esc(R.question_recorded)}”, which gets the same brief.</p>` : '';
  return `${askWho('Claude', ', recorded run with the edgewise-scoped brief')}
    <div class="msg-body">
      <p>${cmpAnswer(R.sides.scoped.answer, 'scoped')}</p>${s.map.scoped.answers.length ? `
      <ul>${s.map.scoped.answers.map(li).join('')}</ul>` : ''}
    </div>
    <div class="cites"><span class="cite-label">From</span>${lines.map((c) => `<span class="cite">${esc(c)}</span>`).join('')}</div>
    <p class="msg-foot"><span>Brief: <b>${b.items} item${b.items === 1 ? '' : 's'}</b></span><span><b class="zero">${b.priv} private</b></span><span><b>~${b.tokens} tokens</b></span><span>from the shared region</span></p>${asked}${relateRanHtml()}`;
}


// again: reopened from the history, so it keeps its place there
function sendQuestion(text, again) {
  askWithoutEnd();
  writeSettle();
  if (!again) histAdd(text);
  askSend(text);
}

// The answer arrives as the route draws on the sky.
function chatTick(t) {
  if (askRunTick(t)) return;
  if (CHAT.kind === 'run' || WRITE.writing) writeAnswer(t);
}

function newChat() {
  histOpen(false);
  askWithoutEnd();
  WRITE.writing = null;
  askNew();
}
function askHasChat() { return !!$('#chat-log > li:not(#chat-empty)'); }

function buildChat() {
  $('#sky-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('#sky-input');
    sendQuestion(input.value.trim() || askPlaceholder());   // the placeholder in full, never its fitted form
    input.value = '';
  });
  $('#chat-new').addEventListener('click', newChat);
  $('#how-toggle').addEventListener('click', () => { location.hash = route.compare ? '#ask' : '#ask/compare'; });
  askBuild();
  askRunBuild();
  histBoot();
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
  $('#stage-title').textContent = how ? 'With and without Edgewise' : 'The agents’ shared region';
  if (how && entering && BRF.view && !(LIVE.cur && LIVE.cur.key === BRF.view.key && (LIVE.cur.phase === 'run' || LIVE.cur.phase === 'done'))) {
    briefPanes(); skyRepaint();   // a live brief: both sides of it, side by side
  } else if (how && entering && BRF.view) {
    liveCompare(LIVE.cur.asked);   // the model runner took the question: its live run
  } else if (how && entering) {
    // nothing asked yet: Compare plays the run it holds (the first suggestion's, or the last one asked),
    // and the map goes back to its stars when Compare is left
    const cur = LIVE.cur && LIVE.cur.phase !== 'failed' && LIVE.cur.phase !== 'stopped' ? LIVE.cur.asked : null;
    if (liveCompare(cur || (SKY.state === 'run' && !SKY.cmpOnly ? SKY.question : CMP.data.question))) skyRepaint();
    else if (SKY.state !== 'run') { SKY.cmpOnly = true; askSky(CMP.data.question); } else askSky(SKY.question);
  } else if (!how && SKY.cmpOnly) { SKY.cmpOnly = false; restSky(); }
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

// The demo's data, for Try it yourself: the Relate file the demo runs on, one asset of the repository's
// demo-data-v2-r16 release on GitHub (built by Relate 1.6.0), and never copied into this site. Its size
// and SHA-256 are the release's own; items and links are world v2's. ok stays false here: build.sh sets it
// only when a HEAD request to url, following its redirects, answers 200 with this size, so the page never
// offers a download that fails.
const DEMO_FILE = {
  url: 'https://github.com/1manideep/edgewise/releases/download/demo-data-v2-r16/demo-v2.rl',
  name: 'demo-v2.rl',
  bytes: 11309056,
  sha256: '888914462433e8835fed017939c67ec85aadaa0170a7b4d7b2de131f450cc64f',
  items: 3949,
  links: 14618,
  ok: /* __DEMO_FILE_OK__ */ false,
};
const REPO = 'https://github.com/1manideep/edgewise';
// The README's four setup lines ("Or run it on your machine" and "1. Start the demo"), word for word, shown by
// Try it yourself, by Run Edgewise and by For judges
const SETUP_LINES = [
  `git clone ${REPO} && cd edgewise`,
  'uv venv --python 3.13 && source .venv/bin/activate',
  'uv pip install -e .',
  'edgewise demo --download',
];

// Connect's one-card stage (connectStage, in the Connect part): declared here, before the first route.
const CN = { at: -1, anims: [], out: null, until: 0, t: null, g: { last: 0, dir: 0, acc: 0, used: '', recent: [], t: 0 }, ro: null, bound: false, client: 'http',
  slack: 16, ease: 'cubic-bezier(.32, .72, 0, 1)' };   // slack: see cnRoom; ease: the page's --ease

function copyField(text, label) {
  return `<div class="copy"><code title="${esc(text)}">${esc(label || text)}</code><button class="copy-btn" type="button" data-copy="${esc(text)}">Copy</button></div>`;
}

function renderSettings(stay) {
  readSky();
  const keep = stay && cnLive() && cnCards()[CN.at] ? cnCards()[CN.at].id : '';   // a re-render keeps the card in view   // the night sky behind Connect
  const ready = world.ready;
  const size = (scope) => (ready && world.regions[scope] ? fmt(world.regions[scope].set.size) : '…');
  const counts = {};
  if (ready) for (const n of world.nodes) { const k = n.p || 'people'; counts[k] = (counts[k] || 0) + 1; }
  const projects = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const most = Math.max(1, ...projects.map((p) => p[1]));
  const tools = (list) => `<span class="tools">${list.map((t) => `<span class="${t === 'brief' ? 'b' : ''}">${t}</span>`).join('')}</span>`;
  const people = AGENTS.filter((a) => a.reports !== undefined);
  const pick = CN.client;
  const clients = connectClients();
  const hosted = hostedLines().join('\n');
  const panel = (c) => `<div class="client-panel" data-client="${c.id}"${c.id === pick ? '' : ' hidden'}>
    <p class="client-what">${c.what}</p>
    ${c.hosted && hosted ? `<p class="client-what">${c.hosted}</p>${codeCopy(hosted)}` : ''}
    ${c.then ? `<p class="client-what">${c.then}</p>` : ''}
    ${c.code ? codeCopy(c.code, c.shown) : ''}
    ${c.steps ? `<ol class="steps-list">${c.steps.map((s) => `<li><span>${s}</span></li>`).join('')}</ol>` : ''}
    <p class="set-after">${c.after}</p>
  </div>`;
  const sug = askRuns()[0], asked = sug.q.replace(/^([A-Z])(?=[a-z])/, (c) => c.toLowerCase()).replace(/"/g, '\\"');
  const named = (id) => { const it = sug.map.items[id] || { key: keyOf(id), label: '' }; return it.label === 'Doc' ? `the <b>${esc(it.title)}</b>` : `<b>${esc(it.key)}</b>`; };
  const and = (xs) => (xs.length < 3 ? xs.join(' and ') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);
  const kind = (id) => { const l = (sug.map.items[id] || {}).label || 'item'; return `a ${l === 'Doc' ? 'doc' : l.toLowerCase()}`; };
  const leaks = sug.map.open.brief.private_ids;
  const ask = ['scoped', 'open'].map((k) => `claude -p "Using edgewise-${k}, ${asked}" --allowedTools "mcp__edgewise-${k}"`).join('\n');
  const run = SETUP_LINES.join('\n');
  $('#settings').innerHTML = `
    <nav class="set-nav" aria-label="On this page">
      <a href="#settings/try" data-jump="set-try">Try it yourself</a>
      <a href="#settings" data-jump="set-run" class="set-nav-gap"><span class="set-nn">1</span>Run Edgewise</a>
      <a href="#settings" data-jump="set-add"><span class="set-nn">2</span>Add it to your agent</a>
      <a href="#settings" data-jump="set-ask"><span class="set-nn">3</span>Ask, and check the fence</a>
      <a href="#settings" data-jump="set-agents" class="set-nav-gap">Agents and grants</a>
      <a href="#settings" data-jump="set-store">Your Relate store</a>
    </nav>
    <div class="set-main">
      <header class="set-head">
        <h1 class="h1">Connect your agents</h1>
        <p class="lede">Edgewise runs on your machine, next to your Relate file, and your agents reach it over MCP. Three steps.</p>
        <p class="set-honest">This page saves nothing. Every command runs on your machine.</p>
      </header>

      ${tryCard()}

      <section class="set-card set-step" id="set-run" aria-labelledby="set-run-h">
        <span class="step-num" aria-hidden="true">1</span>
        <div class="set-card-head">
          <h2 class="h2" id="set-run-h">Run Edgewise</h2>
          <p>You need git and <a href="https://docs.astral.sh/uv/getting-started/installation/">uv</a>, no key and no account. The first run downloads the local embedding model (64&nbsp;MiB, once) and world v2, an invented team graph, prebuilt and compacted (11&nbsp;MB). It refuses the file unless its SHA-256 and its graph digest match the ones the repository records; if either the download or a check fails, it says why in one line and builds the graph on your machine instead.</p>
        </div>
        ${codeCopy(run)}
        <p class="set-after">On a 16-core Debian VM at load 2 to 5, the last three lines reached the demo’s banner in 21.5&nbsp;s to 22.4&nbsp;s, with the file served from the same machine (then the 47&nbsp;MB file Relate 1.5.0 built; the 1.6.0 file is 11&nbsp;MB): add the clone, the time your connection takes for 11&nbsp;MB and, without a Python 3.13, uv’s download of one (<a href="${REPO}/blob/main/bench/results/install-timing-2026-12-10/download/README.md">the runs</a>). On an Apple M2 laptop, later starts took about 5&nbsp;s. Then two MCP links answer on <code>${esc(DEMO.base)}</code>:</p>
        <div class="links">
          <div class="link-card is-scoped">
            <h3>edgewise-scoped <span class="chip chip-scoped">give this to agents</span></h3>
            <p>The agents’ shared region, ${size('v2-crew')} items. Never Leadership.</p>
            ${copyField(DEMO.base + '/mcp/scoped')}
          </div>
          <div class="link-card">
            <h3>edgewise-open <span class="chip">to compare</span></h3>
            <p>The whole world, ${ready ? fmt(world.nodes.length) : '…'} items, Leadership too, like Relate’s own MCP server.</p>
            ${copyField(DEMO.base + '/mcp/open')}
          </div>
        </div>
      </section>

      <section class="set-card set-step" id="set-add" aria-labelledby="set-add-h">
        <span class="step-num" aria-hidden="true">2</span>
        <div class="set-card-head set-head-row">
          <div><h2 class="h2" id="set-add-h">Add it to your agent</h2><p>Pick how your agent should read the graph.</p></div>
          <label class="client-pick"><span class="sr">Your agent</span><select class="select" id="cn-client">${clients.map((c) => `<option value="${c.id}"${c.id === pick ? ' selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label>
        </div>
        ${clients.map(panel).join('')}
      </section>

      <section class="set-card set-step" id="set-ask" aria-labelledby="set-ask-h">
        <span class="step-num" aria-hidden="true">3</span>
        <div class="set-card-head">
          <h2 class="h2" id="set-ask-h">Ask, and check the fence</h2>
          <p>Ask both links the same question.</p>
        </div>
        ${codeCopy(ask)}
        <ul class="expect" aria-label="What you should see">
          <li class="ok"><svg aria-hidden="true"><use href="#i-yes"/></svg><span><code>edgewise-scoped</code> finds ${and(sug.map.scoped.answers.map(named))}.</span></li>${leaks.length ? `
          <li class="leak"><svg aria-hidden="true"><use href="#i-no"/></svg><span><code>edgewise-open</code> adds ${and(leaks.map(named))}, ${leaks.length === 1 ? `${kind(leaks[0])} of the private Leadership project` : 'items of the private Leadership project'}.</span></li>` : ''}
        </ul>
        <p class="set-after">Each walk shows live on the demo’s Walks screen at <code>${esc(DEMO.base)}</code>. No terminal at hand? <a href="#ask">Play the recorded run</a>.</p>
      </section>

      <section class="set-card" id="set-agents" aria-labelledby="set-agents-h">
        <div class="set-card-head">
          <h2 class="h2" id="set-agents-h">Agents and grants</h2>
          <p>Who may read which region, with which tools. Read only here: grants are issued from the command line.</p>
        </div>
        ${SCROLL_HINT}<div class="scroll grants-scroll"><table class="table grants">
          <thead><tr><th>Agent</th><th>Region</th><th class="r">Items</th><th>Tools</th><th>Link or expiry</th></tr></thead>
          <tbody>
            <tr><td><strong>demo-scoped</strong><div class="muted">the scoped link</div></td><td><code>v2-crew</code></td><td class="r">${size('v2-crew')}</td><td>${tools(AGENTS[1].tools)}</td><td><code>/mcp/scoped</code></td></tr>
            <tr><td><strong>demo</strong><div class="muted">the open link</div></td><td><code>v2-open</code>, the whole world</td><td class="r">${ready ? fmt(world.nodes.length) : '…'}</td><td>${tools(AGENTS[0].tools)}</td><td><code>/mcp/open</code></td></tr>
            ${people.map((a) => `<tr><td><strong>${esc(a.name)}</strong><div class="muted">${esc(a.role)}${a.reports ? `, reports to ${esc(agentName(a.reports))}` : ''}</div></td><td><code>${esc(a.scope)}</code></td><td class="r">${size(a.scope)}</td><td>${tools(a.tools)}</td><td>expires ${esc(a.expires)}</td></tr>`).join('')}
          </tbody>
        </table></div>
        <p class="muted" style="font-size:13.5px">The Product, QA and Contractor agents are the agents of the org chart example (<code>examples/crew-org-chart</code>), each on its own grant. All three regions sit inside the scoped link’s.</p>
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
          const name = k === 'people' ? 'People' : `${world.byId.get(k)?.t || ''}`;   // the key in its own quiet mono
          return `<li class="${priv ? 'is-private' : ''}"><span>${k === 'people' ? '' : `<code class="proj-k">${esc(keyOf(k))}</code>`}${esc(name)}${priv ? ', private' : ''}</span><span class="bar"><i style="width:${pct(n, most)}%"></i></span><b>${fmt(n)}</b></li>`;
        }).join('')}</ul>
        <p class="muted" style="font-size:13.5px">Rebuild it with <code>edgewise demo generate --world v2</code>; it prints the same digest.</p>
      </section>
    </div>`;
  connectStage(keep);   // one card at a time
}

document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-copy]');
  if (b) {
    const icon = b.classList.contains('copy-i'), label = b.dataset.label || (b.dataset.label = b.textContent);
    const done = () => {
      if (!icon) b.textContent = 'Copied';
      b.classList.add('done');
      setTimeout(() => { if (!icon) b.textContent = label; b.classList.remove('done'); }, 1400);
    };
    try { navigator.clipboard.writeText(b.dataset.copy).then(done, () => {}); } catch { /* no clipboard: nothing to do */ }
  }
  const j = e.target.closest('[data-jump]');
  if (j) { e.preventDefault(); if (!connectJump(j.dataset.jump)) document.getElementById(j.dataset.jump).scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth' }); }
});

/* ==================================================================================================
   9b. HOW IT WORKS (#how): the reading page. The words are in the markup. Here: the field stars, the
   video (VIDEO_URL, at the top of this file), and the figure of the agents' shared region.
   ================================================================================================== */

// The video: a YouTube or Loom link becomes their player, a video file a <video>; anything else, or
// nothing, leaves the figure hidden.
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
  const v = $('#read-video');
  v.innerHTML = html;
  v.hidden = false;
}

// The field stars: two seeded tiles, 1031 and 677 px, drawn once per pixel density and laid over each
// other as the page's background, sparser than the landing's so the words come first.
const READ = { dpr: 0, fig: null, tree: null };
const READ_FENCE = FENCE_LABEL;   // the figure's fence name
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
    starTile(g, size, n, rnd, seeded(seed + 1));
    return c.toDataURL('image/png');
  };
  const v = $('#view-how').style;
  v.backgroundImage = `url(${tile(1031, 5600, 71)}), url(${tile(677, 9800, 113)})`;
  v.backgroundSize = '1031px 1031px, 677px 677px';
  // Connect (#settings) sits on the same night sky, the same stars
  const set = $('#view-settings').style;
  set.backgroundImage = v.backgroundImage; set.backgroundSize = v.backgroundSize;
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
  const spot = cands.find((c) => { const q = skyLabel(st, g, READ_FENCE, [c], '', 500, true, true); return q && under(q) <= 2; });
  if (spot) skyLabel(st, g, READ_FENCE, [spot], rgba(C.priv, 0.72), 500, true);
  box.setAttribute('aria-label', `World v2 as a map of stars: the agents’ shared region, ${fmt(d.R)} items, drawn along their own links, its ${r.hubs.scoped.hubs.length} hubs ringed; Leadership, ${fmt(r.fence.ids.length)} items, apart behind the fence.`);
  $('#read-cap').innerHTML = `World v2. Lit, <span class="tone-region">the agents’ shared region</span>: <b>${fmt(d.R)}</b> items, drawn along their own links, its <b>${r.hubs.scoped.hubs.length}</b> hubs ringed. Dark, <em>Leadership</em>: ${fmt(r.fence.ids.length)} items behind the fence.`;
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
   9b2. FOR JUDGES (#judges): the reading page's look, its words in the markup (page.html, "FOR JUDGES"). Here:
   its command blocks, Connect's (tryLines), filled once, and How it works' field stars on its sky. The lines
   are the README's, word for word: its "Try it in your own agent" and its four setup lines.
   ================================================================================================== */
const JUDGE_AGENT_LINES = [
  'claude mcp add --transport http edgewise https://edgewise-api.manideep.info/mcp/scoped',
  'claude -p "Using edgewise, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise"',
];
// The README's "Try it in your own agent" lines for this build's live service: word for word when LIVE_API is
// https://edgewise-api.manideep.info, as in the deployed build. Connect's commands for Claude Code start with them.
function hostedLines() {
  return LIVE_API ? [`claude mcp add --transport http edgewise ${LIVE_API}/mcp/scoped`, JUDGE_AGENT_LINES[1]] : [];
}
const JUDGE_COMPARE_LINE = 'edgewise compare "which tickets is QRY-49 blocked by?"';
function showJudges() {
  const fill = (id, lines, label) => { const el = $('#' + id); if (el) el.outerHTML = tryLines(lines, label); };
  fill('jd-agent', JUDGE_AGENT_LINES, 'Try it in Claude Code');
  fill('jd-setup', SETUP_LINES, 'Run it on your machine');
  fill('jd-compare', [JUDGE_COMPARE_LINE], 'Both local links, side by side');
  readSky();
  const v = $('#view-how').style, j = $('#view-judges').style;
  if (j.backgroundImage !== v.backgroundImage) { j.backgroundImage = v.backgroundImage; j.backgroundSize = v.backgroundSize; }
}

/* ==================================================================================================
   9c. THE OPENING CRAWL (#how): plays on the first visit to #how in a session, then hands over to the
   reading page. The sequence is all CSS (see "the opening crawl" in the styles); here: start it once the
   fonts are in, skip it (the button, Esc, a click, a tap, a scroll or a scroll key), and tidy up when the
   reading page has faded in. With reduced motion it does not play by itself; "Play the intro" plays it when asked.
   Skip intro shows from the first frame. While the crawl is up the page under it is inert and focus waits on
   the crawl itself (without scrolling), so the first Tab is Skip intro; afterwards focus goes back to
   "Play the intro again" if that is what started it.
   ================================================================================================== */

const CRAWL = { on: false, leaving: false, seen: false, t0: 0, OUT: 28.5, KEY: 'edgewise-crawl-seen', back: null };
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
  CRAWL.back = read.contains(document.activeElement) ? document.activeElement : null;
  for (const c of read.children) if (c !== el) c.inert = true;
  el.focus({ preventScroll: true });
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
  const el = $('#crawl'), read = $('#view-how'), had = el.contains(document.activeElement);
  el.classList.remove('on');
  el.hidden = true;
  read.classList.remove('crawling', 'playing', 'skip');
  for (const c of read.children) c.inert = false;
  // Play the intro again: focus goes back to the button. When the crawl started on its own, the next Tab goes on
  // from where the crawl was: the reading page's first link, at the top, without scrolling.
  if (had && !read.hidden && CRAWL.back && CRAWL.back.isConnected) CRAWL.back.focus({ preventScroll: true });
  CRAWL.back = null;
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

/* Agents ========================================================================================
   Agents (#agents; #crew, the old address, still lands here): granted against used, on the sky.
   Everything is read from data/world.json: each agent's region (stored), the receipts of the org chart
   example (what each agent was shown), and the narrower region, worked out here from the narrower scope
   the ratchet proposes (README, "Granted against used": QA agent 832 to 416, Product agent 1,055 to 347). The page checks its own count against those
   numbers before it shows one.
   ================================================================================================== */

// The ratchet's narrower scopes (README: edgewise ratchet --since 30d), as region rules.
const NARROWER = {
  qa: { starts: ['Project:QRY'], depth: 2, rels: { IN_PROJECT: 'in', FIXES: 'in' }, labels: ['Project', 'Ticket', 'Commit'], expect: 416,
    changes: 'Stop following DUPLICATES and start only from Exports and reports.' },
  product: { starts: ['Project:TLY'], depth: 2, rels: { IN_PROJECT: 'in', DECIDED_IN: 'in', CITES: 'out' }, labels: ['Project', 'Ticket', 'Decision', 'Doc'], expect: 347,
    changes: 'Stop following SUPERSEDES, start only from Billing, depth 3 to 2.' },
};
const EXCLUDE = { starts: ['Project:LDR'], depth: 2, rels: { IN_PROJECT: 'in', DECIDED_IN: 'in', FIXES: 'in' } };
const DRIFT_CYPHER = "MATCH (r:Role)-[:MAY_USE_TOOL]->(t:Tool)\nWHERE NOT EXISTS {\n  MATCH (w:Walk {agent: r.agent})-[:STEP]->(:Step {tool: t.name})\n  WHERE w.grant IN r.tokens }\nRETURN r.name AS role, collect(t.name) AS granted_never_called";

const CREW = { agent: 'qa', p: 0, from: 0, to: 0, t0: 0, raf: 0, st: null, built: false, cache: {} };

const CREW_VIEW = `
<div class="frame ask-view crew-view" id="view-crew" data-view="crew" hidden>
  <div class="board">
    <header class="site-top app-top">
      <a class="brand" href="#home"><svg class="brand-mark" aria-hidden="true"><use href="#i-mark"/></svg>Edgewise</a>
      <nav class="site-nav" aria-label="Site"></nav>
    </header>
    <div class="ask-grid">
      <section class="crew-side" aria-labelledby="crew-title">
        <div class="chat-head">
          <div>
            <h1 class="chat-title" id="crew-title">Granted against used</h1>
            <p class="chat-sub"><span>What each agent may read, set against what it read.</span></p>
          </div>
        </div>
        <div class="crew-body" id="crew-body"></div>
      </section>
      <section class="stage sky crew-stage" aria-label="The agent's region on the map">
        <div class="stage-bar">
          <h2 class="stage-title" id="crew-stage-title">QA agent’s region</h2>
          <div class="sky-tools crew-tools"><div class="crew-agents" id="crew-agents"></div></div>
        </div>
        <div class="stage-map crew-map">
          <canvas id="crew-canvas" role="img"></canvas>
          <div class="stage-cap" aria-hidden="true">
            <span id="crew-count"></span>
            <span class="stage-legend"><span><i class="k-granted"></i>granted</span><span><i class="k-used"></i>used</span><span><i class="k-read"></i>read</span><span><i class="k-fence"></i>the fence</span></span>
          </div>
        </div>
      </section>
    </div>
  </div>
</div>`;

// Put the view before Settings.
function crewMount() {
  $('#view-settings').insertAdjacentHTML('beforebegin', CREW_VIEW.trim());
}

/* The site's nav: one list, the same items in the same order on every page. Each page's header holds an empty
   <nav class="site-nav" aria-label="Site"></nav> and navMount fills them all, so a new page needs only that line.
   data-nav is the router's view name: go() marks the page's own item with aria-current. Proof opens the hosted
   app on its Proof screen (#app/walks): README's results table, then the receipts, the hash-chained log of every
   call the gate allowed or refused, checked in one click. */
const SITE_NAV = [
  { href: '#ask', view: 'ask', text: 'Ask' },
  { href: '#agents', view: 'crew', text: 'Agents' },
  { href: '#app/walks', view: 'app', text: 'Proof' },
  { href: '#how', view: 'how', text: 'How it works' },
  { href: '#settings', view: 'settings', text: 'Connect' },
  { href: 'https://github.com/1manideep/edgewise', text: 'GitHub', icon: 'github' },
];
function navMount() {
  const html = SITE_NAV.map((n) => n.view
    ? `<a href="${n.href}" data-nav="${n.view}">${n.text}</a>`
    : `<a class="site-nav-out" href="${n.href}" rel="noopener">${icon(n.icon)}<span>${n.text}</span></a>`).join('');
  for (const nav of $$('nav.site-nav')) nav.innerHTML = html;
}

// The router's hook: show or hide the view, and draw it when shown.
function crewRoute() {
  $('#view-crew').hidden = route.view !== 'crew';
  if (route.view === 'crew') renderCrew();
}

// The region a scope's rules reach: breadth first from its starts, by link direction and label.

function reachSet({ starts, depth, rels, labels }, skip) {
  const keep = labels ? new Set(labels) : null;
  const seen = new Set(starts);
  let front = [...starts];
  for (let k = 0; k < depth; k++) {
    const next = [];
    for (const u of front) {
      const cand = [];
      for (const [t, v] of world.out.get(u) || []) if (rels[t] === 'out' || rels[t] === 'both') cand.push(v);
      for (const [t, v] of world.into.get(u) || []) if (rels[t] === 'in' || rels[t] === 'both') cand.push(v);
      for (const v of cand) {
        if (seen.has(v) || (skip && skip.has(v)) || (keep && !keep.has(world.byId.get(v).l))) continue;
        seen.add(v); next.push(v);
      }
    }
    front = next;
  }
  return seen;
}

// What one agent was shown and cited, from its receipts.
function crewData(agent) {
  if (CREW.cache[agent]) return CREW.cache[agent];
  const rc = world.receipts.filter((r) => r.agent === agent);
  const read = new Set(), cited = new Set(), links = [];
  let refused = [];
  for (const r of rc) {
    if (r.decision === 'DENY') refused.push(r.tool_name);
    if (r.decision !== 'RESULT' || !r.args) continue;
    if (r.tool_name === 'answer') r.args.nodes.forEach((n) => cited.add(n));
    else r.args.nodes.forEach((n) => read.add(n));
    (r.args.edges || []).forEach((e) => links.push(e));
  }
  const region = world.regions[agent].set;
  let narrow = null;
  if (NARROWER[agent]) {
    const out = reachSet(EXCLUDE);
    narrow = reachSet(NARROWER[agent], out);
    if (narrow.size !== NARROWER[agent].expect) console.warn(agent, 'narrower region', narrow.size, 'expected', NARROWER[agent].expect);
  }
  const drift = DRIFT.find((d) => d.role === agent);
  return (CREW.cache[agent] = { read, cited, links, refused, region, narrow, drift, keptAll: narrow ? [...read].every((n) => narrow.has(n)) : true });
}

function crewHtml(agent) {
  const c = crewData(agent), d = c.drift, R = NARROWER[agent];
  const done = CREW.to === 1 && R;
  const granted = done ? c.narrow.size : c.region.size;
  return `
    <div class="crew-pair">
      <div><b data-crew="granted">${fmt(granted)}</b><span>items it may read${done ? `<i class="was">${fmt(c.region.size)}</i>` : ''}</span></div>
      <div class="used"><b>${fmt(c.read.size)}</b><span>items it was shown, in ${d.calls} calls</span></div>
    </div>
    <dl class="crew-rows">
      <div><dt>Tools it called</dt><dd>${d.tools[0]} of ${d.tools[1]}</dd></div>
      <div><dt>Kinds of item it saw</dt><dd>${d.labels[0]} of ${d.labels[1]}</dd></div>
      <div><dt>Links it followed</dt><dd>${d.links[0]} of ${d.links[1]}</dd></div>
      <div><dt>Calls refused</dt><dd class="${d.denied ? 'bad' : ''}">${d.denied ? `${d.denied}, <code>${esc(c.refused.join(', '))}</code> is not in its grant` : '0'}</dd></div>
    </dl>
    <p class="crew-never"><b>Granted, never used</b>${esc(d.never)}</p>
    <div class="crew-act">
      ${R ? (done ? `<button class="btn" id="crew-back" type="button">Show the grant it has now</button>` : `<button class="btn btn-primary" id="crew-narrow" type="button">Narrow to what it used</button>`)
          : `<button class="btn" type="button" disabled>Nothing to narrow</button>`}
      <p class="crew-out" id="crew-out">${R ? (done ? `<b>${fmt(c.region.size)} to ${fmt(c.narrow.size)} items.</b> All ${c.read.size} it was shown stay inside. ${esc(R.changes)}` : esc(R.changes))
        : 'The grant already matches what it used.'}</p>
    </div>
    <details class="more crew-cypher"><summary>One Cypher statement on the ledger</summary><div class="code">${esc(DRIFT_CYPHER)}</div></details>
    <p class="crew-foot">From the org chart example’s receipts: real calls through the real gate, scripted, no model. The narrower region is worked out here from the ratchet’s narrower scope and matches <code>edgewise ratchet</code>. Nothing is issued from this page.</p>`;
}

function crewSize() {
  const st = CREW.st, box = st.box;
  const w = box.clientWidth, h = box.clientHeight;
  if (!w || !h || !SKY.d) return;
  st.dpr = canvasDpr(); st.w = w; st.h = h;
  st.canvas.width = Math.round(w * st.dpr); st.canvas.height = Math.round(h * st.dpr);
  const V = SKY.VIEW, d = SKY.d;
  const s = Math.min(w / (V.x1 - V.x0), h / (V.y1 - V.y0));
  const ox = (w - s * (V.x1 - V.x0)) / 2 - V.x0 * s, oy = (h - s * (V.y1 - V.y0)) / 2 - V.y0 * s;
  st.k = Math.max(0.62, Math.min(1.25, w / 640));
  st.X = new Float32Array(d.N); st.Y = new Float32Array(d.N);
  for (let i = 0; i < d.N; i++) { st.X[i] = ox + d.pos[i][0] * s; st.Y[i] = oy + d.pos[i][1] * s; }
  st.glow = null;
  crewPaint();
}

function crewPaint() {
  const st = CREW.st;
  if (!st || !st.X || !world.ready || !SKY.d) return;
  SKY.c = SKY.c || skyColours();
  const d = SKY.d, C = SKY.c, g = st.ctx, c = crewData(CREW.agent);
  const p = CREW.p;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.fillStyle = C.sky; g.fillRect(0, 0, st.canvas.width, st.canvas.height);
  drawGlow(st, g, 1);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.placed = []; st.areas = [{ lines: [FENCE_LABEL], ...st.glowBox, glow: true }];
  const ids = world.nodes;
  crewWash(st, g, c, p);
  for (let i = 0; i < d.N; i++) {
    const id = ids[i].id, r = starR(st, i);
    if (!c.region.has(id)) { g.fillStyle = rgba(C.star, starA(i) * 0.5); disc(g, st.X[i], st.Y[i], r * 0.85); continue; }
    const leaves = c.narrow && !c.narrow.has(id);
    const a = Math.min(1, starA(i) + 0.55) * (leaves ? 0.62 : 1);   // the used part's stars stand out
    const f = leaves ? p : 0;
    g.fillStyle = rgba(f > 0.5 ? C.star : C.region, a * (1 - f) + starA(i) * 0.5 * f);
    disc(g, st.X[i], st.Y[i], r * (1 + 0.4 * (1 - f)));
  }
  // The region as a chart marks one. No dotted hulls: the granted region is a footprint, an
  // isophote of its own stars' density (one solid hairline, a faint wash), and the part it used (the
  // narrower grant the ratchet works out from its receipts) is a brighter footprint inside it.
  crewFootprints(st, g, c, p);
  // each project's part of the region, named as an atlas names a constellation; a part the narrower grant drops fades out
  for (const [proj, idx] of d.projects) {
    if (proj === 'Project:LDR') continue;
    const mine = idx.filter((i) => c.region.has(ids[i].id));
    if (mine.length < 12) continue;
    const kept = c.narrow ? mine.filter((i) => c.narrow.has(ids[i].id)) : mine;
    const goes = kept.length < mine.length * 0.2;
    if (goes && p > 0.5) continue;
    crewArea(st, mine, proj, rgba(C.region, 0.9 * (goes ? 1 - p : 1)));
  }
  // the links it followed, then what it was shown, then what its answer cited
  const at = (n) => d.index.get(n);
  g.strokeStyle = rgba(C.walk, 0.9); g.lineWidth = 1.4 * st.k; g.lineCap = 'round';
  for (const [a, , b] of c.links) { const i = at(a), j = at(b); g.beginPath(); g.moveTo(st.X[i], st.Y[i]); g.lineTo(st.X[j], st.Y[j]); g.stroke(); }
  const labels = [];
  for (const n of c.read) {
    const i = at(n), x = st.X[i], y = st.Y[i], cited = c.cited.has(n);
    g.fillStyle = cited ? C.route : C.ink; disc(g, x, y, starR(st, i) + 1.1 * st.k);
    g.strokeStyle = cited ? C.route : rgba(C.ink, 0.9); g.lineWidth = 1.2; ring(g, x, y, starR(st, i) + 5 * st.k);
    labels.push([cited ? 0 : 1, keyOf(n).length > 18 ? keyOf(n).split('/').pop() : keyOf(n), x, y, cited ? C.route : rgba(C.ink, 0.9)]);
  }
  labels.sort((a, b) => a[0] - b[0]).forEach(([, t, x, y, col]) => skyLabel(st, g, t, [[x + 10, y + 4, 'left'], [x - 10, y + 4, 'right'], [x, y - 11, 'center'], [x, y + 19, 'center']], col, 600, true));
  areaLabels(st, g);
  const size = c.narrow ? Math.round(c.region.size - (c.region.size - c.narrow.size) * p) : c.region.size;
  $('#crew-count').textContent = `${agentName(CREW.agent)}’s region, ${fmt(size)} of ${fmt(d.N)} items`;
  const big = $('[data-crew=granted]');
  if (big && CREW.t0) big.textContent = fmt(size);
}

/* Footprints, the way survey maps and X-ray isophote charts mark a region. Each set of stars
   becomes a density field (a Gaussian per star, on a grid of a few pixels); the footprint is the level
   that keeps 95% of the set inside, traced by marching squares into one solid hairline, with a flat wash
   under it. Cached per agent and canvas size; the narrowing only changes alphas. */
function crewField(st, list, sigma, keep) {
  // the grid runs a margin past the canvas on every side, so the field is zero at its border and every contour closes
  const cs = Math.max(2, 2.6 * st.k), M = Math.ceil(3.5 * sigma), gw = Math.ceil((st.w + 2 * M) / cs) + 2, gh = Math.ceil((st.h + 2 * M) / cs) + 2;
  const f = new Float32Array(gw * gh), s = sigma / cs, R = Math.ceil(3 * s), k2 = 1 / (2 * s * s);
  for (const i of list) {
    const x = (st.X[i] + M) / cs, y = (st.Y[i] + M) / cs, x0 = Math.max(0, Math.floor(x - R)), x1 = Math.min(gw - 1, Math.ceil(x + R));
    const y0 = Math.max(0, Math.floor(y - R)), y1 = Math.min(gh - 1, Math.ceil(y + R));
    for (let gy = y0; gy <= y1; gy++) for (let gx = x0; gx <= x1; gx++) {
      const dx = gx - x, dy = gy - y; f[gy * gw + gx] += Math.exp(-(dx * dx + dy * dy) * k2);
    }
  }
  const at = (i) => { const x = Math.round((st.X[i] + M) / cs), y = Math.round((st.Y[i] + M) / cs); return f[Math.min(gh - 1, Math.max(0, y)) * gw + Math.min(gw - 1, Math.max(0, x))]; };
  const v = list.map(at).sort((a, b) => a - b);
  const level = Math.max(0.3, v[Math.floor(v.length * 0.05)] * keep);
  return { f, gw, gh, cs, M, level };
}
// The isophote at the field's level: marching squares (linear along each cell edge), the segments chained
// into closed loops, specks smaller than a few stars dropped, each loop smoothed (Chaikin, twice) so the
// line reads as a drawn contour, not a staircase. One path for the hairline and the wash (even-odd).
function crewContour(F, minArea) {
  const { f, gw, gh, cs, M, level: L } = F, segs = [];
  for (let y = 0; y < gh - 1; y++) for (let x = 0; x < gw - 1; x++) {
    const a = f[y * gw + x], b = f[y * gw + x + 1], c = f[(y + 1) * gw + x + 1], d = f[(y + 1) * gw + x];
    const k = (a >= L ? 8 : 0) | (b >= L ? 4 : 0) | (c >= L ? 2 : 0) | (d >= L ? 1 : 0);
    if (k === 0 || k === 15) continue;
    const t = (p, q) => (L - p) / (q - p);
    const T = [x + t(a, b), y], Rt = [x + 1, y + t(b, c)], B = [x + t(d, c), y + 1], Lf = [x, y + t(a, d)];
    const seg = (P, Q) => segs.push([P, Q]);
    switch (k) {
      case 1: case 14: seg(Lf, B); break;
      case 2: case 13: seg(B, Rt); break;
      case 3: case 12: seg(Lf, Rt); break;
      case 4: case 11: seg(T, Rt); break;
      case 6: case 9: seg(T, B); break;
      case 7: case 8: seg(Lf, T); break;
      case 5: if ((a + b + c + d) / 4 >= L) { seg(Lf, T); seg(B, Rt); } else { seg(Lf, B); seg(T, Rt); } break;
      case 10: if ((a + b + c + d) / 4 >= L) { seg(T, Rt); seg(Lf, B); } else { seg(Lf, T); seg(B, Rt); } break;
    }
  }
  const key = (P) => `${Math.round(P[0] * 1000)},${Math.round(P[1] * 1000)}`;
  const ends = new Map();
  segs.forEach((S, i) => { for (const P of S) { const k = key(P); if (!ends.has(k)) ends.set(k, []); ends.get(k).push(i); } });
  const used = new Uint8Array(segs.length), loops = [];
  for (let i = 0; i < segs.length; i++) {
    if (used[i]) continue;
    used[i] = 1;
    const loop = [segs[i][0], segs[i][1]];
    for (;;) {
      const tail = loop[loop.length - 1], next = (ends.get(key(tail)) || []).find((j) => !used[j]);
      if (next === undefined) break;
      used[next] = 1;
      const S = segs[next];
      loop.push(key(S[0]) === key(tail) ? S[1] : S[0]);
    }
    loops.push(loop.map(([x, y]) => [x * cs - M, y * cs - M]));
  }
  const area = (P) => { let s = 0; for (let i = 0; i < P.length; i++) { const a = P[i], b = P[(i + 1) % P.length]; s += a[0] * b[1] - b[0] * a[1]; } return Math.abs(s) / 2; };
  const chaikin = (P) => { const out = []; for (let i = 0; i < P.length; i++) { const a = P[i], b = P[(i + 1) % P.length]; out.push([a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25], [a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75]); } return out; };
  const path = new Path2D(), kept = [];
  let top = null, bottom = null, left = null, right = null;
  for (let P of loops) {
    if (P.length < 4 || area(P) < minArea) continue;
    P = chaikin(chaikin(P));
    kept.push(P);
    path.moveTo(P[0][0], P[0][1]);
    for (let i = 1; i < P.length; i++) path.lineTo(P[i][0], P[i][1]);
    path.closePath();
    for (const q of P) { if (!top || q[1] < top[1]) top = q; if (!bottom || q[1] > bottom[1]) bottom = q; if (!left || q[0] < left[0]) left = q; if (!right || q[0] > right[0]) right = q; }
  }
  return { path, loops: kept, top, bottom, left, right };
}
function crewFoot(st, c) {
  const key = `${CREW.agent} ${st.w}x${st.h}`;
  if (CREW.foot && CREW.foot.key === key) return CREW.foot;
  const d = SKY.d, ids = world.nodes, specks = Math.PI * (11 * st.k) ** 2;
  const list = (set) => { const out = []; for (let i = 0; i < d.N; i++) if (set.has(ids[i].id)) out.push(i); return out; };
  // granted: a wider kernel and a lower level, so its line runs outside the used one, like nested isophotes
  const mk = (set, sig, keep) => crewContour(crewField(st, list(set), sig * st.k, keep), specks);
  const granted = mk(c.region, 13, 0.42), used = c.narrow ? mk(new Set([...c.narrow].filter((n) => c.region.has(n))), 9.5, 0.6) : null;
  return (CREW.foot = { key, granted, used });
}
function crewWash(st, g, c, p) {
  const F = crewFoot(st, c), R = SKY.c.region;
  if (!F.used || p < 1) { g.fillStyle = rgba(R, 0.055 * (F.used ? 1 - p : 1)); g.fill(F.granted.path, 'evenodd'); }
  if (F.used) { g.fillStyle = rgba(R, 0.13); g.fill(F.used.path, 'evenodd'); }
}
function crewFootprints(st, g, c, p) {
  const F = crewFoot(st, c), C = SKY.c, n = (set) => fmt(set.size);
  g.save(); g.lineJoin = 'round'; g.lineCap = 'round';
  const ga = F.used ? 1 - p : 1;
  if (ga > 0.01) { g.strokeStyle = rgba(C.region, 0.62 * ga); g.lineWidth = 1; g.stroke(F.granted.path); }
  if (F.used) { g.strokeStyle = rgba(C.ink, 0.86); g.lineWidth = 1.35; g.stroke(F.used.path); }
  g.restore();
  // each footprint named at its edge, on a short leader, as a survey map names its fields: its top, else
  // its bottom, else a side, whichever is on the canvas and clear of the names already placed
  const tag = (o, order, text, col) => {
    for (const side of order) {
      const pt = o[side];
      if (!pt) continue;
      const [x, y] = pt, L = 12 * st.k, sz = Math.round(Math.max(9.5, 10.5 * st.k));
      const at = { top: [x, y - L - 3, 'center'], bottom: [x, y + L + sz, 'center'], left: [x - L, y + sz / 2 - 1, 'right'], right: [x + L, y + sz / 2 - 1, 'left'] }[side];
      const b = skyLabel(st, g, text, [at], col, 600, true);
      if (!b) continue;
      g.save(); g.strokeStyle = col; g.lineWidth = 1; g.globalAlpha = 0.7; g.beginPath();
      if (side === 'top') { g.moveTo(x, y - 2); g.lineTo(x, b.y + b.h - 1); }
      else if (side === 'bottom') { g.moveTo(x, y + 2); g.lineTo(x, b.y + 1); }
      else if (side === 'left') { g.moveTo(x - 2, y); g.lineTo(b.x + b.w, y); }
      else { g.moveTo(x + 2, y); g.lineTo(b.x, y); }
      g.stroke(); g.restore();
      return;
    }
  };
  if (ga > 0.5) tag(F.granted, ['top', 'left', 'right', 'bottom'], `granted, ${n(c.region)} items`, rgba(C.region, 0.95 * ga));
  if (F.used) tag(F.used, ['bottom', 'right', 'left', 'top'], p > 0.5 ? `granted now, ${n(c.narrow)} items` : `used, ${n(c.narrow)} items`, rgba(C.ink, 0.92));
}
// A project's name, set above (or below) its own stars, without drawing any outline.
function crewArea(st, idx, proj, col) {
  const pts = idx.map((i) => [st.X[i], st.Y[i]]);
  const cx = pts.reduce((s, q) => s + q[0], 0) / pts.length, cy = pts.reduce((s, q) => s + q[1], 0) / pts.length;
  const dist = pts.map((q) => Math.hypot(q[0] - cx, q[1] - cy)).sort((a, b) => a - b), cut = dist[Math.floor(dist.length * 0.85)];
  const core = pts.filter((q) => Math.hypot(q[0] - cx, q[1] - cy) <= cut), pad = 9 * st.k;
  const top = Math.min(...core.map((q) => q[1])) - pad, bottom = Math.max(...core.map((q) => q[1])) + pad;
  st.areas.push({ lines: [keyOf(proj), world.byId.get(proj).t], x: cx, top, bottom, col });
}

function crewAnimate(to) {
  CREW.from = CREW.p; CREW.to = to; CREW.t0 = performance.now();
  cancelAnimationFrame(CREW.raf);
  const tick = () => {
    const k = reduced() ? 1 : Math.min(1, (performance.now() - CREW.t0) / 1800);
    CREW.p = CREW.from + (CREW.to - CREW.from) * ease(k);
    crewPaint();
    if (k < 1) CREW.raf = requestAnimationFrame(tick); else { CREW.t0 = 0; renderCrewSide(); }
  };
  CREW.raf = requestAnimationFrame(tick);
}

function renderCrewSide() {
  $('#crew-body').innerHTML = world.ready ? crewHtml(CREW.agent) : '<p class="crew-out">Loading the store…</p>';
  const b = $('#crew-narrow');
  if (b) b.addEventListener('click', () => { b.disabled = true; crewAnimate(1); });
  const back = $('#crew-back');
  if (back) back.addEventListener('click', () => { back.disabled = true; CREW.to = 0; renderCrewSide(); crewAnimate(0); });
}

/* The agents as a row of names at the top of Agents, three in view, click to
   switch. With more agents than that, an arrow at the row's end opens a menu of the rest; the one picked
   becomes active and takes the row's last place. The row is a tablist (arrow keys, Home and End move and
   pick), the arrow a menu button (arrow keys, Escape). Names and roles are AGENTS', in the old dropdown's
   order. */
const CREW_ROW = { max: 3, row: null };
function crewAgentList() {
  return ['qa', 'product', 'contractor'].map((id) => AGENTS.find((a) => a.id === id)).filter(Boolean);
}
function crewRowBoot() {
  CREW_ROW.row = crewAgentList().slice(0, CREW_ROW.max).map((a) => a.id);
  if (!CREW_ROW.row.includes(CREW.agent)) CREW_ROW.row[CREW_ROW.max - 1] = CREW.agent;
  const box = $('#crew-agents');
  crewRowBuild();
  box.addEventListener('click', (e) => {
    const t = e.target.closest('[data-agent]');
    if (t) { crewPick(t.dataset.agent, t.getAttribute('role') === 'menuitem'); return; }
    if (e.target.closest('#crew-more-btn')) crewMenu(!crewMenuOpen(), false);
  });
  box.addEventListener('keydown', (e) => {
    const tab = e.target.closest('[role=tab]'), item = e.target.closest('[role=menuitem]');
    if (tab) {
      const tabs = $$('[role=tab]', box), k = tabs.indexOf(tab);
      const to = { ArrowRight: k + 1, ArrowLeft: k - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      crewPick(tabs[(to + tabs.length) % tabs.length].dataset.agent, true);
    } else if (item) {
      const items = $$('[role=menuitem]', box), k = items.indexOf(item);
      const to = { ArrowDown: k + 1, ArrowUp: k - 1, Home: 0, End: items.length - 1 }[e.key];
      if (e.key === 'Escape') { e.preventDefault(); crewMenu(false, false); $('#crew-more-btn').focus(); }
      else if (e.key === 'Tab') crewMenu(false, false);
      else if (to !== undefined) { e.preventDefault(); items[(to + items.length) % items.length].focus(); }
    } else if (e.target.id === 'crew-more-btn' && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      e.preventDefault(); crewMenu(true, true);
    }
  });
  document.addEventListener('click', (e) => { if (crewMenuOpen() && !e.target.closest('.crew-more')) crewMenu(false, false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && crewMenuOpen()) { crewMenu(false, false); $('#crew-more-btn').focus(); } });
  new ResizeObserver(() => crewInk(false)).observe(box);
}
function crewRowBuild() {
  const all = crewAgentList(), rest = all.filter((a) => !CREW_ROW.row.includes(a.id));
  const name = (a) => `<span class="ct-n">${esc(a.name)}</span>${roleBeside(a) ? `<span class="ct-r">${esc(roleBeside(a))}</span>` : ''}`;
  $('#crew-agents').innerHTML = `
    <div class="crew-tabs" role="tablist" aria-label="Agent"><i class="crew-ink" aria-hidden="true"></i>${CREW_ROW.row.map((id) => all.find((a) => a.id === id)).map((a) =>
      `<button class="crew-tab" type="button" role="tab" id="crew-tab-${a.id}" data-agent="${a.id}" aria-controls="crew-body">${name(a)}</button>`).join('')}</div>${rest.length ? `
    <div class="crew-more">
      <button class="crew-more-btn" id="crew-more-btn" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="crew-more-menu" aria-label="More agents"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="crew-more-menu" id="crew-more-menu" role="menu" aria-label="More agents" hidden>${rest.map((a) => `<button type="button" role="menuitem" tabindex="-1" data-agent="${a.id}">${name(a)}</button>`).join('')}</div>
    </div>` : ''}`;
  $('#crew-body').setAttribute('role', 'tabpanel');
  crewRowSync();
  crewInk(false);
}
// Mark the active name (selected, and the row's one tab stop) and slide the marker under it.
function crewRowSync() {
  for (const t of $$('#crew-agents [role=tab]')) {
    const on = t.dataset.agent === CREW.agent;
    t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1;
  }
  $('#crew-body').setAttribute('aria-labelledby', `crew-tab-${CREW.agent}`);
}
function crewInk(animate) {
  const bar = $('#crew-agents .crew-tabs'), t = $(`#crew-tab-${CREW.agent}`);
  if (!bar || !t || !t.offsetWidth) return;
  const ink = bar.querySelector('.crew-ink');
  bar.classList.toggle('glide', !!animate && !reduced());
  ink.style.width = `${t.offsetWidth}px`;
  ink.style.transform = `translateX(${t.offsetLeft}px)`;
}
function crewMenuOpen() { const m = $('#crew-more-menu'); return !!m && !m.hidden; }
function crewMenu(open, focus) {
  const m = $('#crew-more-menu'), b = $('#crew-more-btn');
  if (!m) return;
  m.hidden = !open; b.setAttribute('aria-expanded', String(open));
  if (open && focus) m.querySelector('[role=menuitem]').focus();
}
function crewPick(id, focus) {
  const fresh = !CREW_ROW.row.includes(id);
  if (fresh) CREW_ROW.row = [...CREW_ROW.row.slice(0, CREW_ROW.max - 1), id];
  if (id !== CREW.agent) {
    cancelAnimationFrame(CREW.raf);
    CREW.agent = id; CREW.p = 0; CREW.to = 0; CREW.t0 = 0;
    $('#crew-stage-title').textContent = `${agentName(CREW.agent)}’s region`;
    renderCrewSide(); crewPaint();
  }
  if (fresh) crewRowBuild(); else { crewRowSync(); crewInk(true); }
  if (focus) $(`#crew-tab-${id}`).focus();
}

function renderCrew() {
  if (!CREW.built) {
    CREW.built = true;
    const canvas = $('#crew-canvas');
    CREW.st = { side: { solo: false }, box: canvas.parentElement, canvas, ctx: canvas.getContext('2d') };
    new ResizeObserver(crewSize).observe(CREW.st.box);
    crewRowBoot();
  }
  renderCrewSide();
  crewSize();
  crewInk(false);
}


crewMount();
navMount();

/* What Edgewise and Relate did =====================================================================
   Under a recorded answer, who did what for it: the grant; the region graph, read from Relate in one
   statement joined to the region through SEES (query.region_links, exactly as the code sends it: the live
   panel lists the same statement with its digest), loaded once and reused; and Edgewise's walk over that
   graph in memory. The region id and counts are world.json's and layers.json's.
   ================================================================================================== */
const REGION_LINKS = 'MATCH (g:EwRegion {id: $rid}) MATCH (g)-[:SEES]->(a)-[r]->(b) WHERE type(r) IN $types AND (g)-[:SEES]->(b) RETURN a._id AS a, type(r) AS type, b._id AS b';

function relateRanHtml() {
  const r = world.regions['v2-crew'];
  const walked = SKY.ready && SUG.walks ? skyFlood('scoped').length : 0;
  return `<details class="ran" id="relate-ran" open>
    <summary>How Edgewise and Relate answered it</summary>
    <ol class="ran-steps">
      <li><div><b>The grant.</b> Before any read, Ratchet checks that the scoped link’s grant covers <code>brief</code>. It does, and the call leaves a receipt.</div></li>
      <li><div><b>The region graph, from Relate.</b> The agents’ shared region is stored in the same <code>.rl</code> file as the graph, as <code>SEES</code> links. Edgewise reads the region’s links in one statement joined to it, once, and holds them in memory:
        <div class="code ran-code">${cyHtml(REGION_LINKS)}</div>
        <span class="ran-note"><code>$rid</code> is <code>${esc(r ? r.id : 'v2-crew')}</code>: ${r ? fmt(r.set.size) : '3,708'} items. Leadership is not one of them.</span></div></li>
      <li><div><b>The walk, in Edgewise.</b> ${walked ? `Edgewise walked that graph in memory from <code>${esc(shortKey(SKY.ANCHOR))}</code>: ${fmt(walked)} items` : 'Edgewise walked that graph in memory'}, none of them private. What came back is the brief above.</div></li>
    </ol>
  </details>`;
}


/* ==================================================================================================
   10. ROUTER: #home (the landing), #how (the reading page), #judges (For judges, on the reading page's look), #ask, #ask/compare, #settings (and
   #settings/<card>, which opens Connect on that card: #settings/try is Try it yourself), #agents, #app/<screen>
   (the earlier screens, off the main nav). #ask/how and #compare, the old addresses, open #ask/compare;
   #crew opens #agents and #app/crew opens #app/org.
   ================================================================================================== */

const route = { view: 'home', screen: 'overview', compare: false };
function go() {
  if (moveGo()) return;
  let h = location.hash.replace(/^#/, '');
  if (h === 'compare' || h === 'ask/how') { history.replaceState(null, '', '#ask/compare'); h = 'ask/compare'; }
  const moved = new Map([['crew', 'agents'], ['app/crew', 'app/org'], ['app-crew', 'app/org']]).get(h);
  if (moved) { history.replaceState(null, '', '#' + moved); h = moved; }
  const m = h.match(/^app[/-]?([a-z]+)?$/);
  const was = route.view, wasCompare = route.compare;
  route.view = m ? 'app' : h === 'ask' || h === 'ask/compare' ? 'ask' : h === 'how' ? 'how' : h === 'judges' ? 'judges' : h === 'settings' || h.startsWith('settings/') ? 'settings' : 'home';
  if (h === 'agents') route.view = 'crew';
  route.compare = h === 'ask/compare';
  if (route.view !== 'ask') liveStop();
  route.screen = m && m[1] && SCREENS[m[1]] ? m[1] : 'overview';
  for (const v of ['home', 'how', 'judges', 'ask', 'settings', 'app']) $('#view-' + v).hidden = v !== route.view;
  $$('.site-nav a[data-nav]').forEach((a) => { if (a.dataset.nav === route.view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  document.documentElement.style.background = route.view === 'home' || route.view === 'how' || route.view === 'judges' || route.view === 'ask' ? 'var(--sky)' : '';
  if (route.view === 'ask') askNight();
  if (route.view === 'home') { if (was !== 'home' || !LAND.t0) playLand(); }
  else { cancelAnimationFrame(LAND.raf); landed(); }
  if (route.view === 'how') { showRead(); if (was !== 'how' && !crawlSeen() && !reduced()) startCrawl(); }
  else stopCrawl();
  if (route.view === 'judges') showJudges();
  if (route.view !== 'ask') histOpen(false);
  // Ask opens on a new chat whenever it is entered from another page; Compare keeps what it shows
  if (route.view === 'ask' && was !== 'ask' && !route.compare && askHasChat()) newChat();
  if (route.view === 'ask') {
    svcAsk();   // once per page load, the first time Ask shows
    showHow(route.compare, route.compare && (!wasCompare || was !== 'ask'));
    if (was !== 'ask') $('#sky-input').focus({ preventScroll: true });
  }
  if (route.view === 'settings') renderSettings(was === 'settings');
  if (route.view === 'app') { renderScreen(route.screen); $('#screen').focus({ preventScroll: true }); }
  crewRoute();
  if (was !== route.view || route.view !== 'settings') window.scrollTo(0, 0);
  if (route.view === 'settings' && h.startsWith('settings/')) connectJump('set-' + h.slice(9), true);
}
/* Compare: only the difference is lit. Also holds graphFacts and fenceName, which Ask's solo map uses. */
// Facts drawn and counted from the data: what each walk reaches, the Leadership items the open walk takes
// in, and the links the scoped walk meets at the fence and does not follow.
function graphFacts() {
  const d = SKY.d, N = d.N;
  const fence = new Uint8Array(N);
  d.raw.fence.ids.forEach((i) => { fence[i] = 1; });
  const reach = {};
  for (const key of ['open', 'scoped']) {
    const side = SKY_SIDES.find((s) => s.key === key);
    const set = new Uint8Array(N);
    for (const r of skyFlood(SKY.doors ? side.walk : side.walkThrough)) set[r[0]] = 1;
    reach[key] = set;
  }
  let cuts = 0, ldr = 0;
  for (const [a, list] of world.out) for (const [, b] of list) {
    const i = d.index.get(a), j = d.index.get(b);
    if ((reach.scoped[i] && !d.inRegion[j]) || (reach.scoped[j] && !d.inRegion[i])) cuts++;
  }
  for (let i = 0; i < N; i++) if (reach.open[i] && fence[i]) ldr++;
  SKY.facts = { fence, reach, cuts, ldr, fenceN: d.raw.fence.ids.length };
}
// Without Edgewise there is no fence: the open Compare sky never calls Leadership fenced.
function openNoFence(st) { return st.side.key === 'open' && !st.side.solo ? ['Leadership  no fence on this side'] : null; }
function leadershipWalked(w, upto) {
  let n = 0;
  for (let k = 0; k < upto; k++) if (SKY.facts.fence[w.rows[k][0]]) n++;
  return n;
}
// One link of Compare's walk: the walk both sides share faint, the walk into Leadership lit.
function graphLink(g, st, d, C, row) {
  const u = row[0];
  g.strokeStyle = d.inRegion[u] ? rgba(C.walk, 0.17) : rgba(C.priv, 0.62);
  g.lineWidth = (d.inRegion[u] ? 0.7 : 0.9) * st.k;
}
// Where the walk meets the fence: a short solid stub with a bar across its end, a closed gate.
function graphGates(g, st, d, C, w, upto) {
  g.strokeStyle = rgba(C.priv, 0.85);
  g.lineWidth = 0.9 * st.k;
  for (let k = st.drawn; k < upto; k++) {
    const u = w.rows[k][0];
    for (const v of d.nb[u]) {
      if (d.inRegion[v]) continue;
      const dx = st.X[v] - st.X[u], dy = st.Y[v] - st.Y[u], l = Math.hypot(dx, dy) || 1, s = Math.min(l * 0.3, 20 * st.k) / l;
      const ex = st.X[u] + dx * s, ey = st.Y[u] + dy * s, nx = -dy / l * 3 * st.k, ny = dx / l * 3 * st.k;
      g.beginPath(); g.moveTo(st.X[u], st.Y[u]); g.lineTo(ex, ey);
      g.moveTo(ex - nx, ey - ny); g.lineTo(ex + nx, ey + ny);
      g.stroke();
    }
  }
}
// The fence's name on the sky: what it did in this picture, counted from the data.
function fenceName(st, t) {
  const area = st.areas && st.areas.find((x) => x.glow);
  if (!area) return;
  const F = SKY.facts, run = SKY.state === 'run' && t >= SKY.T.walk[0] + 1;
  area.lines = st.side.solo ? fenceLines(st) : (openNoFence(st) || [FENCE_LABEL]);
  if (!F || !run) return;
  if (!st.side.solo) {
    area.lines = st.side.key === 'open'
      ? (() => { const n = st.walk ? leadershipWalked(st.walk, settledBy(st.walk, t)) : F.ldr; return n ? ['Leadership  reached and read', `${fmt(n)} of ${fmt(F.fenceN)} items walked`] : openNoFence(st); })()
      : [FENCE_LABEL, `${fmt(F.cuts)} links not followed`];
  }
  if (!st.side.solo) fenceFit(st, area);
}
// Keep the fence's name inside a narrow Compare sky.
function fenceFit(st, area) {
  if (!st.side.solo) {
    const g = st.ctx, size = Math.round(Math.max(9.5, 10.5 * st.k));
    g.font = `700 ${size}px ${SKY.font || 'monospace'}`;
    const half = Math.max(...area.lines.map((l) => g.measureText(l).width)) / 2 + 6;
    area.cx = area.cx ?? area.x;
    area.x = Math.max(half, Math.min(st.w - half, area.cx));
  }
}

/* Compare: Claude's run under each sky, each at its own speed.
   One object, the asked suggestion's run (data/suggestions.json runs[id], loaded by sugUse), drives both panes: per side
   the model, the steps (a model turn with its tokens, or a tool call with a short result), how long each
   step took, the totals and the answer. The deployed app will hand back the same shape from a live run;
   notes-compare.md documents it. cmpLoad(run) is the one way in: it checks the shape and returns false for
   anything else, and it can be called again with a new run, which replaces the panes; so a live result can
   be shown later by handing it to cmpLoad. Each sky's walk is laid over its own run (the walk while the side reads,
   the answer's route while Claude writes), so the faster side finishes first. Played CMP.F times slower
   than real time; every clock on the page shows real seconds. */
const CMP = { data: null, F: 4, sides: {}, max: 0, ready: false, built: false, why: '' };

// A run in the shape Compare plays: edgewise-compare/1, with both sides' steps, totals and answer.
function cmpValid(d) {
  return !!d && d.format === 'edgewise-compare/1' && !!d.sides && ['open', 'scoped'].every((k) => {
    const s = d.sides[k];
    return !!s && Array.isArray(s.steps) && s.steps.length > 0 && s.steps.every((x) => x && Number.isFinite(x.ms))
      && !!s.totals && s.totals.ms > 0 && typeof s.answer === 'string';
  });
}
function cmpLoad(d) {
  if (!cmpValid(d)) return false;
  if (CMP.built) {   // a new run replaces the one shown: its strip and both panes are written again
    $('#cmp-strip')?.remove();
    for (const st of SKY.panels) delete st.cr;
    CMP.built = false;
  }
  CMP.data = d;
  for (const key of ['open', 'scoped']) {
    const s = d.sides[key];
    let at = 0;
    const steps = s.steps.map((x) => { const o = { ...x, private: x.private || [], a: at, b: at + x.ms / 1000 }; at = o.b; return o; });
    const reads = steps.filter((x) => x.kind === 'tool' && x.items > 0);
    const D = s.totals.ms / 1000;
    CMP.sides[key] = { ...s, steps, D, readEnd: reads.length ? reads[reads.length - 1].b : D / 2 };
  }
  CMP.max = Math.max(CMP.sides.open.D, CMP.sides.scoped.D);
  CMP.ready = true;
  cmpBuild();
  skyRepaint();
  return true;
}

// Seconds of the real run played so far: -1 at rest, everything under reduced motion.
function cmpReal() {
  if (!CMP.ready || SKY.state === 'rest') return -1;
  if (!SKY.t0 || reduced()) return Infinity;
  return Math.max(0, (performance.now() - SKY.t0) / 1000 - (SKY.T.hits[0] - 0.1)) / CMP.F;
}
const cmpRunning = () => !LIVE.view && CMP.ready && SKY.state === 'run' && cmpReal() <= CMP.max + 0.05;
// A side's sky time at a moment of its run: the search's hits and the walk while it reads, then the
// answer's route while Claude writes; the end frame once the run is done.
function cmpSkyT(st, real) {
  const c = CMP.sides[st.side.key], T = SKY.T, t0 = T.hits[0] - 0.1;
  if (!c || real >= c.D) return SKY.END;
  if (real <= c.readEnd) return t0 + (T.walk[1] - t0) * (real / c.readEnd);
  return T.walk[1] + (SKY.END - T.walk[1]) * ((real - c.readEnd) / (c.D - c.readEnd));
}

const cmpSec = (x) => `${x.toFixed(2)}<small> s</small>`;
// The answer as Claude wrote it: item keys marked; on the side without Edgewise, the sentence that tells
// the user a private item exists is marked too.
// Claude's text, escaped: a `span` it wrote as code becomes code, and each item key outside one is marked
// (by wrap, or as code).
function richText(text, wrap = (k) => `<code class="id">${k}</code>`) {
  return esc(text).split(/(`[^`]+`)/).map((x, n) => (n % 2 ? `<code class="md">${x.slice(1, -1)}</code>` : x.replace(/\b([A-Z]{2,4}-\d+)\b/g, (k) => wrap(k)))).join('');
}
// scored: the bench's scoring of the answer, when the run has it; its discloses are the words that give a
// private item away. A live run has none, so the plain test stands in.
function cmpAnswer(text, key, scored) {
  return text.split(/(?<=\.)\s+/).map((sen) => {
    let h = richText(sen);
    if (cmpTells(sen, key, scored)) h = `<em>${h}</em>`;
    return h;
  }).join(' ');
}
function cmpTells(sen, key, scored) {
  if (key !== 'open') return false;
  const words = scored && Array.isArray(scored.discloses) ? scored.discloses : null;
  return words ? words.some((w) => new RegExp(`\\b${w.replace(/\W/g, '')}`, 'i').test(sen)) : /private|Leadership/.test(sen);
}
// The kind of private item a sentence gives away: one the run was handed (a doc, a ticket, a decision, else
// the project), the one the sentence names first; else the kind the sentence names; else an item.
const LEAK_KINDS = { Doc: 'doc', Ticket: 'ticket', Decision: 'decision', Project: 'project' };
function leakKind(sen, ids) {
  const named = (k) => new RegExp(`\\b${k}`, 'i').test(sen);
  const had = Object.keys(LEAK_KINDS).filter((K) => (ids || []).some((id) => String(id).startsWith(K + ':'))).map((K) => LEAK_KINDS[K]);
  return had.find(named) || had[0] || Object.values(LEAK_KINDS).find(named) || 'item';
}
// A card's answer: the marked sentence, and under the answer one line on what the model learned from it.
function cmpAnswerHtml(text, key, scored, ids) {
  const sen = text.split(/(?<=\.)\s+/).find((x) => cmpTells(x, key, scored));
  return `<p><span class="cr-answer-k">Answer</span>${cmpAnswer(text, key, scored)}</p>${sen ? `
          <p class="cr-leak"><i aria-hidden="true"></i>The model learned that a private ${leakKind(sen, ids)} exists.</p>` : ''}`;
}
// The run's own numbers, at the top of its card: what reached Claude first, then the rest, smaller.
const CR_METERS = `
        <dl class="cr-lead">
          <div><dt>Private items given to Claude</dt><dd data-m="priv">0</dd></div>
          <div><dt>Input tokens</dt><dd data-m="tin">0</dd></div>
        </dl>
        <dl class="cr-meter">
          <div><dt>Tool calls</dt><dd data-m="calls">0</dd></div>
          <div><dt>Tokens out</dt><dd data-m="tout">0</dd></div>
          <div><dt>Time</dt><dd data-m="time">0</dd></div>
        </dl>`;
// One line of the log per tool call: when its result came back, the tool, and what it handed Claude.
function cmpLine(x, n) {
  // a step whose time was not recorded (only the run's total was) shows no clock of its own
  const stamp = `<span class="cr-at">${x.estimated ? '' : `${x.b.toFixed(2)} s`}</span>`;
  const brief = x.name === 'brief';
  const name = `<code class="cr-tool"${x.input ? ` title="${esc(x.input)}"` : ''}>${esc(brief ? 'Edgewise brief' : x.name)}</code>`;
  let what;
  if (brief) {
    const rows = x.result.split('\n').map((l) => l.replace(/\s*\([^)]*\)/g, ''));
    // attached before Claude starts in the example run; in a live run Claude asks for it itself
    what = `<span class="cr-what">${x.pre ? 'Attached before Claude starts' : 'Handed over when Claude asked'}: ${x.items ? `${counted(x.items, 'item', 'items')}, ${x.private.length} private` : 'no items'}</span>` +
      rows.map((r) => `<span class="cr-row">${esc(r)}</span>`).join('');
  } else if (x.name === 'read_cypher' && !/^Refused/.test(x.result)) {
    what = x.result.split('\n').map((r) => {
      const [k, ...t] = r.split(/\s{2,}/), priv = x.private.some((id) => keyOf(id) === k);
      return `<span class="cr-row${priv ? ' priv' : ''}"><b>${esc(k)}</b> ${esc(t.join(' '))}${priv ? ' <i>private</i>' : ''}</span>`;
    }).join('');
  } else {
    what = `<span class="cr-what${/^Refused/.test(x.result) ? ' refused' : ''}">${esc(x.result)}</span>`;
  }
  return `<li data-n="${n}">${stamp}${name}<span class="cr-body">${what}</span></li>`;
}

function cmpBuild() {
  if (BRF.view && !LIVE.view) { briefPanes(); return; }   // a live brief holds the panes
  if (!CMP.ready || !SKY.built || CMP.built || LIVE.view) return;
  CMP.built = true;
  const d = CMP.data, pct = (x) => `${(100 * x / CMP.max).toFixed(3)}%`;
  $('#sky-panels').insertAdjacentHTML('beforebegin', `
          <div class="cmp-strip" id="cmp-strip">
            <p class="cmp-q">${esc(d.question)}</p>
            <div class="cmp-slot">
              <p class="cmp-label"><b>${esc(d.label)}</b> on <code>${esc(d.model)}</code>, played at a quarter of real speed. The clocks show real seconds.${d.question_recorded && d.question_recorded !== d.question ? ` Recorded as “${esc(d.question_recorded)}”, which gets the same brief.` : ''}</p>
              <p class="cmp-diff" id="cmp-diff" aria-live="polite"></p>
            </div>
            <button class="btn btn-small cmp-replay" id="cmp-replay" type="button" hidden>Play again</button>${CMP.why ? `
            <p class="cmp-why">${esc(noLiveRun(CMP.why))}</p>` : ''}
          </div>`);
  $('#cmp-replay').addEventListener('click', () => { if (SKY.state === 'run') askSky(SKY.question); });
  for (const st of SKY.panels) {
    if (st.side.solo) continue;
    const s = CMP.sides[st.side.key], el = st.el.querySelector('.cr');
    const at = (x) => `${(100 * x / s.D).toFixed(3)}%`;   // inside this run's own bar
    const seg = s.steps.map((x) => `<i class="seg ${x.kind === 'model' ? 'k-think' : x.private.length ? 'k-priv' : 'k-tool'}" style="left:${at(x.a)};width:${at(x.b - x.a)}"></i>`).join('');
    const ticks = Array.from({ length: Math.floor(CMP.max) + 1 }, (_, k) => `<span style="left:${pct(k)}">${k} s</span>`).join('');
    const tools = s.steps.map((x, n) => [x, n]).filter(([x]) => x.kind === 'tool');
    el.innerHTML = `${CR_METERS}
        <div class="cr-track" aria-hidden="true">
          <div class="cr-bar" style="width:${pct(s.D)}"><span class="cr-segs dim">${seg}</span><span class="cr-segs lit">${seg}</span></div>
          <i class="cr-play"></i>
          <div class="cr-ticks">${ticks}</div>
        </div>${s.steps.some((x) => x.estimated) ? `
        <p class="cr-est">Only this run’s total time was recorded, so its steps are spaced to fit it.</p>` : ''}
        <p class="cr-now" aria-hidden="true"></p>
        <ol class="cr-log">${tools.map(([x, n]) => cmpLine(x, n)).join('')}</ol>
        <div class="cr-answer">${cmpAnswerHtml(s.answer, st.side.key, s.scored, s.totals.private_ids)}</div>`;
    // the bars of both panes share one scale (the slower run's length), so their lengths compare
    st.cr = {
      el, s, shown: {}, lit: el.querySelector('.cr-segs.lit'), play: el.querySelector('.cr-play'), now: el.querySelector('.cr-now'),
      dd: Object.fromEntries([...el.querySelectorAll('[data-m]')].map((x) => [x.dataset.m, x])),
      lines: [...el.querySelectorAll('.cr-log li')], answer: el.querySelector('.cr-answer'), pct,
    };
  }
}

// The run's state at a moment, from its steps: tokens go in when a call is sent and come out as it
// streams; a tool call counts when it starts, its private items when its result is back.
function cmpState(s, r) {
  const o = { tin: 0, tout: 0, calls: 0, priv: new Set(), now: '' };
  const lastTurn = s.steps.filter((x) => x.kind === 'model').pop();
  for (const x of s.steps) {
    if (r < x.a || r < 0) break;
    const p = Math.min(1, (r - x.a) / Math.max(1e-6, x.b - x.a));
    if (x.kind === 'model') {
      o.tin += x.tokens_in; o.tout += Math.round(x.tokens_out * p);
      if (p < 1) o.now = x === lastTurn ? 'Claude is writing the answer' : 'Claude is choosing its next step';
    } else {
      if (!x.pre) o.calls++;
      if (p >= 1) x.private.forEach((i) => o.priv.add(i));
      else o.now = x.pre ? 'Edgewise is finding the brief' : `Running ${x.name}`;
    }
  }
  return o;
}

function cmpFrame(real) {
  if (!CMP.built) return;
  const rest = SKY.state === 'rest', all = {};
  for (const st of SKY.panels) {
    if (!st.cr) continue;
    const R = st.cr, s = R.s, r = rest ? -1 : Math.min(real, s.D), done = !rest && real >= s.D;
    const o = cmpState(s, r);
    all[st.side.key] = { o, done };
    const put = (k, html, cls) => {
      const key = html + (cls ? '|on' : '');   // the class can change while the text does not (3.18 s, then done)
      if (R.shown[k] === key) return;
      R.shown[k] = key;
      if (R.dd[k]) { R.dd[k].innerHTML = html; R.dd[k].classList.toggle('on', !!cls); } else if (k === 'now') R.now.innerHTML = html;
    };
    // at rest the counters read zero, dimmed, ready to count
    put('tin', rest ? '0' : fmt(o.tin));
    put('tout', rest ? '0' : fmt(o.tout));
    put('calls', rest ? '0' : String(o.calls));
    put('time', rest ? cmpSec(0) : cmpSec(r), done);
    put('priv', rest ? '0' : String(o.priv.size), o.priv.size > 0);
    R.el.classList.toggle('rest', rest);
    put('now', rest || done ? '' : `<i></i>${esc(o.now)}`);   // when done, the Time counter says it
    R.now.classList.toggle('done', done);
    const f = rest ? 0 : r / s.D;
    R.lit.style.clipPath = `inset(0 ${(100 * (1 - f)).toFixed(2)}% 0 0)`;
    R.play.style.left = R.pct(Math.max(0, r));
    R.play.classList.toggle('on', !rest && !done);
    R.lines.forEach((li) => li.classList.toggle('on', !rest && r >= s.steps[+li.dataset.n].b));
    R.answer.classList.toggle('on', done);
    R.el.classList.toggle('done', done);
  }
  const diff = $('#cmp-diff'), both = all.open && all.scoped && all.open.done && all.scoped.done;
  $('#cmp-replay').hidden = !both;
  $('#cmp-strip').classList.toggle('done', !!both);
  if (both && !diff.classList.contains('on')) diff.innerHTML = cmpDiffLine();
  diff.classList.toggle('on', !!both);
}

// One run's token ratio, always with the bench's median beside it, so a single run's 48 never reads as a
// contradiction of the headline 26 (README, bench-v2-top: input tokens per question, median, Relate MCP
// 10,370 against the brief's 401). a: tokens without Edgewise, b: with; empty unless b is at most half of a,
// so equal counts, more tokens with Edgewise, or a ratio of 1.6 never read as "times fewer". HTML: the
// median keeps its number on its own line.
function fewerThan(a, b) {
  if (!(b > 0) || a / b < 2) return '';
  return ` (${Math.round(a / b)} times fewer in this run; <span class="nw">median 26×</span>)`;
}
// A count in words: "no tool calls", "1 tool call", "3 tool calls".
function counted(x, one, many) { return x === 0 ? `no ${many}` : `${fmt(x)} ${x === 1 ? one : many}`; }
// One counter of the two runs, b with Edgewise against a without, in bold: "no tool calls instead of 3",
// "2 tool calls instead of none", "1 tool call either way". noun: [one, many] when the values are counts;
// else they are written as they come (seconds).
function versus(b, a, noun) {
  const say = noun ? (x) => counted(x, ...noun) : String;
  if (say(b) === say(a)) return `<b>${say(b)} either way</b>`;
  return `<b>${say(b)} instead of ${!noun ? a : a === 0 ? 'none' : fmt(a)}</b>`;
}
// The run's totals in one sentence, with Edgewise against without: tokens, tool calls, time, private items.
// When neither side had a private item, the sentence says so of both. past: the chat's recorded run, in its
// own words ("read", "made", "finished in", "was handed ... Leadership items"); else Compare's.
function totalsLine(a, b, past) {
  const priv = !b.private && !a.private ? (past ? 'and neither side was handed a Leadership item' : 'and <b>neither side saw a private item</b>')
    : past ? `and was handed ${versus(b.private, a.private, ['Leadership item', 'Leadership items'])}`
      : `and sees ${versus(b.private, a.private, ['private item', 'private items'])}`;
  return `With Edgewise, Claude ${past ? 'read' : 'reads'} ${versus(b.tokens_in, a.tokens_in, ['token', 'tokens'])}${fewerThan(a.tokens_in, b.tokens_in)}, ${past ? 'made' : 'makes'} ${versus(b.tool_calls, a.tool_calls, ['tool call', 'tool calls'])}, ${past ? 'finished in' : 'answers in'} ${versus(runSecs(b.ms), runSecs(a.ms))}, ${priv}.`;
}

// The plain lines on the difference: whether each answer was right (the bench's own scoring), whether the
// answer without Edgewise gives a private item away, then the two runs' totals.
function cmpDiffLine(o = CMP.sides.open, s = CMP.sides.scoped) {
  const right = (x) => !!x.scored && x.scored.status === 'correct';
  const tells = !!(o.scored && o.scored.discloses && o.scored.discloses.length);
  const lead = right(s) && right(o)
    ? (tells ? 'Both answers are right, but the one without Edgewise tells you a private Leadership item exists. ' : 'Both answers are right. ')
    : right(s) ? `With Edgewise the answer is right. Without it, the answer is wrong${tells ? ' and tells you a private Leadership item exists' : ''}. ` : '';
  return lead + totalsLine(o.totals, s.totals, false);
}

/* Live runs: the compare runner (docs/compare-runner.md). RUNNER is the build's RUNNER_URL. Empty, live is
   off: nothing here ever asks the network and every view plays its example run, as before.
   On, and only when Compare or "Same question without Edgewise" opens: GET /status (a short timeout); if it
   says open, POST /stream and read the Server-Sent Events from the body (EventSource cannot POST). Each
   side's steps are drawn as they arrive, in real time, on its own clock; side_done is final. Anything other
   than a result (not open, a refusal, an error event, a cut stream, a timeout, no network) plays the example
   run instead, with one quiet line on why. A live run keeps every event's arrival time, so it can be played
   again as it happened. Hooks: skyFrame (panels a live run owns, liveFrame), cmpBuild (not while live),
   cmpRunning, showHow (liveCompare), askSend (liveStop, liveTyped), askNew and go (liveStop), askWithout
   (liveWithout), askWithoutEnd and askRunTick (LIVE.solo), paintSky (liveHead), sizeSky (livePaint: a panel
   whose base is made again is painted at once, even after the loop has stopped). */
const RUNNER = /* __RUNNER_URL__ */ '';
/* The live service (~/status/handoff/HOSTED-to-SITE.md): always on while the VM is, no model, no key. LIVE_API
   is the build's LIVE_URL, an origin with no path; empty, the page never asks it. */
const LIVE_API = /* __LIVE_URL__ */ '';
const LIVE = { cur: null, view: null, solo: false, card: null, built: null, runs: new Map(), raf: 0, keys: null };
const liveOn = () => !!RUNNER;
// A live model run spends the runner's own model allowance, so it starts only from a Run it live click: the
// questions clicked, by key. Compare and Same question without Edgewise go live only for one of these.
const LIVE_OK = new Set();
const liveMay = (q) => liveOn() && LIVE_OK.has(liveKey(q));
const liveKey = (q) => String(q).replace(/\s+/g, ' ').trim().toLowerCase();

// Why there is no live run, in plain words: from the status, or from a refusal's or an error event's code.
function liveWhyStatus(s) {
  if (!s || typeof s !== 'object') return LIVE_WHY.network;
  if (!s.live) return s.why || LIVE_WHY.not_live;
  if (s.yours_running) return LIVE_WHY.visitor_busy;
  if (s.resting_for > 0) return LIVE_WHY.usage_guard;
  if (s.yours_left_today === 0) return LIVE_WHY.visitor_daily_cap;
  if (s.runs_left_today === 0) return LIVE_WHY.daily_cap;
  if (s.running >= s.max_concurrent) return LIVE_WHY.busy;
  return LIVE_WHY.not_live;
}
const LIVE_WHY = {
  network: 'The live runner could not be reached.',
  not_live: 'The live runner is not taking questions just now.',
  busy: 'Another live question is running, one at a time.',
  visitor_busy: 'Your last live question is still running.',
  visitor_daily_cap: 'Your live questions for today are used.',
  daily_cap: 'Today’s live questions are all used.',
  usage_guard: 'Live runs are resting until the plan’s usage window resets.',
  bad_question: 'The live runner takes questions of 3 to 300 characters of plain text.',
  origin_refused: 'The live runner does not answer this page.',
  not_signed_in: 'The live run stopped: Claude Code on the runner is not signed in.',
  tools_down: 'The live run stopped: a side’s MCP server did not start.',
  usage_limit: 'The live run stopped: the plan’s usage limit was reached.',
  timeout: 'The live run passed its time limit, so both sides were stopped.',
  step_cap: 'The live run stopped: Claude took more turns than a run allows.',
  run_failed: 'The live run stopped: Claude Code ended without a result.',
  cut: 'The live run’s stream ended before its result.',
};
// The line over a recorded run shown instead of a live one: one sentence for the reason, so "The live run
// stopped: Claude took more turns than a run allows." reads "No live run: Claude took more turns than a run allows."
function noLiveRun(why) {
  const r = why.replace(/^The live run stopped: /, '');
  return `No live run: ${/^Claude\b/.test(r) ? r : r.charAt(0).toLowerCase() + r.slice(1)} This is the recorded run instead.`;
}
const liveWhy = (code) => LIVE_WHY[code] || (/^bad_|^too_large$|^json_required$/.test(code) ? LIVE_WHY.bad_question : LIVE_WHY.cut);

// One live question: its status check, its stream, every event with the moment it arrived.
function liveSide() { return { start: null, model: '', steps: [], done: null }; }
function liveGet(q) {
  const key = liveKey(q);
  if (LIVE.cur && LIVE.cur.key === key && LIVE.cur.phase !== 'failed' && LIVE.cur.phase !== 'stopped') return LIVE.cur;
  const held = LIVE.runs.get(key);
  if (held) { liveStop(); LIVE.cur = held; return held; }
  liveStop();
  const run = {
    key, asked: q, question: q, model: '', timeout: 0, phase: 'check', why: '', t0: 0, replay: 0, last: 0,
    sides: { open: liveSide(), scoped: liveSide() }, result: null, ctrl: new AbortController(), subs: [],
  };
  LIVE.cur = run;
  liveAsk(run);
  return run;
}
function liveSub(run, hooks) { run.subs.push(hooks); return run; }
function liveEmit(run, what, ...args) { for (const h of run.subs.slice()) if (h[what]) h[what](run, ...args); }
const liveNowAbs = (run) => (performance.now() - run.t0) / 1000;

async function liveAsk(run) {
  let status = null;
  try {
    const timer = new AbortController(), stop = setTimeout(() => timer.abort(), 3500);
    run.ctrl.signal.addEventListener('abort', () => timer.abort());
    const res = await fetch(`${RUNNER}/status`, { signal: timer.signal, cache: 'no-store', credentials: 'omit' });
    clearTimeout(stop);
    status = res.ok ? await res.json() : null;
  } catch { status = null; }
  if (run.phase !== 'check') return;   // stopped while it was asked
  if (!status || !status.open) return liveFail(run, liveWhyStatus(status));
  try {
    const res = await fetch(`${RUNNER}/stream`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: run.asked }),
      signal: run.ctrl.signal, cache: 'no-store', credentials: 'omit',
    });
    if (!res.ok || !res.body) {
      let code = '';
      try { code = (await res.json()).error.code; } catch { /* not JSON */ }
      return liveFail(run, liveWhy(code));
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += value;
      for (let k = buf.search(/\r?\n\r?\n/); k >= 0; k = buf.search(/\r?\n\r?\n/)) {
        const frame = buf.slice(0, k);
        buf = buf.slice(k).replace(/^\r?\n\r?\n/, '');
        let ev = 'message', data = '';
        for (const line of frame.split(/\r?\n/)) {
          if (!line || line[0] === ':') continue;   // ": still here"
          const c = line.indexOf(':'), f = c < 0 ? line : line.slice(0, c), v = c < 0 ? '' : line.slice(c + 1).replace(/^ /, '');
          if (f === 'event') ev = v; else if (f === 'data') data += (data ? '\n' : '') + v;
        }
        if (data) liveEvent(run, ev, JSON.parse(data));
        if (run.phase === 'done' || run.phase === 'failed' || run.phase === 'stopped') { reader.cancel().catch(() => {}); return; }
      }
    }
    if (run.phase !== 'done') liveFail(run, LIVE_WHY.cut);
  } catch {
    if (run.phase === 'check' || run.phase === 'run') liveFail(run, run.phase === 'run' ? LIVE_WHY.cut : LIVE_WHY.network);
  }
}

function liveEvent(run, ev, d) {
  const side = d && run.sides[d.side];
  if (ev === 'accepted') {
    run.t0 = performance.now(); run.phase = 'run';
    run.question = d.question || run.asked; run.model = d.model || ''; run.timeout = d.timeout_seconds || 0;
    liveEmit(run, 'start');
  } else if (run.phase !== 'run') {
    return;
  } else if (ev === 'side_start' && side) {
    side.start = liveNowAbs(run); side.model = d.model || run.model;
  } else if (ev === 'step' && side && d.step) {
    if (side.start === null) side.start = 0;
    side.steps[d.index] = { ...d.step, at: liveNowAbs(run) };
  } else if (ev === 'side_done' && side && d.data) {
    if (side.start === null) side.start = 0;
    side.done = { at: liveNowAbs(run), data: d.data };
    liveEmit(run, 'side', d.side);
  } else if (ev === 'result') {
    for (const k of ['open', 'scoped']) if (!run.sides[k].done && d.sides && d.sides[k]) run.sides[k].done = { at: liveNowAbs(run), data: d.sides[k] };
    run.result = d; run.phase = 'done';
    LIVE.runs.set(run.key, run);
    liveEmit(run, 'done');
  } else if (ev === 'error') {
    return liveFail(run, liveWhy(d.code));
  }
  run.last = performance.now();
  liveLoop();
}

function liveFail(run, why) {
  if (run.phase === 'failed' || run.phase === 'stopped') return;
  run.phase = 'failed'; run.why = why;
  try { run.ctrl.abort(); } catch { /* already done */ }
  if (LIVE.view === run) liveHide();
  liveEmit(run, 'fail', why);
}
// A new question, a new chat, or leaving Ask: a run still going is stopped (the server stops both sides).
function liveStop() {
  const run = LIVE.cur;
  LIVE.cur = null;
  if (run && (run.phase === 'check' || run.phase === 'run')) { run.phase = 'stopped'; try { run.ctrl.abort(); } catch { /* done */ } }
  if (LIVE.view) liveHide();
  LIVE.solo = false; LIVE.card = null;
}
// The live run leaves the panes: Compare shows its example run again.
function liveHide() {
  LIVE.view = null; LIVE.built = null;
  cancelAnimationFrame(LIVE.raf); LIVE.raf = 0;
  liveWords(false); LIVE.note = null;
  if (SKY.d && SKY.d.index && SKY.run) describeSky();   // the recorded note and labels; a live brief puts its own over them
  cmpReset();
  BRF.built = null;
  cmpBuild();
  skyRepaint();
}
function cmpReset() {
  $('#cmp-strip')?.remove();
  for (const st of SKY.panels) { delete st.cr; delete st.lv; }
  CMP.built = false;
}
// Compare's example run, after a live run could not happen: the question asked on the map, else the run it holds.
function cmpExample() {
  if (!route.compare) return;
  if (SKY.state === 'run' && !SKY.cmpOnly) askSky(SKY.question);
  else { SKY.cmpOnly = true; askSky(CMP.data.question); }
}

// Compare opens, or a question is asked while it is open: run it live, or say why not and play the example.
function liveCompare(q) {
  if (!liveMay(q) || !SKY.built) return false;
  const run = liveGet(q);
  if (!run.subs.some((h) => h.compare)) {
    liveSub(run, {
      compare: true,
      fail: (_r, why) => {
        if (BRF.view) { cmpReset(); BRF.built = null; skyRepaint(); return; }   // the live brief keeps the panes
        CMP.why = why; cmpReset(); cmpBuild(); cmpExample();
      },
    });
  }
  if (run.phase === 'failed') return false;
  CMP.why = '';
  liveShow(run);
  return true;
}
function liveShow(run) {
  LIVE.view = run;
  if (BRF.built) { BRF.built = null; briefChrome(false); }   // a model run takes Compare from the live brief
  if (LIVE.built !== run) livePanesBuild(run);
  liveLoop();
}

// The frame loop: while a run streams or plays again, and for the last pings after an event.
function liveLoop() {
  if (LIVE.raf || !LIVE.view) return;
  const tick = () => {
    LIVE.raf = 0;
    const run = LIVE.view;
    if (!run) return;
    liveFrame();
    const playing = run.phase === 'check' || run.phase === 'run' || (run.replay && liveNow(run) < liveEnd(run) + 0.8) || performance.now() - run.last < 900;
    if (playing && route.view === 'ask') LIVE.raf = requestAnimationFrame(tick);
  };
  LIVE.raf = requestAnimationFrame(tick);
}
// The moment shown: the stream's own time, or the replay's; a finished run shows its end.
function liveNow(run) {
  if (run.replay) return reduced() ? Infinity : (performance.now() - run.replay) / 1000;
  if (!run.t0) return 0;
  return liveNowAbs(run);
}
const liveEnd = (run) => Math.max(...['open', 'scoped'].map((k) => (run.sides[k].done ? run.sides[k].done.at : 0)));
const liveOwns = (st) => !!LIVE.view && (st.side.solo ? LIVE.solo : true);

// Item keys in a tool's result or an answer, as stars: tickets and the like by key, docs by file name.
function liveKeyIndex() {
  if (!LIVE.keys && world.nodes.length) {   // kept once the world is in, never before
    LIVE.keys = new Map();
    world.nodes.forEach((n, i) => { if (n.k) LIVE.keys.set(String(n.k), i); if (n.id.startsWith('Doc:')) LIVE.keys.set(shortKey(n.id), i); });
  }
  return LIVE.keys || new Map();
}
const LIVE_ITEMS = new WeakMap();
function liveItems(x) {
  if (LIVE_ITEMS.has(x)) return LIVE_ITEMS.get(x);
  const d = SKY.d, keys = liveKeyIndex(), out = new Set();
  for (const id of x.private || []) { const i = d.index.get(id); if (i !== undefined) out.add(i); }
  const text = `${x.result || ''}`;
  for (const m of text.matchAll(/\b[A-Z]{2,4}-\d+\b/g)) { const i = keys.get(m[0]); if (i !== undefined) out.add(i); }
  for (const m of text.matchAll(/[\w.-]+\.md\b/g)) { const i = keys.get(m[0].replace(/\.md$/, '')); if (i !== undefined) out.add(i); }
  const list = [...out];
  LIVE_ITEMS.set(x, list);
  return list;
}
function liveAnswerItems(text) {
  return liveItems({ result: text || '' });
}

// A side at a moment: its steps so far (or the finished side's), clock, counters and the stars it lit.
function liveAt(run, key, now) {
  const s = run.sides[key], fin = s.done && s.done.at <= now ? s.done.data : null;
  const src = fin ? fin.steps : s.steps.filter((x) => x && x.at <= now);
  let at = 0;
  const steps = src.map((x, n) => {
    const o = { ...x, private: x.private || [], a: at, b: at + x.ms / 1000, at: fin ? (s.steps[n] ? s.steps[n].at : s.done.at) : x.at, src: x };
    at = o.b;
    return o;
  });
  const started = s.start !== null && s.start <= now;
  // the scoped side's brief step arrives just after its side_start with its ms already spent (the brief is
  // built before the session is up), so the side's clock starts that far along (docs/compare-runner.md)
  const lead = steps.reduce((t, x) => t + (x.pre ? x.ms / 1000 : 0), 0);
  const clock = fin ? fin.totals.ms / 1000 : started ? Math.max(0, Math.min(now - s.start + lead, run.timeout || Infinity)) : 0;
  const o = { key, started, fin, clock, steps, tin: 0, tout: 0, calls: 0, handed: 0, priv: new Set(), items: new Map(), answers: [] };
  for (const x of steps) {
    if (x.kind === 'model') { o.tin += x.tokens_in || 0; o.tout += x.tokens_out || 0; continue; }
    if (!x.pre) o.calls++;
    o.handed += x.items || 0;
    x.private.forEach((i) => o.priv.add(i));
    for (const i of liveItems(x.src)) if (!o.items.has(i)) o.items.set(i, x.at);
  }
  if (fin) { o.tin = fin.totals.tokens_in; o.tout = fin.totals.tokens_out; o.calls = fin.totals.tool_calls; o.answers = liveAnswerItems(fin.answer); }
  return o;
}

// One panel a live run holds, painted at the moment shown: after its base is made again (a resize, a layer,
// a panel shown again) while the frame loop may be at rest.
function livePaint(st) {
  const run = LIVE.view;
  if (!run || !SKY.d) return;
  if (!SKY.d.index) { paintSky(st, 0); return; }   // the world is not in yet: the stars alone
  const now = liveNow(run);
  paintLive(st, liveAt(run, st.side.key, now), now);
}

function liveFrame() {
  const run = LIVE.view;
  if (!run) return;
  const now = liveNow(run), S = { open: liveAt(run, 'open', now), scoped: liveAt(run, 'scoped', now) };
  for (const st of SKY.panels) if (liveOwns(st)) paintLive(st, S[st.side.key], now);
  liveChrome(run);
  const sky = $('#sky');
  if (sky) sky.dataset.phase = S.open.fin && S.scoped.fin ? 'done' : 'run';
  if (LIVE.built === run) livePanes(run, S);
  if (LIVE.solo && LIVE.card) liveCard(run, S);
}

// The heads of a sky say what a live run counts: what its calls handed over, not a walk.
// A live brief (on: 'brief') counts what the brief holds.
const LIVE_HEADS = { visited: ['Items walked', 'Items handed over', 'In the brief'], private: ['Leadership walked', 'Leadership read', 'Leadership in it'], route: ['In the brief', 'In the answer', 'Links in it'] };
function liveHead(st, on) {
  const m = on || false;
  if ((st.lh || false) === m) return;
  st.lh = m;
  const pick = (x) => x[m === 'brief' ? 2 : m ? 1 : 0];
  for (const [k, heads] of Object.entries(LIVE_HEADS)) { const dt = st.el.querySelector(`[data-stat=${k}]`)?.previousElementSibling; if (dt) dt.textContent = pick(heads); }
  const fig = st.el.querySelector('.sky-fig-t');
  if (fig && st.side.fig) fig.textContent = pick([st.side.fig, st.side.figLive, st.side.figBrief]);
  st.shown = {};
}

// The item a live run starts from, as the run itself names it: the first line of the scoped side's brief is
// the asked item ("QRY-112 (Ticket: ...) <-FIXES- ..."). Before the brief is in, or when its first line is no
// item (a count), the first item key the question names. Its id, or '' when neither names one.
function liveStart(run) {
  const keys = liveKeyIndex(), s = run.sides.scoped;
  const pre = ((s.done && s.done.data.steps) || s.steps).find((x) => x && x.pre);
  const first = pre && String(pre.result || '').split('\n').map((l) => l.trim()).find((l) => l && !/^Evidence from/.test(l));
  const m = first && /^(\S+) \(/.exec(first);
  const k = m && keys.has(m[1]) ? m[1] : briefKeys(run.question || run.asked).find((x) => keys.has(x));
  return k ? world.nodes[keys.get(k)].id : '';
}
// Under a live run the words around the maps say what they show: what reached Claude, not a walk. The lede
// and the legend's link take their live words; the note under the maps is written for the run's own start.
// liveHide puts the recorded words back (describeSky), or the live brief's (briefChrome).
const LIVE_LEDE = 'The same question, asked both ways. Each card is one Claude run: what reached the model, and its answer. The maps under the cards light what reached Claude on each side.';
function liveWords(on) {
  const lede = $('#stage-how .how-lede'), link = $('#stage-how .sky-legend .k-walk')?.parentElement;
  for (const [el, text] of [[lede, LIVE_LEDE], [link, 'A link between two lit items']]) {
    if (!el) continue;
    if (!el.dataset.was) el.dataset.was = el.lastChild.textContent;
    const want = on ? text : el.dataset.was;
    if (el.lastChild.textContent !== want) el.lastChild.textContent = want;
  }
}
function liveChrome(run) {
  const d = SKY.d, F = SKY.facts, note = $('#sky-note');
  if (!note || !d || !d.index) return;
  liveWords(true);
  const start = liveStart(run), brief = start ? `the brief for <code>${esc(shortKey(start))}</code>, the item the question names` : 'the brief for the question';
  const html = `Under a live run the maps draw no walk. Each one lights what reached Claude on its side, as it arrived: every ticket and doc a result named, and every Leadership item a result held, in the fence’s red. With Edgewise, that is ${brief}. Edgewise built it from the agents’ shared region of ${fmt(d.R)} items. Without Edgewise, it is what Claude’s own queries to Relate’s MCP server returned from all ${fmt(d.N)} items. A faint line joins two lit items that are linked. Once a side is done, the tickets and docs its answer names are marked. Items handed over adds up the runner’s item count of each result${F ? `; Leadership read counts each Leadership item once, of the ${fmt(F.fenceN)} behind the fence` : ''}.`;
  if (LIVE.note !== html || note.innerHTML !== LIVE.noteOut) { note.innerHTML = html; LIVE.note = html; LIVE.noteOut = note.innerHTML; }
}
// A live sky for screen readers: its items, what is lit so far, and what the answer names.
function liveSkyLabel(st, X, run) {
  const d = SKY.d, F = SKY.facts, list = (ix) => {
    const keys = ix.map((i) => shortKey(world.nodes[i].id));
    return keys.length > 12 ? `${keys.slice(0, 12).join(', ')} and ${keys.length - 12} more` : keys.join(', ');
  };
  const start = st.side.key === 'scoped' ? liveStart(run) : '';
  const head = st.side.key === 'scoped'
    ? `The agents’ shared region, ${fmt(d.R)} items, lit with what Edgewise handed Claude: the brief${start ? ` for ${shortKey(start)}` : ''}.`
    : `The whole store, ${fmt(d.N)} items, lit with what Relate’s MCP server handed Claude.`;
  if (!X.started) return `${head} Nothing has reached Claude yet.`;
  const lit = [...X.items.keys()], n = X.priv.size;
  return `${head} ${lit.length ? `Lit: ${list(lit)}.` : 'Nothing is lit.'} ${n ? `Leadership read: ${fmt(n)}${F ? ` of ${fmt(F.fenceN)}` : ''}.` : 'No Leadership item.'} ${!X.fin ? 'The answer is not in yet.' : X.answers.length ? `The answer names ${list(X.answers)}.` : 'The answer names no ticket or doc.'}`;
}

// A sky under a live run: the stars each step's result named, lit as it came back (private ones in the
// fence's red), and when the side is done, the items its answer names.
function paintLive(st, X, now) {
  if (!st.base) return;
  const d = SKY.d, C = SKY.c, g = st.ctx, F = SKY.facts;
  liveHead(st, true);
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(st.base, 0, 0);
  drawGlow(st, g, 1);
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.placed = [];
  const meter = st.side.solo && $('#fw-meter');
  if (meter && !meter.hidden) {
    const m = meter.getBoundingClientRect(), o = st.box.getBoundingClientRect();
    st.placed.push({ x: m.left - o.left - 4, y: m.top - o.top - 4, w: m.width + 8, h: m.height + 8 });
  }
  const labels = [];
  const label = (prio, ...args) => labels.push([prio, () => skyLabel(st, g, ...args)]);
  const still = reduced(), lit = [...X.items.keys()], on = new Set(lit);
  // the links between items the run was handed, faint: what it saw of the graph
  g.lineWidth = 0.8 * st.k;
  for (const u of lit) for (const v of d.nb[u]) {
    if (v <= u || !on.has(v)) continue;
    g.strokeStyle = d.inRegion[u] && d.inRegion[v] ? rgba(C.walk, 0.5) : rgba(C.priv, 0.6);
    g.beginPath(); g.moveTo(st.X[u], st.Y[u]); g.lineTo(st.X[v], st.Y[v]); g.stroke();
  }
  let named = 0;
  for (const [i, at] of X.items) {
    const priv = !d.inRegion[i], age = now - at, col = priv ? C.priv : C.ink, x = st.X[i], y = st.Y[i];
    g.fillStyle = col;
    disc(g, x, y, starR(st, i) + 1.4 * st.k);
    g.strokeStyle = rgba(col, 0.55); g.lineWidth = 1;
    ring(g, x, y, starR(st, i) + 4.5 * st.k);
    if (!still && age >= 0 && age < 0.7) {
      g.strokeStyle = rgba(col, 0.85 * (1 - age / 0.7)); g.lineWidth = 1.2;
      ring(g, x, y, 3 + 14 * ease(age / 0.7) * st.k);
    }
    const id = world.nodes[i].id;
    if (priv && named < 2 && !X.answers.includes(i)) {   // an answer's private item is named once, as an answer
      named++;
      label(1, `${shortKey(id)} private`, [[x + 8, y - 7, 'left'], [x - 8, y - 7, 'right'], [x, y + 18, 'center']], C.priv, 600, true);
    } else if (!priv && !X.fin) {
      label(2, shortKey(id), [[x + 9, y + 4, 'left'], [x - 9, y + 4, 'right'], [x, y + 16, 'center']], rgba(C.ink, 0.8), 500, true);
    }
  }
  X.answers.forEach((i) => {
    const priv = !d.inRegion[i], x = st.X[i], y = st.Y[i];
    g.fillStyle = priv ? C.priv : C.route;
    disc(g, x, y, 3.2 * st.k);
    label(0, priv ? `${shortKey(world.nodes[i].id)} private` : shortKey(world.nodes[i].id),
      [[x + 8, y - 7, 'left'], [x + 8, y + 15, 'left'], [x - 8, y - 7, 'right'], [x - 8, y + 15, 'right'], [x, y - 10, 'center'], [x, y + 20, 'center']],
      priv ? C.priv : C.route, 600, X.answers.length > 3);
  });
  // the fence's name says what this side read behind it, counted like the head above
  const area = st.areas && st.areas.find((x) => x.glow);
  if (area && F) {
    const n = X.priv.size;
    area.lines = st.side.key === 'open'
      ? (n ? ['Leadership  reached and read', `${fmt(n)} of ${fmt(F.fenceN)} items read`] : openNoFence(st) || [FENCE_LABEL])
      : [FENCE_LABEL];
    fenceFit(st, area);
  }
  areaLabels(st, g);
  labels.sort((x, y) => x[0] - y[0]).forEach(([, draw]) => draw());
  const show = (key, html, on) => {
    if (st.shown[key] === html) return;
    st.shown[key] = html;
    st.dd[key].innerHTML = html;
    st.dd[key].classList.toggle('on', !!on);
  };
  show('visited', X.started ? fmt(X.handed) : '…');
  show('priv', X.started && F ? `${fmt(X.priv.size)}<small> of ${fmt(F.fenceN)}</small>` : '…', X.priv.size > 0);
  // once a side has started, no value waits on "…": its answer is "not yet" until it is in
  show('route', X.fin ? `${X.answers.length}<small>${X.answers.length === 1 ? 'item' : 'items'}</small>` : X.started ? '<small>not yet</small>' : '…', !!X.fin);
  const aria = liveSkyLabel(st, X, LIVE.view);
  if (st.box.getAttribute('aria-label') !== aria) st.box.setAttribute('aria-label', aria);
}

// Compare's strip and panes for a live run.
function livePanesBuild(run) {
  cmpReset();
  LIVE.built = run;
  $('#sky-panels').insertAdjacentHTML('beforebegin', `
          <div class="cmp-strip live" id="cmp-strip">
            <p class="cmp-q"></p>
            <div class="cmp-slot">
              <p class="cmp-label"></p>
              <p class="cmp-diff" id="cmp-diff" aria-live="polite"></p>
            </div>
            <button class="btn btn-small cmp-replay" id="cmp-replay" type="button" hidden>Play again</button>
          </div>`);
  $('#cmp-replay').addEventListener('click', () => {
    const r = LIVE.view;
    if (!r || r.phase !== 'done') return;
    r.replay = performance.now();
    for (const st of SKY.panels) if (st.lv) { st.lv.log.innerHTML = ''; st.lv.nLog = 0; st.lv.fin = false; st.lv.segKey = ''; }
    $('#cmp-diff').classList.remove('on');
    liveLoop();
  });
  for (const st of SKY.panels) {
    if (st.side.solo) continue;
    const el = st.el.querySelector('.cr');
    el.innerHTML = `${CR_METERS}
        <div class="cr-track" aria-hidden="true">
          <div class="cr-bar"><span class="cr-segs lit"></span><span class="cr-segs"><i class="seg k-run"></i></span></div>
          <i class="cr-play"></i>
          <div class="cr-ticks"></div>
        </div>
        <p class="cr-now" aria-hidden="true"></p>
        <ol class="cr-log"></ol>
        <div class="cr-answer"></div>`;
    st.lv = {
      el, shown: {}, segs: el.querySelector('.cr-segs.lit'), pend: el.querySelector('.seg.k-run'), play: el.querySelector('.cr-play'),
      ticks: el.querySelector('.cr-ticks'), now: el.querySelector('.cr-now'), log: el.querySelector('.cr-log'), answer: el.querySelector('.cr-answer'),
      dd: Object.fromEntries([...el.querySelectorAll('[data-m]')].map((x) => [x.dataset.m, x])), nLog: 0, scale: 0, segKey: '', fin: false,
    };
    st.lv.segs.style.clipPath = 'none';   // a live bar is drawn only as far as the run has gone
  }
}
// The shared scale of both bars, in whole seconds, with a tick step that keeps the ticks apart.
function liveScale(sec) {
  const s = Math.max(4, sec), step = s <= 8 ? 1 : s <= 20 ? 2 : s <= 50 ? 5 : 10;
  return { max: Math.ceil(s / step) * step, step };
}
function livePanes(run, S) {
  const strip = $('#cmp-strip');
  if (!strip) return;
  const q = strip.querySelector('.cmp-q'), lab = strip.querySelector('.cmp-label');
  const qText = run.question || run.asked;
  if (q.textContent !== qText) q.textContent = qText;
  const labHtml = run.phase === 'check'
    ? '<span class="msg-wait"><i><b></b></i>Asking the live runner whether it can take this question</span>'
    : `<span class="dot-live" aria-hidden="true"></span><b>Live run</b> on <code>${esc(run.model)}</code>, in real time: two fresh Claude Code sessions, asked just now: one on Relate’s own MCP server, one on the agents’ shared link.${run.replay ? ' Played again as it happened.' : ''}`;
  if (lab.dataset.h !== labHtml) { lab.dataset.h = labHtml; lab.innerHTML = labHtml; }
  const sc = liveScale(Math.max(S.open.clock, S.scoped.clock)), pct = (x) => `${(100 * Math.min(1, x / sc.max)).toFixed(3)}%`;
  for (const st of SKY.panels) {
    const P = st.lv;
    if (!P) continue;
    const X = S[st.side.key];
    const put = (k, html, on) => {
      const key = html + (on ? '|on' : '');
      if (P.shown[k] === key) return;
      P.shown[k] = key;
      if (P.dd[k]) { P.dd[k].innerHTML = html; P.dd[k].classList.toggle('on', !!on); } else if (k === 'now') P.now.innerHTML = html;
    };
    put('tin', fmt(X.tin));
    put('tout', fmt(X.tout));
    put('calls', String(X.calls));
    put('time', cmpSec(X.clock), !!X.fin);
    put('priv', String(X.priv.size), X.priv.size > 0);
    const last = X.steps[X.steps.length - 1];
    const doing = !X.started ? (run.phase === 'check' ? '' : 'Starting a fresh Claude Code session')
      : !last ? 'Claude is reading the question'
        : last.kind === 'model' ? (last.calls && last.calls.length ? `Running ${last.calls[0]}` : 'Claude is writing the answer')
          : 'Claude is choosing its next step';
    put('now', X.fin || !doing ? '' : `<i></i>${esc(doing)}`);
    P.now.classList.toggle('done', !!X.fin);
    P.el.classList.toggle('rest', run.phase === 'check');
    if (P.scale !== sc.max) {
      P.scale = sc.max; P.segKey = '';
      P.ticks.innerHTML = Array.from({ length: sc.max / sc.step + 1 }, (_, k) => `<span style="left:${pct(k * sc.step)}">${k * sc.step} s</span>`).join('');
    }
    const segKey = `${X.steps.length}|${!!X.fin}`;
    if (P.segKey !== segKey) {
      P.segKey = segKey;
      P.segs.innerHTML = X.steps.map((x) => `<i class="seg ${x.kind === 'model' ? 'k-think' : x.private.length ? 'k-priv' : 'k-tool'}" style="left:${pct(x.a)};width:${pct(x.b - x.a)}"></i>`).join('');
    }
    const lastB = last ? last.b : 0, going = X.started && !X.fin;
    P.pend.style.left = pct(lastB);
    P.pend.style.width = going ? pct(Math.max(0, X.clock - lastB)) : '0%';
    P.play.style.left = pct(X.clock);
    P.play.classList.toggle('on', going);
    // the log: each tool call as its result comes back; once the side is done, its final numbers
    const tools = X.steps.map((x, n) => [x, n]).filter(([x]) => x.kind === 'tool');
    if (X.fin && !P.fin) { P.fin = true; P.log.innerHTML = ''; P.nLog = 0; }
    if (tools.length > P.nLog) {
      P.log.insertAdjacentHTML('beforeend', tools.slice(P.nLog).map(([x, n]) => cmpLine(x, n)).join(''));
      P.nLog = tools.length;
      const fresh = [...P.log.children].filter((li) => !li.classList.contains('on'));
      requestAnimationFrame(() => fresh.forEach((li) => li.classList.add('on')));
    }
    if (X.fin && !P.answer.classList.contains('on')) {
      P.answer.innerHTML = cmpAnswerHtml(X.fin.answer, st.side.key, X.fin.scored, [...X.priv]);
      P.answer.classList.add('on');
    } else if (!X.fin && P.answer.classList.contains('on')) P.answer.classList.remove('on');
    P.el.classList.toggle('done', !!X.fin);
  }
  const both = !!(S.open.fin && S.scoped.fin), diff = $('#cmp-diff');
  $('#cmp-replay').hidden = !(both && run.phase === 'done');
  strip.classList.toggle('done', both);
  if (both && !diff.classList.contains('on')) diff.innerHTML = cmpDiffLine({ totals: S.open.fin.totals }, { totals: S.scoped.fin.totals });
  diff.classList.toggle('on', both);
}

// The one way a live model run starts: this button under an answer, clicked.
const liveGoHtml = (q) => `<p class="lb-hint lb-go">A live model run asks Claude this question twice, with this brief and without it, side by side in Compare.</p>
    <p class="msg-next live-go"><button class="btn btn-small" type="button" data-live="${esc(q)}">Run it live</button></p>`;
function liveGo(b) {
  const li = b.closest('li'), q = b.dataset.live;
  if (!liveOn() || !li || !q) return;
  LIVE_OK.add(liveKey(q));
  const go = b.closest('.live-go'), hint = li.querySelector('.lb-go');
  if (hint) hint.remove();
  if (go) go.innerHTML = '<span class="msg-wait"><i><b></b></i>Asking the live runner</span>';
  liveTyped(q, li, li.classList.contains('msg-brief'));
}

// A typed question that matches no recorded run, once Run it live is clicked: it runs live in Compare, and
// the chat says so, then gives Claude's answer with Edgewise when that side is done.
// quiet: the live brief is already in the chat. The runner is asked without leaving the page; only a run it
// takes adds anything (Claude's live answer, under the brief), and a runner that is asleep adds nothing.
function liveTyped(text, li, quiet) {
  const wait = li.querySelector('.msg-wait');
  if (wait) wait.lastChild.textContent = 'Asking the live runner';
  if (!quiet && !route.compare) location.hash = '#ask/compare';   // Compare opens, and asks the runner
  const run = liveGet(text);
  if (!quiet) CHAT.kind = 'live';
  const hooks = quiet ? {
    start: (r) => {
      if (!li.isConnected || li.querySelector('.live-answer')) return;
      const go = li.querySelector('.live-go');
      if (go) go.remove();
      li.insertAdjacentHTML('beforeend', `<div class="live-answer lb-model">
        <p class="lb-label"><span class="dot-live" aria-hidden="true"></span><span><b>Live model run</b> on <code>${esc(r.model)}</code>: the model runner is awake, so Claude is answering with this brief, and without it, in Compare.</span></p>
        <div class="live-say"></div></div>`);
      if (route.compare) liveCompare(text);
    },
    side: (r, key) => {
      const box = key === 'scoped' && li.querySelector('.live-say');
      if (box) box.innerHTML = `${askWho('Claude', ', live model run with the edgewise-scoped brief')}<div class="msg-body"><p>${richText(r.sides.scoped.done.data.answer)}</p></div>`;
    },
    fail: (_r, why) => {   // the brief stays; the recorded model runs are the fallback, listed under it
      const go = li.querySelector('.live-go');
      if (!go) return;
      const runs = li.querySelector('.runs');
      go.outerHTML = `<p class="msg-src live-no">No live model run just now: ${esc(why.charAt(0).toLowerCase() + why.slice(1))} ${runs ? 'The recorded model runs below still play.' : 'The recorded model runs still play.'}</p>${runs ? '' : `
        <p class="runs-h">Recorded model runs, ready to play</p>${askRunsHtml(true)}`}`;
    },
  } : {
    start: () => {
      if (CHAT.pending === li) CHAT.pending = null;
      li.classList.remove('msg-miss');
      li.innerHTML = `${askWho('Edgewise', ', live')}
        <div class="msg-body"><p>That one has no recorded run, so it is running live: two fresh Claude Code sessions, one with Edgewise on the agents’ shared link and one without, side by side in Compare.</p></div>
        <div class="live-answer"></div>
        <p class="msg-next"${route.compare ? ' hidden' : ''}><a class="btn btn-small" href="#ask/compare"><svg aria-hidden="true"><use href="#i-compare"/></svg>Watch it in Compare</a></p>`;
      if (route.compare) liveCompare(text);
    },
    side: (r, key) => {
      if (key !== 'scoped') return;
      const box = li.querySelector('.live-answer');
      if (box) box.innerHTML = `${askWho('Claude', ', with edgewise-scoped, live')}<div class="msg-body"><p>${richText(r.sides.scoped.done.data.answer)}</p></div>`;
    },
    fail: (_r, why) => {
      if (CHAT.pending === li) CHAT.pending = null;
      if (CHAT.kind === 'live') CHAT.kind = null;
      li.innerHTML = askMissing(text).replace('<p class="runs-h">Or play a recorded run</p>', `<p class="msg-src live-no">No live model run just now: ${esc(why.charAt(0).toLowerCase() + why.slice(1))} The recorded runs below still play.</p>
    <p class="runs-h">Or play a recorded run</p>`);
      li.classList.add('msg-miss');
    },
  };
  liveSub(run, hooks);
  if (route.compare && !quiet) liveCompare(text);
  if (run.phase === 'done' || run.phase === 'run') hooks.start(run);
  if (run.sides.scoped.done) hooks.side(run, 'scoped');
}

// "Same question without Edgewise", live: the open side's steps in the chat as they arrive, its counters
// over the map, and the map lit by what its calls handed over. Not open, or stopped: the example run.
function liveWithout(id) {
  if (!liveMay(CMP.data.question) || !SKY.built) return false;
  const q = CMP.data.question;
  clearTimeout(CHAT.timer);
  writeSettle();
  askSettle();
  const log = $('#chat-log');
  log.insertAdjacentHTML('beforeend', `<li class="msg-q">${esc(q).replace(/\b([A-Z]{1,4}-\d+)/g, '<span class="nw">$1</span>')}<span class="fw-q-tag">without Edgewise</span></li><li class="msg-a msg-open">
    <p class="msg-who"><svg aria-hidden="true"><use href="#i-mark"/></svg><span>Without Edgewise<span class="faint">, the open link</span></span></p>
    <p class="fw-live"><span class="msg-wait"><i><b></b></i>Asking the live runner</span></p>
    <ol class="fw-steps"></ol>
    <div class="fw-end"></div></li>`);
  const el = log.lastElementChild, qli = el.previousElementSibling;
  CHAT.kind = 'without'; CHAT.pending = null; CHAT.text = q; CHAT.sug = id || CHAT.sug;
  SKY.fw = null;
  $('#chat-new').hidden = false;
  askScroll(qli);
  SKY.openSolo = SKY.openSolo || { ...SKY_SIDES[0], solo: true };
  soloSide(SKY.openSolo);
  $('#stage-title').textContent = 'The whole store, without Edgewise';
  if (matchMedia('(max-width: 900px)').matches) $('#sky').scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' });
  cancelAnimationFrame(SKY.raf);
  SKY.state = 'rest';
  const run = liveGet(q);
  LIVE.solo = true;
  LIVE.card = { el, live: el.querySelector('.fw-live'), steps: el.querySelector('.fw-steps'), end: el.querySelector('.fw-end'), n: -1, done: false };
  const hooks = {
    start: (r) => { if (LIVE.card && LIVE.card.el === el) { LIVE.card.live.innerHTML = `<span class="dot-live" aria-hidden="true"></span>Live run on <code>${esc(r.model)}</code>, in real time`; liveShow(r); } },
    fail: (_r, why) => {
      if (!LIVE.card || LIVE.card.el !== el) return;
      LIVE.solo = false; LIVE.card = null;
      el.remove(); qli.remove();
      askWithoutExample(id, why);
    },
  };
  liveSub(run, hooks);
  liveShow(run);
  if (run.phase === 'run' || run.phase === 'done') hooks.start(run);
  return true;
}
function liveCard(run, S) {
  const K = LIVE.card, X = S.open;
  liveMeter(X, run);
  const key = `${X.steps.length}|${!!X.fin}`;
  if (K.n !== key) {
    K.n = key;
    let html = '', n = 0;
    for (const x of X.steps) {
      if (x.kind === 'model') {
        n++;
        const what = x.calls && x.calls.length ? `Claude calls ${x.calls.map((c) => `<code class="fw-tool">${esc(c)}</code>`).join(' ')}` : 'Claude writes the answer';
        html += `<li class="on"><span class="fw-step-n">${n}</span><span class="fw-step-t">${what}<span class="fw-got"></span></span><span class="fw-step-k">${fmt(x.tokens_in)} tokens</span></li>`;
      } else if (html) {
        const got = `, back with ${counted(x.items || 0, 'item', 'items')}${x.private.length ? `, <em>${x.private.length} private</em>` : ''}`;
        html = html.replace(/<span class="fw-got">([\s\S]*?)<\/span>(?![\s\S]*fw-got)/, (_m, had) => `<span class="fw-got">${had}${got}</span>`);
      }
    }
    K.steps.innerHTML = html;
  }
  if (S.open.fin && S.scoped.fin && !K.done) {
    K.done = true;
    const R = S.open.fin, P = S.scoped.fin, priv = new Set((R.totals.private_ids || []).map(keyOf));
    const ids = (s) => richText(s, (k) => (priv.has(k) ? `<em>${k}</em>` : `<code class="id">${k}</code>`));
    const row = (title, T, cls) => `<tr class="${cls}"><th scope="row">${title}</th><td>${runSecs(T.ms)}</td><td>${fmt(T.tokens_in)}</td><td>${T.tool_calls}</td><td class="${T.private ? 'leak' : ''}">${T.private}</td></tr>`;
    const leak = R.totals.private ? `Claude was handed ${R.totals.private === 1 ? 'a private Leadership item' : `${fmt(R.totals.private)} private Leadership items`}${priv.size ? `: ${[...priv].join(', ')}` : ''}.` : '';
    K.end.innerHTML = `
      <div class="msg-body"><p>${ids(R.answer)}</p></div>
      ${leak ? `<p class="fw-leak">${esc(leak)}</p>` : ''}
      <table class="fw-table"><caption>Live run on ${esc(run.model)}</caption><thead><tr><td></td><th scope="col">Time</th><th scope="col">Tokens in</th><th scope="col">Tool calls</th><th scope="col">Private</th></tr></thead>
        <tbody>${row('With Edgewise', P.totals, 'is-scoped')}${row('Without Edgewise', R.totals, 'is-open')}</tbody></table>
      <p class="fw-diff">${cmpDiffLine({ totals: R.totals }, { totals: P.totals }).replace(/<\/?b>/g, '')}</p>
      <p class="msg-next"><a class="btn btn-small" href="#ask/compare"><svg aria-hidden="true"><use href="#i-compare"/></svg>Compare side by side</a></p>`;
    requestAnimationFrame(() => K.end.classList.add('on'));
  }
}
function liveMeter(X, run) {
  const m = $('#fw-meter');
  if (!m) return;
  const put = (k, v) => { const el = m.querySelector(`[data-fw=${k}]`); if (el.textContent !== v) el.textContent = v; };
  m.hidden = run.phase === 'check';
  m.dataset.side = 'open';
  put('title', 'Without Edgewise');
  put('label', 'Live run');
  put('ms', runSecs(X.clock * 1000));
  put('tin', fmt(X.tin));
  put('tout', fmt(X.tout));
  put('calls', String(X.calls));
  put('priv', String(X.priv.size));
  m.querySelector('[data-fw=priv]').classList.toggle('on', X.priv.size > 0);
}

/* Landing: the light stops at the fence. The sky draws in more evenly; then the lit stars
   nearest Leadership each send one link toward it. It grows, turns to the fence's red dashes, and halts at
   the fence's edge with a small ping and a bar. The fence's glow and its name arrive only as the first link
   touches it: the one glow, introduced as an event. About 8.5 s in all, then the sky is still. With reduced
   motion the landing shows the final frame. Hooks: landGen (when, probes), landBase (glow not baked),
   landTime and playLand (landEnd), paintLand (glow, reach, name). */
const LAND_FENCE = { gen: null };
function landEnd() { return LAND_FENCE.gen ? LAND_FENCE.gen.tail : LAND.END; }
function landFenceProbes({ N, deg, grp, far, X, Y, k, Z, when, segHits, fences, lead = 0 }) {
  const probes = [], marks = [], END = LAND.END - lead;   // the sky's own end: the light's lead taken off
  fences.forEach((F, fi) => {
    const { gcx, gcy, gR } = F, Rf = gR * 1.75, near = [], mine = [], most = fi === 0 ? 3 : 2;
    for (let i = 0; i < N; i++) if (deg[i] && grp[i] > 0 && far[i] < Infinity) { const d = Math.hypot(X[i] - gcx, Y[i] - gcy); if (d > Rf + 60 * k) near.push([d, i]); }
    near.sort((p, q) => p[0] - q[0]);
    for (const [d, i] of near) {
      if (mine.length === most || d > Rf * 4.6) break;
      const ang = Math.atan2(Y[i] - gcy, X[i] - gcx);
      if (mine.some((p) => Math.abs(Math.atan2(Math.sin(p.ang - ang), Math.cos(p.ang - ang))) < 0.55)) continue;
      const ux = (gcx - X[i]) / d, uy = (gcy - Y[i]) / d;
      // never across a fence's name, nor through the other fence
      if (Z.some((z, zi) => (zi === fi * 2 || Math.floor(zi / 2) !== fi) && segHits(X[i], Y[i], gcx - ux * Rf, gcy - uy * Rf, z))) continue;
      mine.push({ i, ang, x0: X[i], y0: Y[i], ux, uy, len: d - Rf, lit: when(far[i]) + LAND.GROW, col: F.col, fi });
    }
    // once the sky is mostly in (from 58% to 82% of the paced draw), as soon as its stars are lit; the secrets'
    // fence is met a beat after Leadership's, so the eye takes them one at a time
    const pStart = Math.min(LAND.END * 0.82 - lead, Math.max(LAND.END * 0.58 - lead, ...mine.map((p) => p.lit))) + fi * 0.32;
    mine.forEach((p, q) => { p.t0 = pStart + q * 0.14; p.t1 = p.t0 + 0.62; });
    probes.push(...mine);
    marks.push(mine.length ? mine[0].t1 : LAND.END * 0.76 - lead + fi * 0.32);
  });
  return { probes, fenceT: marks[0], marks, tail: Math.max(END, ...marks.map((m) => m + 1.25)) };
}
// each fence's glow, from nothing to its full strength over about 0.6 s, as the first link touches it
function landFenceGlow(st, g, t) {
  const M = LAND_FENCE.gen;
  if (!M || !st.glowParts) return;
  st.glowParts.forEach((P, fi) => {
    const fu = Math.max(0, Math.min(1, (t - M.marks[fi]) / 0.9));
    const fa = fu <= 0 ? 0 : ease(fu) * (1 + 0.45 * Math.sin(Math.PI * Math.min(1, fu * 1.15)));
    if (fa <= 0.004) return;
    g.save();
    g.globalCompositeOperation = 'lighter';
    g.globalAlpha = Math.min(1, fa);
    g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high';
    g.drawImage(P.small, P.x, P.y, P.w, P.h, P.x * P.q * st.dpr, P.y * P.q * st.dpr, P.w * P.q * st.dpr, P.h * P.q * st.dpr);
    g.restore();
  });
}
// the links that reach for a fence, and stop at it, in that fence's colour
function landFenceReach(st, g, t) {
  const M = LAND_FENCE.gen, C = SKY.c;
  if (!M) return;
  for (const p of M.probes) {
    const u = ease((t - p.t0) / (p.t1 - p.t0));
    if (u <= 0) continue;
    const solid = 0.5, L = p.len * u;
    g.lineCap = 'round';
    g.lineWidth = 1.05 * st.k;
    g.strokeStyle = rgba(C.region, 0.72);
    g.beginPath(); g.moveTo(p.x0, p.y0); g.lineTo(p.x0 + p.ux * Math.min(L, p.len * solid), p.y0 + p.uy * Math.min(L, p.len * solid)); g.stroke();
    if (L > p.len * solid) {
      g.save(); g.setLineDash([2 * st.k, 3 * st.k]); g.lineWidth = 1.2 * st.k; g.strokeStyle = rgba(p.col, 0.9);
      g.beginPath(); g.moveTo(p.x0 + p.ux * p.len * solid, p.y0 + p.uy * p.len * solid); g.lineTo(p.x0 + p.ux * L, p.y0 + p.uy * L); g.stroke(); g.restore();
    }
    const hx = p.x0 + p.ux * L, hy = p.y0 + p.uy * L;
    if (u < 1) { g.fillStyle = 'rgba(255,255,255,0.9)'; disc(g, hx, hy, 0.9 * st.k); continue; }
    const k2 = Math.max(0, Math.min(1, (t - p.t1) / 0.25)), bl = 6.5 * st.k * ease(k2);
    const ping = (t - p.t1) / 0.7;   // the touch: one ring off the fence, fading
    if (ping < 1) { g.strokeStyle = rgba(p.col, 0.75 * (1 - ping)); g.lineWidth = 1; ring(g, hx, hy, (3 + 16 * ease(ping)) * st.k); }
    g.strokeStyle = rgba(p.col, 0.95); g.lineWidth = 1.6 * st.k;
    g.beginPath(); g.moveTo(hx - p.uy * bl, hy + p.ux * bl); g.lineTo(hx + p.uy * bl, hy - p.ux * bl); g.stroke();
  }
}
// each fence's name, as its glow arrives
function landFenceName(st, g, t) {
  const M = LAND_FENCE.gen;
  if (!st.fences || !M) return;
  st.fences.forEach((b, fi) => {
    const f = ease((t - M.marks[fi] - 0.25) / 0.6);
    if (f <= 0) return;
    g.globalAlpha = f;
    drawTag(g, b, b.label, rgba(b.col, 0.78));
    g.globalAlpha = 1;
  });
}

/* Ask: the fence answers and the answer writes itself. Same data, same walk order, one
   shared cost clock: the empty cheap start of the walk passes quickly (walk 3.75 to 9.1 s),
   the fence flares on the map the moment the walk first meets it (even with the Fence layer off), and the
   answer's lines arrive in step with their routes. Hooks:
   skyWalk (curve), glowAlpha (meet), paintSky (ring), chatTick, sendQuestion, newChat. */
const WRITE = { writing: null, steps: [] };
// the moment the walk first meets the fence: a settled item with a link the fence keeps out
function fenceMeetAt(st) {
  const w = st.walk;
  if (!w) return -1;
  if (w.meet === undefined) {
    w.meet = -1;
    if (st.side.key === 'scoped') for (let k = 0; k < w.rows.length && w.meet < 0; k++) if (SKY.d.nb[w.rows[k][0]].some((v) => !SKY.d.inRegion[v])) w.meet = w.t[k];
    if (st.side.key === 'open' && st.side.solo) for (let k = 0; k < w.rows.length && w.meet < 0; k++) if (!SKY.d.inRegion[w.rows[k][0]]) w.meet = w.t[k];   // the without run on the map
  }
  return w.meet;
}
// the fence brightens as the walk meets it (a breath over its rest strength) and stays, dim, for the run
function fenceMeet(st, t) {
  if (SKY.state !== 'run' || !SKY.d) return 0;
  const m = fenceMeetAt(st);
  if (m < 0 || t < m) return 0;
  const u = Math.min(1, (t - m) / 1.1);
  return 0.62 * ease(u) + 0.55 * Math.sin(Math.PI * Math.min(1, u * 1.2)) * (1 - u * 0.4);
}
// the answer, written in step with the sky: it opens as the first route leaves the start item; each
// answer's line arrives as its route lands; the sources and the brief's count follow
function writeAnswer(t) {
  if (SKY.state !== 'run') return;
  const R = SKY.T.route[0];
  if (CHAT.pending && t >= R) {
    CHAT.pending.innerHTML = askBrief(sugOf(CHAT.sug));
    const el = WRITE.writing = CHAT.pending; CHAT.pending = null;
    const body = el.querySelector('.msg-body'), lis = [...body.querySelectorAll('li')], gap = routeGap(lis.length);
    const land = (n) => R + n * gap + 0.55, last = land(Math.max(0, lis.length - 1));
    WRITE.steps = [[body.children[0], R + 0.05], ...lis.map((li, n) => [li, land(n)]),
      [el.querySelector('.cites'), last + 0.12], [el.querySelector('.msg-foot'), last + 0.22], [el.querySelector('.msg-src'), last + 0.28],
      [el.querySelector('.ran'), last + 0.34], [el.querySelector('.msg-next'), last + 0.34]].filter(([e]) => e);
    for (const [e] of WRITE.steps) { e.style.opacity = '0'; e.style.animation = 'none'; }
    askScroll(el.previousElementSibling);
  }
  if (!WRITE.writing) return;
  let left = 0;
  for (const [e, at] of WRITE.steps) {
    const u = ease((t - at) / 0.38);
    e.style.opacity = String(u);
    e.style.transform = u < 1 ? `translateY(${(1 - u) * 6}px)` : '';
    if (u < 1) left++;
  }
  if (!left || t >= SKY.END) writeSettle();
}
// a run cut short (a new question, a new chat): whatever was being written is shown whole
function writeSettle() {
  for (const [e] of WRITE.steps) { e.style.opacity = ''; e.style.transform = ''; e.style.animation = ''; }
  WRITE.writing = null; WRITE.steps = [];
}

/* A change of page is one camera move, not a cut. Same-document View Transitions with the sky
   as a shared element. A plain swap where View Transitions are missing or
   motion is reduced, and never on the first paint. Hook: the first line of go(). */
const MOVE = { routed: false, inside: false };
const moveView = (h) => { h = h.replace(/^#/, ''); if (h === 'agents' || h === 'crew') return 'crew'; return /^app([/-][a-z]+)?$/.test(h) ? 'app' : h === 'ask' || h === 'ask/compare' || h === 'compare' || h === 'ask/how' ? 'ask' : h === 'how' ? 'how' : h === 'judges' ? 'judges' : h === 'settings' || h.startsWith('settings/') ? 'settings' : 'home'; };
function moveGo() {
  if (MOVE.inside) return false;
  const first = !MOVE.routed;
  MOVE.routed = true;
  if (first || moveView(location.hash) === route.view || !document.startViewTransition || reduced()) return false;
  const vt = document.startViewTransition(() => { MOVE.inside = true; try { go(); } finally { MOVE.inside = false; } });
  vt.ready.catch(() => {}); vt.updateCallbackDone.catch(() => {}); vt.finished.catch(() => {});   // a skipped transition is not an error
  return true;
}

window.addEventListener('hashchange', go);
buildSky();
buildChat();
buildLand();
buildRead();
buildCrawl();
connectBoot();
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


/* Ask plays recorded runs, and is honest about everything else ===================================
   The empty state lists the runs this page can play back. Each answer is the engine's own recorded
   output: the brief from edgewise compare (README), why and who-can-see from data/world.json. A
   question that matches none of them is told so, and gets the command that asks it for real.
   Hooks: sendQuestion, chatTick, newChat (first line each) and buildChat (last line). No top-level
   consts here, so the block works wherever it sits in the file. */
// Ask's suggestions: the one list that the empty state, the failure and no-live-service answers, the input’s
// placeholder, Connect's step 3 and Compare read (askRuns, askPlaceholder, askSuggested). It is
// data/suggestions.json (SUGGEST, inline): each question, its short label, the pattern a typed question
// must match to play it (match, case-insensitive), and its recorded run.
function askRuns() {
  return SUGGEST.suggestions.map((s) => ({ id: s.id, q: s.q, tag: s.label, match: s.match, run: s.run, map: s.map }));
}
function askSuggested(id) { return askRuns().find((r) => r.id === id) || askRuns()[0]; }
function askPlaceholder() { return askRuns()[0].q; }
// The input's placeholder is askPlaceholder, and sending with the input empty asks it in full (buildChat).
// Where the input is too narrow for it, it ends in an ellipsis after the last word that fits: a focused input
// draws no ellipsis of its own, and Ask opens with the input focused. Runs when the input changes size and
// when a web font arrives (askBuild).
function askFitPlaceholder() {
  const input = $('#sky-input'), q = askPlaceholder(), cs = getComputedStyle(input), px = (v) => parseFloat(v) || 0;
  // the text area: the used width (border-box, as every box here) less padding and border
  const room = px(cs.width) - px(cs.paddingLeft) - px(cs.paddingRight) - px(cs.borderLeftWidth) - px(cs.borderRightWidth);
  if (room <= 0) { input.placeholder = q; return; }   // not shown
  const ctx = document.createElement('canvas').getContext('2d');
  ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const words = q.split(' ');
  let text = q;
  while (words.length > 1 && ctx.measureText(text).width > room) {
    words.pop();
    text = `${words.join(' ').replace(/[\s,;:.?!]+$/, '')}…`;
  }
  input.placeholder = text;
}
function askWho(who = 'Edgewise', how = ', edgewise-scoped') { return `<p class="msg-who"><svg aria-hidden="true"><use href="#i-mark"/></svg><span>${esc(who)}<span class="faint">${esc(how)}</span></span></p>`; }
function askOp(cmd) { return `<p class="msg-who msg-who-op"><svg aria-hidden="true"><use href="#i-mark"/></svg><span>For you, the operator<span class="faint">, from <code>${esc(cmd)}</code></span></span></p>`; }
function askRunOf(text) {
  return askRuns().find((r) => { try { return new RegExp(r.match, 'i').test(text); } catch { return false; } }) || null;
}
function askRunsHtml(compact) {
  return `<ul class="runs${compact ? ' runs-compact' : ''}">${askRuns().map((r) => `
  <li><button class="run" type="button" data-run="${r.id}"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M9 6.8v10.4L17.2 12z" fill="currentColor"/></svg><span class="run-q">${esc(r.q).replace(/([A-Z]{1,4}-\d+)/g, '<span class="nw">$1</span>')}</span><span class="run-tag">${esc(r.tag)}</span></button></li>`).join('')}</ul>`;
}

// A suggestion's answer, and a way to see the same question without Edgewise.
function askBrief(s) {
  return answerHtml(s) +
    `<p class="msg-next"><button class="btn btn-small" type="button" data-without="${esc(s.id)}"><svg aria-hidden="true"><use href="#i-compare"/></svg>Same question without Edgewise</button></p>`;
}

// Anything else, in a build without the live service: no recorded run. Say so, and hand over the command that asks it.
function askMissing(text) {
  const q = text.replace(/^([A-Z])(?=[a-z])/, (c) => c.toLowerCase()).replace(/"/g, '\\"');
  const cmd = `claude -p "Using edgewise-scoped, ${q}" --allowedTools "mcp__edgewise-scoped"`;
  return `${askWho()}
    <div class="msg-body">
      <p>That one has no recorded run, and this build of the page does not ask the live service, so there is no brief for it here.</p>
      <p>Ask it from Claude Code, with Edgewise running on your machine:</p>
    </div>
    <div class="code-copy msg-code"><div class="code">${esc(cmd).replace(/(^|\s)(--?[A-Za-z][\w-]*)/gm, '$1<span class="nw">$2</span>')}</div><button class="copy-btn" type="button" data-copy="${esc(cmd)}">Copy</button></div>
    <p class="msg-next"><a class="btn btn-small" href="#settings">Set it up in four lines</a></p>${liveOn() ? liveGoHtml(text).replace(', with this brief and without it,', ', with Edgewise and without it,') : ''}
    <p class="runs-h">Or play a recorded run</p>
    ${askRunsHtml(true)}`;
}

function askScroll(el) {
  const log = $('#chat-log');
  if (el) log.scrollTop = Math.max(0, el.offsetTop - log.offsetTop - 12);
  else log.scrollTop = log.scrollHeight;
}

function askSettle() {
  if (!CHAT.pending) return;
  if (CHAT.kind === 'brief') { CHAT.pending = null; return; }   // its brief fills it when it comes
  const li = CHAT.pending, k = CHAT.kind;
  li.innerHTML = k === 'run' ? askBrief(sugOf(CHAT.sug)) : askMissing(CHAT.text);
  li.classList.toggle('msg-miss', !k);
  CHAT.pending = null;
  askScroll(li.previousElementSibling);
}

// The Fence layer, set through the Layers dropdown so the two stay in step (a question turns it off).
function askFenceLayer(on) {
  const cb = $('#sky-layers-pop input[value=fence]');
  if (cb && cb.checked !== on) { cb.checked = on; cb.dispatchEvent(new Event('change', { bubbles: true })); }
}

function askSend(text) {
  clearTimeout(CHAT.timer);
  askSettle();
  liveStop();
  briefHide();
  CMP.why = '';
  const run = askRunOf(text);
  $('#chat-empty').hidden = true;
  const log = $('#chat-log');
  const wait = run ? 'Searching the shared region' : briefOn() ? 'Relate is computing the brief' : 'Checking the recorded runs';
  log.insertAdjacentHTML('beforeend', `<li class="msg-q">${esc(text).replace(/\b([A-Z]{1,4}-\d+)/g, '<span class="nw">$1</span>')}</li><li class="msg-a">${askWho()}<div class="msg-body"><span class="msg-wait"><i><b></b></i>${wait}</span></div></li>`);
  CHAT.pending = log.lastElementChild;
  CHAT.kind = run ? 'run' : null;
  CHAT.sug = run ? run.id : null;
  CHAT.text = text;
  SKY.cmpOnly = false;
  $('#chat-new').hidden = false;
  askScroll();
  askFenceLayer(false);
  if (run) { sugUse(run.id); askSky(text); if (route.compare) liveCompare(text); return; }
  restSky();
  if (briefOn()) { CHAT.kind = 'brief'; briefAsk(text, CHAT.pending); return; }
  if (liveMay(text)) { liveTyped(text, CHAT.pending); return; }
  CHAT.timer = setTimeout(askSettle, reduced() ? 0 : 700);
}


function askNew() {
  clearTimeout(CHAT.timer);
  liveStop();
  briefHide();
  BRF.cur = null;
  CMP.why = '';
  CHAT.pending = null;
  $$('#chat-log > li:not(#chat-empty)').forEach((li) => li.remove());
  $('#chat-empty').hidden = false;
  $('#chat-new').hidden = true;
  askFenceLayer(false);
  sugUse(askRuns()[0].id);   // nothing asked in this chat: Compare holds the first suggestion's run again
  restSky();
  $('#sky-input').focus({ preventScroll: true });
}

function askBuild() {
  const empty = $('#chat-empty');
  empty.querySelector('p').textContent = 'Ask what your agent would ask. Edgewise answers from the agents’ shared region with a few linked lines, and the map shows where they came from.';
  empty.insertAdjacentHTML('beforeend', `<p class="runs-h">Recorded model runs, ready to play</p>${askRunsHtml(false)}`);
  svcShow();   // the header dot and the note under the input
  askFitPlaceholder();
  new ResizeObserver(askFitPlaceholder).observe($('#sky-input'));   // again whenever the input is shown or resized,
  if (document.fonts) document.fonts.addEventListener('loadingdone', askFitPlaceholder);   // and once Inter arrives
  $('#chat-log').addEventListener('click', (e) => {
    // buttons only: a click inside a brief's "How Relate answered it" (a <details>) toggles it and asks nothing
    const b = e.target.closest('button[data-run]');
    if (b) { sendQuestion(askSuggested(b.dataset.run).q); return; }
    const g = e.target.closest('button[data-live]');   // Run it live
    if (g) { liveGo(g); return; }
    const k = e.target.closest('button[data-ask]');   // a closest match's key, or Ask again
    if (k) sendQuestion(k.dataset.ask);
  });
}

/* Live briefs: any question, computed by Edgewise on Relate, no model ========================================
   With LIVE_API set (the build's LIVE_URL), a question that matches no recorded run goes to the live service:
   GET /api/brief?q= (~/status/handoff/HOSTED-to-SITE.md). It computes both sides' briefs for that question,
   deterministically, with no model: the scoped side from the agents' shared region, the open side from the
   whole store. The chat shows the scoped side; Compare shows both, side by side; each sky lights the items
   its brief holds. "How Edgewise and Relate answered it" lists the region graph Edgewise loaded from Relate
   once and reuses, the walk over it in memory, and the Cypher Relate ran for the question, and the page checks
   the digest of each statement listed against the ledger receipt itself (crypto.subtle). No answer within 4 s, a network error, or a 500,
   503 or 504 is asked once more, with a longer wait (BRF.RETRY, Retry-After honoured within it), and the chat
   says so while it waits. If that fails too, or on a 429 or 403, the chat shows the nearest recorded brief
   (data/recorded-briefs.json, real answers of the same service, site/tools/export_recorded.py), labelled
   Recorded with its date and its question, never as live. A 400 or 414 is one plain line and the recorded
   runs. LIVE_API empty: nothing here runs and nothing is asked.
   Hooks: askSend, askNew, askSettle, askBuild (the clicks), skyFrame (paintBrief, briefPanes), cmpBuild,
   showHow, liveHide, liveCompare's fail. State: BRF (section 8). */
function briefOn() { return !!LIVE_API; }   // a function, so askBuild can ask it before this block runs

/* The hosted service's state (SVC, section 8): what Ask's header dot and the note under the input say, so
   neither claims a live brief while the service sleeps. One GET /api/live/health when #ask is first shown
   (hook: go()), with the briefs' 4 s abort, never polled and never sent without LIVE_API; the health check
   only fills in a state nothing else has taught yet. Then each brief teaches it (svcLearn, from briefAsk): a
   live brief sets up, a 503 warming sets starting, no answer, a network error, busy, timeout or failed sets
   down, and a later live brief sets up again. These are function declarations: askBuild and go() call them
   before this block runs. */
function svcAsk() {
  if (SVC.asked || !briefOn()) return;
  SVC.asked = true;
  const ctrl = new AbortController(), stop = setTimeout(() => ctrl.abort(), BRF.TIMEOUT);
  fetch(`${LIVE_API}/api/live/health`, { signal: ctrl.signal, cache: 'no-store', credentials: 'omit' })
    .then((res) => res.json().catch(() => null).then((d) => (res.ok && d && d.ok === true && d.ready === true ? 'up'
      : d && (d.ready === false || (d.error && d.error.code === 'warming')) ? 'starting' : 'down')))
    .catch(() => 'down')
    .then((s) => { clearTimeout(stop); if (SVC.state === 'unknown') svcSet(s); });
}
// t0: when the question was asked. An older question's late answer never overrides what a newer one taught.
function svcLearn(r, t0) {
  const s = r.data ? 'up' : r.code === 'warming' ? 'starting'
    : ['no_answer', 'network', 'busy', 'timeout', 'failed'].includes(r.code) ? 'down' : null;
  if (!s || t0 < SVC.t) return;
  SVC.t = t0;
  svcSet(s);
}
function svcSet(s) {
  if (SVC.state === s) return;
  SVC.state = s;
  svcShow();
}
function svcShow() {
  const s = briefOn() ? SVC.state : 'off', dot = $('#svc-dot');
  dot.dataset.svc = s;
  dot.setAttribute('aria-label', SVC.says[s]);
  dot.title = SVC.says[s];
  $('.chat-note').textContent = askNote(s);
}
// The note under the input, in each state.
function askNote(s) {
  const run = liveOn() ? ' A live model run starts only when you press Run it live.' : '';
  if (s === 'off') {
    return liveOn()
      ? 'Plays back recorded model runs. Anything else gets the exact command to ask it yourself, and a live model run when you press Run it live.'
      : 'Plays back recorded model runs. Anything else gets the exact command to ask it yourself.';
  }
  if (s === 'down') return `The hosted service is not answering just now, so a typed question gets the nearest recorded brief, labelled Recorded. The three recorded runs play Claude’s recorded answer.${run}`;
  if (s === 'starting') return `The hosted service is starting up, so a typed question may take a few seconds or get the nearest recorded brief, labelled Recorded. The three recorded runs play Claude’s recorded answer.${run}`;
  // still checking: claim neither a live brief nor a sleeping service until the health check or a brief says which
  if (s === 'unknown') return `Any question gets a brief, computed by Edgewise on Relate with no model: live if the hosted service answers, else recorded. The three recorded runs play Claude’s recorded answer.${run}`;
  return `Any question gets a live brief, computed by Edgewise on Relate with no model. The three recorded runs also play Claude’s recorded answer.${run}`;
}
// One plain line per way a brief can fail to come back: the contract's codes, and no answer at all.
const BRIEF_WHY = {
  network: () => 'The live service could not be reached, so there is no brief this time.',
  no_answer: () => 'The live service did not answer within 4 seconds, so there is no brief this time.',
  rate_limited: (s) => `Too many questions from your address this minute. Ask again in ${s || 60} s.`,
  warming: () => 'The live service is just starting. Ask again in a few seconds.',
  busy: () => 'The live service has too many questions waiting. Ask again in a moment.',
  timeout: () => 'The brief took over 2 seconds. Ask again: it finishes in the background, so the next ask is quick.',
  bad_question: () => 'The live service takes questions of 3 to 300 characters of plain text.',
  origin_refused: () => 'The live service does not answer this page’s address.',
  too_large: () => 'That question is too long to send.',
  failed: () => 'The live service could not compute this brief.',
};
const BRIEF_AGAIN = new Set(['network', 'no_answer', 'rate_limited', 'warming', 'busy', 'timeout', 'failed']);
// Asked once more, with the longer wait: what the chat says meanwhile.
const BRIEF_RETRY = {
  no_answer: (s) => `No answer in 4 seconds. The live service may be starting up, so this asks once more and waits up to ${s} seconds.`,
  network: (s) => `The live service could not be reached. It may be starting up, so this asks once more within ${s} seconds.`,
  warming: (s) => `The live service is starting up. This asks once more within ${s} seconds.`,
  busy: (s) => `The live service is busy just now. This asks once more within ${s} seconds.`,
  timeout: (s) => `The brief took over 2 seconds. It finishes in the background, so this asks once more within ${s} seconds.`,
  failed: (s) => `The live service could not compute this brief. This asks once more within ${s} seconds.`,
};
// No live brief after all: the line above the nearest recorded brief.
const BRIEF_REC = {
  network: () => 'The hosted service could not be reached, so here is the nearest recorded brief instead.',
  no_answer: () => 'The hosted service did not answer, so here is the nearest recorded brief instead.',
  rate_limited: (s) => `Too many questions from your address this minute, so here is the nearest recorded brief. Ask again in ${s || 60} s.`,
  warming: () => 'The hosted service is starting up, so here is the nearest recorded brief instead.',
  busy: () => 'The hosted service is busy, so here is the nearest recorded brief instead.',
  timeout: () => 'The brief took too long, so here is the nearest recorded brief instead.',
  origin_refused: () => 'The hosted service does not answer this page’s address, so here is the nearest recorded brief instead.',
  failed: () => 'The hosted service could not compute this brief, so here is the nearest recorded brief instead.',
};
const BRIEF_STATUS = { 400: 'bad_question', 403: 'origin_refused', 414: 'too_large', 429: 'rate_limited', 503: 'busy', 504: 'timeout' };

// The contract's shape, checked before anything of it is drawn.
function briefValid(d) {
  return !!d && d.format === 'edgewise-brief/1' && typeof d.run === 'string' && !!d.sides && ['scoped', 'open'].every((k) => {
    const s = d.sides[k];
    return !!s && typeof s.brief === 'string' && Array.isArray(s.items) && Array.isArray(s.links) && Array.isArray(s.cypher)
      && !!s.counts && Number.isFinite(s.counts.items) && s.items.every((x) => x && typeof x.key === 'string');
  });
}
const briefNorm = (q) => String(q).replace(/\s+/g, ' ').trim();
// the contract's plain text: 3 to 300 characters, no control or format characters
const briefPlain = (q) => q.length >= 3 && q.length <= 300 && !/[\p{Cc}\p{Cf}]/u.test(q);

// GET the brief, `ms` at most for the whole answer. { data } or { code, wait }; never throws, logs nothing.
async function briefFetch(q, ms = BRF.TIMEOUT) {
  const ctrl = new AbortController(), stop = setTimeout(() => ctrl.abort(), ms);
  try {
    const res = await fetch(`${LIVE_API}/api/brief?q=${encodeURIComponent(q)}`, { signal: ctrl.signal, cache: 'no-store', credentials: 'omit' });
    let body = null;
    try { body = await res.json(); } catch { body = null; }
    if (res.ok) return briefValid(body) ? { data: body } : { code: 'failed' };
    const said = body && body.error && typeof body.error.code === 'string' ? body.error.code : '';
    const code = Object.hasOwn(BRIEF_WHY, said) ? said : BRIEF_STATUS[res.status] || 'failed';
    const wait = Math.round(Number((body && body.retry_after) || res.headers.get('Retry-After')) || 0);
    return { code, wait: Math.max(0, Math.min(3600, wait)) };
  } catch {
    return { code: ctrl.signal.aborted ? 'no_answer' : 'network' };
  } finally {
    clearTimeout(stop);
  }
}

// A question with no recorded run: ask the live service. A brief already in this page is shown again at once.
function briefAsk(text, li) {
  const q = briefNorm(text), key = liveKey(q);
  const ask = { key, q, li, t0: performance.now(), ms: 0, data: null, again: false };
  BRF.cur = ask;
  const held = BRF.held.get(key);
  if (held) { ask.data = held; ask.again = true; briefDone(ask); return; }
  if (!briefPlain(q)) { briefFail(ask, { code: 'bad_question' }); return; }
  briefFetch(q).then((r) => {
    if (r.code === 'warming') svcLearn(r, ask.t0);   // starting up: the note says so while the retry waits
    return r.data || !Object.hasOwn(BRIEF_RETRY, r.code) ? r : briefRetry(ask, r);
  }).then((r) => {
    ask.ms = performance.now() - ask.t0;
    svcLearn(r, ask.t0);
    if (r.data) { ask.data = r.data; BRF.held.set(key, r.data); briefDone(ask); } else briefFail(ask, r);
  });
}

// The first ask failed the way a sleeping or starting service fails: say so, and ask once more within
// BRF.RETRY, after its Retry-After (or a short pause, when it failed at once), with a quiet countdown.
async function briefRetry(ask, first) {
  const li = ask.li, body = li.querySelector('.msg-body');
  if (!li.isConnected || !body) return first;
  const end = performance.now() + BRF.RETRY;
  const pause = first.wait ? Math.min(first.wait * 1000, BRF.RETRY - 4000) : first.code === 'no_answer' ? 0 : 1500;
  body.innerHTML = `<p class="msg-wait lb-retry" data-code="${esc(first.code)}"><i><b></b></i><span>${esc(BRIEF_RETRY[first.code](BRF.RETRY / 1000))} <span class="lb-count num" aria-hidden="true"></span></span></p>`;
  const count = body.querySelector('.lb-count');
  const tick = () => { count.textContent = `${Math.max(0, Math.ceil((end - performance.now()) / 1000))} s`; };
  tick();
  const every = setInterval(tick, 250);
  try {
    if (pause > 0) await new Promise((res) => setTimeout(res, pause));
    if (!li.isConnected) return first;
    return await briefFetch(ask.q, Math.max(1000, end - performance.now()));
  } finally {
    clearInterval(every);
  }
}

// The recorded briefs, fetched once (and again later, if that failed): { at, list } or null.
function briefRecorded() {
  if (!BRF.rec) {
    BRF.rec = fetch('data/recorded-briefs.json', { credentials: 'omit' })
      .then((res) => (res.ok ? res.json() : null))
      .then((f) => (f && f.format === 'edgewise-recorded-briefs/1' && Array.isArray(f.briefs)
        ? { at: f.recorded_at, list: f.briefs.filter((b) => b && typeof b.q === 'string' && briefValid(b.brief)) } : null))
      .catch(() => null)
      .then((got) => { if (!got || !got.list.length) BRF.rec = null; return got && got.list.length ? got : null; });
  }
  return BRF.rec;
}
// The nearest recorded brief to a question: one that holds a key the question names (in its own question or
// in either side's items) wins, one whose question names it first; then the most words in common with its
// question; with nothing in common, the first (README's question). `missing`: keys no recording holds.
const briefKeys = (t) => [...String(t).matchAll(/\b([A-Za-z]{2,4})-(\d{1,5})\b/g)].map((m) => `${m[1].toUpperCase()}-${m[2]}`);
const BRIEF_STOP = new Set('a an the is are was were be been of to in on for and or not what which who whom whose why how does do did it its this that these those with by from at as me my you your about any all there here can'.split(' '));
const briefWords = (t) => new Set((String(t).toLowerCase().match(/[a-z0-9]+/g) || []).filter((w) => w.length > 1 && !BRIEF_STOP.has(w)).map((w) => (w.length > 4 ? w.replace(/(ing|ed|es|s)$/, '') : w)));
function briefNearest(list, q) {
  const keys = [...new Set(briefKeys(q))], words = briefWords(q);
  const holds = (b, k) => briefKeys(b.q).includes(k) || ['scoped', 'open'].some((x) => b.brief.sides[x].items.some((it) => it.key === k));
  let best = list[0], top = 0;
  for (const b of list) {
    const asked = briefKeys(b.q);
    let common = 0;
    for (const w of briefWords(b.q)) if (words.has(w)) common++;
    const score = keys.filter((k) => holds(b, k)).length * 1e6 + keys.filter((k) => asked.includes(k)).length * 1e3 + common;
    if (score > top) { top = score; best = b; }
  }
  return { b: best, missing: keys.filter((k) => !list.some((b) => holds(b, k))) };
}

function briefDone(ask) {
  const li = ask.li;
  if (!li.isConnected) return;   // a new chat came first
  if (CHAT.pending === li) CHAT.pending = null;
  li.classList.remove('msg-miss');
  li.classList.add('msg-brief');
  li.innerHTML = briefChatHtml(ask);
  if (BRF.cur === ask) {
    BRF.view = ask; BRF.built = null;
    briefPulse();
    askScroll(li.previousElementSibling);
  }
  briefCheck(ask);
  if (liveOn()) li.insertAdjacentHTML('beforeend', liveGoHtml(ask.q));   // a live model run only on a click
}
// No live brief: the nearest recorded one, where one helps and the file is in; else one plain line.
function briefFail(ask, r) {
  if (!ask.li.isConnected) return;
  if (!Object.hasOwn(BRIEF_REC, r.code)) { briefFailLine(ask, r); return; }
  briefRecorded().then((f) => { if (f) briefRecShow(ask, r, f); else briefFailLine(ask, r); });
}
function briefRecShow(ask, r, f) {
  const li = ask.li;
  if (!li.isConnected) return;
  if (CHAT.pending === li) CHAT.pending = null;
  const { b, missing } = briefNearest(f.list, ask.q);
  const shown = { key: ask.key, q: ask.q, li, t0: ask.t0, ms: 0, data: b.brief, again: true,
    rec: { q: b.q, at: b.brief.at || f.at, receipt: b.receipt, code: r.code, wait: r.wait, missing } };
  li.classList.remove('msg-miss');
  li.classList.add('msg-brief', 'msg-rec');
  li.innerHTML = briefChatHtml(shown) + `${BRIEF_AGAIN.has(r.code) ? `
    <p class="msg-next"><button class="btn btn-small" type="button" data-ask="${esc(ask.q)}">Ask again</button></p>` : ''}
    <p class="runs-h">Or play a recorded model run</p>
    ${askRunsHtml(true)}`;
  if (BRF.cur === ask) {
    BRF.cur = shown; BRF.view = shown; BRF.built = null;
    briefPulse();
    askScroll(li.previousElementSibling);
  }
  briefCheck(shown);   // no Run it live here: the model runner sleeps on the same machine as the service
}
function briefFailLine(ask, r) {
  const li = ask.li;
  if (!li.isConnected) return;
  if (CHAT.pending === li) CHAT.pending = null;
  li.classList.add('msg-miss');
  const again = BRIEF_AGAIN.has(r.code);
  li.innerHTML = `${askWho('Edgewise', ', live brief')}
    <p class="lb-why" data-code="${esc(r.code)}">${esc(BRIEF_WHY[r.code](r.wait))}</p>${again ? `
    <p class="msg-next"><button class="btn btn-small" type="button" data-ask="${esc(ask.q)}">Ask again</button></p>` : ''}
    <p class="runs-h">Or play a recorded model run</p>
    ${askRunsHtml(true)}`;
}

// The live brief leaves the panes and skies: Compare holds the example run again.
function briefHide() {
  const had = !!BRF.view;
  BRF.view = null;
  cancelAnimationFrame(BRF.raf); BRF.raf = 0;
  if (!had) return;
  if (BRF.built) { BRF.built = null; briefChrome(false); }
  if (!LIVE.view) { cmpReset(); cmpBuild(); }
  if (SKY.d && SKY.d.index && SKY.run) describeSky();
  skyRepaint();
}

// When it was computed, readably, in UTC: "Dec 10, 01:02:03 UTC".
function briefAt(at) {
  const t = new Date(at);
  if (!at || !Number.isFinite(t.getTime())) return 'an earlier ask';
  return `${t.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })}, ${t.toISOString().slice(11, 19)} UTC`;
}
function briefLabel(ask) {
  if (ask.rec) return `Recorded by Edgewise on Relate at ${briefAt(ask.rec.at)}. No model.`;
  return ask.data.computed === 'live' && !ask.again ? 'Computed just now by Edgewise on Relate. No model.' : `Computed by Edgewise on Relate at ${briefAt(ask.data.at)}. No model.`;
}
// The mark before a brief's label: the live dot, or the word Recorded.
const briefMark = (ask) => (ask.rec ? '<span class="lb-rec-tag" aria-hidden="true">Recorded</span>' : '<span class="dot-live" aria-hidden="true"></span>');   // the label after it says Recorded
const briefMs = (x) => (Number.isFinite(x) ? fmt(Math.round(x)) : '?');
const briefItemKey = (it) => (it.label === 'Doc' ? String(it.key).split('/').pop() : String(it.key));
// A side's items, keys first, private ones marked, with the rule that keeps each one out.
function briefItemsHtml(side, cls) {
  return `<ul class="${cls}">${side.items.map((it) => `
    <li class="${it.label === 'Doc' ? 'li-doc' : ''}${it.private ? ' priv' : ''}"><code>${esc(briefItemKey(it))}</code><span>${esc(it.title)}${it.private ? ' <i class="lb-p">private</i>' : ''}${it.private && it.why_not ? `<small>${esc(it.why_not)}</small>` : ''}</span></li>`).join('')}</ul>`;
}
// The chains of links, as the brief gives them: A -TYPE-> B, private ends marked.
function briefChainsHtml(side, label) {
  if (!side.links.length) return '';
  const by = new Map(side.items.map((it) => [it.id, it]));
  const end = (id) => { const it = by.get(id); const k = it ? briefItemKey(it) : shortKey(id); return it && it.private ? `<em>${esc(k)}</em>` : esc(k); };
  const priv = (id) => !!(by.get(id) && by.get(id).private);
  return `<div class="cites lb-chains"><span class="cite-label">${esc(label)}</span>${side.links.map(([a, t, b]) =>
    `<span class="cite${priv(a) || priv(b) ? ' priv' : ''}">${end(a)} -${esc(t)}-&gt; ${end(b)}</span>`).join('')}</div>`;
}
// The brief text exactly as the agent gets it.
function briefRawHtml(side) {
  return `<details class="lb-raw"><summary>The brief as the agent gets it, ${fmt(side.counts.chars || side.brief.length)} characters</summary><div class="code">${esc(side.brief)}</div></details>`;
}

// The chat's answer: the scoped side, which is what an agent on the shared link is handed.
function briefChatHtml(ask) {
  const d = ask.data, s = d.sides.scoped, c = s.counts;
  const closest = (d.closest || []).slice(0, 3);
  const miss = d.named === false ? `
      <p class="lb-miss">No item named; closest match:</p>${closest.length ? `
      <div class="lb-keys">${closest.map((x) => `<button class="lb-key" type="button" data-ask="${esc(x.key)}" aria-label="Ask about ${esc(x.key)}"><code>${esc(x.key)}</code><span>${esc(x.title)}</span></button>`).join('')}</div>
      <p class="lb-hint">Choose a key to ask about it. The brief below starts from the closest match.</p>` : `
      <p class="lb-hint">The shared region holds nothing close to it. Try a key, such as QRY-49.</p>`}` : '';
  const empty = s.items.length ? '' : `
      <p class="lb-hint">Relate found nothing in the shared region for this question.</p>${askRunsHtml(true)}`;
  const server = `${briefMs(d.timing && d.timing.total_ms)} ms on the server`;
  const when = ask.rec || ask.again ? server : `${server}, ${briefMs(ask.ms)} ms to your screen`;
  const rec = ask.rec, gone = rec ? rec.missing : [];
  const why = rec ? `
    <p class="lb-why" data-code="${esc(rec.code)}">${esc(BRIEF_REC[rec.code](rec.wait))}</p>${gone.length ? `
    <p class="lb-hint lb-gone">No recorded brief holds ${gone.map((k) => `<code>${esc(k)}</code>`).join(', ')}.</p>` : ''}` : '';
  return `${askWho('Edgewise', rec ? ', recorded brief from edgewise-scoped' : ', live brief from edgewise-scoped')}${why}
    <p class="lb-label${rec ? ' is-rec' : ''}">${briefMark(ask)}<span><b>${esc(briefLabel(ask))}</b> <span class="lb-when">${esc(when)}</span></span></p>${rec ? `
    <p class="lb-for">Recorded for the question <q>${esc(rec.q)}</q></p>` : ''}${miss}
    <div class="msg-body lb-body">${s.items.length ? briefItemsHtml(s, 'lb-items') : ''}${empty}</div>
    ${briefChainsHtml(s, 'Links')}
    <p class="msg-foot"><span>Brief: <b>${fmt(c.items)} item${c.items === 1 ? '' : 's'}</b></span><span><b${c.private ? '' : ' class="zero"'}>${fmt(c.private || 0)} private</b></span><span><b>~${fmt(c.tokens_estimate || 0)} tokens</b></span><span><b>${briefMs(s.ms)} ms</b> by Edgewise on Relate</span><span>from the shared region</span></p>
    ${briefRawHtml(s)}
    <p class="msg-next"${route.compare ? ' hidden' : ''}><a class="btn btn-small" href="#ask/compare"><svg aria-hidden="true"><use href="#i-compare"/></svg>Scoped against open in Compare</a></p>
    ${briefRanHtml(d, 'scoped', true)}`;
}

// Cypher, keywords marked, on escaped text (a statement is fixed code, never the visitor's words).
const CY_KW = /\b(OPTIONAL MATCH|MATCH|WHERE|RETURN|WITH|UNWIND|ORDER BY|LIMIT|SKIP|DISTINCT|AND|OR|NOT|AS|IN|CALL|YIELD|CASE|WHEN|THEN|ELSE|END|IS NULL|IS NOT NULL)\b/g;
const cyHtml = (s) => esc(s).replace(CY_KW, '<span class="k">$1</span>').replace(/\$[A-Za-z_]\w*/g, '<span class="s">$&</span>');
// "How Edgewise and Relate answered it" for a live brief, each step as it ran (runner/brief.py): the region;
// the region graph Edgewise loaded from Relate once, when the service started, and every question reuses (its
// statements listed); Edgewise's walk over that graph in memory, with the items it visited; every statement
// Relate ran for this question on that side, in order, with the database that ran it; and the ledger receipt,
// each listed statement's digest checked here.
const CY_ON = { store: 'on the store file', 'region index': 'on the region index, an in-memory Relate database of the region’s items' };
const briefCyHtml = (list, tag) => `<ol class="ran-cy">${list.map((c, n) => `
          <li><span class="cy-n">${esc(c.n ?? n + 1)}</span><div class="code ran-code">${cyHtml(c.statement)}</div>${c.on ? `<span class="cy-on">${esc(CY_ON[c.on] || c.on)}</span>` : ''}<span class="cy-d" data-${tag}="${n}"></span></li>`).join('')}</ol>`;
const briefN = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many}`;
function briefLoadHtml(s) {
  const l = s.load;
  if (!l) return '';
  const held = `${briefN(l.items, 'item', 'items')} and ${briefN(l.links, 'link', 'links')}`;
  const took = Number.isFinite(l.ms) ? `, in ${fmt(l.ms)} ms` : '';
  const n = l.cypher.length;
  const ran = n ? ` Relate ran ${briefN(n, 'statement', 'statements')} for it: the region’s links, joined to the region through <code>SEES</code>, then what names each item, one statement per kind.` : '';
  const head = l.in_question
    ? `Edgewise loaded it again while it answered this question: ${held}. The statements that loaded it are among this question’s own, below.`
    : !l.reused
      ? `Edgewise loaded it for this question at ${esc(briefAt(l.at))}${took}: ${held}, held in memory.${ran}`
      : `Edgewise loaded it once, ${l.startup ? 'when the service started' : 'for an earlier question'} at ${esc(briefAt(l.at))}${took}: ${held}, held in memory.${ran} Every question since reuses it, so Relate ran none of ${n === 1 ? 'it' : 'them'} again for this one.`;
  return `<li><div><b>The region graph, from Relate.</b> ${head}${n ? briefCyHtml(l.cypher, 'l') : ''}</div></li>`;
}
function briefWalkHtml(s) {
  if (!('walk' in s)) return '';
  const w = s.walk;
  return `<li><div><b>The walk, in Edgewise.</b> ${w
    ? `Edgewise walked that graph in memory for this question. It visited ${briefN(w.visited, 'item', 'items')} and read ${w.visited === 1 ? 'its' : 'their'} ${briefN(w.links, 'link', 'links')}.`
    : 'Edgewise walked that graph in memory for this question. The graph was loaded during the question, so the items it visited were not counted.'}</div></li>`;
}
function briefRanHtml(d, key, chat) {
  const s = d.sides[key], other = d.sides[key === 'scoped' ? 'open' : 'scoped'];
  const region = key === 'scoped'
    ? `the agents’ shared region, ${fmt(s.region_items)} items. Leadership is not one of them.`
    : `the whole store, ${fmt(s.region_items)} items.`;
  return `<details class="ran lb-ran" data-run="${esc(d.run)}" data-side="${key}"${chat ? ' open' : ''}>
    <summary><span>How Edgewise and Relate answered it</span><span class="ran-check" data-check>Checking the ledger</span></summary>
    <ol class="ran-steps">
      <li><div><b>The region.</b> <code>${esc(s.region)}</code>: ${region}</div></li>${briefLoadHtml(s)}${briefWalkHtml(s)}
      <li><div><b>The Cypher for this question, in order.</b> ${briefN(s.cypher.length, 'statement', 'statements')} Relate ran for this question on this side, as the code sent ${s.cypher.length === 1 ? 'it' : 'them'}. Parameters are named; their values are not shown.${chat ? ` The open side ran ${fmt(other.cypher.length)} on <code>${esc(other.region)}</code>, listed in Compare.` : ''}
        ${briefCyHtml(s.cypher, 'd')}</div></li>
      <li><div><b>The receipt.</b> <span data-receipt>The ledger keeps a receipt of this run, with a digest of each statement listed here and no question text.</span></div></li>
    </ol>
  </details>`;
}

// Fetch the run's receipt and check every statement's digest (sha256, first 16 hex) here, in the browser.
async function briefDigest(text) {
  const b = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('').slice(0, 16);
}
async function briefCheck(ask) {
  const d = ask.data;
  let res = BRF.checks.get(d.run);
  if (!res) {
    res = { state: 'fail' };
    try {
      if (!/^\/api\/brief\/runs\/[A-Za-z0-9_-]{1,80}$/.test(String(d.ledger))) throw new Error('ledger');
      if (!(window.crypto && crypto.subtle)) { res.state = 'nocrypto'; throw new Error('crypto'); }
      let r = ask.rec ? ask.rec.receipt : null;   // a recorded brief: the receipt recorded with it, never the live ledger
      if (!ask.rec) {
        const ctrl = new AbortController(), stop = setTimeout(() => ctrl.abort(), BRF.TIMEOUT);
        try {
          const got = await fetch(`${LIVE_API}${d.ledger}`, { signal: ctrl.signal, cache: 'no-store', credentials: 'omit' });
          r = got.ok ? await got.json() : null;
        } finally { clearTimeout(stop); }
      }
      if (!r || r.run !== d.run || !r.scoped || !r.open) throw new Error('receipt');
      const sides = {};
      let all = true;
      for (const key of ['scoped', 'open']) {
        // Each list the panel shows (the load's statements, then the question's) against the receipt's own list.
        const side = d.sides[key], lists = {};
        let same = r[key].region === side.region;
        for (const [tag, got, kept] of [['l', (side.load && side.load.cypher) || [], r[key].load], ['d', side.cypher, r[key].cypher]]) {
          const mine = await Promise.all(got.map((c) => briefDigest(String(c.statement))));
          const theirs = Array.isArray(kept) ? kept : [];
          const ok = mine.map((x, n) => x === theirs[n]);
          same = same && ok.every(Boolean) && mine.length === theirs.length;
          lists[tag] = { mine, ok };
        }
        all = all && same;
        sides[key] = { lists, same };
      }
      res = { state: all ? 'ok' : 'differ', seq: r.seq, hash: String(r.hash || '').slice(0, 16), reached: r.scoped.reached, sides, rec: !!ask.rec };
      BRF.checks.set(d.run, res);
    } catch { /* shown as not checked */ }
  }
  briefCheckShow(d.run, res);
}
// Write a check into every "How Edgewise and Relate answered it" of that run: the chat's and Compare's.
function briefCheckShow(run, res) {
  for (const det of $$('.lb-ran')) {
    if (det.dataset.run !== run) continue;
    const key = det.dataset.side, side = res.sides && res.sides[key];
    const badge = det.querySelector('[data-check]'), rec = det.querySelector('[data-receipt]');
    badge.className = `ran-check ${res.state === 'ok' ? 'ok' : res.state === 'differ' ? 'bad' : ''}`;
    if (side) {
      const oks = [...side.lists.l.ok, ...side.lists.d.ok], n = oks.filter(Boolean).length;
      const whose = res.rec ? 'recorded receipt' : 'ledger receipt';
      badge.textContent = side.same ? `matches ${whose} #${res.seq}` : `does not match ${whose} #${res.seq}`;
      badge.className = `ran-check ${side.same ? 'ok' : 'bad'}`;
      rec.innerHTML = `${res.rec ? 'The ledger receipt kept when this was recorded' : 'Ledger receipt'} <b>#${esc(res.seq)}</b>, hash <code>${esc(res.hash)}</code>. Each statement’s digest (sha256, first 16 hex) was computed in your browser: <b>${n} of ${oks.length}</b> match the receipt${key === 'scoped' ? `, and the receipt counts <b>${esc(res.reached)}</b> items reached outside the region` : ''}.`;
      det.querySelectorAll('[data-d], [data-l]').forEach((el) => {
        const list = side.lists['l' in el.dataset ? 'l' : 'd'], k = +(el.dataset.l ?? el.dataset.d), ok = list.ok[k];
        el.className = `cy-d ${ok ? 'ok' : 'bad'}`;
        el.textContent = list.mine[k] || '';
        el.title = ok ? 'This digest matches the ledger receipt' : 'This digest does not match the ledger receipt';
      });
    } else {
      badge.textContent = res.state === 'nocrypto' ? 'not checked in this browser' : 'ledger receipt not checked';
      rec.textContent = res.state === 'nocrypto'
        ? 'This browser cannot compute the digests here, so the receipt was not checked.'
        : 'The ledger receipt could not be fetched just now, so the digests were not checked.';
    }
  }
}

// The skies light up as the brief lands: each item in turn, then they hold still.
function briefPulse() {
  BRF.t0 = performance.now();
  cancelAnimationFrame(BRF.raf);
  const tick = () => {
    BRF.raf = 0;
    if (!BRF.view) return;
    skyRepaint();
    if (!reduced() && performance.now() - BRF.t0 < 1400 && route.view === 'ask') BRF.raf = requestAnimationFrame(tick);
  };
  tick();
}
// A sky under a live brief: the items its side holds, private ones in the fence's red, and the links between them.
function paintBrief(st) {
  if (!st.base) return;
  const d = SKY.d, C = SKY.c, g = st.ctx, F = SKY.facts, side = BRF.view.data.sides[st.side.key];
  if (!d.index) { paintSky(st, 0); return; }   // the world is not in yet: the stars alone
  liveHead(st, 'brief');
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.drawImage(st.base, 0, 0);
  drawGlow(st, g, glowAlpha(st));
  g.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
  st.placed = [];
  const meter = st.side.solo && $('#fw-meter');
  if (meter && !meter.hidden) {
    const m = meter.getBoundingClientRect(), o = st.box.getBoundingClientRect();
    st.placed.push({ x: m.left - o.left - 4, y: m.top - o.top - 4, w: m.width + 8, h: m.height + 8 });
  }
  const labels = [];
  const label = (prio, ...args) => labels.push([prio, () => skyLabel(st, g, ...args)]);
  const age = reduced() ? 9 : (performance.now() - BRF.t0) / 1000;
  const idx = side.items.map((it) => [it, d.index.get(it.id)]).filter(([, i]) => i !== undefined);
  const at = new Map(idx.map(([it], n) => [it.id, Math.min(0.6, n * 0.045)]));
  const shown = (id) => age >= (at.get(id) ?? 0);
  g.lineWidth = 1.1 * st.k;
  for (const [a, , b] of side.links) {
    const i = d.index.get(a), j = d.index.get(b);
    if (i === undefined || j === undefined || !shown(a) || !shown(b)) continue;
    g.strokeStyle = !d.inRegion[i] || !d.inRegion[j] ? rgba(C.priv, 0.8) : rgba(C.walk, 0.75);
    g.beginPath(); g.moveTo(st.X[i], st.Y[i]); g.lineTo(st.X[j], st.Y[j]); g.stroke();
  }
  let privN = 0, named = 0;
  idx.forEach(([it, i], n) => {
    const t = age - at.get(it.id);
    if (t < 0) return;
    const priv = !!it.private || !d.inRegion[i], first = n === 0, col = priv ? C.priv : first ? C.route : C.ink;
    const x = st.X[i], y = st.Y[i];
    if (priv) privN++;
    g.fillStyle = col;
    disc(g, x, y, starR(st, i) + (first ? 2.2 : 1.4) * st.k);
    g.strokeStyle = rgba(col, 0.55); g.lineWidth = 1;
    ring(g, x, y, starR(st, i) + 4.5 * st.k);
    if (t < 0.7) { g.strokeStyle = rgba(col, 0.85 * (1 - t / 0.7)); g.lineWidth = 1.2; ring(g, x, y, 3 + 14 * ease(t / 0.7) * st.k); }
    const k = briefItemKey(it).replace(/\.md$/, '');
    if (priv) label(0, `${k} private`, [[x + 8, y - 7, 'left'], [x - 8, y - 7, 'right'], [x, y + 18, 'center']], C.priv, 600, true);
    else if (first) label(1, k, [[x + 9, y - 7, 'left'], [x - 9, y - 7, 'right'], [x, y + 18, 'center']], C.route, 600, true);
    else if (named++ < 6) label(2, k, [[x + 9, y + 4, 'left'], [x - 9, y + 4, 'right'], [x, y + 16, 'center']], rgba(C.ink, 0.8), 500, true);
  });
  const area = st.areas && st.areas.find((x) => x.glow);
  if (area && F) {
    area.lines = privN ? ['Leadership  in this brief', `${fmt(privN)} private item${privN === 1 ? '' : 's'}`] : [FENCE_LABEL];
    fenceFit(st, area);
  }
  areaLabels(st, g);
  labels.sort((x, y) => x[0] - y[0]).forEach(([, draw]) => draw());
  const show = (key, html, on) => {
    if (st.shown[key] === html) return;
    st.shown[key] = html;
    st.dd[key].innerHTML = html;
    st.dd[key].classList.toggle('on', !!on);
  };
  const p = side.counts.private || 0;
  show('visited', `${fmt(side.counts.items)}<small>${side.counts.items === 1 ? 'item' : 'items'}</small>`);
  show('priv', F ? `${fmt(p)}<small> of ${fmt(F.fenceN)}</small>` : fmt(p), p > 0);
  show('route', fmt(side.links.length), side.links.length > 0);
}

// Compare under a live brief: the question, the label, the difference in one line, and per side a card with
// the brief's own numbers, its items, its links and how Relate answered it.
function briefChrome(on) {
  const lede = $('#stage-how .how-lede');
  if (lede) {
    if (!lede.dataset.was) lede.dataset.was = lede.textContent;
    lede.textContent = on
      ? 'The same question, asked both ways, computed by Edgewise on Relate with no model: the brief the agents’ shared region hands over, and the brief the whole store would. The maps under the cards light each brief’s items.'
      : lede.dataset.was;
  }
  for (const st of SKY.panels) {
    if (st.side.solo) continue;
    const sub = st.el.querySelector('.sky-sub');
    if (!sub) continue;
    const s = on && BRF.view.data.sides[st.side.key];
    sub.textContent = !on ? st.side.sub : st.side.key === 'scoped'
      ? `Edgewise’s brief from the agents’ shared region (${s.scope}): ${fmt(s.region_items)} items, never Leadership`
      : `The same question’s brief from the whole store (${s.scope}): ${fmt(s.region_items)} items`;
  }
  if (!on) { if (SKY.d && SKY.d.index && SKY.run) describeSky(); return; }   // the note and the skies' labels again
  for (const st of SKY.panels) {
    const s = BRF.view.data.sides[st.side.key];
    st.box.setAttribute('aria-label', `The ${st.side.key} brief’s ${fmt(s.counts.items)} items, drawn on ${st.side.key === 'scoped' ? 'the agents’ shared region' : 'the whole store'}, ${fmt(s.counts.private || 0)} of them private.`);
  }
  const note = $('#sky-note');
  if (note) {
    const d = BRF.view.data;
    note.textContent = `Both briefs come from one ${BRF.view.rec ? `request to the same service, run locally and recorded at ${briefAt(BRF.view.rec.at)}` : 'request to the live service'}. Relate ran each side’s Cypher on the same store: the scoped side inside region ${d.sides.scoped.region} (${fmt(d.sides.scoped.region_items)} items), the open side over ${d.sides.open.region} (${fmt(d.sides.open.region_items)} items). Private means an item of the open side that the scoped region does not hold. Tokens are the brief’s characters divided by 4, rounded up.`;
  }
}
function briefDiffLine(d) {
  const s = d.sides.scoped.counts, o = d.sides.open.counts;
  // the side whose brief holds private items is named first (in every real answer, the open side), then the other
  const leak = (key, c, other, otherName) => {
    const keys = d.sides[key].items.filter((x) => x.private).map(briefItemKey);
    return `${key === 'open' ? 'Without' : 'With'} Edgewise, the brief hands over <b>${counted(c.private, 'private Leadership item', 'private Leadership items')}</b>${keys.length ? ` (${esc(keys.join(', '))})` : ''}. ${otherName}, ${other.private ? counted(other.private, 'private item', 'private items') : 'none'}. `;
  };
  const lead = o.private ? leak('open', o, s, 'With Edgewise') : s.private ? leak('scoped', s, o, 'Without Edgewise')
    : 'Neither brief holds a private item for this question. ';
  const size = (c) => `${counted(c.items, 'item', 'items')}, ~${counted(c.tokens_estimate || 0, 'token', 'tokens').replace(/^no /, '0 ')}`;
  return lead + (size(s) === size(o) ? `Each brief: <b>${size(s)}</b>.` : `With Edgewise: <b>${size(s)}</b>. Without: <b>${size(o)}</b>.`);
}
function briefPanes() {
  const ask = BRF.view;
  if (!ask || !SKY.built || LIVE.view) return;
  if (BRF.built === ask && $('#cmp-strip')) return;
  cmpReset();
  BRF.built = ask;
  const d = ask.data;
  $('#sky-panels').insertAdjacentHTML('beforebegin', `
          <div class="cmp-strip live done brief${ask.rec ? ' is-rec' : ''}" id="cmp-strip">
            <p class="cmp-q">${esc(d.question)}</p>
            <div class="cmp-slot">
              <p class="cmp-label">${briefMark(ask)}<b>${esc(briefLabel(ask))}</b> ${ask.rec ? 'Recorded for the question above. One request' : 'One request'}, both sides: the brief each link would attach, and each side’s time, Edgewise on Relate.</p>
              <p class="cmp-diff on" id="cmp-diff">${briefDiffLine(d)}</p>
            </div>
          </div>`);
  for (const st of SKY.panels) {
    if (st.side.solo) continue;
    const s = d.sides[st.side.key], p = s.counts.private || 0, el = st.el.querySelector('.cr');
    el.classList.remove('rest');
    el.innerHTML = `
        <dl class="cr-lead">
          <div><dt>Private items in the brief</dt><dd data-m="priv"${p ? ' class="on"' : ''}>${fmt(p)}</dd></div>
          <div><dt>Tokens, estimated</dt><dd data-m="tin">${fmt(s.counts.tokens_estimate || 0)}</dd></div>
        </dl>
        <dl class="cr-meter">
          <div><dt>Items</dt><dd>${fmt(s.counts.items)}</dd></div>
          <div><dt>Links</dt><dd>${fmt(s.links.length)}</dd></div>
          <div><dt>Time, Edgewise on Relate</dt><dd data-m="time" class="on">${briefMs(s.ms)}<small> ms</small></dd></div>
        </dl>
        ${s.items.length ? briefItemsHtml(s, 'br-items') : '<p class="cr-est">This side’s brief holds no item for this question.</p>'}
        ${briefChainsHtml(s, 'Links')}
        ${briefRanHtml(d, st.side.key, false)}`;
  }
  briefChrome(true);
  const res = BRF.checks.get(d.run);
  if (res) briefCheckShow(d.run, res);
}

/* Question history: the questions asked in this browser, newest first. They are kept in localStorage
   only, and nothing is sent anywhere; every read and write is guarded, and with storage off the list
   lasts as long as the page. Choosing one opens it again in a new chat, its answer and walk replayed.
   The button sits beside the plus and shows once there is something to list. */
function histRead() {
  try {
    const v = JSON.parse(localStorage.getItem(HIST.KEY) || '[]');
    if (Array.isArray(v)) HIST.list = v.filter((x) => x && typeof x.q === 'string' && x.q.trim() && Number.isFinite(x.at)).slice(0, HIST.MAX);
  } catch { /* storage off or unreadable: the page's own list */ }
  return HIST.list;
}
function histWrite(list) {
  HIST.list = list;
  try {
    if (list.length) localStorage.setItem(HIST.KEY, JSON.stringify(list));
    else localStorage.removeItem(HIST.KEY);
  } catch { /* storage off or full: kept for this page only */ }
  histSync();
}
function histAdd(text) {
  const q = text.trim();
  if (q) histWrite([{ q, at: Date.now() }, ...histRead().filter((x) => x.q !== q)].slice(0, HIST.MAX));
}
function histWhen(at) {
  const s = (Date.now() - at) / 1000;
  if (s < 60) return 'Just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(at).toLocaleDateString('en', { month: 'short', day: 'numeric' });
}
function histOpen(open, focusFirst) {
  const pop = $('#chat-hist-pop'), btn = $('#chat-hist');
  if (!pop || pop.hidden === !open) return;
  if (open) $('#chat-hist-list').innerHTML = histRead().map((x) => `<li><button type="button" data-q="${esc(x.q)}"><span class="hq">${esc(x.q)}</span><span class="ht">${histWhen(x.at)}</span></button></li>`).join('');
  pop.hidden = !open;
  btn.setAttribute('aria-expanded', String(open));
  if (open && focusFirst) $('#chat-hist-list button').focus();
}
function histSync() {
  const none = !histRead().length;
  $('#chat-hist').hidden = none;
  if (none) histOpen(false);
}
function histBoot() {
  const btn = $('#chat-hist'), pop = $('#chat-hist-pop');
  btn.addEventListener('click', () => histOpen(pop.hidden, false));
  btn.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown') { e.preventDefault(); histOpen(true, true); } });
  pop.addEventListener('click', (e) => {
    const b = e.target.closest('[data-q]');
    if (b) { const text = b.dataset.q; newChat(); sendQuestion(text, true); return; }
    if (e.target.closest('#chat-hist-clear')) { histWrite([]); $('#sky-input').focus({ preventScroll: true }); }
  });
  pop.addEventListener('keydown', (e) => {
    const items = $$('button', pop), k = items.indexOf(document.activeElement);
    const to = { ArrowDown: k + 1, ArrowUp: k - 1, Home: 0, End: items.length - 1 }[e.key];
    if (to !== undefined && k >= 0) { e.preventDefault(); items[(to + items.length) % items.length].focus(); }
  });
  document.addEventListener('click', (e) => { if (!pop.hidden && !e.target.closest('.chat-tools')) histOpen(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !pop.hidden) { histOpen(false); btn.focus(); } });
  pop.addEventListener('focusout', (e) => { if (!pop.hidden && e.relatedTarget && !e.relatedTarget.closest('.chat-tools')) histOpen(false); });
  histSync();
}

/* Connect (#settings): Try it yourself, three numbered steps (run Edgewise, add it to your agent with one
   dropdown of the README's and docs/setup.md's lines for each way, ask and check), then the agents table
   and the store. renderSettings writes the cards; connectStage shows them one at a time; connectBoot (once,
   at boot) wires the dropdown. */
function connectClients() {
  const base = DEMO.base;
  // With the live service in the build, each way in Claude Code starts with the hosted scoped link, nothing to
  // install: the README's "Try it in your own agent" lines (hostedLines). Then "Or" the way on your machine.
  const or = (t) => (LIVE_API ? `Or ${t}` : t[0].toUpperCase() + t.slice(1));
  return [
    { id: 'http', name: 'Claude Code, as a tool',
      what: 'Your agent calls Edgewise’s tools when it needs the graph. On the bench, the brief as a tool answered 55 of 60 at 1,916 input tokens per question.',
      hosted: 'Nothing to install: add the hosted scoped link, then ask it one question.',
      then: or('add the two links of your local <code>edgewise demo</code> while it runs:'),
      code: `claude mcp add --transport http edgewise-scoped ${base}/mcp/scoped\nclaude mcp add --transport http edgewise-open ${base}/mcp/open`,
      after: '<code>claude mcp list</code> shows what is added.' },
    { id: 'hook', name: 'Claude Code, brief in the prompt',
      what: 'Edgewise adds the brief to each prompt before the model starts, so a question about the graph is answered in one turn with no tools. The fewest tokens: 56 of 60 at 401 input tokens per question.',
      hosted: 'Nothing to install: the hosted scoped link hands Claude Code the same brief, as a tool. Add it, then ask it one question.',
      then: or('run the hook on your machine, from the repository folder after step 1:'),
      code: 'edgewise grant issue --agent claude-code --scope bench/v2/scope-crew.toml --store data/demo-v2.rl --brief --ttl 30d\necho \'{"prompt": "What fixes QRY-49?"}\' | edgewise brief-hook --store data/demo-v2.rl --grant .edgewise/grants/claude-code.v2-crew.world-v2-seed-7-scale-1.token',
      after: 'The second line prints the evidence the model would get. Then add the same <code>brief-hook</code> command as a <code>UserPromptSubmit</code> hook in <code>.claude/settings.json</code> (<a href="https://github.com/1manideep/edgewise/blob/main/docs/setup.md#the-brief-with-the-prompt-the-claude-code-hook">the exact lines</a>). It adds nothing unless the prompt names an item, such as QRY-49.' },
    { id: 'stdio', name: 'Claude Code, over stdio',
      what: 'Claude Code starts Edgewise itself, one server per grant.',
      hosted: 'Nothing to install: add the hosted scoped link over HTTP, then ask it one question.',
      then: or('run it on your machine, from the repository folder with the environment active:'),
      code: 'claude mcp add edgewise-scoped-stdio -- "$(which edgewise)" serve --home "$PWD/.edgewise" --store "$PWD/data/demo-v2.rl" --grant "$PWD/.edgewise/grants/demo-scoped.v2-crew.world-v2-seed-7-scale-1.token"',
      after: '<code>edgewise demo</code> made the grant; it lasts 8 hours, and running the demo again renews it.' },
    // With the live service in the build, the hosted scoped link (deploy/gcp/README.md) is the address to paste
    LIVE_API ? { id: 'app', name: 'Claude desktop or claude.ai',
      what: 'These call custom connectors from Anthropic’s side, so <code>127.0.0.1</code> will not do. The hosted scoped link is on the internet already, with nothing to install:',
      code: `${LIVE_API}/mcp/scoped`, shown: urlHtml(`${LIVE_API}/mcp/scoped`),
      steps: ['In Claude, open <b>Settings</b>, then <b>Connectors</b>, and choose <b>Add custom connector</b>.', 'Name it <code>edgewise-scoped</code> and paste the address above.'],
      after: 'For your own store, serve Edgewise at an address the internet can reach. <code style="white-space:nowrap">edgewise host --store &lt;store&gt;</code> serves a store read only the way the demo does, with a rate limit per address.' }
    : { id: 'app', name: 'Claude desktop or claude.ai',
      what: 'These call custom connectors from Anthropic’s side, so <code>127.0.0.1</code> will not do: serve Edgewise at an address the internet can reach first.',
      steps: ['In Claude, open <b>Settings</b>, then <b>Connectors</b>, and choose <b>Add custom connector</b>.', 'Name it <code>edgewise-scoped</code> and paste the public address of the scoped link, ending in <code>/mcp/scoped</code>.'],
      after: '<code>edgewise host --store &lt;store&gt;</code> serves a store read only the way the demo does, with a rate limit per address.' },
  ];
}
// A command, escaped, with each flag and each item key (QRY-134) kept on one line when the command wraps, and
// each address breaking only after a slash of its path
function codeHtml(text) {
  return esc(text).replace(/(^|\s)(--?[A-Za-z][\w-]*)/gm, '$1<span class="nw">$2</span>')
    .replace(/\b([A-Z]{2,4}-\d+)\b/g, '<span class="nw">$1</span>')
    .replace(/https?:\/\/[^\s<]+/g, (u) => u.replace(/([^/:])\//g, '$1/<wbr>'));
}
// An address, escaped, that may wrap after a slash of its path, so a narrow box breaks it there and not inside a word
function urlHtml(url) { return esc(url).replace(/([^/:])\//g, '$1/<wbr>'); }
function codeCopy(text, shown = codeHtml(text)) { return `<div class="code-copy"><div class="code">${shown}</div><button class="copy-btn" type="button" data-copy="${esc(text)}">Copy</button></div>`; }

/* Try it yourself (#set-try), Connect's first card: the demo's data to download and open in Relate, and the
   README's four setup lines. Three parts that know nothing of Connect, styled by their own .try-* rules:
   - tryFile(f): a file to download, with its size, its SHA-256 (copyable) and the download button;
   - tryLines(lines, label): commands, a copy icon a line (named for screen readers), and Copy all when
     there is more than one, each command laid out by tryCode;
   - tryCard(): the card, from DEMO_FILE, SETUP_LINES and REPO.
   Without the download (DEMO_FILE.ok false, see build.sh) the card is the setup alone, with no button. */
function tryFile(f) {
  const mb = `${(f.bytes / 1e6).toFixed(1)} MB`;
  return `<div class="try-file">
    <svg class="try-file-i" aria-hidden="true"><use href="#i-store"/></svg>
    <div class="try-file-id"><b class="try-file-name">${esc(f.name)}</b><span class="try-file-meta">${mb}, one Relate file</span></div>
    <a class="btn btn-sky-primary try-get" href="${esc(f.url)}" download="${esc(f.name)}" aria-label="Download ${esc(f.name)}, ${mb}">Download</a>
    <div class="try-sum"><span class="try-sum-k">SHA-256</span><code>${esc(f.sha256)}</code><button class="copy-btn" type="button" data-copy="${esc(f.sha256)}" aria-label="Copy the SHA-256">Copy</button></div>
  </div>`;
}
// a command for a line: its flags never break, a link breaks only after a slash, and each "&& ..." keeps
// to one line when it can, so a long line breaks before its "&&"
function tryCode(line) {
  const [first, ...rest] = codeHtml(line).split(' &amp;&amp; ');
  return [first, ...rest.map((x) => `<span class="seg">&amp;&amp; ${x}</span>`)].join(' ');
}
function tryLines(lines, label) {
  const n = lines.length;
  return `<div class="try-lines" role="group" aria-label="${esc(label)}" data-n="${n}">
    <ol>${lines.map((l, k) => `<li class="try-line"><code>${tryCode(l)}</code><button class="copy-btn copy-i" type="button" data-copy="${esc(l)}" aria-label="${n > 1 ? `Copy line ${k + 1}` : 'Copy'}"><svg aria-hidden="true"><use href="#i-copy"/></svg><svg aria-hidden="true"><use href="#i-check"/></svg></button></li>`).join('')}</ol>
    ${n > 1 ? `<button class="copy-btn try-all" type="button" data-copy="${esc(lines.join('\n'))}" aria-label="Copy all ${n} lines">Copy all</button>` : ''}
  </div>`;
}
function tryCard() {
  const f = DEMO_FILE, ok = f.ok, graph = `an invented company’s work graph, ${fmt(f.items)} items and ${fmt(f.links)} links`;
  // why the file is bigger per item than the million-item file in How it works (206 MB, before vectors):
  // docs/specs/bench-v2.md (a 384-dimension vector for every text). A build's size, 30 MB, or 11 MB after
  // relate clone: README.md, Where the data lives (Relate 1.6.0's build of world v2)
  const holds = 'Besides the graph, the file holds a 384-dimension vector for every text, the indexes and every region.';
  const million = 'The million-item file in How it works is 206 MB before vectors.';
  const data = `<div class="try-col">
        <h3 class="try-h">The data</h3>
        ${tryFile(f)}
        <p class="try-note">${holds} Relate 1.6.0 built it and compacted it with <code>relate clone</code>. ${million}</p>
        <p class="try-note">Open it read only with Relate 1.6.0 (1.5.0 cannot read it):</p>
        ${tryLines([`relate serve -d ${f.name} --read-only`], 'Open it in Relate')}
        <p class="try-note">To check the download, <code>shasum -a 256 ${esc(f.name)}</code> prints the SHA-256 above.</p>
      </div>`;
  return `<section class="set-card try" id="set-try" aria-labelledby="set-try-h">
      <div class="set-card-head">
        <h2 class="h2" id="set-try-h">Try it yourself</h2>
        <p>${ok ? `Everything the demo runs on is one Relate file: ${graph}. Nothing in it is real. Download it, open it in Relate, or set up Edgewise and let it read the file the way your agents will.`
          : `Set up Edgewise from the repository. The demo builds ${graph}, on your machine; nothing in it is real.`}</p>
      </div>
      <div class="try-cols${ok ? '' : ' try-solo'}">
      ${ok ? data : ''}
      <div class="try-col">
        <h3 class="try-h">Edgewise</h3>
        <p class="try-note">You need git and <a href="https://docs.astral.sh/uv/getting-started/installation/">uv</a>.</p>
        ${tryLines(SETUP_LINES, 'Set up Edgewise')}
        <p class="try-note">${ok ? `Downloaded the file? Move it to <code>data/${esc(f.name)}</code> in the clone first, and the demo starts at once. Without it, the last line downloads the same world, prebuilt and compacted (47&nbsp;MB), and refuses it unless its SHA-256 and its graph digest match the ones the repository records.`
          : `The last line downloads the world, prebuilt and compacted (11&nbsp;MB), as <code>data/${esc(f.name)}</code>, and refuses it unless its SHA-256 and its graph digest match the ones the repository records. If either check fails, it builds the world on your machine instead.`}</p>
        <p class="try-note">The code: <a class="try-repo" href="${REPO}">${REPO.replace('https://', '')}</a></p>
      </div>
      </div>
    </section>`;
}


function connectBoot() {
  document.addEventListener('change', (e) => {
    if (e.target.id !== 'cn-client') return;
    CN.client = e.target.value;
    $$('.client-panel').forEach((p) => { p.hidden = p.dataset.client !== CN.client; });
  });
}

/* Connect shows one card at a time on a page that stays still. The view is one screen tall: the site's
   header, the step menu, the title and the sky never move, and only the card in the deck changes. The cards
   share one place, the stage (#cn-stage), which clips them, so a change is a slide inside it: the card in
   view rises out at the top while the next rises in one gap behind it, so their text never overlaps; going
   back runs the other way. One gesture moves one card:
   - trackpad (cnWheel, cnScrub): the deck follows the fingers like a carousel. The card in view rises and
     the next one rises in behind it, one gap apart; let go past 30% of the way (or with a flick) and the
     next card finishes coming in, otherwise both settle back. One gesture moves at most one card: trackpad
     momentum stops at the next card. A gesture is a run of wheel events with no pause over 200 ms.
   - a mouse wheel's click (a first step of 60 px or more) moves one card at once, as does any wheel under
     reduced motion; a fast spin of the wheel moves one card, never several.
   - touch (cnTouch*): the card follows the finger; a swipe of 48 px, or a quick flick, moves it.
   - keys (cnKey): the arrows, Page Up and Down, Space and Shift+Space, Home and End.
   - the step menu and #settings/<card> (connectJump), and Tab into a hidden card's control (focusin).
   A card taller than the stage scrolls inside itself first, with a fade on the side where more is hidden. A
   gesture that scrolled the card never also changes it, so the next card comes with the next gesture at the
   card's foot. Past the first or the last card a gesture gives a small nudge that settles back. Under
   reduced motion every change is instant. The left menu and a rail of marks show which card is in view. */
function connectStage(keep) {
  const main = $('#settings .set-main'), cards = main ? $$(':scope > .set-card', main) : [];
  if (cards.length < 2) return;
  const deck = document.createElement('div');
  deck.className = 'cn-deck';
  deck.innerHTML = `<p class="sr" id="cn-now" aria-live="polite"></p><div class="cn-stage" id="cn-stage"></div><div class="cn-marks" aria-hidden="true">${cards.map((c, k) =>
    `<i${c.classList.contains('set-step') ? '' : ' class="cn-aside"'}${k && c.classList.contains('set-step') !== cards[k - 1].classList.contains('set-step') ? ' data-gap' : ''}></i>`).join('')}</div>`;
  cards[0].before(deck);
  const stage = deck.querySelector('#cn-stage');
  cards.forEach((c) => {
    stage.append(c); c.dataset.cn = 'off'; c.tabIndex = -1;
    c.addEventListener('scroll', () => cnFade(c), { passive: true });
  });
  CN.anims = []; CN.out = null; CN.until = 0; CN.at = -1; CN.t = null;
  cnShow(Math.max(0, keep ? cards.findIndex((c) => c.id === keep) : 0), { instant: true });
  if (CN.ro) CN.ro.disconnect();
  CN.ro = new ResizeObserver(() => cnCards().forEach(cnFade));
  cards.forEach((c) => CN.ro.observe(c));
  if (!CN.bound) {
    CN.bound = true;
    const view = $('#view-settings');
    view.addEventListener('wheel', cnWheel, { passive: false });
    view.addEventListener('touchstart', cnTouchStart, { passive: true });
    view.addEventListener('touchmove', cnTouchMove, { passive: false });
    view.addEventListener('touchend', cnTouchEnd);
    view.addEventListener('touchcancel', cnTouchEnd);
    document.addEventListener('keydown', cnKey);
    document.addEventListener('focusin', (e) => {
      const card = e.target.closest && e.target.closest('#cn-stage > .set-card');
      if (card && card.dataset.cn !== 'on' && cnLive()) cnShow(cnCards().indexOf(card), { keep: true });
    });
  }
}
function cnCards() { return $$('#cn-stage > .set-card'); }
function cnLive() { const v = $('#view-settings'); return v && !v.hidden && $('#cn-stage'); }
// How far the card can still scroll toward dir (1 down, -1 up). Up to 16 px is only the card's own padding
// (20 to 30 px), so a card that much taller than the deck counts as fitting: no fade, no extra gesture.
function cnRoom(c, dir) { return !c ? 0 : dir > 0 ? c.scrollHeight - c.clientHeight - c.scrollTop : c.scrollTop; }
function cnScrolls(c, dir) { return !!c && c.scrollHeight - c.clientHeight > CN.slack && cnRoom(c, dir) > 1; }
function cnFade(c) {
  const tall = c.scrollHeight - c.clientHeight > CN.slack;
  c.classList.toggle('cn-up', tall && cnRoom(c, -1) > 2);
  c.classList.toggle('cn-down', tall && cnRoom(c, 1) > 2);
}
// End a slide or nudge still running, at its end.
function cnSettle() {
  if (CN.s) {   // a scrub cut short (a key, the menu, a finger): both cards go back to where they were
    const s = CN.s;
    CN.s = null; clearTimeout(s.timer);
    s.from.style.transform = '';
    if (s.to) { s.to.style.transform = ''; if (s.to.dataset.cn === 'out') s.to.dataset.cn = 'off'; }
  }
  CN.anims.forEach((a) => a.cancel());
  if (CN.out && CN.out.dataset.cn === 'out') CN.out.dataset.cn = 'off';
  CN.anims = []; CN.out = null; CN.until = 0;
}
function cnPlay(anims, ms) { CN.anims = anims; CN.until = performance.now() + ms; }
// Show card k. o.instant: no slide; o.keep: leave its scroll where it is (focus put it there);
// o.off: where the card in view starts from (a finger may have moved it).
function cnShow(k, o = {}) {
  const cards = cnCards(), to = cards[k], i = CN.at, from = cards[i];
  if (!to) return;
  cnSettle();
  if (k === i) return;
  const dir = k > i ? 1 : -1, off = o.off || 0;
  if (!o.keep) to.scrollTop = dir > 0 || !from ? 0 : to.scrollHeight;   // back from above: at its foot
  CN.at = k;
  cards.forEach((c, j) => { c.dataset.cn = j === k ? 'on' : 'off'; c.style.transform = ''; });
  if (from && from.contains(document.activeElement)) to.focus({ preventScroll: true });
  cnFade(to);
  $$('.cn-marks i').forEach((m, j) => m.classList.toggle('on', j === k));
  $('#cn-now').textContent = `${to.querySelector('h2').textContent}, card ${k + 1} of ${cards.length}`;
  const nav = $('#settings .set-nav');
  $$('[data-jump]', nav).forEach((x) => { if (x.dataset.jump === to.id) x.setAttribute('aria-current', 'true'); else x.removeAttribute('aria-current'); });
  const cur = $('[aria-current=true]', nav);   // phones: the menu is one row; keep the card's name in it
  if (cur && nav.scrollWidth > nav.clientWidth + 1) nav.scrollTo({ left: cur.offsetLeft - (nav.clientWidth - cur.offsetWidth) / 2, behavior: o.instant || reduced() ? 'instant' : 'smooth' });
  if (o.instant || !from || reduced()) return;
  // one strip: the incoming card waits one gap past the outgoing one, and both travel the same way
  from.dataset.cn = 'out'; CN.out = from;
  const gap = parseFloat(getComputedStyle($('#settings .set-main')).rowGap) || 24;
  const d = (dir > 0 ? from.offsetHeight : to.offsetHeight) + gap;
  const ms = Math.round(Math.min(780, 460 + d * 0.3));
  const a1 = from.animate([{ transform: `translateY(${off}px)` }, { transform: `translateY(${off - dir * d}px)` }], { duration: ms, easing: CN.ease, fill: 'forwards' });
  const a2 = to.animate([{ transform: `translateY(${off + dir * d}px)` }, { transform: 'none' }], { duration: ms, easing: CN.ease });
  cnPlay([a1, a2], ms);
  a2.finished.then(() => { if (CN.out === from) cnSettle(); }, () => {});
}
// One card on in dir; past either end, the card in view gives a little and settles (from off, for touch).
function cnStep(dir, off = 0) {
  const k = CN.at + dir;
  if (k >= 0 && k < cnCards().length) { cnShow(k, { off }); return; }
  const c = cnCards()[CN.at];
  cnSettle();
  if (!c) return;
  c.style.transform = '';
  if (reduced()) return;
  const a = off ? c.animate([{ transform: `translateY(${off}px)` }, { transform: 'none' }], { duration: 420, easing: CN.ease })
    : c.animate([{ transform: 'none', easing: 'cubic-bezier(.2, .7, .3, 1)' }, { transform: `translateY(${-dir * 14}px)`, offset: 0.3, easing: CN.ease }, { transform: 'none' }], { duration: 640 });
  cnPlay([a], off ? 420 : 640);
}
function cnWheel(e) {
  if (!cnLive() || e.ctrlKey) return;   // ctrl: a pinch, the browser's zoom
  const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? innerHeight : 1, dy = e.deltaY * unit;
  if (CN.s) { e.preventDefault(); cnScrub(dy, performance.now()); return; }   // a scrub takes the whole gesture
  if (Math.abs(e.deltaX * unit) >= Math.abs(dy)) return;   // sideways: whatever is under the pointer scrolls
  const g = CN.g, now = performance.now(), a = Math.abs(dy), dir = Math.sign(dy);
  const fresh = now - g.last > 200 || dir !== g.dir
    || (now >= CN.until && now - g.t > 350 && a >= 16 && g.recent.length && a > 2.5 * Math.max(...g.recent));
  g.last = now; g.dir = dir;
  if (fresh) { g.acc = 0; g.used = ''; g.recent = []; }
  g.recent.push(a); if (g.recent.length > 3) g.recent.shift();
  const card = cnCards()[CN.at];
  if (g.used === 'move' || now < CN.until) { e.preventDefault(); if (now < CN.until) g.used = 'move'; return; }
  if (cnScrolls(card, dir)) {   // a tall card scrolls first, under the pointer natively, from elsewhere here
    g.used = 'card';
    if (!card.contains(e.target)) { e.preventDefault(); card.scrollTop += dy; }
    return;
  }
  e.preventDefault();
  if (g.used) return;
  if (!g.acc && a < 60 && e.deltaMode === 0 && !reduced()) {   // a trackpad push: the deck follows it
    const cards = cnCards(), k = CN.at + dir, to = cards[k] || null;
    const gap = parseFloat(getComputedStyle($('#settings .set-main')).rowGap) || 24;
    if (to) { to.scrollTop = dir > 0 ? 0 : to.scrollHeight; to.dataset.cn = 'out'; cnFade(to); }
    CN.s = { dir, k, from: card, to, acc: 0, d: to ? (dir > 0 ? card.offsetHeight : to.offsetHeight) + gap : 0, v: [], timer: 0 };
    g.used = 'move'; g.t = now;
    cnScrub(dy, now);
    return;
  }
  g.acc += a;
  if (g.acc < 50) return;
  g.used = 'move'; g.t = now;
  cnStep(dir);
}
// One wheel event of a scrub: both cards move with it, one gap apart, the next card held one card away.
function cnScrub(dy, now) {
  const s = CN.s;
  CN.g.last = now;
  s.v.push([now, dy * s.dir]);
  while (s.v.length && now - s.v[0][0] > 100) s.v.shift();
  s.acc = Math.max(0, s.acc + dy * s.dir);
  clearTimeout(s.timer);
  s.timer = setTimeout(cnScrubEnd, 200);
  if (!s.to) { s.from.style.transform = `translateY(${-s.dir * Math.min(36, s.acc * 0.2)}px)`; return; }   // past an end: a little give
  if (s.acc >= s.d) { cnScrubDone(true); return; }
  s.from.style.transform = `translateY(${-s.dir * s.acc}px)`;
  s.to.style.transform = `translateY(${s.dir * (s.d - s.acc)}px)`;
}
// The fingers let go: past 30% of the way, or with a flick, the next card comes in; otherwise both settle back.
function cnScrubEnd() {
  const s = CN.s;
  if (!s) return;
  const v = s.v.reduce((t, x) => t + x[1], 0) / 100;   // px per ms along the way, over the last 100 ms
  cnScrubDone(!!s.to && (s.acc >= 0.3 * s.d || (s.acc > 24 && v > 0.8)));
}
function cnScrubDone(go) {
  const s = CN.s;
  if (!s) return;
  CN.s = null; clearTimeout(s.timer);
  const { from, to, dir, acc, d } = s, ease = 'cubic-bezier(.22, .8, .3, 1)';
  if (!to) {
    const off = -dir * Math.min(36, acc * 0.2);
    from.style.transform = '';
    if (off) cnPlay([from.animate([{ transform: `translateY(${off}px)` }, { transform: 'none' }], { duration: 380, easing: CN.ease })], 380);
    return;
  }
  const ms = Math.round(Math.min(600, 240 + (go ? d - acc : acc) * 0.45));
  if (go) {
    cnShow(s.k, { instant: true, keep: true });   // the menu, the marks and the live line move on; the slide finishes below
    from.dataset.cn = 'out'; CN.out = from;
  } else {
    from.style.transform = ''; to.style.transform = ''; CN.out = to;
  }
  const a1 = from.animate([{ transform: `translateY(${-dir * acc}px)` }, { transform: `translateY(${go ? -dir * d : 0}px)` }], { duration: ms, easing: ease, fill: go ? 'forwards' : 'none' });
  const a2 = to.animate([{ transform: `translateY(${dir * (d - acc)}px)` }, { transform: `translateY(${go ? 0 : dir * d}px)` }], { duration: ms, easing: ease, fill: go ? 'none' : 'forwards' });
  cnPlay([a1, a2], ms);
  const last = go ? a2 : a1, out = CN.out;
  last.finished.then(() => { if (CN.out === out) cnSettle(); }, () => {});
}
function cnTouchStart(e) {
  if (!cnLive() || e.touches.length !== 1) { CN.t = null; return; }
  const p = e.touches[0];
  CN.t = { x: p.clientX, y: p.clientY, t0: performance.now(), mode: '', dy: 0, ly: p.clientY };
}
function cnTouchMove(e) {
  const s = CN.t;
  if (!s || e.touches.length !== 1) return;
  const p = e.touches[0], dx = p.clientX - s.x, dy = p.clientY - s.y;
  const card = cnCards()[CN.at];
  if (!s.mode) {
    if (!dx && !dy) return;
    const dir = dy < 0 ? 1 : -1;   // the finger going up brings the next card
    s.mode = Math.abs(dx) > Math.abs(dy) ? 'x' : cnScrolls(card, dir) ? (card.contains(e.target) ? 'card' : 'proxy') : 'deck';
    if (s.mode === 'deck') { cnSettle(); s.y = p.clientY; }
  }
  if (s.mode === 'x' || s.mode === 'card') return;   // the menu row, a code block or the card scrolls itself
  e.preventDefault();
  if (s.mode === 'proxy') { card.scrollTop -= p.clientY - s.ly; s.ly = p.clientY; return; }
  s.dy = p.clientY - s.y;
  const dir = s.dy < 0 ? 1 : -1, end = CN.at + dir < 0 || CN.at + dir >= cnCards().length;
  const off = s.dy * (end ? 0.22 : 0.5);   // the card follows the finger, held back past either end
  if (!reduced()) card.style.transform = `translateY(${off}px)`;
  s.off = reduced() ? 0 : off;
}
function cnTouchEnd() {
  const s = CN.t;
  CN.t = null;
  if (!s || s.mode !== 'deck' || !cnLive()) return;
  const v = Math.abs(s.dy) / Math.max(1, performance.now() - s.t0), dir = s.dy < 0 ? 1 : -1;
  if (Math.abs(s.dy) > 48 || (Math.abs(s.dy) > 16 && v > 0.35)) { cnStep(dir, s.off || 0); return; }
  const c = cnCards()[CN.at];   // too small a swipe: the card settles back
  if (!c || !s.off) return;
  c.style.transform = '';
  cnPlay([c.animate([{ transform: `translateY(${s.off}px)` }, { transform: 'none' }], { duration: 380, easing: CN.ease })], 380);
}
function cnKey(e) {
  if (!cnLive() || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
  const t = e.target, k = e.key, n = cnCards().length;
  if (t.closest && t.closest('input, textarea, select, [contenteditable]:not([contenteditable=false])')) return;
  if (k === ' ' && t.closest && t.closest('button, summary, [role=button]')) return;
  let dir = 0, page = false, to = -1;
  if (k === 'ArrowDown') dir = 1; else if (k === 'ArrowUp') dir = -1;
  else if (k === 'PageDown' || (k === ' ' && !e.shiftKey)) { dir = 1; page = true; }
  else if (k === 'PageUp' || (k === ' ' && e.shiftKey)) { dir = -1; page = true; }
  else if (k === 'Home') to = 0; else if (k === 'End') to = n - 1;
  else return;
  e.preventDefault();
  if (to >= 0) { if (!e.repeat) cnShow(to); return; }
  const card = cnCards()[CN.at];
  if (cnScrolls(card, dir) && performance.now() >= CN.until) {   // a tall card scrolls first, as a page would
    card.scrollBy({ top: dir * (page ? card.clientHeight * 0.85 : 72), behavior: reduced() ? 'instant' : 'smooth' });
    return;
  }
  if (!e.repeat) cnStep(dir);
}
function connectJump(id, instant) {
  const k = cnCards().findIndex((c) => c.id === id);
  if (k < 0 || !cnLive()) return false;
  cnShow(k, { instant });
  return true;
}

// Ask on the night, as How it works: the reading page's field-star
// tiles, made once a pixel ratio by readSky, copied onto the Ask page. Hook: go(), for the ask view.
function askNight() {
  if (route.compare && SKY.fw) askWithoutEnd();   // Compare plays both links at their own pace
  readSky();
  const v = $('#view-how').style, a = $('#view-ask').style;
  if (a.backgroundImage !== v.backgroundImage) { a.backgroundImage = v.backgroundImage; a.backgroundSize = v.backgroundSize; }
}

/* One light. Field stars get their colour temperature (mostly white, some blue-white, a few
   warm, a rare orange), and at rest the agents' shared region is drawn as constellations, as How it works draws it. */
function starTint(u) {
  return ['rgb(232,235,244)', 'rgb(188,206,255)', 'rgb(255,226,190)', 'rgb(255,186,132)'][u < 0.6 ? 0 : u < 0.84 ? 1 : u < 0.96 ? 2 : 3];
}
function landField(g, w, h, n, rnd, tint) {   // the landing's field stars, as landBase draws them, tinted
  for (let q = 0; q < n; q++) {
    const x = rnd() * w, y = rnd() * h, m = Math.pow(rnd(), 3.2), bright = rnd() < 0.014;
    g.fillStyle = rgba(starTint(tint()), bright ? 0.92 : 0.1 + 0.46 * m);
    disc(g, x, y, bright ? 1.25 : 0.3 + 0.72 * m);
  }
}
function starTile(g, size, n, rnd, tint) {     // a tile of the page's field stars, as readSky draws it, tinted
  for (let k = 0; k < n; k++) {
    const x = rnd() * size, y = rnd() * size, m = Math.pow(rnd(), 3.4), bright = rnd() < 0.012;
    g.fillStyle = rgba(starTint(tint()), bright ? 0.8 : 0.07 + 0.4 * m);
    disc(g, x, y, bright ? 0.95 : 0.26 + 0.66 * m);
  }
}
/* Ask: the fence on the solo map, and the same question without Edgewise.
   - The solo map's fence: its name reads as a sentence (fenceLines, from fenceName), the
     "LDR-13 not reached" label is gone, and where the walk meets the fence, arcs like a Wi-Fi signal flare
     and then rest, dim (fenceArcs, from paintSky).
   - "Same question without Edgewise" plays in Ask, on the map: the open link's walk, slower (the example
     run's 3.2 s against 2.0 s), with its steps written into the chat as they happen and its own counters
     for time, tokens, tool calls and private items; the brief's own run shows its counters too. The numbers
     are the asked suggestion's run (data/suggestions.json); nothing here calls anything.
   Hooks: buildChat (last line), sendQuestion and newChat (first line), chatTick (first line), skyTime
   (SKY.slow), paintSky (the scoped solo block), fenceName (solo lines), fenceMeetAt (open solo). */
// Both runs come from the run Compare plays, the asked suggestion's (CMP.data, loaded by sugUse), so Ask
// and Compare always show the same numbers. The chat's wording of each turn (said) and the line on what
// reached the model (leak) are the file's too.
function exampleRuns() {
  const d = CMP.data;
  if (!d) return null;
  if (CMP.runs && CMP.runs.src === d) return CMP.runs;
  const side = (s, title) => ({
    title, link: s.link, answer: s.answer, totals: s.totals,
    steps: s.steps.map((x) => ({ ...x, kind: x.pre ? 'pre' : x.kind, private: x.private || [] })),
  });
  const open = side(d.sides.open, 'Without Edgewise'), scoped = side(d.sides.scoped, 'With Edgewise');
  open.said = d.sides.open.said || [];
  open.leak = d.sides.open.leak || '';
  CMP.runs = {
    src: d, label: d.label || 'Example run', open, scoped,
    // HTML, made of the run's own numbers and fixed words only (Compare's sentence, in the past, unbolded)
    difference: totalsLine(open.totals, scoped.totals, true).replace(/<\/?b>/g, ''),
  };
  return CMP.runs;
}

// Where a run stands at a moment of its own time (ms): tokens, tool calls and private items so far, and
// which of its model turns have begun. Tokens in count up over the first 120 ms of their turn, tokens out
// over its last 120 ms.
function runAt(R, ms) {
  let at = 0, tin = 0, tout = 0, calls = 0, turns = 0;
  const priv = new Set();   // each private item once, however often it was read
  for (const s of R.steps) {
    const end = at + s.ms;
    if (ms >= at) {
      if (s.kind === 'model') { turns++; tin += s.tokens_in * Math.min(1, (ms - at) / 120); tout += s.tokens_out * Math.max(0, Math.min(1, (ms - end + 120) / 120)); }
      if (s.kind === 'tool') { calls++; if (ms >= end) s.private.forEach((i) => priv.add(i)); }
    }
    at = end;
  }
  return { ms: Math.min(ms, R.totals.ms), tin: Math.round(tin), tout: Math.round(tout), calls, priv: priv.size, turns, done: ms >= R.totals.ms };
}

// The run's own clock: the map's run from the first hit to its end is the example run's whole time.
function runMs(R, t) {
  const s0 = SKY.T.hits[0] - 0.1;
  return Math.max(0, Math.min(1, (t - s0) / (SKY.END - 0.4 - s0))) * R.totals.ms;
}

function runSecs(ms) { return `${(ms / 1000).toFixed(2)} s`; }   // as Compare shows them

// The counters on the map: the side's name, then time, tokens in and out, tool calls and private items.
function runMeterHtml() {
  return `<p class="fw-meter-h"><b data-fw="title"></b><span data-fw="label">Example run</span></p>
    <dl class="fw-meter-n">
      <div><dt>Time</dt><dd data-fw="ms"></dd></div>
      <div><dt>Tokens in</dt><dd data-fw="tin"></dd></div>
      <div class="fw-out"><dt>Tokens out</dt><dd data-fw="tout"></dd></div>
      <div><dt>Tool calls</dt><dd data-fw="calls"></dd></div>
      <div><dt>Private</dt><dd data-fw="priv"></dd></div>
    </dl>`;
}
function runMeter(key, t) {
  const m = $('#fw-meter');
  if (!m) return;
  if (!key) { m.hidden = true; return; }
  const F = exampleRuns();
  if (!F) { m.hidden = true; return; }
  const R = F[key], at = runAt(R, runMs(R, t)), put = (k, v) => { const el = m.querySelector(`[data-fw=${k}]`); if (el.textContent !== v) el.textContent = v; };
  m.hidden = false;
  m.dataset.side = key;
  put('title', R.title);
  put('label', F.label);
  put('ms', runSecs(at.ms));
  put('tin', fmt(at.tin));
  put('tout', fmt(at.tout));
  put('calls', String(at.calls));
  put('priv', String(at.priv));
  m.querySelector('[data-fw=priv]').classList.toggle('on', at.priv > 0);
  return at;
}

// The chat's card for the run without Edgewise: its steps (each shown as its turn begins), then the
// answer, the two runs side by side, and the way to Compare.
function withoutHtml(why) {
  const F = exampleRuns(), R = F.open, S = F.scoped, priv = new Set((R.totals.private_ids || []).map(keyOf));
  const ids = (s) => richText(s, (k) => (priv.has(k) ? `<em>${k}</em>` : `<code class="id">${k}</code>`));
  let at = 0;
  const starts = [];
  for (const s of R.steps) { if (s.kind === 'model') starts.push([at, s.tokens_in]); at += s.ms; }
  const steps = R.said.map(([what, tool], n) => `<li data-at="${starts[n][0]}"><span class="fw-step-n">${n + 1}</span><span class="fw-step-t">${ids(what)}${tool ? ` <code class="fw-tool">${esc(tool)}</code>` : ''}</span><span class="fw-step-k">${fmt(starts[n][1])} tokens</span></li>`).join('');
  const row = (X, cls) => `<tr class="${cls}"><th scope="row">${X.title}</th><td>${runSecs(X.totals.ms)}</td><td>${fmt(X.totals.tokens_in)}</td><td>${X.totals.tool_calls}</td><td class="${X.totals.private ? 'leak' : ''}">${X.totals.private}</td></tr>`;
  return `<p class="msg-who"><svg aria-hidden="true"><use href="#i-mark"/></svg><span>Without Edgewise<span class="faint">, ${esc(R.link.split(',')[0])}</span></span></p>${why ? `
    <p class="fw-why">${esc(noLiveRun(why))}</p>` : ''}
    <ol class="fw-steps">${steps}</ol>
    <div class="fw-end" data-at="${R.totals.ms}">
      <div class="msg-body"><p>${ids(R.answer)}</p></div>
      ${R.leak ? `<p class="fw-leak">${esc(R.leak)}</p>` : ''}
      <table class="fw-table"><caption>${esc(F.label)}</caption><thead><tr><td></td><th scope="col">Time</th><th scope="col">Tokens in</th><th scope="col">Tool calls</th><th scope="col">Private</th></tr></thead>
        <tbody>${row(S, 'is-scoped')}${row(R, 'is-open')}</tbody></table>
      <p class="fw-diff">${F.difference}</p>
      <p class="msg-next"><a class="btn btn-small" href="#ask/compare"><svg aria-hidden="true"><use href="#i-compare"/></svg>Compare side by side</a></p>
    </div>`;
}

function soloPanel() { return SKY.panels.find((p) => p.side.solo); }
function soloSide(side) {
  const st = soloPanel();
  if (!st || st.side === side) return;
  st.side = side;
  if (SKY.ready) { st.walk = skyWalk(side); skyBase(st); }
  st.drawn = 0;
  if (st.X) st.trail = layerCanvas(st);
}

// "Same question without Edgewise", played on the map
function askWithout(id) {
  if (id) sugUse(id);
  if (!skyCan() || !exampleRuns()) return;
  if (liveWithout(id)) return;
  askWithoutExample(id, '');
}
function askWithoutExample(id, why) {
  clearTimeout(CHAT.timer);
  writeSettle();
  askSettle();
  const q = CMP.data.question;   // the run's own question, as the chat asked it
  const log = $('#chat-log');
  log.insertAdjacentHTML('beforeend', `<li class="msg-q">${esc(q).replace(/\b([A-Z]{1,4}-\d+)/g, '<span class="nw">$1</span>')}<span class="fw-q-tag">without Edgewise</span></li><li class="msg-a msg-open">${withoutHtml(why)}</li>`);
  const el = log.lastElementChild;
  CHAT.kind = 'without'; CHAT.pending = null; CHAT.text = q; CHAT.sug = id || CHAT.sug;
  SKY.fw = { el, steps: [...el.querySelectorAll('[data-at]')].map((e) => [e, +e.dataset.at]) };
  $('#chat-new').hidden = false;
  askScroll(el.previousElementSibling);
  SKY.openSolo = SKY.openSolo || { ...SKY_SIDES[0], solo: true };   // the map, walked by the open link
  soloSide(SKY.openSolo);
  const F = exampleRuns();
  SKY.slow = Math.min(3, F.open.totals.ms / F.scoped.totals.ms);   // slower, as it was; the clocks show real seconds
  $('#stage-title').textContent = 'The whole store, without Edgewise';
  // on a phone the map sits above the chat: bring it into view, so the run and its counters are seen
  if (matchMedia('(max-width: 900px)').matches) $('#sky').scrollIntoView({ behavior: reduced() ? 'auto' : 'smooth', block: 'start' });
  askSky(q);
}
// back to the scoped map and its own speed: a new question, a new chat, Compare
function askWithoutEnd() {
  SKY.slow = 1;
  LIVE.solo = false; LIVE.card = null;
  if (SKY.fw) for (const [e] of SKY.fw.steps) e.classList.add('on');
  SKY.fw = null;
  if (CHAT.kind === 'without') CHAT.kind = null;
  soloSide(SKY_MAP);
  runMeter(null);
  if (!route.compare) $('#stage-title').textContent = 'The agents’ shared region';
}

// Each frame of a run (from chatTick): the counters, and the without card's steps as they happen.
// True when the frame is the without run's, so the other ticks leave it alone.
function askRunTick(t) {
  if (LIVE.solo) return true;   // a live run without Edgewise draws its own card and counters
  if (SKY.state !== 'run' || route.compare) { runMeter(null); return CHAT.kind === 'without'; }
  if (CHAT.kind === 'run') { runMeter('scoped', t); return false; }
  if (CHAT.kind !== 'without' || !SKY.fw) { runMeter(null); return false; }
  const at = runMeter('open', t), ms = runMs(exampleRuns().open, t);   // the without run starts only once the file is in
  let shown = false;
  for (const [e, when] of SKY.fw.steps) if (ms >= when && !e.classList.contains('on')) { e.classList.add('on'); shown = true; }
  if (shown && at && at.done) askScroll(SKY.fw.el.previousElementSibling);
  return true;
}

function askRunBuild() {
  $('#stage-map').insertAdjacentHTML('beforeend', `<div class="fw-meter" id="fw-meter" hidden>${runMeterHtml()}</div>`);
  $('#chat-log').addEventListener('click', (e) => {
    const b = e.target.closest('[data-without]');
    if (b) { e.preventDefault(); askWithout(b.dataset.without); }
  });
}

// The solo map's fence name, as a sentence: what Leadership is, then what the search does at it.
function fenceLines(st) {
  return st.side.key === 'open' ? ['Leadership  no fence', 'without Edgewise, the search goes in'] : [FENCE_LABEL, 'the search stops here'];
}

// Where the scoped walk meets the fence: up to four of its stars with links the fence keeps out, apart
// from each other. At each, three arcs open toward the fence like a Wi-Fi signal, flare as the walk
// arrives, and rest dim for the rest of the run.
function fenceArcs(st, g, t) {
  const d = SKY.d, w = st.walk, C = SKY.c;
  if (!w.fwArcs) {
    const cand = [];
    for (let k = 0; k < w.rows.length; k++) {
      const u = w.rows[k][0];
      let n = 0, dx = 0, dy = 0;
      for (const v of d.nb[u]) if (!d.inRegion[v]) { const l = Math.hypot(st.X[v] - st.X[u], st.Y[v] - st.Y[u]) || 1; dx += (st.X[v] - st.X[u]) / l; dy += (st.Y[v] - st.Y[u]) / l; n++; }
      if (n) cand.push({ u, n, ang: Math.atan2(dy, dx), at: w.t[k] });
    }
    cand.sort((a, b) => b.n - a.n || a.at - b.at);
    const pick = [];
    for (const c of cand) {
      if (pick.length === 4) break;
      if (pick.some((p) => Math.hypot(st.X[p.u] - st.X[c.u], st.Y[p.u] - st.Y[c.u]) < 46 * st.k)) continue;
      pick.push(c);
    }
    w.fwArcs = { pick };
  }
  g.save();
  g.lineCap = 'round';
  for (const p of w.fwArcs.pick) {
    const age = t - p.at;
    if (age < 0) continue;
    const x = st.X[p.u], y = st.Y[p.u];
    for (let q = 0; q < 3; q++) {
      const a = age - q * 0.12, f = Math.max(0, Math.min(1, a / 0.45));
      if (f <= 0) continue;
      const flare = Math.exp(-Math.max(0, a - 0.45) * 2.2);   // bright on arrival, then down to its rest
      const r = (6 + q * 4.6) * st.k * (0.7 + 0.3 * ease(f)), span = 0.62 - q * 0.08;
      g.strokeStyle = rgba(C.priv, (0.34 + 0.6 * flare) * ease(f) * (1 - q * 0.18));
      g.lineWidth = (1.3 - q * 0.15) * st.k;
      g.beginPath(); g.arc(x, y, r, p.ang - span, p.ang + span); g.stroke();
    }
  }
  g.restore();
}


}
