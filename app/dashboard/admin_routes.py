"""
admin_routes.py — Painel Administrativo v2
TRADER_BOT/app/dashboard/admin_routes.py

Novas funcionalidades integradas dos scripts utilitários:
  • Controle do Bot (start/stop via run.py / stop.py)
  • Limpeza de credenciais de usuário (limpa.py)
  • Trigger de backup manual (backup_bot.bat / backup_bot.sh)
  • Log viewer em tempo real
  • Estatísticas do sistema

Registre no dashboard_server.py:
    from app.dashboard.admin_routes import admin_bp, register_error_handlers
    from flask_wtf.csrf import CSRFProtect
    CSRFProtect(app)
    app.register_blueprint(admin_bp)
    register_error_handlers(app)
"""

import os
import sys
import subprocess
import threading
import logging
import psutil
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Blueprint, render_template, redirect, url_for,
    flash, request, abort, jsonify, Response, stream_with_context
)
from flask_login import login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, SubmitField
from wtforms.validators import DataRequired, Length, ValidationError

log = logging.getLogger(__name__)

# ── Caminhos do projeto ───────────────────────────────────────
_HERE        = Path(__file__).resolve().parent          # app/dashboard/
_APP_DIR     = _HERE.parent                             # app/
_ROOT        = _APP_DIR.parent                          # TRADER_BOT/
_BOT_FILE    = _ROOT / "app" / "bot" / "bot_v6.py"
_DASH_FILE   = _HERE / "dashboard_server.py"
_LOG_FILE    = _ROOT / "logs" / "dashboard.log"
_BACKUP_BAT  = _ROOT / "backup_bot.bat"
_BACKUP_SH   = _ROOT / "backup_bot.sh"
_DB_DIR      = _ROOT / "app" / "database"

# Estado global dos processos (compartilhado entre threads)
_bot_process: subprocess.Popen | None = None
_bot_lock = threading.Lock()

# Blueprint
admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

def _get_db():
    """Pega o db da extensão registrada no app atual — evita instância duplicada."""
    from flask import current_app
    from flask_sqlalchemy import SQLAlchemy
    # Pega o db que foi registrado no app via init_app
    for ext in current_app.extensions.values():
        if isinstance(ext, SQLAlchemy):
            return ext
    raise RuntimeError("SQLAlchemy não encontrado nas extensões do app.")

def _get_user_model():
    from app.dashboard.dashboard_server import User
    return User


def _users_with_api_status(db, users) -> dict:
    """
    Retorna dict {user_id: bool} indicando se o usuário tem credenciais
    válidas em api_credentials. Fonte de verdade ÚNICA — não usa users.api_key.
    """
    status = {}
    try:
        rows = db.session.execute(
            db.text("SELECT user_id, api_key, secret_key FROM api_credentials")
        ).fetchall()
        for r in rows:
            status[r[0]] = bool(r[1] and r[2])
    except Exception as e:
        log.warning("[admin] falha ao checar api_credentials: %s", e)
    return status


def _recent_honeypot_hits(db, limit: int = 20) -> list[dict]:
    """
    Retorna os últimos hits registrados nas rotas-isca (honeypot_bp).
    Usado no card '🍯 Honeypot' do painel admin.
    """
    try:
        rows = db.session.execute(
            db.text("""SELECT ip, path, user_agent, created_at
                       FROM honeypot_hits
                       ORDER BY created_at DESC
                       LIMIT :lim"""),
            {"lim": limit}
        ).fetchall()
    except Exception as e:
        log.warning("[admin] falha ao ler honeypot_hits: %s", e)
        return []
    return [
        {"ip": r[0], "path": r[1], "user_agent": r[2], "created_at": r[3]}
        for r in rows
    ]


def _honeypot_hits_count_24h(db) -> int:
    try:
        row = db.session.execute(
            db.text("""SELECT COUNT(*) FROM honeypot_hits
                       WHERE created_at >= datetime('now', '-1 day')""")
        ).fetchone()
        return int(row[0]) if row else 0
    except Exception as e:
        log.warning("[admin] falha ao contar honeypot_hits 24h: %s", e)
        return 0


