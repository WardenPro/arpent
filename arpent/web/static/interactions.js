// -------------------------------------------------------------- interaction

// All markup created from listing data uses inert data attributes. Keeping
// actions here avoids inline JavaScript and lets the page enforce a strict CSP.
document.addEventListener('click', event => {
  const el = event.target.closest('[data-action]');
  if (!el) return;
  const d = el.dataset;
  switch (d.action) {
    case 'reload': location.reload(); break;
    case 'hide-panel': hidePanel(); break;
    case 'clear-compare': clearCompare(); break;
    case 'close-dossier': closeDossier(); break;
    case 'show-map': showView('map'); break;
    case 'open-listing': openListing(d.id); break;
    case 'fly-commune': flyCommune(d.code); break;
    case 'filter-model': filterModel(Number(d.index)); break;
    case 'list-sort': setListSort(d.key); break;
    case 'ref-compare': refCompare(Number(d.index)); break;
    case 'drop-compare': dropCompare(Number(d.index)); break;
    case 'go-commune': goCommune(Number(d.index)); break;
    case 'load-risks': loadRisks(Number(d.lat), Number(d.lng), d.insee); break;
    case 'add-compare': addCompare(Number(d.res), d.id, d.source, d.label); break;
  }
});

const tip = document.getElementById('tip');

map.on('mousemove', 'cells-fill', e => {
  const p = e.features[0].properties;
  map.setFilter('cells-hover', ['==', ['get','cell'], p.cell]);
  map.getCanvas().style.cursor = 'pointer';
  tip.style.display = 'block';
  tip.style.left = (e.point.x + 14) + 'px';
  tip.style.top = (e.point.y + 14) + 'px';
  const count = state.source === 'yield'
    ? `${f0(p.n_rent)} locations · ${f0(p.n_sales)} ventes`
    : state.source === 'listings' ? `${f0(p.n)} annonces` : `${f0(p.n)} ventes`;
  tip.innerHTML = `<b>${esc(p.commune || p.code_commune || '')}</b> ${esc(p.code_commune || '')}<br>
    <span class="m">${meshMetric().fmt(p.value)}</span><br>${count}`;
});
map.on('mouseleave', 'cells-fill', () => {
  map.setFilter('cells-hover', ['==', ['get','cell'], '']);
  map.getCanvas().style.cursor = ''; tip.style.display = 'none';
});
map.on('click', 'cells-fill', e => {
  // maplibre dispatches one click to every matching layer, and stopping the
  // DOM event does not stop that dispatch. So the mesh has to stand down by
  // itself when a marker is on top, or it reopens over the listing just picked.
  const over = map.queryRenderedFeatures(e.point,
    { layers: ['points-halo','points-cluster'].filter(l => map.getLayer(l)) });
  if (over.length) return;
  openCell(state.cellRes, e.features[0].properties.cell);
});
// The halo, not the dot: it is the larger of the two circles, so it is what
// makes a marker easy to hit — the white ring counts as part of the target.
map.on('click', 'points-halo', e => openListing(e.features[0].properties.id));
map.on('mouseenter', 'points-halo', () => map.getCanvas().style.cursor = 'pointer');
// A cluster is not an ad: clicking it means "show me what is in there".
map.on('click', 'points-cluster', e => {
  const id = e.features[0].properties.cluster_id;
  map.getSource('points').getClusterExpansionZoom(id, (err, zoom) => {
    if (err) return;
    map.easeTo({ center: e.features[0].geometry.coordinates, zoom });
  });
});
map.on('mouseenter', 'points-cluster', () => map.getCanvas().style.cursor = 'pointer');

// Handle for the console (and the browser test): `window.map` is already the
// container div, which the id attribute puts there.
window.arpent = { map, state, refresh, KINDS };

map.on('load', () => { addLayers(); refresh(); });
map.on('moveend', refresh);
renderKinds();
showTab('couches');
