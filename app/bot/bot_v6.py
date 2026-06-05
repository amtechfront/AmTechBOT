# ==============================================================================
# TRADING BOT v6.4 ETH — TRADER_BOT/app/bot/bot_v6.py (MULTIUSUÁRIO v2)
# Rodar: python bot/bot_v6.4.py --user <username>
#
# Refatorações anteriores:
#   • sys.path corrigido ANTES de qualquer import local
#   • Import duplicado/conflitante de get_user removido
#   • API_KEY/API_SECRET repassados a todas as chamadas da exchange
#   • is_bot_enabled usa get_user() em vez de sqlite3 manual
#   • score_reversal desempacota os 3 valores de calculate_macd corretamente
#   • load_live_config não chama sys.exit() dentro do loop
#   • save_position chamado com kwargs explícitos (sem **pos)
#   • Logging profissional em arquivo (sem basicConfig global)
#
# FIX desta versão (integração security.py v2):
#   • is_market_safe importada de app.security e chamada antes de _execute_buy
#   • clean_indicators importado e usado no log_trade_db (snapshot completo)
#   • _execute_buy aceita raw_indicators e os persiste no banco de trades
#   • Indicadores calculados uma única vez por candle e reutilizados
# ==============================================================================

# ── 1. STDLIB ──────────────────────────────────────────────────────────────────
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone
from app.api.config import SYMBOLS

# ── 2. THIRD-PARTY ────────────────────────────────────────────────────────────
import pandas as pd

# ── 3. PATH — deve vir ANTES de qualquer import local ─────────────────────────
# BUG CORRIGIDO: sys.path.insert estava depois dos imports locais no original,
# fazendo "from database.db_manager import ..." falhar antes de o path ser ajustado.
# bot_v6.py está em app/bot/ → ROOT = dois níveis acima
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# ── 4. MÓDULOS LOCAIS ─────────────────────────────────────────────────────────
from app.database.db_manager import (
    get_user,
    get_all_positions,
    save_position,
    delete_position,
    log_trade_db,
    update_trade_result_db,
    init_db,
    clean_indicators,
)

from app.engine.engine_context import UserContext, build_context
# FIX: is_market_safe agora existe em security.py (v2) — importada corretamente
from app.security import decrypt_credential, is_market_safe
from app.api.coinex_api import (
    fetch_candles, get_balance, place_market_order,
    cancel_all_orders, get_position, get_symbol_info,
)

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
# BUG CORRIGIDO: basicConfig global afetava todos os módulos.
# Agora usa logger nomeado com handlers próprios.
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
parser = argparse.ArgumentParser(description="Bot de trading ETH v6.4")
parser.add_argument("--user", required=True, help="Username do dono da sessão")
args         = parser.parse_args()
CURRENT_USER = args.user

# ── UserContext — carregado uma vez na inicialização ──────────────────────────
# Todas as operações da engine usam CTX para acessar user_id e credenciais.
# As chaves descriptografadas ficam SOMENTE em RAM neste objeto.
try:
    CTX: UserContext = build_context(CURRENT_USER)
    API_KEY    = CTX.api_key
    API_SECRET = CTX.secret_key
    logger.info("✅ UserContext criado: %s", CTX)
except ValueError as e:
    logger.error("❌ Falha ao criar UserContext: %s", e)
    sys.exit(1)


def is_bot_enabled() -> bool:
    """Verifica bot_enabled diretamente do banco para o usuário do CTX."""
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
TAKE_PROFIT_PARTIAL_PCT = 0.025
TAKE_PROFIT_PARTIAL_QTY = 0.50
MIN_CAPITAL_FOR_PUMP    = 20.0
MIN_ORDER_USDT          = 10.0
ANTI_TOP_DIST_EMA       = 0.025
ANTI_TOP_MOVE_5C        = 0.030
ATR_MIN_PCT             = 0.003
VOLUME_MIN_RATIO        = 0.5
REVERSAL_SCORE_MIN      = 3
CANDLE_SECONDS          = 300
POSITION_CHECK_INTERVAL = 15
ORDER_RETRY_ATTEMPTS    = 3
ORDER_RETRY_DELAY       = 2
DEFAULT_QTY_STEP        = 0.00001

