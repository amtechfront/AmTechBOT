# ==============================================================================
# telegram_trade_notify.py — Notificação de compra/venda via Telegram
# Localização: TRADER_BOT/app/telegram_trade_notify.py (ou junto do bot_v6.py)
#
# Canal SEPARADO do watchdog.py de propósito: infra (bot caiu, banco fora
# do ar) e trades (comprei, vendi, PnL) são informações de natureza
# diferente — misturar os dois no mesmo chat vira ruído rápido. Trades
# você quer acompanhar de perto; infra você só quer ser avisado quando
# algo quebra.
#
# Uso, de dentro do bot_v6.py, no ponto em que a ordem é executada
# (mesmo lugar que já grava em audit_log / dashboard.jsonl):
#
#   from app.telegram_trade_notify import notify_buy, notify_sell
#
#   notify_buy(
#       username=user.username, symbol="ETH/USDT",
#       price=3542.10, qty=0.0851, total_usdt=301.43,
#   )
#
#   notify_sell(
#       username=user.username, symbol="ETH/USDT",
#       price=3601.80, qty=0.0851, total_usdt=306.55,
#       pnl_usdt=5.12, pnl_pct=1.7, exit_reason="take_profit",
#   )
# ==============================================================================

import logging
import os

import requests
from dotenv import load_dotenv

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_CANDIDATES = [
    os.path.join(_HERE, ".env"),
    os.path.join(_HERE, "..", ".env"),  # caso o módulo fique numa subpasta
]
for _p in _ENV_CANDIDATES:
    if os.path.exists(_p):
        load_dotenv(_p)
        break

log = logging.getLogger(__name__)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
# Token do bot dedicado a trades (ex: @amtechtrade_bot) — separado do bot
# usado pelo watchdog.py, já que são bots diferentes. Se não configurado,
# cai no TELEGRAM_BOT_TOKEN geral.
TELEGRAM_BOT_TOKEN_TRADES = (
    os.getenv("TELEGRAM_BOT_TOKEN_TRADES", "").strip()
    or TELEGRAM_BOT_TOKEN
)
# Canal/chat dedicado a trades — separado do TELEGRAM_CHAT_ID usado pelo
# watchdog.py. Se não configurado, cai no TELEGRAM_CHAT_ID geral (mesmo
# chat de sempre) pra não quebrar quem ainda não criou o canal separado.
TELEGRAM_CHAT_ID_TRADES = (
    os.getenv("TELEGRAM_CHAT_ID_TRADES", "").strip()
    or os.getenv("TELEGRAM_CHAT_ID", "").strip()
)


def _send(message: str) -> bool:
    if not TELEGRAM_BOT_TOKEN_TRADES or not TELEGRAM_CHAT_ID_TRADES:
        log.warning(
            "[telegram_trades] TELEGRAM_BOT_TOKEN_TRADES/TELEGRAM_CHAT_ID_TRADES "
            "não configurados — notificação de trade não enviada."
        )
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN_TRADES}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID_TRADES,
                "text": message,
                "parse_mode": "HTML",
            },
            timeout=10,
        )
        if resp.status_code != 200:
            log.error(
                "[telegram_trades] falha ao enviar (HTTP %s): %s",
                resp.status_code, resp.text[:300],
            )
            return False
        return True
    except requests.RequestException as e:
        # Nunca deixa uma falha de rede do Telegram derrubar a execução
        # do trade em si — notificação é best-effort, não bloqueante.
        log.error("[telegram_trades] erro de conexão: %s", e)
        return False


def notify_buy(
    *, username: str, symbol: str, price: float, qty: float,
    total_usdt: float, strategy: str = "",
) -> bool:
    lines = [
        f"🟢 <b>COMPRA — {symbol}</b>",
        f"Usuário: {username}",
        f"Preço: ${price:,.2f}",
        f"Quantidade: {qty:.6f}",
        f"Total: ${total_usdt:,.2f}",
    ]
    if strategy:
        lines.append(f"Estratégia: {strategy}")
    return _send("\n".join(lines))


def notify_sell(
    *, username: str, symbol: str, price: float, qty: float,
    total_usdt: float, pnl_usdt: float, pnl_pct: float,
    exit_reason: str = "",
) -> bool:
    icon = "🟢" if pnl_usdt >= 0 else "🔴"
    sinal = "+" if pnl_usdt >= 0 else ""
    lines = [
        f"{icon} <b>VENDA — {symbol}</b>",
        f"Usuário: {username}",
        f"Preço: ${price:,.2f}",
        f"Quantidade: {qty:.6f}",
        f"Total: ${total_usdt:,.2f}",
        f"PnL: {sinal}${pnl_usdt:,.2f} ({sinal}{pnl_pct:.2f}%)",
    ]
    if exit_reason:
        lines.append(f"Motivo: {exit_reason}")
    return _send("\n".join(lines))
