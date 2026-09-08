#!/usr/bin/env bash
# =====================================================================
# 平房租房管理系统 · 本地裸机开发模式(不用 Docker)
# 用法:
#   ./scripts/dev.sh            # 检查依赖 → 启动后端 8001 + 前端 5173
#   ./scripts/dev.sh --mysql    # 本机 3307 没有 MySQL 时,用 Docker 临时起一个
#   ./scripts/dev.sh stop       # 停掉本脚本管理的服务
#
# 说明:后端读 backend/.env(默认连本机 3307 的 MySQL);前端为 Vite 热更新。
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_PORT=8001
FRONT_PORT=5173
cd "$ROOT"

say() { echo -e "\033[1;36m[开发]\033[0m $*"; }
ok()  { echo -e "\033[1;32m[完成]\033[0m $*"; }
die() { echo -e "\033[1;31m[错误]\033[0m $*" >&2; exit 1; }

CMD="start"; MYSQL_FLAG=0
for arg in "$@"; do
  case "$arg" in
    stop) CMD="stop" ;;
    --mysql) MYSQL_FLAG=1 ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,2\}//'; exit 0 ;;
    *) echo "未知参数: $arg"; exit 1 ;;
  esac
done

if [ "$CMD" = "stop" ]; then
  lsof -ti ":${BACKEND_PORT}" 2>/dev/null | xargs kill 2>/dev/null || true
  lsof -ti ":${FRONT_PORT}" 2>/dev/null | xargs kill 2>/dev/null || true
  ok "已停止后端 ${BACKEND_PORT} / 前端 ${FRONT_PORT}"
  exit 0
fi

# ---------- 1. 系统依赖 ----------
command -v python3 >/dev/null 2>&1 || die "缺少 python3,请先安装(Python 3.10+)"
command -v node >/dev/null 2>&1 || die "缺少 Node.js,请先安装(Node 18+): https://nodejs.org"

# ---------- 2. 后端虚拟环境与依赖 ----------
# 统一用项目根的 .venv：以前建在 backend/.venv、启动却用 ../.venv，换台机器就跑不起来
VENV="$ROOT/.venv"
if [ ! -x "$VENV/bin/python" ]; then
  say "创建 Python 虚拟环境并安装依赖…"
  python3 -m venv "$VENV"
fi
# 依赖清单有变化时自动补装（含 pytest 等开发依赖）
"$VENV/bin/pip" install -q -r backend/requirements-dev.txt
ok "后端依赖就绪($VENV)"

# ---------- 3. 前端依赖 ----------
if [ ! -d frontend/node_modules ]; then
  say "安装前端依赖(npm install)…"
  (cd frontend && npm install --no-audit --no-fund)
fi
ok "前端依赖就绪(frontend/node_modules)"

# ---------- 4. MySQL(可选) ----------
if ! nc -z -w 2 127.0.0.1 3307 2>/dev/null; then
  if [ "$MYSQL_FLAG" = "1" ]; then
    command -v docker >/dev/null 2>&1 || die "本机 3307 无 MySQL 且未安装 Docker,无法自动创建数据库"
    say "用 Docker 启动开发用 MySQL(3307)…"
    docker run -d --name rental-mysql-dev -p 3307:3306 \
      -e MYSQL_ROOT_PASSWORD=root -e MYSQL_DATABASE=rental_system \
      -e MYSQL_USER=rental -e MYSQL_PASSWORD=rental123 \
      mysql:8.0 --character-set-server=utf8mb4
    say "等待 MySQL 就绪…"; sleep 15
  else
    say "提示:本机 3307 没有 MySQL。若需要数据库,运行 ./scripts/dev.sh --mysql"
  fi
else
  ok "检测到本机 MySQL(3307)"
fi

# ---------- 5. 启动服务 ----------
if lsof -ti ":${BACKEND_PORT}" >/dev/null 2>&1; then
  say "端口 ${BACKEND_PORT} 已被占用,视为后端已在运行,跳过。"
else
  say "执行数据库迁移…"
  (cd backend && "$VENV/bin/python" -m alembic upgrade head) || die "数据库迁移失败，请检查 backend/.env 的 DATABASE_URL"
  say "启动后端(uvicorn,端口 ${BACKEND_PORT},日志 /tmp/rental-backend.log)…"
  (cd backend && nohup "$VENV/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port "${BACKEND_PORT}" >/tmp/rental-backend.log 2>&1 &)
fi
if lsof -ti ":${FRONT_PORT}" >/dev/null 2>&1; then
  say "端口 ${FRONT_PORT} 已被占用,视为前端已在运行,跳过。"
else
  say "启动前端(Vite 热更新,端口 ${FRONT_PORT},日志 /tmp/rental-frontend.log)…"
  (cd frontend && nohup npm run dev >/tmp/rental-frontend.log 2>&1 &)
fi

sleep 4
curl -sf -o /dev/null "http://127.0.0.1:${BACKEND_PORT}/api/health" \
  && ok "后端就绪: http://127.0.0.1:${BACKEND_PORT}/docs (初始账号 admin/admin123,首次登录需改密)" \
  || die "后端未就绪,请查看 /tmp/rental-backend.log"
curl -sf -o /dev/null "http://localhost:${FRONT_PORT}/" \
  && ok "前端就绪: http://localhost:${FRONT_PORT}" \
  || die "前端未就绪,请查看 /tmp/rental-frontend.log"

ok "开发环境启动完成。停止: ./scripts/dev.sh stop"
say "跑测试: cd backend && $VENV/bin/python -m pytest tests/ -v   (用 MySQL，测试库自动创建)"
