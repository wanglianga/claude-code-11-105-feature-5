import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { Card, Notice, StatusBadge, useNotice } from "../components";
import { FundsCard } from "./HandlerView";
import type {
  FundsOverview,
  MySubscriptions,
  RosterEntry,
  SubscriptionPlan,
  SubscriptionRound,
} from "../types";

const MODE_TEXT: Record<string, string> = {
  prepay: "预缴退差：申请即按申请份数全额预缴，办理员核实后申请生效；分配后配额即认购成立，差额退款。",
  pay_after: "先配后缴：申请即有效，先分得待缴配额并按期限缴款；办理员核实足额后认购成立，逾期未缴足回收配额。",
};

const REFUND_REASON: Record<string, string> = {
  prepay_difference: "预缴退差",
  plan_withdrawn: "方案撤回",
  reclaimed_partial: "回收时已缴部分",
};

export default function ShareholderSubscriptions() {
  const { person } = useAuth();
  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [rounds, setRounds] = useState<SubscriptionRound[]>([]);
  const [funds, setFunds] = useState<FundsOverview | null>(null);
  const [roster, setRoster] = useState<RosterEntry[]>([]);
  const [my, setMy] = useState<MySubscriptions | null>(null);
  const notice = useNotice();

  const plan = useMemo(() => plans.find((p) => p.id === pid) ?? null, [plans, pid]);
  const eligible = useMemo(
    () => roster.some((r) => r.code === person?.code),
    [roster, person],
  );

  const refresh = useCallback(async () => {
    if (!pid) return;
    const [detail, r, m] = await Promise.all([
      api.subPlanDetail(pid),
      api.subRoster(pid),
      api.subMy(),
    ]);
    setRounds(detail.rounds);
    setFunds(detail.funds);
    setRoster(r);
    setMy(m);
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

  if (!person) return null;
  const myApps = (my?.applications ?? []).filter((a) => a.plan_id === pid);
  const myAllocs = (my?.allocations ?? []).filter((a) => a.plan_id === pid);
  const myCollections = (my?.collections ?? []).filter((c) => c.plan_code === plan?.code);
  const myRefunds = (my?.refunds ?? []).filter((r) => r.plan_code === plan?.code);
  const myHoldings = (my?.holdings ?? []).filter((h) => h.plan_code === plan?.code);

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
            {plan.approved_ref} · {MODE_TEXT[plan.mode]} · <StatusBadge value={plan.status} />
          </p>
          <div className="grid cols-3">
            <div className="stat"><div className="k">发行总份 / 单价</div>
              <div className="v">{plan.totals.total_shares} 份 × {plan.price_per_share} 元</div></div>
            <div className="stat"><div className="k">待缴 / 已缴 / 已登记</div>
              <div className="v">{plan.totals.pending_payment} / {plan.totals.confirmed} / {plan.totals.registered}</div></div>
            <div className="stat"><div className="k">发行剩余</div>
              <div className="v for">{plan.totals.remaining}</div></div>
          </div>
          <p className="muted">
            {eligible ? `你在本方案资格名册内（${person.code}），可申报明确上限。`
              : "你不在本方案资格名册内，不能申报。"}
            哪些只是申请、哪些已占额度、哪些已有正式登记凭证，见下方各表与“下一步”提示。
          </p>
        </Card>
      )}

      {plan && plan.status === "open" && eligible && rounds.some((r) => r.status === "collecting") && (
        <ApplyPanel
          plan={plan}
          onDone={() => notice.run(refresh)}
          notice={notice}
        />
      )}

      {myApps.length > 0 && (
        <Card title="我的申请（只是申请，未占额度）">
          <table>
            <thead>
              <tr><th>方案/轮次</th><th>申请份数</th><th>申报上限</th><th>状态</th><th>下一步</th></tr>
            </thead>
            <tbody>
              {myApps.map((a) => (
                <tr key={a.id}>
                  <td>{a.plan_code} · 第 {a.round_no} 轮</td>
                  <td>{a.requested_shares}</td>
                  <td>{a.declared_cap}</td>
                  <td><StatusBadge value={a.status} override={{ withdrawn: "已废止" }} /></td>
                  <td className="muted">{a.next_step}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {myAllocs.length > 0 && (
        <Card title="我的配额（已占额度：待缴 / 已缴 / 已登记）">
          <table>
            <thead>
              <tr>
                <th>方案/轮次</th><th>份数</th><th>应缴（元）</th><th>已核实</th><th>缴款期限</th>
                <th>状态</th><th>缴款</th><th>下一步</th>
              </tr>
            </thead>
            <tbody>
              {myAllocs.map((al) => (
                <tr key={al.id}>
                  <td>{al.plan_code} · 第 {al.round_no} 轮</td>
                  <td>{al.shares}</td>
                  <td>{al.amount_due}</td>
                  <td>{al.paid_verified}</td>
                  <td className="muted">{al.pay_deadline ? new Date(al.pay_deadline).toLocaleString() : "—"}</td>
                  <td><StatusBadge value={al.status} /></td>
                  <td>
                    {al.status === "pending_payment" ? (
                      <PayBox
                        allocationId={al.id}
                        remaining={al.amount_due - al.paid_verified}
                        onDone={() => notice.run(refresh)}
                        notice={notice}
                      />
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td className="muted">{al.next_step}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {(myCollections.length > 0 || myRefunds.length > 0) && (
        <div className="grid cols-2">
          <Card title="我的收款记录（报送 ≠ 已核实）">
            <table>
              <thead>
                <tr><th>用途</th><th>金额（元）</th><th>流水号</th><th>状态</th></tr>
              </thead>
              <tbody>
                {myCollections.length === 0 && (
                  <tr><td colSpan={4} className="muted">暂无</td></tr>
                )}
                {myCollections.map((c) => (
                  <tr key={c.id}>
                    <td>{c.purpose === "prepay" ? "申请预缴" : "配额缴款"}</td>
                    <td>{c.amount}</td>
                    <td className="mono">{c.reference}</td>
                    <td><StatusBadge value={c.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card title="我的退款（未退成的钱不转为可再认购余额）">
            <table>
              <thead>
                <tr><th>金额（元）</th><th>原因</th><th>状态</th><th>下一步</th></tr>
              </thead>
              <tbody>
                {myRefunds.length === 0 && (
                  <tr><td colSpan={4} className="muted">暂无</td></tr>
                )}
                {myRefunds.map((r) => (
                  <tr key={r.id}>
                    <td>{r.amount}</td>
                    <td>{REFUND_REASON[r.reason] ?? r.reason}</td>
                    <td><StatusBadge value={r.status} /></td>
                    <td className="muted">{r.next_step}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}

      {myHoldings.length > 0 && (
        <Card title="我的持有记录（取得正式登记回执后才更新；本次会议票额快照不受影响）">
          <table>
            <thead>
              <tr><th>方案</th><th>份数</th><th>登记回执号</th><th>迟到</th><th>登记时间</th></tr>
            </thead>
            <tbody>
              {myHoldings.map((h) => (
                <tr key={h.id}>
                  <td>{h.plan_code}</td>
                  <td>{h.shares}</td>
                  <td className="mono">{h.receipt_no}</td>
                  <td>{h.late ? "迟到回执" : "准时"}</td>
                  <td className="muted">{new Date(h.registered_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {funds && <FundsCard funds={funds} />}
    </div>
  );
}

function ApplyPanel({
  plan,
  onDone,
  notice,
}: {
  plan: SubscriptionPlan;
  onDone: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [requested, setRequested] = useState(10);
  const [cap, setCap] = useState(10);
  const prepay = plan.mode === "prepay";
  return (
    <Card title={`我要申请（${prepay ? `申请即全额预缴 ${plan.price_per_share} 元/份` : "申请即有效，配额确定后再缴款"}）`}>
      <div className="row">
        <div>
          <label>申请份数（本轮有效申请参与比例分配）</label>
          <input type="number" min={1} value={requested}
            onChange={(e) => setRequested(Number(e.target.value))} />
        </div>
        <div>
          <label>申报上限（首次申报后固定，各轮累计配额不得超过）</label>
          <input type="number" min={1} value={cap} onChange={(e) => setCap(Number(e.target.value))} />
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.subApply(plan.id, requested, cap);
              await onDone();
            }, prepay
              ? `申请已提交并报送预缴 ${requested * plan.price_per_share} 元；办理员核实前网络成功不代表资金已入账`
              : "申请已生效，等待本轮配额分配")
          }
        >
          {prepay ? `提交申请并预缴 ${requested * plan.price_per_share} 元` : "提交申请"}
        </button>
      </div>
      <p className="muted">
        同一股东每轮至多一份申请；申请份数不得超过申报上限，各轮仍占配额合计也不得超过申报上限。
      </p>
    </Card>
  );
}

function PayBox({
  allocationId,
  remaining,
  onDone,
  notice,
}: {
  allocationId: number;
  remaining: number;
  onDone: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [amount, setAmount] = useState(remaining);
  return (
    <div className="row" style={{ gap: 6, minWidth: 180 }}>
      <input
        type="number"
        min={1}
        max={remaining}
        value={amount}
        onChange={(e) => setAmount(Number(e.target.value))}
      />
      <button
        className="secondary"
        onClick={() =>
          notice.run(async () => {
            await api.subPay(allocationId, amount);
            await onDone();
          }, "缴款已报送；办理员核实后才计入已缴")
        }
      >
        缴款
      </button>
    </div>
  );
}
