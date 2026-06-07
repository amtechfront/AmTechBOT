import sqlite3
import os
from cryptography.fernet import Fernet

# 1. Defina o caminho absoluto do banco (ajuste se a estrutura for diferente)
# Este script assume que ele está na raiz e o banco está em 'database/trading_bot.db'
DB_PATH = os.path.join("app", "database", "trading_bot.db")

print(f"DEBUG: Tentando abrir o banco em: {os.path.abspath(DB_PATH)}")


print(f"DEBUG: Conectando ao banco em: {DB_PATH}")

# 2. Configurações de migração (COLE OS DADOS DO SEU .ENV AQUI)
FERNET_KEY = b'' 
API_KEY = ""
SECRET_KEY = ""

try:
    # Inicializa o cifrador
    cipher = Fernet(FERNET_KEY)

    # Criptografa as chaves
    api_enc = cipher.encrypt(API_KEY.encode()).decode()
    secret_enc = cipher.encrypt(SECRET_KEY.encode()).decode()

    # 3. Conecta e atualiza o banco
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Atualiza o usuário 'darkpsy'
    cursor.execute("""
        UPDATE users 
        SET api_key = ?, secret_key = ? 
        WHERE username = ''
    """, (api_enc, secret_enc))
    
    conn.commit()
    conn.close()

    print("✅ Sucesso: Chaves criptografadas e salvas no banco para o usuário 'darkpsy'!")

except sqlite3.Error as e:
    print(f"❌ Erro de banco de dados: {e}")
except Exception as e:
    print(f"❌ Erro inesperado: {e}")