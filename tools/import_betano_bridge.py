"""Import an explicitly transferred Chrome capture without changing its clocks."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlparse
import unicodedata
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analysis.automatic_quote_safety import filter_automatic_quotes
from analysis.policy import apply_policy
from tools.enrich_protocol_with_betano import enrich_data


def stamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timestamp sin zona horaria')
    return parsed


def normalize_capture(capture):
    if '\ufffd' in json.dumps(capture,ensure_ascii=False):
        raise ValueError('Transferencia con caracteres Unicode dañados; recuperar la captura original sin alterar precios ni horas')
    columns=capture.get('event_columns')
    if columns is None: return capture
    expected=['fixture_id','url_suffix','home_label','away_label','kickoff_at','observed_at','quote_count','quotes']
    if columns!=expected: raise ValueError('Columnas de transferencia no reconocidas')
    if not all(isinstance(row,list) and len(row)==len(columns) for row in capture['events']):
        raise ValueError('Fila de transferencia incompleta')
    return {**{k:v for k,v in capture.items() if k!='event_columns'},
            'events':[dict(zip(columns,row)) for row in capture['events']]}


def expand(capture):
    """Expand the remote agent's lossless market dictionary representation."""
    capture=normalize_capture(capture)
    records = []
    for event in capture['events']:
        count = 0
        for code, values in event['quotes'].items():
            definition = capture['market_dictionary'][code]
            label, period = definition[:2]
            substitutions = {'home': event['home_label'], 'away': event['away_label']}
            if isinstance(values, dict):
                observed = values['observed_at']
                values = values['odds']
            else:
                observed = event['observed_at']
            if code=='ah':
                for side,line,odds,original_label in values:
                    from analysis.market_extensions import asian_key
                    asian_key(side,float(line))
                    records.append(dict(fixture_id=event['fixture_id'],betano_event_url=capture['url_prefix']+event['url_suffix'],
                        observed_at=observed,home_label=event['home_label'],away_label=event['away_label'],market_label=label,
                        period=period,selection_label=original_label,line=float(line),odds=odds,promotion=capture['promotion'],
                        source=capture['source'],code=code,index=0,asian_side=side))
                    count+=1
                continue
            selections = [(None, text.format(**substitutions), odds, i)
                          for i, (text, odds) in enumerate(zip(definition[2], values))] if len(definition) == 3 else [
                (line, f'{side} {line}', odds, i)
                for line, over, under in values
                for i, (side, odds) in enumerate([('Más de', over), ('Menos', under)])]
            for line, selection, odds, index in selections:
                records.append(dict(fixture_id=event['fixture_id'],
                    betano_event_url=capture['url_prefix']+event['url_suffix'],
                    observed_at=observed, home_label=event['home_label'], away_label=event['away_label'],
                    market_label=label.format(**substitutions), period=period,
                    selection_label=selection, line=line, odds=odds,
                    promotion=capture['promotion'], source=capture['source'], code=code, index=index))
                count += 1
        if count != event['quote_count']:
            raise ValueError(f"Conteo distinto para {event['fixture_id']}: {count}")
    return records