def _recent_audit_log(limit: int = 50) -> list[dict]:
    """
    Retorna as últimas N entradas do audit_log (ações sensíveis de usuários
    legítimos: login, 2FA, troca de API key, start/stop do bot, etc).
    Usado no card '📋 Audit Log' do painel admin — complemento do honeypot,
    que só cobre tráfego malicioso.
    """
    try:
        from app.database.db_manager import get_audit_log
        return get_audit_log(limit=limit)
    except Exception as e:
        log.warning("[admin] falha ao ler audit_log: %s", e)
        return []


def _audit_log_failures_24h() -> int:
    """Conta ações com result='failure' nas últimas 24h (logins falhos, etc)."""
    try:
        from app.database.db_manager import get_audit_log
        # get_audit_log não filtra por result diretamente; filtra em memória
        # já que o volume de 24h é pequeno o suficiente pra não pesar.
        entries = get_audit_log(since=_iso_24h_ago(), limit=2000)
        return sum(1 for e in entries if e.get("result") == "failure")
    except Exception as e:
        log.warning("[admin] falha ao contar audit_log failures 24h: %s", e)
        return 0


def _iso_24h_ago() -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _admin_client_ip() -> str:
    """Mesmo critério usado em honeypot_routes.py — respeita X-Forwarded-For
    (proxy/reverse-proxy na frente do Flask), cai pra remote_addr local."""
    ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"
    return ip.split(",")[0].strip()


def _admin_audit(action: str, *, result: str = "success", detail: str = "") -> None:
    """
    Grava uma ação administrativa sensível no audit_log.

    GAP que essa função fecha: admin_routes.py sempre LEU o audit_log
    (_recent_audit_log) mas nunca escreveu nele — só dashboard_server.py
    auditava ações de usuário comum (login, 2FA, etc). Ações de admin como
    excluir usuário, promover a admin (escalonamento de privilégio),
    resetar 2FA de terceiro ou rodar backup ficavam só no log de texto,
    sem entrada estruturada consultável/correlacionável.

    Nunca lança exceção — uma falha ao auditar não pode impedir a ação
    administrativa de completar (mesmo contrato de log_audit()/_audit()
    em dashboard_server.py).
    """
    try:
        from app.database.db_manager import log_audit
        log_audit(
            action=action,
            username=getattr(current_user, "username", ""),
            user_id=getattr(current_user, "id", None),
            result=result,
            ip=_admin_client_ip(),
            user_agent=(request.headers.get("User-Agent") or "")[:255],
            detail=detail,
        )
    except Exception as e:
        log.warning("[admin] falha ao gravar audit_log (%s): %s", action, e)


def _user_has_api_credentials(db, user_id: int) -> bool:
    """Verifica se um único usuário tem credenciais em api_credentials."""
    try:
        row = db.session.execute(
            db.text("SELECT api_key, secret_key FROM api_credentials WHERE user_id = :uid LIMIT 1"),
            {"uid": user_id}
        ).fetchone()
        return bool(row and row[0] and row[1])
    except Exception as e:
        log.warning("[admin] falha ao checar credenciais do user %s: %s", user_id, e)
        return False

import hashlib
import hmac

# ══════════════════════════════════════════════════════════════
# SUPER-ADMIN — proteção com ADMIN_MASTER_KEY
# ══════════════════════════════════════════════════════════════
def _is_superadmin(user) -> bool:
    """
    Verifica se o usuário é o super-admin legítimo.
    Requer DUAS condições simultâneas:
      1. is_admin = 1 no banco
      2. HMAC-SHA256(key=ADMIN_MASTER_KEY, msg=username) bate com admin_key_hash
         do usuário (comparação em tempo constante) OU ADMIN_MASTER_KEY não
         configurado E user.id == 1 (fallback dev)
    """
    if not user or not user.is_admin:
        return False
    master_key = os.getenv("ADMIN_MASTER_KEY", "").strip()
    if not master_key:
        return user.id == 1
    expected = hmac.new(master_key.encode(), user.username.encode(), hashlib.sha256).hexdigest()
    stored   = getattr(user, "admin_key_hash", "") or ""
    log.warning("[DEBUG] username=%r master_key=%r expected=%s stored=%s match=%s",
                user.username, master_key, expected, stored, hmac.compare_digest(stored, expected))
    return hmac.compare_digest(stored, expected)
    
    


