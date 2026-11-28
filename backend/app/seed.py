"""虚构演示数据：身份、登记名册、议案、初始回避名单与出席核准。

所有主体、公司与规则均为本题虚构，不用于推断真实公司法律结论。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    Attendance,
    Person,
    PersonRole,
    PlanMode,
    Proposal,
    RecusalEntry,
    RegisterEntry,
    RoundStatus,
    SubscriptionEligibility,
    SubscriptionPlan,
    SubscriptionRound,
    utcnow,
)
from .subscription_services import RULE_TEXT

DEMO_PASSWORD = "demo123"


def _person(db: Session, code: str, name: str, role: PersonRole) -> Person:
    existing = db.scalar(select(Person).where(Person.code == code))
    if existing:
        return existing
    p = Person(code=code, name=name, role=role, demo_password=DEMO_PASSWORD)
    db.add(p)
    db.flush()
    return p


def seed_demo_data(db: Session) -> None:
    settings = get_settings()
    now = utcnow()

    # ---------- 虚构身份 ----------
    sec = _person(db, "SEC", "秘书·闻岚", PersonRole.secretary)
    aud = _person(db, "AUD", "复核·纪明", PersonRole.auditor)
    op = _person(db, "OP", "办理员·欧阳", PersonRole.handler)

    a = _person(db, "A", "股东·甲安", PersonRole.shareholder)
    b = _person(db, "B", "股东·乙方", PersonRole.shareholder)
    c = _person(db, "C", "股东·丙辰", PersonRole.shareholder)
    d = _person(db, "D", "股东·丁达", PersonRole.shareholder)
    e = _person(db, "E", "股东·戊和", PersonRole.shareholder)

    p = _person(db, "P", "代理·彭璞", PersonRole.proxy)
    q = _person(db, "Q", "代理·邱琴", PersonRole.proxy)

    # ---------- 登记日固定名册（之后交易不改本次额度） ----------
    registers = [
        (a, "ordinary", 100),
        (b, "ordinary", 40),
        (c, "ordinary", 80),
        (d, "preferred", 50),
        (e, "ordinary", 30),
    ]
    for person, share_class, shares in registers:
        exists = db.scalar(
            select(RegisterEntry).where(RegisterEntry.person_id == person.id)
        )
        if not exists:
            db.add(RegisterEntry(person_id=person.id, share_class=share_class, shares=shares))

    # ---------- 议案 ----------
    def _proposal(code: str, title: str, detail: str, classes: str, deadline_seconds: int | None,
                  days: int) -> Proposal:
        existing = db.scalar(select(Proposal).where(Proposal.code == code))
        if existing:
            return existing
        deadline = now + timedelta(seconds=deadline_seconds) if deadline_seconds else now + timedelta(days=days)
        prop = Proposal(
            code=code,
            title=title,
            detail=detail,
            eligible_classes=classes,
            pass_rule="for_gt_half_of_participating",
            deadline=deadline,
        )
        db.add(prop)
        db.flush()
        return prop

    r1 = _proposal(
        "R1", "议案R1：年度利润分配（虚构）",
        "普通决议：赞成严格超过参与有权票一半即通过；弃权计入参与分母。",
        "ordinary", None, settings.seed_proposal_days,
    )
    r2 = _proposal(
        "R2", "议案R2：关联交易框架（虚构）",
        "关联交易决议：丙辰存在关联关系，按章程回避对应份额，回避份额不计分母。",
        "ordinary", None, settings.seed_proposal_days,
    )
    r3 = _proposal(
        "R3", "议案R3：短时限紧急议案（虚构）",
        f"截止时间较短（{settings.seed_short_deadline_seconds} 秒），用于演示截止瞬间旧票晚到被拒收。",
        "ordinary", settings.seed_short_deadline_seconds, 0,
    )
    r4 = _proposal(
        "R4", "议案R4：优先类别股东事项（虚构）",
        "仅 preferred 类别有权；ordinary 股东无投票权，提交时按类别拒收。",
        "preferred", None, settings.seed_proposal_days,
    )

    # ---------- 初始回避名单（R2：C 回避 30 份） ----------
    if not db.scalar(select(RecusalEntry).where(RecusalEntry.proposal_id == r2.id)):
        db.add(
            RecusalEntry(proposal_id=r2.id, person_id=c.id, shares=30,
                         reason="关联交易对方，按虚构章程回避", version=1)
        )

    # ---------- 秘书核准出席范围 ----------
    attendance_plan = {
        r1.id: [a, b, c, e],   # D 为 preferred，R1 无权
        r2.id: [a, b, c, e],
        r3.id: [a, b],
        r4.id: [d],            # 仅 D 有权且出席
    }
    for proposal_id, persons in attendance_plan.items():
        for person in persons:
            exists = db.scalar(
                select(Attendance).where(
                    Attendance.proposal_id == proposal_id,
                    Attendance.person_id == person.id,
                )
            )
            if not exists:
                db.add(
                    Attendance(proposal_id=proposal_id, person_id=person.id, approved_by=sec.id)
                )

    # ---------- 虚构已批准增发方案与资格名册 ----------
    # 两个方案均为 100 份 × 10 元；G1 预缴退差，G2 先配后缴；均不连接真实证券/银行/登记系统。
    def _plan(code: str, title: str, detail: str, mode: PlanMode) -> SubscriptionPlan:
        existing = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == code))
        if existing:
            return existing
        plan = SubscriptionPlan(
            code=code, title=title, detail=detail, mode=mode,
            total_shares=100, price_per_share=10,
            approved_ref=f"虚构股东会决议 2026-{code}",
            pay_window_seconds=settings.seed_pay_window_seconds,
            registration_expected_by=now + timedelta(days=settings.seed_proposal_days),
        )
        db.add(plan)
        db.flush()
        db.add(
            SubscriptionRound(
                plan_id=plan.id, round_no=1, status=RoundStatus.collecting,
                available_shares=plan.total_shares, rule_text=RULE_TEXT,
            )
        )
        return plan

    g1 = _plan(
        "G1", "增发方案G1：预缴退差（虚构）",
        "股东会已批准（虚构）：售 100 份、每份 10 元。申请即全额预缴，办理员核实后申请生效；"
        "分配后配额即认购成立，差额退款。",
        PlanMode.prepay,
    )
    g2 = _plan(
        "G2", "增发方案G2：先配后缴（虚构）",
        f"股东会已批准（虚构）：售 100 份、每份 10 元。申请即有效，先分得待缴配额，"
        f"缴款期限 {settings.seed_pay_window_seconds} 秒；核实足额认购成立，逾期未缴足回收配额。",
        PlanMode.pay_after,
    )
    g3 = _plan(
        "G3", "增发方案G3：预缴退差·撤回演练（虚构）",
        "股东会已批准（虚构）：售 100 份、每份 10 元。与 G1 同为预缴退差，"
        "专用于演示“配额确认前方案撤回”：撤回后已核实预缴全退、未核实报送款作废。",
        PlanMode.prepay,
    )

    # 资格名册：A/B/C/E 为合格股东（D 为 preferred 类别，不在本批虚构名册内）
    for plan in (g1, g2, g3):
        for person in (a, b, c, e):
            exists = db.scalar(
                select(SubscriptionEligibility).where(
                    SubscriptionEligibility.plan_id == plan.id,
                    SubscriptionEligibility.person_id == person.id,
                )
            )
            if not exists:
                db.add(SubscriptionEligibility(plan_id=plan.id, person_id=person.id))

    db.commit()
