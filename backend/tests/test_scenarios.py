"""题目要求的五个关键场景：
1. 重叠委托超过可用份额被拒；
2. P 已投后 A 撤回委托、旧票退出、A 重投；
3. 本人两端同时投，行锁+账本兜底防双花；
4. 回避名单变化触发重平衡；
5. 截止瞬间旧票晚到被拒收并封存，只留复核通道。
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient


def _proposal_map(client: TestClient, headers: dict) -> dict[str, int]:
    rows = client.get("/api/proposals", headers=headers).json()
    return {r["code"]: r["id"] for r in rows}


def _tally(client: TestClient, headers: dict, pid: int) -> dict:
    return client.get(f"/api/proposals/{pid}/tally", headers=headers).json()


def _delegate(client: TestClient, sh: dict, pid: int, proxy_code: str, shares: int,
              confirm: bool = True) -> dict:
    r = client.post("/api/delegations", headers=sh,
                    json={"proposal_id": pid, "proxy_code": proxy_code, "shares": shares})
    assert r.status_code == 200, r.text
    d = r.json()
    if confirm:
        r2 = client.post("/api/delegations/confirm", headers=sh,
                         json={"delegation_id": d["id"]})
        assert r2.status_code == 200, r2.text
        d = r2.json()
    return d


# ---------------------------------------------------------------- 1. 重叠委托
def test_overlapping_delegation_rejected(client: TestClient, auth):
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    q = auth.headers(client, "Q")
    pid = _proposal_map(client, a)["R1"]

    # A 有权 100：先委托 P 60（确认），再委托 Q 50 → 60+50>100，必须被拒
    _delegate(client, a, pid, "P", 60)
    r = client.post("/api/delegations", headers=a,
                    json={"proposal_id": pid, "proxy_code": "Q", "shares": 50})
    assert r.status_code == 400
    assert "DELEGATION_EXCEEDS_AVAILABLE" in r.json()["detail"]

    # 委托不是增发票权：P 在线最多投 60，投 61 必拒
    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 61})
    assert r.status_code == 400 and "INSUFFICIENT_AVAILABLE" in r.json()["detail"]

    # A 本人只剩 40，投 41 必拒
    r = client.post("/api/votes/online", headers=a,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "against", "shares": 41})
    assert r.status_code == 400 and "INSUFFICIENT_AVAILABLE" in r.json()["detail"]

    # 拒绝事件全部留痕
    denials = client.get("/api/denials", headers=a).json()
    codes = {d["reason_code"] for d in denials}
    assert "DELEGATION_EXCEEDS_AVAILABLE" in codes
    assert "INSUFFICIENT_AVAILABLE" in codes


# ---------------------------------------------------------------- 2. 撤回后重投
def test_revoke_withdraws_ballot_and_allows_revote(client: TestClient, auth):
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    pid = _proposal_map(client, a)["R1"]
    delegation = _delegate(client, a, pid, "P", 60)

    # P 代 A 投赞成 60
    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 60})
    assert r.status_code == 200, r.text
    tally = _tally(client, a, pid)
    assert tally["active_shares"] == 60 and tally["for_shares"] == 60
    versions_before = len(client.get(
        f"/api/proposals/{pid}/tally-versions", headers=auth.headers(client, "SEC")).json())

    # A 撤回委托：P 的票退出有效集合，账本释放
    r = client.post("/api/delegations/revoke", headers=a,
                    json={"delegation_id": delegation["id"]})
    assert r.status_code == 200, r.text
    tally = _tally(client, a, pid)
    assert tally["active_shares"] == 0 and tally["for_shares"] == 0

    ballots = client.get(f"/api/ballots?proposal_id={pid}", headers=p).json()
    assert ballots[0]["status"] == "withdrawn"
    assert "委托撤回" in ballots[0]["rejected_reason"]

    # 版本递增，触发原因记录为 delegation_revoked
    versions = client.get(
        f"/api/proposals/{pid}/tally-versions", headers=auth.headers(client, "SEC")).json()
    assert len(versions) == versions_before + 1
    assert versions[-1]["trigger"] == "delegation_revoked"

    # P 再投已无委托，被拒；A 本人额度恢复到 100，可重投
    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 60})
    assert r.status_code == 403 and "NO_CONFIRMED_DELEGATION" in r.json()["detail"]
    r = client.post("/api/votes/online", headers=a,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "against", "shares": 100})
    assert r.status_code == 200, r.text
    tally = _tally(client, a, pid)
    assert tally["active_shares"] == 100 and tally["against_shares"] == 100

    # 办理说明通知到本人
    notes = client.get("/api/notes", headers=a).json()
    assert any("委托已撤回" in n["title"] for n in notes)


# ---------------------------------------------------------------- 3. 并发双投
def test_concurrent_self_votes_no_double_spend(client: TestClient, auth):
    a = auth.headers(client, "A")
    pid = _proposal_map(client, a)["R1"]
    results: list[dict] = []
    barrier = threading.Barrier(2)

    def vote() -> None:
        barrier.wait()
        r = client.post("/api/votes/online", headers=a,
                        json={"proposal_id": pid, "shareholder_code": "A",
                              "choice": "for", "shares": 60})
        results.append({"status": r.status_code, "body": r.json()})

    t1 = threading.Thread(target=vote)
    t2 = threading.Thread(target=vote)
    t1.start(); t2.start(); t1.join(); t2.join()

    statuses = sorted(x["status"] for x in results)
    # 行锁串行化：先到者占 60，后到者剩余额度仅 40，60 份请求被额度规则拒绝
    assert statuses == [200, 400]
    success = next(x for x in results if x["status"] == 200)
    rejected = next(x for x in results if x["status"] != 200)
    assert "INSUFFICIENT_AVAILABLE" in rejected["body"]["detail"]
    assert success["body"]["shares"] == 60

    # 账本占用严格等于 60，不可能出现 120
    sec = auth.headers(client, "SEC")
    ledger = client.get(f"/api/audit/ledger?proposal_id={pid}", headers=sec).json()
    assert sum(row["used_shares"] for row in ledger) == 60
    tally = _tally(client, a, pid)
    assert tally["active_shares"] == 60


def test_concurrent_self_and_proxy_votes_respect_cap(client: TestClient, auth):
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    pid = _proposal_map(client, a)["R1"]
    _delegate(client, a, pid, "P", 60)
    outcomes: list[tuple[str, int]] = []
    barrier = threading.Barrier(2)

    def proxy_vote() -> None:
        barrier.wait()
        r = client.post("/api/votes/online", headers=p,
                        json={"proposal_id": pid, "shareholder_code": "A",
                              "choice": "for", "shares": 60})
        outcomes.append(("P", r.status_code))

    def self_vote() -> None:
        barrier.wait()
        r = client.post("/api/votes/online", headers=a,
                        json={"proposal_id": pid, "shareholder_code": "A",
                              "choice": "against", "shares": 60})
        outcomes.append(("A", r.status_code))

    t1 = threading.Thread(target=proxy_vote)
    t2 = threading.Thread(target=self_vote)
    t1.start(); t2.start(); t1.join(); t2.join()

    # 本人额度仅 40，60 的自投必败；代理 60 在委托额度内必成
    assert dict(outcomes)["P"] == 200
    assert dict(outcomes)["A"] == 400
    sec = auth.headers(client, "SEC")
    ledger = client.get(f"/api/audit/ledger?proposal_id={pid}", headers=sec).json()
    assert sum(row["used_shares"] for row in ledger) == 60


# ---------------------------------------------------------------- 4. 回避名单变化
def test_recusal_change_rebalances_ballots(client: TestClient, auth):
    c = auth.headers(client, "C")
    sec = auth.headers(client, "SEC")
    pid = _proposal_map(client, c)["R2"]

    # R2 初始回避 C 30 份，C 有效 50，先投满 50
    r = client.post("/api/votes/online", headers=c,
                    json={"proposal_id": pid, "shareholder_code": "C",
                          "choice": "for", "shares": 50})
    assert r.status_code == 200, r.text
    tally = _tally(client, c, pid)
    assert tally["recused_shares"] == 30 and tally["for_shares"] == 50

    # 秘书把回避提高到 70 → 有效份额收缩到 10，50 票超额退出
    r = client.post("/api/secretary/recusals/upsert", headers=sec,
                    json={"proposal_id": pid, "person_code": "C",
                          "shares": 70, "reason": "新增关联事项回避（虚构）"})
    assert r.status_code == 200, r.text
    tally = _tally(client, c, pid)
    assert tally["recused_shares"] == 70 and tally["active_shares"] == 0

    ballots = client.get(f"/api/ballots?proposal_id={pid}", headers=c).json()
    assert ballots[0]["status"] == "withdrawn"
    assert "回避名单变化" in ballots[0]["rejected_reason"]

    # C 只能在剩余 10 份内重投，投 11 被拒
    r = client.post("/api/votes/online", headers=c,
                    json={"proposal_id": pid, "shareholder_code": "C",
                          "choice": "abstain", "shares": 11})
    assert r.status_code == 400 and "INSUFFICIENT_AVAILABLE" in r.json()["detail"]
    r = client.post("/api/votes/online", headers=c,
                    json={"proposal_id": pid, "shareholder_code": "C",
                          "choice": "abstain", "shares": 10})
    assert r.status_code == 200, r.text

    # 回避版本日志可审计
    logs = client.get(f"/api/proposals/{pid}/recusal-logs", headers=sec).json()
    assert [log["new_version"] for log in logs] == sorted(v["new_version"] for v in logs)
    assert logs[-1]["change"]["new_shares"] == 70

    # 移除回避后有效份额恢复
    r = client.post("/api/secretary/recusals/remove", headers=sec,
                    json={"proposal_id": pid, "person_code": "C"})
    assert r.status_code == 200, r.text
    view = client.get(f"/api/proposals/{pid}/share-view?person_code=C",
                      headers=sec).json()
    assert view["recused_shares"] == 0 and view["self_available"] == 70  # 80 - 已投 10


# ---------------------------------------------------------------- 5. 截止晚到
def test_late_vote_rejected_and_sealed(client: TestClient, auth):
    a = auth.headers(client, "A")
    sec = auth.headers(client, "SEC")
    aud = auth.headers(client, "AUD")
    pid = _proposal_map(client, a)["R1"]

    # 未到截止时不能提前封存
    r = client.post("/api/secretary/seal", headers=sec, json={"proposal_id": pid})
    assert r.status_code == 400 and "SEAL_NOT_DUE" in r.json()["detail"]

    # 秘书把截止时间调到 1 秒前，模拟截止瞬间
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    r = client.post("/api/secretary/deadline", headers=sec,
                    json={"proposal_id": pid, "new_deadline": past})
    assert r.status_code == 200, r.text

    # 晚到票：409 拒收，落 late_rejected，不进有效集合
    r = client.post("/api/votes/online", headers=a,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 100})
    assert r.status_code == 409 and "LATE_AFTER_DEADLINE" in r.json()["detail"]

    proposals = {p["code"]: p for p in client.get("/api/proposals", headers=a).json()}
    assert proposals["R1"]["status"] == "sealed" and proposals["R1"]["sealed_at"]

    audit_ballots = client.get(f"/api/audit/ballots?proposal_id={pid}", headers=sec).json()
    late = [b for b in audit_ballots if b["status"] == "late_rejected"]
    assert len(late) == 1 and late[0]["shares"] == 100

    tally = _tally(client, a, pid)
    assert tally["status"] == "sealed" and tally["active_shares"] == 0
    versions = client.get(f"/api/proposals/{pid}/tally-versions", headers=sec).json()
    assert versions[-1]["trigger"] == "sealed"

    # 截止后委托/投票/回避调整全部被拒，只能提复核
    r = client.post("/api/delegations", headers=a,
                    json={"proposal_id": pid, "proxy_code": "P", "shares": 10})
    assert r.status_code == 400 and "PROPOSAL_NOT_OPEN" in r.json()["detail"]
    r = client.post("/api/secretary/recusals/upsert", headers=sec,
                    json={"proposal_id": pid, "person_code": "A", "shares": 5})
    assert r.status_code == 400 and "PROPOSAL_NOT_OPEN" in r.json()["detail"]

    r = client.post("/api/reviews", headers=a,
                    json={"proposal_id": pid, "title": "复核晚到票",
                          "detail": "认为网络延迟导致票晚到，请求复核"})
    assert r.status_code == 200, r.text
    case_id = r.json()["id"]
    r = client.post("/api/reviews/resolve", headers=aud,
                    json={"case_id": case_id,
                          "resolution": "封存时间戳晚于截止时间，维持原封存，不回写票意"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"

    # 原封存快照不被复核改变
    tally_after = _tally(client, a, pid)
    assert tally_after["version"] == tally["version"]
