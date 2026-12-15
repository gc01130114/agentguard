import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Database,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { api } from "../api";
import type { AuditRecord, AuditVerificationResult } from "../types";

interface AuditLedgerPanelProps {
  verification: AuditVerificationResult | null;
  verifying: boolean;
  onVerify: () => void;
}

export const AuditLedgerPanel: React.FC<AuditLedgerPanelProps> = ({
  verification,
  verifying,
  onVerify,
}) => {
  const [logs, setLogs] = useState<AuditRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [decision, setDecision] = useState<string>("");
  const [agentId, setAgentId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listAuditLogs({
        limit: 50,
        offset: 0,
        decision: decision || undefined,
        agent_id: agentId.trim() || undefined,
      });
      setLogs(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load audit logs");
    } finally {
      setLoading(false);
    }
  }, [decision, agentId]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const handleFlush = async () => {
    setLoading(true);
    try {
      await api.flushAuditLedger();
      await loadLogs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Flush failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Integrity Verifier Banner */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
              <Database className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                PostgreSQL SHA-256 Hash-Chained Audit Ledger
              </h2>
              <p className="text-xs text-slate-400">
                Append-only cryptographic chain verified in O(n) streaming pass
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleFlush}
              disabled={loading}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-700 disabled:opacity-50"
            >
              Flush Queue
            </button>
            <button
              type="button"
              onClick={onVerify}
              disabled={verifying}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
            >
              <ShieldCheck className="h-4 w-4" />
              {verifying ? "Running O(n) Verifier..." : "Verify Full Chain"}
            </button>
          </div>
        </div>

        {verification && (
          <div
            className={`mt-4 rounded-xl border p-4 ${
              verification.verified
                ? "border-emerald-500/30 bg-emerald-950/20"
                : "border-rose-500/40 bg-rose-950/30"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-semibold">
                {verification.verified ? (
                  <>
                    <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    <span className="text-emerald-300">
                      Cryptographic Integrity Verified — 0 Violations
                    </span>
                  </>
                ) : (
                  <>
                    <ShieldAlert className="h-4 w-4 text-rose-400" />
                    <span className="text-rose-300">
                      Tampering Detected ({verification.violation_count} violations, first at seq #
                      {verification.first_broken_seq_id})
                    </span>
                  </>
                )}
              </div>
              <div className="font-mono text-xs text-slate-300">
                {verification.total_rows.toLocaleString()} rows • {verification.elapsed_ms} ms (
                {verification.rows_per_second.toLocaleString()} rows/s)
              </div>
            </div>
            <div className="mt-2 break-all font-mono text-[11px] text-slate-400">
              Head (#{verification.head_seq_id}):{" "}
              <span className="text-cyan-300">{verification.head_hash}</span>
            </div>
            {verification.violations.length > 0 && (
              <div className="mt-3 space-y-1.5">
                {verification.violations.map((v, idx) => (
                  <div
                    key={`${v.seq_id}-${idx}`}
                    className="rounded border border-rose-500/30 bg-rose-950/50 px-3 py-1.5 font-mono text-[11px] text-rose-200"
                  >
                    seq #{v.seq_id} [{v.violation_type}]: {v.message}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Ledger Table */}
      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
          <span className="text-xs font-medium text-slate-300">
            Showing {logs.length} of {total.toLocaleString()} committed records
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={decision}
              onChange={(e) => setDecision(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="">All Decisions</option>
              <option value="ALLOW">ALLOW</option>
              <option value="DENY">DENY</option>
            </select>
            <input
              type="text"
              value={agentId}
              onChange={(e) => setAgentId(e.target.value)}
              placeholder="Filter agent_id..."
              className="w-40 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
            />
            <button
              type="button"
              onClick={() => void loadLogs()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Reload
            </button>
          </div>
        </div>

        {error && (
          <div className="border-b border-rose-500/30 bg-rose-950/30 px-4 py-2 text-xs text-rose-300">
            {error}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
              <tr>
                <th className="px-4 py-2.5">Seq</th>
                <th className="px-4 py-2.5">Decision</th>
                <th className="px-4 py-2.5">Agent</th>
                <th className="px-4 py-2.5">Action</th>
                <th className="px-4 py-2.5">Amount</th>
                <th className="px-4 py-2.5">Reason</th>
                <th className="px-4 py-2.5">Latency</th>
                <th className="px-4 py-2.5">SHA-256 Hash</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-mono">
              {logs.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-8 text-center font-sans text-slate-500">
                    No committed audit records found in PostgreSQL.
                  </td>
                </tr>
              ) : (
                logs.map((row) => (
                  <tr key={row.event_id} className="hover:bg-slate-800/25">
                    <td className="px-4 py-2.5 text-slate-300">#{row.seq_id}</td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                          row.decision === "ALLOW"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-rose-500/20 text-rose-300"
                        }`}
                      >
                        {row.decision}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-slate-100">{row.agent_id}</td>
                    <td className="px-4 py-2.5 text-cyan-300">{row.action}</td>
                    <td className="px-4 py-2.5 text-amber-300">
                      ${row.amount_usd.toFixed(2)}
                    </td>
                    <td className="px-4 py-2.5 font-sans text-slate-300">{row.reason}</td>
                    <td className="px-4 py-2.5 text-slate-400">
                      {row.latency_ms.toFixed(2)} ms
                    </td>
                    <td
                      className="px-4 py-2.5 text-slate-400"
                      title={row.curr_hash || ""}
                    >
                      {row.curr_hash ? `${row.curr_hash.slice(0, 14)}…` : "—"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
