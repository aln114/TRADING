"""DEMO market: simulated NIFTY spot and option prices for trying the engine and
web UI without broker access (e.g. before XTS keys arrive, or at night).

Everything here is fake and clearly labelled DEMO. It never talks to a broker.
Prices are built from integer tick moves, so they are exact Decimals on 0.05.
"""
import random
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from scalper.engine.risk import MARKET_CLOSE, MARKET_OPEN
from scalper.engine.stops import TICK, round_tick
from scalper.instruments import STRIKE_STEP, atm_strike
from scalper.models import Instrument, OptionType, Quote
from scalper.timeutil import IST, ist_now


def _next_tuesdays(today: date, n: int) -> list[date]:
    d = today + timedelta(days=(1 - today.weekday()) % 7)
    return [d + timedelta(weeks=k) for k in range(n)]


def demo_instruments(today: date, around: Decimal, lot_size: int,
                     strikes_each_side: int = 30, expiries: int = 2) -> list[Instrument]:
    centre = atm_strike(around)
    out = []
    for exp in _next_tuesdays(today, expiries):
        for k in range(-strikes_each_side, strikes_each_side + 1):
            strike = centre + k * STRIKE_STEP
            for code, ot in ((1, OptionType.CE), (2, OptionType.PE)):
                iid = int(f"9{exp:%y%m%d}{strike:06d}{code}")
                out.append(Instrument(iid, f"DEMO-NIFTY{exp:%y%b%d}{strike}{ot.value}".upper(),
                                      strike, ot, exp, lot_size))
    return out


class DemoMarket:
    """Random-walk spot; option price = intrinsic value + a time value that shrinks
    away from the money, plus a little noise. Good enough to exercise the engine."""

    def __init__(self, clock: Callable[[], datetime], instruments: list[Instrument],
                 start_spot: Decimal = Decimal("25000"), seed: int | None = None) -> None:
        self._clock = clock
        self._by_id = {i.instrument_id: i for i in instruments}
        self._spot = start_spot
        self._rng = random.Random(seed)

    def _step_spot(self) -> None:
        self._spot = max(Decimal("1000"), self._spot + TICK * self._rng.randint(-120, 120))

    def _price(self, ins: Instrument) -> Decimal:
        strike = Decimal(ins.strike)
        intrinsic = max(Decimal(0), self._spot - strike if ins.option_type is OptionType.CE
                        else strike - self._spot)
        time_value = max(Decimal("3"), Decimal("110") - abs(self._spot - strike) * Decimal("0.35"))
        noise = TICK * self._rng.randint(-10, 10)
        return max(TICK, round_tick(intrinsic + time_value + noise))

    async def spot(self) -> Quote:
        self._step_spot()
        return Quote(0, self._spot, self._clock())

    async def quotes(self, ids: list[int]) -> dict[int, Quote]:
        now = self._clock()
        return {i: Quote(i, self._price(self._by_id[i]), now) for i in ids if i in self._by_id}


class DemoClock:
    """DEMO-only clock. If the real market is open it is the real IST time; otherwise it
    replays a simulated session (most recent weekday, from 10:00 IST) so the demo can
    be tried at night or on weekends. Never used with a real broker."""

    def __init__(self, real: Callable[[], datetime] = ist_now) -> None:
        self._real = real
        start = real()
        local = start.astimezone(IST)
        if local.weekday() < 5 and MARKET_OPEN <= local.time() < MARKET_CLOSE:
            self._offset = timedelta(0)
        else:
            d = local.date()
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            self._offset = datetime.combine(d, time(10, 0), IST) - start
        self.simulated = self._offset != timedelta(0)

    def __call__(self) -> datetime:
        return self._real() + self._offset