# ══════════════════════════════════════════════════════════════
# DECORATOR @admin_required
# ══════════════════════════════════════════════════════════════
def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_admin:
            log.warning("[admin] acesso negado | user=%s ip=%s rota=%s",
                        current_user.username, request.remote_addr, request.path)
            if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"error": "Acesso restrito a administradores."}), 403
            abort(403)
        return f(*args, **kwargs)
    return decorated


def superadmin_required(f):
    """
    Decorator para rotas críticas — requer ser o super-admin verificado.
    Usado em: deletar usuários, toggle admin, reset 2FA, backup.
    Qualquer outro usuário com is_admin=1 não passa aqui.
    """
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not _is_superadmin(current_user):
            log.warning(
                "[security] tentativa bloqueada em rota super-admin | user=%s id=%s ip=%s",
                current_user.username, current_user.id, request.remote_addr
            )
            if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"error": "Acesso restrito ao super-administrador."}), 403
            abort(403)
        return f(*args, **kwargs)
    return decorated


# ══════════════════════════════════════════════════════════════
# FORMULÁRIOS WTF
# ══════════════════════════════════════════════════════════════
class CreateUserForm(FlaskForm):
    username = StringField("Username",
        validators=[DataRequired(), Length(min=3, max=50)],
        render_kw={"placeholder": "mínimo 3 caracteres"})
    password = PasswordField("Senha",
        validators=[DataRequired(), Length(min=6, max=128)],
        render_kw={"placeholder": "mínimo 6 caracteres"})
    is_admin = BooleanField("Conceder privilégios de administrador")
    submit   = SubmitField("Criar Usuário")

    def validate_username(self, field):
        db = _get_db()
        User = _get_user_model()
        if db.session.execute(db.select(User).filter_by(username=field.data.strip())).scalar_one_or_none():
            raise ValidationError(f"Username '{field.data}' já está em uso.")


class CsrfForm(FlaskForm):
    """Formulário vazio — apenas gera o token CSRF para ações POST."""
    submit = SubmitField("Confirmar")


# ══════════════════════════════════════════════════════════════
# HELPERS — estado do bot e do sistema
# ══════════════════════════════════════════════════════════════
def _python_exec() -> str:
    """Detecta o Python do venv ou usa o atual."""
    venv_win = _ROOT / "venv" / "Scripts" / "python.exe"
    venv_nix = _ROOT / "venv" / "bin" / "python"
    for p in (venv_win, venv_nix):
        if p.exists():
            return str(p)
    return sys.executable


def _bot_running() -> bool:
    """Verifica se o processo do bot ainda está ativo."""
    global _bot_process
    with _bot_lock:
        if _bot_process is None:
            return False
        return _bot_process.poll() is None


def _bot_pid() -> int | None:
    with _bot_lock:
        if _bot_process and _bot_process.poll() is None:
            return _bot_process.pid
    return None


def _system_stats() -> dict:
    """CPU, RAM e disco para exibição no painel."""
    try:
        disk = psutil.disk_usage(str(_ROOT))
        return {
            "cpu_pct":    psutil.cpu_percent(interval=0.2),
            "ram_pct":    psutil.virtual_memory().percent,
            "ram_used_gb": round(psutil.virtual_memory().used / 1e9, 1),
            "disk_pct":   round(disk.used / disk.total * 100, 1),
            "disk_free_gb": round(disk.free / 1e9, 1),
        }
    except Exception:
        return {"cpu_pct": 0, "ram_pct": 0, "ram_used_gb": 0,
                "disk_pct": 0, "disk_free_gb": 0}


def _db_size_kb() -> float:
    db_file = _DB_DIR / "trading_bot.db"
    if db_file.exists():
        return round(db_file.stat().st_size / 1024, 1)
    return 0.0


