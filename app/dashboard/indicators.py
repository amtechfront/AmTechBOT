# ==============================================================================
# TRADER_BOT/app/dashboard/indicators.py
#
# Utilitários de indicadores técnicos extraídos do dashboard_server.py.
# Mantê-los aqui mantém o server.py enxuto e permite reuso pelo bot e testes.
# ==============================================================================

import math
from typing import Optional


# ──────────────────────────────────────────────────────────────────────────────
# RSI — Relative Strength Index
# ──────────────────────────────────────────────────────────────────────────────
def calc_rsi(closes: list[float], period: int = 14) -> Optional[float]:
    """Retorna o RSI do último candle ou None se dados insuficientes."""
    if len(closes) < period + 1:
        return None
    gains  = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag = sum(gains[-period:])  / period
    al = sum(losses[-period:]) / period
    return round(100 - 100 / (1 + ag / al), 2) if al else 100.0


# ──────────────────────────────────────────────────────────────────────────────
# EMA — Exponential Moving Average
# ──────────────────────────────────────────────────────────────────────────────
def calc_ema(closes: list[float], period: int) -> Optional[float]:
    """Retorna a EMA do último candle ou None se dados insuficientes."""
    if len(closes) < period:
        return None
    k, ema = 2 / (period + 1), closes[0]
    for c in closes[1:]:
        ema = c * k + ema * (1 - k)
    return round(ema, 4)


# ──────────────────────────────────────────────────────────────────────────────
# Bollinger Bands
# ──────────────────────────────────────────────────────────────────────────────
def calc_bollinger(
    closes: list[float], period: int = 20
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Retorna (upper, mid, lower) ou (None, None, None) se insuficiente."""
    if len(closes) < period:
        return None, None, None
    w   = closes[-period:]
    m   = sum(w) / period
    std = math.sqrt(sum((x - m) ** 2 for x in w) / period)
    return round(m + 2 * std, 4), round(m, 4), round(m - 2 * std, 4)


# ──────────────────────────────────────────────────────────────────────────────
# ATR — Average True Range
# ──────────────────────────────────────────────────────────────────────────────
def calc_atr(candles: list[dict], period: int = 14) -> Optional[float]:
    """
    Recebe lista de candles com chaves 'h', 'l', 'c'.
    Retorna ATR ou None se dados insuficientes.
    """
    if len(candles) < period + 1:
        return None
    trs = [
        max(
            candles[i]["h"] - candles[i]["l"],
            abs(candles[i]["h"] - candles[i - 1]["c"]),
            abs(candles[i]["l"] - candles[i - 1]["c"]),
        )
        for i in range(1, len(candles))
    ]
    return round(sum(trs[-period:]) / period, 4)


# ──────────────────────────────────────────────────────────────────────────────
# MACD — Moving Average Convergence Divergence
# ──────────────────────────────────────────────────────────────────────────────
def calc_macd(
    closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Retorna (macd_line, signal_line, histogram) ou (None, None, None)
    se dados insuficientes.
    """
    if len(closes) < slow + signal:
        return None, None, None

    def _ema(prices: list[float], period: int) -> float:
        k, e = 2 / (period + 1), prices[0]
        for p in prices[1:]:
            e = p * k + e * (1 - k)
        return e

    ema_fast  = [_ema(closes[: i + 1], fast) for i in range(fast - 1, len(closes))]
    ema_slow  = [_ema(closes[: i + 1], slow) for i in range(slow - 1, len(closes))]
    offset    = slow - fast
    macd_line = [f - s for f, s in zip(ema_fast[offset:], ema_slow)]
    sig_line  = [
        _ema(macd_line[: i + 1], signal) for i in range(signal - 1, len(macd_line))
    ]
    return (
        round(macd_line[-1], 4),
        round(sig_line[-1],  4),
        round(macd_line[-1] - sig_line[-1], 4),
    )


# ──────────────────────────────────────────────────────────────────────────────
# ADX — Average Directional Index
# ──────────────────────────────────────────────────────────────────────────────
def calc_adx(candles: list[dict], period: int = 14) -> Optional[float]:
    """
    Recebe lista de candles com chaves 'h', 'l', 'c'.
    Retorna o ADX do último candle ou None se dados insuficientes.

    Espelha o cálculo usado no bot (_calc_adx em bot_v6.py), mas em Python
    puro para manter o padrão deste módulo (sem dependência de pandas).
    Usa suavização Wilder (EMA com alpha=1/period) para TR, +DM e -DM.
    """
    if len(candles) < period * 2:
        return None

    highs  = [c["h"] for c in candles]
    lows   = [c["l"] for c in candles]
    closes = [c["c"] for c in candles]

    trs, plus_dms, minus_dms = [], [], []
    for i in range(1, len(candles)):
        high, low, prev_close = highs[i], lows[i], closes[i - 1]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)

        up_move   = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm  = up_move   if (up_move > down_move and up_move > 0)   else 0.0
        minus_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
        plus_dms.append(plus_dm)
        minus_dms.append(minus_dm)

    def _wilder_smooth(values: list[float], period: int) -> list[float]:
        """EMA de Wilder: alpha = 1/period, seed = média simples dos primeiros 'period'."""
        if len(values) < period:
            return []
        smoothed = [sum(values[:period]) / period]
        for v in values[period:]:
            smoothed.append((smoothed[-1] * (period - 1) + v) / period)
        return smoothed

    atr_s      = _wilder_smooth(trs,       period)
    plus_di_s  = _wilder_smooth(plus_dms,  period)
    minus_di_s = _wilder_smooth(minus_dms, period)

    if not atr_s or not plus_di_s or not minus_di_s:
        return None

    n = min(len(atr_s), len(plus_di_s), len(minus_di_s))
    atr_s, plus_di_s, minus_di_s = atr_s[-n:], plus_di_s[-n:], minus_di_s[-n:]

    dx_values = []
    for atr_v, pdm_v, mdm_v in zip(atr_s, plus_di_s, minus_di_s):
        if atr_v == 0:
            dx_values.append(0.0)
            continue
        pdi = 100 * pdm_v / atr_v
        mdi = 100 * mdm_v / atr_v
        denom = pdi + mdi
        dx = 100 * abs(pdi - mdi) / denom if denom > 0 else 0.0
        dx_values.append(dx)

    adx_s = _wilder_smooth(dx_values, period)
    if not adx_s:
        return None

    return round(adx_s[-1], 2)


