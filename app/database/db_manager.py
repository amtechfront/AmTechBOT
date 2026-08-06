"""
db_manager.py — Trading Bot Database Manager v4.1 (MULTIUSUÁRIO)
TRADER_BOT/app/database/db_manager.py

BREAKING CHANGES v4:
  • trades    → user_id obrigatório (NOT NULL)
  • positions → user_id obrigatório, UNIQUE(user_id, symbol)
  • Todas as funções de leitura/escrita exigem user_id
  • migrate_to_multiuser() associa dados antigos ao usuário existente

ADIÇÕES v4.1 (bot v6.5 + v6.6):
  • positions → 2 novas colunas: breakeven_active, dynamic_stop
  • SENTINEL   → campos MTF adicionados (h1_ema50, h1_ema200, h1_slope,
                  m15_ema20, m15_ema50, m15_slope)
  • save_position() → aceita breakeven_active e dynamic_stop
  • get_position()  → retorna breakeven_active e dynamic_stop
  • get_all_positions() → retorna breakeven_active e dynamic_stop
  • get_last_trade_result() → NOVA: detecta STOP recente para cooldown
  • init_db() → _safe_alter automático das novas colunas na inicialização
  • trades → índice composto user_id+symbol+timestamp adicionado
"""

import csv
import json
import math
import sqlite3
import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import os

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

_THIS_FILE    = os.path.abspath(__file__)
_DATABASE_DIR = os.path.dirname(_THIS_FILE)
DB_PATH       = os.path.join(_DATABASE_DIR, "trading_bot.db")

# ── SENTINEL: valores padrão para indicadores ausentes/inválidos ──────────────
# v6.6: inclui campos MTF (h1_*, m15_*) — salvos no banco junto com cada trade
# para auditoria completa do contexto no momento da entrada.
SENTINEL = {
    # 5min
    "rsi":       50.0,
    "ema20":      0.0,
    "ema50":      0.0,
    "ema200":     0.0,
    "atr_pct":    0.0,
    "macd_hist":  0.0,
    "vol_ratio":  1.0,
    "score":      0,
    # MTF — 1h (v6.6)
    "h1_ema50":   0.0,
    "h1_ema200":  0.0,
    "h1_rsi":    50.0,
    "h1_slope":   0.0,
    # MTF — 15min (v6.6)
    "m15_ema20":  0.0,
    "m15_ema50":  0.0,
    "m15_slope":  0.0,
}

log = logging.getLogger(__name__)
_write_lock = threading.Lock()


@contextmanager
def _get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def check_db_alive(timeout_s: float = 3.0) -> bool:
    """
    Verificação mínima de vida do banco — usada pelo endpoint /health
    (Fase 2 — Observabilidade).

    Propositalmente não reusa _write_lock: um health check nunca deve ficar
    preso esperando uma escrita longa terminar, ele só precisa confirmar
    que o arquivo abre e responde a uma query trivial. Usa sua própria
    conexão curta com timeout dedicado, sem depender de nenhum outro
    write em andamento.
    """
    try:
        conn = sqlite3.connect(DB_PATH, timeout=timeout_s, check_same_thread=False)
        try:
            conn.execute("SELECT 1").fetchone()
            return True
        finally:
            conn.close()
    except Exception as e:
        log.error("[health] banco não respondeu: %s", e)
        return False

