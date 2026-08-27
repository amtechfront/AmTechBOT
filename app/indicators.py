# ==============================================================================
# TRADER_BOT/app/indicators.py
#
# Indicadores técnicos — FONTE ÚNICA, compartilhada entre bot_v6.py e
# dashboard_server.py.
#
# HISTÓRICO: antes deste módulo, existiam DUAS implementações independentes
# dos mesmos indicadores — uma em bot_v6.py (baseada em pandas, usada pra
# decisão real de trade) e outra em app/dashboard/indicators.py (Python
# puro, usada só pra exibição no dashboard). Elas divergiam de verdade,
# não só em estilo:
#   • RSI:  bot usava suavização Wilder (EMA); dashboard usava média
#           simples (SMA) — fórmulas diferentes de verdade.
#   • ATR:  bot usava EMA; dashboard usava SMA — idem.
#   • ADX:  bot usava EMA pura desde o primeiro candle; dashboard usava
#           Wilder clássico (seed = SMA dos primeiros N valores, depois
#           recursão) — resultado diferente, principalmente no "warm-up".
#   • Bollinger: bot usava desvio padrão amostral (ddof=1); dashboard
#           usava desvio padrão populacional (ddof=0) — ~2.6% de diferença
#           na largura da banda pra period=20.
#
# Na prática, isso significa que o RSI/ATR/ADX que o USUÁRIO VIA no
# dashboard não eram os mesmos números que o BOT usava pra decidir uma
# entrada — risco real de confusão e debug mais difícil ("por que o RSI
# mostrado era 45 mas o bot comprou como se fosse pump?").
#
# Este módulo resolve isso: as fórmulas aqui são as extraídas
# VERBATIM de bot_v6.py, porque o bot é a fonte da verdade — código de
# decisão em produção, não o de exibição. bot_v6.py e dashboard_server.py
# agora importam as mesmas funções daqui.
#
# NOTA: calc_score_reversal() do antigo app/dashboard/indicators.py NÃO
# foi trazido pra cá — não é a mesma coisa que score_reversal() do bot
# (que é bem mais sofisticada: padrão de candle engulfing, wick ratio,
# combo de price_move+volume_spike). Renomeada e mantida separada no
# dashboard_server.py como calc_display_reversal_score(), pra não dar a
# falsa impressão de que é a mesma lógica que decide trades de verdade.
# ==============================================================================

import pandas as pd


# ──────────────────────────────────────────────────────────────────────────────
# RSI — Relative Strength Index (Wilder)
# ──────────────────────────────────────────────────────────────────────────────
def calc_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    d  = close.diff()
    g  = d.clip(lower=0)
    l  = -d.clip(upper=0)
    ag = g.ewm(alpha=1 / period, adjust=False).mean()
    al = l.ewm(alpha=1 / period, adjust=False).mean()
    return 100 - (100 / (1 + ag / al))


# ──────────────────────────────────────────────────────────────────────────────
# EMA — Exponential Moving Average
# ──────────────────────────────────────────────────────────────────────────────
def calc_ema(close: pd.Series, period: int) -> pd.Series:
    return close.ewm(span=period, adjust=False).mean()


# ──────────────────────────────────────────────────────────────────────────────
# Bollinger Bands
# ──────────────────────────────────────────────────────────────────────────────
def calc_bollinger(close: pd.Series, period: int = 20):
    ma  = close.rolling(period).mean()
    std = close.rolling(period).std()  # ddof=1 (amostral) — igual ao bot
    return ma + 2 * std, ma, ma - 2 * std


# ──────────────────────────────────────────────────────────────────────────────
# ATR — Average True Range
# ──────────────────────────────────────────────────────────────────────────────
def calc_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"]  - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(span=period, adjust=False).mean()


# ──────────────────────────────────────────────────────────────────────────────
# MACD — Moving Average Convergence Divergence
# ──────────────────────────────────────────────────────────────────────────────
def calc_macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast    = close.ewm(span=fast, adjust=False).mean()
    ema_slow    = close.ewm(span=slow, adjust=False).mean()
    macd_line   = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram   = macd_line - signal_line
    return macd_line, signal_line, histogram


# ──────────────────────────────────────────────────────────────────────────────
# ADX — Average Directional Index (+DI / -DI inclusos)
# ──────────────────────────────────────────────────────────────────────────────
def calc_adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    Calcula ADX, +DI e -DI sem look-ahead.
    Retorna (adx, plus_di, minus_di) como Series alinhadas ao df.
    """
    high  = df["high"].astype(float)
    low   = df["low"].astype(float)
    close = df["close"].astype(float)

    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low  - close.shift(1)).abs(),
    ], axis=1).max(axis=1)

    plus_dm  = high.diff()
    minus_dm = -low.diff()
    plus_dm  = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    atr_s      = tr.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    plus_di_s  = 100 * plus_dm.ewm(alpha=1 / period, min_periods=period, adjust=False).mean() / atr_s.replace(0, float("nan"))
    minus_di_s = 100 * minus_dm.ewm(alpha=1 / period, min_periods=period, adjust=False).mean() / atr_s.replace(0, float("nan"))

    dx    = 100 * (plus_di_s - minus_di_s).abs() / (plus_di_s + minus_di_s).replace(0, float("nan"))
    adx_s = dx.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()

    return adx_s, plus_di_s, minus_di_s


# ──────────────────────────────────────────────────────────────────────────────
# BB Width — usado internamente pelo Comandante (definir_modo_operacional)
# ──────────────────────────────────────────────────────────────────────────────
def calc_bb_width(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """BB Width = (upper - lower) / middle — sem look-ahead."""
    close  = df["close"].astype(float)
    middle = close.rolling(period).mean()
    std    = close.rolling(period).std()
    upper  = middle + 2 * std
    lower  = middle - 2 * std
    return ((upper - lower) / middle.replace(0, float("nan"))).fillna(0)
