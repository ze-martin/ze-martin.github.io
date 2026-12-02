"""Descriptive match cards. Never selects picks or writes protocol snapshots."""
from datetime import datetime, timedelta
import math

METRICS = {
    'goals_for': 'Goles a favor', 'goals_against': 'Goles en contra',
    'shots_for': 'Remates a favor', 'shots_against': 'Remates recibidos',
    'on_target_for': 'Tiros al arco a favor', 'on_target_against': 'Tiros al arco recibidos',
    'corners_for': 'Córners a favor', 'corners_against': 'Córners en contra',
    'yellow_for': 'Amarillas propias', 'yellow_against': 'Amarillas del rival',
    'red_for': 'Rojas propias', 'fouls_for': 'Faltas cometidas',
    'xg_for': 'xG a favor', 'xg_against': 'xG en contra (xGA)',
}
STAT_FIELDS = {'shots': 'Total Shots', 'on_target': 'Shots on Goal', 'corners': 'Corner Kicks',
               'yellow': 'Yellow Cards', 'red': 'Red Cards', 'fouls': 'Fouls', 'xg': 'expected_goals'}


def instant(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError):
        return None


def history_before(fixtures, cutoff, team_id=None, venue=None):
    """Strict temporal boundary, terminal games, deduplication and exact team ID."""
    cut = instant(cutoff)
    if cut is None:
        return []
    found = {}
    for row in fixtures:
        info = row.get('fixture', {})
        at = instant(info.get('date'))
        # A terminal status queried today does not prove the game was finished at
        # an earlier analysis cut. Use a conservative 3h completion margin.
        if not at or at + timedelta(hours=3) > cut or info.get('status', {}).get('short') not in {'FT', 'AET', 'PEN'}:
            continue
        sides = row.get('teams', {})
        if team_id is not None and str(team_id) not in {str(sides.get(s, {}).get('id')) for s in ('home', 'away')}:
            continue
        if venue and str(sides.get(venue, {}).get('id')) != str(team_id):
            continue
        found[str(info['id'])] = row
    return sorted(found.values(), key=lambda r: r['fixture']['date'], reverse=True)


def stat_map(rows, team_id):
    row = next((r for r in rows if str(r.get('team', {}).get('id')) == str(team_id)), {})
    return {str(s.get('type', '')).casefold(): number(s.get('value')) for s in row.get('statistics', [])}


def game_values(game, statistics, team_id):
    home = str(game.get('teams', {}).get('home', {}).get('id')) == str(team_id)
    side, other = ('home', 'away') if home else ('away', 'home')
    own = stat_map(statistics, team_id)
    rival = stat_map(statistics, game.get('teams', {}).get(other, {}).get('id'))
    # Fulltime is regulation time; never mix penalty shootout/extra-time goals into goals averages.
    score = game.get('score', {}).get('fulltime', {})
    if not score and game.get('fixture', {}).get('status', {}).get('short') == 'FT':
        score = game.get('goals', {})
    values = {'goals_for': number(score.get(side)), 'goals_against': number(score.get(other))}
    for name, key in STAT_FIELDS.items():
        # Statistics for AET/PEN may include extra time. Do not call those 90-minute metrics.
        eligible = game.get('fixture', {}).get('status', {}).get('short') == 'FT'
        values[name + '_for'] = own.get(key.casefold()) if eligible else None
        values[name + '_against'] = rival.get(key.casefold()) if eligible else None
    return values


def profile(fixtures, stats, team_id):
    values = {key: [] for key in METRICS}
    games = []
    outcomes = []
    for game in fixtures:
        fid = str(game['fixture']['id'])
        v = game_values(game, stats.get(fid, []), team_id)
        for key in values:
            if v.get(key) is not None:
                values[key].append(v[key])
        gf, ga = v['goals_for'], v['goals_against']
        result = None if gf is None or ga is None else ('G' if gf > ga else 'E' if gf == ga else 'P')
        if result:
            outcomes.append(result)
        games.append({'id': fid, 'at': game['fixture']['date'], 'home': game['teams']['home']['name'],
                      'away': game['teams']['away']['name'], 'competition': game.get('league', {}).get('name'),
                      'goals_for': gf, 'goals_against': ga, 'result': result,
                      'metrics': {k: v.get(k) for k in METRICS}})
    metrics = {key: {'mean': round(sum(v) / len(v), 3) if v else None, 'n': len(v)} for key, v in values.items()}
    pairs = [(g['goals_for'], g['goals_against']) for g in games if g['goals_for'] is not None and g['goals_against'] is not None]
    rates = {}
    for label, test in [('Más de 1,5 goles', lambda a,b: a+b>1.5), ('Más de 2,5 goles', lambda a,b: a+b>2.5),
                        ('Ambos anotan', lambda a,b: a>0 and b>0), ('Portería a cero', lambda a,b: b==0)]:
        rates[label] = {'rate': sum(test(a,b) for a,b in pairs)/len(pairs) if pairs else None, 'n':len(pairs)}
    return {'games': games, 'metrics': metrics, 'form': outcomes, 'rates': rates,
            'played': len(games), 'wins': outcomes.count('G'), 'draws': outcomes.count('E'), 'losses': outcomes.count('P')}


def referee_profile(name, games, stats, cutoff, country):
    if not name:
        return {'name': None, 'games': [], 'metrics': {}, 'note': 'Árbitro no informado por API-Football.'}
    # Exact full string + competition country; no surname guesses across countries.
    selected = [g for g in history_before(games, cutoff)
                if str(g['fixture'].get('referee', '')).strip().casefold() == name.strip().casefold()
                and g.get('league', {}).get('country') == country][:10]
    totals = {k: [] for k in ('yellow', 'red', 'fouls')}
    for game in selected:
        if game['fixture']['status']['short'] != 'FT':
            continue
        rows = stats.get(str(game['fixture']['id']), [])
        sides = [stat_map(rows, game['teams'][s]['id']) for s in ('home','away')]
        for key in totals:
            vals = [s.get(STAT_FIELDS[key].casefold()) for s in sides]
            if all(v is not None for v in vals):
                totals[key].append(sum(vals))
    return {'name': name, 'games': [{'id':g['fixture']['id'], 'at':g['fixture']['date'],
                'match':g['teams']['home']['name']+' — '+g['teams']['away']['name']} for g in selected],
            'metrics': {k:{'mean':sum(v)/len(v) if v else None,'n':len(v)} for k,v in totals.items()},
            'note': 'Últimos hasta 10 de esta competición/temporada, identidad textual exacta y mismo país; perfil descriptivo, no ajuste predictivo.'}
