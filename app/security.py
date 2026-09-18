"""
security.py — Camada de segurança centralizada v3.0
TRADER_BOT/app/security.py

Stack de segurança:
  • Envelope Encryption (DEK + KEK) — credenciais da exchange
      KEK (Key Encryption Key) = AES_KEY no .env — nunca toca o banco
      DEK (Data Encryption Key) = chave AES-256 aleatória por credencial
      A DEK é cifrada pela KEK e armazenada junto com o ciphertext.
      Compromisso do banco → atacante tem DEKs cifradas mas não a KEK.
      Compromisso do .env  → atacante tem a KEK mas não os dados (no banco).
      Ambos precisam ser comprometidos simultaneamente.

  • AES-256-GCM  — cifra o plaintext com a DEK (AEAD, 256 bits)
  • Argon2id     — hashing de senhas (OWASP #1, PHC winner 2015)
  • Pepper       — segredo externo concatenado antes do hash Argon2id

Variáveis de ambiente obrigatórias:
  AES_KEY         — 32 bytes hex (64 chars). Gere com:
                    python -c "import secrets; print(secrets.token_hex(32))"
  PASSWORD_PEPPER — 64 bytes hex (128 chars). Gere com:
                    python -c "import secrets; print(secrets.token_hex(64))"

Formato do token envelope (base64url):
  [ version:1 | enc_dek:60 | nonce_data:12 | ciphertext+tag:N ] → base64url
  version   = 0x03 (distingue de AES direto 0x02 e Fernet 0x80)
  enc_dek   = DEK (32 bytes) cifrada pela KEK via AES-256-GCM (nonce fixo
              derivado do KEK via HKDF, 12 bytes) + tag 16 bytes = 60 bytes
              Nota: enc_dek usa nonce derivado deterministicamente do KEK
              para que a DEK cifrada seja estável e verificável.
  nonce_data= nonce aleatório para cifrar o plaintext com a DEK
  ciphertext= plaintext cifrado com DEK + GCM tag (16 bytes)
"""

import os
import math
import base64
import logging
import hmac
import hashlib
from typing import Optional

log = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════
# 1. ENVELOPE ENCRYPTION — DEK + KEK
#
# Como funciona:
#   Encrypt:
#     1. Gera DEK aleatória de 32 bytes
#     2. Cifra o plaintext com a DEK via AES-256-GCM (nonce aleatório)
#     3. Cifra a DEK com a KEK (AES_KEY) via AES-256-GCM
#     4. Serializa: version | enc_dek | nonce_data | ciphertext
#
#   Decrypt:
#     1. Deserializa o token
#     2. Decifra a enc_dek com a KEK → obtém DEK
#     3. Decifra o ciphertext com a DEK → obtém plaintext
#
# Vantagem sobre AES direto:
#   • Banco comprometido: atacante tem enc_dek mas não a KEK (no .env)
#   • .env comprometido: atacante tem KEK mas não os dados (no banco)
#   • Rotação de KEK: re-cifra apenas as DEKs, não todos os dados
#   • Isolamento: cada credencial tem sua própria DEK aleatória
# ══════════════════════════════════════════════════════════════

_ENV_VERSION  = b'\x03'   # envelope encryption
_AES_VERSION  = b'\x02'   # AES direto legado
_NONCE_SIZE   = 12         # 96 bits GCM
_TAG_SIZE     = 16         # 128 bits GCM tag
_DEK_SIZE     = 32         # 256 bits DEK
_ENC_DEK_SIZE = _NONCE_SIZE + _DEK_SIZE + _TAG_SIZE  # 60 bytes


