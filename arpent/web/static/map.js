const PALETTE = ['#0f5c66','#2a9d8f','#95cf5f','#f4d150','#f0913f','#df3f2b'];
// Read from CSS so the theme owns it in one place. maplibre paint values are
// plain strings, not var() — the mesh has to be repainted when it changes.
const cssVar = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
let MISSING = '#d6d8db';

// A basemap CDN can be unreachable from the browser while the app itself is
// fine: an ad filter, a corporate resolver, a TLS proxy that mangles the
// vector tiles. Our own layers keep drawing, so the page shows listings
// floating on white and reads as "the map is broken". `FALLBACK` is the same
// basemap from the *other* provider, switched to after a few tile errors.
const FALLBACK = {
  clair: 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json',
  nuit: 'https://tiles.openfreemap.org/styles/dark',
};

const BASEMAPS = {
  clair: 'https://tiles.openfreemap.org/styles/liberty',
  nuit: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
  satellite: {
    version: 8, glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
    sources: { esri: { type:'raster', tileSize:256, attribution:'Esri, Maxar, Earthstar Geographics',
      tiles:['https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'] } },
    layers: [{ id:'esri', type:'raster', source:'esri' }]
  }
};

const f0 = n => (n === null || n === undefined) ? '—' : Math.round(n).toLocaleString('fr-FR');
const eur = n => f0(n) + ' €';
const ppm = n => f0(n) + ' €/m²';
const km = n => f0(n) + ' km';
/** Epoch seconds → how long ago, at the grain that matters for "still online". */
const ago = t => {
  const h = (Date.now() / 1000 - t) / 3600;
  return h < 1 ? "< 1 h" : h < 24 ? Math.floor(h) + ' h' : Math.floor(h / 24) + ' j';
};
const yr = n => (n === null || n === undefined) ? '—' : String(Math.round(n));
const m2 = n => f0(n) + ' m²';
const pct = n => (n === null || n === undefined) ? '—' : (n > 0 ? '+' : '') + n.toFixed(0) + ' %';

// --------------------------------------------------------------- mesh metrics
//
// `fmt` is used by the legend, the tooltip and the compare panel; `suffix` and
// `plain` build the label drawn *inside* the mesh — maplibre formats that one
// itself, from a style expression, because it re-renders on every frame.

// `source` on a metric overrides the kind's default mesh: the yield is the
// ratio of two datasets, so it belongs to neither the sale mesh nor the rental
// one, and it is worth reading from both markets.
const M_YIELD = {
  yield_pct:  { label:'Rendement brut (%)', source:'yield', fmt: n => n.toFixed(1) + ' %',
                suffix:' %', digits:1 },
  rent_ppsqm: { label:'Loyer médian €/m²',  source:'yield', fmt: ppm, suffix:' €/m²' },
  sale_ppsqm: { label:'Prix de vente médian €/m² (base du rendement)',
                source:'yield', fmt: ppm, suffix:' €/m²' },
};

const MESH_DVF = {
  median_ppsqm:        { label:'Médiane €/m² (ventes)',   fmt: ppm, suffix:' €/m²' },
  n:                   { label:'Nombre de ventes',        fmt: n => f0(n) + ' ventes' },
  median_price:        { label:'Prix médian',             fmt: eur, suffix:' €' },
  median_surface:      { label:'Surface médiane',         fmt: m2,  suffix:' m²' },
  last_year:           { label:'Dernière vente',          fmt: yr,  plain:true },
  median_ppsqm_maison: { label:'Médiane €/m² · maisons',  fmt: ppm, suffix:' €/m²' },
  median_ppsqm_appart: { label:'Médiane €/m² · apparts',  fmt: ppm, suffix:' €/m²' },
  ...M_YIELD,
};

const MESH_RENT = {
  median_ppsqm:   { label:'Loyer médian €/m²',   fmt: ppm, suffix:' €/m²' },
  median_price:   { label:'Loyer médian',        fmt: eur, suffix:' €' },
  n:              { label:"Nombre d'annonces",   fmt: n => f0(n) + ' biens' },
  median_surface: { label:'Surface médiane',     fmt: m2,  suffix:' m²' },
  ...M_YIELD,
};

const MESH_CAR = {
  median_price:   { label:'Prix médian',           fmt: eur, suffix:' €' },
  n:              { label:"Nombre d'annonces",     fmt: n => f0(n) + ' autos' },
  median_mileage: { label:'Kilométrage médian',    fmt: km,  suffix:' km' },
  median_year:    { label:'Année médiane',         fmt: yr,  plain:true },
};

