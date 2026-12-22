"""Steady Lab: the rules, the pricing and the month roll-up (2026-12-19)."""

from datetime import UTC, datetime, timedelta

from app.labs.graduation import steady_lab as s

T0 = datetime(2026, 10, 1, 8, tzinfo=UTC)


def rows(mint, liq180, sells180, p_exit, liq_exit, buys180=0):
    out = [(mint, "X", T0, 180, 1.0, liq180, sells180, buys180)]
    if p_exit is not None:
        out.append((mint, "X", T0, 1800, p_exit, liq_exit, 0, 0))
    return out


def test_rules_pick_the_right_books():
    t = s.picks(rows("a", 100_000, 5, 1.1, 100_000)       # A (no buys counted, so not A+)
                + rows("b", 50_000, 21, 1.1, 50_000)      # refused: 21 sells
                + rows("c", 39_000, 0, 1.1, 39_000))      # refused: pool under $40k
    assert sorted((x["mint"], x["book"]) for x in t) == [("a", "A")]


def test_strict_book_needs_75k_and_80pct_buys():
    t = s.picks(rows("a", 100_000, 5, 1.1, 100_000, buys180=20)     # 80% buys, $100k: A and A+
                + rows("b", 100_000, 6, 1.1, 100_000, buys180=20)   # 77% buys: A only
                + rows("c", 60_000, 0, 1.1, 60_000, buys180=50))    # $60k: A only
    assert sorted((x["mint"], x["book"]) for x in t) == [("a", "A"), ("a", "A+"), ("b", "A"), ("c", "A")]


def test_pricing_costs_drain_and_missing_exit():
    r = s.trade_return(1.0, 100_000, 1.1, 100_000)
    assert abs(r - (1.1 * (1 - (0.011 + 0.002)) - 1)) < 1e-9
    assert s.trade_return(1.0, 100_000, 1.0, 20_000) == (0.2 ** 2) - 1   # drained: constant product
    assert s.trade_return(1.0, 100_000, 1e-5, 50) < -0.99                # drained to ~$0: a rug, not a bad print
    assert s.trade_return(1.0, 100_000, 1e-5, 100_000) is None           # full pool at a silly price: bad print
    assert s.trade_return(1.0, 100_000, None, None) == -0.9              # no exit reading = dead
    assert s.trade_return(1.0, 100_000, 25.0, 100_000) is None           # bad print: not traded
    assert s.trade_return(1.0, 100_000, 5.0, 100_000) == 3.0             # clipped


def test_board_rolls_days_into_months():
    def tr(book, pnl):
        return {"book": book, "pnl_usd": pnl, "pct": pnl * 2}
    b = s.board({"2026-10-30": [tr("A", 10)], "2026-10-31": [tr("A", -4), tr("A+", -50), tr("B", -50)],
                 "2026-11-01": [tr("A", 3)]}, T0 + timedelta(days=40))
    assert [m["month"] for m in b["months"]] == ["2026-11", "2026-10"]
    assert b["months"][1]["A"] == {"trades": 2, "pnl_usd": 6.0}
    assert [d["day"] for d in b["months"][1]["days"]] == ["2026-10-30", "2026-10-31"]
    a = b["books"]["A"]
    assert (a["pnl_usd"], a["balance_usd"], a["without_best_usd"], a["green_months"]) == (9.0, 1009.0, -1.0, 2)
    assert b["books"]["A+"]["rugs"] == 1 and b["books"]["A+"]["green_months"] == 0
    assert "B" not in b["books"]                                       # deleted; its saved trades are ignored
    assert [(x["pnl_usd"], x["lowest_usd"]) for x in a["start_dates"]] == [(3.0, 1000.0), (9.0, 1000.0)]


def test_a_day_is_only_cached_once_every_exit_has_had_its_reading():
    d = datetime(2026, 10, 1).date()
    end = datetime(2026, 10, 1, 20, tzinfo=UTC)            # 2 Oct 00:00 Dubai
    assert not s._finished(d, end + timedelta(minutes=30))
    assert s._finished(d, end + timedelta(hours=1))


def test_a_coin_still_inside_its_hold_is_open_not_dead():
    r = rows("a", 100_000, 5, None, None)                     # no exit reading yet
    assert s.picks(r, now=T0 + timedelta(minutes=20)) == []
    assert [x["pct"] for x in s.picks(r, now=T0 + timedelta(hours=2))] == [-90.0]


def test_a_day_rebuilt_from_chain_is_marked():
    b = s.board({"2026-12-05": [{"book": "A", "pnl_usd": 1.0, "pct": 2.0, "src": "chain"}],
                 "2026-12-14": [{"book": "A", "pnl_usd": 1.0, "pct": 2.0}]}, T0 + timedelta(days=80))
    assert [(d["day"], d["rebuilt"]) for d in b["months"][0]["days"]] == [("2026-12-05", True), ("2026-12-14", False)]


def test_a_month_reads_saved_and_live_days_newest_first():
    import asyncio
    import json

    class R:
        async def get(self, _):
            return json.dumps({"live": {"2026-12-20": [{"book": "A", "at": "2026-12-20T01"}]}})

        async def hgetall(self, _):
            return {"2026-12-19": json.dumps([{"book": "A", "at": "2026-12-19T01"}, {"book": "B", "at": "2026-12-19T02"}]),
                    "2026-11-30": json.dumps([{"book": "A", "at": "2026-11-30T01"}])}
    assert [t["at"] for t in asyncio.run(s.month(R(), "2026-12"))] == ["2026-12-20T01", "2026-12-19T01"]
