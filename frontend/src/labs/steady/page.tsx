"use client";

/**
 * Steady Lab (Karthik, 2026-12-19: "i just want it profitable every month"),
 * in the Pump Catcher Lab's own pieces since 2026-12-20 ("build this lab same
 * style as pump catcher lab visual"; B was deleted the same day). Two
 * 30-minute books, A+ and A, one shown at a time. Paper only. Every figure is
 * the API's (`/labs/graduation/steady-lab`, trades by month beside it).
 */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Panel, PanelHeader, PanelTitle } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { Days, Figure, PoolTrades, PumpfunMoney, Row, StartDates, pctOfCapital, signedUsd, useElapsed } from "@/labs/karthik/page";
import type { KarthikDay, KarthikTrade, StartDate } from "@/labs/karthik/types";
import { WorldClocks } from "@/labs/karthik/world-clocks";
import { api } from "@/lib/api-client";

const KEYS = ["A+", "A"] as const;
type Key = (typeof KEYS)[number];
interface Cell { trades: number; pnl_usd: number; wins?: number; rugs?: number }
type Day = { day: string; rebuilt?: boolean } & Record<Key, Cell>;
type Month = { month: string; days: Day[] } & Record<Key, Cell>;
interface Book {
  name: string; rule: string; trades: number; wins: number; rugs: number; pnl_usd: number; balance_usd: number;
  without_best_usd: number; worst_day_usd: number; lowest_usd: number; green_months: number; months: number;
  start_dates: (Omit<StartDate, "balance_usd" | "pnl_usd" | "lowest_usd"> & { balance_usd: number; pnl_usd: number; lowest_usd: number })[];
}
interface SteadyLab {
  computing?: boolean; start: string; capital_usd: number; ticket_usd: number; hold_minutes: number;
  books: Record<Key, Book>; months: Month[]; days_done: number; days_total: number;
}
interface Trade { book: string; mint: string; symbol: string | null; at: string; pool_usd: number; pct: number; pnl_usd: number }