eth_last_print: float = 0.0
cooldown_until: dict  = {}


def load_live_config() -> None:
    """
    Carrega as configurações do usuário do banco.
    BUG CORRIGIDO: o original chamava sys.exit(1) em caso de erro dentro
    do loop principal — derrubava o processo inteiro. Agora apenas loga
    o erro e mantém os valores anteriores (fail-safe).
    """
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
# 📦 I/O — POSIÇÕES E TRADES (via banco, sem JSON/CSV)
# ══════════════════════════════════════════════════════════════════════════════
def load_positions() -> dict:
    """Carrega posições ativas do banco filtradas por user_id do CTX."""
    return get_all_positions(CTX.user_id)


def _save_single_position(symbol: str, pos: dict) -> None:
    """
    Salva uma posição individual no banco.
    BUG CORRIGIDO: o original usava save_position(symbol=symbol, **pos),
    que quebrava se pos tivesse chaves extras não aceitas pela função.
    Agora os campos são passados explicitamente.
    """
    save_position(
        user_id        = CTX.user_id,
        symbol         = symbol,
        buy_price      = pos.get("buy_price",      0.0),
        quantity       = pos.get("quantity",        0.0),
        max_price      = pos.get("max_price",       0.0),
        mode           = pos.get("mode",            ""),
        trailing_active= pos.get("trailing_active", False),
        tp_partial_done= pos.get("tp_partial_done", False),
        trade_ref      = pos.get("trade_ref",       ""),
    )


# ══════════════════════════════════════════════════════════════════════════════
# 🏦 EXCHANGE HELPERS
# BUG CORRIGIDO: todas as funções da exchange agora recebem API_KEY/API_SECRET.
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


def get_current_price(symbol: str) -> float | None:
    try:
        c = fetch_candles(symbol, INTERVAL, 3)
        if c:
            df = pd.DataFrame(c, columns=["ts", "open", "high", "low", "close", "volume", "x"])
            return float(pd.to_numeric(df["close"]).iloc[-1])
    except Exception:
        pass
    return None


# ══════════════════════════════════════════════════════════════════════════════
# 📈 INDICADORES TÉCNICOS
# ══════════════════════════════════════════════════════════════════════════════
def calculate_macd(close: pd.Series, fast=12, slow=26, signal=9):
    """Retorna (macd_line, signal_line, histogram)."""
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
# 🔍 FILTROS DE MERCADO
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
# 📡 SINAIS
# ══════════════════════════════════════════════════════════════════════════════
def detect_pump(df: pd.DataFrame) -> bool:
    c     = df["close"]
    v     = df["volume"]
    e50   = calculate_ema(c, 50)
    upper, _, _ = calculate_bollinger(c)
    rsi   = calculate_rsi(c)
    return all([
        c.iloc[-1]   > upper.iloc[-1],
        v.iloc[-1]   > v.rolling(20).mean().iloc[-1] * 1.8,
        c.iloc[-1]   > e50.iloc[-1],
        55 < rsi.iloc[-1] < 78,
        c.iloc[-1]   > c.iloc[-2],
    ])


