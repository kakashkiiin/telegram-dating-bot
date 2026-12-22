import sqlite3
from typing import Optional, List, Dict, Any

from config import DB_PATH


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            name TEXT,
            age INTEGER,
            gender TEXT,          -- 'male' or 'female'
            looking_for TEXT,     -- 'male' or 'female'
            phone TEXT,
            photo_file_id TEXT,
            bio TEXT,
            is_active INTEGER DEFAULT 0,  -- 1 when profile completed
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS likes (
            liker_id INTEGER NOT NULL,
            liked_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (liker_id, liked_id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS seen (
            viewer_id INTEGER NOT NULL,
            seen_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (viewer_id, seen_id)
        )
        """
    )
    conn.commit()
    conn.close()


def upsert_user(user_id: int, username: Optional[str]) -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO users (user_id, username) VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username,
            updated_at=CURRENT_TIMESTAMP
        """,
        (user_id, username),
    )
    conn.commit()
    conn.close()


def update_user(user_id: int, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "name",
        "age",
        "gender",
        "looking_for",
        "phone",
        "photo_file_id",
        "bio",
        "is_active",
        "username",
    }
    sets = []
    values = []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            values.append(v)
    if not sets:
        return
    sets.append("updated_at = CURRENT_TIMESTAMP")
    values.append(user_id)
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(f"UPDATE users SET {', '.join(sets)} WHERE user_id = ?", values)
    conn.commit()
    conn.close()


def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def is_profile_complete(user_id: int) -> bool:
    user = get_user(user_id)
    if not user:
        return False
    required = ["name", "age", "gender", "looking_for", "phone", "photo_file_id"]
    return all(user.get(k) not in (None, "", 0) for k in required)


def get_next_candidate(user_id: int) -> Optional[Dict[str, Any]]:
    """
    Return the next active profile matching the user's preference,
    excluding themselves and already seen profiles.
    """
    user = get_user(user_id)
    if not user or not user.get("gender") or not user.get("looking_for"):
        return None
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT u.* FROM users u
        WHERE u.is_active = 1
          AND u.user_id != ?
          AND u.gender = ?
          AND u.looking_for = ?
          AND u.user_id NOT IN (
              SELECT seen_id FROM seen WHERE viewer_id = ?
          )
        ORDER BY u.updated_at DESC
        LIMIT 1
        """,
        (user_id, user["looking_for"], user["gender"], user_id),
    )
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def mark_seen(viewer_id: int, seen_id: int) -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO seen (viewer_id, seen_id) VALUES (?, ?)",
        (viewer_id, seen_id),
    )
    conn.commit()
    conn.close()


def add_like(liker_id: int, liked_id: int) -> bool:
    """Returns True if this created a mutual match (the other already liked)."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO likes (liker_id, liked_id) VALUES (?, ?)",
        (liker_id, liked_id),
    )
    conn.commit()
    # Check mutual
    cur.execute(
        "SELECT 1 FROM likes WHERE liker_id = ? AND liked_id = ?",
        (liked_id, liker_id),
    )
    mutual = cur.fetchone() is not None
    conn.close()
    return mutual


def reset_seen(user_id: int) -> None:
    """Allow seeing profiles again (e.g. when pool exhausted)."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM seen WHERE viewer_id = ?", (user_id,))
    conn.commit()
    conn.close()
