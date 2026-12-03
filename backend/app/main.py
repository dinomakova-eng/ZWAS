from __future__ import annotations

import asyncio
import json
import os
import ipaddress
from urllib.parse import urlencode
from urllib.request import Request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from typing import Optional
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field
from .identity import IdentityStore, SESSION_SECONDS, MFA_SETUP_SECONDS, totp_uri
from .data import turbines, recent_readings, daily_summaries, daily_summaries_for, latest_reported_month, monthly_history, monthly_history_for, DATA_SOURCE, READINGS_BY_TURBINE
from .day_period import VALID_DAY_PERIODS, filter_readings, normalise_day_period
from .environment_wind import build_environment_wind_summary
from .forecasting import build_live_informed_forecast
from .metrics import calculate_metrics
from .notifications import alert_service, alert_store
from .open_meteo import collect_open_meteo, cached_open_meteo, current_month_period, live_forecast_days, live_readings, live_stations, summarize_province_period
from .osm import reverse_osm_location
from .solar_live import live_solar_africa, live_solar_at
from .solar_resource import solar_resource_at
from .secure_http import read_https_json
from .sdi_integration import DisabledSdiIdentityProvider, SdiIdentityProvider
from .system_preferences import VALID_WIND_MEASURES, system_preferences

app = FastAPI(title="Wind Resource Assessment System API")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])
app.add_middleware(GZipMiddleware, minimum_size=1_000, compresslevel=5)
identity_store = IdentityStore()
sdi_identity_provider: SdiIdentityProvider = DisabledSdiIdentityProvider()
saved_reports = []
live_refresh_lock = asyncio.Lock()
last_forced_live_refresh: datetime | None = None
LIVE_REFRESH_COOLDOWN = timedelta(seconds=30)
ALERT_TEST_SEND_COOLDOWN = timedelta(seconds=15)
alert_test_send_lock = Lock()
last_alert_test_send: dict[str, datetime] = {}

def _local_request(request: Request) -> bool:
    try:
        host_is_local = ipaddress.ip_address(request.url.hostname or "").is_loopback
    except ValueError:
        host_is_local = (request.url.hostname or "") == "localhost"
    if not host_is_local or not request.client:
        return False
    try:
        return ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def _https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if not os.getenv("VERCEL") and os.getenv("TRUST_PROXY_HEADERS") != "true":
        return False
    return request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def _cookie_name(request: Request) -> str:
    return "__Host-wtms-session" if _https(request) else "wtms-session"


def _session_token(request: Request) -> str:
    return request.cookies.get(_cookie_name(request), "")


def _client_ip(request: Request) -> str:
    forwarded = ""
    if os.getenv("VERCEL"):
        forwarded = request.headers.get("x-vercel-forwarded-for") or request.headers.get("x-forwarded-for", "")
    elif os.getenv("TRUST_PROXY_HEADERS") == "true":
        forwarded = request.headers.get("x-forwarded-for", "")
    candidate = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return request.client.host if request.client else "unknown"


def _admin_mfa_test_mode(request: Request) -> bool:
    return (os.getenv("WIND_ADMIN_MFA_TEST_MODE") == "true"
            and not os.getenv("VERCEL") and _local_request(request))


def _set_session(request: Request, response: Response, token: str, max_age: int = SESSION_SECONDS) -> None:
    response.set_cookie(_cookie_name(request), token, max_age=max_age,
                        httponly=True, secure=_https(request), samesite="strict", path="/")
    response.headers["Cache-Control"] = "no-store"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if not _https(request) and not _local_request(request):
        return Response(status_code=301, headers={"Location": str(request.url.replace(scheme="https"))})
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > 1_000_000:
        return Response(status_code=413, content="Request body is too large")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        expected_origin = f"{'https' if _https(request) else 'http'}://{request.headers.get('host')}"
        allowed_origins = {expected_origin}
        if _local_request(request):
            allowed_origins.update({"http://localhost:5173", "http://127.0.0.1:5173"})
        if origin and origin.rstrip("/") not in allowed_origins:
            return Response(status_code=403, content="Cross-origin request denied")
        if request.headers.get("sec-fetch-site") == "cross-site":
            return Response(status_code=403, content="Cross-site request denied")
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    if _https(request):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


