#!/bin/sh
# 仅在数据卷首次初始化时执行：创建 pytest 使用的独立测试库
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-EOSQL
    SELECT 'CREATE DATABASE vote_test'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'vote_test')\gexec
EOSQL