# ══════════════════════════════════════════════════════════════
# SCHEMA v4.1
# ══════════════════════════════════════════════════════════════
def init_db() -> None:
    ddl = """
    CREATE TABLE IF NOT EXISTS trades (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id          INTEGER NOT NULL,
        timestamp        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        symbol           TEXT    NOT NULL,
        side             TEXT    NOT NULL CHECK(side IN ('BUY','SELL')),
        trade_ref        TEXT    UNIQUE NOT NULL,
        quantity         REAL    NOT NULL DEFAULT 0.0,
        price            REAL    NOT NULL,
        total            REAL    NOT NULL DEFAULT 0.0,
        reason           TEXT    NOT NULL DEFAULT '',
        rsi              REAL    NOT NULL DEFAULT 50.0,
        ema20            REAL    NOT NULL DEFAULT 0.0,
        ema50            REAL    NOT NULL DEFAULT 0.0,
        ema200           REAL    NOT NULL DEFAULT 0.0,
        atr_pct          REAL    NOT NULL DEFAULT 0.0,
        adx              REAL    NOT NULL DEFAULT 0.0,
        macd_hist        REAL    NOT NULL DEFAULT 0.0,
        vol_ratio        REAL    NOT NULL DEFAULT 1.0,
        bb_upper         REAL    NOT NULL DEFAULT 0.0,
        candle_open      REAL    NOT NULL DEFAULT 0.0,
        candle_close     REAL    NOT NULL DEFAULT 0.0,
        h1_ema50         REAL    NOT NULL DEFAULT 0.0,
        h1_ema200        REAL    NOT NULL DEFAULT 0.0,
        h1_rsi           REAL    NOT NULL DEFAULT 50.0,
        h1_slope         REAL    NOT NULL DEFAULT 0.0,
        m15_ema20        REAL    NOT NULL DEFAULT 0.0,
        m15_ema50        REAL    NOT NULL DEFAULT 0.0,
        m15_slope        REAL    NOT NULL DEFAULT 0.0,
        score            INTEGER NOT NULL DEFAULT 0,
        indicators_valid INTEGER NOT NULL DEFAULT 1,
        pnl_pct          REAL,
        pnl_usd          REAL,
        result           REAL,
        closed_at        TEXT,
        exit_reason      TEXT,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_trades_user        ON trades(user_id, timestamp);
    CREATE INDEX IF NOT EXISTS idx_trades_ref         ON trades(trade_ref);
    CREATE INDEX IF NOT EXISTS idx_trades_symbol      ON trades(symbol, timestamp);
    CREATE INDEX IF NOT EXISTS idx_trades_user_symbol ON trades(user_id, symbol, timestamp DESC);

    CREATE TABLE IF NOT EXISTS positions (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id          INTEGER NOT NULL,
        symbol           TEXT    NOT NULL,
        buy_price        REAL    NOT NULL,
        quantity         REAL    NOT NULL,
        max_price        REAL    NOT NULL,
        mode             TEXT    NOT NULL DEFAULT '',
        trailing_active  INTEGER NOT NULL DEFAULT 0,
        tp_partial_done  INTEGER NOT NULL DEFAULT 0,
        trade_ref        TEXT,
        breakeven_active INTEGER NOT NULL DEFAULT 0,
        dynamic_stop     REAL    NOT NULL DEFAULT 0.0,
        opened_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        updated_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        UNIQUE(user_id, symbol),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_pos_user ON positions(user_id);

    CREATE TABLE IF NOT EXISTS users (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        username             TEXT    UNIQUE NOT NULL,
        password_hash        TEXT    NOT NULL,
        api_key              TEXT,
        secret_key           TEXT,
        is_admin             INTEGER NOT NULL DEFAULT 0,
        is_active            INTEGER NOT NULL DEFAULT 1,
        stop_loss            REAL    NOT NULL DEFAULT 0.013,
        min_profit_to_trail  REAL    NOT NULL DEFAULT 0.016,
        trailing_stop        REAL    NOT NULL DEFAULT 0.008,
        tp_partial_pct       REAL    NOT NULL DEFAULT 0.025,
        tp_partial_qty       REAL    NOT NULL DEFAULT 0.50,
        risk_per_trade       REAL    NOT NULL DEFAULT 0.95,
        bot_enabled          INTEGER NOT NULL DEFAULT 0,
        totp_secret          TEXT,
        created_at           TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        last_login           TEXT
    );
    CREATE TABLE IF NOT EXISTS api_credentials (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id        INTEGER NOT NULL UNIQUE,
        exchange       TEXT    NOT NULL DEFAULT 'coinex',
        api_key        TEXT    NOT NULL,
        secret_key     TEXT    NOT NULL,
        created_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS support_tickets (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id      INTEGER NOT NULL,
        subject      TEXT    NOT NULL,
        category     TEXT    NOT NULL DEFAULT 'outro',
        status       TEXT    NOT NULL DEFAULT 'aberto' CHECK(status IN ('aberto','em_andamento','resolvido','fechado')),
        priority     TEXT    NOT NULL DEFAULT 'normal' CHECK(priority IN ('baixa','normal','alta','urgente')),
        created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_tickets_user   ON support_tickets(user_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_tickets_status ON support_tickets(status, created_at DESC);

    CREATE TABLE IF NOT EXISTS ticket_messages (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id   INTEGER NOT NULL,
        sender_id   INTEGER NOT NULL,
        is_admin    INTEGER NOT NULL DEFAULT 0,
        message     TEXT    NOT NULL,
        created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        FOREIGN KEY (ticket_id) REFERENCES support_tickets(id) ON DELETE CASCADE,
        FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_ticket_msgs ON ticket_messages(ticket_id, created_at ASC);

    CREATE TABLE IF NOT EXISTS audit_log (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        action      TEXT    NOT NULL,
        username    TEXT    NOT NULL DEFAULT '',
        user_id     INTEGER,
        result      TEXT    NOT NULL DEFAULT 'success',
        ip          TEXT    NOT NULL DEFAULT '',
        user_agent  TEXT    NOT NULL DEFAULT '',
        detail      TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_audit_username  ON audit_log(username, timestamp DESC);
    CREATE INDEX IF NOT EXISTS idx_audit_action    ON audit_log(action, timestamp DESC);
    """
    with _write_lock, _get_conn() as conn:
        conn.executescript(ddl)

    # Migrações seguras — ignoram erro se coluna já existir
    # Banco existente (v4 → v4.1): adiciona novas colunas automaticamente
    _safe_alter("users",     "bot_enabled INTEGER NOT NULL DEFAULT 0")
    _safe_alter("users",     "is_active INTEGER NOT NULL DEFAULT 1")
    _safe_alter("users",     "stop_loss REAL NOT NULL DEFAULT 0.013")
    _safe_alter("users",     "min_profit_to_trail REAL NOT NULL DEFAULT 0.016")
    # admin_key_hash: HMAC-SHA256(ADMIN_MASTER_KEY, username) do super-admin.
    # Já existia fisicamente no banco (criada manualmente fora deste script),
    # mas nunca tinha sido formalizada aqui — um banco novo/limpo ficaria sem
    # ela. _safe_alter é idempotente: se a coluna já existe, não faz nada.
    _safe_alter("users",     "admin_key_hash TEXT")

    # Deduplicação api_credentials — mantém apenas a linha mais recente por user_id
    # Necessário porque versões anteriores faziam INSERT sem checar existência
    try:
        with _write_lock, _get_conn() as conn:
            conn.executescript("""
                DELETE FROM api_credentials
                WHERE id NOT IN (
                    SELECT MAX(id) FROM api_credentials GROUP BY user_id
                );
            """)
        log.info("DB: deduplicação de api_credentials concluída.")
    except Exception as _e:
        log.warning(f"DB: deduplicação api_credentials ignorada: {_e}")
    _safe_alter("trades",    "user_id INTEGER")
    _safe_alter("trades",    "adx REAL NOT NULL DEFAULT 0.0")          # registra ADX no momento do trade
    _safe_alter("trades",    "bb_upper REAL NOT NULL DEFAULT 0.0")     # banda superior — auditoria do critério PUMP
    _safe_alter("trades",    "candle_open REAL NOT NULL DEFAULT 0.0")  # candle do momento da decisão
    _safe_alter("trades",    "candle_close REAL NOT NULL DEFAULT 0.0")
    _safe_alter("trades",    "h1_ema50 REAL NOT NULL DEFAULT 0.0")     # MTF — auditoria do filtro de 1h
    _safe_alter("trades",    "h1_ema200 REAL NOT NULL DEFAULT 0.0")
    _safe_alter("trades",    "h1_rsi REAL NOT NULL DEFAULT 50.0")
    _safe_alter("trades",    "h1_slope REAL NOT NULL DEFAULT 0.0")
    _safe_alter("trades",    "m15_ema20 REAL NOT NULL DEFAULT 0.0")    # MTF — auditoria do filtro de 15min
    _safe_alter("trades",    "m15_ema50 REAL NOT NULL DEFAULT 0.0")
    _safe_alter("trades",    "m15_slope REAL NOT NULL DEFAULT 0.0")
    _safe_alter("positions", "user_id INTEGER")
    _safe_alter("positions", "breakeven_active INTEGER NOT NULL DEFAULT 0")  # v6.5
    _safe_alter("positions", "dynamic_stop REAL NOT NULL DEFAULT 0.0")       # v6.5
    # NOTA: opened_at não pode ser corrigida via _safe_alter — ALTER TABLE só
    # adiciona colunas novas, não corrige o DEFAULT de uma coluna que já
    # existe sem ele (caso real: bancos antigos têm opened_at NOT NULL sem
    # default funcional). A correção definitiva está em save_position(),
    # que agora sempre fornece opened_at explicitamente no INSERT.

    
    log.info("DB v4.0 inicializado.")

    


