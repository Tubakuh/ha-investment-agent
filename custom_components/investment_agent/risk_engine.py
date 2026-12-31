"""V16.40 Adaptive Risiko-, Gebühren- und CRV-Stresstest-Engine (Zero-Dependency).

Verifiziert für jede Kauf- oder Limit-Kauf-Idee deterministisch:
- ING-Direkthandelsgebühren (4,90 EUR + 0,25 %, max. 69,90 EUR) bzw. BISON-Spread
- Maximale Handelskostenquote (<= 4,0 % Roundtrip, entspricht >= 280 EUR im ING-Direkthandel)
- Dynamische Positionsgröße (ganzzahlige Stückzahl) aus technischem Stop-Abstand & 50/75 EUR Verlustlimit
- 0,5 % Spread-/Slippage-Reserve
- 3-Szenario-CRV-Stresstest (konservativ / realistisch / optimistisch)
- Portfolio-Konzentrationsgrenzen (Einzelaktie <= 10 %, Krypto <= 15 %)
"""

from __future__ import annotations

from typing import Any

ING_BASE_FEE_EUR = 4.90
ING_VAR_FEE_RATE = 0.0025
ING_MAX_FEE_EUR = 69.90

DEFAULT_MAX_INVEST_STANDARD_EUR = 500.0
DEFAULT_MAX_INVEST_TOP_EUR = 1000.0
DEFAULT_MAX_LOSS_STANDARD_EUR = 50.0
DEFAULT_MAX_LOSS_TOP_EUR = 75.0
DEFAULT_MAX_ROUNDTRIP_COST_PCT = 4.0
DEFAULT_SPREAD_BUFFER_PCT = 0.5
DEFAULT_MIN_CRV_STANDARD = 1.5
DEFAULT_MIN_CRV_TOP = 2.0


def estimate_ing_order_fee(order_value_eur: float) -> float:
    """Berechnet die ING-Direkthandelsgebühr je Order (4,90 € + 0,25 %, max. 69,90 €)."""
    if order_value_eur <= 0:
        return 0.0
    return min(ING_MAX_FEE_EUR, round(ING_BASE_FEE_EUR + ING_VAR_FEE_RATE * order_value_eur, 2))


def estimate_net_sell_eur(wert_eur: float, plattform: str, symbol: str = "") -> tuple[float, float]:
    """Berechnet Verkaufsgebühr & realistischen Netto-Erlös (ING Direkthandel / BISON Spread)."""
    if wert_eur <= 0:
        return 0.0, 0.0
    if plattform == "BISON":
        sym_u = (symbol or "").upper()
        spread_rate = 0.0125 if sym_u.startswith(("BTC", "ETH")) else 0.0175
        fee = round(wert_eur * spread_rate, 2)
        return fee, max(0.0, round(wert_eur - fee, 2))
    fee = estimate_ing_order_fee(wert_eur)
    return fee, max(0.0, round(wert_eur - fee, 2))


