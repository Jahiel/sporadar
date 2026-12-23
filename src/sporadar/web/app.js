// The whole page: home, progress of an analysis, result. No build step.
/* global L */
const $ = selector => document.querySelector(selector);
// French typography: no line break before : ; ? ! % nor between a number and its unit.
const nb = text => text.replace(/ (?=[:;%?!»°])|(?<=\d) (?=(?:mm|km|m|g|Mo)\b)/g, '\u00a0');
const el = (tag, props, ...kids) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.flat().filter(kid => kid).map(kid => typeof kid === 'string' ? nb(kid) : kid));
  return node;
};

const HABITATS = { conifere: 'Conifères', feuillu: 'Feuillus', riviere: 'Bords de rivière', prairie: 'Prairies et landes' };
const MONTHS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'];
const half = i => (i % 2 ? 'fin ' : 'début ') + MONTHS[i >> 1];
const capital = text => text[0].toUpperCase() + text.slice(1);
const number = n => n.toLocaleString('fr-FR', { maximumFractionDigits: 1 });
const percent = share => `${Math.round(share * 100)} %`;
const plural = (n, word) => `${number(n)} ${word}${n > 1 ? 's' : ''}`;
const distance = m => m >= 950 ? `${number(m / 1000)} km` : `${Math.max(10, Math.round(m / 10) * 10)} m`;
const day = iso => new Date(`${iso}T12:00`).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' });
const sentence = text => text.endsWith('.') ? text : `${text}.`;
const position = spot => `${spot.lat.toFixed(5)}, ${spot.lon.toFixed(5)}`;
const zone = radius => radius > 500 ? 'en France' : `à moins de ${radius} km du département`;
const today = new Date(), thisHalf = today.getMonth() * 2 + (today.getDate() > 15);
const calm = matchMedia('(prefers-reduced-motion:reduce)').matches, narrow = matchMedia('(max-width:860px)');

const api = async (path = '', options) => {
  const answer = await fetch(`/api/departments${path}`, options).catch(() => null);
  if (!answer) throw Error('Le serveur Sporadar ne répond pas. Est-il lancé ?');
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw Object.assign(Error(body.detail ?? `Erreur ${answer.status}.`), { status: answer.status });
  return body;
};

const outlines = await (await fetch('departments.json')).json();
const departments = outlines.features.map(feature => feature.properties);
let ready = new Set();
let visit = 0; // one more at each navigation: late answers for the previous page are dropped
let D = null; // the result on screen
let outlook = null, outlookError = '';
let selected = null;
const filter = { species: '', when: '', habitat: '' };

// ---------- map
const map = L.map('map', { zoomControl: false, minZoom: 5, maxZoom: 18, zoomSnap: .5, zoomAnimation: !calm, fadeAnimation: !calm });
L.control.zoom({ position: 'topright', zoomInTitle: 'Zoomer', zoomOutTitle: 'Dézoomer' }).addTo(map);
map.attributionControl.setPrefix(false);
const fly = (bounds, options) => calm ? map.fitBounds(bounds, { animate: false, ...options }) : map.flyToBounds(bounds, { duration: 1.1, ...options });

const ign = (layer, format, className) => L.tileLayer(
  'https://data.geopf.fr/wmts?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&STYLE=normal&TILEMATRIXSET=PM'
  + `&LAYER=${layer}&FORMAT=image/${format}&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}`,
  { maxZoom: 18, className, attribution: '<a href="https://geoservices.ign.fr/">IGN</a>' });
const BASES = {
  relief: ['Relief LiDAR', ign('IGNF_LIDAR-HD_MNT_ELEVATION.ELEVATIONGRIDCOVERAGE.SHADOW', 'png', 'base relief')],
  trees: ['Arbres LiDAR', ign('IGNF_LIDAR-HD_MNH_ELEVATION.ELEVATIONGRIDCOVERAGE.SHADOW', 'png', 'base relief')],
  photo: ['Photo aérienne', ign('ORTHOIMAGERY.ORTHOPHOTOS', 'jpeg', 'base photo')],
  plan: ['Plan IGN', ign('GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2', 'png', 'base')],
};
// Name, ends of the scale and its colours, which are those of store.py.
const OVERLAYS = {
  index: ['Potentiel', 'moyen', 'fort', '#8f5236,#f68042,#ffcea0'],
  leaves: ['Humidité du feuillage', 'sec', 'humide', '#c4a46e,#e2debe,#60b0d0,#1856a0'],
  canopy: ['Hauteur des arbres', '2 m', '28 m et plus', '#42805e,#68ac6a,#b0dc80,#fcfcd6'],
  none: ['Aucun'],
};
const shown = { base: 'relief', over: 'index' };
for (const [menu, items] of [['#l-base', BASES], ['#l-over', OVERLAYS]])
  $(menu).append(...Object.entries(items).map(([value, [name]]) => el('option', { value }, name)));

