import copy
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import DEFAULT, Store, parse_title, qualifies, resolution, validate_config
from providers import Metadata, ProviderError, parse_ext, parse_torznab
from server import make_handler
from service import Service


def release(title, date=100, ident=None, kind='movie'):
    return {'id': ident or title, 'title': title, 'type': kind, 'published': date, 'seeders': 5, 'url': 'https://ext.to/example/'}


class Filtering(unittest.TestCase):
    def test_keywords_category_and_quality(self):
        cat = copy.deepcopy(DEFAULT['catalogs'][0])
        self.assertTrue(qualifies(release('Film.2026.ITA.1080p'), cat))
        self.assertTrue(qualifies(release('Film_2026_ITA_4K'), cat))
        for title in ['Film 2026 DIGITAL 1080p', 'Film 2025 ITA 1080p', 'Film 2026 ITA 720p', 'Film 2026 ITA 1080i']:
            self.assertFalse(qualifies(release(title), cat))
        self.assertFalse(qualifies(release('Show 2026 ITA 1080p', kind='series'), cat))
        self.assertFalse(qualifies(release('Film 2026 ITA 1080p', date=0), cat))
        cat.update(anyKeywords=['WEB-DL', 'BluRay'], excludeKeywords=['CAM'])
        self.assertTrue(qualifies(release('Film 2026 ITA 1080p WEB.DL'), cat))
        self.assertFalse(qualifies(release('Film 2026 ITA 1080p WEB-DL CAM'), cat))
        self.assertFalse(qualifies(release('Film 2026 ITA 1080p HDTV'), cat))

    def test_title_parser(self):
        self.assertEqual(parse_title('[Group] Il.Film.2026.ITA.2160p.WEB-DL', 'movie'), ('Il Film', '2026'))
        self.assertEqual(parse_title('Show.Name.S02E03.ITA.1080p', 'series'), ('Show Name', ''))
        self.assertEqual(parse_title('1917.2019.ITA.1080p', 'movie'), ('1917', '2019'))

    def test_validation_preserves_secrets(self):
        old = copy.deepcopy(DEFAULT)
        old['tmdbKey'] = 'private'
        self.assertEqual(validate_config(DEFAULT, old)['tmdbKey'], 'private')
        data = copy.deepcopy(DEFAULT)
        data['catalogs'][0]['resolutions'] = []
        with self.assertRaises(ValueError): validate_config(data, old)
        data = copy.deepcopy(DEFAULT)
        data['publicUrl'] = 'javascript:alert(1)'
        with self.assertRaises(ValueError): validate_config(data, old)


