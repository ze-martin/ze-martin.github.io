"""Build a separate, sanitized match dashboard; no odds requests or pick selection."""
import argparse
from contextlib import closing
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.match_profiles import METRICS, history_before, instant, profile, referee_profile

PUBLIC_FILES = ['fichas.html', 'outputs/match_cards.json']

def check_manual_enrichment_reserve(reserve=1000):
    """Do not let optional deep profiles consume the closing budget for reports."""
    limit=os.getenv('APUESTAS_MANUAL_REQUEST_LIMIT')
    if not limit:return
    path=ROOT/'data/manual_request_budget.sqlite'
    if not path.exists():raise RuntimeError('Presupuesto manual no verificable para ampliar fichas')
    with closing(sqlite3.connect(path,timeout=30))as connection:
        used=connection.execute('SELECT count(*)FROM requests WHERE day=?',
            (datetime.now(timezone.utc).date().isoformat(),)).fetchone()[0]
    if int(limit)-used<reserve:
        raise RuntimeError('Reserva manual para cierre: ficha ampliada pendiente, sin inventar métricas')


def market_label(key, fallback):
    from analysis.market_extensions import label
    extended=label(key)
    if extended:return extended
    family, _, selection = str(key).partition(':')
    names = {'DOUBLE_CHANCE': 'Doble oportunidad', '1X2':'Resultado', 'BTTS':'Ambos anotan',
             'TOTALS':'Goles totales', 'FIRST_HALF_TOTALS':'Goles del primer tiempo',
             'TEAM_TOTAL_HOME':'Goles del local', 'TEAM_TOTAL_AWAY':'Goles del visitante',
             'CORNERS_TOTALS':'Córners totales', 'CORNERS_HOME':'Córners del local',
             'CORNERS_AWAY':'Córners del visitante', 'SHOTS_TOTAL':'Remates totales',
             'SHOTS_ON_TARGET_TOTAL':'Tiros al arco totales', 'CARDS_TOTALS':'Amarillas totales',
             'CARDS_HOME':'Amarillas del local', 'CARDS_AWAY':'Amarillas del visitante'}
    if family not in names: return fallback
    choices={'1X':'Local o empate','X2':'Visitante o empate','12':'Local o visitante',
             'HOME':'Local','AWAY':'Visitante','DRAW':'Empate','YES':'Sí','NO':'No'}
    text=choices.get(selection,selection.replace('OVER_','Más de ').replace('UNDER_','Menos de ').replace('_',','))
    return names[family]+' · '+text


def without_nulls(value):
    if isinstance(value,dict): return {k:without_nulls(v) for k,v in value.items() if v is not None}
    if isinstance(value,list): return [without_nulls(v) for v in value]
    return value


def render(destination=None):
    data = json.loads((ROOT/'outputs/match_cards.json').read_text(encoding='utf-8'))
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', '\\u003c').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    template = (ROOT/'dashboard/match_cards.html').read_text(encoding='utf-8')
    (destination or ROOT/'fichas.html').write_text(template.replace('__MATCH_CARDS_DATA__', payload), encoding='utf-8')


def request(endpoint, params, final=None):
    from config import load_environment
    from apis.football_api import FootballAPI
    load_environment(ROOT/'.env')
    api = FootballAPI()
    api.cache_enabled = bool(final)
    if final:
        api.allow_final_history_cache(final)
    try:
        payload = api._api_get(endpoint, params)
        if payload.get('errors'):
            return {'items': [], 'error': 'Proveedor devolvió un error en '+endpoint}
        return {'items': payload.get('response', []), 'queried_at': datetime.now(timezone.utc).isoformat()}
    except Exception as error:
        # Never print request URLs or credentials.
        return {'items': [], 'error': 'Consulta no disponible: '+endpoint+' ('+type(error).__name__+')'}


def parallel(tasks):
    result = {}
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(request, *args): key for key,args in tasks.items()}
        for future in as_completed(jobs):
            result[jobs[future]] = future.result()
    return result