def _source_meta(source: str):
    if source == "live":
        return {
            "source": "open_meteo_live",
            "label": "Live Wind Maps Data",
            "provider": "Open-Meteo",
        }
    return {
        "source": "zetdc_mast",
        "label": "Wind Masts",
        "provider": "ZETDC",
    }


def _harare_today_key() -> str:
    return datetime.now(timezone(timedelta(hours=2))).date().isoformat()


def _live_rows():
    return live_readings(turbines())


def _live_by_turbine():
    grouped = defaultdict(list)
    for reading in _live_rows():
        grouped[reading["turbine_id"]].append(reading)
    return grouped


def _active_day_period() -> str:
    return normalise_day_period(system_preferences.get().get("day_period"))


def _live_cache_version() -> str:
    payload = cached_open_meteo(turbines())
    return str(payload.get("collected_at") or payload.get("observed_through") or "cached")


def _recent_rows_by_turbine(readings_by_turbine, days: int, day_period: str):
    window = timedelta(days=max(1, min(days, 730)))
    result = []
    for source_rows in readings_by_turbine.values():
        if not source_rows:
            continue
        latest = datetime.fromisoformat(source_rows[-1]["timestamp"])
        cutoff = latest - window
        result.extend(
            row for row in filter_readings(source_rows, day_period)
            if datetime.fromisoformat(row["timestamp"]) >= cutoff
        )
    return sorted(result, key=lambda item: (item["timestamp"], item["turbine_id"]))


def _readings_for_source(source: str, days: int, day_period: str):
    if source == "live":
        return _recent_rows_by_turbine(_live_by_turbine(), days, day_period)
    return recent_readings(days, day_period)


def _daily_for_source(source: str, days: int, day_period: str):
    if source == "live":
        return daily_summaries_for(_live_by_turbine(), days, day_period)
    return daily_summaries(days, day_period)


def _history_for_source(source: str, day_period: str):
    if source == "live":
        return _live_history(_live_cache_version(), day_period)
    return monthly_history(day_period)


@lru_cache(maxsize=12)
def _live_history(_cache_version: str, day_period: str):
    return monthly_history_for(
        filter_readings(_live_rows(), day_period),
        live_stations(turbines()),
    )


@lru_cache(maxsize=48)
def _prediction_for_source(forecast_days: int, source: str, _cache_version: str, day_period: str):
    mast_assets = turbines()
    live_rows_by_turbine = _live_by_turbine()
    provider_by_turbine = live_forecast_days(mast_assets, day_period=day_period)
    source_rows = live_rows_by_turbine if source == "live" else READINGS_BY_TURBINE
    rows_by_turbine = {
        turbine_id: filter_readings(rows, day_period)
        for turbine_id, rows in source_rows.items()
    }
    period_live_rows = {
        turbine_id: filter_readings(rows, day_period)
        for turbine_id, rows in live_rows_by_turbine.items()
    }
    assets = live_stations(mast_assets) if source == "live" else mast_assets
    return build_live_informed_forecast(
        assets,
        rows_by_turbine,
        forecast_days,
        provider_by_turbine,
        period_live_rows,
        "live" if source == "live" else "mast",
    )


def _assets_for_source(source: str, day_period: str) -> list[dict]:
    base_assets = live_stations(turbines()) if source == "live" else turbines()
    if day_period == "full_day":
        return base_assets
    rows_by_asset = defaultdict(list)
    for reading in _readings_for_source(source, 1, day_period):
        rows_by_asset[reading["turbine_id"]].append(reading)
    assets = []
    for asset in base_assets:
        rows = rows_by_asset.get(asset["id"], [])
        if not rows:
            assets.append(asset)
            continue
        summary = calculate_metrics(rows)
        latest = rows[-1]
        assets.append({
            **asset,
            "average_wind_speed": summary["average_wind_speed"],
            "wind_speed_stddev": summary["wind_speed_stddev"],
            "minimum_wind_speed": summary["min_wind_speed"],
            "maximum_wind_speed": summary["max_wind_speed"],
            "latest_wind_speed": latest.get("wind_speed", 0.0),
            "latest_wind_direction": latest.get("wind_direction", 0.0),
            "latest_temperature": latest.get("temperature", 0.0),
            "latest_humidity": latest.get("humidity", 0.0),
            "latest_air_pressure": latest.get("air_pressure", 0.0),
            "latest_air_density": latest.get("air_density", 0.0),
            "last_reading_at": latest.get("timestamp", asset.get("last_reading_at")),
        })
    return assets


