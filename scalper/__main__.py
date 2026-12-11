"""Start the engine:  python -m scalper --port 8765 [--demo | --xts-url URL]

* Listens on 127.0.0.1 only. A fresh secret token is generated at every start
  (or taken from SCALPER_ENGINE_TOKEN when a launcher passes one) and printed once.
* PAPER mode only: orders are simulated by PaperBroker; there is no live order path.
* --demo uses simulated prices (no broker needed). Without --demo it reads real
  prices from your XTS broker using the keys saved with `python -m scalper.credentials`.
* Every event goes to an SQLite audit log; open positions are restored on restart.
"""
import argparse
import asyncio
import os
import secrets
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

import uvicorn

from scalper.api.app import create_app
from scalper.audit import AuditLog
from scalper.broker.paper import PaperBroker
from scalper.config import Mode, Settings
from scalper.engine.order_manager import OrderManager
from scalper.engine.risk import RiskGuard
from scalper.feed import MarketFeed
from scalper.instruments import InstrumentMaster
from scalper.timeutil import ist_now

HOST = "127.0.0.1"  # never 0.0.0.0
# SQLite must not live in a cloud-synced folder (OneDrive locks/corrupts WAL files).
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "scalper"


def _positive_decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite number above 0")
    return value


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m scalper", description="NIFTY scalping engine (PAPER mode)")
    p.add_argument("--port", type=int, default=8765)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", action="store_true", help="simulated prices, no broker needed")
    src.add_argument("--xts-url", help="your broker's XTS base URL (real prices, paper fills)")
    p.add_argument("--db", type=Path, help="audit DB path (default data/paper-audit.db or data/demo-audit.db)")
    p.add_argument("--poll", type=float, default=1.0, help="seconds between price refreshes")
    p.add_argument("--demo-lot-size", type=_positive_int, default=65, help="lot size used by the DEMO instrument master")
    p.add_argument("--max-daily-loss", type=_positive_decimal, default=Decimal("1000"))
    p.add_argument("--max-lots", type=_positive_int, default=1, help="max lots per trade")
    p.add_argument("--max-open-lots", type=_positive_int, default=None,
                   help="max lots open at once (default: same as --max-lots)")
    p.add_argument("--ui-port", type=int, default=8780, help="only used to print the web UI link")
    return p.parse_args(argv)


async def build(args: argparse.Namespace, token: str):
    settings = Settings(engine_token=token, mode=Mode.PAPER, max_daily_loss=args.max_daily_loss,
                        max_lots_per_trade=args.max_lots, max_open_lots=args.max_open_lots,
                        enforce_stop_risk_cap=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if args.demo:
        from scalper.demo import DemoClock, DemoMarket, demo_instruments
        clock = DemoClock()
        start_spot = Decimal("25000")
        instruments = demo_instruments(clock().date(), start_spot, lot_size=args.demo_lot_size)
        source, name, closer = DemoMarket(clock, instruments, start_spot), "DEMO", None
        if clock.simulated:
            print("DEMO: market is closed now, so the demo replays a simulated session clock.")
    else:
        from scalper.broker.xts import XtsClient
        from scalper.credentials import CredentialStore
        from scalper.feed import XtsQuoteSource
        creds = CredentialStore().load()
        if creds is None:
            raise SystemExit("No broker credentials saved. Run:  python -m scalper.credentials")
        clock = ist_now
        client = XtsClient(args.xts_url, creds)
        await client.login()
        instruments = await client.get_instruments()
        source, name, closer = XtsQuoteSource(client), "XTS", client.aclose
    master = InstrumentMaster(instruments)
    if not len(master):
        raise SystemExit("Instrument master is empty; cannot trade.")
    feed = MarketFeed(source, master, clock, interval_s=args.poll, name=name)
    db = args.db or DATA_DIR / ("demo-audit.db" if args.demo else "paper-audit.db")
    audit = AuditLog(db, clock=clock)
    om = OrderManager.restore(
        broker=PaperBroker(feed.quotes, slippage_ticks=settings.slippage_ticks),
        master=master, risk=RiskGuard(settings, clock), audit=audit,
        quotes=feed.quotes, clock=clock, settings=settings)
    feed.attach(om)
    return settings, om, feed, audit, db, closer


async def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    token = os.environ.pop("SCALPER_ENGINE_TOKEN", None) or secrets.token_urlsafe(32)
    settings, om, feed, audit, db, closer = await build(args, token)
    app = create_app(settings, engine=om, market=feed)
    restored = len(om.open_trades())
    print(f"Engine: http://{HOST}:{args.port}  mode=PAPER  prices={feed.name}  audit={db}")
    if restored:
        print(f"Restored {restored} open position(s) from the audit log.")
    print(f"Engine token (shown once): {token}")
    print(f"Web UI (start it with: python -m webui): http://127.0.0.1:{args.ui_port}/#token={token}")
    sys.stdout.flush()
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=args.port, log_level="warning",
                                           access_log=False))
    try:
        await server.serve()
    finally:
        audit.close()
        if closer:
            await closer()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
