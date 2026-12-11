"""Extra (not in the plan's 44): market feed, demo market, batched XTS quotes."""
from decimal import Decimal

from conftest import make_deps
from scalper.broker.base import BrokerError
from scalper.broker.xts import XtsClient
from scalper.credentials import Credentials
from scalper.demo import DemoMarket, demo_instruments
from scalper.engine.order_manager import OrderManager
from scalper.feed import MarketFeed
from scalper.models import OptionType, Quote

D = Decimal


class FakeSource:
    def __init__(self, clock, spot="25010", ltp="100"):
        self.clock, self.spot_ltp, self.ltp, self.fail = clock, D(spot), D(ltp), False

    async def spot(self) -> Quote:
        if self.fail:
            raise BrokerError("down")
        return Quote(0, self.spot_ltp, self.clock())

    async def quotes(self, ids):
        if self.fail:
            raise BrokerError("down")
        return {i: Quote(i, self.ltp, self.clock()) for i in ids}


async def test_refresh_caches_spot_and_atm_chain(clock, master):
    feed = MarketFeed(FakeSource(clock), master, clock, strikes_around=1)
    await feed.refresh()
    snap = feed.snapshot()
    assert snap["spot"] == "25010" and snap["atm"] == 25000
    assert snap["ce"]["strike"] == 25000 and snap["ce"]["ltp"] == "100"
    ce = master.pick(master.nearest_expiry(clock().date()), D("25010"), OptionType.CE, 0)
    assert feed.quotes(ce.instrument_id).ltp == D("100")


async def test_refresh_ticks_open_trades_so_stops_fire(clock, master, audit):
    src = FakeSource(clock)
    feed = MarketFeed(src, master, clock, strikes_around=1)
    await feed.refresh()
    om = OrderManager(**{**make_deps(clock, feed.quotes, master), "quotes": feed.quotes}, audit=audit)
    feed.attach(om)
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    src.ltp = D("70")
    await feed.refresh()
    assert not t.open and t.exit == D("70") and t.exit_reason == "SL"


async def test_source_failure_keeps_old_quotes_and_reports(clock, master):
    src = FakeSource(clock)
    feed = MarketFeed(src, master, clock, strikes_around=1)
    await feed.refresh()
    src.fail = True
    await feed.refresh()
    assert feed.status()["last_error"] == "BrokerError" and feed.snapshot()["spot"] == "25010"


async def test_demo_market_prices_are_decimal_ticks(clock):
    instruments = demo_instruments(clock().date(), D("25000"), lot_size=65)
    assert all(i.lot_size == 65 for i in instruments)
    demo = DemoMarket(clock, instruments, start_spot=D("25000"), seed=7)
    spot = await demo.spot()
    qs = await demo.quotes([i.instrument_id for i in instruments[:6]])
    for q in [spot, *qs.values()]:
        assert isinstance(q.ltp, Decimal) and q.ltp > 0 and (q.ltp / D("0.05")) % 1 == 0


async def test_xts_batch_quotes(mock_xts):
    c = XtsClient("https://xts.test", Credentials("k", "s", "mk", "ms"), http=mock_xts.client)
    await c.login()
    got = await c.get_quotes([11, 22])
    assert set(got) == {11, 22} and got[22].ltp == D("101.35")