async def _refresh_live_cache(force: bool) -> tuple[dict, bool]:
    """Refresh the one shared cache, coalescing simultaneous global requests."""
    global last_forced_live_refresh
    async with live_refresh_lock:
        now = datetime.now(timezone.utc)
        should_force = force and (
            last_forced_live_refresh is None
            or now - last_forced_live_refresh >= LIVE_REFRESH_COOLDOWN
        )
        payload = await asyncio.to_thread(
            collect_open_meteo,
            turbines(),
            current_month_period(),
            should_force,
        )
        if should_force and not payload.get("refresh_error") and not payload.get("province_refresh_error"):
            last_forced_live_refresh = now
        return payload, should_force


async def _daily_open_meteo_refresh():
    first_run = True
    while True:
        try:
            await _refresh_live_cache(first_run)
            first_run = False
        except Exception:
            pass
        # Successful results are retained for the day. Hourly checks mean a
        # provider/network outage is retried soon after the system is online.
        await asyncio.sleep(60 * 60)

class Login(BaseModel):
    ec_number: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    otp: str = Field(default="", max_length=6)
class MFAConfirmation(BaseModel):
    code: str
class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)
class Report(BaseModel): title: str; config: dict
class AdminUser(BaseModel):
    ec_number: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=80)
    department: str = Field(default="", max_length=120)
    position: str = Field(default="", max_length=120)
    company: str = Field(default="ZESA", max_length=120)
    role: str = "user"
    password: str = Field(min_length=12, max_length=128)
class UserState(BaseModel):
    active: bool
class AlertRecipient(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    email_enabled: bool = False
    sms_enabled: bool = False
    active: bool = True
class AlertWorkgroup(BaseModel):
    name: str
    recipient_ids: list[str] = Field(default_factory=list)
class BrowserPushSubscription(BaseModel):
    endpoint: str
    keys: dict[str, str]
class PushRegistration(BaseModel):
    name: str
    subscription: BrowserPushSubscription
class PushRegistrationUpdate(BaseModel):
    name: Optional[str] = None
    active: Optional[bool] = None
class AlertSimulation(BaseModel):
    turbine_id: int
    reason: str
    occurred_at: Optional[str] = None
    channels: list[str] = Field(default_factory=lambda: ["email", "push", "sms"])
    audience: str = "all"
    audience_id: Optional[str] = None
class AlertTestSend(AlertSimulation):
    confirm_delivery: bool = False
class AssetStatusUpdate(BaseModel):
    status: str
    reason: str = ""
    occurred_at: Optional[str] = None
class SystemPreferencesUpdate(BaseModel):
    wind_measure: Optional[str] = None
    day_period: Optional[str] = None

def user(request: Request):
    identity = identity_store.session(_session_token(request), allow_test_bypass=_admin_mfa_test_mode(request))
    if not identity:
        # The default provider is inert. A future adapter must verify the SDI
        # session server-side before returning a profile for local mirroring.
        profile = sdi_identity_provider.verify_request(request)
        if profile:
            identity = identity_store.onboard_sdi_profile(profile)
            if profile.role == "admin" and not profile.mfa_verified and not _admin_mfa_test_mode(request):
                raise HTTPException(403, "Administrator verification is required")
    if not identity:
        raise HTTPException(401, "Invalid session")
    if identity["status"] != "Active":
        raise HTTPException(403, "Account is disabled")
    return {"sub": identity["ec_number"], "name": identity["name"], "role": identity["role"]}
def admin(current=Depends(user)):
    if current["role"] != "admin": raise HTTPException(403, "Administrator access required")
    return current
@app.on_event("startup")
async def start_open_meteo_collector():
    # Vercel Functions are request-driven and may be frozen immediately after
    # a response. The authenticated session refresh endpoint keeps the cache
    # current there; the hourly collector remains active for long-running hosts.
    if not os.getenv("VERCEL"):
        asyncio.create_task(_daily_open_meteo_refresh())
@app.get("/health")
def health(): return {"status": "healthy", "service": "Wind Resource Assessment System"}
@app.get("/preferences")
def get_preferences(current=Depends(user)):
    return system_preferences.get()
@app.put("/admin/preferences")
def update_preferences(payload: SystemPreferencesUpdate, current=Depends(admin)):
    if payload.wind_measure is not None and payload.wind_measure not in VALID_WIND_MEASURES:
        raise HTTPException(422, "Unsupported wind measure")
    if payload.day_period is not None and payload.day_period not in VALID_DAY_PERIODS:
        raise HTTPException(422, "Unsupported day/night period")
    changes = payload.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "At least one preference is required")
    return system_preferences.save(changes)
