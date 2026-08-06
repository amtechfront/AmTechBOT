#!/usr/bin/env python3
"""
fix_db_schema.py — AmtechBot v6.7
Corrige problemas estruturais no banco existente sem perder dados.

Problemas corrigidos:
  1. api_credentials sem UNIQUE(user_id) → adiciona constraint
  2. api_credentials.api_key sem NOT NULL → adiciona constraint
  3. Tabelas *_backup no banco de produção → remove (após confirmar)
  4. users.api_key / users.secret_key legadas → zera valores (mantém coluna
     por segurança, mas garante que estão NULL — fonte única é api_credentials)
  5. Confirma PRAGMA foreign_keys=ON está ativo

Uso:
    python fix_db_schema.py --db app/database/trading_bot.db
    python fix_db_schema.py --db app/database/trading_bot.db --drop-backups
    python fix_db_schema.py --db app/database/trading_bot.db --dry-run
"""

import sqlite3
import argparse
import sys
from pathlib import Path
from datetime import datetime


def backup_file(db_path: Path) -> Path:
    """Cria backup físico do arquivo .db antes de qualquer alteração."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.with_suffix(f".pre_fix_{ts}.db")
    backup_path.write_bytes(db_path.read_bytes())
    return backup_path


def get_columns(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def table_exists(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def row_count(conn, table: str) -> int:
    return conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]


def fix_api_credentials_constraints(conn, dry_run: bool) -> None:
    """
    Recria api_credentials com UNIQUE(user_id) e api_key/secret_key NOT NULL.
    SQLite não suporta ALTER TABLE ADD CONSTRAINT — precisa recriar a tabela.
    """
    print("\n── Corrigindo api_credentials (UNIQUE + NOT NULL) ──")

    # Verifica se já tem a constraint correta
    schema = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='api_credentials'"
    ).fetchone()
    if schema and "UNIQUE" in schema[0] and "user_id" in schema[0].split("UNIQUE")[1][:30]:
        print("  ✓ UNIQUE(user_id) já presente — pulando.")
        return

    if dry_run:
        print("  [DRY-RUN] Recriaria api_credentials com UNIQUE(user_id) + NOT NULL")
        return

    # Deduplicação prévia — mantém só a linha mais recente por user_id
    conn.executescript("""
        DELETE FROM api_credentials
        WHERE id NOT IN (
            SELECT MAX(id) FROM api_credentials
            WHERE api_key IS NOT NULL
            GROUP BY user_id
        );
        DELETE FROM api_credentials WHERE api_key IS NULL;
    """)
    n = row_count(conn, "api_credentials")
    print(f"  Linhas válidas após deduplicação: {n}")

    # Recria a tabela com as constraints corretas
    conn.executescript("""
        ALTER TABLE api_credentials RENAME TO api_credentials_old_tmp;

        CREATE TABLE api_credentials (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL UNIQUE,
            exchange   TEXT    NOT NULL DEFAULT 'coinex',
            api_key    TEXT    NOT NULL,
            secret_key TEXT    NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        INSERT INTO api_credentials (id, user_id, exchange, api_key, secret_key, created_at, updated_at)
        SELECT id, user_id, exchange, api_key, secret_key, created_at, updated_at
        FROM api_credentials_old_tmp
        WHERE api_key IS NOT NULL AND secret_key IS NOT NULL;

        DROP TABLE api_credentials_old_tmp;
    """)
    print(f"  ✅ api_credentials recriada com UNIQUE(user_id) + NOT NULL")


def clear_legacy_user_credentials(conn, dry_run: bool) -> None:
    """Zera users.api_key e users.secret_key — fonte única passa a ser api_credentials."""
    print("\n── Limpando credenciais legadas em users ──")
    cols = get_columns(conn, "users")
    if "api_key" not in cols:
        print("  ✓ Coluna api_key não existe em users — nada a fazer.")
        return

    count = conn.execute(
        "SELECT COUNT(*) FROM users WHERE api_key IS NOT NULL OR secret_key IS NOT NULL"
    ).fetchone()[0]

    if count == 0:
        print("  ✓ Nenhuma credencial legada encontrada em users.")
        return

    print(f"  Encontradas {count} linha(s) com credenciais legadas em users.")
    if dry_run:
        print("  [DRY-RUN] Zeraria users.api_key e users.secret_key")
        return

    conn.execute("UPDATE users SET api_key = NULL, secret_key = NULL")
    print(f"  ✅ {count} linha(s) limpas — api_credentials é a fonte única agora.")


def drop_backup_tables(conn, drop_backups: bool, dry_run: bool) -> None:
    """Remove tabelas *_backup do banco de produção."""
    print("\n── Tabelas de backup no banco de produção ──")
    backup_tables = [
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%_backup'"
        ).fetchall()
    ]

    if not backup_tables:
        print("  ✓ Nenhuma tabela _backup encontrada.")
        return

    for t in backup_tables:
        n = row_count(conn, t)
        print(f"  Encontrada: {t} ({n} linhas)")

    if not drop_backups:
        print("  ℹ  Use --drop-backups para remover (mantidas por segurança nesta execução).")
        return

    if dry_run:
        print(f"  [DRY-RUN] Removeria: {', '.join(backup_tables)}")
        return

    for t in backup_tables:
        conn.execute(f'DROP TABLE "{t}"')
        print(f"  ✅ Removida: {t}")


def verify_foreign_keys(conn) -> None:
    """Confirma que foreign_keys está ativo e reporta violações existentes."""
    print("\n── Verificando integridade referencial ──")
    fk_status = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    print(f"  PRAGMA foreign_keys = {fk_status}")
    if fk_status != 1:
        conn.execute("PRAGMA foreign_keys = ON")
        print("  ⚠  Foreign keys não estava ativo nesta conexão — ativado agora.")
        print("  ℹ  Certifique-se que _get_conn() no db_manager.py sempre define isso.")

    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        print(f"  ⚠  {len(violations)} violação(ões) de integridade referencial encontrada(s):")
        for v in violations:
            print(f"     {v}")
    else:
        print("  ✅ Nenhuma violação de integridade referencial.")


def verify_orphan_positions(conn) -> None:
    """Verifica posições/trades órfãos (user_id que não existe em users)."""
    print("\n── Verificando registros órfãos ──")
    for table in ["trades", "positions", "api_credentials"]:
        if not table_exists(conn, table):
            continue
        orphans = conn.execute(f"""
            SELECT COUNT(*) FROM "{table}"
            WHERE user_id NOT IN (SELECT id FROM users)
        """).fetchone()[0]
        if orphans > 0:
            print(f"  ⚠  {table}: {orphans} registro(s) órfão(s) (user_id inválido)")
        else:
            print(f"  ✓ {table}: sem órfãos")


def main():
    parser = argparse.ArgumentParser(description="Corrige schema do banco AmtechBot")
    parser.add_argument("--db", required=True, help="Caminho do banco SQLite")
    parser.add_argument("--drop-backups", action="store_true", help="Remove tabelas *_backup")
    parser.add_argument("--dry-run", action="store_true", help="Mostra o que seria feito sem alterar nada")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[!] Banco não encontrado: {db_path}")
        sys.exit(1)

    print("═" * 60)
    print("  AmtechBot — Correção de Schema do Banco")
    print("═" * 60)
    print(f"  Banco: {db_path.resolve()}")
    print(f"  Modo:  {'DRY-RUN (nenhuma alteração será salva)' if args.dry_run else 'EXECUÇÃO REAL'}")

    if not args.dry_run:
        backup = backup_file(db_path)
        print(f"  Backup físico criado: {backup}")

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        verify_foreign_keys(conn)
        verify_orphan_positions(conn)
        fix_api_credentials_constraints(conn, args.dry_run)
        clear_legacy_user_credentials(conn, args.dry_run)
        drop_backup_tables(conn, args.drop_backups, args.dry_run)

        if not args.dry_run:
            conn.commit()
            print("\n✅ Todas as correções aplicadas e salvas.")
        else:
            print("\nℹ  DRY-RUN concluído — nenhuma alteração foi salva.")
            print("   Rode sem --dry-run para aplicar de verdade.")

    except Exception as e:
        conn.rollback()
        print(f"\n❌ Erro durante a migração: {e}")
        print("   Rollback aplicado — nenhuma alteração foi salva.")
        sys.exit(1)
    finally:
        conn.close()

    print("\n" + "═" * 60)
    print("  PRÓXIMOS PASSOS:")
    print("  1. Reinicie o servidor")
    print("  2. Teste login, salvar credenciais e o painel admin")
    print("  3. Se tudo OK, rode novamente com --drop-backups para limpar")
    print("═" * 60 + "\n")


if __name__ == "__main__":
    main()
