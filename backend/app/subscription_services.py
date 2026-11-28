"""增发认购办理的领域服务（全部为虚构演示，不连接真实证券/银行/登记系统）。

办理协议（本题自主确定的约定）：
- 预缴退差（prepay）：申请即按申请份数全额预缴，办理员核实后申请生效；
  分配后配额即认购成立，差额生成退款。
- 先配后缴（pay_after）：申请即有效，分配出待缴配额并给出缴款期限；
  缴款报送 → 办理员核实 → 核实足额认购成立；逾期未缴足回收配额，
  已核实部分缴款转退款，未核实报送款作废（不入资金口径）。
- 资金守恒：已核实收款 = 认购成立净额 + 退款（含回执丢失的未知款）+ 在途待决款。
  未知退款不重复扣；未退成的钱不构成可再认购余额（系统不设账户余额，
  每轮预缴都是一笔新收款）。
- 登记：取得虚构登记回执才更新持有记录；回执号唯一、配额唯一，
  旧轮次回执重复录入不会增加第二次持有量；会议登记日名册快照不受影响。
- 分配：按有效申请占比精确分数分配整数份，余份按小数余数由大到小，
  余数相同按稳定股东编号（persons.id）升序；规则随轮次固定留痕，
  秘书没有任何认购写接口，无法临时照顾任何人。
"""

from __future__ import annotations

import json
import secrets
from fractions import Fraction

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    AllocationStatus,
    ApplicationStatus,
    CollectionStatus,
    Person,
    PlanMode,
    PlanStatus,
    RefundStatus,
    RegistrationReceipt,
    RoundStatus,
    SubscriptionAllocation,
    SubscriptionApplication,
    SubscriptionCollection,
    SubscriptionEligibility,
    SubscriptionHolding,
    SubscriptionPlan,
    SubscriptionRefund,
    SubscriptionRound,
    utcnow,
)
from .services import add_note, deny

RULE_TEXT = (
    "本轮有效申请在分配时固定；按各有效申请占比精确分数分配整数份（向下取整），"
    "剩余份数按小数余数由大到小各补 1 份，余数相同按稳定股东编号升序；"
    "任何人（含秘书、办理员）不得临时调整他人配额。"
)

STANDING_STATUSES = (
    AllocationStatus.pending_payment,
    AllocationStatus.confirmed,
    AllocationStatus.registered,
)


# ---------------------------------------------------------------- 基础
def lock_plan(db: Session, plan_id: int) -> SubscriptionPlan:
    plan = db.scalar(
        select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id).with_for_update()
    )
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "增发方案不存在")
    return plan


def get_round(db: Session, round_id: int) -> SubscriptionRound:
    rnd = db.get(SubscriptionRound, round_id)
    if rnd is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "认购轮次不存在")
    return rnd


def _ref(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4).upper()}"


def _verified_sum(db: Session, **filters) -> int:
    stmt = select(func.coalesce(func.sum(SubscriptionCollection.amount), 0)).where(
        SubscriptionCollection.status == CollectionStatus.verified
    )
    for key, value in filters.items():
        stmt = stmt.where(getattr(SubscriptionCollection, key) == value)
    return int(db.scalar(stmt))


def _standing_shares(db: Session, plan_id: int, shareholder_id: int) -> int:
    """当前仍占用申请上限的配额（待缴 + 已缴 + 已登记）。"""
    return int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionAllocation.shares), 0)).where(
                SubscriptionAllocation.plan_id == plan_id,
                SubscriptionAllocation.shareholder_id == shareholder_id,
                SubscriptionAllocation.status.in_(STANDING_STATUSES),
            )
        )
    )


def remaining_shares(db: Session, plan: SubscriptionPlan) -> int:
    used = int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionAllocation.shares), 0)).where(
                SubscriptionAllocation.plan_id == plan.id,
                SubscriptionAllocation.status.in_(STANDING_STATUSES),
            )
        )
    )
    return plan.total_shares - used


# ---------------------------------------------------------------- 比例分配算法
def proportional_allocation(requests: list[tuple[int, int, int]], total_shares: int):
    """requests: [(application_id, person_id, requested)]；返回 {application_id: shares} 与留痕。

    用 Fraction 精确计算，避免浮点误差；余份按小数余数降序、并列按股东编号升序。
    """
    total_requested = sum(r[2] for r in requests)
    result: dict[int, int] = {}
    trace = []
    if total_requested <= total_shares:
        for app_id, person_id, requested in requests:
            result[app_id] = requested
            trace.append(
                {
                    "application_id": app_id,
                    "person_id": person_id,
                    "requested": requested,
                    "exact": f"{requested}",
                    "base": requested,
                    "remainder": "0",
                    "allocated": requested,
                }
            )
        return result, trace

    rows = []
    for app_id, person_id, requested in requests:
        exact = Fraction(requested * total_shares, total_requested)
        base = exact.numerator // exact.denominator
        remainder = exact - base
        rows.append(
            {
                "application_id": app_id,
                "person_id": person_id,
                "requested": requested,
                "exact": exact,
                "base": base,
                "remainder": remainder,
            }
        )
        result[app_id] = base
    leftover = total_shares - sum(r["base"] for r in rows)
    # 小数余数由大到小；余数相同按稳定股东编号升序（不允许人为照顾）
    for row in sorted(rows, key=lambda r: (-r["remainder"], r["person_id"])):
        if leftover <= 0:
            break
        result[row["application_id"]] += 1
        row["boosted"] = True
        leftover -= 1
    for row in rows:
        trace.append(
            {
                "application_id": row["application_id"],
                "person_id": row["person_id"],
                "requested": row["requested"],
                "exact": f"{row['exact'].numerator}/{row['exact'].denominator}",
                "base": row["base"],
                "remainder": f"{row['remainder'].numerator}/{row['remainder'].denominator}",
                "remainder_boost": bool(row.get("boosted")),
                "allocated": result[row["application_id"]],
            }
        )
    return result, trace


