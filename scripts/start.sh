#!/usr/bin/env bash
# =====================================================================
# 平房租房管理系统 · 日常启停与运维(Docker Compose 模式)
# 用法:
#   ./scripts/start.sh              # 启动(已构建,直接拉起)
#   ./scripts/start.sh --build      # 代码有更新:重新构建镜像并启动(自动跑数据库迁移)
#   ./scripts/start.sh stop         # 停止全部服务(数据保留)
#   ./scripts/start.sh restart      # 重启
#   ./scripts/start.sh status       # 查看运行状态
#   ./scripts/start.sh logs [服务]  # 看日志(服务: mysql/api/web,默认跟踪 api+web)
#   ./scripts/start.sh backup       # 备份数据库 + 上传文件(合同扫描件)到 backups/,清理 30 天前的旧备份
#   ./scripts/start.sh restore <文件>  # 从备份文件恢复数据库或上传文件(会覆盖当前数据,需二次确认)
#   ./scripts/start.sh migrate      # 只执行数据库迁移(一般由 api 启动时自动完成)
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if docker compose version >/dev/null 2>&1; then COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then COMPOSE="docker-compose"
else echo "[错误] 未找到 Docker Compose"; exit 1; fi
docker info >/dev/null 2>&1 || { echo "[错误] Docker 未运行"; exit 1; }

WEB_PORT_TMP=$(grep -E '^WEB_PORT=' .env 2>/dev/null | cut -d= -f2)
WEB_PORT="${WEB_PORT_TMP:-8080}"
BACKUP_KEEP_DAYS_TMP=$(grep -E '^BACKUP_KEEP_DAYS=' .env 2>/dev/null | cut -d= -f2)
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS_TMP:-30}"

# 老 .env 补齐：compose 对 5 个必需变量是「缺失即拒启」，缺一个则本脚本所有子命令
# （连 stop/status 都算）在解析阶段就失败。deploy.sh 有同样的补齐逻辑；这里兜底。
# AES_KEY 补随机值：生产模式的密钥校验本来就拒绝模板值。若历史身份证密文是用
# 模板默认密钥加密的，需要改回模板值或先解密——见警告输出。
MISSING_REQUIRED=0
for key in MYSQL_ROOT_PASSWORD MYSQL_PASSWORD JWT_SECRET AES_KEY ADMIN_INIT_PASSWORD; do
  grep -qE "^${key}=" .env 2>/dev/null && continue
  MISSING_REQUIRED=1
  case "$key" in
    ADMIN_INIT_PASSWORD) LEN=8 ;;
    *) LEN=32 ;;
  esac
  VALUE=$(python3 -c "import secrets;print(secrets.token_hex($LEN))" 2>/dev/null || openssl rand -hex "$LEN")
  echo "${key}=${VALUE}" >> .env
  if [ "$key" = "AES_KEY" ]; then
    echo "[警告] .env 缺 AES_KEY，已随机补齐。若库里的身份证密文是用模板默认密钥加密的，请改回模板值或先解密，否则历史证件号无法解密！" >&2
  else
    echo "[警告] .env 缺 ${key}，已生成随机值补齐" >&2
  fi
done
if [ "$MISSING_REQUIRED" = "1" ]; then chmod 600 .env 2>/dev/null || true; fi

wait_ready() {
  for i in $(seq 1 60); do
    curl -sf "http://localhost:${WEB_PORT}/api/health" >/dev/null 2>&1 && { echo -e "\033[1;32m[完成]\033[0m 服务就绪: http://localhost:${WEB_PORT}"; return 0; }
    sleep 2
  done
  echo "[警告] 120 秒内未就绪,请用 ./scripts/start.sh logs 查看"; return 1
}

