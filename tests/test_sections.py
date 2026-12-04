import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import DEFAULT, Store, fingerprint, qualifies, validate_config
from providers import ExtSource, parse_ext
from service import Service


def html_row(title, category_link='', ident='release'):
    category = f'<a href="{category_link}">Category</a>' if category_link else ''
    return (f'<tr><td><a class="torrent-title-link" href="/{ident}/">{title}</a>{category}</td>'
            '<td>1 GB</td><td>1</td><td><span title="20 November 2026">Yesterday</span></td><td>10</td></tr>')


def html_table(*rows):
    return '<table class="search-table">' + ''.join(rows) + '</table>'


class Sections(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULT)
        self.cat = self.config['catalogs'][0]

    def test_allowed_sections_and_invalid_values(self):
        for value in ('all', 'movies', 'tv'):
            with self.subTest(value=value):
                self.cat['extCategory'] = value
                self.assertEqual(validate_config(self.config, DEFAULT)['catalogs'][0]['extCategory'], value)
        for value in ('music', 'MOVIES', '', None, 1, [], {}):
            with self.subTest(value=value):
                self.cat['extCategory'] = value
                with self.assertRaisesRegex(ValueError, 'Sezione EXT'):
                    validate_config(self.config, DEFAULT)

    def test_legacy_config_keeps_category_and_snapshot_fingerprint(self):
        for kind, expected in [('movie', 'movies'), ('series', 'tv')]:
            with self.subTest(kind=kind):
                self.cat['type'] = kind
                source = {key: self.config[key] for key in ('source', 'extUrl', 'torznabUrl', 'language', 'overrides')}
                legacy = hashlib.sha256(json.dumps([source, self.cat], sort_keys=True).encode()).hexdigest()
                validated = validate_config(self.config, DEFAULT)
                self.assertEqual(validated['catalogs'][0]['extCategory'], expected)
                self.assertEqual(fingerprint(validated, validated['catalogs'][0]), legacy)
                self.assertNotIn('extCategory', self.cat)

    def test_category_changes_invalidate_only_ext_snapshots(self):
        original = fingerprint(self.config, self.cat)
        self.cat['extCategory'] = 'all'
        self.assertNotEqual(fingerprint(self.config, self.cat), original)
        self.config['source'] = 'torznab'
        torznab = fingerprint(self.config, self.cat)
        self.cat['extCategory'] = 'tv'
        self.assertEqual(fingerprint(self.config, self.cat), torznab)

    def test_ext_requests_each_section_with_query_and_pagination(self):
        html = html_table(html_row('Film.2026.ITA.1080p', '/movies/')).encode()
        for section, expected in [('movies', ['1']), ('tv', ['2']), ('all', None)]:
            with self.subTest(section=section):
                self.cat['extCategory'] = section
                with patch('providers.request', return_value=html) as request:
                    ExtSource(self.config).page(self.cat, 2)
                params = parse_qs(urlsplit(request.call_args.args[0]).query)
                self.assertEqual(params.get('cat'), expected)
                self.assertEqual(params['q'], ['2026 ITA'])
                self.assertEqual(params['page'], ['3'])
                self.assertEqual(params['sort'], ['age'])
                self.assertEqual(params['order'], ['desc'])
                self.assertEqual(params['page_size'], ['100'])

    def test_solver_receives_selected_section(self):
        self.cat['extCategory'] = 'all'
        self.config['solverSession'] = ''
        html = html_table(html_row('Film.2026.ITA.1080p', '/movies/'))
        with patch('providers.request', return_value=b'Just a moment...'), patch(
                'providers.fetch_json', return_value={'status': 'ok', 'solution': {'status': 200, 'response': html}}) as solver:
            items, _, _, _ = ExtSource(self.config).page(self.cat, 0)
        self.assertNotIn('cat', parse_qs(urlsplit(solver.call_args.kwargs['body']['url']).query))
        self.assertEqual(items[0]['extCategory'], 'movies')

    def test_all_verifies_row_categories_before_filtering(self):
        self.cat['extCategory'] = 'all'
        links = ['/movies/', 'https://ext.to/tv/', '/music/', '/games/', '/apps/',
                 '/books/', '/other/', '', '/browse/?cat=1', '/browse/?cat=2']
        html = html_table(*(html_row('Film.2026.ITA.1080p', link, str(i)) for i, link in enumerate(links)))
        items, _, count = parse_ext(html, 'https://ext.to', 'movie', 'all')
        self.assertEqual(count, len(links))
        self.assertEqual([i for i, release in enumerate(items) if qualifies(release, self.cat)], [0, 8])
        self.cat['type'] = 'series'
        self.assertEqual([i for i, release in enumerate(items) if qualifies(release, self.cat)], [1, 9])

    def test_specific_search_falls_back_only_for_unclassified_rows(self):
        html = html_table(html_row('Film.2026.ITA.1080p'), html_row('Film.2026.ITA.1080p', '/tv/'))
        items, _, _ = parse_ext(html, 'https://ext.to', 'movie', 'movies')
        self.assertTrue(qualifies(items[0], self.cat))
        self.assertFalse(qualifies(items[1], self.cat))
        self.cat['extCategory'] = 'tv'
        self.assertFalse(qualifies(items[0], self.cat))

    def test_keywords_apply_to_complete_release_per_catalog(self):
        self.cat.update(extCategory='all', allKeywords=['2026', 'ita'], anyKeywords=['WEB-DL', 'BluRay'], excludeKeywords=['CAM'])
        titles = ['Alpha.2026.iTa.1080p.WEB.DL-MIRCrew', 'Alpha.2026.DIGITAL.1080p.BluRay',
                  'Alpha.2026.ITA.1080p.WEB-DL.CAM', 'Alpha.2026.ITA.1080p.HDTV']
        items, _, _ = parse_ext(html_table(*(html_row(t, '/movies/') for t in titles)), 'https://ext.to', 'movie', 'all')
        self.assertEqual([r['title'] for r in items if qualifies(r, self.cat)], titles[:1])
        other = {**self.cat, 'allKeywords': ['HDTV'], 'anyKeywords': [], 'excludeKeywords': []}
        self.assertEqual([r['title'] for r in items if qualifies(r, other)], titles[3:])


