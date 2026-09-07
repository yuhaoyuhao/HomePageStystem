from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..domain import clock as clock_module
from ..domain.clock import Clock
from .database import get_db
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

# 强制改密期间仍然放行的路径（否则用户无法完成改密，直接把自己锁在门外）
PASSWORD_GATE_ALLOW = ("/api/v1/auth/me", "/api/v1/auth/password", "/api/v1/auth/refresh")


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
):
    if credentials is None:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        payload = decode_token(credentials.credentials)
    except Exception:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="无效令牌")
    from ..models.models import SysUser

    user = db.get(SysUser, int(payload["sub"]))
    if user is None or user.status != 1:
        raise HTTPException(status_code=401, detail="账号不可用")
    if user.must_change_password and request.url.path not in PASSWORD_GATE_ALLOW:
        raise HTTPException(status_code=403, detail="首次登录请先修改初始密码")
    return user


def require_admin(user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def get_clock() -> Clock:
    """时钟 interface。生产走系统时钟；测试用 dependency_overrides 或 clock.use() 换掉。"""
    return clock_module.current()


def sync_state(db: Session = Depends(get_db), clock: Clock = Depends(get_clock)):
    """路由级依赖：进入业务接口前推进一次合同状态（内部按天收敛，不会每次都写库）。"""
    from ..services.common import sync_lease_status

    sync_lease_status(db, clock=clock)
