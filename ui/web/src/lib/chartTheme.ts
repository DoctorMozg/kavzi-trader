import {
  ColorType,
  type ChartOptions,
  type DeepPartial,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useState } from "react";

export interface ChartPalette {
  up: string;
  down: string;
  ink: string;
  text: string;
  grid: string;
  gridStrong: string;
  read: string;
  warn: string;
  signal: string;
  alt: string;
}

const DARK_QUERY = "(prefers-color-scheme: dark)";

// Converts a #rrggbb token into an rgba string for translucent fills/histograms on canvas.
export function withAlpha(hex: string, alpha: number): string {
  const clean = hex.trim().replace(/^#/, "");
  if (clean.length !== 6) return hex;
  const r = Number.parseInt(clean.slice(0, 2), 16);
  const g = Number.parseInt(clean.slice(2, 4), 16);
  const b = Number.parseInt(clean.slice(4, 6), 16);
  if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) return hex;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// Canvas charts cannot use CSS variables, so they read the SGON roles from the live tokens.
export function readChartPalette(): ChartPalette {
  const style = getComputedStyle(document.documentElement);
  const role = (name: string): string => style.getPropertyValue(name).trim();
  return {
    up: role("--ok"),
    down: role("--danger"),
    ink: role("--ink"),
    text: role("--ink-dim"),
    grid: role("--rule"),
    gridStrong: role("--rule-strong"),
    read: role("--read"),
    warn: role("--warn"),
    signal: role("--signal"),
    alt: role("--accent-4"),
  };
}

// The page uses data-theme="auto", so the palette changes when the OS switches light/dark.
export function useChartPalette(): ChartPalette {
  const [palette, setPalette] = useState<ChartPalette>(readChartPalette);
  useEffect(() => {
    const query = window.matchMedia(DARK_QUERY);
    const onChange = (): void => setPalette(readChartPalette());
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return palette;
}

export function chartOptions(palette: ChartPalette): DeepPartial<ChartOptions> {
  return {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: "transparent" },
      textColor: palette.text,
      fontFamily: "Archivo, 'Readex Pro', system-ui, sans-serif",
      attributionLogo: true,
      panes: {
        enableResize: true,
        separatorColor: palette.gridStrong,
        separatorHoverColor: withAlpha(palette.signal, 0.5),
      },
    },
    grid: {
      vertLines: { color: palette.grid },
      horzLines: { color: palette.grid },
    },
    rightPriceScale: { borderColor: palette.grid },
    timeScale: { borderColor: palette.grid, timeVisible: true, secondsVisible: false },
  };
}

// lightweight-charts renders axis labels in UTC; shifting by the local offset makes
// them match the local times shown in the tables.
export function toChartTime(ms: number): UTCTimestamp {
  const offsetS = new Date(ms).getTimezoneOffset() * 60;
  return (Math.floor(ms / 1000) - offsetS) as UTCTimestamp;
}
