"""
debug_user_id.py — Descobre qual user_id o dashboard usa e onde estão os trades.
Uso: python debug_user_id.py
"""
import sqlite3, os

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                  "app", "database", "trading_bot.db")

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

print("── Todos os usuários ──────────────────────────────────────")
for u in conn.execute("SELECT id, username, bot_enabled FROM users").fetchall():
    print(f"  id={u['id']} username={u['username']} bot_enabled={u['bot_enabled']}")

print("\n── Trades por user_id ─────────────────────────────────────")
for r in conn.execute("SELECT user_id, COUNT(*) n FROM trades GROUP BY user_id").fetchall():
    print(f"  user_id={r['user_id']} → {r['n']} trades")

print("\n── Trades com user_id NULL ────────────────────────────────")
n = conn.execute("SELECT COUNT(*) FROM trades WHERE user_id IS NULL").fetchone()[0]
print(f"  {n} trades com user_id NULL")

print("\n── get_all_trades(1) retornaria: ──────────────────────────")
r1 = conn.execute("SELECT COUNT(*) FROM trades WHERE user_id=1").fetchone()[0]
print(f"  {r1} trades")

print("\n── get_all_trades(2) retornaria: ──────────────────────────")
r2 = conn.execute("SELECT COUNT(*) FROM trades WHERE user_id=2").fetchone()[0]
print(f"  {r2} trades")

print("\n── Sessão Flask usa current_user.id ───────────────────────")
print("  Faça login no dashboard e verifique qual id aparece acima.")
print("  Se get_all_trades(X) retorna 0, os trades estão em outro user_id.")

print("\n── SOLUÇÃO RÁPIDA ─────────────────────────────────────────")
users = conn.execute("SELECT id FROM users ORDER BY id").fetchall()
trades_uid = conn.execute("SELECT DISTINCT user_id FROM trades WHERE user_id IS NOT NULL").fetchall()
if users and trades_uid:
    dashboard_id = users[0]['id']   # primeiro usuário = provavelmente o logado
    trade_id     = trades_uid[0][0]
    if dashboard_id != trade_id:
        print(f"  ❌ Dashboard usa user_id={dashboard_id}, trades em user_id={trade_id}")
        print(f"  Execute no SQLite:")
        print(f"  UPDATE trades SET user_id={dashboard_id} WHERE user_id={trade_id};")
    else:
        print(f"  ✅ user_id={dashboard_id} bate — problema está em outro lugar")

conn.close()
