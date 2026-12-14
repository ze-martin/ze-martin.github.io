from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from analysis.evaluator import expected_value
from analysis.model import PoissonModel, TeamStats
from analysis.market_extensions import temporal_probabilities
from apis.football_api import FootballAPI
from config import load_environment


LIMA_TZ = ZoneInfo("America/Lima")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate protocol results including probability-only markets.")
    parser.add_argument("--from", dest="from_date", required=True, help="Start date YYYY-MM-DD")
    parser.add_argument("--to", dest="to_date", required=True, help="End date YYYY-MM-DD")
    parser.add_argument("--leagues", required=True, help="Comma-separated API-Football league ids")
    parser.add_argument("--date-lima", dest="date_lima", help="Filter matches by Lima date YYYY-MM-DD after kickoff conversion")
    parser.add_argument("--selected-numbers", help="Comma-separated original selection numbers to keep after sorting/filtering")
    parser.add_argument("--output-dir", default="protocol/runs", help="Directory for JSON/Markdown outputs")
    parser.add_argument("--name", default="protocol_with_probabilities", help="Output filename prefix")
    return parser.parse_args()


def team_stats(team: str, stats: dict) -> TeamStats:
    return TeamStats(
        team=team,
        matches=int(stats["matches"]),
        goals_for=float(stats["goals_for"]),
        goals_against=float(stats["goals_against"]),
    )


def confidence(probability: float) -> str:
    if probability >= 0.7:
        return "Alta"
    if probability >= 0.55:
        return "Media"
    return "Baja"


def market_name(key: str) -> str:
    from analysis.market_extensions import label
    extended=label(key)
    if extended:return extended
    market, selection = key.split(":", 1)
    return f"{market} {selection.replace('_', '.')}"


def source_label(source: str | None) -> str:
    labels = {
        "current_tournament": "torneo actual",
        "recent_all_competitions": "fallback ultimos partidos",
        "premium_current_tournament": "contexto premium torneo actual",
        "premium_recent_all_competitions": "contexto premium fallback reciente",
        "premium_mixed": "contexto premium mixto",
    }
    return labels.get(source or "", source or "modelo")


def market_reason(key: str, source: str | None = None) -> str:
    if source == "recent_all_competitions":
        return "usa Poisson fallback con ultimos partidos multi-competicion"
    if key.startswith(("CORNERS_", "CARDS_", "SHOTS_", "FIRST_HALF_")):
        if source == "premium_recent_all_competitions":
            return "usa promedios recientes multi-competicion/API-Football"
        if source == "premium_mixed":
            return "usa mezcla de promedios del torneo y recientes/API-Football"
        return "usa promedios del contexto premium/API-Football"
    if key.startswith(("TOTALS", "TEAM_TOTAL", "BTTS", "1X2", "DOUBLE_CHANCE", "DRAW_NO_BET")):
        return "usa Poisson base con estadisticas de goles del torneo"
    return "usa probabilidad calculada por el modelo"


def market_risk(key: str) -> str:
    if key.startswith("FIRST_HALF_"):
        return "el primer tiempo puede tener ritmo bajo o rotaciones"
    if key.startswith(("CORNERS_", "SHOTS_")):
        return "el volumen ofensivo puede variar por planteamiento y marcador temprano"
    if key.startswith("CARDS_"):
        return "depende mucho del arbitro y del contexto competitivo"
    if key.startswith(("TOTALS", "BTTS", "TEAM_TOTAL")):
        return "un gol temprano o baja eficacia puede cambiar la lectura del mercado"
    return "riesgo propio del resultado final y variacion del modelo"


def fair_odds(probability: float | None) -> float | None:
    if probability is None or probability <= 0:
        return None
    return 1 / probability


def market_line(key: str) -> float | None:
    match = re_search_line(key)
    if not match:
        return None
    try:
        return float(match.replace("_", "."))
    except ValueError:
        return None


def re_search_line(key: str) -> str | None:
    import re

    match = re.search(r"_(\d+_\d+)$", key)
    return match.group(1) if match else None


