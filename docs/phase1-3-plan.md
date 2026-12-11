# Scalping Engine (Phases 1–3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **For this project:** the owner implements every task by hand, without help. Treat each task as a self-contained exercise: read the test, make it fail, write the code, make it pass, commit.

**Goal:** A Python trading engine that connects read-only to an XTS broker, paper-trades NIFTY options with stop-loss, trailing stop-loss, square-off and a daily loss lock, logs every event, and is controlled through a token-protected local API.

**Architecture:** A `BrokerClient` protocol has two implementations: `XtsClient` (real login and prices, with live orders disabled) and `PaperBroker` (simulated fills at live prices). An `OrderManager` uses that protocol together with `stops`, `RiskGuard` and `AuditLog`. A FastAPI app exposes the engine on `127.0.0.1`, guarded by a per-launch secret token and a strict CORS allow-list.

**Tech Stack:**
- Python 3.13
- FastAPI, uvicorn, httpx, pydantic v2
- keyring
- sqlite3 (standard library)
- pytest, pytest-asyncio

**Spec:** `../2-roadmap/roadmap.md` (sections 0 and 2, Phases 1–3)

## Global Constraints

- Python `>=3.13`. Third-party runtime dependencies are limited to: `fastapi`, `uvicorn`, `httpx`, `pydantic`, `keyring`.
- `Settings.mode` defaults to `Mode.PAPER`. There is **no live order path** in Phases 1–3: `XtsClient.place_order` raises `LiveTradingDisabled`.
- The API listens only on `127.0.0.1`. Every endpoint except `GET /health` needs the header `X-Engine-Token`, compared with `secrets.compare_digest`. CORS `allow_origins` is exactly `["tauri://localhost", "http://tauri.localhost"]`, never `"*"`.
- Secrets (API key, secret, session token) are never written to logs, the audit DB, or API responses.
- Times use IST (`zoneinfo.ZoneInfo("Asia/Kolkata")`). The market is open **09:15–15:30 IST, Monday–Friday**. The clock is always injected, so tests never read the real time.
- Prices are `Decimal`, never `float`. The tick size is `Decimal("0.05")`. The NIFTY strike step is `50`.
- Lot size comes from the instrument master and is never hard-coded. NSE changes it by circular.
- Default risk settings: `max_daily_loss = Decimal("1000")` INR, `max_lots_per_trade = 1`, `slippage_ticks = 1`, `quote_max_age_s = 3`, `tsl_step = Decimal("5")`.

## Review Focus

1. **Price gaps through the stop-loss:** the stop fills at the next LTP, not at the stop price, and the P&L shows the real (worse) loss. *(Task 8)*
2. **Double-clicking BUY:** the same `client_order_id` within 2 s gives one position, not two. *(Task 8)*
3. **Stale prices:** with no tick for more than `quote_max_age_s`, new entries are refused with `StaleQuote`, while exits are still allowed. *(Task 8)*
4. **Ordering outside market hours:** entries are refused with `MarketClosed`. *(Task 7)*
5. **Restart with an open position:** `OrderManager.restore()` rebuilds open positions and stop-losses from the audit log. *(Task 6, Task 8)*

---

### Task 1: Project skeleton, settings, and token-protected health API (Phase 1 exit)

**Files:**
- Create: `pyproject.toml`, `scalper/__init__.py`, `scalper/config.py`, `scalper/api/__init__.py`, `scalper/api/app.py`
- Test: `tests/test_api_security.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class Mode(StrEnum): PAPER, LIVE`
  - `@dataclass(frozen=True) class Settings: mode=Mode.PAPER, max_daily_loss=Decimal("1000"), max_lots_per_trade=1, slippage_ticks=1, quote_max_age_s=3, tsl_step=Decimal("5"), engine_token: str`
  - `def create_app(settings: Settings, engine: object | None = None) -> FastAPI`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
def test_mode_defaults_to_paper():
    assert Settings(engine_token="t").mode is Mode.PAPER

