# ==============================================================================
# COINEX API — TRADER_BOT/app/api/coinex_api.py
# ==============================================================================

import time
import hmac
import hashlib
import requests
import json
from collections import OrderedDict
from app.api.config import API_KEY, API_SECRET, BASE_URL_V1, BASE_URL_V2
import logging


logger = logging.getLogger("app/api/coinex_api.py")

# ==============================
# ASSINATURA
# ==============================

def _get_headers(method: str, path: str, params: dict = None, body: dict = None) -> dict:
    method    = method.upper()
    timestamp = str(int(time.time() * 1000))

    if params and method == "GET":
        query_string = "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        request_path = f"{path}{query_string}"
    else:
        request_path = path

    if body and method in ("POST", "PUT"):
        body_str        = json.dumps(body, separators=(",", ":"))
        string_to_sign  = f"{method}{request_path}{body_str}{timestamp}"
    else:
        string_to_sign  = f"{method}{request_path}{timestamp}"

    signature = hmac.new(
        API_SECRET.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    return {
        "Content-Type":       "application/json",
        "X-COINEX-KEY":       API_KEY,
        "X-COINEX-SIGN":      signature,
        "X-COINEX-TIMESTAMP": timestamp,
    }

# ==============================
# CANDLES (v1)
# ==============================

def fetch_candles(symbol: str, interval: str = "5min", limit: int = 100) -> list:
    url    = f"{BASE_URL_V1}/market/kline"
    params = {"market": symbol, "type": interval, "limit": limit}
    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            return data.get("data", [])
        logger.error(f"fetch_candles {symbol}: {data}")
    except Exception as e:
        logger.error(f"fetch_candles {symbol}: {e}")
    return []


# ==============================
# SALDO (v2)
# ==============================

def get_balance(ctx, asset: str = "USDT") -> float:
    path = "/v2/assets/spot/balance"
    url  = f"{BASE_URL_V2}/assets/spot/balance"
    headers = _get_headers(ctx, "GET", path)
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

# ==============================
# ORDEM DE MERCADO (v2)
# BUY  → market_amount = USDT a gastar
# SELL → amount        = qty base (ETH) a vender
# ==============================

def place_market_order(market: str, amount: float, side: str):
    path = "/v2/spot/order"
    url  = f"{BASE_URL_V2}/spot/order"
    side = side.lower()

    if side not in ("buy", "sell"):
        logger.error("Lado inválido. Use 'buy' ou 'sell'.")
        return None

    # CORREÇÃO: Usar 'amount' para ambos os lados
    if side == "sell" and str(amount).lower() == "all":
        amount = get_balance(market.upper().replace("USDT", ""))

    body = OrderedDict([
        ("market", market),
        ("market_type", "SPOT"),
        ("side", side),
        ("type", "market"),
        ("amount", f"{float(amount):.6f}"), # Chave unificada 'amount'
    ])

    headers  = _get_headers("POST", path, body=body)
    body_str = json.dumps(body, separators=(",", ":"))
    
    try:
        resp = requests.post(url, headers=headers, data=body_str, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            logger.error(f"place_market_order: {data}")
        return data
    except Exception as e:
        logger.error(f"place_market_order: {e}")
        return None
    
# ==============================
# CANCELAR ORDENS (v2)
# ==============================

def cancel_all_orders(market: str):
    path = "/v2/spot/cancel-all-order"
    url  = f"{BASE_URL_V2}/spot/cancel-all-order"
    body = OrderedDict([("market", market), ("market_type", "SPOT")])
    headers  = _get_headers("POST", path, body=body)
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

# ==============================
# POSIÇÃO REAL (v2)
# ==============================

def get_position(market: str) -> dict:
    asset   = market.upper().replace("USDT", "").replace("BUSD", "")
    path    = "/v2/assets/spot/balance"
    url     = f"{BASE_URL_V2}/assets/spot/balance"
    headers = _get_headers("GET", path)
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
                    return {"size": avail, "available": avail,
                            "frozen": frozen, "total": avail + frozen}
        logger.warning(f"get_position {market}: ativo {asset} não encontrado")
    except Exception as e:
        logger.error(f"get_position {market}: {e}")
    return _zero

# ==============================
# INFO DO PAR (v2)
# ==============================

def get_symbol_info(market: str) -> dict:
    path    = "/v2/spot/market"
    url     = f"{BASE_URL_V2}/spot/market"
    params  = {"market": market}
    headers = _get_headers("GET", path, params=params)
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

# ==============================
# PREÇO ATUAL (v1)
# ==============================

def get_symbol_price(symbol: str):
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

def fetch_market_intelligence(market="ETHUSDT"):
    try:
        url = f"https://api.coinex.com/v2/spot/ticker?market={market}"
        response = requests.get(url, timeout=5)
        raw_data = response.json()
        ticker = raw_data['data'][0]

        # 1. Pressão de Compra (Comparação de volumes)
        v_buy = float(ticker['volume_buy'])
        v_sell = float(ticker['volume_sell'])
        total_vol = v_buy + v_sell
        buy_pressure = (v_buy / total_vol * 100) if total_vol > 0 else 50

        # 2. Tendência (Baseada na variação de preço)
        price_change = float(ticker['last']) - float(ticker['open'])
        trend = "Bullish" if price_change > 0 else "Bearish"

        # 3. Momento (Baseado na distância do preço para a abertura)
        momentum = "Strong" if abs(price_change) > (float(ticker['open']) * 0.005) else "Weak"

        # 4. Atividade de Baleias (Exemplo simplificado: Volume anormal)
        whale_activity = "High" if float(ticker['volume']) > 5000 else "Normal"

        # 5. Fear & Greed (Simplificado pelo RSI que você já tem ou variação)
        fear_greed = "Greed" if buy_pressure > 60 else "Fear"

        return {
            "buy_pressure": round(buy_pressure, 2),
            "fear_greed": fear_greed,
            "whale_activity": whale_activity,
            "trend": trend,
            "volume_ratio": float(ticker['volume']),
            "momentum": momentum
        }
    except Exception as e:
        # Se quiser esconder este erro do terminal, apenas comente a linha abaixo
        # print(f"ERRO AO PROCESSAR DADOS REAIS: {e}") 
        return {
            "buy_pressure": 0, "fear_greed": "N/A", "whale_activity": "N/A",
            "trend": "N/A", "volume_ratio": 0, "momentum": "N/A"
        }