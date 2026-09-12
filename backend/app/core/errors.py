"""带机器可读标识的业务异常。

前端有几处需要按错误**种类**分支处理，而不只是把 message 弹出来：
强制改密要弹专门的弹窗、令牌过期要静默续期、账号停用则不该反复重试。
以前前端靠匹配中文文案（`message.includes('初始密码')`）来区分——改一句后端提示文案，
弹窗就静默失效了，而且没有任何测试覆盖这条路径。

现在响应里多一个 `error` 字段，前端认它；message 只负责给人看。
"""
from fastapi import HTTPException

# ---- 认证与会话 ----
# 前端会分支处理的错误码
PASSWORD_CHANGE_REQUIRED = "password_change_required"
TOKEN_EXPIRED = "token_expired"
TOKEN_INVALID = "token_invalid"
ACCOUNT_UNAVAILABLE = "account_unavailable"
NOT_AUTHENTICATED = "not_authenticated"
BAD_CREDENTIALS = "bad_credentials"
ACCOUNT_DISABLED = "account_disabled"
ADMIN_REQUIRED = "admin_required"
OLD_PASSWORD_WRONG = "old_password_wrong"
PASSWORD_UNCHANGED = "password_unchanged"

# ---- 用户管理 ----
USER_EXISTS = "user_exists"
USER_NOT_FOUND = "user_not_found"
LAST_ADMIN = "last_admin"
SELF_MANAGE_FORBIDDEN = "self_manage_forbidden"
SELF_DELETION_FORBIDDEN = "self_deletion_forbidden"

# ---- 系统参数 ----
CONFIG_KEY_UNKNOWN = "config_key_unknown"

# ---- 资金流水（收款/退款，规则在 services/payment_service.py）----
BILL_NOT_FOUND = "bill_not_found"
BILL_ALREADY_VOIDED = "bill_already_voided"
BILL_SETTLED = "bill_settled"
PAYMENT_USE_REFUND = "payment_use_refund"
NOT_A_REFUND_BILL = "not_a_refund_bill"
PAY_AMOUNT_INVALID = "pay_amount_invalid"
PAY_OVER_REMAINING = "pay_over_remaining"

# ---- 文件 ----
FILE_NOT_FOUND = "file_not_found"
FILE_LINK_EXPIRED = "file_link_expired"
UPLOAD_INVALID_TYPE = "upload_invalid_type"
UPLOAD_TOO_LARGE = "upload_too_large"


class AppError(HTTPException):
    def __init__(self, status_code: int, message: str, error: str | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.error = error