CMD="${1:-start}"
case "$CMD" in
  start)
    $COMPOSE up -d; wait_ready ;;
  --build|update)
    echo "[部署] 重新构建镜像…"; $COMPOSE build; $COMPOSE up -d; wait_ready ;;
  stop)
    $COMPOSE down; echo "[完成] 已停止(数据保留在 docker 卷中)" ;;
  restart)
    $COMPOSE restart; wait_ready ;;
  status)
    $COMPOSE ps ;;
  logs)
    SVC="${2:-}"
    if [ -n "$SVC" ]; then $COMPOSE logs -f --tail 100 "$SVC"
    else $COMPOSE logs -f --tail 50 api web; fi ;;
  migrate)
    $COMPOSE exec -T api alembic upgrade head && echo "[完成] 数据库已升级到最新版本" ;;
  backup)
    mkdir -p backups
    FILE="backups/rental_$(date +%Y%m%d_%H%M%S).sql.gz"
    # --single-transaction：不锁表，备份期间系统照常可用。
    # 先写 .part 临时文件、校验通过再改名：半截文件留在 backups/ 会被异地同步当真备份推走
    if ! $COMPOSE exec -T mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --databases rental_system' \
      | gzip > "$FILE.part"; then
      rm -f "$FILE.part"
      echo "[错误] 数据库备份失败(mysqldump 中断),请检查 MySQL 是否在运行" >&2
      exit 1
    fi
    # 完整性校验：空文件与截断文件都不能当备份用
    if [ ! -s "$FILE.part" ] || ! gzip -t "$FILE.part" 2>/dev/null; then
      rm -f "$FILE.part"
      echo "[错误] 备份失败(输出为空或截断),请检查 MySQL 是否在运行" >&2
      exit 1
    fi
    mv "$FILE.part" "$FILE"
    echo "[完成] 已备份数据库到 $FILE ($(du -h "$FILE" | cut -f1))"

    # 上传文件（合同扫描件，含身份证）在 api 容器的 uploads 卷里，和数据库分开存——
    # 只备 MySQL 的话，库恢复了扫描件也找不回来，等于身份证档案全毁
    UFILE="backups/rental_uploads_$(date +%Y%m%d_%H%M%S).tar.gz"
    if $COMPOSE exec -T api sh -c 'test -d /app/uploads' 2>/dev/null; then
      $COMPOSE exec -T api tar czf - -C /app uploads > "$UFILE.part"
      # gzip -t 校验完整性：截断的 tar.gz 非空也能过 [ -s ] 这一关
      if [ -s "$UFILE.part" ] && gzip -t "$UFILE.part" 2>/dev/null; then
        mv "$UFILE.part" "$UFILE"
        echo "[完成] 已备份上传文件到 $UFILE ($(du -h "$UFILE" | cut -f1))"
      elif [ -n "$UFILE" ]; then
        rm -f "$UFILE.part"
        echo "[警告] uploads 备份失败或为空,跳过" >&2
      fi
    else
      echo "[警告] api 容器不可用,本次只备了数据库,上传文件(合同扫描件)未备份" >&2
    fi

    find backups -name 'rental_*_*.gz' -type f ! -name '*.part' -mtime "+${BACKUP_KEEP_DAYS}" -delete 2>/dev/null || true
    # 崩溃残留的半截 .part 一并清掉（保留 1 天，便于排查当时为何失败）
    find backups -name 'rental_*.part' -type f -mtime +1 -delete 2>/dev/null || true
    echo "[完成] 备份保留最近 ${BACKUP_KEEP_DAYS} 天"
    # 异地同步：本机磁盘坏了备份也就一起没了。失败只告警——本机那份已经落地，
    # 不该因为网络问题让整个备份任务算失败（退出码保持 0，别让 cron 告警误报）。
    REMOTE=$(grep -E '^BACKUP_REMOTE=' .env 2>/dev/null | cut -d= -f2-)
    if [ -n "$REMOTE" ]; then
      case "$REMOTE" in
        rclone:*)
          TARGET="${REMOTE#rclone:}"
          if command -v rclone >/dev/null 2>&1; then
            SYNC_OK=1
            for f in backups/rental_*.gz; do
              [ -f "$f" ] || continue
              rclone copy "$f" "$TARGET" || { SYNC_OK=0; echo "[警告] 异地同步失败（本机备份仍在）: $f"; }
            done
            if [ "$SYNC_OK" = "1" ]; then echo "[完成] 已同步到 $TARGET"; fi
          else
            echo "[警告] 配了 BACKUP_REMOTE 但没装 rclone，跳过异地同步"
          fi ;;
        *)
          if command -v rsync >/dev/null 2>&1; then
            rsync -az backups/rental_*.gz "$REMOTE/" && echo "[完成] 已同步到 $REMOTE" \
              || echo "[警告] 异地同步失败（本机备份仍在）: $REMOTE"
          else
            echo "[警告] 配了 BACKUP_REMOTE 但没装 rsync，跳过异地同步"
          fi ;;
      esac
    fi ;;
  restore)
    FILE="${2:-}"
    [ -f "$FILE" ] || { echo "[错误] 请指定备份文件: ./scripts/start.sh restore backups/rental_xxx.sql.gz"; exit 1; }
    echo "[警告] 这会用 $FILE 覆盖当前数据，且不可撤销。"
    printf "确认请输入 yes: "; read -r ans
    [ "$ans" = "yes" ] || { echo "已取消"; exit 0; }
    case "$FILE" in
      *rental_uploads_*)
        # 上传文件备份：宿主机 gunzip 解成裸 tar 流后，容器内不能再带 -z
        # （GNU tar 显式给压缩选项时会无条件走 gzip 过滤，对裸流直接报错）
        $COMPOSE exec -T api sh -c 'mkdir -p /app/uploads'
        gunzip -c "$FILE" | $COMPOSE exec -T api tar xf - -C /app
        $COMPOSE restart api
        echo "[完成] 已从 $FILE 恢复上传文件" ;;
      *)
        gzip -dc "$FILE" | $COMPOSE exec -T mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD"'
        $COMPOSE restart api
        echo "[完成] 已从 $FILE 恢复数据库" ;;
    esac ;;
  *)
    grep '^#' "$0" | sed 's/^# \{0,2\}//'; exit 1 ;;
esac
