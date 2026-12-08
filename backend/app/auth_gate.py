"""The gate in front of every request when the sign-in is on (``KRONOS_AUTH=on``).

With the sign-in off (the default) it does nothing at all: no lookup, no cookie, no header.

With it on, for every HTTP request, in this order:

1. **Cross-site writes are refused.** A POST/PUT/PATCH/DELETE whose ``Origin`` names another host,
   or that the browser marks ``Sec-Fetch-Site: cross-site`` / ``same-site``, gets a 403 — even on
   the sign-in endpoints, so another site cannot sign you in to its account either (login CSRF).
   A request without those headers (the CLI, curl) is not refused here.
2. **Who is asking** is worked out from ``Authorization: Bearer kronos_pat_…`` (a CLI token) or
   else the ``kronos_session`` cookie (a browser). It is put in ``request.state.auth``.
3. **Public paths** pass as they are: the static files, ``/healthz``, the manifest, the service
   worker, robots.txt, the two sign-in pages and the four sign-in endpoints.
4. **Nobody signed in**: a page asked for by a browser is redirected to ``/login`` (or to
   ``/setup`` before the first enrollment); anything else gets a 401 in JSON.
5. **A browser write must carry its CSRF token** (``X-CSRF-Token``, the value of the
   ``kronos_csrf`` cookie, checked against the session row): otherwise a 403.
6. **A CLI token cannot manage the sign-in** (``/api/auth/*`` other than ``status``): 403.
7. **A read-only CLI token cannot write**: any POST/PUT/PATCH/DELETE is a 403, except the three
   POSTs that only compute and store nothing (``READ_ONLY_POSTS``).

The database is reached through the same ``get_session`` dependency the routes use (including a
test's override of it), in a worker thread, so the event loop never waits on SQLite.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from urllib.parse import quote, urlsplit

from fastapi import FastAPI
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from app import config
from app.database import get_session
from app.services import access_log, auth

SESSION_COOKIE = "kronos_session"
CSRF_COOKIE = "kronos_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

PUBLIC_PATHS = frozenset(
    {
        "/healthz",
        "/manifest.json",
        "/sw.js",
        "/robots.txt",
        "/login",
        "/setup",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/setup/begin",
        "/api/auth/setup/complete",
        "/api/auth/passkey/login/begin",
        "/api/auth/passkey/login/complete",
    }
)
PUBLIC_PREFIXES = ("/static/",)
# Paths where knowing who is asking matters even though anyone may ask.
IDENTITY_ON_PUBLIC = frozenset({"/login", "/setup", "/api/auth/status", "/api/auth/login"})
# What a CLI token may do under /api/auth/.
TOKEN_AUTH_PATHS = frozenset({"/api/auth/status"})
# POSTs that compute an answer and write nothing (each rolls back or never touches the session),
# so a read-only token may use them. The clock's ``dry_run`` is not here: it shares its path with
# the real clock-in, and the gate does not read bodies.
READ_ONLY_POSTS = frozenset(
    {"/api/entries/preview", "/api/freelance/payouts/preview", "/api/freelance/calc"}
)


def is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)


def safe_next(raw: str | None) -> str:
    """A same-site path to go back to after signing in; anything else becomes ``/``."""
    if not raw or not raw.startswith("/") or raw.startswith("//") or "\\" in raw:
        return "/"
    # Browsers drop tabs and newlines from a URL: "/\t/evil.example" would become "//evil…"
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return "/"
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return "/"
    return raw


@contextmanager
def db_session(app: FastAPI) -> Iterator[Session]:
    """A session from the app's ``get_session`` (or the override a test put in its place)."""
    factory: Callable[[], Iterator[Session]] = app.dependency_overrides.get(
        get_session, get_session
    )
    gen = factory()
    session = next(gen)
    try:
        yield session
    finally:
        gen.close()


def origin_allowed(request: Request) -> bool:
    """Whether a write may come from where the browser says it comes from."""
    site = request.headers.get("sec-fetch-site")
    if site in ("cross-site", "same-site"):
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True  # not a browser, or a browser too old to say: the CSRF token still applies
    origin = origin.strip().rstrip("/").lower()
    if origin in config.auth_trusted_origins():
        return True
    host = (request.headers.get("host") or "").strip().lower()
    netloc = urlsplit(origin).netloc
    return bool(host) and netloc == host