# ---------------------------------------------------------------- 股东：申请与缴款
def submit_application(
    db: Session, actor: Person, plan_id: int, requested_shares: int, declared_cap: int
) -> SubscriptionApplication:
    plan = lock_plan(db, plan_id)
    endpoint = "/api/subscriptions/applications"
    payload = {
        "plan_id": plan_id,
        "requested_shares": requested_shares,
        "declared_cap": declared_cap,
    }
    if plan.status != PlanStatus.open:
        deny(db, endpoint, "PLAN_NOT_OPEN", f"方案 {plan.code} 当前状态为 {plan.status.value}，不再受理申请",
             actor=actor, payload=payload)
    rnd = db.scalar(
        select(SubscriptionRound).where(
            SubscriptionRound.plan_id == plan.id,
            SubscriptionRound.status == RoundStatus.collecting,
        )
    )
    if rnd is None:
        deny(db, endpoint, "NO_COLLECTING_ROUND", f"方案 {plan.code} 当前没有收取申请的轮次",
             actor=actor, payload=payload)
    eligible = db.scalar(
        select(SubscriptionEligibility).where(
            SubscriptionEligibility.plan_id == plan.id,
            SubscriptionEligibility.person_id == actor.id,
        )
    )
    if eligible is None:
        deny(db, endpoint, "NOT_ELIGIBLE",
             f"{actor.code} 不在方案 {plan.code} 的虚构资格名册内，不能申报",
             status.HTTP_403_FORBIDDEN, actor, payload=payload)
    if requested_shares > declared_cap:
        deny(db, endpoint, "REQUEST_EXCEEDS_CAP",
             f"申请 {requested_shares} 份超过本人申报上限 {declared_cap} 份",
             actor=actor, payload=payload)
    prior_caps = {
        row[0]
        for row in db.execute(
            select(SubscriptionApplication.declared_cap).where(
                SubscriptionApplication.plan_id == plan.id,
                SubscriptionApplication.shareholder_id == actor.id,
            )
        ).all()
    }
    if prior_caps and declared_cap not in prior_caps:
        deny(db, endpoint, "CAP_MISMATCH",
             f"本人在本方案的申报上限已固定为 {sorted(prior_caps)[0]} 份，本次申报 {declared_cap} 份不一致",
             actor=actor, payload=payload)
    standing = _standing_shares(db, plan.id, actor.id)
    if standing + requested_shares > declared_cap:
        deny(db, endpoint, "CAP_EXCEEDED",
             f"本人申报上限 {declared_cap} 份，当前仍占配额 {standing} 份，"
             f"本次最多可再申请 {declared_cap - standing} 份（本次 {requested_shares} 份超限）",
             actor=actor, payload=payload)
    dup = db.scalar(
        select(SubscriptionApplication).where(
            SubscriptionApplication.round_id == rnd.id,
            SubscriptionApplication.shareholder_id == actor.id,
        )
    )
    if dup is not None:
        deny(db, endpoint, "DUPLICATE_APPLICATION",
             f"本轮（第 {rnd.round_no} 轮）已存在你的申请（#{dup.id}，{dup.requested_shares} 份），"
             f"同一股东每轮至多一份有效申请",
             status.HTTP_409_CONFLICT, actor, payload=payload)

    app = SubscriptionApplication(
        plan_id=plan.id,
        round_id=rnd.id,
        shareholder_id=actor.id,
        requested_shares=requested_shares,
        declared_cap=declared_cap,
        status=(
            ApplicationStatus.submitted if plan.mode == PlanMode.prepay else ApplicationStatus.valid
        ),
    )
    db.add(app)
    db.flush()
    if plan.mode == PlanMode.prepay:
        amount = requested_shares * plan.price_per_share
        db.add(
            SubscriptionCollection(
                plan_id=plan.id,
                shareholder_id=actor.id,
                application_id=app.id,
                purpose="prepay",
                amount=amount,
                status=CollectionStatus.reported,
                reference=_ref("PRE"),
                note="申请全额预缴（报送成功≠已核实，待办理员核实入账）",
            )
        )
        add_note(db, f"认购申请已提交：{plan.code}",
                 f"你在第 {rnd.round_no} 轮申请 {requested_shares} 份（申报上限 {declared_cap} 份），"
                 f"已按 {plan.price_per_share} 元/份全额预缴 {amount} 元（已报送）。"
                 f"办理员核实入账前，该申请尚未成为本轮有效申请。",
                 None, actor.id)
    else:
        add_note(db, f"认购申请已生效：{plan.code}",
                 f"你在第 {rnd.round_no} 轮申请 {requested_shares} 份（申报上限 {declared_cap} 份），"
                 f"本方案为先配后缴：等待分配出待缴配额后再按期限缴款。",
                 None, actor.id)
    db.commit()
    db.refresh(app)
    return app


def pay_allocation(db: Session, actor: Person, allocation_id: int, amount: int) -> SubscriptionCollection:
    allocation = db.get(SubscriptionAllocation, allocation_id)
    if allocation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "配额不存在")
    plan = lock_plan(db, allocation.plan_id)
    endpoint = "/api/subscriptions/payments"
    payload = {"allocation_id": allocation_id, "amount": amount}
    if allocation.shareholder_id != actor.id:
        deny(db, endpoint, "NOT_YOURS", "只能为自己的配额缴款",
             status.HTTP_403_FORBIDDEN, actor, payload=payload)
    if allocation.status != AllocationStatus.pending_payment:
        deny(db, endpoint, "ALLOCATION_NOT_PENDING",
             f"配额当前状态为 {allocation.status.value}，不在待缴状态",
             actor=actor, payload=payload)
    outstanding = int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionCollection.amount), 0)).where(
                SubscriptionCollection.allocation_id == allocation.id,
                SubscriptionCollection.status.in_(
                    (CollectionStatus.reported, CollectionStatus.verified)
                ),
            )
        )
    )
    if outstanding + amount > allocation.amount_due:
        deny(db, endpoint, "OVERPAYMENT",
             f"本次缴 {amount} 元超过剩余应缴 {allocation.amount_due - outstanding} 元"
             f"（应缴 {allocation.amount_due} 元，已报送/已核实 {outstanding} 元），不允许超额缴款",
             actor=actor, payload=payload)
    entry = SubscriptionCollection(
        plan_id=plan.id,
        shareholder_id=actor.id,
        allocation_id=allocation.id,
        purpose="payment",
        amount=amount,
        status=CollectionStatus.reported,
        reference=_ref("PAY"),
        note="缴款已报送；网络返回成功不代表资金已核实，待办理员核实入账",
    )
    db.add(entry)
    db.flush()
    add_note(db, f"缴款已报送待核实：{plan.code}",
             f"你为配额 #{allocation.id}（{allocation.shares} 份）报送缴款 {amount} 元。"
             f"办理员核实入账后才计入已缴；核实前该笔不计入资金口径。",
             None, actor.id)
    db.commit()
    db.refresh(entry)
    return entry


