"""
AstraQuant – User & credentials database (SQLite)
Stores users, hashed passwords, and encrypted broker credentials.
"""
from __future__ import annotations
import sqlite3, os, json
from pathlib import Path
import bcrypt
from cryptography.fernet import Fernet

DB_PATH = Path(__file__).parents[2] / "data" / "users.db"
_KEY_PATH = Path(__file__).parents[2] / "data" / ".fernet.key"


def _fernet() -> Fernet:
    """Load or create the encryption key used to store broker secrets."""
    _KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _KEY_PATH.exists():
        key = _KEY_PATH.read_bytes()
    else:
        key = Fernet.generate_key()
        _KEY_PATH.write_bytes(key)
        os.chmod(_KEY_PATH, 0o600)
    return Fernet(key)


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist."""
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                email       TEXT UNIQUE NOT NULL,
                name        TEXT NOT NULL,
                password    BLOB NOT NULL,
                created_at  TEXT DEFAULT (datetime('now')),
                is_active   INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS broker_creds (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL REFERENCES users(id),
                broker      TEXT NOT NULL,
                creds_enc   BLOB NOT NULL,
                created_at  TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, broker)
            );

            CREATE TABLE IF NOT EXISTS user_settings (
                user_id         INTEGER PRIMARY KEY REFERENCES users(id),
                profit_target   REAL DEFAULT 0.12,
                stop_loss       REAL DEFAULT 0.07,
                check_interval  INTEGER DEFAULT 30,
                telegram_token  TEXT DEFAULT '',
                telegram_chat   TEXT DEFAULT '',
                paper_trading   INTEGER DEFAULT 1
            );
        """)


# ── User management ───────────────────────────────────────────────────────────

def create_user(email: str, name: str, password: str) -> int | None:
    """Create user, return user_id or None if email already taken."""
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt())
    try:
        with get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO users (email, name, password) VALUES (?, ?, ?)",
                (email.lower().strip(), name.strip(), hashed),
            )
            uid = cur.lastrowid
            conn.execute(
                "INSERT INTO user_settings (user_id) VALUES (?)", (uid,)
            )
            return uid
    except sqlite3.IntegrityError:
        return None


def authenticate(email: str, password: str) -> dict | None:
    """Return user dict if credentials valid, else None."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email=? AND is_active=1",
            (email.lower().strip(),)
        ).fetchone()
    if row and bcrypt.checkpw(password.encode(), row["password"]):
        return dict(row)
    return None


def get_user(user_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


# ── Broker credentials ────────────────────────────────────────────────────────

def save_broker_creds(user_id: int, broker: str, creds: dict):
    """Encrypt and store broker credentials for a user."""
    f = _fernet()
    encrypted = f.encrypt(json.dumps(creds).encode())
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO broker_creds (user_id, broker, creds_enc)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id, broker) DO UPDATE SET creds_enc=excluded.creds_enc""",
            (user_id, broker, encrypted),
        )


def load_broker_creds(user_id: int, broker: str) -> dict | None:
    """Decrypt and return broker credentials, or None."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT creds_enc FROM broker_creds WHERE user_id=? AND broker=?",
            (user_id, broker),
        ).fetchone()
    if not row:
        return None
    f = _fernet()
    return json.loads(f.decrypt(row["creds_enc"]).decode())


def list_connected_brokers(user_id: int) -> list[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT broker FROM broker_creds WHERE user_id=?", (user_id,)
        ).fetchall()
    return [r["broker"] for r in rows]


def delete_broker_creds(user_id: int, broker: str):
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM broker_creds WHERE user_id=? AND broker=?", (user_id, broker)
        )


# ── User settings ─────────────────────────────────────────────────────────────

def get_settings(user_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM user_settings WHERE user_id=?", (user_id,)
        ).fetchone()
    return dict(row) if row else {}


def save_settings(user_id: int, **kwargs):
    allowed = {"profit_target", "stop_loss", "check_interval",
                "telegram_token", "telegram_chat", "paper_trading"}
    fields = {k: v for k, v in kwargs.items() if k in allowed}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE user_settings SET {sets} WHERE user_id=?",
            (*fields.values(), user_id),
        )


# Initialise on import
init_db()
