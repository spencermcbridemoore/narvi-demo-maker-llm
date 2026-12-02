"""The desktop grader's local API: the grader's routes, the desktop's own routes and the
built UI, behind the lock (DESKTOP_PLAN.md section 2).

The lock:
  * the server listens on 127.0.0.1 only (launcher.py), and every request must name
    that address and this port as its host, so a web page cannot reach it under another
    name (DNS rebinding);
  * a request from another page's origin is refused, and there is no CORS;
  * every request except the page itself and its built files carries the launch token
    in the X-Grader-Token header;
  * every answer carries a Content-Security-Policy that lets the page talk only to this
    server, load nothing from elsewhere, and be framed by nothing.
The page and its files hold no data. The window opens the page with the token after
"#", which a browser never sends to a server; the page sends it back as the header.

The grader grades with the model chosen in Settings (``routes.DesktopModels``), and says
"no provider set up yet" until there is one. Drafting is off for the whole first version
(decision 11). A request body the server cannot read is refused without repeating it,
so a key typed in Settings never comes back in an error.
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import APP_TITLE, VERSION
from .settings import SettingsFile

TOKEN_HEADER = b"x-grader-token"
PAGE = "desktop.html"   # the desktop UI's page in the built UI folder (frontend/dist-desktop)

DRAFTING_OFF = (
    "Drafting a rubric with AI is not part of this version of the desktop grader. "
    "Write the items yourself, or upload a rubric file."
)

SAMPLE_FIRST = (
    "Grade a sample first: the rubric as it is now has not had a sample round yet. Open the Sample "
    "step, grade a few answers, and check the AI's reasons before grading everything."
)

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
])
_SECURITY_HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
]


def configure_grader(store: SettingsFile) -> None:
    """What the grader may do in this process: no AI drafting, grading with the model chosen
    in Settings, and grading everything only after a sample round of the current rubric."""
    from ..grader import draft, runner
    from .routes import DesktopModels

    draft.DRAFTING_OFF = DRAFTING_OFF
    runner.MODEL_HOST = DesktopModels(store)
    runner.SAMPLE_FIRST = SAMPLE_FIRST


def _is_page_file(path: str) -> bool:
    """The page and its built files, served without the token."""
    return path in ("/", f"/{PAGE}", "/favicon.ico") or path.startswith("/assets/")


class Lock:
    """The lock as ASGI middleware around the whole app."""

    def __init__(self, app, token: str, port: int):
        self.app = app
        self.token = token.encode()
        self.hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}
        self.origins = {f"http://127.0.0.1:{port}".encode(), f"http://localhost:{port}".encode()}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":     # nothing else is served (no websockets)
            return
        values: dict[bytes, list[bytes]] = {}
        for name, value in scope["headers"]:
            values.setdefault(name.lower(), []).append(value)
        host = values.get(b"host", [])
        origin = values.get(b"origin", [])
        token = values.get(TOKEN_HEADER, [])
        if len(host) != 1 or host[0] not in self.hosts:
            await _refuse(send, 403, "This address is not the grader's.")
            return
        if len(origin) > 1 or (origin and origin[0] not in self.origins):
            await _refuse(send, 403, "Requests from other pages are not accepted.")
            return
        if not _is_page_file(scope["path"]) and not (
                len(token) == 1 and hmac.compare_digest(token[0], self.token)):
            await _refuse(send, 401, "This request did not come from the grader's window. "
                                     "Open the grader from its own window.")
            return

        api = not _is_page_file(scope["path"])

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += _SECURITY_HEADERS
                if api:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _refuse(send, status: int, message: str) -> None:
    body = json.dumps({"detail": {"message": message, "boxes": []}}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        *_SECURITY_HEADERS, (b"cache-control", b"no-store"),
    ]})
    await send({"type": "http.response.body", "body": body})


_NOT_BUILT = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Rubric Grader</title>
<body>
<h1>The grader's screens are not built yet</h1>
<p>This copy of the desktop grader was started from the source code, and its screens have
not been built. Build them first (GRADER.md, "Desktop grader"), then start it again.</p>
</body></html>"""


def create_app(token: str, port: int, ui_dir: Path | None, *, mode: str = "window",
               data_folder: str = "", settings_folder: Path | str | None = None,
               on_show: Callable[[], None] | None = None,
               on_quit: Callable[[], None] | None = None, files=None) -> Lock:
    """The desktop app, behind the lock. ``mode`` is how it is shown: "window",
    "browser", or "server" (no window: tests and the smoke check). ``settings_folder``
    holds settings.json (None: settings in memory only). ``on_show`` brings the window (or
    the browser) forward; ``on_quit`` stops the app in the browser, which has no window to
    close. ``files`` opens the window's native Open and Save dialogs for the export
    (launcher.WindowFiles); None where there is no window."""
    from ..grader.api import router as grader_router
    from .routes import make_router

    store = SettingsFile(settings_folder)
    configure_grader(store)
    app = FastAPI(title=APP_TITLE, version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(RequestValidationError)
    async def unreadable(_request, exc: RequestValidationError):
        # FastAPI's own answer repeats what was sent, which may hold a key: name the fields only.
        fields = sorted({str(e.get("loc", ["", "?"])[-1]) for e in exc.errors()})
        return JSONResponse(status_code=422, content={"detail": {
            "message": "Some of what was sent could not be read" + (f" ({', '.join(fields)})." if fields else "."),
            "boxes": []}})

    @app.get("/desktop/api/info")
    async def info():
        return {"app": APP_TITLE, "version": VERSION, "mode": mode, "data_folder": data_folder,
                "can_quit": on_quit is not None and mode == "browser",
                "needs_setup": not store.load().providers}

    @app.post("/desktop/api/show")
    async def show():
        """Bring the grader forward: a second start of the app asks for this."""
        if on_show:
            on_show()
        return {"shown": on_show is not None}

    @app.post("/desktop/api/quit")
    async def quit_app():
        """Stop the grader (in the browser, where there is no window to close)."""
        if on_quit is None or mode != "browser":
            return {"quitting": False}
        on_quit()
        return {"quitting": True}

    app.include_router(make_router(store, files))
    app.include_router(grader_router)

    page = ui_dir / PAGE if ui_dir else None
    if page and page.is_file():
        @app.get("/")
        async def index():
            return FileResponse(page, media_type="text/html")

        assets = ui_dir / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")
    else:
        @app.get("/")
        async def not_built():
            return HTMLResponse(_NOT_BUILT)

    return Lock(app, token, port)
