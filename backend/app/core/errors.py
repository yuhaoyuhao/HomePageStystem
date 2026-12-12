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
USER_HAS_RECORDS = "user_has_records"

# ---- 系统参数 ----
CONFIG_KEY_UNKNOWN = "config_key_unknown"
CONFIG_VALUE_INVALID = "config_value_invalid"

# ---- 资金流水（收款/退款，规则在 services/payment_service.py）----
BILL_NOT_FOUND = "bill_not_found"
BILL_ALREADY_VOIDED = "bill_already_voided"
BILL_SETTLED = "bill_settled"
PAYMENT_USE_REFUND = "payment_use_refund"
NOT_A_REFUND_BILL = "not_a_refund_bill"
PAY_AMOUNT_INVALID = "pay_amount_invalid"
PAY_OVER_REMAINING = "pay_over_remaining"
IDEMPOTENCY_KEY_CONFLICT = "idempotency_key_conflict"
# 客户端幂等键以系统保留前缀（dep-offset / ovp-offset）开头（U-22）
IDEMPOTENCY_KEY_RESERVED = "idempotency_key_reserved"
# 收退款时间早于合同起租日或晚于当前业务时间（E2）
PAID_AT_INVALID = "paid_at_invalid"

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
REFUND_SOURCE_UNVERIFIED = "refund_source_unverified"
HANDLER_NOT_FOUND = "handler_not_found"

# ---- 院落与房间 ----
COURTYARD_HAS_ROOMS = "courtyard_has_rooms"
# 平面布局不合法（格子不连成矩形、房间不属于本院落等），文案见 domain/floor_plan
COURTYARD_LAYOUT_INVALID = "courtyard_layout_invalid"
DUPLICATE_ROOM_NO = "duplicate_room_no"
ROOM_HAS_LEASES = "room_has_leases"
# 房间有抄表/报修/账单等关联记录（无合同也可能有）：删除护栏拒绝（ADR-0006）
ROOM_HAS_RECORDS = "room_has_records"
ROOM_OCCUPIED = "room_occupied"
ROOM_NOT_RENTABLE = "room_not_rentable"

# ---- 租客与合同 ----
TENANT_DUPLICATE_ID_CARD = "tenant_duplicate_id_card"
TENANT_HAS_LEASES = "tenant_has_leases"
TENANT_BLACKLISTED = "tenant_blacklisted"
TENANT_REQUIRED = "tenant_required"
REVEAL_ADMIN_ONLY = "reveal_admin_only"
TENANT_REMARK_TOO_LONG = "tenant_remark_too_long"
LEASE_DATE_INVALID = "lease_date_invalid"
LEASE_OVERLAP = "lease_overlap"
TENANT_LEASE_OVERLAP = "tenant_lease_overlap"
LEASE_NOT_PENDING = "lease_not_pending"
LEASE_HAS_SUCCESSOR = "lease_has_successor"
LEASE_PENDING_NO_RENEW = "lease_pending_no_renew"
RENEW_DUPLICATE = "renew_duplicate"
LEASE_TERMINATED_NO_RENEW = "lease_terminated_no_renew"
RENEW_DATE_INVALID = "renew_date_invalid"
LEASE_NOT_CHECKOUTABLE = "lease_not_checkoutable"
CHECKOUT_DATE_INVALID = "checkout_date_invalid"
CHECKOUT_READING_BELOW_LAST = "checkout_reading_below_last"
# 退租终读大于链上后一条已录读数（含本合同本月、日期在退租日之后的那条）：电表不会倒转
CHECKOUT_READING_ABOVE_NEXT = "checkout_reading_above_next"
# 补办退租要保留本合同本月退租日之后的读数（改记空置期），但该月已有一条空置期读数，放不下
CHECKOUT_READING_CONFLICT = "checkout_reading_conflict"

# ---- 账单与抄表 ----
AMOUNT_INVALID = "amount_invalid"
BILL_ONLY_UNPAID_EDITABLE = "bill_only_unpaid_editable"
# 改额：新应收低于已收（D2）；押金退还单改高超过结算应退额（D4）
BILL_AMOUNT_BELOW_RECEIVED = "bill_amount_below_received"
REFUND_RAISE_EXCEEDS_SETTLEMENT = "refund_raise_exceeds_settlement"
# 押金退还单不能作废（决定 B）：扣下押金要走改额（改到 0 即全部扣下），作废会让押金滞留在手、不转收入
REFUND_BILL_VOID_FORBIDDEN = "refund_bill_void_forbidden"
METER_READING_BELOW_LAST = "meter_reading_below_last"
METER_READING_LOCKED = "meter_reading_locked"
METER_READING_DUPLICATE = "meter_reading_duplicate"
METER_BATCH_CONFLICT = "meter_batch_conflict"
# 改/补历史读数会改动下一条读数的「上次读数」：本次读数不能超过下一条
METER_READING_ABOVE_NEXT = "meter_reading_above_next"
# 下一条读数所在月的承载账单已结清，它的用量不能再被牵动
METER_READING_NEXT_LOCKED = "meter_reading_next_locked"
# 改读数后承载账单的应收会低于已收：拒绝，而不是把多缴藏成正的 discount
METER_READING_BELOW_RECEIVED = "meter_reading_below_received"
# 指定的归属合同不属于该房间，或读数日期不在该合同占用期内
METER_READING_LEASE_MISMATCH = "meter_reading_lease_mismatch"
# 读数归属的合同已退租且开出了押金退还单：改终读会改欠缴、退款额却不跟着变
METER_READING_REFUND_ISSUED = "meter_reading_refund_issued"
# 水费已改为按人计（ADR-0010）：不再新录水表读数，历史水表读数仍可修改
WATER_READING_RETIRED = "water_reading_retired"
# 签约填了入住电表读数，但这间房的读数链上已有电表读数：入住读数沿用链上最新一条，无需再填
INITIAL_READING_NOT_NEEDED = "initial_reading_not_needed"

