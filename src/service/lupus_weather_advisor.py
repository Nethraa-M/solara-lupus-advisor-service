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

# Default lupus environmental thresholds - we will get the uv sensitivity from user profile when we build
UV_RISK = 4
COLD_RISK = 32
VERY_COLD_RISK = COLD_RISK - 10
HOT_RISK = 85
LOW_CLOUD = 40


def get_risk_window(times, values, threshold, risk_type):
    """Return separate approximate local-time intervals for risky hourly samples.

    Each qualifying sample represents its following hour. Nonqualifying or
    missing hours separate intervals; these are not medical safety boundaries.
    The string/null return type is retained for existing API clients.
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
        if temp_min <= very_cold_risk:
            risk_signals.append("very_cold")
        elif temp_min <= cold_risk:
            risk_signals.append("cold_stress")
        if temp_max >= hot_risk:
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


def get_location_label(lat: float, lon: float) -> str:
    """Return a City, State label for lat/lon, falling back to lat,lon."""
    try:
        geo = reverse_geocode(lat, lon)
        if not geo.error:
            if geo.city and geo.region:
                return f"{geo.city}, {geo.region}"
            if geo.display_name:
                parts = [p.strip() for p in geo.display_name.split(",")]
                return ", ".join(parts[:2]) if len(parts) >= 2 else geo.display_name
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
        if temp_min <= very_cold_risk:
            risk_signals.append("very_cold")
        elif temp_min <= cold_risk:
            risk_signals.append("cold_stress")
        if temp_max >= hot_risk:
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


def togetherai(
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
            "uv_index": s.uv_index,
            "uv_max_time": s.uv_max_time,
            "temp_max_f": s.temp_max_f,
            "temp_max_time": s.temp_max_time,
            "temp_min_f": s.temp_min_f,
            "temp_min_time": s.temp_min_time,
            "risk": signals_to_risk_text(s.risk_signals),
            "uv_risk_window": s.uv_risk_window,
            "cold_risk_window": s.cold_risk_window,
            "very_cold_risk_window": s.very_cold_risk_window,
            "heat_risk_window": s.heat_risk_window,
        })

    prompt_start = time.time()

    prompt = f"""
You are a supportive assistant helping lupus patients plan their week in {city}.

The risk for each day has already been calculated by the backend.

IMPORTANT:
- Copy the provided risk EXACTLY.
- Do NOT rewrite, shorten, summarize, or reinterpret the risk.
- Do NOT infer additional risks from temperature, UV, cloud cover, or other weather values.

Recommendations:
- Give practical, relevant advice in one or two short sentences. Include the protective actions needed without a fixed action-count limit.
- Vary the emphasis naturally across days, such as limiting direct sun, seeking shade, sunscreen, hats, or protective clothing. Do not force variety at the expense of accurate advice.
- Keep each recommendation concise, preferably under 35 words.
- Start with a direct action, such as "Wear warm layers if outdoors...". Do not use the fixed opening "You can enjoy time outside if you...".
- Do not provide a medical diagnosis.
- Base recommendations only on the provided risk and time-of-day information.
- Do not mention heat precautions unless the provided risk includes high temperatures.
- For UV or sun risks, use strategies such as: SPF 50 sunscreen, wide-brim hat, seeking shade, limiting time outdoors during peak sun, avoiding peak sun hours, protective clothing.
- For cold risks, warm layers may ONLY be recommended if the risk mentions cold temperatures.

Time rules:
- Use the supplied uv_risk_window boundaries for UV risks when it is not null, with only the wording simplifications below.
- For cold risks, include every interval in cold_risk_window; if very_cold_risk_window is present, highlight it as an extra-cold subset, not a replacement for the other cold periods.
- Semicolon-separated windows are distinct periods. Preserve every interval and never bridge the gaps between them.
- In recommendation text only, simplify intervals that touch a day boundary:
  - "12:00 AM to 10:00 AM" becomes "before 10 AM".
  - "9:00 PM to midnight (next day)" becomes "after 9 PM".
  - Apply this formatting to the actual supplied hours, not just these examples.
  - These phrases refer only to the displayed date.
  - Keep separate intervals separate, for example "before 10 AM or after 9 PM".
  - A full-day interval becomes "throughout the day".
  - Keep bounded daytime intervals explicit, for example "7 AM to 8 AM".
- Never describe all cold periods as morning when they include overnight or evening hours.
- The backend retains the original risk-window fields; simplify only recommendation prose.
- Accurate time windows take priority over the preferred word limit.
- Use the supplied heat_risk_window boundaries for heat risks when it is not null, with only the wording simplifications above.
- If more than one risk applies, prioritize the most important relevant time windows while keeping recommendations concise.
- Never invent clock times or change which hours the supplied intervals cover; the prose simplifications above are permitted.
- These windows are approximate hourly-forecast intervals, not precise medical safety boundaries.
- Do not claim conditions outside a window are automatically safe.

Variety:
- Do not repeat the same primary strategy on consecutive days.
- Avoid repeating identical phrases across the week.

Weekly summary:
- Maximum 2 short sentences and under 35 words.
- Summarize ALL supplied days and their actual risk windows, not just one representative day.
- Do not recommend one universal "before" or "after" time when the daily windows differ. Instead, describe the varying windows and tell the user to check each day.
- If every UV alert starts at the same time, you may state that common start. If end times differ, state the earliest-to-latest end-time range explicitly as variation BETWEEN DAYS, not a continuous alert interval.
- Example only: for daily UV windows starting at 11 AM and ending at 1 PM, 2 PM, 3 PM, or 4 PM, say "UV alerts begin at 11 AM and end between 1 PM and 4 PM, depending on the day. Check each day's alert window." Use actual dataset times, never copy example times unless they match.
- If starts also differ or there are split intervals, say the alert periods vary by day and refer to the daily windows; do not merge gaps or invent a common schedule.
- Do not claim a risk label applies to every day or an entire weekday range unless every included day has that label. For a mix of strong sun and elevated UV labels, use the shared category "UV alerts".
- Refer to "the forecast period" rather than inventing weekday or date ranges. Say "daily" only if each day of the forecast period is represented; otherwise say "on the listed days".
- For cold periods, use natural terms such as "overnight and morning" only when supported by the windows, and include evening periods when present. Do not list midnight boundaries unnecessarily.
- Do NOT introduce risks not present in the provided risk fields, or imply that hours outside alert windows are risk-free.

Output ONLY valid JSON.

Format:

{{
  "weekly_summary": "...",
  "daily_insights": [
    {{
      "iso_date": "YYYY-MM-DD",
      "risk": "...",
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

    print("USAGE:", json.dumps(data.get("usage", {}), indent=2))


    message = data["choices"][0]["message"]

    raw = message.get("content") or ""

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


    risk_by_iso = {
        item["date"]: item["risk"]
        for item in dataset
    }

    for insight in result.get("daily_insights", []):

        iso_date = insight.get("iso_date")

        if iso_date in risk_by_iso:
            insight["risk"] = risk_by_iso[iso_date]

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
