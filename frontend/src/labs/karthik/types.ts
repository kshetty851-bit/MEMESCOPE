export interface KarthikTrade {
  symbol: string | null;
  /** The token's address: the page links it to DexScreener to verify. */
  mint?: string;
  opened_at: string;
  closed_at: string | null;
  pct: string;
  pnl_usd: string;
  pool_usd: string | null;
  /** Market cap at the buy and at the sell, USD. */
  mcap_open_usd?: number | null;
  mcap_close_usd?: number | null;
  /** Since the main wallet's current Start: did it buy this coin too? */
  real?: { status: "bought" | "skipped"; why: string | null } | null;
}

/** 1-10 user wallets on the book's trades, now and at day 30 (2026-10-24). */
export interface WalletCounts {
  start_usd: number;
  days_elapsed: number;
  days_target: number;
  tickets_by_pool: [number | null, number][];
  /** Pump Catcher only: share of each wallet's balance a trade, and its cap (2026-10-28). */
  share_pct?: number | null;
  share_max_usd?: number | null;
  /** Pump Catcher only: most user wallets that buy one coin (2026-10-28). */
  per_coin?: number | null;
  counts: {
    wallets: number;
    put_in_usd: number;
    /** Each wallet's own profit, highest first (the first in the queue pays least impact). */
    per_wallet: { pnl_usd: number; trades: number; rugs: number }[];
    pnl_usd: number;
    balance_usd: number;
    return_pct: number;
    day30_pnl_usd: number;
    day30_balance_usd: number;
  }[];
}

/** The book as if its money had stayed in SOL (Karthik, 2026-10-20). */
export interface InSol {
  sol_usd_now: number;
  sol_usd_at_start: number;
  capital_sol: number;
  pnl_sol: number;
  balance_sol: number;
  worth_usd_now: number;
  pnl_usd_now: number;
}

export interface KarthikBook {
  /** The book's trades on three $500 user wallets, month by month (2026-10-20). */
  wallet_counts?: WalletCounts;
  /** [pool below which a short name is required, max letters] (2026-10-24). */
  short_name_pool?: [number, number];
  /** Pump Catcher Lab only: its exit, and how many positions are priced / still settling. */
  real_wallet?: string;
  month_until?: string | null;
  dip_buy?: { since: string; entry_s: number; dip_pct: [number, number]; name_max: number; hold_min: number; target_pct: number;
    quiet?: { entry_s: number; pool_sol: [number, number]; max_drop_pct: number; target_pct: number; stop_pct: number; hold_min: number };
    by_rule?: Record<"quiet" | "dip", { trades: number; pnl_usd: string }> } | null;
  pump_catcher?: { target_pct: number; hold_min: number; check_min?: number; real_slip_pct?: number; share_pct?: number; share_max_usd?: number; skip_pools_usd?: [number, number | null][]; open_buy_ok?: [number, number]; priced: number; settling: number } | null;
  /** Big pools bought only when busy (2026-10-22). */
  big_pool_usd?: number;
  big_min_buys?: number;
  in_sol?: InSol | null;
  /** The floor test (2026-10-11): the book's trades from `since`, re-weighted per variant. */
  /** The same book started fresh at each Dubai midnight, newest start first. */
  start_dates?: StartDate[];
  floor_test?: { since: string; lines: { key: string; label: string; trades: number; rugs: number; usd: number }[] };
  /** Every pump.fun graduation seen since the book opened, bought or not. */
  graduations_seen?: number;
  /** Of those whose first hour is over: how many fell 80%+ within it. */
  graduations_rugged?: { rugged: number; measured: number; window_minutes: number };
  /** Who traded the coins the book bought, graduation to its sell (on-chain). */
  flows?: KarthikFlows;
  book: string;
  rule: string;
  hold_minutes: number;
  started_at: string;
  /** Fixed in config before the first trade. A judge date that moves is not a
      judge — it is the result choosing when to be measured. */
  judge_at: string;
  /** When the book changed size. Chosen after its first day was seen, so what
   *  came before is in sample for the size; only what follows is a fair test. */
  resized_at: string;
  previous_capital_usd: string;
  previous_ticket_usd: string;
  capital_usd: string;
  ticket_usd: string;
  balance_usd: string;
  pnl_usd: string;
  lowest_usd: string;
  trades: number;
  skipped: number;
  /** Signals let go because a trade was already open: the one-at-a-time
   *  rule, not a lack of cash. */
  busy_skipped: number;
  /** When the book became one trade at a time. Replayed from day 1, so what
   *  came before is a look back chosen after seeing it. */
  one_at_a_time_since: string | null;
  /** Since when it buys as many at once as the balance allows (2026-10-03),
   *  replayed from day 1. */
  many_at_once_since?: string | null;
  /** The pools the book counts, [low, high) USD, and when that was chosen.
   *  Replayed from day 1, so what came before is a look back. */
  pools_usd?: [number, number | null];
  skip_pools_usd?: [number, number];
  skip_ai_pools_usd?: [number, number];
  rugged_name_hours?: number;
  skip_spaced_names?: boolean;
  spaced_name_skipped?: number;
  skip_unnamed_dubai_hours?: [number, number] | null;
  unnamed_evening_skipped?: number;
  skip_no_open_buy?: boolean;
  no_open_buy_skipped?: number;
  /** [pool below this (null = any larger), stake] rows, smallest pool first. */
  tickets_by_pool?: [number | null, number][];
  /** [max buys in the 5 minutes before, stake]: quiet small-pool coins (2026-10-16). */
  quiet_stake?: [number, number];
  rugged_name_skipped?: number;
  blocked_names?: string[];
  blocked_name_skipped?: number;
  pools_since?: string;
  /** Never buys a coin more than this long after it graduated (seconds). */
  max_entry_age_s?: number;
  max_entry_age_since?: string;
  /** A pool counts as quiet under this many trades. */
  quiet_max_txs?: number;
  wins: number;
  rugs: number;
  days: KarthikDay[];
  /** What the coins the rules refused would have made each day, at the book's stake (2026-10-22). */
  refused_days?: { n: number; running: boolean; trades: number; rugs: number; pnl_usd: string }[];
  refused_pnl_usd?: string;
  /** Each refused coin, newest first, tagged with its refused-day box (2026-11-03). */
  refused_list?: (KarthikTrade & { day: number | null })[];
  whatif: KarthikWhatIf;
  trades_list: KarthikTrade[];
}

