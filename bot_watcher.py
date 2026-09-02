# ==============================================================================
# bot_watcher.py — Gerenciador de processos do AmtechBot
# TRADER_BOT/bot_watcher.py
#
# IMPORTANTE: rodar como processo SEPARADO do Flask:
#   Terminal 1: python run.py
#   Terminal 2: python bot_watcher.py
#
# NÃO iniciar como thread dentro do run.py — causa lock no banco SQLite.
#
# CORREÇÕES v2:
#   ❌ → ✅  WAL mode + busy_timeout ativados — elimina 'database is locked'
#   ❌ → ✅  Lê api_credentials (não users.api_key) — compatível com migração
#   ⚠️ → ✅  stderr redirecionado para arquivo de log (evita deadlock de buffer)
#   ⚠️ → ✅  busy_timeout=10000ms — SQLite espera até 10s antes de dar erro
#   ⚠️ → ✅  Usa python do sistema (não do Hermes) — evita ModuleNotFoundError
# ==============================================================================

import logging
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# ── Caminhos ──────────────────────────────────────────────────────────────────
ROOT_DIR   = Path(__file__).parent
DB_PATH    = ROOT_DIR / "app" / "database" / "trading_bot.db"
BOT_SCRIPT = ROOT_DIR / "app" / "bot" / "bot_v6.py"
LOG_DIR    = ROOT_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ── Logging ───────────────────────────────────────────────────────────────────
def _setup_logger() -> logging.Logger:
    lg = logging.getLogger("watcher")
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] watcher: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.FileHandler(LOG_DIR / "watcher.log", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg

logger = _setup_logger()

# ── Configuração ──────────────────────────────────────────────────────────────
WATCH_INTERVAL    = 30    # segundos entre ciclos
TERMINATE_TIMEOUT = 10    # segundos após SIGTERM antes de SIGKILL
MAX_BACKOFF       = 300   # backoff máximo (5 min)
BACKOFF_BASE      = 30    # backoff inicial após crash


@dataclass
class BotProcess:
    username:     str
    proc:         subprocess.Popen
    started_at:   float = field(default_factory=time.time)
    crash_count:  int   = 0
    next_allowed: float = 0.0

    def is_alive(self) -> bool:
        return self.proc.poll() is None

    def backoff_seconds(self) -> int:
        return min(BACKOFF_BASE * (2 ** self.crash_count), MAX_BACKOFF)


# ── Banco de dados ────────────────────────────────────────────────────────────
def _get_conn() -> sqlite3.Connection:
    """
    Abre conexão com WAL mode e busy_timeout.

    WAL mode: permite leituras simultâneas com escritas — elimina conflito
    com o dashboard (SQLAlchemy) e o bot (db_manager.py) que também usam WAL.

    busy_timeout=10000: SQLite aguarda até 10s quando encontra lock,
    em vez de falhar imediatamente.
    """
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def get_enabled_users() -> list[dict]:
    """
    Retorna usuários com bot_enabled=1 E credenciais válidas, buscando em
    api_credentials OU users.api_key (as duas tabelas coexistem no banco real —
    usuários antigos têm chaves em users, novos em api_credentials).
    """
    try:
        conn = _get_conn()

        try:
            rows = conn.execute("""
                SELECT DISTINCT u.username
                  FROM users u
                  LEFT JOIN api_credentials ac ON ac.user_id = u.id
                 WHERE u.bot_enabled = 1
                   AND u.is_active   = 1
                   AND (
                        (ac.api_key IS NOT NULL AND ac.api_key != ''
                         AND ac.secret_key IS NOT NULL AND ac.secret_key != '')
                     OR (u.api_key IS NOT NULL AND u.api_key != ''
                         AND u.secret_key IS NOT NULL AND u.secret_key != '')
                   )
            """).fetchall()
        except sqlite3.OperationalError:
            # Fallback: tabela api_credentials realmente não existe no schema
            logger.warning("Tabela api_credentials não encontrada — usando só users.api_key")
            rows = conn.execute("""
                SELECT username
                  FROM users
                 WHERE bot_enabled = 1
                   AND is_active   = 1
                   AND api_key     IS NOT NULL
                   AND api_key     != ''
                   AND secret_key  IS NOT NULL
                   AND secret_key  != ''
            """).fetchall()

        result = [dict(r) for r in rows]
        conn.close()
        return result

    except Exception as e:
        logger.error("Erro ao consultar banco: %s", e)
        return []


# ── Gerenciamento de processos ────────────────────────────────────────────────
# Python usado para subir os processos do bot. Definido explicitamente em vez
# de confiar em "python" do PATH (quebrou 2x: 1ª vez apontava pro Python do
# Hermes sem pandas, 2ª vez o "python" genérico do PATH também não era o
# venv certo — log real mostrou ModuleNotFoundError se repetindo e um
# usuário preso em crash-loop de backoff, aparecendo como "1/2 bots ativos"
# no Telegram). Ajuste esse caminho pro Python do MESMO venv onde você roda
# o bot manualmente e confirma que `import pandas` funciona.
BOT_PYTHON = os.environ.get("BOT_PYTHON") or sys.executable


def start_bot(username: str) -> subprocess.Popen | None:
    """
    Inicia o bot usando BOT_PYTHON (ver constante acima) — nunca "python" cru
    do PATH, que já causou ModuleNotFoundError duas vezes por apontar pro
    interpretador errado dependendo de quem/como o watcher é iniciado.
    """
    log_path = LOG_DIR / f"bot_{username}.log"
    try:
        with open(log_path, "a", encoding="utf-8", errors="replace") as log_file:
            proc = subprocess.Popen(
                [BOT_PYTHON, str(BOT_SCRIPT), "--user", username],
                stdout=log_file,
                stderr=log_file,
            )
        logger.info("🟢 Bot iniciado | user=%s | pid=%d | log=bot_%s.log",
                    username, proc.pid, username)
        return proc
    except Exception as e:
        logger.error("❌ Falha ao iniciar bot para '%s': %s", username, e)
        return None


def stop_bot(bp: BotProcess) -> None:
    if not bp.is_alive():
        return
    try:
        logger.info("🔴 Encerrando bot | user=%s | pid=%d", bp.username, bp.proc.pid)
        bp.proc.terminate()
        try:
            bp.proc.wait(timeout=TERMINATE_TIMEOUT)
            logger.info("✅ Bot encerrado | user=%s", bp.username)
        except subprocess.TimeoutExpired:
            logger.warning("⚠️ SIGTERM ignorado — SIGKILL | user=%s", bp.username)
            bp.proc.kill()
            bp.proc.wait()
    except Exception as e:
        logger.error("Erro ao encerrar bot '%s': %s", bp.username, e)


# ── Loop principal ────────────────────────────────────────────────────────────
def manage_bots() -> None:
    active: dict[str, BotProcess] = {}

    logger.info("=" * 50)
    logger.info("🤖 AmtechBot Watcher v2 iniciado")
    logger.info("   DB     : %s", DB_PATH)
    logger.info("   Bot    : %s", BOT_SCRIPT)
    logger.info("   Python : python (sistema, não Hermes)")
    logger.info("   Ciclo  : %ds", WATCH_INTERVAL)
    logger.info("=" * 50)

    while True:
        try:
            now          = time.time()
            enabled_rows = get_enabled_users()
            enabled_set  = {r["username"] for r in enabled_rows}

            # 1. Detecta crashes
            for username, bp in list(active.items()):
                if not bp.is_alive():
                    exit_code = bp.proc.returncode
                    bp.crash_count += 1
                    backoff = bp.backoff_seconds()
                    bp.next_allowed = now + backoff
                    logger.warning(
                        "💀 Bot crashou | user=%s | exit=%d | crash#%d | restart em %ds",
                        username, exit_code, bp.crash_count, backoff
                    )

            # 2. Sobe bots faltando
            for row in enabled_rows:
                username = row["username"]
                bp = active.get(username)

                if bp is None:
                    proc = start_bot(username)
                    if proc:
                        active[username] = BotProcess(username=username, proc=proc)

                elif not bp.is_alive():
                    if now >= bp.next_allowed:
                        logger.info("🔄 Reiniciando | user=%s | crash#%d", username, bp.crash_count)
                        proc = start_bot(username)
                        if proc:
                            bp.proc       = proc
                            bp.started_at = now
                    else:
                        remaining = int(bp.next_allowed - now)
                        logger.info("⏳ Backoff | user=%s | %ds restantes", username, remaining)

                elif bp.crash_count > 0 and (now - bp.started_at) > 300:
                    # Uptime estável por 5min — reseta o contador de crash
                    # para não acumular backoff exponencial indefinidamente
                    logger.info("✅ Uptime estável (5min) — reset crash_count | user=%s", username)
                    bp.crash_count = 0

            # 3. Encerra bots desabilitados
            for username in list(active.keys()):
                if username not in enabled_set:
                    logger.info("🔕 Desabilitado — encerrando | user=%s", username)
                    stop_bot(active[username])
                    del active[username]

            # 4. Status
            alive_count = sum(1 for bp in active.values() if bp.is_alive())
            logger.info("📊 ativos=%d/%d | próximo ciclo em %ds",
                        alive_count, len(active), WATCH_INTERVAL)

        except KeyboardInterrupt:
            logger.info("⛔ Watcher encerrado — parando todos os bots...")
            for bp in active.values():
                stop_bot(bp)
            logger.info("✅ Todos os bots encerrados.")
            break
        except Exception as e:
            logger.exception("❌ Erro inesperado: %s", e)

        time.sleep(WATCH_INTERVAL)


if __name__ == "__main__":
    manage_bots()