# 股东会议案表决与增发认购办理（虚构演示）

> **免责声明**：本系统中的公司、股东、代理人、名册份额、议案、章程规则、增发方案、
> 资金流水与登记回执全部为随题虚构，仅用于演示会议表决协议、认购办理流程与软件实现，
> **不用于推断任何真实公司的法律结论**，不连接真实证券、银行或登记系统，不评估投资收益。

技术栈：**React 18 + TypeScript + Vite**（前端五端）、**FastAPI + SQLAlchemy 2**（后端）、
**PostgreSQL 18**（持久化），Docker Compose 一键启动。

---

## 1. 业务规则与协议设计

### 1.1 会议表决（既有功能）

| 概念 | 规则 |
| --- | --- |
| 登记名册 `register_entries` | 按登记日固定有权份额与类别；登记日后交易**不改变本次额度** |
| 议案 `proposals` | 各自给出有权类别、通过标准（虚构：**赞成严格超过参与有权票一半**）、截止时间 |
| 回避 `recusal_entries` | 按份额回避，带版本号；回避份额**不计分母**，调整时留版本日志 |
| 出席 `attendances` | 秘书核准；**未出席份额不伪作弃权、不进分母** |
| 委托 `delegations` | 按议案、按份额的**部分委托**；委托不是增发票权；不可转委托、不可跨议案拼接；须股东本人确认 |
| 凭据 `vote_credentials` | 可选的预签份额投票凭据，HMAC 令牌、一据一票；撤回委托时自动作废 |
| 选票 `ballots` | 凭据票/在线票统一落表；旧票不删除，标记 `withdrawn`/`late_rejected` |
| 账本 `vote_ledger` | 按（议案, 投票人, 归属股东）记录当前有效占用，唯一约束兜底防双花 |
| 计票版本 `tally_versions` | 每次有效集合变化/封存生成不可改写快照 |
| 复核 `review_cases` | 截止后只能提复核与答复，**不能回写原封存** |

两条投票协议（预签凭据路 / 在线核验路）共用同一账本，互为防双花兜底：所有写操作先对议案行
`SELECT ... FOR UPDATE` 加锁串行化，再由 `vote_ledger` 唯一约束与剩余额度计算双重兜底。

### 1.2 增发认购办理（本题新增）

股东会批准增发方案后，办理员（角色 `handler`，账号 `OP`）收取认购申请、分配配额、核实缴款并
等待登记；股东随时能看到**哪些只是申请、哪些已占额度、哪些已有正式登记凭证**以及下一步该做什么。
随题种子给出**虚构已批准方案与资格名册**（G1/G2/G3，各 100 份 × 10 元，合格股东 A/B/C/E）。

**本题自主确定的认购与资金办理协议**（两种模式均获方案允许，正常缴足时最终配额与净款相同）：

| 约定 | 预缴退差（G1/G3，`prepay`） | 先配后缴（G2，`pay_after`） |
| --- | --- | --- |
| 申请 | 申请即按申请份数**全额预缴**（报送），办理员核实后成为**有效申请** | 申请即有效，无需预缴 |
| 配额 | 分配后配额即**认购成立**（已缴） | 分配出**待缴配额**并给出缴款期限 |
| 资金 | 净额 = 配额×单价，**差额生成退款**（A 预缴 800 分 67 份 → 退 130） | 按配额缴款（可多次），**核实足额**才认购成立；不产生初次退款 |
| 异常 | 分配时仍未核实的申请本轮失效，报送款作废 | 逾期未缴足**回收配额**；已核实部分缴款转退款，未核实报送款作废 |

共同规则：

- **申报上限**：股东首次申请时申报明确上限并固定（各轮一致）；各轮**仍占配额**（待缴+已缴+已登记）
  合计不得超过上限。例：A 上限 80、已占 67，新一轮最多再申请 **13**。
