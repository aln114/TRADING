"""Engine settings. PAPER mode is the default and the only mode wired in Phases 1-3."""
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum


class Mode(StrEnum):
    PAPER = "PAPER"
    LIVE = "LIVE"


@dataclass(frozen=True)
class Settings:
    # repr=False keeps the token out of any accidental print/log of Settings.
    engine_token: str = field(repr=False)
    mode: Mode = Mode.PAPER
    max_daily_loss: Decimal = Decimal("1000")
    max_lots_per_trade: int = 1
    slippage_ticks: int = 1
    quote_max_age_s: int = 3
    tsl_step: Decimal = Decimal("5")
    # Open lots across all positions; None means "same as max_lots_per_trade".
    max_open_lots: int | None = None
    # Refuse entries whose stop-loss could take the day past max_daily_loss.
    # Off in the library (the plan's tests trade 2 lots x 14 pts against a 1000 limit);
    # the engine launcher (python -m scalper) switches it on.
    enforce_stop_risk_cap: bool = False
