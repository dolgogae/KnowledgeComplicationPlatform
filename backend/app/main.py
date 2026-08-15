from fastapi import FastAPI
from pydantic import BaseModel

from app.config import get_settings


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


app = FastAPI(
    title="Group Brain API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)


@app.get("/healthz", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(status="ok", service="group-brain-api", environment=settings.environment)
