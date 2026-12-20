// The atlas in space: every pole of /api/v1/map is a point. Its place on a floor is its place on the semantic
// map, the height of the floor is its layer. Pointing at a point reads it; selecting it draws its circuit
// neighbourhood (/api/v1/graph) and its modes (/api/v1/poles). Works with a mouse, with touch and in WebXR
// (Meta Quest: controllers or hand pinch). All of them feed the same press / move / release functions a ray.
import * as THREE from '/static/vendor/three.min.js';

const $ = (id) => document.getElementById(id);
const lang = (() => {
  try {
    return localStorage.getItem('na.lang') === 'en' ? 'en' : 'de';
  } catch {
    return 'de';
  }
})();
const TEXT = {
  back: ['← Oberfläche', '← interface'],
  helpTitle: ['Bedienung', 'How to use'],
  help: [
    'Jeder Punkt ist ein Pol. Die Lage auf einem Stockwerk ist seine Lage auf der Bedeutungskarte, die Höhe ist sein Layer. Zeigen liest einen Pol, Klicken wählt ihn und zeichnet seine Circuit-Nachbarn. Leere Fläche ziehen dreht die Ansicht, Mausrad oder zwei Finger zoomen. In der Brille: Trigger oder Pinch wählt; Griff (oder Trigger ins Leere) greift die Wolke, mit beiden Händen skalieren und drehen.',
    'Each point is a pole. Its place on a floor is its place on the semantic map, its height is its layer. Pointing reads a pole, clicking selects it and draws its circuit neighbours. Drag empty space to turn the view, wheel or two fingers to zoom. In the headset: trigger or pinch selects; grip (or trigger on empty space) grabs the cloud, use both hands to scale and turn.',
  ],
  search: ['Suchen', 'Search'],
  similar: ['Ähnliche', 'Similar'],
  clear: ['Alle zeigen', 'Show all'],
  category: ['Kategorie', 'Category'],
  loading: ['Karte wird geladen …', 'Loading the map …'],
  ready: ['{n} Pole auf {l} Layern', '{n} poles on {l} layers'],
  hits: ['{n} Treffer für „{q}“', '{n} hits for "{q}"'],
  similarTo: ['{n} ähnliche Pole zu {p}', '{n} poles similar to {p}'],
  cluster: ['Cluster „{c}“: {n} Pole', 'Cluster "{c}": {n} poles'],
  noXr: ['Kein WebXR in diesem Browser. Maus und Touch funktionieren.', 'No WebXR in this browser. Mouse and touch work.'],
  insecure: ['WebXR braucht HTTPS oder localhost. Maus und Touch funktionieren.', 'WebXR needs HTTPS or localhost. Mouse and touch work.'],
  noHeadset: ['Keine Brille gefunden. Maus und Touch funktionieren.', 'No headset found. Mouse and touch work.'],
  point: ['Auf einen Punkt zeigen.', 'Point at a dot.'],
  modes: ['Modi', 'Modes'],
  neighbours: ['{n} Nachbarn, {e} Kanten', '{n} neighbours, {e} edges'],
  notInAtlas: ['nicht im Atlas', 'not in the atlas'],
  colour: ['Farbe: {c}', 'Colour: {c}'],
  reset: ['Ansicht zurück', 'Reset view'],
  failed: ['Fehler: {m}', 'Error: {m}'],
};
const t = (key, vars = {}) => TEXT[key][lang === 'en' ? 1 : 0].replace(/\{(\w+)\}/g, (_, name) => vars[name]);

const CATEGORY = { mono: '#3987e5', fn: '#199e70', poly: '#d95926', dark: '#c3c2b7', none: '#6b6a65' };
const EDGE = { gate: '#eda100', up: '#5598e7', reader: '#e87ba4' };
const SPAN = 0.62;                 // half width of a floor, metres
const LOW = 0.55, HIGH = 1.95;     // height of layer 0 and of the last layer

const state = { points: [], clusters: [], layers: [], colour: 'category', mask: null, hover: -1, selected: -1,
                extra: [], maxLayer: 39, token: 0 };