# ---------------------------------------------------------------- 办理员：核实 / 分配 / 轮次
def verify_collection(db: Session, actor: Person, collection_id: int) -> SubscriptionCollection:
    entry = db.get(SubscriptionCollection, collection_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "收款记录不存在")
    plan = lock_plan(db, entry.plan_id)
    endpoint = "/api/subscriptions/handler/verify-collection"
    payload = {"collection_id": collection_id}
    if entry.status != CollectionStatus.reported:
        deny(db, endpoint, "COLLECTION_NOT_REPORTED",
             f"该收款当前状态为 {entry.status.value}，只有“已报送”可核实",
             actor=actor, payload=payload)
    # 先校验关联对象状态，再改收款状态，避免部分提交
    app = None
    allocation = None
    if entry.purpose == "prepay" and entry.application_id is not None:
        app = db.get(SubscriptionApplication, entry.application_id)
        if app is None or app.status != ApplicationStatus.submitted:
            deny(db, endpoint, "VERIFY_STATE_MISMATCH",
                 "预缴对应的申请已不在待核实状态（可能已失效或方案已撤回），不能核实入账",
                 actor=actor, payload=payload)
    elif entry.purpose == "payment" and entry.allocation_id is not None:
        allocation = db.get(SubscriptionAllocation, entry.allocation_id)
        if allocation is None or allocation.status != AllocationStatus.pending_payment:
            deny(db, endpoint, "VERIFY_STATE_MISMATCH",
                 "缴款对应的配额已不在待缴状态（可能已回收或方案已撤回），不能核实入账",
                 actor=actor, payload=payload)

    entry.status = CollectionStatus.verified
    entry.verified_at = utcnow()
    db.flush()

    if app is not None:
        app.status = ApplicationStatus.valid
        db.flush()
        add_note(db, f"预缴已核实，申请生效：{plan.code}",
                 f"你的 {entry.amount} 元预缴已经办理员核实入账，申请转为有效申请，"
                 f"等待本轮配额分配。",
                 None, entry.shareholder_id)
    elif allocation is not None:
        verified = _verified_sum(db, allocation_id=allocation.id)
        if verified >= allocation.amount_due:
            allocation.status = AllocationStatus.confirmed
            allocation.confirmed_at = utcnow()
            db.flush()
            add_note(db, f"认购成立：{plan.code}",
                     f"配额 #{allocation.id}（{allocation.shares} 份）已缴足并核实 "
                     f"{verified} 元，认购成立。取得登记回执后才会更新持有记录。",
                     None, entry.shareholder_id)
        else:
            add_note(db, f"缴款部分核实：{plan.code}",
                     f"配额 #{allocation.id} 本次核实 {entry.amount} 元，累计已核实 {verified} 元，"
                     f"应缴 {allocation.amount_due} 元；缴足后认购方成立。",
                     None, entry.shareholder_id)
    db.commit()
    db.refresh(entry)
    return entry


