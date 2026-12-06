import json
import pytest
from jev.json_io import atomic_write_json, safe_read_json


def test_atomic_write_and_read_roundtrip(tmp_path):
    target = tmp_path / "nested" / "state.json"
    payload = {"equity": 1000.0, "label": "EOD Drawdown OK \u2713", "items": [1, 2, 3]}

    atomic_write_json(target, payload)

    assert target.exists()
    leftovers = list(target.parent.glob(".tmp_*.json"))
    assert leftovers == []
    assert safe_read_json(target) == payload


def test_atomic_write_failure_preserves_prior_file_and_cleans_temp(tmp_path):
    target = tmp_path / "state.json"
    initial = {"ok": True}
    atomic_write_json(target, initial)

    with pytest.raises(TypeError):
        atomic_write_json(target, {"bad": object()})

    assert safe_read_json(target) == initial
    assert list(tmp_path.glob(".tmp_*.json")) == []


def test_safe_read_json_missing_and_corrupt(tmp_path):
    missing = tmp_path / "does_not_exist.json"
    assert safe_read_json(missing, default={"empty": True}) == {"empty": True}
    assert safe_read_json(missing, default=None) is None

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    assert safe_read_json(corrupt, default={"fallback": 1}) == {"fallback": 1}

    with pytest.raises(json.JSONDecodeError):
        safe_read_json(corrupt, default=None, retries=1, delay=0.0)
