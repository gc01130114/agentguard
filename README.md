# AgentGuard — Governance Layer for Autonomous Financial Agents

A fail-closed, low-latency safety and governance gateway that sits between autonomous AI agents (LangGraph) and downstream financial APIs.

## Architecture Docs
- [Technical Specification](docs/SPEC.md)
- [Build Progress Tracker](docs/PROGRESS.md)

## Quick Start (Phase 0)

1. Copy environment variables:
   ```powershell
   copy .env.example .env
   ```
2. Start Redis & PostgreSQL:
   ```powershell
   docker compose up -d
   ```
3. Run Mock Core Bank API:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r mock_bank/requirements.txt
   uvicorn mock_bank.app:app --port 8001 --reload
   ```
4. Open Swagger docs at `http://localhost:8001/docs`.
