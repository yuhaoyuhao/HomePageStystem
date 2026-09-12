#!/usr/bin/env bash
# =====================================================================
# 平房租房管理系统 · 首次部署脚本(Docker Compose 模式,推荐)
# 用法:
#   ./scripts/deploy.sh                  # 完整首次部署(装依赖→配置→构建→启动→装每日备份)
#   ./scripts/deploy.sh --demo           # 部署后额外灌入演示数据
#   ./scripts/deploy.sh --check          # 只做环境预检,不做任何变更
#   ./scripts/deploy.sh --tls example.com --email me@example.com
#                                        # 用 Let's Encrypt 签发证书并开启 HTTPS
#   ./scripts/deploy.sh --no-cron        # 跳过每日自动备份的定时任务安装
#
# 适用:Linux 服务器(自动安装 Docker)/ macOS(引导安装 Docker Desktop)
# 后续日常启停请用 ./scripts/start.sh
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

DEMO=0; CHECK=0; NOCRON=0; TLS_DOMAIN=""; TLS_EMAIL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --demo) DEMO=1 ;;
    --check) CHECK=1 ;;
    --no-cron) NOCRON=1 ;;
    --tls) TLS_DOMAIN="${2:-}"; shift ;;
    --email) TLS_EMAIL="${2:-}"; shift ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,2\}//'; exit 0 ;;
    *) echo "未知参数: $1"; exit 1 ;;
  esac
  shift
done

say()  { echo -e "\033[1;36m[部署]\033[0m $*"; }
ok()   { echo -e "\033[1;32m[完成]\033[0m $*"; }
warn() { echo -e "\033[1;33m[注意]\033[0m $*"; }
die()  { echo -e "\033[1;31m[错误]\033[0m $*" >&2; exit 1; }

# ---------- 0. 预检模式(--check 只读,不安装任何东西) ----------
if [ "$CHECK" = "1" ]; then
  command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 \
    && ok "预检通过:Docker 运行中。可执行完整部署: ./scripts/deploy.sh" \
    || die "未检测到运行中的 Docker。完整部署时本脚本会自动安装(Linux),macOS 需先装 Docker Desktop。"
  docker compose version >/dev/null 2>&1 || die "缺少 Docker Compose 插件。"
  [ -f .env ] && ok "预检通过:.env 已存在" || say "提示:.env 尚未生成(完整部署时会自动创建)。"
  exit 0
fi

