"""FastAPI app: GET /health is open; every other route needs X-Engine-Token."""
import secrets

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from scalper.config import Settings

ALLOWED_ORIGINS = ["tauri://localhost", "http://tauri.localhost"]


def create_app(settings: Settings, engine: object | None = None) -> FastAPI:
    app = FastAPI(title="scalper engine", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST"],
        allow_headers=["X-Engine-Token", "Content-Type"],
        allow_credentials=False,
    )
    expected = settings.engine_token.encode("utf-8")

    def require_token(x_engine_token: str | None = Header(None)) -> None:
        given = (x_engine_token or "").encode("utf-8")
        if not x_engine_token or not secrets.compare_digest(given, expected):
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "mode": settings.mode.value}

    protected = APIRouter(dependencies=[Depends(require_token)])

    @protected.get("/positions")
    def positions() -> list:
        return []

    app.include_router(protected)
    return app
