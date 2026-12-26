"""Every test session starts from a freshly built and seeded database.

The tables are dropped first, so this only ever touches a database whose name ends in `_test`.
Point TEST_DATABASE_URL at one to override the default.
"""

import os

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://fathom:fathom@localhost:5432/fathom_test"
)
if not TEST_DATABASE_URL.split("?")[0].endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL must name a database ending in _test: its tables are dropped")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL  # read when app.config is first imported

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.database import Base, engine
from app.main import app
from seed_mock_data import seed


@pytest_asyncio.fixture(scope="session", autouse=True)
async def database():
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await seed()
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def api():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as client:
        yield client
