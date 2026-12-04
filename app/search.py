"""Bounded torrent searches shared by the panel and Stremio stream resource."""
import base64
import hashlib
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError

from core import normalized, contains, resolution, stamp
from providers import ExtSource, ProviderError, request, parse_ext


def info_hash(value):
    match = re.search(r'(?:urn:btih:|^)([a-fA-F0-9]{40})(?:&|$)', value or '')
    if match:
        return match[1].lower()
    match = re.search(r'urn:btih:([A-Z2-7]{32})(?:&|$)', value or '', re.I)
    if match:
        return base64.b32decode(match[1].upper()).hex()
    return ''


def size_bytes(text):
    m = re.search(r'([\d.,]+)\s*(B|KiB|MiB|GiB|TiB|KB|MB|GB|TB)\b', text, re.I)
    if not m:
        return 0
    unit = m[2].upper()
    return int(float(m[1].replace(',', '.')) * (1024 if 'I' in unit else 1000) ** ('BKMGT'.index(unit[0]) if unit != 'B' else 0))


def parse_results(xml, source):
    try:
        root = ET.fromstring(xml)
        if root.tag != 'rss':
            raise ValueError()
        results = []
        for item in root.findall('./channel/item'):
            attrs = {x.get('name'): x.get('value') for x in item if x.tag.rsplit('}', 1)[-1] == 'attr'}
            enc = item.find('enclosure')
            link = attrs.get('magneturl') or (enc.get('url') if enc is not None else '') or item.findtext('link', '')
            results.append({'title': item.findtext('title', ''), 'size': int(attrs.get('size') or item.findtext('size') or (enc.get('length', '0') if enc is not None else '0')),
                            'seeders': int(attrs.get('seeders') or 0), 'downloadUrl': link,
                            'infoHash': info_hash(attrs.get('infohash', '')) or info_hash(link), 'source': source})
        return results
    except (ET.ParseError, ValueError, TypeError):
        raise ProviderError('Risposta Torznab non valida o ricerca rifiutata.') from None


def has_tag(title, tag):
    # Preserve ext-search multi-word matching, without matching ITA within DIGITAL.
    return bool(normalized(tag)) and set(normalized(tag).split()) <= set(normalized(title).split())


def rank_release(item, settings):
    title = item['title']
    language, quality, limits = (settings[k] for k in ('language', 'quality', 'limits'))
    if any(has_tag(title, x) for x in language['blocked'] + quality['blocked']):
        return None
    for tags in (language['required'], quality['resolutions'], quality['types']):
        if tags and not any(has_tag(title, x) or (x == '2160p' and resolution(title) == '2160p') for x in tags):
            return None
    size = item.get('size', 0) / 1e9
    if item.get('seeders', 0) < limits['minSeeders'] or size < limits['minSizeGb'] or (limits['maxSizeGb'] and size > limits['maxSizeGb']):
        return None
    scores = {'language': sum(has_tag(title, x) for x in language['preferred']),
              'quality': {'2160p': 3, '1080p': 2, '720p': 1}.get(resolution(title), 0),
              'seeders': item.get('seeders', 0), 'size': size}
    return tuple(scores[k] for k in settings['sorting'])


def episode_matches(title, season, episode):
    if season is None:
        return True
    # A season pack needs a file index; never return it as an arbitrary episode.
    return bool(re.search(rf'(?i)\b(?:S0*{int(season)}E0*{int(episode)}|0*{int(season)}x0*{int(episode)})(?!\d)', title))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def torrent_hash(data):
    """Hash the exact bencoded info dictionary, without re-encoding it."""
    if len(data) > 2_000_000 or not data.startswith(b'd'):
        return ''
    def end(pos, depth=0):
        if depth > 80 or pos >= len(data):
            raise ValueError()
        token = data[pos:pos+1]
        if token == b'i':
            stop = data.index(b'e', pos)
            int(data[pos+1:stop])
            return stop + 1
        if token in (b'd', b'l'):
            pos += 1
            while data[pos:pos+1] != b'e':
                pos = end(pos, depth + 1)
            return pos + 1
        colon = data.index(b':', pos)
        length = int(data[pos:colon])
        if length < 0 or colon + 1 + length > len(data):
            raise ValueError()
        return colon + 1 + length
    try:
        pos = 1
        while data[pos:pos+1] != b'e':
            colon = data.index(b':', pos)
            stop = end(pos)
            key = data[colon+1:stop]
            start = stop
            pos = end(start)
            if key == b'info' and data[start:start+1] == b'd':
                return hashlib.sha1(data[start:pos]).hexdigest()
    except (ValueError, IndexError, RecursionError):
        pass
    return ''


