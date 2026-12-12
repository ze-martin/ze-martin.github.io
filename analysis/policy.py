"""Conservative, auditable selection. Thresholds are guardrails, not promises."""
from copy import deepcopy
import math
from datetime import datetime, timezone

POLICY_VERSION = 'selection-v3-context'
MIN_SAMPLE = 6
MIN_EV = .02


def offered(market):
    quotes = []
    for house, odds, ev in [('API', market.get('odds_api', market.get('odds')), market.get('ev_api', market.get('ev'))),
                            ('Betano', market.get('odds_betano'), market.get('ev_betano'))]:
        if isinstance(odds, (int, float)) and math.isfinite(odds) and odds > 1:
            quotes.append((house, odds, ev))
    return quotes


def reasons(market, sample, eligible=True):
    why = []
    from analysis.market_extensions import FAMILIES
    if market.get('key','').split(':')[0] in FAMILIES:
        why.append('Familia nueva exploratoria: sin validación temporal propia; no principal ni alternativa operativa')
    if not eligible:
        why.append('Partido iniciado o no elegible para prepartido')
    if sample < MIN_SAMPLE:
        why.append(f'Muestra insuficiente: {sample}; mínimo provisional {MIN_SAMPLE}')
    quotes = offered(market)
    if not quotes:
        why.append('Sin cuota verificable')
    positive = [q for q in quotes if q[2] is not None and q[2] >= MIN_EV]
    if not positive:
        why.append('Sin EV estimado de al menos 2% en una casa disponible')
    p = market.get('probability', 0)
    if not .55 <= p <= .95:
        why.append('Probabilidad fuera del rango provisional 55–95%')
    if positive and all(q[1] * p >= 1.75 for q in positive):
        why.append('Ventaja extraordinaria: requiere revisión manual')
    if market.get('key', '').startswith('PLAYER_'):
        why.append('Jugador: requiere cuota exacta, minutos y titularidad verificados')
    if market.get('key', '').startswith(('CARDS_', 'SHOTS_')):
        why.append('Familia avanzada aún no validada fuera de muestra')
    if market.get('key', '').split(':')[0] in {'WIN_BTTS','TOTAL_RANGE','CLEAN_SHEET'}:
        why.append('Mercado nuevo: análisis exploratorio hasta validación temporal propia')
    return why


