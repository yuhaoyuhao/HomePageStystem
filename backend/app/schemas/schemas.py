"""请求入参模型（响应统一由接口组装 dict，保持灵活）。"""
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Optional, Union

from pydantic import AfterValidator, BaseModel, Field, StrictInt, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

from ..domain import bill_kind, enums, limits, periods
from ..domain.charges import positive_q2, q2


def req_text(max_len: int):
    """必填文本：去首尾空白后不能为空，长度不超过列宽（超长落库是 DataError 1406 → 500）。"""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_len)]


def opt_text(max_len: int):
    """选填文本：只限长度，上限取 models.py 里对应列的 String(N)。"""
    return Annotated[str, StringConstraints(max_length=max_len)]


def _check_password_bytes(value: str) -> str:
    """bcrypt 只取前 72 字节：64 个字符的全中文密码有 192 字节，后面的部分静默不参与校验（B-09）。"""
    if len(value.encode("utf-8")) > 72:
        raise PydanticCustomError("password_too_long", "密码不能超过 72 字节（约 24 个汉字或 72 个英文字符）")
    return value


# 附件 / 图片：只认本系统上传接口生成的路径，最多 FILES_MAX 个（B-10）
UploadUrl = Annotated[str, StringConstraints(pattern=limits.UPLOAD_URL_PATTERN)]
UploadList = Annotated[list[UploadUrl], Field(max_length=limits.FILES_MAX)]

# 新设的密码：8–64 个字符，且不超过 bcrypt 的 72 字节
NewPassword = Annotated[str, Field(min_length=8, max_length=64), AfterValidator(_check_password_bytes)]


def _check_biz_date(value: date) -> date:
    """日期必须落在业务合理范围（limits.DATE_MIN ~ DATE_MAX），否则 422。

    起租日 0001-01-01 / 结束日 9999-12-31 曾在下游 ±1 天时溢出成 500（U-12 / U-24）。
    """
    if not limits.date_in_range(value):
        raise PydanticCustomError("date_out_of_range", "日期应在 {range} 之间", {"range": limits.DATE_RANGE_TEXT})
    return value


# 业务日期：合同起止、签约日、读数日期等。其他入参模型（账单应缴日、退租日）也可直接用它
BizDate = Annotated[date, AfterValidator(_check_biz_date)]


def _quantize_reading(value: Decimal) -> Decimal:
    """读数统一两位小数（HALF_UP），与 DECIMAL(12,2) 落库值一致（U-15）。

    以前金额按入参原值算、读数按舍入后落库，3 位小数读数的金额与「落库用量 × 单价」差 1 分，
    下一条读数又以舍入后的值为上次读数，整条链口径不一。先量化再算，三者恒等。
    """
    return q2(value)


# 抄表读数：先由 Field 约束挡掉负数与超列宽，再量化到分
Reading = Annotated[Decimal, Field(ge=0, le=limits.READING_MAX), AfterValidator(_quantize_reading)]


def _positive_cents(value: Decimal) -> Decimal:
    """按分舍入后必须 > 0（口径在 charges.positive_q2，与手工开单 / 改额的 U-18 同一个）。"""
    amount = positive_q2(value)
    if amount is None:
        raise PydanticCustomError("money_not_positive", "必须大于 0（按分舍入后）")
    return amount


# 必须为正的金额（月租等）：先由 Field 挡超列宽（1e999 量化会抛异常），再「先舍入到分再判 > 0」。
# 不用 Field(gt=0)：它判的是未舍入的入参，0.004 过了 > 0、落库 DECIMAL(10,2) 成 0.00（BUG-NEW-02）
PositiveMoney = Annotated[Decimal, Field(le=limits.MONEY_MAX), AfterValidator(_positive_cents)]


def _monthly_only(value: str | None) -> str | None:
    """D1：平房只有月付。允许的周期由 domain/periods.SIGNABLE_CYCLES 一处定义。"""
    if value is not None and value not in periods.SIGNABLE_CYCLES:
        raise PydanticCustomError("cycle_unsupported", "仅支持月付（平房不设季付 / 半年付 / 年付）")
    return value


