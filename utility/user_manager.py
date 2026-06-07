import sqlite3
import sys
from werkzeug.security import generate_password_hash
import os
import getpass
from dotenv import load_dotenv
load_dotenv()

"Gerenciador de Usuários para o Bot de Trading"
"Permite adicionar ou deletar usuários do banco de dados com autenticação de senha."
"python user_manager.py add nome_do_usuario senha_do_usuario"
"python user_manager.py del nome_do_usuario"


DB_PATH = r"C:\Users\Menao\Desktop\Workspace\Trader_bot\app\database\trading_bot.db"

def verificar_admin():
    """Função auxiliar para validar a senha de admin."""
    senha_admin = os.getenv("ADMIN_PASSWORD")
    senha_digitada = getpass.getpass("Digite a senha de ADMIN para confirmar a operação: ")
    return senha_digitada == senha_admin

def adicionar_usuario(username, password):
    if not verificar_admin():
        print("❌ Acesso negado! Senha incorreta.")
        return

    hashed_pw = generate_password_hash(password)
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (username, password) VALUES (?, ?)", (username, hashed_pw))
        conn.commit()
        print(f"✅ Usuário '{username}' adicionado com sucesso!")
    except sqlite3.IntegrityError:
        print(f"❌ Erro: Usuário '{username}' já existe.")
    finally:
        conn.close()

def deletar_usuario(username):
    if not verificar_admin():
        print("❌ Acesso negado! Senha incorreta.")
        return

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM users WHERE username = ?", (username,))
    if cursor.rowcount > 0:
        conn.commit()
        print(f"✅ Usuário '{username}' deletado com sucesso!")
    else:
        print(f"⚠️ Usuário '{username}' não encontrado.")
    conn.close()

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Uso: python user_manager.py [add/del] [username] [password (apenas para add)]")
    else:
        comando = sys.argv[1]
        user = sys.argv[2]
        
        if comando == "add" and len(sys.argv) == 4:
            adicionar_usuario(user, sys.argv[3])
        elif comando == "del":
            deletar_usuario(user)
        else:
            print("Comando inválido ou faltando argumentos.")