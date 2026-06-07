"""
debug_trades.py — Roda na raiz do projeto para inspecionar os trades no banco.
Uso: python debug_trades.py
"""
import sqlite3, os

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                  "app", "database", "trading_bot.db")

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

print("── Últimos 10 trades (todos os campos relevantes) ──")
rows = conn.execute("""
    SELECT id, user_id, side, symbol, price,
           pnl_pct, pnl_usd, exit_reason, result,
           timestamp, closed_at
      FROM trades
     ORDER BY id DESC LIMIT 10
""").fetchall()

if not rows:
    print("  ❌ Tabela trades VAZIA")
else:
    for r in rows:
        r = dict(r)
        print(f"  id={r['id']} user_id={r['user_id']} "
              f"side={repr(r['side'])} "        # repr mostra espaços/maiúsculas
              f"pnl_pct={r['pnl_pct']} "
              f"pnl_usd={r['pnl_usd']} "
              f"exit_reason={repr(r['exit_reason'])} "
              f"result={r['result']}")

print("\n── Contagem por side (exato) ──")
for row in conn.execute("SELECT side, COUNT(*) as n FROM trades GROUP BY side"):
    print(f"  side={repr(row[0])} → {row[1]} trades")

print("\n── Trades com pnl preenchido ──")
n = conn.execute("SELECT COUNT(*) FROM trades WHERE pnl_pct IS NOT NULL").fetchone()[0]
print(f"  {n} trades com pnl_pct preenchido")

conn.close()
