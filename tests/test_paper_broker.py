from datetime import datetime
from decimal import Decimal

from scalper.broker.paper import PaperBroker
from scalper.models import OrderRequest, OrderStatus, Quote, Side
from scalper.timeutil import IST

D = Decimal
T0 = datetime(2026, 12, 10, 10, 0, tzinfo=IST)
BUY = OrderRequest("c1", 101, Side.BUY, 65)
SELL = OrderRequest("c2", 101, Side.SELL, 65)


def Q(instrument_id: int, ltp: str) -> Quote:
    return Quote(instrument_id, D(ltp), T0)


async def test_buy_fills_at_ltp_plus_slippage():
    o = await PaperBroker(lambda i: Q(i, "100.00")).place_order(BUY)
    assert o.status is OrderStatus.FILLED and o.fill_price == D("100.05")
async def test_sell_never_below_tick():
    o = await PaperBroker(lambda i: Q(i, "0.05")).place_order(SELL)
    assert o.fill_price == D("0.05")