def market_key(record):
    code, index = record['code'], record['index']
    if code=='ah':
        import re
        from analysis.market_extensions import asian_key
        if record['market_label']!='Hándicap Asiático (Resultado actual 0 - 0)' or record['period']!='FULL_TIME':return None
        side=record['asian_side'];team=record['home_label'] if side=='HOME' else record['away_label']
        # Exact team and signed line must be present in the original visible selection.
        expected=re.escape(team)+r'\s*\(?\s*([+-]?\d+(?:[.,]\d+)?)\s*\)?'
        m=re.fullmatch(expected,record['selection_label'].strip())
        if not m or float(m[1].replace(',','.'))!=record['line']:return None
        return asian_key(side,record['line'])
    if code in {'bo','by'}:
        if record['period']!='FULL_TIME':return None
        if code=='bo' and record['market_label']=='Ambos equipos anotan o Más de 2.5':
            if record['selection_label'] not in {'Sí','No (2-0, 1-0, 0-0, 0-1 o 0-2)'}:return None
            return 'BTTS_OR_OVER25:'+('YES' if index==0 else 'NO')
        if code=='by' and record['market_label']=='Ambos Anotan y Más/Menos (2.5)' and record['selection_label']=='Sí y Más de 2.5':return 'BTTS_AND_OVER25:YES'
        return None
    expected = {
        'g':('Goles totales Más/Menos','FULL_TIME'),
        'd':('Doble oportunidad','FULL_TIME'),
        'a':('Ambos equipos anotan','FULL_TIME'),
        'c':('Más/Menos Córners','FULL_TIME'),
        'f':('Goles en Primer Tiempo','FIRST_HALF'),
        'h':(record['home_label']+' - Goles totales Más/Menos','FULL_TIME'),
        'v':(record['away_label']+' - Goles totales Más/Menos','FULL_TIME'),
    }
    if code not in expected or (record['market_label'],record['period'])!=expected[code]:
        return None
    if code == 'd':
        choices=[record['home_label']+' o Empate',record['home_label']+' o '+record['away_label'],record['away_label']+' o Empate']
        if record['selection_label']!=choices[index]: return None
        return 'DOUBLE_CHANCE:'+['1X','12','X2'][index]
    if code == 'a':
        if record['selection_label']!=['Sí','No'][index]: return None
        return 'BTTS:'+['YES','NO'][index]
    # Only independently unambiguous supported families; others remain audit-only.
    family = {'g':'TOTALS', 'f':'FIRST_HALF_TOTALS', 'h':'TEAM_TOTAL_HOME',
              'v':'TEAM_TOTAL_AWAY', 'c':'CORNERS_TOTALS'}.get(code)
    if not family: return None
    line = float(record['line'])
    if not math.isfinite(line) or not 0 <= line <= (20 if code=='c' else 6): return None
    return family+':'+('OVER_' if index==0 else 'UNDER_')+str(line).replace('.', '_')


