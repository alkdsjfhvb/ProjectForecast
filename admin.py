from datetime import datetime
import os
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from database import Holding, Transactions, User
from database import get_db

admin_router = APIRouter(prefix="/admin", tags=["admin"])

ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "change-me-admin-key")


def require_admin(
    x_admin_key: str | None = Header(default=None),
    x_admin_username: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Dev/Lovable bridge guard:
    - Always requires X-Admin-Key.
    - If X-Admin-Username is also sent, verifies that user exists and has is_admin=True.
    Replace with JWT/session auth before production.
    """
    if not x_admin_key or x_admin_key != ADMIN_API_KEY:
        raise HTTPException(status_code=403, detail="Forbidden")

    if x_admin_username:
        admin_user = db.query(User).filter(User.username == x_admin_username).first()
        if not admin_user or not admin_user.is_admin:
            raise HTTPException(status_code=403, detail="Admin privileges required")


# ---------- Pydantic Schemas (never expose password_hash) ----------

class AdminUserOut(BaseModel):
    id: int
    username: str
    Name: str
    email: str
    cash_balance: float
    is_admin: bool
    model_config = ConfigDict(from_attributes=True)


class AdminHoldingOut(BaseModel):
    id: int
    user_id: int
    username: str
    share_code: str
    amount: float


class AdminTransactionOut(BaseModel):
    id: int
    user_id: int
    username: str
    share_code: str
    amount: float
    purchase_price: float
    timestamp: datetime | None = None


class AdminStatsOut(BaseModel):
    total_users: int
    admin_users: int
    total_cash_balance: float
    active_holdings: int
    total_transactions: int


class CashAdjustmentIn(BaseModel):
    delta: float = Field(..., description="Positive to credit cash, negative to debit cash")
    reason: str = Field(min_length=3, max_length=120)


class AdminRoleUpdateIn(BaseModel):
    is_admin: bool


# ---------- Endpoints ----------

@admin_router.get("/stats", response_model=AdminStatsOut, dependencies=[Depends(require_admin)])
def get_admin_stats(db: Session = Depends(get_db)):
    users = db.query(User).all()
    active_holdings = db.query(Holding).filter(Holding.amount > 0).count()
    total_transactions = db.query(Transactions).count()

    return AdminStatsOut(
        total_users=len(users),
        admin_users=sum(1 for u in users if u.is_admin),
        total_cash_balance=round(sum(u.cash_balance or 0.0 for u in users), 2),
        active_holdings=active_holdings,
        total_transactions=total_transactions,
    )


@admin_router.get("/users", response_model=list[AdminUserOut], dependencies=[Depends(require_admin)])
def list_users(db: Session = Depends(get_db)):
    return db.query(User).order_by(User.id.asc()).all()


@admin_router.get("/holdings", response_model=list[AdminHoldingOut], dependencies=[Depends(require_admin)])
def list_holdings(db: Session = Depends(get_db)):
    rows = (
        db.query(Holding, User.username)
        .join(User, Holding.user_id == User.id)
        .order_by(Holding.id.desc())
        .all()
    )
    return [
        AdminHoldingOut(
            id=h.id,
            user_id=h.user_id,
            username=username,
            share_code=h.share_code,
            amount=h.amount,
        )
        for h, username in rows
    ]


@admin_router.get("/transactions", response_model=list[AdminTransactionOut], dependencies=[Depends(require_admin)])
def list_transactions(limit: int = 100, db: Session = Depends(get_db)):
    safe_limit = max(1, min(limit, 500))
    rows = (
        db.query(Transactions, User.username)
        .join(User, Transactions.user_id == User.id)
        .order_by(Transactions.id.desc())
        .limit(safe_limit)
        .all()
    )
    return [
        AdminTransactionOut(
            id=tx.id,
            user_id=tx.user_id,
            username=username,
            share_code=tx.share_code,
            amount=tx.amount,
            purchase_price=tx.purchase_price,
            timestamp=tx.timestamp,
        )
        for tx, username in rows
    ]


@admin_router.patch("/users/{user_id}/role", response_model=AdminUserOut, dependencies=[Depends(require_admin)])
def update_user_role(user_id: int, payload: AdminRoleUpdateIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.is_admin = payload.is_admin
    db.commit()
    db.refresh(user)
    return user


@admin_router.post("/users/{user_id}/adjust-cash", response_model=AdminUserOut, dependencies=[Depends(require_admin)])
def adjust_user_cash(user_id: int, payload: CashAdjustmentIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    new_balance = user.cash_balance + payload.delta
    if new_balance < 0:
        raise HTTPException(status_code=400, detail="Adjustment would result in negative cash balance")

    user.cash_balance = new_balance

    # Append-only audit entry in Transactions (keeps history intact)
    audit_tx = Transactions(
        user_id=user.id,
        share_code=f"CASH_ADJ:{payload.reason.strip().upper().replace(' ', '_')[:24]}",
        amount=0.0,
        purchase_price=payload.delta,
    )
    db.add(audit_tx)
    db.commit()
    db.refresh(user)
    return user