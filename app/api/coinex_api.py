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

def fetch_market_intelligence(market: str = "ETHUSDT") -> dict:
    """
    Indicadores de sentimento de mercado baseados no ticker da CoinEx v2.
    Endpoint público — não requer autenticação.
    """
    _fallback = {
        "buy_pressure": 0, "fear_greed": "N/A", "whale_activity": "N/A",
        "trend": "N/A", "volume_ratio": 0, "momentum": "N/A",
    }
    try:
        url      = "https://api.coinex.com/v2/spot/ticker"
        response = requests.get(url, params={"market": market}, timeout=5)
        raw_data = response.json()
        ticker   = raw_data["data"][0]

        v_buy      = float(ticker["volume_buy"])
        v_sell     = float(ticker["volume_sell"])
        total_vol  = v_buy + v_sell
        buy_pressure = (v_buy / total_vol * 100) if total_vol > 0 else 50

        price_change = float(ticker["last"]) - float(ticker["open"])
        trend        = "Bullish" if price_change > 0 else "Bearish"
        momentum     = "Strong" if abs(price_change) > (float(ticker["open"]) * 0.005) else "Weak"
        whale_activity = "High" if float(ticker["volume"]) > 5000 else "Normal"
        fear_greed   = "Greed" if buy_pressure > 60 else "Fear"

        return {
            "buy_pressure":   round(buy_pressure, 2),
            "fear_greed":     fear_greed,
            "whale_activity": whale_activity,
            "trend":          trend,
            "volume_ratio":   float(ticker["volume"]),
            "momentum":       momentum,
        }
    except Exception as e:
        logger.error(f"fetch_market_intelligence {market}: {e}")
        return _fallback