def _no_fixed_fees(value):
    """D8：不再有固定费用。为兼容旧前端，空列表照收；有任何一项即拒绝。"""
    if value:
        raise PydanticCustomError("fixed_fee_unsupported", "不支持固定费用（网费等请手工开「其他」账单）")
    return value


# ---------- 认证 ----------
class LoginIn(BaseModel):
    username: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: NewPassword


# ---------- 院落 ----------
# 金额字段与 DECIMAL 列宽对齐：金额类 10,2 上限 99,999,999.99、抄表读数 12,2 上限
# 999,999,999,999.99；超限不拦会落到 MySQL 炸 DataError(1264) 500，
# 负数撞迁移 0006 的 CHECK 炸 OperationalError(3819) 同样是 500。
class CourtyardIn(BaseModel):
    name: req_text(100)
    address: req_text(255)
    images: UploadList = []
    water_price: Decimal = Field(default=Decimal("5.00"), ge=0, le=limits.MONEY_MAX)
    electric_price: Decimal = Field(default=Decimal("1.50"), ge=0, le=limits.MONEY_MAX)
    remark: Optional[opt_text(500)] = None


class CourtyardLayoutIn(BaseModel):
    # 格子的取值与矩形约束由 domain/floor_plan.validate 判（要知道院落里有哪些房间）；
    # 这里只挡类型。null / [] = 清掉布局
    layout: Optional[list[list[Union[StrictInt, Literal["yard"], None]]]] = None


# ---------- 房间 ----------
class RoomIn(BaseModel):
    courtyard_id: int
    room_no: req_text(30)
    # area 是 DECIMAL(6,2)（上限 9999.99）：超限不拦会直接 DataError 500
    area: Optional[Decimal] = Field(default=None, ge=0, le=limits.AREA_MAX)
    # rent_price 有 CHECK(>=0)：负数不拦会炸 3819 而不是 422
    rent_price: Decimal = Field(ge=0, le=limits.MONEY_MAX)
    facilities: list[str] = []
    images: UploadList = []
    water_price: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    electric_price: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    remark: Optional[opt_text(500)] = None


class RoomStatusIn(BaseModel):
    status: str = Field(pattern="^(vacant|repairing|disabled)$")


# ---------- 租客 ----------
# 列宽见 models.Tenant；gender 只认 1男 2女（SMALLINT 塞 99999 是 DataError 500）。
# 电话不强制非空：Excel 导入允许无电话档案（存空串），手工建档与之对齐。
class TenantIn(BaseModel):
    name: req_text(50)
    # 0 = 未填：以前默认 1，签约时没留意就一律记成男（C-26）。不用 NULL：列上有默认值 1，
    # ORM 遇到 None 会改用默认值，存进去还是「男」。空值在下面的校验里转成 0
    gender: Optional[Literal[0, 1, 2]] = 0

    @model_validator(mode="after")
    def _gender_unknown(self):
        if self.gender is None:
            self.gender = 0
        return self
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
    # 证件号加密后存 Text，明文长度按 18 位身份证留余量，挡掉超长垃圾输入。
    # 去空白：编辑时填一个空格以前是真值，会把原证件号覆盖成空格、摘要清空（B-13）
    id_card_no: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]] = None
    emergency_contact: Optional[opt_text(100)] = None
    occupation: Optional[opt_text(50)] = None
    source: Optional[opt_text(50)] = None
    remark: Optional[opt_text(500)] = None


class BlacklistIn(BaseModel):
    is_blacklist: bool
    # 单次追加的上限；追加后总长不超过 Tenant.remark 的 500 由路由再校验
    remark: Optional[opt_text(500)] = None
    # 撤销刚才那次拉黑时带上当时追加的原因：只从备注末尾拿掉这一段，别的不动
    retract_remark: Optional[opt_text(500)] = None


