"""Eingebaute Gemini-KI-Engine für automatische & manuelle V16.38-Prüfläufe in Home Assistant.

Verwendet ausschließlich `aiohttp` (keine externen Python-Pakete nötig).
Der Gemini API-Key wird sicher über den `x-goog-api-key`-Header übergeben und
niemals in Logs oder URLs geschrieben.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import re
from typing import Any

import aiohttp

from .const import DEFAULT_GEMINI_MODEL
from .technicals import compute_basic_technicals

_LOGGER = logging.getLogger(__name__)

GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

VALID_POS_CATEGORIES = {
    "VERKAUFEN",
    "KAUFEN",
    "VERKAUF_PRUEFEN",
    "RISIKO_HALTEN",
    "RESTWERT_HALTEN",
    "HALTEN",
}
VALID_WL_CATEGORIES = {"KAUFEN", "KAUF_PRUEFEN", "BEOBACHTEN"}

SYSTEM_PROMPT_V1638 = """Du bist der Investment-Agent V16.38 (Sprache: Deutsch, sachlich, präzise).
Verbindliche Fachregeln:
1. EINZELVERKAUFSPRÜFUNG VOR NEUKÄUFEN: Prüfe zuerst alle Bestände auf strukturelle Risiken (Insolvenz, Verwässerung, Bilanz-/Finanzierungsprobleme, Klumpenrisiko > 10 %, Technikverdrängung) vs. bloße vorübergehende Schwäche.
2. RESTWERTREGEL: Keine pauschale Verkaufsempfehlung allein wegen historischer Verluste. Bei sehr kleinem Restwert, begrenztem absolutem Portfoliorisiko und unverhältnismäßigen Verkaufsgebühren ist bewusstes spekulatives Halten (RESTWERT_HALTEN) zulässig, aber KEIN blindes Nachkaufen.
3. KÖNIGSANALYSE-QUALITÄT (nur Aktien, 0–100, ab 70 Qualitätsaktie): Bewerte Geschäftsmodell, Nachfrage, Burggraben, Branche, Führung, Margen, Wachstum, Reinvestition, Cashflow und Eigenkapital; bei fehlenden Daten kein erfundener Score (null setzen). Für ETFs und Krypto keinen Aktien-Score erzwingen (null).
4. STRENGE ORDER-DISZIPLIN: Keine automatischen Orders, keine Kaufkraftprüfung, keine erfundenen Kurse/ISINs. Setze Einträge in `verkaufen` oder `kaufen` NUR wenn die Indizien und Risikogates außergewöhnlich klar belegt sind; im Zweifel IMMER `VERKAUF_PRUEFEN` oder `KAUF_PRUEFEN`.
5. WICHTIGKEIT IN PROZENT (1–100): Vergib für jede relevante Position und jeden Watchlist-Kandidaten eine nachvollziehbare `wichtigkeit_prozent`:
   - 90–100: akute, dringende Verkaufs-/Kaufempfehlung
   - 70–89: hohe Prüf-Priorität (z. B. Klumpenrisiko > 10 %, Finanzierung/Verwässerung, starkes Rebound-Setup)
   - 45–69: mittlere Prüf-Priorität / Restwert-Check / Risikobeobachtung
   - 10–44: ruhiges Halten / Beobachtung
6. RUHE-REGEL: `notify_required` NUR auf `true` setzen, wenn eine materiell NEUE kritische Warnung oder eine freigegebene Order vorliegt – bei ruhiger Lage `false`.

