"""Atomic JSON read/write helpers to prevent concurrent read corruption."""

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Union


def atomic_write_json(
    path: Union[str, Path],
    data: Any,
    indent: int = 2,
    ensure_ascii: bool = False,
) -> None:
    """Write JSON atomically using temp file + flush + fsync + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=ensure_ascii)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, str(target))
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def safe_read_json(
    path: Union[str, Path],
    default: Any = None,
    retries: int = 3,
    delay: float = 0.05,
) -> Any:
    """Read JSON with short retries to tolerate concurrent replacements."""
    target = Path(path)
    if not target.exists():
        return default
    last_err = None
    for attempt in range(max(1, retries)):
        try:
            with open(target, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(delay)
    if default is not None:
        return default
    raise last_err
