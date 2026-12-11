"""Extra (not in the plan's 44): regression tests for the final-review findings."""
import inspect
import json
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.routing import APIRoute

from conftest import all_routes, make_deps
from scalper.api.app import create_app
from scalper.audit import AuditLog
from scalper.broker.base import BrokerError
from scalper.broker.paper import PaperBroker
from scalper.broker.xts import XtsClient
from scalper.credentials import Credentials
from scalper.engine.order_manager import OrderManager, StaleQuote
from scalper.engine.risk import LossCapExceeded, TooManyLots
from scalper.feed import MarketFeed
from scalper.models import Instrument, OptionType, OrderRequest, OrderStatus, Quote, Side

D = Decimal


class FakeSource:
    def __init__(self, clock, ltp="100"):
        self.clock, self.ltp = clock, D(ltp)

    async def spot(self):
        return Quote(0, D("25010"), self.clock())

    async def quotes(self, ids):
        return {i: Quote(i, self.ltp, self.clock()) for i in ids}


class ExitFailingBroker(PaperBroker):
    async def place_order(self, req):
        if req.side is Side.SELL:
            raise BrokerError("exchange down")
        return await super().place_order(req)


class FailingAudit(AuditLog):
    def __init__(self, *a, fail_on=(), **kw):
        super().__init__(*a, **kw)
        self.fail_on = set(fail_on)

    def append(self, event_type, data):
        if event_type in self.fail_on:
            raise OSError("disk I/O error")
        return super().append(event_type, data)


# 1. one bad tick must not kill the feed
async def test_feed_survives_on_tick_error(clock, fake_quotes, master, audit):
    src = FakeSource(clock)
    feed = MarketFeed(src, master, clock, strikes_around=1)
    await feed.refresh()
    deps = make_deps(clock, feed.quotes, master, broker=ExitFailingBroker(feed.quotes, slippage_ticks=0))
    deps["quotes"] = feed.quotes
    om = OrderManager(**deps, audit=audit)
    feed.attach(om)
    await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    src.ltp = D("70")                      # stop hit, but the exit order fails
    await feed.refresh()                   # must not raise
    assert feed.status()["last_error"] == "BrokerError"
    src.ltp = D("101")
    clock.advance(1)
    await feed.refresh()                   # and the next refresh still works
    assert feed.status()["last_update"] == clock().isoformat()


# 2. future-dated quotes are not "fresh forever"
async def test_future_quote_is_stale(om, fake_quotes, clock):
    fake_quotes.ts = clock() + timedelta(hours=5)
    with pytest.raises(StaleQuote):
        await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))


async def test_xts_quote_time_never_after_receive_time(clock):
    def handle(request):
        if request.url.path.endswith(("/session", "/auth/login")):
            return httpx.Response(200, json={"type": "success", "result": {"token": "t"}})
        q = json.dumps({"ExchangeInstrumentID": 5, "Touchline": {"LastTradedPrice": 10,
                                                                 "LastUpdateTime": 10**10}})
        return httpx.Response(200, text=json.dumps({"type": "success", "result": {"listQuotes": [q]}}))
    c = XtsClient("https://x", Credentials("a", "b", "c", "d"),
                  http=httpx.AsyncClient(transport=httpx.MockTransport(handle)), clock=clock)
    await c.login()
    assert (await c.get_quote(5)).ts <= clock()


# 3. the daily loss limit is a cap on what can be lost, not just a lock afterwards
async def test_second_open_position_refused_by_default(om):
    await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    with pytest.raises(TooManyLots):
        await om.enter("c2", OptionType.PE, 0, 1, D("14"), D("25010"))


