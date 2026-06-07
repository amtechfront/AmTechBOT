# Use a mesma instância de bcrypt que o seu servidor usa
from flask_bcrypt import Bcrypt
bcrypt = Bcrypt()

# Defina a senha que VOCÊ quer usar
senha_plana = "MacBookPro2024!"  # Substitua pela senha desejada

# Gere o hash E PRINTA PARA COPIAR
novo_hash = bcrypt.generate_password_hash(senha_plana).decode('utf-8')
print(f"USE ESTE HASH NO BANCO: {novo_hash}")