// -------------------------------------------------------------- point metrics
//
// Numeric ones are classed on the listings actually loaded; categorical ones
// have a fixed key so colours stay stable while panning.

// `positive` drops the zeros before classing: two thirds of the listings sit
// at or above their local median and score exactly 0, which would otherwise
// swallow four of the six classes and flatten every real bargain into one.
const P_SCORE  = { label:'Sous-cotation (score)', fmt: n => n.toFixed(2), positive: true };
const P_DECOTE = { label:'Décote vs marché', fmt: n => n.toFixed(0) + ' %' };
const P_PRICE  = { label:'Prix', fmt: eur };
const P_TYPE   = { label:'Type de bien', cats: {
    apartment:'#3b76d1', house:'#2a9d8f', immeuble:'#8a5fd1',
    land:'#c9a227', parking:'#6b7480', other:'#b8bcc2' } };
const P_DPE    = { label:'Classe énergie (DPE)', cats: {
    A:'#1a7d3f', B:'#4faa4a', C:'#a6c94a', D:'#f4d150',
    E:'#f0a83f', F:'#e8722e', G:'#df3f2b' } };

const POINTS_SALE = {
  score: P_SCORE, decote_pct: P_DECOTE,
  price_per_sqm: { label:'Prix au m²', fmt: ppm },
  price: P_PRICE, property_type: P_TYPE, dpe: P_DPE,
};

// No score: a rent has no DVF reference, and the server declines to invent one.
const POINTS_RENT = {
  price_per_sqm: { label:'Loyer au m²', fmt: ppm },
  price: { label:'Loyer', fmt: eur }, property_type: P_TYPE, dpe: P_DPE,
};

// Fuel and gearbox keys are the labels leboncoin publishes, accents included —
// they arrive that way in the DB and the paint expression compares raw values.
const POINTS_CAR = {
  score: P_SCORE, decote_pct: P_DECOTE, price: P_PRICE,
  mileage_km: { label:'Kilométrage', fmt: km },
  year: { label:'Année', fmt: yr },
  fuel: { label:'Carburant', cats: {
    'Essence':'#f0913f', 'Diesel':'#6b7480', 'Électrique':'#2a9d8f',
    'Hybride':'#3b76d1', 'GPL':'#c9a227' } },
  gearbox: { label:'Boîte', cats: { 'Manuelle':'#3b76d1', 'Automatique':'#8a5fd1' } },
};

// ------------------------------------------------------------- list columns
//
// `key` is the row field, `sort` the server sort that keeps the right rows when
// the payload is capped (absent = the browser sorts the page it has).

const COLS_IMMO = [
  { key:'title', label:'Annonce', text:true },
  { key:'price', label:'Prix', fmt:eur, sort:'price_asc' },
  { key:'price_per_sqm', label:'€/m²', fmt:f0, sort:'ppsqm_asc' },
  { key:'surface', label:'Surface', fmt:f0, sort:'surface_desc' },
  { key:'rooms', label:'P.', fmt:f0 },
  { key:'decote_pct', label:'Décote', fmt: n => n == null ? '—' : n.toFixed(0) + ' %' },
  { key:'score', label:'Score', fmt: n => n == null ? '—' : n.toFixed(2) },
  { key:'last_seen_at', label:'Vue', fmt: ago },
  { key:'city', label:'Ville', text:true },
];

const COLS_CAR = [
  { key:'title', label:'Annonce', text:true },
  { key:'price', label:'Prix', fmt:eur, sort:'price_asc' },
  { key:'year', label:'Année', fmt:yr, sort:'year_desc' },
  { key:'mileage_km', label:'Km', fmt:f0, sort:'mileage_asc' },
  { key:'fuel', label:'Carb.', text:true },
  { key:'decote_pct', label:'Décote', fmt: n => n == null ? '—' : n.toFixed(0) + ' %' },
  { key:'score', label:'Score', fmt: n => n == null ? '—' : n.toFixed(2) },
  { key:'last_seen_at', label:'Vue', fmt: ago },
  { key:'city', label:'Ville', text:true },
];

