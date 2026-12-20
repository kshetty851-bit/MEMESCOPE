"""`/labs/graduation` — read-only. No POST/PUT/PATCH/DELETE.

With the flag off every route answers `running: false` without touching the
database: "the lab is not running" and "the lab ran and found nothing" are
different facts and must not render identically.

The page this feeds is a **status board, not a strategy**. It reports what the
recorder has seen; it ranks nothing and recommends nothing.
"""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from math import sqrt
from statistics import fmean, pstdev
from typing import Annotated, Any, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.session import get_db
from app.labs.graduation import config, dip_buy, live_spec, moneyblock
from app.labs.graduation.models import (
    GradCheckpoint,
    GradCurveSample,
    GradMigration,
    GradOperator,
    GradPaperPosition,
    GradPaperRestatement,
    GradPostgradSample,
    GradToken,
    GradRugVerdict,
    GradTradeFlow,
)
from app.labs.graduation.paper import PaperBook, costs, net_return, positions
from app.labs.graduation.tournament import ARMS

router = APIRouter(prefix="/labs/graduation", tags=["graduation-lab"])

logger = get_logger(__name__)


class Funnel(BaseModel):
    """How many tokens reached each stage. Strictly decreasing by definition."""

    seen: int = 0
    crossed_70: int = 0
    crossed_80: int = 0
    crossed_90: int = 0
    crossed_95: int = 0
    graduated: int = 0


class Signals(BaseModel):
    """Graduation is reported by two INDEPENDENT sources and either can arrive
    alone. Showing only one would undercount, so the split is published."""

    both: int = 0
    feed_only: int = 0
    chain_only: int = 0


class Recent(BaseModel):
    mint: str
    symbol: str | None = None
    max_progress_pct: Decimal | None = None
    tracked: bool = False
    migrated: bool = False
    sample_count: int = 0


class PaperPosition(BaseModel):
    """One trade. The mint is published in FULL, not shortened: a truncated
    address cannot be pasted into an explorer, and an unverifiable number on a
    P&L page is worth less than no number."""

    mint: str
    symbol: str | None = None
    name: str | None = None
    opened_at: datetime
    notional_usd: Decimal
    open_fill: Decimal
    last_quote: Decimal | None = None
    peak_quote: Decimal
    closed_at: datetime | None = None
    close_reason: str | None = None
    #: Realised for a closed position; marked-to-market for an open one.
    pnl_usd: Decimal | None = None
    #: Likewise — so an open position shows a return, not a dash.
    net_return: Decimal | None = None
    #: The recorded price series for this mint crossed pools, so the trade is
    #: shown but counts for nothing. See `paper.switched_mints`.
    voided: bool = False
    #: What the fill was priced against. Published so a trade can be AUDITED
    #: rather than trusted: the pool's total value at each leg and the exact
    #: constant-product move the order caused against it. A reader can take
    #: the mint to DexScreener and check the pool was that deep.
    liq_open_usd: Decimal | None = None
    liq_close_usd: Decimal | None = None
    impact_open: Decimal | None = None
    impact_close: Decimal | None = None
    #: Why the trade counts for nothing, when it does not: `not_graduation_pool`
    #: for a token that never graduated from pump.fun.
    excluded: str | None = None
    #: What this trade made or lost for the wallet SIZE the reader picked, and
    #: whether that wallet could pay for it at all. Both null unless the
    #: request asked for a size: the book itself always trades $100.
    size_pnl_usd: Decimal | None = None
    size_funded: bool | None = None
    #: A restated trade: what the restatement did, and what the row said before.
    restated: str | None = None
    was_pnl_usd: Decimal | None = None
    was_net_return: Decimal | None = None


class PaperBookOut(BaseModel):
    """The forward book. Rules frozen in advance; nothing here is tunable."""

    running: bool = False
    #: Which tournament arm this panel renders, e.g. `E05_hold_5m`.
    book: str = "E05_hold_5m"
    filter_description: str = ""
    starting_usd: Decimal = Decimal(0)
    equity_usd: Decimal = Decimal(0)
    realised_usd: Decimal = Decimal(0)
    unrealised_usd: Decimal = Decimal(0)
    pnl_usd: Decimal = Decimal(0)
    return_pct: Decimal = Decimal(0)
    open_positions: int = 0
    closed_positions: int = 0
    wins: int = 0
    #: Closed trades excluded from every figure above because their price
    #: series crossed pools. Published rather than silently dropped.
    voided: int = 0
    max_slots: int = 0
    notional_usd: Decimal = Decimal(0)
    trailing_pct: Decimal = Decimal(0)
    #: Take profit as a multiple of the price paid: 2 is "sell at 2x".
    take_profit_x: Decimal = Decimal(0)
    max_hold_minutes: int = 0
    #: The gate this run was given BEFORE it produced a trade, and where it
    #: currently stands against it.
    gate_started: str = ""
    gate_weeks: int = 0
    gate_min_pf: Decimal = Decimal(0)
    gate_min_trades: int = 0
    gate_max_token_share: Decimal = Decimal(0)
    profit_factor: Decimal | None = None
    top_token_share: Decimal | None = None
    #: What the cost model charges on ONE leg: pump fee + assumed slippage +
    #: the priority fee as a share of the position. Published because "would a
    #: real wallet have made this?" is a question about exactly this number.
    cost_pct_per_side: Decimal = Decimal(0)
    #: Split, because exposure and results are different questions. The
    #: closed list here is the most recent few; `/paper/trades` has all of
    #: them, so a 30-second poll does not carry the whole history each time.
    open_trades: list[PaperPosition] = []
    closed_trades: list[PaperPosition] = []
    #: Echoed back when a size was asked for, so the panel can say which wallet
    #: the per-trade dollars belong to and check its own total: the funded
    #: trades sum to `size_end_usd - size_start_usd`.
    size_ticket_usd: Decimal | None = None
    size_start_usd: Decimal | None = None
    size_end_usd: Decimal | None = None
    size_funded: int | None = None
    size_skipped: int | None = None


class GraduationStatus(BaseModel):
    running: bool
    rpc_host: str
    poll_interval_s: int
    watch_set: int
    watch_set_max: int
    funnel: Funnel = Funnel()
    signals: Signals = Signals()
    curve_samples: int = 0
    checkpoints: int = 0
    checkpoints_with_reserves: int = 0
    postgrad_samples: int = 0
    #: Derived, not measured: ceil(watch_set / 100) calls a poll, at
    #: 60 / POLL_INTERVAL_S polls a minute.
    rpc_calls_per_minute: int = 0
    samples_last_hour: int = 0
    tokens_last_hour: int = 0
    recent: list[Recent] = []
    #: Surfaced because the page must not imply the quote side is sound.
    quote_side_trusted: bool = False

    # --- can the climb be seen at all? --------------------------------------
    #: Of tokens whose curve was observed COMPLETE, how many were ever also
    #: observed incomplete, and how many at 90% or above.
    #:
    #: This is the lab's own resolution, measured rather than assumed, and it
    #: bounds every pre-graduation question: a strategy can only trade the
    #: curves it can see, and on 2026-09-12 that was 34% / 16.6% at a
    #: fifteen-second poll. Half of all graduates complete within a minute of
    #: first sighting, so the shutter speed IS the population filter.
    #: All three are over the LAST HOUR, so a change to the poll interval
    #: shows up here within the hour instead of being averaged into history.
    graduates_observed: int = 0
    graduates_seen_climbing: int = 0
    graduates_seen_at_90: int = 0

    # --- is the chain actually being read? ----------------------------------
    #: When the poller last successfully read ANY curve. `last_sample_at`
    #: advances on every poll a token is read, whether or not its reserves
    #: moved, so this is the RPC's pulse — and it works from the backend
    #: container, which cannot see the recorder's in-process counters.
    last_chain_read_at: datetime | None = None
    seconds_since_chain_read: int | None = None
    #: True when there is a watch set but nothing has been read for several
    #: poll intervals. This is the case a row count cannot show: a revoked
    #: key, a dead node, a crashed loop — the tables simply stop growing while
    #: everything else on the page still reads normally.
    recorder_stalled: bool = False
    stall_threshold_s: int = 0


#: `status` counts four whole tables - 1.5M postgrad samples among them - and
#: took 11.7 s, for a line the page refreshes every 30 s. Thirty seconds of
#: staleness on a health readout costs nothing; the scans cost the database.
_STATUS: tuple[datetime, GraduationStatus] | None = None
_STATUS_TTL = timedelta(seconds=30)
_STATUS_LOCK = asyncio.Lock()


@router.get("/status", response_model=GraduationStatus)
async def status(db: AsyncSession = Depends(get_db)) -> GraduationStatus:
    """Everything the board renders, in one call."""
    global _STATUS
    if _STATUS is not None and datetime.now(UTC) - _STATUS[0] < _STATUS_TTL:
        return _STATUS[1]
    async with _STATUS_LOCK:
        if _STATUS is not None and datetime.now(UTC) - _STATUS[0] < _STATUS_TTL:
            return _STATUS[1]
        out = await _status_now(db)
        _STATUS = (datetime.now(UTC), out)
        return out