def run_allocation(db: Session, actor: Person, round_id: int) -> SubscriptionRound:
    rnd = get_round(db, round_id)
    plan = lock_plan(db, rnd.plan_id)
    endpoint = "/api/subscriptions/handler/allocate"
    payload = {"round_id": round_id}
    if plan.status != PlanStatus.open:
        deny(db, endpoint, "PLAN_NOT_OPEN", f"方案 {plan.code} 状态为 {plan.status.value}，不能分配",
             actor=actor, payload=payload)
    if rnd.status != RoundStatus.collecting:
        deny(db, endpoint, "ROUND_NOT_COLLECTING",
             f"第 {rnd.round_no} 轮状态为 {rnd.status.value}，不能重复分配",
             status.HTTP_409_CONFLICT, actor, payload=payload)
    valid_apps = list(
        db.scalars(
            select(SubscriptionApplication).where(
                SubscriptionApplication.round_id == rnd.id,
                SubscriptionApplication.status == ApplicationStatus.valid,
            ).order_by(SubscriptionApplication.id)
        ).all()
    )
    if not valid_apps:
        deny(db, endpoint, "NO_VALID_APPLICATIONS",
             "本轮没有有效申请（预缴模式须先完成预缴核实），不能分配",
             actor=actor, payload=payload)

    # 预缴模式：分配时仍未核实的申请本轮失效，报送款作废（未核实资金不入口径）
    stale = list(
        db.scalars(
            select(SubscriptionApplication).where(
                SubscriptionApplication.round_id == rnd.id,
                SubscriptionApplication.status == ApplicationStatus.submitted,
            )
        ).all()
    )
    for app in stale:
        app.status = ApplicationStatus.expired
        for entry in db.scalars(
            select(SubscriptionCollection).where(
                SubscriptionCollection.application_id == app.id,
                SubscriptionCollection.status == CollectionStatus.reported,
            )
        ).all():
            entry.status = CollectionStatus.voided
            entry.note = "分配时仍未核实，报送款作废（未核实资金不入资金口径）"
        add_note(db, f"申请未参与本轮分配：{plan.code}",
                 f"你第 {rnd.round_no} 轮的申请因预缴未在分配前完成核实而失效；"
                 f"未核实的报送款已作废，不计入资金口径。",
                 None, app.shareholder_id)

    requests = [(a.id, a.shareholder_id, a.requested_shares) for a in valid_apps]
    shares_by_app, trace = proportional_allocation(requests, rnd.available_shares)
    now = utcnow()
    for app in valid_apps:
        shares = shares_by_app[app.id]
        amount_due = shares * plan.price_per_share
        app.status = ApplicationStatus.allocated
        if plan.mode == PlanMode.prepay:
            allocation = SubscriptionAllocation(
                plan_id=plan.id, round_id=rnd.id, application_id=app.id,
                shareholder_id=app.shareholder_id, shares=shares, amount_due=amount_due,
                status=AllocationStatus.confirmed, confirmed_at=now,
            )
            db.add(allocation)
            db.flush()
            prepaid = _verified_sum(db, application_id=app.id)
            difference = prepaid - amount_due
            if difference > 0:
                db.add(
                    SubscriptionRefund(
                        plan_id=plan.id, shareholder_id=app.shareholder_id,
                        allocation_id=allocation.id, application_id=app.id,
                        amount=difference, reason="prepay_difference",
                        note=f"预缴 {prepaid} 元 - 配额净额 {amount_due} 元",
                    )
                )
            add_note(db, f"配额已确认（预缴退差）：{plan.code}",
                     f"第 {rnd.round_no} 轮你申请 {app.requested_shares} 份，分得 {shares} 份，"
                     f"净额 {amount_due} 元；预缴 {prepaid} 元"
                     + (f"，应退差额 {difference} 元（退款待发出）。" if difference > 0 else "，无差额。")
                     + "认购成立，取得登记回执后更新持有记录。",
                     None, app.shareholder_id)
        else:
            allocation = SubscriptionAllocation(
                plan_id=plan.id, round_id=rnd.id, application_id=app.id,
                shareholder_id=app.shareholder_id, shares=shares, amount_due=amount_due,
                status=AllocationStatus.pending_payment,
            )
            db.add(allocation)
            db.flush()
            if amount_due == 0:
                allocation.status = AllocationStatus.confirmed
                allocation.confirmed_at = now
            add_note(db, f"待缴配额已确定：{plan.code}",
                     f"第 {rnd.round_no} 轮你申请 {app.requested_shares} 份，分得 {shares} 份，"
                     f"应缴 {amount_due} 元，请在缴款期限前缴款；缴款报送后需办理员核实，"
                     f"核实足额认购方成立，逾期未缴足将回收配额。",
                     None, app.shareholder_id)
    if plan.mode == PlanMode.pay_after:
        from datetime import timedelta

        rnd.pay_deadline = now + timedelta(seconds=plan.pay_window_seconds)
    rnd.status = RoundStatus.allocated
    rnd.allocated_at = now
    rnd.allocation_json = json.dumps(
        {"rule": RULE_TEXT, "available_shares": rnd.available_shares, "applications": trace},
        ensure_ascii=False,
    )
    db.flush()
    add_note(db, f"第 {rnd.round_no} 轮分配完成：{plan.code}",
             f"本轮 {len(valid_apps)} 份有效申请、可分配 {rnd.available_shares} 份，"
             f"按固定规则（比例整数份 + 余数降序 + 编号升序）分配，过程已留痕，任何人不得临时照顾。",
             None, None)
    db.commit()
    db.refresh(rnd)
    return rnd


def open_next_round(db: Session, actor: Person, plan_id: int) -> SubscriptionRound:
    plan = lock_plan(db, plan_id)
    endpoint = "/api/subscriptions/handler/open-round"
    payload = {"plan_id": plan_id}
    if plan.status != PlanStatus.open:
        deny(db, endpoint, "PLAN_NOT_OPEN", f"方案 {plan.code} 状态为 {plan.status.value}",
             actor=actor, payload=payload)
    collecting = db.scalar(
        select(SubscriptionRound).where(
            SubscriptionRound.plan_id == plan.id,
            SubscriptionRound.status == RoundStatus.collecting,
        )
    )
    if collecting is not None:
        deny(db, endpoint, "ROUND_STILL_COLLECTING",
             f"第 {collecting.round_no} 轮仍在收申请，须先完成本轮分配",
             actor=actor, payload=payload)
    pending = int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionAllocation.shares), 0)).where(
                SubscriptionAllocation.plan_id == plan.id,
                SubscriptionAllocation.status == AllocationStatus.pending_payment,
            )
        )
    )
    if pending > 0:
        deny(db, endpoint, "PENDING_PAYMENTS_EXIST",
             f"尚有 {pending} 份待缴配额未了结（缴款或回收），不能开新轮次",
             actor=actor, payload=payload)
    remaining = remaining_shares(db, plan)
    if remaining <= 0:
        deny(db, endpoint, "NOTHING_REMAINING", "发行剩余为 0，无需开新轮次",
             actor=actor, payload=payload)
    last_no = int(
        db.scalar(
            select(func.coalesce(func.max(SubscriptionRound.round_no), 0)).where(
                SubscriptionRound.plan_id == plan.id
            )
        )
    )
    rnd = SubscriptionRound(
        plan_id=plan.id, round_no=last_no + 1, status=RoundStatus.collecting,
        available_shares=remaining, rule_text=RULE_TEXT,
    )
    db.add(rnd)
    db.flush()
    add_note(db, f"第 {rnd.round_no} 轮认购开启：{plan.code}",
             f"本轮可认购 {remaining} 份（含前期回收份额）。股东可在本人申报上限剩余额度内申请；"
             f"本轮有效申请与规则将在分配时固定。",
             None, None)
    db.commit()
    db.refresh(rnd)
    return rnd


