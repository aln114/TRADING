"""Extra (not in the plan's 44): the local web UI service (static page + proxy)."""
import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import make_deps
from scalper.api.app import create_app
from scalper.engine.order_manager import OrderManager
from webui.server import create_ui_app

UI = "http://127.0.0.1:8780"
H = {"X-Engine-Token": "test-token"}
ENTER = {"client_order_id": "w1", "option_type": "CE", "offset": 0, "lots": 1,
         "sl_points": "14", "spot": "25010"}


@pytest.fixture
def ui(clock, fake_quotes, master, audit):
    deps = make_deps(clock, fake_quotes, master)
    engine_app = create_app(deps["settings"], engine=OrderManager(**deps, audit=audit))
    engine = httpx.AsyncClient(transport=httpx.ASGITransport(app=engine_app), base_url="http://engine")
    with TestClient(create_ui_app(port=8780, engine=engine), base_url=UI) as c:
        yield c


def test_page_served_with_strict_security_headers(ui):
    r = ui.get("/")
    assert r.status_code == 200 and "BUY CALL" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_foreign_host_header_is_refused(ui):  # DNS-rebinding defence
    assert ui.get("/", headers={"Host": "evil.example:8780"}).status_code == 400


def test_proxy_requires_engine_token(ui):
    assert ui.get("/api/positions").status_code == 401
    assert ui.get("/api/positions", headers=H).json() == []


def test_proxy_places_order_with_token(ui):
    r = ui.post("/api/orders/enter", json=ENTER, headers={**H, "Origin": UI})
    assert r.status_code == 201 and r.json()["client_order_id"] == "w1"


def test_cross_site_post_is_refused(ui):
    r = ui.post("/api/orders/enter", json=ENTER, headers={**H, "Origin": "https://evil.example"})
    assert r.status_code == 403


def test_unknown_api_path_is_not_forwarded(ui):
    assert ui.get("/api/../../etc/passwd", headers=H).status_code == 404
    assert ui.get("/api/admin", headers=H).status_code == 404
