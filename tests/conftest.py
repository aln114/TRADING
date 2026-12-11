"""Shared fixtures. Tests never touch the real Windows credential store or network."""
import json

import httpx
import keyring
import keyring.backend
import pytest

from scalper.credentials import CredentialStore


class MemoryKeyring(keyring.backend.KeyringBackend):
    """In-memory keyring so tests never read or write real credentials."""
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._data.get((service, username))

    def set_password(self, service, username, password):
        self._data[(service, username)] = password

    def delete_password(self, service, username):
        self._data.pop((service, username), None)


@pytest.fixture(autouse=True)
def memory_keyring():
    previous = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(previous)


@pytest.fixture
def store():
    return CredentialStore(service="scalper-test")


class MockXts:
    """Fake XTS server built on httpx.MockTransport (dummy tokens, no real keys)."""

    def __init__(self, fail_quotes: bool = False) -> None:
        self.fail_quotes = fail_quotes
        self.last_login_body: dict | None = None
        self.last_md_login_body: dict | None = None
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/interactive/user/session"):
            self.last_login_body = json.loads(request.content)
            return httpx.Response(200, json={"type": "success", "result": {"token": "itok", "userID": "U1"}})
        if path.endswith("/auth/login"):
            self.last_md_login_body = json.loads(request.content)
            return httpx.Response(200, json={"type": "success", "result": {"token": "mtok", "userID": "U1"}})
        if path.endswith("/instruments/quotes"):
            if self.fail_quotes:
                return httpx.Response(500, text="internal error")
            if request.headers.get("authorization") != "mtok":
                return httpx.Response(401, json={"type": "error"})
            body = json.loads(request.content)
            quotes = ['{"ExchangeInstrumentID": %d, "Touchline": {"LastTradedPrice": 101.35}}'
                      % ins["exchangeInstrumentID"] for ins in body["instruments"]]
            return httpx.Response(200, text='{"type": "success", "result": {"listQuotes": [%s]}}'
                                  % ", ".join(json.dumps(q) for q in quotes))
        return httpx.Response(404)


@pytest.fixture
def mock_xts():
    return MockXts()


@pytest.fixture
def mock_xts_500():
    return MockXts(fail_quotes=True)


# ---- shared engine fixtures (Tasks 8 and 9) ----------------------------------
import csv  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402
from pathlib import Path  # noqa: E402

from scalper.models import Instrument, OptionType, Order, OrderStatus, Quote  # noqa: E402
from scalper.timeutil import IST  # noqa: E402

FIXTURE_CSV = Path(__file__).parent / "fixtures" / "nifty_options.csv"
MARKET_TIME = datetime(2026, 12, 10, 10, 0, tzinfo=IST)  # Thursday 10:00 IST


def load_fixture_instruments() -> list[Instrument]:
    with FIXTURE_CSV.open(newline="") as f:
        return [Instrument(int(r["instrument_id"]), r["symbol"], int(r["strike"]),
                           OptionType(r["option_type"]), date.fromisoformat(r["expiry"]),
                           int(r["lot_size"])) for r in csv.DictReader(f)]


class FakeClock:
    """Injected clock: tests never read the real time."""

    def __init__(self, now: datetime = MARKET_TIME) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeQuotes:
    """Every instrument trades at one LTP, stamped when it was last set."""

    def __init__(self, clock: FakeClock, ltp: Decimal = Decimal("100")) -> None:
        self._clock = clock
        self.ltp = ltp
        self.ts = clock()

    def set(self, ltp: Decimal) -> None:
        self.ltp, self.ts = ltp, self._clock()

    def __call__(self, instrument_id: int) -> Quote:
        return Quote(instrument_id, self.ltp, self.ts)


class RejectingBroker:
    """Broker whose every order comes back REJECTED."""

    async def login(self): return None
    async def get_quote(self, instrument_id): raise NotImplementedError
    async def get_instruments(self): return []

    async def place_order(self, req):
        return Order("R1", req, OrderStatus.REJECTED, None, "RMS: insufficient margin")

    async def cancel_order(self, order_id): raise NotImplementedError


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def fake_quotes(clock):
    return FakeQuotes(clock)


@pytest.fixture
def master():
    from scalper.instruments import InstrumentMaster
    return InstrumentMaster(load_fixture_instruments())


@pytest.fixture
def audit(clock):
    from scalper.audit import AuditLog
    log = AuditLog(":memory:", clock=clock)
    yield log
    log.close()


def make_deps(clock, fake_quotes, master, broker=None, **settings_kw):
    from scalper.broker.paper import PaperBroker
    from scalper.config import Settings
    from scalper.engine.risk import RiskGuard
    settings = Settings(engine_token="test-token", slippage_ticks=0, **settings_kw)
    return dict(
        broker=broker or PaperBroker(fake_quotes, slippage_ticks=0),
        master=master,
        risk=RiskGuard(settings, clock),
        quotes=fake_quotes,
        clock=clock,
        settings=settings,
    )


@pytest.fixture
def deps(clock, fake_quotes, master):
    return make_deps(clock, fake_quotes, master)


@pytest.fixture
def om(deps, audit):
    from scalper.engine.order_manager import OrderManager
    return OrderManager(**deps, audit=audit)


@pytest.fixture
def om_2lots(clock, fake_quotes, master, audit):
    from scalper.engine.order_manager import OrderManager
    return OrderManager(**make_deps(clock, fake_quotes, master, max_lots_per_trade=2), audit=audit)


@pytest.fixture
def om_rejecting(clock, fake_quotes, master, audit):
    from scalper.engine.order_manager import OrderManager
    return OrderManager(**make_deps(clock, fake_quotes, master, broker=RejectingBroker()), audit=audit)


@pytest.fixture
def set_ltp(fake_quotes):
    return fake_quotes.set


@pytest.fixture
def age_quotes(clock):
    def age(seconds: float) -> None:
        clock.advance(seconds)
    return age


def all_routes(app):
    """Every route, including those inside included routers (newer FastAPI nests them)."""
    def walk(routes):
        for r in routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                yield from walk(inner.routes)
            else:
                yield r
    return list(walk(app.routes))