def integrate(base, capture, now=None):
    now = now or datetime.now(timezone.utc)
    capture=normalize_capture(capture)
    location=capture.get('capture_location','house')
    if location not in {'local','house'}:raise ValueError('Procedencia de captura no reconocida')
    provenance='Chrome asistido · WS local' if location=='local' else 'Chrome asistido · WS casa'
    records = expand(capture)
    events = {str(e['fixture_id']):e for e in capture['events']}
    if len(events)!=len(capture['events']): raise ValueError('Fixture remoto duplicado')
    expected={str(m['match_id']) for m in base['results']}
    missing_rows=capture.get('missing_events',[])
    if not isinstance(missing_rows,list) or any(not isinstance(r,dict) or not isinstance(r.get('reason'),str) or not r['reason'].strip() for r in missing_rows):
        raise ValueError('Ausencias remotas sin motivo explícito')
    missing={str(r['fixture_id']):r['reason'] for r in missing_rows}
    if len(missing)!=len(missing_rows) or set(missing)&set(events) or set(events)|set(missing)!=expected:
        raise ValueError('Alcance remoto distinto del protocolo')
    if not records: raise ValueError('Sin cuotas capturadas; conservar informe API sin inventar oferta')
    data = filter_automatic_quotes(deepcopy(base))
    mapped, lookup, audit = {}, {}, []
    for match in data['results']:
        fid = str(match['match_id'])
        event = events.get(fid)
        if event is None:
            mapped[match['match']]={'odds':{},'url':None,'market_count':0,
                'error':'Sin captura prepartido verificada: '+missing[fid]}
            continue
        aliases={'AC Monza':'Monza','AC Fiorentina':'Fiorentina','Brentford FC':'Brentford',
                 'Everton FC':'Everton','Levante UD':'Levante','Elche CF':'Elche',
                 'Gimnasia y Esgrima La Plata':'Gimnasia L.P.','Internacional RS':'Internacional',
                 'Vitoria BA':'Vitoria','Botafogo RJ':'Botafogo','Sao Paulo SP':'Sao Paulo',
                 'Santos SP':'Santos','Gremio RS':'Gremio','St. Louis City SC':'St. Louis City'}
        aliases.update({'FK Bodo/Glimt':'Bodo/Glimt','Linzer ASK':'Lask Linz',
            'Galatasaray SK':'Galatasaray','Arsenal FC':'Arsenal','Como 1907':'Como',
            'AEK Atenas':'AEK Athens FC','Feyenoord Rotterdam':'Feyenoord',
            'Manchester City FC':'Manchester City','SSC Napoli':'Napoli',
            'RC Lens':'Lens','Real Madrid CF':'Real Madrid','SK Slovan Bratislava':'Slovan Bratislava',
            'Real Betis Balompie':'Real Betis','Real Betis Balompié':'Real Betis',
            'Chapecoense SC':'Chapecoense-sc','Chapecoense':'Chapecoense-sc',
            'SE Palmeiras':'Palmeiras','Palmeiras SP':'Palmeiras','Houston Dynamo FC':'Houston Dynamo'})
        aliases.update({'FC Sabah':'Sabah FA','FC Barcelona':'Barcelona','SK Slavia Praha':'Slavia Praha',
            'Villarreal CF':'Villarreal','Atlético Madrid':'Atletico Madrid','Viking FK':'Viking',
            'Liverpool FC':'Liverpool','Inter de Milán':'Inter','Lille OSC':'Lille',
            'FC Bayern Munchen':'Bayern München','Paris Saint-Germain':'Paris Saint Germain',
            'FC Shakhtar Donetsk':'Shakhtar Donetsk','Fenerbahce SK':'Fenerbahçe',
            'Clube Atletico MG':'Atletico-MG','Corinthians SP':'Corinthians',
            'Independiente Rivadavia':'Independ. Rivadavia'})
        aliases.update({'FC Kairat':'Kairat Almaty','Besiktas JK':'Beşiktaş',
            'RC Celta de Vigo':'Celta Vigo','AFC Bournemouth':'Bournemouth',
            'GNK Dinamo Zagreb':'Dinamo Zagreb','Bayer 04 Leverkusen':'Bayer Leverkusen',
            'Olympique Marseille':'Marseille','PFC Levski Sofia':'Levski Sofia',
            'Olympiacos Piraeus':'Olympiakos Piraeus','FC Viktoria Plzen':'Plzen',
            'SL Benfica':'Benfica','Union Saint-Gilloise':'Union St. Gilloise',
            'FC Red Bull Salzburg':'Red Bull Salzburg','FC Ararat-Armenia':'Ararat-Armenia',
            'AFC Ajax':'Ajax','SK Brann':'Brann','Aarhus GF':'Aarhus',
            'Brighton & Hove Albion':'Brighton','KF Egnatia':'Egnatia Rrogozhinë',
            'Heart of Midlothian FC':'Heart Of Midlothian','AS Mónaco':'Monaco',
            'FC Iberia 1999 Tbilisi':'FC Iberia 1999','Getafe CF':'Getafe',
            'FK Kauno Zalgiris':'Kauno Žalgiris','Riga FC':'Riga','Pafos FC':'Pafos',
            'Crystal Palace FC':'Crystal Palace','NK Celje':'Celje',
            'TSG 1899 Hoffenheim':'1899 Hoffenheim','SK Sturm Graz':'Sturm Graz',
            'Juventus FC':'Juventus','AC Omonia Nicosia':'Omonia Nicosia',
            'Olympique Lyonnais':'Lyon','Lillestrom SK':'Lillestrom',
            'Stade Rennais FC':'Rennes','OFI Creta':'OFI','RSC Anderlecht':'Anderlecht',
            'AC Sparta Praha':'Sparta Praha','Jagiellonia Bialystok':'Jagiellonia',
            'SC Uniao Torreense':'Torreense','Celtic FC':'Celtic','Kuopio PS':'KuPS',
            'PFC CSKA Sofia':'CSKA Sofia','SC Friburgo':'SC Freiburg',
            'FC Twente Enschede':'Twente','KAA Gent':'Gent','Red Star de Belgrado':'FK Crvena Zvezda',
            'Sint-Truidense VV':'St. Truiden',"Inter Club de Escaldes":"Inter Club d'Escaldes",
            'Nordsjælland':'FC Nordsjaelland','Remo PA':'Remo'})
        norm=lambda s: ''.join(c for c in unicodedata.normalize('NFKD',s.lower()) if not unicodedata.combining(c))
        aliases.update({'Chelsea FC':'Chelsea','Venezia FC':'Venezia','Bologna FC':'Bologna',
                        'Fluminense RJ':'Fluminense','Columbus Crew SC':'Columbus Crew',
                        'Inter Miami CF':'Inter Miami','Vancouver Whitecaps FC':'Vancouver Whitecaps'})
        aliases.update({'Málaga CF':'Malaga','Athletic Bilbao':'Athletic Club',
            'Deportivo Alavés':'Alaves','Estudiantes de La Plata':'Estudiantes L.P.',
            'Leeds United':'Leeds','Coventry City':'Coventry','Ipswich Town':'Ipswich',
            'Parma Calcio 1913':'Parma','Torino FC':'Torino','SS Lazio':'Lazio','Genoa CFC':'Genoa',
            '1. FC Union Berlin':'Union Berlin','CA Independiente':'Independiente',
            'Instituto AC Cordoba':'Instituto Cordoba','EC Bahia BA':'Bahia',
            'Charlotte FC':'Charlotte','Chicago Fire FC':'Chicago Fire','Angers SCO':'Angers',
            'FC Lorient':'Lorient','Le Mans UC 72':'Le Mans','OGC Niza':'Nice',
            'ES Troyes AC':'Estac Troyes','Le Havre AC':'Le Havre','RC Strasbourg':'Strasbourg'})
        # Public Chrome event labels verified against fixture IDs and kickoff, 29/11/2026.
        aliases.update({'Udinese Calcio':'Udinese','Valencia CF':'Valencia','CA Osasuna':'Osasuna',
            'US Sassuolo Calcio':'Sassuolo','Auxerre AJ':'Auxerre','Newcastle United':'Newcastle',
            'Tottenham Hotspur':'Tottenham','Deportivo de A Coruña':'Deportivo La Coruna',
            'Toulouse FC':'Toulouse','Coritiba PR':'Coritiba','Flamengo RJ':'Flamengo',
            'Sevilla FC':'Sevilla','Universitario de Deportes':'Universitario',
            'CA Rosario Central':'Rosario Central','Bragantino SP':'RB Bragantino',
            'Mirassol SP':'Mirassol','Athletico PR':'Atletico Paranaense',
            'Vasco da Gama RJ':'Vasco DA Gama'})
        # Exact event/fixture identities checked in public Chrome on 01/12/2026.
        aliases.update({'Ipswich Town':'Ipswich','Hertha BSC Berlin':'Hertha BSC',
            'Antequera FC':'Antequera','FC Reddis':'Reddis','SD Huesca':'Huesca',
            'Girona FC':'Girona','Albacete Balompié':'Albacete','UD Las Palmas':'Las Palmas',
            'SD Ponferradina':'Ponferradina','CD Numancia':'Numancia',
            'CD Extremadura':'Extremadura 1924','CE Europa':'Europa Fc',
            'Gimnastica de Torrelavega':'Gimnástica Torrelavega'})
        # Public Betano labels verified with fixture IDs/locality/kickoff, 02/12/2026.
        aliases.update({'Cadiz CF':'Cadiz','Club Portugalete':'Portugalete',
            'UE Sant Andreu':'Sant Andreu','SD Eibar':'Eibar','UD Almeria':'Almeria',
            'CD Castellón':'Castellón','CD Eldense':'Eldense','CD Tenerife':'Tenerife',
            'CD Mirandes':'Mirandes','CD Leganés':'Leganes','CE Sabadell FC':'Sabadell',
            'Sporting de Gijón':'Sporting Gijon','Zamora CF':'Zamora',
            'Real Valladolid':'Valladolid','Arosa SC':'Arosa',
            'CF Rayo Majadahonda':'Rayo Majadahonda','RCD Mallorca':'Mallorca'})
        # Chrome public events verified by ID, locality and kickoff on 03/12/2026.
        aliases.update({'Tottenham Hotspur':'Tottenham','CD Atletico Paso':'Atlético Paso',
            'Sevilla FC':'Sevilla','Real Avila CF':'Real Ávila','Real Jaen CF':'Real Jaén',
            'Valencia CF':'Valencia','SD Amorebieta':'Amorebieta','CA Osasuna':'Osasuna',
            'Real Zaragoza':'Zaragoza','Burgos CF':'Burgos'})
        # Public Chrome capture supplied by the user for 06/12; identities are
        # additionally checked against exact fixture ID, locality and kickoff.
        aliases.update({'Genoa CFC':'Genoa','Torino FC':'Torino','SS Lazio':'Lazio',
            'Udinese Calcio':'Udinese','Parma Calcio 1913':'Parma','ES Troyes AC':'Estac Troyes',
            'OGC Niza':'Nice','CF Estrela':'Estrela','Gil Vicente FC':'GIL Vicente',
            'Rio Ave FC':'Rio Ave','Casa Pia AC':'Casa Pia','GD Estoril Praia':'Estoril',
            'Vitoria Guimaraes':'Vitória SC','FC Famalicao':'Famalicao',
            'CA Independiente':'Independiente','CA Rosario Central':'Rosario Central',
            'Charlotte FC':'Charlotte'})
        # Public fixture labels/locality/kickoff verified in Chrome for 05/12.
        aliases.update({'CD Nacional Madeira':'Nacional','CD Santa Clara':'Santa Clara',
            'US Lecce':'Lecce','Le Havre AC':'Le Havre','Angers SCO':'Angers',
            'Le Mans UC 72':'Le Mans','FC Arouca':'Arouca'})
        # Exact public event names, locality and kickoff checked on 10/12/2026.
        aliases.update({'Iberia 1999':'FC Iberia 1999','SCU Torreense':'Torreense'})
        aliases.update({'Cagliari Calcio':'Cagliari','CS Marítimo':'Maritimo'})
        # Public Chrome fixture IDs, locality and exact kickoff verified 13/12/2026.
        aliases.update({'FC Haka Valkeakoski':'Haka','Moreirense FC':'Moreirense',
                        'EE.\u00a0UU.':'USA','EE. UU.':'USA'})
        # Betano event 92856620: locality/date/kickoff verified against fixture 1570487.
        aliases.update({'RCD Espanyol':'Espanyol'})
        # Public Betano event 94879849 checked against fixture 1647903, 15/12/2026.
        aliases.update({'Bradford City':'Bradford'})
        # Same verified aliases under the site's uppercase presentation, not fuzzy matching.
        identity_aliases={norm(label):canonical for label,canonical in aliases.items()}
        remote_match=identity_aliases.get(norm(event['home_label']),event['home_label'])+' vs '+identity_aliases.get(norm(event['away_label']),event['away_label'])
        if norm(remote_match)!=norm(match['match']): raise ValueError('Equipos/localía no coinciden '+fid)
        if stamp(event['kickoff_at']) != stamp(match['kickoff_lima']):
            raise ValueError('Horario remoto no coincide '+fid)
        supported = {r['key'] for r in match['all_markets']}
        prices = {}
        for record in [r for r in records if str(r['fixture_id'])==fid]:
            url = urlparse(record['betano_event_url'])
            if url.scheme!='https' or url.netloc not in {'www.betano.pe','betano.pe'} or not url.path.startswith('/cuotas-de-partido/'):
                raise ValueError('URL Betano inválida')
            if record['source']!='assisted_chrome_visible' or record['promotion'] is not None:
                raise ValueError('Fuente/promoción no normal')
            odds = record['odds']
            if not isinstance(odds,(float,int)) or not math.isfinite(odds) or odds<=1:
                raise ValueError('Cuota inválida')
            age = (now-stamp(record['observed_at'])).total_seconds()
            key = market_key(record)
            eligible = match.get('pre_match_eligible') is not False and stamp(match['kickoff_lima'])>now
            state = 'Válida al corte' if 0<=age<=600 and eligible and key in supported else 'Solo auditoría: vencida, no elegible o sin equivalencia exacta'
            entry = dict(record, partido=match['match'], key=key, estado=state)
            audit.append(entry)
            if state=='Válida al corte':
                if key in prices: raise ValueError('Cuota duplicada ambigua')
                prices[key]=odds
                lookup[(fid,key)]=entry
        mapped[match['match']]={'odds':prices,'url':capture['url_prefix']+event['url_suffix'],'market_count':len(prices)}
    data = enrich_data(data,mapped)
    data['betano_enrichment']={'bookmaker':'Betano','source':provenance,
        'imported_at':now.isoformat(),'observed_from':min(r['observed_at'] for r in records),
        'observed_to':max(r['observed_at'] for r in records),'normal_observed':len(records)}
    for match in data['results']:
        match['cobertura_betano']=match['betano_coverage_status']
        for row in match['all_markets']:
            entry=lookup.get((str(match['match_id']),row['key']))
            if entry:
                row['betano_observed_at']=entry['observed_at']
                row['betano_provenance']=provenance
            else: row['status_betano']='Sin captura normal vigente equivalente; ver Auditoría'
    data['betano_bridge_audit']=audit
    data['betano_capture_missing_events']=[{'fixture_id':fid,'reason':reason} for fid,reason in missing.items()]
    names={str(m['match_id']):m['match'] for m in data['results']}
    notices=list(data.get('manual_context_notices',[]))
    for fid,reason in missing.items():
        notice='Betano sin equivalencia verificada: '+names[fid]+' · '+reason
        if notice not in notices:notices.append(notice)
    data['manual_context_notices']=notices
    data['betano_capture_location']=location
    data['network_limitation']=('Betano leído directamente en Chrome habitual de esta WS; sin conexión a WS casa'
                                if location=='local' else 'Betano leído en Chrome de WS casa; no consultado en LAN de oficina')
    data['manual_review_completed_at']=now.isoformat()
    return apply_policy(data)