# tests/test_api_security.py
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
```

- [ ] **Step 2: Run** `pytest -v`. Expected: FAIL (import errors).
- [ ] **Step 3: Implement** `Settings`, `Mode` and `create_app`. Use a FastAPI dependency `require_token(x_engine_token: str = Header(None))` that raises `HTTPException(401)`. Add `CORSMiddleware` with the exact allow-list. For now `GET /positions` returns `[]`.
- [ ] **Step 4: Run** `pytest -v`. Expected: 6 passed.
- [ ] **Step 5: Commit** with `git init` (first time only), then `git add -A && git commit -m "feat: skeleton with token-protected API"`.

---

### Task 2: Domain models and stop-loss rules

**Files:**
- Create: `scalper/models.py`, `scalper/engine/__init__.py`, `scalper/engine/stops.py`
- Test: `tests/test_stops.py`

**Interfaces:**
- Produces:
  - `class OptionType(StrEnum): CE, PE`
  - `class Side(StrEnum): BUY, SELL`
  - `class OrderStatus(StrEnum): OPEN, FILLED, REJECTED, CANCELLED`
  - `@dataclass(frozen=True) Instrument(instrument_id: int, symbol: str, strike: int, option_type: OptionType, expiry: date, lot_size: int)`
  - `@dataclass(frozen=True) Quote(instrument_id: int, ltp: Decimal, ts: datetime)`
  - `@dataclass(frozen=True) OrderRequest(client_order_id: str, instrument_id: int, side: Side, qty: int)`
  - `@dataclass Order(order_id: str, request: OrderRequest, status: OrderStatus, fill_price: Decimal | None, reason: str | None)`
  - `def round_tick(price: Decimal) -> Decimal` (rounds to the nearest 0.05)
  - `def initial_sl(entry: Decimal, sl_points: Decimal) -> Decimal`
  - `def trail_sl(base_sl: Decimal, current_sl: Decimal, entry: Decimal, ltp: Decimal, step: Decimal) -> Decimal`. `base_sl` is the stop set at entry; the result is `max(current_sl, base_sl + floor((ltp - entry) / step) * step)`.
  - `def sl_hit(ltp: Decimal, sl: Decimal) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run** `pytest tests/test_stops.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the models and the four functions in `scalper/models.py` and `scalper/engine/stops.py`. Use `ROUND_HALF_UP` to the 0.05 tick in `round_tick`.
- [ ] **Step 4: Run** the tests. Expected: 5 passed.
- [ ] **Step 5: Commit** with `git commit -am "feat: models and stop-loss rules"`.

---

### Task 3: Instrument master and strike picker

**Files:**
- Create: `scalper/instruments.py`
- Test: `tests/test_instruments.py`, `tests/fixtures/nifty_options.csv`

**Interfaces:**
- Consumes: `Instrument`, `OptionType` (Task 2)
- Produces:
  - `def atm_strike(spot: Decimal, step: int = 50) -> int`
  - `class InstrumentMaster: __init__(self, instruments: list[Instrument])`, `nearest_expiry(today: date) -> date`, `pick(expiry: date, spot: Decimal, option_type: OptionType, offset: int) -> Instrument`
  - `offset` is the number of strikes in the money: `+1` = 1 strike ITM, `0` = ATM, `-1` = 1 strike OTM.
  - `class InstrumentNotFound(Exception)`

- [ ] **Step 1: Write the failing tests.** The fixture CSV has the columns `instrument_id,symbol,strike,option_type,expiry,lot_size`, with strikes 24900–25100 for CE and PE on two expiries.

```python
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
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** Index by `(expiry, strike, option_type)` in a dict. Lot size always comes from the `Instrument`.
- [ ] **Step 4: Run** the tests. Expected: 6 passed.
- [ ] **Step 5: Commit** with `git commit -am "feat: instrument master and strike picker"`.

---

### Task 4: Credential store and read-only XTS client (Phase 2)

**Files:**
- Create: `scalper/credentials.py`, `scalper/broker/__init__.py`, `scalper/broker/base.py`, `scalper/broker/xts.py`
- Test: `tests/test_credentials.py`, `tests/test_xts_client.py`

