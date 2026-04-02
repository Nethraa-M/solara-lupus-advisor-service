import os
import json
import requests
from datetime import datetime
from collections import defaultdict
import statistics
import re
from typing import Optional, List, Dict, Any, Mapping, DefaultDict, cast

# Default lupus environmental thresholds - we will get the uv sensitivity from user profile when we build
UV_RISK = 4
COLD_RISK = 32
VERY_COLD_RISK = COLD_RISK - 10
HOT_RISK = 85
LOW_CLOUD = 40


def get_openmeteo_weather(lat: float, lon: float, timeout: int = 10) -> Dict[str, Any]:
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
        return resp.json()
    except ValueError:
        raise RuntimeError(f"Open-Meteo returned non-JSON response: {resp.text[:200]}")


def reverse_geocode(lat: float, lon: float, timeout: int = 5) -> Dict[str, Any]:
    """Reverse-geocode lat/lon using BigDataCloud API.
    Returns a dict with keys: city, region, country, display_name. On error returns {"error": str}.
    """
    url = "https://api.bigdatacloud.net/data/reverse-geocode-client"
    params = {"latitude": lat, "longitude": lon, "localityLanguage": "en"}
    try:
        resp = requests.get(
            url, params=cast(Mapping[str, Any], params), timeout=timeout
        )
        resp.raise_for_status()
        data = resp.json()
        city = data.get("locality") or data.get("city")
        region = data.get("principalSubdivision")
        country = data.get("countryName")
        display = ", ".join(filter(None, [city, region, country]))
        return {
            "city": city,
            "region": region,
            "country": country,
            "display_name": display,
        }
    except Exception as e:
        return {"error": str(e)}


def get_location_label(lat: float, lon: float) -> str:
    """Return a 'City, State' label for lat/lon, falling back to 'lat,lon'."""
    try:
        geo = reverse_geocode(lat, lon)
        if isinstance(geo, dict) and not geo.get("error"):
            city = geo.get("city")
            state = geo.get("region")
            if city and state:
                return f"{city}, {state}"
            if geo.get("display_name"):
                parts = [p.strip() for p in geo["display_name"].split(",")]
                return ", ".join(parts[:2]) if len(parts) >= 2 else geo["display_name"]
    except Exception:
        pass
    return f"{lat},{lon}"


def _hour_to_slot(hour: int) -> str:
    """Convert an hour (0-23) to a human-readable time-of-day slot."""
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