def compute_dynamic_position_sizing(
    entry_eur: float,
    stop_eur: float,
    *,
    max_invest_eur: float = DEFAULT_MAX_INVEST_STANDARD_EUR,
    max_loss_eur: float = DEFAULT_MAX_LOSS_STANDARD_EUR,
    max_cost_pct: float = DEFAULT_MAX_ROUNDTRIP_COST_PCT,
    spread_buffer_pct: float = DEFAULT_SPREAD_BUFFER_PCT,
    target_konservativ_eur: float | None = None,
    target_realistisch_eur: float | None = None,
    target_optimistisch_eur: float | None = None,
) -> dict[str, Any]:
    """Berechnet exakte dynamische ING-Stückzahl, Kostenquote und 3-Szenario-CRV-Stresstest."""
    if entry_eur <= 0 or stop_eur <= 0 or stop_eur >= entry_eur:
        return {
            "gueltig": False,
            "grund": "Ungültiger Einstiegs- oder Stoppkurs (Stopp muss unter Einstieg liegen).",
        }

    # Wenn eine einzelne Qualitätsaktie > 500 € kostet (z. B. 550–950 €), automatisch 1.000-€-Stufe nutzen
    effective_max_invest = max_invest_eur
    effective_max_loss = max_loss_eur
    if entry_eur + estimate_ing_order_fee(entry_eur) > effective_max_invest and entry_eur + estimate_ing_order_fee(entry_eur) <= DEFAULT_MAX_INVEST_TOP_EUR:
        effective_max_invest = DEFAULT_MAX_INVEST_TOP_EUR
        effective_max_loss = max(effective_max_loss, DEFAULT_MAX_LOSS_TOP_EUR)

    stop_dist_pct = round(((entry_eur - stop_eur) / entry_eur) * 100.0, 2)
    min_crv_req = DEFAULT_MIN_CRV_TOP if effective_max_invest > 550.0 else DEFAULT_MIN_CRV_STANDARD

    best_qty = 0
    best_metrics: dict[str, Any] | None = None

    max_possible_qty = int(effective_max_invest // entry_eur)
    for qty in range(1, max_possible_qty + 1):
        kurswert = round(qty * entry_eur, 2)
        buy_fee = estimate_ing_order_fee(kurswert)
        if kurswert + buy_fee > effective_max_invest + 0.01:
            break

        sell_stop_val = round(qty * stop_eur, 2)
        sell_stop_fee = estimate_ing_order_fee(sell_stop_val)
        spread_buf = round(kurswert * (spread_buffer_pct / 100.0), 2)
        geplanter_verlust = round((entry_eur - stop_eur) * qty + buy_fee + sell_stop_fee + spread_buf, 2)

        if geplanter_verlust <= effective_max_loss + 0.01:
            best_qty = qty
            rt_kosten_unver = round(2.0 * buy_fee, 2)
            rt_kosten_pct = round((rt_kosten_unver / kurswert) * 100.0, 2)
            best_metrics = {
                "stueck": qty,
                "kurswert_eur": kurswert,
                "kaufgebuehr_eur": buy_fee,
                "gesamtinvest_eur": round(kurswert + buy_fee, 2),
                "roundtrip_kosten_eur": rt_kosten_unver,
                "roundtrip_kosten_prozent": rt_kosten_pct,
                "spread_reserve_eur": spread_buf,
                "stop_abstand_prozent": stop_dist_pct,
                "geplanter_verlust_eur": geplanter_verlust,
                "verlustlimit_eur": effective_max_loss,
                "kosten_gate_ok": rt_kosten_pct <= max_cost_pct,
            }

    if best_qty == 0 or best_metrics is None:
        return {
            "gueltig": False,
            "stueck": 0,
            "stop_abstand_prozent": stop_dist_pct,
            "grund": f"Keine ganzzahlige Stückzahl innerhalb {effective_max_invest:.0f} € Budget & {effective_max_loss:.0f} € Verlustlimit möglich.",
        }

    def _calc_scenario(target: float | None) -> dict[str, float] | None:
        if target is None or target <= entry_eur:
            return None
        tgt_val = round(best_qty * target, 2)
        sell_tgt_fee = estimate_ing_order_fee(tgt_val)
        brutto_gewinn = (target - entry_eur) * best_qty
        brutto_verlust = (entry_eur - stop_eur) * best_qty
        netto_gewinn = round(
            brutto_gewinn
            - best_metrics["kaufgebuehr_eur"]
            - sell_tgt_fee
            - best_metrics["spread_reserve_eur"],
            2,
        )
        crv_netto = round(netto_gewinn / best_metrics["geplanter_verlust_eur"], 2) if best_metrics["geplanter_verlust_eur"] > 0 else 0.0
        crv_brutto = round(brutto_gewinn / brutto_verlust, 2) if brutto_verlust > 0 else 0.0
        return {
            "ziel_eur": round(target, 2),
            "netto_gewinn_eur": netto_gewinn,
            "netto_crv": crv_netto,
            "brutto_crv": crv_brutto,
        }

    scen_kon = _calc_scenario(target_konservativ_eur)
    scen_real = _calc_scenario(target_realistisch_eur)
    scen_opt = _calc_scenario(target_optimistisch_eur)

    crv_real = scen_real["netto_crv"] if scen_real else None
    crv_brutto_real = scen_real["brutto_crv"] if scen_real else None
    netto_gewinn_real = scen_real["netto_gewinn_eur"] if scen_real else None

    # Faire Gewinn-Logik für 500-1.000 EUR ING-Tickets (verhindert Doppelbestrafung kleiner Orders):
    # Gültig wenn Nettogewinn >= 25 EUR UND (Netto-CRV >= min_crv_req ODER Brutto-CRV >= 2.0 bei Netto-CRV >= 1.15)
    min_crv_netto_fair = 1.4 if effective_max_invest > 550.0 else 1.2
    crv_gate_ok = bool(
        scen_real is not None
        and netto_gewinn_real is not None
        and netto_gewinn_real >= 25.0
        and (
            (crv_real is not None and crv_real >= min_crv_netto_fair)
            or (
                crv_brutto_real is not None
                and crv_brutto_real >= 2.0
                and crv_real is not None
                and crv_real >= 1.15
            )
        )
    )

    reasons: list[str] = []
    if not best_metrics["kosten_gate_ok"]:
        reasons.append(
            f"Roundtrip-Gebührenquote {best_metrics['roundtrip_kosten_prozent']:.2f} % > {max_cost_pct:.1f} % (Kurswert {best_metrics['kurswert_eur']:.2f} € zu klein)"
        )
    if scen_real is not None and not crv_gate_ok:
        reasons.append(
            f"CRV/Gewinn zu schwach (Netto {crv_real:.2f}:1 / Brutto {crv_brutto_real:.2f}:1 / Nettogewinn {netto_gewinn_real:+.0f} €)"
        )

    best_metrics.update(
        {
            "gueltig": best_metrics["kosten_gate_ok"] and (crv_gate_ok if scen_real is not None else True),
            "min_crv_gefordert": min_crv_netto_fair,
            "crv_gate_ok": crv_gate_ok,
            "crv_konservativ": scen_kon["netto_crv"] if scen_kon else None,
            "crv_realistisch": crv_real,
            "crv_brutto_realistisch": crv_brutto_real,
            "crv_optimistisch": scen_opt["netto_crv"] if scen_opt else None,
            "netto_gewinn_realistisch_eur": netto_gewinn_real,
            "hinweis": "; ".join(reasons) if reasons else "Alle Risiko- & Gewinn-Gates erfüllt.",
        }
    )
    return best_metrics


def compute_portfolio_limits(
    positions: dict[str, dict[str, Any]],
    total_eur: float,
    bison_eur: float,
) -> dict[str, Any]:
    """Prüft verbindliche V16.40-Portfoliogrenzen (Einzelaktie <= 10 %, Krypto <= 15 %)."""
    krypto_pct = round((bison_eur / total_eur) * 100.0, 2) if total_eur > 0 else 0.0
    over_10 = [
        {"name": p["name"], "anteil_prozent": p["depot_anteil_prozent"]}
        for p in positions.values()
        if p.get("aktiv") and float(p.get("depot_anteil_prozent") or 0.0) > 10.0
    ]
    over_10.sort(key=lambda x: -x["anteil_prozent"])
    return {
        "einzelaktie_limit_prozent": 10.0,
        "branche_limit_prozent": 25.0,
        "krypto_limit_prozent": 15.0,
        "krypto_aktuell_prozent": krypto_pct,
        "krypto_limit_ok": krypto_pct <= 15.0,
        "ueber_10_prozent": over_10,
        "standard_invest_eur": DEFAULT_MAX_INVEST_STANDARD_EUR,
        "top_invest_eur": DEFAULT_MAX_INVEST_TOP_EUR,
        "verlustlimit_standard_eur": DEFAULT_MAX_LOSS_STANDARD_EUR,
        "verlustlimit_top_eur": DEFAULT_MAX_LOSS_TOP_EUR,
        "max_roundtrip_kosten_prozent": DEFAULT_MAX_ROUNDTRIP_COST_PCT,
        "min_kurswert_ing_eur": 280.0,
    }
