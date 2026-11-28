import { useState } from "react";
import { useAuth } from "../auth";
import { Notice, useNotice } from "../components";

const DEMO_ACCOUNTS = [
  { code: "SEC", role: "秘书", name: "闻岚" },
  { code: "AUD", role: "计票复核", name: "纪明" },
  { code: "OP", role: "认购办理员", name: "欧阳" },
  { code: "A", role: "股东", name: "甲安（100 份 ordinary）" },
  { code: "B", role: "股东", name: "乙方（40 份 ordinary）" },
  { code: "C", role: "股东", name: "丙辰（80 份 ordinary）" },
  { code: "D", role: "股东", name: "丁达（50 份 preferred）" },
  { code: "E", role: "股东", name: "戊和（30 份 ordinary）" },
  { code: "P", role: "代理", name: "彭璞" },
  { code: "Q", role: "代理", name: "邱琴" },
];

export default function Login() {
  const { login } = useAuth();
  const [code, setCode] = useState("A");
  const [password, setPassword] = useState("demo123");
  const { error, run } = useNotice();

  return (
    <div className="login-wrap">
      <div className="card">
        <h2>虚构股东会议案表决 · 登录模拟</h2>
        <p className="muted">
          本系统全部身份、名册、章程规则均为随题虚构，仅用于演示投票协议，不用于推断真实公司法律结论。
        </p>
        <label>虚构账号代码</label>
        <select value={code} onChange={(e) => setCode(e.target.value)}>
          {DEMO_ACCOUNTS.map((a) => (
            <option key={a.code} value={a.code}>
              {a.code} · {a.role} · {a.name}
            </option>
          ))}
        </select>
        <label>演示口令（统一 demo123）</label>
        <input value={password} onChange={(e) => setPassword(e.target.value)} />
        <div style={{ marginTop: 14 }}>
          <button
            style={{ width: "100%" }}
            onClick={() => run(() => login(code, password), "登录成功")}
          >
            进入会议
          </button>
        </div>
        <Notice error={error} />
        <div className="accounts">
          测试账号：<code>SEC / AUD / OP / A / B / C / D / E / P / Q</code>，口令均为
          <code> demo123</code>
        </div>
      </div>
    </div>
  );
}
