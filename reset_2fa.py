#!/usr/bin/env python3
"""
reset_2fa.py — AmtechBot v6.7
Remove o TOTP secret do usuário para permitir novo login sem 2FA.
Após rodar este script, acesse o dashboard e reconfigure o 2FA.

Uso:
    python reset_2fa.py
    python reset_2fa.py --username darkpsy
    python reset_2fa.py --db caminho/para/amtech.db
"""

import os
import sys
import sqlite3
import argparse
from pathlib import Path


def find_db() -> Path:
    """Procura o banco SQLite em locais comuns do projeto."""
    candidates = [
        Path("app/database/amtech.db"),
        Path("app/database/users.db"),
        Path("database/amtech.db"),
        Path("amtech.db"),
        Path("users.db"),
        Path("app/amtech.db"),
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def find_user_table(conn) -> str:
    """Detecta o nome da tabela de usuários."""
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    print(f"  Tabelas encontradas: {tables}")
    for candidate in ["user", "users", "User", "Users", "account", "accounts"]:
        if candidate in tables:
            return candidate
    # Tenta achar qualquer tabela com coluna username
    for table in tables:
        try:
            cur = conn.execute(f"SELECT username FROM \"{table}\" LIMIT 1")
            return table
        except Exception:
            continue
    raise RuntimeError(f"Nenhuma tabela de usuários encontrada. Tabelas: {tables}")


def list_users(conn) -> list[dict]:
    table = find_user_table(conn)
    cur = conn.execute(
        f"SELECT id, username, totp_secret IS NOT NULL as has_2fa FROM \"{table}\""
    )
    return [{"id": r[0], "username": r[1], "has_2fa": bool(r[2]), "table": table} for r in cur.fetchall()]


def reset_2fa(conn, username: str) -> bool:
    users = list_users(conn)
    table = users[0]["table"] if users else "user"
    cur = conn.execute(
        f"UPDATE \"{table}\" SET totp_secret = NULL WHERE username = ?",
        (username,)
    )
    conn.commit()
    return cur.rowcount > 0


def reset_password(conn, username: str, new_password: str) -> bool:
    """Reseta a senha usando Argon2id se disponível, senão bcrypt."""
    try:
        from argon2 import PasswordHasher
        ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
        # Tenta carregar pepper do .env
        pepper = ""
        env_file = Path(".env")
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.startswith("PASSWORD_PEPPER="):
                    pepper = line.split("=", 1)[1].strip()
                    break
        hashed = ph.hash(new_password + pepper)
        algo = "Argon2id"
    except ImportError:
        try:
            import bcrypt
            hashed = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt()).decode()
            algo = "bcrypt"
        except ImportError:
            print("  [!] Nenhum hasher disponível. Instale: pip install argon2-cffi")
            return False

    cur = conn.execute(
        "UPDATE user SET password_hash = ? WHERE username = ?",
        (hashed, username)
    )
    conn.commit()
    if cur.rowcount > 0:
        print(f"  ✅ Senha resetada com {algo}")
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Reset 2FA do AmtechBot")
    parser.add_argument("--username", default=None, help="Username alvo (padrão: lista e pergunta)")
    parser.add_argument("--db", default=None, help="Caminho do banco SQLite")
    parser.add_argument("--reset-password", action="store_true", help="Também reseta a senha")
    args = parser.parse_args()

    # Localiza o banco
    db_path = Path(args.db) if args.db else find_db()
    if not db_path or not db_path.exists():
        print("\n[!] Banco SQLite não encontrado.")
        print("    Use: python reset_2fa.py --db caminho/para/amtech.db")
        sys.exit(1)

    print(f"\n  Banco: {db_path.resolve()}")

    conn = sqlite3.connect(str(db_path))

    # Lista usuários
    users = list_users(conn)
    if not users:
        print("  [!] Nenhum usuário encontrado no banco.")
        conn.close()
        sys.exit(1)

    print(f"\n  Usuários encontrados:")
    for u in users:
        status = "🔐 2FA ativo" if u["has_2fa"] else "🔓 sem 2FA"
        print(f"    [{u['id']}] {u['username']} — {status}")

    # Seleciona usuário
    username = args.username
    if not username:
        print()
        username = input("  Digite o username para resetar o 2FA: ").strip()

    user = next((u for u in users if u["username"] == username), None)
    if not user:
        print(f"\n  [!] Usuário '{username}' não encontrado.")
        conn.close()
        sys.exit(1)

    if not user["has_2fa"]:
        print(f"\n  ℹ  '{username}' não tem 2FA ativo.")
    else:
        print(f"\n  Resetando 2FA de '{username}'...")
        if reset_2fa(conn, username):
            print(f"  ✅ 2FA removido com sucesso!")
        else:
            print(f"  [!] Falha ao remover 2FA.")
            conn.close()
            sys.exit(1)

    # Reset de senha opcional
    if args.reset_password:
        print()
        new_pw = input("  Nova senha: ").strip()
        if len(new_pw) < 8:
            print("  [!] Senha muito curta (mínimo 8 chars).")
        else:
            reset_password(conn, username, new_pw)

    conn.close()

    print(f"""
  ─────────────────────────────────────────────
  PRÓXIMOS PASSOS:
  1. Acesse o dashboard normalmente (sem 2FA)
  2. Vá em CONFIG → API → Segurança
  3. Reconfigure o Google Authenticator
  ─────────────────────────────────────────────
""")


if __name__ == "__main__":
    main()
