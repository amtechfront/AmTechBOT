import subprocess
import getpass
import sys
import os   
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Defina sua senha de administrador aqui
SENHA_ADMIN = os.getenv("SHUTDOWN_PASSWORD")

def desligar_servidor():
    print("--- GERENCIADOR DE SERVIDOR ---")
    senha = getpass.getpass("Digite a senha para desligar o servidor: ")
    
    if senha != SENHA_ADMIN:
        print("❌ Senha incorreta. Acesso negado.")
        return

    print("🔑 Autenticado. Encerrando o servidor Flask na porta 5000...")
    
    # O comando abaixo busca o processo que ocupa a porta 5000 e o encerra
    # Funciona no Windows
    cmd = 'for /f "tokens=5" %a in (\'netstat -aon ^| findstr :5000\') do taskkill /f /pid %a'
    
    try:
        subprocess.run(cmd, shell=True, check=True)
        print("✅ Servidor encerrado com sucesso.")
    except subprocess.CalledProcessError:
        print("⚠️ Nenhum servidor rodando na porta 5000.")

if __name__ == "__main__":
    desligar_servidor()