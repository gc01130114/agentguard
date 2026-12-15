import React from "react";
import {
  CheckCircle2,
  DollarSign,
  Lock,
  ShieldAlert,
  ShieldCheck,
  Users,
  Zap,
} from "lucide-react";
import type {
  AuditRecord,
  AuditVerificationResult,
  KillSwitchState,
  SpendSnapshot,
} from "../types";

interface KpiStripProps {
  spend: SpendSnapshot | null;
  killSwitch: KillSwitchState | null;
  liveEvents: AuditRecord[];
  headSeqId: number;
  verification: AuditVerificationResult | null;
  verifying: boolean;
  onVerifyLedger: () => void;
}

export const KpiStrip: React.FC<KpiStripProps> = ({
  spend,
  killSwitch,
  liveEvents,
  headSeqId,
  verification,
  verifying,
  onVerifyLedger,
}) => {
  const fleetSpent = spend?.fleet_spent_usd ?? 0;
  const fleetCap = spend?.fleet_cap_usd ?? 10000;
  const fleetPct = fleetCap > 0 ? Math.min(100, (fleetSpent / fleetCap) * 100) : 0;

  const totalAgents = Object.keys(spend?.agents || {}).length;
  const haltedAgents = killSwitch?.halted_agents?.length ?? 0;

  const allowCount = liveEvents.filter((e) => e.decision === "ALLOW").length;
  const denyCount = liveEvents.filter((e) => e.decision !== "ALLOW").length;
  const latestLatency = liveEvents[0]?.latency_ms;

  const barColor =
    fleetPct >= 90
      ? "bg-rose-500"
      : fleetPct >= 70
      ? "bg-amber-400"
      : "bg-cyan-400";

  return (
    <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {/* 1. Fleet Rolling Spend */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Fleet Rolling Spend
          </span>
          <DollarSign className="h-4 w-4 text-cyan-400" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="font-mono text-2xl font-bold text-slate-100">
            ${fleetSpent.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </span>
          <span className="font-mono text-xs text-slate-400">
            / ${fleetCap.toLocaleString()} ({spend?.fleet_window_seconds ?? 60}s)
          </span>
        </div>
        <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`h-full rounded-full transition-all duration-300 ${barColor}`}
            style={{ width: `${fleetPct}%` }}
          />
        </div>
        <div className="mt-1.5 flex justify-between text-[11px] text-slate-400">
          <span>Redis Atomic Lua Cap</span>
          <span className="font-mono">{fleetPct.toFixed(1)}%</span>
        </div>
      </div>

      {/* 2. Live Decisions & Latency */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Live Stream Decisions
          </span>
          <Zap className="h-4 w-4 text-amber-400" />
        </div>
        <div className="mt-2 flex items-baseline gap-3">
          <span className="font-mono text-2xl font-bold text-emerald-400">
            {allowCount}
            <span className="ml-1 text-xs font-normal text-slate-400">ALLOW</span>
          </span>
          <span className="font-mono text-2xl font-bold text-rose-400">
            {denyCount}
            <span className="ml-1 text-xs font-normal text-slate-400">DENY</span>
          </span>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
          <span>Latest Gateway Latency</span>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-cyan-300">
            {latestLatency !== undefined ? `${latestLatency.toFixed(2)} ms` : "—"}
          </span>
        </div>
      </div>

      {/* 3. Agent Fleet Status */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
            Agent Fleet Governance
          </span>
          <Users className="h-4 w-4 text-indigo-400" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="font-mono text-2xl font-bold text-slate-100">
            {totalAgents}
          </span>
          <span className="text-xs text-slate-400">Registered Agents</span>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px]">
          <span className="text-slate-400">Kill Switch State</span>
          {killSwitch?.global_halted ? (
            <span className="inline-flex items-center gap-1 font-semibold text-rose-400">
              <ShieldAlert className="h-3.5 w-3.5" /> GLOBAL HALT
            </span>
          ) : haltedAgents > 0 ? (
            <span className="font-semibold text-amber-400">
              {haltedAgents} Revoked
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 font-semibold text-emerald-400">
              <CheckCircle2 className="h-3.5 w-3.5" /> All Active
            </span>
          )}
        </div>
      </div>

      {/* 4. SHA-256 Ledger Integrity */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
            SHA-256 Audit Ledger
          </span>
          <Lock className="h-4 w-4 text-emerald-400" />
        </div>
        <div className="mt-2 flex items-baseline justify-between gap-2">
          <div>
            <span className="font-mono text-2xl font-bold text-slate-100">
              #{headSeqId}
            </span>
            <span className="ml-1.5 text-xs text-slate-400">Chain Head</span>
          </div>
          <button
            type="button"
            onClick={onVerifyLedger}
            disabled={verifying}
            className="rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-semibold text-cyan-300 transition hover:bg-cyan-500/20 disabled:opacity-50"
          >
            {verifying ? "Verifying..." : "Verify O(n)"}
          </button>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px]">
          <span className="text-slate-400">Integrity Status</span>
          {verification === null ? (
            <span className="text-slate-500">Click Verify O(n)</span>
          ) : verification.verified ? (
            <span className="inline-flex items-center gap-1 font-semibold text-emerald-400">
              <ShieldCheck className="h-3.5 w-3.5" />
              Verified ({verification.total_rows} rows • {verification.elapsed_ms}ms)
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 font-semibold text-rose-400">
              <ShieldAlert className="h-3.5 w-3.5" />
              Broken at seq #{verification.first_broken_seq_id}
            </span>
          )}
        </div>
      </div>
    </section>
  );
};
