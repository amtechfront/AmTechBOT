"""
fix_admin.py — Promove usuário a administrador direto no banco
TRADER_BOT/fix_admin.py

Rode com o dashboard parado:
    python fix_admin.py
"""

import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "app", "database", "trading_bot.db")

def main():
    if not os.path.exists(DB_PATH):
        print(f"❌ Banco não encontrado em: {DB_PATH}")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    # Mostra todos os usuários e seus níveis atuais
    users = conn.execute("SELECT id, username, is_admin FROM users").fetchall()

    if not users:
        print("❌ Nenhum usuário encontrado no banco.")
        conn.close()
        return

    print("\n── Usuários encontrados ─────────────────────")
    for u in users:
        status = "✅ ADMIN" if u["is_admin"] else "   usuário"
        print(f"  [{u['id']}] {u['username']} — {status}")
    print()

    username = input("darkpsy").strip()

    target = conn.execute(
        "SELECT id, is_admin FROM users WHERE username = ?", (username,)
    ).fetchone()

    if not target:
        print(f"❌ Usuário '{username}' não encontrado.")
        conn.close()
        return

    if target["is_admin"]:
        print(f"ℹ️  '{username}' já é administrador.")
        conn.close()
        return

    conn.execute("UPDATE users SET is_admin = 1 WHERE username = ?", (username,))
    conn.commit()
    conn.close()

    print(f"\n✅ '{username}' promovido a administrador com sucesso!")
    print("   Acesse /admin depois de reiniciar o dashboard.\n")

if __name__ == "__main__":
    main()