from datetime import datetime, timedelta, timezone
import time
import httpx

from app.config import settings
from app.services import tomtom_usage

SEVERE_ICON_CATEGORIES = (6, 8)
INSUFFICIENT_FUNDS_BACKOFF_SECONDS = 3600

cached_traffic = {
    "last_updated": 0,
    "last_request_at": 0,
    "next_refresh_at": 0,
    "source": "simulated",
    "mode": "idle",
    "incidents_count": 0,
    "severe_count": 0,
    "raw_incidents": [],
    "usage": None,
    "corridors": [
        {
            "name": "Route 70 - Yokneam Main Junction",
            "severity": "severe",
            "color": "#ff2244",
            "currentSpeedKmh": 22,
            "freeFlowSpeedKmh": 70,
            "delayMinutes": 11
        },
        {
            "name": "Highway 6 - Ein Tut Interchange",
            "severity": "moderate",
            "color": "#ff8f00",
            "currentSpeedKmh": 52,
            "freeFlowSpeedKmh": 110,
            "delayMinutes": 5
        },
        {
            "name": "Route 66 - Yokneam East",
            "severity": "free_flow",
            "color": "#ffe600",
            "currentSpeedKmh": 78,
            "freeFlowSpeedKmh": 80,
            "delayMinutes": 0
        }
    ]
}


def classify_incidents(incidents) -> tuple[int, int]:
    """Return (severe_count, total_count) for TomTom incident objects.

    An incident is severe when properties.magnitudeOfDelay >= 3 or
    properties.iconCategory in (6, 8). Missing or invalid properties are
    treated as non-severe.
    """
    if not incidents:
        return (0, 0)

    severe_count = 0
    total_count = 0
    for item in incidents:
        total_count += 1
        if not isinstance(item, dict):
            continue
        props = item.get("properties")
        if not isinstance(props, dict):
            continue

        mag = props.get("magnitudeOfDelay")
        is_severe_delay = (
            isinstance(mag, (int, float))
            and not isinstance(mag, bool)
            and mag >= 3
        )

        cat = props.get("iconCategory")
        is_severe_icon = (
            isinstance(cat, (int, float))
            and not isinstance(cat, bool)
            and cat in SEVERE_ICON_CATEGORIES
        )

        if is_severe_delay or is_severe_icon:
            severe_count += 1

    return (severe_count, total_count)


def choose_interval(severe_count: int, total_count: int) -> int:
    """Select the next polling interval in seconds based on severity and quota."""
    usage = tomtom_usage.snapshot()
    month_count = usage.get("month_count", 0)
    monthly_budget = usage.get("monthly_budget", settings.TOMTOM_MONTHLY_BUDGET)
    day_count = usage.get("day_count", 0)
    daily_cap = usage.get("daily_cap", settings.TOMTOM_DAILY_CAP)
    low = bool(usage.get("low")) or month_count >= monthly_budget * settings.TOMTOM_BUDGET_LOW_PCT

    if month_count >= monthly_budget:
        return settings.TRAFFIC_POLL_INTERVAL
    if low:
        return settings.TRAFFIC_POLL_INTERVAL
    if day_count >= daily_cap:
        return settings.TRAFFIC_POLL_INTERVAL
    if severe_count > 0:
        return settings.TRAFFIC_ALERT_INTERVAL
    if total_count > 0:
        return settings.TRAFFIC_MODERATE_INTERVAL
    return settings.TRAFFIC_POLL_INTERVAL


