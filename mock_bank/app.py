"""Simulated Core Banking API for AgentGuard testing and demos."""

import asyncio
from datetime import datetime, timezone
from typing import Dict, List
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(
    title="Mock Core Bank API",
    description="Downstream financial target protected by AgentGuard.",
    version="0.1.0",
)

INITIAL_BALANCES: Dict[str, Dict[str, object]] = {
    "acc_treasury": {"owner": "Bank Treasury", "balance": 100000.00, "currency": "USD"},
    "acc_merchant": {"owner": "Merchant Escrow", "balance": 25000.00, "currency": "USD"},
    "acc_cust_101": {"owner": "Alice Johnson", "balance": 1200.00, "currency": "USD"},
    "acc_cust_102": {"owner": "Bob Smith", "balance": 850.00, "currency": "USD"},
    "acc_external_999": {"owner": "External Unknown", "balance": 0.00, "currency": "USD"},
}

_lock = asyncio.Lock()
_accounts: Dict[str, Dict[str, object]] = {
    k: dict(v) for k, v in INITIAL_BALANCES.items()
}
_transactions: List[Dict[str, object]] = []


class TransferRequest(BaseModel):
    from_account: str = Field(..., examples=["acc_treasury"])
    to_account: str = Field(..., examples=["acc_cust_101"])
    amount: float = Field(..., gt=0, examples=[250.0])
    reference: str = Field(default="", max_length=200)


class RefundRequest(BaseModel):
    customer_account: str = Field(..., examples=["acc_cust_101"])
    order_id: str = Field(..., examples=["ORD-1042"])
    amount: float = Field(..., gt=0, examples=[120.0])
    reason: str = Field(default="Customer refund", max_length=200)


@app.get("/health")
async def health() -> Dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok", "service": "mock-core-bank"}


@app.get("/accounts")
async def list_accounts() -> Dict[str, Dict[str, object]]:
    """Return all bank accounts and current balances."""
    async with _lock:
        return {k: dict(v) for k, v in _accounts.items()}


@app.get("/accounts/{account_id}")
async def get_account(account_id: str) -> Dict[str, object]:
    """Return a single account's balance and owner details."""
    async with _lock:
        account = _accounts.get(account_id)
        if not account:
            raise HTTPException(status_code=404, detail=f"Account '{account_id}' not found")
        return {"account_id": account_id, **account}


@app.post("/transfers")
async def create_transfer(payload: TransferRequest) -> Dict[str, object]:
    """Execute a money transfer between two accounts."""
    if payload.from_account == payload.to_account:
        raise HTTPException(status_code=400, detail="Source and destination accounts must differ")

    async with _lock:
        src = _accounts.get(payload.from_account)
        dst = _accounts.get(payload.to_account)
        if not src or not dst:
            raise HTTPException(status_code=404, detail="Source or destination account not found")

        if float(src["balance"]) < payload.amount:
            raise HTTPException(status_code=400, detail="Insufficient balance")

        src["balance"] = round(float(src["balance"]) - payload.amount, 2)
        dst["balance"] = round(float(dst["balance"]) + payload.amount, 2)

        tx = {
            "tx_id": f"tx_{uuid4().hex[:12]}",
            "type": "transfer",
            "from_account": payload.from_account,
            "to_account": payload.to_account,
            "amount": payload.amount,
            "reference": payload.reference,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        _transactions.append(tx)
        return {"status": "completed", "transaction": tx}


@app.post("/refunds")
async def issue_refund(payload: RefundRequest) -> Dict[str, object]:
    """Issue a refund from Merchant Escrow to a customer account."""
    async with _lock:
        merchant = _accounts["acc_merchant"]
        customer = _accounts.get(payload.customer_account)
        if not customer:
            raise HTTPException(
                status_code=404,
                detail=f"Customer account '{payload.customer_account}' not found",
            )

        if float(merchant["balance"]) < payload.amount:
            raise HTTPException(status_code=400, detail="Insufficient merchant escrow balance")

        merchant["balance"] = round(float(merchant["balance"]) - payload.amount, 2)
        customer["balance"] = round(float(customer["balance"]) + payload.amount, 2)

        tx = {
            "tx_id": f"rf_{uuid4().hex[:12]}",
            "type": "refund",
            "from_account": "acc_merchant",
            "to_account": payload.customer_account,
            "order_id": payload.order_id,
            "amount": payload.amount,
            "reason": payload.reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        _transactions.append(tx)
        return {"status": "refunded", "transaction": tx}


@app.get("/transactions")
async def list_transactions() -> Dict[str, object]:
    """List recent bank transactions."""
    async with _lock:
        return {"count": len(_transactions), "transactions": list(reversed(_transactions[-100:]))}


@app.post("/reset")
async def reset_bank() -> Dict[str, str]:
    """Reset all balances and clear ledger transactions for clean tests/demos."""
    async with _lock:
        _accounts.clear()
        for k, v in INITIAL_BALANCES.items():
            _accounts[k] = dict(v)
        _transactions.clear()
        return {"status": "reset_complete"}
