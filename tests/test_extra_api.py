"""Extra (not in the plan's 44): every route is token-guarded; input and error mapping."""
import pytest
from fastapi.testclient import TestClient

from conftest import all_routes, make_deps
from scalper.api.app import create_app
from scalper.engine.order_manager import OrderManager

H = {"X-Engine-Token": "test-token"}
ENTER = {"client_order_id": "c1", "option_type": "CE", "offset": 0, "lots": 1,
         "sl_points": "14", "spot": "25010"}


@pytest.fixture
def api(clock, fake_quotes, master, audit):
    deps = make_deps(clock, fake_quotes, master)
    with TestClient(create_app(deps["settings"], engine=OrderManager(**deps, audit=audit))) as c:
        yield c


def test_every_route_except_health_needs_token(api):
    routes = all_routes(api.app)
    assert len(routes) >= 10, "route discovery is broken"
    for route in routes:
        path = getattr(route, "path", "")
        for method in getattr(route, "methods", set()) - {"HEAD"}:
            if path == "/health":
                continue
            url = path.replace("{trade_id}", "x")
            r = api.request(method, url)
            assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a token"


def test_float_prices_are_refused(api):
    r = api.post("/orders/enter", json={**ENTER, "sl_points": 14.5}, headers=H)
    assert r.status_code == 422


def test_stale_quote_returns_409(api, age_quotes):
    age_quotes(seconds=10)
    r = api.post("/orders/enter", json=ENTER, headers=H)
    assert r.status_code == 409 and r.json() == {"error": "StaleQuote"}


def test_exit_unknown_trade_is_404(api):
    assert api.post("/orders/nope/exit", json={"fraction": "1"}, headers=H).status_code == 404


def test_kill_switch_closes_and_locks(api):
    api.post("/orders/enter", json=ENTER, headers=H)
    api.post("/kill", headers=H)
    assert api.get("/positions", headers=H).json() == []
    r = api.post("/orders/enter", json={**ENTER, "client_order_id": "c2"}, headers=H)
    assert r.status_code == 409 and r.json()["error"] == "DailyLossLocked"
    assert api.get("/status", headers=H).json()["locked"] is True


def test_prices_are_strings_in_responses(api):
    t = api.post("/orders/enter", json=ENTER, headers=H).json()
    from decimal import Decimal
    assert all(isinstance(t[k], str) for k in ("entry", "sl", "base_sl", "realized"))
    assert Decimal(t["entry"]) == Decimal("100") and Decimal(t["sl"]) == Decimal("86")
