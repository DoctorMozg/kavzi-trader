import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type AutoscaleInfo,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type LogicalRange,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Hint } from "@/components/ui/hint";
import { EmptyState } from "@/components/ui/panel";
import {
  chartOptions,
  readChartPalette,
  toChartTime,
  useChartPalette,
  withAlpha,
  type ChartPalette,
} from "@/lib/chartTheme";
import { fmtCompact, fmtDateTime, fmtMetric, fmtPct, fmtPlainPct, fmtPrice } from "@/lib/format";
import { computeIndicators, intradayTradeMarks, type BarIndicators } from "@/lib/indicators";
import { nextLiveBar, type LiveExtremes } from "@/lib/liveBar";
import type { Candle } from "@/lib/protocol";
import { cn } from "@/lib/utils";
import { useStore } from "@/state/store";

const EMPTY: Candle[] = [];

interface Layers {
  daily: boolean;
  fitDaily: boolean;
  ema: boolean;
  bb: boolean;
  vol: boolean;
  rsi: boolean;
  macd: boolean;
  atr: boolean;
}

const DEFAULT_LAYERS: Layers = {
  daily: true,
  fitDaily: false,
  ema: true,
  bb: true,
  vol: true,
  rsi: true,
  macd: true,
  atr: true,
};

interface DailyOverlay {
  state: "LONG" | "FLAT" | "SHORT";
  lookback: number;
  upper: number;
  mid: number | null;
  lower: number | null;
  source: "brain" | "rule";
}

interface LevelLine {
  price: number;
  title: string;
  color: string;
  style: LineStyle;
}

const STATE_TONE = { LONG: "ok", FLAT: "neutral", SHORT: "danger" } as const;

function useDailyOverlay(symbol: string): DailyOverlay | null {
  const brain = useStore((s) => s.data.brainTrends[symbol]);
  const trend = useStore((s) => s.data.trend);
  return useMemo(() => {
    if (brain) {
      return {
        state: brain.state,
        lookback: brain.lookback,
        upper: brain.upper,
        mid: brain.mid,
        lower: brain.lower,
        source: "brain",
      };
    }
    const sym = trend?.symbols.find((t) => t.symbol === symbol);
    if (!trend || !sym) return null;
    const midExit = trend.exit_rule === "mid";
    return {
      state: sym.signal > 0 ? "LONG" : "FLAT",
      lookback: trend.lookback,
      upper: sym.entry_level,
      mid: midExit ? sym.exit_level : null,
      lower: midExit ? (sym.days.at(-1)?.lower ?? null) : sym.exit_level,
      source: "rule",
    };
  }, [brain, trend, symbol]);
}

function usePositionLevels(symbol: string, palette: ChartPalette): LevelLine[] {
  const positions = useStore((s) => s.data.account?.positions);
  // Positions arrive ~1Hz as fresh objects; key on the levels so lines only redraw on change.
  const key = (positions ?? [])
    .filter((p) => p.symbol === symbol)
    .map((p) => `${p.side}|${p.entry_price}|${p.stop_loss}|${p.take_profit}`)
    .join(";");
  return useMemo(
    () =>
      key === ""
        ? []
        : key.split(";").flatMap((entry) => {
            const [side, e, sl, tp] = entry.split("|") as [string, string, string, string];
            return [
              { price: Number(e), title: `${side} entry`, color: palette.ink, style: LineStyle.Dashed },
              { price: Number(sl), title: "SL", color: palette.down, style: LineStyle.Dashed },
              // Trend positions exit on signal and carry no take-profit.
              ...(tp === "null"
                ? []
                : [{ price: Number(tp), title: "TP", color: palette.up, style: LineStyle.Dashed }]),
            ];
          }),
    [key, palette],
  );
}

function toLineData(rows: BarIndicators[], pick: (r: BarIndicators) => number | null): LineData<Time>[] {
  const out: LineData<Time>[] = [];
  for (const r of rows) {
    const v = pick(r);
    if (v !== null && Number.isFinite(v)) {
      out.push({ time: toChartTime(r.openTimeMs), value: v });
    }
  }
  return out;
}

