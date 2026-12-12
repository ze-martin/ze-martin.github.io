"""Gamma-Poisson player watchlist. Conditional exposure, not a betting forecast."""
import math
VERSION='player-gamma-poisson-v1'

def project(history,metric,peers,threshold=1):
    observed=[r for r in history if isinstance(r.get(metric),(int,float)) and not isinstance(r.get(metric),bool)
              and math.isfinite(r[metric]) and r[metric]>=0 and isinstance(r.get('minutes'),(int,float))
              and math.isfinite(r['minutes']) and r['minutes']>0]
    peers=[(g,m) for g,m in peers if math.isfinite(g) and g>=0 and math.isfinite(m) and m>0]
    minutes=sum(r['minutes'] for r in observed)
    base={'version':VERSION,'status':'No calculada','probabilities':{},'operational':False,
          'penalty_taker':'No verificado','motivation_adjustment':False,
          'notice':'Escenarios de minutos, no probabilidad incondicional; prior de dos partidos provisional, sin validación temporal, EV ni U. No supone penales por racha o título de goleador.'}
    if len(observed)<8 or minutes<600:
        return dict(base,reason='Se requieren ocho apariciones con dato y 600 minutos propios')
    if len(peers)<3:return dict(base,reason='Sin tres compañeros con posición y exposición suficientes para el prior')
    exposure=sum(m for g,m in peers);prior=sum(g for g,m in peers)/exposure if exposure else 0
    if prior<=0:return dict(base,reason='Prior de posición sin eventos observados; no se inventa una tasa')
    alpha=sum(r[metric] for r in observed)+180*prior;beta=minutes+180
    # Posterior predictive negative-binomial tail (integrates uncertainty in rate).
    def tail(t):
        prob0=(beta/(beta+t))**alpha
        mass=prob0;cdf=mass
        for k in range(1,threshold):
            mass*=((alpha+k-1)/k)*(t/(beta+t));cdf+=mass
        return max(0,min(1,1-cdf))
    return dict(base,status='Experimental · condicionado a minutos',reason=None,
                probabilities={str(t):tail(t) for t in (30,60,75,90)},sample=len(observed),observed_minutes=minutes,
                expected_per90=alpha/beta*90,prior_peer_count=len(peers))

def describe(value):
    if not value:return ''
    if not value.get('probabilities'):return 'Modelo regularizado: No calculada · '+str(value.get('reason',''))
    return 'Modelo regularizado experimental: '+', '.join(t+' min '+format(p,'.1%') for t,p in value['probabilities'].items())+'. No es probabilidad de titularidad ni pronóstico incondicional.'
