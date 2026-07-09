#!/usr/bin/env python3
"""
setup_superadmin.py — AmtechBot com Argon2 + Salt + Pepper
Configura super-admin usando o algoritmo Argon2 (mais seguro disponível)

Requisitos:
    pip install argon2-cffi python-dotenv

O que faz:
  1. Adiciona colunas admin_key_hash e admin_key_salt na tabela users
  2. Gera ADMIN_MASTER_KEY segura
  3. Calcula hash com Argon2 usando Salt + Pepper
  4. Salva no banco para o usuário especificado
  5. Mostra os valores para adicionar no .env

Uso:
    python setup_superadmin.py --username darkpsy
    python setup_superadmin.py --username darkpsy --force
    python setup_superadmin.py --username darkpsy --migrate
"""
import os
import sys
import json
import secrets
import sqlite3
import argparse
from pathlib import Path
from typing import Tuple, Optional, Dict, Any
from datetime import datetime

# ============================================================
# ARGON2 - O ALGORITMO MAIS SEGURO
# ============================================================
try:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerificationError, InvalidHash
except ImportError:
    print("[!] Instale o argon2-cffi:")
    print("    pip install argon2-cffi")
    sys.exit(1)

# ============================================================
# CONFIGURAÇÃO DO PEPPER (NUNCA DEVE FICAR NO BANCO)
# ============================================================
def get_pepper() -> str:
    """
    Obtém o pepper do .env ou gera um novo
    
    O pepper é uma chave secreta global que:
    - Fica no .env (NUNCA no banco)
    - É igual para todos os usuários
    - Protege contra comprometimento do banco
    """
    from dotenv import load_dotenv
    load_dotenv()
    
    pepper = os.getenv('ADMIN_PEPPER')
    if not pepper:
        # Gera pepper se não existir
        pepper = secrets.token_hex(64)  # 64 bytes = 128 caracteres hex
        print(f"\n  ⚠  NOVO PEPPER GERADO! Adicione ao .env:")
        print(f"  ADMIN_PEPPER={pepper}")
        print(f"  ⚠  GUARDE ESTE VALOR! Sem ele NÃO é possível verificar hashes!")
        print(f"  ⚠  Se perder, terá que reconfigurar TODOS os administradores.\n")
    
    return pepper


def get_argon2_params() -> Dict[str, Any]:
    """
    Retorna parâmetros otimizados para Argon2
    
    Parâmetros:
        time_cost: Número de iterações (recomendado: 2-3)
        memory_cost: Memória em KiB (recomendado: 65536 = 64MB)
        parallelism: Número de threads (recomendado: 1-4)
        hash_len: Tamanho do hash em bytes (recomendado: 32)
        salt_len: Tamanho do salt em bytes (recomendado: 32)
    """
    # Parâmetros balanceados para segurança e performance
    return {
        'time_cost': 3,           # 3 iterações
        'memory_cost': 65536,     # 64 MB de memória
        'parallelism': 4,         # 4 threads
        'hash_len': 32,           # 32 bytes = 256 bits
        'salt_len': 32,           # 32 bytes = 256 bits
        'encoding': 'utf-8'       # Codificação
    }


def hash_with_argon2(username: str, master_key: str, pepper: str, salt: Optional[str] = None) -> Tuple[str, str, Dict]:
    """
    Gera hash usando Argon2 com SALT + PEPPER
    
    Args:
        username: Nome do usuário
        master_key: Chave mestra
        pepper: Pepper global (secreto, do .env)
        salt: Salt opcional (se None, gera novo)
    
    Returns:
        (hash_string, salt_hex, params)
    
    O Argon2 já inclui salt internamente, mas adicionamos
    um salt extra para compatibilidade e camada adicional.
    """
    params = get_argon2_params()
    
    # Gera salt se não fornecido
    if salt is None:
        salt = secrets.token_hex(params['salt_len'])
    
    # Cria o PasswordHasher com os parâmetros
    ph = PasswordHasher(
        time_cost=params['time_cost'],
        memory_cost=params['memory_cost'],
        parallelism=params['parallelism'],
        hash_len=params['hash_len']
    )
    
    # Combina todos os componentes
    # username + master_key + pepper + salt
    raw_password = f"{username}:{master_key}:{pepper}:{salt}"
    
    # Gera o hash Argon2
    hash_result = ph.hash(raw_password)
    
    # Salva os parâmetros para verificação
    params['salt_used'] = salt
    
    return hash_result, salt, params