def refresh_api_prices(base, api, day, fixtures):
    """Query real API bookmakers; retain provider update separately from receipt."""
    from tools.finish_restricted_protocol import day_quote_map
    from tools.generate_protocol_probabilities import recommendation_score
    from analysis.automatic_quote_safety import fresh_api_quote
    prices=day_quote_map(api,day,fixtures)
    observed=[]
    for match in base['results']:
        current=prices.get(str(match['match_id'])) or {}
        match['bookmaker']=current.get('bookmaker') or 'Sin cuota'
        for row in match['all_markets']:
            odds=(current.get('markets') or {}).get(row['key'])
            from analysis.market_extensions import market_ev
            ev=market_ev(row,odds) if odds else None
            row.update(odds=odds,odds_api=odds,ev=ev,ev_api=ev,
                bookmaker=match['bookmaker'],bookmaker_api=match['bookmaker'],
                api_provider_updated_at=current.get('provider_updated_at'),api_queried_at=current.get('queried_at'))
            # The old review remains immutable on disk; its audit does not describe this new query.
            row.pop('automatic_quote_audit',None)
            row['status']='Cuota API observada; vigencia evaluada por sus dos relojes'
            row['recommendation_score']=recommendation_score(row['key'],row['probability'],odds,ev,row.get('source_key'))
            if odds is not None:
                observed.append({'partido':match['match'],'key':row['key'],'mercado':row['market'],
                    'casa':match['bookmaker'],'cuota_observada':odds,
                    'actualizacion_proveedor':current.get('provider_updated_at'),'consulta':current.get('queried_at'),
                    'estado':'Válida al corte; comprobar vigencia' if fresh_api_quote(row) and match['pre_match_eligible'] else 'Descartada: vencida, no elegible o sin reloj verificable'})
            if not match['pre_match_eligible']:
                row.update(odds=None,odds_api=None,ev=None,ev_api=None)
    base['api_odds_observed_audit']=observed


