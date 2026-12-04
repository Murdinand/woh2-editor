// WoH2 Editor web UI (M1-B). Plain ES2020 module, no framework, no network except the local API/mock.
/* global L */

// ---------------------------------------------------------------- transport
const MOCK = new URLSearchParams(location.search).has('mock');

// Transport is decided once. pywebview injects window.pywebview a moment AFTER the page starts,
// so at startup we cannot tell desktop from dev-server mode by looking. We race: the
// 'pywebviewready' event vs. a probe of the dev server's /api endpoint.
let transportPromise = null;
function transport() {
  if (transportPromise) return transportPromise;
  transportPromise = new Promise((resolve, reject) => {
    if (MOCK) { resolve('mock'); return; }
    if (window.pywebview && window.pywebview.api) { resolve('pywebview'); return; }
    let done = false;
    const finish = (t) => { if (!done) { done = true; resolve(t); } };
    window.addEventListener('pywebviewready', () => finish('pywebview'), { once: true });
    fetch('/api/default_save_path', { method: 'POST', body: JSON.stringify({ args: [] }) })
      .then((r) => (r.ok ? r.json() : null))
      .then((b) => { if (b && typeof b.ok === 'boolean') finish('http'); })
      .catch(() => {});
    setTimeout(() => {
      if (done) return;
      if (window.pywebview && window.pywebview.api) finish('pywebview');
      else { done = true; reject(new Error('Editor backend not reachable (no pywebview bridge, no dev server).')); }
    }, 10000);
  });
  return transportPromise;
}

async function pywebviewReady() {
  return (await transport()) === 'pywebview';
}

// Stateful M2 mock lives in mock/mock_api.js and is only imported in mock mode.
let mockApiPromise = null;
function mockApi() {
  if (!mockApiPromise) {
    mockApiPromise = import('./mock/mock_api.js').then((m) => m.createMockApi(async (name) => {
      const r = await fetch(`mock/${name}.json`);
      if (!r.ok) throw new Error(`mock/${name}.json missing (${r.status})`);
      return r.json();
    }, new URLSearchParams(location.search)));
  }
  return mockApiPromise;
}

async function mockCall(method, args) {
  const m = await mockApi();
  if (m.handles(method)) return m.call(method, args);
  if (method === 'set_calibration') {
    return { cm_per_px: args[1], origin_px: [args[2], args[3]] };
  }
  const file = method === 'get_herd' ? `get_herd_${args[1]}` : method;
  const resp = await fetch(`mock/${file}.json`);
  if (!resp.ok) {
    if (method === 'get_map_image') return null; // optional, big, git-ignored
    throw new Error(`mock/${file}.json missing (${resp.status})`);
  }
  return resp.json();
}

export async function api(method, ...args) {
  const t = await transport();
  if (t === 'pywebview') return window.pywebview.api[method](...args);
  if (t === 'mock') return mockCall(method, args);
  const resp = await fetch('/api/' + method, { method: 'POST', body: JSON.stringify({ args }) });
  const body = await resp.json();
  if (!body.ok) throw new Error(body.error || 'API error');
  return body.result;
}

// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);

/** Build DOM safely: text goes through textContent / createTextNode, never innerHTML. */
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); };

let toastTimer;
function toast(msg, kind = 'error', ms = 6000) {
  const t = $('toast');
  t.textContent = msg;
  t.className = kind === 'ok' ? 'ok' : '';
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, ms);
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message || String(e)); } };

const fmt = (n, d = 0) => Number(n).toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d });
const fit2 = (v) => (v == null ? '—' : Number(v).toFixed(2));
const herdLabel = (hd) => `${hd.name} · ${hd.size} (${hd.F}F ${hd.M}M ${hd.juvenile} juv)`
  + (hd.mean_fitness != null ? ` · fitness ${fit2(hd.mean_fitness)}` : '');
const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
/** yaw 0 = +X (east), positive toward +Y (south on the map) -> compass bearing, map north = up. */
const facing = (yaw) => COMPASS[Math.round((((yaw + 90) % 360) + 360) % 360 / 45) % 8];

// ---------------------------------------------------------------- palette
// 12 colours chosen to stand out on a green/blue map (with a dark outline); known species are pinned
// so colours stay stable across saves, unknown keys fall back to a hash.
const PALETTE = ['#ff3b30', '#ff9500', '#ffd60a', '#ff2d95', '#bf5af2', '#ffffff',
  '#14161a', '#8b5a2b', '#00e5ff', '#c6ff00', '#ffb4a2', '#9aa0a6'];
const PINNED = ['BisonBisonAthabascae', 'CervusCanadensis', 'AlcesAlcesAmericana', 'UrsusAmericanus',
  'OdocoileusVirginianus', 'CanisLupus', 'SusScrofa', 'OvisCanadensis', 'OreamnosAmericanus',
  'RangiferTarandus', 'CanisLatrans', 'LynxRufus'];
function speciesColor(key) {
  const i = PINNED.indexOf(key);
  if (i >= 0) return PALETTE[i];
  let hash = 2166136261;
  for (const ch of key) hash = Math.imul(hash ^ ch.charCodeAt(0), 16777619);
  return PALETTE[(hash >>> 0) % PALETTE.length];
}

// ---------------------------------------------------------------- calibration math (port of calibration.py)
const FALLBACK_SIZE = [1000, 1000];
// grid fallback: 10 km x 10 km world box centred on (0,0) in a 1000 px square
const FALLBACK_CAL = { cm_per_px: 1000, origin_px: [500, 500] };

// linear: px = x_cm / cm_per_px + origin_x (world in metres here, hence *100)
function worldToImage(cal, xm, ym) {
  return [(xm * 100) / cal.cm_per_px + cal.origin_px[0], (ym * 100) / cal.cm_per_px + cal.origin_px[1]];
}
function imageToWorld(cal, px, py) {
  return [((px - cal.origin_px[0]) * cal.cm_per_px) / 100, ((py - cal.origin_px[1]) * cal.cm_per_px) / 100];
}

// ---------------------------------------------------------------- state
const S = {
  save: null,          // open_save result
  data: null,          // get_map result
  size: FALLBACK_SIZE, // image px size actually used
  cal: null,           // current (possibly nudged) calibration
  savedCal: null,      // last persisted calibration
  serverCal: null,     // calibration the server used for points[] px values
  visible: new Set(),  // species keys shown
  points: null,
  selected: null,      // herd index
  sort: { key: 'id', dir: 1 },
  herd: null,
  player: null,        // get_player result for the open map (or null)
  st: null,            // get_state result (M2)
  busy: false,         // a mutating call is in flight
  checked: new Set(),  // ticked member ids in the herd table
  baselines: new Map(),// chunk -> {name, species} as first seen since open/save (for the save preview)
  moving: null,        // move-herd mode: {index, ox, oy, dx, dy}
  drawer: false,
  adv: [{ sex: 'F', adult: true, age: '', template: '' }],
};
const NO_EDIT_STATE = { rev: 0, dirty: false, read_only: true, read_only_reason: 'The editing API is not available in this backend.',
  can_undo: false, can_redo: false, changes: [], is_newest_save: true, newest_save_path: null };
const readOnly = () => !S.st || S.st.read_only;
let map, imageLayer, gridLayer, herdLayer, pointLayer, markers = new Map();
let pointRenderer, herdRenderer, playerMarker = null;

// Leaflet CRS.Simple: lat = size_y - py, lng = px
const toLatLng = (px, py) => [S.size[1] - py, px];
const herdLatLng = (hd) => toLatLng(...worldToImage(S.cal, hd.x_m, hd.y_m));

// ---------------------------------------------------------------- map
function initMap() {
  map = L.map('map', { crs: L.CRS.Simple, zoomSnap: 0.25, zoomDelta: 0.5, attributionControl: false,
    minZoom: -4, maxZoom: 3, preferCanvas: true });
  // canvas renderers in their own panes: live points below, herd markers on top
  map.createPane('points').style.zIndex = 410;
  map.createPane('herds').style.zIndex = 420;
  pointRenderer = L.canvas({ pane: 'points', padding: 0.3 });
  herdRenderer = L.canvas({ pane: 'herds', padding: 0.3 });
  herdLayer = L.layerGroup().addTo(map);
  pointLayer = L.layerGroup();
  map.on('mousemove', (e) => {
    if (!S.cal) return;
    const [x, y] = imageToWorld(S.cal, e.latlng.lng, S.size[1] - e.latlng.lat);
    $('st-cursor').textContent = `x ${fmt(x)} m, y ${fmt(y)} m`;
  });
  map.on('mouseout', () => { $('st-cursor').textContent = 'x — m, y — m'; });
  map.setView([500, 500], 0);
}

async function setupBackdrop() {
  if (imageLayer) { map.removeLayer(imageLayer); imageLayer = null; }
  const d = S.data;
  let img = null;
  if (d.has_image) img = await api('get_map_image', d.chunk).catch(() => null);
  // a calibrated map keeps its own pixel size even when the picture is missing, so the grid, herds
  // and "Centre on me" sit inside the pan bounds (the calibration is in that image's pixels)
  S.size = d.image_size || FALLBACK_SIZE;
  if (img && d.image_size) {
    imageLayer = L.imageOverlay(img, [[0, 0], [S.size[1], S.size[0]]]).addTo(map);
    imageLayer.bringToBack();
  }
  $('map').style.background = img ? '#0f1113' : '#14181c';
  const bounds = [[0, 0], [S.size[1], S.size[0]]];
  map.setMaxBounds(L.latLngBounds(bounds).pad(0.6));
  map.invalidateSize({ animate: false });
  map.fitBounds(bounds, { animate: false });
  map.setMinZoom(map.getZoom() - 1);
}