def _get_kek() -> bytes:
    """
    Carrega a KEK (Key Encryption Key) do ambiente.
    Nunca deve estar no banco — apenas no .env.
    """
    raw = os.getenv("AES_KEY", "").strip()
    if not raw:
        raise RuntimeError(
            "AES_KEY não definida no .env. Gere com:\n"
            "python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        raise RuntimeError("AES_KEY deve ser hexadecimal válido (64 chars).")
    if len(key) != 32:
        raise RuntimeError(f"AES_KEY deve ter 32 bytes. Recebido: {len(key)}.")
    return key


def _aes_gcm_encrypt(key: bytes, plaintext: bytes, nonce: bytes) -> bytes:
    """AES-256-GCM encrypt. Retorna ciphertext+tag."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key).encrypt(nonce, plaintext, None)


def _aes_gcm_decrypt(key: bytes, ciphertext: bytes, nonce: bytes) -> bytes:
    """AES-256-GCM decrypt. Levanta InvalidTag se adulterado."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    return AESGCM(key).decrypt(nonce, ciphertext, None)


def _derive_dek_nonce(kek: bytes, salt: bytes = b"amtech-dek-wrap-v1") -> bytes:
    """
    Deriva um nonce determinístico de 12 bytes para cifrar a DEK.
    Usa HMAC-SHA256(kek, salt) truncado — estável e único por KEK.
    """
    return hmac.new(kek, salt, hashlib.sha256).digest()[:_NONCE_SIZE]


def _envelope_encrypt(plaintext: bytes, kek: bytes) -> str:
    """
    Envelope encryption completo.
    Retorna token base64url com version | enc_dek | nonce_data | ciphertext.
    """
    # 1. Gera DEK aleatória
    dek = os.urandom(_DEK_SIZE)

    # 2. Cifra a DEK com a KEK
    dek_nonce = _derive_dek_nonce(kek)          # nonce determinístico para wrap da DEK
    enc_dek   = _aes_gcm_encrypt(kek, dek, dek_nonce)   # 32 + 16 = 48 bytes
    # Serializa enc_dek como nonce_dek | ciphertext_dek (inclui tag)
    enc_dek_full = dek_nonce + enc_dek           # 12 + 48 = 60 bytes

    # 3. Cifra o plaintext com a DEK
    data_nonce  = os.urandom(_NONCE_SIZE)        # nonce aleatório para os dados
    ciphertext  = _aes_gcm_encrypt(dek, plaintext, data_nonce)

    # 4. Serializa: version | enc_dek_full | nonce_data | ciphertext
    payload = _ENV_VERSION + enc_dek_full + data_nonce + ciphertext
    return base64.urlsafe_b64encode(payload).decode()


def _envelope_decrypt(token: str, kek: bytes) -> bytes:
    """
    Envelope decrypt. Levanta ValueError em qualquer falha.
    """
    from cryptography.exceptions import InvalidTag

    try:
        raw = base64.urlsafe_b64decode(token + "==")
    except Exception:
        raise ValueError("Token com formato inválido.")

    min_size = 1 + _ENC_DEK_SIZE + _NONCE_SIZE + _TAG_SIZE + 1
    if len(raw) < min_size:
        raise ValueError(f"Token muito curto ({len(raw)} bytes, mínimo {min_size}).")

    if raw[0:1] != _ENV_VERSION:
        raise ValueError(f"Versão de token inesperada: {raw[0]:02x}")

    offset = 1

    # Extrai enc_dek_full (60 bytes: nonce_dek=12 + enc_dek=48)
    enc_dek_full = raw[offset:offset + _ENC_DEK_SIZE]
    offset += _ENC_DEK_SIZE
    dek_nonce    = enc_dek_full[:_NONCE_SIZE]
    enc_dek      = enc_dek_full[_NONCE_SIZE:]

    # Decifra DEK com KEK
    try:
        dek = _aes_gcm_decrypt(kek, enc_dek, dek_nonce)
    except InvalidTag:
        raise ValueError("Falha ao decifrar DEK — KEK incorreta ou token adulterado.")
    if len(dek) != _DEK_SIZE:
        raise ValueError(f"DEK com tamanho inválido: {len(dek)} bytes.")

    # Extrai nonce_data e ciphertext
    data_nonce = raw[offset:offset + _NONCE_SIZE]
    offset    += _NONCE_SIZE
    ciphertext = raw[offset:]

    # Decifra plaintext com DEK
    try:
        return _aes_gcm_decrypt(dek, ciphertext, data_nonce)
    except InvalidTag:
        raise ValueError("Falha ao decifrar dados — DEK incorreta ou ciphertext adulterado.")


# ── Legado AES direto (v0x02) — mantido para descriptografar tokens antigos ──

def _aes_decrypt_legacy(token: str, key: bytes) -> bytes:
    """Descriptografa tokens AES-256-GCM direto (versão 0x02 legada)."""
    from cryptography.exceptions import InvalidTag
    try:
        raw = base64.urlsafe_b64decode(token + "==")
    except Exception:
        raise ValueError("Token legado com formato inválido.")
    if raw[0:1] != _AES_VERSION:
        raise ValueError(f"Não é token AES legado: {raw[0]:02x}")
    nonce      = raw[1:1 + _NONCE_SIZE]
    ciphertext = raw[1 + _NONCE_SIZE:]
    try:
        return _aes_gcm_decrypt(key, ciphertext, nonce)
    except InvalidTag:
        raise ValueError("Falha de autenticação AES legado.")


def _is_fernet_token(value: str) -> bool:
    try:
        return base64.urlsafe_b64decode(value + "==")[0:1] == b'\x80'
    except Exception:
        return False


def _is_envelope_token(value: str) -> bool:
    try:
        return base64.urlsafe_b64decode(value + "==")[0:1] == _ENV_VERSION
    except Exception:
        return False


def _is_aes_legacy_token(value: str) -> bool:
    try:
        return base64.urlsafe_b64decode(value + "==")[0:1] == _AES_VERSION
    except Exception:
        return False


def _get_fernet_legacy():
    """Carrega Fernet apenas para descriptografar tokens legados."""
    from cryptography.fernet import Fernet
    key = (
        os.getenv("FERNET_KEY", "").strip() or
        os.getenv("ENCRYPTION_KEY", "").strip()
    )
    if not key:
        key_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ".fernet_key"
        )
        if os.path.exists(key_file):
            key = open(key_file, "rb").read().strip().decode()
    if not key:
        raise RuntimeError("Nenhuma chave Fernet legada disponível.")
    return Fernet(key.encode() if isinstance(key, str) else key)


