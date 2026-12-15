import React, { useEffect, useState } from "react";
import { Plus, RefreshCw, Save, Shield } from "lucide-react";
import type { AgentPolicy, PolicySet, RolePolicy } from "../types";

interface PolicyConfigPanelProps {
  policies: PolicySet | null;
  onSaveGlobal: (updated: PolicySet) => Promise<void>;
  onSaveRole: (roleName: string, role: RolePolicy) => Promise<void>;
  onSaveAgent: (agentId: string, agent: AgentPolicy) => Promise<void>;
  onReloadPolicies: () => Promise<void>;
}

const KNOWN_ACTIONS = [
  "accounts:read",
  "transactions:read",
  "refunds:create",
  "transfers:create",
  "bank:reset",
];

function splitList(val: string): string[] {
  return val
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function splitNullableList(val: string): string[] | null {
  const trimmed = val.trim();
  if (!trimmed) return null;
  return splitList(trimmed);
}

export const PolicyConfigPanel: React.FC<PolicyConfigPanelProps> = ({
  policies,
  onSaveGlobal,
  onSaveRole,
  onSaveAgent,
  onReloadPolicies,
}) => {
  const [fleetCap, setFleetCap] = useState("10000");
  const [fleetWindow, setFleetWindow] = useState("60");
  const [globalBlocked, setGlobalBlocked] = useState("");

  const roleNames = Object.keys(policies?.roles || {}).sort();
  const agentIds = Object.keys(policies?.agents || {}).sort();

  const [selectedRole, setSelectedRole] = useState<string>("");
  const [roleDraft, setRoleDraft] = useState<RolePolicy | null>(null);
  const [roleBlockedStr, setRoleBlockedStr] = useState("");
  const [roleSrcStr, setRoleSrcStr] = useState("");
  const [roleDstStr, setRoleDstStr] = useState("");

  const [selectedAgent, setSelectedAgent] = useState<string>("");
  const [agentDraft, setAgentDraft] = useState<AgentPolicy | null>(null);
  const [agentBlockedStr, setAgentBlockedStr] = useState("");
  const [agentDeniedStr, setAgentDeniedStr] = useState("");
  const [agentDstStr, setAgentDstStr] = useState("");

  const [newAgentId, setNewAgentId] = useState("");
  const [savingSection, setSavingSection] = useState<string | null>(null);

  useEffect(() => {
    if (!policies) return;
    setFleetCap(String(policies.fleet_rolling_cap_usd));
    setFleetWindow(String(policies.fleet_rolling_window_seconds));
    setGlobalBlocked((policies.global_blocked_accounts || []).join(", "));

    if (!selectedRole || !policies.roles[selectedRole]) {
      const firstRole = Object.keys(policies.roles).sort()[0] || "";
      setSelectedRole(firstRole);
    }
    if (!selectedAgent || !policies.agents[selectedAgent]) {
      const firstAgent = Object.keys(policies.agents).sort()[0] || "";
      setSelectedAgent(firstAgent);
    }
  }, [policies, selectedRole, selectedAgent]);

  useEffect(() => {
    if (!policies || !selectedRole) {
      setRoleDraft(null);
      return;
    }
    const r = policies.roles[selectedRole];
    if (!r) return;
    setRoleDraft({ ...r, allowed_actions: [...r.allowed_actions] });
    setRoleBlockedStr((r.blocked_accounts || []).join(", "));
    setRoleSrcStr((r.allowed_source_accounts || []).join(", "));
    setRoleDstStr((r.allowed_dest_accounts || []).join(", "));
  }, [policies, selectedRole]);

  useEffect(() => {
    if (!policies || !selectedAgent) {
      setAgentDraft(null);
      return;
    }
    const a = policies.agents[selectedAgent];
    if (!a) return;
    setAgentDraft({ ...a });
    setAgentBlockedStr((a.blocked_accounts || []).join(", "));
    setAgentDeniedStr((a.denied_actions || []).join(", "));
    setAgentDstStr((a.allowed_dest_accounts || []).join(", "));
  }, [policies, selectedAgent]);

  if (!policies) {
    return (
      <div className="rounded-xl border border-slate-800 bg-obsidian-900 p-8 text-center text-sm text-slate-400">
        Policy catalog unavailable. Check Gateway Policy Engine status.
      </div>
    );
  }

  const handleSaveGlobal = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingSection("global");
    try {
      await onSaveGlobal({
        ...policies,
        fleet_rolling_cap_usd: Math.max(0, Number(fleetCap) || 0),
        fleet_rolling_window_seconds: Math.max(1, Number(fleetWindow) || 60),
        global_blocked_accounts: splitList(globalBlocked),
      });
    } finally {
      setSavingSection(null);
    }
  };

  const handleSaveRole = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!roleDraft) return;
    setSavingSection("role");
    try {
      await onSaveRole(roleDraft.name, {
        ...roleDraft,
        blocked_accounts: splitList(roleBlockedStr),
        allowed_source_accounts: splitNullableList(roleSrcStr),
        allowed_dest_accounts: splitNullableList(roleDstStr),
      });
    } finally {
      setSavingSection(null);
    }
  };

  const handleSaveAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!agentDraft) return;
    setSavingSection("agent");
    try {
      await onSaveAgent(agentDraft.agent_id, {
        ...agentDraft,
        blocked_accounts: splitList(agentBlockedStr),
        denied_actions: splitList(agentDeniedStr),
        allowed_dest_accounts: splitNullableList(agentDstStr),
      });
    } finally {
      setSavingSection(null);
    }
  };

  const handleAddAgent = async () => {
    const cleanId = newAgentId.trim();
    if (!cleanId || roleNames.length === 0) return;
    setSavingSection("add-agent");
    try {
      const created: AgentPolicy = {
        agent_id: cleanId,
        role: roleNames[0],
        enabled: true,
        max_per_tx_usd: null,
        rolling_window_cap_usd: null,
        rolling_window_seconds: null,
        blocked_accounts: [],
        extra_allowed_actions: [],
        denied_actions: [],
        allowed_source_accounts: null,
        allowed_dest_accounts: null,
      };
      await onSaveAgent(cleanId, created);
      setSelectedAgent(cleanId);
      setNewAgentId("");
    } finally {
      setSavingSection(null);
    }
  };

  const toggleRoleAction = (action: string) => {
    if (!roleDraft) return;
    const exists = roleDraft.allowed_actions.includes(action);
    const next = exists
      ? roleDraft.allowed_actions.filter((a) => a !== action)
      : [...roleDraft.allowed_actions, action];
    setRoleDraft({ ...roleDraft, allowed_actions: next });
  };

  return (
    <div className="space-y-6">
      {/* Global Fleet Policy */}
      <form
        onSubmit={handleSaveGlobal}
        className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
          <div className="flex items-center gap-2">
            <Shield className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Global Fleet Caps & Blocked Accounts
              </h2>
              <p className="text-xs text-slate-400">
                Hot-reloaded into Redis Lua spend checks and Policy Engine immediately
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => onReloadPolicies()}
              disabled={savingSection !== null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Reload Disk Defaults
            </button>
            <button
              type="submit"
              disabled={savingSection !== null}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              {savingSection === "global" ? "Saving..." : "Save Global Policy"}
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label className="block text-xs font-medium text-slate-400">
              Fleet Rolling Cap (USD)
            </label>
            <input
              type="number"
              min={0}
              step="0.01"
              value={fleetCap}
              onChange={(e) => setFleetCap(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-400">
              Fleet Window (Seconds)
            </label>
            <input
              type="number"
              min={1}
              value={fleetWindow}
              onChange={(e) => setFleetWindow(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-400">
              Global Blocked Accounts (comma-separated)
            </label>
            <input
              type="text"
              value={globalBlocked}
              onChange={(e) => setGlobalBlocked(e.target.value)}
              placeholder="acc_external_999"
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>
        </div>
      </form>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Role Policy Editor */}
        <form
          onSubmit={handleSaveRole}
          className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-5"
        >
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                RBAC / ABAC Role Editor
              </h3>
              <p className="text-xs text-slate-400">
                Configure role permissions, tx limits, and account ACLs
              </p>
            </div>
            <select
              value={selectedRole}
              onChange={(e) => setSelectedRole(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-cyan-300 focus:border-cyan-500 focus:outline-none"
            >
              {roleNames.map((rn) => (
                <option key={rn} value={rn}>
                  {rn}
                </option>
              ))}
            </select>
          </div>

          {roleDraft && (
            <div className="mt-4 space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-400">
                  Allowed Actions
                </label>
                <div className="mt-2 flex flex-wrap gap-2">
                  {KNOWN_ACTIONS.map((act) => {
                    const checked = roleDraft.allowed_actions.includes(act);
                    return (
                      <button
                        key={act}
                        type="button"
                        onClick={() => toggleRoleAction(act)}
                        className={`rounded-md border px-2.5 py-1 font-mono text-[11px] transition ${
                          checked
                            ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                            : "border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {checked ? "✓ " : "+ "}
                        {act}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Max / Tx ($)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={roleDraft.max_per_tx_usd}
                    onChange={(e) =>
                      setRoleDraft({
                        ...roleDraft,
                        max_per_tx_usd: Math.max(0, Number(e.target.value) || 0),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Window Cap ($)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={roleDraft.rolling_window_cap_usd}
                    onChange={(e) =>
                      setRoleDraft({
                        ...roleDraft,
                        rolling_window_cap_usd: Math.max(0, Number(e.target.value) || 0),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Window (s)
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={roleDraft.rolling_window_seconds}
                    onChange={(e) =>
                      setRoleDraft({
                        ...roleDraft,
                        rolling_window_seconds: Math.max(1, Number(e.target.value) || 60),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-400">
                  Blocked Accounts
                </label>
                <input
                  type="text"
                  value={roleBlockedStr}
                  onChange={(e) => setRoleBlockedStr(e.target.value)}
                  placeholder="acc_treasury, acc_external_999"
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Allowed Source Accounts (blank = any)
                  </label>
                  <input
                    type="text"
                    value={roleSrcStr}
                    onChange={(e) => setRoleSrcStr(e.target.value)}
                    placeholder="Any"
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Allowed Dest Accounts (blank = any)
                  </label>
                  <input
                    type="text"
                    value={roleDstStr}
                    onChange={(e) => setRoleDstStr(e.target.value)}
                    placeholder="acc_cust_101, acc_cust_102"
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
              </div>

              <div className="flex justify-end pt-1">
                <button
                  type="submit"
                  disabled={savingSection !== null}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingSection === "role" ? "Saving..." : `Save Role (${roleDraft.name})`}
                </button>
              </div>
            </div>
          )}
        </form>

        {/* Agent Policy Binding Editor */}
        <form
          onSubmit={handleSaveAgent}
          className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Agent Policy Binding & Overrides
              </h3>
              <p className="text-xs text-slate-400">
                Bind agents to roles or register new autonomous identities
              </p>
            </div>
            <select
              value={selectedAgent}
              onChange={(e) => setSelectedAgent(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-cyan-300 focus:border-cyan-500 focus:outline-none"
            >
              {agentIds.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </select>
          </div>

          {agentDraft && (
            <div className="mt-4 space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Assigned Role
                  </label>
                  <select
                    value={agentDraft.role}
                    onChange={(e) =>
                      setAgentDraft({ ...agentDraft, role: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                  >
                    {roleNames.map((rn) => (
                      <option key={rn} value={rn}>
                        {rn}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex items-end">
                  <label className="flex w-full cursor-pointer items-center justify-between rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs">
                    <span className="text-slate-300">Agent Enabled</span>
                    <input
                      type="checkbox"
                      checked={agentDraft.enabled}
                      onChange={(e) =>
                        setAgentDraft({ ...agentDraft, enabled: e.target.checked })
                      }
                      className="h-4 w-4 accent-emerald-500"
                    />
                  </label>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Override Max/Tx ($) (blank = role)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={agentDraft.max_per_tx_usd ?? ""}
                    placeholder="Inherit role"
                    onChange={(e) =>
                      setAgentDraft({
                        ...agentDraft,
                        max_per_tx_usd:
                          e.target.value === "" ? null : Math.max(0, Number(e.target.value)),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Override Window Cap ($) (blank = role)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={agentDraft.rolling_window_cap_usd ?? ""}
                    placeholder="Inherit role"
                    onChange={(e) =>
                      setAgentDraft({
                        ...agentDraft,
                        rolling_window_cap_usd:
                          e.target.value === "" ? null : Math.max(0, Number(e.target.value)),
                      })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-400">
                  Extra Denied Actions (comma-separated)
                </label>
                <input
                  type="text"
                  value={agentDeniedStr}
                  onChange={(e) => setAgentDeniedStr(e.target.value)}
                  placeholder="transfers:create"
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Extra Blocked Accounts
                  </label>
                  <input
                    type="text"
                    value={agentBlockedStr}
                    onChange={(e) => setAgentBlockedStr(e.target.value)}
                    placeholder="acc_external_999"
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400">
                    Override Allowed Dest Accounts
                  </label>
                  <input
                    type="text"
                    value={agentDstStr}
                    onChange={(e) => setAgentDstStr(e.target.value)}
                    placeholder="Inherit role"
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-3">
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={newAgentId}
                    onChange={(e) => setNewAgentId(e.target.value)}
                    placeholder="new-agent-id"
                    className="w-36 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                  />
                  <button
                    type="button"
                    onClick={handleAddAgent}
                    disabled={!newAgentId.trim() || savingSection !== null}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add
                  </button>
                </div>

                <button
                  type="submit"
                  disabled={savingSection !== null}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  {savingSection === "agent"
                    ? "Saving..."
                    : `Save Agent (${agentDraft.agent_id})`}
                </button>
              </div>
            </div>
          )}
        </form>
      </div>
    </div>
  );
};
