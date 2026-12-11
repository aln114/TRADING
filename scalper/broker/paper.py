"""PaperBroker: simulated market-order fills at the live price plus slippage.

No network, no real orders. BUY fills at ltp + slippage, SELL at ltp - slippage,
never below one tick (0.05).
"""
import uuid
from collections.abc import Callable

from scalper.broker.base import BrokerError
from scalper.engine.stops import TICK, round_tick
from scalper.models import Instrument, Order, OrderRequest, OrderStatus, Quote, Side


class PaperBroker:
    def __init__(self, quotes: Callable[[int], Quote], slippage_ticks: int = 1,
                 instruments: list[Instrument] | None = None) -> None:
        if slippage_ticks < 0:
            raise ValueError("slippage_ticks must be >= 0")
        self._quotes = quotes
        self._slip = TICK * slippage_ticks
        self._instruments = list(instruments or [])
        self._orders: dict[str, Order] = {}

    async def login(self) -> None:
        return None

    async def get_quote(self, instrument_id: int) -> Quote:
        return self._quotes(instrument_id)

    async def get_instruments(self) -> list[Instrument]:
        return list(self._instruments)

    async def place_order(self, req: OrderRequest) -> Order:
        order_id = f"PAPER-{uuid.uuid4().hex[:12]}"
        if req.qty <= 0:
            order = Order(order_id, req, OrderStatus.REJECTED, None, "quantity must be positive")
        else:
            try:
                ltp = self._quotes(req.instrument_id).ltp
            except (KeyError, LookupError):
                ltp = None
            if ltp is None or ltp <= 0:  # LTP 0 = untraded option, not a price
                order = Order(order_id, req, OrderStatus.REJECTED, None, "no price for instrument")
            else:
                price = ltp + self._slip if req.side is Side.BUY else ltp - self._slip
                order = Order(order_id, req, OrderStatus.FILLED, max(TICK, round_tick(price)), None)
        self._orders[order_id] = order
        return order

    async def cancel_order(self, order_id: str) -> Order:
        order = self._orders.get(order_id)
        if order is None:
            raise BrokerError(f"unknown order {order_id}")
        if order.status is not OrderStatus.OPEN:
            raise BrokerError(f"order {order_id} is {order.status.value}, cannot cancel")
        order.status = OrderStatus.CANCELLED
        return order