// ----------------------------------------------------------------- filters
//
// One row per field: `k` is both the input id and the query-string key the
// server whitelists (see data.filter_sql), so a new filter is one line here
// and one line there.
const F_PRICE = [
  { k:'price_min', label:'Prix min', type:'number' },
  { k:'price_max', label:'Prix max', type:'number' },
  // Last time a scrape saw the ad. There is no "still online" flag short of
  // re-visiting each ad, so recently seen is the honest proxy for it.
  { k:'seen_days', label:'Vue il y a moins de', type:'select',
    options:[['','Toujours'],['1','24 h'],['3','3 jours'],['7','7 jours'],['30','30 jours']] },
];
const F_IMMO = [
  ...F_PRICE,
  { k:'surface_min', label:'Surface min', type:'number' },
  { k:'surface_max', label:'Surface max', type:'number' },
  { k:'rooms_min', label:'Pièces min', type:'number' },
  { k:'property_type', label:'Type de bien', type:'select',
    options:[['','Tous'],['apartment','Appartement'],['house','Maison'],
             ['immeuble','Immeuble'],['land','Terrain'],['parking','Parking']] },
  { k:'dpe', label:'DPE', type:'select',
    options:[['','Tous'],['A','A'],['B','B'],['C','C'],['D','D'],['E','E'],['F','F'],['G','G']] },
];
const F_CAR = [
  { k:'brand', label:'Marque', type:'text', facet:'brand' },
  { k:'model', label:'Modèle', type:'text', facet:'model' },
  ...F_PRICE,
  { k:'year_min', label:'Année min', type:'number' },
  { k:'year_max', label:'Année max', type:'number' },
  { k:'mileage_max', label:'Km max', type:'number' },
  { k:'fuel', label:'Carburant', type:'select',
    options:[['','Tous'],['essence','Essence'],['diesel','Diesel'],
             ['electrique','Électrique'],['hybride','Hybride'],['gpl','GPL']] },
  { k:'gearbox', label:'Boîte', type:'select',
    options:[['','Toutes'],['manuelle','Manuelle'],['automatique','Automatique']] },
];

// ------------------------------------------------------------------- kinds
//
// One entry per thing the map can show. `source` is which mesh goes under the
// points: notarial sales for the sale market, the ads themselves for rents and
// for cars — nobody publishes what a used car actually sold for.
const KINDS = {
  for_sale: { label:'Vente', source:'dvf', mesh:MESH_DVF, metric:'median_ppsqm',
              points:POINTS_SALE, point:'score', cols:COLS_IMMO, filters:F_IMMO,
              meshLabel:'Mailles · ventes DVF', unit:'biens' },
  for_rent: { label:'Location', source:'listings', mesh:MESH_RENT, metric:'median_ppsqm',
              points:POINTS_RENT, point:'price_per_sqm', cols:COLS_IMMO, filters:F_IMMO,
              meshLabel:'Mailles · loyers demandés', unit:'biens' },
  car:      { label:'Voitures', source:'listings', mesh:MESH_CAR, metric:'median_price',
              points:POINTS_CAR, point:'score', cols:COLS_CAR, filters:F_CAR,
              meshLabel:'Mailles · prix demandés', unit:'autos' },
};
// Set by the server (web/app.py) when ARPENT_CARS is on.
if (!('cars' in document.body.dataset)) delete KINDS.car;

// H3 resolution → what a cell of it is, in words. The reference tool offers
// administrative levels (département, ville, quartier, parcelle); ours are
// equal-area hexagons, so the level names are approximations and the edge
// length is shown next to each one rather than implied.
const LEVELS = [
  ['auto', 'Auto (suit le zoom)'],
  ['5', 'Région · 9,9 km'],
  ['6', 'Agglomération · 3,7 km'],
  ['7', 'Ville · 1,4 km'],
  ['8', 'Quartier · 530 m'],
  ['9', 'Îlot · 200 m'],
  ['10', 'Pâté de maisons · 76 m'],
];

// A stored choice wins over the OS one, and the theme has to be on the html
// element before the first paint or the panels flash white on a dark screen.
const storedTheme = localStorage.getItem('arpent.theme');
const initialTheme = storedTheme
  || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
document.documentElement.dataset.theme = initialTheme;
MISSING = cssVar('--missing') || MISSING;

const state = {
  base: initialTheme === 'dark' ? 'nuit' : 'clair',
  theme: initialTheme,
  kind: 'for_sale', view: 'map', level: 'auto',
  metric: 'median_ppsqm', point: 'score',
  cells: true, points: true, meshLabels: true, priceLabels: true,
  minScore: 0, tab: 'couches',
  filters: {}, sort: null, listSort: { key:'score', desc:true },
  breaks: [], pointBreaks: [], summary: null, cars: null, models: [],
  listings: [], communes: [], compare: [],
  cellRes: 8, source: 'dvf', truncated: false,
};

const cfg = () => KINDS[state.kind];

