import sys
sys.path.insert(0, '.')
from app.database.db_manager import init_db
init_db()
print('OK')