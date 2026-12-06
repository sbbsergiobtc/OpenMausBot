from unittest.mock import MagicMock
import requests

from execution.mt5_client import MT5Client


def test_get_rates_calls_expected_endpoint(monkeypatch):
    captured = {}

    def fake_get(url, params=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "ok", "bars": [{"t": 1, "o": 1, "h": 2, "l": 1, "c": 2}]}
        return resp

    monkeypatch.setattr("execution.mt5_client.requests.get", fake_get)
    client = MT5Client(base_url="http://127.0.0.1:8001/")
    data = client.get_rates("EURUSD", timeframe="1h", count=50)

    assert captured["url"] == "http://127.0.0.1:8001/rates"
    assert captured["params"] == {"symbol": "EURUSD", "timeframe": "1h", "count": 50}
    assert data["status"] == "ok"


def test_is_healthy_primary_and_accounts_summary_fallback(monkeypatch):
    def fake_get_ok(url, params=None, timeout=None):
        resp = MagicMock()
        if url.endswith("/health"):
            resp.status_code = 200
            resp.json.return_value = {"status": "ok"}
        else:
            resp.status_code = 500
        return resp

    monkeypatch.setattr("execution.mt5_client.requests.get", fake_get_ok)
    assert MT5Client().is_healthy() is True

    def fake_get_fallback(url, params=None, timeout=None):
        resp = MagicMock()
        if url.endswith("/health"):
            resp.status_code = 503
            resp.json.return_value = {"status": "degraded"}
        elif url.endswith("/accounts_summary"):
            resp.status_code = 200
            resp.json.return_value = {"capital_propio": {"login": 53138338}}
        return resp

    monkeypatch.setattr("execution.mt5_client.requests.get", fake_get_fallback)
    assert MT5Client().is_healthy() is True

    def fake_get_down(url, params=None, timeout=None):
        raise requests.exceptions.ConnectionError("refused")

    monkeypatch.setattr("execution.mt5_client.requests.get", fake_get_down)
    monkeypatch.setattr("execution.mt5_client.time.sleep", lambda *_: None)
    assert MT5Client().is_healthy() is False


def test_get_with_retry_recovers_after_single_connection_error(monkeypatch):
    attempts = {"n": 0}

    def fake_get(url, params=None, timeout=None):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise requests.exceptions.ConnectionError("transient")
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "ok"}
        return resp

    monkeypatch.setattr("execution.mt5_client.requests.get", fake_get)
    monkeypatch.setattr("execution.mt5_client.time.sleep", lambda *_: None)

    client = MT5Client()
    res = client.get_health()
    assert res == {"status": "ok"}
    assert attempts["n"] == 2


def test_open_order_and_close_position_payloads(monkeypatch):
    posts = []

    def fake_post(url, json=None, timeout=None):
        posts.append((url, json))
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "ok", "order": 12345}
        return resp

    monkeypatch.setattr("execution.mt5_client.requests.post", fake_post)
    client = MT5Client()

    client.open_order(
        symbol="USTEC",
        order_type="buy",
        volume=0.1,
        sl=26000.0,
        tp=27000.0,
        magic=9999,
        account="53149480",
    )
    client.close_position(ticket=12345, volume=0.1, account="53149480")

    assert posts[0][0] == "http://127.0.0.1:8001/order"
    assert posts[0][1]["type"] == "BUY"
    assert posts[0][1]["volume"] == 0.1
    assert posts[0][1]["sl"] == 26000.0
    assert posts[0][1]["tp"] == 27000.0
    assert posts[0][1]["magic"] == 9999
    assert posts[0][1]["account"] == "53149480"

    assert posts[1][0] == "http://127.0.0.1:8001/close"
    assert posts[1][1] == {"ticket": 12345, "volume": 0.1, "account": "53149480"}
