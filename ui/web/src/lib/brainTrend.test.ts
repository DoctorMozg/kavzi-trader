import { describe, expect, it } from "vitest";
import { buildBrainTrendPath } from "@/lib/brainTrend";
import type { BrainTrend } from "@/lib/protocol";

const trend = (over: Partial<BrainTrend> = {}): BrainTrend => ({
  type: "brain_trend",
  ts_ms: 0,
  symbol: "BTCUSDT",
  state: "FLAT",
  upper: 110,
  mid: 100,
  lower: 90,
  lookback: 20,
  check_hours: 6,
  next_check_ms: 6 * 3_600_000,
  ...over,
});

describe("buildBrainTrendPath", () => {
  it("measures every level from the live price", () => {
    const channel = buildBrainTrendPath(trend(), 100).steps.find((s) => s.key === "channel");

    expect(channel?.text).toContain("(+10.0%)");
    expect(channel?.text).toContain("(+0.0%)");
    expect(channel?.text).toContain("(-10.0%)");
  });

  it("votes for the side the state points to and none when flat", () => {
    const vote = (state: BrainTrend["state"]) =>
      buildBrainTrendPath(trend({ state }), 100).steps.find((s) => s.key === "vote")?.value;

    expect(vote("SHORT")).toBe("+1 SHORT");
    expect(vote("LONG")).toBe("+1 LONG");
    expect(vote("FLAT")).toBe("none");
  });

  it("names the close that flips a short and the next check", () => {
    const path = buildBrainTrendPath(trend({ state: "SHORT" }), 95);

    expect(path.next).toContain("A close above the midpoint");
    expect(path.next).toContain("goes FLAT");
    expect(path.next).toContain("06:00 UTC");
  });
});
