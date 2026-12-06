import os
import secrets
from collections import Counter
from pathlib import Path
from time import monotonic

from aiohttp import web
from jinja2 import Environment, FileSystemLoader, select_autoescape

from lead_intake.application.use_cases.edit_lead import EditLead
from lead_intake.application.use_cases.list_leads import ListLeads
from lead_intake.domain.lead import Category, Status
from lead_intake.infrastructure.persistence.postgres import PostgresUnitOfWork

COOKIE = "lead_admin"
SESSION_SECONDS = 8 * 60 * 60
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


def create_app(database_url: str | None, password: str) -> web.Application:
    if len(password) < 8:
        raise ValueError("WEB_ADMIN_PASSWORD must contain at least 8 characters")

    def uow_factory() -> PostgresUnitOfWork:
        return PostgresUnitOfWork(database_url)

    list_leads = ListLeads(uow_factory)
    edit_lead = EditLead(uow_factory)
    sessions: dict[str, tuple[str, float]] = {}
    next_login = 0.0

    def session(request: web.Request) -> str | None:
        token = request.cookies.get(COOKIE, "")
        entry = sessions.get(token)
        if entry is None:
            return None
        csrf, expiry = entry
        if expiry <= monotonic():
            sessions.pop(token, None)
            return None
        return csrf

    async def form(request: web.Request):
        csrf = session(request)
        if csrf is None:
            raise web.HTTPSeeOther("/")
        data = await request.post()
        submitted = data.get("csrf")
        if not isinstance(submitted, str) or not secrets.compare_digest(
            csrf.encode(), submitted.encode()
        ):
            raise web.HTTPForbidden()
        return data

    async def dashboard(request: web.Request) -> web.Response:
        csrf = session(request)
        if csrf is None:
            return page(
                "login.html", invalid_password=request.query.get("error") == "login"
            )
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
        return page(
            "dashboard.html",
            leads=matches,
            total=len(leads),
            counts=counts,
            selected_status=selected_status,
            query=query,
            categories=CATEGORIES,
            statuses=STATUSES,
            csrf=csrf,
            result=request.query.get("result"),
        )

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
        if not isinstance(submitted, str) or not secrets.compare_digest(
            submitted.encode(), password.encode()
        ):
            next_login = now + 2
            raise web.HTTPSeeOther("/?error=login")
        for token, (_, expiry) in list(sessions.items()):
            if expiry <= now:
                sessions.pop(token)
        token = secrets.token_urlsafe(32)
        sessions[token] = (secrets.token_urlsafe(32), now + SESSION_SECONDS)
        response = web.HTTPSeeOther("/")
        response.set_cookie(
            COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
            samesite="Strict", secure=request.secure,
        )
        return response

    async def logout(request: web.Request) -> web.Response:
        await form(request)
        sessions.pop(request.cookies[COOKIE], None)
        response = web.HTTPSeeOther("/")
        response.del_cookie(COOKIE)
        return response

    async def save(request: web.Request) -> web.Response:
        data = await form(request)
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
        result = "saved" if updated else "conflict"
        raise web.HTTPSeeOther(f"/?result={result}#{lead_id}")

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
    web.run_app(
        create_app(
            os.getenv("DATABASE_URL"),
            os.getenv("WEB_ADMIN_PASSWORD", ""),
        ),
        host="0.0.0.0",
        port=8080,
        access_log=None,
    )