**Interfaces:**
- Consumes: the models from Task 2
- Produces:
  - `class BrokerError(Exception)`, `class LiveTradingDisabled(BrokerError)`
  - `class BrokerClient(Protocol)` with async methods:
    - `login() -> None`
    - `get_quote(instrument_id: int) -> Quote`
    - `get_instruments() -> list[Instrument]`
    - `place_order(req: OrderRequest) -> Order`
    - `cancel_order(order_id: str) -> Order`
  - `@dataclass(frozen=True) Credentials(app_key: str, app_secret: str, market_key: str, market_secret: str)` with `__repr__` that masks all values as `"****"`
  - `CredentialStore(service: str = "scalper")`, with `save(c: Credentials) -> None` and `load() -> Credentials | None`
  - `XtsClient(base_url: str, creds: Credentials, http: httpx.AsyncClient | None = None)` implementing `BrokerClient`

- [ ] **Step 1: Write the failing tests.** Set up an in-memory keyring in `tests/conftest.py`: a small `MemoryKeyring(keyring.backend.KeyringBackend)` with a dict, installed with `keyring.set_keyring(...)`, so tests never touch your real Windows credentials. For HTTP, use `httpx.MockTransport`.

```python
def test_credentials_round_trip(store):
    c = Credentials("k", "s", "mk", "ms"); store.save(c); assert store.load() == c
def test_credentials_repr_hides_secrets():
    r = repr(Credentials("APPKEY1", "SECRET1", "MKEY1", "MSECRET1"))
    assert not any(v in r for v in ("APPKEY1", "SECRET1", "MKEY1", "MSECRET1"))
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
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** Take the endpoint paths and JSON field names from your broker's Symphony XTS docs, not from memory. The endpoints seen in practice are `POST /interactive/user/session` (login) and `/apimarketdata/auth/login`, `/instruments/master`, `/instruments/quotes` (market data). Keep the session token in a private attribute. `place_order` and `cancel_order` raise `LiveTradingDisabled("Live trading is Phase 5")`.
- [ ] **Step 4: Run** the tests. Expected: 6 passed.
- [ ] **Step 5: Commit** with `git commit -am "feat: credential store and read-only XTS client"`.

---

### Task 5: Live price script (Phase 2 exit)

**Files:**
- Create: `scripts/live_prices.py`

**Interfaces:**
- Consumes: `CredentialStore`, `XtsClient`, `InstrumentMaster`, `atm_strike`

- [ ] **Step 1: Write** `async def main() -> None`. It loads credentials (and exits with a clear message if there are none), logs in, builds `InstrumentMaster(await client.get_instruments())`, then every second prints `HH:MM:SS  NIFTY <spot>  ATM <strike>  CE <ltp>  PE <ltp>` until Ctrl+C.
- [ ] **Step 2: Verify by hand during market hours:** run `python scripts/live_prices.py`. Expected: a line every second, with CE/PE prices changing and the ATM strike following the spot price. Outside market hours the prices stay frozen. That's expected.
- [ ] **Step 3: Commit** with `git commit -am "feat: live price script"`.

---

### Task 6: Audit log (SQLite)

**Files:**
- Create: `scalper/audit.py`
- Test: `tests/test_audit.py`

**Interfaces:**
- Produces:
  - `class AuditLog(path: str | Path)` (use `":memory:"` in tests)
  - `append(event_type: str, data: dict) -> int` (returns a row id; the timestamp is added automatically)
  - `events(since_id: int = 0) -> list[tuple[int, str, dict]]`
  - Event types used later: `"ENTRY"`, `"SL_SET"`, `"EXIT"`, `"REJECTED"`, `"LOCKED"`

- [ ] **Step 1: Write the failing tests.**

```python
def test_append_and_read_in_order(log):
    log.append("ENTRY", {"trade_id": "t1"}); log.append("EXIT", {"trade_id": "t1"})
    assert [e[1] for e in log.events()] == ["ENTRY", "EXIT"]
def test_survives_reopen(tmp_path):
    p = tmp_path / "a.db"; AuditLog(p).append("ENTRY", {"x": 1})
    assert AuditLog(p).events()[0][2] == {"x": 1}
def test_rejects_secret_keys(log):
    with pytest.raises(ValueError): log.append("ENTRY", {"app_secret": "s"})
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** Create one table with `id INTEGER PRIMARY KEY, ts TEXT, type TEXT, data TEXT` (JSON), using `PRAGMA journal_mode=WAL`. Refuse any key containing `secret`, `token`, `password` or `key` (case-insensitive) so secrets can't leak into the log.
- [ ] **Step 4: Run** the tests. Expected: 3 passed.
- [ ] **Step 5: Commit** with `git commit -am "feat: append-only audit log"`.

