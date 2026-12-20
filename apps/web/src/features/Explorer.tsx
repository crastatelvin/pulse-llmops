/** Trace explorer: filters bound to the URL, virtualized rows, drill-down. */
import { useMemo, useRef, useState } from "react";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { useVirtualizer } from "@tanstack/react-virtual";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  Input,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  StatusDot,
} from "../components/ui";
import { useEmbeddingsStatus, useFacets, useSemanticSearch, useSpans } from "../lib/queries";
import { useRange } from "../components/Shell";
import { KIND_COLOR, ago, clock, ms, num, truncate, usd } from "../lib/format";
import { api } from "../lib/api";
import type { Span } from "../lib/api";

const COLUMNS = [
  { id: "name", label: "span", width: "minmax(180px,2.2fr)" },
  { id: "model", label: "model", width: "minmax(120px,1.2fr)" },
  { id: "kind", label: "kind", width: "84px" },
  { id: "latency_ms", label: "latency", width: "84px", align: "right" },
  { id: "input_tokens", label: "in", width: "68px", align: "right" },
  { id: "output_tokens", label: "out", width: "68px", align: "right" },
  { id: "cost_usd", label: "cost", width: "90px", align: "right" },
  { id: "start_time", label: "when", width: "86px", align: "right" },
] as const;

