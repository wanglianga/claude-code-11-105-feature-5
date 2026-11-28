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
import { BallotsTable } from "./ShareholderView";
import type { Ballot, Credential, Delegation, Denial, Note, Proposal, TallySnapshot } from "../types";

export default function ProxyView() {
  const { person } = useAuth();
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [pid, setPid] = useState<number | null>(null);
  const [tally, setTally] = useState<TallySnapshot | null>(null);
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
    if (!pid) return;
    const [t, d, c, b, n, dn] = await Promise.all([
      api.tally(pid),
      api.delegations(),
      api.credentials().catch(() => [] as Credential[]),
      api.ballots(pid),
      api.notes(pid),
      api.denials(pid),
    ]);
    setTally(t);
    setDelegations(d);
    setCredentials(c);
    setBallots(b);
    setNotes(n);
    setDenials(dn);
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

  if (!person) return null;
  const myDelegations = delegations.filter((d) => d.proposal_id === pid);
  const confirmed = myDelegations.filter((d) => d.status === "confirmed");
  const myCreds = credentials.filter((c) => c.proposal_id === pid);

  return (
    <div className="grid">
      <ProposalPicker proposals={proposals} value={pid} onChange={setPid} />
      <Notice error={notice.error} success={notice.success} />
      {proposal && (
        <Card title={`${proposal.code} · ${proposal.title}`}>
          <p className="muted" style={{ margin: 0 }}>
            有权类别：{proposal.eligible_classes} · 截止：
            {new Date(proposal.deadline).toLocaleString()} · <StatusBadge value={proposal.status} />
            <br />
            代理只能在股东确认的委托份额内投票；委托按议案隔离，不能拼接其他议案授权，本题不允许转委托。
          </p>
        </Card>
      )}
      {tally && <TallyPanel tally={tally} />}

      <Card title="我收到的委托（仅显示与本代理相关的）">
        <table>
          <thead>
            <tr>
              <th>股东</th>
              <th>议案</th>
              <th>委托份额</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {myDelegations.length === 0 && (
              <tr>
                <td colSpan={4} className="muted">
                  本议案暂无委托
                </td>
              </tr>
            )}
            {myDelegations.map((d) => (
              <tr key={d.id}>
                <td>
                  {d.shareholder.name}（{d.shareholder.code}）
                </td>
                <td>{d.proposal_id}</td>
                <td>{d.shares}</td>
                <td>
                  <StatusBadge value={d.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {!sealed && (
        <div className="grid cols-2">
          <OnlineProxyPanel
            pid={pid}
            confirmed={confirmed}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
          <CredentialProxyPanel
            credentials={myCreds}
            onChange={() => notice.run(refresh)}
            notice={notice}
          />
        </div>
      )}

      <BallotsTable ballots={ballots} personMap={personMap} />
      <div className="grid cols-2">
        <NotesPanel notes={notes} />
        <DenialsPanel denials={denials} />
      </div>
    </div>
  );
}

function OnlineProxyPanel({
  pid,
  confirmed,
  onChange,
  notice,
}: {
  pid: number | null;
  confirmed: Delegation[];
  onChange: () => Promise<boolean>;
  notice: ReturnType<typeof useNotice>;
}) {
  const [shareholderCode, setShareholderCode] = useState("");
  const [choice, setChoice] = useState<"for" | "against" | "abstain">("for");
  const [shares, setShares] = useState(10);
  useEffect(() => {
    if (confirmed.length && !confirmed.some((d) => d.shareholder.code === shareholderCode)) {
      setShareholderCode(confirmed[0].shareholder.code);
    }
    if (!confirmed.length) setShareholderCode("");
  }, [confirmed, shareholderCode]);

  return (
    <Card title="在线核验代投（实时校验有效委托与剩余额度）">
      {confirmed.length === 0 ? (
        <p className="muted">本议案没有经股东确认的有效委托，无法代投。</p>
      ) : (
        <div className="row">
          <div>
            <label>委托股东</label>
            <select value={shareholderCode} onChange={(e) => setShareholderCode(e.target.value)}>
              {confirmed.map((d) => (
                <option key={d.id} value={d.shareholder.code}>
                  {d.shareholder.code} · 额度 {d.shares}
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
          <div>
            <label>份额</label>
            <input type="number" min={1} value={shares} onChange={(e) => setShares(Number(e.target.value))} />
          </div>
          <button
            onClick={() =>
              notice.run(async () => {
                await api.voteOnline(pid!, shareholderCode, choice, shares);
                await onChange();
              }, "代理在线投票已受理")
            }
          >
            代投
          </button>
        </div>
      )}
    </Card>
  );
}

function CredentialProxyPanel({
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
    <Card title="凭据通道代投（持票凭据，一据一票）">
      {usable.length === 0 ? (
        <p className="muted">没有持票人为本代理的有效凭据；股东撤回委托后凭据会自动作废。</p>
      ) : (
        <div className="row">
          <div>
            <label>选择持票凭据</label>
            <select value={token} onChange={(e) => setToken(e.target.value)}>
              <option value="">— 请选择 —</option>
              {usable.map((c) => (
                <option key={c.id} value={c.token}>
                  股东 {c.shareholder_id} · {c.shares} 份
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
              }, "凭据代投已受理")
            }
          >
            凭票代投
          </button>
        </div>
      )}
      <table style={{ marginTop: 10 }}>
        <thead>
          <tr>
            <th>份额</th>
            <th>令牌</th>
            <th>状态</th>
            <th>作废原因</th>
          </tr>
        </thead>
        <tbody>
          {credentials.map((c) => (
            <tr key={c.id}>
              <td>{c.shares}</td>
              <td className="mono">{c.token.slice(0, 24)}…</td>
              <td>
                <StatusBadge value={c.status} />
              </td>
              <td className="muted">{c.void_reason ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
