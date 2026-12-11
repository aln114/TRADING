"""Read-only Symphony XTS client: login, instrument master, quotes.

Live order placement is DISABLED in Phases 1-3: place_order/cancel_order raise
LiveTradingDisabled. Tokens live only in private attributes and are never logged.

Endpoint paths and field names follow the public Symphony XTS docs
(developers.symphonyfintech.in). Brokers differ in URL prefix, so the prefixes
are constructor arguments.
"""
import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx

from scalper.broker.base import BrokerError, LiveTradingDisabled
from scalper.credentials import Credentials
from scalper.models import Instrument, OptionType, Order, OrderRequest, Quote
from scalper.timeutil import IST, ist_now

# TODO(verify with broker docs): some brokers serve market data under
# "/apibinarymarketdata" instead of "/apimarketdata".
INTERACTIVE_PREFIX = "/interactive"
MARKETDATA_PREFIX = "/apimarketdata"
LOGIN_SOURCE = "WEBAPI"  # TODO(verify with broker docs): "WEBAPI" vs "WebAPI"

SEGMENT_NSECM = 1  # cash/index segment
SEGMENT_NSEFO = 2  # F&O segment
NIFTY_INDEX_ID = 26000  # TODO(verify with broker docs): NIFTY 50 index id in NSECM
TOUCHLINE = 1501  # xtsMessageCode for top-of-book quotes
QUOTE_BATCH = 50  # TODO(verify with broker docs): max instruments per quotes request and rate limit
XTS_EPOCH = datetime(1980, 1, 1, tzinfo=IST)  # TODO(verify with broker docs): LastUpdateTime epoch

# Master columns for options (docs: ExchangeSegment|ExchangeInstrumentID|InstrumentType|
# Name|Description|Series|NameWithSeries|InstrumentID|PriceBand.High|PriceBand.Low|
# FreezeQty|TickSize|LotSize|Multiplier|UnderlyingInstrumentId|UnderlyingIndexName|
# ContractExpiration|StrikePrice|OptionType|...). Older gateways omit Multiplier,
# which shifts the last three columns left by one; both layouts are accepted.
_OPTION_CODES = {"3": OptionType.CE, "4": OptionType.PE}


def _parse_json(text: str) -> dict:
    # parse_float=Decimal: prices must never pass through float.
    return json.loads(text, parse_float=Decimal)


def parse_master(text: str, underlying: str = "NIFTY") -> list[Instrument]:
    """Parse the pipe-delimited instrument master into NIFTY option Instruments."""
    out: list[Instrument] = []
    for line in text.splitlines():
        f = line.split("|")
        if len(f) < 18 or f[0] != "NSEFO" or f[3] != underlying or f[5] != "OPTIDX":
            continue
        for exp_i in (16, 15):
            try:
                expiry = date.fromisoformat(f[exp_i][:10])
                strike = int(Decimal(f[exp_i + 1]))
                option_type = _OPTION_CODES[f[exp_i + 2].strip()]
                break
            except (ValueError, InvalidOperation, KeyError, IndexError):
                continue
        else:
            continue
        try:
            out.append(Instrument(
                instrument_id=int(f[1]),
                symbol=f[4],
                strike=strike,
                option_type=option_type,
                expiry=expiry,
                lot_size=int(f[12]),
            ))
        except ValueError:
            continue
    return out


