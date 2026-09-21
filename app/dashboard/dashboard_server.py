# ==============================================================================
# DASHBOARD SERVER — Bot v6.4 ETH  (REFATORADO)
# Localização : TRADER_BOT/app/dashboard/dashboard_server.py
#
# Mudanças principais:
#   • Todos os print() substituídos por logging estruturado em arquivo
#   • Conexões manuais sqlite3 removidas — apenas SQLAlchemy / current_user
#   • Fluxo de auth_login corrigido (redirecionamento inteligente dentro do
#     bloco de credenciais válidas)
#   • Indicadores técnicos movidos para indicators.py
#   • Imports reorganizados (stdlib → third-party → local)
#   • background_updater busca credenciais via SQLAlchemy
# ==============================================================================

# ── 1. STDLIB ──────────────────────────────────────────────────────────────────
import logging
import math
import os
import sys
import secrets
import threading
import time
import re
from datetime import datetime, timezone, timedelta
from functools import wraps

# ── 2. THIRD-PARTY ────────────────────────────────────────────────────────────
import pandas as pd
from typing import Optional
import requests
from dotenv import load_dotenv
from flask import (
    Flask, jsonify, redirect, render_template,
    request, send_from_directory, session, url_for, Response,
)
from flask_bcrypt import Bcrypt  # mantido só para inicialização da extensão (compatibilidade)
from flask_cors import CORS
from flask_login import (
    LoginManager, UserMixin,
    current_user, login_required,
    login_user, logout_user,
)
from flask import g
from functools import wraps as _wraps
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
import pyotp
import qrcode
from io import BytesIO
import base64
from cryptography.fernet import Fernet

try:
    import redis
    from redis.exceptions import RedisError
except Exception:  # pragma: no cover
    redis = None  # type: ignore
    RedisError = Exception  # type: ignore


# ── 3. MÓDULOS LOCAIS ─────────────────────────────────────────────────────────
_DASHBOARD_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_DIR       = os.path.dirname(_DASHBOARD_DIR)
_RAIZ_PROJETO  = os.path.dirname(_APP_DIR)

if _RAIZ_PROJETO not in sys.path:
    sys.path.insert(0, _RAIZ_PROJETO)



from app.indicators import (
    calc_rsi, calc_ema, calc_bollinger, calc_atr, calc_macd, calc_adx,
)
from app.dashboard.indicators import calc_display_reversal_score
from app.database.db_manager import get_all_positions, get_all_trades, get_ml_dataset
from app.security import (
    encrypt_credential, decrypt_credential,
    validate_config, validate_credentials,
)


# ══════════════════════════════════════════════════════════════════════════════
# 📂 CAMINHOS
# ══════════════════════════════════════════════════════════════════════════════
DASHBOARD_DIR   = _DASHBOARD_DIR
APP_DIR         = _APP_DIR
RAIZ_PROJETO    = _RAIZ_PROJETO
DATABASE_DIR = os.path.join(RAIZ_PROJETO, "app", "database")
LOG_DIR         = os.path.join(RAIZ_PROJETO, "logs")
SECRET_KEY_FILE = os.path.join(DASHBOARD_DIR, ".secret_key")
DB_PATH         = os.path.join(DATABASE_DIR, "trading_bot.db")
INTERVAL        = "5min"

os.makedirs(DATABASE_DIR, exist_ok=True)
os.makedirs(LOG_DIR,      exist_ok=True)

ENV_PATH = os.path.join(RAIZ_PROJETO, ".env")
if os.path.exists(ENV_PATH):
    load_dotenv(ENV_PATH)
    
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")
if ENCRYPTION_KEY:
    try:
        cipher = Fernet(ENCRYPTION_KEY.encode())
    except Exception as e:
        raise RuntimeError(f"ENCRYPTION_KEY inválida no .env: {e}")
else:
    cipher = None
    logging.warning("[security] ENCRYPTION_KEY não definida — TOTP encryption usando AES_KEY como fallback.")

# ── FUNÇÕES DE SEGURANÇA (HELPER) ──────────────────────────────────────────────

def _get_totp_cipher():
    """Retorna cipher para TOTP — usa ENCRYPTION_KEY (Fernet) ou AES_KEY como fallback."""
    if cipher:
        return cipher
    # Fallback: usa AES_KEY para cifrar TOTP via Fernet-compatible wrapper
    from cryptography.fernet import Fernet
    import base64
    aes_key = os.getenv("AES_KEY", "").strip()
    if aes_key:
        # Deriva uma chave Fernet de 32 bytes a partir da AES_KEY
        key_bytes = bytes.fromhex(aes_key[:64])
        fernet_key = base64.urlsafe_b64encode(key_bytes)
        return Fernet(fernet_key)
    raise RuntimeError("Nenhuma chave disponível para cifrar TOTP secret.")

def salvar_totp_seguro(user, secret_raw):
    """Criptografa o segredo TOTP e salva no banco."""
    c = _get_totp_cipher()
    encrypted_secret = c.encrypt(secret_raw.encode()).decode()
    user.totp_secret = encrypted_secret
    db.session.commit()

def validar_totp_seguro(user, code):
    """Descriptografa o segredo TOTP e valida o código."""
    if not user.totp_secret:
        return False
    try:
        c = _get_totp_cipher()
        decrypted_secret = c.decrypt(user.totp_secret.encode()).decode()
        totp = pyotp.TOTP(decrypted_secret)
        return totp.verify(code, valid_window=1)  # aceita ±30s de drift
    except Exception as e:
        logger.error(f"[totp] Erro ao validar: {e}")
        return False

_balance_cache = {}
CACHE_EXPIRATION = 30

# ══════════════════════════════════════════════════════════════════════════════
# 📋 LOGGING
# Grava em logs/dashboard.log + console. Substitui todos os print().
# ══════════════════════════════════════════════════════════════════════════════
def _setup_logger() -> logging.Logger:
    lg = logging.getLogger("dashboard")
    if lg.handlers:
        return lg
    lg.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.FileHandler(os.path.join(LOG_DIR, "dashboard.log"), encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    lg.addHandler(fh)
    lg.addHandler(sh)
    return lg

logger = _setup_logger()

# Fase 2 — Observabilidade: log JSON em paralelo ao dashboard.log em texto.
# Não substitui o texto (a rota /admin/logs/stream depende dele) — só
# adiciona logs/dashboard.jsonl com os mesmos eventos em formato estruturado.
from app.dashboard.json_logging import attach_json_logging
attach_json_logging(logger, LOG_DIR)


def _log_safe(value: str, max_len: int = 80) -> str:
    """
    SEGURANÇA: remove caracteres de controle (newline, CR, etc.) de valores
    vindos do usuário (ex: username) antes de gravar no log. Isso evita
    log injection (forjar linhas falsas de log) e reduz a superfície de
    ataque do terminal de logs do dashboard, que renderiza essas linhas
    no navegador do admin. A defesa principal é o escape de HTML feito em
    dashboard.js (_escapeHtml), mas sanitizar aqui também evita que um
    payload malicioso sequer chegue ao arquivo de log.
    """
    if value is None:
        return ""
    cleaned = re.sub(r"[\r\n\t\x00-\x1f]", "", str(value))
    return cleaned[:max_len]


# ── DECORATOR DE ISOLAMENTO ────────────────────────────────────────────────────
def scoped_to_user(f):
    """
    Garante que toda rota /api/* opera SOMENTE sobre dados do usuário logado.
    Injeta g.user_id a partir da sessão — nunca aceita user_id do cliente.
    """
    @_wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        g.user_id = current_user.id   # fonte de verdade: sessão autenticada
        return f(*args, **kwargs)
    return decorated



# ══════════════════════════════════════════════════════════════════════════════
# 🌐 FLASK
# ══════════════════════════════════════════════════════════════════════════════
def _load_or_create_secret() -> str:
    if os.path.exists(SECRET_KEY_FILE):
        try:
            k = open(SECRET_KEY_FILE, "r", encoding="utf-8").read().strip()
            if k:
                return k
        except Exception:
            pass
    k = secrets.token_hex(32)
    os.makedirs(DASHBOARD_DIR, exist_ok=True)
    open(SECRET_KEY_FILE, "w", encoding="utf-8").write(k)
    return k


app = Flask(
    __name__,
    template_folder=os.path.join(DASHBOARD_DIR, "templates"),
    static_folder=os.path.join(RAIZ_PROJETO, "static"),
)

app.secret_key = os.getenv("FLASK_SECRET_KEY") or _load_or_create_secret()
if not os.getenv("FLASK_SECRET_KEY"):
    logger.warning(
        "[security] FLASK_SECRET_KEY não definida no .env — usando arquivo local. "
        "Defina FLASK_SECRET_KEY no .env para produção segura."
    )

app.config.update(
    SQLALCHEMY_DATABASE_URI        = f"sqlite:///{DB_PATH}",
    SQLALCHEMY_TRACK_MODIFICATIONS = False,
    PERMANENT_SESSION_LIFETIME     = timedelta(hours=8),
    SESSION_COOKIE_HTTPONLY        = True,
    SESSION_COOKIE_SAMESITE        = "Lax",
    # IMPORTANTE: NÃO forçar True incondicionalmente. Em acesso local via
    # http://localhost (sem HTTPS — caso real deste setup), um cookie
    # Secure=True é descartado pelo navegador e quebra o login por completo.
    # Mantém condicional a FLASK_ENV=production, que deve ser setado SOMENTE
    # quando o dashboard estiver atrás de HTTPS real (certificado ou
    # reverse proxy/túnel). Se você expuser isto fora de localhost sem
    # HTTPS, NÃO defina FLASK_ENV=production — prefira manter local-only.
    SESSION_COOKIE_SECURE          = os.getenv("FLASK_ENV", "development") == "production",
    # CSRF token expira em 2h — protege contra replay attacks
    WTF_CSRF_TIME_LIMIT            = 7200,

    # ── Cookie "remember me" (login_user(..., remember=True), usado no fluxo 2FA) ──
    # Sem isso, o Flask-Login usa defaults que podem não ser HttpOnly/Secure/
    # SameSite em todas as versões — e esse cookie dura MUITO mais que a sessão
    # normal (30 dias por padrão), então é o alvo mais valioso em caso de roubo.
    REMEMBER_COOKIE_DURATION       = timedelta(days=14),
    REMEMBER_COOKIE_HTTPONLY       = True,
    REMEMBER_COOKIE_SAMESITE       = "Lax",
    REMEMBER_COOKIE_SECURE         = os.getenv("FLASK_ENV", "development") == "production",
)

# <<< NOVO: Redis connection >>>  
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
if redis is not None:
    try:
        redis_client = redis.from_url(REDIS_URL)
        # Teste rápido de conexão (não bloqueia a inicialização se falhar)
        redis_client.ping()
        logger.info(f"[rate‑limit] Conectado ao Redis em {REDIS_URL}")
    except RedisError as exc:  # pragma: no cover
        logger.warning(f"[rate‑limit] Não foi possível conectar ao Redis ({exc}). "
                       "O rate‑limit será desativado (não recomendado em produção).")
        redis_client = None
else:
    redis_client = None  # type: ignore
    logger.warning("[rate‑limit] Biblioteca 'redis' não instalada. Rate‑limit desativado.")

CORS(app, origins=["http://localhost:5000", "http://127.0.0.1:5000"])

# ── BLUEPRINT ADMIN ──────────────────────────────────────────────────────────
# admin_bp registered at bottom of file
# ══════════════════════════════════════════════════════════════════════════════
# 🗄️  EXTENSÕES
# ══════════════════════════════════════════════════════════════════════════════
db            = SQLAlchemy()
db.init_app(app)
bcrypt        = Bcrypt(app)
login_manager = LoginManager(app)
csrf          = CSRFProtect(app)

from flask_wtf.csrf import CSRFError

@app.errorhandler(CSRFError)
def handle_csrf_error(e):
    """
    Sem isso, falha de CSRF (token expirado/ausente) retorna uma página HTML
    de erro do Flask-WTF — que quebra qualquer fetch() do frontend esperando
    JSON (erro confuso tipo "Unexpected token '<'"). Acontece principalmente
    quando a aba fica aberta durante um restart do servidor (sessão antiga).
    """
    logger.warning(f"[csrf] falha: {e.description} | ip={request.remote_addr} | rota={request.path}")
    return jsonify({
        "ok": False,
        "error": "Sessão expirada ou inválida. Recarregue a página (F5) e tente novamente.",
    }), 400

login_manager.login_view    = "login_page"
login_manager.login_message = "Por favor, faça login para continuar."
# "strong": Flask-Login guarda um hash da identidade do navegador (derivado de
# IP + User-Agent) atrelado à sessão. Se o cookie for copiado e usado a partir
# de outra rede/dispositivo, a sessão é invalidada automaticamente (o usuário
# cai pra "não autenticado", precisando logar de novo) — mesmo com o cookie
# válido e dentro do prazo de expiração. Isso é o que responde diretamente a
# "alguém roubou o token, consegue usar de outro lugar?": com strong, não.
login_manager.session_protection = "strong"


# ══════════════════════════════════════════════════════════════════════════════
# 🛡️  HTTP SECURITY HEADERS
# Aplicados em todas as respostas — protege contra clickjacking, MIME sniffing,
# XSS e limita as origens que podem carregar recursos do dashboard.
# ══════════════════════════════════════════════════════════════════════════════
@app.after_request
def apply_security_headers(response):
    # Impede que o dashboard seja embutido em iframes (clickjacking)
    response.headers["X-Frame-Options"] = "DENY"
    # Impede que o browser tente adivinhar o Content-Type dos recursos
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Força HTTPS por 1 ano em produção (ignorado em HTTP local)
    if os.getenv("FLASK_ENV") == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    # CSP restrita: só recursos do mesmo origem + CDNs necessários para o dashboard
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
        "style-src 'self' https://fonts.googleapis.com https://cdn.jsdelivr.net 'unsafe-inline'; "
        "style-src-elem 'self' https://fonts.googleapis.com https://cdn.jsdelivr.net 'unsafe-inline'; "
        "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; "
        "img-src 'self' data:; "
        "connect-src 'self' https://cdn.jsdelivr.net; "
        "frame-ancestors 'none';"
    )
    # Remove header que expõe a versão do servidor
    response.headers.pop("Server", None)
    return response