def market_priority(key: str) -> int:
    line = market_line(key)
    if key.startswith("TOTALS:OVER_1_5") or key.startswith("TOTALS:UNDER_3_5"):
        return 10
    if key.startswith(("DOUBLE_CHANCE", "DRAW_NO_BET")):
        return 9
    if key.startswith(("TOTALS:OVER_2_5", "TOTALS:UNDER_2_5", "BTTS")):
        return 8
    if key.startswith("1X2"):
        return 7
    if key.startswith("CORNERS_TOTALS"):
        return 6
    if key.startswith("FIRST_HALF_TOTALS") and line in {0.5, 1.5}:
        return 5
    if key.startswith(("TEAM_TOTAL", "CORNERS_HOME", "CORNERS_AWAY")):
        return 4
    if key.startswith("CARDS_TOTALS"):
        return 3
    if key.startswith(("CARDS_HOME", "CARDS_AWAY", "SHOTS_")):
        return 2
    return 1


def source_penalty(source: str | None) -> float:
    if source in {"current_tournament", "premium_current_tournament"}:
        return 0.0
    if source == "premium_mixed":
        return 2.0
    if source in {"recent_all_competitions", "premium_recent_all_competitions"}:
        return 4.0
    return 3.0


def recommendation_score(key: str, probability: float, odds: float | None, ev: float | None, source: str | None) -> float:
    score = probability * 100
    score += market_priority(key) * 5
    if ev is not None:
        score += max(-12, min(ev * 18, 24))
    score -= source_penalty(source)
    fair = fair_odds(probability)
    if odds is not None and fair is not None and odds / fair >= 1.75:
        score -= 8
    if key.startswith(("CARDS_", "SHOTS_")):
        score -= 7
    if key.startswith(("CORNERS_HOME", "CORNERS_AWAY", "TEAM_TOTAL")):
        score -= 4
    return round(score, 3)


def recommendation_tier(key: str, probability: float, odds: float | None, ev: float | None, source: str | None) -> str:
    priority = market_priority(key)
    if odds is None:
        return "Solo modelo"
    if probability >= 0.72 and priority >= 8 and (ev is None or ev >= -0.03):
        return "Probabilidad alta estimada" if ev is not None and ev >= .02 else "Sin valor"
    if ev is not None and ev >= 0.08 and probability >= 0.5:
        return "Valor"
    if key.startswith(("CARDS_", "SHOTS_")) or source in {"recent_all_competitions", "premium_recent_all_competitions"}:
        return "Revisar"
    if ev is not None and ev < -0.05:
        return "Evitar"
    return "Equilibrado"


def value_warning(probability: float, odds: float | None) -> str:
    fair = fair_odds(probability)
    if odds is None or fair is None:
        return ""
    ratio = odds / fair
    if ratio >= 1.75:
        return "Cuota API muy superior a la cuota justa: revisar manualmente antes de apostar"
    if ratio <= 0.85:
        return "Cuota por debajo de la cuota justa: valor limitado"
    return ""


def actionable_market(row: dict) -> bool:
    if row.get("odds") is None or row.get("ev") is None:
        return False
    if row.get("probability", 0) < 0.5:
        return False
    if row.get("recommendation_tier") == "Evitar":
        return False
    return market_priority(row.get("key", "")) >= 3


def to_lima(iso_value: str) -> tuple[str, str, str]:
    kickoff = datetime.fromisoformat(iso_value.replace("Z", "+00:00"))
    if kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)
    lima = kickoff.astimezone(LIMA_TZ)
    return lima.date().isoformat(), lima.strftime("%H:%M"), lima.isoformat()


