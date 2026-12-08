"""One change set per request that writes: the context the history records into.

For every POST / PUT / PATCH / DELETE, a ``history.RequestContext`` is set for the time of the
request: what the action is called ("Logged a day"), and who did it — the signed-in user and how
(a browser, a CLI token by name), or, with the sign-in off, the kind of client. The rows its
commits change are recorded into one change set (services/history.py), and the answer carries the
set's id in ``X-Kronos-Change``, which is how the page offers "Undo" right after a save.

Inside the sign-in gate (it reads the identity the gate found), outside the routes.
"""

from __future__ import annotations

from app.services import history

SAFE = frozenset({"GET", "HEAD", "OPTIONS"})


def _who(scope) -> tuple[str | None, str]:
    identity = (scope.get("state") or {}).get("auth")
    if identity is not None:
        if identity.kind == "token":
            return identity.username, f"CLI token “{identity.token_name}”"
        return identity.username, "browser"
    agent = dict(scope.get("headers") or []).get(b"user-agent", b"").decode("latin-1")
    return None, "CLI" if agent.startswith("kronos-cli") else "browser"


class HistoryContextMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope["method"].upper() in SAFE:
            await self.app(scope, receive, send)
            return
        method, path = scope["method"].upper(), scope["path"]
        who, via = _who(scope)
        ctx = history.RequestContext(
            label=history.label_for(method, path), method=method, path=path, who=who, via=via
        )
        token = history.current.set(ctx)

        async def send_with_change(message) -> None:
            if message["type"] == "http.response.start" and ctx.set_id is not None:
                headers = [*message["headers"], (b"x-kronos-change", str(ctx.set_id).encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_change)
        finally:
            history.current.reset(token)
