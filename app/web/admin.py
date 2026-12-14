from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import and_, delete, func, insert, or_, select
from sqlalchemy import update as sql_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.files import (
    MAX_DOCUMENT_CAPTION,
    StoredUpload,
    UploadRejected,
    safe_filename,
    save_document,
)
from app.bot.flow import _review_delivery, document_budget
from app.bot.flow import queue_customer_message as _queue_customer_message
from app.bot.operations import TERMINAL, cancel_reminders, schedule_reminders
from app.bot.payment import (
    PAYMENT_WINDOW,
    asset_path,
    cancel_pending,
    configured_for,
    create_encrypted_archive,
    dismiss_stage_message,
    is_expired,
    stage_configured,
    stage_job,
    stage_screen,
    verified,
)
from app.bot.review import dismiss_previews
from app.calendar_fa import from_solar, parse_solar, solar_date, solar_parts
from app.chart_png import chart_png
from app.checkout import MAX_AMOUNT_TOMAN
from app.config import settings
from app.database import get_session
from app.models import (
    AdminInvite,
    AdminSession,
    AdminUser,
    Attachment,
    AuditEvent,
    BotLinkChallenge,
    Broadcast,
    Conversation,
    ConversationFile,
    ConversationHidden,
    ConversationMessage,
    ConversationRead,
    Customer,
    OrderResolution,
    OutboxMessage,
    PaymentStage,
    PlatformIdentity,
    Project,
    ProjectDelivery,
    ProjectDeliveryFile,
    ProjectEvent,
    new_id,
)
from app.order_resolution import (
    REFUND_LABELS,
    RESOLUTION_STATUSES,
    calculate_refund,
    full_refund_condition,
)
from app.permissions import Role, has_permission, role_label
from app.security import (
    constant_time_token_match,
    digest_token,
    expires_in,
    hash_password,
    now_utc,
    random_token,
    verify_password,
)
from app.stats import TEHRAN, bot_stats, tehran_today
from app.web.chat_queries import important_history, unread_messages
from app.web.common import current_session, redirect, render, valid_session_csrf

router = APIRouter(prefix="/admin", tags=["admin"])
STATUS_LABELS = {
    "submitted": "ثبت‌شده",
    "reviewing": "در حال بررسی",
    "needs_info": "نیازمند اطلاعات",
    "in_progress": "در حال انجام",
    "completed": "تکمیل‌شده",
    "declined": "پذیرفته‌نشده",
    "canceled": "لغوشده",
}
STATUS_TRANSITIONS = {
    "submitted": {"reviewing", "needs_info", "declined", "canceled"},
    "reviewing": {"needs_info", "in_progress", "declined", "canceled"},
    "needs_info": {"submitted", "reviewing", "canceled"},
    "in_progress": {"completed", "canceled"},
    "completed": set(),
    "declined": set(),
    "canceled": set(),
}


async def _admin(request: Request, db: AsyncSession) -> tuple[AdminUser | None, AdminSession | None]:
    auth = await current_session(request, db)
    if not auth:
        return None, None
    admin = await db.get(AdminUser, auth.admin_id)
    return (admin, auth) if admin and admin.active else (None, None)


async def _guard(request: Request, db: AsyncSession, permission: str | None = None,
                 *, post: bool = False) -> tuple[AdminUser, AdminSession] | HTMLResponse | RedirectResponse:
    admin, auth = await _admin(request, db)
    if not admin or not auth:
        return redirect("/admin/login", "sign-in")
    permitted = bool(not permission or has_permission(admin.role, permission))
    if permission == "projects.read" and has_permission(admin.role, "projects.assigned.read"):
        permitted = True
    if permission and not permitted:
        return render(request, "error.html", admin=admin, status_code=403, title="دسترسی مجاز نیست",
                      message="این بخش برای نقش کاربری شما فعال نیست.", csrf_token=auth.csrf_token)
    if post:
        form = await request.form()
        if not valid_session_csrf(auth, str(form.get("csrf_token", ""))):
            return render(request, "error.html", admin=admin, status_code=403, title="درخواست معتبر نیست",
                          message="فرم منقضی شده است. صفحه را تازه کنید و دوباره بفرستید.", csrf_token=auth.csrf_token)
    return admin, auth


def _page(request: Request, name: str, admin: AdminUser, auth: AdminSession,
          *, status_code: int = 200, **context) -> HTMLResponse:
    return render(request, name, admin=admin, csrf_token=auth.csrf_token,
                  notice=request.query_params.get("notice", ""), status_code=status_code, **context)


def _audit(db: AsyncSession, admin: AdminUser, action: str, object_type: str = "", object_id: str = "",
           detail: dict | None = None) -> None:
    db.add(AuditEvent(actor_admin_id=admin.id, action=action, object_type=object_type,
                      object_id=object_id, detail=detail or {}))


async def _project_scope(db: AsyncSession, admin: AdminUser, project_id: str) -> Project | None:
    project = await db.get(Project, project_id)
    if not project:
        return None
    if admin.role == Role.CONTRIBUTOR.value and project.assigned_admin_id != admin.id:
        return None
    return project


async def _queue_assignee_notice(db: AsyncSession, project: Project, member: AdminUser) -> None:
    identities = list((await db.scalars(select(PlatformIdentity).where(
        PlatformIdentity.admin_id == member.id, PlatformIdentity.platform.in_(["telegram", "bale"])
    ))).all())
    for identity in identities:
        conversation = await db.scalar(select(Conversation).where(
            Conversation.platform == identity.platform, Conversation.chat_id == identity.chat_id,
        ))
        if conversation is None:
            conversation = Conversation(platform=identity.platform, chat_id=identity.chat_id,
                                        admin_id=member.id, state="home", draft_data={})
            db.add(conversation)
            await db.flush()
        body = f"پروژهٔ {project.public_id} به شما واگذار شد.\n{project.title[:180]}\nمهلت: {solar_date(project.work_due_at.astimezone(TEHRAN).date())}"
        transcript = ConversationMessage(
            conversation_id=conversation.id, direction="outbound", actor_label="اعلان واگذاری",
            content=body, metadata_json={"delivery_status": "queued", "project_id": project.id},
        )
        db.add(transcript)
        await db.flush()
        db.add(OutboxMessage(
            dedupe_key=f"assignment:{project.id}:{member.id}:{identity.platform}:{random_token(8)}"[:160],
            platform=identity.platform, chat_id=identity.chat_id, conversation_id=conversation.id,
            transcript_message_id=transcript.id, operation="send", body=body,
            keyboard=[[{"text": "بازکردن پروژه", "url":
                        f"{settings.public_base_url.rstrip('/')}/admin/projects/{project.id}"}]],
        ))


