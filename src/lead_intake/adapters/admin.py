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
    Permission,
)
from lead_intake.application.use_cases.edit_lead import EditLead
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.domain.lead import Category, Status
from lead_intake.infrastructure.persistence.postgres import PostgresUnitOfWork

COOKIE = "lead_admin"
NOTICE_COOKIE = "lead_edit_result"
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
    database_url: str | None, password: str, *, viewer_password: str | None = None
) -> web.Application:
    auth = AdminAuth(password, viewer_password)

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

    async def form(request: web.Request, current: AdminSession):
        data = await request.post()
        submitted = data.get("csrf")
        if not isinstance(submitted, str) or not secrets.compare_digest(
            current.csrf.encode(), submitted.encode()
        ):
            raise web.HTTPForbidden()
        return data

    async def dashboard(request: web.Request) -> web.Response:
        current = session(request)
        if current is None:
            return page(
                "login.html", invalid_password=request.query.get("error") == "login"
            )
        if not current.allows(Permission.READ_LEADS):
            raise web.HTTPForbidden()
        query = request.query.get("q", "").strip()
        selected_status = request.query.get("status", "")
        if selected_status not in STATUSES:
            selected_status = ""
        leads = await list_leads.execute()
        counts = Counter(lead.status for lead in leads)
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
            total=len(leads),
            counts=counts,
            selected_status=selected_status,
            query=query,
            categories=CATEGORIES,
            statuses=STATUSES,
            csrf=current.csrf,
            can_edit=current.allows(Permission.EDIT_LEADS),
            result=notice,
        )
        if notice is not None:
            response.del_cookie(NOTICE_COOKIE)
        return response

    async def login(request: web.Request) -> web.Response:
        nonlocal next_login
        if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden()
        if session(request) is not None:
            raise web.HTTPSeeOther("/")
        data = await request.post()
        submitted = data.get("password", "")
        now = monotonic()
        if now < next_login:
            return page("login.html", status=429, rate_limited=True)
        token = auth.login(submitted) if isinstance(submitted, str) else None
        if token is None:
            next_login = now + 2
            raise web.HTTPSeeOther("/?error=login")
        response = web.HTTPSeeOther("/")
        response.set_cookie(
            COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
            samesite="Strict", secure=request.secure,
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
        if not current.allows(Permission.EDIT_LEADS):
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

    app = web.Application(client_max_size=16 * 1024)
    app.add_routes([
        web.get("/", dashboard),
        web.get("/static/admin.css", stylesheet),
        web.post("/login", login),
        web.post("/logout", logout),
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
        ),
        host="0.0.0.0",
        port=8080,
        access_log=None,
    )