const france = L.geoJSON(outlines, {
  style: ({ properties: { code } }) => ({ color: '#0c2521', weight: 1.2, fillColor: ready.has(code) ? '#f0703a' : '#2b5548', fillOpacity: 1 }),
  onEachFeature: ({ properties: { code, name } }, layer) => layer.bindTooltip(`${code} ${name}`, { sticky: true, className: 'dep' })
    .on({ click: () => { location.hash = code; }, mouseover: () => layer.setStyle({ fillColor: '#ffcea0' }), mouseout: () => france.resetStyle(layer) }),
});
const drawn = L.layerGroup().addTo(map); // everything that belongs to the department on screen
let marks = {}, over = null, ring = null;

const drawBase = () => {
  for (const [, layer] of Object.values(BASES)) layer.remove();
  BASES[shown.base][1].addTo(map);
  map.getContainer().classList.toggle('named', shown.base === 'plan'); // this one has its own names
};
const tiles = (layer, zIndex) => L.tileLayer(`/api/departments/${D.code}/tiles/${layer}/{z}/{x}/{y}.png?v=${D.layers}`,
  { maxNativeZoom: 15, maxZoom: 18, bounds: D.bounds, zIndex });
const fade = () => over?.setOpacity(map.getZoom() >= 15 ? .25 : 1); // the ground must stay readable up close
const drawOver = () => {
  if (over) drawn.removeLayer(over);
  over = shown.over === 'none' ? null : tiles(shown.over === 'index' && filter.species || shown.over, 3).addTo(drawn);
  fade();
  const [name, low, high, colours] = OVERLAYS[shown.over];
  const scale = colours && el('div', { className: 'ramp' });
  if (scale) scale.style.background = `linear-gradient(90deg,${colours})`;
  $('#legend').replaceChildren(...[
    colours && el('div', {}, shown.over === 'index' && filter.species ? `${name} : ${D.species[filter.species].short}` : name),
    scale, colours && el('div', { className: 'ends' }, el('span', {}, low), el('span', {}, high)),
    el('div', { className: 'key' }, el('i'), 'Zone protégée ou bâtie, exclue du calcul'),
  ].filter(Boolean));
};
map.on('zoomend', () => {
  fade();
  map.getContainer().classList.toggle('far', map.getZoom() < 10);
  map.getContainer().classList.toggle('near', map.getZoom() >= 13);
});
$('#l-base').onchange = event => { shown.base = event.target.value; drawBase(); };
$('#l-over').onchange = event => { shown.over = event.target.value; drawOver(); };

// ---------- navigation
const PANELS = ['home', 'run', 'browse', 'detail'];
const show = (panel, title, lead) => {
  for (const id of PANELS) $(`#${id}`).hidden = id !== panel;
  const result = panel === 'browse';
  for (const id of ['facts', 'more', 'layers', 'legend']) $(`#${id}`).hidden = !result;
  $('#title').textContent = nb(title);
  $('#lead').textContent = nb(lead);
  document.title = panel === 'home' ? 'Sporadar' : `${title} – Sporadar`;
  document.body.classList.remove('busy');
  document.body.classList.toggle('fit', !result); // the map fills the window until there is more to read
};
const clear = () => {
  D = outlook = selected = over = ring = null;
  drawn.clearLayers();
  for (const [, layer] of Object.values(BASES)) layer.remove();
};

const plain = text => text.toLowerCase().normalize('NFD').replace(/[^a-z0-9]/g, '');
const find = text => {
  const wanted = plain(text).replace(/^\d$/, '0$&');
  const exact = departments.find(({ code, name }) => [code, name, code + name].some(form => plain(form) === wanted));
  const starts = departments.filter(({ name }) => wanted.length > 2 && plain(name).startsWith(wanted));
  return exact ?? (starts.length === 1 ? starts[0] : null);
};
const launch = code => api(`/${code}/analysis`, { method: 'POST', headers: { 'X-Requested-With': 'fetch' } });

