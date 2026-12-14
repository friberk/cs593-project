from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]

INDEX_HTML = "<!doctype html><title>MAGE</title>"
SECRET = "top secret outside the dist"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX_HTML)
    (dist / "assets" / "app-abc.js").write_text("console.log('mage')")
    (dist / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text(SECRET)
    return dist


@pytest.fixture
def spa_config(config: AppConfig, dist: Path) -> AppConfig:
    return replace(config, web_dist=dist)


async def test_client_routes_get_index_without_caching(
    make_client: MakeClient, spa_config: AppConfig
) -> None:
    client = make_client(spa_config)

    for path in ("/", "/repos/x/graph"):
        response = await client.get(path)

        assert response.status_code == 200
        assert response.text == INDEX_HTML
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"


async def test_hashed_assets_are_immutable(make_client: MakeClient, spa_config: AppConfig) -> None:
    response = await make_client(spa_config).get("/assets/app-abc.js")

    assert response.status_code == 200
    assert response.text == "console.log('mage')"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_other_files_in_dist_are_served_but_revalidated(
    make_client: MakeClient, spa_config: AppConfig
) -> None:
    response = await make_client(spa_config).get("/favicon.svg")

    assert response.text == "<svg/>"
    assert response.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    "path", ["/api/nope", "/api", "/api/", "/api/health/extra", "/api/health/"]
)
async def test_unknown_api_path_is_a_json_404(
    make_client: MakeClient, spa_config: AppConfig, path: str, method: str
) -> None:
    headers = {"Authorization": f"Bearer {spa_config.token}"}

    response = await make_client(spa_config, headers=headers).request(method, path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


async def test_known_api_path_with_the_wrong_method_is_a_405(
    make_client: MakeClient, spa_config: AppConfig
) -> None:
    headers = {"Authorization": f"Bearer {spa_config.token}"}

    response = await make_client(spa_config, headers=headers).delete("/api/health")

    assert response.status_code == 405


async def test_head_on_a_client_route_is_not_served(
    make_client: MakeClient, spa_config: AppConfig
) -> None:
    response = await make_client(spa_config).head("/repos/x")

    assert response.status_code == 405


async def test_symlinked_assets_folder_keeps_the_immutable_header(
    make_client: MakeClient, spa_config: AppConfig, dist: Path
) -> None:
    (dist / "static").mkdir()
    (dist / "static" / "chunk-1.js").write_text("export {}")
    (dist / "assets").rename(dist / "assets-real")
    (dist / "assets").symlink_to(dist / "static", target_is_directory=True)

    response = await make_client(spa_config).get("/assets/chunk-1.js")

    assert response.text == "export {}"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_unknown_api_path_still_needs_the_token(
    make_client: MakeClient, spa_config: AppConfig
) -> None:
    response = await make_client(spa_config).get("/api/nope")

    assert response.status_code == 401


@pytest.mark.parametrize(
    "path",
    [
        "/..%2fsecret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/%2e%2e/secret.txt",
        "/%2e%2e%2fsecret.txt",
        "/..%5csecret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/%2Fetc%2Fpasswd",
        "/%00",
        "/" + "a" * 5000,
    ],
)
async def test_files_outside_dist_are_never_served(
    make_client: MakeClient, spa_config: AppConfig, path: str
) -> None:
    response = await make_client(spa_config).get(path)

    assert SECRET not in response.text
    assert response.status_code in (200, 404)
    if response.status_code == 200:
        assert response.text == INDEX_HTML


async def test_symlinks_leading_outside_dist_are_never_served(
    make_client: MakeClient, spa_config: AppConfig, dist: Path
) -> None:
    (dist / "leak.txt").symlink_to(dist.parent / "secret.txt")

    response = await make_client(spa_config).get("/leak.txt")

    assert SECRET not in response.text


@pytest.mark.parametrize("missing", ["unset", "absent"])
async def test_missing_build_answers_503_with_the_build_hint(
    make_client: MakeClient, config: AppConfig, tmp_path: Path, missing: str
) -> None:
    web_dist = None if missing == "unset" else tmp_path / "no-such-dist"

    response = await make_client(replace(config, web_dist=web_dist)).get("/")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "The MAGE UI is not built. Run `pnpm -C apps/web build`."


async def test_token_exchange_works_before_the_ui_is_built(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config).get(f"/?token={config.token}")

    assert response.status_code == 303
    assert response.headers["location"] == "/"
