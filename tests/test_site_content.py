from datetime import timedelta

import httpx

from app.database import get_session
from app.main import app
from app.models import AdminSession, AdminUser
from app.permissions import Role
from app.security import digest_token, now_utc, random_token
from app.site_content import DEFAULTS
from app.web.common import COOKIE_NAME


async def test_public_site_content_and_admin_permissions(db_context):
    session, maker = db_context
    tokens = {}
    for role in (Role.MANAGER, Role.REVIEWER):
        admin = AdminUser(username=role.value, role=role.value, password_hash="unused")
        session.add(admin)
        await session.flush()
        raw, csrf = random_token(32), random_token(24)
        session.add(AdminSession(
            token_digest=digest_token(raw), admin_id=admin.id, csrf_token=csrf,
            session_version=admin.session_version, expires_at=now_utc() + timedelta(hours=1),
        ))
        tokens[role] = raw, csrf
    await session.commit()

    async def override_session():
        async with maker() as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            assert (await client.get("/site-content.json")).json() == DEFAULTS
            about = await client.get("/about")
            assert about.status_code == 200
            assert "پروژه‌های دانشجویی" in about.text
            contact = await client.get("/contact")
            assert contact.status_code == 200
            assert "تماس با چیتوپروژه" in contact.text
            assert (await client.get("/admin/site")).status_code == 303
            token, csrf = tokens[Role.REVIEWER]
            client.cookies.set(COOKIE_NAME, token, path="/admin")
            assert (await client.get("/admin/site")).status_code == 403
            assert (await client.post("/admin/site", data={"csrf_token": csrf})).status_code == 403

            token, csrf = tokens[Role.MANAGER]
            client.cookies.set(COOKIE_NAME, token, path="/admin")
            assert (await client.get("/admin/site")).status_code == 200
            assert (await client.post("/admin/site", data=DEFAULTS)).status_code == 403
            assert (await client.post("/admin/site", data={"csrf_token": csrf})).status_code == 422

            updated = "راهنمای جدید سفارش"
            response = await client.post("/admin/site", data={
                **DEFAULTS, "order_note": updated, "csrf_token": csrf, "unpublished": "discard this",
            })
            assert response.status_code == 303
            public = await client.get("/site-content.json")
            assert public.headers["cache-control"] == "no-store"
            assert public.json() == {**DEFAULTS, "order_note": updated}
            assert updated in (await client.get("/admin/site")).text
    finally:
        app.dependency_overrides.pop(get_session, None)
