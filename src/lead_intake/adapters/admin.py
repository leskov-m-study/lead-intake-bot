import logging
import os
import secrets
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiohttp import web
from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader, select_autoescape

from lead_intake.adapters.admin_auth import (
    SESSION_SECONDS,
    AdminAuth,
    AdminSession,
)
from lead_intake.adapters.telegram.lead_chat import send_lead_message
from lead_intake.adapters.telegram.status_notifications import (
    TelegramLeadStatusNotifier,
)
from lead_intake.adapters.telegram_login import (
    CALLBACK_PATH,
    FLOW_COOKIE,
    FLOW_SECONDS,
    TelegramLogin,
    TelegramLoginError,
)
from lead_intake.adapters.telegram_mini_app import MINI_APP_PATH, verify_init_data
from lead_intake.application.dto.lead import LeadDTO
from lead_intake.application.use_cases.edit_lead import EditLead
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.domain.access import Permission, Role
from lead_intake.domain.lead import Category, Lead, Status
from lead_intake.domain.lead_message import MAX_MESSAGE_LENGTH
from lead_intake.infrastructure.persistence.postgres import PostgresUnitOfWork

COOKIE = "lead_admin"
NOTICE_COOKIE = "lead_edit_result"
MINI_COOKIE = "__Host-lead_mini"
MINI_NOTICE_COOKIE = "__Host-lead_mini_notice"
LOGGER = logging.getLogger(__name__)
CATEGORIES = {
    Category.DESIGN: "Дизайн",
    Category.WEBSITE: "Сайт",
    Category.ONLINE_STORE: "Интернет-магазин",
    Category.CRM: "CRM",
    Category.SEO: "SEO",
    Category.LANDING_PAGE: "Лендинг",
    Category.OTHER: "Другое",
    Category.UNKNOWN: "Неизвестный тип",
}
STATUSES = {
    Status.NEW: "Новая",
    Status.IN_PROGRESS: "В работе",
    Status.DONE: "Готово",
    Status.REJECTED: "Отклонена",
}
CHAT_ROLES = {
    Role.GUEST: "Клиент",
    Role.MANAGER: "Менеджер",
    Role.ADMIN: "Администратор",
}
ASSIGNMENT_FILTERS = {
    "": "Все заявки",
    "mine": "Назначенные мне",
    "unassigned": "Без ответственного",
}
UI_DIRECTORY = Path(__file__).with_name("admin_ui")
TEMPLATES = Environment(
    loader=FileSystemLoader(UI_DIRECTORY / "templates"),
    autoescape=select_autoescape(("html",)),
    trim_blocks=True,
    lstrip_blocks=True,
)


def page(template: str, *, mini_app: bool = False, **context: object) -> web.Response:
    frame_ancestors = "https://web.telegram.org" if mini_app else "'none'"
    scripts = (
        "script-src 'self' https://telegram.org; "
        if template == "mini_app_login.html"
        else ""
    )
    return web.Response(
        text=TEMPLATES.get_template(template).render(
            context, prefix=MINI_APP_PATH if mini_app else ""
        ),
        content_type="text/html",
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'self'; "
                "img-src 'self'; media-src 'self'; "
                f"{scripts}base-uri 'none'; form-action 'self'; "
                f"frame-ancestors {frame_ancestors}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


async def stylesheet(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIRECTORY / "static" / "admin.css")


async def mini_app_script(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIRECTORY / "static" / "mini_app.js")


def is_mini_app(request: web.Request) -> bool:
    return request.path == MINI_APP_PATH or request.path.startswith(f"{MINI_APP_PATH}/")


def media_range(
    request: web.Request, size: int
) -> tuple[int, int, int, dict[str, str]]:
    headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes",
    }
    if "Range" not in request.headers:
        return 0, size, 200, headers
    try:
        start, stop, _ = request.http_range.indices(size)
        if stop <= start:
            raise ValueError
    except ValueError:
        raise web.HTTPRequestRangeNotSatisfiable(
            headers={**headers, "Content-Range": f"bytes */{size}"}
        ) from None
    headers["Content-Range"] = f"bytes {start}-{stop - 1}/{size}"
    return start, stop, 206, headers


def set_mini_cookie(
    response: web.StreamResponse, name: str, value: str, max_age: int
) -> None:
    response.headers.add(
        "Set-Cookie",
        f"{name}={value}; Path=/; Max-Age={max_age}; "
        "Secure; HttpOnly; SameSite=None; Partitioned",
    )