def build_market_rows(probabilities: dict[str, float], odds: dict, sources: dict[str, str] | None = None) -> list[dict]:
    rows: list[dict] = []
    odds_markets = odds.get("markets", {}) if isinstance(odds, dict) else {}
    bookmaker = odds.get("bookmaker", "Sin cuota") if isinstance(odds, dict) else "Sin cuota"
    sources = sources or {}
    for key, probability in sorted(probabilities.items(), key=lambda item: item[1], reverse=True):
        offered_odds = odds_markets.get(key)
        try:
            offered_odds = float(offered_odds) if offered_odds is not None else None
        except (TypeError, ValueError):
            offered_odds = None
        if offered_odds is not None and (not math.isfinite(offered_odds) or offered_odds <= 1):
            offered_odds = None
        ev = None
        push_probability = probabilities.get('1X2:DRAW', 0.0) if key.startswith('DRAW_NO_BET:') else 0.0
        status = "Sin cuota/EV"
        if offered_odds is not None:
            ev = (1 - push_probability) * expected_value(probability, offered_odds)
            status = "EV positivo" if ev >= 0.02 else "EV negativo"
        source = sources.get(key)
        fair = fair_odds(probability)
        rows.append(
            {
                "key": key,
                "market": market_name(key),
                "probability": round(probability, 4),
                'push_probability': round(push_probability, 6),
                "fair_odds": round(fair, 3) if fair is not None else None,
                "odds": round(offered_odds, 3) if offered_odds is not None else None,
                "ev": round(ev, 4) if ev is not None else None,
                "edge_api": round(offered_odds - fair, 4) if offered_odds is not None and fair is not None else None,
                "value_ratio_api": round(offered_odds / fair, 4) if offered_odds is not None and fair is not None else None,
                "status": status,
                "confidence": confidence(probability),
                "bookmaker": bookmaker,
                "api_provider_updated_at": odds.get('provider_updated_at'),
                "api_queried_at": odds.get('queried_at'),
                "source": source_label(source),
                "source_key": source,
                "reason": market_reason(key, source),
                "risk": market_risk(key),
                "market_priority": market_priority(key),
                "recommendation_score": recommendation_score(key, probability, offered_odds, ev, source),
                "recommendation_tier": recommendation_tier(key, probability, offered_odds, ev, source),
                "value_warning": value_warning(probability, offered_odds),
            }
        )
    return rows


def premium_source(match: dict) -> str:
    data_sources = match.get("raw", {}).get("analysis_context", {}).get("data_sources", {})
    values = {data_sources.get("home_recent"), data_sources.get("away_recent")}
    if values == {"current_tournament"}:
        return "premium_current_tournament"
    if values == {"recent_all_competitions"}:
        return "premium_recent_all_competitions"
    if "recent_all_competitions" in values:
        return "premium_mixed"
    return "premium_current_tournament"


def fixture_audit_row(item: dict[str, Any], team_name: str) -> dict[str, Any]:
    goals = item.get("goals") or {}
    home = item.get("home") or item.get("teams", {}).get("home", {}).get("name") or ""
    away = item.get("away") or item.get("teams", {}).get("away", {}).get("name") or ""
    date_value = item.get("date") or item.get("fixture", {}).get("date") or ""
    date_lima = ""
    time_lima = ""
    kickoff_lima = ""
    if date_value:
        try:
            date_lima, time_lima, kickoff_lima = to_lima(str(date_value))
        except Exception:
            date_lima = str(date_value)[:10]
    home_goals = goals.get("home")
    away_goals = goals.get("away")
    score = ""
    if home_goals is not None and away_goals is not None:
        score = f"{home_goals}-{away_goals}"
    result = item.get("result_for_team") or ""
    if not result and score:
        team_key = team_name.lower()
        is_home = team_key in str(home).lower() or str(home).lower() in team_key
        is_away = team_key in str(away).lower() or str(away).lower() in team_key
        if is_home or is_away:
            own = home_goals if is_home else away_goals
            other = away_goals if is_home else home_goals
            if own > other:
                result = "W"
            elif own < other:
                result = "L"
            else:
                result = "D"
    league_value = item.get("league") or ""
    if isinstance(league_value, dict):
        league_value = league_value.get("name") or ""
    return {
        "fixture_id": item.get("fixture_id") or item.get("fixture", {}).get("id"),
        "date": date_value,
        "date_lima": date_lima,
        "time_lima": time_lima,
        "kickoff_lima": kickoff_lima,
        "league": league_value,
        "home": home,
        "away": away,
        "score": score,
        "result_for_team": result,
    }


