import sqlite3

DB = "app/database/trading_bot.db"
OWNER_USERNAME = "darkpsy" 

conn = sqlite3.connect(DB)

# --- ADICIONE ESTA PARTE PARA GARANTIR A ESTRUTURA ---
conn.execute("""
    CREATE TABLE IF NOT EXISTS api_credentials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        exchange TEXT NOT NULL,
        api_key TEXT NOT NULL,
        secret_key TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
""")
# ----------------------------------------------------

# Pega o id do usuário dono dos dados antigos
owner = conn.execute(
    "SELECT id FROM users WHERE username = ?", (OWNER_USERNAME,)
).fetchone()

if not owner:
    print(f"Usuário '{OWNER_USERNAME}' não encontrado.")
    exit(1)

owner_id = owner[0]

# 1. Adiciona colunas user_id onde não existem
for table in ("trades", "positions"):
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER")
        print(f"OK: coluna user_id adicionada em {table}")
    except Exception:
        print(f"INFO: user_id já existe em {table}")

# 2. Associa todos os registros existentes ao owner
conn.execute("UPDATE trades    SET user_id = ? WHERE user_id IS NULL", (owner_id,))
conn.execute("UPDATE positions SET user_id = ? WHERE user_id IS NULL", (owner_id,))

# 3. Migra api_key/secret_key da tabela users para api_credentials
conn.execute("""
    INSERT OR IGNORE INTO api_credentials (user_id, exchange, api_key, secret_key)
    SELECT id, 'coinex', api_key, secret_key
    FROM users
    WHERE api_key IS NOT NULL
""")

conn.commit()
conn.close()
print(f"Migração concluída. Todos os dados associados ao user_id={owner_id}.")