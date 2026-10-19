import os
import json
import requests
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from collections import defaultdict
import statistics
import re
import time
from typing import Optional, List, Dict, Any, Mapping, DefaultDict, cast

# Default lupus environmental thresholds
UV_RISK = 4
COLD_RISK = 32
VERY_COLD_RISK = COLD_RISK - 10
HOT_RISK = 85
LOW_CLOUD = 40


def get_risk_window(times, values, threshold, risk_type):
    """Return time windows when weather readings meet the alert threshold.

    Each reading covers the following hour. Separate windows are kept apart.

    Example:
        UV readings at 1 PM and 2 PM meet the threshold.
        Returns: "1:00 PM to 3:00 PM"

    Returns None if no readings qualify.
    """
    if risk_type not in ("uv", "cold", "heat"):
        raise ValueError("Invalid risk type: expected uv, cold, or heat")
    if len(times) != len(values):
        raise ValueError("Times and values must have matching lengths")

    risky_hours = set()
    for t, value in zip(times, values):
        if value is None:
            continue
        is_risky = (value <= threshold) if risk_type == "cold" else (value >= threshold)
        if is_risky:
            risky_hours.add(datetime.fromisoformat(t.replace(" ", "T")))
    if not risky_hours:
        return None

    hours = sorted(risky_hours)
    intervals = []
    start = previous = hours[0]
    for current in hours[1:]:
        if current - previous != timedelta(hours=1):
            intervals.append((start, previous + timedelta(hours=1)))
            start = current
        previous = current
    intervals.append((start, previous + timedelta(hours=1)))

    def clock(dt):
        return dt.strftime("%I:%M %p").lstrip("0")

    labels = []
    for start, end in intervals:
        end_label = clock(end)
        if end.date() != start.date():
            if end.date() == start.date() + timedelta(days=1):
                end_label = ("midnight" if end.hour == 0 and end.minute == 0
                             else clock(end)) + " (next day)"
            else:
                end_label += f" ({end.date().isoformat()})"
        labels.append(f"{clock(start)} to {end_label}")
    return "; ".join(labels)


@dataclass
class GeoLocation:
    city: Optional[str] = None
    region: Optional[str] = None
    country: Optional[str] = None
    display_name: str = ""
    error: Optional[str] = None


@dataclass
class DailySummary:
    date: str
    uv_index: float
    uv_max_time: str
    temp_max_f: float
    temp_max_time: str
    temp_min_f: float
    temp_min_time: str
    cloud_cover_percent: float
    risk_signals: List[str]
    uv_risk_window: Optional[str] = None
    cold_risk_window: Optional[str] = None
    heat_risk_window: Optional[str] = None
    very_cold_risk_window: Optional[str] = None


def get_weatherapi_weather(
    lat: float, lon: float, timeout: int = 10
) -> Dict[str, Any]:
    api_key = os.getenv("WEATHER_API_KEY")
    if not api_key:
        raise RuntimeError("WEATHER_API_KEY environment variable is not set")

    url = "http://api.weatherapi.com/v1/forecast.json"
    params = {
        "key": api_key,
        "q": f"{lat},{lon}",
        "days": 7,
        "aqi": "no",
        "alerts": "no",
    }
    resp = requests.get(url, params=cast(Mapping[str, Any], params), timeout=timeout)
    resp.raise_for_status()
    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError(
            f"WeatherAPI returned non-JSON response: {resp.text[:200]}"
        )
    if "error" in data:
        code = data["error"].get("code")
        msg = data["error"].get("message", "Unknown error")
        raise RuntimeError(f"WeatherAPI error {code}: {msg}")
    return data


def get_openmeteo_weather(
    lat: float, lon: float, timeout: int = 10
) -> Dict[str, Any]:
    start = time.time()
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "uv_index,cloud_cover,temperature_2m",
        "forecast_days": 7,
        "timezone": "auto",
        "temperature_unit": "fahrenheit",
    }
    resp = requests.get(url, params=cast(Mapping[str, Any], params), timeout=timeout)
    resp.raise_for_status()
    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError(
            f"Open-Meteo returned non-JSON response: {resp.text[:200]}"
        )
    print(f"get_openmeteo_weather: {time.time() - start:.2f}s")
    return data


