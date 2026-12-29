"""Finish a manual protocol on this WS without probing restricted Betano."""
import argparse
import csv
from datetime import date, datetime, timezone
import html
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import os
import time
import uuid
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from config import load_environment
from analysis.automatic_quote_safety import filter_automatic_quotes
from analysis.policy import apply_policy
from tools.enrich_protocol_with_betano import enrich_data
from tools.publish_automatic_page import publish


def organize_audit(path):
    text=path.read_text(encoding='utf-8')
    text=text.replace('<section class="card"><h2>Cuotas API observadas y sus dos relojes</h2>',
                      '<section class="card panel" data-view="auditoria" hidden><h2>Cuotas API observadas y sus dos relojes</h2>')
    path.write_text(text,encoding='utf-8')


def compact_public_report(report):
    """Keep every dashboard row, not duplicated histories or private metadata."""
    match_fields=('match','league','kickoff_lima','time_lima','bookmaker','fixture_status',
                  'pre_match_eligible','note','betano_coverage_status','recommended_pick','alternative_picks',
                  'selection_status','context_assessment')
    match_fields+=('model_preview_pick','model_preview_alternatives','model_preview_notice','published_pick_reference','unit_recommendation','lineup_scenarios','xi_prediction')
    market_fields=('key','selection_role','probability','bookmaker_api','odds_api','odds','ev_api','ev',
                   'odds_betano','ev_betano','selection_reasons')
    market_fields+=('market','outcome_probabilities','equivalent_market','market_validation','market_extension_version','probability_definition')
    player_fields=('player','market','metric','appearances','minutes','last3','per90','p_if_60_minutes',
                   'p_if_90_minutes','api_quotes','starter_confirmed','sample_sufficient','availability_note','status')
    player_fields+=('player_forecast',)
    matches=[]
    for match in report.get('results',[]):
        public={k:match[k] for k in match_fields if k in match}
        public['all_markets']=[{k:m[k] for k in market_fields if k in m} for m in match.get('all_markets',[])]
        public['player_analysis']={'options':[{k:p[k] for k in player_fields if k in p}
                                            for p in (match.get('player_analysis') or {}).get('options',[])]}
        matches.append(public)
    return {**{k:v for k,v in report.items() if k not in {'results','xi_model_private'}},'results':matches}


def day_quote_map(api,day,fixtures):
    """Same exact bookmaker parser, fetched by league to avoid duplicate calls."""
    groups={}
    for f in fixtures:
        groups.setdefault((f['league']['id'],f['league']['season']),[]).append(f)
    quotes={}
    for (league,season),matches in groups.items():
        wanted={str(f['fixture']['id']) for f in matches}
        try:
            params={'date':day,'league':league,'season':season,'timezone':'America/Lima','page':1}
            first=api._api_get('odds',params)
            first_at=datetime.now(timezone.utc).isoformat()
            if first.get('errors'):raise RuntimeError('Cuotas de liga no disponibles')
            total=max(1,int((first.get('paging') or {}).get('total') or 1))
            if total>max(2,len(wanted)):raise RuntimeError('Paginación de cuotas inesperada')
            for page in range(1,total+1):
                payload=first if page==1 else api._api_get('odds',{**params,'page':page})
                at=first_at if page==1 else datetime.now(timezone.utc).isoformat()
                if payload.get('errors'):raise RuntimeError('Página de cuotas no verificable')
                for item in payload.get('response',[]):
                    fid=str(item.get('fixture',{}).get('id'))
                    if fid not in wanted:continue
                    for book in item.get('bookmakers',[]):
                        parsed=api._markets_from_api_bookmaker(book)
                        if parsed:
                            parsed.update(provider_updated_at=item.get('update'),queried_at=at)
                            quotes[fid]=parsed
                            break
        except Exception:
            pass  # Verify unmatched fixtures directly, without inventing prices.
        for f in matches:
            fid=str(f['fixture']['id'])
            if fid not in quotes:quotes[fid]=api._api_fixture_odds(fid) or {}
    return quotes


