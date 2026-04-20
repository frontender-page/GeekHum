import sqlite3
import re
import secrets
from datetime import datetime

DB_NAME = 'geekhum.db'

def get_db_connection():
    """Универсальное подключение с поддержкой имен колонок"""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    # Таблица пользователей: добавил колонки для килчатов
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            role TEXT DEFAULT 'user',
            requests_count INTEGER DEFAULT 0,
            requests_today INTEGER DEFAULT 0,
            api_key TEXT UNIQUE,
            unlocked_skins TEXT DEFAULT '1',
            active_killchat_id INTEGER DEFAULT 1
        )
    ''')
    # Таблица логов безопасности
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS security_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            attack_type TEXT,
            payload TEXT,
            timestamp TEXT
        )
    ''')
    conn.commit()
    conn.close()
    print("База данных инициализирована. Колонки Арсенала на месте.")

# --- ФУНКЦИИ ПОЛЬЗОВАТЕЛЕЙ ---

def add_user(username, password, email):
    conn = get_db_connection()
    cursor = conn.cursor()
    new_api_key = f"gh_live_{secrets.token_hex(12)}"
    try:
        cursor.execute(
            '''INSERT INTO users 
               (username, password, email, role, requests_count, requests_today, api_key, unlocked_skins, active_killchat_id) 
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''', 
            (username, password, email, 'user', 0, 0, new_api_key, '1', 1)
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()

def verify_user(username, password):
    conn = get_db_connection()
    cursor = conn.cursor()
    # Берем всё через *, чтобы Row подхватил все ключи
    user = cursor.execute('SELECT * FROM users WHERE username = ? AND password = ?', (username, password)).fetchone()
    conn.close()
    return user

def get_user(username):
    conn = get_db_connection()
    cursor = conn.cursor()
    user = cursor.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
    conn.close()
    return user

def get_user_by_api_key(api_key):
    conn = get_db_connection()
    cursor = conn.cursor()
    user = cursor.execute('SELECT * FROM users WHERE api_key = ?', (api_key,)).fetchone()
    conn.close()
    return user

# --- СТАТИСТИКА И ЛИМИТЫ ---

def update_user_stats(username):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE users 
        SET requests_count = requests_count + 1, 
            requests_today = requests_today + 1 
        WHERE username = ?
    ''', (username,))
    conn.commit()
    conn.close()

def update_active_skin(username, skin_id):
    """Специальная функция для Арсенала"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET active_killchat_id = ? WHERE username = ?', (skin_id, username))
    conn.commit()
    conn.close()

def reset_daily_limits():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET requests_today = 0')
    conn.commit()
    conn.close()

def generate_new_api_key(username):
    new_key = f"gh_live_{secrets.token_hex(12)}"
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE users SET api_key = ? WHERE username = ?', (new_key, username))
    conn.commit()
    conn.close()
    return new_key

# --- БЕЗОПАСНОСТЬ (АНТИХАК) ---

def is_payload_dangerous(username, payload, context="Unknown"):
    if not payload or not isinstance(payload, str):
        return False

    # 1. Сначала проверяем на самые базовые символы (лучшая защита)
    # Если ты запрещаешь < и >, то 99% XSS уже сдохли.
    basic_check = [r"<", r">"]
    
    dangerous_patterns = [
        r"<script.*?>", r"javascript:", r"onerror\s*=", r"onload\s*=", 
        r"alert\(", r"eval\(", r"src\s*=\s*['\"]?x['\"]?", # подправил регулярку для src=x
        r"UNION\s+SELECT", r"DROP\s+TABLE", r"contenteditable"
    ]

    # Объединяем всё
    all_patterns = basic_check + dangerous_patterns

    for pattern in all_patterns:
        if re.search(pattern, payload, re.IGNORECASE):
            # Если нашли — логируем и бан
            save_security_log(username, f"Attack in {context}", payload)
            return True
            
    return False

def save_security_log(username, attack_type, payload):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO security_logs (username, attack_type, payload, timestamp) 
        VALUES (?, ?, ?, ?)
    """, (username, attack_type, payload[:200], datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    conn.close()

def get_flagged_users():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT username FROM security_logs")
    flagged = [row['username'] for row in cursor.fetchall()]
    conn.close()
    return flagged

# --- АДМИНКА ---

def get_all_users():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users")
    users = cursor.fetchall()
    conn.close()
    return users

def update_user_role(username, new_role):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET role = ? WHERE username = ?", (new_role, username))
    conn.commit()
    conn.close()

def update_user_skins(username, skins_string):
    """Обновляет строку разблокированных скинов пользователя"""
    conn = get_db_connection()
    try:
        conn.execute('UPDATE users SET unlocked_skins = ? WHERE username = ?', (skins_string, username))
        conn.commit()
    except Exception as e:
        print(f"DATABASE ERROR: {e}")
    finally:
        conn.close()