"""Unabhängige Berechnung einfacher technischer Indikatoren (RSI-14, EMA20, 20T-Spanne)."""

from __future__ import annotations


def compute_basic_technicals(series: list[float]) -> dict[str, float | int | None]:
    """Berechnet einfache technische Kennzahlen aus einer EUR-Kursreihe (keine Anlageberatung)."""
    vals = [float(v) for v in series if isinstance(v, (int, float)) and v > 0]
    n = len(vals)
    if n == 0:
        return {"punkte": 0, "ema20": None, "rsi14": None, "tief_20": None, "hoch_20": None}

    window_20 = vals[-20:]
    tief_20 = round(min(window_20), 4)
    hoch_20 = round(max(window_20), 4)

    ema20: float | None = None
    if n >= 20:
        k = 2.0 / (20 + 1)
        ema = sum(vals[:20]) / 20.0
        for price in vals[20:]:
            ema = price * k + ema * (1.0 - k)
        ema20 = round(ema, 4)

    rsi14: float | None = None
    if n >= 15:
        deltas = [vals[i] - vals[i - 1] for i in range(1, n)]
        gains = [max(d, 0.0) for d in deltas]
        losses = [max(-d, 0.0) for d in deltas]
        avg_gain = sum(gains[:14]) / 14.0
        avg_loss = sum(losses[:14]) / 14.0
        for g, l in zip(gains[14:], losses[14:]):
            avg_gain = (avg_gain * 13.0 + g) / 14.0
            avg_loss = (avg_loss * 13.0 + l) / 14.0
        if avg_loss == 0:
            rsi14 = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi14 = round(100.0 - (100.0 / (1.0 + rs)), 2)

    vola_tag_pct: float | None = None
    if n >= 5:
        pct_moves = [
            abs((vals[i] - vals[i - 1]) / vals[i - 1]) * 100.0
            for i in range(max(1, n - 14), n)
            if vals[i - 1] > 0
        ]
        if pct_moves:
            vola_tag_pct = round(sum(pct_moves) / len(pct_moves), 2)

    return {
        "punkte": n,
        "ema20": ema20,
        "rsi14": rsi14,
        "tief_20": tief_20,
        "hoch_20": hoch_20,
        "vola_tag_pct": vola_tag_pct,
    }
