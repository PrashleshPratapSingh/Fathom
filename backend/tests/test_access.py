"""With FATHOM_API_KEY set, nobody gets in without the key."""

import pytest

from app.config import get_settings


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(get_settings(), "FATHOM_API_KEY", "test-key-1")
    return "test-key-1"


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic test-key-1"}, {"Authorization": "Bearer é"}])
async def test_requests_without_the_key_are_refused(api, key, header):
    raw = {name: value.encode() for name, value in header.items()}
    for method, path in [("GET", "/runs"), ("POST", "/traces/spans/batch"), ("POST", "/replays/claim")]:
        response = await api.request(method, path, headers=raw, json={} if method == "POST" else None)
        assert response.status_code == 401
        assert "key" in response.json()["detail"].lower()


async def test_the_key_opens_everything(api, key):
    assert (await api.get("/runs", headers={"Authorization": f"Bearer {key}"})).status_code == 200


async def test_health_needs_no_key(api, key):
    assert (await api.get("/health")).status_code == 200


async def test_browsers_can_ask_before_sending_the_key(api, key):
    """A preflight request never carries the key."""
    headers = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    assert (await api.request("OPTIONS", "/runs", headers=headers)).status_code == 200


async def test_without_a_configured_key_the_local_server_is_open(api):
    assert (await api.get("/runs")).status_code == 200
