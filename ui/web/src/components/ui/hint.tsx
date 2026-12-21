import * as Tooltip from "@radix-ui/react-tooltip";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export function HintProvider({ children }: { children: ReactNode }) {
  return (
    <Tooltip.Provider delayDuration={150} skipDelayDuration={100}>
      {children}
    </Tooltip.Provider>
  );
}

// Dotted underline marks text that explains itself on hover or keyboard focus.
export function Hint({
  content,
  children,
  plain = false,
  wide = false,
  className,
}: {
  content: ReactNode;
  children: ReactNode;
  plain?: boolean;
  wide?: boolean;
  className?: string;
}) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <span
          tabIndex={0}
          className={cn(
            "cursor-help outline-none focus-visible:ring-1 focus-visible:ring-focus",
            !plain && "underline decoration-muted-foreground/40 decoration-dotted underline-offset-2",
            className,
          )}
        >
          {children}
        </span>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          side="top"
          sideOffset={6}
          collisionPadding={8}
          className={cn(
            "animate-in fade-in z-50 rounded border border-rule-strong bg-card px-3 py-2 font-sans text-xs normal-case leading-relaxed tracking-normal text-foreground [font-variation-settings:normal]",
            wide ? "max-w-xl" : "max-w-sm",
          )}
        >
          {content}
          <Tooltip.Arrow className="fill-rule-strong" />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