def resolve_hash(item, ext=None):
    if item.get('infoHash'):
        return item['infoHash']
    url = item.get('downloadUrl', '')
    if info_hash(url):
        return info_hash(url)
    if item.get('detailUrl') and ext:
        html = ext.html(item['detailUrl'])
        for magnet in re.findall(r'magnet:\?[^\s"<>]+', html):
            if info_hash(unescape(magnet)):
                return info_hash(unescape(magnet))
        return ''
    # Follow a bounded redirect chain, stopping at magnet. Never expose API URLs to clients.
    for _ in range(4):
        if urlsplit(url).scheme not in ('http', 'https'):
            return ''
        try:
            with build_opener(NoRedirect).open(Request(url), timeout=12) as response:
                return torrent_hash(response.read(2_000_001))
        except HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308):
                raise ProviderError('Impossibile risolvere la release.') from None
            url = urljoin(url, exc.headers.get('Location', ''))
            if info_hash(url):
                return info_hash(url)
    return ''


class Search:
    def __init__(self, service, integrations):
        self.service, self.integrations = service, integrations
        self.cache, self.lock = {}, threading.Lock()
        self.slots = threading.BoundedSemaphore(3)

    def endpoints(self, integration):
        endpoints = []
        for source in integration['sources']:
            if not source['enabled']:
                continue
            if source['kind'] == 'torznab':
                endpoints.append(source)
            else:
                try:
                    ids = source['indexers'] or [x['id'] for x in self.integrations.indexers(source['id']) if x['enabled']]
                except ProviderError:
                    # Preserve the remaining independent sources when one Prowlarr is offline.
                    endpoints.append({**source, 'discoveryFailed': True})
                    continue
                for ident in ids[:30]:
                    endpoints.append({**source, 'url': source['url'] + f'/{ident}/api', 'name': source['name'] + f' #{ident}'})
        config = self.service.config()
        if config['source'] == 'torznab' and config['torznabUrl']:
            endpoints.append({'url': config['torznabUrl'], 'apiKey': config['torznabKey'], 'name': 'Sorgente principale'})
        unique = {x['url']: x for x in endpoints}
        return list(unique.values())[:30]

    def torznab(self, source, kind, query, imdb='', season=None, episode=None):
        if source.get('discoveryFailed'):
            raise ProviderError('Prowlarr non raggiungibile.')
        params = {'apikey': source['apiKey'], 't': ('tvsearch' if kind == 'series' else 'movie') if imdb else 'search', 'cat': 5000 if kind == 'series' else 2000, 'limit': 100, 'extended': 1}
        if imdb:
            params['imdbid'] = imdb
        else:
            params['q'] = query
        if season is not None:
            params.update(season=season, ep=episode)
        try:
            results = parse_results(request(source['url'] + '?' + urlencode(params), timeout=20), source['name'])
        except ProviderError:
            if imdb and query:
                return self.torznab(source, kind, query, '', season, episode)
            raise
        if not results and imdb and query:
            return self.torznab(source, kind, query, '', season, episode)
        return results

    def run(self, kind, query, imdb='', season=None, episode=None):
        if kind not in ('movie', 'series') or not isinstance(query, str) or not 1 <= len(query) <= 300:
            raise ValueError('Inserisci una ricerca di massimo 300 caratteri.')
        integration = self.integrations.config()
        settings = integration['stream']
        warnings, results = [], []
        config = self.service.config()
        ext = ExtSource(config)
        try:
            endpoints = self.endpoints(integration)
        except ProviderError:
            endpoints = []
            warnings.append('Prowlarr non raggiungibile: controlla la connessione.')
        def find(source):
            try:
                return self.torznab(source, kind, query, imdb, season, episode), None
            except ProviderError:
                return [], source['name'] + ': ricerca non riuscita.'
        with ThreadPoolExecutor(max_workers=4) as executor:
            for entries, error in executor.map(find, endpoints):
                results.extend(entries)
                if error:
                    warnings.append(error)
        if integration['directExt']:
            try:
                entries, _, _, _ = ext.page({'type': kind, 'query': query, 'extCategory': 'tv' if kind == 'series' else 'movies'}, 0)
                results.extend({**x, 'source': 'EXT.to', 'detailUrl': x['url']} for x in entries)
            except ProviderError:
                warnings.append('EXT.to: ricerca non riuscita. Controlla FlareSolverr.')
        ranked = []
        for item in results:
            score = rank_release(item, settings)
            if score is not None and episode_matches(item['title'], season, episode):
                ranked.append((score, item))
        ranked.sort(key=lambda x: x[0], reverse=True)
        selected, seen = [], set()
        for _, item in ranked[:settings['maxResults'] * 2]:
            try:
                digest = resolve_hash(item, ext)
            except (ProviderError, OSError, ValueError):
                continue
            if not digest or digest in seen:
                continue
            seen.add(digest)
            selected.append({k: item.get(k, 0) for k in ('title', 'size', 'seeders', 'source')} | {'infoHash': digest})
            if len(selected) >= settings['maxResults']:
                break
        if settings['availability'] == 'show-ready-only':
            warnings.append('Solo pronti: i torrent P2P non hanno uno stato debrid verificato e sono esclusi.')
            selected = []
        return {'releases': selected, 'warnings': warnings}

    def streams(self, kind, ident):
        if len(ident) > 250:
            return {'streams': []}
        key = (kind, ident)
        with self.lock:
            cached = self.cache.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1]
        if not self.slots.acquire(blocking=False):
            return {'streams': [], 'cacheMaxAge': 0}
        try:
            season = episode = None
            base = ident
            if kind == 'series':
                match = re.fullmatch(r'(.+):(\d{1,3}):(\d{1,4})', ident)
                if not match:
                    return {'streams': []}
                base, season, episode = match[1], int(match[2]), int(match[3])
            meta = self.integrations.metadata(kind, base)
            if not meta:
                return {'streams': []}
            name = str(meta.get('name', ''))
            year = re.search(r'\b(?:19|20)\d{2}\b', str(meta.get('year') or meta.get('releaseInfo') or ''))
            query = name + (' ' + year[0] if year and kind == 'movie' else '')
            if season is not None:
                query += f' S{season:02d}E{episode:02d}'
            imdb = base if re.fullmatch(r'tt\d{5,10}', base) else str(meta.get('imdb_id') or meta.get('imdbId') or '')
            result = self.run(kind, query, imdb if re.fullmatch(r'tt\d{5,10}', imdb) else '', season, episode)
            streams = []
            for item in result['releases']:
                codec = re.search(r'(?i)\b(?:HEVC|AV1|[HX][ .]?26[45])\b', item['title'])
                audio = re.findall(r'(?i)\b(?:TRUEHD|ATMOS|DTS(?:[ .-]HD)?|DDP?|EAC3|AC3|AAC|FLAC)\b', item['title'])
                bitrate = re.search(r'(?i)\b\d+(?:\.\d+)?\s?(?:MBPS|KBPS)\b', item['title'])
                labels = [resolution(item['title']), codec[0].upper() if codec else '', *list(dict.fromkeys(x.upper() for x in audio))[:2], bitrate[0] if bitrate else '', f"{item['size'] / 1e9:.2f} GB", f"{item['seeders']} seed"]
                streams.append({'name': 'AIOniknitro · ' + ' · '.join(x for x in labels if x),
                                'title': item['title'] + '\n' + item['source'], 'infoHash': item['infoHash'],
                                'behaviorHints': {'bingeGroup': 'aioniknitro-' + base}})
            output = {'streams': streams, 'cacheMaxAge': 60 if streams else 0}
            with self.lock:
                if len(self.cache) >= 200:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = (time.monotonic() + (60 if streams else 5), output)
            return output
        except (ProviderError, ValueError):
            return {'streams': [], 'cacheMaxAge': 0}
        finally:
            self.slots.release()
