# ==============================================================================
# TRADER_BOT/app/bot/bot_signals.py
#
# Extraído de bot_v6.py (refatoração 19/ago) — funções PURAS de detecção de
# sinal e scoring: recebem DataFrame/contexto, devolvem número ou bool, sem
# tocar banco, exchange ou disco. Objetivo: isolar a lógica que decide "é
# pump/reversão/etc?" da lógica que executa ordem, salva posição, etc — mais
# fácil de ler, testar e (no futuro) fazer backtest isolado.
#
# NADA de comportamento foi alterado nessa extração além do já documentado:
# o teto de RSI=92 em detect_pump_vertical() foi removido (ver comentário na
# própria função) depois do pump de 19/ago (+18%) ter sido perdido inteiro
# por causa dele.
#
# Import no bot_v6.py:
#   from app.bot.bot_signals import (
#       MtfContext, is_higher_tf_aligned, calcular_scores_modo,
#       atualizar_pesos_por_performance, definir_modo_operacional,
#       get_mode_weights, is_market_trending_up, is_market_weak,
#       has_enough_volatility, has_enough_volume, avoid_buying_top,
#       is_near_range_top, detect_pump, detect_pump_vertical,
#       detect_breakout, score_reversal,
#       ATR_MIN_PCT, ATR_MIN_PCT_BREAKOUT, VOLUME_MIN_RATIO,
#       ANTI_TOP_DIST_EMA, ANTI_TOP_MOVE_5C,
#       RANGE_TOP_LOOKBACK_CANDLES, RANGE_TOP_DIST_PCT,
#       BREAKOUT_SCORE_MIN, BREAKOUT_RESISTANCE_BARS, BREAKOUT_MARGIN,
#       BREAKOUT_VOL_MULT, BREAKOUT_RSI_MIN, BREAKOUT_RSI_MAX,
#   )
# ==============================================================================

import logging
from dataclasses import dataclass

import pandas as pd

from app.indicators import (
    calc_rsi, calc_ema, calc_bollinger, calc_atr, calc_macd, calc_adx, calc_bb_width,
)

# Mesmo nome de logger que bot_v6.py usa — o handler já foi configurado lá
# (_setup_logger roda antes do run_bot chamar qualquer coisa daqui), então
# essas mensagens caem no mesmo bot.log, sem duplicar configuração.
logger = logging.getLogger("bot-v6-eth")

# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  CONSTANTES DE SINAL (subconjunto de bot_v6.py usado só por estas funções)
# ══════════════════════════════════════════════════════════════════════════════
ANTI_TOP_DIST_EMA       = 0.025    # RESTAURADO 20/jul ao valor original — avoid_buying_top() não é mais chamado no path de entrada (revertido), mantendo fiel ao estado comprovado dos trades #11-23.
ANTI_TOP_MOVE_5C        = 0.030

RANGE_TOP_LOOKBACK_CANDLES = 36    # 36 candles de 5min = 3h
RANGE_TOP_DIST_PCT         = 0.01  # bloqueia se preço está a <1% da máxima do período

ATR_MIN_PCT             = 0.0035  # ← OTIMIZADO Monte Carlo (era 0.003)
ATR_MIN_PCT_BREAKOUT    = 0.001
VOLUME_MIN_RATIO        = 0.5

BREAKOUT_SCORE_MIN       = 3
BREAKOUT_RESISTANCE_BARS = 15
BREAKOUT_MARGIN          = 0.002
BREAKOUT_VOL_MULT        = 1.1
BREAKOUT_RSI_MIN         = 45
BREAKOUT_RSI_MAX         = 75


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
#
# ANÁLISE DE LOGS (set/2026, ~2 semanas, 16 losses): 12/16 (75%) foram
# VELOCITY EXIT, não STOP fixo. Desses, 87% reverteram e voltaram a subir
# acima do preço de saída em minutos (mediana ~3-4min) — ruído, não reversão
# real. Vol realizada (1h) no momento do stop: quando BAIXA, taxa de "não
# recuperou" foi maior (2 dos 2 casos que nunca recuperaram em 6h ocorreram
# em vol baixa/moderada) — sinal de que o threshold fixo de 0.35% é raso
# demais relativo ao ruído natural em vol baixa e desnecessariamente apertado
# em vol alta. Escalando por ATR (mesmo padrão já usado no breakeven trigger,
# ver BREAKEVEN_ATR_REFERENCE_PCT) pra corrigir isso.
VELOCITY_CRASH_THRESHOLD = 0.0035