def build_model_audit(
    match: dict[str, Any],
    stats: dict[str, dict[str, Any]],
    base_model_source: str | None,
    probability_sources: dict[str, str],
) -> dict[str, Any]:
    raw = match.get("raw", {}) if isinstance(match.get("raw"), dict) else {}
    fallback = raw.get("fallback_stats", {}) if isinstance(raw.get("fallback_stats"), dict) else {}
    context = raw.get("analysis_context", {}) if isinstance(raw.get("analysis_context"), dict) else {}
    recent_used = context.get("recent_fixtures_used", {}) if isinstance(context.get("recent_fixtures_used"), dict) else {}
    data_sources = context.get("data_sources", {}) if isinstance(context.get("data_sources"), dict) else {}

    def side_payload(side: str, team_name: str) -> dict[str, Any]:
        side_stats = stats.get(side, {}) if isinstance(stats.get(side), dict) else {}
        fallback_side = fallback.get(side, {}) if isinstance(fallback.get(side), dict) else {}
        if base_model_source == "recent_all_competitions":
            source = fallback_side.get("source") or "recent_all_competitions"
            source_label_text = source_label("recent_all_competitions")
            sample_fixtures = fallback_side.get("sample_fixtures") or []
            matches_count = fallback_side.get("matches")
            goals_for = fallback_side.get("goals_for")
            goals_against = fallback_side.get("goals_against")
        else:
            source = data_sources.get(f"{side}_recent") or base_model_source or "current_tournament"
            source_label_text = source_label(source)
            sample_fixtures = recent_used.get(side) or []
            matches_count = side_stats.get("matches")
            goals_for = side_stats.get("goals_for")
            goals_against = side_stats.get("goals_against")
        return {
            "team": team_name,
            "side": side,
            "base_source": source,
            "base_source_label": source_label_text,
            "matches": matches_count,
            "goals_for": goals_for,
            "goals_against": goals_against,
            "recent_fixtures": [
                fixture_audit_row(item, team_name)
                for item in sample_fixtures[:10]
                if isinstance(item, dict)
            ],
        }

    advanced_sources = sorted(
        {
            source
            for source in probability_sources.values()
            if source and source.startswith("premium_")
        }
    )
    base_sources = sorted(
        {
            source
            for source in probability_sources.values()
            if source and not source.startswith("premium_")
        }
    )
    return {
        "base_model_source": base_model_source or (base_sources[0] if base_sources else None),
        "statistics_aggregation_version": "metric-samples-v1",
        'temporal_pair_samples':{s:context.get('first_half_goals',{}).get(s,{}).get('paired_samples',0) for s in ('home','away')},
        'temporal_model_status':('Experimental: independencia temporal no validada' if temporal_probabilities(context) else 'No calculada: cobertura insuficiente, dato inválido o tasa por mitad nula'),
        'advanced_sample_min': {
            'TEMPORAL':min(context.get('first_half_goals',{}).get(s,{}).get('paired_samples',0) for s in ('home','away')),
            'FIRST_HALF_TOTALS': min(context.get('first_half_goals', {}).get(s, {}).get('samples', 0) for s in ['home','away']),
            'CORNERS': min(context.get('attacking_quality', {}).get(s, {}).get('metric_samples', {}).get(k, 0) for s in ['home','away'] for k in ['corners_for','corners_against']),
            'SHOTS': min(context.get('attacking_quality', {}).get(s, {}).get('metric_samples', {}).get(k, 0) for s in ['home','away'] for k in ['shots_total_for','shots_total_against','shots_on_goal_for','shots_on_goal_against']),
            'CARDS': min(context.get('defensive_quality', {}).get(s, {}).get('metric_samples', {}).get('yellow_cards', 0) for s in ['home','away']),
        },
        "base_model_source_label": source_label(base_model_source or (base_sources[0] if base_sources else None)),
        "probability_sources": [
            {"key": source, "label": source_label(source)}
            for source in sorted(set(probability_sources.values()))
            if source
        ],
        "advanced_sources": [
            {"key": source, "label": source_label(source)}
            for source in advanced_sources
        ],
        "team_inputs": {
            "home": side_payload("home", str(match.get("home_team") or "")),
            "away": side_payload("away", str(match.get("away_team") or "")),
        },
    }


