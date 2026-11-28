"""股东会议案表决应用的持久化模型（全部为虚构演示数据）。"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PersonRole(str, enum.Enum):
    shareholder = "shareholder"
    proxy = "proxy"
    secretary = "secretary"
    auditor = "auditor"
    handler = "handler"  # 增发认购办理员


class ProposalStatus(str, enum.Enum):
    open = "open"          # 投票进行中
    sealed = "sealed"      # 截止封存，不可回写


class DelegationStatus(str, enum.Enum):
    pending = "pending"      # 已起草，待股东确认
    confirmed = "confirmed"  # 股东确认，当前有效
    revoked = "revoked"      # 股东已撤回


class CredentialStatus(str, enum.Enum):
    issued = "issued"
    voided = "voided"


class BallotChoice(str, enum.Enum):
    FOR = "for"
    AGAINST = "against"
    ABSTAIN = "abstain"


class VoteMode(str, enum.Enum):
    credential = "credential"  # 预签份额投票凭据
    online = "online"          # 在线核验当前有效委托关系


class VoteStatus(str, enum.Enum):
    active = "active"                # 当前有效
    withdrawn = "withdrawn"          # 因委托撤回而退出有效集合
    late_rejected = "late_rejected"  # 截止后晚到，未进入有效集合


class ReviewStatus(str, enum.Enum):
    open = "open"
    resolved = "resolved"


class Person(Base):
    __tablename__ = "persons"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64))
    role: Mapped[PersonRole] = mapped_column(Enum(PersonRole, name="person_role"))
    # 演示登录口令（明文仅用于虚构模拟，不代表真实认证方案）
    demo_password: Mapped[str] = mapped_column(String(64), default="demo123")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RegisterEntry(Base):
    """登记日固定的有权份额；登记日后交易不改变本次额度。"""

    __tablename__ = "register_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), unique=True)
    share_class: Mapped[str] = mapped_column(String(16), default="ordinary")
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares >= 0"))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[Person] = relationship()


class Proposal(Base):
    __tablename__ = "proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    # 有权类别（虚构章程：只允许 ordinary 类别，另以 R2 演示限制）
    eligible_classes: Mapped[str] = mapped_column(String(128), default="ordinary")
    # 虚构通过标准：赞成严格超过参与有权票的一半
    pass_rule: Mapped[str] = mapped_column(String(128), default="for_gt_half_of_participating")
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[ProposalStatus] = mapped_column(
        Enum(ProposalStatus, name="proposal_status"), default=ProposalStatus.open
    )
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RecusalEntry(Base):
    """议案回避名单（按份额回避），带版本号；秘书可在截止前调整。"""

    __tablename__ = "recusal_entries"
    __table_args__ = (UniqueConstraint("proposal_id", "person_id", name="uq_recusal_proposal_person"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares >= 0"))
    reason: Mapped[str] = mapped_column(String(255), default="关联交易回避（虚构）")
    version: Mapped[int] = mapped_column(Integer, default=1)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    person: Mapped[Person] = relationship()


class RecusalChangeLog(Base):
    __tablename__ = "recusal_change_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    old_version: Mapped[int] = mapped_column(Integer)
    new_version: Mapped[int] = mapped_column(Integer)
    change_json: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Attendance(Base):
    """秘书核准的出席范围；未出席份额不伪作弃权，也不进分母。"""

    __tablename__ = "attendances"
    __table_args__ = (UniqueConstraint("proposal_id", "person_id", name="uq_attendance_proposal_person"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    approved_by: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Delegation(Base):
    """按议案、按份额的部分委托；不可转委托，不可跨议案拼接。"""

    __tablename__ = "delegations"
    __table_args__ = (
        UniqueConstraint("proposal_id", "shareholder_id", "proxy_id", name="uq_delegation_triple"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    proxy_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares > 0"))
    status: Mapped[DelegationStatus] = mapped_column(
        Enum(DelegationStatus, name="delegation_status"), default=DelegationStatus.pending
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    shareholder: Mapped[Person] = relationship(foreign_keys=[shareholder_id])
    proxy: Mapped[Person] = relationship(foreign_keys=[proxy_id])


class VoteCredential(Base):
    """预签份额投票凭据：按议案把可用份额拆成持票人可控的令牌。"""

    __tablename__ = "vote_credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    holder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), comment="持票人：股东本人或代理人")
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares > 0"))
    status: Mapped[CredentialStatus] = mapped_column(
        Enum(CredentialStatus, name="credential_status"), default=CredentialStatus.issued
    )
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Ballot(Base):
    """一次投票提交；凭据票与在线票统一落表，旧票保留并标记退出原因。"""

    __tablename__ = "ballots"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True, comment="份额归属股东")
    voter_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True, comment="实际投票人")
    credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("vote_credentials.id"), unique=True, nullable=True
    )
    delegation_id: Mapped[int | None] = mapped_column(ForeignKey("delegations.id"), nullable=True)
    mode: Mapped[VoteMode] = mapped_column(Enum(VoteMode, name="vote_mode"))
    choice: Mapped[BallotChoice] = mapped_column(Enum(BallotChoice, name="ballot_choice"))
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares > 0"))
    status: Mapped[VoteStatus] = mapped_column(
        Enum(VoteStatus, name="vote_status"), default=VoteStatus.active, index=True
    )
    rejected_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VoteLedger(Base):
    """每股（归属股东维度）在每议案的当前有效占用，唯一约束兜底防双花。"""

    __tablename__ = "vote_ledger"
    __table_args__ = (
        UniqueConstraint("proposal_id", "voter_id", "shareholder_id", name="uq_ledger_triple"),
        CheckConstraint("used_shares >= 0", name="ck_ledger_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    voter_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), comment="占用方：本人或代理人")
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), comment="份额归属股东")
    used_shares: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TallyVersion(Base):
    """计票版本：每次有效集合变化或封存都留一版快照。"""

    __tablename__ = "tally_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(64))
    snapshot_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("proposal_id", "version", name="uq_tally_proposal_version"),)


class ReviewCase(Base):
    """截止后的复核案件：只能记录与答复，不能回写封存结果。"""

    __tablename__ = "review_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposals.id"), index=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text)
    status: Mapped[ReviewStatus] = mapped_column(
        Enum(ReviewStatus, name="review_status"), default=ReviewStatus.open
    )
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HandlingNote(Base):
    """每方可见的办理说明；recipient 为空表示全场可见。"""

    __tablename__ = "handling_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("proposals.id"), nullable=True, index=True)
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DenialEvent(Base):
    """每次被拒都留痕：接口、载荷、原因代码与明细。"""

    __tablename__ = "denial_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("proposals.id"), nullable=True, index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"), nullable=True)
    endpoint: Mapped[str] = mapped_column(String(128))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    reason_detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ================================================================ 增发认购（虚构）
# 股东会批准增发方案后的认购办理：申请 → 配额 → 缴款核实 → 登记回执 → 持有记录。
# 不连接真实证券、银行或登记系统；金额为整数元，全部为虚构台账。


class PlanMode(str, enum.Enum):
    prepay = "prepay"        # 预缴退差：申请即全额预缴，配额确认后退差额
    pay_after = "pay_after"  # 先配后缴：先给待缴配额，缴款核实足额后认购成立


class PlanStatus(str, enum.Enum):
    open = "open"            # 办理中（收申请/分配/缴款/登记）
    withdrawn = "withdrawn"  # 配额确认前方案撤回
    closed = "closed"        # 办理结束


class RoundStatus(str, enum.Enum):
    collecting = "collecting"  # 收取本轮申请
    allocated = "allocated"    # 本轮已分配，有效申请与规则已固定
    closed = "closed"          # 方案撤回时关闭未分配的轮次


class ApplicationStatus(str, enum.Enum):
    submitted = "submitted"  # 已提交，预缴款待办理员核实（仅预缴模式）
    valid = "valid"          # 有效申请（预缴已核实 / 后缴模式提交即有效）
    allocated = "allocated"  # 已参与本轮分配并生成配额
    expired = "expired"      # 分配时预缴仍未核实，本轮失效
    withdrawn = "withdrawn"  # 方案撤回，申请废止


class AllocationStatus(str, enum.Enum):
    pending_payment = "pending_payment"  # 待缴配额（后缴模式）
    confirmed = "confirmed"              # 认购成立（缴款核实足额 / 预缴覆盖）
    registered = "registered"            # 已取得登记回执，持有记录已更新
    reclaimed = "reclaimed"              # 逾期未缴足，配额回收
    cancelled = "cancelled"              # 方案撤回取消


class CollectionStatus(str, enum.Enum):
    reported = "reported"    # 已报送（网络返回成功 ≠ 资金已核实）
    verified = "verified"    # 办理员已核实入账
    voided = "voided"        # 未核实即失效（逾期回收/方案撤回），不入资金口径


class RefundStatus(str, enum.Enum):
    pending = "pending"                    # 待退
    issued = "issued"                      # 退款已发出，待回执
    receipt_confirmed = "receipt_confirmed"  # 回执确认，退款完成
    receipt_lost = "receipt_lost"          # 回执丢失：状态未知，挂账不重复扣


class SubscriptionPlan(Base):
    """股东会已批准的虚构增发方案。"""

    __tablename__ = "subscription_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[PlanMode] = mapped_column(Enum(PlanMode, name="plan_mode"))
    total_shares: Mapped[int] = mapped_column(Integer, CheckConstraint("total_shares > 0"))
    price_per_share: Mapped[int] = mapped_column(Integer, CheckConstraint("price_per_share > 0"))
    status: Mapped[PlanStatus] = mapped_column(
        Enum(PlanStatus, name="plan_status"), default=PlanStatus.open
    )
    approved_ref: Mapped[str] = mapped_column(String(64), default="")  # 虚构股东会批准文号
    # 后缴模式：每轮分配后的缴款期限（秒）；登记预期时间仅用于标记“登记迟到”
    pay_window_seconds: Mapped[int] = mapped_column(Integer, default=300)
    registration_expected_by: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdraw_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class SubscriptionRound(Base):
    """认购轮次：每轮的有效申请与分配规则在分配时固定，回收份额只进入后续新轮次。"""

    __tablename__ = "subscription_rounds"
    __table_args__ = (UniqueConstraint("plan_id", "round_no", name="uq_round_plan_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    round_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[RoundStatus] = mapped_column(
        Enum(RoundStatus, name="round_status"), default=RoundStatus.collecting
    )
    available_shares: Mapped[int] = mapped_column(Integer, CheckConstraint("available_shares >= 0"))
    rule_text: Mapped[str] = mapped_column(Text, default="")  # 本轮固定分配规则快照
    allocation_json: Mapped[str] = mapped_column(Text, default="")  # 分配过程留痕（分数/余数/编号）
    pay_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    allocated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SubscriptionEligibility(Base):
    """随题给出的资格名册：只有在册股东可申报。"""

    __tablename__ = "subscription_eligibility"
    __table_args__ = (UniqueConstraint("plan_id", "person_id", name="uq_eligibility_plan_person"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    note: Mapped[str] = mapped_column(String(255), default="合格股东（虚构名册）")

    person: Mapped[Person] = relationship()


class SubscriptionApplication(Base):
    """认购申请：申报明确上限；同一股东每轮至多一份申请（唯一约束兜底）。"""

    __tablename__ = "subscription_applications"
    __table_args__ = (
        UniqueConstraint("round_id", "shareholder_id", name="uq_application_round_shareholder"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("subscription_rounds.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    requested_shares: Mapped[int] = mapped_column(Integer, CheckConstraint("requested_shares > 0"))
    declared_cap: Mapped[int] = mapped_column(Integer, CheckConstraint("declared_cap > 0"))
    status: Mapped[ApplicationStatus] = mapped_column(
        Enum(ApplicationStatus, name="application_status"), default=ApplicationStatus.submitted
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    shareholder: Mapped[Person] = relationship()


class SubscriptionAllocation(Base):
    """配额：一次分配给一份申请的整数份；状态机见 AllocationStatus。"""

    __tablename__ = "subscription_allocations"
    __table_args__ = (UniqueConstraint("application_id", name="uq_allocation_application"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("subscription_rounds.id"), index=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("subscription_applications.id"))
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares >= 0"))
    amount_due: Mapped[int] = mapped_column(Integer, CheckConstraint("amount_due >= 0"))
    status: Mapped[AllocationStatus] = mapped_column(
        Enum(AllocationStatus, name="allocation_status"), default=AllocationStatus.pending_payment
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    shareholder: Mapped[Person] = relationship()


class SubscriptionCollection(Base):
    """收款台账：报送（reported）与核实（verified）分离，网络返回成功不算已核实。"""

    __tablename__ = "subscription_collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    application_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscription_applications.id"), nullable=True
    )
    allocation_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscription_allocations.id"), nullable=True, index=True
    )
    purpose: Mapped[str] = mapped_column(String(16))  # prepay=预缴 / payment=后缴缴款
    amount: Mapped[int] = mapped_column(Integer, CheckConstraint("amount > 0"))
    status: Mapped[CollectionStatus] = mapped_column(
        Enum(CollectionStatus, name="collection_status"), default=CollectionStatus.reported
    )
    reference: Mapped[str] = mapped_column(String(64), default="")  # 虚构流水号
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SubscriptionRefund(Base):
    """退款台账：回执丢失置 receipt_lost 后仍只计一次，不重复扣、不转为可认购余额。"""

    __tablename__ = "subscription_refunds"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    shareholder_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    allocation_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscription_allocations.id"), nullable=True, index=True
    )
    application_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscription_applications.id"), nullable=True
    )
    amount: Mapped[int] = mapped_column(Integer, CheckConstraint("amount > 0"))
    reason: Mapped[str] = mapped_column(String(32))
    # prepay_difference=预缴退差 / plan_withdrawn=方案撤回 / reclaimed_partial=回收时已缴部分
    status: Mapped[RefundStatus] = mapped_column(
        Enum(RefundStatus, name="refund_status"), default=RefundStatus.pending
    )
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 虚构退款单号
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RegistrationReceipt(Base):
    """虚构登记系统回执：取得回执才更新持有记录；回执号唯一防重复登记。"""

    __tablename__ = "registration_receipts"
    __table_args__ = (
        UniqueConstraint("allocation_id", name="uq_receipt_allocation"),
        UniqueConstraint("receipt_no", name="uq_receipt_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("subscription_allocations.id"))
    receipt_no: Mapped[str] = mapped_column(String(64))
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares > 0"))
    late: Mapped[bool] = mapped_column(Boolean, default=False)  # 晚于预期登记时间到达
    note: Mapped[str] = mapped_column(String(255), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SubscriptionHolding(Base):
    """认购持有记录：仅在登记回执入账时生成；allocation 唯一兜底，旧回执不双增。"""

    __tablename__ = "subscription_holdings"
    __table_args__ = (
        UniqueConstraint("allocation_id", name="uq_holding_allocation"),
        UniqueConstraint("receipt_id", name="uq_holding_receipt"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("subscription_allocations.id"))
    receipt_id: Mapped[int] = mapped_column(ForeignKey("registration_receipts.id"))
    shares: Mapped[int] = mapped_column(Integer, CheckConstraint("shares > 0"))
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
