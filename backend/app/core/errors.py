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
IDEMPOTENCY_KEY_CONFLICT = "idempotency_key_conflict"

# ---- 账单作废 ----
BILL_VOID_HAS_PAYMENTS = "bill_void_has_payments"

# ---- 认证补充 ----
ACCOUNT_LOCKED = "account_locked"

# ---- 实体不存在（按域给码，前端能精确分支）----
COURTYARD_NOT_FOUND = "courtyard_not_found"
ROOM_NOT_FOUND = "room_not_found"
TENANT_NOT_FOUND = "tenant_not_found"
LEASE_NOT_FOUND = "lease_not_found"
REPAIR_NOT_FOUND = "repair_not_found"
METER_READING_NOT_FOUND = "meter_reading_not_found"
RECEIPT_NOT_FOUND = "receipt_not_found"
PAYMENT_NOT_FOUND = "payment_not_found"
HANDLER_NOT_FOUND = "handler_not_found"

# ---- 院落与房间 ----
COURTYARD_HAS_ROOMS = "courtyard_has_rooms"
DUPLICATE_ROOM_NO = "duplicate_room_no"
ROOM_HAS_LEASES = "room_has_leases"
ROOM_OCCUPIED = "room_occupied"
ROOM_NOT_RENTABLE = "room_not_rentable"

# ---- 租客与合同 ----
TENANT_DUPLICATE_ID_CARD = "tenant_duplicate_id_card"
TENANT_HAS_LEASES = "tenant_has_leases"
TENANT_BLACKLISTED = "tenant_blacklisted"
TENANT_REQUIRED = "tenant_required"
REVEAL_ADMIN_ONLY = "reveal_admin_only"
LEASE_DATE_INVALID = "lease_date_invalid"
LEASE_OVERLAP = "lease_overlap"
TENANT_LEASE_OVERLAP = "tenant_lease_overlap"
LEASE_NOT_PENDING = "lease_not_pending"
RENEW_DUPLICATE = "renew_duplicate"
LEASE_TERMINATED_NO_RENEW = "lease_terminated_no_renew"
RENEW_DATE_INVALID = "renew_date_invalid"
LEASE_NOT_CHECKOUTABLE = "lease_not_checkoutable"
CHECKOUT_DATE_INVALID = "checkout_date_invalid"
CHECKOUT_READING_BELOW_LAST = "checkout_reading_below_last"

# ---- 账单与抄表 ----
AMOUNT_INVALID = "amount_invalid"
BILL_ONLY_UNPAID_EDITABLE = "bill_only_unpaid_editable"
METER_READING_BELOW_LAST = "meter_reading_below_last"
METER_READING_LOCKED = "meter_reading_locked"
METER_READING_DUPLICATE = "meter_reading_duplicate"
METER_BATCH_CONFLICT = "meter_batch_conflict"

# ---- 报修工单 ----
REPAIR_ALREADY_CLOSED = "repair_already_closed"
REPAIR_NO_ACTIVE_LEASE = "repair_no_active_lease"
REPAIR_HAS_BILL = "repair_has_bill"

# ---- 收据 ----
RECEIPT_VOIDED_BILL = "receipt_voided_bill"
RECEIPT_CODE_FAILED = "receipt_code_failed"

# ---- 文件 ----
FILE_NOT_FOUND = "file_not_found"
FILE_LINK_EXPIRED = "file_link_expired"
UPLOAD_INVALID_TYPE = "upload_invalid_type"
UPLOAD_TOO_LARGE = "upload_too_large"


class AppError(HTTPException):
    def __init__(self, status_code: int, message: str, error: str | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.error = error
