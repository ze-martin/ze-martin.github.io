import unittest,math,importlib.util,copy,tempfile,json
from pathlib import Path
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from analysis.xi_model import score_probability,features,intensity,predict,clean_records,train

def row(i=0):
    return {'fixture_id':i+1,'kickoff':(datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(days=i)).isoformat(),
            'league_id':1,'home_id':1,'away_id':2,'home_xi':list(range(1,12)),
            'away_xi':list(range(20,31)),'home_goals':i%4,'away_goals':i%3}

class XiTests(unittest.TestCase):
    def test_score_distribution_and_events(self):
        h,a=1.7,.9
        self.assertAlmostEqual(sum(score_probability('1X2:'+s,h,a) for s in ['HOME','DRAW','AWAY']),1,places=10)
        self.assertAlmostEqual(score_probability('BTTS:YES',h,a),(1-math.exp(-h))*(1-math.exp(-a)),places=10)
        self.assertAlmostEqual(score_probability('TOTALS:OVER_1_5',h,a),1-math.exp(-h-a)*(1+h+a),places=10)
        self.assertAlmostEqual(score_probability('TEAM_TOTAL_HOME:UNDER_1_5',h,a),math.exp(-h)*(1+h),places=10)
        self.assertIsNone(score_probability('FIRST_HALF_TOTALS:UNDER_1_5',h,a))
        self.assertIsNone(score_probability('CORNERS_TOTALS:OVER_8_5',h,a))
    def test_fitted_coefficients_change_goal_intensity_not_fixed_percent(self):
        r=row();m={'features':['attack_player:1','defence_player:20'],'coefficients':[.4,-.2],'intercept':math.log(1.2),'players':True}
        before=intensity(m,r,'home');r['home_xi'][0]=99;after=intensity(m,r,'home')
        self.assertAlmostEqual(before,1.2*math.exp(.2));self.assertAlmostEqual(after,1.2*math.exp(-.2))
        self.assertNotEqual(score_probability('TOTALS:OVER_2_5',before,.9)-score_probability('TOTALS:OVER_2_5',after,.9),.25)
    def test_side_separation(self):
        f=features(row(),'home');g=features(row(),'away')
        self.assertIn('attack_player:1',f);self.assertIn('defence_player:1',g)
        self.assertEqual(f['home'],1);self.assertEqual(g['home'],0)
    def test_no_future_or_duplicate_training(self):
        with self.assertRaises(ValueError):clean_records([row()],row()['kickoff'])
        with self.assertRaises(ValueError):clean_records([row(),row()],'2026-01-01T00:00:00Z')
        r=row();r['home_xi'][0]=r['home_xi'][1]
        with self.assertRaises(ValueError):clean_records([r],'2026-01-01T00:00:00Z')
    def test_unsupported_or_unknown_players_no_fake_probability(self):
        r=row();model={'features':[],'coefficients':[],'intercept':0.,'players':True}
        artifact={'model':model,'team_matches':{'1':10,'2':10},'player_starts':{str(p):5 for p in r['home_xi']+r['away_xi']}}
        p=predict(artifact,r,'BTTS:YES',r['home_xi'],r['away_xi'])
        self.assertAlmostEqual(p['probability'],(1-math.exp(-1))**2)
        with self.assertRaises(ValueError):predict(artifact,r,'BTTS:YES',[99]+r['home_xi'][1:],r['away_xi'])
        with self.assertRaises(ValueError):predict(artifact,r,'BTTS:YES',r['home_xi'][:-1],r['away_xi'])
        with self.assertRaises(ValueError):predict(artifact,r,'FIRST_HALF_TOTALS:UNDER_1_5',r['home_xi'],r['away_xi'])
    @unittest.skipUnless(importlib.util.find_spec('sklearn'),'Optional training dependency')
    def test_temporal_training_actual_fit(self):
        records=[row(i) for i in range(100)]
        original=copy.deepcopy(records)
        fitted=train(records,'2026-01-01T00:00:00Z')
        self.assertEqual(records,original)
        self.assertEqual(fitted['audit']['train']+fitted['audit']['validation']+fitted['audit']['test'],100)
        self.assertFalse(fitted['audit']['operational_policy_enabled'])
        self.assertTrue(fitted['model']['coefficients'])
        self.assertLess(fitted['audit']['split_train_end'],fitted['audit']['split_validation_end'])
    def test_private_model_is_not_portable_dashboard_data(self):
        from tools.finish_restricted_protocol import compact_public_report
        d=compact_public_report({'xi_model_private':'SECRET_PRIVATE_PATH','results':[]})
        self.assertNotIn('xi_model_private',d)
    def test_experimental_ledger_separate_and_immutable(self):
        from db.performance_store import PerformanceStore
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            s=PerformanceStore(Path(tmp)/'ledger.sqlite');s.initialize()
            d={'results':[{'match_id':1,'xi_prediction':{'version':'test-xi','market_key':'BTTS:YES','probability':.6,'original_probability':.8,'computed_at':'2026-01-01T00:00:00Z'}}]}
            sid=s.freeze_xi(d);s.freeze_xi(d)
            with s.connect() as c:
                self.assertEqual(c.execute('select count(*) from experimental_xi_prediction').fetchone()[0],1)
                self.assertEqual(c.execute('select count(*) from pick_snapshot').fetchone()[0],0)
                with self.assertRaises(sqlite3.IntegrityError):c.execute('update experimental_xi_prediction set probability=1')
    def test_forecast_policy_does_not_use_xi_probability(self):
        from tools.test_protocol_v2 import sample_data
        from analysis.policy import apply_policy
        d=sample_data();d['results'][0]['xi_prediction']={'probability':.001}
        r=apply_policy(d)['results'][0]
        self.assertEqual(r['recommended_pick']['probability'],.8)

