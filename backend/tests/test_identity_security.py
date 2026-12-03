from pathlib import Path
import sqlite3

import pytest

from app import identity
from app.sdi_integration import VerifiedSdiProfile


def store(tmp_path: Path) -> identity.IdentityStore:
    return identity.IdentityStore(tmp_path / "users.sqlite3", database_url="")


def test_admin_enrolment_requires_mfa_and_sessions_are_revocable(tmp_path, monkeypatch):
    fixed = 1_800_000_000
    monkeypatch.setattr(identity.time, "time", lambda: fixed)
    directory = store(tmp_path)
    assert directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    assert not directory.bootstrap("other", "Other", "DifferentPass@2026")
    account, pending_token, secret = directory.authenticate("farai", "SecureAdmin@2026", "127.0.0.1")
    assert account["role"] == "admin"
    assert secret
    assert directory.session(pending_token) is None
    assert directory.confirm_mfa(pending_token, "000000") is None
    completed = directory.confirm_mfa(pending_token, identity.totp(secret, fixed // 30))
    assert completed
    _, token = completed
    assert directory.session(pending_token) is None
    assert directory.session(token)["ec_number"] == "farai"
    assert directory.authenticate("farai", "SecureAdmin@2026", "127.0.0.1", identity.totp(secret, fixed // 30)) is None
    monkeypatch.setattr(identity.time, "time", lambda: fixed + 30)
    new_session = directory.authenticate("farai", "SecureAdmin@2026", "127.0.0.1", identity.totp(secret, (fixed + 30) // 30))
    assert new_session
    assert directory.session(token) is None
    directory.logout(new_session[1])
    assert directory.session(new_session[1]) is None


def test_mfa_enrolment_attempts_are_limited_across_logins(tmp_path, monkeypatch):
    fixed = 1_800_000_000
    monkeypatch.setattr(identity.time, "time", lambda: fixed)
    directory = store(tmp_path)
    directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    _, pending_token, secret = directory.authenticate("farai", "SecureAdmin@2026", "10.0.0.4")
    valid_code = identity.totp(secret, fixed // 30)
    wrong_code = "000000" if valid_code != "000000" else "999999"
    for _ in range(5):
        assert directory.confirm_mfa(pending_token, wrong_code, "10.0.0.4") is None
    assert directory.confirm_mfa(pending_token, valid_code, "10.0.0.4") is None
    _, next_token, _ = directory.authenticate("farai", "SecureAdmin@2026", "10.0.0.4")
    assert directory.confirm_mfa(next_token, valid_code, "10.0.0.4") is None
    future = identity.now() + identity.timedelta(minutes=16)
    monkeypatch.setattr(identity, "now", lambda: future)
    assert directory.session(next_token, allow_pending=True) is None
    _, fresh_token, _ = directory.authenticate("farai", "SecureAdmin@2026", "10.0.0.4")
    assert directory.confirm_mfa(fresh_token, valid_code, "10.0.0.4") is not None


def test_user_access_password_policy_and_disable(tmp_path):
    directory = store(tmp_path)
    directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    with pytest.raises(ValueError):
        directory.create({"ec_number": "operator", "name": "Operator", "role": "user", "password": "12345678"}, "farai")
    created = directory.create({"ec_number": "operator", "name": "Operator", "role": "user", "password": "GoodPassword@2026"}, "farai")
    assert created["role"] == "user"
    assert "password" not in created
    account, token, secret = directory.authenticate("operator", "GoodPassword@2026", "10.0.0.2")
    assert account["ec_number"] == "operator" and secret is None
    with pytest.raises(ValueError):
        directory.change_password("operator", "wrong", "BetterPassword@2026", token)
    directory.change_password("operator", "GoodPassword@2026", "BetterPassword@2026", token)
    with pytest.raises(ValueError):
        directory.change_password("operator", "BetterPassword@2026", "GoodPassword@2026", token)
    directory.set_active("operator", False, "farai")
    assert directory.session(token) is None
    assert directory.authenticate("operator", "BetterPassword@2026", "10.0.0.2") is None
    assert store(tmp_path).list_users()[1]["status"] == "Disabled"
    with pytest.raises(ValueError):
        directory.set_active("farai", False, "other-admin")


def test_failed_login_is_temporary_and_does_not_reveal_account(tmp_path, monkeypatch):
    directory = store(tmp_path)
    directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    for _ in range(5):
        assert directory.authenticate("farai", "incorrect", "10.0.0.3") is None
    assert directory.authenticate("farai", "SecureAdmin@2026", "10.0.0.3") is None
    future = identity.now() + identity.timedelta(minutes=16)
    monkeypatch.setattr(identity, "now", lambda: future)
    assert directory.authenticate("farai", "SecureAdmin@2026", "10.0.0.3") is not None


def test_verified_sdi_profile_is_onboarded_and_cannot_use_local_password(tmp_path):
    directory = store(tmp_path)
    profile = VerifiedSdiProfile("sdi-stable-123", "farai.sdi", "Farai SDI", "admin", True)
    created = directory.onboard_sdi_profile(profile)
    assert created["auth_source"] == "sdi"
    assert created["external_username"] == "farai.sdi"
    assert created["role"] == "admin"
    assert directory.authenticate(created["ec_number"], "anything", "127.0.0.1") is None
    with pytest.raises(ValueError, match="managed by SDI"):
        directory.set_active(created["ec_number"], False, "local-admin")
    with pytest.raises(ValueError, match="Current password"):
        directory.change_password(created["ec_number"], "anything", "SecureChanged@2026", "unused")
    downgraded = directory.onboard_sdi_profile(VerifiedSdiProfile("sdi-stable-123", "renamed.sdi", "Renamed", "user", True))
    assert downgraded["ec_number"] == created["ec_number"]
    assert downgraded["role"] == "user"
    assert downgraded["external_username"] == "renamed.sdi"
    assert directory.onboard_sdi_profile(VerifiedSdiProfile("sdi-stable-123", "renamed.sdi", "Renamed", "user", False))["status"] == "Disabled"
    with pytest.raises(ValueError):
        directory.create({"ec_number": created["ec_number"], "name": "Impostor", "role": "user", "password": "ValidPassword@2026"}, "local-admin")


def test_existing_local_account_database_is_upgraded_without_losing_users(tmp_path):
    path = tmp_path / "users.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE accounts (
            username TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '',
            position TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT 'ZESA',
            role TEXT NOT NULL, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            mfa_secret TEXT, mfa_pending TEXT, last_totp_step INTEGER NOT NULL DEFAULT -1,
            created_at TEXT NOT NULL, last_login TEXT)""")
        db.execute("INSERT INTO accounts (username,name,role,password_hash,created_at) VALUES (?,?,?,?,?)",
                   ("farai", "Farai", "admin", identity.hash_password("SecureAdmin@2026"), identity.now().isoformat()))
    directory = store(tmp_path)
    users = directory.list_users()
    assert len(users) == 1
    assert users[0]["ec_number"] == "farai"
    assert users[0]["auth_source"] == "local"
    assert directory.authenticate("farai", "SecureAdmin@2026", "127.0.0.1") is not None
