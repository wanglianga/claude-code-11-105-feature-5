import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  Card,
  CHOICE_LABEL,
  DenialsPanel,
  Notice,
  ProposalPicker,
  StatusBadge,
  TallyPanel,
  useNotice,
} from "../components";
import { FundsCard } from "./HandlerView";
import type {
  Ballot,
  Denial,
  FundsOverview,
  LedgerRow,
  Proposal,
  ReviewCase,
  SubscriptionPlan,
  TallySnapshot,
  TallyVersion,
} from "../types";

export default function AuditorView() {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [tally, setTally] = useState<TallySnapshot | null>(null);
  const [versions, setVersions] = useState<TallyVersion[]>([]);
  const [ballots, setBallots] = useState<Ballot[]>([]);
  const [ledger, setLedger] = useState<LedgerRow[]>([]);
  const [denials, setDenials] = useState<Denial[]>([]);
  const [reviews, setReviews] = useState<ReviewCase[]>([]);
  const [personMap, setPersonMap] = useState<Map<number, string>>(new Map());
  const notice = useNotice();

  const proposal = useMemo(() => proposals.find((p) => p.id === pid) ?? null, [proposals, pid]);

  const refresh = useCallback(async () => {
    if (!pid) return;
    const [t, vs, bal, led, den, rev] = await Promise.all([
      api.tally(pid),
      api.tallyVersions(pid).catch(() => [] as TallyVersion[]),
      api.auditBallots(pid),
      api.auditLedger(pid),
      api.auditDenials(pid),
      api.reviews(),
    ]);
    setTally(t);
    setVersions(vs);
    setBallots(bal);
    setLedger(led);
    setDenials(den);
    setReviews(rev.filter((r) => r.proposal_id === pid));
  }, [pid]);

  useEffect(() => {
    api.proposals().then((rows) => {
      setProposals(rows);
      if (rows.length) setPid((cur) => cur ?? rows[0].id);
    });
    api.persons().then((rows) => setPersonMap(new Map(rows.map((p) => [p.id, p.code]))));
  }, []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [refresh]);

  return (
    <div className="grid">
      <ProposalPicker proposals={proposals} value={pid} onChange={setPid} />
      <Notice error={notice.error} success={notice.success} />
      {proposal && (
        <Card title={`${proposal.code} · ${proposal.title}`}>
          <p className="muted" style={{ margin: 0 }}>
            截止 {new Date(proposal.deadline).toLocaleString()} · <StatusBadge value={proposal.status} />
            <br />
            复核端只读核验账本与版本链；复核答复只作说明，不能回写任何已封存票意。
          </p>
        </Card>
      )}
      {tally && <TallyPanel tally={tally} />}

      <Card title="版本链核验（确认封存快照未被改写）">
        <table>
          <thead>
            <tr>
              <th>版本</th>
              <th>触发</th>
              <th>分母</th>
              <th>参与票</th>
              <th>赞成/反对/弃权</th>
              <th>结果</th>
            </tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <tr key={v.id}>
                <td>v{v.version}</td>
                <td>{v.trigger}</td>
                <td>{v.snapshot.attending_base}</td>
                <td>{v.snapshot.participating_shares}</td>
                <td>
                  {v.snapshot.for_shares}/{v.snapshot.against_shares}/{v.snapshot.abstain_shares}
                </td>
                <td>{v.snapshot.passed === null ? "—" : v.snapshot.passed ? "通过" : "未通过"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <div className="grid cols-2">
        <Card title="份额账本（双花核验：同一股东被占用合计不得超过其有效份额）">
          <table>
            <thead>
              <tr>
                <th>投票人</th>
                <th>归属股东</th>
                <th>占用</th>
              </tr>
            </thead>
            <tbody>
              {ledger.map((r, i) => (
                <tr key={i}>
                  <td>
                    {r.voter_code} · {r.voter_name}
                  </td>
                  <td>{r.shareholder_code}</td>
                  <td>{r.used_shares}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <DenialsPanel denials={denials} />
      </div>

      <Card title="全量选票（含 withdrawn / late_rejected 留痕）">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>模式</th>
              <th>归属</th>
              <th>投票人</th>
              <th>票意</th>
              <th>份额</th>
              <th>状态</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {ballots.map((b) => (
              <tr key={b.id}>
                <td>{b.id}</td>
                <td>{b.mode === "credential" ? "凭据" : "在线"}</td>
                <td>{personMap.get(b.shareholder_id) ?? b.shareholder_id}</td>
                <td>{personMap.get(b.voter_id) ?? b.voter_id}</td>
                <td className={`choice-${b.choice}`}>{CHOICE_LABEL[b.choice]}</td>
                <td>{b.shares}</td>
                <td>
                  <StatusBadge value={b.status} />
                </td>
                <td className="muted">{b.rejected_reason ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <ReviewCases cases={reviews} onChange={() => notice.run(refresh)} notice={notice} />

      <SubscriptionFundsAudit />
    </div>
  );
}

function SubscriptionFundsAudit() {
  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [fundsMap, setFundsMap] = useState<Record<number, FundsOverview>>({});
  useEffect(() => {
    const load = async () => {
      const rows = await api.subPlans().catch(() => [] as SubscriptionPlan[]);
      setPlans(rows);
      const entries = await Promise.all(
        rows.map(async (p) => [p.id, await api.subFunds(p.id).catch(() => null)] as const),
      );
      setFundsMap(Object.fromEntries(entries.filter(([, f]) => f) ) as Record<number, FundsOverview>);
    };
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, []);
  if (plans.length === 0) return null;
  return (
    <Card title="增发认购资金核验（只读：已核实收款 = 认购净额 + 退款含未知 + 在途待决）">
      {plans.map((p) => {
        const f = fundsMap[p.id];
        if (!f) return null;
        return (
          <div key={p.id} className="note-item">
            <div className="t">
              {p.code} · {p.mode === "prepay" ? "预缴退差" : "先配后缴"} ·{" "}
              <StatusBadge value={p.status} />
            </div>
            <div>
              已核实收款 {f.verified_collections} 元 = 认购净额 {f.confirmed_net} + 退款{" "}
              {f.refunds_total}（含回执丢失未知 {f.refunds_by_status.receipt_lost ?? 0}）+ 在途待决{" "}
              {f.escrow_pending}；
              <strong style={{ color: f.balanced ? "var(--green)" : "var(--red)" }}>
                {f.balanced ? " 守恒 ✓" : " 不守恒 ✗"}
              </strong>
              <span className="muted">
                （未核实报送 {f.reported_collections}、已作废 {f.voided_collections} 不入口径）
              </span>
            </div>
          </div>
        );
      })}
    </Card>
  );
}

function ReviewCases({
  cases,
  onChange,
  notice,
}: {
  cases: ReviewCase[];
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [resolution, setResolution] = useState<Record<number, string>>({});
  return (
    <Card title="复核案件（答复不回写封存）">
      {cases.length === 0 && <p className="muted">本议案暂无复核案件</p>}
      {cases.map((c) => (
        <div key={c.id} className="note-item">
          <div className="t">
            {c.title} <StatusBadge value={c.status} />
          </div>
          <div>{c.detail}</div>
          {c.resolution && <p className="muted">答复：{c.resolution}</p>}
          {c.status === "open" && (
            <div className="row" style={{ marginTop: 8 }}>
              <div>
                <input
                  placeholder="复核答复（维持/更正说明，不改封存数据）"
                  value={resolution[c.id] ?? ""}
                  onChange={(e) => setResolution((s) => ({ ...s, [c.id]: e.target.value }))}
                />
              </div>
              <button
                onClick={() =>
                  notice.run(async () => {
                    await api.resolveReview(c.id, resolution[c.id] ?? "维持原封存结果");
                    await onChange();
                  }, "复核案件已答复，原封存保持不变")
                }
              >
                答复
              </button>
            </div>
          )}
        </div>
      ))}
    </Card>
  );
}
