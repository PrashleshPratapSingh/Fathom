"""The migrations must build the same tables as the models, on new and on existing databases."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database import Base

BACKEND = Path(__file__).parent.parent
SERVER = make_url(os.environ["DATABASE_URL"])
DATABASE = SERVER.set(database="fathom_migrations_test")


@pytest.fixture
async def empty_database():
    admin = create_async_engine(SERVER, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {DATABASE.database}"))
        await conn.execute(text(f"CREATE DATABASE {DATABASE.database}"))
        yield
        await conn.execute(text(f"DROP DATABASE {DATABASE.database}"))
    await admin.dispose()


def alembic(*commands: str):
    """Run Alembic commands in one fresh process, because the settings are read once per process."""
    code = f"from alembic import command, config; c = config.Config('alembic.ini'); {'; '.join(commands)}"
    env = {**os.environ, "DATABASE_URL": DATABASE.render_as_string(hide_password=False)}
    done = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


async def test_migrations_build_the_schema_of_the_models(empty_database):
    alembic("command.upgrade(c, 'head')", "command.check(c)")


async def test_tables_the_server_already_made_do_not_break_the_upgrade(empty_database):
    """An updated server creates missing tables when it starts, maybe before anyone ran the migrations."""
    alembic("command.upgrade(c, '76c608de25f8')")
    engine = create_async_engine(DATABASE)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    alembic("command.upgrade(c, 'head')", "command.check(c)")
