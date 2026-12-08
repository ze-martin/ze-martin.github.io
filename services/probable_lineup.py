"""Descriptive lineup scenarios, not confirmed XIs or player-impact probabilities."""
from collections import Counter

VERSION='lineup-scenarios-v1'
ROLES=('G','D','M','F')

def availability(rows, team_id):
    result={}
    for row in rows:
        if str(row.get('team',{}).get('id'))!=str(team_id):continue
        p=row.get('player',{});pid=p.get('id')
        if not isinstance(pid,int) or isinstance(pid,bool):continue
        typ=str(p.get('type','')).strip().casefold()
        reason=str(p.get('reason') or '')
        state='unavailable' if typ=='missing fixture' else 'doubtful' if typ=='questionable' else 'unverified'
        item={'id':pid,'name':p.get('name') or str(pid),'status':state,'provider_type':p.get('type'),
              'reason':reason,'kind':'suspension' if any(x in reason.casefold() for x in ('suspend','suspension','red card','yellow cards')) else 'injury_or_other',
              'source':'API-Football injuries; fixture-specific report, not independent medical confirmation'}
        if pid not in result:result[pid]=item
        elif result[pid]!=item:
            result[pid]={'id':pid,'name':item['name'],'status':'conflict','reason':'Registros de disponibilidad contradictorios','source':item['source']}
    return list(result.values())

def project(history, reports, confirmed=None):
    """Reference formation from observed XI; rank same-role replacements only."""
    reports={r['id']:r for r in reports}
    people={};forms=[]
    for rank,game in enumerate(history):
        players=game.get('players') or []
        if len(players)!=11 or len({p.get('id') for p in players})!=11:continue
        if game.get('formation'):forms.append(game['formation'])
        for p in players:
            pid=p.get('id');pos=p.get('position')
            if not isinstance(pid,int) or pos not in ROLES:continue
            item=people.setdefault(pid,{'id':pid,'name':p.get('name') or str(pid),'position':pos,'starts':0,'recency':rank})
            item['starts']+=1
    formation=Counter(forms).most_common(1)[0][0] if forms else None
    reference=next((g for g in history if g.get('formation')==formation and len(g.get('players',[]))==11),None) if formation else None
    shape=Counter(p.get('position') for p in reference['players']) if reference else Counter()
    valid_shape=shape.get('G')==1 and sum(shape.values())==11 and set(shape)<=set(ROLES)
    baseline=sorted(people.values(),key=lambda p:(-p['starts'],p['recency'],p['name']))
    def scenario(include_doubts):
        chosen=[];missing={}
        if valid_shape:
            for pos in ROLES:
                candidates=[p for p in baseline if p['position']==pos and reports.get(p['id'],{}).get('status') not in
                            ({'unavailable','unverified','conflict'} if include_doubts else {'unavailable','doubtful','unverified','conflict'})]
                chosen.extend(candidates[:shape[pos]])
                if len(candidates)<shape[pos]:missing[pos]=shape[pos]-len(candidates)
        return {'players':chosen,'unfilled_roles':missing,'complete':valid_shape and len(chosen)==11,
                'includes_doubts':include_doubts,'confirmed':False}
    base=scenario(False)
    doubts=[r for r in reports.values() if r['status']=='doubtful']
    conflicts=[]
    for pid in confirmed or []:
        if reports.get(pid,{}).get('status') in {'unavailable','conflict'}:conflicts.append(reports[pid])
    return {'version':VERSION,'state':'Once confirmado disponible; escenario histórico separado' if confirmed else 'Muestra reducida: escenario descriptivo no confirmado' if len(history)<4 else 'Escenario probable descriptivo' if base['complete'] else 'Cobertura insuficiente: no se completa el once',
            'confirmed_ids':list(confirmed or []),
            'reference_formation':formation,'historical_lineups':len(history),'base':base,
            'if_doubts_cleared':scenario(True) if doubts else None,
            'unavailable':[r for r in reports.values() if r['status']=='unavailable'],
            'doubtful':doubts,'unverified':[r for r in reports.values() if r['status'] in {'unverified','conflict'}],
            'confirmed_availability_conflicts':conflicts,'probability_adjustment':None,
            'limitations':['Esquema de referencia observado, no formación táctica pronosticada ni once oficial.',
                          'Candidatos por frecuencia de titularidad y posición general en hasta seis onces; no mide calidad del sustituto.',
                          'Una duda se evalúa con/sin participación; no se convierte en baja confirmada.',
                          'Sin noticia de baja no equivale a disponibilidad confirmada. No contempla fichajes sin histórico ni todas las decisiones técnicas.',
                          'Sin pesos de escenarios ni modificación de goles esperados, probabilidad, EV, política o U.']}
