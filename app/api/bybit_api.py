# ==============================================================================
# BYBIT API (via pybit oficial) — TRADER_BOT/app/api/bybit_api.py
#
# Reescrita usando o SDK Python oficial da Bybit (pybit.unified_trading.HTTP)
# em vez de assinatura HMAC manual — elimina o risco de bug na hora de gerar
# a assinatura, já que quem mantém isso é a própria Bybit.
#
# Instalar: pip install pybit
#
# Mantém as MESMAS assinaturas/formatos de retorno de coinex_api.py, pra
# servir de substituto "plug and play" no bot_v6.py e dashboard_server.py —
# troca só o import (from app.api.coinex_api import ... →
# from app.api.bybit_api import ...), nada mais deveria precisar mudar.
#
# ⚠️  Antes de ir pra produção, rode contra a TESTNET
#     (testnet=True no HTTP()) e confira os retornos reais com prints/logs,
#     igual vocês fizeram na migração CoinEx v1→v2.
# ==============================================================================

import logging
from pybit.unified_trading import HTTP
from app.api.config import BYBIT_TESTNET

logger = logging.getLogger("bybit_api")

# Mapeia os intervalos que o bot já usa ("5min", "1hour", etc — mesma
# nomenclatura da CoinEx) pros códigos que a Bybit/pybit esperam.
_INTERVAL_MAP = {
    "1min": "1", "3min": "3", "5min": "5", "15min": "15", "30min": "30",
    "1hour": "60", "2hour": "120", "4hour": "240", "1day": "D",
}


def _session(api_key: str = None, api_secret: str = None) -> HTTP:
    """
    Cria uma sessão pybit. Pra endpoints públicos (candles, ticker, orderbook),
    api_key/api_secret podem ficar None — o pybit só assina quando as
    credenciais estão presentes.

    recv_window aumentado pra 20000ms (20s) como margem extra contra
    pequenos desvios de relógio da máquina local — mas isso NÃO substitui
    manter o relógio do Windows sincronizado (w32tm /resync). Se o erro
    10002 (timestamp/recv_window) persistir mesmo assim, o problema é o
    relógio do sistema, não este parâmetro.
    """
    return HTTP(
        testnet=BYBIT_TESTNET,
        api_key=api_key,
        api_secret=api_secret,
        recv_window=20000,
    )


# ══════════════════════════════════════════════════════════════
# CANDLES — público
# ══════════════════════════════════════════════════════════════

def fetch_candles(symbol: str, interval: str = "5min", limit: int = 100) -> list:
    """
    Busca candles históricos (endpoint público, category=spot).

    Formato de retorno: lista [ts, open, high, low, close, volume, amount] —
    ordem OHLC padrão, igual à ordem nativa que a própria Bybit já entrega
    (start, open, high, low, close, volume, turnover), sem reordenar nada.

    IMPORTANTE: esta ordem é diferente da que coinex_api.py entregava (lá,
    o índice 2 era "close" — peculiaridade do formato bruto da CoinEx v1).
    bot_v6.py já espera esta ordem OHLC padrão nos seus próprios
    pd.DataFrame(..., columns=["ts","open","high","low","close","volume","x"]),
    então NÃO precisa mudar nada lá. Quem precisou ser ajustado para essa
    mudança de ordem foi dashboard_server.py (background_updater e a rota
    de state) — ver correção aplicada nesse arquivo.

    Ordem cronológica crescente (mais antigo primeiro).
    """
    bybit_interval = _INTERVAL_MAP.get(interval, interval)
    try:
        resp = _session().get_kline(
            category="spot", symbol=symbol, interval=bybit_interval, limit=limit,
        )
        if resp.get("retCode") == 0:
            raw = resp.get("result", {}).get("list", [])
            # pybit: cada item já vem como [startTime, open, high, low, close, volume, turnover]
            # — ordem OHLC padrão, não precisa reordenar. Só convertendo os
            # tipos (a API devolve tudo como string).
            candles = [
                [int(item[0]), float(item[1]), float(item[2]),
                 float(item[3]), float(item[4]), float(item[5]), float(item[6])]
                for item in raw
            ]
            candles.reverse()  # Bybit vem mais recente primeiro → inverte
            return candles
        logger.error(f"fetch_candles {symbol} {interval}: {resp}")
    except Exception as e:
        logger.error(f"fetch_candles {symbol} {interval}: {e}")
    return []


