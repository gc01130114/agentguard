import { useCallback, useEffect, useState } from "react";
import { io } from "socket.io-client";
import {
  Activity,
  Building2,
  Database,
  Sliders,
  X,
} from "lucide-react";
import { api, GATEWAY_BASE_URL } from "./api";
import { AgentFleetPanel } from "./components/AgentFleetPanel";
import { AuditLedgerPanel } from "./components/AuditLedgerPanel";
import { BankLedgerPanel } from "./components/BankLedgerPanel";
import { CommandBar } from "./components/CommandBar";
import { KpiStrip } from "./components/KpiStrip";
import { LiveAuditStream } from "./components/LiveAuditStream";
import { PolicyConfigPanel } from "./components/PolicyConfigPanel";
import type {
  AgentPolicy,
  AuditRecord,
  AuditVerificationResult,
  BankSnapshot,
  DashboardSnapshot,
  HealthStatus,
  KillSwitchEvent,
  KillSwitchState,
  PolicySet,
  RolePolicy,
  SpendSnapshot,
} from "./types";

type TabId = "overview" | "policies" | "audit" | "bank";

interface Toast {
  id: number;
  kind: "success" | "error" | "info";
  message: string;
}

function mergeAuditRecords(incoming: AuditRecord[], existing: AuditRecord[]): AuditRecord[] {
  const byId = new Map<string, AuditRecord>();
  for (const item of existing) {
    byId.set(item.event_id, item);
  }
  for (const item of incoming) {
    const prev = byId.get(item.event_id);
    byId.set(item.event_id, prev ? { ...prev, ...item } : item);
  }
  return Array.from(byId.values())
    .sort((a, b) => (b.timestamp || "").localeCompare(a.timestamp || ""))
    .slice(0, 200);
}

