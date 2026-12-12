"""Versioned exploratory markets. Exact score payoffs; no operational promotion."""
import math

VERSION='market-extension-v1.1'
FAMILIES={'ASIAN_HANDICAP','BTTS_OR_OVER25','BTTS_AND_OVER25','TEAM_BOTH_HALVES','GOAL_EACH_HALF','BTTS_EACH_HALF'}
LINES=(-2,-1.75,-1.5,-1.25,-1,-.75,-.5,-.25,0,.25,.5,.75,1,1.25,1.5,1.75,2,2.5)

def asian_key(side,line):
    if side not in {'HOME','AWAY'} or not math.isfinite(line) or abs(line)>4 or abs(line*4-round(line*4))>1e-8:
        raise ValueError('Invalid Asian handicap side/line')
    return 'ASIAN_HANDICAP:'+side+'_'+('M' if line<0 else 'P')+format(abs(line),'g').replace('.','_')

def asian_parts(key):
    side,raw=key.split(':',1)[1].split('_',1)
    line=float(raw[1:].replace('_','.'))*(-1 if raw[0]=='M' else 1)
    if asian_key(side,line)!=key:raise ValueError('Noncanonical Asian key')
    return side,line

def asian_grade(margin,line):
    q=round(line*4)
    if abs(line*4-q)>1e-8:raise ValueError('Not a quarter line')
    parts=[line] if q%2==0 else [(q-1)/4,(q+1)/4]
    signs=[1 if margin+x>0 else -1 if margin+x<0 else 0 for x in parts]
    value=sum(signs)/len(signs)
    return {1:'won',.5:'half_won',0:'void',-.5:'half_lost',-1:'lost'}[value]

def score_extension_probabilities(grid):
    out={}
    for mode in ('OR','AND'):
        yes=sum(p for h,a,p in grid if ((h>0 and a>0) or h+a>=3)) if mode=='OR' else sum(p for h,a,p in grid if h>0 and a>0 and h+a>=3)
        out['BTTS_'+mode+'_OVER25:YES']=yes
        out['BTTS_'+mode+'_OVER25:NO']=max(0,1-yes)
    distributions={}
    for side in ('HOME','AWAY'):
        for line in LINES:
            key=asian_key(side,line); dist={x:0.0 for x in ('won','half_won','void','half_lost','lost')}
            for h,a,p in grid:dist[asian_grade(h-a if side=='HOME' else a-h,line)]+=p
            distributions[key]=dist
            out[key]=dist['won']+dist['half_won']
    return out,distributions

def attach_payoffs(rows,distributions):
    for row in rows:
        key=row['key'];family=key.split(':')[0]
        if family not in FAMILIES:continue
        row.update(market_extension_version=VERSION,experimental_market=True,calibration_validated=False,
                   market_validation='Exploratorio: requiere validación temporal propia; no principal ni Telegram')
        row['risk']=(row.get('risk') or '')+' · Exploratorio, no principal. '
        if family in {'TEAM_BOTH_HALVES','GOAL_EACH_HALF','BTTS_EACH_HALF'}:
            row['risk']+='Poisson por mitad con tasas HT/FT emparejadas; independencia temporal no validada; no ajusta estado del partido.'
        if key in distributions:
            d=distributions[key];w=d['won']+.5*d['half_won'];loss=d['lost']+.5*d['half_lost']
            row.update(outcome_probabilities=d,probability_definition='Probabilidad de beneficio completo o parcial; devolución separada',
                       push_probability=d['void'],fair_odds=round(1+loss/w,4) if w>0 else None)
            side,line=asian_parts(key)
            row['equivalent_market']=('DRAW_NO_BET:'+side if line==0 else 'DOUBLE_CHANCE:'+('1X' if side=='HOME' else 'X2') if line==.5 else '1X2:'+side if line==-.5 else None)
            row['risk']+='Liquidación: '+', '.join(k+' '+format(v,'.1%') for k,v in d.items())+'. No multiplicar como apuesta independiente de un mercado equivalente.'
        if row.get('odds') is not None:row['ev']=round(market_ev(row,row['odds']),4)
    return rows

def market_ev(row,odds):
    if odds is None:return None
    if not math.isfinite(odds) or odds<=1:raise ValueError('Invalid decimal odds')
    d=row.get('outcome_probabilities')
    if d is not None:
        if any(not isinstance(d.get(k),(int,float)) or not 0<=d[k]<=1 for k in ('won','half_won','void','half_lost','lost')) or abs(sum(d.values())-1)>1e-6:
            raise ValueError('Invalid payout distribution')
        return (d['won']+.5*d['half_won'])*(odds-1)-d['lost']-.5*d['half_lost']
    return (1-row.get('push_probability',0))*(row['probability']*odds-1)

