import csv
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from scalper.instruments import InstrumentMaster, InstrumentNotFound, atm_strike
from scalper.models import Instrument, OptionType

D = Decimal
FIXTURE = Path(__file__).parent / "fixtures" / "nifty_options.csv"
EXP1 = date(2026, 12, 15)
EXP2 = date(2026, 12, 22)


def load_fixture() -> list[Instrument]:
    with FIXTURE.open(newline="") as f:
        return [
            Instrument(
                instrument_id=int(r["instrument_id"]),
                symbol=r["symbol"],
                strike=int(r["strike"]),
                option_type=OptionType(r["option_type"]),
                expiry=date.fromisoformat(r["expiry"]),
                lot_size=int(r["lot_size"]),
            )
            for r in csv.DictReader(f)
        ]


@pytest.fixture
def master():
    return InstrumentMaster(load_fixture())


def test_atm_rounds_to_nearest_50():
    assert atm_strike(D("25024.9")) == 25000 and atm_strike(D("25025")) == 25050
def test_itm_call_is_lower_strike(master):
    assert master.pick(EXP1, D("25010"), OptionType.CE, +1).strike == 24950
def test_itm_put_is_higher_strike(master):
    assert master.pick(EXP1, D("25010"), OptionType.PE, +1).strike == 25050
def test_otm_call(master):
    assert master.pick(EXP1, D("25010"), OptionType.CE, -1).strike == 25050
def test_nearest_expiry_skips_past(master):
    assert master.nearest_expiry(EXP1 + timedelta(days=1)) == EXP2
def test_missing_strike_raises(master):
    with pytest.raises(InstrumentNotFound): master.pick(EXP1, D("30000"), OptionType.CE, 0)