def build_daily_summary_om(
    hourly: Dict[str, Any],
    uv_risk: float = UV_RISK,
    cold_risk: float = COLD_RISK,
    hot_risk: float = HOT_RISK,
) -> List[DailySummary]:
    """Aggregate hourly Open Meteo data into daily risk summaries."""
    start = time.time()
    very_cold_risk = cold_risk - 10
    
    times = cast(List[str], hourly.get("time", []))
    uv = cast(List[Optional[float]], hourly.get("uv_index", []))
    cloud = cast(List[Optional[float]], hourly.get("cloud_cover", []))
    temp = cast(List[Optional[float]], hourly.get("temperature_2m", []))
    daily: DefaultDict[str, Dict[str, List[Any]]] = defaultdict(
        lambda: {"uv": [], "cloud": [], "temp": []}
    )
    for i in range(len(times)):
        date = times[i][:10]
        t = times[i]
        if uv and uv[i] is not None:
            daily[date]["uv"].append((uv[i], t))
        if cloud and cloud[i] is not None:
            daily[date]["cloud"].append((cloud[i], t))
        if temp and temp[i] is not None:
            daily[date]["temp"].append((temp[i], t))

    summary: List[DailySummary] = []
    for date in sorted(daily.keys()):
        uv_pairs = [(v, t) for v, t in daily[date]["uv"] if v is not None]
        cloud_pairs = [(v, t) for v, t in daily[date]["cloud"] if v is not None]
        cloud_vals = [v for v, _ in cloud_pairs]
        temp_pairs = [(v, t) for v, t in daily[date]["temp"] if v is not None]
        if not (uv_pairs and temp_pairs and cloud_vals):
            continue
        uv_max_val, uv_max_ts = max(uv_pairs, key=lambda x: x[0])
        temp_max_val, temp_max_ts = max(temp_pairs, key=lambda x: x[0])
        temp_min_val, temp_min_ts = min(temp_pairs, key=lambda x: x[0])
        uv_max = round(uv_max_val, 1)
        temp_max = round(temp_max_val, 1)
        temp_min = round(temp_min_val, 1)
        cloud_avg = round(statistics.mean(cloud_vals), 1)
        cloud_by_ts = {t: float(v) for v, t in cloud_pairs}
        cloud_at_uv_peak = cloud_by_ts.get(uv_max_ts, cloud_avg)
        try:
            uv_max_time = _hour_to_slot(datetime.fromisoformat(uv_max_ts).hour)
        except Exception:
            uv_max_time = uv_max_ts
        try:
            temp_max_time = _hour_to_slot(datetime.fromisoformat(temp_max_ts).hour)
        except Exception:
            temp_max_time = temp_max_ts
        try:
            temp_min_time = _hour_to_slot(datetime.fromisoformat(temp_min_ts).hour)
        except Exception:
            temp_min_time = temp_min_ts
        risk_signals = []
        if uv_max_val >= uv_risk:
            risk_signals.append("uv_exposure")
        if temp_min_val <= very_cold_risk:
            risk_signals.append("very_cold")
        elif temp_min_val <= cold_risk:
            risk_signals.append("cold_stress")
        if temp_max_val >= hot_risk:
            risk_signals.append("heat_stress")
        if cloud_at_uv_peak <= LOW_CLOUD and uv_max_val >= uv_risk:
            risk_signals.append("direct_sun_exposure")
        if not risk_signals:
            continue
        uv_window = get_risk_window(
            [t for _, t in uv_pairs], [v for v, _ in uv_pairs], uv_risk, "uv"
        )
        cold_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], cold_risk, "cold"
        )
        very_cold_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], very_cold_risk, "cold"
        )
        heat_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], hot_risk, "heat"
        )
        summary.append(
            DailySummary(
                date=date,
                uv_index=uv_max,
                uv_max_time=uv_max_time,
                temp_max_f=temp_max,
                temp_max_time=temp_max_time,
                temp_min_f=temp_min,
                temp_min_time=temp_min_time,
                cloud_cover_percent=cloud_avg,
                risk_signals=risk_signals,
                uv_risk_window=uv_window,
                cold_risk_window=cold_window,
                heat_risk_window=heat_window,
                very_cold_risk_window=very_cold_window,
            )
        )
    print(f"build_daily_summary_om: {time.time() - start:.2f}s")
    return summary