def _identify(app: FastAPI, request: Request) -> auth.Identity | None:
    bearer = request.headers.get("authorization", "")
    with db_session(app) as db:
        if bearer.lower().startswith("bearer "):
            row, first_in_hour = auth.use_api_token(db, bearer[7:].strip())
            if row is None:
                return None
            user = db.get(auth.AuthUser, row.user_id)
            if user is None:
                return None
            if first_in_hour:  # the access log notes a token's use once an hour, not every call
                access_log.record(
                    db,
                    "token_used",
                    request=request,
                    username=user.username,
                    detail=f"{row.name} ({'read only' if row.scope == 'read' else 'read & write'})",
                )
                db.commit()
            return auth.Identity(
                kind="token",
                user_id=user.id,
                username=user.username,
                token_id=row.id,
                token_name=row.name,
                token_scope=row.scope,
            )
        session_row = auth.find_session(db, request.cookies.get(SESSION_COOKIE))
        if session_row is None:
            return None
        user = db.get(auth.AuthUser, session_row.user_id)
        if user is None:
            return None
        return auth.Identity(
            kind="session",
            user_id=user.id,
            username=user.username,
            session_id=session_row.id,
            csrf_token=session_row.csrf_token,
        )


def _enrolled(app: FastAPI) -> bool:
    with db_session(app) as db:
        return auth.is_enrolled(db)


def _wants_page(request: Request) -> bool:
    path = request.url.path
    return (
        request.method in ("GET", "HEAD")
        and not path.startswith("/api/")
        and "text/html" in request.headers.get("accept", "")
    )


def _deny(status: int, detail: str) -> Response:
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = 'Bearer realm="kronos"'
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


class AuthGateMiddleware:
    """Pure ASGI; see the module docstring for what it checks and in which order."""

    def __init__(self, app, fastapi_app: FastAPI) -> None:
        self.app = app
        self.fastapi_app = fastapi_app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not config.auth_enabled():
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope["path"]
        method = scope["method"].upper()
        unsafe = method not in SAFE_METHODS

        if unsafe and not origin_allowed(request):
            await _deny(403, "Cross-site request refused.")(scope, receive, send)
            return

        public = is_public(path)
        identity = None
        if not public or path in IDENTITY_ON_PUBLIC:
            identity = await run_in_threadpool(_identify, self.fastapi_app, request)
        scope.setdefault("state", {})["auth"] = identity

        if public:
            await self.app(scope, receive, send)
            return

        if identity is None:
            if _wants_page(request):
                enrolled = await run_in_threadpool(_enrolled, self.fastapi_app)
                if not enrolled:
                    target = "/setup"
                else:
                    query = scope["query_string"].decode("latin-1")
                    here = path + (f"?{query}" if query else "")
                    target = "/login" if here == "/" else f"/login?next={quote(here, safe='')}"
                response: Response = RedirectResponse(target, status_code=303)
                response.headers["Cache-Control"] = "no-store"
            else:
                response = _deny(401, "Sign in first.")
            await response(scope, receive, send)
            return

        if identity.kind == "session" and unsafe:
            sent = request.headers.get(CSRF_HEADER, "")
            if not sent or not hmac.compare_digest(sent, identity.csrf_token or ""):
                await _deny(403, "CSRF check failed: reload the page.")(scope, receive, send)
                return

        if (
            identity.kind == "token"
            and path.startswith("/api/auth/")
            and path not in TOKEN_AUTH_PATHS
        ):
            await _deny(403, "A CLI token cannot manage the sign-in; use the browser.")(
                scope, receive, send
            )
            return

        if identity.read_only and unsafe and not (method == "POST" and path in READ_ONLY_POSTS):
            await _deny(
                403,
                f"This CLI token ({identity.token_name}) is read-only: it cannot change anything. "
                "Make a read-and-write token in Settings → Security if it has to.",
            )(scope, receive, send)
            return

        await self.app(scope, receive, send)
