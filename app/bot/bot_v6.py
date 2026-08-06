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
from app.api.coinex_api import (
    fetch_candles, get_balance, place_market_order,
    cancel_all_orders, get_position, get_symbol_info,
)

# ══════════════════════════════════════════════════════════════════════════════
# 🧠 COMANDANTE v2 — Scores de confiança + histerese + pesos por performance
# ══════════════════════════════════════════════════════════════════════════════

# ── Hiperparâmetros do Comandante ─────────────────────────────────────────────
# Histerese ASSIMÉTRICA reintroduzida: entrada exige mais convicção que
# manutenção. Antes havia um único CONF_THRESHOLD=40 pros dois casos — isso
# deixava a barra de ENTRADA baixa demais (mercado fraco gerando confiança de
# 42-45 já bastava pra abrir posição). Com valores separados, uma vez dentro
# do trade uma oscilação momentânea do score não expulsa a posição à toa
# (histórico anterior já tinha 43 fixo demais e perdia pumps reais — a
# assimetria resolve isso sem reintroduzir aquele problema, já que só a
# ENTRADA ficou mais exigente).
CONF_THRESHOLD_ENTRY = 45   # score mínimo para SAIR do STANDBY (entrar em PUMP/REVERSAL)
CONF_THRESHOLD_HOLD  = 35   # score mínimo para CONTINUAR no modo já ativo
MIN_MODE_BARS   = 6    # permanência mínima antes de trocar de modo

# Guard de velocidade (ver comentário no loop de gestão de posições): queda
# entre dois ticks consecutivos (~10s de intervalo) maior que este valor
# dispara saída imediata, sem esperar o cálculo normal de stop por ATR.
# 0.35% em ~10s é bem acima do ruído normal do ETH — calibrar conforme dados
# reais se gerar falsos positivos (sair em quedas que na verdade reverteriam).
VELOCITY_CRASH_THRESHOLD = 0.0035

# Detecção de "subindo mas perdendo força" (desaceleração, não ATR/volatilidade).
# Ver _get_current_atr() para o cálculo. Quando detectado, aperta tanto o
# trigger de ativação do breakeven quanto a distância do ratchet — sem
# precisar o usuário mexer manualmente no slider a cada vez que notar isso.
MOMENTUM_WEAK_LOOKBACK        = 3     # candles usados pra comparar força do movimento
MOMENTUM_WEAK_RATIO           = 0.5   # candle atual < 50% da média anterior = "fraco"
MOMENTUM_WEAK_TRIGGER_ADJUST  = 0.7   # aperta trigger em 30% quando fraco
MOMENTUM_WEAK_RATCHET_ADJUST  = 0.75  # aperta distância do ratchet em 25% quando fraco

# Estado de histerese por símbolo — preservado entre candles
_cmd_state: dict = {}
# { symbol: { "mode": str, "conf": float, "bars_in_mode": int } }

# ── Pesos por performance recente (atualizados após cada trade) ───────────────
_mode_weights: dict = {"PUMP": 1.0, "REVERSAL": 1.0}

# Cap dos pesos de performance. Sem isso, um modo com win-rate muito acima
# do outro nos últimos 20 trades podia chegar a peso ~1.8-2.0 (normalização
# soma=2.0 concentrada em 1 lado), o que multiplicava um score BRUTO fraco
# (ex: 50, sustentado só por RSI<62 + bandas — sem confirmação direcional
# real) até passar do threshold de entrada. O peso deveria só desempatar
# entre PUMP/REVERSAL quando os scores brutos já são tecnicamente
# competitivos, nunca inflar sozinho um sinal fraco até parecer forte.
MODE_WEIGHT_MIN = 0.7
MODE_WEIGHT_MAX = 1.3


