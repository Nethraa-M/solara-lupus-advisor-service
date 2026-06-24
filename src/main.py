from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
from src.models.location import Location
from src.service import lupus_weather_advisor as advisor
from src.service import lupus_research_advisor as research_advisor

app = FastAPI()


@app.get("/health")
async def health() -> JSONResponse:
    """Health check endpoint. Based on
    https://inadarei.github.io/rfc-healthcheck/
    """
    return JSONResponse(
        status_code=200,
        content=dict(
            status="pass",
            description="Health of Lupus Advisor Service",
            links=dict(
                source_code="https://github.com/Nethraa-M/lupus-advisor-service",
            ),
        ),
    )


@app.post("/recommendation")
async def process_recommendation(location: Location) -> JSONResponse:
    try:
        # Try Open-Meteo first and fall back to WeatherAPI on rate limit
        try:
            weather = advisor.get_openmeteo_weather(
                location.latitude, location.longitude
            )
            hourly = weather.get("hourly", {})
            if not hourly:
                raise RuntimeError("No hourly weather data available.")
            summary = advisor.build_daily_summary_om(hourly)
        except Exception as e:
            is_rate_limit = (
                "rate limit" in str(e).lower()
                or "429" in str(e)
                or "too many requests" in str(e).lower()
                or (
                    hasattr(e, "response")
                    and getattr(e.response, "status_code", None) == 429
                )
            )
            if not is_rate_limit:
                raise
            print(
                "[/recommendation] Open-Meteo rate-limited — falling back to WeatherAPI"
            )
            weather = advisor.get_weatherapi_weather(
                location.latitude, location.longitude
            )
            forecastday = weather.get("forecast", {}).get("forecastday", [])
            if not forecastday:
                return JSONResponse(
                    status_code=500, content={"error": "No forecast data available."}
                )
            summary = advisor.build_daily_summary(forecastday)

        print("[/recommendation] summary before Groq:", summary)
        analysis = advisor.ask_groq(summary)
        if isinstance(analysis, dict) and analysis.get("error"):
            return JSONResponse(status_code=502, content=analysis)

        prepared = advisor.prepare_report_for_ui(summary, analysis)
        location_label = advisor.get_location_label(
            location.latitude, location.longitude
        )

        response = {
            "location": location_label,
            "ai_analysis": prepared,
        }

        return JSONResponse(status_code=200, content=response)
    except Exception as e:
        return JSONResponse(status_code=500, content=dict(msg=str(e)))


@app.get("/research-papers")
async def get_research_papers(
    page: int = Query(1, ge=1, description="Page number")
) -> JSONResponse:
    """
    Get research papers from database.
    """
    try:
        result = research_advisor.get_paginated_papers(page=page, page_size=20)
        return JSONResponse(status_code=200, content=result)
    except Exception as e:
        return JSONResponse(status_code=500, content=dict(msg=str(e)))
