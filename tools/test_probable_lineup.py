import unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from services.probable_lineup import availability,project
from services.squad_context import collect
from tools.lineup_scenario_view import scenario_html,comparison_label,scenario_csv
from tools.test_protocol_v2 import sample_data
from analysis.policy import apply_policy
import tempfile,json

def game():
    positions=['G']+['D']*4+['M']*3+['F']*3
    return {'formation':'4-3-3','players':[{'id':i+1,'name':'P'+str(i+1),'position':p} for i,p in enumerate(positions)]}

class ProbableTests(unittest.TestCase):
    def test_continuity_is_not_outcome_probability(self):
        p=project([game() for _ in range(6)],[])
        c=p['base']['comparison'];self.assertEqual(c['shared_starters'],11)
        self.assertEqual(c['changes'],0);self.assertIsNone(c['outcome_probability'])
    def test_one_replacement_ten_shared(self):
        history=[game() for _ in range(6)]
        history[-1]['players'][1]={'id':12,'name':'Replacement','position':'D'}
        p=project(history,[{'id':2,'name':'P2','status':'unavailable'}])
        c=p['base']['comparison'];self.assertEqual(c['shared_starters'],10)
        self.assertEqual(c['changes'],1);self.assertEqual(c['in'][0]['id'],12)
        self.assertEqual(c['out'][0]['id'],2)
        match={'lineup_scenarios':{'sides':{'home':p}}}
        self.assertIn('10/11',comparison_label(match))
        self.assertEqual(scenario_csv(match)['xi_coincidencias_local'],10)
    def test_incomplete_and_low_sample_no_fake_change_count(self):
        p=project([game() for _ in range(4)],[{'id':2,'status':'unavailable'}])
        self.assertFalse(p['base']['comparison']['complete'])
        self.assertIsNone(p['base']['comparison']['changes'])
        self.assertIn('incompleto',comparison_label({'lineup_scenarios':{'sides':{'home':p}}}))
        self.assertFalse(project([game()],[])['base']['comparison']['comparable'])
    def test_confirmed_comparison_distinct_from_probable(self):
        p=project([game() for _ in range(4)],[],[1]+list(range(3,12))+[99])
        self.assertEqual(p['base']['comparison']['shared_starters'],11)
        self.assertEqual(p['confirmed_comparison']['shared_starters'],10)
        label=comparison_label({'lineup_scenarios':{'sides':{'home':p}}})
        self.assertIn('10/11',label);self.assertIn('confirmado',label)
    def test_complete_reference_is_not_confirmed(self):
        p=project([game() for _ in range(6)],[])
        self.assertTrue(p['base']['complete']);self.assertFalse(p['base']['confirmed'])
        self.assertEqual(len(p['base']['players']),11);self.assertIsNone(p['probability_adjustment'])
    def test_missing_and_suspended_excluded_doubt_has_two_scenarios(self):
        rows=[{'team':{'id':1},'player':{'id':2,'name':'P2','type':'Missing Fixture','reason':'Suspended'}},
              {'team':{'id':1},'player':{'id':3,'name':'P3','type':'Questionable','reason':'Knock'}}]
        r=availability(rows,1);p=project([game()],r)
        self.assertEqual(r[0]['kind'],'suspension')
        self.assertNotIn(2,[q['id'] for q in p['base']['players']])
        self.assertNotIn(3,[q['id'] for q in p['base']['players']])
        self.assertIn(3,[q['id'] for q in p['if_doubts_cleared']['players']])
        self.assertFalse(p['base']['complete'])
    def test_unknown_and_conflicting_types_not_assumed_fit(self):
        row={'team':{'id':1},'player':{'id':2,'type':'Other','reason':'unknown'}}
        other=deepcopy(row);other['player']['type']='Missing Fixture'
        reports=availability([row,other],1)
        self.assertEqual(reports[0]['status'],'conflict')
        self.assertNotIn(2,[q['id'] for q in project([game()],reports)['base']['players']])
        self.assertEqual(availability([row],99),[])
    def test_ambiguous_role_no_fake_full_xi(self):
        g=game();g['players'][0]['position']=None
        self.assertFalse(project([g],[])['base']['complete'])
    def test_confirmed_conflict_is_visible(self):
        p=project([game()],[{'id':2,'name':'P2','status':'unavailable','reason':'Suspended'}],list(range(1,12)))
        self.assertEqual(len(p['confirmed_availability_conflicts']),1)
        self.assertFalse(p['base']['confirmed'])
    def test_projection_does_not_pass_context_gate_or_change_probability(self):
        d=sample_data();m=d['results'][0];m.pop('squad_context');m['lineup_scenarios']={'sides':{'home':project([game()],[])}}
        before=deepcopy(d);out=apply_policy(d)
        self.assertIsNone(out['results'][0]['recommended_pick'])
        self.assertEqual(out['results'][0]['model_preview_pick']['probability'],.8)
        self.assertEqual(d,before)
    def test_html_escapes_names(self):
        g=game();g['players'][0]['name']='<script>bad()</script>'
        s=scenario_html({'lineup_scenarios':{'sides':{'home':project([g],[])}}})
        self.assertNotIn('<script>',s);self.assertIn('&lt;script&gt;',s)
    def test_export_preserves_historical_units_and_selection(self):
        from tools.export_protocol_html import main
        d=sample_data();d['selection_policy']='stored-original'
        d['results'][0]['unit_recommendation']={'units':.25,'active_units':0,'market_key':'TOTALS:OVER_1_5','status':'Condicionada','policy_version':'fixed-quarter-v1','recorded_at':'2000-01-01T00:00:00Z'}
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'original.json';source.write_text(json.dumps(d),encoding='utf-8');before=source.read_bytes()
            with patch('sys.argv',['export','--source',str(source),'--date','2026-12-08','--prefix','test','--output-dir',tmp]),patch('tools.export_protocol_html.apply_policy',side_effect=AssertionError('Exportar no debe reseleccionar')):
                main()
            self.assertEqual(source.read_bytes(),before)
            self.assertIn('0,25u',(Path(tmp)/'test.html').read_text(encoding='utf-8'))
    def test_historical_xi_from_lineups_not_substitute_flags(self):
        now=datetime.now(timezone.utc)
        fixture={'fixture':{'id':99,'date':(now+timedelta(days=1)).isoformat()},'teams':{'home':{'id':1,'name':'A'},'away':{'id':2,'name':'B'}}}
        xi=[{'player':{'id':p['id'],'name':p['name'],'pos':p['position']}} for p in game()['players']]
        class API:
            def _api_get(self,endpoint,params):
                if endpoint=='injuries':return {'response':[]}
                if endpoint=='fixtures':return {'response':[{'fixture':{'id':10+i,'date':(now-timedelta(days=i+1)).isoformat(),'status':{'short':'FT'}}} for i in range(6)]}
                if endpoint=='fixtures/lineups':
                    return {'response':[] if params['fixture']==99 else [{'team':{'id':tid},'formation':'4-3-3','startXI':xi} for tid in [1,2]]}
                raise AssertionError('No usar banderas ambiguas de estadísticas de suplentes')
        with patch('services.squad_context.news_evidence',return_value={'state':'not_checked'}):r=collect(API(),fixture)
        self.assertEqual(len(r['sides']['home']['history']),6)
        self.assertTrue(r['sides']['home']['history_sufficient'])
        self.assertFalse(r['sides']['home']['confirmed'])

if __name__=='__main__':unittest.main()