/** One 24-hour period since the book opened, newest first. */
export interface KarthikDay {
  n: number;
  /** Shown instead of "Day n" when set (Steady Lab shows the date). */
  label?: string;
  from: string;
  to: string;
  /** True for the period still in progress, which is not yet a full day. */
  running: boolean;
  trades: number;
  /** Trades that day that lost a rug's worth (2026-10-05). */
  rugs?: number;
  pnl_usd: string;
  /** Of the balance this period OPENED with -- a day's return, not a share
   *  of the starting $500 like the figures above it. */
  pct: string;
  balance_usd: string;
  /** That day's profit in SOL, each trade at SOL's price when bought. */
  pnl_sol?: number;
}

/** One way of trading the same book: its balance and record on those terms. */
export interface KarthikWhatIfLine {
  /** Trades taken that were rebuilt from price snapshots, not taken live. */
  replayed?: number;
  balance_usd: string;
  pnl_usd: string;
  pnl_pct: string;
  trades: number;
  skipped: number;
  rugs: number;
  lowest_usd: string;
}

/** The same trades at other sizes, and on $150k+ pools only. A check shown
 *  beside the book; the book itself stays on its own rule. */
export interface KarthikWhatIf {
  /** The grid's pool floors, left to right. `book` marks this book's own
   *  floor; `replayed_below` marks floors that include the $25-75k pools the
   *  book skips (rebuilt from price snapshots before those arms went live). */
  /** `cap_usd` set = a band ($100k-$150k, 2026-10-03), not a floor. */
  floors: { floor_usd: number; cap_usd?: number | null; book: boolean; replayed_below: boolean }[];
  /** One row per trade size, on the balance it is paired with; one cell per
   *  floor, each its own one-at-a-time walk from the book's start. */
  sizes: { ticket_usd: number; capital_usd: number; current: boolean; cells: KarthikWhatIfLine[] }[];
  /** When the ten-times table counts from (1 Oct, 2026-10-03). */
  /** The same sizes on ten times their size (2026-10-03); absent from an older API. */
}

export interface KarthikFlows {
  trades: number;
  measured: number;
  insider_buy_usd: string;
  insider_sell_usd: string;
  other_buy_usd: string;
  other_sell_usd: string;
  insider_sold_trades: number;
  /** Absent from an older API. */
  insider_bought_trades?: number;
  other_buyers: number;
}


/** One Dubai calendar day of pump.fun, from `/labs/graduation/karthik/pumpfun-days`. */
export interface PumpfunDay {
  day: string;
  running: boolean;
  launches: number;
  graduations: number;
  /** SOL paid into the curves that graduated (85 each), in dollars. */
  into_curves_usd: string | null;
  /** Money in the new pools two minutes after graduating. */
  pools_usd: string;
  pools_40k: number;
  /** Pools that got the big first buy (~150 SOL) / the smaller one (~60 SOL) at graduation; null before 25 Oct. */
  first_buy_big?: number | null;
  first_buy_mid?: number | null;
  /** Before the chain recorder (1-25 Oct): estimated from a daily sample. */
  first_buy_estimated?: boolean;
}

export interface PumpfunDays {
  graduation_sol: number;
  days: PumpfunDay[];
}

/** One real wallet's closed trades: today (Dubai) and since it began. */
export interface WalletProfit {
  label: string;
  today_trades: number;
  today_won: number;
  today_pnl_usd: string;
  all_trades: number;
  all_pnl_usd: string;
  /** What the wallet is worth now: SOL at today's price plus open trades. */
  value_usd?: string | null;
}

export interface WalletsProfit {
  wallets: WalletProfit[];
  /** All of them together now: SOL at today's price plus open trades. */
  total_value_usd?: string | null;
}

/** One "if you had started on this day" line (Karthik, 2026-10-14). */
export interface StartDate {
  start: string;
  days: number;
  balance_usd: string;
  pnl_usd: string;
  lowest_usd: string;
  trades: number;
  rugs: number;
}
