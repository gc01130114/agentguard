import React from "react";
import {
  Activity,
  AlertOctagon,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  WifiOff,
} from "lucide-react";
import type { HealthStatus, KillSwitchState } from "../types";

interface CommandBarProps {
  socketConnected: boolean;
  health: HealthStatus | null;
  killSwitch: KillSwitchState | null;
  busyAction: string | null;
  onEmergencyStop: () => void;
  onResumeGlobal: () => void;
  onRunDemo: (scenario: "refund" | "rogue" | "both") => void;
  onResetBank: () => void;
  onRefresh: () => void;
}

function StatusPill({
  label,
  ok,
}: {
  label: string;
  ok: boolean | undefined;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-medium tracking-wide ${
        ok
          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
          : "border-rose-500/40 bg-rose-500/15 text-rose-300"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          ok ? "bg-emerald-400" : "bg-rose-400 animate-pulse"
        }`}
      />
      {label}
    </span>
  );
}

export const CommandBar: React.FC<CommandBarProps> = ({
  socketConnected,
  health,
  killSwitch,
  busyAction,
  onEmergencyStop,
  onResumeGlobal,
  onRunDemo,
  onResetBank,
  onRefresh,
}) => {
  const globalHalted = Boolean(killSwitch?.global_halted);
  const failClosed = Boolean(health?.fail_closed_blocking);

  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#070a10]/95 backdrop-blur-md">
      {globalHalted && (
        <div className="border-b border-rose-500/50 bg-rose-950/80 px-4 py-2 text-center text-xs font-semibold tracking-wide text-rose-100">
          <div className="mx-auto flex max-w-[1600px] items-center justify-center gap-2">
            <AlertOctagon className="h-4 w-4 text-rose-400 animate-pulse" />
            <span>
              GLOBAL EMERGENCY STOP ACTIVE — ALL AGENT FINANCIAL REQUESTS ARE FAIL-CLOSED BLOCKED
              {killSwitch?.global_reason ? ` (${killSwitch.global_reason})` : ""}
            </span>
          </div>
        </div>
      )}

      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <div
            className={`flex h-10 w-10 items-center justify-center rounded-xl border ${
              globalHalted || failClosed
                ? "border-rose-500/50 bg-rose-500/15 text-rose-400"
                : "border-cyan-500/40 bg-cyan-500/10 text-cyan-400"
            }`}
          >
            {globalHalted || failClosed ? (
              <ShieldAlert className="h-5 w-5" />
            ) : (
              <ShieldCheck className="h-5 w-5" />
            )}
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-bold tracking-tight text-slate-100 sm:text-lg">
                AgentGuard Control Tower
              </h1>
              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                v0.4
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
              <span
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium ${
                  socketConnected
                    ? "border-cyan-500/30 bg-cyan-500/10 text-cyan-300"
                    : "border-amber-500/40 bg-amber-500/10 text-amber-300"
                }`}
              >
                {socketConnected ? (
                  <Wifi className="h-3 w-3" />
                ) : (
                  <WifiOff className="h-3 w-3" />
                )}
                {socketConnected ? "Socket.IO Live" : "Reconnecting..."}
              </span>
              <StatusPill label="Redis" ok={health?.redis_connected} />
              <StatusPill label="Pub/Sub" ok={health?.pubsub_connected} />
              <StatusPill label="Policy" ok={health?.policy_engine_ready} />
              <StatusPill label="Lua Cap" ok={health?.spend_limiter_ready} />
              <StatusPill label="Audit DB" ok={health?.audit_ready} />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="hidden items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/80 p-1 xl:flex">
            <button
              type="button"
              onClick={() => onRunDemo("refund")}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-emerald-300 transition hover:bg-emerald-500/15 disabled:opacity-50"
              title="Run deterministic normal Refund Agent through live gateway"
            >
              <Play className="h-3.5 w-3.5" />
              {busyAction === "demo-refund" ? "Running..." : "Normal Agent"}
            </button>
            <button
              type="button"
              onClick={() => onRunDemo("rogue")}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-amber-300 transition hover:bg-amber-500/15 disabled:opacity-50"
              title="Simulate prompt-injected Rogue Agent attack vectors"
            >
              <Activity className="h-3.5 w-3.5" />
              {busyAction === "demo-rogue" ? "Simulating..." : "Rogue Attack"}
            </button>
            <button
              type="button"
              onClick={onResetBank}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-slate-300 transition hover:bg-slate-800 disabled:opacity-50"
              title="Reset downstream Mock Core Bank balances"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset Bank
            </button>
          </div>

          <button
            type="button"
            onClick={onRefresh}
            disabled={busyAction !== null}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 transition hover:border-slate-600 hover:bg-slate-800 disabled:opacity-50"
            title="Sync full telemetry snapshot"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busyAction === "refresh" ? "animate-spin" : ""}`} />
            Sync
          </button>

          {globalHalted ? (
            <button
              type="button"
              onClick={onResumeGlobal}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-2 rounded-lg border border-emerald-400/40 bg-emerald-600 px-4 py-2 text-xs font-bold uppercase tracking-wider text-white shadow-lg shadow-emerald-950/60 transition hover:bg-emerald-500 disabled:opacity-50"
            >
              <ShieldCheck className="h-4 w-4" />
              {busyAction === "global-resume" ? "Resuming..." : "Resume Fleet"}
            </button>
          ) : (
            <button
              type="button"
              onClick={onEmergencyStop}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-2 rounded-lg border border-rose-400/50 bg-rose-600 px-4 py-2 text-xs font-bold uppercase tracking-wider text-white shadow-lg shadow-rose-950/70 transition hover:bg-rose-500 disabled:opacity-50"
            >
              <AlertOctagon className="h-4 w-4" />
              {busyAction === "global-halt" ? "Halting..." : "Emergency Stop"}
            </button>
          )}
        </div>
      </div>
    </header>
  );
};