# ══════════════════════════════════════════════════════════════
# SALDO
# ══════════════════════════════════════════════════════════════

def get_balance(api_key: str, api_secret: str, asset: str = "USDT") -> float:
    """
    Retorna o saldo disponível do ativo na carteira UNIFIED.

    Uso no bot (idêntico à versão CoinEx):
        saldo = get_balance(API_KEY, API_SECRET, "USDT")
    """
    try:
        resp = _session(api_key, api_secret).get_wallet_balance(
            accountType="UNIFIED", coin=asset,
        )
        if resp.get("retCode") == 0:
            accounts = resp.get("result", {}).get("list", [])
            for acc in accounts:
                for coin in acc.get("coin", []):
                    if coin.get("coin", "").upper() == asset.upper():
                        avail = coin.get("availableToWithdraw") or coin.get("walletBalance", 0)
                        return float(avail or 0)
        logger.error(f"get_balance {asset}: {resp}")
    except Exception as e:
        logger.error(f"get_balance {asset}: {e}")
    return 0.0


# ══════════════════════════════════════════════════════════════
# ORDEM DE MERCADO
#
# BUY  → qty = USDT a gastar, marketUnit="quoteCoin"
# SELL → qty = quantidade base (ETH) a vender, marketUnit="baseCoin"
# ══════════════════════════════════════════════════════════════

ALLOWED_MARKETS = frozenset({"ETHUSDT"})  # 🔒 mesma proteção de última linha da versão CoinEx


class MarketNotAllowedError(Exception):
    """Levantada quando uma ordem tenta operar um mercado fora do whitelist."""
    pass


def place_market_order(
    api_key: str,
    api_secret: str,
    market: str,
    amount: float,
    side: str,
) -> dict | None:
    """
    Coloca ordem de mercado no spot.

    Parâmetros (idênticos à versão CoinEx):
        market : ex: "ETHUSDT"
        amount : USDT a gastar (BUY) ou ETH a vender (SELL)
        side   : "buy" ou "sell"
    """
    market_norm = (market or "").strip().upper()
    if market_norm not in ALLOWED_MARKETS:
        logger.critical(
            f"🚫 BLOQUEADO: tentativa de ordem em mercado NÃO permitido "
            f"'{market}' (side={side}, amount={amount}). "
            f"Permitidos: {sorted(ALLOWED_MARKETS)}. Ordem NÃO enviada à exchange."
        )
        raise MarketNotAllowedError(
            f"Mercado '{market}' não está na whitelist {sorted(ALLOWED_MARKETS)}."
        )
    market = market_norm

    side_l = side.lower()
    if side_l not in ("buy", "sell"):
        logger.error(f"place_market_order: lado inválido '{side}'. Use 'buy' ou 'sell'.")
        return None

    try:
        if side_l == "buy":
            resp = _session(api_key, api_secret).place_order(
                category="spot", symbol=market, side="Buy", orderType="Market",
                qty=f"{float(amount):.2f}", marketUnit="quoteCoin",
            )
        else:
            resp = _session(api_key, api_secret).place_order(
                category="spot", symbol=market, side="Sell", orderType="Market",
                qty=f"{round(float(amount), 6):.6f}", marketUnit="baseCoin",
            )
        if resp.get("retCode") != 0:
            logger.error(
                f"place_market_order {market} {side_l} ERRO: "
                f"retCode={resp.get('retCode')} msg={resp.get('retMsg', '')}"
            )
        return resp
    except Exception as e:
        logger.error(f"place_market_order {market} {side_l}: {e}")
        return None


# ══════════════════════════════════════════════════════════════
# EXECUÇÃO REAL DE UMA ORDEM
#
# place_order na Bybit v5 só devolve {retCode, result:{orderId}}.
# Preço médio e quantidade preenchida têm que ser consultados depois.
# ══════════════════════════════════════════════════════════════

