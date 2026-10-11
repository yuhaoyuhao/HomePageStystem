"""依赖安全策略的无数据库回归。"""

import pytest
from jose import jwt
from jose.exceptions import JWTError
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core import security


def test_jwt_algorithm_is_hs256_only():
    """CVE-2026-85394 的 DER 公钥混淆路径需要混用非对称算法；配置层不得放开它。"""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JWT_ALGORITHM="RS256")


def test_decode_token_rejects_other_signature_algorithms():
    payload = {"type": "access", "sub": "1"}
    hs256 = jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")
    assert security.decode_token(hs256) == payload
    for algorithm in ("HS384", "HS512"):
        token = jwt.encode(payload, settings.JWT_SECRET, algorithm=algorithm)
        with pytest.raises(JWTError):
            security.decode_token(token)
