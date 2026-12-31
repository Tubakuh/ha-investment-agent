"""Konstanten für die Home-Assistant-Integration Investment-Agent V16.38."""

from __future__ import annotations

DOMAIN = "investment_agent"
PLATFORMS = ["sensor", "binary_sensor"]

DATA_DIR_NAME = "investment_agent"
PORTFOLIO_FILE = "portfolio.json"
WATCHLIST_FILE = "watchlist_slots.json"
SIGNALS_FILE = "signals.json"
JOURNAL_FILE = "pruefprotokoll.csv"

CONF_SCAN_INTERVAL = "scan_interval"
CONF_WEBHOOK_ID = "webhook_id"
CONF_WEBHOOK_LOCAL_ONLY = "webhook_local_only"

DEFAULT_SCAN_INTERVAL_MINUTES = 15
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 120
MAX_WATCHLIST_SLOTS = 10

# Fallback-EZB-Referenzkurse (Stand 24.12.2026 aus Prüfprotokoll),
# werden im Betrieb live über Yahoo FX-Paare (EURxxx=X) aktualisiert.
FALLBACK_FX_RATES_PER_EUR: dict[str, float] = {
    "EUR": 1.0,
    "USD": 1.0678,
    "CAD": 1.5356,
    "AUD": 1.6437,
    "GBP": 0.8367,
    "DKK": 7.4756,
    "HKD": 8.3685,
    "CHF": 0.9350,
}

COINGECKO_ID_MAP: dict[str, str] = {
    "BTC-EUR": "bitcoin",
    "ETH-EUR": "ethereum",
    "XRP-EUR": "ripple",
    "LINK-EUR": "chainlink",
    "POL-EUR": "polygon-ecosystem-token",
    "DOGE-EUR": "dogecoin",
}

FRONTEND_CARD_URL = "/investment_agent/investment-agent-card.js"
