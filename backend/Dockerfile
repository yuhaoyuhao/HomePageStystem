FROM python:3.12-slim

# 时区跟业务一致：容器默认 UTC 会让账期、应缴日、逾期判定整体差一天
ENV TZ=Asia/Shanghai
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

WORKDIR /app

COPY requirements.txt requirements.lock ./
# 版本钉在 lock 上（-c 约束）：CI 的 pip-audit 审的就是这份 lock，镜像装的也必须是它。
# txt 的范围与 lock 冲突时这里直接失败，而不是悄悄解析出一套没审过的版本（B-16）
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .
COPY scripts ./scripts
COPY docker-entrypoint.sh .
RUN chmod +x docker-entrypoint.sh

ENV UPLOAD_DIR=/app/uploads
# 单 worker 顶不住并发；WEB_CONCURRENCY 由 compose 传入，连接池按它分摊（见 core/config.py）
ENV WEB_CONCURRENCY=2
EXPOSE 8000
ENTRYPOINT ["./docker-entrypoint.sh"]
# 不开 --proxy-headers：信任任意来源的 X-Forwarded-For 会让 request.client 取到客户端伪造的值。
# 来源 IP 只认 nginx 覆盖写入的 X-Real-IP（services/audit.client_ip）
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY}"]
