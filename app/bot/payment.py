"""Versioned payment and private delivery for Telegram, Bale and the customer portal."""

import hashlib
import hmac
import re
import shutil
from datetime import UTC, timedelta
from pathlib import Path
from uuid import uuid4

import pyzipper
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.files import StoredUpload, UploadRejected, safe_filename
from app.bot.operations import enqueue_text, member_chat
from app.checkout import merchant, website_enabled
from app.config import settings
from app.models import (
    AdminUser,
    Conversation,
    ConversationMessage,
    OrderResolution,
    OutboxMessage,
    PaymentStage,
    Project,
    ProjectDeliveryFile,
    ProjectEvent,
    now_utc,
)

PAYMENT_WINDOW = timedelta(hours=6)
MAX_PACKAGE_BYTES = 45_000_000
REVISIONS_PER_STAGE = 2


def card_number() -> str | None:
    setting = settings.manual_payment_card
    value = re.sub(r"[ -]", "", setting.get_secret_value().strip()) if setting else ""
    return value if re.fullmatch(r"[0-9]{16}", value) else None


def card_holder() -> str:
    value = settings.manual_payment_holder
    return value.get_secret_value().strip() if value else ""


def configured_for(platform: str) -> bool:
    if settings.payment_mode == "manual_card":
        return stage_configured_for_card(platform)
    return bool(merchant()) and website_enabled() and archive_ready(platform)


def archive_ready(platform: str) -> bool:
    key = settings.payment_archive_key
    return platform in {"telegram", "bale"} and bool(
        key and len(key.get_secret_value().encode()) >= 32
    )


def stage_configured_for_card(platform: str) -> bool:
    return settings.payment_mode == "manual_card" and archive_ready(platform) and bool(card_number() and card_holder())


def stage_configured(platform: str, stage: PaymentStage) -> bool:
    if stage.website_checkout:
        return settings.payment_mode == "zarinpal" and settings.zarinpal_enabled and website_enabled() and archive_ready(platform)
    return stage_configured_for_card(platform)


def verified(stage: PaymentStage) -> bool:
    reference = stage.gateway_reference if stage.website_checkout else stage.bank_reference
    return bool(stage.status == "paid" and stage.verified_at and reference)


async def cancel_pending(db: AsyncSession, project_id: str) -> bool:
    return bool(await db.scalar(select(OrderResolution.id).where(
        OrderResolution.project_id == project_id, OrderResolution.stage_id.is_(None),
        OrderResolution.status == "pending",
    ).limit(1)))


async def submit_receipt(db: AsyncSession, project: Project, stage: PaymentStage, document: StoredUpload) -> None:
    # Called with the stage and project locked and the customer's identity checked.
    if (stage.project_id != project.id or not project.staged_payment or project.status != "in_progress"
            or project.archived_at or stage.website_checkout or stage.status != "awaiting_payment"
            or not stage.deadline or document.mime_type not in {"image/png", "image/jpeg", "image/webp", "application/pdf"}):
        document.path.unlink(missing_ok=True)
        raise UploadRejected("invalid receipt")
    stage.receipt_key = document.stored_key
    stage.status = "receipt_pending"
    project.updated_at = now_utc()
    customer = await db.get(Conversation, project.conversation_id)
    if customer and customer.customer_id == project.customer_id and customer.admin_id is None:
        await stage_screen(db, customer, stage, f"رسید مرحلهٔ {stage.number} ثبت شد و در انتظار بررسیه.")
    db.add(ProjectEvent(project_id=project.id, actor_type="customer", actor_id=project.customer_id,
                        event_type="stage_receipt", note=f"رسید مرحلهٔ {stage.number} برای بررسی ثبت شد.", private=True))
    owners = await db.scalars(select(AdminUser).where(AdminUser.active.is_(True), AdminUser.role == "owner"))
    for owner in owners:
        chat = await member_chat(db, owner, "telegram")
        if not chat:
            continue
        url = f"{settings.public_base_url.rstrip('/')}/admin/projects/{project.id}#payments"
        await enqueue_text(
            db, chat, f"رسید جدید · {project.public_id} · مرحلهٔ {stage.number}\nمبلغ مورد انتظار {stage.amount_toman:,} تومان",
            f"receipt-review:{owner.id}:{document.stored_key}",
            keyboard=[[{"text": "بررسی رسید در پنل", "url": url}]] if url.startswith("https://") else None,
        )


