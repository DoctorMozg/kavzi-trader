import {
  createChart,
  createSeriesMarkers,
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { useEffect, useMemo, useRef } from "react";
import { Hint } from "@/components/ui/hint";
import { EmptyState } from "@/components/ui/panel";
import { chartOptions, readChartPalette, toChartTime, useChartPalette, type ChartPalette } from "@/lib/chartTheme";
import { fmtPrice } from "@/lib/format";
import type { OpenPosition, TrendSymbol } from "@/lib/protocol";
import { checkedClose, DAY_MS, stopSegment, tradeMarks } from "@/lib/trend";
import { useStore } from "@/state/store";


interface DailySeries {
  close: LineData<Time>[];
  upper: LineData<Time>[];
  exit: LineData<Time>[];
  lower: LineData<Time>[];
  stop: LineData<Time>[];
  todayMs: number;
}

// Closed days, plus today's forming point at the levels the next close must break.
// The channel low is drawn only when the exit sits elsewhere (the midpoint).
function dailySeries(
  symbol: TrendSymbol,
  midExit: boolean,
  position: OpenPosition | null,
  palette: ChartPalette,
): DailySeries {
  const close: LineData<Time>[] = [];
  const upper: LineData<Time>[] = [];
  const exit: LineData<Time>[] = [];
  const lower: LineData<Time>[] = [];
  for (const day of symbol.days) {
    const time = toChartTime(day.day_ms);
    close.push({ time, value: day.close, color: day.signal > 0 ? palette.up : palette.text });
    if (day.upper !== null) upper.push({ time, value: day.upper });
    if (day.exit !== null) exit.push({ time, value: day.exit });
    if (midExit && day.lower !== null) lower.push({ time, value: day.lower });
  }
  const todayMs = (symbol.days.at(-1)?.day_ms ?? 0) + DAY_MS;
  upper.push({ time: toChartTime(todayMs), value: symbol.entry_level });
  exit.push({ time: toChartTime(todayMs), value: symbol.exit_level });
  const stop = stopSegment(position, symbol.days[0]?.day_ms ?? todayMs, todayMs).map((p) => ({
    time: toChartTime(p.dayMs),
    value: p.value,
  }));
  return { close, upper, exit, lower, stop, todayMs };
}

function channelLine(
  chart: IChartApi,
  title: string,
  lineStyle: LineStyle = LineStyle.Dashed,
): ISeriesApi<"Line"> {
  return chart.addSeries(LineSeries, {
    lineWidth: 1,
    lineStyle,
    title,
    priceLineVisible: false,
    crosshairMarkerVisible: false,
  });
}

export function DailyChart({ symbol }: { symbol: string }) {
  const trendSymbol = useStore((s) => s.data.trend?.symbols.find((t) => t.symbol === symbol));
  const lookback = useStore((s) => s.data.trend?.lookback);
  const midExit = useStore((s) => s.data.trend?.exit_rule === "mid");
  const checkHours = useStore((s) => s.data.trend?.check_hours ?? 24);
  const close = checkedClose({ check_hours: checkHours });
  const priceText = useStore((s) => s.data.account?.prices[symbol]);
  const position = useStore((s) => s.data.account?.positions.find((p) => p.symbol === symbol) ?? null);
  const stopPct = useStore((s) => s.data.trend?.disaster_stop_pct);
  const trades = useStore((s) => s.data.trades);
  const closed = useStore((s) => s.data.closed);
  const palette = useChartPalette();
  const series = useMemo(
    () => (trendSymbol ? dailySeries(trendSymbol, midExit, position, palette) : null),
    [trendSymbol, midExit, position, palette],
  );
  const marks = useMemo(() => tradeMarks(symbol, trades, closed), [symbol, trades, closed]);

  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const closeRef = useRef<ISeriesApi<"Line"> | null>(null);
  const upperRef = useRef<ISeriesApi<"Line"> | null>(null);
  const exitRef = useRef<ISeriesApi<"Line"> | null>(null);
  const lowerRef = useRef<ISeriesApi<"Line"> | null>(null);
  const stopRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const fittedRef = useRef<string | null>(null);

  useEffect(() => {
    const chart = createChart(containerRef.current!, chartOptions(readChartPalette()));
    chartRef.current = chart;
    closeRef.current = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false });
    upperRef.current = channelLine(chart, "entry");
    exitRef.current = channelLine(chart, "exit");
    lowerRef.current = channelLine(chart, "low", LineStyle.Dotted);
    stopRef.current = channelLine(chart, "stop", LineStyle.SparseDotted);
    markersRef.current = createSeriesMarkers(closeRef.current, []);
    return () => {
      chart.remove();
      chartRef.current = null;
      closeRef.current = null;
      upperRef.current = null;
      exitRef.current = null;
      lowerRef.current = null;
      stopRef.current = null;
      markersRef.current = null;
      fittedRef.current = null;
    };
  }, []);

  useEffect(() => {
    const options = chartOptions(palette);
    chartRef.current?.applyOptions({ ...options, timeScale: { ...options.timeScale, timeVisible: false } });
    upperRef.current?.applyOptions({ color: palette.up });
    exitRef.current?.applyOptions({ color: palette.down });
    lowerRef.current?.applyOptions({ color: palette.text });
    stopRef.current?.applyOptions({ color: palette.warn });
  }, [palette]);

  useEffect(() => {
    if (!series) return;
    closeRef.current?.setData(series.close);
    upperRef.current?.setData(series.upper);
    exitRef.current?.setData(series.exit);
    lowerRef.current?.setData(series.lower);
    stopRef.current?.setData(series.stop);
    if (fittedRef.current !== symbol) {
      chartRef.current?.timeScale().fitContent();
      fittedRef.current = symbol;
    }
  }, [series, symbol]);

  useEffect(() => {
    const price = Number(priceText);
    if (!series || !priceText || !Number.isFinite(price)) return;
    closeRef.current?.update({ time: toChartTime(series.todayMs), value: price, color: palette.ink });
  }, [series, priceText, palette]);

  useEffect(() => {
    const markers: SeriesMarker<Time>[] = marks.map((m) =>
      m.kind === "entry"
        ? { time: toChartTime(m.dayMs), position: "belowBar", shape: "arrowUp", color: palette.up, text: m.text }
        : { time: toChartTime(m.dayMs), position: "aboveBar", shape: "arrowDown", color: palette.down, text: m.text },
    );
    markersRef.current?.setMarkers(markers);
  }, [marks, series, palette]);

  return (
    <div className="relative h-full min-h-0">
      <div ref={containerRef} className="absolute inset-0" />
      {series ? (
        <div className="absolute left-2 top-1 z-10 flex gap-3 text-[11px] text-muted-foreground">
          <Hint plain content={`Highest close of the previous ${lookback} days. A ${close} above this line turns the symbol LONG.`}>
            <span className="text-profit">- -</span> {lookback}d high: entry
          </Hint>
          {midExit ? (
            <>
              <Hint plain content={`Midpoint of the previous ${lookback} days' highest and lowest close. A ${close} below this line turns the symbol FLAT.`}>
                <span className="text-loss">- -</span> {lookback}d midpoint: exit
              </Hint>
              <Hint plain content={`Lowest close of the previous ${lookback} days, for reference: the old exit level.`}>
                <span>···</span> {lookback}d low
              </Hint>
            </>
          ) : (
            <Hint plain content={`Lowest close of the previous ${lookback} days. A ${close} below this line turns the symbol FLAT.`}>
              <span className="text-loss">- -</span> {lookback}d low: exit
            </Hint>
          )}
          {position && series.stop.length > 0 ? (
            <Hint plain content={`Disaster stop resting on the exchange at ${fmtPrice(Number(position.stop_loss))}, ${Math.round((stopPct ?? 0) * 100)}% below the fill. It trades only on a crash between ${close}s; normally the exit line sells first.`}>
              <span className="text-warn">· ·</span> disaster stop
            </Hint>
          ) : null}
          <Hint plain content="Daily close line, green on days the rule was LONG at the day's last check and grey when FLAT. The last point is the live price. Arrows mark actual entries and exits.">
            <span className="text-profit">━</span> long <span className="ml-1">━</span> flat
          </Hint>
        </div>
      ) : (
        <div className="absolute inset-0">
          <EmptyState>No trend state for {symbol} yet</EmptyState>
        </div>
      )}
    </div>
  );
}
