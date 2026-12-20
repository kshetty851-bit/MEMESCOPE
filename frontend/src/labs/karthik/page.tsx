"use client";

import dynamic from "next/dynamic";
import { Fragment, useEffect, useState } from "react";

import { RugsPreventedLive } from "@/components/rugs-prevented";
import { Panel, PanelHeader, PanelTitle } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/ui/states";
import { WorldClocks } from "./world-clocks";

import { useKarthikBook, usePumpCatcherMonth, usePumpfunDays, useWalletsProfit } from "./hooks";
import type {
  WalletCounts, KarthikBook, KarthikDay, KarthikFlows, KarthikTrade, KarthikWhatIfLine, PumpfunDay,
  StartDate, WalletProfit,
} from "./types";
import { User1Real } from "./user1-real";

/** The Checkpoint office, loaded after the page so HQ's drawings stay out of
 *  this page's bundle (see "bundle isolation" in hq.test.tsx). */
const CheckpointLive = dynamic(
  () => import("@/components/hq/checkpoint").then((m) => m.CheckpointLive),
  { ssr: false },
);

/** "+$12.30" / "−$4.00" for a dollar amount. */
export function signedUsd(v: string | number): string {
  const n = Number(v);
  return `${n < 0 ? "−" : "+"}$${Math.abs(n).toFixed(2)}`;
}

/**
 * KARTHIK'S LAB — ONE BOOK, PAPER ONLY.
 *
 * His own money on one rule, started when he asked for it and judged thirty
 * days later. Resized on 24 Sep from $500 at $100 to $600 at $200, and on
 * 25 Sep to $400 at $200.
 * It holds no wallet and has never placed an order; the real wallet is its own
 * page and its own switch.
 *
 * TWO FIGURES SIT BESIDE THE BALANCE, because the balance alone has misled
 * every reading of this lab so far. (A third, the balance WITHOUT ITS BEST
 * TRADE, was removed on 2026-09-24 at Karthik's request.)
 *
 *  - LOWEST. A book that reached its balance by way of half its money is one
 *    nobody would still have been holding.
 *  - RUGS. On the copied arm all four landed on a single day. They cluster,
 *    and an average hides that.
 *
 * The JUDGE DATE is fixed in the backend and printed here rather than computed
 * from today, so it cannot quietly move to whenever the number looks best.
 *
 * DOLLARS ONLY (Karthik, 2026-09-27): the rupee line under every figure was
 * removed at his request.
 */

/**
 * How long the book has been running, ticking every second.
 *
 * It counts UP from the start rather than down to the judge date, because the
 * question this page answers is "how much has it seen so far" — thirty days is
 * the promise, but a balance is only worth reading against the time that made
 * it.
 */
export function formatElapsed(ms: number): string {
  if (ms < 0) return "not started yet";
  const s = Math.floor(ms / 1000);
  const days = Math.floor(s / 86_400);
  const pad = (n: number) => String(n).padStart(2, "0");
  const clock = `${pad(Math.floor((s % 86_400) / 3600))}:${pad(
    Math.floor((s % 3600) / 60),
  )}:${pad(s % 60)}`;
  return days > 0 ? `${days}d ${clock}` : clock;
}

export function useElapsed(startIso: string | undefined): string {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  if (!startIso) return "—";
  return formatElapsed(now - new Date(startIso).getTime());
}

/** "+1.23 SOL" (Karthik, 2026-10-20: profits "as per the SOL value"). */
export function sol(v: number, signed = true): string {
  return `${signed && v >= 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(Math.abs(v) >= 100 ? 1 : 2)} SOL`;
}

function usd(value: string | number | null | undefined): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/** A figure as a percentage of the money the book started with. */
export function pctOfCapital(value: string | number | null | undefined,
                      capital: string | number): string {
  // Number(null) is 0, so a missing figure would otherwise print "+0.00%" --
  // "the book is exactly flat" -- which is a claim, not an absence.
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  const c = Number(capital);
  if (!Number.isFinite(n) || !Number.isFinite(c) || c === 0) return "—";
  return `${n >= 0 ? "+" : ""}${((100 * n) / c).toFixed(2)}%`;
}

function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function Figure({
  label,
  value,
  sub,
  hint,
  tone,
}: {
  label: string;
  value: string;
  /** A second line under the value, when a figure has one. */
  sub?: string;
  hint?: string;
  tone?: "up" | "down";
}) {
  return (
    <div className="rounded-lg border border-line bg-ink/[0.02] p-3">
      <div className="text-[11px] uppercase tracking-wider text-ink-dim">{label}</div>
      <div
        className={`mt-1 text-lg font-semibold tabular-nums ${
          tone === "up" ? "text-up" : tone === "down" ? "text-down" : ""
        }`}
      >
        {value}
      </div>
      {sub ? (
        <div className="text-[13px] tabular-nums text-ink-dim">{sub}</div>
      ) : null}
      {hint ? <div className="mt-1 text-[12px] text-ink-dim">{hint}</div> : null}
    </div>
  );
}

/**
 * What each 24 hours made, as a strip across the top so it is the second thing
 * read after the balance and needs no scrolling on a phone.
 *
 * Newest on the left. The day in progress is marked, because a part-day's
 * percentage sitting unlabelled beside whole ones invites reading a quiet
 * morning as a bad day.
 */
/**
 * Day 30, roughly (Karthik, 2026-09-27). The book trades a fixed $50 ticket,
 * so it grows by dollars a day rather than compounding: today's balance plus
 * the average finished day's profit for every day left to the judge date,
 * and the same at the worst finished day's pace. A guide, not a promise — it
 * rests on the few days there have been.
 */
export function day30(days: KarthikDay[], judgeAt: string, now = Date.now()) {
  const done = days.filter((d) => !d.running);
  if (done.length === 0 || days.length === 0) return null;
  const pnl = done.map((d) => Number(d.pnl_usd));
  const avg = pnl.reduce((a, b) => a + b, 0) / pnl.length;
  const worst = Math.min(...pnl);
  const balance = Number(days[0]!.balance_usd); // newest first, running day included
  const left = Math.max(0, (Date.parse(judgeAt) - now) / 86_400_000);
  // A wallet stops at $0: a bad enough pace would otherwise print a balance
  // below nothing (Boost Lab, 2026-10-13: -$1,070 at -$80 a day).
  return { expected: Math.max(0, balance + avg * left), worstPace: Math.max(0, balance + worst * left), avg, basedOn: done.length };
}

/** Also the Pool Lab's $10k book's days (2026-10-05), which has no judge date. */
/** Days, and with `trades` each box opens that day's trades (Karthik,
 *  2026-10-10: "if i click on daily profit box it show me all the trades it
 *  took that day"). A day holds the trades that CLOSED in it, as its profit does. */
/** The floor test (Karthik, 2026-10-11): four ways to treat the smallest
 *  pools, on the book's own trades from midnight Dubai 12 Oct onward. */
/** "If you had started on…" (Karthik, 2026-10-14: "show me profit if we
 *  started on 2nd oct, then 3rd oct ... show both in each lab and keep
 *  updating"): the same book from each Dubai midnight, same money and ticket. */
/** "$75 a trade in pools under $150k, $25 above" (Karthik, 2026-10-16). */
export function sizeWords(rows: [number | null, number][]): string {
  const k = (v: number) => `$${Math.round(v / 1000)}k`;
  return rows.map(([limit, stake], i) =>
    limit != null ? `$${stake} a trade in pools under ${k(limit)}` : `$${stake} ${i ? "above" : "a trade"}`).join(", ");
}