// ---------- scene ----------

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.xr.enabled = true;
renderer.xr.setReferenceSpaceType('local-floor');
document.body.prepend(renderer.domElement);

const scene = new THREE.Scene();
const BACKGROUND = new THREE.Color('#101417');
scene.background = BACKGROUND;
const camera = new THREE.PerspectiveCamera(55, window.innerWidth / window.innerHeight, 0.02, 40);
scene.add(new THREE.HemisphereLight('#ffffff', '#20262b', 2));
const floorGrid = new THREE.GridHelper(8, 32, '#2c353b', '#1a2025');
scene.add(floorGrid);

const HOME = new THREE.Vector3(0, 0, -1.5);
const cloud = new THREE.Group();   // the tower of maps: grabbed, turned and scaled as one
cloud.position.copy(HOME);
scene.add(cloud);
const bench = new THREE.Group();   // panels and buttons: stay where they are
bench.position.copy(HOME);
scene.add(bench);

const layerY = (layer) => LOW + (layer / Math.max(1, state.maxLayer)) * (HIGH - LOW);

function textMesh(lines, width, height, { size = 0.55, color = '#e9e8e3', bg = null, align = 'center' } = {}) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = Math.max(32, Math.round((512 * height) / width));
  const g = canvas.getContext('2d');
  if (bg) {
    g.fillStyle = bg;
    g.fillRect(0, 0, canvas.width, canvas.height);
  }
  const list = [].concat(lines);
  g.fillStyle = color;
  g.font = `600 ${Math.round((canvas.height / list.length) * size)}px system-ui, sans-serif`;
  g.textAlign = align;
  g.textBaseline = 'middle';
  list.forEach((line, k) => g.fillText(line, align === 'center' ? 256 : 12, (canvas.height * (k + 0.5)) / list.length, 500));
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, height),
                              new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false }));
  mesh.renderOrder = 3;
  return mesh;
}

function dispose(root) {
  root.traverse((node) => {
    if (node.geometry) node.geometry.dispose();
    if (node.material) {
      if (node.material.map) node.material.map.dispose();
      node.material.dispose();
    }
  });
}

let dots = null, positions = null, colours = null;
const targets = [];                // meshes a ray can press: buttons and cluster captions
const marker = new THREE.Mesh(new THREE.SphereGeometry(0.012, 16, 12), new THREE.MeshBasicMaterial({ color: '#ffffff' }));
const hoverRing = new THREE.Mesh(new THREE.SphereGeometry(0.009, 12, 8),
                                 new THREE.MeshBasicMaterial({ color: '#ffffff', wireframe: true }));
marker.visible = hoverRing.visible = false;
cloud.add(marker, hoverRing);
let graphGroup = null;

function buildCloud() {
  const n = state.points.length;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const p of state.points) {
    minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
    minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
  }
  const scale = (2 * SPAN) / Math.max(maxX - minX, maxY - minY, 1e-9);
  const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
  state.place = (x, y) => [(x - cx) * scale, -(y - cy) * scale];
  state.maxLayer = Math.max(...state.points.map((p) => p.layer));
  positions = new Float32Array(n * 3);
  colours = new Float32Array(n * 3);
  const counts = new Map();
  state.points.forEach((p, i) => {
    const [x, z] = state.place(p.x, p.y);
    positions.set([x, layerY(p.layer), z], i * 3);
    counts.set(p.layer, (counts.get(p.layer) || 0) + 1);
  });
  state.layers = [...counts].sort((a, b) => a[0] - b[0]);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute('color', new THREE.BufferAttribute(colours, 3));
  dots = new THREE.Points(geometry, new THREE.PointsMaterial({ size: 0.011, vertexColors: true, sizeAttenuation: true }));
  dots.frustumCulled = false;
  cloud.add(dots);
  for (const [layer, count] of state.layers) {
    if (count < 10) continue;
    const y = layerY(layer);
    const frame = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints([[-1, -1], [1, -1], [1, 1], [-1, 1]].map(
        ([a, b]) => new THREE.Vector3(a * SPAN * 1.06, y, b * SPAN * 1.06))),
      new THREE.LineBasicMaterial({ color: '#39444c' }));
    const caption = textMesh(`L${layer} · ${count}`, 0.2, 0.045, { color: '#b5b3aa' });
    caption.position.set(-SPAN * 1.06 - 0.12, y, SPAN * 1.06);
    cloud.add(frame, caption);
  }
  const top = layerY(state.maxLayer) + 0.14;
  for (const c of state.clusters) {
    const [x, z] = state.place(c.x, c.y);
    const caption = textMesh(c.label, 0.26, 0.04, { color: '#e9e8e3', bg: 'rgba(28,34,39,0.85)' });
    caption.position.set(x, top + (c.id % 3) * 0.045, z);
    caption.userData = { kind: 'cluster', cluster: c };
    cloud.add(caption);
    targets.push(caption);
  }
  paint();
}

