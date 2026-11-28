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
import type {
  Ballot,
  Denial,
  LedgerRow,
  Proposal,
  Recusal,
  RegisterEntry,
  TallySnapshot,
  TallyVersion,
} from "../types";

export default function SecretaryView() {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [tally, setTally] = useState<TallySnapshot | null>(null);
  const [versions, setVersions] = useState<TallyVersion[]>([]);
  const [register, setRegister] = useState<RegisterEntry[]>([]);
  const [recusals, setRecusals] = useState<Recusal[]>([]);
  const [attendance, setAttendance] = useState<Array<{ code: string; name: string }>>([]);
  const [ballots, setBallots] = useState<Ballot[]>([]);
  const [ledger, setLedger] = useState<LedgerRow[]>([]);
  const [denials, setDenials] = useState<Denial[]>([]);
  const [personMap, setPersonMap] = useState<Map<number, string>>(new Map());
  const notice = useNotice();

  const proposal = useMemo(() => proposals.find((p) => p.id === pid) ?? null, [proposals, pid]);
  const sealed = proposal?.status === "sealed";

  const refresh = useCallback(async () => {
    if (!pid) return;
    const [t, vs, reg, rec, att, bal, led, den] = await Promise.all([
      api.tally(pid),
      api.tallyVersions(pid).catch(() => [] as TallyVersion[]),
      api.register(),
      api.recusals(pid),
      api.attendance(pid),
      api.auditBallots(pid),
      api.auditLedger(pid),
      api.auditDenials(pid),
    ]);
    setTally(t);
    setVersions(vs);
    setRegister(reg);
    setRecusals(rec);
    setAttendance(att);
    setBallots(bal);
    setLedger(led);
    setDenials(den);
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

      <div className="grid cols-2">
        <Card title="登记日固定名册（之后交易不改本次额度）">
          <table>
            <thead>
              <tr>
                <th>代码</th>
                <th>姓名</th>
                <th>类别</th>
                <th>份额</th>
              </tr>
            </thead>
            <tbody>
              {register.map((r) => (
                <tr key={r.person.code}>
                  <td>{r.person.code}</td>
                  <td>{r.person.name}</td>
                  <td>{r.share_class}</td>
                  <td>{r.shares}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="议案信息与截止控制">
          {proposal && (
            <>
              <p className="muted" style={{ marginTop: 0 }}>
                {proposal.detail}
                <br />
                有权类别 {proposal.eligible_classes} · 规则 {proposal.pass_rule}
              </p>
              <p>
                截止：{new Date(proposal.deadline).toLocaleString()} ·{" "}
                <StatusBadge value={proposal.status} />
              </p>
              {!sealed && <DeadlineControls pid={pid} onChange={() => notice.run(refresh)} notice={notice} />}
              <SealControl pid={pid} sealed={sealed} onChange={() => notice.run(refresh)} notice={notice} />
            </>
          )}
        </Card>
      </div>

      {tally && <TallyPanel tally={tally} />}

      {!sealed && (
        <div className="grid cols-2">
          <AttendancePanel
            pid={pid}
            register={register}
            attendance={attendance}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
          <RecusalPanel
            pid={pid}
            recusals={recusals}
            register={register}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
        </div>
      )}

      <Card title="计票版本链（每次有效集合变化/封存均留快照，不可改写）">
        <table>
          <thead>
            <tr>
              <th>版本</th>
              <th>触发</th>
              <th>参与票</th>
              <th>赞成/反对/弃权</th>
              <th>结果</th>
              <th>生成时间</th>
            </tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <tr key={v.id}>
                <td>v{v.version}</td>
                <td>{v.trigger}</td>
                <td>{v.snapshot.participating_shares}</td>
                <td>
                  {v.snapshot.for_shares}/{v.snapshot.against_shares}/{v.snapshot.abstain_shares}
                </td>
                <td>{v.snapshot.passed === null ? "—" : v.snapshot.passed ? "通过" : "未通过"}</td>
                <td className="muted">{new Date(v.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title="选票审计汇总（秘书可复核汇总，但没有任何代改票意的接口）">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>模式</th>
              <th>归属股东</th>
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

      <Card title="份额占用账本（每股最多被占用一次）">
        <table>
          <thead>
            <tr>
              <th>投票人</th>
              <th>归属股东</th>
              <th>已占用份额</th>
            </tr>
          </thead>
          <tbody>
            {ledger.map((r, i) => (
              <tr key={i}>
                <td>
                  {r.voter_name}（{r.voter_code}）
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
  );
}

function DeadlineControls({
  pid,
  onChange,
  notice,
}: {
  pid: number | null;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [minutes, setMinutes] = useState(1);
  return (
    <div className="row">
      <div>
        <label>演示：N 分钟后截止（也可设为负数立即截止）</label>
        <input type="number" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} />
      </div>
      <button
        className="secondary"
        onClick={() =>
          notice.run(async () => {
            const d = new Date(Date.now() + minutes * 60000);
            await api.adjustDeadline(pid!, d.toISOString());
            await onChange();
          }, "截止时间已调整")
        }
      >
        调整截止
      </button>
    </div>
  );
}

function SealControl({
  pid,
  sealed,
  onChange,
  notice,
}: {
  pid: number | null;
  sealed: boolean;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  return (
    <div style={{ marginTop: 10 }}>
      <button
        disabled={sealed}
        className="danger"
        onClick={() =>
          notice.run(async () => {
            await api.seal(pid!);
            await onChange();
          }, "已封存，结果版本定格")
        }
      >
        {sealed ? "已封存（仅复核）" : "执行封存（须已到截止时间）"}
      </button>
    </div>
  );
}

function AttendancePanel({
  pid,
  register,
  attendance,
  onChange,
  notice,
}: {
  pid: number | null;
  register: RegisterEntry[];
  attendance: Array<{ code: string; name: string }>;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const present = new Set(attendance.map((a) => a.code));
  const [picked, setPicked] = useState<string[]>([]);
  return (
    <Card title="出席范围核准（未出席不伪作弃权、不计分母）">
      <p className="muted" style={{ marginTop: 0 }}>
        已核准：{attendance.map((a) => a.code).join("、") || "无"}
      </p>
      <div className="row">
        <div>
          <label>追加核准出席（多选按住 Ctrl）</label>
          <select multiple value={picked} onChange={(e) => setPicked(Array.from(e.target.selectedOptions).map((o) => o.value))}>
            {register
              .filter((r) => !present.has(r.person.code))
              .map((r) => (
                <option key={r.person.code} value={r.person.code}>
                  {r.person.code} · {r.person.name}
                </option>
              ))}
          </select>
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              if (!picked.length) return;
              await api.approveAttendance(pid!, picked);
              setPicked([]);
              await onChange();
            }, "出席范围已更新")
          }
        >
          核准
        </button>
      </div>
    </Card>
  );
}

function RecusalPanel({
  pid,
  recusals,
  register,
  onChange,
  notice,
}: {
  pid: number | null;
  recusals: Recusal[];
  register: RegisterEntry[];
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [personCode, setPersonCode] = useState("A");
  const [shares, setShares] = useState(0);
  const [reason, setReason] = useState("秘书调整回避（虚构）");
  return (
    <Card title="回避名单（带版本；调整后超额票自动退出并通知重投）">
      <table>
        <thead>
          <tr>
            <th>人员</th>
            <th>回避份额</th>
            <th>版本</th>
            <th>原因</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {recusals.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                暂无回避记录
              </td>
            </tr>
          )}
          {recusals.map((r) => (
            <tr key={r.id}>
              <td>{r.person_code}</td>
              <td>{r.shares}</td>
              <td>v{r.version}</td>
              <td className="muted">{r.reason}</td>
              <td>
                <button
                  className="ghost"
                  onClick={() =>
                    notice.run(async () => {
                      await api.removeRecusal(pid!, r.person_code);
                      await onChange();
                    }, "回避记录已移除")
                  }
                >
                  移除
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 10 }}>
        <div>
          <label>人员</label>
          <select value={personCode} onChange={(e) => setPersonCode(e.target.value)}>
            {register.map((r) => (
              <option key={r.person.code} value={r.person.code}>
                {r.person.code} · 名册 {r.shares}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label>回避份额</label>
          <input type="number" min={0} value={shares} onChange={(e) => setShares(Number(e.target.value))} />
        </div>
        <div>
          <label>原因</label>
          <input value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.upsertRecusal(pid!, personCode, shares, reason);
              await onChange();
            }, "回避名单已更新并完成重平衡")
          }
        >
          新增/调整
        </button>
      </div>
    </Card>
  );
}