@router.get("")
async def dashboard(request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    project_access = has_permission(admin.role, "projects.read") or has_permission(admin.role, "projects.assigned.read")
    chat_access = has_permission(admin.role, "customers.read")
    if not project_access and not chat_access:
        return _page(request, "error.html", admin, auth, status_code=403,
                     title="دسترسی مجاز نیست", message="برای حساب شما بخش مدیریتی فعالی تعریف نشده است.")
    unread = int(await db.scalar(unread_messages(admin.id)) or 0) if chat_access else None
    scope = [Project.archived_at.is_(None)]
    if not project_access:
        scope.append(Project.id.is_(None))
    elif admin.role == Role.CONTRIBUTOR.value:
        scope.append(Project.assigned_admin_id == admin.id)
    counts = dict((await db.execute(
        select(Project.status, func.count(Project.id)).where(*scope).group_by(Project.status)
    )).all())
    total = sum(counts.values())
    active_projects = sum(counts.get(status, 0) for status in ("submitted", "reviewing", "needs_info", "in_progress"))
    total_customers = int(await db.scalar(select(func.count(func.distinct(Project.customer_id))).where(*scope)) or 0)
    recent = list(await db.scalars(select(Project).where(*scope).order_by(Project.updated_at.desc()).limit(8)))
    members = int(await db.scalar(select(func.count(AdminUser.id)).where(AdminUser.active.is_(True))) or 0) if has_permission(admin.role, "team.invite") else None
    pending_receipts = []
    resolutions_pending = None
    if has_permission(admin.role, "payments.review"):
        pending_receipts = (await db.execute(select(Project, PaymentStage).join(PaymentStage).where(
            PaymentStage.status == "receipt_pending", PaymentStage.website_checkout.is_(False),
            Project.archived_at.is_(None),
        ).order_by(Project.updated_at, PaymentStage.number))).all()
        resolutions_pending = await db.scalar(select(func.count(OrderResolution.id)).join(Project).where(
            OrderResolution.status.in_(("pending", "approved")), Project.archived_at.is_(None),
        ))
    return _page(request, "dashboard.html", admin, auth, total=total, counts=counts,
                 active_projects=active_projects, total_customers=total_customers,
                 recent=recent, status_labels=STATUS_LABELS, members=members, unread=unread,
                 resolutions_pending=resolutions_pending, pending_receipts=pending_receipts)


@router.get("/stats")
async def stats_page(request: Request, db: AsyncSession = Depends(get_session),
                     days: int = 7, since: str = "", through: str = "", month: str = "", day: str = ""):
    guard = await _guard(request, db, "reports.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    today = tehran_today()
    try:
        end = parse_solar(through) if through else today
        start = parse_solar(since) if since else end - timedelta(days=max(1, min(days, 90)) - 1)
        selected = parse_solar(day) if day else None
        year, month_number, _ = solar_parts(parse_solar(f"{month}/01") if month else selected or today)
        first = from_solar(year, month_number, 1)
        next_year, next_month = (year + 1, 1) if month_number == 12 else (year, month_number + 1)
        following = from_solar(next_year, next_month, 1)
        if end > today or (selected and selected > today) or not 1 <= (end - start).days + 1 <= 90:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        return redirect("/admin/stats", "stats-invalid-range")
    monthly, total = await bot_stats(db, (following - first).days, following - timedelta(days=1))
    rows, _ = await bot_stats(db, (end - start).days + 1, end)
    hourly = (await bot_stats(db, 1, selected, hourly=True))[0] if selected else []
    before = solar_date(first - timedelta(days=1))[:7]
    after = solar_date(following)[:7]
    return _page(
        request, "stats.html", admin, auth, stats=rows, hourly=hourly, total_users=total,
        since=solar_date(start), through=solar_date(end), selected=solar_date(selected) if selected else "",
        monthly=monthly, leading=(first.weekday() + 2) % 7, month_label=solar_date(first)[:7],
        previous_month=before, next_month=after, today=solar_date(today),
        peak=max(1, *(row[k] for row in rows for k in ("starts", "projects", "new_users"))),
        hourly_peak=max(1, *(row[k] for row in hourly for k in ("starts", "projects", "new_users"))) if hourly else 1,
    )


@router.get("/stats/chart")
async def stats_chart(request: Request, db: AsyncSession = Depends(get_session),
                      since: str = "", through: str = "", day: str = ""):
    guard = await _guard(request, db, "reports.read")
    if not isinstance(guard, tuple):
        return guard
    try:
        end = parse_solar(day or through)
        start = end if day else parse_solar(since)
        days = (end - start).days + 1
        if not 1 <= days <= 90 or end > tehran_today():
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        return redirect("/admin/stats", "stats-invalid-range")
    rows, _ = await bot_stats(db, days, end, hourly=bool(day))
    return Response(
        chart_png(rows, hourly=bool(day)), media_type="image/png",
        headers={"Content-Disposition": "attachment; filename=chitoproject-statistics.png", "Cache-Control": "private, no-store"},
    )


@router.get("/projects")
async def projects_page(request: Request, db: AsyncSession = Depends(get_session),
                        status: str = "", q: str = "", page: int = 1, resolution: str = ""):
    guard = await _guard(request, db, "projects.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    can_manage = has_permission(admin.role, "projects.manage")
    query = select(Project).where(Project.archived_at.is_(None))
    if admin.role == Role.CONTRIBUTOR.value:
        query = query.where(Project.assigned_admin_id == admin.id)
    if status in STATUS_LABELS:
        query = query.where(Project.status == status)
    if resolution == "open" and can_manage:
        query = query.where(select(OrderResolution.id).where(
            OrderResolution.project_id == Project.id, OrderResolution.status.in_(("pending", "approved")),
        ).exists())
    if q.strip():
        needle = f"%{q.strip()[:80]}%"
        query = query.where(or_(Project.title.ilike(needle), Project.public_id.ilike(needle)))
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    page_count = max(1, (total + 29) // 30)
    page = min(max(page, 1), page_count)
    items = list((await db.scalars(query.order_by(Project.updated_at.desc()).offset((page - 1) * 30).limit(30))).all())
    return _page(request, "projects.html", admin, auth, items=items, total=total,
                 status_labels=STATUS_LABELS, selected_status=status, search=q, page=page,
                 page_count=page_count, can_archive=can_manage, resolution_filter=resolution if can_manage else "",
                 can_review=has_permission(admin.role, "projects.review"))


@router.post("/projects/actions")
async def project_actions(request: Request, db: AsyncSession = Depends(get_session),
                          project_ids: list[str] = Form([]), target: str = Form(""),
                          action: str = Form("status")):
    guard = await _guard(request, db, "projects.manage" if action == "archive" else "projects.review", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    ids = set(project_ids)
    if not ids or len(ids) > 30 or action not in {"archive", "status"}:
        return redirect("/admin/projects", "project-selection-invalid")
    rows = list(await db.scalars(select(Project).where(
        Project.id.in_(ids), Project.archived_at.is_(None),
    ).order_by(Project.id).with_for_update()))
    if len(rows) != len(ids) or (action == "status" and any(
        target not in _available_statuses(row, admin) for row in rows
    )):
        return redirect("/admin/projects", "invalid-transition")
    if (action == "archive" or target == "canceled") and await _pending_receipt(db, ids):
        return redirect("/admin/projects", "resolution-payment-open")
    for row in rows:
        if action == "archive":
            row.archived_at = now_utc()
            await cancel_reminders(db, row.id)
            await dismiss_previews(db, f"new-project:{row.id}")
            deliveries = await db.scalars(select(ProjectDelivery.id).where(
                ProjectDelivery.project_id == row.id, ProjectDelivery.status == "pending",
            ))
            for delivery_id in deliveries:
                await dismiss_previews(db, f"delivery-review:{delivery_id}")
            _audit(db, admin, "project.archived", "project", row.id, {})
        else:
            await _change_status(db, row, admin, target, "")
    await db.commit()
    return redirect("/admin/projects", "projects-archived" if action == "archive" else "status-saved")


@router.get("/projects/{project_id}")
async def project_detail(project_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "projects.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    project = await _project_scope(db, admin, project_id)
    if not project:
        return _page(request, "error.html", admin, auth, status_code=404,
                     title="پروژه پیدا نشد", message="این پروژه در دسترس نیست.")
    customer = await db.get(Customer, project.customer_id)
    conversation = await db.get(Conversation, project.conversation_id)
    transcript = list((await db.scalars(select(ConversationMessage).where(
        ConversationMessage.conversation_id == project.conversation_id, important_history()).order_by(
            ConversationMessage.created_at.desc(), ConversationMessage.revision.desc()).limit(300))).all())
    transcript.reverse()
    events = list((await db.scalars(select(ProjectEvent).where(ProjectEvent.project_id == project.id)
                                    .order_by(ProjectEvent.created_at.desc()).limit(100))).all())
    events.reverse()
    attachments = list((await db.scalars(select(Attachment).where(Attachment.project_id == project.id)
                                         .order_by(Attachment.created_at))).all())
    transcript_files = list((await db.scalars(select(ConversationFile).where(
        ConversationFile.message_id.in_([message.id for message in transcript]),
        ConversationFile.conversation_id == project.conversation_id,
    ))).all())
    members = list((await db.scalars(select(AdminUser).where(AdminUser.active.is_(True)).order_by(AdminUser.display_name, AdminUser.username))).all()) if has_permission(admin.role, "projects.manage") else []
    members = [member for member in members if has_permission(member.role, "projects.execute")
               or has_permission(member.role, "projects.manage")]
    deliveries = list(await db.scalars(select(ProjectDelivery).where(
        ProjectDelivery.project_id == project.id, ProjectDelivery.status.in_(("pending", "approved", "rejected", "stage_reviewed")),
    ).order_by(ProjectDelivery.created_at.desc()).limit(20)))
    delivery_files = list(await db.scalars(select(ProjectDeliveryFile).where(
        ProjectDeliveryFile.delivery_id.in_([item.id for item in deliveries]),
    ).order_by(ProjectDeliveryFile.original_name)))
    stages = list(await db.scalars(select(PaymentStage).where(
        PaymentStage.project_id == project.id,
    ).order_by(PaymentStage.number)))
    resolutions = list(await db.scalars(select(OrderResolution).where(OrderResolution.project_id == project.id)
                                        .order_by(OrderResolution.created_at.desc())))
    return _page(request, "project_detail.html", admin, auth, project=project, customer=customer,
                 manual_mode=settings.payment_mode == "manual_card",
                 receipt_tokens={s.id: digest_token(s.receipt_key) for s in stages if s.receipt_key},
                 stages=stages, stage_available=bool(conversation and configured_for(conversation.platform)),
                 resolutions=resolutions, resolution_statuses=RESOLUTION_STATUSES, refund_labels=REFUND_LABELS,
                 deliveries=deliveries, delivery_files=delivery_files, conversation=conversation, transcript=transcript, transcript_files=transcript_files, events=events, attachments=attachments,
                 members=members, status_labels=STATUS_LABELS, can_manage=has_permission(admin.role, "projects.manage"),
                 can_reply=has_permission(admin.role, "messages.reply"), can_review=has_permission(admin.role, "projects.review"))


@router.post("/projects/{project_id}/resolutions/{resolution_id}")
async def review_resolution(project_id: str, resolution_id: str, request: Request,
                            action: str = Form(""), decision: str = Form(""), costs: int = Form(0),
                            note: str = Form(""), outside_right: str = Form(""), reference: str = Form(""),
                            db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "payments.review", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    target = f"/admin/projects/{project_id}"
    project = await db.get(Project, project_id, with_for_update=True)
    item = await db.get(OrderResolution, resolution_id, with_for_update=True)
    note = note.strip()
    if not project or not item or item.project_id != project.id or len(note) > 1000:
        return redirect(target, "resolution-invalid")
    if item.status == "pending" and action == "approve" and item.stage_id:
        stage = await db.get(PaymentStage, item.stage_id)
        if not stage or stage.project_id != project.id or not verified(stage):
            return redirect(target, "resolution-invalid")
        if decision != "full" and (outside_right != "yes" or not note or costs <= 0):
            return redirect(target, "resolution-invalid")
        try:
            item.refund_toman = calculate_refund(stage.amount_toman, decision, costs)
        except ValueError:
            return redirect(target, "resolution-invalid")
        item.decision, item.review_note, item.status = decision, note, "approved"
    elif item.status == "approved" and action == "record":
        reference = reference.strip()
        if not re.fullmatch(r"[A-Za-z0-9۰-۹_-]{5,80}", reference):
            return redirect(target, "resolution-invalid")
        item.refund_reference, item.status = reference, "refunded"
    elif item.status == "pending" and not item.stage_id and action == "cancel":
        charged_or_open = await db.scalar(select(PaymentStage.id).where(
            PaymentStage.project_id == project.id,
            (PaymentStage.status == "receipt_pending") | ((PaymentStage.status == "paid") & ~full_refund_condition())
            | ((PaymentStage.status != "paid") & PaymentStage.gateway_authority.is_not(None)),
        ).limit(1))
        if charged_or_open or project.archived_at or "canceled" not in _available_statuses(project, admin):
            return redirect(target, "resolution-payment-open")
        await _change_status(db, project, admin, "canceled", "")
        item.status, item.review_note = "canceled", note
    elif item.status == "pending" and not item.stage_id and action == "close" and note:
        item.status, item.review_note = "closed", note
    else:
        return redirect(target, "resolution-invalid")
    _audit(db, admin, "project.resolution_review", "project", project.id,
           {"request": item.id, "status": item.status, "amount_toman": item.refund_toman})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return redirect(target, "resolution-invalid")
    return redirect(target, "resolution-saved")


@router.post("/projects/{project_id}/payment-stages")
async def publish_payment_stage(project_id: str, request: Request, db: AsyncSession = Depends(get_session),
                                number: int = Form(0), stage_count: int = Form(0), title: str = Form(""),
                                amount_toman: int = Form(0), delivery_id: str = Form(""),
                                parts_cost: int = Form(0), docs_cost: int = Form(0), video_cost: int = Form(0),
                                video: UploadFile | None = File(None)):
    guard = await _guard(request, db, "payments.review", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    target = f"/admin/projects/{project_id}"
    project = await db.get(Project, project_id, with_for_update=True)
    chat = await db.get(Conversation, project.conversation_id) if project else None
    costs = {"parts": parts_cost, "docs": docs_cost, "video": video_cost}
    base_cost = amount_toman - sum(costs.values())
    if (not project or project.archived_at or project.status != "in_progress" or not chat
            or chat.customer_id != project.customer_id or chat.admin_id is not None or not configured_for(chat.platform)
            or not 1 <= number <= stage_count <= 10 or not 0 < amount_toman <= MAX_AMOUNT_TOMAN
            or base_cost < 0 or min(costs.values()) < 0
            or not title.strip() or not video or not (video.filename or "").lower().endswith(".mp4")):
        return redirect(target, "stage-invalid")
    delivery = await db.get(ProjectDelivery, delivery_id)
    if not delivery or delivery.project_id != project.id or delivery.status != "pending":
        return redirect(target, "stage-invalid")
    stage = await db.scalar(select(PaymentStage).where(
        PaymentStage.project_id == project.id, PaymentStage.number == number,
    ))
    breakdown = {key: value for key, value in {"project": base_cost, **costs}.items() if value}
    previous = await db.scalar(select(PaymentStage).where(
        PaymentStage.project_id == project.id, PaymentStage.number == number - 1,
    )) if number > 1 else None
    if (number > 1 and (not previous or not verified(previous) or previous.stage_count != stage_count)
            or stage and (stage.status != "changes_requested" or stage.stage_count != stage_count
                          or stage.amount_toman != amount_toman or stage.title != title.strip()[:140]
                          or breakdown != (stage.amount_breakdown or {"project": stage.amount_toman}))):
        return redirect(target, "stage-invalid")
    files = list(await db.scalars(select(ProjectDeliveryFile).where(
        ProjectDeliveryFile.delivery_id == delivery_id,
    ).order_by(ProjectDeliveryFile.id)))
    stage_id, version = (stage.id, stage.version + 1) if stage else (new_id(), 1)
    preview = None
    try:
        preview = await asyncio.to_thread(save_document, video.file, "preview.mp4", min(settings.max_upload_mb, 20) * 1024 * 1024)
        if preview.mime_type != "video/mp4":
            raise ValueError
        archive_key = await asyncio.to_thread(create_encrypted_archive, stage_id, version, files)
    except (OSError, ValueError, UploadRejected):
        if preview:
            preview.path.unlink(missing_ok=True)
        return redirect(target, "stage-invalid")
    if not stage:
        stage = PaymentStage(id=stage_id, project_id=project.id, number=number, stage_count=stage_count,
                             title=title.strip()[:140], amount_toman=amount_toman,
                             amount_breakdown=breakdown)
        db.add(stage)
    stage.website_checkout = settings.payment_mode == "zarinpal"
    stage.delivery_id = delivery_id
    stage.version, stage.status = version, "preview_pending"
    stage.preview_key, stage.archive_key = preview.stored_key, archive_key
    project.staged_payment = True
    delivery.status = "stage_reviewed"
    await dismiss_previews(db, f"delivery-review:{delivery.id}")
    await stage_job(db, chat, stage, "stage_video")
    _audit(db, admin, "stage.preview_published", "project", project.id, {"number": number, "version": version})
    try:
        await db.commit()
    except Exception:
        preview.path.unlink(missing_ok=True)
        asset_path(archive_key).unlink(missing_ok=True)
        raise
    return redirect(target, "stage-preview-queued")


_BANK_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _receipt_amount(raw: str) -> int | None:
    value = raw.strip().translate(_BANK_DIGITS)
    if not re.fullmatch(r"[0-9]{1,13}|[0-9]{1,3}(?:[,٬، ][0-9]{3}){1,4}", value):
        return None
    return int(re.sub(r"[,٬، ]", "", value))


@router.post("/payment-stages/{stage_id}/receipt")
async def review_stage_receipt(stage_id: str, request: Request, db: AsyncSession = Depends(get_session),
                               decision: str = Form(""), amount_toman: str = Form(""),
                               reference: str = Form(""), reason: str = Form(""), receipt_token: str = Form("")):
    guard = await _guard(request, db, "payments.review", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    stage = await db.get(PaymentStage, stage_id, with_for_update=True)
    project = await db.get(Project, stage.project_id, with_for_update=True) if stage else None
    chat = await db.get(Conversation, project.conversation_id) if project else None
    target = f"/admin/projects/{project.id}" if project else "/admin/projects"
    if not stage or not project or project.archived_at:
        return redirect(target, "receipt-project-missing")
    if decision in {"check", "confirm", "reject"}:
        if stage.status == "paid":
            return redirect(target, "receipt-already-paid")
        if stage.website_checkout or stage.status != "receipt_pending":
            return redirect(target, "receipt-not-pending")
        if not stage.receipt_key or receipt_token != digest_token(stage.receipt_key):
            return redirect(target, "receipt-changed")
    if project.status != "in_progress" or not project.staged_payment:
        return redirect(target, "receipt-project-state")
    if not chat or chat.customer_id != project.customer_id or chat.admin_id is not None:
        return redirect(target, "receipt-chat")
    callback = f"{stage.id}:{stage.version}"
    if (decision == "manual" and stage.website_checkout and not stage.gateway_authority
            and not stage.gateway_reference and not stage.verified_at and stage.status in {"preview_pending", "awaiting_payment"}
            and settings.payment_mode == "manual_card" and configured_for(chat.platform)):
        stage.website_checkout = False
        stage.deadline = None
        if stage.status == "awaiting_payment":
            await stage_job(db, chat, stage, "stage_card")
        _audit(db, admin, "stage.manual_enabled", "project", project.id, {"number": stage.number})
    elif decision == "reopen" and stage.status == "awaiting_payment" and is_expired(stage) and stage_configured(chat.platform, stage):
        if stage.website_checkout:
            stage.deadline = now_utc() + PAYMENT_WINDOW
        else:
            stage.deadline = None
            await stage_job(db, chat, stage, "stage_card")
        _audit(db, admin, "stage.payment_reopened", "project", project.id, {"number": stage.number})
    elif decision == "reject":
        if not 5 <= len(reason.strip()) <= 500:
            return redirect(target, "receipt-reason")
        stage.status = "awaiting_payment"
        await dismiss_stage_message(db, chat, stage, "stage_card")
        await stage_screen(
            db, chat, stage, f"رسید مرحلهٔ {stage.number} · {project.public_id} تأیید نشد.\nدلیل: {reason.strip()}",
            [[{"text": "ارسال دوبارهٔ رسید", "callback_data": f"c:pe:{callback}"}]],
        )
        project.updated_at = now_utc()
        db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id),
                            event_type="receipt_rejected", note=f"مرحلهٔ {stage.number} · {reason.strip()}", private=False))
        _audit(db, admin, "stage.receipt_rejected", "project", project.id, {"number": stage.number, "reason": reason.strip()})
    elif decision in {"check", "confirm"}:
        if await cancel_pending(db, project.id):
            return redirect(target, "resolve-cancel-first")
        amount = _receipt_amount(amount_toman)
        if not amount:
            return redirect(target, "receipt-amount-format")
        if amount != stage.amount_toman:
            return redirect(target, "receipt-amount-mismatch")
        reference = "".join(reference.translate(_BANK_DIGITS).split())
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z-]{3,79}", reference):
            return redirect(target, "receipt-reference-format")
        reference = reference.upper()
        if await db.scalar(select(PaymentStage.id).where(func.upper(PaymentStage.bank_reference) == reference)):
            return redirect(target, "stage-reference-used")
        if not stage_configured(chat.platform, stage):
            return redirect(target, "receipt-config")
        try:
            asset_path(stage.receipt_key)
        except (ValueError, OSError):
            return redirect(target, "receipt-file-missing")
        try:
            asset_path(stage.archive_key)
        except (ValueError, OSError):
            return redirect(target, "receipt-archive-missing")
        if decision == "check":
            return redirect(target, "receipt-checked")
        stage.bank_reference, stage.verified_at, stage.status = reference, now_utc(), "paid"
        project.updated_at = now_utc()
        await dismiss_stage_message(db, chat, stage, "stage_card")
        await stage_job(db, chat, stage, "stage_zip")
        if stage.number == stage.stage_count:
            project.status = "completed"
            await cancel_reminders(db, project.id)
        db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id),
                            event_type="stage_paid", note=f"واریز مرحلهٔ {stage.number} تأیید شد.", private=False))
        _audit(db, admin, "stage.receipt_verified", "project", project.id, {"number": stage.number, "amount_toman": amount})
    else:
        return redirect(target, "receipt-action")
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return redirect(target, "stage-reference-used")
    return redirect(target, "stage-updated")


@router.get("/payment-stages/{stage_id}/receipt")
async def download_stage_receipt(stage_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "payments.review")
    if not isinstance(guard, tuple):
        return guard
    stage = await db.get(PaymentStage, stage_id)
    if not stage or not stage.receipt_key or stage.website_checkout or request.query_params.get("v") != digest_token(stage.receipt_key):
        return Response(status_code=404)
    try:
        path = asset_path(stage.receipt_key)
    except ValueError:
        return Response(status_code=404)
    with path.open("rb") as stream:
        prefix = stream.read(12)
    extension = ".pdf" if prefix.startswith(b"%PDF-") else ".png" if prefix.startswith(b"\x89PNG") else (
        ".webp" if prefix[8:12] == b"WEBP" else ".jpg"
    )
    return FileResponse(path, filename=f"payment-receipt{extension}", media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/deliveries/{delivery_id}/review")
async def review_project_delivery(delivery_id: str, request: Request, db: AsyncSession = Depends(get_session),
                                  decision: str = Form("")):
    guard = await _guard(request, db, "projects.manage", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    delivery = await db.get(ProjectDelivery, delivery_id)
    if not delivery or decision not in {"approve", "reject"}:
        return redirect("/admin/projects", "delivery-unavailable")
    if not await _review_delivery(db, admin, delivery_id, decision == "approve"):
        return redirect(f"/admin/projects/{delivery.project_id}", "delivery-unavailable")
    await db.commit()
    return redirect(f"/admin/projects/{delivery.project_id}", "delivery-reviewed")


@router.get("/delivery-files/{file_id}")
async def download_project_delivery(file_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "projects.read")
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    file = await db.get(ProjectDeliveryFile, file_id)
    delivery = await db.get(ProjectDelivery, file.delivery_id) if file else None
    project = await _project_scope(db, admin, delivery.project_id) if delivery else None
    if (not file or not project or not delivery or delivery.status == "draft"
            or not re.fullmatch(r"[a-f0-9]{32}", file.stored_key)):
        return Response(status_code=404)
    root = settings.uploads_dir.resolve()
    path = (root / file.stored_key).resolve()
    if path.parent != root or not path.is_file():
        return Response(status_code=404)
    return FileResponse(path, media_type=file.mime_type, filename=safe_filename(file.original_name),
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/projects/{project_id}/status")
async def project_status(project_id: str, request: Request, db: AsyncSession = Depends(get_session),
                         target: str = Form(""), note: str = Form("")):
    guard = await _guard(request, db, "projects.review", post=True)
    if not isinstance(guard, tuple):
        if isinstance(guard, RedirectResponse):
            return guard
        return guard
    admin, auth = guard
    project = await db.get(Project, project_id, with_for_update=True)
    if not project:
        return _page(request, "error.html", admin, auth, status_code=404, title="پروژه پیدا نشد", message="این پروژه در دسترس نیست.")
    if target == "canceled" and await _pending_receipt(db, {project.id}):
        return redirect(f"/admin/projects/{project.id}", "resolution-payment-open")
    if project.archived_at or target not in _available_statuses(project, admin):
        return redirect(f"/admin/projects/{project.id}", "invalid-transition")
    await _change_status(db, project, admin, target, note)
    await db.commit()
    return redirect(f"/admin/projects/{project.id}", "status-saved")


async def _pending_receipt(db: AsyncSession, ids: set[str]) -> bool:
    return bool(await db.scalar(select(PaymentStage.id).where(
        PaymentStage.project_id.in_(ids), PaymentStage.status == "receipt_pending",
    ).limit(1)))


def _available_statuses(project: Project, admin: AdminUser):
    allowed = STATUS_TRANSITIONS.get(project.status, set())
    if admin.role == Role.REVIEWER.value:
        allowed = allowed & {"reviewing", "needs_info", "declined"}
    return allowed - {"completed"} if project.staged_payment else allowed


async def _change_status(db: AsyncSession, project: Project, admin: AdminUser, target: str, note: str):
    old = project.status
    project.status = target
    project.updated_at = now_utc()
    db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id), event_type="status",
                        note=note.strip()[:1000], private=False))
    conversation = await db.get(Conversation, project.conversation_id)
    if conversation:
        text = f"وضعیت درخواست {project.public_id} به «{STATUS_LABELS[target]}» تغییر کرد."
        if note.strip():
            text += f"\n\nیادداشت تیم: {note.strip()[:700]}"
        await _queue_customer_message(db, conversation, admin, text, f"status:{project.id}:{old}:{target}:{int(now_utc().timestamp())}")
    if old == "submitted":
        await dismiss_previews(db, f"new-project:{project.id}")
    if target in TERMINAL:
        await cancel_reminders(db, project.id)
        deliveries = list(await db.scalars(select(ProjectDelivery).where(
            ProjectDelivery.project_id == project.id, ProjectDelivery.status.in_(("draft", "pending")),
        )))
        for delivery in deliveries:
            await dismiss_previews(db, f"delivery-review:{delivery.id}")
            delivery.status = "superseded"
    _audit(db, admin, "project.status", "project", project.id, {"from": old, "to": target})


@router.post("/projects/{project_id}/assign")
async def project_assign(project_id: str, request: Request, db: AsyncSession = Depends(get_session),
                         admin_id: int = Form(0), work_days: int = Form(0)):
    guard = await _guard(request, db, "projects.manage", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    project = await db.get(Project, project_id, with_for_update=True)
    member = await db.get(AdminUser, admin_id)
    if (not project or project.archived_at or project.status in TERMINAL or not 1 <= work_days <= 365
            or not member or not member.active
            or not (has_permission(member.role, "projects.execute") or has_permission(member.role, "projects.manage"))):
        return redirect("/admin/projects", "invalid-assignee")
    if project.assigned_admin_id != member.id:
        old_deliveries = list(await db.scalars(select(ProjectDelivery).where(
            ProjectDelivery.project_id == project.id, ProjectDelivery.status.in_(("pending", "draft")),
        )))
        for delivery in old_deliveries:
            await dismiss_previews(db, f"delivery-review:{delivery.id}")
            delivery.status = "superseded"
    project.assigned_admin_id = member.id
    project.work_due_at = now_utc() + timedelta(days=work_days)
    if project.status in {"submitted", "reviewing", "needs_info"}:
        await _change_status(db, project, admin, "in_progress", "")
    project.updated_at = now_utc()
    db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id), event_type="assigned",
                        note=f"واگذار شد به {member.display_name or member.username}", private=True))
    _audit(db, admin, "project.assign", "project", project.id, {"admin_id": member.id})
    await _queue_assignee_notice(db, project, member)
    await schedule_reminders(db, project, member, "telegram")
    await db.commit()
    return redirect(f"/admin/projects/{project.id}", "assigned")