def next_utc_midnight() -> float:
    """Return epoch seconds for the next 00:00:00 UTC."""
    now_dt = datetime.now(timezone.utc)
    tomorrow = (now_dt + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return tomorrow.timestamp()


def next_utc_month_start() -> float:
    """Return epoch seconds for the first day of the next UTC month, 00:00 UTC."""
    now_dt = datetime.now(timezone.utc)
    year = now_dt.year + (1 if now_dt.month == 12 else 0)
    month = 1 if now_dt.month == 12 else now_dt.month + 1
    return datetime(year, month, 1, tzinfo=timezone.utc).timestamp()


async def fetch_tomtom_traffic(force: bool = False):
    global cached_traffic
    now = time.time()

    api_key = settings.get_tomtom_key()
    if not api_key:
        cached_traffic["mode"] = "no-key"
        cached_traffic["next_refresh_at"] = now + settings.TRAFFIC_POLL_INTERVAL
        cached_traffic["usage"] = tomtom_usage.snapshot()
        return cached_traffic

    if not force and now < cached_traffic["next_refresh_at"]:
        return cached_traffic

    if force and cached_traffic["last_request_at"] > 0 and (
        now - cached_traffic["last_request_at"] < settings.TRAFFIC_MANUAL_MIN_INTERVAL
    ):
        return cached_traffic

    usage = tomtom_usage.snapshot()
    if usage["blocked_until"] > now:
        cached_traffic["mode"] = "blocked"
        cached_traffic["next_refresh_at"] = usage["blocked_until"]
        cached_traffic["usage"] = usage
        return cached_traffic

    if usage["month_count"] >= usage["monthly_budget"]:
        cached_traffic["mode"] = "quota"
        cached_traffic["next_refresh_at"] = next_utc_month_start()
        cached_traffic["usage"] = usage
        return cached_traffic

    if usage["day_count"] >= usage["daily_cap"]:
        cached_traffic["mode"] = "daily-cap"
        cached_traffic["next_refresh_at"] = next_utc_midnight()
        cached_traffic["usage"] = usage
        return cached_traffic

    bbox = (
        f"{settings.CENTER_LON - 0.12:.4f},{settings.CENTER_LAT - 0.10:.4f},"
        f"{settings.CENTER_LON + 0.12:.4f},{settings.CENTER_LAT + 0.10:.4f}"
    )
    url = (
        f"https://api.tomtom.com/traffic/services/5/incidentDetails"
        f"?key={api_key}&bbox={bbox}"
        f"&fields={{incidents{{type,geometry{{type,coordinates}},"
        f"properties{{iconCategory,magnitudeOfDelay,events{{description}}}}}}}}"
    )

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(url)
    except Exception:
        usage = tomtom_usage.record_request(None)
        interval = settings.TRAFFIC_POLL_INTERVAL
        cached_traffic["last_request_at"] = now
        cached_traffic["mode"] = "error"
        cached_traffic["next_refresh_at"] = now + interval
        cached_traffic["usage"] = usage
        print(
            f"[TomTom Traffic] mode={cached_traffic['mode']} "
            f"incidents={cached_traffic['incidents_count']} "
            f"severe={cached_traffic['severe_count']} "
            f"interval={interval}s "
            f"usage={usage['day_count']}/{usage['daily_cap']}d {usage['month_count']}/{usage['monthly_budget']}m"
        )
        return cached_traffic

    usage = tomtom_usage.record_request(resp.status_code)
    cached_traffic["last_request_at"] = now

    if resp.status_code == 200:
        try:
            data = resp.json()
            incidents = data.get("incidents", [])
            if not isinstance(incidents, list):
                incidents = []
            severe_count, total_count = classify_incidents(incidents)
            interval = choose_interval(severe_count, total_count)
            mode = (
                "alert"
                if severe_count > 0
                else ("moderate" if total_count > 0 else "idle")
            )
            cached_traffic["last_updated"] = now
            cached_traffic["source"] = "tomtom_live"
            cached_traffic["incidents_count"] = total_count
            cached_traffic["severe_count"] = severe_count
            cached_traffic["raw_incidents"] = incidents
            cached_traffic["mode"] = mode
            cached_traffic["next_refresh_at"] = now + interval
            cached_traffic["usage"] = tomtom_usage.snapshot()
        except Exception:
            interval = settings.TRAFFIC_POLL_INTERVAL
            cached_traffic["mode"] = "error"
            cached_traffic["next_refresh_at"] = now + interval
            cached_traffic["usage"] = usage
    elif resp.status_code == 403 and "insufficientfunds" in (resp.text or "").lower():
        interval = INSUFFICIENT_FUNDS_BACKOFF_SECONDS
        tomtom_usage.set_blocked(interval)
        cached_traffic["mode"] = "blocked"
        cached_traffic["next_refresh_at"] = now + interval
        cached_traffic["usage"] = tomtom_usage.snapshot()
    else:
        interval = settings.TRAFFIC_POLL_INTERVAL
        cached_traffic["mode"] = "error"
        cached_traffic["next_refresh_at"] = now + interval
        cached_traffic["usage"] = usage

    u = cached_traffic["usage"]
    print(
        f"[TomTom Traffic] mode={cached_traffic['mode']} "
        f"incidents={cached_traffic['incidents_count']} "
        f"severe={cached_traffic['severe_count']} "
        f"interval={interval}s "
        f"usage={u['day_count']}/{u['daily_cap']}d {u['month_count']}/{u['monthly_budget']}m"
    )
    return cached_traffic