// MapLibre comes from unpkg: a network filter or a CDN failure can keep it out.
// The page then says so, and a stand-in that does nothing takes the map's place
// so that tabs, theme and views go on answering.
// Asked as the lines below name it: a bare global, wherever the page keeps it.
const noMap = typeof maplibregl === 'undefined';
const map = noMap ? { on() {}, once() {}, setStyle() {}, getLayer() {} } : new maplibregl.Map({
  container: 'map', style: BASEMAPS[state.base], center: [6.18, 48.69], zoom: 12,
  hash: true, attributionControl: { compact: true },
});
if (noMap) {
  document.body.classList.add('nomap');
  document.getElementById('nomap').hidden = false;
} else {
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-left');
  map.addControl(new maplibregl.ScaleControl({ maxWidth: 90 }));
}

// Basemap failures are silent otherwise — maplibre keeps rendering our layers
// on a white background and nothing says why. Name the host, then switch to
// the other provider. A dead style is fatal at the first error; a tile error
// is not (a 404 at a tile boundary is normal), so those need three.
let tileErrors = 0, switchedBasemap = false;
map.on('error', e => {
  if (e.sourceId === 'cells' || e.sourceId === 'points') return;   // ours, not the basemap
  const url = e.error?.url;
  const host = url ? String(url).split('/')[2] : 'fond de carte';
  const fatal = !map.isStyleLoaded();          // the style json itself never landed
  setFoot(`fond de carte injoignable (${host})`);
  const alt = FALLBACK[state.base];
  if (switchedBasemap || !alt || (!fatal && ++tileErrors < 3)) return;
  switchedBasemap = true;
  setFoot(`${host} injoignable — bascule sur un fond de secours`);
  map.once('idle', () => { addLayers(); refresh(); });
  map.setStyle(alt);
});

const EMPTY = { type:'FeatureCollection', features:[] };

// Bumped on every layer rebuild (load, basemap switch), so an async probe that
// was in flight across one of those knows its style is gone.
let styleGen = 0;
// null = not probed yet, false = the basemap cannot serve the label glyphs.
let labelsOk = null;

const OUR_LAYERS = ['cells-fill','cells-line','cells-hover','cells-label',
                    'points-halo','points-dot','points-label','points-cluster'];

// ------------------------------------------------------------------- pills
//
// The value labels of the reference tool are rounded rectangles with the number
// inside, not bare text on the map. maplibre draws those from a *stretchable*
// icon: one small rounded-rect image whose middle is allowed to stretch, fitted
// to the label by `icon-text-fit`. Generating it in a canvas avoids shipping a
// sprite sheet for two rectangles.
function pillImage(fill) {
  const r = 7, w = 40, h = 30, s = 2;            // s = pixelRatio
  const cv = document.createElement('canvas');
  cv.width = w * s; cv.height = h * s;
  const ctx = cv.getContext('2d');
  ctx.scale(s, s);
  ctx.beginPath();
  ctx.moveTo(r, 0);
  ctx.arcTo(w, 0, w, h, r); ctx.arcTo(w, h, 0, h, r);
  ctx.arcTo(0, h, 0, 0, r); ctx.arcTo(0, 0, w, 0, r);
  ctx.closePath();
  ctx.fillStyle = fill; ctx.fill();
  ctx.lineWidth = 1.4; ctx.strokeStyle = 'rgba(255,255,255,.9)'; ctx.stroke();
  const img = ctx.getImageData(0, 0, cv.width, cv.height);
  return {
    image: { width: img.width, height: img.height, data: img.data },
    // Only the middle band stretches, so the corners keep their radius; the
    // content box is where the text is allowed to sit.
    options: { pixelRatio: s, stretchX: [[r * s, (w - r) * s]],
               stretchY: [[r * s, (h - r) * s]],
               content: [3 * s, 2 * s, (w - 3) * s, (h - 2) * s] },
  };
}

function addPills() {
  [['pill-accent', cssVar('--accent') || '#d93a26'],
   ['pill-ink', cssVar('--ink') || '#14181c']].forEach(([id, fill]) => {
    if (map.hasImage(id)) map.removeImage(id);
    const p = pillImage(fill);
    map.addImage(id, p.image, p.options);
  });
}

// The label font has to exist in the basemap's glyph endpoint, and the two
// providers ship different families (Noto Sans on OpenFreeMap, Open Sans on
// Carto). Asking for the wrong one draws nothing at all, so the stack is taken
// from the style itself — preferring a bold face, since a pill label is chrome.
//
// And the glyphs have to be *reachable*: a symbol layer whose glyphs fail to
// load takes down every layer of its source with it — the choropleth included,
// silently, with no error event to catch. That is why the label layers are
// added only once the endpoint has answered, rather than optimistically.
// What the satellite style's own glyph endpoint (OpenFreeMap) serves. It has no
// symbol layer of its own to copy a stack from, and a basemap with no place
// names is exactly the one where the mesh labels carry the most.
const FALLBACK_FONT = ['Noto Sans Bold', 'Noto Sans Regular'];