@app.post("/auth/login")
def login(payload: Login, request: Request, response: Response):
    result = identity_store.authenticate(payload.ec_number, payload.password, _client_ip(request), payload.otp,
                                         bypass_admin_mfa=_admin_mfa_test_mode(request))
    if not result:
        raise HTTPException(401, "Invalid credentials or verification code")
    identity, token, secret = result
    _set_session(request, response, token, MFA_SETUP_SECONDS if secret else SESSION_SECONDS)
    if secret:
        return {"mfa_setup_required": True, "secret": secret, "totp_uri": totp_uri(identity["ec_number"], secret)}
    return {"user": identity}

@app.post("/auth/mfa/confirm")
def confirm_mfa(payload: MFAConfirmation, request: Request, response: Response):
    result = identity_store.confirm_mfa(_session_token(request), payload.code, _client_ip(request))
    if not result:
        raise HTTPException(401, "Invalid verification code")
    identity, token = result
    _set_session(request, response, token)
    return {"user": identity}

@app.get("/auth/me")
def current_user(current=Depends(user)):
    return {"user": identity_store.session_user(current["sub"])}

@app.post("/auth/logout")
def logout(request: Request, response: Response):
    token = _session_token(request)
    if token:
        identity_store.logout(token)
    sdi_identity_provider.logout(request, response)
    response.delete_cookie(_cookie_name(request), path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}

@app.post("/auth/change-password")
def change_password(payload: PasswordChange, request: Request, current=Depends(user)):
    account = identity_store.session_user(current["sub"])
    if account and account["auth_source"] == "sdi":
        raise HTTPException(403, "Change your password in SDI")
    try:
        identity_store.change_password(current["sub"], payload.current_password, payload.new_password, _session_token(request))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"ok": True}
@app.get("/turbines")
def list_turbines(source: str = "zetdc", current=Depends(user)):
    assets = _assets_for_source(source, _active_day_period())
    for asset in assets:
        asset["status"] = alert_store.asset_state(asset["id"]) or asset.get("status", "operational")
    return assets
@app.get("/gis/grid-infrastructure")
def grid_infrastructure(current=Depends(user)):
    return FileResponse(Path(__file__).resolve().parents[1] / "data" / "gis" / "zesa-grid-infrastructure.geojson.gz",
                        media_type="application/geo+json",
                        headers={"Cache-Control": "no-store", "Content-Encoding": "gzip"})
@app.get("/live-wind")
def live_wind(include_readings: bool = False, current=Depends(user)):
    payload = cached_open_meteo(turbines())
    metadata_keys = (
        "source", "provider", "provider_url", "collected_for", "collected_at",
        "observed_through", "history_days", "forecast_days", "stale",
    )
    metadata = {key: payload.get(key) for key in metadata_keys if payload.get(key) is not None}
    if payload.get("collected_for") != _harare_today_key():
        metadata["stale"] = True
    response = {
        "metadata": metadata,
        "stations": _assets_for_source("live", _active_day_period()),
    }
    if include_readings:
        response["readings"] = filter_readings(live_readings(turbines(), payload), _active_day_period())
    return response
@app.post("/live-wind/refresh")
async def refresh_live_wind(current=Depends(admin)):
    try:
        payload, fetched = await _refresh_live_cache(True)
    except Exception as error:
        raise HTTPException(502, "Live wind refresh failed; the last successful system snapshot is still available") from error
    refresh_error = payload.get("refresh_error") or payload.get("province_refresh_error")
    if refresh_error:
        raise HTTPException(502, "Live wind refresh failed; the last successful snapshot remains available")
    return {
        "status": "refreshed" if fetched else "current",
        "global": True,
        "provider": payload.get("provider", "Open-Meteo"),
        "collected_for": payload.get("collected_for"),
        "collected_at": payload.get("collected_at"),
        "observed_through": payload.get("observed_through"),
        "sites": len(payload.get("locations", [])),
        "history_sites": len(payload.get("history_locations", [])),
    }