export function StartDates({ lines, capital, ticket, book, sizeText }: {
  lines: StartDate[]; capital: number; ticket: number; book: string; sizeText?: string;
}) {
  if (!lines.length) return null;
  const money = (v: string | number) => `$${Math.abs(Number(v)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const signed = (v: string) => `${Number(v) > 0 ? "+" : Number(v) < 0 ? "-" : ""}${money(v)}`;
  const tone = (v: string) => (Number(v) > 0 ? "text-up" : Number(v) < 0 ? "text-down" : "text-ink-3");
  return (
    // Its own open box (Karthik, 2026-10-14: "cant find this table"): it was
    // a collapsed line inside the book's panel.
    <Panel>
      <PanelHeader>
        <PanelTitle>
          {book} · if you had started on… · {money(capital).replace(".00", "")} at {sizeText ?? `${money(ticket).replace(".00", "")} a trade`}
        </PanelTitle>
      </PanelHeader>
      <div className="overflow-x-auto p-3" data-testid="start-dates">
      <table className="w-full min-w-[30rem] text-[13px] tabular-nums">
        <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
          <tr>
            <th className="py-1 pr-3 text-left font-normal">started (Dubai)</th>
            <th className="px-2 text-right font-normal">days</th>
            <th className="px-2 text-right font-normal">balance now</th>
            <th className="px-2 text-right font-normal">profit</th>
            <th className="px-2 text-right font-normal">×</th>
            <th className="px-2 text-right font-normal">lowest</th>
            <th className="px-2 text-right font-normal">trades</th>
            <th className="px-2 text-right font-normal">rugs</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((l) => (
            <tr key={l.start} className="border-t border-line/60">
              <td className="py-1.5 pr-3">
                {new Date(l.start).toLocaleDateString("en-GB", { timeZone: "Asia/Dubai", day: "numeric", month: "short" })}
              </td>
              <td className="px-2 text-right text-ink-3">{l.days.toFixed(1)}</td>
              <td className="px-2 text-right">{money(l.balance_usd)}</td>
              <td className={`px-2 text-right ${tone(l.pnl_usd)}`}>{signed(l.pnl_usd)}</td>
              <td className="px-2 text-right text-ink-3">{(Number(l.balance_usd) / capital).toFixed(2)}×</td>
              <td className="px-2 text-right text-ink-3">{money(l.lowest_usd)}</td>
              <td className="px-2 text-right">{l.trades}</td>
              <td className={`px-2 text-right ${l.rugs ? "text-down" : ""}`}>{l.rugs}</td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </Panel>
  );
}

export function FloorTest({ data }: { data: KarthikBook }) {
  const t = data.floor_test;
  if (!t) return null;
  const best = Math.max(...t.lines.map((l) => l.usd));
  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>Floor test · new coins only · $50 a trade</PanelTitle>
      </PanelHeader>
      <div className="overflow-x-auto p-3">
        <table className="w-full min-w-[30rem] text-[13px] tabular-nums" data-testid="floor-test">
          <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
            <tr>
              <th className="py-1 pr-3 text-left font-normal">rule</th>
              <th className="px-2 text-right font-normal">trades</th>
              <th className="px-2 text-right font-normal">rugs</th>
              <th className="px-2 text-right font-normal">result</th>
            </tr>
          </thead>
          <tbody>
            {t.lines.map((l) => (
              <tr key={l.key} className={`border-t border-line/60 ${l.usd === best && l.trades ? "font-semibold" : ""}`}>
                <td className="py-1.5 pr-3">{l.label}</td>
                <td className="px-2 text-right">{l.trades}</td>
                <td className={`px-2 text-right ${l.rugs ? "text-down" : ""}`}>{l.rugs}</td>
                <td className={`px-2 text-right ${l.usd > 0 ? "text-up" : l.usd < 0 ? "text-down" : "text-ink-3"}`}>
                  {l.usd >= 0 ? "+" : "-"}${Math.abs(l.usd).toFixed(2)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] text-ink-dim">
          Counts only coins bought from {new Date(t.since).toLocaleString("en-GB", { timeZone: "Asia/Dubai", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} Dubai,
          so no line was picked with hindsight, at the book&apos;s stake. The $40k floor for short names joined on 24 Oct; the
          “Floor $50k” line is the rule before it. Paper only; the real wallets are unchanged.
        </p>
      </div>
    </Panel>
  );
}

export function Days({ days, judgeAt, trades, real = true, mcaps = true }: {
  days: KarthikDay[]; judgeAt?: string; trades?: KarthikTrade[]; real?: boolean | string;
  /** False where the lab keeps no market caps (Steady Lab): the two columns go. */
  mcaps?: boolean;
}) {
  const [open, setOpen] = useState<number | null>(null);
  if (days.length === 0) return null;
  const guess = judgeAt ? day30(days, judgeAt) : null;
  const shown = open == null ? null : days.find((d) => d.n === open) ?? null;
  const inDay = shown && trades
    ? trades.filter((t) => {
        const at = Date.parse(t.closed_at ?? t.opened_at);
        return at >= Date.parse(shown.from) && at < Date.parse(shown.to);
      })
    : [];
  return (
    <div className="space-y-2">
    {/* Wrapped, not scrolled (Karthik, 2026-10-03: "so i dont need to slide"). */}
    <div className="grid grid-cols-[repeat(auto-fill,minmax(112px,1fr))] gap-2">
      {guess ? (
        <div
          className="rounded-lg border border-dashed border-accent/60 bg-accent/[0.06] p-2"
          data-testid="day-30"
          title={`If every day left is like the average finished day so far (${usd(String(guess.avg))} a day, from ${guess.basedOn} days). At the worst finished day's pace it would be ${usd(String(guess.worstPace))}.`}
        >
          <div className="text-[10px] uppercase tracking-wider text-accent">Day 30 · expected</div>
          <div className="mt-0.5 text-base font-semibold tabular-nums text-ink">
            ≈ {usd(String(Math.round(guess.expected)))}
          </div>
          <div className="text-[11px] tabular-nums text-ink-dim">
            worst-day pace {usd(String(Math.round(guess.worstPace)))}
          </div>
        </div>
      ) : null}
      {days.map((d) => {
        // Dollars only (Karthik, 2026-09-30): a % of the day's opening balance
        // shrinks as the balance grows while every trade stays $50.
        const pnl = Number(d.pnl_usd);
        return (
          <div
            key={d.n}
            data-testid={`day-${d.n}`}
            {...(trades ? {
              role: "button", tabIndex: 0, "aria-pressed": open === d.n,
              title: "Show this day's trades",
              onClick: () => setOpen(open === d.n ? null : d.n),
              onKeyDown: (e: React.KeyboardEvent) => {
                if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(open === d.n ? null : d.n); }
              },
            } : {})}
            className={`rounded-lg border p-2 ${
              open === d.n ? "border-accent ring-1 ring-accent" : d.running ? "border-dashed border-line" : "border-line"
            } bg-ink/[0.02]${trades ? " cursor-pointer hover:border-accent/60" : ""}`}
          >
            <div className="text-[10px] uppercase tracking-wider text-ink-dim">
              {d.label ?? `Day ${d.n}`}{d.running ? " · so far" : ""}
            </div>
            <div
              className={`mt-0.5 text-base font-semibold tabular-nums ${
                pnl >= 0 ? "text-up" : "text-down"
              }`}
            >
              {pnl >= 0 ? "+" : ""}
              {usd(d.pnl_usd)}
            </div>
            {d.pnl_sol != null ? (
              <div className="text-[11px] tabular-nums text-ink-2">{sol(d.pnl_sol)}</div>
            ) : null}
            <div className="text-[11px] tabular-nums text-ink-dim">
              {d.trades} trades
              {d.rugs != null ? (
                <span className={d.rugs ? "text-down" : ""}> · {d.rugs} rug{d.rugs === 1 ? "" : "s"}</span>
              ) : null}
            </div>
          </div>
        );
      })}
    </div>
    {shown ? (
      <div className="overflow-x-auto rounded-lg border border-line p-2" data-testid="day-trades">
        <div className="mb-1 flex items-center justify-between text-[11px] uppercase tracking-wider text-ink-2">
          <span>{shown.label ?? `Day ${shown.n}`} · {inDay.length} trades · {inDay.filter((t) => (t as KarthikTrade & { rugged?: boolean }).rugged ?? Number(t.pct) <= -50).length} rugs</span>
          <button type="button" className="text-accent hover:underline" onClick={() => setOpen(null)}>close</button>
        </div>
        {inDay.length === 0 ? (
          <p className="text-[12px] text-ink-dim">No trades closed this day.</p>
        ) : (
          <table className="w-full text-[13px]">
            <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
              <tr>
                <th className="py-1 pr-3 text-left font-normal">bought</th>
                <th className="py-1 pr-3 text-left font-normal">coin</th>
                <th className="py-1 pr-3 text-right font-normal">pool</th>
                {mcaps ? <McapHeads /> : null}
                <th className="py-1 pr-3 text-right font-normal">result</th>
                <th className="py-1 text-right font-normal">money</th>
                {real ? <th className="py-1 pl-3 text-right font-normal">{typeof real === "string" ? real : "real wallet"}</th> : null}
              </tr>
            </thead>
            <tbody>
              {inDay.map((t) => <Row key={`${t.mint ?? t.symbol}-${t.opened_at}`} trade={t} real={real} mcaps={mcaps} />)}
            </tbody>
          </table>
        )}
      </div>
    ) : null}
    </div>
  );
}

