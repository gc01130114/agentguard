# AgentGuard — Progress Tracker

> **How to use this file:** Every time you start a **new chat** for the next phase, ask the assistant to read `docs/SPEC.md` and `docs/PROGRESS.md` first so zero context is lost.

## Current Status
- **Active Phase:** Phase 0 Complete -> Ready for **Phase 1**
- **Last Updated:** 2026-12-15

---

## Phase Checklist

### [x] Phase 0: Project Setup & Mock Core Bank
- [x] Created repository folder structure (`docs/`, `gateway/`, `mock_bank/`, `agents/`, `dashboard/`, `tests/`)
- [x] Locked architecture & resume targets in `docs/SPEC.md`
- [x] Added `docker-compose.yml` (Redis 7 + PostgreSQL 16)
- [x] Added `.env.example`, `.gitignore`, and `README.md`
- [x] Implemented Mock Core Bank FastAPI service (`mock_bank/app.py`)
- [ ] **User Local Prerequisite (before Phase 1):** Install Docker Desktop (for Redis + PostgreSQL) and create Python `.venv`

### [ ] Phase 1: Governance Gateway + Redis Pub/Sub Kill Switch
- [ ] Build `gateway/app/main.py` reverse proxy forwarding to Mock Bank
- [ ] Implement Redis Pub/Sub + fail-closed state flag Kill Switch (Global & Per-Agent)
- [ ] Verify `<200 ms` fleet halt and fail-closed behavior when Redis is down

### [ ] Phase 2: Policy Engine + Redis Atomic Lua Spend Caps
- [ ] Implement RBAC/ABAC permission evaluation (allowed actions, max per-tx limit, blocked accounts)
- [ ] Write `gateway/lua/check_and_spend.lua` for atomic per-tx, rolling window, and fleet-wide caps
- [ ] Run concurrency test (50+ concurrent agents, 0 overspend)

### [ ] Phase 3: SHA-256 Audit Ledger + LangGraph Agents
- [ ] Create PostgreSQL `audit_logs` schema + async hash-chain writer
- [ ] Build integrity verification script/endpoint and benchmark across 100K+ rows
- [ ] Build LangGraph Financial Agents (Refund Agent + Prompt-Injected Rogue Agent)

### [ ] Phase 4: React + Socket.IO Operator Dashboard
- [ ] Add `python-socketio` real-time emitter in Gateway
- [ ] Build React + Tailwind + `socket.io-client` Control Tower UI
- [ ] Wire Policy Config, Live Audit Stream, One-Click Revoke & Global Emergency Stop

### [ ] Phase 5: Benchmarking, Dockerization & Resume Sync
- [ ] Full `docker-compose.yml` for Gateway, Mock Bank, Redis, Postgres, Dashboard
- [ ] Run `500+ req/s` latency benchmark (`p50`/`p95`/`p99`)
- [ ] Update `README.md` and sync final measured numbers with Resume

---

## Prompt to Copy-Paste in Your Next Chat
```text
Read docs/SPEC.md and docs/PROGRESS.md in my workspace.
I have completed the Phase 0 setup prerequisites. Let's start Phase 1: Governance Gateway + Redis Pub/Sub Kill Switch.
```