# ---------- 合同 ----------
class LeaseCreateIn(BaseModel):
    room_id: int
    # 二选一：选已有租客传 tenant_id，现场新客传 new_tenant（同一事务内创建，失败不留脏数据）
    tenant_id: Optional[int] = None
    new_tenant: Optional[TenantIn] = None
    start_date: BizDate
    end_date: BizDate
    rent_price: PositiveMoney
    deposit: Decimal = Field(default=Decimal("0"), ge=0, le=limits.MONEY_MAX)
    # D1：只接受月付（字段保留是为了兼容旧调用方显式传 "monthly"）
    payment_cycle: Annotated[str, AfterValidator(_monthly_only)] = "monthly"
    payment_day: int = Field(default=1, ge=1, le=28)
    # D8：不再有固定费用。字段保留只为兼容旧前端传 []，非空即 422
    fixed_fees: Annotated[list, AfterValidator(_no_fixed_fees)] = []
    sign_date: Optional[BizDate] = None
    remark: Optional[opt_text(500)] = None  # Lease.remark String(500)
    contract_files: UploadList = []
    # 租客在黑名单时需显式确认
    force: bool = False
    # 电费押金（ADR-0010）：不传 = 系统参数 electric_deposit_default；0 = 不收、不开单
    electric_deposit: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    # 入住人数（大人 / 小孩分开）：水费按人计时抄表页按它预填
    adults: int = Field(default=1, ge=limits.ADULTS_MIN, le=limits.ADULTS_MAX)
    children: int = Field(default=0, ge=limits.CHILDREN_MIN, le=limits.CHILDREN_MAX)
    # 入住电表读数（度）：这间房读数链上的第一条读数，只当基数、不计费，让入住后第一次抄表有「上次读数」。
    # 不传 = 不记；房间读数链上已有读数时传了会被拒（initial_reading_not_needed）。只用于新签
    initial_electric_reading: Optional[Reading] = None


class RenewIn(BaseModel):
    end_date: BizDate
    rent_price: Optional[PositiveMoney] = None
    deposit: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    # D1 / D8：续约出的新合同一律月付、无固定费用（不再沿用原合同的季付或固定费）
    payment_cycle: Annotated[Optional[str], AfterValidator(_monthly_only)] = None
    payment_day: Optional[int] = Field(default=None, ge=1, le=28)
    fixed_fees: Annotated[Optional[list], AfterValidator(_no_fixed_fees)] = None
    remark: Optional[opt_text(500)] = None  # 新合同的 Lease.remark String(500)
    # 不传沿用原合同；电费押金上调就差额开单，下调不自动退（与房屋押金同规则）
    electric_deposit: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    adults: Optional[int] = Field(default=None, ge=limits.ADULTS_MIN, le=limits.ADULTS_MAX)
    children: Optional[int] = Field(default=None, ge=limits.CHILDREN_MIN, le=limits.CHILDREN_MAX)


class LeasePatchIn(BaseModel):
    """合同可直接修改的字段：目前只有入住人数（水费按人计的预填依据），至少给一个。"""

    adults: Optional[int] = Field(default=None, ge=limits.ADULTS_MIN, le=limits.ADULTS_MAX)
    children: Optional[int] = Field(default=None, ge=limits.CHILDREN_MIN, le=limits.CHILDREN_MAX)

    @model_validator(mode="after")
    def _any(self):
        if self.adults is None and self.children is None:
            raise ValueError("请填写大人数或小孩数")
        return self


class CheckoutIn(BaseModel):
    checkout_date: Optional[BizDate] = None
    compensation: Decimal = Field(default=Decimal("0"), ge=0, le=limits.MONEY_MAX)
    # 水费不再抄表（ADR-0010）：退租账期的水费按人数（大人 + 可省略的小孩）或直接填金额，
    # 二选一；都不传 = 本月不另录水费（已录过的仍计入）。原 water_reading 已删除
    water_adults: Optional[int] = Field(default=None, ge=limits.ADULTS_MIN, le=limits.ADULTS_MAX)
    water_children: Optional[int] = Field(default=None, ge=limits.CHILDREN_MIN, le=limits.CHILDREN_MAX)
    water_amount: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    # 与抄表同一读数类型：先量化到两位再参与终读校验与金额计算（U-15）
    electric_reading: Optional[Reading] = None
    # 追加进 Lease.remark（String(500)，前面还有原备注与「退租结算 日期」字样），单次留 200
    remark: Optional[opt_text(200)] = None

    @model_validator(mode="after")
    def _water_one_of(self):
        if self.water_amount is not None and (self.water_adults is not None or self.water_children is not None):
            raise ValueError("水费人数与金额只能填一个")
        if self.water_children is not None and self.water_adults is None:
            raise ValueError("填小孩数时请同时填大人数")
        return self


