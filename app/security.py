"""
security.py — Camada de segurança centralizada
TRADER_BOT/app/security.py

Responsabilidades:
  1. Criptografia Fernet para credenciais da exchange
  2. Validação de input para todos os endpoints de config
  3. Função is_market_safe() — filtro de sanidade antes de qualquer trade
  4. Helpers de ambiente (.env)

Uso no dashboard_server.py:
    from app.security import encrypt_credential, decrypt_credential, validate_config

Uso no bot_v6.4.py:
    from app.security import is_market_safe
"""

import os
import math
import base64
import logging
from typing import Optional

log = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════
# 1. CRIPTOGRAFIA FERNET — credenciais da exchange
# ══════════════════════════════════════════════════════════════

def _get_fernet():
    """
    Carrega ou cria a chave Fernet a partir do ambiente.

    Prioridade:
      1. Variável de ambiente FERNET_KEY (ideal para produção)
      2. Arquivo .fernet_key na raiz do projeto (fallback local)

    NUNCA commite o arquivo .fernet_key no git.
    Adicione ao .gitignore: .fernet_key
    """
    from cryptography.fernet import Fernet

    key_env = os.getenv("FERNET_KEY", "").strip()
    if key_env:
        try:
            return Fernet(key_env.encode())
        except Exception:
            log.error("FERNET_KEY inválida no ambiente. Verifique o .env")
            raise

    # Fallback: arquivo local
    key_file = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        ".fernet_key"
    )
    if os.path.exists(key_file):
        key = open(key_file, "rb").read().strip()
    else:
        key = Fernet.generate_key()
        with open(key_file, "wb") as f:
            f.write(key)
        log.warning(
            "Chave Fernet gerada em '%s'. "
            "ADICIONE ao .gitignore e exporte como FERNET_KEY no ambiente de produção.",
            key_file
        )
    return Fernet(key)


def encrypt_credential(plain_text: str) -> str:
    """
    Criptografa uma string (ex: api_key, secret_key) com Fernet.
    Retorna string base64 segura para armazenar no banco.

    Uso:
        encrypted = encrypt_credential(raw_api_key)
        user.api_key = encrypted
        db.session.commit()
    """
    if not plain_text:
        return ""
    f = _get_fernet()
    return f.encrypt(plain_text.encode()).decode()


def decrypt_credential(cipher_text: str) -> str:
    """
    Descriptografa uma credencial armazenada no banco.
    Retorna string vazia se falhar (chave errada ou dado corrompido).

    Uso:
        raw_key = decrypt_credential(user.api_key)
    """
    if not cipher_text:
        return ""
    try:
        f = _get_fernet()
        return f.decrypt(cipher_text.encode()).decode()
    except Exception as e:
        log.error("Falha ao descriptografar credencial: %s", e)
        return ""


def is_encrypted(value: str) -> bool:
    """
    Verifica heuristicamente se um valor já está criptografado com Fernet.
    Evita dupla criptografia ao atualizar chaves.
    """
    if not value:
        return False
    try:
        raw = base64.urlsafe_b64decode(value + "==")
        return raw[:4] == b"\x80"  # magic byte do Fernet
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════
# 2. VALIDAÇÃO DE INPUT — endpoints /api/config e /api/credentials
# ══════════════════════════════════════════════════════════════

# Limites aceitos para cada parâmetro de configuração do bot.
# Qualquer valor fora desses limites é rejeitado com erro 400.
CONFIG_RULES: dict[str, tuple[float, float, str]] = {
    #  chave                  min     max    descrição humana
    "stop_loss":           (0.005, 0.050, "Stop Loss entre 0.5% e 5%"),
    "min_profit_to_trail": (0.005, 0.100, "Lucro mínimo para trail entre 0.5% e 10%"),
    "trailing_stop":       (0.002, 0.050, "Trailing stop entre 0.2% e 5%"),
    "tp_partial_pct":      (0.010, 0.200, "TP parcial entre 1% e 20%"),
    "tp_partial_qty":      (0.100, 1.000, "Quantidade parcial entre 10% e 100%"),
    "risk_per_trade":      (0.010, 0.990, "Risco por trade entre 1% e 99%"),
}


