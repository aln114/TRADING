from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from conftest import make_deps
from scalper.api.app import create_app
from scalper.engine.order_manager import OrderManager
from scalper.engine.risk import DailyLossLocked

H = {"X-Engine-Token": "test-token"}
ENTER = {"client_order_id": "c1", "option_type": "CE", "offset": 0, "lots": 1,
         "sl_points": "14", "spot": "25010"}


def _client(deps, audit):
    om = OrderManager(**deps, audit=audit)
    return TestClient(create_app(deps["settings"], engine=om))


@pytest.fixture
def api(clock, fake_quotes, master, audit):
    with _client(make_deps(clock, fake_quotes, master), audit) as c:
        yield c


@pytest.fixture
def api_locked(clock, fake_quotes, master, audit):
    deps = make_deps(clock, fake_quotes, master)
    with pytest.raises(DailyLossLocked):
        deps["risk"].check_entry(1, Decimal("-1000"))  # lock the day before the API starts
    with _client(deps, audit) as c:
        yield c


def test_enter_then_positions(api):
    r = api.post("/orders/enter", json=ENTER, headers=H); assert r.status_code == 201
    assert len(api.get("/positions", headers=H).json()) == 1
def test_risk_block_returns_409(api_locked):
    r = api_locked.post("/orders/enter", json=ENTER, headers=H)
    assert r.status_code == 409 and r.json()["error"] == "DailyLossLocked"
def test_square_off_all_closes_everything(api):
    api.post("/orders/enter", json=ENTER, headers=H)
    api.post("/orders/square-off-all", headers=H)
    assert api.get("/positions", headers=H).json() == []
def test_responses_contain_no_secrets(api):
    body = api.post("/orders/enter", json=ENTER, headers=H).text.lower()
    assert "secret" not in body and "token" not in body
