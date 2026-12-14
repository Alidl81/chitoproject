from __future__ import annotations

import asyncio
import logging
import re
import secrets
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy import update as sql_update
from sqlalchemy.exc import IntegrityError

from app.bot.flow import handle_update
from app.bot.operations import TERMINAL
from app.bot.payment import (
    PAYMENT_WINDOW,
    archive_password,
    asset_path,
    cancel_pending,
    card_holder,
    card_number,
    is_expired,
    owned_stage,
    stage_configured,
    stage_job,
    verified,
)
from app.bot.transport import BotAdapter, ProviderError, configured_adapters
from app.checkout import PRICE_LABELS
from app.config import settings
from app.database import SessionLocal
from app.models import (
    AdminUser,
    Conversation,
    ConversationFile,
    ConversationMessage,
    IncomingUpdate,
    OutboxMessage,
    PaymentStage,
    PollerLease,
    Project,
    ProjectDelivery,
    ProjectDeliveryFile,
    now_utc,
)
from app.order_resolution import fully_refunded
from app.permissions import has_permission
from app.web.common import format_local

logger = logging.getLogger("chitoproject.worker")
MAX_ATTEMPTS = 12
INBOX_LEASE = timedelta(minutes=5)
OUTBOX_LEASE = timedelta(minutes=3)
WORKER_LEASE = timedelta(seconds=90)
WORKER_LEASE_RETRY_SECONDS = 3


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _retry_seconds(attempts: int, retry_after: int | None = None) -> int:
    if retry_after is not None:
        return max(1, min(3600, retry_after))
    return min(900, 2 ** min(max(attempts, 1), 10))


async def _worker_lease(owner: str, *, release: bool = False) -> bool:
    async with SessionLocal() as session:
        row = await session.scalar(select(PollerLease).where(PollerLease.platform == "worker").with_for_update())
        now = now_utc()
        if release:
            if row and row.owner == owner:
                row.expires_at = now
                await session.commit()
            return True
        if row and _aware(row.expires_at) > now and row.owner != owner:
            return False
        if row is None:
            session.add(PollerLease(platform="worker", owner=owner, expires_at=now + WORKER_LEASE))
        else:
            row.owner = owner
            row.expires_at = now + WORKER_LEASE
        try:
            await session.commit()
            return True
        except IntegrityError:
            await session.rollback()
            return False