def verify_argon2(username: str, master_key: str, stored_hash: str, stored_salt: str, pepper: str) -> bool:
    """
    Verifica se a chave corresponde ao hash usando Argon2
    
    Args:
        username: Nome do usuário
        master_key: Chave a ser verificada
        stored_hash: Hash armazenado no banco (formato Argon2)
        stored_salt: Salt armazenado no banco
        pepper: Pepper global (do .env)
    
    Returns:
        True se válida
    """
    try:
        ph = PasswordHasher()
        
        # Reconstrói a senha com os mesmos parâmetros
        raw_password = f"{username}:{master_key}:{pepper}:{stored_salt}"
        
        # Verifica o hash
        ph.verify(stored_hash, raw_password)
        return True
        
    except VerificationError:
        return False
    except InvalidHash:
        return False
    except Exception:
        return False


def verify_argon2_with_params(username: str, master_key: str, stored_hash: str, stored_salt: str, pepper: str, params: Dict) -> bool:
    """
    Verifica usando parâmetros específicos (para compatibilidade)
    """
    try:
        ph = PasswordHasher(
            time_cost=params.get('time_cost', 3),
            memory_cost=params.get('memory_cost', 65536),
            parallelism=params.get('parallelism', 4),
            hash_len=params.get('hash_len', 32)
        )
        
        raw_password = f"{username}:{master_key}:{pepper}:{stored_salt}"
        ph.verify(stored_hash, raw_password)
        return True
        
    except VerificationError:
        return False
    except InvalidHash:
        return False
    except Exception:
        return False


def get_hash_info(hash_string: str) -> Dict:
    """
    Extrai informações de um hash Argon2
    """
    try:
        ph = PasswordHasher()
        return ph.verify(hash_string, 'dummy')  # Não usado, apenas para extrair info
    except:
        return {}


def backup_database(db_path: Path) -> Optional[Path]:
    """Cria backup do banco antes de modificações"""
    import shutil
    import time
    
    try:
        backup_path = db_path.parent / f"{db_path.stem}_backup_{int(time.time())}{db_path.suffix}"
        shutil.copy2(db_path, backup_path)
        print(f"  💾 Backup criado: {backup_path}")
        return backup_path
    except Exception as e:
        print(f"  ⚠  Erro ao criar backup: {e}")
        return None


