"""Validated, encrypted integrations and Stremio federation."""
import copy
import os
import re
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit, urlencode

from cryptography.fernet import Fernet
from providers import fetch_json, ProviderError

STREAM_DEFAULTS = {
    'language': {'required': ['ITA', 'ITALIAN'], 'preferred': ['MULTI', 'DTS ITA', 'AC3 ITA'], 'blocked': []},
    'quality': {'resolutions': ['2160p', '1080p', '720p'], 'types': ['WEB-DL', 'WEBRIP', 'BLURAY'], 'blocked': ['CAM', 'TS', 'TELESYNC', 'SCR']},
    'limits': {'minSeeders': 1, 'minSizeGb': 0, 'maxSizeGb': 40},
    'sorting': ['language', 'quality', 'seeders', 'size'], 'availability': 'show-all', 'maxResults': 10,
}
DEFAULTS = {'sources': [], 'addons': [], 'stream': STREAM_DEFAULTS, 'allDebridKey': '', 'directExt': True}


def valid_url(value, manifest=False):
    if not isinstance(value, str) or len(value) > 8192:
        raise ValueError('URL non valido.')
    value = value.strip().rstrip('/')
    u = urlsplit(value)
    if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password or u.fragment or u.query:
        raise ValueError('Usa un URL HTTP/HTTPS senza credenziali, query o frammenti.')
    if manifest and not u.path.endswith('/manifest.json'):
        raise ValueError('Inserisci il manifest completo, terminante con /manifest.json.')
    return value


def words(value):
    if not isinstance(value, list) or len(value) > 50 or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in value):
        raise ValueError('Usa al massimo 50 parole o frasi, di massimo 100 caratteri.')
    return list(dict.fromkeys(x.strip() for x in value))


def validate(data, old):
    if not isinstance(data, dict):
        raise ValueError('Integrazioni non valide.')
    result = copy.deepcopy(DEFAULTS)
    result['directExt'] = bool(data.get('directExt', True))
    for group, limit in [('sources', 30), ('addons', 20)]:
        entries = data.get(group, [])
        if not isinstance(entries, list) or len(entries) > limit:
            raise ValueError(f'Troppi elementi in {group}.')
        ids = set()
        for item in entries:
            if not isinstance(item, dict) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,48}', str(item.get('id', ''))) or item['id'] in ids:
                raise ValueError('Identificatore mancante o duplicato.')
            ids.add(item['id'])
            name = item.get('name', '')
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                raise ValueError('Inserisci un nome di massimo 100 caratteri.')
            entry = {'id': item['id'], 'name': name.strip(), 'url': valid_url(item.get('url', ''), group == 'addons'), 'enabled': bool(item.get('enabled', True))}
            previous = next((x for x in old.get(group, []) if x['id'] == entry['id']), {})
            if group == 'sources':
                entry['kind'] = item.get('kind', 'torznab')
                if entry['kind'] not in ('torznab', 'prowlarr'):
                    raise ValueError('Scegli Torznab oppure Prowlarr.')
                key = item.get('apiKey') or previous.get('apiKey', '')
                if not isinstance(key, str) or len(key) > 4096:
                    raise ValueError('Chiave API non valida.')
                entry['apiKey'] = '' if item.get('clearKey') else key
                indexers = item.get('indexers', [])
                if not isinstance(indexers, list) or len(indexers) > 100 or any(type(n) is not int or n < 1 for n in indexers):
                    raise ValueError('ID indexer Prowlarr non validi.')
                entry['indexers'] = indexers
            else:
                entry.update(metadata=bool(item.get('metadata', True)), streams=bool(item.get('streams', False)))
                catalogs = item.get('catalogs', [])
                if not isinstance(catalogs, list) or len(catalogs) > 100:
                    raise ValueError('Selezione cataloghi non valida.')
                entry['catalogs'] = []
                for cat in catalogs:
                    if not isinstance(cat, dict) or cat.get('type') not in ('movie', 'series') or not isinstance(cat.get('id'), str) or not 1 <= len(cat['id']) <= 200:
                        raise ValueError('Catalogo esterno non valido.')
                    # Preserve declared extra requirements for Stremio, not arbitrary fields.
                    entry['catalogs'].append({'id': cat['id'], 'type': cat['type'], 'name': str(cat.get('name', cat['id']))[:100],
                                              'extra': cat.get('extra', []) if isinstance(cat.get('extra', []), list) else []})
            result[group].append(entry)
    supplied = data.get('stream', {})
    if not isinstance(supplied, dict):
        raise ValueError('Filtri release non validi.')
    for section in ('language', 'quality', 'limits'):
        if not isinstance(supplied.get(section, {}), dict):
            raise ValueError('Filtri release non validi.')
    for section in ('language', 'quality'):
        for key in STREAM_DEFAULTS[section]:
            result['stream'][section][key] = words(supplied.get(section, {}).get(key, STREAM_DEFAULTS[section][key]))
    for key in STREAM_DEFAULTS['limits']:
        value = supplied.get('limits', {}).get(key, STREAM_DEFAULTS['limits'][key])
        if type(value) not in (int, float) or not 0 <= value <= 100000:
            raise ValueError('Limiti numerici non validi.')
        result['stream']['limits'][key] = value
    limits = result['stream']['limits']
    if limits['maxSizeGb'] and limits['maxSizeGb'] < limits['minSizeGb']:
        raise ValueError('La dimensione massima deve essere maggiore della minima.')
    sorting = supplied.get('sorting', STREAM_DEFAULTS['sorting'])
    if not isinstance(sorting, list) or not sorting or len(sorting) != len(set(sorting)) or not set(sorting) <= {'language', 'quality', 'seeders', 'size'}:
        raise ValueError('Ordinamento release non valido.')
    result['stream']['sorting'] = sorting
    availability = supplied.get('availability', 'show-all')
    if availability not in ('show-all', 'show-ready-only', 'hide-pending'):
        raise ValueError('Disponibilità non valida.')
    result['stream']['availability'] = availability
    maximum = supplied.get('maxResults', 10)
    if type(maximum) is not int or not 1 <= maximum <= 50:
        raise ValueError('Massimo risultati: da 1 a 50.')
    result['stream']['maxResults'] = maximum
    key = data.get('allDebridKey') or old.get('allDebridKey', '')
    if not isinstance(key, str) or len(key) > 4096:
        raise ValueError('Chiave AllDebrid non valida.')
    result['allDebridKey'] = '' if data.get('clearAllDebrid') else key
    return result


