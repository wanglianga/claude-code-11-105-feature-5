"""会议基础数据：名册、议案、回避、出席、份额视图、计票。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    Attendance,
    CredentialStatus,
    Delegation,
    DelegationStatus,
    Person,
    PersonRole,
    Proposal,
    RecusalChangeLog,
    RecusalEntry,
    RegisterEntry,
    TallyVersion,
    VoteLedger,
)
from ..routers.deps import require_secretary, require_secretary_or_auditor
from ..schemas import (
    AttendanceApproveIn,
    AvailableShareOut,
    DeadlineAdjustIn,
    ProposalOut,
    RecusalOut,
    RecusalRemoveIn,
    RecusalUpsertIn,
    RegisterOut,
    SealIn,
    TallySnapshot,
    TallyVersionOut,
)
from ..security import current_person
from ..services import (
    attending_set,
    confirmed_delegations,
    ensure_seal_if_due,
    latest_snapshot,
    lock_proposal,
    recusal_map,
    remove_recusal,
    snapshot_tally,
    upsert_recusal,
)

router = APIRouter(tags=["会议数据"])


def _get_person(db: Session, code: str) -> Person:
    person = db.scalar(select(Person).where(Person.code == code))
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"身份 {code} 不存在")
    return person


@router.get("/api/register", response_model=list[RegisterOut])
def list_register(db: Session = Depends(get_db), _: Person = Depends(current_person)) -> list[RegisterOut]:
    rows = db.scalars(select(RegisterEntry).order_by(RegisterEntry.person_id)).all()
    return [
        RegisterOut(
            person=row.person,
            share_class=row.share_class,
            shares=row.shares,
        )
        for row in rows
    ]


@router.get("/api/persons", response_model=list[dict])
def list_persons(db: Session = Depends(get_db), _: Person = Depends(current_person)) -> list[dict]:
    return [
        {"id": p.id, "code": p.code, "name": p.name, "role": p.role.value}
        for p in db.scalars(select(Person).order_by(Person.id)).all()
    ]


@router.get("/api/proposals", response_model=list[ProposalOut])
def list_proposals(db: Session = Depends(get_db), _: Person = Depends(current_person)) -> list[ProposalOut]:
    proposals = db.scalars(select(Proposal).order_by(Proposal.id)).all()
    for proposal in proposals:
        ensure_seal_if_due(db, proposal)
    db.commit()
    return proposals


@router.get("/api/proposals/{proposal_id}/recusals", response_model=list[RecusalOut])
def list_recusals(proposal_id: int, db: Session = Depends(get_db),
                  _: Person = Depends(current_person)) -> list[RecusalOut]:
    rows = db.scalars(
        select(RecusalEntry).where(RecusalEntry.proposal_id == proposal_id)
        .order_by(RecusalEntry.version)
    ).all()
    out = []
    for r in rows:
        out.append(
            RecusalOut(
                id=r.id, person_id=r.person_id, person_code=r.person.code,
                person_name=r.person.name, shares=r.shares, reason=r.reason,
                version=r.version, effective_at=r.effective_at,
            )
        )
    return out


@router.get("/api/proposals/{proposal_id}/recusal-logs")
def recusal_logs(proposal_id: int, db: Session = Depends(get_db),
                 _: Person = Depends(require_secretary_or_auditor)) -> list[dict]:
    rows = db.scalars(
        select(RecusalChangeLog).where(RecusalChangeLog.proposal_id == proposal_id)
        .order_by(RecusalChangeLog.id)
    ).all()
    return [
        {
            "id": r.id, "old_version": r.old_version, "new_version": r.new_version,
            "change": json.loads(r.change_json), "changed_by": r.changed_by,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/api/proposals/{proposal_id}/attendance")
def list_attendance(proposal_id: int, db: Session = Depends(get_db),
                    _: Person = Depends(current_person)) -> list[dict]:
    ids = attending_set(db, proposal_id)
    persons = db.scalars(select(Person).where(Person.id.in_(ids))).all() if ids else []
    return [{"person_id": p.id, "code": p.code, "name": p.name, "role": p.role.value} for p in persons]


@router.post("/api/secretary/recusals/upsert", response_model=RecusalOut)
def secretary_upsert_recusal(
    body: RecusalUpsertIn,
    db: Session = Depends(get_db),
    actor: Person = Depends(require_secretary),
) -> RecusalOut:
    proposal = lock_proposal(db, body.proposal_id)
    target = _get_person(db, body.person_code)
    entry = upsert_recusal(db, actor, proposal, target, body.shares, body.reason)
    return RecusalOut(
        id=entry.id, person_id=target.id, person_code=target.code, person_name=target.name,
        shares=entry.shares, reason=entry.reason, version=entry.version,
        effective_at=entry.effective_at,
    )


@router.post("/api/secretary/recusals/remove")
def secretary_remove_recusal(
    body: RecusalRemoveIn,
    db: Session = Depends(get_db),
    actor: Person = Depends(require_secretary),
) -> dict:
    proposal = lock_proposal(db, body.proposal_id)
    target = _get_person(db, body.person_code)
    remove_recusal(db, actor, proposal, target)
    return {"ok": True}


@router.post("/api/secretary/attendance")
def secretary_approve_attendance(
    body: AttendanceApproveIn,
    db: Session = Depends(get_db),
    actor: Person = Depends(require_secretary),
) -> dict:
    proposal = lock_proposal(db, body.proposal_id)
    persons = [_get_person(db, code) for code in body.person_codes]
    from ..services import approve_attendance

    approve_attendance(db, actor, proposal, persons)
    return {"ok": True, "approved": body.person_codes}


@router.get("/api/proposals/{proposal_id}/share-view", response_model=AvailableShareOut)
def share_view(proposal_id: int, person_code: str,
               db: Session = Depends(get_db), actor: Person = Depends(current_person)) -> AvailableShareOut:
    """查看某股东在某议案下的份额视图；普通身份只能查自己，秘书/复核可查任意人。"""
    target = _get_person(db, person_code)
    if actor.role == PersonRole.shareholder and actor.id != target.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "个人仅见自己的委托和票")
    if actor.role == PersonRole.proxy and actor.id != target.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "代理人不能查看股东的完整份额视图")

    proposal = db.get(Proposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "议案不存在")
    register = db.scalar(select(RegisterEntry).where(RegisterEntry.person_id == target.id))
    register_shares = register.shares if register else 0
    recused = recusal_map(db, proposal_id).get(target.id, 0)
    attending = target.id in attending_set(db, proposal_id)
    delegations = confirmed_delegations(db, proposal_id, target.id)
    delegated = sum(d.shares for d in delegations)

    ledger_rows = db.scalars(
        select(VoteLedger).where(
            VoteLedger.proposal_id == proposal_id,
            VoteLedger.shareholder_id == target.id,
        )
    ).all()
    used_by_voter = {r.voter_id: r.used_shares for r in ledger_rows}
    self_used = used_by_voter.get(target.id, 0)

    proxy_breakdown = []
    proxy_used_breakdown = []
    for d in delegations:
        proxy_breakdown.append(
            {"proxy_id": d.proxy_id, "proxy_code": d.proxy.code, "proxy_name": d.proxy.name,
             "delegated_shares": d.shares,
             "used_shares": used_by_voter.get(d.proxy_id, 0),
             "available": d.shares - used_by_voter.get(d.proxy_id, 0)}
        )
        proxy_used_breakdown.append(
            {"proxy_code": d.proxy.code, "used_shares": used_by_voter.get(d.proxy_id, 0)}
        )

    effective = max(0, register_shares - recused) if attending else 0
    self_available = max(0, effective - delegated - self_used)
    return AvailableShareOut(
        proposal_id=proposal_id,
        shareholder_id=target.id,
        register_shares=register_shares,
        recused_shares=recused,
        attending=attending,
        delegated_confirmed=delegated,
        self_available=self_available,
        proxy_available_breakdown=proxy_breakdown,
        self_used=self_used,
        proxy_used_breakdown=proxy_used_breakdown,
    )


@router.get("/api/proposals/{proposal_id}/tally", response_model=TallySnapshot)
def get_tally(proposal_id: int, db: Session = Depends(get_db),
              _: Person = Depends(current_person)) -> TallySnapshot:
    proposal = db.get(Proposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "议案不存在")
    ensure_seal_if_due(db, proposal)
    snap = latest_snapshot(db, proposal)
    db.commit()
    if snap is None:
        # 尚无任何变化时即时生成一版只读快照（不落库也可，这里落库保持版本连续）
        snap = snapshot_tally(db, proposal, trigger="initial_view")
        db.commit()
    return TallySnapshot(**snap)


@router.get("/api/proposals/{proposal_id}/tally-versions", response_model=list[TallyVersionOut])
def tally_versions(proposal_id: int, db: Session = Depends(get_db),
                   _: Person = Depends(require_secretary_or_auditor)) -> list[TallyVersionOut]:
    rows = db.scalars(
        select(TallyVersion).where(TallyVersion.proposal_id == proposal_id)
        .order_by(TallyVersion.version)
    ).all()
    return [
        TallyVersionOut(
            id=r.id, version=r.version, trigger=r.trigger,
            snapshot=TallySnapshot(**json.loads(r.snapshot_json)),
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/api/secretary/seal")
def secretary_seal(body: SealIn, db: Session = Depends(get_db),
                   actor: Person = Depends(require_secretary)) -> dict:
    proposal = db.get(Proposal, body.proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "议案不存在")
    from ..services import seal_proposal

    return seal_proposal(db, actor, proposal)


@router.post("/api/secretary/deadline", response_model=ProposalOut)
def secretary_adjust_deadline(
    body: DeadlineAdjustIn,
    db: Session = Depends(get_db),
    actor: Person = Depends(require_secretary),
) -> ProposalOut:
    proposal = lock_proposal(db, body.proposal_id)
    from ..services import adjust_deadline

    return adjust_deadline(db, actor, proposal, body.new_deadline)
