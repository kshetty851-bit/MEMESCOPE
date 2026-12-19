"use client";

/**
 * Steady Lab (Karthik, 2026-12-19: "i just want it profitable every month").
 * Two 30-minute rules, priced from recorded DexScreener readings since 17 Sep;
 * every month opens into its days. Paper only. Every figure is the API's
 * (`/labs/graduation/steady-lab`).
 */

import { useQuery } from "@tanstack/react-query";
import { Fragment } from "react";

import { api } from "@/lib/api-client";

interface Book {
  name: string; rule: string; trades: number; wins: number; rugs: number; pnl_usd: number; balance_usd: number;
  without_best_usd: number; worst_day_usd: number; green_months: number; months: number;
}
interface Cell { trades: number; pnl_usd: number; wins?: number }
type Day = { day: string; rebuilt?: boolean } & Record<(typeof KEYS)[number], Cell>;
type Month = { month: string; days: Day[] } & Record<(typeof KEYS)[number], Cell>;
interface Trade { book: string; symbol: string | null; at: string; pool_usd: number; pct: number; pnl_usd: number }
export interface SteadyLab {
  computing?: boolean; start: string; capital_usd: number; ticket_usd: number; hold_minutes: number; computed_at: string;
  books: Record<(typeof KEYS)[number], Book>; months: Month[]; recent: Trade[]; days_done: number; days_total: number;
}

