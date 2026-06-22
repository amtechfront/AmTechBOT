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
import requests
from dotenv import load_dotenv
from flask import (
    Flask, jsonify, redirect, render_template,
    request, send_from_directory, session, url_for,
)
from flask_bcrypt import Bcrypt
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



from app.dashboard.indicators import (
    calc_rsi, calc_ema, calc_bollinger,
    calc_atr, calc_macd, calc_score_reversal, calc_adx,
)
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
cipher = Fernet(ENCRYPTION_KEY.encode())

# ── FUNÇÕES DE SEGURANÇA (HELPER) ──────────────────────────────────────────────

def salvar_totp_seguro(user, secret_raw):
    """Criptografa o segredo e salva no objeto do usuário."""
    encrypted_secret = cipher.encrypt(secret_raw.encode()).decode()
    user.totp_secret = encrypted_secret
    db.session.commit()

def validar_totp_seguro(user, code):
    """Descriptografa o segredo e valida o código do Google Authenticator."""
    if not user.totp_secret:
        return False
    # Descriptografa
    decrypted_secret = cipher.decrypt(user.totp_secret.encode()).decode()
    totp = pyotp.TOTP(decrypted_secret)
    return totp.verify(code)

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

app.secret_key = _load_or_create_secret()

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

login_manager.login_view    = "login_page"
login_manager.login_message = "Por favor, faça login para continuar."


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
    trailing_stop       = db.Column(db.Float,   default=0.008)
    tp_partial_pct      = db.Column(db.Float,   default=0.025)
    tp_partial_qty      = db.Column(db.Float,   default=0.50)
    risk_per_trade      = db.Column(db.Float,   default=0.95)
    bot_enabled         = db.Column(db.Integer, default=1)

    def set_password(self, raw: str) -> None:
        self.password_hash = bcrypt.generate_password_hash(raw).decode("utf-8")

    def check_password(self, raw: str) -> bool:
        return bcrypt.check_password_hash(self.password_hash, raw)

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
    """Retorna as credenciais de API apenas se existirem no registro do usuário."""
    user = db.session.get(User, int(user_id))
    
    # 1. Se o usuário não existe ou NÃO TEM CHAVES REGISTRADAS, retorna vazio.
    # NUNCA busque chaves de outro lugar!
    if not user or not user.api_key or not user.secret_key:
        return {}

    try:
        from app.security import decrypt_credential
        api_key = decrypt_credential(user.api_key)
        secret_key = decrypt_credential(user.secret_key)
    except Exception as exc:
        logger.warning(f"[credentials] decryption falhou para usuário {user_id}: {exc}")
        return {} # Retorna vazio se a descriptografia falhar
        
    return {"api_key": api_key, "secret_key": secret_key}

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
    from app.api.coinex_api import fetch_candles, get_balance, fetch_market_intelligence

    BOT_CONNECTED = True
    logger.info("Módulos CoinEx importados com sucesso.")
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
MAX_ATTEMPTS          = 1999
BLOCK_SECONDS         = 1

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
    Registra uma tentativa falhada. Quando o contador atinge MAX_ATTEMPTS,
    coloca o IP em bloqueio por BLOCK_SECONDS segundos.
    """
    if not _redis_available():
        # Fallback simples para evitar quebrar o sistema em ambientes de dev sem Redis.
        logger.warning("[rate‑limit] Redis indisponível – ignorando registro de falha.")
        return
    try:
        attempts_key = f"{ATTEMPTS_KEY_PREFIX}{ip}"
        block_key    = f"{BLOCK_KEY_PREFIX}{ip}"

        pipe = redis_client.pipeline()
        pipe.incr(attempts_key)               # aumenta o contador
        pipe.expire(attempts_key, BLOCK_SECONDS)  # garante que o contador some após o período
        count, _ = pipe.execute()             # count = novo valor do contador

        if count >= MAX_ATTEMPTS:
            # Define o bloqueio (se já existir, apenas renova o TTL)
            redis_client.setex(block_key, BLOCK_SECONDS, "1")
            logger.warning(f"[rate‑limit] IP {ip} bloqueado por {BLOCK_SECONDS}s após {count} tentativas.")
    except RedisError as exc:  # pragma: no cover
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
                            columns=["ts", "open", "close", "high", "low", "volume", "amount"],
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
            return jsonify({
                "ok": True,
                "require_2fa_setup": True,
                "message": "Contas de administrador exigem 2FA. Configure agora para continuar.",
            })

        # VERIFICAÇÃO 2FA: Se o usuário tiver um segredo, não logamos ainda!
        if user.totp_secret:
            session["pending_2fa_user"] = username  # Armazena o user para a verificação
            logger.info(f"[auth] 2FA pendente para: {_log_safe(username)}")
            return jsonify({"ok": True, "require_2fa": True})

        # FLUXO DE LOGIN NORMAL (Sem 2FA) — só permitido para não-admins
        login_user(user, remember=True, duration=timedelta(hours=8))
        session["logged_in"] = True
        session["username"]  = username
        session.permanent    = True
        logger.info(f"[auth] login OK: {_log_safe(username)} ({ip})")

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
    return jsonify({"ok": False, "error": "Credenciais inválidas."}), 401


@app.route("/auth/register", methods=["POST"])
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
    logout_user()
    session.clear()
    logger.info(f"[auth] logout: {_log_safe(username)}")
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
        return jsonify({"ok": True})
        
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
        return jsonify({"ok": True, "redirect": url_for("index")})

    logger.warning(f"[auth] código 2FA inválido no setup obrigatório: {_log_safe(username)}")
    return jsonify({"ok": False, "error": "Código inválido."}), 401

@app.route('/auth/mfa/verify-login', methods=['POST'])
def verify_login_2fa():
    # 1. Pega o código enviado pelo usuário no input que criamos no HTML
    code = request.json.get('code')
    
    # 2. Recupera o nome de usuário que está "esperando" na sessão
    username = session.get('pending_2fa_user')
    if not username:
        return jsonify({"ok": False, "error": "Sessão expirada"})
        
    # 3. Busca o usuário no banco
    user = db.session.execute(db.select(User).filter_by(username=username)).scalar_one_or_none()
    
    # 4. Usa a função que criamos para validar o código (já descriptografa o segredo)
    if user and validar_totp_seguro(user, code):
        login_user(user, remember=True, duration=timedelta(hours=8))
        session["logged_in"] = True
        session["username"]  = user.username
        session.permanent    = True
        session.pop("pending_2fa_user", None)
        return jsonify({"ok": True, "redirect": url_for("index")})

    # ← CORRIGIDO: retorno explícito em caso de falha (evita HTTP 500)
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
    return jsonify({
        "username":   user.username,
        "has_api":    bool(user.api_key),
        "is_admin":   user.is_admin,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    })


@app.route("/api/credentials", methods=["GET"])
@scoped_to_user
@rate_limit(limit=60, per=60)
def get_credentials():
    user = _current_user()
    if not user or not user.api_key:
        return jsonify({
            "has_api_key": False, "has_secret_key": False, "exchange": "coinex",
            "has_2fa": bool(user and user.totp_secret),
        })
    api_key    = decrypt_credential(user.api_key)
    secret_key = decrypt_credential(user.secret_key or "")
    return jsonify({
        "has_api_key":    bool(api_key),
        "has_secret_key": bool(secret_key),
        "exchange": "coinex",
        "has_2fa": bool(user.totp_secret),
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

    # SEGURANÇA: se o usuário tem 2FA configurado, exige o código para
    # alterar credenciais. Sem isso, um cookie de sessão roubado bastaria
    # para trocar as API keys e desviar o bot para outra conta CoinEx.
    # Se o usuário NÃO tem 2FA ativo, permite normalmente (não bloqueia
    # quem ainda não configurou — mesmo critério usado no login).
    if user.totp_secret:
        totp_token = raw.get("totp_token")
        if not totp_token or not validar_totp_seguro(user, totp_token):
            logger.warning(f"[credentials] tentativa de alterar chaves sem 2FA válido: {user.username}")
            return jsonify({"ok": False, "error": "Código 2FA inválido ou ausente."}), 401

    user.api_key    = encrypt_credential(data["api_key"])
    user.secret_key = encrypt_credential(data["secret_key"])
    db.session.commit()
    logger.info(f"[credentials] chaves atualizadas: {user.username}")
    return jsonify({"ok": True, "message": "Chaves salvas com sucesso."})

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
        "stop_loss":           user.stop_loss,
        "min_profit_to_trail": user.min_profit_to_trail,
        "trailing_stop":       user.trailing_stop,
        "tp_partial_pct":      user.tp_partial_pct,
        "tp_partial_qty":      user.tp_partial_qty,
        "risk_per_trade":      user.risk_per_trade,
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

    user.stop_loss           = float(cfg.get("stop_loss",           user.stop_loss))
    user.min_profit_to_trail = float(cfg.get("min_profit_to_trail", user.min_profit_to_trail))
    user.trailing_stop       = float(cfg.get("trailing_stop",       user.trailing_stop))
    user.tp_partial_pct      = float(cfg.get("tp_partial_pct",      user.tp_partial_pct))
    user.tp_partial_qty      = float(cfg.get("tp_partial_qty",      user.tp_partial_qty))
    user.risk_per_trade      = float(cfg.get("risk_per_trade",      user.risk_per_trade))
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
                    columns=["ts", "open", "close", "high", "low", "volume", "amount"],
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

    rsi    = calc_rsi(closes, 14)
    ema20  = calc_ema(closes, 20)
    ema50  = calc_ema(closes, 50)
    ema200 = calc_ema(closes, 200)
    bb_upper, bb_mid, bb_lower = calc_bollinger(closes, 20)
    atr    = calc_atr(candles, 14)
    atr_pct = round((atr / price * 100), 3) if atr and price else None
    macd, macd_signal, macd_hist = calc_macd(closes)
    adx    = calc_adx(candles, 14)

    vol_20       = sum(volumes[-20:]) / min(20, len(volumes)) if len(volumes) >= 5 else None
    vol_5        = sum(volumes[-5:])  / 5                     if len(volumes) >= 5 else None
    volume_ratio = round(vol_5 / vol_20, 2) if vol_20 and vol_20 > 0 else None
    volume_ok    = (volume_ratio >= 0.5)    if volume_ratio is not None else None

    score, score_reasons = calc_score_reversal(candles)

    # ── Modo do Comandante (lido do cache do bot) ─────────────────────────────
    # O bot escreve o modo atual no mtf_cache.json a cada ciclo.
    # O dashboard lê isso para mostrar o modo ativo no card do Comandante.
    import json as _json, pathlib as _pl
    _mtf_file = _pl.Path(DATABASE_DIR) / "mtf_cache.json"
    _cmd_mode = "STANDBY"
    _cmd_conf = 0.0
    _cmd_scores = {"PUMP": 0.0, "REVERSAL": 0.0, "BREAKOUT": 0.0}
    try:
        _mtf_data = _json.loads(_mtf_file.read_text(encoding="utf-8"))
        _cmd_mode   = _mtf_data.get("cmd_mode",   "STANDBY")
        _cmd_conf   = float(_mtf_data.get("cmd_conf",   0.0))
        _cmd_scores = _mtf_data.get("cmd_scores",  _cmd_scores)
    except Exception:
        pass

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

    positions_enriched = {}
    for sym, pos in data["positions"].items():
        bp  = pos.get("buy_price", 0)
        qty = pos.get("quantity",  0)
        positions_enriched[sym] = {
            **pos,
            "current_price": price,
            "pnl_pct":   round(((price / bp) - 1) * 100, 3) if bp else 0,
            "pnl_usd":   round((price - bp) * qty,        4) if bp else 0,
            "stop_price":  round(bp * (1 - pos.get("dynamic_stop_pct", 0.013)), 4),  # ← usa SL real
            "trail_price": round(pos.get("dynamic_stop", bp * 0.987), 4),             # ← usa trail real
        }

    market_ticker = {}
    try:
        r = requests.get(
            "https://api.coinex.com/v2/spot/ticker?market=ETHUSDT", timeout=4
        )
        j = r.json()
        t = (
            j.get("data", [{}])[0]
            if isinstance(j.get("data"), list)
            else j.get("data", {})
        )
        
        last_price = float(t.get("last", 0))
        open_price = float(t.get("open", 0))

        # Calcular a variação percentual (se open_price for 0, evita erro de divisão)
        if open_price > 0:
            change_pct = ((last_price - open_price) / open_price) * 100
        else:
            change_pct = 0.0
            
        market_ticker = {
            "change_24h": round(change_pct, 2),
            "index_price": round(float(t.get("last",        0)), 2),
            "high_24h":    round(float(t.get("high",        0)), 2),
            "low_24h":     round(float(t.get("low",         0)), 2),
            "vol_eth":     round(float(t.get("volume",      0)) / 1_000, 1),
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
    Testa a conectividade com a CoinEx usando as credenciais do usuário logado.
    Chamado pelo botão "🔌 Testar" na aba API Settings do dashboard.
    BUG CORRIGIDO: rota era chamada no dashboard.js mas não existia no server → 404.
    """
    user = _current_user()
    if not user or not user.api_key:
        return jsonify({"ok": False, "message": "Credenciais não configuradas."}), 400

    try:
        api_k = decrypt_credential(user.api_key)
        api_s = decrypt_credential(user.secret_key or "")
        balance = get_balance(api_k, api_s, "USDT")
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
    market = request.args.get("market", "ETHUSDT").upper()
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
        r    = requests.get("https://api.coinex.com/v1/market/ticker/all", timeout=5)
        data = r.json()
        if data and data.get("code") == 0:
            ticker = data["data"]["ticker"]
            result = {}
            for coin, key in [("ETH", "ETHUSDT"), ("BTC", "BTCUSDT"), ("SOL", "SOLUSDT")]:
                t = ticker.get(key)
                if t:
                    last   = float(t["last"])
                    op     = float(t.get("open", last))
                    change = ((last - op) / op * 100) if op > 0 else 0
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
    


# ══════════════════════════════════════════════════════════════════════════════
# 🔧 BLUEPRINTS — registrados aqui para evitar importação circular
# db, User e app já estão definidos neste ponto
# ══════════════════════════════════════════════════════════════════════════════
from app.dashboard.admin_routes import admin_bp, register_error_handlers
app.register_blueprint(admin_bp)
register_error_handlers(app)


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