function pickFont() {
  let layers = [];
  try { layers = map.getStyle().layers || []; } catch { return FALLBACK_FONT; }
  let plain = null;
  for (const l of layers) {
    const f = l.layout && l.layout['text-font'];
    if (!Array.isArray(f) || !f.length || typeof f[0] !== 'string') continue;
    if (f.some(n => /bold|semibold|medium/i.test(n))) return f;
    plain = plain || f;
  }
  return plain || FALLBACK_FONT;
}

/** Can this style's glyphs actually be fetched for `font`? Probed once per
 *  style, since the answer is a property of the basemap provider. */
async function glyphsReachable(font) {
  let tpl = null;
  try { tpl = map.getStyle().glyphs; } catch { return false; }
  if (!tpl || !font) return false;
  const url = tpl.replace('{fontstack}', encodeURIComponent(font.join(',')))
                 .replace('{range}', '0-255');
  try { return (await fetch(url)).ok; } catch { return false; }
}

/** The label a mesh cell shows: its value, formatted by maplibre itself. */
function valueLabelExpr(prop, mcfg) {
  const num = mcfg.plain
    ? ['to-string', ['round', ['to-number', ['get', prop]]]]
    : ['number-format', ['to-number', ['get', prop]],
       { locale:'fr-FR', 'max-fraction-digits': mcfg.digits || 0,
         'min-fraction-digits': mcfg.digits || 0 }];
  const text = mcfg.suffix ? ['concat', num, mcfg.suffix] : num;
  // An empty string is how a symbol layer says "no label here"; a null value
  // would otherwise render as the word "null" in a pill.
  return ['case', ['==', ['get', prop], null], '', text];
}

function addLayers() {
  // setStyle() discards the whole style, so this runs again on every basemap
  // switch and has to be safe to call twice.
  styleGen++;
  OUR_LAYERS.forEach(l => { if (map.getLayer(l)) map.removeLayer(l); });
  ['cells','points'].forEach(s => { if (map.getSource(s)) map.removeSource(s); });
  addPills();

  map.addSource('cells', { type:'geojson', data: EMPTY });
  map.addLayer({ id:'cells-fill', type:'fill', source:'cells',
    paint: { 'fill-color': MISSING, 'fill-opacity': 0.55 } });
  map.addLayer({ id:'cells-line', type:'line', source:'cells',
    paint: { 'line-color':'#ffffff', 'line-width':0.4, 'line-opacity':0.5 } });
  map.addLayer({ id:'cells-hover', type:'line', source:'cells',
    filter: ['==', ['get','cell'], ''],
    paint: { 'line-color':'#14181c', 'line-width':1.6 } });

  // Clustered on purpose: at département scale a city is 400 overlapping dots,
  // and "34 biens" in one pill is the reference tool's answer to that.
  map.addSource('points', {
    type:'geojson', data: EMPTY, cluster: true, clusterRadius: 46, clusterMaxZoom: 14,
  });
  const single = ['!', ['has', 'point_count']];
  map.addLayer({ id:'points-halo', type:'circle', source:'points', filter: single,
    paint: { 'circle-radius': ['interpolate',['linear'],['zoom'],9,4.2,16,11],
             'circle-color':'#ffffff', 'circle-opacity':0.85 } });
  map.addLayer({ id:'points-dot', type:'circle', source:'points', filter: single,
    paint: { 'circle-radius': ['interpolate',['linear'],['zoom'],9,2.9,16,8],
             'circle-color': '#df3f2b', 'circle-stroke-width':0.4,
             'circle-stroke-color':'rgba(0,0,0,.35)' } });
  paintCells(); paintPoints();
  boostPlaceLabels();
  addLabelLayers();
}

/** The three pill layers — mesh value, listing price, cluster count.
 *
 *  Deferred behind the glyph probe: added optimistically, a basemap whose font
 *  server is unreachable would blank the mesh and the markers as well as the
 *  labels, and nothing in maplibre reports it. */