# ══════════════════════════════════════════════════════════════════════════════
# 👤 MODELO USER
# ══════════════════════════════════════════════════════════════════════════════
class User(db.Model, UserMixin):
    __tablename__ = "users"

    id            = db.Column(db.Integer,     primary_key=True)
    username      = db.Column(db.String(50),  unique=True, nullable=False, index=True)
    email         = db.Column(db.String(120), unique=True, nullable=True,  index=True)
    password_hash = db.Column(db.String(128), nullable=False)
    api_key       = db.Column(db.String(200), nullable=True)   # armazenada cifrada
    secret_key    = db.Column(db.String(200), nullable=True)   # armazenada cifrada
    is_admin      = db.Column(db.Boolean,     default=False)
    created_at    = db.Column(db.DateTime,    default=lambda: datetime.now(timezone.utc))
    totp_secret   = db.Column(db.String(256), nullable=True)
    
    # Configuração do bot (isolada por usuário)
    stop_loss           = db.Column(db.Float,   default=0.013)  # ← OTIMIZADO Monte Carlo
    min_profit_to_trail = db.Column(db.Float,   default=0.016)  # ← OTIMIZADO Monte Carlo
    tp_partial_pct      = db.Column(db.Float,   default=0.025)
    tp_partial_qty      = db.Column(db.Float,   default=0.50)
    risk_per_trade      = db.Column(db.Float,   default=0.95)
    breakeven_trigger_pct = db.Column(db.Float, default=0.009)  # gatilho do breakeven (era hardcoded no bot_v6.py)
    bot_enabled         = db.Column(db.Integer, default=1)
    admin_key_hash      = db.Column(db.String(64), nullable=True)  # HMAC-SHA256 hex do super-admin

    def set_password(self, raw: str) -> None:
        """Hash Argon2id + Pepper. Substitui bcrypt."""
        from app.security import hash_password
        self.password_hash = hash_password(raw)

    def check_password(self, raw: str) -> bool:
        """
        Verifica senha com Argon2id.
        Detecta hashes bcrypt legados e migra automaticamente após verificação.
        """
        from app.security import verify_password, needs_rehash, hash_password
        ok = verify_password(raw, self.password_hash)
        if ok and needs_rehash(self.password_hash):
            # Migração transparente bcrypt → Argon2id
            self.password_hash = hash_password(raw)
            try:
                db.session.commit()
                logger.info(f"[auth] senha de '{self.username}' migrada para Argon2id")
            except Exception:
                db.session.rollback()
        return ok

    def __repr__(self) -> str:
        return f"<User {self.username}>"


@login_manager.user_loader
def load_user(user_id: str) -> "User | None":
    return db.session.get(User, int(user_id))


def _current_user() -> "User | None":
    """
    Resolve o usuário autenticado via Flask-Login (current_user)
    ou session["username"] legada — mantém compatibilidade com v6.3.
    """
    if current_user.is_authenticated:
        return current_user
    username = session.get("username")
    return db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none() if username else None


def get_api_credentials(user_id: int) -> dict:
    """
    Lê credenciais de API EXCLUSIVAMENTE da tabela api_credentials.
    Fallback transparente para tabela users (legado) se não encontrar em api_credentials.
    Ao encontrar credenciais legadas, migra automaticamente para api_credentials.
    """
    user = db.session.get(User, int(user_id))
    if not user:
        return {}

    # ── 1. Tenta api_credentials (fonte primária) ─────────────────────────────
    try:
        row = db.session.execute(
            db.text("SELECT api_key, secret_key FROM api_credentials WHERE user_id = :uid LIMIT 1"),
            {"uid": user_id}
        ).fetchone()
        if row and row[0] and row[1]:
            api_key    = decrypt_credential(row[0])
            secret_key = decrypt_credential(row[1])
            if api_key and secret_key:
                return {"api_key": api_key, "secret_key": secret_key}
    except Exception as exc:
        logger.warning(f"[credentials] leitura de api_credentials falhou para user {user_id}: {exc}")

    # ── 2. Fallback: tabela users (legado) ────────────────────────────────────
    if user.api_key and user.secret_key:
        try:
            api_key    = decrypt_credential(user.api_key)
            secret_key = decrypt_credential(user.secret_key)
            if api_key and secret_key:
                logger.info(f"[credentials] migrando user {user_id} de users → api_credentials")
                # Migração automática
                _upsert_api_credentials(user_id, user.api_key, user.secret_key)
                return {"api_key": api_key, "secret_key": secret_key}
        except Exception as exc:
            logger.warning(f"[credentials] fallback users falhou para user {user_id}: {exc}")

    return {}


def _audit(action: str, username: str = "", user_id=None, result: str = "success", detail: str = "") -> None:
    """
    Helper central pra gravar no audit_log (db_manager.py) a partir das rotas
    do dashboard_server.py. Extrai IP/user-agent da request atual, mesmo
    padrão usado em log_api_usage(). Nunca lança exceção.
    """
    try:
        from app.database.db_manager import log_audit
        ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"
        ip = ip.split(",")[0].strip()
        ua = request.headers.get("User-Agent") or "unknown"
        log_audit(action=action, username=username, user_id=user_id,
                  result=result, ip=ip, user_agent=ua, detail=detail)
    except Exception as e:
        logger.error(f"[audit] falha ao registrar '{action}' para '{_log_safe(username)}': {e}")


def log_api_usage(user_id: int, endpoint: str) -> None:
    """
    Registra metadados de uso de uma chamada que utilizou as credenciais de API
    do usuário (endpoint, IP, user-agent, timestamp). NUNCA loga a chave em si.
    Falha silenciosamente (não pode derrubar a request principal por causa de log).
    """
    try:
        ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"
        ip = ip.split(",")[0].strip()
        ua = (request.headers.get("User-Agent") or "unknown")[:255]
        db.session.execute(
            db.text("""INSERT INTO api_usage_log (user_id, endpoint, ip, user_agent)
                       VALUES (:uid, :ep, :ip, :ua)"""),
            {"uid": user_id, "ep": endpoint, "ip": ip, "ua": ua}
        )
        db.session.commit()
    except Exception as exc:
        logger.warning(f"[api_usage_log] falha ao registrar uso ({endpoint}) user {user_id}: {exc}")


def _upsert_api_credentials(user_id: int, api_key_enc: str, secret_key_enc: str) -> None:
    """
    UPSERT na tabela api_credentials usando SQLAlchemy puro — sem imports de db_manager.
    """
    try:
        existing = db.session.execute(
            db.text("SELECT id FROM api_credentials WHERE user_id = :uid"),
            {"uid": user_id}
        ).fetchone()

        if existing:
            db.session.execute(
                db.text("""
                    UPDATE api_credentials
                    SET api_key = :ak, secret_key = :sk, updated_at = CURRENT_TIMESTAMP
                    WHERE user_id = :uid
                """),
                {"ak": api_key_enc, "sk": secret_key_enc, "uid": user_id}
            )
        else:
            db.session.execute(
                db.text("""
                    INSERT INTO api_credentials (user_id, exchange, api_key, secret_key, created_at, updated_at)
                    VALUES (:uid, 'bybit', :ak, :sk, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """),
                {"uid": user_id, "ak": api_key_enc, "sk": secret_key_enc}
            )
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error(f"[credentials] upsert falhou para user {user_id}: {exc}")
        raise

