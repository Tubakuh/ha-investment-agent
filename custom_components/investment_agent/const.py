"""Konstanten für die Home-Assistant-Integration Investment-Agent V16.40."""

from __future__ import annotations

DOMAIN = "investment_agent"
AGENT_VERSION = "V16.40"
PLATFORMS = ["sensor", "binary_sensor"]

DATA_DIR_NAME = "investment_agent"
PORTFOLIO_FILE = "portfolio.json"
WATCHLIST_FILE = "watchlist_slots.json"
SIGNALS_FILE = "signals.json"
JOURNAL_FILE = "pruefprotokoll.csv"

CONF_SCAN_INTERVAL = "scan_interval"
CONF_WEBHOOK_ID = "webhook_id"
CONF_WEBHOOK_LOCAL_ONLY = "webhook_local_only"

# Gemini KI-Automatik & Chat-Link (v1.3.0 / v1.4.0)
CONF_GEMINI_API_KEY = "gemini_api_key"
CONF_GEMINI_MODEL = "gemini_model"
CONF_AI_SCHEDULE = "ai_schedule"
CONF_AI_GOOGLE_SEARCH = "ai_google_search"
CONF_FREE_NEWS = "ai_free_news"
CONF_CHAT_URL = "chat_url"

DEFAULT_SCAN_INTERVAL_MINUTES = 15
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 120
MAX_WATCHLIST_SLOTS = 10

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-helium",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
]

AI_SCHEDULE_MANUAL = "manual"
AI_SCHEDULE_MARKET_HOURLY = "market_hourly"
AI_SCHEDULE_EVERY_4H = "every_4h"
AI_SCHEDULE_TWICE_DAILY = "twice_daily"
AI_SCHEDULE_DAILY = "daily"

AI_SCHEDULES = [
    AI_SCHEDULE_MANUAL,
    AI_SCHEDULE_MARKET_HOURLY,
    AI_SCHEDULE_EVERY_4H,
    AI_SCHEDULE_TWICE_DAILY,
    AI_SCHEDULE_DAILY,
]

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
