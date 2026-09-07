#!/bin/sh
# 容器启动：先把数据库结构升到最新，再拉起服务。
# 迁移失败就直接退出——宁可不启动，也不要拿旧表结构跑新代码。
set -e

echo "[entrypoint] 等待数据库就绪…"
python - <<'PY'
import os, sys, time
from sqlalchemy import create_engine, text

url = os.environ["DATABASE_URL"]
for i in range(60):
    try:
        create_engine(url, pool_pre_ping=True).connect().execute(text("SELECT 1"))
        print("[entrypoint] 数据库已就绪")
        sys.exit(0)
    except Exception as e:
        if i % 10 == 0:
            print(f"[entrypoint] 第 {i + 1} 次重试: {e.__class__.__name__}")
        time.sleep(2)
print("[entrypoint] 数据库连接超时", file=sys.stderr)
sys.exit(1)
PY

# 迁移机制引入之前部署的库：有业务表但没有 alembic_version，先打 baseline 标记再升级
NEED_STAMP=$(python - <<'PY'
import os
from sqlalchemy import create_engine, inspect

tables = set(inspect(create_engine(os.environ["DATABASE_URL"])).get_table_names())
print("yes" if "bill" in tables and "alembic_version" not in tables else "no")
PY
)
if [ "$NEED_STAMP" = "yes" ]; then
  echo "[entrypoint] 检测到迁移引入前的旧库，打 baseline 标记 0001"
  alembic stamp 0001
fi

echo "[entrypoint] 执行数据库迁移…"
alembic upgrade head
echo "[entrypoint] 迁移完成"

exec "$@"
