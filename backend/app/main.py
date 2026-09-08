import traceback
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api.router import api_router
from .core.config import check_secrets, settings
from .core.init_db import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_secrets()
    init_db()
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
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# 上传目录不再作为静态目录挂载：合同扫描件含身份证，一律走 /api/v1/uploads 的鉴权下载接口。

app.include_router(api_router, prefix="/api/v1")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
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
        return JSONResponse(
            status_code=503,
            content={"code": 503, "message": "database unavailable", "data": {"status": "degraded", "db": "down"}},
        )
    finally:
        db.close()


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # error 是给前端分支用的机器码（见 core/errors.py）；message 只给人看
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
    # 路由级 404/405 等由 Starlette 抛出，统一成与业务一致的 {code, message, data} 形态
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": str(exc.detail), "data": None},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    if errors:
        first = errors[0]
        loc = ".".join(str(x) for x in first.get("loc", []) if x not in ("body",))
        message = f"参数错误：{loc} {first.get('msg', '')}"
    else:
        message = "参数错误"
    return JSONResponse(status_code=422, content={"code": 422, "message": message, "data": None})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    traceback.print_exc()
    return JSONResponse(status_code=500, content={"code": 500, "message": "服务器内部错误", "data": None})