def reclaim_overdue(db: Session, actor: Person, round_id: int) -> list[SubscriptionAllocation]:
    rnd = get_round(db, round_id)
    plan = lock_plan(db, rnd.plan_id)
    endpoint = "/api/subscriptions/handler/reclaim"
    payload = {"round_id": round_id}
    if plan.mode != PlanMode.pay_after:
        deny(db, endpoint, "NOT_PAY_AFTER", "仅先配后缴方案存在逾期回收", actor=actor, payload=payload)
    if rnd.status != RoundStatus.allocated:
        deny(db, endpoint, "ROUND_NOT_ALLOCATED", f"第 {rnd.round_no} 轮尚未分配，无待缴配额可回收",
             actor=actor, payload=payload)
    now = utcnow()
    deadline = rnd.pay_deadline
    if deadline is not None:
        if deadline.tzinfo is None:
            from datetime import timezone

            deadline = deadline.replace(tzinfo=timezone.utc)
        if now < deadline:
            deny(db, endpoint, "RECLAIM_NOT_DUE",
                 f"缴款期限为 {deadline.isoformat()}，尚未到期，不能回收",
                 actor=actor, payload=payload)
    overdue = list(
        db.scalars(
            select(SubscriptionAllocation).where(
                SubscriptionAllocation.round_id == rnd.id,
                SubscriptionAllocation.status == AllocationStatus.pending_payment,
            ).with_for_update()
        ).all()
    )
    if not overdue:
        deny(db, endpoint, "NOTHING_TO_RECLAIM", "本轮没有待缴配额，无需回收",
             actor=actor, payload=payload)
    for allocation in overdue:
        allocation.status = AllocationStatus.reclaimed
        allocation.resolved_at = now
        verified = _verified_sum(db, allocation_id=allocation.id)
        if verified > 0:
            db.add(
                SubscriptionRefund(
                    plan_id=plan.id, shareholder_id=allocation.shareholder_id,
                    allocation_id=allocation.id,
                    amount=verified, reason="reclaimed_partial",
                    note=f"配额 {allocation.shares} 份逾期未缴足被回收，已核实缴款 {verified} 元转退款",
                )
            )
        for entry in db.scalars(
            select(SubscriptionCollection).where(
                SubscriptionCollection.allocation_id == allocation.id,
                SubscriptionCollection.status == CollectionStatus.reported,
            )
        ).all():
            entry.status = CollectionStatus.voided
            entry.note = "逾期未核实，报送款作废（未核实资金不入资金口径）"
        add_note(db, f"配额逾期未缴足被回收：{plan.code}",
                 f"你的配额 #{allocation.id}（{allocation.shares} 份）超过缴款期限未缴足，已回收；"
                 + (f"已核实缴款 {verified} 元已转退款（待发出）。" if verified > 0 else "无已核实缴款。")
                 + "回收份额只进入后续新轮次，不会强分给他人。",
                 None, allocation.shareholder_id)
    db.flush()
    db.commit()
    return overdue


def set_pay_deadline(db: Session, actor: Person, round_id: int, new_deadline) -> SubscriptionRound:
    """演示支持：办理员调整已分配轮次的缴款期限，用于演练到期回收场景。"""
    rnd = get_round(db, round_id)
    plan = lock_plan(db, rnd.plan_id)
    if rnd.status != RoundStatus.allocated or rnd.pay_deadline is None:
        deny(db, "/api/subscriptions/handler/pay-deadline", "NO_PAY_DEADLINE",
             "该轮次没有缴款期限可调整", actor=actor, payload={"round_id": round_id})
    if new_deadline.tzinfo is None:
        from datetime import timezone

        new_deadline = new_deadline.replace(tzinfo=timezone.utc)
    old = rnd.pay_deadline
    rnd.pay_deadline = new_deadline
    db.flush()
    add_note(db, f"缴款期限调整：{plan.code}",
             f"办理员将第 {rnd.round_no} 轮缴款期限由 {old.isoformat()} 调整为 "
             f"{new_deadline.isoformat()}（演示用途）。",
             None, None)
    db.commit()
    db.refresh(rnd)
    return rnd


def set_registration_expected(db: Session, actor: Person, plan_id: int, new_expected) -> SubscriptionPlan:
    """演示支持：调整预期登记时间，用于演练“登记迟到”场景。"""
    plan = lock_plan(db, plan_id)
    if new_expected.tzinfo is None:
        from datetime import timezone

        new_expected = new_expected.replace(tzinfo=timezone.utc)
    old = plan.registration_expected_by
    plan.registration_expected_by = new_expected
    db.flush()
    add_note(db, f"预期登记时间调整：{plan.code}",
             f"办理员将预期登记时间由 {old.isoformat() if old else '未定'} 调整为 "
             f"{new_expected.isoformat()}（演示用途）；此后到达的回执将标记为迟到。",
             None, None)
    db.commit()
    db.refresh(plan)
    return plan


