import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError, api } from "./api";
import type { Denial, Note, Proposal, TallySnapshot } from "./types";

export const CHOICE_LABEL: Record<string, string> = {
  for: "赞成",
  against: "反对",
  abstain: "弃权",
};

export function StatusBadge({
  value,
  override,
}: {
  value: string;
  override?: Record<string, string>;
}) {
  const map: Record<string, string> = {
    open: "开放中",
    sealed: "已封存",
    pending: "待确认",
    confirmed: "已确认",
    revoked: "已撤回",
    issued: "有效",
    voided: "已作废",
    active: "有效票",
    withdrawn: "已退出",
    late_rejected: "晚到拒收",
    resolved: "已答复",
    // 增发认购
    collecting: "收申请中",
    allocated: "已分配",
    closed: "已关闭",
    submitted: "预缴待核实",
    valid: "有效申请",
    expired: "本轮失效",
    pending_payment: "待缴款",
    registered: "已登记",
    reclaimed: "已回收",
    cancelled: "已取消",
    reported: "已报送待核实",
    verified: "已核实",
    receipt_confirmed: "回执已确认",
    receipt_lost: "回执丢失",
    ...override,
  };
  return <span className={`badge ${value}`}>{map[value] ?? value}</span>;
}

export function Notice({ error, success }: { error?: string | null; success?: string | null }) {
  return (
    <>
      {error ? <div className="error">⛔ {error}</div> : null}
      {success ? <div className="success">✅ {success}</div> : null}
    </>
  );
}

export function useNotice() {
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const run = useCallback(async (fn: () => Promise<unknown>, okText?: string) => {
    setError(null);
    setSuccess(null);
    try {
      await fn();
      if (okText) setSuccess(okText);
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      return false;
    }
  }, []);
  return { error, success, run, setError, setSuccess };
}

export function ProposalPicker({
  proposals,
  value,
  onChange,
}: {
  proposals: Proposal[];
  value: number | null;
  onChange: (id: number) => void;
}) {
  return (
    <div className="pill-row">
      {proposals.map((p) => (
        <button
          key={p.id}
          className={value === p.id ? "active" : ""}
          onClick={() => onChange(p.id)}
        >
          {p.code} {p.status === "sealed" ? "🔒" : ""}
        </button>
      ))}
    </div>
  );
}

export function TallyPanel({ tally }: { tally: TallySnapshot }) {
  const total = Math.max(1, tally.participating_shares);
  return (
    <div className="card">
      <h2>
        当前计票（版本 v{tally.version} · {tally.trigger}）<StatusBadge value={tally.status} />
      </h2>
      <div className="grid cols-3">
        <div className="stat">
          <div className="k">出席分母（有权-回避-未出席）</div>
          <div className="v">{tally.attending_base}</div>
        </div>
        <div className="stat">
          <div className="k">参与有权票（含弃权）</div>
          <div className="v">{tally.participating_shares}</div>
        </div>
        <div className="stat">
          <div className="k">虚构规则结果（赞成须严格过半）</div>
          <div className="v" style={{ color: tally.passed ? "var(--green)" : "var(--red)" }}>
            {tally.passed === null ? "—" : tally.passed ? "通过" : "未通过"}
          </div>
        </div>
      </div>
      <div className="progress" title="赞成/反对/弃权占比">
        <div className="for" style={{ width: `${(tally.for_shares / total) * 100}%` }} />
        <div className="against" style={{ width: `${(tally.against_shares / total) * 100}%` }} />
        <div className="abstain" style={{ width: `${(tally.abstain_shares / total) * 100}%` }} />
      </div>
      <div className="grid cols-3">
        <div className="stat">
          <div className="k">赞成</div>
          <div className="v for">{tally.for_shares}</div>
        </div>
        <div className="stat">
          <div className="k">反对</div>
          <div className="v against">{tally.against_shares}</div>
        </div>
        <div className="stat">
          <div className="k">弃权（计入分母）</div>
          <div className="v abstain">{tally.abstain_shares}</div>
        </div>
      </div>
      <p className="muted" style={{ marginTop: 10, marginBottom: 0 }}>
        有权名册 {tally.eligible_total} · 回避 {tally.recused_shares}（不计分母）·
        未出席 {tally.absent_shares}（不伪作弃权）· 当前有效票 {tally.active_shares}
      </p>
    </div>
  );
}

export function NotesPanel({ notes }: { notes: Note[] }) {
  return (
    <div className="card">
      <h2>办理说明（仅本人可见 + 全场通知）</h2>
      {notes.length === 0 ? <p className="muted">暂无办理说明</p> : null}
      {notes.map((n) => (
        <div key={n.id} className="note-item">
          <div className="t">{n.title}</div>
          <div>{n.body}</div>
          <div className="time">{new Date(n.created_at).toLocaleString()}</div>
        </div>
      ))}
    </div>
  );
}

export function DenialsPanel({ denials }: { denials: Denial[] }) {
  return (
    <div className="card">
      <h2>被拒留痕（每次拒绝的原因代码与明细）</h2>
      {denials.length === 0 ? <p className="muted">暂无被拒记录</p> : null}
      {denials.map((d) => (
        <div key={d.id} className="denial-item">
          <div className="t">
            <code>{d.reason_code}</code> · {d.endpoint}
          </div>
          <div>{d.reason_detail}</div>
          <div className="time">
            {new Date(d.created_at).toLocaleString()} · 载荷 {d.payload_json}
          </div>
        </div>
      ))}
    </div>
  );
}

export function usePolling(fn: () => void, ms = 4000) {
  const cb = useCallback(fn, [fn]);
  useEffect(() => {
    cb();
    const t = setInterval(cb, ms);
    return () => clearInterval(t);
  }, [cb]);
}

export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="card">
      <h2>{title}</h2>
      {children}
    </div>
  );
}

export async function loadAll<T>(fn: () => Promise<T>) {
  return fn().catch(() => undefined);
}

export { api };