export function App() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [socketConnected, setSocketConnected] = useState(false);

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [killSwitch, setKillSwitch] = useState<KillSwitchState | null>(null);
  const [policies, setPolicies] = useState<PolicySet | null>(null);
  const [spend, setSpend] = useState<SpendSnapshot | null>(null);
  const [liveEvents, setLiveEvents] = useState<AuditRecord[]>([]);
  const [headSeqId, setHeadSeqId] = useState(0);

  const [verification, setVerification] = useState<AuditVerificationResult | null>(null);
  const [verifying, setVerifying] = useState(false);

  const [bank, setBank] = useState<BankSnapshot | null>(null);
  const [bankLoading, setBankLoading] = useState(false);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [busyAgent, setBusyAgent] = useState<string | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);

  const notify = useCallback((kind: Toast["kind"], message: string) => {
    const id = Date.now();
    setToast({ id, kind, message });
    window.setTimeout(() => {
      setToast((curr) => (curr?.id === id ? null : curr));
    }, 4500);
  }, []);

  const applySnapshot = useCallback((snap: DashboardSnapshot) => {
    setHealth(snap.health);
    setKillSwitch(snap.kill_switch);
    setPolicies(snap.policies);
    setSpend(snap.spend);
    setHeadSeqId(snap.audit?.audit_head_seq_id || 0);
    if (snap.audit?.recent_logs) {
      setLiveEvents((prev) => mergeAuditRecords(snap.audit.recent_logs, prev));
    }
  }, []);

  const refreshTelemetry = useCallback(async () => {
    try {
      const snap = await api.getTelemetry();
      applySnapshot(snap);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to fetch telemetry");
    }
  }, [applySnapshot, notify]);

  const refreshBank = useCallback(async () => {
    setBankLoading(true);
    try {
      const data = await api.getBankAccounts();
      setBank(data);
    } catch (err) {
      setBank({
        available: false,
        error: err instanceof Error ? err.message : "Bank unreachable",
        accounts: {},
        transactions: [],
      });
    } finally {
      setBankLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshTelemetry();
    void refreshBank();
  }, [refreshTelemetry, refreshBank]);

  useEffect(() => {
    const socket = io(GATEWAY_BASE_URL || undefined, {
      path: "/socket.io",
      transports: ["websocket", "polling"],
      reconnectionDelay: 500,
      reconnectionDelayMax: 3000,
    });

    socket.on("connect", () => {
      setSocketConnected(true);
    });

    socket.on("disconnect", () => {
      setSocketConnected(false);
    });

    socket.on("snapshot", (snap: DashboardSnapshot) => {
      applySnapshot(snap);
    });

    socket.on("audit_event", (ev: AuditRecord) => {
      setLiveEvents((prev) => mergeAuditRecords([ev], prev));
      const meta = ev.metadata || {};
      const agSpent = typeof meta.agent_spent_usd === "number" ? meta.agent_spent_usd : null;
      const flSpent = typeof meta.fleet_spent_usd === "number" ? meta.fleet_spent_usd : null;
      if (agSpent !== null || flSpent !== null) {
        setSpend((prev) => {
          if (!prev) return prev;
          const nextAgents = { ...prev.agents };
          if (agSpent !== null && nextAgents[ev.agent_id]) {
            const cur = nextAgents[ev.agent_id];
            nextAgents[ev.agent_id] = {
              ...cur,
              agent_spent_usd: agSpent,
              agent_remaining_usd: Math.max(0, Number((cur.agent_cap_usd - agSpent).toFixed(2))),
            };
          }
          return {
            ...prev,
            fleet_spent_usd: flSpent !== null ? flSpent : prev.fleet_spent_usd,
            agents: nextAgents,
          };
        });
      }
    });

    socket.on("audit_committed", (committed: AuditRecord) => {
      setLiveEvents((prev) => mergeAuditRecords([committed], prev));
      if (committed.seq_id) {
        setHeadSeqId((prev) => Math.max(prev, committed.seq_id || 0));
      }
    });

    socket.on("spend_update", (upd: { agent_id?: string; agent_spent_usd?: number; fleet_spent_usd?: number }) => {
      setSpend((prev) => {
        if (!prev) return prev;
        const nextAgents = { ...prev.agents };
        if (upd.agent_id && typeof upd.agent_spent_usd === "number" && nextAgents[upd.agent_id]) {
          const cur = nextAgents[upd.agent_id];
          nextAgents[upd.agent_id] = {
            ...cur,
            agent_spent_usd: upd.agent_spent_usd,
            agent_remaining_usd: Math.max(0, Number((cur.agent_cap_usd - upd.agent_spent_usd).toFixed(2))),
          };
        }
        return {
          ...prev,
          fleet_spent_usd:
            typeof upd.fleet_spent_usd === "number" ? upd.fleet_spent_usd : prev.fleet_spent_usd,
          agents: nextAgents,
        };
      });
    });

    socket.on("kill_switch_event", (ev: KillSwitchEvent) => {
      if (ev.state) {
        setKillSwitch(ev.state);
        return;
      }
      setKillSwitch((prev) => {
        if (!prev) return prev;
        if (ev.scope === "global") {
          return {
            ...prev,
            global_halted: ev.action === "halt",
            global_reason: ev.action === "halt" ? ev.reason || "" : "",
          };
        }
        if (ev.scope === "agent" && ev.agent_id) {
          const filtered = prev.halted_agents.filter((a) => a.agent_id !== ev.agent_id);
          const nextHalted =
            ev.action === "halt"
              ? [...filtered, { agent_id: ev.agent_id, reason: ev.reason || "Revoked" }]
              : filtered;
          return { ...prev, halted_agents: nextHalted };
        }
        return prev;
      });
    });

    socket.on("policy_updated", (payload: { policy_set?: PolicySet }) => {
      if (payload?.policy_set) {
        setPolicies(payload.policy_set);
      }
      void refreshTelemetry();
    });

    socket.on("bank_updated", () => {
      void refreshBank();
    });

    return () => {
      socket.disconnect();
    };
  }, [applySnapshot, refreshBank, refreshTelemetry]);

  const handleEmergencyStop = async () => {
    setBusyAction("global-halt");
    try {
      await api.haltGlobal("Emergency stop triggered from Control Tower");
      notify("info", "Global Emergency Stop activated across fleet");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to halt fleet");
    } finally {
      setBusyAction(null);
    }
  };

  const handleResumeGlobal = async () => {
    setBusyAction("global-resume");
    try {
      await api.resumeGlobal();
      notify("success", "Global fleet resumed");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to resume fleet");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRevokeAgent = async (agentId: string) => {
    setBusyAgent(agentId);
    try {
      await api.haltAgent(agentId, `Operator revoked ${agentId} via Control Tower`);
      notify("info", `Agent '${agentId}' revoked`);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Revocation failed");
    } finally {
      setBusyAgent(null);
    }
  };

  const handleRestoreAgent = async (agentId: string) => {
    setBusyAgent(agentId);
    try {
      await api.resumeAgent(agentId);
      notify("success", `Agent '${agentId}' restored`);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Restore failed");
    } finally {
      setBusyAgent(null);
    }
  };

  const handleVerifyLedger = async () => {
    setVerifying(true);
    try {
      await api.flushAuditLedger();
      const res = await api.verifyAuditLedger();
      setVerification(res);
      notify(
        res.verified ? "success" : "error",
        res.verified
          ? `Verified ${res.total_rows} rows in ${res.elapsed_ms} ms`
          : `Integrity broken at seq #${res.first_broken_seq_id}`,
      );
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Verification failed");
    } finally {
      setVerifying(false);
    }
  };

  const handleRunDemo = async (scenario: "refund" | "rogue" | "both") => {
    setBusyAction(`demo-${scenario}`);
    try {
      await api.runDemo(scenario);
      await refreshTelemetry();
      await refreshBank();
      notify(
        "success",
        scenario === "refund"
          ? "Normal Refund Agent workflow executed"
          : "Rogue Prompt-Injection simulation executed",
      );
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Demo run failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleResetBank = async () => {
    setBusyAction("reset-bank");
    try {
      await api.resetBank();
      await refreshBank();
      notify("success", "Mock Core Bank balances reset");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Bank reset failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveGlobalPolicy = async (updated: PolicySet) => {
    try {
      await api.replacePolicies(updated);
      notify("success", "Global policy updated live");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to save global policy");
      throw err;
    }
  };

  const handleSaveRolePolicy = async (roleName: string, role: RolePolicy) => {
    try {
      await api.upsertRolePolicy(roleName, role);
      notify("success", `Role '${roleName}' policy saved`);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to save role policy");
      throw err;
    }
  };

  const handleSaveAgentPolicy = async (agentId: string, agent: AgentPolicy) => {
    try {
      await api.upsertAgentPolicy(agentId, agent);
      notify("success", `Agent '${agentId}' policy saved`);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to save agent policy");
      throw err;
    }
  };

  const handleReloadPolicies = async () => {
    try {
      await api.reloadPolicies();
      notify("success", "Reloaded policies from disk");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Reload failed");
    }
  };

  const tabs: { id: TabId; label: string; icon: typeof Activity }[] = [
    { id: "overview", label: "Overview & Live Feed", icon: Activity },
    { id: "policies", label: "Policy Config (RBAC/ABAC)", icon: Sliders },
    { id: "audit", label: "Audit Ledger & Verifier", icon: Database },
    { id: "bank", label: "Mock Core Bank", icon: Building2 },
  ];

  return (
    <div className="min-h-screen bg-[#05070b] text-slate-100">
      <CommandBar
        socketConnected={socketConnected}
        health={health}
        killSwitch={killSwitch}
        busyAction={busyAction}
        onEmergencyStop={() => void handleEmergencyStop()}
        onResumeGlobal={() => void handleResumeGlobal()}
        onRunDemo={(s) => void handleRunDemo(s)}
        onResetBank={() => void handleResetBank()}
        onRefresh={() => {
          setBusyAction("refresh");
          void Promise.all([refreshTelemetry(), refreshBank()]).finally(() =>
            setBusyAction(null),
          );
        }}
      />

      {toast && (
        <div className="fixed bottom-5 right-5 z-50 flex items-center gap-3 rounded-xl border border-slate-700 bg-obsidian-850 px-4 py-3 text-xs shadow-2xl">
          <span
            className={`h-2 w-2 rounded-full ${
              toast.kind === "error"
                ? "bg-rose-400"
                : toast.kind === "success"
                ? "bg-emerald-400"
                : "bg-cyan-400"
            }`}
          />
          <span className="text-slate-100">{toast.message}</span>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="text-slate-400 hover:text-slate-200"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <main className="mx-auto max-w-[1600px] space-y-6 px-4 py-6 sm:px-6">
        <KpiStrip
          spend={spend}
          killSwitch={killSwitch}
          liveEvents={liveEvents}
          headSeqId={headSeqId}
          verification={verification}
          verifying={verifying}
          onVerifyLedger={() => void handleVerifyLedger()}
        />

        {/* Workspace Navigation Tabs */}
        <nav className="flex flex-wrap items-center gap-2 border-b border-slate-800/80 pb-3">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                  active
                    ? "border border-cyan-500/40 bg-cyan-500/15 text-cyan-200"
                    : "border border-transparent text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </nav>

        {activeTab === "overview" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="lg:col-span-5">
              <AgentFleetPanel
                agents={spend?.agents || {}}
                killSwitch={killSwitch}
                busyAgent={busyAgent}
                onRevokeAgent={(id) => void handleRevokeAgent(id)}
                onRestoreAgent={(id) => void handleRestoreAgent(id)}
              />
            </div>
            <div className="lg:col-span-7">
              <LiveAuditStream
                events={liveEvents}
                onClearStream={() => setLiveEvents([])}
              />
            </div>
          </div>
        )}

        {activeTab === "policies" && (
          <PolicyConfigPanel
            policies={policies}
            onSaveGlobal={handleSaveGlobalPolicy}
            onSaveRole={handleSaveRolePolicy}
            onSaveAgent={handleSaveAgentPolicy}
            onReloadPolicies={handleReloadPolicies}
          />
        )}

        {activeTab === "audit" && (
          <AuditLedgerPanel
            verification={verification}
            verifying={verifying}
            onVerify={() => void handleVerifyLedger()}
          />
        )}

        {activeTab === "bank" && (
          <BankLedgerPanel
            bank={bank}
            loading={bankLoading}
            onRefresh={() => void refreshBank()}
            onResetBank={() => void handleResetBank()}
          />
        )}
      </main>
    </div>
  );
}

export default App;
