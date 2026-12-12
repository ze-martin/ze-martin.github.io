import unittest,math,copy
from analysis.market_extensions import *
from analysis.model import PoissonModel,TeamStats
from analysis.settlement import grade,profit

class ExtensionTests(unittest.TestCase):
    def test_asian_settlement(self):
        self.assertEqual(asian_grade(-2,2),'void')
        self.assertEqual(asian_grade(-2,2.5),'won')
        self.assertEqual(asian_grade(0,.25),'half_won')
        self.assertEqual(asian_grade(0,-.25),'half_lost')
        self.assertEqual(asian_grade(1,-.75),'half_won')
        self.assertEqual(asian_grade(1,-1.25),'half_lost')
        self.assertEqual(profit('half_won',1.8),.4)
        self.assertEqual(profit('half_lost',1.8),-.5)
    def test_payoff_and_fair(self):
        out,d=score_extension_probabilities([(0,0,.2),(1,0,.5),(0,1,.3)])
        k=asian_key('HOME',.25);r={'key':k,'probability':out[k],'odds':2.0}
        attach_payoffs([r],d)
        self.assertAlmostEqual(r['ev'],.3)
        self.assertAlmostEqual(market_ev(r,r['fair_odds']),0,places=4)
        self.assertAlmostEqual(sum(d[k].values()),1)
    def test_joint_or_and(self):
        for h,a,oryes,andyes in [(1,1,1,0),(3,0,1,0),(2,1,1,1),(2,0,0,0)]:
            p,d=score_extension_probabilities([(h,a,1.)])
            self.assertEqual(p['BTTS_OR_OVER25:YES'],oryes)
            self.assertEqual(p['BTTS_AND_OVER25:YES'],andyes)
    def test_added_markets_do_not_change_old_values(self):
        m=PoissonModel();p=m.match_probabilities(TeamStats('A',10,14,9),TeamStats('B',10,10,12))
        h,a=m.expected_goals(TeamStats('A',10,14,9),TeamStats('B',10,10,12))
        self.assertAlmostEqual(p['BTTS:YES'],(1-math.exp(-h))*(1-math.exp(-a)))
        self.assertGreaterEqual(p['BTTS_OR_OVER25:YES'],p['BTTS:YES'])
        for dist in m.extension_payoffs.values():self.assertAlmostEqual(sum(dist.values()),1)
    def test_new_families_not_promoted(self):
        from analysis.policy import reasons,compatible_keys
        row={'key':'BTTS_OR_OVER25:YES','probability':.8,'odds':1.5,'ev':.2}
        self.assertTrue(any('exploratoria' in x for x in reasons(row,10)))
        self.assertFalse(compatible_keys(['BTTS:YES','BTTS_OR_OVER25:YES']))
        self.assertFalse(compatible_keys([asian_key('HOME',.5),'DOUBLE_CHANCE:1X']))
        from analysis.evaluator import find_value_bets
        self.assertEqual(find_value_bets({}, {'BTTS_OR_OVER25:YES':.9},{'markets':{'BTTS_OR_OVER25:YES':2}}),[])
    def test_temporal_no_missing_as_zero(self):
        self.assertEqual(temporal_probabilities({}),{})
        p={s:dict(paired_samples=8,first_paired_for_avg=.5,first_paired_against_avg=.5,second_paired_for_avg=.5,second_paired_against_avg=.5) for s in ('home','away')}
        out=temporal_probabilities({'first_half_goals':p})
        self.assertAlmostEqual(out['TEAM_BOTH_HALVES:HOME_YES'],(1-math.exp(-.5))**2)
        p['home']['first_paired_for_avg']=0
        p['away']['first_paired_against_avg']=0
        self.assertEqual(temporal_probabilities({'first_half_goals':p}),{})
    def test_regularized_players(self):
        from analysis.player_experiment import project
        h=[dict(minutes=90,goals=int(i%3==0)) for i in range(12)]
        original=copy.deepcopy(h);p=project(h,'goals',[(5,900),(4,900),(2,900)])
        self.assertEqual(h,original)
        self.assertLess(p['probabilities']['30'],p['probabilities']['90'])
        self.assertFalse(p['operational']);self.assertFalse(p['motivation_adjustment'])
        self.assertFalse(project(h[:3],'goals',[(5,900)]*3)['probabilities'])
    def test_bridge_asian_identity_period(self):
        from tools.import_betano_bridge import market_key
        r=dict(code='ah',index=0,asian_side='HOME',home_label='A',away_label='B',market_label='Hándicap Asiático (Resultado actual 0 - 0)',period='FULL_TIME',selection_label='A (-1.5)',line=-1.5)
        self.assertEqual(market_key(r),asian_key('HOME',-1.5))
        r['period']='FIRST_HALF';self.assertIsNone(market_key(r))
        r['period']='FULL_TIME';r['selection_label']='B (-1.5)';self.assertIsNone(market_key(r))
    def test_exploratory_ledger_separate(self):
        import tempfile,sqlite3
        from pathlib import Path
        from db.performance_store import PerformanceStore
        with tempfile.TemporaryDirectory() as tmp:
            store=PerformanceStore(Path(tmp)/'x.sqlite');store.initialize()
            d={'results':[{'match_id':1,'all_markets':[{'key':'BTTS_OR_OVER25:YES','probability':.8}]}]}
            store.freeze_exploratory(d,'id');store.freeze_exploratory(d,'id')
            with store.connect() as c:
                self.assertEqual(c.execute('select count(*) from exploratory_prediction').fetchone()[0],1)
                self.assertEqual(c.execute('select count(*) from pick_snapshot').fetchone()[0],0)
                with self.assertRaises(sqlite3.IntegrityError):c.execute('delete from exploratory_prediction')
    def test_api_exact_combo_no_synthetic_complement_or_ambiguous_asian(self):
        from apis.football_api import FootballAPI
        api=FootballAPI.__new__(FootballAPI)
        row={'name':'Example','bets':[{'name':'Total Goals/Both Teams To Score','values':[{'value':'o/yes 2.5','odd':'1.8'},{'value':'u/no 2.5','odd':'2.3'}]},
            {'name':'Asian Handicap','values':[{'value':'Home -1','odd':'2.0'},{'value':'Away -1','odd':'1.8'}]}]}
        p=api._markets_from_api_bookmaker(row)
        self.assertEqual(p['markets'],{'BTTS_AND_OVER25:YES':1.8})
        bad={'name':'Example','bets':[{'name':'Both Teams Score','values':[{'value':'Yes','odd':'1.00'},{'value':'No','odd':'NaN'}]}]}
        self.assertIsNone(api._markets_from_api_bookmaker(bad))
    def test_halftime_pairing_requires_same_complete_regulation_score(self):
        from apis.football_api import FootballAPI
        api=FootballAPI.__new__(FootballAPI)
        fixtures=[{'teams':{'home':{'id':1},'away':{'id':2}},'score':{'halftime':{'home':1,'away':0},'fulltime':{'home':3,'away':2}}},
                  {'teams':{'home':{'id':1},'away':{'id':2}},'score':{'halftime':{'home':2,'away':0},'fulltime':{'home':None,'away':None}}}]
        p=api._first_half_goal_profile(fixtures,1)
        self.assertEqual(p['samples'],2);self.assertEqual(p['paired_samples'],1)
        self.assertEqual(p['second_paired_for_avg'],2)

if __name__=='__main__':unittest.main()
