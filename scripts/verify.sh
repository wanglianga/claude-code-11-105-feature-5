#!/usr/bin/env bash
# 本地一键验证：重建测试库 → 后端全部场景测试（会议 14 + 认购 8）→ 前端类型检查与构建
set -euo pipefail

PSQL=/opt/postgresql-18/bin/psql
PY=/opt/python-3.12/bin/python3
NPM=/opt/node-22/bin/npm
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> 1/3 准备 PostgreSQL 测试库 vote_test"
PGPASSWORD=ccdev "$PSQL" -h 127.0.0.1 -U ccdev -d ccdev -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS vote_test;" \
  -c "CREATE DATABASE vote_test;"

echo "==> 2/3 后端 pytest 场景测试"
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  "$PY" -m venv .venv
  . .venv/bin/activate
  pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
else
  . .venv/bin/activate
fi
python -m pytest tests -q

echo "==> 3/3 前端 TypeScript 检查与生产构建"
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  "$NPM" install --registry=https://registry.npmmirror.com --cache ./.npm-cache --no-audit --no-fund
fi
"$NPM" run build

echo "ALL_VERIFY_STEPS_PASSED"
