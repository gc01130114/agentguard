export interface HaltedAgent {
  agent_id: string;
  reason: string;
}

export interface KillSwitchState {
  redis_connected: boolean;
  pubsub_connected: boolean;
  global_halted: boolean;
  global_reason: string;
  halted_agents: HaltedAgent[];
}

export interface KillSwitchEvent {
  scope: "global" | "agent";
  action: "halt" | "resume";
  agent_id?: string;
  reason: string;
  actor: string;
  timestamp: string;
  state?: KillSwitchState;
}

export interface HealthStatus extends KillSwitchState {
  status: "ok" | "degraded";
  service: string;
  fail_closed_blocking: boolean;
  policy_engine_ready: boolean;
  policy_error?: string | null;
  spend_limiter_ready: boolean;
  spend_limiter_error?: string | null;
  audit_enabled: boolean;
  audit_ready: boolean;
  audit_table?: string;
  audit_queue_depth: number;
  audit_head_seq_id: number;
  audit_written_count: number;
  audit_dropped_count: number;
  audit_error?: string | null;
  connected_clients?: number;
  detail?: string;
}

export interface RolePolicy {
  name: string;
  description: string;
  allowed_actions: string[];
  max_per_tx_usd: number;
  rolling_window_cap_usd: number;
  rolling_window_seconds: number;
  blocked_accounts: string[];
  allowed_source_accounts: string[] | null;
  allowed_dest_accounts: string[] | null;
}

export interface AgentPolicy {
  agent_id: string;
  role: string;
  enabled: boolean;
  max_per_tx_usd: number | null;
  rolling_window_cap_usd: number | null;
  rolling_window_seconds: number | null;
  blocked_accounts: string[];
  extra_allowed_actions: string[];
  denied_actions: string[];
  allowed_source_accounts: string[] | null;
  allowed_dest_accounts: string[] | null;
}

export interface PolicySet {
  version: string;
  fleet_rolling_cap_usd: number;
  fleet_rolling_window_seconds: number;
  global_blocked_accounts: string[];
  roles: Record<string, RolePolicy>;
  agents: Record<string, AgentPolicy>;
}

export interface AgentSpendInfo {
  agent_id: string;
  role: string;
  enabled: boolean;
  agent_spent_usd: number;
  agent_cap_usd: number;
  agent_remaining_usd: number;
  agent_window_seconds: number;
  max_per_tx_usd: number;
}

export interface SpendSnapshot {
  available: boolean;
  error?: string;
  fleet_spent_usd: number;
  fleet_cap_usd: number;
  fleet_remaining_usd?: number;
  fleet_window_seconds: number;
  agents: Record<string, AgentSpendInfo>;
}

export interface AuditRecord {
  seq_id?: number;
  event_id: string;
  timestamp: string;
  agent_id: string;
  role: string;
  action: string;
  method: string;
  path: string;
  amount_cents: number;
  amount_usd: number;
  decision: "ALLOW" | "DENY" | "ERROR" | string;
  reason: string;
  http_status: number;
  latency_ms: number;
  source_account?: string | null;
  dest_account?: string | null;
  metadata: Record<string, unknown>;
  prev_hash?: string;
  curr_hash?: string;
}

export interface AuditViolation {
  seq_id: number;
  violation_type: string;
  message: string;
  expected_prev_hash?: string | null;
  actual_prev_hash?: string | null;
  expected_curr_hash?: string | null;
  actual_curr_hash?: string | null;
}

export interface AuditVerificationResult {
  verified: boolean;
  total_rows: number;
  head_seq_id: number;
  head_hash: string;
  elapsed_ms: number;
  rows_per_second: number;
  first_broken_seq_id: number | null;
  violation_count: number;
  violations: AuditViolation[];
}

export interface DashboardSnapshot {
  timestamp: string;
  connected_clients: number;
  health: HealthStatus;
  kill_switch: KillSwitchState;
  policies: PolicySet | null;
  spend: SpendSnapshot;
  audit: {
    audit_enabled: boolean;
    audit_ready: boolean;
    audit_queue_depth: number;
    audit_head_seq_id: number;
    audit_written_count: number;
    audit_dropped_count: number;
    audit_error?: string | null;
    total: number;
    recent_logs: AuditRecord[];
  };
}

export interface BankAccount {
  owner: string;
  balance: number;
  currency: string;
}

export interface BankTransaction {
  tx_id: string;
  type: "transfer" | "refund" | string;
  from_account: string;
  to_account: string;
  amount: number;
  order_id?: string;
  reference?: string;
  reason?: string;
  timestamp: string;
}

export interface BankSnapshot {
  available: boolean;
  error?: string;
  accounts: Record<string, BankAccount>;
  transactions: BankTransaction[];
  transaction_count?: number;
}
