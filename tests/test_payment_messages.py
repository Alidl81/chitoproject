from itertools import count
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.bot import flow, worker
from app.bot.files import StoredUpload
from app.bot.payment import stage_job, stage_payload
from app.bot.transport import BotAdapter, ProviderError
from app.config import settings
from app.models import (
    AdminUser,
    Conversation,
    OutboxMessage,
    PaymentStage,
    Project,
    ProjectDelivery,
)
from app.security import digest_token
from app.web import admin


@pytest.mark.parametrize("platform", ["telegram", "bale"])
async def test_one_payment_message_through_review(db_context, monkeypatch, platform):
    db, maker = db_context
    monkeypatch.setattr(worker, "SessionLocal", maker)
    monkeypatch.setattr(settings, "payment_mode", "manual_card")
    monkeypatch.setattr(settings, "manual_payment_card", SecretStr("0" * 16))
    monkeypatch.setattr(settings, "manual_payment_holder", SecretStr("Demo"))
    monkeypatch.setattr(settings, "payment_archive_key", SecretStr("x" * 40))
    adapter = AsyncMock()
    adapter.send_preview_video.return_value = "video"
    adapter.send_message.side_effect = ["menu", "card", "retry", "new-menu", "restored", "password"]
    adapter.delete_message.return_value = True
    updates = count(100)

    async def dispatch():
        await db.commit()
        await worker.process_outbox_batch({platform: adapter})
        db.expire_all()
        assert not await db.scalar(select(OutboxMessage.id).where(OutboxMessage.status == "failed"))

    async def interact(text="", target="", action=""):
        uid = next(updates)
        message = {"chat": {"type": "private", "id": 42}, "message_id": target or uid}
        if action:
            update = {"callback_query": {"from": {"id": 42}, "message": message, "data": f"c:{action}:{payload}"}}
        else:
            update = {"message": {**message, "from": {"id": 42}, "text": text}}
        await flow.handle_update(db, platform, {**update, "update_id": uid}, adapter)
        await dispatch()

    await interact("/start")
    adapter.delete_message.assert_awaited_once_with("42", "100")
    adapter.delete_message.reset_mock()
    chat = await db.scalar(select(Conversation))
    project = Project(public_id="CP-TEST", title="تست", description="شرح", status="in_progress",
                      customer_id=chat.customer_id, conversation_id=chat.id, staged_payment=True)
    owner = AdminUser(username="test", password_hash="unused", role="owner")
    db.add_all([project, owner])
    await db.flush()
    delivery = ProjectDelivery(project_id=project.id, status="stage_reviewed")
    db.add(delivery)
    await db.flush()
    stage = PaymentStage(project_id=project.id, delivery_id=delivery.id, number=1, stage_count=2, title="نمونه",
                         amount_toman=50000, preview_key="a" * 32, archive_key="b" * 32)
    db.add(stage)
    await db.flush()
    payload, stage_id, owner_id = stage_payload(stage), stage.id, owner.id
    for key in (stage.preview_key, stage.archive_key):
        (settings.uploads_dir / key).write_bytes(b"file")
    await stage_job(db, chat, stage, "stage_video")
    await dispatch()
    await interact(target="video", action="pa")
    adapter.delete_message.assert_awaited_once_with("42", "video")
    assert "شماره کارت" in adapter.send_message.await_args.args[1]
    await interact(target="card", action="pe")
    assert adapter.edit_message_text.await_args.args[1] == "card"
    assert adapter.edit_message_text.await_args.args[3][0][0]["callback_data"] == f"c:pb:{payload}"
    await interact(target="card", action="pb")
    assert "شماره کارت" in adapter.edit_message_text.await_args.args[2]
    await interact(target="card", action="pe")
    monkeypatch.setattr(flow, "_download_team_document", AsyncMock(side_effect=ValueError))
    await interact("invalid")
    assert adapter.edit_message_text.await_args.args[1] == "card"

    async def receipt(key, target, decision):
        path = settings.uploads_dir / key
        path.write_bytes(b"pdf")
        upload = StoredUpload(key, "receipt.pdf", "application/pdf", "0" * 64, 3, path)
        monkeypatch.setattr(flow, "_download_team_document", AsyncMock(return_value=upload))
        await interact("upload")
        _, message_id, text, buttons = adapter.edit_message_text.await_args.args
        assert message_id == target and "در انتظار بررسی" in text and buttons == []
        monkeypatch.setattr(admin, "_guard", AsyncMock(return_value=(await db.get(AdminUser, owner_id), None)))
        await admin.review_stage_receipt(stage_id, None, db, decision=decision, amount_toman="50000",
                                         reference="TEST-001", reason="ناخوانا", receipt_token=digest_token(key))
        await dispatch()
        adapter.delete_message.assert_awaited_with("42", target)
        assert path.exists()

    assert adapter.send_message.await_count == 2
    await receipt("c" * 32, "card", "reject")
    assert "ناخوانا" in adapter.send_message.await_args.args[1]
    assert adapter.send_message.await_count == 3
    await interact("/start")
    adapter.delete_message.assert_any_await("42", "menu")
    adapter.delete_message.assert_any_await("42", "retry")
    await interact(target="new-menu", action="ps")
    assert "ناخوانا" in adapter.send_message.await_args.args[1]
    assert "شماره کارت" not in adapter.send_message.await_args.args[1]
    await interact(target="restored", action="pe")
    await receipt("d" * 32, "restored", "confirm")
    await dispatch()
    adapter.send_document.assert_awaited_once()
    assert "رمز فایل" in adapter.send_message.await_args.args[1]
    assert adapter.send_message.await_count == 6
    assert adapter.delete_message.await_count == 6
    assert (await db.scalar(select(Conversation))).ui_message_id == "new-menu"