class Integrations:
    def __init__(self, store, directory):
        import json
        self.store, self.lock = store, threading.RLock()
        path = Path(directory) / 'integrations.key'
        try:
            with path.open('xb') as f:
                os.chmod(path, 0o600)
                f.write(Fernet.generate_key())
        except FileExistsError:
            pass
        self.cipher = Fernet(path.read_bytes())

    def config(self):
        import json
        encrypted = self.store.get('integrations')
        return json.loads(self.cipher.decrypt(encrypted.encode())) if encrypted else copy.deepcopy(DEFAULTS)

    def public(self):
        config = self.config()
        config['allDebridConfigured'] = bool(config['allDebridKey'])
        config['allDebridKey'] = ''
        for s in config['sources']:
            s['keyConfigured'] = bool(s['apiKey'])
            s['apiKey'] = ''
        return config

    def save(self, data):
        import json
        with self.lock:
            config = validate(data, self.config())
            self.store.put('integrations', self.cipher.encrypt(json.dumps(config).encode()).decode())

    def discover(self, ident):
        item = next((a for a in self.config()['addons'] if a['id'] == ident), None)
        if not item:
            raise ValueError('Addon non trovato. Salva prima la connessione.')
        manifest = fetch_json(item['url'], timeout=15)
        if str(manifest.get('id', '')).startswith('io.aioniknitro'):
            raise ValueError('Non puoi collegare AIOniknitro a se stesso.')
        return {'name': manifest.get('name', item['name']), 'catalogs': [c for c in manifest.get('catalogs', []) if c.get('type') in ('movie', 'series')], 'resources': manifest.get('resources', [])}

    def indexers(self, ident):
        source = next((s for s in self.config()['sources'] if s['id'] == ident and s['kind'] == 'prowlarr'), None)
        if not source:
            raise ValueError('Connessione Prowlarr non trovata.')
        values = fetch_json(source['url'] + '/api/v1/indexer', headers={'X-Api-Key': source['apiKey']}, timeout=15)
        return [{'id': x['id'], 'name': x['name'], 'enabled': x.get('enable', False)} for x in values if x.get('protocol') == 'torrent']

    def resource(self, addon, resource, kind, ident):
        base = addon['url'][:-len('/manifest.json')]
        path = f'/{resource}/{quote(kind, safe="")}/{quote(ident, safe="")}'
        return fetch_json(base + path + '.json', timeout=15)

    def metadata(self, kind, ident):
        for addon in self.config()['addons']:
            if addon['enabled'] and addon['metadata']:
                try:
                    meta = self.resource(addon, 'meta', kind, ident).get('meta')
                    if isinstance(meta, dict) and meta.get('name'):
                        return meta
                except ProviderError:
                    continue
        if re.fullmatch(r'tt\d{5,10}', ident):
            return fetch_json(f'https://v3-cinemeta.strem.io/meta/{kind}/{ident}.json', timeout=12).get('meta')
        return None

    def test_debrid(self):
        key = self.config()['allDebridKey']
        if not key:
            raise ValueError('Salva prima una chiave AllDebrid.')
        response = fetch_json('https://api.alldebrid.com/v4/user', headers={'Authorization': 'Bearer ' + key}, timeout=12)
        if response.get('status') != 'success':
            raise ValueError('AllDebrid ha rifiutato la chiave.')
        return {'ok': True, 'message': 'AllDebrid connesso correttamente.'}
