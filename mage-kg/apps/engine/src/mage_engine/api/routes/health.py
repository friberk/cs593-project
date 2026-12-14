"""`GET /api/health`: aggregate component health, 503 when any component is down."""

from typing import Literal

from fastapi import APIRouter, Request, Response
from mage_core.health import HealthProbe, check_all
from pydantic import BaseModel

router = APIRouter()


class ComponentHealthOut(BaseModel):
    name: str
    ok: bool
    detail: str | None = None


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    components: list[ComponentHealthOut]


@router.get(
    "/health",
    operation_id="getHealth",
    tags=["health"],
    response_model=HealthOut,
    responses={503: {"model": HealthOut, "description": "One or more components are down"}},
)
async def get_health(request: Request, response: Response) -> HealthOut:
    probes: list[HealthProbe] = request.app.state.probes
    report = await check_all(probes)
    if not report.ok:
        response.status_code = 503
    return HealthOut(
        status="ok" if report.ok else "degraded",
        components=[
            ComponentHealthOut(name=c.name, ok=c.ok, detail=c.detail) for c in report.components
        ],
    )
