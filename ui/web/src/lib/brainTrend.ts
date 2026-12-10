import { fmtPrice } from "@/lib/format";
import type { BrainTrend } from "@/lib/protocol";
import { fmtUtcHour } from "@/lib/trend";

export interface BrainTrendStep {
  key: "direction" | "channel" | "vote" | "prompt";
  via: string | null;
  label: string;
  value: string;
  text: string;
}

export interface BrainTrendPath {
  steps: BrainTrendStep[];
  next: string;
}

function distance(level: number, price: number): string {
  const move = (level / price - 1) * 100;
  return `${move >= 0 ? "+" : ""}${move.toFixed(1)}%`;
}

const level = (name: string, value: number, price: number): string =>
  `${name} ${fmtPrice(value)} (${distance(value, price)})`;

function directionText(trend: BrainTrend): string {
  const close = trend.check_hours === 24 ? "daily close" : `${trend.check_hours}h close`;
  const days = `${trend.lookback}-day`;
  switch (trend.state) {
    case "LONG":
      return `A ${close} broke above the ${days} high. LONG holds until a ${close} falls below the midpoint.`;
    case "SHORT":
      return `A ${close} broke below the ${days} low. SHORT holds until a ${close} rises above the midpoint.`;
    case "FLAT":
      return `No ${close} outside the ${days} channel since the last midpoint cross.`;
  }
}

function flipText(trend: BrainTrend, price: number): string {
  const mid = level("midpoint", trend.mid, price);
  const upper = level("high", trend.upper, price);
  const lower = level("low", trend.lower, price);
  switch (trend.state) {
    case "LONG":
      return `A close below the ${mid} goes FLAT; below the ${lower} goes SHORT.`;
    case "SHORT":
      return `A close above the ${mid} goes FLAT; above the ${upper} goes LONG.`;
    case "FLAT":
      return `A close above the ${upper} goes LONG; below the ${lower} goes SHORT.`;
  }
}

export interface BrainFlip {
  level: number;
  name: "high" | "midpoint" | "low";
  to: BrainTrend["state"];
  /** Move from the live price to the level, in percent. */
  pct: number;
}

/** The nearest level whose close changes the state, measured from the live price. */
export function brainFlip(trend: BrainTrend, price: number): BrainFlip {
  const at = (lvl: number, name: BrainFlip["name"], to: BrainTrend["state"]): BrainFlip => ({
    level: lvl,
    name,
    to,
    pct: (lvl / price - 1) * 100,
  });
  if (trend.state !== "FLAT") return at(trend.mid, "midpoint", "FLAT");
  const up = at(trend.upper, "high", "LONG");
  const down = at(trend.lower, "low", "SHORT");
  return Math.abs(up.pct) <= Math.abs(down.pct) ? up : down;
}

export const brainVote = (trend: BrainTrend): string => (trend.state === "FLAT" ? "none" : `+1 ${trend.state}`);

/** The daily trend as the LLM pipeline sees it, step by step, against the live price. */
export function buildBrainTrendPath(trend: BrainTrend, price: number): BrainTrendPath {
  const vote = brainVote(trend);
  return {
    steps: [
      { key: "direction", via: null, label: "Direction", value: trend.state, text: directionText(trend) },
      {
        key: "channel",
        via: null,
        label: "Channel",
        value: `${fmtPrice(trend.lower)} – ${fmtPrice(trend.upper)}`,
        text: `${level("High", trend.upper, price)}, ${level("midpoint", trend.mid, price)}, ${level("low", trend.lower, price)} from ${fmtPrice(price)}. Levels come from the previous ${trend.lookback} daily closes.`,
      },
      {
        key: "vote",
        via: "↓ 9th confluence signal",
        label: "TREND vote",
        value: vote,
        text:
          trend.state === "FLAT"
            ? "Scores N for both sides. The algorithm base stays out of 9, so a setup needs the other signals."
            : `Scores Y for ${trend.state} setups and N for the other side: one of 9 algorithm points, before the Analyst's 0-3 for a 0-12 score.`,
      },
      {
        key: "prompt",
        via: "↓ Analyst and Trader prompts",
        label: "Prompt",
        value: "state + levels",
        text: "Both prompts get this state, each level's distance from price and what flips it, and must say whether the setup runs with or against it.",
      },
    ],
    next: `${flipText(trend, price)} Next check at ${fmtUtcHour(trend.next_check_ms)}.`,
  };
}