# ---------- 1. Docker 与 Compose ----------
OS="$(uname -s)"
if ! command -v docker >/dev/null 2>&1; then
  if [ "$OS" = "Linux" ]; then
    say "未检测到 Docker,开始自动安装(官方脚本,约 1-2 分钟)…"
    curl -fsSL https://get.docker.com | sh
    systemctl enable --now docker 2>/dev/null || true
    if ! id -nG "$(whoami)" | grep -qw docker; then
      usermod -aG docker "$(whoami)" 2>/dev/null || true
      die "已把当前用户加入 docker 组,需要重新登录生效。请重新登录后再次运行本脚本。"
    fi
  elif [ "$OS" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
      say "未检测到 Docker,尝试通过 Homebrew 安装 Docker Desktop…"
      brew install --cask docker || die "自动安装失败,请手动安装 Docker Desktop: https://www.docker.com/products/docker-desktop"
      die "请打开一次 Docker Desktop 完成初始化,然后重新运行本脚本。"
    else
      die "未检测到 Docker。请先安装 Docker Desktop: https://www.docker.com/products/docker-desktop"
    fi
  else
    die "不支持的系统: $OS"
  fi
fi
docker info >/dev/null 2>&1 || die "Docker 已安装但守护进程未运行,请先启动 Docker。"

if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE="docker-compose"
else
  die "缺少 Docker Compose 插件(Docker 20.10+ 一般自带)。"
fi
say "Docker 就绪:$(docker --version) / $COMPOSE"

# ---------- 2. 环境变量与密钥 ----------
gen() { python3 -c "import secrets;print(secrets.token_hex(32))" 2>/dev/null || openssl rand -hex 32; }

if [ ! -f .env ]; then
  say "生成根目录 .env(含随机密钥)…"
  cat > .env <<EOF
# 服务端口
WEB_PORT=8080
WEB_TLS_PORT=8443
# 时区(账期/逾期/单据编号都按它计算)
TZ=Asia/Shanghai
# 运行模式:prod 会拒绝弱密钥启动并关闭接口文档
APP_ENV=prod
# MySQL 口令(部署后请妥善保管)
MYSQL_ROOT_PASSWORD=$(gen)
MYSQL_PASSWORD=$(python3 -c "import secrets;print(secrets.token_hex(12))" 2>/dev/null || openssl rand -hex 12)
# JWT / 敏感字段加密密钥。改 AES_KEY 会导致已存的身份证号无法解密,上线后不要动。
JWT_SECRET=$(gen)
AES_KEY=$(gen)
# 管理员初始密码(首次登录会强制要求修改)。随机生成,部署完成后会打印一次,
# 不要用 admin123 这类弱口令——它出现在 compose 默认值里的日子已经结束了。
ADMIN_INIT_PASSWORD=$(gen)
# 日志级别与并发
LOG_LEVEL=INFO
WEB_CONCURRENCY=2
DB_POOL_SIZE=5
# 备份异地同步(留空=只留本机)。rsync 目标写 user@host:/path，对象存储写 rclone:remote:bucket
BACKUP_REMOTE=
EOF
  chmod 600 .env
  ok ".env 已生成(权限 600)"
else
  say ".env 已存在,跳过生成。"
  # 老版本 .env 可能缺必需变量，补齐后 compose 才能起来——清单必须与 docker-compose.yml
  # 的 :? 强制变量一一对应。AES_KEY 只能随机补：生产模式的密钥校验本来就拒绝模板值。
  # 若历史数据是用模板默认加密的，补随机值前必须先解密（见警告输出）。
  for kv in "MYSQL_ROOT_PASSWORD=$(gen)" "MYSQL_PASSWORD=$(python3 -c "import secrets;print(secrets.token_hex(12))" 2>/dev/null || openssl rand -hex 12)" "JWT_SECRET=$(gen)" "AES_KEY=$(gen)" "TZ=Asia/Shanghai" "APP_ENV=prod" "WEB_TLS_PORT=8443" \
            "ADMIN_INIT_PASSWORD=$(gen)" "LOG_LEVEL=INFO" "WEB_CONCURRENCY=2" "DB_POOL_SIZE=5" "BACKUP_REMOTE="; do
    key="${kv%%=*}"
    grep -qE "^${key}=" .env || { echo "$kv" >> .env; say "补充 .env 缺失项: $key"; }
  done
  # 用模板默认密钥跑过业务的库，换新 AES_KEY 后历史身份证密文将无法解密
  if [ -d backend/uploads ] || [ -n "$(docker volume ls -q 2>/dev/null | grep uploads)" ]; then
    grep -qE "^AES_KEY=" .env && warn "请确认新补的 AES_KEY 与历史数据加密时所用的一致：不一致则已存身份证号无法解密（此前未显式配置过的部署用的是模板默认值）" || true
  fi
fi

# 校验密钥不是模板值
for key in JWT_SECRET AES_KEY; do
  val=$(grep -E "^${key}=" .env | head -1 | cut -d= -f2-)
  case "$val" in
    ""|*change*|*please*) die "$key 仍是占位值,请改成随机串: $(gen)" ;;
  esac
  [ "${#val}" -ge 16 ] || die "$key 太短(至少 16 位),请改成随机串: $(gen)"
done

# backend/.env 仅本地裸机开发用;容器模式由 compose 注入环境变量
[ -f backend/.env ] || { cp backend/.env.example backend/.env; say "已从模板生成 backend/.env(本地开发用)。"; }

mkdir -p certs backups

# ---------- 3. 构建镜像并启动 ----------
say "构建镜像(pip/npm 在容器内进行,首次约 3-6 分钟)…"
$COMPOSE build
say "启动服务(mysql + api + web,api 启动时自动执行数据库迁移)…"
$COMPOSE up -d

# ---------- 4. 健康检查 ----------
WEB_PORT_TMP=$(grep -E '^WEB_PORT=' .env | cut -d= -f2)
WEB_PORT="${WEB_PORT_TMP:-8080}"
say "等待服务就绪(最长 180 秒,含数据库迁移)…"
READY=0
for i in $(seq 1 90); do
  if curl -sf "http://localhost:${WEB_PORT}/api/health" >/dev/null 2>&1; then READY=1; break; fi
  sleep 2
done
[ "$READY" = "1" ] || { $COMPOSE logs --tail 60 api web; die "服务未在预期时间内就绪,请查看上方日志。"; }
ok "服务已就绪: http://localhost:${WEB_PORT}"

# ---------- 5. 可选:演示数据 ----------
if [ "$DEMO" = "1" ]; then
  say "灌入演示数据…"
  $COMPOSE exec -T api python scripts/seed_demo.py || die "演示数据灌入失败"
  ok "演示数据完成。管理员仍是 .env 里的随机初始密码（见下方打印），演示账号 xiaowang/staff123 已关闭强制改密"
