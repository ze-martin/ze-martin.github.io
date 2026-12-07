"""Prospective fixed-unit plans, independent of uncalibrated p/EV magnitudes."""
from datetime import datetime, timezone
from copy import deepcopy
import math

VERSION='fixed-quarter-v1'
FIXED_UNITS=.25

def attach_units(data, now=None):
    if not data.get('unit_recommendations_enabled') or data.get('automatic_min_probability') is not None:return data
    now=now or datetime.now(timezone.utc)
    for match in data.get('results',[]):
        pick=match.get('recommended_pick') or match.get('model_preview_pick')
        preliminary=not match.get('recommended_pick') and bool(pick)
        eligible=match.get('pre_match_eligible') is not False
        try:eligible=eligible and datetime.fromisoformat(match['kickoff_lima'].replace('Z','+00:00'))>now
        except (KeyError,TypeError,ValueError):eligible=False
        fresh=False;clocks={}
        if pick:
            clocks={k:pick.get(k) for k in ('betano_observed_at','api_queried_at','api_provider_updated_at')}
            odds=pick.get('odds_betano');ev=pick.get('ev_betano')
            if isinstance(odds,(int,float)) and math.isfinite(odds) and odds>1 and isinstance(ev,(int,float)) and math.isfinite(ev) and ev>=.02:
                try:
                    t=datetime.fromisoformat(pick['betano_observed_at'].replace('Z','+00:00'))
                    fresh=0<=(now-t).total_seconds()<=600
                except (KeyError,TypeError,ValueError):pass
            if pick.get('odds_api',pick.get('odds')):
                from analysis.automatic_quote_safety import fresh_api_quote
                ev=pick.get('ev_api',pick.get('ev'))
                fresh=fresh or (isinstance(ev,(int,float)) and math.isfinite(ev) and ev>=.02 and fresh_api_quote(pick,now))
        planned=FIXED_UNITS if pick and eligible and fresh else 0.0
        active=planned if not preliminary else 0.0
        state=('Condicionada: contexto pendiente; 0u activas' if preliminary else
               'Principal validado al corte; revalidar antes de apostar') if planned else 'Sin apuesta o sin cuota vigente: 0u'
        match['unit_recommendation']={
            'policy_version':VERSION,'recorded_at':now.isoformat(),
            'role':'principal_preliminar' if preliminary else 'principal' if pick else 'sin_apuesta',
            'market_key':pick.get('key') if pick else None,'units':planned,'active_units':active,
            'status':state,'quote_clocks':clocks,'unit_money_value':None,
            'rationale':'Tamaño fijo provisional de 0,25u; no Kelly ni optimización validada. No aumenta con probabilidad/EV. No es un importe real apostado. Plan preliminar no activa Telegram ni apuestas.'}
        for field in ('recommended_pick','model_preview_pick'):
            if match.get(field):match[field]['unit_plan']=deepcopy(match['unit_recommendation'])
    data['unit_policy']={'version':VERSION,'fixed_units':FIXED_UNITS,'money_value':None,
                         'historical_backfill':False,'experimental_sizing':False}
    return data

def display_units(match):
    u=match.get('unit_recommendation')
    if u is None:return 'No registrado'
    amount=format(u['units'],'g').replace('.',',')+'u'
    return amount+(' · condicionadas (0u activas)' if u['units'] and u['active_units']==0 else '')