def daily_lead_counts(leads: list[LeadDTO], today: date) -> list[tuple[date, int]]:
    days = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    counts = dict.fromkeys(days, 0)
    for lead in leads:
        day = lead.created_at.astimezone(UTC).date()
        if day in counts:
            counts[day] += 1
    return list(counts.items())


def can_work_on_lead(
    lead: Lead | LeadDTO, user_id: int, permissions: frozenset[Permission]
) -> bool:
    return Permission.EDIT_LEADS in permissions and (
        Permission.MANAGE_USERS in permissions or lead.assignee_id == user_id
    )


def can_see_lead(
    lead: Lead | LeadDTO,
    user_id: int,
    permissions: frozenset[Permission],
    *,
    include_unassigned: bool = False,
) -> bool:
    if Permission.READ_LEADS in permissions and (
        Permission.MANAGE_USERS in permissions
        or lead.assignee_id == user_id
        or (include_unassigned and lead.assignee_id is None)
    ):
        return True
    return Permission.READ_OWN_LEADS in permissions and lead.telegram_user_id == user_id


def create_app(
    database_url: str | None,
    *,
    telegram_login: TelegramLogin,
    telegram_bot_token: str | None = None,
) -> web.Application:
    auth = AdminAuth()

    def uow_factory() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(database_url)

    list_leads = ListLeads(uow_factory)
    notification_bot = Bot(telegram_bot_token) if telegram_bot_token else None
    status_notifier = (
        TelegramLeadStatusNotifier(notification_bot) if notification_bot else None
    )
    edit_lead = EditLead(uow_factory, status_notifier)

    def session(request: web.Request) -> AdminSession | None:
        cookie = MINI_COOKIE if is_mini_app(request) else COOKIE
        return auth.session(request.cookies.get(cookie, ""))

    def require_session(request: web.Request) -> AdminSession:
        current = session(request)
        if current is None:
            raise web.HTTPSeeOther(MINI_APP_PATH if is_mini_app(request) else "/")
        return current

    async def session_permissions(current: AdminSession) -> frozenset[Permission]:
        async with uow_factory() as uow:
            return await uow.users.permissions(current.telegram_user_id)

    async def visible_lead(
        uow: PostgresUnitOfWork,
        request: web.Request,
        current: AdminSession,
        *,
        for_update: bool = False,
    ) -> tuple[Lead, frozenset[Permission]]:
        permissions = await uow.users.permissions(current.telegram_user_id)
        lead = await uow.leads.get(request.match_info["lead_id"], for_update=for_update)
        if lead is None or not can_see_lead(
            lead, current.telegram_user_id, permissions, include_unassigned=True
        ):
            raise web.HTTPNotFound()
        return lead, permissions

    async def login_token(telegram_id: int) -> str | None:
        async with uow_factory() as uow:
            if telegram_id == telegram_login.admin_id:
                await uow.users.bootstrap_admin(telegram_id)
            permissions = await uow.users.permissions(telegram_id)
            await uow.commit()
        if permissions & {Permission.READ_LEADS, Permission.READ_OWN_LEADS}:
            return auth.login_telegram(telegram_id)
        return None

    async def form(request: web.Request, current: AdminSession):
        data = await request.post()
        submitted = data.get("csrf")
        if not isinstance(submitted, str) or not secrets.compare_digest(
            current.csrf.encode(), submitted.encode()
        ):
            raise web.HTTPForbidden()
        return data

    async def dashboard(request: web.Request) -> web.Response:
        mini_app = is_mini_app(request)
        current = session(request)
        if current is None:
            if mini_app:
                return page(
                    "mini_app_login.html",
                    mini_app=True,
                    telegram_error=request.query.get("error"),
                    logged_out=request.query.get("logout") == "1",
                )
            return page("login.html", telegram_error=request.query.get("error"))
        permissions = await session_permissions(current)
        can_read_queue = Permission.READ_LEADS in permissions
        if can_read_queue:
            leads = await list_leads.execute()
        elif Permission.READ_OWN_LEADS in permissions:
            leads = await list_leads.execute(telegram_user_id=current.telegram_user_id)
        else:
            auth.revoke(current)
            if mini_app:
                response = web.HTTPSeeOther(f"{MINI_APP_PATH}?error=telegram-access")
                set_mini_cookie(response, MINI_COOKIE, "", 0)
            else:
                response = web.HTTPSeeOther("/?error=telegram-access")
                response.del_cookie(COOKIE)
            raise response
        can_read_metrics = Permission.READ_METRICS in permissions
        daily_activity = (
            daily_lead_counts(leads, datetime.now(UTC).date())
            if can_read_metrics
            else []
        )
        assignment = request.query.get("assignment", "")
        if not can_read_queue or assignment not in ASSIGNMENT_FILTERS:
            assignment = ""
        leads = [
            lead for lead in leads
            if can_see_lead(
                lead, current.telegram_user_id, permissions,
                include_unassigned=assignment == "unassigned",
            )
        ]
        if assignment == "mine":
            leads = [
                lead for lead in leads if lead.assignee_id == current.telegram_user_id
            ]
        elif assignment == "unassigned":
            leads = [lead for lead in leads if lead.assignee_id is None]
        query = request.query.get("q", "").strip()
        selected_status = request.query.get("status", "")
        if selected_status not in STATUSES:
            selected_status = ""
        search_term = query.casefold()
        search_matches = [
            lead for lead in leads
            if search_term in " ".join((
                f"#{lead.id}",
                f"@{lead.username}" if lead.username else "",
                str(lead.telegram_user_id),
                lead.description or "",
                lead.transcription or lead.original_text,
                lead.deadline or "",
                lead.budget or "",
                lead.assignee_name or "",
                CATEGORIES[lead.category],
            )).casefold()
        ]
        matches = [
            lead for lead in search_matches
            if not selected_status or lead.status == selected_status
        ]
        attachments_by_lead = {}
        if matches:
            async with uow_factory() as uow:
                attachments_by_lead = await uow.attachments.list_leads(
                    [lead.id for lead in matches]
                )
        notice = request.cookies.get(MINI_NOTICE_COOKIE if mini_app else NOTICE_COOKIE)
        response = page(
            "dashboard.html",
            mini_app=mini_app,
            leads=matches,
            attachments_by_lead=attachments_by_lead,
            total=len(search_matches),
            counts=Counter(lead.status for lead in search_matches),
            workable_leads={
                lead.id for lead in matches
                if can_work_on_lead(lead, current.telegram_user_id, permissions)
            },
            selected_status=selected_status,
            assignment=assignment,
            assignment_filters=ASSIGNMENT_FILTERS if can_read_queue else {},
            query=query,
            categories=CATEGORIES,
            statuses=STATUSES,
            csrf=current.csrf,
            can_claim=(
                Permission.EDIT_LEADS in permissions
                and Permission.MANAGE_USERS not in permissions
            ),
            can_read_metrics=can_read_metrics,
            daily_activity=daily_activity,
            activity_scale=max((count for _, count in daily_activity), default=0) or 1,
            can_manage_users=Permission.MANAGE_USERS in permissions,
            can_play_voice=bool(telegram_bot_token),
            result=notice,
        )
        if notice is not None:
            if mini_app:
                set_mini_cookie(response, MINI_NOTICE_COOKIE, "", 0)
            else:
                response.del_cookie(NOTICE_COOKIE)
        return response

    async def telegram_start(request: web.Request) -> web.Response:
        if session(request) is not None:
            raise web.HTTPSeeOther("/")
        location, flow = telegram_login.start()
        response = web.HTTPSeeOther(location, headers={"Cache-Control": "no-store"})
        response.set_cookie(
            FLOW_COOKIE, flow, max_age=FLOW_SECONDS, secure=True,
            httponly=True, samesite="Lax", path="/",
        )
        raise response

    async def telegram_callback(request: web.Request) -> web.Response:
        target = "/?error=telegram"
        token = None
        state = request.query.get("state")
        code = request.query.get("code")
        flow = request.cookies.get(FLOW_COOKIE)
        if request.query.get("error"):
            LOGGER.warning("Telegram Login callback reports a provider error")
        elif not (flow and state and code):
            LOGGER.warning(
                "Incomplete Telegram Login callback (cookie=%s, state=%s, code=%s)",
                bool(flow), bool(state), bool(code),
            )
        else:
            try:
                telegram_id = await telegram_login.finish(flow, state, code)
            except TelegramLoginError as error:
                LOGGER.warning("Telegram Login failed: %s", error)
            else:
                token = await login_token(telegram_id)
                target = "/" if token is not None else "/?error=telegram-access"
        response = web.HTTPSeeOther(
            target,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        response.set_cookie(
            FLOW_COOKIE, "", max_age=0, secure=True,
            httponly=True, samesite="Lax", path="/",
        )
        if token is not None:
            response.set_cookie(
                COOKIE, token, max_age=SESSION_SECONDS, secure=True,
                httponly=True, samesite="Lax",
            )
        raise response

    async def mini_app_login(request: web.Request) -> web.Response:
        if request.headers.get("Origin") != telegram_login.origin:
            raise web.HTTPForbidden()
        data = await request.post()
        init_data = data.get("init_data")
        telegram_id = (
            verify_init_data(init_data, telegram_login.client_id)
            if isinstance(init_data, str)
            else None
        )
        if telegram_id is None:
            raise web.HTTPSeeOther(f"{MINI_APP_PATH}?error=telegram")
        token = await login_token(telegram_id)
        if token is None:
            raise web.HTTPSeeOther(f"{MINI_APP_PATH}?error=telegram-access")
        response = web.HTTPSeeOther(
            MINI_APP_PATH, headers={"Cache-Control": "no-store"}
        )
        set_mini_cookie(response, MINI_COOKIE, token, SESSION_SECONDS)
        raise response

    async def logout(request: web.Request) -> web.Response:
        current = require_session(request)
        await form(request, current)
        auth.revoke(current)
        if is_mini_app(request):
            response = web.HTTPSeeOther(f"{MINI_APP_PATH}?logout=1")
            set_mini_cookie(response, MINI_COOKIE, "", 0)
            set_mini_cookie(response, MINI_NOTICE_COOKIE, "", 0)
            raise response
        response = web.HTTPSeeOther("/")
        response.del_cookie(COOKIE)
        response.del_cookie(NOTICE_COOKIE)
        raise response

    async def save(request: web.Request) -> web.Response:
        current = require_session(request)
        data = await form(request, current)
        async with uow_factory() as uow:
            lead, permissions = await visible_lead(uow, request, current)
            if not can_work_on_lead(lead, current.telegram_user_id, permissions):
                raise web.HTTPForbidden()
        required_assignee_id = (
            None if Permission.MANAGE_USERS in permissions else current.telegram_user_id
        )
        try:
            category = Category(data["category"])
            status = Status(data["status"])
            previous_category = Category(data["previous_category"])
            previous_status = Status(data["previous_status"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="Некорректные данные заявки") from None
        updated = await edit_lead.execute(
            lead.id, category, status, previous_category, previous_status,
            required_assignee_id=required_assignee_id,
        )
        notice = "saved" if updated else "conflict"
        if is_mini_app(request):
            response = web.HTTPSeeOther(f"{MINI_APP_PATH}#{lead.id}")
            set_mini_cookie(response, MINI_NOTICE_COOKIE, notice, 60)
            raise response
        response = web.HTTPSeeOther(f"/#{lead.id}")
        response.set_cookie(
            NOTICE_COOKIE,
            notice,
            max_age=60,
            httponly=True,
            samesite="Strict",
            secure=request.secure,
        )
        raise response

    async def users_page(request: web.Request) -> web.Response:
        current = require_session(request)
        if Permission.MANAGE_USERS not in await session_permissions(current):
            raise web.HTTPForbidden()
        async with uow_factory() as uow:
            users = await uow.users.list()
        return page(
            "users.html",
            mini_app=is_mini_app(request),
            users=users,
            admin_role=Role.ADMIN,
            manager_role=Role.MANAGER,
            csrf=current.csrf,
            can_manage_users=True,
            active_page="users",
        )

    async def set_manager(request: web.Request) -> web.Response:
        current = require_session(request)
        if Permission.MANAGE_USERS not in await session_permissions(current):
            raise web.HTTPForbidden()
        data = await form(request, current)
        action = data.get("action")
        target = int(request.match_info["user_id"])
        if action not in ("grant", "revoke") or not 0 < target < 2**63:
            raise web.HTTPBadRequest()
        async with uow_factory() as uow:
            if not await uow.users.set_manager(target, action == "grant"):
                raise web.HTTPNotFound()
            await uow.commit()
        target = f"{MINI_APP_PATH}/users" if is_mini_app(request) else "/users"
        raise web.HTTPSeeOther(target)

    async def lead_voice(request: web.Request) -> web.Response:
        current = require_session(request)
        if not telegram_bot_token:
            raise web.HTTPNotFound()
        async with uow_factory() as uow:
            lead, _ = await visible_lead(uow, request, current)
        if not lead.voice_file_id:
            raise web.HTTPNotFound()
        try:
            async with Bot(telegram_bot_token).context() as bot:
                audio = await bot.download(lead.voice_file_id, timeout=30)
        except (OSError, TelegramAPIError, TimeoutError):
            raise web.HTTPBadGateway() from None
        if audio is None:
            raise web.HTTPBadGateway()
        body = audio.read()
        start, stop, status, headers = media_range(request, len(body))
        return web.Response(
            body=body[start:stop],
            content_type="audio/ogg",
            headers=headers,
            status=status,
        )

    async def lead_attachment(request: web.Request) -> web.Response:
        current = require_session(request)
        try:
            attachment_id = UUID(request.match_info["attachment_id"])
        except ValueError:
            raise web.HTTPNotFound() from None
        async with uow_factory() as uow:
            lead, _ = await visible_lead(uow, request, current)
            attachment = await uow.attachments.get_lead(lead.id, attachment_id)
            if attachment is None:
                raise web.HTTPNotFound()
            start, stop, status, headers = media_range(request, attachment.size)
            if request.method == "HEAD":
                body = None
                headers["Content-Length"] = str(stop - start)
            else:
                body = await uow.attachments.read_lead(
                    lead.id, attachment_id, start, stop
                )
                if body is None:
                    raise web.HTTPNotFound()
        disposition = "attachment" if request.query.get("download") == "1" else "inline"
        headers["Content-Disposition"] = (
            f"{disposition}; filename*=UTF-8''{quote(attachment.name, safe='')}"
        )
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return web.Response(
            body=body,
            content_type=attachment.media_type,
            status=status,
            headers=headers,
        )

    async def lead_page(request: web.Request, *, show_chat: bool) -> web.Response:
        current = require_session(request)
        async with uow_factory() as uow:
            lead, permissions = await visible_lead(uow, request, current)
            can_edit = can_work_on_lead(lead, current.telegram_user_id, permissions)
            can_view_chat = can_edit
            if show_chat and not can_view_chat:
                raise web.HTTPForbidden()
            messages = await uow.lead_messages.list(lead.id) if show_chat else []
            attachments = await uow.attachments.list_lead(lead.id)
            can_manage_users = Permission.MANAGE_USERS in permissions
            can_transfer = lead.assignee_id is not None and (
                can_manage_users
                or (can_edit and lead.assignee_id == current.telegram_user_id)
            )
            managers = await uow.users.list_managers() if can_transfer else []
        return page(
            "lead_chat.html",
            mini_app=is_mini_app(request),
            lead=lead,
            messages=messages,
            show_chat=show_chat,
            can_view_chat=can_view_chat,
            attachments=attachments,
            roles=CHAT_ROLES,
            viewer_id=current.telegram_user_id,
            request_id=uuid4().hex,
            max_message_length=MAX_MESSAGE_LENGTH,
            invalid=request.query.get("error") == "message",
            delivery_enabled=notification_bot is not None,
            csrf=current.csrf,
            categories=CATEGORIES,
            statuses=STATUSES,
            can_play_voice=bool(telegram_bot_token),
            can_manage_users=can_manage_users,
            can_claim=Permission.EDIT_LEADS in permissions and not can_manage_users,
            transfer_targets=[
                manager
                for manager in managers
                if manager.telegram_user_id != lead.assignee_id
            ],
            assignment_result=request.query.get("assignment_result"),
        )

    async def lead_details(request: web.Request) -> web.Response:
        return await lead_page(request, show_chat=False)

    async def lead_chat(request: web.Request) -> web.Response:
        return await lead_page(request, show_chat=True)

    async def assign_lead(request: web.Request) -> web.StreamResponse:
        current = require_session(request)
        data = await form(request, current)
        actor_id = current.telegram_user_id
        async with uow_factory() as uow:
            lead, permissions = await visible_lead(uow, request, current)
            if Permission.EDIT_LEADS not in permissions:
                raise web.HTTPForbidden()
            action = data.get("action")
            if action == "claim":
                if not await uow.users.lock_manager(actor_id):
                    raise web.HTTPForbidden()
                updated = await uow.leads.assign(lead.id, actor_id, None)
            elif action == "transfer":
                is_admin = Permission.MANAGE_USERS in permissions
                if not is_admin and (
                    lead.assignee_id != actor_id
                    or not await uow.users.lock_manager(actor_id)
                ):
                    raise web.HTTPForbidden()
                try:
                    target_id = int(data["manager_id"])
                    expected = int(data["expected_assignee_id"])
                except (KeyError, ValueError, TypeError):
                    raise web.HTTPBadRequest(text="Выберите менеджера") from None
                if not 0 < target_id < 2**63 or not 0 < expected < 2**63:
                    raise web.HTTPBadRequest(text="Выберите менеджера")
                if expected != lead.assignee_id:
                    updated = False
                elif not await uow.users.lock_manager(target_id):
                    raise web.HTTPBadRequest(text="Выбранный пользователь не менеджер")
                else:
                    updated = await uow.leads.assign(lead.id, target_id, expected)
            else:
                raise web.HTTPBadRequest()
            if updated:
                await uow.commit()
        prefix = MINI_APP_PATH if is_mini_app(request) else ""
        if Permission.MANAGE_USERS not in permissions and (
            action == "transfer" or not updated
        ):
            target = prefix or "/"
            if action == "claim":
                target += "?assignment=unassigned"
            raise web.HTTPSeeOther(target)
        result = "saved" if updated else "conflict"
        raise web.HTTPSeeOther(
            f"{prefix}/leads/{lead.id}/chat?assignment_result={result}"
        )

    async def post_chat_message(request: web.Request) -> web.StreamResponse:
        current = require_session(request)
        data = await form(request, current)
        raw_body = data.get("body")
        body = raw_body.strip() if isinstance(raw_body, str) else ""
        async with uow_factory() as uow:
            lead, permissions = await visible_lead(
                uow, request, current, for_update=True
            )
            if not can_work_on_lead(lead, current.telegram_user_id, permissions):
                raise web.HTTPForbidden()
            if notification_bot is None:
                raise web.HTTPServiceUnavailable(text="Отправка в Telegram недоступна")
            prefix = MINI_APP_PATH if is_mini_app(request) else ""
            location = f"{prefix}/leads/{lead.id}/chat"
            if not body or len(body) > MAX_MESSAGE_LENGTH or "\x00" in body:
                raise web.HTTPSeeOther(f"{location}?error=message#chat")
            raw_request_id = data.get("request_id")
            if not isinstance(raw_request_id, str) or len(raw_request_id) != 32:
                raise web.HTTPBadRequest()
            try:
                request_id = UUID(hex=raw_request_id)
            except ValueError:
                raise web.HTTPBadRequest() from None
            role = (
                Role.ADMIN if Permission.MANAGE_USERS in permissions else Role.MANAGER
            )
            message_id = await uow.lead_messages.add(
                lead.id, current.telegram_user_id, role, body, request_id
            )
            await uow.commit()
        if message_id is not None:
            telegram_id = await send_lead_message(
                notification_bot, lead.telegram_user_id, lead.id, body
            )
            async with uow_factory() as uow:
                await uow.lead_messages.record_delivery(message_id, telegram_id)
                await uow.commit()
        raise web.HTTPSeeOther(f"{location}#chat")

    def dashboard_routes(prefix: str) -> list[web.RouteDef]:
        lead_path = f"{prefix}/leads/{{lead_id:[a-f0-9-]{{36}}}}"
        return [
            web.get(prefix or "/", dashboard),
            web.post(f"{prefix}/logout", logout),
            web.get(f"{prefix}/users", users_page),
            web.post(f"{prefix}/users/{{user_id:[0-9]{{1,19}}}}/manager", set_manager),
            web.get(lead_path, lead_details),
            web.post(lead_path, save),
            web.post(f"{lead_path}/assignment", assign_lead),
            web.get(f"{lead_path}/voice", lead_voice),
            web.get(
                f"{lead_path}/attachments/{{attachment_id:[a-f0-9-]{{36}}}}",
                lead_attachment,
            ),
            web.get(f"{lead_path}/chat", lead_chat),
            web.post(f"{lead_path}/chat", post_chat_message),
        ]

    async def close_notification_bot(_app: web.Application) -> None:
        if notification_bot is not None:
            await notification_bot.session.close()

    app = web.Application(client_max_size=16 * 1024)
    app.on_cleanup.append(close_notification_bot)
    app.add_routes([
        *dashboard_routes(""),
        *dashboard_routes(MINI_APP_PATH),
        web.get("/static/admin.css", stylesheet),
        web.get("/static/mini_app.js", mini_app_script),
        web.get("/auth/telegram", telegram_start, allow_head=False),
        web.get(CALLBACK_PATH, telegram_callback, allow_head=False),
        web.post(f"{MINI_APP_PATH}/login", mini_app_login),
    ])
    return app


if __name__ == "__main__":
    load_dotenv()
    web.run_app(
        create_app(
            os.getenv("DATABASE_URL"),
            telegram_login=TelegramLogin.from_environment(),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
        ),
        host="0.0.0.0",
        port=8080,
        access_log=None,
    )
