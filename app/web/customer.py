import hmac
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.files import UploadRejected, save_document
from app.bot.flow import MAX_FILES_PER_PROJECT, MAX_TEXT_CHARS, STATUS_LABELS
from app.bot.payment import (
    archive_password, asset_path, card_holder, card_number, is_expired, submit_receipt, verified,
)
from app.checkout import PRICE_LABELS, order_link
from app.config import settings
from app.customer_access import customer_digest, portal_url
from app.database import get_session
from app.models import (
    Attachment,
    Customer,
    CustomerWebSession,
    OrderResolution,
    PaymentStage,
    Project,
    ProjectDelivery,
    ProjectDeliveryFile,
    ProjectEvent,
    now_utc,
)
from app.order_resolution import RESOLUTION_STATUSES, fully_refunded
from app.security import random_token
from app.web.common import render

router = APIRouter(prefix="/account")
COOKIE = "chito_customer"
EDITABLE_STATUSES = {"submitted", "needs_info"}
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


async def _session(db: AsyncSession, token: str, *, lock: bool = False):
    if not TOKEN.fullmatch(token):
        return None
    query = select(CustomerWebSession).where(
        CustomerWebSession.token_digest == customer_digest(token),
        CustomerWebSession.expires_at > now_utc(),
    )
    return await db.scalar(query.with_for_update() if lock else query)


async def _signed_in(request: Request, db: AsyncSession) -> CustomerWebSession | None:
    session = await _session(db, request.cookies.get(COOKIE, ""))
    return session if session and session.csrf_token else None


def _origin(request: Request) -> None:
    if request.headers.get("origin") != portal_url():
        raise HTTPException(403)


def _csrf(request: Request, session: CustomerWebSession, token: str) -> None:
    _origin(request)
    if not hmac.compare_digest(session.csrf_token.encode(), token.encode()):
        raise HTTPException(403)


def _projects(session: CustomerWebSession):
    return select(Project).where(Project.customer_id == session.customer_id, Project.archived_at.is_(None))


async def _project(db: AsyncSession, session: CustomerWebSession, public_id: str, *, lock: bool = False) -> Project:
    query = _projects(session).where(Project.public_id == public_id)
    project = await db.scalar(query.with_for_update() if lock else query)
    if not project:
        raise HTTPException(404)
    return project


def _cookie_secure() -> bool:
    return settings.is_production or portal_url().startswith("https://")


@router.get("")
async def account(request: Request, db: AsyncSession = Depends(get_session), page: int = 1):
    session = await _signed_in(request, db)
    if not session:
        return render(request, "customer.html", login_error=request.query_params.get("login") == "expired")
    page = max(1, min(1000, page))
    rows = list(await db.scalars(_projects(session).order_by(Project.updated_at.desc(), Project.id)
                                .offset((page - 1) * 20).limit(21)))
    customer = await db.get(Customer, session.customer_id)
    return render(request, "customer.html", session=session, customer=customer, projects=rows[:20],
                  page=page, has_next=len(rows) > 20, statuses=STATUS_LABELS)


@router.post("/access")
async def login(request: Request, token: str = Form(""), db: AsyncSession = Depends(get_session)):
    _origin(request)
    session = await _session(db, token, lock=True)
    if not session or session.csrf_token:
        return RedirectResponse("/account?login=expired", status_code=303)
    replacement = random_token()
    session.token_digest = customer_digest(replacement)
    session.csrf_token = random_token()
    session.expires_at = now_utc() + timedelta(hours=settings.session_ttl_hours)
    await db.commit()
    response = RedirectResponse("/account", status_code=303)
    response.set_cookie(COOKIE, replacement, max_age=settings.session_ttl_hours * 3600, httponly=True,
                        secure=_cookie_secure(), samesite="lax", path="/account")
    return response