# Adicione esta rota logo depois, antes das suas rotas de página

  
# ══════════════════════════════════════════════════════════════════════════════
# 🔒 DECORATOR — compatibilidade Flask-Login + session legada
# ══════════════════════════════════════════════════════════════════════════════
def auth_required(f):
    """
    Aceita autenticação via Flask-Login OU session["logged_in"].
    Para rotas novas, preferir @login_required do Flask-Login.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        if current_user.is_authenticated or session.get("logged_in"):
            return f(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"error": "não autenticado"}), 401
        return redirect(url_for("login_page"))
    return decorated


# ══════════════════════════════════════════════════════════════════════════════
# 🎛️  MÓDULOS DO BOT (com fallback DEMO)
# ══════════════════════════════════════════════════════════════════════════════
try:
    from app.api.bybit_api import fetch_candles, get_balance, fetch_market_intelligence

    BOT_CONNECTED = True
    logger.info("Módulos Bybit importados com sucesso.")
except ImportError as e:
    logger.warning(f"Módulos locais não encontrados ({e}) — modo DEMO ativo.")
    BOT_CONNECTED = False
    SYMBOLS = ["ETHUSDT"]

    def fetch_market_intelligence(market: str) -> dict:
        return {}

    def fetch_candles(*_a, **_k):
        return []

    def get_balance(*_a, **_k):
        return 0.0


# ══════════════════════════════════════════════════════════════════════════════
# 🛡️  RATE LIMITING (Redis‑based)
# ══════════════════════════════════════════════════════════════════════════════
# Constantes (mantidas exatamente como estavam)
MAX_ATTEMPTS  = 5    # tentativas antes do bloqueio
BLOCK_SECONDS = 300  # 5 minutos de bloqueio
# Bloqueio progressivo: 5 falhas→5min, 10 falhas→1h, 20 falhas→24h
_PROGRESSIVE_BLOCKS = [
    (5,  300),    # 5 tentativas → 5 min
    (10, 3600),   # 10 tentativas → 1h
    (20, 86400),  # 20 tentativas → 24h
]

# Chaves usadas no Redis
#   login_attempts:<IP>   -> contador de tentativas (TTL = BLOCK_SECONDS)
#   login_block:<IP>      -> flag de bloqueio (TTL = BLOCK_SECONDS)
ATTEMPTS_KEY_PREFIX = "login_attempts:"
BLOCK_KEY_PREFIX    = "login_block:"

def _redis_available() -> bool:
    """Verifica se o cliente Redis está pronto para uso."""
    return redis_client is not None

def _is_rate_limited(ip: str) -> bool:
    """
    Retorna True se o IP estiver BLOQUEADO, False se pode prosseguir.
    Quando o Redis não estiver disponível, falha aberta (não bloqueia).
    """
    if not _redis_available():
        logger.warning("[rate‑limit] Redis indisponível – permitindo acesso (fallback).")
        return False
    try:
        block_key = f"{BLOCK_KEY_PREFIX}{ip}"
        return bool(redis_client.exists(block_key))
    except RedisError as exc:
        logger.warning(f"[rate‑limit] Erro ao verificar bloqueio ({exc}). Permitindo acesso.")
        return False

def _register_failed(ip: str) -> None:
    """
    Registra tentativa falhada com bloqueio progressivo.
    5 falhas → 5min | 10 falhas → 1h | 20 falhas → 24h
    """
    if not _redis_available():
        logger.warning("[rate‑limit] Redis indisponível – ignorando registro de falha.")
        return
    try:
        attempts_key = f"{ATTEMPTS_KEY_PREFIX}{ip}"
        block_key    = f"{BLOCK_KEY_PREFIX}{ip}"

        pipe = redis_client.pipeline()
        pipe.incr(attempts_key)
        pipe.expire(attempts_key, 86400)  # conta por 24h
        count, _ = pipe.execute()

        # Determina tempo de bloqueio progressivo
        block_secs = 0
        for threshold, duration in _PROGRESSIVE_BLOCKS:
            if count >= threshold:
                block_secs = duration

        if block_secs > 0:
            redis_client.setex(block_key, block_secs, "1")
            logger.warning(
                f"[rate‑limit] IP {ip} bloqueado por {block_secs}s "
                f"após {count} tentativas."
            )
    except RedisError as exc:
        logger.warning(f"[rate‑limit] Erro ao registrar falha para {ip}: {exc}")

def _register_success(ip: str) -> None:
    """
    Limpa qualquer registro de tentativas/bloqueio para o IP após um login
    bem‑sucedido.
    """
    if not _redis_available():
        logger.warning("[rate‑limit] Redis indisponível – limpando registro de sucesso (não‑op).")
        return
    try:
        redis_client.delete(
            f"{ATTEMPTS_KEY_PREFIX}{ip}",
            f"{BLOCK_KEY_PREFIX}{ip}"
        )
    except RedisError as exc:  # pragma: no cover
        logger.warning(f"[rate‑limit] Erro ao limpar registro de sucesso para {ip}: {exc}")


# ── Rate limit genérico para rotas /api/* ──────────────────────────────────────
# Diferente do rate limit de login (por IP, focado em brute force de senha),
# este decorator protege contra abuso/varredura de qualquer endpoint /api/*
# (ex: /api/balance, /api/credentials) tanto por usuário autenticado quanto
# por IP (quando ainda não há sessão). Usa Redis com INCR+EXPIRE atômico via
# pipeline — contagem real entre requests, não o objeto `g` do Flask (que é
# por-request e nunca persistiria nada entre chamadas).
_rate_limit_memory: dict = {}  # fallback local: {key: (count, reset_ts)}

def rate_limit(limit: int = 30, per: int = 60):
    """
    Limita a `limit` requisições por `per` segundos, por usuário autenticado
    (g.user_id) ou por IP remoto quando não autenticado.

    Fail-open: se Redis estiver indisponível, usa um dicionário em memória
    como fallback (não distribuído entre processos, mas evita deixar o
    endpoint completamente desprotegido em dev/instabilidade do Redis).
    """
    def decorator(f):
        @_wraps(f)
        def wrapped(*args, **kwargs):
            identity = getattr(g, "user_id", None) or request.remote_addr or "unknown"
            key = f"ratelimit:{request.endpoint}:{identity}"

            if _redis_available():
                try:
                    count = redis_client.incr(key)
                    # CRÍTICO: só define o TTL na criação da chave (count==1).
                    # Antes, expire() era chamado em TODA requisição, o que
                    # renovava o TTL a cada request — com polling constante
                    # (uso normal do dashboard), a chave NUNCA expirava e o
                    # contador crescia indefinidamente (visto em produção:
                    # count=155+ depois de poucos minutos de uso normal).
                    if count == 1:
                        redis_client.expire(key, per)
                    if count > limit:
                        logger.warning(f"[rate‑limit] bloqueado | endpoint={request.endpoint} | id={identity} | count={count}")
                        return jsonify({"ok": False, "error": "Muitas requisições. Tente novamente mais tarde."}), 429
                    return f(*args, **kwargs)
                except RedisError as exc:
                    logger.warning(f"[rate‑limit] Redis falhou em {request.endpoint} ({exc}) — usando fallback em memória.")

            # Fallback em memória (processo único, não distribuído)
            now = time.time()
            count, reset = _rate_limit_memory.get(key, (0, now + per))
            if now > reset:
                count, reset = 0, now + per
            count += 1
            _rate_limit_memory[key] = (count, reset)
            if count > limit:
                logger.warning(f"[rate‑limit][memória] bloqueado | endpoint={request.endpoint} | id={identity} | count={count}")
                return jsonify({"ok": False, "error": "Muitas requisições. Tente novamente mais tarde."}), 429
            return f(*args, **kwargs)
        return wrapped
    return decorator




# 🧠 CACHE
# ══════════════════════════════════════════════════════════════════════════════
_cache: dict = {
    "price": None, "candles": [], "balance": 0.0,
    "positions": {}, "history": [], "stats": {}, "last_updated": None,
}
_cache_lock      = threading.Lock()
_updater_started = False
_updater_lock    = threading.Lock()


# ══════════════════════════════════════════════════════════════════════════════
# 📊 STATS
# ══════════════════════════════════════════════════════════════════════════════
def compute_stats(history: list) -> dict:
    """
    Calcula PnL total/mensal/diário e win-rate.
    Suporta dicts do banco (pnl_usd/closed_at) e CSV legado (PnL$/Timestamp).
    """
    # CORREÇÃO: banco usa side='BUY' em todos os registros.
    # Trade fechado = tem exit_reason preenchido (TRAIL, STOP, BREAKEVEN, TP_PARTIAL)
    sells = [
        r for r in history
        if r.get("exit_reason") or str(r.get("side", r.get("Side", ""))).upper() == "SELL"
    ]
    total_pnl = month_pnl = today_pnl = 0.0
    wins = losses = 0
    now = datetime.now(timezone.utc)

    for r in sells:
        try:
            raw = r.get("pnl_usd") or r.get("PnL$", "0")
            pnl = float(str(raw).replace("+", "") or 0)
            total_pnl += pnl

            ts_raw = r.get("closed_at") or r.get("Timestamp", "")
            ts = (
                datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                if ts_raw else None
            )
            if ts:
                if ts.year == now.year and ts.month == now.month:
                    month_pnl += pnl
                if ts.date() == now.date():
                    today_pnl += pnl

            wins   += 1 if pnl >= 0 else 0
            losses += 1 if pnl <  0 else 0
        except Exception:
            pass

    total = wins + losses
    return {
        "total_pnl_usd": round(total_pnl, 2),
        "month_pnl_usd": round(month_pnl, 2),
        "today_pnl_usd": round(today_pnl, 2),
        "wins":          wins,
        "losses":        losses,
        "total_trades":  total,
        "win_rate":      round(wins / total * 100, 1) if total > 0 else 0,
    }


def _generate_demo_candles(n: int = 80) -> list:
    import random
    price, candles = 2120.0, []
    t = int(time.time()) - n * 300
    for _ in range(n):
        op = price
        cl = round(op * (1 + random.uniform(-0.012, 0.014)), 2)
        hi = round(max(op, cl) * (1 + random.uniform(0, 0.005)), 2)
        lo = round(min(op, cl) * (1 - random.uniform(0, 0.005)), 2)
        candles.append({"t": t, "o": op, "h": hi, "l": lo, "c": cl,
                        "v": round(random.uniform(80, 400), 2)})
        price = cl
        t += 300
    return candles


# ══════════════════════════════════════════════════════════════════════════════
# 🔄 BACKGROUND UPDATER
# ══════════════════════════════════════════════════════════════════════════════
def background_updater() -> None:
    """
    Thread daemon que atualiza o cache a cada 15 s.
    Busca credenciais via SQLAlchemy — sem sqlite3 manual.
    """
    while True:
            try:
                # O cache agora guarda apenas dados de mercado universais (não confidenciais)
                positions = {}
                history   = []
                stats     = {"total_pnl_usd": 0, "month_pnl_usd": 0, "today_pnl_usd": 0,
                             "wins": 0, "losses": 0, "total_trades": 0, "win_rate": 0}

                if BOT_CONNECTED:
                    # Buscamos apenas os candles e preço, que são iguais para todos os usuários
                    candles_raw = fetch_candles("ETHUSDT", INTERVAL, 250)
                    candles: list = []
                    if candles_raw:
                        df = pd.DataFrame(
                            candles_raw,
                            columns=["ts", "open", "high", "low", "close", "volume", "amount"],
                        )
                        for col in ["open", "high", "low", "close", "volume"]:
                            df[col] = pd.to_numeric(df[col], errors="coerce")
                        df.dropna(inplace=True)
                        for _, row in df.iterrows():
                            candles.append({
                                "t": int(row["ts"]) // 1000 if row["ts"] > 1e10 else int(row["ts"]),
                                "o": float(row["open"]),  "h": float(row["high"]),
                                "l": float(row["low"]),   "c": float(row["close"]),
                                "v": float(row["volume"]),
                            })
                    price = candles[-1]["c"] if candles else None
                else:
                    candles = _generate_demo_candles(80)
                    stats   = {
                        "total_pnl_usd": 13_922.94, "month_pnl_usd": 3_177.81,
                        "today_pnl_usd": 815.96,    "wins": 54, "losses": 46,
                        "total_trades":  100,       "win_rate": 54.0,
                    }
                    price = candles[-1]["c"] if candles else 2_124.93

                with _cache_lock:
                    _cache.update({
                        "price": price, 
                        "candles": candles, 
                        # "balance" removido daqui para evitar conflitos
                        "positions": positions, 
                        "history": history[-100:],
                        "stats": stats,
                        "last_updated": datetime.now(timezone.utc).isoformat(),
                    })

            except Exception as exc:
                logger.exception(f"[updater] erro inesperado: {exc}")

            time.sleep(15)


def _start_updater() -> None:
    """Garante que apenas uma thread de background seja iniciada."""
    global _updater_started
    with _updater_lock:
        if not _updater_started:
            _updater_started = True
            threading.Thread(
                target=background_updater, daemon=True, name="bg-updater"
            ).start()
            logger.info("[updater] thread iniciada.")


# ══════════════════════════════════════════════════════════════════════════════
# 🔐 AUTENTICAÇÃO
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/login")
def login_page():
    if current_user.is_authenticated or session.get("logged_in"):
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/register")
def register_page():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    return render_template("register.html")


@app.route("/auth/login", methods=["POST"])
def auth_login():
    ip = request.remote_addr

    if _is_rate_limited(ip):
        return jsonify({"ok": False, "error": "Muitas tentativas. Aguarde 5 minutos."}), 429

    data     = request.get_json(force=True) or {}
    username = data.get("username", "").strip()
    password = data.get("password", "")

    if not username or not password:
        return jsonify({"ok": False, "error": "Campos obrigatórios."}), 400

    user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()

    # ── BLOCO DE SUCESSO (AJUSTADO PARA 2FA) ──
    if user and user.check_password(password):
        _register_success(ip)

        # SEGURANÇA: admin SEMPRE precisa de 2FA configurado. Se ainda não
        # configurou, marca uma sessão temporária e isolada só para setup —
        # não loga de fato (login_user não é chamado), evitando acesso pleno
        # ao sistema antes do 2FA estar ativo.
        if user.is_admin and not user.totp_secret:
            session["pending_2fa_setup_user"] = username
            logger.warning(f"[auth] admin '{_log_safe(username)}' sem 2FA — sessão de setup iniciada")
            _audit("login_success", username=username, user_id=user.id, detail="admin sem 2FA — setup iniciado")
            return jsonify({
                "ok": True,
                "require_2fa_setup": True,
                "message": "Contas de administrador exigem 2FA. Configure agora para continuar.",
            })

        # VERIFICAÇÃO 2FA: Se o usuário tiver um segredo, não logamos ainda!
        if user.totp_secret:
            # NÃO chamamos session.clear() aqui — invalidaria o CSRF token
            # que a página de 2FA (mesma sessão, sem reload) precisa reenviar.
            # A regeneração de sessão acontece no login definitivo (após 2FA OK).
            session["pending_2fa_user"] = username
            session["pending_2fa_ts"]   = time.time()  # TTL de 2 minutos
            logger.info(f"[auth] 2FA pendente para: {_log_safe(username)}")
            _audit("login_success", username=username, user_id=user.id, detail="senha OK — aguardando 2FA")
            return jsonify({"ok": True, "require_2fa": True})

        # FLUXO DE LOGIN NORMAL (Sem 2FA) — só permitido para não-admins
        session.clear()  # session regeneration — evita session fixation
        login_user(user, remember=False, duration=timedelta(hours=8))
        session["logged_in"] = True
        session["username"]  = username
        session.permanent    = True
        logger.info(f"[auth] login OK: {_log_safe(username)} ({ip})")
        _audit("login_success", username=username, user_id=user.id)

        # Redirecionamento inteligente
        creds = get_api_credentials(user.id) 

        if not creds or not creds.get("api_key") or not creds.get("secret_key"):
            logger.info(f"[auth] Usuário {_log_safe(username)} sem API configurada, redirecionando.")
            return jsonify({
                "ok": True,
                "redirect": url_for("index") + "#api-config",
                "warning": "Configure suas chaves de API para ativar o bot.",
            })

        return jsonify({"ok": True, "redirect": url_for("index")})

    _register_failed(ip)
    logger.warning(f"[auth] falha de login: {_log_safe(username)} ({ip})")
    _audit("login_failed", username=username, result="failure")
    return jsonify({"ok": False, "error": "Credenciais inválidas."}), 401


@app.route("/auth/register", methods=["POST"])
@rate_limit(limit=5, per=300)  # 5 cadastros a cada 5 min por IP — evita spam/fuzzing automatizado
def auth_register():
    data     = request.get_json(force=True) or {}
    username = data.get("username", "").strip()
    email    = data.get("email",    "").strip().lower()
    password = data.get("password", "")
    # Password complexity validation
    if not re.match(r'^(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%&*]).{6,}$', password):
        return jsonify({"ok": False, "error": "Senha deve conter pelo menos uma letra maiúscula, um número e um caractere especial (!@#$%&*) e ter no mínimo 6 caracteres."}), 400

    # ── Validações de campo ──────────────────────────────────────────────
    if not username or not password:
        return jsonify({"ok": False, "error": "Campos obrigatórios."}), 400
    # SEGURANÇA: username vira parte de caminho de arquivo em outros pontos
    # do sistema (ex.: bot_{username}.log em /api/logs, args do bot_watcher).
    # Sem essa validação, um username tipo "../../etc/passwd" habilitaria
    # path traversal. Só permite letras, números, underscore e hífen.
    if not re.match(r'^[A-Za-z0-9_-]{3,32}$', username):
        return jsonify({"ok": False, "error": "Username deve ter 3-32 caracteres: apenas letras, números, underscore (_) e hífen (-)."}), 400
    if email and "@" not in email:
        return jsonify({"ok": False, "error": "E-mail inválido."}), 400

    # ── Validação de unicidade ────────────────────────────────────────────
    from sqlalchemy import or_
    filters = [User.username == username]
    if email:
        filters.append(User.email == email)
    existing = db.session.execute(
        db.select(User).where(or_(*filters))
    ).scalar_one_or_none()

    if existing:
        if existing.username == username:
            return jsonify({"ok": False, "error": "Nome de usuário já cadastrado."}), 409
        return jsonify({"ok": False, "error": "E-mail já cadastrado."}), 409

    # ── Cria o usuário ────────────────────────────────────────────────────
    user = User(username=username, email=email or None)
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("[auth] erro ao criar usuário")
        return jsonify({"ok": False, "error": "Erro interno. Tente novamente."}), 500

    logger.info(f"[auth] novo usuário: {_log_safe(username)} ({_log_safe(email) or 'sem email'})")
    return jsonify({"ok": True, "message": "Usuário criado. Faça login para continuar."})


@app.route("/auth/logout", methods=["GET", "POST"])
def auth_logout():
    username = getattr(current_user, "username", session.get("username", "?"))
    user_id  = getattr(current_user, "id", None)
    logout_user()
    session.clear()
    logger.info(f"[auth] logout: {_log_safe(username)}")
    _audit("logout", username=username, user_id=user_id)
    resp = redirect(url_for("login_page"))
    resp.set_cookie("session",        expires=0)
    resp.set_cookie("remember_token", expires=0)
    return resp

# ══════════════════════════════════════════════════════════════════════════════
# 🔒 ROTAS 2FA (GOOGLE AUTHENTICATOR)
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/auth/mfa/status', methods=['GET'])
@login_required
def get_mfa_status():
    # Verifica se o usuário já tem o segredo configurado
    return jsonify({"enabled": current_user.totp_secret is not None})

@app.route('/auth/mfa/setup', methods=['POST'])
@login_required
def setup_mfa():
    secret = pyotp.random_base32()
    session['temp_totp_secret'] = secret
    
    uri = pyotp.totp.TOTP(secret).provisioning_uri(current_user.username, issuer_name="AmTechBot")
    img = qrcode.make(uri)
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    
    return jsonify({"ok": True, "qr_code_b64": f"data:image/png;base64,{b64}", "secret": secret})

@app.route('/auth/mfa/confirm', methods=['POST'])
@login_required
def confirm_mfa():
    code = request.json.get('code')
    secret = session.get('temp_totp_secret')
    
    if secret and pyotp.TOTP(secret).verify(code):
        # AQUI USAMOS O HELPER QUE CRIAMOS
        salvar_totp_seguro(current_user, secret)
        session.pop('temp_totp_secret', None)
        _audit("2fa_setup", username=current_user.username, user_id=current_user.id)
        return jsonify({"ok": True})

    _audit("2fa_verify_failed", username=current_user.username, user_id=current_user.id,
           result="failure", detail="setup")
    return jsonify({"ok": False, "error": "Código Inválido"})


# ── Setup obrigatório de 2FA para admin (pré-login) ───────────────────────────
# Usado quando is_admin=True e totp_secret ainda não existe. A sessão aqui é
# "pending_2fa_setup_user" — não passa por login_user(), então NÃO concede
# acesso pleno ao sistema. Só permite completar o setup do 2FA.

@app.route('/auth/mfa/setup-required', methods=['POST'])
def setup_mfa_required():
    username = session.get("pending_2fa_setup_user")
    if not username:
        return jsonify({"ok": False, "error": "Sessão de setup inválida ou expirada."}), 401

    user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
    if not user or not user.is_admin:
        return jsonify({"ok": False, "error": "Usuário inválido."}), 401

    secret = pyotp.random_base32()
    session['temp_totp_secret'] = secret

    uri = pyotp.totp.TOTP(secret).provisioning_uri(username, issuer_name="AmTechBot")
    img = qrcode.make(uri)
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()

    return jsonify({"ok": True, "qr_code_b64": f"data:image/png;base64,{b64}", "secret": secret})


@app.route('/auth/mfa/confirm-required', methods=['POST'])
def confirm_mfa_required():
    username = session.get("pending_2fa_setup_user")
    if not username:
        return jsonify({"ok": False, "error": "Sessão de setup inválida ou expirada."}), 401

    user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
    if not user or not user.is_admin:
        return jsonify({"ok": False, "error": "Usuário inválido."}), 401

    code   = request.json.get('code')
    secret = session.get('temp_totp_secret')

    if secret and pyotp.TOTP(secret).verify(code):
        salvar_totp_seguro(user, secret)
        session.pop('temp_totp_secret', None)
        session.pop('pending_2fa_setup_user', None)
        # Agora sim — 2FA configurado, completa o login de verdade
        login_user(user, remember=True, duration=timedelta(hours=8))
        session["logged_in"] = True
        session["username"]  = user.username
        session.permanent    = True
        logger.info(f"[auth] 2FA configurado e login completo: {_log_safe(username)}")
        _audit("2fa_setup", username=username, user_id=user.id, detail="setup obrigatório admin")
        return jsonify({"ok": True, "redirect": url_for("index")})

    logger.warning(f"[auth] código 2FA inválido no setup obrigatório: {_log_safe(username)}")
    _audit("2fa_verify_failed", username=username, result="failure", detail="setup obrigatório admin")
    return jsonify({"ok": False, "error": "Código inválido."}), 401

@app.route('/auth/mfa/verify-login', methods=['POST'])
def verify_login_2fa():
    code     = request.json.get('code', '').strip()
    username = session.get('pending_2fa_user')
    ts       = session.get('pending_2fa_ts', 0)

    # TTL de 2 minutos — evita sessão 2FA pendente indefinida
    if not username or (time.time() - ts) > 120:
        session.pop('pending_2fa_user', None)
        session.pop('pending_2fa_ts',   None)
        return jsonify({"ok": False, "error": "Sessão expirada. Faça login novamente."}), 401

    if not code or len(code) != 6 or not code.isdigit():
        return jsonify({"ok": False, "error": "Código deve ter 6 dígitos."}), 400

    user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()

    if user and validar_totp_seguro(user, code):
        # Session regeneration — nova sessão após 2FA bem-sucedido
        session.clear()
        login_user(user, remember=False, duration=timedelta(hours=8))
        session["logged_in"] = True
        session["username"]  = user.username
        session.permanent    = True
        logger.info(f"[auth] 2FA OK: {_log_safe(username)}")
        _audit("2fa_verify_success", username=username, user_id=user.id)
        return jsonify({"ok": True, "redirect": url_for("index")})

    logger.warning(f"[auth] 2FA falhou para: {_log_safe(username)}")
    _audit("2fa_verify_failed", username=username, result="failure")
    return jsonify({"ok": False, "error": "Código inválido ou expirado."}), 401

# ══════════════════════════════════════════════════════════════════════════════
# 👤 PERFIL & CREDENCIAIS
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/me")
@login_required
@rate_limit(limit=120, per=60)
def api_me():
    user = _current_user()
    if not user:
        return jsonify({"error": "Usuário não encontrado."}), 404

    has_api = False
    try:
        row = db.session.execute(
            db.text("SELECT api_key FROM api_credentials WHERE user_id = :uid LIMIT 1"),
            {"uid": user.id}
        ).fetchone()
        has_api = bool(row and row[0])
    except Exception:
        has_api = bool(user.api_key)  # fallback legado

    return jsonify({
        "username":   user.username,
        "has_api":    has_api,
        "is_admin":   user.is_admin,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    })


@app.route("/api/credentials", methods=["GET"])
@scoped_to_user
@rate_limit(limit=60, per=60)
def get_credentials():
    user = _current_user()
    if not user:
        return jsonify({
            "has_api_key": False, "has_secret_key": False, "exchange": "bybit",
            "has_2fa": False,
        })

    # Verifica se tem credenciais em api_credentials (fonte primária)
    has_creds  = False
    updated_at = None
    try:
        row = db.session.execute(
            db.text("""SELECT api_key, secret_key, updated_at FROM api_credentials
                       WHERE user_id = :uid
                       ORDER BY updated_at DESC
                       LIMIT 1"""),
            {"uid": user.id}
        ).fetchone()
        if row and row[0] and row[1]:
            has_creds  = True
            updated_at = row[2]
    except Exception:
        # Fallback para tabela users legada
        has_creds = bool(user.api_key and user.secret_key)

    return jsonify({
        "has_api_key":    has_creds,
        "has_secret_key": has_creds,
        "exchange": "bybit",
        "has_2fa": bool(user.totp_secret),
        "updated_at": updated_at,  # ISO string ou None — usado pelo /api/credentials/age
    })


# ── Idade das credenciais / aviso de rotação ───────────────────────────────
CREDENTIAL_ROTATION_WARN_DAYS = 60

@app.route("/api/credentials/age", methods=["GET"])
@scoped_to_user
@rate_limit(limit=60, per=60)
def credentials_age():
    """
    Retorna há quantos dias as credenciais de API foram atualizadas
    pela última vez, e se já passou do limite recomendado de rotação.
    """
    user = _current_user()
    if not user:
        return jsonify({"has_api_key": False, "days_since_rotation": None,
                         "rotation_due": False, "warn_days": CREDENTIAL_ROTATION_WARN_DAYS})

    try:
        row = db.session.execute(
            db.text("""SELECT updated_at FROM api_credentials
                       WHERE user_id = :uid
                       ORDER BY updated_at DESC
                       LIMIT 1"""),
            {"uid": user.id}
        ).fetchone()
    except Exception as exc:
        logger.warning(f"[credentials] falha ao checar idade das chaves de {user.username}: {exc}")
        return jsonify({"has_api_key": False, "days_since_rotation": None,
                         "rotation_due": False, "warn_days": CREDENTIAL_ROTATION_WARN_DAYS}), 200

    if not row or not row[0]:
        return jsonify({"has_api_key": False, "days_since_rotation": None,
                         "rotation_due": False, "warn_days": CREDENTIAL_ROTATION_WARN_DAYS})

    updated_at = row[0]
    if isinstance(updated_at, str):
        try:
            updated_at = datetime.fromisoformat(updated_at)
        except ValueError:
            updated_at = datetime.strptime(updated_at, "%Y-%m-%d %H:%M:%S")

    # datetime.utcnow() está deprecated (Python 3.12+) — usamos now(timezone.utc)
    # e removemos o tzinfo pra manter compatível com o timestamp naive que o
    # SQLite grava via CURRENT_TIMESTAMP (senão dá TypeError na subtração).
    days_since = (datetime.now(timezone.utc).replace(tzinfo=None) - updated_at).days

    return jsonify({
        "has_api_key":         True,
        "days_since_rotation": days_since,
        "rotation_due":        days_since >= CREDENTIAL_ROTATION_WARN_DAYS,
        "warn_days":           CREDENTIAL_ROTATION_WARN_DAYS,
        "updated_at":          updated_at.isoformat(),
    })


@app.route("/api/credentials", methods=["POST"])
@scoped_to_user
@rate_limit(limit=10, per=60)
def save_credentials():
    raw = request.get_json(force=True) or {}
    data, errors = validate_credentials(raw)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    # 2FA protection (unchanged)
    if user.totp_secret:
        totp_token = raw.get("totp_token")
        if not totp_token or not validar_totp_seguro(user, totp_token):
            logger.warning(f"[credentials] tentativa de alterar chaves sem 2FA válido: {user.username}")
            _audit("api_key_change", username=user.username, user_id=user.id,
                   result="failure", detail="2FA inválido/ausente")
            return jsonify({"ok": False, "error": "Código 2FA inválido ou ausente."}), 401

    # encrypt credentials
    api_key_enc    = encrypt_credential(data["api_key"])
    secret_key_enc = encrypt_credential(data["secret_key"])

    # UPSERT em api_credentials via SQLAlchemy puro (sem import de db_manager)
    try:
        _upsert_api_credentials(user.id, api_key_enc, secret_key_enc)
    except Exception as exc:
        logger.error(f"[credentials] falha ao salvar para {user.username}: {exc}")
        _audit("api_key_change", username=user.username, user_id=user.id,
               result="failure", detail=f"erro ao salvar: {exc}")
        return jsonify({"ok": False, "error": "Erro interno ao salvar credenciais."}), 500

    logger.info(f"[credentials] chaves atualizadas: {user.username}")
    _audit("api_key_change", username=user.username, user_id=user.id)
    return jsonify({"ok": True, "message": "Chaves salvas com sucesso."})

# ══════════════════════════════════════════════════════════════════════════════
# 🎫 SUPORTE — TICKETS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/admin/tickets", methods=["GET"])
@login_required
@rate_limit(limit=60, per=60)
def admin_list_tickets():
    """Lista todos os tickets de todos os usuários — só admin."""
    user = _current_user()
    if not user or not user.is_admin:
        return jsonify({"ok": False, "error": "Acesso negado."}), 403

    from app.database.db_manager import get_tickets
    status_filter = request.args.get("status") or None
    tickets = get_tickets(user_id=None, status=status_filter, limit=500)
    return jsonify({"ok": True, "tickets": tickets})


@app.route("/api/tickets", methods=["GET"])
@login_required
@rate_limit(limit=60, per=60)
def list_my_tickets():
    """Lista os tickets do usuário logado."""
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    from app.database.db_manager import get_tickets
    tickets = get_tickets(user_id=user.id)
    return jsonify({"ok": True, "tickets": tickets})


@app.route("/api/tickets", methods=["POST"])
@login_required
@rate_limit(limit=10, per=300)  # 10 tickets a cada 5 min — evita spam
def create_my_ticket():
    """Cria um novo ticket de suporte."""
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    data = request.get_json(force=True) or {}
    subject  = str(data.get("subject", "")).strip()
    message  = str(data.get("message", "")).strip()
    category = str(data.get("category", "outro")).strip()
    priority = str(data.get("priority", "normal")).strip()

    if not subject or len(subject) < 3:
        return jsonify({"ok": False, "error": "Assunto deve ter pelo menos 3 caracteres."}), 400
    if not message or len(message) < 10:
        return jsonify({"ok": False, "error": "Descreva o problema com pelo menos 10 caracteres."}), 400
    if len(subject) > 200:
        return jsonify({"ok": False, "error": "Assunto muito longo (máximo 200 caracteres)."}), 400
    if len(message) > 5000:
        return jsonify({"ok": False, "error": "Mensagem muito longa (máximo 5000 caracteres)."}), 400

    from app.database.db_manager import create_ticket, TICKET_CATEGORIES
    if category not in TICKET_CATEGORIES:
        category = "outro"

    ticket_id = create_ticket(
        user_id=user.id, subject=subject, message=message,
        category=category, priority=priority if priority in ("baixa","normal","alta") else "normal"
    )
    logger.info(f"[ticket] novo ticket #{ticket_id} criado por {user.username}")
    return jsonify({"ok": True, "ticket_id": ticket_id, "message": "Ticket criado com sucesso. Nossa equipe vai responder em breve."})


@app.route("/api/tickets/<int:ticket_id>", methods=["GET"])
@login_required
@rate_limit(limit=60, per=60)
def get_my_ticket(ticket_id: int):
    """Retorna um ticket específico com a thread de mensagens — só o dono ou admin."""
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    from app.database.db_manager import get_ticket
    ticket = get_ticket(ticket_id)
    if not ticket:
        return jsonify({"ok": False, "error": "Ticket não encontrado."}), 404

    if ticket["user_id"] != user.id and not user.is_admin:
        logger.warning(f"[ticket] tentativa de acesso indevido ao ticket #{ticket_id} por {user.username}")
        return jsonify({"ok": False, "error": "Acesso negado."}), 403

    return jsonify({"ok": True, "ticket": ticket})


@app.route("/api/tickets/<int:ticket_id>/reply", methods=["POST"])
@login_required
@rate_limit(limit=30, per=60)
def reply_my_ticket(ticket_id: int):
    """Adiciona uma resposta a um ticket — usuário só pode responder o próprio ticket."""
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    from app.database.db_manager import get_ticket, add_ticket_message
    ticket = get_ticket(ticket_id)
    if not ticket:
        return jsonify({"ok": False, "error": "Ticket não encontrado."}), 404

    if ticket["user_id"] != user.id and not user.is_admin:
        return jsonify({"ok": False, "error": "Acesso negado."}), 403

    data = request.get_json(force=True) or {}
    message = str(data.get("message", "")).strip()
    if not message or len(message) < 2:
        return jsonify({"ok": False, "error": "Mensagem vazia."}), 400
    if len(message) > 5000:
        return jsonify({"ok": False, "error": "Mensagem muito longa."}), 400

    add_ticket_message(ticket_id, user.id, message, is_admin=user.is_admin)
    return jsonify({"ok": True, "message": "Resposta enviada."})


@app.route("/api/tickets/<int:ticket_id>", methods=["DELETE"])
@login_required
@rate_limit(limit=20, per=60)
def delete_my_ticket(ticket_id: int):
    """Exclui um ticket — usuário só pode excluir o próprio (ou admin, qualquer um)."""
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    from app.database.db_manager import get_ticket, delete_ticket
    ticket = get_ticket(ticket_id)
    if not ticket:
        return jsonify({"ok": False, "error": "Ticket não encontrado."}), 404

    if ticket["user_id"] != user.id and not user.is_admin:
        logger.warning(f"[ticket] tentativa de exclusão indevida do ticket #{ticket_id} por {user.username}")
        return jsonify({"ok": False, "error": "Acesso negado."}), 403

    delete_ticket(ticket_id)
    logger.info(f"[ticket] #{ticket_id} excluído por {user.username}")
    return jsonify({"ok": True, "message": "Ticket excluído."})


@app.route("/api/tickets/categories", methods=["GET"])
@login_required
def get_ticket_categories():
    """Retorna as categorias disponíveis para o formulário de ticket."""
    from app.database.db_manager import TICKET_CATEGORIES
    labels = {
        "bug":        "🐛 Bug / Erro no sistema",
        "duvida":     "❓ Dúvida sobre o uso",
        "financeiro": "💰 Questão financeira / trade",
        "seguranca":  "🔒 Segurança da conta",
        "sugestao":   "💡 Sugestão de melhoria",
        "outro":      "📋 Outro assunto",
    }
    return jsonify({"ok": True, "categories": [{"value": c, "label": labels.get(c, c)} for c in TICKET_CATEGORIES]})


@app.route("/api/balance")
@login_required 
@rate_limit(limit=150, per=60)
def api_balance():
    user_id = current_user.id
    now = time.time()
    
    # Verifica se já temos um saldo recente em cache
    if user_id in _balance_cache:
        cached_data = _balance_cache[user_id]
        if (now - cached_data["timestamp"]) < CACHE_EXPIRATION:
            return jsonify({"balance": cached_data["balance"]})
    
    # Se não tem ou expirou, consulta a corretora
    creds = get_api_credentials(user_id)
    balance = 0.0
    if creds and creds.get("api_key") and creds.get("secret_key"):
        try:
            balance = get_balance(creds["api_key"], creds["secret_key"], "USDT")
            balance = float(balance) if balance is not None else 0.0
            log_api_usage(user_id, "/api/balance")
        except Exception as e:
            logger.error(f"[api/balance] Erro para user {user_id}: {e}")
    
    # Salva no cache
    _balance_cache[user_id] = {"balance": balance, "timestamp": now}
        
    return jsonify({"balance": balance})

# ══════════════════════════════════════════════════════════════════════════════
# 🤖 CONTROLE DO BOT — toggle on/off
# BUG CORRIGIDO: era sqlite3.connect() com caminho hardcoded
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/get_bot_status", methods=["GET"])
@login_required
def get_bot_status():
    user = _current_user()
    if not user:
        return jsonify({"error": "Usuário não encontrado."}), 404
    return jsonify({"bot_enabled": user.bot_enabled})


@app.route("/toggle_bot", methods=["POST"])
@login_required
@rate_limit(limit=10, per=60)
def toggle_bot():
    user = _current_user()
    if not user:
        return jsonify({"error": "Usuário não encontrado."}), 404

    data       = request.get_json(force=True) or {}
    new_status = int(data.get("status", 0))

    if new_status not in (0, 1):
        return jsonify({"error": "Status inválido. Use 0 ou 1."}), 400

    user.bot_enabled = new_status
    db.session.commit()
    logger.info(f"[bot] {user.username} — bot_enabled={new_status}")
    _audit("bot_start" if new_status == 1 else "bot_stop", username=user.username, user_id=user.id)
    # Retorna bot_enabled para o JS poder chamar _applyBotStatus diretamente
    return jsonify({"success": True, "bot_enabled": new_status})


# ══════════════════════════════════════════════════════════════════════════════
# 🔬 API MTF (Contexto de Timeframes)
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/mtf", methods=["GET"])
@login_required
@rate_limit(limit=60, per=60)
def api_mtf():
    import json as _json, pathlib as _pl, time as _time
    mtf_file = _pl.Path("app") / "database" / "mtf_cache.json"
    try:
        data = _json.loads(mtf_file.read_text(encoding="utf-8"))
        data["stale"] = (int(_time.time()) - data.get("ts", 0)) > 360  # 6min — um ciclo do bot + margem
        return jsonify(data)
    except Exception:
        return jsonify({"h1_ok": False, "m15_ok": False, "stale": True})

# ══════════════════════════════════════════════════════════════════════════════
# ⚙️  CONFIG DO BOT (por usuário)
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
# 📋 LOG TAIL — últimas N linhas do bot.log para o terminal do dashboard
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/logs", methods=["GET"])
@login_required
@rate_limit(limit=60, per=60)
def api_logs():
    import pathlib as _pl
    n = min(int(request.args.get("n", 40)), 200)

    # Lê o log isolado do usuário logado (bot_{username}.log)
    # gerado pelo watcher ao iniciar o bot com --user {username}
    username = current_user.username
    lfile = _pl.Path(LOG_DIR) / f"bot_{username}.log"

    # Fallback para bot.log legado caso o arquivo do usuário não exista
    if not lfile.exists():
        lfile = _pl.Path(LOG_DIR) / "bot.log"
    if not lfile.exists():
        return jsonify({"lines": []})
    try:
        with open(lfile, "rb") as f:
            f.seek(0, 2)
            size  = f.tell()
            chunk = min(size, 32768)
            f.seek(max(0, size - chunk))
            raw   = f.read().decode("utf-8", errors="replace")
        lines = [l for l in raw.splitlines() if l.strip()][-n:]
        return jsonify({"lines": lines})
    except Exception as e:
        logger.error(f"[api/logs] {e}")
        return jsonify({"lines": []})


@app.route("/api/config", methods=["GET"])
@scoped_to_user
@rate_limit(limit=60, per=60)
def api_config_get():
    user = _current_user()
    if not user:
        return jsonify({}), 404
    return jsonify({
        "stop_loss":            user.stop_loss,
        "min_profit_to_trail":  user.min_profit_to_trail,
        "tp_partial_pct":       user.tp_partial_pct,
        "tp_partial_qty":       user.tp_partial_qty,
        "risk_per_trade":       user.risk_per_trade,
        "breakeven_trigger_pct":user.breakeven_trigger_pct,
    })


@app.route("/api/config", methods=["POST"])
@scoped_to_user
@rate_limit(limit=20, per=60)
def api_config_post():
    raw = request.get_json(force=True) or {}
    cfg, errors = validate_config(raw)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    user = _current_user()
    if not user:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404

    user.stop_loss             = float(cfg.get("stop_loss",             user.stop_loss))
    user.min_profit_to_trail   = float(cfg.get("min_profit_to_trail",   user.min_profit_to_trail))
    user.tp_partial_pct        = float(cfg.get("tp_partial_pct",        user.tp_partial_pct))
    user.tp_partial_qty        = float(cfg.get("tp_partial_qty",        user.tp_partial_qty))
    user.risk_per_trade        = float(cfg.get("risk_per_trade",        user.risk_per_trade))
    user.breakeven_trigger_pct = float(cfg.get("breakeven_trigger_pct", user.breakeven_trigger_pct))
    db.session.commit()
    logger.info(f"[config] salvo para {user.username}: {cfg}")
    return jsonify({"ok": True, "config": cfg})


# ══════════════════════════════════════════════════════════════════════════════
# 📈 API STATE
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/api/state")
@scoped_to_user
@rate_limit(limit=150, per=60)
def api_state():
    # Usando o get_all_positions
    from app.database.db_manager import get_all_positions as _get_pos

    symbol = request.args.get("symbol", "ETHUSDT").upper()

    with _cache_lock:
        data = dict(_cache)
    
    # 2. As posições são buscadas pelo ID do usuário logado
    data["positions"] = _get_pos(g.user_id)
    
    # Busca chaves apenas para verificar se está configurado (para o ícone na tela)
    creds = get_api_credentials(g.user_id)

    if symbol != "ETHUSDT" and BOT_CONNECTED:
        try:
            candles_raw = fetch_candles(symbol, INTERVAL, 80)
            if candles_raw:
                df = pd.DataFrame(
                    candles_raw,
                    columns=["ts", "open", "high", "low", "close", "volume", "amount"],
                )
                for col in ["open", "high", "low", "close", "volume"]:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                df.dropna(inplace=True)
                sym_candles = [
                    {
                        "t": int(r["ts"]) // 1000 if r["ts"] > 1e10 else int(r["ts"]),
                        "o": float(r["open"]), "h": float(r["high"]),
                        "l": float(r["low"]),  "c": float(r["close"]),
                        "v": float(r["volume"]),
                    }
                    for _, r in df.iterrows()
                ]
                data["candles"] = sym_candles
                data["price"]   = sym_candles[-1]["c"] if sym_candles else data["price"]
        except Exception as exc:
            logger.warning(f"[state] erro candles {symbol}: {exc}")

    candles = data["candles"]
    closes  = [c["c"] for c in candles]
    volumes = [c["v"] for c in candles]
    price   = data["price"] or (closes[-1] if closes else 0)

    def _last(series: pd.Series) -> Optional[float]:
        """Extrai o último valor de uma Series como float, ou None se
        não houver candles suficientes (NaN) — mesma semântica de retorno
        que as funções antigas baseadas em listas tinham."""
        if series is None or series.empty:
            return None
        v = series.iloc[-1]
        return None if pd.isna(v) else float(v)

    close_s = pd.Series(closes)
    df_ind  = pd.DataFrame(candles).rename(
        columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"}
    )

    rsi    = _last(calc_rsi(close_s, 14))
    ema20  = _last(calc_ema(close_s, 20))
    ema50  = _last(calc_ema(close_s, 50))
    ema200 = _last(calc_ema(close_s, 200))
    _bb_u, _bb_m, _bb_l = calc_bollinger(close_s, 20)
    bb_upper, bb_mid, bb_lower = _last(_bb_u), _last(_bb_m), _last(_bb_l)
    atr    = _last(calc_atr(df_ind, 14)) if not df_ind.empty else None
    atr_pct = round((atr / price * 100), 3) if atr and price else None
    _macd, _macd_sig, _macd_hist = calc_macd(close_s)
    macd, macd_signal, macd_hist = _last(_macd), _last(_macd_sig), _last(_macd_hist)
    adx    = _last(calc_adx(df_ind, 14)[0]) if not df_ind.empty else None

    vol_20       = sum(volumes[-20:]) / min(20, len(volumes)) if len(volumes) >= 5 else None
    vol_5        = sum(volumes[-5:])  / 5                     if len(volumes) >= 5 else None
    volume_ratio = round(vol_5 / vol_20, 2) if vol_20 and vol_20 > 0 else None
    volume_ok    = (volume_ratio >= 0.5)    if volume_ratio is not None else None

    score, score_reasons = calc_display_reversal_score(candles)

    # ── Modo do Comandante (lido do cache do bot) ─────────────────────────────
    # O bot escreve o modo atual no mtf_cache.json a cada ciclo.
    # O dashboard lê isso para mostrar o modo ativo no card do Comandante.
    import json as _json, pathlib as _pl
    _mtf_file = _pl.Path(DATABASE_DIR) / "mtf_cache.json"
    _cmd_mode = "STANDBY"
    _cmd_conf = 0.0
    _cmd_scores = {"PUMP": 0.0, "REVERSAL": 0.0, "BREAKOUT": 0.0}
    _mtf_data_raw = {}
    try:
        _mtf_data_raw = _json.loads(_mtf_file.read_text(encoding="utf-8"))
        _cmd_mode   = _mtf_data_raw.get("cmd_mode",   "STANDBY")
        _cmd_conf   = float(_mtf_data_raw.get("cmd_conf",   0.0))
        _cmd_scores = _mtf_data_raw.get("cmd_scores",  _cmd_scores)
    except Exception:
        pass

    # ── Estado da IA confirmadora (mesmo mtf_cache.json — ver _save_ai_state()
    # em bot_v6.py). Só existe depois que o bot já tentou confirmar pelo
    # menos um sinal com AI_CONFIRM_ENABLED=1 — antes disso fica None e o
    # dashboard mostra "aguardando sinal".
    _ai_state = _mtf_data_raw.get("ai_state")
    if _ai_state:
        _ai_state = {**_ai_state, "age_s": round(time.time() - _ai_state.get("ts", 0), 1)}

    structure = (
        "bullish" if ema20 and ema50 and ema20 > ema50 else
        "bearish" if ema20 and ema50 and ema20 < ema50 else
        "lateral"
    )
    impulse = bool((macd_hist or 0) > 0 and (rsi or 0) < 55)
    market_status = (
        "Mercado em Alta" if structure == "bullish" else
        "Mercado Fraco"   if structure == "bearish" else
        "Analisando..."
    )

    ATR_TRAIL_MULTIPLIER = 2.2  # espelha ATR_STOP_MULTIPLIER de bot_v6.py — manter alinhado
    positions_enriched = {}
    for sym, pos in data["positions"].items():
        bp  = pos.get("buy_price", 0)
        qty = pos.get("quantity",  0)
        _dyn_stop = pos.get("dynamic_stop") or bp * 0.987
        _trail_px = _dyn_stop
        if pos.get("trailing_active") and atr:
            _atr_trail = (pos.get("max_price") or bp) - atr * ATR_TRAIL_MULTIPLIER
            _trail_px = max(_atr_trail, _dyn_stop)
        positions_enriched[sym] = {
            **pos,
            "current_price": price,
            "pnl_pct":   round(((price / bp) - 1) * 100, 3) if bp else 0,
            "pnl_usd":   round((price - bp) * qty,        4) if bp else 0,
            # BUG CORRIGIDO (set/2026): "stop_price" buscava a chave
            # "dynamic_stop_pct", que bot_v6.py nunca grava na posição — só
            # existe "dynamic_stop" (preço absoluto). O .get() caía sempre no
            # fallback hardcoded de 0.013 (1.3%), então o campo "Stop" do
            # dashboard nunca refletia o STOP_LOSS_PERCENT real configurado
            # pelo usuário; quem mostrava o valor real era o campo "Trail".
            # Agora os dois refletem a mesma fonte de verdade (dynamic_stop),
            # já que bot_v6.py mantém um único stop evolutivo, não dois
            # valores separados de stop-inicial vs trailing.
            "stop_price":  round(_dyn_stop, 4),
            # Nível REAL de saída por trailing: o bot_v6.py vende quando o preço
            # cai abaixo de (max_price - ATR×ATR_STOP_MULTIPLIER), ou do stop
            # evolutivo (dynamic_stop) se este for maior. Esse trail de ATR não
            # é gravado na posição, então é recalculado aqui a partir do ATR(14)
            # do gráfico. É uma estimativa: o bot usa as últimas 20 velas, então
            # pode divergir por centavos do valor que aparece no bot.log.
            "trail_price": round(_trail_px, 4),
            "trail_is_estimate": bool(pos.get("trailing_active") and atr),
        }

    market_ticker = {}
    try:
        r = requests.get(
            "https://api.bybit.com/v5/market/tickers",
            params={"category": "spot", "symbol": "ETHUSDT"},
            timeout=4,
        )
        j = r.json()
        tickers = j.get("result", {}).get("list", []) if j.get("retCode") == 0 else []
        t = tickers[0] if tickers else {}

        last_price = float(t.get("lastPrice", 0))
        # Bybit já entrega a variação 24h pronta (fração decimal, ex: 0.0123 = +1.23%)
        change_pct = float(t.get("price24hPcnt", 0)) * 100

        market_ticker = {
            "change_24h": round(change_pct, 2),
            "index_price": round(last_price, 2),
            "high_24h":    round(float(t.get("highPrice24h", 0)), 2),
            "low_24h":     round(float(t.get("lowPrice24h",  0)), 2),
            "vol_eth":     round(float(t.get("volume24h",    0)) / 1_000, 1),
        }
    except Exception as exc:
        logger.debug(f"[ticker24h] erro: {exc}")

    return jsonify({
        "price":         price,
        "market_status": market_status,
        "market":        market_ticker,
        "impulse":       impulse,
        "structure":     structure,
        "positions":     positions_enriched,
        "stats":         data["stats"],
        "last_updated":  data["last_updated"],
        "demo_mode":     not BOT_CONNECTED,
        "indicators": {
            "rsi":          rsi,
            "ema20":        ema20,
            "ema50":        ema50,
            "ema200":       ema200,
            "bb_upper":     bb_upper,
            "bb_mid":       bb_mid,
            "bb_lower":     bb_lower,
            "atr":          atr,
            "atr_pct":      atr_pct,
            "atr_ok":       (atr_pct >= 0.3) if atr_pct else False,
            "volume_ok":    volume_ok,
            "volume_ratio": volume_ratio,
            "vol_ratio":    volume_ratio,  # alias — dashboard.js usa este nome nos filtros
            "macd":         macd,
            "macd_signal":  macd_signal,
            "macd_hist":    macd_hist,
            "adx":          adx,
        },
        "reversal_score": {"score": score, "max": 5, "min": 3, "reasons": score_reasons},
        "comandante": {
            "mode":   _cmd_mode,
            "conf":   _cmd_conf,
            "scores": _cmd_scores,
            "ai":     _ai_state,   # None se IA nunca rodou, ou dict com verdict/confidence/etc
        },
        "candles": candles[-60:],
        "api_configured": bool(creds and creds.get("api_key"))
    })
    

@app.route("/auth/setup-2fa", methods=["POST"])
@login_required
def setup_2fa():
    secret = pyotp.random_base32()
    session['temp_secret'] = secret
    uri = gerar_url_qr(current_user.username, secret)  # corrigido: .email → .username
    return jsonify({"secret": secret, "uri": uri})

@app.route("/auth/confirm-2fa", methods=["POST"])
@login_required
def confirm_2fa():
    data = request.json
    secret = data.get('secret') or session.get('temp_secret')

    if secret and pyotp.TOTP(secret).verify(data['code']):
        salvar_totp_seguro(current_user, secret)  # corrigido: usa criptografia Fernet
        session.pop('temp_secret', None)
        return jsonify({"ok": True})

    return jsonify({"ok": False}), 200

def gerar_url_qr(username, secret):
    # Aqui o 'name' será o seu username do banco de dados
    return pyotp.totp.TOTP(secret).provisioning_uri(name=username, issuer_name="AmtechBot")
# ══════════════════════════════════════════════════════════════════════════════
# 📊 ROTAS AUXILIARES
# ══════════════════════════════
@app.route("/api/history")
@scoped_to_user
@rate_limit(limit=150, per=60)
def api_history():
    from app.database.db_manager import get_all_trades as _get_trades
    history = _get_trades(g.user_id)
    return jsonify(history[-100:])


@app.route("/api/history/export")
@scoped_to_user
@rate_limit(limit=10, per=60)
def api_history_export():
    """
    Export do histórico em CSV. Aceita ?period=daily|weekly|monthly|total
    (padrão: total = sem filtro). Gerado sob demanda — nada salvo em disco.
    """
    import csv, io
    from app.database.db_manager import get_all_trades as _get_trades

    period = request.args.get("period", "total").lower()
    history = _get_trades(g.user_id)
    closed  = [r for r in history if r.get("exit_reason")]

    if period != "total":
        now = datetime.now(timezone.utc)
        filtrados = []
        for r in closed:
            ts_raw = r.get("closed_at") or r.get("timestamp") or ""
            try:
                ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
            except Exception:
                continue
            if period == "daily" and ts.date() == now.date():
                filtrados.append(r)
            elif period == "weekly" and (now - ts).days <= 7:
                filtrados.append(r)
            elif period == "monthly" and ts.year == now.year and ts.month == now.month:
                filtrados.append(r)
        closed = filtrados

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Hora", "Lado", "Preco", "PnL_pct", "PnL_usd", "Motivo"])
    for r in closed:
        pnl_usd   = float(r.get("pnl_usd") or 0)
        resultado = "WIN" if pnl_usd >= 0 else "LOSS"
        ts        = r.get("closed_at") or r.get("timestamp") or ""
        preco     = float(r.get("price") or 0)
        pnl_pct   = float(r.get("pnl_pct") or 0)
        writer.writerow([ts, resultado, f"{preco:.2f}", f"{pnl_pct:.2f}", f"{pnl_usd:.4f}", r.get("exit_reason") or ""])

    filename = f"amtechbot_historico_{period}_{datetime.now().strftime('%Y-%m-%d')}.csv"
    resp = Response(buf.getvalue(), mimetype="text/csv")
    resp.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return resp


@app.route("/api/stats")
@scoped_to_user
@rate_limit(limit=150, per=60)
def api_stats():
    # exclude_sentinels=False para incluir trades migrados do CSV (indicators_valid=0)
    history = get_ml_dataset(user_id=g.user_id, exclude_sentinels=False)
    stats   = compute_stats(history)
    # CORREÇÃO: retorna snake_case para compatibilidade com o JS (updateStats)
    return jsonify({
        "total_trades":   stats.get("total_trades",   0),
        "wins":           stats.get("wins",           0),
        "losses":         stats.get("losses",         0),
        "win_rate":       stats.get("win_rate",       0),
        "total_pnl_usd":  stats.get("total_pnl_usd",  0),
        "month_pnl_usd":  stats.get("month_pnl_usd",  0),
        "today_pnl_usd":  stats.get("today_pnl_usd",  0),
    })


@app.route("/api/test-connection", methods=["GET"])
@login_required
@rate_limit(limit=10, per=60)
def api_test_connection():
    """
    Testa a conectividade com a Bybit usando as credenciais do usuário logado.
    Chamado pelo botão "🔌 Testar" na aba API Settings do dashboard.
    BUG CORRIGIDO: rota era chamada no dashboard.js mas não existia no server → 404.
    """
    user = _current_user()
    if not user:
        return jsonify({"ok": False, "message": "Usuário não autenticado."}), 401

    creds = get_api_credentials(user.id)
    if not creds or not creds.get("api_key"):
        return jsonify({"ok": False, "message": "Credenciais não configuradas."}), 400

    try:
        api_k = creds["api_key"]
        api_s = creds.get("secret_key", "")
        balance = get_balance(api_k, api_s, "USDT")
        log_api_usage(user.id, "/api/test-connection")
        return jsonify({
            "ok":      True,
            "message": f"Conexão OK! Saldo USDT: {float(balance or 0):.2f}",
        })
    except Exception as exc:
        logger.warning(f"[test-connection] erro: {exc}")
        return jsonify({"ok": False, "message": str(exc)}), 502


@app.route("/api/market")
@login_required
@rate_limit(limit=30, per=60)
def api_market():
    # SEGURANÇA: sistema opera exclusivamente ETH/USDT — não há motivo de
    # negócio para aceitar qualquer string aqui. Reduz a superfície de
    # ataque contra fetch_market_intelligence() (bybit_api.py), que não
    # temos como auditar o parsing interno de `market` neste momento.
    ALLOWED_MARKETS = {"ETHUSDT"}
    market = request.args.get("market", "ETHUSDT").upper()
    if market not in ALLOWED_MARKETS:
        return jsonify({"error": "Mercado não suportado."}), 400
    return jsonify(fetch_market_intelligence(market))


@app.route("/auth/price")
@login_required
def auth_price():
    with _cache_lock:
        return jsonify({"price": _cache.get("price")})


@app.route("/auth/market_ticker")
@login_required
def auth_market_ticker():
    try:
        r    = requests.get(
            "https://api.bybit.com/v5/market/tickers",
            params={"category": "spot"}, timeout=5,
        )
        data = r.json()
        if data and data.get("retCode") == 0:
            ticker_list = data.get("result", {}).get("list", [])
            ticker = {t["symbol"]: t for t in ticker_list}
            result = {}
            for coin, key in [("ETH", "ETHUSDT"), ("BTC", "BTCUSDT"), ("SOL", "SOLUSDT")]:
                t = ticker.get(key)
                if t:
                    last   = float(t["lastPrice"])
                    change = float(t.get("price24hPcnt", 0)) * 100
                    result[coin] = {
                        "price":    f"${last:,.2f}" if coin != "BTC" else f"${last:,.0f}",
                        "change":   f"{change:+.2f}%",
                        "is_green": change >= 0,
                    }
            return jsonify(result)
    except Exception as exc:
        logger.warning(f"[ticker] erro: {exc}")
    return jsonify({"ETH": {"price": "$0.00", "change": "+0.00%", "is_green": True}})


# ══════════════════════════════════════════════════════════════════════════════
# 🏠 ROTA PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/")
@login_required
def index():
    if not current_user.is_authenticated:
        return redirect(url_for("login_page"))
    return render_template("dashboard.html")


# ══════════════════════════════════════════════════════════════════════════════
# 🏁 INICIALIZAÇÃO
# ══════════════════════════════════════════════════════════════════════════════


with app.app_context():
    db.create_all()
    # Migração: adiciona breakeven_trigger_pct em bancos já existentes
    # (db.create_all() só cria tabelas novas, não adiciona colunas em tabelas
    # já existentes). trailing_stop foi removida do model mas a coluna antiga
    # permanece no banco sem uso — não precisa de DROP, é inofensiva.
    try:
        db.session.execute(db.text(
            "ALTER TABLE users ADD COLUMN breakeven_trigger_pct REAL DEFAULT 0.009"
        ))
        db.session.commit()
        logger.info("[db] coluna breakeven_trigger_pct adicionada.")
    except Exception:
        db.session.rollback()  # coluna já existe — normal em execuções subsequentes
    # Garante que a tabela api_credentials existe (pode não estar no model SQLAlchemy)
    try:
        db.session.execute(db.text("""
            CREATE TABLE IF NOT EXISTS api_credentials (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL UNIQUE,
                exchange   TEXT    NOT NULL DEFAULT 'bybit',
                api_key    TEXT    NOT NULL,
                secret_key TEXT    NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """))
        db.session.commit()
    except Exception as _e:
        logger.warning(f"[db] api_credentials table check: {_e}")
    # Garante que a tabela api_usage_log existe — registra USO das chaves,
    # nunca as chaves em si (recomendação #3 da auditoria de segurança).
    try:
        db.session.execute(db.text("""
            CREATE TABLE IF NOT EXISTS api_usage_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                endpoint   TEXT    NOT NULL,
                ip         TEXT,
                user_agent TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """))
        db.session.execute(db.text("""
            CREATE INDEX IF NOT EXISTS idx_api_usage_log_user_created
            ON api_usage_log (user_id, created_at DESC)
        """))
        db.session.commit()
    except Exception as _e:
        logger.warning(f"[db] api_usage_log table check: {_e}")
    # Garante que a tabela honeypot_hits existe — registra tentativas de
    # acesso às rotas-isca (honeypot_bp), usadas para detectar scanners/bots.
    try:
        db.session.execute(db.text("""
            CREATE TABLE IF NOT EXISTS honeypot_hits (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                ip         TEXT,
                path       TEXT    NOT NULL,
                user_agent TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """))
        db.session.execute(db.text("""
            CREATE INDEX IF NOT EXISTS idx_honeypot_hits_created
            ON honeypot_hits (created_at DESC)
        """))
        db.session.commit()
    except Exception as _e:
        logger.warning(f"[db] honeypot_hits table check: {_e}")
    # Valida configuração de segurança na inicialização
    from app.security import validate_security_config
    _sec_issues = validate_security_config()
    _criticos   = [i for i in _sec_issues if "CRÍTICO" in i]
    _avisos     = [i for i in _sec_issues if i not in _criticos]

    for _i in _avisos:
        logger.warning(f"[security] {_i}")

    if _criticos:
        for _i in _criticos:
            logger.critical(f"[security] {_i}")
        raise RuntimeError(
            "Boot abortado: problemas CRÍTICOS de segurança detectados no .env. "
            "Corrija-os antes de subir o servidor (veja os logs [security] acima)."
        )



# ══════════════════════════════════════════════════════════════════════════════
# 🔧 BLUEPRINTS — registrados aqui para evitar importação circular
# db, User e app já estão definidos neste ponto
# ══════════════════════════════════════════════════════════════════════════════
from app.dashboard.admin_routes import admin_bp, register_error_handlers
app.register_blueprint(admin_bp)
register_error_handlers(app)

from app.dashboard.honeypot_routes import honeypot_bp
app.register_blueprint(honeypot_bp)

from app.dashboard.health_routes import health_bp
app.register_blueprint(health_bp)


# ══════════════════════════════════════════════════════════════════════════════
# 🚀 ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    _start_updater()
    logger.info("=" * 55)
    logger.info("  BOT DASHBOARD — v6.7 ETH")
    logger.info(f"  Base : {RAIZ_PROJETO}")
    logger.info(f"  DB   : {DB_PATH}")
    logger.info(f"  Modo : {'LIVE' if BOT_CONNECTED else 'DEMO'}")
    logger.info("  URL  : http://localhost:5000")
    logger.info("=" * 55)
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)