def withdraw_plan(db: Session, actor: Person, plan_id: int, reason: str) -> SubscriptionPlan:
    plan = lock_plan(db, plan_id)
    endpoint = "/api/subscriptions/handler/withdraw"
    payload = {"plan_id": plan_id, "reason": reason}
    if plan.status != PlanStatus.open:
        deny(db, endpoint, "PLAN_NOT_OPEN", f"方案 {plan.code} 状态为 {plan.status.value}",
             actor=actor, payload=payload)
    established = int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionAllocation.shares), 0)).where(
                SubscriptionAllocation.plan_id == plan.id,
                SubscriptionAllocation.status.in_(
                    (AllocationStatus.confirmed, AllocationStatus.registered)
                ),
            )
        )
    )
    if established > 0:
        deny(db, endpoint, "WITHDRAW_AFTER_CONFIRM",
             f"已有 {established} 份配额认购成立（已缴/已登记），方案不能再撤回；"
             f"只能在配额确认前撤回",
             actor=actor, payload=payload)

    now = utcnow()
    plan.status = PlanStatus.withdrawn
    plan.withdrawn_at = now
    plan.withdraw_reason = reason
    for rnd in db.scalars(
        select(SubscriptionRound).where(
            SubscriptionRound.plan_id == plan.id,
            SubscriptionRound.status == RoundStatus.collecting,
        )
    ).all():
        rnd.status = RoundStatus.closed

    # 未参与分配的申请：废止；已核实预缴全额转退款，未核实报送款作废
    pending_apps = list(
        db.scalars(
            select(SubscriptionApplication).where(
                SubscriptionApplication.plan_id == plan.id,
                SubscriptionApplication.status.in_(
                    (ApplicationStatus.submitted, ApplicationStatus.valid)
                ),
            )
        ).all()
    )
    for app in pending_apps:
        app.status = ApplicationStatus.withdrawn
        verified = _verified_sum(db, application_id=app.id)
        if verified > 0:
            db.add(
                SubscriptionRefund(
                    plan_id=plan.id, shareholder_id=app.shareholder_id, application_id=app.id,
                    amount=verified, reason="plan_withdrawn",
                    note="方案在配额确认前撤回，已核实预缴全额退回",
                )
            )
        for entry in db.scalars(
            select(SubscriptionCollection).where(
                SubscriptionCollection.application_id == app.id,
                SubscriptionCollection.status == CollectionStatus.reported,
            )
        ).all():
            entry.status = CollectionStatus.voided
            entry.note = "方案撤回，未核实报送款作废（未核实资金不入资金口径）"
        add_note(db, f"方案撤回，申请废止：{plan.code}",
                 f"方案在配额确认前撤回（{reason}），你的申请 {app.requested_shares} 份已废止；"
                 + (f"已核实预缴 {verified} 元已转退款（待发出）。" if verified > 0 else "无已核实预缴。"),
                 None, app.shareholder_id)

    # 后缴模式：待缴配额取消，已核实部分缴款转退款
    for allocation in db.scalars(
        select(SubscriptionAllocation).where(
            SubscriptionAllocation.plan_id == plan.id,
            SubscriptionAllocation.status == AllocationStatus.pending_payment,
        )
    ).all():
        allocation.status = AllocationStatus.cancelled
        allocation.resolved_at = now
        verified = _verified_sum(db, allocation_id=allocation.id)
        if verified > 0:
            db.add(
                SubscriptionRefund(
                    plan_id=plan.id, shareholder_id=allocation.shareholder_id,
                    allocation_id=allocation.id, amount=verified, reason="plan_withdrawn",
                    note="方案撤回，待缴配额取消，已核实缴款退回",
                )
            )
        for entry in db.scalars(
            select(SubscriptionCollection).where(
                SubscriptionCollection.allocation_id == allocation.id,
                SubscriptionCollection.status == CollectionStatus.reported,
            )
        ).all():
            entry.status = CollectionStatus.voided
            entry.note = "方案撤回，未核实报送款作废（未核实资金不入资金口径）"
        add_note(db, f"方案撤回，待缴配额取消：{plan.code}",
                 f"配额 #{allocation.id}（{allocation.shares} 份）随方案撤回取消；"
                 + (f"已核实缴款 {verified} 元已转退款。" if verified > 0 else ""),
                 None, allocation.shareholder_id)

    add_note(db, f"增发方案已撤回：{plan.code}",
             f"方案在配额确认前撤回：{reason}。未分配申请与待缴配额全部废止/取消，"
             f"已核实款项全部转入退款流程；未核实报送款作废，不入资金口径。",
             None, None)
    db.commit()
    db.refresh(plan)
    return plan


# ---------------------------------------------------------------- 办理员：退款状态机
def _get_refund(db: Session, refund_id: int) -> SubscriptionRefund:
    refund = db.get(SubscriptionRefund, refund_id)
    if refund is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "退款记录不存在")
    return refund


def issue_refund(db: Session, actor: Person, refund_id: int) -> SubscriptionRefund:
    refund = _get_refund(db, refund_id)
    plan = lock_plan(db, refund.plan_id)
    if refund.status != RefundStatus.pending:
        deny(db, "/api/subscriptions/handler/refunds/issue", "REFUND_NOT_PENDING",
             f"退款当前状态为 {refund.status.value}，只有待退可发出；重复发出会重复扣款，已拒绝",
             status.HTTP_409_CONFLICT, actor, payload={"refund_id": refund_id})
    refund.status = RefundStatus.issued
    refund.reference = _ref("REF")
    refund.issued_at = utcnow()
    db.flush()
    add_note(db, f"退款已发出：{plan.code}",
             f"你的退款 {refund.amount} 元已发出（虚构单号 {refund.reference}），等待回执确认。"
             f"回执确认前该笔仍计入退款台账，不会重复扣减。",
             None, refund.shareholder_id)
    db.commit()
    db.refresh(refund)
    return refund


def confirm_refund_receipt(db: Session, actor: Person, refund_id: int) -> SubscriptionRefund:
    refund = _get_refund(db, refund_id)
    plan = lock_plan(db, refund.plan_id)
    if refund.status != RefundStatus.issued:
        deny(db, "/api/subscriptions/handler/refunds/confirm-receipt", "REFUND_NOT_ISSUED",
             f"退款当前状态为 {refund.status.value}，只有已发出可确认回执",
             status.HTTP_409_CONFLICT, actor, payload={"refund_id": refund_id})
    refund.status = RefundStatus.receipt_confirmed
    refund.resolved_at = utcnow()
    db.flush()
    add_note(db, f"退款回执已确认：{plan.code}",
             f"你的退款 {refund.amount} 元回执已确认，退款完成。",
             None, refund.shareholder_id)
    db.commit()
    db.refresh(refund)
    return refund


def mark_refund_receipt_lost(db: Session, actor: Person, refund_id: int) -> SubscriptionRefund:
    refund = _get_refund(db, refund_id)
    plan = lock_plan(db, refund.plan_id)
    if refund.status != RefundStatus.issued:
        deny(db, "/api/subscriptions/handler/refunds/mark-lost", "REFUND_NOT_ISSUED",
             f"退款当前状态为 {refund.status.value}，只有已发出可标记回执丢失",
             status.HTTP_409_CONFLICT, actor, payload={"refund_id": refund_id})
    refund.status = RefundStatus.receipt_lost
    refund.resolved_at = utcnow()
    refund.note = (refund.note + "；" if refund.note else "") + \
        "回执丢失：状态未知，金额挂账不重复扣减，也不计入可再认购余额"
    db.flush()
    add_note(db, f"退款回执丢失：{plan.code}",
             f"你的退款 {refund.amount} 元（单号 {refund.reference}）回执丢失，状态未知。"
             f"该笔仍挂在退款台账只计一次，不会重复扣款，也不会转为可再认购余额；请等待办理员线下核查。",
             None, refund.shareholder_id)
    db.commit()
    db.refresh(refund)
    return refund