async def test_unchanged_edit_does_not_send_a_duplicate():
    def unchanged(request):
        assert request.url.path.endswith("/editMessageText")
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: message is not modified"})

    adapter = BotAdapter("telegram", "test", "https://example.invalid", "")
    await adapter.close()
    async with httpx.AsyncClient(transport=httpx.MockTransport(unchanged)) as client:
        adapter.http = client
        await adapter.edit_message_text("42", "card", "same", [])


async def test_payment_retries_and_cleanup_fallback():
    adapter = AsyncMock()
    row = OutboxMessage(platform="telegram", chat_id="42", provider_message_id="card", body="stage_card")
    chat = Conversation(platform="telegram", chat_id="42", ui_message_id="menu")
    adapter.edit_message_text.side_effect = ProviderError("busy", retry_after=10)
    with pytest.raises(ProviderError):
        await worker._update_payment_message(adapter, row, "prompt", [])
    adapter.send_message.assert_not_awaited()
    adapter.delete_message.assert_not_awaited()

    adapter.edit_message_text.side_effect = ProviderError("missing", permanent=True)
    adapter.delete_message.return_value = True
    adapter.send_message.return_value = "replacement"
    assert await worker._update_payment_message(adapter, row, "prompt", []) == "replacement"
    adapter.send_message.assert_awaited_once()

    adapter.delete_message.side_effect = ProviderError("too old", permanent=True)
    adapter.edit_message_text.side_effect = None
    assert not await worker._clear_stage_message(adapter, row, chat)
    assert adapter.edit_message_text.await_args.args[-1] == []
    row.body, row.provider_message_id = "stage_video", "video"
    assert not await worker._clear_stage_message(adapter, row, chat)
    adapter.clear_keyboard.assert_awaited_once_with("42", "video")

    row.provider_message_id = "menu"
    adapter.delete_message.reset_mock()
    with pytest.raises(ProviderError):
        await worker._clear_stage_message(adapter, row, chat)
    adapter.delete_message.assert_not_awaited()
