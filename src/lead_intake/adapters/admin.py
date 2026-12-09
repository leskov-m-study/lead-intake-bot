import logging
import os
import secrets
from collections import Counter
from pathlib import Path
from time import monotonic

from aiohttp import web
from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader, select_autoescape

from lead_intake.adapters.admin_auth import (
    SESSION_SECONDS,
    AdminAuth,
    AdminSession,
)
from lead_intake.adapters.telegram_login import (
    CALLBACK_PATH,
    FLOW_COOKIE,
    FLOW_SECONDS,
    TelegramLogin,
    TelegramLoginError,
)
from lead_intake.application.use_cases.edit_lead import EditLead
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.domain.access import Permission, Role
from lead_intake.domain.lead import Category, Status
from lead_intake.infrastructure.persistence.postgres import PostgresUnitOfWork

COOKIE = "lead_admin"
NOTICE_COOKIE = "lead_edit_result"
LOGGER = logging.getLogger(__name__)
CATEGORIES = {
    Category.DESIGN: "Дизайн",
    Category.WEBSITE: "Сайт",
    Category.ONLINE_STORE: "Интернет-магазин",
    Category.CRM: "CRM",
    Category.SEO: "SEO",
    Category.LANDING_PAGE: "Лендинг",
    Category.OTHER: "Другое",
}
STATUSES = {
    Status.NEW: "Новая",
    Status.IN_PROGRESS: "В работе",
    Status.DONE: "Готово",
    Status.REJECTED: "Отклонена",
}
UI_DIRECTORY = Path(__file__).with_name("admin_ui")
TEMPLATES = Environment(
    loader=FileSystemLoader(UI_DIRECTORY / "templates"),
    autoescape=select_autoescape(("html",)),
    trim_blocks=True,
    lstrip_blocks=True,
)


