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
  read: string;
  warn: string;
}

const DARK_QUERY = "(prefers-color-scheme: dark)";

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
    read: role("--read"),
    warn: role("--warn"),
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