---

### Task 7: Paper broker and risk guard

**Files:**
- Create: `scalper/broker/paper.py`, `scalper/engine/risk.py`
- Test: `tests/test_paper_broker.py`, `tests/test_risk.py`

**Interfaces:**
- Consumes: `BrokerClient`, `Quote`, `OrderRequest`, `Order`, `round_tick`, `Settings`
- Produces:
  - `PaperBroker(quotes: Callable[[int], Quote], slippage_ticks: int = 1)` implementing `BrokerClient`. It fills market orders at once: BUY at `ltp + slippage`, SELL at `ltp - slippage`, never below `0.05`.
  - `class RiskGuard(settings: Settings, clock: Callable[[], datetime])` with:
    - `check_entry(lots: int, realized_pnl: Decimal) -> None`
    - `locked: bool`
  - Exceptions: `MarketClosed`, `DailyLossLocked`, `TooManyLots`, all subclasses of `class RiskBlocked(Exception)`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_buy_fills_at_ltp_plus_slippage():
    o = await PaperBroker(lambda i: Q(i, "100.00")).place_order(BUY)
    assert o.status is OrderStatus.FILLED and o.fill_price == D("100.05")
async def test_sell_never_below_tick():
    o = await PaperBroker(lambda i: Q(i, "0.05")).place_order(SELL)
    assert o.fill_price == D("0.05")
def test_entry_blocked_before_open():
    g = RiskGuard(S, clock=lambda: ist(2026, 12, 10, 9, 14))
    with pytest.raises(MarketClosed): g.check_entry(1, D("0"))
def test_entry_blocked_on_weekend():
    with pytest.raises(MarketClosed): RiskGuard(S, lambda: ist(2026, 12, 12, 10, 0)).check_entry(1, D("0"))
def test_daily_loss_locks_and_stays_locked():
    g = RiskGuard(S, OPEN_CLOCK)
    with pytest.raises(DailyLossLocked): g.check_entry(1, D("-1000"))
    with pytest.raises(DailyLossLocked): g.check_entry(1, D("0"))  # still locked
def test_too_many_lots():
    with pytest.raises(TooManyLots): RiskGuard(S, OPEN_CLOCK).check_entry(2, D("0"))
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** The lock triggers when `realized_pnl <= -max_daily_loss`, and only a new `RiskGuard` (the next day) clears it.
- [ ] **Step 4: Run** the tests. Expected: 6 passed.
- [ ] **Step 5: Commit** with `git commit -am "feat: paper broker and risk guard"`.

---

### Task 8: Order manager

**Files:**
- Create: `scalper/engine/order_manager.py`
- Test: `tests/test_order_manager.py`

**Interfaces:**
- Consumes: Tasks 2, 3, 6, 7 (`BrokerClient`, `InstrumentMaster`, `AuditLog`, `RiskGuard`, stops functions)
- Produces:
  - `@dataclass Trade(trade_id: str, instrument: Instrument, lots: int, entry: Decimal, base_sl: Decimal, sl: Decimal, open: bool, exit: Decimal | None)`
  - `class OrderManager` with `__init__(broker, master, risk, audit, quotes: Callable[[int], Quote], clock, settings)` and the methods:
    - `async enter(client_order_id: str, option_type: OptionType, offset: int, lots: int, sl_points: Decimal, spot: Decimal) -> Trade`
    - `async on_tick(quote: Quote) -> None` (checks the stop-loss and trails it)
    - `async exit(trade_id: str, fraction: Decimal = Decimal("1")) -> Trade` (`Decimal("0.5")` = HALF)
    - `async square_off_all() -> list[Trade]`
    - `open_trades() -> list[Trade]`
    - `realized_pnl() -> Decimal`
    - `@classmethod restore(cls, ..., audit) -> OrderManager` (rebuilds open trades from events)
  - `class StaleQuote(Exception)`

- [ ] **Step 1: Write the failing tests** (with a fake clock inside market hours, a `PaperBroker`, and `slippage_ticks=0` for exact numbers):

