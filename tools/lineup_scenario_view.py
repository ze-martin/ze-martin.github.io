"""Escape and display descriptive lineup scenarios without changing selections."""
import html

def scenario_html(match):
    data=match.get('lineup_scenarios') or {}
    if not data:return ''
    esc=lambda v:html.escape(str(v if v is not None else 'No disponible'))
    parts=['<details><summary>Ver escenarios de once</summary><p>Escenarios, no alineaciones confirmadas. Consulta: '+esc(data.get('queried_at'))+'</p>']
    for side in ('home','away'):
        s=data.get('sides',{}).get(side) or {}
        parts.append('<h4>'+esc(s.get('team',side))+'</h4><p>'+esc(s.get('state'))+' · Esquema observado: '+esc(s.get('reference_formation'))+' · Onces históricos: '+esc(s.get('historical_lineups'))+'</p>')
        if s.get('confirmed_players'):
            parts.append('<p><b>Once confirmado API, separado del escenario:</b> '+esc('; '.join(p.get('name') or str(p['id']) for p in s['confirmed_players']))+'</p>')
        for label,key in [('Sin dudas habilitadas','base'),('Si las dudas reciben el alta','if_doubts_cleared')]:
            scenario=s.get(key)
            if scenario is None:continue
            names=[p['name']+' ('+p['position']+'; titular '+str(p['starts'])+' veces)' for p in scenario['players']]
            parts.append('<p><b>'+label+':</b> '+esc('; '.join(names) or 'Muestra insuficiente')+'</p>')
            if not scenario['complete']:parts.append('<p>Once incompleto: no se inventan sustitutos. Plazas sin cubrir: '+esc(scenario.get('unfilled_roles'))+'</p>')
        for label,key in [('Bajas reportadas','unavailable'),('En duda, no baja confirmada','doubtful'),('Disponibilidad no verificable','unverified')]:
            items=s.get(key,[])
            parts.append('<p><b>'+label+':</b> '+esc('; '.join(p['name']+': '+p.get('reason','') for p in items) or 'Sin registros en esta consulta; no demuestra ausencia de bajas')+'</p>')
        parts.append('<p>'+esc(' '.join(s.get('limitations',[])))+'</p>')
    return ''.join(parts)+'</details>'

def scenario_csv(match):
    d=match.get('lineup_scenarios') or {}
    out={'escenarios_version':d.get('version',''),'escenarios_consulta_utc':d.get('queried_at','')}
    for side,tag in [('home','local'),('away','visita')]:
        s=d.get('sides',{}).get(side) or {}
        out['esquema_observado_'+tag]=s.get('reference_formation') or ''
        out['once_probable_'+tag]='; '.join(p['name'] for p in (s.get('base') or {}).get('players',[]))
        out['bajas_'+tag]='; '.join(p['name']+': '+p.get('reason','') for p in s.get('unavailable',[]))
        out['dudas_'+tag]='; '.join(p['name']+': '+p.get('reason','') for p in s.get('doubtful',[]))
    return out