def _safe_alter(table: str, column_def: str) -> None:
    col = column_def.split()[0]
    try:
        with _write_lock, _get_conn() as conn:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column_def}")
        log.info("Migração: %s.%s adicionada.", table, col)
    except Exception:
        pass  # coluna já existe


# ══════════════════════════════════════════════════════════════
# VALIDAÇÃO
# ══════════════════════════════════════════════════════════════
def _is_bad(value) -> bool:
    if value is None:
        return True
    try:
        return math.isnan(float(value)) or math.isinf(float(value))
    except (TypeError, ValueError):
        return True


def clean_indicators(raw: dict) -> tuple[dict, bool]:
    """
    Sanitiza o dict de indicadores antes de salvar no banco.
    Campos desconhecidos (ex: MTF) são ignorados — só os do SENTINEL são salvos.
    Campos ausentes/inválidos recebem o valor sentinela correspondente.
    """
    cleaned, all_valid = {}, True
    for field, sentinel_val in SENTINEL.items():
        raw_val = raw.get(field)
        if _is_bad(raw_val):
            cleaned[field] = sentinel_val
            all_valid = False
        else:
            cleaned[field] = int(raw_val) if field == "score" else float(raw_val)
    return cleaned, all_valid


# ══════════════════════════════════════════════════════════════
# TRADES
# ══════════════════════════════════════════════════════════════
def log_trade_db(
    *,
    user_id: int,
    trade_ref: str,
    symbol: str,
    side: str,
    price: float,
    quantity: float        = 0.0,
    total: float           = 0.0,
    reason: str            = "",
    indicators: dict,
    indicators_valid: bool = True,
    timestamp: Optional[str] = None,
) -> int:
    if _is_bad(price) or price <= 0:
        raise ValueError(f"Preço inválido: {price!r}")
    if side not in ("BUY", "SELL"):
        raise ValueError(f"side deve ser 'BUY' ou 'SELL': {side!r}")

    ts  = timestamp or _now()
    sql = """
    INSERT INTO trades
        (user_id, timestamp, symbol, side, trade_ref, quantity, price, total, reason,
         rsi, ema20, ema50, ema200, atr_pct, adx, macd_hist, vol_ratio,
         bb_upper, candle_open, candle_close,
         h1_ema50, h1_ema200, h1_rsi, h1_slope, m15_ema20, m15_ema50, m15_slope,
         score, indicators_valid)
    VALUES
        (:user_id, :timestamp, :symbol, :side, :trade_ref, :quantity, :price, :total, :reason,
         :rsi, :ema20, :ema50, :ema200, :atr_pct, :adx, :macd_hist, :vol_ratio,
         :bb_upper, :candle_open, :candle_close,
         :h1_ema50, :h1_ema200, :h1_rsi, :h1_slope, :m15_ema20, :m15_ema50, :m15_slope,
         :score, :indicators_valid)
    """
    # Defaults para TODOS os campos — log_trade_db não deve depender do
    # caller (normalmente clean_indicators) ter preenchido cada chave.
    # Bug real: um dict de indicators incompleto ou vazio (ex: registro
    # manual de recuperação) sempre falhava aqui com "missing binding
    # parameter", porque só os campos MTF/adx tinham .get() com fallback.
    _defaults = {
        "rsi": 50.0, "ema20": 0.0, "ema50": 0.0, "ema200": 0.0,
        "atr_pct": 0.0, "macd_hist": 0.0, "vol_ratio": 1.0, "score": 0,
        "adx": 0.0, "bb_upper": 0.0, "open": 0.0, "close": 0.0,
        "h1_ema50": 0.0, "h1_ema200": 0.0, "h1_rsi": 50.0, "h1_slope": 0.0,
        "m15_ema20": 0.0, "m15_ema50": 0.0, "m15_slope": 0.0,
    }
    ind = {**_defaults, **(indicators or {})}

    params = {
        "user_id": user_id, "timestamp": ts, "symbol": symbol, "side": side,
        "trade_ref": trade_ref, "quantity": float(quantity), "price": float(price),
        "total": float(total), "reason": reason, "indicators_valid": int(indicators_valid),
        "rsi":          float(ind["rsi"]),
        "ema20":        float(ind["ema20"]),
        "ema50":        float(ind["ema50"]),
        "ema200":       float(ind["ema200"]),
        "atr_pct":      float(ind["atr_pct"]),
        "macd_hist":    float(ind["macd_hist"]),
        "vol_ratio":    float(ind["vol_ratio"]),
        "score":        int(ind["score"]),
        "adx":          float(ind["adx"]),
        "bb_upper":     float(ind["bb_upper"]),
        "candle_open":  float(ind["open"]),
        "candle_close": float(ind["close"]),
        "h1_ema50":     float(ind["h1_ema50"]),
        "h1_ema200":    float(ind["h1_ema200"]),
        "h1_rsi":       float(ind["h1_rsi"]),
        "h1_slope":     float(ind["h1_slope"]),
        "m15_ema20":    float(ind["m15_ema20"]),
        "m15_ema50":    float(ind["m15_ema50"]),
        "m15_slope":    float(ind["m15_slope"]),
    }
    with _write_lock, _get_conn() as conn:
        row_id = conn.execute(sql, params).lastrowid
    log.info("Trade inserido | user=%d id=%d ref=%s %s %s @ %.4f", user_id, row_id, trade_ref, side, symbol, price)
    return row_id