# ──────────────────────────────────────────────────────────────────────────────
# Score de Reversão (lógica do bot de reversão)
# ──────────────────────────────────────────────────────────────────────────────
def calc_score_reversal(candles: list[dict]) -> tuple[int, list[tuple[str, bool]]]:
    """
    Pontua de 0–5 a probabilidade de reversão de alta.
    Retorna (score, [(label, passou), ...]).
    """
    if len(candles) < 22:
        return 0, []

    closes  = [c["c"] for c in candles]
    opens   = [c["o"] for c in candles]
    volumes = [c["v"] for c in candles]

    rsi_prev        = calc_rsi(closes[:-1], 14)
    rsi_now         = calc_rsi(closes,      14)
    _, _, bb_lower  = calc_bollinger(closes, 20)
    ema20           = calc_ema(closes, 20)
    price           = closes[-1]
    vol_avg         = sum(volumes[-20:]) / min(20, len(volumes))

    score, reasons = 0, []
    

    # 1. RSI sobrevendido ou saindo de sobrevenda
    rsi_ok = bool(
        (rsi_now and rsi_now < 42)
        or (rsi_prev and rsi_now and rsi_prev < 38 and rsi_now > 42)
    )
    if rsi_ok:
        score += 1
    reasons.append(("RSI < 42 / saindo sobrevenda", rsi_ok))

    # 2. Preço na banda inferior de Bollinger
    bb_ok = bool(bb_lower and price <= bb_lower * 1.005)
    if bb_ok:
        score += 1
    reasons.append(("Preço na BB inferior", bb_ok))

    # 3. Preço próximo ou abaixo da EMA20
    ema_ok = bool(ema20 and price <= ema20 * 1.01)
    if ema_ok:
        score += 1
    reasons.append(("Próximo da EMA20", ema_ok))

    # 4. Candle de alta (fechamento > abertura)
    candle_ok = closes[-1] > opens[-1]
    if candle_ok:
        score += 1
    reasons.append(("Candle de reversão", candle_ok))

    # 5. Volume baixo (capitulação)
    vol_ok = volumes[-1] < vol_avg * 1.2
    if vol_ok:
        score += 1
    reasons.append(("Volume baixo (capitulação)", vol_ok))

    return score * 20, reasons 
