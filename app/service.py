import copy
import os
import secrets
import threading
import time

from core import DEFAULT, ext_category, fingerprint, qualifies, resolution, validate_config
from providers import ExtSource, Metadata, ProviderError, TorznabSource, identity
from ranking import DEFAULT_SORT, sort_items, missing_sort_data, stremio_meta, validate_sort


class Service:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.running = False
        self.progress = ''
        self.wake = threading.Event()
        self.stopping = threading.Event()
        if not store.get('config'):
            config = copy.deepcopy(DEFAULT)
            config['tmdbKey'] = os.environ.get('TMDB_API_KEY', '')
            config['source'] = os.environ.get('SOURCE', config['source'])
            config['solverUrl'] = os.environ.get('SOLVER_URL', config['solverUrl'])
            config['torznabUrl'] = os.environ.get('TORZNAB_URL', config['torznabUrl'])
            store.put('config', config)
        if not store.get('addonToken'):
            store.put('addonToken', secrets.token_urlsafe(24))

    def config(self):
        config = {**copy.deepcopy(DEFAULT), **self.store.get('config', {})}
        for cat in config['catalogs']:
            cat.setdefault('extCategory', ext_category(cat))
            cat.setdefault('sortBy', copy.deepcopy(DEFAULT_SORT))
            cat.setdefault('minVotes', 0)
        return config

    def public_config(self):
        config = self.config()
        for key in ('tmdbKey', 'torznabKey'):
            config[key + 'Configured'] = bool(config[key])
            config[key] = ''
        return config

    def save(self, data):
        with self.lock:
            config = validate_config(data, self.config())
            self.store.put('config', config)
        self.wake.set()

    def catalog_config(self, config, catalog):
        return config

    def snapshot(self, catalog, config=None):
        config = self.catalog_config(config or self.config(), catalog)
        state = self.store.get('catalog:' + catalog['id'], {})
        return state if state.get('fingerprint') == fingerprint(config, catalog) else {}

    def status(self):
        config = self.config()
        return {'running': self.running, 'progress': self.progress,
                'catalogs': [{'id': cat['id'], 'name': cat['name'],
                              **{k: v for k, v in self.snapshot(cat, config).items() if k not in ('releases', 'items', 'fingerprint')},
                              'count': len(self.snapshot(cat, config).get('items', []))}
                             for cat in config['catalogs']]}

    def manifest(self):
        config = self.config()
        return {'id': 'local.ext.catalog.' + self.store.get('addonToken')[:8], 'version': '1.1.0',
                'name': 'EXT Catalog', 'description': 'Film e serie con filtri e priorità di ordinamento personalizzabili.',
                'resources': ['catalog'], 'types': ['movie', 'series'], 'idPrefixes': ['tt'],
                'catalogs': [{'id': c['id'], 'name': c['name'], 'type': c['type'],
                              'extra': [{'name': 'skip'}, {'name': 'search'}]} for c in config['catalogs']],
                'behaviorHints': {'configurable': True, 'configurationRequired': False}}

    def catalog(self, kind, ident, skip=0, search=''):
        config = self.config()
        cat = next((c for c in config['catalogs'] if c['id'] == ident and c['type'] == kind), None)
        if not cat:
            return None
        items = sort_items(self.snapshot(cat, config).get('items', []), cat)
        if search:
            items = [x for x in items if search.casefold() in x['meta']['name'].casefold()]
        return {'metas': [stremio_meta(item['meta']) for item in items[skip:skip + 100]],
                'cacheMaxAge': 60, 'staleRevalidate': 60, 'staleError': 3600}

    def preview(self, ident, draft=None):
        config = self.config()
        cat = next((c for c in config['catalogs'] if c['id'] == ident), None)
        if cat is None:
            return None
        items = self.snapshot(cat, config).get('items', [])
        if draft is not None:
            if not isinstance(draft, dict):
                raise ValueError('Ordinamento non valido.')
            rules = validate_sort(draft.get('sortBy', DEFAULT_SORT))
            minimum_votes = draft.get('minVotes', 0)
            if type(minimum_votes) is not int or not 0 <= minimum_votes <= 1000000:
                raise ValueError('Soglia voti non valida.')
            cat = {**cat, 'sortBy': rules, 'minVotes': minimum_votes}
        return {'items': sort_items(items, cat)[:100], 'total': len(items),
                'sortBy': cat['sortBy'], 'minVotes': cat['minVotes'],
                'missing': missing_sort_data(items, cat), 'draft': draft is not None}

    def refresh_catalog(self, config, cat):
        source = ExtSource(config) if config['source'] == 'ext' else TorznabSource(config)
        previous = self.snapshot(cat, config)
        # Keep a local history, since new pages eventually push older releases out of the scan window.
        releases = dict(previous.get('releases', {}))
        seen = set()
        scanned, warnings = 0, []
        complete = False
        for page in range(config['maxPages']):
            self.progress = f'{cat["name"]}: pagina {page + 1}'
            items, total, raw_count, page_size = source.page(cat, page)
            scanned += raw_count
            fresh = [x for x in items if x['id'] not in seen]
            if items and not fresh:
                warnings.append('La sorgente ripete una pagina: scansione interrotta, copertura incompleta.')
                break
            for position, release in enumerate(fresh):
                release['sourceRank'] = page * page_size + position
                seen.add(release['id'])
                if qualifies(release, cat):
                    releases[release['id']] = release
                else:
                    # A release seen again with zero seeders must not satisfy a min-seeders filter.
                    releases.pop(release['id'], None)
            if not raw_count or (total is not None and (page + 1) * page_size >= total) or (total is None and raw_count < page_size):
                complete = True
                break
            if self.stopping.wait(.4):
                return
        if not complete and not warnings:
            warnings.append('Limite pagine raggiunto. Aumentalo per cercare più indietro; lo storico locale rimane disponibile.')
        metadata = Metadata(config, self.store, include_reviews=any(r['field'] == 'reviews' for r in cat.get('sortBy', DEFAULT_SORT)))
        groups, unresolved = {}, {}
        ordered = sorted(releases.values(), key=lambda r: (-r['published'], r.get('sourceRank', 10**12), r['id']))
        for i, release in enumerate(ordered):
            if self.stopping.is_set():
                return
            self.progress = f'{cat["name"]}: metadati {i + 1}/{len(ordered)}'
            meta = metadata.resolve(release, cat['type'])
            if not meta:
                key, title, year = identity(release, cat['type'])
                unresolved[key] = {'key': key, 'title': title, 'year': year, 'release': release['title']}
                continue
            imdb = meta['id']
            if imdb not in groups:
                groups[imdb] = {'meta': meta, 'published': release['published'], 'release': release['title'],
                                'url': release.get('url', ''), 'resolutions': [], 'releaseCount': 0,
                                'sourceRank': release.get('sourceRank', 10**12), 'datePrecision': release.get('datePrecision', 'instant')}
            item = groups[imdb]
            item['releaseCount'] += 1
            item['maxSeeders'] = max(item.get('maxSeeders', 0), release.get('seeders', 0))
            quality = resolution(release['title'])
            if quality not in item['resolutions']:
                item['resolutions'].append(quality)
        state = {'fingerprint': fingerprint(config, cat), 'releases': releases,
                 'items': sorted(groups.values(), key=lambda x: (-x['published'], x['sourceRank'], x['meta']['id'])),
                 'updated': int(time.time()), 'scanned': scanned, 'archivedReleases': len(releases),
                 'unresolved': list(unresolved.values()), 'warnings': warnings, 'complete': complete, 'error': ''}
        with self.lock:
            current = self.config()
            current_cat = next((x for x in current['catalogs'] if x['id'] == cat['id']), None)
            if current_cat and fingerprint(self.catalog_config(current, current_cat), current_cat) == state['fingerprint']:
                self.store.put('catalog:' + cat['id'], state)

    def refresh(self):
        with self.lock:
            if self.running:
                return
            self.running = True
        try:
            config = self.config()
            for cat in config['catalogs']:
                try:
                    if not config['tmdbKey']:
                        raise ProviderError('Configura la chiave TMDB per iniziare.')
                    self.refresh_catalog(self.catalog_config(config, cat), cat)
                except Exception as exc:
                    error = str(exc) if isinstance(exc, ProviderError) else 'Errore interno durante l’aggiornamento. Verifica formato e disponibilità della sorgente.'
                    with self.lock:
                        state = self.snapshot(cat, config)
                        state.update(fingerprint=fingerprint(self.catalog_config(config, cat), cat), error=error, attempted=int(time.time()))
                        self.store.put('catalog:' + cat['id'], state)
        finally:
            self.progress = ''
            self.running = False

    def loop(self):
        while not self.stopping.is_set():
            self.wake.clear()
            self.refresh()
            self.wake.wait(self.config()['refreshMinutes'] * 60)

    def start(self):
        thread = threading.Thread(target=self.loop, daemon=True)
        thread.start()
        return thread
