"""OrderManager: entries, stop-loss, trailing stop, partial exits, square-off,
idempotency and crash recovery. Paper or live broker behind the same protocol.

Every state change is written to the audit log BEFORE memory changes, so memory
always equals what restore() would rebuild from the log after a crash.
"""
import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

from scalper.audit import AuditLog
from scalper.broker.base import BrokerClient, BrokerError
from scalper.config import Settings
from scalper.engine.risk import DailyLossLocked, RiskBlocked, RiskGuard
from scalper.engine.stops import TICK, initial_sl, sl_hit, trail_sl
from scalper.instruments import InstrumentMaster
from scalper.models import Instrument, OptionType, OrderRequest, OrderStatus, Quote, Side

ZERO = Decimal("0")
ONE = Decimal("1")
FUTURE_TOLERANCE = timedelta(seconds=1)


class StaleQuote(Exception):
    """No fresh price for the instrument: new entries are refused (exits are not)."""


@dataclass
class Trade:
    trade_id: str
    instrument: Instrument
    lots: int
    entry: Decimal
    base_sl: Decimal
    sl: Decimal
    open: bool
    exit: Decimal | None
    client_order_id: str = ""
    realized: Decimal = ZERO
    exit_reason: str | None = None
    exit_quote_age_s: Decimal | None = None  # age of the price the last exit filled at