def get_order_fill(api_key: str, api_secret: str, market: str, order_id: str,
                   attempts: int = 5, delay: float = 0.4) -> dict | None:
    """
    Consulta a execução de uma ordem já aceita pela Bybit.

    Retorna None se não conseguiu confirmar o preenchimento; caso contrário:
        qty_gross : quantidade executada do ativo base
        qty_net   : qty_gross menos a taxa cobrada no ativo base (compra spot
                    desconta a taxa do ETH recebido) — é o que dá pra vender
        avg_price : preço médio de execução
        value     : valor executado em USDT
        status    : orderStatus da Bybit
    """
    import time
    market = market.upper()
    base = market.replace("USDT", "").replace("BUSD", "")
    sess = _session(api_key, api_secret)

    order = None
    for _ in range(attempts):
        try:
            for fn in (sess.get_open_orders, sess.get_order_history):
                r = fn(category="spot", symbol=market, orderId=order_id)
                lst = r.get("result", {}).get("list", []) if r.get("retCode") == 0 else []
                if lst:
                    o = lst[0]
                    if (o.get("orderStatus") in ("Filled", "PartiallyFilledCanceled")
                            and float(o.get("cumExecQty") or 0) > 0):
                        order = o
                        break
            if order:
                break
        except Exception as e:
            logger.warning(f"get_order_fill {market} {order_id}: {e}")
        time.sleep(delay)

    if not order:
        logger.error(f"get_order_fill {market} {order_id}: preenchimento não confirmado")
        return None

    gross = float(order.get("cumExecQty") or 0)
    value = float(order.get("cumExecValue") or 0)
    avg = float(order.get("avgPrice") or 0) or (value / gross if gross else 0.0)

    fee_base = 0.0
    try:
        r = sess.get_executions(category="spot", symbol=market, orderId=order_id)
        if r.get("retCode") == 0:
            for e in r.get("result", {}).get("list", []):
                if (e.get("feeCurrency") or "").upper() == base:
                    fee_base += abs(float(e.get("execFee") or 0))
    except Exception as e:
        logger.warning(f"get_order_fill {market} {order_id}: taxas indisponíveis ({e})")

    return {
        "qty_gross": gross,
        "qty_net":   max(gross - fee_base, 0.0),
        "avg_price": avg,
        "value":     value,
        "status":    order.get("orderStatus"),
    }


def get_recent_buy_avg_price(api_key: str, api_secret: str, market: str,
                             qty: float) -> float | None:
    """
    Preço médio das compras spot mais recentes que "explicam" `qty` do ativo
    base (usado para adotar uma posição que o bot perdeu). Olha o histórico
    de execuções (Bybit devolve os últimos 7 dias por padrão). None se não
    achar nenhuma compra.
    """
    try:
        r = _session(api_key, api_secret).get_executions(
            category="spot", symbol=market.upper(), limit=100,
        )
        if r.get("retCode") != 0:
            logger.warning(f"get_recent_buy_avg_price {market}: {r}")
            return None
        buys = [e for e in r.get("result", {}).get("list", []) if e.get("side") == "Buy"]
        buys.sort(key=lambda e: int(e.get("execTime") or 0), reverse=True)  # mais recente 1º
        acc_qty = acc_val = 0.0
        for e in buys:
            q, p = float(e.get("execQty") or 0), float(e.get("execPrice") or 0)
            if q <= 0 or p <= 0:
                continue
            acc_qty += q
            acc_val += q * p
            if acc_qty >= qty:
                break
        return acc_val / acc_qty if acc_qty > 0 else None
    except Exception as e:
        logger.warning(f"get_recent_buy_avg_price {market}: {e}")
        return None


# ══════════════════════════════════════════════════════════════
# CANCELAR ORDENS
# ══════════════════════════════════════════════════════════════

def cancel_all_orders(api_key: str, api_secret: str, market: str) -> dict | None:
    """
    Cancela todas as ordens abertas do par.

    Uso no bot (idêntico à versão CoinEx):
        cancel_all_orders(API_KEY, API_SECRET, symbol)
    """
    try:
        resp = _session(api_key, api_secret).cancel_all_orders(
            category="spot", symbol=market,
        )
        if resp.get("retCode") != 0:
            logger.warning(f"cancel_all_orders {market}: {resp}")
        return resp
    except Exception as e:
        logger.error(f"cancel_all_orders {market}: {e}")
        return None


