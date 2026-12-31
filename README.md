# Investment-Agent V16.38 für Home Assistant

Lokales Depot-, Watchlist- (10 rotierende Slots) und Signal-Tracking direkt in Home Assistant – ohne Cloud-Datenbank, ohne Google Drive und ohne kostenpflichtige API-Keys.

## Funktionen
- **Lokale Speicherung:** Portfolio, 10 Watchlist-Slots, Signale und Journal liegen ausschließlich privat in `/config/investment_agent/`.
- **Live-Kurse & Recorder-Verläufe:** Automatisches Abrufen von Aktien-, ETF- und Krypto-Kursen (Yahoo Finance + CoinGecko Fallback) mit automatischer EUR-Umrechnung und Langzeitstatistiken (`state_class: measurement`).
- **Automatisches Ausblenden verkaufter Positionen:** Sobald eine Position per Dienst `investment_agent.set_position` auf `menge: 0` gesetzt wird, verschwindet sie automatisch aus dem Dashboard.
- **10 rotierende Watchlist-Slots:** Jeder Kandidat schreibt eine eigene saubere Kurs-Entität (`sensor.inv_watch_<titel>`), damit sich Historien beim Slot-Wechsel nicht vermischen.
- **KI-Schnittstelle (Nabu Casa / HTTPS):**
  - `GET /api/investment_agent/ai_snapshot` (geschützt mit HA Bearer Token) – liest Depot, 10 Watchlist-Slots, Recorder-Verläufe & RSI-14/EMA20.
  - `POST /api/investment_agent/import` (geschützt mit HA Bearer Token) – privater Erstimport oder Update von Portfolio/Watchlist.
  - `POST /api/webhook/<deine_webhook_id>` – empfängt neue Kauf-/Verkaufsempfehlungen.
- **Integrierte Dashboard-Karte:** `/investment_agent/investment-agent-card.js` (ohne zusätzliche HACS-Frontend-Karten nutzbar).

## Installation über HACS
1. **HACS → Integrationen → oben rechts 3 Punkte → Benutzerdefinierte Repositories**
2. URL dieses Repositories einfügen, Kategorie **Integration** wählen → **Hinzufügen**
3. **Investment-Agent V16.38** herunterladen & **Home Assistant neu starten**
4. **Einstellungen → Geräte & Dienste → + Integration hinzufügen → Investment-Agent V16.38**
5. Ressource anlegen (**Einstellungen → Dashboards → 3 Punkte → Ressourcen**):
   - URL: `/investment_agent/investment-agent-card.js`
   - Typ: **JavaScript-Modul**