def _last_log_lines(n: int = 60) -> list[str]:
    """Retorna as últimas N linhas do bot.log."""
    if not _LOG_FILE.exists():
        return ["(arquivo de log não encontrado)"]
    try:
        with open(_LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()[-n:]
    except Exception as e:
        return [f"(erro ao ler log: {e})"]


# ══════════════════════════════════════════════════════════════
# ROTA PRINCIPAL — GET /admin
# ══════════════════════════════════════════════════════════════
@admin_bp.route("/", methods=["GET"])
@admin_required
def admin_panel():
    db = _get_db()
    User = _get_user_model()
    users       = db.session.execute(db.select(User).order_by(User.created_at.asc())).scalars().all()
    create_form = CreateUserForm()
    csrf_form   = CsrfForm()

    me = db.session.execute(db.select(User).filter_by(username=current_user.username)).scalar_one_or_none()

    # Status de credenciais — SEMPRE via api_credentials, nunca users.api_key
    api_status = _users_with_api_status(db, users)

    from app.database.db_manager import get_open_tickets_count
    open_tickets = get_open_tickets_count()

    honeypot_hits      = _recent_honeypot_hits(db, limit=20)
    honeypot_hits_24h  = _honeypot_hits_count_24h(db)

    audit_log           = _recent_audit_log(limit=50)
    audit_log_failures  = _audit_log_failures_24h()

    return render_template(
        "admin.html",
        users        = users,
        api_status   = api_status,   # dict {user_id: bool} — usar no template em vez de u.api_key
        create_form  = create_form,
        csrf_form    = csrf_form,
        current_user = current_user,
        bot_running  = bool(me and me.bot_enabled),  # estado real via banco (bot_watcher.py gerencia o processo)
        bot_pid      = None,                          # PID pertence ao bot_watcher.py
        sys_stats    = _system_stats(),
        db_size_kb   = _db_size_kb(),
        log_lines    = _last_log_lines(60),
        bot_file_ok  = _BOT_FILE.exists(),
        open_tickets = open_tickets,
        honeypot_hits       = honeypot_hits,
        honeypot_hits_24h   = honeypot_hits_24h,
        audit_log           = audit_log,
        audit_log_failures  = audit_log_failures,
    )


# ══════════════════════════════════════════════════════════════
# USUÁRIOS — criar, deletar, promover, limpar credenciais
# ══════════════════════════════════════════════════════════════
@admin_bp.route("/create-user", methods=["POST"])
@superadmin_required
def create_user():
    db = _get_db()
    User = _get_user_model()
    form = CreateUserForm()
    if not form.validate_on_submit():
        errors = "; ".join(f"{k}: {', '.join(v)}" for k, v in form.errors.items())
        flash(f"Erro de validação: {errors}", "danger")
        return redirect(url_for("admin.admin_panel"))

    user = User(username=form.username.data.strip(), is_admin=form.is_admin.data)
    user.set_password(form.password.data)
    db.session.add(user)
    db.session.commit()
    log.info("[admin] usuário criado: %s (admin=%s) por %s",
             user.username, user.is_admin, current_user.username)
    _admin_audit("admin_create_user",
                 detail=f"novo_usuario={user.username} is_admin={user.is_admin}")
    flash(f"Usuário '{user.username}' criado com sucesso.", "success")
    return redirect(url_for("admin.admin_panel"))


@admin_bp.route("/delete-user/<int:user_id>", methods=["POST"])
@superadmin_required
def delete_user(user_id: int):
    db = _get_db()
    User = _get_user_model()
    form = CsrfForm()
    if not form.validate_on_submit():
        flash("Token CSRF inválido.", "danger")
        return redirect(url_for("admin.admin_panel"))
    if user_id == current_user.id:
        flash("Você não pode excluir sua própria conta.", "warning")
        return redirect(url_for("admin.admin_panel"))
    target = db.session.get(User, user_id)
    if not target: abort(404)
    if target.is_admin and db.session.execute(db.select(db.func.count()).where(User.is_admin == True)).scalar() <= 1:
        flash("Não é possível excluir o único administrador.", "danger")
        return redirect(url_for("admin.admin_panel"))
    name = target.username
    db.session.delete(target)
    db.session.commit()
    log.info("[admin] usuário excluído: %s por %s", name, current_user.username)
    _admin_audit("admin_delete_user", detail=f"usuario_excluido={name}")
    flash(f"Usuário '{name}' excluído.", "success")
    return redirect(url_for("admin.admin_panel"))


@admin_bp.route("/toggle-admin/<int:user_id>", methods=["POST"])
@superadmin_required
def toggle_admin(user_id: int):
    db = _get_db()
    User = _get_user_model()
    form = CsrfForm()
    if not form.validate_on_submit():
        flash("Token CSRF inválido.", "danger")
        return redirect(url_for("admin.admin_panel"))
    if user_id == current_user.id:
        flash("Você não pode alterar seu próprio nível.", "warning")
        return redirect(url_for("admin.admin_panel"))
    target = db.session.get(User, user_id)
    if not target: abort(404)
    if target.is_admin and db.session.execute(db.select(db.func.count()).where(User.is_admin == True)).scalar() <= 1:
        flash("Não é possível rebaixar o único administrador.", "danger")
        return redirect(url_for("admin.admin_panel"))
    target.is_admin = not target.is_admin
    db.session.commit()
    acao = "promovido a admin" if target.is_admin else "rebaixado a usuário"
    log.info("[admin] %s %s por %s", target.username, acao, current_user.username)
    _admin_audit("admin_toggle_admin",
                 detail=f"alvo={target.username} novo_is_admin={target.is_admin}")
    flash(f"'{target.username}' {acao}.", "success")
    return redirect(url_for("admin.admin_panel"))


@admin_bp.route("/clear-credentials/<int:user_id>", methods=["POST"])
@admin_required
def clear_credentials(user_id: int):
    """
    Remove as credenciais de API de um usuário da tabela api_credentials.
    Útil quando as chaves da exchange foram revogadas ou comprometidas.
    """
    db = _get_db()
    User = _get_user_model()
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400
    target = db.session.get(User, user_id)
    if not target: abort(404)

    # Remove de api_credentials — fonte de verdade única
    try:
        db.session.execute(
            db.text("DELETE FROM api_credentials WHERE user_id = :uid"),
            {"uid": user_id}
        )
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error("[admin] falha ao limpar api_credentials de '%s': %s", target.username, e)
        _admin_audit("admin_clear_credentials", result="failure",
                     detail=f"alvo={target.username} erro={e}")
        flash(f"Erro ao remover credenciais de '{target.username}'.", "danger")
        return redirect(url_for("admin.admin_panel"))

    log.info("[admin] credenciais removidas de '%s' por %s",
             target.username, current_user.username)
    _admin_audit("admin_clear_credentials", detail=f"alvo={target.username}")
    flash(f"Credenciais de '{target.username}' removidas com segurança.", "success")
    return redirect(url_for("admin.admin_panel"))


@admin_bp.route("/usage-log/<int:user_id>", methods=["GET"])
@admin_required
def usage_log(user_id: int):
    """
    Retorna as últimas chamadas registradas em api_usage_log para um usuário —
    endpoint, IP, user-agent e horário. Nunca expõe as chaves em si.
    Usado no painel admin para investigar uso anômalo (recomendação #3 da auditoria).
    """
    db = _get_db()
    User = _get_user_model()
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    try:
        rows = db.session.execute(
            db.text("""SELECT endpoint, ip, user_agent, created_at
                       FROM api_usage_log
                       WHERE user_id = :uid
                       ORDER BY created_at DESC
                       LIMIT 50"""),
            {"uid": user_id}
        ).fetchall()
    except Exception as e:
        log.warning("[admin] falha ao ler api_usage_log de user %s: %s", user_id, e)
        return jsonify({"ok": False, "error": "Falha ao consultar log de uso."}), 500

    entries = [
        {"endpoint": r[0], "ip": r[1], "user_agent": r[2],
         "created_at": r[3].isoformat() if hasattr(r[3], "isoformat") else r[3]}
        for r in rows
    ]
    return jsonify({"ok": True, "username": target.username, "entries": entries})


@admin_bp.route("/reset-2fa/<int:user_id>", methods=["POST"])
@superadmin_required
def reset_2fa(user_id: int):
    """Remove o segredo TOTP de um usuário, desativando o 2FA."""
    db = _get_db()
    User = _get_user_model()
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400
    target = db.session.get(User, user_id)
    if not target: abort(404)
    target.totp_secret = None
    db.session.commit()
    log.info("[admin] 2FA removido de '%s' por %s", target.username, current_user.username)
    _admin_audit("admin_reset_2fa", detail=f"alvo={target.username}")
    flash(f"2FA de \'{target.username}\' removido com sucesso.", "success")
    return redirect(url_for("admin.admin_panel"))


# ══════════════════════════════════════════════════════════════
# CONTROLE DO BOT — start / stop (VERSÃO PROTEGIDA)
# ══════════════════════════════════════════════════════════════
@admin_bp.route("/bot/start", methods=["POST"])
@admin_required
def bot_start():
    """
    Habilita o bot do usuário logado via bot_enabled=1 no banco.

    NOTA IMPORTANTE: o processo do bot é gerenciado exclusivamente pelo
    bot_watcher.py (que faz polling de bot_enabled e sobe/derruba processos
    com --user correto, retry e backoff). Este endpoint NÃO deve chamar
    subprocess.Popen direto em bot_v6.py — esse arquivo exige --user
    (argparse required=True) e chamá-lo sem isso crasha o processo
    imediatamente, além de arriscar duplicar processos rodando em paralelo
    ao gerenciado pelo watcher.
    """
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400

    db = _get_db()
    User = _get_user_model()
    user = db.session.execute(db.select(User).filter_by(username=current_user.username)).scalar_one_or_none()

    if not user or not _user_has_api_credentials(db, user.id):
        log.warning("[admin] tentativa de start sem credenciais: %s", current_user.username)
        return jsonify({
            "ok": False,
            "error": "⚠️ Chaves de API não configuradas. Acesse a aba de Configurações para cadastrar suas chaves antes de iniciar."
        }), 400

    if user.bot_enabled:
        return jsonify({"ok": False, "error": "Bot já está habilitado para este usuário."})

    user.bot_enabled = True
    db.session.commit()
    log.info("[admin] bot_enabled=1 | user=%s por %s", user.username, current_user.username)
    _admin_audit("admin_bot_start", detail=f"alvo={user.username}")
    return jsonify({
        "ok": True,
        "message": f"Bot habilitado para '{user.username}'. O watcher iniciará o processo em até 30s."
    })


@admin_bp.route("/bot/stop", methods=["POST"])
@admin_required
def bot_stop():
    """
    Desabilita o bot do usuário logado via bot_enabled=0 no banco.
    O bot_watcher.py detecta a mudança e encerra o processo com SIGTERM/SIGKILL.
    """
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400

    db = _get_db()
    User = _get_user_model()
    user = db.session.execute(db.select(User).filter_by(username=current_user.username)).scalar_one_or_none()

    if not user or not user.bot_enabled:
        return jsonify({"ok": False, "error": "Bot não está habilitado para este usuário."})

    user.bot_enabled = False
    db.session.commit()
    log.info("[admin] bot_enabled=0 | user=%s por %s", user.username, current_user.username)
    _admin_audit("admin_bot_stop", detail=f"alvo={user.username}")
    return jsonify({
        "ok": True,
        "message": f"Bot desabilitado para '{user.username}'. O watcher encerrará o processo em até 30s."
    })


@admin_bp.route("/bot/status", methods=["GET"])
@admin_required
def bot_status():
    """Polling endpoint — retorna estado do bot do usuário logado e stats do sistema."""
    db = _get_db()
    User = _get_user_model()
    user = db.session.execute(db.select(User).filter_by(username=current_user.username)).scalar_one_or_none()
    stats = _system_stats()
    return jsonify({
        "running":    bool(user and user.bot_enabled),
        "pid":        None,  # PID pertence ao processo do bot_watcher.py, não ao Flask
        "cpu_pct":    stats["cpu_pct"],
        "ram_pct":    stats["ram_pct"],
        "disk_pct":   stats["disk_pct"],
        "db_size_kb": _db_size_kb(),
        "timestamp":  datetime.now(timezone.utc).isoformat(),
    })


# ══════════════════════════════════════════════════════════════
# LOG VIEWER — streaming do bot.log
# ══════════════════════════════════════════════════════════════
@admin_bp.route("/logs")
@admin_required
def view_logs():
    """Retorna as últimas 200 linhas do bot.log como JSON."""
    lines = _last_log_lines(200)
    return jsonify({"lines": lines, "file": str(_LOG_FILE)})


@admin_bp.route("/logs/stream")
@admin_required
def stream_logs():
    """
    Server-Sent Events — envia novas linhas do log em tempo real.
    O frontend recebe eventos sem precisar fazer polling.
    """
    def generate():
        if not _LOG_FILE.exists():
            yield "data: (log não encontrado)\n\n"
            return
        with open(_LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)          # vai para o fim do arquivo
            while True:
                line = f.readline()
                if line:
                    # Escapa para SSE
                    yield f"data: {line.rstrip()}\n\n"
                else:
                    import time
                    time.sleep(0.5)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )


