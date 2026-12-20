"""Steady Lab (Karthik, 2026-12-19: "i just want it profitable every month").

From the 1 Oct - 12 Dec hindsight search (~/Claude/memescope-research/best-strategy/weekly.py):

  A  "Calm big pool":  pool >= $40k at 3 min, <= 20 sells in the last 5 min -> buy at 3 min, sell at 30 min
  A+ the same, stricter: pool >= $75k and >= 80% buys

B "Mid pool" ($75k-150k at 45 s) was deleted on 2026-12-20 (Karthik: "delete b mid pool"): -$4,166 in
September, -$2,680 over 17 Sep - 19 Dec. Its trades stay in the saved days; nothing reads them.

Priced exactly as the search priced them, from the DexScreener readings the
graduation lab already records (`grad_postgrad_samples`), so the history from
1 Oct and the live days are the same calculation. A reading describes the
market FEED_LAG_S earlier, so the reading for "offset t" is the first one at
or after t + 27 s. Costs: 0.35% pool+protocol fee and ~0.2% network a side,
price impact ~100/pool_usd a side. A pool drained under 30% of its entry depth
is valued by the constant product; no reading at the exit counts as -90%.

Flat $50 a trade, no cash limit (ponytail: the search had none either; add a
cash queue if a book ever runs more than 10 trades at once for long).
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

KEY = "graduation:steady_lab:v1"
DAYS_KEY = "graduation:steady_lab:days:v1"      # hash: finished Dubai day -> its trades (never expires)
# 1 Oct: September (17-30) was shown until 2026-12-20, but its total rugs had been left out (see trade_return)
# and its raw readings are deleted, so it cannot be repriced.
START = date(2026, 10, 1)                       # first Dubai day
CAPITAL_USD, TICKET_USD = 1000.0, 50.0          # Karthik 2026-12-20 "revise the lab to 1000$" (was $500)
DUBAI = timedelta(hours=4)
LAG_S, EXIT_S = 27, 1800
BACKFILL_PER_PASS = 20                          # ~3 s a day: one pass stays well inside the task limit

BOOKS: dict[str, dict[str, Any]] = {
    "A": {"name": "Calm big pool", "entry_s": 180, "min_pool": 40_000, "max_sells": 20,
          "rule": "Pool $40k or more at 3 min and 20 sells or fewer so far: buy at 3 min, sell at 30 min."},
    # Karthik, 2026-12-19 "check more to get rid that worst day": 78 of A's 94 rugs were $40-75k pools, and
    # a pool still >= 80% buys at 3 min dodged most of the rest. History: worst day -$383 -> -$37, red days
    # -$1,507 -> -$108; 12-19 Dec -$121 -> -$29. Hindsight, so it runs beside A, not instead of it.
    "A+": {"name": "Calm big pool, strict", "entry_s": 180, "min_pool": 75_000, "max_sells": 20,
           "min_buy_share": 0.8,
           "rule": "As A, but pool $75k or more and at least 80% of the last 5 min's trades buys."},
}

_SQL = text("""
with g as (select mint, ts t0 from grad_migrations
           where pool = 'pump-amm' and ts >= :lo and ts < :hi)
select g.mint, (select symbol from grad_tokens t where t.mint = g.mint) symbol, g.t0, o.off,
       s.price_native, s.liquidity_usd, s.txns_m5_sells, s.txns_m5_buys
from g cross join unnest(array[180, 1800]) o(off)
cross join lateral (
    select * from grad_postgrad_samples p
    where p.mint = g.mint and p.source = 'dexscreener' and p.price_native > 0 and p.liquidity_usd > 0
      and p.ts >= g.t0 + make_interval(secs => o.off + 27)
      and p.ts <  g.t0 + make_interval(secs => o.off + 27 + greatest(60, o.off / 2))
    order by p.ts limit 1) s
