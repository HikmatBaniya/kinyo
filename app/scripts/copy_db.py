"""Copy every kinyo_ table from one Postgres database to another (used for the move to Supabase).

    python -m app.scripts.copy_db            # reads SRC_URL and DST_URL from the environment or .env

The destination must already have the schema (alembic upgrade head). Its kinyo_ tables are emptied first,
so the script can be re-run to take a fresh copy. The source is only read. The destination connection
must be able to bypass row-level security (Supabase's `postgres` user can).
"""
import asyncio
import os
import sys

import asyncpg
from dotenv import dotenv_values

from app.models import Base

SKIP = {"kinyo_alembic_version"}


def dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


async def main() -> int:
    env = {**dotenv_values(".env"), **os.environ}
    src_url, dst_url = env.get("SRC_URL") or env["DATABASE_URL"], env.get("DST_URL") or env["NEW_DIRECT_URL"]
    src = await asyncpg.connect(dsn(src_url), statement_cache_size=0)
    dst = await asyncpg.connect(dsn(dst_url), statement_cache_size=0)
    await src.execute("select set_config('app.bypass_rls', 'on', false)")  # read every tenant's rows
    await src.execute("set default_transaction_read_only = on")
    tables = [t for t in Base.metadata.sorted_tables if t.name not in SKIP]
    async with dst.transaction():
        await dst.execute("truncate " + ", ".join(t.name for t in tables) + " restart identity cascade")
        for t in tables:
            cols = [r["column_name"] for r in await dst.fetch(
                "select column_name from information_schema.columns where table_schema='public' and table_name=$1 order by ordinal_position", t.name)]
            quoted = ", ".join(f'"{c}"' for c in cols)
            rows = await src.fetch(f"select {quoted} from {t.name}")
            if rows:
                await dst.copy_records_to_table(t.name, records=[tuple(r) for r in rows], columns=cols)
            print(f"{t.name:32} {len(rows):>6}")
    bad = 0
    for t in tables:
        a, b = await src.fetchval(f"select count(*) from {t.name}"), await dst.fetchval(f"select count(*) from {t.name}")
        if a != b:
            bad += 1
            print("MISMATCH", t.name, a, b)
    print("counts match on every table" if not bad else f"{bad} tables differ")
    await src.close(); await dst.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
