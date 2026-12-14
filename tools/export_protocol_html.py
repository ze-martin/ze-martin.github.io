from __future__ import annotations

import argparse
import csv
import html
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from analysis.policy import apply_policy, compatible_keys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPLACEMENTS = [
    ('WIN_BTTS HOME.YES','Gana local y ambos anotan'),
    ('WIN_BTTS HOME.NO','Gana local y no anotan ambos'),
    ('WIN_BTTS AWAY.YES','Gana visita y ambos anotan'),
    ('WIN_BTTS AWAY.NO','Gana visita y no anotan ambos'),
    ('CLEAN_SHEET HOME.YES','Local mantiene portería a cero'),
    ('CLEAN_SHEET HOME.NO','Local recibe gol'),
    ('CLEAN_SHEET AWAY.YES','Visita mantiene portería a cero'),
    ('CLEAN_SHEET AWAY.NO','Visita recibe gol'),
    ('TOTAL_RANGE 1.3','Entre 1 y 3 goles'),
    ('TOTAL_RANGE 2.3','Entre 2 y 3 goles'),
    ('TOTAL_RANGE 2.4','Entre 2 y 4 goles'),
    ("CARDS_TOTALS OVER.", "Tarjetas total +"),
    ("CARDS_TOTALS UNDER.", "Tarjetas total -"),
    ("CARDS_HOME OVER.", "Local tarjetas +"),
    ("CARDS_HOME UNDER.", "Local tarjetas -"),
    ("CARDS_AWAY OVER.", "Visita tarjetas +"),
    ("CARDS_AWAY UNDER.", "Visita tarjetas -"),
    ("FIRST_HALF_TOTALS OVER.", "1T +"),
    ("FIRST_HALF_TOTALS UNDER.", "1T -"),
    ("CORNERS_TOTALS OVER.", "Corners total +"),
    ("CORNERS_TOTALS UNDER.", "Corners total -"),
    ("CORNERS_HOME OVER.", "Local corners +"),
    ("CORNERS_HOME UNDER.", "Local corners -"),
    ("CORNERS_AWAY OVER.", "Visita corners +"),
    ("CORNERS_AWAY UNDER.", "Visita corners -"),
    ("TOTALS OVER.", "Goles +"),
    ("TOTALS UNDER.", "Goles -"),
    ("TEAM_TOTAL_HOME OVER.", "Local goles +"),
    ("TEAM_TOTAL_HOME UNDER.", "Local goles -"),
    ("TEAM_TOTAL_AWAY OVER.", "Visita goles +"),
    ("TEAM_TOTAL_AWAY UNDER.", "Visita goles -"),
    ("DRAW_NO_BET HOME", "DNB local"),
    ("DRAW_NO_BET AWAY", "DNB visita"),
    ("1X2 HOME", "Gana local"),
    ("1X2 DRAW", "Empate"),
    ("1X2 AWAY", "Gana visita"),
    ("BTTS YES", "BTTS sí"),
    ("BTTS NO", "BTTS no"),
    ("DOUBLE_CHANCE 1X", "Local o empate"),
    ("DOUBLE_CHANCE X2", "Visita o empate"),
    ("DOUBLE_CHANCE 12", "Sin empate (1 o 2)"),
]


def clean(value: str | None) -> str:
    text = value or ""
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    return text


def pct(value: Any) -> str:
    if value is None:
        return ""
    number=float(value)
    if number>=.99995:
        return '>99.99% (modelo, no certeza)'
    return f"{number * 100:.2f}%" if number>=.9995 else f"{number * 100:.1f}%"


