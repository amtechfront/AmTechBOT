import sqlite3

# Ajuste o caminho do seu banco de dados se necessário
db_path = r'C:\Users\Menao\Desktop\Workspace\Trader_bot\app\database\trading_bot.db'
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# Cole AQUI o novo hash que você gerou
novo_hash = '$2b$12$Mec7x4AwsIli1DlRBtR9SejhZmBR1rkOzM9/cq9xCFYJMMGKuzPH2'

# Atenção: verifique se o nome da coluna e da tabela estão corretos no seu banco
cursor.execute("UPDATE users SET password_hash = ? WHERE username = ?", (novo_hash, 'darkpsy'))

conn.commit()
conn.close()
print("Senha atualizada com sucesso para o usuário darkpsy!")