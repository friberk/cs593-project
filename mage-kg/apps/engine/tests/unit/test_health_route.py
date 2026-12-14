from collections.abc import Callable

import httpx
from mage_core.health import HealthProbe
from mage_core.testing.health import FakeHealthProbe
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]


def _bearer(config: AppConfig) -> dict[str, str]:
    return {"Authorization": f"Bearer {config.token}"}


async def test_health_200_when_ok(make_client: MakeClient, config: AppConfig) -> None:
    probes: list[HealthProbe] = [FakeHealthProbe("sqlite"), FakeHealthProbe("git")]
    client = make_client(config, probes, headers=_bearer(config))

    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "components": [
            {"name": "sqlite", "ok": True, "detail": None},
            {"name": "git", "ok": True, "detail": None},
        ],
    }


async def test_openapi_documents_200_and_503_for_health(
    make_client: MakeClient, config: AppConfig
) -> None:
    client = make_client(config, headers=_bearer(config))

    schema = (await client.get("/api/openapi.json")).json()

    operation = schema["paths"]["/api/health"]["get"]
    assert operation["operationId"] == "getHealth"
    for status in ("200", "503"):
        ref = operation["responses"][status]["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/HealthOut"


async def test_health_503_when_degraded(make_client: MakeClient, config: AppConfig) -> None:
    probes: list[HealthProbe] = [
        FakeHealthProbe("sqlite"),
        FakeHealthProbe("git", ok=False, detail="timeout"),
    ]
    client = make_client(config, probes, headers=_bearer(config))

    response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "components": [
            {"name": "sqlite", "ok": True, "detail": None},
            {"name": "git", "ok": False, "detail": "timeout"},
        ],
    }
