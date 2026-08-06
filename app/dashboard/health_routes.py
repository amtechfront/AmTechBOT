# ==============================================================================
# health_routes.py — Health check (Fase 2 — Observabilidade)
# Localização: TRADER_BOT/app/dashboard/health_routes.py
#
# Endpoint /health, sem autenticação — é assim que ferramentas de
# monitoramento externo (uptime checkers, load balancer, ou o watchdog da
# Fase 4 deste roadmap) verificam a saúde do sistema, e elas não têm
# sessão de login. Por isso a resposta é deliberadamente enxuta: só
# booleans e contagens, nunca username, path interno, stack trace ou
# qualquer coisa que ajude reconhecimento de um atacante.
#
# Verifica três coisas, na ordem do incidente real que já te mordeu
# (bot_watcher.py parado sem ninguém saber até o prejuízo aparecer):
#   1. Banco responde a uma query trivial
#   2. Redis responde (se configurado — rate limiting depende dele)
#   3. Nº de usuários com bot_enabled=1 no banco bate com o nº de
#      processos bot_v6.py realmente rodando no sistema
#
# Registre no dashboard_server.py, junto dos outros blueprints:
#     from app.dashboard.health_routes import health_bp
#     app.register_blueprint(health_bp)
# ==============================================================================

import logging

import psutil
from flask import Blueprint, jsonify, current_app

log = logging.getLogger(__name__)

health_bp = Blueprint("health", __name__)


def _get_db():
    """Mesmo padrão usado em admin_routes.py / honeypot_routes.py — pega a
    instância SQLAlchemy vinculada ao app real via current_app, nunca um
    import direto que possa apontar pra uma segunda cópia do módulo."""
    from flask_sqlalchemy import SQLAlchemy
    for ext in current_app.extensions.values():
        if isinstance(ext, SQLAlchemy):
            return ext
    return None


def _expected_bots_running() -> int:
    """Quantos usuários têm bot_enabled=1 agora — é isso que bot_watcher.py
    deveria estar mantendo rodando."""
    db = _get_db()
    if db is None:
        raise RuntimeError("SQLAlchemy não encontrado nas extensões do app.")
    row = db.session.execute(
        db.text("SELECT COUNT(*) FROM users WHERE bot_enabled = 1")
    ).fetchone()
    return int(row[0]) if row else 0


def _actual_bots_running() -> int:
    """
    Conta processos bot_v6.py realmente vivos no sistema, via psutil —
    mesma biblioteca já usada em admin_routes.py (_system_stats), então
    não introduz dependência nova.

    Cada processo do bot é subido pelo bot_watcher.py com `--user <nome>`
    (ver docstring de admin_routes.bot_start) — contar linhas de cmdline
    que mencionam bot_v6.py é uma forma robusta de contar sem depender de
    o watcher expor um PID em algum lugar.
    """
    count = 0
    for proc in psutil.process_iter(["cmdline"]):
        try:
            cmdline = proc.info.get("cmdline") or []
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if any("bot_v6.py" in str(part) for part in cmdline):
            count += 1
    return count


def _check_database() -> bool:
    try:
        from app.database.db_manager import check_db_alive
        return check_db_alive()
    except Exception as e:
        log.error("[health] falha ao checar banco: %s", e)
        return False


def _check_redis() -> tuple[bool, bool]:
    """
    Retorna (configurado, respondendo).
    Redis é opcional no seu setup atual (rate-limit degrada de forma
    graciosa se ausente, conforme dashboard_server.py) — então "não
    configurado" não deve contar como falha de saúde, só é reportado
    para visibilidade.
    """
    try:
        from app.dashboard.dashboard_server import redis_client
    except Exception:
        return False, False
    if redis_client is None:
        return False, False
    try:
        redis_client.ping()
        return True, True
    except Exception as e:
        log.warning("[health] Redis configurado mas não respondeu: %s", e)
        return True, False


@health_bp.route("/health", methods=["GET"])
def health():
    db_ok = _check_database()

    redis_configured, redis_ok = _check_redis()

    bots_expected = None
    bots_running = None
    bots_match = True
    try:
        bots_expected = _expected_bots_running()
        bots_running = _actual_bots_running()
        # Só marca mismatch se tem MENOS processos rodando que o esperado —
        # o inverso (mais processos que usuários habilitados) pode ser só
        # um restart em andamento, não é o incidente que queremos capturar.
        bots_match = bots_running >= bots_expected
    except Exception as e:
        log.error("[health] falha ao checar processos de bot: %s", e)
        bots_match = False

    # Critério de status:
    #   down     -> banco fora do ar (nada funciona sem banco)
    #   degraded -> Redis configurado mas fora do ar, OU bots faltando
    #   ok       -> resto
    if not db_ok:
        status = "down"
        http_code = 503
    elif (redis_configured and not redis_ok) or not bots_match:
        status = "degraded"
        http_code = 200
    else:
        status = "ok"
        http_code = 200

    payload = {
        "status": status,
        "checks": {
            "database": db_ok,
            "redis": {
                "configured": redis_configured,
                "ok": redis_ok,
            },
            "bots": {
                "expected": bots_expected,
                "running": bots_running,
                "match": bots_match,
            },
        },
    }
    return jsonify(payload), http_code
