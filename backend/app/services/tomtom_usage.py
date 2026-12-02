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


def _utc_month(now: float | None = None) -> str:
    ts = time.time() if now is None else now
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m")


def _usage_path() -> str:
    return os.path.abspath(settings.TOMTOM_USAGE_FILE)


def _fresh_state(
    day: str,
    month: str,
    blocked_until: float = 0.0,
    month_count: int = 0,
) -> dict:
    return {
        "date": day,
        "day_count": 0,
        "month": month,
        "month_count": month_count,
        "blocked_until": blocked_until,
        "last_status": None,
    }


def _parse_nonneg_int(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        n = int(value)
        return n if n >= 0 else 0
    except (ValueError, TypeError):
        return 0


def _load_unlocked(now: float) -> dict:
    day = _utc_day(now)
    month = _utc_month(now)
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
        return _fresh_state(day, month)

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

    stored_date = data.get("date")
    stored_date_str = stored_date if isinstance(stored_date, str) else ""

    # Migrate legacy state {date, count}
    if "day_count" not in data and "count" in data:
        old_count = _parse_nonneg_int(data.get("count", 0))
        same_day = stored_date_str == day
        same_month = len(stored_date_str) >= 7 and stored_date_str[:7] == month
        day_count = old_count if same_day else 0
        month_count = old_count if same_month else 0
        if not same_day:
            blocked_until = blocked_until if blocked_until > now else 0.0
            last_status = None
        return {
            "date": day,
            "day_count": day_count,
            "month": month,
            "month_count": month_count,
            "blocked_until": blocked_until,
            "last_status": last_status,
        }

    stored_month = data.get("month")
    same_day = stored_date_str == day
    same_month = isinstance(stored_month, str) and stored_month == month

    month_count = _parse_nonneg_int(data.get("month_count", 0)) if same_month else 0
    if not same_day:
        return _fresh_state(
            day,
            month,
            blocked_until=blocked_until if blocked_until > now else 0.0,
            month_count=month_count,
        )

    day_count = _parse_nonneg_int(data.get("day_count", 0))
    return {
        "date": day,
        "day_count": day_count,
        "month": month,
        "month_count": month_count,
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
    monthly_budget = settings.TOMTOM_MONTHLY_BUDGET
    daily_cap = settings.TOMTOM_DAILY_CAP
    day_count = state["day_count"]
    month_count = state["month_count"]
    remaining_month = max(0, monthly_budget - month_count)
    low = month_count >= monthly_budget * settings.TOMTOM_BUDGET_LOW_PCT
    return {
        "date": state["date"],
        "day_count": day_count,
        "month": state["month"],
        "month_count": month_count,
        "monthly_budget": monthly_budget,
        "daily_cap": daily_cap,
        "remaining_month": remaining_month,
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
        state["day_count"] += 1
        state["month_count"] += 1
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
