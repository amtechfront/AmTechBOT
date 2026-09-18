# ==============================================================================
# CONFIG — TRADER_BOT/app/api/config.py
# ==============================================================================

import os
from pathlib import Path
from dotenv import load_dotenv

# Resolve raiz do projeto dinamicamente (sobe 3 níveis: api → app → TRADER_BOT)
RAIZ_PROJETO = Path(__file__).resolve().parent.parent.parent
caminho_env  = RAIZ_PROJETO / ".env"

if caminho_env.exists():
    load_dotenv(caminho_env)
else:
    raise FileNotFoundError(f"❌ .env não encontrado em: {caminho_env}")

# ── Chaves da API ─────────────────────────────────────────────────────────────
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")

if not ENCRYPTION_KEY:
    raise ValueError("❌ ENCRYPTION_KEY não definida no .env! O sistema não pode proteger as APIs.")

# ── URLs ──────────────────────────────────────────────────────────────────────
# Bybit V5 — migração da CoinEx (encerrando atividades, mercado à vista
# fecha 29/09/2026). BYBIT_TESTNET=False → produção (api.bybit.com),
# usando a chave real gerada em bybit.com (não testnet.bybit.com).
BYBIT_TESTNET = False

# ── Parâmetros do bot ─────────────────────────────────────────────────────────
SYMBOLS            = ["ETHUSDT"]
TRADE_FRACTION     = 0.95
MIN_USDT_BALANCE   = 10