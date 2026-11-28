import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import {
  Card,
  CHOICE_LABEL,
  DenialsPanel,
  NotesPanel,
  Notice,
  ProposalPicker,
  StatusBadge,
  TallyPanel,
  useNotice,
} from "../components";
import ShareholderSubscriptions from "./ShareholderSubscriptions";
import type {
  Ballot,
  Credential,
  Delegation,
  Denial,
  Note,
  Proposal,
  ShareView,
  TallySnapshot,
} from "../types";

export default function ShareholderView() {
  const [tab, setTab] = useState<"meeting" | "subscriptions">("meeting");
  return (
    <div>
      <div className="pill-row">
        <button className={tab === "meeting" ? "active" : ""} onClick={() => setTab("meeting")}>
          会议表决
        </button>
        <button
          className={tab === "subscriptions" ? "active" : ""}
          onClick={() => setTab("subscriptions")}
        >
          增发认购（虚构）
        </button>
      </div>
      {tab === "subscriptions" ? <ShareholderSubscriptions /> : <MeetingPanel />}
    </div>
  );
}

function MeetingPanel() {
  const { person } = useAuth();
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [tally, setTally] = useState<TallySnapshot | null>(null);
  const [view, setView] = useState<ShareView | null>(null);
  const [delegations, setDelegations] = useState<Delegation[]>([]);
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [ballots, setBallots] = useState<Ballot[]>([]);
  const [notes, setNotes] = useState<Note[]>([]);
  const [denials, setDenials] = useState<Denial[]>([]);
  const [personMap, setPersonMap] = useState<Map<number, string>>(new Map());
  const notice = useNotice();

  const proposal = useMemo(() => proposals.find((p) => p.id === pid) ?? null, [proposals, pid]);
  const sealed = proposal?.status === "sealed";

  const refresh = useCallback(async () => {
    if (!person || !pid) return;
    const [t, v, d, c, b, n, dn] = await Promise.all([
      api.tally(pid),
      api.shareView(pid, person.code).catch(() => null),
      api.delegations(),
      api.credentials().catch(() => [] as Credential[]),
      api.ballots(pid),
      api.notes(pid),
      api.denials(pid),
    ]);
    setTally(t);
    setView(v);
    setDelegations(d);
    setCredentials(c);
    setBallots(b);
    setNotes(n);
    setDenials(dn);
  }, [person, pid]);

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

  if (!person) return null;

  return (
    <div className="grid">
      <ProposalPicker proposals={proposals} value={pid} onChange={setPid} />
      <Notice error={notice.error} success={notice.success} />
      {proposal && (
        <Card title={`${proposal.code} · ${proposal.title}`}>
          <p className="muted" style={{ marginTop: 0 }}>
            {proposal.detail}
            <br />
            有权类别：{proposal.eligible_classes} · 截止：
            {new Date(proposal.deadline).toLocaleString()} · <StatusBadge value={proposal.status} />
          </p>
        </Card>
      )}
      {tally && <TallyPanel tally={tally} />}

      {view && (
        <Card title="我的份额视图（登记日固定，交易不改本次额度）">
          <div className="grid cols-3">
            <div className="stat">
              <div className="k">登记名册份额</div>
              <div className="v">{view.register_shares}</div>
            </div>
            <div className="stat">
              <div className="k">回避 / 出席</div>
              <div className="v">
                {view.recused_shares} / {view.attending ? "已核准" : "未出席"}
              </div>
            </div>
            <div className="stat">
              <div className="k">本人当前可用</div>
              <div className="v for">{view.self_available}</div>
            </div>
          </div>
          <p className="muted">
            已确认委托 {view.delegated_confirmed} 份 · 本人已投 {view.self_used} 份
          </p>
          {view.proxy_available_breakdown.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>代理人</th>
                  <th>委托份额</th>
                  <th>已投</th>
                  <th>代理剩余可用</th>
                </tr>
              </thead>
              <tbody>
                {view.proxy_available_breakdown.map((x) => (
                  <tr key={x.proxy_id}>
                    <td>
                      {x.proxy_name}（{x.proxy_code}）
                    </td>
                    <td>{x.delegated_shares}</td>
                    <td>{x.used_shares}</td>
                    <td>{x.available}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}

      {!sealed && (
        <div className="grid cols-2">
          <DelegationPanel
            pid={pid}
            delegations={delegations.filter((d) => d.proposal_id === pid)}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
          <CredentialPanel
            pid={pid}
            credentials={credentials.filter((c) => c.proposal_id === pid)}
            selfCode={person.code}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
        </div>
      )}

      {!sealed && (
        <div className="grid cols-2">
          <OnlineVotePanel pid={pid} selfCode={person.code} onChange={() => notice.run(refresh)} notice={notice} />
          <CredentialVotePanel
            credentials={credentials.filter(
              (c) => c.proposal_id === pid && c.holder_id === person.id,
            )}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
        </div>
      )}

      <BallotsTable ballots={ballots} personMap={personMap} />

      {sealed && <ReviewPanel pid={pid} onChange={() => notice.run(refresh)} notice={notice} />}

      <div className="grid cols-2">
        <NotesPanel notes={notes} />
        <DenialsPanel denials={denials} />
      </div>
    </div>
  );
}

function DelegationPanel({
  pid,
  delegations,
  onChange,
  notice,
}: {
  pid: number | null;
  delegations: Delegation[];
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [proxyCode, setProxyCode] = useState("P");
  const [shares, setShares] = useState(10);
  return (
    <Card title="按议案部分委托（不可转委托、不可跨议案拼接）">
      <div className="row">
        <div>
          <label>代理人</label>
          <select value={proxyCode} onChange={(e) => setProxyCode(e.target.value)}>
            <option value="P">P · 彭璞</option>
            <option value="Q">Q · 邱琴</option>
          </select>
        </div>
        <div>
          <label>委托份额（部分委托，其余保留本人）</label>
          <input type="number" min={1} value={shares} onChange={(e) => setShares(Number(e.target.value))} />
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              const d = await api.createDelegation(pid!, proxyCode, shares);
              await api.confirmDelegation(d.id);
              await onChange();
            }, "委托已起草并由本人确认生效")
          }
        >
          起草并确认
        </button>
      </div>
      <table style={{ marginTop: 10 }}>
        <thead>
          <tr>
            <th>代理人</th>
            <th>份额</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {delegations.length === 0 && (
            <tr>
              <td colSpan={4} className="muted">
                本议案暂无委托
              </td>
            </tr>
          )}
          {delegations.map((d) => (
            <tr key={d.id}>
              <td>{d.proxy.code}</td>
              <td>{d.shares}</td>
              <td>
                <StatusBadge value={d.status} />
              </td>
              <td>
                {d.status === "pending" && (
                  <button
                    className="secondary"
                    onClick={() =>
                      notice.run(async () => {
                        await api.confirmDelegation(d.id);
                        await onChange();
                      }, "委托已确认")
                    }
                  >
                    确认
                  </button>
                )}
                {d.status === "confirmed" && (
                  <button
                    className="danger"
                    onClick={() =>
                      notice.run(async () => {
                        await api.revokeDelegation(d.id);
                        await onChange();
                      }, "委托已撤回；依其投出的票已退出有效集合，凭据已作废，请重投")
                    }
                  >
                    撤回（旧票退出）
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function CredentialPanel({
  pid,
  credentials,
  selfCode,
  onChange,
  notice,
}: {
  pid: number | null;
  credentials: Credential[];
  selfCode: string;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [holder, setHolder] = useState(selfCode);
  const [shares, setShares] = useState(10);
  return (
    <Card title="预签份额投票凭据（撤回时作废重发）">
      <div className="row">
        <div>
          <label>持票人（本人或已确认代理人）</label>
          <select value={holder} onChange={(e) => setHolder(e.target.value)}>
            <option value={selfCode}>{selfCode} · 本人持票</option>
            <option value="P">P · 彭璞</option>
            <option value="Q">Q · 邱琴</option>
          </select>
        </div>
        <div>
          <label>凭据份额</label>
          <input type="number" min={1} value={shares} onChange={(e) => setShares(Number(e.target.value))} />
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.issueCredential(pid!, holder, shares);
              await onChange();
            }, "凭据已签发")
          }
        >
          签发
        </button>
      </div>
      <table style={{ marginTop: 10 }}>
        <thead>
          <tr>
            <th>持票人</th>
            <th>份额</th>
            <th>令牌</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {credentials.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                暂无凭据
              </td>
            </tr>
          )}
          {credentials.map((c) => (
            <tr key={c.id}>
              <td>{c.holder_name}</td>
              <td>{c.shares}</td>
              <td className="mono">{c.token.slice(0, 26)}…</td>
              <td>
                <StatusBadge value={c.status} />
              </td>
              <td>
                {c.status === "issued" && (
                  <button
                    className="danger"
                    onClick={() =>
                      notice.run(async () => {
                        await api.voidCredential(c.id, "股东手动作废，准备重发");
                        await onChange();
                      }, "凭据已作废，关联旧票退出有效集合")
                    }
                  >
                    作废
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function OnlineVotePanel({
  pid,
  selfCode,
  onChange,
  notice,
}: {
  pid: number | null;
  selfCode: string;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [choice, setChoice] = useState<"for" | "against" | "abstain">("for");
  const [shares, setShares] = useState(10);
  return (
    <Card title="在线核验投票（每次实时检查委托与已投份额）">
      <div className="row">
        <div>
          <label>票意</label>
          <select value={choice} onChange={(e) => setChoice(e.target.value as typeof choice)}>
            <option value="for">赞成</option>
            <option value="against">反对</option>
            <option value="abstain">弃权（计入参与分母）</option>
          </select>
        </div>
        <div>
          <label>本次份额（本人票，归属 {selfCode}）</label>
          <input type="number" min={1} value={shares} onChange={(e) => setShares(Number(e.target.value))} />
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.voteOnline(pid!, selfCode, choice, shares);
              await onChange();
            }, "在线投票已受理")
          }
        >
          提交
        </button>
      </div>
      <p className="muted">可分次提交，系统按账本剩余额度校验，同一份额不会被本人与代理重复使用。</p>
    </Card>
  );
}

function CredentialVotePanel({
  credentials,
  onChange,
  notice,
}: {
  credentials: Credential[];
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [token, setToken] = useState("");
  const [choice, setChoice] = useState<"for" | "against" | "abstain">("for");
  const usable = credentials.filter((c) => c.status === "issued");
  return (
    <Card title="凭据通道投票（本人持票凭据，一据一票）">
      <div className="row">
        <div>
          <label>选择凭据或粘贴令牌</label>
          <select value={token} onChange={(e) => setToken(e.target.value)}>
            <option value="">— 请选择 —</option>
            {usable.map((c) => (
              <option key={c.id} value={c.token}>
                {c.shares} 份 · {c.token.slice(0, 22)}…
              </option>
            ))}
          </select>
        </div>
        <div>
          <label>票意</label>
          <select value={choice} onChange={(e) => setChoice(e.target.value as typeof choice)}>
            <option value="for">赞成</option>
            <option value="against">反对</option>
            <option value="abstain">弃权</option>
          </select>
        </div>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.voteCredential(token, choice);
              setToken("");
              await onChange();
            }, "凭据投票已受理")
          }
        >
          凭票投票
        </button>
      </div>
      {usable.length === 0 && <p className="muted">没有可用的本人持票凭据，请先在上方预签。</p>}
    </Card>
  );
}

export function BallotsTable({
  ballots,
  personMap,
}: {
  ballots: Ballot[];
  personMap?: Map<number, string>;
}) {
  const nameOf = (id: number) => personMap?.get(id) ?? String(id);
  return (
    <Card title="我的选票（含退出与晚到留痕，票意不可被秘书代改）">
      <table>
        <thead>
          <tr>
            <th>议案</th>
            <th>模式</th>
            <th>归属股东</th>
            <th>投票人</th>
            <th>票意</th>
            <th>份额</th>
            <th>状态</th>
            <th>说明 / 时间</th>
          </tr>
        </thead>
        <tbody>
          {ballots.length === 0 && (
            <tr>
              <td colSpan={8} className="muted">
                暂无选票
              </td>
            </tr>
          )}
          {ballots.map((b) => (
            <tr key={b.id}>
              <td>{b.proposal_id}</td>
              <td>{b.mode === "credential" ? "凭据" : "在线"}</td>
              <td>{nameOf(b.shareholder_id)}</td>
              <td>{nameOf(b.voter_id)}</td>
              <td className={`choice-${b.choice}`}>{CHOICE_LABEL[b.choice]}</td>
              <td>{b.shares}</td>
              <td>
                <StatusBadge value={b.status} />
              </td>
              <td className="muted">
                {b.rejected_reason ?? ""}
                <br />
                {new Date(b.submitted_at).toLocaleString()}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function ReviewPanel({
  pid,
  onChange,
  notice,
}: {
  pid: number | null;
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [title, setTitle] = useState("");
  const [detail, setDetail] = useState("");
  return (
    <Card title="截止后复核通道（只登记复核，不回写原封存）">
      <label>复核事项标题</label>
      <input value={title} onChange={(e) => setTitle(e.target.value)} />
      <label>复核说明</label>
      <textarea rows={3} value={detail} onChange={(e) => setDetail(e.target.value)} />
      <div style={{ marginTop: 10 }}>
        <button
          onClick={() =>
            notice.run(async () => {
              await api.createReview(pid!, title, detail);
              setTitle("");
              setDetail("");
              await onChange();
            }, "复核案件已登记，等待复核端答复")
          }
        >
          提出复核
        </button>
      </div>
    </Card>
  );
}
