"""Optional same-process browser surface for the REU2 reader."""
import asyncio
from contextlib import asynccontextmanager, contextmanager, nullcontext
from datetime import datetime, timezone
from importlib.resources import files
import os
from pathlib import Path
import re
import socket

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route
import uvicorn

import reu


def viewer():
    try:
        resource = files("c64u_inspector").joinpath("index.html")
    except ModuleNotFoundError:
        resource = Path(__file__).resolve().parents[1] / "inspector" / "index.html"
    return resource.read_text(encoding="utf-8")


async def read_page(address, get, put):
    # Use the same range validation, transfer buffer, interlock and lock as stdio.
    result = await reu.execute("reu_read", dict(source="reader", address=address, length=reu.PAGE),
                               get, put)
    return {**result, "connected": True, "captured_at": datetime.now(timezone.utc).isoformat()}


async def cancellable(request: Request, operation):
    """Stop a pending read when the browser aborts or closes its connection."""
    async def disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    work = asyncio.create_task(operation)
    closed = asyncio.create_task(disconnect())
    try:
        await asyncio.wait((closed, work), return_when=asyncio.FIRST_COMPLETED)
        if closed.done():
            return Response(status_code=499)
        return JSONResponse(work.result())
    finally:
        for task in (closed, work):
            task.cancel()
        await asyncio.gather(closed, work, return_exceptions=True)


def application(port, get, put):
    authority = f"127.0.0.1:{port}"
    origin = "http://" + authority
    html = viewer().replace("connect-src 'none'", "connect-src 'self'")
    html = html.replace("const readerAvailable=false;", "const readerAvailable=true;")

    async def index(request):
        return HTMLResponse(html)

    async def page(request):
        # No generic REST proxy, paths, writes, user-selected host or cross-origin access.
        if (request.headers.get("origin") != origin or
                request.headers.get("x-reu-inspector") != "1"):
            return Response(status_code=403)
        if "action" in request.path_params:
            action, token = request.path_params["action"], request.path_params["token"]
            if action == "start" and re.fullmatch(r"[0-9a-fA-F]{1,6}-[0-9]{1,3}-[0-9]{1,5}-[0-9]{1,4}", token):
                address, size, interval, count = token.split("-")
                args = dict(action=action, address=address, length=int(size),
                            interval_ms=int(interval), max_samples=int(count))
            elif action in ("next", "pause", "resume", "stop", "status") and re.fullmatch(r"[0-9a-f]{32}", token):
                args = dict(action=action, id=token)
            else:
                return Response(status_code=400)
            try:
                return await cancellable(request, reu.watch_control(args, get, put, "viewer"))
            except ValueError:
                return JSONResponse({"error": "Invalid range, expired or unavailable watch"}, status_code=400)
            except (RuntimeError, OSError, asyncio.TimeoutError):
                return JSONResponse({"error": "Watch unavailable. Check REU2 and start again."}, status_code=503)
        if request.url.path == "/api/trace":
            return JSONResponse(reu.MACHINE.history.export())
        address = request.path_params["address"]
        if not re.fullmatch("[0-9A-Fa-f]{4}00", address):
            return JSONResponse({"error": "Expected an aligned 256-byte page."}, status_code=400)
        try:
            return await cancellable(request, read_page(address, get, put))
        except (RuntimeError, ValueError, OSError, asyncio.TimeoutError):
            return JSONResponse({"source": "reader", "connected": False,
                                 "error": "Read failed. Check the REU2 helper, address and connection."},
                                status_code=503)

    routes = Starlette(routes=[Route("/", index), Route("/api/trace", page, methods=["POST"]),
                               Route("/api/watch/{action}/{token}", page, methods=["POST"]),
                               Route("/api/page/{address}", page, methods=["POST"])])

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return await routes(scope, receive, send)
        if [v for k, v in scope["headers"] if k == b"host"] != [authority.encode()]:
            return await Response(status_code=403)(scope, receive, send)

        async def secure(message):
            if message["type"] == "http.response.start":
                message["headers"].extend([(b"cache-control", b"no-store"),
                                           (b"content-security-policy", b"frame-ancestors 'none'"),
                                           (b"x-content-type-options", b"nosniff")])
            await send(message)
        await routes(scope, receive, secure)
    return app


class InspectorServer(uvicorn.Server):
    # The enclosing MCP owns process signals, stdout and the event loop.
    def capture_signals(self):
        return nullcontext()


# Fixed across accounts, device aliases and viewer ports. No listener or data.
READER_LOCK = ("127.0.0.1", 46464)


@contextmanager
def reader_owner():
    """Reserve a single REU2 reader in this host's network namespace."""
    if not any(os.getenv(k) == "1" for k in ("C64_REU_READER", "C64_TURBO", "C64_DEBUG", "C64_DMA_TRACE")):
        yield
        return
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as owner:
        # Never set SO_REUSEADDR or SO_REUSEPORT on the ownership socket.
        if os.name == "nt":
            owner.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            owner.bind(READER_LOCK)
        except OSError as error:
            raise RuntimeError("Cannot claim REU2. Another process owns 127.0.0.1:46464.") from error
        yield


@asynccontextmanager
async def serve(get, put):
    value = os.getenv("C64_INSPECTOR_PORT")
    if not value:
        yield
        return
    if os.getenv("C64_REU_READER") != "1":
        raise ValueError("Enable the dedicated C64_REU_READER before starting the inspector")
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1024 <= int(value) <= 65535:
        raise ValueError("C64_INSPECTOR_PORT must be 1024–65535")
    port = int(value)
    if port == READER_LOCK[1]:
        raise ValueError("Port 46464 is reserved for REU ownership")
    config = uvicorn.Config(application(port, get, put), host="127.0.0.1", port=port,
                            log_config=None, access_log=False, proxy_headers=False,
                            ws="none", lifespan="off", limit_concurrency=8,
                            timeout_graceful_shutdown=3)
    server = InspectorServer(config)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Inspector failed to start")
                await asyncio.sleep(0.01)
            yield
        finally:
            server.should_exit = True
            await task
