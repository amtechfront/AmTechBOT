# =============================================================================
# db_manager_additions.py — Trechos para adicionar ao db_manager.py existente
# TRADER_BOT/app/database/db_manager.py
#
# Instruções:
#   1. Copie as funções abaixo para dentro do seu db_manager.py existente.
#   2. NÃO substitua o arquivo inteiro — apenas adicione as funções ausentes.
#   3. A função get_last_trade_result() é a única nova obrigatória.
#   4. Verifique se save_position() e get_all_positions() já aceitam
#      os campos breakeven_active e dynamic_stop (ver comentários abaixo).
# =============================================================================


# ─────────────────────────────────────────────────────────────────────────────
# NOVA FUNÇÃO OBRIGATÓRIA — adicionar ao db_manager.py
# Importada no bot_v6.py linha:
#   from app.database.db_manager import get_last_trade_result
# ─────────────────────────────────────────────────────────────────────────────

def get_last_trade_result(user_id: int, symbol: str) -> dict | None:
    """
    Retorna o último trade FECHADO (com exit_reason preenchido) do símbolo
    para o usuário, ordenado pelo mais recente.

    Usado pelo bot para detectar se a última operação foi um STOP e ativar
    o período de penalidade (score mínimo elevado por 60 min).

    Retorna dict com pelo menos:
        { "exit_reason": "STOP" | "TRAIL" | "TP_PARTIAL" | "BREAKEVEN", ... }
    ou None se não houver histórico.

    Adapte a query conforme o nome real da sua tabela de trades e colunas.
    Nomes assumidos: tabela=trades, colunas=user_id, symbol, exit_reason, created_at
    """
    try:
        # ── SQLAlchemy (padrão do projeto) ────────────────────────────────────
        from app.database.db_manager import get_session   # use seu helper de sessão
        from app.database.models import Trade             # use seu modelo ORM

        with get_session() as session:
            row = (
                session.query(Trade)
                .filter(
                    Trade.user_id     == user_id,
                    Trade.symbol      == symbol,
                    Trade.exit_reason != None,   # somente trades fechados
                    Trade.side        == "SELL",
                )
                .order_by(Trade.created_at.desc())
                .first()
            )
            if row is None:
                return None
            return {
                "exit_reason": row.exit_reason,
                "pnl_pct":     row.pnl_pct,
                "pnl_usd":     row.pnl_usd,
                "created_at":  row.created_at,
            }

    except Exception as e:
        import logging
        logging.getLogger(__name__).error(
            "get_last_trade_result(%s, %s): %s", user_id, symbol, e
        )
        return None


# ─────────────────────────────────────────────────────────────────────────────
# VERIFICAÇÃO: save_position()
#
# Confirme que a sua save_position() aceita estes dois kwargs.
# Se não aceitar, adicione-os à assinatura e ao INSERT/UPDATE.
#
# Assinatura esperada (adicione os kwargs marcados com # NOVO):
# ─────────────────────────────────────────────────────────────────────────────

def save_position(
    user_id:          int,
    symbol:           str,
    buy_price:        float,
    quantity:         float,
    max_price:        float,
    mode:             str,
    trailing_active:  bool,
    tp_partial_done:  bool,
    trade_ref:        str,
    breakeven_active: bool  = False,   # NOVO v6.5
    dynamic_stop:     float = 0.0,     # NOVO v6.5
) -> None:
    """
    Salva ou atualiza posição aberta no banco.

    Se sua implementação atual usa SQLAlchemy, o INSERT/UPDATE deve
    incluir os dois campos novos. Exemplo:

        position.breakeven_active = breakeven_active
        position.dynamic_stop     = dynamic_stop

    Se usa sqlite3 direto, inclua nas colunas e placeholders do INSERT.
    """
    # ── Sua implementação existente aqui ─────────────────────────────────────
    # (mantenha o código atual, apenas adicione os dois campos acima)
    raise NotImplementedError(
        "Esta é uma referência de assinatura. "
        "Adicione breakeven_active e dynamic_stop à sua save_position() existente."
    )


# ─────────────────────────────────────────────────────────────────────────────
# VERIFICAÇÃO: get_all_positions()
#
# O bot lê pos.get("breakeven_active") e pos.get("dynamic_stop") de cada
# posição retornada. Confirme que o dict retornado inclui esses campos.
#
# Exemplo de SELECT correto:
# ─────────────────────────────────────────────────────────────────────────────

"""
-- SQLite direto: garanta que SELECT inclui os novos campos
SELECT
    symbol,
    buy_price,
    quantity,
    max_price,
    mode,
    trailing_active,
    tp_partial_done,
    trade_ref,
    breakeven_active,   -- NOVO v6.5
    dynamic_stop        -- NOVO v6.5
FROM positions
WHERE user_id = ?;
"""

# ─────────────────────────────────────────────────────────────────────────────
# VERIFICAÇÃO: init_db() / CREATE TABLE positions
#
# Se o seu init_db() cria a tabela do zero (ambiente novo),
# adicione as colunas ao CREATE TABLE para não precisar de migration:
# ─────────────────────────────────────────────────────────────────────────────

CREATE_POSITIONS_REFERENCE = """
CREATE TABLE IF NOT EXISTS positions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL,
    symbol           TEXT    NOT NULL,
    buy_price        REAL    NOT NULL,
    quantity         REAL    NOT NULL,
    max_price        REAL    NOT NULL DEFAULT 0.0,
    mode             TEXT    NOT NULL DEFAULT '',
    trailing_active  INTEGER NOT NULL DEFAULT 0,
    tp_partial_done  INTEGER NOT NULL DEFAULT 0,
    trade_ref        TEXT    NOT NULL DEFAULT '',
    breakeven_active INTEGER NOT NULL DEFAULT 0,    -- v6.5
    dynamic_stop     REAL    NOT NULL DEFAULT 0.0,  -- v6.5
    created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, symbol)
);
"""
# Substitua o CREATE TABLE do seu init_db() por este se for ambiente novo.
# Para banco existente, use o arquivo migration_v6.5_v6.6.sql no lugar.