@router.post("/logout")
async def logout(request: Request, csrf: str = Form(""), db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if session:
        _csrf(request, session, csrf)
        await db.delete(session)
        await db.commit()
    response = RedirectResponse("/account", status_code=303)
    response.delete_cookie(COOKIE, path="/account", secure=_cookie_secure(), httponly=True, samesite="lax")
    return response


@router.get("/projects/{public_id}")
async def order(public_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        return RedirectResponse("/account", status_code=303)
    project = await _project(db, session, public_id)
    stages = list(await db.scalars(select(PaymentStage).where(PaymentStage.project_id == project.id)
                                  .order_by(PaymentStage.number)))
    attachments = list(await db.scalars(select(Attachment).where(Attachment.project_id == project.id)
                                       .order_by(Attachment.created_at)))
    events = list(await db.scalars(select(ProjectEvent).where(
        ProjectEvent.project_id == project.id, ProjectEvent.private.is_(False),
        ProjectEvent.event_type.in_(("submitted", "status", "reply", "delivery_approved", "customer_updated", "receipt_rejected", "stage_paid")),
    ).order_by(ProjectEvent.created_at.desc(), ProjectEvent.id.desc()).limit(12)))
    resolutions = list(await db.scalars(select(OrderResolution).where(OrderResolution.project_id == project.id)
                                        .order_by(OrderResolution.created_at.desc())))
    requested_stages = {item.stage_id for item in resolutions if item.stage_id and item.status != "closed"}
    refundable = [stage for stage in stages if verified(stage) and stage.id not in requested_stages]
    refunded = {item.stage_id for item in resolutions if item.status == "refunded"
                and any(stage.id == item.stage_id and (item.refund_toman or 0) >= stage.amount_toman for stage in stages)}
    passwords = {}
    if project.staged_payment and project.status in {"in_progress", "completed"}:
        for stage in stages:
            if not stage.website_checkout and verified(stage) and stage.id not in refunded:
                passwords[stage.id] = archive_password(stage.id, stage.version)
    cancelable = (project.status not in {"completed", "canceled", "declined"}
                  and not any(item.stage_id is None and item.status == "pending" for item in resolutions))
    delivery = []
    if not project.staged_payment and project.status == "completed":
        delivery = list(await db.scalars(select(ProjectDeliveryFile).join(ProjectDelivery).where(
            ProjectDelivery.project_id == project.id, ProjectDelivery.status == "approved",
        ).order_by(ProjectDeliveryFile.original_name)))
    return render(request, "customer.html", session=session, project=project, statuses=STATUS_LABELS,
                  stages=stages, order_link=order_link, delivery=delivery, attachments=attachments, events=events,
                  resolutions=resolutions, resolution_statuses=RESOLUTION_STATUSES,
                  refundable=refundable, cancelable=cancelable, passwords=passwords, refunded=refunded, price_labels=PRICE_LABELS,
                  is_expired=is_expired, card_number=card_number, card_holder=card_holder,
                  manual_mode=settings.payment_mode == "manual_card",
                  editable=project.status in EDITABLE_STATUSES, result=request.query_params.get("result"))


@router.post("/projects/{public_id}/stages/{stage_id}/receipt")
async def upload_receipt(public_id: str, stage_id: str, request: Request, csrf: str = Form(""),
                         receipt: UploadFile = File(...), db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        raise HTTPException(403)
    _csrf(request, session, csrf)
    stage = await db.scalar(select(PaymentStage).join(Project).where(
        PaymentStage.id == stage_id, Project.public_id == public_id, Project.customer_id == session.customer_id,
        PaymentStage.website_checkout.is_(False),
    ).with_for_update(of=PaymentStage))
    if not stage:
        raise HTTPException(404)
    project = await _project(db, session, public_id, lock=True)
    target = f"/account/projects/{project.public_id}?result="
    if stage.status != "awaiting_payment" or not stage.deadline:
        return RedirectResponse(target + "receipt-stale", status_code=303)
    try:
        document = await run_in_threadpool(save_document, receipt.file, receipt.filename or "",
                                           min(settings.max_upload_mb, 10) * 1024 * 1024)
        await submit_receipt(db, project, stage, document)
    except (UploadRejected, OSError):
        return RedirectResponse(target + "receipt-invalid", status_code=303)
    await db.commit()
    return RedirectResponse(target + "receipt-saved", status_code=303)


@router.get("/projects/{public_id}/stages/{stage_id}/download")
async def manual_download(public_id: str, stage_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        raise HTTPException(404)
    project = await _project(db, session, public_id)
    stage = await db.get(PaymentStage, stage_id)
    if (not stage or stage.project_id != project.id or stage.website_checkout or not project.staged_payment
            or project.status not in {"in_progress", "completed"} or not verified(stage) or await fully_refunded(db, stage.id)):
        raise HTTPException(404)
    try:
        path = asset_path(stage.archive_key)
    except ValueError as exc:
        raise HTTPException(404) from exc
    return FileResponse(path, filename=f"chitoproject-stage-{stage.number}.zip", media_type="application/zip",
                        headers={"Cache-Control": "private, no-store"})


@router.post("/projects/{public_id}/resolution")
async def request_resolution(public_id: str, request: Request, csrf: str = Form(""), stage_id: str = Form(""),
                             reason: str = Form(""), db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        raise HTTPException(403)
    _csrf(request, session, csrf)
    project = await _project(db, session, public_id, lock=True)
    address = f"/account/projects/{project.public_id}?result="
    reason = reason.strip()
    if len(reason) > 1000:
        return RedirectResponse(address + "resolution-invalid", status_code=303)
    if stage_id:
        paid = await db.get(PaymentStage, stage_id)
        if not paid or paid.project_id != project.id or not verified(paid):
            raise HTTPException(404)
    elif project.status in {"completed", "canceled", "declined"}:
        return RedirectResponse(address + "resolution-invalid", status_code=303)
    existing = await db.scalar(select(OrderResolution.id).where(
        OrderResolution.project_id == project.id, OrderResolution.stage_id == (stage_id or None),
        OrderResolution.status.not_in(("closed", "canceled")),
    ).limit(1))
    if not existing:
        db.add(OrderResolution(project_id=project.id, stage_id=stage_id or None, reason=reason))
        project.updated_at = now_utc()
    await db.commit()
    return RedirectResponse(address + "resolution-saved#resolution", status_code=303)


@router.post("/projects/{public_id}")
async def update_order(public_id: str, request: Request, csrf: str = Form(""), description: str = Form(""),
                       deadline: str = Form(""), document: UploadFile | None = File(None),
                       db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        raise HTTPException(403)
    _csrf(request, session, csrf)
    project = await _project(db, session, public_id, lock=True)
    description, deadline = description.strip(), deadline.strip()
    address = f"/account/projects/{project.public_id}?result="
    if project.status not in EDITABLE_STATUSES:
        return RedirectResponse(address + "locked", status_code=303)
    if not 10 <= len(description) <= MAX_TEXT_CHARS or len(deadline) > 120:
        return RedirectResponse(address + "invalid", status_code=303)
    document_saved = None
    if document and document.filename:
        count, used = (await db.execute(select(func.count(Attachment.id), func.coalesce(func.sum(Attachment.size_bytes), 0))
                                        .where(Attachment.project_id == project.id))).one()
        remaining = settings.max_upload_mb * 1024 * 1024 - used
        if count >= MAX_FILES_PER_PROJECT or remaining <= 0:
            return RedirectResponse(address + "file", status_code=303)
        try:
            document_saved = await run_in_threadpool(save_document, document.file, document.filename, remaining)
        except UploadRejected:
            return RedirectResponse(address + "file", status_code=303)
        db.add(Attachment(project_id=project.id, stored_key=document_saved.stored_key, original_name=document_saved.original_name,
                          mime_type=document_saved.mime_type, sha256=document_saved.sha256, size_bytes=document_saved.size_bytes))
    if document_saved or description != project.description or deadline != project.deadline_note:
        project.description, project.deadline_note, project.updated_at = description, deadline, now_utc()
        db.add(ProjectEvent(project_id=project.id, actor_type="customer", actor_id=session.customer_id,
                            event_type="customer_updated", note="مشتری اطلاعات یا پیوست سفارش را از پنل به‌روز کرد.", private=False))
    try:
        await db.commit()
    except Exception:
        if document_saved:
            document_saved.path.unlink(missing_ok=True)
        raise
    return RedirectResponse(address + "saved", status_code=303)


@router.get("/projects/{public_id}/files/{file_id}")
async def download_file(public_id: str, file_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    session = await _signed_in(request, db)
    if not session:
        raise HTTPException(404)
    project = await _project(db, session, public_id)
    file = await db.scalar(select(Attachment).where(Attachment.id == file_id, Attachment.project_id == project.id))
    if not file and not project.staged_payment and project.status == "completed":
        file = await db.scalar(select(ProjectDeliveryFile).join(ProjectDelivery).where(
            ProjectDeliveryFile.id == file_id, ProjectDelivery.project_id == project.id,
            ProjectDelivery.status == "approved",
        ))
    if not file:
        raise HTTPException(404)
    try:
        path = asset_path(file.stored_key)
    except ValueError as exc:
        raise HTTPException(404) from exc
    return FileResponse(path, filename=file.original_name, media_type="application/octet-stream")
