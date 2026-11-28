"""截止后的复核案件：只登记与答复，不回写封存。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Person, Proposal, ReviewCase
from ..routers.deps import require_auditor
from ..schemas import ReviewCreateIn, ReviewOut, ReviewResolveIn
from ..security import current_person
from ..services import create_review, resolve_review

router = APIRouter(prefix="/api/reviews", tags=["复核"])


@router.post("", response_model=ReviewOut)
def create(body: ReviewCreateIn, db: Session = Depends(get_db),
           actor: Person = Depends(current_person)) -> ReviewOut:
    proposal = db.get(Proposal, body.proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "议案不存在")
    return ReviewOut.model_validate(create_review(db, actor, proposal, body.title, body.detail))


@router.post("/resolve", response_model=ReviewOut)
def resolve(body: ReviewResolveIn, db: Session = Depends(get_db),
            actor: Person = Depends(require_auditor)) -> ReviewOut:
    case = db.get(ReviewCase, body.case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "复核案件不存在")
    return ReviewOut.model_validate(resolve_review(db, actor, case, body.resolution))


@router.get("", response_model=list[ReviewOut])
def list_cases(db: Session = Depends(get_db),
               actor: Person = Depends(current_person)) -> list[ReviewOut]:
    if actor.role.value in ("secretary", "auditor"):
        rows = db.scalars(select(ReviewCase).order_by(ReviewCase.id)).all()
    else:
        rows = db.scalars(
            select(ReviewCase).where(ReviewCase.requester_id == actor.id)
            .order_by(ReviewCase.id)
        ).all()
    return [ReviewOut.model_validate(c) for c in rows]