def log_audit(
    *,
    action: str,
    username: str = "",
    user_id: Optional[int] = None,
    result: str = "success",
    ip: str = "",
    user_agent: str = "",
    detail: str = "",
    timestamp: Optional[str] = None,
) -> int:
    """
    Registra um evento no audit_log (login, 2FA, alterações admin, etc).
    Chamado por _audit() em dashboard_server.py. Nunca deve lançar exceção
    fora daqui — quem chama (_audit) já envolve em try/except, mas mantemos
    esse contrato também aqui por segurança.
    """
    ts = timestamp or _now()
    sql = """
    INSERT INTO audit_log
        (timestamp, action, username, user_id, result, ip, user_agent, detail)
    VALUES
        (:timestamp, :action, :username, :user_id, :result, :ip, :user_agent, :detail)
    """
    params = {
        "timestamp": ts, "action": action, "username": username,
        "user_id": user_id, "result": result, "ip": ip,
        "user_agent": user_agent, "detail": detail,
    }
    with _write_lock, _get_conn() as conn:
        row_id = conn.execute(sql, params).lastrowid
    log.info("Audit | %s | user=%s result=%s ip=%s", action, username or user_id, result, ip)
    return row_id


def update_trade_result_db(
    *,
    trade_ref: str,
    user_id: int,
    pnl_pct: float,
    pnl_usd: float   = 0.0,
    exit_reason: str = "",
    closed_at: Optional[str] = None,
) -> bool:
    if _is_bad(pnl_pct):
        log.error("pnl_pct inválido (%r) trade_ref=%s.", pnl_pct, trade_ref)
        return False

    ts  = closed_at or _now()
    sql = """
    UPDATE trades
       SET pnl_pct=:pnl_pct, pnl_usd=:pnl_usd, result=:pnl_pct,
           exit_reason=:exit_reason, closed_at=:closed_at
     WHERE trade_ref=:trade_ref AND user_id=:user_id AND result IS NULL
    """
    with _write_lock, _get_conn() as conn:
        affected = conn.execute(sql, {
            "pnl_pct": float(pnl_pct), "pnl_usd": float(pnl_usd),
            "exit_reason": exit_reason, "closed_at": ts,
            "trade_ref": trade_ref, "user_id": user_id,
        }).rowcount
    if affected == 1:
        log.info("Trade fechado | user=%d ref=%s PnL=%.4f%%", user_id, trade_ref, pnl_pct)
        return True
    log.warning("Trade não atualizado | user=%d ref=%s (já fechado ou não encontrado)", user_id, trade_ref)
    return False


