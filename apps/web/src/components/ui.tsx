/** UI primitives. Small, unopinionated, and shared by every screen. */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";

export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/* ---------------------------------------------------------------- buttons */
type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "ghost" | "outline" | "danger";
  size?: "sm" | "md";
};

export function Button({ variant = "outline", size = "sm", className, ...rest }: ButtonProps) {
  const base =
    "inline-flex items-center justify-center gap-1.5 rounded-[5px] font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed select-none";
  const sizes = { sm: "h-7 px-2.5 text-[12px]", md: "h-9 px-3.5 text-[13px]" };
  const variants = {
    primary:
      "bg-[var(--color-signal)] text-white hover:brightness-110 active:brightness-95 shadow-[inset_0_1px_0_rgba(255,255,255,.18)]",
    outline:
      "border border-[var(--color-line-strong)] text-[var(--color-ink)] hover:bg-[var(--color-surface-2)]",
    ghost: "text-[var(--color-ink-2)] hover:text-[var(--color-ink)] hover:bg-[var(--color-surface-2)]",
    danger: "border border-[color-mix(in_oklab,var(--color-err)_40%,transparent)] text-[var(--color-err)] hover:bg-[color-mix(in_oklab,var(--color-err)_12%,transparent)]",
  };
  return <button className={cn(base, sizes[size], variants[variant], className)} {...rest} />;
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="rounded-[3px] border border-[var(--color-line-strong)] bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-ink-2)]">
      {children}
    </kbd>
  );
}

/* ----------------------------------------------------------------- inputs */
export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="label mb-1 block">{label}</span>
      {children}
      {hint ? <span className="mt-1 block text-[11px] text-[var(--color-ink-3)]">{hint}</span> : null}
    </label>
  );
}

const inputClass =
  "w-full rounded-[5px] border border-[var(--color-line-strong)] bg-[var(--color-surface-2)] px-2.5 py-1.5 text-[12.5px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-3)] focus:border-[var(--color-signal)] focus:outline-none";

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cn(inputClass, props.className)} />;
}

export function Textarea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...props} className={cn(inputClass, "font-mono text-[12px] leading-relaxed", props.className)} />;
}

export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) {
  // Width is opt-in: callers that need a compact control pass their own width,
  // and it must win over the default without fighting Tailwind specificity.
  const { className, style, ...rest } = props;
  return (
    <select
      {...rest}
      style={{ ...style }}
      className={cn(inputClass.replace("w-full ", ""), "w-full pr-7", className)}
    />
  );
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative h-[18px] w-8 rounded-full border transition-colors",
        checked
          ? "border-[var(--color-signal)] bg-[var(--color-signal)]"
          : "border-[var(--color-line-strong)] bg-[var(--color-surface-3)]",
      )}
    >
      <span
        className={cn(
          "absolute top-[2px] h-[12px] w-[12px] rounded-full bg-white transition-all",
          checked ? "left-[16px]" : "left-[2px]",
        )}
      />
    </button>
  );
}

/* ---------------------------------------------------------------- surface */
export function Panel({
  children,
  className,
  as: Tag = "div",
}: {
  children: ReactNode;
  className?: string;
  as?: "div" | "section" | "aside";
}) {
  return <Tag className={cn("panel", className)}>{children}</Tag>;
}

export function PanelHeader({
  title,
  subtitle,
  actions,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-center justify-between gap-3 px-3 py-2", className)}>
      <div className="min-w-0">
        <div className="truncate text-[12.5px] font-medium text-[var(--color-ink)]">{title}</div>
        {subtitle ? <div className="truncate text-[11px] text-[var(--color-ink-3)]">{subtitle}</div> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
    </div>
  );
}

/* ----------------------------------------------------------------- status */
export function Badge({
  children,
  tone = "neutral",
  className,
}: {
  children: ReactNode;
  tone?: "neutral" | "ok" | "warn" | "err" | "info" | "signal";
  className?: string;
}) {
  const tones: Record<string, string> = {
    neutral: "border-[var(--color-line-strong)] text-[var(--color-ink-2)]",
    ok: "border-[color-mix(in_oklab,var(--color-ok)_35%,transparent)] text-[var(--color-ok)] bg-[color-mix(in_oklab,var(--color-ok)_10%,transparent)]",
    warn: "border-[color-mix(in_oklab,var(--color-warn)_35%,transparent)] text-[var(--color-warn)] bg-[color-mix(in_oklab,var(--color-warn)_10%,transparent)]",
    err: "border-[color-mix(in_oklab,var(--color-err)_35%,transparent)] text-[var(--color-err)] bg-[color-mix(in_oklab,var(--color-err)_10%,transparent)]",
    info: "border-[color-mix(in_oklab,var(--color-info)_35%,transparent)] text-[var(--color-info)] bg-[color-mix(in_oklab,var(--color-info)_10%,transparent)]",
    signal:
      "border-[color-mix(in_oklab,var(--color-signal)_40%,transparent)] text-[var(--color-signal)] bg-[var(--color-signal-soft)]",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-[4px] border px-1.5 py-[1px] font-mono text-[10px] uppercase tracking-[0.08em]",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Dot({ color, pulse = false }: { color: string; pulse?: boolean }) {
  return (
    <span
      className={cn("inline-block h-[6px] w-[6px] rounded-full", pulse && "animate-pulse")}
      style={{ background: color }}
    />
  );
}

export function StatusDot({ status }: { status: string }) {
  const color =
    status === "ok" ? "var(--color-ok)" : status === "error" ? "var(--color-err)" : "var(--color-ink-3)";
  return <Dot color={color} />;
}

/* ------------------------------------------------------------------ state */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("skeleton", className)} />;
}

