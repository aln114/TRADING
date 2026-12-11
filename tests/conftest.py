"""Shared fixtures. Tests never touch the real Windows credential store or network."""
import json

import httpx
import keyring
import keyring.backend
import pytest

from scalper.credentials import CredentialStore


class MemoryKeyring(keyring.backend.KeyringBackend):
    """In-memory keyring so tests never read or write real credentials."""
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._data.get((service, username))

    def set_password(self, service, username, password):
        self._data[(service, username)] = password

    def delete_password(self, service, username):
        self._data.pop((service, username), None)


@pytest.fixture(autouse=True)
def memory_keyring():
    previous = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(previous)


@pytest.fixture
def store():
    return CredentialStore(service="scalper-test")


class MockXts:
    """Fake XTS server built on httpx.MockTransport (dummy tokens, no real keys)."""

    def __init__(self, fail_quotes: bool = False) -> None:
        self.fail_quotes = fail_quotes
        self.last_login_body: dict | None = None
        self.last_md_login_body: dict | None = None
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/interactive/user/session"):
            self.last_login_body = json.loads(request.content)
            return httpx.Response(200, json={"type": "success", "result": {"token": "itok", "userID": "U1"}})
        if path.endswith("/auth/login"):
            self.last_md_login_body = json.loads(request.content)
            return httpx.Response(200, json={"type": "success", "result": {"token": "mtok", "userID": "U1"}})
        if path.endswith("/instruments/quotes"):
            if self.fail_quotes:
                return httpx.Response(500, text="internal error")
            if request.headers.get("authorization") != "mtok":
                return httpx.Response(401, json={"type": "error"})
            body = json.loads(request.content)
            iid = body["instruments"][0]["exchangeInstrumentID"]
            quote = '{"ExchangeInstrumentID": %d, "Touchline": {"LastTradedPrice": 101.35}}' % iid
            return httpx.Response(200, text='{"type": "success", "result": {"listQuotes": [%s]}}'
                                  % json.dumps(quote))
        return httpx.Response(404)


@pytest.fixture
def mock_xts():
    return MockXts()


@pytest.fixture
def mock_xts_500():
    return MockXts(fail_quotes=True)