/** What the coins the rules refused would have made, per day (2026-10-22). */
export function RefusedDays({ days, total, coins }: {
  days: NonNullable<KarthikBook["refused_days"]>; total?: string;
  coins?: KarthikBook["refused_list"];
}) {
  const sum = Number(total ?? 0);
  // Karthik, 2026-11-03: a day's box opens onto the coins refused that day.
  const [open, setOpen] = useState<number | null>(null);
  const toggle = (n: number) => setOpen(open === n ? null : n);
  const inDay = coins && open != null ? coins.filter((c) => c.day === open) : [];
  return (
    <div data-testid="refused-days">
      <div className="mb-1 flex items-baseline justify-between gap-2 text-[11px] uppercase tracking-wider text-ink-dim">
        <span>Refused coins · what they would have made</span>
        <span className={`tabular-nums ${sum >= 0 ? "text-up" : "text-down"}`}>
          {sum >= 0 ? "+" : ""}{usd(String(sum))}
        </span>
      </div>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-1.5">
        {days.map((d) => {
          const pnl = Number(d.pnl_usd);
          return (
            <div key={d.n} data-testid={`refused-day-${d.n}`}
                 {...(coins ? {
                   role: "button", tabIndex: 0, "aria-pressed": open === d.n,
                   title: "Show the coins refused this day",
                   onClick: () => toggle(d.n),
                   onKeyDown: (e: React.KeyboardEvent) => {
                     if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(d.n); }
                   },
                 } : {})}
                 className={`rounded-md border p-1.5 ${open === d.n ? "border-accent ring-1 ring-accent"
                   : d.running ? "border-dashed border-line" : "border-line"} bg-ink/[0.02]${coins ? " cursor-pointer hover:border-accent/60" : ""}`}>
              <div className="text-[9px] uppercase tracking-wider text-ink-dim">Day {d.n}{d.running ? " · so far" : ""}</div>
              <div className={`text-[13px] font-semibold tabular-nums ${pnl > 0 ? "text-up" : pnl < 0 ? "text-down" : "text-ink-dim"}`}>
                {pnl > 0 ? "+" : ""}{usd(d.pnl_usd)}
              </div>
              <div className="text-[10px] tabular-nums text-ink-dim">
                {d.trades} coins{d.rugs ? <span className="text-down"> · {d.rugs} rug{d.rugs === 1 ? "" : "s"}</span> : null}
              </div>
            </div>
          );
        })}
      </div>
      {open != null ? (
        <div className="mt-2 overflow-x-auto rounded-lg border border-line p-2" data-testid="refused-day-coins">
          <div className="mb-1 flex items-center justify-between text-[11px] uppercase tracking-wider text-ink-2">
            <span>Refused · day {open} · {inDay.length} coins</span>
            <button type="button" className="text-accent hover:underline" onClick={() => setOpen(null)}>close</button>
          </div>
          {inDay.length === 0 ? (
            <p className="text-[12px] text-ink-dim">No refused coins closed this day.</p>
          ) : (
            <table className="w-full text-[13px]">
              <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
                <tr>
                  <th className="py-1 pr-3 text-left font-normal">bought</th>
                  <th className="py-1 pr-3 text-left font-normal">coin</th>
                  <th className="py-1 pr-3 text-right font-normal">pool</th>
                  <McapHeads />
                  <th className="py-1 pr-3 text-right font-normal">result</th>
                  <th className="py-1 text-right font-normal">money</th>
                </tr>
              </thead>
              <tbody>
                {inDay.map((t) => <Row key={`${t.mint}${t.opened_at}`} trade={t} real={false} />)}
              </tbody>
            </table>
          )}
        </div>
      ) : null}
      <p className="mt-1 text-[10px] text-ink-faint">
        $40k+ quiet coins (short names under $50k) the book&apos;s skips turned away, at its own stake, as if cash were always free.
      </p>
    </div>
  );
}

/** One closed trade; the Pool Lab's $10k book has no real-wallet column. */
/** Compact market cap: $46.7k, $3.2M. */
export function mcap(n: number | null | undefined): string {
  if (n == null) return "—";
  return n >= 1e6 ? `$${(n / 1e6).toFixed(1)}M` : `$${(n / 1e3).toFixed(1)}k`;
}

/** The two market-cap headers every closed-trade table puts after "pool". */
export function McapHeads() {
  return (
    <>
      <th className="py-1 pr-3 text-right font-normal">entry mcap</th>
      <th className="py-1 pr-3 text-right font-normal">exit mcap</th>
    </>
  );
}

export function Row({ trade, real = true, mcaps = true }: { trade: KarthikTrade; real?: boolean | string; mcaps?: boolean }) {
  const who = typeof real === "string" ? real : "main wallet";
  const pct = Number(trade.pct);
  return (
    <tr className="border-t border-line/60">
      <td className="whitespace-nowrap py-1.5 pr-3 tabular-nums">
        {new Date(trade.opened_at).toLocaleString("en-GB", {
          timeZone: "Asia/Dubai",
          day: "numeric",
          month: "short",
          hour: "2-digit",
          minute: "2-digit",
        })}
      </td>
      <td className="py-1.5 pr-3 font-medium">
        {trade.mint ? (
          // DexScreener's page for the token: its chart shows the price at the
          // minute the book bought and sold, so every row can be checked.
          <a
            href={`https://dexscreener.com/solana/${trade.mint}`}
            target="_blank"
            rel="noreferrer"
            className="text-accent underline-offset-2 hover:underline"
            title={`Verify ${trade.symbol || trade.mint} on DexScreener`}
          >
            {trade.symbol || `${trade.mint.slice(0, 6)}…`} <span aria-hidden>↗</span>
          </a>
        ) : (
          trade.symbol || "—"
        )}
      </td>
      <td className="py-1.5 pr-3 text-right tabular-nums text-ink-dim">
        {trade.pool_usd ? usd(trade.pool_usd) : "—"}
      </td>
      {mcaps ? <>
      <td className="py-1.5 pr-3 text-right tabular-nums text-ink-dim" data-testid="trade-mcap-open">
        {mcap(trade.mcap_open_usd)}
      </td>
      <td className="py-1.5 pr-3 text-right tabular-nums text-ink-dim" data-testid="trade-mcap-close">
        {mcap(trade.mcap_close_usd)}
      </td>
      </> : null}
      <td
        className={`py-1.5 pr-3 text-right tabular-nums ${
          pct >= 0 ? "text-up" : "text-down"
        }`}
      >
        {pct >= 0 ? "+" : ""}
        {pct.toFixed(2)}%
      </td>
      <td
        className={`py-1.5 text-right tabular-nums ${
          Number(trade.pnl_usd) >= 0 ? "text-up" : "text-down"
        }`}
      >
        {usd(trade.pnl_usd)}
      </td>
      {real ? <td className="py-1.5 pl-3 text-right text-[11px]" data-testid="trade-real">
        {trade.real?.status === "bought" ? (
          <span className="text-up" title={`The real ${who} bought this coin too`}>✓ bought</span>
        ) : trade.real ? (
          <span className="text-ink-3" title={`The real ${who} did not: ${trade.real.why ?? ""}`}>
            ✗ {trade.real.why}
          </span>
        ) : (
          <span className="text-ink-dim" title={`Before the ${who}'s current start`}>—</span>
        )}
      </td> : null}
    </tr>
  );
}

function bandLabel(lo: number, hi: number | null): string {
  const k = (n: number) => `$${Math.round(n / 1000)}k`;
  return hi == null ? `${k(lo)}+` : `${k(lo)}–${k(hi)}`;
}

function Signed({ line }: { line: KarthikWhatIfLine }) {
  const n = Number(line.pnl_usd);
  return (
    <span className={n >= 0 ? "text-up" : "text-down"}>
      {n >= 0 ? "+" : ""}
      {usd(line.pnl_usd)}{" "}
      <span className="text-[11px] opacity-80">
        ({Number(line.pnl_pct) >= 0 ? "+" : ""}
        {Number(line.pnl_pct).toFixed(1)}%)
      </span>
    </span>
  );
}

/**
 * IF EACH TRADE HAD BEEN (Karthik, 2026-09-27): every trade size down, every
 * pool floor across, one table in place of the side checks. Each cell is its
 * own book from the same start at that size, as many at once as its balance
 * allows (one at a time before 2026-10-03), on the
 * pools at or above that floor — the book's own walk, so skips, pool impact
 * at that size and the cash limit are the real book's.
 */
export function SizeGrid({ data }: { data: KarthikBook }) {
  const w = data.whatif;
  // Hidden, not broken, while an older API (no `cells`) is still serving.
  if (!w?.floors?.length || !w.sizes?.every((row) => Array.isArray(row.cells))) return null;
  return (
    <>
      {/* One table since 2026-10-04: the book starts on 1 Oct, so the second
          (from-1-Oct) table would repeat this one. Shown as balances. */}
      <GridPanel data={data} title={`If each trade had been — on 5x the money, from ${day(data.started_at)}`}
                 rows={w.sizes} value />
    </>
  );
}

