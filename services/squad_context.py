"""Auditable lineup/rotation evidence. Never invent an adjustment to model rates."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'squad-context-v1'
MIN_HISTORY = 4
ROTATION_CHANGES = 4  # Provisional safety guard, not a fitted predictive parameter.


def timestamp(value):
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('Timestamp sin zona horaria')
    return value


def news_evidence(fixture_id, now):
    """Only explicitly reviewed official sources; missing evidence is not no news."""
    path = ROOT / 'data/context_reviews' / f'{fixture_id}.json'
    if not path.exists():
        return {'state': 'not_checked', 'sources': [], 'warning': 'Noticias oficiales no verificadas; no implica ausencia de rotación'}
    try:
        review = json.loads(path.read_text(encoding='utf-8'))
        allowed = json.loads((ROOT/'config/context_sources.json').read_text(encoding='utf-8'))['allowed_domains']
        if str(review['fixture_id']) != str(fixture_id) or type(review['rotation_risk']) is not bool:
            raise ValueError('Identidad o riesgo no verificable')
        sources = review['sources']
        if not sources:
            raise ValueError('Falta fuente oficial')
        for source in sources:
            url = urlparse(source['url'])
            if url.scheme != 'https' or url.username or url.password or url.hostname not in allowed:
                raise ValueError('Fuente no autorizada como oficial')
            if not source.get('finding') or not 0 <= (now-timestamp(source['checked_at'])).total_seconds() <= 86400:
                raise ValueError('Revisión de noticias vencida o sin conclusión')
        return {'state': 'reviewed', 'rotation_risk': review['rotation_risk'], 'sources': sources}
    except (ValueError, KeyError, TypeError, OSError):
        return {'state': 'invalid', 'sources': [], 'warning': 'Evidencia de noticias inválida o vencida; requiere revisión'}


def collect(api, fixture, history_api=None):
    """Caller supplies a fresh API instance; history may use validated FT caches."""
    now = datetime.now(timezone.utc)
    fid = fixture['fixture']['id']
    cutoff = timestamp(fixture['fixture']['date'])
    history_api = history_api or api
    errors = []
    def query(endpoint, params):
        try:
            payload = api._api_get(endpoint, params)
            if payload.get('errors') or not isinstance(payload.get('response'), list):
                raise ValueError('Respuesta no verificable')
            return payload['response']
        except Exception:
            errors.append(endpoint+' no verificable')
            return []
    lineups = query('fixtures/lineups', {'fixture': fid})
    lineup_at = datetime.now(timezone.utc).isoformat()
    injuries = query('injuries', {'fixture': fid})
    injury_at = datetime.now(timezone.utc).isoformat()
    sides = {}
    for side in ['home', 'away']:
        team = fixture['teams'][side]
        current = [r for r in lineups if r.get('team', {}).get('id') == team['id']]
        xi = [r.get('player', {}).get('id') for r in current[0].get('startXI', [])] if len(current)==1 else []
        confirmed = len(xi)==11 and None not in xi and len(set(xi))==11
        recent = query('fixtures', {'team': team['id'], 'last': 10, 'status': 'FT'})
        recent = sorted([f for f in recent if f['fixture']['status']['short'] in {'FT','AET','PEN'}
                         and timestamp(f['fixture']['date']) < min(cutoff,now)],
                        key=lambda f:timestamp(f['fixture']['date']), reverse=True)[:6]
        prior = []
        seen = set()
        for old in recent:
            old_id = old['fixture']['id']
            if old_id in seen: continue
            seen.add(old_id)
            try:
                from services.player_markets import fixture_player_history
                payload = fixture_player_history(history_api,old_id,team['id'],old)
                if payload.get('errors'): continue
                rows = [r for r in payload.get('response',[]) if r.get('team',{}).get('id')==team['id']]
                starters = []
                if len(rows)==1:
                    for player in rows[0].get('players',[]):
                        stats = player.get('statistics',[])
                        if stats and stats[0].get('games',{}).get('substitute') is False:
                            starters.append(player['player']['id'])
                if len(starters)==11 and len(set(starters))==11 and None not in starters:
                    prior.append({'fixture_id':old_id,'kickoff':old['fixture']['date'],'starters':starters})
            except Exception:
                errors.append('Titulares históricos no verificables para '+str(old_id))
        counts = Counter(pid for game in prior for pid in game['starters'])
        # Rank by start frequency, ties by recency, never by player-id magnitude.
        recency = list(dict.fromkeys(pid for game in prior for pid in game['starters']))
        usual = sorted(recency,key=lambda pid:(-counts[pid],recency.index(pid)))[:11]
        sufficient = len(prior)>=MIN_HISTORY and len(usual)==11
        missing = sorted(set(usual)-set(xi)) if confirmed and sufficient else []
        absences = [r.get('player',{}).get('id') for r in injuries if r.get('team',{}).get('id')==team['id']]
        sides[side] = {'team_id':team['id'],'team':team['name'],'confirmed':confirmed,
            'starters':xi,'usual_starters':usual,'history':prior,'history_sufficient':sufficient,
            'missing_usual':missing,'changes':len(missing) if confirmed and sufficient else None,
            'usual_absences_reported':sorted(set(absences)&set(missing)),
            'note':'Once habitual aproximado por frecuencia en seis encuentros; no mide calidad ni importancia individual'}
    return {'version':VERSION,'fixture_id':fid,'kickoff_at':fixture['fixture']['date'],
        'queried_at':lineup_at,'injuries_queried_at':injury_at,'source':'API-Football fixtures/lineups + fixtures/players + injuries',
        'sides':sides,'news':news_evidence(fid,now),'errors':sorted(set(errors)),
        'probability_adjustment':None,'model_note':'Probabilidad histórica sin ajuste validado por plantilla'}


def refresh_report(data, fixture_map=None):
    from apis.football_api import FootballAPI
    api = FootballAPI(); api.cache_enabled=False
    history = FootballAPI()
    for match in data.get('results',[]):
        if match.get('pre_match_eligible') is False: continue
        try:
            fixture = (fixture_map or {}).get(str(match['match_id']))
            if fixture is None:
                payload=api._api_get('fixtures',{'id':match['match_id']})
                if payload.get('errors') or len(payload.get('response',[]))!=1:
                    raise ValueError('Fixture no verificable')
                fixture=payload['response'][0]
            match['squad_context']=collect(api,fixture,history)
        except Exception:
            match['squad_context']={'version':VERSION,'fixture_id':match['match_id'],
                'errors':['No se pudo verificar el contexto de plantilla'],'sides':{}}
    return data