function baseColour(p, out) {
  if (state.colour === 'cluster') return out.setHSL(((p.cluster ?? 0) * 0.381966) % 1, 0.65, 0.6);
  if (state.colour === 'layer') return out.setHSL(0.6 - 0.5 * (p.layer / Math.max(1, state.maxLayer)), 0.75, 0.6);
  return out.set(CATEGORY[p.category] || CATEGORY.none);
}

function paint() {
  const colour = new THREE.Color();
  state.points.forEach((p, i) => {
    baseColour(p, colour);
    if (state.mask && !state.mask[i]) colour.multiplyScalar(0.1);
    colours.set([colour.r, colour.g, colour.b], i * 3);
  });
  dots.geometry.attributes.color.needsUpdate = true;
}

// ---------- the panel ----------

const panel = (() => {
  const canvas = document.createElement('canvas');
  canvas.width = 1024; canvas.height = 768;
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.8, 0.6), new THREE.MeshBasicMaterial({ map: texture }));
  mesh.position.set(-1.25, 1.35, 0.35);
  mesh.rotation.y = 0.7;
  bench.add(mesh);
  return { canvas, texture, g: canvas.getContext('2d') };
})();

function wrap(g, text, x, y, width, lineHeight, maxLines) {
  let line = '', lines = 0;
  for (const word of String(text).split(/\s+/)) {
    if (line && g.measureText(line + ' ' + word).width > width) {
      if (++lines === maxLines) {
        g.fillText(line + ' …', x, y);
        return y + lineHeight;
      }
      g.fillText(line, x, y);
      y += lineHeight;
      line = word;
    } else line = line ? line + ' ' + word : word;
  }
  g.fillText(line, x, y);
  return y + lineHeight;
}

const display = (pid) => {
  const m = /^L(\d+)_E(\d+)_N(\d+)(?:__(pos|neg))?$/.exec(pid);
  return m ? `${m[4] === 'neg' ? '− ' : m[4] === 'pos' ? '+ ' : ''}L${m[1]}/E${m[2]}/N${m[3]}` : pid;
};