# ── API pública ───────────────────────────────────────────────────────────────

def encrypt_credential(plain_text: str) -> str:
    """
    Cifra credencial com Envelope Encryption (DEK + KEK AES-256-GCM).
    Retorna token base64url versão 0x03.
    """
    if not plain_text:
        return ""
    kek = _get_kek()
    return _envelope_encrypt(plain_text.encode(), kek)


def decrypt_credential(cipher_text: str) -> str:
    """
    Descriptografa credencial detectando a versão automaticamente:
      0x03 → Envelope (DEK + KEK) — atual
      0x02 → AES-256-GCM direto legado
      0x80 → Fernet legado
    Migração transparente — ao salvar novamente usa Envelope.
    """
    if not cipher_text:
        return ""
    try:
        kek = _get_kek()

        if _is_envelope_token(cipher_text):
            return _envelope_decrypt(cipher_text, kek).decode()

        if _is_aes_legacy_token(cipher_text):
            log.warning("[security] Token AES direto legado (v0x02) — re-salve as credenciais para migrar para Envelope.")
            return _aes_decrypt_legacy(cipher_text, kek).decode()

        if _is_fernet_token(cipher_text):
            log.warning("[security] Token Fernet legado (v0x80) — re-salve as credenciais para migrar para Envelope.")
            f = _get_fernet_legacy()
            return f.decrypt(cipher_text.encode()).decode()

        raise ValueError(f"Formato de token desconhecido.")

    except Exception as e:
        log.error("Falha ao descriptografar credencial: %s", e)
        return ""


def is_encrypted(value: str) -> bool:
    """Detecta se o valor já está cifrado (qualquer versão)."""
    if not value:
        return False
    try:
        first = base64.urlsafe_b64decode(value + "==")[0:1]
        return first in (_ENV_VERSION, _AES_VERSION, b'\x80')
    except Exception:
        return False


def migrate_credential_if_needed(cipher_text: str) -> Optional[str]:
    """
    Re-cifra tokens legados (Fernet ou AES direto) para Envelope Encryption.
    Retorna o novo token ou None se já estiver no formato atual ou falhar.
    """
    if not cipher_text or _is_envelope_token(cipher_text):
        return None
    try:
        plain = decrypt_credential(cipher_text)
        if plain:
            new_token = encrypt_credential(plain)
            log.info("[security] Credencial migrada para Envelope Encryption.")
            return new_token
    except Exception as e:
        log.error("[security] Falha na migração de credencial: %s", e)
    return None


