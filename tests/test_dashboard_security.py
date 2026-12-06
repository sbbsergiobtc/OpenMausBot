import base64
import hashlib
import secrets
import time
import pytest
from fastapi.testclient import TestClient

import dashboard.backend as backend


TEST_USER = "tester"
TEST_PASS = "S3cur3-Test-Pass!"
EXTERNAL_CLIENT = ("203.0.113.10", 50000)


@pytest.fixture(autouse=True)
def isolated_auth_env(monkeypatch, tmp_path):
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", TEST_PASS.encode("utf-8"), bytes.fromhex(salt), 200000).hex()
    pw_hash = f"pbkdf2_sha256$200000${salt}${dk}"

    monkeypatch.setattr(backend, "BASE_DIR", tmp_path)
    monkeypatch.setenv("DASHBOARD_AUTH_USER", TEST_USER)
    monkeypatch.setenv("DASHBOARD_AUTH_PASS_HASH", pw_hash)
    monkeypatch.setenv("DASHBOARD_SESSION_SECRET", "unit-test-session-secret-0123456789")

    for store in (
        backend._IP_REQ_HIST,
        backend._IP_SCAN_STRIKES,
        backend._IP_BANNED_UNTIL,
        backend._IP_AUTH_FAILS,
    ):
        store.clear()

    yield

    for store in (
        backend._IP_REQ_HIST,
        backend._IP_SCAN_STRIKES,
        backend._IP_BANNED_UNTIL,
        backend._IP_AUTH_FAILS,
    ):
        store.clear()


def test_password_and_hmac_session_token_helpers(monkeypatch):
    assert backend._verify_password(TEST_PASS) is True
    assert backend._verify_password("wrong-pass") is False
    assert backend._verify_password("") is False

    token = backend._make_session_token(TEST_USER)
    assert backend._verify_session_token(token) == TEST_USER

    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'0' * len(parts[2])}"
    assert backend._verify_session_token(tampered) is None

    monkeypatch.setattr(backend.time, "time", lambda: time.time() + backend._SESSION_TTL_SEC + 60)
    assert backend._verify_session_token(token) is None


def test_unauthenticated_external_gates_and_scanner_blocks():
    client = TestClient(backend.app, client=EXTERNAL_CLIENT)

    r_api = client.get("/api/prop_firm_status")
    assert r_api.status_code == 401
    assert "Basic" in (r_api.headers.get("www-authenticate") or "")

    r_root = client.get("/", follow_redirects=False)
    assert r_root.status_code == 302
    assert r_root.headers.get("location") == "/login"

    for hidden in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(hidden).status_code == 404

    for probe in ("/wp-admin", "/.env", "/shell.php"):
        assert client.get(probe).status_code == 403

    assert client.get("/api/ping").status_code == 200


def test_basic_auth_and_cookie_login_logout_flow():
    client = TestClient(backend.app, client=EXTERNAL_CLIENT)
    b64 = base64.b64encode(f"{TEST_USER}:{TEST_PASS}".encode()).decode()

    r_basic = client.get("/api/kill_switch", headers={"Authorization": f"Basic {b64}"})
    assert r_basic.status_code == 200
    assert "active" in r_basic.json()
    assert r_basic.headers.get("x-content-type-options") == "nosniff"
    assert r_basic.headers.get("x-frame-options") == "DENY"

    r_login = client.post(
        "/login",
        data={"username": TEST_USER, "password": TEST_PASS},
        follow_redirects=False,
    )
    assert r_login.status_code == 302
    assert r_login.headers.get("location") == "/"
    assert backend._SESSION_COOKIE_NAME in r_login.cookies

    r_authed = client.get("/api/kill_switch")
    assert r_authed.status_code == 200

    r_logout = client.get("/logout", follow_redirects=False)
    assert r_logout.status_code == 302
    assert r_logout.headers.get("location", "").startswith("/login")


def test_bruteforce_lockout_after_five_failed_logins():
    client = TestClient(backend.app, client=EXTERNAL_CLIENT)

    for attempt in range(backend._AUTH_FAIL_MAX):
        resp = client.post(
            "/login",
            json={"username": TEST_USER, "password": f"wrong-{attempt}"},
        )
        if attempt < backend._AUTH_FAIL_MAX - 1:
            assert resp.status_code == 401
        else:
            assert resp.status_code == 429

    # Subsequent request from same external IP stays blocked with 429
    r_blocked = client.get("/api/ping")
    assert r_blocked.status_code == 429


def test_login_page_matches_institutional_theme():
    client = TestClient(backend.app, client=EXTERNAL_CLIENT)
    r = client.get("/login?logged_out=1")
    assert r.status_code == 200
    assert "ALGROK" in r.text
    assert "algrok_theme_v1" in r.text
    assert "PBKDF2-SHA256" in r.text
    assert "Sesi&oacute;n cerrada correctamente" in r.text