const DUBAI = { timeZone: "Asia/Dubai" } as const;
const KEYS = ["A", "A+", "B"] as const;
const usd = (v: number, signed = false) =>
  `${v < 0 ? "−" : signed && v > 0 ? "+" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const tone = (v: number) => (v > 0 ? "text-up" : v < 0 ? "text-down" : "text-ink-dim");
const dayLabel = (d: string) => new Date(`${d}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", ...DUBAI });
const monthLabel = (m: string) => new Date(`${m}-15T12:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", ...DUBAI });

function Fig({ label, value, cls = "text-ink" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="rounded-xl border border-line bg-sunken px-3 py-2.5">
      <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-dim">{label}</div>
      <div className={`mt-1 font-brand text-xl font-semibold tabular-nums ${cls}`}>{value}</div>
    </div>
  );
}

function BookCard({ k, b, capital }: { k: string; b: Book; capital: number }) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="font-brand text-lg font-semibold text-ink">{k} · {b.name}</h3>
        <span className="text-xs text-ink-faint">{b.green_months} of {b.months} months green</span>
      </div>
      <p className="mt-1 text-xs text-ink-dim">{b.rule}</p>
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-2">
        <Fig label="Balance" value={usd(b.balance_usd)} cls={tone(b.balance_usd - capital)} />
        <Fig label="Profit" value={usd(b.pnl_usd, true)} cls={tone(b.pnl_usd)} />
        <Fig label="Without best trade" value={usd(b.without_best_usd, true)} cls={tone(b.without_best_usd)} />
        <Fig label="Worst day" value={usd(b.worst_day_usd, true)} cls={tone(b.worst_day_usd)} />
      </div>
      <p className="mt-2 text-xs text-ink-faint">
        {b.trades.toLocaleString()} trades · {b.trades ? Math.round((100 * b.wins) / b.trades) : 0}% won · {b.rugs} rugs
      </p>
    </div>
  );
}

function Pnl({ c }: { c: Cell }) {
  return (
    <>
      <td className="py-2 pr-3 text-right font-mono tabular-nums text-ink-faint">{c.trades}</td>
      <td className={`py-2 pr-3 text-right font-mono tabular-nums ${tone(c.pnl_usd)}`}>{c.trades ? usd(c.pnl_usd, true) : "–"}</td>
    </>
  );
}

export function SteadyLabPage() {
  const { data: d, isLoading, error } = useQuery({
    queryKey: ["steady-lab"],
    queryFn: () => api.get<SteadyLab>("/labs/graduation/steady-lab"),
    refetchInterval: 60_000,
  });
  if (isLoading) return <p className="p-6 text-sm text-ink-dim">Loading…</p>;
  if (error || !d) return <p className="p-6 text-sm text-down">The Steady Lab could not be read.</p>;
  if (d.computing) return <p className="p-6 text-sm text-ink-dim">Building the history from 17 Sep. Back in a few minutes.</p>;
  return (
    <div className="space-y-5 pb-12">
      <header className="relative overflow-hidden rounded-2xl border border-line bg-surface p-5 sm:p-6">
        <div aria-hidden className="pointer-events-none absolute -right-20 -top-24 size-72 rounded-full bg-accent/15 blur-3xl" />
        <div className="relative">
          <div className="text-[11px] font-semibold uppercase tracking-[0.2em] text-accent">
            Paper only · from {new Date(`${d.start}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short" })} · {usd(d.capital_usd)} a book at {usd(d.ticket_usd)} a trade · sold at {d.hold_minutes} min
          </div>
          <h1 className="mt-1 font-brand text-3xl font-bold text-ink sm:text-4xl">Steady Lab</h1>
          <p className="mt-2 max-w-3xl text-sm text-ink-dim">
            Two rules that were green in every month of the 1 Oct to 12 Dec search and still green in its last weeks, plus A+, a stricter A that skips the pools where A&apos;s rugs were.
            Every day is priced the same way, past and live: from the DexScreener readings recorded for every graduation,
            with fees, price impact and rugs counted. September was not used to choose the rules, so it is a fair check; 1 Oct to 12 Dec is hindsight; from 19 Dec it is the real test.
            A book passes only if January and February are both green.
          </p>
          {d.days_done < d.days_total - 2 && (
            <p className="mt-2 text-xs text-warn">Still filling in history: {d.days_done} of {d.days_total} days so far.</p>
          )}
        </div>
      </header>

      <section className="grid gap-3 xl:grid-cols-3">
        {KEYS.map((k) => <BookCard key={k} k={k} b={d.books[k]} capital={d.capital_usd} />)}
      </section>

      <section className="rounded-2xl border border-line bg-surface p-5">
        <h2 className="font-brand text-lg font-semibold text-ink">Month by month</h2>
        <p className="mt-1 text-xs text-ink-faint">Tap a month to see its days (Dubai days, closed trades). ⛓ = rebuilt from the blockchain for hours the server was down (2–12 Dec, 18–19 Dec): same rules, accurate to a few dollars a day.</p>
        <div className="mt-3 space-y-2">
          {d.months.map((m, i) => (
            <details key={m.month} open={i === 0} className="group rounded-xl border border-line bg-sunken">
              <summary className="flex cursor-pointer list-none flex-wrap items-baseline justify-between gap-2 px-3 py-2.5">
                <span className="font-semibold text-ink"><span className="mr-1.5 inline-block text-ink-faint transition-transform group-open:rotate-90">›</span>{monthLabel(m.month)}</span>
                <span className="flex gap-4 text-sm">
                  {KEYS.map((k) => (
                    <span key={k} className="tabular-nums"><span className="text-ink-faint">{k}</span> <b className={tone(m[k].pnl_usd)}>{usd(m[k].pnl_usd, true)}</b></span>
                  ))}
                </span>
              </summary>
              <div className="overflow-x-auto border-t border-line-subtle px-3 pb-2">
                <table className="w-full min-w-[34rem] text-sm">
                  <thead className="text-[11px] uppercase tracking-wider text-ink-faint">
                    <tr>
                      <th className="py-1.5 pr-3 text-left font-normal">Day</th>
                      {KEYS.map((k) => (
                        <Fragment key={k}>
                          <th className="py-1.5 pr-3 text-right font-normal">{k} trades</th>
                          <th className="py-1.5 pr-3 text-right font-normal">{k}</th>
                        </Fragment>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line-subtle">
                    {[...m.days].reverse().map((r) => (
                      <tr key={r.day}>
                        <td className="py-2 pr-3 text-ink">{dayLabel(r.day)}{r.rebuilt ? <span className="ml-1 text-ink-faint" title="Rebuilt from the blockchain while the server was down">⛓</span> : null}</td>
                        {KEYS.map((k) => <Pnl key={k} c={r[k]} />)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ))}
        </div>
      </section>

      <section className="rounded-2xl border border-line bg-surface p-5">
        <h2 className="font-brand text-lg font-semibold text-ink">Latest trades</h2>
        {d.recent.length === 0 ? <p className="mt-2 text-sm text-ink-dim">None in the last two days.</p> : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[30rem] text-sm">
              <thead className="text-[11px] uppercase tracking-wider text-ink-faint">
                <tr>
                  <th className="py-1.5 pr-3 text-left font-normal">Bought</th>
                  <th className="py-1.5 pr-3 text-left font-normal">Book</th>
                  <th className="py-1.5 pr-3 text-left font-normal">Coin</th>
                  <th className="py-1.5 pr-3 text-right font-normal">Pool</th>
                  <th className="py-1.5 text-right font-normal">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line-subtle">
                {d.recent.map((t) => (
                  <tr key={t.book + t.at + t.symbol}>
                    <td className="py-2 pr-3 text-ink-dim">{new Date(t.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", ...DUBAI })}</td>
                    <td className="py-2 pr-3 text-ink">{t.book}</td>
                    <td className="py-2 pr-3 text-ink">{t.symbol ?? "?"}</td>
                    <td className="py-2 pr-3 text-right font-mono tabular-nums text-ink-dim">${Math.round(t.pool_usd / 1000)}k</td>
                    <td className={`py-2 text-right font-mono tabular-nums ${tone(t.pnl_usd)}`}>{usd(t.pnl_usd, true)} <span className="text-ink-faint">({t.pct > 0 ? "+" : ""}{t.pct}%)</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