def page(template: str, *, status: int = 200, **context: object) -> web.Response:
    return web.Response(
        text=TEMPLATES.get_template(template).render(context),
        content_type="text/html",
        status=status,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'self'; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


async def stylesheet(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(UI_DIRECTORY / "static" / "admin.css")


def create_app(
    database_url: str | None,
    password: str,
    *,
    viewer_password: str | None = None,
    telegram_login: TelegramLogin | None = None,
) -> web.Application:
    auth = AdminAuth(password or None, viewer_password)
    if not password and telegram_login is None:
        raise ValueError("Set WEB_ADMIN_PASSWORD or configure Telegram Login")

    def uow_factory() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(database_url)

    list_leads = ListLeads(uow_factory)
    edit_lead = EditLead(uow_factory)
    next_login = 0.0

    def session(request: web.Request) -> AdminSession | None:
        return auth.session(request.cookies.get(COOKIE, ""))

    def require_session(request: web.Request) -> AdminSession:
        current = session(request)
        if current is None:
            raise web.HTTPSeeOther("/")
        return current

    async def session_permissions(current: AdminSession) -> frozenset[Permission]:
        if current.telegram_user_id is None:
            return current.password_permissions
        async with uow_factory() as uow:
            return await uow.users.permissions(current.telegram_user_id)

    async def form(request: web.Request, current: AdminSession):
        data = await request.post()
        submitted = data.get("csrf")
        if not isinstance(submitted, str) or not secrets.compare_digest(
            current.csrf.encode(), submitted.encode()
        ):
            raise web.HTTPForbidden()
        return data

    def login_page(*, status: int = 200, **context: object) -> web.Response:
        return page(
            "login.html",
            status=status,
            password_enabled=auth.password_enabled,
            telegram_enabled=telegram_login is not None,
            **context,
        )

    async def dashboard(request: web.Request) -> web.Response:
        current = session(request)
        if current is None:
            error = request.query.get("error")
            return login_page(
                invalid_password=error == "login",
                telegram_error=error,
            )
        permissions = await session_permissions(current)
        if Permission.READ_LEADS in permissions:
            leads = await list_leads.execute()
        elif Permission.READ_OWN_LEADS in permissions and current.telegram_user_id:
            leads = await list_leads.execute(telegram_user_id=current.telegram_user_id)
        else:
            auth.revoke(current)
            response = web.HTTPSeeOther("/?error=telegram-access")
            response.del_cookie(COOKIE)
            raise response
        can_read_metrics = Permission.READ_METRICS in permissions
        query = request.query.get("q", "").strip()
        selected_status = request.query.get("status", "")
        if selected_status not in STATUSES:
            selected_status = ""
        search_term = query.casefold()
        matches = [
            lead for lead in leads
            if (not selected_status or lead.status == selected_status)
            and search_term in " ".join((
                f"#{lead.id}",
                f"@{lead.username}" if lead.username else "",
                str(lead.telegram_user_id),
                lead.transcription or lead.original_text,
                CATEGORIES[lead.category],
            )).casefold()
        ]
        notice = request.cookies.get(NOTICE_COOKIE)
        response = page(
            "dashboard.html",
            leads=matches,
            total=len(leads) if can_read_metrics else None,
            counts=Counter(lead.status for lead in leads) if can_read_metrics else None,
            selected_status=selected_status,
            query=query,
            categories=CATEGORIES,
            statuses=STATUSES,
            csrf=current.csrf,
            can_edit=Permission.EDIT_LEADS in permissions,
            can_read_metrics=can_read_metrics,
            can_manage_users=Permission.MANAGE_USERS in permissions,
            result=notice,
        )
        if notice is not None:
            response.del_cookie(NOTICE_COOKIE)
        return response

    async def login(request: web.Request) -> web.Response:
        nonlocal next_login
        if not auth.password_enabled:
            raise web.HTTPNotFound()
        origin = request.headers.get("Origin")
        public_https = telegram_login is not None and origin == telegram_login.origin
        if not public_https and origin != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if session(request) is not None:
            raise web.HTTPSeeOther("/")
        data = await request.post()
        submitted = data.get("password", "")
        now = monotonic()
        if now < next_login:
            return login_page(status=429, rate_limited=True)
        token = auth.login(submitted) if isinstance(submitted, str) else None
        if token is None:
            next_login = now + 2
            raise web.HTTPSeeOther("/?error=login")
        response = web.HTTPSeeOther("/")
        response.set_cookie(
            COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
            samesite="Strict", secure=public_https or request.secure,
        )
        raise response

    async def telegram_start(request: web.Request) -> web.Response:
        if telegram_login is None:
            raise web.HTTPNotFound()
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
        if telegram_login is None:
            raise web.HTTPNotFound()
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
                async with uow_factory() as uow:
                    if telegram_id == telegram_login.admin_id:
                        await uow.users.bootstrap_admin(telegram_id)
                    permissions = await uow.users.permissions(telegram_id)
                    await uow.commit()
                if permissions & {Permission.READ_LEADS, Permission.READ_OWN_LEADS}:
                    token = auth.login_telegram(telegram_id)
                    target = "/"
                else:
                    target = "/?error=telegram-access"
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

    async def logout(request: web.Request) -> web.Response:
        current = require_session(request)
        await form(request, current)
        auth.revoke(current)
        response = web.HTTPSeeOther("/")
        response.del_cookie(COOKIE)
        response.del_cookie(NOTICE_COOKIE)
        raise response

    async def save(request: web.Request) -> web.Response:
        current = require_session(request)
        if Permission.EDIT_LEADS not in await session_permissions(current):
            raise web.HTTPForbidden()
        data = await form(request, current)
        lead_id = request.match_info["lead_id"]
        try:
            category = Category(data["category"])
            status = Status(data["status"])
            previous_category = Category(data["previous_category"])
            previous_status = Status(data["previous_status"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="Некорректные данные заявки") from None
        updated = await edit_lead.execute(
            lead_id, category, status, previous_category, previous_status
        )
        response = web.HTTPSeeOther(f"/#{lead_id}")
        response.set_cookie(
            NOTICE_COOKIE,
            "saved" if updated else "conflict",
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
        raise web.HTTPSeeOther("/users")

    app = web.Application(client_max_size=16 * 1024)
    app.add_routes([
        web.get("/", dashboard),
        web.get("/static/admin.css", stylesheet),
        web.post("/login", login),
        web.get("/auth/telegram", telegram_start, allow_head=False),
        web.get(CALLBACK_PATH, telegram_callback, allow_head=False),
        web.post("/logout", logout),
        web.get("/users", users_page),
        web.post(r"/users/{user_id:[0-9]{1,19}}/manager", set_manager),
        web.post(r"/leads/{lead_id:[a-f0-9-]{36}}", save),
    ])
    return app


if __name__ == "__main__":
    load_dotenv()
    web.run_app(
        create_app(
            os.getenv("DATABASE_URL"),
            os.getenv("WEB_ADMIN_PASSWORD", ""),
            viewer_password=os.getenv("WEB_VIEWER_PASSWORD"),
            telegram_login=TelegramLogin.from_environment(),
        ),
        host="0.0.0.0",
        port=8080,
        access_log=None,
    )
