"""Filtering, release parsing and persistent storage. Python 3.12+, stdlib only."""
import copy
import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from ranking import DEFAULT_SORT, validate_sort


EXT_CATEGORIES = {'all': None, 'movies': 1, 'tv': 2, 'music': 3, 'games': 4,
                  'apps': 5, 'books': 6, 'anime': 7, 'other': 8}


def ext_category(catalog):
    # Configurations saved before section selection keep their original search.
    return catalog.get('extCategory', 'movies' if catalog['type'] == 'movie' else 'tv')


def normalized(text):
    text = unicodedata.normalize('NFKD', str(text)).casefold()
    return ' '.join(re.findall(r'[^\W_]+', ''.join(c for c in text if not unicodedata.combining(c))))


def contains(title, keyword):
    return f' {normalized(keyword)} ' in f' {normalized(title)} '


def resolution(title):
    title = normalized(title)
    if re.search(r'(?i)(?<!\w)(2160p|4k)(?!\w)', title):
        return '2160p'
    for value in ('1080p', '720p'):
        if re.search(r'(?i)(?<!\w)' + value + r'(?!\w)', title):
            return value
    return None


def qualifies(release, catalog):
    title = release['title']
    return (release.get('type') == catalog['type']
            and ('extCategory' not in release or ext_category(catalog) == 'all'
                 or release['extCategory'] == ext_category(catalog))
            and resolution(title) in catalog['resolutions']
            and all(contains(title, k) for k in catalog['allKeywords'])
            and (not catalog['anyKeywords'] or any(contains(title, k) for k in catalog['anyKeywords']))
            and not any(contains(title, k) for k in catalog['excludeKeywords'])
            and release.get('seeders', 0) >= catalog['minSeeders']
            and release.get('published', 0) > 0)


def parse_title(title, kind):
    text = re.sub(r'^\s*(?:\[[^\]]+\]\s*)+', '', title).replace('.', ' ').replace('_', ' ')
    markers = r'\b(?:19\d{2}|20\d{2}|S\d{1,2}(?:E\d{1,3})?|\d{1,2}x\d{1,3}|2160p|1080p|720p|4K|WEB[ -]?DL|WEBRip|BluRay|BDRip|HDRip|HDTV|ITA|ENG|MULTI|stagione|season)\b'
    match = re.search(markers, text, re.I)
    # A year at the very beginning can be the actual title (e.g. 1917).
    if match and match.start() == 0 and re.fullmatch(r'(19|20)\d{2}', match.group()):
        match = re.search(markers, text[match.end():], re.I)
        end = match.start() + 4 if match else len(text)
    else:
        end = match.start() if match else len(text)
    clean = text[:end].strip(' -([{}])')
    years = re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', text[end:])
    return clean, (years[0] if years else '')