@app.get("/metrics")
def metrics(source: str = "zetdc", current=Depends(user)):
    day_period = _active_day_period()
    current_readings = _readings_for_source(source, 1, day_period)
    fleet = calculate_metrics(current_readings)
    provinces = []
    for province in sorted(set(t["province"] for t in turbines())):
        turbine_ids = [t["id"] for t in turbines() if t["province"] == province]
        rs = [r for r in current_readings if r["turbine_id"] in turbine_ids]
        m = calculate_metrics(rs)
        provinces.append({"province": province, "turbines": len(turbine_ids), **m})
    regions = []
    for region in sorted(set(t["region"] for t in turbines())):
        turbine_ids = [t["id"] for t in turbines() if t["region"] == region]
        rs = [r for r in current_readings if r["turbine_id"] in turbine_ids]
        regions.append({"region": region, "turbines": len(turbine_ids), **calculate_metrics(rs)})
    return {"fleet": fleet, "regions": regions, "provinces": provinces, "source": DATA_SOURCE, "data_source": _source_meta(source), "day_period": day_period}
@app.get("/overview-summary")
def overview_summary(current=Depends(user)):
    day_period = _active_day_period()
    month = latest_reported_month(day_period)
    if not month:
        return {"mast": None, "live": None}
    assets_by_id = {asset["id"]: asset for asset in turbines()}
    start_date = month["first_reading_at"][:10]
    end_date = month["last_reading_at"][:10]
    mast_points = []
    for point in month["points"]:
        asset = assets_by_id[point["turbine_id"]]
        mast_points.append({
            **point,
            "province": asset["province"],
            "region": asset["region"],
            "district": asset["district"],
            "status": asset["status"],
        })
    live_period = current_month_period()
    live = summarize_province_period(cached_open_meteo(turbines()), **live_period, day_period=day_period)
    return {
        "mast": {
            "report_month": month["key"],
            "start_date": start_date,
            "end_date": end_date,
            "first_reading_at": month["first_reading_at"],
            "last_reading_at": month["last_reading_at"],
            "average_wind_speed": month["metrics"]["wind_speed"],
            "minimum_wind_speed": month["metrics"]["wind_speed_min"],
            "maximum_wind_speed": month["metrics"]["wind_speed_max"],
            "average_wind_direction": month["metrics"]["wind_direction"],
            "records": month["records"],
            "reporting_points": month["wind_points"],
            "points": mast_points,
            "day_period": day_period,
        },
        "live": live,
    }
@app.get("/readings")
def get_readings(days: int = 7, source: str = "zetdc", current=Depends(user)):
    return _readings_for_source(source, days, _active_day_period())
@app.get("/analytics/daily")
def analytics_daily(days: int = 90, source: str = "zetdc", current=Depends(user)):
    return _daily_for_source(source, days, _active_day_period())
@app.get("/history")
def history(source: str = "zetdc", current=Depends(user)):
    day_period = _active_day_period()
    return {**_history_for_source(source, day_period), "data_source": _source_meta(source), "day_period": day_period}
@app.get("/predictions")
def predictions(days: int = 30, source: str = "zetdc", current=Depends(user)):
    forecast_days = min(max(days, 1), 180)
    day_period = _active_day_period()
    forecast = _prediction_for_source(forecast_days, source, _live_cache_version(), day_period)
    return {**forecast, "data_source": _source_meta(source), "day_period": day_period}

