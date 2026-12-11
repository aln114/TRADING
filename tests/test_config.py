from scalper.config import Mode, Settings


def test_mode_defaults_to_paper():
    assert Settings(engine_token="t").mode is Mode.PAPER