def asset_path(key: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("invalid asset")
    root = settings.uploads_dir.resolve()
    path = root / key
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing asset")
    return path


def archive_password(stage_id: str, version: int) -> str:
    key = settings.payment_archive_key
    if not key or len(key.get_secret_value().encode()) < 32:
        raise ValueError("archive key unavailable")
    return hmac.new(key.get_secret_value().encode(), f"stage-archive:{stage_id}:{version}".encode(),
                    hashlib.sha256).hexdigest()[:24]


def create_encrypted_archive(stage_id: str, version: int, files: list[ProjectDeliveryFile]) -> str:
    if not files or sum(file.size_bytes for file in files) > MAX_PACKAGE_BYTES - 100_000:
        raise ValueError("invalid package size")
    key = uuid4().hex
    path = settings.uploads_dir.resolve() / key
    try:
        with path.open("xb") as output:
            path.chmod(0o600)
            with pyzipper.AESZipFile(output, "w", compression=pyzipper.ZIP_DEFLATED,
                                     encryption=pyzipper.WZ_AES) as package:
                package.setpassword(archive_password(stage_id, version).encode())
                package.setencryption(pyzipper.WZ_AES, nbits=256)
                for index, file in enumerate(files, 1):
                    name = f"{index:02d}-{safe_filename(file.original_name)}"
                    with asset_path(file.stored_key).open("rb") as source, package.open(name, "w") as entry:
                        shutil.copyfileobj(source, entry, length=128 * 1024)
        if path.stat().st_size > MAX_PACKAGE_BYTES:
            raise ValueError("package too large")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return key


def is_expired(stage: PaymentStage) -> bool:
    if not stage.deadline:
        return True
    deadline = stage.deadline
    return (deadline if deadline.tzinfo else deadline.replace(tzinfo=UTC)) <= now_utc()


def stage_payload(stage: PaymentStage) -> str:
    return f"{stage.id}:{stage.version}"


async def owned_stage(db: AsyncSession, chat: Conversation, stage_id: str, version: int, *, lock: bool = True):
    if chat.platform not in {"bale", "telegram"} or not chat.customer_id or chat.admin_id is not None:
        return None
    query = select(PaymentStage, Project).join(Project, Project.id == PaymentStage.project_id).where(
        PaymentStage.id == stage_id, PaymentStage.version == version, Project.staged_payment.is_(True),
        Project.customer_id == chat.customer_id, Project.conversation_id == chat.id,
        Project.archived_at.is_(None), Project.status.not_in(("declined", "canceled")),
    )
    if lock:
        query = query.with_for_update(of=PaymentStage)
    return (await db.execute(query)).one_or_none()


async def _stage_message(db: AsyncSession, chat: Conversation, stage: PaymentStage, operation: str) -> OutboxMessage | None:
    return await db.scalar(select(OutboxMessage).where(
        OutboxMessage.dedupe_key == f"{operation}:{stage_payload(stage)}",
        OutboxMessage.conversation_id == chat.id, OutboxMessage.platform == chat.platform,
        OutboxMessage.chat_id == chat.chat_id,
    ).with_for_update())


async def _cancel_unsent_note(db: AsyncSession, row: OutboxMessage) -> None:
    if row.operation == "stage_note" and row.status in {"pending", "processing"} and row.transcript_message_id:
        entry = await db.get(ConversationMessage, row.transcript_message_id)
        if entry and entry.conversation_id == row.conversation_id:
            entry.metadata_json = {**(entry.metadata_json or {}), "delivery_status": "canceled"}


async def dismiss_stage_message(db: AsyncSession, chat: Conversation, stage: PaymentStage, operation: str) -> None:
    """Retire only a bot-owned preview or payment prompt, never a delivery or the main menu."""
    if operation not in {"stage_video", "stage_card"}:
        raise ValueError("not a transient stage message")
    row = await _stage_message(db, chat, stage, operation)
    if not row:
        return
    await _dismiss_stage_row(db, chat, row)


async def dismiss_visible_stages(db: AsyncSession, chat: Conversation) -> None:
    """Close already displayed prompts on /start. Keep new notifications and deliveries queued."""
    rows = await db.scalars(select(OutboxMessage).where(
        OutboxMessage.conversation_id == chat.id, OutboxMessage.platform == chat.platform,
        OutboxMessage.chat_id == chat.chat_id, OutboxMessage.status == "sent",
        OutboxMessage.operation.in_(("stage_video", "stage_card", "stage_note")),
        OutboxMessage.provider_message_id.is_not(None),
    ).with_for_update(skip_locked=True))
    for row in rows:
        await _dismiss_stage_row(db, chat, row)


async def _dismiss_stage_row(db: AsyncSession, chat: Conversation, row: OutboxMessage) -> None:
    operation = "stage_video" if row.operation == "stage_video" else "stage_card"
    await _cancel_unsent_note(db, row)
    row.status, row.lease_until = "canceled", None
    message_id = row.provider_message_id
    row.provider_message_id = None
    if message_id and message_id != chat.ui_message_id:
        db.add(OutboxMessage(
            dedupe_key=f"clear:{row.id}:{message_id}", platform=chat.platform, chat_id=chat.chat_id,
            conversation_id=chat.id, operation="stage_clear", provider_message_id=message_id, body=operation,
        ))


async def restore_receipt_notice(db: AsyncSession, chat: Conversation, stage: PaymentStage) -> bool:
    """Reopen the retry notice after /start without prompting a second payment."""
    row = await _stage_message(db, chat, stage, "stage_card")
    if not row or row.operation != "stage_note" or not row.transcript_message_id:
        return False
    retry = f"c:pe:{stage_payload(stage)}"
    if not any(button.get("callback_data") == retry for line in row.keyboard or [] for button in line):
        return False
    entry = await db.get(ConversationMessage, row.transcript_message_id)
    if not entry or entry.conversation_id != chat.id or entry.direction != "outbound":
        return False
    await stage_screen(db, chat, stage, entry.content, row.keyboard)
    return True


async def stage_screen(db: AsyncSession, chat: Conversation, stage: PaymentStage,
                       text: str | None = None, keyboard=None) -> None:
    """One reusable payment message per conversation, stage and revision.

    The card itself is rendered only when sending and never stored in the transcript.
    """
    row = await _stage_message(db, chat, stage, "stage_card")
    if row is None:
        row = OutboxMessage(
            dedupe_key=f"stage_card:{stage_payload(stage)}", platform=chat.platform, chat_id=chat.chat_id,
            conversation_id=chat.id, body=stage_payload(stage),
        )
        db.add(row)
    else:
        await _cancel_unsent_note(db, row)
    row.operation = "stage_note" if text else "stage_card"
    row.keyboard = keyboard
    row.transcript_message_id = None
    row.status, row.attempts, row.next_attempt_at = "pending", 0, now_utc()
    row.lease_until, row.last_error, row.sent_at = None, None, None
    if text:
        entry = ConversationMessage(conversation_id=chat.id, direction="outbound", actor_label="پرداخت",
                                    content=text, metadata_json={"delivery_status": "queued"})
        db.add(entry)
        await db.flush()
        row.transcript_message_id = entry.id


async def stage_job(db: AsyncSession, chat: Conversation, stage: PaymentStage, operation: str) -> None:
    if operation == "stage_card":
        await stage_screen(db, chat, stage)
        return
    key = f"{operation}:{stage_payload(stage)}"
    old = await _stage_message(db, chat, stage, operation)
    if old:
        if operation == "stage_video" and old.status == "sent":
            await dismiss_stage_message(db, chat, stage, operation)
        if old.status in {"failed", "canceled"} or (old.status == "sent" and operation in {"stage_zip", "stage_secret"}):
            old.status, old.attempts, old.next_attempt_at = "pending", 0, now_utc()
        return
    db.add(OutboxMessage(
        dedupe_key=key, platform=chat.platform, chat_id=chat.chat_id, conversation_id=chat.id,
        operation=operation, body=stage_payload(stage),
    ))
