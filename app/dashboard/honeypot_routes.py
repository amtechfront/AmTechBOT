"""
honeypot_routes.py — Camada de detecção (honeypot)
TRADER_BOT/app/dashboard/honeypot_routes.py

Registra rotas-isca que nenhum usuário legítimo jamais acessaria
(paths clássicos de scanners automatizados: wp-admin, .env, phpmyadmin, etc).
Qualquer requisição a essas rotas é, por definição, maliciosa — então:
  1. É logada em `honeypot_hits` (IP, path, user-agent, timestamp)
  2. O IP é bloqueado imediatamente via o mesmo mecanismo de rate-limit
     progressivo usado no login (_register_failed), sem esperar 5 tentativas
  3. Retorna uma resposta genérica (404 ou fake-login) — nunca revela
     que é um honeypot

Registre no dashboard_server.py:
    from app.dashboard.honeypot_routes import honeypot_bp
    app.register_blueprint(honeypot_bp)
"""

import logging
from flask import Blueprint, request, current_app, abort

log = logging.getLogger(__name__)

honeypot_bp = Blueprint("honeypot", __name__)

# Paths clássicos de scanners/bots — CMS, painéis de config, VCS exposto, etc.
_DECOY_PATHS = [
    "/wp-admin",
    "/wp-admin/",
    "/wp-login.php",
    "/wp-content/plugins",
    "/xmlrpc.php",
    "/phpmyadmin",
    "/phpMyAdmin",
    "/pma",
    "/.env",
    "/.env.backup",
    "/.git/config",
    "/.git/HEAD",
    "/config.php",
    "/config.json.bak",
    "/admin.php",
    "/administrator",
    "/administrator/index.php",
    "/server-status",
    "/actuator/env",
    "/.aws/credentials",
    "/api/v1/admin",
    "/vendor/phpunit/phpunit/src/Util/PHP/eval-stdin.php",
]


def _get_register_failed():
    """Import tardio só do helper de rate-limit."""
    from app.dashboard.dashboard_server import _register_failed
    return _register_failed


def _get_db():
    """
    Pega a instância SQLAlchemy vinculada ao app Flask REALMENTE em execução,
    via current_app — em vez de importar `db` de dashboard_server.py, que
    pode ser um objeto de uma segunda cópia do módulo (carregada sob outro
    caminho de import), nunca vinculada via init_app() ao app rodando.
    Esse padrão funciona igual com SQLite e Postgres — só troca a
    connection string no .env quando migrar, nada de código muda aqui.
    """
    return current_app.extensions["sqlalchemy"]


def _client_ip() -> str:
    ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"
    return ip.split(",")[0].strip()


def _write_hit(ip: str, path: str, ua: str) -> None:
    db = _get_db()
    db.session.execute(
        db.text("""INSERT INTO honeypot_hits (ip, path, user_agent)
                   VALUES (:ip, :path, :ua)"""),
        {"ip": ip, "path": path, "ua": ua}
    )
    db.session.commit()


def _log_honeypot_hit(path: str) -> None:
    ip = _client_ip()
    ua = (request.headers.get("User-Agent") or "unknown")[:255]

    log.warning(f"[honeypot] acesso a rota-isca: path={path} ip={ip} ua={ua}")

    # Os dois passos abaixo são independentes: se a gravação no banco falhar,
    # o bloqueio de IP ainda tem que acontecer, e vice-versa.
    try:
        _write_hit(ip, path, ua)
    except Exception as exc:
        log.warning(f"[honeypot] falha ao gravar hit no banco ({path}): {exc}")

    try:
        register_failed = _get_register_failed()
        # Bloqueio imediato — não existe cenário legítimo pra essas rotas,
        # então pulamos direto pro limiar de bloqueio progressivo (5 chamadas
        # simuladas força o bloqueio de 5min já na primeira tentativa real).
        for _ in range(5):
            register_failed(ip)
    except Exception as exc:
        log.warning(f"[honeypot] falha ao bloquear IP ({path}): {exc}")


@honeypot_bp.route("/wp-admin", methods=["GET", "POST"])
@honeypot_bp.route("/wp-admin/", methods=["GET", "POST"])
@honeypot_bp.route("/wp-login.php", methods=["GET", "POST"])
@honeypot_bp.route("/xmlrpc.php", methods=["GET", "POST"])
@honeypot_bp.route("/phpmyadmin", methods=["GET", "POST"])
@honeypot_bp.route("/phpMyAdmin", methods=["GET", "POST"])
@honeypot_bp.route("/pma", methods=["GET", "POST"])
@honeypot_bp.route("/.env", methods=["GET", "POST"])
@honeypot_bp.route("/.env.backup", methods=["GET", "POST"])
@honeypot_bp.route("/.git/config", methods=["GET", "POST"])
@honeypot_bp.route("/.git/HEAD", methods=["GET", "POST"])
@honeypot_bp.route("/config.php", methods=["GET", "POST"])
@honeypot_bp.route("/config.json.bak", methods=["GET", "POST"])
@honeypot_bp.route("/admin.php", methods=["GET", "POST"])
@honeypot_bp.route("/administrator", methods=["GET", "POST"])
@honeypot_bp.route("/administrator/index.php", methods=["GET", "POST"])
@honeypot_bp.route("/server-status", methods=["GET", "POST"])
@honeypot_bp.route("/actuator/env", methods=["GET", "POST"])
@honeypot_bp.route("/.aws/credentials", methods=["GET", "POST"])
@honeypot_bp.route("/api/v1/admin", methods=["GET", "POST"])
def _decoy_catch_all():
    _log_honeypot_hit(request.path)
    # 404 genérico — não revela que a rota existe/é monitorada
    abort(404)
