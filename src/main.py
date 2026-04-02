from fastapi import FastAPI
from fastapi.responses import JSONResponse
from src.models.location import Location
from src.service import lupus_weather_advisor as advisor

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
        weather = advisor.get_openmeteo_weather(location.latitude, location.longitude)
        hourly = weather.get("hourly", {})
        if not hourly:
            return JSONResponse(
                status_code=500, content={"error": "No hourly weather data available."}
            )

        summary = advisor.build_daily_summary(hourly)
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