def update_dashboard(day, data, url):
    """Preserve remote aggregate history; publish no private databases or tickets."""
    def remote(name):
        result=subprocess.run(['git','show','origin/main:'+name],cwd=ROOT,capture_output=True,check=True)
        return result.stdout.decode('utf-8')
    portable=json.loads(remote('outputs/dashboard_data.json'))
    performance_text=remote('outputs/performance_summary.json')
    performance=json.loads(performance_text)
    reports=[r for r in portable.get('reports',[]) if r.get('date')!=day]
    reports.append({'date':day,'url':url,'results':data['results'],
                    'selection_policy':data.get('selection_policy','Histórica'),
                    'version':data.get('model_version','legacy-exact-v1'),
                    'calibration':data.get('calibration_status','No validada')})
    reports=sorted(reports,key=lambda r:r.get('date',''),reverse=True)[:2]
    reports=[compact_public_report(r) for r in reports]
    public={'reports':reports,'performance':performance}
    encoded=json.dumps(public,ensure_ascii=False)
    if len(encoded.encode('utf-8'))>90*1024*1024:
        raise RuntimeError('Dashboard público supera el tamaño seguro; conservar informes sin truncar datos')
    (ROOT/'outputs/dashboard_data.json').write_text(encoded,encoding='utf-8')
    for name in ('outputs/performance_summary.json','performance_summary.json'):
        (ROOT/name).write_text(performance_text,encoding='utf-8')
    template=(ROOT/'dashboard/public.html').read_text(encoding='utf-8')
    if '__DASHBOARD_DATA__' not in template:
        raise RuntimeError('Plantilla pública de dashboard no reconocida')
    rendered=template.replace('__DASHBOARD_DATA__',encoded.replace('<','\\u003c'))
    temporary=ROOT/'site'/('dashboard_'+uuid.uuid4().hex+'.html')
    temporary.parent.mkdir(parents=True,exist_ok=True)
    with temporary.open('x',encoding='utf-8') as f:f.write(rendered)
    for attempt in range(6):
        try:
            os.replace(temporary,ROOT/'dashboard.html')
            break
        except OSError:
            if attempt==5:raise
            time.sleep(1)
    return ['dashboard.html','dashboard/public.html','outputs/dashboard_data.json','outputs/performance_summary.json','performance_summary.json']


