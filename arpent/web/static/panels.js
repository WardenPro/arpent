// ------------------------------------------------------------------ panels

function hidePanel() { document.getElementById('layers').style.display = 'none'; }
function showTab(tab) {
  state.tab = tab;
  document.querySelectorAll('#bar button[data-tab]')
    .forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  document.getElementById('layers').style.display = 'block';
  renderPanel();
}
document.querySelectorAll('#bar button[data-tab]').forEach(b =>
  b.onclick = () => showTab(b.dataset.tab));

function renderKinds() {
  document.getElementById('kinds').innerHTML = Object.entries(KINDS).map(([k, v]) =>
    `<button data-kind="${k}" class="${state.kind === k ? 'on' : ''}">${v.label}</button>`
  ).join('');
  document.querySelectorAll('#kinds button').forEach(b =>
    b.onclick = () => setKind(b.dataset.kind));
}

/** Switching kind switches the whole reading of the map: which mesh goes under
 *  the points, what the points mean, which filters apply. Metric and point
 *  fall back to the new kind's defaults, and the filters are dropped — a
 *  `mileage_max` left over on the sale market would silently hide everything. */
function setKind(kind) {
  if (kind === state.kind) return;
  state.kind = kind;
  const c = cfg();
  if (!c.mesh[state.metric]) state.metric = c.metric;
  if (!c.points[state.point]) state.point = c.point;
  state.filters = {}; state.sort = null;
  state.listSort = { key: c.points.score ? 'score' : 'price', desc: true };
  if (state.tab === 'zones') renderPanel();
  renderKinds(); refresh(); renderPanel(); closeDossier();
}

function showView(view) {
  state.view = view;
  document.querySelectorAll('#views button')
    .forEach(b => b.classList.toggle('on', b.dataset.view === view));
  document.getElementById('list').style.display = view === 'list' ? 'block' : 'none';
  if (view === 'list') { closeDossier(); renderList(); }
}
document.querySelectorAll('#views button').forEach(b =>
  b.onclick = () => showView(b.dataset.view));

// The basemap follows the chrome: a white basemap under dark panels reads as a
// rendering fault. Only between the two themed maps though — someone who chose
// satellite chose it on purpose and keeps it.
function applyTheme(mode, persist = true) {
  state.theme = mode;
  document.documentElement.dataset.theme = mode;
  if (persist) localStorage.setItem('arpent.theme', mode);   // following the OS must not pin the choice
  document.getElementById('theme').textContent = mode === 'dark' ? '☀' : '☾';
  MISSING = cssVar('--missing') || MISSING;
  const paired = mode === 'dark' ? 'nuit' : 'clair';
  if (state.base === (mode === 'dark' ? 'clair' : 'nuit')) {
    state.base = paired;
    map.once('idle', () => { addLayers(); refresh(); });
    map.setStyle(BASEMAPS[paired]);
  } else if (map.getLayer('cells-fill')) {
    addPills();                            // the pill fill is a theme colour
    paintCells();
  }
  renderPanel(); renderCompare();
}
document.getElementById('theme').onclick = () =>
  applyTheme(state.theme === 'dark' ? 'light' : 'dark');
document.getElementById('theme').textContent = initialTheme === 'dark' ? '☀' : '☾';
// Follow the OS only while the user has not picked a side themselves.
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', e => {
  if (!localStorage.getItem('arpent.theme')) applyTheme(e.matches ? 'dark' : 'light', false);
});

function renderPanel() {
  const zonesTitle = state.kind === 'car' ? 'Modèles' : 'Zones';
  document.querySelector('#bar button[data-tab=zones]').textContent = zonesTitle;
  const title = { couches:'Couches', cockpit:'Cockpit', filtres:'Filtres',
                  zones:zonesTitle }[state.tab];
  document.getElementById('ptitle').textContent = title;
  document.getElementById('pbody').innerHTML =
      state.tab === 'couches' ? layersHTML()
    : state.tab === 'cockpit' ? cockpitHTML()
    : state.tab === 'filtres' ? filtersHTML()
    : zonesHTML();
  if (state.tab === 'couches') wireLayers();
  if (state.tab === 'filtres') wireFilters();
}

