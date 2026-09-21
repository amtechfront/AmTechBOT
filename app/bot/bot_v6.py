# ==============================================================================
# TRADING BOT v6.7 ETH — TRADER_BOT/app/bot/bot_v6.py (MULTIUSUÁRIO v2)
# Rodar: python bot/bot_v6.py --user <username>
#
# ⚠️ MODIFICAÇÕES APLICADAS (REATIVAÇÃO):
#   1. PUMP_TICK (vertical) — REATIVADO (linha ~1374)
#   2. PUMP (candle-close) — REATIVADO (linha ~1505)  
#   3. REVERSAL — REATIVADO (linha ~1560)
#   4. RSI bloqueio PUMP: 62 → 75 (linha ~1085)
#   5. RSI vertical: 85 → 92 (linha ~1070)
#   6. BREAKOUT removido (já estava)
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
from decimal import Decimal, ROUND_DOWN
import threading
import logging
import logging.handlers
import os
import sys
import time

# ── Força UTF-8 no stdout/stderr (Windows usa cp1252 por padrão quando
#    o processo é iniciado sem terminal — causa escape de emojis nos logs)
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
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
from app.telegram_trade_notify import notify_buy, notify_sell
from app.indicators import (
    calc_rsi, calc_ema, calc_bollinger, calc_atr, calc_macd, calc_adx, calc_bb_width,
)
from app.bot.bot_signals import (
    MtfContext, is_higher_tf_aligned, calcular_scores_modo,
    atualizar_pesos_por_performance, definir_modo_operacional, get_mode_weights,
    is_market_trending_up, is_market_weak, has_enough_volatility, has_enough_volume,
    avoid_buying_top, is_near_range_top, detect_pump, detect_pump_vertical,
    is_overextended_from_tick_low,
    detect_breakout, score_reversal,
    ATR_MIN_PCT, ATR_MIN_PCT_BREAKOUT, VOLUME_MIN_RATIO,
    ANTI_TOP_DIST_EMA, ANTI_TOP_MOVE_5C,
    RANGE_TOP_LOOKBACK_CANDLES, RANGE_TOP_DIST_PCT,
    BREAKOUT_SCORE_MIN, BREAKOUT_RESISTANCE_BARS, BREAKOUT_MARGIN,
    BREAKOUT_VOL_MULT, BREAKOUT_RSI_MIN, BREAKOUT_RSI_MAX,
    MOMENTUM_WEAK_LOOKBACK, MOMENTUM_WEAK_RATIO,
    MOMENTUM_WEAK_TRIGGER_ADJUST, MOMENTUM_WEAK_RATCHET_ADJUST,
    VELOCITY_CRASH_THRESHOLD,
    VELOCITY_CRASH_ATR_REFERENCE_PCT, VELOCITY_CRASH_ADJUST_MIN, VELOCITY_CRASH_ADJUST_MAX,
)
# Confirmação por IA — auxiliar, não-bloqueante, desligada por padrão
# (AI_CONFIRM_ENABLED=0). Ver bot_ai_confirm.py pro porquê do desenho.
from app.bot.bot_ai_confirm import get_ai_confirmation_async, AI_CONFIRM_TIMEOUT_S, AI_CONFIRM_ENABLED, AI_FAILSAFE_RISK_MULTIPLIER
from app.api.bybit_api import fetch_candles, get_balance, place_market_order, cancel_all_orders, get_position, get_symbol_info, get_symbol_price, fetch_market_intelligence, get_order_fill, get_recent_buy_avg_price

# ══════════════════════════════════════════════════════════════════════════════
# 🧠 COMANDANTE v2 — Scores de confiança + histerese + pesos por performance
# ══════════════════════════════════════════════════════════════════════════════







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
    # Rotação diária — ANTES era FileHandler puro, crescia pra sempre (60k+
    # linhas travando a máquina ao abrir). Agora: à meia-noite, o bot.log
    # atual é renomeado pra bot.log.2026-07-22 (arquivado) e um bot.log novo
    # e vazio começa. Mantém 14 dias de histórico arquivado, depois apaga
    # sozinho (backupCount) — dá pra ajustar esse número se quiser guardar
    # mais ou menos tempo.
    fh = logging.handlers.TimedRotatingFileHandler(
        os.path.join(LOG_DIR, "bot.log"),
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
    )
    fh.suffix = "%Y-%m-%d"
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
MIN_PROFIT_TO_TRAIL     = 0.016    # ← OTIMIZADO Monte Carlo (era 0.015)
STOP_LOSS_PERCENT       = 0.013    # ← OTIMIZADO Monte Carlo (era 0.015)
MAX_CONCURRENT_TRADES   = 1
COOLDOWN_AFTER_STOP     = 360
# Cooldown curto após saída via BREAKEVEN (lucro pequeno/rápido) — evita
# recomprar o mesmo símbolo minutos depois, no topo do mesmo pump que acabou
# de reverter. Mais curto que o de STOP porque não foi uma perda, só uma
# pausa pra não perseguir o rabo do movimento anterior.
COOLDOWN_AFTER_BREAKEVEN = 240
STOP_COOLDOWN_PENALTY   = 3600
TAKE_PROFIT_PARTIAL_PCT = 0.025
# ERA 0.50 — com capital de risco pequeno (visto no log real: ~$16-40),
# fatiar meio a meio deixa tanto a parcial quanto o resto perigosamente perto
# de MIN_ORDER_USDT (abaixo). 0.35 protege uma fatia menor mas garante mais
# margem contra o mínimo dos dois lados. Ajustável via user_data["tp_partial_qty"].
TAKE_PROFIT_PARTIAL_QTY = 0.35
MIN_CAPITAL_FOR_PUMP    = 20.0
MIN_ORDER_USDT          = 10.0

# ── Filtro de TOPO DE RANGE (máxima recente) ──────────────────────────────────
# avoid_buying_top() só pega spike rápido (EMA20 + 5 candles). Não pega o
# padrão "preço voltou pro topo de um range lateral que já rejeitou antes" —
# caso real: PUMP_TICK score=98/100 comprou a $1769.92, bem perto da máxima
# das últimas 3h (~$1777), dentro de um mercado em lateralização de 5h+.
# Esse filtro bloqueia compra perto da máxima recente, independente do score.

# ── Limite de extensão para o gate PUMP VERTICAL ──────────────────────────────
# RSI "fresco" (ver detect_pump_vertical) não garante que o preço não esteja
# já muito esticado em relação à EMA50 de 1h. Caso real: entrada @1929.85 com
# RSI=65 fresco, mas h1_ema50 já em 1844.20 (4.6% abaixo) — mercado exaurido,
# resultou em VELOCITY_STOP de -2.08%. RSI mede sequência de candles recentes,
# não distância estrutural da média — são medidas diferentes e complementares.
VERTICAL_MAX_EXT_H1_EMA50 = 0.03   # bloqueia se preço está >3% acima da EMA50 1h
REVERSAL_SCORE_MIN      = 4      # ← ENDURECIDO (era 3): exige mais confluência p/ entrar
REVERSAL_SCORE_MIN_AFTER_STOP = 6  # ← ENDURECIDO (era 5): ainda mais rígido após loss
CANDLE_SECONDS          = 300
POSITION_CHECK_INTERVAL = 15
ORDER_RETRY_ATTEMPTS    = 3
ORDER_RETRY_DELAY       = 2
DEFAULT_QTY_STEP        = 0.00001

# ── v6.5: Gestão de risco dinâmica ────────────────────────────────────────────
# ── v6.7: BREAKOUT — parâmetros otimizados via backtest (50k candles) ────────

BREAKEVEN_TRIGGER_PCT   = 0.009    # ← valor padrão; sobrescrito por load_live_config() (config do usuário)
BREAKEVEN_FEE_BUFFER    = 0.008    # era 0.006 — cobre taxa roundtrip (0.4%) + slippage
# observado no log (~0.2-0.3% em mercado rápido) + folga líquida real.
# BREAKEVEN_TRIGGER_MIN_PCT (abaixo) agora é sempre >= este valor, pra nunca
# armar o breakeven com o stop já acima do preço atual (ver nota ali).

# Taxa taker do spot da Bybit: 0.10% por lado no nível padrão (sem VIP/desconto).
# Aplicada nos dois lados do trade (compra + venda) no cálculo de PnL reportado.
# Confira o seu nível na Bybit (Taxas da conta) e ajuste aqui se for diferente.
# (Antes estava 0.002 = taxa da CoinEx, que inflava o custo nos relatórios.)
FEE_RATE_PER_SIDE = 0.001

def _calc_pnl_net(buy_price: float, exit_price: float, qty: float) -> tuple[float, float]:
    """
    Calcula PnL líquido (já descontando taxa taker de compra + venda).
    Retorna (pnl_usd, pnl_pct).
    """
    notional_buy  = buy_price  * qty
    notional_sell = exit_price * qty
    fee_total     = (notional_buy + notional_sell) * FEE_RATE_PER_SIDE
    pu = (notional_sell - notional_buy) - fee_total
    pp = (pu / notional_buy) * 100 if notional_buy > 0 else 0.0
    return pu, pp
ATR_STOP_MULTIPLIER     = 2.2      # ← OTIMIZADO Monte Carlo (era 1.5)
ATR_STOP_MAX_FACTOR     = 2.0