/** Both months must be green for the lab to pass; fixed, not computed from today. */
const JUDGE_AT = "2027-02-28T20:00:00Z";
const HOUR = 3_600_000;
/** A book buys this long after the coin graduates; a day owns the coins that graduated in it. */
const ENTRY_MS = 180_000;
const dayStart = (d: string) => Date.parse(`${d}T00:00:00Z`) - 4 * HOUR + ENTRY_MS;
const money = (v: number) => `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const whole = (v: number) => money(v).replace(".00", "");
const shortDate = (d: string) => new Date(`${d}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const monthLabel = (m: string) => new Date(`${m}-15T12:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const tone = (v: number) => (v > 0 ? "text-up" : v < 0 ? "text-down" : "text-ink-dim");

/** The API's days as the Pump Catcher's day boxes, newest first. `opening` is the balance the month began with. */
export function dayBoxes(days: Day[], k: Key, opening: number, now = Date.now()): KarthikDay[] {
  let balance = opening;
  return days.map((d, i) => {
    const before = balance;
    balance += d[k].pnl_usd;
    const from = dayStart(d.day);
    return {
      n: i + 1, label: `${shortDate(d.day)}${d.rebuilt ? " ⛓" : ""}`,
      from: new Date(from).toISOString(), to: new Date(from + 24 * HOUR).toISOString(), running: now < from + 24 * HOUR,
      trades: d[k].trades, rugs: d[k].rugs ?? 0, pnl_usd: String(d[k].pnl_usd),
      pct: String(before > 0 ? (100 * d[k].pnl_usd) / before : 0), balance_usd: String(balance),
    };
  }).reverse();
}

function useMonthTrades(month: string, k: Key, enabled = true) {
  return useQuery({
    queryKey: ["steady-lab", "trades", month],
    queryFn: () => api.get<{ trades: Trade[] }>(`/labs/graduation/steady-lab/trades?month=${month}`),
    enabled,
    refetchInterval: 300_000,
    select: (r): KarthikTrade[] => r.trades.filter((t) => t.book === k).map((t) => ({
      symbol: t.symbol, mint: t.mint, opened_at: t.at, closed_at: null,
      pct: String(t.pct), pnl_usd: String(t.pnl_usd), pool_usd: String(t.pool_usd),
    })),
  });
}

function RuleBook({ d, k }: { d: SteadyLab; k: Key }) {
  const b = d.books[k];
  const rugEvery = b.rugs ? Math.round(b.trades / b.rugs) : null;
  const rules: [string, string][] = [
    ["What it buys", "New pump.fun coins right after they “graduate” — finish their launch and open a real trading pool."],
    ["When it buys", "3 minutes after the coin graduates, once. Never later."],
    ["Only big pools", `The pool must hold ${k === "A+" ? "$75,000" : "$40,000"} or more at that moment.`],
    ["Only calm pools", "20 sells or fewer in the pool so far. A coin people are already selling is skipped."],
    ...(k === "A+" ? [["Mostly buyers", "At least 80% of the pool's trades so far must be buys."] as [string, string]] : []),
    ["Trade size", `${whole(d.ticket_usd)} on every coin, from a ${whole(d.capital_usd)} start. It can hold several coins at once, and is not stopped by running out of cash.`],
    ["Always sells", `Exactly ${d.hold_minutes} minutes after the coin graduated. No price target, no stop-loss — the clock decides.`],
    ["Costs counted", "Pool and network fees and the price impact of its own order, on both the buy and the sell."],
    ["The risk", `If a coin's creator drains the pool (a “rug”), that trade loses almost all of it.${rugEvery ? ` So far about 1 in ${rugEvery} trades.` : ""}`],
    ["Paper money", "A simulation on recorded market prices. No real wallet follows it."],
  ];
  return (
    <Panel>
      <PanelHeader><PanelTitle>Rule book · {k}</PanelTitle></PanelHeader>
      <ul className="space-y-1.5 p-3 text-[13px] leading-relaxed">
        {rules.map(([title, body]) => (
          <li key={title} className="flex gap-2">
            <span aria-hidden className="mt-[7px] size-1.5 shrink-0 rounded-full bg-accent" />
            <span><b className="text-ink">{title}:</b> <span className="text-ink-dim">{body}</span></span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** Every trade of the month, folded away until asked for. */
function TradeList({ trades, title, hold }: { trades: KarthikTrade[]; title: string; hold: number }) {
  const [open, setOpen] = useState(false);
  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>
          Every trade <span className="font-normal text-ink-dim">&middot; {title} &middot; {trades.length} closed &middot; sells at {hold} minutes</span>
        </PanelTitle>
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
                className="ml-auto rounded-md border border-line px-2.5 py-1 text-xs text-ink-2 transition-colors hover:border-line-strong hover:text-ink">
          {open ? "Hide ▴" : "Show ▾"}
        </button>
      </PanelHeader>
      {open ? (
        <div className="overflow-x-auto p-3">
          <table className="w-full text-[13px]">
            <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
              <tr>
                <th className="py-1 pr-3 text-left font-normal">bought</th>
                <th className="py-1 pr-3 text-left font-normal">coin</th>
                <th className="py-1 pr-3 text-right font-normal">pool</th>
                <th className="py-1 pr-3 text-right font-normal">result</th>
                <th className="py-1 text-right font-normal">money</th>
              </tr>
            </thead>
            <tbody>{trades.map((t) => <Row key={`${t.mint}-${t.opened_at}`} trade={t} real={false} mcaps={false} />)}</tbody>
          </table>
        </div>
      ) : null}
    </Panel>
  );
}

/** One month's days (tap one for its trades) and its trade list. */
function MonthBody({ m, k, d, enabled = true }: { m: Month; k: Key; d: SteadyLab; enabled?: boolean }) {
  const { data: trades, isError } = useMonthTrades(m.month, k, enabled);
  const opening = d.capital_usd + d.months.filter((x) => x.month < m.month).reduce((sum, x) => sum + x[k].pnl_usd, 0);
  return (
    <div className="space-y-4">
      <div>
        <div className="mb-1 text-[11px] uppercase tracking-wider text-ink-dim">
          {monthLabel(m.month)} · profit each day · tap a day for its trades
        </div>
        <Days key={k} days={dayBoxes(m.days, k, opening)} trades={trades} real={false} mcaps={false} />
        {m.days.some((x) => x.rebuilt) ? (
          <p className="mt-2 text-[11px] text-ink-dim">
            ⛓ = the server was down, so that day was rebuilt from the blockchain: same rules, accurate to a few dollars a day.
          </p>
        ) : null}
      </div>
      {trades ? <TradeList trades={trades} title={monthLabel(m.month)} hold={d.hold_minutes} />
        : isError ? <p className="text-[13px] text-ink-dim">This month&apos;s trades could not be loaded.</p> : null}
    </div>
  );
}

/** A finished month, folded away until opened. */
function MonthBox({ m, k, d }: { m: Month; k: Key; d: SteadyLab }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="rounded-xl border border-line bg-surface" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer select-none px-4 py-3 text-sm font-semibold text-ink">
        {monthLabel(m.month)} · closed month · <span className={tone(m[k].pnl_usd)}>{signedUsd(m[k].pnl_usd)}</span>, {m[k].trades.toLocaleString("en-US")} trades
      </summary>
      <div className="border-t border-line p-4">{open ? <MonthBody m={m} k={k} d={d} /> : null}</div>
    </details>
  );
}

export function SteadyLabPage() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["steady-lab"],
    queryFn: () => api.get<SteadyLab>("/labs/graduation/steady-lab"),
    refetchInterval: 60_000,
  });
  if (isLoading) return <Skeleton className="h-64 w-full" />;
  if (isError || !data) {
    return <ErrorState title="Could not load the Steady Lab" body="The page could not reach the API. The lab itself keeps running." onRetry={() => void refetch()} />;
  }
  // No start_dates = the server still holds the board from before 2026-12-20; its next pass (5 min) rebuilds it.
  if (data.computing || !data.books["A+"].start_dates) {
    return <p className="p-6 text-sm text-ink-dim">Building the history from 1 Oct. Back in a few minutes.</p>;
  }
  return (
    <div className="min-w-0 space-y-4">
      <WorldClocks />
      <LabBody d={data} />
    </div>
  );
}

