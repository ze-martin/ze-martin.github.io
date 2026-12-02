"""Offline regressions for public, descriptive match cards."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from services.match_profiles import history_before, profile, referee_profile, number


def game(fid=1, status='FT', at='2026-11-01T12:00:00+00:00', home=10, referee='J. Exacto'):
    return {'fixture':{'id':fid,'status':{'short':status},'date':at,'referee':referee},
            'teams':{'home':{'id':home,'name':'Local'},'away':{'id':20,'name':'Visita'}},
            'league':{'name':'Liga','country':'Peru'}, 'score':{'fulltime':{'home':0,'away':1}},
            'goals':{'home':0,'away':1}}


def stats(fid, home=None, away=None):
    return [{'team':{'id':team},'statistics':[{'type':k,'value':v} for k,v in values.items()]}
            for team,values in [(10,home or {}),(20,away or {})]]


class MatchCardsTests(unittest.TestCase):
    def test_strict_cutoff_and_dedup(self):
        g=game(); rows=[g,g,game(2,at='2026-11-02T12:00:00+00:00'),game(3,status='NS')]
        self.assertEqual(len(history_before(rows,'2026-11-02T12:00:00+00:00',10)),1)
        self.assertEqual(history_before(rows,'bad',10),[])

    def test_exact_team_and_venue(self):
        self.assertEqual(history_before([game()],'2026-11-03T00:00:00Z',999),[])
        self.assertEqual(history_before([game()],'2026-11-03T00:00:00Z',10,'away'),[])

    def test_terminal_today_does_not_prove_finished_at_old_cut(self):
        self.assertEqual(history_before([game()],'2026-11-01T13:00:00Z',10),[])
        self.assertEqual(len(history_before([game()],'2026-11-01T15:00:00Z',10)),1)

    def test_missing_zero_and_own_denominator(self):
        p=profile([game(1),game(2)],{'1':stats(1,{'Total Shots':0,'expected_goals':'0.0'}),
                                   '2':stats(2,{'Shots on Goal':3})},10)
        self.assertEqual(p['metrics']['shots_for'],{'mean':0.0,'n':1})
        self.assertEqual(p['metrics']['xg_for'],{'mean':0.0,'n':1})
        self.assertEqual(p['metrics']['xg_against'],{'mean':None,'n':0})
        self.assertEqual(p['metrics']['on_target_for'],{'mean':3.0,'n':1})

    def test_extra_time_not_90_minute_statistics(self):
        p=profile([game(status='AET')],{'1':stats(1,{'Total Shots':24})},10)
        self.assertEqual(p['metrics']['shots_for']['n'],0)
        self.assertEqual(p['metrics']['goals_for']['n'],1)

    def test_referee_requires_both_teams_and_exact_identity(self):
        games=[game(1),game(2),game(3,referee='Exacto')]
        r=referee_profile('J. Exacto',games,{'1':stats(1,{'Yellow Cards':0},{'Yellow Cards':4}),
                    '2':stats(2,{'Yellow Cards':2})},'2026-11-03T00:00:00Z','Peru')
        self.assertEqual(r['metrics']['yellow'],{'mean':4.0,'n':1})
        self.assertEqual(len(r['games']),2)
        self.assertIsNone(referee_profile(None,[],{},'2026-11-03T00:00:00Z','Peru')['name'])

    def test_number_rejects_invalid(self):
        for value in [None,True,-1,'NaN','Infinity','texto']:
            self.assertIsNone(number(value))
        self.assertEqual(number('0'),0)

    def test_public_market_projection_no_mutation_or_secret(self):
        from tools.build_match_cards import odds_projection
        m={'match':'A vs B','all_markets':[{'key':'BTTS:YES','market':'Ambos anotan',
            'probability':0.7,'api_queried_at':'2026-11-01T12:00:00Z','secret':'private'}]}
        original=copy.deepcopy(m)
        out=odds_projection({},m)
        self.assertEqual(m,original)
        self.assertNotIn('secret',out[0])
        self.assertEqual(out[0]['api_queried_at'],'2026-11-01T12:00:00Z')

    def test_render_script_termination_is_escaped(self):
        import tools.build_match_cards as builder
        old=builder.ROOT
        try:
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory);(root/'outputs').mkdir();(root/'dashboard').mkdir()
                (root/'outputs/match_cards.json').write_text(json.dumps({'text':'</script><script>bad()</script>'}),encoding='utf-8')
                (root/'dashboard/match_cards.html').write_text('__MATCH_CARDS_DATA__',encoding='utf-8')
                builder.ROOT=root;builder.render()
                self.assertNotIn('</script>',(root/'fichas.html').read_text(encoding='utf-8'))
        finally: builder.ROOT=old

    def test_api_aggregate_metric_samples(self):
        from apis.football_api import FootballAPI
        rows=[]
        for fid,data in [(1,{'Total Shots':0}),(2,{'Corner Kicks':4})]:
            for row in stats(fid,data): row['_fixture_id']=fid;rows.append(row)
        result=FootballAPI()._aggregate_fixture_statistics(rows,10)
        self.assertEqual(result['shots_total_for_avg'],0)
        self.assertEqual(result['metric_samples']['shots_total_for'],1)
        self.assertIsNone(result['yellow_cards_avg'])


if __name__=='__main__': unittest.main()