def apply_advanced_coverage_guard(result: dict) -> dict:
    """New revisions only: missing audited family coverage is not a prediction."""
    from copy import deepcopy
    result = deepcopy(result)
    audit = result.get('model_audit') or {}
    samples = audit.get('advanced_sample_min')
    if not isinstance(samples, dict):
        return result
    omitted = []
    for row in result.get('all_markets', []):
        family = next((f for f in ('CORNERS','SHOTS','CARDS') if row.get('key','').startswith(f)), None)
        if family and family in samples and (samples[family] is None or samples[family] <= 0):
            omitted.append({'key':row['key'],'market':row.get('market'),
                'status':'No calculada','reason':'Cobertura mínima auditada de familia '+family+' nula o no verificable; no convertir ausencia de muestra en certeza'})
    if not omitted:
        return result
    keys = {r['key'] for r in omitted}
    for field in ('all_markets','probability_markets'):
        if isinstance(result.get(field), list):
            result[field] = [r for r in result[field] if r.get('key') not in keys]
    if (result.get('recommended_pick') or {}).get('key') in keys:
        result['recommended_pick'] = None
    result['model_audit']['advanced_coverage_guard'] = {'version':'advanced-coverage-v1','uncalculated_markets':omitted}
    result['note'] = (result.get('note','')+'; '+str(len(omitted))+' mercados avanzados No calculada por cobertura mínima auditada nula; no son probabilidades 0%/100%.').lstrip('; ')
    return result


