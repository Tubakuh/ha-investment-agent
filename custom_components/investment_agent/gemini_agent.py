"""Eingebaute Gemini-KI-Engine für automatische & manuelle V16.40-Prüfläufe in Home Assistant.

V16.40 – Adaptive Risiko- und Chancenanalyse:
- 7 klare Handlungen (KAUFEN, LIMIT-KAUF, NACHKAUFEN, ABWARTEN, HALTEN, TEILVERKAUFEN, VERKAUFEN)
- 2 Anlagehorizonte (Kurzfristige Chance vs. Qualitäts-Rebound)
- Getrennte Scores: Königsanalyse (Qualität 0–100), 80er-Kernscore (normiert 0–100),
  separater Smart-Money-/Insider-Hinweis & Datenabdeckung (%)
- 5 verbindliche Anti-Schönrechnerei-Kontrollregeln inkl. deterministischer Backend-Verifikation
  (ING-Gebühren <= 4,0 %, dynamische Stückzahl bei 50/75 € Verlustlimit, 0,5 % Spread-Reserve,
  3-Szenario-CRV-Stresstest, Widerstandsprüfung & Verbot künstlicher Limits unter Unterstützung)
- Sämtliche V16.38-Schutzregeln (Restwertregel, BISON-Krypto, ETF, Einzelverkaufsprüfung) bleiben erhalten.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import re
from typing import Any

import aiohttp

from .const import AGENT_VERSION, DEFAULT_GEMINI_MODEL
from .risk_engine import compute_dynamic_position_sizing
from .technicals import compute_basic_technicals

_LOGGER = logging.getLogger(__name__)

GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

VALID_POS_CATEGORIES = {
    "VERKAUFEN",
    "TEILVERKAUFEN",
    "KAUFEN",
    "NACHKAUFEN",
    "VERKAUF_PRUEFEN",
    "RISIKO_HALTEN",
    "RESTWERT_HALTEN",
    "HALTEN",
}
VALID_WL_CATEGORIES = {
    "KAUFEN",
    "LIMIT_KAUF",
    "KAUF_PRUEFEN",
    "ABWARTEN",
    "BEOBACHTEN",
}
VALID_ACTIONS = {
    "KAUFEN",
    "LIMIT-KAUF",
    "NACHKAUFEN",
    "ABWARTEN",
    "HALTEN",
    "TEILVERKAUFEN",
    "VERKAUFEN",
}

SYSTEM_PROMPT_V1640 = """Du bist der Investment-Agent V16.40 – Adaptive Risiko- und Chancenanalyse (Sprache: Deutsch, sachlich, kritisch, keine Anlageberatung).

VERBINDLICHE FACH- UND KONTROLLREGELN (V16.40 inkl. aller V16.38-Schutzregeln):
1. EINZELVERKAUFSPRÜFUNG VOR NEUKÄUFEN: Prüfe zuerst alle bestehenden Positionen auf strukturelle Risiken (Insolvenz, Verwässerung, Bilanz-/Finanzierungsprobleme, Margeneinbruch, Technologieverdrängung, Klumpenrisiko > 10 %) vs. bloße vorübergehende Schwäche.
2. AUSGEWOGENHEIT (CHANCEN & RISIKEN): Bewerte positive Katalysatoren (Prognoseanhebungen, Meilensteinzahlungen, starke Quartalszahlen, Partnerschaften) GENAUSO sorgfältig wie Risiken – niemals einseitig negativ urteilen.
3. SAUBERE KENNZAHLENTRENNUNG: Verwechsle niemals `heute_pct` (1 Handelstag vs. Vortagesschluss), `monat_pct` (30 Tage) und `seit_kauf_pct` / `seit_kauf_eur` (Gewinn/Verlust seit Einstand). Beachte `markt_status` (Börse offen vs. Schlusskurs).
4. ZWEI GETRENNTE STRATEGIEN (bei jeder Kauf-/Beobachtungsidee angeben):
   - `Kurzfristige Chance` (Tage–Wochen): Unternehmensqualität als Sicherheitsfilter, Fokus auf News, Katalysator & Charttechnik.
   - `Qualitäts-Rebound` (Wochen–Monate): hohe Unternehmensqualität, klare Unterbewertung/Sicherheitsmarge & mittel-/langfristiger Erholungsauslöser.
5. GETRENNTE SCORES (NIEMALS vermischen, fehlende Daten NICHT erfinden!):
   - `koenigs_score` (0–100, nur Aktien; für ETFs & Krypto IMMER `null`): orientiert an Max Ottes 10 Qualitätskriterien. Reguläre Qualitätskäufe ab `>= 70`, dynamische Rebound-/Großaktionärs-Chancen ab `>= 65`.
   - `kernscore_80` (0–80, nur Aktien; für ETFs/Krypto `null`): Fundamentaldaten (20) + Katalysator (20) + Bewertung (15) + Zukunftsfähigkeit (15) + Charttechnik (10).
   - `smart_money_hinweis`: separates Zusatzsignal (Smart Money / Insiderkäufe). Trenne strikt zwischen echten aktuellen Aktienkäufen, historischer Beteiligung und konzerninternen Umstrukturierungen!
   - `datenabdeckung_prozent` (0–100): ehrliche Angabe, wie belastbar die verfügbaren Daten sind.