# ---- 水费按人计（services/water_fee.py）----
WATER_CHARGE_NOT_FOUND = "water_charge_not_found"
# 人数与金额二选一：都不填或都填
WATER_CHARGE_INPUT_INVALID = "water_charge_input_invalid"
# 账期不在合同的占用期内（未起租 / 已退租之后 / 取消的合同）
WATER_CHARGE_PERIOD_INVALID = "water_charge_period_invalid"
# 承载账单已结清（或删除时已有收款）：水费锁定
WATER_CHARGE_LOCKED = "water_charge_locked"
# 改水费后承载账单应收低于已收：拒绝，不吞多缴
WATER_CHARGE_BELOW_RECEIVED = "water_charge_below_received"
# 水费归属合同已退租且开出了押金退还单
WATER_CHARGE_REFUND_ISSUED = "water_charge_refund_issued"
# 批量录水费里同一合同出现多次（后一条忽略）
WATER_CHARGE_BATCH_DUPLICATE = "water_charge_batch_duplicate"

# ---- 合同编辑 ----
LEASE_TERMINATED_NO_EDIT = "lease_terminated_no_edit"

# ---- 产品简化与入参范围（修复轮 F3）----
# D1：平房只有月付，签约 / 续约 / 导入的付款周期只接受月付
LEASE_CYCLE_UNSUPPORTED = "lease_cycle_unsupported"
# D8：不再有固定费用（网费等），入参里出现固定费用即拒绝
LEASE_FIXED_FEE_UNSUPPORTED = "lease_fixed_fee_unsupported"
# 日期超出业务合理范围（domain/limits.DATE_MIN ~ DATE_MAX）
DATE_OUT_OF_RANGE = "date_out_of_range"
# 账单 / 读数金额超过 DECIMAL(10,2) 上限（domain/limits.MONEY_MAX）
AMOUNT_OVER_LIMIT = "amount_over_limit"
# 出账 / 合同状态推进互斥锁等待超时（另一个出账正在进行）
BILL_GENERATE_BUSY = "bill_generate_busy"
# 签约 / 续约 / 取消 / 退租 / 合同导入等合同写入口等合同写入锁超时（G2，BUG-NEW-01）
LEASE_WRITE_BUSY = "lease_write_busy"

# ---- 报修工单 ----
REPAIR_ALREADY_CLOSED = "repair_already_closed"
REPAIR_NO_ACTIVE_LEASE = "repair_no_active_lease"
REPAIR_HAS_BILL = "repair_has_bill"
# 工单关联的租客账单已有收款：改承担方/费用/取消会让账单与工单脱节，须先退款
REPAIR_BILL_HAS_PAYMENTS = "repair_bill_has_payments"

# ---- 收据 ----
RECEIPT_VOIDED_BILL = "receipt_voided_bill"
RECEIPT_CODE_FAILED = "receipt_code_failed"
RECEIPT_REISSUE_REQUIRED = "receipt_reissue_required"
RECEIPT_PAYMENT_REVERSED = "receipt_payment_reversed"

# ---- 文件 ----
FILE_NOT_FOUND = "file_not_found"
FILE_LINK_EXPIRED = "file_link_expired"
UPLOAD_INVALID_TYPE = "upload_invalid_type"
UPLOAD_TOO_LARGE = "upload_too_large"
# 文件内容与扩展名对不上（改了扩展名的任意文件，B-21）
UPLOAD_CONTENT_MISMATCH = "upload_content_mismatch"

# ---- 导入与证件号 ----
# 导入文件本身的问题（打不开 / 缺 sheet / 超体积超行数），区别于单行数据错误（B-12）
IMPORT_FILE_INVALID = "import_file_invalid"
# 证件号密文解不开：几乎总是 AES_KEY 被更换过
ID_CARD_DECRYPT_FAILED = "id_card_decrypt_failed"


class AppError(HTTPException):
    def __init__(self, status_code: int, message: str, error: str | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.error = error
