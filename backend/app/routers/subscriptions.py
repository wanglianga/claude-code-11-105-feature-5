"""增发认购办理：股东申请/缴款，办理员核实/分配/回收/退款/登记，只读看板。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    Person,
    RegistrationReceipt,
    SubscriptionAllocation,
    SubscriptionApplication,
    SubscriptionCollection,
    SubscriptionEligibility,
    SubscriptionHolding,
    SubscriptionPlan,
    SubscriptionRefund,
    SubscriptionRound,
)
from ..routers.deps import require_handler, require_shareholder, require_subscription_staff
from ..schemas import (
    AllocateIn,
    ApplicationCreateIn,
    OpenRoundIn,
    PayDeadlineIn,
    PaymentCreateIn,
    PlanOut,
    ReclaimIn,
    RefundActionIn,
    RegisterReceiptIn,
    RegistrationExpectedIn,
    RoundOut,
    VerifyCollectionIn,
    WithdrawIn,
)
from ..security import current_person
from .. import subscription_services as sub

router = APIRouter(prefix="/api/subscriptions", tags=["增发认购"])


def _plan_out(plan: SubscriptionPlan, db: Session) -> dict:
    out = PlanOut.model_validate(plan).model_dump()
    out["totals"] = sub.plan_totals(db, plan.id)
    return out


# ---------------------------------------------------------------- 只读视图
@router.get("/plans")
def list_plans(db: Session = Depends(get_db), _: Person = Depends(current_person)) -> list[dict]:
    plans = db.scalars(select(SubscriptionPlan).order_by(SubscriptionPlan.id)).all()
    return [_plan_out(p, db) for p in plans]


@router.get("/plans/{plan_id}")
def plan_detail(plan_id: int, db: Session = Depends(get_db),
                _: Person = Depends(current_person)) -> dict:
    plan = db.get(SubscriptionPlan, plan_id)
    if plan is None:
        from fastapi import HTTPException
        raise HTTPException(404, "增发方案不存在")
    rounds = db.scalars(
        select(SubscriptionRound).where(SubscriptionRound.plan_id == plan_id)
        .order_by(SubscriptionRound.round_no)
    ).all()
    return {
        "plan": _plan_out(plan, db),
        "rounds": [RoundOut.model_validate(r).model_dump() for r in rounds],
        "funds": sub.funds_overview(db, plan_id),
    }


@router.get("/plans/{plan_id}/roster")
def plan_roster(plan_id: int, db: Session = Depends(get_db),
                _: Person = Depends(current_person)) -> list[dict]:
    rows = db.scalars(
        select(SubscriptionEligibility).where(SubscriptionEligibility.plan_id == plan_id)
        .order_by(SubscriptionEligibility.id)
    ).all()
    return [
        {"person_id": r.person_id, "code": r.person.code, "name": r.person.name, "note": r.note}
        for r in rows
    ]


@router.get("/plans/{plan_id}/funds")
def plan_funds(plan_id: int, db: Session = Depends(get_db),
               _: Person = Depends(current_person)) -> dict:
    return sub.funds_overview(db, plan_id)


@router.get("/plans/{plan_id}/board")
def plan_board(plan_id: int, db: Session = Depends(get_db),
               _: Person = Depends(require_subscription_staff)) -> dict:
    """办理台/秘书/复核的全局看板：申请、配额、收款、退款、回执、持有全量留痕。"""
    persons = {p.id: p for p in db.scalars(select(Person)).all()}

    def who(pid: int) -> str:
        p = persons.get(pid)
        return f"{p.name}（{p.code}）" if p else str(pid)

    rounds = db.scalars(
        select(SubscriptionRound).where(SubscriptionRound.plan_id == plan_id)
        .order_by(SubscriptionRound.round_no)
    ).all()
    round_no = {r.id: r.round_no for r in rounds}
    applications = db.scalars(
        select(SubscriptionApplication).where(SubscriptionApplication.plan_id == plan_id)
        .order_by(SubscriptionApplication.id)
    ).all()
    allocations = db.scalars(
        select(SubscriptionAllocation).where(SubscriptionAllocation.plan_id == plan_id)
        .order_by(SubscriptionAllocation.id)
    ).all()
    collections = db.scalars(
        select(SubscriptionCollection).where(SubscriptionCollection.plan_id == plan_id)
        .order_by(SubscriptionCollection.id)
    ).all()
    refunds = db.scalars(
        select(SubscriptionRefund).where(SubscriptionRefund.plan_id == plan_id)
        .order_by(SubscriptionRefund.id)
    ).all()
    receipts = db.scalars(
        select(RegistrationReceipt).where(RegistrationReceipt.plan_id == plan_id)
        .order_by(RegistrationReceipt.id)
    ).all()
    holdings = db.scalars(
        select(SubscriptionHolding).where(SubscriptionHolding.plan_id == plan_id)
        .order_by(SubscriptionHolding.id)
    ).all()
    paid_map = {
        a.id: sub._verified_sum(db, allocation_id=a.id) for a in allocations
    }
    return {
        "rounds": [
            {
                **RoundOut.model_validate(r).model_dump(),
                "allocation_trace": json.loads(r.allocation_json) if r.allocation_json else None,
            }
            for r in rounds
        ],
        "applications": [
            {
                "id": a.id, "round_no": round_no.get(a.round_id), "shareholder": who(a.shareholder_id),
                "requested_shares": a.requested_shares, "declared_cap": a.declared_cap,
                "status": a.status.value, "created_at": a.created_at,
            }
            for a in applications
        ],
        "allocations": [
            {
                "id": al.id, "round_no": round_no.get(al.round_id),
                "shareholder": who(al.shareholder_id), "shares": al.shares,
                "amount_due": al.amount_due, "paid_verified": paid_map[al.id],
                "status": al.status.value, "created_at": al.created_at,
            }
            for al in allocations
        ],
        "collections": [
            {
                "id": c.id, "shareholder": who(c.shareholder_id), "purpose": c.purpose,
                "amount": c.amount, "status": c.status.value, "reference": c.reference,
                "application_id": c.application_id, "allocation_id": c.allocation_id,
                "note": c.note, "created_at": c.created_at,
            }
            for c in collections
        ],
        "refunds": [
            {
                "id": r.id, "shareholder": who(r.shareholder_id), "amount": r.amount,
                "reason": r.reason, "status": r.status.value, "reference": r.reference,
                "note": r.note, "created_at": r.created_at,
            }
            for r in refunds
        ],
        "receipts": [
            {
                "id": r.id, "allocation_id": r.allocation_id, "receipt_no": r.receipt_no,
                "shares": r.shares, "late": r.late, "note": r.note, "received_at": r.received_at,
            }
            for r in receipts
        ],
        "holdings": [
            {
                "id": h.id, "shareholder": who(h.person_id), "shares": h.shares,
                "allocation_id": h.allocation_id, "receipt_id": h.receipt_id,
                "registered_at": h.registered_at,
            }
            for h in holdings
        ],
    }


@router.get("/my")
def my_overview(db: Session = Depends(get_db),
                actor: Person = Depends(require_shareholder)) -> dict:
    return sub.shareholder_overview(db, actor)


# ---------------------------------------------------------------- 股东操作
@router.post("/applications", status_code=201)
def create_application(body: ApplicationCreateIn, db: Session = Depends(get_db),
                       actor: Person = Depends(require_shareholder)) -> dict:
    app = sub.submit_application(db, actor, body.plan_id, body.requested_shares, body.declared_cap)
    return {"id": app.id, "status": app.status.value, "round_id": app.round_id}


@router.post("/payments", status_code=201)
def create_payment(body: PaymentCreateIn, db: Session = Depends(get_db),
                   actor: Person = Depends(require_shareholder)) -> dict:
    entry = sub.pay_allocation(db, actor, body.allocation_id, body.amount)
    return {"id": entry.id, "status": entry.status.value, "reference": entry.reference}


# ---------------------------------------------------------------- 办理员操作
@router.post("/handler/verify-collection")
def handler_verify(body: VerifyCollectionIn, db: Session = Depends(get_db),
                   actor: Person = Depends(require_handler)) -> dict:
    entry = sub.verify_collection(db, actor, body.collection_id)
    return {"id": entry.id, "status": entry.status.value}


@router.post("/handler/allocate")
def handler_allocate(body: AllocateIn, db: Session = Depends(get_db),
                     actor: Person = Depends(require_handler)) -> dict:
    rnd = sub.run_allocation(db, actor, body.round_id)
    return {"round_id": rnd.id, "status": rnd.status.value,
            "allocation_trace": json.loads(rnd.allocation_json)}


@router.post("/handler/open-round", status_code=201)
def handler_open_round(body: OpenRoundIn, db: Session = Depends(get_db),
                       actor: Person = Depends(require_handler)) -> dict:
    rnd = sub.open_next_round(db, actor, body.plan_id)
    return RoundOut.model_validate(rnd).model_dump()


@router.post("/handler/reclaim")
def handler_reclaim(body: ReclaimIn, db: Session = Depends(get_db),
                    actor: Person = Depends(require_handler)) -> dict:
    overdue = sub.reclaim_overdue(db, actor, body.round_id)
    return {"reclaimed": [{"allocation_id": a.id, "shares": a.shares} for a in overdue]}


@router.post("/handler/pay-deadline")
def handler_pay_deadline(body: PayDeadlineIn, db: Session = Depends(get_db),
                         actor: Person = Depends(require_handler)) -> dict:
    rnd = sub.set_pay_deadline(db, actor, body.round_id, body.new_deadline)
    return {"round_id": rnd.id, "pay_deadline": rnd.pay_deadline}


@router.post("/handler/registration-expected")
def handler_registration_expected(body: RegistrationExpectedIn, db: Session = Depends(get_db),
                                  actor: Person = Depends(require_handler)) -> dict:
    plan = sub.set_registration_expected(db, actor, body.plan_id, body.new_expected)
    return {"plan_id": plan.id, "registration_expected_by": plan.registration_expected_by}


@router.post("/handler/withdraw")
def handler_withdraw(body: WithdrawIn, db: Session = Depends(get_db),
                     actor: Person = Depends(require_handler)) -> dict:
    plan = sub.withdraw_plan(db, actor, body.plan_id, body.reason)
    return {"plan_id": plan.id, "status": plan.status.value}


@router.post("/handler/refunds/issue")
def handler_refund_issue(body: RefundActionIn, db: Session = Depends(get_db),
                         actor: Person = Depends(require_handler)) -> dict:
    refund = sub.issue_refund(db, actor, body.refund_id)
    return {"id": refund.id, "status": refund.status.value, "reference": refund.reference}


@router.post("/handler/refunds/confirm-receipt")
def handler_refund_confirm(body: RefundActionIn, db: Session = Depends(get_db),
                           actor: Person = Depends(require_handler)) -> dict:
    refund = sub.confirm_refund_receipt(db, actor, body.refund_id)
    return {"id": refund.id, "status": refund.status.value}


@router.post("/handler/refunds/mark-lost")
def handler_refund_lost(body: RefundActionIn, db: Session = Depends(get_db),
                        actor: Person = Depends(require_handler)) -> dict:
    refund = sub.mark_refund_receipt_lost(db, actor, body.refund_id)
    return {"id": refund.id, "status": refund.status.value}


@router.post("/handler/register", status_code=201)
def handler_register(body: RegisterReceiptIn, db: Session = Depends(get_db),
                     actor: Person = Depends(require_handler)) -> dict:
    receipt = sub.record_registration(db, actor, body.allocation_id, body.receipt_no, body.note)
    return {
        "id": receipt.id, "receipt_no": receipt.receipt_no, "shares": receipt.shares,
        "late": receipt.late,
    }