6. GEWINNFOKUS, DYNAMISCHE POSITIONSGRÖSSE & REALISTISCHE LEITPLANKEN:
   - **CHANCEN NUTZEN STATT ÜBERVORSICHT:** Der mögliche realistische Gewinn ist entscheidend! Sobald eine Aktie, ein ETF oder eine Kryptowährung (BISON) ein überzeugendes Gewinnpotenzial (+12 % bis +30 %+) und ein klares Setup hat, sprich klar `KAUFEN`, `LIMIT-KAUF` oder `NACHKAUFEN` aus – warte NICHT aus übertriebener Vorsicht endlos auf weitere Bestätigungen!
   - Standardinvestition bis 500 € (max. 50 € geplanter Verlust), starke Top-Chance (oder Einzelaktie > 500 €) bis 1.000 € (max. 75 € geplanter Verlust).
   - ING Direkthandel: 4,90 € + 0,25 % je Order (max. 69,90 €), max. 4,0 % Roundtrip-Kostenquote + 0,5 % Spread-Reserve.
   - **CRV-STRESSTEST (bei KAUFEN / LIMIT-KAUF / NACHKAUFEN):** Nenne `einstieg_eur`, `stop_eur` sowie 3 Kursziele (`ziel_konservativ_eur`, `ziel_realistisch_eur`, `ziel_optimistisch_eur`). Ein Setup ist kaufbar ab **Brutto-CRV `>= 2,0:1`** (und positivem Nettogewinn `>= 25 €`, Netto-CRV `>= 1,2:1` bei 500 € bzw. `>= 1,4:1` bis 1.000 €).
   - **WIDERSTANDS-, EARNINGS- & LIMIT-CHECK:** Kursziele realistisch begründen; keine offensichtlich künstlichen Fantasie-Limits tief im freien Fall setzen. Stehen laut News in den nächsten **7 Tagen Quartalszahlen (Earnings)** an, ausdrücklich auf das Über-Nacht-Gap-Risiko hinweisen!
   - **ZEITLICHE GÜLTIGKEIT:** Jedes Kauf-/Limit-Signal bekommt `gueltig_bis` (z. B. JJJJ-MM-TT, 5–10 Handelstage).
7. 7 KLARE HANDLUNGEN + SCHUTZREGELN:
   - Positionen: `VERKAUFEN`, `TEILVERKAUFEN`, `HALTEN`, `NACHKAUFEN` (bei starker Qualität/Trend oder überzeugendem antizyklischem Setup, Einzelanteil < 10 % – NIEMALS in Insolvenz-/Verlust-Restwerte!).
   - Watchlist: `KAUFEN`, `LIMIT-KAUF`, `ABWARTEN` (bei Abwarten immer konkreten Auslösekurs nennen).
   - **RESTWERTREGEL & ECHTE NETTOERLÖSE:** Nutze `verkauf_gebuehr_eur` und `netto_verkauf_eur` (ING 4,90 € + 0,25 %; BISON Spread ~1,25 % BTC/ETH bzw. ~1,75 % Altcoins). Behaupte NIEMALS, Gebühren würden den Erlös übersteigen, wenn `netto_verkauf_eur > 0` ist. Bei kleinem Restwert & geringem Portfoliorisiko bleibt `RESTWERT_HALTEN` zulässig.
   - **KRYPTO (BISON) & ETF AKTIV PRÜFEN:** Eigenständig nach Trend (EMA20/RSI), Crypto Fear & Greed Index, Whale-/ETF-Flows und Kryptoquote (Limit <= 15 %) bewerten! Wenn z. B. Crypto F&G im Angst-Bereich liegt und BTC/ETH Stärke zeigt (bei Kryptoquote < 15 %), darf klar `KAUFEN` oder `NACHKAUFEN` (mit Bruchstück-Betrag 250–500 €) empfohlen werden!
   - **PRIORITÄT (`wichtigkeit_prozent`, 1–100 = Handlungs-Priorität, NICHT Gewinnwahrscheinlichkeit):** 90–100 akut, 70–89 hoch, 45–69 mittel, 10–44 ruhig.
   - **RUHE-REGEL:** `notify_required` nur `true` bei materiell neuer kritischer Warnung oder konkreter Kauf-/Verkaufsempfehlung.

