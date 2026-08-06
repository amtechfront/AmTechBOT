import sqlite3
conn = sqlite3.connect("app/database/trading_bot.db")
rows = conn.execute("SELECT id, username, is_admin, admin_key_hash FROM users WHERE username = 'darkpsy'").fetchall()
for r in rows:
    print(r)