async def _save_reply_document(db: AsyncSession, conversation: Conversation, file: UploadFile | None,
                               caption: str) -> StoredUpload | None:
    if not file or not file.filename:
        return None
    limit = await document_budget(db, conversation)
    if limit <= 0 or len(caption) > MAX_DOCUMENT_CAPTION:
        raise UploadRejected()
    return await asyncio.to_thread(save_document, file.file, file.filename, limit)


async def _commit_reply(db: AsyncSession, document: StoredUpload | None) -> None:
    try:
        await db.commit()
    except Exception:
        if document:
            document.path.unlink(missing_ok=True)
        raise


@router.post("/projects/{project_id}/reply")
async def project_reply(project_id: str, request: Request, db: AsyncSession = Depends(get_session),
                        body: str = Form(""), file: UploadFile | None = File(None)):
    guard = await _guard(request, db, "messages.reply", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    if file and file.filename and not has_permission(admin.role, "projects.manage"):
        return _page(request, "error.html", admin, auth, status_code=403,
                     title="دسترسی مجاز نیست", message="ارسال مستقیم فایل به مشتری با مدیر پروژه است.")
    project = await _project_scope(db, admin, project_id)
    text = body.strip()
    if not project or (not text and not (file and file.filename)):
        return redirect(f"/admin/projects/{project_id}", "empty-reply")
    conversation = await db.get(Conversation, project.conversation_id)
    if not conversation or conversation.customer_id != project.customer_id:
        return redirect(f"/admin/projects/{project.id}", "conversation-missing")
    if project.staged_payment and file and file.filename:
        return redirect(f"/admin/projects/{project.id}", "stage-file-guard")
    target = f"/admin/projects/{project.id}"
    try:
        document = await _save_reply_document(db, conversation, file, text)
    except UploadRejected:
        return redirect(target, "reply-file-rejected")
    await _queue_customer_message(db, conversation, admin, text, f"admin-reply:{project.id}:{random_token(12)}", document=document)
    db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id), event_type="reply",
                        note=(text or (document.original_name if document else ""))[:1000], private=False))
    _audit(db, admin, "project.reply", "project", project.id, {})
    await _commit_reply(db, document)
    return redirect(f"/admin/projects/{project.id}", "reply-queued")


