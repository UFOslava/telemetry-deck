from datetime import datetime, timezone
import json
import os
import tempfile
import threading
import time

from app.config import settings

_lock = threading.Lock()


def _utc_day(now: float | None = None) -> str:
    ts = time.time() if now is None else now
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _usage_path() -> str:
    return os.path.abspath(settings.HERE_USAGE_FILE)


def _fresh_state(day: str, blocked_until: float = 0.0) -> dict:
    return {"date": day, "count": 0, "blocked_until": blocked_until, "last_status": None}


def _parse_int(value, default=0):
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _load_unlocked(now: float) -> dict:
    day = _utc_day(now)
    path = _usage_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return _fresh_state(day)
    if not isinstance(data, dict):
        return _fresh_state(day)

    try:
        blocked_until = float(data.get("blocked_until") or 0.0)
    except (ValueError, TypeError):
        blocked_until = 0.0

    last_status = data.get("last_status")
    if last_status is not None and not isinstance(last_status, bool):
        try:
            last_status = int(last_status)
        except (ValueError, TypeError):
            last_status = None
    else:
        last_status = None

    if data.get("date") != day:
        return _fresh_state(day, blocked_until=blocked_until if blocked_until > now else 0.0)

    return {
        "date": day,
        "count": max(0, _parse_int(data.get("count", 0))),
        "blocked_until": blocked_until,
        "last_status": last_status,
    }


def _save_unlocked(state: dict) -> None:
    path = _usage_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent or ".",
            prefix=".here_usage_", suffix=".tmp", delete=False,
        ) as tmp:
            tmp_path = tmp.name
            json.dump(state, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _build_snapshot(state: dict) -> dict:
    cap = settings.HERE_DAILY_CAP
    count = state["count"]
    return {
        "date": state["date"],
        "count": count,
        "daily_cap": cap,
        "remaining": max(0, cap - count),
        "low": count >= cap * settings.HERE_BUDGET_LOW_PCT,
        "blocked_until": state["blocked_until"],
        "last_status": state["last_status"],
    }


def snapshot() -> dict:
    with _lock:
        return _build_snapshot(_load_unlocked(time.time()))


def record_request(status_code: int | None = None) -> dict:
    with _lock:
        now = time.time()
        state = _load_unlocked(now)
        state["count"] += 1
        state["last_status"] = status_code
        _save_unlocked(state)
        return _build_snapshot(state)


def set_blocked(seconds: float) -> dict:
    with _lock:
        now = time.time()
        state = _load_unlocked(now)
        state["blocked_until"] = now + float(seconds)
        _save_unlocked(state)
        return _build_snapshot(state)