// What the panel and the page show: { title, category, text, modes: [{label, share}], foot }.
function show(card) {
  const { g, canvas, texture } = panel;
  const W = canvas.width, H = canvas.height;
  g.fillStyle = '#161b1f'; g.fillRect(0, 0, W, H);
  g.strokeStyle = '#3a444c'; g.lineWidth = 4; g.strokeRect(2, 2, W - 4, H - 4);
  g.textAlign = 'left'; g.textBaseline = 'top';
  if (!card) {
    g.fillStyle = '#b5b3aa'; g.font = '34px system-ui, sans-serif';
    g.fillText(t('point'), 36, 36);
  } else {
    g.fillStyle = CATEGORY[card.category] || '#e9e8e3'; g.font = '600 46px system-ui, sans-serif';
    g.fillText(card.title, 36, 30);
    const after = 60 + g.measureText(card.title).width;
    g.fillStyle = '#b5b3aa'; g.font = '28px system-ui, sans-serif';
    if (card.category) g.fillText(card.category, after, 44);
    g.fillStyle = '#e9e8e3'; g.font = '32px system-ui, sans-serif';
    let y = wrap(g, card.text || '', 36, 104, W - 72, 42, card.modes ? 4 : 12) + 14;
    if (card.modes && card.modes.length) {
      g.fillStyle = '#b5b3aa'; g.font = '26px system-ui, sans-serif';
      g.fillText(t('modes'), 36, y);
      y += 40;
      for (const mode of card.modes.slice(0, 6)) {
        if (y > H - 110) break;
        const share = Math.max(0, Math.min(1, mode.share || 0));
        g.fillStyle = '#2a78d6'; g.fillRect(36, y + 6, 150 * share, 22);
        g.strokeStyle = '#3a444c'; g.lineWidth = 2; g.strokeRect(36, y + 6, 150, 22);
        g.fillStyle = '#b5b3aa'; g.fillText(`${Math.round(share * 100)} %`, 200, y);
        g.fillStyle = '#e9e8e3';
        y = wrap(g, mode.label || '', 290, y, W - 326, 34, 2) + 8;
      }
    }
    if (card.foot) {
      g.fillStyle = '#b5b3aa'; g.font = '26px system-ui, sans-serif';
      g.fillText(card.foot, 36, H - 54);
    }
  }
  texture.needsUpdate = true;
  const box = $('vr-selected');
  box.hidden = !card;
  if (card) {
    box.textContent = [`${card.title}${card.category ? ' · ' + card.category : ''}`, card.text,
      ...(card.modes || []).map((m) => `${Math.round((m.share || 0) * 100)} %  ${m.label}`), card.foot]
      .filter(Boolean).join('\n');
  }
}

const status = (text) => { $('vr-status').textContent = text; };

// ---------- data ----------

async function api(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || data.error || response.statusText);
  return data;
}

function setMask(pids) {
  if (!pids) state.mask = null;
  else {
    const wanted = new Set(pids);
    state.mask = Uint8Array.from(state.points, (p) => (wanted.has(p.pid) ? 1 : 0));
  }
  paint();
}

function clearGraph() {
  if (graphGroup) {
    cloud.remove(graphGroup);
    dispose(graphGroup);
    graphGroup = null;
  }
  state.extra = [];
}

const localOf = (i, out = new THREE.Vector3()) => out.fromArray(positions, i * 3);

function drawGraph(graph, hub) {
  clearGraph();
  graphGroup = new THREE.Group();
  const byDid = new Map();
  state.points.forEach((p, i) => { if (!byDid.has(p.pid.split('__')[0])) byDid.set(p.pid.split('__')[0], i); });
  const centre = localOf(hub);
  const place = new Map();
  let k = 0;
  for (const node of graph.nodes) {
    if (byDid.has(node.id)) place.set(node.id, localOf(byDid.get(node.id)));
    else {
      // Neighbours outside the atlas have no place on the map: a spiral around the hub, at their own layer.
      const angle = k * 2.399963, radius = 0.1 + 0.012 * Math.sqrt(k++) * 4;
      const position = new THREE.Vector3(centre.x + radius * Math.cos(angle), layerY(node.layer ?? 0),
                                         centre.z + radius * Math.sin(angle));
      place.set(node.id, position);
      const ball = new THREE.Mesh(new THREE.SphereGeometry(0.006, 8, 6), new THREE.MeshBasicMaterial({ color: '#8d8c85' }));
      ball.position.copy(position);
      graphGroup.add(ball);
      state.extra.push({ position, node });
    }
  }
  const strongest = {};
  for (const edge of graph.edges) strongest[edge.kind] = Math.max(strongest[edge.kind] || 0, Math.abs(edge.weight || 0));
  const vertices = [], shades = [], colour = new THREE.Color();
  for (const edge of graph.edges) {
    const a = place.get(edge.source), b = place.get(edge.target);
    if (!a || !b) continue;
    // Weights of different kinds are different quantities, so each kind is scaled by its own strongest edge.
    const strength = 0.25 + 0.75 * Math.sqrt(Math.abs(edge.weight || 0) / (strongest[edge.kind] || 1));
    colour.set(EDGE[edge.kind] || '#8d8c85').multiplyScalar(strength);
    vertices.push(a.x, a.y, a.z, b.x, b.y, b.z);
    shades.push(colour.r, colour.g, colour.b, colour.r, colour.g, colour.b);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(shades, 3));
  graphGroup.add(new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ vertexColors: true })));
  cloud.add(graphGroup);
}

