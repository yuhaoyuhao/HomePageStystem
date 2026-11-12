import re
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.router import api_router
from .api.v1.receipts import public_receipt
from .core.config import check_secrets, settings
from .core.init_db import init_db
from .utils.timez import tz
from .core.logging import (
    configure as configure_logging,
    get_logger,
    get_request_id,
    new_request_id,
    set_request_id,
)

logger = get_logger("app.http")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    check_secrets()
    tz()  # 时区加载失败即拒绝启动：退回 UTC 会让账期、逾期整体差一天（B-19）
    init_db()
    logger.info("服务启动", extra={"fields": {"env": settings.ENV, "tz": settings.TIMEZONE}})
    yield


app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
    # 生产环境不暴露接口文档与 schema
    docs_url=None if settings.is_prod else "/docs",
    redoc_url=None if settings.is_prod else "/redoc",
    openapi_url=None if settings.is_prod else "/openapi.json",
)

# 生产走 nginx 同源反代，不需要跨域；开发环境放行本机 Vite。
# 注意 allow_origins=["*"] 与 allow_credentials=True 是无效组合，浏览器会直接拒绝。
if not settings.is_prod:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5175",
            "http://127.0.0.1:5175",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# 上传目录不再作为静态目录挂载：合同扫描件含身份证，一律走 /api/v1/uploads 的鉴权下载接口。

app.include_router(api_router, prefix="/api/v1")


# 不记访问日志的噪声路径
_QUIET_PATHS = {"/api/health"}
_REQUEST_ID_OK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")
async def request_context(request: Request, call_next):
    """给每个请求分配 id，记一条访问日志，并补上安全响应头。

    id 会出现在这次请求产生的所有日志与 5xx 响应里——线上有人报错时，
    拿着响应里的 request_id 就能把整条链路捞出来。
    """
    # 客户端带来的 request_id 只收短的安全字符：以前原样采用，客户端能往日志里塞任意内容、冒用别人的 id（B-19）
    incoming = request.headers.get("x-request-id") or ""
    request_id = incoming if _REQUEST_ID_OK.match(incoming) else new_request_id()
    set_request_id(request_id)
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        # 未捕获异常在这里兜成 500：交给外层 ServerErrorMiddleware 的话，响应没有 X-Request-Id、
        # 没有安全头，也不进下面的访问日志（B-19）
        logger.exception(
            "未捕获异常 %s %s",
            request.method,
            request.url.path,
            extra={"fields": {"method": request.method, "path": request.url.path}},
        )
        response = JSONResponse(
            status_code=500,
            content={"code": 500, "message": "服务器内部错误", "request_id": request_id, "data": None},
        )

    cost_ms = round((time.perf_counter() - started) * 1000, 1)
    if request.url.path not in _QUIET_PATHS:
        logger.info(
            "%s %s %s",
            request.method,
            request.url.path,
            response.status_code,
            extra={
                "fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "cost_ms": cost_ms,
                }
            },
        )
    response.headers["X-Request-Id"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.scope.get("endpoint") is public_receipt:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def health():
    """存活探针：连数据库一起探，DB 挂了不应该报「健康」。"""
    from sqlalchemy import text

    from .core.database import SessionLocal

    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"code": 0, "message": "ok", "data": {"status": "up", "db": "up"}}
    except Exception:
        logger.exception("健康检查失败：数据库不可用")
        return JSONResponse(
            status_code=503,
            content={"code": 503, "message": "database unavailable", "data": {"status": "degraded", "db": "down"}},
        )
    finally:
        db.close()


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # error 是给前端分支用的机器码（见 core/errors.py）；message 只给人看
    if exc.status_code >= 500:
        # 主动抛的 500（收据码生成失败、证件号解密失败）以前完全不进日志（B-19）
        logger.error(
            "服务端错误 %s %s %s：%s",
            request.method,
            request.url.path,
            exc.status_code,
            exc.detail,
            extra={"fields": {"path": request.url.path, "status": exc.status_code, "error": getattr(exc, "error", None)}},
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.status_code,
            "message": str(exc.detail),
            "error": getattr(exc, "error", None),
            "data": None,
        },
    )


@app.exception_handler(StarletteHTTPException)
async def starlette_http_exception_handler(request: Request, exc: StarletteHTTPException):
    # 路由级 404/405 等由 Starlette 抛出，统一成与业务一致的 {code, message, error} 形态
    error = {404: "route_not_found", 405: "method_not_allowed"}.get(exc.status_code)
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": str(exc.detail), "error": error, "data": None},
    )


def _validation_msg_zh(err: dict) -> str:
    """把 pydantic 的英文校验信息翻成中文；没覆盖到的类型退回原文。"""
    ctx = err.get("ctx") or {}
    kind = err.get("type", "")
    table = {
        "missing": "必填",
        "string_too_long": f"长度不能超过 {ctx.get('max_length')} 个字符",
        "string_too_short": "不能为空" if ctx.get("min_length") == 1 else f"长度不能少于 {ctx.get('min_length')} 个字符",
        "string_pattern_mismatch": "格式不正确",
        "too_long": f"最多 {ctx.get('max_length')} 项",
        "string_type": "应为文本",
        "literal_error": f"取值应为 {ctx.get('expected')}",
        "less_than_equal": f"不能大于 {ctx.get('le')}",
        "less_than": f"必须小于 {ctx.get('lt')}",
        "greater_than_equal": f"不能小于 {ctx.get('ge')}",
        "greater_than": f"必须大于 {ctx.get('gt')}",
        "int_parsing": "应为整数",
        "int_type": "应为整数",
        "decimal_parsing": "应为有效数字",
        "decimal_type": "应为有效数字",
        "float_parsing": "应为有效数字",
        "finite_number": "应为有限数字",
        "bool_parsing": "应为布尔值",
        "date_from_datetime_parsing": "日期格式应为 2026-01-31",
        "date_parsing": "日期格式应为 2026-01-31",
        "datetime_from_date_parsing": "时间格式不正确",
        "datetime_parsing": "时间格式不正确",
        "list_type": "应为列表",
        "dict_type": "应为对象",
        "json_invalid": "请求体不是有效的 JSON",
    }
    return table.get(kind) or err.get("msg", "")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    if errors:
        first = errors[0]
        loc = ".".join(str(x) for x in first.get("loc", []) if x not in ("body", "query", "path"))
        message = f"参数错误：{loc} {_validation_msg_zh(first)}".rstrip()
    else:
        message = "参数错误"
    return JSONResponse(
        status_code=422,
        content={"code": 422, "message": message, "error": "validation_error", "data": None},
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    # 栈进日志（带 request_id），响应里只回 id——不把内部细节暴露给调用方
    request_id = get_request_id()
    logger.exception(
        "未捕获异常 %s %s",
        request.method,
        request.url.path,
        extra={"fields": {"method": request.method, "path": request.url.path}},
    )
    return JSONResponse(
        status_code=500,
        content={"code": 500, "message": "服务器内部错误", "request_id": request_id, "data": None},
    )