# ---------- 抄表 ----------
# 账期月份统一校验：既限格式也限真实月份范围（2026-13 之类直接 422）。
# 年份只允许 20xx（limits.PERIOD_MIN ~ PERIOD_MAX）：0000-01 曾过校验后 date(0,1,1) 500（U-13）
PERIOD_PATTERN = limits.PERIOD_PATTERN


class MeterReadingIn(BaseModel):
    room_id: int
    meter_type: str = Field(pattern="^(water|electric)$")
    # reading 是 DECIMAL(12,2)：超上限 DataError 500，这里前置拦成 422；多于两位小数先量化（U-15）
    reading: Reading
    reading_date: Optional[BizDate] = None
    billing_month: Optional[str] = Field(default=None, pattern=PERIOD_PATTERN)
    # 读数归属合同（段）。不传按读数日期自动判；月中换租时抄表页按行传本行合同
    lease_id: Optional[int] = None


class MeterBatchIn(BaseModel):
    period: str = Field(pattern=PERIOD_PATTERN)
    items: list[MeterReadingIn] = Field(max_length=limits.BATCH_MAX)


class MeterUpdateIn(BaseModel):
    reading: Reading


# ---------- 水费（按人计，ADR-0010）----------
class WaterChargeIn(BaseModel):
    """改一条水费：人数与金额二选一。"""

    adults: Optional[int] = Field(default=None, ge=limits.ADULTS_MIN, le=limits.ADULTS_MAX)
    children: Optional[int] = Field(default=None, ge=limits.CHILDREN_MIN, le=limits.CHILDREN_MAX)  # 可省略 = 0
    amount: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)

    @model_validator(mode="after")
    def _one_of(self):
        if (self.adults is None) == (self.amount is None):
            raise ValueError("水费请填写人数或金额（二选一）")
        if self.children is not None and self.adults is None:
            raise ValueError("填小孩数时请同时填大人数")
        return self


class WaterChargeItemIn(BaseModel):
    """批量录水费的一条。范围与「二选一」不在这里挡（挡了会让整批 422）：由
    services/water_fee 逐条校验，失败的条目进 errors，不影响其他条目。"""

    lease_id: int
    adults: Optional[int] = None
    children: Optional[int] = None
    amount: Optional[Decimal] = None


class WaterChargeBatchIn(BaseModel):
    period: str = Field(pattern=PERIOD_PATTERN)
    items: list[WaterChargeItemIn] = Field(max_length=limits.BATCH_MAX)


# ---------- 账单 / 收款 ----------
# 手工登记收/退款可选的支付方式，由 enums.MANUAL_PAY_METHODS 一处定义。
# 「押金抵扣」只由退租结算生成，不在此列。
MANUAL_PAY_METHOD_PATTERN = "^(" + "|".join(enums.MANUAL_PAY_METHODS) + ")$"

class BillGenerateIn(BaseModel):
    period: str = Field(pattern=PERIOD_PATTERN)


class BillCreateIn(BaseModel):
    lease_id: int
    # 允许手工开哪些类型，由 bill_kind 一处定义（rent 由出账流程生成，
    # 手工插一张会挡住自动出账并算错租金基数；deposit 由签约与退租结算流程生成）
    type: str = Field(pattern=bill_kind.MANUAL_PATTERN)
    period: Optional[str] = Field(default=None, pattern=PERIOD_PATTERN)
    # DECIMAL(10,2) 的硬上限；超出会在 MySQL 层炸成 500，这里前置拦截。
    # ge 对齐 CHECK(ck_bill_amount_due_nonneg)：负数直落库里是 3819 而不是 422
    amount_due: Decimal = Field(ge=0, le=limits.MONEY_MAX)
    due_date: BizDate
    remark: Optional[opt_text(500)] = None  # Bill.remark String(500)


