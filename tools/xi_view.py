"""Public projection of a fitted XI experiment, never its private artifact."""
import html

def label(match):
    p=match.get('xi_prediction') or {}
    v=p.get('probability')
    return f'{100*v:.1f}% · experimental' if v is not None else 'No calculada'

def details(match):
    p=match.get('xi_prediction') or {}
    if not p:return ''
    esc=lambda x:html.escape(str(x if x is not None else 'No disponible'))
    parts=['<details><summary>Ver modelo XI</summary><p>'+esc(p.get('status'))+'</p>']
    if p.get('reason'):parts.append('<p>'+esc(p['reason'])+'</p>')
    parts.append('<p>'+esc(p.get('notice'))+'</p><p>Corte entrenamiento: '+esc(p.get('cutoff_training'))+'</p><p>Consulta XI: '+esc(p.get('context_queried_at'))+'</p>')
    for s in p.get('scenarios',[]):
        v=s.get('probability');value=f'{v*100:.1f}%' if v is not None else 'No calculada: '+s.get('reason','Sin cobertura')
        parts.append('<p>'+esc(s['label'])+': '+esc(value)+'</p>')
    return ''.join(parts)+'</details>'

def audit_html(data):
    a=data.get('xi_experiment_audit') or {}
    esc=lambda x:html.escape(str(x))
    if not a.get('matches'):
        if not a.get('status') and not a.get('reason'):return ''
        return ('<section class="card panel" data-view="auditoria" hidden><h2>Modelo XI experimental · no calculado</h2><p>'
                +esc(a.get('status','No calculada'))+': '+esc(a.get('reason','Sin cobertura verificable'))
                +'. No modifica las probabilidades del modelo principal, picks, EV o U.</p></section>')
    rows=''.join('<tr><td>'+esc(k)+'</td><td>'+format(v['team_only'],'.4f')+'</td><td>'+format(v['xi'],'.4f')+'</td></tr>' for k,v in a.get('brier',{}).items())
    return '<section class="card panel" data-view="auditoria" hidden><h2>Modelo XI experimental · validación temporal</h2><p>'+esc(a['matches'])+' partidos: '+esc(a['train'])+' entrenamiento, '+esc(a['validation'])+' elección de regularización, '+esc(a['test'])+' prueba posterior intacta. Misma partición por fixture para ambos lados; sin mezclar filas del mismo partido entre entrenamiento y prueba.</p><p>La prueba condiciona en los onces históricos REALES: no valida la exactitud de nuestras formaciones probables. Modelo observacional, no causal; no calibrado y sin activación operativa.</p><p><b>'+('Mejora NLL en esta prueba, sin validar calibración ni justificar apuestas.' if a['better_test_nll'] else 'No superó globalmente al modelo comparable sin jugadores en esta prueba.')+'</b></p><p>NLL medio (menor es mejor): sin jugadores '+format(a['test_nll_team_only'],'.4f')+'; XI '+format(a['test_nll_xi'],'.4f')+'. Regularización XI elegida: '+esc(a['alpha_xi'])+'. El comparador es otro GLM sin jugadores, no el modelo original Poisson-shrink-v2.</p><table><thead><tr><th>Mercado</th><th>Brier sin jugadores</th><th>Brier XI</th></tr></thead><tbody>'+rows+'</tbody></table></section>'