ANTWORTE AUSSCHLIESSLICH mit genau einem gültigen JSON-Objekt (eingeschlossen in ```json ... ```), ohne sonstigen Fließtext davor oder danach. Schema:
{
  "run_summary": "Kurze 1-2 Satz Zusammenfassung der wichtigsten Erkenntnisse heute",
  "notify_required": false,
  "verkaufen": [
    {"name": "...", "isin": "...", "menge": 0, "limit_eur": 0.0, "wichtigkeit_prozent": 95, "begruendung": "..."}
  ],
  "kaufen": [
    {"name": "...", "isin": "...", "menge": 0, "limit_eur": 0.0, "wichtigkeit_prozent": 90, "begruendung": "..."}
  ],
  "schlussuebersicht": {
    "verkaufen_text": "...",
    "kaufen_text": "...",
    "naechster_schritt": "..."
  },
  "position_updates": {
    "<exakter Positionsname>": {
      "kategorie": "VERKAUF_PRUEFEN | RISIKO_HALTEN | RESTWERT_HALTEN | HALTEN",
      "aktion_label": "z. B. Teilverkauf prüfen / Halten / Restwert prüfen",
      "wichtigkeit_prozent": 78,
      "koenigs_score": 74,
      "begruendung": "Knappe faktenbasierte Begründung (max. 180 Zeichen)"
    }
  },
  "watchlist_updates": {
    "<exakter Watchlist-Name>": {
      "kategorie": "KAUF_PRUEFEN | BEOBACHTEN",
      "wichtigkeit_prozent": 72,
      "begruendung": "Knappe Begründung (max. 160 Zeichen)",
      "bedingung": "Konkrete Einstiegsbedingung (max. 120 Zeichen)"
    }
  }
}
"""


def extract_json_object(text: str) -> dict[str, Any]:
    """Extrahiert robust ein JSON-Objekt aus Gemini-Antworten (auch mit Markdown-Fences)."""
    if not text or not text.strip():
        raise ValueError("Leere Antwort von Gemini")

    # 1. Bevorzugt ```json ... ``` Block
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    for block in fenced:
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    # 2. Direktes JSON
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj

    # 3. Erstes äußeres {...} per Klammerzählung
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
                candidate = text[start : idx + 1]
                obj = json.loads(candidate)
                if isinstance(obj, dict):
                    return obj
                break

    raise ValueError("JSON in Gemini-Antwort konnte nicht geparst werden")


def sanitize_ai_result(raw: dict[str, Any], mode: str, model: str) -> dict[str, Any]:
    """Validiert und normiert das Gemini-Ergebnis vor dem Speichern in Home Assistant."""
    now_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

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
        if upd.get("aktion_label"):
            entry["aktion_label"] = str(upd["aktion_label"])[:60]
        if upd.get("wichtigkeit_prozent") is not None:
            entry["wichtigkeit_prozent"] = _clamp_pct(upd["wichtigkeit_prozent"], 50)
        if upd.get("koenigs_score") is not None:
            try:
                score = int(round(float(upd["koenigs_score"])))
                if 0 <= score <= 100:
                    entry["koenigs_score"] = score
            except (TypeError, ValueError):
                pass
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
        if upd.get("wichtigkeit_prozent") is not None:
            entry["wichtigkeit_prozent"] = _clamp_pct(upd["wichtigkeit_prozent"], 50)
        if upd.get("begruendung"):
            entry["begruendung"] = str(upd["begruendung"])[:220]
        if upd.get("bedingung"):
            entry["bedingung"] = str(upd["bedingung"])[:160]
        if entry:
            clean_wl_updates[str(name)] = entry

    verkaufen = [x for x in (raw.get("verkaufen") or []) if isinstance(x, dict) and x.get("name")]
    kaufen = [x for x in (raw.get("kaufen") or []) if isinstance(x, dict) and x.get("name")]
    schluss = raw.get("schlussuebersicht") if isinstance(raw.get("schlussuebersicht"), dict) else {}

    return {
        "agent_version": "V16.38",
        "run_id": f"GEMINI-{mode.upper()}-{now_tag}",
        "model": model,
        "run_summary": str(raw.get("run_summary") or "Gemini-Prüflauf abgeschlossen.")[:320],
        "notify_required": bool(raw.get("notify_required", False))
        or len(verkaufen) > 0
        or len(kaufen) > 0,
        "verkaufen": verkaufen,
        "kaufen": kaufen,
        "schlussuebersicht": {
            "verkaufen_text": str(
                schluss.get("verkaufen_text") or "Keine freigegebene Verkaufsorder."
            )[:220],
            "kaufen_text": str(
                schluss.get("kaufen_text") or "Keine freigegebene Kauforder."
            )[:220],
            "naechster_schritt": str(
                schluss.get("naechster_schritt") or "Weiter beobachten."
            )[:220],
        },
        "position_updates": clean_pos_updates,
        "watchlist_updates": clean_wl_updates,
    }


class GeminiInvestmentReviewer:
    """Führt schlanke (V16.37) und ausführliche (V16.38) Prüfläufe über die Gemini REST-API aus."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    @staticmethod
    def _build_user_prompt(
        coord_data: dict[str, Any],
        mode: str,
        news_map: dict[str, list[dict[str, str]]] | None = None,
    ) -> str:
        news_map = news_map or {}
        positions = [
            p for p in (coord_data.get("positions") or {}).values() if p.get("aktiv")
        ]
        positions.sort(key=lambda x: -float(x.get("wert_eur") or 0))
        watchlist = [
            s for s in (coord_data.get("watchlist_slots") or []) if s.get("aktiv")
        ]

        pos_lines = []
        for p in positions:
            tech = compute_basic_technicals(p.get("sparkline_30d") or [])
            item: dict[str, Any] = {
                "name": p["name"],
                "symbol": p["symbol"],
                "isin": p["isin"],
                "klasse": p["anlageklasse"],
                "wert_eur": p["wert_eur"],
                "anteil_pct": p["depot_anteil_prozent"],
                "kurs_eur": p["kurs_eur"],
                "heute_pct": p["tagesaenderung_prozent"],
                "rsi14": tech["rsi14"],
                "ema20": tech["ema20"],
                "status": p["kategorie"],
                "restwert": p["restwertregel"],
            }
            if p["name"] in news_map:
                item["news"] = news_map[p["name"]]
            pos_lines.append(item)

        wl_lines = []
        for w in watchlist:
            tech = compute_basic_technicals(w.get("sparkline_30d") or [])
            w_item: dict[str, Any] = {
                "slot": w["slot"],
                "name": w["name"],
                "symbol": w["symbol"],
                "isin": w["isin"],
                "kurs_eur": w["kurs_eur"],
                "heute_pct": w["tagesaenderung_prozent"],
                "rsi14": tech["rsi14"],
                "ema20": tech["ema20"],
                "status": w["kategorie"],
            }
            if w["name"] in news_map:
                w_item["news"] = news_map[w["name"]]
            wl_lines.append(w_item)

        mode_hint = (
            "MODUS: AUSFÜHRLICHER PRÜFLAUF V16.38. Nutze die mitgelieferten Live-Kurse, "
            "RSI14/EMA20 und aktuellen News-Schlagzeilen. Gib in `position_updates` mindestens alle "
            "Verkauf-prüfen-, Risiko-/Restwert- sowie auffälligen Titel (max. 16 wichtigste Einträge, "
            "unauffällige Haltepositionen kompakt belassen) mit aktueller `wichtigkeit_prozent` (1–100) "
            "und Königsanalyse-Score (nur Aktien) zurück, sowie alle aktiven Watchlist-Slots in `watchlist_updates`."
            if mode == "full"
            else "MODUS: SCHLANKER FRÜHWARNLAUF V16.37. Prüfe Live-Kurse, Tagesbewegungen und die "
            "mitgelieferten aktuellen News auf neue Risiken, Finanzierungs-/Insolvenzwarnungen oder "
            "starke Rebound-Signale. Aktualisiere in `position_updates` / `watchlist_updates` vor allem "
            "priorisierte oder neu geänderte Titel."
        )

        snapshot = {
            "zeitpunkt_utc": datetime.now(timezone.utc).isoformat(),
            "depot_summen": coord_data.get("depot", {}),
            "positionen": pos_lines,
            "watchlist_slots": wl_lines,
        }
        return f"{mode_hint}\n\nAKTUELLE LIVE-DATEN & NEWS AUS HOME ASSISTANT:\n{json.dumps(snapshot, ensure_ascii=False)}"

    async def run_review(
        self,
        *,
        api_key: str,
        model: str,
        use_google_search: bool,
        coord_data: dict[str, Any],
        mode: str = "slim",
        news_map: dict[str, list[dict[str, str]]] | None = None,
    ) -> tuple[dict[str, Any], int]:
        """Ruft die Gemini REST-API auf und liefert (sanitized_payload, grounding_sources_count)."""
        if not api_key or not api_key.strip():
            raise ValueError("Kein Gemini API-Key konfiguriert")

        model_name = (model or DEFAULT_GEMINI_MODEL).strip()
        url = GEMINI_API_URL.format(model=model_name)
        user_prompt = self._build_user_prompt(coord_data, mode, news_map=news_map)

        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": 12288,
        }
        # Bei Gemini 3.8 / 4 / Helium Denkaufwand sinnvoll begrenzen, damit kein Timeout entsteht
        if any(tag in model_name for tag in ("gemini-3", "gemini-4", "helium")):
            gen_cfg["thinkingConfig"] = {
                "thinkingLevel": "low" if mode == "slim" else "medium"
            }

        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT_V1638}]},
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

        async with self._session.post(
            url,
            json=body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=180),
        ) as resp:
            raw_text = await resp.text()
            if resp.status != 200:
                short_err = raw_text[:300].replace("\n", " ")
                raise RuntimeError(f"Gemini HTTP {resp.status}: {short_err}")
            data = json.loads(raw_text)

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini lieferte keine Kandidaten zurück")

        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        # Nur echte Antwort-Parts (keine thought-Parts) zusammenführen
        combined_text = "\n".join(
            str(p.get("text") or "")
            for p in parts
            if p.get("text") and not p.get("thought")
        )

        grounding_meta = cand.get("groundingMetadata") or {}
        chunks = grounding_meta.get("groundingChunks") or []
        sources_count = len(chunks)

        parsed = extract_json_object(combined_text)
        sanitized = sanitize_ai_result(parsed, mode=mode, model=model_name)
        return sanitized, sources_count