""")


def trade_return(pe: float, le: float, px: float | None, lx: float | None) -> float | None:
    """The search's `returns()` for one coin; None = not tradeable (bad print)."""
    if px is None:
        return -0.9
    # Drained first. Until 2026-12-20 the bad-print check ran before this, and a pool drained to ~$0 has a price
    # under a thousandth of the entry: total rugs were left out instead of lost (86 coins in November alone;
    # 15 of 15 checked on chain were real). That hid every book's loss.
    if lx < 0.3 * le and px / pe < 20:
        r = (lx / le) ** 2 - 1
    elif not (0.001 < px / pe < 20):
        return None
    else:
        r = px / pe * (1 - (2 * 0.0035 + 2 * 0.002 + 100 / le + 100 / lx)) - 1
    return max(-1.0, min(3.0, r))


def picks(rows: list[Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """Rows of (mint, symbol, t0, off, price, liq, sells, buys) -> one trade per book that bought.
    A coin whose exit reading can still arrive (before `now`) is open, not dead: left out."""
    coins: dict[str, dict[str, Any]] = defaultdict(dict)
    for mint, sym, t0, off, pn, liq, sells, buys in rows:
        c = coins[mint]
        c["sym"], c["t0"] = sym, t0
        c[int(off)] = (float(pn), float(liq), None if sells is None else int(sells), int(buys or 0))
    out = []
    for mint, c in coins.items():
        x = c.get(EXIT_S)
        if x is None and now is not None and c["t0"] + timedelta(seconds=EXIT_S + LAG_S + 900) > now:
            continue
        for book, b in BOOKS.items():
            e = c.get(b["entry_s"])
            if e is None:
                continue
            pe, le, sells, buys = e
            if le < b["min_pool"] or sells is None or sells > b["max_sells"]:
                continue
            if b.get("min_buy_share") and (buys + sells == 0 or buys / (buys + sells) < b["min_buy_share"]):
                continue
            r = trade_return(pe, le, x[0] if x else None, x[1] if x else None)
            if r is None:
                continue
            out.append({"book": book, "mint": mint, "symbol": c["sym"],
                        "at": (c["t0"] + timedelta(seconds=b["entry_s"])).isoformat(),
                        "pool_usd": round(le), "pct": round(100 * r, 2), "pnl_usd": round(TICKET_USD * r, 2)})
    return sorted(out, key=lambda t: t["at"])


async def _day(db: AsyncSession, d: date, now: datetime | None = None) -> list[dict[str, Any]]:
    lo = datetime(d.year, d.month, d.day, tzinfo=UTC) - DUBAI
    rows = (await db.execute(_SQL, {"lo": lo, "hi": lo + timedelta(days=1)})).all()
    return picks(rows, now)


def _finished(d: date, now: datetime) -> bool:
    """Every exit reading of the day's last graduation has had its window."""
    end = datetime(d.year, d.month, d.day, tzinfo=UTC) - DUBAI + timedelta(days=1)
    return now > end + timedelta(seconds=EXIT_S + LAG_S + 900 + 300)


def run(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """One book started with CAPITAL_USD at the first of these trades. A trade counts when it is bought."""
    bal = low = CAPITAL_USD
    for t in trades:
        bal += t["pnl_usd"]
        low = min(low, bal)
    return {"balance_usd": round(bal, 2), "pnl_usd": round(bal - CAPITAL_USD, 2), "lowest_usd": round(low, 2),
            "trades": len(trades), "rugs": sum(t["pct"] <= -90 for t in trades)}


def start_dates(days: dict[str, list[dict[str, Any]]], book: str, now: datetime) -> list[dict[str, Any]]:
    """The same book started fresh on the first day of each month, newest first."""
    firsts = sorted({min(d for d in days if d[:7] == m) for m in {d[:7] for d in days}}, reverse=True)
    out = []
    for f in firsts:
        start = datetime.fromisoformat(f).replace(tzinfo=UTC) - DUBAI
        ts = [t for d in sorted(days) if d >= f for t in days[d] if t["book"] == book]
        out.append({"start": start.isoformat(), "days": round((now - start).total_seconds() / 86400, 1), **run(ts)})
    return out


def board(days: dict[str, list[dict[str, Any]]], now: datetime) -> dict[str, Any]:
    day_rows, months, books = [], {}, {}
    for k in BOOKS:
        books[k] = {**{f: BOOKS[k][f] for f in ("name", "rule")}, "trades": 0, "wins": 0, "rugs": 0,
                    "pnl_usd": 0.0, "best_usd": 0.0, "worst_day_usd": 0.0, "green_months": 0, "months": 0,
                    "lowest_usd": run([t for d in sorted(days) for t in days[d] if t["book"] == k])["lowest_usd"],
                    "start_dates": start_dates(days, k, now)}
    for d in sorted(days):
        # Days the server missed are rebuilt from chain (research/steady/gap.py) and their trades carry
        # src="chain": same rules, pool reserves instead of DexScreener readings, a few dollars a day off.
        row: dict[str, Any] = {"day": d, "rebuilt": any(t.get("src") == "chain" for t in days[d])}
        for k in BOOKS:
            ts = [t for t in days[d] if t["book"] == k]
            pnl = round(sum(t["pnl_usd"] for t in ts), 2)
            row[k] = {"trades": len(ts), "wins": sum(t["pnl_usd"] > 0 for t in ts),
                      "rugs": sum(t["pct"] <= -90 for t in ts), "pnl_usd": pnl}
            b = books[k]
            b["trades"] += len(ts)
            b["wins"] += row[k]["wins"]
            b["rugs"] += row[k]["rugs"]
            b["pnl_usd"] += pnl
            b["best_usd"] = max([b["best_usd"], *(t["pnl_usd"] for t in ts)])
            b["worst_day_usd"] = min(b["worst_day_usd"], pnl)
            m = months.setdefault(d[:7], {"month": d[:7], "days": [], **{x: {"trades": 0, "pnl_usd": 0.0} for x in BOOKS}})
            m[k]["trades"] += len(ts)
            m[k]["pnl_usd"] = round(m[k]["pnl_usd"] + pnl, 2)
        months[d[:7]]["days"].append(row)
        day_rows.append(row)
    for m in months.values():
        for k in BOOKS:
            books[k]["months"] += 1
            books[k]["green_months"] += m[k]["pnl_usd"] > 0
    for b in books.values():
        b["pnl_usd"] = round(b["pnl_usd"], 2)
        b["balance_usd"] = round(CAPITAL_USD + b["pnl_usd"], 2)
        b["without_best_usd"] = round(b["pnl_usd"] - b["best_usd"], 2)
    return {"start": START.isoformat(), "capital_usd": CAPITAL_USD, "ticket_usd": TICKET_USD,
            "hold_minutes": EXIT_S // 60, "computed_at": now.isoformat(), "books": books,
            "months": [months[k] for k in sorted(months, reverse=True)], "days_done": len(days), "days_total": ((now + DUBAI).date() - START).days + 1}


async def refresh(db: AsyncSession, redis: Any, now: datetime | None = None) -> dict[str, Any]:
    """Finish up to BACKFILL_PER_PASS missing days (oldest first), redo today's, rebuild the board."""
    now = now or datetime.now(UTC)
    done = {k: json.loads(v) for k, v in (await redis.hgetall(DAYS_KEY)).items() if k >= START.isoformat()}
    today = (now + DUBAI).date()
    todo = [START + timedelta(days=i) for i in range((today - START).days + 1)]
    missing = [d for d in todo if d.isoformat() not in done and _finished(d, now)][:BACKFILL_PER_PASS]
    for d in missing:
        done[d.isoformat()] = trades = await _day(db, d)
        await redis.hset(DAYS_KEY, d.isoformat(), json.dumps(trades))
    days = dict(done)
    for d in (today - timedelta(days=1), today):       # live days: recomputed every pass, never cached
        if d >= START and d.isoformat() not in done:
            days[d.isoformat()] = await _day(db, d, now)
    b = board(days, now)
    b["live"] = {d: t for d, t in days.items() if d not in done}     # not saved yet: month() adds them
    await redis.set(KEY, json.dumps(b), ex=3600)
    return b


async def month(redis: Any, m: str) -> list[dict[str, Any]]:
    """Every trade of one Dubai month ("2026-12"), newest first: the saved days plus the live ones."""
    live = json.loads(await redis.get(KEY) or "{}").get("live", {})
    days = {**live, **{d: json.loads(v) for d, v in (await redis.hgetall(DAYS_KEY)).items()}}
    ts = [t for d, v in days.items() if d.startswith(m) for t in v if t["book"] in BOOKS]
    return sorted(ts, key=lambda t: t["at"], reverse=True)
