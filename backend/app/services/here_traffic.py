from datetime import datetime, timedelta, timezone
import math
import os
import time

import httpx

from app.config import settings
from app.services import here_usage

FLOW_URL = "https://data.traffic.hereapi.com/v7/flow"
INCIDENTS_URL = "https://data.traffic.hereapi.com/v7/incidents"

cached_here = {
    "provider": "here",
    "last_updated": 0,
    "last_request_at": 0,
    "next_refresh_at": 0,
    "incident_next_refresh_at": 0,
    "last_incident_request_at": 0,
    "mode": "idle",
    "source": "here",
    "level": "idle",
    "max_jam": 0.0,
    "jams": 0,
    "slow": 0,
    "flow_results": [],
    "raw_incidents": [],
    "incidents_count": 0,
    "usage": None,
}


def _get_key() -> str:
    return settings.HERE_API_KEY or os.getenv("HERE_API_KEY", "")


def _bbox() -> str:
    lat = float(settings.CENTER_LAT)
    lon = float(settings.CENTER_LON)
    radius = float(settings.RADIUS_KM)
    dlat = radius / 111.0
    dlon = radius / (111.0 * max(0.2, math.cos(math.radians(lat))))
    return f"{lon - dlon:.5f},{lat - dlat:.5f},{lon + dlon:.5f},{lat + dlat:.5f}"