@app.get("/environment/wind-resource")
def environment_wind_resource(lat: float, lon: float, current=Depends(user)):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(400, "Coordinates must be valid WGS84 latitude and longitude values")
    span = 0.04
    params = urlencode({
        "service": "WMS",
        "version": "1.1.1",
        "request": "GetFeatureInfo",
        "layers": "vortex:M.100.year",
        "query_layers": "vortex:M.100.year",
        "styles": "ku_wind_speed",
        "srs": "EPSG:4326",
        "bbox": f"{lon - span},{lat - span},{lon + span},{lat + span}",
        "width": 101,
        "height": 101,
        "x": 50,
        "y": 50,
        "info_format": "application/json",
        "feature_count": 1,
    })
    request = Request(
        f"https://irena-ga.azurewebsites.net/geoserver/wms?{params}",
        headers={"User-Agent": "ZETDC-WTMS/1.0"},
    )
    try:
        payload = read_https_json(request, 12, "irena-ga.azurewebsites.net")
        wind_speed = payload["features"][0]["properties"]["GRAY_INDEX"]
        return {
            "latitude": lat,
            "longitude": lon,
            "wind_speed_ms": round(float(wind_speed), 3),
            "height_m": 100,
            "period": "long-term annual average",
            "source": "IRENA Global Atlas / Vortex",
            "layer": "vortex:M.100.year",
        }
    except (OSError, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(502, "IRENA wind resource value is temporarily unavailable") from error

@app.get("/environment/solar-resource")
def environment_solar_resource(lat: float, lon: float, current=Depends(user)):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(400, "Coordinates must be valid WGS84 latitude and longitude values")
    resource = solar_resource_at(lat, lon)
    if resource is None:
        raise HTTPException(404, "Solar resource data is not available at this location")
    return resource

@app.get("/environment/solar-live-africa")
def environment_solar_live_africa(current=Depends(user)):
    try:
        return live_solar_africa()
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(502, "Live Africa solar irradiance is temporarily unavailable") from error

@app.get("/environment/solar-live")
def environment_solar_live(lat: float, lon: float, current=Depends(user)):
    if not (-40 <= lat <= 40 and -20 <= lon <= 55):
        raise HTTPException(400, "Coordinates must be within the Africa live solar coverage")
    try:
        return live_solar_at(lat, lon)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(502, "Live solar irradiance is temporarily unavailable") from error

@app.get("/environment/location")
def environment_location(lat: float, lon: float, current=Depends(user)):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(400, "Coordinates must be valid WGS84 latitude and longitude values")
    try:
        return {
            "latitude": lat,
            "longitude": lon,
            **reverse_osm_location(round(lat, 5), round(lon, 5)),
        }
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(502, "OpenStreetMap location is temporarily unavailable") from error

@app.get("/environment/wind-summary")
def environment_wind_summary(lat: float, lon: float, current=Depends(user)):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(400, "Coordinates must be valid WGS84 latitude and longitude values")
    return build_environment_wind_summary(lat, lon, day_period=_active_day_period())

@app.get("/reports")
def reports(current=Depends(user)): return saved_reports
@app.post("/reports")
def save_report(report: Report, current=Depends(user)):
    item={"id":len(saved_reports)+1,"title":report.title,"config":report.config,"created_by":current["name"],"created_at":datetime.now(timezone.utc).isoformat()}; saved_reports.append(item); return item
@app.get("/admin/users")
def users(current=Depends(admin)): return identity_store.list_users()
@app.post("/admin/users")
def create_user(payload: AdminUser, current=Depends(admin)):
    try:
        return identity_store.create(payload.model_dump(), current["sub"])
    except ValueError as error:
        raise HTTPException(409 if "already exists" in str(error) else 422, str(error)) from error

@app.patch("/admin/users/{username}")
def update_user_state(username: str, payload: UserState, current=Depends(admin)):
    try:
        return identity_store.set_active(username, payload.active, current["sub"])
    except KeyError as error:
        raise HTTPException(404, "User not found") from error
    except ValueError as error:
        raise HTTPException(403, str(error)) from error

def _admin_asset(turbine_id: int) -> dict:
    asset = next((item for item in turbines() if item["id"] == turbine_id), None)
    if not asset:
        raise HTTPException(404, "Wind asset not found")
    asset["status"] = alert_store.asset_state(turbine_id) or asset.get("status", "operational")
    return asset

@app.get("/admin/alert-recipients")
def alert_recipients(current=Depends(admin)):
    return alert_store.recipients()

@app.post("/admin/alert-recipients", status_code=201)
def create_alert_recipient(payload: AlertRecipient, current=Depends(admin)):
    try:
        return alert_store.create_recipient(payload.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.put("/admin/alert-recipients/{recipient_id}")
def update_alert_recipient(recipient_id: str, payload: AlertRecipient, current=Depends(admin)):
    try:
        return alert_store.update_recipient(recipient_id, payload.model_dump())
    except KeyError as error:
        raise HTTPException(404, "Alert recipient not found") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.delete("/admin/alert-recipients/{recipient_id}", status_code=204)
def delete_alert_recipient(recipient_id: str, current=Depends(admin)):
    try:
        alert_store.delete_recipient(recipient_id)
    except KeyError as error:
        raise HTTPException(404, "Alert recipient not found") from error

@app.get("/admin/alert-workgroups")
def alert_workgroups(current=Depends(admin)):
    return alert_store.workgroups()

@app.post("/admin/alert-workgroups", status_code=201)
def create_alert_workgroup(payload: AlertWorkgroup, current=Depends(admin)):
    try:
        return alert_store.create_workgroup(payload.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.delete("/admin/alert-workgroups/{workgroup_id}", status_code=204)
def delete_alert_workgroup(workgroup_id: str, current=Depends(admin)):
    try:
        alert_store.delete_workgroup(workgroup_id)
    except KeyError as error:
        raise HTTPException(404, "Alert workgroup not found") from error

@app.get("/admin/push-subscriptions")
def push_subscriptions(current=Depends(admin)):
    return alert_store.push_subscriptions()

@app.post("/admin/push-subscriptions", status_code=201)
def create_push_subscription(payload: PushRegistration, current=Depends(admin)):
    try:
        return alert_store.create_push_subscription(payload.name, payload.subscription.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.put("/admin/push-subscriptions/{subscription_id}")
def update_push_subscription(subscription_id: str, payload: PushRegistrationUpdate, current=Depends(admin)):
    try:
        return alert_store.update_push_subscription(
            subscription_id,
            name=payload.name,
            active=payload.active,
        )
    except KeyError as error:
        raise HTTPException(404, "Push device not found") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.delete("/admin/push-subscriptions/{subscription_id}", status_code=204)
def delete_push_subscription(subscription_id: str, current=Depends(admin)):
    try:
        alert_store.delete_push_subscription(subscription_id)
    except KeyError as error:
        raise HTTPException(404, "Push device not found") from error

@app.get("/admin/alerts/status")
def alert_provider_status(current=Depends(admin)):
    return alert_service.provider_status()

@app.get("/admin/alerts/deliveries")
def alert_deliveries(limit: int = 30, current=Depends(admin)):
    return alert_store.deliveries(limit)

@app.post("/admin/alerts/simulate")
def simulate_alert(payload: AlertSimulation, current=Depends(admin)):
    asset = _admin_asset(payload.turbine_id)
    try:
        return alert_service.notify_offline(
            asset,
            payload.reason,
            payload.occurred_at,
            simulate=True,
            channels=payload.channels,
            audience=payload.audience,
            audience_id=payload.audience_id,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

@app.post("/admin/alerts/test-send")
def send_test_alert(payload: AlertTestSend, current=Depends(admin)):
    """Send a confirmed live provider test without opening a callback listener."""
    if not alert_service.provider_status()["live_send_enabled"]:
        raise HTTPException(503, "Live test delivery is disabled; set ALERT_LIVE_SEND_ENABLED=true")
    if not payload.confirm_delivery:
        raise HTTPException(400, "Confirm live delivery before sending the test alert")
    asset = _admin_asset(payload.turbine_id)
    actor = str(current.get("sub", "administrator"))
    now = datetime.now(timezone.utc)
    with alert_test_send_lock:
        previous = last_alert_test_send.get(actor)
        if previous and now - previous < ALERT_TEST_SEND_COOLDOWN:
            retry_after = int((ALERT_TEST_SEND_COOLDOWN - (now - previous)).total_seconds()) + 1
            raise HTTPException(429, f"Wait {retry_after} seconds before sending another test alert")
        last_alert_test_send[actor] = now
    try:
        return alert_service.notify_offline(
            asset,
            payload.reason,
            payload.occurred_at,
            simulate=False,
            channels=payload.channels,
            audience=payload.audience,
            audience_id=payload.audience_id,
        )
    except ValueError as error:
        with alert_test_send_lock:
            if last_alert_test_send.get(actor) == now:
                last_alert_test_send.pop(actor, None)
        raise HTTPException(422, str(error)) from error

@app.patch("/admin/wind-assets/{turbine_id}/status")
def update_wind_asset_status(turbine_id: int, payload: AssetStatusUpdate, current=Depends(admin)):
    """Record an operational transition; a new offline state sends one alert per channel."""
    asset = _admin_asset(turbine_id)
    try:
        return alert_service.transition_asset(asset, payload.status, payload.reason, payload.occurred_at)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
