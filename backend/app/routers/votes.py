"""凭据与双路投票。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Ballot, Person, VoteCredential
from ..routers.deps import require_shareholder
from ..schemas import (
    BallotOut,
    CredentialOut,
    CredentialIssueIn,
    CredentialVoidIn,
    CredentialVoteIn,
    OnlineVoteIn,
)
from ..security import current_person
from ..services import issue_credential, vote_by_credential, vote_online, void_credential

router = APIRouter(tags=["凭据与投票"])


def _get_person_by_code(db: Session, code: str) -> Person:
    person = db.scalar(select(Person).where(Person.code == code))
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"身份 {code} 不存在")
    return person


# ---------------- 凭据
@router.post("/api/credentials/issue", response_model=CredentialOut)
def issue(body: CredentialIssueIn, db: Session = Depends(get_db),
          actor: Person = Depends(require_shareholder)) -> CredentialOut:
    holder = _get_person_by_code(db, body.holder_code)
    cred = issue_credential(db, actor, body.proposal_id, holder, body.shares)
    return CredentialOut(
        id=cred.id, token=cred.token, proposal_id=cred.proposal_id,
        shareholder_id=cred.shareholder_id, holder_id=cred.holder_id,
        holder_name=holder.name, shares=cred.shares, status=cred.status,
        voided_at=cred.voided_at, void_reason=cred.void_reason, created_at=cred.created_at,
    )


@router.post("/api/credentials/void", response_model=CredentialOut)
def void(body: CredentialVoidIn, db: Session = Depends(get_db),
         actor: Person = Depends(require_shareholder)) -> CredentialOut:
    cred = void_credential(db, actor, body.credential_id, body.reason)
    holder = db.get(Person, cred.holder_id)
    return CredentialOut(
        id=cred.id, token=cred.token, proposal_id=cred.proposal_id,
        shareholder_id=cred.shareholder_id, holder_id=cred.holder_id,
        holder_name=holder.name, shares=cred.shares, status=cred.status,
        voided_at=cred.voided_at, void_reason=cred.void_reason, created_at=cred.created_at,
    )


@router.get("/api/credentials", response_model=list[CredentialOut])
def list_credentials(db: Session = Depends(get_db),
                     actor: Person = Depends(current_person)) -> list[CredentialOut]:
    """股东见自己份额的凭据；代理人只见自己持票的凭据；秘书/复核不可见令牌明细。"""
    conditions = []
    if actor.role.value == "shareholder":
        conditions.append(VoteCredential.shareholder_id == actor.id)
    elif actor.role.value == "proxy":
        conditions.append(VoteCredential.holder_id == actor.id)
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "秘书与复核端不开放凭据令牌明细")
    rows = db.scalars(
        select(VoteCredential).where(*conditions).order_by(VoteCredential.id)
    ).all()
    persons = {p.id: p for p in db.scalars(select(Person)).all()}
    return [
        CredentialOut(
            id=c.id, token=c.token, proposal_id=c.proposal_id,
            shareholder_id=c.shareholder_id, holder_id=c.holder_id,
            holder_name=persons[c.holder_id].name, shares=c.shares, status=c.status,
            voided_at=c.voided_at, void_reason=c.void_reason, created_at=c.created_at,
        )
        for c in rows
    ]


# ---------------- 投票
@router.post("/api/votes/credential", response_model=BallotOut)
def cast_credential(body: CredentialVoteIn, db: Session = Depends(get_db),
                    actor: Person = Depends(current_person)) -> BallotOut:
    return BallotOut.model_validate(
        vote_by_credential(db, actor, body.token, body.choice)
    )


@router.post("/api/votes/online", response_model=BallotOut)
def cast_online(body: OnlineVoteIn, db: Session = Depends(get_db),
                actor: Person = Depends(current_person)) -> BallotOut:
    shareholder = _get_person_by_code(db, body.shareholder_code)
    return BallotOut.model_validate(
        vote_online(db, actor, body.proposal_id, shareholder, body.choice, body.shares)
    )


@router.get("/api/ballots", response_model=list[BallotOut])
def list_ballots(proposal_id: int | None = None, db: Session = Depends(get_db),
                 actor: Person = Depends(current_person)) -> list[BallotOut]:
    """个人仅见自己作为投票人或份额归属人的票（含退出/晚到留痕）。"""
    stmt = select(Ballot).where(
        or_(Ballot.voter_id == actor.id, Ballot.shareholder_id == actor.id)
    )
    if proposal_id is not None:
        stmt = stmt.where(Ballot.proposal_id == proposal_id)
    rows = db.scalars(stmt.order_by(Ballot.id)).all()
    return [BallotOut.model_validate(b) for b in rows]
