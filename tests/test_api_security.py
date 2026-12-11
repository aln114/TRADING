from fastapi.testclient import TestClient

from scalper.api.app import create_app
from scalper.config import Settings


def client(token="secret"):
    return TestClient(create_app(Settings(engine_token=token)))


def test_health_needs_no_token():
    assert client().get("/health").json() == {"status": "ok", "mode": "PAPER"}


def test_protected_route_rejects_missing_token():
    assert client().get("/positions").status_code == 401


def test_protected_route_rejects_wrong_token():
    assert client().get("/positions", headers={"X-Engine-Token": "nope"}).status_code == 401


def test_cors_blocks_foreign_origin():
    r = client().options("/positions", headers={"Origin": "https://evil.example",
        "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_allows_tauri_origin():
    r = client().options("/positions", headers={"Origin": "tauri://localhost",
        "Access-Control-Request-Method": "GET"})
    assert r.headers["access-control-allow-origin"] == "tauri://localhost"