8. GLOBALE MARKT-NEWS, MAKRO, GROSSAKTIONÄRE & KRYPTO-WHALES:
   - Berücksichtige `makro_barometer` (DAX, S&P 500, VIX, US 10J-Zins, EUR/USD, Kupfer/Gold/Öl, Crypto Fear & Greed), `markt_news` und `grossaktionaere_und_whales` (SEC 13D >5 %, DE Stimmrechtsmitteilungen / Directors' Dealings, US Insider / 13F, Krypto-Whales & ETF-Zu-/Abflüsse).
   - Trenne bei Großaktionären & Whales strikt zwischen frischen Käufen/Verkäufen (SEC 13D, Form 4, Stimmrechtsmeldung, ETF-Flow), verzögerten 13F-Quartalsbeständen und internen Umstrukturierungen.
   - Fasse die 1–4 relevantesten Markt-/Großaktionärs-/Krypto-Whale-Signale für das Portfolio kurz in `markt_und_whale_hinweise` zusammen.
   - Wenn aktuelle Börsen- oder Großaktionärs-News 1–3 wirklich überzeugende neue Chancen AUSSERHALB des aktuellen Depots/Watchlist zeigen, nenne sie in `neue_chancen` (`BEOBACHTEN` oder `KAUF PRÜFEN`).

9. AUTOMATISCHE WATCHLIST-ROTATION (10 FELDER SELBSTSTÄNDIG VERWALTEN):
   - Du pflegst die 10 Watchlist-Felder aktiv! **Eigene Depot-Positionen werden NIEMALS automatisch entfernt.**
   - **`watchlist_rotations.entfernen`** (0–2 pro Lauf): Entferne Watchlist-Titel, deren These kaputt ist (z. B. Qualitätsscore < 68, Vertrauenskrise), die zu viel Doppel-Branchenrisiko erzeugen (z. B. 4× Luxus gleichzeitig) oder bereits im Depot liegen.
   - **`watchlist_rotations.hinzufuegen`** (0–3 pro Lauf): Füge starke, aussichtsreiche neue Chancen (z. B. aus aktuellen Geopolitik-/Energie-/LNG-/Rüstungs-/Rohstoff-/Kupfer-/Gold-/KI-/Großaktionärs-/Krypto-Whale-News) mit **gültigem Yahoo-Finance-Ticker** (`symbol`, z. B. `LNG`, `RHM.DE`, `LMT`, `NEM`, `FCX`, `GLEN.L`, `COPX`, `SOL-EUR`) automatisch in freie Watchlist-Plätze ein! Achte auf Branchenvielfalt und handelbare Stückkurse (gern 15–250 €).

10. GEOPOLITIK-, ENERGIE- & KRISEN-SCHOCKS AKTIV NUTZEN (PROFITIEREN & SCHÜTZEN):
   - Prüfe `geopolitik_alarm` (`HOCH` / `MITTEL` / `NORMAL`), `geopolitik_eilmeldungen` und `makro_barometer` (Öl, Gas, Gold, Kupfer, VIX) in JEDEM Prüflauf!
   - **AKTIV PROFITIEREN:** Identifiziere sofort die **direkten Gewinner** akuter Ereignisse (z. B. US-LNG-Exporteure bei Golf-/Katar-Blockaden, US-Rohstoffproduzenten bei Importzöllen, Rüstung/Cybersecurity/Tanker/Energie/Gold bei militärischer Eskalation) – bewerte sie im bestehenden Depot UND füge die überzeugendsten neuen Profiteure über `watchlist_rotations.hinzufuegen` und `neue_chancen` hinzu!
   - **GEWINNE SICHERN BEI KRISEN-SPITZEN:** Springt ein Depot-Profiteur mit > 10 % Depotanteil (z. B. Energie/LNG/Rohstoffe) wegen einer Schock-Eilmeldung stark nach oben, prüfe gezielt `TEILVERKAUFEN` (Teilgewinnmitnahme in die Übertreibung)!
   - **GAP- & TIMING-SCHUTZ:** Bei `geopolitik_alarm == "HOCH"` (besonders am Wochenende oder vor US-Börsenstart) KEINE unvorsichtigen Sofort-Käufe in direkt bedrohte zyklische/Tech-Verlierer – lieber `ABWARTEN` bis US-Handelsstart oder deutlich tieferes Sicherheits-Limit!
   - Fasse die konkrete Depot-Wirkung (Gewinner vs. Risiken & beste Chance) knapp in `geopolitik_einschaetzung` zusammen.

ANTWORTE AUSSCHLIESSLICH mit genau einem gültigen JSON-Objekt (eingeschlossen in ```json ... ```), ohne Fließtext davor oder danach. Schema:
{
  "run_summary": "Kurze 1-2 Satz Zusammenfassung der wichtigsten Erkenntnisse heute",
  "geopolitik_einschaetzung": "Knappe 1-2 Satz Einordnung zu Geopolitik/Energie/Zöllen: Depot-Profiteure, Risiken & konkrete Gewinnchance (max. 240 Zeichen)",
  "notify_required": false,
  "markt_und_whale_hinweise": [
    "Kurzer konkreter Hinweis zu Makro, Geopolitik/Energie, Großaktionärs-Bewegung oder Krypto-Whale/ETF-Flow (max. 160 Zeichen)"
  ],
  "neue_chancen": [
    {
      "name": "Unternehmen / ETF",
      "symbol": "Yahoo-Ticker",
      "isin": "optional ISIN oder leer",
      "thema": "z. B. Großaktionär / KI / Rohstoffe / Rebound",
      "einordnung": "BEOBACHTEN | KAUF PRÜFEN",
      "begruendung": "Knapper faktenbasierter Auslöser aus Tagesnews (max. 170 Zeichen)"
    }
  ],
  "watchlist_rotations": {
    "entfernen": [
      {"name": "Exakter Watchlist-Name", "grund": "Kurzer Grund (z. B. Qualität < 68 / Doppel-Sektor)"}
    ],
    "hinzufuegen": [
      {
        "name": "Unternehmen / ETF / Coin",
        "symbol": "Gültiges Yahoo-Finance-Symbol (z. B. NEM, FCX, GLEN.L, COPX)",
        "isin": "optional ISIN oder leer",
        "kategorie": "BEOBACHTEN | KAUF_PRUEFEN | LIMIT_KAUF | KAUFEN",
        "begruendung": "Knappe Begründung aus Marktlage/News (max. 180 Zeichen)",
        "bedingung": "Konkrete Einstiegs- oder Zielbedingung (max. 150 Zeichen)"
      }
    ]
  },
  "verkaufen": [
    {"name": "...", "isin": "...", "handlung": "VERKAUFEN | TEILVERKAUFEN", "menge": 0, "limit_eur": 0.0, "wichtigkeit_prozent": 92, "begruendung": "..."}
  ],
  "kaufen": [
    {
      "name": "...", "isin": "...", "handlung": "KAUFEN | LIMIT-KAUF | NACHKAUFEN",
      "strategie": "Kurzfristige Chance | Qualitäts-Rebound",
      "einstieg_eur": 0.0, "stop_eur": 0.0,
      "ziel_konservativ_eur": 0.0, "ziel_realistisch_eur": 0.0, "ziel_optimistisch_eur": 0.0,
      "max_invest_eur": 500, "gueltig_bis": "2027-01-15",
      "koenigs_score": 80, "kernscore_80": 62, "datenabdeckung_prozent": 85,
      "smart_money_hinweis": "...", "wichtigkeit_prozent": 88, "begruendung": "..."
    }
  ],
  "schlussuebersicht": {
    "verkaufen_text": "...",
    "kaufen_text": "...",
    "naechster_schritt": "..."
  },
  "position_updates": {
    "<exakter Positionsname>": {
      "kategorie": "VERKAUF_PRUEFEN | TEILVERKAUFEN | RISIKO_HALTEN | RESTWERT_HALTEN | HALTEN | NACHKAUFEN",
      "handlung": "HALTEN | TEILVERKAUFEN | VERKAUFEN | NACHKAUFEN | ABWARTEN",
      "aktion_label": "z. B. Teilverkauf prüfen / Halten / Restwert halten",
      "wichtigkeit_prozent": 74,
      "koenigs_score": 76,
      "kernscore_80": 58,
      "datenabdeckung_prozent": 80,
      "smart_money_hinweis": "optional kurz",
      "begruendung": "Knappe faktenbasierte Begründung (max. 200 Zeichen)"
    }
  },
  "watchlist_updates": {
    "<exakter Watchlist-Name>": {
      "kategorie": "KAUFEN | LIMIT_KAUF | KAUF_PRUEFEN | ABWARTEN | BEOBACHTEN",
      "handlung": "KAUFEN | LIMIT-KAUF | ABWARTEN",
      "strategie": "Kurzfristige Chance | Qualitäts-Rebound",
      "wichtigkeit_prozent": 76,
      "koenigs_score": 79,
      "kernscore_80": 60,
      "datenabdeckung_prozent": 80,
      "smart_money_hinweis": "optional kurz",
      "einstieg_eur": 34.80,
      "stop_eur": 31.80,
      "ziel_konservativ_eur": 37.50,
      "ziel_realistisch_eur": 42.00,
      "ziel_optimistisch_eur": 45.00,
      "gueltig_bis": "2027-01-15",
      "begruendung": "Knappe Begründung inkl. Widerstands-Check (max. 200 Zeichen)",
      "bedingung": "Konkrete Einstiegs- oder Abbruchbedingung (max. 160 Zeichen)"
    }
  }
}
"""

# Rückwärtskompatibler Alias
SYSTEM_PROMPT_V1638 = SYSTEM_PROMPT_V1640


def extract_json_object(text: str) -> dict[str, Any]:
    """Extrahiert robust ein JSON-Objekt aus Gemini-Antworten (auch mit Markdown-Fences)."""
    if not text or not text.strip():
        raise ValueError("Leere Antwort von Gemini")

    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    for block in fenced:
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj

    start = text.find("{")
    if start == -1:
        raise ValueError("Kein JSON-Objekt in der Gemini-Antwort gefunden")

    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                obj = json.loads(text[start : idx + 1])
                if isinstance(obj, dict):
                    return obj
                break
    raise ValueError("JSON in Gemini-Antwort konnte nicht geparst werden")


# Rückwärtskompatibler Alias für Tests
_extract_json = extract_json_object


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return round(f, 4) if f > 0 else None
    except (TypeError, ValueError):
        return None


def _opt_int_range(val: Any, lo: int, hi: int) -> int | None:
    if val is None or val == "":
        return None
    try:
        n = int(round(float(val)))
        return n if lo <= n <= hi else None
    except (TypeError, ValueError):
        return None


CRYPTO_NAMES = {"BTC", "BITCOIN", "ETH", "ETHEREUM", "XRP", "SOL", "SOLANA", "LINK", "CHAINLINK", "LTC", "LITECOIN", "ADA", "DOGE", "POL", "AVAX"}


def _is_crypto_item(name: str, raw: dict[str, Any]) -> bool:
    n_up = (name or "").upper().strip()
    isin = str(raw.get("isin") or "").upper().strip()
    plat = str(raw.get("plattform") or "").upper().strip()
    return plat == "BISON" or n_up in CRYPTO_NAMES or isin in ("KRYPTO", "CRYPTO") or any(
        n_up.startswith(c + " ") or n_up.endswith("-EUR") or n_up.endswith("-USD") for c in CRYPTO_NAMES
    )


def _compute_crypto_bison_sizing(
    name: str,
    entry_eur: float,
    stop_eur: float,
    *,
    max_invest_eur: float = 500.0,
    max_loss_eur: float = 50.0,
    target_konservativ_eur: float | None = None,
    target_realistisch_eur: float | None = None,
    target_optimistisch_eur: float | None = None,
) -> dict[str, Any]:
    """Berechnet Bruchstück-Sizing & echten BISON-Spread (1,25 % BTC/ETH, 1,75 % Altcoins)."""
    spread_rate = 0.0125 if any(k in name.upper() for k in ("BTC", "BITCOIN", "ETH", "ETHEREUM")) else 0.0175
    stop_dist_rate = (entry_eur - stop_eur) / entry_eur
    rt_spread_rate = 2.0 * spread_rate
    # Investition begrenzt durch max_invest_eur & geplantes Verlustlimit
    loss_rate = stop_dist_rate + rt_spread_rate
    invest = min(max_invest_eur, round(max_loss_eur / loss_rate, 2)) if loss_rate > 0 else max_invest_eur
    invest = max(100.0, round(invest, 2))
    qty = round(invest / entry_eur, 6)
    geplanter_verlust = round(invest * loss_rate, 2)
    min_crv_req = 2.0 if invest > 550.0 else 1.5

    def _crv(tgt: float | None) -> tuple[float | None, float | None]:
        if tgt is None or tgt <= entry_eur:
            return None, None
        gain_rate = (tgt - entry_eur) / entry_eur - rt_spread_rate
        netto = round(invest * gain_rate, 2)
        crv = round(netto / geplanter_verlust, 2) if geplanter_verlust > 0 else 0.0
        return crv, netto

    crv_k, _ = _crv(target_konservativ_eur)
    crv_r, netto_r = _crv(target_realistisch_eur)
    crv_o, _ = _crv(target_optimistisch_eur)
    crv_ok = bool(crv_r is not None and crv_r >= min_crv_req)
    return {
        "gueltig": crv_ok if crv_r is not None else True,
        "stueck": qty,
        "kurswert_eur": invest,
        "kaufgebuehr_eur": round(invest * spread_rate, 2),
        "gesamtinvest_eur": invest,
        "roundtrip_kosten_eur": round(invest * rt_spread_rate, 2),
        "roundtrip_kosten_prozent": round(rt_spread_rate * 100.0, 2),
        "spread_reserve_eur": 0.0,
        "stop_abstand_prozent": round(stop_dist_rate * 100.0, 2),
        "geplanter_verlust_eur": geplanter_verlust,
        "verlustlimit_eur": max_loss_eur,
        "kosten_gate_ok": True,
        "min_crv_gefordert": min_crv_req,
        "crv_gate_ok": crv_ok,
        "crv_konservativ": crv_k,
        "crv_realistisch": crv_r,
        "crv_optimistisch": crv_o,
        "netto_gewinn_realistisch_eur": netto_r,
        "hinweis": "BISON Bruchstück-Sizing inkl. Spread erfüllt." if (crv_ok or crv_r is None) else f"BISON Netto-CRV {crv_r:.2f}:1 < {min_crv_req:.1f}:1",
    }


def _attach_v1640_sizing(
    entry: dict[str, Any], raw: dict[str, Any], *, name: str = "", is_top: bool = False
) -> dict[str, Any] | None:
    """Verifiziert Einstieg/Stopp/3-Ziele deterministisch über die Risk-Engine (ING Aktien + BISON Krypto)."""
    einstieg = _opt_float(raw.get("einstieg_eur") or raw.get("limit_eur"))
    stop = _opt_float(raw.get("stop_eur"))
    zk = _opt_float(raw.get("ziel_konservativ_eur"))
    zr = _opt_float(raw.get("ziel_realistisch_eur"))
    zo = _opt_float(raw.get("ziel_optimistisch_eur"))

    if einstieg is not None:
        entry["einstieg_eur"] = round(einstieg, 2)
    if stop is not None:
        entry["stop_eur"] = round(stop, 2)
    if zk is not None:
        entry["ziel_konservativ_eur"] = round(zk, 2)
    if zr is not None:
        entry["ziel_realistisch_eur"] = round(zr, 2)
    if zo is not None:
        entry["ziel_optimistisch_eur"] = round(zo, 2)

    if einstieg is None or stop is None or stop >= einstieg:
        return None

    max_inv = 1000.0 if is_top or float(raw.get("max_invest_eur") or 500) > 550 else 500.0
    max_loss = 75.0 if max_inv > 550 else 50.0
    item_name = name or str(raw.get("name") or "")
    if _is_crypto_item(item_name, raw):
        sizing = _compute_crypto_bison_sizing(
            item_name,
            einstieg,
            stop,
            max_invest_eur=max_inv,
            max_loss_eur=max_loss,
            target_konservativ_eur=zk,
            target_realistisch_eur=zr,
            target_optimistisch_eur=zo,
        )
    else:
        sizing = compute_dynamic_position_sizing(
            einstieg,
            stop,
            max_invest_eur=max_inv,
            max_loss_eur=max_loss,
            target_konservativ_eur=zk,
            target_realistisch_eur=zr,
            target_optimistisch_eur=zo,
        )
    entry["sizing"] = sizing
    if sizing.get("crv_konservativ") is not None:
        entry["crv_konservativ"] = sizing["crv_konservativ"]
    if sizing.get("crv_realistisch") is not None:
        entry["crv_realistisch"] = sizing["crv_realistisch"]
    if sizing.get("crv_optimistisch") is not None:
        entry["crv_optimistisch"] = sizing["crv_optimistisch"]
    return sizing


def sanitize_ai_result(
    raw: dict[str, Any],
    mode: str,
    model: str,
    *,
    support_by_name: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    """Validiert, normiert und verifiziert das Gemini-Ergebnis deterministisch nach V16.40."""
    now_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    support_by_name = support_by_name or {}

    def _clamp_pct(val: Any, default: int) -> int:
        try:
            return max(1, min(100, int(round(float(val)))))
        except (TypeError, ValueError):
            return default

    clean_pos_updates: dict[str, dict[str, Any]] = {}
    for name, upd in (raw.get("position_updates") or {}).items():
        if not isinstance(upd, dict):
            continue
        entry: dict[str, Any] = {}
        cat = str(upd.get("kategorie") or "").upper().strip()
        if cat in VALID_POS_CATEGORIES:
            entry["kategorie"] = cat
        handlung = str(upd.get("handlung") or "").upper().strip()
        if handlung in VALID_ACTIONS:
            entry["handlung"] = handlung
        if upd.get("aktion_label"):
            entry["aktion_label"] = str(upd["aktion_label"])[:60]
        if upd.get("wichtigkeit_prozent") is not None:
            entry["wichtigkeit_prozent"] = _clamp_pct(upd["wichtigkeit_prozent"], 50)
        ks = _opt_int_range(upd.get("koenigs_score"), 0, 100)
        if ks is not None:
            entry["koenigs_score"] = ks
        k80 = _opt_int_range(upd.get("kernscore_80"), 0, 80)
        if k80 is not None:
            entry["kernscore_80"] = k80
            entry["kernscore_100"] = int(round((k80 / 80.0) * 100.0))
        cov = _opt_int_range(upd.get("datenabdeckung_prozent"), 0, 100)
        if cov is not None:
            entry["datenabdeckung_prozent"] = cov
        if upd.get("smart_money_hinweis"):
            entry["smart_money_hinweis"] = str(upd["smart_money_hinweis"])[:140]
        if upd.get("begruendung"):
            entry["begruendung"] = str(upd["begruendung"])[:240]
        if entry:
            clean_pos_updates[str(name)] = entry

    clean_wl_updates: dict[str, dict[str, Any]] = {}
    for name, upd in (raw.get("watchlist_updates") or {}).items():
        if not isinstance(upd, dict):
            continue
        entry = {}
        cat = str(upd.get("kategorie") or "").upper().strip()
        if cat in VALID_WL_CATEGORIES:
            entry["kategorie"] = cat
        handlung = str(upd.get("handlung") or "").upper().strip()
        if handlung in VALID_ACTIONS:
            entry["handlung"] = handlung
        if upd.get("strategie"):
            entry["strategie"] = str(upd["strategie"])[:40]
        if upd.get("wichtigkeit_prozent") is not None:
            entry["wichtigkeit_prozent"] = _clamp_pct(upd["wichtigkeit_prozent"], 50)
        ks = _opt_int_range(upd.get("koenigs_score"), 0, 100)
        if ks is not None:
            entry["koenigs_score"] = ks
        k80 = _opt_int_range(upd.get("kernscore_80"), 0, 80)
        if k80 is not None:
            entry["kernscore_80"] = k80
            entry["kernscore_100"] = int(round((k80 / 80.0) * 100.0))
        cov = _opt_int_range(upd.get("datenabdeckung_prozent"), 0, 100)
        if cov is not None:
            entry["datenabdeckung_prozent"] = cov
        if upd.get("smart_money_hinweis"):
            entry["smart_money_hinweis"] = str(upd["smart_money_hinweis"])[:140]
        if upd.get("gueltig_bis"):
            entry["gueltig_bis"] = str(upd["gueltig_bis"])[:20]
        if upd.get("begruendung"):
            entry["begruendung"] = str(upd["begruendung"])[:240]
        if upd.get("bedingung"):
            entry["bedingung"] = str(upd["bedingung"])[:180]

        sizing = _attach_v1640_sizing(entry, upd, name=str(name))
        # Realistisches Sicherheits-Guardrail für Watchlist LIMIT_KAUF / KAUFEN
        if entry.get("kategorie") in ("KAUFEN", "LIMIT_KAUF"):
            tief_20 = support_by_name.get(str(name))
            einstieg = entry.get("einstieg_eur")
            if entry.get("kategorie") == "LIMIT_KAUF" and tief_20 and einstieg and einstieg < tief_20 * 0.96:
                entry["kategorie"] = "KAUF_PRUEFEN"
                entry["handlung"] = "ABWARTEN"
                entry["begruendung"] = (
                    f"[Guardrail] Limit {einstieg:.2f} € deutlich unter 20T-Tief {tief_20:.2f} €. "
                    + str(entry.get("begruendung") or "")
                )[:240]
            elif sizing and not sizing.get("gueltig"):
                entry["kategorie"] = "KAUF_PRUEFEN"
                entry["handlung"] = "ABWARTEN"
                entry["begruendung"] = (
                    f"[CRV-Gate] {sizing.get('hinweis')} " + str(entry.get("begruendung") or "")
                )[:240]

        if entry:
            clean_wl_updates[str(name)] = entry

    verkaufen = [x for x in (raw.get("verkaufen") or []) if isinstance(x, dict) and x.get("name")]

    # Realistisches V16.40-Gate für freigegebene Kauf- / Limit-Kauf- / Nachkauf-Signale
    verified_kaufen: list[dict[str, Any]] = []
    for item in raw.get("kaufen") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        k_entry = dict(item)
        name_str = str(k_entry["name"])
        ks = _opt_int_range(k_entry.get("koenigs_score"), 0, 100)
        k80 = _opt_int_range(k_entry.get("kernscore_80"), 0, 80)
        if ks is not None:
            k_entry["koenigs_score"] = ks
        if k80 is not None:
            k_entry["kernscore_80"] = k80
            k_entry["kernscore_100"] = int(round((k80 / 80.0) * 100.0))

        sizing = _attach_v1640_sizing(k_entry, k_entry, name=name_str)
        fail_reason: str | None = None
        if ks is not None and ks < 65:
            fail_reason = f"Qualitätsscore {ks}/100 < 65"
        elif sizing is None:
            fail_reason = "Fehlende/ungültige Einstiegs- & Stoppkurse für CRV-Check"
        elif not sizing.get("gueltig"):
            fail_reason = str(sizing.get("hinweis") or "Risiko-/Gebührengate nicht erfüllt")
        else:
            tief_20 = support_by_name.get(name_str)
            einstieg = k_entry.get("einstieg_eur")
            if (
                str(k_entry.get("handlung") or "").upper() == "LIMIT-KAUF"
                and tief_20
                and einstieg
                and einstieg < tief_20 * 0.96
            ):
                fail_reason = f"Limit {einstieg:.2f} € deutlich unter 20T-Unterstützung {tief_20:.2f} €"

        if fail_reason:
            # Automatisch auf KAUF_PRUEFEN zurückstufen statt ungeprüftes Kaufsignal
            wl_entry = clean_wl_updates.setdefault(name_str, {})
            wl_entry["kategorie"] = "KAUF_PRUEFEN"
            wl_entry["handlung"] = "ABWARTEN"
            wl_entry["wichtigkeit_prozent"] = _clamp_pct(k_entry.get("wichtigkeit_prozent"), 72)
            wl_entry["begruendung"] = (
                f"[Zurückgestuft: {fail_reason}] " + str(k_entry.get("begruendung") or "")
            )[:240]
            if sizing:
                wl_entry["sizing"] = sizing
                wl_entry["crv_realistisch"] = sizing.get("crv_realistisch")
            continue

        # Bestätigtes Signal mit exakt berechneter Stückzahl (ING ganzzahlig / BISON Bruchstück) anreichern
        if sizing and sizing.get("stueck"):
            k_entry["menge"] = sizing["stueck"]
            k_entry["limit_eur"] = k_entry.get("einstieg_eur")
        verified_kaufen.append(k_entry)

    schluss = raw.get("schlussuebersicht") if isinstance(raw.get("schlussuebersicht"), dict) else {}

    clean_hints: list[str] = []
    for h in raw.get("markt_und_whale_hinweise") or []:
        txt = str(h or "").strip()
        if txt:
            clean_hints.append(txt[:180])
        if len(clean_hints) >= 5:
            break

    clean_chancen: list[dict[str, str]] = []
    for ch in raw.get("neue_chancen") or []:
        if not isinstance(ch, dict) or not ch.get("name"):
            continue
        ein = str(ch.get("einordnung") or "BEOBACHTEN").upper().strip()
        if ein not in ("BEOBACHTEN", "KAUF PRÜFEN"):
            ein = "BEOBACHTEN"
        clean_chancen.append(
            {
                "name": str(ch["name"]).strip()[:60],
                "symbol": str(ch.get("symbol") or "").strip()[:20],
                "isin": str(ch.get("isin") or "").strip()[:24],
                "thema": str(ch.get("thema") or "Tagesnews").strip()[:45],
                "einordnung": ein,
                "begruendung": str(ch.get("begruendung") or "").strip()[:200],
            }
        )
        if len(clean_chancen) >= 3:
            break

    rot_raw = raw.get("watchlist_rotations") if isinstance(raw.get("watchlist_rotations"), dict) else {}
    rot_remove: list[dict[str, str]] = []
    for rem in rot_raw.get("entfernen") or []:
        if isinstance(rem, str) and rem.strip():
            rot_remove.append({"name": rem.strip()[:60], "grund": "KI-Rotation"})
        elif isinstance(rem, dict) and rem.get("name"):
            rot_remove.append(
                {
                    "name": str(rem["name"]).strip()[:60],
                    "grund": str(rem.get("grund") or "KI-Rotation").strip()[:140],
                }
            )
        if len(rot_remove) >= 2:
            break

    rot_add: list[dict[str, Any]] = []
    for add in rot_raw.get("hinzufuegen") or []:
        if not isinstance(add, dict) or not add.get("name") or not add.get("symbol"):
            continue
        cat = str(add.get("kategorie") or "BEOBACHTEN").upper().strip()
        if cat not in VALID_WL_CATEGORIES:
            cat = "BEOBACHTEN"
        rot_add.append(
            {
                "name": str(add["name"]).strip()[:60],
                "symbol": str(add["symbol"]).strip()[:20],
                "isin": str(add.get("isin") or "").strip()[:24],
                "kategorie": cat,
                "begruendung": str(add.get("begruendung") or "Automatisch aus Tages-/Whale-News ergänzt.").strip()[:200],
                "bedingung": str(add.get("bedingung") or "Chart & Einstieg live beobachten.").strip()[:160],
            }
        )
        if len(rot_add) >= 3:
            break

    return {
        "agent_version": AGENT_VERSION,
        "run_id": f"GEMINI-V1640-{mode.upper()}-{now_tag}",
        "model": model,
        "run_summary": str(raw.get("run_summary") or "Gemini V16.40 Prüflauf abgeschlossen.")[:340],
        "geopolitik_einschaetzung": str(raw.get("geopolitik_einschaetzung") or "").strip()[:260],
        "notify_required": bool(raw.get("notify_required", False))
        or len(verkaufen) > 0
        or len(verified_kaufen) > 0,
        "markt_und_whale_hinweise": clean_hints,
        "neue_chancen": clean_chancen,
        "watchlist_rotations": {
            "entfernen": rot_remove,
            "hinzufuegen": rot_add,
        },
        "verkaufen": verkaufen,
        "kaufen": verified_kaufen,
        "schlussuebersicht": {
            "verkaufen_text": str(
                schluss.get("verkaufen_text") or "Keine freigegebene Verkaufsorder."
            )[:240],
            "kaufen_text": str(
                schluss.get("kaufen_text") or "Keine freigegebene Kauforder."
            )[:240],
            "naechster_schritt": str(
                schluss.get("naechster_schritt") or "Weiter beobachten."
            )[:240],
        },
        "position_updates": clean_pos_updates,
        "watchlist_updates": clean_wl_updates,
    }


class GeminiInvestmentReviewer:
    """Führt schlanke und ausführliche V16.40-Prüfläufe über die Gemini REST-API aus."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    @staticmethod
    def _compact_news(items: list[dict[str, str]]) -> list[dict[str, str]]:
        """Entfernt Links für den KI-Prompt (spart Tokens, hält Antworten schnell)."""
        out: list[dict[str, str]] = []
        for it in items:
            row = {"titel": it.get("titel", ""), "datum": it.get("datum", "")}
            if it.get("quelle"):
                row["quelle"] = it["quelle"]
            if it.get("kategorie"):
                row["typ"] = it["kategorie"]
            out.append(row)
        return out

    @staticmethod
    def _build_user_prompt(
        coord_data: dict[str, Any],
        mode: str,
        news_map: dict[str, list[dict[str, str]]] | None = None,
        market_intel: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, float | None]]:
        news_map = news_map or {}
        market_intel = market_intel or coord_data.get("market_intel") or {}
        positions = [
            p for p in (coord_data.get("positions") or {}).values() if p.get("aktiv")
        ]
        positions.sort(key=lambda x: -float(x.get("wert_eur") or 0))
        all_wl = coord_data.get("watchlist_slots") or []
        watchlist = [s for s in all_wl if s.get("aktiv")]
        free_wl_slots = max(0, 10 - len(watchlist))

        support_by_name: dict[str, float | None] = {}

        pos_lines = []
        for p in positions:
            tech = compute_basic_technicals(p.get("sparkline_30d") or [])
            support_by_name[p["name"]] = tech.get("tief_20")
            item: dict[str, Any] = {
                "name": p["name"],
                "symbol": p["symbol"],
                "isin": p["isin"],
                "plattform": p.get("plattform", "ING"),
                "klasse": p["anlageklasse"],
                "wert_eur": p["wert_eur"],
                "anteil_pct": p["depot_anteil_prozent"],
                "kurs_eur": p["kurs_eur"],
                "heute_pct": p["tagesaenderung_prozent"],
                "monat_pct": p.get("monatsaenderung_prozent"),
                "seit_kauf_eur": p.get("gewinn_verlust_eur"),
                "seit_kauf_pct": p.get("rendite_prozent"),
                "verkauf_gebuehr_eur": p.get("verkauf_gebuehr_eur"),
                "netto_verkauf_eur": p.get("netto_verkauf_eur"),
                "markt_status": p.get("markt_status"),
                "rsi14": tech["rsi14"],
                "ema20": tech["ema20"],
                "tief_20": tech["tief_20"],
                "hoch_20": tech["hoch_20"],
                "vola_tag_pct": tech["vola_tag_pct"],
                "status": p["kategorie"],
                "restwert": p["restwertregel"],
            }
            if p["name"] in news_map:
                item["news"] = GeminiInvestmentReviewer._compact_news(news_map[p["name"]])
            pos_lines.append(item)

        wl_lines = []
        for w in watchlist:
            tech = compute_basic_technicals(w.get("sparkline_30d") or [])
            support_by_name[w["name"]] = tech.get("tief_20")
            w_item: dict[str, Any] = {
                "slot": w["slot"],
                "name": w["name"],
                "symbol": w["symbol"],
                "isin": w["isin"],
                "kurs_eur": w["kurs_eur"],
                "heute_pct": w["tagesaenderung_prozent"],
                "monat_pct": w.get("monatsaenderung_prozent"),
                "markt_status": w.get("markt_status"),
                "rsi14": tech["rsi14"],
                "ema20": tech["ema20"],
                "tief_20": tech["tief_20"],
                "hoch_20": tech["hoch_20"],
                "vola_tag_pct": tech["vola_tag_pct"],
                "status": w["kategorie"],
            }
            if w["name"] in news_map:
                w_item["news"] = GeminiInvestmentReviewer._compact_news(news_map[w["name"]])
            wl_lines.append(w_item)

        mode_hint = (
            f"MODUS: AUSFÜHRLICHER PRÜFLAUF V16.40 (GEWINNFOKUS + AUTO-WATCHLIST, aktuell {free_wl_slots} freie Watchlist-Plätze). "
            "Nutze alle Live-/Schlusskurse, Netto-Erlöse, RSI14/EMA20/20T-Tief, Makro-Barometer, globale Börsen-News und Großaktionärs-/Krypto-Whale-Signale. "
            "Bewerte Positionen (`position_updates`) und Watchlist (`watchlist_updates`), benenne klare Kauf-/Limit-/Nachkauf-Signale (inkl. BISON BTC/ETH) "
            "und nutze `watchlist_rotations` aktiv: entferne 0–2 schwache/überflüssige Watchlist-Titel und füge 1–3 starke neue Trend-/Whale-Chancen mit gültigem Yahoo-Symbol hinzu!"
            if mode == "full"
            else f"MODUS: SCHLANKER FRÜHWARNLAUF V16.40 (aktuell {free_wl_slots} freie Watchlist-Plätze). "
            "Prüfe 1T-/1M-Bewegungen, Makro-Barometer, globale Markt-News sowie Großaktionärs-/Krypto-Whale-Signale auf konkrete Kauf-, Limit- und Verkaufssignale. "
            "Nutze `watchlist_rotations` bei Bedarf, um schwache Watchlist-Titel zu entfernen und freie Slots mit Top-Chancen aus den Tagesnews zu füllen."
        )

        snapshot: dict[str, Any] = {
            "agent_version": AGENT_VERSION,
            "zeitpunkt_utc": datetime.now(timezone.utc).isoformat(),
            "depot_summen": coord_data.get("depot", {}),
            "portfolio_limits": coord_data.get("portfolio_limits", {}),
            "freie_watchlist_slots": free_wl_slots,
            "makro_barometer": market_intel.get("makro") or {},
            "geopolitik_alarm": market_intel.get("geopolitik_alarm") or "NORMAL",
            "geopolitik_grund": market_intel.get("geopolitik_grund") or "",
            "geopolitik_eilmeldungen": GeminiInvestmentReviewer._compact_news(
                (market_intel.get("geopolitik_eilmeldungen") or [])[:6]
            ),
            "markt_news": GeminiInvestmentReviewer._compact_news(
                (market_intel.get("markt_news") or [])[:10]
            ),
            "grossaktionaere_und_whales": GeminiInvestmentReviewer._compact_news(
                (market_intel.get("grossaktionaere_whales") or [])[:10]
            ),
            "positionen": pos_lines,
            "watchlist_slots": wl_lines,
        }
        prompt = f"{mode_hint}\n\nAKTUELLE MARKTDATEN, MAKRO, GROSSAKTIONÄRE, WHALES & NEWS AUS HOME ASSISTANT:\n{json.dumps(snapshot, ensure_ascii=False)}"
        return prompt, support_by_name

    async def run_review(
        self,
        *,
        api_key: str,
        model: str,
        use_google_search: bool,
        coord_data: dict[str, Any],
        mode: str = "slim",
        news_map: dict[str, list[dict[str, str]]] | None = None,
        market_intel: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], int]:
        """Ruft die Gemini REST-API auf (inkl. Auto-Retry bei kurzzeitigen 503-Spitzen)."""
        if not api_key or not api_key.strip():
            raise ValueError("Kein Gemini API-Key konfiguriert")

        model_name = (model or DEFAULT_GEMINI_MODEL).strip()
        url = GEMINI_API_URL.format(model=model_name)
        user_prompt, support_by_name = self._build_user_prompt(
            coord_data, mode, news_map=news_map, market_intel=market_intel
        )

        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": 12288,
        }
        if any(tag in model_name for tag in ("gemini-3", "gemini-4", "helium")):
            gen_cfg["thinkingConfig"] = {
                "thinkingLevel": "low" if mode == "slim" else "medium"
            }

        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT_V1640}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        if use_google_search:
            body["tools"] = [{"google_search": {}}]
        else:
            body["generationConfig"]["responseMimeType"] = "application/json"

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key.strip(),
        }

        data: dict[str, Any] | None = None
        last_status = 0
        last_raw = ""
        for attempt in range(2):
            async with self._session.post(
                url,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=180),
            ) as resp:
                last_status = resp.status
                last_raw = await resp.text()
                if resp.status == 200:
                    data = json.loads(last_raw)
                    break
                if resp.status in (500, 502, 503, 504) and attempt == 0:
                    _LOGGER.warning(
                        "Gemini HTTP %s (vorübergehende Überlastung) – automatischer 2. Versuch in 4s …",
                        resp.status,
                    )
                    await asyncio.sleep(4)
                    continue
                short_err = last_raw[:300].replace("\n", " ")
                raise RuntimeError(f"Gemini HTTP {resp.status}: {short_err}")

        if data is None:
            short_err = last_raw[:300].replace("\n", " ")
            raise RuntimeError(f"Gemini HTTP {last_status}: {short_err}")

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini lieferte keine Kandidaten zurück")

        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        combined_text = "\n".join(
            str(p.get("text") or "")
            for p in parts
            if p.get("text") and not p.get("thought")
        )

        grounding_meta = cand.get("groundingMetadata") or {}
        chunks = grounding_meta.get("groundingChunks") or []
        sources_count = len(chunks)

        parsed = extract_json_object(combined_text)
        sanitized = sanitize_ai_result(
            parsed,
            mode=mode,
            model=model_name,
            support_by_name=support_by_name,
        )
        return sanitized, sources_count
