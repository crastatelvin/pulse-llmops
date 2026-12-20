/** Shared screen chrome: consistent padding, header and density. */
import type { ReactNode } from "react";

export function Screen({ children }: { children: ReactNode }) {
  return <div className="mx-auto w-full max-w-[1440px] px-3 py-3">{children}</div>;
}

export function CompactHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
      <div className="min-w-0">
        <h1 className="text-[15px] font-semibold tracking-tight text-[var(--color-ink)]">{title}</h1>
        {subtitle ? (
          <div className="truncate font-mono text-[10.5px] text-[var(--color-ink-3)]">{subtitle}</div>
        ) : null}
      </div>
      {actions ? <div className="flex items-center gap-1.5">{actions}</div> : null}
    </div>
  );
}