def generate(from_date: date, to_date: date, leagues: list[str], date_lima_filter: str | None = None, selected_numbers: set[int] | None = None) -> dict:
    api = FootballAPI()
    model = PoissonModel()
    query_from, query_to = from_date, to_date
    if (date_lima_filter and api.fixture_timezone == "America/Lima" and not api.local_file
            and api.source == "api-football"):
        # Fixtures are already queried in Lima time. Do not enrich the following
        # day's fixtures only to discard them after hundreds of API requests.
        query_from = query_to = date.fromisoformat(date_lima_filter)
    raw_matches = sorted(
        api.get_matches(query_from, query_to, leagues),
        key=lambda item: (to_lima(item["kickoff"])[2], item["league"], item["home_team"], item["away_team"]),
    )
    filtered_matches: list[dict] = []
    for match in raw_matches:
        date_lima, _, _ = to_lima(match["kickoff"])
        if date_lima_filter and date_lima != date_lima_filter:
            continue
        filtered_matches.append(match)

    enumerated_matches: list[tuple[int, dict]] = []
    for index, match in enumerate(filtered_matches, start=1):
        if selected_numbers and index not in selected_numbers:
            continue
        enumerated_matches.append((index, match))

    matches = [match for _, match in enumerated_matches]
    odds_by_match = api.get_embedded_odds(matches)

    results = []
    for index, match in enumerated_matches:
        date_lima, time_lima, kickoff_lima = to_lima(match["kickoff"])
        result = {
            "selection_number": index,
            "match_id": match["id"],
            "league": match["league"],
            "match": f"{match['home_team']} vs {match['away_team']}",
            "date_lima": date_lima,
            "time_lima": time_lima,
            "kickoff_lima": kickoff_lima,
            "bookmaker": odds_by_match.get(match["id"], {}).get("bookmaker", "Sin cuota"),
            "recommended_pick": None,
            "all_markets": [],
            "probability_markets": [],
            "note": None,
        }
        fixture_state = (match.get("raw", {}).get("fixture", {}).get("status") or {})
        status_short = fixture_state.get("short") or ""
        result["fixture_status"] = status_short
        result["pre_match_eligible"] = status_short in {"", "NS", "TBD"}
        if not result["pre_match_eligible"]:
            goals = match.get("raw", {}).get("goals") or {}
            result["note"] = (
                f"Estado API-Football al consultar: {status_short}, minuto {fixture_state.get('elapsed')}, "
                f"marcador {goals.get('home')}-{goals.get('away')}. "
                "Sin recomendaciones ni EV prepartido: el encuentro ya no está pendiente de inicio."
            )
            results.append(result)
            continue
        probabilities: dict[str, float] = {}
        probability_sources: dict[str, str] = {}
        note_parts: list[str] = []
        stats = api.get_team_stats(match)
        base_model_source: str | None = None
        try:
            if min(int(stats.get(side,{}).get('matches') or 0) for side in ['home','away']) < 6:
                raise ValueError('Muestra del torneo menor de seis partidos; se intenta historial multi-competición')
            base_probabilities = model.match_probabilities(
                team_stats(match["home_team"], stats.get("home", {})),
                team_stats(match["away_team"], stats.get("away", {})),
            )
            probabilities.update(base_probabilities)
            probability_sources.update({key: "current_tournament" for key in base_probabilities})
            base_model_source = "current_tournament"
        except Exception as exc:
            note_parts.append(f"Poisson torneo actual no disponible: {exc}")
            fallback_stats = api.get_fallback_team_stats(match)
            try:
                fallback_probabilities = model.match_probabilities(
                    team_stats(match["home_team"], fallback_stats.get("home", {})),
                    team_stats(match["away_team"], fallback_stats.get("away", {})),
                )
                probabilities.update(fallback_probabilities)
                probability_sources.update({key: "recent_all_competitions" for key in fallback_probabilities})
                base_model_source = "recent_all_competitions"
                home_matches = int(fallback_stats.get("home", {}).get("matches") or 0)
                away_matches = int(fallback_stats.get("away", {}).get("matches") or 0)
                note_parts.append(
                    f"Poisson fallback aplicado con ultimos partidos: home={home_matches}, away={away_matches}"
                )
            except Exception as fallback_exc:
                note_parts.append(f"Poisson fallback no disponible: {fallback_exc}")

        try:
            advanced_probabilities = model.advanced_market_probabilities(match)
            probabilities.update(advanced_probabilities)
            probability_sources.update({key: premium_source(match) for key in advanced_probabilities})
        except Exception as exc:
            note_parts.append(f"mercados premium no disponibles: {exc}")

        if probabilities:
            result["probability_markets"] = build_market_rows(
                probabilities,
                odds_by_match.get(match["id"], {}),
                probability_sources,
            )
            result["all_markets"] = result["probability_markets"]
            from analysis.market_extensions import attach_payoffs, VERSION
            attach_payoffs(result['all_markets'],getattr(model,'extension_payoffs',{}))
            result['market_extension_version']=VERSION
            positive = [
                row
                for row in result["probability_markets"]
                if row["ev"] is not None and row["ev"] >= 0.02 and actionable_market(row)
            ]
            if positive:
                positive.sort(
                    key=lambda row: (
                        row.get("recommendation_score") or 0,
                        row["probability"],
                        row["ev"],
                    ),
                    reverse=True,
                )
                result["recommended_pick"] = positive[0]
            if note_parts:
                result["note"] = "; ".join(note_parts)
        else:
            result["note"] = "; ".join(note_parts) if note_parts else "No se pudieron calcular probabilidades"
        result["model_audit"] = build_model_audit(match, stats, base_model_source, probability_sources)
        result = apply_advanced_coverage_guard(result)
        results.append(result)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_odds_mapping_version": "exact-market-and-period-v2",
        "model_version": model.version,
        "model_regularization": "Prior provisional 6 partidos a 1.3 goles; no calibrado por liga",
        "cache_dir": str(api.cache_dir.resolve()),
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "leagues": leagues,
        "date_lima_filter": date_lima_filter,
        "selected_numbers": sorted(selected_numbers) if selected_numbers else [],
        "matches": len(results),
        "results": results,
    }


