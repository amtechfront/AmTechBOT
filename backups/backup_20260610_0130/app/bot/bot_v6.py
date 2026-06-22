# ==============================================================================
# TRADING BOT v6.7 ETH — TRADER_BOT/app/bot/bot_v6.py (MULTIUSUÁRIO v2)
# Rodar: python bot/bot_v6.py --user <username>
#
# HISTÓRICO DE VERSÕES:
#   v6.4 — Correções de arquitetura (path, API keys, SQLAlchemy, logging)
#   v6.5 — Gestão de risco adaptativa (breakeven, stop ATR, cooldown pós-STOP,
#           filtros EMA20<EMA50 e RSI<45 no is_market_safe)
#
# REFATORAÇÕES v6.6 — Multi-Timeframe (MTF):
#   ┌──────────────────────────────────────────────────────────────────────┐
#   │ Problema resolvido: os 2 únicos STOPs do histórico real ocorreram    │
#   │ exatamente onde 15min e 1h estavam em contratendência. O 5min gerou  │
#   │ score=4 nos dois casos — sinal alto em contexto errado.              │
#   │                                                                      │
#   │ Solução — hierarquia de 3 timeframes com poder de veto:              │
#   │                                                                      │
#   │  1h    → Direção macro (filtro duro): EMA50 > EMA200 no 1h?          │
#   │          Se não → bloqueia TODA entrada de reversão.                 │
#   │          100 candles = ~4 dias de contexto real.                     │
#   │                                                                      │
#   │  15min → Confirmação de momentum (filtro médio): EMA20 > EMA50?      │
#   │          Slope da EMA20 positivo nas últimas 3 barras?               │
#   │          Se não → bloqueia entrada de reversão.                      │
#   │          96 candles = 24h de contexto.                               │
#   │                                                                      │
#   │  5min  → Timing de entrada (gatilho): score_reversal + is_market_safe│
#   │          Só executado se 1h e 15min aprovarem.                       │
#   │                                                                      │
#   │ Implementação:                                                       │
#   │  • fetch_mtf_context(symbol) — busca 1h e 15min em paralelo         │
#   │  • is_higher_tf_aligned(ctx, mode) — retorna (bool, motivo)         │
#   │  • MTF_CACHE por símbolo — evita chamadas redundantes na mesma vela  │
#   │  • PUMP bypassa filtro 1h/15min (por design, usa mercado em alta)    │
#   │  • +2 chamadas de API por ciclo de 5min por símbolo (custo mínimo)   │
#   │  • raw_indicators enriquecido com valores de 1h e 15min para audit   │
#   └──────────────────────────────────────────────────────────────────────┘
# ==============================================================================

# ── 1. STDLIB ──────────────────────────────────────────────────────────────────
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Optional
import json as _json, pathlib as _pl, time as _time

# ── 2. THIRD-PARTY ────────────────────────────────────────────────────────────
import pandas as pd

# ── 3. PATH — deve vir ANTES de qualquer import local ─────────────────────────
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# ── 4. MÓDULOS LOCAIS ─────────────────────────────────────────────────────────
from app.api.config import SYMBOLS
from app.database.db_manager import (
    get_user,
    get_all_positions,
    save_position,
    delete_position,
    log_trade_db,
    update_trade_result_db,
    init_db,
    clean_indicators,
    get_last_trade_result,
)
from app.engine.engine_context import UserContext, build_context
from app.security import decrypt_credential, is_market_safe
from app.api.coinex_api import (
    fetch_candles, get_balance, place_market_order,
    cancel_all_orders, get_position, get_symbol_info,
)

def definir_modo_operacional(mtf_context):
    tendencia_macro_forte = mtf_context.h1_ema50 > mtf_context.h1_ema200
    forca_15m = mtf_context.m15_ema20 > mtf_context.m15_ema50

    if tendencia_macro_forte and forca_15m:
        return "PUMP", 2
    elif not tendencia_macro_forte and mtf_context.h1_rsi < 40:
        return "REVERSAL", 3
    else:
        return "BREAKOUT", 3

# ══════════════════════════════════════════════════════════════════════════════
# 📂 CAMINHOS
# ══════════════════════════════════════════════════════════════════════════════
DATABASE_DIR = os.path.join(ROOT_DIR, "app", "database")
LOG_DIR      = os.path.join(ROOT_DIR, "logs")
DB_PATH      = os.path.join(DATABASE_DIR, "trading_bot.db")
INTERVAL     = "5min"

os.makedirs(DATABASE_DIR, exist_ok=True)
os.makedirs(LOG_DIR,      exist_ok=True)

