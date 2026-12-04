"""Read-only EXT/Torznab providers and TMDB metadata. Never downloads torrents."""
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from core import EXT_CATEGORIES, ext_category, normalized, parse_title, stamp


class ProviderError(Exception):
    pass


def request(url, headers=None, body=None, timeout=30):
    req = Request(url, data=None if body is None else json.dumps(body).encode(), headers={
        'User-Agent': 'ExtCatalog/1.0', **({'Content-Type': 'application/json'} if body is not None else {}), **(headers or {})})
    try:
        with urlopen(req, timeout=timeout) as response:
            data = response.read(12_000_001)
            if len(data) > 12_000_000:
                raise ProviderError('Risposta sorgente troppo grande.')
            return data
    except HTTPError as exc:
        raise ProviderError(f'La sorgente ha risposto HTTP {exc.code}.') from None
    except (URLError, TimeoutError, OSError):
        raise ProviderError('Sorgente non raggiungibile o timeout. Controlla URL e rete.') from None


def fetch_json(url, **kwargs):
    try:
        return json.loads(request(url, **kwargs))
    except (ValueError, UnicodeError):
        raise ProviderError('La sorgente non ha restituito JSON valido.') from None


class Element:
    def __init__(self, tag='', attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def text(self):
        return ''.join(c if isinstance(c, str) else c.text() for c in self.children)

    def find(self, tag=None, cls=None):
        result = []
        for child in self.children:
            if isinstance(child, Element):
                if (tag is None or child.tag == tag) and (cls is None or cls in child.attrs.get('class', '').split()):
                    result.append(child)
                result.extend(child.find(tag, cls))
        return result


class Tree(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.stack = [self.root]
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        item = Element(tag, attrs)
        self.stack[-1].children.append(item)
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
            self.stack.append(item)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def row_ext_category(row, base):
    for link in row.find('a'):
        url = urlsplit(urljoin(base, link.attrs.get('href', '')))
        if url.netloc != urlsplit(base).netloc:
            continue
        section = url.path.strip('/').split('/')[0]
        if section in EXT_CATEGORIES and section != 'all':
            return section
        if url.path.rstrip('/') == '/browse':
            category_id = parse_qs(url.query).get('cat', [''])[0]
            for name, value in EXT_CATEGORIES.items():
                if value is not None and category_id == str(value):
                    return name
    return None


def parse_size(text):
    match = re.search(r'([\d.,]+)\s*(KiB|MiB|GiB|TiB|KB|MB|GB|TB)\b', text, re.I)
    if not match:
        return 0
    unit = match[2].upper()
    return int(float(match[1].replace(',', '.')) * (1024 if 'I' in unit else 1000) ** ('KMGT'.index(unit[0]) + 1))


def parse_ext(html, base, kind, category=None):
    category = category or ('movies' if kind == 'movie' else 'tv')
    root = Tree(html).root
    tables = root.find('table', 'search-table')
    if not tables:
        if re.search(r'no (?:torrents|results) found|nothing found|0\s*-\s*0\s*from\s*0', root.text(), re.I):
            return [], None, 0
        raise ProviderError('EXT: pagina non riconosciuta (Cloudflare o HTML cambiato). Nessun dato precedente è stato cancellato.')
    result, rows = [], 0
    for row in tables[0].find('tr'):
        links = row.find('a', 'torrent-title-link')
        if not links:
            continue
        rows += 1
        cells = [c for c in row.children if isinstance(c, Element) and c.tag == 'td']
        if len(cells) < 5:
            raise ProviderError('EXT: colonne della tabella non riconosciute.')
        dates = [n.attrs.get('title', '') for n in cells[3].find() if n.attrs.get('title')]
        published = next((stamp(v) for v in dates if stamp(v)), 0)
        if not published:
            raise ProviderError('EXT: formato data non riconosciuto; impossibile garantire l’ordine cronologico.')
        title = links[0].text().strip()
        url = urljoin(base, links[0].attrs.get('href', ''))
        seedtext = re.sub(r'[^\d]', '', cells[4].text())
        # ALL must not relabel music, software or unidentified rows as films.
        section = row_ext_category(row, base) or (category if category != 'all' else None)
        rowkind = {'movies': 'movie', 'tv': 'series', 'anime': kind}.get(section)
        result.append({'id': url, 'title': title, 'type': rowkind, 'published': published,
                       'extCategory': section,
                       'seeders': int(seedtext or 0), 'url': url,
                       'size': parse_size(cells[2].text()),
                       'datePrecision': 'day' if any(re.fullmatch(r'\d{1,2} \w+ \d{4}', v) for v in dates) else 'instant'})
    count_pattern = r'(\d{1,3}(?:[,.\u00a0\u202f ]\d{3})+|\d+)'
    match = re.search(r'\bfrom\s+' + count_pattern, root.text(), re.I)
    total = int(re.sub(r'\D', '', match[1])) if match else None
    if total is not None and total < rows:
        total = None
    return result, total, rows


class ExtSource:
    def __init__(self, config):
        self.config = config
        self.use_solver = False
        self.session_ready = False

    def page(self, catalog, page):
        category = ext_category(catalog)
        params = {'q': catalog['query'], 'sort': 'age', 'order': 'desc', 'page_size': 100, 'page': page + 1}
        if EXT_CATEGORIES[category] is not None:
            params['cat'] = EXT_CATEGORIES[category]
        query = urlencode(params)
        url = self.config['extUrl'] + '/browse/?' + query
        html = self.html(url)
        items, total, count = parse_ext(html, self.config['extUrl'], catalog['type'], category)
        return items, total, count, 100

    def html(self, url):
        html = None
        if not self.use_solver:
            try:
                html = request(url).decode('utf-8', 'replace')
                if 'Just a moment...' in html or 'cf-chl-' in html:
                    html = None
            except ProviderError:
                if not self.config['solverUrl']:
                    raise
            if html is None:
                self.use_solver = True
        if html is None:
            if not self.config['solverUrl']:
                raise ProviderError('EXT richiede una sessione browser. Configura FlareSolverr oppure un endpoint Torznab EXT funzionante.')
            session = self.config.get('solverSession', '')
            if session and not self.session_ready:
                sessions = fetch_json(self.config['solverUrl'], body={'cmd': 'sessions.list'})
                if sessions.get('status') != 'ok':
                    raise ProviderError('FlareSolverr: impossibile leggere le sessioni.')
                if session not in sessions.get('sessions', []):
                    created = fetch_json(self.config['solverUrl'], body={'cmd': 'sessions.create', 'session': session}, timeout=70)
                    if created.get('status') != 'ok':
                        raise ProviderError('FlareSolverr: impossibile creare la sessione dedicata.')
                self.session_ready = True
            payload = {'cmd': 'request.get', 'url': url, 'maxTimeout': 60000}
            if session:
                payload['session'] = session
            data = fetch_json(self.config['solverUrl'], body=payload, timeout=70)
            if data.get('status') != 'ok' or data.get('solution', {}).get('status') != 200:
                raise ProviderError('FlareSolverr non ha ottenuto la pagina EXT. Controlla i log del connettore; il challenge può non essere risolvibile.')
            html = data.get('solution', {}).get('response', '')
        return html


def parse_torznab(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ProviderError('Torznab: XML non valido.') from None
    if root.tag == 'error':
        raise ProviderError('Torznab ha rifiutato la ricerca. Controlla API key e indexer.')
    if root.tag != 'rss':
        raise ProviderError('Torznab: risposta RSS attesa.')
    items = []
    total = None
    for el in root.iter():
        if el.tag.rsplit('}', 1)[-1] == 'response' and el.get('total'):
            total = int(el.get('total'))
    for el in root.findall('./channel/item'):
        attrs = {}
        cats = [x.text or '' for x in el.findall('category')]
        for child in el:
            if child.tag.rsplit('}', 1)[-1] == 'attr':
                attrs[child.get('name')] = child.get('value')
                if child.get('name') == 'category':
                    cats.append(child.get('value', ''))
        kind = 'movie' if any(x.isdigit() and 2000 <= int(x) < 3000 for x in cats) else 'series' if any(x.isdigit() and 5000 <= int(x) < 6000 for x in cats) else None
        title = el.findtext('title', '')
        imdb = attrs.get('imdb', attrs.get('imdbid', ''))
        if imdb.isdigit():
            imdb = 'tt' + imdb.zfill(7)
        published = stamp(el.findtext('pubDate', ''))
        if not published:
            raise ProviderError('Torznab: release senza data valida. Ordinamento non affidabile.')
        items.append({'id': el.findtext('guid') or hashlib.sha256(title.encode()).hexdigest(), 'title': title,
                      'type': kind, 'published': published, 'seeders': int(attrs.get('seeders', '0')),
                      'imdb': imdb if re.fullmatch(r'tt\d{7,10}', imdb) else '',
                      'url': el.findtext('comments', '')})
    return items, total


class TorznabSource:
    def __init__(self, config):
        self.config = config
        self.limit = None

    def page(self, catalog, page):
        if not self.config['torznabUrl']:
            raise ProviderError('Inserisci l’endpoint Torznab del solo indexer EXT.')
        params = {'apikey': self.config['torznabKey']}
        base = self.config['torznabUrl']
        if self.limit is None:
            try:
                caps = ET.fromstring(request(base + '?' + urlencode({**params, 't': 'caps'})))
                limits = caps.find('limits')
                self.limit = min(100, int(limits.get('max', '100'))) if limits is not None else 100
                self.limit = max(1, self.limit)
            except (ValueError, ET.ParseError):
                raise ProviderError('Torznab: capabilities non valide.') from None
        params.update(t='search', q=catalog['query'], cat=2000 if catalog['type'] == 'movie' else 5000,
                      offset=page * self.limit, limit=self.limit, extended=1)
        items, total = parse_torznab(request(base + '?' + urlencode(params), timeout=75))
        return items, total, len(items), self.limit


def identity(release, kind):
    title, year = parse_title(release['title'], kind)
    return f'{kind}|{normalized(title)}|{year}', title, year


class Metadata:
    def __init__(self, config, store, include_reviews=False):
        self.config, self.store = config, store
        self.include_reviews = include_reviews

    def details(self, ident, kind):
        media = 'movie' if kind == 'movie' else 'tv'
        key = f'details:v2:{media}:{ident}:{self.config["language"]}:{int(self.include_reviews)}'
        cached = self.store.get(key)
        if cached and cached['expires'] > time.time():
            return cached['value']
        append = 'external_ids,reviews' if self.include_reviews else 'external_ids'
        data = self.api(f'{media}/{ident}', append_to_response=append)
        imdb = data.get('imdb_id') or data.get('external_ids', {}).get('imdb_id')
        if not imdb or not re.fullmatch(r'tt\d{7,10}', imdb):
            return None
        release_date = data.get('release_date') or data.get('first_air_date') or ''
        result = {'id': imdb, 'type': kind, 'name': data.get('title') or data.get('name'),
                  'posterShape': 'poster', 'description': data.get('overview', ''),
                  'releaseInfo': release_date[:4], 'tmdbId': ident,
                  '_ranking': {'released': stamp(release_date) if release_date else None,
                               'releaseDate': release_date, 'rating': data.get('vote_average'),
                               'votes': data.get('vote_count'), 'popularity': data.get('popularity'),
                               'reviews': data.get('reviews', {}).get('total_results') if self.include_reviews else None,
                               'reviewsLanguage': self.config['language'], 'fetched': int(time.time())}}
        if data.get('poster_path'):
            result['poster'] = 'https://image.tmdb.org/t/p/w500' + data['poster_path']
        self.store.put(key, {'expires': time.time() + 86400, 'value': result})
        return result

    def api(self, path, **params):
        key = self.config['tmdbKey']
        if not key:
            raise ProviderError('Inserisci la chiave API o il Read Access Token TMDB.')
        headers = {}
        if len(key) > 40:
            headers['Authorization'] = 'Bearer ' + key
        else:
            params['api_key'] = key
        params.setdefault('language', self.config['language'])
        return fetch_json('https://api.themoviedb.org/3/' + path + '?' + urlencode(params), headers=headers)

    def resolve(self, release, kind):
        ident, title, year = identity(release, kind)
        override = self.config['overrides'].get(ident)
        media = 'movie' if kind == 'movie' else 'tv'
        cache_id = hashlib.sha256(json.dumps([ident, release.get('imdb'), override, self.config['language']]).encode()).hexdigest()
        cached = self.store.get('meta:' + cache_id)
        if cached and cached['expires'] > time.time():
            value = cached['value']
            if value and value.get('tmdbId'):
                return self.details(value['tmdbId'], kind) or value
            return value
        result = None
        selected = None
        if override:
            otype, oid = override.split(':')
            if otype != kind:
                return None
            selected = {'id': int(oid)}
        elif release.get('imdb'):
            found = self.api('find/' + release['imdb'], external_source='imdb_id')
            selected = next(iter(found.get(media + '_results', [])), None)
        elif title:
            params = {'query': title, 'include_adult': 'false'}
            if year and kind == 'movie':
                params['year'] = year
            candidates = self.api('search/' + media, **params).get('results', [])
            ranked = []
            for item in candidates:
                names = [item.get(k, '') for k in ('title', 'original_title', 'name', 'original_name')]
                score = max(SequenceMatcher(None, normalized(title), normalized(n)).ratio() for n in names)
                date = item.get('release_date' if kind == 'movie' else 'first_air_date', '')
                if kind == 'movie' and year and date[:4] != year:
                    continue
                if score >= .9:
                    ranked.append((score, item))
            ranked.sort(key=lambda x: x[0], reverse=True)
            # Ambiguous titles require a manual association rather than a wrong poster.
            if ranked and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= .05):
                selected = ranked[0][1]
        if selected:
            result = self.details(selected['id'], kind)
        self.store.put('meta:' + cache_id, {'expires': time.time() + (604800 if result else 3600), 'value': result})
        return result
