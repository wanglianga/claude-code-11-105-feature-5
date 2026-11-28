"""路由共用依赖与角色守卫。"""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Person, PersonRole
from ..security import current_person


def require_roles(*roles: PersonRole):
    def guard(person: Person = Depends(current_person)) -> Person:
        if person.role not in roles:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"该功能需要角色 {'/'.join(r.value for r in roles)}，当前身份为 {person.role.value}",
            )
        return person

    return guard


require_shareholder = require_roles(PersonRole.shareholder)
require_proxy = require_roles(PersonRole.proxy)
require_secretary = require_roles(PersonRole.secretary)
require_auditor = require_roles(PersonRole.auditor)
require_handler = require_roles(PersonRole.handler)
require_secretary_or_auditor = require_roles(PersonRole.secretary, PersonRole.auditor)
# 认购办理只读视图：办理员/秘书/复核可看全局看板；秘书没有任何认购写接口
require_subscription_staff = require_roles(
    PersonRole.handler, PersonRole.secretary, PersonRole.auditor
)


def db_session() -> Session:  # pragma: no cover - 便于路由内统一引用
    yield from get_db()
