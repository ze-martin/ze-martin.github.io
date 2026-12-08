"""Fail closed on missing/stale lineups and material, unmodelled squad changes."""
from datetime import datetime, timezone
from services.squad_context import timestamp, VERSION, ROTATION_CHANGES, MIN_HISTORY


def evaluate(match, now=None):
    now = now or datetime.now(timezone.utc)
    context = match.get('squad_context') or {}
    why = []
    if context.get('version')!=VERSION or str(context.get('fixture_id'))!=str(match.get('match_id')):
        why.append('Contexto de plantilla no verificado para este partido')
    try:
        kickoff=timestamp(match['kickoff_lima'])
        if timestamp(context['kickoff_at'])!=kickoff:
            why.append('Cambió el horario: revalidar contexto')
        captured=timestamp(context['queried_at'])
        if not 0 <= (now-captured).total_seconds() <= 600:
            why.append('Revisión de alineaciones vencida o reloj no válido')
        if (kickoff-captured).total_seconds()>5400:
            why.append('Análisis anticipado: pendiente de revisión cerca del inicio')
        if not 0 <= (now-timestamp(context['injuries_queried_at'])).total_seconds() <= 600:
            why.append('Revisión de bajas vencida o no verificada')
    except (KeyError, ValueError, TypeError, AttributeError):
        why.append('Relojes de contexto no verificables')
    if context.get('errors'): why.append('Datos de plantilla incompletos; requiere revisión')
    for side in ['home','away']:
        team=(context.get('sides') or {}).get(side) or {}
        label='local' if side=='home' else 'visitante'
        xi=team.get('starters') or []
        if not team.get('confirmed') or len(xi)!=11 or len(set(xi))!=11 or None in xi:
            why.append('Alineación '+label+' no confirmada')
        history=team.get('history') or []
        usual=team.get('usual_starters') or []
        history_valid=len(history)>=MIN_HISTORY and len({r.get('fixture_id') for r in history})==len(history)
        try:
            history_valid=history_valid and all(timestamp(r['kickoff'])<min(kickoff,now) and len(set(r['starters']))==11 for r in history)
        except (KeyError, ValueError, TypeError, UnboundLocalError): history_valid=False
        if not team.get('history_sufficient') or not history_valid or len(set(usual))!=11:
            why.append('Muestra de titulares habituales '+label+' insuficiente')
        changes=len(set(usual)-set(xi))
        if team.get('confirmed') and changes>=ROTATION_CHANGES:
            why.append('Rotación importante '+label+': '+str(changes)+' cambios; impacto no modelado')
        if team.get('usual_absences_reported'):
            why.append('Bajas reportadas entre titulares habituales '+label+'; impacto no modelado')
        if (team.get('probable_lineup') or {}).get('confirmed_availability_conflicts'):
            why.append('Once confirmado contradice bajas reportadas '+label+': revisar fuentes')
    news=context.get('news') or {}
    if news.get('state')=='invalid': why.append('Evidencia de noticias inválida o vencida')
    if news.get('state')=='reviewed':
        try:
            if not news['sources'] or any(not 0 <= (now-timestamp(s['checked_at'])).total_seconds()<=86400 for s in news['sources']):
                why.append('Revisión de noticias vencida')
        except (KeyError, ValueError, TypeError): why.append('Revisión de noticias no verificable')
    if news.get('rotation_risk') is True:
        why.append('Fuente oficial advierte rotación o ausencia relevante; requiere revisión')
    warnings=[] if news.get('state')=='reviewed' else ['Noticias oficiales no verificadas; no afirmar ausencia de rotaciones anunciadas']
    return {'version':'context-gate-v1','state':'Pendiente de alineación/contexto' if why else 'Contexto verificado al corte',
        'eligible':not why,'reasons':list(dict.fromkeys(why)),'warnings':warnings,
        'news_findings':[s.get('finding','') for s in news.get('sources',[])],
        'news_sources':[s.get('url','') for s in news.get('sources',[])],
        'probability_adjusted':False,'note':'Guardas provisionales; no calibran la probabilidad ni garantizan el resultado'}