async def _status_now(db: AsyncSession) -> GraduationStatus:
    """The counts themselves, called with `_STATUS_LOCK` held."""
    base = GraduationStatus(
        running=config.enabled(),
        rpc_host=config.safe_rpc_url(),
        poll_interval_s=config.POLL_INTERVAL_S,
        watch_set=0,
        watch_set_max=config.MAX_WATCH_SET,
    )
    if not base.running:
        return base

    hour_ago = datetime.now(UTC) - timedelta(hours=1)

    async def count(stmt) -> int:
        return int(await db.scalar(stmt) or 0)

    crossed = {}
    for level in (70, 80, 90, 95):
        crossed[level] = await count(
            select(func.count()).select_from(GradToken)
            .where(GradToken.max_progress_pct >= level))

    complete_mints = (select(GradCurveSample.mint)
                      .where(GradCurveSample.complete.is_(True)).distinct())
    feed_mints = select(GradMigration.mint)
    # Materialised ONCE. Calling `.subquery()` twice builds two independent
    # subqueries and SQLAlchemy joins them as a cartesian product — it warns,
    # and the count it returns is the product rather than the difference.
    complete_sub = complete_mints.subquery()

    base.funnel = Funnel(
        seen=await count(select(func.count()).select_from(GradToken)),
        crossed_70=crossed[70], crossed_80=crossed[80],
        crossed_90=crossed[90], crossed_95=crossed[95],
        graduated=await count(
            select(func.count()).select_from(
                select(GradMigration.mint).union(complete_mints).subquery())),
    )
    base.signals = Signals(
        both=await count(select(func.count()).select_from(GradMigration)
                         .where(GradMigration.mint.in_(complete_mints))),
        feed_only=await count(select(func.count()).select_from(GradMigration)
                              .where(GradMigration.mint.not_in(complete_mints))),
        chain_only=await count(
            select(func.count()).select_from(complete_sub)
            .where(complete_sub.c.mint.not_in(feed_mints))),
    )
    # What is ACTUALLY being polled, not what is flagged as unretired.
    #
    # The watch set lives in the recorder's memory, so every restart orphans
    # its tokens with `unsubscribed_at` still NULL and nothing ever clears
    # them. Counting the flag reported 1,769 against a cap of 500 while the
    # poller was really reading 478 — and `rpc_calls_per_minute` is derived
    # from this, so it claimed 360 calls a minute against a 150 budget that
    # was never being exceeded. A number that cannot exceed its own cap is
    # not measuring the thing it names.
    watching_now = datetime.now(UTC) - timedelta(
        seconds=config.POLL_INTERVAL_S * 5)
    base.watch_set = await count(
        select(func.count()).select_from(GradToken)
        .where(GradToken.unsubscribed_at.is_(None),
               GradToken.last_sample_at >= watching_now))
    base.curve_samples = await count(
        select(func.count()).select_from(GradCurveSample))
    base.checkpoints = await count(
        select(func.count()).select_from(GradCheckpoint))
    base.checkpoints_with_reserves = await count(
        select(func.count()).select_from(GradCheckpoint)
        .where(GradCheckpoint.v_token_reserves.is_not(None)))
    base.postgrad_samples = await count(
        select(func.count()).select_from(GradPostgradSample))
    # Stated, not left to the model default: this is a claim the page renders
    # a warning from, and a default is not a claim.
    base.quote_side_trusted = False
    base.samples_last_hour = await count(
        select(func.count()).select_from(GradCurveSample)
        .where(GradCurveSample.ts >= hour_ago))
    base.tokens_last_hour = await count(
        select(func.count()).select_from(GradToken)
        .where(GradToken.first_seen_at >= hour_ago))

    # Windowed to the last hour, not cumulative: this figure exists to show
    # whether a change to the poll interval moved it, and a lifetime average
    # would take days to drift. It also keeps the scan small as the table
    # grows. One pass, grouped — not a correlated subquery per token.
    seen = (
        select(
            GradCurveSample.mint.label("mint"),
            func.bool_or(GradCurveSample.complete.is_(True)).label("done"),
            func.bool_or(GradCurveSample.complete.isnot(True)).label("climbing"),
            func.bool_or(GradCurveSample.complete.isnot(True)
                         & (GradCurveSample.progress_pct >= 90)).label("at90"),
        )
        .where(GradCurveSample.ts >= hour_ago)
        .group_by(GradCurveSample.mint)
        .subquery()
    )
    coverage = (await db.execute(
        select(
            func.count().filter(seen.c.done),
            func.count().filter(seen.c.done & seen.c.climbing),
            func.count().filter(seen.c.done & seen.c.at90),
        ).select_from(seen))).one()
    (base.graduates_observed, base.graduates_seen_climbing,
     base.graduates_seen_at_90) = (int(x or 0) for x in coverage)

    base.last_chain_read_at = await db.scalar(
        select(func.max(GradToken.last_sample_at)))
    # Five poll intervals. A healthy poller refreshes every one of them, so
    # five is slack for a slow flush without being slow to notice a stall.
    base.stall_threshold_s = config.POLL_INTERVAL_S * 5
    # Whether there is anything to watch — NOT whether anything is being
    # watched. `watch_set` is derived from RECENT POLLING, so a dead recorder
    # empties it, and guarding the alarm on it meant the alarm switched itself
    # off at the exact moment it was needed. On 2026-09-13 the recorder was
    # stopped for thirty-one minutes and this page read "polling normally" the
    # whole time, because watch_set had fallen to 0.
    #
    # The launch feed is the independent witness: it kept admitting 286 tokens
    # an hour throughout, which is the proof there was work the recorder was
    # not doing.
    has_work = base.watch_set > 0 or base.tokens_last_hour > 0
    if base.last_chain_read_at is not None:
        age = (datetime.now(UTC) - base.last_chain_read_at).total_seconds()
        base.seconds_since_chain_read = int(age)
        base.recorder_stalled = has_work and age > base.stall_threshold_s
    else:
        # Nothing has ever been read. Only a stall if there is something to read.
        base.recorder_stalled = has_work

    calls_per_poll = -(-base.watch_set // config.MAX_ACCOUNTS_PER_CALL)
    polls_per_minute = max(1, 60 // max(1, config.POLL_INTERVAL_S))
    base.rpc_calls_per_minute = calls_per_poll * polls_per_minute


    rows = (await db.execute(
        select(GradToken.mint, GradToken.symbol, GradToken.max_progress_pct,
               GradToken.tracked_at, GradToken.migrated_at,
               GradToken.sample_count)
        .where(GradToken.max_progress_pct.is_not(None))
        .order_by(GradToken.max_progress_pct.desc(),
                  GradToken.first_seen_at.desc())
        .limit(12))).all()
    base.recent = [
        Recent(mint=r.mint, symbol=r.symbol, max_progress_pct=r.max_progress_pct,
               tracked=r.tracked_at is not None,
               migrated=r.migrated_at is not None, sample_count=r.sample_count)
        for r in rows
    ]
    return base


async def _paper(db: AsyncSession, *, book: str = "E05_hold_5m",
                 limit: int | None = 10, ticket: float | None = None,
                 split: int = 1, since: datetime | None = None) -> PaperBookOut:
    """One book's state. Read-only: this endpoint never ticks it. With `since`,
    only the trades opened from then, so a wallet walked over them starts there."""
    account = await PaperBook(db, book=book).account()
    open_rows, closed_rows = await positions(db, book=book, limit=limit)
    if since is not None:
        open_rows = [r for r in open_rows if r[0].opened_at >= since]
        closed_rows = [r for r in closed_rows if r[0].opened_at >= since]
    # The headline cost is a real position's, not a nominal one: the priority
    # fee is flat in SOL, so its share depends entirely on the size traded.
    # With no positions yet there is no rate to convert $100 with, and the
    # configured nominal is the only honest stand-in.
    sample = next((r[0] for r in (*open_rows, *closed_rows)), None)
    book_costs = costs(sample.notional_quote if sample else None,
                       pool_fee_bps=sample.pool_fee_bps if sample else None)
    cents = Decimal("0.01")

    def out(row: Any) -> PaperPosition:
        """Closed rows carry their realised figures; open ones are marked to
        the last price, at the SOL/USD rate captured when they opened.

        Both the dollars and the percentage come from the same ratio, so they
        cannot disagree with each other.
        """
        p, symbol, name, voided, restatement = row
        pnl, net = p.pnl_usd, p.net_return
        if p.closed_at is None:
            live = net_return(p, p.last_quote)
            if live is not None:
                pnl = (p.notional_usd * live).quantize(cents)
                net = live.quantize(Decimal("0.00000001"))
        return PaperPosition(
            mint=p.mint, symbol=symbol or p.symbol, name=name,
            opened_at=p.opened_at, notional_usd=p.notional_usd,
            open_fill=p.open_fill, last_quote=p.last_quote,
            peak_quote=p.peak_quote, closed_at=p.closed_at,
            close_reason=p.close_reason, pnl_usd=pnl, net_return=net,
            voided=bool(voided),
            liq_open_usd=p.liq_open_usd, liq_close_usd=p.liq_close_usd,
            impact_open=p.impact_open, impact_close=p.impact_close,
            excluded=p.excluded,
            restated=restatement.reason if restatement else None,
            was_pnl_usd=restatement.was_pnl_usd if restatement else None,
            was_net_return=restatement.was_net_return if restatement else None)

    closed_out = [out(r) for r in closed_rows]
    sized = await _size_trades(db, rows=closed_rows, out_rows=closed_out,
                               ticket=ticket, split=split)

    return PaperBookOut(
        running=config.paper_enabled(),
        book=book,
        # Quantised HERE, not left to the renderer: an unrounded Decimal
        # serialises as 1023.223558651711844672524598 and reads as false
        # precision on a figure that is only ever dollars and cents.
        starting_usd=account.starting.quantize(cents),
        equity_usd=account.equity.quantize(cents),
        realised_usd=account.realised.quantize(cents),
        unrealised_usd=account.unrealised.quantize(cents),
        pnl_usd=account.pnl.quantize(cents),
        return_pct=account.return_pct,
        open_positions=account.open_positions,
        closed_positions=account.closed_positions,
        wins=account.wins,
        voided=account.voided,
        max_slots=config.PAPER_MAX_SLOTS,
        notional_usd=config.PAPER_NOTIONAL_USD,
        trailing_pct=config.PAPER_TRAILING_PCT,
        take_profit_x=config.PAPER_TAKE_PROFIT_X,
        max_hold_minutes=config.PAPER_MAX_HOLD_MINUTES,
        gate_started=config.PAPER_GATE_STARTED,
        gate_weeks=config.PAPER_GATE_WEEKS,
        gate_min_pf=config.PAPER_GATE_MIN_PF,
        gate_min_trades=config.PAPER_GATE_MIN_TRADES,
        gate_max_token_share=config.PAPER_GATE_MAX_TOKEN_SHARE,
        profit_factor=account.profit_factor,
        top_token_share=account.top_token_share,
        cost_pct_per_side=book_costs.side_fraction.quantize(Decimal("0.0001")),
        open_trades=[out(r) for r in open_rows],
        closed_trades=closed_out,
        **sized,
    )


@lru_cache(maxsize=1)
def _wallet_sizes() -> frozenset[tuple[float, int]]:
    """The (ticket, split) pairs the board offers, and nothing else.

    The endpoint answers for a size the page can actually show, so a caller
    cannot invent a wallet the leaderboard never walked and compare the two.
    """
    base = float(config.PAPER_NOTIONAL_USD)
    return frozenset({(base / n, n) for n in config.WALLET_SPLITS}
                     | {(float(t), 1) for t in config.WALLET_LARGER})


async def _size_trades(db: AsyncSession, *, rows: Sequence[Any],
                       out_rows: list[PaperPosition], ticket: float | None,
                       split: int) -> dict[str, Any]:
    """Stamp each trade with what the reader's wallet size made on it.

    The panel used to show $100 fills whatever size the board was set to, so a
    reader who picked $10 x 10 saw the row say +14% and every trade under it
    say $100. Both were right and they looked like a contradiction.

    One walk, not a scaling: the same `_funded_walk` the row above runs, over
    the same trades in the same order, so a trade the small wallet could not
    pay for is marked rather than silently divided by ten.
    """
    if ticket is None:
        return {}
    eligible = [r[0] for r in rows
                if r[0].excluded is None and r[0].net_return is not None
                and r[0].close_quote and r[0].close_quote > 0
                and r[0].notional_usd and r[0].notional_usd > 0
                and r[0].closed_at is not None
                and r[0].closed_at >= datetime.now(UTC) - timedelta(days=7)
                and r[0].sol_usd_at_open is not None
                and config.SOL_USD_MIN <= r[0].sol_usd_at_open <= config.SOL_USD_MAX]
    eligible.sort(key=lambda p: (p.opened_at, p.id))
    rate = await db.scalar(
        select(GradPostgradSample.price_usd / GradPostgradSample.price_native)
        .where(GradPostgradSample.price_usd > 0,
               GradPostgradSample.price_native > 0,
               # A USDC-quoted pool reads 1.00 here, not SOL's price (2026-10-23:
               # Karthik Lab's days were valued at $1 a SOL).
               (GradPostgradSample.price_usd / GradPostgradSample.price_native)
               .between(config.SOL_USD_MIN, config.SOL_USD_MAX))
        .order_by(GradPostgradSample.ts.desc()).limit(1))
    walk = _funded_walk(
        [(p.opened_at, p.closed_at, float(p.net_return),
          float(p.impact_open or 0), float(p.impact_close or 0))
         for p in eligible],
        rate, ticket=ticket, start=ticket * split)
    cents = Decimal("0.01")
    by_mint = {p.mint: value for p, value in zip(eligible, walk.pnl, strict=True)}
    for row in out_rows:
        if row.mint not in by_mint:
            continue
        value = by_mint[row.mint]
        row.size_funded = value is not None
        row.size_pnl_usd = (Decimal(str(value)).quantize(cents)
                            if value is not None else None)
    return {
        "size_ticket_usd": Decimal(str(ticket)),
        "size_start_usd": Decimal(str(ticket * split)),
        "size_end_usd": Decimal(str(walk.cash)).quantize(cents),
        "size_funded": walk.funded,
        "size_skipped": walk.skipped,
    }


def start_walks(trades: Sequence[tuple], rate: Decimal | None,
                spec: config.RollingStart, *, today: date) -> list[StartWalk]:
    """The same wallet opened on each day from `spec.first_day` to today.

    One `_funded_walk` per start, over the arm's own closed trades — not a
    scaling of one result, because a wallet that starts poorer skips different
    trades. Rows stop being added after `spec.last_day`; the ones already there
    keep running, since each is a wallet that was never closed.
    """
    out: list[StartWalk] = []
    start = float(spec.capital_usd)
    cents = Decimal("0.01")
    last = min(today, spec.last_day)
    day = spec.first_day
    while day <= last:
        since = [t for t in trades if t[0].date() >= day]
        if since:
            walk = _funded_walk(since, rate, ticket=float(spec.ticket_usd), start=start)
            out.append(StartWalk(
                started_on=day, trades=walk.funded,
                rugs=sum(1 for t in since if t[2] <= float(config.OPERATOR_RUG_MOVE)),
                balance_usd=Decimal(str(walk.cash)).quantize(cents),
                pnl_usd=Decimal(str(walk.cash - start)).quantize(cents),
                return_pct=Decimal(str((walk.cash / start - 1) * 100)).quantize(cents),
                lowest_usd=Decimal(str(walk.low)).quantize(cents)))
        day += timedelta(days=1)
    return out


@router.get("/paper/trades", response_model=PaperBookOut)
async def paper_trades(book: str = "E05_hold_5m",
                       ticket: float | None = None, split: int = 1,
                       fresh: str | None = None,
                       db: AsyncSession = Depends(get_db)) -> PaperBookOut:
    """Every closed trade, not just the recent ones.

    Its own route rather than a bigger `/status`, because the board polls
    status every thirty seconds and the trade history only grows. Sorting is
    the page's job: the whole list is here, so it can order without asking
    again.
    """
    if not config.enabled():
        return PaperBookOut()
    if fresh:
        # One of Karthik's fresh books (`config.FRESH_BOOKS`), by its arm's
        # name: its own start and its own wallet, fixed here so a caller
        # cannot ask for any other. "true" is the first book, as it was asked
        # for before there were two.
        specs = {s.book: s for s in config.FRESH_BOOKS}
        spec = (config.FRESH_BOOKS[0] if fresh in ("true", "1") else specs.get(fresh))
        if spec is None:
            raise HTTPException(status_code=404, detail="no such fresh book")
        return await _paper(
            db, book=spec.book, limit=None, ticket=float(spec.ticket_usd),
            split=int(spec.capital_usd / spec.ticket_usd), since=spec.start)
    from app.labs.graduation.tournament import BY_NAME

    if book not in BY_NAME:
        return PaperBookOut(book=book)
    if ticket is not None and (ticket, split) not in _wallet_sizes():
        raise HTTPException(
            status_code=422,
            detail="ticket/split must be one of the board's wallet sizes")
    return await _paper(db, book=book, limit=None, ticket=ticket, split=split)


#: How far every graduated token got, from its pool open to its HIGHEST
#: recorded price in the hour after.
#:
#: Peaks, not outcomes. Reaching 5x is not earning 5x — it needs the top
#: called to the minute — so the same query returns where the tokens actually
#: ENDED, which is the number that belongs next to it.
#:
#: Multi-pool series are excluded: a mint whose marks crossed pools shows a
#: "peak" that is a change of denomination, which is how one token appeared
#: to do 162x in a minute.
#: ONE pass over the samples, 2026-09-21. It was four - a GROUP BY for the
#: pair count, a DISTINCT ON for the open, a GROUP BY for the peak and another
#: DISTINCT ON for the close - each reading all 1.5M rows, and the page waited
#: 253 seconds for them. The same numbers come out of a single GROUP BY whose
#: first and last price are `array_agg` picks: 25.9 seconds, proved equal to
#: the old query row for row on a slice of the table before it was swapped in.
#: The mint count comes out of the same pass rather than a fifth scan.
_RETURNS_SQL = text("""
WITH m AS (
    SELECT mint,
           count(DISTINCT pair_address) AS np,
           max(price_native) AS pk,
           (array_agg(price_native ORDER BY ts ASC))[1] AS op,
           (array_agg(price_native ORDER BY ts DESC))[1] AS lp
      FROM grad_postgrad_samples WHERE price_native > 0 GROUP BY mint),
m2 AS (
    SELECT pk / op AS x, lp / op AS final FROM m WHERE np = 1 AND op > 0)
SELECT
    (SELECT count(*) FROM m)                                   AS priced,
    count(*)                                                   AS usable,
    count(*) FILTER (WHERE x >= 1.5)                           AS over_1_5x,
    count(*) FILTER (WHERE x >= 2)                             AS over_2x,
    count(*) FILTER (WHERE x >= 3)                             AS over_3x,
    count(*) FILTER (WHERE x >= 5)                             AS over_5x,
    count(*) FILTER (WHERE x >= 10)                            AS over_10x,
    count(*) FILTER (WHERE x >= 50)                            AS over_50x,
    count(*) FILTER (WHERE x >= 100)                           AS over_100x,
    count(*) FILTER (WHERE final < 1)                          AS ended_below,
    count(*) FILTER (WHERE final < 0.1)                        AS ended_down_90,
    max(x)                                                     AS best
  FROM m2
""")


class ReturnTier(BaseModel):
    """One "reached at least this" tier. Cumulative, so the tiers nest."""

    label: str
    reached: int


class Returns(BaseModel):
    """What the recorded population actually did, with its denominator.

    The denominator is published because it is most of the story: 20,529
    tokens were seen and a few hundred have a usable price series, so a
    percentage quoted against the wrong one is off by a factor of thirty.
    """

    running: bool = False
    seen: int = 0
    migrated: int = 0
    priced: int = 0
    excluded_multi_pool: int = 0
    usable: int = 0
    tiers: list[ReturnTier] = []
    #: The counterweight to the tiers. A peak is not an outcome.
    ended_below_open: int = 0
    ended_down_90: int = 0
    best_multiple: Decimal | None = None


#: The last answer and when it was read. This is a lifetime count over every
#: sample the lab holds, it moves by a coin at a time, and it is the slowest
#: thing the page asks for: one viewer refreshing every five minutes used to
#: put a four-minute scan on the database each time.
_RETURNS: tuple[datetime, Returns] | None = None
_RETURNS_TTL = timedelta(minutes=10)
#: One scan at a time, and never in front of a viewer after the first one.
_RETURNS_LOCK = asyncio.Lock()

#: Background refreshes, held so the event loop cannot drop one mid-flight.
_TASKS: set[asyncio.Task[Any]] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


@router.get("/returns", response_model=Returns)
async def returns(db: AsyncSession = Depends(get_db)) -> Returns:
    """How far each graduated token got, and where it ended up."""
    global _RETURNS
    if not config.enabled():
        return Returns()
    now = datetime.now(UTC)
    if _RETURNS is not None:
        # STALE WHILE IT REFRESHES. Only the first caller after a restart waits
        # for the scan; everyone after gets the last answer at once and the new
        # one is read behind them. These are lifetime counts over every sample
        # the lab holds: ten minutes out of date is not a difference anyone can
        # see, and a minute of waiting is.
        if now - _RETURNS[0] >= _RETURNS_TTL and not _RETURNS_LOCK.locked():
            _spawn(_refresh_returns())
        return _RETURNS[1]
    async with _RETURNS_LOCK:
        if _RETURNS is not None:
            return _RETURNS[1]
        return await _returns_now(db)


async def _refresh_returns() -> None:
    """Re-read the returns behind whoever asked, on a session of its own: a
    request's session is closed the moment its response is sent."""
    from app.db.session import SessionFactory

    async with _RETURNS_LOCK:
        try:
            async with SessionFactory() as session:
                await _returns_now(session)
        except Exception as exc:   # a stale answer beats an error page
            logger.info("graduation_returns_refresh_failed", error=type(exc).__name__)


async def _returns_now(db: AsyncSession) -> Returns:
    """The scan itself. Callers hold `_RETURNS_LOCK`."""
    global _RETURNS
    now = datetime.now(UTC)
    row = (await db.execute(_RETURNS_SQL)).one()
    priced = int(row.priced or 0)
    out = Returns(
        running=True,
        seen=int(await db.scalar(select(func.count()).select_from(GradToken)) or 0),
        migrated=int(await db.scalar(
            select(func.count(func.distinct(GradMigration.mint)))) or 0),
        priced=priced,
        excluded_multi_pool=priced - int(row.usable or 0),
        usable=int(row.usable or 0),
        tiers=[
            ReturnTier(label="1.5x", reached=int(row.over_1_5x or 0)),
            ReturnTier(label="2x", reached=int(row.over_2x or 0)),
            ReturnTier(label="3x", reached=int(row.over_3x or 0)),
            ReturnTier(label="5x", reached=int(row.over_5x or 0)),
            ReturnTier(label="10x", reached=int(row.over_10x or 0)),
            ReturnTier(label="50x", reached=int(row.over_50x or 0)),
            ReturnTier(label="100x", reached=int(row.over_100x or 0)),
        ],
        ended_below_open=int(row.ended_below or 0),
        ended_down_90=int(row.ended_down_90 or 0),
        best_multiple=(Decimal(row.best).quantize(Decimal("0.1"))
                       if row.best is not None else None),
    )
    _RETURNS = (now, out)
    return out


class SplitWallet(BaseModel):
    """The funded wallet at another size: `start_usd` traded in `split` equal
    tickets of `ticket_usd`.

    Same trades, same rule (`live_spec.fundable`). The $100 wallet split into
    smaller tickets loses less to a rug and makes less on everything else; the
    flat network fee is a bigger share of a small ticket, and it moves the pool
    less. A bigger wallet ($200 x 1 ...) moves the pool further on every trade.
    $100 x 1 is `wallet_funded_usd`.
    """

    split: int
    ticket_usd: Decimal
    start_usd: Decimal
    wallet_usd: Decimal
    trades_funded: int
    trades_skipped: int
    #: The lowest the wallet stood at any close, open trades at cost: what
    #: the worst run of this arm's history did to an account this size.
    low_usd: Decimal


class ArmRow(BaseModel):
    """One arm's standing. Everything is realised — open positions are not
    counted, because an unrealised number is what every blown-up book in this
    platform's history was leading on."""

    name: str
    note: str = ""
    entry: str = ""
    #: The rule in full, in words: what it buys and when it sells. Built from
    #: the Arm itself, so the page cannot describe a rule the code is not
    #: running.
    entry_rule: str = ""
    exit_rule: str = ""
    hold_minutes: int = 0
    take_profit_x: Decimal | None = None
    trailing_pct: Decimal | None = None
    is_control: bool = False
    trades: int = 0
    wins: int = 0
    realised_usd: Decimal = Decimal(0)
    mean_pct: Decimal | None = None
    profit_factor: Decimal | None = None
    top_token_share: Decimal | None = None
    open_positions: int = 0
    #: Realised P&L as a percentage of the arm's $1,000 capital.
    return_pct: Decimal = Decimal(0)
    #: Capital + realised + open positions marked to their last price. The
    #: number a real account would show, and the only one on this row that
    #: includes anything not yet banked — `realised_usd` deliberately does not.
    equity_usd: Decimal = Decimal(0)
    unrealised_usd: Decimal = Decimal(0)
    #: What a REAL $100 wallet would hold, having taken these same trades.
    #:
    #: Not the tournament's equity divided by ten. That book is ADDITIVE —
    #: $100 a slot out of $1,000, so a -99% costs a tenth. A $100 account is
    #: fully invested and COMPOUNDS, spread over `WALLET_DEMO_SLOTS`
    #: positions of a tenth of equity each.
    #:
    #: The spread is what keeps it alive. At one position per account a -99%
    #: is terminal and 65 of 69 arms end at zero; at ten, none do.
    wallet_100_usd: Decimal = Decimal(0)
    #: The same $100, but only taking trades it could actually FUND.
    #:
    #: `wallet_100_usd` above counts every trade the arm made, because that is
    #: what scores a rule. A real account cannot buy a second token with money
    #: already in the first, so when signals overlap it skips them — and the
    #: page used to print "what a real $100 wallet would have made" under a
    #: number that had taken 212 trades an account could only fund 139 of.
    #: Both are correct; only this one is achievable.
    wallet_funded_usd: Decimal = Decimal(0)
    trades_funded: int = 0
    trades_skipped: int = 0
    #: The same wallet at every split of `config.WALLET_SPLITS` and at each
    #: bigger size in `config.WALLET_LARGER`. Shown, never ranked on: the
    #: leader and the gate stay on the $100 ticket.
    splits: list[SplitWallet] = []
    #: Hours since this arm's OWN first trade — not the board clock, which
    #: measures from the newest arm so that every arm is compared over a window
    #: they all traded in. A row that has been running three days and one that
    #: started this morning are not the same evidence, and the board's single
    #: clock cannot say so.
    arm_hours: Decimal = Decimal(0)
    #: When this arm opened its FIRST position. `arm_hours` is this minus now,
    #: computed server-side and therefore frozen between polls; the timestamp
    #: lets the page tick a live clock instead of showing a figure that jumps
    #: every thirty seconds.
    first_trade_at: datetime | None = None
    #: The worst single trade the arm has taken. The number that decides the
    #: figure above, because compounding has no memory of the good ones.
    worst_trade_pct: Decimal | None = None
    #: Where the $100 WALLET lands after thirty days of the same rule at the
    #: same trade rate — median balance, and the 5th-95th percentile band.
    #:
    #: A BALANCE, not a gain, and in the same dollars as `wallet_100_usd`:
    #: $41 means the wallet is down to $41. It used to be a gain on a $1,000
    #: book sitting one column away from a $100 balance.
    #:
    #: The band is the point. A projection from a few dozen trades is mostly
    #: an artefact of which tokens happened to arrive, and a single number
    #: would hide that behind a decimal point.
    #: The wallet's median balance at each horizon, from ONE simulated path per
    #: draw: the same walk is measured at a day, a week, a fortnight and a
    #: month, so the four figures are consistent with each other by
    #: construction rather than four separate guesses.
    projected_1d_usd: Decimal | None = None
    projected_1w_usd: Decimal | None = None
    projected_15d_usd: Decimal | None = None
    projected_30d_usd: Decimal | None = None
    projected_30d_low: Decimal | None = None
    projected_30d_high: Decimal | None = None
    #: The token's own move per trade, BEFORE execution — and what execution
    #: took, which is the difference between this and `mean_pct`.
    #:
    #: On the board because the two failures look identical in the net figure
    #: and need opposite responses. Measured over three days: pools under $75k
    #: cost 3.24% a round trip, $75k-$116k cost 1.30%, and deeper than $116k
    #: cost 1.06% — of which only 0.175% is price impact. The rest is fees,
    #: which no entry rule can filter away.
    #:
    #: The consequence is the bar this lab is really chasing: the best gross
    #: edge measured anywhere is +0.60%, against a cheapest toll of 1.06%. An
    #: arm whose GROSS is under its COST cannot be profitable however good its
    #: entry rule is.
    gross_pct: Decimal | None = None
    cost_pct: Decimal | None = None
    projected_trades: int = 0
    #: Share of simulated paths in which the wallet fell below the size at
    #: which a position is worth placing — and over how many days, because a
    #: wipeout rate over a week is not one over a month.
    ruin_pct: Decimal | None = None
    ruin_days: int = 0


class StartWalk(BaseModel):
    """One $500 wallet, opened on one day and still running."""

    started_on: date
    trades: int
    rugs: int
    balance_usd: Decimal
    pnl_usd: Decimal
    return_pct: Decimal
    #: The least it was ever worth. The point of the whole table: the 19 Sep
    #: start on B3's own record reached +35%, but sat at $99.55 on the way,
    #: and nobody holds through that by accident.
    lowest_usd: Decimal


class Leaderboard(BaseModel):
    """Fifty arms, eight of which cannot have an edge.

    `control_band` is the best $100 WALLET among those eight — the same
    dollars as every other money figure on the board. A leader that
    has not cleared it has not beaten chance, and `leader_beats_controls` says
    so in one boolean rather than leaving it to the reader's optimism.
    """

    running: bool = False
    started_at: datetime | None = None
    #: One $500 wallet per start day on `rolling_book`, so the reader can see
    #: how much of a result is the strategy and how much is the day it began.
    start_walks: list[StartWalk] = []
    rolling_book: str = ""
    rolling_capital_usd: Decimal = Decimal(0)
    rolling_ticket_usd: Decimal = Decimal(0)
    rolling_last_day: date | None = None
    arms: list[ArmRow] = []
    controls: list[ArmRow] = []
    control_band: Decimal | None = None
    best_control: str = ""
    leader: str = ""
    leader_beats_controls: bool = False
    #: The gate a leader must clear to be called. Stated here, not in prose.
    min_trades: int = 0
    #: The PF required OF THIS LEADER, at its own trade count — the 95th
    #: percentile of the best-of-42 profit factor when every arm is noise.
    #: A flat bar would be answering a question nobody asked: the tournament
    #: reports a maximum of forty-two draws, not a single strategy.
    required_profit_factor: Decimal = Decimal(0)
    max_token_share: Decimal = Decimal(0)
    called: bool = False
    verdict: str = ""
    total_trades: int = 0
    notional_usd: Decimal = Decimal(0)
    capital_usd: Decimal = Decimal(0)
    #: The starting balance the `wallet_100_usd` column simulates, and how
    #: many positions it spreads over.
    wallet_demo_usd: Decimal = Decimal(0)
    wallet_demo_slots: int = 0
    #: How long the tournament has been running. The projection is meaningless
    #: below an hour and barely better above it, so the reader is told.
    hours_running: Decimal = Decimal(0)
    #: The 2026-09-16 restatement of the board's closed trades: how many were
    #: rebooked, how many of those were never graduations and now count for
    #: nothing, and how many exits moved to a price taken after they were due.
    restated_rule: str = ""
    restated_trades: int = 0
    restated_excluded: int = 0
    restated_repriced: int = 0
    #: Of the repriced: exits that fell after the pool had been drained. Those
    #: trades are LEFT OUT of every figure (operator's instruction), and
    #: `restated_rugged_usd` is what they really lost.
    restated_collapsed: int = 0
    restated_rugged_usd: Decimal = Decimal(0)
    #: Closed trades the real wallet's money checks would have refused
    #: (`moneyblock`, from 18 Sep): left out of every figure, and what they made.
    blocked_trades: int = 0
    blocked_pnl_usd: Decimal = Decimal(0)
    #: Karthik's fresh books (`config.FRESH_BOOKS`); `fresh` is the first,
    #: for the page that read it before there were two.
    fresh: FreshBook | None = None
    fresh_books: list[FreshBook] = []


#: Thirty-day projections, memoised. `(computed_at, {arm: fields})`.
#:
#: The simulation is 160 paths over a thirty-day horizon for every arm that
#: has enough trades, and its cost grows with the horizon — measured on prod
#: at 1,955 ms, then 2,279, then 2,577 across three consecutive calls as the
#: trade rate climbed. That is precisely the "slows down later" shape, on an
#: endpoint the board polls every thirty seconds.
#:
#: A forecast of the next month does not change meaningfully in two minutes,
#: so it is computed at most that often. Everything else on the leaderboard —
#: P&L, trade counts, the gate — stays live on every request.
_PROJECTIONS: tuple[datetime, dict[str, dict[str, Any]]] | None = None
_PROJECTION_TTL = timedelta(minutes=2)


class FreshBook(BaseModel):
    """A book restarted from a moment with its own money (`config.FRESH_BOOKS`)."""

    book: str
    hold_minutes: int
    #: The arm's rule in words, as its board row shows it.
    rule: str
    started_at: datetime
    capital_usd: Decimal
    ticket_usd: Decimal
    balance_usd: Decimal
    pnl_usd: Decimal
    return_pct: Decimal
    trades: int
    wins: int
    rugs: int
    #: Signals it had no free money for: a sixth at once, or after losses.
    skipped: int
    lowest_usd: Decimal


def fresh_book(trades: Sequence[tuple], rate: Decimal | None,
               spec: config.FreshBookSpec) -> FreshBook:
    """`spec.book`'s closed trades since `spec.start`, walked through a
    `spec.capital_usd` wallet at `spec.ticket_usd` a trade."""
    arm = next(a for a in ARMS if a.name == spec.book)
    since = [t for t in trades if t[0] >= spec.start]
    start = float(spec.capital_usd)
    walk = _funded_walk(since, rate, ticket=float(spec.ticket_usd), start=start)
    taken = [(t, p) for t, p in zip(since, walk.pnl, strict=True) if p is not None]
    cents = Decimal("0.01")
    return FreshBook(
        book=spec.book, hold_minutes=arm.hold, rule=arm.note, started_at=spec.start,
        capital_usd=spec.capital_usd, ticket_usd=spec.ticket_usd,
        balance_usd=Decimal(str(walk.cash)).quantize(cents),
        pnl_usd=Decimal(str(walk.cash - start)).quantize(cents),
        return_pct=Decimal(str((walk.cash / start - 1) * 100)).quantize(cents),
        trades=walk.funded, wins=sum(1 for _, p in taken if p > 0),
        rugs=sum(1 for t, _ in taken if t[2] <= float(config.OPERATOR_RUG_MOVE)),
        skipped=walk.skipped, lowest_usd=Decimal(str(walk.low)).quantize(cents))


class Walk(NamedTuple):
    cash: float
    funded: int
    skipped: int
    took: list[tuple[datetime, float]]
    low: float
    #: Dollars this wallet made or lost on each trade it was offered, in the
    #: order it met them; `None` where it had no free money and skipped. The
    #: trade list renders these, so the rows and the wallet figure beside them
    #: come from one walk rather than two models that can disagree.
    pnl: tuple[float | None, ...]
    #: Trades refused because a loss-streak pause was running (Boost Lab only).
    paused: int = 0


def _multiple(ret: float, impact: Sequence[float], k: float) -> float:
    """What a trade measured at $100 returns per dollar at `k` times that size,
    before the network fee (`_size_penalty` charges that).

    Impact is linear in order size (`backtest.amm_impact`), so an order `k`
    times as large moves the pool `k` times as far on both legs. `impact` is
    the trade's recorded (open, close) impact, empty when unknown. At k == 1
    this is exactly `1 + ret`.
    """
    gross = 1.0 + ret
    if impact and k != 1.0:
        i_open, i_close = impact
        gross *= ((1 + i_open) / (1 + k * i_open)
                  * (1 + i_close) / (1 + k * i_close))
    return gross


def _low_through(cash: float, held: list[tuple[datetime, float, float]],
                 due: list[tuple[datetime, float, float]]) -> float:
    """The lowest the account stands while `due` closes in time order, with
    everything still open counted at cost."""
    equity = cash + sum(h[2] for h in held) + sum(h[2] for h in due)
    low = equity
    for _, r, size in sorted(due, key=lambda h: h[0]):
        equity += size * (r - 1)
        low = min(low, equity)
    return low


def _funded_walk(
    trades: Sequence[tuple], rate: Decimal | None = None,
    ticket: float | None = None, start: float | None = None,
    tickets: Sequence[float] | None = None,
    loss_streak_limit: int = 0,
    cooldown_minutes: int = 0,
    share: float = 0.0, share_max: float = 0.0,
) -> Walk:
    """What a real $100 account could have taken — equity, funded, skipped,
    and the lowest it stood.

    `trades` are (opened, closed, return[, impact_open, impact_close]).
    `ticket` changes the stake from `PAPER_NOTIONAL_USD`, and the floor
    scales with it (`wallet_floor`); `start` is the opening balance
    (`WALLET_DEMO_USD` unless given). `tickets`, aligned with `trades`, gives
    each trade its own stake instead (Karthik's Lab sizes by pool, 2026-10-16).

    `loss_streak_limit` > 0 (Boost Lab, 2026-10-18): after that many funded
    trades in a row close at a net loss, nothing is bought for
    `cooldown_minutes` from the last one's close. Closes count in time order and
    only once known — one at the very instant of a buy counts after it — so no
    entry is decided by an outcome that had not happened yet. At 0 (every other
    book) the walk is exactly what it always was.

    `share` > 0 (Pump Catcher Lab, 2026-10-28): each stake is that share of the
    balance (cash plus what is held, at cost), never more than `share_max`.

    `_wallet_walk` walks the arm's returns one after another and never asks
    whether the account could have held them at the same time. That is right
    for scoring a RULE: every trade the arm made is counted, so the comparison
    between arms is not decided by which overlapping signal an account happened
    to be free for.

    Returns the funded trades as well, because the PROJECTION has to be built
    from the same set: forecasting the rule's trade rate onto an account that
    can only fund two thirds of them overstates by exactly the gap.

    It is wrong for the sentence the page prints beside it. A $100 account
    holding one $100 position has no money for a second, so when signals
    overlap it must SKIP them — measured on B3_198k_5m, 73 of 212. Reported
    separately rather than replacing the other, because the two answer
    different questions and putting one number under both was the defect.

    Slots are not configured here; they emerge from cash, which is the same
    thing a wallet does. The ticket never grows past `PAPER_NOTIONAL_USD`: the
    returns were measured at that size and a larger order pays more impact.
    """
    base = float(config.PAPER_NOTIONAL_USD)
    cap = base if ticket is None else ticket
    floor = config.wallet_floor(cap)
    cash = float(config.WALLET_DEMO_USD) if start is None else start
    low = cash
    held: list[tuple[datetime, float, float]] = []
    #: (closed_at, return) for every trade the account could pay for. The
    #: projection is built from THESE, so the forecast and the column beside it
    #: describe the same account rather than two different ones.
    took: list[tuple[datetime, float]] = []
    pnl: list[float | None] = []
    funded = skipped = 0
    loss_streak = paused = 0
    paused_until: datetime | None = None
    for i, (opened, closed, ret, *impact) in enumerate(trades):
        if tickets is not None:
            cap = tickets[i]
            floor = config.wallet_floor(cap)
        if not loss_streak_limit:
            due = [h for h in held if h[0] <= opened]
        else:
            # A pause decides only from closes already known: a close at the
            # buy's own instant is taken after the buy (the cautious order).
            due = sorted((h for h in held if h[0] < opened), key=lambda h: h[0])
        if due:
            held = [h for h in held if h not in due]
            low = min(low, _low_through(cash, held, due))
            for ended, r, size in due:
                cash += size * r
                if loss_streak_limit:
                    # A loss is the trade's own net dollars after costs.
                    loss_streak = loss_streak + 1 if r < 1.0 else 0
                    if loss_streak >= loss_streak_limit:
                        paused_until = ended + timedelta(minutes=cooldown_minutes)
                        loss_streak = 0
        if paused_until is not None and opened < paused_until:
            paused += 1
            pnl.append(None)
            continue
        if share:
            cap = min(share_max, share * (cash + sum(h[2] for h in held)))
            floor = config.wallet_floor(cap)
        # The wallet's own rule (`live_spec.fundable`), so this balance is the
        # one the real wallet would reach. Rounded to shed float dust that
        # would otherwise make a whole ticket read a hair short.
        stake = live_spec.fundable(round(cash, 9), holding=bool(held),
                                   ticket=cap, floor=floor)
        if stake is None:
            skipped += 1
            pnl.append(None)
            continue
        cash -= stake
        multiple = (_multiple(ret, impact, stake / base)
                    - _size_penalty(stake, base, rate))
        held.append((closed, multiple, stake))
        took.append((closed, ret))
        pnl.append(stake * (multiple - 1.0))
        funded += 1
    low = min(low, _low_through(cash, [], held))
    for _, r, size in held:
        cash += size * r
    return Walk(cash, funded, skipped, took, low, tuple(pnl), paused)


def _wallet_walk(returns: Iterable[float],
                 rate: Decimal | None = None) -> tuple[float, bool]:
    """Walk the $100 wallet through these returns; equity and whether it died.

    ONE model, two callers — the leaderboard's money column and its thirty-day
    projection. They disagreed before this existed: the column compounded $100
    over ten slots while the projection added fixed $100 positions to a $1,000
    book, so the same arm read $152 in one column and +$23,876 in the next.
    Two currencies on one row is not a forecast, it is a typo with decimals.

    Each position is a TENTH of current equity, so the account compounds and no
    single trade ends it. It stops below `WALLET_MIN_USD / slots`, the point at
    which the next position is too small to be worth placing.

    An element of `returns` is ONE STEP, which is one trade for the column
    (the real sequence, in order) and the sum of a ten-position block for the
    projection (ten slots really do resolve together). The formula is the same
    either way, which is the point of having one function.

    `rate` is SOL/USD, and without it the walk charges no size penalty — the
    old behaviour, kept only so a caller with no rate in hand still returns a
    number rather than raising. Every caller that can get one should.

    A position stops growing at `PAPER_NOTIONAL_USD`, and that cap is evidence
    rather than caution: every return here was MEASURED at a $100 order, and
    the shallowest decile of pools this lab trades holds $15.9k, so $100 pays
    1.3% of impact a leg and $800 pays 10.1% — past the size at which the lab
    refuses to fill at all. Uncapped, a 1.6%-per-trade arm compounds $100 into
    $1.4bn over a month of trades, which is arithmetic, not a forecast. Above
    $100 a position there is no evidence, and the impact curve says what there
    is would be worse.
    """
    slots = max(1, config.WALLET_DEMO_SLOTS)
    equity = float(config.WALLET_DEMO_USD)
    floor = float(config.WALLET_MIN_USD) / slots
    cap = float(config.PAPER_NOTIONAL_USD)
    base = float(config.PAPER_NOTIONAL_USD)
    for r in returns:
        position = min(equity / slots, cap)
        equity += position * (r - _size_penalty(position, base, rate))
        if equity < floor:
            return 0.0, True
    return equity, False


@lru_cache(maxsize=64)
def _fee_shape(measured_at_usd: float, rate_str: str) -> tuple[float, float]:
    """The cost curve as (flat, priority_usd), solved once per rate.

    `costs()` builds Decimals, and calling it twice per step inside the wallet
    walk took the leaderboard from 3s to 30s — past every browser timeout, so
    the board simply did not load. The model is exactly linear in 1/size (a
    flat swap fee plus a priority fee fixed in SOL), so two evaluations pin it
    and the inner loop becomes float arithmetic:

        side(s) = flat + priority / s

    Verified against the model at four sizes, at SOL $100 and the current
    `BACKTEST_PRIORITY_FEE_QUOTE` (0.0001075 SOL a side): $100 0.611%,
    $50 0.622%, $25 0.643%, $10 0.708% a leg. The figures this docstring
    carried before — 0.705%, 0.909%, 1.318%, 2.546% — were measured when that
    fee was 0.002 SOL, twenty times too high, and they made every small size
    look far worse than it is. The live wallet's own network fee is smaller
    still: 14,500 lamports a round trip on 2026-09-17, about $0.0015.
    """
    rate = Decimal(rate_str)
    a, b = 100.0, 10.0
    sa = float(costs(Decimal(str(a)) / rate).side_fraction)
    sb = float(costs(Decimal(str(b)) / rate).side_fraction)
    priority = (sa - sb) / (1.0 / a - 1.0 / b)
    flat = sa - priority / a
    return flat, priority


def _size_penalty(position_usd: float, measured_at_usd: float,
                  rate: Decimal | None) -> float:
    """What a position of THIS size pays beyond what the measured one did.

    Every return handed to this walk was priced on a $100 order. A smaller
    order does not cost what a $100 order costs, because the priority fee is
    flat in SOL and its share grows as the order shrinks:

        $100  0.611% a leg    $50  0.622%    $25  0.643%    $10  0.708%

    Small at today's fee, and the correction matters most at $1-$2 a trade
    (+2.1% a round trip at $1). It was large when this was written, because
    the fee was then 0.002 SOL a side: charging $100 execution to a $10
    position understated the round trip by 3.68% per trade and turned the
    leaderboard's best arm from $88.84 into $121.04. Kept because the shape is
    right whatever the fee is, and the fee is a setting.

    Returned as the EXCESS over the size the returns were measured at, so a
    wallet whose position happens to be $100 pays nothing extra and the walk
    stays identical to what it was.
    """
    if rate is None or position_usd <= 0:
        return 0.0
    _flat, priority = _fee_shape(measured_at_usd, str(rate))
    # Only the priority term differs between sizes; the flat fee cancels.
    return 2.0 * (priority / position_usd - priority / measured_at_usd)


class HeldRow(BaseModel):
    """One closed trade of a fresh book, as if it had never been sold."""

    mint: str
    symbol: str | None = None
    opened_at: datetime
    closed_at: datetime | None = None
    #: What the book's wallet got back selling at its exit, for its ticket.
    sold_usd: Decimal | None = None
    #: The same coins never sold: what the pool pays for them NOW, after its
    #: fee, the router's cut and the sale's own price move. Null: pool unread.
    held_usd: Decimal | None = None
    #: The pool's total value now. A drained pool is why a held coin is worth
    #: nothing, and the row says so rather than printing a price nobody pays.
    depth_usd: Decimal | None = None


class FreshHeld(BaseModel):
    """A fresh book's closed trades if nothing had been sold, every pool read
    on-chain now (`sources.pool_now`, Helius). Cached `_HELD_TTL`."""

    book: str
    ticket_usd: Decimal
    capital_usd: Decimal
    read_at: datetime | None = None
    rows: list[HeldRow] = []
    sold_usd: Decimal = Decimal(0)
    held_usd: Decimal = Decimal(0)
    unreadable: int = 0
    #: A wallet of `capital_usd` that never sold could only ever buy its first
    #: capital / ticket trades: nothing sold, so nothing freed the money.
    wallet_trades: int = 0
    wallet_held_usd: Decimal = Decimal(0)


#: Every pool read costs two Helius calls; the page polls every two minutes.
_HELD: dict[str, tuple[datetime, FreshHeld]] = {}
#: One on-chain sweep at a time, whichever book asked for it.
_HELD_LOCK = asyncio.Lock()
_HELD_TTL = timedelta(minutes=2)
#: Newest trades read per refresh (the wallet's first trades always are).
# ponytail: a cap, not paging; page the list once a book outgrows it.
_HELD_MAX = 60


def held_value(base: int, quote: int, base_decimals: int, quote_decimals: int,
               tokens: Decimal, sol_usd: Decimal) -> tuple[Decimal, Decimal] | None:
    """(dollars a sale of `tokens` gets now, pool's total value now), from the
    pool's own vault balances. The sale is the constant product over the SOL
    actually in the vault — the virtual quote is not money anyone can take out
    of a drained pool — less the pool's fee tier and the router's."""
    if base <= 0 or quote < 0 or tokens <= 0:
        return None
    b = Decimal(base).scaleb(-base_decimals)
    q = Decimal(quote).scaleb(-quote_decimals)
    fee = Decimal(config.pool_fee_bps(q / b) + config.ROUTER_FEE_BPS) / 10_000
    return q * tokens / (b + tokens) * (1 - fee) * sol_usd, 2 * q * sol_usd


async def _refresh_held(book: str) -> None:
    """Re-read a held book behind whoever asked, on a session of its own."""
    from app.db.session import SessionFactory

    async with _HELD_LOCK:
        try:
            async with SessionFactory() as session:
                _HELD.pop(book, None)          # take the reading, not the cache
                await fresh_held(book=book, db=session)
        except Exception as exc:
            logger.info("graduation_held_refresh_failed", book=book,
                        error=type(exc).__name__)


@router.get("/fresh/held", response_model=FreshHeld)
async def fresh_held(book: str = "", db: AsyncSession = Depends(get_db)) -> FreshHeld:
    """What a fresh book's closed coins would be worth now, never sold.

    `book` defaults to the first fresh book rather than being required: a
    mandatory query parameter answers 422 to a bare request, which
    `test_every_route_reaches_the_endpoint_it_names` refuses for exactly the
    reason it was written - a route nobody can call without reading the source.
    """
    import asyncio

    from app.labs.graduation import sources
    from app.labs.graduation.tournament import graduation_pool

    specs = {s.book: s for s in config.FRESH_BOOKS}
    spec = (config.FRESH_BOOKS[0] if not book and config.FRESH_BOOKS
            else specs.get(book))
    if spec is None:
        raise HTTPException(status_code=404, detail="no such fresh book")
    book = spec.book
    out = FreshHeld(book=book, ticket_usd=spec.ticket_usd, capital_usd=spec.capital_usd)
    if not config.enabled():
        return out
    now = datetime.now(UTC)
    hit = _HELD.get(book)
    if hit is not None:
        # Stale while it refreshes, as `returns` is: this one reads up to sixty
        # pools on-chain and took 19.5s cold, which is 19.5s of a viewer's life
        # every two minutes.
        if now - hit[0] >= _HELD_TTL and not _HELD_LOCK.locked():
            _spawn(_refresh_held(book))
        return hit[1]
    tickets = int(spec.capital_usd / spec.ticket_usd)
    paper = await _paper(db, book=spec.book, limit=None, ticket=float(spec.ticket_usd),
                         split=tickets, since=spec.start)
    funded = sorted((r for r in paper.closed_trades if r.size_funded),
                    key=lambda r: r.opened_at)
    first = funded[:tickets]
    rows = first + [r for r in funded[-_HELD_MAX:] if r not in first]
    held_tokens = {m: t * spec.ticket_usd / n for m, t, n in (await db.execute(
        select(GradPaperPosition.mint, GradPaperPosition.tokens,
               GradPaperPosition.notional_usd)
        .where(GradPaperPosition.book == spec.book,
               GradPaperPosition.mint.in_([r.mint for r in rows])))).all() if n}
    sol = await db.scalar(
        select(GradPostgradSample.price_usd / GradPostgradSample.price_native)
        # A USDC-quoted pool reads 1.00 here, not SOL's price (2026-10-23:
        # Karthik Lab's days were valued at $1 a SOL).
        .where(GradPostgradSample.price_usd > 0, GradPostgradSample.price_native > 0,
               (GradPostgradSample.price_usd / GradPostgradSample.price_native)
               .between(config.SOL_USD_MIN, config.SOL_USD_MAX))
        .order_by(GradPostgradSample.ts.desc()).limit(1))
    gate = asyncio.Semaphore(16)

    async def read(mint: str) -> Any:
        pool = graduation_pool(mint)
        async with gate:
            try:
                return await sources.pool_now(mint, pool) if pool else None
            except Exception:  # an unreadable pool is a row, not an outage
                return None

    helds = await asyncio.gather(*(read(r.mint) for r in rows))
    cents = Decimal("0.01")
    for r, held in zip(rows, helds, strict=True):
        got = None
        if (held is not None and sol and held.base is not None and held.quote is not None
                and held.quote_mint == config.WSOL_MINT and r.mint in held_tokens):
            got = held_value(held.base, held.quote, held.base_decimals,
                             held.quote_decimals, held_tokens[r.mint], Decimal(str(sol)))
        sold = (spec.ticket_usd + r.size_pnl_usd) if r.size_pnl_usd is not None else None
        out.rows.append(HeldRow(
            mint=r.mint, symbol=r.symbol, opened_at=r.opened_at, closed_at=r.closed_at,
            sold_usd=None if sold is None else sold.quantize(cents),
            held_usd=None if got is None else got[0].quantize(cents),
            depth_usd=None if got is None else got[1].quantize(Decimal(1))))
    readable = [r for r in out.rows if r.held_usd is not None and r.sold_usd is not None]
    out.sold_usd = sum((r.sold_usd for r in readable), Decimal(0))
    out.held_usd = sum((r.held_usd for r in readable), Decimal(0))
    out.unreadable = len(out.rows) - len(readable)
    wallet = [r for r in out.rows[:len(first)] if r.held_usd is not None]
    out.wallet_trades = len(wallet)
    out.wallet_held_usd = sum((r.held_usd for r in wallet), Decimal(0))
    out.rows.sort(key=lambda r: r.opened_at, reverse=True)
    out.read_at = now
    _HELD[book] = (now, out)
    return out


#: The trade sizes Karthik's page compares, each on twice its size, as the
#: book itself runs $50 on $100 (Karthik, 2026-09-30: "$10 on $20, $20 on
#: $40, $25 on $50"; the small sizes sat on $100 before).
#: Karthik, 2026-10-03: "change size on all 1st table shud be 10x like below
#: table" -- both tables now run each size on ten times its size.
#: 2026-10-08: six times (Karthik: "change karthik lab to 6x"). Five times
#: from 2026-10-22 (Karthik: "fix this too as 1:5 ratio").
KARTHIK_WHATIF_RATIO = 5
KARTHIK_WHATIF_SIZES = tuple((t, KARTHIK_WHATIF_RATIO * t) for t in (10, 20, 25, 50, 100, 200))
#: (A second, from-1-Oct table went on 2026-10-04: the book itself starts on
#: 1 Oct now, so it would repeat this one.)
#: The pool floors across the page's grid (Karthik, 2026-09-27).
#: Karthik, 2026-09-30: "remove 25k 50k ... 300k 500k", keep 200k.
#: Each column is (at least, under); None = no upper bound. Karthik,
#: 2026-10-03: the $100k-$150k band beside $75k, the best pool size since
#: 18 Sep by every graduation's 5-minute return. Karthik, 2026-10-20: "remove
#: 25k, keep the rest" (the book starts at $50k).
KARTHIK_GRID_COLUMNS = ((40_000, None), (50_000, None), (75_000, None),
                        (100_000, 150_000), (100_000, None), (150_000, None),
                        (200_000, None))
#: The $25k+ and $50k+ columns (Karthik, 2026-10-03: "add 50k pool too",
#: then "add 25k+ pool before 50k+ pool") need his rule on the $25-75k pools:
#: these arms, seeded by replay (Q50 before 26 Sep, Q25 before 3 Oct).
KARTHIK_BAND_BOOKS = ("KARTHIK_Q25_5M", "KARTHIK_Q50_5M")


#: Coins whose creator launched another coin before them (the real wallets'
#: CREATOR_LAUNCHED_BEFORE, one query for the whole book).
_REPEAT_CREATOR_SQL = text("""
    select d.mint_address from discovered_tokens d
    where d.mint_address = any(:m) and exists (
        select 1 from discovered_tokens d2
        where d2.creator_address = d.creator_address
          and d2.block_time < d.block_time and d2.mint_address <> d.mint_address)
""")

#: What the main wallet did with each coin: bought it, or the reason it did not.
_REAL_DID_SQL = text("""
    select i.mint_address, i.state, i.failure_reason, p.id is not null as bought
    from real_wallet_live_intents i
    left join real_wallet_positions p
      on p.mint_address = i.mint_address and p.wallet_public_key = i.wallet_public_key
    where i.side = 'BUY' and i.wallet_public_key = :w and i.mint_address = any(:m)
""")


def _real_status(state: str | None, failure: str | None,
                 bought: bool) -> dict[str, str | None]:
    """A trade's real-wallet tag for the page, in plain words."""
    if bought:
        return {"status": "bought", "why": None}
    why = failure or state or "not sent"
    if why.startswith("safety:CREATOR_LAUNCHED_BEFORE"):
        why = "creator launched before"
    elif why.startswith("safety:"):
        why = "safety check: " + why.removeprefix("safety:").lower().replace("_", " ")
    elif why.startswith("guard:"):
        why = "order guard"
    return {"status": "skipped", "why": why}


async def _real_did(db: AsyncSession, rows: Sequence[Any], member: str | None = None
                    ) -> tuple[dict[str, dict[str, str | None]], datetime]:
    """Since the main wallet's current Start: what it did with each of the
    book's coins (2026-10-05). A tag, never a figure the book rests on, so an
    unreadable wallet record leaves the trades untagged rather than failing
    the page."""
    never = datetime.max.replace(tzinfo=UTC)
    try:
        from app.core.config import settings as app_settings
        from app.real_wallet.autotrade import AutotradeSwitchService

        if member:      # a user wallet's own trades (Karthik, 2026-10-31: Pump Catcher = USER 1)
            from app.real_wallet import family_wallets, user1_view

            started, owner = user1_view.SINCE, (family_wallets.address(member) or "")
        else:
            started = (await AutotradeSwitchService(db).state()).started_at or never
            owner = app_settings.REAL_WALLET_PUBLIC_KEY.strip()
        recent = [r.mint for r in rows if r.opened_at >= started]
        real: dict[str, dict[str, str | None]] = {}
        if owner and recent:
            for mint, state, failure, bought in (await db.execute(
                    _REAL_DID_SQL, {"w": owner, "m": recent})).all():
                real[mint] = _real_status(state, failure, bool(bought))
            for m in recent:
                real.setdefault(m, {
                    "status": "skipped", "why": "not tried (wallet busy, off or out of cash)"})
        return real, started
    except Exception:  # a tag is never worth the page
        logger.warning("karthik_real_tags_unread", exc_info=True)
        return {}, never


def _opened_order(row: Any) -> tuple[datetime, str]:
    """Open time, then mint. Replayed rows share their sample's timestamp, so
    two coins can open in the same instant; one trade at a time takes the
    first, and without the mint the database's row order decided which --
    the book's figures moved between two reads of the same data (2026-10-03).
    """
    return (row.opened_at, row.mint)




def _karthik_line(rows: Sequence[Any], sol: Decimal | None, *, size: float,
                  capital: float, cents: Decimal,
                  tickets: Sequence[float] | None = None,
                  loss_streak_limit: int = 0, cooldown_minutes: int = 0) -> dict[str, Any]:
    """One way of trading the book: the book's own walk (`_funded_walk`) over
    these rows, so skips, pool impact at that size and the cash limit are all
    the real book's."""
    w = _funded_walk([(r.opened_at, r.closed_at, float(r.net_return),
                       float(r.impact_open or 0), float(r.impact_close or 0))
                      for r in rows], sol, ticket=size, start=capital, tickets=tickets,
                     loss_streak_limit=loss_streak_limit, cooldown_minutes=cooldown_minutes)
    took = [(r, m) for r, m in zip(rows, w.pnl, strict=True) if m is not None]
    return {
        "balance_usd": Decimal(str(w.cash)).quantize(cents),
        "pnl_usd": Decimal(str(w.cash - capital)).quantize(cents),
        "pnl_pct": (Decimal(str(100 * (w.cash - capital) / capital)).quantize(cents)
                    if capital else Decimal(0)),
        "trades": w.funded,
        "skipped": w.skipped,
        "paused": w.paused,
        "wins": sum(1 for _, m in took if m > 0),
        "rugs": sum(1 for r, _ in took
                    if float(r.net_return) <= float(config.OPERATOR_RUG_MOVE)),
        "lowest_usd": Decimal(str(w.low)).quantize(cents),
        # How many of the trades taken were rebuilt by replay, not taken live.
        "replayed": sum(1 for r, _ in took
                        if getattr(r, "close_reason", None) == "replayed"),
    }


#: Karthik, 2026-10-20: "if we used 3 user wallets with 500$ each": each wallet
#: stakes exactly what the lab stakes, every wallet in every coin one after
#: another, the later ones paying the queue's impact. 2026-10-24: "show profit
#: of all wallets wat if we have 2, 3, 4 user wallets etc upto 10 in one big box
#: and also show day 30 expected value" -- one row per count, $300 each.
FAMILY_START, FAMILY_MAX = 300.0, 10
FAMILY_DAYS = 30


def _wallet_run(rows: Sequence[Any], buys_before: dict, sol: Decimal | None,
                n: int, start_usd: float = FAMILY_START,
                share: float = 0.0, share_max: float = 0.0,
                per_coin: int = 0) -> list[dict[str, Any]]:
    """`n` user wallets of `FAMILY_START` on the book's trades: each wallet's
    profit, in the order the queue reaches them (USER 1 buys first). `share` >
    0 stakes that share of each wallet's own balance, at most `share_max`.
    `per_coin` > 0 lets only that many wallets into one coin, always USER 1
    first: each later buyer pays the earlier ones' impact, and past ~7 the
    last wallet's buy costs more than the move (Karthik, 2026-10-28)."""
    from app.labs.graduation import pool_lab as pl

    wallets = [pl.Wallet(f"USER {i}", cash=start_usd, low=start_usd) for i in range(1, n + 1)]
    rugs = {w.name: 0 for w in wallets}
    base = float(config.PAPER_NOTIONAL_USD)
    for r in sorted(rows, key=_opened_order):
        flat = config.karthik_ticket(r.liq_open_usd, buys_before.get(r.id))
        for w in wallets:
            w.settle_until(r.opened_at)

        def stake_of(w: Any) -> float:
            return (min(share_max, share * (w.cash + sum(h[2] for h in w.held)))
                    if share else flat)
        ready = sorted((w for w in wallets if w.cash >= stake_of(w)), key=lambda w: (w.last_buy, w.name))
        if per_coin:
            ready = sorted(ready, key=lambda w: int(w.name.split()[1]))[:per_coin]
        for place, w in enumerate(ready):
            stake = stake_of(w)
            k = pl.queue_k(place, stake)
            multiple = (pl.legs_multiple(float(r.net_return), (float(r.impact_open or 0),
                                         float(r.impact_close or 0)), k, k)
                        - _size_penalty(stake, base, sol))
            w.cash -= stake
            w.held.append((r.closed_at, multiple, stake))
            w.trades += 1
            w.last_buy = r.opened_at
            rugs[w.name] += float(r.net_return) <= float(config.OPERATOR_RUG_MOVE)
    for w in wallets:
        w.settle_until(datetime.max.replace(tzinfo=UTC))
    out = [{"pnl_usd": round(w.cash - start_usd, 2), "trades": w.trades, "rugs": rugs[w.name]}
           for w in wallets]
    return sorted(out, key=lambda x: -x["pnl_usd"])


def _wallet_counts(rows: Sequence[Any], buys_before: dict, sol: Decimal | None,
                   start: datetime, now: datetime,
                   start_usd: float = FAMILY_START,
                   share: float = 0.0, share_max: float = 0.0,
                   per_coin: int = 0) -> dict[str, Any]:
    """1 to `FAMILY_MAX` user wallets on the book's trades, now and at day 30.

    Day 30 is the pace so far carried forward: profit per elapsed day x 30.
    """
    elapsed = max((now - start).total_seconds() / 86400, 1.0)
    counts = []
    for n in range(1, FAMILY_MAX + 1):
        each = _wallet_run(rows, buys_before, sol, n, start_usd, share, share_max, per_coin)
        pnl = sum(w["pnl_usd"] for w in each)
        put_in = start_usd * n
        day30 = pnl / elapsed * FAMILY_DAYS
        counts.append({"wallets": n, "put_in_usd": put_in, "per_wallet": each,
                       "pnl_usd": round(pnl, 2), "balance_usd": round(put_in + pnl, 2),
                       "return_pct": round(100 * pnl / put_in, 1),
                       "day30_pnl_usd": round(day30, 2), "day30_balance_usd": round(put_in + day30, 2)})
    return {"start_usd": start_usd, "days_elapsed": round(elapsed, 1), "days_target": FAMILY_DAYS,
            "tickets_by_pool": [list(t) for t in config.KARTHIK_TICKETS_BY_POOL], "counts": counts,
            "share_pct": round(100 * share) or None, "share_max_usd": share_max or None,
            "per_coin": per_coin or None}


def _fresh_entry(row: Any) -> bool:
    """Bought within `config.MAX_ENTRY_AGE_S` of the coin graduating."""
    graduated = getattr(row, "graduated_at", None)
    if graduated is None:
        return False
    return (row.opened_at - graduated).total_seconds() <= config.MAX_ENTRY_AGE_S


def _pools_words() -> str:
    """The book's pool range in words: "$150k and up" or "$75k-$300k"."""
    lo, hi = config.KARTHIK_BOOK_POOLS
    short_hi, letters = config.KARTHIK_SHORT_NAME_POOL
    words = f"${lo // 1000}k and up" if hi is None else f"${lo // 1000}k-${hi // 1000}k"
    return f"{words} (names of {letters} letters or fewer below ${short_hi // 1000}k)"


def _karthik_whatif(rows: Sequence[Any], sol: Decimal | None, *, capital: float,
                    ticket: float, cents: Decimal,
                    small: Sequence[Any] = (),
                    stake: Callable[[Any], float] | None = None,
                    columns: Sequence[tuple[int, int | None]] = KARTHIK_GRID_COLUMNS) -> dict[str, Any]:
    """The book's rule at every trade size and every pool floor, one grid
    (Karthik, 2026-09-27; floors cut to $75k-$200k on 2026-09-30).

    Every cell is its own walk from the book's start, on the balance its size
    is paired with, buying every signal on the pools at or above its floor
    while a ticket's worth of its balance is free (2026-10-03; one at a time
    before): a floor that never spent on a shallow coin had the cash for the
    next deep one, so a cell is never the book's trades filtered afterwards. `rows` are the
    $75k+ signals his arm took; `small` is the same rule on $25-75k pools
    (`KARTHIK_BAND_BOOKS`). Nothing here changes what the book trades.

    `stake(row)` is the book's stake on a row per dollar of ticket: each size
    then stakes like the book, so the current size on the book's column IS
    the book (Karthik, 2026-10-16).
    """
    signals = sorted([*small, *rows], key=_opened_order)

    def cell(col: tuple[int, int | None], size: float, capital: float,
             since: datetime | None = None) -> dict[str, Any]:
        floor, cap = col
        sub = [r for r in signals if float(r.liq_open_usd or 0) >= floor
               and (cap is None or float(r.liq_open_usd or 0) < cap)
               and (since is None or r.opened_at >= since)]
        return _karthik_line(sub, sol, size=size, capital=capital, cents=cents,
                             tickets=[size * stake(r) for r in sub] if stake else None)

    lo, hi = config.KARTHIK_BOOK_POOLS
    return {
        "floors": [{"floor_usd": f, "cap_usd": c, "book": len(columns) == 1 or (hi is None and f == lo and c is None),
                    "replayed_below": len(columns) > 1 and f < 75_000} for f, c in columns],
        "sizes": [{"ticket_usd": t, "capital_usd": c,
                   # By trade size: on 5x no row carries the book's own balance.
                   "current": t == ticket,
                   "cells": [cell(col, float(t), float(c)) for col in columns]}
                  for t, c in KARTHIK_WHATIF_SIZES],
    }


def _mcaps(row: Any) -> dict[str, int | None]:
    """Market cap at the buy and at the sell (Karthik, 2026-10-11: "on closed
    trades i want to see entry and exit MCAP value"): the position's own price
    in SOL x SOL/USD at the buy x pump.fun's fixed supply. Matches
    DexScreener's FDV to within ~1%; the sell uses the buy's SOL price, minutes
    apart."""
    sol = float(row.sol_usd_at_open or 0)

    def cap(quote: Any) -> int | None:
        return round(float(quote) * sol * config.PUMP_SUPPLY) if quote and sol else None

    return {"mcap_open_usd": cap(row.open_quote), "mcap_close_usd": cap(row.close_quote)}


def _start_dates(rows: Sequence[Any], rate: Decimal | None, *, ticket: float, capital: float,
                 now: datetime, cents: Decimal,
                 ticket_of: Callable[[Any], float] | None = None,
                 loss_streak_limit: int = 0,
                 cooldown_minutes: int = 0,
                 share: float = 0.0, share_max: float = 0.0) -> list[dict[str, Any]]:
    """The same book started fresh at each Dubai midnight since its first trade,
    newest start first (Karthik, 2026-10-14: "show me profit if we started on
    2nd oct, then 3rd oct ... and keep updating"): only the trades from that
    midnight, walked from `capital` at `ticket` exactly as the book is."""
    if not rows:
        return []
    out: list[dict[str, Any]] = []
    day = (min(r.opened_at for r in rows) + DUBAI).replace(
        hour=0, minute=0, second=0, microsecond=0) - DUBAI
    rug = float(config.OPERATOR_RUG_MOVE)
    while day <= now:
        xs = [r for r in rows if r.opened_at >= day]
        w = _funded_walk([(r.opened_at, r.closed_at, float(r.net_return),
                           float(r.impact_open or 0), float(r.impact_close or 0)) for r in xs],
                         rate, ticket=ticket, start=capital,
                         tickets=[ticket_of(r) for r in xs] if ticket_of else None,
                         loss_streak_limit=loss_streak_limit,
                         cooldown_minutes=cooldown_minutes, share=share, share_max=share_max)
        took = [r for r, m in zip(xs, w.pnl, strict=True) if m is not None]
        out.append({"start": day, "days": round((now - day).total_seconds() / 86400, 1),
                    "balance_usd": Decimal(str(w.cash)).quantize(cents),
                    "pnl_usd": Decimal(str(w.cash - capital)).quantize(cents),
                    "lowest_usd": Decimal(str(w.low)).quantize(cents),
                    "trades": w.funded,
                    "rugs": sum(1 for r in took if float(r.net_return) <= rug)})
        day += timedelta(days=1)
    return list(reversed(out))


def _sol_of(row: Any, fallback: float) -> float:
    """SOL's dollar price when this trade was bought (the latest known if unrecorded)."""
    return float(getattr(row, "sol_usd_at_open", None) or 0) or fallback


def _in_sol(took: Sequence[tuple[Any, float]], capital: float,
            sol_now: float | None) -> dict[str, Any] | None:
    """The book as if its money had stayed in SOL (a real wallet's does): the
    start bought SOL at the first trade's price, each trade's profit landed in
    SOL at its own price, and the lot is valued at SOL's price now. So it rises
    and falls with SOL, which the dollar figures do not."""
    if not sol_now or not took:
        return None
    first = _sol_of(took[0][0], sol_now)
    start_sol = capital / first
    pnl_sol = sum(m / _sol_of(row, sol_now) for row, m in took)
    worth = (start_sol + pnl_sol) * sol_now
    return {"sol_usd_now": round(sol_now, 2), "sol_usd_at_start": round(first, 2),
            "capital_sol": round(start_sol, 4), "pnl_sol": round(pnl_sol, 4),
            "balance_sol": round(start_sol + pnl_sol, 4),
            "worth_usd_now": round(worth, 2), "pnl_usd_now": round(worth - capital, 2)}


def _karthik_days(took: Sequence[tuple[Any, float]], start: datetime,
                  capital: float, cents: Decimal, sol_now: float | None = None,
                  until: datetime | None = None) -> list[dict[str, Any]]:
    """One row per 24 hours since the book opened, newest first.

    A trade counts on the day it CLOSED, because that is when its money landed:
    a position opened at 23:59 and sold at 00:04 made its money in the second
    day, and splitting it would leave a day holding a cost with no proceeds.
    """
    out: list[dict[str, Any]] = []
    balance = capital
    # Up to now, or to the last trade if one closed later -- a day holding
    # trades must never be dropped for being in the future by a few seconds.
    now = datetime.now(UTC)
    end = max([now, *(row.closed_at for row, _ in took)]) if took else now
    if until is not None:                 # a closed month stops at its last day
        end = min(end, until)
    for n in range(1, 400):
        lo, hi = start + timedelta(days=n - 1), start + timedelta(days=n)
        if lo > end or (until is not None and lo >= until):
            break
        closed = [(row, m) for row, m in took if lo <= row.closed_at
                  and (row.closed_at < hi or (until is not None and hi >= until))]
        money = [m for _, m in closed]
        opened = balance
        balance += sum(money)
        out.append({
            "n": n,
            "from": lo,
            "to": hi,
            "running": hi > now,
            "trades": len(money),
            # Rugs that day, by the book's own line (Karthik, 2026-10-05:
            # "mention how many rugs on the daily profits box per day").
            "rugs": sum(1 for row, _ in closed
                        if float(row.net_return) <= float(config.OPERATOR_RUG_MOVE)),
            "pnl_usd": Decimal(str(sum(money))).quantize(cents),
            # Of the balance this day OPENED with, so the days multiply out to
            # the book's total rather than each being measured off a different
            # number.
            "pct": (Decimal(str(100 * sum(money) / opened)).quantize(cents)
                    if opened else Decimal(0)),
            "balance_usd": Decimal(str(balance)).quantize(cents),
            # The day's profit in SOL, each trade at SOL's price when it was
            # bought (Karthik, 2026-10-20: "show ... profits as per the SOL value").
            **({"pnl_sol": round(sum(m / _sol_of(row, sol_now) for row, m in closed), 4)}
               if sol_now else {}),
        })
    return list(reversed(out))


#: (computed at, summary). The homepage is public and anyone can reload it, so
#: its one live figure is served from memory for a minute rather than walking
#: the whole book on every visit.
_KARTHIK_PUBLIC: tuple[datetime, dict[str, Any]] | None = None
_KARTHIK_PUBLIC_TTL_S = 60


@router.get("/karthik/summary",
            summary="Karthik's Lab headline figures, for the public homepage")
async def karthik_summary(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The ONLY graduation-lab read the site-code gate lets through
    (`middleware.alpha_access.EXEMPT_EXACT_PATHS`), by the owner's choice on
    2026-09-24: Karthik's paper book, headline figures only. No trade list, no
    coins, no timings, and nothing from the real wallet."""
    global _KARTHIK_PUBLIC
    now = datetime.now(UTC)
    if (_KARTHIK_PUBLIC is not None
            and (now - _KARTHIK_PUBLIC[0]).total_seconds() < _KARTHIK_PUBLIC_TTL_S):
        return _KARTHIK_PUBLIC[1]
    book = await karthik_book(db)
    capital = float(book["capital_usd"])
    out = {k: book[k] for k in ("started_at", "judge_at", "capital_usd", "ticket_usd",
                                "balance_usd", "pnl_usd", "trades", "wins", "rugs")}
    # The same figure the lab page leads with (2026-10-20): the book's SOL at
    # SOL's price now, so the homepage and the lab never disagree.
    if s := book.get("in_sol"):
        out["balance_usd"] = Decimal(str(s["worth_usd_now"])).quantize(Decimal("0.01"))
        out["pnl_usd"] = Decimal(str(s["pnl_usd_now"])).quantize(Decimal("0.01"))
        out["sol_usd"] = s["sol_usd_now"]
    out["pnl_pct"] = (Decimal(str(100 * float(book["pnl_usd"]) / capital))
                      .quantize(Decimal("0.01")) if capital else Decimal(0))
    _KARTHIK_PUBLIC = (now, out)
    return out


async def _graduation_rugs(db: AsyncSession, since: datetime) -> dict[str, Any]:
    """Of every graduation since `since` whose first hour is over and has been
    judged (`scheduler.rugs_pass`): how many rugged, and how many were measured."""
    measured, rugged = (await db.execute(
        select(func.count().filter(GradRugVerdict.measured),
               func.count().filter(GradRugVerdict.rugged))
        .where(GradRugVerdict.graduated_at >= since))).one()
    return {"rugged": int(rugged or 0), "measured": int(measured or 0),
            "window_minutes": 60}


def _flows(took: list, rows: dict[str, GradTradeFlow]) -> dict[str, Any]:
    """The book's own trades: insiders' money against other traders', summed.
    Only coins already read on-chain count; `measured` says how many."""
    got = [rows[r.mint] for r, _ in took if r.mint in rows]
    total = lambda attr: str(sum((getattr(f, attr) for f in got), Decimal(0)))  # noqa: E731
    return {"trades": len(took), "measured": len(got),
            "insider_buy_usd": total("insider_buy_usd"),
            "insider_sell_usd": total("insider_sell_usd"),
            "other_buy_usd": total("other_buy_usd"),
            "other_sell_usd": total("other_sell_usd"),
            # Owners usually buy in one go at graduation — often most of the
            # pool's tokens (10,867 SOL on one coin) — which is what makes
            # many of these pools deep in the first place.
            "insider_bought_trades": sum(1 for f in got if f.insider_buy_usd > 0),
            "insider_sold_trades": sum(1 for f in got if f.insider_sell_usd > 0),
            "other_buyers": sum(f.other_buyers for f in got)}


#: SOL a pump.fun curve holds when it graduates: 30 virtual SOL in, 115 at
#: the 279.9M-virtual-token floor (`config` curve constants), so 85 real.
GRADUATION_SOL = 85
DUBAI = timedelta(hours=4)
#: Finished days never change, so each is worked out once per process.
_PUMPFUN_DAYS: dict[date, dict[str, Any]] = {}
_PUMPFUN_TODAY: tuple[datetime, dict[str, Any]] | None = None
_PUMPFUN_TODAY_TTL_S = 600

_PUMPFUN_DAY_SQL = text("""
    with fm as (
      select distinct on (mint) quote_reserve as sol from grad_first_minute
      where sol_quoted and migrated_at >= :a and migrated_at < :b
        and ts >= :a and ts < :b + interval '10 seconds'      -- the ts index
        and ts - migrated_at <= interval '10 seconds'
      order by mint, ts)
    select
      (select count(*) from grad_tokens
        where first_seen_at >= :a and first_seen_at < :b) as launches,
      count(m.mint) as graduations,
      coalesce(sum(p.liq), 0) as pools_usd,
      count(*) filter (where p.liq >= 40000) as pools_40k,
      (select avg(sol_usd_at_open) from grad_paper_positions
        where book = 'KARTHIK_QUIET_5M' and opened_at >= :a and opened_at < :b) as sol_usd,
      (select count(*) from fm) as fm_read,
      (select count(*) from fm where sol >= :big and sol < :top) as first_buy_big,
      (select count(*) from fm where sol >= :mid and sol < :big) as first_buy_mid
    from grad_migrations m
    left join lateral (
      select s.liquidity_usd as liq from grad_postgrad_samples s
      where s.mint = m.mint and s.source = 'dexscreener' and s.ts <= m.ts + interval '2 minutes'
      order by s.ts desc limit 1) p on true
    where m.ts >= :a and m.ts < :b
""")


#: A new pool's SOL in its first 10 seconds (Karthik, 2026-11-04: "yes add the
#: counter"). Every pool starts near 67 SOL; until 27 Oct hundreds a day got one
#: ~150 SOL buy in the graduation's own block (pool ~220-240 SOL), the coins
#: the lab's October profit came from. From 27 Oct that buy is ~60 SOL (pool
#: ~125-135 SOL). Pools past `FIRST_BUY_TOP_SOL` are a separate, unchanged
#: kind (mostly $1M+ pools the lab skips). The chain recorder starts 25 Oct;
#: earlier days read None.
FIRST_BUY_MID_SOL, FIRST_BUY_BIG_SOL, FIRST_BUY_TOP_SOL = 110, 190, 260
#: The days before the recorder (Karthik, 2026-11-04: "can u put that since 1st
#: oct?"): (big, small) ESTIMATED from 60 random graduations a day read on chain
#: (Helius, oldest first, the pool's SOL at 10 s), scaled to the day's count.
#: Checked against the recorder: 26 Oct 252/56 vs 237/41, 1 Nov 0/278 vs 3/253.
#: A day's estimate is good to about a third either way.
FIRST_BUY_ESTIMATED: dict[date, tuple[int, int]] = {
    date(2026, 10, 1): (420, 49),
    date(2026, 10, 2): (313, 104),
    date(2026, 10, 3): (309, 24),
    date(2026, 10, 4): (304, 0),
    date(2026, 10, 5): (350, 27),
    date(2026, 10, 6): (414, 73),
    date(2026, 10, 7): (369, 0),
    date(2026, 10, 8): (454, 45),
    date(2026, 10, 9): (189, 27),
    date(2026, 10, 10): (422, 26),
    date(2026, 10, 11): (470, 21),
    date(2026, 10, 12): (229, 23),
    date(2026, 10, 13): (211, 47),
    date(2026, 10, 14): (481, 0),
    date(2026, 10, 15): (232, 84),
    date(2026, 10, 16): (250, 58),
    date(2026, 10, 17): (344, 72),
    date(2026, 10, 18): (222, 0),
    date(2026, 10, 19): (105, 26),
    date(2026, 10, 20): (278, 93),
    date(2026, 10, 21): (429, 23),
    date(2026, 10, 22): (343, 21),
    date(2026, 10, 23): (231, 0),
    date(2026, 10, 24): (258, 37),
    date(2026, 10, 25): (282, 75),
}


async def _pumpfun_day(db: AsyncSession, day: date, sol_now: Decimal | None) -> dict[str, Any]:
    a = datetime(day.year, day.month, day.day, tzinfo=UTC) - DUBAI
    row = (await db.execute(_PUMPFUN_DAY_SQL, {"a": a, "b": a + timedelta(days=1),
                                               "big": FIRST_BUY_BIG_SOL, "mid": FIRST_BUY_MID_SOL,
                                               "top": FIRST_BUY_TOP_SOL})).one()
    sol = row.sol_usd or sol_now
    return {
        "day": day.isoformat(),
        "launches": int(row.launches),
        "graduations": int(row.graduations),
        "into_curves_usd": (None if sol is None else
                            str((Decimal(row.graduations * GRADUATION_SOL) * Decimal(sol))
                                .quantize(Decimal(1)))),
        "pools_usd": str(Decimal(row.pools_usd).quantize(Decimal(1))),
        "pools_40k": int(row.pools_40k),
        **({"first_buy_big": FIRST_BUY_ESTIMATED[day][0], "first_buy_mid": FIRST_BUY_ESTIMATED[day][1],
            "first_buy_estimated": True} if day in FIRST_BUY_ESTIMATED else
           {"first_buy_big": int(row.first_buy_big) if row.fm_read else None,
            "first_buy_mid": int(row.first_buy_mid) if row.fm_read else None}),
    }


#: The real wallet's rule buys pools from $75k, so a refused coin counts only
#: from there: a shallower one it would never have bought anyway.
PREVENTED_FLOOR_USD = 75_000
#: What one wallet stakes a trade, for the "saved" figure.
PREVENTED_TICKET_USD = Decimal(50)
#: Above this (100x in five minutes) an exit print is a broken price.
PREVENTED_MAX_MOVE = 100


@router.get("/rugs-prevented", summary="Rugs the real wallet's checks refused")
async def rugs_prevented(db: AsyncSession = Depends(get_db),
                         start: datetime | None = None) -> dict[str, Any]:
    """Karthik, 2026-10-02: "show this prevented rugs count". Every $75k+
    graduation the money checks refused (`GradOperator.blocked_reason`), the
    ones that rugged within five minutes (`rugged`), and what all of them
    together would have done to a $50-a-trade wallet — the winners it turned
    away included. Plus the rugs the quiet rule avoided: the baseline book
    against the quiet book, same coins, same days.

    With `start`, only from then (the real wallet page counts from the
    partnership's start, 2026-10-02)."""
    blocked = GradOperator.blocked_reason.is_not(None)
    deep = GradOperator.depth_usd >= PREVENTED_FLOOR_USD
    if start is not None:
        deep = deep & (GradOperator.entry_at >= start)
    move = GradOperator.exit_price_native / GradOperator.price_native - 1
    # A print over PREVENTED_MAX_MOVE in five minutes is a broken price, not a
    # trade (2026-10-10: one coin's exit read 56 million times its entry and
    # put "-$2,812,222,273" on the page). It still counts as refused.
    priced = GradOperator.exit_price_native.is_not(None) & (move <= PREVENTED_MAX_MOVE)
    refused, rugs, moved, since = (await db.execute(
        select(func.count().filter(blocked),
               func.count().filter(blocked, GradOperator.rugged.is_(True)),
               func.sum(move).filter(blocked, priced),
               func.min(GradOperator.entry_at).filter(blocked))
        .where(deep))).one()
    last = (await db.execute(
        select(GradOperator.entry_at, GradToken.symbol)
        .outerjoin(GradToken, GradToken.mint == GradOperator.mint)
        .where(deep, blocked, GradOperator.rugged.is_(True))
        .order_by(GradOperator.entry_at.desc()).limit(1))).first()
    quiet_start = await db.scalar(select(func.min(GradPaperPosition.opened_at))
                                  .where(GradPaperPosition.book == "BASE_75k_quiet_5m"))
    if quiet_start is not None and start is not None:
        quiet_start = max(quiet_start, start)
    by_book = dict((await db.execute(
        select(GradPaperPosition.book, func.count())
        .where(GradPaperPosition.book.in_(("BASE_75k_5m", "BASE_75k_quiet_5m")),
               GradPaperPosition.opened_at >= quiet_start,
               GradPaperPosition.closed_at.is_not(None),
               GradPaperPosition.excluded.is_(None),
               GradPaperPosition.net_return <= config.OPERATOR_RUG_MOVE)
        .group_by(GradPaperPosition.book))).all()) if quiet_start else {}
    return {
        "since": since.isoformat() if since else None,
        "refused": int(refused),
        "rugs_blocked": int(rugs),
        "saved_per_wallet_usd": str((-(Decimal(moved or 0)) * PREVENTED_TICKET_USD)
                                    .quantize(Decimal("0.01"))),
        "ticket_usd": str(PREVENTED_TICKET_USD),
        "last_rug": None if last is None else {"symbol": last.symbol,
                                               "at": last.entry_at.isoformat()},
        "quiet_rugs_avoided": max(0, by_book.get("BASE_75k_5m", 0)
                                  - by_book.get("BASE_75k_quiet_5m", 0)),
    }


@router.get("/karthik/pumpfun-days", summary="Money flowing into pump.fun, day by day")
async def pumpfun_days(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Every Dubai calendar day since Karthik's book opened (Karthik,
    2026-09-30): coins launched, coins that graduated, the SOL paid into the
    curves that graduated (85 each, at that day's SOL price), and the money in
    the new pools two minutes after graduating. Newest first. Launches and
    graduations are what this lab saw: an hour the server was down is missing.
    """
    global _PUMPFUN_TODAY
    now = datetime.now(UTC)
    spec = next(s for s in config.FRESH_BOOKS if s.book == "KARTHIK_QUIET_5M")
    first, today = (spec.start + DUBAI).date(), (now + DUBAI).date()
    sol_now = await db.scalar(
        select(GradPostgradSample.price_usd / GradPostgradSample.price_native)
        # A USDC-quoted pool reads 1.00 here, not SOL's price (2026-10-23:
        # Karthik Lab's days were valued at $1 a SOL).
        .where(GradPostgradSample.price_usd > 0, GradPostgradSample.price_native > 0,
               (GradPostgradSample.price_usd / GradPostgradSample.price_native)
               .between(config.SOL_USD_MIN, config.SOL_USD_MAX))
        .order_by(GradPostgradSample.ts.desc()).limit(1))
    days: list[dict[str, Any]] = []
    day = first
    while day <= today:
        if day == today:
            if _PUMPFUN_TODAY is None or _PUMPFUN_TODAY[1]["day"] != day.isoformat() or (
                    now - _PUMPFUN_TODAY[0]).total_seconds() >= _PUMPFUN_TODAY_TTL_S:
                _PUMPFUN_TODAY = (now, await _pumpfun_day(db, day, sol_now))
            days.append({**_PUMPFUN_TODAY[1], "running": True})
        else:
            if day not in _PUMPFUN_DAYS:
                _PUMPFUN_DAYS[day] = await _pumpfun_day(db, day, sol_now)
            days.append({**_PUMPFUN_DAYS[day], "running": False})
        day += timedelta(days=1)
    return {"graduation_sol": GRADUATION_SOL, "days": list(reversed(days))}



#: FLOOR TEST (Karthik, 2026-10-11: "yes start the comparison", after three
#: weak days of small-pool rugs). The book's own trades from this moment on,
#: re-weighted per variant at the book's stake: forward only, so nothing here is
#: chosen with hindsight. Since 1 Oct (hindsight) the plain $50k+ rule led:
#: +$435 vs +$329 ($55k), +$250 ($60k), +$343 (half size on $50-60k).
FLOOR_TEST_FROM = datetime(2026, 10, 11, 20, 0, tzinfo=UTC)   # 00:00 Dubai, 12 Oct
FLOOR_TEST = (
    ("today", "Today's rule: $40k+ (short names under $50k)", lambda pool: 1.0),
    ("floor50", "Floor $50k (the rule before 24 Oct)", lambda pool: 0.0 if pool < 50_000 else 1.0),
    ("floor60", "Floor $60k", lambda pool: 0.0 if pool < 60_000 else 1.0),
    ("half_small", "Half size on $40-50k", lambda pool: 0.5 if pool < 50_000 else 1.0),
)


def _floor_test(rows: Sequence[Any]) -> dict[str, Any]:
    fresh = [r for r in rows if r.opened_at >= FLOOR_TEST_FROM]
    out = []
    for key, label, weight in FLOOR_TEST:
        xs = [(weight(float(r.liq_open_usd or 0)), float(r.net_return)) for r in fresh]
        out.append({"key": key, "label": label,
                    "trades": sum(1 for k, _ in xs if k > 0),
                    "rugs": sum(1 for k, r in xs
                                if k > 0 and r <= float(config.OPERATOR_RUG_MOVE)),
                    "usd": round(sum(config.KARTHIK_TICKETS_BY_POOL[-1][1] * k * r for k, r in xs), 2)})
    return {"since": FLOOR_TEST_FROM, "lines": out}

async def _no_open_buy(db: AsyncSession, rows: Sequence[Any]) -> set[str]:
    """Mints whose pool was read and had no buy when it opened (`open_buys`).
    Unread or unchecked coins are kept."""
    from app.labs.graduation.models import GradOpenBuy
    from app.labs.graduation.open_buys import no_buy_at_open

    if not config.KARTHIK_SKIP_NO_OPEN_BUY or not rows:
        return set()
    found = (await db.scalars(select(GradOpenBuy).where(
        GradOpenBuy.mint.in_({r.mint for r in rows})))).all()
    return {f.mint for f in found if no_buy_at_open(f)}


async def _busy_if_big(db: AsyncSession, rows: Sequence[Any]) -> list[Any]:
    """Karthik's book less the big pools (`KARTHIK_BIG_POOL_USD`+) bought quiet:
    fewer than `KARTHIK_BIG_MIN_BUYS` buys in the 5 minutes before, or unread."""
    big = [r for r in rows if float(r.liq_open_usd or 0) >= config.KARTHIK_BIG_POOL_USD]
    if not big:
        return list(rows)
    buys = dict((await db.execute(_BUYS_BEFORE_SQL, {
        "ids": [p.id for p in big], "mints": [p.mint for p in big],
        "ats": [p.opened_at for p in big]})).all())
    return [r for r in rows if float(r.liq_open_usd or 0) < config.KARTHIK_BIG_POOL_USD
            or (buys.get(r.id) or 0) >= config.KARTHIK_BIG_MIN_BUYS]


def _unnamed_evening(row: Any) -> bool:
    """A coin with no name bought in `KARTHIK_SKIP_UNNAMED_DUBAI_HOURS` (Dubai)."""
    return config.unnamed_evening(row.symbol, row.opened_at)


def _without_bad_names(rows: Sequence[Any], skip_spaced: bool = True) -> tuple[list[Any], int, int, int]:
    """Karthik's book less a coin named like one of its own coins that closed at
    a rug's loss in the `KARTHIK_RUGGED_NAME_HOURS` before it (only rugs it
    actually took, closed before the buy), and less the blocked names."""
    from app.labs.graduation import pool_lab as pl

    window = timedelta(hours=config.KARTHIK_RUGGED_NAME_HOURS)
    rug = float(config.OPERATOR_RUG_MOVE)
    kept: list[Any] = []
    rugs: list[tuple[str, datetime]] = []
    rugged = blocked = spaced = 0
    for r in sorted(rows, key=_opened_order):
        key = pl.name_key(r.symbol)
        if key and key in config.KARTHIK_BLOCKED_NAMES:
            blocked += 1
            continue
        if skip_spaced and config.spaced_name(r.symbol):
            spaced += 1
            continue
        if (config.KARTHIK_LAB_RUGGED_NAME_BAN and key
                and any(k == key and r.opened_at - window < at < r.opened_at
                        for k, at in rugs)):
            rugged += 1
            continue
        kept.append(r)
        if float(r.net_return) <= rug and r.closed_at is not None:
            rugs.append((key, r.closed_at))
    return kept, rugged, blocked, spaced


#: The book takes ~2.4 s to build and every visitor and refresh rebuilt it;
#: held for a minute like the homepage's summary (audit, 2026-10-22).
_KARTHIK_BOOK: tuple[datetime, dict[str, Any]] | None = None


@router.get("/karthik", summary="Karthik's own $500 book, and its judge date")
async def karthik_book_cached(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    global _KARTHIK_BOOK
    now = datetime.now(UTC)
    if _KARTHIK_BOOK is None or (now - _KARTHIK_BOOK[0]).total_seconds() >= _KARTHIK_PUBLIC_TTL_S:
        _KARTHIK_BOOK = (now, await karthik_book(db))
    return _KARTHIK_BOOK[1]


_PUMP_BOOK: dict[str, tuple[datetime, dict[str, Any]]] = {}


def _dubai_month(month: str | None, now: datetime) -> tuple[datetime | None, datetime | None]:
    """A calendar month in Dubai time as UTC bounds: "2026-10", None for this
    month, "all" for no bounds."""
    if month == "all":
        return None, None
    y, m = (int(x) for x in month.split("-")) if month else ((now + DUBAI).year, (now + DUBAI).month)
    lo = datetime(y, m, 1, tzinfo=UTC) - DUBAI
    hi = datetime(y + m // 12, m % 12 + 1, 1, tzinfo=UTC) - DUBAI
    return lo, hi


@router.get("/karthik/pump-catcher",
            summary="Karthik Lab's trades sold at +30% or 10 minutes (Pump Catcher Lab)")
async def pump_catcher_book_cached(db: AsyncSession = Depends(get_db),
                                   month: str | None = None) -> dict[str, Any]:
    """One calendar month (Karthik, 2026-11-01: "wrap up ... inside oct box and
    start new for november"), each from its own $500; `month` is "2026-10",
    "all", or empty for this month."""
    if month and month != "all" and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise HTTPException(status_code=422, detail="month is YYYY-MM or all")
    now = datetime.now(UTC)
    since, until = _dubai_month(month, now)
    key = f"{since}|{until}"
    ttl = 86_400 if until and until <= now - timedelta(hours=1) else _KARTHIK_PUBLIC_TTL_S
    hit = _PUMP_BOOK.get(key)
    if hit is None or (now - hit[0]).total_seconds() >= ttl:
        _PUMP_BOOK[key] = hit = (now, await karthik_book(db, exit_rule="pump", since=since, until=until))
    return hit[1]


async def karthik_book(db: AsyncSession = Depends(get_db), exit_rule: str = "5m",
                       since: datetime | None = None, until: datetime | None = None) -> dict[str, Any]:
    """His book alone, with the two things a balance cannot say.

    `judge_at` is fixed in config and reported rather than computed, because a
    date that moves is not a judge. `without_best` is here because this arm's
    control made +$1,060 of which two coins were +429% and +527%: a reader
    seeing only the balance would be reading a lottery as a business.
    """
    from app.labs.graduation import pool_lab as pl
    spec = next((s for s in config.FRESH_BOOKS if s.book == "KARTHIK_QUIET_5M"), None)
    if spec is None:                                  # pragma: no cover
        raise HTTPException(status_code=404, detail="no such book")
    arm = next(a for a in ARMS if a.name == spec.book)
    rows = (await db.scalars(
        select(GradPaperPosition)
        .where(GradPaperPosition.book == spec.book,
               GradPaperPosition.closed_at.is_not(None),
               GradPaperPosition.excluded.is_(None),
               GradPaperPosition.net_return.is_not(None),
               GradPaperPosition.opened_at >= spec.start)
        .order_by(GradPaperPosition.opened_at))).all()
    sol = await db.scalar(
        select(GradPostgradSample.price_usd / GradPostgradSample.price_native)
        # A USDC-quoted pool reads 1.00 here, not SOL's price (2026-10-23:
        # Karthik Lab's days were valued at $1 a SOL).
        .where(GradPostgradSample.price_usd > 0, GradPostgradSample.price_native > 0,
               (GradPostgradSample.price_usd / GradPostgradSample.price_native)
               .between(config.SOL_USD_MIN, config.SOL_USD_MAX))
        .order_by(GradPostgradSample.ts.desc()).limit(1))
    # One trade at a time, from the first day (Karthik, 2026-09-25): chosen
    # after WOTF, which the rule would have let go because LESGO was still
    # held. Replayed from the start, so the days before it are a look back.
    # The two-minute entry guard (config.MAX_ENTRY_AGE_S, 2026-09-27), replayed
    # from day 1 on the book AND the grid: a coin bought more than two minutes
    # after it graduated, or of unknown age, never happened. EVO was 186s.
    rows = [r for r in rows if _fresh_entry(r)]
    # His rule on the $25-75k pools: the book reaches down to $50k, the grid
    # to $25k.
    small = [r for r in (await db.scalars(
        select(GradPaperPosition)
        .where(GradPaperPosition.book.in_(KARTHIK_BAND_BOOKS),
               GradPaperPosition.closed_at.is_not(None),
               GradPaperPosition.excluded.is_(None),
               GradPaperPosition.net_return.is_not(None),
               GradPaperPosition.opened_at >= spec.start,
               # Real-time trades only (Karthik, 2026-10-03: "i want to see
               # realistic profits"): the replayed rows bought nearly every
               # quiet coin, ~5x the live pace, at about a point a trade too
               # kind. So these pools count from the day their arm went live.
               GradPaperPosition.close_reason.is_distinct_from("replayed"))
        .order_by(GradPaperPosition.opened_at))).all() if _fresh_entry(r)]
    # Pump Catcher Lab (2026-10-24): the same trades, each sold at +30% or at
    # 10 minutes instead of at 5; positions not yet priced are still settling.
    pump: dict[str, Any] | None = None
    capital = spec.capital_usd          # Pump Catcher Lab has its own (2026-10-24)
    sizing: dict[str, float] = {}       # and its own trade size (2026-10-28)
    if exit_rule == "pump":
        from app.core.redis import init_redis
        from app.labs.graduation import pump_catcher

        priced = await pump_catcher.exits(await init_redis())
        before = len(rows) + len(small)
        rows, small = pump_catcher.reprice(rows, priced), pump_catcher.reprice(small, priced)
        capital = pump_catcher.CAPITAL
        pump = {"target_pct": round(100 * pump_catcher.TARGET), "hold_min": pump_catcher.HOLD_S // 60,
                "real_slip_pct": round(100 * pump_catcher.REAL_SLIP),
                "check_min": pump_catcher.CHECK_S // 60,
                "share_pct": round(100 * pump_catcher.SHARE), "share_max_usd": pump_catcher.SHARE_MAX,
                "priced": len(rows) + len(small), "settling": before - len(rows) - len(small),
                "skip_pools_usd": [[lo, None if hi == float("inf") else hi]
                                   for lo, hi in pump_catcher.SKIP_POOLS],
                "open_buy_ok": [pump_catcher.OPEN_BUY_OK_AGE_S, pump_catcher.OPEN_BUY_OK_POOL]}
        sizing = {"share": pump_catcher.SHARE, "share_max": pump_catcher.SHARE_MAX}
    # Every $75k+ signal his arm took: what the grid beside the book reads.
    signals = rows
    # The book counts only its pool range (KARTHIK_BOOK_POOLS, 2026-09-26).
    # Since 2026-10-03 it reaches below $75k, so it reads his $50-75k arm too.
    lo, hi = config.KARTHIK_BOOK_POOLS
    skip_lo, skip_hi = config.KARTHIK_SKIP_POOL_USD
    every = [r for r in sorted([*small, *signals], key=_opened_order)
             if config.karthik_book_pool(r.liq_open_usd, r.symbol)
             and not skip_lo <= float(r.liq_open_usd or 0) < skip_hi
             and not (config.KARTHIK_SKIP_AI_POOL_USD[0] <= float(r.liq_open_usd or 0)
                      < config.KARTHIK_SKIP_AI_POOL_USD[1] and pl.ai_name(r.symbol))
             and not (pump and pump_catcher.lab_skipped_pool(r.liq_open_usd))]
    # Repeat creators are bought again since 2026-10-06, here and on the real
    # wallets (Karthik: "remove repeat creator block from 50k pool ... assume we
    # had rule since day 1"): the block refused 57 coins, 54 winners, 1 rug.
    # As many at once as the balance allows (2026-10-03), not one at a time.
    # The crew of any coin that closed 30% or more down is refused from then
    # on (Karthik, 2026-10-10, `moneyblock.CREW`), replayed from day 1.
    rows = await moneyblock.without_crew(db, every, datetime.now(UTC))
    crewless = len(rows)
    rows = await _busy_if_big(db, rows)
    named = len(rows)
    rows = [r for r in rows if not _unnamed_evening(r)]
    unnamed_evening = named - len(rows)
    no_open_buy = await _no_open_buy(db, [*rows, *small, *signals])
    if pump:            # late or small coins are bought without one (2026-10-31)
        no_open_buy -= {r.mint for r in [*rows, *small, *signals] if pump_catcher.open_buy_waived(r)}
    opened = len(rows)
    rows = [r for r in rows if r.mint not in no_open_buy]
    no_open_buy_skipped = opened - len(rows)
    spaced_rule = not pump or pump_catcher.SKIP_SPACED
    rows, rugged_names, blocked_names, spaced_names = _without_bad_names(rows, spaced_rule)
    # One month only (2026-11-01): every rule above ran over the whole history,
    # so a month starts exactly as the running book would, then walks its own $500.
    start = max(since, spec.start) if since else spec.start
    end = min(until, datetime.now(UTC)) if until else datetime.now(UTC)
    inside = lambda r: start <= r.opened_at and (until is None or r.opened_at < until)  # noqa: E731
    rows = [r for r in rows if inside(r)]
    # From 1 Nov the Pump Catcher is the Dip Buy rule (Karthik, 2026-11-06: "apply
    # this rule from 1st Nov"). The lab only: the real wallets and USER 1 still
    # follow the old coins (`pump_feed`).
    new_rule = bool(pump) and start >= dip_buy.START
    if new_rule:
        from app.core.redis import init_redis

        rows = [r for r in await dip_buy.positions(await init_redis(), sol) if inside(r)]
        capital = Decimal(dip_buy.CAPITAL_USD)
        sizing = {"share": 1.0, "share_max": dip_buy.TICKET_USD}     # a flat $20, never more than the balance
    buys_before = dict((await db.execute(_BUYS_BEFORE_SQL, {
        "ids": [p.id for p in rows], "mints": [p.mint for p in rows],
        "ats": [p.opened_at for p in rows]})).all()) if rows and not new_rule else {}
    walk = _funded_walk(
        [(p.opened_at, p.closed_at, float(p.net_return),
          float(p.impact_open or 0), float(p.impact_close or 0)) for p in rows],
        sol, ticket=float(spec.ticket_usd), start=float(capital),
        tickets=[config.karthik_ticket(p.liq_open_usd, buys_before.get(p.id)) for p in rows],
        **sizing)
    # The size grid follows the book's rules too (Karthik, 2026-10-16: "fix this
    # in 50k pool lab as per new rules"): the book's skips on every pool size,
    # in the book's order, and each size staking like the book.
    grid = [r for r in sorted([*small, *signals], key=_opened_order)
            if (float(r.liq_open_usd or 0) >= config.KARTHIK_SHORT_NAME_POOL[0]
                or config.karthik_short_name(r.symbol))
            and not skip_lo <= float(r.liq_open_usd or 0) < skip_hi
            and not (config.KARTHIK_SKIP_AI_POOL_USD[0] <= float(r.liq_open_usd or 0)
                     < config.KARTHIK_SKIP_AI_POOL_USD[1] and pl.ai_name(r.symbol))
            and not (pump and pump_catcher.lab_skipped_pool(r.liq_open_usd))]
    grid = [r for r in await moneyblock.without_crew(db, grid, datetime.now(UTC))
            if not _unnamed_evening(r) and r.mint not in no_open_buy]
    grid = _without_bad_names(grid, spaced_rule)[0]
    grid = [r for r in await _busy_if_big(db, grid) if inside(r)]   # the book's big-pool rule, every column
    if new_rule:
        grid = rows
    grid_buys = dict((await db.execute(_BUYS_BEFORE_SQL, {
        "ids": [p.id for p in grid], "mints": [p.mint for p in grid],
        "ats": [p.opened_at for p in grid]})).all()) if grid and not new_rule else {}
    cents = Decimal("0.01")
    # EVERY FIGURE BELOW COUNTS THE SAME TRADES: the ones this $500 book could
    # actually fund. `walk.pnl` is aligned to `rows` and is None where the book
    # was already fully invested and had to skip. Counting wins and rugs over
    # all of `rows` while the balance counts only the funded ones put two
    # populations on one line -- it read "0 rugs of 11 trades, 12 wins" -- and
    # would have credited the book with dodging a rug it simply had no money
    # for, or blamed it for one it never bought.
    real, real_from = await _real_did(db, rows, "USER1" if pump else None)
    took = [(row, money) for row, money in zip(rows, walk.pnl, strict=True)
            if money is not None]
    pnl = [money for _, money in took]
    # What the coins the rules refused would have made, day by day (Karthik,
    # 2026-10-22: "show daily wise how much profit loss rejected coins would
    # made"): every $50k+ quiet signal the book's skips turned away, at the
    # book's own stake, as if there were always cash for it.
    kept_ids = {p.id for p in rows}
    refused = [r for r in sorted([*small, *signals], key=_opened_order)
               if config.karthik_book_pool(r.liq_open_usd, r.symbol) and r.id not in kept_ids and inside(r)
               and not new_rule]      # a different rule refuses nothing of the old one's
    refused_walk = _funded_walk(
        [(p.opened_at, p.closed_at, float(p.net_return),
          float(p.impact_open or 0), float(p.impact_close or 0)) for p in refused],
        sol, ticket=float(spec.ticket_usd), start=1e9,
        tickets=[config.karthik_ticket(p.liq_open_usd, None) for p in refused], **sizing)
    refused_took = [(row, money) for row, money in zip(refused, refused_walk.pnl, strict=True)
                    if money is not None]
    refused_days = _karthik_days(refused_took, start, 1e9, cents, until=until)

    def refused_day(row: Any) -> int | None:
        """The refused-coins box a coin sits in: the day it closed, the last
        box taking late closes, as `_karthik_days` counts it."""
        for d in refused_days:
            if d["from"] <= row.closed_at < d["to"]:
                return int(d["n"])
        return int(refused_days[-1]["n"]) if refused_days else None
    # Every pump.fun graduation seen since the book opened, bought or not, at
    # any pool size (Karthik, 2026-09-27: "doesnt matter we took trade or not").
    seen = await db.scalar(select(func.count()).select_from(GradMigration)
                           .where(GradMigration.ts >= start, GradMigration.ts < end))
    flow_rows = {f.mint: f for f in (await db.execute(
        select(GradTradeFlow).where(GradTradeFlow.mint.in_([r.mint for r, _ in took]))
    )).scalars().all()}
    out: dict[str, Any] = {
        "book": spec.book,
        "graduations_seen": int(seen or 0),
        # Of those, how many rugged in their first hour (Karthik, 2026-09-27).
        "graduations_rugged": await _graduation_rugs(db, start),
        # Who put money into the coins the book bought, graduation to its sell.
        "flows": _flows(took, flow_rows),
        "rule": (f"Quiet Small Pool and Dip Buy — at {dip_buy.QUIET_S} s, a {dip_buy.QUIET_POOL_SOL[0]:.0f}-"
                 f"{dip_buy.QUIET_POOL_SOL[1]:.0f} SOL pool nobody has sold into, out at +{dip_buy.QUIET_TARGET:.0%} or "
                 f"{dip_buy.QUIET_STOP:.0%}, else {dip_buy.QUIET_HOLD_S // 60}m; at {dip_buy.ENTRY_S} s, a coin "
                 f"{dip_buy.DIP_MIN:.0%}-{dip_buy.DIP_MAX:.0%} under its peak with a 1-{dip_buy.NAME_MAX} letter name, "
                 f"out at +{dip_buy.TARGET:.0%}, else {dip_buy.HOLD_S // 60}m")
        if new_rule else (("Pump Catcher — Karthik's coins" if pump else "Karthik's book")
                 + f" — every graduation with a {_pools_words()} pool that is "
                 f"still quiet (under {config.QUIET_MAX_POOL_TXS} trades) when it is bought, "
                 + (f"out at +{pump['target_pct']}%, at {pump['check_min']}m if down there, else {pump['hold_min']}m"
                    if pump else f"out at {arm.hold}m")),
        "pump_catcher": pump,
        # Which rule this month's trades are (2026-11-06): what the page explains.
        "dip_buy": {"since": dip_buy.START, "entry_s": dip_buy.ENTRY_S,
                    "dip_pct": [round(100 * dip_buy.DIP_MIN), round(100 * dip_buy.DIP_MAX)],
                    "name_max": dip_buy.NAME_MAX, "hold_min": dip_buy.HOLD_S // 60,
                    "target_pct": round(100 * dip_buy.TARGET),
                    "quiet": {"entry_s": dip_buy.QUIET_S, "pool_sol": list(dip_buy.QUIET_POOL_SOL),
                              "max_drop_pct": round(100 * dip_buy.QUIET_MAX_DROP),
                              "target_pct": round(100 * dip_buy.QUIET_TARGET), "stop_pct": round(100 * dip_buy.QUIET_STOP),
                              "hold_min": dip_buy.QUIET_HOLD_S // 60},
                    "by_rule": {k: {"trades": sum(1 for r, _ in took if r.rule == k),
                                    "pnl_usd": Decimal(str(sum(m for r, m in took if r.rule == k))).quantize(cents)}
                                for k in ("quiet", "dip")}} if new_rule else None,
        "real_wallet": "USER 1" if pump else "main wallet",
        "pools_usd": list(config.KARTHIK_BOOK_POOLS),
        "short_name_pool": list(config.KARTHIK_SHORT_NAME_POOL),
        "skip_pools_usd": list(config.KARTHIK_SKIP_POOL_USD),
        "skip_ai_pools_usd": list(config.KARTHIK_SKIP_AI_POOL_USD),
        "big_pool_usd": config.KARTHIK_BIG_POOL_USD, "big_min_buys": config.KARTHIK_BIG_MIN_BUYS,
        # What the page's rule book reads, so its words cannot drift from the rule.
        "max_entry_age_s": config.MAX_ENTRY_AGE_S,
        "max_entry_age_since": config.MAX_ENTRY_AGE_AT,
        "quiet_max_txs": config.QUIET_MAX_POOL_TXS,
        "pools_since": config.KARTHIK_BOOK_POOLS_AT,
        "floor_test": _floor_test(rows),
        # Three $500 user wallets on the same trades, month by month (2026-10-20).
        "wallet_counts": _wallet_counts(rows, buys_before, sol, start, end,
                                        float(capital) if pump else FAMILY_START, **sizing,
                                        per_coin=pump_catcher.WALLETS_PER_COIN if pump else 0),
        "start_dates": _start_dates(rows, sol, ticket=float(spec.ticket_usd),
                                    capital=float(capital),
                                    now=end - timedelta(seconds=1), cents=Decimal("0.01"),
                                    ticket_of=lambda r: config.karthik_ticket(
                                        r.liq_open_usd, buys_before.get(r.id)), **sizing),
        "hold_minutes": arm.hold,
        "started_at": start,
        "month_until": until,
        "judge_at": config.KARTHIK_JUDGE_AT,
        "resized_at": config.KARTHIK_RESIZED_AT,
        "previous_capital_usd": config.KARTHIK_PREVIOUS_SIZE[0],
        "previous_ticket_usd": config.KARTHIK_PREVIOUS_SIZE[1],
        "capital_usd": capital,
        "ticket_usd": spec.ticket_usd,
        "balance_usd": Decimal(str(walk.cash)).quantize(cents),
        "pnl_usd": Decimal(str(walk.cash - float(capital))).quantize(cents),
        "lowest_usd": Decimal(str(walk.low)).quantize(cents),
        "trades": walk.funded,
        "skipped": walk.skipped,
        # Signals let go because a trade was already open: none since the book
        # buys as many at once as the balance allows (2026-10-03).
        "busy_skipped": len(every) - crewless,
        "rugged_name_hours": (config.KARTHIK_RUGGED_NAME_HOURS
                              if config.KARTHIK_LAB_RUGGED_NAME_BAN else None),
        "rugged_name_skipped": rugged_names,
        "blocked_names": sorted(config.KARTHIK_BLOCKED_NAMES),
        "skip_spaced_names": config.KARTHIK_SKIP_SPACED_NAMES and spaced_rule,
        "spaced_name_skipped": spaced_names,
        "skip_unnamed_dubai_hours": (list(config.KARTHIK_SKIP_UNNAMED_DUBAI_HOURS)
                                     if config.KARTHIK_SKIP_UNNAMED_DUBAI_HOURS else None),
        "unnamed_evening_skipped": unnamed_evening,
        "skip_no_open_buy": config.KARTHIK_SKIP_NO_OPEN_BUY,
        "no_open_buy_skipped": no_open_buy_skipped,
        "tickets_by_pool": [list(t) for t in config.KARTHIK_TICKETS_BY_POOL],
        "quiet_stake": list(config.KARTHIK_QUIET_STAKE),
        "blocked_name_skipped": blocked_names,
        "one_at_a_time_since": None,
        "many_at_once_since": config.KARTHIK_MANY_AT_ONCE_AT,
        "wins": sum(1 for money in pnl if money > 0),
        "rugs": sum(1 for row, _ in took
                    if float(row.net_return) <= float(config.OPERATOR_RUG_MOVE)),
        # What is left without the single luckiest trade. On the arm this
        # copies, that one number is the difference between +$1,060 and about
        # $100 over the same trades.
        "without_best_usd": (Decimal(str(sum(pnl) - max(pnl, default=0.0)))
                             .quantize(cents) if pnl else Decimal(0)),
        # EACH 24 HOURS SINCE IT STARTED, not each calendar day: the book began
        # at noon, so calendar days would make its first and last days half
        # length and every comparison between them a lie.
        #
        # The percentage is of the balance the book HELD when that day opened,
        # which is what a day's return means. The figures above are percentages
        # of the starting $500, a different denominator for a different
        # question, so this one carries its own label on the page.
        "days": _karthik_days(took, start, float(capital), cents,
                              float(sol) if sol else None, until=until),
        "refused_days": [{k: d[k] for k in ("n", "running", "trades", "rugs", "pnl_usd")}
                         for d in refused_days],
        # Each refused coin, newest first, so a day's box opens onto its coins
        # (Karthik, 2026-11-03: "if i click on refused coins, it shud show all
        # trades inside the box").
        "refused_list": [{
            "day": refused_day(row), "symbol": row.symbol, "mint": row.mint,
            "opened_at": row.opened_at, "closed_at": row.closed_at,
            "pct": Decimal(str(100 * float(row.net_return))).quantize(cents),
            "pnl_usd": Decimal(str(money)).quantize(cents),
            "pool_usd": row.liq_open_usd, **_mcaps(row),
        } for row, money in reversed(refused_took)],
        "refused_pnl_usd": Decimal(str(sum(m for _, m in refused_took))).quantize(cents),
        "in_sol": _in_sol(took, float(capital), float(sol) if sol else None),
        # The same trades at other sizes, and on $150k+ pools only. A check,
        # shown beside the book; the book itself stays on its own rule.
        "whatif": _karthik_whatif(grid, sol, capital=float(capital),
                                  ticket=0.0 if sizing else float(spec.ticket_usd), cents=cents,
                                  stake=lambda r: config.karthik_ticket(
                                      r.liq_open_usd, grid_buys.get(r.id))
                                  / float(spec.ticket_usd),
                                  columns=((0, None),) if new_rule else KARTHIK_GRID_COLUMNS),
        # The rows the BOOK bought, with the money the book made on them --
        # not the arm's $100-notional figure, which is the same only while the
        # ticket is $100 and silently diverges the moment it is not.
        # EVERY trade the book took (Karthik, 2026-09-27: "not only 60"),
        # newest first, with the mint so the page can link each to the exchange.
        "trades_list": [{
            "symbol": row.symbol,
            "mint": row.mint,
            "opened_at": row.opened_at,
            "closed_at": row.closed_at,
            "pct": (Decimal(str(100 * float(row.net_return))).quantize(cents)),
            "pnl_usd": Decimal(str(money)).quantize(cents),
            "pool_usd": row.liq_open_usd,
            **_mcaps(row),
            "real": real.get(row.mint) if row.opened_at >= real_from else None,
        } for row, money in reversed(took)],
    }
    if new_rule:
        # Every table and the rule book read Dip Buy (Karthik, 2026-11-07: "change
        # all tables as per that"): the old rule's filters, its floor test and its
        # refused coins say nothing about these trades, and USER 1 did not trade them.
        out.update({
            "ticket_usd": Decimal(str(dip_buy.TICKET_USD)), "tickets_by_pool": [],
            "pump_catcher": {**out["pump_catcher"], "share_pct": None, "share_max_usd": None,
                             "target_pct": round(100 * dip_buy.TARGET),
                             "hold_min": dip_buy.HOLD_S // 60, "check_min": None, "skip_pools_usd": [],
                             "open_buy_ok": None, "priced": len(took), "settling": 0},
            "real_wallet": None, "floor_test": None,
            "refused_days": [], "refused_list": [], "refused_pnl_usd": Decimal(0),
            "pools_usd": None, "pools_since": None, "short_name_pool": None, "skip_pools_usd": None,
            "skip_ai_pools_usd": None, "big_pool_usd": None, "big_min_buys": None, "quiet_max_txs": None,
            "max_entry_age_s": None, "max_entry_age_since": None, "rugged_name_hours": None,
            "blocked_names": [], "skip_spaced_names": False, "skip_unnamed_dubai_hours": None,
            "skip_no_open_buy": False, "busy_skipped": 0, "no_open_buy_skipped": 0})
        for t in out["trades_list"]:
            t["real"] = None
        out["wallet_counts"] = {**out["wallet_counts"], "share_pct": None, "share_max_usd": None,
                                "tickets_by_pool": [[None, dip_buy.TICKET_USD]]}
    return out


@router.get("/tournament", response_model=Leaderboard)
async def tournament(db: AsyncSession = Depends(get_db)) -> Leaderboard:
    """The leaderboard. One grouped read, not fifty."""
    if not config.enabled():
        return Leaderboard()

    closed = (await db.execute(
        select(GradPaperPosition.book,
               func.count().label("trades"),
               func.count().filter(GradPaperPosition.pnl_usd > 0).label("wins"),
               func.coalesce(func.sum(GradPaperPosition.pnl_usd), 0).label("pnl"),
               func.coalesce(func.sum(GradPaperPosition.pnl_usd).filter(
                   GradPaperPosition.pnl_usd > 0), 0).label("gross_up"),
               func.coalesce(-func.sum(GradPaperPosition.pnl_usd).filter(
                   GradPaperPosition.pnl_usd < 0), 0).label("gross_down"),
               func.max(GradPaperPosition.pnl_usd).label("best"),
               func.avg(GradPaperPosition.net_return).label("mean"),
               func.min(GradPaperPosition.opened_at).label("first"),
               # The token's own move, before execution took its cut. The
               # difference between this and `mean` is the whole toll — fees
               # and impact together — and without it a losing arm cannot be
               # told apart from a winning arm that paid its edge away.
               func.avg(GradPaperPosition.close_quote
                        / GradPaperPosition.open_quote - 1).label("gross"))
        .where(GradPaperPosition.closed_at.is_not(None),
               GradPaperPosition.notional_usd > 0,
               GradPaperPosition.close_quote > 0,
               GradPaperPosition.open_quote > 0,
               # A restated trade that was never a graduation is shown on its
               # arm's panel and counted nowhere, here included.
               GradPaperPosition.excluded.is_(None))
        .group_by(GradPaperPosition.book))).all()
    stats = {r.book: r for r in closed}

    # Per-trade returns, for the projection band. Aggregates cannot give it:
    # the spread of thirty days depends on the SHAPE of an arm's returns, and
    # this market's shape is hundreds of small gains against a few wipeouts.
    # Bounded to a week. Unbounded this grows without limit, and a projection
    # built from month-old trades would be describing a market that has moved
    # on — the recent window is both cheaper and more honest.
    # ORDERED, because one consumer compounds them and compounding is not
    # commutative once a trade can take the account to zero.
    # SOL/USD, so the wallet can charge what ITS position size really costs.
    # Observed rather than fetched: the newest sample carrying both prices,
    # which keeps the figure inside the data the rest of the board trusts.
    sol_rate = await db.scalar(
        select(GradPostgradSample.price_usd / GradPostgradSample.price_native)
        .where(GradPostgradSample.price_usd > 0,
               GradPostgradSample.price_native > 0,
               # A USDC-quoted pool reads 1.00 here, not SOL's price (2026-10-23:
               # Karthik Lab's days were valued at $1 a SOL).
               (GradPostgradSample.price_usd / GradPostgradSample.price_native)
               .between(config.SOL_USD_MIN, config.SOL_USD_MAX))
        .order_by(GradPostgradSample.ts.desc()).limit(1))

    per_arm: dict[str, list[float]] = {}
    #: The same returns, grouped by the HOUR they closed in. Trades inside one
    #: hour are the same market, not independent draws, and the projection's
    #: uncertainty has to be measured between hours rather than between trades.
    per_arm_hourly: dict[str, dict[datetime, list[float]]] = {}
    #: Entry and exit times as well as the return, because whether an account
    #: could have HELD two trades at once is a fact about their overlap.
    per_arm_trades: dict[str, list[tuple[datetime, datetime, float, float, float]]] = {}
    for book, ret, closed_at, opened_at, i_open, i_close in (await db.execute(
            select(GradPaperPosition.book, GradPaperPosition.net_return,
                   GradPaperPosition.closed_at, GradPaperPosition.opened_at,
                   GradPaperPosition.impact_open, GradPaperPosition.impact_close)
            .where(GradPaperPosition.closed_at.is_not(None),
                   GradPaperPosition.closed_at >= datetime.now(UTC) - timedelta(days=7),
                   GradPaperPosition.notional_usd > 0,
                   GradPaperPosition.close_quote > 0,
                   # SOL-QUOTED ONLY. `sol_usd_at_open` is the pool's quote
                   # currency in dollars, stored at entry — 1.00 for a
                   # stablecoin pair. Those trades happened and their returns
                   # are right, but a SOL wallet could not have reached them in
                   # one hop, and the board claims it could. Filtered at read
                   # time rather than rewritten: the rows stay exactly as they
                   # closed, and lifting the band shows them again.
                   GradPaperPosition.sol_usd_at_open >= config.SOL_USD_MIN,
                   GradPaperPosition.sol_usd_at_open <= config.SOL_USD_MAX,
                   GradPaperPosition.net_return.is_not(None),
                   GradPaperPosition.excluded.is_(None))
            # In the order a wallet MEETS them: by entry, then by id. Ordered
            # by close, trades closed in the same tick came back in whatever
            # order the table gave, and the funded wallet — which takes one
            # and skips the other — read anywhere from $220 to $240 on the
            # same 225 trades.
            .order_by(GradPaperPosition.opened_at, GradPaperPosition.id))).all():
        per_arm.setdefault(book, []).append(float(ret))
        per_arm_trades.setdefault(book, []).append(
            (opened_at, closed_at, float(ret),
             float(i_open or 0), float(i_close or 0)))
        (per_arm_hourly.setdefault(book, {})
         .setdefault(closed_at.replace(minute=0, second=0, microsecond=0), [])
         .append(float(ret)))

    def wallet_100(returns: list[float]) -> tuple[Decimal, Decimal | None]:
        """A $100 account taking EVERY trade the arm made, one after another.

        `WALLET_DEMO_SLOTS` is 1, so each position is the whole account capped
        at `PAPER_NOTIONAL_USD` — the "ten positions of a tenth each" this
        docstring used to describe has not been the behaviour since the slot
        count changed, and the sentence outlived the code.

        It models no concurrency: overlapping trades are walked in sequence as
        though the account were free for all of them. That is deliberate and it
        is what makes this the number to COMPARE arms on — every arm is scored
        on every trade it made. `wallet_funded_usd` is the achievable twin.

        It stops at `WALLET_MIN_USD`, and that floor is load-bearing rather
        than tidy: without it a wallet reduced to a few dollars "recovers" on
        later winners it could never have placed — a test caught exactly that,
        compounding $2.65 back to nine figures.

        The returns are the tournament's, taken at $100 a position. A $10
        order pays a wider spread, so this is the optimistic reading of the
        smaller size; the sizing comparison that chose ten re-priced every
        trade properly, and ten won there too.
        """
        if not returns:
            return config.WALLET_DEMO_USD, None
        equity, _ = _wallet_walk(returns, sol_rate)
        return (Decimal(str(equity)).quantize(Decimal("0.01")),
                Decimal(str(min(returns) * 100)).quantize(Decimal("0.1")))
    open_now: dict[str, int] = {}
    unrealised: dict[str, Decimal] = {}
    for position in (await db.scalars(
            select(GradPaperPosition)
            .where(GradPaperPosition.closed_at.is_(None),
                   GradPaperPosition.notional_usd > 0,
                   GradPaperPosition.excluded.is_(None)))).all():
        open_now[position.book] = open_now.get(position.book, 0) + 1
        # Marked to the last recorded price, at the rate captured when the
        # position opened — the same arithmetic the closed rows use, so equity
        # does not change shape the moment a position closes.
        live = net_return(position, position.last_quote)
        if live is not None:
            unrealised[position.book] = (unrealised.get(position.book, Decimal(0))
                                         + position.notional_usd * live)
    # How long every arm has been running TOGETHER — the newest arm's first
    # trade, not the oldest arm's.
    #
    # It was `min(opened_at)` over every row ever written, so it counted from a
    # generation that has since been retired: the board read "running 35.9h"
    # on arms whose oldest trade was ninety minutes old. Scoping it to the
    # current arms was not enough either, because two of them are carried-over
    # A/B arms with months of history, which would report 36.9h for a board
    # whose newest twelve arms are two hours old.
    #
    # The newest arm's start is the honest figure because it is the only window
    # in which the board is a FAIR COMPARISON. Outside it the arms traded
    # different tokens in different markets, and comparing them there is the
    # error that made a 35-trade arm look like it beat a 166-trade one earlier
    # today.
    firsts = (await db.execute(
        select(func.min(GradPaperPosition.opened_at))
        .where(GradPaperPosition.book.in_([a.name for a in ARMS]))
        .group_by(GradPaperPosition.book))).scalars().all()
    started = max(firsts) if firsts else None
    hours = ((datetime.now(UTC) - started).total_seconds() / 3600
             if started else 0.0)

    global _PROJECTIONS
    fresh = (_PROJECTIONS is not None
             and datetime.now(UTC) - _PROJECTIONS[0] < _PROJECTION_TTL)
    cached: dict[str, dict[str, Any]] = _PROJECTIONS[1] if fresh and _PROJECTIONS else {}

    def project(returns: list[float], hours: float,
                hourly: dict[datetime, list[float]]) -> dict[str, Any]:
        """Thirty days of this arm, as an ACCOUNT rather than a running total.

        The previous version summed per-trade returns and reported bands like
        "-$140,681 from $1,000", which is not a pessimistic forecast — it is an
        impossible one. It kept funding $100 positions after the account was
        empty. An account that cannot pay for the next position stops, and the
        worst thirty days can therefore cost exactly the capital and no more.

        That barrier changes the upside too: a path wiped out on day three does
        not collect the other twenty-seven, so the median is not the mean of an
        unbounded sum.

        `P(ruin)` is the number that matters to anyone about to use real money,
        and the sum of per-trade returns cannot express it at all.

        Sampled in blocks of `PAPER_MAX_SLOTS`, because that is how the account
        actually moves — ten positions are open at once and resolve together —
        and the block sums are drawn once into a pool so the cost does not grow
        with a thirty-day horizon.
        """
        n = len(returns)
        if n < 10 or hours < 1.0:
            return {}
        # The arm's OWN elapsed time, not the board's.
        #
        # Every arm used to share the board clock, which was wrong the moment
        # arms started at different times — and became absurd when the clock
        # was narrowed to the window in which all arms are comparable: an arm
        # whose 190 trades span 37 hours had its rate computed over 3.7, so it
        # projected ten times the trades it takes and $330 from $100 in a day.
        rate = n / hours
        horizon = int(rate * 24 * 30)
        # Resampling the observed trades holds this arm's mean FIXED at the
        # sample mean, so the band answers "which tokens arrive" and silently
        # assumes the edge is real. After a day, the standard error of that
        # mean is usually larger than the mean — the dominant uncertainty is
        # whether there is an edge at all, and a band that omits it is the
        # confident half of the answer. Each path draws its own mean.
        # THE STANDARD ERROR, CLUSTERED BY HOUR.
        #
        # Measured between trades this was `pstdev(returns)/sqrt(n)`, which
        # treats 190 trades as 190 independent draws. They are not: trades
        # inside one hour are the same market moving, so the effective sample
        # is the number of HOURS, not the number of fills. The difference is
        # not cosmetic — with per-trade error a 14-hour arm reported a 30-day
        # band of $5,845 to $11,133 and a 0% chance of ever being wiped out,
        # which is a promise of eighty-fold with no downside.
        #
        # This is the same error, in a new place, as counting 2,223 trades
        # across 79 tokens as 2,223 observations.
        by_hour = [fmean(v) for v in hourly.values() if v] if hourly else []
        if len(by_hour) > 1:
            sem = pstdev(by_hour) / sqrt(len(by_hour))
        else:
            # Under two hours of history there is nothing to measure variation
            # between, and the per-trade figure would understate it. Refuse the
            # projection rather than print a confident one.
            return {}
        # Ten positions are open at once and resolve together, so a step is a
        # block of ten and the block sums are drawn ONCE into a pool. Walking
        # 9,000 individual trades 160 times per arm across fifty arms is 74
        # million iterations inside a web request; this is 148 thousand.
        block = max(1, config.WALLET_DEMO_SLOTS)
        pool = [sum(returns[random.randrange(n)] for _ in range(block))  # noqa: S311
                for _ in range(1024)]
        # A day, a week, a fortnight, a month — as step counts on the same
        # path. Each horizon walks a PREFIX of one drawn sequence rather than
        # being simulated separately, so the four cannot contradict each other:
        # a wallet that is dead at day one is dead at day thirty.
        # A HORIZON IS ONLY SHOWN IF THE DATA REACHES A TENTH OF THE WAY TO IT.
        #
        # Clustering the error by hour barely moved the band, and it should not
        # have: with fourteen hours of consistently positive trades, no honest
        # measure of SAMPLING error produces a negative month. The problem is
        # not the error model, it is that a month is fifty-one times the window
        # observed. Nothing in fourteen hours can speak about thirty days.
        #
        # A tenth is the limit, so: a day needs 2.4 hours behind it, a week
        # needs 17, a fortnight 36, a month 72. Horizons past that are left
        # blank until the history reaches them, which is the difference between
        # a projection and a wish.
        days = tuple(d for d in (1, 7, 15, 30) if hours * 10 >= d * 24)
        if not days:
            return {}
        cuts = {d: max(1, int(rate * 24 * d) // block) for d in days}
        longest = cuts[days[-1]]
        finals: dict[int, list[float]] = {d: [] for d in days}
        ruined = 0
        for _ in range(160):
            drift = random.gauss(0.0, sem) * block
            seq = [pool[random.randrange(1024)] + drift  # noqa: S311
                   for _ in range(longest)]
            for d in days:
                equity, dead = _wallet_walk(seq[:cuts[d]], sol_rate)
                finals[d].append(equity)
                if d == days[-1]:
                    ruined += dead
        for d in days:
            finals[d].sort()

        def at(d: int, p: float) -> Decimal:
            v = finals[d]
            return Decimal(str(v[int(p * (len(v) - 1))])).quantize(Decimal("0.01"))

        out: dict[str, Any] = {"projected_trades": horizon}
        for d, field in ((1, "1d"), (7, "1w"), (15, "15d"), (30, "30d")):
            if d in finals:
                out[f"projected_{field}_usd"] = at(d, 0.50)
        if 30 in finals:
            out["projected_30d_low"] = at(30, 0.05)
            out["projected_30d_high"] = at(30, 0.95)
        # Ruin is counted on the LONGEST horizon actually simulated, and the
        # page says which — a wipeout rate over a week is not a wipeout rate
        # over a month and must not be read as one.
        out["ruin_days"] = days[-1]
        out["ruin_pct"] = (Decimal(ruined) / Decimal(len(finals[days[-1]])) * 100
                           ).quantize(Decimal("0.1"))
        return out

    def row(arm) -> ArmRow:
        s = stats.get(arm.name)
        pf = top = mean = None
        gross = cost = None
        if s is not None and s.trades and s.gross is not None:
            gross = (Decimal(s.gross) * 100).quantize(Decimal("0.01"))
            if s.mean is not None:
                cost = (gross - (Decimal(s.mean) * 100)).quantize(Decimal("0.01"))
        if s is not None and s.trades:
            if s.gross_down > 0:
                pf = (Decimal(s.gross_up) / Decimal(s.gross_down)).quantize(Decimal("0.01"))
            if s.gross_up > 0 and s.best is not None and s.best > 0:
                top = (Decimal(s.best) / Decimal(s.gross_up)).quantize(Decimal("0.0001"))
            if s.mean is not None:
                mean = (Decimal(s.mean) * 100).quantize(Decimal("0.01"))
        # Hours since THIS arm's first trade. An arm added today must not
        # inherit the trade rate of one that has run since yesterday.
        first = s.first if s is not None else None
        arm_hours = ((datetime.now(UTC) - first).total_seconds() / 3600
                     if first else 0.0)
        open_pnl = unrealised.get(arm.name, Decimal(0)).quantize(Decimal("0.01"))
        wallet, worst = wallet_100(per_arm.get(arm.name, []))
        # ponytail: thirteen walks per arm per request, O(trades) each; move
        # them under `_PROJECTIONS` if the board ever slows.
        mine = per_arm_trades.get(arm.name, [])
        base = float(config.PAPER_NOTIONAL_USD)
        # (ticket, how many tickets the wallet holds), biggest ticket first.
        sizes = sorted([(float(t), 1) for t in config.WALLET_LARGER]
                       + [(base / n, n) for n in config.WALLET_SPLITS],
                       key=lambda size: -size[0]) if mine else [(base, 1)]
        walks = {(t, n): _funded_walk(mine, sol_rate, ticket=t, start=t * n)
                 for t, n in sizes}
        # By NAME, not by position: this unpacked five fields and broke the
        # whole board for fifteen minutes on 2026-09-17 when `Walk` grew a
        # sixth. Nothing here needs the tuple's shape.
        official = walks[(base, 1)]
        funded_usd = official.cash
        n_funded, n_skipped = official.funded, official.skipped
        funded_trades = official.took
        # The forecast now describes the SAME account as the column beside it.
        # Projecting the rule's trade rate onto a $100 wallet overstated by
        # exactly the trades that wallet could never have funded — 73 of 213
        # on the leading arm.
        funded_returns = [r for _, r in funded_trades]
        funded_hourly: dict[datetime, list[float]] = {}
        for closed_at, r in funded_trades:
            (funded_hourly.setdefault(
                closed_at.replace(minute=0, second=0, microsecond=0), [])
             .append(r))
        forecast = (cached.get(arm.name, {}) if fresh
                    else project(funded_returns, arm_hours, funded_hourly))
        realised = (Decimal(s.pnl) if s else Decimal(0)).quantize(Decimal("0.01"))
        return ArmRow(
            name=arm.name, note=arm.note, entry=arm.entry,
            entry_rule=arm.entry_rule, exit_rule=arm.exit_rule,
            hold_minutes=arm.hold,
            take_profit_x=arm.tp, trailing_pct=arm.trail, is_control=arm.is_control,
            trades=int(s.trades) if s else 0, wins=int(s.wins) if s else 0,
            realised_usd=realised,
            mean_pct=mean, gross_pct=gross, cost_pct=cost,
            profit_factor=pf, top_token_share=top,
            open_positions=int(open_now.get(arm.name, 0)),
            return_pct=((realised / config.PAPER_CAPITAL_USD * 100)
                        .quantize(Decimal("0.01"))
                        if config.PAPER_CAPITAL_USD else Decimal(0)),
            wallet_100_usd=wallet, worst_trade_pct=worst,
            wallet_funded_usd=Decimal(str(funded_usd)).quantize(Decimal("0.01")),
            trades_funded=n_funded, trades_skipped=n_skipped,
            splits=[SplitWallet(
                split=n,
                ticket_usd=Decimal(str(t)).quantize(Decimal("0.01")),
                start_usd=Decimal(str(t * n)).quantize(Decimal("0.01")),
                wallet_usd=Decimal(str(w.cash)).quantize(Decimal("0.01")),
                trades_funded=w.funded, trades_skipped=w.skipped,
                low_usd=Decimal(str(w.low)).quantize(Decimal("0.01")),
            ) for (t, n), w in walks.items() if mine],
            arm_hours=Decimal(str(arm_hours)).quantize(Decimal("0.1")),
            first_trade_at=first,
            unrealised_usd=open_pnl,
            equity_usd=(config.PAPER_CAPITAL_USD + realised + open_pnl
                        ).quantize(Decimal("0.01")),
            **forecast)

    # The A/B pair KEEPS TRADING and keeps its judge date; it just does not
    # appear on a leaderboard it is not competing in. Ranking a separate
    # experiment beside the arms is what made "delete the negative ones" the
    # obvious request — and ending a pre-registered experiment early destroys
    # the only property it has.
    rows = [row(a) for a in ARMS if not a.ab_experiment]
    if not fresh:
        _PROJECTIONS = (datetime.now(UTC), {
            r.name: {"projected_1d_usd": r.projected_1d_usd,
                     "projected_1w_usd": r.projected_1w_usd,
                     "projected_15d_usd": r.projected_15d_usd,
                     "projected_30d_usd": r.projected_30d_usd,
                     "projected_30d_low": r.projected_30d_low,
                     "projected_30d_high": r.projected_30d_high,
                     "projected_trades": r.projected_trades,
                     "ruin_pct": r.ruin_pct, "ruin_days": r.ruin_days}
            for r in rows if r.projected_30d_usd is not None})
    # Ranked on the WALLET, which is the money column the board shows. Ranking
    # on the $1,000 book's P&L put "#1" beside a number computed from a
    # different account, and the two can disagree: the book is additive, so it
    # rewards a big win on a dead arm that the wallet never recovers from.
    #
    # An arm that has not traded is not leading. Sorting on money alone ranks a
    # never-traded arm — still holding its full $100 — above every arm that has
    # taken a trade and lost, and the top fills with filters that have simply
    # not matched anything yet.
    # LIVE ARMS FIRST, then the dead, then whatever has not traded.
    #
    # A wiped arm stays on the board deliberately — deleting losers is how a
    # leaderboard becomes flattering by construction, and these rows carry the
    # day's most important finding: every one of them died to a single token
    # while holding the whole wallet. That is the cost of one slot, and it is
    # only visible because they are still here.
    #
    # It also fixes the leader: `leader` takes the first traded row, so without
    # this a wiped arm could be named leader on tie-breaks.
    # Ranked on the FUNDED wallet, because that is the column the board shows
    # and a board ranked by a figure a reader cannot see is the same defect as
    # a figure labelled as something it is not.
    #
    # The cost is real and worth stating: the funded walk skips trades the
    # account could not pay for, and WHICH ones it skips is timing rather than
    # skill. An arm that dodged its losers is flattered here, and one that
    # dodged its winners is punished. `wallet_100_usd` is still computed and
    # still on the API for exactly that comparison — it just no longer decides
    # the order while being invisible.
    rows.sort(key=lambda r: (r.trades > 0, r.wallet_funded_usd > 0,
                             r.wallet_funded_usd), reverse=True)
    traded = [r for r in rows if r.trades]
    control_rows = [r for r in rows if r.is_control]
    # In WALLET dollars, because that is the column the board now shows. As
    # realised P&L this stat contradicted the very dot beside it: the frontend
    # already marked "beats every random arm" on wallet value.
    band = max((r.wallet_funded_usd for r in control_rows if r.trades),
               default=None)
    best_control = next((r.name for r in control_rows
                         if band is not None and r.trades
                         and r.wallet_funded_usd == band), "")
    # ANY arm may lead, baselines included.
    #
    # This excluded controls, which was right when a control was a coin flip —
    # a dice roll cannot be "the winner" of anything. It became wrong the
    # moment the baseline stopped being a dice roll and started being a
    # strategy: on 2026-09-14 `FLOOR_3m` reached profit factor 4.24 against a
    # required 2.99 on 143 trades, the first arm in this lab ever to clear its
    # bar — and the board reported a SIX-trade band arm as the leader, because
    # the thing that was working had been classified as the control.
    #
    # A baseline that wins is the most useful result this lab can produce: it
    # means the edge is in the floor, not in anything clever layered on top.
    leader = next(iter(traded), None)
    # The no-selection arm: every graduation, no floor, no band. Every other
    # arm's population is a subset of its own, so it is what a baseline has to
    # beat when the baseline is itself the leader.
    naked = next((r for r in rows if r.entry == "all" and r.trades), None)

    restated = dict((await db.execute(
        select(GradPaperRestatement.reason, func.count())
        .join(GradPaperPosition,
              GradPaperPosition.id == GradPaperRestatement.position_id)
        .where(GradPaperPosition.book.in_([a.name for a in ARMS
                                           if not a.ab_experiment]))
        .group_by(GradPaperRestatement.reason))).all())
    rule = await db.scalar(select(func.max(GradPaperRestatement.rule)))
    rugged_usd = await db.scalar(
        select(func.coalesce(func.sum(GradPaperPosition.pnl_usd), 0))
        .where(GradPaperPosition.excluded == "rugged",
               GradPaperPosition.book.in_([a.name for a in ARMS
                                           if not a.ab_experiment])))

    blocked_n, blocked_usd = (await db.execute(
        select(func.count(), func.coalesce(func.sum(GradPaperPosition.pnl_usd), 0))
        .where(GradPaperPosition.excluded == moneyblock.EXCLUDED,
               GradPaperPosition.book.in_([a.name for a in ARMS
                                           if not a.ab_experiment])))).one()

    board = Leaderboard(
        restated_rule=rule or "",
        restated_trades=sum(restated.values()),
        restated_excluded=restated.get("not_graduation_pool", 0),
        restated_repriced=sum(v for k, v in restated.items()
                              if k not in ("fees", "not_graduation_pool")),
        restated_collapsed=restated.get("pool_collapsed", 0),
        restated_rugged_usd=Decimal(rugged_usd or 0).quantize(Decimal("0.01")),
        blocked_trades=blocked_n,
        blocked_pnl_usd=Decimal(blocked_usd or 0).quantize(Decimal("0.01")),
        fresh_books=[fresh_book(per_arm_trades.get(spec.book, []), sol_rate, spec)
                     for spec in config.FRESH_BOOKS],
        start_walks=start_walks(
            per_arm_trades.get(config.ROLLING_START.book, []), sol_rate,
            config.ROLLING_START, today=datetime.now(UTC).date()),
        rolling_book=config.ROLLING_START.book,
        rolling_capital_usd=config.ROLLING_START.capital_usd,
        rolling_ticket_usd=config.ROLLING_START.ticket_usd,
        rolling_last_day=config.ROLLING_START.last_day,
        running=config.paper_enabled(), started_at=started, arms=rows,
        controls=control_rows, control_band=band, best_control=best_control,
        leader=leader.name if leader else "",
        leader_beats_controls=bool(leader and leader.trades and band is not None
                                   and leader.wallet_funded_usd > band),
        min_trades=config.TOURNEY_MIN_TRADES,
        required_profit_factor=config.required_pf(
            leader.trades if leader else 0),
        max_token_share=config.TOURNEY_MAX_TOKEN_SHARE,
        total_trades=sum(r.trades for r in rows),
        notional_usd=config.PAPER_NOTIONAL_USD,
        capital_usd=config.PAPER_CAPITAL_USD,
        wallet_demo_usd=config.WALLET_DEMO_USD,
        wallet_demo_slots=config.WALLET_DEMO_SLOTS,
        hours_running=Decimal(str(round(hours, 1))),
    )
    board.fresh = board.fresh_books[0] if board.fresh_books else None
    if leader is None:
        board.verdict = (
            f"{len(traded)} arms have closed trades; none of them is a "
            "strategy arm yet." if traded else "No arm has closed a trade yet.")
        return board
    fails = []
    # A WHAT-IF IS NEVER CALLED. Trades on pools drained while they were open
    # are left out of these figures on the operator's instruction, and with
    # them out B3_198k_5m cleared every term below. It would not have with
    # them in: the gate certifies a strategy, and a strategy made those trades.
    rugged = await db.scalar(
        select(func.count()).select_from(GradPaperPosition)
        .where(GradPaperPosition.book == leader.name,
               GradPaperPosition.excluded == "rugged"))
    if rugged:
        fails.append(f"{rugged} trades on pools drained while they were open are "
                     f"left out of these figures as a what-if, and a winner is "
                     f"only called on every trade it made")
    need_pf = config.required_pf(leader.trades)
    board.required_profit_factor = need_pf
    if leader.trades < board.min_trades:
        fails.append(f"{leader.trades} trades, needs {board.min_trades}")
    if leader.profit_factor is None or leader.profit_factor < need_pf:
        fails.append(f"profit factor {leader.profit_factor or 0}, needs "
                     f"{need_pf} at {leader.trades} trades — that is what the "
                     f"luckiest of 42 noise arms reaches")
    if leader.top_token_share is not None and leader.top_token_share > board.max_token_share:
        fails.append(f"one token is {leader.top_token_share * 100:.0f}% of its profit, "
                     f"needs under {board.max_token_share * 100:.0f}%")
    if not control_rows:
        fails.append("THERE IS NO BASELINE — every FLOOR arm was retired, so a "
                     "profitable arm here cannot be told apart from a rising "
                     "market. Restoring one baseline restores the comparison")
    elif band is None:
        fails.append("no baseline arm has closed a trade yet, so there is "
                     "nothing to compare against")
    elif leader.is_control:
        # The leader IS the baseline. "Has not beaten the baseline" is a
        # sentence about nothing when the two are the same arm, so the term it
        # must clear instead is the arm that selects nothing at all.
        if naked is None:
            fails.append("the no-selection arm has not traded, so there is "
                         "nothing to compare a baseline against")
        elif leader.wallet_funded_usd <= naked.wallet_funded_usd:
            fails.append(f"is the baseline and has not beaten {naked.name}, "
                         f"which applies no filter at all "
                         f"(${naked.wallet_funded_usd} against "
                         f"${leader.wallet_funded_usd})")
        else:
            board.leader_beats_controls = True
    elif not board.leader_beats_controls:
        fails.append(f"has not beaten the baseline ({best_control}, "
                     f"${band} wallet against ${leader.wallet_funded_usd})")
    board.called = not fails
    board.verdict = ("CALLED: " + leader.name + " cleared every term."
                     + (" It is the BASELINE — the edge is the floor itself, "
                        "not a filter layered on it." if leader.is_control else "")
                     if board.called else
                     f"{leader.name} leads but is not called — " + "; ".join(fails))
    return board


# --- Shared by the Boost Lab and Karthik Lab's pages ---------------------------


async def _pool_rows(db: AsyncSession, books: Sequence[str], since: datetime,
                     floor: int, *, skip_repeat: bool = True) -> list[Any]:
    """Real-time closed rows of `books` from `since` on pools at or above
    `floor`, without repeat creators unless `skip_repeat` is False (the $50k
    books buy them again since 2026-10-06; the $10k book still skips them)."""
    rows = [r for r in (await db.scalars(
        select(GradPaperPosition)
        .where(GradPaperPosition.book.in_(books), GradPaperPosition.closed_at.is_not(None),
               GradPaperPosition.excluded.is_(None), GradPaperPosition.net_return.is_not(None),
               GradPaperPosition.opened_at >= since,
               GradPaperPosition.close_reason.is_distinct_from("replayed"))
        .order_by(GradPaperPosition.opened_at))).all()
        if _fresh_entry(r) and float(r.liq_open_usd or 0) >= floor]
    if rows and skip_repeat:
        repeat = set((await db.execute(
            _REPEAT_CREATOR_SQL, {"m": [r.mint for r in rows]})).scalars())
        rows = [r for r in rows if r.mint not in repeat]
    # One position per coin: several books can hold the same mint.
    seen: set[str] = set()
    return [r for r in sorted(rows, key=_opened_order)
            if not (r.mint in seen or seen.add(r.mint))]


#: Each position's pool sells at its buy: the last 5-minute count read before.
_SELLS_BEFORE_SQL = text("""
    select x.id, (select g.txns_m5_sells from grad_postgrad_samples g
                  where g.mint = x.mint and g.ts <= x.at and g.txns_m5_buys is not null
                  order by g.ts desc limit 1)
    from unnest(cast(:ids as uuid[]), cast(:mints as varchar[]),
                cast(:ats as timestamptz[])) as x(id, mint, at)
""")
#: Each position's pool buys at its buy: the last 5-minute count read before.
_BUYS_BEFORE_SQL = text("""
    select x.id, (select g.txns_m5_buys from grad_postgrad_samples g
                  where g.mint = x.mint and g.ts <= x.at and g.txns_m5_buys is not null
                  order by g.ts desc limit 1)
    from unnest(cast(:ids as uuid[]), cast(:mints as varchar[]),
                cast(:ats as timestamptz[])) as x(id, mint, at)
""")


@router.get("/steady-lab",
            summary="Steady Lab: two 30-minute rules, priced from recorded readings since 17 Sep")
async def steady_lab_view() -> dict[str, Any]:
    """What the job runner last built; "computing" until its first pass."""
    import json

    from app.core.redis import init_redis
    from app.labs.graduation import steady_lab

    raw = await (await init_redis()).get(steady_lab.KEY)
    if not raw:
        return {"computing": True, "start": steady_lab.START.isoformat()}
    b = json.loads(raw)
    b.pop("live", None)
    return b


@router.get("/steady-lab/trades", summary="Steady Lab: every trade of one Dubai month, newest first")
async def steady_lab_trades(month: Annotated[str, Query(pattern=r"^\d{4}-\d{2}$")]) -> dict[str, Any]:
    from app.core.redis import init_redis
    from app.labs.graduation import steady_lab

    return {"month": month, "trades": await steady_lab.month(await init_redis(), month)}


@router.get("/boost-lab",
            summary="Boost Lab: coins with a paid DexScreener profile or boosts, sold at 4m")
async def boost_lab_view() -> dict[str, Any]:
    """What the job runner last built; "computing" until its first pass."""
    import json

    from app.core.redis import init_redis
    from app.labs.graduation import boost_lab

    raw = await (await init_redis()).get(boost_lab.KEY)
    if not raw:
        return {"computing": True, "started_at": boost_lab.START,
                "backtest_from": boost_lab.FROM}
    return json.loads(raw)

