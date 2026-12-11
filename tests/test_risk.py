from datetime import datetime
from decimal import Decimal

import pytest

from scalper.config import Settings
from scalper.engine.risk import DailyLossLocked, MarketClosed, RiskGuard, TooManyLots
from scalper.timeutil import IST

D = Decimal
S = Settings(engine_token="t")


def ist(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=IST)


OPEN_CLOCK = lambda: ist(2026, 12, 10, 10, 0)  # Thursday 10:00 IST  # noqa: E731


def test_entry_blocked_before_open():
    g = RiskGuard(S, clock=lambda: ist(2026, 12, 10, 9, 14))
    with pytest.raises(MarketClosed): g.check_entry(1, D("0"))
def test_entry_blocked_on_weekend():
    with pytest.raises(MarketClosed): RiskGuard(S, lambda: ist(2026, 12, 12, 10, 0)).check_entry(1, D("0"))
def test_daily_loss_locks_and_stays_locked():
    g = RiskGuard(S, OPEN_CLOCK)
    with pytest.raises(DailyLossLocked): g.check_entry(1, D("-1000"))
    with pytest.raises(DailyLossLocked): g.check_entry(1, D("0"))  # still locked
def test_too_many_lots():
    with pytest.raises(TooManyLots): RiskGuard(S, OPEN_CLOCK).check_entry(2, D("0"))
