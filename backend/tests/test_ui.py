"""The server can bring its own UI, so one container is enough."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest.fixture
def ui(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Fathom</title>")
    (tmp_path / "assets" / "index.js").write_text("run()")
    return tmp_path


async def test_ui_and_api_share_one_address(ui):
    async with AsyncClient(transport=ASGITransport(app=create_app(ui_dir=str(ui))), base_url="http://test") as client:
        page = await client.get("/", params={"run": "x"})
        assert (page.status_code, page.text) == (200, "<title>Fathom</title>")
        assert (await client.get("/assets/index.js")).text == "run()"
        assert (await client.get("/api/v1/health")).json() == {"status": "ok"}
        assert (await client.get("/api/v1/nothing")).status_code == 404


async def test_without_a_ui_the_root_says_it_is_healthy(api):
    assert (await api.get("http://test/")).json()["status"] == "healthy"