- **轮次**：每轮有效申请与分配规则在分配时固定并留痕；回收份额只进入**后续新轮次**，
  **不为售完强分给任何人**（B 违约回收 33 后，A 在上限内再申请 13，余 20 仍待新一轮）。
- **分配算法**：按有效申请占比用精确分数（`Fraction`）分配整数份（向下取整），余份按
  **小数余数由大到小**各补 1 份，余数相同按**稳定股东编号**（`persons.id`）升序；
  秘书没有任何认购写接口，办理员也无改数接口，**不允许临时照顾某人**。
  例：A 80、B 40 申购 100 份 → 66.67/33.33 → 整数 66/33，余数 0.67>0.33 → **A 67、B 33**。
- **资金核实**：收款分**报送**（网络返回成功）与**核实**（办理员确认入账）两态；
  **网络返回成功不等于资金已核实**，未核实款不计入资金口径，也不据此成立认购。
- **资金守恒**（每方案实时核验，界面与 `/funds` 可见）：
  `已核实收款 = 认购成立净额 + 退款（含回执丢失的未知款）+ 在途待决款`。
  在途待决 = 有效申请待分配的已核实预缴 + 待缴配额上的已核实缴款。
- **未知退款**：退款回执丢失后置为 `receipt_lost`，金额**挂账只计一次**——不重复扣减，
  也**不转为可再认购余额**（系统不设股东账户余额，每轮预缴都是一笔新收款）。
- **登记**：已缴只代表认购成立；取得**虚构登记回执**后才更新持有记录
  （`subscription_holdings`）。回执号唯一、配额唯一，**旧轮次回执重复入账不会增加第二次持有量**；
  晚于预期登记时间到达的回执标记**登记迟到**仍受理。**本次会议登记日票额快照保持不变，
  不因新认购给当次补票**。
- **方案撤回**：仅**配额确认前**（无已缴/已登记配额）可撤回；未分配申请与待缴配额全部废止，
  已核实款项全额转退款，未核实报送款作废。

### 1.3 题面样例（R1，会议表决）

A 名册 100，委托 P 投 60 并确认；P 在线赞成 60、A 本人反对 40、B 本人赞成 40：
当前有效总票 = 140，赞成 = 100，100 × 2 = 200 > 140，按虚构规则**通过**；
A 的名册 100 与代理 60 不会加成 160（账本按占用记账）。

---

## 2. 测试账号（口令统一 `demo123`）

| 账号 | 角色 | 虚构身份与份额 |
| --- | --- | --- |
| `SEC` | 秘书 | 闻岚：核准出席、维护回避名单、封存、审计汇总（**无改票接口、无认购办理接口**） |
| `AUD` | 计票复核 | 纪明：只读核验账本/版本链、答复复核案件、只读核验认购资金守恒 |
| `OP` | 认购办理员 | 欧阳：核实收款、分配配额、开轮/回收、退款与登记回执办理（按固定规则，无改数接口） |
| `A` | 股东 | 甲安，ordinary 100 份 |
| `B` | 股东 | 乙方，ordinary 40 份 |
| `C` | 股东 | 丙辰，ordinary 80 份（R2 初始回避 30 份） |
| `D` | 股东 | 丁达，preferred 50 份（仅 R4 有权；**不在**认购资格名册） |
| `E` | 股东 | 戊和，ordinary 30 份 |
| `P` / `Q` | 代理 | 彭璞 / 邱琴，只能在确认委托内代投 |

种子增发方案（均为虚构、股东会已批准，各 100 份 × 10 元，合格股东 A/B/C/E）：

| 方案 | 模式 | 用途 |
| --- | --- | --- |
| `G1` | 预缴退差 | 主演示：申请 80/40 → 分 67/33 → 退 130/70 → 登记 |
| `G2` | 先配后缴 | 主演示：待缴 670/330 → 部分缴款 → 逾期回收 33 → 二轮申请 13 余 20 |
| `G3` | 预缴退差 | 撤回演练：配额确认前撤回，已核实预缴全退 |

---

