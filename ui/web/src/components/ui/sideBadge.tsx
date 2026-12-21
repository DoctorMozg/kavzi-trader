import { Badge } from "@/components/ui/badge";

export function SideBadge({ side }: { side: "LONG" | "SHORT" | "CLOSE" }) {
  return <Badge tone={side === "LONG" ? "ok" : side === "SHORT" ? "danger" : "neutral"}>{side}</Badge>;
}
