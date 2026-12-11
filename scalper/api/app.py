"""FastAPI app: GET /health is open; every other route needs X-Engine-Token.

Binds to 127.0.0.1 only (see scalper/__main__.py). CORS allows only the Tauri
origins. Error bodies carry only an error class name, never broker text or secrets.
"""
import secrets
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from scalper.api.schemas import EnterRequest, ExitRequest, PnlOut, TradeOut
from scalper.broker.base import BrokerError
from scalper.config import Settings
from scalper.engine.order_manager import StaleQuote
from scalper.engine.risk import RiskBlocked, market_open
from scalper.instruments import InstrumentNotFound

ALLOWED_ORIGINS = ["tauri://localhost", "http://tauri.localhost"]


def _error(status: int, exc: BaseException, detail: str | None = None) -> JSONResponse:
    body = {"error": type(exc).__name__}
    if detail:
        body["detail"] = detail
    return JSONResponse(status_code=status, content=body)


def create_app(settings: Settings, engine: object | None = None, market: object | None = None) -> FastAPI:
    """`engine` is an OrderManager; `market` (optional) is a MarketFeed with
    start()/stop()/snapshot()/status() used by the local runtime and web UI."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if market is not None:
            await market.start()
        try:
            yield
        finally:
            if market is not None:
                await market.stop()

    app = FastAPI(title="scalper engine", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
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

    def om():
        if engine is None:
            raise HTTPException(status_code=503, detail="engine not running")
        return engine

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "mode": settings.mode.value}

    r = APIRouter(dependencies=[Depends(require_token)])

    @r.get("/positions")
    async def positions() -> list[TradeOut]:
        if engine is None:
            return []
        return [TradeOut.from_trade(t) for t in engine.open_trades()]

    @r.get("/trades")
    async def trades() -> list[TradeOut]:
        return [TradeOut.from_trade(t) for t in om().trades()]

    @r.get("/pnl")
    async def pnl() -> PnlOut:
        return PnlOut(realized=om().realized_pnl())

    @r.get("/status")
    async def status() -> dict:
        m = om()
        clock = getattr(m, "_clock", None)
        return {
            "mode": settings.mode.value,
            "locked": m.risk.locked,
            "lock_reason": m.risk.lock_reason,
            "realized": str(m.realized_pnl()),
            "market_open": bool(clock and market_open(clock())),
            "max_daily_loss": str(settings.max_daily_loss),
            "max_lots_per_trade": settings.max_lots_per_trade,
            "feed": market.status() if market is not None else None,
        }

    @r.get("/market")
    async def market_snapshot(offset: int = 0) -> dict:
        if market is None:
            raise HTTPException(status_code=503, detail="no market feed")
        return market.snapshot(offset=max(-5, min(5, offset)))

    @r.post("/orders/enter", status_code=201)
    async def enter(body: EnterRequest):
        m = om()
        try:
            t = await m.enter(body.client_order_id, body.option_type, body.offset, body.lots,
                              body.sl_points, body.spot)
        except (RiskBlocked, StaleQuote) as e:
            return _error(409, e)
        except BrokerError as e:
            return _error(502, e)
        except InstrumentNotFound as e:
            return _error(404, e)
        except ValueError as e:
            return _error(422, e, str(e))
        return TradeOut.from_trade(t)

    @r.post("/orders/{trade_id}/exit")
    async def exit_trade(trade_id: str, body: ExitRequest | None = None):
        fraction = body.fraction if body else ExitRequest().fraction
        try:
            t = await om().exit(trade_id, fraction)
        except KeyError as e:
            return _error(404, e)
        except BrokerError as e:
            return _error(502, e)
        except ValueError as e:
            return _error(422, e, str(e))
        return TradeOut.from_trade(t)

    @r.post("/orders/square-off-all")
    async def square_off_all():
        try:
            closed = await om().square_off_all()
        except BrokerError as e:
            return _error(502, e)
        return [TradeOut.from_trade(t) for t in closed]

    @r.post("/kill")
    async def kill():
        """Square off everything and lock new entries for the rest of the day."""
        try:
            closed = await om().kill()
        except BrokerError as e:
            return _error(502, e)
        return [TradeOut.from_trade(t) for t in closed]

    app.include_router(r)
    return app
