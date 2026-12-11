from decimal import Decimal

import pytest

from scalper.broker.base import BrokerError, LiveTradingDisabled
from scalper.broker.xts import XtsClient
from scalper.credentials import Credentials
from scalper.models import OrderRequest, Side

CREDS = Credentials("k", "s", "mk", "ms")
REQ = OrderRequest("c1", 123, Side.BUY, 65)


class _LoggedIn:
    """Wraps an XtsClient so each awaited call logs in first (tests only)."""

    def __init__(self, client: XtsClient) -> None:
        self._client = client

    def __getattr__(self, name):
        method = getattr(self._client, name)

        async def call(*args, **kwargs):
            await self._client.login()
            return await method(*args, **kwargs)
        return call


def logged_in(mock) -> _LoggedIn:
    return _LoggedIn(XtsClient("https://xts.test", CREDS, http=mock.client))


async def test_login_sends_keys_and_stores_token(mock_xts):  # mock returns a token
    client = XtsClient("https://xts.test", CREDS, http=mock_xts.client)
    await client.login()
    assert mock_xts.last_login_body["appKey"] == "k"
async def test_quote_parsed_to_decimal(mock_xts):
    q = await logged_in(mock_xts).get_quote(123)
    assert q.ltp == Decimal("101.35") and q.instrument_id == 123
async def test_http_error_becomes_broker_error(mock_xts_500):
    with pytest.raises(BrokerError): await logged_in(mock_xts_500).get_quote(123)
async def test_place_order_is_disabled(mock_xts):
    with pytest.raises(LiveTradingDisabled):
        await logged_in(mock_xts).place_order(REQ)