async function addLabelLayers() {
  const font = pickFont();
  const stamp = styleGen;
  if (!(await glyphsReachable(font))) {
    labelsOk = false;
    setFoot('étiquettes désactivées : glyphes du fond de carte injoignables');
    return;
  }
  // A basemap switch while the probe was in flight: those layers belong to a
  // style that is already gone.
  if (stamp !== styleGen || !map.getSource('cells')) return;
  labelsOk = true;
  const single = ['!', ['has', 'point_count']];
  map.addLayer({ id:'cells-label', type:'symbol', source:'cells',
    layout: {
      'text-field': '', 'text-size': 11.5, 'text-font': font,
      'icon-image': 'pill-ink', 'icon-text-fit': 'both',
      'icon-text-fit-padding': [2.5, 7, 2.5, 7],
      // Busiest cell wins the collision: a mesh label that flickers between
      // two neighbours on every pan is worse than one that never appears.
      'symbol-sort-key': ['-', 0, ['coalesce', ['get','n'], 0]],
      'text-allow-overlap': false, 'icon-allow-overlap': false,
      'text-padding': 3,
    },
    paint: { 'text-color': '#ffffff' } });
  map.addLayer({ id:'points-label', type:'symbol', source:'points', filter: single,
    minzoom: 13,                       // below this the dots already crowd
    layout: {
      'text-field': valueLabelExpr('price', { suffix:' €' }),
      'text-size': 11, 'text-font': font,
      'text-offset': [0, -1.35],
      'icon-image': 'pill-accent', 'icon-text-fit': 'both',
      // No icon-offset: icon-text-fit already fits the pill around the
      // *offset* text, so offsetting the icon again lifts it off the price.
      'icon-text-fit-padding': [2.5, 7, 2.5, 7],
      'symbol-sort-key': ['-', 0, ['coalesce', ['get','score'], 0]],
      'text-allow-overlap': false, 'icon-allow-overlap': false, 'text-padding': 2,
    },
    paint: { 'text-color': '#ffffff' } });
  map.addLayer({ id:'points-cluster', type:'symbol', source:'points',
    filter: ['has', 'point_count'],
    layout: {
      'text-field': ['concat', ['get','point_count_abbreviated'], ' ', cfg().unit],
      'text-size': 11.5, 'text-font': font,
      'icon-image': 'pill-accent', 'icon-text-fit': 'both',
      'icon-text-fit-padding': [3, 8, 3, 8],
      'symbol-sort-key': ['-', 0, ['get', 'point_count']],
      'text-allow-overlap': false, 'icon-allow-overlap': false, 'text-padding': 2,
    },
    paint: { 'text-color': '#ffffff' } });
  paintCells(); paintPoints();
}

// Basemap place labels are sized for a general-purpose map. On a working map
// you read town names constantly, so they are scaled up — but scaled up *by
// zoom*, so a wide view keeps only the large places legible instead of turning
// into a wall of hamlet names.
const LABEL_SCALE = [[4, 0.95], [8, 1.2], [12, 1.4], [16, 1.55]];
const IS_PLACE = /place|city|town|village|settlement|locality/i;
// Everything else that carries text: growing road shields or POI names would
// crowd out the very labels this is meant to make readable.
const NOT_PLACE = /country|continent|state|region|province|ocean|marine|water|poi|road|street|highway|housenum|building|transit|airport|park_|boundary/i;

/** The scale factor at one zoom, interpolated between LABEL_SCALE's points. */
function scaleAt(zoom) {
  const s = LABEL_SCALE;
  if (zoom <= s[0][0]) return s[0][1];
  for (let i = 1; i < s.length; i++) {
    if (zoom > s[i][0]) continue;
    const [z0, f0v] = s[i - 1], [z1, f1v] = s[i];
    return f0v + (f1v - f0v) * (zoom - z0) / (z1 - z0);
  }
  return s[s.length - 1][1];
}

/** `{interp, stops}` out of whatever shape a style used for `text-size`, or
 *  null when the shape is not a plain zoom curve we can rescale.
 *
 *  Three shapes are live in the two basemaps we ship, which is why this is not
 *  a one-liner: Carto writes legacy `{stops:…}` functions, OpenFreeMap writes
 *  `['interpolate', …]` expressions, and both use bare numbers here and there.
 *  Handling only the first two of the three is how the light theme silently
 *  went unscaled while the dark one worked. */
function sizeCurve(size) {
  if (typeof size === 'number') {
    return { interp: ['linear'], stops: LABEL_SCALE.map(([z]) => [z, size]) };
  }
  if (size && Array.isArray(size.stops)) {
    const stops = size.stops.filter(p => Array.isArray(p) && typeof p[1] === 'number');
    return stops.length ? { interp: ['linear'], stops } : null;
  }
  if (Array.isArray(size) && size[0] === 'interpolate'
      && Array.isArray(size[2]) && size[2][0] === 'zoom') {
    const stops = [];
    for (let i = 3; i + 1 < size.length; i += 2) {
      // A data-driven output (['get', …]) cannot be multiplied by a constant
      // here, and guessing a replacement would throw away the style's logic.
      if (typeof size[i] !== 'number' || typeof size[i + 1] !== 'number') return null;
      stops.push([size[i], size[i + 1]]);
    }
    // Keep the author's easing — liberty uses ['exponential', 1.2], not linear.
    return stops.length ? { interp: size[1], stops } : null;
  }
  return null;
}