export function EmptyState({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      <div className="text-[13px] font-medium text-[var(--color-ink-2)]">{title}</div>
      {hint ? <div className="max-w-[46ch] text-[12px] text-[var(--color-ink-3)]">{hint}</div> : null}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: Error | null; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <div className="flex flex-col items-start gap-2 px-3 py-4">
      <div className="flex items-center gap-2">
        <Badge tone="err">error</Badge>
        <span className="text-[12.5px] text-[var(--color-ink)]">{error.message || "Request failed"}</span>
      </div>
      {onRetry ? (
        <Button size="sm" onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ toast */
type Toast = { id: number; title: string; tone?: "ok" | "err" | "info"; detail?: string };
const ToastCtx = createContext<{ push: (t: Omit<Toast, "id">) => void }>({ push: () => {} });

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((t: Omit<Toast, "id">) => {
    const id = Date.now() + Math.random();
    setItems((prev) => [...prev, { ...t, id }]);
    window.setTimeout(() => setItems((prev) => prev.filter((i) => i.id !== id)), 5000);
  }, []);
  const value = useMemo(() => ({ push }), [push]);
  return (
    <ToastCtx.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[320px] flex-col gap-2">
        {items.map((item) => (
          <div
            key={item.id}
            className="panel pointer-events-auto px-3 py-2 shadow-lg"
            role="status"
            aria-live="polite"
          >
            <div className="flex items-center gap-2">
              <Badge tone={item.tone === "err" ? "err" : item.tone === "ok" ? "ok" : "info"}>
                {item.tone ?? "info"}
              </Badge>
              <span className="text-[12.5px] text-[var(--color-ink)]">{item.title}</span>
            </div>
            {item.detail ? (
              <div className="mt-1 text-[11.5px] text-[var(--color-ink-3)]">{item.detail}</div>
            ) : null}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

export function useToast() {
  return useContext(ToastCtx);
}

/* ----------------------------------------------------------------- dialog */
export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  width = 520,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  const titleId = useId();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    ref.current?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center bg-black/60 p-6 pt-[12vh]" onMouseDown={onClose}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onMouseDown={(event) => event.stopPropagation()}
        className="panel w-full overflow-hidden shadow-2xl"
        style={{ maxWidth: width }}
      >
        <div className="flex items-center justify-between border-b border-[var(--color-line)] px-3 py-2">
          <h2 id={titleId} className="text-[13px] font-medium">
            {title}
          </h2>
          <Button variant="ghost" onClick={onClose} aria-label="Close dialog">
            ✕
          </Button>
        </div>
        <div className="max-h-[62vh] overflow-auto p-3">{children}</div>
        {footer ? (
          <div className="flex items-center justify-end gap-2 border-t border-[var(--color-line)] px-3 py-2">
            {footer}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------- misc */
export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="ghost"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          /* clipboard unavailable */
        }
      }}
    >
      {copied ? "Copied" : label}
    </Button>
  );
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: { id: T; label: string; count?: number }[];
  value: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="flex items-center gap-0.5 border-b border-[var(--color-line)]" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab.id}
          role="tab"
          aria-selected={value === tab.id}
          onClick={() => onChange(tab.id)}
          className={cn(
            "-mb-px border-b-2 px-2.5 py-2 text-[12px] transition-colors",
            value === tab.id
              ? "border-[var(--color-signal)] text-[var(--color-ink)]"
              : "border-transparent text-[var(--color-ink-3)] hover:text-[var(--color-ink-2)]",
          )}
        >
          {tab.label}
          {tab.count !== undefined ? (
            <span className="ml-1.5 font-mono text-[10px] text-[var(--color-ink-3)]">{tab.count}</span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

export function Kpi({
  label,
  value,
  delta,
  tone = "neutral",
  hint,
  spark,
}: {
  label: string;
  value: ReactNode;
  delta?: string;
  tone?: "neutral" | "ok" | "warn" | "err";
  hint?: string;
  spark?: ReactNode;
}) {
  const deltaColor =
    tone === "ok"
      ? "var(--color-ok)"
      : tone === "warn"
        ? "var(--color-warn)"
        : tone === "err"
          ? "var(--color-err)"
          : "var(--color-ink-3)";
  return (
    <div className="min-w-0 px-3 py-2.5">
      <div className="label truncate">{label}</div>
      <div className="num mt-1 truncate text-[20px] leading-tight text-[var(--color-ink)]">{value}</div>
      <div className="mt-0.5 flex items-center justify-between gap-2">
        <span
          className="line-clamp-2 font-mono text-[10px] leading-[1.25]"
          style={{ color: deltaColor }}
          title={delta ?? hint}
        >
          {delta ?? hint ?? "\u00a0"}
        </span>
        {spark}
      </div>
    </div>
  );
}

export function Collapse({
  title,
  children,
  defaultOpen = false,
  right,
}: {
  title: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  right?: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-1 py-1.5 text-left hover:bg-[var(--color-surface-2)]"
        aria-expanded={open}
      >
        <span className="flex items-center gap-2 text-[12px] text-[var(--color-ink-2)]">
          <span className="font-mono text-[10px] text-[var(--color-ink-3)]">{open ? "▾" : "▸"}</span>
          {title}
        </span>
        {right}
      </button>
      {open ? <div className="pb-2">{children}</div> : null}
    </div>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
    return <div className="px-1 py-1 text-[11.5px] text-[var(--color-ink-3)]">not captured</div>;
  }
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <pre className="max-h-[320px] overflow-auto whitespace-pre-wrap break-words rounded-[5px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-2 font-mono text-[11.5px] leading-relaxed text-[var(--color-ink-2)]">
      {text}
    </pre>
  );
}