async function select(i) {
  const token = ++state.token;
  state.selected = i;
  $('similar').disabled = i < 0;
  marker.visible = i >= 0;
  clearGraph();
  if (i < 0) return show(null);
  const p = state.points[i];
  localOf(i, marker.position);
  const card = { title: display(p.pid), category: p.category, text: p.label };
  show(card);
  try {
    const detail = await api('/api/v1/poles/' + encodeURIComponent(p.pid));
    if (token !== state.token) return;
    card.text = detail.pole.headline || p.label;
    card.modes = (detail.modes || detail.pole.modes || []).map((m) => ({ label: m.label, share: m.share }));
    show(card);
    const graph = await api(`/api/v1/graph/${encodeURIComponent(p.pid.split('__')[0])}?depth=1&max_nodes=80`);
    if (token !== state.token) return;
    drawGraph(graph, i);
    card.foot = t('neighbours', { n: graph.nodes.length - 1, e: graph.edges.length });
    show(card);
  } catch (error) {
    if (token === state.token) show({ ...card, foot: t('failed', { m: error.message }) });
  }
}

async function showSimilar() {
  if (state.selected < 0) return;
  const p = state.points[state.selected];
  try {
    const found = await api(`/api/v1/similar?pole=${encodeURIComponent(p.pid)}&top=200`);
    setMask([p.pid, ...found.items.map((item) => item.pid)]);
    status(t('similarTo', { n: found.items.length, p: display(p.pid) }));
  } catch (error) {
    status(t('failed', { m: error.message }));
  }
}

async function search(q) {
  if (!q.trim()) return showAll();
  try {
    const found = await api(`/api/v1/search?limit=5000&snippets=false&q=${encodeURIComponent(q)}`);
    setMask(found.hits.map((hit) => hit.pid));
    status(t('hits', { n: found.total, q }));
  } catch (error) {
    status(t('failed', { m: error.message }));
  }
}

function showAll() {
  setMask(null);
  status(t('ready', { n: state.points.length, l: state.layers.length }));
}

function showCluster(cluster) {
  setMask(state.points.filter((p) => p.cluster === cluster.id).map((p) => p.pid));
  status(t('cluster', { c: cluster.label, n: cluster.size }));
}

function setColour(mode) {
  state.colour = mode;
  $('colour').value = mode;
  buttons.colour.userData.caption(t('colour', { c: mode === 'category' ? t('category') : mode === 'cluster' ? 'Cluster' : 'Layer' }));
  paint();
}

function resetView() {
  cloud.position.copy(renderer.xr.isPresenting ? XR_HOME : HOME);
  cloud.quaternion.identity();
  cloud.scale.setScalar(1);
}

// ---------- buttons in space ----------

const buttons = {};
[['colour', '', () => setColour({ category: 'cluster', cluster: 'layer', layer: 'category' }[state.colour])],
 ['similar', t('similar'), showSimilar], ['clear', t('clear'), showAll], ['reset', t('reset'), resetView],
].forEach(([id, caption, action], k) => {
  const button = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.07, 0.02), new THREE.MeshBasicMaterial({ color: '#2a3640' }));
  button.position.set(-1.25 + 0.2 * (k % 2 ? 1 : -1) * Math.cos(0.7), 0.97 - Math.floor(k / 2) * 0.09,
                      0.35 - 0.2 * (k % 2 ? 1 : -1) * Math.sin(0.7));
  button.rotation.y = 0.7;
  button.userData = {
    kind: 'button', action,
    caption(text) {
      const old = button.children[0];
      if (old) { button.remove(old); dispose(old); }
      const label = textMesh(text, 0.34, 0.055);
      label.position.z = 0.011;
      button.add(label);
    },
  };
  button.userData.caption(caption);
  bench.add(button);
  targets.push(button);
  buttons[id] = button;
});