$('#deps').append(...departments.map(({ code, name }) => el('option', { value: `${code} ${name}` })));
$('#ask').onsubmit = async event => {
  event.preventDefault();
  const found = find($('#dep').value), say = text => { $('#ask-error').textContent = nb(text); };
  say(found ? '' : 'Département introuvable. Entrez un numéro de 01 à 95, 2A, 2B, ou un nom.');
  if (!found) return;
  try {
    if (!ready.has(found.code)) await launch(found.code);
  } catch (error) { return say(error.message); }
  $('#dep').value = '';
  if (location.hash === `#${found.code}`) route(); else location.hash = found.code;
};

const home = async () => {
  visit++;
  clear();
  show('home', 'Trouvez les coins à champignons de votre département',
    'Entrez un numéro ou un nom. Sporadar croise le relief LiDAR, le satellite, la forêt, la roche, la pluie et les observations connues, puis affiche la carte, les coordonnées et les bonnes périodes.');
  const draw = () => {
    france.resetStyle().addTo(map);
    const list = departments.filter(({ code }) => ready.has(code));
    $('#home').replaceChildren(
      ...list.length ? [el('h2', {}, 'Déjà analysés'), el('div', { className: 'ready' }, list.map(({ code, name }) => el('a', { href: `#${code}` }, `${code} ${name}`)))] : [],
      el('h2', {}, 'Ce que fait l\'analyse'),
      el('ul', {},
        el('li', {}, 'Elle note chaque carré de 20 m du département pour 18 champignons comestibles.'),
        el('li', {}, 'Elle retient une trentaine de coins accessibles à pied, hors des zones protégées.'),
        el('li', {}, 'Elle compare le calcul aux observations réelles et montre le résultat, bon ou mauvais.'),
        el('li', {}, 'Rien n\'est préparé d\'avance : elle télécharge les données du département demandé, plusieurs centaines de Mo, en quelques minutes. Le résultat reste sur votre ordinateur.')),
      el('p', { className: 'mute' }, 'Vous pouvez aussi choisir le département sur la carte. L\'outre-mer n\'est pas couvert.'));
  };
  draw();
  map.fitBounds(france.getBounds(), { animate: false });
  try { ready = new Set((await api()).ready); draw(); } catch (error) { $('#ask-error').textContent = error.message; }
};

const showRun = (department, { state, steps = [], ahead, error }) => {
  const { code, name } = department;
  const start = text => el('button', { className: 'btn', type: 'button', onclick: async () => {
    try { await launch(code); follow(department); } catch (failure) { showRun(department, { state: 'failed', error: failure.message }); }
  } }, text);
  show('run', name, {
    idle: 'Ce département n\'est pas encore analysé.',
    queued: 'L\'analyse attend son tour.',
    running: 'L\'analyse est en cours. Vous pouvez laisser cette page ouverte ou revenir plus tard.',
    failed: 'L\'analyse s\'est arrêtée.',
  }[state]);
  document.body.classList.toggle('busy', state === 'running');
  const names = { waiting: 'en attente', running: 'en cours', done: 'terminé', failed: 'en échec' };
  $('#run').replaceChildren(...[
    state === 'queued' && el('p', {}, `${plural(ahead, 'analyse')} avant celle-ci.`),
    state === 'failed' && el('p', { className: 'warn', role: 'alert' }, error),
    state === 'running' && el('h2', {}, 'Analyse en cours'),
    steps.length && el('ol', { className: 'steps' }, steps.map(step => el('li', { className: step.state },
      el('span', {}, step.label, el('span', { className: 'vh' }, `, ${names[step.state]}`)),
      step.state === 'running' && el('progress', step.total ? { max: step.total, value: step.done } : {})))),
    state === 'idle' && start('Lancer l\'analyse'),
    state === 'failed' && start('Réessayer'),
    state === 'failed' && el('p', { className: 'mute' }, 'Les téléchargements terminés sont conservés.'),
  ].filter(Boolean));
};

