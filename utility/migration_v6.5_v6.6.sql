-- =============================================================================
-- MIGRATION v6.5 + v6.6 — AmtechBot
-- Arquivo: TRADER_BOT/app/database/migration_v6.5_v6.6.sql
--
-- Execute UMA VEZ no banco existente:
--   sqlite3 app/database/trading_bot.db < migration_v6.5_v6.6.sql
--
-- Seguro para rodar com o bot parado. Não apaga dados existentes.
-- Todas as posições abertas anteriores recebem valores padrão seguros.
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. TABELA positions — 2 novas colunas (v6.5)
--
--    breakeven_active : 0 = breakeven ainda não foi ativado
--                       1 = stop já foi movido para breakeven nesta posição
--    dynamic_stop     : preço absoluto do stop calculado por ATR na entrada
--                       0.0 = posição aberta antes da v6.5 (usará stop padrão)
-- ─────────────────────────────────────────────────────────────────────────────
ALTER TABLE positions ADD COLUMN breakeven_active INTEGER DEFAULT 0;
ALTER TABLE positions ADD COLUMN dynamic_stop     REAL    DEFAULT 0.0;

-- Garante que posições abertas existentes usem o comportamento padrão
-- (dynamic_stop=0 → bot cai no fallback de STOP_LOSS_PERCENT * buy_price)
UPDATE positions SET breakeven_active = 0, dynamic_stop = 0.0
WHERE breakeven_active IS NULL OR dynamic_stop IS NULL;


-- ─────────────────────────────────────────────────────────────────────────────
-- 2. ÍNDICES de performance — consultas frequentes do bot
-- ─────────────────────────────────────────────────────────────────────────────

-- Aceleração de get_all_positions(user_id)
CREATE INDEX IF NOT EXISTS idx_positions_user
    ON positions (user_id);

-- Aceleração de get_last_trade_result(user_id, symbol)
-- Usado pelo cooldown pós-STOP: busca o trade mais recente por símbolo
CREATE INDEX IF NOT EXISTS idx_trades_user_symbol_ts
    ON trades (user_id, symbol, created_at DESC);


-- ─────────────────────────────────────────────────────────────────────────────
-- 3. VERIFICAÇÃO — confirma que as colunas foram criadas
-- ─────────────────────────────────────────────────────────────────────────────
SELECT
    'positions.breakeven_active' AS campo,
    CASE WHEN COUNT(*) > 0 THEN '✅ OK' ELSE '❌ AUSENTE' END AS status
FROM pragma_table_info('positions')
WHERE name = 'breakeven_active'

UNION ALL

SELECT
    'positions.dynamic_stop',
    CASE WHEN COUNT(*) > 0 THEN '✅ OK' ELSE '❌ AUSENTE' END
FROM pragma_table_info('positions')
WHERE name = 'dynamic_stop'

UNION ALL

SELECT
    'idx_positions_user',
    CASE WHEN COUNT(*) > 0 THEN '✅ OK' ELSE '❌ AUSENTE' END
FROM sqlite_master
WHERE type = 'index' AND name = 'idx_positions_user'

UNION ALL

SELECT
    'idx_trades_user_symbol_ts',
    CASE WHEN COUNT(*) > 0 THEN '✅ OK' ELSE '❌ AUSENTE' END
FROM sqlite_master
WHERE type = 'index' AND name = 'idx_trades_user_symbol_ts';
