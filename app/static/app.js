'use strict';
let credential = '', config = null, statuses = [], timer = null, savedManifestUrl = '';
let validationSequence = 0;
function dirty() {
  $('save-state').textContent = 'Modifiche non salvate';
  $('save-state').className = 'unsaved';
}
function clean() {
  $('save-state').textContent = 'Tutte le modifiche salvate';
  $('save-state').className = '';
}
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const split = (s) => s.split(',').map(x => x.trim()).filter(Boolean);
const date = (t, precision) => t ? (precision === 'day' ? new Date(t * 1000).toLocaleDateString('it-IT', {timeZone:'UTC'}) : new Date(t * 1000).toLocaleString('it-IT')) : 'Mai aggiornato';
async function api(path, body) {
  const r = await fetch('/api/' + path, {method: body === undefined ? 'GET' : 'POST', headers: {'Authorization':'Bearer ' + credential, 'Content-Type':'application/json'}, ...(body === undefined ? {} : {body: JSON.stringify(body)})});
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || 'Richiesta non riuscita.');
  return data;
}
function notice(text, error = false) { $('notice').textContent = text; $('notice').className = error ? 'error' : ''; $('notice').hidden = false; }
function guard(fn) { return async (...args) => { try { await fn(...args); } catch (e) { notice(e.message, true); } }; }
function showTab(name, focus = true) {
  const pages = {search:['Cerca release','Prova le sorgenti e i filtri salvati.'], release:['Filtri release','Lingua, qualità e priorità dei risultati.'], sources:['Indexer','Collega Prowlarr, Torznab e Jackett.'], external:['Addon esterni','Cerca le release dei titoli aperti dagli altri cataloghi.'], catalogs:['Cataloghi','Scegli un catalogo e imposta le sue regole.'],
    connections:['Connessioni','Sorgenti, metadati e indirizzo pubblico dell’addon.'],
    matching:['Associazioni','Collega a TMDB i titoli non riconosciuti.'],
    install:['Stremio','Installa i cataloghi usando il tuo manifest.']};
  document.querySelectorAll('[data-tab]').forEach(button => {
    const active = button.dataset.tab === name;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
  });
  for (const page of Object.keys(pages)) $('tab-' + page).hidden = page !== name;
  $('page-title').textContent = pages[name][0];
  $('page-description').textContent = pages[name][1];
  if (name === 'matching') renderMappings();
  if (focus) $('page-title').focus({preventScroll:true});
}
function validateInput(input) {
  if (!input.matches('input:not([readonly])')) return true;
  input.setCustomValidity('');
  if (input.dataset.field === 'name' && !input.value.trim()) input.setCustomValidity('Inserisci il nome del catalogo.');
  if (['allKeywords','anyKeywords','excludeKeywords'].includes(input.dataset.field)) {
    const words = split(input.value);
    if (words.length > 30 || words.some(word => word.length > 100)) input.setCustomValidity('Usa al massimo 30 parole o frasi, di massimo 100 caratteri ciascuna.');
  }
  if (input.type === 'url' && input.value.trim()) {
    try {
      const url = new URL(input.value.trim());
      if (!['http:','https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error();
    } catch (_) { input.setCustomValidity('Inserisci un URL http:// o https:// senza credenziali, parametri o frammenti.'); }
  }
  let error = input.parentElement.querySelector('[data-validation-error]');
  if (!input.validity.valid) {
    if (!error) {
      error = document.createElement('span'); error.className = 'field-error'; error.dataset.validationError = '';
      error.id = 'validation-' + (++validationSequence); input.parentElement.appendChild(error);
      input.setAttribute('aria-describedby', [input.getAttribute('aria-describedby'), error.id].filter(Boolean).join(' '));
    }
    error.textContent = input.validationMessage; error.hidden = false;
    input.setAttribute('aria-invalid', 'true'); return false;
  }
  input.removeAttribute('aria-invalid'); if (error) error.hidden = true;
  return true;
}
function revealInvalid(input) {
  const card = input.closest('.catalog-card');
  if (card) { showTab('catalogs', false); selectCatalog(card.dataset.id); }
  else {const section = input.closest('section[id^="tab-"]'); showTab(section ? section.id.slice(4) : 'connections', false);}
  for (let parent = input.parentElement; parent; parent = parent.parentElement) if (parent.tagName === 'DETAILS') parent.open = true;
  input.focus();
}
function validateAll() {
  let invalid = null;
  for (const input of document.querySelectorAll('#workspace input:not([readonly])')) {
    // Hidden catalog drafts must still validate; inactive connection modes need not.
    if (input.closest('#ext-fields') && $('source').value !== 'ext') continue;
    if (input.closest('#torznab-fields') && $('source').value !== 'torznab') continue;
    if (input.hasAttribute('data-map-input') || input.closest('#search-form')) continue;
    if (!validateInput(input) && !invalid) invalid = input;
  }
  for (const card of document.querySelectorAll('.catalog-card')) {
    const missing = !card.querySelector('[data-resolution]:checked');
    card.querySelector('[data-quality-error]').hidden = !missing;
    if (missing && !invalid) invalid = card.querySelector('[data-resolution]');
  }
  if (invalid) {revealInvalid(invalid); notice('Controlla i campi indicati prima di salvare.', true); return false;}
  return true;
}
const connectionKeys = ['source','refreshMinutes','maxPages','torznabUrl','torznabKey','extUrl','solverUrl','solverSession','tmdbKey','language','publicUrl'];
function readForm() {
  readIntegrations();
  for (const key of connectionKeys) config[key] = ['refreshMinutes','maxPages'].includes(key) ? Number($(key).value) : $(key).value.trim();
  document.querySelectorAll('.catalog-card').forEach(card => {
    const cat = config.catalogs.find(c => c.id === card.dataset.id);
    for (const name of ['name','type','query','extCategory','sourceId']) cat[name] = card.querySelector(`[data-field="${name}"]`).value.trim();
    for (const name of ['allKeywords','anyKeywords','excludeKeywords']) cat[name] = split(card.querySelector(`[data-field="${name}"]`).value);
    cat.minVotes = Number(card.querySelector('[data-field="minVotes"]').value);
    cat.minSeeders = Number(card.querySelector('[data-field="minSeeders"]').value);
    cat.resolutions = [...card.querySelectorAll('[data-resolution]:checked')].map(el => el.dataset.resolution);
  });
}
function connectionVisibility() {
  $('torznab-fields').hidden = $('source').value !== 'torznab';
  $('ext-fields').hidden = $('source').value !== 'ext';
  document.querySelectorAll('.catalog-card').forEach(updateSectionHelp);
}
function updateSectionHelp(card) {
  const select = card.querySelector('[data-field="extCategory"]');
  const kind = card.querySelector('[data-field="type"]').value;
  select.disabled = $('source').value !== 'ext' || !!card.querySelector('[data-field="sourceId"]').value;
  let help = 'Scegli dove cercare su EXT. TV corrisponde alle serie.';
  if (select.disabled) help = 'Disponibile con la sorgente EXT diretta. Torznab usa la categoria Film o Serie TV del catalogo.';
  else if (select.value === 'all') help = 'Cerca in tutte le sezioni EXT; il catalogo include solo film o serie compatibili con il tipo Stremio e gli altri filtri.';
  else if ((select.value === 'movies') !== (kind === 'movie')) help = 'La sezione scelta non corrisponde al tipo Stremio: i risultati saranno esclusi. Scegli un tipo compatibile oppure ALL.';
  card.querySelector('.section-help').textContent = help;
}
function renderConnections() {
  renderIntegrations();
  for (const key of connectionKeys) $(key).value = config[key];
  $('tmdb-key-status').textContent = config.tmdbKeyConfigured ? 'Chiave salvata. Lascia vuoto per conservarla.' : 'Non ancora configurata.';
  $('torznab-key-status').textContent = config.torznabKeyConfigured ? 'Chiave salvata. Lascia vuoto per conservarla.' : 'Non ancora configurata.';
  connectionVisibility();
}
const sorts = {
  published: ['Data pubblicazione release', 'Ultima release compatibile trovata su EXT.', 'Più recenti prima', 'Più vecchie prima'],
  released: ['Data uscita', 'Data TMDB; per le serie, il primo episodio.', 'Più recenti prima', 'Più vecchie prima'],
  rating: ['Valutazione utenti TMDB', 'Media dei voti degli utenti, da 0 a 10.', 'Voto più alto prima', 'Voto più basso prima'],
  votes: ['Numero di voti', 'Quante persone hanno votato su TMDB.', 'Più votati prima', 'Meno votati prima'],
  reviews: ['Numero di recensioni', 'Recensioni scritte su TMDB nella lingua scelta.', 'Più recensiti prima', 'Meno recensiti prima'],
  popularity: ['Popolarità TMDB', 'Indicatore di interesse; distinto dal voto medio.', 'Più popolari prima', 'Meno popolari prima'],
  quality: ['Qualità video', 'La risoluzione migliore tra le release compatibili.', '4K prima', 'Risoluzione più bassa prima'],
  seeders: ['Seeders', 'Il massimo rilevato tra le release compatibili.', 'Più seeders prima', 'Meno seeders prima'],
  releaseCount: ['Numero di release', 'Quante release compatibili sono in archivio.', 'Più release prima', 'Meno release prima'],
  title: ['Titolo alfabetico', 'Il titolo del film o della serie.', 'Z → A', 'A → Z']
};
const presets = {latest:['published'], cinema:['released','published'], rated:['rating','votes','published'], quality:['quality','published']};
function renderOrdering(card, cat, focusField) {
  cat.sortBy ||= [{field:'published',direction:'desc'}];
  card.querySelector('.order-summary').textContent = cat.sortBy.map(r => sorts[r.field][0]).join(' → ');
  const host = card.querySelector('.order-editor');
  const unused = Object.keys(sorts).filter(k => !cat.sortBy.some(r=>r.field===k));
  host.innerHTML = `<ol class="sort-list" aria-label="Priorità di ordinamento">${cat.sortBy.map((r,i)=>`<li class="sort-row" data-sort="${r.field}"><button class="drag-handle" draggable="true" aria-label="Trascina ${sorts[r.field][0]}; usa le frecce a destra per spostarlo" title="Trascina per cambiare priorità"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="5" r="1.5"/><circle cx="16" cy="5" r="1.5"/><circle cx="8" cy="12" r="1.5"/><circle cx="16" cy="12" r="1.5"/><circle cx="8" cy="19" r="1.5"/><circle cx="16" cy="19" r="1.5"/></svg></button><span class="sort-number">${i+1}</span><div class="sort-name"><b>${sorts[r.field][0]}</b><small>${sorts[r.field][1]}</small></div><select data-direction="${r.field}" aria-label="Direzione: ${sorts[r.field][0]}"><option value="desc" ${r.direction==='desc'?'selected':''}>${sorts[r.field][2]}</option><option value="asc" ${r.direction==='asc'?'selected':''}>${sorts[r.field][3]}</option></select><div class="sort-actions"><button data-move="-1" ${i===0?'disabled':''} aria-label="Sposta su ${sorts[r.field][0]}">↑</button><button data-move="1" ${i===cat.sortBy.length-1?'disabled':''} aria-label="Sposta giù ${sorts[r.field][0]}">↓</button><button data-delete-sort ${cat.sortBy.length===1?'disabled':''} aria-label="Rimuovi ${sorts[r.field][0]}">×</button></div></li>`).join('')}</ol><div class="add-sort"><label>Aggiungi una priorità<select data-new-sort ${unused.length?'':'disabled'}><option value="">Scegli un criterio…</option>${unused.map(k=>`<option value="${k}">${sorts[k][0]}</option>`).join('')}</select></label><span class="muted">${cat.sortBy.length} di 10 criteri attivi</span></div>`;
  const update = (field) => { dirty(); renderOrdering(card,cat,field); };
  function move(field,to) {
    const from=cat.sortBy.findIndex(r=>r.field===field);
    if(from<0 || to<0 || to>=cat.sortBy.length || from===to) return;
    cat.sortBy.splice(to,0,cat.sortBy.splice(from,1)[0]); update(field);
    card.querySelector('.order-live').textContent=`${sorts[field][0]}: priorità ${to+1}`;
  }
  let dragged = null;
  host.querySelectorAll('.sort-row').forEach(row=> {
    const field=row.dataset.sort;
    row.querySelector('.drag-handle').ondragstart=e=>{ dragged=field; e.dataTransfer.setData('text/plain',field); e.dataTransfer.effectAllowed='move'; row.classList.add('dragging'); };
    row.querySelector('.drag-handle').ondragend=()=>{ dragged=null; host.querySelectorAll('.sort-row').forEach(x=>x.classList.remove('dragging','drop-target')); };
    row.ondragover=e=>{ if(dragged){ e.preventDefault(); e.dataTransfer.dropEffect='move'; row.classList.add('drop-target'); } };
    row.ondragleave=()=>row.classList.remove('drop-target');
    row.ondrop=e=>{ if(!dragged)return; e.preventDefault(); move(dragged,cat.sortBy.findIndex(r=>r.field===field)); dragged=null; };
    row.querySelectorAll('[data-move]').forEach(btn=>btn.onclick=()=>move(field,cat.sortBy.findIndex(r=>r.field===field)+Number(btn.dataset.move)));
    row.querySelector('[data-delete-sort]').onclick=()=>{ if(cat.sortBy.length>1){cat.sortBy=cat.sortBy.filter(r=>r.field!==field);update();} };
    row.querySelector('[data-direction]').onchange=e=>{cat.sortBy.find(r=>r.field===field).direction=e.target.value;dirty();};
  });
  host.querySelector('[data-new-sort]').onchange=e=>{if(e.target.value){cat.sortBy.push({field:e.target.value,direction:e.target.value==='title'?'asc':'desc'});update(e.target.value);}};
  if(focusField) host.querySelector(`[data-sort="${focusField}"] .drag-handle`)?.focus({preventScroll:true});
}
let selectedCatalog = null;
function renderCatalogNav() {
  $('catalog-count').textContent = config.catalogs.length;
  const counts = new Map(statuses.map(s => [s.id, s.count || 0]));
  $('catalog-nav').innerHTML = config.catalogs.map(c => `<li><button data-select-catalog="${esc(c.id)}" class="${c.id === selectedCatalog ? 'active' : ''}" ${c.id === selectedCatalog ? 'aria-current="true"' : ''}><b>${esc(c.name || 'Catalogo senza nome')}</b><small>${c.type === 'movie' ? 'Film' : 'Serie TV'} · ${counts.get(c.id) || 0} titoli</small></button></li>`).join('');
  $('catalog-picker').innerHTML = config.catalogs.map(c => `<option value="${esc(c.id)}" ${c.id === selectedCatalog ? 'selected' : ''}>${esc(c.name || 'Catalogo senza nome')}</option>`).join('');
  $('catalog-picker').disabled = config.catalogs.length === 0;
  $('add-catalog').disabled = config.catalogs.length >= 30;
  document.querySelectorAll('[data-select-catalog]').forEach(button => button.onclick = () => selectCatalog(button.dataset.selectCatalog, true));
}
function selectCatalog(id, focus = false) {
  selectedCatalog = id;
  document.querySelectorAll('.catalog-card').forEach(card => {card.hidden = card.dataset.id !== id;});
  renderCatalogNav();
  if (focus) document.querySelector('.catalog-card:not([hidden]) h2')?.focus({preventScroll: true});
}
function renderCatalogs() {
  if (!config.catalogs.some(c => c.id === selectedCatalog)) selectedCatalog = config.catalogs[0]?.id || null;
  $('catalog-list').innerHTML = config.catalogs.map(c => `<article class="catalog-card" data-id="${esc(c.id)}" ${c.id !== selectedCatalog ? 'hidden' : ''}>
    <div class="card-head"><div><h2 tabindex="-1">${esc(c.name)}</h2><p>Le regole di questo catalogo</p></div><div class="card-actions"><button data-preview="${esc(c.id)}">Anteprima</button><button data-remove="${esc(c.id)}" class="text-button danger">Elimina</button></div></div>
    <div class="form-grid"><label>Nome in Stremio<input data-field="name" value="${esc(c.name)}" maxlength="100" required></label><label>Tipo di catalogo<select data-field="type"><option value="movie" ${c.type === 'movie' ? 'selected' : ''}>Film</option><option value="series" ${c.type === 'series' ? 'selected' : ''}>Serie TV</option></select></label></div>
    <section class="catalog-section"><h3>Dove cercare</h3><label>Sorgente di questo catalogo<select data-field="sourceId">${sourceOptions(c.sourceId || '')}</select></label><p>La ricerca trova le release; i filtri qui sotto decidono quali includere.</p><div class="form-grid"><label>Sezione EXT<select data-field="extCategory">${[['movies','MOVIES · Film'],['tv','TV · Serie'],['all','ALL · Tutte le sezioni']].map(([value,label]) => `<option value="${value}" ${(c.extCategory || (c.type === 'movie' ? 'movies' : 'tv')) === value ? 'selected' : ''}>${label}</option>`).join('')}</select><small class="section-help"></small></label><label>Ricerca sulla sorgente<input data-field="query" value="${esc(c.query)}" maxlength="200" placeholder="2026 ITA"><small>Usa una ricerca ampia, soprattutto con parole alternative.</small></label></div></section>
    <section class="catalog-section"><h3>Parole nel nome della release</h3><p>Separa parole o frasi con virgole. Maiuscole, punti e trattini non cambiano la ricerca. ITA non corrisponde a DIGITAL.</p>
      <label class="keyword-required">Deve contenere tutte queste parole<input data-field="allKeywords" value="${esc(c.allKeywords.join(', '))}" placeholder="ITA, 2026"><small>Devono essere presenti tutte. Vuoto = nessun vincolo.</small></label>
      <div class="form-grid"><label>Almeno una di queste parole<input data-field="anyKeywords" value="${esc(c.anyKeywords.join(', '))}" placeholder="WEB-DL, BluRay"><small>Basta una delle alternative.</small></label><label>Escludi queste parole<input data-field="excludeKeywords" value="${esc(c.excludeKeywords.join(', '))}" placeholder="CAM, TS"><small>Una corrispondenza esclude la release.</small></label></div>
      <fieldset><legend>Risoluzioni ammesse</legend><div class="quality">${['2160p','1080p','720p'].map(q => `<label><input type="checkbox" data-resolution="${q}" ${c.resolutions.includes(q) ? 'checked' : ''}>${q === '2160p' ? '4K / 2160p' : q}</label>`).join('')}</div><p class="field-error" data-quality-error hidden>Seleziona almeno una risoluzione.</p></fieldset>
    </section>
    <details class="ordering"><summary>Ordinamento<small class="order-summary"></small></summary><p class="order-help">Il primo criterio ha la precedenza. Usa le frecce o trascina per cambiare le priorità.</p><div class="presets"><button data-preset="latest">Nuove release</button><button data-preset="cinema">Uscite recenti</button><button data-preset="rated">Voti più alti</button><button data-preset="quality">Prima il 4K</button></div><div class="order-editor"></div><div class="order-live sr-only" role="status"></div></details>
    <details class="advanced-filters"><summary>Altre opzioni<small>Seeders minimi e soglia dei voti</small></summary><div class="form-grid advanced-body"><label>Seeders minimi<input data-field="minSeeders" type="number" min="0" max="100000" value="${c.minSeeders}" required><small>0 include anche le release senza seeders segnalati.</small></label><label>Voti minimi per la valutazione<input data-field="minVotes" type="number" min="0" max="1000000" value="${c.minVotes || 0}" required><small>I titoli sotto soglia restano nel catalogo, senza valutazione.</small></label></div></details>
    <div class="catalog-status" data-status="${esc(c.id)}">In attesa del primo aggiornamento.</div>
  </article>`).join('') || '<div class="empty"><h2>Nessun catalogo</h2><p>Crea un catalogo per scegliere le release da mostrare in Stremio.</p><button class="primary" id="empty-add">Crea un catalogo</button></div>';
  document.querySelectorAll('.catalog-card').forEach(card => {
    const cat = config.catalogs.find(c => c.id === card.dataset.id);
    renderOrdering(card, cat);
    updateSectionHelp(card);
    card.querySelector('[data-field="sourceId"]').onchange = () => updateSectionHelp(card);
    card.querySelector('[data-field="extCategory"]').onchange = () => updateSectionHelp(card);
    card.querySelector('[data-field="type"]').onchange = e => {
      cat.type = e.target.value;
      updateSectionHelp(card); renderCatalogNav();
    };
    card.querySelector('[data-field="name"]').oninput = e => {
      cat.name = e.target.value; card.querySelector('h2').textContent = e.target.value || 'Catalogo senza nome'; renderCatalogNav();
    };
    card.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => {
      cat.sortBy = presets[b.dataset.preset].map(field => ({field,direction:'desc'})); dirty(); renderOrdering(card,cat);
    });
  });
  document.querySelectorAll('[data-remove]').forEach(b => b.onclick = () => {
    readForm(); const removed = config.catalogs.find(c => c.id === b.dataset.remove);
    config.catalogs = config.catalogs.filter(c => c.id !== b.dataset.remove);
    renderCatalogs(); dirty(); notice(`“${removed.name}” rimosso dalla bozza. Salva per applicare la modifica.`);
    $('add-catalog').focus();
  });
  document.querySelectorAll('[data-preview]').forEach(b => b.onclick = guard(() => preview(b.dataset.preview)));
  if ($('empty-add')) $('empty-add').onclick = () => $('add-catalog').click();
  renderCatalogNav(); renderStatus();
}

function renderStatus() {
  document.querySelectorAll('[data-select-catalog]').forEach(button => {
    const cat = config.catalogs.find(c => c.id === button.dataset.selectCatalog);
    const count = statuses.find(s => s.id === cat.id)?.count || 0;
    button.querySelector('small').textContent = `${cat.type === 'movie' ? 'Film' : 'Serie TV'} · ${count} titoli`;
  });
  document.querySelectorAll('[data-status]').forEach(el => {
    const s = statuses.find(x => x.id === el.dataset.status);
    if (!s) return;
    el.innerHTML = `<strong>${s.count || 0} titoli</strong> · ${s.archivedReleases || 0} release in archivio · ${esc(date(s.updated))}${s.scanned !== undefined ? `<br>${s.scanned} risultati letti nell’ultima scansione · ${(s.unresolved || []).length} titoli da associare` : ''}${s.error ? `<div class="error">${esc(s.error)}</div>` : ''}${(s.warnings || []).map(w => `<div class="warn">${esc(w)}</div>`).join('')}`;
  });
}
function manifestUrl() { return savedManifestUrl; }
function updateInstall() {
  savedManifestUrl = buildManifestUrl(config.publicUrl, location.origin, config.addonPath);
  $('manifest-url').value = savedManifestUrl;
  $('install').href = savedManifestUrl.replace(/^https?:\/\//, 'stremio://');
  $('copy-feedback').textContent = '';
}
async function poll() {
  const state = await api('status'); statuses = state.catalogs;
  $('sync-label').textContent = state.running ? 'Aggiornamento in corso' : statuses.some(s => s.error) ? 'Connessione da verificare' : 'In attesa del prossimo aggiornamento';
  $('sync-detail').textContent = state.progress || `${statuses.reduce((sum,s)=>sum+s.count,0)} titoli nei cataloghi · Intervallo ${config.refreshMinutes} minuti`;
  $('refresh').disabled = state.running; renderStatus(); renderMappings();
}
async function save() {
  if (!validateAll()) return;
  readForm(); $('save').disabled = true; $('save').textContent = 'Salvataggio…';
  try { await api('config', config); config = await api('config'); renderConnections(); renderCatalogs(); updateInstall(); clean(); notice('Configurazione salvata. I filtri saranno applicati con la nuova scansione; il nuovo ordine è già attivo.'); await poll(); }
  finally { $('save').disabled = false; $('save').textContent = 'Salva modifiche'; }
}
function metric(item, field, minVotes) {
  const stats=item.meta._ranking||{};
  if(field==='published')return date(item.published,item.datePrecision);
  if(field==='released')return stats.releaseDate || 'Non disponibile';
  if(field==='quality')return item.resolutions.join(' / ');
  if(field==='title')return item.meta.name;
  if(field==='rating' && (stats.votes||0)<Math.max(1,minVotes))return 'Voti insufficienti';
  const value=field==='seeders'?item.maxSeeders:field==='releaseCount'?item.releaseCount:stats[field];
  return value==null?'Non disponibile':Number(value).toLocaleString('it-IT',{maximumFractionDigits:2});
}
async function preview(id) {
  readForm(); const cat=config.catalogs.find(c=>c.id===id);
  const data = await api('preview/' + encodeURIComponent(id), {sortBy:cat.sortBy,minVotes:cat.minVotes});
  $('preview-title').textContent=cat.name;
  const missing=Object.entries(data.missing).filter(([,count])=>count).map(([field,count])=>`${sorts[field][0]}: ${count} titoli`);
  $('preview-info').textContent=`Anteprima dell’ordine in bozza sui titoli già raccolti (${data.items.length} di ${data.total}). Salva per applicarlo a Stremio. Le modifiche ai filtri richiedono salvataggio e nuova scansione.`;
  $('preview-missing').textContent=missing.length?`Dati non disponibili o sotto soglia — ${missing.join('; ')}. Se hai appena attivato un criterio, salva e attendi l’aggiornamento.`:'';
  $('preview-grid').innerHTML = data.items.map((item,i) => `<article class="preview-item"><span class="preview-rank">#${i+1}</span>${item.meta.poster ? `<img class="poster" loading="lazy" src="${esc(item.meta.poster)}" alt="Locandina di ${esc(item.meta.name)}">` : '<div class="poster">Locandina non disponibile</div>'}<h3>${esc(item.meta.name)}</h3><p>${esc(item.meta.releaseInfo)} · ${esc(item.meta.id)}</p><dl>${cat.sortBy.map(r=>`<dt>${sorts[r.field][0]}</dt><dd>${esc(metric(item,r.field,cat.minVotes))}</dd>`).join('')}</dl><p>${esc(item.release)}</p></article>`).join('') || '<p class="empty">Ancora nessun titolo. Salva la configurazione, aggiorna e controlla lo stato del catalogo.</p>';
  $('preview').showModal();
}
function renderMappings() {
  if ($('tab-matching').hidden || $('tab-matching').contains(document.activeElement)) return;
  const items = [...new Map(statuses.flatMap(s => s.unresolved || []).map(x => [x.key, x])).values()];
  $('unresolved-list').innerHTML = items.length ? '<div class="panel">' + items.map((x,i) => `<div class="mapping-row"><div><b>${esc(x.title)} ${esc(x.year)}</b><small>${esc(x.release)}</small></div><input data-map-input="${i}" placeholder="ID numerico TMDB" type="number" min="1" aria-label="ID TMDB di ${esc(x.title)}"><button data-map="${i}">Associa</button></div>`).join('') + '</div>' : '<div class="empty">Nessun titolo da associare dopo l’ultima scansione.</div>';
  document.querySelectorAll('[data-map]').forEach(b => b.onclick = guard(async () => {
    const x = items[Number(b.dataset.map)], input = document.querySelector(`[data-map-input="${b.dataset.map}"]`);
    input.required = true;
    if (!validateInput(input)) {input.focus(); return;}
    config.overrides[x.key] = x.key.split('|')[0] + ':' + Number(input.value);
    dirty(); b.blur(); notice('Associazione aggiunta alla bozza. Premi Salva modifiche per applicarla.');
    renderMappings();
  }));
  $('override-list').innerHTML = Object.entries(config.overrides).map(([key,val],i) => `<div class="mapping-row"><div><b>${esc(key)}</b><small>${esc(val)}</small></div><button data-unmap="${i}" class="danger">Rimuovi</button></div>`).join('') || '<p class="muted">Nessuna associazione manuale.</p>';
  const keys = Object.keys(config.overrides);
  document.querySelectorAll('[data-unmap]').forEach(b => b.onclick = () => { delete config.overrides[keys[Number(b.dataset.unmap)]]; b.blur(); dirty(); renderMappings(); notice('Associazione rimossa dalla bozza. Salva la configurazione.'); });
}
$('login-form').onsubmit = async e => {
  e.preventDefault(); credential = $('password').value;
  $('login-submit').disabled = true; $('login-submit').textContent = 'Accesso…';
  try {
    config = await api('config'); $('password').value = ''; $('password').removeAttribute('aria-invalid');
    $('login-error').textContent = ''; $('login').hidden = true; $('workspace').hidden = false;
    renderConnections(); renderCatalogs(); updateInstall(); showTab('catalogs');
    await poll(); timer = setInterval(() => poll().catch(e => notice(e.message,true)),5000);
  } catch(e) { $('login-error').textContent = e.message; $('password').setAttribute('aria-invalid','true'); }
  finally { $('login-submit').disabled = false; $('login-submit').textContent = 'Accedi al pannello'; }
};
document.querySelectorAll('[data-tab]').forEach(button => button.onclick = () => showTab(button.dataset.tab));
$('catalog-picker').onchange = e => selectCatalog(e.target.value);
$('source').onchange = connectionVisibility;
$('save').onclick = guard(save);
$('refresh').onclick = guard(async () => { await api('refresh', {}); notice('Scansione richiesta. Verrà usata la configurazione salvata.'); await poll(); });
$('add-catalog').onclick = () => {
  readForm(); if (config.catalogs.length >= 30) return;
  const bytes = crypto.getRandomValues(new Uint32Array(2));
  selectedCatalog = 'catalogo-' + [...bytes].map(n => n.toString(16)).join('');
  config.catalogs.push({id:selectedCatalog,name:'Nuovo catalogo',type:'movie',extCategory:'movies',query:'ITA',
    allKeywords:['ITA'],anyKeywords:[],excludeKeywords:[],resolutions:['2160p','1080p'],minSeeders:0,minVotes:0,sortBy:[{field:'published',direction:'desc'}]});
  renderCatalogs(); dirty(); document.querySelector('.catalog-card:not([hidden]) [data-field="name"]').focus();
};
$('close-preview').onclick = () => $('preview').close();
$('copy-url').onclick = guard(async () => {
  const button = $('copy-url');
  button.disabled = true;
  $('copy-feedback').className = '';
  $('copy-feedback').textContent = 'Copia in corso…';
  try {
    const copied = await copyText(manifestUrl());
    if (copied) {
      $('copy-feedback').textContent = 'URL manifest copiato negli appunti.';
    } else {
      $('copy-feedback').className = 'error';
      $('copy-feedback').textContent = 'Il browser ha bloccato la copia. Il link è selezionato: premi Ctrl+C (o ⌘C su Mac), oppure tieni premuto e scegli Copia.';
      $('manifest-url').focus(); $('manifest-url').select();
    }
  } finally { button.disabled = false; }
});
$('manifest-url').onclick = e => e.target.select();
$('workspace').addEventListener('input', e => {
  if (e.target.matches('input:not([readonly]),select') && e.target.id !== 'catalog-picker') dirty();
  if (e.target.hasAttribute('aria-invalid')) validateInput(e.target);
  if (e.target.hasAttribute('data-resolution')) {
    const card = e.target.closest('.catalog-card');
    card.querySelector('[data-quality-error]').hidden = !!card.querySelector('[data-resolution]:checked');
  }
});
$('workspace').addEventListener('focusout', e => { if (e.target.matches('input:not([readonly])')) validateInput(e.target); });
