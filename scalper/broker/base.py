"""The BrokerClient protocol shared by the real (read-only) and paper brokers."""
from typing import Protocol

from scalper.models import Instrument, Order, OrderRequest, Quote


class BrokerError(Exception):
    """Any broker failure. Messages never contain credentials or tokens."""


class LiveTradingDisabled(BrokerError):
    """Raised by every live order path until Phase 5."""


class BrokerClient(Protocol):
    async def login(self) -> None: ...
    async def get_quote(self, instrument_id: int) -> Quote: ...
    async def get_instruments(self) -> list[Instrument]: ...
    async def place_order(self, req: OrderRequest) -> Order: ...
    async def cancel_order(self, order_id: str) -> Order: ...
