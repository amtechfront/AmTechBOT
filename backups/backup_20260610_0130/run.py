import subprocess
import sys
import time
import os

def run():
    # Caminhos corrigidos conforme o que você informou
    dashboard_script = os.path.join("app", "dashboard", "dashboard_server.py")
    bot_script = os.path.join("app", "bot", "bot_v6.py")

    print("--- Iniciando Sistema Trader ---")
    
    # Validação simples para garantir que os caminhos existem
    if not os.path.exists(dashboard_script):
        print(f"ERRO: Não encontrei o arquivo em: {dashboard_script}")
        return
    if not os.path.exists(bot_script):
        print(f"ERRO: Não encontrei o arquivo em: {bot_script}")
        return

    try:
        # Inicia o Dashboard
        p1 = subprocess.Popen([sys.executable, dashboard_script])
        print(f"Dashboard iniciado com sucesso.")
        
        # Inicia o Bot
        p2 = subprocess.Popen([sys.executable, bot_script])
        print(f"Bot iniciado com sucesso.")

        # Mantém o script rodando
        while True:
            time.sleep(1)
            
    except KeyboardInterrupt:
        print("\n--- Encerrando processos... ---")
        p1.terminate()
        p2.terminate()
        print("Sistemas parados com sucesso.")

if __name__ == "__main__":
    run()