/** 1 km grid (world coords), shown only when there is no image; also a 10 km frame. */
function drawGrid() {
  if (gridLayer) { map.removeLayer(gridLayer); gridLayer = null; }
  if (imageLayer) return;
  gridLayer = L.layerGroup().addTo(map);
  const style = (major) => ({ color: major ? '#4a535c' : '#2a3036', weight: major ? 1.5 : 1, interactive: false });
  const ll = (x, y) => herdLatLng({ x_m: x, y_m: y });
  for (let v = -5000; v <= 5000; v += 1000) {
    const major = v % 5000 === 0;
    L.polyline([ll(v, -5000), ll(v, 5000)], style(major)).addTo(gridLayer);
    L.polyline([ll(-5000, v), ll(5000, v)], style(major)).addTo(gridLayer);
  }
  for (let v = -4000; v <= 4000; v += 2000) {
    for (const [x, y, txt, anchor] of [[v, -5000, `${v / 1000} km`, [0, -2]], [-5000, v, `${v / 1000} km`, [-2, 0]]]) {
      const lbl = h('span', { class: 'grid-label' }, txt);
      L.marker(ll(x, y), { interactive: false, icon: L.divIcon({ className: '', html: lbl, iconSize: [0, 0], iconAnchor: anchor }) })
        .addTo(gridLayer);
    }
  }
}

const herdStyle = (hd, selected) => ({
  radius: 5 + Math.sqrt(hd.size) * 1.7, color: selected ? '#ffffff' : '#0b0c0e', weight: selected ? 3 : 1.5,
  fillColor: speciesColor(hd.species), fillOpacity: $('live-toggle').checked ? 0.55 : 0.92,
});

function drawHerds() {
  herdLayer.clearLayers();
  markers = new Map();
  if (!S.data) return;
  const herds = S.data.herds.filter((hd) => S.visible.has(hd.species)).sort((a, b) => b.size - a.size);
  for (const hd of herds) {
    const m = L.circleMarker(herdLatLng(hd), { ...herdStyle(hd, hd.index === S.selected), renderer: herdRenderer });
    m.bindTooltip(h('span', {}, herdLabel(hd)), { direction: 'top', offset: [0, -6] });
    m.on('click', () => selectHerd(hd.index));
    m.addTo(herdLayer);
    markers.set(hd.index, m);
  }
  // canvas markers have no DOM node: expose the count for assistive tech and tests
  $('map').dataset.herdMarkers = String(markers.size);
}

function drawPoints() {
  pointLayer.clearLayers();
  $('map').dataset.livePoints = '0';
  if (!$('live-toggle').checked || !S.points) return;
  const speciesOf = new Map(S.data.herds.map((hd) => [hd.index, hd.species]));
  const renderer = pointRenderer;
  let shown = 0;
  for (const [, hi, px, py] of S.points) {
    if (hi >= 0 && !S.visible.has(speciesOf.get(hi))) continue;
    // points[] px were computed with the server's calibration; re-project through world coords
    const [xm, ym] = imageToWorld(S.serverCal, px, py);
    L.circleMarker(herdLatLng({ x_m: xm, y_m: ym }), { renderer, radius: 2.2, weight: 0, fillOpacity: 0.85,
      fillColor: hi >= 0 ? '#ffffff' : '#c9ced3', interactive: false }).addTo(pointLayer);
    shown++;
  }
  $('map').dataset.livePoints = String(shown);
}

const playerLatLng = () => herdLatLng({ x_m: S.player.x_m, y_m: S.player.y_m });

/** White arrow with a dark outline pointing along the player's yaw, above the herd markers. */
function drawPlayer() {
  if (playerMarker) { map.removeLayer(playerMarker); playerMarker = null; }
  const btn = $('centre-btn');
  btn.disabled = !S.player;
  btn.title = S.player ? 'Centre the map on the player' : 'No player position in this map';
  const tog = $('player-toggle');
  tog.disabled = !S.player;
  if (!S.player || !tog.checked) return;
  const p = S.player;
  const svg = `<svg viewBox="-20 -20 40 40" width="40" height="40" aria-hidden="true" focusable="false">`
    + '<circle r="17" fill="rgba(0,0,0,.28)" stroke="rgba(255,255,255,.55)" stroke-width="1.5"/>'
    + `<g transform="rotate(${Number(p.yaw_deg)})"><path d="M15 0 L-10 -10 L-4 0 L-10 10 Z" fill="#fff" stroke="#000" stroke-width="3" stroke-linejoin="round"/>`
    + '<path d="M15 0 L-10 -10 L-4 0 L-10 10 Z" fill="#fff"/></g></svg>';
  const el = h('div', { class: 'player-icon', 'data-testid': 'player-marker', role: 'img',
    'aria-label': `You are here, facing ${facing(p.yaw_deg)}` });
  el.innerHTML = svg; // static markup built from a number only
  const icon = L.divIcon({ className: 'player-wrap', html: el, iconSize: [40, 40], iconAnchor: [20, 20] });
  playerMarker = L.marker(playerLatLng(), { icon, keyboard: false, zIndexOffset: 1500 }).addTo(map);
  playerMarker.bindTooltip(h('span', {}, `You · x ${fmt(p.x_m)}, y ${fmt(p.y_m)} m · facing ${facing(p.yaw_deg)}`),
    { direction: 'top', offset: [0, -14] });
}

function centreOnPlayer() {
  if (!S.player || !map) return;
  $('player-toggle').checked = true;
  drawPlayer();
  map.setView(playerLatLng(), Math.max(map.getZoom(), 0), { animate: false });
}

function redraw() { drawGrid(); drawHerds(); drawPoints(); drawPlayer(); }

// ---------------------------------------------------------------- species filter
function buildSpeciesMenu() {
  const ul = $('species-list');
  clear(ul);
  for (const sp of S.data.species) {
    const cb = h('input', { type: 'checkbox', 'data-key': sp.key });
    cb.checked = S.visible.has(sp.key);
    cb.addEventListener('change', () => {
      cb.checked ? S.visible.add(sp.key) : S.visible.delete(sp.key);
      onFilterChanged();
    });
    ul.append(h('li', {}, h('label', {}, cb,
      h('span', { class: 'swatch', style: `background:${speciesColor(sp.key)}` }),
      h('span', { class: 'sp-name' }, sp.name),
      h('span', { class: 'sp-count', title: `${sp.herds} herds` }, fmt(sp.total)))));
  }
  updateSpeciesSummary();
}
function updateSpeciesSummary() {
  const n = S.data ? S.data.species.length : 0;
  $('species-summary').textContent = S.data ? `Species (${S.visible.size}/${n})` : 'Species';
}
function onFilterChanged() {
  for (const cb of $('species-list').querySelectorAll('input')) cb.checked = S.visible.has(cb.dataset.key);
  updateSpeciesSummary();
  if (S.herd && !S.visible.has(S.herd.species)) closeHerd();
  redraw();
}

// ---------------------------------------------------------------- save / map loading
async function openSave(path) {
  const res = await withBusyNotice('Opening save… this can take a few seconds.', () => api('open_save', path));
  S.save = res;
  S.baselines = new Map();
  S.checked = new Set();
  exitMove();
  await refreshState();
  const sel = $('map-select');
  clear(sel);
  for (const m of res.maps) {
    sel.append(h('option', { value: m.chunk }, `${m.display_name} (${fmt(m.animals)} animals, ${m.herds} herds${m.calibrated ? '' : ', uncalibrated'})`));
  }
  sel.disabled = res.maps.length === 0;
  $('st-path').textContent = res.path;
  $('st-path').title = res.path;
  if (!res.maps.length) { toast('No populated world maps found in this save.'); return; }
  await loadMap(res.maps[0].chunk);
}

/** Show a notice over the map and block a second Open while a slow call runs. */
async function withBusyNotice(text, fn) {
  const msg = $('empty-msg'), btn = $('open-btn');
  const before = { text: msg.textContent, hidden: msg.hidden };
  msg.textContent = text;
  msg.hidden = false;
  msg.classList.add('busy');
  btn.disabled = true;
  try {
    return await fn();
  } finally {
    msg.textContent = before.text;
    msg.hidden = before.hidden;
    msg.classList.remove('busy');
    btn.disabled = false;
  }
}

/** Opening another save while edits are pending needs an in-app confirmation. */
async function requestOpen(path) {
  if (S.st?.dirty && !(await confirmModal('Discard unsaved changes?',
    'You have unsaved changes. Opening another save discards them. Nothing was written to the save file.',
    { confirmLabel: 'Discard and open', danger: true }))) return;
  await openSave(path);
}

async function loadMap(chunk) {
  closeHerd();
  const data = await api('get_map', chunk);
  S.data = data;
  S.points = null;
  S.player = await api('get_player', chunk).catch(() => null);
  $('live-toggle').checked = false;
  if (map.hasLayer(pointLayer)) map.removeLayer(pointLayer);
  S.visible = new Set(data.species.map((s) => s.key));
  captureBaseline(data);
  S.cal = data.calibration ? structuredClone(data.calibration) : structuredClone(FALLBACK_CAL);
  S.savedCal = structuredClone(S.cal);
  S.serverCal = structuredClone(S.cal);
  await setupBackdrop();
  $('empty-msg').hidden = true;
  $('calib-btn').disabled = false;
  updateStatus();
  buildSpeciesMenu();
  buildCalibRows();
  redraw();
  renderChrome();
}

function updateStatus() {
  const data = S.data;
  $('st-animals').textContent = `${fmt(data.species.reduce((a, s) => a + s.total, 0))} animals · ${data.herds.length} herds`
    + (data.has_image ? '' : ' · no map image (grid)');
}
function captureBaseline(data) {
  if (!S.baselines.has(data.chunk)) S.baselines.set(data.chunk, { name: data.display_name, species: structuredClone(data.species) });
}

// ---------------------------------------------------------------- herd panel
const COLUMNS = [
  ['id', 'ID'], ['sex', 'Sex'], ['age', 'Age'], ['juvenile', 'Juv'], ['min_health', 'Health'], ['fitness', 'Fitness'],
  ['leader', 'Lead'],
];

function setSelected(idx) {
  const style = (i, sel) => {
    const hd = S.data?.herds.find((x) => x.index === i);
    if (hd && markers.has(i)) markers.get(i).setStyle(herdStyle(hd, sel));
  };
  if (S.selected != null) style(S.selected, false);
  S.selected = idx;
  if (idx != null) { style(idx, true); markers.get(idx)?.bringToFront(); }
}