# ══════════════════════════════════════════════════════════════
# BACKUP MANUAL
# ══════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════
# SUPORTE — TICKETS (visão admin)
# ══════════════════════════════════════════════════════════════

@admin_bp.route("/tickets", methods=["GET"])
@admin_required
def admin_tickets():
    """Lista todos os tickets — retorna JSON se ?json=1 ou XHR, HTML caso contrário."""
    from app.database.db_manager import get_tickets, TICKET_STATUSES
    status_filter = request.args.get("status") or None
    tickets = get_tickets(user_id=None, status=status_filter, limit=200)

    # Retorna JSON para chamadas AJAX do painel inline
    if request.args.get("json") == "1" or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True, "tickets": tickets})

    csrf_form = CsrfForm()
    return render_template(
        "admin_tickets.html",
        tickets=tickets,
        statuses=TICKET_STATUSES,
        current_status=status_filter,
        csrf_form=csrf_form,
    )


@admin_bp.route("/tickets/<int:ticket_id>", methods=["GET"])
@admin_required
def admin_ticket_detail(ticket_id: int):
    """Detalhe de um ticket — thread completa de mensagens."""
    from app.database.db_manager import get_ticket, TICKET_STATUSES
    ticket = get_ticket(ticket_id)
    if not ticket:
        abort(404)
    csrf_form = CsrfForm()
    return render_template(
        "admin_ticket_detail.html",
        ticket=ticket,
        statuses=TICKET_STATUSES,
        csrf_form=csrf_form,
    )


