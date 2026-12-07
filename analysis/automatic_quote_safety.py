"""Automatic alerts require both original provider time and query time."""
from datetime import datetime, timezone
import math


def fresh_api_quote(row, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        times = [datetime.fromisoformat(row[key].replace('Z', '+00:00'))
                 for key in ('api_provider_updated_at', 'api_queried_at')]
        if any(t.tzinfo is None or not 0 <= (now-t).total_seconds() <= 600 for t in times):
            return False
        odds = row.get('odds_api', row.get('odds'))
        return isinstance(odds, (int, float)) and math.isfinite(odds) and odds > 1
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def filter_automatic_quotes(data):
    for match in data.get('results', []):
        match['cobertura_betano'] = 'Betano no verificado: acceso restringido en esta WS'
        match['betano_coverage_status'] = match['cobertura_betano']
        for row in match.get('all_markets', []):
            row.setdefault('odds_api', row.get('odds'))
            row.setdefault('ev_api', row.get('ev'))
            row.setdefault('bookmaker_api', row.get('bookmaker') or match.get('bookmaker'))
            # Do not reuse Betano captures from another workstation or old files.
            row['odds_betano'] = row['ev_betano'] = None
            if not fresh_api_quote(row):
                row.setdefault('automatic_quote_audit', {
                    'odds': row.get('odds_api', row.get('odds')),
                    'ev': row.get('ev_api', row.get('ev')),
                    'reason': 'Cuota sin ambos relojes verificables o con antigüedad superior a 10 minutos',
                })
                for key in ('odds', 'ev', 'odds_api', 'ev_api'):
                    row[key] = None
                row['edge_api'] = row['value_ratio_api'] = None
                row['status'] = 'Cuota API descartada por vigencia; solo análisis deportivo'
    return data
