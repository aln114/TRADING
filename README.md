# Scalper: NIFTY options paper-trading engine (Phases 1–3)

A trading engine that runs on your own PC. It reads real NIFTY prices from your XTS broker, or simulated prices in demo mode, and **paper-trades** NIFTY options: every order is simulated and no real money is used. It handles stop-loss, trailing stop-loss, half exits, square-off, a daily loss lock and a "stop trading today" kill switch. Every event is written to an audit log, so open positions survive a restart.

> **Paper mode only.** This version has no way to send a real order. `XtsClient.place_order` raises `LiveTradingDisabled`. Live trading is Phase 5 and needs its own plan, after 4 weeks of paper trading with zero mismatches.

## What runs where

| Piece | Command | Address |
|---|---|---|
| Engine (API, order manager, audit log) | `python -m scalper ...` | `http://127.0.0.1:8765` (token required) |
| Web dashboard | `python -m webui` | `http://127.0.0.1:8780` |

Both listen on `127.0.0.1` only, so nothing on your network can reach them. The engine makes a new secret token each time it starts. Every API call except `/health` must send that token. The dashboard gets the token from the link the engine prints.

## One-time setup

Open PowerShell in this folder (`5-code`):

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install fastapi uvicorn httpx pydantic keyring pytest pytest-asyncio
```

For real prices, you also need broker API access (see "Broker access" below). Save your keys once with:

```powershell
python -m scalper.credentials
```

It asks for your 4 keys with hidden input and stores them in the Windows Credential Manager. They are never written to a file, a log or git. Don't paste them into any chat.

## Start the engine

**Demo (simulated prices, no broker needed):** good for learning the screens at any time of day.

```powershell
powershell -ExecutionPolicy Bypass -File .\start-demo.ps1
```

**Paper trading with real prices (needs broker access):**

```powershell
powershell -ExecutionPolicy Bypass -File .\start-paper.ps1 -XtsUrl https://<your-broker-xts-host>
```

Each script opens the dashboard service in a second window and runs the engine in the current one. The engine prints something like:

```
Engine: http://127.0.0.1:8765  mode=PAPER  prices=DEMO  audit=C:\Users\<you>\AppData\Local\scalper\demo-audit.db
Engine token (shown once): 3vX...
Web UI (start it with: python -m webui): http://127.0.0.1:8780/#token=3vX...
```

Ctrl+click the **Web UI** link. The dashboard keeps the token for that browser tab only. Press Ctrl+C in the engine window to stop it.

To start the two pieces by hand instead, use two PowerShell windows with `.venv` active:

```powershell
python -m scalper --demo                       # or: python -m scalper --xts-url https://...
```
```powershell
python -m webui
```

Useful engine options: `--port 8765`, `--max-daily-loss 1000`, `--max-lots 1` (per trade), `--max-open-lots` (default: same as `--max-lots`), `--poll 1.0`, `--db <path>`.

The audit databases live in `%LOCALAPPDATA%\scalper\` (`paper-audit.db` and `demo-audit.db`), not in this OneDrive folder, because SQLite files in a cloud-synced folder can get locked or corrupted.

**Risk rules the engine enforces (not just the screen):**
- Entries only 09:15–15:30 IST, Monday to Friday.
- At most `--max-lots` per trade and `--max-open-lots` open at once.
- **Loss cap:** an entry is refused (`LossCapExceeded`) if its stop-loss, plus the stops of positions already open, could take today's loss past `--max-daily-loss`. Example: 1 lot of 65 with a 15-point stop risks ₹975, which is allowed under ₹1000; a 16-point stop (₹1040) is refused. A price that gaps through the stop can still lose more than the stop; the daily lock then blocks further entries.
- After the daily loss is reached, or after **Stop trading today**, entries stay blocked for the rest of the day, even across a restart.
- Prices older than 3 seconds block new entries. Exits are always allowed, and the age of the price an exit filled at is recorded in the audit log and shown on screen.
- A position whose expiry has passed is settled automatically and logged as `EXPIRED`.

In demo mode outside market hours, the engine replays a simulated session clock so you can still practise. It says so when it starts, and the dashboard shows "Demo (simulated)".

## Drive it with curl (no dashboard)

Replace `TOKEN` with the token the engine printed:

```powershell
curl.exe http://127.0.0.1:8765/health
curl.exe -H "X-Engine-Token: TOKEN" http://127.0.0.1:8765/market
curl.exe -X POST -H "X-Engine-Token: TOKEN" -H "Content-Type: application/json" -d '{\"client_order_id\":\"t1\",\"option_type\":\"CE\",\"offset\":0,\"lots\":1,\"sl_points\":\"15\",\"spot\":\"25000\"}' http://127.0.0.1:8765/orders/enter
curl.exe -H "X-Engine-Token: TOKEN" http://127.0.0.1:8765/positions
curl.exe -X POST -H "X-Engine-Token: TOKEN" http://127.0.0.1:8765/orders/square-off-all
curl.exe -H "X-Engine-Token: TOKEN" http://127.0.0.1:8765/pnl
```

Send prices as strings (`"15"`, not `15.5`). The API refuses JSON decimals so no float ever touches a price.

| Endpoint | What it does |
|---|---|
| `GET /health` | `{"status":"ok","mode":"PAPER"}` (no token needed) |
| `POST /orders/enter` | Buy a CE/PE. `offset`: +1 = 1 strike in the money, 0 = ATM, −1 = 1 out of the money |
| `POST /orders/{trade_id}/exit` | Body `{"fraction":"1"}` for a full exit, `"0.5"` for half |
| `POST /orders/square-off-all` | Close every open position |
| `POST /kill` | Close everything **and** block new entries for the rest of the day |
| `GET /positions`, `/trades`, `/pnl`, `/status`, `/market` | Read state |

Errors come back as `{"error": "<Name>"}`: 409 for `MarketClosed`, `DailyLossLocked`, `TooManyLots`, `LossCapExceeded` and `StaleQuote`; 502 for `BrokerError`; 404 for an unknown trade.

## Run the tests

```powershell
.\.venv\Scripts\Activate.ps1
pytest -v
```

Expected: **86 passed**, made up of the plan's 44 tests plus 42 extra ones. The extra tests are in the files named `test_extra_*.py`; they cover concurrent double-clicks, the loss lock surviving a restart, the kill switch, the loss cap, the price feed surviving errors, future-dated and zero prices, audit write failures, expired positions, the dashboard's security, and every route needing the token. The tests use a fake clock, an in-memory keyring and a fake broker. They never touch the network or your real Windows credentials.

## Daily paper-trading routine (4 weeks)

1. **Before 09:15 IST:** start the engine with real prices (`start-paper.ps1`) and open the dashboard link. Check that the top strip says *Broker (live)* and that NIFTY is moving.
2. **During the session:** trade only through the dashboard or the API. Keep 1 lot. Watch for:
   - stops that fire on a price gap: the exit should be at the next price, not at the stop;
   - "Prices haven't updated" warnings: entries pause, but exits must still work;
   - the daily loss lock: after −₹1000 (or your `--max-daily-loss`), entries stop until tomorrow.
3. **15:30 IST:** square off anything still open, then stop the engine with Ctrl+C.
4. **Each evening:** compare what you expected with the audit log. Every event is a row in `%LOCALAPPDATA%\scalper\paper-audit.db`:

   ```powershell
   python -c "import os; from scalper.audit import AuditLog; [print(e) for e in AuditLog(os.path.expandvars(r'%LOCALAPPDATA%\scalper\paper-audit.db')).events_with_ts()]"
   ```

   Check each ENTRY, SL_SET, EXIT, REJECTED and LOCKED row. Do the fill prices, stops and P&L match what you saw? An EXIT with a `quote_age_s` above 3 filled at an old price; note it. Write down every mismatch, turn it into a failing test, and then fix it.
5. **Restart test (once a week):** with a position open, close the engine window, start it again, and confirm it prints `Restored 1 open position(s)` with the same stop.

Go on to Phase 4 or 5 only after **4 weeks with zero mismatches**. Live trading (Phase 5) needs a separate plan.

## Broker access (needed for real prices)

- Ask your XTS broker for **Interactive** and **Market Data** API keys.
- **Whitelist your static public IP** with the broker. API calls from other IPs are refused.
- Check the endpoint details marked `TODO(verify with broker docs)` in `scalper/broker/xts.py`: the market-data URL prefix, the login `source` value, the NIFTY index id (26000), the quote format, the `LastUpdateTime` epoch, the quote batch size and rate limit, and whether your broker needs an OAuth login.
- Then run the read-only price check: `python scripts/live_prices.py --url https://<your-broker-xts-host>`. During market hours it should print a line every second with changing CE/PE prices.

## Project layout

```
scalper/
  config.py          Settings (PAPER by default, risk limits)
  models.py          Instrument, Quote, Order...
  instruments.py     instrument master + strike picker (ATM/ITM/OTM)
  credentials.py     Windows Credential Manager store (python -m scalper.credentials)
  audit.py           append-only SQLite event log (refuses secret-looking fields)
  timeutil.py        IST time zone and clock
  feed.py            price polling; passes each tick to open positions
  demo.py            simulated market for --demo
  broker/            BrokerClient protocol, read-only XtsClient, PaperBroker
  engine/            stops.py (SL/TSL maths), risk.py (hours/lots/loss lock), order_manager.py
  api/               FastAPI app (token, CORS) and schemas
webui/               dashboard service (static page + safe proxy)
scripts/live_prices.py
tests/
```