function GridPanel({ data, title, rows, value = false, from, testId = "size-grid" }: {
  data: KarthikBook;
  title: string;
  rows: KarthikBook["whatif"]["sizes"];
  /** When the table counts from, if not the book's start. */
  from?: string;
  /** Show each cell as the balance now, with the change under it. */
  value?: boolean;
  testId?: string;
}) {
  const w = data.whatif;
  const k = (n: number) => `$${Math.round(n / 1000)}k`;
  const col = (f: KarthikBook["whatif"]["floors"][number]) =>
    !f.floor_usd ? "all coins" : f.cap_usd ? `${k(f.floor_usd)}–${k(f.cap_usd)}` : `${k(f.floor_usd)}+`;
  const key = (f: KarthikBook["whatif"]["floors"][number]) => `${f.floor_usd}-${f.cap_usd ?? ""}`;
  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>{title}</PanelTitle>
      </PanelHeader>
      <div className="overflow-x-auto p-3" data-testid={testId}>
        <table className="w-full min-w-[56rem] text-[12px] tabular-nums">
          <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
            <tr>
              <th className="py-1 pr-3 text-left font-normal">size</th>
              {w.floors.map((f) => (
                <th
                  key={key(f)}
                  className={`py-1 px-2 text-right font-normal ${f.book ? "rounded-t-md bg-accent/10 text-accent" : ""}`}
                >
                  {col(f)}
                  {f.replayed_below ? "*" : ""}
                  {f.book ? <div className="text-[10px] normal-case tracking-normal">this book</div> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.ticket_usd} className={`border-t border-line/60 ${s.current ? "font-semibold" : ""}`}>
                <td className="whitespace-nowrap py-1.5 pr-3">
                  {usd(s.ticket_usd).replace(".00", "")}
                  <span className="font-normal text-ink-dim"> on {usd(s.capital_usd).replace(".00", "")}</span>
                  {s.current ? <span className="ml-1 text-[10px] font-normal text-accent">now</span> : null}
                </td>
                {s.cells.map((c, i) => (
                  <td
                    key={key(w.floors[i]!)}
                    className={`whitespace-nowrap py-1.5 px-2 text-right ${w.floors[i]!.book ? "bg-accent/10" : ""}`}
                    title={`${c.trades} trades · ${c.rugs} rugs · lowest ${usd(c.lowest_usd)}`}
                  >
                    {value ? (
                      <>
                        <div className="font-semibold text-ink">{usd(c.balance_usd)}</div>
                        <div className="text-[11px]"><Signed line={c} /></div>
                      </>
                    ) : (
                      <Signed line={c} />
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] leading-relaxed text-ink-dim">
          Each cell is its own book from {day(from ?? data.started_at)} at that size, buying every
          {data.dip_buy ? "coin the rule takes" : "coin on pools at or above that floor"} while its balance has money free. Every size follows the book’s
          rules — the same skips, and the same stake on every coin (the book’s $50 is the “now” row), so the
          “now” row in the “this book” column is the book itself. Hover a cell for its trades, rugs and lowest
          balance. A look back, not a test.
          {w.floors.some((f) => f.replayed_below)
            ? " * real-time trades only: the $40k–$50k pools count from 3 Oct and the $50k–$75k pools from 26 Sep, when their paper arms went live. Below $50k only names of 5 letters or fewer are bought."
            : null}
        </p>
      </div>
    </Panel>
  );
}

/**
 * THE RULE BOOK (Karthik, 2026-09-27): the book's rules in plain words, for
 * anyone reading the page. Every number comes from the API, so the words
 * cannot drift from what the book actually does.
 */
export function RuleBook({ data }: { data: KarthikBook }) {
  const pool = data.pools_usd?.[0];
  const top = data.pools_usd?.[1];
  const ageMin = data.max_entry_age_s ? data.max_entry_age_s / 60 : null;
  const rugEvery = data.rugs > 0 ? Math.round(data.trades / data.rugs) : null;
  const rules: [string, string][] = [
    ["What it buys", "New pump.fun coins right after they “graduate” — finish their launch and open a real trading pool. About 1,000 do that every day."],
    ...(data.dip_buy?.quiet ? [["Quiet Small Pool", `${data.dip_buy.quiet.entry_s} seconds after graduating, if the pool holds ${data.dip_buy.quiet.pool_sol[0]}–${data.dip_buy.quiet.pool_sol[1]} SOL and is down no more than ${data.dip_buy.quiet.max_drop_pct}% from its high. Sells at +${data.dip_buy.quiet.target_pct}% or ${data.dip_buy.quiet.stop_pct}% after costs, else at ${data.dip_buy.quiet.hold_min} minutes. Any name.`] as [string, string]] : []),
    ...(data.dip_buy ? [["Dip Buy", `${data.dip_buy.entry_s} seconds after graduating, only if the price is ${data.dip_buy.dip_pct[0]}–${data.dip_buy.dip_pct[1]}% below its peak so far and the name has 1–${data.dip_buy.name_max} letters (coins with no name are skipped).`] as [string, string]] : []),
    ...(pool ? [["Only big pools", (top ? `The pool must hold between ${usd(pool).replace(".00", "")} and ${usd(top).replace(".00", "")}.` : `The pool must hold ${usd(pool).replace(".00", "")} or more.`)
      + (data.short_name_pool && data.short_name_pool[0] > pool
        ? ` Below ${usd(data.short_name_pool[0]).replace(".00", "")} only coins with a name of ${data.short_name_pool[1]} letters or fewer (spaces not counted).` : "")] as [string, string]] : []),
    ...(data.big_pool_usd ? [["Big pools only when busy", `A pool of ${usd(data.big_pool_usd).replace(".00", "")} or more is bought only if it already had ${data.big_min_buys} or more buys in the 5 minutes before. Busy big pools kept rising; quiet ones drifted and held the rugs. Applied from the first trade.`] as [string, string]] : []),
    ...(data.skip_pools_usd ? [["Skips $150k–$200k pools", `No pools between ${usd(data.skip_pools_usd[0]).replace(".00", "")} and ${usd(data.skip_pools_usd[1]).replace(".00", "")}: they lost money in every period tested, and on the real wallet too. Applied from the first trade.`] as [string, string]] : []),
    ...(data.pump_catcher?.skip_pools_usd?.length ? [["Skips 3 losing pool sizes", `No pools of ${data.pump_catcher.skip_pools_usd.map(([lo, hi]) => hi ? `${usd(lo).replace(".00", "")}–${usd(hi).replace(".00", "")}` : `${usd(lo).replace(".00", "")} or more`).join(", ")}: together they lost $232 on the first 936 trades. Added on 30 Oct after looking, applied from the first trade, so only trades from 30 Oct on test it. Pools of $1.2M and more were bought again from 31 Oct to 3 Nov, then skipped again (they lost $93 over the lab's history).`] as [string, string]] : []),
    ...(data.rugged_name_hours ? [["No rebuying a rugged name", `A name is not bought again for ${data.rugged_name_hours} hours after one of this book's coins with that name rugged.${data.rugged_name_skipped ? ` ${data.rugged_name_skipped} skipped so far.` : ""}`] as [string, string]] : []),
    ...(data.skip_spaced_names ? [["No spaced names", `It skips coins whose name has a space (“GTA 6 Coin”, “Riot Games”): about one in five of them rugged.${data.spaced_name_skipped ? ` ${data.spaced_name_skipped} skipped so far.` : ""}`] as [string, string]] : []),
    ...(data.skip_unnamed_dubai_hours ? [["No unnamed coins in the evening", `It skips coins with no name bought from ${data.skip_unnamed_dubai_hours[0]}:00 to midnight Dubai: they rugged far more often.${data.unnamed_evening_skipped ? ` ${data.unnamed_evening_skipped} skipped so far.` : ""}`] as [string, string]] : []),
    ...(data.skip_no_open_buy ? [["Needs a buy at the open", `It skips a coin whose pool nobody bought when it opened (no pump.fun BOOST buy): about one in four of them rugged.${data.pump_catcher?.open_buy_ok ? ` Not for coins bought ${data.pump_catcher.open_buy_ok[0]} s or more after graduating, or in pools under ${usd(data.pump_catcher.open_buy_ok[1]).replace(".00", "")} (31 Oct).` : ""}${data.no_open_buy_skipped ? ` ${data.no_open_buy_skipped} skipped so far.` : ""}`] as [string, string]] : []),
    ...(data.blocked_names?.length ? [["Blocked names", `Never buys coins named ${data.blocked_names.join(", ")} (any spacing or capitals).${data.blocked_name_skipped ? ` ${data.blocked_name_skipped} skipped so far.` : ""}`] as [string, string]] : []),
    ...(data.skip_ai_pools_usd ? [["No AI fakes in small pools", `It skips coins named after AI products (DeepSeek, OpenAI, Grok…) in pools between ${usd(data.skip_ai_pools_usd[0]).replace(".00", "")} and ${usd(data.skip_ai_pools_usd[1]).replace(".00", "")}: since 9 Oct about one in four of them rugged. A rule for the current wave, reviewed weekly.`] as [string, string]] : []),
    ...(data.quiet_max_txs ? [["Only quiet pools", `Fewer than ${data.quiet_max_txs} trades in the pool so far when it buys. A busy start is skipped.`] as [string, string]] : []),
    ...(ageMin ? [["Only fresh coins", `It buys within ${ageMin} minutes of the coin graduating, or not at all. A late buy sits in the danger zone when creators sell.`] as [string, string]] : []),
    data.many_at_once_since
      ? ["Several at once", `It buys every coin that passes while at least ${usd(data.ticket_usd)} of the balance is free, so it can hold several at once.`]
      : ["One at a time", "While it holds a coin, the next one is skipped. It can never be caught in two bad coins at once."],
    ["Trade size", data.pump_catcher?.share_pct
      ? `${data.pump_catcher.share_pct}% of the balance on each trade, never more than ${usd(data.pump_catcher.share_max_usd ?? 0).replace(".00", "")}, from a ${usd(data.capital_usd)} start. Bigger orders move these young pools' price more, so the cap stays.`
      : data.tickets_by_pool?.length
      ? `${sizeWords(data.tickets_by_pool)}${data.tickets_by_pool.length === 1 ? " on every coin" : ""}, from a ${usd(data.capital_usd)} balance${data.tickets_by_pool.length > 1 ? ": more where the profit is (small pools), less where it is thin" : ""}.${data.quiet_stake && data.quiet_stake[1] !== data.tickets_by_pool[0]?.[1] ? ` A quiet small-pool coin (at most ${data.quiet_stake[0]} buys in the 5 minutes before) gets $${data.quiet_stake[1]}: those earned about five times more.` : ""}`
      : `${usd(data.ticket_usd)} per trade, from a ${usd(data.capital_usd)} balance.`],
    data.pump_catcher
      ? [data.dip_buy ? "Dip Buy sells" : "Sells", `The moment it is up ${data.pump_catcher.target_pct}% after fees and price impact (at the next price reading).${data.pump_catcher.check_min ? ` If it is down at ${data.pump_catcher.check_min} minutes it sells then, like Karthik's Lab;` : ""} otherwise ${data.pump_catcher.hold_min} minutes after buying. No stop-loss.`]
      : ["Always sells", `Exactly ${data.hold_minutes} minutes after buying. No price targets, no stop-loss — the clock decides.`],
    ["The risk", `If a coin's creator drains the pool (a “rug”), that trade loses almost all of it.${rugEvery ? ` So far about 1 in ${rugEvery} trades.` : ""}`],
    ["Paper money", data.dip_buy
      ? "A simulation on real on-chain prices. USER 1 and the main wallet do not follow this rule: they still buy the old rule's coins."
      : data.pump_catcher
      ? "A simulation on real market prices. USER 1 follows it with real money ($2 a trade from 27 Oct, $15 from 31 Oct), the 30 Oct pool-size skip included."
      : "A simulation on real market prices. The real wallets run their own settings ($50k+ pools, their own trade sizes) and do not follow this book's newer rules."],
  ];
  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>Rule book</PanelTitle>
      </PanelHeader>
      <ul className="space-y-1.5 p-3 text-[13px] leading-relaxed">
        {rules.map(([title, body]) => (
          <li key={title} className="flex gap-2">
            <span aria-hidden className="mt-[7px] size-1.5 shrink-0 rounded-full bg-accent" />
            <span>
              <b className="text-ink">{title}:</b> <span className="text-ink-dim">{body}</span>
            </span>
          </li>
        ))}
      </ul>
      {data.max_entry_age_since ? (
        <p className="px-3 pb-3 text-[11px] text-ink-dim">
          The fresh-coin rule was added on {day(data.max_entry_age_since)} and replayed from the
          first day, like every other rule here.
        </p>
      ) : null}
    </Panel>
  );
}

const TRADES_OPEN_KEY = "memescope.karthikTradesOpen";

/**
 * Every trade the book took, folded away by default (Karthik, 2026-09-25):
 * the list is long and grows all day, and the figures above answer most
 * visits. The header keeps the count, and the choice to keep it open is
 * remembered in this browser.
 */
export function TradeList({ data }: { data: KarthikBook }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    try {
      setOpen(window.localStorage.getItem(TRADES_OPEN_KEY) === "open");
    } catch {
      // Folded by default.
    }
  }, []);
  function toggle() {
    const next = !open;
    setOpen(next);
    try {
      window.localStorage.setItem(TRADES_OPEN_KEY, next ? "open" : "closed");
    } catch {
      // Kept for this visit only.
    }
  }

  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>
          Every trade{" "}
          <span className="font-normal text-ink-dim">
            &middot; {data.trades_list.length} closed &middot; sells at {data.hold_minutes} minutes
            {data.busy_skipped ? ` · ${data.busy_skipped} let go while holding one` : ""}
            {data.skipped ? ` · ${data.skipped} skipped for want of cash` : ""}
          </span>
        </PanelTitle>
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          aria-controls="karthik-trade-list"
          className="ml-auto rounded-md border border-line px-2.5 py-1 text-xs text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
        >
          {open ? "Hide ▴" : "Show ▾"}
        </button>
      </PanelHeader>
      {open ? (
        <div id="karthik-trade-list">
          {data.trades_list.length === 0 ? (
            <EmptyState
              title="No trades yet"
              body="The rule buys a graduation over $40k (short names under $50k) whose pool is still quiet. On the arm it copies that is about sixty a day, so the first one usually arrives within the hour."
            />
          ) : (
            <div className="overflow-x-auto p-3">
              <table className="w-full text-[13px]">
                <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
                  <tr>
                    <th className="py-1 pr-3 text-left font-normal">bought</th>
                    <th className="py-1 pr-3 text-left font-normal">coin</th>
                    <th className="py-1 pr-3 text-right font-normal">pool</th>
                    <McapHeads />
                    <th className="py-1 pr-3 text-right font-normal">result</th>
                    <th className="py-1 text-right font-normal">money</th>
                    <th className="py-1 pl-3 text-right font-normal">{data.real_wallet ?? "real wallet"}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.trades_list.map((trade) => (
                    <Row key={`${trade.symbol}-${trade.opened_at}`} trade={trade} real={data.dip_buy ? false : data.real_wallet ?? true} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : null}
    </Panel>
  );
}

/** Top right: every graduation seen since the book opened, bought or not
    (Karthik, 2026-09-27). Refreshes with the book, once a minute. */
export function GraduationsSeen({ count, rugs }: {
  count: number | undefined;
  rugs?: KarthikBook["graduations_rugged"];
}) {
  if (count === undefined) return null;
  return (
    <div className="text-right" data-testid="graduations-seen">
      <div className="text-lg font-semibold tabular-nums text-accent">
        {count.toLocaleString("en-US")}
      </div>
      <div className="text-[11px] uppercase tracking-wider text-ink-dim">
        graduations seen &middot; taken or not
      </div>
      {rugs && rugs.measured > 0 ? (
        <div className="mt-0.5 text-[11px] text-ink-dim" data-testid="graduations-rugged">
          <span className="font-semibold tabular-nums text-down">
            {rugs.rugged.toLocaleString("en-US")}
          </span>{" "}
          rugged ({Math.round((100 * rugs.rugged) / rugs.measured)}%) &middot; fell 80%+ in
          their first hour, of {rugs.measured.toLocaleString("en-US")} checked
        </div>
      ) : null}
    </div>
  );
}

function money(value: string): string {
  return `$${Math.round(Number(value)).toLocaleString("en-US")}`;
}

/** Under the pool box: who put money into the coins the book bought, from
    graduation to the book's sell, read on-chain (Karthik, 2026-09-27). */
export function MoneyIn({ flows }: { flows: KarthikFlows | undefined }) {
  if (!flows || flows.measured === 0) return null;
  const rows: [string, string, string, string][] = [
    ["Owners & related wallets", flows.insider_buy_usd, flows.insider_sell_usd, "text-warn"],
    ["Other traders", flows.other_buy_usd, flows.other_sell_usd, "text-ink"],
  ];
  return (
    <div
      className="ml-auto mt-2 w-fit max-w-[19rem] rounded-md border border-line bg-canvas/85 px-3 py-2 text-[11px] backdrop-blur-sm"
      data-testid="money-in"
    >
      <div className="uppercase tracking-wider text-ink-dim">Money in our coins</div>
      <table className="mt-1 tabular-nums">
        <thead>
          <tr className="text-ink-dim">
            <th />
            <th className="px-2 text-right font-normal">bought</th>
            <th className="text-right font-normal">sold</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([who, bought, sold, tone]) => (
            <tr key={who}>
              <td className={`pr-2 ${tone}`}>{who}</td>
              <td className="px-2 text-right font-medium text-ink">{money(bought)}</td>
              <td className="text-right text-ink-2">{money(sold)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-1 leading-snug text-ink-dim">
        {flows.other_buyers.toLocaleString("en-US")} other buyers.
        {flows.insider_bought_trades !== undefined
          ? ` Owners bought in ${flows.insider_bought_trades} and sold in ${flows.insider_sold_trades} of ${flows.measured} trades — mostly one big buy at graduation that makes the pool deep.`
          : ` Owners sold in ${flows.insider_sold_trades} of ${flows.measured} trades.`}{" "}
        Graduation to our sell, on-chain{flows.measured < flows.trades ? ` · ${flows.measured} of ${flows.trades} trades read so far` : ""}.
      </div>
    </div>
  );
}

/** Pool floors, as the grid below uses them: each counts every trade at or above it. */
const POOL_FLOORS = [40_000, 50_000, 75_000, 100_000, 150_000, 200_000];

/** Under the count: how many of the book's trades each pool floor took, and
    what they made (Karthik, 2026-09-27: "75k+, 100k+ like this", not bands).
    From the trade list, so it moves with it. */
export function PoolTrades({ trades }: { trades: KarthikTrade[] }) {
  const rows = POOL_FLOORS.map((floor) => {
    const above = trades.filter((t) => t.pool_usd !== null && Number(t.pool_usd) >= floor);
    return {
      label: `$${floor / 1000}k+`,
      trades: above.length,
      pnl: above.reduce((sum, t) => sum + Number(t.pnl_usd), 0),
    };
  }).filter((r) => r.trades > 0);
  if (!rows.length) return null;
  return (
    <div
      className="ml-auto mt-2 w-fit rounded-md border border-line bg-canvas/85 px-3 py-2 text-[11px] backdrop-blur-sm"
      data-testid="pool-trades"
    >
      <div className="uppercase tracking-wider text-ink-dim">Trades by pool size</div>
      <table className="mt-1 tabular-nums">
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td className="pr-4 text-ink-2">{r.label}</td>
              <td className="pr-3 text-right font-medium text-ink">{r.trades}</td>
              <td className={`text-right ${r.pnl < 0 ? "text-down" : "text-up"}`}>
                {r.pnl < 0 ? "-" : "+"}${Math.abs(r.pnl).toFixed(2)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** "$10.2M", "$850k". */
function short(value: string | number): string {
  const n = Number(value);
  if (n >= 1e6) return `$${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `$${Math.round(n / 1e3)}k`;
  return `$${Math.round(n)}`;
}

/** "What if we have 2, 3, 4 user wallets etc upto 10, in one big box, and day 30"
    (Karthik, 2026-10-24): every wallet buys every coin the book buys, the later
    ones paying more price impact, so each extra wallet adds a little less. */
export function WalletCountsBox({ w }: { w: WalletCounts }) {
  const money = (v: number) => `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
  const signed = (v: number) => `${v >= 0 ? "+" : ""}${money(v)}`;
  const best = w.counts.reduce((a, c) => (c.pnl_usd > a.pnl_usd ? c : a), w.counts[0]!);
  const top = Math.max(...w.counts.map((c) => Math.max(c.day30_pnl_usd, c.pnl_usd)), 1);
  return (
    <section className="wallet-counts" data-testid="wallet-counts">
      <div className="wallet-counts__glow" aria-hidden />
      <header className="relative flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-accent">What if · user wallets</p>
          <h3 className="mt-1 font-brand text-xl font-semibold text-ink sm:text-2xl">1 to {w.counts.length} wallets on this book</h3>
          <p className="mt-1 max-w-[70ch] text-[12px] leading-relaxed text-ink-2">
            Each wallet starts with {money(w.start_usd)} at {w.share_pct ? `${w.share_pct}% of its balance a trade (max $${w.share_max_usd})` : sizeWords(w.tickets_by_pool)} and buys every coin the book buys{w.per_coin ? `, at most ${w.per_coin} wallets per coin (USER 1 first): later buyers pay the earlier ones' price push, and past ${w.per_coin} the last one would lose, so the rest stay out ("no room")` : ""}.
            They buy one after another, so each extra wallet pays a little more price impact and adds a little less.
          </p>
        </div>
        <div className="rounded-xl border border-line bg-ink/[0.03] px-3 py-2 text-right">
          <div className="text-[10px] uppercase tracking-wider text-ink-3">Most profit</div>
          <div className="font-brand text-lg font-semibold text-up tabular-nums">{signed(best.pnl_usd)}</div>
          <div className="text-[11px] text-ink-3">with {best.wallets} wallets</div>
        </div>
      </header>
      <div className="relative mt-4 overflow-x-auto">
        <table className="w-full min-w-[46rem] text-[13px] tabular-nums">
          <thead className="text-[10px] uppercase tracking-wider text-ink-3">
            <tr>
              <th className="py-1.5 pr-3 text-left font-normal">Wallets</th>
              <th className="py-1.5 pr-3 text-right font-normal">Money in</th>
              <th className="py-1.5 pr-3 text-left font-normal">Profit now · {w.days_elapsed} days</th>
              <th className="py-1.5 pr-3 text-right font-normal">Return</th>
              <th className="py-1.5 pr-3 text-right font-normal">Day {w.days_target} expected</th>
              <th className="py-1.5 text-left font-normal">Each wallet</th>
            </tr>
          </thead>
          <tbody>
            {w.counts.map((c) => (
              <tr key={c.wallets} data-testid={`wallets-${c.wallets}`}
                  className={`wallet-counts__row ${c.wallets === best.wallets ? "is-best" : ""}`}>
                <td className="py-2 pr-3">
                  <span className="wallet-counts__n">{c.wallets}</span>
                </td>
                <td className="py-2 pr-3 text-right text-ink-2">{money(c.put_in_usd)}</td>
                <td className="py-2 pr-3">
                  <div className="flex items-center gap-2">
                    <div className="wallet-counts__track">
                      <span className="wallet-counts__bar" style={{ width: `${Math.max(2, (100 * Math.max(c.pnl_usd, 0)) / top)}%` }} />
                    </div>
                    <span className={`min-w-[5.5rem] text-right font-semibold ${c.pnl_usd >= 0 ? "text-up" : "text-down"}`}>{signed(c.pnl_usd)}</span>
                  </div>
                </td>
                <td className="py-2 pr-3 text-right text-ink-2">{c.return_pct.toFixed(0)}%</td>
                <td className="py-2 pr-3 text-right">
                  <span className={`font-semibold ${c.day30_pnl_usd >= 0 ? "text-accent" : "text-down"}`}>{signed(c.day30_pnl_usd)}</span>
                  <div className="text-[10px] text-ink-3">balance {money(c.day30_balance_usd)}</div>
                </td>
                <td className="py-2">
                  <div className="flex flex-wrap gap-1">
                    {c.per_wallet.map((p, i) => (
                      <span key={i} title={`USER ${i + 1}: ${p.trades} trades, ${p.rugs} rugs`}
                            className={`wallet-counts__chip ${p.pnl_usd < 0 ? "is-down" : ""}`}>{p.trades === 0 ? "no room" : signed(p.pnl_usd)}</span>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="relative mt-3 text-[11px] leading-relaxed text-ink-3">
        Day {w.days_target} expected = profit so far ÷ {w.days_elapsed} days × {w.days_target}: the pace so far carried forward, not a promise.
        Paper estimate on the book&apos;s own trades — real fills, and several wallets buying the same small pool within seconds, can do worse.
      </p>
    </section>
  );
}

/** Money flowing into pump.fun, day by day since the book opened (Karthik,
    2026-09-30). Its own call, so a slow count never holds up the book. */
export function PumpfunMoneyTable({ days, graduationSol }: {
  days: PumpfunDay[];
  graduationSol: number;
}) {
  if (!days.length) return null;
  return (
    <Panel>
      <PanelHeader>
        <PanelTitle>Money into pump.fun, day by day</PanelTitle>
      </PanelHeader>
      <div className="overflow-x-auto p-3">
        <table className="w-full min-w-[44rem] text-[12px] tabular-nums" data-testid="pumpfun-days">
          <thead className="text-[11px] uppercase tracking-wider text-ink-dim">
            <tr>
              <th className="py-1.5 pr-2 text-left font-normal">Day (Dubai)</th>
              <th className="px-2 text-right font-normal">Coins launched</th>
              <th className="px-2 text-right font-normal">Graduated</th>
              <th className="px-2 text-right font-normal">Paid into graduated coins</th>
              <th className="px-2 text-right font-normal">In new pools at 2 min</th>
              <th className="px-2 text-right font-normal">$40k+ pools</th>
              <th className="px-2 text-right font-normal">Big first buy</th>
              <th className="pl-2 text-right font-normal">Small first buy</th>
            </tr>
          </thead>
          <tbody>
            {days.map((d) => (
              <tr key={d.day} className="border-t border-line">
                <td className="whitespace-nowrap py-1.5 pr-2 text-ink">
                  {new Date(`${d.day}T00:00:00`)
                    .toLocaleDateString("en-GB", { day: "numeric", month: "short" })
                    .replace("Sept", "Sep")}
                  {d.running ? <span className="ml-1 text-ink-dim">· so far</span> : null}
                </td>
                <td className="px-2 text-right text-ink-2">{d.launches.toLocaleString()}</td>
                <td className="px-2 text-right text-ink-2">{d.graduations.toLocaleString()}</td>
                <td className="px-2 text-right text-ink">{d.into_curves_usd ? short(d.into_curves_usd) : "—"}</td>
                <td className="px-2 text-right text-ink">{short(d.pools_usd)}</td>
                <td className="px-2 text-right text-accent">{d.pools_40k}</td>
                <td className="px-2 text-right text-ink" data-testid="first-buy-big">{d.first_buy_big == null ? "—" : `${d.first_buy_estimated ? "≈" : ""}${d.first_buy_big}`}</td>
                <td className="pl-2 text-right text-ink-2">{d.first_buy_mid == null ? "—" : `${d.first_buy_estimated ? "≈" : ""}${d.first_buy_mid}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] leading-relaxed text-ink-dim">
          What this lab saw each calendar day. A coin graduates when {graduationSol} SOL has been
          paid into it, so &ldquo;paid into graduated coins&rdquo; is {graduationSol} SOL a graduation at
          that day&apos;s SOL price. &ldquo;In new pools&rdquo; is every graduated pool&apos;s depth two
          minutes in, owners&apos; bait money included. Hours the server was off are missing (30
          Sep, 2:09–6:27 AM). &ldquo;Big first buy&rdquo;: pools one buyer filled with about 150 SOL
          in the second they graduated, read on chain. Hundreds a day until 27 Oct; they made the
          lab&apos;s October profit. &ldquo;Small first buy&rdquo;: the same buy at about 60 SOL, as since
          27 Oct. When the big count climbs back toward 100+ a day, the lab&apos;s trades should return.
          &ldquo;≈&rdquo; (1–25 Oct, before the recorder): estimated from 60 random graduations a day
          read on chain, good to about a third either way.
        </p>
      </div>
    </Panel>
  );
}

export function PumpfunMoney() {
  const q = usePumpfunDays();
  if (!q.data) return null;
  return <PumpfunMoneyTable days={q.data.days} graduationSol={q.data.graduation_sol} />;
}

/** Each trading wallet started with $100 (Karthik, 2026-10-02: "main 50
 * from my side, other 50 belongs to rafiq ... paper 1 and 2 100 each"). */
const PUT_IN_PER_WALLET_USD = 100;
/** Karthik's half of the main wallet; Rafiq owns the other. */
const KARTHIK_SHARE_OF_MAIN = 0.5;
const MAIN_LABEL = "Karthik";

/**
 * REAL MONEY, at a glance (Karthik, 2026-10-02: "just to check from mobile or
 * other laptop"): the main wallet and each user wallet that is trading, down
 * the page, each one's profit from closed trades since its money went in (the
 * main wallet from the partnership's start, 28 Sep), then the total on what
 * the wallets were given and Karthik's own share on what he put in.
 */
export function RealWallets({ wallets, totalValue }: {
  wallets: WalletProfit[] | undefined;
  totalValue?: string | null;
}) {
  if (!wallets?.length) return null;
  const profit = (w: WalletProfit) => Number(w.all_pnl_usd);
  const total = wallets.reduce((acc, w) => acc + profit(w), 0);
  const putIn = wallets.length * PUT_IN_PER_WALLET_USD;
  const isMain = (w: WalletProfit) => w.label === MAIN_LABEL;
  const share = wallets.reduce(
    (acc, w) => acc + profit(w) * (isMain(w) ? KARTHIK_SHARE_OF_MAIN : 1), 0);
  const mine = putIn - (wallets.some(isMain)
    ? PUT_IN_PER_WALLET_USD * (1 - KARTHIK_SHARE_OF_MAIN) : 0);
  const tone = (n: number) => (n > 0 ? "text-up" : n < 0 ? "text-down" : "text-ink");
  const signed = (n: number) => `${n > 0 ? "+" : ""}${usd(n)}`;
  const onWhat = (n: number, base: number) =>
    `${n > 0 ? "+" : ""}${((n / base) * 100).toFixed(2)}% on ${usd(base)}`;
  return (
    <div className="max-w-sm rounded-lg border border-line p-3" data-testid="real-wallets">
      {/* Each wallet: what it is worth now, then what its trades made. */}
      <div className="grid grid-cols-[1fr_auto_auto] items-baseline gap-x-4 gap-y-0.5 text-sm">
        {wallets.map((w) => (
          <Fragment key={w.label}>
            {/* "Paper 1", not "USER 1", on this page (Karthik, 2026-10-02). */}
            <span className="text-ink-2">{w.label.replace(/^USER /, "Paper ")}</span>
            <span className="text-right tabular-nums text-ink">
              {w.value_usd != null ? usd(w.value_usd) : "—"}
            </span>
            <span className={`text-right tabular-nums ${tone(profit(w))}`}>
              {signed(profit(w))}
            </span>
          </Fragment>
        ))}
        <span className="mt-1 border-t border-line pt-1.5 font-medium text-ink">Total</span>
        <span className="mt-1 border-t border-line pt-1.5 text-right font-semibold tabular-nums text-ink">
          {totalValue != null ? usd(totalValue) : "—"}
        </span>
        <span className={`mt-1 border-t border-line pt-1.5 text-right font-semibold tabular-nums ${tone(total)}`}>
          {signed(total)}
        </span>
        <span className="col-span-3 text-right text-[11px] tabular-nums text-ink-dim">
          {onWhat(total, putIn)}
        </span>
        <span className="font-medium text-ink">Your share</span>
        <span />
        <span className={`text-right font-semibold tabular-nums ${tone(share)}`}>
          {signed(share)}
        </span>
        <span className="col-span-3 text-right text-[11px] tabular-nums text-ink-dim">
          {onWhat(share, mine)}
        </span>
      </div>
    </div>
  );
}

function RealWalletsLive() {
  const q = useWalletsProfit();
  return <RealWallets wallets={q.data?.wallets} totalValue={q.data?.total_value_usd} />;
}

/** `variant="pump"`: Pump Catcher Lab (2026-10-24) -- the same page on the same
 *  coins and rules, every trade sold at +30% or 10 minutes instead of 5. */
export function KarthikLabPage({ variant = "karthik" }: { variant?: "karthik" | "pump" } = {}) {
  const { data, isLoading, isError, refetch } = useKarthikBook(variant);

  if (isLoading) return <Skeleton className="h-64 w-full" />;
  if (isError || !data) {
    return (
      <ErrorState
        title={variant === "pump" ? "Could not load the Pump Catcher Lab" : "Could not load Karthik's book"}
        body="The book is a walk over the arm's own closed trades, so this failing means the page could not reach the API — not that the arm has stopped trading."
        onRetry={() => void refetch()}
      />
    );
  }
  return (
    <div className="min-w-0 space-y-4">
      {/* The thirty pre-buy checks, live, on top (Karthik, 2026-10-03). */}
      <CheckpointLive />
      {/* UAE and USA clocks (Karthik, 2026-10-04). */}
      <WorldClocks />
      {/* USER 1's real trades on this lab (Karthik, 2026-10-27). */}
      {variant === "pump" ? <User1Real /> : null}
      <BookBody data={data} variant={variant} />
      {/* One month at a time (Karthik, 2026-11-01): October closed into its own box. */}
      {variant === "pump" ? closedMonths().map(([m, title]) => <MonthBox key={m} month={m} title={title} />) : null}
    </div>
  );
}

/** Every finished Dubai month since the lab opened (October 2026), newest first. */
function closedMonths(now = new Date()): [string, string][] {
  const dubai = new Date(now.getTime() + 4 * 3_600_000);
  const out: [string, string][] = [];
  for (let y = dubai.getUTCFullYear(), m = dubai.getUTCMonth() - 1; y > 2026 || (y === 2026 && m >= 9); m--) {
    if (m < 0) { m = 11; y--; if (y < 2026 || (y === 2026 && m < 9)) break; }
    const d = new Date(Date.UTC(y, m, 1));
    out.push([`${y}-${String(m + 1).padStart(2, "0")}`,
              d.toLocaleString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" })]);
  }
  return out;
}

/** A finished month of the Pump Catcher Lab, folded away until opened. */
function MonthBox({ month, title }: { month: string; title: string }) {
  const [open, setOpen] = useState(false);
  const { data, isLoading, isError } = usePumpCatcherMonth(month, open);
  return (
    <details className="rounded-xl border border-line bg-surface" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer select-none px-4 py-3 text-sm font-semibold text-ink">
        {title} · closed month{data ? ` · ${Number(data.pnl_usd) >= 0 ? "+" : "−"}${usd(Math.abs(Number(data.pnl_usd)))} on ${usd(data.capital_usd)}, ${data.trades} trades` : ""}
      </summary>
      <div className="space-y-4 border-t border-line p-4">
        {isLoading ? <Skeleton className="h-64 w-full" /> : isError || !data
          ? <p className="text-[13px] text-ink-dim">{title} could not be loaded.</p>
          : <BookBody data={data} variant="pump" archive />}
      </div>
    </details>
  );
}

/** Everything the page says about one book: a month, or the whole run. */
function BookBody({ data, variant, archive = false }: {
  data: KarthikBook; variant: "karthik" | "pump"; archive?: boolean;
}) {
  const elapsed = useElapsed(data.started_at);

  // Profits move with SOL (Karthik, 2026-10-20: "the profit shud flactuate as
  // per Sol value"): each figure is its SOL at SOL's price now. The fixed-dollar
  // figure stays in the hint.
  const s = data.in_sol;
  const pnlNow = s ? s.pnl_usd_now : Number(data.pnl_usd);
  const up = pnlNow >= 0;
  const solDays = s ? data.days.map((d) => d.pnl_sol != null
    ? { ...d, pnl_usd: String(d.pnl_sol * s.sol_usd_now) } : d) : data.days;
  const days = Math.max(
    0,
    Math.ceil(
      (new Date(data.judge_at).getTime() - Date.now()) / 86_400_000,
    ),
  );

  return (
    <div className="min-w-0 space-y-4">
      {/* Two columns from 1150px: the counts and their boxes on the right, and
          the header grows to fit them rather than lying over the rule book. */}
      <div className="grid gap-x-8 gap-y-2 min-[1150px]:grid-cols-[minmax(0,1fr)_auto]">
        <h1 className="text-xl font-semibold min-[1150px]:col-start-1 min-[1150px]:row-start-1">
          {variant === "pump" ? <>Pump Catcher Lab{data.month_until ? ` · ${new Date(data.started_at).toLocaleString("en-GB", { month: "long", year: "numeric", timeZone: "Asia/Dubai" })}` : ""}</> : <>Karthik&apos;s Lab</>}
        </h1>
        <div className="min-[1150px]:col-start-2 min-[1150px]:row-span-2 min-[1150px]:row-start-1">
          <div className="flex items-baseline justify-end gap-6">
            <GraduationsSeen count={data.graduations_seen} rugs={data.graduations_rugged} />
            <div className="text-right">
              <div className="text-lg font-semibold tabular-nums">{archive ? "closed" : elapsed}</div>
              <div className="text-[11px] uppercase tracking-wider text-ink-dim">
                {archive ? `${data.days.length} days` : <>running &middot; {days} days to judgement</>}
              </div>
            </div>
          </div>
          <PoolTrades trades={data.trades_list} />
          <MoneyIn flows={data.flows} />
        </div>
        <div className="min-[1150px]:col-start-1 min-[1150px]:row-start-2">
        {data.dip_buy ? (
          <p className="mt-1 max-w-[78ch] rounded-lg border border-accent/40 bg-accent/[0.06] px-3 py-2 text-[13px] leading-relaxed text-ink-2" data-testid="dip-buy-rule">
            <b className="text-ink">From 1 Nov this lab runs two rules, one trade per coin.</b>{" "}
            {data.dip_buy.quiet ? <><b className="text-ink">Quiet Small Pool:</b> {data.dip_buy.quiet.entry_s} seconds after a coin graduates, it buys
            if the pool holds {data.dip_buy.quiet.pool_sol[0]}–{data.dip_buy.quiet.pool_sol[1]} SOL and nobody has sold into it yet (down no more
            than {data.dip_buy.quiet.max_drop_pct}% from its high); it sells at +{data.dip_buy.quiet.target_pct}% or {data.dip_buy.quiet.stop_pct}% after
            costs, else at {data.dip_buy.quiet.hold_min} minutes. Added 8 Nov, so its days from 8 Nov on test it.{" "}</> : null}
            <b className="text-ink">Dip Buy:</b> {data.dip_buy.entry_s} seconds after a coin graduates, it buys
            if the price is {data.dip_buy.dip_pct[0]}–{data.dip_buy.dip_pct[1]}% below its peak so far and the name has 1–{data.dip_buy.name_max} letters,
            and sells at +{data.dip_buy.target_pct}% after costs, else at {data.dip_buy.hold_min} minutes. Chosen after seeing 1–6 Nov, so its days
            from 7 Nov on test it.
            {data.dip_buy.by_rule ? <> So far: Quiet Small Pool {data.dip_buy.by_rule.quiet.trades} trades, {signedUsd(data.dip_buy.by_rule.quiet.pnl_usd)};
            Dip Buy {data.dip_buy.by_rule.dip.trades} trades, {signedUsd(data.dip_buy.by_rule.dip.pnl_usd)}.</> : null}{" "}
            Priced from the on-chain recorder, giving up {data.pump_catcher?.real_slip_pct ?? 1}% more a trade like the old rule did.
            The lab only: USER 1 and the main wallet still buy the old rule&apos;s coins.
          </p>
        ) : data.pump_catcher ? (
          <p className="mt-1 max-w-[78ch] rounded-lg border border-accent/40 bg-accent/[0.06] px-3 py-2 text-[13px] leading-relaxed text-ink-2">
            <b className="text-ink">The same coins and rules as Karthik&apos;s Lab, one difference:</b> each trade is sold the moment
            it is up {data.pump_catcher.target_pct}% after fees and price impact (at the next price reading); one that is down at {data.pump_catcher.check_min ?? 5} minutes
            sells then, and anything else at {data.pump_catcher.hold_min} minutes, instead of always at 5. Chosen on 24 Oct after testing about 55 exits on these coins, so only trades from 24 Oct on
            test it.{data.pump_catcher.real_slip_pct ? ` Priced the way a real wallet sells since 27 Oct: every trade gives up ${data.pump_catcher.real_slip_pct}% more, what USER 1's real trades lost against the lab.` : ""} {data.pump_catcher.settling ? `${data.pump_catcher.settling} newest trades are still settling.` : ""}
          </p>
        ) : null}
        <p className="mt-1 max-w-[78ch] text-[13px] leading-relaxed text-ink-dim">
          {usd(data.capital_usd)} at {data.pump_catcher?.share_pct ? `${data.pump_catcher.share_pct}% of the balance a trade (max ${usd(data.pump_catcher.share_max_usd ?? 0).replace(".00", "")})` : data.tickets_by_pool?.length ? sizeWords(data.tickets_by_pool) : `${usd(data.ticket_usd)} a trade`} on one
          rule: <b>{data.rule}</b>. Started {day(data.started_at)},{" "}
          <b>judged {day(data.judge_at)}</b>. Paper only: this book holds no
          wallet and has never placed an order.
        </p>
        {data.dip_buy ? null : <p className="mt-1 max-w-[78ch] text-[12px] leading-relaxed text-ink-dim">
          Resized on {day(data.resized_at)} from {usd(data.previous_capital_usd)} at{" "}
          {usd(data.previous_ticket_usd)} a trade, after the days before it had been
          seen, and replayed from the same start at the new size. That makes those
          days a look back rather than a test: only what happens from{" "}
          {day(data.resized_at)} on is a fair measure of this size.
        </p>}
        {data.pools_usd && data.pools_since ? (
          <p className="mt-1 max-w-[78ch] text-[12px] leading-relaxed text-ink-dim">
            <b className="text-ink-2">
              Pools {bandLabel(data.pools_usd[0], data.pools_usd[1])} only:
            </b>{" "}
            names of 5 letters or fewer below $50k. Real-time trades only, so the $40k–$50k pools count
            from 3 Oct and the $50k–$75k pools from 26 Sep, when their paper arms went live. Chosen on{" "}
            {day(data.pools_since)} and replayed from day 1, so every figure
            here is a look back until then. The table below shows every other floor.
          </p>
        ) : null}
        {data.many_at_once_since ? (
          <p className="mt-1 max-w-[78ch] text-[12px] leading-relaxed text-ink-dim">
            <b className="text-ink-2">Several trades at once:</b> it buys every coin that passes
            while the balance has a trade&apos;s worth free. Chosen on{" "}
            {day(data.many_at_once_since)} and replayed from day 1, so every figure here and in
            the tables below follows this rule; only trades from{" "}
            {day(data.many_at_once_since)} on test it.
          </p>
        ) : data.one_at_a_time_since ? (
          <p className="mt-1 max-w-[78ch] text-[12px] leading-relaxed text-ink-dim">
            <b className="text-ink-2">One trade at a time:</b> it buys only when nothing is
            held, and lets a signal go while a trade is open. Chosen on{" "}
            {day(data.one_at_a_time_since)} and replayed from day 1, so every figure here
            and in the table below follows this rule; only trades from{" "}
            {day(data.one_at_a_time_since)} on test it.
          </p>
        ) : null}
        </div>
      </div>

      <RuleBook data={data} />

      {/* Karthik, 2026-10-22: the book's days on the left, what the coins its
          rules refused would have made on the right, day by day. */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <div className="mb-1 text-[11px] uppercase tracking-wider text-ink-dim">
            Every 24 hours · profit that day
          </div>
          <Days days={solDays} judgeAt={data.judge_at} trades={data.trades_list} real={data.dip_buy ? false : data.real_wallet ?? true} />
        </div>
        {data.refused_days?.length ? <RefusedDays days={data.refused_days} total={data.refused_pnl_usd} coins={data.refused_list} /> : null}
      </div>
      {data.start_dates?.length ? (
        <StartDates book={data.dip_buy ? "Dip Buy book" : "$40k book"} lines={data.start_dates} capital={Number(data.capital_usd)} ticket={Number(data.ticket_usd)}
                    sizeText={data.pump_catcher?.share_pct ? `${data.pump_catcher.share_pct}% of the balance a trade (max $${data.pump_catcher.share_max_usd})`
                      : data.tickets_by_pool?.length ? sizeWords(data.tickets_by_pool) : undefined} />
      ) : null}
      {data.wallet_counts?.counts.length ? <WalletCountsBox w={data.wallet_counts} /> : null}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        <Figure
          label={s ? "Balance · at today's SOL price" : "Balance"}
          value={`${usd(s ? s.worth_usd_now : data.balance_usd)}  ${pctOfCapital(pnlNow, data.capital_usd)}`}
          tone={up ? "up" : "down"}
          hint={s
            ? `${up ? "+" : "−"}${usd(Math.abs(pnlNow))} on ${usd(data.capital_usd)} · ${sol(s.balance_sol, false)} (${sol(s.pnl_sol)}) at SOL ${usd(s.sol_usd_now)}, was ${usd(s.sol_usd_at_start)} · fixed-dollar ${usd(data.pnl_usd)}`
            : `${up ? "+" : ""}${usd(data.pnl_usd)} on ${usd(data.capital_usd)}`}
        />
        <Figure
          label="Lowest it has been"
          value={`${usd(data.lowest_usd)}  ${pctOfCapital(
            Number(data.lowest_usd) - Number(data.capital_usd), data.capital_usd)}`}
          hint="what holding it actually felt like"
        />
        <Figure
          label="Rugs"
          value={String(data.rugs)}
          hint={`of ${data.trades} trades · ${data.wins} wins`}
        />
      </div>


      {archive ? null : <PumpfunMoney />}

      <SizeGrid data={data} />

      <FloorTest data={data} />

      {archive ? null : (
        <div className="grid items-start gap-3 md:grid-cols-2">
          <RealWalletsLive />
          <RugsPreventedLive />
        </div>
      )}

      <TradeList data={data} />
    </div>
  );
}
