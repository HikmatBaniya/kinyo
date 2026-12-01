"""python -m app.scripts.create_admin EMAIL PASSWORD "Full Name" """
import asyncio
import sys

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models import User


async def main(email: str, password: str, name: str):
    async with SessionLocal() as db:
        u = (await db.execute(select(User).where(User.email == email.lower()))).scalar_one_or_none()
        if u:
            u.is_platform_admin = True
        else:
            db.add(User(email=email.lower(), password_hash=hash_password(password), full_name=name, is_platform_admin=True))
        await db.commit()
    print("admin ready:", email)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "Platform Admin"))
