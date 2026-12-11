"""Web UI microservice: serves the static dashboard and forwards a fixed list of
API calls to the engine on 127.0.0.1.

Security model:
* Binds to 127.0.0.1 only.
* Adds nothing to the engine's auth: the browser must send X-Engine-Token itself,
  and the engine checks it. Without the token every API call answers 401.
* Host header must be 127.0.0.1/localhost on our port (DNS-rebinding defence).
* POSTs must come from our own origin (cross-site request defence).
* Only whitelisted engine paths are forwarded; only two request headers pass.
* Strict CSP: the page loads nothing from outside this service.
"""
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"app.js": "text/javascript", "style.css": "text/css"}

GET_PATHS = re.compile(r"^(health|positions|trades|pnl|status|market)$")
POST_PATHS = re.compile(r"^(orders/enter|orders/[A-Za-z0-9]{1,64}/exit|orders/square-off-all|kill)$")
FORWARD_HEADERS = ("x-engine-token", "content-type")

SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                "base-uri 'none'; form-action 'none'"),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def create_ui_app(port: int, engine: httpx.AsyncClient | None = None, engine_port: int = 8765) -> FastAPI:
    client = engine or httpx.AsyncClient(base_url=f"http://127.0.0.1:{engine_port}", timeout=10.0)
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await client.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in allowed_hosts:
            resp: Response = JSONResponse({"error": "BadHost"}, status_code=400)
        elif request.method == "POST" and request.headers.get("origin") not in allowed_origins:
            resp = JSONResponse({"error": "CrossSiteRequest"}, status_code=403)
        else:
            resp = await call_next(request)
        resp.headers.update(SECURITY_HEADERS)
        return resp

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", media_type="text/html")

    @app.get("/static/{name}")
    def static(name: str):
        if name not in STATIC_FILES:
            return JSONResponse({"error": "NotFound"}, status_code=404)
        return FileResponse(STATIC / name, media_type=STATIC_FILES[name])

    async def forward(request: Request, path: str) -> Response:
        headers = {k: v for k in FORWARD_HEADERS if (v := request.headers.get(k))}
        url = "/" + path + (f"?{request.url.query}" if path == "market" and request.url.query else "")
        try:
            r = await client.request(request.method, url, headers=headers,
                                     content=await request.body() if request.method == "POST" else None)
        except httpx.HTTPError:
            return JSONResponse({"error": "EngineUnavailable"}, status_code=502)
        return Response(r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))

    @app.get("/api/{path:path}")
    async def api_get(path: str, request: Request):
        if not GET_PATHS.match(path):
            return JSONResponse({"error": "NotFound"}, status_code=404)
        return await forward(request, path)

    @app.post("/api/{path:path}")
    async def api_post(path: str, request: Request):
        if not POST_PATHS.match(path):
            return JSONResponse({"error": "NotFound"}, status_code=404)
        return await forward(request, path)

    return app
