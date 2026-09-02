# ==============================================================================
# COINEX API — TRADER_BOT/app/api/coinex_api.py
#
# CORREÇÕES v6.6 (compatibilidade com bot_v6.py multiusuário):
#
#  CRÍTICO — todas as funções autenticadas agora recebem api_key e api_secret
#  explicitamente em vez de usar as globais do config.py. Isso permite que o
#  bot multiusuário passe as credenciais do usuário correto em cada chamada.
#
#  Funções corrigidas:
#    • _get_headers(api_key, api_secret, method, path, params, body)
#    • get_balance(api_key, api_secret, asset)
#    • place_market_order(api_key, api_secret, market, amount, side)
#    • cancel_all_orders(api_key, api_secret, market)
#    • get_position(api_key, api_secret, market)
#    • get_symbol_info(api_key, api_secret, market)
#
#  fetch_candles() NÃO mudou — endpoint público, sem autenticação.
#  get_symbol_price() NÃO mudou — endpoint público.
#  fetch_market_intelligence() NÃO mudou — endpoint público.
#
#  place_market_order — BUY:
#    Para compra a mercado com USDT (notional), a CoinEx v2 exige o campo
#    'market_amount' (USDT a gastar), não 'amount' (quantidade base).
#    SELL continua usando 'amount' (quantidade de ETH a vender).
#    Isso corrige o campo incorreto que poderia causar rejeição da ordem.
# ==============================================================================

import time
import hmac
import hashlib
import requests
import json
from collections import OrderedDict
from app.api.config import BASE_URL_V1, BASE_URL_V2
import logging


logger = logging.getLogger("coinex_api")


# ══════════════════════════════════════════════════════════════
# ASSINATURA — recebe api_key e api_secret explicitamente
# ══════════════════════════════════════════════════════════════

