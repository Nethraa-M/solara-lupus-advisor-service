from fastapi import FastAPI
from fastapi.responses import JSONResponse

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