async function selectHerd(index, prefetched = null) {
  if (S.moving && S.moving.index !== index) exitMove();
  if (S.selected !== index) S.checked = new Set();
  setSelected(index);
  const panel = $('herd-panel');
  const wasHidden = panel.hidden;
  panel.hidden = false;
  if (wasHidden) map.invalidateSize({ animate: false });
  const hd = S.data.herds.find((x) => x.index === index);
  $('herd-title').textContent = hd ? herdLabel(hd) : `Herd ${index}`;
  $('herd-sub').textContent = 'Loading…';
  clear($('herd-body'));
  try {
    const d = prefetched || await api('get_herd', S.data.chunk, index);
    if (S.selected !== index) return; // user clicked elsewhere meanwhile
    S.herd = d;
    renderHerd();
  } catch (e) {
    $('herd-sub').textContent = 'Failed to load herd.';
    toast(e.message || String(e));
  }
}

function renderHerd() {
  const d = S.herd;
  const hd = S.data.herds.find((x) => x.index === d.index) || {};
  const ro = readOnly();
  $('herd-title').textContent = d.name;
  $('herd-sub').textContent = `${d.type} herd · #${d.index}`;
  const facts = $('herd-facts');
  clear(facts);
  const row = (k, v) => facts.append(h('dt', {}, k), h('dd', {}, v));
  row('Size', `${d.members.length}` + (hd.size != null ? ` (${hd.F}F ${hd.M}M ${hd.juvenile} juv)` : ''));
  row('Type', d.type);
  row('Leader ID', d.leader);
  row('Mean fitness', fit2(d.mean_fitness));
  row('Position', `x ${fmt(d.x_m, 1)} m, y ${fmt(d.y_m, 1)} m, z ${fmt(d.z_m, 1)} m`);
  const ids = new Set(d.members.map((m) => m.id));
  for (const id of [...S.checked]) if (!ids.has(id)) S.checked.delete(id);
  const head = $('herd-head');
  clear(head);
  const all = h('input', { type: 'checkbox', id: 'sel-all', 'aria-label': 'Select all animals', disabled: ro });
  all.checked = d.members.length > 0 && S.checked.size === d.members.length;
  all.addEventListener('change', () => {
    S.checked = all.checked ? new Set(d.members.map((m) => m.id)) : new Set();
    for (const cb of $('herd-body').querySelectorAll('input[type=checkbox]')) { cb.checked = all.checked; syncRowSel(cb); }
    renderHerdControls();
  });
  head.append(h('th', { class: 'chk', scope: 'col' }, all));
  for (const [key, label] of COLUMNS) {
    const th = h('th', { scope: 'col', 'aria-sort': S.sort.key === key ? (S.sort.dir > 0 ? 'ascending' : 'descending') : 'none' },
      h('button', { type: 'button', onclick: () => {
        S.sort = { key, dir: S.sort.key === key ? -S.sort.dir : 1 };
        renderHerd();
        $('herd-head').querySelector(`th:nth-child(${COLUMNS.findIndex((c) => c[0] === key) + 2}) button`)?.focus();
      } }, label));
    head.append(th);
  }
  const val = (m, k) => (k === 'sex' ? m.sex : m[k]);
  const rows = [...d.members].sort((a, b) => {
    const x = val(a, S.sort.key), y = val(b, S.sort.key);
    return (x < y ? -1 : x > y ? 1 : 0) * S.sort.dir;
  });
  const body = $('herd-body');
  clear(body);
  for (const m of rows) {
    const cb = h('input', { type: 'checkbox', 'aria-label': `Select animal ${m.id}`, 'data-id': m.id, disabled: ro });
    cb.checked = S.checked.has(m.id);
    cb.addEventListener('change', () => {
      cb.checked ? S.checked.add(m.id) : S.checked.delete(m.id);
      syncRowSel(cb);
      all.checked = S.checked.size === d.members.length;
      renderHerdControls();
    });
    const lead = m.leader
      ? h('td', { class: 'star', 'aria-label': 'leader' }, '★')
      : h('td', {}, h('button', { type: 'button', class: 'mk', 'data-edit': true, disabled: ro || S.busy,
        'aria-label': `Make animal ${m.id} the leader`, onclick: () => makeLeader(m.id) }, 'Make leader'));
    const tr = h('tr', { class: m.wounded ? 'wounded' : '', title: m.wounded ? 'Wounded' : '', 'data-id': m.id },
      h('td', { class: 'chk' }, cb),
      h('td', {}, m.id), h('td', {}, m.sex), editCell(m, 'age'), h('td', {}, m.juvenile ? 'yes' : ''),
      h('td', {}, `${fmt(m.min_health * 100)}%`), editCell(m, 'fitness'), lead);
    if (cb.checked) tr.classList.add('sel');
    body.append(tr);
  }
  renderAdv();
  renderChrome();
}
// ---- inline editing of Fitness / Age cells
const CELL = {
  fitness: { label: 'fitness', show: (m) => fit2(m.fitness), start: (m) => Number(m.fitness).toFixed(2),
    attrs: { min: 0.01, max: 1, step: 0.01 }, hint: 'a number between 0.01 and 1.00' },
  age: { label: 'age', show: (m) => fmt(m.age, 0), start: (m) => String(m.age),
    attrs: { min: 0, max: 60, step: 1 }, hint: 'a whole number between 0 and 60' },
};
function parseCell(field, text, m) {
  const t = String(text).trim().replace(',', '.');
  const v = t === '' ? NaN : Number(t);
  const bad = (msg) => { throw new Error(msg); };
  if (field === 'fitness') {
    if (!Number.isFinite(v) || v < 0.01 || v > 1) bad(`Fitness must be a number between 0.01 and 1.00, not "${text}".`);
    return v;
  }
  if (!Number.isInteger(v) || v < 0 || v > 60) bad(`Age must be a whole number between 0 and 60, not "${text}".`);
  if (m.juvenile && v > 3) bad('A juvenile cannot be older than 3.');
  return v;
}
function editCell(m, field) {
  const c = CELL[field];
  const td = h('td', { class: 'cell' });
  td.append(h('button', { type: 'button', class: 'cell-edit', 'data-edit': true, disabled: readOnly() || S.busy,
    'data-cell': field, 'data-id': m.id, 'aria-label': `Edit ${c.label} of animal ${m.id} (now ${c.show(m)})`,
    title: `Click to edit ${c.label}`, onclick: () => startCellEdit(td, m, field) }, c.show(m)));
  return td;
}
function startCellEdit(td, m, field) {
  if (readOnly() || S.busy || td.querySelector('input')) return;
  const c = CELL[field];
  const input = h('input', { type: 'number', class: 'cell-input', ...c.attrs, value: c.start(m),
    'aria-label': `${c.label[0].toUpperCase()}${c.label.slice(1)} of animal ${m.id}, ${c.hint}. Enter saves, Escape cancels.` });
  let finished = false;
  const cancel = (refocus) => {
    if (finished) return;
    finished = true;
    renderHerd();
    if (refocus) focusCell(m.id, field);
  };
  const commit = async () => {
    let v;
    try { v = parseCell(field, input.value, m); } catch (e) {
      input.setAttribute('aria-invalid', 'true');
      toast(e.message);
      return;
    }
    if (String(v) === String(Number(c.start(m)))) { cancel(true); return; }
    finished = true;
    const res = await mutate((rev) => api('set_stats', chunkId(), rev, [m.id], field === 'fitness' ? v : null, field === 'age' ? v : null));
    if (!res) { finished = false; input.setAttribute('aria-invalid', 'true'); input.focus(); return; }
    focusCell(m.id, field);
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancel(true); }
    else if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); commit(); }
  });
  input.addEventListener('blur', () => { setTimeout(() => { if (!finished && !S.busy && document.activeElement !== input) cancel(false); }, 0); });
  clear(td);
  td.append(input);
  input.focus();
  input.select();
}
function focusCell(id, field) {
  $('herd-body').querySelector(`button[data-cell="${field}"][data-id="${id}"]`)?.focus();
}

function syncRowSel(cb) { cb.closest('tr')?.classList.toggle('sel', cb.checked); }

function closeHerd() {
  const wasOpen = !$('herd-panel').hidden;
  exitMove();
  S.checked = new Set();
  setSelected(null);
  S.herd = null;
  $('herd-panel').hidden = true;
  if (wasOpen && map) {
    map.invalidateSize({ animate: false });
  }
}