def _get_headers(
    api_key: str,
    api_secret: str,
    method: str,
    path: str,
    params: dict = None,
    body: dict = None,
) -> dict:
    """
    Gera os headers de autenticação para a CoinEx API v2.
    api_key e api_secret são passados pelo chamador (por usuário),
    não importados globalmente do config.py.
    """
    method    = method.upper()
    timestamp = str(int(time.time() * 1000))

    if params and method == "GET":
        query_string = "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        request_path = f"{path}{query_string}"
    else:
        request_path = path

    if body and method in ("POST", "PUT"):
        body_str       = json.dumps(body, separators=(",", ":"))
        string_to_sign = f"{method}{request_path}{body_str}{timestamp}"
    else:
        string_to_sign = f"{method}{request_path}{timestamp}"

    signature = hmac.new(
        api_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    return {
        "Content-Type":       "application/json",
        "X-COINEX-KEY":       api_key,
        "X-COINEX-SIGN":      signature,
        "X-COINEX-TIMESTAMP": timestamp,
    }


# ══════════════════════════════════════════════════════════════
# CANDLES (v1) — público, sem autenticação
# ══════════════════════════════════════════════════════════════

def fetch_candles(symbol: str, interval: str = "5min", limit: int = 100) -> list:
    """
    Busca candles históricos via CoinEx API v1 (endpoint público).

    Intervalos válidos: 1min, 3min, 5min, 15min, 30min, 1hour, 2hour, 4hour, 1day
    MTF do bot v6.6 usa '1hour' e '15min' — ambos suportados.
    """
    url    = f"{BASE_URL_V1}/market/kline"
    params = {"market": symbol, "type": interval, "limit": limit}
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return data.get("data", [])
        logger.error(f"fetch_candles {symbol} {interval}: {data}")
    except Exception as e:
        logger.error(f"fetch_candles {symbol} {interval}: {e}")
    return []


# ══════════════════════════════════════════════════════════════
# SALDO (v2)
# ══════════════════════════════════════════════════════════════

def get_balance(api_key: str, api_secret: str, asset: str = "USDT") -> float:
    """
    Retorna o saldo disponível do ativo no spot.

    Uso no bot:
        saldo = get_balance(API_KEY, API_SECRET, "USDT")
    """
    path    = "/v2/assets/spot/balance"
    url     = f"{BASE_URL_V2}/assets/spot/balance"
    headers = _get_headers(api_key, api_secret, "GET", path)
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            for coin in data.get("data", []):
                if coin.get("ccy", "").upper() == asset.upper():
                    return float(coin.get("available", 0))
        logger.error(f"get_balance {asset}: {data}")
    except Exception as e:
        logger.error(f"get_balance {asset}: {e}")
    return 0.0


# ══════════════════════════════════════════════════════════════
# ORDEM DE MERCADO (v2)
#
# BUY  → envia market_amount = USDT a gastar (notional)
# SELL → envia amount        = quantidade base (ETH) a vender
#
# A CoinEx v2 distingue os campos:
#   market_amount : valor em quote (USDT) para compras a mercado
#   amount        : quantidade em base (ETH) para vendas a mercado
# ══════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════
# 🔒 WHITELIST DE MERCADO — proteção de última linha
#
# Mesmo que config.py restrinja SYMBOLS = ["ETHUSDT"], esta é a barreira
# final antes do dinheiro sair de verdade: se por qualquer motivo (bug de
# config, parâmetro injetado, rota futura, chamada indevida) uma ordem
# chegar aqui com um mercado diferente de ETHUSDT, ela é bloqueada e
# NUNCA enviada à exchange. Ajuste ALLOWED_MARKETS se o bot passar a
# operar outros pares no futuro.
# ══════════════════════════════════════════════════════════════
ALLOWED_MARKETS = frozenset({"ETHUSDT"})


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

    Parâmetros:
        api_key    : chave do usuário (do banco, não do config global)
        api_secret : secret do usuário
        market     : ex: "ETHUSDT"
        amount     : USDT a gastar (BUY) ou ETH a vender (SELL)
        side       : "buy" ou "sell"
    """
    # ── Whitelist: bloqueia qualquer mercado fora da lista permitida ──────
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
    market = market_norm  # usa a forma normalizada (maiúscula) daqui pra frente

    path = "/v2/spot/order"
    url  = f"{BASE_URL_V2}/spot/order"
    side = side.lower()

    if side not in ("buy", "sell"):
        logger.error(f"place_market_order: lado inválido '{side}'. Use 'buy' ou 'sell'.")
        return None

    if side == "buy":
        # CORRIGIDO: Usa 'amount' + 'ccy' para compras a mercado
        # amount = USDT a gastar, ccy = "USDT" indica a moeda do amount
        body = OrderedDict([
            ("market", market),
            ("market_type", "SPOT"),
            ("side", "buy"),
            ("type", "market"),
            ("amount", f"{float(amount):.2f}"),  # ← USDT que você quer gastar (nunca notação científica)
            ("ccy", "USDT"),                 # ← Você paga em USDT
        ])
    else:
        # SELL: amount = quantidade base (ETH) a vender
        body = OrderedDict([
            ("market", market),
            ("market_type", "SPOT"),
            ("side", "sell"),
            ("type", "market"),
            ("amount", f"{round(float(amount), 6):.6f}"),  # ← ETH que você quer vender (nunca notação científica)
        ])

    headers  = _get_headers(api_key, api_secret, "POST", path, body=body)
    body_str = json.dumps(body, separators=(",", ":"))

    try:
        resp = requests.post(url, headers=headers, data=body_str, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            logger.error(
                f"place_market_order {market} {side} ERRO: code={data.get('code')} "
                f"msg={data.get('message', '')} | body={body_str}"
            )
        return data
    except Exception as e:
        logger.error(f"place_market_order {market} {side}: {e} | body={body_str}")
        return None

# ══════════════════════════════════════════════════════════════
# CANCELAR ORDENS (v2)
# ══════════════════════════════════════════════════════════════

def cancel_all_orders(api_key: str, api_secret: str, market: str) -> dict | None:
    """
    Cancela todas as ordens abertas do par.

    Uso no bot:
        cancel_all_orders(API_KEY, API_SECRET, symbol)
    """
    path     = "/v2/spot/cancel-all-order"
    url      = f"{BASE_URL_V2}/spot/cancel-all-order"
    body     = OrderedDict([("market", market), ("market_type", "SPOT")])
    headers  = _get_headers(api_key, api_secret, "POST", path, body=body)
    body_str = json.dumps(body, separators=(",", ":"))
    try:
        resp = requests.post(url, headers=headers, data=body_str, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            logger.warning(f"cancel_all_orders {market}: {data}")
        return data
    except Exception as e:
        logger.error(f"cancel_all_orders {market}: {e}")
        return None


# ══════════════════════════════════════════════════════════════
# POSIÇÃO REAL (v2)
# ══════════════════════════════════════════════════════════════

def get_position(api_key: str, api_secret: str, market: str) -> dict:
    """
    Retorna quantidade disponível do ativo base no spot.

    Uso no bot:
        pos = get_position(API_KEY, API_SECRET, symbol)
        qty = pos.get("available", 0)
    """
    asset   = market.upper().replace("USDT", "").replace("BUSD", "")
    path    = "/v2/assets/spot/balance"
    url     = f"{BASE_URL_V2}/assets/spot/balance"
    headers = _get_headers(api_key, api_secret, "GET", path)
    _zero   = {"size": 0.0, "available": 0.0, "frozen": 0.0, "total": 0.0}
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            for coin in data.get("data", []):
                if coin.get("ccy", "").upper() == asset:
                    avail  = float(coin.get("available", 0))
                    frozen = float(coin.get("frozen",    0))
                    return {
                        "size":      avail,
                        "available": avail,
                        "frozen":    frozen,
                        "total":     avail + frozen,
                    }
        logger.warning(f"get_position {market}: ativo {asset} não encontrado")
    except Exception as e:
        logger.error(f"get_position {market}: {e}")
    return _zero


# ══════════════════════════════════════════════════════════════
# INFO DO PAR (v2)
# ══════════════════════════════════════════════════════════════

def get_symbol_info(api_key: str, api_secret: str, market: str) -> dict:
    """
    Retorna stepSize, minQty e minNotional do par.

    Uso no bot:
        info = get_symbol_info(API_KEY, API_SECRET, symbol)
        step = info.get("stepSize", 0.0001)
    """
    path     = "/v2/spot/market"
    url      = f"{BASE_URL_V2}/spot/market"
    params   = {"market": market}
    headers  = _get_headers(api_key, api_secret, "GET", path, params=params)
    _fallback = {"stepSize": 0.0001, "minQty": 0.0001, "minNotional": 10.0}
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            raw  = data.get("data", [])
            info = raw[0] if isinstance(raw, list) and raw else (raw if isinstance(raw, dict) else {})
            step = info.get("base_min_size") or info.get("amount_min_increment") or "0.0001"
            return {
                "stepSize":    float(step),
                "minQty":      float(info.get("base_min_size", step)),
                "minNotional": float(info.get("min_amount", 10)),
                "raw":         info,
            }
        logger.warning(f"get_symbol_info {market}: {data}")
    except Exception as e:
        logger.error(f"get_symbol_info {market}: {e}")
    return _fallback


# ══════════════════════════════════════════════════════════════
# PREÇO ATUAL (v1) — público
# ══════════════════════════════════════════════════════════════

def get_symbol_price(symbol: str) -> float | None:
    url    = f"{BASE_URL_V1}/market/ticker"
    params = {"market": symbol}
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return float(data["data"]["ticker"]["last"])
        logger.error(f"get_symbol_price {symbol}: {data}")
    except Exception as e:
        logger.error(f"get_symbol_price {symbol}: {e}")
    return None


# ══════════════════════════════════════════════════════════════
# MARKET INTELLIGENCE (v2) — público
# ══════════════════════════════════════════════════════════════

WHALE_TRADE_USD = 50_000  # ajuste conforme liquidez típica do par — ETHUSDT
# tem trades de milhares de USD o tempo todo; 50k é um chute inicial pra
# "grande o suficiente pra mover o preço", calibre olhando alguns dias de
# /spot/deals reais antes de confiar cegamente nisso.


def fetch_market_intelligence(market: str = "ETHUSDT") -> dict:
    """
    Indicadores de "sentimento de mercado" — v2, calculados a partir de dados
    de verdade em vez de um snapshot do dia inteiro.

    PROBLEMA DA VERSÃO ANTERIOR: tudo vinha de UM ticker de 24h — "trend" era
    só `last > open do dia`, "whale_activity" era `volume do dia > 5000`
    (nem detectava ordem grande nenhuma), e "fear_greed" era só um espelho de
    "buy_pressure" (a mesma informação mostrada duas vezes). Nada disso batia
    com o timeframe em que o bot realmente opera (tick/5min) — por isso podia
    mostrar "Bearish" enquanto o Comandante (RSI/EMA/ADX de verdade) dizia
    PUMP: eram medidas de janelas de tempo completamente diferentes.

    Agora:
      - trend/momentum: vêm dos candles de 5min mais recentes (mesmo
        timeframe do Comandante), não do dia inteiro.
      - buy_pressure: vem do ORDER BOOK real (profundidade de compra vs
        venda), não de volume acumulado do dia — reflete o agora, não a
        média de 24h.
      - whale_activity: detecta de verdade TRADES INDIVIDUAIS grandes
        (>WHALE_TRADE_USD) nos últimos negócios, em vez de um threshold de
        volume diário sem relação com "ordem grande".
      - fear_greed: composto (RSI + buy_pressure), não um espelho do
        buy_pressure sozinho.

    Cada peça é buscada independentemente e com fallback próprio — se o
    order book ou os trades recentes falharem, o resto ainda funciona
    (degrada, não quebra tudo por causa de uma chamada).
    """

    # ── 1. Trend + Momentum: candles de 5min, mesmo timeframe do Comandante ──
    trend = "N/A"
    momentum = "N/A"
    rsi_val = 50.0
    volume_ratio = 1.0  # 1.0 = volume normal (mesma escala que o gauge espera: "1x")
    try:
        candles = fetch_candles(market, "5min", 30)
        if candles and len(candles) >= 15:
            # fetch_candles retorna [ts, open, close, high, low, volume, ...],
            # mais recente primeiro OU mais antigo primeiro dependendo da API —
            # aqui assumimos ordem cronológica crescente (mesma usada em
            # bot_v6.py ao montar o DataFrame); ajuste se a ordem real for
            # invertida no seu retorno.
            closes = [float(c[2]) for c in candles]
            ema_fast = _ema(closes, 9)
            ema_slow = _ema(closes, 21)
            trend = "Bullish" if ema_fast[-1] > ema_slow[-1] else "Bearish"

            change_pct = (closes[-1] - closes[-6]) / closes[-6] if closes[-6] > 0 else 0
            atr_proxy = sum(abs(closes[i] - closes[i-1]) for i in range(-14, 0)) / 14
            atr_pct = atr_proxy / closes[-1] if closes[-1] > 0 else 0.001
            momentum = "Strong" if abs(change_pct) > atr_pct * 2 else "Weak"

            rsi_val = _rsi(closes, 14)

            # FIX: "volume_ratio" nunca foi um RATIO de verdade — a versão
            # antiga colocava aqui o volume bruto de 24h (float(ticker
            # ["volume"])), e o gauge no dashboard.js sempre formatou como
            # multiplicador ("Xx", escala log 1x-10x+). Com ETH isso dava
            # números pequenos que pareciam plausíveis por acidente; ao trocar
            # pra volume em USDT (ordem de milhões) ficou óbvio que nunca foi
            # um ratio. Agora é de verdade: volume do candle atual (5min) /
            # média dos últimos 20 — mesmo cálculo que vol_crescendo usa em
            # bot_signals.py (calcular_scores_modo).
            volumes = [float(c[5]) for c in candles]
            vol_avg20 = sum(volumes[-20:]) / min(20, len(volumes))
            if vol_avg20 > 0:
                volume_ratio = round(volumes[-1] / vol_avg20, 2)
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) trend/momentum: {e}")

    # ── 2. Buy Pressure real: profundidade do order book AGORA ──────────────
    # Doc oficial (docs.coinex.com/api/v2/spot/market/http/list-market-depth):
    # resposta é data.depth.{asks,bids}, cada item [price, size]; "interval"
    # é OBRIGATÓRIO (um dos valores fixos da doc — "0" = sem merge).
    buy_pressure = 50.0
    try:
        resp = requests.get(
            f"{BASE_URL_V2}/spot/depth",
            params={"market": market, "limit": 20, "interval": "0"},
            timeout=5,
        )
        depth = resp.json().get("data", {}).get("depth", {})
        bids = depth.get("bids", [])
        asks = depth.get("asks", [])
        bid_vol = sum(float(b[1]) for b in bids)
        ask_vol = sum(float(a[1]) for a in asks)
        total = bid_vol + ask_vol
        if total > 0:
            buy_pressure = round(bid_vol / total * 100, 2)
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) depth: {e}")

    # ── 3. Whale Activity real: trade individual grande, com direção ────────
    # Doc oficial (docs.coinex.com/api/v2/spot/market/http/list-market-deals):
    # cada item tem price, amount E side ("buy"/"sell" — o lado do taker) —
    # dá pra saber não só QUE teve whale, mas se foi compra ou venda grande.
    whale_activity = "N/A"
    whale_side = None
    try:
        resp = requests.get(
            f"{BASE_URL_V2}/spot/deals",
            params={"market": market, "limit": 100},
            timeout=5,
        )
        deals = resp.json().get("data", [])
        max_usd = 0.0
        for d in deals:
            price = float(d.get("price", 0))
            amount = float(d.get("amount", 0))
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

    # ── 4. Fear/Greed composto: RSI + buy_pressure, não espelho de um só ────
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
    # Doc oficial (docs.coinex.com/api/v2/spot/market/http/list-market-ticker):
    # campo "value" = volume em USDT (quote); "volume" = quantidade da moeda
    # (ex: ETH) — "value" é o que faz sentido mostrar como "volume" no
    # dashboard. Ticker v2 continua legítimo pra ISSO (agregado de 24h faz
    # sentido pra volume; só não fazia sentido pra trend/whale, que agora
    # vêm de fontes com o timeframe/granularidade certos).
    volume_usdt = 0.0
    try:
        resp = requests.get(
            f"{BASE_URL_V2}/spot/ticker", params={"market": market}, timeout=5,
        )
        ticker_data = resp.json().get("data", [])
        if ticker_data:
            volume_usdt = float(ticker_data[0].get("value", 0))
    except Exception as e:
        logger.error(f"fetch_market_intelligence({market}) ticker/volume: {e}")

    return {
        "buy_pressure":   buy_pressure,
        "fear_greed":     fear_greed,
        "whale_activity": whale_activity,
        "trend":          trend,
        "volume_ratio":   volume_ratio,      # ratio de verdade agora (ex: 2.3x)
        "volume_usd":     round(volume_usdt, 2),  # volume 24h em USDT, campo novo
        "momentum":       momentum,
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