class BillUpdateIn(BaseModel):
    # ≥ 0：押金退还单可以改成 0（= 全部扣下，决定 B）；其他类型 > 0 由路由按分舍入后判（400）
    amount_due: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    due_date: Optional[BizDate] = None
    remark: Optional[opt_text(500)] = None  # Bill.remark String(500)


class PayIn(BaseModel):
    # ≤0 由 payment_service 拦成 400（金额语义），le 对齐 DECIMAL(10,2) 列宽防 500
    amount: Decimal = Field(le=limits.MONEY_MAX)
    pay_method: str = Field(pattern=MANUAL_PAY_METHOD_PATTERN)
    paid_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=64)
    # 落 payment_record.remark（VARCHAR(255)），超长前置拦成 422 而不是入库 500
    remark: Optional[opt_text(255)] = None


class RefundIn(BaseModel):
    """押金退还登记。"""

    amount: Optional[Decimal] = Field(default=None, gt=0, le=limits.MONEY_MAX)
    pay_method: str = Field(default="cash", pattern=MANUAL_PAY_METHOD_PATTERN)
    paid_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=64)
    remark: Optional[opt_text(255)] = None


class OrdinaryRefundIn(BaseModel):
    amount: PositiveMoney
    pay_method: str = Field(pattern=MANUAL_PAY_METHOD_PATTERN)
    effect: Literal["restore_due", "discount"]
    idempotency_key: req_text(64)
    paid_at: Optional[datetime] = None
    remark: Optional[opt_text(255)] = None


# ---------- 报修工单 ----------
class RepairCreateIn(BaseModel):
    room_id: int
    category: str = Field(default="other", pattern="^(water_electric|door_window|appliance|furniture|other)$")
    # 去空白后不能为空：以前 "   " 过了 min_length，strip 后落成空标题（B-13）
    title: req_text(100)
    description: Optional[str] = Field(default=None, max_length=1000)
    images: UploadList = []
    reporter: Optional[str] = Field(default=None, max_length=50)


class RepairUpdateIn(BaseModel):
    status: Optional[str] = Field(default=None, pattern="^(pending|processing|done|cancelled)$")
    handler_id: Optional[int] = None
    handler_name: Optional[str] = Field(default=None, max_length=50)
    cost: Optional[Decimal] = Field(default=None, ge=0, le=limits.MONEY_MAX)
    cost_bearer: Optional[str] = Field(default=None, pattern="^(landlord|tenant)$")
    result: Optional[str] = Field(default=None, max_length=500)
    category: Optional[str] = Field(default=None, pattern="^(water_electric|door_window|appliance|furniture|other)$")
    title: Optional[req_text(100)] = None
    description: Optional[str] = Field(default=None, max_length=1000)
    images: Optional[UploadList] = None


# ---------- 系统 ----------
class UserCreateIn(BaseModel):
    username: req_text(50)
    real_name: req_text(50)
    password: NewPassword
    phone: Optional[opt_text(20)] = None
    role: str = Field(default="staff", pattern="^(admin|staff)$")


class UserUpdateIn(BaseModel):
    real_name: Optional[req_text(50)] = None
    phone: Optional[opt_text(20)] = None
    role: Optional[str] = Field(default=None, pattern="^(admin|staff)$")
    status: Optional[int] = Field(default=None, ge=0, le=1)


class ResetPasswordIn(BaseModel):
    new_password: NewPassword


class ConfigUpdateIn(BaseModel):
    # 值按键名的业务含义在路由里校验（system.update_config），这里只挡超长
    items: dict[opt_text(50), opt_text(200)]


# ---------- 文件 ----------
class SignFileIn(BaseModel):
    """为已上传文件换发短期直链（合同扫描件等，见 POST /uploads/sign）。"""

    url: str
