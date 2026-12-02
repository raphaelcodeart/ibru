import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.db import SessionLocal
from app.routes import auth, clients, dashboard, distributions, mamify, payments, portal, settings, tools
from app.web import NotAuthenticated, check_csrf, redirect, templates

cfg = get_settings()
app = FastAPI(title="IBRU", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(check_csrf)])
app.add_middleware(SessionMiddleware, secret_key=cfg.session_secret, session_cookie="ibru_session",
                   max_age=12 * 3600, same_site="lax", https_only=cfg.cookie_secure)
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; script-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(NotAuthenticated)
async def _not_auth(request: Request, exc: NotAuthenticated):
    return redirect(exc.args[0] if exc.args else "/login")


log = logging.getLogger("ibru")


def _error_page(request: Request, code: int, detail: str):
    return templates.TemplateResponse(request, "error.html", {"code": code, "detail": detail,
                                                              "user": None, "messages": [], "path": ""},
                                      status_code=code)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    detail = exc.detail
    if exc.status_code == 404 and detail == "Not Found":
        detail = "Pagina non trovata"
    elif exc.status_code == 405:
        detail = "Operazione non consentita da questo indirizzo"
    return _error_page(request, exc.status_code, str(detail))


@app.exception_handler(RequestValidationError)
async def _bad_input(request: Request, exc: RequestValidationError):
    # Never the raw JSON of the validator: a clear page, the details only in the log.
    log.info("Richiesta non valida su %s: %s", request.url.path, exc.errors()[:3])
    return _error_page(request, 400, "Alcuni dati inviati non sono validi: torna indietro, controlla e riprova.")


@app.exception_handler(Exception)
async def _crash(request: Request, exc: Exception):
    log.exception("Errore interno su %s %s", request.method, request.url.path)
    return _error_page(request, 500, "Si è verificato un errore imprevisto: riprova tra poco. Se continua, segnalalo indicando ora e pagina.")


@app.get("/health", response_class=PlainTextResponse, dependencies=[])
def health() -> str:
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return "ok"


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> HTMLResponse:
    return redirect("/static/favicon.png")


for module in (auth, mamify, portal, dashboard, clients, distributions, payments, settings, tools):
    app.include_router(module.router)