function TogglePill({
  active,
  onClick,
  swatch,
  hint,
  children,
}: {
  active: boolean;
  onClick: () => void;
  swatch?: string;
  hint: string;
  children: React.ReactNode;
}) {
  return (
    <Hint plain content={hint}>
      <button
        type="button"
        onClick={onClick}
        className={cn(
          "label inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 transition-colors",
          active
            ? "border-rule-strong bg-muted text-foreground"
            : "border-transparent text-muted-foreground hover:border-border hover:text-foreground",
        )}
      >
        {swatch && (
          <span
            className="inline-block size-1.5 rounded-full"
            style={{ backgroundColor: active ? swatch : "currentColor", opacity: active ? 1 : 0.35 }}
          />
        )}
        {children}
      </button>
    </Hint>
  );
}

function distPct(level: number, price: number): string {
  if (!Number.isFinite(price) || price <= 0) return "";
  return fmtPct((level / price - 1) * 100);
}

function ReadoutBar({
  bar,
  livePrice,
  isHovering,
  daily,
}: {
  bar: BarIndicators | null;
  livePrice: number | null;
  isHovering: boolean;
  daily: DailyOverlay | null;
}) {
  if (!bar) return null;
  const close = !isHovering && livePrice !== null ? livePrice : bar.close;
  const high = !isHovering && livePrice !== null ? Math.max(bar.high, livePrice) : bar.high;
  const low = !isHovering && livePrice !== null ? Math.min(bar.low, livePrice) : bar.low;
  const barChg = bar.open > 0 ? ((close - bar.open) / bar.open) * 100 : null;
  const volRatioTone =
    bar.volRatio === null
      ? "text-muted-foreground"
      : bar.volRatio < 0.3
        ? "text-loss"
        : bar.volRatio < 0.75
          ? "text-warn"
          : bar.volRatio >= 1.5
            ? "text-profit"
            : "text-foreground";
  const rsiTone =
    bar.rsi14 === null
      ? "text-muted-foreground"
      : bar.rsi14 >= 70
        ? "text-loss"
        : bar.rsi14 <= 30
          ? "text-profit"
          : "text-foreground";

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 border-b bg-muted/40 px-2.5 py-1 text-[11px] leading-4 tabular-nums text-muted-foreground">
      <span className="font-medium text-foreground">
        {isHovering ? fmtDateTime(bar.openTimeMs) : "Latest"}
      </span>
      <span>
        O <b className="font-medium text-foreground">{fmtPrice(bar.open)}</b> H{" "}
        <b className="font-medium text-foreground">{fmtPrice(high)}</b> L{" "}
        <b className="font-medium text-foreground">{fmtPrice(low)}</b> C{" "}
        <b className={cn("font-semibold", close >= bar.open ? "text-profit" : "text-loss")}>
          {fmtPrice(close)}
        </b>
        {barChg !== null && (
          <span className={cn("ml-1", barChg >= 0 ? "text-profit" : "text-loss")}>{fmtPct(barChg)}</span>
        )}
      </span>

      {daily && (
        <span className="inline-flex items-center gap-1.5">
          <Badge tone={STATE_TONE[daily.state]} className="px-1 py-0 text-[10px]">
            {daily.lookback}d {daily.state}
          </Badge>
          <span>
            <span className="text-profit">H</span> {fmtPrice(daily.upper)} ({distPct(daily.upper, close)})
          </span>
          {daily.mid !== null && (
            <span>
              <span className="text-signal-text">M</span> {fmtPrice(daily.mid)} ({distPct(daily.mid, close)})
            </span>
          )}
          {daily.lower !== null && (
            <span>
              <span className="text-loss">L</span> {fmtPrice(daily.lower)} ({distPct(daily.lower, close)})
            </span>
          )}
        </span>
      )}

      {(bar.ema20 !== null || bar.ema50 !== null || bar.ema200 !== null) && (
        <span className="inline-flex items-center gap-1.5">
          {bar.ema20 !== null && (
            <span>
              <span className="text-read-text">E20</span> {fmtPrice(bar.ema20)}
            </span>
          )}
          {bar.ema50 !== null && (
            <span>
              <span className="text-warn">E50</span> {fmtPrice(bar.ema50)}
            </span>
          )}
          {bar.ema200 !== null && (
            <span>
              <span className="text-signal-text">E200</span> {fmtPrice(bar.ema200)}
            </span>
          )}
          {bar.emaAlignment && (
            <Badge
              tone={
                bar.emaAlignment === "BULLISH" ? "ok" : bar.emaAlignment === "BEARISH" ? "danger" : "neutral"
              }
              className="px-1 py-0 text-[10px]"
            >
              {bar.emaAlignment === "BULLISH" ? "EMA BULL" : bar.emaAlignment === "BEARISH" ? "EMA BEAR" : "EMA MIX"}
            </Badge>
          )}
        </span>
      )}

      {bar.bbUpper !== null && bar.bbLower !== null && (
        <span>
          <span className="text-alt">BB</span> {fmtPrice(bar.bbLower)}–{fmtPrice(bar.bbUpper)}
          {bar.bbPercentB !== null && ` (%B ${bar.bbPercentB.toFixed(2)})`}
          {bar.bbWidth !== null && ` W ${fmtPlainPct(bar.bbWidth * 100)}`}
        </span>
      )}

      <span>
        Vol <b className="font-medium text-foreground">{fmtCompact(bar.volume)}</b>
        {bar.volSma20 !== null && ` / ${fmtCompact(bar.volSma20)}`}
        {bar.volRatio !== null && (
          <b className={cn("ml-1 font-semibold", volRatioTone)}>{bar.volRatio.toFixed(2)}×</b>
        )}
        {bar.obv !== null && ` · OBV ${fmtCompact(bar.obv)}`}
      </span>

      {bar.rsi14 !== null && (
        <span>
          <span className="text-alt">RSI</span>{" "}
          <b className={cn("font-semibold", rsiTone)}>{bar.rsi14.toFixed(1)}</b>
        </span>
      )}

      {bar.macdLine !== null && (
        <span>
          <span className="text-read-text">MACD</span> {fmtMetric(bar.macdLine, true)}
          {bar.macdSignal !== null && (
            <>
              {" / "}
              <span className="text-warn">{fmtMetric(bar.macdSignal, true)}</span>
            </>
          )}
          {bar.macdHist !== null && (
            <span className={cn("ml-1", bar.macdHist >= 0 ? "text-profit" : "text-loss")}>
              ({fmtMetric(bar.macdHist, true)})
            </span>
          )}
        </span>
      )}

      {bar.atr14 !== null && (
        <span>
          <span className="text-warn">ATR</span> {fmtMetric(bar.atr14)}
          {bar.atrPct !== null && ` (${bar.atrPct.toFixed(2)}%)`}
        </span>
      )}
    </div>
  );
}