def dec(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def money(value: Any) -> str:
    if value is None:
        return ""
    return f"{float(value):.2f}" if isinstance(value, (float, int)) else str(value)


def numeric(row: dict, primary: str, fallback: str | None = None) -> Any:
    value = row.get(primary)
    if value is None and fallback:
        value = row.get(fallback)
    return value


def result_label(value: str | None) -> str:
    return {"W": "G", "D": "E", "L": "P"}.get(value or "", value or "")


def fixture_label(item: dict) -> str:
    date_value = item.get("date_lima") or str(item.get("date") or "")[:10]
    league = item.get("league") or ""
    home = item.get("home") or ""
    away = item.get("away") or ""
    score = item.get("score") or ""
    result = result_label(item.get("result_for_team"))
    match_text = f"{home} {score} {away}".strip() if score else f"{home} vs {away}".strip()
    if result:
        match_text = f"{match_text} ({result})"
    return " · ".join(str(part) for part in [date_value, league, match_text] if part)


def audit_fixture_text(team_payload: dict, *, limit: int = 10) -> str:
    fixtures = team_payload.get("recent_fixtures") or []
    return "; ".join(fixture_label(item) for item in fixtures[:limit] if isinstance(item, dict))


def result_audit(result: dict) -> dict:
    audit = result.get("model_audit") or {}
    team_inputs = audit.get("team_inputs") or {}
    home = team_inputs.get("home") or {}
    away = team_inputs.get("away") or {}
    return {
        "modelo_base": audit.get("base_model_source_label") or "",
        "fuente_local": home.get("base_source_label") or "",
        "partidos_local": home.get("matches") if home.get("matches") is not None else "",
        "goles_favor_local": home.get("goals_for") if home.get("goals_for") is not None else "",
        "goles_contra_local": home.get("goals_against") if home.get("goals_against") is not None else "",
        "ultimos_local": audit_fixture_text(home),
        "fuente_visita": away.get("base_source_label") or "",
        "partidos_visita": away.get("matches") if away.get("matches") is not None else "",
        "goles_favor_visita": away.get("goals_for") if away.get("goals_for") is not None else "",
        "goles_contra_visita": away.get("goals_against") if away.get("goals_against") is not None else "",
        "ultimos_visita": audit_fixture_text(away),
    }


def build_audit_rows(data: dict) -> list[dict]:
    audit_rows: list[dict] = []
    for result in data.get("results", []):
        audit = result.get("model_audit") or {}
        team_inputs = audit.get("team_inputs") or {}
        if not team_inputs:
            audit_rows.append(
                {
                    "hora": result.get("time_lima", ""),
                    "partido": result.get("match", ""),
                    "equipo": "No disponible",
                    "rol": "",
                    "fuente": "Regenerar protocolo para auditar inputs",
                    "partidos": "",
                    "goles_favor": "",
                    "goles_contra": "",
                    "fixtures": [],
                }
            )
            continue
        for side, role in [("home", "Local"), ("away", "Visita")]:
            team_payload = team_inputs.get(side) or {}
            audit_rows.append(
                {
                    "hora": result.get("time_lima", ""),
                    "partido": result.get("match", ""),
                    "equipo": team_payload.get("team") or "",
                    "rol": role,
                    "fuente": team_payload.get("base_source_label") or audit.get("base_model_source_label") or "",
                    "partidos": team_payload.get("matches") if team_payload.get("matches") is not None else "",
                    "goles_favor": team_payload.get("goals_for") if team_payload.get("goals_for") is not None else "",
                    "goles_contra": team_payload.get("goals_against") if team_payload.get("goals_against") is not None else "",
                    "fixtures": [
                        fixture_label(item)
                        for item in (team_payload.get("recent_fixtures") or [])[:10]
                        if isinstance(item, dict)
                    ],
                }
            )
    return audit_rows


def build_rows(data: dict) -> tuple[list[dict], list[dict], dict[str, list[dict]]]:
    rows: list[dict] = []
    summary: list[dict] = []
    top_ev: dict[str, list[dict]] = {}

    for result in data["results"]:
        audit_fields = result_audit(result)
        from analysis.units import display_units
        unit_plan=result.get('unit_recommendation') or {}
        from tools.lineup_scenario_view import scenario_html,scenario_csv,comparison_label
        from tools.xi_view import label as xi_label,details as xi_details
        xi=result.get('xi_prediction') or {}
        rec = result.get("recommended_pick") or {}
        preliminary = not rec and bool(result.get('model_preview_pick'))
        if preliminary: rec=result['model_preview_pick']
        reference = result.get('published_pick_reference') or {}
        historical = not rec and bool(reference.get('pick'))
        if historical:
            rec = dict(reference['pick'])
            # A published reference is never a current offer or actionable EV.
            for key in ('odds','odds_api','ev','ev_api','odds_betano','ev_betano'):
                rec[key] = None
        markets = result.get("all_markets", [])
        if not rec and not data.get('selection_policy') and not result.get('context_assessment'):
            betano_candidates = [
                market
                for market in markets
                if market.get("odds_betano") is not None and market.get("ev_betano") is not None
            ]
            positive_betano = [market for market in betano_candidates if market.get("ev_betano", 0) > 0]
            pool = positive_betano or betano_candidates
            if pool:
                rec = sorted(
                    pool,
                    key=lambda market: (
                        market.get("ev_betano") or -999,
                        market.get("probability") or 0,
                    ),
                    reverse=True,
                )[0]
        with_api_odds = [m for m in markets if numeric(m, "odds_api", "odds") is not None]
        with_betano_odds = [m for m in markets if m.get("odds_betano") is not None]
        ev_api_pos = [m for m in markets if numeric(m, "ev_api", "ev") is not None and numeric(m, "ev_api", "ev") > 0]
        ev_betano_pos = [m for m in markets if m.get("ev_betano") is not None and m["ev_betano"] > 0]

        summary.append(
            {
                "hora": result.get("time_lima", ""),
                "partido": result.get("match", ""),
                "unidades": display_units(result),
                "formaciones":scenario_html(result),
                "pick": ('Publicado anteriormente · ' if historical else 'Modelo preliminar · ' if preliminary else '')+clean(rec.get("market")) if rec else result.get('selection_status') or 'Sin apuesta',
                "contexto": '; '.join((result.get('context_assessment') or {}).get('reasons',[])+(result.get('context_assessment') or {}).get('warnings',[])+(result.get('context_assessment') or {}).get('news_findings',[])+([reference.get('notice','Referencia histórica, no recomendación nueva')] if historical else [])) or (result.get('context_assessment') or {}).get('state','No verificado'),
                "prob": pct(rec.get("probability")),
                "prob_xi":xi_label(result),
                "xi_details":xi_details(result),
                "xi_comparacion":comparison_label(result),
                "cuota_justa": money(rec.get("fair_odds")),
                "cuota_api": money(numeric(rec, "odds_api", "odds")),
                "ev_api": money(numeric(rec, "ev_api", "ev")),
                "cuota_betano": money(rec.get("odds_betano")),
                "ev_betano": money(rec.get("ev_betano")),
                "score": money(rec.get("combined_recommendation_score") or rec.get("recommendation_score")),
                "perfil": 'Histórico · pick original' if historical else 'Preliminar · no validado por contexto' if preliminary else rec.get("recommendation_tier") or 'Sin apuesta',
                "cobertura_betano": result.get("betano_coverage_status") or "",
                "mercados": len(markets),
                "con_api": len(with_api_odds),
                "con_betano": len(with_betano_odds),
                "ev_api_pos": len(ev_api_pos),
                "ev_betano_pos": len(ev_betano_pos),
            }
        )

        top = [m for m in markets if numeric(m, "ev_api", "ev") is not None and numeric(m, "ev_api", "ev") > 0]
        top_ev[result.get("match", "")] = sorted(
            top,
            key=lambda m: (
                (m.get("combined_recommendation_score") or m.get("recommendation_score") or 0),
                (m.get("probability") or 0),
                (numeric(m, "ev_api", "ev") or 0),
            ),
            reverse=True,
        )

        for market in markets:
            from analysis.market_extensions import label as extension_label
            api_odds = numeric(market, "odds_api", "odds")
            api_ev = numeric(market, "ev_api", "ev")
            rows.append(
                {
                    "fecha": result.get("date_lima", ""),
                    **scenario_csv(result),
                    "hora": result.get("time_lima", ""),
                    "partido": result.get("match", ""),
                    "bookmaker_api": (market.get("bookmaker_api") or market.get("bookmaker") or result.get("bookmaker") or "") if api_odds is not None else "",
                    "competicion": result.get('league_api_name') or result.get('league') or '',
                    "pais": result.get('league_country') or '',
                    "bookmaker_betano": market.get("bookmaker_betano") or ("Betano" if market.get("odds_betano") is not None else ""),
                    "pick": extension_label(market['key']) or clean(market.get("market")),
                    "market_original": market.get("market") or "",
                    "key": market.get("key") or "",
                    "mercado_extension_version":market.get('market_extension_version',''),
                    "liquidacion_probabilidades":json.dumps(market.get('outcome_probabilities'),ensure_ascii=False) if market.get('outcome_probabilities') else '',
                    "equivalente_a":market.get('equivalent_market') or '',
                    "definicion_probabilidad":market.get('probability_definition') or '',
                    "validacion_mercado":market.get('market_validation') or '',
                    "rol_seleccion": market.get('selection_role') or 'Solo análisis',
                    "rol_modelo_preliminar": market.get('model_preview_role') or '',
                    "xi_prob_num":xi.get('probability','') if xi.get('market_key')==market.get('key') else '',
                    "xi_estado":xi.get('status','') if xi.get('market_key')==market.get('key') else '',
                    "xi_motivo":xi.get('reason','') if xi.get('market_key')==market.get('key') else '',
                    "xi_modelo":xi.get('version','') if xi.get('market_key')==market.get('key') else '',
                    "xi_corte_entrenamiento":xi.get('cutoff_training','') if xi.get('market_key')==market.get('key') else '',
                    "u_recomendadas": unit_plan.get('units','') if unit_plan.get('market_key')==market.get('key') else '',
                    "u_activas": unit_plan.get('active_units','') if unit_plan.get('market_key')==market.get('key') else '',
                    "u_estado": unit_plan.get('status','') if unit_plan.get('market_key')==market.get('key') else '',
                    "u_politica": unit_plan.get('policy_version','') if unit_plan.get('market_key')==market.get('key') else '',
                    "u_registradas_utc": unit_plan.get('recorded_at','') if unit_plan.get('market_key')==market.get('key') else '',
                    "motivo_seleccion": '; '.join(market.get('selection_reasons') or []),
                    "calibracion": market.get('calibration_status') or 'No validada',
                    "contexto_plantilla": (result.get('context_assessment') or {}).get('state','No verificado'),
                    "revision_plantilla_utc": (result.get('squad_context') or {}).get('queried_at',''),
                    "motivos_contexto": '; '.join((result.get('context_assessment') or {}).get('reasons',[])),
                    "noticias_plantilla": '; '.join((result.get('context_assessment') or {}).get('news_findings',[])),
                    "fuentes_noticias_plantilla": '; '.join((result.get('context_assessment') or {}).get('news_sources',[])),
                    'casa_sugerida': market.get('selection_bookmaker') or '',
                    'cuota_sugerida': market.get('selection_odds') or '',
                    "probabilidad": pct(market.get("probability")),
                    "prob_num": dec(market.get("probability")),
                    "cuota_justa": money(market.get("fair_odds")),
                    "cuota_api": money(api_odds),
                    "ev_api": money(api_ev),
                    "ev_api_num": dec(api_ev),
                    "dif_api_vs_justa": money(market.get("edge_api")),
                    "ratio_api_vs_justa": money(market.get("value_ratio_api")),
                    "cuota_betano": money(market.get("odds_betano")),
                    "ev_betano": money(market.get("ev_betano")),
                    "ev_betano_num": dec(market.get("ev_betano")),
                    "dif_betano_vs_justa": money(market.get("edge_betano")),
                    "ratio_betano_vs_justa": money(market.get("value_ratio_betano")),
                    "estado_api": market.get("status") or "",
                    "estado_betano": market.get("status_betano") or "",
                    "perfil_pick": market.get("recommendation_tier") or "",
                    "prioridad_mercado": market.get("market_priority") or "",
                    "score": money(market.get("combined_recommendation_score") or market.get("recommendation_score")),
                    "score_num": dec(market.get("combined_recommendation_score") or market.get("recommendation_score")),
                    "alerta_valor": market.get("value_warning") or "",
                    "cobertura_betano": result.get("betano_coverage_status") or "",
                    "confianza": market.get("confidence") or "",
                    "fuente": market.get("source") or "",
                    "razon": market.get("reason") or "",
                    "riesgo": market.get("risk") or "",
                    "betano_url": market.get("betano_source_url") or result.get("betano_source_url") or "",
                    **audit_fields,
                }
            )
    return rows, summary, top_ev


def build_title(data: dict, report_date: str) -> str:
    leagues = []
    seen = set()
    for result in data.get("results", []):
        league = (result.get("league") or "").strip()
        if league and league not in seen:
            seen.add(league)
            leagues.append(league)
    scope = " + ".join(leagues) if leagues else "Protocolo apuestas"
    return f"Protocolo completo - {scope} - {report_date}"


def write_csv(rows: list[dict], path: Path) -> None:
    fields = [
        "fecha",
        "hora",
        "partido",
        "competicion",
        "pais",
        "bookmaker_api",
        "bookmaker_betano",
        "pick",
        "market_original",
        "key",
        "mercado_extension_version","liquidacion_probabilidades","equivalente_a","definicion_probabilidad","validacion_mercado",
        "rol_seleccion",
        "rol_modelo_preliminar",
        "xi_prob_num","xi_estado","xi_motivo","xi_modelo","xi_corte_entrenamiento",
        "u_recomendadas", "u_activas", "u_estado", "u_politica", "u_registradas_utc",
        "escenarios_version","escenarios_consulta_utc","esquema_observado_local","once_probable_local","bajas_local","dudas_local",
        "esquema_observado_visita","once_probable_visita","bajas_visita","dudas_visita",
        "xi_coincidencias_local","xi_cambios_local","xi_completo_local",
        "xi_coincidencias_visita","xi_cambios_visita","xi_completo_visita",
        "motivo_seleccion",
        "calibracion",
        "contexto_plantilla",
        "revision_plantilla_utc",
        "motivos_contexto",
        "noticias_plantilla",
        "fuentes_noticias_plantilla",
        'casa_sugerida',
        'cuota_sugerida',
        "probabilidad",
        "prob_num",
        "cuota_justa",
        "cuota_api",
        "ev_api",
        "ev_api_num",
        "dif_api_vs_justa",
        "ratio_api_vs_justa",
        "cuota_betano",
        "ev_betano",
        "ev_betano_num",
        "dif_betano_vs_justa",
        "ratio_betano_vs_justa",
        "estado_api",
        "estado_betano",
        "perfil_pick",
        "prioridad_mercado",
        "score",
        "score_num",
        "alerta_valor",
        "cobertura_betano",
        "confianza",
        "fuente",
        "razon",
        "riesgo",
        "betano_url",
        "modelo_base",
        "fuente_local",
        "partidos_local",
        "goles_favor_local",
        "goles_contra_local",
        "ultimos_local",
        "fuente_visita",
        "partidos_visita",
        "goles_favor_visita",
        "goles_contra_visita",
        "ultimos_visita",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_player_csv(data, path):
    fields=['fecha','partido','jugador','mercado','apariciones','minutos','ultimas_3_apariciones','por_90',
            'p_si_juega_60','p_si_juega_90','bookmaker_api','cuota_api','cuota_betano','titular_confirmado','muestra_suficiente','estado','experimento_jugador']
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for match in data.get('results',[]):
            for p in (match.get('player_analysis') or {}).get('options',[]):
                for quote in p.get('api_quotes') or [{}]:
                    writer.writerow(dict(zip(fields,[match.get('date_lima'),match['match'],p['player'],p['market'],
                        p['appearances'],p['minutes'],p['last3'],p['per90'],p['p_if_60_minutes'],p['p_if_90_minutes'],
                        quote.get('bookmaker'),quote.get('odds'),None,p['starter_confirmed'],p['sample_sufficient'],p['status'],json.dumps(p.get('player_forecast'),ensure_ascii=False) if p.get('player_forecast') else ''])))


def ev_class(row: dict) -> str:
    values = []
    for key in ("ev_api_num", "ev_betano_num"):
        if row.get(key):
            values.append(float(row[key]))
    if any(value > 0 for value in values):
        return "evpos"
    if any(value < 0 for value in values):
        return "evneg"
    return "noev"


def as_number(value: Any, default: float = -999.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def build_combo_rows(rows: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        if row.get('rol_seleccion') != 'Alternativa' and row.get('rol_modelo_preliminar') != 'Alternativa preliminar':
            continue
        if not row.get("cuota_api") and not row.get("cuota_betano"):
            continue
        if row.get("perfil_pick") == "Evitar":
            continue
        if as_number(row.get("prob_num"), 0) < 0.55:
            continue
        grouped.setdefault(row["partido"], []).append(row)

    combo: list[dict] = []
    for match, items in grouped.items():
        ranked = sorted(
            items,
            key=lambda row: (
                as_number(row.get("score_num")),
                as_number(row.get("prob_num")),
                as_number(row.get("ev_betano_num")),
                as_number(row.get("ev_api_num")),
            ),
            reverse=True,
        )
        selected = []
        for row in ranked:
            if compatible_keys([r['key'] for r in selected]+[row['key']]):
                selected.append(row)
            if len(selected) == 2:
                break
        for idx, row in enumerate(selected, 1):
            combo.append(
                {
                    "partido": match,
                    "n": idx,
                    "pick": ('Preliminar · ' if row.get('rol_modelo_preliminar')=='Alternativa preliminar' and row.get('rol_seleccion')!='Alternativa' else '')+row.get("pick", ""),
                    "perfil": row.get("perfil_pick", ""),
                    "probabilidad": row.get("probabilidad", ""),
                    "cuota_justa": row.get("cuota_justa", ""),
                    "bookmaker_api": row.get("bookmaker_api", ""),
                    "cuota_api": row.get("cuota_api", ""),
                    "ev_api": row.get("ev_api", ""),
                    "cuota_betano": row.get("cuota_betano", ""),
                    "ev_betano": row.get("ev_betano", ""),
                    "score": row.get("score", ""),
                    "alerta_valor": row.get("alerta_valor", ""),
                }
            )
    return combo


def context_disclosure(value, match=''):
    notes=[s.strip() for s in str(value or '').split(';') if s.strip()]
    if not notes: return '<span class="small">Sin notas</span>'
    label=html.escape('Ver contexto de '+str(match),quote=True)
    return '<details class="context-details"><summary aria-label="'+label+'">Ver contexto ('+str(len(notes))+')</summary><ul>'+''.join('<li>'+html.escape(s)+'</li>' for s in notes)+'</ul></details>'


def write_html(rows: list[dict], summary: list[dict], data: dict, src: Path, title: str, path: Path) -> None:
    player_rows = []
    for match in data.get('results', []):
        for player in (match.get('player_analysis') or {}).get('options', []):
            from analysis.player_experiment import describe
            quotes = '; '.join(f"{q['bookmaker']}: {q['odds']:.2f}" for q in player.get('api_quotes', [])) or 'Sin cuota equivalente'
            values = [match['match'],player['player'],player['market'],player['appearances'],player['minutes'],
                      player['last3'],player['per90'],f"60 min: {pct(player['p_if_60_minutes'])} / 90 min: {pct(player['p_if_90_minutes'])}",
                      quotes,'Sí' if player['starter_confirmed'] is True else 'No' if player['starter_confirmed'] is False else 'No confirmada',
                      'Suficiente para observar' if player['sample_sufficient'] else 'Muestra pequeña',player['status']+' '+describe(player.get('player_forecast'))]
            player_rows.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>')
    players_html = ''.join(player_rows) or '<tr><td colspan="12">Sin datos individuales en este informe. No se inventan estadísticas ni cuotas.</td></tr>'
    excluded_notes = "".join(
        f"<li><b>{html.escape(str(item.get('match', '')))}</b>: "
        f"{html.escape(str(item.get('note') or 'Sin análisis prepartido.'))}</li>"
        for item in data.get("results", [])
        if item.get("pre_match_eligible") is False
    )
    fixture_notes = (
        '<section class="card"><h2>Partidos fuera del análisis prepartido</h2>'
        f"<ul>{excluded_notes}</ul></section>"
        if excluded_notes else ""
    )
    summary_keys = [
        "hora",
        "partido",
        "pick",
        "contexto",
        "unidades",
        "prob",
        "prob_xi",
        "xi_comparacion",
        "cuota_justa",
        "cuota_api",
        "ev_api",
        "cuota_betano",
        "ev_betano",
        "score",
        "perfil",
        "cobertura_betano",
        "mercados",
        "con_api",
        "con_betano",
        "ev_api_pos",
        "ev_betano_pos",
    ]
    summary_rows = "\n".join(
        "<tr>" + "".join('<td class="context-cell">'+context_disclosure(item[key],item['partido'])+item['formaciones']+'</td>' if key=='contexto' else
            '<td>'+html.escape(item[key])+item['xi_details']+'</td>' if key=='prob_xi' else
            '<td title="'+html.escape(str(item[key]),quote=True)+'">Preliminar</td>' if key=='perfil' and str(item[key]).startswith('Preliminar') else
            f"<td>{html.escape(str(item[key]))}</td>" for key in summary_keys) + "</tr>"
        for item in summary
    )
    context_rows=[]
    for match in data.get('results',[]):
        assessment=match.get('context_assessment') or {}
        context=match.get('squad_context') or {}
        details=[]
        for side in ['home','away']:
            team=(context.get('sides') or {}).get(side) or {}
            details.append(('Local' if side=='home' else 'Visitante')+': '+('once confirmado' if team.get('confirmed') else 'sin once confirmado')+'; cambios frente a habituales: '+str(team.get('changes','No disponible')))
        news=context.get('news') or {}
        reasons='; '.join(assessment.get('reasons',[])+assessment.get('warnings',[])+[s.get('finding','')+' Fuente: '+s.get('url','') for s in news.get('sources',[])])
        values=[match.get('match',''),assessment.get('state','No verificado'),context.get('queried_at','No consultado'),*details,reasons,context.get('model_note','Sin ajuste de plantilla validado')]
        context_rows.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>')
    context_html='<section class="card panel" data-view="auditoria" hidden><h2>Alineaciones, bajas y rotaciones</h2><p>Sin once confirmado o con rotación importante no se elige principal ni alternativas. Cuatro cambios es una guarda provisional, no una reducción porcentual calibrada. Noticias no verificadas no significa que no existan novedades.</p><div class="tablewrap"><table><thead><tr><th>Partido</th><th>Contexto</th><th>Consulta UTC original</th><th>Local</th><th>Visitante</th><th>Motivos y avisos</th><th>Modelo</th></tr></thead><tbody>'+''.join(context_rows)+'</tbody></table></div></section>'
    from tools.xi_view import audit_html
    context_html+=audit_html(data)
    from analysis.market_extensions import report_audit_html
    if any(m.get('market_extension_version') for m in data.get('results',[])):context_html+=report_audit_html(data)
    coverage_rows=[]
    for match in data.get('results',[]):
        omitted=(match.get('model_audit') or {}).get('advanced_coverage_guard',{}).get('uncalculated_markets',[])
        for item in omitted:
            coverage_rows.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in
                (match.get('match',''),item.get('key',''),'No calculada',item.get('reason','')) )+'</tr>')
    if coverage_rows:
        context_html+='<section class="card panel" data-view="auditoria" hidden><h2>Mercados no calculados · cobertura deportiva</h2><p>Ausencia de cobertura auditada no es un dato cero ni una probabilidad cierta. Se conserva el motivo, sin EV ni selección; el snapshot original permanece intacto.</p><div class="tablewrap"><table id="uncalculated"><thead><tr><th>Partido</th><th>Mercado</th><th>Estado</th><th>Motivo</th></tr></thead><tbody>'+''.join(coverage_rows)+'</tbody></table></div></section>'
    combo = build_combo_rows(rows)
    combo_rows = "\n".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(item[key]))}</td>"
            for key in [
                "partido",
                "n",
                "pick",
                "perfil",
                "probabilidad",
                "cuota_justa",
                "bookmaker_api",
                "cuota_api",
                "ev_api",
                "cuota_betano",
                "ev_betano",
                "score",
                "alerta_valor",
            ]
        )
        + "</tr>"
        for item in combo
    )
    options = "\n".join(
        f'<option value="{html.escape(item["partido"])}">{html.escape(item["partido"])}</option>'
        for item in summary
    )
    audit_rows = []
    for item in build_audit_rows(data):
        fixtures = item.get("fixtures") or []
        fixture_html = (
            "<ol>" + "".join(f"<li>{html.escape(str(fixture))}</li>" for fixture in fixtures) + "</ol>"
            if fixtures
            else '<span class="small">Sin lista detallada disponible</span>'
        )
        audit_rows.append(
            "<tr>"
            + "".join(
                f"<td>{html.escape(str(item[key]))}</td>"
                for key in [
                    "hora",
                    "partido",
                    "equipo",
                    "rol",
                    "fuente",
                    "partidos",
                    "goles_favor",
                    "goles_contra",
                ]
            )
            + f'<td class="audit-fixtures">{fixture_html}</td>'
            + "</tr>"
        )

    body_rows = []
    for idx, row in enumerate(rows, 1):
        cells = [
            idx,
            row["hora"],
            row["partido"],
            row.get('rol_seleccion', 'Solo análisis'),
            row["pick"],
            row["probabilidad"],
            row["cuota_justa"],
            row["score"],
            row["perfil_pick"],
            row["bookmaker_api"],
            row["cuota_api"],
            row["ev_api"],
            row["dif_api_vs_justa"],
            row["ratio_api_vs_justa"],
            row["bookmaker_betano"],
            row["cuota_betano"],
            row["ev_betano"],
            row["dif_betano_vs_justa"],
            row["ratio_betano_vs_justa"],
            row["estado_api"],
            row["estado_betano"],
            row["cobertura_betano"],
            row["alerta_valor"],
            row["confianza"],
            row["fuente"],
            row["riesgo"],
        ]
        body_rows.append(
            '<tr class="{cls}" data-match="{match}" data-ev-api="{ev_api}" data-ev-betano="{ev_betano}" data-api="{api}" data-betano="{betano}">{cells}</tr>'.format(
                cls=ev_class(row),
                match=html.escape(row["partido"], quote=True),
                ev_api=html.escape(row["ev_api_num"], quote=True),
                ev_betano=html.escape(row["ev_betano_num"], quote=True),
                api="1" if row["cuota_api"] else "0",
                betano="1" if row["cuota_betano"] else "0",
                cells="".join(f"<td>{html.escape(str(value))}</td>" for value in cells),
            )
        )

    html_text = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root{{--bg:#0b1020;--panel:#121a2c;--line:#26344f;--text:#e9eefb;--muted:#9fb0d0}}
body{{margin:0;font-family:Inter,Segoe UI,system-ui,Arial,sans-serif;background:var(--bg);color:var(--text)}}
header{{padding:24px 28px;border-bottom:1px solid var(--line);background:linear-gradient(135deg,#101a34,#0b1020);position:static}}
.tabs{{display:flex;gap:8px;flex-wrap:nowrap;overflow-x:auto;margin:16px 0;position:sticky;top:0;z-index:4;background:#0b1020;padding:10px 0}}.tabs button{{width:auto;flex:0 0 auto;padding:10px 14px;cursor:pointer;border-radius:8px;background:#203253;color:white;border:1px solid #58a6ff}}.panel[hidden]{{display:none}}.guide{{line-height:1.7;font-size:14px}}
h1{{margin:0 0 8px;font-size:24px}}h2{{margin-top:0}}.meta,.small{{color:var(--muted);font-size:12px}}
main{{padding:22px 28px 50px}}.card{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:18px;box-shadow:0 10px 30px rgba(0,0,0,.18)}}
.controls{{display:grid;grid-template-columns:2fr 1.3fr 1fr 1fr;gap:10px;align-items:end}}label{{display:block;color:var(--muted);font-size:12px;margin-bottom:5px}}
input,select,button{{width:100%;box-sizing:border-box;border:1px solid var(--line);background:#0e1628;color:var(--text);border-radius:10px;padding:10px 12px;font-size:14px}}
button{{cursor:pointer;background:#1f6feb;border-color:#388bfd;font-weight:650}}.tablewrap{{overflow:auto;max-height:72vh;border:1px solid var(--line);border-radius:12px}}
table{{border-collapse:collapse;width:100%;min-width:1450px}}th,td{{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;font-size:13px;vertical-align:top}}
th{{position:sticky;top:0;background:#18233a;z-index:2;color:#cfe0ff;cursor:pointer;white-space:nowrap}}tr:hover td{{background:#182238}}
.evpos td{{background:rgba(29,108,70,.22)}}.evneg td{{background:rgba(120,40,52,.16)}}.noev td{{color:#aab5ca}}
.badge{{display:inline-block;padding:2px 7px;border-radius:999px;font-size:12px;background:#203253;color:#cfe0ff}}.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:12px}}
.kpi{{background:#0e1628;border:1px solid var(--line);border-radius:12px;padding:12px}}.kpi b{{display:block;font-size:22px}}
.audit-fixtures ol{{margin:0;padding-left:18px}}.audit-fixtures li{{margin-bottom:4px;min-width:520px}}
#summary td{{padding-top:6px;padding-bottom:6px}}.context-cell{{min-width:140px;max-width:280px}}.context-details summary{{cursor:pointer;color:#8fc4ff;white-space:nowrap;padding:2px 0}}.context-details summary:focus-visible{{outline:2px solid #8fc4ff;outline-offset:3px}}.context-details ul{{margin:8px 0 2px;padding-left:18px;min-width:180px;max-width:280px;line-height:1.5;white-space:normal;overflow-wrap:anywhere}}.context-details li{{margin-bottom:5px}}
@media(max-width:900px){{.controls,.kpis{{grid-template-columns:1fr}}main,header{{padding-left:14px;padding-right:14px}}}}
</style>
</head>
<body>
<header>
  <h1>{html.escape(title)}</h1>
  <div class="meta">HTML exportado: {html.escape(datetime.now().strftime("%Y-%m-%d %H:%M"))} · Corte original de predicción: {html.escape(str(data.get('generated_at','No registrado')))} · Modelo: {html.escape(data.get('model_version','legacy-exact-v1'))} · Política {html.escape(data.get('selection_policy','histórica'))} · {len(summary)} partidos · {len(rows)} mercados</div>
</header>
<main>
  <section class="card guide"><a href="../dashboard.html">Dashboard y resultados históricos</a> · <a href="{html.escape(path.stem)}_jugadores.csv">CSV jugadores</a><br>
  <b>¿Qué cuenta como acierto?</b> Un pick principal por partido y versión del modelo. No se cuentan todos los mercados ni tus apuestas reales.
  <br>★ Principal = candidato provisional con muestra y EV mínimos. Alternativas = opciones para elegir, no para sumar automáticamente.
  Solo análisis = no reúne las condiciones. Sin apuesta = no existe candidato elegible. Ningún pick es seguro; las probabilidades no están calibradas todavía.
  <br>Se muestra el principal y hasta dos alternativas preliminares del modelo aunque falten alineaciones, con advertencias de contexto. No son selecciones habilitadas para Telegram ni principales validados. Las probabilidades no incorporan un ajuste cuantitativo validado por plantilla. Las cuotas corresponden al corte original, no a una actualización en vivo.</section>
  <nav class="tabs" aria-label="Vistas del protocolo">
    <button onclick="viewPanel('principales')">★ Principales</button><button onclick="viewPanel('alternativas')">Alternativas</button>
    <button onclick="viewPanel('mercados')">Todos los mercados</button><button onclick="viewPanel('jugadores')">Jugadores · observación</button><button onclick="viewPanel('auditoria')">Auditoría</button>
  </nav>
  {fixture_notes}
  {context_html}
  <section class="card panel" data-view="principales">
    <h2>Pick principal por partido · o Sin apuesta</h2>
    <p class="small">Prob. pick con XI — experimental: segundo modelo Poisson con efectos de jugadores/equipos/localía aprendidos y regularización seleccionada temporalmente. Calcula el MISMO mercado bajo un XI probable, no resta porcentajes por bajas. No es calibración validada ni efecto causal aislado de las sustituciones; compara modelos distintos. No se usa para EV, selección, U ni Telegram: cuota justa y EV siguen correspondiendo al modelo ORIGINAL. Si faltan 22 titulares o muestra suficiente, No calculada. No se extrapola a tarjetas, córners o primer tiempo. Revisar el resultado de la validación temporal en Auditoría.</p>
    <p class="small">Comparación junto a Prob. modelo: XI vs habitual cuenta cuántos jugadores coinciden con el once habitual estimado (L = local, V = visita) y los cambios de nombres; NO es una segunda probabilidad, no mide calidad del suplente ni ajusta el pronóstico. Once incompleto o muestra insuficiente se indican sin inventar cifras.</p>
    <p class="small">U recomendadas · plan: tamaño fijo provisional de 0,25u, no calibrado ni optimizado por probabilidad/EV. Un preliminar muestra 0,25u condicionadas y 0u activas hasta validar contexto y cuota. Sin apuesta: 0u. Histórico sin registro: No registrado. 1u no tiene un valor monetario acordado; no son importes reales apostados. Los planes son del corte original, no instrucciones en vivo.</p>
    <div class="kpis">
      <div class="kpi"><span class="small">Partidos</span><b>{len(summary)}</b></div>
      <div class="kpi"><span class="small">Mercados</span><b>{len(rows)}</b></div>
      <div class="kpi"><span class="small">Con cuota API-Football</span><b>{sum(1 for row in rows if row["cuota_api"])}</b></div>
      <div class="kpi"><span class="small">Con cuota Betano</span><b>{sum(1 for row in rows if row["cuota_betano"])}</b></div>
    </div>
    <p class="small"><span class="badge">Nota</span> API-Football puede devolver distintos bookmakers; la columna <b>Book API-Football</b> muestra la casa real disponible para cada mercado. <b>Cuota justa</b> es 1/probabilidad en mercados binarios; con devoluciones o medias liquidaciones usa el pago esperado. Betano muestra capturas al corte, no cuotas actualizadas al abrir esta página; consulta sus horas y vigencia.</p>
    <div class="tablewrap" style="max-height:none;margin-top:14px">
      <table id="summary">
        <thead><tr><th>Hora</th><th>Partido</th><th>Pick principal</th><th>Contexto de plantilla</th><th>U recomendadas · plan</th><th>Prob. modelo</th><th>Prob. pick con XI — experimental</th><th>XI vs habitual · L / V</th><th>Cuota justa</th><th>Cuota API-Football</th><th>EV API-Football</th><th>Cuota Betano</th><th>EV Betano</th><th>Score</th><th>Perfil</th><th>Cobertura Betano</th><th>Mercados</th><th>Con API-Football</th><th>Con Betano</th><th>EV+ API-Football</th><th>EV+ Betano</th></tr></thead>
        <tbody>{summary_rows}</tbody>
      </table>
    </div>
  </section>
  <section class="card panel" data-view="auditoria" hidden>
    <h2>Auditoría del modelo: últimos partidos usados</h2>
    <p class="small">Esta tabla muestra los partidos recientes que alimentaron el cálculo por equipo. Si el torneo actual no tiene muestra suficiente, el modelo usa fallback multi-competición; por ejemplo Liga, copas y amistosos recientes disponibles en API-Football.</p>
    <div class="tablewrap" style="max-height:58vh">
      <table id="audit">
        <thead><tr><th>Hora</th><th>Partido</th><th>Equipo</th><th>Rol</th><th>Fuente usada</th><th>Partidos</th><th>Goles favor</th><th>Goles contra</th><th>Últimos partidos usados</th></tr></thead>
        <tbody>{"".join(audit_rows)}</tbody>
      </table>
    </div>
  </section>
  <section class="card panel" data-view="alternativas" hidden>
    <h2>Alternativas · Vista combinada sugerida en revisión</h2>
    <p class="small">Hasta dos candidatos de familias distintas. Son opciones para elegir: no una combinada validada ni una probabilidad conjunta. No se exige completar picks por partido.</p>
    <div class="tablewrap" style="max-height:55vh">
      <table id="combo">
        <thead><tr><th>Partido</th><th>#</th><th>Pick</th><th>Perfil</th><th>Prob</th><th>Cuota justa</th><th>Book API-Football</th><th>Cuota API-Football</th><th>EV API-Football</th><th>Cuota Betano</th><th>EV Betano</th><th>Score</th><th>Alerta</th></tr></thead>
        <tbody>{combo_rows}</tbody>
      </table>
    </div>
  </section>
  <section class="card panel" data-view="jugadores" hidden><h2>Jugadores · racha y rendimiento</h2>
    <p class="small">Observación, no picks principales. Últimos seis partidos, métricas por 90 minutos y escenarios condicionados a jugar 60/90 minutos. No son probabilidades calibradas del partido ni EV. Confirmar titularidad, lesiones, minutos y reglas antes de valorar una apuesta.</p>
    <div class="tablewrap"><table><thead><tr><th>Partido</th><th>Jugador</th><th>Mercado</th><th>Partidos</th><th>Minutos</th><th>Total últimos 3</th><th>Por 90</th><th>Escenarios exploratorios</th><th>Cuotas API y casa</th><th>Titular</th><th>Muestra</th><th>Estado</th></tr></thead><tbody>{players_html}</tbody></table></div>
  </section>
  <section class="card panel" data-view="mercados" hidden>
    <h2>Todos los mercados</h2>
    <div class="controls">
      <div><label>Buscar</label><input id="q" placeholder="Ej: corners, goles +1.5, Argentina"></div>
      <div><label>Partido</label><select id="match"><option value="">Todos</option>{options}</select></div>
      <div><label>Filtro</label><select id="filter"><option value="all">Todos</option><option value="evpos">EV positivo en alguna casa</option><option value="api">Con cuota API-Football</option><option value="betano">Con cuota Betano</option><option value="no_betano">Sin cuota Betano</option><option value="seguro">Con etiqueta principal</option><option value="valor">Valor estimado</option></select></div>
      <div><label>Acción</label><button onclick="resetFilters()">Limpiar filtros</button></div>
    </div>
    <p class="small"><span class="badge">Tip</span> Click en encabezados para ordenar. Verde = EV positivo en API-Football o Betano.</p>
    <div class="tablewrap">
      <table id="markets">
        <thead><tr><th>#</th><th>Hora</th><th>Partido</th><th>Rol</th><th>Pick</th><th>Prob</th><th>Cuota justa</th><th>Score</th><th>Perfil</th><th>Book API-Football</th><th>Cuota API-Football</th><th>EV API-Football</th><th>Dif API-justa</th><th>Ratio API/justa</th><th>Book Betano</th><th>Cuota Betano</th><th>EV Betano</th><th>Dif Betano-justa</th><th>Ratio Betano/justa</th><th>Estado API-Football</th><th>Estado Betano</th><th>Cobertura Betano</th><th>Alerta</th><th>Confianza</th><th>Fuente</th><th>Riesgo</th></tr></thead>
        <tbody>{"".join(body_rows)}</tbody>
      </table>
    </div>
  </section>
</main>
<script>
function viewPanel(name){{document.querySelectorAll('.panel').forEach(p=>p.hidden=p.dataset.view!==name);}}
const q=document.getElementById('q');
const match=document.getElementById('match');
const filter=document.getElementById('filter');
const rows=Array.from(document.querySelectorAll('#markets tbody tr'));
const rowSearchText=new Map(rows.map(tr=>[tr,tr.textContent.toLowerCase()]));
function pos(v){{const n=parseFloat(v||'-999');return !Number.isNaN(n)&&n>0;}}
function applyFilters(){{
  const term=q.value.toLowerCase().trim();
  const m=match.value;
  const f=filter.value;
  for(const tr of rows){{
    const txt=rowSearchText.get(tr)||'';
    let ok=(!term||txt.includes(term))&&(!m||tr.dataset.match===m);
    if(f==='evpos') ok=ok&&(pos(tr.dataset.evApi)||pos(tr.dataset.evBetano));
    if(f==='api') ok=ok&&tr.dataset.api==='1';
    if(f==='betano') ok=ok&&tr.dataset.betano==='1';
    if(f==='no_betano') ok=ok&&tr.dataset.betano==='0';
    if(f==='seguro') ok=ok&&txt.includes('principal');
    if(f==='valor') ok=ok&&txt.includes('valor');
    tr.style.display=ok?'':'none';
  }}
}}
function resetFilters(){{q.value='';match.value='';filter.value='all';applyFilters();}}
[q,match,filter].forEach(el=>el.addEventListener('input',applyFilters));
document.querySelectorAll('th').forEach((th,idx)=>{{
  idx=th.cellIndex;
  th.addEventListener('click',()=>{{
    const table=th.closest('table'); const tbody=table.querySelector('tbody'); const trs=Array.from(tbody.querySelectorAll('tr'));
    const asc=th.dataset.asc!=='1';
    trs.sort((a,b)=>{{
      const av=a.children[idx]?.innerText||''; const bv=b.children[idx]?.innerText||'';
      const an=parseFloat(av.replace('%','')); const bn=parseFloat(bv.replace('%',''));
      if(!Number.isNaN(an)&&!Number.isNaN(bn)) return asc?an-bn:bn-an;
      return asc?av.localeCompare(bv):bv.localeCompare(av);
    }});
    th.dataset.asc=asc?'1':'0'; trs.forEach(tr=>tbody.appendChild(tr));
  }});
}});
</script>
</body>
</html>"""
    path.write_text(html_text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--output-dir", default="outputs")
    args = parser.parse_args()

    src = Path(args.source)
    out = Path(args.output_dir)
    out.mkdir(exist_ok=True)
    data = json.loads(src.read_text(encoding="utf-8"))
    # Export is read-only: policy, units and clocks belong to the stored cut.
    # Fresh protocol callers select before freezing/exporting, never here.
    rows, summary, top_ev = build_rows(data)

    html_path = out / f"{args.prefix}.html"
    csv_path = out / f"{args.prefix}_todos_los_mercados.csv"
    write_csv(rows, csv_path)
    write_player_csv(data, out / f'{args.prefix}_jugadores.csv')
    write_html(rows, summary, data, src, build_title(data, args.date), html_path)

    print(html_path.resolve())
    print(csv_path.resolve())
    print("matches", len(summary))
    print("markets", len(rows))
    print("with_api_odds", sum(1 for row in rows if row["cuota_api"]))
    print("with_betano_odds", sum(1 for row in rows if row["cuota_betano"]))
    print("ev_api_positive", sum(1 for row in rows if row["ev_api_num"] and float(row["ev_api_num"]) > 0))
    print("ev_betano_positive", sum(1 for row in rows if row["ev_betano_num"] and float(row["ev_betano_num"]) > 0))
    print("summary")
    for item in summary:
        print(item)
    print("top_ev_api")
    for match, markets in top_ev.items():
        print("###", match)
        for market in markets[:8]:
            print(
                clean(market.get("market")),
                pct(market.get("probability")),
                money(numeric(market, "odds_api", "odds")),
                money(numeric(market, "ev_api", "ev")),
                "Betano",
                money(market.get("odds_betano")),
                money(market.get("ev_betano")),
            )


if __name__ == "__main__":
    main()