function LabBody({ d }: { d: SteadyLab }) {
  const [k, setK] = useState<Key>("A+");
  const b = d.books[k];
  const [current, ...closed] = d.months;
  const elapsed = useElapsed(`${d.start}T00:00:00+04:00`);
  const left = Math.max(0, Math.ceil((Date.parse(JUDGE_AT) - Date.now()) / (24 * HOUR)));
  const { data: trades } = useMonthTrades(current?.month ?? "", k, Boolean(current));

  return (
    <div className="min-w-0 space-y-4">
      <div className="grid gap-x-8 gap-y-2 min-[1150px]:grid-cols-[minmax(0,1fr)_auto]">
        <h1 className="text-xl font-semibold min-[1150px]:col-start-1 min-[1150px]:row-start-1">
          Steady Lab{current ? ` · ${monthLabel(current.month)}` : ""}
        </h1>
        <div className="min-[1150px]:col-start-2 min-[1150px]:row-span-2 min-[1150px]:row-start-1">
          <div className="flex items-baseline justify-end gap-6">
            <div className="text-right">
              <div className="text-lg font-semibold tabular-nums text-accent">{b.green_months} of {b.months}</div>
              <div className="text-[11px] uppercase tracking-wider text-ink-dim">months green</div>
            </div>
            <div className="text-right">
              <div className="text-lg font-semibold tabular-nums">{elapsed}</div>
              <div className="text-[11px] uppercase tracking-wider text-ink-dim">of history &middot; {left} days to judgement</div>
            </div>
          </div>
          {trades ? <PoolTrades trades={trades} /> : null}
        </div>
        <div className="min-[1150px]:col-start-1 min-[1150px]:row-start-2">
          <div role="group" aria-label="Book" className="mt-1 inline-flex rounded-lg border border-line bg-surface p-1">
            {KEYS.map((x) => (
              <button key={x} type="button" aria-pressed={x === k} onClick={() => setK(x)}
                      className={`rounded-md px-3 py-1.5 text-[13px] font-semibold tabular-nums transition-colors ${
                        x === k ? "bg-accent/15 text-ink" : "text-ink-dim hover:text-ink"}`}>
                {x} <span className={`ml-1 font-normal ${tone(d.books[x].pnl_usd)}`}>{signedUsd(d.books[x].pnl_usd)}</span>
              </button>
            ))}
          </div>
          <p className="mt-2 max-w-[78ch] rounded-lg border border-accent/40 bg-accent/[0.06] px-3 py-2 text-[13px] leading-relaxed text-ink-2">
            <b className="text-ink">{k} · {b.name}:</b> {b.rule}
          </p>
          <p className="mt-1 max-w-[78ch] text-[13px] leading-relaxed text-ink-dim">
            {money(d.capital_usd)} at {money(d.ticket_usd)} a trade. Started {shortDate(d.start)}, <b>judged 1 Mar 2027</b>: it
            passes only if January and February are both green. Paper only: this book holds no wallet and has never placed an order.
          </p>
          <p className="mt-1 max-w-[78ch] text-[12px] leading-relaxed text-ink-dim">
            <b className="text-down">Corrected on 20 Dec:</b> until then this page left out coins whose pool was drained to almost
            nothing, which hid most rugs and showed big profits that were not real. Every rug now counts as a loss, and
            September is gone because it could not be re-checked.
          </p>
          {d.days_done < d.days_total - 2 ? (
            <p className="mt-1 text-[12px] text-warn">Still filling in history: {d.days_done} of {d.days_total} days so far.</p>
          ) : null}
        </div>
      </div>

      <RuleBook d={d} k={k} />

      {current ? <MonthBody m={current} k={k} d={d} /> : null}

      <StartDates book={`${k} book`} capital={d.capital_usd} ticket={d.ticket_usd}
                  lines={b.start_dates.map((l) => ({ ...l, balance_usd: String(l.balance_usd), pnl_usd: String(l.pnl_usd), lowest_usd: String(l.lowest_usd) }))} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <Figure label={`Balance · since ${shortDate(d.start)}`} value={`${money(b.balance_usd)}  ${pctOfCapital(b.pnl_usd, d.capital_usd)}`}
                tone={b.pnl_usd >= 0 ? "up" : "down"} hint={`${signedUsd(b.pnl_usd)} on ${money(d.capital_usd)} · ${signedUsd(b.without_best_usd)} without its best trade`} />
        <Figure label="Lowest it has been" value={`${money(b.lowest_usd)}  ${pctOfCapital(b.lowest_usd - d.capital_usd, d.capital_usd)}`}
                hint={`worst day ${signedUsd(b.worst_day_usd)}`} />
        <Figure label="Rugs" value={String(b.rugs)} hint={`of ${b.trades.toLocaleString("en-US")} trades · ${b.wins.toLocaleString("en-US")} wins`} />
      </div>

      <PumpfunMoney />

      {closed.map((m) => <MonthBox key={m.month} m={m} k={k} d={d} />)}
    </div>
  );
}