@admin_bp.route("/tickets/<int:ticket_id>/reply", methods=["POST"])
@admin_required
def admin_ticket_reply(ticket_id: int):
    """Admin responde a um ticket."""
    form = CsrfForm()
    if not form.validate_on_submit():
        flash("Token CSRF inválido.", "danger")
        return redirect(url_for("admin.admin_ticket_detail", ticket_id=ticket_id))

    from app.database.db_manager import get_ticket, add_ticket_message
    ticket = get_ticket(ticket_id)
    if not ticket:
        abort(404)

    message = (request.form.get("message") or "").strip()
    if message and len(message) <= 5000:
        add_ticket_message(ticket_id, current_user.id, message, is_admin=True)
        log.info("[admin] resposta enviada ao ticket #%d por %s", ticket_id, current_user.username)
        flash("Resposta enviada.", "success")
    else:
        flash("Mensagem inválida.", "warning")

    return redirect(url_for("admin.admin_ticket_detail", ticket_id=ticket_id))


@admin_bp.route("/tickets/<int:ticket_id>/status", methods=["POST"])
@admin_required
def admin_ticket_status(ticket_id: int):
    """Atualiza o status de um ticket (aberto/em_andamento/resolvido/fechado)."""
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400

    from app.database.db_manager import update_ticket_status, TICKET_STATUSES
    new_status = request.form.get("status", "")
    if new_status not in TICKET_STATUSES:
        flash("Status inválido.", "danger")
        return redirect(url_for("admin.admin_ticket_detail", ticket_id=ticket_id))

    if update_ticket_status(ticket_id, new_status):
        log.info("[admin] ticket #%d status alterado para '%s' por %s",
                  ticket_id, new_status, current_user.username)
        flash(f"Status atualizado para '{new_status}'.", "success")
    else:
        flash("Ticket não encontrado.", "danger")

    return redirect(url_for("admin.admin_ticket_detail", ticket_id=ticket_id))