# ══════════════════════════════════════════════════════════════
# 2. ARGON2id + PEPPER — hashing de senhas
#
# Por que Argon2id:
#   • Memory-hard: exige grande quantidade de RAM, tornando ataques
#     com GPU/ASIC economicamente inviáveis
#   • Vencedor do Password Hashing Competition 2015
#   • Recomendado pelo OWASP como primeira escolha (2024)
#   • Argon2id combina proteção contra side-channel (Argon2i)
#     e GPU attacks (Argon2d)
#
# Por que Pepper:
#   • Segredo adicional no .env, nunca no banco
#   • Mesmo com dump total do banco, sem o pepper os hashes são inúteis
#   • Camada ortogonal ao salt (que é por-senha, no hash)
# ══════════════════════════════════════════════════════════════

def _get_pepper() -> str:
    """Carrega o pepper do ambiente. Obrigatório em produção."""
    pepper = os.getenv("PASSWORD_PEPPER", "").strip()
    if not pepper:
        log.warning(
            "[security] PASSWORD_PEPPER não definido no .env. "
            "Senhas ficam sem pepper — vulneráveis a ataques se o banco vazar. "
            "Gere com: python -c \"import secrets; print(secrets.token_hex(64))\""
        )
    return pepper


def get_password_hasher():
    """
    Retorna instância do PasswordHasher com parâmetros OWASP (2024):
      time_cost=3     → 3 iterações
      memory_cost=65536 → 64 MB RAM
      parallelism=4   → 4 threads
    """
    try:
        from argon2 import PasswordHasher
        return PasswordHasher(
            time_cost=3,
            memory_cost=65536,  # 64 MB
            parallelism=4,
            hash_len=32,
            salt_len=16,
        )
    except ImportError:
        raise RuntimeError(
            "argon2-cffi não instalado. Execute: pip install argon2-cffi"
        )


def hash_password(raw: str) -> str:
    """Hash Argon2id + Pepper. Retorna string para armazenar no banco."""
    pepper  = _get_pepper()
    peppered = raw + pepper
    ph = get_password_hasher()
    return ph.hash(peppered)


def verify_password(raw: str, hashed: str) -> bool:
    """
    Verifica senha contra hash Argon2id.
    Detecta bcrypt legado automaticamente para migração transparente.
    """
    if not raw or not hashed:
        return False

    # Detecta hash bcrypt legado ($2b$ ou $2a$)
    if hashed.startswith(("$2b$", "$2a$", "$2y$")):
        return _verify_bcrypt_legacy(raw, hashed)

    # Argon2id
    pepper   = _get_pepper()
    peppered = raw + pepper
    try:
        from argon2 import PasswordHasher
        from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
        ph = get_password_hasher()
        return ph.verify(hashed, peppered)
    except Exception:
        return False


def _verify_bcrypt_legacy(raw: str, hashed: str) -> bool:
    """Verifica hash bcrypt legado para migração transparente."""
    try:
        from flask_bcrypt import Bcrypt as _Bcrypt
        _b = _Bcrypt()
        return _b.check_password_hash(hashed, raw)
    except Exception:
        try:
            import bcrypt
            return bcrypt.checkpw(raw.encode(), hashed.encode())
        except Exception:
            return False


def needs_rehash(hashed: str) -> bool:
    """
    Retorna True se o hash precisa ser atualizado (bcrypt legado ou
    parâmetros Argon2id desatualizados).
    """
    if hashed.startswith(("$2b$", "$2a$", "$2y$")):
        return True  # bcrypt legado — sempre migrar
    try:
        from argon2 import PasswordHasher
        ph = get_password_hasher()
        return ph.check_needs_rehash(hashed)
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════
# 3. VALIDAÇÃO DE AMBIENTE NA INICIALIZAÇÃO
# ══════════════════════════════════════════════════════════════