// Same style, already scaled: `addLayers()` runs on load *and* after every
// basemap switch, and since the array form is now rescalable a second pass
// over an unchanged style would scale what it already scaled. A style change
// resets text-size, so the layer count plus the bottom layer's id is enough to
// tell "new style" from "same style, our layers re-added".
let boostSig = '';

function boostPlaceLabels() {
  let layers;
  try { layers = map.getStyle().layers || []; } catch { return 0; }  // satellite: no labels
  const sig = `${layers.length}:${layers[0] ? layers[0].id : ''}`;
  if (sig === boostSig) return 0;
  boostSig = sig;
  let done = 0;
  for (const layer of layers) {
    if (layer.type !== 'symbol') continue;
    const hay = `${layer.id} ${layer['source-layer'] || ''}`;
    if (!IS_PLACE.test(hay) || NOT_PLACE.test(hay)) continue;
    const curve = sizeCurve(layer.layout && layer.layout['text-size']);
    if (!curve) continue;
    // The scale is baked into the stop values rather than multiplied over
    // them: maplibre rejects ['zoom'] nested inside another expression, so
    // ['*', size, interpolate(zoom)] throws on every single layer.
    const expr = ['interpolate', curve.interp, ['zoom']];
    for (const [z, v] of curve.stops) expr.push(z, +(v * scaleAt(z)).toFixed(2));
    // interpolate needs two stops; a one-stop curve would be invalid.
    if (curve.stops.length === 1) {
      const [z, v] = curve.stops[0];
      expr.push(z + 4, +(v * scaleAt(z + 4)).toFixed(2));
    }
    try { map.setLayoutProperty(layer.id, 'text-size', expr); done++; }
    catch (e) { console.warn('text-size', layer.id, e.message); }
  }
  return done;
}

/** Step expression over `breaks`, with an explicit null branch: a mesh with no
 *  house sale has no house median, and grey says that better than colour 1. */
function stepExpr(prop, breaks, colors, positive) {
  if (!breaks.length) return positive ? MISSING : colors[0];
  const step = ['step', ['to-number', ['get', prop]], colors[0]];
  breaks.forEach((b, i) => step.push(b, colors[Math.min(i + 1, colors.length - 1)]));
  // `positive`: a listing at or above its local median has nothing to report,
  // and grey says that where the darkest class would read as a value.
  const missing = positive
    ? ['any', ['==', ['get', prop], null], ['<=', ['to-number', ['get', prop]], 0]]
    : ['==', ['get', prop], null];
  return ['case', missing, MISSING, step];
}

/** setLayoutProperty for a layer that may not exist: the pill layers arrive
 *  asynchronously, and only if the basemap can serve their glyphs. */
function setLayout(layer, prop, value) {
  if (map.getLayer(layer)) map.setLayoutProperty(layer, prop, value);
}

function paintCells() {
  if (!map.getLayer('cells-fill')) return;
  map.setPaintProperty('cells-fill', 'fill-color', stepExpr('value', state.breaks, PALETTE));
  setLayout('cells-fill', 'visibility', state.cells ? 'visible' : 'none');
  setLayout('cells-line', 'visibility', state.cells ? 'visible' : 'none');
  setLayout('cells-label', 'text-field', valueLabelExpr('value', meshMetric()));
  setLayout('cells-label', 'visibility',
    state.cells && state.meshLabels ? 'visible' : 'none');
}

function paintPoints() {
  if (!map.getLayer('points-dot')) return;
  const pcfg = pointMetric();
  let color;
  if (pcfg.cats) {
    const m = ['match', ['coalesce', ['get', state.point], 'other']];
    Object.entries(pcfg.cats).forEach(([k, v]) => m.push(k, v));
    m.push('#b8bcc2');
    color = m;
  } else {
    color = stepExpr(state.point, state.pointBreaks, PALETTE, pcfg.positive);
  }
  map.setPaintProperty('points-dot', 'circle-color', color);
  setLayout('points-cluster', 'text-field',
    ['concat', ['get','point_count_abbreviated'], ' ', cfg().unit]);
  ['points-dot','points-halo'].forEach(l =>
    setLayout(l, 'visibility', state.points ? 'visible' : 'none'));
  setLayout('points-cluster', 'visibility', state.points ? 'visible' : 'none');
  setLayout('points-label', 'visibility',
    state.points && state.priceLabels ? 'visible' : 'none');
}

