import type { Candle, ClosedPosition, Trade } from "@/lib/protocol";

export type EmaAlignment = "BULLISH" | "BEARISH" | "NEUTRAL";

export interface BarIndicators {
  openTimeMs: number;
  open: number;
  high: number;
  low: number;
  close: number;
  changePct: number | null;
  volume: number;
  volSma20: number | null;
  volRatio: number | null;
  obv: number | null;
  ema20: number | null;
  ema50: number | null;
  ema200: number | null;
  emaAlignment: EmaAlignment | null;
  bbUpper: number | null;
  bbMid: number | null;
  bbLower: number | null;
  bbPercentB: number | null;
  bbWidth: number | null;
  rsi14: number | null;
  macdLine: number | null;
  macdSignal: number | null;
  macdHist: number | null;
  atr14: number | null;
  atrPct: number | null;
}

export interface IntradayMark {
  openTimeMs: number;
  kind: "long" | "short" | "exit";
  text: string;
}

// TradingView-style EMA seeded with the SMA of the first `period` values.
export function computeEma(values: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  if (values.length < period || period < 1) return out;
  let sum = 0;
  for (let i = 0; i < period; i++) sum += values[i] as number;
  let prev = sum / period;
  out[period - 1] = prev;
  const k = 2 / (period + 1);
  for (let i = period; i < values.length; i++) {
    prev = (values[i] as number) * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
}

export function computeSma(values: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(values.length).fill(null);
  if (values.length < period || period < 1) return out;
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i] as number;
    if (i >= period) sum -= values[i - period] as number;
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

export function computeBollinger(
  closes: number[],
  period = 20,
  stdMult = 2,
): {
  upper: (number | null)[];
  mid: (number | null)[];
  lower: (number | null)[];
  percentB: (number | null)[];
  width: (number | null)[];
} {
  const n = closes.length;
  const upper: (number | null)[] = new Array(n).fill(null);
  const mid: (number | null)[] = new Array(n).fill(null);
  const lower: (number | null)[] = new Array(n).fill(null);
  const percentB: (number | null)[] = new Array(n).fill(null);
  const width: (number | null)[] = new Array(n).fill(null);
  if (n < period) return { upper, mid, lower, percentB, width };

  const sma = computeSma(closes, period);
  for (let i = period - 1; i < n; i++) {
    const m = sma[i] as number;
    let sq = 0;
    for (let j = i - period + 1; j <= i; j++) {
      const diff = (closes[j] as number) - m;
      sq += diff * diff;
    }
    const sd = Math.sqrt(sq / period); // ddof=0 to match kavzi_trader/indicators/volatility.py
    const u = m + stdMult * sd;
    const l = m - stdMult * sd;
    const range = u - l;
    mid[i] = m;
    upper[i] = u;
    lower[i] = l;
    percentB[i] = range > 0 ? ((closes[i] as number) - l) / range : 0.5;
    width[i] = m !== 0 ? range / m : 0;
  }
  return { upper, mid, lower, percentB, width };
}

export function computeRsi(closes: number[], period = 14): (number | null)[] {
  const n = closes.length;
  const out: (number | null)[] = new Array(n).fill(null);
  if (n < period + 1) return out;

  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const delta = (closes[i] as number) - (closes[i - 1] as number);
    if (delta > 0) avgGain += delta;
    else if (delta < 0) avgLoss += -delta;
  }
  avgGain /= period;
  avgLoss /= period;
  out[period] = avgLoss === 0 ? (avgGain > 0 ? 100 : 50) : 100 - 100 / (1 + avgGain / avgLoss);

  const alpha = 1 / period;
  for (let i = period + 1; i < n; i++) {
    const delta = (closes[i] as number) - (closes[i - 1] as number);
    const gain = delta > 0 ? delta : 0;
    const loss = delta < 0 ? -delta : 0;
    avgGain = avgGain * (1 - alpha) + gain * alpha;
    avgLoss = avgLoss * (1 - alpha) + loss * alpha;
    out[i] = avgLoss === 0 ? (avgGain > 0 ? 100 : 50) : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

export function computeMacd(
  closes: number[],
  fast = 12,
  slow = 26,
  signal = 9,
): {
  line: (number | null)[];
  signal: (number | null)[];
  hist: (number | null)[];
} {
  const n = closes.length;
  const line: (number | null)[] = new Array(n).fill(null);
  const sig: (number | null)[] = new Array(n).fill(null);
  const hist: (number | null)[] = new Array(n).fill(null);
  if (n < slow) return { line, signal: sig, hist };

  const fastEma = computeEma(closes, fast);
  const slowEma = computeEma(closes, slow);

  const definedMacd: number[] = [];
  const startIdx = slow - 1;
  for (let i = startIdx; i < n; i++) {
    const val = (fastEma[i] as number) - (slowEma[i] as number);
    line[i] = val;
    definedMacd.push(val);
  }

  const sigSeries = computeEma(definedMacd, signal);
  for (let j = 0; j < definedMacd.length; j++) {
    const s = sigSeries[j] ?? null;
    if (s !== null) {
      const idx = startIdx + j;
      sig[idx] = s;
      hist[idx] = (line[idx] as number) - s;
    }
  }
  return { line, signal: sig, hist };
}

export function computeAtr(
  highs: number[],
  lows: number[],
  closes: number[],
  period = 14,
): (number | null)[] {
  const n = closes.length;
  const out: (number | null)[] = new Array(n).fill(null);
  if (n < period + 1) return out;

  const tr = (i: number): number => {
    const h = highs[i] as number;
    const l = lows[i] as number;
    const pc = closes[i - 1] as number;
    return Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
  };

  let atr = 0;
  for (let i = 1; i <= period; i++) atr += tr(i);
  atr /= period;
  out[period] = atr;

  const alpha = 1 / period;
  for (let i = period + 1; i < n; i++) {
    atr = atr * (1 - alpha) + tr(i) * alpha;
    out[i] = atr;
  }
  return out;
}

export function computeObv(closes: number[], volumes: number[]): (number | null)[] {
  const n = closes.length;
  const out: (number | null)[] = new Array(n).fill(null);
  if (n < 2) return out;
  let total = 0;
  out[0] = 0;
  for (let i = 1; i < n; i++) {
    const diff = (closes[i] as number) - (closes[i - 1] as number);
    if (diff > 0) total += volumes[i] as number;
    else if (diff < 0) total -= volumes[i] as number;
    out[i] = total;
  }
  return out;
}

/** Computes all intraday technical indicators matching kavzi_trader/indicators/. */
export function computeIndicators(candles: Candle[]): BarIndicators[] {
  const n = candles.length;
  if (n === 0) return [];

  const opens = new Array<number>(n);
  const highs = new Array<number>(n);
  const lows = new Array<number>(n);
  const closes = new Array<number>(n);
  const volumes = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    const c = candles[i] as Candle;
    opens[i] = Number(c.open);
    highs[i] = Number(c.high);
    lows[i] = Number(c.low);
    closes[i] = Number(c.close);
    volumes[i] = Number(c.volume);
  }

  const ema20 = computeEma(closes, 20);
  const ema50 = computeEma(closes, 50);
  const ema200 = computeEma(closes, 200);
  const bb = computeBollinger(closes, 20, 2);
  const volSma20 = computeSma(volumes, 20);
  const obv = computeObv(closes, volumes);
  const rsi14 = computeRsi(closes, 14);
  const macd = computeMacd(closes, 12, 26, 9);
  const atr14 = computeAtr(highs, lows, closes, 14);

  const result: BarIndicators[] = new Array(n);
  for (let i = 0; i < n; i++) {
    const c = candles[i] as Candle;
    const close = closes[i] as number;
    const prevClose = i > 0 ? (closes[i - 1] as number) : null;
    const e20 = ema20[i] ?? null;
    const e50 = ema50[i] ?? null;
    const e200 = ema200[i] ?? null;
    let emaAlignment: EmaAlignment | null = null;
    if (e20 !== null && e50 !== null && e200 !== null) {
      emaAlignment = e20 > e50 && e50 > e200 ? "BULLISH" : e20 < e50 && e50 < e200 ? "BEARISH" : "NEUTRAL";
    }
    const vAvg = volSma20[i] ?? null;
    const vol = volumes[i] as number;
    const atr = atr14[i] ?? null;
    result[i] = {
      openTimeMs: c.open_time_ms,
      open: opens[i] as number,
      high: highs[i] as number,
      low: lows[i] as number,
      close,
      changePct: prevClose && prevClose > 0 ? ((close - prevClose) / prevClose) * 100 : null,
      volume: vol,
      volSma20: vAvg,
      volRatio: vAvg !== null ? (vAvg > 0 ? vol / vAvg : 1) : null,
      obv: obv[i] ?? null,
      ema20: e20,
      ema50: e50,
      ema200: e200,
      emaAlignment,
      bbUpper: bb.upper[i] ?? null,
      bbMid: bb.mid[i] ?? null,
      bbLower: bb.lower[i] ?? null,
      bbPercentB: bb.percentB[i] ?? null,
      bbWidth: bb.width[i] ?? null,
      rsi14: rsi14[i] ?? null,
      macdLine: macd.line[i] ?? null,
      macdSignal: macd.signal[i] ?? null,
      macdHist: macd.hist[i] ?? null,
      atr14: atr,
      atrPct: atr !== null && close > 0 ? (atr / close) * 100 : null,
    };
  }
  return result;
}

// Finds the last candle whose open_time_ms <= tsMs, provided tsMs falls within the chart window.
function snapToCandleMs(candles: Candle[], tsMs: number): number | null {
  if (candles.length === 0) return null;
  const first = candles[0] as Candle;
  const last = candles[candles.length - 1] as Candle;
  const stepMs =
    candles.length >= 2
      ? Math.max(60_000, last.open_time_ms - (candles[candles.length - 2] as Candle).open_time_ms)
      : 15 * 60_000;
  if (tsMs < first.open_time_ms || tsMs > last.open_time_ms + stepMs) return null;
  let lo = 0;
  let hi = candles.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((candles[mid] as Candle).open_time_ms <= tsMs) lo = mid;
    else hi = mid - 1;
  }
  return (candles[lo] as Candle).open_time_ms;
}

export function intradayTradeMarks(
  symbol: string,
  candles: Candle[],
  trades: Trade[],
  closed: ClosedPosition[],
): IntradayMark[] {
  if (candles.length === 0) return [];
  const marks: IntradayMark[] = [];
  for (const t of trades) {
    if (t.symbol !== symbol || t.status !== "FILLED") continue;
    if (t.side !== "LONG" && t.side !== "SHORT") continue;
    const openTimeMs = snapToCandleMs(candles, t.ts_ms);
    if (openTimeMs === null) continue;
    marks.push({
      openTimeMs,
      kind: t.side === "LONG" ? "long" : "short",
      text: t.side === "LONG" ? "Long" : "Short",
    });
  }
  for (const c of closed) {
    if (c.symbol !== symbol) continue;
    const openTimeMs = snapToCandleMs(candles, c.ts_ms);
    if (openTimeMs === null) continue;
    marks.push({ openTimeMs, kind: "exit", text: c.close_reason });
  }
  return marks.sort((a, b) => a.openTimeMs - b.openTimeMs);
}
