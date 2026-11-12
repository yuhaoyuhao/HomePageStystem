from datetime import datetime, timedelta, timezone
import hashlib
import hmac

import bcrypt
from jose import jwt

from .config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def _create_token(subject: int, token_type: str, expires_delta: timedelta, extra: dict | None = None) -> str:
    payload = {
        "sub": str(subject),
        "type": token_type,
        "exp": datetime.now(timezone.utc) + expires_delta,
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_access_token(user) -> str:
    # ver 是令牌版本号：改密/重置/停用/登出都会递增 user.token_version，
    # 校验时对不上即失效——没有它，重置密码后旧令牌还能用满整个有效期
    return _create_token(
        user.id,
        "access",
        timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        {"role": user.role, "name": user.real_name, "ver": user.token_version},
    )


def create_refresh_token(user) -> str:
    return _create_token(user.id, "refresh", timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS), {"ver": user.token_version})


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])


def _file_sig(path: str, exp: int) -> str:
    message = f"{path}|{exp}".encode("utf-8")
    return hmac.new(settings.JWT_SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def sign_download_path(path: str, ttl_seconds: int) -> tuple[str, int]:
    """给受控下载路径签一个短期直链，返回 (sig, exp)。

    <img>/<a> 标签带不了 Authorization 头，以前只能把长效 access token 拼进 URL，
    会落进 nginx 日志与浏览器历史；现在改用与 JWT_SECRET 绑定的 HMAC 短期签名。
    """
    exp = int((datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).timestamp())
    return _file_sig(path, exp), exp


def verify_download_path(path: str, sig: str, exp: int) -> bool:
    if int(exp) < int(datetime.now(timezone.utc).timestamp()):
        return False
    return hmac.compare_digest(_file_sig(path, int(exp)), sig)
