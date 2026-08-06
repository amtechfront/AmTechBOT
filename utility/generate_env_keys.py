#!/usr/bin/env python3
"""
generate_env_keys.py — AmtechBot v6.7
Gera todas as chaves de segurança necessárias para o .env.

Uso:
    python generate_env_keys.py

Flags opcionais:
    --keep-fernet   Mantém o ENCRYPTION_KEY/FERNET_KEY existente (use se já
                    tiver 2FA configurado e não quiser reconfigurar o app)
    --env-file .env Lê o .env existente e preserva valores que não devem mudar

Exemplo:
    python generate_env_keys.py --keep-fernet --env-file .env
"""

import sys
import os
import secrets
import argparse
from datetime import datetime


# ── Dependências opcionais ────────────────────────────────────────────────────
def _check_deps():
    missing = []
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        missing.append("cryptography")
    if missing:
        print(f"[!] Instale as dependências: pip install {' '.join(missing)}")
        sys.exit(1)

_check_deps()

from cryptography.fernet import Fernet


# ── Geração de chaves ─────────────────────────────────────────────────────────
def gen_aes_key() -> str:
    """AES-256: 32 bytes = 64 chars hex."""
    return secrets.token_hex(32)

def gen_pepper() -> str:
    """Pepper: 64 bytes = 128 chars hex."""
    return secrets.token_hex(64)

def gen_flask_secret() -> str:
    """Flask secret: 64 bytes = 128 chars hex."""
    return secrets.token_hex(64)

def gen_fernet_key() -> str:
    """Fernet key: base64url de 32 bytes."""
    return Fernet.generate_key().decode()

def gen_shutdown_pw() -> str:
    """Senha de shutdown: 32 bytes url-safe."""
    return secrets.token_urlsafe(32)


# ── Leitura do .env existente ─────────────────────────────────────────────────
def read_env(path: str) -> dict:
    """Lê um arquivo .env e retorna um dict de variáveis."""
    env = {}
    if not os.path.exists(path):
        return env
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    return env


# ── Validação de chaves existentes ────────────────────────────────────────────
def validate_existing(env: dict) -> list[str]:
    """Retorna lista de avisos sobre chaves existentes."""
    warnings = []

    aes = env.get("AES_KEY", "")
    if aes and len(aes) != 64:
        warnings.append(f"  ⚠  AES_KEY existente com tamanho inválido ({len(aes)} chars, esperado 64)")

    pepper = env.get("PASSWORD_PEPPER", "")
    if pepper and len(pepper) < 64:
        warnings.append(f"  ⚠  PASSWORD_PEPPER existente muito curto ({len(pepper)} chars, mínimo 64)")

    flask_key = env.get("FLASK_SECRET_KEY", "")
    if flask_key and len(flask_key) < 32:
        warnings.append(f"  ⚠  FLASK_SECRET_KEY existente muito curta ({len(flask_key)} chars, mínimo 64)")

    shutdown = env.get("SHUTDOWN_PASSWORD", "")
    BAD_PASSWORDS = {"", "admin", "password", "123456", "senha"}
    if shutdown.lower() in BAD_PASSWORDS or len(shutdown) < 16:
        warnings.append(f"  ⚠  SHUTDOWN_PASSWORD fraca ou padrão — substitua!")

    return warnings