// ---------------------------------------------------------------- modals
const modalStack = [];
/** buttons: [{id,label,aria?,primary?,danger?,focus?,value?,onclick?(ctx) -> false keeps the modal open}] */
function openModal({ title, body, buttons }) {
  const opener = document.activeElement;
  const n = modalStack.length;
  const err = h('div', { class: 'modal-error', role: 'alert', hidden: true });
  const titleEl = h('h2', { id: `modal-title-${n}` }, title);
  const foot = h('div', { class: 'modal-foot' });
  const box = h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleEl.id },
    titleEl, h('div', { class: 'modal-body' }, body), err, foot);
  const back = h('div', { class: 'modal-back' }, box);
  let resolve;
  const done = new Promise((r) => { resolve = r; });
  const ctx = { el: box, done, buttons: {},
    setError(msg) { err.textContent = msg || ''; err.hidden = !msg; },
    close(value) {
      const i = modalStack.indexOf(ctx);
      if (i >= 0) modalStack.splice(i, 1);
      back.remove();
      if (opener && opener.focus && document.contains(opener)) opener.focus();
      resolve(value);
    } };
  for (const b of buttons) {
    const el = h('button', { type: 'button', id: b.id, class: b.primary ? 'primary' : b.danger ? 'danger' : '', 'aria-label': b.aria || b.label,
      onclick: async () => {
        if (b.onclick) {
          const all = Object.values(ctx.buttons);
          all.forEach((x) => { x.disabled = true; });
          ctx.setError('');
          let r;
          try { r = await b.onclick(ctx); } catch (e) { ctx.setError(e.message || String(e)); r = false; }
          all.forEach((x) => { x.disabled = false; });
          if (r === false) return;
        }
        ctx.close(b.value);
      } }, b.label);
    ctx.buttons[b.id] = el;
    foot.append(el);
  }
  box.addEventListener('keydown', (e) => { // keep Tab inside the dialog
    if (e.key !== 'Tab') return;
    const f = [...box.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled)')];
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  modalStack.push(ctx);
  $('modal-root').append(back);
  (buttons.find((b) => b.focus) ? ctx.buttons[buttons.find((b) => b.focus).id] : foot.querySelector('button'))?.focus();
  return ctx;
}

/** Resolves true on confirm, false on cancel / Escape. Cancel has focus (safe default). */
function confirmModal(title, message, { confirmLabel = 'Confirm', danger = false, extra = null } = {}) {
  const ctx = openModal({ title, body: [h('p', {}, message), extra], buttons: [
    { id: 'modal-cancel', label: 'Cancel', value: false, focus: true },
    { id: 'modal-confirm', label: confirmLabel, primary: !danger, danger, value: true },
  ] });
  return ctx.done.then((v) => !!v);
}

// ---------------------------------------------------------------- edit state / chrome
async function refreshState() {
  try { S.st = await api('get_state'); } catch (e) { S.st = { ...NO_EDIT_STATE }; }
  renderChrome();
}

function pendingCount() { return S.st ? S.st.changes.filter((c) => !c.undone).length : 0; }

function renderChrome() {
  const st = S.st;
  const ro = !st || st.read_only;
  const loaded = !!S.data;
  const locked = ro || !loaded || S.busy;
  for (const el of document.querySelectorAll('[data-edit]')) el.disabled = locked;
  $('undo-btn').disabled = locked || !st.can_undo;
  $('redo-btn').disabled = locked || !st.can_redo;
  $('save-btn').disabled = locked || !st.dirty;
  $('discard-btn').disabled = locked || !st.dirty && !st.can_undo && !st.can_redo;
  const n = pendingCount();
  const cb = $('changes-btn');
  cb.textContent = n ? `${n} change${n === 1 ? '' : 's'}` : 'No changes';
  cb.disabled = !st || !loaded;
  cb.setAttribute('aria-label', `Show change list (${n} unsaved)`);
  const roBanner = $('ro-banner');
  roBanner.hidden = !(st && st.read_only && S.save);
  roBanner.textContent = st && st.read_only ? `Read-only: ${st.read_only_reason || 'editing is disabled for this save.'}` : '';
  const nb = $('newest-banner');
  const stale = !!(S.save && st && st.is_newest_save === false);
  nb.hidden = !stale;
  nb.textContent = stale ? 'This is not your newest save'
    + (st.newest_save_path ? ` (newest: ${st.newest_save_path})` : '')
    + '. The game will probably load the newer one, so edits to this file may never show up in game.' : '';
  renderDrawer();
  renderHerdControls();
  if (map) map.invalidateSize({ animate: false });
}

function renderHerdControls() {
  const ro = readOnly();
  const n = S.checked.size;
  const rm = $('remove-btn');
  rm.disabled = ro || S.busy || n === 0;
  rm.textContent = n ? `Remove selected (${n})` : 'Remove selected';
  rm.setAttribute('aria-label', n ? `Remove ${n} selected animals` : 'Remove selected animals');
  $('fitness-btn').textContent = n ? `Set fitness… (${n})` : 'Set fitness…';
  $('fitness-btn').setAttribute('aria-label', n ? `Set fitness of ${n} selected animals` : 'Set fitness of the whole herd');
  const mv = $('move-btn');
  mv.setAttribute('aria-pressed', String(!!S.moving));
}

function renderDrawer() {
  const dr = $('changes-drawer');
  dr.hidden = !S.drawer;
  $('changes-btn').setAttribute('aria-expanded', String(S.drawer));
  if (!S.drawer) return;
  const list = $('changes-list');
  clear(list);
  const ch = S.st ? S.st.changes : [];
  $('changes-title').textContent = `Changes (${pendingCount()})`;
  if (!ch.length) list.append(h('li', { class: 'empty' }, 'No changes yet.'));
  for (const c of ch) {
    list.append(h('li', { class: c.undone ? 'undone' : '', title: c.undone ? 'Undone' : '' }, c.label));
  }
  list.scrollTop = list.scrollHeight;
}

// ---------------------------------------------------------------- mutations
const STALE_RE = /stale|changed in the meantime|refresh/i;

async function mutate(fn, { onError = null } = {}) {
  if (S.busy || readOnly() || !S.data) return null;
  S.busy = true;
  renderChrome();
  try {
    const res = await fn(S.st.rev);
    await afterChange(res.map, res.herd || null);
    return res;
  } catch (e) {
    const msg = e.message || String(e);
    if (onError) onError(msg); else toast(msg);
    if (STALE_RE.test(msg)) { try { await afterChange(null); } catch (e2) { /* keep the first error visible */ } }
    return null;
  } finally {
    S.busy = false;
    renderChrome();
  }
}

/** Redraw from a fresh map (the one returned by a mutation, or re-fetched) and keep the herd open. */
async function afterChange(newMap, hint = null) {
  const prev = S.herd ? { leader: S.herd.leader, species: S.herd.species, index: S.herd.index } : null;
  exitMove();
  S.checked = new Set();
  const known = new Set(S.data.species.map((x) => x.key));
  const chunk = S.data.chunk;
  S.data = newMap || await api('get_map', chunk);
  for (const sp of S.data.species) if (!known.has(sp.key)) S.visible.add(sp.key);
  await refreshState();
  S.selected = null;
  updateStatus();
  buildSpeciesMenu();
  if ($('live-toggle').checked) {
    S.points = await api('get_animal_points', chunk);
    S.serverCal = structuredClone(S.savedCal);
  }
  redraw();
  if (prev) await reselect(prev, hint);
}

async function reselect(prev, hint) {
  const has = (d) => d && d.members.some((m) => m.id === prev.leader);
  let found = has(hint) ? hint : null;
  if (!found) {
    const order = S.data.herds.filter((x) => x.species === prev.species)
      .sort((a, b) => (a.index === prev.index ? -1 : b.index === prev.index ? 1 : a.index - b.index));
    for (const hd of order) {
      const d = await api('get_herd', S.data.chunk, hd.index);
      if (has(d)) { found = d; break; }
    }
  }
  if (found) await selectHerd(found.index, found);
  else closeHerd();
}

const chunkId = () => S.data.chunk;
const undo = () => mutate((rev) => api('undo', rev));
const redo = () => mutate((rev) => api('redo', rev));
const healMap = () => mutate((rev) => api('heal', chunkId(), rev, 'map', null));
const healHerd = () => mutate((rev) => api('heal', chunkId(), rev, 'herd', S.herd.index));
const makeLeader = (id) => mutate((rev) => api('set_leader', chunkId(), rev, S.herd.index, id));

async function quickAdd() {
  const num = (id) => Math.max(0, Math.min(99, parseInt($(id).value, 10) || 0));
  const [f, m, j] = [num('qa-f'), num('qa-m'), num('qa-j')];
  if (!f && !m && !j) { toast('Enter how many females, males or juveniles to add.'); return; }
  const res = await mutate((rev) => api('quick_add', chunkId(), rev, S.herd.index, f, m, j));
  if (res) for (const id of ['qa-f', 'qa-m', 'qa-j']) $(id).value = '0';
}

async function advancedAdd() {
  const specs = S.adv.map((r) => {
    const sp = { sex: r.sex, adult: r.adult };
    if (r.age !== '' && !Number.isNaN(Number(r.age))) sp.age = Number(r.age);
    if (r.template !== '') sp.template_id = Number(r.template);
    return sp;
  });
  const res = await mutate((rev) => api('add_animals', chunkId(), rev, S.herd.index, specs));
  if (res) { S.adv = [{ sex: 'F', adult: true, age: '', template: '' }]; if (S.herd) renderAdv(); }
}

function renderAdv() {
  const body = $('adv-body');
  clear(body);
  const ids = new Set((S.herd ? S.herd.members : []).map((m) => String(m.id)));
  S.adv.forEach((r, i) => {
    if (r.template !== '' && !ids.has(String(r.template))) r.template = '';
    const sex = h('select', { 'aria-label': `Row ${i + 1} sex` }, h('option', { value: 'F' }, 'F'), h('option', { value: 'M' }, 'M'));
    sex.value = r.sex;
    sex.addEventListener('change', () => { r.sex = sex.value; });
    const adult = h('input', { type: 'checkbox', 'aria-label': `Row ${i + 1} adult` });
    adult.checked = r.adult;
    adult.addEventListener('change', () => { r.adult = adult.checked; });
    const age = h('input', { type: 'number', min: 0, max: 40, step: 0.5, placeholder: 'auto', 'aria-label': `Row ${i + 1} age` });
    age.value = r.age;
    age.addEventListener('input', () => { r.age = age.value; });
    const tpl = h('select', { class: 'tpl', 'aria-label': `Row ${i + 1} template animal` }, h('option', { value: '' }, 'auto'),
      (S.herd ? S.herd.members : []).map((m) => h('option', { value: String(m.id) },
        `#${m.id} ${m.sex} ${m.juvenile ? 'juv' : 'adult'} ${fmt(m.age, 1)}`)));
    tpl.value = String(r.template);
    tpl.addEventListener('change', () => { r.template = tpl.value; });
    const del = h('button', { type: 'button', 'aria-label': `Remove row ${i + 1}`, 'data-edit': true,
      onclick: () => { S.adv.splice(i, 1); if (!S.adv.length) S.adv.push({ sex: 'F', adult: true, age: '', template: '' }); renderAdv(); renderChrome(); } }, '×');
    for (const el of [sex, adult, age, tpl]) el.setAttribute('data-edit', '');
    body.append(h('tr', {}, h('td', {}, sex), h('td', {}, adult), h('td', {}, age), h('td', {}, tpl), h('td', {}, del)));
  });
}

async function openFitnessDialog() {
  if (!S.herd || readOnly() || S.busy) return;
  const d = S.herd;
  const ids = [...S.checked];
  const target = ids.length ? `${ids.length} selected animal${ids.length === 1 ? '' : 's'}` : `all ${d.members.length} animals in this herd`;
  const mode = (v, label, checked) => h('label', { class: 'radio' }, h('input', { type: 'radio', name: 'fit-mode', value: v, checked }), label);
  const num = (id, label, val) => h('label', { class: 'fld' }, label,
    h('input', { type: 'number', id, min: 0.01, max: 1, step: 0.01, value: val, 'aria-label': label }));
  const single = h('div', { class: 'fit-row', id: 'fit-single' }, num('fit-value', 'Fitness', '0.95'));
  const range = h('div', { class: 'fit-row', id: 'fit-range', hidden: true }, num('fit-low', 'From', '0.60'), num('fit-high', 'to', '0.90'));
  const modeBox = h('div', { class: 'fit-modes', role: 'radiogroup', 'aria-label': 'How to set fitness' },
    mode('value', 'One value', true), mode('range', 'Random range', false));
  const sync = () => {
    const r = modeBox.querySelector('input:checked').value === 'range';
    single.hidden = r; range.hidden = !r;
  };
  modeBox.addEventListener('change', sync);
  const body = [h('p', {}, `Set fitness on ${target} of ${d.name} #${d.index}.`), modeBox, single, range,
    h('p', { class: 'note' }, 'Fitness is between 0.01 and 1.00. You can undo this until you save.')];
  const ctx = openModal({ title: 'Set fitness', body, buttons: [
    { id: 'fit-cancel', label: 'Cancel', value: false },
    { id: 'fit-apply', label: 'Apply', aria: 'Apply fitness', primary: true, value: true, onclick: async (c) => {
      const range = modeBox.querySelector('input:checked').value === 'range';
      const rd = (id) => { const t = $(id).value.trim().replace(',', '.'); return t === '' ? NaN : Number(t); };
      const bad = (v) => !Number.isFinite(v) || v < 0.01 || v > 1;
      let v = null, lo = null, hi = null;
      if (range) {
        lo = rd('fit-low'); hi = rd('fit-high');
        if (bad(lo) || bad(hi)) { c.setError('Both ends of the range must be numbers between 0.01 and 1.00.'); return false; }
        if (lo > hi) { c.setError('The low end of the range must not be above the high end.'); return false; }
      } else {
        v = rd('fit-value');
        if (bad(v)) { c.setError('Fitness must be a number between 0.01 and 1.00.'); return false; }
      }
      const res = await mutate((rev) => api('set_herd_fitness', chunkId(), rev, d.index, v, lo, hi, ids.length ? ids : null),
        { onError: (m) => c.setError(m) });
      return res ? true : false;
    } },
  ] });
  ctx.el.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.tagName === 'INPUT' && e.target.type === 'number') { e.preventDefault(); ctx.buttons['fit-apply'].click(); }
  });
  $('fit-value').focus();
  $('fit-value').select();
}

