from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_session
from app.site_content import FIELDS, read_site_content, save_site_content
from app.web.admin import _guard, _page
from app.web.common import redirect, render

router = APIRouter()
PATH = "/admin/site"
PERMISSION = "site.manage"


@router.get("/policies", include_in_schema=False)
async def public_policies(request: Request):
    return render(request, "policies.html", business_address=settings.business_address,
                  business_postal_code=settings.business_postal_code, business_phone=settings.business_phone)


@router.get("/about", include_in_schema=False)
async def public_about(request: Request):
    return render(request, "about.html")


@router.get("/contact", include_in_schema=False)
async def public_contact(request: Request):
    return render(request, "contact.html", business_address=settings.business_address,
                  business_postal_code=settings.business_postal_code, business_phone=settings.business_phone)


@router.get("/site-content.json", include_in_schema=False)
async def public_content() -> JSONResponse:
    content = await run_in_threadpool(read_site_content)
    return JSONResponse(content, headers={"Cache-Control": "no-store"})


@router.get(PATH)
@router.post(PATH)
async def edit_site(request: Request, db: AsyncSession = Depends(get_session)):
    updating = request.method == "POST"
    guard = await _guard(request, db, PERMISSION, post=updating)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    error = ""
    if updating:
        form = await request.form()
        values = {key: str(form.get(key, "")).strip() for key in FIELDS}
        if all(value and len(value) <= FIELDS[key][1] for key, value in values.items()):
            await run_in_threadpool(save_site_content, values)
            return redirect(PATH + "?saved=1")
        error = "همهٔ فیلدها را در محدودهٔ طول تعیین‌شده پر کنید."
    else:
        values = await run_in_threadpool(read_site_content)
    return _page(
        request, "site_content.html", admin, auth,
        status_code=422 if error else 200, fields=FIELDS, values=values, error=error,
        notice_text="محتوای سایت ذخیره شد." if not updating and request.query_params.get("saved") else "",
    )