# ── Geração do bloco .env ─────────────────────────────────────────────────────
def generate_env_block(keep_fernet: bool = False, existing: dict = None) -> str:
    """
    Gera o bloco completo de variáveis de segurança para o .env.

    Se keep_fernet=True e existing tiver ENCRYPTION_KEY, mantém o valor atual
    para não invalidar o TOTP do 2FA já configurado.
    """
    ex = existing or {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Chaves que devem ser geradas sempre (novas)
    aes_key     = gen_aes_key()
    pepper      = gen_pepper()
    flask_key   = gen_flask_secret()
    shutdown_pw = gen_shutdown_pw()

    # Fernet: mantém se --keep-fernet e já existe
    if keep_fernet and ex.get("ENCRYPTION_KEY"):
        fernet_val = ex["ENCRYPTION_KEY"]
        fernet_note = "# ← MANTIDO (2FA já configurado com este valor)"
    else:
        fernet_val = gen_fernet_key()
        fernet_note = "# ← NOVO — reconfigure o Google Authenticator após atualizar"

    # Preserva variáveis de infraestrutura existentes
    base_url    = ex.get("BASE_URL",    "https://api.coinex.com")
    base_url_v1 = ex.get("BASE_URL_V1", "https://api.coinex.com/v1")
    base_url_v2 = ex.get("BASE_URL_V2", "https://api.coinex.com/v2")
    symbols     = ex.get("SYMBOLS",     "ETHUSDT")
    redis_url   = ex.get("REDIS_URL",   "redis://localhost:6379/0")
    flask_env   = ex.get("FLASK_ENV",   "production")
    flask_debug = ex.get("FLASK_DEBUG", "0")
    atr_max     = ex.get("ATR_MAX_PCT", "3.0")
    rsi_block   = ex.get("RSI_OVERBOUGHT_BLOCK", "80.0")

    block = f"""# ══════════════════════════════════════════════════════
# .env — TRADER_BOT/.env
# Gerado em: {now}
# NUNCA commite este arquivo no git!
# Adicione ao .gitignore: .env .fernet_key .secret_key *.db logs/
# ══════════════════════════════════════════════════════

# ── CoinEx API ────────────────────────────────────────
BASE_URL={base_url}
BASE_URL_V1={base_url_v1}
BASE_URL_V2={base_url_v2}
SYMBOLS={symbols}

# ── Redis ─────────────────────────────────────────────
REDIS_URL={redis_url}

# ── Flask ─────────────────────────────────────────────
FLASK_ENV={flask_env}
FLASK_DEBUG={flask_debug}

# ══════════════════════════════════════════════════════
# CHAVES DE SEGURANÇA
# Mantenha um backup criptografado destas chaves.
# Perder qualquer uma delas pode resultar em perda
# de acesso ao sistema ou a dados criptografados.
# ══════════════════════════════════════════════════════

# FLASK_SECRET_KEY — assina e valida sessões de usuário.
# Se vazar, qualquer pessoa pode forjar uma sessão autenticada.
# Algoritmo: HMAC-SHA1 (Flask/itsdangerous)
# Tamanho: 64 bytes (128 hex chars)
FLASK_SECRET_KEY={flask_key}

# ENCRYPTION_KEY — cifra o TOTP secret do 2FA (Fernet/AES-128-CBC).
# Se perder este valor, todos os usuários com 2FA ativado
# precisarão reconfigurar o Google Authenticator.
{fernet_note}
ENCRYPTION_KEY={fernet_val}

# FERNET_KEY — alias de ENCRYPTION_KEY para compatibilidade
# com security.py. Deve ter o mesmo valor.
FERNET_KEY={fernet_val}

# AES_KEY — cifra credenciais de API com AES-256-GCM.
# Mais seguro que Fernet: chave de 256 bits + autenticação AEAD.
# Se perder, as credenciais de API salvas no banco ficarão ilegíveis.
# Tamanho: 32 bytes (64 hex chars)
AES_KEY={aes_key}

# PASSWORD_PEPPER — concatenado às senhas antes do hash Argon2id.
# NUNCA altere após criar usuários — isso invalida todos os logins.
# Se vazar junto com o banco, o atacante ainda precisa do pepper
# para quebrar as senhas.
# Tamanho: 64 bytes (128 hex chars)
PASSWORD_PEPPER={pepper}

# SHUTDOWN_PASSWORD — protege o endpoint de shutdown do bot.
# Troque imediatamente se suspeitar de comprometimento.
SHUTDOWN_PASSWORD={shutdown_pw}

# ── Limites de segurança de trade ─────────────────────
ATR_MAX_PCT={atr_max}
RSI_OVERBOUGHT_BLOCK={rsi_block}
"""
    return block


# ── Relatório de segurança ────────────────────────────────────────────────────
def print_report(keep_fernet: bool, existing: dict, warnings: list[str]) -> None:
    sep = "═" * 56

    print(f"\n{sep}")
    print("  AmtechBot — Gerador de Chaves de Segurança v2.0")
    print(sep)

    if warnings:
        print("\n⚠  AVISOS sobre o .env existente:")
        for w in warnings:
            print(w)

    print("\n✅ Chaves geradas com sucesso!\n")

    alg_table = [
        ("FLASK_SECRET_KEY", "HMAC-SHA256 (itsdangerous)", "128 hex",  "NOVA"),
        ("ENCRYPTION_KEY",   "Fernet / AES-128-CBC",       "base64url", "MANTIDA" if keep_fernet and existing.get("ENCRYPTION_KEY") else "NOVA"),
        ("FERNET_KEY",       "alias de ENCRYPTION_KEY",    "—",         "MANTIDA" if keep_fernet and existing.get("ENCRYPTION_KEY") else "NOVA"),
        ("AES_KEY",          "AES-256-GCM (AEAD)",         "64 hex",    "NOVA"),
        ("PASSWORD_PEPPER",  "Argon2id salt externo",       "128 hex",   "NOVA"),
        ("SHUTDOWN_PASSWORD","token_urlsafe",               "~43 chars", "NOVA"),
    ]

    print(f"  {'Variável':<22} {'Algoritmo':<26} {'Tamanho':<12} Status")
    print(f"  {'─'*22} {'─'*26} {'─'*12} {'─'*6}")
    for var, alg, size, status in alg_table:
        icon = "🔒" if status == "NOVA" else "🔄"
        print(f"  {var:<22} {alg:<26} {size:<12} {icon} {status}")

    print(f"\n{'─'*56}")
    print("  PRÓXIMOS PASSOS:")
    print("  1. Substitua o conteúdo do seu .env pelo bloco acima")
    print("  2. Execute: pip install argon2-cffi")
    print("  3. Reinicie o servidor")

    if keep_fernet and existing.get("ENCRYPTION_KEY"):
        print("  4. ✅ TOTP/2FA preservado — não precisa reconfigurar")
    else:
        print("  4. ⚠  Reconfigure o Google Authenticator (TOTP novo)")

    print(f"\n  ⚠  NUNCA commite o .env no git!")
    print(f"  ⚠  Faça backup criptografado destas chaves agora.")
    print(f"{sep}\n")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Gera chaves de segurança para o AmtechBot .env"
    )
    parser.add_argument(
        "--keep-fernet",
        action="store_true",
        help="Mantém ENCRYPTION_KEY/FERNET_KEY existente (preserva 2FA configurado)",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        metavar="PATH",
        help="Caminho do .env existente para preservar variáveis (padrão: .env)",
    )
    parser.add_argument(
        "--output",
        default=None,
        metavar="PATH",
        help="Salva o bloco gerado diretamente em um arquivo (padrão: só imprime)",
    )
    args = parser.parse_args()

    # Lê .env existente
    existing = read_env(args.env_file)
    warnings = validate_existing(existing)

    # Gera bloco
    block = generate_env_block(
        keep_fernet=args.keep_fernet,
        existing=existing,
    )

    # Imprime relatório
    print_report(
        keep_fernet=args.keep_fernet,
        existing=existing,
        warnings=warnings,
    )

    # Imprime o bloco
    print("─" * 56)
    print("  COLE ESTE BLOCO NO SEU .env:")
    print("─" * 56)
    print(block)

    # Salva em arquivo se --output
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(block)
        print(f"✅ Salvo em: {args.output}")
        print("   Verifique o arquivo antes de usar em produção.\n")


if __name__ == "__main__":
    main()
