import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { DecisionDetail } from "@/components/panels/DecisionDetail";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/panel";
import { fmtTime } from "@/lib/format";
import type { Decision, Stage } from "@/lib/protocol";
import { cn } from "@/lib/utils";
import { useStore } from "@/state/store";

const STAGE_NAME: Partial<Record<Stage, string>> = { scout: "Scout", analyst: "Analyst", trader: "Trader" };

function verdictTone(verdict: string) {
  if (verdict === "INTERESTING" || verdict === "LONG") return "ok" as const;
  if (verdict === "SHORT") return "danger" as const;
  return "neutral" as const;
}

function HistoryRow({ decision }: { decision: Decision }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="border-t">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 px-1 py-1.5 text-left text-xs hover:bg-muted"
      >
        <ChevronRight className={cn("size-3 shrink-0 transition-transform duration-(--dur-dash)", open && "rotate-90")} />
        <span className="shrink-0 tabular-nums text-muted-foreground">{fmtTime(decision.ts_ms)}</span>
        <Badge tone={verdictTone(decision.verdict)}>{decision.verdict}</Badge>
        <span className="truncate text-muted-foreground">{decision.summary}</span>
      </button>
      {open && (
        <div className="animate-in fade-in px-1 pb-3 pl-6">
          <DecisionDetail decision={decision} />
        </div>
      )}
    </li>
  );
}

export function StageInspector({ stage, symbol }: { stage: Stage; symbol: string }) {
  const decisions = useStore((s) => s.data.decisions);
  const history = decisions.filter((d) => d.symbol === symbol && d.stage === stage).reverse();
  const name = STAGE_NAME[stage] ?? stage;
  const [latest, ...older] = history;
  if (!latest) {
    return (
      <EmptyState>
        No {name} results for {symbol || "this symbol"} yet. {name} runs only while the LLM pipeline is the active
        strategy.
      </EmptyState>
    );
  }
  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="label text-muted-foreground">latest</span>
        <span className="tabular-nums text-muted-foreground">{fmtTime(latest.ts_ms)}</span>
        <Badge tone={verdictTone(latest.verdict)}>{latest.verdict}</Badge>
        {latest.latency_ms !== null && (
          <span className="ml-auto tabular-nums text-muted-foreground">{latest.latency_ms} ms</span>
        )}
      </div>
      <DecisionDetail decision={latest} />
      {older.length > 0 && (
        <div>
          <div className="label mb-1 text-muted-foreground">history · {older.length} earlier</div>
          <ul>
            {older.map((d) => (
              <HistoryRow key={d.event_id} decision={d} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