def get_open_trades(user_id: int, symbol: Optional[str] = None) -> list[dict]:
    user_id = int(user_id)  # Ensure user_id is integer for SQL query
    sql  = "SELECT * FROM trades WHERE result IS NULL AND user_id=? "
    args = [user_id]
    if symbol:
        sql += " AND symbol=?"
        args.append(symbol)
    with _get_conn() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY timestamp ASC", args).fetchall()]


def get_ml_dataset(user_id: int, exclude_sentinels: bool = True) -> list[dict]:
    sql = "SELECT * FROM trades WHERE result IS NOT NULL AND user_id=?"
    args = [user_id]
    if exclude_sentinels:
        sql += " AND indicators_valid=1"
    with _get_conn() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY timestamp ASC", args).fetchall()]


def get_all_trades(user_id: int) -> list[dict]:
    user_id = int(user_id)  # Ensure user_id is integer for SQL query
    with _get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM trades WHERE user_id=? ORDER BY timestamp DESC", (user_id,)
        ).fetchall()]


def compute_stats(history: list[dict]) -> dict:
    total = len(history)
    wins   = sum(1 for t in history if (t.get("result") or 0) > 0)
    losses = sum(1 for t in history if (t.get("result") or 0) < 0)
    closed = [t for t in history if t.get("result") is not None]
    total_pnl = sum(t.get("pnl_usd") or 0 for t in closed)
    return {
        "total_trades": total, "wins": wins, "losses": losses,
        "win_rate": round(wins / total * 100, 1) if total > 0 else 0,
        "total_pnl_usd": round(total_pnl, 2),
    }


# ── NOVA v6.5 ─────────────────────────────────────────────────────────────────
def get_last_trade_result(user_id: int, symbol: str) -> Optional[dict]:
    """
    Retorna o último trade FECHADO (SELL com exit_reason preenchido) do símbolo
    para o usuário, ordenado pelo mais recente.

    Usado pelo bot para detectar se a última operação foi um STOP e ativar
    o período de penalidade pós-STOP (score mínimo elevado por 60 min, RSI < 38).

    Retorna dict com:
        exit_reason : "STOP" | "TRAIL" | "TP_PARTIAL" | "BREAKEVEN"
        pnl_pct     : float
        pnl_usd     : float
        closed_at   : str ISO8601
    ou None se não houver histórico fechado para o símbolo.
    """
    # NOTA: o bot registra apenas side='BUY' e atualiza exit_reason no mesmo
    # registro via update_trade_result_db — nunca há registro SELL separado.
    sql = """
    SELECT exit_reason, pnl_pct, pnl_usd, closed_at
      FROM trades
     WHERE user_id=? AND symbol=?
       AND exit_reason IS NOT NULL AND result IS NOT NULL
     ORDER BY timestamp DESC
     LIMIT 1
    """
    with _get_conn() as conn:
        row = conn.execute(sql, (user_id, symbol)).fetchone()
    return dict(row) if row else None