function optionList(obj, sel) {
  return Object.entries(obj).map(([k, v]) =>
    `<option value="${k}"${k === sel ? ' selected' : ''}>${v.label}</option>`).join('');
}

function legendHTML(breaks, fmt, missingLabel) {
  if (!breaks.length) return '<div class="empty">pas assez de données pour classer</div>';
  const rows = [`<div><i class="sw" style="background:${PALETTE[0]}"></i>&lt; ${fmt(breaks[0])}</div>`];
  breaks.forEach((b, i) => {
    const next = breaks[i + 1];
    rows.push(next === undefined
      ? `<div><i class="sw" style="background:${PALETTE[Math.min(i+1,5)]}"></i>≥ ${fmt(b)}</div>`
      : `<div><i class="sw" style="background:${PALETTE[Math.min(i+1,5)]}"></i>${fmt(b)} – ${fmt(next)}</div>`);
  });
  rows.push(`<div><i class="sw" style="background:${MISSING}"></i>${missingLabel || 'donnée absente'}</div>`);
  return `<div class="legend">${rows.join('')}</div>`;
}

function catLegend(cats) {
  return '<div class="legend">' + Object.entries(cats).map(([k, c]) =>
    `<div><i class="sw" style="background:${c}"></i>${esc(k)}</div>`).join('') + '</div>';
}

function layersHTML() {
  const c = cfg(), pcfg = pointMetric(), mcfg = meshMetric();
  return `
  <div class="sec">
    <div class="segs" id="bases">
      ${['clair','satellite','nuit'].map(b =>
        `<button data-base="${b}" class="${state.base===b?'on':''}">${b[0].toUpperCase()+b.slice(1)}</button>`).join('')}
    </div>
    <label class="tog"><input type="checkbox" id="tcells" ${state.cells?'checked':''}> Mailles H3</label>
    <label class="tog"><input type="checkbox" id="tmlab" ${state.meshLabels?'checked':''}> Étiquettes des mailles</label>
    <label class="tog"><input type="checkbox" id="tpoints" ${state.points?'checked':''}> Annonces</label>
    <label class="tog"><input type="checkbox" id="tplab" ${state.priceLabels?'checked':''}> Étiquettes de prix</label>
    ${labelsOk === false ? `<div class="empty">Étiquettes indisponibles : le fond de
      carte ne sert pas ses glyphes. Les mailles et les annonces, elles, sont
      dessinées.</div>` : ''}
  </div>
  <div class="sec">
    <div class="lbl">Niveau d'agrégation</div>
    <select id="mlevel">
      ${LEVELS.map(([v, label]) =>
        `<option value="${v}"${state.level===v?' selected':''}>${label}</option>`).join('')}
    </select>
  </div>
  <div class="sec">
    <div class="lbl">${c.meshLabel}</div>
    <div class="sub">Colorer par</div>
    <select id="mmetric">${optionList(c.mesh, state.metric)}</select>
    ${legendHTML(state.breaks, mcfg.fmt)}
  </div>
  <div class="sec">
    <div class="lbl">Annonces (${state.kind === 'car' ? 'voitures' : 'biens'})</div>
    <div class="sub">Colorer par</div>
    <select id="pmetric">${optionList(c.points, state.point)}</select>
    ${pcfg.cats ? catLegend(pcfg.cats)
        : legendHTML(state.pointBreaks, pcfg.fmt,
                     pcfg.positive ? 'au prix du marché ou au-dessus' : null)}
  </div>
  <div class="sec">
    <div class="lbl">Superpositions</div>
    <div class="empty">Géorisques au clic sur une annonce (dossier).<br>
      Bâtiments 3D / PLU / permis : pas de donnée locale.</div>
  </div>`;
}