def _next_utc_midnight() -> float:
    now_dt = datetime.now(timezone.utc)
    tomorrow = (now_dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.timestamp()


def parse_flow(payload: dict) -> dict:
    results = payload.get("results") or []
    if not isinstance(results, list):
        results = []
    max_jam = 0.0
    jams = 0
    slow = 0
    for item in results:
        if not isinstance(item, dict):
            continue
        current = item.get("currentFlow") or {}
        jam = current.get("jamFactor")
        if isinstance(jam, (int, float)) and not isinstance(jam, bool):
            jam = float(jam)
            max_jam = max(max_jam, jam)
            if jam >= 7:
                jams += 1
            elif jam >= 4:
                slow += 1
        if str(current.get("traversability", "")).lower() == "closed":
            jams += 1
    level = "congested" if jams > 0 else ("slow" if slow > 0 else "idle")
    return {"results": results, "max_jam": max_jam, "jams": jams, "slow": slow, "level": level}


def _incident_points(item: dict):
    location = item.get("location") or {}
    shape = location.get("shape") or {}
    links = shape.get("links") or []
    points = []
    for link in links:
        for point in link.get("points") or []:
            lat = point.get("lat")
            lng = point.get("lng")
            if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
                points.append([float(lng), float(lat)])
    return points


def normalize_incidents(payload: dict) -> list:
    results = payload.get("results") or []
    if not isinstance(results, list):
        return []
    normalized = []
    for item in results:
        if not isinstance(item, dict):
            continue
        points = _incident_points(item)
        if not points:
            continue
        details = item.get("incidentDetails") or {}
        incident_type = str(details.get("type") or "").lower()
        description = details.get("description") or details.get("type") or "Incident"
        if "closure" in incident_type or "closed" in incident_type:
            icon, mag = 8, 4
        elif "jam" in incident_type or "congestion" in incident_type:
            icon, mag = 6, 3
        elif "accident" in incident_type:
            icon, mag = 1, 3
        elif "roadworks" in incident_type or "maintenance" in incident_type:
            icon, mag = 9, 1
        else:
            icon, mag = 0, 1
        geometry = {
            "type": "LineString" if len(points) > 1 else "Point",
            "coordinates": points if len(points) > 1 else points[0],
        }
        normalized.append({
            "geometry": geometry,
            "properties": {
                "iconCategory": icon,
                "magnitudeOfDelay": mag,
                "events": [{"description": description}],
            },
        })
    return normalized


def choose_incident_interval(level: str) -> int:
    usage = here_usage.snapshot()
    if usage["count"] >= usage["daily_cap"]:
        return settings.HERE_INCIDENT_INTERVAL_IDLE
    if usage["low"]:
        return settings.HERE_INCIDENT_INTERVAL_IDLE
    if level == "congested":
        return settings.HERE_INCIDENT_INTERVAL_CONGESTED
    if level == "slow":
        return settings.HERE_INCIDENT_INTERVAL_SLOW
    return settings.HERE_INCIDENT_INTERVAL_IDLE


async def _request(url: str, params: dict):
    async with httpx.AsyncClient(timeout=15.0) as client:
        return await client.get(url, params=params)


async def fetch_flow(force: bool = False):
    now = time.time()
    key = _get_key()
    if not key:
        cached_here["mode"] = "no-key"
        cached_here["next_refresh_at"] = now + settings.HERE_FLOW_INTERVAL
        cached_here["usage"] = here_usage.snapshot()
        return cached_here

    if not force and now < cached_here["next_refresh_at"]:
        return cached_here

    usage = here_usage.snapshot()
    if usage["blocked_until"] > now:
        cached_here["mode"] = "blocked"
        cached_here["next_refresh_at"] = usage["blocked_until"]
        cached_here["usage"] = usage
        return cached_here
    if usage["count"] >= usage["daily_cap"]:
        cached_here["mode"] = "quota"
        cached_here["next_refresh_at"] = _next_utc_midnight()
        cached_here["usage"] = usage
        return cached_here

    params = {"in": f"bbox:{_bbox()}", "locationReferencing": "shape", "apiKey": key}
    try:
        resp = await _request(FLOW_URL, params)
    except Exception:
        usage = here_usage.record_request(None)
        cached_here["mode"] = "error"
        cached_here["next_refresh_at"] = now + settings.HERE_FLOW_INTERVAL
        cached_here["usage"] = usage
        print(f"[HERE Traffic] flow error usage={usage['count']}/{usage['daily_cap']}")
        return cached_here

    usage = here_usage.record_request(resp.status_code)
    cached_here["last_request_at"] = now

    if resp.status_code == 200:
        try:
            parsed = parse_flow(resp.json())
            cached_here.update({
                "last_updated": now,
                "mode": parsed["level"],
                "level": parsed["level"],
                "max_jam": parsed["max_jam"],
                "jams": parsed["jams"],
                "slow": parsed["slow"],
                "flow_results": parsed["results"],
                "usage": here_usage.snapshot(),
            })
            interval = settings.HERE_FLOW_INTERVAL
            if cached_here["usage"]["low"]:
                interval = settings.HERE_FLOW_INTERVAL * 2
            cached_here["next_refresh_at"] = now + interval
            print(
                f"[HERE Traffic] flow level={parsed['level']} maxJam={parsed['max_jam']:.1f} "
                f"jams={parsed['jams']} slow={parsed['slow']} "
                f"usage={cached_here['usage']['count']}/{cached_here['usage']['daily_cap']}"
            )
        except Exception:
            cached_here["mode"] = "error"
            cached_here["next_refresh_at"] = now + settings.HERE_FLOW_INTERVAL
            cached_here["usage"] = usage
    elif resp.status_code in (401, 403):
        here_usage.set_blocked(3600)
        cached_here["mode"] = "blocked"
        cached_here["next_refresh_at"] = now + 3600
        cached_here["usage"] = here_usage.snapshot()
        print(f"[HERE Traffic] flow HTTP {resp.status_code}; backing off 1h")
    else:
        cached_here["mode"] = "error"
        cached_here["next_refresh_at"] = now + settings.HERE_FLOW_INTERVAL
        cached_here["usage"] = usage
        print(f"[HERE Traffic] flow HTTP {resp.status_code}")
    return cached_here


async def fetch_incidents(force: bool = False):
    now = time.time()
    key = _get_key()
    if not key:
        return cached_here

    if not force and now < cached_here["incident_next_refresh_at"]:
        return cached_here
    if force and cached_here["last_incident_request_at"] > 0 and (
        now - cached_here["last_incident_request_at"] < 30
    ):
        return cached_here

    usage = here_usage.snapshot()
    if usage["blocked_until"] > now or usage["count"] >= usage["daily_cap"]:
        cached_here["incident_next_refresh_at"] = (
            usage["blocked_until"] if usage["blocked_until"] > now else _next_utc_midnight()
        )
        cached_here["usage"] = usage
        return cached_here

    params = {"in": f"bbox:{_bbox()}", "locationReferencing": "shape", "apiKey": key}
    try:
        resp = await _request(INCIDENTS_URL, params)
    except Exception:
        usage = here_usage.record_request(None)
        cached_here["incident_next_refresh_at"] = now + settings.HERE_INCIDENT_INTERVAL_IDLE
        cached_here["usage"] = usage
        return cached_here

    usage = here_usage.record_request(resp.status_code)
    cached_here["last_incident_request_at"] = now
    if resp.status_code == 200:
        try:
            normalized = normalize_incidents(resp.json())
            cached_here["raw_incidents"] = normalized
            cached_here["incidents_count"] = len(normalized)
            cached_here["usage"] = here_usage.snapshot()
            interval = choose_incident_interval(cached_here["level"])
            cached_here["incident_next_refresh_at"] = now + interval
            print(
                f"[HERE Traffic] incidents={len(normalized)} level={cached_here['level']} "
                f"next={interval}s usage={cached_here['usage']['count']}/{cached_here['usage']['daily_cap']}"
            )
        except Exception:
            cached_here["incident_next_refresh_at"] = now + settings.HERE_INCIDENT_INTERVAL_IDLE
            cached_here["usage"] = usage
    elif resp.status_code in (401, 403):
        here_usage.set_blocked(3600)
        cached_here["incident_next_refresh_at"] = now + 3600
        cached_here["usage"] = here_usage.snapshot()
        print(f"[HERE Traffic] incidents HTTP {resp.status_code}; backing off 1h")
    else:
        cached_here["incident_next_refresh_at"] = now + settings.HERE_INCIDENT_INTERVAL_IDLE
        cached_here["usage"] = usage
        print(f"[HERE Traffic] incidents HTTP {resp.status_code}")
    return cached_here