def reverse_geocode(lat: float, lon: float, timeout: int = 5) -> GeoLocation:
    """Resolve coordinates to city and region names via Nominatim.
    """
    start = time.time()
    url = "https://nominatim.openstreetmap.org/reverse"
    params = {"format": "json", "lat": lat, "lon": lon, "zoom": 10}
    headers = {"User-Agent": "lupus-advisor-service/1.0"}
    try:
        resp = requests.get(
            url, params=cast(Mapping[str, Any], params), headers=headers, timeout=timeout
        )
        print(f"reverse_geocode status={resp.status_code} url={resp.url}")
        resp.raise_for_status()
        data = resp.json()
        address = data.get("address", {})
        city = (
            address.get("city")
            or address.get("town")
            or address.get("village")
            or address.get("county")
        )
        region = address.get("state")
        country = address.get("country")
        display = ", ".join(filter(None, [city, region, country]))
        print(f"city={city} region={region} display={display}")
        print(f"reverse_geocode: {time.time() - start:.2f}s")
        return GeoLocation(city=city, region=region, country=country, display_name=display)
    except Exception as e:
        print(f"error: {e}")
        print(f"reverse_geocode (with error): {time.time() - start:.2f}s")
        return GeoLocation(error=str(e))


_LOCATION_LABEL_CACHE: Dict[tuple, str] = {}


def get_location_label(lat: float, lon: float) -> str:
    """Return a City, State label for lat/lon, falling back to lat,lon.

    Successful lookups are cached by coordinates rounded to about 1 km, so
    repeat requests skip the Nominatim call. Fallback labels are not cached.
    """
    key = (round(lat, 2), round(lon, 2))
    cached = _LOCATION_LABEL_CACHE.get(key)
    if cached:
        return cached
    try:
        geo = reverse_geocode(lat, lon)
        if not geo.error:
            label = None
            if geo.city and geo.region:
                label = f"{geo.city}, {geo.region}"
            elif geo.display_name:
                parts = [p.strip() for p in geo.display_name.split(",")]
                label = ", ".join(parts[:2]) if len(parts) >= 2 else geo.display_name
            if label:
                _LOCATION_LABEL_CACHE[key] = label
                return label
    except Exception:
        pass
    return f"{lat},{lon}"


def _hour_to_slot(hour: int) -> str:
    """Convert an hour (0-23) to a human readable time."""
    if hour < 6:
        return "early morning"
    if hour < 10:
        return "morning"
    if hour < 13:
        return "midday"
    if hour < 16:
        return "early afternoon"
    if hour < 19:
        return "late afternoon"
    if hour < 22:
        return "evening"
    return "night"


def signals_to_risk_text(risk_signals: List[str]) -> str:
    """Convert backend risk signals into user readable text."""

    has_uv = "uv_exposure" in risk_signals
    has_direct_sun = "direct_sun_exposure" in risk_signals
    has_heat = "heat_stress" in risk_signals
    has_cold = "cold_stress" in risk_signals
    has_very_cold = "very_cold" in risk_signals

    if has_uv and has_direct_sun and has_heat:
        return "Strong sun exposure and high temperatures that may increase fatigue"

    if has_uv and has_direct_sun and (has_cold or has_very_cold):
        return "Strong sun exposure and cold temperatures"

    if has_uv and has_direct_sun:
        return "Strong sun exposure"

    if has_uv and has_heat:
        return "Elevated UV exposure and high temperatures that may increase fatigue"

    if has_uv and (has_cold or has_very_cold):
        return "Elevated UV exposure and cold temperatures"

    if has_heat and (has_cold or has_very_cold):
        return "Cold temperatures and high daytime temperatures"

    if has_uv:
        return "Elevated UV exposure"

    if has_heat:
        return "High temperatures that may increase fatigue"

    if has_very_cold:
        return "Very cold temperatures"

    if has_cold:
        return "Cold temperatures"

    return ""