function wireLayers() {
  document.querySelectorAll('#bases button').forEach(b => b.onclick = () => {
    state.base = b.dataset.base;
    // 'idle', not 'styledata': styledata fires while the outgoing style is
    // still in place, so the layers were re-added to a style about to be
    // thrown away and the map came back blank. idle fires once the new style
    // is actually mounted.
    map.once('idle', () => { addLayers(); refresh(); });
    map.setStyle(BASEMAPS[state.base]);
    renderPanel();
  });
  const on = (id, ev, fn) => { const e = document.getElementById(id); if (e) e[ev] = fn; };
  on('tcells', 'onchange', e => { state.cells = e.target.checked; paintCells(); });
  on('tmlab', 'onchange', e => { state.meshLabels = e.target.checked; paintCells(); });
  on('tpoints', 'onchange', e => { state.points = e.target.checked; paintPoints(); });
  on('tplab', 'onchange', e => { state.priceLabels = e.target.checked; paintPoints(); });
  on('mlevel', 'onchange', e => { state.level = e.target.value; refresh(); });
  on('mmetric', 'onchange', e => { state.metric = e.target.value; refresh(); });
  on('pmetric', 'onchange', e => {
    state.point = e.target.value;
    state.pointBreaks = pointBreaks();
    paintPoints(); renderPanel();
  });
}

// ----------------------------------------------------------------- filtres

function filtersHTML() {
  const rows = cfg().filters.map(f => {
    const v = state.filters[f.k] ?? '';
    if (f.type === 'select') {
      return `<div class="sub">${f.label}</div>
        <select data-f="${f.k}">${f.options.map(([ov, ol]) =>
          `<option value="${esc(ov)}"${String(v)===ov?' selected':''}>${esc(ol)}</option>`).join('')}</select>`;
    }
    const list = f.facet ? ` list="fx-${f.k}"` : '';
    return `<div class="sub">${f.label}</div>
      <input type="${f.type}" data-f="${f.k}" value="${esc(v)}"${list}>
      ${f.facet ? facetList(f) : ''}`;
  }).join('');
  const active = Object.values(state.filters).filter(v => v !== '' && v != null).length;
  return `<div class="sec">
      ${rows}
      <div class="sub">Score de sous-cotation minimum</div>
      <input type="number" id="fscore" min="0" step="0.25" value="${state.minScore}">
    </div>
    <div class="sec">
      <button class="link" id="fapply">Appliquer</button> ·
      <button class="link" id="fclear">Effacer (${active})</button>
      <div class="empty" style="margin-top:6px">Les filtres s'appliquent aux annonces
        <b>et</b> à la maille quand celle-ci est construite sur les annonces
        (location, voitures).</div>
    </div>`;
}

/** The brand/model box offers what the view actually holds — a facet list from
 *  the summary, not a hardcoded catalogue that can promise a car we never saw. */
function facetList(f) {
  const seen = new Set();
  const vals = state.models
    .map(m => f.facet === 'brand' ? m.brand : m.model)
    .filter(v => v && !seen.has(v) && seen.add(v));
  return `<datalist id="fx-${f.k}">${
    vals.map(v => `<option value="${esc(v)}">`).join('')}</datalist>`;
}

function wireFilters() {
  const apply = () => {
    document.querySelectorAll('#pbody [data-f]').forEach(el => {
      const v = el.value.trim();
      if (v) state.filters[el.dataset.f] = v; else delete state.filters[el.dataset.f];
    });
    const s = document.getElementById('fscore');
    state.minScore = parseFloat(s && s.value) || 0;
    refresh();
  };
  document.querySelectorAll('#pbody [data-f]').forEach(el => {
    // A select applies immediately; a text box waits for Enter or Appliquer, so
    // typing "Peu" of "Peugeot" does not fire three queries.
    if (el.tagName === 'SELECT') el.onchange = apply;
    else el.onkeydown = e => { if (e.key === 'Enter') apply(); };
  });
  document.getElementById('fapply').onclick = apply;
  document.getElementById('fclear').onclick = () => {
    state.filters = {}; state.minScore = 0; refresh(); renderPanel();
  };
  const s = document.getElementById('fscore');
  if (s) s.onchange = apply;
}

// ----------------------------------------------------------------- cockpit

