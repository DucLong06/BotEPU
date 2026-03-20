"""SQLite database operations for BotEPU state persistence.

Tables: users, schedules, grades, sent_messages, check_log
Multi-user support: all schedule/grade data is keyed by user_id.
"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from src.config import DB_PATH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_user_id INTEGER NOT NULL UNIQUE,
    student_id TEXT NOT NULL,
    password TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    approved INTEGER DEFAULT 0,
    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    week_key TEXT NOT NULL,
    raw_html_hash TEXT NOT NULL,
    schedule_data TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, week_key)
);

CREATE TABLE IF NOT EXISTS grades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    subject_code TEXT NOT NULL,
    subject_name TEXT NOT NULL,
    grade_data TEXT NOT NULL,
    grade_hash TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, subject_code)
);

CREATE TABLE IF NOT EXISTS sent_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    thread_id INTEGER,
    message_type TEXT NOT NULL,
    expires_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS check_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_type TEXT NOT NULL,
    user_id INTEGER,
    checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'success',
    error_message TEXT
);
"""


def _connect() -> sqlite3.Connection:
    """Create connection with row factory."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create tables if they don't exist."""
    with _connect() as conn:
        conn.executescript(_SCHEMA)


# -- Users --

def register_user(telegram_user_id: int, student_id: str,
                  password: str, chat_id: int) -> bool:
    """Register or update a user. Returns True if new, False if updated."""
    with _connect() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE telegram_user_id = ?",
            (telegram_user_id,),
        ).fetchone()
        conn.execute(
            """INSERT INTO users (telegram_user_id, student_id, password, chat_id)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_user_id) DO UPDATE SET
                 student_id = excluded.student_id,
                 password = excluded.password,
                 chat_id = excluded.chat_id""",
            (telegram_user_id, student_id, password, chat_id),
        )
        return existing is None


def get_user(telegram_user_id: int) -> dict | None:
    """Get user by Telegram user ID."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE telegram_user_id = ?",
            (telegram_user_id,),
        ).fetchone()
        return dict(row) if row else None


def get_all_users() -> list[dict]:
    """Get all registered users."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM users").fetchall()
        return [dict(r) for r in rows]


def approve_user(telegram_user_id: int) -> bool:
    """Approve a user. Returns True if found."""
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE users SET approved = 1 WHERE telegram_user_id = ?",
            (telegram_user_id,),
        )
        return cursor.rowcount > 0


def reject_user(telegram_user_id: int) -> bool:
    """Reject and remove a user. Returns True if found."""
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM users WHERE telegram_user_id = ?",
            (telegram_user_id,),
        )
        return cursor.rowcount > 0


def remove_user(telegram_user_id: int) -> bool:
    """Remove a user. Returns True if found and removed."""
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM users WHERE telegram_user_id = ?",
            (telegram_user_id,),
        )
        return cursor.rowcount > 0


def get_approved_users() -> list[dict]:
    """Get only approved users for scheduled checks."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM users WHERE approved = 1").fetchall()
        return [dict(r) for r in rows]


# -- Schedules (per user) --

def get_schedule_hash(user_id: int, week_key: str) -> str | None:
    """Return last known hash for a user's week."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT raw_html_hash FROM schedules WHERE user_id = ? AND week_key = ?",
            (user_id, week_key),
        ).fetchone()
        return row["raw_html_hash"] if row else None


def save_schedule(user_id: int, week_key: str, html_hash: str, data: list[dict]) -> None:
    """Upsert schedule data for a user's week."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO schedules (user_id, week_key, raw_html_hash, schedule_data)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, week_key) DO UPDATE SET
                 raw_html_hash = excluded.raw_html_hash,
                 schedule_data = excluded.schedule_data,
                 created_at = CURRENT_TIMESTAMP""",
            (user_id, week_key, html_hash, json.dumps(data, ensure_ascii=False)),
        )


# -- Grades (per user) --

def get_all_grade_hashes(user_id: int) -> dict[str, str]:
    """Return dict of subject_code -> grade_hash for a user."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT subject_code, grade_hash FROM grades WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return {r["subject_code"]: r["grade_hash"] for r in rows}


def save_grade(user_id: int, subject_code: str, name: str,
               data: dict, grade_hash: str) -> None:
    """Upsert grade entry for a user."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO grades (user_id, subject_code, subject_name, grade_data, grade_hash)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(user_id, subject_code) DO UPDATE SET
                 subject_name = excluded.subject_name,
                 grade_data = excluded.grade_data,
                 grade_hash = excluded.grade_hash,
                 updated_at = CURRENT_TIMESTAMP""",
            (user_id, subject_code, name,
             json.dumps(data, ensure_ascii=False), grade_hash),
        )


# -- Sent Messages --

def save_message(chat_id: int, message_id: int, thread_id: int | None,
                 msg_type: str, expires_at: datetime | None = None) -> None:
    """Record a sent message for later deletion."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO sent_messages
               (chat_id, message_id, thread_id, message_type, expires_at)
               VALUES (?, ?, ?, ?, ?)""",
            (chat_id, message_id, thread_id, msg_type,
             expires_at.isoformat() if expires_at else None),
        )


def get_expired_messages() -> list[dict]:
    """Return messages past their expiry time."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT id, chat_id, message_id FROM sent_messages
               WHERE expires_at IS NOT NULL AND expires_at <= ?""",
            (datetime.now().isoformat(),),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_message_record(record_id: int) -> None:
    """Remove sent message record after successful deletion."""
    with _connect() as conn:
        conn.execute("DELETE FROM sent_messages WHERE id = ?", (record_id,))


# -- Check Log --

def log_check(check_type: str, status: str = "success",
              error: str | None = None, user_id: int | None = None) -> None:
    """Log a check attempt."""
    with _connect() as conn:
        conn.execute(
            "INSERT INTO check_log (check_type, user_id, status, error_message) VALUES (?, ?, ?, ?)",
            (check_type, user_id, status, error),
        )
