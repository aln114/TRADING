"""RiskGuard: decides whether a NEW entry is allowed. Exits are never blocked here.

Blocks entries outside 09:15-15:30 IST Mon-Fri, above max_lots_per_trade, and after
the realised loss reaches max_daily_loss. Once locked it stays locked: only a new
RiskGuard (the next trading day) clears it.
"""
from collections.abc import Callable
from datetime import datetime, time
from decimal import Decimal

from scalper.config import Settings
from scalper.timeutil import IST

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)


class RiskBlocked(Exception):
    pass


class MarketClosed(RiskBlocked):
    pass


class DailyLossLocked(RiskBlocked):
    pass


class TooManyLots(RiskBlocked):
    pass


def market_open(now: datetime) -> bool:
    local = now.astimezone(IST)
    return local.weekday() < 5 and MARKET_OPEN <= local.time() < MARKET_CLOSE


class RiskGuard:
    def __init__(self, settings: Settings, clock: Callable[[], datetime]) -> None:
        self._settings = settings
        self._clock = clock
        self._locked = False
        self.lock_reason: str | None = None

    @property
    def locked(self) -> bool:
        return self._locked

    def lock(self, reason: str) -> None:
        """Kill switch: block every new entry for the rest of this guard's life."""
        if not self._locked:
            self._locked = True
            self.lock_reason = reason

    def update_pnl(self, realized_pnl: Decimal) -> None:
        if realized_pnl <= -self._settings.max_daily_loss:
            self.lock("daily loss limit reached")

    def check_entry(self, lots: int, realized_pnl: Decimal) -> None:
        if not isinstance(realized_pnl, Decimal):
            raise TypeError("realized_pnl must be Decimal")
        self.update_pnl(realized_pnl)
        if self._locked:
            raise DailyLossLocked(self.lock_reason or "locked")
        if not market_open(self._clock()):
            raise MarketClosed("entries allowed 09:15-15:30 IST, Monday-Friday")
        if lots < 1 or lots > self._settings.max_lots_per_trade:
            raise TooManyLots(f"lots must be 1..{self._settings.max_lots_per_trade}")
