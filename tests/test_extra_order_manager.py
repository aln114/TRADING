"""Extra (not in the plan's 44): concurrency, recovery of the loss lock, kill switch."""
import asyncio
from decimal import Decimal

import pytest

from conftest import make_deps
from scalper.broker.paper import PaperBroker
from scalper.engine.order_manager import OrderManager
from scalper.engine.risk import DailyLossLocked, RiskGuard
from scalper.models import OptionType

D = Decimal


class SlowPaperBroker(PaperBroker):
    """Yields to the event loop mid-order, like a real network call."""

    async def place_order(self, req):
        await asyncio.sleep(0.01)
        return await super().place_order(req)


async def test_simultaneous_double_click_gives_one_trade(clock, fake_quotes, master, audit):
    om = OrderManager(**make_deps(clock, fake_quotes, master,
                                  broker=SlowPaperBroker(fake_quotes, slippage_ticks=0)), audit=audit)
    a, b = await asyncio.gather(
        om.enter("dbl", OptionType.CE, 0, 1, D("14"), D("25010")),
        om.enter("dbl", OptionType.CE, 0, 1, D("14"), D("25010")))
    assert a.trade_id == b.trade_id and len(om.open_trades()) == 1
    assert sum(1 for e in audit.events() if e[1] == "ENTRY") == 1


async def test_loss_lock_survives_restart(clock, fake_quotes, master, audit, set_ltp):
    deps = make_deps(clock, fake_quotes, master, max_daily_loss=D("500"))
    om = OrderManager(**deps, audit=audit)
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    set_ltp(D("90"))
    await om.exit(t.trade_id)                      # (90-100) * 65 = -650
    assert om.realized_pnl() == D("-650") and om.risk.locked
    deps["risk"] = RiskGuard(deps["settings"], clock)   # fresh guard, same day
    om2 = OrderManager.restore(**deps, audit=audit)
    with pytest.raises(DailyLossLocked):
        await om2.enter("c2", OptionType.CE, 0, 1, D("14"), D("25010"))


async def test_kill_switch_squares_off_and_blocks_entries(om):
    await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    await om.kill()
    assert om.open_trades() == []
    with pytest.raises(DailyLossLocked):
        await om.enter("c2", OptionType.PE, 0, 1, D("14"), D("25010"))


async def test_half_of_one_lot_is_refused(om):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    with pytest.raises(ValueError):
        await om.exit(t.trade_id, D("0.5"))
    assert t.open and t.lots == 1
