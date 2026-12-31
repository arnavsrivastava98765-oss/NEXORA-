from __future__ import annotations

import hmac
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router as api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import CSRFManager, SlidingWindowRateLimiter, validate_host_header
from app.database.session import Base, ensure_owner_columns, init_db
from app.models import entities  # noqa: F401
from app.services.auth_vault import AUTH_COOKIE_NAME, verify_session_cookie

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_CSRF_EXEMPT_PATHS = frozenset({"/api/v1/health", "/api/v1/session"})
_VISITOR_COOKIE_NAME = "nexora_visitor_id"
_VISITOR_RE = re.compile(r"^[a-f0-9]{32}$")


def _apply_security_headers(response: Response) -> Response:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.nexora_log_level, redact_messages=cfg.nexora_log_redact_messages)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        cfg.validate_startup_safety()
        engine, _sf = init_db(cfg)
        Base.metadata.create_all(bind=engine)
        ensure_owner_columns(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="NEXORA — FRIDAY Edition API",
        version="0.1.0",
        docs_url="/api/docs" if cfg.nexora_env == "development" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    csrf_seed = (cfg.nexora_auth_token.strip() or os.environ.get("VERCEL_DEPLOYMENT_ID", "")) if cfg.is_vercel else ""
    app.state.csrf = CSRFManager(seed=csrf_seed)
    app.state.rate_limiter = SlidingWindowRateLimiter(max_requests=180, window_seconds=60)
    app.state.get_rate_limiter = SlidingWindowRateLimiter(max_requests=240, window_seconds=60)
    app.state.settings = cfg

    # Register security_boundary FIRST so CORSMiddleware (registered LAST) wraps it cleanly
    @app.middleware("http")
    async def security_boundary(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method == "OPTIONS":
            return _apply_security_headers(await call_next(request))

        # 1. Host header validation (DNS rebinding defense; Vercel edge validates Host in cloud)
        if cfg.nexora_env != "test":
            host = request.headers.get("host")
            if not validate_host_header(host, cfg.nexora_host, cfg.nexora_allow_public_bind or cfg.is_vercel):
                return _apply_security_headers(
                    JSONResponse(status_code=400, content={"detail": "Invalid Host header."})
                )

        # 2. Optional Bearer auth (required whenever bound off loopback)
        auth_token = cfg.nexora_auth_token.strip()
        if auth_token and request.url.path != "/api/v1/health":
            provided = request.headers.get("authorization", "")
            expected = f"Bearer {auth_token}"
            if not hmac.compare_digest(provided, expected):
                return _apply_security_headers(
                    JSONResponse(status_code=401, content={"detail": "Authentication required."})
                )

        client_key = request.client.host if request.client else "local"

        # 3. Origin + CSRF + rate limit on mutating API calls
        if request.method not in _SAFE_METHODS and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin:
                orig_norm = origin.rstrip("/")
                parsed_orig = urlparse(orig_norm)
                host_hdr = (request.headers.get("host") or "").strip().lower()
                is_same_vercel_origin = (
                    cfg.is_vercel
                    and parsed_orig.scheme == "https"
                    and bool(host_hdr)
                    and parsed_orig.netloc.lower() == host_hdr
                )
                if orig_norm not in cfg.allowed_origins and not is_same_vercel_origin:
                    return _apply_security_headers(
                        JSONResponse(status_code=403, content={"detail": "Cross-origin mutating request blocked."})
                    )
            if cfg.nexora_env != "test" and request.url.path not in _CSRF_EXEMPT_PATHS:
                csrf_hdr = request.headers.get("x-nexora-csrf")
                if not app.state.csrf.verify(csrf_hdr):
                    return _apply_security_headers(
                        JSONResponse(status_code=403, content={"detail": "Missing or invalid CSRF token."})
                    )
            if not app.state.rate_limiter.allow(client_key):
                return _apply_security_headers(
                    JSONResponse(status_code=429, content={"detail": "Rate limit exceeded."})
                )
        elif request.url.path.startswith("/api/"):
            if not app.state.get_rate_limiter.allow(client_key):
                return _apply_security_headers(
                    JSONResponse(status_code=429, content={"detail": "Rate limit exceeded."})
                )

        # Per-browser private workspace identity (signed account cookie overrides guest cookie).
        new_visitor_cookie: str | None = None
        if request.url.path.startswith("/api/") and request.url.path != "/api/v1/health":
            acct_uid = verify_session_cookie(request.cookies.get(AUTH_COOKIE_NAME), cfg)
            raw_vid = (request.cookies.get(_VISITOR_COOKIE_NAME) or "").strip().lower()
            if acct_uid:
                request.state.user_id = acct_uid
                request.state.owner_id = f"u:{acct_uid}"
            elif _VISITOR_RE.match(raw_vid):
                request.state.user_id = None
                request.state.owner_id = f"v:{raw_vid}"
            elif cfg.is_vercel:
                new_visitor_cookie = secrets.token_hex(16)
                request.state.user_id = None
                request.state.owner_id = f"v:{new_visitor_cookie}"
            else:
                request.state.user_id = None
                request.state.owner_id = "local"

        response = _apply_security_headers(await call_next(request))
        if new_visitor_cookie:
            response.set_cookie(
                key=_VISITOR_COOKIE_NAME,
                value=new_visitor_cookie,
                httponly=True,
                secure=cfg.is_vercel,
                samesite="lax",
                path="/",
                max_age=31536000,
            )
        return response

    # Registered last so CORS runs outermost (handles OPTIONS preflight + attaches headers to errors)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Nexora-CSRF"],
    )

    app.include_router(api_router)
    return app


app = create_app()