## 3. 一键启动（Docker Compose）

```bash
cd /workspace/105-feature-5
docker compose up --build
```

- 前端（秘书/股东/代理/复核/办理台五端）：http://localhost:8080
- 后端 API：http://localhost:8000
- PostgreSQL：localhost:5432（库 `vote_demo`，用户/密码 `ccdev/ccdev`）
- 后端启动时自动建表并写入虚构种子数据；`db` 首次初始化时另建测试库 `vote_test`

容器内一键跑后端场景测试：

```bash
docker compose run --rm tests
```

> 当前隔离工作区未安装 Docker 守护进程，Dockerfile/Compose 已按上述配置编写并通过 YAML
> 静态校验；实际 `docker compose up --build` 请在装有 Docker 的环境执行。本工作区内的验证
> 采用下方“本地开发”方式真实运行。

---

## 4. 本地开发与验证（本工作区实际执行方式）

前置：容器自带 PostgreSQL（127.0.0.1:5432，`ccdev/ccdev`）、Python 3.12、Node 22。

### 4.1 后端

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
. .venv/bin/activate
pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 准备业务库与测试库（旧库含老枚举时建议重建；启动时也会自动 ALTER TYPE 补 handler 值）
PGPASSWORD=ccdev /opt/postgresql-18/bin/psql -h 127.0.0.1 -U ccdev -d ccdev \
  -c "DROP DATABASE IF EXISTS vote_demo;" -c "CREATE DATABASE vote_demo;"
PGPASSWORD=ccdev /opt/postgresql-18/bin/psql -h 127.0.0.1 -U ccdev -d ccdev \
  -c "CREATE DATABASE vote_test;"   # 已存在可忽略

DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/vote_demo" \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 4.2 前端

```bash
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com \
  --cache ./.npm-cache --no-audit --no-fund
/opt/node-22/bin/npm run dev      # http://localhost:5173 ，/api 代理到 8000
/opt/node-22/bin/npm run build    # TypeScript 类型检查 + 生产构建
```

### 4.3 一键验证脚本

```bash
bash scripts/verify.sh   # 重建 vote_test → pytest 全量场景 → 前端 tsc+vite build
```

### 4.4 界面演示路径（五个本题场景）

1. **重复申请**：`A` 登录 →「增发认购」选 G1 → 提交申请 80/上限 80 并预缴 → 再次提交任意份数，
   被拒 `DUPLICATE_APPLICATION`（409，留痕可见）。
2. **预缴退差与资金守恒**：`B` 申请 40/上限 40；`OP` 登录 → 办理台 G1 → 逐笔「核实入账」→
   「分配第 1 轮配额」→ 得见 A 67/B 33、退款 130/70、守恒式 1200 = 1000 + 200；
   对 B 的退款「发出退款」→「回执丢失」，台账仍只计 70 一次（**退款回执丢失**演示）。
3. **登记与迟到**：`OP` 对 A 的配额录入回执号（如 `REG-G1-A-1`）→ 持有 +67；
   同一回执号再录入被拒 `DUPLICATE_RECEIPT`；先把「预期登记时间」调到过去再录 B 的回执，
   即标记**登记迟到**；会议端 R1 计票分母保持 250 不变。
4. **配额确认前方案撤回**：选 G3 → `A` 申请并预缴、`OP` 核实 →「撤回方案」→
   申请废止、300 元全额转退款、守恒式 300 = 300。
5. **先配后缴与回收**：选 G2 → `A`/`B` 各申请 80/40 → `OP` 分配 → `A` 缴 670（报送≠核实，
   `OP` 核实后认购成立）；`B` 只缴 200 → `OP` 把缴款期限调到过去 →「回收逾期配额」→
   B 的 33 被回收、200 转退款 →「开启新一轮」（可认购 33）→ `A` 申请 20 被拒
   `CAP_EXCEEDED`，改申请 13 成功 → 分配缴款后发行剩余 20，**不为售完强分给 A**。

