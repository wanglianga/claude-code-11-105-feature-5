"""增发认购办理的关键场景（本题要求演示与核对的点）：

1. 预缴退差全流程：A 申请 80 / B 申请 40 → 分得 67/33，预缴 800/400 退 130/70，净收 1000；
2. 比例分配算法：整数份 + 小数余数降序 + 余数相同按稳定股东编号，不允许人为照顾；
3. 重复申请被拒；配额确认前方案撤回，已核实预缴全退、未核实报送款作废；
4. 先配后缴：部分缴款、超额缴款被拒、逾期未缴足回收、回收份额进新轮次；
5. 第二轮申请上限：A 在上限 80 内只能再申请 13，余 20 留待新轮，不强分；
6. 网络返回成功 ≠ 资金已核实：未核实缴款不算数，回收时不产生退款；
7. 退款回执丢失：状态未知只计一次，不重复扣、不转为可再认购余额；
8. 登记回执幂等：旧回执/重复回执不增加第二次持有量；登记迟到只标记；
9. 本次会议登记日票额快照不因新认购改变；
10. 资金守恒：已核实收款 = 认购成立净额 + 退款（含未知）+ 在途待决款。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import SubscriptionPlan


# ---------------------------------------------------------------- 工具
def _plans(client: TestClient, headers: dict) -> dict[str, dict]:
    rows = client.get("/api/subscriptions/plans", headers=headers).json()
    return {p["code"]: p for p in rows}


def _rounds(client: TestClient, headers: dict, plan_id: int) -> list[dict]:
    return client.get(f"/api/subscriptions/plans/{plan_id}", headers=headers).json()["rounds"]


def _board(client: TestClient, staff_headers: dict, plan_id: int) -> dict:
    resp = client.get(f"/api/subscriptions/plans/{plan_id}/board", headers=staff_headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _funds(client: TestClient, headers: dict, plan_id: int) -> dict:
    resp = client.get(f"/api/subscriptions/plans/{plan_id}/funds", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _apply(client: TestClient, sh: dict, plan_id: int, requested: int, cap: int):
    return client.post(
        "/api/subscriptions/applications", headers=sh,
        json={"plan_id": plan_id, "requested_shares": requested, "declared_cap": cap},
    )


def _verify_all_reported(client: TestClient, op: dict, plan_id: int) -> None:
    for c in _board(client, op, plan_id)["collections"]:
        if c["status"] == "reported":
            r = client.post("/api/subscriptions/handler/verify-collection",
                            headers=op, json={"collection_id": c["id"]})
            assert r.status_code == 200, r.text


def _allocate(client: TestClient, op: dict, round_id: int) -> dict:
    r = client.post("/api/subscriptions/handler/allocate", headers=op, json={"round_id": round_id})
    assert r.status_code == 200, r.text
    return r.json()


def _my_allocations(client: TestClient, sh: dict) -> list[dict]:
    return client.get("/api/subscriptions/my", headers=sh).json()["allocations"]


def _assert_balanced(funds: dict) -> None:
    assert funds["balanced"] is True, funds
    assert funds["conservation_lhs"] == funds["verified_collections"]
    assert funds["conservation_rhs"] == (
        funds["confirmed_net"] + funds["refunds_total"] + funds["escrow_pending"]
    )


# ---------------------------------------------------------------- 1. 预缴退差全流程（题面 67/33、退 130/70、净收 1000）
def test_prepay_full_flow_67_33_refunds_conservation(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, a)["G1"]["id"]
    round_id = _rounds(client, a, plan_id)[0]["id"]

    # 申请即全额预缴（报送），重复申请被拒
    r = _apply(client, a, plan_id, 80, 80)
    assert r.status_code == 201 and r.json()["status"] == "submitted"
    r = _apply(client, a, plan_id, 10, 80)
    assert r.status_code == 409 and "DUPLICATE_APPLICATION" in r.json()["detail"]
    r = _apply(client, b, plan_id, 40, 40)
    assert r.status_code == 201

    # 网络报送成功 ≠ 已核实：此时资金口径中已核实为 0
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 0 and funds["reported_collections"] == 1200
    _assert_balanced(funds)

    # 办理员核实预缴 → 申请生效 → 分配
    _verify_all_reported(client, op, plan_id)
    result = _allocate(client, op, round_id)
    trace = {t["requested"]: t["allocated"] for t in result["allocation_trace"]["applications"]}
    assert trace == {80: 67, 40: 33}

    board = _board(client, op, plan_id)
    alloc = {x["shares"]: x for x in board["allocations"]}
    assert alloc[67]["amount_due"] == 670 and alloc[67]["status"] == "confirmed"
    assert alloc[33]["amount_due"] == 330 and alloc[33]["status"] == "confirmed"
    refunds = sorted(board["refunds"], key=lambda x: x["amount"])
    assert [(r["amount"], r["reason"], r["status"]) for r in refunds] == [
        (70, "prepay_difference", "pending"),
        (130, "prepay_difference", "pending"),
    ]

    # 资金守恒：已核实 1200 = 净认购 1000 + 退款 200
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 1200
    assert funds["confirmed_net"] == 1000 and funds["refunds_total"] == 200
    _assert_balanced(funds)
    totals = _plans(client, op)["G1"]["totals"]
    assert totals["confirmed"] == 100 and totals["remaining"] == 0

    # 股东视角：申请/配额/退款/下一步
    my_a = client.get("/api/subscriptions/my", headers=a).json()
    assert my_a["applications"][0]["status"] == "allocated"
    assert my_a["allocations"][0]["shares"] == 67
    assert "登记回执" in my_a["allocations"][0]["next_step"]
    assert my_a["refunds"][0]["amount"] == 130
    assert "待办理员发出" in my_a["refunds"][0]["next_step"]

    # 退款状态机：A 的 130 发出并确认回执；B 的 70 发出后回执丢失
    refund_a = my_a["refunds"][0]["id"]
    refund_b = client.get("/api/subscriptions/my", headers=b).json()["refunds"][0]["id"]
    r = client.post("/api/subscriptions/handler/refunds/issue", headers=op,
                    json={"refund_id": refund_a})
    assert r.status_code == 200 and r.json()["status"] == "issued"
    r = client.post("/api/subscriptions/handler/refunds/confirm-receipt", headers=op,
                    json={"refund_id": refund_a})
    assert r.status_code == 200 and r.json()["status"] == "receipt_confirmed"
    r = client.post("/api/subscriptions/handler/refunds/issue", headers=op,
                    json={"refund_id": refund_b})
    assert r.status_code == 200
    r = client.post("/api/subscriptions/handler/refunds/mark-lost", headers=op,
                    json={"refund_id": refund_b})
    assert r.status_code == 200 and r.json()["status"] == "receipt_lost"

    # 未知退款不重复扣：不能再次发出、也不能补确认；台账仍只计 200 一次
    r = client.post("/api/subscriptions/handler/refunds/issue", headers=op,
                    json={"refund_id": refund_b})
    assert r.status_code == 409 and "REFUND_NOT_PENDING" in r.json()["detail"]
    r = client.post("/api/subscriptions/handler/refunds/confirm-receipt", headers=op,
                    json={"refund_id": refund_b})
    assert r.status_code == 409 and "REFUND_NOT_ISSUED" in r.json()["detail"]
    funds = _funds(client, op, plan_id)
    assert funds["refunds_total"] == 200
    assert funds["refunds_by_status"]["receipt_confirmed"] == 130
    assert funds["refunds_by_status"]["receipt_lost"] == 70
    _assert_balanced(funds)
    my_b = client.get("/api/subscriptions/my", headers=b).json()
    assert "不重复扣减" in my_b["refunds"][0]["next_step"]
    assert "可再认购余额" in my_b["refunds"][0]["next_step"]

    # 登记回执：取得回执才更新持有记录；旧回执不得双增
    alloc_a = alloc[67]["id"]
    r = client.post("/api/subscriptions/handler/register", headers=op,
                    json={"allocation_id": alloc_a, "receipt_no": "REG-G1-A-1"})
    assert r.status_code == 201 and r.json()["late"] is False
    r = client.post("/api/subscriptions/handler/register", headers=op,
                    json={"allocation_id": alloc[33]["id"], "receipt_no": "REG-G1-A-1"})
    assert r.status_code == 409 and "DUPLICATE_RECEIPT" in r.json()["detail"]
    r = client.post("/api/subscriptions/handler/register", headers=op,
                    json={"allocation_id": alloc_a, "receipt_no": "REG-G1-A-2"})
    assert r.status_code == 409 and "ALREADY_REGISTERED" in r.json()["detail"]
    board = _board(client, op, plan_id)
    assert sum(h["shares"] for h in board["holdings"] if "（A）" in h["shareholder"]) == 67
    r = client.post("/api/subscriptions/handler/register", headers=op,
                    json={"allocation_id": alloc[33]["id"], "receipt_no": "REG-G1-B-1"})
    assert r.status_code == 201

    # 本次会议登记日票额快照不变：A 仍是 100 份，不为新认购补票
    register = {row["person"]["code"]: row["shares"] for row in
                client.get("/api/register", headers=a).json()}
    assert register["A"] == 100
    proposals = {p["code"]: p for p in client.get("/api/proposals", headers=a).json()}
    tally = client.get(f"/api/proposals/{proposals['R1']['id']}/tally", headers=a).json()
    assert tally["attending_base"] == 250  # 100+40+80+30，与认购前一致


# ---------------------------------------------------------------- 2. 分配算法：余数并列按稳定股东编号
def test_allocation_tiebreak_by_stable_shareholder_number(client: TestClient, auth):
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G1"]["id"]
    round_id = _rounds(client, op, plan_id)[0]["id"]
    for code in ("A", "B", "C"):
        sh = auth.headers(client, code)
        r = _apply(client, sh, plan_id, 40, 40)
        assert r.status_code == 201
    _verify_all_reported(client, op, plan_id)
    result = _allocate(client, op, round_id)

    # 各 40×100/120 = 33 余 1/3，三并列，余份 1 份给编号最小的 A
    got = {}
    for code in ("A", "B", "C"):
        sh = auth.headers(client, code)
        allocs = _my_allocations(client, sh)
        got[code] = allocs[0]["shares"]
    assert got == {"A": 34, "B": 33, "C": 33}
    persons = {p["code"]: p["id"] for p in client.get("/api/persons", headers=op).json()}
    assert persons["A"] < persons["B"] < persons["C"]
    boosted = [t for t in result["allocation_trace"]["applications"] if t["remainder_boost"]]
    assert len(boosted) == 1 and boosted[0]["person_id"] == persons["A"]
    funds = _funds(client, op, plan_id)
    assert funds["confirmed_net"] == 1000 and funds["refunds_total"] == 200
    _assert_balanced(funds)


# ---------------------------------------------------------------- 3. 配额确认前方案撤回
def test_withdraw_before_allocation_refunds_verified_prepay(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G1"]["id"]
    round_id = _rounds(client, op, plan_id)[0]["id"]

    _apply(client, a, plan_id, 80, 80)
    _apply(client, b, plan_id, 40, 40)
    # 只核实 A 的预缴；B 的 400 仅报送未核实
    board = _board(client, op, plan_id)
    a_collection = next(c for c in board["collections"] if "（A）" in c["shareholder"])
    r = client.post("/api/subscriptions/handler/verify-collection", headers=op,
                    json={"collection_id": a_collection["id"]})
    assert r.status_code == 200

    r = client.post("/api/subscriptions/handler/withdraw", headers=op,
                    json={"plan_id": plan_id, "reason": "虚构：发行窗口变化，配额确认前撤回"})
    assert r.status_code == 200 and r.json()["status"] == "withdrawn"

    board = _board(client, op, plan_id)
    apps = {a_["status"] for a_ in board["applications"]}
    assert apps == {"withdrawn"}
    # A 的已核实 800 全额转退款；B 的未核实报送款作废、不产生退款
    assert [(x["amount"], x["reason"]) for x in board["refunds"]] == [(800, "plan_withdrawn")]
    b_collection = next(c for c in board["collections"] if "（B）" in c["shareholder"])
    assert b_collection["status"] == "voided"
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 800 and funds["refunds_total"] == 800
    assert funds["confirmed_net"] == 0 and funds["escrow_pending"] == 0
    _assert_balanced(funds)

    # 撤回后申请/分配/开轮全部拒绝
    r = _apply(client, a, plan_id, 5, 80)
    assert r.status_code == 400 and "PLAN_NOT_OPEN" in r.json()["detail"]
    r = client.post("/api/subscriptions/handler/allocate", headers=op, json={"round_id": round_id})
    assert r.status_code == 400 and "PLAN_NOT_OPEN" in r.json()["detail"]
    r = client.post("/api/subscriptions/handler/open-round", headers=op, json={"plan_id": plan_id})
    assert r.status_code == 400 and "PLAN_NOT_OPEN" in r.json()["detail"]
    my_a = client.get("/api/subscriptions/my", headers=a).json()
    assert "退款" in my_a["applications"][0]["next_step"]


# ---------------------------------------------------------------- 4. 先配后缴：部分缴款、逾期回收、二轮上限与余量
def test_pay_after_partial_reclaim_and_second_round_cap(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G2"]["id"]
    round1 = _rounds(client, op, plan_id)[0]

    # 申请即有效（后缴模式无预缴）
    r = _apply(client, a, plan_id, 80, 80)
    assert r.status_code == 201 and r.json()["status"] == "valid"
    _apply(client, b, plan_id, 40, 40)
    _allocate(client, op, round1["id"])

    allocs_a = _my_allocations(client, a)
    allocs_b = _my_allocations(client, b)
    assert allocs_a[0]["shares"] == 67 and allocs_a[0]["amount_due"] == 670
    assert allocs_a[0]["status"] == "pending_payment"
    assert allocs_b[0]["shares"] == 33 and allocs_b[0]["amount_due"] == 330
    assert allocs_a[0]["pay_deadline"] is not None

    # A 缴 670：报送成功但配额不因网络成功而成立
    r = client.post("/api/subscriptions/payments", headers=a,
                    json={"allocation_id": allocs_a[0]["id"], "amount": 670})
    assert r.status_code == 201 and r.json()["status"] == "reported"
    assert _my_allocations(client, a)[0]["status"] == "pending_payment"
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 0 and funds["reported_collections"] == 670
    _assert_balanced(funds)
    _verify_all_reported(client, op, plan_id)
    assert _my_allocations(client, a)[0]["status"] == "confirmed"

    # B 只缴部分金额 200（核实后仍待缴）；再缴 200 超出剩余应缴被拒
    r = client.post("/api/subscriptions/payments", headers=b,
                    json={"allocation_id": allocs_b[0]["id"], "amount": 200})
    assert r.status_code == 201
    _verify_all_reported(client, op, plan_id)
    mine_b = _my_allocations(client, b)[0]
    assert mine_b["status"] == "pending_payment" and mine_b["paid_verified"] == 200
    r = client.post("/api/subscriptions/payments", headers=b,
                    json={"allocation_id": allocs_b[0]["id"], "amount": 200})
    assert r.status_code == 400 and "OVERPAYMENT" in r.json()["detail"]

    # 未到期不能回收；演示调整期限到过去后回收 B 的 33 份
    r = client.post("/api/subscriptions/handler/reclaim", headers=op, json={"round_id": round1["id"]})
    assert r.status_code == 400 and "RECLAIM_NOT_DUE" in r.json()["detail"]
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    r = client.post("/api/subscriptions/handler/pay-deadline", headers=op,
                    json={"round_id": round1["id"], "new_deadline": past})
    assert r.status_code == 200
    r = client.post("/api/subscriptions/handler/reclaim", headers=op, json={"round_id": round1["id"]})
    assert r.status_code == 200 and r.json()["reclaimed"] == [
        {"allocation_id": allocs_b[0]["id"], "shares": 33}
    ]
    # 只回收 B 的 33；已核实部分缴款 200 转退款
    assert _my_allocations(client, b)[0]["status"] == "reclaimed"
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 870
    assert funds["confirmed_net"] == 670 and funds["refunds_total"] == 200
    _assert_balanced(funds)
    totals = _plans(client, op)["G2"]["totals"]
    assert totals["reclaimed"] == 33 and totals["remaining"] == 33

    # 开第二轮：可认购 33；A 在上限 80 内只能再申请 13
    r = client.post("/api/subscriptions/handler/open-round", headers=op, json={"plan_id": plan_id})
    assert r.status_code == 201 and r.json()["available_shares"] == 33
    round2_id = r.json()["id"]
    r = _apply(client, a, plan_id, 20, 80)
    assert r.status_code == 400 and "CAP_EXCEEDED" in r.json()["detail"]
    r = _apply(client, a, plan_id, 13, 80)
    assert r.status_code == 201
    _allocate(client, op, round2_id)
    alloc_a2 = _my_allocations(client, a)[1]
    assert alloc_a2["shares"] == 13 and alloc_a2["amount_due"] == 130
    r = client.post("/api/subscriptions/payments", headers=a,
                    json={"allocation_id": alloc_a2["id"], "amount": 130})
    assert r.status_code == 201
    _verify_all_reported(client, op, plan_id)

    # 余 20 仍待新一轮认购，不为售完强分给 A
    totals = _plans(client, op)["G2"]["totals"]
    assert totals["remaining"] == 20 and totals["confirmed"] == 80
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 1000
    assert funds["confirmed_net"] == 800 and funds["refunds_total"] == 200
    _assert_balanced(funds)
    r = client.post("/api/subscriptions/handler/open-round", headers=op, json={"plan_id": plan_id})
    assert r.status_code == 201 and r.json()["available_shares"] == 20


# ---------------------------------------------------------------- 5. 未核实缴款不算数：回收不产生退款
def test_unverified_payment_reclaimed_without_refund(client: TestClient, auth):
    a = auth.headers(client, "A")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G2"]["id"]
    round1 = _rounds(client, op, plan_id)[0]

    _apply(client, a, plan_id, 80, 80)
    _allocate(client, op, round1["id"])
    alloc = _my_allocations(client, a)[0]
    # 网络返回成功（已报送 670），但办理员始终未核实
    r = client.post("/api/subscriptions/payments", headers=a,
                    json={"allocation_id": alloc["id"], "amount": 670})
    assert r.status_code == 201
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    client.post("/api/subscriptions/handler/pay-deadline", headers=op,
                json={"round_id": round1["id"], "new_deadline": past})
    r = client.post("/api/subscriptions/handler/reclaim", headers=op, json={"round_id": round1["id"]})
    assert r.status_code == 200

    board = _board(client, op, plan_id)
    assert board["refunds"] == []  # 未核实资金不产生退款
    assert board["collections"][0]["status"] == "voided"
    funds = _funds(client, op, plan_id)
    assert funds["verified_collections"] == 0 and funds["voided_collections"] == 670
    assert funds["refunds_total"] == 0
    _assert_balanced(funds)
    assert _plans(client, op)["G2"]["totals"]["remaining"] == 100


# ---------------------------------------------------------------- 6. 登记迟到与会议快照
def test_late_registration_marks_late_and_keeps_meeting_snapshot(client: TestClient, auth, db):
    a = auth.headers(client, "A")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G1"]["id"]
    round_id = _rounds(client, op, plan_id)[0]["id"]
    _apply(client, a, plan_id, 80, 80)
    _verify_all_reported(client, op, plan_id)
    _allocate(client, op, round_id)
    alloc = _my_allocations(client, a)[0]
    assert alloc["shares"] == 80  # 唯一申请人，未超额，全额分得

    # 回执晚于预期登记时间到达（登记迟到）：仍受理并标记 late
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.id == plan_id))
    plan.registration_expected_by = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()
    r = client.post("/api/subscriptions/handler/register", headers=op,
                    json={"allocation_id": alloc["id"], "receipt_no": "REG-LATE-1"})
    assert r.status_code == 201 and r.json()["late"] is True
    my = client.get("/api/subscriptions/my", headers=a).json()
    assert my["holdings"][0]["shares"] == 80 and my["holdings"][0]["late"] is True
    assert "快照" in my["allocations"][0]["next_step"]

    # 会议登记日名册与计票分母均不受新认购影响
    register = {row["person"]["code"]: row["shares"] for row in
                client.get("/api/register", headers=a).json()}
    assert register["A"] == 100
    proposals = {p["code"]: p for p in client.get("/api/proposals", headers=a).json()}
    tally = client.get(f"/api/proposals/{proposals['R1']['id']}/tally", headers=a).json()
    assert tally["attending_base"] == 250


# ---------------------------------------------------------------- 7. 申请上限与资格名册
def test_caps_and_eligibility_guards(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    d = auth.headers(client, "D")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G2"]["id"]

    # D 不在资格名册
    r = _apply(client, d, plan_id, 10, 10)
    assert r.status_code == 403 and "NOT_ELIGIBLE" in r.json()["detail"]
    # 申请份数不得超过申报上限
    r = _apply(client, a, plan_id, 90, 80)
    assert r.status_code == 400 and "REQUEST_EXCEEDS_CAP" in r.json()["detail"]
    r = _apply(client, a, plan_id, 80, 80)
    assert r.status_code == 201
    r = _apply(client, b, plan_id, 40, 40)
    assert r.status_code == 201

    # 第一轮 A/B 各分得 67/33；A 缴足、B 逾期未缴被回收 33，开第二轮后按仍占配额扣减上限
    round1 = _rounds(client, op, plan_id)[0]
    _allocate(client, op, round1["id"])
    alloc_a = _my_allocations(client, a)[0]
    alloc_b = _my_allocations(client, b)[0]
    assert alloc_a["amount_due"] == 670 and alloc_b["amount_due"] == 330
    client.post("/api/subscriptions/payments", headers=a,
                json={"allocation_id": alloc_a["id"], "amount": 670})
    _verify_all_reported(client, op, plan_id)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    client.post("/api/subscriptions/handler/pay-deadline", headers=op,
                json={"round_id": round1["id"], "new_deadline": past})
    r = client.post("/api/subscriptions/handler/reclaim", headers=op, json={"round_id": round1["id"]})
    assert r.status_code == 200
    r = client.post("/api/subscriptions/handler/open-round", headers=op, json={"plan_id": plan_id})
    assert r.status_code == 201 and r.json()["available_shares"] == 33
    # 申报上限首次申报后固定；仍占 67 份时最多再申请 13
    r = _apply(client, a, plan_id, 10, 90)
    assert r.status_code == 400 and "CAP_MISMATCH" in r.json()["detail"]
    r = _apply(client, a, plan_id, 20, 80)
    assert r.status_code == 400 and "CAP_EXCEEDED" in r.json()["detail"]
    r = _apply(client, a, plan_id, 13, 80)
    assert r.status_code == 201


# ---------------------------------------------------------------- 8. 角色与越权
def test_role_and_privacy_guards(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    sec = auth.headers(client, "SEC")
    aud = auth.headers(client, "AUD")
    op = auth.headers(client, "OP")
    plan_id = _plans(client, op)["G2"]["id"]

    # 股东/秘书都不能执行办理动作：秘书无法临时照顾任何人
    round1 = _rounds(client, op, plan_id)[0]
    for headers in (a, sec):
        r = client.post("/api/subscriptions/handler/allocate", headers=headers,
                        json={"round_id": round1["id"]})
        assert r.status_code == 403
        r = client.post("/api/subscriptions/handler/withdraw", headers=headers,
                        json={"plan_id": plan_id, "reason": "x"})
        assert r.status_code == 403
    # 股东看不到全局看板；复核只读可见
    assert client.get(f"/api/subscriptions/plans/{plan_id}/board", headers=a).status_code == 403
    assert client.get(f"/api/subscriptions/plans/{plan_id}/board", headers=aud).status_code == 200
    # 未登录 401
    assert client.get("/api/subscriptions/plans").status_code == 401

    # 他人配额不能代缴
    _apply(client, a, plan_id, 80, 80)
    _allocate(client, op, round1["id"])
    alloc = _my_allocations(client, a)[0]
    r = client.post("/api/subscriptions/payments", headers=b,
                    json={"allocation_id": alloc["id"], "amount": 10})
    assert r.status_code == 403 and "NOT_YOURS" in r.json()["detail"]
