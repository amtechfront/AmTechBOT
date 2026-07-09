import sqlite3
conn = sqlite3.connect('app/database/trading_bot.db')

print("=== TABELAS ===")
tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
for t in tables:
    print(t[0])

print("\n=== ESQUEMA COMPLETO ===")
schema = conn.execute("SELECT sql FROM sqlite_master WHERE type='table'").fetchall()
for s in schema:
    print(s[0])
    print()

print("\n=== ÍNDICES ===")
indexes = conn.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index'").fetchall()
for i in indexes:
    print(i)

print("\n=== CONTAGEM DE LINHAS POR TABELA ===")
for t in tables:
    count = conn.execute(f'SELECT COUNT(*) FROM "{t[0]}"').fetchone()[0]
    print(f"{t[0]}: {count} linhas")

print("\n=== FOREIGN KEYS HABILITADAS? ===")
fk = conn.execute("PRAGMA foreign_keys").fetchone()
print(fk)

print("\n=== WAL MODE? ===")
wal = conn.execute("PRAGMA journal_mode").fetchone()
print(wal)

conn.close()