class SectionIntegration(unittest.TestCase):
    def test_saved_sections_are_independent_and_rebuild_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'catalog.sqlite')
            try:
                service = Service(store)
                config = service.config()
                config['tmdbKey'] = 'test-key'
                cat = config['catalogs'][0]
                original_id = cat['id']
                store.put('catalog:' + original_id, {'fingerprint': fingerprint(config, cat), 'items': [{'old': True}]})
                cat['extCategory'] = 'all'
                config['catalogs'].append({**copy.deepcopy(cat), 'id': 'series', 'type': 'series', 'extCategory': 'tv'})
                service.save(config)
                self.assertEqual([c['extCategory'] for c in service.public_config()['catalogs']], ['all', 'tv'])
                self.assertEqual(service.snapshot(cat), {})
                titles = [('Alpha.2026.ITA.1080p', '/movies/'), ('Beta.2026.ITA.1080p', '/tv/'),
                          ('Wrong.2026.ITA.1080p', '/music/'), ('Wrong.2026.ENG.1080p', '/movies/')]
                html = html_table(*(html_row(title, category, str(i)) for i, (title, category) in enumerate(titles))).encode()
                def metadata(release, kind):
                    return {'id': 'tt0000001' if kind == 'movie' else 'tt0000002', 'type': kind, 'name': release['title'].split('.')[0]}
                with patch('providers.request', return_value=html), patch('service.Metadata.resolve', side_effect=metadata) as resolve:
                    service.refresh()
                self.assertEqual(resolve.call_count, 2)
                self.assertEqual([m['name'] for m in service.catalog('movie', original_id)['metas']], ['Alpha'])
                self.assertEqual([m['name'] for m in service.catalog('series', 'series')['metas']], ['Beta'])
                self.assertEqual(service.snapshot(cat)['archivedReleases'], 1)
                self.assertEqual(service.manifest()['catalogs'][0]['id'], original_id)
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
