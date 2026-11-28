import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  Card,
  DenialsPanel,
  NotesPanel,
  Notice,
  StatusBadge,
  useNotice,
} from "../components";
import type {
  BoardData,
  Denial,
  FundsOverview,
  Note,
  RosterEntry,
  SubscriptionPlan,
  SubscriptionRound,
} from "../types";

const MODE_LABEL: Record<string, string> = {
  prepay: "预缴退差（申请即全额预缴，分配后退差额）",
  pay_after: "先配后缴（先给待缴配额，缴款核实足额后认购成立）",
};

const REFUND_REASON: Record<string, string> = {
  prepay_difference: "预缴退差",
  plan_withdrawn: "方案撤回",
  reclaimed_partial: "回收时已缴部分",
};

export default function HandlerView() {
  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [rounds, setRounds] = useState<SubscriptionRound[]>([]);
  const [funds, setFunds] = useState<FundsOverview | null>(null);
  const [board, setBoard] = useState<BoardData | null>(null);
  const [roster, setRoster] = useState<RosterEntry[]>([]);
  const [notes, setNotes] = useState<Note[]>([]);
  const [denials, setDenials] = useState<Denial[]>([]);
  const notice = useNotice();

  const plan = useMemo(() => plans.find((p) => p.id === pid) ?? null, [plans, pid]);

  const refresh = useCallback(async () => {
    if (!pid) return;
    const [detail, b, r, n, d] = await Promise.all([
      api.subPlanDetail(pid),
      api.subBoard(pid),
      api.subRoster(pid),
      api.notes(),
      api.denials(),
    ]);
    setRounds(detail.rounds);
    setFunds(detail.funds);
    setBoard(b);
    setRoster(r);
    setNotes(n);
    setDenials(d);
  }, [pid]);

  useEffect(() => {
    api.subPlans().then((rows) => {
      setPlans(rows);
      if (rows.length) setPid((cur) => cur ?? rows[0].id);
    });
  }, []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [refresh]);

  const run = (fn: () => Promise<unknown>, ok: string) => notice.run(async () => {
    await fn();
    await refresh();
  }, ok);

  return (
    <div className="grid">
      <div className="pill-row">
        {plans.map((p) => (
          <button key={p.id} className={pid === p.id ? "active" : ""} onClick={() => setPid(p.id)}>
            {p.code} · {p.mode === "prepay" ? "预缴退差" : "先配后缴"}
          </button>
        ))}
      </div>
      <Notice error={notice.error} success={notice.success} />

      {plan && (
        <Card title={`${plan.code} · ${plan.title}`}>
          <p className="muted" style={{ marginTop: 0 }}>
            {plan.detail}
            <br />
            {plan.approved_ref} · {MODE_LABEL[plan.mode]} · <StatusBadge value={plan.status} />
            {plan.withdraw_reason ? ` · 撤回原因：${plan.withdraw_reason}` : ""}
          </p>
          <div className="grid cols-3">
            <div className="stat"><div className="k">发行总份 / 单价</div>
              <div className="v">{plan.totals.total_shares} 份 × {plan.price_per_share} 元</div></div>
            <div className="stat"><div className="k">待缴 / 已缴（认购成立）</div>
              <div className="v">{plan.totals.pending_payment} / {plan.totals.confirmed}</div></div>
            <div className="stat"><div className="k">已登记 / 回收 / 发行剩余</div>
              <div className="v">{plan.totals.registered} / {plan.totals.reclaimed} / {plan.totals.remaining}</div></div>
          </div>
          <p className="muted">
            资格名册（虚构）：{roster.map((r) => `${r.code}·${r.name}`).join("、") || "—"}；
            名册外股东不能申报。办理员只按固定规则办理，秘书没有任何认购写接口。
          </p>
        </Card>
      )}

      {funds && <FundsCard funds={funds} />}

      {plan && board && (
        <RoundActions
          plan={plan}
          rounds={rounds}
          board={board}
          run={run}
        />
      )}

      {board && (
        <Card title={`待核实收款（网络报送成功 ≠ 资金已核实，核实后才入资金口径）`}>
          <table>
            <thead>
              <tr><th>股东</th><th>用途</th><th>金额（元）</th><th>虚构流水号</th><th>状态</th><th>操作</th></tr>
            </thead>
            <tbody>
              {board.collections.filter((c) => c.status === "reported").length === 0 && (
                <tr><td colSpan={6} className="muted">暂无待核实收款</td></tr>
              )}
              {board.collections.filter((c) => c.status === "reported").map((c) => (
                <tr key={c.id}>
                  <td>{c.shareholder}</td>
                  <td>{c.purpose === "prepay" ? "申请预缴" : "配额缴款"}</td>
                  <td>{c.amount}</td>
                  <td className="mono">{c.reference}</td>
                  <td><StatusBadge value={c.status} /></td>
                  <td>
                    <button onClick={() => run(() => api.subVerifyCollection(c.id), "已核实入账")}>
                      核实入账
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {board.collections.some((c) => c.status !== "reported") && (
            <>
              <h3>历史收款</h3>
              <table>
                <thead>
                  <tr><th>股东</th><th>用途</th><th>金额（元）</th><th>流水号</th><th>状态</th><th>说明</th></tr>
                </thead>
                <tbody>
                  {board.collections.filter((c) => c.status !== "reported").map((c) => (
                    <tr key={c.id}>
                      <td>{c.shareholder}</td>
                      <td>{c.purpose === "prepay" ? "申请预缴" : "配额缴款"}</td>
                      <td>{c.amount}</td>
                      <td className="mono">{c.reference}</td>
                      <td><StatusBadge value={c.status} /></td>
                      <td className="muted">{c.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Card>
      )}

      {board && plan && <AllocationsCard board={board} plan={plan} run={run} />}
      {board && <RefundsCard board={board} run={run} />}

      {board && (
        <Card title="认购申请（每轮固定有效申请，同一股东每轮至多一份）">
          <table>
            <thead>
              <tr><th>#</th><th>轮次</th><th>股东</th><th>申请份数</th><th>申报上限</th><th>状态</th><th>时间</th></tr>
            </thead>
            <tbody>
              {board.applications.length === 0 && (
                <tr><td colSpan={7} className="muted">暂无申请</td></tr>
              )}
              {board.applications.map((a) => (
                <tr key={a.id}>
                  <td>{a.id}</td>
                  <td>第 {a.round_no} 轮</td>
                  <td>{a.shareholder}</td>
                  <td>{a.requested_shares}</td>
                  <td>{a.declared_cap}</td>
                  <td><StatusBadge value={a.status} override={{ withdrawn: "已废止" }} /></td>
                  <td className="muted">{new Date(a.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {board && (
        <Card title="登记回执与持有记录（取得回执才更新持有；旧回执不得双增）">
          <table>
            <thead>
              <tr><th>回执号</th><th>配额</th><th>份数</th><th>迟到</th><th>说明</th><th>入账时间</th></tr>
            </thead>
            <tbody>
              {board.receipts.length === 0 && (
                <tr><td colSpan={6} className="muted">暂无登记回执</td></tr>
              )}
              {board.receipts.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.receipt_no}</td>
                  <td>#{r.allocation_id}</td>
                  <td>{r.shares}</td>
                  <td>{r.late ? "迟到回执" : "准时"}</td>
                  <td className="muted">{r.note}</td>
                  <td className="muted">{new Date(r.received_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>持有记录（仅由登记回执生成）</h3>
          <table>
            <thead>
              <tr><th>股东</th><th>份数</th><th>来源配额</th><th>登记时间</th></tr>
            </thead>
            <tbody>
              {board.holdings.length === 0 && (
                <tr><td colSpan={4} className="muted">暂无持有记录</td></tr>
              )}
              {board.holdings.map((h) => (
                <tr key={h.id}>
                  <td>{h.shareholder}</td>
                  <td>{h.shares}</td>
                  <td>#{h.allocation_id}</td>
                  <td className="muted">{new Date(h.registered_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <div className="grid cols-2">
        <NotesPanel notes={notes} />
        <DenialsPanel denials={denials} />
      </div>
    </div>
  );
}

export function FundsCard({ funds }: { funds: FundsOverview }) {
  return (
    <Card title={`资金守恒核验（${funds.plan_code}，单位：元）`}>
      <div className="grid cols-3">
        <div className="stat"><div className="k">已核实收款</div><div className="v">{funds.verified_collections}</div></div>
        <div className="stat"><div className="k">认购成立净额</div><div className="v for">{funds.confirmed_net}</div></div>
        <div className="stat"><div className="k">退款合计（含未知）</div><div className="v against">{funds.refunds_total}</div></div>
      </div>
      <div className="grid cols-3" style={{ marginTop: 10 }}>
        <div className="stat"><div className="k">在途待决（有效预缴/待缴已核实）</div><div className="v abstain">{funds.escrow_pending}</div></div>
        <div className="stat"><div className="k">守恒式：收款 = 净额 + 退款 + 在途</div>
          <div className="v" style={{ color: funds.balanced ? "var(--green)" : "var(--red)" }}>
            {funds.conservation_lhs} = {funds.conservation_rhs} {funds.balanced ? "✓" : "✗"}
          </div></div>
        <div className="stat"><div className="k">未核实报送 / 已作废（不入口径）</div>
          <div className="v">{funds.reported_collections} / {funds.voided_collections}</div></div>
      </div>
      <p className="muted" style={{ marginBottom: 0 }}>
        退款分布：待退 {funds.refunds_by_status.pending ?? 0} · 已发出 {funds.refunds_by_status.issued ?? 0} ·
        回执确认 {funds.refunds_by_status.receipt_confirmed ?? 0} · 回执丢失（未知，只计一次）{" "}
        {funds.refunds_by_status.receipt_lost ?? 0}。{funds.note}
      </p>
    </Card>
  );
}

function RoundActions({
  plan,
  rounds,
  board,
  run,
}: {
  plan: SubscriptionPlan;
  rounds: SubscriptionRound[];
  board: BoardData;
  run: (fn: () => Promise<unknown>, ok: string) => Promise<boolean>;
}) {
  const [withdrawReason, setWithdrawReason] = useState("虚构：发行窗口变化，配额确认前撤回");
  const [deadline, setDeadline] = useState("");
  const [regExpected, setRegExpected] = useState("");
  const collecting = rounds.find((r) => r.status === "collecting");
  const allocated = rounds.filter((r) => r.status === "allocated");
  const validCount = board.applications.filter(
    (a) => a.status === "valid" && a.round_no === collecting?.round_no,
  ).length;

  return (
    <Card title="轮次与办理动作（每轮有效申请与规则在分配时固定）">
      <table>
        <thead>
          <tr><th>轮次</th><th>状态</th><th>可分配份数</th><th>缴款期限</th><th>分配时间</th></tr>
        </thead>
        <tbody>
          {rounds.map((r) => (
            <tr key={r.id}>
              <td>第 {r.round_no} 轮</td>
              <td><StatusBadge value={r.status} /></td>
              <td>{r.available_shares}</td>
              <td className="muted">{r.pay_deadline ? new Date(r.pay_deadline).toLocaleString() : "—"}</td>
              <td className="muted">{r.allocated_at ? new Date(r.allocated_at).toLocaleString() : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 10 }}>
        {collecting && plan.status === "open" && (
          <button
            onClick={() => run(() => api.subAllocate(collecting.id), "本轮分配完成，过程已留痕")}
            disabled={validCount === 0}
          >
            分配第 {collecting.round_no} 轮配额（当前有效申请 {validCount} 份）
          </button>
        )}
        {plan.status === "open" && !collecting && (
          <button onClick={() => run(() => api.subOpenRound(plan.id), "新一轮认购已开启")}>
            开启新一轮（发行剩余 {plan.totals.remaining} 份）
          </button>
        )}
        {plan.mode === "pay_after" && allocated.length > 0 && (
          <>
            <button
              className="secondary"
              onClick={() =>
                run(() => api.subReclaim(allocated[allocated.length - 1].id), "逾期配额已回收")
              }
            >
              回收第 {allocated[allocated.length - 1].round_no} 轮逾期配额
            </button>
            <div>
              <label>演示：调整缴款期限（用于演练到期回收）</label>
              <input
                type="datetime-local"
                value={deadline}
                onChange={(e) => setDeadline(e.target.value)}
              />
            </div>
            <button
              className="secondary"
              disabled={!deadline}
              onClick={() =>
                run(
                  () =>
                    api.subPayDeadline(
                      allocated[allocated.length - 1].id,
                      new Date(deadline).toISOString(),
                    ),
                  "缴款期限已调整（演示）",
                )
              }
            >
              调整期限
            </button>
          </>
        )}
      </div>
      {plan.status === "open" && (
        <div className="row" style={{ marginTop: 10 }}>
          <div>
            <label>撤回原因（仅配额确认前可撤回；已核实款项全退）</label>
            <input value={withdrawReason} onChange={(e) => setWithdrawReason(e.target.value)} />
          </div>
          <button
            className="danger"
            onClick={() => run(() => api.subWithdraw(plan.id, withdrawReason), "方案已撤回，款项已转退款")}
          >
            撤回方案
          </button>
        </div>
      )}
      <div className="row" style={{ marginTop: 10 }}>
        <div>
          <label>演示：调整预期登记时间（之后到达的回执标记“登记迟到”）</label>
          <input
            type="datetime-local"
            value={regExpected}
            onChange={(e) => setRegExpected(e.target.value)}
          />
        </div>
        <button
          className="secondary"
          disabled={!regExpected}
          onClick={() =>
            run(
              () => api.subRegistrationExpected(plan.id, new Date(regExpected).toISOString()),
              "预期登记时间已调整（演示）",
            )
          }
        >
          调整预期登记时间
        </button>
      </div>
      {board.rounds
        .filter((r) => r.allocation_trace)
        .map((r) => (
          <div key={r.id}>
            <h3>第 {r.round_no} 轮分配留痕（比例整数份 + 余数降序 + 编号升序，不得人为照顾）</h3>
            <table>
              <thead>
                <tr><th>申请</th><th>股东编号</th><th>申请份数</th><th>精确分数</th><th>整数份</th><th>小数余数</th><th>余数补份</th><th>实配</th></tr>
              </thead>
              <tbody>
                {r.allocation_trace!.applications.map((t) => (
                  <tr key={t.application_id}>
                    <td>#{t.application_id}</td>
                    <td>{t.person_id}</td>
                    <td>{t.requested}</td>
                    <td className="mono">{t.exact}</td>
                    <td>{t.base}</td>
                    <td className="mono">{t.remainder}</td>
                    <td>{t.remainder_boost ? "+1" : ""}</td>
                    <td><strong>{t.allocated}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </Card>
  );
}

function AllocationsCard({
  board,
  plan,
  run,
}: {
  board: BoardData;
  plan: SubscriptionPlan;
  run: (fn: () => Promise<unknown>, ok: string) => Promise<boolean>;
}) {
  const [receiptNos, setReceiptNos] = useState<Record<number, string>>({});
  return (
    <Card title="配额台账（待缴 → 认购成立 → 已登记；逾期回收 / 撤回取消）">
      <table>
        <thead>
          <tr>
            <th>#</th><th>轮次</th><th>股东</th><th>份数</th><th>应缴（元）</th><th>已核实</th>
            <th>状态</th><th>登记回执</th>
          </tr>
        </thead>
        <tbody>
          {board.allocations.length === 0 && (
            <tr><td colSpan={8} className="muted">暂无配额</td></tr>
          )}
          {board.allocations.map((al) => (
            <tr key={al.id}>
              <td>{al.id}</td>
              <td>第 {al.round_no} 轮</td>
              <td>{al.shareholder}</td>
              <td>{al.shares}</td>
              <td>{al.amount_due}</td>
              <td>{al.paid_verified}</td>
              <td><StatusBadge value={al.status} /></td>
              <td>
                {al.status === "confirmed" ? (
                  <div className="row" style={{ gap: 6 }}>
                    <input
                      placeholder={`回执号，如 REG-${plan.code}-${al.id}`}
                      value={receiptNos[al.id] ?? ""}
                      onChange={(e) =>
                        setReceiptNos((s) => ({ ...s, [al.id]: e.target.value }))
                      }
                    />
                    <button
                      className="secondary"
                      disabled={!receiptNos[al.id]}
                      onClick={() =>
                        run(
                          () => api.subRegister(al.id, receiptNos[al.id]),
                          "登记回执已入账，持有记录已更新（会议票额快照不变）",
                        )
                      }
                    >
                      录入回执
                    </button>
                  </div>
                ) : (
                  <span className="muted">
                    {al.status === "registered" ? "已登记" : "须认购成立后登记"}
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function RefundsCard({
  board,
  run,
}: {
  board: BoardData;
  run: (fn: () => Promise<unknown>, ok: string) => Promise<boolean>;
}) {
  return (
    <Card title="退款台账（回执丢失的未知款只计一次：不重复扣、不转为可再认购余额）">
      <table>
        <thead>
          <tr><th>#</th><th>股东</th><th>金额（元）</th><th>原因</th><th>单号</th><th>状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          {board.refunds.length === 0 && (
            <tr><td colSpan={7} className="muted">暂无退款</td></tr>
          )}
          {board.refunds.map((r) => (
            <tr key={r.id}>
              <td>{r.id}</td>
              <td>{r.shareholder}</td>
              <td>{r.amount}</td>
              <td>{REFUND_REASON[r.reason] ?? r.reason}</td>
              <td className="mono">{r.reference ?? "—"}</td>
              <td><StatusBadge value={r.status} /></td>
              <td>
                {r.status === "pending" && (
                  <button onClick={() => run(() => api.subRefundIssue(r.id), "退款已发出，待回执")}>
                    发出退款
                  </button>
                )}
                {r.status === "issued" && (
                  <div className="row" style={{ gap: 6 }}>
                    <button
                      className="secondary"
                      onClick={() => run(() => api.subRefundConfirm(r.id), "回执已确认，退款完成")}
                    >
                      回执确认
                    </button>
                    <button
                      className="danger"
                      onClick={() =>
                        run(() => api.subRefundLost(r.id), "已标记回执丢失：金额挂账不重复扣减")
                      }
                    >
                      回执丢失
                    </button>
                  </div>
                )}
                {(r.status === "receipt_confirmed" || r.status === "receipt_lost") && (
                  <span className="muted">{r.status === "receipt_confirmed" ? "已完成" : "未知挂账"}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
