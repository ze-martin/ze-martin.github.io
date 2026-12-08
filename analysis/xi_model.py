"""Experimental regularized Poisson GLM conditional on starting-player identity.

No hand-written absence discounts. Attack/defence player, team, league and home
coefficients are fitted on completed games; operational picks/EV/U are untouched.
"""
from collections import Counter
from datetime import datetime,timezone
import math

VERSION='xi-poisson-ridge-v1'
ALPHAS=(.001,.01,.1,1.0)

def instant(t):
    d=datetime.fromisoformat(t.replace('Z','+00:00'))
    if d.tzinfo is None:raise ValueError('Reloj sin zona')
    return d

def features(r,side,players=True):
    opponent='away' if side=='home' else 'home'
    f={'home':float(side=='home'),'attack_team:'+str(r[side+'_id']):1.,
       'defence_team:'+str(r[opponent+'_id']):1.,'league:'+str(r['league_id']):1.}
    if players:
        for pid in r[side+'_xi']:f['attack_player:'+str(pid)]=1.
        for pid in r[opponent+'_xi']:f['defence_player:'+str(pid)]=1.
    return f

def clean_records(records,cutoff):
    found={}
    for r in records:
        if str(r['fixture_id']) in found:raise ValueError('Fixture duplicado')
        if (instant(cutoff)-instant(r['kickoff'])).total_seconds()<10800:raise ValueError('Datos posteriores al corte o sin margen final de tres horas')
        for side in ('home','away'):
            ids=r[side+'_xi']
            if len(ids)!=11 or len(set(ids))!=11 or any(not isinstance(p,int) or isinstance(p,bool) or p<=0 for p in ids):
                raise ValueError('Once no verificable')
            y=r[side+'_goals']
            if not isinstance(y,(int,float)) or not math.isfinite(y) or y<0 or int(y)!=y:raise ValueError('Marcador no verificable')
        found[str(r['fixture_id'])]=r
    return sorted(found.values(),key=lambda r:(instant(r['kickoff']),str(r['fixture_id'])))

def _fit(records,alpha,players):
    import numpy as np
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import PoissonRegressor
    from sklearn.exceptions import ConvergenceWarning
    import warnings
    rows=[features(r,s,players) for r in records for s in ('home','away')]
    y=np.array([r[s+'_goals'] for r in records for s in ('home','away')],dtype=float)
    if not y.sum():raise ValueError('Muestra sin goles: ajuste no identificable')
    encoder=DictVectorizer();x=encoder.fit_transform(rows)
    model=PoissonRegressor(alpha=alpha,max_iter=1500,tol=1e-7)
    with warnings.catch_warnings():
        warnings.simplefilter('error',ConvergenceWarning);model.fit(x,y)
    return {'features':encoder.get_feature_names_out().tolist(),'coefficients':model.coef_.tolist(),
            'intercept':float(model.intercept_),'alpha':alpha,'players':players}

def intensity(model,r,side):
    weights=dict(zip(model['features'],model['coefficients']))
    eta=model['intercept']+sum(weights.get(k,0.)*v for k,v in features(r,side,model['players']).items())
    if not math.isfinite(eta) or not -20<eta<math.log(20):raise ValueError('Intensidad fuera del dominio numérico del experimento')
    return math.exp(eta)

def score_probability(key,home,away):
    """Exact score-grid aggregation for supported FULL_TIME markets only."""
    if not all(math.isfinite(v) and 0<v<20 for v in (home,away)):raise ValueError('Intensidad inválida')
    family,selection=key.split(':',1)
    if family not in {'1X2','DOUBLE_CHANCE','BTTS','TOTALS','TEAM_TOTAL_HOME','TEAM_TOTAL_AWAY','DRAW_NO_BET'}:return None
    bound=math.ceil(max(home,away)+12*math.sqrt(max(home,away))+15)
    ph=[math.exp(-home)];pa=[math.exp(-away)]
    for i in range(1,bound+1):ph.append(ph[-1]*home/i);pa.append(pa[-1]*away/i)
    win=draw=loss=btts=event=0.
    for h,hp in enumerate(ph):
        for a,ap in enumerate(pa):
            mass=hp*ap
            if h>a:win+=mass
            elif h==a:draw+=mass
            else:loss+=mass
            if h and a:btts+=mass
            if family in {'TOTALS','TEAM_TOTAL_HOME','TEAM_TOTAL_AWAY'}:
                try:direction,line=selection.split('_',1);line=float(line.replace('_','.'))
                except ValueError:return None
                if direction not in {'OVER','UNDER'} or line%1!=.5:return None
                goals=h+a if family=='TOTALS' else h if family=='TEAM_TOTAL_HOME' else a
                if (direction=='OVER' and goals>line) or (direction=='UNDER' and goals<line):event+=mass
    total=sum(ph)*sum(pa)
    if abs(total-1)>1e-9:raise ValueError('Cola Poisson no despreciable')
    maps={'1X2':{'HOME':win,'DRAW':draw,'AWAY':loss},'DOUBLE_CHANCE':{'1X':win+draw,'X2':draw+loss,'12':win+loss},
          'BTTS':{'YES':btts,'NO':total-btts},'DRAW_NO_BET':{'HOME':win/(win+loss),'AWAY':loss/(win+loss)}}
    return event/total if family in {'TOTALS','TEAM_TOTAL_HOME','TEAM_TOTAL_AWAY'} else maps[family].get(selection)

