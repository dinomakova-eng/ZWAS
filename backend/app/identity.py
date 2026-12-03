"""Persistent user directory, password verification, and revocable sessions."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import struct
import time
from threading import Lock
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from .sdi_integration import VerifiedSdiProfile

SESSION_SECONDS = 8 * 60 * 60
MFA_SETUP_SECONDS = 10 * 60
LOCK_SECONDS = 15 * 60
LOCAL_DB = Path(__file__).resolve().parents[1] / "data" / "users.sqlite3"
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS accounts (
      username TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
      phone TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '',
      position TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT 'ZESA',
      role TEXT NOT NULL CHECK(role IN ('admin','user')), password_hash TEXT NOT NULL,
      auth_source TEXT NOT NULL DEFAULT 'local', external_subject TEXT,
      external_username TEXT NOT NULL DEFAULT '',
      active INTEGER NOT NULL DEFAULT 1, mfa_secret TEXT, mfa_pending TEXT,
      last_totp_step INTEGER NOT NULL DEFAULT -1, created_at TEXT NOT NULL, last_login TEXT)""",
    """CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires_at TEXT NOT NULL,
      mfa_pending INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS login_limits (
      limiter_key TEXT PRIMARY KEY, failures INTEGER NOT NULL,
      blocked_until TEXT, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS identity_audit (
      event_id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
      target TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS password_history (
      username TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS live_snapshots (
      cache_key TEXT PRIMARY KEY, payload TEXT, next_refresh_at TIMESTAMPTZ)""",
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def validate_password(password: str, username: str = "") -> None:
    if (len(password) < 12 or len(password) > 128 or not re.search(r"[A-Z]", password)
            or not re.search(r"[a-z]", password) or not re.search(r"\d", password)
            or not re.search(r"[^A-Za-z0-9]", password)
            or (username and username.lower() in password.lower())):
        raise ValueError("Use 12–128 characters with uppercase, lowercase, a number, a symbol, and no username")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = Argon2id(salt=salt, length=32, iterations=2, lanes=1, memory_cost=19 * 1024).derive(password.encode())
    return "argon2id$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt, digest = encoded.split("$")
        if algorithm != "argon2id":
            return False
        actual = Argon2id(salt=base64.b64decode(salt), length=32, iterations=2, lanes=1, memory_cost=19 * 1024).derive(password.encode())
        return hmac.compare_digest(actual, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(32))