class XtsClient:
    def __init__(self, base_url: str, creds: Credentials, http: httpx.AsyncClient | None = None,
                 *, clock: Callable[[], datetime] = ist_now,
                 interactive_prefix: str = INTERACTIVE_PREFIX,
                 marketdata_prefix: str = MARKETDATA_PREFIX) -> None:
        self._base = base_url.rstrip("/")
        self.__creds = creds
        self._http = http or httpx.AsyncClient(timeout=10.0)
        self._clock = clock
        self._ia = interactive_prefix
        self._md = marketdata_prefix
        self.__interactive_token: str | None = None
        self.__market_token: str | None = None

    def __repr__(self) -> str:
        return f"XtsClient(base_url={self._base!r}, logged_in={self.__market_token is not None})"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, path: str, body: dict, token: str | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["authorization"] = token
        try:
            resp = await self._http.post(self._base + path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise BrokerError(f"network error calling {path}: {type(e).__name__}") from None
        if resp.status_code >= 400:
            # Never include the response body: it may echo request data.
            raise BrokerError(f"HTTP {resp.status_code} from {path}")
        try:
            data = _parse_json(resp.text)
        except ValueError:
            raise BrokerError(f"invalid JSON from {path}") from None
        if not isinstance(data, dict) or data.get("type") != "success":
            raise BrokerError(f"broker returned an error for {path}")
        return data

    async def login(self) -> None:
        c = self.__creds
        # TODO(verify with broker docs): newer XTS gateways may require the OAuth
        # flow (accessToken/uniqueKey) for the interactive session.
        ia = await self._post(f"{self._ia}/user/session",
                              {"appKey": c.app_key, "secretKey": c.app_secret, "source": LOGIN_SOURCE})
        md = await self._post(f"{self._md}/auth/login",
                              {"appKey": c.market_key, "secretKey": c.market_secret, "source": LOGIN_SOURCE})
        try:
            self.__interactive_token = str(ia["result"]["token"])
            self.__market_token = str(md["result"]["token"])
        except (KeyError, TypeError):
            raise BrokerError("login response had no token") from None

    def _md_token(self) -> str:
        if not self.__market_token:
            raise BrokerError("not logged in")
        return self.__market_token

    async def get_instruments(self) -> list[Instrument]:
        data = await self._post(f"{self._md}/instruments/master",
                                {"exchangeSegmentList": ["NSEFO"]}, token=self._md_token())
        result = data.get("result")
        if not isinstance(result, str):
            raise BrokerError("instrument master was not text")
        return parse_master(result)

    def _parse_quote(self, raw: object, instrument_id: int | None = None) -> Quote:
        try:
            # TODO(verify with broker docs): listQuotes holds JSON strings with a Touchline object.
            q = _parse_json(raw) if isinstance(raw, str) else raw
            iid = int(q.get("ExchangeInstrumentID", instrument_id))
            ltp = q["Touchline"]["LastTradedPrice"]
            ltp = ltp if isinstance(ltp, Decimal) else Decimal(str(int(ltp)))
            received = self._clock()
            ts = received
            upd = q["Touchline"].get("LastUpdateTime")
            if isinstance(upd, (int, Decimal)) and upd > 0:
                exchange_ts = (XTS_EPOCH + timedelta(seconds=int(upd))).astimezone(received.tzinfo or IST)
                # Never later than when we received it: a wrong epoch must not make a
                # frozen price look fresh for hours.
                ts = min(exchange_ts, received)
        except (KeyError, IndexError, TypeError, ValueError, InvalidOperation, AttributeError):
            raise BrokerError("unexpected quote format") from None
        return Quote(instrument_id=iid, ltp=ltp, ts=ts)

    async def _quotes_request(self, ids: list[int], exchange_segment: int) -> list:
        data = await self._post(f"{self._md}/instruments/quotes", {
            "instruments": [{"exchangeSegment": exchange_segment, "exchangeInstrumentID": i} for i in ids],
            "xtsMessageCode": TOUCHLINE,
            "publishFormat": "JSON",
        }, token=self._md_token())
        try:
            return list(data["result"]["listQuotes"])
        except (KeyError, TypeError):
            raise BrokerError("unexpected quote format") from None

    async def get_quote(self, instrument_id: int, exchange_segment: int = SEGMENT_NSEFO) -> Quote:
        raw = await self._quotes_request([instrument_id], exchange_segment)
        if not raw:
            raise BrokerError("no quote returned")
        q = self._parse_quote(raw[0], instrument_id)
        if q.ltp <= 0:
            raise BrokerError("no trades yet for this instrument")
        return q

    async def get_quotes(self, instrument_ids: list[int],
                         exchange_segment: int = SEGMENT_NSEFO) -> dict[int, Quote]:
        """Many quotes in as few requests as possible (chunks of QUOTE_BATCH)."""
        out: dict[int, Quote] = {}
        ids = list(dict.fromkeys(instrument_ids))
        for n in range(0, len(ids), QUOTE_BATCH):
            for raw in await self._quotes_request(ids[n:n + QUOTE_BATCH], exchange_segment):
                q = self._parse_quote(raw)
                if q.ltp > 0:  # LTP 0 means untraded: not a price
                    out[q.instrument_id] = q
        return out

    async def place_order(self, req: OrderRequest) -> Order:
        raise LiveTradingDisabled("Live trading is Phase 5")

    async def cancel_order(self, order_id: str) -> Order:
        raise LiveTradingDisabled("Live trading is Phase 5")