def _loss(model,records):
    vals=[]
    for r in records:
        for s in ('home','away'):
            mu=intensity(model,r,s);y=r[s+'_goals']
            vals.append(mu-y*math.log(mu)+math.lgamma(y+1))
    return sum(vals)/len(vals)

def train(records,cutoff):
    records=clean_records(records,cutoff)
    dates=sorted({instant(r['kickoff']) for r in records})
    if len(records)<60 or len(dates)<15:raise ValueError('Muestra global insuficiente: mínimo provisional 60 partidos y 15 fechas distintas')
    t1=dates[int(len(dates)*.6)];t2=dates[int(len(dates)*.8)]
    first=[r for r in records if instant(r['kickoff'])<t1]
    validation=[r for r in records if t1<=instant(r['kickoff'])<t2]
    test=[r for r in records if instant(r['kickoff'])>=t2]
    if min(len(first),len(validation),len(test))<10:raise ValueError('Separación temporal insuficiente')
    chosen={};fitted={};test_loss={}
    for players in (False,True):
        tried=[(_loss(m:=_fit(first,a,players),validation),a) for a in ALPHAS]
        chosen[players]=min(tried)[1]
        fitted[players]=_fit(first+validation,chosen[players],players)
        test_loss[players]=_loss(fitted[players],test)
    brier={}
    for key in ['1X2:HOME','BTTS:YES','TOTALS:OVER_2_5','TOTALS:UNDER_3_5','TEAM_TOTAL_HOME:UNDER_1_5']:
        scores={}
        for players,model in fitted.items():
            errs=[]
            for r in test:
                p=score_probability(key,intensity(model,r,'home'),intensity(model,r,'away'))
                h,a=r['home_goals'],r['away_goals']
                outcome={'1X2:HOME':h>a,'BTTS:YES':h>0 and a>0,'TOTALS:OVER_2_5':h+a>2.5,'TOTALS:UNDER_3_5':h+a<3.5,'TEAM_TOTAL_HOME:UNDER_1_5':h<1.5}[key]
                errs.append((p-float(outcome))**2)
            scores['xi' if players else 'team_only']=sum(errs)/len(errs)
        brier[key]=scores
    player_counts=Counter();team_counts=Counter()
    for r in records:
        for side in ('home','away'):
            team_counts[str(r[side+'_id'])]+=1
            player_counts.update(str(p) for p in r[side+'_xi'])
    model=_fit(records,chosen[True],True)
    return {'version':VERSION,'cutoff':cutoff,'fitted_at':datetime.now(timezone.utc).isoformat(),'model':model,
            'player_starts':dict(player_counts),'team_matches':dict(team_counts),
            'audit':{'version':VERSION,'matches':len(records),'train':len(first),'validation':len(validation),'test':len(test),
                     'split_train_end':t1.isoformat(),'split_validation_end':t2.isoformat(),
                     'alpha_xi':chosen[True],'alpha_team_only':chosen[False],
                     'test_nll_xi':test_loss[True],'test_nll_team_only':test_loss[False],
                     'brier':brier,'better_test_nll':test_loss[True]<test_loss[False],
                     'validation_uses_actual_historical_xi':True,'calibration_validated':False,
                     'causal_player_impacts':False,'operational_policy_enabled':False}}

def predict(artifact,fixture,key,home_xi,away_xi):
    r={**fixture,'home_xi':list(home_xi),'away_xi':list(away_xi)}
    for s in ('home','away'):
        ids=r[s+'_xi']
        if len(ids)!=11 or len(set(ids))!=11:raise ValueError('Once '+s+' incompleto')
        if artifact['team_matches'].get(str(r[s+'_id']),0)<8:raise ValueError('Equipo '+s+' con menos de ocho históricos')
        if any(artifact['player_starts'].get(str(p),0)<3 for p in ids):raise ValueError('Jugador del XI con menos de tres titularidades en la muestra')
    h=intensity(artifact['model'],r,'home');a=intensity(artifact['model'],r,'away')
    p=score_probability(key,h,a)
    if p is None:raise ValueError('Mercado sin modelo XI específico (solo goles/resultado a tiempo completo)')
    return {'probability':p,'expected_home_goals':h,'expected_away_goals':a,'market_key':key}