def validate_security_config() -> list[str]:
    """
    Valida todas as variáveis de segurança obrigatórias.
    Chame no startup do servidor e logue os warnings.
    Retorna lista de problemas encontrados (vazia = tudo OK).
    """
    issues = []

    # AES_KEY
    aes_key = os.getenv("AES_KEY", "").strip()
    if not aes_key:
        issues.append("CRÍTICO: AES_KEY não definida. Credenciais de API não podem ser cifradas.")
    elif len(aes_key) != 64:
        issues.append(f"CRÍTICO: AES_KEY deve ter 64 chars hex (32 bytes). Atual: {len(aes_key)} chars.")

    # PASSWORD_PEPPER
    pepper = os.getenv("PASSWORD_PEPPER", "").strip()
    if not pepper:
        issues.append("ALTO: PASSWORD_PEPPER não definido. Senhas sem camada extra de proteção.")
    elif len(pepper) < 32:
        issues.append(f"ALTO: PASSWORD_PEPPER muito curto ({len(pepper)} chars). Mínimo recomendado: 64.")

    # FLASK_SECRET_KEY
    flask_key = os.getenv("FLASK_SECRET_KEY", "").strip()
    if not flask_key:
        issues.append("CRÍTICO: FLASK_SECRET_KEY não definida. Sessões podem ser forjadas.")
    elif len(flask_key) < 32:
        issues.append(f"CRÍTICO: FLASK_SECRET_KEY muito curta ({len(flask_key)} chars). Mínimo: 64.")

    # FERNET_KEY legado (aviso se não presente — só necessário se houver tokens antigos)
    fernet_key = os.getenv("FERNET_KEY", "").strip() or os.getenv("ENCRYPTION_KEY", "").strip()
    if not fernet_key:
        issues.append(
            "INFO: FERNET_KEY/ENCRYPTION_KEY não definida. "
            "Tokens Fernet legados não poderão ser descriptografados."
        )

    for issue in issues:
        level = log.critical if "CRÍTICO" in issue else (log.warning if "ALTO" in issue else log.info)
        level("[security] %s", issue)

    # ── Isolamento entre segredos ──────────────────────────────────────────
    # Cada chave protege uma camada diferente (cifra de credenciais, hash de
    # senha, assinatura de sessão, tokens Fernet legados, super-admin). Reuso
    # de valor entre elas anula o isolamento: comprometer uma comprometeria
    # as demais. Checa todos os pares não vazios.
    named_secrets = {
        "AES_KEY":          aes_key,
        "PASSWORD_PEPPER":  pepper,
        "FLASK_SECRET_KEY": flask_key,
        "FERNET_KEY/ENCRYPTION_KEY": fernet_key,
        "ADMIN_MASTER_KEY": os.getenv("ADMIN_MASTER_KEY", "").strip(),
    }
    present = {k: v for k, v in named_secrets.items() if v}
    names = list(present.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            if present[a] == present[b]:
                reuse_issue = f"CRÍTICO: {a} e {b} têm o mesmo valor no .env. Gere segredos independentes para cada finalidade."
                log.critical("[security] %s", reuse_issue)
                issues.append(reuse_issue)

    return issues


# ══════════════════════════════════════════════════════════════
# 4. VALIDAÇÃO DE INPUT — endpoints /api/config e /api/credentials
# ══════════════════════════════════════════════════════════════

CONFIG_RULES: dict[str, tuple[float, float, str]] = {
    "stop_loss":             (0.005, 0.050, "Stop Loss entre 0.5% e 5%"),
    "min_profit_to_trail":   (0.005, 0.100, "Lucro mínimo para trail entre 0.5% e 10%"),
    "tp_partial_pct":        (0.010, 0.200, "TP parcial entre 1% e 20%"),
    "tp_partial_qty":        (0.100, 1.000, "Quantidade parcial entre 10% e 100%"),
    "risk_per_trade":        (0.010, 0.990, "Risco por trade entre 1% e 99%"),
    "breakeven_trigger_pct": (0.010, 0.050, "Gatilho de breakeven entre 1.0% e 5%"),
    # Piso alinhado ao BREAKEVEN_TRIGGER_MIN_PCT do bot_v6.py (era 0.003/0.3%).
    # Abaixo do BREAKEVEN_FEE_BUFFER (0.8%), o breakeven armava com o stop já
    # ACIMA do preço atual, vendendo no prejuízo no tick seguinte — bug real
    # visto no log (ex: 29/jul 21:20, trigger 0.30% → BREAKEVEN→LOSS 5s depois).
    # Reduzir esse piso aqui sem reduzir o de bot_v6.py volta a mentir pro
    # usuário: o slider aceitaria um valor que o bot nunca respeitaria de fato.
}


def validate_config(raw_data: dict) -> tuple[dict, list[str]]:
    cleaned = {}
    errors  = []

    for key, (min_val, max_val, description) in CONFIG_RULES.items():
        raw = raw_data.get(key)
        if raw is None:
            continue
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

    return cleaned, errors


def validate_credentials(raw_data: dict) -> tuple[dict, list[str]]:
    errors = []
    api_key    = str(raw_data.get("api_key",    "")).strip()
    secret_key = str(raw_data.get("secret_key", "")).strip()

    # Limiares ajustados para a Bybit (migração da CoinEx, set/2026):
    # API keys da Bybit costumam ter ~18-20 caracteres — mais curtas que
    # as da CoinEx (32+) — então o limiar antigo de 20 rejeitava chaves
    # válidas da Bybit. Secrets continuam sendo strings longas (~36
    # caracteres) então esse limiar não precisou mudar.
    if not api_key:
        errors.append("api_key é obrigatória.")
    elif len(api_key) < 15:
        errors.append("api_key parece muito curta (mínimo 15 caracteres).")

    if not secret_key:
        errors.append("secret_key é obrigatória.")
    elif len(secret_key) < 20:
        errors.append("secret_key parece muito curta (mínimo 20 caracteres).")

    return {"api_key": api_key, "secret_key": secret_key}, errors


# ══════════════════════════════════════════════════════════════
# 5. is_market_safe() — filtro de sanidade antes de qualquer trade
# ══════════════════════════════════════════════════════════════

def is_market_safe(
    price: float,
    indicators: dict,
    config: Optional[dict] = None,
    *,
    mode: str = "REVERSAL",
    after_stop_cooldown: bool = False,
) -> tuple[bool, str]:
    """
    Filtro de sanidade que roda ANTES de place_market_order no bot.
    (Lógica preservada integralmente da v6.5)
    """
    cfg = config or {}

    ema200  = indicators.get("ema200")
    ema50   = indicators.get("ema50")
    ema20   = indicators.get("ema20")
    atr_pct = indicators.get("atr_pct")
    rsi     = indicators.get("rsi")

    def _audit() -> str:
        def _f(v, fmt): return format(v, fmt) if v is not None else "N/A"
        return (
            f"[AUDIT] EMA20={_f(ema20, '.2f')} "
            f"EMA50={_f(ema50, '.2f')} "
            f"RSI={_f(rsi, '.1f')} "
            f"ATR%={_f(atr_pct, '.2f')} "
            f"EMA200={_f(ema200, '.2f')} "
            f"mode={mode} cooldown_stop={after_stop_cooldown}"
        )

    if not price or price <= 0:
        return False, f"Preço inválido ou zero. {_audit()}"

    if ema200 and price < ema200 * 0.995:
        if mode == "PUMP" and price > ema200 * 0.980:
            pass
        else:
            return False, f"Preço (${price:.2f}) abaixo da EMA200 (${ema200:.2f}). {_audit()}"

    if mode == "REVERSAL" and ema20 and ema50:
        # ← ENDURECIDO: exige EMA20 pelo menos 0.15% acima da EMA50, não só um
        # cruzamento cru — evita entrar num candle de pump isolado que vira o
        # cruzamento por um instante e reverte em seguida (sem confirmação real
        # de virada de tendência).
        ema_buffer = ema50 * 0.0015
        if ema20 < ema50 + ema_buffer:
            return False, (
                f"EMA20 (${ema20:.2f}) sem folga suficiente sobre EMA50 (${ema50:.2f}, "
                f"+buffer ${ema_buffer:.2f}): cruzamento ainda não confirmado. Reversão bloqueada. {_audit()}"
            )

    if mode == "REVERSAL" and rsi is not None:
        # ← ENDURECIDO: 45 era quase neutro, não indicava exaustão vendedora real
        rsi_limit = float(cfg.get("rsi_reversal_limit", 34.0 if after_stop_cooldown else 40.0))
        if rsi >= rsi_limit:
            label = "cooldown pós-STOP" if after_stop_cooldown else "padrão"
            return False, (
                f"RSI={rsi:.1f} >= {rsi_limit:.0f} (limite {label}): "
                f"mercado sem exaustão vendedora suficiente. {_audit()}"
            )

    atr_max = float(cfg.get("atr_max_pct", 5.0 if mode == "PUMP" else 2.5))  # ← ENDURECIDO (era 3.0)
    if atr_pct and atr_pct > atr_max:
        return False, (
            f"Volatilidade excessiva: ATR={atr_pct:.2f}% > limite {atr_max:.1f}%. "
            f"Risco de manipulação/ruído. {_audit()}"
        )

    rsi_max = float(cfg.get("rsi_overbought_block", 80.0))
    if rsi and rsi > rsi_max:
        return False, (
            f"RSI={rsi:.1f} > {rsi_max:.0f}: sobrecomprado — risco de topo. {_audit()}"
        )

    if mode == "PUMP" and ema20 and ema50 and ema20 < ema50 * 0.970:
        return False, (
            f"EMA20 (${ema20:.2f}) >3% abaixo da EMA50 (${ema50:.2f}) "
            f"— queda estrutural ativa, PUMP bloqueado. {_audit()}"
        )

    return True, "OK"


# ══════════════════════════════════════════════════════════════
# 6. HELPERS DE AMBIENTE
# ══════════════════════════════════════════════════════════════

def require_env(key: str) -> str:
    value = os.getenv(key, "").strip()
    if not value:
        raise RuntimeError(
            f"Variável de ambiente obrigatória não definida: '{key}'. "
            f"Adicione ao arquivo .env na raiz do projeto."
        )
    return value


def get_env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


# ══════════════════════════════════════════════════════════════
# TESTE LOCAL
# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s | %(message)s")

    # Simula variáveis de ambiente para teste
    os.environ.setdefault("AES_KEY",          "a" * 64)  # 32 bytes hex fake
    os.environ.setdefault("PASSWORD_PEPPER",  "b" * 128)
    os.environ.setdefault("FLASK_SECRET_KEY", "c" * 64)

    print("\n── Validação de configuração ─────────────────")
    issues = validate_security_config()
    print(f"Problemas encontrados: {len(issues)}")

    print("\n── AES-256-GCM ───────────────────────────────")
    api_key = "minha-chave-super-secreta-da-coinex-12345"
    enc = encrypt_credential(api_key)
    dec = decrypt_credential(enc)
    print(f"Original : {api_key}")
    print(f"Cifrado  : {enc[:50]}...")
    print(f"Decifrado: {dec}")
    print(f"Match    : {api_key == dec}")
    print(f"is_encrypted: {is_encrypted(enc)}")
    # Cifrar de novo gera ciphertext diferente (nonce aleatório) — comportamento correto
    enc2 = encrypt_credential(api_key)
    print(f"Novo encrypt diferente (nonce aleatório): {enc != enc2}")

    print("\n── Argon2id + Pepper ─────────────────────────")
    pw_hash = hash_password("minha_senha_segura")
    print(f"Hash     : {pw_hash[:50]}...")
    print(f"Verify OK: {verify_password('minha_senha_segura', pw_hash)}")
    print(f"Verify NOK: {verify_password('senha_errada', pw_hash)}")
    print(f"Needs rehash: {needs_rehash(pw_hash)}")

    print("\n── is_market_safe ────────────────────────────")
    s, r = is_market_safe(2100.0, {"ema200": 1900.0, "ema50": 2060.0, "ema20": 2070.0, "atr_pct": 1.2, "rsi": 36}, mode="REVERSAL")
    print(f"[OK]       safe={s} | {r}")