def stamp(value):
    from email.utils import parsedate_to_datetime
    if not value:
        return 0
    for parser in (lambda v: datetime.fromisoformat(v.replace('Z', '+00:00')), parsedate_to_datetime,
                   lambda v: datetime.strptime(v, '%Y-%m-%d %H:%M:%S'),
                   lambda v: datetime.strptime(v, '%d %B %Y'),
                   lambda v: datetime.strptime(v, '%d %b %Y %H:%M')):
        try:
            dt = parser(value.strip())
            return int(dt.replace(tzinfo=dt.tzinfo or timezone.utc).timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
    return 0


DEFAULT = {
    'source': 'ext', 'extUrl': 'https://ext.to', 'solverUrl': 'http://flaresolverr:8191/v1',
    'solverSession': 'ext_catalog',
    'torznabUrl': '', 'torznabKey': '', 'tmdbKey': '', 'publicUrl': '',
    'refreshMinutes': 30, 'maxPages': 100, 'language': 'it-IT', 'overrides': {},
    'catalogs': [{'id': 'film-2026', 'name': 'CATALOGO FILM 2026', 'type': 'movie',
                  'query': '2026 ITA', 'allKeywords': ['2026', 'ITA'], 'anyKeywords': [],
                  'excludeKeywords': [], 'resolutions': ['2160p', '1080p'], 'minSeeders': 0}]
}


def validate_config(data, old):
    if not isinstance(data, dict):
        raise ValueError('Configurazione non valida.')
    out = copy.deepcopy(DEFAULT)
    for key in out:
        if key in data:
            out[key] = copy.deepcopy(data[key])
    for key in ('tmdbKey', 'torznabKey'):
        if out[key] == '':
            out[key] = old.get(key, '')
        if not isinstance(out[key], str) or len(out[key]) > 4096:
            raise ValueError('Chiave API non valida.')
        out[key] = out[key].strip()
    if out['source'] not in ('ext', 'torznab'):
        raise ValueError('Sorgente non valida.')
    if not isinstance(out['solverSession'], str) or not re.fullmatch(r'[a-zA-Z0-9_-]{0,64}', out['solverSession']):
        raise ValueError('Nome sessione FlareSolverr non valido.')
    for key in ('extUrl', 'solverUrl', 'torznabUrl', 'publicUrl'):
        if not isinstance(out[key], str):
            raise ValueError('URL non valido.')
        out[key] = out[key].strip().rstrip('/')
        url = urlsplit(out[key])
        if out[key] and (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment):
            raise ValueError(f'{key}: inserisci un URL HTTP/HTTPS senza credenziali o parametri.')
    for key, low, high in [('refreshMinutes', 5, 1440), ('maxPages', 1, 500)]:
        if type(out[key]) is not int or not low <= out[key] <= high:
            raise ValueError(f'{key}: valore tra {low} e {high}.')
    if out['language'] not in ('it-IT', 'en-US'):
        raise ValueError('Lingua non valida.')
    if not isinstance(out['catalogs'], list) or len(out['catalogs']) > 30:
        raise ValueError('Massimo 30 cataloghi.')
    ids = set()
    for cat in out['catalogs']:
        if not isinstance(cat, dict) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', cat.get('id', '')) or cat['id'] in ids:
            raise ValueError('ID catalogo non valido o duplicato.')
        ids.add(cat['id'])
        if cat.get('type') not in ('movie', 'series') or not isinstance(cat.get('name'), str) or not 1 <= len(cat['name'].strip()) <= 100:
            raise ValueError('Nome o tipo catalogo non valido.')
        cat.setdefault('extCategory', ext_category(cat))
        if not isinstance(cat['extCategory'], str) or cat['extCategory'] not in ('all', 'movies', 'tv'):
            raise ValueError('Sezione EXT non valida: scegli ALL, MOVIES o TV.')
        if not isinstance(cat.get('query'), str) or len(cat['query']) > 200:
            raise ValueError('Ricerca troppo lunga.')
        for key in ('allKeywords', 'anyKeywords', 'excludeKeywords'):
            if not isinstance(cat.get(key), list) or len(cat[key]) > 30 or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in cat[key]):
                raise ValueError('Keyword non valide.')
        if not isinstance(cat.get('resolutions'), list) or not cat['resolutions'] or not set(cat['resolutions']) <= {'2160p', '1080p', '720p'}:
            raise ValueError('Seleziona almeno una risoluzione.')
        if type(cat.get('minSeeders')) is not int or not 0 <= cat['minSeeders'] <= 100000:
            raise ValueError('Seeders non validi.')
        cat.setdefault('sortBy', copy.deepcopy(DEFAULT_SORT))
        validate_sort(cat['sortBy'])
        cat.setdefault('minVotes', 0)
        if type(cat['minVotes']) is not int or not 0 <= cat['minVotes'] <= 1000000:
            raise ValueError('La soglia voti deve essere compresa tra 0 e 1000000.')
    if not isinstance(out['overrides'], dict) or len(out['overrides']) > 2000:
        raise ValueError('Associazioni manuali non valide.')
    for key, val in out['overrides'].items():
        if len(key) > 400 or not re.fullmatch(r'(movie|series):\d+', str(val)):
            raise ValueError('Associazione manuale: usa movie:123 oppure series:123 (ID TMDB).')
    return out


def fingerprint(config, catalog):
    source = {key: config[key] for key in ('source', 'extUrl', 'torznabUrl', 'language', 'overrides')}
    # Keep compatibility with v1 snapshots and do not discard data on a sort change.
    filters = {key: value for key, value in catalog.items() if key not in ('sortBy', 'minVotes')}
    if config['source'] != 'ext' or ext_category(catalog) == ('movies' if catalog['type'] == 'movie' else 'tv'):
        filters.pop('extCategory', None)
    return hashlib.sha256(json.dumps([source, filters], sort_keys=True).encode()).hexdigest()


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.db.commit()

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute('SELECT value FROM kv WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else copy.deepcopy(default)

    def put(self, key, value):
        with self.lock, self.db:
            self.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)', (key, json.dumps(value)))

    def close(self):
        self.db.close()
