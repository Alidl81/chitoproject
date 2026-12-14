from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.customer_access import customer_login_link
from app.database import get_session
from app.main import app
from app.models import Attachment, Conversation, Customer, OrderResolution, Project, ProjectEvent
from app.order_resolution import calculate_refund


@pytest.mark.asyncio
async def test_customer_link_is_one_use_and_order_edits_and_files_are_scoped(db_context, monkeypatch):
    session, maker = db_context
    origin = "https://shop.example.test"
    monkeypatch.setattr(settings, "checkout_base_url", origin)
    customer = Customer(display_name="علی")
    other = Customer(display_name="مینا")
    session.add_all((customer, other))
    await session.flush()
    conversation = Conversation(platform="telegram", chat_id="16", customer_id=customer.id)
    other_conversation = Conversation(platform="bale", chat_id="16", customer_id=other.id)
    session.add_all((conversation, other_conversation))
    await session.flush()
    project = Project(public_id="CP-OWNED", title="مدار آزمایشی", description="شرح اولیهٔ پروژه",
                      customer_id=customer.id, conversation_id=conversation.id)
    private = Project(public_id="CP-OTHER", title="عنوان خصوصی", description="شرح پروژهٔ خصوصی",
                      customer_id=other.id, conversation_id=other_conversation.id)
    session.add_all((project, private))
    link = await customer_login_link(session, customer.id)
    await session.commit()
    token = urlsplit(link).fragment
    path = "/account/projects/CP-OWNED"
    headers = {"Origin": origin}

    async def override_session():
        async with maker() as db:
            yield db

    app.dependency_overrides[get_session] = override_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url=origin) as owner,
            httpx.AsyncClient(transport=transport, base_url=origin) as stranger,
        ):
            assert (await stranger.get(path)).headers["location"] == "/account"
            assert (await stranger.post("/account/access", data={"token": token})).status_code == 403
            login = await owner.post("/account/access", data={"token": token}, headers=headers)
            assert login.headers["location"] == "/account"
            assert "Secure" in login.headers["set-cookie"]
            replay = await stranger.post("/account/access", data={"token": token}, headers=headers)
            assert replay.headers["location"] == "/account?login=expired"
            assert "عنوان خصوصی" not in (await owner.get("/account")).text
            assert (await owner.get("/account/projects/CP-OTHER")).status_code == 404
            form = (await owner.get(path)).text
            csrf = form.split('name="csrf" value="', 1)[1].split('"', 1)[0]
            body = {"csrf": csrf, "description": "شرح به‌روزشده از پنل مشتری", "deadline": "هفتهٔ آینده"}
            assert (await owner.post(path, data=body)).status_code == 403
            pdf = b"%PDF-1.7\nproject requirements"
            updated = await owner.post(path, data=body, headers=headers,
                                       files={"document": ("requirements.pdf", pdf, "application/pdf")})
            assert updated.headers["location"].endswith("=saved")
            file = await session.scalar(select(Attachment).where(Attachment.project_id == project.id))
            stored = f"{path}/files/{file.id}"
            assert (await stranger.get(stored)).status_code == 404
            assert (await owner.get(stored)).content == pdf
            await session.refresh(project)
            assert project.description == body["description"]
            assert await session.scalar(select(ProjectEvent.id).where(ProjectEvent.project_id == project.id))
            project.status = "in_progress"
            await session.commit()
            locked = await owner.post(path, data={**body, "description": "درخواست تغییر پس از شروع"}, headers=headers)
            assert locked.headers["location"].endswith("=locked")
            for _ in range(2):
                requested = await owner.post(path + "/resolution", data={"csrf": csrf}, headers=headers)
                assert requested.headers["location"].endswith("=resolution-saved#resolution")
            assert (await session.scalars(select(OrderResolution).where(OrderResolution.project_id == project.id))).one()
            assert "در انتظار بررسی" in (await owner.get(path)).text
            assert (await owner.post("/account/logout", data={"csrf": csrf}, headers=headers)).status_code == 303
            assert (await owner.get(path)).headers["location"] == "/account"
    finally:
        app.dependency_overrides.pop(get_session, None)


@pytest.mark.parametrize(("decision", "costs", "amount"), [
    ("full", 95_000, 100_000),
    ("started", 12_000, 88_000),
    ("started", 90_000, 75_000),
    ("part_delivered", 80_000, 50_000),
])
def test_refund_is_capped_by_published_policy_and_documented_cost(decision, costs, amount):
    assert calculate_refund(100_000, decision, costs) == amount
