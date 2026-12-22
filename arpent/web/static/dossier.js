// ----------------------------------------------------------------- dossier

const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
  ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c]));

// A scraped url is attacker-controlled. javascript: in an href executes on
// click, so only the two schemes that can be a real ad link are rendered.
const safeUrl = u => /^https?:\/\//i.test(String(u || '')) ? String(u) : null;

function closeDossier() { document.getElementById('dossier').style.display = 'none'; }
function dossier(title, html) {
  document.getElementById('dtitle').textContent = title;
  document.getElementById('dbody').innerHTML = html;
  document.getElementById('dossier').style.display = 'block';
}

async function openListing(id) {
  dossier('Annonce', '<div class="sec empty">chargement…</div>');
  try {
    const d = await get('/api/listing/' + encodeURIComponent(id));
    dossier(d.listing.kind === 'car' ? 'Voiture' : 'Annonce',
            d.listing.kind === 'car' ? carHTML(d) : listingHTML(d));
  } catch (e) { dossier('Annonce', `<div class="sec empty">${esc(e.message)}</div>`); }
}

/** The head of a dossier: title, price, tags, provenance, body, link. Shared by
 *  both kinds so a car and a flat read the same way down to the spacing. */
function headHTML(l, tags, sub) {
  const days = l.first_seen_at ? Math.floor((Date.now()/1000 - l.first_seen_at) / 86400) : null;
  return `<div class="sec">
    <div class="big">${esc(l.title || '—')}</div>
    <div style="margin-top:3px"><span class="big euro">${eur(l.price)}</span>
      ${sub ? `<span style="color:var(--muted)"> ${sub}</span>` : ''}</div>
    <div class="tags">${tags.filter(Boolean).map(t => `<span class="tag">${esc(t)}</span>`).join('')}</div>
    <div style="color:var(--muted);font-size:11.5px">
      ${esc(l.city || '')} ${l.zipcode ? '(' + esc(l.zipcode) + ')' : ''} · ${esc(l.site)}
      ${days !== null ? ' · en ligne depuis ' + days + ' j' : ''}
      ${l.last_seen_at ? ' · vue le ' + new Date(l.last_seen_at * 1000).toLocaleString('fr-FR',
        { day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit' }) : ''}</div>
    ${l.description ? `<div class="desc">${esc(l.description)}</div>` : ''}
    ${safeUrl(l.url) ? `<div style="margin-top:6px"><a href="${esc(safeUrl(l.url))}"
      target="_blank" rel="noopener">Voir l'annonce ↗</a></div>` : ''}
  </div>`;
}

function scoreHTML(rows, penalties) {
  return `<div class="sec"><div class="lbl">Sous-cotation</div>
    ${rows.map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}
    ${penalties.map(p => `<div class="pen">${esc(p.flag)} ×${p.factor} — ${esc(p.reason)}</div>`).join('')}
  </div>`;
}

function listingHTML(d) {
  const l = d.listing, s = d.scoring;
  const tags = [l.property_type, l.surface ? m2(l.surface) : null,
    l.rooms ? l.rooms + ' pièces' : null, l.seller_kind,
    l.dpe ? 'DPE ' + l.dpe : null, l.ges ? 'GES ' + l.ges : null];

  const POP = { land: 'de terrains', parking: 'de dépendances (garages, parkings)' };
  let score = `<div class="sec empty">${l.kind === 'for_rent'
    ? 'Une location n\'est pas notée : DVF enregistre des ventes, pas des loyers.'
    : `Pas assez de ventes DVF ${POP[l.property_type] || 'comparables'} autour de ce bien pour le noter.`}</div>`;
  if (l.price_warning) {
    score = `<div class="sec empty">${esc(l.price_warning)} · prix non comparable à une vente classique.</div>`;
  } else if (s) {
    // A dwelling is compared per m² habitable, a plot per m² of terrain, a
    // garage as a whole. The cohort says which; printing "€/m²" on a garage
    // would be a made-up number.
    const u = s.market.unit || '€/m²';
    const val = n => f0(n) + ' ' + u;
    score = scoreHTML([
      ['Décote vs marché local', `${s.decote_pct.toFixed(1)} %`],
      ['Score (rang)', s.score.toFixed(3)],
      ['Écart robuste (z)', s.robust_z ?? '—'],
      ['Confiance', `${s.confidence} (${s.confidence_raw})`],
      ['Comparabilité', s.comparability],
      ['Médiane cohorte', val(s.market.median_ppsqm)],
      ['Quartiles cohorte', `${f0(s.market.p25_ppsqm)} – ${f0(s.market.p75_ppsqm)} ${u}`],
      ['Ventes retenues', `${s.market.n_sales} dans ${f0(s.market.radius_m)} m`],
      ...(s.market.scope ? [['Cohorte', s.market.scope]] : []),
    ], s.penalties);
  }

  const cells = (d.cells || []).map(c => `<tr><td>res ${c.res}</td><td>${esc(c.commune||'')}</td>
    <td>${f0(c.median_ppsqm)}</td><td>${f0(c.n)}</td></tr>`).join('');
  const sales = (d.sales || []).map(v => `<tr><td>${esc((v.date||'').slice(0,10))}</td>
    <td>${eur(v.price)}</td><td>${f0(v.ppsqm)} €</td><td>${f0(v.dist_m)} m</td></tr>`).join('');

  const WHERE = { nearby: r => `À moins de ${f0(r.radius_m)} m`, commune: r => esc(r.name),
                  department: r => `Département ${esc(r.name)}` };
  const rents = (d.rents?.summaries || []).map(r => `<tr><td>${WHERE[r.scope](r)}</td>
    <td>${r.median == null ? '—' : eur(r.median)}</td><td>${f0(r.n)}</td></tr>`).join('');

  return `
  ${headHTML(l, tags, s
      ? (s.market.basis === 'unit' ? '' : f0(s.price_per_sqm) + ' ' + (s.market.unit || '€/m²'))
      : (l.price_per_sqm ? ppm(l.price_per_sqm) : ''))}
  ${score}
  ${rents ? `<div class="sec"><div class="lbl">Loyers mensuels de biens comparables</div>
    <table><thead><tr><th>Secteur</th><th>Loyer médian</th><th>Annonces</th></tr></thead>
    <tbody>${rents}</tbody></table></div>` : ''}
  ${cells ? `<div class="sec"><div class="lbl">Prix médian des logements par échelle (H3)</div>
    <table><thead><tr><th>Échelle</th><th>Commune</th><th>€/m²</th><th>Ventes</th></tr></thead>
    <tbody>${cells}</tbody></table></div>` : ''}
  ${sales ? `<div class="sec"><div class="lbl">Ventes DVF autour (${d.sales.length})</div>
    <div class="scroll"><table><thead><tr><th>Date</th><th>Prix</th><th>€/m²</th><th>Dist.</th></tr></thead>
    <tbody>${sales}</tbody></table></div></div>` : ''}
  <div class="sec"><div class="lbl">Risques · Géorisques</div>
    <button class="link" data-action="load-risks" data-lat="${Number(l.lat)}" data-lng="${Number(l.lng)}" data-insee="${esc(l.insee_code)}">Charger les risques ↓</button>
    <div id="risks"></div></div>`;
}

function carHTML(d) {
  const l = d.listing, s = d.scoring;
  const tags = [l.brand, l.model, yr(l.year), l.mileage_km ? km(l.mileage_km) : null,
                l.fuel, l.gearbox, l.vehicle_type, l.seller_kind];

  let score = `<div class="sec empty">Pas assez d'annonces comparables en base pour
    noter cette voiture : la cohorte du modèle compte moins de ${5} annonces.</div>`;
  if (s) {
    const m = s.market;
    // Two possible references, and they are not the same measurement: a price
    // fitted for this exact car, or the median of the 20 nearest ads.
    const fitted = m.model === 'hedonic';
    score = scoreHTML([
      ['Référence', fitted
        ? `modèle de prix (n=${m.n}, σ ${m.sigma_pct} %, r² ${m.r2})`
        : `médiane des ${m.n_sales} plus proches`],
      [fitted ? 'Décote vs prix attendu' : 'Décote vs cohorte',
       `${s.decote_pct.toFixed(1)} %`],
      ...(fitted ? [
        ['Prix attendu', eur(m.expected_price)],
        ['Fourchette (95 %)', `${f0(m.expected_low)} – ${f0(m.expected_high)} €`],
        ['Décote annuelle estimée', `${m.depreciation_per_year_pct} %/an`],
        ['Décote au kilométrage', `${m.depreciation_per_100k_km_pct} % / 100 000 km`],
      ] : [
        ['Médiane cohorte', eur(m.median_price)],
        ['Quartiles cohorte', `${f0(m.p25_price)} – ${f0(m.p75_price)} €`],
      ]),
      ['Score (rang)', s.score.toFixed(3)],
      ['Écart robuste (z)', s.robust_z ?? '—'],
      ['Confiance', `${s.confidence} (${s.confidence_raw})`],
      ['Comparabilité (année, km)', s.comparability],
      ['Cohorte', `${m.n_sales} annonces · ${m.scope === 'model' ? 'même modèle' : 'même marque'}`],
      ['Cohorte · année / km médians', `${yr(m.median_year)} · ${km(m.median_mileage)}`],
    ], s.penalties);
  }

  const comps = (d.comparables || []).map(c => `
    <tr data-action="open-listing" data-id="${esc(c.id)}" style="cursor:pointer">
      <td>${yr(c.year)}</td><td>${f0(c.mileage_km)}</td><td>${eur(c.price)}</td>
      <td>${esc(c.city || '')}</td></tr>`).join('');

  return `
  ${headHTML(l, tags, l.mileage_km && l.year ? `${yr(l.year)} · ${km(l.mileage_km)}` : '')}
  ${score}
  ${comps ? `<div class="sec"><div class="lbl">Annonces comparables (${d.comparables.length})</div>
    <div class="scroll"><table><thead><tr><th>Année</th><th>Km</th><th>Prix</th><th>Ville</th></tr></thead>
    <tbody>${comps}</tbody></table></div>
    <div class="empty" style="margin-top:6px">Les plus proches en (année, km).
      Quand la référence est un modèle de prix, ce sont les annonces qui l'ont
      ajusté ; sinon, celles dont la médiane sert de référence.</div></div>` : ''}`;
}

async function loadRisks(lat, lng, insee) {
  const box = document.getElementById('risks');
  box.innerHTML = '<div class="empty">appel Géorisques…</div>';
  try {
    const r = await get(`/api/risks?lat=${lat}&lng=${lng}&insee=${encodeURIComponent(insee)}`);
    const out = Object.entries(r).map(([kind, payload]) => {
      const items = payload.data || payload.results || [];
      const n = Array.isArray(items) ? items.length : 0;
      const first = n ? JSON.stringify(items[0]).slice(0, 220) : '—';
      return `<div class="row"><span>${kind}</span><b>${n}</b></div>
              <div class="desc">${esc(first)}</div>`;
    }).join('');
    box.innerHTML = out || '<div class="empty">aucun risque renvoyé</div>';
  } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

async function openCell(res, id) {
  dossier('Maille', '<div class="sec empty">chargement…</div>');
  // The yield mesh is drawn on the DVF grid, so its dossier is the DVF one —
  // which now carries the rent side and the ratio.
  const source = state.source === 'yield' ? 'dvf' : state.source;
  const qs = new URLSearchParams({ source });
  if (source === 'listings') {
    qs.set('kind', state.kind);
    for (const [k, v] of Object.entries(state.filters)) if (v) qs.set(k, v);
  }
  try {
    const d = await get(`/api/cell/${res}/${encodeURIComponent(id)}?${qs}`);
    dossier('Maille', cellHTML(res, id, d));
  } catch (e) { dossier('Maille', `<div class="sec empty">${esc(e.message)}</div>`); }
}

function cellHTML(res, id, d) {
  const c = d.cell;
  const label = (c.commune || c.code_commune || 'maille') + ` · res ${res}`;
  const rows = d.source === 'listings' ? [
    ['Commune dominante', esc(c.commune || '—')],
    ['Annonces', f0(c.n)],
    [d.kind === 'for_rent' ? 'Loyer médian mensuel' : 'Prix médian', eur(c.median_price)],
    ['Quartiles', `${f0(c.p25_price)} – ${f0(c.p75_price)} €`],
    ...(d.kind === 'car' ? [
      ['Kilométrage médian', km(c.median_mileage)],
      ['Année médiane', yr(c.median_year)],
    ] : []),
    ['Surface médiane', c.median_surface ? m2(c.median_surface) : '—'],
    [d.kind === 'for_rent' ? 'Loyer mensuel médian au m²' : 'Loyer / prix médian au m²', c.median_ppsqm ? ppm(c.median_ppsqm) : '—'],
  ] : [
    ['Commune', `${esc(c.commune || '')} (${esc(c.code_commune || '')})`],
    ['Médiane €/m²', ppm(c.median_ppsqm)],
    ['Quartiles', `${f0(c.p25_ppsqm)} – ${f0(c.p75_ppsqm)} €/m²`],
    ['Ventes', f0(c.n)], ['Maisons / apparts', `${f0(c.n_maison)} / ${f0(c.n_appart)}`],
    ['Médiane maison', ppm(c.median_ppsqm_maison)],
    ['Médiane appart', ppm(c.median_ppsqm_appart)],
    ['Prix médian', eur(c.median_price)], ['Surface médiane', m2(c.median_surface)],
    ['Dernière vente', c.last_year ?? '—'],
  ];
  const sales = (d.sales || []).map(v => `<tr><td>${esc((v.date||'').slice(0,10))}</td>
    <td>${eur(v.price)}</td><td>${f0(v.ppsqm)} €</td><td>${esc(v.type_local||'')}</td></tr>`).join('');
  const isCar = l => l.kind === 'car';
  const rent = d.rent;
  return `
    <div class="sec"><div class="lbl">${d.source === 'listings'
        ? 'Maille · annonces' : 'Maille · ventes DVF'} · res ${res}</div>
      ${rows.map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}
      <div style="margin-top:8px"><button class="link"
        data-action="add-compare" data-res="${res}" data-id="${esc(id)}"
        data-source="${esc(d.source)}" data-label="${esc(label)}"
        >Comparer cette zone ↔</button></div>
    </div>
    ${rent ? `<div class="sec"><div class="lbl">Locatif · rendement brut</div>
      ${[['Locations en cache', f0(rent.n)],
         ['Loyer médian', eur(rent.rent_median)],
         ['Loyer médian au m²', ppm(rent.rent_ppsqm)],
         ['Surface médiane louée', rent.rent_surface ? m2(rent.rent_surface) : '—'],
         ['Prix de vente retenu', `${ppm(rent.sale_ppsqm)} · ${esc(rent.sale_basis)}`],
         ['Rendement brut', rent.yield_pct == null ? '—' : rent.yield_pct.toFixed(1) + ' %'],
        ].map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}
      <div class="empty" style="margin-top:6px">Loyers <b>demandés</b> contre prix
        <b>signés</b> : un plafond. Brut, hors charges, taxe foncière, vacance
        et gestion.${rent.yield_pct == null
          ? ' Trop peu d\'observations d\'un côté pour publier le ratio.' : ''}</div>
    </div>` : ''}
    ${d.listings.length ? `<div class="sec"><div class="lbl">Annonces dans la maille (${d.listings.length})</div>
      ${d.listings.slice(0,20).map(l => `<div class="card" data-action="open-listing" data-id="${esc(l.id)}">
        <div class="t">${esc(l.title||'—')}</div>
        <div class="s">${eur(l.price)} · ${isCar(l)
            ? `${yr(l.year)} · ${km(l.mileage_km)}`
            : (l.surface ? m2(l.surface) : '—')} · ${esc(l.kind||'')}</div>
      </div>`).join('')}</div>` : ''}
    ${sales ? `<div class="sec"><div class="lbl">Ventes DVF de la maille (${d.sales.length}${
      d.sales.length < c.n ? ' sur ' + f0(c.n) : ''})</div>
      <div class="scroll"><table><thead><tr><th>Date</th><th>Prix</th><th>€/m²</th><th>Type</th></tr></thead>
      <tbody>${sales}</tbody></table></div></div>` : ''}`;
}