def build_daily_summary(
    forecastday: List[Dict[str, Any]],
    uv_risk: float = UV_RISK,
    cold_risk: float = COLD_RISK,
    hot_risk: float = HOT_RISK,
) -> List[DailySummary]:
    """Aggregate weatherapi.com hourly data into daily risk summaries."""
    start = time.time()
    print(f"build_daily_summary Using thresholds - UV: {uv_risk}, Cold: {cold_risk}°F, Hot: {hot_risk}°F")
    very_cold_risk = cold_risk - 10


    
    summary: List[DailySummary] = []
    for day in forecastday:
        date = day.get("date", "")
        hours = cast(List[Dict[str, Any]], day.get("hour", []))
        if not hours:
            continue

        uv_pairs: List[tuple[Any, str]] = []
        temp_pairs: List[tuple[Any, str]] = []
        cloud_vals: List[float] = []

        for h in hours:
            t = h.get("time", "")
            uv_val = h.get("uv")
            temp_val = h.get("temp_f")
            cloud_val = h.get("cloud")
            if uv_val is not None:
                uv_pairs.append((uv_val, t))
            if temp_val is not None:
                temp_pairs.append((temp_val, t))
            if cloud_val is not None:
                cloud_vals.append(cloud_val)

        if not (uv_pairs and temp_pairs and cloud_vals):
            continue

        uv_max_val, uv_max_ts = max(uv_pairs, key=lambda x: x[0])
        temp_max_val, temp_max_ts = max(temp_pairs, key=lambda x: x[0])
        temp_min_val, temp_min_ts = min(temp_pairs, key=lambda x: x[0])

        uv_max = round(float(uv_max_val), 1)
        temp_max = round(float(temp_max_val), 1)
        temp_min = round(float(temp_min_val), 1)
        cloud_avg = round(statistics.mean(cloud_vals), 1)

        try:
            uv_max_time = _hour_to_slot(
                datetime.strptime(uv_max_ts, "%Y-%m-%d %H:%M").hour
            )
        except Exception:
            uv_max_time = uv_max_ts
        try:
            temp_max_time = _hour_to_slot(
                datetime.strptime(temp_max_ts, "%Y-%m-%d %H:%M").hour
            )
        except Exception:
            temp_max_time = temp_max_ts
        try:
            temp_min_time = _hour_to_slot(
                datetime.strptime(temp_min_ts, "%Y-%m-%d %H:%M").hour
            )
        except Exception:
            temp_min_time = temp_min_ts

        risk_signals = []
        if uv_max_val >= uv_risk:
            risk_signals.append("uv_exposure")
        if temp_min_val <= very_cold_risk:
            risk_signals.append("very_cold")
        elif temp_min_val <= cold_risk:
            risk_signals.append("cold_stress")
        if temp_max_val >= hot_risk:
            risk_signals.append("heat_stress")
        if cloud_avg <= LOW_CLOUD and uv_max_val >= uv_risk:
            risk_signals.append("direct_sun_exposure")
        if not risk_signals:
            continue

        uv_window = get_risk_window(
            [t for _, t in uv_pairs], [v for v, _ in uv_pairs], uv_risk, "uv"
        )
        cold_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], cold_risk, "cold"
        )
        very_cold_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], very_cold_risk, "cold"
        )
        heat_window = get_risk_window(
            [t for _, t in temp_pairs], [v for v, _ in temp_pairs], hot_risk, "heat"
        )
        summary.append(
            DailySummary(
                date=date,
                uv_index=uv_max,
                uv_max_time=uv_max_time,
                temp_max_f=temp_max,
                temp_max_time=temp_max_time,
                temp_min_f=temp_min,
                temp_min_time=temp_min_time,
                cloud_cover_percent=cloud_avg,
                risk_signals=risk_signals,
                uv_risk_window=uv_window,
                cold_risk_window=cold_window,
                heat_risk_window=heat_window,
                very_cold_risk_window=very_cold_window,
            )
        )
    print(f"build_daily_summary: {time.time() - start:.2f}s")
    return summary


def _window_intervals(window):
    """Parse backend windows into minutes since local midnight."""
    intervals = []
    for part in (window or "").split(";"):
        if not part.strip():
            continue
        start, end = part.strip().split(" to ", 1)
        def minutes(value):
            dt = datetime.strptime(value.strip(), "%I:%M %p")
            return dt.hour * 60 + dt.minute
        intervals.append((minutes(start), 1440 if end == "midnight (next day)" else minutes(end)))
    return intervals