```python
async def test_enter_creates_trade_with_sl(om):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), spot=D("25010"))
    assert t.entry == D("100") and t.sl == D("86") and t.open
async def test_double_click_same_id_gives_one_trade(om):
    a = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    b = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    assert a.trade_id == b.trade_id and len(om.open_trades()) == 1
async def test_gap_through_sl_fills_at_ltp(om, set_ltp):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    set_ltp(D("70")); await om.on_tick(Q(t.instrument.instrument_id, "70"))
    assert not t.open and t.exit == D("70")      # not 86
async def test_trailing_raises_sl(om, set_ltp):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))  # tsl step from settings = 5
    await om.on_tick(Q(t.instrument.instrument_id, "111")); assert t.sl == D("96")
async def test_stale_quote_blocks_entry_not_exit(om, age_quotes):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    age_quotes(seconds=4)
    with pytest.raises(StaleQuote): await om.enter("c2", OptionType.PE, 0, 1, D("14"), D("25010"))
    assert not (await om.exit(t.trade_id)).open
async def test_half_exit_keeps_remaining_lots(om_2lots):
    t = await om_2lots.enter("c1", OptionType.CE, 0, 2, D("14"), D("25010"))
    t = await om_2lots.exit(t.trade_id, D("0.5")); assert t.lots == 1 and t.open
async def test_rejected_order_creates_no_trade(om_rejecting):
    with pytest.raises(BrokerError): await om_rejecting.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    assert om_rejecting.open_trades() == []
async def test_restore_rebuilds_open_trade(om, audit):
    t = await om.enter("c1", OptionType.CE, 0, 1, D("14"), D("25010"))
    om2 = OrderManager.restore(**deps, audit=audit)
    assert [x.trade_id for x in om2.open_trades()] == [t.trade_id] and om2.open_trades()[0].sl == D("86")
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Order of checks in `enter`: idempotency (an existing `client_order_id` returns the existing trade) → quote freshness → `risk.check_entry` → `master.pick` → `broker.place_order` → audit `ENTRY` + `SL_SET`.
  - Exits skip the freshness and risk checks.
  - Store lots × lot_size as the order quantity.
  - `restore` replays `ENTRY`/`SL_SET`/`EXIT` events in id order.
- [ ] **Step 4: Run** `pytest -v`. Expected: all tests pass.
- [ ] **Step 5: Commit** with `git commit -am "feat: order manager with SL, TSL, idempotency and recovery"`.

---

### Task 9: Order API (Phase 3 exit)

**Files:**
- Modify: `scalper/api/app.py`
- Create: `scalper/api/schemas.py`
- Test: `tests/test_api_orders.py`

**Interfaces:**
- Consumes: `OrderManager` (Task 8), `create_app` (Task 1)
- Produces the endpoints (all need the token):
  - `POST /orders/enter` with body `{client_order_id, option_type, offset, lots, sl_points, spot}`. Returns 201 with the trade, 409 on `RiskBlocked`/`StaleQuote` with `{"error": <class name>}`, and 502 on `BrokerError`.
  - `POST /orders/{trade_id}/exit` with body `{fraction}`
  - `POST /orders/square-off-all`
  - `GET /positions`
  - `GET /pnl` returns `{"realized": "<decimal>"}`

- [ ] **Step 1: Write the failing tests.**

```python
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
```

- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement.** Use pydantic request and response models in `schemas.py`, and serialise Decimals as strings. Add `scalper/__main__.py`, which runs `uvicorn.run(create_app(...), host="127.0.0.1", port=<from --port>)` and prints the generated token once at startup.
- [ ] **Step 4: Run** `pytest -v`. Expected: all tests pass.
- [ ] **Step 5: Verify by hand:** run `python -m scalper --port 8765`, then call `/orders/enter` with curl and the token, in paper mode during market hours. Expected: a trade is returned, `/positions` lists it, and `/orders/square-off-all` closes it.
- [ ] **Step 6: Commit** with `git commit -am "feat: token-protected order API (phase 3 complete)"`.

---

**Phase 3 exit criterion (from the roadmap):** all tests pass, and the engine can be driven by REST in paper mode. Then start 4 weeks of daily paper trading through the API before Phase 4 (the desktop interface).
