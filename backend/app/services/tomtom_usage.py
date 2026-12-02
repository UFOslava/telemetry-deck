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
    return os.path.abspath(settings.TOMTOM_USAGE_FILE)


def _fresh_state(day: str, blocked_until: float = 0.0) -> dict:
    return {
        "date": day,
        "count": 0,
        "blocked_until": blocked_until,
        "last_status": None,
    }


def _load_unlocked(now: float) -> dict:
    day = _utc_day(now)
    path = _usage_path()
    data = None
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError, TypeError):
        data = None

    if not data:
        return _fresh_state(day)

    try:
        blocked_until = float(data.get("blocked_until") or 0.0)
    except (ValueError, TypeError):
        blocked_until = 0.0

    if data.get("date") != day:
        return _fresh_state(day, blocked_until=blocked_until if blocked_until > now else 0.0)

    try:
        count = int(data.get("count", 0))
        if count < 0:
            count = 0
    except (ValueError, TypeError):
        count = 0

    last_status = data.get("last_status")
    if last_status is not None:
        try:
            last_status = int(last_status)
        except (ValueError, TypeError):
            last_status = None

    return {
        "date": day,
        "count": count,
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
            mode="w",
            encoding="utf-8",
            dir=parent or ".",
            prefix=".tomtom_usage_",
            suffix=".tmp",
            delete=False,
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
    budget = settings.TOMTOM_DAILY_BUDGET
    count = state["count"]
    remaining = max(0, budget - count)
    low = count >= budget * settings.TOMTOM_BUDGET_LOW_PCT
    return {
        "date": state["date"],
        "count": count,
        "budget": budget,
        "remaining": remaining,
        "low": low,
        "blocked_until": state["blocked_until"],
        "last_status": state["last_status"],
    }


def snapshot() -> dict:
    with _lock:
        now = time.time()
        state = _load_unlocked(now)
        return _build_snapshot(state)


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