async def test_stop_wider_than_remaining_loss_limit_is_refused(clock, fake_quotes, master, audit):
    om = OrderManager(**make_deps(clock, fake_quotes, master, enforce_stop_risk_cap=True), audit=audit)
    await om.enter("ok", OptionType.CE, 0, 1, D("15"), D("25010"))   # 15 * 65 = 975: allowed
    await om.exit(om.open_trades()[0].trade_id)
    with pytest.raises(LossCapExceeded):        # 16 points * 65 = 1040 > 1000
        await om.enter("c1", OptionType.CE, 0, 1, D("16"), D("25010"))
    assert om.open_trades() == [] and audit.events()[-1][1] == "REJECTED"


# 4. audit write failures leave memory equal to the log; stop is in the ENTRY event
async def test_failed_entry_write_keeps_no_phantom_trade(deps, clock):
    log = FailingAudit(":memory:", clock=clock, fail_on={"ENTRY"})
    om = OrderManager(**deps, audit=log)
    with pytest.raises(OSError):
        await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    assert om.open_trades() == []


async def test_failed_exit_write_leaves_trade_unchanged(deps, clock):
    log = FailingAudit(":memory:", clock=clock, fail_on={"EXIT"})
    om = OrderManager(**deps, audit=log)
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    with pytest.raises(OSError):
        await om.exit(t.trade_id)
    assert t.open and t.lots == 1 and om.realized_pnl() == 0


async def test_restore_uses_stop_from_entry_event_alone(deps, clock):
    log = FailingAudit(":memory:", clock=clock, fail_on={"SL_SET"})
    om = OrderManager(**deps, audit=log)
    try:
        await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    except OSError:
        pass                                    # crash right after ENTRY was written
    restored = OrderManager.restore(**deps, audit=log)
    assert [t.sl for t in restored.open_trades()] == [D("86")]


def test_default_data_dir_is_outside_onedrive():
    from scalper.__main__ import DATA_DIR
    assert "onedrive" not in str(DATA_DIR).lower()


# 5. positions past expiry are settled, not stuck forever
async def test_restore_settles_expired_position(deps, audit, clock):
    om = OrderManager(**deps, audit=audit)
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    clock.advance(7 * 24 * 3600)                # a week later, the 15 Dec expiry has passed
    restored = OrderManager.restore(**deps, audit=audit)
    assert restored.open_trades() == []
    last = [e for e in audit.events() if e[1] == "EXIT"][-1][2]
    assert last["trade_id"] == t.trade_id and last["reason"] == "EXPIRED"


# 6. exits at an old price are allowed but recorded as such
async def test_exit_records_quote_age(om, audit, age_quotes):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    age_quotes(seconds=10)
    t = await om.exit(t.trade_id)
    assert [e for e in audit.events() if e[1] == "EXIT"][-1][2]["quote_age_s"] == "10"
    assert t.exit_quote_age_s == D("10")


# 7. engine state is only read on the event loop
def test_api_routes_are_async(deps, audit):
    app = create_app(deps["settings"], engine=OrderManager(**deps, audit=audit))
    routes = [r for r in all_routes(app) if isinstance(r, APIRoute)]
    assert len(routes) >= 10, "route discovery is broken"
    sync = [r.path for r in routes if r.path != "/health"
            and not inspect.iscoroutinefunction(r.endpoint)]
    assert sync == []


# minor: an untraded option (LTP 0) is not a price
async def test_paper_broker_rejects_zero_price():
    o = await PaperBroker(lambda i: Quote(i, D("0"), None)).place_order(
        OrderRequest("z", 1, Side.BUY, 65))
    assert o.status is OrderStatus.REJECTED


async def test_zero_ltp_counts_as_no_price(om, fake_quotes):
    fake_quotes.set(D("0"))
    with pytest.raises(StaleQuote):
        await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))


# minor: command-line limits must be finite and positive
@pytest.mark.parametrize("bad", ["NaN", "abc", "0", "-5", "Infinity"])
def test_cli_rejects_bad_loss_limit(bad):
    from scalper.__main__ import parse_args
    with pytest.raises(SystemExit):
        parse_args(["--demo", "--max-daily-loss", bad])