def build_daily_summary(hourly: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Aggregate hourly Open-Meteo data into daily risk summaries. Returns a list of dicts."""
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
            daily[date]["cloud"].append(cloud[i])
        if temp and temp[i] is not None:
            daily[date]["temp"].append((temp[i], t))

    summary = []
    for date in sorted(daily.keys()):
        uv_pairs = [(v, t) for v, t in daily[date]["uv"] if v is not None]
        cloud_vals = [v for v in daily[date]["cloud"] if v is not None]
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
        if uv_max >= UV_RISK:
            risk_signals.append("uv_exposure")
        if temp_min <= VERY_COLD_RISK:
            risk_signals.append("very_cold")
        elif temp_min <= COLD_RISK:
            risk_signals.append("cold_stress")
        if temp_max >= HOT_RISK:
            risk_signals.append("heat_stress")
        if cloud_avg <= LOW_CLOUD and uv_max >= UV_RISK:
            risk_signals.append("direct_sun_exposure")

        summary.append(
            {
                "date": date,
                "uv_index": uv_max,
                "uv_max_time": uv_max_time,
                "temp_max_f": temp_max,
                "temp_max_time": temp_max_time,
                "temp_min_f": temp_min,
                "temp_min_time": temp_min_time,
                "cloud_cover_percent": cloud_avg,
                "risk_signals": risk_signals,
            }
        )
    return summary


def ask_groq(summary: List[Dict[str, Any]], city: str = "your area") -> Dict[str, Any]:
    url = "https://api.groq.com/openai/v1/chat/completions"

    headers = {
        "Authorization": f"Bearer {os.getenv('GROQ_API_KEY')}",
        "Content-Type": "application/json",
    }

    prompt = f"""
        You are a caring and supportive assistant helping people with lupus plan their week safely.

        The dataset below contains daily weather conditions and pre-computed risk signals for {city}.

        Fields:
        - uv_index: maximum daily UV index
        - uv_max_time: time of day when UV peaks (e.g., "midday", "early afternoon")
        - temp_max_f: maximum daily temperature (°F)
        - temp_max_time: time of day when temperature peaks (e.g., "early afternoon")
        - temp_min_f: minimum daily temperature (°F)
        - temp_min_time: time of day when temperature is lowest (e.g., "early morning")
        - cloud_cover_percent: average cloud cover (%)
        - risk_signals: environmental risks already detected by the system

        Risk signal meanings:
        - uv_exposure → elevated UV exposure
        - direct_sun_exposure → strong sun due to low cloud cover
        - cold_stress → cold temperatures that may trigger circulation issues
        - very_cold → severe cold temperatures
        - heat_stress → high temperature fatigue risk

        IMPORTANT RULES:
        - Use ONLY the provided risk_signals. Do NOT infer new risks from weather values.
        - Convert risk_signals into warm, natural language descriptions.
        - Never return raw signal names like "uv_exposure".
        - Do NOT list signals like "UV, cold, very cold".
        - Use a warm, supportive tone — patients may feel anxious about their condition.
        - Start recommendations with encouraging language (e.g., "You can enjoy time outside if you...").
        - If no significant risks exist on a day, do not include it in daily_insights.
        - If the whole week looks safe, set daily_insights to an empty array and weekly_summary to a positive, reassuring message.
        - Format dates as "Weekday, Mon DD" (e.g., "Thursday, Mar 12").
        - Do not include medical diagnosis.
        - Always include the max UV index and both min and max temperatures (°F) for each day in daily_insights.
        - Always return temp_max_f and temp_min_f as strings with the °F unit included (e.g., "35.5°F"). Never return them as plain numbers.


        Signal translation examples:
        uv_exposure → Elevated UV exposure
        direct_sun_exposure → Strong sun exposure due to clear skies
        cold_stress → cold temperatures that may affect circulation
        very_cold → Very cold temperatures
        heat_stress → High temperatures that may increase fatigue

        Combination rules:
        - If both cold_stress and very_cold occur, describe them simply as "very cold temperatures".
        - If multiple signals occur on a day, combine them into ONE warm, natural sentence.

        Cold wording rule:
        - If a day's risk_signals contains either "cold_stress" or "very_cold", refer to the issue as "cold morning temperatures" or "early-day cold conditions" (not just "cold temperatures").

        Advice rules:
        - Recommendations should be practical and lupus-friendly.
        - Recommendations should be lupus-specific and actionable, not generic.
        - Prefer advice such as: wear SPF 50 sunscreen, wear a wide-brim hat, avoid midday sun, dress in warm layers.
        - Avoid generic advice like "plan ahead" or "be careful".
        - Avoid extreme advice like "stay indoors".
        - Use the provided time-of-day fields (uv_max_time, temp_max_time, temp_min_time) to make advice time-specific.
          For example: "UV peaks at midday — apply SPF 50 before going out" or "Temperatures drop in the early morning, so layer up before heading out."
        - Do NOT mention raw time strings. Only use human slots: early morning, morning, midday, early afternoon, late afternoon, evening.
        
        Output rules:
        - Return an entry for every day that has non-empty `risk_signals` in the provided dataset; do not include days with no risks.
        - Keep each sentence under 18 words.
        - Also include an `iso_date` field for each `daily_insights` item with the format "YYYY-MM-DD".
        - Output ONLY a valid JSON object, no extra text.

        Format:

        {{
"weekly_summary": "Warm, short summary of the week's environmental conditions.",
"daily_insights": [
    {{
    "date": "Weekday, Mon DD",
    "iso_date": "YYYY-MM-DD",
    "risk": "Warm, plain-language explanation of the risk",
    "recommendation": "Encouraging, practical advice",
    "temp_max_f": "Max temperature as a string, e.g. 35.5°F",
    "uv_index": "Max UV index as a string, e.g. 5.0"
    }}
],
"general_tips": [
    "2-3 short, encouraging tips for the week"
]
}}

        Dataset:
        {json.dumps(summary, indent=2)}
    """

    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
    }

    resp = requests.post(url, headers=headers, json=payload)
    resp.raise_for_status()

    data = resp.json()

    raw = data["choices"][0]["message"]["content"]
    clean = re.sub(r"```json|```", "", raw).strip()
    clean = re.sub(r'("temp_max_f"\s*:\s*)([0-9.]+)(°F)', r'\1"\2\3"', clean)
    clean = re.sub(r'("temp_min_f"\s*:\s*)([0-9.]+)(°F)', r'\1"\2\3"', clean)
    clean = re.sub(r'("uv_index"\s*:\s*)([0-9.]+)(?!")', r'\1"\2"', clean)

    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        print("[groq] LLM returned invalid JSON preview:", (clean or "")[:500])
        return {"error": "LLM returned invalid JSON", "raw": clean}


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
    summary_item: Dict[str, Any], ai_item: Dict[str, Any]
) -> Dict[str, Any]:
    """Combine a summary (from build_daily_summary) and an AI daily_insight into a UI-ready dict."""
    s = summary_item or {}
    a = ai_item or {}
    temp_max = _format_temp_value(
        s.get("temp_max_f") if s.get("temp_max_f") is not None else a.get("temp_max_f")
    )
    temp_min = _format_temp_value(
        s.get("temp_min_f") if s.get("temp_min_f") is not None else a.get("temp_min_f")
    )
    uv = a.get("uv_index") or s.get("uv_index")
    uv_str = str(uv) if uv is not None else ""
    signals = s.get("risk_signals", [])
    emoji = signals_to_emoji(signals)
    risk = strip_emoji(a.get("risk", ""))
    recommendation = strip_emoji(a.get("recommendation", ""))
    s_date = s.get("date")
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
        "risk": risk,
        "recommendation": recommendation,
        "raw_signals": signals,
    }


def prepare_report_for_ui(
    summary: List[Dict[str, Any]], analysis: Dict[str, Any]
) -> Dict[str, Any]:
    """Return a copy of `analysis` where each daily_insight is augmented with summary data and UI fields.
    - `summary` is the list returned by `build_daily_summary()`.
    - `analysis` is the LLM result (weekly_summary, daily_insights, general_tips).
    """
    summary_by_iso: Dict[str, Dict[str, Any]] = {}
    md_map: Dict[str, Dict[str, Any]] = {}
    for s in summary or []:
        iso = s.get("date")
        if isinstance(iso, str):
            summary_by_iso[iso] = s
            try:
                md_map[datetime.fromisoformat(iso).strftime("%b %d")] = s
            except Exception:
                pass

    out: Dict[str, Any] = {
        "weekly_summary": strip_emoji(analysis.get("weekly_summary", "")),
        "daily_insights": [],
        "general_tips": [strip_emoji(t) for t in analysis.get("general_tips", [])],
    }

    for a in analysis.get("daily_insights", []):
        si: Optional[Dict[str, Any]] = summary_by_iso.get(a.get("iso_date", ""))
        if not si:
            m = re.search(r"[A-Za-z]{3} \d{1,2}", a.get("date", ""))
            if m:
                si = md_map.get(m.group(0))
        out["daily_insights"].append(prepare_daily_insight(si or {}, a))

    return out
