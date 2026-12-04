import copy
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import Store, DEFAULT
from integrations import DEFAULTS, Integrations, validate
from search import Search, rank_release, info_hash, episode_matches, parse_results, torrent_hash
from unified import UnifiedService
from server import make_handler


class UnifiedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'DATA_DIR': self.tmp.name})
        self.env.start()
        self.store = Store(Path(self.tmp.name) / 'catalog.sqlite')
        self.service = UnifiedService(self.store)

    def tearDown(self):
        self.store.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_secret_encryption_and_blank_preserves_key(self):
        config = copy.deepcopy(DEFAULTS)
        config['allDebridKey'] = 'private-test-key'
        self.service.integrations.save(config)
        self.assertNotIn('private-test-key', self.store.get('integrations'))
        public = self.service.integrations.public()
        self.assertEqual(public['allDebridKey'], '')
        self.service.integrations.save(public)
        self.assertEqual(self.service.integrations.config()['allDebridKey'], 'private-test-key')
        public['clearAllDebrid'] = True
        self.service.integrations.save(public)
        self.assertEqual(self.service.integrations.config()['allDebridKey'], '')

    def test_filters_and_ordering(self):
        settings = copy.deepcopy(DEFAULTS['stream'])
        release = {'title': 'Movie ITA 1080p WEB-DL', 'size': 2e9, 'seeders': 5}
        self.assertIsNotNone(rank_release(release, settings))
        self.assertIsNone(rank_release({**release, 'title': 'Movie DIGITAL 1080p WEB-DL'}, settings))
        self.assertIsNone(rank_release({**release, 'title': 'Movie ITA CAM 1080p WEB-DL'}, settings))
        self.assertIsNone(rank_release({**release, 'size': 100e9}, settings))
        settings['sorting'] = ['seeders', 'quality']
        self.assertGreater(rank_release(release, settings), rank_release({**release, 'seeders': 2, 'title': 'Movie ITA 2160p WEB-DL'}, settings))

    def test_episode_and_hash_validation(self):
        self.assertTrue(episode_matches('Show S01E02 ITA', 1, 2))
        self.assertFalse(episode_matches('Show S01E020 ITA', 1, 2))
        self.assertFalse(episode_matches('Show S01 Complete', 1, 2))
        self.assertEqual(info_hash('magnet:?xt=urn:btih:' + 'A' * 40), 'a' * 40)
        self.assertEqual(info_hash('magnet:?xt=urn:btih:bad'), '')
        encoded = b'd4:infod4:name4:testee'
        self.assertEqual(torrent_hash(encoded), hashlib.sha1(b'd4:name4:teste').hexdigest())
        self.assertEqual(torrent_hash(b'd4:info9999:x'), '')

    def test_torznab_download_and_direct_magnets(self):
        xml = '<rss xmlns:t="http://torznab.com/schemas/2015/feed"><channel><item><title>A ITA 1080p</title><enclosure url="magnet:?xt=urn:btih:'+'a'*40+'" length="100"/><t:attr name="seeders" value="4"/></item></channel></rss>'
        release = parse_results(xml, 'test')[0]
        self.assertEqual(release['size'], 100)
        self.assertEqual(release['infoHash'], 'a'*40)

    def test_catalog_source_and_old_config_preserved(self):
        config = self.service.public_config()
        config['integrations']['sources'] = [{'id':'p', 'name':'Prowlarr', 'kind':'prowlarr', 'url':'http://prowlarr:9696', 'apiKey':'secret', 'enabled':True, 'indexers':[7]}]
        config['catalogs'][0]['sourceId'] = 'p:7'
        self.service.save(config)
        effective = self.service.catalog_config(self.service.config(), self.service.config()['catalogs'][0])
        self.assertEqual(effective['torznabUrl'], 'http://prowlarr:9696/7/api')
        self.assertEqual(effective['torznabKey'], 'secret')
        self.assertEqual(config['catalogs'][0]['allKeywords'], self.service.config()['catalogs'][0]['allKeywords'])
        self.assertNotIn('secret', json.dumps(self.service.public_config()))

    def test_external_id_search_and_stream_cache(self):
        release = {'title':'Show S01E02 ITA 1080p', 'size':2e9, 'seeders':8, 'source':'Test', 'infoHash':'a'*40}
        with patch.object(self.service.integrations, 'metadata', return_value={'name':'Show'}) as meta, patch.object(self.service.search, 'run', return_value={'releases':[release]}) as search:
            output = self.service.search.streams('series', 'tmdb:123:1:2')
            self.assertEqual(output['streams'][0]['infoHash'], 'a'*40)
            meta.assert_called_once_with('series', 'tmdb:123')
            search.assert_called_once_with('series', 'Show S01E02', '', 1, 2)
            self.service.search.streams('series', 'tmdb:123:1:2')
            self.assertEqual(search.call_count, 1)

    def test_http_auth_manifest_and_stream(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.service, 'test-password-123456'))
        thread = threading.Thread(target=server.serve_forever, daemon=True);thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with self.assertRaises(HTTPError) as error:
                urlopen(base+'/api/config')
            self.assertEqual(error.exception.code, 401)
            prefix = '/addon/'+self.store.get('addonToken')
            with urlopen(base+prefix+'/manifest.json') as response: manifest=json.load(response)
            self.assertEqual(manifest['name'], 'AIOniknitro')
            self.assertTrue(any(isinstance(r,dict) and r['name']=='stream' for r in manifest['resources']))
            with patch.object(self.service.search, 'streams', return_value={'streams':[]}):
                with urlopen(base+prefix+'/stream/movie/tt1234567.json') as response:
                    self.assertEqual(json.load(response), {'streams':[]})
        finally:
            server.shutdown();server.server_close();thread.join()

    def test_invalid_integrations_rejected_without_writing(self):
        config=self.service.public_config()
        config['integrations']['sources']=[{'id':'p','name':'Bad','url':'file:///etc/passwd','kind':'torznab'}]
        with self.assertRaises(ValueError):self.service.save(config)
        self.assertFalse(self.service.integrations.config()['sources'])

    def test_ext_search_aes_migration(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from migrate import import_ext_settings
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import base64
        secret = 'a-test-secret-longer-than-24-characters'
        key = hashlib.scrypt(secret.encode(), salt=b'italia-streams:v1', n=16384, r=8, p=1, dklen=32)
        iv = b'123456789012'
        encrypted = AESGCM(key).encrypt(iv, b'legacy-key', None)
        data = {'settings': copy.deepcopy(DEFAULTS['stream']), 'allDebrid': {'iv':base64.b64encode(iv).decode(), 'value':base64.b64encode(encrypted[:-16]).decode(), 'tag':base64.b64encode(encrypted[-16:]).decode()}}
        result = import_ext_settings(data, secret)
        self.assertEqual(result['allDebridKey'], 'legacy-key')
        self.assertEqual(result['stream']['language'], data['settings']['language'])

    def test_offline_source_does_not_hide_other_results(self):
        config = copy.deepcopy(DEFAULTS)
        config['directExt'] = False
        config['sources'] = [{'id':'s', 'kind':'torznab', 'url':'http://test/api', 'name':'Working', 'apiKey':'', 'enabled':True, 'indexers':[]}]
        self.service.integrations.save(config)
        item = {'title':'Movie ITA 1080p WEB-DL', 'size':2e9, 'seeders':4, 'infoHash':'b'*40, 'source':'Working'}
        with patch.object(self.service.search, 'endpoints', return_value=[{'name':'Offline'}, {'name':'Working'}]), patch.object(self.service.search, 'torznab', side_effect=[__import__('providers').ProviderError('offline'), [item]]):
            result = self.service.search.run('movie', 'Movie')
            self.assertEqual(len(result['releases']), 1)
            self.assertEqual(len(result['warnings']), 1)


if __name__ == '__main__':
    unittest.main()