def _refresh_context_item(args):
    from services.squad_context import refresh_report
    match, fixture = args
    report={'results':[{'match_id':match['match_id'],'pre_match_eligible':True}]}
    refresh_report(report,{str(match['match_id']):fixture})
    return str(match['match_id']),report['results'][0]


def refresh_manual_contexts(base, fixtures, workers=1):
    """Bounded independent processes; never share or monkeypatch API clients."""
    if not 1 <= workers <= 4:raise ValueError('Concurrencia manual fuera de rango')
    if workers==1:
        from services.squad_context import refresh_report
        return refresh_report(base,fixtures)
    pending=[(m,fixtures[str(m['match_id'])]) for m in base['results'] if m.get('pre_match_eligible') is not False]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        refreshed=dict(pool.map(_refresh_context_item,pending))
    for match in base['results']:
        fresh=refreshed.get(str(match['match_id']))
        if fresh:
            for key in ('squad_context','lineup_scenarios'):
                match[key]=fresh.get(key,{'errors':['Contexto actual no verificable; no reutilizar el escenario anterior']})
    return base


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--capture',type=Path,required=True)
    p.add_argument('--publish',action='store_true')
    p.add_argument('--context-workers',type=int,choices=range(1,5),default=1)
    p.add_argument('--capture-wait-seconds',type=int,choices=range(0,301),default=0,
                   help='Esperar una transferencia nueva hasta 300 s, sin renovar relojes ni reutilizar otra captura')
    args=p.parse_args()
    from config import load_environment
    from apis.football_api import FootballAPI
    load_environment(ROOT/'.env')
    os.environ.setdefault('APUESTAS_MANUAL_REQUEST_LIMIT','5000')
    base=json.loads(args.source.read_text(encoding='utf-8'))
    day=base['results'][0]['kickoff_lima'][:10]
    api=FootballAPI(); api.cache_enabled=False
    calendar=api._api_get('fixtures',{'date':day,'timezone':'America/Lima'})
    if calendar.get('errors') or not isinstance(calendar.get('response'),list): raise RuntimeError('Calendario no verificable')
    fixtures={str(f['fixture']['id']):f for f in calendar['response']}
    for match in base['results']:
        f=fixtures[str(match['match_id'])]
        if stamp(f['fixture']['date'])!=stamp(match['kickoff_lima']): raise ValueError('Cambió el horario; requiere revisión nueva')
        match['fixture_status']=f['fixture']['status']['short']
        match['pre_match_eligible']=match['fixture_status']=='NS' and stamp(f['fixture']['date'])>datetime.now(timezone.utc)
        match['fixture_goals_at_review']=f.get('goals',{})
        if not match['pre_match_eligible']:
            from tools.build_automatic_page import STATES
            goals=f.get('goals',{})
            score=str(goals.get('home'))+'-'+str(goals.get('away')) if goals.get('home') is not None and goals.get('away') is not None else 'sin marcador disponible'
            match['note']='Estado al corte: '+STATES.get(match['fixture_status'],match['fixture_status'])+'; marcador '+score+'. Excluido de picks y EV prepartido; no es un análisis en vivo.'
    refresh_manual_contexts(base,fixtures,args.context_workers)
    refresh_api_prices(base,api,day,[fixtures[str(m['match_id'])] for m in base['results']])
    deadline=time.monotonic()+args.capture_wait_seconds
    while not args.capture.exists() and time.monotonic()<deadline:
        time.sleep(1)
    data=integrate(base,json.loads(args.capture.read_text(encoding='utf-8')))
    target=args.source.with_name(args.source.stem+'_bridge_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')
    with target.open('x',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2)
    print(str(target),flush=True)
    if args.publish:
        from config import load_environment
        from tools.finish_restricted_protocol import finish_review
        load_environment(ROOT/'.env')
        finish_review(data,args.source,target,str(data['results'][0]['kickoff_lima'])[:10])
