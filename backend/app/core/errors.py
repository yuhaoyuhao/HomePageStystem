"""带机器可读标识的业务异常。

前端有几处需要按错误**种类**分支处理，而不只是把 message 弹出来：
强制改密要弹专门的弹窗、令牌过期要静默续期、账号停用则不该反复重试。
以前前端靠匹配中文文案（`message.includes('初始密码')`）来区分——改一句后端提示文案，
弹窗就静默失效了，而且没有任何测试覆盖这条路径。

现在响应里多一个 `error` 字段，前端认它；message 只负责给人看。
"""
from fastapi import HTTPException

# 前端会分支处理的错误码
PASSWORD_CHANGE_REQUIRED = "password_change_required"
TOKEN_EXPIRED = "token_expired"
TOKEN_INVALID = "token_invalid"
ACCOUNT_UNAVAILABLE = "account_unavailable"
NOT_AUTHENTICATED = "not_authenticated"


class AppError(HTTPException):
    def __init__(self, status_code: int, message: str, error: str | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.error = error