// ---------------------------------------------------------------- population tools (M3)
const POP_INCLUDE = [['mixed', 'Mixed herds'], ['bachelor', 'Bachelor herds'], ['single', 'Single animals']];
const POP_PICK = [['random', 'Random animals'], ['oldest', 'Oldest first'], ['lowest_fitness', 'Lowest fitness first'], ['highest_fitness', 'Highest fitness first']];
const pctF = (name, min, max, def) => ({ k: 'value', name, label: name, unit: '%', min, max, step: 1, def });
const cntF = (name, def) => ({ k: 'value', name, label: name, unit: 'animals', min: 1, max: 100000, step: 1, int: true, def });
const rngF = (lo, hi) => [{ k: 'low', name: 'The low end', label: 'From', unit: 'animals', min: 1, max: 500, step: 1, int: true, def: lo },
  { k: 'high', name: 'The high end', label: 'to', unit: 'animals', min: 1, max: 500, step: 1, int: true, def: hi }];
const fitF = (label, def, extra = {}) => ({ k: 'value', name: 'Fitness', label, min: 0.01, max: 1, step: 0.01, def, ...extra });
const POP_OPS = {
  grow: { label: 'Grow', modes: [
    { v: 'by_percent', label: 'By percent', fields: [pctF('Percent', 1, 500, 20)],
      help: 'Adds this many percent more animals. The new animals are spread over the herds in proportion to herd size, and each herd keeps its mix of females, males and juveniles.' },
    { v: 'by_count', label: 'By count', fields: [cntF('Count', 50)],
      help: 'Adds this many animals in total, spread over the herds in proportion to herd size. Each herd keeps its mix of females, males and juveniles.' },
    { v: 'to_range', label: 'Herds to size range', fields: rngF(10, 15),
      help: 'Every herd smaller than the low end is topped up to a random size between the two numbers. Herds that are already big enough are left alone.' },
  ] },
  shrink: { label: 'Shrink', modes: [
    { v: 'by_percent', label: 'By percent', fields: [pctF('Percent', 1, 100, 20)],
      help: 'Removes this many percent of the animals, spread over the herds in proportion to herd size. A herd leader is never removed unless the whole herd goes.' },
    { v: 'by_count', label: 'By count', fields: [cntF('Count', 50)],
      help: 'Removes this many animals in total, spread over the herds in proportion to herd size. A herd leader is never removed.' },
    { v: 'to_range', label: 'Herds down to size range', fields: rngF(8, 12),
      help: 'Every herd bigger than the high end is cut down to a random size between the two numbers. Herds that are already small enough are left alone.' },
  ] },
  fitness: { label: 'Fitness', modes: [
    { v: 'set', label: 'Set to', fields: [fitF('Set everyone to', 0.8)], help: 'Gives every selected animal exactly this fitness (0.01 to 1.00).' },
    { v: 'add', label: 'Add', fields: [fitF('Add', 0.1, { min: -0.99, max: 0.99, nonzero: true, range: 'between -0.99 and 0.99 (not 0)' })],
      help: 'Adds this to every animal\'s fitness. Use a negative number to lower it. The result always stays between 0.01 and 1.00.' },
    { v: 'multiply', label: 'Multiply', fields: [fitF('Multiply by', 1.1, { min: 0.1, max: 10, range: 'between 0.10 and 10' })],
      help: 'Multiplies every animal\'s fitness by this number, for example 1.10 for 10% better. The result stays between 0.01 and 1.00.' },
    { v: 'random', label: 'Random between', fields: [
      { k: 'low', name: 'The low end', label: 'From', min: 0.01, max: 1, step: 0.01, def: 0.5 },
      { k: 'high', name: 'The high end', label: 'to', min: 0.01, max: 1, step: 0.01, def: 0.9 }],
      help: 'Gives each animal its own random fitness between the two numbers.' },
    { v: 'raise_to_min', label: 'Raise everyone below X to X', fields: [fitF('Raise everyone below', 0.6)],
      help: 'Animals below this fitness are lifted up to it. Animals already at or above it are not touched.' },
  ] },
};
const OP_HELP = {
  grow: 'Make the selected species more numerous.',
  shrink: 'Make the selected species less numerous.',
  fitness: 'Change how fit the selected species are. Fitter animals are stronger and have better trophy quality.',
};

