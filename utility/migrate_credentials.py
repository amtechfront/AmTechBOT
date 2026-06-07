#!/usr/bin/env python3
"""
Migration script to consolidate API credentials from users table into api_credentials table.
Ensures each user with api_key/secret_key has a corresponding row in api_credentials.
After running, the bot should be modified to read credentials exclusively from api_credentials.
"""
import sqlite3
import os
import sys

DB_PATH = os.path.join(os.path.dirname(__file__), "trading_bot.db")

def migrate():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Ensure api_credentials table exists (should already)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS api_credentials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                exchange TEXT NOT NULL DEFAULT 'coinex',
                api_key TEXT,
                secret_key TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)
        
        # Get all users with non-empty api_key or secret_key
        cursor.execute("""
            SELECT id, username, api_key, secret_key
            FROM users
            WHERE (api_key IS NOT NULL AND api_key != '')
               OR (secret_key IS NOT NULL AND secret_key != '')
        """)
        users = cursor.fetchall()
        print(f"Found {len(users)} users with API credentials in users table.")
        
        for user in users:
            user_id = user['id']
            username = user['username']
            api_key = user['api_key']
            secret_key = user['secret_key']
            
            # Check if api_credentials row exists for this user
            cursor.execute("SELECT id, api_key, secret_key FROM api_credentials WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            
            if row is None:
                # Insert new row
                cursor.execute("""
                    INSERT INTO api_credentials (user_id, exchange, api_key, secret_key)
                    VALUES (?, 'coinex', ?, ?)
                """, (user_id, api_key, secret_key))
                print(f"Inserted credentials for user {username} (id={user_id}) into api_credentials.")
            else:
                # Update existing row if different
                cred_id, cred_api_key, cred_secret_key = row
                if cred_api_key != api_key or cred_secret_key != secret_key:
                    cursor.execute("""
                        UPDATE api_credentials
                        SET api_key = ?, secret_key = ?
                        WHERE user_id = ?
                    """, (api_key, secret_key, user_id))
                    print(f"Updated credentials for user {username} (id={user_id}) in api_credentials.")
                else:
                    print(f"Credentials for user {username} (id={user_id}) already in sync.")
        
        # Optionally, report any api_credentials rows without matching user (orphans)
        cursor.execute("""
            SELECT ac.id, ac.user_id, u.username
            FROM api_credentials ac
            LEFT JOIN users u ON ac.user_id = u.id
            WHERE u.id IS NULL
        """)
        orphans = cursor.fetchall()
        if orphans:
            print(f"Warning: Found {len(orphans)} orphaned api_credentials rows (no matching user):")
            for o in orphans:
                print(f"  api_credentials.id={o['id']}, user_id={o['user_id']}")
        else:
            print("No orphaned api_credentials rows.")
        
        conn.commit()
        print("Migration completed.")

if __name__ == "__main__":
    migrate()