# ══════════════════════════════════════════════════════════════
# POSITIONS
# ══════════════════════════════════════════════════════════════
def save_position(
    user_id: int,
    symbol: str,
    buy_price: float,
    quantity: float,
    max_price: float,
    mode: str              = "",
    trailing_active: bool  = False,
    tp_partial_done: bool  = False,
    trade_ref: Optional[str] = None,
    breakeven_active: bool = False,   # v6.5 — True quando stop foi movido para breakeven
    dynamic_stop: float    = 0.0,     # v6.5 — preço absoluto do stop calculado por ATR
) -> None:
    """
    Salva ou atualiza posição aberta no banco (UPSERT por user_id+symbol).

    breakeven_active e dynamic_stop são persistidos para sobreviver
    reinicializações do bot sem perder o estado de proteção de capital.
    """
    sql = """
    INSERT INTO positions
        (user_id, symbol, buy_price, quantity, max_price, mode,
         trailing_active, tp_partial_done, trade_ref,
         breakeven_active, dynamic_stop, opened_at, updated_at)
    VALUES
        (:user_id, :symbol, :buy_price, :quantity, :max_price, :mode,
         :trailing_active, :tp_partial_done, :trade_ref,
         :breakeven_active, :dynamic_stop, :opened_at, :updated_at)
    ON CONFLICT(user_id, symbol) DO UPDATE SET
        buy_price=excluded.buy_price,
        quantity=excluded.quantity,
        max_price=excluded.max_price,
        mode=excluded.mode,
        trailing_active=excluded.trailing_active,
        tp_partial_done=excluded.tp_partial_done,
        trade_ref=excluded.trade_ref,
        breakeven_active=excluded.breakeven_active,
        dynamic_stop=excluded.dynamic_stop,
        updated_at=excluded.updated_at
        -- opened_at NUNCA aparece no DO UPDATE SET acima — por isso, em
        -- updates (posição já existente), o valor original é preservado
        -- automaticamente. Só é gravado na criação (INSERT) da linha.
    """
    with _write_lock, _get_conn() as conn:
        conn.execute(sql, {
            "user_id":          user_id,
            "symbol":           symbol,
            "buy_price":        float(buy_price),
            "quantity":         float(quantity),
            "max_price":        float(max_price),
            "mode":             mode,
            "trailing_active":  int(trailing_active),
            "tp_partial_done":  int(tp_partial_done),
            "trade_ref":        trade_ref,
            "breakeven_active": int(breakeven_active),
            "dynamic_stop":     float(dynamic_stop),
            # SEMPRE fornecido explicitamente — não depende do DEFAULT da
            # coluna, que está ausente/quebrado em bancos antigos onde
            # opened_at foi adicionada sem um default funcional.
            "opened_at":        _now(),
            "updated_at":       _now(),
        })


def get_position(user_id: int, symbol: str) -> Optional[dict]:
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM positions WHERE user_id=? AND symbol=?", (user_id, symbol)
        ).fetchone()
    if row:
        d = dict(row)
        d["trailing_active"]  = bool(d["trailing_active"])
        d["tp_partial_done"]  = bool(d["tp_partial_done"])
        d["breakeven_active"] = bool(d.get("breakeven_active", 0))  # v6.5
        d["dynamic_stop"]     = float(d.get("dynamic_stop", 0.0))   # v6.5
        return d
    return None


def get_all_positions(user_id: int) -> dict:
    """
    Retorna todas as posições abertas do usuário como dict keyed por symbol.

    v6.5: inclui breakeven_active e dynamic_stop em cada posição,
    permitindo que o bot retome o estado correto de proteção após restart.
    """
    with _get_conn() as conn:
        rows = conn.execute("SELECT * FROM positions WHERE user_id=?", (user_id,)).fetchall()
    result = {}
    for row in rows:
        d = dict(row)
        symbol = d.pop("symbol")
        d.pop("user_id", None)
        d["trailing_active"]  = bool(d["trailing_active"])
        d["tp_partial_done"]  = bool(d["tp_partial_done"])
        d["breakeven_active"] = bool(d.get("breakeven_active", 0))  # v6.5
        d["dynamic_stop"]     = float(d.get("dynamic_stop", 0.0))   # v6.5
        result[symbol] = d
    return result


def delete_position(user_id: int, symbol: str) -> None:
    with _write_lock, _get_conn() as conn:
        conn.execute("DELETE FROM positions WHERE user_id=? AND symbol=?", (user_id, symbol))
    log.info("Posição removida | user=%d %s", user_id, symbol)


# ══════════════════════════════════════════════════════════════
# USERS
# ══════════════════════════════════════════════════════════════
def upsert_user(username: str, password_hash: str) -> None:
    sql = """
    INSERT INTO users (username, password_hash)
    VALUES (:username, :password_hash)
    ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash
    """
    with _write_lock, _get_conn() as conn:
        conn.execute(sql, {"username": username, "password_hash": password_hash})


def get_user(username: str) -> Optional[dict]:
    with _get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int) -> Optional[dict]:
    with _get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None


def update_last_login(username: str) -> None:
    with _write_lock, _get_conn() as conn:
        conn.execute("UPDATE users SET last_login=? WHERE username=?", (_now(), username))


# ══════════════════════════════════════════════════════════════
# MIGRAÇÃO PARA MULTIUSUÁRIO
# ══════════════════════════════════════════════════════════════

def get_api_credentials(user_id: int) -> Optional[dict]:
    """
    Retorna credenciais descriptografadas do usuário da tabela api_credentials.
    Sempre pega a linha mais recente (ORDER BY updated_at DESC) para evitar
    retornar tokens legados/corrompidos em caso de duplicatas.
    """
    from app.security import decrypt_credential
    with _get_conn() as conn:
        row = conn.execute(
            """SELECT api_key, secret_key FROM api_credentials
               WHERE user_id=?
               ORDER BY updated_at DESC
               LIMIT 1""",
            (user_id,)
        ).fetchone()

        if not row or not row["api_key"]:
            return None

        try:
            api_key    = decrypt_credential(row["api_key"])
            secret_key = decrypt_credential(row["secret_key"] or "")
            if not api_key:
                log.warning(f"[credentials] api_key vazia após decrypt para user {user_id}")
                return None
            return {"api_key": api_key, "secret_key": secret_key}
        except Exception as e:
            log.warning(f"[credentials] falha ao descriptografar para user {user_id}: {e}")
            return None