# ══════════════════════════════════════════════════════════════
# POSIÇÃO REAL
#
# Spot na Bybit não tem "posição" separada como em derivativos — é o
# mesmo saldo do ativo base na carteira. Reaproveita get_wallet_balance.
# ══════════════════════════════════════════════════════════════

def get_position(api_key: str, api_secret: str, market: str) -> dict:
    """
    Retorna quantidade disponível do ativo base no spot.

    Uso no bot (idêntico à versão CoinEx):
        pos = get_position(API_KEY, API_SECRET, symbol)
        qty = pos.get("available", 0)
    """
    asset = market.upper().replace("USDT", "").replace("BUSD", "")
    _zero = {"size": 0.0, "available": 0.0, "frozen": 0.0, "total": 0.0}
    try:
        resp = _session(api_key, api_secret).get_wallet_balance(
            accountType="UNIFIED", coin=asset,
        )
        if resp.get("retCode") == 0:
            accounts = resp.get("result", {}).get("list", [])
            for acc in accounts:
                for coin in acc.get("coin", []):
                    if coin.get("coin", "").upper() == asset:
                        total  = float(coin.get("walletBalance", 0) or 0)
                        avail  = float(coin.get("availableToWithdraw") or total)
                        frozen = max(total - avail, 0.0)
                        return {
                            "size": avail, "available": avail,
                            "frozen": frozen, "total": total,
                        }
        logger.warning(f"get_position {market}: ativo {asset} não encontrado")
    except Exception as e:
        logger.error(f"get_position {market}: {e}")
    return _zero


# ══════════════════════════════════════════════════════════════
# INFO DO PAR — público
# ══════════════════════════════════════════════════════════════

def get_symbol_info(api_key: str, api_secret: str, market: str) -> dict:
    """
    Retorna stepSize, minQty e minNotional do par.

    Uso no bot (idêntico à versão CoinEx):
        info = get_symbol_info(API_KEY, API_SECRET, symbol)
        step = info.get("stepSize", 0.0001)
    """
    _fallback = {"stepSize": 0.0001, "minQty": 0.0001, "minNotional": 10.0}
    try:
        resp = _session().get_instruments_info(category="spot", symbol=market)
        if resp.get("retCode") == 0:
            raw = resp.get("result", {}).get("list", [])
            info = raw[0] if raw else {}
            lot_filter = info.get("lotSizeFilter", {})
            step = lot_filter.get("basePrecision") or "0.0001"
            return {
                "stepSize": float(step),
                "minQty": float(lot_filter.get("minOrderQty", step)),
                "minNotional": float(lot_filter.get("minOrderAmt", 10)),
                "raw": info,
            }
        logger.warning(f"get_symbol_info {market}: {resp}")
    except Exception as e:
        logger.error(f"get_symbol_info {market}: {e}")
    return _fallback


# ══════════════════════════════════════════════════════════════
# PREÇO ATUAL — público
# ══════════════════════════════════════════════════════════════

def get_symbol_price(symbol: str) -> float | None:
    try:
        resp = _session().get_tickers(category="spot", symbol=symbol)
        if resp.get("retCode") == 0:
            tickers = resp.get("result", {}).get("list", [])
            if tickers:
                return float(tickers[0]["lastPrice"])
        logger.error(f"get_symbol_price {symbol}: {resp}")
    except Exception as e:
        logger.error(f"get_symbol_price {symbol}: {e}")
    return None


# ══════════════════════════════════════════════════════════════
# MARKET INTELLIGENCE — público
#
# Mesma composição da versão CoinEx (trend+momentum de candles 5min,
# buy_pressure do order book real, whale_activity de trades individuais
# grandes, fear_greed composto), só trocando os endpoints de origem.
# ══════════════════════════════════════════════════════════════

WHALE_TRADE_USD = 50_000  # mesmo chute inicial da versão CoinEx — calibrar depois