# Referência de ATR% "normal" pra esse guard — mesma ideia do breakeven
# (BREAKEVEN_ATR_REFERENCE_PCT), mas mantida separada de propósito: os dois
# mecanismos podem precisar calibração diferente no futuro, e o histórico diz
# que fixar como "a mesma constante" foi frágil antes (bug do trigger raso já
# documentado em BREAKEVEN_TRIGGER_MIN_PCT).
#
# CALIBRAÇÃO: 0.00085 (0.085%) é a MEDIANA real do ATR(14) em candles de 5min
# reconstruídos do log de ~5 semanas (ago-set/2026), não um valor herdado do
# breakeven — testei com 0.006 (valor do breakeven) primeiro e o ajuste batia
# sempre no piso, apertando o threshold em vez de alargar. Recalibrado a
# partir do dado real.
#
# BACKTEST (12 velocity crashes históricos, todos ruído confirmado por preço
# recuperando depois): com ADJUST_MAX=2.0, os 12/12 teriam sido evitados —
# mas isso é 100% de acerto num retrospecto que só tem exemplos de ruído,
# sem nenhum "crash de verdade" pra validar que o guard ainda protegeria
# nesse cenário. Por isso ADJUST_MAX ficou em 1.5 (mais conservador que o
# 2.0 testado) — ainda evita a maioria dos casos de ruído observados, mas
# deixa o guard mais sensível em vol extrema. Reavaliar depois de rodar
# um período real com essa mudança.
VELOCITY_CRASH_ATR_REFERENCE_PCT = 0.00085
VELOCITY_CRASH_ADJUST_MIN        = 0.7   # nunca menos que 70% do threshold base (vol baixa)
VELOCITY_CRASH_ADJUST_MAX        = 1.5   # até 1.5x o threshold base (vol alta) — ver nota acima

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
    rsi     = calc_rsi(close)
    ema20   = calc_ema(close, 20)
    ema50   = calc_ema(close, 50)
    adx, plus_di, minus_di = calc_adx(df)
    bb_width = calc_bb_width(df)

    upper_bb, mid_bb, _ = calc_bollinger(close)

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
    # AJUSTADO 21/ago: corte binário (rsi<75 → 24pts, senão 0) fazia RSI=73.7
    # pontuar IGUAL a RSI=50 — foi exatamente o caso do trade -2.00% de
    # 20/ago (RSI 73.7, quase no teto, mas contou como "com fôlego total").
    # Rampa linear: pontuação cheia até RSI 60, cai proporcionalmente até
    # zero em RSI 75 — RSI 73.7 agora vale ~2 pontos, não 24.
    if rsi_v <= 60:
        pump_score += 24
    elif rsi_v < 75:
        pump_score += 24 * (75 - rsi_v) / 15
    # rsi_v >= 75: 0 pontos (mantém o comportamento antigo pro teto)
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
        if c["total"] >= 8:  # era 3 — amostra pequena demais, 2/3 vs 1/3 já
            # empurrava o peso quase até o limite por puro ruído estatístico.
            pesos_raw[m] = c["wins"] / c["total"]
        else:
            pesos_raw[m] = 0.5  # prior neutro se menos de 8 trades

    total = sum(pesos_raw.values()) or 1.0
    fator = 2.0 / total  # normaliza para somar 2 (PUMP + REVERSAL)
    _mode_weights = {
        m: round(min(max(v * fator, MODE_WEIGHT_MIN), MODE_WEIGHT_MAX), 3)
        for m, v in pesos_raw.items()
    }