def _calc_adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    Calcula ADX, +DI e -DI sem look-ahead.
    Retorna (adx, plus_di, minus_di) como Series alinhadas ao df.
    """
    high  = df["high"].astype(float)
    low   = df["low"].astype(float)
    close = df["close"].astype(float)

    tr   = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low  - close.shift(1)).abs(),
    ], axis=1).max(axis=1)

    plus_dm  = high.diff()
    minus_dm = -low.diff()
    plus_dm  = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    atr_s      = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    plus_di_s  = 100 * plus_dm.ewm( alpha=1/period, min_periods=period, adjust=False).mean() / atr_s.replace(0, float("nan"))
    minus_di_s = 100 * minus_dm.ewm(alpha=1/period, min_periods=period, adjust=False).mean() / atr_s.replace(0, float("nan"))

    dx    = (100 * (plus_di_s - minus_di_s).abs() / (plus_di_s + minus_di_s).replace(0, float("nan")))
    adx_s = dx.ewm(alpha=1/period, min_periods=period, adjust=False).mean()

    return adx_s, plus_di_s, minus_di_s


def _calc_bb_width(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """BB Width = (upper - lower) / middle — sem look-ahead."""
    close  = df["close"].astype(float)
    middle = close.rolling(period).mean()
    std    = close.rolling(period).std()
    upper  = middle + 2 * std
    lower  = middle - 2 * std
    return ((upper - lower) / middle.replace(0, float("nan"))).fillna(0)


def calcular_scores_modo(df: pd.DataFrame) -> dict[str, float]:
    """
    Calcula scores de confiança (0-100) para PUMP, REVERSAL e BREAKOUT
    usando indicadores do 5min. Sem look-ahead — todos os valores com shift(1)
    onde necessário para evitar uso do candle atual aberto.

    Retorna dict {"PUMP": float, "REVERSAL": float, "BREAKOUT": float}
    """
    if len(df) < 30:
        return {"PUMP": 0.0, "REVERSAL": 0.0, "BREAKOUT": 0.0}

    close  = df["close"].astype(float)
    high   = df["high"].astype(float)
    low    = df["low"].astype(float)
    volume = df["volume"].astype(float)
    open_  = df["open"].astype(float)

    # ── Indicadores base ──────────────────────────────────────────────────────
    rsi     = calculate_rsi(close)
    ema20   = calculate_ema(close, 20)
    ema50   = calculate_ema(close, 50)
    adx, plus_di, minus_di = _calc_adx(df)
    bb_width = _calc_bb_width(df)

    upper_bb, mid_bb, _ = calculate_bollinger(close)

    vol_ma20 = volume.rolling(20).mean()

    # Valores do candle mais recente (último fechado = iloc[-1])
    c       = float(close.iloc[-1])
    v       = float(volume.iloc[-1])
    rsi_v   = float(rsi.iloc[-1])   if not pd.isna(rsi.iloc[-1])   else 50.0
    ema20_v = float(ema20.iloc[-1]) if not pd.isna(ema20.iloc[-1]) else c
    ema50_v = float(ema50.iloc[-1]) if not pd.isna(ema50.iloc[-1]) else c
    adx_v   = float(adx.iloc[-1])   if not pd.isna(adx.iloc[-1])   else 0.0
    pdi_v   = float(plus_di.iloc[-1])  if not pd.isna(plus_di.iloc[-1])  else 0.0
    mdi_v   = float(minus_di.iloc[-1]) if not pd.isna(minus_di.iloc[-1]) else 0.0
    vol_ma  = float(vol_ma20.iloc[-1]) if not pd.isna(vol_ma20.iloc[-1]) else 1.0
    bb_u    = float(upper_bb.iloc[-1]) if not pd.isna(upper_bb.iloc[-1]) else c
    open_v  = float(open_.iloc[-1])
    high20  = float(high.iloc[-20:].max()) if len(high) >= 20 else c

    # ── Score PUMP (8 critérios, pesos NÃO mais uniformes) ───────────────────
    pump_score = 0.0
    high_last = float(high.iloc[-1])
    low_last = float(low.iloc[-1])
    candle_range = (high_last - low_last) / c if c > 0 else 0
    avg_range = ((high - low) / close).rolling(14).mean().iloc[-1]
    avg_range = float(avg_range) if not pd.isna(avg_range) else 0.01
    vol_crescendo = v > vol_ma * 1.1
    price_prev = float(close.iloc[-2]) if len(close) >= 2 else c
    momentum = (c - price_prev) / price_prev if price_prev > 0 else 0
    bb_width_v = float(bb_width.iloc[-1]) if not pd.isna(bb_width.iloc[-1]) else 0.0
    # Reponderado: RSI é o único indicador que mede "quanto a moeda já andou
    # em relação à sua própria volatilidade" (extensão/exaustão) — os outros
    # 7 medem só "algo está se movendo agora" (reativos, atrasados, ou
    # suscetíveis a ruído/clímax). Peso do RSI subiu de 12→24; distribuído
    # proporcionalmente entre os demais para manter soma em 100.
    pump_score += 10 if adx_v > 15 else 0
    pump_score += 10 if c > ema20_v else 0
    pump_score += 10 if vol_crescendo else 0
    pump_score += 10 if candle_range > avg_range * 1.20 else 0  # ← OTIMIZADO
    pump_score += 10 if momentum > 0.001 else 0
    pump_score += 24 if rsi_v < 62 else 0                       # RSI: peso dobrado
    pump_score += 16 if c > bb_u * 0.98 else 0
    pump_score += 10 if bb_width_v < 0.03 else 0                # redundante c/ ATR — peso reduzido
    # Total: 100 pontos

    # ── Score REVERSAL (5 critérios, pesos NÃO mais uniformes) ───────────────
    rev_score = 0.0
    # Mesmo princípio: RSI em sobrevenda é a medida mais direta de exaustão
    # vendedora. Peso subiu de 20→30.
    rev_score += 20 if adx_v < 20 or mdi_v > pdi_v         else 0  # 1. Tendência fraca ou baixista
    rev_score += 30 if rsi_v < 40                           else 0  # 2. RSI em sobrevenda — peso maior
    rev_score += 15 if c < ema20_v                          else 0  # 3. Preço abaixo da EMA20
    rev_score += 15 if v < vol_ma * 0.8                     else 0  # 4. Volume baixo (exaustão, ruidoso na CoinEx)
    rev_score += 20 if c > open_v                           else 0  # 5. Candle de alta (reversão)

    # ── BREAKOUT removido (análise OOS: desalinhamento estrutural com regime
    # lateral/baixa volatilidade — ver histórico do projeto). high20 mantido
    # acima só por se ainda for usado por outra função; bo_score não é mais
    # calculado nem retornado.

    return {
        "PUMP":     round(pump_score, 1),
        "REVERSAL": round(rev_score,  1),
    }


def atualizar_pesos_por_performance(trades_recentes: list) -> None:
    """
    Atualiza _mode_weights com base no win-rate dos últimos 20 trades por modo.
    Pesos normalizados para somar 2.0 (um por modo — BREAKOUT removido).
    """
    global _mode_weights
    contadores = {"PUMP": {"wins": 0, "total": 0},
                  "REVERSAL": {"wins": 0, "total": 0}}

    for t in trades_recentes[-20:]:
        modo = str(t.get("exit_reason", "") or t.get("entry_reason", "") or "")
        for m in ["PUMP", "REVERSAL"]:
            if m in modo.upper():
                contadores[m]["total"] += 1
                pnl = float(str(t.get("pnl_usd", 0) or 0).replace("+", "") or 0)
                if pnl >= 0:
                    contadores[m]["wins"] += 1
                break

    pesos_raw = {}
    for m, c in contadores.items():
        if c["total"] >= 3:
            pesos_raw[m] = c["wins"] / c["total"]
        else:
            pesos_raw[m] = 0.5  # prior neutro se menos de 3 trades

    total = sum(pesos_raw.values()) or 1.0
    fator = 2.0 / total  # normaliza para somar 2 (PUMP + REVERSAL)
    _mode_weights = {
        m: round(min(max(v * fator, MODE_WEIGHT_MIN), MODE_WEIGHT_MAX), 3)
        for m, v in pesos_raw.items()
    }


def definir_modo_operacional(mtf_context, df5: pd.DataFrame = None,
                              symbol: str = "ETHUSDT",
                              trades_recentes: list = None) -> tuple[str, float]:
    """
    Comandante v2 — escolhe o modo operacional com:
      - Scores de confiança (ADX, Bollinger, RSI, volume, EMAs)
      - Histerese (MIN_MODE_BARS antes de trocar)
      - Pesos por performance recente
      - STANDBY quando nenhum score ≥ limiar (CONF_THRESHOLD_ENTRY na entrada,
        CONF_THRESHOLD_HOLD na manutenção)

    Retorna (modo, confiança) onde confiança ∈ [0, 100].
    Compatível com a assinatura antiga — df5 e symbol são opcionais.
    """
    global _cmd_state

    # ── Fallback para lógica antiga se df5 não foi passado ───────────────────
    # BREAKOUT removido — fallback agora só decide entre PUMP/REVERSAL/STANDBY.
    if df5 is None or len(df5) < 30:
        tendencia_macro_forte = mtf_context.h1_ema50 > mtf_context.h1_ema200
        forca_15m = mtf_context.m15_ema20 > mtf_context.m15_ema50
        if tendencia_macro_forte and forca_15m:
            return "PUMP", 80.0
        elif not tendencia_macro_forte and mtf_context.h1_rsi < 40:
            return "REVERSAL", 60.0
        else:
            return "STANDBY", 0.0

    # ── Atualiza pesos se trades foram passados ───────────────────────────────
    if trades_recentes:
        atualizar_pesos_por_performance(trades_recentes)

    # ── Calcula scores do 5min ────────────────────────────────────────────────
    scores = calcular_scores_modo(df5)

    # ── Aplica pesos por performance recente ─────────────────────────────────
    scores_ponderados = {
        m: round(scores[m] * _mode_weights.get(m, 1.0), 1)
        for m in scores
    }

    # ── Histerese — estado atual do símbolo ──────────────────────────────────
    state = _cmd_state.get(symbol, {
        "mode": "STANDBY", "conf": 0.0, "bars_in_mode": 0
    })

    # ── Escolhe o melhor candidato ────────────────────────────────────────────
    melhor_modo = max(scores_ponderados, key=scores_ponderados.get)
    melhor_conf = scores_ponderados[melhor_modo]

    # Confirmação MTF para o candidato — reforça ou penaliza o score
    tendencia_macro = mtf_context.h1_ema50 > mtf_context.h1_ema200
    forca_15m       = mtf_context.m15_ema20 > mtf_context.m15_ema50

    # PUMP: penaliza só em colapso macro severo (EMA50 1h >2% abaixo da EMA200),
    # alinhado com is_market_trending_up(pump_mode=True) e o filtro MTF do
    # security.py — pump de recuperação começa ANTES da EMA50 cruzar a EMA200,
    # então usar "not tendencia_macro" aqui matava o score do pump na origem.
    if melhor_modo == "PUMP":
        colapso_severo = mtf_context.h1_ema50 < mtf_context.h1_ema200 * 0.980
        if colapso_severo:
            melhor_conf *= 0.7   # penaliza só em downtrend macro severo
        elif not forca_15m:
            melhor_conf *= 0.9   # leve penalização se 15m ainda não confirmou

    if melhor_modo == "REVERSAL" and tendencia_macro and mtf_context.h1_rsi > 55:
        melhor_conf *= 0.6   # penaliza REVERSAL em tendência forte de alta
    # BREAKOUT removido — não há mais penalização para esse modo

    melhor_conf = round(melhor_conf, 1)

    # ── Aplica histerese ──────────────────────────────────────────────────────
    modo_atual    = state["mode"]
    bars_in_mode  = state["bars_in_mode"] + 1

    # Limiar depende se está ENTRANDO num modo novo ou MANTENDO o atual —
    # entrada exige mais convicção (CONF_THRESHOLD_ENTRY) que manutenção
    # (CONF_THRESHOLD_HOLD), evita tanto entrar em mercado fraco quanto sair
    # à toa de um trade que só teve uma oscilação momentânea de score.
    limiar_ativo = CONF_THRESHOLD_HOLD if (melhor_modo == modo_atual and modo_atual != "STANDBY") else CONF_THRESHOLD_ENTRY

    if melhor_conf < limiar_ativo:
        # Não bateu o limiar necessário para este caso (entrada ou manutenção)
        novo_modo = "STANDBY"
        nova_conf = melhor_conf
    elif melhor_modo != modo_atual:
        if bars_in_mode < MIN_MODE_BARS and modo_atual != "STANDBY":
            # Ainda no período mínimo — mantém modo atual
            novo_modo = modo_atual
            nova_conf = state["conf"]
        else:
            # Período mínimo cumprido — pode trocar
            novo_modo = melhor_modo
            nova_conf = melhor_conf
            bars_in_mode = 0
    else:
        # Mesmo modo — mantém com novo score
        novo_modo = modo_atual
        nova_conf = melhor_conf

    # ── Persiste estado ───────────────────────────────────────────────────────
    _cmd_state[symbol] = {
        "mode":         novo_modo,
        "conf":         nova_conf,
        "bars_in_mode": bars_in_mode,
    }

    return novo_modo, nova_conf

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
TAKE_PROFIT_PARTIAL_QTY = 0.50
MIN_CAPITAL_FOR_PUMP    = 20.0
MIN_ORDER_USDT          = 10.0
ANTI_TOP_DIST_EMA       = 0.025    # RESTAURADO 20/jul ao valor original — avoid_buying_top() não é mais chamado no path de entrada (revertido), mantendo fiel ao estado comprovado dos trades #11-23.
ANTI_TOP_MOVE_5C        = 0.030

# ── Filtro de TOPO DE RANGE (máxima recente) ──────────────────────────────────
# avoid_buying_top() só pega spike rápido (EMA20 + 5 candles). Não pega o
# padrão "preço voltou pro topo de um range lateral que já rejeitou antes" —
# caso real: PUMP_TICK score=98/100 comprou a $1769.92, bem perto da máxima
# das últimas 3h (~$1777), dentro de um mercado em lateralização de 5h+.
# Esse filtro bloqueia compra perto da máxima recente, independente do score.
RANGE_TOP_LOOKBACK_CANDLES = 36    # 36 candles de 5min = 3h
RANGE_TOP_DIST_PCT         = 0.01  # bloqueia se preço está a <1% da máxima do período

# ── Limite de extensão para o gate PUMP VERTICAL ──────────────────────────────
# RSI "fresco" (ver detect_pump_vertical) não garante que o preço não esteja
# já muito esticado em relação à EMA50 de 1h. Caso real: entrada @1929.85 com
# RSI=65 fresco, mas h1_ema50 já em 1844.20 (4.6% abaixo) — mercado exaurido,
# resultou em VELOCITY_STOP de -2.08%. RSI mede sequência de candles recentes,
# não distância estrutural da média — são medidas diferentes e complementares.
VERTICAL_MAX_EXT_H1_EMA50 = 0.03   # bloqueia se preço está >3% acima da EMA50 1h
ATR_MIN_PCT             = 0.0035  # ← OTIMIZADO Monte Carlo (era 0.003)
ATR_MIN_PCT_BREAKOUT    = 0.001
VOLUME_MIN_RATIO        = 0.5
REVERSAL_SCORE_MIN      = 4      # ← ENDURECIDO (era 3): exige mais confluência p/ entrar
REVERSAL_SCORE_MIN_AFTER_STOP = 6  # ← ENDURECIDO (era 5): ainda mais rígido após loss
CANDLE_SECONDS          = 300
POSITION_CHECK_INTERVAL = 15
ORDER_RETRY_ATTEMPTS    = 3
ORDER_RETRY_DELAY       = 2
DEFAULT_QTY_STEP        = 0.00001

# ── v6.5: Gestão de risco dinâmica ────────────────────────────────────────────
# ── v6.7: BREAKOUT — parâmetros otimizados via backtest (50k candles) ────────
BREAKOUT_SCORE_MIN       = 3
BREAKOUT_RESISTANCE_BARS = 15
BREAKOUT_MARGIN          = 0.002
BREAKOUT_VOL_MULT        = 1.1
BREAKOUT_RSI_MIN         = 45
BREAKOUT_RSI_MAX         = 75

BREAKEVEN_TRIGGER_PCT   = 0.009    # ← valor padrão; sobrescrito por load_live_config() (config do usuário)
BREAKEVEN_FEE_BUFFER    = 0.006    # cobre roundtrip de fee (2x FEE_RATE_PER_SIDE=0.4%) + ~0.2% de lucro líquido real. Era 0.002 (só metade da taxa) — todo trade que armava breakeven e recuava fechava como loss líquido mesmo com tag "BREAKEVEN".

# Taxa taker da CoinEx (confirmada pelo usuário: 0.20% por lado, sem desconto
# CET/VIP). Aplicada nos dois lados do trade (compra + venda) no cálculo de
# PnL reportado — antes disso, pnl_pct/pnl_usd eram calculados brutos, sem
# desconto nenhum de taxa, inflando o resultado mostrado no dashboard/histórico
# (mais visível nos trades pequenos de BREAKEVEN, onde a taxa consome uma
# fatia proporcionalmente maior do lucro).
FEE_RATE_PER_SIDE = 0.002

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
BREAKEVEN_TRIGGER_MIN_PCT   = 0.003   # piso de segurança absoluto (alinhado ao validate_config)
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
BREAKEVEN_RATCHET_ARM_BUFFER_PCT = 0.004  # 0.4% de margem extra antes de ratchear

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
        # O REVERSAL entra em correções dentro de tendência — RSI 1h < 40.
        # Não faz sentido exigir EMA50 > EMA200 (isso seria tendência de alta plena).
        # O que precisamos garantir:
        #   1h  → preço não está em colapso total (EMA50 não muito abaixo da EMA200)
        #   15min → slope não está em queda acelerada (estabilizando ou virando)

        if ctx.h1_ok:
            # Bloqueia se EMA50 estiver mais de 1% abaixo da EMA200 (colapso)
            # ← ENDURECIDO (era 2%): mercado fraco/lateral-baixista passa a ser
            # tratado como colapso mais cedo, em vez de "correção comprável".
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.99:
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} muito abaixo de "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} — colapso macro. Reversão bloqueada."
                )

            # ← MUDANÇA: exige slope do 1h >= 0 (estável ou subindo), não apenas
            # "não caindo forte". Antes: só bloqueava queda acelerada (<-0.3%),
            # deixando passar qualquer slope entre -0.3% e 0 como se fosse
            # correção comprável — isso permitia comprar em tendência de queda
            # lenta que nunca virava.
            if ctx.h1_slope < 0:
                return False, (
                    f"[MTF 1h] Slope EMA50(1h)={ctx.h1_slope:.2f} negativo — "
                    f"mercado 1h ainda não virou pra cima. Reversão bloqueada."
                )

        if ctx.m15_ok:
            # ← MUDANÇA: exige slope do 15min REALMENTE positivo (não apenas
            # "não caindo"), com um piso mínimo pra filtrar ruído de EMA quase
            # flat. É o timeframe de entrada — precisa confirmar força de
            # verdade, não só ausência de queda.
            slope_threshold_15 = ctx.m15_ema20 * 0.0005  # 0.05% mínimo de subida real
            if ctx.m15_slope < slope_threshold_15:
                return False, (
                    f"[MTF 15min] Slope EMA20(15m)={ctx.m15_slope:.4f} sem força de alta "
                    f"(mínimo exigido={slope_threshold_15:.4f}) — aguardar confirmação de subida."
                )

        return True, "OK"

    # ── Filtros para PUMP ──────────────────────────────────────────────────────
    # PUMP pode ocorrer mesmo com 15min comprimido, mas não contra o 1h inteiro
    if mode == "PUMP":
        if ctx.h1_ok:
            # PUMP pode iniciar recuperação mesmo com EMA50 abaixo da EMA200.
            # Só bloqueia se o bear macro for severo (>2% abaixo) — pumps de 8%
            # frequentemente começam exatamente quando EMA50 está 1-2% abaixo.
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.980:
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} muito abaixo de "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} (>{((1 - ctx.h1_ema50/ctx.h1_ema200)*100):.1f}%) "
                    f"— PUMP bloqueado em downtrend macro severo."
                )

            # NOVO: bloqueia slope fortemente negativo no 1h — sem isso, o gap
            # de EMA por si só não detecta quedas em curso (ex: EMA50 ainda
            # dentro de 2% da EMA200, mas caindo rápido no momento). Mesmo
            # threshold tolerante do REVERSAL (0.5%) — não queremos voltar a
            # perder pumps reais por excesso de cautela, só bloquear quedas
            # claramente aceleradas.
            slope_threshold_pump = ctx.h1_ema50 * 0.005   # 0.5%
            if ctx.h1_slope < -slope_threshold_pump:
                return False, (
                    f"[MTF 1h] Slope EMA50(1h)={ctx.h1_slope:.2f} em queda acelerada "
                    f"(limiar={-slope_threshold_pump:.2f}) — mercado caindo, PUMP bloqueado."
                )
        return True, "OK"

    # ── Filtros para BREAKOUT (v6.7) ───────────────────────────────────────────
    # DECISÃO DE DESIGN: slope do 1h NÃO é verificado.
    # O próprio rompimento com volume já confirma que o momentum virou.
    # Mantemos apenas EMA50 > EMA200 como filtro anti-bear macro.
    if mode == "BREAKOUT":
        if ctx.h1_ok:
            # ALINHADO com PUMP/REVERSAL (0.980 = 2%) — threshold de 0.995 (0.5%)
            # bloqueava BREAKOUT bem mais cedo que os outros modos, inflando
            # STANDBY mesmo quando PUMP/REVERSAL passariam o mesmo cenário.
            if ctx.h1_ema50 < ctx.h1_ema200 * 0.980:
                return False, (
                    f"[MTF 1h] EMA50(1h)=${ctx.h1_ema50:.2f} muito abaixo de "
                    f"EMA200(1h)=${ctx.h1_ema200:.2f} — "
                    f"BREAKOUT bloqueado em bear market macro severo."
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
        TAKE_PROFIT_PARTIAL_QTY = _safe_float(user_data.get("tp_partial_qty"),        0.50)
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
                return True, float(resp["data"].get("avg_price") or resp["data"].get("last_fill_price") or 0)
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
def is_market_trending_up(df: pd.DataFrame, pump_mode: bool = False) -> bool:
    """
    Detecta tendência de alta no 5min.

    pump_mode=False (REVERSAL/BREAKOUT):
        Critério conservador: EMA50 > EMA200 com slope positivo.
        Garante que só entramos em tendência macro estabelecida.

    pump_mode=True (PUMP):
        Critério calibrado para capturar pumps reais no 5min, derivado
        do backtest em dados diários que mostrou EMA20 > EMA50 + slope
        + ATR como o melhor filtro de entrada para pumps.

        Tradução diário → 5min:
          • EMA20 > EMA50     : mesmo conceito, timeframe correto (curto > médio)
          • Slope EMA20 > -0.2% em 6 barras (30min): equivalente ao threshold
            diário de -0.1%/dia — evita queda acelerada mas permite consolidação
          • ATR > 0.1% do preço (ATR_MIN_PCT_BREAKOUT): mínimo de volatilidade
            para movimento real existir (já usado no gate de candle para PUMP)

        Adicionalmente, mantém o critério de momentum forte (mom3 > 0.5%
        em 15min) como condição alternativa para capturar o início de pumps
        que ainda não têm EMA20 > EMA50 mas mostram aceleração real.
    """
    if len(df) < 50:
        return False

    c     = df["close"]
    e20   = calculate_ema(c, 20)
    e50   = calculate_ema(c, 50)
    e200  = calculate_ema(c, 200)
    price = float(c.iloc[-1])

    # ── Modo conservador (REVERSAL / BREAKOUT) ────────────────────────────────
    if not pump_mode:
        slope_e50 = e50.iloc[-1] - e50.iloc[-5]
        return bool(e50.iloc[-1] > e200.iloc[-1] and abs(slope_e50) > price * 0.001)

    # ── Modo PUMP — critério calibrado para 5min ──────────────────────────────

    # 1. EMA20 acima da EMA50 no 5min (tendência de curto prazo positiva)
    trend_short = float(e20.iloc[-1]) > float(e50.iloc[-1])

    # 2. Slope da EMA20 nas últimas 6 barras (30min) não em queda acelerada
    #    Threshold: -0.2% do valor da EMA20 em 30min
    #    (equivalente a ~-0.1%/dia no diário considerando escala de tempo)
    e20_now  = float(e20.iloc[-1])
    e20_prev = float(e20.iloc[-7]) if len(e20) >= 7 else e20_now
    slope_pct = (e20_now - e20_prev) / e20_prev if e20_prev > 0 else 0.0
    slope_ok = slope_pct > -0.002  # aceita consolidação, bloqueia queda forte

    # 3. ATR mínimo de 0.1% do preço — movimento real deve existir
    atr_now = float(calculate_atr(df).iloc[-1])
    atr_ok  = (atr_now / price) >= ATR_MIN_PCT_BREAKOUT  # 0.001 = 0.1%

    # Critério principal: todos os três satisfeitos
    criterio_principal = trend_short and slope_ok and atr_ok

    # Critério alternativo: momentum forte nos últimos 3 candles (15min)
    # captura o início de pumps antes do cruzamento EMA20/EMA50
    # Exige também ATR mínimo e slope não em colapso para evitar falsos positivos
    mom3 = (float(c.iloc[-1]) - float(c.iloc[-4])) / float(c.iloc[-4]) if len(c) >= 4 and float(c.iloc[-4]) > 0 else 0
    rsi_now = float(calculate_rsi(c).iloc[-1])
    momentum_forte = (
        mom3 > 0.005           # +0.5% em 3 candles de 5min (15min total)
        and rsi_now < 75       # sem sobrecompra extrema
        and slope_ok           # slope da EMA20 não em colapso
        and atr_ok             # volatilidade mínima presente
    )

    return criterio_principal or momentum_forte


def is_market_weak(df: pd.DataFrame) -> bool:
    e50   = calculate_ema(df["close"], 50)
    e200  = calculate_ema(df["close"], 200)
    slope = e50.iloc[-1] - e50.iloc[-5]
    return e50.iloc[-1] <= e200.iloc[-1] or abs(slope) < df["close"].iloc[-1] * 0.002


def has_enough_volatility(df: pd.DataFrame, price: float, pump_mode: bool = False) -> bool:
    """
    pump_mode=True: usa ATR_MIN_PCT_BREAKOUT (0.10%), o mesmo threshold
    permissivo do gate de candle-close para PUMP/BREAKOUT — antes este loop
    usava ATR_MIN_PCT (0.35%), 3.5x mais restritivo, atrasando a detecção
    via tick (15s) justamente no cenário que ela existe para resolver:
    pumps que começam entre candles de 5min.
    """
    threshold = ATR_MIN_PCT_BREAKOUT if pump_mode else ATR_MIN_PCT
    return calculate_atr(df).iloc[-1] / price >= threshold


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


def is_near_range_top(df: pd.DataFrame) -> tuple[bool, float]:
    """
    Bloqueia compra se o preço atual está muito perto da máxima das últimas
    RANGE_TOP_LOOKBACK_CANDLES velas — pega o padrão "topo de range lateral"
    que avoid_buying_top() não cobre (esse mede spike rápido via EMA20/5
    candles; este mede posição relativa dentro do range recente, não importa
    a velocidade de chegada até lá).
    Retorna (bloqueado: bool, max_recente: float).
    """
    janela = df["high"].iloc[-RANGE_TOP_LOOKBACK_CANDLES:]
    if len(janela) < 2:
        return False, 0.0
    max_recente = float(janela.max())
    price = float(df["close"].iloc[-1])
    if max_recente <= 0:
        return False, max_recente
    dist_pct = (max_recente - price) / max_recente
    return dist_pct < RANGE_TOP_DIST_PCT, max_recente


# ══════════════════════════════════════════════════════════════════════════════
# 📡 SINAIS (5min)
# ══════════════════════════════════════════════════════════════════════════════
def detect_pump(df: pd.DataFrame) -> bool:
    """
    Detecta INÍCIO de pump com indicadores leading.
    Parâmetros otimizados via Monte Carlo.
    """
    c = df["close"]
    v = df["volume"]
    high = df["high"]
    low = df["low"]
    
    upper, mid, lower = calculate_bollinger(c)
    rsi = calculate_rsi(c)
    
    price = float(c.iloc[-1])
    price_prev = float(c.iloc[-2])
    rsi_val = float(rsi.iloc[-1])
    vol_current = float(v.iloc[-1])
    vol_ma5 = float(v.rolling(5).mean().iloc[-1])
    
    # Aceleração (otimizado: 1.20x)
    candle_range = (high.iloc[-1] - low.iloc[-1]) / price if price > 0 else 0
    avg_range = ((high - low) / c).rolling(14).mean().iloc[-1]
    avg_range = float(avg_range) if not pd.isna(avg_range) else 0.01
    aceleracao = candle_range > avg_range * 1.20  # ← OTIMIZADO

    # Volume crescendo (voto, não bloqueio — revertido 20/jul, ver histórico)
    volume_crescendo = vol_current > vol_ma5 * 1.1

    # Momentum positivo
    momentum = (price - price_prev) / price_prev if price_prev > 0 else 0
    momentum_positivo = momentum > 0.0005

    # RSI com fôlego (otimizado: 62) — PRÉ-REQUISITO OBRIGATÓRIO.
    # RESTAURADO 20/jul: essa é a versão exata que rodou nos trades #11-23
    # (92.8% win rate). O redesign de score contínuo foi tentativa não
    # validada — voltando pro que tinha dado comprovado.
    rsi_ok = rsi_val < 62  # ← OTIMIZADO
    if not rsi_ok:
        logger.info(
            f"🔍 PUMP early check: BLOQUEADO por RSI sem fôlego "
            f"rsi={rsi_val:.1f} (>= 62) — não avalia demais condições"
        )
        return False

    # Preço saindo da banda média
    banda_ok = price > mid.iloc[-1] * 1.01

    # Bandas contraindo
    bb_width = (upper.iloc[-1] - lower.iloc[-1]) / mid.iloc[-1] if mid.iloc[-1] > 0 else 0
    bb_width_prev = ((upper.iloc[-2] - lower.iloc[-2]) / mid.iloc[-2]) if len(mid) >= 2 and mid.iloc[-2] > 0 else bb_width
    bandas_contraindo = bb_width < bb_width_prev * 0.98

    condicoes = [aceleracao, volume_crescendo, momentum_positivo, banda_ok, bandas_contraindo]
    total_ok = sum(condicoes) >= 3

    logger.info(
        f"🔍 PUMP early check: rsi_ok={rsi_ok}({rsi_val:.1f}) [OBRIGATORIO-OK] | "
        f"acel={aceleracao} vol_cresc={volume_crescendo} "
        f"mom={momentum:.4f}(ok={momentum_positivo}) "
        f"banda_ok={banda_ok} bb_contraindo={bandas_contraindo} | "
        f"total={sum(condicoes)}/5"
    )

    return total_ok


def detect_pump_vertical(df: pd.DataFrame) -> bool:
    """
    Gate SEPARADO para movimento vertical rápido — o detect_pump() normal
    trava porque o RSI (indicador mais sensível) cruza o teto de 62 antes
    de acel/mom/volume terem tempo de confirmar juntos, quando o preço sobe
    forte em poucos candles (caso real: RSI 59.6→66.5 em 24 segundos).

    Só libera entrada tolerando RSI mais alto (até 85) por DOIS caminhos
    possíveis (basta 1 dos 2 confirmar):

    CAMINHO 1 — RAJADA (tick único, o original):
      1. RSI acabou de cruzar 62 (RSI de 3 candles atrás ainda < 65)
      2. Aceleração forte no candle atual (1.5x a média)
      3. Volume forte no candle atual (1.3x a média)
      4. Momentum forte no candle atual (>0.15%)
      Bom pra pump em 1 candle só. Fraco pra grind (sobe devagar, tick a
      tick, sem nenhum candle isolado se destacando em volume).

    CAMINHO 2 — GRIND (janela de 8 candles ≈ 1-1.5min, agregado):
      1. Deslocamento líquido do preço na janela > 0.20%
      2. Volume médio da janela > 1.05x a baseline (sustentado, não pico)
      3. Maioria dos candles da janela (>=60%) com fechamento positivo
      4. RSI fresco (mesma regra do caminho 1)
      Vota 3-de-4 (RSI é obrigatório dos 4, os outros 3 votam 2-de-3) —
      pega movimento real sustentado sem depender de 1 indicador isolado
      travando tudo (caso real: 23:50→00:08 de 21/jul, RSI e momentum
      confirmados por minutos, só vol_forte de tick nunca bateu, bot só
      entrou no fim do movimento, perdendo 0.75% dele).

    Pesos/janela são estimativa inicial — calibrar depois de rodar com
    mais trades reais desse caminho.

    Quem chama este gate DEVE reduzir o tamanho da posição (é mais arriscado
    que o gate normal) — ver metade do RISK_PER_TRADE no ponto de entrada.
    """
    c = df["close"]
    v = df["volume"]
    high = df["high"]
    low = df["low"]

    rsi = calculate_rsi(c)
    rsi_val = float(rsi.iloc[-1])
    # Compara com o RSI de 3 candles atrás (~15min), não a vela imediatamente
    # anterior — exigir rsi_prev<62 na vela -1 provou ser quase impossível de
    # acertar num tick de 15s (o RSI já cruza 62 e segue subindo entre uma
    # checagem e outra). 3 candles dá uma janela real pra pegar o INÍCIO do
    # movimento sem deixar passar pump que já rodou muito tempo (>15min).
    rsi_15m_atras = float(rsi.iloc[-4]) if len(rsi) >= 4 else rsi_val

    price = float(c.iloc[-1])
    price_prev = float(c.iloc[-2])
    vol_current = float(v.iloc[-1])
    vol_ma5 = float(v.rolling(5).mean().iloc[-1])

    candle_range = (high.iloc[-1] - low.iloc[-1]) / price if price > 0 else 0
    avg_range = ((high - low) / c).rolling(14).mean().iloc[-1]
    avg_range = float(avg_range) if not pd.isna(avg_range) else 0.01

    # Fresco = RSI ainda não estava esticado 15min atrás, e agora está numa
    # faixa de "subida forte mas ainda não exaurida" (62-85, não o 90+ que
    # já é tarde demais pra entrar com segurança).
    rsi_fresco = rsi_15m_atras < 65 and 62 <= rsi_val <= 85

    # ── Caminho 1: RAJADA (tick único) ──────────────────────────────────────
    aceleracao_forte = candle_range > avg_range * 1.5
    volume_forte = vol_current > vol_ma5 * 1.3
    momentum = (price - price_prev) / price_prev if price_prev > 0 else 0
    momentum_forte = momentum > 0.0015

    ok_rajada = rsi_fresco and aceleracao_forte and volume_forte and momentum_forte

    # ── Caminho 2: GRIND (janela agregada) ───────────────────────────────────
    JANELA = 8
    ok_grind = False
    disloc_pct = 0.0
    vol_janela_ratio = 0.0
    pct_candles_positivos = 0.0
    if len(c) >= JANELA + 1:
        price_janela_ini = float(c.iloc[-JANELA])
        disloc_pct = (price - price_janela_ini) / price_janela_ini if price_janela_ini > 0 else 0
        disloc_ok = disloc_pct > 0.0020   # 0.20% líquido na janela

        vol_baseline = float(v.rolling(20).mean().iloc[-1])
        vol_janela_media = float(v.iloc[-JANELA:].mean())
        vol_janela_ratio = vol_janela_media / vol_baseline if vol_baseline > 0 else 0
        vol_ok = vol_janela_ratio > 1.05  # sustentado, não pico de 1 tick

        closes_janela = c.iloc[-JANELA:]
        candles_positivos = (closes_janela.diff() > 0).sum()
        pct_candles_positivos = candles_positivos / JANELA
        maioria_positiva = pct_candles_positivos >= 0.6

        votos_grind = sum([disloc_ok, vol_ok, maioria_positiva])
        ok_grind = rsi_fresco and votos_grind >= 2   # 2-de-3 + RSI obrigatório

    ok = ok_rajada or ok_grind

    if rsi_fresco:
        # só loga em detalhe quando o RSI está na janela de interesse,
        # pra não poluir o log fora desse cenário
        logger.info(
            f"⚡ PUMP VERTICAL check: rsi_fresco={rsi_fresco}(15m_atras={rsi_15m_atras:.1f}→atual={rsi_val:.1f}) | "
            f"RAJADA[acel={aceleracao_forte} vol={volume_forte} mom={momentum:.4f}(forte={momentum_forte})]={ok_rajada} | "
            f"GRIND[disloc={disloc_pct*100:.2f}% vol_ratio={vol_janela_ratio:.2f} %pos={pct_candles_positivos*100:.0f}%]={ok_grind} | "
            f"ok={ok}"
        )

    return ok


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
    
    # ── Validações e formatação ──────────────────────────────────────────────
    # Arredonda notional para 2 casas decimais (USDT)
    notional = round(notional, 2)
    
    # Verifica notional mínimo
    min_notional = 10.0
    if notional < min_notional:
        logger.error(f"❌ Notional mínimo: ${notional:.2f} < ${min_notional:.2f} USDT")
        return
    
    # Verifica se notional é positivo
    if notional <= 0:
        logger.error(f"❌ Notional inválido: ${notional:.2f}")
        return
    
    logger.info(f"📊 Enviando ordem BUY: ${notional:.2f} USDT @ ~${price:.2f}")
    
    # ── Chamada da API ────────────────────────────────────────────────────────
    resp = place_market_order(API_KEY, API_SECRET, symbol, notional, "buy")

    if resp and resp.get("code") == 0:
        qty = float(resp["data"].get("filled_amount") or resp["data"].get("amount") or 0)
        bp  = float(resp["data"].get("avg_price") or resp["data"].get("last_fill_price") or price)

        if qty <= 0:
            logger.error(f"❌ Compra {symbol} qty=0 — resp={resp}")
            return

        trade_ref = f"{symbol}-{int(time.time())}"

        atr_pct = (raw_indicators or {}).get("atr_pct", 0.0)
        dyn_stop = _calc_dynamic_stop(bp, atr_pct)
        dyn_stop_pct = (1 - dyn_stop / bp) * 100

        # CRÍTICO: a ordem JÁ foi executada na exchange neste ponto. A partir
        # daqui, NADA pode causar perda do registro local — se qualquer etapa
        # abaixo lançar exceção sem isolamento, a função inteira aborta e o
        # bot "esquece" que comprou (a posição existe na CoinEx mas não no
        # dict positions nem no banco). Cada etapa de persistência tem seu
        # próprio try/except, e a atualização em memória (a mais crítica,
        # pois impede recompra duplicada) acontece primeiro e sem dependência
        # de nenhuma chamada externa (banco, clean_indicators, etc.).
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
            notify_buy(
                username=CTX.username, symbol=symbol, price=bp, qty=qty,
                total_usdt=qty * bp, strategy=mode,
            )
        except Exception as e:
            # Notificação é best-effort — nunca pode atrapalhar o fluxo da compra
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
                f"— a compra fue ejecutada en el exchange y la posición está siendo gestionada "
                f"normalmente, pero este trade no aparecerá en el historial. "
                f"qty={qty:.6f} precio=${bp:.2f} total=${qty*bp:.2f}: {e}"
            )
        # Reset mode to STANDBY after successful buy to avoid pump stick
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
# 🔄 LOOP PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════
def run_bot() -> None:
    global eth_last_print

    init_db()
    load_live_config()
    positions = load_positions()

    logger.info("🤖 Bot v6.6 — REVERSÃO MTF + GESTÃO DE RISCO ADAPTATIVA")
    logger.info(f"👤 Usuário : {CTX.username} (id={CTX.user_id})")
    logger.info(
        f"⚙️  Risk:{RISK_PER_TRADE*100:.0f}% "
        f"Stop:{STOP_LOSS_PERCENT*100:.1f}% "
        f"Trail(ativa em):{MIN_PROFIT_TO_TRAIL*100:.1f}% "
        f"Breakeven:+{BREAKEVEN_TRIGGER_PCT*100:.1f}% "
        f"MTF:1h+15min+5min"
    )

    last_ts = 0

    def _get_current_atr(symbol: str, buy_price: float) -> tuple[float, float, bool]:
        """
        Retorna (atr_valor_absoluto, atr_pct, momentum_fraco) calculado sobre
        os últimos candles. Usado pelo trigger dinâmico de breakeven e pelo
        ratchet — mesma fonte de verdade, evita computar duas vezes por tick.
        Fallback conservador: 0.5% do preço de compra se a busca falhar.

        momentum_fraco: True se o preço ainda está subindo, mas o candle mais
        recente andou bem menos que a média dos candles anteriores — sinal de
        "subindo mas perdendo força" (desaceleração), mesmo sem ATR ter caído
        (ATR mede volatilidade, não direção/força — os dois são diferentes).
        """
        atr_val = buy_price * 0.005  # fallback
        momentum_fraco = False
        try:
            _c = fetch_candles(symbol, INTERVAL, 20)
            if _c and len(_c) >= 15:
                _df = pd.DataFrame(_c, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                for _col in ["high", "low", "close"]:
                    _df[_col] = pd.to_numeric(_df[_col], errors="coerce")
                _df.dropna(subset=["high", "low", "close"], inplace=True)
                atr_val = float(calculate_atr(_df).iloc[-1])

                closes = _df["close"].tail(MOMENTUM_WEAK_LOOKBACK + 1).values
                if len(closes) >= MOMENTUM_WEAK_LOOKBACK + 1:
                    moves = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
                    mom_atual  = moves[-1]
                    mom_antes  = moves[:-1]
                    media_antes = sum(mom_antes) / len(mom_antes) if mom_antes else 0.0
                    # Ainda subindo (mom_atual > 0), mas claramente mais fraco
                    # que a média anterior — desaceleração, não reversão.
                    if mom_atual > 0 and media_antes > 0 and mom_atual < media_antes * MOMENTUM_WEAK_RATIO:
                        momentum_fraco = True
        except Exception as _e:
            logger.warning(f"⚠️ ATR/momentum corrente {symbol}: {_e} — usando fallback")

        atr_pct = (atr_val / buy_price) if buy_price > 0 else 0.0
        return atr_val, atr_pct, momentum_fraco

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

                # ── Guard de velocidade: reversão violenta entre ticks ────────
                # O ratchet/trailing normal calcula distância com base em ATR
                # (volatilidade MÉDIA recente) — bom pra ruído comum, mas não
                # reage rápido o bastante a um candle de reversão em V muito
                # mais violento que o normal (ex: pump que desaba quase todo
                # de uma vez). Aqui comparamos preço deste tick com o do tick
                # ANTERIOR (não com o topo) — se a queda entre os dois ticks
                # for anormalmente rápida, sai imediatamente, sem esperar o
                # stop calculado por ATR. MESMA ordem única de sempre, só
                # dispara mais cedo — não adiciona taxa nenhuma.
                _last_tick_price = pos.get("last_tick_price")
                pos["last_tick_price"] = price
                if _last_tick_price and _last_tick_price > 0:
                    _tick_velocity = (price - _last_tick_price) / _last_tick_price
                    if _tick_velocity <= -VELOCITY_CRASH_THRESHOLD:
                        v_tag = "BREAKEVEN" if pos.get("breakeven_active") else "STOP"
                        logger.warning(
                            f"⚡🔻 VELOCITY CRASH {symbol} | queda de {_tick_velocity*100:.2f}% "
                            f"entre ticks | saída imediata (não espera o stop {v_tag} calculado)"
                        )
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                        if ok:
                            pu, pp = _calc_pnl_net(pos["buy_price"], ep, pos["quantity"])
                            # Cooldown/penalty decididos pelo PnL LÍQUIDO real, não pela
                            # flag breakeven_active — um "BREAKEVEN" que fechou negativo
                            # (taxas comendo o colchão) é um LOSS de verdade e precisa do
                            # mesmo cooldown longo + penalty de score que um STOP normal.
                            is_real_loss = pp < 0
                            exit_reason = f"VELOCITY_{'STOP' if is_real_loss else v_tag}"
                            update_trade_result_db(
                                trade_ref=pos["trade_ref"], user_id=CTX.user_id,
                                pnl_pct=pp, pnl_usd=pu, exit_reason=exit_reason,
                            )
                            delete_position(CTX.user_id, symbol)
                            positions.pop(symbol)
                            if is_real_loss:
                                cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_STOP
                                _register_stop_penalty(symbol)
                            else:
                                cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_BREAKEVEN
                            logger.info(
                                f"⚡ VELOCITY EXIT {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| {'🛑 LOSS→penalty' if is_real_loss else '✅ ok'}"
                            )
                            try:
                                notify_sell(
                                    username=CTX.username, symbol=symbol, price=ep,
                                    qty=pos["quantity"], total_usdt=ep * pos["quantity"],
                                    pnl_usdt=pu, pnl_pct=pp, exit_reason=exit_reason,
                                )
                            except Exception as e:
                                logger.warning(f"⚠️ Falha ao notificar venda via Telegram ({symbol}): {e}")
                        else:
                            sync_position_with_exchange(symbol, positions)
                        continue
                _save_single_position(symbol, pos)

                # ── Breakeven em trigger ADAPTATIVO por ATR + momentum ───────
                # A BASE é o valor configurado pelo usuário (BREAKEVEN_TRIGGER_PCT,
                # slider). O ATR modula essa base dentro de 60%–160%. Depois disso,
                # se o preço estiver subindo mas COM MENOS FORÇA que os candles
                # anteriores (momentum_fraco), aperta ainda mais o trigger —
                # trava lucro mais cedo quando a subida já dá sinal de estar
                # perdendo fôlego, sem precisar o usuário mexer no slider na mão.
                _atr_val_be, _atr_pct_be, _momentum_fraco = _get_current_atr(symbol, pos["buy_price"])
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
                    pos["breakeven_armed_price"] = price  # referência p/ buffer do ratchet
                    _save_single_position(symbol, pos)
                    logger.info(
                        f"🔒 BREAKEVEN ativado {symbol} | trigger_din={breakeven_trigger_dyn*100:.2f}% "
                        f"(atr%={_atr_pct_be*100:.2f}, momentum_fraco={_momentum_fraco}) | "
                        f"stop → ${be_price:.2f} (+{BREAKEVEN_FEE_BUFFER*100:.1f}%)"
                    )

                # ── Ratchet: nível de breakeven SOBE com o preço, nunca desce ──
                # Distância = max(ATR*multiplicador, piso mínimo %) — evita colchão
                # minúsculo quando o mercado está com ATR muito baixo (o que causou
                # venda prematura numa correção normal, sem reversão de tendência).
                # Buffer de confirmação: só ratcheia de verdade depois que o preço já
                # subiu BREAKEVEN_RATCHET_ARM_BUFFER_PCT além do preço de trigger —
                # dá um respiro logo após o breakeven ativar. Momentum fraco aperta
                # a distância também, mesma lógica do trigger acima.
                if pos.get("breakeven_active"):
                    floor_be   = pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER)
                    armed_from = pos.get("breakeven_armed_price", floor_be)

                    if price >= armed_from * (1 + BREAKEVEN_RATCHET_ARM_BUFFER_PCT):
                        atr_dist  = _atr_val_be * BREAKEVEN_RATCHET_ATR_MULTIPLIER
                        min_dist  = pos["buy_price"] * BREAKEVEN_RATCHET_MIN_PCT
                        distance  = max(atr_dist, min_dist)
                        if _momentum_fraco:
                            distance *= MOMENTUM_WEAK_RATCHET_ADJUST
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

                # ── Stop: duas fases ───────────────────────────────────────────────────
                fixed_stop   = pos["buy_price"] * (1 - STOP_LOSS_PERCENT)
                dynamic_stop = pos.get("dynamic_stop", 0.0)

                if pos.get("breakeven_active"):
                    # Após breakeven: NUNCA desce abaixo dele
                    stop      = max(dynamic_stop, pos["buy_price"] * (1 + BREAKEVEN_FEE_BUFFER))
                    stop_type = "BREAKEVEN"
                else:
                    # Antes do breakeven: usa o mais protetivo (mais próximo do preço)
                    stop      = min(dynamic_stop, fixed_stop) if dynamic_stop > 0 else fixed_stop
                    stop_type = "ATR" if dynamic_stop > 0 else "padrão"

                stop_label = f"stop[{stop_type}]@${stop:.2f}"

                # ── 🛑 Stop Loss ──────────────────────────────────────────────
                if price <= stop:
                    stop_tag = "BREAKEVEN" if pos.get("breakeven_active") else "STOP"
                    logger.info(f"🛑 {stop_tag} {symbol} | {pct:+.2f}% | {stop_label}")
                    ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                    if ok:
                        pu, pp = _calc_pnl_net(pos["buy_price"], ep, pos["quantity"])
                        # Cooldown/penalty decididos pelo PnL LÍQUIDO real, não pela tag
                        # stop_tag — um "BREAKEVEN" que fechou negativo (taxa taker
                        # corroendo o colchão) é um LOSS de verdade e precisa do mesmo
                        # cooldown longo + penalty de score que um STOP normal.
                        is_real_loss = pp < 0
                        exit_reason  = "STOP" if is_real_loss else stop_tag
                        update_trade_result_db(
                            trade_ref   = pos["trade_ref"],
                            user_id     = CTX.user_id,
                            pnl_pct     = pp,
                            pnl_usd     = pu,
                            exit_reason = exit_reason,
                        )
                        delete_position(CTX.user_id, symbol)
                        positions.pop(symbol)
                        if is_real_loss:
                            cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_STOP
                            _register_stop_penalty(symbol)
                            logger.info(
                                f"🛑 {stop_tag}→LOSS {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| 🧊 cooldown {COOLDOWN_AFTER_STOP}s + penalty"
                            )
                        else:
                            cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_BREAKEVEN
                            logger.info(
                                f"✅ BREAKEVEN EXIT {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f} "
                                f"| 🧊 cooldown {COOLDOWN_AFTER_BREAKEVEN}s"
                            )
                        try:
                            notify_sell(
                                username=CTX.username, symbol=symbol, price=ep,
                                qty=pos["quantity"], total_usdt=ep * pos["quantity"],
                                pnl_usdt=pu, pnl_pct=pp, exit_reason=exit_reason,
                            )
                        except Exception as e:
                            logger.warning(f"⚠️ Falha ao notificar venda via Telegram ({symbol}): {e}")
                    else:
                        sync_position_with_exchange(symbol, positions)
                    continue

                # ── 💰 Take Profit parcial ────────────────────────────────────
                if not pos.get("tp_partial_done") and profit >= TAKE_PROFIT_PARTIAL_PCT:
                    pqty = pos["quantity"] * TAKE_PROFIT_PARTIAL_QTY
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
                        try:
                            notify_sell(
                                username=CTX.username, symbol=symbol, price=ep,
                                qty=pqty, total_usdt=ep * pqty,
                                pnl_usdt=pu, pnl_pct=pp, exit_reason="TP_PARTIAL",
                            )
                        except Exception as e:
                            logger.warning(f"⚠️ Falha ao notificar venda via Telegram ({symbol}): {e}")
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
                    # ← OTIMIZADO Monte Carlo: usa ATR_STOP_MULTIPLIER global (2.2x)
                    # em vez de valor hardcoded 2.5 — alinhado com a constante do sistema
                    ATR_MULTIPLIER = ATR_STOP_MULTIPLIER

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
                    
                    # Piso de segurança: nunca sai abaixo do breakeven (que agora
                    # também sobe via ratchet). CORRIGIDO: era min(), o que travava
                    # a saída no valor ANTIGO e fixo do breakeven mesmo com o trail
                    # ATR mais alto — anulava o ganho do trailing pós-breakeven.
                    if pos.get("breakeven_active"):
                        trail = max(trail, pos.get("dynamic_stop", 0.0))
                    
                    # ── Execução da Saída ─────────────────────────────────────
                    if price <= trail:
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                        if ok:
                            pu, pp = _calc_pnl_net(pos["buy_price"], ep, pos["quantity"])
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
                            try:
                                notify_sell(
                                    username=CTX.username, symbol=symbol, price=ep,
                                    qty=pos["quantity"], total_usdt=ep * pos["quantity"],
                                    pnl_usdt=pu, pnl_pct=pp, exit_reason="TRAIL_ATR",
                                )
                            except Exception as e:
                                logger.warning(f"⚠️ Falha ao notificar venda via Telegram ({symbol}): {e}")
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

            # ══════════════════════════════════════════════════════════════════
            # ⚡ TICK PUMP — roda a cada 15s entre candles
            # Quando o Comandante classifica PUMP, não espera virada de candle.
            # Usa cache de candles (TTL 20s) para evitar spam de API.
            # ══════════════════════════════════════════════════════════════════

            # Atualiza ts do mtf_cache.json a cada tick para evitar stale
            # no dashboard — indicadores 1h/15m só mudam na virada de candle
            # mas o ts precisa ser recente para o dashboard não mostrar stale
            try:
                _mtf_tick_path = _pl.Path(os.path.join(ROOT_DIR, "app", "database")) / "mtf_cache.json"
                if _mtf_tick_path.exists():
                    _mtf_tick_data = _json.loads(_mtf_tick_path.read_text(encoding="utf-8"))
                    _mtf_tick_data["ts"] = int(now)
                    _mtf_tick_path.write_text(_json.dumps(_mtf_tick_data, indent=2), encoding="utf-8")
            except Exception:
                pass
            for symbol in SYMBOLS:
                # ✅ PRIMEIRO: verifica se já tem posição
                if symbol in positions:
                    logger.info(f"⏭️ TICK PUMP ignorado: {symbol} já tem posição aberta.")
                    _current_mode[symbol] = "STANDBY"
                    continue
                
                # ✅ SEGUNDO: verifica se o modo atual é PUMP
                if _current_mode.get(symbol) != "PUMP":
                    continue
                
                # ✅ TERCEIRO: verifica cooldown e limite de trades
                if time.time() < cooldown_until.get(symbol, 0):
                    continue
                if len(positions) >= MAX_CONCURRENT_TRADES:
                    continue

                # Cache de candles 5min com TTL curto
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

                # Filtros rápidos — sem recalcular MTF (já cacheado)
                if not has_enough_volatility(df_tick, price_tick, pump_mode=True):
                    continue
                if not has_enough_volume(df_tick):
                    continue
                if not is_market_trending_up(df_tick, pump_mode=True):
                    continue

                _is_vertical = False
                if not detect_pump(df_tick):
                    # Fallback: pode ser movimento vertical rápido que o gate
                    # normal não pega (RSI cruza 62 antes de acel/vol/mom
                    # confirmarem juntos). Só libera com critérios mais
                    # rígidos — ver detect_pump_vertical().
                    if detect_pump_vertical(df_tick):
                        _is_vertical = True
                    else:
                        continue
                # avoid_buying_top REATIVADO: trailing stop protege DEPOIS da
                # compra (limita perda), mas não evita comprar caro no início —
                # são duas proteções diferentes, não substitutas. Foi
                # justamente a ausência desta checagem que causou compra no
                # topo do próprio pump que o bot acabara de vender via
                # breakeven minutos antes.
                #
                # EXCEÇÃO: entrada vinda do gate vertical (_is_vertical) já
                # exige RSI fresco + aceleração + volume + momentum fortes
                # simultâneos — confirmação mais rígida que o normal. Pular
                # os dois filtros de topo aqui, porque "preço perto da
                # máxima recente" é o comportamento ESPERADO de um rompimento
                # vertical genuíno, não um sinal de topo de range morto (foi
                # o que bloqueou um pump real de +4% em 15/07: gate vertical
                # deu ok=True e o filtro de range barrou mesmo assim).
                # Reutiliza o MtfContext já cacheado pelo Comandante — precisa
                # vir antes dos filtros de topo pro gate de extensão do
                # vertical usar h1_ema50.
                mtf_tick = fetch_mtf_context(symbol)

                if not _is_vertical:
                    # REVERTIDO 20/jul: avoid_buying_top foi reativado em 12/jul
                    # junto com volume/momentum obrigatórios — mesmo pacote
                    # ligado à queda de winrate de 92.8% (trades #10-23) pra
                    # 11% (trades #24-32). A estratégia depende de entrar
                    # rápido e usar breakeven/ratchet apertado pra travar
                    # lucro cedo; atrasar a entrada esperando confirmação
                    # de "não é topo" tirou o motor que fazia isso funcionar.
                    _range_blocked, _range_max = is_near_range_top(df_tick)
                    if _range_blocked:
                        logger.info(
                            f"🚫 TICK PUMP {symbol} bloqueado: preço @{df_tick['close'].iloc[-1]:.2f} "
                            f"perto da máxima de {RANGE_TOP_LOOKBACK_CANDLES} candles (${_range_max:.2f}) "
                            f"— possível topo de range lateral"
                        )
                        continue
                else:
                    # Gate de EXTENSÃO pro vertical: RSI "fresco" (resetou
                    # recentemente) não significa que o preço não esteja já
                    # muito esticado em relação à média de 1h. Caso real:
                    # entrada @1929.85 com RSI=65 "fresco", mas h1_ema50 já
                    # estava em 1844.20 — 4.6% abaixo, mercado já exaurido.
                    # RSI mede sequência recente de candles, não distância
                    # estrutural da média — são coisas diferentes.
                    _dist_h1_ema50 = (
                        (price_tick - mtf_tick.h1_ema50) / mtf_tick.h1_ema50
                        if mtf_tick.h1_ema50 > 0 else 0
                    )
                    if _dist_h1_ema50 > VERTICAL_MAX_EXT_H1_EMA50:
                        logger.info(
                            f"🚫 TICK PUMP VERTICAL {symbol} bloqueado: preço "
                            f"{_dist_h1_ema50*100:.1f}% acima da EMA50 1h (${mtf_tick.h1_ema50:.2f}) "
                            f"— já esticado demais, risco de exaustão/reversão"
                        )
                        continue


                mtf_ok, mtf_reason = is_higher_tf_aligned(mtf_tick, mode="PUMP")
                if not mtf_ok:
                    logger.warning(f"🚫 TICK PUMP {symbol} bloqueado MTF: {mtf_reason}")
                    continue

                # Monta raw_indicators mínimo para is_market_safe e log
                _rsi_tick = float(calculate_rsi(df_tick["close"]).iloc[-1])
                _atr_tick = float(calculate_atr(df_tick).iloc[-1])
                _atr_pct_tick = (_atr_tick / price_tick * 100) if price_tick > 0 else 0.0
                _vol_ratio_tick = (
                    df_tick["volume"].iloc[-1] / df_tick["volume"].rolling(20).mean().iloc[-1]
                    if df_tick["volume"].rolling(20).mean().iloc[-1] > 0 else 1.0
                )
                raw_tick = {
                    "rsi":       _rsi_tick,
                    "ema20":     float(calculate_ema(df_tick["close"], 20).iloc[-1]),
                    "ema50":     float(calculate_ema(df_tick["close"], 50).iloc[-1]),
                    "ema200":    float(calculate_ema(df_tick["close"], 200).iloc[-1]),
                    "atr_pct":   _atr_pct_tick,
                    "macd_hist": float(calculate_macd(df_tick["close"])[2].iloc[-1]),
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

                if _is_vertical:
                    # DESATIVADO 25/jul — dados mostraram expectativa negativa
                    # nesse modo (-0.97%/trade, winrate 31% em 13 trades),
                    # contra +0.58%/trade do PUMP_TICK normal (92% winrate,
                    # 12 trades). Detecção continua rodando (só pra log/
                    # acompanhamento), mas não abre posição.
                    logger.info(f"⏭️ VERTICAL TICK PUMP {symbol} detectado mas DESATIVADO (modo não lucrativo) — não entra.")
                    continue

                saldo_tick = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                notional_tick = saldo_tick * RISK_PER_TRADE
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
                # Invalida cache de candles para próximo tick usar dado fresco
                _candle_cache.pop(symbol, None)

            # ── A cada novo candle de 5min ────────────────────────────────────
            cur_ts = int(now // CANDLE_SECONDS) * CANDLE_SECONDS
            if cur_ts > last_ts:
                last_ts = cur_ts
                load_live_config()

                saldo = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                logger.info(f"💰 Saldo: ${saldo:.2f} | Capital: ~${saldo * RISK_PER_TRADE:.2f}")

                
                for symbol in SYMBOLS:
                    # Inicializa variáveis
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

                    # Grava mtf_cache.json (código existente, mantido)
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

                    # Busca candles 5min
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

                    # ── Comandante v2 (definir trade_mode) ──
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
                    )

                    # Calcula scores para o dashboard
                    _scores_dashboard = calcular_scores_modo(df)

                    logger.info(
                        f"🤖 [Modo Comandante] {symbol} está em {trade_mode} "
                        f"(confiança={mode_conf:.0f}/100 | "
                        f"bruto PUMP={_scores_dashboard.get('PUMP',0):.0f} "
                        f"REV={_scores_dashboard.get('REVERSAL',0):.0f} | "
                        f"pesos PUMP={_mode_weights.get('PUMP',1):.2f} "
                        f"REV={_mode_weights.get('REVERSAL',1):.2f})"
                    )

                    # Atualiza cache do dashboard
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

                    # Captura o modo do ciclo ANTERIOR antes de sobrescrever —
                    # usado para exigir que o regime PUMP já estivesse
                    # confirmado no candle passado antes de liberar entrada
                    # via candle-close (evita comprar no candle cru em que o
                    # regime muda pela primeira vez).
                    _prev_mode = _current_mode.get(symbol, "STANDBY")

                    # Persiste modo para tick PUMP
                    _current_mode[symbol] = trade_mode

                    # Se STANDBY, pula
                    if trade_mode == "STANDBY":
                        logger.info(f"🛡️ {symbol} em lateralização. Preservando capital.")
                        continue

                    # Verifica posição e cooldown
                    if symbol in positions:
                        continue
                    if time.time() < cooldown_until.get(symbol, 0):
                        logger.info(f"🧊 {symbol} cooldown {int(cooldown_until[symbol] - time.time())}s")
                        continue
                    if len(positions) >= MAX_CONCURRENT_TRADES:
                        continue

                    # ── Calcula indicadores (AGORA QUE trade_mode ESTÁ DEFINIDO) ──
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
                    rev_score = score_reversal(df, mode=trade_mode)  # ← AGORA trade_mode DEFINIDO

                    # ADX e Bollinger
                    adx_series, _, _ = _calc_adx(df)
                    adx_val = float(adx_series.iloc[-1]) if not pd.isna(adx_series.iloc[-1]) else 0.0
                    bb_upper_series, _, _ = calculate_bollinger(df["close"])
                    bb_upper_val = float(bb_upper_series.iloc[-1]) if not pd.isna(bb_upper_series.iloc[-1]) else price
                    open_val = float(df["open"].iloc[-1])
                    close_val = float(df["close"].iloc[-1])

                    # Gate de ATR
                    _atr_min_check = (
                        ATR_MIN_PCT_BREAKOUT if trade_mode in ("PUMP", "BREAKOUT")
                        else ATR_MIN_PCT
                    )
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

                    # ── raw_indicators final ──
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

                    # ── Sinal PUMP ────────────────────────────────────────────
                    if trade_mode == "PUMP":
                        # GATE DE MATURAÇÃO: só libera entrada por candle-close
                        # se o regime PUMP já estava confirmado no candle
                        # ANTERIOR. Entradas no candle cru (regime recém-virado)
                        # tiveram win rate de 29% (2W/5L) vs 91% (10W/1L) do
                        # PUMP_TICK, que só dispara com regime já sustentado.
                        # A entrada rápida em pump real continua acontecendo
                        # via PUMP_TICK (tick de 15s), que não depende deste gate.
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
                                _e50_5m = float(calculate_ema(df["close"], 50).iloc[-1])
                                _e200_5m = float(calculate_ema(df["close"], 200).iloc[-1])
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
                                    f"RSI={rsi_val:.1f} | "
                                    f"1h EMA50={mtf.h1_ema50:.2f}/EMA200={mtf.h1_ema200:.2f}"
                                )
                                # DESATIVADO 25/jul — mantendo só PUMP_TICK ativo
                                # (dados: 92% winrate / +0.58% expectativa, vs
                                # esse modo candle-close que também sofreu
                                # loss grande recente). Detecção continua rodando
                                # pra log, mas não abre posição.
                                logger.info(f"⏭️ PUMP {symbol} detectado mas DESATIVADO (mantendo só PUMP_TICK) — não entra.")
                                continue

                    # ── Sinal BREAKOUT ──────────────────────────────────────
                    # BREAKOUT removido de definir_modo_operacional()/calcular_scores_modo() —
                    # trade_mode nunca mais será "BREAKOUT". Bloco abaixo é inalcançável,
                    # mantido apenas para referência caso o modo seja reativado no futuro.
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
                            _c = df["close"]
                            _v = df["volume"]
                            _rsi_ok = rsi_val <= 42
                            _ema_ok = ema20_val < ema50_val
                            _vol_ok = vol_ratio_val >= 0.5
                            _macd_v = float(calculate_macd(_c)[2].iloc[-1])
                            _macd_ok = _macd_v > 0
                            _bb_u, _, _bb_l = calculate_bollinger(_c)
                            _bb_ok = float(_c.iloc[-1]) <= float(_bb_l.iloc[-1]) * 1.01
                            logger.info(
                                f"⌛ Score insuficiente {symbol} ({rev_score}/{score_min}) | "
                                f"RSI≤42={'✅' if _rsi_ok else '❌'}({rsi_val:.1f}) | "
                                f"EMA20<50={'✅' if _ema_ok else '❌'} | "
                                f"VOL≥0.5={'✅' if _vol_ok else '❌'}({vol_ratio_val:.2f}x) | "
                                f"MACD+={'✅' if _macd_ok else '❌'} | "
                                f"BB_low={'✅' if _bb_ok else '❌'}"
                            )
                        else:
                            mtf_ok, mtf_reason = is_higher_tf_aligned(mtf, mode="REVERSAL")
                            if not mtf_ok:
                                logger.warning(f"🚫 REVERSÃO {symbol} bloqueada pelo MTF: {mtf_reason}")
                                continue

                            # ← NOVO: mesmo filtro anti-topo usado no PUMP, agora também
                            # no REVERSAL. Evita comprar depois que o preço já esticou
                            # (o "parece que entra no topo e cai logo em seguida").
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
                            # DESATIVADO 25/jul — mantendo só PUMP_TICK ativo.
                            # Detecção continua rodando pra log/acompanhamento,
                            # mas não abre posição.
                            logger.info(f"⏭️ REVERSÃO {symbol} detectada mas DESATIVADA (mantendo só PUMP_TICK) — não entra.")
                            continue
                            _execute_buy(
                                symbol, notional, price,
                                f"REVERSÃO(score={rev_score})",
                                positions, raw_indicators,
                            )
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