def run(source, day, prepare_only=False):
    load_environment(ROOT/'.env')
    raw=json.loads(source.read_text(encoding='utf-8'))
    if not raw.get('results'):
        raise RuntimeError('Sin partidos; no se inventa un protocolo')
    scope=json.loads((ROOT/'config/manual_leagues.json').read_text(encoding='utf-8'))
    if scope.get('publication_scope','manual')=='manual':
        from apis.football_api import FootballAPI
        calendar=FootballAPI()._api_get('fixtures',{'date':day,'timezone':'America/Lima'})
        if calendar.get('errors'):raise RuntimeError('No se pudo validar el alcance manual')
        wanted={str(f['fixture']['id']) for f in calendar.get('response',[]) if f['league']['id'] in scope['leagues']}
        rows=[r for r in raw['results'] if str(r['match_id']) in wanted]
        if {str(r['match_id']) for r in rows}!=wanted:
            raise RuntimeError('El protocolo base no cubre todos los fixtures manuales')
        raw['discovery_matches']=len(raw['results'])
        raw['results']=rows;raw['matches']=len(rows);raw['leagues']=list(map(str,scope['leagues']))
        raw['manual_scope']='Alcance documentado de AGENTS.md más Copa del Rey'
        for i,row in enumerate(rows,1):row['selection_number']=i
        print(f'Alcance manual confirmado: {len(rows)} partidos para {day}',flush=True)
    target=source.with_name(source.stem+'_restricted_review.json')
    with target.open('x',encoding='utf-8') as f:
        json.dump(raw,f,ensure_ascii=False)
    subprocess.run([sys.executable,'tools/parallel_protocol_stage.py','--players','--source',str(target),'--output',str(target)],
                   cwd=ROOT,check=True,timeout=1800)
    raw=json.loads(target.read_text(encoding='utf-8'))
    # Train optional display-only XI model BEFORE the final quote refresh.
    try:
        from services.xi_experiment import prepare
        raw=prepare(raw)
    except Exception as error:
        reason=(str(error) if getattr(error,'manual_training_budget_unavailable',False) else
                type(error).__name__+': modelo sin ajuste verificable; no se inventan probabilidades')
        raw['xi_experiment_audit']={'status':'No calculada','reason':reason}
        print('Experimento XI no disponible: '+type(error).__name__,flush=True)
    # Refresh odds after player enrichment, not only at the start of a long run.
    from apis.football_api import FootballAPI
    from tools.generate_protocol_probabilities import recommendation_score
    api=FootballAPI()
    calendar=api._api_get('fixtures',{'date':day,'timezone':'America/Lima'})
    if calendar.get('errors') or not isinstance(calendar.get('response'),list):
        raise RuntimeError('No se pudo revalidar el calendario del informe')
    wanted={str(m['match_id']) for m in raw['results']}
    fixture_map={str(f['fixture']['id']):f for f in calendar['response'] if str(f['fixture']['id']) in wanted}
    prices=day_quote_map(api,day,list(fixture_map.values()))
    for match in raw['results']:
        fixture=fixture_map.get(str(match['match_id']))
        if fixture is None:
            fixtures=api._api_get('fixtures',{'id':match['match_id']})
            if fixtures.get('errors') or len(fixtures.get('response',[]))!=1:
                raise RuntimeError('No se pudo revalidar el estado del partido')
            fixture=fixtures['response'][0]
        from tools.build_automatic_page import COUNTRIES, STATES
        country=fixture['league'].get('country') or 'País no informado'
        match['league_api_name']=fixture['league']['name']
        match['league_country']=country
        match['league']=COUNTRIES.get(country,country)+' · '+fixture['league']['name']
        match['fixture_status']=fixture['fixture']['status']['short']
        kickoff=datetime.fromisoformat(fixture['fixture']['date'].replace('Z','+00:00'))
        match['kickoff_lima']=kickoff.astimezone(ZoneInfo('America/Lima')).isoformat()
        match['time_lima']=kickoff.astimezone(ZoneInfo('America/Lima')).strftime('%H:%M')
        match['pre_match_eligible']=match['fixture_status']=='NS' and kickoff>datetime.now(timezone.utc)
        if not match['pre_match_eligible']:
            goals=fixture.get('goals',{})
            score=f"{goals['home']}-{goals['away']}" if goals.get('home') is not None and goals.get('away') is not None else 'sin marcador disponible'
            state=STATES.get(match['fixture_status'],match['fixture_status'])
            match['note']=f"Estado al corte: {state} ({match['fixture_status']}); {score}. Sin picks ni EV prepartido."
        current=prices.get(str(match['match_id'])) or {}
        match['bookmaker']=current.get('bookmaker','Sin cuota')
        for row in match.get('all_markets',[]):
            odds=(current.get('markets') or {}).get(row['key'])
            if not match['pre_match_eligible']: odds=None
            row['odds']=odds
            from analysis.market_extensions import market_ev
            row['ev']=market_ev(row,odds) if odds else None
            row['bookmaker']=match['bookmaker']
            row['api_provider_updated_at']=current.get('provider_updated_at')
            row['api_queried_at']=current.get('queried_at')
            row['recommendation_score']=recommendation_score(row['key'],row['probability'],odds,row['ev'],row.get('source_key'))
    betano_limitation=os.getenv('APUESTAS_MANUAL_BETANO_LIMITATION','Betano no verificado: red restringida en esta WS')
    data=enrich_data(raw,{r['match']:{'odds':{},'error':betano_limitation,'url':None} for r in raw['results']})
    observed=[]
    for match in data['results']:
        for row in match.get('all_markets',[]):
            if row.get('odds_api') is not None:
                observed.append({'partido':match['match'],'key':row['key'],'mercado':row['market'],
                    'casa':row.get('bookmaker_api'),'cuota_observada':row['odds_api'],
                    'actualizacion_proveedor':row.get('api_provider_updated_at'),
                    'consulta':row.get('api_queried_at')})
    data['unit_recommendations_enabled']=True
    data=apply_policy(filter_automatic_quotes(data))
    lookup={(m['match'],q['key']):q for m in data['results'] for q in m.get('all_markets',[])}
    for q in observed:
        q['estado']='Descartada: vencida o sin reloj verificable' if lookup[(q['partido'],q['key'])].get('automatic_quote_audit') else 'Válida al corte; comprobar vigencia'
    data['report_scope']='full'
    data['manual_review_completed_at']=datetime.now(timezone.utc).isoformat()
    data['api_odds_observed_audit']=observed
    data['network_limitation']=betano_limitation
    target.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    if prepare_only:
        print('Revisión preparada sin publicar: '+str(target),flush=True)
        return target
    return finish_review(data,source,target,day)