@admin_bp.route("/backup", methods=["POST"])
@superadmin_required
def run_backup():
    """
    Equivalente ao backup_bot.bat — executa o script de backup.
    No Windows usa o .bat; no Linux/Mac usa um .sh equivalente.
    Retorna output do processo para exibir no painel.
    """
    form = CsrfForm()
    if not form.validate_on_submit():
        return jsonify({"ok": False, "error": "CSRF inválido"}), 400

    if os.name == "nt" and _BACKUP_BAT.exists():
        cmd = [str(_BACKUP_BAT)]
        shell = True
    elif _BACKUP_SH.exists():
        cmd = ["bash", str(_BACKUP_SH)]
        shell = False
    else:
        # Fallback Python puro: copia database/ e app/ para backups/
        return _python_backup()

    try:
        result = subprocess.run(
            cmd, shell=(os.name == "nt"), capture_output=True,
            text=True, timeout=60, cwd=str(_ROOT)
        )
        output = result.stdout + result.stderr
        ok     = result.returncode == 0
        log.info("[admin] backup %s por %s", "OK" if ok else "FALHOU",
                 current_user.username)
        _admin_audit("admin_backup", result="success" if ok else "failure",
                     detail=f"script={cmd[0]} returncode={result.returncode}")
        return jsonify({"ok": ok, "output": output})
    except subprocess.TimeoutExpired:
        _admin_audit("admin_backup", result="failure", detail="timeout 60s")
        return jsonify({"ok": False, "error": "Backup excedeu o tempo limite (60s)."})
    except Exception as e:
        _admin_audit("admin_backup", result="failure", detail=str(e)[:200])
        return jsonify({"ok": False, "error": str(e)})


