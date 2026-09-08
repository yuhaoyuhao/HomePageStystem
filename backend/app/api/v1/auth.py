from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.database import get_db
from ...core.errors import AppError
from ...core.deps import get_current_user
from ...core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from ...models.models import SysUser
from ...schemas.schemas import ChangePasswordIn, LoginIn, RefreshIn
from ...core.response import ok
from ...services.audit import client_ip, log_op
from ...utils.timez import now

router = APIRouter(prefix="/auth", tags=["认证"])


def _user_info(user: SysUser) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "real_name": user.real_name,
        "phone": user.phone,
        "role": user.role,
        "must_change_password": bool(user.must_change_password),
    }


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    user = db.query(SysUser).filter(SysUser.username == body.username.strip()).first()
    current = now()

    # 账号锁定优先于密码校验，避免锁定期间还能靠密码正确性做探测
    if user is not None and user.locked_until and user.locked_until > current:
        left = int((user.locked_until - current).total_seconds() // 60) + 1
        raise AppError(429, f"登录失败次数过多，请 {left} 分钟后再试", "account_locked")

    if user is None or not verify_password(body.password, user.password_hash):
        if user is not None:
            user.failed_attempts = (user.failed_attempts or 0) + 1
            if user.failed_attempts >= settings.LOGIN_MAX_ATTEMPTS:
                user.locked_until = current + timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
                user.failed_attempts = 0
                log_op(db, user.id, "认证", "登录锁定", {"minutes": settings.LOGIN_LOCK_MINUTES}, ip=ip)
            db.commit()
        raise HTTPException(status_code=400, detail="用户名或密码错误")

    if user.status != 1:
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = current
    log_op(db, user.id, "认证", "登录", ip=ip)
    db.commit()
    return ok(
        {
            "access_token": create_access_token(user),
            "refresh_token": create_refresh_token(user),
            "user": _user_info(user),
        }
    )


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    try:
        payload = decode_token(body.refresh_token)
    except Exception:
        raise HTTPException(status_code=401, detail="刷新令牌无效，请重新登录")
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="刷新令牌无效，请重新登录")
    user = db.get(SysUser, int(payload["sub"]))
    if user is None or user.status != 1:
        raise HTTPException(status_code=401, detail="账号不可用")
    return ok({"access_token": create_access_token(user), "user": _user_info(user)})


@router.get("/me")
def me(user: SysUser = Depends(get_current_user)):
    return ok(_user_info(user))


@router.put("/password")
def change_password(
    body: ChangePasswordIn,
    request: Request,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    if body.new_password == body.old_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = 0
    log_op(db, user.id, "系统", "修改密码", ip=client_ip(request))
    db.commit()
    return ok()
