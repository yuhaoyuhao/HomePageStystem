"""日志：开发看得清，生产可检索，一次请求能串起来。

改造前只有 traceback.print_exc() 和几处 print——出了错只能在容器日志里看到一段
没有上下文的栈：不知道是谁在什么请求上触发的，也没法和 nginx 的访问日志对上。

不引第三方依赖：标准 logging + 一个 contextvar 存请求 id 就够这个规模用了。
生产（ENV=prod）输出单行 JSON 便于检索，开发输出人类可读的一行。
"""
import json
import logging
import sys
import uuid
from contextvars import ContextVar

from .config import settings

# 当前请求的 id：中间件在入口塞进来，日志与错误响应都带上它
_request_id: ContextVar[str] = ContextVar("request_id", default="-")


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def set_request_id(value: str) -> None:
    _request_id.set(value)


def get_request_id() -> str:
    return _request_id.get()


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


class JsonFormatter(logging.Formatter):
    """生产用：一行一个 JSON，方便 grep 与日志系统采集。"""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "message": record.getMessage(),
        }
        # 结构化字段：logger.info("x", extra={"fields": {...}})
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """开发用：一行读完，异常栈照常展开。"""

    def format(self, record: logging.LogRecord) -> str:
        rid = getattr(record, "request_id", "-")
        head = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<5} [{rid}] {record.name}: {record.getMessage()}"
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            head += " " + " ".join(f"{k}={v}" for k, v in fields.items())
        if record.exc_info:
            head += "\n" + self.formatException(record.exc_info)
        return head


def configure() -> None:
    """在应用启动时调用一次。uvicorn 自己的 logger 也接过来，避免两套格式混在一起。"""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if settings.is_prod else TextFormatter())
    handler.addFilter(_RequestIdFilter())

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.LOG_LEVEL.upper())

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = True

    # SQL 语句默认不打，需要时把 LOG_LEVEL 调成 DEBUG 再单独开
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
