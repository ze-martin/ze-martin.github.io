import json
import sqlite3
import tempfile
from pathlib import Path
import sys
import unittest
from datetime import datetime,timezone,timedelta
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from analysis.units import attach_units,display_units
from db.performance_store import PerformanceStore
from tools.test_protocol_v2 import sample_data
from analysis.policy import apply_policy
from tools.export_protocol_html import build_rows,write_csv

class UnitTests(unittest.TestCase):
    def fixture(self,preliminary=False,age=0):
        now=datetime.now(timezone.utc);d=sample_data()
        d['unit_recommendations_enabled']=True
        m=d['results'][0];p=m['recommended_pick']
        p.update(odds_betano=1.5,ev_betano=.1,betano_observed_at=(now-timedelta(seconds=age)).isoformat())
        p['odds_api']=None;p['odds']=None
        if preliminary:m['model_preview_pick']=m.pop('recommended_pick')
        return d,now
    def test_no_historical_backfill(self):
        d=sample_data();attach_units(d)
        self.assertNotIn('unit_recommendation',d['results'][0])
        self.assertEqual(display_units(d['results'][0]),'No registrado')
    def test_fixed_plan_not_probability_scaled(self):
        d,n=self.fixture();attach_units(d,n)
        self.assertEqual(d['results'][0]['unit_recommendation']['units'],.25)
        d['results'][0]['recommended_pick']['probability']=.95;attach_units(d,n)
        self.assertEqual(d['results'][0]['unit_recommendation']['units'],.25)
    def test_preliminary_inactive(self):
        d,n=self.fixture(True);attach_units(d,n);u=d['results'][0]['unit_recommendation']
        self.assertEqual((u['units'],u['active_units']),(.25,0))
        self.assertEqual(u['role'],'principal_preliminar')
    def test_expired_and_future_quote_zero(self):
        for age in [601,-1]:
            d,n=self.fixture(age=age);attach_units(d,n)
            self.assertEqual(d['results'][0]['unit_recommendation']['units'],0)
    def test_no_pick_zero(self):
        d,n=self.fixture();d['results'][0]['recommended_pick']=None;attach_units(d,n)
        self.assertEqual(d['results'][0]['unit_recommendation']['units'],0)
    def test_started_zero(self):
        d,n=self.fixture();d['results'][0]['kickoff_lima']=(n-timedelta(seconds=1)).isoformat();attach_units(d,n)
        self.assertEqual(d['results'][0]['unit_recommendation']['units'],0)
    def test_immutable_ledger_and_original_clock(self):
        d,n=self.fixture(True);attach_units(d,n)
        with tempfile.TemporaryDirectory() as tmp:
            s=PerformanceStore(Path(tmp)/'test.sqlite');s.initialize();sid=s.freeze(d,'2026-12-08');s.freeze(d,'2026-12-08')
            with s.connect() as c:
                r=c.execute('select * from unit_recommendation_snapshot').fetchall();self.assertEqual(len(r),1)
                self.assertEqual(r[0]['recorded_at'],n.isoformat())
                self.assertEqual(json.loads(r[0]['payload'])['role'],'principal_preliminar')
                with self.assertRaises(sqlite3.IntegrityError):c.execute('update unit_recommendation_snapshot set units=2')
    def test_csv_and_policy_hook(self):
        d,n=self.fixture();d=apply_policy(d)
        self.assertIn('unit_recommendation',d['results'][0])
        rows,summary,_=build_rows(d)
        self.assertIn('unidades',summary[0]);self.assertIn('u_recomendadas',rows[0])
        with tempfile.TemporaryDirectory() as tmp:write_csv(rows,Path(tmp)/'test.csv')

if __name__=='__main__':unittest.main()
