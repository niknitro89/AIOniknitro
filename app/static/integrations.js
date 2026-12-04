'use strict';
const integrationIds = () => 's-' + [...crypto.getRandomValues(new Uint32Array(2))].map(x => x.toString(16)).join('');
function sourceOptions(value = '') {
  let choices = [['', 'Sorgente principale (Connessioni)']];
  for (const source of config.integrations.sources.filter(x => x.enabled)) {
    if (source.kind === 'torznab') choices.push([source.id, source.name]);
    else for (const id of source.indexers) choices.push([source.id + ':' + id, source.name + ' · indexer ' + id]);
  }
  if (value && !choices.some(x => x[0] === value)) choices.push([value, 'Sorgente da riconfigurare']);
  return choices.map(([id, name]) => `<option value="${esc(id)}" ${id === value ? 'selected' : ''}>${esc(name)}</option>`).join('');
}
function readIntegrations() {
  const data = config.integrations;
  data.directExt = $('direct-ext').checked;
  document.querySelectorAll('[data-source-row]').forEach(row => {
    const source = data.sources.find(x => x.id === row.dataset.sourceRow);
    for (const key of ['name','url','apiKey','kind']) source[key] = row.querySelector(`[data-source-field="${key}"]`).value.trim();
    source.enabled = row.querySelector('[data-source-field="enabled"]').checked;
    source.indexers = split(row.querySelector('[data-source-field="indexers"]').value).map(Number);
  });
  document.querySelectorAll('[data-addon-row]').forEach(row => {
    const addon = data.addons.find(x => x.id === row.dataset.addonRow);
    for (const key of ['name','url']) addon[key] = row.querySelector(`[data-addon-field="${key}"]`).value.trim();
    addon.enabled = row.querySelector('[data-addon-field="enabled"]').checked;
    addon.metadata = true;
  });
  document.querySelectorAll('[data-stream-list]').forEach(input => {
    const [section, key] = input.dataset.streamList.split('.'); data.stream[section][key] = split(input.value);
  });
  document.querySelectorAll('[data-stream-limit]').forEach(input => {data.stream.limits[input.dataset.streamLimit] = Number(input.value);});
  data.stream.sorting = [...document.querySelectorAll('[data-stream-sort]')].map(input => input.value).filter(Boolean);
  data.stream.availability = $('availability').value;
  data.stream.maxResults = Number($('stream-max').value);
  data.allDebridKey = $('alldebrid-key').value.trim();
  data.clearAllDebrid = $('clear-debrid').checked;
}
function renderIntegrations() {
  const data = config.integrations;
  $('direct-ext').checked = data.directExt;
  $('sources-list').innerHTML = data.sources.map(source => `<article class="integration-row" data-source-row="${esc(source.id)}">
    <div class="card-head"><h3>${esc(source.name)}</h3><button data-remove-source="${esc(source.id)}" class="danger">Rimuovi</button></div>
    <div class="form-grid"><label>Nome<input data-source-field="name" value="${esc(source.name)}" required maxlength="100"></label><label>Tipo<select data-source-field="kind"><option value="torznab" ${source.kind==='torznab'?'selected':''}>Torznab / Jackett</option><option value="prowlarr" ${source.kind==='prowlarr'?'selected':''}>Prowlarr</option></select></label>
    <label>URL<input type="url" data-source-field="url" value="${esc(source.url)}" required placeholder="http://prowlarr:9696"><small>Prowlarr: indirizzo base. Torznab: endpoint completo /api.</small></label><label>API key<input type="password" data-source-field="apiKey" autocomplete="new-password" value="${esc(source.apiKey || '')}"><small>${source.keyConfigured?'Chiave salvata: lascia vuoto per conservarla.':'Non ancora configurata.'}</small></label></div>
    <label>Indexer Prowlarr: ID separati da virgole<input data-source-field="indexers" value="${esc(source.indexers.join(', '))}" inputmode="numeric"><small>Vuoto: tutti gli indexer torrent attivi per la ricerca. Seleziona gli ID per usarli nei cataloghi.</small></label>
    <div class="integration-actions"><label class="check-label"><input type="checkbox" data-source-field="enabled" ${source.enabled?'checked':''}> Sorgente attiva</label><button data-indexers="${esc(source.id)}">Leggi indexer salvati</button></div><div data-indexer-results role="status"></div>
  </article>`).join('') || '<p>Nessun indexer aggiuntivo. Puoi usare EXT diretto o collegare Prowlarr.</p>';
  document.querySelectorAll('[data-remove-source]').forEach(button => button.onclick = () => {
    readForm(); data.sources = data.sources.filter(x=>x.id!==button.dataset.removeSource); renderIntegrations(); dirty();
  });
  document.querySelectorAll('[data-indexers]').forEach(button => button.onclick = guard(async () => {
    const output = button.closest('[data-source-row]').querySelector('[data-indexer-results]');
    output.textContent = 'Connessione a Prowlarr…';
    try {const result = await api('indexers',{id:button.dataset.indexers}); output.textContent = result.indexers.map(x=>`${x.id}: ${x.name} (${x.enabled?'attivo':'disattivo'})`).join(' · ') || 'Nessun indexer torrent disponibile.';}
    catch(e) {output.textContent = e.message; throw e;}
  }));
  $('addons-list').innerHTML = data.addons.map(addon => `<article class="integration-row" data-addon-row="${esc(addon.id)}"><div class="card-head"><h3>${esc(addon.name)}</h3><button data-remove-addon="${esc(addon.id)}" class="danger">Rimuovi</button></div><div class="form-grid"><label>Nome<input data-addon-field="name" value="${esc(addon.name)}" required maxlength="100"></label><label>Manifest configurato<input type="url" data-addon-field="url" value="${esc(addon.url)}" required placeholder="https://addon.example/manifest.json"></label></div><div class="integration-actions"><label class="check-label"><input type="checkbox" data-addon-field="enabled" ${addon.enabled?'checked':''}> Usa per riconoscere i titoli</label><button data-test-addon="${esc(addon.id)}">Verifica connessione salvata</button></div></article>`).join('') || '<p>Gli ID IMDb funzionano già tramite Cinemeta. Aggiungi un provider per riconoscere anche i suoi ID personalizzati.</p>';
  document.querySelectorAll('[data-remove-addon]').forEach(button => button.onclick = () => {readForm();data.addons=data.addons.filter(x=>x.id!==button.dataset.removeAddon);renderIntegrations();dirty();});
  document.querySelectorAll('[data-test-addon]').forEach(button => button.onclick = guard(async () => {const result=await api('addon/test',{id:button.dataset.testAddon});notice(`Connessione verificata: ${result.name}.`);}));
  document.querySelectorAll('[data-stream-list]').forEach(input=>{const [section,key]=input.dataset.streamList.split('.');input.value=data.stream[section][key].join(', ');});
  document.querySelectorAll('[data-stream-limit]').forEach(input=>{input.value=data.stream.limits[input.dataset.streamLimit];});
  document.querySelectorAll('[data-stream-sort]').forEach((input,i)=>{input.value=data.stream.sorting[i] || '';});
  $('availability').value=data.stream.availability; $('stream-max').value=data.stream.maxResults;
  $('alldebrid-key').value=''; $('clear-debrid').checked=false;
  $('debrid-status').textContent=data.allDebridConfigured?'Chiave cifrata salvata. Lascia vuoto per conservarla.':'Nessuna chiave salvata.';
}
$('add-source').onclick=()=>{readForm();config.integrations.sources.push({id:integrationIds(),name:'Nuova sorgente',kind:'torznab',url:'',apiKey:'',indexers:[],enabled:true});renderIntegrations();dirty();};
$('add-addon').onclick=()=>{readForm();config.integrations.addons.push({id:integrationIds(),name:'Provider metadati',url:'',enabled:true,metadata:true,catalogs:[],streams:false});renderIntegrations();dirty();};
$('test-debrid').onclick=guard(async()=>{const result=await api('alldebrid/test',{});notice(result.message);});
$('search-form').onsubmit=guard(async event=>{
  event.preventDefault();const button=$('search-submit');button.disabled=true;$('search-results').textContent='Ricerca sulle sorgenti salvate in corso…';
  try {const result=await api('search',{type:$('search-type').value,query:$('search-query').value.trim()});
    $('search-results').innerHTML=(result.warnings || []).map(x=>`<p class="warn">${esc(x)}</p>`).join('') + (result.releases.length?`<p>${result.releases.length} release compatibili</p>`+result.releases.map(x=>`<article class="release-row"><h3>${esc(x.title)}</h3><p>${esc(x.source)} · ${(x.size/1e9).toFixed(2)} GB · ${Number(x.seeders)} seeders</p><a href="magnet:?xt=urn:btih:${encodeURIComponent(x.infoHash)}">Apri magnet</a></article>`).join(''):'<p>Nessuna release compatibile. Controlla sorgenti e filtri, oppure amplia la ricerca.</p>');
  } finally {button.disabled=false;}
});
