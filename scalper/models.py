"""Domain models. Prices are always Decimal; times are timezone-aware (IST)."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class OptionType(StrEnum):
    CE = "CE"
    PE = "PE"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(StrEnum):
    OPEN = "OPEN"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class Instrument:
    instrument_id: int
    symbol: str
    strike: int
    option_type: OptionType
    expiry: date
    lot_size: int


@dataclass(frozen=True)
class Quote:
    instrument_id: int
    ltp: Decimal
    ts: datetime


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    instrument_id: int
    side: Side
    qty: int


@dataclass
class Order:
    order_id: str
    request: OrderRequest
    status: OrderStatus
    fill_price: Decimal | None
    reason: str | None