async function openPopulationDialog() {
  if (!S.data || readOnly() || S.busy) return;
  const chunk = S.data.chunk;
  const summary = await api('get_species_summary', chunk);
  const P = { op: 'grow', species: new Set(summary.map((s) => s.key)), mode: { grow: 'by_percent', shrink: 'by_percent', fitness: 'set' },
    vals: {}, include: { mixed: true, bachelor: true, single: true }, pick: 'random', minHerd: '1' };
  let fresh = null;       // { sig } of the preview currently shown and valid
  let seq = 0, timer = null;
  const modeDef = () => POP_OPS[P.op].modes.find((m) => m.v === P.mode[P.op]);
  const valKey = (f) => `${P.op}.${P.mode[P.op]}.${f.k}`;
  const valOf = (f) => (valKey(f) in P.vals ? P.vals[valKey(f)] : String(f.def));

  // -- left: species checklist
  const spList = h('ul', { id: 'pop-species', class: 'pop-species' });
  const spBoxes = new Map();
  for (const s of summary) {
    const cb = h('input', { type: 'checkbox', checked: true, 'aria-label': `${s.name}, ${fmt(s.total)} animals, mean fitness ${fit2(s.mean_fitness)}` });
    cb.addEventListener('change', () => { if (cb.checked) P.species.add(s.key); else P.species.delete(s.key); changed(); });
    spBoxes.set(s.key, cb);
    spList.append(h('li', {}, h('label', {}, cb, h('span', { class: 'sp-name' }, s.name),
      h('span', { class: 'sp-count' }, fmt(s.total)), h('span', { class: 'sp-fit', title: 'Mean fitness' }, fit2(s.mean_fitness)))));
  }
  const setAll = (on) => { P.species = new Set(on ? summary.map((s) => s.key) : []); for (const [k, cb] of spBoxes) cb.checked = P.species.has(k); changed(); };
  const left = h('div', { class: 'pop-left' },
    h('h3', {}, 'Species'),
    h('div', { class: 'menu-actions' },
      h('button', { type: 'button', id: 'pop-sp-all', onclick: () => setAll(true) }, 'All'),
      h('button', { type: 'button', id: 'pop-sp-none', onclick: () => setAll(false) }, 'None')),
    h('div', { class: 'pop-sp-head note' }, h('span', { class: 'sp-name' }, 'Species'), h('span', { class: 'sp-count' }, 'Animals'), h('span', { class: 'sp-fit' }, 'Fitness')),
    spList);

  // -- right: tabs, controls, preview
  const tabs = h('div', { class: 'pop-tabs', role: 'tablist', 'aria-label': 'Operation' });
  const tabBtns = {};
  for (const [op, def] of Object.entries(POP_OPS)) {
    const b = h('button', { type: 'button', role: 'tab', id: `pop-tab-${op}`, 'aria-controls': 'pop-panel',
      onclick: () => { P.op = op; renderControls(); changed(); } }, def.label);
    tabBtns[op] = b;
    tabs.append(b);
  }
  tabs.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const ops = Object.keys(POP_OPS);
    const i = (ops.indexOf(P.op) + (e.key === 'ArrowRight' ? 1 : ops.length - 1)) % ops.length;
    e.preventDefault();
    tabBtns[ops[i]].click();
    tabBtns[ops[i]].focus();
  });
  const panel = h('div', { id: 'pop-panel', role: 'tabpanel', class: 'pop-panel' });
  const msg = h('p', { id: 'pop-msg', class: 'pop-msg', role: 'alert', hidden: true });
  const status = h('p', { id: 'pop-status', class: 'note', 'aria-live': 'polite' });
  const prevBox = h('div', { id: 'pop-preview', class: 'pop-preview' });
  const right = h('div', { class: 'pop-right' }, tabs, panel, msg, h('h3', {}, 'Preview'), status, prevBox);

  function renderControls() {
    for (const [op, b] of Object.entries(tabBtns)) { b.setAttribute('aria-selected', String(op === P.op)); b.tabIndex = op === P.op ? 0 : -1; }
    panel.setAttribute('aria-labelledby', `pop-tab-${P.op}`);
    clear(panel);
    const def = POP_OPS[P.op];
    const mode = h('div', { class: 'fit-modes pop-modes', role: 'radiogroup', 'aria-label': `${def.label} mode` });
    for (const m of def.modes) {
      const r = h('input', { type: 'radio', name: 'pop-mode', value: m.v, checked: m.v === P.mode[P.op] });
      r.addEventListener('change', () => { P.mode[P.op] = m.v; renderControls(); changed(); });
      mode.append(h('label', { class: 'radio' }, r, m.label));
    }
    const md = modeDef();
    const fields = h('div', { class: 'fit-row pop-fields' });
    for (const f of md.fields) {
      const inp = h('input', { type: 'number', id: `pop-f-${f.k}`, min: f.min, max: f.max, step: f.step, value: valOf(f), 'aria-label': f.name });
      inp.addEventListener('input', () => { P.vals[valKey(f)] = inp.value; changed(); });
      fields.append(h('label', { class: 'fld' }, f.label, inp, f.unit ? h('span', { class: 'note' }, f.unit) : null));
    }
    panel.append(h('p', { class: 'note' }, OP_HELP[P.op]), mode, fields, h('p', { class: 'note pop-help', id: 'pop-help' }, md.help));
    if (P.op === 'shrink') {
      const pick = h('select', { id: 'pop-pick', 'aria-label': 'Remove first' }, POP_PICK.map(([v, l]) => h('option', { value: v }, l)));
      pick.value = P.pick;
      pick.addEventListener('change', () => { P.pick = pick.value; changed(); });
      const mh = h('input', { type: 'number', id: 'pop-minherd', min: 1, max: 100, step: 1, value: P.minHerd, 'aria-label': 'Minimum herd size' });
      mh.addEventListener('input', () => { P.minHerd = mh.value; changed(); });
      panel.append(h('div', { class: 'fit-row' }, h('label', { class: 'fld' }, 'Remove first', pick), h('label', { class: 'fld' }, 'Never go below', mh, h('span', { class: 'note' }, 'animals per herd'))));
    }
    const inc = h('div', { class: 'fit-row pop-include', role: 'group', 'aria-label': 'Herd types' }, h('span', { class: 'note' }, 'Herd types:'));
    for (const [k, l] of POP_INCLUDE) {
      const cb = h('input', { type: 'checkbox', checked: P.include[k], 'aria-label': l });
      cb.addEventListener('change', () => { P.include[k] = cb.checked; changed(); });
      inc.append(h('label', { class: 'fld' }, cb, l));
    }
    panel.append(inc);
  }

  /** Reads the inputs; returns { params } or { error }. */
  function collect() {
    if (!P.species.size) return { error: 'Pick at least one species.' };
    if (!POP_INCLUDE.some(([k]) => P.include[k])) return { error: 'Pick at least one herd type.' };
    const md = modeDef();
    const params = { mode: md.v, include: POP_INCLUDE.map(([k]) => k).filter((k) => P.include[k]) };
    const bad = [];
    for (const f of md.fields) {
      const t = valOf(f).trim().replace(',', '.');
      const v = t === '' ? NaN : Number(t);
      const fmtRange = f.range || (f.step < 1 ? `between ${f.min.toFixed(2)} and ${f.max.toFixed(2)}` : `between ${fmt(f.min)} and ${fmt(f.max)}`);
      let err = null;
      if (!Number.isFinite(v)) err = `${f.name} must be a number ${fmtRange}.`;
      else if (v < f.min || v > f.max || (f.nonzero && v === 0)) err = `${f.name} must be ${fmtRange}.`;
      else if (f.int && !Number.isInteger(v)) err = `${f.name} must be a whole number ${fmtRange}.`;
      document.getElementById(`pop-f-${f.k}`)?.setAttribute('aria-invalid', err ? 'true' : 'false');
      if (err) bad.push(err); else params[f.k] = v;
    }
    if (bad.length) return { error: bad[0] };
    if ('low' in params && params.low > params.high) {
      document.getElementById('pop-f-low')?.setAttribute('aria-invalid', 'true');
      return { error: `${md.fields[0].name} must not be above ${md.fields[1].name.toLowerCase()} (${fmt(params.low, md.fields[0].step < 1 ? 2 : 0)} > ${fmt(params.high, md.fields[1].step < 1 ? 2 : 0)}).` };
    }
    if (P.op === 'shrink') {
      const mh = Number(P.minHerd);
      if (P.minHerd.trim() === '' || !Number.isInteger(mh) || mh < 1 || mh > 100) return { error: 'Minimum herd size must be a whole number between 1 and 100.' };
      params.pick = P.pick;
      params.min_herd_size = mh;
      params.keep_juveniles_ratio = true;
    }
    if (P.op === 'grow') params.mix = 'herd';
    return { params };
  }
  const signature = (c) => JSON.stringify([P.op, [...P.species].sort(), c.params]);

  const applyBtn = () => ctx.buttons['pop-apply'];
  const syncApply = () => { if (applyBtn()) applyBtn().disabled = !fresh; };
  function showMsg(text) { msg.textContent = text || ''; msg.hidden = !text; }

  function changed() {
    fresh = null;
    seq += 1;
    clearTimeout(timer);
    syncApply();
    const c = collect();
    if (c.error) { showMsg(c.error); status.textContent = ''; clear(prevBox); return; }
    showMsg('');
    status.textContent = 'Calculating preview…';
    const mine = seq;
    timer = setTimeout(() => runPreview(c, mine), 300);
  }

  async function runPreview(c, mine) {
    let res;
    try { res = await api('preview_population', chunk, P.op, [...P.species], c.params); }
    catch (e) { if (mine === seq) { showMsg(e.message || String(e)); status.textContent = ''; clear(prevBox); } return; }
    if (mine !== seq) return; // inputs changed while we waited
    renderPreview(res);
    const nothing = !res.animals_added && !res.animals_removed && !res.animals_changed;
    if (nothing) { showMsg('This would not change anything. Try different numbers or more herd types.'); status.textContent = ''; return; }
    status.textContent = 'Preview is up to date. Nothing has been changed yet.';
    fresh = { sig: signature(c) };
    syncApply();
  }

  function renderPreview(res) {
    clear(prevBox);
    const cell = (b, a, d = 0) => {
      const same = Math.abs(a - b) < (d ? 0.005 : 0.5);
      const sign = a > b ? 'up' : 'down';
      return h('td', { class: same ? '' : sign }, same ? fmt(b, d) : `${fmt(b, d)} → ${fmt(a, d)}`);
    };
    const rows = res.per_species.map((s) => h('tr', { 'data-species': s.key },
      h('th', { scope: 'row' }, s.name), cell(s.before.total, s.after.total), cell(s.before.F, s.after.F), cell(s.before.M, s.after.M),
      cell(s.before.juvenile, s.after.juvenile), cell(s.before.mean_fitness, s.after.mean_fitness, 2)));
    prevBox.append(
      h('div', { id: 'pop-summary', class: 'pop-summary' },
        h('span', {}, 'Herds touched ', h('b', {}, fmt(res.herds_touched))),
        h('span', {}, 'Animals added ', h('b', {}, fmt(res.animals_added))),
        h('span', {}, 'removed ', h('b', {}, fmt(res.animals_removed))),
        h('span', {}, 'changed ', h('b', {}, fmt(res.animals_changed)))),
      h('div', { class: 'pop-table-wrap' }, h('table', { class: 'cmp', id: 'pop-table', 'aria-label': 'Preview per species' },
        h('thead', {}, h('tr', {}, ['Species', 'Total', 'F', 'M', 'Juv', 'Mean fitness'].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, rows))));
  }

  const body = h('div', { class: 'pop' }, left, right);
  const ctx = openModal({ title: 'Population tools', body, buttons: [
    { id: 'pop-close', label: 'Close', value: false },
    { id: 'pop-apply', label: 'Apply', aria: 'Apply population change', primary: true, value: true, onclick: async (c) => {
      const col = collect();
      if (col.error || !fresh || fresh.sig !== signature(col)) { c.setError('The preview is out of date. Wait for it to refresh.'); setTimeout(syncApply, 0); return false; }
      const res = await mutate((rev) => api('apply_population', chunk, rev, P.op, [...P.species], col.params), { onError: (m) => c.setError(m) });
      if (!res) { setTimeout(syncApply, 0); return false; }
      toast(res.change ? res.change.label : 'Population updated.', 'ok');
      return true;
    } },
  ] });
  ctx.el.classList.add('modal-wide');
  ctx.el.id = 'pop-dialog';
  const origClose = ctx.close;
  ctx.close = (v) => { clearTimeout(timer); seq += 1; origClose(v); };
  syncApply();
  renderControls();
  changed();
  tabBtns[P.op].focus();
}

