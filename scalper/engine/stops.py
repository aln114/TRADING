"""Pure stop-loss arithmetic. No I/O, no clock, Decimal only."""
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

TICK = Decimal("0.05")


def _require_decimal(*values: object) -> None:
    for v in values:
        if not isinstance(v, Decimal):
            raise TypeError(f"prices must be Decimal, got {type(v).__name__}")


def round_tick(price: Decimal) -> Decimal:
    """Round to the nearest 0.05 tick (halves round up)."""
    _require_decimal(price)
    return (price / TICK).quantize(Decimal(1), rounding=ROUND_HALF_UP) * TICK


def initial_sl(entry: Decimal, sl_points: Decimal) -> Decimal:
    """Stop `sl_points` below entry, on the tick grid, never below one tick."""
    _require_decimal(entry, sl_points)
    return max(TICK, round_tick(entry - sl_points))


def trail_sl(base_sl: Decimal, current_sl: Decimal, entry: Decimal,
             ltp: Decimal, step: Decimal) -> Decimal:
    """Raise the stop by one `step` for every full `step` of profit; never lower it."""
    _require_decimal(base_sl, current_sl, entry, ltp, step)
    steps = ((ltp - entry) / step).to_integral_value(rounding=ROUND_FLOOR)
    return max(current_sl, round_tick(base_sl + steps * step))


def sl_hit(ltp: Decimal, sl: Decimal) -> bool:
    """True when the last traded price is at or below the stop."""
    _require_decimal(ltp, sl)
    return ltp <= sl
