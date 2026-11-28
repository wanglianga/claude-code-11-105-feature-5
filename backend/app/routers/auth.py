"""登录与当前身份。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Person
from ..schemas import LoginIn, LoginOut, PersonOut
from ..security import current_person, issue_token

router = APIRouter(prefix="/api/auth", tags=["认证"])


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> LoginOut:
    person = db.scalar(select(Person).where(Person.code == body.code))
    if person is None or person.demo_password != body.password:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "虚构账号或口令不正确")
    return LoginOut(token=issue_token(person), person=PersonOut.model_validate(person))


@router.get("/me", response_model=PersonOut)
def me(person: Person = Depends(current_person)) -> PersonOut:
    return PersonOut.model_validate(person)