async function removeSelected() {
  if (!S.herd || !S.checked.size) return;
  const ids = [...S.checked];
  const d = S.herd;
  const whole = ids.length === d.members.length;
  if (!whole && S.checked.has(d.leader)) {
    toast(`Animal ${d.leader} is the herd leader. Make another animal the leader first, or select the whole herd.`);
    return;
  }
  const ok = await confirmModal('Remove animals?',
    `Remove ${ids.length} animal${ids.length === 1 ? '' : 's'} from ${d.name} #${d.index}`
    + (whole ? ' (this removes the whole herd)' : '') + '? You can undo this until you save.',
    { confirmLabel: `Remove ${ids.length}`, danger: true });
  if (!ok) return;
  await mutate((rev) => api('remove_animals', chunkId(), rev, ids));
}

// ---------------------------------------------------------------- move herd mode
let moveLayer = null;
const distFmt = (m) => `${fmt(m, m < 100 ? 1 : 0)} m`;

function enterMove() {
  if (!S.herd || readOnly() || S.busy || S.moving) return;
  const d = S.herd;
  const origin = herdLatLng({ x_m: d.x_m, y_m: d.y_m });
  map.invalidateSize({ animate: false });
  { // keep the handle clear of the panel / map edges
    const pt = map.latLngToContainerPoint(origin), sz = map.getSize(), pad = 90;
    const dx = Math.min(0, sz.x - pad - pt.x) + Math.max(0, pad - pt.x);
    const dy = Math.min(0, sz.y - pad - pt.y) + Math.max(0, pad - pt.y);
    if (dx || dy) map.panBy([-dx, -dy], { animate: false });
  }
  S.moving = { index: d.index, dx: 0, dy: 0 };
  moveLayer = L.layerGroup().addTo(map);
  const line = L.polyline([origin, origin], { color: '#5aa9ff', weight: 2, dashArray: '6 5', interactive: false }).addTo(moveLayer);
  const icon = L.divIcon({ className: '', html: h('div', { class: 'move-handle', 'data-testid': 'move-handle', role: 'img',
    'aria-label': 'Herd position handle, drag to move' }), iconSize: [26, 26], iconAnchor: [13, 13] });
  const handle = L.marker(origin, { draggable: true, icon, keyboard: false, zIndexOffset: 2000 }).addTo(moveLayer);
  const upd = () => {
    const ll = handle.getLatLng();
    const [x, y] = imageToWorld(S.cal, ll.lng, S.size[1] - ll.lat);
    S.moving.dx = Math.round((x - d.x_m) * 10) / 10;
    S.moving.dy = Math.round((y - d.y_m) * 10) / 10;
    const dist = Math.hypot(S.moving.dx, S.moving.dy);
    line.setLatLngs([origin, ll]);
    $('move-text').textContent = `Moving herd #${d.index}: ${distFmt(dist)} (dx ${fmt(S.moving.dx, 1)} m, dy ${fmt(S.moving.dy, 1)} m)`;
    $('move-apply').disabled = dist < 0.1 || readOnly();
  };
  handle.on('drag', upd);
  handle.on('dragend', upd);
  $('move-text').textContent = 'Drag the herd marker to a new position.';
  $('move-apply').disabled = true;
  $('move-bar').hidden = false;
  renderHerdControls();
}

function exitMove() {
  if (moveLayer && map) { map.removeLayer(moveLayer); }
  moveLayer = null;
  S.moving = null;
  $('move-bar').hidden = true;
  renderHerdControls();
}

async function applyMove() {
  const mv = S.moving;
  if (!mv || !S.herd) return;
  await mutate((rev) => api('move_herd', chunkId(), rev, mv.index, mv.dx, mv.dy, 0));
}

// ---------------------------------------------------------------- save / backups
const speciesLine = (t) => `${t.total} (${t.F}F ${t.M}M ${t.juvenile} juv)`;

async function openSavePreview() {
  if (!S.st?.dirty || S.busy) return;
  const groups = [];
  for (const [chunk, base] of S.baselines) {
    const cur = chunk === S.data.chunk ? S.data : await api('get_map', chunk);
    const before = new Map(base.species.map((x) => [x.key, x]));
    const after = new Map(cur.species.map((x) => [x.key, x]));
    const zero = { total: 0, F: 0, M: 0, juvenile: 0 };
    const rows = [];
    for (const key of new Set([...before.keys(), ...after.keys()])) {
      const b = before.get(key) || zero, a = after.get(key) || zero;
      if (b.total === a.total && b.F === a.F && b.M === a.M && b.juvenile === a.juvenile) continue;
      rows.push({ name: (after.get(key) || before.get(key)).name, b, a });
    }
    groups.push({ chunk, name: cur.display_name || base.name, rows });
  }
  const applied = S.st.changes.filter((c) => !c.undone);
  const undone = S.st.changes.length - applied.length;
  const body = [
    h('p', {}, 'These changes will be written to the save file. A backup of the current file is made first.'),
    h('p', { class: 'note' }, 'Make sure Way of the Hunter 2 is closed before saving.'),
    h('h3', {}, `Changes (${applied.length})`),
    h('ul', { id: 'preview-changes' }, applied.map((c) => h('li', {}, c.label))),
    undone ? h('p', { class: 'note' }, `${undone} undone change${undone === 1 ? ' is' : 's are'} not included.`) : null,
    h('h3', {}, 'Animals per species'),
  ];
  const any = groups.some((g) => g.rows.length);
  if (!any) body.push(h('p', { class: 'note' }, 'No population count changes (heals, leaders, moves, fitness and age only).'));
  for (const g of groups) {
    if (!g.rows.length) continue;
    if (groups.length > 1) body.push(h('p', {}, g.name));
    body.push(h('table', { class: 'cmp', 'data-testid': 'species-compare' },
      h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Species'), h('th', { scope: 'col' }, 'Before'),
        h('th', { scope: 'col' }, 'After'), h('th', { scope: 'col' }, 'Change'))),
      h('tbody', {}, g.rows.map((r) => {
        const dlt = r.a.total - r.b.total;
        return h('tr', {}, h('td', {}, r.name), h('td', {}, speciesLine(r.b)), h('td', {}, speciesLine(r.a)),
          h('td', { class: dlt > 0 ? 'up' : dlt < 0 ? 'down' : '' }, dlt > 0 ? `+${dlt}` : String(dlt)));
      }))));
  }
  const ctx = openModal({ title: 'Save changes', body, buttons: [
    { id: 'save-cancel', label: 'Cancel', value: false },
    { id: 'save-confirm', label: 'Save to file', aria: 'Confirm save to file', primary: true, focus: true, onclick: async () => {
      const res = await api('save', S.st.rev);
      if (!res || res.ok === false || (res.problems && res.problems.length)) {
        ctx.setError(`Not saved: ${(res && res.problems && res.problems.join('; ')) || 'the save was refused.'}`);
        return false;
      }
      S.baselines = new Map();
      captureBaseline(S.data);
      await refreshState();
      toast(`Saved. Backup of the previous file: ${res.backup}`, 'ok', 14000);
      return true;
    } },
  ] });
}

async function loadBackups() {
  const ul = $('backups-list');
  clear(ul);
  if (!S.save) { ul.append(h('li', { class: 'note' }, 'Open a save first.')); return; }
  let list;
  try { list = await api('list_backups'); } catch (e) { ul.append(h('li', { class: 'note' }, e.message || String(e))); return; }
  if (!list.length) ul.append(h('li', { class: 'note' }, 'No backups yet.'));
  for (const b of list) {
    ul.append(h('li', {},
      h('div', { class: 'bk-info' }, h('span', {}, b.label ? `${b.created} · ${b.label}` : b.created),
        h('span', { class: 'note', title: b.path }, `${(b.size / 1048576).toFixed(1)} MB · ${b.path}`)),
      h('button', { type: 'button', 'aria-label': `Restore backup from ${b.created}`, onclick: () => restoreBackup(b) }, 'Restore')));
  }
}

async function restoreBackup(b) {
  const ok = await confirmModal('Restore this backup?',
    `Restore the backup from ${b.created}${b.label ? ` (${b.label})` : ''}? The current save file is backed up first.`
    + (S.st?.dirty ? ' Your unsaved changes in the editor will be lost.' : ''),
    { confirmLabel: 'Restore', danger: true });
  if (!ok) return;
  $('backups-menu').open = false;
  const res = await api('restore_backup', b.id);
  if (!res || res.ok === false) { toast('The backup could not be restored.'); return; }
  toast(`Restored ${res.restored_from}. Previous file kept at ${res.safety_backup}`, 'ok', 14000);
  await openSave(S.save.path);
}

async function discardAll() {
  const n = pendingCount();
  const ok = await confirmModal('Discard all changes?',
    `Discard ${n} unsaved change${n === 1 ? '' : 's'}? The save file was not touched, so nothing on disk changes.`,
    { confirmLabel: 'Discard all', danger: true });
  if (ok) await mutate((rev) => api('discard_all', rev));
}

const inField = (t) => !!t && (t.isContentEditable || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA'
  || (t.tagName === 'INPUT' && t.type !== 'checkbox' && t.type !== 'button'));

// ---------------------------------------------------------------- calibration nudge
const pct = (p) => ({ label: `${p > 0 ? '+' : '−'}${Math.abs(p)}%`, aria: `${p > 0 ? '+' : ''}${p}%`,
  apply: (c) => { c.cm_per_px *= 1 + p / 100; } });
const px = (axis, d) => ({ label: `${d > 0 ? '+' : '−'}${Math.abs(d)}`, aria: `${d > 0 ? '+' : ''}${d} px`,
  apply: (c) => { c.origin_px[axis] += d; } });