const follow = async department => {
  const mine = ++visit;
  clear();
  france.resetStyle().addTo(map);
  const shape = france.getLayers().find(({ feature }) => feature.properties === department);
  shape.setStyle({ fillColor: '#f0703a' });
  fly(shape.getBounds(), { padding: [30, 30] });
  for (let started = false; ; started = true) {
    let progress;
    try { progress = await api(`/${department.code}/progress`); } catch (error) { progress = { state: 'failed', error: error.message }; }
    if (mine !== visit) return;
    if (started && progress.state === 'idle') return open(department);
    showRun(department, progress);
    if (progress.state === 'idle' || progress.state === 'failed') return;
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
};

const open = async department => {
  const mine = ++visit;
  try {
    const result = await api(`/${department.code}`);
    if (mine === visit) showResult(result);
  } catch (error) {
    if (mine !== visit) return;
    if (error.status === 404) follow(department); else showRun(department, { state: 'failed', error: error.message });
  }
};
const route = () => {
  const department = departments.find(({ code }) => code === location.hash.slice(1).toUpperCase());
  if (department) open(department); else home();
};

// ---------- result
const showResult = result => {
  clear();
  france.remove();
  D = result;
  ready.add(D.code);
  Object.assign(filter, { species: '', when: '', habitat: '' });
  show('browse', D.name, `${plural(D.spots.length, 'coin')} probables, calculés le ${day(D.date)}. Ce sont des prévisions : aucun n'a été vérifié sur le terrain.`);
  const { mm, days, temp, test } = D.rule;
  $('#facts').replaceChildren(...[
    ['Meilleure période', D.period || 'Aucune ne se détache'],
    ['Le bon signal', `${mm} mm de pluie tombés ${days[0]} à ${days[1]} jours avant, avec ${number(temp[0])} à ${number(temp[1])} °C de moyenne${test && !test.useful ? '. Les observations de ce département ne le confirment pas' : ''}`],
    ['Les deux prochaines semaines', 'Prévision en cours de chargement…'],
  ].map(([term, text]) => el('div', {}, el('dt', {}, term), el('dd', {}, text))));

  drawBase();
  tiles('no_go', 2).addTo(drawn);
  L.geoJSON(outlines.features.find(feature => feature.properties.code === D.code), { interactive: false, style: { color: '#dcebe3', weight: 1.5, fill: false } }).addTo(drawn);
  for (const { name, lat, lon } of D.towns) L.marker([lat, lon], { interactive: false, keyboard: false, zIndexOffset: -1000, icon: L.divIcon({ className: 'town', iconSize: null, html: el('span', {}, name) }) }).addTo(drawn);
  marks = Object.fromEntries(D.spots.map(spot => [spot.id, L.marker([spot.lat, spot.lon], {
    keyboard: false, title: `${spot.id}. ${spot.commune}, ${spot.place}`,
    icon: L.divIcon({ className: `spot ${spot.habitat}`, iconSize: [28, 28], html: String(spot.id) }),
  }).on('click', () => select(spot.id))]));
  fly(D.bounds, { padding: [14, 14] });
  drawFilters();
  drawOver();
  drawList();
  drawCalendar();
  drawSpecies();
  drawReliability();
  loadOutlook(visit);
};

const drawFilters = () => {
  const option = ([value, name]) => el('option', { value }, name);
  $('#f-species').replaceChildren(...[['', 'Toutes'], ...Object.entries(D.species).map(([key, kind]) => [key, kind.short])].map(option));
  $('#f-when').replaceChildren(...[['', 'Toute l\'année'], ...MONTHS.flatMap((_, m) => [2 * m, 2 * m + 1].map(i => [i, capital(half(i))]))].map(option));
  $('#f-habitat').replaceChildren(...[['', 'Tous'], ...Object.entries(HABITATS).filter(([key]) => D.spots.some(spot => spot.habitat === key))]
    .map(([key, name]) => {
      const button = el('button', { type: 'button', onclick: () => { filter.habitat = key; drawList(); } }, key && el('span', { className: `shape ${key}` }), name);
      button.dataset.key = key;
      return button;
    }));
};
$('#f-species').onchange = event => { filter.species = event.target.value; drawList(); drawOver(); };
$('#f-when').onchange = event => { filter.when = event.target.value; drawList(); };

const rank = () => {
  const { species, when, habitat } = filter, sorted = species || when !== '';
  const rows = D.spots.filter(spot => !habitat || spot.habitat === habitat).map(spot => {
    const values = Object.entries(spot.scores).filter(([key]) => !species || key === species)
      .map(([key, value]) => [key, when === '' ? value : value * D.species[key].season[when]]).sort((a, b) => b[1] - a[1]);
    return { spot, value: sorted ? Math.round(values[0]?.[1] ?? 0) : spot.index, best: values.slice(0, 2).map(([key]) => D.species[key].short) };
  });
  return sorted ? rows.filter(row => row.value >= 20).sort((a, b) => b.value - a.value) : rows;
};
const drawList = () => {
  const { species, when } = filter, rows = rank(), out = [];
  let group = '';
  for (const { spot, value, best } of rows) {
    if (!species && when === '' && spot.habitat !== group) out.push(el('h3', {}, HABITATS[group = spot.habitat]));
    const row = el('button', { className: 'row', type: 'button', onclick: () => select(spot.id) },
      el('span', { className: `num ${spot.habitat}` }, String(spot.id)),
      el('span', {}, el('b', {}, spot.commune), el('small', {}, spot.place), el('small', { className: 'coord' }, position(spot)), el('small', {}, best.join(', '))),
      el('span', { className: 'val' }, String(value), el('small', {}, el('br'), 'indice')));
    row.dataset.id = spot.id;
    out.push(row);
  }
  if (!rows.length) out.push(el('p', { className: 'pad' }, D.spots.length
    ? 'Aucun coin ne dépasse un indice de 20 pour ce choix. Essayez une autre période ou une autre espèce.'
    : 'Aucun coin accessible ne ressort dans ce département. La carte du potentiel reste consultable.'));
  $('#list').replaceChildren(...out);
  const visible = new Set(rows.map(({ spot }) => spot.id));
  for (const spot of D.spots) visible.has(spot.id) ? marks[spot.id].addTo(drawn) : drawn.removeLayer(marks[spot.id]);
  for (const chip of $('#f-habitat').children) chip.setAttribute('aria-pressed', chip.dataset.key === filter.habitat);
  const odds = when !== '' && Math.max(...D.climate.shares.map(share => share[when]));
  $('#f-note').textContent = nb(when !== '' ? `${plural(rows.length, 'coin')} pour ${half(when)}. La météo y est favorable ${percent(odds)} des années au mieux.`
    : species ? sentence(`${plural(rows.length, 'coin')}. Meilleure période : ${D.species[species].best}`) : 'Choisissez une espèce ou une période pour classer les coins.');
};

// ---------- one spot
const copy = (button, text) => {
  const label = button.textContent, say = message => { button.textContent = message; setTimeout(() => { button.textContent = label; }, 1800); };
  navigator.clipboard ? navigator.clipboard.writeText(text).then(() => say('Copié'), () => say('Copie refusée')) : say('Copie refusée');
};
$('#copy-all').onclick = event => copy(event.currentTarget, D.spots.map(spot => `${spot.id}\t${spot.commune}, ${spot.place}\t${position(spot)}`).join('\n'));

const link = (href, text) => el('a', { href, target: '_blank', rel: 'noopener' }, text);
const terms = rows => el('dl', { className: 'kv' }, rows.filter(([, text]) => text).flatMap(([term, text]) => [el('dt', {}, term), el('dd', {}, text)]));
const select = id => {
  const spot = D.spots.find(one => one.id === id), at = `${spot.lat},${spot.lon}`;
  selected = id;
  const button = el('button', { className: 'btn', type: 'button', onclick: () => copy(button, position(spot)) }, 'Copier');
  const kinds = Object.entries(spot.scores).filter(([, score]) => score >= 25).sort((a, b) => b[1] - a[1]).map(([key, score]) => {
    const bar = el('i');
    bar.style.width = `${score}%`;
    return el('div', { className: 'sp' }, el('span', {}, D.species[key].name), el('small', {}, D.species[key].best), el('strong', {}, String(score)), el('div', { className: 'gauge' }, bar));
  });
  const heading = el('h2', { tabIndex: -1 }, el('span', { className: `num ${spot.habitat}` }, String(id)), spot.commune);
  $('#detail').replaceChildren(...[
    el('button', { className: 'back', type: 'button', onclick: () => leave(true) }, 'Retour à la liste'),
    heading, el('p', { className: 'mute' }, spot.place),
    el('div', { className: 'copy' }, el('output', {}, position(spot)), button),
    el('div', { className: 'links' }, link(`https://www.google.com/maps/search/?api=1&query=${at}`, 'Google Maps'),
      link(`https://www.openstreetmap.org/?mlat=${spot.lat}&mlon=${spot.lon}#map=16/${spot.lat}/${spot.lon}`, 'OpenStreetMap'),
      spot.parking && link(`https://www.google.com/maps/dir/?api=1&destination=${spot.parking.lat},${spot.parking.lon}`, 'Itinéraire vers le parking')),
    spot.protected && el('p', { className: 'warn' }, `Attention, ${spot.protected.label} à ${distance(spot.protected.distance)} : ne vous en approchez pas.`),
    el('h3', {}, 'Espèces probables'), el('p', { className: 'mute' }, 'De 0 à 100 : la qualité du terrain pour l\'espèce, pas la chance de la trouver.'), ...kinds,
    el('h3', {}, 'Terrain'), terms([
      ['Arbres', capital(spot.trees) + (spot.height ? `, ${spot.height} m de haut` : '') + (spot.cover ? `, couvert ${spot.cover} %` : '')],
      ['Relief', `${spot.z} m d'altitude, ${spot.aspect ? `versant ${spot.aspect}, pente de ${spot.slope}°` : 'terrain plat'}`],
      ['Roche', capital(spot.rock || 'non décrite')],
      ['Satellite', spot.leaves && `feuillage plus humide en été que ${spot.leaves} % des milieux du même type`]]),
    el('h3', {}, 'Accès'), terms([
      ['Terrain', spot.forest || 'aucune forêt publique connue : demandez l\'accord du propriétaire'],
      ['Chemin', spot.path <= 20 ? 'au bord du chemin' : `à ${distance(spot.path)}`],
      ['Route', `à ${distance(spot.road)}`],
      ['Parking', spot.parking ? `à ${distance(spot.parking.distance)} à vol d'oiseau` : 'aucun trouvé à proximité']]),
    el('h3', {}, 'Météo'), el('p', { id: 'spot-weather' }),
    el('p', { className: 'mute' }, 'Mesures de Météo-France, prévision de ', link('https://open-meteo.com/', 'Open-Meteo.com')),
  ].filter(Boolean));
  $('#browse').hidden = true;
  $('#detail').hidden = false;
  $('.panel').scrollTop = 0;
  drawSpotWeather();
  if (ring) drawn.removeLayer(ring);
  ring = L.circle([spot.lat, spot.lon], { radius: 35, color: '#ff7a3c', weight: 4, fill: false, interactive: false }).addTo(drawn);
  for (const key in marks) marks[key].getElement()?.classList.toggle('on', +key === id);
  if (narrow.matches) $('#carte').scrollIntoView({ behavior: calm ? 'auto' : 'smooth' });
  calm ? map.setView([spot.lat, spot.lon], 16, { animate: false }) : map.flyTo([spot.lat, spot.lon], 16, { duration: 1.1 });
  heading.focus({ preventScroll: true });
};
const leave = focus => {
  const id = selected;
  selected = null;
  drawn.removeLayer(ring);
  marks[id].getElement()?.classList.remove('on');
  $('#detail').hidden = true;
  $('#browse').hidden = false;
  fly(D.bounds, { padding: [14, 14] });
  if (focus) $(`[data-id="${id}"]`)?.focus();
};

// ---------- weather of the next two weeks
const obstacle = ({ mm, temp }) => mm < D.rule.mm ? 'pas assez de pluie' : temp < D.rule.temp[0] ? 'trop froid' : 'trop chaud';
const drawSpotWeather = () => {
  const text = () => {
    if (!outlook) return outlookError || 'Prévision en cours de chargement…';
    const { days, best } = outlook.spots[D.spots.findIndex(({ id }) => id === selected)];
    if (!best) return 'Pas assez de mesures à proximité pour une prévision.';
    const data = `${best.mm} mm de pluie utile et ${number(best.temp)} °C de moyenne`;
    if (!days.length) return `Conditions non réunies d'ici deux semaines, ${obstacle(best)}. Au mieux, le ${day(best.date)} : ${data}.`;
    return `Conditions réunies ${days.length > 1 ? `entre le ${day(days[0])} et le ${day(days.at(-1))}` : `le ${day(days[0])}`} : ${data}.`;
  };
  $('#spot-weather').textContent = nb(text());
};
const loadOutlook = async mine => {
  outlookError = '';
  let summary;
  try {
    const loaded = await api(`/${D.code}/outlook`);
    if (mine !== visit) return;
    outlook = loaded;
    const good = outlook.spots.filter(({ days }) => days.length), known = outlook.spots.filter(({ best }) => best);
    if (good.length) summary = `Conditions réunies pour ${plural(good.length, 'coin')} sur ${outlook.spots.length}, dès le ${day(good.map(({ days }) => days[0]).sort()[0])}`;
    else if (known.length) {
      const reasons = known.map(({ best }) => obstacle(best));
      const count = reason => reasons.filter(one => one === reason).length;
      summary = `Conditions non réunies : ${[...reasons].sort((a, b) => count(b) - count(a))[0]}`;
    } else summary = D.spots.length ? 'Pas assez de mesures pour une prévision' : 'Aucun coin à suivre';
  } catch (error) {
    if (mine !== visit) return;
    summary = outlookError = `Prévision indisponible. ${error.message}`;
  }
  $('#facts div:last-child dd').textContent = nb(summary);
  if (selected) drawSpotWeather();
};

// ---------- calendar, species, reliability
const drawCalendar = () => {
  const row = (name, best, values, colour, tip) => el('tr', {}, el('th', { scope: 'row' }, el('span', {}, name, best && el('small', {}, best))),
    values.map((value, i) => {
      const cell = el('td', { className: `${colour}${i === thisHalf ? ' now' : ''}` }, el('span', { className: 'vh' }, tip(i)));
      cell.style.setProperty('--v', value);
      cell.dataset.tip = `${name}, ${half(i)} : ${tip(i)}`;
      return cell;
    }));
  const group = (name, rows) => rows.length && el('tbody', {}, el('tr', {}, el('th', { className: 'h', colSpan: 25, scope: 'rowgroup' }, name)), rows);
  const seen = (kinds, colour) => Object.values(kinds).map(kind => {
    const total = kind.halves.reduce((a, b) => a + b), peak = Math.max(...kind.halves);
    return row(kind.short, kind.best, kind.halves.map(n => n / peak), colour, i => `${plural(kind.halves[i], 'observation')} sur ${number(total)}, ${zone(kind.radius_km)}`);
  });
  const { bands, shares } = D.climate, top = Math.max(.1, ...shares.flat());
  const band = ([low, high]) => high > 9000 ? low ? `Plus de ${low} m` : 'Tout le département' : low ? `${low} à ${high} m` : `Moins de ${high} m`;
  $('#clim-scale').textContent = nb(`part des années favorables, de 0 à ${percent(top)}`);
  $('#when-text').textContent = nb(`${D.period ? `${sentence(`Le meilleur moment : ${D.period}`)} ` : ''}Chaque case vaut une quinzaine ; le cadre marque la date du jour.`);
  $('#calendar').replaceChildren(
    el('caption', { className: 'vh' }, 'Calendrier par quinzaine : météo favorable et observations par espèce'),
    el('colgroup', {}, el('col', { className: 'n' }), Array.from({ length: 24 }, () => el('col'))),
    el('thead', {}, el('tr', {}, el('th'), MONTHS.map(month => el('th', { colSpan: 2, scope: 'colgroup', title: month }, month[0].toUpperCase())))),
    ...[group('Météo favorable', bands.map((edges, b) => row(band(edges), '', shares[b].map(share => share / top), 'clim', i => `${percent(shares[b][i])} des années`))),
      group('Comestibles', seen(D.species, 'occ')), group('Toxiques à connaître', seen(D.toxic, 'tox'))].filter(Boolean));
};
const drawSpecies = () => $('#species').replaceChildren(...Object.entries(D.species).map(([key, kind]) => el('article', {},
  el('h3', {}, kind.name), el('i', {}, kind.latin), el('p', {}, kind.where),
  el('p', {}, el('strong', {}, 'Période : '), `${kind.best} (${kind.seen ? `${plural(kind.seen, 'observation')} dans le département` : 'aucune observation publiée dans le département'})`),
  el('p', {}, el('strong', {}, 'Attention : '), kind.beware),
  el('button', { className: 'btn plain', type: 'button', onclick: () => {
    if (selected) leave();
    Object.assign(filter, { species: key, when: '', habitat: '' });
    Object.assign(shown, { over: 'index' });
    $('#f-species').value = key;
    $('#f-when').value = '';
    $('#l-over').value = 'index';
    drawList();
    drawOver();
    $('#carte').scrollIntoView({ behavior: calm ? 'auto' : 'smooth' });
  } }, 'Voir sur la carte'))));
const drawReliability = () => {
  const kinds = Object.values(D.species), tested = kinds.filter(({ check }) => check.wins != null).sort((a, b) => b.check.wins - a.check.wins);
  $('#checks').hidden = !tested.length;
  $('#checks').replaceChildren(
    el('thead', {}, el('tr', {}, ['Espèce', 'Score', 'Marge à 90 %', 'Lieux', 'Verdict'].map(name => el('th', {}, name)))),
    el('tbody', {}, tested.map(({ name, check }) => el('tr', {}, el('th', { scope: 'row' }, name), el('td', {}, percent(check.wins)), el('td', {}, `${percent(check.low)} à ${percent(check.high)}`),
      el('td', {}, String(check.n)), el('td', {}, check.low > .5 ? 'Mieux que le hasard' : check.high < .5 ? 'Moins bien que le hasard' : 'Pas mieux que le hasard')))));
  const rest = kinds.filter(({ check }) => check.wins == null).map(({ short }) => short.toLowerCase());
  $('#unchecked').textContent = nb(rest.length ? `Trop peu d'observations précises ici pour tester : ${rest.join(', ')}. Leur indice repose sur l'écologie connue des espèces.` : '');
  const { mm, days, temp, test } = D.rule;
  $('#rule-check').textContent = nb(`La règle « ${mm} mm tombés ${days[0]} à ${days[1]} jours avant, et ${number(temp[0])} à ${number(temp[1])} °C » a été réglée sur les Bouches-du-Rhône. ${test
    ? `Ici, elle était remplie pour ${percent(test.met)} des ${number(test.n)} observations d'automne, contre ${percent(test.usual)} aux mêmes dates des autres années${test.useful ? '' : ' : l\'écart est trop faible pour s\'y fier'}.`
    : 'Il y a trop peu d\'observations datées ici pour la tester.'}`);
  const { lidar, sentinel, stations, measured_until: last, natural_km2: area } = D.sources, year = sentinel[0].slice(0, 4);
  $('#data').replaceChildren(...[
    `${number(area)} km² de milieux naturels notés, en carrés de 20 m.`,
    lidar > .98 ? 'LiDAR HD publié sur tout le département.' : `LiDAR HD publié sur ${percent(lidar)} des milieux naturels. Ailleurs, la hauteur des arbres est supposée moyenne.`,
    `Images Sentinel-2 : ${plural(sentinel.length, 'date')} entre le ${day(sentinel[0])} et le ${day(sentinel.at(-1))} ${year}. Contient des données Copernicus Sentinel modifiées ${year}.`,
    `${plural(stations, 'station')} Météo-France, mesures jusqu'au ${day(last)} ${last.slice(0, 4)}.`,
  ].map(text => el('li', {}, text)));
};
$('#again').onclick = async event => {
  const button = event.currentTarget, department = departments.find(({ code }) => code === D.code);
  try { await launch(D.code); scrollTo(0, 0); follow(department); } catch (error) { button.after(el('p', { className: 'warn', role: 'alert' }, error.message)); }
};

// ---------- start
const tip = $('#tip'), showTip = event => {
  const target = event.target.closest?.('[data-tip]');
  tip.hidden = !target;
  if (!target) return;
  tip.textContent = nb(target.dataset.tip);
  const box = target.getBoundingClientRect(), width = tip.offsetWidth;
  tip.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, box.left + box.width / 2 - width / 2))}px`;
  tip.style.top = `${Math.max(8, box.top - tip.offsetHeight - 8)}px`;
};
document.addEventListener('pointerover', showTip);
addEventListener('scroll', () => { tip.hidden = true; }, { passive: true });
const texts = document.createTreeWalker($('#more'), NodeFilter.SHOW_TEXT);
while (texts.nextNode()) texts.currentNode.nodeValue = nb(texts.currentNode.nodeValue);
addEventListener('hashchange', route);
ready = new Set((await api().catch(() => ({ ready: [] }))).ready);
route();