# ---------------------------------------------------------------- 办理员：登记回执
def record_registration(
    db: Session, actor: Person, allocation_id: int, receipt_no: str, note: str = ""
) -> RegistrationReceipt:
    allocation = db.get(SubscriptionAllocation, allocation_id)
    if allocation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "配额不存在")
    plan = lock_plan(db, allocation.plan_id)
    endpoint = "/api/subscriptions/handler/register"
    payload = {"allocation_id": allocation_id, "receipt_no": receipt_no}
    if allocation.status == AllocationStatus.registered:
        deny(db, endpoint, "ALREADY_REGISTERED",
             f"配额 #{allocation.id} 已登记（旧回执不得重复增加持有量）",
             status.HTTP_409_CONFLICT, actor, payload=payload)
    if allocation.status != AllocationStatus.confirmed:
        deny(db, endpoint, "ALLOCATION_NOT_CONFIRMED",
             f"配额当前状态为 {allocation.status.value}，须认购成立（已缴足）后才能登记",
             actor=actor, payload=payload)
    dup = db.scalar(
        select(RegistrationReceipt).where(RegistrationReceipt.receipt_no == receipt_no)
    )
    if dup is not None:
        deny(db, endpoint, "DUPLICATE_RECEIPT",
             f"登记回执号 {receipt_no} 已用于配额 #{dup.allocation_id}，"
             f"旧轮次回执不得再次入账增加持有量",
             status.HTTP_409_CONFLICT, actor, payload=payload)
    now = utcnow()
    expected = plan.registration_expected_by
    if expected is not None and expected.tzinfo is None:
        from datetime import timezone

        expected = expected.replace(tzinfo=timezone.utc)
    late = expected is not None and now > expected
    receipt = RegistrationReceipt(
        plan_id=plan.id, allocation_id=allocation.id, receipt_no=receipt_no,
        shares=allocation.shares, late=late,
        note=note or ("回执晚于预期登记时间到达（登记迟到）" if late else "虚构登记系统回执"),
    )
    db.add(receipt)
    db.flush()
    allocation.status = AllocationStatus.registered
    allocation.resolved_at = now
    db.add(
        SubscriptionHolding(
            person_id=allocation.shareholder_id, plan_id=plan.id,
            allocation_id=allocation.id, receipt_id=receipt.id, shares=allocation.shares,
        )
    )
    db.flush()
    add_note(db, f"登记完成，持有记录已更新：{plan.code}",
             f"配额 #{allocation.id}（{allocation.shares} 份）已取得登记回执 {receipt_no}"
             + ("（迟到回执）" if late else "")
             + "，持有记录已更新。本次会议登记日票额快照保持不变，不因新认购补票。",
             None, allocation.shareholder_id)
    db.commit()
    db.refresh(receipt)
    return receipt


# ---------------------------------------------------------------- 视图：资金守恒 / 计划总览 / 股东视角
def funds_overview(db: Session, plan_id: int) -> dict:
    plan = db.get(SubscriptionPlan, plan_id)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "增发方案不存在")
    collections = list(
        db.scalars(
            select(SubscriptionCollection).where(SubscriptionCollection.plan_id == plan_id)
        ).all()
    )
    verified = sum(c.amount for c in collections if c.status == CollectionStatus.verified)
    reported = sum(c.amount for c in collections if c.status == CollectionStatus.reported)
    voided = sum(c.amount for c in collections if c.status == CollectionStatus.voided)

    confirmed_net = int(
        db.scalar(
            select(func.coalesce(func.sum(SubscriptionAllocation.amount_due), 0)).where(
                SubscriptionAllocation.plan_id == plan_id,
                SubscriptionAllocation.status.in_(
                    (AllocationStatus.confirmed, AllocationStatus.registered)
                ),
            )
        )
    )
    refunds = list(
        db.scalars(select(SubscriptionRefund).where(SubscriptionRefund.plan_id == plan_id)).all()
    )
    refunds_total = sum(r.amount for r in refunds)
    refunds_by_status = {s.value: 0 for s in RefundStatus}
    for r in refunds:
        refunds_by_status[r.status.value] += r.amount

    # 在途待决：有效申请待分配的已核实预缴 + 待缴配额上的已核实缴款
    app_status = {a.id: a.status for a in db.scalars(
        select(SubscriptionApplication).where(SubscriptionApplication.plan_id == plan_id)).all()}
    alloc_status = {a.id: a.status for a in db.scalars(
        select(SubscriptionAllocation).where(SubscriptionAllocation.plan_id == plan_id)).all()}
    escrow = 0
    for c in collections:
        if c.status != CollectionStatus.verified:
            continue
        if c.purpose == "prepay" and app_status.get(c.application_id) == ApplicationStatus.valid:
            escrow += c.amount
        elif c.purpose == "payment" and alloc_status.get(c.allocation_id) == AllocationStatus.pending_payment:
            escrow += c.amount

    rhs = confirmed_net + refunds_total + escrow
    return {
        "plan_id": plan_id,
        "plan_code": plan.code,
        "currency": "元",
        "verified_collections": verified,
        "reported_collections": reported,
        "voided_collections": voided,
        "confirmed_net": confirmed_net,
        "refunds_total": refunds_total,
        "refunds_by_status": refunds_by_status,
        "escrow_pending": escrow,
        "conservation_lhs": verified,
        "conservation_rhs": rhs,
        "balanced": verified == rhs,
        "note": "已核实收款 = 认购成立净额 + 退款（含回执丢失的未知款）+ 在途待决款；"
                "未核实报送款与已作废款不计入口径；未知退款只计一次，不转为可再认购余额",
    }


def plan_totals(db: Session, plan_id: int) -> dict:
    plan = db.get(SubscriptionPlan, plan_id)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "增发方案不存在")
    rows = db.execute(
        select(SubscriptionAllocation.status, func.coalesce(func.sum(SubscriptionAllocation.shares), 0))
        .where(SubscriptionAllocation.plan_id == plan_id)
        .group_by(SubscriptionAllocation.status)
    ).all()
    by_status = {s.value: 0 for s in AllocationStatus}
    for st, total in rows:
        by_status[st.value] = int(total)
    remaining = plan.total_shares - sum(by_status[s.value] for s in STANDING_STATUSES)
    return {
        "total_shares": plan.total_shares,
        "pending_payment": by_status[AllocationStatus.pending_payment.value],
        "confirmed": by_status[AllocationStatus.confirmed.value],
        "registered": by_status[AllocationStatus.registered.value],
        "reclaimed": by_status[AllocationStatus.reclaimed.value],
        "cancelled": by_status[AllocationStatus.cancelled.value],
        "remaining": remaining,
    }