def write_markdown(payload: dict, path: Path) -> None:
    lines = [
        "# Protocolo completo con probabilidades sin EV",
        "",
        f"- Generado: `{payload['generated_at']}`",
        f"- Rango: `{payload['from_date']}` a `{payload['to_date']}` horario Peru",
        f"- Cache: `{payload['cache_dir']}`",
        f"- Fecha Peru filtrada: `{payload['date_lima_filter'] or 'sin filtro'}`",
        f"- Selecciones: `{', '.join(str(item) for item in payload['selected_numbers']) or 'todas'}`",
        "",
        "## Resumen por partido",
        "",
        "| # | Partido | Liga | Fecha | Hora | Pick recomendado | Prob. | Cuota | EV | Estado |",
        "|---:|---|---|---|---|---|---:|---:|---:|---|",
    ]
    for item in payload["results"]:
        pick = item.get("recommended_pick")
        if pick:
            pick_name = pick["market"]
            prob = f"{pick['probability']:.2%}"
            odds = f"{pick['odds']:.2f}" if pick["odds"] is not None else "N/D"
            ev = f"{pick['ev']:.2%}" if pick["ev"] is not None else "N/D"
            status = pick["status"]
        else:
            best = next(iter(item.get("probability_markets", [])), None)
            pick_name = best["market"] if best else "Sin probabilidad calculada"
            prob = f"{best['probability']:.2%}" if best else "N/D"
            odds = "N/D"
            ev = "N/D"
            status = best["status"] if best else "Sin mercado"
        lines.append(
            f"| {item['selection_number']} | {item['match']} | {item['league']} | {item['date_lima']} | {item['time_lima']} | {pick_name} | {prob} | {odds} | {ev} | {status} |"
        )
    lines.append("")
    lines.append("## Detalle completo por partido")
    lines.append("")
    for item in payload["results"]:
        lines.append(f"### {item['selection_number']}. {item['match']}")
        lines.append("")
        lines.append(f"- Liga: `{item['league']}`")
        lines.append(f"- Fecha: `{item['date_lima']}`")
        lines.append(f"- Hora Peru: `{item['time_lima']}`")
        lines.append(f"- Bookmaker: `{item['bookmaker']}`")
        pick = item.get("recommended_pick")
        if pick:
            lines.append(
                f"- Pick principal: `{pick['market']}` | Prob. `{pick['probability']:.2%}` | Cuota `{pick['odds']:.2f}` | EV `{pick['ev']:.2%}`"
            )
            lines.append(f"- Fuente: {pick.get('source', 'modelo')}")
            lines.append(f"- Razon: {pick['reason']}")
            lines.append(f"- Riesgo: {pick['risk']}")
        elif item.get("note"):
            lines.append(f"- Nota: {item['note']}")
        else:
            lines.append("- Pick principal: `Sin pick con EV positivo`")
        lines.append("")
        markets = item.get("probability_markets") or item.get("all_markets") or []
        if markets:
            lines.append("| Mercado | Prob. | Cuota | EV | Estado | Confianza | Fuente | Razon | Riesgo |")
            lines.append("|---|---:|---:|---:|---|---|---|---|---|")
            for market in markets:
                odds = f"{market['odds']:.2f}" if market["odds"] is not None else "N/D"
                ev = f"{market['ev']:.2%}" if market["ev"] is not None else "N/D"
                lines.append(
                    f"| {market['market']} | {market['probability']:.2%} | {odds} | {ev} | {market['status']} | {market['confidence']} | {market.get('source', 'modelo')} | {market['reason']} | {market['risk']} |"
                )
        else:
            lines.append("No se generaron mercados para este partido.")
        lines.append("")
    lines.append("## Nota")
    lines.append("")
    lines.append("Cuando no existe cuota compatible, la probabilidad se conserva y el EV queda como `N/D`.")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    load_environment()
    from_date = date.fromisoformat(args.from_date)
    to_date = date.fromisoformat(args.to_date)
    leagues = [item.strip() for item in args.leagues.split(",") if item.strip()]
    selected_numbers = {int(item.strip()) for item in args.selected_numbers.split(",") if item.strip()} if args.selected_numbers else None
    payload = generate(from_date, to_date, leagues, args.date_lima, selected_numbers)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = output_dir / f"{args.name}_{stamp}.json"
    md_path = output_dir / f"{args.name}_{stamp}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(payload, md_path)
    print(json.dumps({"json": str(json_path), "markdown": str(md_path), "matches": payload["matches"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
