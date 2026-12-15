"""Application factory.

Run locally with ``python -m app`` or, in production,
``uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

import stripe
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from .auth import CSRFError, LoginRequired
from .billing import Billing
from .config import Settings, load_settings
from .db import init_db
from .llm import AnthropicLLM, StructuredLLM
from .web import render, router

BASE_DIR = Path(__file__).parent
_UNSET = object()

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "form-action 'self' https://checkout.stripe.com https://billing.stripe.com; "
    "frame-ancestors 'none'; base-uri 'self'"
)


def create_app(
    settings: Settings | None = None,
    *,
    llm: StructuredLLM | None | object = _UNSET,
    stripe_client: stripe.StripeClient | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "stripe"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    app = FastAPI(title="Generator Tool", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.SessionLocal = init_db(settings.database_url)
    if llm is _UNSET:
        llm = (
            AnthropicLLM(model=settings.anthropic_model, effort=settings.anthropic_effort, secret=settings.secret_key)
            if settings.llm_mode == "anthropic"
            else None
        )
    app.state.llm = llm
    app.state.billing = Billing(settings, stripe_client)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="generator_tool_session",
        max_age=14 * 24 * 3600,
        same_site="lax",
        https_only=settings.is_production,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    app.include_router(router)

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        return RedirectResponse(f"/login?next={quote(exc.next_url, safe='/?=&')}", status_code=303)

    @app.exception_handler(CSRFError)
    async def _csrf(request: Request, exc: CSRFError):
        return render(request, "error.html", {
            "title": "Session expired",
            "message": "Your session expired or the form was submitted twice. Go back, refresh the page and try again.",
        }, status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            title, message = "Page not found", "We couldn't find that page."
        else:
            title, message = "Something went wrong", str(exc.detail)
        return render(request, "error.html", {"title": title, "message": message}, status_code=exc.status_code)

    return app
