# ==============================================================================
# recover_position.py — Recuperação manual de posição órfã
#
# Use isto quando uma compra foi executada na CoinEx mas não foi registrada
# em positions/trades por uma falha do bot (ex: exceção entre a confirmação
# da ordem e o registro local — bug corrigido em _execute_buy).
#
# IMPORTANTE: rode isto com o bot PARADO. Depois de rodar, reinicie o bot
# normalmente — load_positions() vai carregar esta posição automaticamente.
# ==============================================================================

import time
import sys
from pathlib import Path

# Ajuste o caminho conforme a raiz real do seu projeto, se necessário
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.database.db_manager import save_position, log_trade_db, init_db

# ── PREENCHA COM OS DADOS REAIS DA SUA COMPRA NA COINEX ───────────────────────
USER_ID    = 1
SYMBOL     = "ETHUSDT"
BUY_PRICE  = 1767.34
QUANTITY   = 0.0245
MODE       = "PUMP"

# Mesma fórmula usada pelo bot real (_calc_dynamic_stop): stop fixo de 1.3%
# na entrada, igual ao backtest que validou a estratégia. Não hardcode o
# multiplicador aqui — mantenha sincronizado com STOP_LOSS_PERCENT do bot.
STOP_LOSS_PERCENT = 0.013
DYNAMIC_STOP = round(BUY_PRICE * (1 - STOP_LOSS_PERCENT), 6)

TRADE_REF = f"{SYMBOL}-{int(time.time())}"

def main():
    init_db()

    print(f"Registrando posição órfã: {SYMBOL} | {QUANTITY} @ ${BUY_PRICE:.2f} | stop=${DYNAMIC_STOP:.2f}")

    # 1. Registra a posição aberta (o que o bot vai gerenciar no próximo restart)
    save_position(
        user_id          = USER_ID,
        symbol            = SYMBOL,
        buy_price         = BUY_PRICE,
        quantity          = QUANTITY,
        max_price         = BUY_PRICE,
        mode              = MODE,
        trailing_active   = False,
        tp_partial_done   = False,
        trade_ref         = TRADE_REF,
        breakeven_active  = False,
        dynamic_stop      = DYNAMIC_STOP,
    )
    print("✅ Posição salva em 'positions'.")

    # 2. Registra o trade no histórico (sem isso, fica faltando para sempre)
    log_trade_db(
        user_id           = USER_ID,
        trade_ref         = TRADE_REF,
        symbol            = SYMBOL,
        side              = "BUY",
        price             = BUY_PRICE,
        quantity          = QUANTITY,
        total             = round(QUANTITY * BUY_PRICE, 2),
        reason            = f"{MODE}_RECOVERY",  # marca como recuperação manual, não confundir com trade normal
        indicators        = {},                   # sem indicadores reais disponíveis — recuperação manual
        indicators_valid  = False,
    )
    print("✅ Trade registrado em 'trades' (reason marcado como _RECOVERY para auditoria futura).")
    print("\nFeito. Reinicie o bot agora — load_positions() vai carregar esta posição automaticamente.")


if __name__ == "__main__":
    main()