def migrate_to_argon2(db_path: Path, pepper: str) -> None:
    """
    Migra usuários existentes para Argon2 com Salt + Pepper
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    
    try:
        # Verifica colunas
        cols = [r[1] for r in conn.execute("PRAGMA table_info('users')").fetchall()]
        
        # Adiciona colunas se necessário
        if "admin_key_hash" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_hash TEXT DEFAULT NULL")
        
        if "admin_key_salt" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_salt TEXT DEFAULT NULL")
        
        if "admin_key_params" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_params TEXT DEFAULT NULL")
        
        conn.commit()
        
        # Busca usuários com hash mas sem salt (versão antiga)
        users = conn.execute(
            """SELECT id, username, admin_key_hash 
               FROM users 
               WHERE admin_key_hash IS NOT NULL AND admin_key_salt IS NULL"""
        ).fetchall()
        
        if not users:
            print("  ℹ  Nenhum usuário para migrar.")
            return
        
        print(f"  🔄 Migrando {len(users)} usuários para Argon2...")
        
        for user in users:
            # Gera novo salt e hash com Argon2
            # Nota: A chave antiga é usada como master_key para manter acesso
            # Isso é feito para não perder o acesso dos usuários existentes
            old_key = user['admin_key_hash']  # Na migração, usamos o hash antigo como chave
            
            new_salt = secrets.token_hex(32)
            new_hash, _, params = hash_with_argon2(
                username=user['username'],
                master_key=old_key,
                pepper=pepper,
                salt=new_salt
            )
            
            # Atualiza no banco
            conn.execute(
                """UPDATE users 
                   SET admin_key_hash = ?, 
                       admin_key_salt = ?, 
                       admin_key_params = ? 
                   WHERE id = ?""",
                (new_hash, new_salt, json.dumps(params), user['id'])
            )
            
            print(f"  ✅ Usuário {user['username']} migrado com sucesso!")
        
        conn.commit()
        print(f"  ✅ Migração concluída!")
        
    except Exception as e:
        print(f"  ❌ Erro na migração: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(
        description="Configura super-admin com Argon2 + Salt + Pepper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python setup_superadmin.py --username darkpsy
  python setup_superadmin.py --username darkpsy --force
  python setup_superadmin.py --username darkpsy --migrate
  python setup_superadmin.py --username darkpsy --verify --key "chave"
        """
    )
    parser.add_argument("--username", required=True, help="Nome do usuário administrador")
    parser.add_argument("--db", default="app/database/trading_bot.db", help="Caminho do banco")
    parser.add_argument("--key", default=None, help="Chave mestra (opcional)")
    parser.add_argument("--force", action="store_true", help="Força recriação da chave")
    parser.add_argument("--verify", action="store_true", help="Verifica se a chave é válida")
    parser.add_argument("--migrate", action="store_true", help="Migra usuários existentes para Argon2")
    parser.add_argument("--no-backup", action="store_true", help="Não cria backup do banco")
    parser.add_argument("--pepper", default=None, help="Pepper personalizado")
    parser.add_argument("--show-hash", action="store_true", help="Mostra detalhes do hash")
    args = parser.parse_args()

    # ============================================================
    # OBTÉM O PEPPER
    # ============================================================
    pepper = args.pepper or get_pepper()
    
    if not pepper:
        print("  ❌ Pepper não configurado! Configure no .env:")
        print("  ADMIN_PEPPER=seu_pepper_aqui")
        sys.exit(1)
    
    # ============================================================
    # CONFIGURAÇÃO DO BANCO
    # ============================================================
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[!] Banco não encontrado: {db_path}")
        sys.exit(1)
    
    # ============================================================
    # MODO MIGRAÇÃO
    # ============================================================
    if args.migrate:
        print(f"\n{'═'*60}")
        print(f"  🔄 MIGRAÇÃO PARA ARGON2")
        print(f"{'═'*60}")
        migrate_to_argon2(db_path, pepper)
        return
    
    # ============================================================
    # CONECTA AO BANCO
    # ============================================================
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    
    try:
        # ============================================================
        # VERIFICA USUÁRIO
        # ============================================================
        user = conn.execute(
            "SELECT id, username, is_admin FROM users WHERE username=?", 
            (args.username,)
        ).fetchone()
        
        if not user:
            print(f"[!] Usuário '{args.username}' não encontrado.")
            conn.close()
            sys.exit(1)
        
        print(f"\n{'═'*60}")
        print(f"  🔐 CONFIGURAÇÃO SUPER-ADMIN COM ARGON2")
        print(f"{'═'*60}")
        print(f"  👤 Usuário: {user['username']} (id={user['id']}, is_admin={user['is_admin']})")
        print(f"  🌶️ Pepper: {pepper[:16]}... (do .env)")
        print(f"  🧂 Salt:   Gerado por usuário (armazenado no banco)")
        print(f"  ⚡ Algoritmo: Argon2 (vencedor PHC)")
        print(f"{'═'*60}")
        
        # ============================================================
        # ADICIONA COLUNAS SE NECESSÁRIO
        # ============================================================
        cols = [r[1] for r in conn.execute("PRAGMA table_info('users')").fetchall()]
        
        if "admin_key_hash" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_hash TEXT DEFAULT NULL")
            print("  ✅ Coluna admin_key_hash adicionada.")
        
        if "admin_key_salt" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_salt TEXT DEFAULT NULL")
            print("  ✅ Coluna admin_key_salt adicionada.")
        
        if "admin_key_params" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN admin_key_params TEXT DEFAULT NULL")
            print("  ✅ Coluna admin_key_params adicionada.")
        
        conn.commit()
        
        # ============================================================
        # MODO VERIFY
        # ============================================================
        if args.verify:
            if not args.key:
                print("  ⚠  --verify requer --key")
                conn.close()
                sys.exit(1)
            
            # Busca o hash e salt
            stored = conn.execute(
                "SELECT admin_key_hash, admin_key_salt, admin_key_params FROM users WHERE username=?",
                (args.username,)
            ).fetchone()
            
            if not stored or not stored['admin_key_hash']:
                print(f"  ❌ Usuário não configurado como admin")
                conn.close()
                sys.exit(1)
            
            # Verifica com Argon2
            is_valid = verify_argon2(
                username=args.username,
                master_key=args.key,
                stored_hash=stored['admin_key_hash'],
                stored_salt=stored['admin_key_salt'],
                pepper=pepper
            )
            
            if is_valid:
                print(f"\n  ✅ Chave VÁLIDA para {args.username}!")
                print(f"  🔐 Hash: {stored['admin_key_hash'][:32]}...")
            else:
                print(f"\n  ❌ Chave INVÁLIDA para {args.username}")
            
            conn.close()
            return
        
        # ============================================================
        # VERIFICA SE JÁ EXISTE
        # ============================================================
        existing = conn.execute(
            "SELECT admin_key_hash, admin_key_salt FROM users WHERE username=?", 
            (args.username,)
        ).fetchone()
        
        if existing and existing['admin_key_hash'] and not args.force:
            print(f"\n  ⚠  Usuário já possui chave configurada!")
            print(f"  Use --force para sobrescrever.")
            print(f"  Use --verify para verificar a chave atual.")
            conn.close()
            sys.exit(1)
        
        # ============================================================
        # BACKUP
        # ============================================================
        if not args.no_backup:
            backup_database(db_path)
        
        # ============================================================
        # GERA OU USA CHAVE
        # ============================================================
        master_key = args.key
        if not master_key:
            master_key = secrets.token_hex(32)  # 32 bytes = 64 caracteres
            print(f"  ✅ Nova chave gerada: {master_key[:16]}...")
        else:
            print(f"  📌 Usando chave fornecida: {master_key[:16]}...")
        
        # ============================================================
        # APLICA ARGON2 + SALT + PEPPER
        # ============================================================
        key_hash, salt, params = hash_with_argon2(
            username=args.username,
            master_key=master_key,
            pepper=pepper
        )
        
        print(f"\n  ✅ Hash calculado com ARGON2 + SALT + PEPPER")
        print(f"  📌 Salt: {salt[:16]}...")
        print(f"  📌 Hash: {key_hash[:32]}...")
        print(f"  📌 Parâmetros:")
        print(f"     - Time Cost: {params['time_cost']}")
        print(f"     - Memory Cost: {params['memory_cost']} KiB")
        print(f"     - Parallelism: {params['parallelism']}")
        print(f"     - Hash Length: {params['hash_len']} bytes")
        
        # ============================================================
        # SALVA NO BANCO
        # ============================================================
        conn.execute(
            """UPDATE users 
               SET admin_key_hash = ?, 
                   admin_key_salt = ?, 
                   admin_key_params = ?,
                   is_admin = 1 
               WHERE username = ?""",
            (key_hash, salt, json.dumps(params), args.username)
        )
        conn.commit()
        
        # ============================================================
        # SALVA NO .ENV
        # ============================================================
        from dotenv import load_dotenv, set_key
        load_dotenv()
        
        env_file = Path(".env")
        
        # Atualiza ADMIN_MASTER_KEY
        set_key(str(env_file), "ADMIN_MASTER_KEY", master_key)
        
        # Atualiza ADMIN_PEPPER se não existir
        current_pepper = os.getenv('ADMIN_PEPPER')
        if not current_pepper:
            set_key(str(env_file), "ADMIN_PEPPER", pepper)
        
        # ============================================================
        # EXIBE RESULTADO
        # ============================================================
        print(f"\n{'═'*60}")
        print(f"  ✅ SUPER-ADMIN CONFIGURADO COM ARGON2!")
        print(f"{'═'*60}")
        print(f"\n  👤 Usuário: {args.username}")
        print(f"  🔑 Chave: {master_key}")
        print(f"  🧂 Salt:  {salt[:16]}... (salvo no banco)")
        print(f"  🌶️ Pepper: {pepper[:16]}... (no .env, NÃO salvo no banco)")
        print(f"\n  📝 Variáveis no .env:")
        print(f"  ADMIN_MASTER_KEY={master_key}")
        print(f"  ADMIN_PEPPER={pepper}")
        
        if args.show_hash:
            print(f"\n  🔐 Hash completo:")
            print(f"  {key_hash}")
        
        print(f"\n  ⚠  GUARDE AMBAS AS CHAVES EM LOCAL SEGURO!")
        print(f"  ⚠  Se perder o PEPPER, NÃO será possível verificar hashes!")
        print(f"  ⚠  Use --verify para testar a chave:")
        print(f"  python setup_superadmin.py --username {args.username} --verify --key \"{master_key}\"")
        print(f"{'═'*60}\n")
        
    except Exception as e:
        print(f"  ❌ Erro: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()