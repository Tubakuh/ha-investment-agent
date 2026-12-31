"""Lokale Datenhaltung in /config/investment_agent/ (ersetzt Google Drive).

Speichert atomar:
- portfolio.json (Bestände inkl. Stückzahl, Einstand, V16.38-Status, aktiv/verkauft)
- watchlist_slots.json (10 rotierende Beobachtungs-Slots)
- signals.json (aktuelle V16.38-Kauf-/Verkaufsempfehlungen & Schlussübersicht)
- pruefprotokoll.csv (lokales Journal nach bisherigem Schema)
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
from typing import Any

from .const import (
    DATA_DIR_NAME,
    JOURNAL_FILE,
    MAX_WATCHLIST_SLOTS,
    PORTFOLIO_FILE,
    SIGNALS_FILE,
    WATCHLIST_FILE,
)


def slugify_key(text: str) -> str:
    """Erzeugt einen stabilen Home-Assistant-kompatiblen Slug."""
    cleaned = text.lower().strip()
    replacements = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}
    for old, new in replacements.items():
        cleaned = cleaned.replace(old, new)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned or "position"


class LocalInvestmentStorage:
    """Verwaltet die lokalen JSON-/CSV-Dateien im Home-Assistant-Config-Ordner."""

    def __init__(self, config_dir: Path, seed_dir: Path) -> None:
        self.base_dir = config_dir / DATA_DIR_NAME
        self.seed_dir = seed_dir
        self.portfolio_path = self.base_dir / PORTFOLIO_FILE
        self.watchlist_path = self.base_dir / WATCHLIST_FILE
        self.signals_path = self.base_dir / SIGNALS_FILE
        self.journal_path = self.base_dir / JOURNAL_FILE

    def ensure_initialized(self) -> None:
        """Legt /config/investment_agent/ an und kopiert Vorlagen falls noch nicht vorhanden."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        for fname in (PORTFOLIO_FILE, WATCHLIST_FILE, SIGNALS_FILE, JOURNAL_FILE):
            target = self.base_dir / fname
            seed = self.seed_dir / fname
            if not target.exists() and seed.exists():
                shutil.copy2(seed, target)

        if not self.portfolio_path.exists():
            self._write_json(self.portfolio_path, {"version": "1.0", "positionen": []})
        if not self.watchlist_path.exists():
            slots = [
                {"slot": i, "aktiv": False, "name": "", "symbol": "", "isin": ""}
                for i in range(1, MAX_WATCHLIST_SLOTS + 1)
            ]
            self._write_json(self.watchlist_path, {"max_slots": MAX_WATCHLIST_SLOTS, "slots": slots})
        if not self.signals_path.exists():
            self._write_json(
                self.signals_path,
                {
                    "agent_version": "V16.38",
                    "run_id": "INIT",
                    "notify_required": False,
                    "verkaufen": [],
                    "kaufen": [],
                    "schlussuebersicht": {
                        "verkaufen_text": "Keine freigegebene Verkaufsorder.",
                        "kaufen_text": "Keine freigegebene Kauforder.",
                    },
                },
            )

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def load_portfolio(self) -> dict[str, Any]:
        self.ensure_initialized()
        return self._read_json(self.portfolio_path)

    def load_watchlist(self) -> dict[str, Any]:
        self.ensure_initialized()
        return self._read_json(self.watchlist_path)

    def load_signals(self) -> dict[str, Any]:
        self.ensure_initialized()
        return self._read_json(self.signals_path)

    def upsert_position(
        self,
        *,
        name: str,
        menge: float,
        symbol: str | None = None,
        isin: str | None = None,
        plattform: str = "ING",
        anlageklasse: str = "Aktie",
        einstand_eur: float | None = None,
        kategorie: str | None = None,
        aktion_label: str | None = None,
        restwertregel: bool | None = None,
        begruendung: str | None = None,
    ) -> dict[str, Any]:
        """Legt eine Position an, aktualisiert sie oder blendet sie bei menge <= 0 aus."""
        data = self.load_portfolio()
        positions: list[dict[str, Any]] = data.setdefault("positionen", [])
        slug = slugify_key(name)

        existing = next(
            (p for p in positions if p.get("slug") == slug or p.get("name", "").lower() == name.lower()),
            None,
        )
        now_iso = datetime.now(timezone.utc).isoformat()

        if existing is None:
            existing = {
                "slug": slug,
                "name": name,
                "symbol": (symbol or "").strip(),
                "isin": (isin or ("ISIN nicht bestätigt" if anlageklasse != "Krypto" else name)).strip(),
                "plattform": plattform,
                "anlageklasse": anlageklasse,
                "menge": float(menge),
                "aktiv": float(menge) > 0,
                "einstand_eur": einstand_eur,
                "kategorie": kategorie or "HALTEN",
                "aktion_label": aktion_label or "Halten",
                "restwertregel": bool(restwertregel) if restwertregel is not None else False,
                "begruendung": begruendung or "Manuell in Home Assistant erfasst.",
                "aktualisiert_am": now_iso,
            }
            positions.append(existing)
        else:
            existing["menge"] = float(menge)
            existing["aktiv"] = float(menge) > 0
            if symbol is not None and symbol.strip():
                existing["symbol"] = symbol.strip()
            if isin is not None and isin.strip():
                existing["isin"] = isin.strip()
            if plattform:
                existing["plattform"] = plattform
            if anlageklasse:
                existing["anlageklasse"] = anlageklasse
            if einstand_eur is not None:
                existing["einstand_eur"] = float(einstand_eur)
            if kategorie is not None:
                existing["kategorie"] = kategorie
            if aktion_label is not None:
                existing["aktion_label"] = aktion_label
            if restwertregel is not None:
                existing["restwertregel"] = bool(restwertregel)
            if begruendung is not None:
                existing["begruendung"] = begruendung
            existing["aktualisiert_am"] = now_iso

        data["aktualisiert_am"] = now_iso
        self._write_json(self.portfolio_path, data)
        self.append_journal(
            status="BESTAND_UPDATE_HA",
            aktien_info=f"{name}: Menge={menge} (aktiv={existing['aktiv']})",
            quelle="Home Assistant Service set_position",
        )
        return existing

    def set_watchlist_slot(
        self,
        *,
        slot: int,
        name: str = "",
        symbol: str = "",
        isin: str = "ISIN nicht bestätigt",
        kategorie: str = "BEOBACHTEN",
        begruendung: str = "",
        bedingung: str = "",
    ) -> dict[str, Any]:
        """Belegt oder leert einen der 10 rotierenden Watchlist-Slots."""
        if not 1 <= slot <= MAX_WATCHLIST_SLOTS:
            raise ValueError(f"Slot muss zwischen 1 und {MAX_WATCHLIST_SLOTS} liegen.")

        data = self.load_watchlist()
        slots: list[dict[str, Any]] = data.setdefault("slots", [])
        while len(slots) < MAX_WATCHLIST_SLOTS:
            slots.append({"slot": len(slots) + 1, "aktiv": False, "name": "", "symbol": "", "isin": ""})

        aktiv = bool(name.strip() and symbol.strip())
        now_iso = datetime.now(timezone.utc).isoformat()
        entry = {
            "slot": slot,
            "aktiv": aktiv,
            "slug": slugify_key(name) if aktiv else "",
            "name": name.strip(),
            "symbol": symbol.strip(),
            "isin": isin.strip() if isin.strip() else "ISIN nicht bestätigt",
            "kategorie": kategorie if aktiv else "FREI",
            "begruendung": begruendung.strip(),
            "bedingung": bedingung.strip(),
            "aktualisiert_am": now_iso,
        }
        slots[slot - 1] = entry
        data["aktualisiert_am"] = now_iso
        self._write_json(self.watchlist_path, data)
        self.append_journal(
            status="WATCHLIST_SLOT_UPDATE",
            screening=f"Slot {slot}: {entry['name'] or 'GELEERT'} ({entry['symbol'] or '-'})",
            quelle="Home Assistant Service set_watchlist_slot",
        )
        return entry

    def record_realized_trade(
        self,
        *,
        name: str,
        plattform: str = "ING",
        anlageklasse: str = "Aktie",
        menge: float | None = None,
        verkauf_datum: str | None = None,
        einstand_eur: float | None = None,
        erloes_eur: float | None = None,
        gebuehren_eur: float = 0.0,
        gewinn_verlust_eur: float | None = None,
        notiz: str = "",
    ) -> dict[str, Any]:
        """Speichert realisierten Gewinn/Verlust eines Verkaufs für die Gesamtbilanz."""
        data = self.load_portfolio()
        trades: list[dict[str, Any]] = data.setdefault("realisierte_trades", [])
        now_iso = datetime.now(timezone.utc).isoformat()
        datum = (verkauf_datum or now_iso[:10]).strip()

        gv = gewinn_verlust_eur
        if gv is None and isinstance(erloes_eur, (int, float)) and isinstance(einstand_eur, (int, float)):
            gv = round(float(erloes_eur) - float(einstand_eur) - float(gebuehren_eur or 0.0), 2)
        if gv is None:
            raise ValueError("Entweder gewinn_verlust_eur oder einstand_eur + erloes_eur angeben.")

        entry = {
            "id": f"TR-{slugify_key(name)}-{datum}-{len(trades) + 1}",
            "name": name.strip(),
            "plattform": plattform,
            "anlageklasse": anlageklasse,
            "menge": float(menge) if menge is not None else None,
            "verkauf_datum": datum,
            "einstand_eur": round(float(einstand_eur), 2) if einstand_eur is not None else None,
            "erloes_eur": round(float(erloes_eur), 2) if erloes_eur is not None else None,
            "gebuehren_eur": round(float(gebuehren_eur or 0.0), 2),
            "gewinn_verlust_eur": round(float(gv), 2),
            "notiz": (notiz or "").strip(),
            "erfasst_am": now_iso,
        }
        trades.append(entry)
        data["aktualisiert_am"] = now_iso
        self._write_json(self.portfolio_path, data)
        self.append_journal(
            status="REALISIERTER_TRADE",
            aktien_info=f"{entry['name']}: realisiert {entry['gewinn_verlust_eur']:+.2f} EUR ({datum})",
            quelle="Home Assistant Service record_realized_trade",
        )
        return entry

    def update_signals(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Speichert neue V16.40-Signale (Gemini / Webhook) und synchronisiert Status."""
        current = self.load_signals()
        merged = {**current, **payload}
        merged["empfangen_am"] = datetime.now(timezone.utc).isoformat()
        self._write_json(self.signals_path, merged)

        # Falls im Signal-Payload Status-Updates für Einzelpositionen mitgeschickt wurden,
        # diese ebenfalls lokal in portfolio.json spiegeln
        status_updates: dict[str, dict[str, Any]] = payload.get("position_updates") or {}
        if status_updates:
            portfolio = self.load_portfolio()
            for pos in portfolio.get("positionen", []):
                upd = status_updates.get(pos.get("name")) or status_updates.get(pos.get("slug"))
                if upd:
                    for key in (
                        "kategorie",
                        "handlung",
                        "aktion_label",
                        "begruendung",
                        "koenigs_score",
                        "kernscore_80",
                        "kernscore_100",
                        "datenabdeckung_prozent",
                        "smart_money_hinweis",
                        "restwertregel",
                        "wichtigkeit_prozent",
                    ):
                        if key in upd:
                            pos[key] = upd[key]
            self._write_json(self.portfolio_path, portfolio)

        # Falls Watchlist-Updates mitgeschickt wurden, diese lokal in watchlist_slots.json spiegeln
        wl_updates: dict[str, dict[str, Any]] = payload.get("watchlist_updates") or {}
        if wl_updates:
            wl = self.load_watchlist()
            for slot in wl.get("slots", []):
                upd = wl_updates.get(slot.get("name")) or wl_updates.get(slot.get("slug"))
                if upd:
                    for key in (
                        "kategorie",
                        "handlung",
                        "strategie",
                        "wichtigkeit_prozent",
                        "koenigs_score",
                        "kernscore_80",
                        "kernscore_100",
                        "datenabdeckung_prozent",
                        "smart_money_hinweis",
                        "einstieg_eur",
                        "stop_eur",
                        "ziel_konservativ_eur",
                        "ziel_realistisch_eur",
                        "ziel_optimistisch_eur",
                        "crv_konservativ",
                        "crv_realistisch",
                        "crv_optimistisch",
                        "sizing",
                        "gueltig_bis",
                        "begruendung",
                        "bedingung",
                    ):
                        if key in upd:
                            slot[key] = upd[key]
            self._write_json(self.watchlist_path, wl)

        vk_names = [str(x.get("name")) for x in (merged.get("verkaufen") or []) if isinstance(x, dict)]
        kf_names = [str(x.get("name")) for x in (merged.get("kaufen") or []) if isinstance(x, dict)]
        self.append_journal(
            status=f"SIGNALS_UPDATE {merged.get('agent_version', 'V16.40')} {merged.get('run_id', '')}",
            orders=f"Verkaufen={vk_names or 0}, Kaufen={kf_names or 0}",
            screening=str(merged.get("run_summary") or "")[:180],
            quelle=f"Gemini / Webhook ({merged.get('model', 'update_signals')})",
        )
        return merged

    def import_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        """Importiert private JSON-Blöcke (portfolio, watchlist, signals) lokal in /config/investment_agent/."""
        self.ensure_initialized()
        imported: list[str] = []
        if isinstance(bundle.get("portfolio"), dict) and isinstance(
            bundle["portfolio"].get("positionen"), list
        ):
            self._write_json(self.portfolio_path, bundle["portfolio"])
            imported.append(f"portfolio ({len(bundle['portfolio']['positionen'])} Positionen)")
        if isinstance(bundle.get("watchlist"), dict) and isinstance(
            bundle["watchlist"].get("slots"), list
        ):
            self._write_json(self.watchlist_path, bundle["watchlist"])
            imported.append(f"watchlist ({len(bundle['watchlist']['slots'])} Slots)")
        if isinstance(bundle.get("signals"), dict):
            self._write_json(self.signals_path, bundle["signals"])
            imported.append("signals")

        if imported:
            self.append_journal(
                status="PRIVATER_IMPORT_HA",
                aktien_info=", ".join(imported),
                quelle="Authentifizierte HA-API /api/investment_agent/import",
            )
        return {"imported": imported}

    def append_journal(
        self,
        *,
        status: str,
        aktien_info: str = "",
        krypto_info: str = "",
        orders: str = "",
        screening: str = "",
        quelle: str = "Home Assistant",
        fehler: str = "",
    ) -> None:
        """Schreibt kompakten Eintrag ins lokale pruefprotokoll.csv (altes Schema bleibt erhalten)."""
        file_exists = self.journal_path.exists() and self.journal_path.stat().st_size > 0
        with self.journal_path.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh, delimiter=";")
            if not file_exists:
                writer.writerow(
                    [
                        "Zeitpunkt",
                        "Status",
                        "Aktien_verifiziert",
                        "Krypto_verifiziert",
                        "Orders_geprueft",
                        "Screening",
                        "Quelle",
                        "Fehler",
                    ]
                )
            writer.writerow(
                [
                    datetime.now(timezone.utc).isoformat(),
                    status,
                    aktien_info,
                    krypto_info,
                    orders,
                    screening,
                    quelle,
                    fehler,
                ]
            )
