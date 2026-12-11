"""Request/response models. Prices travel as strings so no float ever touches them."""
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer

from scalper.models import OptionType


def _no_float(v: object) -> object:
    if isinstance(v, float):
        raise ValueError("send prices as strings (e.g. \"14.5\"), not JSON floats")
    return v


DecimalIn = Annotated[Decimal, BeforeValidator(_no_float)]
DecimalOut = Annotated[Decimal, PlainSerializer(lambda d: str(d), return_type=str)]


class EnterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_order_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    option_type: OptionType
    offset: int = Field(ge=-5, le=5)
    lots: int = Field(ge=1, le=50)
    sl_points: DecimalIn = Field(gt=0, le=1000)
    spot: DecimalIn = Field(gt=0)


class ExitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fraction: DecimalIn = Field(default=Decimal("1"), gt=0, le=1)


class TradeOut(BaseModel):
    trade_id: str
    client_order_id: str
    symbol: str
    instrument_id: int
    strike: int
    option_type: OptionType
    expiry: date
    lots: int
    lot_size: int
    entry: DecimalOut
    base_sl: DecimalOut
    sl: DecimalOut
    open: bool
    exit: DecimalOut | None
    realized: DecimalOut
    exit_reason: str | None
    exit_quote_age_s: DecimalOut | None = None

    @classmethod
    def from_trade(cls, t) -> "TradeOut":
        i = t.instrument
        return cls(trade_id=t.trade_id, client_order_id=t.client_order_id, symbol=i.symbol,
                   instrument_id=i.instrument_id, strike=i.strike, option_type=i.option_type,
                   expiry=i.expiry, lots=t.lots, lot_size=i.lot_size, entry=t.entry,
                   base_sl=t.base_sl, sl=t.sl, open=t.open, exit=t.exit, realized=t.realized,
                   exit_reason=t.exit_reason, exit_quote_age_s=t.exit_quote_age_s)


class PnlOut(BaseModel):
    realized: DecimalOut
