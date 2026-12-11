"""Print live NIFTY spot, ATM strike and ATM CE/PE prices every second (read-only).

Usage (from the 5-code folder, venv active):
    python -m scalper.credentials                      # once: saves keys to Windows Credential Manager
    python scripts/live_prices.py --url https://<your-broker-xts-host>

Stop with Ctrl+C. Outside market hours the prices stay frozen; that is expected.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scalper.broker.base import BrokerError  # noqa: E402
from scalper.broker.xts import NIFTY_INDEX_ID, SEGMENT_NSECM, XtsClient  # noqa: E402
from scalper.credentials import CredentialStore  # noqa: E402
from scalper.instruments import InstrumentMaster, InstrumentNotFound, atm_strike  # noqa: E402
from scalper.models import OptionType  # noqa: E402
from scalper.timeutil import ist_now  # noqa: E402


async def main(url: str | None = None) -> None:
    if url is None:
        p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument("--url", required=True, help="your broker's XTS base URL, e.g. https://xts.example.com")
        url = p.parse_args().url
    creds = CredentialStore().load()
    if creds is None:
        raise SystemExit("No broker credentials saved. Run:  python -m scalper.credentials")
    client = XtsClient(url, creds)
    try:
        await client.login()
        master = InstrumentMaster(await client.get_instruments())
        if not len(master):
            raise SystemExit("Instrument master returned no NIFTY options.")
        expiry = master.nearest_expiry(ist_now().date())
        print(f"Logged in. {len(master)} NIFTY options loaded. Expiry {expiry}. Ctrl+C to stop.")
        while True:
            try:
                spot = (await client.get_quote(NIFTY_INDEX_ID, SEGMENT_NSECM)).ltp
                ce = master.pick(expiry, spot, OptionType.CE, 0)
                pe = master.pick(expiry, spot, OptionType.PE, 0)
                ce_q, pe_q = await client.get_quote(ce.instrument_id), await client.get_quote(pe.instrument_id)
                print(f"{ist_now():%H:%M:%S}  NIFTY {spot}  ATM {atm_strike(spot)}  "
                      f"CE {ce_q.ltp}  PE {pe_q.ltp}", flush=True)
            except (BrokerError, InstrumentNotFound) as e:
                print(f"{ist_now():%H:%M:%S}  error: {e}", flush=True)
            await asyncio.sleep(1)
    except BrokerError as e:
        raise SystemExit(f"Broker error: {e}") from None
    finally:
        await client.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
