"""Instrument master: find the NIFTY option for an expiry, spot price and moneyness.

Lot size always comes from the Instrument record (NSE changes it by circular).
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from scalper.models import Instrument, OptionType

STRIKE_STEP = 50


class InstrumentNotFound(Exception):
    pass


def atm_strike(spot: Decimal, step: int = STRIKE_STEP) -> int:
    """Nearest strike to the spot price; exact halves round up."""
    if not isinstance(spot, Decimal):
        raise TypeError("spot must be Decimal")
    return int((spot / step).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * step


class InstrumentMaster:
    def __init__(self, instruments: list[Instrument], step: int = STRIKE_STEP) -> None:
        self._step = step
        self._by_key: dict[tuple[date, int, OptionType], Instrument] = {}
        self._by_id: dict[int, Instrument] = {}
        for ins in instruments:
            self._by_key[(ins.expiry, ins.strike, ins.option_type)] = ins
            self._by_id[ins.instrument_id] = ins
        self._expiries = sorted({ins.expiry for ins in instruments})

    def __len__(self) -> int:
        return len(self._by_id)

    def expiries(self) -> list[date]:
        return list(self._expiries)

    def nearest_expiry(self, today: date) -> date:
        for exp in self._expiries:
            if exp >= today:
                return exp
        raise InstrumentNotFound(f"no expiry on or after {today.isoformat()}")

    def pick(self, expiry: date, spot: Decimal, option_type: OptionType, offset: int) -> Instrument:
        """offset = strikes in the money: +1 one ITM, 0 ATM, -1 one OTM."""
        atm = atm_strike(spot, self._step)
        # A call is in the money below spot; a put above it.
        direction = -1 if option_type is OptionType.CE else 1
        strike = atm + direction * offset * self._step
        try:
            return self._by_key[(expiry, strike, option_type)]
        except KeyError:
            raise InstrumentNotFound(
                f"{option_type.value} {strike} {expiry.isoformat()} not in master") from None

    def get(self, instrument_id: int) -> Instrument:
        try:
            return self._by_id[instrument_id]
        except KeyError:
            raise InstrumentNotFound(f"instrument {instrument_id} not in master") from None