// ---------- pointing ----------

const raycaster = new THREE.Raycaster();
const inverse = new THREE.Matrix4(), local = new THREE.Ray(), v = new THREE.Vector3();

// The point nearest to the ray, by angle; -1 if none is within about a finger's width.
function pick(ray) {
  cloud.updateMatrixWorld();
  local.copy(ray).applyMatrix4(inverse.copy(cloud.matrixWorld).invert());
  local.direction.normalize();
  const { origin, direction } = local;
  let best = { kind: null, index: -1 }, bestAngle = 0.012;
  const test = (x, y, z, kind, index) => {
    v.set(x - origin.x, y - origin.y, z - origin.z);
    const along = v.dot(direction);
    if (along <= 0.02) return;
    const off = Math.sqrt(Math.max(0, v.lengthSq() - along * along)) / along;
    if (off < bestAngle) { bestAngle = off; best = { kind, index }; }
  };
  for (let i = 0; i < state.points.length; i++) {
    if (state.mask && !state.mask[i]) continue;
    test(positions[i * 3], positions[i * 3 + 1], positions[i * 3 + 2], 'point', i);
  }
  state.extra.forEach((extra, i) => test(extra.position.x, extra.position.y, extra.position.z, 'extra', i));
  return best;
}

function pressTarget(ray) {
  raycaster.set(ray.origin, ray.direction);
  const found = raycaster.intersectObjects(targets, false)[0];
  if (!found) return false;
  const data = found.object.userData;
  if (data.kind === 'button') data.action();
  else showCluster(data.cluster);
  return true;
}

// Returns true if the press hit something (a button, a caption or a point).
function press(ray) {
  if (pressTarget(ray)) return true;
  const hit = pick(ray);
  if (hit.kind === 'point') { select(hit.index); return true; }
  return false;
}

function hover(ray) {
  const hit = pick(ray);
  hoverRing.visible = hit.kind !== null;
  if (hit.kind === 'point') {
    localOf(hit.index, hoverRing.position);
    if (hit.index !== state.hover && state.selected < 0) {
      const p = state.points[hit.index];
      show({ title: display(p.pid), category: p.category, text: p.label });
    }
    state.hover = hit.index;
  } else if (hit.kind === 'extra') {
    const { position, node } = state.extra[hit.index];
    hoverRing.position.copy(position);
    status(`${display(node.id)} (${t('notInAtlas')}): ${node.label || ''}`.slice(0, 260));
    state.hover = -1;
  } else state.hover = -1;
}

// ---------- mouse and touch ----------

const orbit = { target: new THREE.Vector3(0, 1.25, HOME.z), radius: 2.6, yaw: 0.35, pitch: 0.18 };

function placeCamera() {
  const { target, radius, yaw, pitch } = orbit;
  camera.position.set(target.x + radius * Math.sin(yaw) * Math.cos(pitch), target.y + radius * Math.sin(pitch),
                      target.z + radius * Math.cos(yaw) * Math.cos(pitch));
  camera.lookAt(target);
}

function screenRay(event) {
  raycaster.setFromCamera(new THREE.Vector2((event.clientX / window.innerWidth) * 2 - 1,
                                            -(event.clientY / window.innerHeight) * 2 + 1), camera);
  return raycaster.ray.clone();
}

