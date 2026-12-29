"""Safety checks for remote quote import, independent of network/private files."""
import unittest
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from tools.import_betano_bridge import integrate, expand


class BridgeTests(unittest.TestCase):
    def test_parallel_context_merge_keeps_picks_and_skips_started(self):
        from tools.import_betano_bridge import refresh_manual_contexts
        base={'results':[{'match_id':1,'pre_match_eligible':True,'model_preview_pick':{'key':'ORIGINAL'}},
                         {'match_id':2,'pre_match_eligible':False,'note':'Started'}]}
        fixtures={'1':{'fixture':{'id':1}}}
        with patch('tools.import_betano_bridge.ProcessPoolExecutor') as pool:
            pool.return_value.__enter__.return_value.map.return_value=[('1',{'squad_context':{'fresh':True},'lineup_scenarios':{'fresh':True}})]
            result=refresh_manual_contexts(base,fixtures,4)
            tasks=pool.return_value.__enter__.return_value.map.call_args.args[1]
            self.assertEqual(len(tasks),1)
        self.assertEqual(result['results'][0]['model_preview_pick'],{'key':'ORIGINAL'})
        self.assertEqual(result['results'][1],{'match_id':2,'pre_match_eligible':False,'note':'Started'})
        self.assertTrue(result['results'][0]['squad_context']['fresh'])

    def test_parallel_context_worker_limit(self):
        from tools.import_betano_bridge import refresh_manual_contexts
        for n in (0,5):
            with self.assertRaises(ValueError):refresh_manual_contexts({'results':[]},{},n)

    def test_parallel_context_error_does_not_keep_old_xi(self):
        from tools.import_betano_bridge import refresh_manual_contexts
        base={'results':[{'match_id':1,'pre_match_eligible':True,'lineup_scenarios':{'old':True}}]}
        with patch('tools.import_betano_bridge.ProcessPoolExecutor') as pool:
            pool.return_value.__enter__.return_value.map.return_value=[('1',{'squad_context':{'errors':['API']}})]
            refresh_manual_contexts(base,{'1':{}},4)
        self.assertNotIn('old',base['results'][0]['lineup_scenarios'])
        self.assertTrue(base['results'][0]['lineup_scenarios']['errors'])

    def setUp(self):
        self.now=datetime.now(timezone.utc)
        kickoff=(self.now+timedelta(minutes=45)).isoformat()
        self.base={'results':[{'match_id':1,'match':'Monza vs Fiorentina',
            'kickoff_lima':kickoff,'pre_match_eligible':True,
            'model_audit':{'team_inputs':{'home':{'matches':6},'away':{'matches':6}}},
            'all_markets':[{'key':'TOTALS:OVER_2_5','market':'Más de 2.5 goles',
                            'probability':.75,'odds':None,'ev':None}]}]}
        self.capture={'url_prefix':'https://www.betano.pe/cuotas-de-partido/',
            'promotion':None,'source':'assisted_chrome_visible',
            'market_dictionary':{'g':['Goles totales Más/Menos','FULL_TIME']},
            'events':[{'fixture_id':1,'home_label':'AC Monza','away_label':'AC Fiorentina',
                'url_suffix':'monza-fiorentina/123/','kickoff_at':kickoff,
                'observed_at':(self.now-timedelta(minutes=4)).isoformat(),'quote_count':2,
                'quotes':{'g':[[2.5,1.6,2.2]]}}]}
        from tools.test_squad_context import valid_context
        self.base['results'][0]['squad_context']=valid_context(self.base['results'][0],self.now)

    def test_exact_mapping_and_original(self):
        original=deepcopy(self.base)
        result=integrate(self.base,self.capture,self.now)
        self.assertEqual(result['results'][0]['recommended_pick']['odds_betano'],1.6)
        self.assertEqual(self.base,original)
        self.assertEqual(len(expand(self.capture)),2)

    def test_uppercase_verified_alias_preserves_identity_and_locality(self):
        capture=deepcopy(self.capture)
        capture['events'][0].update(home_label='AC MONZA',away_label='AC FIORENTINA')
        result=integrate(self.base,capture,self.now)
        self.assertEqual(result['results'][0]['match'],'Monza vs Fiorentina')
        self.assertEqual(capture['events'][0]['home_label'],'AC MONZA')
        capture['events'][0].update(home_label='AC FIORENTINA',away_label='AC MONZA')
        with self.assertRaises(ValueError):integrate(self.base,capture,self.now)
        capture['events'][0]['home_label']='AC MONZA B'
        with self.assertRaises(ValueError):integrate(self.base,capture,self.now)

    def test_local_capture_keeps_honest_provenance(self):
        capture=deepcopy(self.capture);capture['capture_location']='local'
        result=integrate(self.base,capture,self.now)
        self.assertEqual(result['betano_enrichment']['source'],'Chrome asistido · WS local')
        self.assertEqual(result['results'][0]['all_markets'][0]['betano_provenance'],'Chrome asistido · WS local')
        self.assertEqual(result['betano_capture_location'],'local')
        self.assertNotIn('capture_location',self.capture)

    def test_unknown_capture_location_rejected(self):
        capture=deepcopy(self.capture);capture['capture_location']='unverified'
        with self.assertRaises(ValueError):integrate(self.base,capture,self.now)

    def test_damaged_unicode_transfer_rejected(self):
        capture=deepcopy(self.capture)
        capture['market_dictionary']['g'][0]='Goles \ufffd totales'
        with self.assertRaises(ValueError):integrate(self.base,capture,self.now)

    def test_verified_dec13_aliases_keep_original_labels_and_locality(self):
        for label, canonical in [('FC Haka Valkeakoski','Haka'),
                                 ('Moreirense FC','Moreirense'),
                                 ('EE.\u00a0UU.','USA'),('EE. UU.','USA'),
                                 ('RCD Espanyol','Espanyol'),('Bradford City','Bradford')]:
            with self.subTest(label=label):
                base=deepcopy(self.base); capture=deepcopy(self.capture)
                base['results'][0]['match']=canonical+' vs Fiorentina'
                capture['events'][0]['home_label']=label
                result=integrate(base,capture,self.now)
                self.assertEqual(result['results'][0]['match'],canonical+' vs Fiorentina')
                self.assertEqual(capture['events'][0]['home_label'],label)
                capture['events'][0]['home_label']='Otro equipo'
                with self.assertRaises(ValueError):integrate(base,capture,self.now)

    def test_partial_requires_exact_explicit_missing_scope(self):
        base=deepcopy(self.base)
        absent=deepcopy(base['results'][0]);absent.update(match_id=2,match='Otro vs Rival',pre_match_eligible=False)
        base['results'].append(absent)
        with self.assertRaises(ValueError): integrate(base,self.capture,self.now)
        capture=deepcopy(self.capture)
        capture['missing_events']=[{'fixture_id':2,'reason':'Ya iniciado; no se capturan cuotas prepartido'}]
        result=integrate(base,capture,self.now)
        self.assertEqual(len(result['results']),2)
        self.assertTrue(all(r.get('odds_betano') is None for r in result['results'][1]['all_markets']))
        self.assertEqual(result['betano_capture_missing_events'][0]['fixture_id'],'2')

    def test_partial_rejects_overlap_or_unknown_fixture(self):
        for fid in [1,999]:
            capture=deepcopy(self.capture)
            capture['missing_events']=[{'fixture_id':fid,'reason':'No verificado'}]
            with self.assertRaises(ValueError):integrate(self.base,capture,self.now)

    def test_compact_array_transfer_is_lossless(self):
        capture=deepcopy(self.capture)
        columns=['fixture_id','url_suffix','home_label','away_label','kickoff_at','observed_at','quote_count','quotes']
        capture['event_columns']=columns
        capture['events']=[[event[k] for k in columns] for event in capture['events']]
        self.assertEqual(expand(capture),expand(self.capture))
        self.assertEqual(integrate(self.base,capture,self.now)['results'][0]['model_preview_pick']['odds_betano'],1.6)

    def test_expired_and_future_not_selected(self):
        for clock in [self.now+timedelta(minutes=11),self.now-timedelta(minutes=10)]:
            result=integrate(self.base,self.capture,clock)
            self.assertIsNone(result['results'][0]['recommended_pick'])

    def test_wrong_period_not_mapped(self):
        self.capture['market_dictionary']['g'][1]='SECOND_HALF'
        result=integrate(self.base,self.capture,self.now)
        self.assertIsNone(result['results'][0]['recommended_pick'])

    def test_reject_bad_identity_promotion_clock_url_count(self):
        for mutation in ['identity','promotion','clock','url','count']:
            c=deepcopy(self.capture); e=c['events'][0]
            if mutation=='identity': e['home_label']='Otro equipo'
            if mutation=='promotion': c['promotion']='BOOST'
            if mutation=='clock': e['observed_at']='2026-11-23T14:11:00'
            if mutation=='url': c['url_prefix']='https://other.example/cuotas-de-partido/'
            if mutation=='count': e['quote_count']=99
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                integrate(self.base,c,self.now)


if __name__=='__main__': unittest.main()
