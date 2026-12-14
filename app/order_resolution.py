from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OrderResolution, PaymentStage

TERMS_VERSION = "2026-12-11"
REFUND_CAPS = {"full": 0, "started": 25, "part_delivered": 50}
REFUND_LABELS = {
    "full": "بازپرداخت کامل",
    "started": "کار آغاز شده و هنوز تحویل نشده",
    "part_delivered": "بخشی از خروجی تحویل شده",
}
RESOLUTION_STATUSES = {
    "pending": "در انتظار بررسی",
    "approved": "مبلغ تأیید شد",
    "refunded": "بازپرداخت ثبت شد",
    "canceled": "سفارش لغو شد",
    "closed": "بررسی لغو پایان یافت",
}


def calculate_refund(amount: int, decision: str, approved_costs: int) -> int:
    if amount <= 0 or approved_costs < 0 or decision not in REFUND_CAPS:
        raise ValueError("invalid refund calculation")
    return amount - min(approved_costs, amount * REFUND_CAPS[decision] // 100)


def full_refund_condition():
    return select(OrderResolution.id).where(
        OrderResolution.stage_id == PaymentStage.id, OrderResolution.status == "refunded",
        OrderResolution.refund_toman >= PaymentStage.amount_toman,
    ).exists()


async def fully_refunded(db: AsyncSession, stage_id: str) -> bool:
    return bool(await db.scalar(select(PaymentStage.id).where(
        PaymentStage.id == stage_id, full_refund_condition(),
    )))