const canvas = renderer.domElement;
const touches = new Map();
let drag = null;
canvas.addEventListener('pointerdown', (event) => {
  if (renderer.xr.isPresenting) return;
  canvas.setPointerCapture(event.pointerId);
  touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
  drag = { x: event.clientX, y: event.clientY, moved: 0 };
});
canvas.addEventListener('pointermove', (event) => {
  if (renderer.xr.isPresenting) return;
  const before = touches.get(event.pointerId);
  if (before && touches.size === 2) {
    const [a, b] = [...touches.values()];
    const old = Math.hypot(a.x - b.x, a.y - b.y);
    before.x = event.clientX; before.y = event.clientY;
    const now = Math.hypot(a.x - b.x, a.y - b.y);
    if (old > 0 && now > 0) orbit.radius = Math.max(0.3, Math.min(8, (orbit.radius * old) / now));
    if (drag) drag.moved = 99;
    return placeCamera();
  }
  if (before && drag) {
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    drag.moved += Math.abs(dx) + Math.abs(dy);
    orbit.yaw -= dx * 0.005;
    orbit.pitch = Math.max(-0.6, Math.min(1.4, orbit.pitch + dy * 0.005));
    drag.x = event.clientX; drag.y = event.clientY;
    before.x = event.clientX; before.y = event.clientY;
    return placeCamera();
  }
  hover(screenRay(event));
});
const lift = (event) => {
  if (touches.delete(event.pointerId) && drag && drag.moved < 6 && event.type === 'pointerup') {
    if (!press(screenRay(event))) select(-1);
  }
  if (!touches.size) drag = null;
};
canvas.addEventListener('pointerup', lift);
canvas.addEventListener('pointercancel', lift);
canvas.addEventListener('wheel', (event) => {
  event.preventDefault();
  orbit.radius = Math.max(0.3, Math.min(8, orbit.radius * Math.exp(event.deltaY * 0.001)));
  placeCamera();
}, { passive: false });
window.addEventListener('resize', () => {
  if (renderer.xr.isPresenting) return;
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// ---------- WebXR ----------

const XR_HOME = new THREE.Vector3(0, -0.15, -1.1);
const grabs = new Map();           // controller index -> true while it holds the cloud
let hold = null;                   // what the cloud's matrix was when the current grab began

// One hand moves and turns the cloud with it; two hands also scale it and turn it about the vertical.
function handPoints() {
  return [...grabs.keys()].map((index) => new THREE.Vector3().setFromMatrixPosition(controllers[index].controller.matrixWorld));
}

function beginHold() {
  cloud.updateMatrix();
  const hands = handPoints();
  hold = !hands.length ? null : {
    matrix: cloud.matrix.clone(),
    hands,
    controller: hands.length === 1 ? controllers[[...grabs.keys()][0]].controller.matrixWorld.clone().invert() : null,
  };
}

function followHold() {
  if (!hold) return;
  const now = handPoints();
  const m = new THREE.Matrix4();
  if (hold.controller) {
    m.multiplyMatrices(controllers[[...grabs.keys()][0]].controller.matrixWorld, hold.controller);
  } else {
    const before = hold.hands, mid0 = before[0].clone().add(before[1]).multiplyScalar(0.5);
    const mid = now[0].clone().add(now[1]).multiplyScalar(0.5);
    const d0 = before[1].clone().sub(before[0]), d = now[1].clone().sub(now[0]);
    const scale = Math.max(0.05, d.length() / Math.max(1e-6, d0.length()));
    const turn = Math.atan2(d0.z, d0.x) - Math.atan2(d.z, d.x);
    m.makeTranslation(mid.x, mid.y, mid.z)
      .multiply(new THREE.Matrix4().makeRotationY(turn))
      .multiply(new THREE.Matrix4().makeScale(scale, scale, scale))
      .multiply(new THREE.Matrix4().makeTranslation(-mid0.x, -mid0.y, -mid0.z));
  }
  m.multiply(hold.matrix).decompose(cloud.position, cloud.quaternion, cloud.scale);
}

const controllers = [0, 1].map((index) => {
  const controller = renderer.xr.getController(index);
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, 0, -1)]),
                              new THREE.LineBasicMaterial({ color: '#86b6ef' }));
  line.scale.z = 3;
  controller.add(line);
  scene.add(controller);
  const ray = new THREE.Ray();
  const aim = () => {
    controller.updateMatrixWorld();
    ray.origin.setFromMatrixPosition(controller.matrixWorld);
    ray.direction.set(0, 0, -1).transformDirection(controller.matrixWorld);
    return ray;
  };
  const grab = () => { grabs.set(index, true); beginHold(); };
  const letGo = () => { if (grabs.delete(index)) beginHold(); };
  controller.addEventListener('selectstart', () => { if (!press(aim())) grab(); });
  controller.addEventListener('selectend', letGo);
  controller.addEventListener('squeezestart', grab);
  controller.addEventListener('squeezeend', letGo);
  controller.addEventListener('disconnected', letGo);
  return { controller, aim };
});