function cockpitHTML() {
  return state.kind === 'car' ? carCockpitHTML() : immoCockpitHTML();
}

function graded() {
  return state.listings.filter(l => typeof l.score === 'number');
}

function best(n = 12) {
  return graded().filter(l => l.score > 0).sort((a, b) => b.score - a.score).slice(0, n);
}

function immoCockpitHTML() {
  const s = state.summary;
  if (!s) return '<div class="sec empty">—</div>';
  // Three groups, not two. A listing with no score is not "at market price" —
  // it is one the model refused to grade for want of comparable DVF sales
  // (terrain, chalet, anything atypical). Counting it with the rest made the
  // panel look like it was hiding markers that are plainly on the map.
  const g = graded(), under = g.filter(l => l.score > 0);
  const ungraded = state.listings.length - g.length;
  const rows = [
    ['Mailles', f0(s.cells)], ['Ventes DVF', f0(s.sales)],
    ['Médiane €/m²', ppm(s.median_ppsqm)],
    ['Amplitude', `${f0(s.min_ppsqm)} – ${f0(s.max_ppsqm)} €/m²`],
    ['Maisons / apparts', `${f0(s.n_maison)} / ${f0(s.n_appart)}`],
    ['Annonces en vue', f0(state.listings.length)],
    ['Sous-cotées (score>0)', f0(under.length)],
    ['Au prix ou au-dessus', f0(g.length - under.length)],
    ['Non notables', f0(ungraded)],
  ];
  const top = best();
  return `<div class="sec">
      <div class="lbl">Vue courante</div>
      ${rows.map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}
    </div>
    <div class="sec"><div class="lbl">Meilleures sous-cotations</div>
      ${top.length ? top.map(l => `
        <div class="card" data-action="open-listing" data-id="${esc(l.id)}">
          <div class="t">${esc(l.title || '—')}</div>
          <div class="s">${eur(l.price)} · ${ppm(l.price_per_sqm)} · ${l.surface ? m2(l.surface) : '—'}
            · <b>${l.decote_pct?.toFixed(0)} %</b> · ${esc(l.confidence)}</div>
        </div>`).join('') : `<div class="empty">Aucune annonce sous-cotée ici. Les
          ${f0(state.listings.length)} points visibles sont
          ${f0(g.length - under.length)} au prix du marché ou au-dessus et
          ${f0(ungraded)} non notables faute de ventes DVF comparables — cliquez-les,
          la fiche s'ouvre quand même.</div>`}
    </div>`;
}

function carCockpitHTML() {
  const c = state.cars;
  if (!c || !c.cars) return '<div class="sec empty">Aucune voiture indexée dans cette vue.</div>';
  const g = graded(), under = g.filter(l => l.score > 0);
  const rows = [
    ['Annonces en vue', f0(c.cars)],
    ['Marques distinctes', f0(c.brands)],
    ['Prix médian', eur(c.median_price)],
    ['Quartiles', `${f0(c.p25_price)} – ${f0(c.p75_price)} €`],
    ['Kilométrage médian', km(c.median_mileage)],
    ['Année médiane', yr(c.median_year)],
    ['Sous-cotées (score>0)', f0(under.length)],
    ['Non notables', f0(state.listings.length - g.length)],
  ];
  const top = best();
  return `<div class="sec">
      <div class="lbl">Parc de la vue</div>
      ${rows.map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}
    </div>
    <div class="sec"><div class="lbl">Meilleures sous-cotations</div>
      ${top.length ? top.map(l => `
        <div class="card" data-action="open-listing" data-id="${esc(l.id)}">
          <div class="t">${esc(l.title || '—')}</div>
          <div class="s">${eur(l.price)} · ${yr(l.year)} · ${km(l.mileage_km)}
            · <b>${l.decote_pct?.toFixed(0)} %</b> · ${esc(l.confidence)}</div>
        </div>`).join('') : `<div class="empty">Aucune voiture sous-cotée ici. Une
          annonce n'est notée que si son modèle compte assez d'annonces comparables
          en base — sinon la médiane ne veut rien dire.</div>`}
    </div>`;
}

// ------------------------------------------------------------ zones / modèles

function zonesHTML() {
  return state.kind === 'car' ? modelsHTML() : communesHTML();
}

function communesHTML() {
  if (!state.communes.length) return '<div class="sec empty">—</div>';
  const rows = state.communes.map(c => `
    <tr data-action="fly-commune" data-code="${esc(c.code_commune)}" style="cursor:pointer">
      <td>${esc(c.commune || c.code_commune)}</td><td>${f0(c.sales)}</td><td>${f0(c.median_ppsqm)}</td></tr>`);
  return `<div class="sec"><div class="lbl">Communes de la vue</div>
    <table><thead><tr><th>Commune</th><th>Ventes</th><th>€/m²</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table></div>`;
}

function modelsHTML() {
  if (!state.models.length) return '<div class="sec empty">—</div>';
  const rows = state.models.map((m, i) => `
    <tr data-action="filter-model" data-index="${i}" style="cursor:pointer">
      <td>${esc(m.brand || '')} ${esc(m.model || '')}</td><td>${f0(m.n)}</td>
      <td>${f0(m.median_price)}</td><td>${f0(m.median_mileage)}</td></tr>`);
  return `<div class="sec"><div class="lbl">Modèles de la vue</div>
    <table><thead><tr><th>Modèle</th><th>Ann.</th><th>Prix méd.</th><th>Km méd.</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table>
    <div class="empty" style="margin-top:7px">Cliquez une ligne pour filtrer la carte
      sur ce modèle.</div></div>`;
}

function filterModel(i) {
  const m = state.models[i];
  if (!m) return;
  state.filters = { ...state.filters, brand: m.brand || '', model: m.model || '' };
  refresh();
}

// -------------------------------------------------------------------- liste

function renderList() {
  if (state.view !== 'list') return;
  if (noMap) {
    document.getElementById('lbody').innerHTML =
      '<div class="sec empty">Pas de carte, pas d’annonces à lister.</div>';
    return;
  }
  const cols = cfg().cols;
  const rows = sortedListings();
  document.getElementById('ltitle').textContent =
    `Liste · ${rows.length}${state.truncated ? '+' : ''} annonces`;
  const head = cols.map(col => {
    const on = state.listSort.key === col.key;
    return `<th data-action="list-sort" data-key="${esc(col.key)}">${esc(col.label)}${
      on ? ` <span class="dir">${state.listSort.desc ? '▾' : '▴'}</span>` : ''}</th>`;
  }).join('');
  const body = rows.map(l => `<tr data-action="open-listing" data-id="${esc(l.id)}">${
    cols.map(col => {
      const v = l[col.key];
      if (col.key === 'title' && l.price_warning) {
        return `<td class="t"><b>${esc(l.price_warning)}</b> · ${esc(v)}</td>`;
      }
      const cell = col.text ? esc(v ?? '—')
        : (v === null || v === undefined ? '—' : col.fmt(v));
      return `<td class="${col.text && col.key === 'title' ? 't' : ''}">${cell}</td>`;
    }).join('')}</tr>`).join('');
  document.getElementById('lbody').innerHTML = rows.length
    ? `<div class="wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
       ${state.truncated ? `<div class="sec empty">Vue tronquée à
         ${rows.length} annonces : le tri est appliqué côté serveur pour que ce
         soient les bonnes.</div>` : ''}`
    : '<div class="sec empty">Aucune annonce dans cette vue avec ces filtres.</div>';
}

/** The page, sorted. Always sorted here so the header arrow never lies, and
 *  additionally sorted in SQL when the column has a server sort — that is what
 *  decides *which* rows a truncated view contains. */
function sortedListings() {
  const { key, desc } = state.listSort;
  const rows = [...state.listings];
  rows.sort((a, b) => {
    const x = a[key], y = b[key];
    if (x === y) return 0;
    if (x === null || x === undefined) return 1;      // blanks last, both ways
    if (y === null || y === undefined) return -1;
    const cmp = typeof x === 'string' ? String(x).localeCompare(String(y), 'fr') : x - y;
    return desc ? -cmp : cmp;
  });
  return rows;
}

function setListSort(key) {
  const col = cfg().cols.find(c => c.key === key);
  const same = state.listSort.key === key;
  state.listSort = { key, desc: same ? !state.listSort.desc : defaultDesc(key) };
  // Score and décote are computed in Python, so SQL cannot order by them; the
  // page is sorted in the browser and `sort` stays as it was.
  const wanted = col && col.sort
    ? (state.listSort.desc ? col.sort.replace('_asc', '_desc') : col.sort)
    : null;
  const sort = wanted && ['price_asc','price_desc','ppsqm_asc','ppsqm_desc',
                          'surface_desc','mileage_asc','year_desc'].includes(wanted)
    ? wanted : null;
  if (sort !== state.sort) { state.sort = sort; refresh(); }
  else renderList();
}

const defaultDesc = key => !['price','price_per_sqm','mileage_km','title','city','fuel'].includes(key);

// ------------------------------------------------------------------ compare

const ZCOLORS = () => [cssVar('--z0'), cssVar('--z1'), cssVar('--z2')];

/** Pin the zone currently open in the dossier. Three slots, like the reference
 *  tool: past three, a row of bars stops being readable. */
function addCompare(res, cellId, source, label) {
  if (state.compare.some(z => z.cell === cellId)) return;
  if (state.compare.length >= 3) state.compare.shift();
  const qs = new URLSearchParams({ source });
  if (source === 'listings') {
    qs.set('kind', state.kind);
    for (const [k, v] of Object.entries(state.filters)) if (v) qs.set(k, v);
  }
  get(`/api/cell/${res}/${encodeURIComponent(cellId)}?${qs}`).then(d => {
    state.compare.push({ res, cell: cellId, source, label, d });
    renderCompare();
  }).catch(e => setFoot(e.message));
}

function dropCompare(i) { state.compare.splice(i, 1); renderCompare(); }
function clearCompare() { state.compare = []; renderCompare(); }
function refCompare(i) {
  // The reference is the first slot: moving a zone there re-bases every delta.
  const [z] = state.compare.splice(i, 1);
  state.compare.unshift(z);
  renderCompare();
}

function renderCompare() {
  const box = document.getElementById('compare');
  if (!state.compare.length) { box.style.display = 'none'; return; }
  box.style.display = 'block';
  const colors = ZCOLORS();
  const chips = state.compare.map((z, i) => `
    <span class="chip"><i class="dot" style="background:${colors[i]}"></i>
      ${esc(z.label)}${i === 0 ? ' (réf.)' : ''}
      ${i === 0 ? '' : `<button title="Prendre comme référence" data-action="ref-compare" data-index="${i}">⇧</button>`}
      <button title="Retirer" data-action="drop-compare" data-index="${i}">✕</button></span>`).join('');
  document.getElementById('cbody').innerHTML = `
    <div class="sec"><div class="chips">${chips}</div></div>
    ${compareMetrics().map(m => metricBlockHTML(m, colors)).join('')}`;
}

/** Which rows the compare panel shows. Only measurements we actually hold: the
 *  reference tool's Loyers / Rendement / Tension / Vacance rows need datasets
 *  this project does not index, and an empty row promising them would be worse
 *  than their absence. */
function compareMetrics() {
  const dvf = state.compare.every(z => z.source === 'dvf');
  if (dvf) return [
    { label:'Prix ventes €/m² · P25 · médiane · P75', fmt: ppm,
      lo: z => z.d.cell.p25_ppsqm, mid: z => z.d.cell.median_ppsqm,
      hi: z => z.d.cell.p75_ppsqm },
    { label:'Évolution du prix · médiane annuelle', fmt: pct, series: true,
      mid: z => evolution(z), pick: r => r.median_ppsqm },
    { label:'Ventes DVF retenues', fmt: f0, mid: z => z.d.cell.n },
    { label:'Maisons / appartements', text: z =>
        `${f0(z.d.cell.n_maison)} / ${f0(z.d.cell.n_appart)}` },
    { label:'Surface médiane', fmt: m2, mid: z => z.d.cell.median_surface },
    { label:'Loyer médian €/m² (annonces)', fmt: ppm,
      mid: z => z.d.rent && z.d.rent.rent_ppsqm },
    { label:'Rendement brut · loyer ×12 / prix', fmt: n => n.toFixed(1) + ' %',
      mid: z => z.d.rent && z.d.rent.yield_pct },
    { label:'Annonces en ligne', fmt: f0, mid: z => z.d.listings.length },
  ];
  return [
    { label:'Prix demandés · P25 · médiane · P75', fmt: eur,
      lo: z => z.d.cell.p25_price, mid: z => z.d.cell.median_price,
      hi: z => z.d.cell.p75_price },
    { label:'Annonces', fmt: f0, mid: z => z.d.cell.n },
    ...(state.compare.every(z => z.d.kind === 'car') ? [
      { label:'Kilométrage médian', fmt: km, mid: z => z.d.cell.median_mileage },
      { label:'Année médiane', fmt: yr, nodelta: true,
        mid: z => z.d.cell.median_year },
    ] : [
      { label:'Loyer mensuel médian au m²', fmt: ppm, mid: z => z.d.cell.median_ppsqm },
    ]),
    { label:'Surface médiane', fmt: m2, mid: z => z.d.cell.median_surface },
  ];
}

/** Percent change between the first and last year of a cell's series. Two
 *  points is the honest reading of "évolution" here: DVF is a five-year window,
 *  so a trend fitted through it would suggest a precision it does not have. */
function evolution(z) {
  const s = (z.d.series || []).filter(r => r.median_ppsqm);
  if (s.length < 2) return null;
  const a = s[0].median_ppsqm, b = s[s.length - 1].median_ppsqm;
  return (b - a) / a * 100;
}

function metricBlockHTML(m, colors) {
  const vals = state.compare.map(z => m.mid ? m.mid(z) : null);
  const nums = vals.filter(v => typeof v === 'number' && isFinite(v));
  if (!m.text && !nums.length) return '';
  const lo = Math.min(...state.compare.map((z, i) =>
    m.lo ? (m.lo(z) ?? vals[i]) : vals[i]).filter(Number.isFinite), ...nums);
  const hi = Math.max(...state.compare.map((z, i) =>
    m.hi ? (m.hi(z) ?? vals[i]) : vals[i]).filter(Number.isFinite), ...nums);
  const span = hi - lo || 1;
  const at = v => Math.max(0, Math.min(100, (v - lo) / span * 100));
  const rows = state.compare.map((z, i) => {
    const v = vals[i], color = colors[i];
    let track = '';
    if (m.series) {
      track = sparkline(z, color, m.pick);
    } else if (m.text) {
      track = '';
    } else if (typeof v === 'number') {
      const a = m.lo ? m.lo(z) : null, b = m.hi ? m.hi(z) : null;
      const band = (a != null && b != null)
        ? `<i class="band" style="left:${at(a)}%;width:${Math.max(1, at(b) - at(a))}%;background:${color}"></i>` : '';
      track = `<div class="track">${band}
        <i class="dot" style="left:${at(v)}%;background:${color}"></i></div>`;
    }
    const ref = vals[0];
    const delta = (i > 0 && typeof v === 'number' && typeof ref === 'number'
                   && ref && !m.series && !m.nodelta)
      ? ` <span class="delta">${pct((v - ref) / Math.abs(ref) * 100)}</span>` : '';
    const shown = m.text ? m.text(z) : (v == null ? '—' : m.fmt(v));
    return `<div class="zrow"><span class="name">${esc(z.label)}</span>
      <span>${track}</span><span class="val">${shown}${delta}</span></div>`;
  }).join('');
  return `<div class="sec"><div class="lbl">${esc(m.label)}</div>${rows}</div>`;
}

/** The yearly series of one zone, as an inline SVG polyline. Each zone is drawn
 *  on the *shared* vertical scale of the compared zones, or two flat lines at
 *  different price levels would look identical. */
function sparkline(z, color, pick) {
  const all = state.compare.flatMap(x => (x.d.series || []).map(pick).filter(Number.isFinite));
  const s = (z.d.series || []).map(pick);
  if (s.length < 2 || !all.length) return '<div class="empty">série absente</div>';
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1;
  const w = 100, h = 18;
  const pts = s.map((v, i) => {
    const x = (i / (s.length - 1)) * w;
    const y = h - ((v - lo) / span) * (h - 2) - 1;
    return `${x.toFixed(1)},${Number.isFinite(y) ? y.toFixed(1) : h}`;
  }).join(' ');
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"
    style="width:100%;height:${h}px;display:block"><polyline points="${pts}"
    fill="none" stroke="${color}" stroke-width="1.4" vector-effect="non-scaling-stroke"/></svg>`;
}

