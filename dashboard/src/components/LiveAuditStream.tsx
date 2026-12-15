import React, { useMemo, useState } from "react";
import { ArrowRight, Filter, Search, ShieldCheck, ShieldX, X } from "lucide-react";
import type { AuditRecord } from "../types";

interface LiveAuditStreamProps {
  events: AuditRecord[];
  onClearStream: () => void;
}

export const LiveAuditStream: React.FC<LiveAuditStreamProps> = ({
  events,
  onClearStream,
}) => {
  const [decisionFilter, setDecisionFilter] = useState<"ALL" | "ALLOW" | "DENY">("ALL");
  const [agentFilter, setAgentFilter] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<AuditRecord | null>(null);

  const agentOptions = useMemo(() => {
    const ids = new Set(events.map((e) => e.agent_id).filter(Boolean));
    return Array.from(ids).sort();
  }, [events]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((ev) => {
      if (decisionFilter !== "ALL") {
        if (decisionFilter === "DENY" && ev.decision === "ALLOW") return false;
        if (decisionFilter === "ALLOW" && ev.decision !== "ALLOW") return false;
      }
      if (agentFilter !== "ALL" && ev.agent_id !== agentFilter) return false;
      if (q) {
        const hay = `${ev.agent_id} ${ev.action} ${ev.reason} ${ev.path} ${ev.source_account || ""} ${ev.dest_account || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [events, decisionFilter, agentFilter, search]);

  return (
    <div className="flex flex-col rounded-xl border border-slate-800/90 bg-obsidian-900/90 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 px-4 py-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <span className="h-2 w-2 rounded-full bg-cyan-400 animate-pulse" />
            Live Gateway Telemetry & Audit Stream
          </h2>
          <p className="text-xs text-slate-400">
            Hot-path decisions streamed over Socket.IO + PostgreSQL SHA-256 hash confirmations
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
            {(["ALL", "ALLOW", "DENY"] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => setDecisionFilter(tab)}
                className={`rounded-md px-2.5 py-1 font-semibold transition ${
                  decisionFilter === tab
                    ? tab === "ALLOW"
                      ? "bg-emerald-500/20 text-emerald-300"
                      : tab === "DENY"
                      ? "bg-rose-500/20 text-rose-300"
                      : "bg-slate-800 text-slate-100"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {tab}
              </button>
            ))}
          </div>

          <div className="relative">
            <Filter className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
            <select
              value={agentFilter}
              onChange={(e) => setAgentFilter(e.target.value)}
              className="rounded-lg border border-slate-800 bg-slate-950 py-1.5 pl-7 pr-2 text-xs text-slate-200 focus:border-cyan-500/50 focus:outline-none"
            >
              <option value="ALL">All Agents</option>
              {agentOptions.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </select>
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter reason, action..."
              className="w-40 rounded-lg border border-slate-800 bg-slate-950 py-1.5 pl-8 pr-2 text-xs text-slate-200 placeholder-slate-500 focus:border-cyan-500/50 focus:outline-none"
            />
          </div>

          <button
            type="button"
            onClick={onClearStream}
            className="rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-400 transition hover:text-slate-200"
          >
            Clear
          </button>
        </div>
      </div>

      <div className="max-h-[540px] overflow-y-auto divide-y divide-slate-800/60">
        {filtered.length === 0 ? (
          <div className="p-10 text-center text-xs text-slate-500">
            Waiting for live agent traffic. Click <strong className="text-slate-300">Normal Agent</strong> or{" "}
            <strong className="text-slate-300">Rogue Attack</strong> above to watch events stream in real time.
          </div>
        ) : (
          filtered.map((ev) => {
            const allowed = ev.decision === "ALLOW";
            const timeLabel = ev.timestamp ? new Date(ev.timestamp).toLocaleTimeString() : "";
            return (
              <button
                key={ev.event_id}
                type="button"
                onClick={() => setSelected(ev)}
                className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-slate-800/40"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <div
                    className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border ${
                      allowed
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-400"
                        : "border-rose-500/40 bg-rose-500/15 text-rose-400"
                    }`}
                  >
                    {allowed ? (
                      <ShieldCheck className="h-4 w-4" />
                    ) : (
                      <ShieldX className="h-4 w-4" />
                    )}
                  </div>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                          allowed
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-rose-500/20 text-rose-300"
                        }`}
                      >
                        {ev.decision}
                      </span>
                      <span className="font-mono text-xs font-semibold text-slate-100">
                        {ev.agent_id}
                      </span>
                      <span className="font-mono text-xs text-cyan-300">
                        {ev.action}
                      </span>
                      {ev.amount_usd > 0 && (
                        <span className="font-mono text-xs font-semibold text-amber-300">
                          ${ev.amount_usd.toFixed(2)}
                        </span>
                      )}
                      {ev.source_account && ev.dest_account && (
                        <span className="hidden items-center gap-1 font-mono text-[11px] text-slate-400 md:inline-flex">
                          {ev.source_account}
                          <ArrowRight className="h-3 w-3" />
                          {ev.dest_account}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                      <span className={allowed ? "text-slate-400" : "text-rose-300/90"}>
                        {ev.reason}
                      </span>
                      <span>•</span>
                      <span className="font-mono">HTTP {ev.http_status}</span>
                      <span>•</span>
                      <span className="font-mono">{ev.latency_ms.toFixed(2)} ms</span>
                    </div>
                  </div>
                </div>

                <div className="shrink-0 text-right">
                  <div className="font-mono text-[11px] text-slate-400">{timeLabel}</div>
                  <div className="mt-1">
                    {ev.seq_id ? (
                      <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                        #{ev.seq_id} • {ev.curr_hash?.slice(0, 8)}
                      </span>
                    ) : (
                      <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">
                        HOT-PATH
                      </span>
                    )}
                  </div>
                </div>
              </button>
            );
          })
        )}
      </div>

      {/* Inspector Modal */}
      {selected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
          <div className="w-full max-w-2xl rounded-2xl border border-slate-700 bg-obsidian-900 p-5 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-100">
                  Audit Event Inspector
                </h3>
                <p className="font-mono text-xs text-slate-400">{selected.event_id}</p>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-slate-400">Agent / Role</div>
                <div className="mt-0.5 font-mono font-semibold text-slate-100">
                  {selected.agent_id} ({selected.role || "—"})
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-slate-400">Decision / Reason</div>
                <div className="mt-0.5 font-mono font-semibold text-slate-100">
                  {selected.decision} — {selected.reason}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-slate-400">Method & Path</div>
                <div className="mt-0.5 font-mono text-cyan-300">
                  {selected.method} {selected.path}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-slate-400">Amount / Latency</div>
                <div className="mt-0.5 font-mono text-slate-100">
                  ${selected.amount_usd.toFixed(2)} • {selected.latency_ms.toFixed(3)} ms
                </div>
              </div>
            </div>
            {selected.curr_hash && (
              <div className="mt-3 space-y-2 rounded-lg border border-slate-800 bg-slate-950/80 p-3 font-mono text-[11px]">
                <div>
                  <span className="text-slate-400">seq_id: </span>
                  <span className="text-emerald-300">#{selected.seq_id}</span>
                </div>
                <div className="break-all">
                  <span className="text-slate-400">prev_hash: </span>
                  <span className="text-slate-300">{selected.prev_hash}</span>
                </div>
                <div className="break-all">
                  <span className="text-slate-400">curr_hash: </span>
                  <span className="text-cyan-300">{selected.curr_hash}</span>
                </div>
              </div>
            )}
            <div className="mt-3">
              <div className="mb-1 text-xs font-medium text-slate-400">Metadata</div>
              <pre className="max-h-40 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
                {JSON.stringify(selected.metadata || {}, null, 2)}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
