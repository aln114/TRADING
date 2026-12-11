"""MarketFeed: polls a price source, caches the latest Quote per instrument, and
passes each tick of an open position to OrderManager.on_tick (stops, trailing).

The cache is what PaperBroker fills against and what the freshness check reads.
A source failure keeps the old quotes (they age and become stale, which blocks
new entries) and is reported in status().
"""
import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from scalper.instruments import InstrumentMaster, InstrumentNotFound, atm_strike
from scalper.models import OptionType, Quote


class QuoteSource(Protocol):
    async def spot(self) -> Quote: ...
    async def quotes(self, ids: list[int]) -> dict[int, Quote]: ...


class MarketFeed:
    def __init__(self, source: QuoteSource, master: InstrumentMaster, clock: Callable[[], datetime],
                 strikes_around: int = 5, interval_s: float = 1.0, name: str = "FEED") -> None:
        self._source = source
        self._master = master
        self._clock = clock
        self._around = strikes_around
        self._interval = interval_s
        self.name = name
        self._cache: dict[int, Quote] = {}
        self._spot: Quote | None = None
        self._om = None
        self._task: asyncio.Task | None = None
        self._last_update: datetime | None = None
        self._last_error: str | None = None

    def attach(self, order_manager) -> None:
        self._om = order_manager

    def quotes(self, instrument_id: int) -> Quote:
        """Latest cached quote; KeyError if never seen (treated as stale by the engine)."""
        return self._cache[instrument_id]

    def _expiry(self):
        return self._master.nearest_expiry(self._clock().date())

    def _watch_ids(self) -> list[int]:
        ids: list[int] = []
        if self._spot is not None:
            exp = self._expiry()
            for off in range(-self._around, self._around + 1):
                for ot in (OptionType.CE, OptionType.PE):
                    try:
                        ids.append(self._master.pick(exp, self._spot.ltp, ot, off).instrument_id)
                    except InstrumentNotFound:
                        pass
        if self._om is not None:
            today = self._clock().date()
            ids.extend(t.instrument.instrument_id for t in self._om.open_trades()
                       if t.instrument.expiry >= today)
        return list(dict.fromkeys(ids))

    async def refresh(self) -> None:
        try:
            self._spot = await self._source.spot()
            fresh = await self._source.quotes(self._watch_ids())
        except Exception as e:  # keep running; old quotes go stale and block entries
            self._last_error = type(e).__name__
            return
        self._cache.update(fresh)
        self._last_update = self._clock()
        self._last_error = None
        if self._om is not None:
            open_ids = {t.instrument.instrument_id for t in self._om.open_trades()}
            for iid in open_ids:
                if iid in fresh:
                    try:
                        await self._om.on_tick(fresh[iid])
                    except Exception as e:  # one failed stop must not stop the feed
                        self._last_error = type(e).__name__

    async def _run(self) -> None:
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._last_error = type(e).__name__
            await asyncio.sleep(self._interval)

    async def start(self) -> None:
        if self._task is None:
            await self.refresh()
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _age(self, q: Quote) -> str:
        return str(round((self._clock() - q.ts).total_seconds(), 1))

    def _leg(self, ot: OptionType, offset: int) -> dict | None:
        if self._spot is None:
            return None
        try:
            ins = self._master.pick(self._expiry(), self._spot.ltp, ot, offset)
        except InstrumentNotFound:
            return None
        q = self._cache.get(ins.instrument_id)
        return {"instrument_id": ins.instrument_id, "symbol": ins.symbol, "strike": ins.strike,
                "lot_size": ins.lot_size, "ltp": str(q.ltp) if q else None,
                "age_s": self._age(q) if q else None}

    def snapshot(self, offset: int = 0) -> dict:
        ltps = {}
        if self._om is not None:
            for t in self._om.open_trades():
                q = self._cache.get(t.instrument.instrument_id)
                if q:
                    ltps[t.instrument.instrument_id] = str(q.ltp)
        spot = self._spot.ltp if self._spot else None
        try:
            expiry = self._expiry().isoformat()
        except InstrumentNotFound:
            expiry = None
        return {
            "source": self.name,
            "spot": str(spot) if spot is not None else None,
            "spot_age_s": self._age(self._spot) if self._spot else None,
            "atm": atm_strike(spot) if spot is not None else None,
            "expiry": expiry,
            "offset": offset,
            "ce": self._leg(OptionType.CE, offset),
            "pe": self._leg(OptionType.PE, offset),
            "position_ltp": ltps,
            "now": self._clock().isoformat(),
        }

    def status(self) -> dict:
        return {"source": self.name,
                "running": self._task is not None and not self._task.done(),
                "last_update": self._last_update.isoformat() if self._last_update else None,
                "last_error": self._last_error}


class XtsQuoteSource:
    """Read-only XTS prices: NIFTY index spot plus batched option quotes."""

    def __init__(self, client) -> None:
        self._client = client

    async def spot(self) -> Quote:
        from scalper.broker.xts import NIFTY_INDEX_ID, SEGMENT_NSECM
        return await self._client.get_quote(NIFTY_INDEX_ID, SEGMENT_NSECM)

    async def quotes(self, ids: list[int]) -> dict[int, Quote]:
        return await self._client.get_quotes(ids) if ids else {}


