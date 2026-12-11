from decimal import Decimal

import pytest

from conftest import MARKET_TIME
from scalper.broker.base import BrokerError
from scalper.engine.order_manager import OrderManager, StaleQuote
from scalper.models import OptionType, Quote

D = Decimal


def Q(instrument_id: int, ltp: str) -> Quote:
    return Quote(instrument_id, D(ltp), MARKET_TIME)


async def test_enter_creates_trade_with_sl(om):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), spot=D("25010"))
    assert t.entry == D("100") and t.sl == D("86") and t.open
async def test_double_click_same_id_gives_one_trade(om):
    a = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    b = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    assert a.trade_id == b.trade_id and len(om.open_trades()) == 1
async def test_gap_through_sl_fills_at_ltp(om, set_ltp):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    set_ltp(D("70")); await om.on_tick(Q(t.instrument.instrument_id, "70"))
    assert not t.open and t.exit == D("70")      # not 86
async def test_trailing_raises_sl(om, set_ltp):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))  # tsl step from settings = 5
    await om.on_tick(Q(t.instrument.instrument_id, "111")); assert t.sl == D("96")
async def test_stale_quote_blocks_entry_not_exit(om, age_quotes):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    age_quotes(seconds=4)
    with pytest.raises(StaleQuote): await om.enter("c2", OptionType.PE, 0, 1, D("14"), D("25010"))
    assert not (await om.exit(t.trade_id)).open
async def test_half_exit_keeps_remaining_lots(om_2lots):
    t = await om_2lots.enter("c1", OptionType.CE, 0, 2, D("14"), D("25010"))
    t = await om_2lots.exit(t.trade_id, D("0.5")); assert t.lots == 1 and t.open
async def test_rejected_order_creates_no_trade(om_rejecting):
    with pytest.raises(BrokerError): await om_rejecting.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    assert om_rejecting.open_trades() == []
async def test_restore_rebuilds_open_trade(om, audit, deps):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    om2 = OrderManager.restore(**deps, audit=audit)
    assert [x.trade_id for x in om2.open_trades()] == [t.trade_id] and om2.open_trades()[0].sl == D("86")
