import React from "react";
import { Ban, CheckCircle2, RotateCcw, ShieldOff } from "lucide-react";
import type { AgentSpendInfo, KillSwitchState } from "../types";

interface AgentFleetPanelProps {
  agents: Record<string, AgentSpendInfo>;
  killSwitch: KillSwitchState | null;
  busyAgent: string | null;
  onRevokeAgent: (agentId: string) => void;
  onRestoreAgent: (agentId: string) => void;
}

export const AgentFleetPanel: React.FC<AgentFleetPanelProps> = ({
  agents,
  killSwitch,
  busyAgent,
  onRevokeAgent,
  onRestoreAgent,
}) => {
  const haltedMap = new Map(
    (killSwitch?.halted_agents || []).map((a) => [a.agent_id, a.reason]),
  );
  const agentList = Object.values(agents).sort((a, b) =>
    a.agent_id.localeCompare(b.agent_id),
  );

  return (
    <div className="flex flex-col rounded-xl border border-slate-800/90 bg-obsidian-900/90 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-800/80 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            Agent Fleet & One-Click Revocation
          </h2>
          <p className="text-xs text-slate-400">
            Real-time Redis rolling spend caps and instant Pub/Sub kill switches
          </p>
        </div>
        <span className="rounded-md border border-slate-700 bg-slate-800/70 px-2 py-0.5 font-mono text-[11px] text-slate-300">
          {agentList.length} agents
        </span>
      </div>

      <div className="divide-y divide-slate-800/70">
        {agentList.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">
            No agents loaded from policy engine yet.
          </div>
        ) : (
          agentList.map((ag) => {
            const haltReason = haltedMap.get(ag.agent_id);
            const isHalted = haltReason !== undefined;
            const isGlobal = Boolean(killSwitch?.global_halted);
            const pct =
              ag.agent_cap_usd > 0
                ? Math.min(100, (ag.agent_spent_usd / ag.agent_cap_usd) * 100)
                : 0;
            const isBusy = busyAgent === ag.agent_id;

            return (
              <div
                key={ag.agent_id}
                className={`p-4 transition ${
                  isHalted ? "bg-rose-950/20" : "hover:bg-slate-800/25"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-semibold text-slate-100">
                        {ag.agent_id}
                      </span>
                      <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 font-mono text-[10px] text-indigo-300">
                        {ag.role}
                      </span>
                      {!ag.enabled && (
                        <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                          DISABLED
                        </span>
                      )}
                      {isHalted ? (
                        <span className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                          <ShieldOff className="h-3 w-3" /> REVOKED
                        </span>
                      ) : isGlobal ? (
                        <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                          GLOBAL HALT
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                          <CheckCircle2 className="h-3 w-3" /> ACTIVE
                        </span>
                      )}
                    </div>
                    {isHalted && haltReason && (
                      <p className="mt-1 text-[11px] text-rose-300/90">
                        Reason: {haltReason}
                      </p>
                    )}
                  </div>

                  <div>
                    {isHalted ? (
                      <button
                        type="button"
                        onClick={() => onRestoreAgent(ag.agent_id)}
                        disabled={isBusy}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/25 disabled:opacity-50"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        {isBusy ? "Restoring..." : "Restore"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onRevokeAgent(ag.agent_id)}
                        disabled={isBusy}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/25 disabled:opacity-50"
                      >
                        <Ban className="h-3.5 w-3.5" />
                        {isBusy ? "Revoking..." : "Revoke"}
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-3">
                  <div className="mb-1 flex items-center justify-between text-[11px]">
                    <span className="text-slate-400">
                      Rolling Spend ({ag.agent_window_seconds}s) • Max/Tx{" "}
                      <span className="font-mono text-slate-300">
                        ${ag.max_per_tx_usd.toLocaleString()}
                      </span>
                    </span>
                    <span className="font-mono text-slate-200">
                      ${ag.agent_spent_usd.toFixed(2)} / ${ag.agent_cap_usd.toFixed(2)}
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        pct >= 90
                          ? "bg-rose-500"
                          : pct >= 70
                          ? "bg-amber-400"
                          : "bg-emerald-400"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