class OrderManager:
    def __init__(self, broker: BrokerClient, master: InstrumentMaster, risk: RiskGuard,
                 audit: AuditLog, quotes: Callable[[int], Quote],
                 clock: Callable[[], datetime], settings: Settings) -> None:
        self._broker = broker
        self._master = master
        self._risk = risk
        self._audit = audit
        self._quotes = quotes
        self._clock = clock
        self._settings = settings
        self._trades: dict[str, Trade] = {}
        self._by_client: dict[str, str] = {}
        self._pnl_by_day: dict[date, Decimal] = {}
        self._lock_audited = False
        self._mutex = asyncio.Lock()  # serialises enter/exit/tick: no double fills

    # ---- queries ---------------------------------------------------------
    def open_trades(self) -> list[Trade]:
        return [t for t in self._trades.values() if t.open]

    def trades(self) -> list[Trade]:
        return list(self._trades.values())

    def realized_pnl(self) -> Decimal:
        return self._pnl_by_day.get(self._today(), ZERO)

    @property
    def risk(self) -> RiskGuard:
        return self._risk

    # ---- helpers ---------------------------------------------------------
    def _today(self) -> date:
        return self._clock().date()

    def _fresh_quote(self, instrument_id: int) -> Quote:
        try:
            q = self._quotes(instrument_id)
        except (KeyError, LookupError):
            raise StaleQuote(f"no price for instrument {instrument_id}") from None
        now = self._clock()
        if q.ltp <= 0:
            raise StaleQuote("instrument has not traded yet")
        if q.ts > now + FUTURE_TOLERANCE:
            raise StaleQuote("price timestamp is in the future; clock or feed is wrong")
        if now - q.ts > timedelta(seconds=self._settings.quote_max_age_s):
            raise StaleQuote(f"last price is older than {self._settings.quote_max_age_s}s")
        return q

    def _quote_age(self, instrument_id: int) -> Decimal | None:
        try:
            q = self._quotes(instrument_id)
        except (KeyError, LookupError):
            return None
        if q.ts is None:
            return None
        return Decimal(max(0, (self._clock() - q.ts) // timedelta(seconds=1)))

    def _at_risk(self) -> Decimal:
        """Rupees the open positions can still lose if every stop fills at its stop."""
        return sum((max(ZERO, t.entry - t.sl) * t.lots * t.instrument.lot_size
                    for t in self._trades.values() if t.open), ZERO)

    def _sync_lock(self) -> None:
        self._risk.update_pnl(self.realized_pnl())
        if self._risk.locked and not self._lock_audited:
            self._audit.append("LOCKED", {"reason": self._risk.lock_reason or "locked",
                                          "day": self._today()})
            self._lock_audited = True

    def _reject(self, client_order_id: str, reason: str) -> None:
        self._audit.append("REJECTED", {"client_order_id": client_order_id, "reason": reason})

    # ---- entry -----------------------------------------------------------
    async def enter(self, client_order_id: str, option_type: OptionType, offset: int, lots: int,
                    sl_points: Decimal, spot: Decimal) -> Trade:
        if not client_order_id:
            raise ValueError("client_order_id is required")
        if not isinstance(sl_points, Decimal) or not sl_points.is_finite() or sl_points <= 0:
            raise ValueError("sl_points must be a positive Decimal")
        async with self._mutex:
            # 1. Idempotency: a repeated click returns the trade it already made.
            existing = self._by_client.get(client_order_id)
            if existing is not None:
                return self._trades[existing]
            # 2. Instrument lookup (pure; needed to know which price must be fresh).
            ins = self._master.pick(self._master.nearest_expiry(self._today()), spot, option_type, offset)
            try:
                # 3. Price freshness, 4. risk rules: both before any broker call.
                q = self._fresh_quote(ins.instrument_id)
                new_risk = (q.ltp - initial_sl(q.ltp, sl_points)) * lots * ins.lot_size
                open_lots = sum(t.lots for t in self._trades.values() if t.open)
                self._sync_lock()
                self._risk.check_entry(lots, self.realized_pnl(), open_lots=open_lots,
                                       at_risk=self._at_risk() + new_risk)
            except DailyLossLocked as e:
                self._sync_lock()
                self._reject(client_order_id, type(e).__name__)
                raise
            except (StaleQuote, RiskBlocked) as e:
                self._reject(client_order_id, type(e).__name__)
                raise
            # 5. Place the order.
            req = OrderRequest(client_order_id, ins.instrument_id, Side.BUY, lots * ins.lot_size)
            try:
                order = await self._broker.place_order(req)
            except BrokerError as e:
                self._reject(client_order_id, f"broker error: {type(e).__name__}")
                raise
            if order.status is not OrderStatus.FILLED or order.fill_price is None:
                self._reject(client_order_id, order.reason or order.status.value)
                raise BrokerError(f"order {order.status.value}: {order.reason or 'no reason given'}")
            # 6. Log the trade (with its stop) first, then remember it.
            entry = order.fill_price
            sl = initial_sl(entry, sl_points)
            trade = Trade(uuid.uuid4().hex[:16], ins, lots, entry, sl, sl, True, None,
                          client_order_id=client_order_id)
            self._audit.append("ENTRY", {
                "trade_id": trade.trade_id, "client_order_id": client_order_id,
                "order_id": order.order_id, "instrument_id": ins.instrument_id,
                "symbol": ins.symbol, "strike": ins.strike, "option_type": ins.option_type.value,
                "expiry": ins.expiry, "lot_size": ins.lot_size, "lots": lots, "entry": entry,
                "base_sl": sl, "sl": sl, "day": self._today()})
            self._trades[trade.trade_id] = trade
            self._by_client[client_order_id] = trade.trade_id
            self._audit.append("SL_SET", {"trade_id": trade.trade_id, "base_sl": sl, "sl": sl})
            return trade

    # ---- exits -----------------------------------------------------------
    async def exit(self, trade_id: str, fraction: Decimal = ONE) -> Trade:
        async with self._mutex:
            return await self._exit(trade_id, fraction, "MANUAL")

    def _record_exit(self, trade: Trade, exit_lots: int, price: Decimal, reason: str,
                     order_id: str | None, age: Decimal | None, day: date) -> Trade:
        pnl = (price - trade.entry) * exit_lots * trade.instrument.lot_size
        remaining = trade.lots - exit_lots
        self._audit.append("EXIT", {
            "trade_id": trade.trade_id, "order_id": order_id, "lots": exit_lots,
            "remaining_lots": remaining, "price": price, "pnl": pnl, "reason": reason,
            "quote_age_s": age, "day": day})
        # Only after the log has it does memory change.
        trade.lots = remaining
        trade.realized += pnl
        trade.exit_quote_age_s = age
        if remaining == 0:
            trade.open, trade.exit, trade.exit_reason = False, price, reason
        self._pnl_by_day[day] = self._pnl_by_day.get(day, ZERO) + pnl
        self._sync_lock()
        return trade

    def _settle_expired(self, trade: Trade) -> Trade:
        """Paper settlement for a position whose expiry has passed: at the last known
        price if any, else one tick (worthless), booked on the expiry day."""
        try:
            price = max(TICK, self._quotes(trade.instrument.instrument_id).ltp)
        except (KeyError, LookupError):
            price = TICK
        return self._record_exit(trade, trade.lots, price, "EXPIRED", None, None, trade.instrument.expiry)

    async def _exit(self, trade_id: str, fraction: Decimal, reason: str) -> Trade:
        trade = self._trades.get(trade_id)
        if trade is None:
            raise KeyError(trade_id)
        if not trade.open:
            return trade
        if not isinstance(fraction, Decimal) or not (ZERO < fraction <= ONE):
            raise ValueError("fraction must be a Decimal in (0, 1]")
        exit_lots = int((trade.lots * fraction).to_integral_value(rounding=ROUND_DOWN))
        if exit_lots < 1:
            raise ValueError(f"cannot exit {fraction} of {trade.lots} lot(s)")
        if trade.instrument.expiry < self._today():
            return self._settle_expired(trade)
        # Exits skip the freshness and risk checks: getting out is always allowed.
        # The price's age is recorded so stale fills are visible in the paper record.
        age = self._quote_age(trade.instrument.instrument_id)
        req = OrderRequest(f"exit-{trade_id}-{uuid.uuid4().hex[:8]}", trade.instrument.instrument_id,
                           Side.SELL, exit_lots * trade.instrument.lot_size)
        order = await self._broker.place_order(req)
        if order.status is not OrderStatus.FILLED or order.fill_price is None:
            self._audit.append("REJECTED", {"trade_id": trade_id, "reason": order.reason or order.status.value})
            raise BrokerError(f"exit {order.status.value}: {order.reason or 'no reason given'}")
        return self._record_exit(trade, exit_lots, order.fill_price, reason, order.order_id, age, self._today())

    async def square_off_all(self) -> list[Trade]:
        async with self._mutex:
            closed, failures = [], 0
            for t in [t for t in self._trades.values() if t.open]:
                try:
                    closed.append(await self._exit(t.trade_id, ONE, "SQUARE_OFF"))
                except BrokerError:
                    failures += 1  # keep closing the others
            if failures:
                raise BrokerError(f"{failures} position(s) could not be squared off")
            return closed

    async def kill(self) -> list[Trade]:
        """Kill switch: lock new entries for the day, then square off everything."""
        self._risk.lock("kill switch")
        self._sync_lock()
        return await self.square_off_all()

    # ---- ticks -----------------------------------------------------------
    async def on_tick(self, quote: Quote) -> None:
        if quote.ltp <= 0:
            return  # untraded: not a price
        async with self._mutex:
            first_error: Exception | None = None
            for t in [t for t in self._trades.values()
                      if t.open and t.instrument.instrument_id == quote.instrument_id]:
                try:
                    if sl_hit(quote.ltp, t.sl):
                        # A gap through the stop fills at the market, not at the stop price.
                        await self._exit(t.trade_id, ONE, "SL")
                        continue
                    new_sl = trail_sl(t.base_sl, t.sl, t.entry, quote.ltp, self._settings.tsl_step)
                    if new_sl != t.sl:
                        self._audit.append("SL_SET", {"trade_id": t.trade_id, "base_sl": t.base_sl,
                                                      "sl": new_sl})
                        t.sl = new_sl
                except Exception as e:  # one failure must not skip the other positions
                    first_error = first_error or e
            if first_error is not None:
                raise first_error

    # ---- recovery --------------------------------------------------------
    @classmethod
    def restore(cls, broker: BrokerClient, master: InstrumentMaster, risk: RiskGuard,
                audit: AuditLog, quotes: Callable[[int], Quote],
                clock: Callable[[], datetime], settings: Settings) -> "OrderManager":
        """Rebuild trades, stops, today's P&L and the loss lock by replaying the audit log.
        Positions whose expiry has passed are settled (paper) and logged as EXPIRED."""
        om = cls(broker, master, risk, audit, quotes, clock, settings)
        today = om._today()
        for _id, etype, d in audit.events():
            if etype == "ENTRY":
                ins = Instrument(int(d["instrument_id"]), d["symbol"], int(d["strike"]),
                                 OptionType(d["option_type"]), date.fromisoformat(d["expiry"]),
                                 int(d["lot_size"]))
                entry = Decimal(d["entry"])
                base_sl = Decimal(d.get("base_sl", d["entry"]))
                sl = Decimal(d.get("sl", d["entry"]))
                t = Trade(d["trade_id"], ins, int(d["lots"]), entry, base_sl, sl, True, None,
                          client_order_id=d["client_order_id"])
                om._trades[t.trade_id] = t
                om._by_client[t.client_order_id] = t.trade_id
            elif etype == "SL_SET" and d["trade_id"] in om._trades:
                t = om._trades[d["trade_id"]]
                t.base_sl, t.sl = Decimal(d["base_sl"]), Decimal(d["sl"])
            elif etype == "EXIT" and d["trade_id"] in om._trades:
                t = om._trades[d["trade_id"]]
                pnl = Decimal(d["pnl"])
                t.lots = int(d["remaining_lots"])
                t.realized += pnl
                if t.lots == 0:
                    t.open, t.exit, t.exit_reason = False, Decimal(d["price"]), d.get("reason")
                day = date.fromisoformat(d["day"])
                om._pnl_by_day[day] = om._pnl_by_day.get(day, ZERO) + pnl
            elif etype == "LOCKED" and date.fromisoformat(d["day"]) == today:
                risk.lock(d.get("reason", "locked"))
                om._lock_audited = True
        for t in [t for t in om._trades.values() if t.open and t.instrument.expiry < today]:
            om._settle_expired(t)
        om._sync_lock()
        return om
