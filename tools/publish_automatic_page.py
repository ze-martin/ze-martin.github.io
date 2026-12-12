"""Publish only automatico.html, preserving remote files and the user's worktree."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.request
import re

ROOT = Path(__file__).resolve().parents[1]
MATCH_CARD_PUBLIC_FILES = {
    'analysis/market_extensions.py','analysis/player_experiment.py','analysis/model.py','analysis/settlement.py',
    'analysis/evaluator.py',
    'tools/recover_prepared_review.py',
    'services/player_markets.py','tools/enrich_protocol_with_betano.py','tools/test_market_extensions.py','docs/MERCADOS_AMPLIADOS_20261211.md',
    'tools/import_betano_bridge.py','tools/test_betano_bridge.py','tools/finish_restricted_protocol.py',
    'tools/publish_automatic_page.py','docs/MODELO_XI_EXPERIMENTAL_20261207.md',
    'analysis/xi_model.py','services/xi_experiment.py','tools/xi_view.py','tools/test_xi_model.py','requirements-xi.txt',
    'analysis/units.py', 'analysis/policy.py', 'db/performance_store.py',
    'tools/export_protocol_html.py', 'tools/test_unit_recommendations.py',
    'analysis/context_gate.py','analysis/automatic_quote_safety.py','services/squad_context.py',
    'tools/test_squad_context.py','tools/test_protocol_v2.py',
    'services/probable_lineup.py','tools/lineup_scenario_view.py','tools/test_probable_lineup.py',
    'fichas.html', 'outputs/match_cards.json', 'dashboard/match_cards.html',
    'tools/build_match_cards.py', 'services/match_profiles.py', 'tools/test_match_cards.py',
    'tools/build_pages_site.py', '.github/workflows/deploy-pages.yml',
    'apis/football_api.py', 'tools/generate_protocol_probabilities.py',
    'services/manual_api_budget.py', 'services/automatic_api_budget.py',
}


def publish(files=None):
    files = files or ['automatico.html']
    for name in files:
        if name not in MATCH_CARD_PUBLIC_FILES and name not in {'automatico.html', 'index.html', 'latest.html','dashboard.html','dashboard/public.html','outputs/dashboard_data.json','outputs/performance_summary.json','performance_summary.json'} and not re.fullmatch(r'(?:reports|outputs)/protocolo_\d{8}_full_pc(?:_todos_los_mercados\.csv|_jugadores\.csv|\.html)', name):
            raise RuntimeError('Archivo fuera de la lista pública autorizada')
    def git(*args, input=None, env=None):
        return subprocess.run(['git', *args], cwd=ROOT, input=input, text=True,
                              capture_output=True, check=True, env=env, timeout=90).stdout.strip()
    if git('remote', 'get-url', 'origin') != 'https://github.com/ze-martin/ze-martin.github.io.git':
        raise RuntimeError('Repositorio de publicación no autorizado')
    git('fetch', 'origin', 'main')
    parent = git('rev-parse', 'origin/main')
    with tempfile.TemporaryDirectory(prefix='apuestas-index-') as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory)/'index'))
        git('read-tree', parent, env=env)
        for name in files:
            blob = git('hash-object', '-w', '--', name)
            git('update-index', '--add', '--cacheinfo', '100644', blob, name, env=env)
        tree = git('write-tree', env=env)
        if tree != git('rev-parse', parent+'^{tree}'):
            commit = git('commit-tree', tree, '-p', parent,
                         input=('Publicar protocolo completo y actualizar archivo\n' if any(n.startswith('reports/') for n in files) else 'Actualizar agenda y sugerencias automáticas\n'), env=env)
            git('push', 'origin', commit+':refs/heads/main')
        else:
            commit = parent
    verify_name = next((name for name in files if name.startswith('reports/') and name.endswith('.html')), files[0])
    # Git may normalize Windows CRLF; compare against the actual committed blob.
    expected = subprocess.run(['git','show',commit+':'+verify_name],cwd=ROOT,
                              capture_output=True,check=True,timeout=30).stdout
    url = 'https://ze-martin.github.io/'+verify_name+'?v='+commit
    for attempt in range(30):
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                if response.status == 200 and response.read() == expected:
                    print('Publicación verificada HTTP 200 y contenido exacto: '+commit)
                    return commit
        except Exception:
            pass
        time.sleep(10)
    raise RuntimeError('Publicación subida pero despliegue público no confirmado')


if __name__ == '__main__':
    try:
        publish()
    except Exception:
        print('Publicación no confirmada; revisar autenticación o despliegue, sin cambios al árbol local')
        raise SystemExit(1)
