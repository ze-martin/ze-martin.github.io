"""Private training pipeline and read-only experimental XI projection."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,os,sqlite3
from analysis.xi_model import instant,train,predict,VERSION

ROOT=Path(__file__).resolve().parents[1]

class ManualTrainingBudgetUnavailable(ValueError):
    """Safe, non-secret explanation for an omitted optional experiment."""
    manual_training_budget_unavailable=True

def _api():
    from config import load_environment
    from apis.football_api import FootballAPI
    load_environment(ROOT/'.env');a=FootballAPI();a.cache_enabled=False
    return a

def _recent(args):
    tid,cutoff,*size=args;a=_api();p=a._api_get('fixtures',{'team':tid,'last':size[0] if size else 24,'status':'FT','timezone':'America/Lima'})
    if p.get('errors'):raise ValueError('Calendario histórico no verificable para '+str(tid))
    return [f for f in p.get('response',[]) if f['fixture']['status']['short']=='FT' and
            (instant(cutoff)-instant(f['fixture']['date'])).total_seconds()>=10800]

def _lineup(f):
    p=_api()._api_get('fixtures/lineups',{'fixture':f['fixture']['id']})
    if p.get('errors'):return None
    r={'fixture_id':f['fixture']['id'],'kickoff':f['fixture']['date'],'league_id':f['league']['id']}
    for side in ('home','away'):
        team=f['teams'][side]['id'];rows=[x for x in p.get('response',[]) if x.get('team',{}).get('id')==team]
        if len(rows)!=1:return None
        xi=[x.get('player',{}).get('id') for x in rows[0].get('startXI',[])]
        if len(xi)!=11 or len(set(xi))!=11 or None in xi:return None
        r[side+'_id']=team;r[side+'_xi']=xi;r[side+'_goals']=f.get('goals',{}).get(side)
        if r[side+'_goals'] is None:return None
    return r

def _context(f):
    from services.squad_context import collect
    c=collect(_api(),f)
    return str(f['fixture']['id']),{'version':'lineup-scenarios-v1','queried_at':c['queried_at'],
        'injuries_queried_at':c['injuries_queried_at'],'errors':c['errors'],'news':c['news'],
        'sides':{s:{'team':v['team'],**v['probable_lineup']} for s,v in c['sides'].items()}}

def pending_fixtures(fixtures, cutoff):
    """Keep a daily report intact, but fit/project only future NS fixtures."""
    return [f for f in fixtures if f['fixture']['status']['short']=='NS'
            and instant(f['fixture']['date'])>instant(cutoff)]

def check_manual_training_reserve(estimate, reserve=1500):
    """Optional XI training must leave the configured manual closing budget intact."""
    configured=os.getenv('APUESTAS_MANUAL_REQUEST_LIMIT')
    if not configured:return
    limit=int(configured)
    path=ROOT/'data/manual_request_budget.sqlite'
    if not path.exists():raise ManualTrainingBudgetUnavailable('Presupuesto manual no verificable antes del entrenamiento XI')
    with closing(sqlite3.connect(path,timeout=30)) as connection:
        used=connection.execute('SELECT count(*) FROM requests WHERE day=?',
            (datetime.now(timezone.utc).date().isoformat(),)).fetchone()[0]
    if limit-used < estimate+reserve:
        raise ManualTrainingBudgetUnavailable('Reserva manual insuficiente para XI experimental; conservar consultas para el protocolo y cierre')

def prepare(data):
    """Fit before the final quote capture; never query bookmakers here."""
    cutoff=datetime.now(timezone.utc).isoformat();a=_api()
    status=a._api_get('status',{}).get('response',{}).get('requests',{})
    if status.get('limit_day',0)-status.get('current',0)<2100:
        raise ValueError('Reserva API insuficiente para entrenar sin comprometer el servicio')
    day=data['results'][0]['date_lima']
    p=a._api_get('fixtures',{'date':day,'timezone':'America/Lima'})
    if p.get('errors'):raise ValueError('Calendario actual no verificable')
    wanted={str(m['match_id']):m for m in data['results']}
    fixtures=[f for f in p.get('response',[]) if str(f['fixture']['id']) in wanted]
    if len(fixtures)!=len(wanted):raise ValueError('Alcance de fixtures distinto del snapshot')
    for f in fixtures:
        m=wanted[str(f['fixture']['id'])]
        if instant(m['kickoff_lima'])!=instant(f['fixture']['date']):raise ValueError('Horario modificado: requiere protocolo nuevo')
    excluded=len(fixtures)
    fixtures=pending_fixtures(fixtures,cutoff)
    excluded-=len(fixtures)
    if not fixtures:raise ValueError('Sin eventos pendientes para el experimento prepartido')
    for f in fixtures:
        m=wanted[str(f['fixture']['id'])]
        for side in ('home','away'):
            original=(m.get('squad_context',{}).get('sides',{}).get(side) or {}).get('team_id')
            if original!=f['teams'][side]['id']:raise ValueError('Identidad/localía distinta o no verificable en el snapshot')
    teams=sorted({f['teams'][s]['id'] for f in fixtures for s in ('home','away')})
    history_size=max(24,min(60,(120+len(teams)-1)//len(teams)))
    estimate=(history_size+1)*len(teams)+16*len(fixtures)
    check_manual_training_reserve(estimate)
    if status['limit_day']-status['current']<estimate+1500:
        raise ValueError('Presupuesto insuficiente para el tamaño de este lote y la reserva API')
    with ProcessPoolExecutor(max_workers=4) as pool:
        histories=list(pool.map(_recent,[(tid,cutoff,history_size) for tid in teams]))
        raw={str(f['fixture']['id']):f for rows in histories for f in rows}
        records=[r for r in pool.map(_lineup,raw.values()) if r is not None]
    print('XI entrenamiento: '+str(len(records))+' partidos con 22 titulares oficiales; '+str(len(raw)-len(records))+' descartados por cobertura.',flush=True)
    artifact=train(records,cutoff)
    artifact['fixtures']={str(f['fixture']['id']):{'home_id':f['teams']['home']['id'],'away_id':f['teams']['away']['id'],'league_id':f['league']['id']} for f in fixtures}
    artifact['audit']['excluded_lineup_coverage']=len(raw)-len(records)
    artifact['audit']['excluded_started_or_non_pending']=excluded
    encoded=json.dumps(records,sort_keys=True,separators=(',',':'))
    digest=hashlib.sha256(encoded.encode()).hexdigest()
    artifact['audit']['dataset_sha256']=digest
    directory=ROOT/'data/xi_models'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');directory.mkdir(parents=True,exist_ok=False)
    with (directory/'training.json').open('x',encoding='utf-8') as f:f.write(encoded)
    model_path=directory/'model.json'
    with model_path.open('x',encoding='utf-8') as f:json.dump(artifact,f,ensure_ascii=False)
    data['xi_model_private']=str(model_path)
    data['xi_experiment_audit']=artifact['audit']
    with ProcessPoolExecutor(max_workers=4) as pool:contexts=dict(pool.map(_context,fixtures))
    for m in data['results']:
        if str(m['match_id']) in contexts:m['lineup_scenarios']=contexts[str(m['match_id'])]
    data['xi_experiment_enabled']=True
    return attach(data)

def attach(data):
    if not data.get('xi_experiment_enabled') or data.get('automatic_min_probability') is not None:return data
    try:
        path=Path(data['xi_model_private']).resolve();private=(ROOT/'data/xi_models').resolve()
        if not path.is_relative_to(private):raise ValueError('Artefacto fuera del directorio privado')
        artifact=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,KeyError,ValueError):return data
    for m in data.get('results',[]):
        pick=m.get('recommended_pick') or m.get('model_preview_pick')
        base={'version':VERSION,'status':'No calculada','probability':None,
              'original_probability':pick.get('probability') if pick else None,
              'market_key':pick.get('key') if pick else None,'cutoff_training':artifact['cutoff'],
              'computed_at':datetime.now(timezone.utc).isoformat(),'calibration_validated':False,
              'operational_policy_enabled':False,'reason':None,'scenarios':[]}
        try:
            if not pick:raise ValueError('Sin pick principal original para comparar')
            if instant(m['kickoff_lima'])<=datetime.now(timezone.utc):raise ValueError('Partido iniciado: no es probabilidad en vivo')
            context=m.get('lineup_scenarios') or {}
            if context.get('errors'):raise ValueError('Contexto con errores de cobertura')
            for k in ('queried_at','injuries_queried_at'):
                if not 0<=(datetime.now(timezone.utc)-instant(context[k])).total_seconds()<=600:
                    raise ValueError('Contexto XI vencido: requiere consulta nueva')
            fixture=artifact['fixtures'][str(m['match_id'])]
            sides=context['sides']
            if any(sides[s].get('confirmed_availability_conflicts') for s in ('home','away')):
                raise ValueError('Once oficial contradice bajas: revisar fuentes')
            combos=[('Base sin dudas habilitadas','base','base')]
            if sides['home'].get('if_doubts_cleared'):combos.append(('Si se habilitan dudas locales','if_doubts_cleared','base'))
            if sides['away'].get('if_doubts_cleared'):combos.append(('Si se habilitan dudas visitantes','base','if_doubts_cleared'))
            if len(combos)==3:combos.append(('Si se habilitan dudas de ambos','if_doubts_cleared','if_doubts_cleared'))
            for title,hkey,akey in combos:
                entry={'label':title,'probability':None}
                try:
                    hx=sides['home'][hkey];ax=sides['away'][akey]
                    hp=sides['home'].get('confirmed_ids') or [p['id'] for p in hx['players']]
                    ap=sides['away'].get('confirmed_ids') or [p['id'] for p in ax['players']]
                    if len(hp)!=11 or len(ap)!=11:raise ValueError('XI incompleto: no se inventan titulares')
                    entry.update(predict(artifact,fixture,pick['key'],hp,ap),home_xi=hp,away_xi=ap)
                except (KeyError,ValueError) as error:entry['reason']=str(error)
                base['scenarios'].append(entry)
            chosen=base['scenarios'][0]
            if chosen['probability'] is None:raise ValueError(chosen.get('reason','Escenario base no calculable'))
            base.update(probability=chosen['probability'],expected_home_goals=chosen['expected_home_goals'],
                        expected_away_goals=chosen['expected_away_goals'],status='Experimental · XI confirmado' if all(sides[s].get('confirmed_ids') for s in ('home','away')) else 'Experimental · XI probable/mixto',
                        context_queried_at=context.get('queried_at'),original_probability=pick['probability'],
                        delta_probability=chosen['probability']-pick['probability'])
        except (KeyError,ValueError) as error:base['reason']=str(error)
        base['notice']='Modelo alternativo de goles condicionado a jugadores; la diferencia también refleja otro modelo/ajuste, no un efecto causal aislado del XI. No altera pick, EV, U ni Telegram. Escenarios sin pesos: no son una mezcla probabilística.'
        m['xi_prediction']=base
    return data