def odds_projection(data, match):
    audit = {q['key']: q for q in data.get('api_odds_observed_audit', []) if q.get('partido') == match['match']}
    result = []
    for m in match.get('all_markets', []):
        a = audit.get(m['key'], {})
        # Explicit allowlist: no raw source payload or private paths.
        result.append({k:m.get(k) for k in ['key','market','probability','fair_odds','odds_api','ev_api',
            'bookmaker_api','api_provider_updated_at','api_queried_at','odds_betano','ev_betano',
            'betano_observed_at','betano_source_url','betano_provenance','sample_min','calibration_status',
            'selection_role','model_preview_role','selection_reasons','value_warning','outcome_probabilities','equivalent_market','probability_definition','market_validation'] } | {
            'api_observed': a.get('cuota_observada'), 'api_book_observed':a.get('casa'),
            'api_updated_observed':a.get('actualizacion_proveedor'), 'api_query_observed':a.get('consulta'),
            'api_state':a.get('estado'), 'market':market_label(m['key'],m.get('market'))})
    return result


def player_projection(match):
    analysis = match.get('player_analysis') or {}
    options = analysis.get('options', []) if isinstance(analysis, dict) else []
    return [{k:p.get(k) for k in ['player','team','market','metric','observed_games','observed_minutes',
        'total','last3','per90','starter_confirmed','role','sample_sufficient','availability_note','player_forecast']} for p in options]