export function ExplorerPage() {
  const search = useSearch({ strict: false }) as { range?: string; model?: string; status?: string; kind?: string; q?: string };
  const navigate = useNavigate();
  const range = useRange(search?.range);
  const [sort, setSort] = useState("-start_time");
  const [selected, setSelected] = useState<string | null>(null);
  const [semanticOpen, setSemanticOpen] = useState(false);
  const [semanticQuery, setSemanticQuery] = useState("");
  const semantic = useSemanticSearch();
  const embeddings = useEmbeddingsStatus();
  const scrollRef = useRef<HTMLDivElement>(null);

  const filters = useMemo(
    () => ({
      from: range.from,
      to: range.to,
      model: search?.model,
      status: search?.status,
      kind: search?.kind,
      q: search?.q,
      sort,
      limit: 300,
    }),
    [range.from, range.to, search?.model, search?.status, search?.kind, search?.q, sort],
  );

  const spans = useSpans(filters);
  const facets = useFacets(24);
  const rows = spans.data?.items ?? [];

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 30,
    overscan: 12,
  });

  const move = (delta: number) => {
    if (!rows.length) return;
    const index = rows.findIndex((row) => row.span_id === selected);
    const next = Math.min(rows.length - 1, Math.max(0, (index === -1 ? 0 : index + delta)));
    setSelected(rows[next].span_id);
    virtualizer.scrollToIndex(next, { align: "auto" });
  };

  const activeFilters = [
    search?.model && { key: "model", label: `model: ${search.model}` },
    search?.kind && { key: "kind", label: `kind: ${search.kind}` },
    search?.status && { key: "status", label: `status: ${search.status}` },
    search?.q && { key: "q", label: `search: ${search.q}` },
  ].filter(Boolean) as Array<{ key: string; label: string }>;

  const setFilter = (patch: Record<string, string | undefined>) => {
    navigate({ to: "/traces" as never, search: { ...(search ?? {}), ...patch } as never });
  };

  const onRowOpen = (span: Span) => {
    navigate({ to: "/traces/$traceId" as never, params: { traceId: span.trace_id } as never });
  };

  return (
    <Screen>
      <CompactHeader
        title="Traces"
        subtitle={`${range.label} · ${rows.length}${spans.data?.next_cursor ? "+" : ""} spans · filters live in the URL`}
        actions={
          <>
            <Button onClick={() => spans.refetch()} disabled={spans.isFetching}>
              {spans.isFetching ? "Refreshing…" : "Refresh"}
            </Button>
            <Button
              onClick={() => navigate({ to: "/traces" as never, search: { range: range.id } as never })}
              variant="ghost"
            >
              Clear filters
            </Button>
          </>
        }
      />

      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        <Input
          value={search?.q ?? ""}
          onChange={(event) => setFilter({ q: event.target.value || undefined })}
          placeholder="Search span name, model, error…"
          className="w-[240px]"
          aria-label="Search spans"
        />
        <Select
          value={search?.model ?? ""}
          onChange={(event) => setFilter({ model: event.target.value || undefined })}
          aria-label="Filter by model"
        >
          <option value="">all models</option>
          {(facets.data?.model ?? []).map((option) => (
            <option key={option.value} value={option.value}>
              {option.value} ({option.count})
            </option>
          ))}
        </Select>
        <Select
          value={search?.kind ?? ""}
          onChange={(event) => setFilter({ kind: event.target.value || undefined })}
          aria-label="Filter by kind"
        >
          <option value="">all kinds</option>
          {(facets.data?.kind ?? []).map((option) => (
            <option key={option.value} value={option.value}>
              {option.value} ({option.count})
            </option>
          ))}
        </Select>
        <Select
          value={search?.status ?? ""}
          onChange={(event) => setFilter({ status: event.target.value || undefined })}
          aria-label="Filter by status"
        >
          <option value="">any status</option>
          <option value="ok">ok</option>
          <option value="error">error</option>
        </Select>
        <div className="ml-auto flex items-center gap-1.5">
          <Button
            onClick={() => setSemanticOpen((value) => !value)}
            aria-pressed={semanticOpen}
            variant={semanticOpen ? "primary" : "outline"}
          >
            Semantic
          </Button>
          <span className="label">sort</span>
          <Select value={sort} onChange={(event) => setSort(event.target.value)} aria-label="Sort order" className="w-[150px]">
            <option value="-start_time">newest first</option>
            <option value="start_time">oldest first</option>
            <option value="-latency_ms">slowest first</option>
            <option value="-cost_usd">most expensive</option>
          </Select>
        </div>
      </div>

      {activeFilters.length ? (
        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          <span className="label">filters</span>
          {activeFilters.map((filter) => (
            <button
              key={filter.key}
              onClick={() => setFilter({ [filter.key]: undefined })}
              className="flex items-center gap-1 rounded-[4px] border border-[var(--color-line-strong)] bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[10.5px] text-[var(--color-ink-2)] hover:text-[var(--color-ink)]"
              title="Remove this filter"
            >
              {filter.label}
              <span className="text-[var(--color-ink-3)]">✕</span>
            </button>
          ))}
          <span className="ml-auto font-mono text-[10px] text-[var(--color-ink-3)]">
            {rows.length} rows{spans.data?.next_cursor ? "+" : ""} · {range.label}
          </span>
        </div>
      ) : null}

      {semanticOpen ? (
        <Panel className="mb-2">
          <PanelHeader
            title="Semantic search"
            subtitle="nearest spans by embedding similarity, not keyword match"
            actions={
              <Button
                variant="primary"
                disabled={!semanticQuery.trim() || semantic.isPending}
                onClick={() => semantic.mutate({ query: semanticQuery, limit: 10 })}
              >
                {semantic.isPending ? "Searching…" : "Search"}
              </Button>
            }
          />
          <div className="px-3 pb-3">
            <div className="mb-2 flex flex-wrap items-center gap-2 font-mono text-[10.5px] text-[var(--color-ink-3)]">
              {embeddings.data ? (
                <>
                  <Badge tone={embeddings.data.available ? "ok" : "warn"}>
                    {embeddings.data.available
                      ? `${embeddings.data.provider}/${embeddings.data.model}`
                      : "no embedding model"}
                  </Badge>
                  <span>{embeddings.data.indexed_spans} indexed</span>
                  <span>·</span>
                  <span>{embeddings.data.missing_spans} missing</span>
                  {embeddings.data.missing_spans > 0 && embeddings.data.available ? (
                    <Button
                      onClick={async () => {
                        await api.backfillSpans(50);
                        await embeddings.refetch();
                      }}
                    >
                      Index missing
                    </Button>
                  ) : null}
                </>
              ) : null}
            </div>
            <Input
              value={semanticQuery}
              onChange={(event) => setSemanticQuery(event.target.value)}
              placeholder="e.g. customer complaining about a double charge"
              onKeyDown={(event) => {
                if (event.key === "Enter" && semanticQuery.trim()) {
                  semantic.mutate({ query: semanticQuery, limit: 10 });
                }
              }}
              aria-label="Semantic query"
            />
            {semantic.isError ? (
              <div className="mt-2 rounded-[6px] border border-[color-mix(in_oklab,var(--color-warn)_35%,transparent)] bg-[color-mix(in_oklab,var(--color-warn)_8%,transparent)] p-2 text-[11.5px] leading-relaxed text-[var(--color-ink-2)]">
                <span className="font-mono text-[10px] uppercase tracking-wide text-[var(--color-warn)]">
                  semantic search unavailable
                </span>
                <div className="mt-1">{(semantic.error as Error).message}</div>
              </div>
            ) : null}
            {semantic.data ? (
              semantic.data.count ? (
                <ul className="mt-2 divide-y divide-[var(--color-line)]">
                  {semantic.data.items.map((hit) => (
                    <li key={hit.span_id} className="flex items-center gap-2 py-1.5">
                      <span className="w-[42px] shrink-0 font-mono text-[10.5px] text-[var(--color-ok)]">
                        {(hit.similarity * 100).toFixed(0)}%
                      </span>
                      <StatusDot status={hit.status} />
                      <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]">{hit.name}</span>
                      <span className="hidden text-[10.5px] text-[var(--color-ink-3)] sm:inline">{hit.model ?? "—"}</span>
                      <Button
                        variant="ghost"
                        onClick={() => navigate({ to: "/traces/$traceId" as never, params: { traceId: hit.trace_id } as never })}
                      >
                        trace
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="mt-2 text-[11.5px] text-[var(--color-ink-3)]">
                  No indexed spans yet — embed a span first (POST /v1/spans/&#123;id&#125;/embed).
                </div>
              )
            ) : null}
          </div>
        </Panel>
      ) : null}

      {spans.isError ? <ErrorState error={spans.error as Error} onRetry={() => spans.refetch()} /> : null}

      <Panel className="overflow-hidden">
        <div
          className="sticky top-0 z-10 grid items-center gap-2 border-b border-[var(--color-line)] bg-[var(--color-surface-2)] px-2 py-1.5 label"
          style={{ gridTemplateColumns: COLUMNS.map((c) => c.width).join(" ") }}
        >
          {COLUMNS.map((column) => (
            <div key={column.id} className={`truncate ${"align" in column ? "text-right" : "text-left"}`}>
              {column.label}
            </div>
          ))}
        </div>

        {spans.isLoading ? (
          <div className="p-2">
            {Array.from({ length: 12 }).map((_, index) => (
              <Skeleton key={index} className="mb-1 h-[26px] w-full" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            title="No spans match these filters"
            hint="Widen the time range, clear a filter, or send spans from an instrumented app — see Settings → Quickstart."
          />
        ) : (
          <div
            ref={scrollRef}
            className="max-h-[calc(100vh-280px)] overflow-auto"
            tabIndex={0}
            onKeyDown={(event) => {
              if (event.key === "j") {
                event.preventDefault();
                move(1);
              } else if (event.key === "k") {
                event.preventDefault();
                move(-1);
              } else if (event.key === "Enter" && selected) {
                const row = rows.find((item) => item.span_id === selected);
                if (row) onRowOpen(row);
              }
            }}
            aria-label="Span results"
          >
            <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
              {virtualizer.getVirtualItems().map((item) => {
                const span = rows[item.index];
                const isSelected = selected === span.span_id;
                return (
                  <div
                    key={item.key}
                    role="row"
                    tabIndex={0}
                    onClick={() => setSelected(span.span_id)}
                    onDoubleClick={() => onRowOpen(span)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") onRowOpen(span);
                    }}
                    className="absolute left-0 top-0 grid w-full cursor-pointer items-center gap-2 border-b border-[var(--color-line)] px-2 text-[11.5px] hover:bg-[var(--color-surface-2)]"
                    style={{
                      height: item.size,
                      transform: `translateY(${item.start}px)`,
                      gridTemplateColumns: COLUMNS.map((c) => c.width).join(" "),
                      boxShadow: isSelected ? "inset 2px 0 0 var(--color-signal)" : undefined,
                      background: isSelected ? "var(--color-signal-soft)" : undefined,
                    }}
                  >
                    <div className="flex min-w-0 items-center gap-1.5">
                      <StatusDot status={span.status} />
                      <span className="truncate font-mono" title={span.name}>
                        {span.name}
                      </span>
                    </div>
                    <div className="truncate text-[var(--color-ink-2)]">{truncate(span.model, 22)}</div>
                    <div>
                      <span className="rounded-[3px] px-1 py-[1px] font-mono text-[10px]" style={{ color: KIND_COLOR[span.kind], background: "var(--color-surface-2)" }}>
                        {span.kind}
                      </span>
                    </div>
                    <div className="num text-right text-[var(--color-ink-2)]">{ms(span.latency_ms)}</div>
                    <div className="num text-right text-[var(--color-ink-3)]">{num(span.input_tokens)}</div>
                    <div className="num text-right text-[var(--color-ink-3)]">{num(span.output_tokens)}</div>
                    <div className="num text-right">{usd(span.cost_usd)}</div>
                    <div className="num text-right text-[10.5px] text-[var(--color-ink-3)]" title={clock(span.start_time)}>
                      {ago(span.start_time)}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </Panel>

      {selected ? <SpanPeek spanId={selected} onClose={() => setSelected(null)} /> : null}
      <div className="mt-1.5 flex items-center gap-2 font-mono text-[10px] text-[var(--color-ink-3)]">
        <Badge tone="signal">j / k</Badge> move · <Badge tone="signal">enter</Badge> open trace
        <span className="ml-auto">{spans.data?.next_cursor ? "more results available" : "end of results"}</span>
      </div>
    </Screen>
  );
}

function SpanPeek({ spanId, onClose }: { spanId: string; onClose: () => void }) {
  const spans = useSpans({ limit: 1 });
  const row = spans.data?.items?.find((item) => item.span_id === spanId);
  return (
    <div className="fixed bottom-3 right-3 z-30 w-[320px]">
      <Panel className="p-2">
        <div className="flex items-center justify-between">
          <span className="label">selected span</span>
          <Button variant="ghost" onClick={onClose} aria-label="Dismiss">
            ✕
          </Button>
        </div>
        <div className="mt-1 font-mono text-[11.5px]">{row?.name ?? spanId}</div>
        <div className="mt-1 grid grid-cols-2 gap-1 text-[11px] text-[var(--color-ink-2)]">
          <span>latency</span>
          <span className="num text-right">{ms(row?.latency_ms)}</span>
          <span>cost</span>
          <span className="num text-right">{usd(row?.cost_usd ?? 0)}</span>
          <span>tokens</span>
          <span className="num text-right">
            {num(row?.input_tokens ?? 0)} / {num(row?.output_tokens ?? 0)}
          </span>
        </div>
      </Panel>
    </div>
  );
}
