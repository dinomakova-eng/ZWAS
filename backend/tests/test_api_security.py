import time

from fastapi.testclient import TestClient
from starlette.requests import Request

from app import identity, main
from app.sdi_integration import VerifiedSdiProfile


def test_cookie_login_mfa_roles_and_session_revocation(tmp_path, monkeypatch):
    directory = identity.IdentityStore(tmp_path / "users.sqlite3", database_url="")
    monkeypatch.setattr(main, "identity_store", directory)
    directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    client = TestClient(main.app, base_url="https://wind.example")

    assert client.get("/admin/users").status_code == 401
    assert client.get("/gis/grid-infrastructure").status_code == 401
    first = client.post("/auth/login", json={"ec_number": "farai", "password": "SecureAdmin@2026"})
    assert first.status_code == 200
    assert first.json()["mfa_setup_required"]
    assert "Secure" in first.headers["set-cookie"]
    assert "HttpOnly" in first.headers["set-cookie"]
    assert "SameSite=strict" in first.headers["set-cookie"]
    assert first.headers["strict-transport-security"] == "max-age=31536000"
    assert client.get("/admin/users").status_code == 401

    secret = first.json()["secret"]
    code = identity.totp(secret, int(time.time() // 30))
    assert client.post("/auth/mfa/confirm", json={"code": code}).status_code == 200
    assert client.get("/admin/users").status_code == 200
    grid = client.get("/gis/grid-infrastructure")
    assert grid.status_code == 200
    assert grid.headers["content-encoding"] == "gzip"
    assert int(grid.headers["content-length"]) < 4_500_000
    assert grid.json()["type"] == "FeatureCollection"
    denied = client.post("/admin/users", headers={"Origin": "https://attacker.example"}, json={
        "ec_number": "baduser", "name": "Bad User", "role": "user", "password": "ValidPassword@2026"})
    assert denied.status_code == 403

    created = client.post("/admin/users", json={
        "ec_number": "operator", "name": "Operator", "role": "user", "password": "GoodPassword@2026"})
    assert created.status_code == 200
    assert created.json()["role"] == "user"
    assert "password" not in created.json()
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/admin/users").status_code == 401

    viewer = TestClient(main.app, base_url="https://wind.example")
    assert viewer.post("/auth/login", json={"ec_number": "operator", "password": "GoodPassword@2026"}).status_code == 200
    assert viewer.get("/preferences").status_code == 200
    assert viewer.get("/admin/users").status_code == 403
    assert viewer.post("/live-wind/refresh").status_code == 403
    directory.set_active("operator", False, "farai")
    assert viewer.get("/preferences").status_code == 401


def test_nonlocal_http_redirects_to_https():
    client = TestClient(main.app, base_url="http://wind.example")
    response = client.get("/health", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == "https://wind.example/health"
    spoofed = client.get("/health", headers={"X-Forwarded-Proto": "https"}, follow_redirects=False)
    assert spoofed.status_code == 301
    host_spoof = Request({"type": "http", "scheme": "http", "server": ("localhost", 80),
                          "client": ("192.0.2.5", 1234), "headers": [(b"host", b"localhost")],
                          "path": "/health", "query_string": b""})
    assert main._local_request(host_spoof) is False


def test_admin_mfa_can_be_bypassed_only_during_local_testing(tmp_path, monkeypatch):
    directory = identity.IdentityStore(tmp_path / "users.sqlite3", database_url="")
    directory.bootstrap("farai", "Farai", "SecureAdmin@2026")
    monkeypatch.setattr(main, "identity_store", directory)
    monkeypatch.setenv("WIND_ADMIN_MFA_TEST_MODE", "true")
    monkeypatch.setattr(main, "_local_request", lambda request: True)
    client = TestClient(main.app, base_url="http://127.0.0.1:8000")
    response = client.post("/auth/login", headers={"Origin": "http://localhost:5173"},
                           json={"ec_number": "farai", "password": "SecureAdmin@2026"})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
    assert client.get("/admin/users").status_code == 200
    monkeypatch.delenv("WIND_ADMIN_MFA_TEST_MODE")
    assert client.get("/admin/users").status_code == 401
    required = client.post("/auth/login", json={"ec_number": "farai", "password": "SecureAdmin@2026"})
    assert required.json()["mfa_setup_required"] is True


def test_verified_sdi_provider_seam_syncs_access_and_logout(tmp_path, monkeypatch):
    directory = identity.IdentityStore(tmp_path / "users.sqlite3", database_url="")
    monkeypatch.setattr(main, "identity_store", directory)

    class VerifiedProvider:
        profile = VerifiedSdiProfile("sdi-id-42", "sdi-farai", "Farai", "admin", True, mfa_verified=True)

        def verify_request(self, request):
            return self.profile

        def logout(self, request, response):
            self.profile = None

    provider = VerifiedProvider()
    monkeypatch.setattr(main, "sdi_identity_provider", provider)
    client = TestClient(main.app, base_url="https://wind.example")
    first = client.get("/auth/me")
    assert first.status_code == 200
    account = first.json()["user"]
    assert account["auth_source"] == "sdi"
    assert account["external_username"] == "sdi-farai"
    assert client.get("/admin/users").status_code == 200
    assert client.post("/auth/login", json={"ec_number": account["ec_number"], "password": "anything"}).status_code == 401
    provider.profile = VerifiedSdiProfile("sdi-id-42", "sdi-farai", "Farai", "admin", True)
    assert client.get("/admin/users").status_code == 403
    provider.profile = VerifiedSdiProfile("sdi-id-42", "sdi-farai", "Farai", "user", True)
    assert client.get("/admin/users").status_code == 403
    assert client.post("/auth/change-password", json={"current_password": "anything", "new_password": "NewPassword@2026"}).status_code == 403
    provider.profile = VerifiedSdiProfile("sdi-id-42", "sdi-farai", "Farai", "user", False)
    assert client.get("/auth/me").status_code == 403
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").status_code == 401
