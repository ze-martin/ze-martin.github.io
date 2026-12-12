"""Recover a completed local fit after a later stage failed; never renew odds."""
import argparse,json,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))

def recover(source,model):
    data=json.loads(source.read_text(encoding='utf-8'));model=model.resolve()
    if not model.is_relative_to((ROOT/'data/xi_models').resolve()):raise ValueError('Not a private XI artifact')
    artifact=json.loads(model.read_text(encoding='utf-8'))
    if set(artifact['fixtures'])!={str(m['match_id']) for m in data['results']}:raise ValueError('Different fixture scope')
    if not all('player_analysis' in m for m in data['results']):raise ValueError('Player stage incomplete')
    data.update(xi_model_private=str(model),xi_experiment_enabled=True,xi_experiment_audit=artifact['audit'],
                unit_recommendations_enabled=True,report_scope='full')
    data['api_odds_observed_audit']=[]
    data['recovery_audit']={'created_at':datetime.now(timezone.utc).isoformat(),'source':source.name,
                            'reason':'Reutilizado ajuste finalizado; las cuotas y contexto se consultarán de nuevo al importar, sin renovar relojes históricos'}
    target=source.with_name(source.stem+'_prepared_recovery_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')
    with target.open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
    return target

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--xi-model',type=Path,required=True)
    a=p.parse_args();print(recover(a.source,a.xi_model))
