import { describe, expect, it } from "vitest";
import {
  computeAtr,
  computeBollinger,
  computeEma,
  computeIndicators,
  computeMacd,
  computeRsi,
  intradayTradeMarks,
} from "@/lib/indicators";
import type { Candle, ClosedPosition, Trade } from "@/lib/protocol";

const makeCandles = (closes: number[], volumes?: number[]): Candle[] =>
  closes.map((c, i) => ({
    open_time_ms: 1_700_000_000_000 + i * 900_000,
    open: String(i === 0 ? c : closes[i - 1]),
    high: String(c + 2),
    low: String(c - 2),
    close: String(c),
    volume: String(volumes?.[i] ?? 100),
  }));

describe("computeEma", () => {
  it("seeds with SMA and smooths with 2/(n+1)", () => {
    const out = computeEma([10, 20, 30, 40, 50], 3);
    expect(out[0]).toBeNull();
    expect(out[1]).toBeNull();
    expect(out[2]).toBeCloseTo(20, 6);
    expect(out[3]).toBeCloseTo(30, 6);
    expect(out[4]).toBeCloseTo(40, 6);
  });
});

describe("computeBollinger", () => {
  it("uses population std (ddof=0) and computes %B and width", () => {
    const vals = Array.from({ length: 20 }, (_, i) => (i % 2 === 0 ? 98 : 102));
    const bb = computeBollinger(vals, 20, 2);
    expect(bb.mid[18]).toBeNull();
    expect(bb.mid[19]).toBeCloseTo(100, 6);
    expect(bb.upper[19]).toBeCloseTo(104, 6);
    expect(bb.lower[19]).toBeCloseTo(96, 6);
    expect(bb.percentB[19]).toBeCloseTo(0.75, 6);
    expect(bb.width[19]).toBeCloseTo(0.08, 6);
  });
});

describe("computeRsi", () => {
  it("returns 100 on strictly rising bars and 50 on flat bars", () => {
    const rising = Array.from({ length: 20 }, (_, i) => 100 + i);
    const flat = Array.from({ length: 20 }, () => 100);
    expect(computeRsi(rising, 14)[14]).toBe(100);
    expect(computeRsi(flat, 14)[14]).toBe(50);
  });

  it("matches Wilder smoothing on alternating moves", () => {
    const vals = [100, 102, 101, 103, 102, 104];
    const rsi = computeRsi(vals, 4);
    expect(rsi[3]).toBeNull();
    // First 4 diffs: +2, -1, +2, -1 => avgGain=1, avgLoss=0.5 => RS=2 => RSI=66.6667
    expect(rsi[4]).toBeCloseTo(66.6667, 3);
  });
});

describe("computeMacd", () => {
  it("starts MACD at slow-1 and signal at slow+signal-2", () => {
    const vals = Array.from({ length: 40 }, (_, i) => 100 + i * 0.5);
    const m = computeMacd(vals, 12, 26, 9);
    expect(m.line[24]).toBeNull();
    expect(m.line[25]).not.toBeNull();
    expect(m.signal[32]).toBeNull();
    expect(m.signal[33]).not.toBeNull();
    expect(m.hist[33]).toBeCloseTo((m.line[33] as number) - (m.signal[33] as number), 6);
  });
});

describe("computeAtr", () => {
  it("averages true range over period then applies Wilder smoothing", () => {
    const closes = Array.from({ length: 20 }, () => 100);
    const highs = Array.from({ length: 20 }, () => 103);
    const lows = Array.from({ length: 20 }, () => 99);
    const atr = computeAtr(highs, lows, closes, 14);
    expect(atr[13]).toBeNull();
    expect(atr[14]).toBeCloseTo(4, 6);
    expect(atr[19]).toBeCloseTo(4, 6);
  });
});

describe("computeIndicators", () => {
  it("detects bullish EMA alignment and volume ratio on uptrending candles", () => {
    const closes = Array.from({ length: 210 }, (_, i) => 100 + i);
    const vols = Array.from({ length: 210 }, (_, i) => (i === 209 ? 300 : 100));
    const rows = computeIndicators(makeCandles(closes, vols));
    const last = rows[209]!;
    expect(last.emaAlignment).toBe("BULLISH");
    expect(last.volSma20).toBeCloseTo(110, 6);
    expect(last.volRatio).toBeCloseTo(300 / 110, 4);
    expect(last.atrPct).toBeCloseTo((4 / 309) * 100, 4);
    expect(last.obv).toBeGreaterThan(0);
  });
});

describe("intradayTradeMarks", () => {
  it("snaps filled trades and closes to their containing 15m candle", () => {
    const candles = makeCandles([100, 101, 102, 103]);
    const t0 = candles[0]!.open_time_ms;
    const trades: Trade[] = [
      {
        type: "trade",
        event_id: "1",
        ts_ms: t0 + 900_000 + 120_000,
        symbol: "BTCUSDT",
        side: "SHORT",
        status: "FILLED",
        entry_price: "101",
        quantity: "1",
        stop_loss: "105",
        take_profit: "95",
        confidence: 0.8,
        reasoning: "",
      },
    ];
    const closed: ClosedPosition[] = [
      {
        type: "position_closed",
        event_id: "2",
        ts_ms: t0 + 2 * 900_000 + 30_000,
        opened_at_ms: t0 + 900_000,
        symbol: "BTCUSDT",
        side: "SHORT",
        entry_price: "101",
        exit_price: "99",
        quantity: "1",
        leverage: 1,
        stop_loss: "105",
        take_profit: "95",
        pnl_usdt: "2",
        close_reason: "TP",
      },
    ];
    const marks = intradayTradeMarks("BTCUSDT", candles, trades, closed);
    expect(marks).toEqual([
      { openTimeMs: t0 + 900_000, kind: "short", text: "Short" },
      { openTimeMs: t0 + 2 * 900_000, kind: "exit", text: "TP" },
    ]);
  });
});