class DailyFixtureScopeTests(unittest.TestCase):
    def test_omitted_optional_xi_audit_is_visible_escaped_and_read_only(self):
        from tools.xi_view import audit_html
        data={'xi_experiment_audit':{'status':'No calculada','reason':'Reserva manual insuficiente <script>bad</script>'}}
        original=copy.deepcopy(data)
        result=audit_html(data)
        self.assertIn('Reserva manual insuficiente',result)
        self.assertNotIn('<script>',result)
        self.assertIn('data-view="auditoria" hidden',result)
        self.assertEqual(data,original)

    def test_manual_training_leaves_closing_reserve_and_does_not_spend(self):
        import sqlite3
        from contextlib import closing
        from services import xi_experiment
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data').mkdir()
            path=root/'data/manual_request_budget.sqlite'
            with closing(sqlite3.connect(path))as c:
                c.execute('create table requests(day text,at real)')
                c.executemany('insert into requests values(?,?)',[(datetime.now(timezone.utc).date().isoformat(),0)]*100)
                c.commit()
            with patch.object(xi_experiment,'ROOT',root),patch.dict('os.environ',{'APUESTAS_MANUAL_REQUEST_LIMIT':'2000'}):
                xi_experiment.check_manual_training_reserve(400)
                with self.assertRaisesRegex(ValueError,'Reserva manual insuficiente'):
                    xi_experiment.check_manual_training_reserve(401)
            with closing(sqlite3.connect(path))as c:self.assertEqual(c.execute('select count(*)from requests').fetchone()[0],100)

    def test_manual_training_fails_closed_without_budget_state(self):
        from services import xi_experiment
        with tempfile.TemporaryDirectory()as tmp:
            with patch.object(xi_experiment,'ROOT',Path(tmp)),patch.dict('os.environ',{'APUESTAS_MANUAL_REQUEST_LIMIT':'5000'}):
                with self.assertRaisesRegex(ValueError,'no verificable'):
                    xi_experiment.check_manual_training_reserve(10)

    def test_pending_scope_excludes_started_and_past_ns_without_mutation(self):
        from services.xi_experiment import pending_fixtures
        rows=[{'fixture':{'id':i,'status':{'short':state},'date':when}} for i,state,when in
              [(1,'NS','2026-12-10T18:00:00Z'),(2,'1H','2026-12-10T15:30:00Z'),
               (3,'FT','2026-12-10T12:00:00Z'),(4,'NS','2026-12-10T15:00:00Z')]]
        original=copy.deepcopy(rows)
        self.assertEqual([f['fixture']['id'] for f in pending_fixtures(rows,'2026-12-10T16:00:00Z')],[1])
        self.assertEqual(rows,original)

if __name__=='__main__':unittest.main()