def _readable_window(window):
    def clock(value):
        return datetime(2000, 1, 1, (value // 60) % 24, value % 60).strftime("%I:%M %p").lstrip("0").replace(":00", "")
    phrases = []
    for start, end in _window_intervals(window):
        if (start, end) == (0, 1440):
            phrases.append("throughout the day")
        elif start == 0:
            phrases.append(f"before {clock(end)}")
        elif end == 1440:
            phrases.append(f"after {clock(start)}")
        else:
            phrases.append(f"from {clock(start)} to {clock(end)}")
    return " or ".join(phrases)


def recommendation_draft(item):
    """Readable fallback; used only if AI wording fails validation."""
    clauses = []
    for field, action in (
        ("uv_risk_window", "Limit direct sun and use sun protection"),
        ("cold_risk_window", "Wear warm layers if outdoors"),
        ("heat_risk_window", "Limit exertion and take cooling breaks"),
    ):
        if item.get(field):
            clauses.append(f"{action} {_readable_window(item[field])}.")
    if item.get("very_cold_risk_window"):
        clauses.append(f"Take extra care to keep warm {_readable_window(item['very_cold_risk_window'])}.")
    return " ".join(clauses)


# Supported AI phrasing: from 1 PM to 2 PM, between 1 and 2 PM,
# 1–2 PM, before/after, midnight-bounded ranges, and throughout the day.
_CLOCK = r"(?:1[0-2]|0?[1-9])(?::[0-5][0-9])?"
_TIME_PHRASE = re.compile(
    rf"\b(?:(?P<edge>before|after)\s+(?P<edge_time>{_CLOCK})\s*(?P<edge_ap>AM|PM)\b"
    rf"|(?:(?:from|between|during)\s+)?(?P<start>{_CLOCK})\s*(?P<start_ap>AM|PM)?\s*(?:to|and|[-–—])\s*(?P<end>{_CLOCK})\s*(?P<end_ap>AM|PM)\b"
    rf"|(?:(?:from|between|during)\s+)?midnight\s+(?:to|and|[-–—])\s+(?P<mid_end>{_CLOCK})\s*(?P<mid_end_ap>AM|PM)\b"
    rf"|(?:(?:from|between|during)\s+)?(?P<mid_start>{_CLOCK})\s*(?P<mid_start_ap>AM|PM)\s*(?:to|and|[-–—])\s*midnight\b"
    r"|(?P<full>throughout the day))", re.I
)


def _phrase_interval(match):
    def minutes(value, ap):
        hour, _, minute = value.partition(":")
        return (int(hour) % 12 + (12 if ap.upper() == "PM" else 0)) * 60 + int(minute or 0)
    if match.group("full"):
        return (0, 1440)
    if match.group("mid_end"):
        return (0, minutes(match.group("mid_end"), match.group("mid_end_ap")))
    if match.group("mid_start"):
        return (minutes(match.group("mid_start"), match.group("mid_start_ap")), 1440)
    if match.group("edge"):
        value = minutes(match.group("edge_time"), match.group("edge_ap"))
        return (0, value) if match.group("edge").lower() == "before" else (value, 1440)
    ap = match.group("end_ap")
    return (minutes(match.group("start"), match.group("start_ap") or ap), minutes(match.group("end"), ap))


def render_recommendation(item, candidate):
    """Validate time spans against the risk discussed in each sentence.

    Conservative format checks are not full semantic or clinical validation.
    Accepted AI prose is returned unchanged; no windows are inserted into it.
    """
    text = candidate.strip() if isinstance(candidate, str) else ""
    reasons = []
    expected = {
        "uv": set(_window_intervals(item.get("uv_risk_window"))),
        "cold": set(_window_intervals(item.get("cold_risk_window"))) | set(_window_intervals(item.get("very_cold_risk_window"))),
        "heat": set(_window_intervals(item.get("heat_risk_window"))),
    }
    patterns = {
        "uv": r"\b(?:sun\w*|shade|UV|SPF|hat|protective clothing)\b",
        "cold": r"\b(?:warm\w*|layers?|cold\w*)\b",
        "heat": r"\b(?:cool\w*|heat|hot|exertion|hydration)\b",
    }
    seen = {kind: set() for kind in expected}
    if not text:
        reasons.append("missing recommendation")
    for clause in re.split(r"[.!?;]+\s*", text):
        if not clause:
            continue
        matches = list(_TIME_PHRASE.finditer(clause))
        kinds = [kind for kind, pattern in patterns.items() if re.search(pattern, clause, re.I)]
        if matches:
            if len(kinds) != 1:
                reasons.append("time must belong to one identifiable risk per sentence")
            else:
                kind = kinds[0]
                for match in matches:
                    interval = _phrase_interval(match)
                    if interval not in expected[kind]:
                        reasons.append(f"time does not match {kind} window")
                    else:
                        seen[kind].add(interval)
        remainder = _TIME_PHRASE.sub("", clause)
        remainder = re.sub(r"\bSPF\s*50\b", "", remainder, flags=re.I)
        if re.search(r"[0-9{}]|\b(?:AM|PM|noon|midnight|morning|afternoon|evening|night|overnight|before|after|outside|until|only|strictly|safe|safest|risk-free|guarantee\w*|daily|today|tomorrow|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", remainder, re.I):
            reasons.append("unsupported time or restrictive wording")
        if any(not expected[kind] for kind in kinds):
            reasons.append("precaution for absent alert category")
    for kind, intervals in expected.items():
        if intervals and seen[kind] != intervals:
            reasons.append(f"missing or incomplete {kind} times")
    if len(text.split()) > 80:
        reasons.append("too long")
    reasons = list(dict.fromkeys(reasons))
    print(f"recommendation date={item.get('date', 'unknown')} source={'fallback' if reasons else 'ai'} reason={'; '.join(reasons) or 'accepted'}")
    return recommendation_draft(item) if reasons else text


def build_python_fallback(summary: List[DailySummary]) -> Dict[str, Any]:
    """Build a complete response from existing weather summaries, without AI.

    This handles AI unavailability, not weather-provider failure. It must receive
    the same successfully calculated weather summaries as the normal AI path.
    """
    if not summary:
        return {
            "weekly_summary": "No days exceed your current weather alert settings.",
            "daily_insights": [],
        }
    daily = []
    has_uv = has_cold = has_heat = False
    for day in summary:
        item = asdict(day)
        risk = signals_to_risk_text(day.risk_signals)
        daily.append({
            "iso_date": day.date,
            "risk": risk,
            "recommendation": recommendation_draft(item),
        })
        has_uv = has_uv or bool(day.uv_risk_window)
        has_cold = has_cold or bool(day.cold_risk_window or day.very_cold_risk_window)
        has_heat = has_heat or bool(day.heat_risk_window)
    actions = []
    if has_uv:
        actions.append("use sun protection")
    if has_cold:
        actions.append("dress warmly during cold periods")
    if has_heat:
        actions.append("take cooling breaks during heat alerts")
    if actions:
        advice = actions[0] if len(actions) == 1 else ", ".join(actions[:-1]) + " and " + actions[-1]
        weekly = f"For the listed days, {advice}. Check each day's alert times when planning outdoor activities."
    else:
        weekly = "Review the listed weather alerts when planning outdoor activities."
    return {"weekly_summary": weekly, "daily_insights": daily}


def togetherai(summary: List[DailySummary], city: str = "your area") -> Dict[str, Any]:
    """Keep normal AI behavior; return Python advice if the AI service fails."""
    if not summary:
        return build_python_fallback(summary)
    if not os.getenv("TOGETHER_API_KEY"):
        print("togetherai source=python_fallback reason=missing_api_key")
        return build_python_fallback(summary)
    try:
        result = _togetherai_request(summary, city)
        if not isinstance(result, dict) or result.get("error"):
            raise ValueError("unusable AI response")
        if not isinstance(result.get("weekly_summary"), str) or not result["weekly_summary"].strip():
            raise ValueError("missing weekly summary")
        if not isinstance(result.get("daily_insights"), list):
            raise ValueError("missing daily insights")
        return result
    except (requests.exceptions.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        print(f"togetherai source=python_fallback reason={type(exc).__name__}")
        return build_python_fallback(summary)


def _togetherai_request(
    summary: List[DailySummary],
    city: str = "your area"
) -> Dict[str, Any]:

    if not summary:
        return {
            "weekly_summary": "No days exceed your current weather alert settings.",
            "daily_insights": []
        }

    overall_start = time.time()

    url = "https://api.together.ai/v1/chat/completions"

    together_key = os.getenv("TOGETHER_API_KEY")

    if not together_key:
        raise RuntimeError(
            "TOGETHER_API_KEY environment variable is not set"
        )

    print(f"togetherai using endpoint: {url}")
    print("togetherai API key configured:", bool(together_key))

    headers = {
        "Authorization": f"Bearer {together_key}",
        "Content-Type": "application/json",
    }


    dataset = []

    for s in summary:
        dataset.append({
            "date": s.date,
            "risk": signals_to_risk_text(s.risk_signals),
            "uv_risk_window": s.uv_risk_window,
            "cold_risk_window": s.cold_risk_window,
            "very_cold_risk_window": s.very_cold_risk_window,
            "heat_risk_window": s.heat_risk_window,
        })

    for item in dataset:
        item["recommendation_draft"] = recommendation_draft(item)

    prompt_start = time.time()

    prompt = f"""
You are a supportive assistant helping lupus patients plan their week in {city}.

The risk for each day has already been calculated by the backend.

IMPORTANT:
- Do NOT infer additional risks beyond those supplied in the dataset.

Daily recommendations:
- Write natural, concise advice using the supplied risks and actual alert times. You may improve recommendation_draft instead of copying it.
- Use one short sentence per risk category; keep UV, cold, and heat advice in separate sentences so times remain clearly associated with the right risk.
- Express midnight-to-end windows as "before [end time]" and start-to-midnight windows as "after [start time]", referring to the displayed day. Use "throughout the day" for full-day windows.
- Express bounded windows as "from [start] to [end]" or "between [start] and [end]". Include AM/PM. Preserve separate intervals using "or"; never merge their gaps.
- Include the relevant windows accurately, but avoid raw timestamp lists, semicolons, and unnecessary midnight wording. Do not invent or shift any times.
- Keep all protective action categories from the draft; vary wording naturally. Highlight supplied very-cold periods with extra attention to keeping warm.
- Never claim precautions are needed only in these windows, that other periods are safe, or that symptoms will be prevented. No diagnoses.
- Return ordinary text, with no placeholders. Aim for two short sentences when two risk categories apply; use more if required for accuracy.

Weekly summary:
- Write an actionable overview in at most 2 sentences and 40 words.
- Consider all supplied days, but do not repeat each day's schedule.
- Suggest a specific day or period only when there is a clear practical advantage after checking all UV, cold, very-cold, and heat windows. Briefly explain why.
- If there is no clear advantage, give one shared practical precaution instead of choosing a preferred day.
- Use only supplied dates and times. Preserve whether an alert starts or ends at a time; never merge separate intervals.
- Do not generalize one day's schedule to other days or introduce risks absent from the data.
- Never call a period safe or risk-free. For UV-related plans, remind users to maintain usual daylight sun protection.

Output ONLY valid JSON.

Format:

{{
  "weekly_summary": "...",
  "daily_insights": [
    {{
      "iso_date": "YYYY-MM-DD",
      "recommendation": "..."
    }}
  ]
}}

Dataset:
{json.dumps(dataset, indent=2)}
"""

    print(
        f"togetherai prompt building: "
        f"{time.time() - prompt_start:.2f}s"
    )

    # payload = {
    #     "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    #     "messages": [{"role": "user", "content": prompt}],
    #     "temperature": 0.3,
    # }

    # payload = {
    #     "model": "meta-models/Muse-Glimmer-30B",
    #     "messages": [{"role": "user", "content": prompt}],
    #     "max_tokens": 8000,
    #     "temperature": 0.3,
    #     "reasoning": {"enabled": False},
    #     "stream": False,
    # }

    payload = {
        "model": "Qwen/Qwen3.5-9B",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 2000,
        "reasoning": {"enabled": False},
        "stream": False,
    }


    api_start = time.time()

    resp = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=60,
    )

    print(
        f"togetherai API call (network): "
        f"{time.time() - api_start:.2f}s"
    )

    print(f"togetherai response status: {resp.status_code}")
    print(f"togetherai response body: {resp.text[:500]}")

    resp.raise_for_status()

    parse_start = time.time()

    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("AI response envelope must be an object")

    print("USAGE:", json.dumps(data.get("usage", {}), indent=2))


    if not isinstance(data, dict):
        raise ValueError("AI response envelope must be an object")
    choice = data["choices"][0]
    if not isinstance(choice, dict) or choice.get("finish_reason") in ("length", "content_filter"):
        raise ValueError("AI response was incomplete or filtered")
    message = choice["message"]
    if not isinstance(message, dict):
        raise ValueError("AI message must be an object")

    raw = message.get("content") or ""
    if not isinstance(raw, str):
        raise ValueError("AI content must be text")

    if not raw:
        print("Together model returned no content")
        print(
            "Reasoning preview:",
            str(message.get("reasoning", ""))[:300]
        )

        return {
            "error": "Model returned no final content",
            "raw": ""
        }

    clean = re.sub(
        r"```json|```",
        "",
        raw
    ).strip()

    try:
        result = json.loads(clean)

    except json.JSONDecodeError:
        print(
            "Together LLM returned invalid JSON preview:",
            clean[:500]
        )

        return {
            "error": "LLM returned invalid JSON",
            "raw": clean
        }


    if not isinstance(result, dict):
        raise ValueError("AI content must be a JSON object")
    if not isinstance(result.get("daily_insights"), list):
        raise ValueError("AI daily_insights must be a list")
    # Missing days still use the existing per-day fallback below.
    # Reject malformed identifiers before building the lookup dictionary.
    if any(not isinstance(entry, dict) or not isinstance(entry.get("iso_date"), str)
           for entry in result["daily_insights"]):
        raise ValueError("Malformed AI daily insight")

    risk_by_iso = {
        item["date"]: item["risk"]
        for item in dataset
    }

    ai_by_date = {
        insight.get("iso_date"): insight
        for insight in result.get("daily_insights", [])
        if isinstance(insight, dict)
    }
    result["daily_insights"] = [
        {
            "iso_date": item["date"],
            "risk": risk_by_iso[item["date"]],
            "recommendation": render_recommendation(
                item, ai_by_date.get(item["date"], {}).get("recommendation")
            ),
        }
        for item in dataset
    ]

    print(
        f"togetherai response parsing & cleaning: "
        f"{time.time() - parse_start:.2f}s"
    )

    print(
        f"togetherai total time: "
        f"{time.time() - overall_start:.2f}s"
    )

    return result


def _format_temp_value(val: Optional[Any]) -> Optional[str]:
    if val is None:
        return None
    try:
        return f"{round(float(val), 1)}°F"
    except Exception:
        return str(val)


def strip_emoji(text: str) -> str:
    if not text:
        return text
    emoji_pattern = re.compile(
        "[\U0001f600-\U0001f64f\U0001f300-\U0001f5ff\U0001f680-\U0001f6ff\U0001f1e0-\U0001f1ff\u2600-\u26ff\u2700-\u27bf]+",
        flags=re.UNICODE,
    )
    return emoji_pattern.sub(r"", text).strip()


def signals_to_emoji(signals: Optional[List[str]]) -> str:
    cats = set()
    for sig in signals or []:
        if sig in ("uv_exposure", "direct_sun_exposure"):
            cats.add("uv")
        if sig in ("cold_stress", "very_cold"):
            cats.add("cold")
        if sig == "heat_stress":
            cats.add("heat")
    if len(cats) > 1:
        return "⚠️"
    if "uv" in cats:
        return "🌞"
    if "cold" in cats:
        return "❄️"
    if "heat" in cats:
        return "🔥"
    return ""


def _format_iso_to_label(iso_date: str) -> str:
    try:
        return datetime.fromisoformat(iso_date).strftime("%A, %b %d")
    except Exception:
        return iso_date


def prepare_daily_insight(
    summary_item: Optional[DailySummary], ai_item: Dict[str, Any]
) -> Dict[str, Any]:
    """Combine a summary (from build_daily_summary) and an AI daily_insight into a UI-ready dict."""
    s = summary_item
    a = ai_item or {}
    temp_max = _format_temp_value(
        s.temp_max_f if s is not None else a.get("temp_max_f")
    )
    temp_min = _format_temp_value(
        s.temp_min_f if s is not None else a.get("temp_min_f")
    )
    uv = a.get("uv_index") or (s.uv_index if s is not None else None)
    uv_str = str(uv) if uv is not None else ""
    signals = s.risk_signals if s is not None else []
    emoji = signals_to_emoji(signals)
    risk = strip_emoji(a.get("risk", ""))
    recommendation = strip_emoji(a.get("recommendation", ""))
    s_date = s.date if s is not None else None
    iso_from_ai = a.get("iso_date")
    if isinstance(iso_from_ai, str) and iso_from_ai:
        try:
            date_label = _format_iso_to_label(iso_from_ai)
        except Exception:
            date_label = iso_from_ai
    elif isinstance(a.get("date"), str):
        date_label = cast(str, a.get("date"))
    elif isinstance(s_date, str):
        date_label = _format_iso_to_label(s_date)
    else:
        date_label = str(a.get("date") or s_date or "")

    return {
        "date": date_label,
        "emoji": emoji,
        "temp_min_f": temp_min,
        "temp_max_f": temp_max,
        "uv_index": uv_str,
        "uv_risk_window": s.uv_risk_window if s is not None else a.get("uv_risk_window"),
        "cold_risk_window": s.cold_risk_window if s is not None else a.get("cold_risk_window"),
        "very_cold_risk_window": s.very_cold_risk_window if s is not None else a.get("very_cold_risk_window"),
        "heat_risk_window": s.heat_risk_window if s is not None else a.get("heat_risk_window"),
        "risk": risk,
        "recommendation": recommendation,
    }


def prepare_report_for_ui(
    summary: List[DailySummary], analysis: Dict[str, Any]
) -> Dict[str, Any]:
    """Return a copy of `analysis` where each daily_insight is augmented with summary data and UI fields."""
    summary_by_iso: Dict[str, DailySummary] = {}
    md_map: Dict[str, DailySummary] = {}
    for s in summary or []:
        iso = s.date
        summary_by_iso[iso] = s
        try:
            md_map[datetime.fromisoformat(iso).strftime("%b %d")] = s
        except Exception:
            pass

    out: Dict[str, Any] = {
        "weekly_summary": strip_emoji(analysis.get("weekly_summary", "")),
        "daily_insights": [],
    }

    for a in analysis.get("daily_insights", []):
        si: Optional[DailySummary] = summary_by_iso.get(a.get("iso_date", ""))
        if not si:
            m = re.search(r"[A-Za-z]{3} \d{1,2}", a.get("date", ""))
            if m:
                si = md_map.get(m.group(0))
        out["daily_insights"].append(prepare_daily_insight(si, a))

    return out
