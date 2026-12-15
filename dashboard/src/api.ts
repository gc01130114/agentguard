import type {
  AgentPolicy,
  AuditRecord,
  AuditVerificationResult,
  BankSnapshot,
  DashboardSnapshot,
  PolicySet,
  RolePolicy,
} from "./types";

const RAW_BASE = (import.meta.env.VITE_GATEWAY_URL as string | undefined) || "";
export const GATEWAY_BASE_URL = RAW_BASE.replace(/\/+$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${GATEWAY_BASE_URL}${path}`;
  const resp = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });

  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      detail =
        typeof body?.detail === "string"
          ? body.detail
          : body?.detail?.message || JSON.stringify(body?.detail || body);
    } catch {
      // keep default HTTP status message
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  getTelemetry: () => requestJson<DashboardSnapshot>("/admin/telemetry"),

  haltGlobal: (reason = "Emergency stop triggered from Control Tower", actor = "operator") =>
    requestJson<{ status: string; event: unknown }>("/admin/kill-switch/global/halt", {
      method: "POST",
      body: JSON.stringify({ reason, actor }),
    }),

  resumeGlobal: (actor = "operator") =>
    requestJson<{ status: string; event: unknown }>("/admin/kill-switch/global/resume", {
      method: "POST",
      body: JSON.stringify({ actor }),
    }),

  haltAgent: (agentId: string, reason = "Operator one-click revocation", actor = "operator") =>
    requestJson<{ status: string; event: unknown }>(
      `/admin/kill-switch/agents/${encodeURIComponent(agentId)}/halt`,
      {
        method: "POST",
        body: JSON.stringify({ reason, actor }),
      },
    ),

  resumeAgent: (agentId: string, actor = "operator") =>
    requestJson<{ status: string; event: unknown }>(
      `/admin/kill-switch/agents/${encodeURIComponent(agentId)}/resume`,
      {
        method: "POST",
        body: JSON.stringify({ actor }),
      },
    ),

  replacePolicies: (policySet: PolicySet) =>
    requestJson<{ status: string; policy_set: PolicySet }>("/admin/policies", {
      method: "PUT",
      body: JSON.stringify(policySet),
    }),

  upsertRolePolicy: (roleName: string, role: RolePolicy) =>
    requestJson<{ status: string; role: RolePolicy }>(
      `/admin/policies/roles/${encodeURIComponent(roleName)}`,
      {
        method: "PUT",
        body: JSON.stringify(role),
      },
    ),

  upsertAgentPolicy: (agentId: string, agent: AgentPolicy) =>
    requestJson<{ status: string; agent: AgentPolicy }>(
      `/admin/policies/agents/${encodeURIComponent(agentId)}`,
      {
        method: "PUT",
        body: JSON.stringify(agent),
      },
    ),

  reloadPolicies: () =>
    requestJson<{ status: string; version: string; agent_count: number }>(
      "/admin/policies/reload",
      { method: "POST" },
    ),

  listAuditLogs: (params: {
    limit?: number;
    offset?: number;
    agent_id?: string;
    decision?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params.limit) qs.set("limit", String(params.limit));
    if (params.offset !== undefined) qs.set("offset", String(params.offset));
    if (params.agent_id) qs.set("agent_id", params.agent_id);
    if (params.decision) qs.set("decision", params.decision);
    return requestJson<{ total: number; limit: number; offset: number; items: AuditRecord[] }>(
      `/admin/audit/logs?${qs.toString()}`,
    );
  },

  verifyAuditLedger: () => requestJson<AuditVerificationResult>("/admin/audit/verify"),

  flushAuditLedger: () =>
    requestJson<{ status: string; audit_head_seq_id: number }>("/admin/audit/flush", {
      method: "POST",
    }),

  getBankAccounts: () => requestJson<BankSnapshot>("/admin/bank/accounts"),

  resetBank: () => requestJson<{ status: string }>("/admin/bank/reset", { method: "POST" }),

  runDemo: (scenario: "refund" | "rogue" | "both") =>
    requestJson<Record<string, unknown>>("/admin/demo/run", {
      method: "POST",
      body: JSON.stringify({ scenario, use_live_llm: false }),
    }),
};
