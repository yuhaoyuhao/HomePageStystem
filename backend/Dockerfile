FROM python:3.12-slim

# 时区跟业务一致：容器默认 UTC 会让账期、应缴日、逾期判定整体差一天
ENV TZ=Asia/Shanghai
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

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
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips '*'"]