def label(key):
    family,selection=key.split(':',1)
    if family=='ASIAN_HANDICAP':
        side,line=asian_parts(key);return 'Hándicap asiático '+('local' if side=='HOME' else 'visitante')+' '+format(line,'+g')+' · 90 min · Prob. de beneficio'
    if family in {'BTTS_OR_OVER25','BTTS_AND_OVER25'}:
        return 'Ambos anotan '+('O' if family=='BTTS_OR_OVER25' else 'Y')+' más de 2,5 goles · '+('Sí' if selection=='YES' else 'No')
    if family=='TEAM_BOTH_HALVES':return ('Local' if selection.startswith('HOME') else 'Visitante')+' marca en ambos tiempos · '+('Sí' if selection.endswith('YES') else 'No')
    if family=='GOAL_EACH_HALF':return 'Algún gol en cada tiempo · '+('Sí' if selection=='YES' else 'No')
    if family=='BTTS_EACH_HALF':return 'Ambos equipos anotan en cada tiempo · '+('Sí' if selection=='YES' else 'No')
    return None

def temporal_probabilities(context):
    profiles=context.get('first_half_goals',{})
    if any((profiles.get(s) or {}).get('paired_samples',0)<8 for s in ('home','away')):return {}
    rates={}
    for half in ('first','second'):
        for side,opp in (('home','away'),('away','home')):
            own=profiles[side].get(half+'_paired_for_avg');against=profiles[opp].get(half+'_paired_against_avg')
            if any(not isinstance(x,(float,int)) or not math.isfinite(x) or x<0 for x in (own,against)):return {}
            rates[side,half]=(own+against)/2
    # A finite zero-event sample cannot justify a deterministic future half.
    # Without a validated temporal prior, abstain rather than clamp a probability.
    if any(v<=0 for v in rates.values()):return {}
    p={(s,h):1-math.exp(-v) for (s,h),v in rates.items()}
    result={}
    for side in ('home','away'):
        yes=p[side,'first']*p[side,'second']
        result['TEAM_BOTH_HALVES:'+side.upper()+'_YES']=yes
        result['TEAM_BOTH_HALVES:'+side.upper()+'_NO']=1-yes
    yes=(1-math.exp(-rates['home','first']-rates['away','first']))*(1-math.exp(-rates['home','second']-rates['away','second']))
    result.update({'GOAL_EACH_HALF:YES':yes,'GOAL_EACH_HALF:NO':1-yes})
    both=math.prod(p.values());result.update({'BTTS_EACH_HALF:YES':both,'BTTS_EACH_HALF:NO':1-both})
    return result

def report_audit_html(data):
    import html
    snapshot_version=html.escape(', '.join(sorted({m.get('market_extension_version') for m in data.get('results',[]) if m.get('market_extension_version')})) or VERSION)
    rows=[]
    for match in data.get('results',[]):
        markets=match.get('all_markets',[]);counts={f:sum(q['key'].startswith(f+':') for q in markets) for f in FAMILIES}
        samples=(match.get('model_audit') or {}).get('temporal_pair_samples',{})
        rows.append('<tr><td>'+html.escape(match['match'])+'</td><td>'+str(counts['ASIAN_HANDICAP'])+'</td><td>'+str(counts['BTTS_OR_OVER25']+counts['BTTS_AND_OVER25'])+'</td><td>'+str(sum(counts[f] for f in ('TEAM_BOTH_HALVES','GOAL_EACH_HALF','BTTS_EACH_HALF')))+'</td><td>'+html.escape(str(samples))+' · '+html.escape(str((match.get('model_audit') or {}).get('temporal_model_status','Estado temporal no registrado en este snapshot')))+'</td></tr>')
    return '<section class="card panel" data-view="auditoria" hidden><h2>Catálogo ampliado · '+snapshot_version+'</h2><p>Nuevos mercados exploratorios: no alteran principales, U ni Telegram hasta validación temporal propia. Hándicap asiático: Prob = beneficio completo o parcial; ver probabilidades de ganar/medio ganar/devolver/medio perder/perder en Riesgo y CSV. Cuota justa y EV usan el pago esperado, no p × cuota − 1 si existen devoluciones.</p><p>Modelos por tiempos: dos Poisson con tasas HT y FT emparejadas; mínimo ocho partidos por equipo. Independencia entre mitades no validada. Sin cobertura o con alguna tasa temporal nula: no se calcula, en vez de presentar 100% de certeza. Jugadores: hasta doce partidos, modelo Gamma-Poisson por exposición y posición, sin titularidad o minutos futuros supuestos, sin EV. Rachas y motivación no provocan aumentos arbitrarios.</p><p>Alternativas no son una combinada recomendada. AH 0 equivale a DNB; AH +0,5 a doble oportunidad; ambos anotan implica más de 1,5. No multiplicar probabilidades correlacionadas, no sumar cuotas ni fabricar el precio conjunto. AH de API con línea visitante ambigua no se importa sin equivalencia verificada.</p><table><tr><th>Partido</th><th>AH</th><th>BTTS O/Y</th><th>Por tiempos</th><th>Muestras HT/FT L/V</th></tr>'+''.join(rows)+'</table></section>'