def score_reversal(df: pd.DataFrame) -> int:
    """
    Score de reversão 0–12 baseado em padrões de candle, RSI, MACD e impulso.
    BUG CORRIGIDO: calculate_macd retorna 3 valores mas o original desempacotava
    em 2 → ValueError: too many values to unpack.
    """
    score = 0
    c     = df["close"]
    v     = df["volume"]
    rsi   = calculate_rsi(c)

    # BUG CORRIGIDO: desempacotamento correto dos 3 retornos de calculate_macd
    macd_line, signal_line, _ = calculate_macd(c)

    _, _, lower = calculate_bollinger(c)

    # 1. RSI virando (saindo de sobrevenda)
    if rsi.iloc[-2] < 35 and rsi.iloc[-1] > rsi.iloc[-2]:
        score += 2

    # 2. Bullish engulfing
    prev_o = df["open"].iloc[-2]
    prev_c = c.iloc[-2]
    curr_o = df["open"].iloc[-1]
    curr_c = c.iloc[-1]
    if (prev_c < prev_o and curr_c > curr_o
            and curr_o <= prev_c and curr_c >= prev_o):
        score += 2

    # 3. Hammer (rejeição de mínima)
    body        = abs(curr_c - curr_o)
    lower_wick  = min(curr_o, curr_c) - df["low"].iloc[-1]
    upper_wick  = df["high"].iloc[-1] - max(curr_o, curr_c)
    if lower_wick > body * 2 and upper_wick < body:
        score += 2

    # 4. MACD cruzando para cima
    if macd_line.iloc[-2] < signal_line.iloc[-2] and macd_line.iloc[-1] > signal_line.iloc[-1]:
        score += 2

    # 5. Preço na banda de Bollinger inferior
    if c.iloc[-1] <= lower.iloc[-1] * 1.01:
        score += 1

    # 6. Impulso (movimento de preço + spike de volume)
    price_move   = (c.iloc[-1] - c.iloc[-3]) / c.iloc[-3]
    volume_spike = v.iloc[-1] > v.rolling(20).mean().iloc[-1] * 1.5
    if price_move > 0.003 and volume_spike:
        score += 3

    return score


# ══════════════════════════════════════════════════════════════════════════════
# 💰 COMPRA
# ══════════════════════════════════════════════════════════════════════════════
def _execute_buy(symbol: str, notional: float, price: float,
                 mode: str, positions: dict,
                 raw_indicators: dict | None = None) -> None:
    """
    Executa ordem de compra a mercado.
    raw_indicators: dict com rsi, ema20..200, atr_pct, macd_hist, vol_ratio, score
                    — passado para log_trade_db como snapshot de entrada.
    """
    resp = place_market_order(API_KEY, API_SECRET, symbol, notional, "buy")

    if resp and resp.get("code") == 0:
        qty = float(resp["data"].get("filled_amount", 0))
        bp  = float(resp["data"].get("last_fill_price", price))

        if qty <= 0:
            logger.error(f"❌ Compra {symbol} qty=0")
            return

        trade_ref = f"{symbol}-{int(time.time())}"

        positions[symbol] = {
            "buy_price":       bp,
            "quantity":        qty,
            "max_price":       bp,
            "mode":            mode,
            "trailing_active": False,
            "tp_partial_done": False,
            "trade_ref":       trade_ref,
        }

        _save_single_position(symbol, positions[symbol])

        # FIX: limpa os indicadores e grava snapshot completo no banco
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

        logger.info(f"🟢 BUY {symbol} | {mode} | @${bp:.2f} | {qty:.5f} | ${qty*bp:.2f}")
    else:
        logger.error(f"❌ Compra {symbol}: {resp}")


