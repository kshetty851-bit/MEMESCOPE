import { expect, it } from "vitest";

import { dayBoxes } from "./page";

it("turns the API's days into day boxes, newest first, each owning the coins that graduated in it", () => {
  const day = (d: string, pnl: number, rebuilt = false) =>
    ({ day: d, rebuilt, "A+": { trades: 2, rugs: 1, pnl_usd: pnl }, A: { trades: 0, pnl_usd: 0 } });
  const [b, a] = dayBoxes([day("2026-12-19", 10, true), day("2026-12-20", -5)], "A+", 1000, Date.parse("2026-12-20T10:00:00Z"));
  expect([a!.label, a!.running, a!.balance_usd]).toEqual(["19 Dec ⛓", false, "1010"]);
  expect([b!.label, b!.running, b!.balance_usd]).toEqual(["20 Dec", true, "1005"]);
  // Graduated 23:59 Dubai on the 19th, bought 00:02 on the 20th: still the 19th's trade.
  const bought = Date.parse("2026-12-19T20:02:00Z");
  expect(bought < Date.parse(a!.to)).toBe(true);
  expect(a!.to).toBe(b!.from);
});