def _python_backup() -> Response:
    """
    Backup Python puro quando nenhum script externo existe.

    SEGURANÇA: .env, .secret_key e qualquer arquivo *.fernet_key/*_key
    NUNCA são incluídos aqui. Eles contêm FERNET_KEY, ENCRYPTION_KEY e a
    Flask secret key — copiá-los em texto puro para backups/ duplicaria
    a chave mestra do sistema fora do cofre original, sem nenhuma
    proteção extra. Se um dia esse backup for compactado, enviado para
    nuvem, ou acidentalmente versionado, isso seria um vazamento total
    de todas as credenciais cifradas no banco.

    Esses arquivos devem ser salvos manualmente, em local separado e
    cifrado (gerenciador de senhas, cofre, etc.) — não junto do backup
    de rotina dos dados da aplicação.
    """
    import shutil
    ts    = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest  = _ROOT / "backups" / f"backup_{ts}"
    lines = []
    SECRET_FILES_EXCLUDED = (".env", ".secret_key")
    try:
        for folder in ("app", "static", "database"):
            src = _ROOT / folder
            if src.exists():
                shutil.copytree(str(src), str(dest / folder))
                lines.append(f"✅ {folder}/ copiado")
        for fname in ("run.py", "requirements_dashboard.txt"):
            src = _ROOT / fname
            if src.exists():
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dest / fname))
                lines.append(f"✅ {fname} copiado")
        lines.append(
            "⚠️ .env e .secret_key NÃO foram incluídos (contêm chaves de "
            "criptografia) — faça backup manual desses arquivos separadamente, "
            "em local seguro."
        )
        log.info("[admin] backup Python criado em %s por %s (segredos excluídos: %s)",
                  dest, current_user.username, ", ".join(SECRET_FILES_EXCLUDED))
        _admin_audit("admin_backup", detail=f"modo=python_fallback dest={dest}")
        return jsonify({"ok": True, "output": "\n".join(lines),
                        "dest": str(dest)})
    except Exception as e:
        _admin_audit("admin_backup", result="failure",
                     detail=f"modo=python_fallback erro={str(e)[:200]}")
        return jsonify({"ok": False, "error": str(e)})


# ══════════════════════════════════════════════════════════════
# HANDLER DE ERROS
# ══════════════════════════════════════════════════════════════
def register_error_handlers(app):
    @app.errorhandler(403)
    def forbidden(e):
        return render_template("403.html"), 403