"""办理说明、拒绝事件与秘书/复核的审计视图。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Ballot, DenialEvent, HandlingNote, Person, PersonRole, VoteLedger, VoteStatus
from ..routers.deps import require_secretary_or_auditor
from ..schemas import BallotOut, DenialOut, NoteOut
from ..security import current_person

router = APIRouter(tags=["通信与审计"])


@router.get("/api/notes", response_model=list[NoteOut])
def my_notes(proposal_id: int | None = None, db: Session = Depends(get_db),
             actor: Person = Depends(current_person)) -> list[NoteOut]:
    """个人仅见发给自己或全场可见的办理说明。"""
    stmt = select(HandlingNote).where(
        or_(HandlingNote.recipient_id == actor.id, HandlingNote.recipient_id.is_(None))
    )
    if proposal_id is not None:
        stmt = stmt.where(
            or_(HandlingNote.proposal_id == proposal_id, HandlingNote.proposal_id.is_(None))
        )
    rows = db.scalars(stmt.order_by(HandlingNote.id.desc())).all()
    return [NoteOut.model_validate(n) for n in rows]


@router.get("/api/denials", response_model=list[DenialOut])
def my_denials(proposal_id: int | None = None, db: Session = Depends(get_db),
               actor: Person = Depends(current_person)) -> list[DenialOut]:
    """普通身份只见自己的被拒记录；秘书/复核可见全部。"""
    if actor.role in (PersonRole.secretary, PersonRole.auditor):
        stmt = select(DenialEvent)
    else:
        stmt = select(DenialEvent).where(DenialEvent.actor_id == actor.id)
    if proposal_id is not None:
        stmt = stmt.where(DenialEvent.proposal_id == proposal_id)
    rows = db.scalars(stmt.order_by(DenialEvent.id.desc())).all()
    return [DenialOut.model_validate(d) for d in rows]


@router.get("/api/audit/ballots", response_model=list[BallotOut])
def audit_ballots(proposal_id: int, db: Session = Depends(get_db),
                  _: Person = Depends(require_secretary_or_auditor)) -> list[BallotOut]:
    """秘书/复核可汇总全部选票（含 withdrawn/late_rejected），但没有任何代改票意的接口。"""
    rows = db.scalars(
        select(Ballot).where(Ballot.proposal_id == proposal_id).order_by(Ballot.id)
    ).all()
    return [BallotOut.model_validate(b) for b in rows]


@router.get("/api/audit/ledger")
def audit_ledger(proposal_id: int, db: Session = Depends(get_db),
                 _: Person = Depends(require_secretary_or_auditor)) -> list[dict]:
    rows = db.scalars(
        select(VoteLedger).where(VoteLedger.proposal_id == proposal_id)
    ).all()
    persons = {p.id: p for p in db.scalars(select(Person)).all()}
    return [
        {
            "voter_id": r.voter_id,
            "voter_code": persons[r.voter_id].code,
            "voter_name": persons[r.voter_id].name,
            "shareholder_id": r.shareholder_id,
            "shareholder_code": persons[r.shareholder_id].code,
            "used_shares": r.used_shares,
        }
        for r in rows
    ]


@router.get("/api/audit/denials", response_model=list[DenialOut])
def audit_denials(proposal_id: int | None = None, db: Session = Depends(get_db),
                  _: Person = Depends(require_secretary_or_auditor)) -> list[DenialOut]:
    stmt = select(DenialEvent)
    if proposal_id is not None:
        stmt = stmt.where(DenialEvent.proposal_id == proposal_id)
    rows = db.scalars(stmt.order_by(DenialEvent.id.desc())).all()
    return [DenialOut.model_validate(d) for d in rows]