# ══════════════════════════════════════════════════════════════════════════════
# 📋 LOGGING PROFISSIONAL
# ══════════════════════════════════════════════════════════════════════════════
def _setup_logger(name: str) -> logging.Logger:
    lg = logging.getLogger(name)
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.FileHandler(os.path.join(LOG_DIR, "bot.log"), encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg

logger = _setup_logger("bot-v6-eth")

# ══════════════════════════════════════════════════════════════════════════════
# 🔑 ARGUMENTO --user e CREDENCIAIS
# ══════════════════════════════════════════════════════════════════════════════
parser = argparse.ArgumentParser(description="Bot de trading ETH v6.6")
parser.add_argument("--user", required=True, help="Username do dono da sessão")
args         = parser.parse_args()
CURRENT_USER = args.user

try:
    CTX: UserContext = build_context(CURRENT_USER)
    API_KEY    = CTX.api_key
    API_SECRET = CTX.secret_key
    logger.info("✅ UserContext criado: %s", CTX)
except ValueError as e:
    logger.error("❌ Falha ao criar UserContext: %s", e)
    sys.exit(1)


def is_bot_enabled() -> bool:
    try:
        user_data = get_user(CTX.username)
        return bool(user_data and user_data.get("bot_enabled", 0) == 1)
    except Exception as e:
        logger.error("Erro ao verificar status do bot: %s", e)
        return False



# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  CONFIG (valores padrão; sobrescritos por load_live_config())
# ══════════════════════════════════════════════════════════════════════════════
RISK_PER_TRADE          = 0.95
TRAILING_STOP_PERCENT   = 0.008
MIN_PROFIT_TO_TRAIL     = 0.015
STOP_LOSS_PERCENT       = 0.015
MAX_CONCURRENT_TRADES   = 1
COOLDOWN_AFTER_STOP     = 360
STOP_COOLDOWN_PENALTY   = 3600
TAKE_PROFIT_PARTIAL_PCT = 0.025
TAKE_PROFIT_PARTIAL_QTY = 0.50
MIN_CAPITAL_FOR_PUMP    = 20.0
MIN_ORDER_USDT          = 10.0
ANTI_TOP_DIST_EMA       = 0.025
ANTI_TOP_MOVE_5C        = 0.030
ATR_MIN_PCT             = 0.003   # mínimo para REVERSAL e PUMP
ATR_MIN_PCT_BREAKOUT    = 0.001   # mínimo para BREAKOUT — mercados comprimidos podem explodir
VOLUME_MIN_RATIO        = 0.5
REVERSAL_SCORE_MIN      = 3
REVERSAL_SCORE_MIN_AFTER_STOP = 5
CANDLE_SECONDS          = 300
POSITION_CHECK_INTERVAL = 15
ORDER_RETRY_ATTEMPTS    = 3
ORDER_RETRY_DELAY       = 2
DEFAULT_QTY_STEP        = 0.00001

# ── v6.5: Gestão de risco dinâmica ────────────────────────────────────────────
# ── v6.7: BREAKOUT ───────────────────────────────────────────────────────────
BREAKOUT_SCORE_MIN       = 3       # score mínimo para confirmar breakout
BREAKOUT_RESISTANCE_BARS = 20      # janela de barras para calcular resistência (5min)
BREAKOUT_MARGIN          = 0.003   # preço deve estar 0.3% acima da resistência
BREAKOUT_VOL_MULT        = 1.3     # volume do candle deve ser 1.3x a média (menos exigente que PUMP)
BREAKOUT_RSI_MIN         = 45      # RSI mínimo — confirma momentum (não é sobrevenda)
BREAKOUT_RSI_MAX         = 75      # RSI máximo — evita sobrecompra


BREAKEVEN_TRIGGER_PCT   = 0.008
BREAKEVEN_FEE_BUFFER    = 0.002
ATR_STOP_MULTIPLIER     = 1.5
ATR_STOP_MAX_FACTOR     = 2.0

# ── v6.6: Multi-Timeframe ─────────────────────────────────────────────────────
MTF_1H_CANDLES          = 100    # ~4 dias de contexto no 1h
MTF_15M_CANDLES         = 96     # 24h de contexto no 15min
MTF_CACHE_TTL           = 30    # segundos — reutiliza cache se < 1 candle de 5min passou
                                 # (evita chamar API de 1h e 15min a cada tick de 15s)

# Estado em memória
eth_last_print:   float = 0.0
cooldown_until:   dict  = {}
stop_penalty_until: dict = {}


# ── Cache de MTF por símbolo ───────────────────────────────────────────────────
# Estrutura: { symbol: { "ts": float, "ctx": MtfContext } }
_mtf_cache: dict = {}
MTF_STATUS_CACHE = {
    "m15_ema20": 0.0, "m15_ema50": 0.0,
    "h1_ema50": 0.0, "h1_ema200": 0.0
}


# ══════════════════════════════════════════════════════════════════════════════
# 📡 ESTRUTURA DE CONTEXTO MTF
# ══════════════════════════════════════════════════════════════════════════════
@dataclass
class MtfContext:
    """
    Snapshot dos indicadores de 1h e 15min para um símbolo.
    Calculado uma vez por candle de 5min e cacheado.
    """
    # ── 1h ────────────────────────────────────────────────────────────────────
    h1_ema50:   float = 0.0
    h1_ema200:  float = 0.0
    h1_rsi:     float = 50.0
    h1_slope:   float = 0.0    # slope da EMA50 (últimas 5 barras de 1h)
    h1_ok:      bool  = False  # True se dados válidos e suficientes

    # ── 15min ─────────────────────────────────────────────────────────────────
    m15_ema20:  float = 0.0
    m15_ema50:  float = 0.0
    m15_slope:  float = 0.0    # slope da EMA20 (últimas 3 barras de 15min)
    m15_ok:     bool  = False

    # ── Diagnóstico ───────────────────────────────────────────────────────────
    error:      str   = ""


# ══════════════════════════════════════════════════════════════════════════════
# 🕐 FETCH E CÁLCULO DO CONTEXTO MTF
# ══════════════════════════════════════════════════════════════════════════════
def fetch_mtf_context(symbol: str) -> MtfContext:
    """
    Busca candles de 1h e 15min para o símbolo e retorna MtfContext.

    Cache com TTL de MTF_CACHE_TTL segundos para evitar chamadas redundantes
    a cada tick de 15s do loop de gestão de posições.

    Política de falha:
        Se a API falhar em um dos TFs, retorna MtfContext com h1_ok=False
        ou m15_ok=False. O is_higher_tf_aligned trata isso como
        "contexto desconhecido" e PERMITE a entrada (fail-open) para não
        paralisar o bot por instabilidade de API.
        Em produção com múltiplos símbolos, considere inverter para fail-safe.
    """
    now = time.time()
    cached = _mtf_cache.get(symbol)
    if cached and (now - cached["ts"]) < MTF_CACHE_TTL:
        return cached["ctx"]

    ctx = MtfContext()

    # ── 1h ────────────────────────────────────────────────────────────────────
    try:
        raw_1h = fetch_candles(symbol, "1hour", MTF_1H_CANDLES)
        if raw_1h and len(raw_1h) >= 55:
            df1h = pd.DataFrame(
                raw_1h, columns=["ts", "open", "high", "low", "close", "volume", "x"]
            )
            df1h["close"] = pd.to_numeric(df1h["close"], errors="coerce")
            df1h.dropna(subset=["close"], inplace=True)

            e50  = df1h["close"].ewm(span=50,  adjust=False).mean()
            e200 = df1h["close"].ewm(span=200, adjust=False).mean()
            rsi  = _calc_rsi_series(df1h["close"])

            ctx.h1_ema50  = float(e50.iloc[-1])
            ctx.h1_ema200 = float(e200.iloc[-1])
            ctx.h1_rsi    = float(rsi.iloc[-1]) if not rsi.empty else 50.0
            ctx.h1_slope  = float(e50.iloc[-1] - e50.iloc[-6])  # slope 5 barras
            ctx.h1_ok     = True
        else:
            ctx.error += "1h: candles insuficientes. "
    except Exception as e:
        ctx.error += f"1h: {e}. "
        logger.warning(f"⚠️ MTF 1h {symbol}: {e}")

    # ── 15min ─────────────────────────────────────────────────────────────────
    try:
        raw_15m = fetch_candles(symbol, "15min", MTF_15M_CANDLES)
        if raw_15m and len(raw_15m) >= 55:
            df15 = pd.DataFrame(
                raw_15m, columns=["ts", "open", "high", "low", "close", "volume", "x"]
            )
            df15["close"] = pd.to_numeric(df15["close"], errors="coerce")
            df15.dropna(subset=["close"], inplace=True)

            e20  = df15["close"].ewm(span=20, adjust=False).mean()
            e50  = df15["close"].ewm(span=50, adjust=False).mean()

            ctx.m15_ema20 = float(e20.iloc[-1])
            ctx.m15_ema50 = float(e50.iloc[-1])
            ctx.m15_slope = float(e20.iloc[-1] - e20.iloc[-4])  # slope 3 barras (45min)
            ctx.m15_ok    = True
        else:
            ctx.error += "15min: candles insuficientes. "
    except Exception as e:
        ctx.error += f"15min: {e}. "
        logger.warning(f"⚠️ MTF 15min {symbol}: {e}")

    _mtf_cache[symbol] = {"ts": now, "ctx": ctx}
    return ctx


def _calc_rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    """RSI interno para uso no fetch_mtf_context (evita dependência circular)."""
    d  = close.diff()
    g  = d.clip(lower=0)
    l  = -d.clip(upper=0)
    ag = g.ewm(alpha=1 / period, adjust=False).mean()
    al = l.ewm(alpha=1 / period, adjust=False).mean()
    return 100 - (100 / (1 + ag / al))


# ══════════════════════════════════════════════════════════════════════════════
# 🔬 FILTRO MTF — is_higher_tf_aligned()
# ══════════════════════════════════════════════════════════════════════════════
def is_higher_tf_aligned(ctx: MtfContext, mode: str = "REVERSAL") -> tuple[bool, str]:
    """
    Verifica se os timeframes superiores (1h e 15min) estão alinhados
    com a entrada pretendida.

    Para REVERSAL (compra de reversão):
        1h  → EMA50 > EMA200 (tendência macro de alta)
               slope da EMA50 não pode ser fortemente negativo
        15min → EMA20 > EMA50 (momentum de curto prazo favorável)
               slope da EMA20 deve ser >= 0 (pelo menos estabilizando)

    Para PUMP:
        Bypassa o filtro de 15min (pode ocorrer com EMAs comprimidas).
        Mantém o filtro de 1h apenas como sanidade (EMA50 não muito abaixo de EMA200).

    Política de dados ausentes:
        Se h1_ok=False ou m15_ok=False, retorna (True, "dados MTF ausentes — fail-open")
        para não paralisar o bot por instabilidade de API.
        Loga um WARNING para que você veja que o filtro foi ignorado.

    Retorna:
        (True, "OK") → entrada permitida
        (False, motivo detalhado) → entrada bloqueada
    """
    # ── Dados ausentes: fail-open com aviso ───────────────────────────────────
    if not ctx.h1_ok and not ctx.m15_ok:
        logger.warning("⚠️ MTF: sem dados de 1h nem 15min — fail-open. Verifique a API.")
        return True, "MTF dados ausentes (fail-open)"

    # ── Filtros para REVERSÃO ──────────────────────────────────────────────────
    if mode == "REVERSAL":

        # 1. Tendência macro (1h): EMA50 deve estar acima da EMA200
        if ctx.h1_ok:
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.998:   # margem de 0.2%
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} < "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} — "
                    f"tendência macro negativa. Reversão bloqueada."
                )

            # 1b. Slope fortemente negativo no 1h = queda acelerada
            # Usa 0.3% do preço como limiar (ajustável)
            slope_threshold = ctx.h1_ema50 * 0.003
            if ctx.h1_slope < -slope_threshold:
                return False, (
                    f"[MTF 1h] Slope EMA50(1h)={ctx.h1_slope:.2f} fortemente negativo "
                    f"(limiar={-slope_threshold:.2f}) — queda acelerada no 1h."
                )

        # 2. Momentum de curto prazo (15min): EMA20 deve estar acima da EMA50
        if ctx.m15_ok:
            if ctx.m15_ema20 < ctx.m15_ema50 * 0.999:   # margem de 0.1%
                return False, (
                    f"[MTF 15min] EMA20(15m)=${ctx.m15_ema20:.2f} < "
                    f"EMA50(15m)=${ctx.m15_ema50:.2f} — "
                    f"momentum de 15min negativo. Reversão bloqueada."
                )

            # 2b. Slope da EMA20 no 15min deve ser >= 0 (estabilizando ou subindo)
            if ctx.m15_slope < 0:
                return False, (
                    f"[MTF 15min] Slope EMA20(15m)={ctx.m15_slope:.4f} < 0 — "
                    f"momentum das últimas 3 barras de 15min ainda negativo."
                )

        return True, "OK"

    # ── Filtros para PUMP ──────────────────────────────────────────────────────
    # PUMP pode ocorrer mesmo com 15min comprimido, mas não contra o 1h inteiro
    if mode == "PUMP":
        if ctx.h1_ok:
            # Para pump, aceita EMA50 até 1% abaixo da EMA200 (pump pode iniciar recuperação)
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.990:
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} muito abaixo de "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} — PUMP bloqueado em downtrend macro."
                )
        return True, "OK"

    # ── Filtros para BREAKOUT (v6.7) ───────────────────────────────────────────
    # DECISÃO DE DESIGN: slope do 1h NÃO é verificado.
    # O próprio rompimento com volume já confirma que o momentum virou.
    # Mantemos apenas EMA50 > EMA200 como filtro anti-bear macro.
    if mode == "BREAKOUT":
        if ctx.h1_ok:
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.995:
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} < "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} — "
                    f"BREAKOUT bloqueado em bear market macro."
                )
        if ctx.m15_ok:
            if ctx.m15_ema20 < ctx.m15_ema50 * 0.998:
                return False, (
                    f"[MTF 15min] EMA20(15m)=${ctx.m15_ema20:.2f} < "
                    f"EMA50(15m)=${ctx.m15_ema50:.2f} — "
                    f"momentum de 15min ainda negativo para BREAKOUT."
                )
        return True, "OK"

    # Modo desconhecido — fail-open
    return True, f"mode={mode} não reconhecido — fail-open"


# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  LOAD CONFIG
# ══════════════════════════════════════════════════════════════════════════════
def load_live_config() -> None:
    global STOP_LOSS_PERCENT, MIN_PROFIT_TO_TRAIL, TRAILING_STOP_PERCENT
    global TAKE_PROFIT_PARTIAL_PCT, TAKE_PROFIT_PARTIAL_QTY, RISK_PER_TRADE

    def _safe_float(value, default: float) -> float:
        try:
            return float(value) if value is not None else default
        except (ValueError, TypeError):
            return default

    try:
        user_data = get_user(CTX.username)
        if not user_data:
            logger.warning("⚠️ Usuário %s não encontrado — mantendo config atual.", CTX.username)
            return

        STOP_LOSS_PERCENT       = _safe_float(user_data.get("stop_loss"),           0.015)
        MIN_PROFIT_TO_TRAIL     = _safe_float(user_data.get("min_profit_to_trail"), 0.015)
        TRAILING_STOP_PERCENT   = _safe_float(user_data.get("trailing_stop"),       0.008)
        TAKE_PROFIT_PARTIAL_PCT = _safe_float(user_data.get("tp_partial_pct"),      0.025)
        TAKE_PROFIT_PARTIAL_QTY = _safe_float(user_data.get("tp_partial_qty"),      0.50)
        RISK_PER_TRADE          = _safe_float(user_data.get("risk_per_trade"),       0.95)

        logger.info(
            f"⚙️ Config: stop={STOP_LOSS_PERCENT*100:.1f}% "
            f"trail={MIN_PROFIT_TO_TRAIL*100:.1f}% "
            f"risk={RISK_PER_TRADE*100:.0f}%"
        )
    except Exception as e:
        logger.error(f"❌ Erro ao carregar config — mantendo valores anteriores: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# 📦 I/O DE POSIÇÕES
# ══════════════════════════════════════════════════════════════════════════════
def load_positions() -> dict:
    return get_all_positions(CTX.user_id)


def _save_single_position(symbol: str, pos: dict) -> None:
    save_position(
        user_id          = CTX.user_id,
        symbol           = symbol,
        buy_price        = pos.get("buy_price",        0.0),
        quantity         = pos.get("quantity",          0.0),
        max_price        = pos.get("max_price",         0.0),
        mode             = pos.get("mode",              ""),
        trailing_active  = pos.get("trailing_active",   False),
        tp_partial_done  = pos.get("tp_partial_done",   False),
        trade_ref        = pos.get("trade_ref",         ""),
        breakeven_active = pos.get("breakeven_active",  False),
        dynamic_stop     = pos.get("dynamic_stop",      0.0),
    )


# ══════════════════════════════════════════════════════════════════════════════
# 🔒 COOLDOWN PÓS-STOP
# ══════════════════════════════════════════════════════════════════════════════
def _register_stop_penalty(symbol: str) -> None:
    stop_penalty_until[symbol] = time.time() + STOP_COOLDOWN_PENALTY
    logger.warning(
        f"⛔ STOP PENALTY ativado para {symbol}: "
        f"score mínimo={REVERSAL_SCORE_MIN_AFTER_STOP} "
        f"por {STOP_COOLDOWN_PENALTY // 60} min."
    )


def _in_stop_penalty(symbol: str) -> bool:
    return time.time() < stop_penalty_until.get(symbol, 0)


def _effective_score_min(symbol: str) -> int:
    if _in_stop_penalty(symbol):
        rem = int(stop_penalty_until[symbol] - time.time()) // 60
        logger.info(
            f"🔶 {symbol} stop-penalty: score mínimo={REVERSAL_SCORE_MIN_AFTER_STOP} "
            f"({rem} min restantes)"
        )
        return REVERSAL_SCORE_MIN_AFTER_STOP
    return REVERSAL_SCORE_MIN


# ══════════════════════════════════════════════════════════════════════════════
# 📊 STOP LOSS DINÂMICO (ATR-based)
# ══════════════════════════════════════════════════════════════════════════════
def _calc_dynamic_stop(buy_price: float, atr_pct: float) -> float:
    """
    stop_pct = clamp(ATR_PCT * 1.5, STOP_LOSS_PERCENT, STOP_LOSS_PERCENT * 2.0)

    ATR=0.5% → 1.5%   ATR=1.5% → 2.25%   ATR=2.5% → 3.0% (cap)
    """
    atr_based = atr_pct / 100 * ATR_STOP_MULTIPLIER
    stop_pct  = max(STOP_LOSS_PERCENT, atr_based)
    stop_pct  = min(stop_pct, STOP_LOSS_PERCENT * ATR_STOP_MAX_FACTOR)
    return round(buy_price * (1 - stop_pct), 6)


# ══════════════════════════════════════════════════════════════════════════════
# 🏦 EXCHANGE HELPERS
# ══════════════════════════════════════════════════════════════════════════════
def get_step_size(symbol: str) -> float:
    try:
        info = get_symbol_info(API_KEY, API_SECRET, symbol)
        if info and "stepSize" in info:
            return float(info["stepSize"])
    except Exception as e:
        logger.warning(f"stepSize {symbol}: {e}")
    return DEFAULT_QTY_STEP


def round_qty(qty: float, step: float) -> float:
    if step <= 0:
        return qty
    rounded = (qty // step) * step
    dec = len(str(step).rstrip("0").split(".")[-1]) if "." in str(step) else 0
    return round(rounded, dec)


def get_real_position_qty(symbol: str) -> float:
    try:
        pos = get_position(API_KEY, API_SECRET, symbol)
        if pos:
            return float(pos.get("size", 0) or pos.get("available", 0) or 0)
    except Exception as e:
        logger.warning(f"posição real {symbol}: {e}")
    return 0.0


def safe_cancel_orders(symbol: str) -> None:
    try:
        cancel_all_orders(API_KEY, API_SECRET, symbol)
    except Exception as e:
        logger.warning(f"cancelar ordens {symbol}: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# 📋 ORDENS
# ══════════════════════════════════════════════════════════════════════════════
def place_sell_with_retry(symbol: str, qty_intended: float) -> tuple[bool, float]:
    safe_cancel_orders(symbol)
    time.sleep(0.5)
    real = get_real_position_qty(symbol)
    step = get_step_size(symbol)

    if real <= 0:
        logger.warning(f"⚠️ {symbol}: posição real = 0")
        return False, 0.0

    sell = round_qty(min(qty_intended, real), step)
    if sell <= 0:
        logger.error(f"❌ {symbol}: qty=0 após step")
        return False, 0.0

    for attempt in range(1, ORDER_RETRY_ATTEMPTS + 1):
        try:
            resp = place_market_order(API_KEY, API_SECRET, symbol, sell, "sell")
            if resp and resp.get("code") == 0:
                return True, float(resp["data"].get("last_fill_price", 0))
            logger.warning(f"⚠️ Venda {symbol} tentativa {attempt}: {resp}")
        except Exception as e:
            logger.warning(f"⚠️ Venda {symbol} tentativa {attempt}: {e}")
        if attempt < ORDER_RETRY_ATTEMPTS:
            time.sleep(ORDER_RETRY_DELAY * attempt)

    logger.error(f"❌ VENDA {symbol} FALHOU após {ORDER_RETRY_ATTEMPTS} tentativas!")
    return False, 0.0


def get_current_price(symbol: str) -> Optional[float]:
    try:
        c = fetch_candles(symbol, INTERVAL, 3)
        if c:
            df = pd.DataFrame(c, columns=["ts", "open", "high", "low", "close", "volume", "x"])
            return float(pd.to_numeric(df["close"]).iloc[-1])
    except Exception:
        pass
    return None


# ══════════════════════════════════════════════════════════════════════════════
# 📈 INDICADORES TÉCNICOS (5min)
# ══════════════════════════════════════════════════════════════════════════════
def calculate_macd(close: pd.Series, fast=12, slow=26, signal=9):
    ema_fast    = close.ewm(span=fast,   adjust=False).mean()
    ema_slow    = close.ewm(span=slow,   adjust=False).mean()
    macd_line   = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram   = macd_line - signal_line
    return macd_line, signal_line, histogram


def calculate_rsi(close: pd.Series, period=14) -> pd.Series:
    d  = close.diff()
    g  = d.clip(lower=0)
    l  = -d.clip(upper=0)
    ag = g.ewm(alpha=1/period, adjust=False).mean()
    al = l.ewm(alpha=1/period, adjust=False).mean()
    return 100 - (100 / (1 + ag / al))


def calculate_ema(close: pd.Series, period: int) -> pd.Series:
    return close.ewm(span=period, adjust=False).mean()


def calculate_bollinger(close: pd.Series, period=20):
    ma  = close.rolling(period).mean()
    std = close.rolling(period).std()
    return ma + 2 * std, ma, ma - 2 * std


def calculate_atr(df: pd.DataFrame, period=14) -> pd.Series:
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift()).abs(),
        (df["low"]  - df["close"].shift()).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(span=period, adjust=False).mean()


# ══════════════════════════════════════════════════════════════════════════════
# 🔍 FILTROS DE MERCADO (5min)
# ══════════════════════════════════════════════════════════════════════════════
def is_market_trending_up(df: pd.DataFrame) -> bool:
    e50   = calculate_ema(df["close"], 50)
    e200  = calculate_ema(df["close"], 200)
    slope = e50.iloc[-1] - e50.iloc[-5]
    return e50.iloc[-1] > e200.iloc[-1] and abs(slope) > df["close"].iloc[-1] * 0.001


def is_market_weak(df: pd.DataFrame) -> bool:
    e50   = calculate_ema(df["close"], 50)
    e200  = calculate_ema(df["close"], 200)
    slope = e50.iloc[-1] - e50.iloc[-5]
    return e50.iloc[-1] <= e200.iloc[-1] or abs(slope) < df["close"].iloc[-1] * 0.002


def has_enough_volatility(df: pd.DataFrame, price: float) -> bool:
    return calculate_atr(df).iloc[-1] / price >= ATR_MIN_PCT


def has_enough_volume(df: pd.DataFrame) -> bool:
    v   = df["volume"]
    v20 = v.rolling(20).mean().iloc[-1]
    v5  = v.iloc[-5:].mean()
    return True if v20 <= 0 else (v5 / v20) >= VOLUME_MIN_RATIO


def avoid_buying_top(df: pd.DataFrame) -> bool:
    c     = df["close"]
    e20   = calculate_ema(c, 20)
    price = c.iloc[-1]
    prev  = c.iloc[-5]
    return (
        (price - e20.iloc[-1]) / price > ANTI_TOP_DIST_EMA
        and (price - prev) / prev > ANTI_TOP_MOVE_5C
    )


# ══════════════════════════════════════════════════════════════════════════════
# 📡 SINAIS (5min)
# ══════════════════════════════════════════════════════════════════════════════
def detect_pump(df: pd.DataFrame) -> bool:
    c     = df["close"]
    v     = df["volume"]
    upper, _, _ = calculate_bollinger(c)
    rsi   = calculate_rsi(c)
    return all([
        c.iloc[-1]   > upper.iloc[-1],
        v.iloc[-1]   > v.rolling(20).mean().iloc[-1] * 1.8,
        c.iloc[-1]   > calculate_ema(c, 50).iloc[-1],
        55 < rsi.iloc[-1] < 78,
        c.iloc[-1]   > c.iloc[-2],
    ])



def detect_breakout(df: pd.DataFrame, mtf: "MtfContext") -> tuple[bool, float]:
    """
    Detecta rompimento de resistência de recuperação.

    Condições no 5min:
        1. Preço rompe a máxima das últimas BREAKOUT_RESISTANCE_BARS barras
           com margem de BREAKOUT_MARGIN (0.3%) — confirma rompimento real
        2. Volume do candle atual >= BREAKOUT_VOL_MULT × média (pressão compradora)
        3. RSI entre BREAKOUT_RSI_MIN e BREAKOUT_RSI_MAX (momentum sem sobrecompra)
        4. EMA20 > EMA50 no 5min (tendência de curto prazo já virou)

    Condições no MTF (validadas em is_higher_tf_aligned mode=BREAKOUT):
        1h:   EMA50 > EMA200 (mercado macro não em bear)
        15min: EMA20 > EMA50 (momentum de médio prazo positivo)
        — slope do 1h NÃO é verificado (esse é o ponto da decisão de design)

    Retorna:
        (True, nivel_resistencia) se breakout confirmado
        (False, 0.0) caso contrário
    """
    c    = df["close"]
    v    = df["volume"]
    rsi  = calculate_rsi(c)
    e20  = calculate_ema(c, 20)
    e50  = calculate_ema(c, 50)

    price       = float(c.iloc[-1])
    rsi_val     = float(rsi.iloc[-1])
    vol_avg     = float(v.rolling(20).mean().iloc[-1])
    vol_current = float(v.iloc[-1])

    # Resistência = máxima das últimas N barras (excluindo a atual)
    resistance = float(c.iloc[-BREAKOUT_RESISTANCE_BARS:-1].max())

    # 1. Rompimento com margem
    if price < resistance * (1 + BREAKOUT_MARGIN):
        return False, 0.0

    # 2. Volume confirma pressão compradora
    if vol_avg > 0 and vol_current < vol_avg * BREAKOUT_VOL_MULT:
        return False, 0.0

    # 3. RSI no range de momentum
    if not (BREAKOUT_RSI_MIN <= rsi_val <= BREAKOUT_RSI_MAX):
        return False, 0.0

    # 4. EMA20 > EMA50 no 5min — tendência de curto prazo já virou
    if float(e20.iloc[-1]) <= float(e50.iloc[-1]):
        return False, 0.0

    return True, resistance


def score_reversal(df: pd.DataFrame, mode: str) -> int:
    """
    Score inteligente: Adapta a pontuação conforme o modo operacional.
    """
    score = 0
    c = df["close"]
    v = df["volume"]
    
    # --- MODO PUMP: Pontua FORÇA e MOMENTUM ---
    if mode == "PUMP":
        # 1. Candle forte
        if c.iloc[-1] > df["open"].iloc[-1]: score += 2
        # 2. Fechamento superior
        if c.iloc[-1] > c.iloc[-2]: score += 2
        # 3. Volume acima da média (confirmando força)
        if v.iloc[-1] > v.rolling(20).mean().iloc[-1]: score += 2
        return score

    # --- MODO REVERSAL / BREAKOUT: Pontua EXAUSTÃO (Sua lógica original) ---
    rsi = calculate_rsi(c)
    macd_line, signal_line, _ = calculate_macd(c)
    _, _, lower = calculate_bollinger(c)

    if rsi.iloc[-2] < 42 and rsi.iloc[-1] > rsi.iloc[-2]: score += 2
    
    prev_o = df["open"].iloc[-2]; prev_c = c.iloc[-2]
    curr_o = df["open"].iloc[-1]; curr_c = c.iloc[-1]
    if prev_c < prev_o and curr_c > curr_o and curr_o <= prev_c and curr_c >= prev_o:
        score += 2
        
    body = abs(curr_c - curr_o)
    lower_wick = min(curr_o, curr_c) - df["low"].iloc[-1]
    upper_wick = df["high"].iloc[-1] - max(curr_o, curr_c)
    if lower_wick > body * 2 and upper_wick < body: score += 2
    
    if macd_line.iloc[-2] < signal_line.iloc[-2] and macd_line.iloc[-1] > signal_line.iloc[-1]: score += 2
    if c.iloc[-1] <= lower.iloc[-1] * 1.01: score += 1
    
    price_move = (c.iloc[-1] - c.iloc[-3]) / c.iloc[-3]
    volume_spike = v.iloc[-1] > v.rolling(20).mean().iloc[-1] * 1.5
    if price_move > 0.003 and volume_spike: score += 3

    return score


# ══════════════════════════════════════════════════════════════════════════════
# 💰 COMPRA
# ══════════════════════════════════════════════════════════════════════════════
def _execute_buy(symbol: str, notional: float, price: float,
                 mode: str, positions: dict,
                 raw_indicators: dict | None = None) -> None:
    resp = place_market_order(API_KEY, API_SECRET, symbol, notional, "buy")

    if resp and resp.get("code") == 0:
        qty = float(resp["data"].get("filled_amount", 0))
        bp  = float(resp["data"].get("last_fill_price", price))

        if qty <= 0:
            logger.error(f"❌ Compra {symbol} qty=0")
            return

        trade_ref = f"{symbol}-{int(time.time())}"

        atr_pct  = (raw_indicators or {}).get("atr_pct", 0.0)
        dyn_stop = _calc_dynamic_stop(bp, atr_pct)
        dyn_stop_pct = (1 - dyn_stop / bp) * 100

        positions[symbol] = {
            "buy_price":        bp,
            "quantity":         qty,
            "max_price":        bp,
            "mode":             mode,
            "trailing_active":  False,
            "tp_partial_done":  False,
            "trade_ref":        trade_ref,
            "breakeven_active": False,
            "dynamic_stop":     dyn_stop,
        }

        _save_single_position(symbol, positions[symbol])

        ind_clean, ind_valid = clean_indicators(raw_indicators or {})
        log_trade_db(
            user_id          = CTX.user_id,
            trade_ref        = trade_ref,
            symbol           = symbol,
            side             = "BUY",
            price            = bp,
            quantity         = qty,
            total            = qty * bp,
            reason           = mode,
            indicators       = ind_clean,
            indicators_valid = ind_valid,
        )

        logger.info(
            f"🟢 BUY {symbol} | {mode} | @${bp:.2f} | {qty:.5f} | ${qty*bp:.2f} "
            f"| stop ATR: ${dyn_stop:.2f} (-{dyn_stop_pct:.2f}%)"
        )
    else:
        logger.error(f"❌ Compra {symbol}: {resp}")


def sync_position_with_exchange(symbol: str, positions: dict) -> bool:
    if get_real_position_qty(symbol) <= 0:
        logger.warning(f"⚠️ {symbol}: zerado na exchange — removendo posição local")
        positions.pop(symbol, None)
        delete_position(CTX.user_id, symbol)
        return False
    return True

# ══════════════════════════════════════════════════════════════════════════════
# 🔄 LOOP PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════
def run_bot() -> None:
    global eth_last_print

    init_db()
    load_live_config()
    positions = load_positions()

    logger.info("🤖 Bot v6.6 — REVERSÃO MTF + GESTÃO DE RISCO ADAPTATIVA")
    logger.info(f"👤 Usuário : {CTX.username} (id={CTX.user_id})")
    logger.info(f"📂 Database: {DATABASE_DIR}")
    logger.info(
        f"⚙️  Risk:{RISK_PER_TRADE*100:.0f}% "
        f"Stop:{STOP_LOSS_PERCENT*100:.1f}% "
        f"Trail:{TRAILING_STOP_PERCENT*100:.1f}% "
        f"Breakeven:+{BREAKEVEN_TRIGGER_PCT*100:.1f}% "
        f"MTF:1h+15min+5min"
    )

    last_ts = 0

    while True:
        
        try:
        
            if not is_bot_enabled():
                logger.warning(f"🛑 Bot DESATIVADO para {CURRENT_USER}. Aguardando...")
                time.sleep(10)
                continue

            now = time.time()
            
                # Usa uma função que você já deve ter no seu utils.py ou localmente
                # Se não tiver, basta um update direto usando a conexão global
            
                
            # ══════════════════════════════════════════════════════════════════
            # 🔄 GESTÃO DE POSIÇÕES ABERTAS
            # ══════════════════════════════════════════════════════════════════
            for symbol in list(positions.keys()):
                price = get_current_price(symbol)
                if not price:
                    continue

                pos    = positions[symbol]
                profit = (price / pos["buy_price"]) - 1
                pct    = profit * 100
                pnl    = (price - pos["buy_price"]) * pos["quantity"]
                emoji  = "📈" if profit >= 0 else "📉"

                if price > pos["max_price"]:
                    pos["max_price"] = price
                    _save_single_position(symbol, pos)

                # ── Stop: dinâmico (ATR) ou padrão ────────────────────────────
                if pos.get("dynamic_stop", 0.0) > 0:
                    stop      = pos["dynamic_stop"]
                    stop_type = "ATR"
                else:
                    stop      = pos["buy_price"] * (1 - STOP_LOSS_PERCENT)
                    stop_type = "padrão"

                # ── Breakeven em +0.8% ────────────────────────────────────────
                if not pos.get("breakeven_active") and profit >= BREAKEVEN_TRIGGER_PCT:
                    be_price = pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER)
                    if be_price > stop:
                        pos["dynamic_stop"]     = be_price
                        pos["breakeven_active"] = True
                        _save_single_position(symbol, pos)
                        stop      = be_price
                        stop_type = "BREAKEVEN"
                        logger.info(
                            f"🔒 BREAKEVEN ativado {symbol} | "
                            f"stop → ${be_price:.2f} (+{BREAKEVEN_FEE_BUFFER*100:.1f}%)"
                        )

                stop_label = f"stop[{stop_type}]@${stop:.2f}"

                # ── 🛑 Stop Loss ──────────────────────────────────────────────
                if price <= stop:
                    stop_tag = "BREAKEVEN" if pos.get("breakeven_active") else "STOP"
                    logger.info(f"🛑 {stop_tag} {symbol} | {pct:+.2f}% | {stop_label}")
                    ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                    if ok:
                        pu = (ep - pos["buy_price"]) * pos["quantity"]
                        pp = (ep / pos["buy_price"] - 1) * 100
                        update_trade_result_db(
                            trade_ref   = pos["trade_ref"],
                            user_id     = CTX.user_id,
                            pnl_pct     = pp,
                            pnl_usd     = pu,
                            exit_reason = stop_tag,
                        )
                        delete_position(CTX.user_id, symbol)
                        positions.pop(symbol)
                        if stop_tag == "STOP":
                            cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_STOP
                            _register_stop_penalty(symbol)
                            logger.info(f"🛑 STOP {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                        else:
                            logger.info(f"✅ BREAKEVEN EXIT {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                    else:
                        sync_position_with_exchange(symbol, positions)
                    continue

                # ── 💰 Take Profit parcial ────────────────────────────────────
                if not pos.get("tp_partial_done") and profit >= TAKE_PROFIT_PARTIAL_PCT:
                    pqty = pos["quantity"] * TAKE_PROFIT_PARTIAL_QTY
                    ok, ep = place_sell_with_retry(symbol, pqty)
                    if ok:
                        pu = (ep - pos["buy_price"]) * pqty
                        pp = (ep / pos["buy_price"] - 1) * 100
                        update_trade_result_db(
                            trade_ref   = pos["trade_ref"],
                            user_id     = CTX.user_id,
                            pnl_pct     = pp,
                            pnl_usd     = pu,
                            exit_reason = "TP_PARTIAL",
                        )
                        pos["quantity"]        -= pqty
                        pos["tp_partial_done"]  = True
                        _save_single_position(symbol, pos)
                        logger.info(f"✅ TP PARCIAL {symbol} @${ep:.2f} | ${pu:+.2f}")
                    else:
                        pos["tp_partial_done"] = True
                        _save_single_position(symbol, pos)

                # ── 🧲 Ativa trailing ─────────────────────────────────────────
                if not pos.get("trailing_active") and profit >= MIN_PROFIT_TO_TRAIL:
                    pos["trailing_active"] = True
                    _save_single_position(symbol, pos)
                    logger.info(f"🧲 Trailing ATIVADO {symbol} ({pct:+.2f}%)")

# ── 🎯 Trailing Stop Adaptativo (ATR) ──────────────────────────
                if pos.get("trailing_active"):
                    # Multiplicador: 2.5x é um bom começo.
                    # Se o bot sair muito cedo, aumente para 3.0 ou 3.5.
                    ATR_MULTIPLIER = 2.5

                    # FIX #1: atr_val_now não existe neste escopo (loop de gestão).
                    # Buscamos os últimos 20 candles do símbolo para calcular o ATR atual.
                    try:
                        _c_trail = fetch_candles(symbol, INTERVAL, 20)
                        if _c_trail and len(_c_trail) >= 15:
                            _df_trail = pd.DataFrame(
                                _c_trail,
                                columns=["ts", "open", "high", "low", "close", "volume", "x"],
                            )
                            for _col in ["high", "low", "close"]:
                                _df_trail[_col] = pd.to_numeric(_df_trail[_col], errors="coerce")
                            _df_trail.dropna(subset=["high", "low", "close"], inplace=True)
                            atr_val_now = float(calculate_atr(_df_trail).iloc[-1])
                        else:
                            # Fallback conservador: 0.5% do preço de compra
                            atr_val_now = pos["buy_price"] * 0.005
                    except Exception as _e_trail:
                        logger.warning(f"⚠️ ATR trail {symbol}: {_e_trail} — usando fallback")
                        atr_val_now = pos["buy_price"] * 0.005

                    # O "colchão" de segurança é o ATR atual * multiplicador
                    atr_distance = atr_val_now * ATR_MULTIPLIER

                    # O trail segue o topo máximo, recuando apenas a distância da volatilidade
                    trail = pos["max_price"] - atr_distance
                    
                    # Mantém o Breakeven como piso de segurança (se já ativado)
                    if pos.get("breakeven_active"):
                        trail = max(trail, pos.get("dynamic_stop", 0.0))
                    
                    # ── Execução da Saída ─────────────────────────────────────
                    if price <= trail:
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                        if ok:
                            pu = (ep - pos["buy_price"]) * pos["quantity"]
                            pp = (ep / pos["buy_price"] - 1) * 100
                            update_trade_result_db(
                                trade_ref   = pos["trade_ref"],
                                user_id     = CTX.user_id,
                                pnl_pct     = pp,
                                pnl_usd     = pu,
                                exit_reason = "TRAIL_ATR",
                            )
                            delete_position(CTX.user_id, symbol)
                            positions.pop(symbol)
                            logger.info(f"✅ TRAIL-ATR {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                        else:
                            sync_position_with_exchange(symbol, positions)
                    else:
                        # Log informativo mostrando onde o trail está "sentado" no mercado
                        logger.info(
                            f"⏸ {symbol} | {emoji} {pct:+.2f}% | ${pnl:+.2f} "
                            f"| ATR-Trail@${trail:.2f} (Dist=${atr_distance:.2f})"
                        )
            # ── Print periódico do preço ETH ──────────────────────────────────
            if now - eth_last_print >= 30:
                ec = fetch_candles("ETHUSDT", INTERVAL, 3)
                if ec:
                    df_e = pd.DataFrame(ec, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                    df_e["close"] = pd.to_numeric(df_e["close"])
                    ep = float(df_e["close"].iloc[-1])
                    pp = float(df_e["close"].iloc[-2])
                    logger.info(f"🟡 ETHUSDT {ep:.2f} ({(ep - pp) / pp * 100:+.2f}%)")
                eth_last_print = now

            # ── A cada novo candle de 5min ────────────────────────────────────
            cur_ts = int(now // CANDLE_SECONDS) * CANDLE_SECONDS
            if cur_ts > last_ts:
                last_ts = cur_ts
                load_live_config()

                saldo = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                logger.info(f"💰 Saldo: ${saldo:.2f} | Capital: ~${saldo * RISK_PER_TRADE:.2f}")

                
                for symbol in SYMBOLS:
                    # [INSERIR AQUI]
                    # --- MODO INTELIGENTE: COMANDANTE 3.0 ---
                    mtf = None

                    # FIX #2a: busca MTF com tratamento de falha explícito.
                    try:
                        mtf = fetch_mtf_context(symbol)
                    except Exception as e:
                        logger.error(f"Erro ao buscar contexto MTF: {e}")
                        mtf = None

                    # FIX #2b: se mtf é None OU dados inválidos, pula o símbolo com segurança.
                    # Sem isso: AttributeError em mtf.h1_slope e NameError em macro_forte.
                    if mtf is None or (not mtf.h1_ok and not mtf.m15_ok):
                        logger.warning(f"⚠️ MTF indisponível para {symbol} — pulando ciclo.")
                        continue

                    # ── Grava mtf_cache.json antes de qualquer decisão de modo ──────────
                    # Fix: antes era gravado só dentro do bloco de entradas, então em
                    # STANDBY ou ATR baixo o dashboard nunca recebia o modo atualizado.
                    try:
                        _db_dir   = os.path.join(ROOT_DIR, "app", "database")
                        _mtf_file = _pl.Path(_db_dir) / "mtf_cache.json"
                        _mtf_file.parent.mkdir(parents=True, exist_ok=True)
                        _mtf_file.write_text(_json.dumps({
                            "symbol":    symbol,
                            "ts":        int(_time.time()),
                            "h1_ema50":  float(mtf.h1_ema50),
                            "h1_ema200": float(mtf.h1_ema200),
                            "h1_rsi":    float(mtf.h1_rsi),
                            "h1_slope":  float(mtf.h1_slope),
                            "h1_ok":     bool(mtf.h1_ok),
                            "m15_ema20": float(mtf.m15_ema20),
                            "m15_ema50": float(mtf.m15_ema50),
                            "m15_slope": float(mtf.m15_slope),
                            "m15_ok":    bool(mtf.m15_ok),
                        }, indent=2), encoding="utf-8")
                    except Exception as _e_mtf:
                        logger.error(f"Erro ao salvar mtf_cache.json: {_e_mtf}")

                    macro_forte = mtf.h1_ema50 > mtf.h1_ema200
                    forca_15m   = mtf.m15_ema20 > mtf.m15_ema50

                    # FIX #3: limiar de slope normalizado pelo preço (era valor absoluto).
                    # Com ETH a $3500, abs(slope) < 0.02 nunca ativa STANDBY.
                    # Agora usamos 0.05% do EMA50 como limiar relativo.
                    _slope_pct = abs(mtf.h1_slope) / mtf.h1_ema50 if mtf.h1_ema50 > 0 else 1.0
                    # Identifica lateralização (Slope das médias muito baixo)
                    if _slope_pct < 0.0005:
                        trade_mode, score_min = "STANDBY", 999  # score 999 garante que nunca entre
                    elif macro_forte and forca_15m:
                        trade_mode, score_min = "PUMP", 2
                    elif not macro_forte and mtf.h1_rsi < 40:
                        trade_mode, score_min = "REVERSAL", 3
                    else:
                        trade_mode, score_min = "BREAKOUT", 3

                    logger.info(f"🤖 [Modo Comandante] {symbol} está em {trade_mode}")

                    # Se estiver em STANDBY, simplesmente não analisa nada
                    if trade_mode == "STANDBY":
                        logger.info(f"🛡️ {symbol} em lateralização. Preservando capital.")
                        continue   
                    # [FIM DA INSERÇÃO]
                    if symbol in positions:
                        continue
                    if time.time() < cooldown_until.get(symbol, 0):
                        logger.info(f"🧊 {symbol} cooldown {int(cooldown_until[symbol] - time.time())}s")
                        continue
                    if len(positions) >= MAX_CONCURRENT_TRADES:
                        continue

                    logger.info(f"🔍 Analisando {symbol}")

                    # ── Busca candles 5min ────────────────────────────────────
                    candles = fetch_candles(symbol, INTERVAL, 300)
                    if not candles or len(candles) < 60:
                        continue

                    df = pd.DataFrame(candles, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                    for col in ["open", "high", "low", "close", "volume"]:
                        df[col] = pd.to_numeric(df[col], errors="coerce")
                    df.dropna(inplace=True)
                    price = float(df["close"].iloc[-1])

                    if not has_enough_volatility(df, price):
                        logger.info(f"😴 {symbol} ATR baixo"); continue
                    if not has_enough_volume(df):
                        logger.info(f"💤 {symbol} volume baixo"); continue

                    notional = saldo * RISK_PER_TRADE
                    if notional <= 0 or notional < MIN_ORDER_USDT:
                        logger.warning(f"⚠️ {symbol} notional insuficiente: ${notional:.2f}"); continue

                    # ── Calcula indicadores do 5min ───────────────────────────
                    rsi_val     = float(calculate_rsi(df["close"]).iloc[-1])
                    ema20_val   = float(calculate_ema(df["close"], 20).iloc[-1])
                    ema50_val   = float(calculate_ema(df["close"], 50).iloc[-1])
                    ema200_val  = float(calculate_ema(df["close"], 200).iloc[-1])
                    atr_val     = float(calculate_atr(df).iloc[-1])
                    atr_pct_val = (atr_val / price * 100) if price > 0 else 0.0
                    macd_line, _, macd_histogram = calculate_macd(df["close"])
                    macd_hist_val = float(macd_histogram.iloc[-1])
                    vol_ratio_val = (
                        df["volume"].iloc[-1] / df["volume"].rolling(20).mean().iloc[-1]
                        if df["volume"].rolling(20).mean().iloc[-1] > 0 else 1.0
                    )
                    rev_score = score_reversal(df, mode=trade_mode)

                    # ── v6.6: Busca e cacheia contexto MTF (1h + 15min) ───────
                    mtf = fetch_mtf_context(symbol)
                    # mtf_cache.json já salvo no bloco do Comandante acima

                    # Enriquece raw_indicators com valores MTF para auditoria no banco
                    raw_indicators = {
                        "rsi":         rsi_val,
                        "ema20":       ema20_val,
                        "ema50":       ema50_val,
                        "ema200":      ema200_val,
                        "atr_pct":     atr_pct_val,
                        "macd_hist":   macd_hist_val,
                        "vol_ratio":   vol_ratio_val,
                        "score":       rev_score,
                        # MTF
                        "h1_ema50":    mtf.h1_ema50,
                        "h1_ema200":   mtf.h1_ema200,
                        "h1_rsi":      mtf.h1_rsi,
                        "h1_slope":    mtf.h1_slope,
                        "m15_ema20":   mtf.m15_ema20,
                        "m15_ema50":   mtf.m15_ema50,
                        "m15_slope":   mtf.m15_slope,
                    }

                    # ── Sinal PUMP ────────────────────────────────────────────
                    if trade_mode == "PUMP" and is_market_trending_up(df) and detect_pump(df):
                        if avoid_buying_top(df):
                            logger.info(f"🚫 TOP EVITADO {symbol}")
                            continue

                        # MTF para PUMP: só verifica 1h (15min bypassa)
                        mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="PUMP")
                        if not mtf_ok:
                            logger.warning(f"🚫 PUMP {symbol} bloqueado pelo MTF: {mtf_reason}")
                            continue

                        safe, reason = is_market_safe(price, raw_indicators, mode="PUMP")
                        if not safe:
                            logger.warning(f"🚫 PUMP {symbol} bloqueado: {reason}")
                            continue

                        logger.info(
                            f"🚀 PUMP {symbol} @{price:.2f} | "
                            f"1h EMA50={mtf.h1_ema50:.2f}/EMA200={mtf.h1_ema200:.2f}"
                        )
                        _execute_buy(symbol, notional, price, "PUMP", positions, raw_indicators)
                        continue

                    # ── Sinal BREAKOUT (v6.7) ────────────────────────────────
                    # Captura rompimentos de recuperação onde:
                    #   • 5min: preço rompe resistência com volume
                    #   • 15min: EMA20 > EMA50 (momentum positivo)
                    #   • 1h: EMA50 > EMA200 (não em bear macro) — slope IGNORADO
                    # ATR_MIN_PCT_BREAKOUT=0.001: avalia mesmo em mercados comprimidos
                    # (pump de 19:15 foi bloqueado por ATR baixo antes do sinal ser avaliado)
                    atr_val_now = calculate_atr(df).iloc[-1]
                    atr_pct_now = (atr_val_now / price * 100) if price > 0 else 0.0
                    breakout_volatility_ok = atr_pct_now >= ATR_MIN_PCT_BREAKOUT * 100
                    if not breakout_volatility_ok:
                        logger.info(f"😴 {symbol} ATR {atr_pct_now:.3f}% abaixo do mínimo BREAKOUT {ATR_MIN_PCT_BREAKOUT*100:.2f}%")
                    is_bo, resistance = detect_breakout(df, mtf) if breakout_volatility_ok else (False, 0.0)
                    if trade_mode == "BREAKOUT" and is_bo and symbol not in positions:
                        mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="BREAKOUT")
                        if not mtf_ok:
                            logger.warning(f"🚫 BREAKOUT {symbol} bloqueado pelo MTF: {mtf_reason}")
                        else:
                            # FIX #5: BREAKOUT deve usar mode="REVERSAL" no is_market_safe.
                            # mode="PUMP" bypassava filtros de RSI e EMA20<EMA50 indevidamente.
                            safe, reason = is_market_safe(price, raw_indicators, mode="REVERSAL")
                            if not safe:
                                logger.warning(f"🚫 BREAKOUT {symbol} bloqueado: {reason}")
                            else:
                                logger.info(
                                    f"⚡ BREAKOUT {symbol} @${price:.2f} | "
                                    f"resist=${resistance:.2f} | "
                                    f"RSI={rsi_val:.1f} | "
                                    f"vol={vol_ratio_val:.1f}x | "
                                    f"EMA20(15m)={mtf.m15_ema20:.2f}/EMA50(15m)={mtf.m15_ema50:.2f}"
                                )
                                _execute_buy(
                                    symbol, notional, price,
                                    f"BREAKOUT(resist={resistance:.2f})",
                                    positions, raw_indicators,
                                )
                                continue

# ── Sinal REVERSÃO ────────────────────────────────────────
                    if trade_mode == "REVERSAL":
                        score_min = _effective_score_min(symbol)
                        in_penalty = _in_stop_penalty(symbol)

                        # Log de contexto MTF junto com o score do 5min
                        logger.info(
                            f"📊 {symbol} | score={rev_score}/{score_min} | "
                            f"RSI(5m)={rsi_val:.1f} | "
                            f"EMA20(5m)={ema20_val:.2f}/EMA50(5m)={ema50_val:.2f} | "
                            f"EMA50(1h)={mtf.h1_ema50:.2f}/EMA200(1h)={mtf.h1_ema200:.2f} | "
                            f"EMA20(15m)={mtf.m15_ema20:.2f}/EMA50(15m)={mtf.m15_ema50:.2f}"
                        )

                        if rev_score >= score_min:

                            # ── v6.6: FILTRO MTF — veto dos TFs superiores ────
                            mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="REVERSAL")
                            if not mtf_ok:
                                logger.warning(
                                    f"🚫 REVERSÃO {symbol} bloqueada pelo MTF: {mtf_reason}"
                                )
                                continue

                            # ── Filtro de sanidade do 5min (is_market_safe) ───
                            safe, reason = is_market_safe(
                                price,
                                raw_indicators,
                                mode="REVERSAL",
                                after_stop_cooldown=in_penalty,
                            )
                            if not safe:
                                logger.warning(f"🚫 REVERSÃO {symbol} bloqueada: {reason}")
                                continue

                            logger.info(
                                f"🔄 REVERSÃO {symbol} @{price:.2f} | score={rev_score} | "
                                f"MTF ✅ | 1h slope={mtf.h1_slope:.2f} | "
                                f"15m slope={mtf.m15_slope:.4f}"
                            )
                            _execute_buy(
                                symbol, notional, price,
                                f"REVERSÃO(score={rev_score})",
                                positions, raw_indicators,
                            )
                        else:
                            logger.info(f"⌛ Score insuficiente {symbol} ({rev_score}/{score_min})")
                  

            time.sleep(POSITION_CHECK_INTERVAL)

        except KeyboardInterrupt:
            logger.info("⛔ Bot encerrado pelo usuário.")
            raise
        except Exception as e:
            logger.exception(f"❌ ERRO no loop: {e}")
            time.sleep(10)


# ══════════════════════════════════════════════════════════════════════════════
# 🚀 ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    run_bot()