def totp(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret, casefold=True), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return str((struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1_000_000).zfill(6)


def matching_step(secret: str, code: str, previous: int = -1) -> int | None:
    if not re.fullmatch(r"\d{6}", code):
        return None
    current = int(time.time() // 30)
    for step in (current - 1, current, current + 1):
        if step > previous and hmac.compare_digest(totp(secret, step), code):
            return step
    return None


def totp_uri(username: str, secret: str) -> str:
    return f"otpauth://totp/{quote('ZETDC Wind:' + username)}?secret={secret}&issuer={quote('ZETDC Wind')}&digits=6&period=30"


class IdentityStore:
    def __init__(self, path: Path | None = None, database_url: str | None = None):
        self.path = path or Path(os.getenv("AUTH_DB_PATH", str(LOCAL_DB)))
        self.database_url = database_url if database_url is not None else os.getenv("DATABASE_URL", "")
        if os.getenv("VERCEL") and not self.database_url:
            raise RuntimeError("DATABASE_URL is required for durable accounts on Vercel")
        if self.database_url and not os.getenv("AUTH_ENCRYPTION_KEY"):
            raise RuntimeError("AUTH_ENCRYPTION_KEY is required with DATABASE_URL")
        self.ready = False
        self.init_lock = Lock()

    @contextmanager
    def db(self):
        if self.database_url:
            import psycopg
            from psycopg.rows import dict_row
            connection = psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5,
                                         sslmode="verify-full",
                                         options="-c statement_timeout=10000 -c lock_timeout=5000")
        else:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            connection.row_factory = sqlite3.Row
            os.chmod(self.path, 0o600)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def execute(self, db, sql: str, params: tuple = ()):
        return db.execute(sql.replace("?", "%s") if self.database_url else sql, params)

    def init(self):
        if self.ready:
            return
        with self.init_lock:
            if self.ready:
                return
            with self.db() as db:
                for statement in SCHEMA:
                    self.execute(db, statement)
                # Upgrade account databases created before SDI profile support.
                if self.database_url:
                    self.execute(db, "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS auth_source TEXT NOT NULL DEFAULT 'local'")
                    self.execute(db, "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS external_subject TEXT")
                    self.execute(db, "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS external_username TEXT NOT NULL DEFAULT ''")
                else:
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(accounts)")}
                    for column, definition in (
                        ("auth_source", "TEXT NOT NULL DEFAULT 'local'"),
                        ("external_subject", "TEXT"),
                        ("external_username", "TEXT NOT NULL DEFAULT ''"),
                    ):
                        if column not in columns:
                            db.execute(f"ALTER TABLE accounts ADD COLUMN {column} {definition}")
                self.execute(db, "CREATE UNIQUE INDEX IF NOT EXISTS sdi_subject_unique ON accounts(external_subject) WHERE auth_source='sdi'")
            self.ready = True

    def cipher(self) -> Fernet:
        configured = os.getenv("AUTH_ENCRYPTION_KEY", "")
        if configured:
            return Fernet(configured.encode())
        if self.database_url or os.getenv("VERCEL"):
            raise RuntimeError("AUTH_ENCRYPTION_KEY is required for admin MFA")
        key_path = self.path.with_suffix(".key")
        if not key_path.exists():
            try:
                descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(Fernet.generate_key())
        return Fernet(key_path.read_bytes())

    def audit(self, db, actor: str, action: str, target: str) -> None:
        self.execute(db, "INSERT INTO identity_audit VALUES (?,?,?,?,?)",
                     (secrets.token_hex(16), actor, action, target, now().isoformat()))

    @staticmethod
    def public(row) -> dict:
        return {"ec_number": row["username"], "name": row["name"], "email": row["email"],
                "phone": row["phone"], "department": row["department"], "position": row["position"],
                "company": row["company"], "role": row["role"],
                "status": "Active" if row["active"] else "Disabled",
                "last_login": row["last_login"] or "Never", "created_date": row["created_at"][:10],
                "mfa_enabled": bool(row["mfa_secret"]), "auth_source": row["auth_source"],
                "external_username": row["external_username"]}

    def bootstrap(self, username: str, name: str, password: str) -> bool:
        self.init()
        username = username.strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{2,64}", username) or username.startswith("sdi.") or not name.strip():
            raise ValueError("A valid username and name are required")
        validate_password(password, username)
        with self.db() as db:
            if self.execute(db, "SELECT 1 FROM accounts LIMIT 1").fetchone():
                return False
            encoded = hash_password(password)
            self.execute(db, "INSERT INTO accounts (username,name,role,password_hash,created_at) VALUES (?,?,?,?,?)",
                         (username, name.strip(), "admin", encoded, now().isoformat()))
            self.execute(db, "INSERT INTO password_history VALUES (?,?,?)", (username, encoded, now().isoformat()))
            self.audit(db, username, "bootstrap_admin", username)
        return True

    def create(self, data: dict, actor: str) -> dict:
        self.init()
        username = str(data.get("ec_number", "")).strip().lower()
        name = str(data.get("name", "")).strip()
        if not re.fullmatch(r"[a-z0-9._-]{2,64}", username) or username.startswith("sdi.") or not name or len(name) > 120:
            raise ValueError("A valid username and name are required")
        if data.get("role") not in ("admin", "user"):
            raise ValueError("Role must be admin or user")
        validate_password(data.get("password", ""), username)
        fields = [str(data.get(key, "")).strip()[:200] for key in ("email", "phone", "department", "position", "company")]
        with self.db() as db:
            if self.execute(db, "SELECT 1 FROM accounts WHERE username=?", (username,)).fetchone():
                raise ValueError("Username already exists")
            encoded = hash_password(data["password"])
            self.execute(db, """INSERT INTO accounts
                (username,name,email,phone,department,position,company,role,password_hash,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (username, name, *fields[:4], fields[4] or "ZESA", data["role"],
                 encoded, now().isoformat()))
            self.execute(db, "INSERT INTO password_history VALUES (?,?,?)", (username, encoded, now().isoformat()))
            self.audit(db, actor, "create_user", username)
            return self.public(self.execute(db, "SELECT * FROM accounts WHERE username=?", (username,)).fetchone())

    def list_users(self) -> list[dict]:
        self.init()
        with self.db() as db:
            return [self.public(row) for row in self.execute(db, "SELECT * FROM accounts ORDER BY created_at, username").fetchall()]

    def session_user(self, username: str) -> dict | None:
        self.init()
        with self.db() as db:
            row = self.execute(db, "SELECT * FROM accounts WHERE username=? AND active=1", (username,)).fetchone()
            return self.public(row) if row else None

    def onboard_sdi_profile(self, profile: VerifiedSdiProfile) -> dict:
        """Mirror only a profile returned by a trusted, server-side SDI adapter."""
        if not isinstance(profile, VerifiedSdiProfile):
            raise TypeError("A server-verified SDI profile is required")
        self.init()
        username = "sdi." + hashlib.sha256(profile.subject.encode()).hexdigest()[:32]
        with self.db() as db:
            existing = self.execute(db, "SELECT * FROM accounts WHERE username=?", (username,)).fetchone()
            if existing and (existing["auth_source"] != "sdi" or existing["external_subject"] != profile.subject):
                raise ValueError("SDI subject conflicts with an existing account")
            if existing:
                changed_access = existing["role"] != profile.role or bool(existing["active"]) != profile.active
                changed_profile = (existing["name"] != profile.name.strip()
                                   or existing["email"] != profile.email.strip()
                                   or existing["external_username"] != profile.username.strip())
                if changed_access or changed_profile:
                    self.execute(db, """UPDATE accounts SET name=?,email=?,role=?,active=?,external_username=?
                        WHERE username=?""", (profile.name.strip(), profile.email.strip(), profile.role,
                                               int(profile.active), profile.username.strip(), username))
                    if changed_access:
                        self.execute(db, "DELETE FROM sessions WHERE username=?", (username,))
                    self.audit(db, "sdi", "sync_access" if changed_access else "sync_profile", username)
            else:
                self.execute(db, """INSERT INTO accounts
                    (username,name,email,role,password_hash,auth_source,external_subject,external_username,active,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (username, profile.name.strip(), profile.email.strip(), profile.role,
                     hash_password(secrets.token_urlsafe(48)), "sdi", profile.subject,
                     profile.username.strip(), int(profile.active), now().isoformat()))
                self.audit(db, "sdi", "onboard_user", username)
            return self.public(self.execute(db, "SELECT * FROM accounts WHERE username=?", (username,)).fetchone())

    def set_active(self, username: str, active: bool, actor: str) -> dict:
        self.init()
        username = username.lower()
        if username == actor:
            raise ValueError("You cannot disable your own account")
        with self.db() as db:
            target = self.execute(db, "SELECT role,auth_source FROM accounts WHERE username=?", (username,)).fetchone()
            if not target:
                raise KeyError(username)
            if target["auth_source"] != "local":
                raise ValueError("SDI accounts are managed by SDI")
            if target["role"] == "admin":
                raise ValueError("Administrator accounts cannot be disabled by another administrator")
            self.execute(db, "UPDATE accounts SET active=? WHERE username=?", (int(active), username))
            if not active:
                self.execute(db, "DELETE FROM sessions WHERE username=?", (username,))
            self.audit(db, actor, "enable_user" if active else "disable_user", username)
            return self.public(self.execute(db, "SELECT * FROM accounts WHERE username=?", (username,)).fetchone())

    def limited(self, db, key: str) -> bool:
        row = self.execute(db, "SELECT blocked_until FROM login_limits WHERE limiter_key=?", (key,)).fetchone()
        return bool(row and row["blocked_until"] and datetime.fromisoformat(row["blocked_until"]) > now())

    def failure(self, db, key: str, threshold: int) -> None:
        current = now()
        row = self.execute(db, "SELECT * FROM login_limits WHERE limiter_key=?", (key,)).fetchone()
        count = 1 if not row or datetime.fromisoformat(row["updated_at"]) < current - timedelta(seconds=LOCK_SECONDS) else row["failures"] + 1
        blocked = (current + timedelta(seconds=LOCK_SECONDS)).isoformat() if count >= threshold else None
        self.execute(db, """INSERT INTO login_limits VALUES (?,?,?,?) ON CONFLICT(limiter_key)
            DO UPDATE SET failures=excluded.failures, blocked_until=excluded.blocked_until,
            updated_at=excluded.updated_at""", (key, count, blocked, current.isoformat()))

    def authenticate(self, username: str, password: str, ip: str, otp: str = "", *, bypass_admin_mfa: bool = False) -> tuple[dict, str, str | None] | None:
        self.init()
        username = username.strip().lower()
        ip_key, user_key = "ip:" + ip[:80], "user:" + username[:64]
        with self.db() as db:
            if self.limited(db, ip_key) or self.limited(db, user_key):
                return None
            row = self.execute(db, "SELECT * FROM accounts WHERE username=? AND auth_source='local'", (username,)).fetchone()
            verified = verify_password(password, row["password_hash"] if row else dummy_hash())
            if not row or not row["active"] or not verified:
                self.failure(db, ip_key, 20)
                self.failure(db, user_key, 5)
                return None
            pending_secret = None
            pending = row["role"] == "admin" and not bypass_admin_mfa and not row["mfa_secret"]
            if pending:
                pending_secret = self.cipher().decrypt(row["mfa_pending"].encode()).decode() if row["mfa_pending"] else base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
                if not row["mfa_pending"]:
                    self.execute(db, "UPDATE accounts SET mfa_pending=? WHERE username=?",
                                 (self.cipher().encrypt(pending_secret.encode()).decode(), username))
            elif row["role"] == "admin" and not bypass_admin_mfa:
                secret = self.cipher().decrypt(row["mfa_secret"].encode()).decode()
                step = matching_step(secret, otp, row["last_totp_step"])
                if step is None:
                    self.failure(db, ip_key, 20)
                    self.failure(db, user_key, 5)
                    return None
                self.execute(db, "UPDATE accounts SET last_totp_step=? WHERE username=?", (step, username))
            self.execute(db, "DELETE FROM login_limits WHERE limiter_key IN (?,?)", (ip_key, user_key))
            self.execute(db, "DELETE FROM sessions WHERE username=?", (username,))
            token = secrets.token_urlsafe(48)
            self.execute(db, "INSERT INTO sessions VALUES (?,?,?,?)",
                         (hashlib.sha256(token.encode()).hexdigest(), username,
                          (now() + timedelta(seconds=MFA_SETUP_SECONDS if pending else SESSION_SECONDS)).isoformat(),
                          2 if row["role"] == "admin" and bypass_admin_mfa else int(pending)))
            if not pending:
                self.execute(db, "UPDATE accounts SET last_login=? WHERE username=?", (now().isoformat(), username))
            self.audit(db, username, "mfa_enrolment" if pending else "test_mfa_bypass" if bypass_admin_mfa and row["role"] == "admin" else "login", username)
            return self.public(row), token, pending_secret

    def session(self, token: str, allow_pending: bool = False, allow_test_bypass: bool = False) -> dict | None:
        self.init()
        if not token or len(token) > 256:
            return None
        with self.db() as db:
            row = self.execute(db, """SELECT a.*, s.mfa_pending AS session_pending, s.expires_at FROM sessions s
                JOIN accounts a ON a.username=s.username WHERE s.token_hash=?""",
                (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            if (not row or not row["active"] or datetime.fromisoformat(row["expires_at"]) <= now()
                    or (row["session_pending"] == 1 and not allow_pending)
                    or (row["session_pending"] == 2 and not allow_test_bypass)):
                return None
            return self.public(row)

    def pending_secret(self, token: str) -> str | None:
        identity = self.session(token, allow_pending=True)
        if not identity:
            return None
        with self.db() as db:
            row = self.execute(db, "SELECT mfa_pending FROM accounts WHERE username=?", (identity["ec_number"],)).fetchone()
            return self.cipher().decrypt(row["mfa_pending"].encode()).decode() if row and row["mfa_pending"] else None

    def confirm_mfa(self, token: str, code: str, ip: str = "unknown") -> tuple[dict, str] | None:
        identity = self.session(token, allow_pending=True)
        secret = self.pending_secret(token) if identity and identity["role"] == "admin" else None
        if not secret:
            return None
        username = identity["ec_number"]
        ip_key, user_key = "mfa-ip:" + ip[:80], "mfa-user:" + username
        with self.db() as db:
            if self.limited(db, ip_key) or self.limited(db, user_key):
                return None
            step = matching_step(secret, code)
            if step is None:
                self.failure(db, ip_key, 20)
                self.failure(db, user_key, 5)
                return None
            self.execute(db, "DELETE FROM login_limits WHERE limiter_key IN (?,?)", (ip_key, user_key))
            self.execute(db, "UPDATE accounts SET mfa_secret=mfa_pending, mfa_pending=NULL, last_totp_step=?, last_login=? WHERE username=?",
                         (step, now().isoformat(), username))
            self.execute(db, "DELETE FROM sessions WHERE username=?", (username,))
            new_token = secrets.token_urlsafe(48)
            self.execute(db, "INSERT INTO sessions VALUES (?,?,?,0)",
                         (hashlib.sha256(new_token.encode()).hexdigest(), username,
                          (now() + timedelta(seconds=SESSION_SECONDS)).isoformat()))
            self.audit(db, username, "mfa_enabled", username)
        return identity, new_token

    def logout(self, token: str) -> None:
        self.init()
        with self.db() as db:
            self.execute(db, "DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    def change_password(self, username: str, current_password: str, new_password: str, token: str) -> None:
        self.init()
        validate_password(new_password, username)
        with self.db() as db:
            row = self.execute(db, "SELECT password_hash FROM accounts WHERE username=? AND auth_source='local'", (username,)).fetchone()
            if not row or not verify_password(current_password, row["password_hash"]):
                raise ValueError("Current password is incorrect")
            recent = self.execute(db, "SELECT password_hash FROM password_history WHERE username=? ORDER BY created_at DESC LIMIT 5", (username,)).fetchall()
            if verify_password(new_password, row["password_hash"]) or any(verify_password(new_password, previous["password_hash"]) for previous in recent):
                raise ValueError("Choose a password you have not used recently")
            encoded = hash_password(new_password)
            self.execute(db, "UPDATE accounts SET password_hash=? WHERE username=?", (encoded, username))
            self.execute(db, "INSERT INTO password_history VALUES (?,?,?)", (username, encoded, now().isoformat()))
            self.execute(db, "DELETE FROM sessions WHERE username=? AND token_hash<>?",
                         (username, hashlib.sha256(token.encode()).hexdigest()))
            self.audit(db, username, "change_password", username)