class Parsing(unittest.TestCase):
    def test_ext_real_date_format_and_thousands(self):
        html = '''<table class="search-table"><tr><td><a class="torrent-title-link" href="/x/">Film 2026 ITA 1080p</a></td><td>1 GB</td><td></td><td><span title="20 November 2026">22 minutes ago</span></td><td>Seeds 8</td></tr></table><p>1 – 100 from 2\u00a0345</p>'''
        rows,total,count = parse_ext(html,'https://ext.to','movie')
        self.assertEqual(total,2345)
        self.assertEqual(rows[0]['datePrecision'],'day')
        self.assertEqual(rows[0]['published'],1795132800)

    def test_ext_fixture_and_dates(self):
        html = '''<html><table class="search-table"><tbody><tr><td><a class="torrent-title-link" href="/example/">Film 2026 ITA 2160p</a><div class="related-posted"><a href="/movies/">Movies</a></div></td><td>4 GB</td><td>video</td><td><span title="2026-11-19 12:30:00">1 day</span></td><td>42</td></tr></tbody></table><p>1 - 100 from 321</p></html>'''
        items, total, count = parse_ext(html, 'https://ext.to', 'movie')
        self.assertEqual((total, count), (321, 1))
        self.assertEqual(items[0]['type'], 'movie')
        self.assertEqual(items[0]['seeders'], 42)
        self.assertGreater(items[0]['published'], 0)
        with self.assertRaises(ProviderError): parse_ext(html.replace('2026-11-19 12:30:00', 'yesterday'), 'https://ext.to', 'movie')
        with self.assertRaises(ProviderError): parse_ext('<html>Just a moment...</html>', 'https://ext.to', 'movie')

    def test_torznab_categories_imdb_and_total(self):
        xml = '''<rss xmlns:torznab="http://torznab.com/schemas/2015/feed" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/"><channel><newznab:response offset="0" total="150"/><item><title>Film 2026 ITA 1080p</title><guid>one</guid><pubDate>Thu, 19 Nov 2026 10:00:00 GMT</pubDate><torznab:attr name="category" value="2040"/><torznab:attr name="imdb" value="12345"/><torznab:attr name="seeders" value="15"/></item></channel></rss>'''
        items, total = parse_torznab(xml)
        self.assertEqual(total, 150)
        self.assertEqual(items[0]['imdb'], 'tt0012345')
        self.assertEqual(items[0]['type'], 'movie')
        with self.assertRaises(ProviderError): parse_torznab('<error code="100"/>')


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'test.sqlite')
        self.service = Service(self.store)
        self.config = self.service.config()
        self.config['source'] = 'ext'
        self.config['tmdbKey'] = 'secret-tmdb'
        self.config['maxPages'] = 3
        self.service.save(self.config)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def meta(self, obj, kind):
        name = obj['title'].split()[0]
        return {'id': {'Alpha':'tt0000001', 'Beta':'tt0000002', 'Gamma':'tt0000003'}[name], 'name': name, 'type': kind, 'poster':'https://image.tmdb.org/t/p/w500/example.jpg'}

    def populate(self):
        pages = [([release('Alpha 2026 ITA 1080p', 100), release('Beta 2026 ITA 2160p', 200)], 4, 2, 2),
                 ([release('Alpha 2026 ITA 2160p', 300), release('Beta 2026 ENG 2160p', 500)], 4, 2, 2)]
        with patch('service.ExtSource.page', side_effect=pages) as getpage, patch('service.Metadata.resolve', side_effect=self.meta):
            self.service.refresh()
            self.assertEqual(getpage.call_count, 2)

    def test_dedup_and_latest_qualifying_release(self):
        self.populate()
        result = self.service.catalog('movie', 'film-2026')
        self.assertEqual([x['name'] for x in result['metas']], ['Alpha', 'Beta'])
        state = self.service.snapshot(self.config['catalogs'][0])
        self.assertEqual(state['items'][0]['published'], 300)
        self.assertEqual(state['items'][0]['releaseCount'], 2)
        self.assertEqual(set(state['items'][0]['resolutions']), {'1080p','2160p'})
        self.assertTrue(state['complete'])

    def test_failure_retains_previous_snapshot(self):
        self.populate()
        with patch('service.ExtSource.page', side_effect=ProviderError('Offline')):
            self.service.refresh()
        self.assertEqual(len(self.service.catalog('movie', 'film-2026')['metas']), 2)
        self.assertEqual(self.service.status()['catalogs'][0]['error'], 'Offline')

    def test_same_day_keeps_source_chronology(self):
        rows = [release('Beta 2026 ITA 1080p', 100), release('Alpha 2026 ITA 2160p', 100)]
        with patch('service.ExtSource.page', return_value=(rows,2,2,100)), patch('service.Metadata.resolve',side_effect=self.meta):
            self.service.refresh()
        self.assertEqual([x['name'] for x in self.service.catalog('movie','film-2026')['metas']],['Beta','Alpha'])

    def test_changed_filters_hide_old_snapshot(self):
        self.populate()
        config = self.service.config()
        config['catalogs'][0]['allKeywords'] = ['2025']
        self.service.save(config)
        self.assertEqual(self.service.catalog('movie', 'film-2026')['metas'], [])

    def test_repeated_page_is_marked_incomplete(self):
        item = release('Alpha 2026 ITA 1080p')
        with patch('service.ExtSource.page', return_value=([item], 100, 1, 1)), patch('service.Metadata.resolve', side_effect=self.meta):
            self.service.refresh()
        state = self.service.status()['catalogs'][0]
        self.assertFalse(state['complete'])
        self.assertTrue(state['warnings'])

    def test_http_manifest_auth_and_pagination(self):
        self.populate()
        server = ThreadingHTTPServer(('127.0.0.1',0), make_handler(self.service,'test-password-at-least-16'))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:' + str(server.server_port)
        try:
            with self.assertRaises(HTTPError) as err: urlopen(base + '/api/config')
            self.assertEqual(err.exception.code, 401)
            err.exception.close()
            req = Request(base + '/api/config', headers={'Authorization':'Bearer test-password-at-least-16'})
            cfg = json.load(urlopen(req))
            self.assertEqual(cfg['tmdbKey'], '')
            self.assertTrue(cfg['tmdbKeyConfigured'])
            addon = base + cfg['addonPath'].removesuffix('/manifest.json')
            response = urlopen(addon + '/manifest.json')
            self.assertEqual(response.headers['Access-Control-Allow-Origin'], '*')
            manifest = json.load(response)
            self.assertEqual(manifest['resources'], ['catalog'])
            result = json.load(urlopen(addon + '/catalog/movie/film-2026/skip=1.json'))
            self.assertEqual([x['name'] for x in result['metas']], ['Beta'])
            result = json.load(urlopen(addon + '/catalog/movie/film-2026/search=Alpha.json'))
            self.assertEqual([x['name'] for x in result['metas']], ['Alpha'])
            with self.assertRaises(HTTPError) as missing: urlopen(base + '/addon/wrong/manifest.json')
            missing.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_tmdb_ambiguous_title_requires_override(self):
        metadata = Metadata(self.config, self.store)
        found = {'results':[{'id':1,'title':'Alpha','release_date':'2026-02-01'}, {'id':2,'title':'Alpha','release_date':'2026-06-01'}]}
        with patch.object(metadata, 'api', return_value=found):
            self.assertIsNone(metadata.resolve(release('Alpha 2026 ITA 1080p'), 'movie'))
        self.config['overrides'] = {'movie|alpha|2026':'movie:1'}
        metadata = Metadata(self.config, self.store)
        with patch.object(metadata, 'api', return_value={'id':1,'title':'Alpha','imdb_id':'tt0000001','release_date':'2026-02-01'}):
            self.assertEqual(metadata.resolve(release('Alpha 2026 ITA 1080p'),'movie')['id'], 'tt0000001')


if __name__ == '__main__':
    unittest.main()
