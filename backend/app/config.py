import json
import os
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # Anchor coordinates (Default: Yokneam Main Junction)
    CENTER_LAT: float = 32.6595
    CENTER_LON: float = 35.1090
    RADIUS_KM: float = 10.0
    
    # Elevation exaggeration factor
    ELEVATION_SCALE: float = 2.0
    
    # Polling intervals (seconds)
    TRAFFIC_POLL_INTERVAL: int = 1800        # idle / low quota
    TRAFFIC_MODERATE_INTERVAL: int = 600     # some incidents
    TRAFFIC_ALERT_INTERVAL: int = 300        # severe/red incident
    TRAFFIC_MANUAL_MIN_INTERVAL: int = 60    # min gap for ?refresh=1
    TOMTOM_MONTHLY_BUDGET: int = 2500   # Traffic Incidents API Details free tier
    TOMTOM_DAILY_CAP: int = 80          # keep monthly usage sustainable (~2,480/mo worst case)
    TOMTOM_BUDGET_LOW_PCT: float = 0.8
    TOMTOM_USAGE_FILE: str = os.path.join(
        os.path.dirname(__file__), "..", "..", "config", "tomtom_usage.json"
    )
    TRANSIT_POLL_INTERVAL: int = 30
    WEATHER_POLL_INTERVAL: int = 600

    # HERE Traffic API v7 (Limited Plan: 1,000 requests/day)
    HERE_API_KEY: str = ""
    HERE_FLOW_INTERVAL: int = 300
    HERE_INCIDENT_INTERVAL_IDLE: int = 1800
    HERE_INCIDENT_INTERVAL_SLOW: int = 600
    HERE_INCIDENT_INTERVAL_CONGESTED: int = 300
    HERE_DAILY_CAP: int = 1000
    HERE_BUDGET_LOW_PCT: float = 0.9
    HERE_USAGE_FILE: str = os.path.join(
        os.path.dirname(__file__), "..", "..", "config", "here_usage.json"
    )

    # TomTom API Key from .env (supports both cases)
    TOMTOM_API_KEY: str = ""
    TomTom_API_Key: str = ""

    # On-disk tactical settings JSON (kiosk loads this at boot; no mouse needed).
    # Local default: <repo>/config/settings.json ; in-container: /config/settings.json
    SETTINGS_FILE: str = os.path.join(
        os.path.dirname(__file__), "..", "..", "config", "settings.json"
    )

    def get_tomtom_key(self) -> str:
        return self.TomTom_API_Key or self.TOMTOM_API_KEY or os.getenv("TomTom_API_Key", "") or os.getenv("TOMTOM_API_KEY", "")

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()

# The deck's settings.json is the source of truth for the displayed anchor.
# Keep the backend bbox in sync instead of falling back to compose defaults.
try:
    with open(settings.SETTINGS_FILE, "r", encoding="utf-8") as _f:
        _disk = json.load(_f)
    for _src, _dst in (("centerLat", "CENTER_LAT"), ("centerLon", "CENTER_LON"), ("radiusKm", "RADIUS_KM")):
        if _disk.get(_src) is not None:
            setattr(settings, _dst, float(_disk[_src]))
except Exception:
    pass