def test_account_settings_profile_and_validation(tmp_path):
    client = TestClient(backend.app, client=EXTERNAL_CLIENT)
    assert client.get("/api/account/settings").status_code == 401

    assert client.post("/login", json={"username": TEST_USER, "password": TEST_PASS}).status_code == 200
    s_res = client.get("/api/account/settings")
    assert s_res.status_code == 200
    s_data = s_res.json()
    assert s_data["username"] == TEST_USER
    assert s_data["security"]["docs_disabled"] is True

    # Bad username / email rejected
    assert client.post("/api/account/profile", json={"username": "x"}).status_code == 400
    assert client.post("/api/account/profile", json={"email": "not-an-email"}).status_code == 400
    assert client.post("/api/account/profile", json={"session_ttl_days": 99}).status_code == 400

    # Valid profile update persists atomically to isolated tmp_path and refreshes cookie
    up_res = client.post(
        "/api/account/profile",
        json={
            "display_name": "Sergio Quant",
            "username": "sergio_pro",
            "email": "sergio@algrokquant.io",
            "timezone": "UTC",
            "session_ttl_days": 14,
            "risk_alert_eod_dd_pct": 3.0,
            "default_desk_mode": "PROP_FIRM",
            "notify_telegram": False,
        },
    )
    assert up_res.status_code == 200
    assert up_res.json()["username"] == "sergio_pro"
    assert (tmp_path / "data/account_settings.json").exists()
    assert "DASHBOARD_AUTH_USER=sergio_pro" in (tmp_path / ".env").read_text(encoding="utf-8")

    # Updated cookie grants continued access and GET returns persisted fields
    after = client.get("/api/account/settings").json()
    assert after["username"] == "sergio_pro"
    assert after["email"] == "sergio@algrokquant.io"
    assert after["display_name"] == "Sergio Quant"
    assert after["session_ttl_days"] == 14
    assert after["risk_alert_eod_dd_pct"] == 3.0
    assert after["default_desk_mode"] == "PROP_FIRM"
    assert after["notify_telegram"] is False


def test_account_password_rotation_and_session_revoke():
    old_client = TestClient(backend.app, client=EXTERNAL_CLIENT)
    assert old_client.post("/login", json={"username": TEST_USER, "password": TEST_PASS}).status_code == 200
    old_cookie = old_client.cookies.get(backend._SESSION_COOKIE_NAME)

    active_client = TestClient(backend.app, client=EXTERNAL_CLIENT)
    assert active_client.post("/login", json={"username": TEST_USER, "password": TEST_PASS}).status_code == 200

    # Wrong current password -> 401; short password -> 400
    assert active_client.post(
        "/api/account/password",
        json={"current_password": "wrong", "new_password": "NewStrongPass!99", "confirm_password": "NewStrongPass!99"},
    ).status_code == 401
    assert active_client.post(
        "/api/account/password",
        json={"current_password": TEST_PASS, "new_password": "short", "confirm_password": "short"},
    ).status_code == 400

    # Valid password change rotates secret and invalidates old sessions
    ok_pw = active_client.post(
        "/api/account/password",
        json={"current_password": TEST_PASS, "new_password": "NewStrongPass!99", "confirm_password": "NewStrongPass!99"},
    )
    assert ok_pw.status_code == 200
    assert ok_pw.json()["last_password_change_utc"] is not None

    stale = TestClient(backend.app, client=EXTERNAL_CLIENT, cookies={backend._SESSION_COOKIE_NAME: old_cookie})
    assert stale.get("/api/account/settings").status_code == 401
    assert active_client.get("/api/account/settings").status_code == 200

    # New password works for fresh login; old password fails
    assert TestClient(backend.app, client=EXTERNAL_CLIENT).post(
        "/login", json={"username": TEST_USER, "password": TEST_PASS}
    ).status_code == 401
    assert TestClient(backend.app, client=EXTERNAL_CLIENT).post(
        "/login", json={"username": TEST_USER, "password": "NewStrongPass!99"}
    ).status_code == 200

    # Revoke other sessions & unblock IPs
    prev_tok = active_client.cookies.get(backend._SESSION_COOKIE_NAME)
    assert active_client.post("/api/account/sessions/revoke").status_code == 200
    assert active_client.get("/api/account/settings").status_code == 200
    stale2 = TestClient(backend.app, client=EXTERNAL_CLIENT, cookies={backend._SESSION_COOKIE_NAME: prev_tok})
    assert stale2.get("/api/account/settings").status_code == 401

    backend._IP_BANNED_UNTIL["198.51.100.22"] = time.time() + 300
    unb = active_client.post("/api/account/unblock-ips")
    assert unb.status_code == 200
    assert unb.json()["cleared"] == 1
    assert backend._IP_BANNED_UNTIL == {}
