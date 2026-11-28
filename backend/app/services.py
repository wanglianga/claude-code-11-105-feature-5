"""核心领域服务：权利表达、双路投票协议、撤回/回避重平衡与计票版本。

并发控制：所有写操作先对议案行加 `FOR UPDATE` 行锁，把同一议案的变更串行化；
vote_ledger 的唯一约束再做兜底，确保本人与代理不可能重复投同一份额。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    Attendance,
    Ballot,
    BallotChoice,
    CredentialStatus,
    Delegation,
    DelegationStatus,
    DenialEvent,
    HandlingNote,
    Person,
    Proposal,
    ProposalStatus,
    RecusalChangeLog,
    RecusalEntry,
    RegisterEntry,
    ReviewCase,
    TallyVersion,
    VoteCredential,
    VoteLedger,
    VoteMode,
    VoteStatus,
    utcnow,
)

CRED_TOKEN_SECRET = b"fictional-credential-secret-2026"


# ---------------------------------------------------------------- 基础工具
def lock_proposal(db: Session, proposal_id: int) -> Proposal:
    proposal = db.scalar(select(Proposal).where(Proposal.id == proposal_id).with_for_update())
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "议案不存在")
    return proposal


def log_denial(
    db: Session,
    endpoint: str,
    reason_code: str,
    reason_detail: str,
    actor: Person | None = None,
    proposal: Proposal | None = None,
    payload: dict | None = None,
) -> None:
    db.add(
        DenialEvent(
            proposal_id=proposal.id if proposal else None,
            actor_id=actor.id if actor else None,
            endpoint=endpoint,
            payload_json=json.dumps(payload or {}, ensure_ascii=False, default=str),
            reason_code=reason_code,
            reason_detail=reason_detail,
        )
    )


def deny(
    db: Session,
    endpoint: str,
    reason_code: str,
    reason_detail: str,
    http_status: int = status.HTTP_400_BAD_REQUEST,
    actor: Person | None = None,
    proposal: Proposal | None = None,
    payload: dict | None = None,
) -> None:
    log_denial(db, endpoint, reason_code, reason_detail, actor, proposal, payload)
    db.commit()
    raise HTTPException(http_status, f"[{reason_code}] {reason_detail}")


def add_note(
    db: Session,
    title: str,
    body: str,
    proposal_id: int | None = None,
    recipient_id: int | None = None,
) -> None:
    db.add(
        HandlingNote(proposal_id=proposal_id, recipient_id=recipient_id, title=title, body=body)
    )


def is_due(proposal: Proposal, at: datetime | None = None) -> bool:
    moment = at or utcnow()
    deadline = proposal.deadline
    if deadline.tzinfo is None:
        from datetime import timezone

        deadline = deadline.replace(tzinfo=timezone.utc)
    return moment >= deadline


def ensure_seal_if_due(db: Session, proposal: Proposal) -> bool:
    """惰性封存：截止后第一次读取/操作即封存并定格快照。"""
    if proposal.status == ProposalStatus.open and is_due(proposal):
        proposal.status = ProposalStatus.sealed
        proposal.sealed_at = utcnow()
        db.flush()
        snapshot_tally(db, proposal, trigger="sealed")
        add_note(
            db,
            "议案已截止封存",
            f"{proposal.code} 已于 {proposal.sealed_at.isoformat()} 截止封存，此后仅可提出复核案件，不能回写原封存。",
            proposal_id=proposal.id,
        )
        db.flush()
        return True
    return False


# ---------------------------------------------------------------- 权利视图
def _eligible_class_list(proposal: Proposal) -> list[str]:
    return [c.strip() for c in proposal.eligible_classes.split(",") if c.strip()]


def get_register(db: Session, person_id: int) -> RegisterEntry | None:
    return db.scalar(select(RegisterEntry).where(RegisterEntry.person_id == person_id))


def recusal_map(db: Session, proposal_id: int) -> dict[int, int]:
    rows = db.scalars(select(RecusalEntry).where(RecusalEntry.proposal_id == proposal_id)).all()
    return {r.person_id: r.shares for r in rows}


def attending_set(db: Session, proposal_id: int) -> set[int]:
    return set(
        db.scalars(select(Attendance.person_id).where(Attendance.proposal_id == proposal_id)).all()
    )


def effective_power(
    register: RegisterEntry | None, recused: int, attending: bool
) -> int:
    if register is None or not attending:
        return 0
    return max(0, register.shares - max(0, recused))


def confirmed_delegations(db: Session, proposal_id: int, shareholder_id: int) -> list[Delegation]:
    return list(
        db.scalars(
            select(Delegation).where(
                Delegation.proposal_id == proposal_id,
                Delegation.shareholder_id == shareholder_id,
                Delegation.status == DelegationStatus.confirmed,
            )
        ).all()
    )


def _ledger_row(db: Session, proposal_id: int, voter_id: int, shareholder_id: int,
                for_update: bool = True) -> VoteLedger | None:
    stmt = select(VoteLedger).where(
        VoteLedger.proposal_id == proposal_id,
        VoteLedger.voter_id == voter_id,
        VoteLedger.shareholder_id == shareholder_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _ledger_used(db: Session, proposal_id: int, voter_id: int, shareholder_id: int) -> int:
    row = _ledger_row(db, proposal_id, voter_id, shareholder_id, for_update=False)
    return row.used_shares if row else 0


def _apply_ledger(db: Session, proposal_id: int, voter_id: int, shareholder_id: int,
                  delta: int) -> VoteLedger:
    row = _ledger_row(db, proposal_id, voter_id, shareholder_id)
    if row is None:
        row = VoteLedger(
            proposal_id=proposal_id, voter_id=voter_id, shareholder_id=shareholder_id,
            used_shares=0,
        )
        db.add(row)
        db.flush()
        # 插入后重新加锁，保证并发下唯一约束与计数一致
        row = _ledger_row(db, proposal_id, voter_id, shareholder_id)
    row.used_shares += delta
    if row.used_shares < 0:
        raise RuntimeError("账本占用出现负数，协议不变量被破坏")
    db.flush()
    return row


def _credential_spent(db: Session, credential_id: int) -> bool:
    return db.scalar(
        select(func.count(Ballot.id)).where(Ballot.credential_id == credential_id)
    ) > 0


def eligibility_or_deny(
    db: Session, proposal: Proposal, person: Person, endpoint: str, payload: dict
) -> tuple[RegisterEntry, int, bool, int]:
    """返回 (名册行, 回避份额, 是否出席, 有效份额)；无权时记录拒绝并抛错。"""
    register = get_register(db, person.id)
    if register is None or register.share_class not in _eligible_class_list(proposal):
        deny(
            db, endpoint, "CLASS_NOT_ELIGIBLE",
            f"{person.code} 的类别 {register.share_class if register else '无名册'} 不在议案有权类别 "
            f"{proposal.eligible_classes} 内",
            actor=person, proposal=proposal, payload=payload,
        )
    recused = recusal_map(db, proposal.id).get(person.id, 0)
    attending = person.id in attending_set(db, proposal.id)
    if not attending:
        deny(
            db, endpoint, "NOT_ATTENDING",
            f"{person.code} 未经秘书核准出席 {proposal.code}，未出席份额不伪作弃权、不计分母",
            http_status=status.HTTP_403_FORBIDDEN,
            actor=person, proposal=proposal, payload=payload,
        )
    power = effective_power(register, recused, attending)
    if power <= 0:
        deny(
            db, endpoint, "FULLY_RECUSAL",
            f"{person.code} 在 {proposal.code} 的份额已全部回避，无可用表决权",
            actor=person, proposal=proposal, payload=payload,
        )
    return register, recused, attending, power


# ---------------------------------------------------------------- 计票快照
def snapshot_tally(db: Session, proposal: Proposal, trigger: str) -> dict:
    recusals = recusal_map(db, proposal.id)
    attending = attending_set(db, proposal.id)
    registers = {r.person_id: r for r in db.scalars(select(RegisterEntry)).all()}
    eligible_classes = set(_eligible_class_list(proposal))

    eligible_total = 0
    recused_total = 0
    absent_total = 0
    attending_base = 0
    for person_id, reg in registers.items():
        if reg.share_class not in eligible_classes:
            continue
        eligible_total += reg.shares
        rec = min(recusals.get(person_id, 0), reg.shares)
        recused_total += rec
        if person_id in attending:
            attending_base += max(0, reg.shares - rec)
        else:
            # 未出席份额不伪作弃权；回避部分不计入未出席，避免重复扣减
            absent_total += max(0, reg.shares - rec)

    active = db.scalars(
        select(Ballot).where(
            Ballot.proposal_id == proposal.id, Ballot.status == VoteStatus.active
        )
    ).all()
    for_shares = sum(b.shares for b in active if b.choice == BallotChoice.FOR)
    against_shares = sum(b.shares for b in active if b.choice == BallotChoice.AGAINST)
    abstain_shares = sum(b.shares for b in active if b.choice == BallotChoice.ABSTAIN)
    participating = for_shares + against_shares + abstain_shares
    passed = participating > 0 and for_shares * 2 > participating

    last_version = db.scalar(
        select(func.coalesce(func.max(TallyVersion.version), 0)).where(
            TallyVersion.proposal_id == proposal.id
        )
    )
    snapshot = {
        "proposal_id": proposal.id,
        "version": last_version + 1,
        "trigger": trigger,
        "status": proposal.status.value,
        "eligible_total": eligible_total,
        "recused_shares": recused_total,
        "absent_shares": absent_total,
        "attending_base": attending_base,
        "active_shares": participating,
        "for_shares": for_shares,
        "against_shares": against_shares,
        "abstain_shares": abstain_shares,
        "participating_shares": participating,
        "passed": passed,
        "rule": proposal.pass_rule,
        "generated_at": utcnow().isoformat(),
    }
    db.add(
        TallyVersion(
            proposal_id=proposal.id,
            version=snapshot["version"],
            trigger=trigger,
            snapshot_json=json.dumps(snapshot, ensure_ascii=False),
        )
    )
    db.flush()
    return snapshot


def latest_snapshot(db: Session, proposal: Proposal) -> dict | None:
    ensure_seal_if_due(db, proposal)
    row = db.scalar(
        select(TallyVersion)
        .where(TallyVersion.proposal_id == proposal.id)
        .order_by(TallyVersion.version.desc())
    )
    return json.loads(row.snapshot_json) if row else None


# ---------------------------------------------------------------- 委托
def create_delegation(
    db: Session, actor: Person, proposal_id: int, proxy: Person, shares: int
) -> Delegation:
    proposal = lock_proposal(db, proposal_id)
    payload = {"proposal_id": proposal_id, "proxy_code": proxy.code, "shares": shares}
    if actor.role.value != "shareholder":
        deny(db, "/api/delegations", "FORBIDDEN_ROLE", "仅股东本人可签发委托",
             status.HTTP_403_FORBIDDEN, actor, proposal, payload)
    if proxy.role.value != "proxy":
        deny(db, "/api/delegations", "PROXY_NOT_AGENT", f"{proxy.code} 不是代理人",
             actor=actor, proposal=proposal, payload=payload)
    if proxy.id == actor.id:
        deny(db, "/api/delegations", "SELF_DELEGATION", "不能委托给自己",
             actor=actor, proposal=proposal, payload=payload)
    if proposal.status != ProposalStatus.open:
        deny(db, "/api/delegations", "PROPOSAL_NOT_OPEN", "议案已封存，不能新增委托",
             actor=actor, proposal=proposal, payload=payload)

    register, recused, _, power = eligibility_or_deny(
        db, proposal, actor, "/api/delegations", payload
    )
    existing = list(
        db.scalars(
            select(Delegation).where(
                Delegation.proposal_id == proposal_id,
                Delegation.shareholder_id == actor.id,
            )
        ).all()
    )
    reserved = sum(
        d.shares for d in existing if d.status in (DelegationStatus.pending, DelegationStatus.confirmed)
    )
    same_proxy = next((d for d in existing if d.proxy_id == proxy.id), None)
    if same_proxy and same_proxy.status in (DelegationStatus.pending, DelegationStatus.confirmed):
        deny(db, "/api/delegations", "DUPLICATE_DELEGATION",
             f"对 {proxy.code} 的委托已存在（{same_proxy.status.value}），请先撤回或调整原委托",
             actor=actor, proposal=proposal, payload=payload)
    if reserved + shares > power:
        deny(db, "/api/delegations", "DELEGATION_EXCEEDS_AVAILABLE",
             f"委托重叠：当前已预留/确认 {reserved} 份，本次 {shares} 份，超过有权可用 {power} 份"
             f"（名册 {register.shares} - 回避 {recused}），委托不是增发票权",
             actor=actor, proposal=proposal, payload=payload)

    delegation = Delegation(
        proposal_id=proposal_id, shareholder_id=actor.id, proxy_id=proxy.id,
        shares=shares, status=DelegationStatus.pending,
    )
    db.add(delegation)
    db.flush()
    add_note(db, f"委托待确认：{proposal.code}",
             f"股东 {actor.code} 拟将 {shares} 份委托代理人 {proxy.code}，等待股东本人确认后生效。",
             proposal_id, actor.id)
    add_note(db, f"收到委托起草：{proposal.code}",
             f"股东 {actor.code} 起草向你委托 {shares} 份，确认前你无权据此投票。",
             proposal_id, proxy.id)
    db.commit()
    db.refresh(delegation)
    return delegation


def confirm_delegation(db: Session, actor: Person, delegation_id: int) -> Delegation:
    delegation = db.get(Delegation, delegation_id)
    if delegation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "委托不存在")
    proposal = lock_proposal(db, delegation.proposal_id)
    if delegation.shareholder_id != actor.id:
        deny(db, "/api/delegations/confirm", "NOT_YOURS", "只能确认自己签发的委托",
             status.HTTP_403_FORBIDDEN, actor, proposal, {"delegation_id": delegation_id})
    if delegation.status != DelegationStatus.pending:
        deny(db, "/api/delegations/confirm", "DELEGATION_NOT_PENDING",
             f"委托当前状态为 {delegation.status.value}，不能确认",
             actor=actor, proposal=proposal, payload={"delegation_id": delegation_id})
    if proposal.status != ProposalStatus.open:
        deny(db, "/api/delegations/confirm", "PROPOSAL_NOT_OPEN", "议案已封存",
             actor=actor, proposal=proposal, payload={"delegation_id": delegation_id})
    delegation.status = DelegationStatus.confirmed
    delegation.confirmed_at = utcnow()
    db.flush()
    add_note(db, f"委托已确认：{proposal.code}",
             f"你对代理人 {delegation.proxy.code} 的 {delegation.shares} 份委托已生效，"
             f"本人剩余份额须扣除该部分后投票。",
             proposal.id, actor.id)
    add_note(db, f"委托生效通知：{proposal.code}",
             f"股东 {actor.code} 已确认向你委托 {delegation.shares} 份，可在该范围内投票。",
             proposal.id, delegation.proxy_id)
    db.commit()
    db.refresh(delegation)
    return delegation


def _withdraw_ballot(db: Session, ballot: Ballot, reason: str) -> None:
    ballot.status = VoteStatus.withdrawn
    ballot.rejected_reason = reason
    ballot.resolved_at = utcnow()
    _apply_ledger(db, ballot.proposal_id, ballot.voter_id, ballot.shareholder_id, -ballot.shares)
    row = _ledger_row(db, ballot.proposal_id, ballot.voter_id, ballot.shareholder_id)
    if row is not None and row.used_shares == 0:
        db.delete(row)
    if ballot.credential_id:
        cred = db.get(VoteCredential, ballot.credential_id)
        if cred and cred.status == CredentialStatus.issued:
            cred.status = CredentialStatus.voided
            cred.voided_at = utcnow()
            cred.void_reason = reason


def revoke_delegation(db: Session, actor: Person, delegation_id: int) -> Delegation:
    delegation = db.get(Delegation, delegation_id)
    if delegation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "委托不存在")
    proposal = lock_proposal(db, delegation.proposal_id)
    payload = {"delegation_id": delegation_id}
    if delegation.shareholder_id != actor.id:
        deny(db, "/api/delegations/revoke", "NOT_YOURS", "只能撤回自己签发的委托",
             status.HTTP_403_FORBIDDEN, actor, proposal, payload)
    if delegation.status != DelegationStatus.confirmed:
        deny(db, "/api/delegations/revoke", "DELEGATION_NOT_CONFIRMED",
             f"委托状态为 {delegation.status.value}，无可撤回的有效委托",
             actor=actor, proposal=proposal, payload=payload)
    if proposal.status != ProposalStatus.open or is_due(proposal):
        deny(db, "/api/delegations/revoke", "REVOKE_AFTER_DEADLINE",
             "截止后不能撤回委托或回写票，只能提出复核案件",
             actor=actor, proposal=proposal, payload=payload)

    delegation.status = DelegationStatus.revoked
    delegation.revoked_at = utcnow()
    db.flush()

    affected = db.scalars(
        select(Ballot).where(
            Ballot.proposal_id == proposal.id,
            Ballot.shareholder_id == delegation.shareholder_id,
            Ballot.voter_id == delegation.proxy_id,
            Ballot.status == VoteStatus.active,
        )
    ).all()
    for ballot in affected:
        _withdraw_ballot(db, ballot, f"委托撤回：股东 {actor.code} 撤回对 {delegation.proxy.code} 的委托")
    for cred in db.scalars(
        select(VoteCredential).where(
            VoteCredential.proposal_id == proposal.id,
            VoteCredential.shareholder_id == delegation.shareholder_id,
            VoteCredential.holder_id == delegation.proxy_id,
            VoteCredential.status == CredentialStatus.issued,
        )
    ).all():
        cred.status = CredentialStatus.voided
        cred.voided_at = utcnow()
        cred.void_reason = "委托撤回，凭据作废，需重发"

    if affected:
        snapshot_tally(db, proposal, trigger="delegation_revoked")
    add_note(db, f"委托已撤回：{proposal.code}",
             f"你对 {delegation.proxy.code} 的 {delegation.shares} 份委托已撤回。"
             + (f"依该委托投出的 {sum(b.shares for b in affected)} 份票已退出当前有效集合，"
                f"请你确认后在本人可用份额内重投。" if affected else "当前无依其投出的有效票。"),
             proposal.id, actor.id)
    add_note(db, f"委托撤回通知：{proposal.code}",
             f"股东 {actor.code} 撤回了向你委托的 {delegation.shares} 份，"
             f"相关投票已退出有效集合，凭据已作废。",
             proposal.id, delegation.proxy_id)
    db.commit()
    db.refresh(delegation)
    return delegation


# ---------------------------------------------------------------- 凭据
def _make_credential_token(proposal_id: int, shareholder_id: int, holder_id: int, shares: int) -> str:
    nonce = secrets.token_urlsafe(16)
    body = f"{proposal_id}:{shareholder_id}:{holder_id}:{shares}:{nonce}"
    sig = hmac.new(CRED_TOKEN_SECRET, body.encode(), hashlib.sha256).hexdigest()[:24]
    return f"VC-{body.replace(':', '-')}-{sig}"


def issue_credential(
    db: Session, actor: Person, proposal_id: int, holder: Person, shares: int
) -> VoteCredential:
    proposal = lock_proposal(db, proposal_id)
    payload = {"proposal_id": proposal_id, "holder_code": holder.code, "shares": shares}
    if actor.role.value != "shareholder":
        deny(db, "/api/credentials/issue", "FORBIDDEN_ROLE", "仅股东本人可预签凭据",
             status.HTTP_403_FORBIDDEN, actor, proposal, payload)
    if proposal.status != ProposalStatus.open:
        deny(db, "/api/credentials/issue", "PROPOSAL_NOT_OPEN", "议案已封存，不能签发凭据",
             actor=actor, proposal=proposal, payload=payload)

    register, recused, _, power = eligibility_or_deny(
        db, proposal, actor, "/api/credentials/issue", payload
    )
    # 已签且尚未被任何选票消费的凭据才占用预留额度；已投票凭据的份额由账本计数，
    # 避免“凭据预留 + 账本占用”对同一批份额双重计算。
    spent_ids = set(
        db.scalars(
            select(Ballot.credential_id).where(Ballot.credential_id.is_not(None))
        ).all()
    )
    outstanding = [
        c
        for c in db.scalars(
            select(VoteCredential).where(
                VoteCredential.proposal_id == proposal_id,
                VoteCredential.shareholder_id == actor.id,
                VoteCredential.status == CredentialStatus.issued,
            )
        ).all()
        if c.id not in spent_ids
    ]

    if holder.id == actor.id:
        delegated = sum(d.shares for d in confirmed_delegations(db, proposal_id, actor.id))
        reserved_cred = sum(c.shares for c in outstanding if c.holder_id == actor.id)
        used_self = _ledger_used(db, proposal_id, actor.id, actor.id)
        cap = power - delegated
        if reserved_cred + used_self + shares > cap:
            deny(db, "/api/credentials/issue", "CREDENTIAL_EXCEEDS_SELF",
                 f"本人凭据超发：已签 {reserved_cred}、已投 {used_self}、委托 {delegated}，"
                 f"本次 {shares}，超过本人可用 {cap}（有权 {power}）",
                 actor=actor, proposal=proposal, payload=payload)
    else:
        delegation = db.scalar(
            select(Delegation).where(
                Delegation.proposal_id == proposal_id,
                Delegation.shareholder_id == actor.id,
                Delegation.proxy_id == holder.id,
                Delegation.status == DelegationStatus.confirmed,
            )
        )
        if delegation is None:
            deny(db, "/api/credentials/issue", "NO_CONFIRMED_DELEGATION",
                 f"向 {holder.code} 签凭据前须先存在经确认的有效委托，且授权不可跨议案拼接",
                 actor=actor, proposal=proposal, payload=payload)
        reserved_cred = sum(c.shares for c in outstanding if c.holder_id == holder.id)
        used_proxy = _ledger_used(db, proposal_id, holder.id, actor.id)
        if reserved_cred + used_proxy + shares > delegation.shares:
            deny(db, "/api/credentials/issue", "CREDENTIAL_EXCEEDS_DELEGATION",
                 f"代理凭据超发：已签 {reserved_cred}、已投 {used_proxy}、本次 {shares}，"
                 f"超过委托额度 {delegation.shares}",
                 actor=actor, proposal=proposal, payload=payload)

    cred = VoteCredential(
        token=_make_credential_token(proposal_id, actor.id, holder.id, shares),
        proposal_id=proposal_id, shareholder_id=actor.id, holder_id=holder.id, shares=shares,
    )
    db.add(cred)
    db.flush()
    add_note(db, f"凭据已签发：{proposal.code}",
             f"股东 {actor.code} 预签 {shares} 份凭据，持票人为 {holder.name}（{holder.code}）。"
             f"撤回委托时凭据将作废并需重发。",
             proposal_id, actor.id)
    if holder.id != actor.id:
        add_note(db, f"收到投票凭据：{proposal.code}",
                 f"股东 {actor.code} 向你签发 {shares} 份凭据，可在投票端凭据通道使用。",
                 proposal_id, holder.id)
    db.commit()
    db.refresh(cred)
    return cred


def void_credential(db: Session, actor: Person, credential_id: int, reason: str) -> VoteCredential:
    cred = db.get(VoteCredential, credential_id)
    if cred is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "凭据不存在")
    proposal = lock_proposal(db, cred.proposal_id)
    payload = {"credential_id": credential_id, "reason": reason}
    if cred.shareholder_id != actor.id:
        deny(db, "/api/credentials/void", "NOT_YOURS", "只能作废自己份额的凭据",
             status.HTTP_403_FORBIDDEN, actor, proposal, payload)
    if proposal.status != ProposalStatus.open or is_due(proposal):
        deny(db, "/api/credentials/void", "VOID_AFTER_DEADLINE",
             "截止后不能作废凭据，只能提出复核案件",
             actor=actor, proposal=proposal, payload=payload)
    if cred.status == CredentialStatus.voided:
        deny(db, "/api/credentials/void", "CREDENTIAL_ALREADY_VOID", "凭据已处于作废状态",
             actor=actor, proposal=proposal, payload=payload)

    cred.status = CredentialStatus.voided
    cred.voided_at = utcnow()
    cred.void_reason = reason
    db.flush()
    linked = db.scalars(
        select(Ballot).where(Ballot.credential_id == cred.id, Ballot.status == VoteStatus.active)
    ).all()
    for ballot in linked:
        _withdraw_ballot(db, ballot, f"凭据作废：{reason}")
    if linked:
        snapshot_tally(db, proposal, trigger="credential_voided")
    add_note(db, f"凭据已作废：{proposal.code}",
             f"凭据 {cred.token[:18]}…（{cred.shares} 份，持票人 {cred.holder_id}）已作废。"
             + (f"关联旧票 {sum(b.shares for b in linked)} 份已退出有效集合，可重发凭据后重投。"
                if linked else "该凭据尚未投票，无需处理旧票。"),
             proposal.id, actor.id)
    db.commit()
    db.refresh(cred)
    return cred


# ---------------------------------------------------------------- 投票
def _reject_late(db: Session, proposal: Proposal, actor: Person, endpoint: str,
                 payload: dict, mode: VoteMode) -> None:
    """截止后晚到的票：落 late_rejected 留痕 + 拒绝事件，绝不进入有效集合。"""
    ensure_seal_if_due(db, proposal)
    ballot = Ballot(
        proposal_id=proposal.id,
        shareholder_id=payload.get("shareholder_id", actor.id),
        voter_id=actor.id,
        mode=mode,
        choice=payload.get("choice", BallotChoice.ABSTAIN),
        shares=payload.get("shares", 0),
        status=VoteStatus.late_rejected,
        rejected_reason="LATE_AFTER_DEADLINE：截止后到达，未进入有效集合",
    )
    db.add(ballot)
    log_denial(db, endpoint, "LATE_AFTER_DEADLINE",
               f"议案 {proposal.code} 截止于 {proposal.deadline.isoformat()}，该票晚到被拒收",
               actor, proposal, payload)
    add_note(db, f"晚到票被拒收：{proposal.code}",
             f"{actor.code} 的 {mode.value} 投票在截止后到达，已登记为 late_rejected，不计入封存结果。",
             proposal.id, actor.id)
    db.commit()
    raise HTTPException(status.HTTP_409_CONFLICT,
                        "[LATE_AFTER_DEADLINE] 投票在截止后到达，已拒收并留痕，不进入有效集合")


def vote_by_credential(db: Session, actor: Person, token: str, choice: BallotChoice) -> Ballot:
    cred = db.scalar(select(VoteCredential).where(VoteCredential.token == token))
    payload = {"token": token, "choice": choice.value}
    if cred is None:
        deny(db, "/api/votes/credential", "CREDENTIAL_NOT_FOUND", "凭据不存在",
             status.HTTP_404_NOT_FOUND, actor=actor, payload=payload)
    proposal = lock_proposal(db, cred.proposal_id)
    if proposal.status != ProposalStatus.open or is_due(proposal):
        payload["shareholder_id"] = cred.shareholder_id
        payload["shares"] = cred.shares
        _reject_late(db, proposal, actor, "/api/votes/credential", payload, VoteMode.credential)
    if cred.status == CredentialStatus.voided:
        deny(db, "/api/votes/credential", "CREDENTIAL_VOIDED",
             f"凭据已作废（{cred.void_reason or '无'}），请等待重发新凭据",
             actor=actor, proposal=proposal, payload=payload)
    if cred.holder_id != actor.id:
        deny(db, "/api/votes/credential", "CREDENTIAL_HOLDER_MISMATCH",
             "持票人与登录身份不一致，秘书也不能代持票人投票",
             status.HTTP_403_FORBIDDEN, actor=actor, proposal=proposal, payload=payload)

    shareholder = db.get(Person, cred.shareholder_id)
    register, recused, _, power = eligibility_or_deny(
        db, proposal, shareholder, "/api/votes/credential", payload
    )
    if _credential_spent(db, cred.id):
        deny(db, "/api/votes/credential", "CREDENTIAL_ALREADY_USED",
             "该凭据已用于投票，凭据一次性有效，请使用新凭据",
             status.HTTP_409_CONFLICT, actor, proposal, payload)

    if actor.id == shareholder.id:
        delegated = sum(d.shares for d in confirmed_delegations(db, proposal.id, shareholder.id))
        used = _ledger_used(db, proposal.id, actor.id, shareholder.id)
        cap = power - delegated - used
    else:
        delegation = db.scalar(
            select(Delegation).where(
                Delegation.proposal_id == proposal.id,
                Delegation.shareholder_id == shareholder.id,
                Delegation.proxy_id == actor.id,
                Delegation.status == DelegationStatus.confirmed,
            )
        )
        if delegation is None:
            deny(db, "/api/votes/credential", "CREDENTIAL_DELEGATION_REVOKED",
                 "支撑该凭据的委托已撤回，凭据应已作废重发；请使用股东重发的新凭据",
                 actor=actor, proposal=proposal, payload=payload)
        used = _ledger_used(db, proposal.id, actor.id, shareholder.id)
        cap = delegation.shares - used

    if cred.shares > cap:
        deny(db, "/api/votes/credential", "INSUFFICIENT_AVAILABLE",
             f"凭据 {cred.shares} 份超过当前可用 {cap} 份（委托撤回/回避变化会压缩额度）",
             actor=actor, proposal=proposal, payload=payload)

    _apply_ledger(db, proposal.id, actor.id, shareholder.id, cred.shares)
    ballot = Ballot(
        proposal_id=proposal.id, shareholder_id=shareholder.id, voter_id=actor.id,
        credential_id=cred.id,
        delegation_id=None if actor.id == shareholder.id else db.scalar(
            select(Delegation.id).where(
                Delegation.proposal_id == proposal.id,
                Delegation.shareholder_id == shareholder.id,
                Delegation.proxy_id == actor.id,
                Delegation.status == DelegationStatus.confirmed,
            )
        ),
        mode=VoteMode.credential, choice=choice, shares=cred.shares,
    )
    db.add(ballot)
    db.flush()
    snapshot_tally(db, proposal, trigger="credential_vote")
    add_note(db, f"凭据投票已受理：{proposal.code}",
             f"{actor.name}（{actor.code}）凭凭据代股东 {shareholder.code} 投出 {cred.shares} 份："
             f"{choice.value}，当前为有效票。",
             proposal.id, actor.id)
    db.commit()
    db.refresh(ballot)
    return ballot


def vote_online(
    db: Session, actor: Person, proposal_id: int, shareholder: Person,
    choice: BallotChoice, shares: int
) -> Ballot:
    proposal = lock_proposal(db, proposal_id)
    payload = {"proposal_id": proposal_id, "shareholder_code": shareholder.code,
               "choice": choice.value, "shares": shares}
    if proposal.status != ProposalStatus.open or is_due(proposal):
        payload["shareholder_id"] = shareholder.id
        _reject_late(db, proposal, actor, "/api/votes/online", payload, VoteMode.online)

    register, recused, _, power = eligibility_or_deny(
        db, proposal, shareholder, "/api/votes/online", payload
    )
    # 同一投票人可分多次投票，每次都由账本剩余额度约束，两份请求不会重复占用同一份额

    if actor.id == shareholder.id:
        delegated = sum(d.shares for d in confirmed_delegations(db, proposal_id, shareholder.id))
        used = _ledger_used(db, proposal_id, actor.id, shareholder.id)
        cap = power - delegated - used
        delegation_id = None
    else:
        delegation = db.scalar(
            select(Delegation).where(
                Delegation.proposal_id == proposal_id,
                Delegation.shareholder_id == shareholder.id,
                Delegation.proxy_id == actor.id,
                Delegation.status == DelegationStatus.confirmed,
            )
        )
        if delegation is None:
            deny(db, "/api/votes/online", "NO_CONFIRMED_DELEGATION",
                 f"你没有 {shareholder.code} 在 {proposal.code} 下经确认的有效委托，不能代投；"
                 f"不同议案的授权不能拼成通用权限",
                 status.HTTP_403_FORBIDDEN, actor=actor, proposal=proposal, payload=payload)
        used = _ledger_used(db, proposal_id, actor.id, shareholder.id)
        cap = delegation.shares - used
        delegation_id = delegation.id

    if shares > cap:
        deny(db, "/api/votes/online", "INSUFFICIENT_AVAILABLE",
             f"本次 {shares} 份超过当前可用 {cap} 份（有权 {power}、回避 {recused}、"
             f"已委托/已投占用后剩余），每份表决权只能使用一次",
             actor=actor, proposal=proposal, payload=payload)

    _apply_ledger(db, proposal_id, actor.id, shareholder.id, shares)
    ballot = Ballot(
        proposal_id=proposal_id, shareholder_id=shareholder.id, voter_id=actor.id,
        delegation_id=delegation_id, mode=VoteMode.online, choice=choice, shares=shares,
    )
    db.add(ballot)
    db.flush()
    snapshot_tally(db, proposal, trigger="online_vote")
    add_note(db, f"在线投票已受理：{proposal.code}",
             f"{actor.name}（{actor.code}）就股东 {shareholder.code} 的 {shares} 份在线投出：{choice.value}。",
             proposal_id, actor.id)
    db.commit()
    db.refresh(ballot)
    return ballot


# ---------------------------------------------------------------- 秘书：回避/出席/封存
def _rebalance_shareholder(db: Session, proposal: Proposal, shareholder_id: int,
                           effective: int, reason: str) -> list[Ballot]:
    """有效份额收缩时，按提交时间从新到旧退出超额有效票。"""
    rows = db.scalars(
        select(VoteLedger).where(
            VoteLedger.proposal_id == proposal.id,
            VoteLedger.shareholder_id == shareholder_id,
        ).with_for_update()
    ).all()
    total_used = sum(r.used_shares for r in rows)
    if total_used <= effective:
        return []
    ballots = list(
        db.scalars(
            select(Ballot).where(
                Ballot.proposal_id == proposal.id,
                Ballot.shareholder_id == shareholder_id,
                Ballot.status == VoteStatus.active,
            ).order_by(Ballot.submitted_at.desc(), Ballot.id.desc())
        ).all()
    )
    withdrawn = []
    excess = total_used - effective
    for ballot in ballots:
        if excess <= 0:
            break
        _withdraw_ballot(db, ballot, reason)
        withdrawn.append(ballot)
        excess -= ballot.shares
    return withdrawn


def upsert_recusal(
    db: Session, actor: Person, proposal: Proposal, target: Person, shares: int, reason: str | None
) -> RecusalEntry:
    register = get_register(db, target.id)
    payload = {"proposal_id": proposal.id, "person_code": target.code, "shares": shares}
    if register is None:
        deny(db, "/api/secretary/recusals/upsert", "NO_REGISTER", "该人员不在登记名册",
             status.HTTP_404_NOT_FOUND, actor, proposal, payload)
    if shares > register.shares:
        deny(db, "/api/secretary/recusals/upsert", "RECUSAL_EXCEEDS_REGISTER",
             f"回避 {shares} 份超过名册 {register.shares} 份",
             actor=actor, proposal=proposal, payload=payload)
    if proposal.status != ProposalStatus.open or is_due(proposal):
        deny(db, "/api/secretary/recusals/upsert", "PROPOSAL_NOT_OPEN",
             "截止后不能调整回避名单，只能记录复核案件",
             actor=actor, proposal=proposal, payload=payload)

    entry = db.scalar(
        select(RecusalEntry).where(
            RecusalEntry.proposal_id == proposal.id, RecusalEntry.person_id == target.id
        ).with_for_update()
    )
    old_version = entry.version if entry else 0
    new_version = (
        db.scalar(
            select(func.coalesce(func.max(RecusalEntry.version), 0)).where(
                RecusalEntry.proposal_id == proposal.id
            )
        )
    ) + 1
    change = {}
    if entry is None:
        entry = RecusalEntry(
            proposal_id=proposal.id, person_id=target.id, shares=shares,
            reason=reason or "秘书新增回避（虚构）", version=new_version,
        )
        db.add(entry)
        change = {"action": "add", "shares": shares}
    else:
        change = {"action": "update", "old_shares": entry.shares, "new_shares": shares}
        entry.shares = shares
        entry.version = new_version
        entry.reason = reason or entry.reason
        entry.effective_at = utcnow()
    db.flush()
    db.add(
        RecusalChangeLog(
            proposal_id=proposal.id, old_version=old_version, new_version=new_version,
            change_json=json.dumps(change, ensure_ascii=False), changed_by=actor.id,
        )
    )

    attending = target.id in attending_set(db, proposal.id)
    effective = effective_power(register, shares, attending)
    withdrawn = _rebalance_shareholder(
        db, proposal, target.id, effective,
        f"回避名单变化（v{new_version}）：{target.code} 有效份额收缩为 {effective}，超额票退出",
    )
    snapshot_tally(db, proposal, trigger="recusal_changed")
    add_note(db, f"回避名单更新至 v{new_version}：{proposal.code}",
             f"秘书将 {target.code} 的回避份额调整为 {shares} 份。"
             + (f" {len(withdrawn)} 张超额有效票已退出当前有效集合，相关方可按通知重投。"
                if withdrawn else " 当前有效票未超出收缩后的份额，无需退出旧票。"),
             proposal.id)
    add_note(db, f"你的回避份额发生变化：{proposal.code}",
             f"秘书把你的回避份额调整为 {shares} 份，有效份额为 {effective} 份。"
             + (f" 你或代理人的 {sum(b.shares for b in withdrawn)} 份旧票已退出有效集合，可在剩余范围内重投。"
                if withdrawn else ""),
             proposal.id, target.id)
    db.commit()
    db.refresh(entry)
    return entry


def remove_recusal(db: Session, actor: Person, proposal: Proposal, target: Person) -> None:
    entry = db.scalar(
        select(RecusalEntry).where(
            RecusalEntry.proposal_id == proposal.id, RecusalEntry.person_id == target.id
        )
    )
    if entry is None:
        deny(db, "/api/secretary/recusals/remove", "RECUSAL_NOT_FOUND", "该回避记录不存在",
             status.HTTP_404_NOT_FOUND, actor, proposal,
             {"proposal_id": proposal.id, "person_code": target.code})
    if proposal.status != ProposalStatus.open or is_due(proposal):
        deny(db, "/api/secretary/recusals/remove", "PROPOSAL_NOT_OPEN",
             "截止后不能调整回避名单", actor=actor, proposal=proposal)
    old_version = entry.version
    db.delete(entry)
    db.flush()
    new_version = db.scalar(
        select(func.coalesce(func.max(RecusalEntry.version), 0)).where(
            RecusalEntry.proposal_id == proposal.id
        )
    ) + 1
    db.add(
        RecusalChangeLog(
            proposal_id=proposal.id, old_version=old_version, new_version=new_version,
            change_json=json.dumps({"action": "remove", "person_code": target.code},
                                   ensure_ascii=False),
            changed_by=actor.id,
        )
    )
    snapshot_tally(db, proposal, trigger="recusal_changed")
    add_note(db, f"回避名单更新至 v{new_version}：{proposal.code}",
             f"秘书移除了 {target.code} 的回避记录，释放的份额可在截止前投票。",
             proposal.id)
    db.commit()


def approve_attendance(db: Session, actor: Person, proposal: Proposal, persons: list[Person]) -> None:
    if proposal.status != ProposalStatus.open or is_due(proposal):
        deny(db, "/api/secretary/attendance", "PROPOSAL_NOT_OPEN", "截止后不能核准出席",
             actor=actor, proposal=proposal)
    existing = attending_set(db, proposal.id)
    added = []
    for person in persons:
        if person.id in existing:
            continue
        db.add(Attendance(proposal_id=proposal.id, person_id=person.id, approved_by=actor.id))
        added.append(person.code)
    db.flush()
    if added:
        add_note(db, f"出席范围核准：{proposal.code}",
                 f"秘书新核准出席：{', '.join(added)}。未出席份额不伪作弃权、不计入分母。",
                 proposal.id)
        db.commit()


def adjust_deadline(db: Session, actor: Person, proposal: Proposal, new_deadline: datetime) -> Proposal:
    """演示支持：秘书调整仍处于开放状态议案的截止时间，用于演练截止瞬间晚到场景。"""
    if proposal.status != ProposalStatus.open:
        deny(db, "/api/secretary/deadline", "PROPOSAL_NOT_OPEN",
             "议案已封存，不能再调整截止时间",
             actor=actor, proposal=proposal, payload={"new_deadline": new_deadline.isoformat()})
    if new_deadline.tzinfo is None:
        from datetime import timezone

        new_deadline = new_deadline.replace(tzinfo=timezone.utc)
    old = proposal.deadline
    proposal.deadline = new_deadline
    db.flush()
    add_note(db, f"截止时间调整：{proposal.code}",
             f"秘书将截止时间由 {old.isoformat()} 调整为 {new_deadline.isoformat()}（演示用途）。",
             proposal.id)
    db.commit()
    db.refresh(proposal)
    return proposal


def seal_proposal(db: Session, actor: Person, proposal: Proposal) -> dict:
    if not is_due(proposal):
        deny(db, "/api/secretary/seal", "SEAL_NOT_DUE",
             f"未到截止时间 {proposal.deadline.isoformat()}，不能提前封存",
             actor=actor, proposal=proposal, payload={"proposal_id": proposal.id})
    sealed = ensure_seal_if_due(db, proposal)
    db.commit()
    snap = latest_snapshot(db, proposal)
    if sealed:
        add_note(db, f"封存完成：{proposal.code}",
                 "计票结果已定格为封存版本，此后仅受理复核案件，任何票意均不得回写。",
                 proposal.id)
        db.commit()
    return snap


# ---------------------------------------------------------------- 复核案件
def create_review(
    db: Session, actor: Person, proposal: Proposal, title: str, detail: str
) -> ReviewCase:
    if proposal.status != ProposalStatus.sealed:
        deny(db, "/api/reviews", "REVIEW_ONLY_AFTER_SEAL",
             "复核案件只能在议案截止封存后提出，截止前请直接撤回/重投",
             actor=actor, proposal=proposal, payload={"title": title})
    case = ReviewCase(proposal_id=proposal.id, requester_id=actor.id, title=title, detail=detail)
    db.add(case)
    db.flush()
    add_note(db, "复核案件已登记",
             f"{actor.code} 就 {proposal.code} 提出复核：{title}。复核不回写原封存。",
             proposal.id)
    db.commit()
    db.refresh(case)
    return case


def resolve_review(db: Session, actor: Person, case: ReviewCase, resolution: str) -> ReviewCase:
    case.status = case.status.__class__.resolved
    case.resolution = resolution
    case.resolved_at = utcnow()
    db.flush()
    add_note(db, "复核案件已答复",
             f"案件《{case.title}》已答复：{resolution}。原封存结果保持不变。",
             case.proposal_id, case.requester_id)
    db.commit()
    db.refresh(case)
    return case
