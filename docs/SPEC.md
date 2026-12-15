# AgentGuard — Technical Specification & Architecture

## 1. Project Overview
**AgentGuard** is a fail-closed, low-latency **Governance & Guardrail Gateway** for autonomous financial AI agents. It intercepts every agent tool/API call before it reaches downstream financial APIs (Mock Core Bank / Sandbox APIs) and enforces:
1. **Granular Permissions (RBAC + ABAC):** Which agent can invoke which financial action and under what parameter constraints.
2. **Distributed Real-Time Spend Caps:** Per-transaction, per-agent rolling window, and fleet-wide budgets using **Redis atomic Lua scripts** (zero race-condition overspend).
3. **Instant Kill Switch & Revocation:** Fleet-wide emergency stop + individual agent revocation over **Redis Pub/Sub + fail-closed Redis state check**.
4. **Tamper-Evident Audit Trail:** **SHA-256 hash-chained** append-only ledger in **PostgreSQL** with an `O(n)` integrity verifier that pinpoints any modified/deleted record.
5. **Live Operator Dashboard:** **React + Socket.IO** control tower for policy configuration, live agent telemetry, audit inspection, and one-click revocation.

---

## 2. Locked Tech Stack
- **Gateway & Backend:** Python 3.12+, FastAPI, Uvicorn, `httpx`, `python-socketio`, `redis[asyncio]`, `asyncpg` / `psycopg`
- **AI Agents:** LangGraph + LLM Tool Calling (Gemini / Groq / OpenAI compatible)
- **Mock Downstream Bank:** FastAPI (`mock_bank/`), plus optional Stripe Test Mode adapter
- **State, Spend Caps & Kill Switch:** Redis 7 (Lua scripts + Pub/Sub + key flags)
- **Audit & Policy Storage:** PostgreSQL 16
- **Operator Dashboard:** React (Vite + Tailwind CSS) + `socket.io-client`
- **Containerization & Testing:** Docker Compose, `pytest`, `asyncio` / `Locust` load benchmark

---

## 3. Repository Structure
```text
agentguard/
├── docs/
│   ├── SPEC.md                 # This specification (Single Source of Truth)
│   └── PROGRESS.md             # Phase-by-phase progress tracker
├── gateway/                    # Core Governance Proxy + Policy + Kill Switch + Audit Worker
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── kill_switch.py
│   │   ├── policy_engine.py
│   │   ├── spend_limiter.py
│   │   ├── audit_logger.py
│   │   └── socket_manager.py
│   ├── lua/
│   │   └── check_and_spend.lua
│   └── requirements.txt
├── mock_bank/                  # Simulated Core Banking API
│   ├── app.py
│   └── requirements.txt
├── agents/                     # LangGraph Financial Agents (Normal + Rogue/Prompt-Injected)
├── dashboard/                  # React + Tailwind + Socket.IO Operator Control Tower
├── tests/                      # Unit, concurrency race-condition, integrity & latency benchmarks
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

---

## 4. Core Architectural Decisions (Interview-Ready)
1. **Fail-Closed Guarantee:** If Redis or Policy Engine is unreachable, or kill switch state is unknown, the gateway **must deny** (`403` / `503`) all financial requests. Never fail open.
2. **Low-Latency Path (`<10 ms` target) vs Hash-Chained Postgres Writes:**
   - **Synchronous Hot Path:** Kill Switch check (in-memory subscriber cache backed by Redis) -> Policy evaluation -> Redis atomic Lua spend cap check -> Forward to downstream Bank API -> Push audit event to an async queue / Redis Stream -> Emit live Socket.IO event.
   - **Asynchronous Audit Worker:** Consumes ordered audit events, computes `curr_hash = SHA256(prev_hash | seq_id | timestamp | agent_id | action | amount | decision | reason)`, and inserts into PostgreSQL append-only `audit_logs` table. This prevents DB lock contention from slowing the gateway hot path.
3. **Dual Kill Switch (Speed + Reliability):**
   - **Redis Pub/Sub (`agentguard:killswitch`)** notifies all running gateway/agent instances immediately (`<200 ms`).
   - **Redis Key (`agentguard:halted:global`, `agentguard:halted:agent:{id}`)** acts as the durable source of truth checked on every request so a reconnect never misses a halt.

---

## 5. Phased Roadmap
- **Phase 0:** Repo structure, `SPEC.md`, `PROGRESS.md`, `docker-compose.yml`, Mock Core Bank API.
- **Phase 1:** FastAPI Governance Gateway + Dual Kill Switch (Redis Pub/Sub + Flag) + Fail-closed proxy to Mock Bank.
- **Phase 2:** Granular RBAC/ABAC Policy Engine + Redis Atomic Lua Spend Caps + 50-agent concurrency race-condition test.
- **Phase 3:** PostgreSQL SHA-256 Hash-Chained Audit Log + 100K integrity verifier + LangGraph Financial Agents (Normal & Rogue).
- **Phase 4:** React + Socket.IO Live Operator Dashboard (Policy config, live feed, one-click revocation, emergency stop).
- **Phase 5:** Load & latency benchmarks (`p50`/`p95`/`p99` at `500+ req/s`), Docker Compose full-stack verification, README & Resume polish.
