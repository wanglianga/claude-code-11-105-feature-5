"""API 请求/响应模式。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from .models import BallotChoice, CredentialStatus, DelegationStatus, ProposalStatus, VoteMode, VoteStatus


# ---------- 认证 ----------
class LoginIn(BaseModel):
    code: str
    password: str


class PersonOut(BaseModel):
    id: int
    code: str
    name: str
    role: str

    model_config = {"from_attributes": True}


class LoginOut(BaseModel):
    token: str
    person: PersonOut


# ---------- 名册 / 议案 ----------
class RegisterOut(BaseModel):
    person: PersonOut
    share_class: str
    shares: int

    model_config = {"from_attributes": True}


class RecusalOut(BaseModel):
    id: int
    person_id: int
    person_code: str
    person_name: str
    shares: int
    reason: str
    version: int
    effective_at: datetime


class ProposalOut(BaseModel):
    id: int
    code: str
    title: str
    detail: str
    eligible_classes: str
    pass_rule: str
    deadline: datetime
    status: ProposalStatus
    sealed_at: datetime | None = None


# ---------- 委托 ----------
class DelegationCreateIn(BaseModel):
    proposal_id: int
    proxy_code: str = Field(min_length=1)
    shares: int = Field(gt=0)


class DelegationConfirmIn(BaseModel):
    delegation_id: int


class DelegationOut(BaseModel):
    id: int
    proposal_id: int
    shareholder: PersonOut
    proxy: PersonOut
    shares: int
    status: DelegationStatus
    confirmed_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------- 凭据 ----------
class CredentialIssueIn(BaseModel):
    proposal_id: int
    # 每份凭据的持票人与份额；本人凭据 holder_code 填本人 code
    holder_code: str
    shares: int = Field(gt=0)


class CredentialOut(BaseModel):
    id: int
    token: str
    proposal_id: int
    shareholder_id: int
    holder_id: int
    holder_name: str
    shares: int
    status: CredentialStatus
    voided_at: datetime | None
    void_reason: str | None
    created_at: datetime


class CredentialVoidIn(BaseModel):
    credential_id: int
    reason: str = "委托撤回/份额调整，凭据作废重发"


# ---------- 投票 ----------
class CredentialVoteIn(BaseModel):
    token: str
    choice: BallotChoice


class OnlineVoteIn(BaseModel):
    proposal_id: int
    shareholder_code: str = Field(description="份额归属股东；本人投票填本人 code，代理填委托人 code")
    choice: BallotChoice
    shares: int = Field(gt=0)


class BallotOut(BaseModel):
    id: int
    proposal_id: int
    shareholder_id: int
    voter_id: int
    credential_id: int | None
    delegation_id: int | None
    mode: VoteMode
    choice: BallotChoice
    shares: int
    status: VoteStatus
    rejected_reason: str | None
    submitted_at: datetime
    resolved_at: datetime | None

    model_config = {"from_attributes": True}


# ---------- 计票 / 复核 ----------
class TallySnapshot(BaseModel):
    proposal_id: int
    version: int
    trigger: str
    status: ProposalStatus
    eligible_total: int = Field(description="有权总份额（登记名册，按类别）")
    recused_shares: int = Field(description="回避份额（不计分母）")
    absent_shares: int = Field(description="未出席份额（不伪作弃权，不计分母）")
    attending_base: int = Field(description="出席分母 = 有权-回避-未出席")
    active_shares: int = Field(description="当前有效票份额合计")
    for_shares: int
    against_shares: int
    abstain_shares: int
    participating_shares: int = Field(description="参与有权票：有效票（含弃权）合计")
    passed: bool | None
    rule: str
    generated_at: datetime


class TallyVersionOut(BaseModel):
    id: int
    version: int
    trigger: str
    snapshot: TallySnapshot
    created_at: datetime


class SealIn(BaseModel):
    proposal_id: int


class DeadlineAdjustIn(BaseModel):
    proposal_id: int
    new_deadline: datetime = Field(description="ISO8601，带时区")


class ReviewCreateIn(BaseModel):
    proposal_id: int
    title: str = Field(min_length=1, max_length=200)
    detail: str


class ReviewResolveIn(BaseModel):
    case_id: int
    resolution: str = Field(min_length=1)


class ReviewOut(BaseModel):
    id: int
    proposal_id: int
    requester_id: int
    title: str
    detail: str
    status: str
    resolution: str | None
    created_at: datetime
    resolved_at: datetime | None

    model_config = {"from_attributes": True}


# ---------- 回避调整 / 出席 ----------
class RecusalUpsertIn(BaseModel):
    proposal_id: int
    person_code: str
    shares: int = Field(ge=0)
    reason: str | None = None


class RecusalRemoveIn(BaseModel):
    proposal_id: int
    person_code: str


class AttendanceApproveIn(BaseModel):
    proposal_id: int
    person_codes: list[str]


# ---------- 办理说明 / 拒绝事件 ----------
class NoteOut(BaseModel):
    id: int
    proposal_id: int | None
    recipient_id: int | None
    title: str
    body: str
    created_at: datetime

    model_config = {"from_attributes": True}


class DenialOut(BaseModel):
    id: int
    proposal_id: int | None
    actor_id: int | None
    endpoint: str
    payload_json: str
    reason_code: str
    reason_detail: str
    created_at: datetime

    model_config = {"from_attributes": True}


class AvailableShareOut(BaseModel):
    """某股东在某议案下的份额视图。"""

    proposal_id: int
    shareholder_id: int
    register_shares: int
    recused_shares: int
    attending: bool
    delegated_confirmed: int
    self_available: int
    proxy_available_breakdown: list[dict]
    self_used: int
    proxy_used_breakdown: list[dict]


# ---------- 增发认购（虚构） ----------
class PlanOut(BaseModel):
    id: int
    code: str
    title: str
    detail: str
    mode: str
    total_shares: int
    price_per_share: int
    status: str
    approved_ref: str
    pay_window_seconds: int
    registration_expected_by: datetime | None
    created_at: datetime
    withdrawn_at: datetime | None
    withdraw_reason: str | None

    model_config = {"from_attributes": True}


class RoundOut(BaseModel):
    id: int
    plan_id: int
    round_no: int
    status: str
    available_shares: int
    rule_text: str
    pay_deadline: datetime | None
    created_at: datetime
    allocated_at: datetime | None

    model_config = {"from_attributes": True}


class ApplicationCreateIn(BaseModel):
    plan_id: int
    requested_shares: int = Field(gt=0)
    declared_cap: int = Field(gt=0, description="本人申报的明确上限（份），首次申报后固定")


class PaymentCreateIn(BaseModel):
    allocation_id: int
    amount: int = Field(gt=0, description="本次缴款（元，整数）")


class VerifyCollectionIn(BaseModel):
    collection_id: int


class AllocateIn(BaseModel):
    round_id: int


class OpenRoundIn(BaseModel):
    plan_id: int


class ReclaimIn(BaseModel):
    round_id: int


class PayDeadlineIn(BaseModel):
    round_id: int
    new_deadline: datetime = Field(description="ISO8601，带时区（演示用途）")


class RegistrationExpectedIn(BaseModel):
    plan_id: int
    new_expected: datetime = Field(description="ISO8601，带时区（演示用途）")


class WithdrawIn(BaseModel):
    plan_id: int
    reason: str = Field(min_length=1, max_length=255)


class RefundActionIn(BaseModel):
    refund_id: int


class RegisterReceiptIn(BaseModel):
    allocation_id: int
    receipt_no: str = Field(min_length=1, max_length=64)
    note: str = ""
