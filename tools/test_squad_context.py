import json
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
import sys
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))

from analysis.context_gate import evaluate
from analysis.policy import apply_policy
from services.squad_context import news_evidence


def valid_context(match, now=None):
    now=now or datetime.now(timezone.utc)
    sides={}
    for index,side in enumerate(['home','away']):
        xi=list(range(100*index+1,100*index+12))
        sides[side]={'confirmed':True,'starters':list(xi),'usual_starters':list(xi),'history_sufficient':True,
            'history':[{'fixture_id':1000*index+i,'kickoff':(now-timedelta(days=i+1)).isoformat(),'starters':list(xi)} for i in range(4)],
            'changes':0,'usual_absences_reported':[]}
    return {'version':'squad-context-v1','fixture_id':match['match_id'],
        'kickoff_at':match['kickoff_lima'],'queried_at':now.isoformat(),'injuries_queried_at':now.isoformat(),
        'sides':sides,'errors':[],'news':{'state':'not_checked','sources':[]}}


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc)
        self.match={'match_id':1,'match':'A vs B','kickoff_lima':(self.now+timedelta(minutes=45)).isoformat(),
            'pre_match_eligible':True,'model_audit':{'team_inputs':{'home':{'matches':12},'away':{'matches':12}}},
            'all_markets':[{'key':'DOUBLE_CHANCE:X2','market':'Visitante o empate',
                'probability':.8022,'odds_betano':1.35,'ev_betano':.083,'recommendation_score':100}]}
        self.match['squad_context']=valid_context(self.match,self.now)

    def test_complete_context_passes_without_adjusting_probability(self):
        before=deepcopy(self.match)
        out=apply_policy({'results':[self.match]})['results'][0]
        self.assertEqual(out['recommended_pick']['probability'],.8022)
        self.assertEqual(before,self.match)
        self.assertTrue(out['context_assessment']['warnings'])

    def test_missing_confirmed_stale_early_wrong_fixture_missing_baseline(self):
        for case in ['missing','unconfirmed','stale','future','early','fixture','history','injuries']:
            m=deepcopy(self.match); c=m['squad_context']
            if case=='missing': m.pop('squad_context')
            if case=='unconfirmed': c['sides']['away']['confirmed']=False
            if case=='stale': c['queried_at']=(self.now-timedelta(minutes=11)).isoformat()
            if case=='future': c['queried_at']=(self.now+timedelta(minutes=1)).isoformat()
            if case=='early': m['kickoff_lima']=c['kickoff_at']=(self.now+timedelta(hours=5)).isoformat()
            if case=='fixture': c['fixture_id']=999
            if case=='history': c['sides']['away']['history']=[]
            if case=='injuries': c['injuries_queried_at']='invalid'
            with self.subTest(case=case):
                out=apply_policy({'results':[m]})['results'][0]
                self.assertIsNone(out['recommended_pick'])
                self.assertFalse(out['alternative_picks'])

    def test_rotation_four_replacements_blocks_even_with_high_ev(self):
        self.match['squad_context']['sides']['away']['starters'][:4]=[500,501,502,503]
        out=apply_policy({'results':[self.match]})['results'][0]
        self.assertIsNone(out['recommended_pick'])
        self.assertIn('Rotación importante',str(out['context_assessment']['reasons']))

    def test_injury_and_official_news_risk_block(self):
        for case in ['injury','news']:
            m=deepcopy(self.match)
            if case=='injury': m['squad_context']['sides']['away']['usual_absences_reported']=[101]
            else: m['squad_context']['news']={'rotation_risk':True,'state':'reviewed',
                'sources':[{'url':'https://official.example/news','checked_at':self.now.isoformat(),'finding':'Rotación anunciada'}]}
            self.assertFalse(evaluate(m)['eligible'])

    def test_export_never_resurrects_betano_pick(self):
        from tools.export_protocol_html import build_rows,write_csv
        m=deepcopy(self.match);m.pop('squad_context')
        data=apply_policy({'results':[m]})
        rows,summary,_=build_rows(data)
        self.assertIn('Modelo preliminar',summary[0]['pick'])
        self.assertIsNone(data['results'][0]['recommended_pick'])
        self.assertEqual(data['results'][0]['model_preview_pick']['probability'],.8022)
        self.assertEqual(rows[0]['rol_seleccion'],'Solo análisis')
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(rows,Path(tmp)/'markets.csv')

    def test_preliminary_display_is_not_automatic_opportunity(self):
        m=deepcopy(self.match);m.pop('squad_context')
        manual=apply_policy({'results':[m]})['results'][0]
        self.assertTrue(manual['model_preview_pick'])
        self.assertIsNone(manual['recommended_pick'])
        auto=apply_policy({'automatic_min_probability':.70,'results':[m]})['results'][0]
        self.assertIsNone(auto['model_preview_pick'])
        self.assertIsNone(auto['recommended_pick'])

    def test_official_news_allowlist_clock_and_risk_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'config').mkdir();(root/'data/context_reviews').mkdir(parents=True)
            (root/'config/context_sources.json').write_text(json.dumps({'allowed_domains':['official.example']}))
            review={'fixture_id':1,'rotation_risk':True,'sources':[{'url':'https://official.example/news','checked_at':self.now.isoformat(),'finding':'Cambios anunciados'}]}
            path=root/'data/context_reviews/1.json';path.write_text(json.dumps(review))
            with patch('services.squad_context.ROOT',root):
                self.assertEqual(news_evidence(1,self.now)['state'],'reviewed')
                review['sources'][0]['url']='https://untrusted.example/news';path.write_text(json.dumps(review))
                self.assertEqual(news_evidence(1,self.now)['state'],'invalid')
                self.assertEqual(news_evidence(2,self.now)['state'],'not_checked')


    def test_collector_uses_distinct_prior_fixtures_and_exact_starting_elevens(self):
        from services.squad_context import collect
        now=self.now
        fixture={'fixture':{'id':1,'date':self.match['kickoff_lima']},
                 'teams':{'home':{'id':10,'name':'A'},'away':{'id':20,'name':'B'}}}
        class API:
            cache_enabled=False
            def _api_get(self,endpoint,params):
                if endpoint=='injuries': return {'response':[]}
                if endpoint=='fixtures/lineups':
                    return {'response':[{'team':{'id':team},'startXI':[{'player':{'id':team*100+i}} for i in range(11)]} for team in [10,20]]}
                if endpoint=='fixtures':
                    team=params['team']
                    return {'response':[{'fixture':{'id':team*10+i,'date':(now-timedelta(days=i+1)).isoformat(),'status':{'short':'FT'}}} for i in range(4)]}
                if endpoint=='fixtures/players':
                    team=params['fixture']//10
                    return {'response':[{'team':{'id':team},'players':[{'player':{'id':team*100+i},'statistics':[{'games':{'substitute':False}}]} for i in range(11)]}]}
                raise AssertionError(endpoint)
        with tempfile.TemporaryDirectory() as tmp,patch('services.squad_context.ROOT',Path(tmp)):
            context=collect(API(),fixture)
        self.match['squad_context']=context
        self.assertEqual(context['sides']['away']['changes'],0)
        self.assertTrue(evaluate(self.match)['eligible'])

    def test_notification_cannot_send_legacy_pick_or_escape_report_directory(self):
        from tools.telegram_dispatch import context_for_notification
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data/automatic_runs').mkdir(parents=True)
            path=root/'data/automatic_runs/legacy.json';path.write_text(json.dumps({'selection_policy':'selection-v2'}))
            with patch('tools.telegram_dispatch.ROOT',root):
                self.assertFalse(context_for_notification({'report':str(path)},{}))
                self.assertFalse(context_for_notification({'report':str(root/'outside.json')},{}))


if __name__=='__main__': unittest.main()