---

## 5. 本题验证方式与已执行的验证结论

以下结论均为**本工作区内实际执行过**的验证（2026-11-28）。

### 5.1 后端 pytest：22 个用例全部通过（`python -m pytest tests -q` → 22 passed）

会议表决既有 14 例（重叠委托/撤回重投/并发防双花/回避重平衡/截止晚到/140 样例/严格过半/
凭据生命周期/两路防双花/跨议案限制/类别出席/隐私边界/未确认委托），认购新增 8 例：

| 要求的核对点 | 对应用例 | 实际验证内容 |
| --- | --- | --- |
| 题面数字：67/33、退 130/70、净收 1000 | `test_prepay_full_flow_67_33_refunds_conservation` | A80/B40→67/33；报送≠核实（核实前已核实为 0）；退款 130/70 待退；守恒 1200=1000+200；重复申请 409；退款回执丢失后不可再发/不可补确认、台账仍计 200；回执号/配额双重幂等（`DUPLICATE_RECEIPT`/`ALREADY_REGISTERED`）；持有恰 67+33；会议名册 A 仍 100、R1 分母 250 不变 |
| 分配算法并列打破 | `test_allocation_tiebreak_by_stable_shareholder_number` | A/B/C 各 40 申购 100：各 33⅓，余份 1 给编号最小者 A（34/33/33），留痕含分数与余数 |
| 配额确认前方案撤回 | `test_withdraw_before_allocation_refunds_verified_prepay` | 已核实预缴 800 全退、未核实报送款作废不产生退款；守恒 800=800；撤回后申请/分配/开轮均拒 |
| 先配后缴全流程 | `test_pay_after_partial_reclaim_and_second_round_cap` | 待缴 670/330 无初次退款；报送不等于成立；部分缴 200 后超缴被拒 `OVERPAYMENT`；未到期回收被拒；到期回收 B 的 33、200 转退款；守恒 870=670+200；二轮可认购 33；A 申请 20 被拒 `CAP_EXCEEDED`、申请 13 成功；最终 1000=800+200、余 20 待新轮 |
| 未核实资金不计入 | `test_unverified_payment_reclaimed_without_refund` | 缴款仅报送未核实即到期回收：配额回收、报送款作废、**不产生退款**，守恒 0=0 |
| 登记迟到与会议快照 | `test_late_registration_marks_late_and_keeps_meeting_snapshot` | 预期登记时间调整后回执标记 `late`；持有记录更新；会议名册与 R1 分母不变 |
| 上限与资格 | `test_caps_and_eligibility_guards` | 名册外 D 被拒 `NOT_ELIGIBLE`；申请超上限 `REQUEST_EXCEEDS_CAP`；上限不一致 `CAP_MISMATCH`；仍占 67 时申请 20 `CAP_EXCEEDED`、13 通过 |
| 角色与越权 | `test_role_and_privacy_guards` | 股东/秘书调办理接口 403（秘书无法照顾任何人）；股东不可见全局看板、复核只读可见；未登录 401；他人配额代缴 403 |

### 5.2 端到端联调（真实 uvicorn + 真实 HTTP，脚本驱动）

对运行中的后端（127.0.0.1:8000，库 `vote_demo`）按场景脚本逐项断言，输出
`E2E_ALL_SCENARIOS_PASSED`：G1 预缴退差全链路（含重复申请 409、报送≠核实、67/33、
退 130/70、守恒 1200=1000+200）、退款回执丢失只计一次、登记回执三重幂等与迟到标记、
会议快照不变、G3 撤回全退、秘书 403、G2 先配后缴（无初次退款、部分缴款、超缴拒、
到期回收 33、二轮 13/余 20、最终守恒 1000=800+200）。

前端经 Vite 代理（127.0.0.1:5173 → 8000）实测：登录 OP 拉取方案列表成功，
G1 剩余 0 / G2 剩余 20 / G3 已撤回，与 E2E 终态一致。