// ---------------------------------------------------------------- recherche

const findBox = document.getElementById('q');
const hitsBox = document.getElementById('hits');
let findSeq = 0, findTimer = 0, hits = [], hitSel = -1;

function drawHits() {
  if (!hits.length) { hitsBox.style.display = 'none'; return; }
  hitsBox.innerHTML = hits.map((c, i) => `
    <div role="option" class="${i === hitSel ? 'sel' : ''}" data-action="go-commune" data-index="${i}">
      <span>${esc(c.commune || c.code_commune)}</span>
      <span class="n">${f0(c.sales)} ventes</span>
    </div>`).join('');
  hitsBox.style.display = 'block';
}

async function runFind() {
  const q = findBox.value.trim();
  if (q.length < 2) { hits = []; hitSel = -1; drawHits(); return; }
  // Keystrokes outrun the query: without a sequence guard a slow answer to
  // "ann" can land after the fast one to "annecy" and replace it.
  const seq = ++findSeq;
  try {
    const r = await fetch(`/api/communes?q=${encodeURIComponent(q)}`);
    const rows = await r.json();
    if (seq !== findSeq) return;
    hits = Array.isArray(rows) ? rows : [];
    hitSel = hits.length ? 0 : -1;
    drawHits();
  } catch { setFoot('recherche de commune indisponible'); }
}

