import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

// Tones are SGON roles; the word inside always carries the meaning, the colour only repeats it.
const badge = cva("label inline-flex items-center rounded-sm px-1.5 py-0.5 leading-none", {
  variants: {
    tone: {
      neutral: "bg-muted text-soft",
      ok: "bg-profit/14 text-profit",
      danger: "bg-loss/14 text-loss",
      warn: "bg-warn/14 text-warn",
      read: "bg-read/14 text-read-text",
      alt: "bg-alt/14 text-alt",
      idle: "bg-idle/20 text-soft",
    },
  },
  defaultVariants: { tone: "neutral" },
});

export type BadgeTone = NonNullable<VariantProps<typeof badge>["tone"]>;

export function Badge({
  tone,
  className,
  ...props
}: ComponentProps<"span"> & VariantProps<typeof badge>) {
  return <span className={cn(badge({ tone }), className)} {...props} />;
}
