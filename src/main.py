from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import time
import asyncio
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
    endpoint_start = time.time()
    # Resolve the city while weather and AI requests run in worker threads.
    location_task = asyncio.create_task(asyncio.to_thread(
        advisor.get_location_label, location.latitude, location.longitude
    ))
    try:
        print(f"recommendation Location - Latitude: {location.latitude}, Longitude: {location.longitude}")
        
        uv_sensitivity = location.uv_sensitivity if location.uv_sensitivity is not None else 4
        cold_threshold = location.cold_threshold if location.cold_threshold is not None else 32
        heat_threshold = location.heat_threshold if location.heat_threshold is not None else 85
        
        print(f"recommendation Thresholds - UV: {uv_sensitivity}, Cold: {cold_threshold}°F, Heat: {heat_threshold}°F")
        
        # Try Open-Meteo first and fall back to WeatherAPI on rate limit
        try:
            om_start = time.time()
            weather = await asyncio.to_thread(
                advisor.get_openmeteo_weather, location.latitude, location.longitude
            )
            hourly = weather.get("hourly", {})
            if not hourly:
                raise RuntimeError("No hourly weather data available.")
            summary = advisor.build_daily_summary_om(
                hourly,
                uv_risk=uv_sensitivity,
                cold_risk=cold_threshold,
                hot_risk=heat_threshold
            )
            print(f"TOTAL Open Meteo flow: {time.time() - om_start:.2f}s")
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
                "recommendation Open-Meteo rate-limited — falling back to WeatherAPI"
            )
            wa_start = time.time()
            weather = await asyncio.to_thread(
                advisor.get_weatherapi_weather, location.latitude, location.longitude
            )
            forecastday = weather.get("forecast", {}).get("forecastday", [])
            if not forecastday:
                return JSONResponse(
                    status_code=500, content={"error": "No forecast data available."}
                )
            summary = advisor.build_daily_summary(
                forecastday,
                uv_risk=uv_sensitivity,
                cold_risk=cold_threshold,
                hot_risk=heat_threshold
            )
            print(f"TOTAL WeatherAPI flow: {time.time() - wa_start:.2f}s")

        print("recommendation summary before Together AI:", summary)
        
        try:
            analysis = await asyncio.to_thread(advisor.togetherai, summary)
            print("recommendation analysis from Together AI:", analysis)
        except Exception as e:
            print(f"ERROR in togetherai: {e}")
            import traceback
            traceback.print_exc()
            raise
        
        if isinstance(analysis, dict) and analysis.get("error"):
            return JSONResponse(status_code=502, content=analysis)

        try:
            prepared = advisor.prepare_report_for_ui(summary, analysis)
            print("recommendation prepared report:", prepared)
        except Exception as e:
            print(f"ERROR in prepare_report_for_ui: {e}")
            import traceback
            traceback.print_exc()
            raise
        
        try:
            location_label = await location_task
            print(f"recommendation location_label: {location_label}")
        except Exception as e:
            print(f"ERROR in get_location_label: {e}")
            import traceback
            traceback.print_exc()
            raise

        response = {
            "location": location_label,
            "ai_analysis": prepared,
        }

        print(f"TOTAL /recommendation endpoint: {time.time() - endpoint_start:.2f}s")
        return JSONResponse(status_code=200, content=response)
    except Exception as e:
        print(f"FINAL ERROR in /recommendation: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content=dict(msg=str(e)))
    finally:
        # Consume task errors on early returns; an already-running HTTP call
        # still finishes under the service's existing request timeout.
        if not location_task.done():
            location_task.cancel()
        await asyncio.gather(location_task, return_exceptions=True)


@app.get("/research-papers")
async def get_research_papers(
    page: int = Query(1, ge=1, description="Page number"),
    search: str = Query("", description="Search query for title, abstract, and tags")
) -> JSONResponse:
    """
    Get research papers from database.
    """
    try:
        result = research_advisor.get_paginated_papers(page=page, page_size=20, search=search)
        return JSONResponse(status_code=200, content=result)
    except Exception as e:
        return JSONResponse(status_code=500, content=dict(msg=str(e)))