def validate_config(raw_data: dict) -> tuple[dict, list[str]]:
    """
    Valida e sanitiza o payload do endpoint POST /api/config.

    Retorna:
        (config_limpa, erros)
        Se erros estiver vazio, config_limpa está pronta para salvar.

    Uso no dashboard_server.py:
        cfg, errors = validate_config(request.get_json())
        if errors:
            return jsonify({"ok": False, "errors": errors}), 400
        save_config(cfg)  # db_manager
    """
    cleaned = {}
    errors  = []

    for key, (min_val, max_val, description) in CONFIG_RULES.items():
        raw = raw_data.get(key)
        if raw is None:
            continue  # campo omitido → não altera

        try:
            value = float(raw)
        except (TypeError, ValueError):
            errors.append(f"'{key}' deve ser numérico.")
            continue

        if math.isnan(value) or math.isinf(value):
            errors.append(f"'{key}' com valor inválido (NaN/Inf).")
            continue

        if not (min_val <= value <= max_val):
            errors.append(f"{description}. Recebido: {value}")
            continue

        cleaned[key] = value

    # Regras cruzadas — validações que dependem de múltiplos campos
    sl  = cleaned.get("stop_loss",           raw_data.get("stop_loss",           0.015))
    mpt = cleaned.get("min_profit_to_trail", raw_data.get("min_profit_to_trail", 0.010))
    try:
        if float(mpt) < float(sl):
            errors.append(
                f"min_profit_to_trail ({float(mpt)*100:.1f}%) deve ser >= "
                f"stop_loss ({float(sl)*100:.1f}%). "
                "Você não pode ativar o trailing antes de cobrir o stop."
            )
    except Exception:
        pass

    return cleaned, errors


def validate_credentials(raw_data: dict) -> tuple[dict, list[str]]:
    """
    Valida o payload do endpoint POST /api/credentials.

    Retorna:
        ({"api_key": ..., "secret_key": ...}, erros)
    """
    errors = []
    api_key    = str(raw_data.get("api_key",    "")).strip()
    secret_key = str(raw_data.get("secret_key", "")).strip()

    if not api_key:
        errors.append("api_key é obrigatória.")
    elif len(api_key) < 20:
        errors.append("api_key parece muito curta (mínimo 20 caracteres).")

    if not secret_key:
        errors.append("secret_key é obrigatória.")
    elif len(secret_key) < 20:
        errors.append("secret_key parece muito curta (mínimo 20 caracteres).")

    return {"api_key": api_key, "secret_key": secret_key}, errors


# ══════════════════════════════════════════════════════════════
# 3. is_market_safe() — filtro de sanidade antes de qualquer trade
# ══════════════════════════════════════════════════════════════

def is_market_safe(
    price: float,
    indicators: dict,
    config: Optional[dict] = None,
) -> tuple[bool, str]:
    """
    Filtro de sanidade que roda ANTES de place_market_order no bot.

    Parâmetros:
        price      : preço atual do ativo
        indicators : dict com ema200, atr_pct, rsi, ema20, ema50
                     (mesmo dict calculado antes da compra)
        config     : dict com limites dinâmicos (opcional, usa padrões se None)

    Retorna:
        (True,  "OK")                          → trade permitido
        (False, "motivo legível pelo logger")  → trade bloqueado

    Uso no bot_v6.4.py, logo antes de _execute_buy():
        safe, reason = is_market_safe(price, indicators)
        if not safe:
            logger.warning(f"🚫 Trade bloqueado: {reason}")
            continue
    """
    cfg = config or {}

    # ── 1. Validação básica dos dados ──────────────────────────────
    if not price or price <= 0:
        return False, "Preço inválido ou zero."

    ema200   = indicators.get("ema200")
    ema50    = indicators.get("ema50")
    ema20    = indicators.get("ema20")
    atr_pct  = indicators.get("atr_pct")
    rsi      = indicators.get("rsi")

    # ── 2. Filtro de tendência — não compra abaixo da EMA200 ───────
    # (mercado em tendência de baixa de longo prazo)
    if ema200 and price < ema200 * 0.995:   # 0.5% de margem para evitar falsos negativos
        return False, (
            f"Preço (${price:.2f}) abaixo da EMA200 (${ema200:.2f}). "
            "Tendência de baixa — aguardando recuperação."
        )

    # ── 3. Filtro de volatilidade excessiva ────────────────────────
    # ATR > 3% = mercado em modo de pânico/pump extremo
    atr_max = float(cfg.get("atr_max_pct", 3.0))
    if atr_pct and atr_pct > atr_max:
        return False, (
            f"Volatilidade excessiva: ATR={atr_pct:.2f}% > limite {atr_max:.1f}%. "
            "Risco de ruído/manipulação."
        )

    # ── 4. Filtro de RSI extremamente sobrecomprado ────────────────
    # RSI > 80 numa entrada de reversão é sinal de topo iminente
    rsi_max = float(cfg.get("rsi_overbought_block", 80.0))
    if rsi and rsi > rsi_max:
        return False, (
            f"RSI={rsi:.1f} acima de {rsi_max:.0f} — mercado sobrecomprado. "
            "Risco de topo."
        )

    # ── 5. Filtro de compressão de EMAs ───────────────────────────
    # EMA20 muito abaixo da EMA50 = momentum de queda ainda ativo
    if ema20 and ema50 and ema20 < ema50 * 0.985:
        return False, (
            f"EMA20 (${ema20:.2f}) muito abaixo da EMA50 (${ema50:.2f}). "
            "Momentum de queda ainda ativo."
        )

    return True, "OK"