fi

# ---------- 6. 每日自动备份 ----------
if [ "$NOCRON" = "0" ]; then
  if command -v crontab >/dev/null 2>&1; then
    CRON_LINE="15 3 * * * cd $ROOT && ./scripts/start.sh backup >> $ROOT/backups/cron.log 2>&1"
    if crontab -l 2>/dev/null | grep -Fq "$ROOT/scripts/start.sh backup"; then
      say "每日备份任务已存在,跳过。"
    else
      ( crontab -l 2>/dev/null; echo "$CRON_LINE" ) | crontab -
      ok "已安装每日 03:15 自动备份(保留 30 天,输出到 backups/cron.log)"
    fi
  else
    warn "系统没有 crontab,未能安装自动备份。请自行安排每日执行:./scripts/start.sh backup"
  fi
fi

# ---------- 7. 可选:HTTPS ----------
if [ -n "$TLS_DOMAIN" ]; then
  say "为 $TLS_DOMAIN 申请 Let's Encrypt 证书…"
  [ -n "$TLS_EMAIL" ] || die "签发证书需要邮箱,请加 --email you@example.com"
  command -v docker >/dev/null || die "需要 Docker 来运行 certbot"
  # standalone 模式：certbot 自己起临时服务验证，要求 80 端口能被公网访问且未被占用
  # （WEB_PORT=80 时会与 web 容器冲突，届时先 $COMPOSE stop web 再签发）
  docker run --rm \
    -v "$ROOT/certs-le:/etc/letsencrypt" \
    -p 80:80 \
    certbot/certbot certonly --standalone --non-interactive --agree-tos \
    -m "$TLS_EMAIL" -d "$TLS_DOMAIN" || die "证书签发失败(检查域名解析与 80 端口是否可达)"
  cp "certs-le/live/$TLS_DOMAIN/fullchain.pem" certs/fullchain.pem
  cp "certs-le/live/$TLS_DOMAIN/privkey.pem" certs/privkey.pem
  chmod 600 certs/privkey.pem
  $COMPOSE restart web
  ok "HTTPS 已启用: https://$TLS_DOMAIN:$(grep -E '^WEB_TLS_PORT=' .env | cut -d= -f2)"
  # 证书 90 天到期：续期装进 crontab（每月 1 号凌晨 4 点），不再只打印提示靠人记
  RENEW_LINE="0 4 1 * * docker run --rm -v $ROOT/certs-le:/etc/letsencrypt -p 80:80 certbot/certbot renew && cp $ROOT/certs-le/live/$TLS_DOMAIN/*.pem $ROOT/certs/ && cd $ROOT && $COMPOSE restart web >> $ROOT/backups/cert-renew.log 2>&1"
  if crontab -l 2>/dev/null | grep -Fq "certbot/certbot renew"; then
    say "证书续期任务已存在,跳过。"
  elif command -v crontab >/dev/null 2>&1; then
    ( crontab -l 2>/dev/null; echo "$RENEW_LINE" ) | crontab -
    ok "已安装每月 1 日 04:00 证书续期任务(日志 backups/cert-renew.log)"
  else
    warn "系统没有 crontab，未能自动续期。请每月手工执行："
    echo "  docker run --rm -v $ROOT/certs-le:/etc/letsencrypt -p 80:80 certbot/certbot renew && \\"
    echo "  cp $ROOT/certs-le/live/$TLS_DOMAIN/*.pem $ROOT/certs/ && cd $ROOT && $COMPOSE restart web"
  fi
fi

ok "首次部署完成!"
# 初始密码只在这里完整显示一次(已在 .env 里,权限 600);老版本部署仍是 admin123 的话,提示改掉
ADMIN_PW=$(grep -E '^ADMIN_INIT_PASSWORD=' .env | cut -d= -f2-)
ADMIN_NOTE="首次登录会强制要求修改密码"
if [ "$ADMIN_PW" = "admin123" ]; then
  ADMIN_NOTE="⚠ 仍是弱口令 admin123,请改 .env 后重建 api 容器,或首次登录立即修改"
fi
cat <<EOF

  访问地址 : http://localhost:${WEB_PORT}   (局域网用服务器 IP 访问)
  默认账号 : admin / ${ADMIN_PW}   ← ${ADMIN_NOTE}
  数据备份 : 每日 03:15 自动备份到 backups/(数据库 + 合同扫描件),保留 30 天
  常用运维 : ./scripts/start.sh status | logs | backup | stop | restart
  开启 HTTPS: ./scripts/deploy.sh --tls 你的域名 --email 你的邮箱

EOF