function goCommune(i) {
  const c = hits[i];
  if (!c) return;
  // A commune held in a single H3 cell has a zero-width box, and fitBounds on
  // one of those slams the view to max zoom.
  if (c.east - c.west < 0.01 || c.north - c.south < 0.01) {
    map.flyTo({ center: [c.lng, c.lat], zoom: 13 });
  } else {
    map.fitBounds([[c.west, c.south], [c.east, c.north]], { padding: 60, maxZoom: 13.5 });
  }
  findBox.value = c.commune || '';
  hits = []; hitSel = -1; drawHits();
  findBox.blur();
  setFoot(`${c.commune} — ${f0(c.sales)} ventes DVF`);
}

findBox.addEventListener('input', () => {
  clearTimeout(findTimer);
  findTimer = setTimeout(runFind, 180);
});
findBox.addEventListener('keydown', e => {
  if (e.key === 'Escape') { hits = []; drawHits(); findBox.blur(); return; }
  if (e.key === 'Enter') { e.preventDefault(); goCommune(hitSel < 0 ? 0 : hitSel); return; }
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  e.preventDefault();                      // or the caret jumps to either end
  if (!hits.length) return;
  hitSel = (hitSel + (e.key === 'ArrowDown' ? 1 : hits.length - 1)) % hits.length;
  drawHits();
});
// Clicking the map is a way of saying "not that list".
map.on('mousedown', () => { if (hits.length) { hits = []; drawHits(); } });

async function flyCommune(code) {
  const c = state.communes.find(x => x.code_commune === code);
  if (!c) return;
  const feat = (map.getSource('cells')._data.features || [])
    .filter(f => f.properties.code_commune === code);
  if (!feat.length) return;
  const lats = feat.map(f => f.properties.lat), lngs = feat.map(f => f.properties.lng);
  map.fitBounds([[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]],
    { padding: 80, maxZoom: 14 });
}
