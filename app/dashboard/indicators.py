# ==============================================================================
# TRADER_BOT/app/dashboard/indicators.py
#
# RSI, EMA, Bollinger, ATR, MACD e ADX foram removidos daqui e unificados em
# app/indicators.py — antes existiam duas implementações independentes (esta,
# em Python puro; e outra em bot_v6.py, baseada em pandas) que DIVERGIAM de
# verdade (RSI: SMA vs Wilder EMA; ATR: SMA vs EMA; ADX: seed Wilder vs EMA
# pura; Bollinger: desvio padrão populacional vs amostral). O bot é a fonte
# da verdade — código de decisão real, não o de exibição — então a unificação
# usou as fórmulas dele. Ver app/indicators.py para o histórico completo.
#
# O que sobra aqui é só calc_display_reversal_score(): um score simplificado
# (0–5 critérios) usado SOMENTE pra exibição no dashboard. Renomeado de
# calc_score_reversal() pra deixar claro que NÃO é a mesma lógica que decide
# trades de verdade — essa é score_reversal() em bot_v6.py, bem mais
# sofisticada (padrão de candle engulfing, wick ratio, combo de
# price_move+volume_spike). Os dois nomes parecidos causavam a falsa
# impressão de que eram a mesma função.
# ==============================================================================

import pandas as pd
from app.indicators import calc_rsi as _calc_rsi_series
from app.indicators import calc_bollinger as _calc_bollinger_series
from app.indicators import calc_ema as _calc_ema_series


# ──────────────────────────────────────────────────────────────────────────────
# Score de Reversão — SÓ PARA EXIBIÇÃO no dashboard (não decide trades)
# ──────────────────────────────────────────────────────────────────────────────
def calc_display_reversal_score(candles: list[dict]) -> tuple[int, list[tuple[str, bool]]]:
    """
    Pontua de 0-100 a probabilidade de reversão de alta, pra exibição no
    dashboard. NÃO é usado pelo bot pra decidir trades — a lógica real de
    decisão é score_reversal() em bot_v6.py, com critérios mais rigorosos
    (padrão de candle, wick ratio, etc). Esta versão existe só pra dar um
    número de referência rápido na tela, mais simples de calcular/exibir.

    Retorna (score, [(label, passou), ...]).
    """
    if len(candles) < 22:
        return 0, []

    closes  = [c["c"] for c in candles]
    opens   = [c["o"] for c in candles]
    volumes = [c["v"] for c in candles]

    close_s = pd.Series(closes)
    rsi_series = _calc_rsi_series(close_s, 14)
    rsi_prev = rsi_series.iloc[-2] if len(rsi_series) >= 2 else None
    rsi_now  = rsi_series.iloc[-1] if len(rsi_series) >= 1 else None
    rsi_prev = None if (rsi_prev is None or pd.isna(rsi_prev)) else float(rsi_prev)
    rsi_now  = None if (rsi_now  is None or pd.isna(rsi_now))  else float(rsi_now)

    _, _, bb_lower_series = _calc_bollinger_series(close_s, 20)
    bb_lower = bb_lower_series.iloc[-1] if len(bb_lower_series) else None
    bb_lower = None if (bb_lower is None or pd.isna(bb_lower)) else float(bb_lower)

    ema20_series = _calc_ema_series(close_s, 20)
    ema20 = ema20_series.iloc[-1] if len(ema20_series) else None
    ema20 = None if (ema20 is None or pd.isna(ema20)) else float(ema20)

    price   = closes[-1]
    vol_avg = sum(volumes[-20:]) / min(20, len(volumes))

    score, reasons = 0, []

    # 1. RSI sobrevendido ou saindo de sobrevenda
    rsi_ok = bool(
        (rsi_now is not None and rsi_now < 42)
        or (rsi_prev is not None and rsi_now is not None and rsi_prev < 38 and rsi_now > 42)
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
