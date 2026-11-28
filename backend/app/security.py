"""演示用 HMAC 签名令牌（虚构模拟，非生产级认证方案）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import get_db
from .models import Person

DEMO_SECRET = b"fictional-meeting-secret-2026"
TOKEN_TTL_SECONDS = 12 * 3600


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(person: Person) -> str:
    payload = {
        "pid": person.id,
        "code": person.code,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(DEMO_SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "令牌格式错误") from exc
    expected = hmac.new(DEMO_SECRET, body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "令牌签名无效")
    payload = json.loads(_b64decode(body))
    if payload.get("exp", 0) < int(time.time()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "登录已过期")
    return payload


def current_person(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Person:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少 Bearer 令牌")
    payload = verify_token(authorization.removeprefix("Bearer ").strip())
    person = db.scalar(select(Person).where(Person.id == payload["pid"]))
    if person is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "身份不存在")
    return person
