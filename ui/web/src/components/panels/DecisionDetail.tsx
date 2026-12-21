import { Check, X } from "lucide-react";
import type { Decision } from "@/lib/protocol";
import { cn } from "@/lib/utils";

type DecisionCheck = Decision["checks"][number];

function CheckList({ title, checks }: { title: string; checks: DecisionCheck[] }) {
  if (checks.length === 0) return null;
  const passed = checks.filter((c) => c.passed).length;
  return (
    <div>
      <div className="label mb-1 text-muted-foreground">
        {title} · {passed}/{checks.length} pass
      </div>
      <ul className="space-y-1">
        {checks.map((check) => (
          <li key={check.name} className="grid grid-cols-[1rem_9rem_1fr] items-baseline gap-x-2 text-xs">
            {check.passed ? (
              <Check aria-label="passed" className="size-3.5 self-center text-profit" />
            ) : (
              <X aria-label="failed" className="size-3.5 self-center text-loss" />
            )}
            <span className={cn("font-medium", !check.passed && "text-muted-foreground")}>{check.name}</span>
            <span className="leading-snug text-muted-foreground">{check.detail}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function DecisionDetail({ decision }: { decision: Decision }) {
  const { facts, checks, reasoning } = decision;
  return (
    <div className="space-y-3">
      <p className="text-[13px] leading-snug">{decision.summary}</p>
      {facts.length > 0 && (
        <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-3 gap-y-0.5 text-xs">
          {facts.map((fact) => (
            <div key={fact.label} className="contents">
              <dt className="text-muted-foreground">{fact.label}</dt>
              <dd className="tabular-nums">{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}
      <CheckList title="Gates" checks={checks.filter((c) => c.kind === "gate")} />
      <CheckList title="Patterns" checks={checks.filter((c) => c.kind === "criterion")} />
      {reasoning && (
        <div>
          <div className="label mb-1 text-muted-foreground">
            {decision.stage === "scout" ? "Pattern" : "Reasoning"}
          </div>
          <p className="whitespace-pre-wrap rounded-sm bg-muted p-2 text-xs leading-relaxed text-muted-foreground">
            {reasoning}
          </p>
        </div>
      )}
    </div>
  );
}
