import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import DEFAULT, Store, fingerprint, validate_config
from ranking import sort_items, validate_sort
from service import Service
from providers import Metadata


def item(name, published, rating=None, votes=100, released=1000):
    return {'meta': {'id': 'tt' + str(published).zfill(7), 'name': name, 'type':'movie',
                     'tmdbId':published, '_ranking':{'rating':rating,'votes':votes,'released':released}},
            'published':published,'maxSeeders':published,'releaseCount':2,'resolutions':['1080p']}

def rules(*fields, direction='desc'):
    return {'sortBy':[{'field':f,'direction':direction} for f in fields]}


class Ranking(unittest.TestCase):
    def test_priority_and_tiebreak(self):
        rows=[item('A',100,9),item('B',200,8),item('C',300,9)]
        self.assertEqual([x['meta']['name'] for x in sort_items(rows,rules('rating','published'))],['C','A','B'])
        self.assertEqual([x['meta']['name'] for x in sort_items(rows,rules('published','rating'))],['C','B','A'])
        self.assertEqual([x['meta']['name'] for x in sort_items(rows,rules('title',direction='asc'))],['A','B','C'])

    def test_missing_and_threshold_both_directions(self):
        rows=[item('Missing',400),item('High',300,9),item('Low',200,5),item('Unrated',100,0,0)]
        for direction,expected in [('asc',['Low','High']),('desc',['High','Low'])]:
            result=sort_items(rows,rules('rating',direction=direction))
            self.assertEqual([x['meta']['name'] for x in result[:2]],expected)
            self.assertEqual({x['meta']['name'] for x in result[2:]},{'Missing','Unrated'})
        rows[1]['meta']['_ranking']['votes']=2
        self.assertEqual(sort_items(rows,{**rules('rating'),'minVotes':50})[0]['meta']['name'],'Low')

    def test_quality_seeders_and_release_date(self):
        rows=[item('A',200,8,released=1000),item('B',100,9,released=2000)]
        rows[1]['resolutions'].append('2160p')
        for field, expected in [('quality','B'),('seeders','A'),('released','B')]:
            self.assertEqual(sort_items(rows,rules(field))[0]['meta']['name'],expected)

    def test_validate_and_old_fingerprint(self):
        for invalid in [[],[{'field':'unknown','direction':'desc'}],[{'field':'title','direction':'bad'}],rules('title','title')['sortBy']]:
            with self.assertRaises(ValueError): validate_sort(invalid)
        old=copy.deepcopy(DEFAULT)
        source={key:old[key] for key in ('source','extUrl','torznabUrl','language','overrides')}
        legacy=hashlib.sha256(json.dumps([source,old['catalogs'][0]],sort_keys=True).encode()).hexdigest()
        new=validate_config(old,old)
        self.assertEqual(fingerprint(new,new['catalogs'][0]),legacy)
        self.assertNotIn('sortBy',old['catalogs'][0])


class SavedOrdering(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/'db.sqlite')
        self.service=Service(self.store)
        cfg=self.service.config();cat=cfg['catalogs'][0]
        self.rows=[item('Film '+str(i),i,110-i) for i in range(1,106)]
        self.store.put('catalog:'+cat['id'],{'fingerprint':fingerprint(cfg,cat),'items':self.rows,'releases':{'keep':True}})

    def tearDown(self):
        self.store.close();self.tmp.cleanup()

    def test_save_sort_keeps_snapshot_sorts_before_paging(self):
        cfg=self.service.config();cfg['catalogs'][0].update(rules('rating'))
        self.service.save(cfg)
        self.assertEqual(self.service.snapshot(cfg['catalogs'][0])['releases'],{'keep':True})
        result=self.service.catalog('movie','film-2026',100)
        self.assertEqual([x['name'] for x in result['metas']],['Film '+str(i) for i in range(101,106)])
        self.assertNotIn('_ranking',result['metas'][0]);self.assertNotIn('tmdbId',result['metas'][0])

    def test_preview_draft_does_not_save(self):
        draft=self.service.preview('film-2026',rules('rating'))
        self.assertEqual(draft['items'][0]['meta']['name'],'Film 1')
        self.assertEqual(self.service.catalog('movie','film-2026')['metas'][0]['name'],'Film 105')
        self.assertEqual(draft['total'],105)

    def test_metadata_reviews_cache_and_tv_date(self):
        metadata=Metadata(self.service.config(),self.store,include_reviews=True)
        response={'id':1,'name':'Series','external_ids':{'imdb_id':'tt0000001'},'first_air_date':'2026-01-02',
                  'vote_average':8.2,'vote_count':500,'popularity':22.5,'reviews':{'total_results':4}}
        with patch.object(metadata,'api',return_value=response) as api:
            result=metadata.details(1,'series');metadata.details(1,'series')
            self.assertEqual(api.call_count,1)
            self.assertEqual(api.call_args.kwargs['append_to_response'],'external_ids,reviews')
        self.assertEqual(result['_ranking']['reviews'],4)
        self.assertEqual(result['_ranking']['rating'],8.2)
        self.assertEqual(result['_ranking']['releaseDate'],'2026-01-02')
        without=Metadata(self.service.config(),self.store)
        with patch.object(without,'api',return_value=response) as api:
            self.assertIsNone(without.details(1,'series')['_ranking']['reviews'])
            self.assertEqual(api.call_args.kwargs['append_to_response'],'external_ids')

if __name__=='__main__':unittest.main()
