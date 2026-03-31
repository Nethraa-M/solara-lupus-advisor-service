from fastapi import FastAPI
from fastapi.responses import JSONResponse
from src.models.location import Location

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
        print(f"location requested: {location}")
        return JSONResponse(
            status_code=200,
            content=dict(
                weekly_summary="Your weekly summary here",
                daily_insights=["Insight 1", "Insight 2"],
                general_tips=["Tip 1", "Tip 2"],
            ),
        )
    except Exception as e:
        print(str(e))
        return JSONResponse(status_code=500, content=dict(msg=str(e)))
