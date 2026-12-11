from decimal import Decimal

from scalper.engine.stops import initial_sl, round_tick, sl_hit, trail_sl

D = Decimal


def test_round_tick():            assert round_tick(D("101.23")) == D("101.25")
def test_initial_sl():            assert initial_sl(D("100"), D("14")) == D("86")
def test_trail_moves_up_in_steps():
    # base SL 86, entry 100, step 5: ltp 111 -> two full steps of profit -> SL 96
    assert trail_sl(D("86"), D("86"), D("100"), D("111"), D("5")) == D("96")
def test_trail_never_moves_down():
    assert trail_sl(D("86"), D("96"), D("100"), D("90"), D("5")) == D("96")
def test_sl_hit_inclusive():
    assert sl_hit(D("86"), D("86")) and not sl_hit(D("86.05"), D("86"))
