from app.dashboard.dashboard_server import app, db, User

with app.app_context():
    usuario = User.query.filter_by(username='batman').first()
    if usuario:
        usuario.api_key = None
        usuario.secret_key = None
        db.session.commit()
        print(f"✅ Chaves removidas com sucesso do usuário {usuario.username}'.")
    else:
        print("❌ Usuário não encontrado.")