def definir_modo_operacional(mtf_context, df5: pd.DataFrame = None,
                              symbol: str = "ETHUSDT",
                              trades_recentes: list = None,
                              em_stop_penalty: bool = False) -> tuple[str, float]:
    """
    Comandante v2 — escolhe o modo operacional com:
      - Scores de confiança (ADX, Bollinger, RSI, volume, EMAs)
      - Histerese (MIN_MODE_BARS antes de trocar)
      - Pesos por performance recente
      - STANDBY quando nenhum score ≥ limiar (CONF_THRESHOLD_ENTRY na entrada,
        CONF_THRESHOLD_HOLD na manutenção)

    `em_stop_penalty`: True se o símbolo tomou stop recentemente (ver
    _in_stop_penalty em bot_v6.py). Antes o Comandante não sabia disso —
    log real mostrou "PUMP confiança=90" continuando igual por horas mesmo
    depois de 2 stops seguidos no mesmo regime. Agora aplica uma penalidade
    extra na confiança, então perdas repetidas no MESMO regime derrubam a
    confiança do próprio Comandante, não só bloqueiam localmente no TICK.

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

    if em_stop_penalty:
        melhor_conf *= 0.75  # regime que já causou stop recente = menos confiável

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


def get_mode_weights() -> dict:
    """
    Getter pro estado interno _mode_weights — bot_v6.py usa isso só pra
    logar (ex: "pesos PUMP=1.10 REV=0.90"). Como _mode_weights é reatribuído
    inteiro dentro de atualizar_pesos_por_performance() (via `global`), um
    `from bot_signals import _mode_weights` direto no bot_v6.py ficaria preso
    no valor do momento do import — esse getter sempre lê o valor atual.
    """
    return dict(_mode_weights)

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
# 🔬 FILTRO MTF — is_higher_tf_aligned()
# ══════════════════════════════════════════════════════════════════════════════
def is_higher_tf_aligned(ctx: MtfContext, mode: str = "REVERSAL", price: float = 0.0) -> tuple[bool, str]:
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

            # NOVO (análise de VELOCITY_STOP, set/2026): trades que entram já
            # "esticados" — sobrecomprados no 1h (RSI>70) E preço >3% acima da
            # EMA50(1h) — respondem por 40% dos VELOCITY_STOP históricos vs
            # 13-17% nos WINNERS/STOP normais. É o padrão de "perseguir o pump
            # tarde demais": o RSI alto sozinho não bloqueava porque muitos
            # PUMPs saudáveis também têm RSI 1h elevado — só a COMBINAÇÃO com
            # extensão de preço >3% da EMA50(1h) isola o caso ruim.
            # Simulação no histórico: bloquear essa combinação teria reduzido
            # o prejuízo total de -$4.41 para -$2.31 (79 trades) e subido o
            # win rate de 55.7% para 59.4%, sem cortar os WINNERS relevantes.
            if price > 0 and ctx.h1_ema50 > 0:
                ext_h1_pct = (price - ctx.h1_ema50) / ctx.h1_ema50 * 100
                if ctx.h1_rsi > 70 and ext_h1_pct > 3:
                    return False, (
                        f"[MTF 1h] PUMP esticado demais: h1_RSI={ctx.h1_rsi:.1f} (>70) "
                        f"e preço {ext_h1_pct:.2f}% acima da EMA50(1h) (>3%) — "
                        f"pump já avançado, risco de reversão rápida (VELOCITY_STOP)."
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
    e20   = calc_ema(c, 20)
    e50   = calc_ema(c, 50)
    e200  = calc_ema(c, 200)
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
    atr_now = float(calc_atr(df).iloc[-1])
    atr_ok  = (atr_now / price) >= ATR_MIN_PCT_BREAKOUT  # 0.001 = 0.1%

    # Critério principal: todos os três satisfeitos
    criterio_principal = trend_short and slope_ok and atr_ok

    # Critério alternativo: momentum forte nos últimos 3 candles (15min)
    # captura o início de pumps antes do cruzamento EMA20/EMA50
    # Exige também ATR mínimo e slope não em colapso para evitar falsos positivos
    mom3 = (float(c.iloc[-1]) - float(c.iloc[-4])) / float(c.iloc[-4]) if len(c) >= 4 and float(c.iloc[-4]) > 0 else 0
    rsi_now = float(calc_rsi(c).iloc[-1])
    momentum_forte = (
        mom3 > 0.005           # +0.5% em 3 candles de 5min (15min total)
        and rsi_now < 75       # sem sobrecompra extrema
        and slope_ok           # slope da EMA20 não em colapso
        and atr_ok             # volatilidade mínima presente
    )

    return criterio_principal or momentum_forte


def is_market_weak(df: pd.DataFrame) -> bool:
    e50   = calc_ema(df["close"], 50)
    e200  = calc_ema(df["close"], 200)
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
    return calc_atr(df).iloc[-1] / price >= threshold


def has_enough_volume(df: pd.DataFrame) -> bool:
    v   = df["volume"]
    v20 = v.rolling(20).mean().iloc[-1]
    v5  = v.iloc[-5:].mean()
    return True if v20 <= 0 else (v5 / v20) >= VOLUME_MIN_RATIO


def avoid_buying_top(df: pd.DataFrame) -> bool:
    c     = df["close"]
    e20   = calc_ema(c, 20)
    price = c.iloc[-1]
    prev  = c.iloc[-5]
    return (
        (price - e20.iloc[-1]) / price > ANTI_TOP_DIST_EMA
        and (price - prev) / prev > ANTI_TOP_MOVE_5C
    )


def is_overextended_from_tick_low(
    df_tick: pd.DataFrame,
    price: float,
    lookback: int = 12,
    max_ext_pct: float = 0.007,
) -> tuple[bool, float, float]:
    """
    Gate específico para entradas via TICK (15s) — mede quanto o preço atual
    já andou desde a mínima recente NO PRÓPRIO GRÁFICO DE TICK, não contra a
    EMA50 1h (que é lenta demais pra pegar esticamento intrabar).

    Problema que resolve: PUMP_TICK/PUMP_TICK_VERTICAL confirmam DEPOIS que
    RSI+aceleração+volume alinham, o que só acontece quando o impulso vertical
    já andou boa parte do caminho. O filtro de EMA50 1h não bloqueia isso
    porque uma média de 1h mal se move em poucos minutos. Este filtro mede a
    extensão real desde a mínima local (últimos `lookback` candles de tick),
    que é o que realmente captura "comprando o topo do pump".

    Retorna (bloqueado: bool, extensao_pct: float, minima_recente: float).
    """
    if len(df_tick) < lookback + 1:
        return False, 0.0, price
    janela = df_tick["low"].iloc[-lookback:]
    minima_recente = float(janela.min())
    if minima_recente <= 0:
        return False, 0.0, minima_recente
    ext_pct = (price - minima_recente) / minima_recente
    return ext_pct > max_ext_pct, ext_pct, minima_recente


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
    
    upper, mid, lower = calc_bollinger(c)
    rsi = calc_rsi(c)
    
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

    # RSI com fôlego (REATIVADO: 75)
    rsi_ok = rsi_val < 75  # ← REATIVADO: 62 → 75
    if not rsi_ok:
        logger.info(
            f"🔍 PUMP early check: BLOQUEADO por RSI sem fôlego "
            f"rsi={rsi_val:.1f} (>= 75) — não avalia demais condições"
        )
        return False

    # Preço saindo da banda média
    banda_ok = price > mid.iloc[-1] * 1.01

    # Bandas contraindo
    bb_width = (upper.iloc[-1] - lower.iloc[-1]) / mid.iloc[-1] if mid.iloc[-1] > 0 else 0
    bb_width_prev = ((upper.iloc[-2] - lower.iloc[-2]) / mid.iloc[-2]) if len(mid) >= 2 and mid.iloc[-2] > 0 else bb_width
    bandas_contraindo = bb_width < bb_width_prev * 0.98

    condicoes = [aceleracao, volume_crescendo, momentum_positivo, banda_ok, bandas_contraindo]
    # AJUSTADO 21/ago, com base em análise do trade -2.00% de 20/ago: passou
    # com total=3/5 via aceleracao+volume_crescendo+momentum_positivo, mas
    # banda_ok=False E bandas_contraindo=False — ou seja, nenhum sinal de
    # "rompimento fresco", só "tá se movendo". Esses dois critérios são os
    # únicos que diferenciam "movimento novo" de "perseguindo algo que já
    # andou muito"; os outros 3 (aceleração/volume/momentum) são reativos e
    # aparecem tanto em rompimentos frescos quanto em movimentos já esticados.
    # Agora exige >=3 votos E pelo menos um desses dois sinais de frescor.
    tem_sinal_fresco = banda_ok or bandas_contraindo
    total_ok = sum(condicoes) >= 3 and tem_sinal_fresco

    logger.info(
        f"🔍 PUMP early check: rsi_ok={rsi_ok}({rsi_val:.1f}) [OBRIGATORIO-OK] | "
        f"acel={aceleracao} vol_cresc={volume_crescendo} "
        f"mom={momentum:.4f}(ok={momentum_positivo}) "
        f"banda_ok={banda_ok} bb_contraindo={bandas_contraindo} | "
        f"total={sum(condicoes)}/5"
    )

    return total_ok


def detect_pump_vertical(df: pd.DataFrame) -> tuple[bool, dict]:
    """
    Gate SEPARADO para movimento vertical rápido — o detect_pump() normal
    trava porque o RSI (indicador mais sensível) cruza o teto antes
    de acel/mom/volume terem tempo de confirmar juntos, quando o preço sobe
    forte em poucos candles.

    REATIVADO: RSI vertical agora tolera até 92 (era 85)

    Retorna (ok: bool, info: dict) — info inclui `via_grind` (movimento
    sustentado, não rajada isolada) e `muito_forte` (aceleração/volume/momentum
    muito acima do mínimo exigido — ex: pump grande tipo o de 18% em 19/ago).
    Usado pelo caller pra decidir se aplica gates de "não perseguir topo" —
    esses dois casos são exatamente onde tal gate NÃO deve travar a entrada.
    """
    c = df["close"]
    v = df["volume"]
    high = df["high"]
    low = df["low"]

    rsi = calc_rsi(c)
    rsi_val = float(rsi.iloc[-1])
    rsi_15m_atras = float(rsi.iloc[-4]) if len(rsi) >= 4 else rsi_val

    price = float(c.iloc[-1])
    price_prev = float(c.iloc[-2])
    vol_current = float(v.iloc[-1])
    vol_ma5 = float(v.rolling(5).mean().iloc[-1])

    candle_range = (high.iloc[-1] - low.iloc[-1]) / price if price > 0 else 0
    avg_range = ((high - low) / c).rolling(14).mean().iloc[-1]
    avg_range = float(avg_range) if not pd.isna(avg_range) else 0.01

    # AJUSTADO 19/ago: teto removido — pump forte sustenta RSI 90-95+ por vários
    # minutos (ex: ETH +18% em 19/ago, RSI 90-95 por ~20min sem confirmar entrada).
    # Mantém só o piso (62) e o rsi_15m_atras<70 pra garantir que é movimento NOVO,
    # não algo que já vinha esticado há muito tempo.
    rsi_fresco = rsi_15m_atras < 70 and rsi_val >= 62  # ← teto 92 removido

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
        disloc_ok = disloc_pct > 0.0020

        vol_baseline = float(v.rolling(20).mean().iloc[-1])
        vol_janela_media = float(v.iloc[-JANELA:].mean())
        vol_janela_ratio = vol_janela_media / vol_baseline if vol_baseline > 0 else 0
        vol_ok = vol_janela_ratio > 1.05

        closes_janela = c.iloc[-JANELA:]
        candles_positivos = (closes_janela.diff() > 0).sum()
        pct_candles_positivos = candles_positivos / JANELA
        maioria_positiva = pct_candles_positivos >= 0.6

        votos_grind = sum([disloc_ok, vol_ok, maioria_positiva])
        ok_grind = rsi_fresco and votos_grind >= 2

    ok = ok_rajada or ok_grind

    # "Muito forte": aceleração/volume/momentum bem acima do mínimo exigido
    # pra confirmar rajada (2x o threshold em vez do 1.0x-1.5x normal) — sinal
    # de pump grande e real, não um espicaço isolado. Pump de 18% costuma vir
    # com esses múltiplos bem estourados desde o início.
    # FIX: "muito_forte" deixava passar candle_range grande SOZINHO, sem
    # exigir volume — achado real (01/set 20:50): RSI já em 68 (esticado),
    # vol_ratio=0.73 (ABAIXO da média), momentum fraco (0.0007), mas
    # candle_range>2.5x bastou pra marcar muito_forte=True. Candle de range
    # grande com volume BAIXO é assinatura de exaustão/fakeout, não
    # convicção real — é o oposto do que essa flag deveria capturar. Esse
    # trade usou muito_forte pra furar o gate do Comandante/stop-penalty e
    # ficou preso ~10h até estourar o stop em -1.80%/-2.16% (slippage).
    # Agora o critério de candle_range exige volume pelo menos na média
    # junto — os outros dois critérios (volume 2x, momentum forte) já são
    # auto-suficientes e continuam valendo sozinhos.
    muito_forte = (
        (candle_range > avg_range * 2.5 and vol_current >= vol_ma5)
        or vol_current > vol_ma5 * 2.0
        or momentum > 0.003
    )

    info = {
        "via_grind": ok_grind,
        "muito_forte": muito_forte,
        "disloc_pct": disloc_pct,
    }

    if rsi_fresco:
        logger.info(
            f"⚡ PUMP VERTICAL check: rsi_fresco={rsi_fresco}(15m_atras={rsi_15m_atras:.1f}→atual={rsi_val:.1f}) | "
            f"RAJADA[acel={aceleracao_forte} vol={volume_forte} mom={momentum:.4f}(forte={momentum_forte})]={ok_rajada} | "
            f"GRIND[disloc={disloc_pct*100:.2f}% vol_ratio={vol_janela_ratio:.2f} %pos={pct_candles_positivos*100:.0f}%]={ok_grind} | "
            f"muito_forte={muito_forte} | ok={ok}"
        )

    return ok, info


def detect_breakout(df: pd.DataFrame, mtf: "MtfContext") -> tuple[bool, float]:
    """
    Detecta rompimento de resistência de recuperação.
    """
    c    = df["close"]
    v    = df["volume"]
    rsi  = calc_rsi(c)
    e20  = calc_ema(c, 20)
    e50  = calc_ema(c, 50)

    price       = float(c.iloc[-1])
    rsi_val     = float(rsi.iloc[-1])
    vol_avg     = float(v.rolling(20).mean().iloc[-1])
    vol_current = float(v.iloc[-1])

    resistance = float(c.iloc[-BREAKOUT_RESISTANCE_BARS:-1].max())

    if price < resistance * (1 + BREAKOUT_MARGIN):
        return False, 0.0

    if vol_avg > 0 and vol_current < vol_avg * BREAKOUT_VOL_MULT:
        return False, 0.0

    if not (BREAKOUT_RSI_MIN <= rsi_val <= BREAKOUT_RSI_MAX):
        return False, 0.0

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
        if c.iloc[-1] > df["open"].iloc[-1]: score += 2
        if c.iloc[-1] > c.iloc[-2]: score += 2
        if v.iloc[-1] > v.rolling(20).mean().iloc[-1]: score += 2
        return score

    # --- MODO REVERSAL / BREAKOUT: Pontua EXAUSTÃO ---
    rsi = calc_rsi(c)
    macd_line, signal_line, _ = calc_macd(c)
    _, _, lower = calc_bollinger(c)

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

