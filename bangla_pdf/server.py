"""Local web server for the editor page. Only this Mac can reach it, and only with this run's token."""

import json
import logging
import secrets
import urllib.parse
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .fonts import MAX_FONT_BYTES, FontLibrary
from .guard import MAX_PDF_BYTES
from .models import Align, Fit, FontFile, NewPiece, Problem
from .session import Session
from .worker import Worker

logger = logging.getLogger(__name__)

STATIC_FOLDER = Path(__file__).parent / "static"
_MAX_JSON_BYTES = 200_000
_MAX_PIECES = 100
_SECURITY_HEADERS = {
    b"content-security-policy": b"default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; "
                                b"form-action 'none'; frame-ancestors 'none'",
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
    b"cache-control": b"no-store",
}


class LocalOnly:
    """Refuse other sites that try to reach the app through the browser, and calls without the token."""

    def __init__(self, app, token: str, port: int) -> None:
        self.app, self.token = app, token.encode()
        self.hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *_SECURITY_HEADERS.items()]
            await send(message)

        refused = headers.get(b"host") not in self.hosts or (
            scope["path"].startswith("/api/")
            and not secrets.compare_digest(headers.get(b"x-app-token", b""), self.token))
        if refused:
            response = JSONResponse({"error": "Please open the editor from the link it printed when it started."}, 403)
            await response(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


async def _read_body(request: Request, limit: int, too_big: str) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise Problem(too_big)
    return bytes(body)


async def _read_edit(request: Request) -> tuple[int, str, str, list[NewPiece], Align, Fit]:
    body = await _read_body(request, _MAX_JSON_BYTES, "This text is too long.")
    try:
        values = json.loads(body)
        pieces = [
            NewPiece(_typed(piece["text"], str), _typed(piece["oldIndex"], int),
                     None if piece.get("fontId") is None else _typed(piece["fontId"], str),
                     _typed(piece.get("isAdded", False), bool))
            for piece in _typed(values["pieces"], list)]
        if len(pieces) > _MAX_PIECES:
            raise Problem("This line has too many parts.")
        return (_typed(values["page"], int), _typed(values["lineId"], str), _typed(values["oldText"], str), pieces,
                Align(values["align"]), Fit(values["fit"]))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise Problem("The editor sent something that could not be read. Please reload the page.") from error


def _typed(value, kind: type):
    # bool is a kind of int in Python, so a plain isinstance check would let true through as page 1.
    if type(value) is not kind:
        raise TypeError(f"expected {kind.__name__}")
    return value


def _font_json(font: FontFile) -> dict:
    return {"id": font.font_id, "name": font.name, "kind": font.kind, "installed": font.installed}


def create_app(token: str, port: int, fonts_folder: Path) -> Starlette:
    worker = Worker()
    fonts = FontLibrary(fonts_folder)
    session = Session(worker, fonts)

    def state() -> dict:
        return {"name": session.name, "pages": session.pages, "canUndo": session.can_undo}

    async def open_file(request: Request) -> Response:
        data = await _read_body(request, MAX_PDF_BYTES, "This PDF is bigger than 50 MB.")
        name = urllib.parse.unquote(request.headers.get("x-file-name", "document.pdf"))
        await run_in_threadpool(session.open, name, data)
        return JSONResponse(state())

    async def picture(request: Request) -> Response:
        try:
            dpi = max(72, min(300, int(request.query_params.get("dpi", "144"))))
        except ValueError as error:
            raise Problem("There is no such picture size.") from error
        data = await run_in_threadpool(session.picture, request.path_params["page"], dpi)
        return Response(data, media_type="image/png")

    async def lines(request: Request) -> Response:
        return JSONResponse({"lines": await run_in_threadpool(session.lines, request.path_params["page"])})

    async def preview(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(session.preview, *await _read_edit(request)))

    async def apply(request: Request) -> Response:
        await run_in_threadpool(session.apply, *await _read_edit(request))
        return JSONResponse(state())

    async def undo(request: Request) -> Response:
        await run_in_threadpool(session.undo)
        return JSONResponse(state())

    async def save(request: Request) -> Response:
        name, data = session.save()
        return Response(data, media_type="application/pdf", headers={"X-File-Name": urllib.parse.quote(name)})

    async def list_fonts(request: Request) -> Response:
        if request.query_params.get("refresh"):
            fonts.refresh()
        return JSONResponse({"fonts": [_font_json(font) for font in await run_in_threadpool(fonts.all)]})

    async def add_font(request: Request) -> Response:
        data = await _read_body(request, MAX_FONT_BYTES, "This font file is bigger than 20 MB.")
        return JSONResponse(_font_json(await run_in_threadpool(fonts.add, data)))

    async def show_problem(request: Request, problem: Exception) -> Response:
        return JSONResponse({"error": str(problem)}, 400)

    async def show_failure(request: Request, error: Exception) -> Response:
        logger.error("Request to %s failed", request.url.path, exc_info=error)
        return JSONResponse({"error": "Something went wrong. Nothing was changed."}, 500)

    return Starlette(
        routes=[
            Route("/api/open", open_file, methods=["POST"]),
            Route("/api/pages/{page:int}/image", picture),
            Route("/api/pages/{page:int}/lines", lines),
            Route("/api/preview", preview, methods=["POST"]),
            Route("/api/apply", apply, methods=["POST"]),
            Route("/api/undo", undo, methods=["POST"]),
            Route("/api/save", save),
            Route("/api/fonts", list_fonts),
            Route("/api/fonts", add_font, methods=["POST"]),
            Mount("/", StaticFiles(directory=STATIC_FOLDER, html=True)),
        ],
        middleware=[Middleware(LocalOnly, token=token, port=port)],
        exception_handlers={Problem: show_problem, Exception: show_failure},
    )
