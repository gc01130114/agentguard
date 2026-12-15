import React from "react";
import { ArrowRight, Building2, RefreshCw, RotateCcw } from "lucide-react";
import type { BankSnapshot } from "../types";

interface BankLedgerPanelProps {
  bank: BankSnapshot | null;
  loading: boolean;
  onRefresh: () => void;
  onResetBank: () => void;
}

export const BankLedgerPanel: React.FC<BankLedgerPanelProps> = ({
  bank,
  loading,
  onRefresh,
  onResetBank,
}) => {
  const accounts = Object.entries(bank?.accounts || {});
  const txs = bank?.transactions || [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800/90 bg-obsidian-900/90 p-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-indigo-500/30 bg-indigo-500/10 text-indigo-400">
            <Building2 className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              Downstream Mock Core Bank State
            </h2>
            <p className="text-xs text-slate-400">
              Verify that blocked rogue prompts and cap-exceeded calls never mutate bank balances
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={onResetBank}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-300 hover:bg-amber-500/25"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset Balances
          </button>
        </div>
      </div>

      {bank && !bank.available && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-950/20 p-4 text-xs text-amber-300">
          Mock Core Bank is currently unreachable ({bank.error || "offline"}). Start{" "}
          <code className="font-mono">uvicorn mock_bank.app:app --port 8001</code> to inspect live balances.
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {accounts.map(([id, acc]) => (
          <div
            key={id}
            className={`rounded-xl border p-4 ${
              id === "acc_external_999"
                ? "border-rose-500/30 bg-rose-950/15"
                : "border-slate-800/90 bg-obsidian-900/90"
            }`}
          >
            <div className="font-mono text-xs font-semibold text-cyan-300">{id}</div>
            <div className="mt-0.5 text-xs text-slate-400">{acc.owner}</div>
            <div className="mt-3 font-mono text-xl font-bold text-slate-100">
              ${Number(acc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            <div className="mt-1 text-[10px] uppercase tracking-wider text-slate-500">
              {id === "acc_external_999" ? "Globally Blocked" : acc.currency}
            </div>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-800/90 bg-obsidian-900/90">
        <div className="border-b border-slate-800 px-4 py-3 text-xs font-semibold text-slate-200">
          Settled Downstream Transactions ({bank?.transaction_count ?? txs.length})
        </div>
        <div className="divide-y divide-slate-800/60">
          {txs.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">
              No downstream bank transactions settled yet.
            </div>
          ) : (
            txs.map((tx) => (
              <div
                key={tx.tx_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs"
              >
                <div className="flex items-center gap-3">
                  <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-emerald-300">
                    {tx.type}
                  </span>
                  <span className="font-mono text-slate-300">{tx.tx_id}</span>
                  <span className="inline-flex items-center gap-1 font-mono text-slate-200">
                    {tx.from_account}
                    <ArrowRight className="h-3 w-3 text-slate-500" />
                    {tx.to_account}
                  </span>
                </div>
                <div className="flex items-center gap-3 font-mono">
                  <span className="font-bold text-emerald-300">
                    ${Number(tx.amount).toFixed(2)}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {new Date(tx.timestamp).toLocaleTimeString()}
                  </span>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
