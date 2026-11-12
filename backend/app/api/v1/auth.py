import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from jose.exceptions import ExpiredSignatureError
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.database import get_db
from ...core.errors import (
    ACCOUNT_DISABLED,
    ACCOUNT_LOCKED,
    ACCOUNT_UNAVAILABLE,
    AppError,
    BAD_CREDENTIALS,
    OLD_PASSWORD_WRONG,
    PASSWORD_UNCHANGED,
    TOKEN_EXPIRED,
    TOKEN_INVALID,
)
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
from ...services import locks
from ...utils.timez import now

router = APIRouter(prefix="/auth", tags=["认证"])

# 用户名不存在时也跑一次 bcrypt：以前直接返回，响应快一个数量级，看耗时就能枚举用户名（B-09）
_DUMMY_HASH = hash_password(secrets.token_hex(16))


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
    # 行锁：多个请求并发猜同一账号时，失败计数 +1 不能各算各的（丢更新会放宽 5 次上限，B-09）
    user = db.query(SysUser).filter(SysUser.username == body.username.strip()).with_for_update().first()
    current = now()

    # 账号锁定优先于密码校验，避免锁定期间还能靠密码正确性做探测
    if user is not None and user.locked_until and user.locked_until > current:
        # 15:00 显示 15 分钟：ceil 到分钟，不再出现「锁 15 分钟却提示 16」
        left_seconds = int((user.locked_until - current).total_seconds())
        left = max(1, (left_seconds + 59) // 60)
        raise AppError(429, f"登录失败次数过多，请 {left} 分钟后再试", ACCOUNT_LOCKED)

    password_ok = verify_password(body.password, user.password_hash if user is not None else _DUMMY_HASH)
    if user is None or not password_ok:
        if user is not None:
            user.failed_attempts = (user.failed_attempts or 0) + 1
            if user.failed_attempts >= settings.LOGIN_MAX_ATTEMPTS:
                user.locked_until = current + timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
                user.failed_attempts = 0
                log_op(db, user.id, "认证", "登录锁定", {"minutes": settings.LOGIN_LOCK_MINUTES}, ip=ip)
            db.commit()
        raise AppError(400, "用户名或密码错误", BAD_CREDENTIALS)

    if user.status != 1:
        raise AppError(403, "账号已停用，请联系管理员", ACCOUNT_DISABLED)

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = current
    log_op(db, user.id, "认证", "登录", ip=ip)
    access_token = create_access_token(user)
    refresh_token = create_refresh_token(user)
    db.commit()
    return ok(
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "user": _user_info(user),
        }
    )


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)):
    """静默续期。每次同时轮换 refresh token，缩短被冒用窗口。

    旧 refresh token 在过期前仍然可用（无服务端吊销清单，单人小系统不值得多一张表），
    但一旦改密/登出递增了 token_version，新旧令牌会一起失效。
    """
    try:
        payload = decode_token(body.refresh_token)
    except ExpiredSignatureError:
        raise AppError(401, "登录已过期，请重新登录", TOKEN_EXPIRED)
    except Exception:
        raise AppError(401, "刷新令牌无效，请重新登录", TOKEN_INVALID)
    if payload.get("type") != "refresh":
        raise AppError(401, "刷新令牌无效，请重新登录", TOKEN_INVALID)
    user = locks.lock_user(db, int(payload["sub"]))
    if user is None or user.status != 1:
        raise AppError(401, "账号不可用", ACCOUNT_UNAVAILABLE)
    if payload.get("ver") != user.token_version:
        # 改密/重置/登出后，旧 refresh token 一起作废
        raise AppError(401, "登录已失效，请重新登录", TOKEN_INVALID)
    return ok(
        {
            "access_token": create_access_token(user),
            "refresh_token": create_refresh_token(user),
            "user": _user_info(user),
        }
    )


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
    authenticated_version = user.token_version
    user = locks.lock_user(db, user.id)
    if user is None or user.status != 1:
        raise AppError(401, "账号不可用", ACCOUNT_UNAVAILABLE)
    if user.token_version != authenticated_version:
        raise AppError(401, "登录已过期，请重新登录", TOKEN_EXPIRED)
    if not verify_password(body.old_password, user.password_hash):
        raise AppError(400, "原密码不正确", OLD_PASSWORD_WRONG)
    if body.new_password == body.old_password:
        raise AppError(400, "新密码不能与原密码相同", PASSWORD_UNCHANGED)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = 0
    # 递增版本吊销所有旧令牌（包括其他设备），再给当前会话发一对新令牌，
    # 改密后不必重新登录，别的会话则全部踢掉
    user.token_version += 1
    log_op(db, user.id, "系统", "修改密码", ip=client_ip(request))
    access_token = create_access_token(user)
    refresh_token = create_refresh_token(user)
    db.commit()
    return ok(
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
        }
    )


@router.post("/logout")
def logout(request: Request, user: SysUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """登出即吊销：递增令牌版本，这个账号签发的所有令牌（含其他设备）全部失效。

    单人小系统没有「只踢当前设备」的需求，服务端也无会话表可精确吊销；
    换来的确定性是：登出之后，任何拿到旧令牌的人（包括自己这台设备上的）都进不来。
    前端拿不到响应也无妨——本地照常清空登录态。
    """
    authenticated_version = user.token_version
    user = locks.lock_user(db, user.id)
    if user is None or user.status != 1:
        raise AppError(401, "账号不可用", ACCOUNT_UNAVAILABLE)
    if user.token_version != authenticated_version:
        raise AppError(401, "登录已过期，请重新登录", TOKEN_EXPIRED)
    user.token_version += 1
    log_op(db, user.id, "认证", "登出", ip=client_ip(request))
    db.commit()
    return ok()