### 5.3 前端构建

`npm run build`：TypeScript 严格模式编译 + Vite 生产构建**通过**（41 模块，无类型错误）。
五端界面：秘书台、股东端（会议表决 + 增发认购两个页签）、代理端、计票复核端（含认购资金
只读核验）、认购办理台（核实/分配/开轮/回收/退款/登记/撤回/资金守恒面板）。

### 5.4 尚未在本工作区执行的验证

- `docker compose up --build`：本环境无 Docker 守护进程，未实际构建镜像；
  Dockerfile、nginx.conf、compose 与初始化脚本仅完成静态编写与 YAML 校验。

---

## 6. 目录结构

```
.
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI 入口、建表与种子初始化（含旧库枚举兼容）
│   │   ├── models.py                # 全部持久化模型与枚举（含认购九表）
│   │   ├── schemas.py               # Pydantic 请求/响应模式
│   │   ├── services.py              # 双路投票协议、行锁、撤回重平衡、封存、复核
│   │   ├── subscription_services.py # 认购办理：申请/分配算法/核实/回收/退款/登记/资金守恒
│   │   ├── security.py              # 演示 HMAC 登录令牌
│   │   ├── seed.py                  # 虚构身份/名册/议案/回避/出席 + 增发方案 G1/G2/G3 与资格名册
│   │   └── routers/                 # auth / meeting / delegations / votes / reviews / comms / subscriptions
│   ├── tests/                       # 22 个 pytest 场景用例（14 会议 + 8 认购）
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── views/                   # Login / Shareholder(+认购页签) / Proxy / Secretary / Auditor / Handler
│   │   ├── api.ts  types.ts  auth.tsx  components.tsx
│   ├── Dockerfile  nginx.conf
├── docker/init-test-db.sh           # Compose 首次启动自动建 vote_test
├── scripts/verify.sh                # 本地一键验证
└── docker-compose.yml
```

## 7. 主要拒绝原因代码（界面“被拒留痕”可见）

会议：`CLASS_NOT_ELIGIBLE`、`NOT_ATTENDING`、`FULLY_RECUSAL`、`DELEGATION_EXCEEDS_AVAILABLE`、
`DUPLICATE_DELEGATION`、`NO_CONFIRMED_DELEGATION`、`INSUFFICIENT_AVAILABLE`、
`CREDENTIAL_EXCEEDS_SELF/DELEGATION`、`CREDENTIAL_VOIDED/ALREADY_USED/HOLDER_MISMATCH`、
`LATE_AFTER_DEADLINE`、`PROPOSAL_NOT_OPEN`、`REVIEW_ONLY_AFTER_SEAL`、`SEAL_NOT_DUE`、`NOT_YOURS`。

认购：`NOT_ELIGIBLE`（不在资格名册）、`REQUEST_EXCEEDS_CAP`（申请超申报上限）、
`CAP_MISMATCH`（上限不一致）、`CAP_EXCEEDED`（仍占配额+本次超上限）、
`DUPLICATE_APPLICATION`（同轮重复申请）、`PLAN_NOT_OPEN`、`NO_COLLECTING_ROUND`、
`OVERPAYMENT`（超额缴款）、`ALLOCATION_NOT_PENDING`、`COLLECTION_NOT_REPORTED`、
`VERIFY_STATE_MISMATCH`、`NO_VALID_APPLICATIONS`、`ROUND_NOT_COLLECTING`、
`ROUND_STILL_COLLECTING`、`PENDING_PAYMENTS_EXIST`、`NOTHING_REMAINING`、
`RECLAIM_NOT_DUE`、`NOTHING_TO_RECLAIM`、`WITHDRAW_AFTER_CONFIRM`（已有认购成立不可撤回）、
`REFUND_NOT_PENDING`、`REFUND_NOT_ISSUED`、`DUPLICATE_RECEIPT`（旧回执不得双增）、
`ALREADY_REGISTERED`、`NOT_YOURS`。
