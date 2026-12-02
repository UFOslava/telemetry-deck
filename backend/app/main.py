import io
import os
import json
import time
import socket
import asyncio
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware

# Load .env from workspace root or current dir
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
load_dotenv()

from app.config import settings
from app.services import tomtom_usage, here_usage, here_traffic
from app.services.dem_extractor import fetch_terrarium_tile
from app.services.traffic_poller import fetch_tomtom_traffic, cached_traffic
from app.services.iss_fetcher import get_iss_tle

app = FastAPI(title="Tactical Holographic Telemetry Deck API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_PATH = os.path.join(os.path.dirname(__file__), "data", "yokneam_elevation_512.json")
active_connections = set()

@app.on_event("startup")
async def startup_event():
    # Initial traffic fetch
    if settings.HERE_API_KEY:
        asyncio.create_task(periodic_here_poller())
    else:
        asyncio.create_task(periodic_traffic_poller())

async def periodic_here_poller():
    last_level = None
    while True:
        await here_traffic.fetch_flow()
        level = here_traffic.cached_here.get("level", "idle")
        if level in ("slow", "congested") and level != last_level:
            await here_traffic.fetch_incidents(force=True)
        else:
            await here_traffic.fetch_incidents()
        last_level = level
        now = time.time()
        due = min(
            here_traffic.cached_here.get("next_refresh_at", now + 300),
            here_traffic.cached_here.get("incident_next_refresh_at", now + 1800),
        )
        await asyncio.sleep(max(5, min(60, due - now)))

async def periodic_traffic_poller():
    while True:
        await fetch_tomtom_traffic()
        delay = max(30, cached_traffic.get("next_refresh_at", 0) - time.time())
        await asyncio.sleep(min(delay, 3600))

@app.get("/api/version")
async def version_check():
    return {"version": os.getenv("APP_VERSION", "dev")}


def _lan_ip() -> str:
    """Best-effort LAN address of this host (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


@app.get("/api/qr/settings")
async def settings_qr(request: Request):
    """QR code that opens the settings page over the LAN.

    The URL is built from the request host so it matches whatever address the
    deck is being viewed on. If the deck is viewed on localhost, the host's LAN
    address is substituted so a phone can actually reach it.
    """
    import qrcode
    from qrcode.image.svg import SvgPathImage

    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    hostname, _, port = host.partition(":")

    # The kiosk loads the deck from localhost, and inside a container the
    # detected "LAN" address would be the container bridge, so an explicit
    # public host is the only reliable source for a phone-scannable URL.
    public_host = os.getenv("DECK_PUBLIC_HOST", "").strip()
    if public_host:
        hostname = public_host
    elif hostname in ("", "localhost", "127.0.0.1", "0.0.0.0"):
        hostname = _lan_ip()
    port = port or "5173"
    base = f"http://{hostname}" + (f":{port}" if port else "")
    url = f"{base}/settings"

    img = qrcode.make(url, image_factory=SvgPathImage, box_size=8, border=1)
    buf = io.BytesIO()
    img.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "no-store",
            "X-QR-Target": url,
        },
    )

@app.get("/api/health")
async def health_check():
    if settings.HERE_API_KEY:
        usage = here_usage.snapshot()
        traffic = {
            "provider": "here",
            "mode": here_traffic.cached_here.get("mode", "idle"),
            "level": here_traffic.cached_here.get("level", "idle"),
            "max_jam": here_traffic.cached_here.get("max_jam", 0),
            "jams": here_traffic.cached_here.get("jams", 0),
            "slow": here_traffic.cached_here.get("slow", 0),
            "incidents": here_traffic.cached_here.get("incidents_count", 0),
            "daily_requests": usage["count"],
            "daily_cap": usage["daily_cap"],
            "next_refresh_at": here_traffic.cached_here.get("next_refresh_at", 0),
            "next_incident_refresh_at": here_traffic.cached_here.get("incident_next_refresh_at", 0),
        }
    else:
        usage = tomtom_usage.snapshot()
        traffic = {
            "provider": "tomtom",
            "mode": cached_traffic.get("mode", "idle"),
            "incidents": cached_traffic.get("incidents_count", 0),
            "severe": cached_traffic.get("severe_count", 0),
            "daily_requests": usage["day_count"],
            "daily_cap": usage["daily_cap"],
            "monthly_requests": usage["month_count"],
            "monthly_budget": usage["monthly_budget"],
            "next_refresh_at": cached_traffic.get("next_refresh_at", 0),
        }
    return {
        "status": "online",
        "center": {
            "lat": settings.CENTER_LAT,
            "lon": settings.CENTER_LON,
            "radius_km": settings.RADIUS_KM
        },
        "tomtom_configured": bool(settings.get_tomtom_key()),
        "here_configured": bool(settings.HERE_API_KEY),
        "traffic": traffic,
    }

SETTINGS_DEFAULTS = {
    "centerLat": 32.6595,
    "centerLon": 35.1090,
    "radiusKm": 10.0,
    "stepMeters": 25.0,
    "contourOpacity": 0.42,
    "roadColor": 16770560,
    "roadOpacity": 0.95,
    "idleTimeoutMs": 30000,
    "idleRotationSpeed": 0.0015,
    "cameraRotationSpeed": 0.0015,
    "cylinderRotationSpeed": 0.035,
    "initialCameraPitch": 58.0,
    "aaMode": "fxaa",
    "issTrackingMode": "realtime",
}

@app.get("/api/satellites/iss")
async def get_iss_tle_endpoint():
    """Returns the latest Two-Line Elements (TLE) for the ISS from Celestrak."""
    return await get_iss_tle()


@app.get("/api/tomtom-config")
async def get_tomtom_config():
    """Returns TomTom client configuration for settings page map."""
    key = settings.get_tomtom_key()
    return {
        "configured": bool(key),
        "key": key
    }


@app.get("/api/tomtom/search")
async def search_tomtom(query: str = Query(..., min_length=1)):
    """Proxy TomTom Fuzzy Search to find coordinates for addresses/cities/landmarks."""
    key = settings.get_tomtom_key()
    if not key:
        return {"results": [], "error": "TomTom API key not configured"}
    usage = tomtom_usage.snapshot()
    if usage["month_count"] >= usage["monthly_budget"]:
        return {"results": [], "error": "TomTom monthly budget exhausted"}
    if usage["day_count"] >= usage["daily_cap"]:
        return {"results": [], "error": "TomTom daily request cap reached"}
    url = f"https://api.tomtom.com/search/2/search/{query}.json"
    params = {"key": key, "limit": 5}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, params=params)
    except Exception as e:
        tomtom_usage.record_request(None)
        return {"results": [], "error": str(e)}

    tomtom_usage.record_request(resp.status_code)
    if resp.status_code == 200:
        try:
            data = resp.json()
            results = []
            for r in data.get("results", []):
                pos = r.get("position", {})
                addr = r.get("address", {}).get("freeformAddress", "")
                poi = r.get("poi", {}).get("name", "")
                name = f"{poi} - {addr}" if poi and addr and poi not in addr else (poi or addr or "Location")
                results.append({
                    "name": name,
                    "lat": pos.get("lat"),
                    "lon": pos.get("lon"),
                    "type": r.get("type", "")
                })
            return {"results": results}
        except Exception as e:
            return {"results": [], "error": str(e)}
    if resp.status_code == 403 and "insufficientfunds" in (resp.text or "").lower():
        tomtom_usage.set_blocked(3600)
        return {"results": [], "error": "TomTom InsufficientFunds"}
    return {"results": [], "error": f"TomTom HTTP {resp.status_code}"}


from fastapi.responses import HTMLResponse

SETTINGS_TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "templates", "settings.html")

@app.get("/settings", response_class=HTMLResponse)
async def get_settings_page():
    if os.path.exists(SETTINGS_TEMPLATE_PATH):
        with open(SETTINGS_TEMPLATE_PATH, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h2>Settings page template not found.</h2>", status_code=404)


@app.get("/api/settings")
async def get_settings():
    """Tactical parameters loaded from disk (config/settings.json)."""
    path = os.path.abspath(settings.SETTINGS_FILE)
    data = {}
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                data = json.load(f)
        except Exception:
            data = {}
    return {**SETTINGS_DEFAULTS, **data}


@app.put("/api/settings")
async def put_settings(payload: dict):
    path = os.path.abspath(settings.SETTINGS_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    merged = {**SETTINGS_DEFAULTS, **payload}
    with open(path, "w") as f:
        json.dump(merged, f, indent=2)

    # Broadcast settings_updated to all active WebSocket clients
    dead_connections = set()
    for ws in list(active_connections):
        try:
            await ws.send_json({
                "type": "settings_updated",
                "settings": merged
            })
        except Exception:
            dead_connections.add(ws)
    for ws in dead_connections:
        active_connections.discard(ws)

    return {"saved": True, "path": path, "clients_notified": len(active_connections)}


@app.get("/api/elevation")
async def get_elevation_grid():
    if os.path.exists(DATA_PATH):
        with open(DATA_PATH, "r") as f:
            return json.load(f)
    elev, bounds = fetch_terrarium_tile(settings.CENTER_LAT, settings.CENTER_LON, zoom=11)
    return {
        "bounds": bounds,
        "shape": list(elev.shape),
        "min_elevation": float(elev.min()),
        "max_elevation": float(elev.max()),
        "elevations": elev.tolist()
    }

@app.get("/api/traffic/flow")
async def get_traffic_flow(refresh: bool = Query(False)):
    if settings.HERE_API_KEY:
        if refresh:
            await here_traffic.fetch_flow(force=True)
            await here_traffic.fetch_incidents(force=True)
        data = dict(here_traffic.cached_here)
        data["flow"] = {
            "level": here_traffic.cached_here.get("level", "idle"),
            "max_jam": here_traffic.cached_here.get("max_jam", 0),
            "jams": here_traffic.cached_here.get("jams", 0),
            "slow": here_traffic.cached_here.get("slow", 0),
        }
        data["incidents"] = here_traffic.cached_here.get("raw_incidents", [])
        data["corridors"] = cached_traffic.get("corridors", [])
        return data
    return await fetch_tomtom_traffic(force=refresh)

@app.get("/api/roads/tomtom")
async def get_tomtom_roads():
    tomtom_path = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "public", "data", "tomtom_roads.json")
    if os.path.exists(tomtom_path):
        with open(tomtom_path, "r") as f:
            return json.load(f)
    return {"elements": [], "source": "empty"}

WEATHER_LOCATION = "Yokneam Illit / Carmel Ridge"
WEATHER_TIMEZONE = "Asia/Jerusalem"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

_weather_cache: dict = {
    "data": None,
    "fetched_at": 0.0,
}


def _map_wmo_weather(code) -> tuple[str, str]:
    """Map a WMO weather code to (condition, icon) using the fixed icon set."""
    if code is None:
        return ("WEATHER UNAVAILABLE", "cloudy")
    try:
        c = int(code)
    except (TypeError, ValueError):
        return ("CLOUDY", "cloudy")

    if c == 0:
        return ("CLEAR SKY", "sunny")
    if c in (1, 2):
        return ("PARTLY CLOUDY", "partly")
    if c == 3:
        return ("OVERCAST", "cloudy")
    if c in (45, 48):
        return ("FOG", "fog")
    if 51 <= c <= 57:
        return ("DRIZZLE", "drizzle")
    if (61 <= c <= 67) or (80 <= c <= 82):
        return ("RAIN", "rain")
    if (71 <= c <= 77) or (85 <= c <= 86):
        return ("SNOW", "snow")
    if 95 <= c <= 99:
        return ("THUNDERSTORM", "storm")
    return ("CLOUDY", "cloudy")


def _degrees_to_compass(degrees) -> str | None:
    if degrees is None:
        return None
    try:
        deg = float(degrees)
    except (TypeError, ValueError):
        return None
    directions = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    idx = int(((deg % 360.0) + 22.5) // 45.0) % 8
    return directions[idx]


def _weather_unavailable() -> dict:
    return {
        "location": WEATHER_LOCATION,
        "temperature": None,
        "temp_min": None,
        "temp_max": None,
        "condition": "WEATHER UNAVAILABLE",
        "icon": "cloudy",
        "humidity": None,
        "wind_kmh": None,
        "wind_dir": None,
        "timezone": WEATHER_TIMEZONE,
        "observed_at": None,
        "stale": True,
    }


@app.get("/api/weather")
async def get_weather():
    """Fetch and cache real-time meteorological telemetry from Open-Meteo."""
    now = time.time()
    cached_data = _weather_cache["data"]
    if cached_data is not None and (now - _weather_cache["fetched_at"]) < settings.WEATHER_POLL_INTERVAL:
        return cached_data

    params = {
        "latitude": settings.CENTER_LAT,
        "longitude": settings.CENTER_LON,
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m,wind_direction_10m",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": WEATHER_TIMEZONE,
        "forecast_days": 1,
    }

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()

        current = payload.get("current") or {}
        daily = payload.get("daily") or {}

        temp_raw = current.get("temperature_2m")
        if temp_raw is None:
            raise ValueError("Missing current.temperature_2m in Open-Meteo response")

        min_list = daily.get("temperature_2m_min") or []
        max_list = daily.get("temperature_2m_max") or []
        temp_min = round(min_list[0]) if len(min_list) > 0 and min_list[0] is not None else None
        temp_max = round(max_list[0]) if len(max_list) > 0 and max_list[0] is not None else None

        humidity_raw = current.get("relative_humidity_2m")
        wind_raw = current.get("wind_speed_10m")
        condition, icon = _map_wmo_weather(current.get("weather_code"))

        result = {
            "location": WEATHER_LOCATION,
            "temperature": round(temp_raw),
            "temp_min": temp_min,
            "temp_max": temp_max,
            "condition": condition,
            "icon": icon,
            "humidity": round(humidity_raw) if humidity_raw is not None else None,
            "wind_kmh": round(wind_raw) if wind_raw is not None else None,
            "wind_dir": _degrees_to_compass(current.get("wind_direction_10m")),
            "timezone": payload.get("timezone") or WEATHER_TIMEZONE,
            "observed_at": current.get("time"),
            "stale": False,
        }
        _weather_cache["data"] = result
        _weather_cache["fetched_at"] = now
        return result
    except Exception:
        if cached_data is not None:
            return {**cached_data, "stale": True}
        return _weather_unavailable()


@app.websocket("/ws/telemetry")
async def telemetry_websocket(websocket: WebSocket):
    await websocket.accept()
    active_connections.add(websocket)
    try:
        await websocket.send_json({
            "type": "init",
            "center": {
                "lat": settings.CENTER_LAT,
                "lon": settings.CENTER_LON,
                "radius_km": settings.RADIUS_KM
            },
            "tomtom_active": bool(settings.get_tomtom_key())
        })
        while True:
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        active_connections.remove(websocket)