def finish_review(data,source,target,day,presentation_only=False):
    observed=data['api_odds_observed_audit']
    prefix='protocolo_'+day.replace('-','')+'_full_pc'
    subprocess.run([sys.executable,'tools/export_protocol_html.py','--source',str(target),'--date',day,
                    '--prefix',prefix,'--output-dir','outputs'],cwd=ROOT,check=True,stdout=subprocess.DEVNULL)
    report=ROOT/'outputs'/f'{prefix}.html'
    csvfile=ROOT/'outputs'/f'{prefix}_todos_los_mercados.csv'
    esc=lambda x:html.escape(str(x if x is not None else 'No disponible'))
    headers=['Partido','Mercado','Casa real API','Cuota observada, no necesariamente vigente','Actualización proveedor UTC','Consulta UTC','Estado al corte']
    fields=['partido','mercado','casa','cuota_observada','actualizacion_proveedor','consulta','estado']
    audit='<section class="card"><h2>Cuotas API observadas y sus dos relojes</h2><p>Betano no verificado por restricción de red. Una descarga nueva no rejuvenece una cuota del proveedor. Las descartadas no participan en picks ni EV accionable. Probabilidades provisionales, sin garantía ni calibración validada.</p><div style="overflow:auto"><table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(q[f])+'</td>' for f in fields)+'</tr>' for q in observed)+'</tbody></table></div></section>'
    report.write_text(report.read_text(encoding='utf-8').replace('</body>',audit+'</body>'),encoding='utf-8')
    notices=data.get('manual_context_notices',[])
    if notices:
        content=report.read_text(encoding='utf-8')
        block='<div class="meta">'+''.join('<p>'+esc(n)+'</p>' for n in notices)+'</div>'
        report.write_text(content.replace('</header>',block+'</header>',1),encoding='utf-8')
    bridge=data.get('betano_bridge_audit',[])
    capture_provenance=data.get('betano_enrichment',{}).get('source') or 'Chrome asistido · WS casa'
    if not bridge and data.get('network_limitation'):
        content=report.read_text(encoding='utf-8')
        notice='<p class="meta">Limitación de cuotas: '+esc(data['network_limitation'])+'</p>'
        report.write_text(content.replace('</header>',notice+'</header>',1),encoding='utf-8')
    if bridge:
        content=report.read_text(encoding='utf-8').replace('Betano no verificado por restricción de red.', 'Betano capturado mediante '+esc(capture_provenance)+'; ver trazabilidad separada.')
        captured=[datetime.fromisoformat(q['observed_at'].replace('Z','+00:00')).astimezone(ZoneInfo('America/Lima')) for q in bridge]
        cut=datetime.fromisoformat(data['manual_review_completed_at'].replace('Z','+00:00')).astimezone(ZoneInfo('America/Lima'))
        notice='<p class="meta">Revisión al corte: '+esc(cut.strftime('%d/%m/%Y %H:%M:%S'))+' Perú · Capturas Betano: '+esc(min(captured).strftime('%H:%M:%S'))+'–'+esc(max(captured).strftime('%H:%M:%S'))+' Perú. Informe estático: precios no en vivo, revalidar después de 10 minutos desde cada captura.</p>'
        content=content.replace('</header>',notice+'</header>',1)
        columns=['partido','market_label','period','selection_label','odds','observed_at','estado','betano_event_url']
        titles=['Partido','Mercado original','Período','Selección original','Cuota Betano observada','Captura UTC original','Vigencia al corte','Fuente pública']
        section='<section class="card panel" data-view="auditoria" hidden><h2>Betano · '+esc(capture_provenance)+'</h2><p>Cuotas observadas, no en vivo. Las vencidas o sin equivalencia exacta no generan picks ni EV accionable. La importación no renueva su hora. Promociones excluidas.</p><div style="overflow:auto"><table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in titles)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(q.get(k))+'</td>' for k in columns)+'</tr>' for q in bridge)+'</tbody></table></div></section>'
        report.write_text(content.replace('</body>',section+'</body>'),encoding='utf-8')
    organize_audit(report)
    # Include original observed prices in separate CSV columns, never as current odds.
    with csvfile.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f); names=reader.fieldnames; rows=list(reader)
    audit_lookup={(q['partido'],q['key']):q for q in observed}
    extra=['api_casa_observada','api_cuota_observada','api_actualizacion_proveedor','api_consulta','api_estado_cuota']
    bridge_extra=['betano_cuota_observada','betano_captura_utc_original','betano_estado_cuota','betano_procedencia'] if bridge else []
    for row in rows:
        q=audit_lookup.get((row.get('partido'),row.get('key') or row.get('market_key') or row.get('mercado_key')))
        # Exporter's market label is also an exact unambiguous key within a match.
        if q is None:
            q=next((a for a in observed if a['partido']==row.get('partido') and a['mercado']==row.get('pick')),None)
        if q:
            row.update(dict(zip(extra,[q['casa'],q['cuota_observada'],q['actualizacion_proveedor'],q['consulta'],q['estado']])))
        if bridge:
            b=next((b for b in bridge if b['partido']==row.get('partido') and b.get('key')==row.get('key') and b.get('key')),None)
            if b: row.update(dict(zip(bridge_extra,[b['odds'],b['observed_at'],b['estado'],capture_provenance])))
    with csvfile.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=names+extra+bridge_extra); writer.writeheader(); writer.writerows(rows)
    from db.performance_store import PerformanceStore
    if not presentation_only:
        ledger=PerformanceStore(); ledger.initialize(); ledger.freeze(data,day,origin='pipeline')
    from db.local_protocol_store import LocalProtocolStore
    store=LocalProtocolStore(); store.initialize(); store.seed_agent_memory()
    kwargs=dict(report_date=date.fromisoformat(day),protocol_json=data,source_json=source,
                enriched_json=target,html_path=report,csv_path=csvfile,
                public_html_url='https://ze-martin.github.io/reports/'+report.name,
                public_csv_url='https://ze-martin.github.io/reports/'+csvfile.name)
    if not presentation_only: store.save_protocol_run(**kwargs)
    try:
        from db.database import Database
        if not presentation_only:
            database=Database(); database.initialize(); database.seed_agent_memory(); database.save_protocol_run(**kwargs)
            print('PostgreSQL: guardado',flush=True)
    except Exception:
        print('PostgreSQL no disponible; SQLite y snapshots guardados',flush=True)
    playersfile=ROOT/'outputs'/f'{prefix}_jugadores.csv'
    for path in (report,csvfile,playersfile):
        shutil.copy2(path,ROOT/'reports'/path.name)
    # Preserve the newer public archive instead of rebuilding it from this older WS.
    subprocess.run(['git','fetch','origin','main'],cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    remote=subprocess.run(['git','show','origin/main:index.html'],cwd=ROOT,check=True,capture_output=True).stdout.decode('utf-8')
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(remote,'html.parser')
    meta=soup.select_one('header .meta')
    if meta:
        meta.string='Publicado automáticamente con GitHub Pages · Generado: '+datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    body=soup.select_one('table tbody')
    if body is None: raise RuntimeError('Archivo público no reconocido; no reemplazar portada')
    compact=day.replace('-','')
    for a in list(body.select('a[href]')):
        if 'protocolo_'+compact in a['href']:
            a.find_parent('tr').decompose()
    row=soup.new_tag('tr')
    cells=[f'Protocolo {day}',datetime.now(ZoneInfo('America/Lima')).strftime('%Y-%m-%d %H:%M'),f'{report.stat().st_size/1024:.1f} KB',report.name]
    for i,value in enumerate(cells):
        td=soup.new_tag('td')
        if i==0:
            a=soup.new_tag('a',href='reports/'+report.name); a.string=value; td.append(a)
        else: td.string=value
        row.append(td)
    body.insert(0,row)
    for a in soup.select('a'):
        if a.get_text(strip=True)=='Abrir último reporte': a['href']='reports/'+report.name
    (ROOT/'index.html').write_text(str(soup),encoding='utf-8')
    shutil.copy2(report,ROOT/'latest.html')
    files=['reports/'+report.name,'reports/'+csvfile.name,'reports/'+playersfile.name,
           'outputs/'+report.name,'outputs/'+csvfile.name,'outputs/'+playersfile.name,'index.html','latest.html']
    files+=update_dashboard(day,data,kwargs['public_html_url'])
    files+=['dashboard/match_cards.html','tools/build_match_cards.py','services/probable_lineup.py','tools/lineup_scenario_view.py','tools/test_probable_lineup.py']
    files+=['analysis/xi_model.py','services/xi_experiment.py','tools/xi_view.py','tools/test_xi_model.py','requirements-xi.txt']
    files+=['tools/import_betano_bridge.py','tools/test_betano_bridge.py','tools/finish_restricted_protocol.py']
    files+=['docs/MODELO_XI_EXPERIMENTAL_20261207.md']
    files+=['tools/publish_automatic_page.py']
    files+=['analysis/market_extensions.py','analysis/player_experiment.py','analysis/model.py','analysis/settlement.py',
            'analysis/evaluator.py',
            'tools/recover_prepared_review.py',
            'services/player_markets.py','tools/enrich_protocol_with_betano.py','tools/test_market_extensions.py',
            'apis/football_api.py','tools/generate_protocol_probabilities.py','docs/MERCADOS_AMPLIADOS_20261211.md']
    if data.get('unit_recommendations_enabled'):
        files+=['analysis/units.py','analysis/policy.py','db/performance_store.py',
                'tools/export_protocol_html.py','tools/test_unit_recommendations.py',
                'analysis/context_gate.py','analysis/automatic_quote_safety.py','services/squad_context.py',
                'tools/test_squad_context.py','tools/test_protocol_v2.py']
    # Separate descriptive projection; never mutate the immutable protocol/picks.
    from tools.build_match_cards import build as build_cards
    try:
        files += build_cards([target], enrich=True)
    except Exception as error:
        print('Ficha deportiva no enriquecida: '+type(error).__name__+'; se publica pendiente, sin inventar datos.',flush=True)
        files += build_cards([target], enrich=False)
    page=(ROOT/'index.html').read_text(encoding='utf-8')
    if 'href="fichas.html"' not in page:
        page=page.replace('<main>','<main><section class="card"><h2>Ficha por partido</h2><a class="primary" href="fichas.html">Abrir fichas de partidos</a></section>',1)
        (ROOT/'index.html').write_text(page,encoding='utf-8')
    commit=publish(files)
    if presentation_only:
        store.save_agent_memory('report_presentation_'+day,{'source':str(source),'projection':str(target),'commit':commit,'historical_predictions_unchanged':True})
    store.update_protocol_report_commit(date.fromisoformat(day),commit)
    summary={'date':day,'matches':len(data['results']),'markets':sum(len(m['all_markets']) for m in data['results']),
             'api_observed':len(observed),'api_valid':sum(1 for q in observed if q['estado'].startswith('Válida')),
             'betano':sum(q.get('odds_betano') is not None for m in data['results'] for q in m['all_markets']),
             'betano_observed':len(bridge),'commit':commit,'selections':[{'match':m['match'],'pick':m.get('recommended_pick')} for m in data['results']]}
    (ROOT/'data'/f'manual_{compact}_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--date',required=True)
    p.add_argument('--resume-review',action='store_true',help='Reintentar solo exportación/publicación de la revisión ya preparada')
    p.add_argument('--prepare-only',action='store_true',help='Preparar jugadores, calendario y precios API antes de solicitar captura Betano; sin publicar')
    p.add_argument('--publish-frozen-review',action='store_true',help='Reintentar publicación del snapshot ya congelado, sin aplicar política ni renovar cuotas o U')
    args=p.parse_args()
    if sum((args.resume_review,args.prepare_only,args.publish_frozen_review))>1:p.error('Modos de ejecución incompatibles')
    if args.publish_frozen_review:
        load_environment(ROOT/'.env')
        data=json.loads(args.source.read_text(encoding='utf-8'))
        if not data.get('manual_review_completed_at'):raise RuntimeError('La revisión no acredita un corte original')
        finish_review(data,args.source,args.source,args.date,presentation_only=True)
    elif args.resume_review:
        load_environment(ROOT/'.env')
        data=json.loads(args.source.read_text(encoding='utf-8'))
        data=apply_policy(filter_automatic_quotes(data))
        original=args.source.with_name(args.source.name.replace('_restricted_review',''))
        finish_review(data,original,args.source,args.date)
    else:
        run(args.source,args.date,prepare_only=args.prepare_only)