@router.post("/projects/{project_id}/note")
async def project_note(project_id: str, request: Request, db: AsyncSession = Depends(get_session),
                       body: str = Form("")):
    guard = await _guard(request, db, "projects.manage", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    project = await _project_scope(db, admin, project_id)
    text = body.strip()
    if not project or not text:
        return redirect(f"/admin/projects/{project_id}", "empty-note")
    db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id), event_type="note",
                        note=text[:4000], private=True))
    _audit(db, admin, "project.private_note", "project", project.id, {})
    await db.commit()
    return redirect(f"/admin/projects/{project.id}", "note-saved")


def _escaped_search(value: str) -> str:
    return value.replace("/", "//").replace("%", "/%").replace("_", "/_")


def _conversation_identity():
    return (
        select(PlatformIdentity.id)
        .where(
            PlatformIdentity.customer_id == Conversation.customer_id,
            PlatformIdentity.platform == Conversation.platform,
            PlatformIdentity.chat_id == Conversation.chat_id,
        )
        .order_by(PlatformIdentity.last_seen_at.desc(), PlatformIdentity.id.desc())
        .limit(1).correlate(Conversation).scalar_subquery()
    )


@router.get("/conversations")
async def conversations_page(request: Request, db: AsyncSession = Depends(get_session),
                             q: str = "", page: int = 1, archived: bool = False, logs: bool = False):
    guard = await _guard(request, db, "customers.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    search = q.strip()[:80]
    query = (
        select(Conversation, Customer, PlatformIdentity,
               unread_messages(admin.id, conversation_id=Conversation.id).correlate(Conversation).scalar_subquery())
        .join(Customer, Customer.id == Conversation.customer_id)
        .outerjoin(PlatformIdentity, PlatformIdentity.id == _conversation_identity())
        .outerjoin(ConversationHidden, and_(
            ConversationHidden.conversation_id == Conversation.id,
            ConversationHidden.admin_id == admin.id,
        ))
    )
    hidden = or_(
        and_(Conversation.panel_hidden_at.is_not(None), Conversation.panel_hidden_at >= Conversation.updated_at),
        and_(ConversationHidden.hidden_at.is_not(None), ConversationHidden.hidden_at >= Conversation.updated_at),
    )
    if not logs:
        query = query.where(hidden if archived else ~hidden)
    if search:
        term = search.lstrip("@").replace("/", "//").replace("%", "/%").replace("_", "/_")
        needle = f"%{term}%"
        matches = [column.ilike(needle, escape="/") for column in (
            Customer.display_name, PlatformIdentity.username, PlatformIdentity.provider_user_id, Conversation.chat_id,
        )]
        if logs:
            raw = "%" + _escaped_search(search) + "%"
            matches.append(select(ConversationMessage.id).where(
                ConversationMessage.conversation_id == Conversation.id,
                ConversationMessage.content.ilike(raw, escape="/"),
            ).correlate(Conversation).exists())
        query = query.where(or_(*matches))
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    page_count = max(1, (total + 29) // 30)
    page = min(max(page, 1), page_count)
    items = (await db.execute(
        query.order_by(func.lower(Customer.display_name), Customer.id, Conversation.platform, Conversation.id)
        .offset((page - 1) * 30).limit(30)
    )).all()
    return _page(request, "conversations.html", admin, auth, items=items, total=total, page=page,
                 page_count=page_count, search=search, archived=archived, logs=logs, is_owner=admin.role == Role.OWNER.value)


@router.post("/conversations/{conversation_id}/hide")
async def hide_conversation(conversation_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "customers.read", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    conversation = await db.get(Conversation, conversation_id, with_for_update=True)
    if not conversation or not conversation.customer_id:
        return redirect("/admin/conversations", "missing")
    hidden = await db.get(ConversationHidden, (admin.id, conversation.id))
    if hidden is None:
        db.add(ConversationHidden(admin_id=admin.id, conversation_id=conversation.id, hidden_at=now_utc()))
    else:
        hidden.hidden_at = now_utc()
    await db.commit()
    return redirect("/admin/conversations", "conversation-hidden")


@router.post("/conversations/{conversation_id}/remove-both")
async def remove_conversation_both(conversation_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "*", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    conversation = await db.get(Conversation, conversation_id, with_for_update=True)
    if not conversation or not conversation.customer_id or conversation.admin_id is not None:
        return redirect("/admin/conversations", "missing")
    now = now_utc()
    eligible = select(ConversationMessage.provider_message_id).where(
        ConversationMessage.conversation_id == conversation.id,
        ConversationMessage.provider_message_id.is_not(None),
        ConversationMessage.provider_message_id != "0",
        ConversationMessage.direction.in_(("inbound", "outbound")),
        ConversationMessage.deleted_from_chat.is_(False),
    )
    if conversation.platform == "telegram":
        # An edited message's archive timestamp can be newer than the original.
        eligible = eligible.where(ConversationMessage.created_at >= now - timedelta(hours=48),
                                  ConversationMessage.revision == 1)
    eligible = eligible.distinct()
    existing = select(OutboxMessage.provider_message_id).where(
        OutboxMessage.conversation_id == conversation.id, OutboxMessage.operation == "delete",
        OutboxMessage.status.in_(("pending", "processing", "sent")), OutboxMessage.provider_message_id.is_not(None),
    )
    ids = list(await db.scalars(eligible.where(ConversationMessage.provider_message_id.not_in(existing))))
    streak = random_token(12)
    for index, provider_id in enumerate(ids):
        db.add(OutboxMessage(
            dedupe_key=f"panel-delete:{streak}:{index}", platform=conversation.platform, chat_id=conversation.chat_id,
            conversation_id=conversation.id, operation="delete", provider_message_id=provider_id, body="",
        ))
    # Assign both timestamps explicitly so onupdate cannot make the conversation visible again.
    conversation.updated_at = now
    conversation.panel_hidden_at = now
    _audit(db, admin, "conversation.remove_both", "conversation", conversation.id, {"queued": len(ids)})
    await db.commit()
    return redirect("/admin/conversations", "conversation-delete-queued" if ids else "conversation-no-deletable")


def _broadcast_channels() -> dict[str, str]:
    channels = {}
    if settings.telegram_bot_token:
        channels["telegram"] = "تلگرام"
    if settings.bale_bot_token:
        channels["bale"] = "بله"
    return channels


def _broadcast_recipients(platforms: list[str]):
    # Keep customer conversations only, including those hidden from a colleague's list.
    linked_staff = select(PlatformIdentity.id).where(
        PlatformIdentity.platform == Conversation.platform,
        PlatformIdentity.chat_id == Conversation.chat_id,
        PlatformIdentity.admin_id.is_not(None),
    ).exists()
    return select(Conversation.id, Conversation.platform, Conversation.chat_id).where(
        Conversation.platform.in_(platforms), Conversation.customer_id.is_not(None),
        Conversation.admin_id.is_(None), ~linked_staff,
    )


@router.get("/broadcasts")
async def broadcasts_page(request: Request, db: AsyncSession = Depends(get_session), batch: str = ""):
    guard = await _guard(request, db, "*")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    history = list(await db.scalars(select(Broadcast).order_by(Broadcast.created_at.desc()).limit(10)))
    active = await db.get(Broadcast, batch) if re.fullmatch(r"[a-f0-9-]{36}", batch) else None
    counts = {}
    if active:
        counts = dict((await db.execute(select(OutboxMessage.status, func.count()).where(
            OutboxMessage.dedupe_key.startswith(f"broadcast:{active.id}:")
        ).group_by(OutboxMessage.status))).all())
    return _page(request, "broadcasts.html", admin, auth, channels=_broadcast_channels(),
                 history=history, active=active, counts=counts)


@router.post("/broadcasts")
async def broadcast_submit(request: Request, db: AsyncSession = Depends(get_session),
                           body: str = Form(""), audience: str = Form("all"),
                           batch: str = Form(""), confirmation: str = Form("")):
    guard = await _guard(request, db, "*", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    channels = _broadcast_channels()
    selected = list(channels) if audience == "all" else [audience] if audience in channels else []
    body = body.strip()
    if not selected or not 0 < len(body) <= 4000:
        return redirect("/admin/broadcasts", "broadcast-invalid")
    recipients = _broadcast_recipients(selected)
    if batch and not re.fullmatch(r"[a-f0-9-]{36}", batch):
        return redirect("/admin/broadcasts", "broadcast-invalid")
    if batch and await db.get(Broadcast, batch):
        return redirect(f"/admin/broadcasts?batch={batch}")
    rows = (await db.execute(recipients.order_by(Conversation.id))).all()
    if not rows:
        return redirect("/admin/broadcasts", "broadcast-empty")
    preview_id = batch or new_id()
    snapshot = json.dumps(["broadcast-preview", auth.csrf_token, preview_id, audience, body,
                           [tuple(row) for row in rows]], ensure_ascii=False)
    if not batch:
        return _page(request, "broadcasts.html", admin, auth, preview=body, audience=audience,
                     count=len(rows), batch=preview_id, confirmation=digest_token(snapshot), channels=channels)
    if not constant_time_token_match(snapshot, confirmation):
        return redirect("/admin/broadcasts", "broadcast-audience-changed")
    now = now_utc()
    db.add(Broadcast(id=batch, admin_id=admin.id, body=body, audience=audience, recipient_count=len(rows)))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if await db.get(Broadcast, batch):
            return redirect(f"/admin/broadcasts?batch={batch}")
        raise
    for start in range(0, len(rows), 250):
        messages, jobs = [], []
        for index, (conversation_id, platform, chat_id) in enumerate(rows[start:start + 250], start):
            message_id = new_id()
            messages.append(dict(id=message_id, conversation_id=conversation_id, direction="outbound",
                                 actor_label=admin.display_name or admin.username, content=body,
                                 metadata_json={"delivery_status": "queued", "broadcast_id": batch}))
            jobs.append(dict(dedupe_key=f"broadcast:{batch}:{conversation_id}", platform=platform,
                             chat_id=chat_id, conversation_id=conversation_id, transcript_message_id=message_id,
                             operation="send", body=body, next_attempt_at=now + timedelta(seconds=index // 10)))
        await db.execute(insert(ConversationMessage), messages)
        await db.execute(insert(OutboxMessage), jobs)
    _audit(db, admin, "broadcast.queued", "broadcast", batch, {"audience": audience, "recipients": len(rows)})
    await db.commit()
    return redirect(f"/admin/broadcasts?batch={batch}")


@router.get("/conversations/{conversation_id}")
async def conversation_detail(conversation_id: str, request: Request, db: AsyncSession = Depends(get_session),
                             page: int = 1, logs: bool = False, q: str = ""):
    guard = await _guard(request, db, "customers.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    conversation = await db.get(Conversation, conversation_id, with_for_update=not logs and page == 1)
    if not conversation or not conversation.customer_id:
        return _page(request, "error.html", admin, auth, status_code=404, title="گفتگو پیدا نشد", message="این گفتگو در دسترس نیست.")
    project = await db.scalar(select(Project).where(Project.conversation_id == conversation.id).order_by(Project.created_at.desc()))
    if admin.role == Role.CONTRIBUTOR.value and (not project or project.assigned_admin_id != admin.id):
        return _page(request, "error.html", admin, auth, status_code=403, title="دسترسی مجاز نیست", message="این گفتگو به پروژهٔ واگذارشدهٔ شما متصل نیست.")
    search = q.strip()[:100] if logs else ""
    filters = [ConversationMessage.conversation_id == conversation.id]
    if not logs:
        filters.append(important_history())
    elif search:
        filters.append(ConversationMessage.content.ilike(f"%{_escaped_search(search)}%", escape="/"))
    shown_at = now_utc()
    total_messages = int(await db.scalar(select(func.count(ConversationMessage.id)).where(*filters)) or 0)
    page_count = max(1, (total_messages + 99) // 100)
    page = min(max(page, 1), page_count)
    messages = list((await db.scalars(select(ConversationMessage).where(*filters).order_by(
        ConversationMessage.created_at.desc(), ConversationMessage.revision.desc(), ConversationMessage.id.desc()
    ).offset((page - 1) * 100).limit(100))).all())
    messages.reverse()
    files = list((await db.scalars(select(ConversationFile).where(
        ConversationFile.conversation_id == conversation.id,
        ConversationFile.message_id.in_([message.id for message in messages]),
    ).order_by(ConversationFile.created_at))).all())
    mark_read = not logs and page == 1
    if mark_read:
        # Serialize updates to this colleague's read marker with the conversation row.
        await db.execute(select(Conversation.id).where(Conversation.id == conversation.id).with_for_update())
        marker = await db.get(ConversationRead, (admin.id, conversation.id))
        if marker is None:
            db.add(ConversationRead(admin_id=admin.id, conversation_id=conversation.id, read_at=shown_at))
        else:
            marker.read_at = shown_at
    customer = await db.get(Customer, conversation.customer_id)
    identity = await db.scalar(select(PlatformIdentity).where(
        PlatformIdentity.customer_id == conversation.customer_id,
        PlatformIdentity.platform == conversation.platform,
        PlatformIdentity.chat_id == conversation.chat_id,
    ).order_by(PlatformIdentity.last_seen_at.desc(), PlatformIdentity.id.desc()).limit(1))
    remote_removal = dict((await db.execute(
        select(OutboxMessage.status, func.count()).where(
            OutboxMessage.conversation_id == conversation.id, OutboxMessage.dedupe_key.startswith("panel-delete:"),
        ).group_by(OutboxMessage.status)
    )).all())
    if mark_read:
        await db.commit()
    return _page(request, "conversation_detail.html", admin, auth,
                 conversation=conversation, customer=customer, identity=identity, remote_removal=remote_removal,
                 project=project, messages=messages, files=files,
                 page=page, page_count=page_count, total_messages=total_messages, logs=logs, search=search,
                 can_send_files=has_permission(admin.role, "projects.manage"),
                 can_delete=admin.role == Role.OWNER.value,
                 can_reply=has_permission(admin.role, "messages.reply"))


@router.post("/conversations/{conversation_id}/reply")
async def conversation_reply(conversation_id: str, request: Request, db: AsyncSession = Depends(get_session),
                             body: str = Form(""), file: UploadFile | None = File(None)):
    guard = await _guard(request, db, "messages.reply", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    if file and file.filename and not has_permission(admin.role, "projects.manage"):
        return _page(request, "error.html", admin, auth, status_code=403,
                     title="دسترسی مجاز نیست", message="ارسال مستقیم فایل به مشتری با مدیر پروژه است.")
    conversation = await db.get(Conversation, conversation_id)
    text = body.strip()
    if not conversation or not conversation.customer_id or (not text and not (file and file.filename)):
        return redirect(f"/admin/conversations/{conversation_id}", "empty-reply")
    project = await db.scalar(select(Project).where(Project.conversation_id == conversation.id))
    if admin.role == Role.CONTRIBUTOR.value and (not project or project.assigned_admin_id != admin.id):
        return _page(request, "error.html", admin, auth, status_code=403, title="دسترسی مجاز نیست", message="این گفتگو در دسترس شما نیست.")
    if file and file.filename and await db.scalar(select(Project.id).where(
        Project.conversation_id == conversation.id, Project.staged_payment.is_(True),
        Project.archived_at.is_(None), Project.status.not_in(TERMINAL),
    ).limit(1)):
        return redirect(f"/admin/conversations/{conversation.id}", "stage-file-guard")
    target = f"/admin/conversations/{conversation.id}"
    try:
        document = await _save_reply_document(db, conversation, file, text)
    except UploadRejected:
        return redirect(target, "reply-file-rejected")
    await _queue_customer_message(db, conversation, admin, text, f"conversation-reply:{conversation.id}:{random_token(12)}", document=document)
    if project:
        db.add(ProjectEvent(project_id=project.id, actor_type="admin", actor_id=str(admin.id), event_type="reply", note=(text or (document.original_name if document else ""))[:1000], private=False))
    _audit(db, admin, "conversation.reply", "conversation", conversation.id, {})
    await _commit_reply(db, document)
    return redirect(f"/admin/conversations/{conversation.id}", "reply-queued")


@router.post("/conversations/{conversation_id}/delete-transcript")
async def delete_transcript(conversation_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "*", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    if admin.role != Role.OWNER.value:
        return _page(request, "error.html", admin, auth, status_code=403, title="دسترسی مجاز نیست", message="فقط مالک اصلی می‌تواند آرشیو را پاک کند.")
    conversation = await db.get(Conversation, conversation_id)
    if not conversation:
        return redirect("/admin/conversations", "missing")
    count = int(await db.scalar(select(func.count(ConversationMessage.id)).where(
        ConversationMessage.conversation_id == conversation.id)) or 0)
    archived_files = list((await db.scalars(select(ConversationFile).where(
        ConversationFile.conversation_id == conversation.id))).all())
    archived_keys = [item.stored_key for item in archived_files]
    await db.execute(
        sql_update(OutboxMessage)
        .where(OutboxMessage.conversation_id == conversation.id)
        .values(status="canceled", body="", keyboard=None, provider_message_id=None,
                lease_until=None, transcript_message_id=None)
    )
    await db.execute(ConversationFile.__table__.delete().where(ConversationFile.conversation_id == conversation.id))
    await db.execute(ConversationMessage.__table__.delete().where(ConversationMessage.conversation_id == conversation.id))
    conversation.cleared_at = now_utc()
    conversation.state = "home"
    conversation.draft_data = {}
    conversation.ui_message_id = None
    _audit(db, admin, "conversation.transcript_deleted", "conversation", conversation.id, {"messages": count})
    await db.commit()
    upload_root = settings.uploads_dir.resolve()
    for key in archived_keys:
        still_project_file = await db.scalar(select(Attachment.id).where(Attachment.stored_key == key).limit(1))
        if not still_project_file and re.fullmatch(r"[a-f0-9]{32}", key):
            path = (upload_root / key).resolve()
            if path.parent == upload_root:
                path.unlink(missing_ok=True)
    return redirect(f"/admin/conversations/{conversation.id}", "transcript-deleted")


@router.get("/attachments/{attachment_id}")
async def download_attachment(attachment_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "projects.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    attachment = await db.get(Attachment, attachment_id)
    project = await db.get(Project, attachment.project_id) if attachment else None
    if not attachment or not project or (admin.role == Role.CONTRIBUTOR.value and project.assigned_admin_id != admin.id):
        return _page(request, "error.html", admin, auth, status_code=404, title="فایل پیدا نشد", message="فایل در دسترس نیست.")
    if not re.fullmatch(r"[a-f0-9]{32}", attachment.stored_key):
        return Response(status_code=404)
    root = settings.uploads_dir.resolve()
    path = (root / attachment.stored_key).resolve()
    if path.parent != root or not path.is_file():
        return Response(status_code=404)
    return FileResponse(path, media_type=attachment.mime_type, filename=safe_filename(attachment.original_name),
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/conversation-files/{file_id}")
async def download_conversation_file(file_id: str, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    archived = await db.get(ConversationFile, file_id)
    conversation = await db.get(Conversation, archived.conversation_id) if archived else None
    project = await db.scalar(select(Project).where(Project.conversation_id == conversation.id)) if conversation else None
    can_download = has_permission(admin.role, "customers.read") or (
        project is not None and (
            has_permission(admin.role, "projects.read") or (
                has_permission(admin.role, "projects.assigned.read") and project.assigned_admin_id == admin.id
            )
        )
    )
    if not archived or not conversation or not can_download:
        return _page(request, "error.html", admin, auth, status_code=404, title="فایل پیدا نشد", message="این فایل در دسترس نیست.")
    if not re.fullmatch(r"[a-f0-9]{32}", archived.stored_key):
        return Response(status_code=404)
    root = settings.uploads_dir.resolve()
    path = (root / archived.stored_key).resolve()
    if path.parent != root or not path.is_file():
        return Response(status_code=404)
    return FileResponse(path, media_type=archived.mime_type, filename=safe_filename(archived.original_name),
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/team")
async def team_page(request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "team.invite")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    members = list((await db.scalars(select(AdminUser).order_by(AdminUser.created_at))).all())
    invites = list((await db.scalars(select(AdminInvite).where(AdminInvite.used_at.is_(None),
                                                             AdminInvite.expires_at > now_utc())
                                     .order_by(AdminInvite.created_at.desc()).limit(50))).all())
    allowed_roles = [Role.REVIEWER, Role.CONTRIBUTOR, Role.SUPPORT]
    if admin.role == Role.OWNER.value:
        allowed_roles.insert(0, Role.MANAGER)
    return _page(request, "team.html", admin, auth, members=members, invites=invites,
                 allowed_roles=allowed_roles, role_labels={role.value: role_label(role.value) for role in Role},
                 invite_url=request.query_params.get("invite_url", ""), bot_link=request.query_params.get("bot_link", ""),
                 telegram_bot_available=bool(settings.telegram_bot_username and settings.telegram_bot_token),
                 bale_bot_available=bool(settings.bale_bot_username and settings.bale_bot_token))


@router.post("/team/invites")
async def create_invite(request: Request, db: AsyncSession = Depends(get_session), role: str = Form("")):
    guard = await _guard(request, db, "team.invite", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    allowed = {Role.REVIEWER.value, Role.CONTRIBUTOR.value, Role.SUPPORT.value}
    if admin.role == Role.OWNER.value:
        allowed.add(Role.MANAGER.value)
    if role not in allowed:
        return redirect("/admin/team", "role-not-allowed")
    token = random_token(32)
    db.add(AdminInvite(token_digest=digest_token(token), role=role, created_by=admin.id, expires_at=expires_in(hours=48)))
    _audit(db, admin, "team.invite_created", "invite", "", {"role": role})
    await db.commit()
    # URL fragment tokens are never included in the HTTP request or access logs.
    url = f"{settings.public_base_url.rstrip('/')}/admin/join#{token}"
    return _page(request, "team.html", admin, auth, members=list((await db.scalars(select(AdminUser).order_by(AdminUser.created_at))).all()),
                 invites=[], allowed_roles=[Role(role)], role_labels={item.value: role_label(item.value) for item in Role},
                 invite_url=url, bot_link="", notice_text="دعوت یک‌بارمصرف تا ۴۸ ساعت معتبر است.",
                 telegram_bot_available=bool(settings.telegram_bot_username and settings.telegram_bot_token),
                 bale_bot_available=bool(settings.bale_bot_username and settings.bale_bot_token))


@router.post("/team/{target_id}/bot-link")
async def create_bot_link(target_id: int, request: Request, db: AsyncSession = Depends(get_session),
                          platform: str = Form("")):
    guard = await _guard(request, db, "team.invite", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    target = await db.get(AdminUser, target_id)
    if admin.role != Role.OWNER.value and admin.id != target_id:
        return _page(request, "error.html", admin, auth, status_code=403,
                     title="دسترسی مجاز نیست", message="مدیر پروژه فقط می‌تواند اتصال پیام‌رسان حساب خودش را بسازد.")
    username = settings.telegram_bot_username if platform == "telegram" else settings.bale_bot_username if platform == "bale" else ""
    if not target or not target.active or not username:
        return redirect("/admin/team", "bot-link-unavailable")
    if await db.scalar(select(PlatformIdentity.id).where(
        PlatformIdentity.admin_id == target.id, PlatformIdentity.platform == platform,
    ).limit(1)):
        return redirect("/admin/team", "member-already-linked")
    token = random_token(24)
    db.add(BotLinkChallenge(token_digest=digest_token(token), admin_id=target.id, platform=platform,
                            expires_at=expires_in(hours=1)))
    _audit(db, admin, "team.bot_link_created", "admin", str(target.id), {"platform": platform})
    await db.commit()
    scheme = "https://t.me" if platform == "telegram" else "https://ble.ir"
    url = f"{scheme}/{username}?start=link_{token}"
    members = list((await db.scalars(select(AdminUser).order_by(AdminUser.created_at))).all())
    return _page(request, "team.html", admin, auth, members=members, invites=[], allowed_roles=[], role_labels={item.value: role_label(item.value) for item in Role}, invite_url="", bot_link=url,
                 notice_text="لینک اتصال یک‌بارمصرف است و یک ساعت اعتبار دارد.",
                 telegram_bot_available=bool(settings.telegram_bot_username and settings.telegram_bot_token),
                 bale_bot_available=bool(settings.bale_bot_username and settings.bale_bot_token))


@router.post("/team/{target_id}/role")
async def change_member_role(target_id: int, request: Request, db: AsyncSession = Depends(get_session),
                             role: str = Form("")):
    guard = await _guard(request, db, "*", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    member = await db.get(AdminUser, target_id, with_for_update=True)
    if not member or member.role == Role.OWNER.value or role not in {item.value for item in Role if item != Role.OWNER}:
        return redirect("/admin/team", "cannot-manage-member")
    if member.role != role:
        _audit(db, admin, "team.role_changed", "admin", str(member.id), {"from": member.role, "to": role})
        member.role = role
        member.session_version += 1
    await db.commit()
    return redirect("/admin/team", "member-role-updated")


@router.post("/team/{target_id}/deactivate")
@router.post("/team/{target_id}/reactivate")
@router.post("/team/{target_id}/delete")
async def change_member(target_id: int, request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "*", post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, _ = guard
    target = await db.get(AdminUser, target_id, with_for_update=True)
    if admin.role != Role.OWNER.value or not target or target.id == admin.id or target.role == Role.OWNER.value:
        return redirect("/admin/team", "cannot-manage-member")

    action = request.url.path.rsplit("/", 1)[-1]
    if action == "reactivate":
        if not target.active:
            target.active = True
            assignments = list(await db.scalars(select(Project).where(
                Project.assigned_admin_id == target.id, Project.archived_at.is_(None),
                Project.status.not_in(TERMINAL), Project.work_due_at > now_utc(),
            )))
            for project in assignments:
                await schedule_reminders(db, project, target, "telegram")
            _audit(db, admin, "team.reactivated", "admin", str(target.id), {})
        await db.commit()
        return redirect("/admin/team", "member-reactivated")

    target.active = False
    target.session_version += 1
    await db.execute(delete(AdminSession).where(AdminSession.admin_id == target.id))
    await db.execute(delete(BotLinkChallenge).where(BotLinkChallenge.admin_id == target.id))
    # Cancel outstanding team notices before removing the chat's staff association.
    staff_chats = select(Conversation.id).where(Conversation.admin_id == target.id)
    await db.execute(sql_update(OutboxMessage).where(
        OutboxMessage.conversation_id.in_(staff_chats),
        OutboxMessage.status.in_(("pending", "processing")),
    ).values(status="canceled", body="", keyboard=None, lease_until=None))
    await db.execute(sql_update(Conversation).where(Conversation.admin_id == target.id)
                     .values(state="home", draft_data={}, ui_message_id=None))

    if action == "delete":
        # Invitations reference their creator with ON DELETE RESTRICT.
        await db.execute(delete(AdminInvite).where(AdminInvite.created_by == target.id))
        _audit(db, admin, "team.deleted", "admin", str(target.id), {})
        await db.delete(target)
        notice = "member-deleted"
    else:
        await db.execute(delete(AdminInvite).where(AdminInvite.created_by == target.id, AdminInvite.used_at.is_(None)))
        _audit(db, admin, "team.deactivated", "admin", str(target.id), {})
        notice = "member-deactivated"
    await db.commit()
    return redirect("/admin/team", notice)


@router.get("/profile")
async def profile_page(request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    return _page(request, "profile.html", admin, auth)


@router.post("/profile/password")
async def profile_password(request: Request, db: AsyncSession = Depends(get_session),
                           current_password: str = Form(""), new_password: str = Form(""),
                           password_confirm: str = Form("")):
    guard = await _guard(request, db, post=True)
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    if not await asyncio.to_thread(verify_password, current_password, admin.password_hash) or new_password != password_confirm:
        return redirect("/admin/profile", "password-mismatch")
    try:
        admin.password_hash = await asyncio.to_thread(hash_password, new_password)
    except ValueError:
        return redirect("/admin/profile", "password-policy")
    admin.session_version += 1
    _audit(db, admin, "auth.password_changed", "admin", str(admin.id), {})
    await db.commit()
    return redirect("/admin/login", "password-updated")


@router.get("/audit")
async def audit_page(request: Request, db: AsyncSession = Depends(get_session)):
    guard = await _guard(request, db, "reports.read")
    if not isinstance(guard, tuple):
        return guard
    admin, auth = guard
    entries = list((await db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()).limit(300))).all())
    return _page(request, "audit.html", admin, auth, entries=entries)