def build(sources, enrich=False, refresh_status=False):
    os.environ.setdefault('APUESTAS_MANUAL_REQUEST_LIMIT','5000')
    os.environ['APUESTAS_HISTORICAL_CACHE_ONLY'] = '1'
    existing_path = ROOT/'outputs/match_cards.json'
    previous = json.loads(existing_path.read_text(encoding='utf-8')) if existing_path.exists() else {'matches':[]}
    records = {str(m['id']):m for m in previous['matches']}
    inputs = []
    for source in sources:
        data = json.loads(Path(source).read_text(encoding='utf-8'))
        fingerprint = hashlib.sha256(Path(source).read_bytes()).hexdigest()
        for m in data['results']:
            inputs.append((data,m,fingerprint))
    pending = [(d,m,h) for d,m,h in inputs if enrich and records.get(str(m['match_id']),{}).get('source_hash') != h]
    fixtures = {}; fixture_times = {}; teamhist = {}; leaguehist = {}; standings = {}; squads = {}; stats = {}; errors = []
    if pending:
        check_manual_enrichment_reserve()
        status = request('status', {})
        state = status.get('items', {})
        if status.get('error') or not state.get('subscription',{}).get('active'):
            raise RuntimeError('No se acreditó suscripción API activa; no iniciar enriquecimiento.')
        quota = state.get('requests', {})
        if quota.get('limit_day',0) - quota.get('current',0) < 1500:
            raise RuntimeError('Reserva API insuficiente para enriquecer fichas; conservar datos existentes.')
        dates = sorted({m['date_lima'] for _,m,_ in pending})
        for day in dates:
            response = request('fixtures', {'date':day, 'timezone':'America/Lima'})
            errors.extend([response['error']] if response.get('error') else [])
            fixtures.update({str(f['fixture']['id']):f for f in response['items']})
            fixture_times.update({str(f['fixture']['id']):response.get('queried_at') for f in response['items']})
        tasks = {}
        for _,m,_ in pending:
            f = fixtures.get(str(m['match_id']))
            if f:
                league = f['league']
                tasks[('league',league['id'],league['season'])] = ('fixtures', {'league':league['id'],'season':league['season']})
                tasks[('table',league['id'],league['season'])] = ('standings', {'league':league['id'],'season':league['season']})
                tasks[('injuries',str(m['match_id']))] = ('injuries', {'fixture':int(m['match_id'])})
                tasks[('lineups',str(m['match_id']))] = ('fixtures/lineups', {'fixture':int(m['match_id'])})
                for side in ('home','away'):
                    tid = f['teams'][side]['id']
                    tasks[('team',tid)] = ('fixtures', {'team':tid,'last':40})
        fetched = parallel(tasks)
        for key,r in fetched.items():
            if r.get('error'): errors.append(r['error'])
            if key[0]=='team': teamhist[key[1]] = r['items']
            elif key[0]=='league': leaguehist[key[1:]] = r['items']
            elif key[0]=='table': standings[key[1:]] = r['items']
            else: squads[key] = r
        needed = {}
        for data,m,_ in pending:
            f = fixtures.get(str(m['match_id']))
            if not f: continue
            cutoff = min(filter(None,[instant(m.get('manual_review_completed_at') or data.get('manual_review_completed_at') or data['generated_at']),instant(m['kickoff_lima'])])).isoformat()
            leaguegames = leaguehist.get((f['league']['id'],f['league']['season']),[])
            for side in ('home','away'):
                tid=f['teams'][side]['id']
                games=history_before(teamhist.get(tid,[]),cutoff,tid)[:10]
                venue=history_before(leaguegames,cutoff,tid,side)[:10]
                for g in games+venue: needed[str(g['fixture']['id'])]=g
            ref = f['fixture'].get('referee')
            if ref:
                for g in [g for g in history_before(leaguegames,cutoff) if str(g['fixture'].get('referee','')).strip().casefold()==ref.strip().casefold()][:10]:
                    needed[str(g['fixture']['id'])]=g
        print('Fichas: '+str(len(pending))+' partidos; '+str(len(needed))+' históricos únicos (se reutiliza únicamente caché final válida).',flush=True)
        fetched = parallel({fid:('fixtures/statistics', {'fixture':int(fid)},g) for fid,g in needed.items()})
        stats = {fid:r['items'] for fid,r in fetched.items()}
        errors.extend(r['error'] for r in fetched.values() if r.get('error'))
    now = datetime.now(timezone.utc).isoformat()
    for data,m,digest in inputs:
        mid=str(m['match_id'])
        old=records.get(mid,{})
        audit=m.get('model_audit',{})
        record = {'id':mid,'match':m['match'],'day':m['date_lima'],'kickoff':m['kickoff_lima'],
            'context_notice':m.get('manual_context_notice'),
            'league':m.get('league_api_name') or m['league'],'country':m.get('league_country'),
            'cut':m.get('manual_review_completed_at') or data.get('manual_review_completed_at') or data['generated_at'], 'model_version':data.get('model_version'),
            'source_hash':digest, 'model_audit':audit,'markets':odds_projection(data,m),'players':player_projection(m),
            'context':{k:m.get('context_assessment',{}).get(k) for k in ['state','reasons','warnings','news_findings']},
            'news_sources':[u for u in m.get('context_assessment',{}).get('news_sources',[]) if isinstance(u,str) and u.startswith('https://')],
            'lineups': {s:{k:m.get('squad_context',{}).get('sides',{}).get(s,{}).get(k)
                for k in ['team','confirmed','changes','missing_usual','note']} for s in ['home','away']},
            'context_at':m.get('squad_context',{}).get('queried_at'),
            'principal':{k:m['recommended_pick'].get(k) for k in ['key','market','probability']} if m.get('recommended_pick') else None,
            'preview':{k:m['model_preview_pick'].get(k) for k in ['key','market','probability']} if m.get('model_preview_pick') else None,
            'report_url':'reports/protocolo_'+m['date_lima'].replace('-','')+'_full_pc.html'}
        for name in ['principal','preview']:
            if record.get(name): record[name]['market']=market_label(record[name]['key'],record[name].get('market'))
        if old.get('profile'):
            record['profile']=old['profile']
        f=fixtures.get(mid)
        if f:
            cut=min(instant(record['cut']),instant(record['kickoff'])).isoformat()
            leaguegames=leaguehist.get((f['league']['id'],f['league']['season']),[])
            sports={'built_at':now, 'cutoff':cut, 'source':'API-Football fixtures + fixtures/statistics',
                    'current':{'status':f['fixture']['status']['short'],'score':f.get('goals'), 'queried_at':fixture_times.get(mid)},'teams':{}}
            for side in ('home','away'):
                tid=f['teams'][side]['id']
                recent=history_before(teamhist.get(tid,[]),cut,tid)[:10]
                season=history_before(leaguegames,cut,tid)
                venue=history_before(leaguegames,cut,tid,side)[:10]
                sports['teams'][side]={'id':tid,'name':f['teams'][side]['name'],
                    'recent':profile(recent,stats,tid), 'venue':profile(venue,stats,tid),
                    'season_results':profile(season,{},tid),
                    'rest_hours':round((instant(record['kickoff'])-instant(recent[0]['fixture']['date'])).total_seconds()/3600,1) if recent else None}
            sports['referee']=referee_profile(f['fixture'].get('referee'),leaguegames,stats,cut,f['league'].get('country'))
            ids={f['teams'][s]['id'] for s in ('home','away')}
            sports['standings_current']=[]
            for league in standings.get((f['league']['id'],f['league']['season']),[]):
                for group in league.get('league',{}).get('standings',[]):
                    for row in group:
                        if row.get('team',{}).get('id') in ids:
                            sports['standings_current'].append({k:row.get(k) for k in ['rank','team','points','goalsDiff','form','group','all','home','away','update']})
            sports['injuries_current']=[{'team':r.get('team',{}).get('name'),
                'player':r.get('player',{}).get('name'),'reason':r.get('player',{}).get('reason'),
                'type':r.get('player',{}).get('type')} for r in squads.get(('injuries',mid),{}).get('items',[])]
            sports['lineups_current']=[{'team':r.get('team',{}).get('name'),'formation':r.get('formation'),
                'starters':[p.get('player',{}).get('name') for p in r.get('startXI',[])]}
                for r in squads.get(('lineups',mid),{}).get('items',[])]
            sports['squad_errors']=[r['error'] for kind in ['injuries','lineups']
                if (r:=squads.get((kind,mid),{})).get('error')]
            sports['venue']=f['fixture'].get('venue',{})
            sports['note']='Estadística descriptiva reconstruida después del corte; no es una nueva predicción. Temporada: resultados de esta competición; reciente: hasta 10 de todas las competiciones; sede: hasta 10 de esta competición. Se excluyen estadísticas ampliadas con prórroga.'
            record['profile']=sports
        records[mid]=record
    if refresh_status:
        for day in sorted({r['day'] for r in records.values()}):
            response=request('fixtures',{'date':day,'timezone':'America/Lima'})
            if response.get('error'): errors.append(response['error'])
            for fixture in response['items']:
                mid=str(fixture['fixture']['id'])
                if mid in records and records[mid].get('profile'):
                    code=fixture['fixture']['status']['short']
                    label={'NS':'Programado · no iniciado','FT':'Finalizado','AET':'Finalizado con prórroga',
                           'PEN':'Finalizado por penales','PST':'Pospuesto','CANC':'Cancelado',
                           '1H':'En juego · primer tiempo','2H':'En juego · segundo tiempo','HT':'Descanso'}.get(code,code)
                    goals=fixture.get('goals',{})
                    if goals.get('home') is not None:
                        label+=' · '+str(goals['home'])+'–'+str(goals.get('away','—'))
                    records[mid]['profile']['current']={'status':label,'status_code':code,'score':goals,
                        'queried_at':response.get('queried_at')}
    days=sorted({r['day'] for r in records.values()},reverse=True)[:30]
    output={'schema':'match-cards-v1','built_at':now,'metrics':METRICS,'errors':sorted(set(errors)),
            'matches':sorted([r for r in records.values() if r['day'] in days], key=lambda r:r['kickoff'])}
    existing_path.parent.mkdir(exist_ok=True)
    existing_path.write_text(json.dumps(without_nulls(output),ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8')
    render()
    return PUBLIC_FILES


def add_home_link():
    """Preserve the remote archive; add one independent entry point."""
    from bs4 import BeautifulSoup
    subprocess.run(['git','fetch','origin','main'],cwd=ROOT,check=True,capture_output=True)
    remote=subprocess.run(['git','show','origin/main:index.html'],cwd=ROOT,check=True,capture_output=True).stdout.decode('utf-8')
    soup=BeautifulSoup(remote,'html.parser')
    if not soup.select_one('a[href="fichas.html"]'):
        section=BeautifulSoup('<section class="card"><h2>Ficha por partido</h2><p class="meta">Comparaciones, xG, forma, plantilla, árbitro y mercados originales con sus muestras y relojes.</p><a class="primary" href="fichas.html">Abrir fichas de partidos</a></section>','html.parser')
        soup.select_one('main').insert(0,section)
    (ROOT/'index.html').write_text(str(soup),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--sources',nargs='*',type=Path,default=[])
    parser.add_argument('--enrich',action='store_true')
    parser.add_argument('--render-only',action='store_true')
    parser.add_argument('--refresh-status',action='store_true')
    args=parser.parse_args()
    if args.render_only: render()
    else:
        build(args.sources,args.enrich,args.refresh_status)
        print('Fichas generadas sin modificar snapshots, picks, tareas ni Telegram.')