# ══════════════════════════════════════════════════════════════
# SUPORTE — TICKETS
# ══════════════════════════════════════════════════════════════

TICKET_CATEGORIES = ["bug", "duvida", "financeiro", "seguranca", "sugestao", "outro"]
TICKET_STATUSES   = ["aberto", "em_andamento", "resolvido", "fechado"]
TICKET_PRIORITIES = ["baixa", "normal", "alta", "urgente"]


def create_ticket(user_id: int, subject: str, message: str,
                   category: str = "outro", priority: str = "normal") -> int:
    """
    Cria um novo ticket de suporte com a primeira mensagem.
    Retorna o id do ticket criado.
    """
    if category not in TICKET_CATEGORIES:
        category = "outro"
    if priority not in TICKET_PRIORITIES:
        priority = "normal"

    with _write_lock, _get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO support_tickets (user_id, subject, category, priority)
               VALUES (?, ?, ?, ?)""",
            (user_id, subject.strip()[:200], category, priority)
        )
        ticket_id = cur.lastrowid
        conn.execute(
            """INSERT INTO ticket_messages (ticket_id, sender_id, is_admin, message)
               VALUES (?, ?, 0, ?)""",
            (ticket_id, user_id, message.strip())
        )
    log.info(f"[ticket] criado #{ticket_id} por user={user_id} categoria={category}")
    return ticket_id


def delete_ticket(ticket_id: int) -> bool:
    """
    Exclui um ticket e todas as suas mensagens.
    A checagem de dono/admin é responsabilidade do caller (rota Flask) —
    esta função só executa o delete, sem validar permissão.
    Retorna True se algum ticket foi de fato excluído.
    """
    with _write_lock, _get_conn() as conn:
        conn.execute("DELETE FROM ticket_messages WHERE ticket_id = ?", (ticket_id,))
        cur = conn.execute("DELETE FROM support_tickets WHERE id = ?", (ticket_id,))
        deleted = cur.rowcount > 0
    if deleted:
        log.info(f"[ticket] excluído #{ticket_id}")
    return deleted


def get_tickets(user_id: Optional[int] = None, status: Optional[str] = None,
                 limit: int = 100) -> list[dict]:
    """
    Lista tickets. Se user_id for None, retorna de TODOS os usuários (uso admin).
    Inclui username e contagem de mensagens não lidas pelo admin.
    """
    query = """
        SELECT t.*, u.username,
               (SELECT COUNT(*) FROM ticket_messages m WHERE m.ticket_id = t.id) as msg_count,
               (SELECT message FROM ticket_messages m WHERE m.ticket_id = t.id ORDER BY m.created_at DESC LIMIT 1) as last_message
        FROM support_tickets t
        JOIN users u ON u.id = t.user_id
        WHERE 1=1
    """
    params = []
    if user_id is not None:
        query += " AND t.user_id = ?"
        params.append(user_id)
    if status is not None:
        query += " AND t.status = ?"
        params.append(status)
    query += " ORDER BY CASE t.priority WHEN 'urgente' THEN 0 WHEN 'alta' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END, t.updated_at DESC LIMIT ?"
    params.append(limit)

    with _get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_ticket(ticket_id: int) -> Optional[dict]:
    """Retorna um ticket com todas as mensagens (thread completa)."""
    with _get_conn() as conn:
        ticket = conn.execute(
            """SELECT t.*, u.username
               FROM support_tickets t
               JOIN users u ON u.id = t.user_id
               WHERE t.id = ?""",
            (ticket_id,)
        ).fetchone()
        if not ticket:
            return None

        messages = conn.execute(
            """SELECT m.*, u.username as sender_username
               FROM ticket_messages m
               JOIN users u ON u.id = m.sender_id
               WHERE m.ticket_id = ?
               ORDER BY m.created_at ASC""",
            (ticket_id,)
        ).fetchall()

        result = dict(ticket)
        result["messages"] = [dict(m) for m in messages]
        return result


def add_ticket_message(ticket_id: int, sender_id: int, message: str, is_admin: bool = False) -> None:
    """Adiciona uma mensagem a um ticket existente e atualiza o updated_at."""
    with _write_lock, _get_conn() as conn:
        conn.execute(
            """INSERT INTO ticket_messages (ticket_id, sender_id, is_admin, message)
               VALUES (?, ?, ?, ?)""",
            (ticket_id, sender_id, int(is_admin), message.strip())
        )
        conn.execute(
            "UPDATE support_tickets SET updated_at = ? WHERE id = ?",
            (_now(), ticket_id)
        )
    log.info(f"[ticket] mensagem adicionada #{ticket_id} por user={sender_id} admin={is_admin}")


def update_ticket_status(ticket_id: int, status: str) -> bool:
    """Atualiza o status de um ticket. Retorna True se encontrou e atualizou."""
    if status not in TICKET_STATUSES:
        return False
    with _write_lock, _get_conn() as conn:
        cur = conn.execute(
            "UPDATE support_tickets SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), ticket_id)
        )
        return cur.rowcount > 0


def get_open_tickets_count() -> int:
    """Conta tickets não resolvidos (para badge no painel admin)."""
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM support_tickets WHERE status IN ('aberto', 'em_andamento')"
        ).fetchone()
        return row[0] if row else 0


#def migrate_to_multiuser(owner_username: str = "darkpsy") -> dict:
#    """
#    Associa todos os trades/posições sem user_id ao usuário owner_username.
#    Rode UMA VEZ com o bot parado: python -c "from app.database.db_manager import *; init_db(); print(migrate_to_multiuser('darkpsy'))"
#    """
#    with _get_conn() as conn:
#        row = conn.execute("SELECT id FROM users WHERE username=?", (owner_username,)).fetchone()
#        if not row:
#            return {"error": f"Usuário '{owner_username}' não encontrado."}
#        owner_id = row["id"]