const CAL_FIELDS = [
  { id: 'scale', label: 'Scale', show: (c) => `${fmt(c.cm_per_px, 1)} cm/px`, steps: [pct(-5), pct(-0.5), pct(0.5), pct(5)] },
  { id: 'ox', label: 'Origin x', show: (c) => `${fmt(c.origin_px[0], 0)} px`, steps: [px(0, -10), px(0, -1), px(0, 1), px(0, 10)] },
  { id: 'oy', label: 'Origin y', show: (c) => `${fmt(c.origin_px[1], 0)} px`, steps: [px(1, -10), px(1, -1), px(1, 1), px(1, 10)] },
];

function buildCalibRows() {
  const box = $('calib-rows');
  clear(box);
  for (const f of CAL_FIELDS) {
    const val = h('span', { class: 'val', id: `cal-${f.id}` });
    const btns = h('span', { class: 'btns' }, f.steps.map((st) => h('button', {
      type: 'button', 'aria-label': `${f.label} ${st.aria}`,
      onclick: () => { st.apply(S.cal); onCalChanged(); },
    }, st.label)));
    box.append(h('div', { class: 'calib-row' }, h('span', {}, f.label), val, btns));
  }
  refreshCalibValues();
}
function refreshCalibValues() {
  if (!S.cal) return;
  for (const f of CAL_FIELDS) $(`cal-${f.id}`).textContent = f.show(S.cal);
  const dirty = JSON.stringify(S.cal) !== JSON.stringify(S.savedCal);
  $('calib-save').disabled = !dirty;
  $('calib-reset').disabled = !dirty;
  $('calib-note').textContent = dirty ? 'Unsaved changes.' : 'Nudge until herds sit on the right terrain.';
}
function onCalChanged() { refreshCalibValues(); redraw(); }

function toggleCalib(show) {
  const panel = $('calib-panel');
  panel.hidden = !(show ?? panel.hidden);
  $('calib-btn').setAttribute('aria-expanded', String(!panel.hidden));
}

const saveCalibration = guard(async () => {
  const [ox, oy] = S.cal.origin_px;
  const res = await api('set_calibration', S.data.chunk, S.cal.cm_per_px, ox, oy);
  S.cal = structuredClone(res);
  S.savedCal = structuredClone(res);
  refreshCalibValues();
  redraw();
});

// ---------------------------------------------------------------- first-run setup
async function openSetupDialog() {
  const st = await api('setup_status');
  const native = (name) => !!window.pywebview?.api?.[name];
  const field = (id, label, value, picker, placeholder) => {
    const input = h('input', { type: 'text', id, spellcheck: 'false', value, placeholder, 'aria-label': label });
    const browse = native(picker) && h('button', { type: 'button', 'aria-label': `Browse for the ${label.toLowerCase()}`,
      onclick: guard(async () => { const p = await api(picker); if (p) input.value = p; }) }, 'Browse');
    return { input, row: h('div', { class: 'setup-row' }, input, browse) };
  };
  const save = field('setup-save', 'Save file', st.save_path || '', 'pick_save', 'Path to SaveData.nrgs');
  const pictures = st.maps.map((m, i) => ({ map: m, ...field(`setup-image-${i}`, `${m.display_name} map picture`, '',
    'pick_image', m.has_image ? 'Already set up. Leave empty to keep it.' : 'Path to a PNG or JPEG (optional)') }));
  const body = [
    h('p', {}, 'This is an unofficial tool. Editing saves can break them, so close the game and keep your own copy of your save.'),
    h('h3', {}, 'Your save'),
    save.row,
    h('p', { class: 'note' }, st.auto_save_path ? 'Your newest save was found automatically.'
      : 'No save was found automatically. It is normally in %LOCALAPPDATA%\\WOTH2\\Saved\\SaveGames\\Account_…\\SaveData.nrgs'),
    ...pictures.flatMap((p) => [h('h3', {}, `Map picture of ${p.map.display_name} (optional)`), p.row]),
    h('p', { class: 'note' }, 'The editor ships no maps. Choose your own top-down picture of a reserve, then use Calibrate to line the herds up. Without one, herds show on a grid.'),
  ];
  const ctx = openModal({ title: 'Set up the editor', body, buttons: [
    { id: 'setup-skip', label: 'Skip for now', value: false, onclick: async () => { await api('finish_setup', null); } },
    { id: 'setup-finish', label: 'Finish', primary: true, value: true, focus: true, onclick: async () => {
      for (const p of pictures) {
        const picture = p.input.value.trim();
        if (picture) await api('set_map_image', picture, p.map.chunk);
      }
      await api('finish_setup', save.input.value.trim() || null);
    } },
  ] });
  if (!(await ctx.done)) return;
  const path = save.input.value.trim();
  if (path) $('save-path').value = path;
  // The open save stays open (keeping unsaved edits); only a different file is (re)opened.
  if (path && path !== S.save?.path) await requestOpen(path);
  else if (S.data) await loadMap(S.data.chunk);
}

// ---------------------------------------------------------------- wiring
async function init() {
  initMap();
  $('open-form').addEventListener('submit', (e) => { e.preventDefault(); guard(requestOpen)($('save-path').value.trim()); });
  $('map-select').addEventListener('change', (e) => guard(loadMap)(e.target.value));
  $('sp-all').addEventListener('click', () => { S.visible = new Set(S.data?.species.map((s) => s.key)); onFilterChanged(); });
  $('sp-none').addEventListener('click', () => { S.visible = new Set(); onFilterChanged(); });
  $('live-toggle').addEventListener('change', guard(async (e) => {
    if (e.target.checked) {
      if (!S.points) {
        S.points = await api('get_animal_points', S.data.chunk);
        S.serverCal = structuredClone(S.savedCal);
      }
      pointLayer.addTo(map);
    } else {
      map.removeLayer(pointLayer);
    }
    drawHerds();
    drawPoints();
  }));
  $('calib-btn').addEventListener('click', () => toggleCalib());
  $('calib-reset').addEventListener('click', () => { S.cal = structuredClone(S.savedCal); onCalChanged(); });
  $('calib-save').addEventListener('click', saveCalibration);
  $('herd-close').addEventListener('click', closeHerd);
  $('undo-btn').addEventListener('click', undo);
  $('redo-btn').addEventListener('click', redo);
  $('heal-map-btn').addEventListener('click', healMap);
  $('heal-herd-btn').addEventListener('click', healHerd);
  $('quick-add').addEventListener('submit', (e) => { e.preventDefault(); quickAdd(); });
  $('adv-row').addEventListener('click', () => { S.adv.push({ sex: 'F', adult: true, age: '', template: '' }); renderAdv(); renderChrome(); });
  $('adv-go').addEventListener('click', advancedAdd);
  $('remove-btn').addEventListener('click', removeSelected);
  $('fitness-btn').addEventListener('click', openFitnessDialog);
  $('pop-btn').addEventListener('click', guard(openPopulationDialog));
  $('player-toggle').addEventListener('change', drawPlayer);
  $('centre-btn').addEventListener('click', centreOnPlayer);
  $('move-btn').addEventListener('click', () => (S.moving ? exitMove() : enterMove()));
  $('move-apply').addEventListener('click', applyMove);
  $('move-cancel').addEventListener('click', exitMove);
  $('save-btn').addEventListener('click', guard(openSavePreview));
  $('discard-btn').addEventListener('click', discardAll);
  $('changes-btn').addEventListener('click', () => { S.drawer = !S.drawer; renderDrawer(); });
  $('changes-close').addEventListener('click', () => { S.drawer = false; renderDrawer(); $('changes-btn').focus(); });
  $('backups-menu').addEventListener('toggle', () => { if ($('backups-menu').open) loadBackups(); });
  window.addEventListener('beforeunload', (e) => {
    if (S.st?.dirty) { e.preventDefault(); e.returnValue = ''; }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (modalStack.length) { modalStack[modalStack.length - 1].close(false); e.preventDefault(); return; }
      const menu = $('species-menu');
      if (menu.open) { menu.open = false; $('species-summary').focus(); return; }
      const bm = $('backups-menu');
      if (bm.open) { bm.open = false; $('backups-summary').focus(); return; }
      if (S.moving) { exitMove(); return; }
      if (!$('herd-panel').hidden) closeHerd();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !modalStack.length && !inField(e.target)) {
      const k = e.key.toLowerCase();
      if (k === 'z' && !e.shiftKey && !$('undo-btn').disabled) { e.preventDefault(); undo(); }
      else if ((k === 'y' || (k === 'z' && e.shiftKey)) && !$('redo-btn').disabled) { e.preventDefault(); redo(); }
    }
  });
  document.addEventListener('click', (e) => {
    const menu = $('species-menu');
    if (menu.open && !menu.contains(e.target)) menu.open = false;
    const bm = $('backups-menu');
    if (bm.open && !bm.contains(e.target) && !e.target.closest('.modal-back')) bm.open = false;
  });

  if (await pywebviewReady().catch(() => false) && window.pywebview.api.pick_save) {
    $('browse-btn').hidden = false;
    $('browse-btn').addEventListener('click', guard(async () => {
      const p = await api('pick_save');
      if (p) { $('save-path').value = p; await requestOpen(p); }
    }));
  }
  const def = await api('default_save_path').catch((e) => { toast(e.message || String(e)); return null; });
  if (def) $('save-path').value = def;
  if (MOCK) {
    if (def) await guard(openSave)(def);
    return;
  }
  $('setup-btn').hidden = false;
  $('setup-btn').addEventListener('click', guard(openSetupDialog));
  await guard(async () => { if ((await api('setup_status')).needed) await openSetupDialog(); })();
}

// test hook: screen position (container px) of a herd marker, and the map instance
window.__woh2 = {
  herdPoint: (i) => { const m = markers.get(i); if (!m) return null; const p = map.latLngToContainerPoint(m.getLatLng()); return [p.x, p.y]; },
  playerPoint: () => { if (!playerMarker) return null; const p = map.latLngToContainerPoint(playerMarker.getLatLng()); return [p.x, p.y]; },
  get player() { return S.player; },
  get size() { return S.size; },
  get map() { return map; },
  api: (...a) => api(...a),
  get state() { return S.st; },
};

init().catch((e) => toast(e.message || String(e)));