def fetch_market_intelligence(market: str = "ETHUSDT") -> dict:
    session = _session()

    # ── 1. Trend + Momentum: candles de 5min ────────────────────────────────
    trend = "N/A"
    momentum = "N/A"
    rsi_val = 50.0
    volume_ratio = 1.0
    try:
        candles = fetch_candles(market, "5min", 30)
        if candles and len(candles) >= 15:
            closes = [float(c[4]) for c in candles]  # índice 4 = close (ordem OHLC padrão)
            ema_fast = _ema(closes, 9)
            ema_slow = _ema(closes, 21)
            trend = "Bullish" if ema_fast[-1] > ema_slow[-1] else "Bearish"

            change_pct = (closes[-1] - closes[-6]) / closes[-6] if closes[-6] > 0 else 0
            atr_proxy = sum(abs(closes[i] - closes[i - 1]) for i in range(-14, 0)) / 14
            atr_pct = atr_proxy / closes[-1] if closes[-1] > 0 else 0.001
            momentum = "Strong" if abs(change_pct) > atr_pct * 2 else "Weak"

            rsi_val = _rsi(closes, 14)

            # O último candle da lista ainda está em formação (começa em ~0 e
            # cresce até fechar), então comparar ele com a média zerava o
            # medidor no início de cada candle de 5min. Usa o último candle
            # FECHADO contra a média dos 20 fechados anteriores.
            volumes = [float(c[5]) for c in candles]
            closed = volumes[:-1]
            base = closed[-21:-1]
            vol_avg20 = sum(base) / len(base) if base else 0.0
            if vol_avg20 > 0:
                volume_ratio = round(closed[-1] / vol_avg20, 2)
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) trend/momentum: {e}")

    # ── 2. Buy Pressure real: profundidade do order book AGORA ──────────────
    buy_pressure = 50.0
    try:
        ob = session.get_orderbook(category="spot", symbol=market, limit=25)
        result = ob.get("result", {})
        bids = result.get("b", [])
        asks = result.get("a", [])
        bid_vol = sum(float(b[1]) for b in bids)
        ask_vol = sum(float(a[1]) for a in asks)
        total = bid_vol + ask_vol
        if total > 0:
            buy_pressure = round(bid_vol / total * 100, 2)
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) depth: {e}")

    # ── 3. Whale Activity real: trade individual grande, com direção ────────
    whale_activity = "N/A"
    whale_side = None
    try:
        trades = session.get_public_trade_history(category="spot", symbol=market, limit=100)
        deals = trades.get("result", {}).get("list", [])
        max_usd = 0.0
        for d in deals:
            price = float(d.get("price", 0))
            amount = float(d.get("size", 0))
            usd = price * amount
            if usd > max_usd:
                max_usd = usd
                whale_side = d.get("side")
        if max_usd >= WHALE_TRADE_USD:
            whale_activity = f"High ({whale_side})" if whale_side else "High"
        else:
            whale_activity = "Normal"
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) deals: {e}")

    # ── 4. Fear/Greed composto: RSI + buy_pressure ───────────────────────────
    fg_score = (rsi_val * 0.5) + (buy_pressure * 0.5)
    if fg_score >= 70:
        fear_greed = "Extreme Greed"
    elif fg_score >= 55:
        fear_greed = "Greed"
    elif fg_score <= 30:
        fear_greed = "Extreme Fear"
    elif fg_score <= 45:
        fear_greed = "Fear"
    else:
        fear_greed = "Neutral"

    # ── 5. Volume real (24h, em USDT) ────────────────────────────────────────
    volume_usdt = 0.0
    try:
        tk = session.get_tickers(category="spot", symbol=market)
        tickers = tk.get("result", {}).get("list", [])
        if tickers:
            volume_usdt = float(tickers[0].get("turnover24h", 0))
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) ticker/volume: {e}")

    return {
        "buy_pressure": buy_pressure,
        "fear_greed": fear_greed,
        "whale_activity": whale_activity,
        "trend": trend,
        "volume_ratio": volume_ratio,
        "volume_usd": round(volume_usdt, 2),
        "momentum": momentum,
    }


def _ema(values: list[float], period: int) -> list[float]:
    if len(values) < period:
        return values[:]
    k = 2 / (period + 1)
    ema = [sum(values[:period]) / period]
    for v in values[period:]:
        ema.append(v * k + ema[-1] * (1 - k))
    return ema


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))