# ── Breakeven dinâmico (trigger por ATR + nível em ratchet) ─────────────────
# Trigger: o valor configurado pelo usuário (BREAKEVEN_TRIGGER_PCT, vindo do
# slider) é a BASE/âncora — o ATR só MODULA essa base pra cima ou pra baixo,
# dentro de uma faixa limitada. Isso corrige a v1 desta feature, que ignorava
# o slider do usuário e usava só limites fixos (0.3%–2.0%) — mudar o slider
# não tinha efeito nenhum no comportamento real.
BREAKEVEN_ATR_REFERENCE_PCT = 0.006   # ATR% "normal" de referência p/ ETH 5min (~0.6%)
BREAKEVEN_ATR_ADJUST_MIN    = 0.6     # nunca menos que 60% do valor configurado
BREAKEVEN_ATR_ADJUST_MAX    = 1.6     # nunca mais que 160% do valor configurado
BREAKEVEN_TRIGGER_MIN_PCT   = 0.010   # piso de segurança — DEVE ser >= BREAKEVEN_FEE_BUFFER (0.9%).
# BUG REAL encontrado no log: quando trigger_din < FEE_BUFFER, o breakeven
# arma com be_price ACIMA do preço atual (ex: 29/jul 21:20 — trigger 0.30%,
# floor em 0.6% de buffer — o stop nasce furado e vende no prejuízo no tick
# seguinte, apesar do rótulo "BREAKEVEN"). Casos: 29/jul 21:20, 08/ago 08:05,
# 20/ago 22:15 — todos com trigger_din no piso antigo (0.3%) < FEE_BUFFER.
BREAKEVEN_TRIGGER_MAX_PCT   = 0.050   # teto de segurança absoluto (alinhado ao validate_config)
# Nível: depois de ativo, o próprio stop de breakeven sobe (ratchet) seguindo
# max_price com uma distância ATR. AJUSTADO após incidente real (ETH ATR baixo
# ~0.38% do preço + multiplicador 1.1x = colchão de $6.90, estourado por uma
# correção normal de 0.64% — venda prematura sem reversão de tendência real).
# Agora usa o MESMO multiplicador do trailing normal (ATR_STOP_MULTIPLIER,
# 2.2x) por padrão, e nunca deixa a distância cair abaixo de
# BREAKEVEN_RATCHET_MIN_PCT do preço de compra — mesmo com ATR muito baixo
# (mercado parado), garante um colchão mínimo contra ruído.
BREAKEVEN_RATCHET_ATR_MULTIPLIER = ATR_STOP_MULTIPLIER  # 2.2x — alinhado ao trailing, não mais 1.1x
BREAKEVEN_RATCHET_MIN_PCT        = 0.006  # piso: nunca menos que 0.6% de colchão, mesmo com ATR baixo
# Buffer de confirmação: o ratchet só começa a apertar de verdade depois que o
# preço já subiu esse tanto ALÉM do preço de trigger do breakeven — evita
# "colar" o stop assim que o breakeven acaba de ativar (janela de respiro).
#
# AJUSTADO 21/ago, com base em análise de expectância: ganho médio real
# $0.07 (0.28%) vs perda média $0.28 (0.91%) — razão de 0.26x, muito abaixo
# do ~0.76x mínimo pra winrate de 47% empatar. A maioria dos trades
# vencedores nunca andava os 0.4% extras necessários pra o ratchet começar
# a proteger lucro além do piso de taxa — saíam travados no mínimo possível
# (+0.03% a +0.19%). Reduzido pra 0.15% — ainda dá espaço pra não "colar"
# no primeiro tick, mas deixa o trailing começar a capturar lucro bem mais
# cedo em vez de exigir quase o dobro do trigger de breakeven de sobra.
BREAKEVEN_RATCHET_ARM_BUFFER_PCT = 0.0008  # era 0.0015 — log mostrou maioria dos
# exits saindo em +0.01% a +0.28% (na FLOOR, não no ratchet) porque o preço
# raramente rodava 0.15% além do trigger antes de reverter. Reduzido pra
# deixar o ratchet começar a proteger lucro quase assim que o breakeven arma.

# ── v6.6: Multi-Timeframe ─────────────────────────────────────────────────────
MTF_1H_CANDLES          = 100    # ~4 dias de contexto no 1h
MTF_15M_CANDLES         = 96     # 24h de contexto no 15min
MTF_CACHE_TTL           = 30    # segundos — reutiliza cache se < 1 candle de 5min passou
                                 # (evita chamar API de 1h e 15min a cada tick de 15s)

# Estado em memória
eth_last_print:   float = 0.0
cooldown_until:   dict  = {}
stop_penalty_until: dict = {}

# ── Tick PUMP: modo atual por símbolo e cache de candles 5min ────────────────
# Permite que detect_pump() rode a cada tick (15s) quando o Comandante
# classificou o mercado como PUMP, sem esperar a virada do candle de 5min.
_current_mode:   dict = {}   # { symbol: "PUMP" | "REVERSAL" | "BREAKOUT" | "STANDBY" }
_candle_cache:   dict = {}   # { symbol: { "ts": float, "candles": list } }
CANDLE_CACHE_TTL = 20        # segundos — renova cache só se o dado tiver > 20s


# ── Cache de MTF por símbolo ───────────────────────────────────────────────────
# Estrutura: { symbol: { "ts": float, "ctx": MtfContext } }
_mtf_cache: dict = {}
MTF_STATUS_CACHE = {
    "m15_ema20": 0.0, "m15_ema50": 0.0,
    "h1_ema50": 0.0, "h1_ema200": 0.0
}


def _save_ai_state(symbol: str, mode: str, ai_result: Optional[dict], thinking: bool = False) -> None:
    """
    Persiste o último veredito da IA no mesmo mtf_cache.json que o Comandante
    já usa pro dashboard — assim o card do Comandante consegue mostrar
    "o que a IA achou" sem precisar de arquivo/endpoint novo.

    Chamado em DOIS momentos:
      1. thinking=True, logo ao disparar get_ai_confirmation_async() — o
         dashboard mostra "ANALISANDO..." enquanto espera.
      2. thinking=False (padrão), depois do `.get()` — grava o resultado
         final (ou None se todos os provedores falharam/deram timeout).
    """
    try:
        _db_dir = os.path.join(ROOT_DIR, "app", "database")
        _mtf_file = _pl.Path(_db_dir) / "mtf_cache.json"
        _mtf_file.parent.mkdir(parents=True, exist_ok=True)
        _current = _json.loads(_mtf_file.read_text(encoding="utf-8")) if _mtf_file.exists() else {}
        _current["ai_state"] = {
            "symbol":     symbol,
            "mode":       mode,
            "ts":         time.time(),
            "thinking":   thinking,
            "verdict":    ai_result["verdict"]         if ai_result else None,
            "confidence": ai_result["confidence"]      if ai_result else None,
            "risk_multiplier": ai_result["risk_multiplier"] if ai_result else None,
            "reason":     ai_result.get("reason", "")  if ai_result else "",
            "provider":   ai_result.get("provider", "")if ai_result else "",
            "responded":  ai_result is not None,
        }
        _mtf_file.write_text(_json.dumps(_current, indent=2), encoding="utf-8")
    except Exception as _e_ai_state:
        logger.warning(f"⚠️ Erro ao salvar ai_state no mtf_cache.json: {_e_ai_state}")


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


# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  LOAD CONFIG
# ══════════════════════════════════════════════════════════════════════════════
def load_live_config() -> None:
    global STOP_LOSS_PERCENT, MIN_PROFIT_TO_TRAIL
    global TAKE_PROFIT_PARTIAL_PCT, TAKE_PROFIT_PARTIAL_QTY, RISK_PER_TRADE
    global BREAKEVEN_TRIGGER_PCT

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

        STOP_LOSS_PERCENT       = _safe_float(user_data.get("stop_loss"),             0.013)  # ← OTIMIZADO
        MIN_PROFIT_TO_TRAIL     = _safe_float(user_data.get("min_profit_to_trail"),   0.016)  # ← OTIMIZADO
        TAKE_PROFIT_PARTIAL_PCT = _safe_float(user_data.get("tp_partial_pct"),        0.025)
        TAKE_PROFIT_PARTIAL_QTY = _safe_float(user_data.get("tp_partial_qty"),        0.35)
        RISK_PER_TRADE          = _safe_float(user_data.get("risk_per_trade"),        0.95)
        BREAKEVEN_TRIGGER_PCT   = _safe_float(user_data.get("breakeven_trigger_pct"), 0.009)

        logger.info(
            f"⚙️ Config: stop={STOP_LOSS_PERCENT*100:.1f}% "
            f"trail={MIN_PROFIT_TO_TRAIL*100:.1f}% "
            f"breakeven={BREAKEVEN_TRIGGER_PCT*100:.1f}% "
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
    Stop inicial FIXO em STOP_LOSS_PERCENT (1.3%) — espelhando exatamente o backtest
    que gerou +357% / PF 4.95.

    O ATR×2.2 é usado APENAS no trailing stop (após MIN_PROFIT_TO_TRAIL atingido),
    nunca no stop de entrada. Usar ATR dinâmico na entrada expandia o risco inicial
    para até 2.6% (ATR_STOP_MAX_FACTOR×1.3%), causando stops como o pior trade -19.94%.
    """
    return round(buy_price * (1 - STOP_LOSS_PERCENT), 6)


# ══════════════════════════════════════════════════════════════════════════════
# 🏦 EXCHANGE HELPERS
# ══════════════════════════════════════════════════════════════════════════════
_STEP_SIZE_CACHE: dict[str, float] = {}


def get_step_size(symbol: str) -> float:
    # Cacheado: stepSize de um par não muda em runtime, e antes essa era uma
    # chamada de rede (get_symbol_info) repetida em TODA venda — inclusive no
    # caminho fast=True do VELOCITY CRASH, contribuindo para os 4-6s de atraso
    # entre detecção e execução vistos no log (3 chamadas de API em série).
    if symbol in _STEP_SIZE_CACHE:
        return _STEP_SIZE_CACHE[symbol]
    try:
        info = get_symbol_info(API_KEY, API_SECRET, symbol)
        if info and "stepSize" in info:
            step = float(info["stepSize"])
            _STEP_SIZE_CACHE[symbol] = step
            return step
    except Exception as e:
        logger.warning(f"stepSize {symbol}: {e}")
    return DEFAULT_QTY_STEP


def round_qty(qty: float, step: float) -> float:
    """
    Arredonda `qty` PARA BAIXO no múltiplo de `step`, sem erro de float.

    BUG CORRIGIDO: a versão anterior deduzia as casas decimais de str(step).
    Para step=0.00001, str() devolve '1e-05' (sem ponto), as casas viravam 0 e
    round(0.00854, 0) = 0.0 — a venda abortava com "qty=0 após step" e o
    bot nunca conseguia sair da posição. Decimal não tem esse problema.
    """
    if step <= 0:
        return qty
    d_step = Decimal(str(step))
    return float((Decimal(str(qty)) / d_step).to_integral_value(rounding=ROUND_DOWN) * d_step)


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
def place_sell_with_retry(symbol: str, qty_intended: float, fast: bool = False) -> tuple[bool, float]:
    """
    fast=True pula: (1) safe_cancel_orders()+sleep(0.5), e (2) a consulta de
    posição real na exchange (get_real_position_qty) — cada uma é um round-trip
    de rede à CoinEx. Log mostrou 4-6s consistentes entre VELOCITY CRASH e
    VELOCITY EXIT em TODOS os casos, mesmo após o fix anterior — porque aquele
    fix só removia o sleep local; as 2 chamadas de API em série antes da
    venda (get_step_size + get_real_position_qty) continuavam lá. get_step_size
    agora é cacheado (não muda em runtime). Em modo fast, confia na quantidade
    que o bot já tem localmente (pos["quantity"]) em vez de reconsultar —
    aceitável porque o objetivo aqui é sair o mais rápido possível; um
    pequeno desalinhamento de qty (ex: já vendeu parcial via TP) é resolvido
    pelo próprio round_qty/min() se ainda quisermos ser conservadores.
    """
    if not fast:
        safe_cancel_orders(symbol)
        time.sleep(0.5)
    step = get_step_size(symbol)

    if fast:
        real = qty_intended
    else:
        real = get_real_position_qty(symbol)
        if real <= 0:
            logger.warning(f"⚠️ {symbol}: posição real = 0")
            return False, 0.0

    sell = round_qty(min(qty_intended, real), step)
    if sell <= 0:
        logger.error(
            f"❌ {symbol}: qty=0 após step [v6.8-roundfix] "
            f"(intended={qty_intended!r}, real={real!r}, step={step!r}, fast={fast})"
        )
        # Nunca ficar preso numa posição por causa do step: tenta com 6 casas
        # (precisão máxima que place_market_order envia). Se a Bybit recusar,
        # o retCode/retMsg real aparece no log e o retry normal segue.
        sell = round_qty(min(qty_intended, real), 1e-6)
        if sell <= 0:
            return False, 0.0
        logger.warning(f"⚠️ {symbol}: usando qty de fallback {sell} (step ignorado)")

    for attempt in range(1, ORDER_RETRY_ATTEMPTS + 1):
        try:
            resp = place_market_order(API_KEY, API_SECRET, symbol, sell, "sell")
            sell_id = (resp or {}).get("result", {}).get("orderId") if resp else None
            if resp and resp.get("retCode") == 0 and sell_id:
                # Ordem aceita: retorna já, sem retry (evita vender duas vezes).
                fill = get_order_fill(API_KEY, API_SECRET, symbol, sell_id)
                ep = (fill or {}).get("avg_price") or get_symbol_price(symbol) or 0.0
                return True, float(ep)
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
# 📈 INDICADORES TÉCNICOS (5min) — importados de app.indicators (fonte única)
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
# 🔍 FILTROS DE MERCADO (5min)
# ══════════════════════════════════════════════════════════════════════════════












# ══════════════════════════════════════════════════════════════════════════════
# 📡 SINAIS (5min)
# ══════════════════════════════════════════════════════════════════════════════








# ══════════════════════════════════════════════════════════════════════════════
# 💰 COMPRA
# ══════════════════════════════════════════════════════════════════════════════
def _execute_buy(symbol: str, notional: float, price: float,
                 mode: str, positions: dict,
                 raw_indicators: dict | None = None) -> None:
    
    # ── Validações e formatação ──────────────────────────────────────────────
    notional = round(notional, 2)
    
    min_notional = 10.0
    if notional < min_notional:
        logger.error(f"❌ Notional mínimo: ${notional:.2f} < ${min_notional:.2f} USDT")
        return
    
    if notional <= 0:
        logger.error(f"❌ Notional inválido: ${notional:.2f}")
        return
    
    logger.info(f"📊 Enviando ordem BUY: ${notional:.2f} USDT @ ~${price:.2f}")
    
    resp = place_market_order(API_KEY, API_SECRET, symbol, notional, "buy")

    order_id = (resp or {}).get("result", {}).get("orderId") if resp else None
    if resp and resp.get("retCode") == 0 and order_id:
        # Bybit v5: a resposta só traz o orderId — preço/qtd reais vêm da consulta.
        fill = get_order_fill(API_KEY, API_SECRET, symbol, order_id)
        if fill and fill["qty_net"] > 0:
            qty = fill["qty_net"]
            bp  = fill["avg_price"] or price
        else:
            # A compra JÁ FOI EXECUTADA na exchange. Nunca abortar aqui: sem
            # registrar a posição o bot perde stop/trailing. Usa saldo real
            # (ou estimativa) e deixa o sync_position corrigir depois.
            qty = get_real_position_qty(symbol)
            if qty <= 0:
                qty = notional / price * 0.999
            bp = price
            logger.critical(
                f"🚨 Compra {symbol} aceita (orderId={order_id}) mas preenchimento "
                f"não confirmado — registrando posição com qty={qty:.6f} @ ${bp:.2f} "
                f"(estimado). CONFIRA na corretora."
            )

        trade_ref = f"{symbol}-{int(time.time())}"

        atr_pct = (raw_indicators or {}).get("atr_pct", 0.0)
        dyn_stop = _calc_dynamic_stop(bp, atr_pct)
        dyn_stop_pct = (1 - dyn_stop / bp) * 100

        positions[symbol] = {
            "buy_price": bp,
            "quantity": qty,
            "max_price": bp,
            "mode": mode,
            "trailing_active": False,
            "tp_partial_done": False,
            "trade_ref": trade_ref,
            "breakeven_active": False,
            "dynamic_stop": dyn_stop,
        }

        logger.info(
            f"🟢 BUY {symbol} | {mode} | @${bp:.2f} | {qty:.6f} ETH | ${qty*bp:.2f} "
            f"| stop ATR: ${dyn_stop:.2f} (-{dyn_stop_pct:.2f}%) | trade_ref={trade_ref}"
        )

        try:
            sent = notify_buy(
                username=CTX.username, symbol=symbol, price=bp, qty=qty,
                total_usdt=qty * bp, strategy=mode,
            )
            if sent:
                logger.info(f"📨 Telegram (trade): compra notificada ({symbol}).")
            else:
                logger.warning(
                    f"⚠️ Telegram (trade): notificação de compra NÃO enviada ({symbol}) "
                    f"— confira TELEGRAM_BOT_TOKEN_TRADES/TELEGRAM_CHAT_ID_TRADES no .env."
                )
        except Exception as e:
            logger.warning(f"⚠️ Falha ao notificar compra via Telegram ({symbol}): {e}")

        try:
            _save_single_position(symbol, positions[symbol])
        except Exception as e:
            logger.exception(
                f"⚠️ FALHA AO SALVAR POSIÇÃO NO DISCO/BANCO ({symbol}, trade_ref={trade_ref}) "
                f"— posição está em memória e o bot vai operá-la normalmente, mas um "
                f"restart do processo perderia esse registro. Verifique manualmente: {e}"
            )

        try:
            ind_clean, ind_valid = clean_indicators(raw_indicators or {})
            log_trade_db(
                user_id=CTX.user_id,
                trade_ref=trade_ref,
                symbol=symbol,
                side="BUY",
                price=bp,
                quantity=qty,
                total=qty * bp,
                reason=mode,
                indicators=ind_clean,
                indicators_valid=ind_valid,
            )
        except Exception as e:
            logger.exception(
                f"⚠️ FALHA AO REGISTRAR TRADE NO BANCO ({symbol}, trade_ref={trade_ref}) "
                f"— a compra foi executada na exchange e a posição está sendo gerenciada "
                f"normalmente, mas este trade não aparecerá no historial. "
                f"qty={qty:.6f} preço=${bp:.2f} total=${qty*bp:.2f}: {e}"
            )
        _current_mode[symbol] = "STANDBY"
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
# 🧲 ADOÇÃO DE POSIÇÃO ÓRFÃ (ativo na carteira, sem posição registrada no bot)
# ══════════════════════════════════════════════════════════════════════════════
ADOPT_MIN_USD = 5.0   # abaixo disso é "poeira" (sobras de taxa/arredondamento)


def _adopt_orphan_positions(positions: dict) -> None:
    """
    Chamado no boot. Se há ativo base na carteira acima de ADOPT_MIN_USD e o
    bot não tem posição registrada pra ele, registra uma (com stop/trailing
    normais) em vez de deixar o saldo sem gestão. Preço de entrada: média das
    compras recentes na Bybit; se indisponível, usa o preço atual.
    """
    for symbol in SYMBOLS:
        if symbol in positions:
            continue
        try:
            qty = get_real_position_qty(symbol)
            price = get_current_price(symbol)
            if qty <= 0 or not price or qty * price < ADOPT_MIN_USD:
                continue

            entry = get_recent_buy_avg_price(API_KEY, API_SECRET, symbol, qty)
            src = "histórico de compras"
            if not entry:
                entry, src = price, "preço atual (histórico indisponível)"

            trade_ref = f"{symbol}-ADOPT-{int(time.time())}"
            positions[symbol] = {
                "buy_price": entry,
                "quantity": qty,
                "max_price": max(entry, price),
                "mode": "ADOPTED",
                "trailing_active": False,
                "tp_partial_done": False,
                "trade_ref": trade_ref,
                "breakeven_active": False,
                "dynamic_stop": _calc_dynamic_stop(entry, 0.0),
            }
            _save_single_position(symbol, positions[symbol])
            logger.warning(
                f"🧲 POSIÇÃO ÓRFÃ ADOTADA {symbol}: {qty:.6f} | entrada ${entry:.2f} "
                f"({src}) | atual ${price:.2f} | stop ${positions[symbol]['dynamic_stop']:.2f} "
                f"| trade_ref={trade_ref}"
            )
            try:
                log_trade_db(
                    user_id=CTX.user_id, trade_ref=trade_ref, symbol=symbol,
                    side="BUY", price=entry, quantity=qty, total=qty * entry,
                    reason="ADOPTED", indicators={}, indicators_valid=False,
                )
            except Exception as e:
                logger.warning(f"⚠️ Adoção {symbol}: falha ao registrar trade no banco: {e}")
        except Exception as e:
            logger.error(f"❌ Adoção de posição órfã {symbol}: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# 🔄 LOOP PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════
def _notify_sell_safe(symbol: str, price: float, qty: float, pnl_usd: float,
                       pnl_pct: float, exit_reason: str) -> None:
    """
    Notifica venda via Telegram, sem deixar falha de notificação derrubar o
    bot. Extraído de 4 blocos idênticos que existiam no loop principal
    (velocity crash, stop/breakeven, TP parcial, trail-ATR) — qualquer
    mudança em como notificamos venda agora só precisa ser feita aqui.
    """
    try:
        sent = notify_sell(
            username=CTX.username, symbol=symbol, price=price,
            qty=qty, total_usdt=price * qty,
            pnl_usdt=pnl_usd, pnl_pct=pnl_pct, exit_reason=exit_reason,
        )
        if not sent:
            logger.warning(
                f"⚠️ Telegram (trade): notificação de venda NÃO enviada ({symbol}) "
                f"— confira TELEGRAM_BOT_TOKEN_TRADES/TELEGRAM_CHAT_ID_TRADES no .env."
            )
    except Exception as e:
        logger.warning(f"⚠️ Falha ao notificar venda via Telegram ({symbol}): {e}")


def _close_full_position(symbol: str, pos: dict, positions: dict, exit_price: float,
                          tag: str, cooldown_until: dict, reason_prefix: str = "") -> tuple[float, float, str]:
    """
    Fecha 100% de uma posição com cooldown/penalty: calcula PnL líquido,
    grava no DB, remove do estado, aplica cooldown (STOP+penalty se foi loss
    real, BREAKEVEN se não) e notifica. Usado pelos caminhos VELOCITY CRASH e
    STOP/BREAKEVEN normal — os dois únicos que aplicam cooldown/penalty.
    `tag` é "STOP" ou "BREAKEVEN" (conforme breakeven_active no momento do
    gatilho); `reason_prefix` é "VELOCITY_" no caminho de crash, "" no normal.

    Extraído de 2 blocos quase idênticos que só divergiam nesse prefixo.
    NÃO usar para TRAIL_ATR — esse caminho não aplica cooldown nem reclassifica
    por loss no código original (ver `_close_trail_position`).

    Retorna (pnl_usd, pnl_pct, exit_reason_final).
    """
    pu, pp = _calc_pnl_net(pos["buy_price"], exit_price, pos["quantity"])
    is_real_loss = pp < 0
    exit_reason = f"{reason_prefix}STOP" if is_real_loss else f"{reason_prefix}{tag}"

    update_trade_result_db(
        trade_ref=pos["trade_ref"], user_id=CTX.user_id,
        pnl_pct=pp, pnl_usd=pu, exit_reason=exit_reason,
    )
    delete_position(CTX.user_id, symbol)
    positions.pop(symbol, None)

    if is_real_loss:
        cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_STOP
        _register_stop_penalty(symbol)
    else:
        cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_BREAKEVEN

    _notify_sell_safe(symbol, exit_price, pos["quantity"], pu, pp, exit_reason)
    return pu, pp, exit_reason


def _close_trail_position(symbol: str, pos: dict, positions: dict, exit_price: float) -> tuple[float, float]:
    """
    Fecha posição via TRAIL_ATR. Fiel ao original: sem cooldown, sem
    reclassificar por loss — TRAIL_ATR sempre sai com esse motivo mesmo que
    o PnL líquido tenha ficado negativo num caso de ponta.
    """
    pu, pp = _calc_pnl_net(pos["buy_price"], exit_price, pos["quantity"])
    update_trade_result_db(
        trade_ref=pos["trade_ref"], user_id=CTX.user_id,
        pnl_pct=pp, pnl_usd=pu, exit_reason="TRAIL_ATR",
    )
    delete_position(CTX.user_id, symbol)
    positions.pop(symbol, None)
    _notify_sell_safe(symbol, exit_price, pos["quantity"], pu, pp, "TRAIL_ATR")
    return pu, pp


def run_bot() -> None:
    global eth_last_print

    init_db()
    load_live_config()
    positions = load_positions()
    _adopt_orphan_positions(positions)

    logger.info("🤖 Bot v6.7 REATIVADO — PUMP_TICK + PUMP + REVERSAL ATIVOS")
    logger.info(f"👤 Usuário : {CTX.username} (id={CTX.user_id})")
    logger.info(
        f"⚙️  Risk:{RISK_PER_TRADE*100:.0f}% "
        f"Stop:{STOP_LOSS_PERCENT*100:.1f}% "
        f"Trail(ativa em):{MIN_PROFIT_TO_TRAIL*100:.1f}% "
        f"Breakeven:+{BREAKEVEN_TRIGGER_PCT*100:.1f}% "
        f"MTF:1h+15min+5min"
    )

    last_ts = 0

    def _fetch_atr_df(symbol: str) -> Optional[pd.DataFrame]:
        """
        Busca as últimas 20 candles de `symbol` e devolve um DataFrame limpo
        (colunas numéricas, sem NaN) pronto pra calcular ATR/momentum.
        Retorna None se não conseguir dado suficiente — quem chama decide o
        fallback (esse helper NÃO decide valor default, só busca e limpa).

        Consolidado a partir de dois blocos quase idênticos que existiam
        antes (um no cálculo de breakeven, outro no trailing) — mesma busca,
        mesma limpeza, só o uso depois divergia.
        """
        try:
            _c = fetch_candles(symbol, INTERVAL, 20)
            if _c and len(_c) >= 15:
                _df = pd.DataFrame(_c, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                for _col in ["high", "low", "close"]:
                    _df[_col] = pd.to_numeric(_df[_col], errors="coerce")
                _df.dropna(subset=["high", "low", "close"], inplace=True)
                return _df
        except Exception as _e:
            logger.warning(f"⚠️ candles ATR {symbol}: {_e} — usando fallback")
        return None

    def _get_current_atr(symbol: str, buy_price: float) -> tuple[float, float, bool]:
        atr_val = buy_price * 0.005
        momentum_fraco = False

        _df = _fetch_atr_df(symbol)
        if _df is not None:
            atr_val = float(calc_atr(_df).iloc[-1])

            closes = _df["close"].tail(MOMENTUM_WEAK_LOOKBACK + 1).values
            if len(closes) >= MOMENTUM_WEAK_LOOKBACK + 1:
                moves = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
                mom_atual  = moves[-1]
                mom_antes  = moves[:-1]
                media_antes = sum(mom_antes) / len(mom_antes) if mom_antes else 0.0
                if mom_atual > 0 and media_antes > 0 and mom_atual < media_antes * MOMENTUM_WEAK_RATIO:
                    momentum_fraco = True

        atr_pct = (atr_val / buy_price) if buy_price > 0 else 0.0
        return atr_val, atr_pct, momentum_fraco

    while True:
        
        try:
        
            if not is_bot_enabled():
                logger.warning(f"🛑 Bot DESATIVADO para {CURRENT_USER}. Aguardando...")
                time.sleep(10)
                continue

            now = time.time()
            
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

                # ATR calculado uma vez por tick e reaproveitado tanto no guard de
                # velocidade quanto no ajuste do breakeven (era chamado só depois,
                # duplicando a ideia de "escala por ATR" sem aplicar no velocity).
                _atr_val_be, _atr_pct_be, _momentum_fraco = _get_current_atr(symbol, pos["buy_price"])

                _last_tick_price = pos.get("last_tick_price")
                pos["last_tick_price"] = price
                if _last_tick_price and _last_tick_price > 0:
                    _tick_velocity = (price - _last_tick_price) / _last_tick_price
                    _vc_adjust = (
                        (_atr_pct_be / VELOCITY_CRASH_ATR_REFERENCE_PCT)
                        if VELOCITY_CRASH_ATR_REFERENCE_PCT > 0 else 1.0
                    )
                    _vc_adjust = max(VELOCITY_CRASH_ADJUST_MIN, min(VELOCITY_CRASH_ADJUST_MAX, _vc_adjust))
                    velocity_threshold_dyn = VELOCITY_CRASH_THRESHOLD * _vc_adjust
                    if _tick_velocity <= -velocity_threshold_dyn:
                        v_tag = "BREAKEVEN" if pos.get("breakeven_active") else "STOP"
                        logger.warning(
                            f"⚡🔻 VELOCITY CRASH {symbol} | queda de {_tick_velocity*100:.2f}% "
                            f"entre ticks (threshold_din={velocity_threshold_dyn*100:.2f}%, "
                            f"atr%={_atr_pct_be*100:.2f}) | saída imediata"
                        )
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"], fast=True)
                        if ok:
                            pu, pp, exit_reason = _close_full_position(
                                symbol, pos, positions, ep, v_tag, cooldown_until,
                                reason_prefix="VELOCITY_",
                            )
                            logger.info(
                                f"⚡ VELOCITY EXIT {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| {'🛑 LOSS→penalty' if pp < 0 else '✅ ok'}"
                            )
                        else:
                            sync_position_with_exchange(symbol, positions)
                        continue
                _save_single_position(symbol, pos)

                _adjust = (_atr_pct_be / BREAKEVEN_ATR_REFERENCE_PCT) if BREAKEVEN_ATR_REFERENCE_PCT > 0 else 1.0
                _adjust = max(BREAKEVEN_ATR_ADJUST_MIN, min(BREAKEVEN_ATR_ADJUST_MAX, _adjust))
                breakeven_trigger_dyn = BREAKEVEN_TRIGGER_PCT * _adjust
                if _momentum_fraco:
                    breakeven_trigger_dyn *= MOMENTUM_WEAK_TRIGGER_ADJUST
                breakeven_trigger_dyn = max(BREAKEVEN_TRIGGER_MIN_PCT,
                                             min(BREAKEVEN_TRIGGER_MAX_PCT, breakeven_trigger_dyn))

                if not pos.get("breakeven_active") and profit >= breakeven_trigger_dyn:
                    be_price = pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER)
                    pos["dynamic_stop"]        = be_price
                    pos["breakeven_active"]    = True
                    pos["breakeven_armed_price"] = price
                    _save_single_position(symbol, pos)
                    logger.info(
                        f"🔒 BREAKEVEN ativado {symbol} | trigger_din={breakeven_trigger_dyn*100:.2f}% "
                        f"(atr%={_atr_pct_be*100:.2f}, momentum_fraco={_momentum_fraco}) | "
                        f"stop → ${be_price:.2f} (+{BREAKEVEN_FEE_BUFFER*100:.1f}%)"
                    )

                if pos.get("breakeven_active"):
                    floor_be   = pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER)
                    armed_from = pos.get("breakeven_armed_price", floor_be)

                    if price >= armed_from * (1 + BREAKEVEN_RATCHET_ARM_BUFFER_PCT):
                        atr_dist  = _atr_val_be * BREAKEVEN_RATCHET_ATR_MULTIPLIER
                        min_dist  = pos["buy_price"] * BREAKEVEN_RATCHET_MIN_PCT
                        distance  = max(atr_dist, min_dist)
                        if _momentum_fraco:
                            # NÃO encolhe mais aqui — antes o momentum_fraco apertava
                            # o trigger de entrada E a distância do ratchet ao mesmo
                            # tempo (duplo aperto), fazendo o bot sair de uma pausa
                            # passageira como se fosse reversão real. Agora só o
                            # trigger (linha ~930) fica mais sensível; a distância do
                            # ratchet, uma vez ativo, mantém o colchão normal.
                            pass
                        candidate = pos["max_price"] - distance
                        new_dynamic_stop = max(pos.get("dynamic_stop", floor_be), candidate, floor_be)
                        if new_dynamic_stop > pos.get("dynamic_stop", 0.0):
                            pos["dynamic_stop"] = new_dynamic_stop
                            _save_single_position(symbol, pos)
                            logger.info(
                                f"📈 BREAKEVEN subiu {symbol} → ${new_dynamic_stop:.2f} "
                                f"(max=${pos['max_price']:.2f}, dist=${distance:.2f}, "
                                f"momentum_fraco={_momentum_fraco})"
                            )

                fixed_stop   = pos["buy_price"] * (1 - STOP_LOSS_PERCENT)
                dynamic_stop = pos.get("dynamic_stop", 0.0)

                if pos.get("breakeven_active"):
                    stop      = max(dynamic_stop, pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER))
                    stop_type = "BREAKEVEN"
                else:
                    stop      = min(dynamic_stop, fixed_stop) if dynamic_stop > 0 else fixed_stop
                    stop_type = "ATR" if dynamic_stop > 0 else "padrão"

                stop_label = f"stop[{stop_type}]@${stop:.2f}"

                if price <= stop:
                    stop_tag = "BREAKEVEN" if pos.get("breakeven_active") else "STOP"
                    logger.info(f"🛑 {stop_tag} {symbol} | {pct:+.2f}% | {stop_label}")
                    ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                    if ok:
                        pu, pp, exit_reason = _close_full_position(
                            symbol, pos, positions, ep, stop_tag, cooldown_until,
                        )
                        if pp < 0:
                            logger.info(
                                f"🛑 {stop_tag}→LOSS {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| 🧊 cooldown {COOLDOWN_AFTER_STOP}s + penalty"
                            )
                        else:
                            logger.info(
                                f"✅ BREAKEVEN EXIT {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| 🧊 cooldown {COOLDOWN_AFTER_BREAKEVEN}s"
                            )
                    else:
                        sync_position_with_exchange(symbol, positions)
                    continue

                if not pos.get("tp_partial_done") and profit >= TAKE_PROFIT_PARTIAL_PCT:
                    pqty          = pos["quantity"] * TAKE_PROFIT_PARTIAL_QTY
                    pqty_notional = pqty * price
                    resto_notional = (pos["quantity"] - pqty) * price

                    # DIAGNÓSTICO (set/2026): TP_PARTIAL nunca apareceu no log real
                    # de contas pequenas. Suspeita — confirmada aqui — é que o
                    # branch de falha (linha antiga "else: tp_partial_done=True")
                    # nunca logava o motivo, então uma rejeição por notional abaixo
                    # de MIN_ORDER_USDT (comum com capital de risco pequeno, ex.
                    # ~$16-40) ficava invisível — o bot simplesmente desistia do
                    # parcial pra sempre naquela posição, sem deixar rastro.
                    # Agora valida ANTES de tentar (evita bater na exchange à toa)
                    # e loga sempre, em todos os ramos.
                    if pqty_notional < MIN_ORDER_USDT or resto_notional < MIN_ORDER_USDT:
                        pos["tp_partial_done"] = True
                        _save_single_position(symbol, pos)
                        logger.warning(
                            f"⚠️ TP PARCIAL pulado {symbol} | parcial=${pqty_notional:.2f} "
                            f"resto=${resto_notional:.2f} | abaixo do mínimo "
                            f"(${MIN_ORDER_USDT:.2f}) — capital pequeno demais pra "
                            f"fatiar; seguindo só com trailing/stop integral"
                        )
                    else:
                        ok, ep = place_sell_with_retry(symbol, pqty)
                        if ok:
                            pu, pp = _calc_pnl_net(pos["buy_price"], ep, pqty)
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
                            _notify_sell_safe(symbol, ep, pqty, pu, pp, "TP_PARTIAL")
                        else:
                            pos["tp_partial_done"] = True
                            _save_single_position(symbol, pos)
                            logger.warning(
                                f"⚠️ TP PARCIAL falhou na exchange {symbol} | "
                                f"pqty={pqty:.6f} (${pqty_notional:.2f}) — ordem não "
                                f"executada, seguindo sem parcial nesta posição"
                            )

                if not pos.get("trailing_active") and profit >= MIN_PROFIT_TO_TRAIL:
                    pos["trailing_active"] = True
                    _save_single_position(symbol, pos)
                    logger.info(f"🧲 Trailing ATIVADO {symbol} ({pct:+.2f}%)")

                if pos.get("trailing_active"):
                    ATR_MULTIPLIER = ATR_STOP_MULTIPLIER

                    _df_trail = _fetch_atr_df(symbol)
                    atr_val_now = (
                        float(calc_atr(_df_trail).iloc[-1])
                        if _df_trail is not None
                        else pos["buy_price"] * 0.005
                    )

                    atr_distance = atr_val_now * ATR_MULTIPLIER
                    trail = pos["max_price"] - atr_distance
                    
                    if pos.get("breakeven_active"):
                        trail = max(trail, pos.get("dynamic_stop", 0.0))
                    
                    if price <= trail:
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                        if ok:
                            pu, pp = _close_trail_position(symbol, pos, positions, ep)
                            logger.info(f"✅ TRAIL-ATR {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                        else:
                            sync_position_with_exchange(symbol, positions)
                    else:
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

            # ══════════════════════════════════════════════════════════════════
            # ⚡ TICK PUMP — REATIVADO!
            # ══════════════════════════════════════════════════════════════════

            try:
                _mtf_tick_path = _pl.Path(os.path.join(ROOT_DIR, "app", "database")) / "mtf_cache.json"
                if _mtf_tick_path.exists():
                    _mtf_tick_data = _json.loads(_mtf_tick_path.read_text(encoding="utf-8"))
                    _mtf_tick_data["ts"] = int(now)
                    _mtf_tick_path.write_text(_json.dumps(_mtf_tick_data, indent=2), encoding="utf-8")
            except Exception:
                pass
            for symbol in SYMBOLS:
                if symbol in positions:
                    logger.info(f"⏭️ TICK PUMP ignorado: {symbol} já tem posição aberta.")
                    _current_mode[symbol] = "STANDBY"
                    continue
                
                if _current_mode.get(symbol) != "PUMP":
                    continue
                
                if time.time() < cooldown_until.get(symbol, 0):
                    continue
                if len(positions) >= MAX_CONCURRENT_TRADES:
                    continue

                _cached = _candle_cache.get(symbol)
                if _cached and (now - _cached["ts"]) < CANDLE_CACHE_TTL:
                    candles_tick = _cached["candles"]
                else:
                    try:
                        candles_tick = fetch_candles(symbol, INTERVAL, 300)
                        _candle_cache[symbol] = {"ts": now, "candles": candles_tick}
                    except Exception as _e_tick:
                        logger.warning(f"⚠️ Tick PUMP {symbol}: erro ao buscar candles: {_e_tick}")
                        continue

                if not candles_tick or len(candles_tick) < 60:
                    continue

                df_tick = pd.DataFrame(
                    candles_tick,
                    columns=["ts", "open", "high", "low", "close", "volume", "x"]
                )
                for _col in ["open", "high", "low", "close", "volume"]:
                    df_tick[_col] = pd.to_numeric(df_tick[_col], errors="coerce")
                df_tick.dropna(inplace=True)
                price_tick = float(df_tick["close"].iloc[-1])

                if not has_enough_volatility(df_tick, price_tick, pump_mode=True):
                    continue
                if not has_enough_volume(df_tick):
                    continue
                if not is_market_trending_up(df_tick, pump_mode=True):
                    continue

                _is_vertical = False
                _vertical_info = {}
                if not detect_pump(df_tick):
                    _vertical_ok, _vertical_info = detect_pump_vertical(df_tick)
                    if _vertical_ok:
                        _is_vertical = True
                    else:
                        continue

                # FIX: o Comandante (definir_modo_operacional, calculado no
                # loop de 5min) nunca era consultado pelos caminhos de TICK —
                # PUMP_TICK/VERTICAL disparavam com suas próprias regras,
                # cegos ao regime macro que o Comandante já tinha concluído.
                # Não exige concordância total (TICK precisa ser rápido, o
                # Comandante só atualiza a cada 5min) — só bloqueia quando os
                # dois estão em contradição clara: Comandante já decidiu
                # REVERSAL (viés de queda) e o TICK quer comprar PUMP mesmo
                # assim. Exceção: sinal muito_forte/via_grind ainda passa,
                # porque um pump real e forte pode legitimamente reverter um
                # contexto de REVERSAL que ainda não foi reclassificado.
                if _current_mode.get(symbol) == "REVERSAL" and not (
                    _vertical_info.get("via_grind") or _vertical_info.get("muito_forte")
                ):
                    logger.info(
                        f"🔶 TICK PUMP{' VERTICAL' if _is_vertical else ''} {symbol} bloqueado: "
                        f"Comandante em REVERSAL — contexto contraditório e sinal não é forte o suficiente"
                    )
                    continue

                # FIX: STOP PENALTY (_in_stop_penalty) só era checado no path
                # REVERSAL — nos caminhos de TICK, a penalidade de 60min após
                # stop era cosmética (log avisava, mas nada bloqueava). No log
                # real (20-21/ago), stop às 22:15 e nova entrada PUMP_TICK já
                # às 22:48 (33min depois), sem nenhum filtro extra, resultando
                # em outro stop de -2%. Agora, durante a penalidade, só entra
                # se for muito_forte/via_grind — mesmo padrão já usado pra
                # ignorar o gate de extensão, aqui pra não travar um pump real.
                if _in_stop_penalty(symbol) and not (
                    _vertical_info.get("via_grind") or _vertical_info.get("muito_forte")
                ):
                    logger.info(
                        f"🔶 TICK PUMP{' VERTICAL' if _is_vertical else ''} {symbol} bloqueado: "
                        f"em stop-penalty e sinal não é forte o suficiente pra ignorá-la"
                    )
                    continue

                mtf_tick = fetch_mtf_context(symbol)

                # AJUSTADO 20/ago: is_near_range_top() removido do path de TICK
                # (vertical e normal). Faz sentido pra PUMP de 5min (reação mais
                # lenta, dá pra ser mais cauteloso), mas pro TICK o objetivo é
                # justo pegar o rompimento rápido — bloquear "perto da máxima de
                # 3h" trava o próprio sinal que o TICK existe pra capturar.
                if _is_vertical:
                    _dist_h1_ema50 = (
                        (price_tick - mtf_tick.h1_ema50) / mtf_tick.h1_ema50
                        if mtf_tick.h1_ema50 > 0 else 0
                    )
                    if _dist_h1_ema50 > VERTICAL_MAX_EXT_H1_EMA50:
                        logger.info(
                            f"🚫 TICK PUMP VERTICAL {symbol} bloqueado: preço "
                            f"{_dist_h1_ema50*100:.1f}% acima da EMA50 1h (${mtf_tick.h1_ema50:.2f})"
                        )
                        continue

                # NOVO: bloqueia se já esticou demais desde a mínima recente
                # do próprio tick — a EMA50 1h acima não pega esticamento
                # intrabar porque é lenta demais pra reagir em poucos minutos.
                # EXCEÇÃO: se veio via GRIND (movimento sustentado, não rajada
                # isolada) ou é "muito_forte" (aceleração/volume/momentum bem
                # acima do mínimo, tipo pump de 18%), NÃO bloqueia — o objetivo
                # deste gate é só barrar o espicaço isolado que já esgotou,
                # não perder um pump grande de verdade andando.
                if not (_vertical_info.get("via_grind") or _vertical_info.get("muito_forte")):
                    _overext, _ext_pct, _low_recente = is_overextended_from_tick_low(df_tick, price_tick)
                    if _overext:
                        logger.info(
                            f"🚫 TICK PUMP{' VERTICAL' if _is_vertical else ''} {symbol} bloqueado: "
                            f"preço já {_ext_pct*100:.2f}% acima da mínima recente "
                            f"(${_low_recente:.2f}) — comprando o topo do impulso"
                        )
                        continue

                mtf_ok, mtf_reason = is_higher_tf_aligned(mtf_tick, mode="PUMP", price=price_tick)
                if not mtf_ok:
                    logger.warning(f"🚫 TICK PUMP {symbol} bloqueado MTF: {mtf_reason}")
                    continue

                _rsi_tick = float(calc_rsi(df_tick["close"]).iloc[-1])
                _atr_tick = float(calc_atr(df_tick).iloc[-1])
                _atr_pct_tick = (_atr_tick / price_tick * 100) if price_tick > 0 else 0.0
                _vol_ratio_tick = (
                    df_tick["volume"].iloc[-1] / df_tick["volume"].rolling(20).mean().iloc[-1]
                    if df_tick["volume"].rolling(20).mean().iloc[-1] > 0 else 1.0
                )
                raw_tick = {
                    "rsi":       _rsi_tick,
                    "ema20":     float(calc_ema(df_tick["close"], 20).iloc[-1]),
                    "ema50":     float(calc_ema(df_tick["close"], 50).iloc[-1]),
                    "ema200":    float(calc_ema(df_tick["close"], 200).iloc[-1]),
                    "atr_pct":   _atr_pct_tick,
                    "macd_hist": float(calc_macd(df_tick["close"])[2].iloc[-1]),
                    "vol_ratio": _vol_ratio_tick,
                    "score":     0,
                    "h1_ema50":  mtf_tick.h1_ema50,
                    "h1_ema200": mtf_tick.h1_ema200,
                    "h1_rsi":    mtf_tick.h1_rsi,
                    "h1_slope":  mtf_tick.h1_slope,
                    "m15_ema20": mtf_tick.m15_ema20,
                    "m15_ema50": mtf_tick.m15_ema50,
                    "m15_slope": mtf_tick.m15_slope,
                }

                safe_tick, reason_tick = is_market_safe(price_tick, raw_tick, mode="PUMP")
                if not safe_tick:
                    logger.warning(f"🚫 TICK PUMP {symbol} bloqueado: {reason_tick}")
                    continue

                # =============================================================
                # ✅ REATIVADO: TICK PUMP VERTICAL ENTRA!
                # =============================================================
                if _is_vertical:
                    logger.info(f"⚡ VERTICAL TICK PUMP {symbol} detectado — ENTRANDO (REATIVADO)")
                    # IA removida deste caminho: em produção, praticamente sempre
                    # dava timeout/503 nos 3 provedores (~15-45s) sem confirmar nada
                    # a tempo — como a entrada já é imediata (não bloqueia mais),
                    # a IA virou puro overhead (thread + chamadas HTTP) sem efeito
                    # real na decisão. Entra direto com o multiplicador padrão.
                    saldo_tick = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                    notional_tick = saldo_tick * RISK_PER_TRADE * AI_FAILSAFE_RISK_MULTIPLIER
                    _save_ai_state(symbol, "PUMP_TICK_VERTICAL", None)

                    if notional_tick < MIN_ORDER_USDT:
                        logger.warning(f"⚠️ TICK PUMP {symbol} notional insuficiente: ${notional_tick:.2f}")
                        continue
                    _tag_tick = "PUMP_TICK"
                    logger.info(
                        f"⚡ TICK PUMP {symbol} @{price_tick:.2f} | "
                        f"RSI={_rsi_tick:.1f} | "
                        f"1h EMA50={mtf_tick.h1_ema50:.2f}/EMA200={mtf_tick.h1_ema200:.2f}"
                    )
                    _execute_buy(symbol, notional_tick, price_tick, _tag_tick, positions, raw_tick)
                    _candle_cache.pop(symbol, None)
                    continue

                # AJUSTADO 21/ago, com base em análise do log 20-21/ago: o pior
                # trade do período (-2.00%, comprou @$2375.18) foi bloqueado 3x
                # pelo filtro de distância da EMA50 1h no caminho VERTICAL
                # ("8.2% acima da EMA50"), mas escapou pelo caminho normal do
                # TICK_PUMP, que não tinha esse mesmo filtro. Entrar 8%+ acima
                # da EMA50 1h é perseguir um movimento já esticado, sem "mola
                # comprimida" — mesmo com RSI/momentum/volume passando, é uma
                # entrada de baixa expectância. Aplica o mesmo limite aqui.
                _dist_h1_ema50_normal = (
                    (price_tick - mtf_tick.h1_ema50) / mtf_tick.h1_ema50
                    if mtf_tick.h1_ema50 > 0 else 0
                )
                if _dist_h1_ema50_normal > VERTICAL_MAX_EXT_H1_EMA50:
                    logger.info(
                        f"🚫 TICK PUMP {symbol} bloqueado: preço "
                        f"{_dist_h1_ema50_normal*100:.1f}% acima da EMA50 1h "
                        f"(${mtf_tick.h1_ema50:.2f}) — movimento já esticado"
                    )
                    continue

                # NOVO: mesmo gate de extensão intrabar do caminho vertical —
                # aqui também não havia nada medindo esticamento desde a
                # mínima recente do tick, só a EMA50 1h (lenta demais).
                # Mesma exceção: se o próprio tick já mostra força grande
                # (momentum/volume bem acima do mínimo), não bloqueia — não
                # queremos perder pump grande de verdade, só rajada isolada
                # já esgotada.
                _vol_ma5_n = float(df_tick["volume"].rolling(5).mean().iloc[-1])
                _vol_atual_n = float(df_tick["volume"].iloc[-1])
                _mom_n = (
                    (price_tick - float(df_tick["close"].iloc[-2])) / float(df_tick["close"].iloc[-2])
                    if float(df_tick["close"].iloc[-2]) > 0 else 0
                )
                _muito_forte_n = (
                    _vol_atual_n > _vol_ma5_n * 2.0 or _mom_n > 0.003
                )
                if not _muito_forte_n:
                    _overext_n, _ext_pct_n, _low_recente_n = is_overextended_from_tick_low(df_tick, price_tick)
                    if _overext_n:
                        logger.info(
                            f"🚫 TICK PUMP {symbol} bloqueado: preço já "
                            f"{_ext_pct_n*100:.2f}% acima da mínima recente "
                            f"(${_low_recente_n:.2f}) — comprando o topo do impulso"
                        )
                        continue

                # IA removida deste caminho — em produção quase sempre dava
                # timeout/503 nos 3 provedores (~15-45s) sem confirmar nada a
                # tempo. Como a entrada já é imediata, virou puro overhead sem
                # efeito na decisão. Entra direto com o multiplicador padrão.
                saldo_tick = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                notional_tick = saldo_tick * RISK_PER_TRADE * AI_FAILSAFE_RISK_MULTIPLIER
                _save_ai_state(symbol, "PUMP_TICK", None)

                if notional_tick < MIN_ORDER_USDT:
                    logger.warning(f"⚠️ TICK PUMP {symbol} notional insuficiente: ${notional_tick:.2f}")
                    continue

                _tag_tick = "PUMP_TICK"
                logger.info(
                    f"⚡ TICK PUMP {symbol} @{price_tick:.2f} | "
                    f"RSI={_rsi_tick:.1f} | "
                    f"1h EMA50={mtf_tick.h1_ema50:.2f}/EMA200={mtf_tick.h1_ema200:.2f}"
                )
                _execute_buy(symbol, notional_tick, price_tick, _tag_tick, positions, raw_tick)
                _candle_cache.pop(symbol, None)

            # ── A cada novo candle de 5min ────────────────────────────────────
            cur_ts = int(now // CANDLE_SECONDS) * CANDLE_SECONDS
            if cur_ts > last_ts:
                last_ts = cur_ts
                load_live_config()

                saldo = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                logger.info(f"💰 Saldo: ${saldo:.2f} | Capital: ~${saldo * RISK_PER_TRADE:.2f}")

                
                for symbol in SYMBOLS:
                    trade_mode = "STANDBY"
                    rev_score = 0
                    raw_indicators = {}

                    try:
                        mtf = fetch_mtf_context(symbol)
                    except Exception as e:
                        logger.error(f"Erro ao buscar contexto MTF: {e}")
                        mtf = None

                    if mtf is None or (not mtf.h1_ok and not mtf.m15_ok):
                        logger.warning(f"⚠️ MTF indisponível para {symbol} — pulando ciclo.")
                        continue

                    try:
                        _db_dir = os.path.join(ROOT_DIR, "app", "database")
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

                    candles = fetch_candles(symbol, INTERVAL, 300)
                    if not candles or len(candles) < 60:
                        continue

                    df = pd.DataFrame(candles, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                    for col in ["open", "high", "low", "close", "volume"]:
                        df[col] = pd.to_numeric(df[col], errors="coerce")
                    df.dropna(inplace=True)
                    if len(df) < 60:
                        logger.warning(f"⚠️ {symbol} candles insuficientes após limpeza ({len(df)})")
                        continue
                    price = float(df["close"].iloc[-1])

                    try:
                        from app.database.db_manager import get_all_trades as _gat
                        _trades_rec = _gat(CTX.user_id)[-20:]
                    except Exception:
                        _trades_rec = []

                    trade_mode, mode_conf = definir_modo_operacional(
                        mtf_context=mtf,
                        df5=df,
                        symbol=symbol,
                        trades_recentes=_trades_rec,
                        em_stop_penalty=_in_stop_penalty(symbol),
                    )

                    _scores_dashboard = calcular_scores_modo(df)

                    logger.info(
                        f"🤖 [Modo Comandante] {symbol} está em {trade_mode} "
                        f"(confiança={mode_conf:.0f}/100 | "
                        f"bruto PUMP={_scores_dashboard.get('PUMP',0):.0f} "
                        f"REV={_scores_dashboard.get('REVERSAL',0):.0f} | "
                        f"pesos PUMP={get_mode_weights().get('PUMP',1):.2f} "
                        f"REV={get_mode_weights().get('REVERSAL',1):.2f})"
                    )

                    try:
                        _db_dir = os.path.join(ROOT_DIR, "app", "database")
                        _mtf_file = _pl.Path(_db_dir) / "mtf_cache.json"
                        _mtf_file.parent.mkdir(parents=True, exist_ok=True)
                        _current_mtf = _json.loads(_mtf_file.read_text(encoding="utf-8")) if _mtf_file.exists() else {}
                        _current_mtf.update({
                            "cmd_mode":   trade_mode,
                            "cmd_conf":   round(mode_conf, 1),
                            "cmd_scores": _scores_dashboard,
                        })
                        _mtf_file.write_text(_json.dumps(_current_mtf, indent=2), encoding="utf-8")
                    except Exception as _e_cmd:
                        logger.error(f"Erro ao salvar modo no mtf_cache.json: {_e_cmd}")

                    _prev_mode = _current_mode.get(symbol, "STANDBY")
                    _current_mode[symbol] = trade_mode

                    if trade_mode == "STANDBY":
                        logger.info(f"🛡️ {symbol} em lateralização. Preservando capital.")
                        continue

                    if symbol in positions:
                        continue
                    if time.time() < cooldown_until.get(symbol, 0):
                        logger.info(f"🧊 {symbol} cooldown {int(cooldown_until[symbol] - time.time())}s")
                        continue
                    if len(positions) >= MAX_CONCURRENT_TRADES:
                        continue

                    rsi_val     = float(calc_rsi(df["close"]).iloc[-1])
                    ema20_val   = float(calc_ema(df["close"], 20).iloc[-1])
                    ema50_val   = float(calc_ema(df["close"], 50).iloc[-1])
                    ema200_val  = float(calc_ema(df["close"], 200).iloc[-1])
                    atr_val     = float(calc_atr(df).iloc[-1])
                    atr_pct_val = (atr_val / price * 100) if price > 0 else 0.0
                    macd_line, _, macd_histogram = calc_macd(df["close"])
                    macd_hist_val = float(macd_histogram.iloc[-1])
                    vol_ratio_val = (
                        df["volume"].iloc[-1] / df["volume"].rolling(20).mean().iloc[-1]
                        if df["volume"].rolling(20).mean().iloc[-1] > 0 else 1.0
                    )
                    rev_score = score_reversal(df, mode=trade_mode)

                    adx_series, _, _ = calc_adx(df)
                    adx_val = float(adx_series.iloc[-1]) if not pd.isna(adx_series.iloc[-1]) else 0.0
                    bb_upper_series, _, _ = calc_bollinger(df["close"])
                    bb_upper_val = float(bb_upper_series.iloc[-1]) if not pd.isna(bb_upper_series.iloc[-1]) else price
                    open_val = float(df["open"].iloc[-1])
                    close_val = float(df["close"].iloc[-1])

                    # AJUSTADO 21/ago: REVERSAL usava ATR_MIN_PCT (0.35%), 3.5x mais
                    # rígido que o de PUMP (0.1%). Achado na varredura de 25 dias de
                    # log: REVERSAL foi o modo detectado 1137 vezes e bloqueado por
                    # ATR baixo em 87% delas — nunca chegava nem a avaliar o score.
                    # Nivelado com PUMP/BREAKOUT pra REVERSAL operar de verdade; o
                    # score mínimo (REVERSAL_SCORE_MIN=4) continua sendo o filtro de
                    # qualidade de entrada, não o ATR.
                    _atr_min_check = ATR_MIN_PCT_BREAKOUT
                    _atr_now_pct = atr_val / price if price > 0 else 0
                    if _atr_now_pct < _atr_min_check:
                        logger.info(
                            f"😴 {symbol} ATR baixo ({_atr_now_pct*100:.3f}% < "
                            f"{_atr_min_check*100:.3f}% mín. p/ {trade_mode})"
                        )
                        continue

                    if not has_enough_volume(df):
                        logger.info(f"💤 {symbol} volume baixo")
                        continue

                    notional = saldo * RISK_PER_TRADE
                    if notional <= 0 or notional < MIN_ORDER_USDT:
                        logger.warning(f"⚠️ {symbol} notional insuficiente: ${notional:.2f}")
                        continue

                    raw_indicators = {
                        "rsi":         rsi_val,
                        "ema20":       ema20_val,
                        "ema50":       ema50_val,
                        "ema200":      ema200_val,
                        "atr_pct":     atr_pct_val,
                        "macd_hist":   macd_hist_val,
                        "vol_ratio":   vol_ratio_val,
                        "adx":         adx_val,
                        "bb_upper":    bb_upper_val,
                        "open":        open_val,
                        "close":       close_val,
                        "score":       rev_score,
                        "h1_ema50":    mtf.h1_ema50,
                        "h1_ema200":   mtf.h1_ema200,
                        "h1_rsi":      mtf.h1_rsi,
                        "h1_slope":    mtf.h1_slope,
                        "m15_ema20":   mtf.m15_ema20,
                        "m15_ema50":   mtf.m15_ema50,
                        "m15_slope":   mtf.m15_slope,
                    }

                    # Dispara a IA em paralelo com o resto da checagem (MTF, avoid_top,
                    # etc já rodam de qualquer forma) — só é consultada bem antes do
                    # _execute_buy de cada branch, nunca bloqueia a decisão do Comandante.
                    ai_future_5m = get_ai_confirmation_async(symbol, trade_mode, raw_indicators)
                    _save_ai_state(symbol, trade_mode, None, thinking=True)

                    # ── Sinal PUMP ────────────────────────────────────────────
                    if trade_mode == "PUMP":
                        if _prev_mode != "PUMP":
                            logger.info(
                                f"⏳ PUMP {symbol} regime recém-detectado (candle cru) — "
                                f"aguardando confirmação no próximo candle. "
                                f"Entrada rápida real continua disponível via PUMP_TICK."
                            )
                        else:
                            _trending = is_market_trending_up(df, pump_mode=True)
                            _pump = detect_pump(df)

                            if not _trending:
                                _e50_5m = float(calc_ema(df["close"], 50).iloc[-1])
                                _e200_5m = float(calc_ema(df["close"], 200).iloc[-1])
                                logger.info(
                                    f"⏳ PUMP {symbol} aguardando tendência 5min | "
                                    f"EMA50={_e50_5m:.2f} EMA200={_e200_5m:.2f}"
                                )
                            elif not _pump:
                                logger.info(f"⏳ PUMP {symbol} sinal não confirmado (early detection) — veja log detalhado acima")
                            elif avoid_buying_top(df):
                                logger.info(f"🚫 PUMP {symbol} bloqueado: preço distante da EMA20 (possível topo)")
                            elif is_near_range_top(df)[0]:
                                _rb, _rm = is_near_range_top(df)
                                logger.info(
                                    f"🚫 PUMP {symbol} bloqueado: preço perto da máxima de "
                                    f"{RANGE_TOP_LOOKBACK_CANDLES} candles (${_rm:.2f}) — possível topo de range"
                                )
                            else:
                                mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="PUMP", price=price)
                                if not mtf_ok:
                                    logger.warning(f"🚫 PUMP {symbol} bloqueado pelo MTF: {mtf_reason}")
                                    continue

                                safe, reason = is_market_safe(price, raw_indicators, mode="PUMP")
                                if not safe:
                                    logger.warning(f"🚫 PUMP {symbol} bloqueado: {reason}")
                                    continue

                                # AJUSTADO 21/ago: mesmo filtro de distância da EMA50 1h que já
                                # existe no TICK_PUMP (vertical e normal), agora também no PUMP
                                # de candle 5min. Achado no log de 21/ago: dois trades entraram
                                # por ESSE caminho (não o TICK) bem na hora em que o TICK_PUMP
                                # tava sendo bloqueado repetidamente por "movimento já esticado"
                                # (preço 7.1-7.3% acima da EMA50) — o filtro só cobria o TICK,
                                # deixando esse outro caminho de entrada sem proteção nenhuma.
                                _dist_h1_ema50_candle = (
                                    (price - mtf.h1_ema50) / mtf.h1_ema50
                                    if mtf.h1_ema50 > 0 else 0
                                )
                                if _dist_h1_ema50_candle > VERTICAL_MAX_EXT_H1_EMA50:
                                    logger.info(
                                        f"🚫 PUMP {symbol} bloqueado: preço "
                                        f"{_dist_h1_ema50_candle*100:.1f}% acima da EMA50 1h "
                                        f"(${mtf.h1_ema50:.2f}) — movimento já esticado"
                                    )
                                    continue

                                logger.info(
                                    f"🚀 PUMP {symbol} @{price:.2f} | "
                                    f"RSI={rsi_val:.1f} | "
                                    f"1h EMA50={mtf.h1_ema50:.2f}/EMA200={mtf.h1_ema200:.2f}"
                                )
                                # =============================================================
                                # ✅ REATIVADO: PUMP CANDLE-CLOSE ENTRA!
                                # =============================================================
                                logger.info(f"🚀 PUMP {symbol} detectado — ENTRANDO (REATIVADO)")
                                ai_result = ai_future_5m.get(timeout=AI_CONFIRM_TIMEOUT_S)
                                _save_ai_state(symbol, trade_mode, ai_result)
                                if ai_result:
                                    notional *= ai_result["risk_multiplier"]
                                    logger.info(
                                        f"🤖 IA PUMP {symbol}: {ai_result['verdict']} "
                                        f"(conf={ai_result['confidence']:.0f}) → "
                                        f"risk_multiplier={ai_result['risk_multiplier']:.2f} | {ai_result.get('reason','')}"
                                    )
                                elif AI_CONFIRM_ENABLED:
                                    # IA ligada mas nenhum provedor respondeu a tempo — achado no log de
                                    # 20-21/ago: a entrada "sem resposta nenhuma" foi a que mais perdeu,
                                    # porque seguiu no tamanho cheio sem segunda opinião. Aplica um
                                    # multiplicador conservador por padrão em vez de manter tamanho cheio.
                                    notional *= AI_FAILSAFE_RISK_MULTIPLIER
                                    logger.warning(
                                        f"🤖 IA PUMP {symbol}: sem resposta de nenhum provedor — "
                                        f"aplicando risk_multiplier de segurança={AI_FAILSAFE_RISK_MULTIPLIER:.2f}"
                                    )
                                if notional < MIN_ORDER_USDT:
                                    logger.warning(f"⚠️ PUMP {symbol} notional insuficiente após IA: ${notional:.2f}")
                                    continue
                                _execute_buy(
                                    symbol, notional, price,
                                    "PUMP",
                                    positions, raw_indicators,
                                )
                                continue

                    # ── Sinal BREAKOUT ──────────────────────────────────────
                    if trade_mode == "BREAKOUT":
                        atr_val_now = atr_val
                        atr_pct_now = (atr_val_now / price * 100) if price > 0 else 0.0
                        breakout_volatility_ok = atr_pct_now >= ATR_MIN_PCT_BREAKOUT * 100
                        if not breakout_volatility_ok:
                            logger.info(f"😴 {symbol} ATR {atr_pct_now:.3f}% abaixo do mínimo BREAKOUT {ATR_MIN_PCT_BREAKOUT*100:.2f}%")
                        is_bo, resistance = detect_breakout(df, mtf) if breakout_volatility_ok else (False, 0.0)
                        
                        if symbol not in positions:
                            if not breakout_volatility_ok:
                                pass
                            elif not is_bo:
                                _c = df["close"]
                                _v = df["volume"]
                                _hi = df["high"]
                                _resistance_now = float(_hi.iloc[-BREAKOUT_RESISTANCE_BARS:-1].max()) if len(_hi) >= BREAKOUT_RESISTANCE_BARS else 0.0
                                _vol_ma = float(_v.rolling(20).mean().iloc[-1]) if len(_v) >= 20 else 1.0
                                _vol_ratio_bo = float(_v.iloc[-1]) / _vol_ma if _vol_ma > 0 else 0.0
                                logger.info(
                                    f"⏳ BREAKOUT {symbol} sinal não confirmado | "
                                    f"preço={price:.2f} resist={_resistance_now:.2f} "
                                    f"({'✅' if price > _resistance_now * (1 + BREAKOUT_MARGIN) else '❌'}) | "
                                    f"VOL={_vol_ratio_bo:.2f}x "
                                    f"({'✅' if _vol_ratio_bo >= BREAKOUT_VOL_MULT else '❌'}) | "
                                    f"RSI={rsi_val:.1f} "
                                    f"({'✅' if BREAKOUT_RSI_MIN <= rsi_val <= BREAKOUT_RSI_MAX else '❌'})"
                                )
                            else:
                                mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="BREAKOUT")
                                if not mtf_ok:
                                    logger.warning(f"🚫 BREAKOUT {symbol} bloqueado pelo MTF: {mtf_reason}")
                                else:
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
                                        ai_result = ai_future_5m.get(timeout=AI_CONFIRM_TIMEOUT_S)
                                        _save_ai_state(symbol, trade_mode, ai_result)
                                        if ai_result:
                                            notional *= ai_result["risk_multiplier"]
                                            logger.info(
                                                f"🤖 IA BREAKOUT {symbol}: {ai_result['verdict']} "
                                                f"(conf={ai_result['confidence']:.0f}) → "
                                                f"risk_multiplier={ai_result['risk_multiplier']:.2f} | {ai_result.get('reason','')}"
                                            )
                                        elif AI_CONFIRM_ENABLED:
                                            # IA ligada mas nenhum provedor respondeu a tempo — achado no log de
                                            # 20-21/ago: a entrada "sem resposta nenhuma" foi a que mais perdeu,
                                            # porque seguiu no tamanho cheio sem segunda opinião. Aplica um
                                            # multiplicador conservador por padrão em vez de manter tamanho cheio.
                                            notional *= AI_FAILSAFE_RISK_MULTIPLIER
                                            logger.warning(
                                                f"🤖 IA BREAKOUT {symbol}: sem resposta de nenhum provedor — "
                                                f"aplicando risk_multiplier de segurança={AI_FAILSAFE_RISK_MULTIPLIER:.2f}"
                                            )
                                        if notional < MIN_ORDER_USDT:
                                            logger.warning(f"⚠️ BREAKOUT {symbol} notional insuficiente após IA: ${notional:.2f}")
                                            continue
                                        _execute_buy(
                                            symbol, notional, price,
                                            f"BREAKOUT(resist={resistance:.2f})",
                                            positions, raw_indicators,
                                        )
                                        continue

                    # ── Sinal REVERSAL ──────────────────────────────────────
                    if trade_mode == "REVERSAL":
                        score_min = _effective_score_min(symbol)
                        in_penalty = _in_stop_penalty(symbol)

                        logger.info(
                            f"📊 REVERSAL {symbol} | score={rev_score}/{score_min} | "
                            f"RSI(5m)={rsi_val:.1f} | "
                            f"EMA20(5m)={ema20_val:.2f}/EMA50(5m)={ema50_val:.2f} | "
                            f"EMA50(1h)={mtf.h1_ema50:.2f}/EMA200(1h)={mtf.h1_ema200:.2f} | "
                            f"slope(1h)={mtf.h1_slope:.2f} slope(15m)={mtf.m15_slope:.4f}"
                        )

                        if rev_score < score_min:
                            # FIX: o debug antigo recalculava critérios estáticos
                            # (RSI<=42, EMA20<50, etc) que NADA têm a ver com o
                            # score_reversal() real, que pontua CRUZAMENTOS/PADRÕES
                            # (RSI virando pra cima, engolfo de alta, pavio de
                            # martelo, cruzamento de MACD, toque na banda inferior,
                            # spike de preço+volume). O log mostrava "razões" que
                            # não correspondiam ao que gerou o rev_score de fato —
                            # confundia qualquer tentativa de calibrar o score_min.
                            _c = df["close"]; _v = df["volume"]
                            _rsi = calc_rsi(_c)
                            _rsi_virou = bool(_rsi.iloc[-2] < 42 and _rsi.iloc[-1] > _rsi.iloc[-2])
                            _po, _pc = float(df["open"].iloc[-2]), float(_c.iloc[-2])
                            _co, _cc = float(df["open"].iloc[-1]), float(_c.iloc[-1])
                            _engolfo = bool(_pc < _po and _cc > _co and _co <= _pc and _cc >= _po)
                            _body = abs(_cc - _co)
                            _lower_wick = min(_co, _cc) - float(df["low"].iloc[-1])
                            _upper_wick = float(df["high"].iloc[-1]) - max(_co, _cc)
                            _martelo = bool(_lower_wick > _body * 2 and _upper_wick < _body)
                            _macd_l, _macd_s, _ = calc_macd(_c)
                            _macd_cross = bool(_macd_l.iloc[-2] < _macd_s.iloc[-2] and _macd_l.iloc[-1] > _macd_s.iloc[-1])
                            _, _, _bb_low = calc_bollinger(_c)
                            _bb_ok = bool(_cc <= float(_bb_low.iloc[-1]) * 1.01)
                            _price_move = (_cc - float(_c.iloc[-3])) / float(_c.iloc[-3])
                            _vol_spike = bool(_v.iloc[-1] > _v.rolling(20).mean().iloc[-1] * 1.5)
                            _spike_ok = bool(_price_move > 0.003 and _vol_spike)
                            logger.info(
                                f"⌛ Score insuficiente {symbol} ({rev_score}/{score_min}) | "
                                f"RSI_virou_p_cima(+2)={'✅' if _rsi_virou else '❌'}({_rsi.iloc[-1]:.1f}) | "
                                f"Engolfo_alta(+2)={'✅' if _engolfo else '❌'} | "
                                f"Pavio_martelo(+2)={'✅' if _martelo else '❌'} | "
                                f"MACD_cross(+2)={'✅' if _macd_cross else '❌'} | "
                                f"BB_low(+1)={'✅' if _bb_ok else '❌'} | "
                                f"Spike_preco+vol(+3)={'✅' if _spike_ok else '❌'}({_price_move*100:.2f}%,vol_spike={_vol_spike})"
                            )
                        else:
                            mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="REVERSAL")
                            if not mtf_ok:
                                logger.warning(f"🚫 REVERSÃO {symbol} bloqueada pelo MTF: {mtf_reason}")
                                continue

                            if avoid_buying_top(df):
                                logger.warning(f"🚫 REVERSÃO {symbol} bloqueada: preço já esticado (anti-topo).")
                                continue

                            _range_blocked_rev, _range_max_rev = is_near_range_top(df)
                            if _range_blocked_rev:
                                logger.warning(
                                    f"🚫 REVERSÃO {symbol} bloqueada: preço perto da máxima de "
                                    f"{RANGE_TOP_LOOKBACK_CANDLES} candles (${_range_max_rev:.2f}) — possível topo de range"
                                )
                                continue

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
                            # =============================================================
                            # ✅ REATIVADO: REVERSAL ENTRA!
                            # =============================================================
                            logger.info(f"🔄 REVERSAL {symbol} detectada — ENTRANDO (REATIVADO)")
                            ai_result = ai_future_5m.get(timeout=AI_CONFIRM_TIMEOUT_S)
                            _save_ai_state(symbol, trade_mode, ai_result)
                            if ai_result:
                                notional *= ai_result["risk_multiplier"]
                                logger.info(
                                    f"🤖 IA REVERSAL {symbol}: {ai_result['verdict']} "
                                    f"(conf={ai_result['confidence']:.0f}) → "
                                    f"risk_multiplier={ai_result['risk_multiplier']:.2f} | {ai_result.get('reason','')}"
                                )
                            elif AI_CONFIRM_ENABLED:
                                # IA ligada mas nenhum provedor respondeu a tempo — achado no log de
                                # 20-21/ago: a entrada "sem resposta nenhuma" foi a que mais perdeu,
                                # porque seguiu no tamanho cheio sem segunda opinião. Aplica um
                                # multiplicador conservador por padrão em vez de manter tamanho cheio.
                                notional *= AI_FAILSAFE_RISK_MULTIPLIER
                                logger.warning(
                                    f"🤖 IA REVERSAL {symbol}: sem resposta de nenhum provedor — "
                                    f"aplicando risk_multiplier de segurança={AI_FAILSAFE_RISK_MULTIPLIER:.2f}"
                                )
                            if notional < MIN_ORDER_USDT:
                                logger.warning(f"⚠️ REVERSAL {symbol} notional insuficiente após IA: ${notional:.2f}")
                                continue
                            _execute_buy(
                                symbol, notional, price,
                                f"REVERSÃO(score={rev_score})",
                                positions, raw_indicators,
                            )
                            continue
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