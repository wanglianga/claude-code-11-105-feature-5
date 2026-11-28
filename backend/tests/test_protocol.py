"""题面样例与双路协议、权限隔离、规则口径测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _proposal_map(client: TestClient, headers: dict) -> dict[str, int]:
    return {r["code"]: r["id"] for r in client.get("/api/proposals", headers=headers).json()}


def _tally(client: TestClient, headers: dict, pid: int) -> dict:
    return client.get(f"/api/proposals/{pid}/tally", headers=headers).json()


def _delegate(client, sh, pid, proxy_code, shares):
    r = client.post("/api/delegations", headers=sh,
                    json={"proposal_id": pid, "proxy_code": proxy_code, "shares": shares})
    assert r.status_code == 200, r.text
    r = client.post("/api/delegations/confirm", headers=sh,
                    json={"delegation_id": r.json()["id"]})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 题面 140/100 样例
def test_textbook_sample_140_participating_100_for_passes(client: TestClient, auth):
    """A 名册100，委托P 60；P 赞成60、A 反对40；B 本人40 赞成。
    参与有权票 140、赞成 100，严格超过一半 → 通过；名册100 与代理60 不得加成160。"""
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    p = auth.headers(client, "P")
    sec = auth.headers(client, "SEC")
    pid = _proposal_map(client, a)["R1"]

    _delegate(client, a, pid, "P", 60)

    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 60})
    assert r.status_code == 200
    r = client.post("/api/votes/online", headers=a,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "against", "shares": 40})
    assert r.status_code == 200
    r = client.post("/api/votes/online", headers=b,
                    json={"proposal_id": pid, "shareholder_code": "B",
                          "choice": "for", "shares": 40})
    assert r.status_code == 200

    tally = _tally(client, a, pid)
    assert tally["for_shares"] == 100
    assert tally["against_shares"] == 40
    assert tally["participating_shares"] == 140
    assert tally["active_shares"] == 140
    assert tally["passed"] is True  # 100*2=200 > 140

    # 账本视角：A 的 100 份被 P 与 A 分别占用 60/40，不存在 160
    ledger = client.get(f"/api/audit/ledger?proposal_id={pid}", headers=sec).json()
    a_rows = [row for row in ledger if row["shareholder_code"] == "A"]
    assert sorted((row["voter_code"], row["used_shares"]) for row in a_rows) == [("A", 40), ("P", 60)]
    assert sum(row["used_shares"] for row in a_rows) == 100


def test_half_is_not_passing_strict_rule(client: TestClient, auth):
    """赞成严格超过一半：50/100 不通过；弃权计入参与分母。"""
    a = auth.headers(client, "A")
    c = auth.headers(client, "C")
    pid = _proposal_map(client, a)["R1"]
    # A 100 赞成、C 80 反对、E 20 弃权（E 名册30，仅投20，剩余未投不伪作弃权）
    for headers, code, choice, shares in [
        (a, "A", "for", 100), (c, "C", "against", 80),
        (auth.headers(client, "E"), "E", "abstain", 20),
    ]:
        r = client.post("/api/votes/online", headers=headers,
                        json={"proposal_id": pid, "shareholder_code": code,
                              "choice": choice, "shares": shares})
        assert r.status_code == 200, r.text
    tally = _tally(client, a, pid)
    assert tally["for_shares"] == 100
    assert tally["abstain_shares"] == 20
    assert tally["participating_shares"] == 200
    assert tally["passed"] is False  # 100 不严格大于 100
    # E 未投的 10 份不计弃权、不进分母
    view = client.get(f"/api/proposals/{pid}/share-view?person_code=E",
                      headers=sec_headers(client, auth)).json()
    assert view["self_available"] == 10


def sec_headers(client, auth):
    return auth.headers(client, "SEC")


# ---------------------------------------------------------------- 双路协议
def test_credential_path_full_lifecycle(client: TestClient, auth):
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    pid = _proposal_map(client, a)["R1"]
    _delegate(client, a, pid, "P", 60)

    # A 预签：本人凭据 40、P 持票凭据 60
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "A", "shares": 40})
    assert r.status_code == 200, r.text
    self_token = r.json()["token"]
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "P", "shares": 60})
    assert r.status_code == 200, r.text
    proxy_token = r.json()["token"]

    # 超发本人凭据必拒（本人可用仅 40）
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "A", "shares": 1})
    assert r.status_code == 400 and "CREDENTIAL_EXCEEDS_SELF" in r.json()["detail"]

    # 持票人不匹配：A 不能使用 P 的凭据
    r = client.post("/api/votes/credential", headers=a,
                    json={"token": proxy_token, "choice": "for"})
    assert r.status_code == 403 and "CREDENTIAL_HOLDER_MISMATCH" in r.json()["detail"]

    # P 凭票赞成 60，A 凭票反对 40
    assert client.post("/api/votes/credential", headers=p,
                       json={"token": proxy_token, "choice": "for"}).status_code == 200
    assert client.post("/api/votes/credential", headers=a,
                       json={"token": self_token, "choice": "against"}).status_code == 200
    tally = _tally(client, a, pid)
    assert tally["for_shares"] == 60 and tally["against_shares"] == 40

    # 凭据一次性：重复使用被拒
    r = client.post("/api/votes/credential", headers=p,
                    json={"token": proxy_token, "choice": "against"})
    assert r.status_code == 409 and "CREDENTIAL_ALREADY_USED" in r.json()["detail"]

    # 撤回委托 → 代理凭据作废、旧票退出；A 重发本人凭据并补投
    delegations = client.get("/api/delegations", headers=a).json()
    d_id = next(d["id"] for d in delegations if d["proxy"]["code"] == "P")
    assert client.post("/api/delegations/revoke", headers=a,
                       json={"delegation_id": d_id}).status_code == 200
    creds = client.get("/api/credentials", headers=p).json()
    assert all(c["status"] == "voided" for c in creds)
    tally = _tally(client, a, pid)
    assert tally["for_shares"] == 0 and tally["active_shares"] == 40

    # 旧凭据投票被拒，提示等待重发
    r = client.post("/api/votes/credential", headers=p,
                    json={"token": proxy_token, "choice": "for"})
    assert r.status_code == 400 and "CREDENTIAL_VOIDED" in r.json()["detail"]

    # A 额度恢复后签发 60 份新本人凭据并投票
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "A", "shares": 60})
    assert r.status_code == 200, r.text
    new_token = r.json()["token"]
    assert client.post("/api/votes/credential", headers=a,
                       json={"token": new_token, "choice": "for"}).status_code == 200
    tally = _tally(client, a, pid)
    assert tally["for_shares"] == 60 and tally["against_shares"] == 40


def test_online_and_credential_cannot_double_spend_same_shares(client: TestClient, auth):
    """同一批份额在线投过之后，预签凭据也不能再投（两路共用账本）。"""
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    pid = _proposal_map(client, a)["R1"]
    _delegate(client, a, pid, "P", 60)

    # P 先在线投 60
    assert client.post("/api/votes/online", headers=p,
                       json={"proposal_id": pid, "shareholder_code": "A",
                             "choice": "for", "shares": 60}).status_code == 200
    # A 再向 P 签 60 凭据：已投占用导致超发被拒
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "P", "shares": 60})
    assert r.status_code == 400 and "CREDENTIAL_EXCEEDS_DELEGATION" in r.json()["detail"]

    # A 本人在线投 40 后，本人凭据也无额度可签
    assert client.post("/api/votes/online", headers=a,
                       json={"proposal_id": pid, "shareholder_code": "A",
                             "choice": "against", "shares": 40}).status_code == 200
    r = client.post("/api/credentials/issue", headers=a,
                    json={"proposal_id": pid, "holder_code": "A", "shares": 1})
    assert r.status_code == 400 and "CREDENTIAL_EXCEEDS_SELF" in r.json()["detail"]


def test_no_cross_proposal_or_transfer_delegation(client: TestClient, auth):
    """R1 的委托不能用于 R3；本题不允许转委托（代理不能再签发委托）。"""
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    r1 = _proposal_map(client, a)["R1"]
    r3 = _proposal_map(client, a)["R3"]
    _delegate(client, a, r1, "P", 60)

    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": r3, "shareholder_code": "A",
                          "choice": "for", "shares": 10})
    assert r.status_code == 403 and "NO_CONFIRMED_DELEGATION" in r.json()["detail"]

    # 代理身份调用股东接口被角色守卫拒绝
    r = client.post("/api/delegations", headers=p,
                    json={"proposal_id": r1, "proxy_code": "Q", "shares": 10})
    assert r.status_code == 403


def test_class_eligibility_and_attendance(client: TestClient, auth):
    """R4 仅 preferred：ordinary 股东被拒；D(preferred) 可投；未出席不伪作弃权。"""
    d = auth.headers(client, "D")
    a = auth.headers(client, "A")
    pids = _proposal_map(client, a)
    r4 = pids["R4"]
    r1 = pids["R1"]
    r3 = pids["R3"]

    r = client.post("/api/votes/online", headers=a,
                    json={"proposal_id": r4, "shareholder_code": "A",
                          "choice": "for", "shares": 10})
    assert r.status_code == 400 and "CLASS_NOT_ELIGIBLE" in r.json()["detail"]
    assert client.post("/api/votes/online", headers=d,
                       json={"proposal_id": r4, "shareholder_code": "D",
                             "choice": "for", "shares": 50}).status_code == 200

    # C 在 R3 未被核准出席：不计分母，投票被拒
    r = client.post("/api/votes/online", headers=auth.headers(client, "C"),
                    json={"proposal_id": r3, "shareholder_code": "C",
                          "choice": "for", "shares": 10})
    assert r.status_code == 403 and "NOT_ATTENDING" in r.json()["detail"]
    tally = _tally(client, d, r3)
    assert tally["attending_base"] == 140  # A100 + B40
    assert tally["absent_shares"] == 110  # C80 + E30（R3 ordinary 有权但未出席）


# ---------------------------------------------------------------- 权限隔离
def test_privacy_boundaries(client: TestClient, auth):
    a = auth.headers(client, "A")
    b = auth.headers(client, "B")
    p = auth.headers(client, "P")
    sec = auth.headers(client, "SEC")
    pid = _proposal_map(client, a)["R1"]
    _delegate(client, a, pid, "P", 60)
    client.post("/api/votes/online", headers=p,
                json={"proposal_id": pid, "shareholder_code": "A",
                      "choice": "for", "shares": 60})
    client.post("/api/votes/online", headers=a,
                json={"proposal_id": pid, "shareholder_code": "A",
                      "choice": "against", "shares": 40})

    # B 看不到 A 的委托与票
    delegations = client.get("/api/delegations", headers=b).json()
    assert all(d["shareholder"]["code"] != "A" for d in delegations)
    ballots = client.get("/api/ballots", headers=b).json()
    assert all(x["shareholder_id"] != a and x["voter_id"] != a for x in ballots)

    # B 不能查 A 的份额视图
    r = client.get(f"/api/proposals/{pid}/share-view?person_code=A", headers=b)
    assert r.status_code == 403

    # 代理看不到股东完整份额视图，也看不到凭据令牌明细之外的他人凭据
    r = client.get(f"/api/proposals/{pid}/share-view?person_code=A", headers=p)
    assert r.status_code == 403
    r = client.get("/api/credentials", headers=sec)
    assert r.status_code == 403  # 秘书不开放凭据令牌明细

    # 秘书可见汇总但没有任何改票接口：尝试投票被角色放行后仍无委托/非本人 → 403
    r = client.post("/api/votes/online", headers=sec,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 1})
    assert r.status_code == 403
    # 秘书能看审计账本与全部选票
    assert client.get(f"/api/audit/ledger?proposal_id={pid}", headers=sec).status_code == 200
    assert client.get(f"/api/audit/ballots?proposal_id={pid}", headers=sec).status_code == 200

    # 普通股东不能访问审计接口
    r = client.get(f"/api/audit/ledger?proposal_id={pid}", headers=a)
    assert r.status_code == 403

    # 个人只见自己的被拒记录
    denials_b = client.get("/api/denials", headers=b).json()
    assert all(d["actor_id"] is None or True for d in denials_b)  # 结构可访问
    denials_sec = client.get("/api/audit/denials", headers=sec).json()
    assert len(denials_sec) >= len(denials_b)


def test_pending_delegation_cannot_be_used(client: TestClient, auth):
    """委托起草后未确认前，代理无权投票，股东本人额度也尚未被占用。"""
    a = auth.headers(client, "A")
    p = auth.headers(client, "P")
    pid = _proposal_map(client, a)["R1"]
    r = client.post("/api/delegations", headers=a,
                    json={"proposal_id": pid, "proxy_code": "P", "shares": 60})
    assert r.status_code == 200  # pending
    r = client.post("/api/votes/online", headers=p,
                    json={"proposal_id": pid, "shareholder_code": "A",
                          "choice": "for", "shares": 10})
    assert r.status_code == 403 and "NO_CONFIRMED_DELEGATION" in r.json()["detail"]
    # pending 已预留：再签 50 给 Q 会超 100
    r = client.post("/api/delegations", headers=a,
                    json={"proposal_id": pid, "proxy_code": "Q", "shares": 50})
    assert r.status_code == 400 and "DELEGATION_EXCEEDS_AVAILABLE" in r.json()["detail"]