/** The mesh metric config, falling back when a kind switch leaves a metric
 *  behind that its new mesh does not have. */
/** The mesh this view reads: the kind's, unless the chosen metric names its
 *  own (the yield lives in neither the sale mesh nor the rental one). */
function meshSource() {
  return meshMetric().source || cfg().source;
}

function meshMetric() {
  const set = cfg().mesh;
  return set[state.metric] || set[cfg().metric];
}

function pointMetric() {
  const set = cfg().points;
  return set[state.point] || set[cfg().point];
}

/** Quantile cuts on the loaded listings — the same classing the server does
 *  for meshes, done here because the population is whatever is on screen. */
function pointBreaks() {
  const pcfg = pointMetric();
  if (pcfg.cats) return [];
  const vals = state.listings.map(l => l[state.point]);
  return quantiles(pcfg.positive ? vals.filter(v => v > 0) : vals);
}

function quantiles(values, classes = 6) {
  const xs = values.filter(v => typeof v === 'number' && isFinite(v)).sort((a,b) => a-b);
  if (xs.length < classes) return [];
  const out = [];
  for (let i = 1; i < classes; i++) out.push(xs[Math.floor(i * xs.length / classes)]);
  return [...new Set(out.map(v => Math.round(v * 100) / 100))];
}

function bbox() {
  const b = map.getBounds();
  return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(v => v.toFixed(5)).join(',');
}

/** Query string for the API: the view, the kind, the filters. One builder so a
 *  filter can never reach the mesh but miss the points. */
function params(extra) {
  const p = new URLSearchParams({ bbox: bbox() });
  if (state.level === 'auto') p.set('zoom', map.getZoom().toFixed(2));
  else p.set('res', state.level);
  if (state.kind) p.set('kind', state.kind);
  for (const [k, v] of Object.entries(state.filters)) {
    if (v !== '' && v !== null && v !== undefined) p.set(k, v);
  }
  for (const [k, v] of Object.entries(extra || {})) {
    if (v !== null && v !== undefined) p.set(k, v);
  }
  return p.toString();
}

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r.json();
}

let pending = 0;
async function refresh() {
  if (noMap) return;                             // no view, so nothing to read
  const token = ++pending;
  const c = cfg();
  setFoot('chargement…');
  try {
    const [cells, pts, sum] = await Promise.all([
      get('/api/cells?' + params({ source: meshSource(), metric: state.metric })),
      get('/api/listings?' + params({ sort: state.sort })),
      get('/api/summary?' + params({})),
    ]);
    if (token !== pending) return;               // a newer pan already answered
    // A basemap switch mid-flight takes the sources with it.
    if (!map.getSource('cells') || !map.getSource('points')) return;
    state.breaks = cells.breaks; state.cellRes = cells.res; state.source = cells.source;
    map.getSource('cells').setData(cells);
    state.listings = pts.listings.map(withPpsqm);
    state.truncated = pts.truncated;
    state.pointBreaks = pointBreaks();
    map.getSource('points').setData(pointsGeo());
    state.summary = sum.dvf; state.communes = sum.communes;
    state.cars = sum.cars || null; state.models = sum.models || [];
    paintCells(); paintPoints(); renderPanel(); renderList(); setFoot();
  } catch (e) {
    if (token === pending) setFoot(e.message);
  }
}

/** `price_per_sqm` for the listings the server did not score — a rent has no
 *  DVF reference, but it still has a price and a surface. */
function withPpsqm(l) {
  if (!l.price_warning && l.price_per_sqm == null && l.price && l.surface > 0) {
    return { ...l, price_per_sqm: Math.round(l.price / l.surface * 100) / 100 };
  }
  return l;
}

function pointsGeo() {
  const min = state.minScore;
  return { type:'FeatureCollection', features: state.listings
    .filter(l => l.lat && l.lng && (!min || (l.score || 0) >= min))
    .map(l => ({ type:'Feature', id:l.id, geometry:{ type:'Point', coordinates:[l.lng, l.lat] },
                 properties: l })) };
}

function setFoot(msg) {
  const n = state.listings.length;
  const level = state.level === 'auto' ? 'auto' : 'fixe';
  document.getElementById('foot').textContent = msg
    || `z ${map.getZoom().toFixed(1)} · res H3 ${state.cellRes} (${level}) · `
       + `${f0(state.summary?.cells)} mailles · ${n}${state.truncated ? '+' : ''} annonces`
       + (labelsOk === false ? ' · étiquettes indisponibles' : ' · clic = détail');
}
