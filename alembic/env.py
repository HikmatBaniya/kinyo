import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.models import Base

target_metadata = Base.metadata
VERSION_TABLE = "kinyo_alembic_version"  # the shared database also hosts another project's alembic_version


def include_object(obj, name, type_, reflected, compare_to):
    # Only manage Kinyo tables; leave every other project's tables untouched.
    if type_ == "table" and reflected and not name.startswith("kinyo_"):
        return False
    return True


def do_run(connection):
    context.configure(
        connection=connection, target_metadata=target_metadata, version_table=VERSION_TABLE,
        include_object=include_object, compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run():
    engine = create_async_engine(get_settings().database_url)
    async with engine.connect() as conn:
        await conn.run_sync(do_run)
    await engine.dispose()


asyncio.run(run())