# ══════════════════════════════════════════════════════════════
# 4. HELPERS DE AMBIENTE
# ══════════════════════════════════════════════════════════════

def require_env(key: str) -> str:
    """
    Retorna o valor de uma variável de ambiente obrigatória.
    Lança RuntimeError com mensagem clara se não estiver definida.

    Uso:
        api_key = require_env("COINEX_API_KEY")
    """
    value = os.getenv(key, "").strip()
    if not value:
        raise RuntimeError(
            f"Variável de ambiente obrigatória não definida: '{key}'. "
            f"Adicione ao arquivo .env na raiz do projeto."
        )
    return value


def get_env(key: str, default: str = "") -> str:
    """Versão opcional de require_env — retorna default se ausente."""
    return os.getenv(key, default).strip()


# ══════════════════════════════════════════════════════════════
# TESTE LOCAL
# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s | %(message)s")

    print("\n── Criptografia ─────────────────────────────")
    api_key = "minha-chave-super-secreta-da-coinex-12345"
    enc = encrypt_credential(api_key)
    dec = decrypt_credential(enc)
    print(f"Original : {api_key}")
    print(f"Cifrado  : {enc[:40]}...")
    print(f"Decifrado: {dec}")
    print(f"Match    : {api_key == dec}")
    print(f"Dupla enc evitada: {is_encrypted(enc)}")

    print("\n── Validação de Config ──────────────────────")
    payload_ok = {
        "stop_loss": 0.015,
        "min_profit_to_trail": 0.020,
        "trailing_stop": 0.008,
        "risk_per_trade": 0.95,
    }
    cfg, errs = validate_config(payload_ok)
    print(f"Config OK  : {cfg} | Erros: {errs}")

    payload_bad = {
        "stop_loss": 0.20,        # acima do limite
        "min_profit_to_trail": 0.005,  # menor que stop_loss
        "risk_per_trade": "abc",  # não numérico
    }
    cfg2, errs2 = validate_config(payload_bad)
    print(f"Config BAD : {cfg2} | Erros: {errs2}")

    print("\n── is_market_safe ───────────────────────────")
    safe, reason = is_market_safe(
        price=2100.0,
        indicators={"ema200": 2200.0, "ema50": 2080.0, "ema20": 2060.0, "atr_pct": 1.2, "rsi": 45}
    )
    print(f"Bloqueado (EMA200): {safe} — {reason}")

    safe2, reason2 = is_market_safe(
        price=2100.0,
        indicators={"ema200": 1900.0, "ema50": 2080.0, "ema20": 2070.0, "atr_pct": 1.2, "rsi": 45}
    )
    print(f"Permitido          : {safe2} — {reason2}")

    safe3, reason3 = is_market_safe(
        price=2100.0,
        indicators={"ema200": 1900.0, "ema50": 2080.0, "ema20": 2070.0, "atr_pct": 4.5, "rsi": 45}
    )
    print(f"Bloqueado (ATR)    : {safe3} — {reason3}")