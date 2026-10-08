from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose.exceptions import ExpiredSignatureError
from sqlalchemy.orm import Session

from ..domain import clock as clock_module
from ..domain.clock import Clock
from .database import get_db
from .errors import (
    ACCOUNT_UNAVAILABLE,
    ADMIN_REQUIRED,
    NOT_AUTHENTICATED,
    PASSWORD_CHANGE_REQUIRED,
    TOKEN_EXPIRED,
    TOKEN_INVALID,
    AppError,
)
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

# 强制改密期间仍然放行的路径（否则用户无法完成改密，直接把自己锁在门外）；
# 登出也放行——被闸住的人有权退出登录，而不是被弹窗困在系统里
PASSWORD_GATE_ALLOW = ("/api/v1/auth/me", "/api/v1/auth/password", "/api/v1/auth/refresh", "/api/v1/auth/logout")


def resolve_user(raw_token: str | None, db: Session, enforce_password_gate: bool = True):
    """把访问令牌解成用户。

    只有这一处实现，get_current_user 与文件下载都走它——文件下载曾经自己抄了一份
    解析逻辑，抄漏了强制改密闸门，于是初始密码没改掉时别的接口全 403、唯独合同扫描件
    （含身份证）能下载。
    """
    if not raw_token:
        raise AppError(401, "未登录", NOT_AUTHENTICATED)
    try:
        payload = decode_token(raw_token)
    except ExpiredSignatureError:
        # 过期与伪造分开：过期值得用 refresh token 静默续期，伪造不值得
        raise AppError(401, "登录已过期，请重新登录", TOKEN_EXPIRED)
    except Exception:
        # 签名错误/垃圾串：不给前端续期的机会（refresh 也过不了），排障时也能区分
        raise AppError(401, "无效令牌，请重新登录", TOKEN_INVALID)
    if payload.get("type") != "access":
        raise AppError(401, "无效令牌", TOKEN_INVALID)

    from ..models.models import SysUser

    user = db.get(SysUser, int(payload["sub"]))
    if user is None or user.status != 1:
        # 账号停用时续期也没用，前端据此直接回登录页
        raise AppError(401, "账号不可用", ACCOUNT_UNAVAILABLE)
    if payload.get("ver") != user.token_version:
        # 版本对不上 = 改密/重置/停用/登出之后签发的旧令牌，直接当过期处理，
        # 前端会走静默续期；refresh 令牌的版本同样对不上，最终回到登录页
        raise AppError(401, "登录已过期，请重新登录", TOKEN_EXPIRED)
    if enforce_password_gate and user.must_change_password:
        raise AppError(403, "首次登录请先修改初始密码", PASSWORD_CHANGE_REQUIRED)
    return user


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
):
    return resolve_user(
        credentials.credentials if credentials else None,
        db,
        enforce_password_gate=request.url.path not in PASSWORD_GATE_ALLOW,
    )


def require_admin(user=Depends(get_current_user)):
    if user.role != "admin":
        raise AppError(403, "需要管理员权限", ADMIN_REQUIRED)
    return user


def get_clock() -> Clock:
    """时钟 interface。生产走系统时钟；测试用 dependency_overrides 或 clock.use() 换掉。"""
    return clock_module.current()


def sync_state(db: Session = Depends(get_db), clock: Clock = Depends(get_clock), _user=Depends(get_current_user)):
    """路由级依赖：进入业务接口前推进一次合同状态（内部按天收敛，不会每次都写库）。

    依赖 get_current_user：路由器级依赖排在端点依赖之前执行，不挂鉴权的话未登录请求
    也会先写库、抢合同写入锁，再拿到 401（B-08）。同一请求里 get_current_user 只算一次。
    """
    from ..services.lease_lifecycle import sync_lease_status

    sync_lease_status(db, clock=clock)
