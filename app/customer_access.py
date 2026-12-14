from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.checkout import checkout_url
from app.models import CustomerWebSession, now_utc
from app.security import digest_token, random_token


def customer_digest(token: str) -> str:
    return digest_token(f"customer-web:{token}")


async def customer_login_link(db: AsyncSession, customer_id: str) -> str:
    now = now_utc()
    await db.execute(delete(CustomerWebSession).where(
        CustomerWebSession.customer_id == customer_id,
        CustomerWebSession.expires_at <= now,
    ))
    token = random_token()
    db.add(CustomerWebSession(customer_id=customer_id, token_digest=customer_digest(token),
                              expires_at=now + timedelta(minutes=10)))
    return f"{checkout_url()}/account#{token}"
