"""Reset trace data and load mock runs in a development database."""

import argparse
import asyncio

from sqlalchemy import delete

from app.database import engine
from app.models import Evaluation, TraceRun, TraceSpan
from seed_mock_data import seed


async def reset_and_seed():
    async with engine.begin() as conn:
        for model in (Evaluation, TraceSpan, TraceRun):
            await conn.execute(delete(model))
    await seed()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", action="store_true", help="Delete all trace data")
    if not parser.parse_args().confirm:
        parser.error("Pass --confirm to delete all trace data before seeding")
    asyncio.run(reset_and_seed())
