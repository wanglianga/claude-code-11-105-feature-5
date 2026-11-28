"""委托管理：起草、股东确认、撤回。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Delegation, Person
from ..routers.deps import require_shareholder
from ..schemas import DelegationConfirmIn, DelegationCreateIn, DelegationOut
from ..security import current_person
from ..services import confirm_delegation, create_delegation, revoke_delegation

router = APIRouter(prefix="/api/delegations", tags=["委托"])


def _get_person_by_code(db: Session, code: str) -> Person:
    from fastapi import HTTPException, status

    person = db.scalar(select(Person).where(Person.code == code))
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"身份 {code} 不存在")
    return person


@router.post("", response_model=DelegationOut)
def create(body: DelegationCreateIn, db: Session = Depends(get_db),
           actor: Person = Depends(require_shareholder)) -> DelegationOut:
    proxy = _get_person_by_code(db, body.proxy_code)
    delegation = create_delegation(db, actor, body.proposal_id, proxy, body.shares)
    return DelegationOut.model_validate(delegation)


@router.post("/confirm", response_model=DelegationOut)
def confirm(body: DelegationConfirmIn, db: Session = Depends(get_db),
            actor: Person = Depends(require_shareholder)) -> DelegationOut:
    return DelegationOut.model_validate(confirm_delegation(db, actor, body.delegation_id))


@router.post("/revoke", response_model=DelegationOut)
def revoke(body: DelegationConfirmIn, db: Session = Depends(get_db),
           actor: Person = Depends(require_shareholder)) -> DelegationOut:
    return DelegationOut.model_validate(revoke_delegation(db, actor, body.delegation_id))


@router.get("", response_model=list[DelegationOut])
def list_mine(db: Session = Depends(get_db), actor: Person = Depends(current_person)) -> list[DelegationOut]:
    """个人仅见与自己相关的委托（自己签发的，或自己作为代理人的）。"""
    rows = db.scalars(
        select(Delegation)
        .where(or_(Delegation.shareholder_id == actor.id, Delegation.proxy_id == actor.id))
        .order_by(Delegation.id)
    ).all()
    return [DelegationOut.model_validate(d) for d in rows]