def _next_step_for_application(app: SubscriptionApplication, plan: SubscriptionPlan) -> str:
    if app.status == ApplicationStatus.submitted:
        return "预缴已报送，等待办理员核实；网络返回成功不代表资金已入账"
    if app.status == ApplicationStatus.valid:
        return "申请有效，等待办理员完成本轮配额分配"
    if app.status == ApplicationStatus.expired:
        return "预缴未及时核实，本轮未参与分配；未核实报送款已作废，可在新轮次重新申请"
    if app.status == ApplicationStatus.withdrawn:
        return "方案已撤回，已核实款项将进入退款流程，请留意退款台账"
    return "已参与分配，请查看配额状态"


def _next_step_for_allocation(
    allocation: SubscriptionAllocation, plan: SubscriptionPlan, paid: int, deadline
) -> str:
    if allocation.status == AllocationStatus.pending_payment:
        left = allocation.amount_due - paid
        return (f"待缴配额：应缴 {allocation.amount_due} 元，已核实 {paid} 元，还需 {left} 元；"
                f"缴款期限 {deadline or '待定'}，逾期未缴足将回收配额")
    if allocation.status == AllocationStatus.confirmed:
        return "认购成立（已缴足），等待登记回执；取得回执前持有记录不更新"
    if allocation.status == AllocationStatus.registered:
        return "已登记，持有记录已更新；本次会议登记日票额快照不受影响"
    if allocation.status == AllocationStatus.reclaimed:
        return "逾期未缴足，配额已回收；已核实缴款（如有）已转退款，回收份额只进新轮次"
    return "配额已随方案撤回取消；已核实缴款（如有）已转退款"


def shareholder_overview(db: Session, person: Person) -> dict:
    applications = list(
        db.scalars(
            select(SubscriptionApplication)
            .where(SubscriptionApplication.shareholder_id == person.id)
            .order_by(SubscriptionApplication.id)
        ).all()
    )
    plan_ids = {a.plan_id for a in applications}
    allocations = list(
        db.scalars(
            select(SubscriptionAllocation)
            .where(SubscriptionAllocation.shareholder_id == person.id)
            .order_by(SubscriptionAllocation.id)
        ).all()
    )
    plan_ids |= {a.plan_id for a in allocations}
    plans = {p.id: p for p in db.scalars(
        select(SubscriptionPlan).where(SubscriptionPlan.id.in_(plan_ids or {0}))).all()}
    rounds = {r.id: r for r in db.scalars(
        select(SubscriptionRound).where(SubscriptionRound.plan_id.in_(plan_ids or {0}))).all()}

    paid_map = {}
    for allocation in allocations:
        paid_map[allocation.id] = _verified_sum(db, allocation_id=allocation.id)

    collections = list(
        db.scalars(
            select(SubscriptionCollection)
            .where(SubscriptionCollection.shareholder_id == person.id)
            .order_by(SubscriptionCollection.id)
        ).all()
    )
    refunds = list(
        db.scalars(
            select(SubscriptionRefund)
            .where(SubscriptionRefund.shareholder_id == person.id)
            .order_by(SubscriptionRefund.id)
        ).all()
    )
    holdings = list(
        db.scalars(
            select(SubscriptionHolding)
            .where(SubscriptionHolding.person_id == person.id)
            .order_by(SubscriptionHolding.id)
        ).all()
    )
    receipts = {r.id: r for r in db.scalars(select(RegistrationReceipt)).all()}

    refund_step = {
        RefundStatus.pending: "退款待办理员发出",
        RefundStatus.issued: "退款已发出，待回执确认；未确认前仍挂退款台账",
        RefundStatus.receipt_confirmed: "退款回执已确认，退款完成",
        RefundStatus.receipt_lost: "回执丢失状态未知：金额挂账不重复扣减，不计入可再认购余额，等待办理员核查",
    }
    return {
        "applications": [
            {
                "id": a.id,
                "plan_id": a.plan_id,
                "plan_code": plans[a.plan_id].code,
                "round_no": rounds[a.round_id].round_no,
                "requested_shares": a.requested_shares,
                "declared_cap": a.declared_cap,
                "status": a.status.value,
                "next_step": _next_step_for_application(a, plans[a.plan_id]),
                "created_at": a.created_at,
            }
            for a in applications
        ],
        "allocations": [
            {
                "id": al.id,
                "plan_id": al.plan_id,
                "plan_code": plans[al.plan_id].code,
                "round_no": rounds[al.round_id].round_no,
                "shares": al.shares,
                "amount_due": al.amount_due,
                "paid_verified": paid_map[al.id],
                "status": al.status.value,
                "pay_deadline": rounds[al.round_id].pay_deadline,
                "next_step": _next_step_for_allocation(
                    al, plans[al.plan_id], paid_map[al.id], rounds[al.round_id].pay_deadline
                ),
                "created_at": al.created_at,
            }
            for al in allocations
        ],
        "collections": [
            {
                "id": c.id,
                "plan_code": plans[c.plan_id].code if c.plan_id in plans else "",
                "purpose": c.purpose,
                "amount": c.amount,
                "status": c.status.value,
                "reference": c.reference,
                "note": c.note,
                "created_at": c.created_at,
            }
            for c in collections
        ],
        "refunds": [
            {
                "id": r.id,
                "plan_code": plans[r.plan_id].code if r.plan_id in plans else "",
                "amount": r.amount,
                "reason": r.reason,
                "status": r.status.value,
                "reference": r.reference,
                "note": r.note,
                "next_step": refund_step[r.status],
                "created_at": r.created_at,
            }
            for r in refunds
        ],
        "holdings": [
            {
                "id": h.id,
                "plan_code": plans[h.plan_id].code if h.plan_id in plans else "",
                "shares": h.shares,
                "receipt_no": receipts[h.receipt_id].receipt_no if h.receipt_id in receipts else "",
                "late": receipts[h.receipt_id].late if h.receipt_id in receipts else False,
                "registered_at": h.registered_at,
            }
            for h in holdings
        ],
    }
