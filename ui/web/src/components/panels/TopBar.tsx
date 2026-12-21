import { Badge } from "@/components/ui/badge";
import { Hint } from "@/components/ui/hint";
import { fmtDuration } from "@/lib/format";
import { useNow } from "@/lib/useNow";
import { cn } from "@/lib/utils";
import { useStore } from "@/state/store";

// The live link is the one gold signal of the page (SG-C1); trouble states use their own roles.
const STATUS_TONE = {
  live: "text-signal-text",
  connecting: "text-warn",
  reconnecting: "text-loss",
} as const;

function ConnectionIndicator() {
  const status = useStore((s) => s.status);
  const lastMessageMs = useStore((s) => s.lastMessageMs);
  const now = useNow();
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      <span className={cn("label flex items-center gap-1.5", STATUS_TONE[status])}>
        <span aria-hidden className="size-[7px] bg-current" />
        <Hint content="WebSocket link to the dashboard server. The trader keeps running if this drops.">
          {status}
        </Hint>
      </span>
      {lastMessageMs !== null && (
        <Hint plain className="tabular-nums" content="Time since the last message from the server">
          {fmtDuration(now - lastMessageMs)} ago
        </Hint>
      )}
    </div>
  );
}

function Uptime() {
  const startedMs = useStore((s) => s.data.account?.session_started_at_ms);
  const now = useNow();
  if (startedMs === undefined) return null;
  return (
    <Hint plain className="text-xs text-muted-foreground" content="Time since the trader process started">
      Uptime <span className="tabular-nums text-foreground">{fmtDuration(now - startedMs)}</span>
    </Hint>
  );
}

export function TopBar() {
  const isPaper = useStore((s) => s.data.account?.is_paper);
  return (
    <header
      data-theme="enamel"
      className="flex min-h-16 flex-wrap items-center gap-x-6 gap-y-2 bg-background px-6 py-3 text-foreground"
    >
      <div className="flex items-center gap-3">
        <img src="/mark-enamel.svg" alt="" className="size-6" />
        <h1 className="text-[22px] font-bold leading-7 tracking-[-0.01em]">KavziTrader</h1>
      </div>
      {isPaper !== undefined && (
        <Hint
          plain
          content={
            isPaper
              ? "Paper mode: orders fill against live Binance prices on a simulated account. No real money moves."
              : "Live mode: orders go to Binance with real funds."
          }
        >
          <Badge tone={isPaper ? "read" : "warn"}>{isPaper ? "Paper" : "Live"}</Badge>
        </Hint>
      )}
      <div className="ml-auto flex flex-wrap items-center gap-x-5 gap-y-1">
        <Uptime />
        <ConnectionIndicator />
      </div>
    </header>
  );
}