#    results = {}
#    with _write_lock, _get_conn() as conn:
#        r = conn.execute("UPDATE trades    SET user_id=? WHERE user_id IS NULL", (owner_id,))
#        results["trades_migrados"] = r.rowcount
#        r = conn.execute("UPDATE positions SET user_id=? WHERE user_id IS NULL", (owner_id,))
#        results["positions_migradas"] = r.rowcount

#    results["owner"] = f"{owner_username} (id={owner_id})"
#    log.info("Migração multiusuário: %s", results)
#    return results


# ══════════════════════════════════════════════════════════════
# MIGRAÇÃO LEGACY (CSV/JSON → banco)
# ══════════════════════════════════════════════════════════════
#def migrate_all(owner_username: str = "darkpsy") -> dict:
#    base_dir = Path(_DATABASE_DIR)
#    owner    = get_user(owner_username)
#    if not owner:
#        return {"error": f"Usuário '{owner_username}' não encontrado. Crie-o primeiro."}
#    owner_id = owner["id"]
#    return {
#        "trades":    _migrate_csv(base_dir / "trade_history.csv", owner_id),
#        "positions": _migrate_positions(base_dir / "positions.json", owner_id),
#        "users":     _migrate_users(base_dir / "users.json"),
#    }


#def _migrate_csv(path: Path, owner_id: int) -> str:
#    if not path.exists():
#        return f"IGNORADO ({path} não encontrado)"
#    inserted = skipped = 0
#    pairs: list[dict] = []
#    with open(path, newline="", encoding="utf-8") as f:
#        rows = list(csv.DictReader(f))
#    for row in rows:
#        side = row["Side"].strip().upper()
#        if side == "BUY":
#            pairs.append(row)
#        elif side == "SELL" and pairs:
#            buy_row  = pairs.pop()
#            trade_ref = "CSV-" + buy_row["Timestamp"].replace(" ", "T").translate(str.maketrans("", "", "-:"))
#            clean, _ = clean_indicators({})
#            try:
#                log_trade_db(user_id=owner_id, trade_ref=trade_ref, symbol=buy_row["Symbol"].strip(),
#                             side="BUY", price=float(buy_row["Price"]),
#                             quantity=float(buy_row["Quantity"]), total=float(buy_row["Total"]),
#                             reason=buy_row.get("Reason", "").strip(),
#                             indicators=clean, indicators_valid=False,
#                             timestamp=buy_row["Timestamp"].strip().replace(" ", "T") + "Z")
#                pnl_str = row.get("PnL%", "").strip().replace("%", "").replace("+", "")
#                update_trade_result_db(user_id=owner_id, trade_ref=trade_ref,
#                                      pnl_pct=float(pnl_str) if pnl_str else 0.0,
#                                       exit_reason=row.get("Reason", "").strip())
#                inserted += 1
#            except sqlite3.IntegrityError:
#                skipped += 1
#    return f"{inserted} trades, {skipped} ignorados"


#def _migrate_positions(path: Path, owner_id: int) -> str:
#    if not path.exists():
#        return f"IGNORADO ({path} não encontrado)"
#    with open(path, encoding="utf-8") as f:
#        data = json.load(f)
#    for symbol, pos in data.items():
#        save_position(user_id=owner_id, symbol=symbol,
#                      buy_price=pos.get("buy_price", 0.0),
#                      quantity=pos.get("quantity", 0.0),
#                      max_price=pos.get("max_price", pos.get("buy_price", 0.0)),
#                      mode=pos.get("mode", ""),
#                      trailing_active=bool(pos.get("trailing_active", False)),
#                      tp_partial_done=bool(pos.get("tp_partial_done", False)))
#    return f"{len(data)} posições migradas"


#def _migrate_users(path: Path) -> str:
#    if not path.exists():
#        return f"IGNORADO ({path} não encontrado)"
#    with open(path, encoding="utf-8") as f:
#        data = json.load(f)
#    for username, password_hash in data.items():
#        upsert_user(username, password_hash)
#    return f"{len(data)} usuários migrados"


#if __name__ == "__main__":
#    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
#    init_db()
#    print("\n── Migração multiusuário ──────────────────────")
#    print(migrate_to_multiuser("darkpsy"))
#    print("\n── Migração legacy (CSV/JSON) ──────────────────")
#    results = migrate_all("darkpsy")
#    for k, v in results.items():
#        print(f"  {k}: {v}")
#    print("\nConcluído.")