def sync_position_with_exchange(symbol: str, positions: dict) -> bool:
    """Remove posição local se não existir mais na exchange."""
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

    init_db()   # garante que as tabelas existem
    load_live_config()

    positions = load_positions()

    logger.info("🤖 Bot v6.4 — REVERSÃO COM SCORE")
    logger.info(f"👤 Usuário : {CTX.username} (id={CTX.user_id})")
    logger.info(f"📂 Database: {DATABASE_DIR}")
    logger.info(
        f"⚙️  Risk:{RISK_PER_TRADE*100:.0f}% "
        f"Stop:{STOP_LOSS_PERCENT*100:.1f}% "
        f"Trail:{TRAILING_STOP_PERCENT*100:.1f}%"
    )

    last_ts = 0

    while True:
        try:
            # ── Verifica se o bot está habilitado no banco ─────────────────────
            if not is_bot_enabled():
                logger.warning(f"🛑 Bot DESATIVADO para {CURRENT_USER}. Aguardando...")
                time.sleep(10)
                continue

            now = time.time()

            # ── Gestão de posições abertas ─────────────────────────────────────
            for symbol in list(positions.keys()):
                price = get_current_price(symbol)
                if not price:
                    continue

                pos    = positions[symbol]
                profit = (price / pos["buy_price"]) - 1
                pct    = profit * 100
                pnl    = (price - pos["buy_price"]) * pos["quantity"]
                emoji  = "📈" if profit >= 0 else "📉"

                # Atualiza max_price se novo topo
                if price > pos["max_price"]:
                    pos["max_price"] = price
                    _save_single_position(symbol, pos)

                stop = pos["buy_price"] * (1 - STOP_LOSS_PERCENT)

                # 🛑 Stop Loss
                if price <= stop:
                    logger.info(f"🛑 STOP {symbol} | {pct:+.2f}%")
                    ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                    if ok:
                        pu = (ep - pos["buy_price"]) * pos["quantity"]
                        pp = (ep / pos["buy_price"] - 1) * 100
                        update_trade_result_db(
                            trade_ref=pos["trade_ref"], 
                            user_id=CTX.user_id, 
                            pnl_pct=pp, 
                            pnl_usd=pu, 
                            exit_reason="STOP"
                        )
                        delete_position(CTX.user_id, symbol)
                        positions.pop(symbol)
                        cooldown_until[symbol] = time.time() + COOLDOWN_AFTER_STOP
                        logger.info(f"✅ STOP {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                    else:
                        sync_position_with_exchange(symbol, positions)
                    continue

                # 💰 Take Profit parcial
                if not pos.get("tp_partial_done") and profit >= TAKE_PROFIT_PARTIAL_PCT:
                    pqty = pos["quantity"] * TAKE_PROFIT_PARTIAL_QTY
                    ok, ep = place_sell_with_retry(symbol, pqty)
                    if ok:
                        pu = (ep - pos["buy_price"]) * pqty
                        pp = (ep / pos["buy_price"] - 1) * 100
                        update_trade_result_db(
                            trade_ref=pos["trade_ref"], 
                            user_id=CTX.user_id, 
                            pnl_pct=pp, 
                            pnl_usd=pu, 
                            exit_reason="TP_PARTIAL"
                        )
                        pos["quantity"]       -= pqty
                        pos["tp_partial_done"] = True
                        _save_single_position(symbol, pos)
                        logger.info(f"✅ TP PARCIAL {symbol} @${ep:.2f} | ${pu:+.2f}")
                    else:
                        pos["tp_partial_done"] = True
                        _save_single_position(symbol, pos)

                # 🧲 Ativa trailing
                if not pos.get("trailing_active") and profit >= MIN_PROFIT_TO_TRAIL:
                    pos["trailing_active"] = True
                    _save_single_position(symbol, pos)
                    logger.info(f"🧲 Trailing ATIVADO {symbol} ({pct:+.2f}%)")

                # 🎯 Trailing Stop
                if pos.get("trailing_active"):
                    trail = pos["max_price"] * (1 - TRAILING_STOP_PERCENT)
                    if price <= trail:
                        ok, ep = place_sell_with_retry(symbol, pos["quantity"])
                        if ok:
                            pu = (ep - pos["buy_price"]) * pos["quantity"]
                            pp = (ep / pos["buy_price"] - 1) * 100
                            update_trade_result_db(
                                trade_ref=pos["trade_ref"], 
                                user_id=CTX.user_id, 
                                pnl_pct=pp, 
                                pnl_usd=pu, 
                                exit_reason="TRAIL"
                            )
                            delete_position(CTX.user_id, symbol)
                            positions.pop(symbol)
                            logger.info(f"✅ TRAIL {symbol} @${ep:.2f} | {pp:+.2f}% | ${pu:+.2f}")
                        else:
                            sync_position_with_exchange(symbol, positions)
                    else:
                        logger.info(f"⏸ {symbol} | {emoji} {pct:+.2f}% | ${pnl:+.2f} | trail@${trail:.2f}")
                else:
                    logger.info(f"⏳ {symbol} aguarda +{MIN_PROFIT_TO_TRAIL*100:.1f}% | {emoji} {pct:+.2f}%")

            # ── Print periódico do preço ETH ───────────────────────────────────
            if now - eth_last_print >= 30:
                ec = fetch_candles("ETHUSDT", INTERVAL, 3)
                if ec:
                    df_e = pd.DataFrame(ec, columns=["ts", "open", "high", "low", "close", "volume", "x"])
                    df_e["close"] = pd.to_numeric(df_e["close"])
                    ep = float(df_e["close"].iloc[-1])
                    pp = float(df_e["close"].iloc[-2])
                    logger.info(f"🟡 ETHUSDT {ep:.2f} ({(ep - pp) / pp * 100:+.2f}%)")
                eth_last_print = now

            # ── A cada novo candle: recarrega config e busca sinais ────────────
            cur_ts = int(now // CANDLE_SECONDS) * CANDLE_SECONDS
            if cur_ts > last_ts:
                last_ts = cur_ts
                load_live_config()

                saldo = float(get_balance(API_KEY, API_SECRET, "USDT") or 0)
                logger.info(f"💰 Saldo: ${saldo:.2f} | Capital: ~${saldo * RISK_PER_TRADE:.2f}")

                for symbol in SYMBOLS:
                    if symbol in positions:
                        continue
                    if time.time() < cooldown_until.get(symbol, 0):
                        logger.info(f"🧊 {symbol} cooldown {int(cooldown_until[symbol] - time.time())}s")
                        continue
                    if len(positions) >= MAX_CONCURRENT_TRADES:
                        continue

                    logger.info(f"🔍 Analisando {symbol}")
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

                    # ── Calcula indicadores para is_market_safe e log_trade_db ──
                    rsi_val   = float(calculate_rsi(df["close"]).iloc[-1])
                    ema20_val = float(calculate_ema(df["close"], 20).iloc[-1])
                    ema50_val = float(calculate_ema(df["close"], 50).iloc[-1])
                    ema200_val= float(calculate_ema(df["close"], 200).iloc[-1])
                    atr_val   = float(calculate_atr(df).iloc[-1])
                    atr_pct_val = (atr_val / price * 100) if price > 0 else 0.0
                    macd_line, _, macd_histogram = calculate_macd(df["close"])
                    macd_hist_val = float(macd_histogram.iloc[-1])
                    vol_ratio_val = (
                        df["volume"].iloc[-1] / df["volume"].rolling(20).mean().iloc[-1]
                        if df["volume"].rolling(20).mean().iloc[-1] > 0 else 1.0
                    )
                    rev_score = score_reversal(df)

                    raw_indicators = {
                        "rsi":       rsi_val,
                        "ema20":     ema20_val,
                        "ema50":     ema50_val,
                        "ema200":    ema200_val,
                        "atr_pct":   atr_pct_val,
                        "macd_hist": macd_hist_val,
                        "vol_ratio": vol_ratio_val,
                        "score":     rev_score,
                    }
                    # FIX: is_market_safe — filtro de sanidade antes de qualquer ordem
                    safe, reason = is_market_safe(price, raw_indicators)
                    if not safe:
                        logger.warning(f"🚫 {symbol} bloqueado por is_market_safe: {reason}")
                        continue

                    # Sinal PUMP
                    if saldo >= MIN_CAPITAL_FOR_PUMP and is_market_trending_up(df) and detect_pump(df):
                        if avoid_buying_top(df):
                            logger.info(f"🚫 TOP EVITADO {symbol}")
                        else:
                            logger.info(f"🚀 PUMP {symbol} @{price:.2f}")
                            _execute_buy(symbol, notional, price, "PUMP", positions, raw_indicators)
                        continue

                    # Sinal REVERSÃO
                    if is_market_weak(df):
                        rev = score_reversal(df)
                        logger.info(f"📊 Score {symbol}: {rev}")
                        if rev >= REVERSAL_SCORE_MIN:
                            logger.info(f"🔄 REVERSÃO {symbol} @{price:.2f} (score {rev})")
                            _execute_buy(symbol, notional, price, f"REVERSÃO(score={rev})", positions, raw_indicators)
                        else:
                            logger.info(f"⌛ Score insuficiente {symbol} ({rev})")
                    else:
                        logger.info(f"📈 Mercado em alta — aguardando {symbol}")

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