async function enter(mode) {
  try {
    const session = await navigator.xr.requestSession(mode, { optionalFeatures: ['local-floor', 'hand-tracking'] });
    const passthrough = mode === 'immersive-ar';
    scene.background = passthrough ? null : BACKGROUND;
    floorGrid.visible = !passthrough;
    cloud.position.copy(XR_HOME);
    bench.position.copy(XR_HOME);
    session.addEventListener('end', () => {
      scene.background = BACKGROUND;
      floorGrid.visible = true;
      grabs.clear();
      hold = null;
      bench.position.copy(HOME);
      resetView();
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      placeCamera();
    });
    await renderer.xr.setSession(session);
  } catch (error) {
    status(t('failed', { m: error.message || error }));
  }
}

async function offerXR() {
  if (!navigator.xr) return window.isSecureContext ? t('noXr') : t('insecure');
  let note = '';
  if (await navigator.xr.isSessionSupported('immersive-vr').catch(() => false)) {
    $('enter-vr').disabled = false;
    $('enter-vr').addEventListener('click', () => enter('immersive-vr'));
  } else note = t('noHeadset');
  if (await navigator.xr.isSessionSupported('immersive-ar').catch(() => false)) {
    $('enter-ar').hidden = false;
    $('enter-ar').addEventListener('click', () => enter('immersive-ar'));
  }
  return note;
}

renderer.setAnimationLoop(() => {
  if (renderer.xr.isPresenting) {
    followHold();
    for (const { controller, aim } of controllers) if (controller.visible && !grabs.size) hover(aim());
  }
  renderer.render(scene, camera);
});

// ---------- start ----------

$('t-back').textContent = t('back');
$('t-help-title').textContent = t('helpTitle');
$('t-help').textContent = t('help');
$('t-search').textContent = t('search');
$('similar').textContent = t('similar');
$('clear').textContent = t('clear');
$('colour').options[0].textContent = t('category');
document.documentElement.lang = lang;
$('search').addEventListener('submit', (event) => { event.preventDefault(); search($('q').value); });
$('colour').addEventListener('change', (event) => setColour(event.target.value));
$('similar').addEventListener('click', showSimilar);
$('clear').addEventListener('click', () => { $('q').value = ''; showAll(); });
placeCamera();
show(null);
status(t('loading'));

// For browser checks: where a pole is on the screen, and the same ray path the controllers use.
window.atlasvr = {
  state,
  screen(pid) {
    cloud.updateMatrixWorld();
    const p = localOf(state.points.findIndex((x) => x.pid === pid)).applyMatrix4(cloud.matrixWorld).project(camera);
    return { x: ((p.x + 1) / 2) * window.innerWidth, y: ((1 - p.y) / 2) * window.innerHeight };
  },
  pressToward(pid, from = [0.2, 1.4, 0.3]) {
    cloud.updateMatrixWorld();
    const origin = new THREE.Vector3(...from);
    const target = localOf(state.points.findIndex((x) => x.pid === pid)).applyMatrix4(cloud.matrixWorld);
    return press(new THREE.Ray(origin, target.sub(origin).normalize()));
  },
};

const params = new URLSearchParams(location.search);
const method = ['pca', 'umap', 'tsne'].includes(params.get('method')) ? params.get('method') : 'pca';
Promise.all([api(`/api/v1/map?unit=pole&method=${method}&clusters=${params.get('clusters') || 16}`), offerXR()])
  .then(([map, note]) => {
    state.points = map.points;
    state.clusters = map.clusters || [];
    buildCloud();
    setColour('category');
    showAll();
    if (note) status($('vr-status').textContent + ' · ' + note);
    if (params.get('q')) { $('q').value = params.get('q'); search(params.get('q')); }
  })
  .catch((error) => status(t('failed', { m: error.message })));
