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
def isolated_auth_env(monkeypatch):
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", TEST_PASS.encode("utf-8"), bytes.fromhex(salt), 200000).hex()
    pw_hash = f"pbkdf2_sha256$200000${salt}${dk}"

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
    assert r_logout.headers.get("location") == "/login"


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