async def _worker_heartbeat(owner: str, stopping: asyncio.Event, lost: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            await asyncio.wait_for(stopping.wait(), timeout=25)
            return
        except TimeoutError:
            if not await _worker_lease(owner):
                lost.set()
                return


def _chat_key(payload: dict[str, Any]) -> str:
    callback = payload.get("callback_query") or {}
    message = callback.get("message") if isinstance(callback, dict) else None
    message = message or payload.get("message") or payload.get("edited_message") or {}
    chat = message.get("chat") if isinstance(message, dict) else {}
    return str(chat.get("id", "unknown"))


async def _claim_incoming(limit: int = 100) -> list[tuple[int, str, str, dict[str, Any]]]:
    now = now_utc()
    async with SessionLocal() as session:
        query = select(IncomingUpdate).where(
            or_(
                (IncomingUpdate.status == "pending") & (IncomingUpdate.next_attempt_at <= now),
                (IncomingUpdate.status == "processing") & (IncomingUpdate.lease_until.is_not(None)) & (IncomingUpdate.lease_until <= now),
            )
        ).order_by(IncomingUpdate.id).with_for_update(skip_locked=True).limit(limit)
        rows = list((await session.scalars(query)).all())
        batch = []
        for row in rows:
            row.status = "processing"
            row.lease_until = now + INBOX_LEASE
            row.attempts += 1
            batch.append((row.id, row.platform, row.update_id, row.payload))
        await session.commit()
        return batch


async def _process_update(item: tuple[int, str, str, dict[str, Any]], adapters: dict[str, BotAdapter]) -> bool:
    row_id, platform, update_id, payload = item
    adapter = adapters.get(platform)
    if adapter is None:
        await _defer_update(row_id, "connector_unavailable", 300)
        return False
    try:
        async with SessionLocal() as session:
            row = await session.get(IncomingUpdate, row_id)
            if not row or row.status != "processing":
                return False
            await handle_update(session, platform, payload, adapter)
            row.status = "done"
            row.processed_at = now_utc()
            row.lease_until = None
            row.payload = {}  # transcript is retained separately; discard raw provider metadata after processing
            row.last_error = None
            await session.commit()
        return True
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("update failed platform=%s update=%s error=%s", platform, update_id, type(exc).__name__)
        await _defer_update(row_id, type(exc).__name__)
        return False


async def _defer_update(row_id: int, error: str, delay: int | None = None) -> None:
    async with SessionLocal() as session:
        row = await session.get(IncomingUpdate, row_id)
        if not row:
            return
        row.last_error = error[:120]
        row.lease_until = None
        if row.attempts >= MAX_ATTEMPTS:
            row.status = "failed"
            row.payload = {}
        else:
            row.status = "pending"
            row.next_attempt_at = now_utc() + timedelta(seconds=delay or _retry_seconds(row.attempts))
        await session.commit()


async def process_incoming_batch(adapters: dict[str, BotAdapter]) -> int:
    batch = await _claim_incoming()
    if not batch:
        return 0
    groups: dict[tuple[str, str], list[tuple[int, str, str, dict[str, Any]]]] = defaultdict(list)
    for item in batch:
        groups[(item[1], _chat_key(item[3]))].append(item)
    semaphore = asyncio.Semaphore(settings.bot_worker_concurrency)
    processed = 0

    async def process_group(items: list[tuple[int, str, str, dict[str, Any]]]) -> int:
        nonlocal processed
        async with semaphore:
            local = 0
            for item in items:
                if await _process_update(item, adapters):
                    local += 1
            return local

    ordered_groups = []
    for items in groups.values():
        items.sort(key=lambda item: int(item[2]) if item[2].isdigit() else item[0])
        ordered_groups.append(items)
    results = await asyncio.gather(*(process_group(items) for items in ordered_groups), return_exceptions=True)
    for result in results:
        if isinstance(result, int):
            processed += result
        elif isinstance(result, Exception):
            logger.warning("inbox group failed error=%s", type(result).__name__)
    return processed


async def _claim_outbox(limit: int = 100) -> list[int]:
    now = now_utc()
    async with SessionLocal() as session:
        query = select(OutboxMessage).where(
            or_(
                (OutboxMessage.status == "pending") & (OutboxMessage.next_attempt_at <= now),
                (OutboxMessage.status == "processing") & (OutboxMessage.lease_until.is_not(None)) & (OutboxMessage.lease_until <= now),
            )
        ).order_by(OutboxMessage.force_send.desc(), OutboxMessage.id).with_for_update(skip_locked=True).limit(limit)
        rows = list((await session.scalars(query)).all())
        ids = []
        for row in rows:
            row.status = "processing"
            row.lease_until = now + OUTBOX_LEASE
            row.attempts += 1
            ids.append(row.id)
        await session.commit()
        return ids


async def _update_payment_message(adapter, row, text, keyboard):
    message_id = getattr(row, "provider_message_id", None)
    if message_id:
        try:
            await adapter.edit_message_text(row.chat_id, message_id, text, keyboard or [])
            return message_id
        except ProviderError as exc:
            if not exc.permanent or exc.retry_after:
                raise
            # A missing or no longer editable message needs a replacement.
            try:
                deleted = await adapter.delete_message(row.chat_id, message_id)
            except ProviderError as delete_error:
                if not delete_error.permanent or delete_error.retry_after:
                    raise
                deleted = False
            if not deleted:
                try:
                    await adapter.clear_keyboard(row.chat_id, message_id)
                except ProviderError as clear_error:
                    if not clear_error.permanent or clear_error.retry_after:
                        raise
    return await adapter.send_message(row.chat_id, text, keyboard)


async def _clear_stage_message(adapter, row, conversation) -> bool:
    message_id = row.provider_message_id
    if (not conversation or conversation.chat_id != row.chat_id or conversation.platform != row.platform
            or not message_id or message_id == conversation.ui_message_id
            or row.body not in {"stage_card", "stage_video"}):
        raise ProviderError("invalid_cleanup_target", permanent=True)
    try:
        if await adapter.delete_message(row.chat_id, message_id):
            return True
    except ProviderError as exc:
        if not exc.permanent or exc.retry_after:
            raise
    # Older messages may be editable but no longer deletable.
    if row.body == "stage_card":
        try:
            await adapter.edit_message_text(row.chat_id, message_id, "این پیام پرداخت دیگر فعال نیست.", [])
            return False
        except ProviderError as exc:
            if not exc.permanent or exc.retry_after:
                raise
    await adapter.clear_keyboard(row.chat_id, message_id)
    return False


async def _send_stage_job(db, adapter, row, conversation):
    stage_id, _, version = row.body.partition(":")
    pair = await owned_stage(db, conversation, stage_id, int(version), lock=False) if conversation and version.isdecimal() else None
    if not pair:
        raise ProviderError("stage_unavailable", permanent=True)
    stage, project = pair
    payload = row.body
    operation = row.operation
    if conversation.chat_id != row.chat_id or getattr(row, "platform", conversation.platform) != conversation.platform:
        raise ProviderError("stage_recipient_changed", permanent=True)
    if getattr(row, "provider_message_id", None) and row.provider_message_id == conversation.ui_message_id:
        raise ProviderError("invalid_payment_target", permanent=True)
    if operation == "stage_video" and stage.status == "preview_pending":
        keyboard = [[{"text": "عملکرد تأیید شد", "callback_data": f"c:pa:{payload}", "style": "success"}]]
        if stage.revision_requests < 2:
            keyboard[0].append({"text": "درخواست اصلاح", "callback_data": f"c:pr:{payload}"})
        else:
            keyboard.append([{"text": "پیگیری با پشتیبانی", "callback_data": "c:home"}])
        caption = f"مرحلهٔ {stage.number} از {stage.stage_count} · {stage.title}"
        if not stage.website_checkout:
            caption += f"\nمبلغ: {stage.amount_toman:,} تومان"
            if len(stage.amount_breakdown or {}) > 1:
                for key, label in PRICE_LABELS.items():
                    if stage.amount_breakdown.get(key):
                        caption += f"\n{label}: {stage.amount_breakdown[key]:,} تومان"
        return await adapter.send_preview_video(row.chat_id, asset_path(stage.preview_key), caption, keyboard)
    if operation == "stage_note" and not stage.website_checkout and stage.status in {"awaiting_payment", "receipt_pending"}:
        entry = await db.get(ConversationMessage, row.transcript_message_id) if row.transcript_message_id else None
        if not entry or entry.conversation_id != conversation.id or entry.direction != "outbound":
            raise ProviderError("stage_note_unavailable", permanent=True)
        return await _update_payment_message(adapter, row, entry.content, row.keyboard)
    if operation == "stage_card" and not stage.website_checkout and stage.status == "awaiting_payment" and stage_configured(conversation.platform, stage):
        if project.status != "in_progress" or await cancel_pending(db, project.id) or (stage.deadline and is_expired(stage)):
            raise ProviderError("payment_expired", permanent=True)
        card = card_number()
        deadline = stage.deadline or now_utc() + PAYMENT_WINDOW
        message_id = await _update_payment_message(
            adapter, row, f"مرحلهٔ {stage.number} · {project.public_id}\nمبلغ: {stage.amount_toman:,} تومان\nشماره کارت: {card}\nبه نام: {card_holder()}\nمهلت پرداخت: {format_local(deadline)} (به وقت تهران)",
            [[{"text": "کپی شماره کارت", "copy_text": {"text": card}}],
             [{"text": "ارسال رسید", "callback_data": f"c:pe:{payload}"}]],
        )
        if stage.deadline is None:
            stage.deadline = deadline
        return message_id
    if verified(stage) and project.status in {"in_progress", "completed"}:
        if await fully_refunded(db, stage.id):
            raise ProviderError("stage_refunded", permanent=True)
        if operation == "stage_zip":
            await adapter.send_document(row.chat_id, asset_path(stage.archive_key), f"project-stage-{stage.number}.zip",
                                        "application/zip", f"پرداخت تأیید شد. فایل رمزدار مرحلهٔ {stage.number} · {project.public_id}")
            await stage_job(db, conversation, stage, "stage_secret")
            return
        if operation == "stage_secret":
            archive = await db.scalar(select(OutboxMessage.id).where(
                OutboxMessage.dedupe_key == f"stage_zip:{payload}", OutboxMessage.status == "sent",
            ))
            if archive:
                password = archive_password(stage.id, stage.version)
                await adapter.send_message(
                    row.chat_id, f"رمز فایل: {password}\nفایل رو در 7-Zip باز کن، Extract رو بزن و رمز رو در کادر Password وارد کن.",
                    [[{"text": "کپی رمز", "copy_text": {"text": password}}]],
                )
                return
    raise ProviderError("stage_state_changed", permanent=True)


async def _dispatch_outbox(row_id: int, adapters: dict[str, BotAdapter]) -> bool:
    async with SessionLocal() as session:
        row = await session.get(OutboxMessage, row_id)
        if not row or row.status != "processing":
            return False
        conversation = await session.get(Conversation, row.conversation_id, with_for_update=row.use_as_ui)
        if row.use_as_ui:
            await session.refresh(row)
            if row.status != "processing":
                return False
        adapter = adapters.get(row.platform)
        if adapter is None:
            _defer_outbox(session, row, "connector_unavailable", 300, permanent=False)
            await session.commit()
            return False
        if row.operation in {"stage_video", "stage_card", "stage_note"}:
            # Serialize sends with receipt review. Re-read a claimed job in case the
            # customer or owner replaced it while it was waiting for this lock.
            await session.scalar(select(PaymentStage.id).where(
                PaymentStage.id == row.body.partition(":")[0],
            ).with_for_update())
            await session.refresh(row)
            if row.status != "processing":
                return False
        transcript = await session.get(ConversationMessage, row.transcript_message_id) if row.transcript_message_id else None
        try:
            message_id = row.provider_message_id
            operation = row.operation
            deleted = False
            if row.use_as_ui and conversation:
                if row.force_send:
                    operation = "send"
                    message_id = None
                elif conversation.ui_message_id:
                    operation = "edit"
                    message_id = conversation.ui_message_id
                else:
                    operation = "send"
                    message_id = None
            if row.dedupe_key.startswith("receipt-review:"):
                owner = await session.get(AdminUser, conversation.admin_id) if conversation and conversation.admin_id else None
                if (not owner or not owner.active or owner.role != "owner" or conversation.chat_id != row.chat_id
                        or conversation.platform != row.platform or str(owner.id) != row.dedupe_key.split(":")[1]):
                    raise ProviderError("receipt_owner_unavailable", permanent=True)
            if row.dedupe_key.startswith("deadline:"):
                project = await session.get(Project, row.dedupe_key.split(":")[1])
                member = await session.get(AdminUser, conversation.admin_id) if conversation and conversation.admin_id else None
                if (not project or project.archived_at or project.status in TERMINAL
                        or not member or not member.active or member.id != project.assigned_admin_id):
                    row.status, row.lease_until = "canceled", None
                    await session.commit()
                    return False
            if operation in {"stage_video", "stage_card", "stage_note"}:
                message_id = await _send_stage_job(session, adapter, row, conversation)
                row.provider_message_id = message_id
            elif operation == "stage_clear":
                deleted = await _clear_stage_message(adapter, row, conversation)
            elif operation == "ui_clear":
                if (not conversation or conversation.chat_id != row.chat_id or conversation.platform != row.platform
                        or not message_id or message_id == conversation.ui_message_id or row.body not in {"menu", "command"}):
                    raise ProviderError("invalid_cleanup_target", permanent=True)
                try:
                    deleted = await adapter.delete_message(row.chat_id, message_id)
                except ProviderError as exc:
                    if not exc.permanent or exc.retry_after:
                        raise
                if not deleted and row.body == "menu":
                    await adapter.clear_keyboard(row.chat_id, message_id)
            elif operation in {"stage_zip", "stage_secret"}:
                await _send_stage_job(session, adapter, row, conversation)
            elif operation == "send":
                sent_id = await adapter.send_message(row.chat_id, row.body, row.keyboard)
                message_id = sent_id
            elif operation == "document":
                archived = await session.scalar(select(ConversationFile).where(
                    ConversationFile.message_id == row.transcript_message_id,
                    ConversationFile.conversation_id == row.conversation_id,
                )) if transcript else None
                if not archived or not re.fullmatch(r"[a-f0-9]{32}", archived.stored_key):
                    raise ProviderError("missing_document", permanent=True)
                root = settings.uploads_dir.resolve()
                path = (root / archived.stored_key).resolve()
                if path.parent != root or not path.is_file():
                    raise ProviderError("missing_document", permanent=True)
                args = (row.chat_id, path, archived.original_name, archived.mime_type, row.body)
                options = {"keyboard": row.keyboard} if row.keyboard else {}
                message_id = await adapter.send_document(*args, **options)
            elif operation in {"final_file", "review_file"}:
                artifact = await session.get(ProjectDeliveryFile, (transcript.metadata_json or {}).get("delivery_file_id")) if transcript else None
                delivery = await session.get(ProjectDelivery, artifact.delivery_id) if artifact else None
                project = await session.get(Project, delivery.project_id) if delivery else None
                if not project or not conversation:
                    raise ProviderError("missing_delivery", permanent=True)
                if operation == "review_file":
                    reviewer = await session.get(AdminUser, conversation.admin_id) if conversation.admin_id else None
                    if (project.archived_at or delivery.status != "pending" or not reviewer or not reviewer.active
                            or not has_permission(reviewer.role, "projects.manage")):
                        raise ProviderError("review_not_allowed", permanent=True)
                elif (project.staged_payment or conversation.admin_id is not None or project.customer_id != conversation.customer_id
                      or project.conversation_id != row.conversation_id or project.status != "completed"
                      or delivery.status != "approved"):
                    raise ProviderError("unapproved_delivery", permanent=True)
                message_id = None
                if artifact.source_platform == row.platform and artifact.source_file_id:
                    try:
                        message_id = await adapter.reuse_document(row.chat_id, artifact.source_file_id, row.body)
                    except ProviderError as exc:
                        if not exc.permanent:
                            raise
                if not message_id:
                    root = settings.uploads_dir.resolve()
                    path = (root / artifact.stored_key).resolve()
                    if path.parent != root or not path.is_file() or not re.fullmatch(r"[a-f0-9]{32}", artifact.stored_key):
                        raise ProviderError("missing_document", permanent=True)
                    message_id = await adapter.send_document(
                        row.chat_id, path, artifact.original_name, artifact.mime_type, row.body,
                    )
            elif operation == "edit":
                if not message_id:
                    raise ProviderError("missing_edit_target", permanent=True)
                try:
                    await adapter.edit_message_text(row.chat_id, message_id, row.body, row.keyboard)
                except ProviderError as exc:
                    if not exc.permanent:
                        raise
                    sent_id = await adapter.send_message(row.chat_id, row.body, row.keyboard)
                    message_id = sent_id
                    operation = "send"
            elif operation == "review_del":
                message_id = transcript.provider_message_id if transcript else None
                if not message_id:
                    # The preview send may still be waiting for a provider retry.
                    original = await session.scalar(select(OutboxMessage).where(
                        OutboxMessage.transcript_message_id == row.transcript_message_id,
                        OutboxMessage.operation == "send",
                    ).limit(1))
                    if original and original.status in {"pending", "processing"}:
                        raise ProviderError("preview_send_pending", retry_after=15)
                elif not await adapter.delete_message(row.chat_id, message_id):
                    raise ProviderError("delete_not_confirmed", permanent=True)
            elif operation == "delete":
                if not message_id or not await adapter.delete_message(row.chat_id, message_id):
                    raise ProviderError("delete_not_confirmed", permanent=True)
            else:
                raise ProviderError("unknown_outbox_operation", permanent=True)

            row.status = "sent"
            row.sent_at = now_utc()
            row.lease_until = None
            row.last_error = None
            if row.use_as_ui and conversation and operation in {"send", "edit"}:
                conversation.ui_message_id = message_id
                row.provider_message_id = message_id
            if transcript and operation == "review_del" and message_id:
                transcript.deleted_from_chat = True
            if transcript and row.operation != "review_del":
                meta = dict(transcript.metadata_json or {})
                meta["delivery_status"] = "sent"
                transcript.metadata_json = meta
                if operation in {"send", "edit", "document", "final_file", "review_file", "stage_note"}:
                    if transcript.provider_message_id != message_id and message_id:
                        current_revision = await session.scalar(select(func.max(ConversationMessage.revision)).where(
                            ConversationMessage.conversation_id == transcript.conversation_id,
                            ConversationMessage.provider_message_id == message_id,
                            ConversationMessage.id != transcript.id,
                        ))
                        transcript.revision = int(current_revision or 0) + 1
                    transcript.provider_message_id = message_id
            if row.operation == "delete" or deleted:
                await session.execute(
                    sql_update(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == row.conversation_id,
                        ConversationMessage.provider_message_id == row.provider_message_id,
                    )
                    .values(deleted_from_chat=True)
                )
            await session.commit()
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            permanent = isinstance(exc, ProviderError) and exc.permanent
            retry_after = exc.retry_after if isinstance(exc, ProviderError) else None
            _defer_outbox(session, row, type(exc).__name__, _retry_seconds(row.attempts, retry_after), permanent=permanent)
            if transcript and row.operation != "review_del":
                meta = dict(transcript.metadata_json or {})
                meta["delivery_status"] = "failed" if permanent else "retrying"
                transcript.metadata_json = meta
            await session.commit()
            logger.info("outbox delivery failed platform=%s id=%s error=%s", row.platform, row.id, type(exc).__name__)
            return False


def _defer_outbox(session, row: OutboxMessage, error: str, delay: int, *, permanent: bool) -> None:
    row.last_error = error[:120]
    row.lease_until = None
    if permanent or row.attempts >= MAX_ATTEMPTS:
        row.status = "failed"
    else:
        row.status = "pending"
        row.next_attempt_at = now_utc() + timedelta(seconds=delay)


async def process_outbox_batch(adapters: dict[str, BotAdapter]) -> int:
    ids = await _claim_outbox()
    if not ids:
        return 0
    async with SessionLocal() as session:
        # Send /start first, even if expired menus or missing messages need cleanup.
        rows = list(await session.scalars(select(OutboxMessage).where(OutboxMessage.id.in_(ids)).order_by(
            OutboxMessage.force_send.desc(), OutboxMessage.id,
        )))
        groups: dict[tuple[str, str], list[int]] = defaultdict(list)
        for row in rows:
            groups[(row.platform, row.chat_id)].append(row.id)
    semaphore = asyncio.Semaphore(settings.bot_worker_concurrency)

    async def dispatch_group(group_ids: list[int]) -> int:
        async with semaphore:
            sent = 0
            for index, row_id in enumerate(group_ids):
                if await _dispatch_outbox(row_id, adapters):
                    sent += 1
                else:
                    async with SessionLocal() as session:
                        current = await session.get(OutboxMessage, row_id)
                        should_pause = bool(current and current.operation not in {"stage_clear", "ui_clear"}
                                            and current.status in {"pending", "processing"})
                        if should_pause:
                            await session.execute(
                                sql_update(OutboxMessage)
                                .where(OutboxMessage.id.in_(group_ids[index + 1:]),
                                       OutboxMessage.status == "processing")
                                .values(status="pending", lease_until=None,
                                        next_attempt_at=now_utc() + timedelta(seconds=2))
                            )
                            await session.commit()
                            break
                if index < len(group_ids) - 1:
                    row = next((item for item in rows if item.id == row_id), None)
                    cleanup = row and row.operation in {"delete", "ui_clear", "stage_clear"}
                    await asyncio.sleep(0.2 if cleanup else 1.05)
            return sent

    results = await asyncio.gather(*(dispatch_group(group) for group in groups.values()), return_exceptions=True)
    return sum(result for result in results if isinstance(result, int))


async def run_worker() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    adapters = configured_adapters()
    owner = secrets.token_urlsafe(18)
    try:
        acquired = await _worker_lease(owner)
        if not acquired:
            logger.info("worker lease is held; waiting for it to expire")
        while not acquired:
            await asyncio.sleep(WORKER_LEASE_RETRY_SECONDS)
            acquired = await _worker_lease(owner)
    except BaseException:
        for adapter in adapters.values():
            await adapter.close()
        raise
    stopping = asyncio.Event()
    lost = asyncio.Event()
    heartbeat = asyncio.create_task(_worker_heartbeat(owner, stopping, lost))
    logger.info("worker started concurrency=%s", settings.bot_worker_concurrency)
    try:
        while not lost.is_set():
            try:
                inbound = await process_incoming_batch(adapters)
                outbound = await process_outbox_batch(adapters)
                if inbound or outbound:
                    logger.info("worker batch processed incoming=%s outgoing=%s", inbound, outbound)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("worker cycle failed error=%s", type(exc).__name__)
            await asyncio.sleep(0.5)
    finally:
        stopping.set()
        await heartbeat
        await _worker_lease(owner, release=True)
        for adapter in adapters.values():
            await adapter.close()