def apply_policy(data):
    result = deepcopy(data)
    result['results'] = sorted(result.get('results',[]), key=lambda r:(r.get('kickoff_lima') or '',r.get('match') or ''))
    result['selection_policy'] = POLICY_VERSION
    result.setdefault('calibration_status', 'Pendiente de validación temporal; probabilidades no garantizadas')
    for match in result.get('results', []):
        from analysis.context_gate import evaluate
        match['context_assessment'] = evaluate(match)
        if 'legacy_recommended_pick' not in match:
            match['legacy_recommended_pick'] = deepcopy(match.get('recommended_pick'))
        inputs = (match.get('model_audit') or {}).get('team_inputs') or {}
        sample = min((inputs.get(s) or {}).get('matches') or 0 for s in ['home', 'away'])
        eligible = match.get('pre_match_eligible') is not False
        if match.get('kickoff_lima'):
            eligible = eligible and datetime.fromisoformat(match['kickoff_lima']) > datetime.now(timezone.utc)
        candidates = []
        previews = []
        for market in match.get('all_markets', []):
            family = market.get('key','').split(':')[0]
            advanced_family = 'TEMPORAL' if family in {'TEAM_BOTH_HALVES','GOAL_EACH_HALF','BTTS_EACH_HALF'} else 'FIRST_HALF_TOTALS' if family=='FIRST_HALF_TOTALS' else next((f for f in ['CORNERS','SHOTS','CARDS'] if family.startswith(f)), None)
            market_sample = min(sample, (match.get('model_audit') or {}).get('advanced_sample_min',{}).get(advanced_family,0)) if advanced_family else sample
            if advanced_family=='TEMPORAL':
                pairs=(match.get('model_audit') or {}).get('temporal_pair_samples',{})
                market_sample=min(pairs.get('home',0),pairs.get('away',0))
            base_reasons = reasons(market, market_sample, eligible)
            market['selection_reasons'] = base_reasons+match['context_assessment']['reasons']
            market['model_preview_role'] = None
            if not base_reasons and result.get('automatic_min_probability') is None:
                previews.append(market)
            market['context_state'] = match['context_assessment']['state']
            market['sample_min'] = market_sample
            market['calibration_status'] = result['calibration_status']
            market['selection_role'] = 'Solo análisis'
            market['recommendation_tier'] = 'Solo modelo' if not offered(market) else 'Revisar' if market['selection_reasons'] else 'Valor estimado'
            quotes = [q for q in offered(market) if q[2] is not None and q[2]>=MIN_EV and q[1]*market.get('probability',0)<1.75]
            chosen = max(quotes,key=lambda q:q[2]) if quotes and not market['selection_reasons'] else None
            market['selection_bookmaker'] = ('Betano' if chosen[0]=='Betano' else market.get('bookmaker_api') or market.get('bookmaker') or match.get('bookmaker')) if chosen else None
            market['selection_odds'] = chosen[1] if chosen else None
            if result.get('automatic_min_probability') is not None and market.get('probability',0) <= result['automatic_min_probability']:
                market['selection_reasons'].append('No supera el umbral automático de probabilidad')
                market['selection_role'] = 'Solo análisis'
                market['recommendation_tier'] = 'Revisar'
            if not market['selection_reasons']:
                market['selection_score_v2'] = market.get('combined_recommendation_score', market.get('recommendation_score', 0))
                candidates.append(market)
        candidates.sort(key=lambda m: m.get('selection_score_v2', 0), reverse=True)
        selected = []
        families = set()
        for market in candidates:
            family = market['key'].split(':')[0]
            if family in families:
                continue
            families.add(family)
            selected.append(market)
            if len(selected) == (4 if result.get('automatic_min_probability') is not None else 3):
                break
        for index, market in enumerate(selected):
            market['selection_role'] = 'Principal' if index == 0 else 'Alternativa'
        match['recommended_pick'] = deepcopy(selected[0]) if selected else None
        match['alternative_picks'] = deepcopy(selected[1:])
        # Display-only model projection. Never replaces the eligible pick used by
        # Telegram, settlement or original-principal performance measurements.
        previews.sort(key=lambda m:m.get('combined_recommendation_score',m.get('recommendation_score',0)),reverse=True)
        model_selected=[]; model_families=set()
        for preview in previews:
            family=preview['key'].split(':')[0]
            if family in model_families: continue
            model_families.add(family);model_selected.append(preview)
            preview['model_preview_role']='Principal preliminar' if len(model_selected)==1 else 'Alternativa preliminar'
            if len(model_selected)==3: break
        match['model_preview_pick']=deepcopy(model_selected[0]) if model_selected else None
        match['model_preview_alternatives']=deepcopy(model_selected[1:])
        match['model_preview_notice']='Resultado preliminar del modelo; alineaciones/rotaciones sin ajuste cuantitativo validado. Cuotas históricas al corte, revalidar antes de apostar. No habilita avisos ni cuenta como principal validado.'
        match['selection_status'] = ('Candidato provisional; no apuesta automática' if selected else
            'Pendiente de alineación/contexto · sin apuesta' if eligible and not match['context_assessment']['eligible'] else 'Sin apuesta')
    from analysis.units import attach_units
    result=attach_units(result)
    if result.get('xi_experiment_enabled'):
        from services.xi_experiment import attach
        result=attach(result)
    return result


def compatible_keys(keys):
    """Alternatives are not a joint-price bet. Remove nesting/opposites too."""
    from analysis.market_extensions import asian_parts
    canonical=[]
    for key in keys:
        if key.startswith('ASIAN_HANDICAP:'):
            side,line=asian_parts(key)
            if line==0:key='DRAW_NO_BET:'+side
            elif line==.5:key='DOUBLE_CHANCE:'+('1X' if side=='HOME' else 'X2')
            elif line==-.5:key='1X2:'+side
        canonical.append(key)
    keys=canonical
    if len(set(keys))!=len(keys):return False
    if 'BTTS_OR_OVER25:YES' in keys and any(k in keys for k in ('BTTS:YES','TOTALS:OVER_2_5','BTTS_AND_OVER25:YES')):return False
    if 'BTTS_AND_OVER25:YES' in keys and any(k in keys for k in ('BTTS:YES','TOTALS:OVER_1_5','TOTALS:OVER_2_5')):return False
    families = [key.split(':')[0] for key in keys]
    if len(set(families)) != len(families):
        return False
    if 'BTTS:YES' in keys and any(k.startswith('TOTALS:OVER_1_5') for k in keys):
        return False
    if len(set(families) & {'1X2', 'DOUBLE_CHANCE', 'DRAW_NO_BET'}) > 1:
        return False
    return True