interface SeriesBundle {
  candles: ISeriesApi<"Candlestick">;
  markers: ISeriesMarkersPluginApi<Time>;
  ema20: ISeriesApi<"Line">;
  ema50: ISeriesApi<"Line">;
  ema200: ISeriesApi<"Line">;
  bbUpper: ISeriesApi<"Line">;
  bbMid: ISeriesApi<"Line">;
  bbLower: ISeriesApi<"Line">;
  vol: ISeriesApi<"Histogram"> | null;
  volSma: ISeriesApi<"Line"> | null;
  rsi: ISeriesApi<"Line"> | null;
  macdHist: ISeriesApi<"Histogram"> | null;
  macdLine: ISeriesApi<"Line"> | null;
  macdSignal: ISeriesApi<"Line"> | null;
  atr: ISeriesApi<"Line"> | null;
}

export function PriceChart({ symbol }: { symbol: string }) {
  const candles = useStore((s) => s.data.candles[symbol]) ?? EMPTY;
  const priceText = useStore((s) => s.data.account?.prices[symbol]);
  const trades = useStore((s) => s.data.trades);
  const closed = useStore((s) => s.data.closed);
  const palette = useChartPalette();
  const daily = useDailyOverlay(symbol);
  const positionLevels = usePositionLevels(symbol, palette);

  const [layers, setLayers] = useState<Layers>(DEFAULT_LAYERS);
  const [hoveredTime, setHoveredTime] = useState<number | null>(null);

  const rows = useMemo(() => computeIndicators(candles), [candles]);
  const byTime = useMemo(() => {
    const map = new Map<number, BarIndicators>();
    for (const r of rows) map.set(toChartTime(r.openTimeMs) as number, r);
    return map;
  }, [rows]);
  const marks = useMemo(
    () => intradayTradeMarks(symbol, candles, trades, closed),
    [symbol, candles, trades, closed],
  );

  const paneKey = `${layers.vol ? "v" : ""}${layers.rsi ? "r" : ""}${layers.macd ? "m" : ""}${layers.atr ? "a" : ""}`;

  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<SeriesBundle | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const rsiLinesRef = useRef<IPriceLine[]>([]);
  const macdZeroRef = useRef<IPriceLine | null>(null);
  const extremesRef = useRef<LiveExtremes | null>(null);
  const fittedSymbolRef = useRef<string | null>(null);
  const savedRangeRef = useRef<LogicalRange | null>(null);

  // Build chart + active panes whenever the sub-pane configuration changes.
  useEffect(() => {
    const pal = readChartPalette();
    const chart = createChart(containerRef.current!, chartOptions(pal));
    chartRef.current = chart;

    const mainPane = chart.panes()[0];
    mainPane?.setStretchFactor(4);

    const candleSeries = chart.addSeries(CandlestickSeries, { borderVisible: false });
    const markers = createSeriesMarkers(candleSeries, []);

    const overlayOpts = {
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    };
    const ema20 = chart.addSeries(LineSeries, { ...overlayOpts, lineWidth: 1, title: "EMA20" });
    const ema50 = chart.addSeries(LineSeries, { ...overlayOpts, lineWidth: 1, title: "EMA50" });
    const ema200 = chart.addSeries(LineSeries, { ...overlayOpts, lineWidth: 2, title: "EMA200" });
    const bbUpper = chart.addSeries(LineSeries, {
      ...overlayOpts,
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "BB+",
    });
    const bbMid = chart.addSeries(LineSeries, {
      ...overlayOpts,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
    });
    const bbLower = chart.addSeries(LineSeries, {
      ...overlayOpts,
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      title: "BB-",
    });

    let vol: ISeriesApi<"Histogram"> | null = null;
    let volSma: ISeriesApi<"Line"> | null = null;
    if (layers.vol) {
      const p = chart.addPane();
      p.setStretchFactor(1.1);
      vol = p.addSeries(HistogramSeries, {
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
      });
      volSma = p.addSeries(LineSeries, {
        lineWidth: 1,
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: "Vol20",
      });
    }

    let rsi: ISeriesApi<"Line"> | null = null;
    if (layers.rsi) {
      const p = chart.addPane();
      p.setStretchFactor(1.15);
      rsi = p.addSeries(LineSeries, {
        lineWidth: 2,
        priceLineVisible: false,
        title: "RSI",
        autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
          const info = base();
          if (!info?.priceRange) return { priceRange: { minValue: 20, maxValue: 80 } };
          return {
            priceRange: {
              minValue: Math.min(info.priceRange.minValue, 25),
              maxValue: Math.max(info.priceRange.maxValue, 75),
            },
          };
        },
      });
    }

    let macdHist: ISeriesApi<"Histogram"> | null = null;
    let macdLine: ISeriesApi<"Line"> | null = null;
    let macdSignal: ISeriesApi<"Line"> | null = null;
    if (layers.macd) {
      const p = chart.addPane();
      p.setStretchFactor(1.15);
      macdHist = p.addSeries(HistogramSeries, {
        priceLineVisible: false,
        lastValueVisible: false,
      });
      macdLine = p.addSeries(LineSeries, {
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        title: "MACD",
      });
      macdSignal = p.addSeries(LineSeries, {
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        title: "Sig",
      });
    }

    let atr: ISeriesApi<"Line"> | null = null;
    if (layers.atr) {
      const p = chart.addPane();
      p.setStretchFactor(0.95);
      atr = p.addSeries(LineSeries, {
        lineWidth: 1,
        priceLineVisible: false,
        title: "ATR%",
        priceFormat: { type: "custom", formatter: (v: number) => `${v.toFixed(2)}%`, minMove: 0.01 },
      });
    }

    seriesRef.current = {
      candles: candleSeries,
      markers,
      ema20,
      ema50,
      ema200,
      bbUpper,
      bbMid,
      bbLower,
      vol,
      volSma,
      rsi,
      macdHist,
      macdLine,
      macdSignal,
      atr,
    };

    const onCrosshair = (param: { time?: Time }) => {
      setHoveredTime(typeof param.time === "number" ? param.time : null);
    };
    chart.subscribeCrosshairMove(onCrosshair);

    return () => {
      savedRangeRef.current = chart.timeScale().getVisibleLogicalRange();
      chart.unsubscribeCrosshairMove(onCrosshair);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      priceLinesRef.current = [];
      rsiLinesRef.current = [];
      macdZeroRef.current = null;
    };
  }, [paneKey]);

  // Apply theme colors to chart & series.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s) return;
    chartRef.current?.applyOptions(chartOptions(palette));
    s.candles.applyOptions({
      upColor: palette.up,
      downColor: palette.down,
      wickUpColor: palette.up,
      wickDownColor: palette.down,
    });
    s.ema20.applyOptions({ color: palette.read });
    s.ema50.applyOptions({ color: palette.warn });
    s.ema200.applyOptions({ color: palette.signal });
    s.bbUpper.applyOptions({ color: withAlpha(palette.alt, 0.75) });
    s.bbMid.applyOptions({ color: withAlpha(palette.alt, 0.45) });
    s.bbLower.applyOptions({ color: withAlpha(palette.alt, 0.75) });
    s.volSma?.applyOptions({ color: palette.signal });
    s.rsi?.applyOptions({ color: palette.alt });
    s.macdLine?.applyOptions({ color: palette.read });
    s.macdSignal?.applyOptions({ color: palette.warn });
    s.atr?.applyOptions({ color: palette.warn });

    if (s.rsi) {
      for (const line of rsiLinesRef.current) s.rsi.removePriceLine(line);
      rsiLinesRef.current = [
        s.rsi.createPriceLine({
          price: 70,
          color: withAlpha(palette.down, 0.7),
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "",
        }),
        s.rsi.createPriceLine({
          price: 50,
          color: palette.gridStrong,
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: false,
          title: "",
        }),
        s.rsi.createPriceLine({
          price: 30,
          color: withAlpha(palette.up, 0.7),
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "",
        }),
      ];
    }
    if (s.macdLine) {
      if (macdZeroRef.current) s.macdLine.removePriceLine(macdZeroRef.current);
      macdZeroRef.current = s.macdLine.createPriceLine({
        price: 0,
        color: palette.gridStrong,
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        axisLabelVisible: false,
        title: "",
      });
    }
  }, [palette, paneKey]);

  // Toggle visibility of Pane-0 overlays without rebuilding the chart.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s) return;
    s.ema20.applyOptions({ visible: layers.ema });
    s.ema50.applyOptions({ visible: layers.ema });
    s.ema200.applyOptions({ visible: layers.ema });
    s.bbUpper.applyOptions({ visible: layers.bb });
    s.bbMid.applyOptions({ visible: layers.bb });
    s.bbLower.applyOptions({ visible: layers.bb });
  }, [layers.ema, layers.bb, paneKey]);

  // Optionally expand Y-axis autoscale so the full 20d channel stays in frame.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s) return;
    if (layers.daily && layers.fitDaily && daily) {
      const bounds = [daily.upper, daily.mid, daily.lower].filter((v): v is number => v !== null);
      const lo = Math.min(...bounds);
      const hi = Math.max(...bounds);
      s.candles.applyOptions({
        autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
          const info = base();
          if (!info?.priceRange) return { priceRange: { minValue: lo, maxValue: hi } };
          return {
            priceRange: {
              minValue: Math.min(info.priceRange.minValue, lo),
              maxValue: Math.max(info.priceRange.maxValue, hi),
            },
          };
        },
      });
    } else {
      s.candles.applyOptions({ autoscaleInfoProvider: undefined });
    }
  }, [layers.daily, layers.fitDaily, daily, paneKey]);

  useEffect(() => {
    setHoveredTime(null);
  }, [symbol]);

  // Populate all series data.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s) return;

    s.candles.setData(
      rows.map((r) => ({
        time: toChartTime(r.openTimeMs),
        open: r.open,
        high: r.high,
        low: r.low,
        close: r.close,
      })),
    );
    s.ema20.setData(toLineData(rows, (r) => r.ema20));
    s.ema50.setData(toLineData(rows, (r) => r.ema50));
    s.ema200.setData(toLineData(rows, (r) => r.ema200));
    s.bbUpper.setData(toLineData(rows, (r) => r.bbUpper));
    s.bbMid.setData(toLineData(rows, (r) => r.bbMid));
    s.bbLower.setData(toLineData(rows, (r) => r.bbLower));

    s.vol?.setData(
      rows.map((r) => ({
        time: toChartTime(r.openTimeMs),
        value: r.volume,
        color: withAlpha(r.close >= r.open ? palette.up : palette.down, 0.45),
      })),
    );
    s.volSma?.setData(toLineData(rows, (r) => r.volSma20));
    s.rsi?.setData(toLineData(rows, (r) => r.rsi14));
    s.macdHist?.setData(
      rows
        .filter((r) => r.macdHist !== null)
        .map((r) => ({
          time: toChartTime(r.openTimeMs),
          value: r.macdHist as number,
          color: withAlpha((r.macdHist as number) >= 0 ? palette.up : palette.down, 0.55),
        })),
    );
    s.macdLine?.setData(toLineData(rows, (r) => r.macdLine));
    s.macdSignal?.setData(toLineData(rows, (r) => r.macdSignal));
    s.atr?.setData(toLineData(rows, (r) => r.atrPct));

    extremesRef.current = null;
    if (rows.length > 0) {
      if (fittedSymbolRef.current !== symbol) {
        chartRef.current?.timeScale().fitContent();
        fittedSymbolRef.current = symbol;
        savedRangeRef.current = null;
      } else if (savedRangeRef.current !== null) {
        chartRef.current?.timeScale().setVisibleLogicalRange(savedRangeRef.current);
        savedRangeRef.current = null;
      }
    }
  }, [rows, symbol, palette, paneKey]);

  // Reshape the latest candle on live price ticks.
  useEffect(() => {
    const last = candles.at(-1);
    const price = Number(priceText);
    if (!last || !priceText || !Number.isFinite(price)) return;
    const { bar, extremes } = nextLiveBar(last, price, extremesRef.current);
    extremesRef.current = extremes;
    seriesRef.current?.candles.update({ ...bar, time: toChartTime(bar.openTimeMs) });
  }, [candles, priceText, paneKey]);

  // Draw position levels + daily trend channel levels on the price pane.
  useEffect(() => {
    const s = seriesRef.current;
    if (!s) return;
    for (const line of priceLinesRef.current) s.candles.removePriceLine(line);
    const dailyLines: LevelLine[] = [];
    if (layers.daily && daily) {
      const n = daily.lookback;
      dailyLines.push({
        price: daily.upper,
        title: `${n}d high`,
        color: palette.up,
        style: LineStyle.Dashed,
      });
      if (daily.mid !== null) {
        dailyLines.push({
          price: daily.mid,
          title: `${n}d mid`,
          color: palette.signal,
          style: LineStyle.Dashed,
        });
      }
      if (daily.lower !== null) {
        dailyLines.push({
          price: daily.lower,
          title: `${n}d low`,
          color: palette.down,
          style: LineStyle.Dashed,
        });
      }
    }
    priceLinesRef.current = [...dailyLines, ...positionLevels].map((level) =>
      s.candles.createPriceLine({
        price: level.price,
        title: level.title,
        color: level.color,
        lineWidth: 1,
        lineStyle: level.style,
        axisLabelVisible: true,
      }),
    );
  }, [positionLevels, daily, layers.daily, palette, symbol, paneKey]);

  // Trade entry & exit markers on the 15m bars.
  useEffect(() => {
    const markers: SeriesMarker<Time>[] = marks.map((m) =>
      m.kind === "long"
        ? { time: toChartTime(m.openTimeMs), position: "belowBar", shape: "arrowUp", color: palette.up, text: m.text }
        : m.kind === "short"
          ? { time: toChartTime(m.openTimeMs), position: "aboveBar", shape: "arrowDown", color: palette.down, text: m.text }
          : { time: toChartTime(m.openTimeMs), position: "aboveBar", shape: "circle", color: palette.warn, text: m.text },
    );
    seriesRef.current?.markers.setMarkers(markers);
  }, [marks, palette, paneKey]);

  const toggle = (key: keyof Layers) => setLayers((prev) => ({ ...prev, [key]: !prev[key] }));
  const livePriceNum = priceText !== undefined && Number.isFinite(Number(priceText)) ? Number(priceText) : null;
  const activeBar = (hoveredTime !== null ? byTime.get(hoveredTime) : undefined) ?? rows.at(-1) ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-1 border-b px-2 py-1">
        <TogglePill
          active={layers.daily}
          onClick={() => toggle("daily")}
          swatch={palette.signal}
          hint="Overlay the daily Donchian channel (high, midpoint, low) on this chart."
        >
          {daily ? `${daily.lookback}d trend` : "Daily"}
        </TogglePill>
        {layers.daily && daily && (
          <TogglePill
            active={layers.fitDaily}
            onClick={() => toggle("fitDaily")}
            hint="Expand the price axis to keep all daily trend levels in frame, or leave off to zoom into the 15m bars."
          >
            Fit {daily.lookback}d
          </TogglePill>
        )}
        <TogglePill
          active={layers.ema}
          onClick={() => toggle("ema")}
          swatch={palette.read}
          hint="Exponential moving averages: EMA 20 (teal), EMA 50 (amber), EMA 200 (gold)."
        >
          EMA 20/50/200
        </TogglePill>
        <TogglePill
          active={layers.bb}
          onClick={() => toggle("bb")}
          swatch={palette.alt}
          hint="Bollinger Bands (20-bar SMA ± 2σ)."
        >
          BB 20,2
        </TogglePill>
        <span className="mx-1 h-3.5 w-px bg-border" aria-hidden="true" />
        <TogglePill
          active={layers.vol}
          onClick={() => toggle("vol")}
          swatch={palette.up}
          hint="Bar volume histogram with its 20-bar moving average (gold line)."
        >
          Vol
        </TogglePill>
        <TogglePill
          active={layers.rsi}
          onClick={() => toggle("rsi")}
          swatch={palette.alt}
          hint="RSI 14 (Wilder smoothing) with 70 / 50 / 30 reference lines."
        >
          RSI 14
        </TogglePill>
        <TogglePill
          active={layers.macd}
          onClick={() => toggle("macd")}
          swatch={palette.read}
          hint="MACD (12, 26, 9): MACD line (teal), signal (amber), histogram."
        >
          MACD
        </TogglePill>
        <TogglePill
          active={layers.atr}
          onClick={() => toggle("atr")}
          swatch={palette.warn}
          hint="ATR 14 as % of close — the volatility measure Scout checks."
        >
          ATR%
        </TogglePill>
      </div>
      <ReadoutBar bar={activeBar} livePrice={livePriceNum} isHovering={hoveredTime !== null} daily={daily} />
      <div className="relative min-h-0 flex-1">
        <div ref={containerRef} className="absolute inset-0" />
        {candles.length === 0 && (
          <div className="absolute inset-0">
            <EmptyState>No candles for {symbol} yet</EmptyState>
          </div>
        )}
      </div>
    </div>
  );
}
