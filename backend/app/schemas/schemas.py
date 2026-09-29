"""请求入参模型（响应统一由接口组装 dict，保持灵活）。"""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, Field

from ..domain import bill_kind


# ---------- 认证 ----------
class LoginIn(BaseModel):
    username: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=64)


# ---------- 院落 ----------
class CourtyardIn(BaseModel):
    name: str
    address: str
    images: list[str] = []
    water_price: Decimal = Decimal("5.00")
    electric_price: Decimal = Decimal("1.50")
    remark: Optional[str] = None


# ---------- 房间 ----------
class RoomIn(BaseModel):
    courtyard_id: int
    room_no: str
    area: Optional[Decimal] = None
    rent_price: Decimal
    facilities: list[str] = []
    images: list[str] = []
    water_price: Optional[Decimal] = None
    electric_price: Optional[Decimal] = None
    remark: Optional[str] = None


class RoomStatusIn(BaseModel):
    status: str = Field(pattern="^(vacant|repairing|disabled)$")


# ---------- 租客 ----------
class TenantIn(BaseModel):
    name: str
    gender: int = 1
    phone: str
    id_card_no: Optional[str] = None
    emergency_contact: Optional[str] = None
    occupation: Optional[str] = None
    source: Optional[str] = None
    remark: Optional[str] = None


class BlacklistIn(BaseModel):
    is_blacklist: bool
    remark: Optional[str] = None


# ---------- 合同 ----------
class FixedFeeIn(BaseModel):
    """每月固定收取的杂费，如网费。"""

    name: str = Field(min_length=1, max_length=20)
    amount: Decimal = Field(gt=0, le=Decimal("99999"))


class LeaseCreateIn(BaseModel):
    room_id: int
    # 二选一：选已有租客传 tenant_id，现场新客传 new_tenant（同一事务内创建，失败不留脏数据）
    tenant_id: Optional[int] = None
    new_tenant: Optional[TenantIn] = None
    start_date: date
    end_date: date
    rent_price: Decimal = Field(gt=0)
    deposit: Decimal = Field(default=Decimal("0"), ge=0)
    payment_cycle: str = Field(default="monthly", pattern="^(monthly|quarterly|semiyearly|yearly)$")
    payment_day: int = Field(default=1, ge=1, le=28)
    fixed_fees: list[FixedFeeIn] = []
    sign_date: Optional[date] = None
    remark: Optional[str] = None
    contract_files: list[str] = []
    # 租客在黑名单时需显式确认
    force: bool = False


class RenewIn(BaseModel):
    end_date: date
    rent_price: Optional[Decimal] = Field(default=None, gt=0)
    deposit: Optional[Decimal] = Field(default=None, ge=0)
    payment_cycle: Optional[str] = Field(default=None, pattern="^(monthly|quarterly|semiyearly|yearly)$")
    payment_day: Optional[int] = Field(default=None, ge=1, le=28)
    fixed_fees: Optional[list[FixedFeeIn]] = None
    remark: Optional[str] = None


class CheckoutIn(BaseModel):
    checkout_date: Optional[date] = None
    compensation: Decimal = Field(default=Decimal("0"), ge=0)
    water_reading: Optional[Decimal] = Field(default=None, ge=0)
    electric_reading: Optional[Decimal] = Field(default=None, ge=0)
    remark: Optional[str] = None


# ---------- 抄表 ----------
# 账期月份统一校验：既限格式也限真实月份范围（2026-13 之类直接 422）
PERIOD_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


class MeterReadingIn(BaseModel):
    room_id: int
    meter_type: str = Field(pattern="^(water|electric)$")
    reading: Decimal = Field(ge=0)
    reading_date: Optional[date] = None
    billing_month: Optional[str] = Field(default=None, pattern=PERIOD_PATTERN)


class MeterBatchIn(BaseModel):
    period: str = Field(pattern=PERIOD_PATTERN)
    items: list[MeterReadingIn]


class MeterUpdateIn(BaseModel):
    reading: Decimal = Field(ge=0)


# ---------- 账单 / 收款 ----------
class BillGenerateIn(BaseModel):
    period: str = Field(pattern=PERIOD_PATTERN)


class BillCreateIn(BaseModel):
    lease_id: int
    # 允许手工开哪些类型，由 bill_kind 一处定义（rent/utility 由出账流程生成，
    # 手工插一张会挡住自动出账并算错租金基数；deposit 由签约与退租结算流程生成）
    type: str = Field(pattern=bill_kind.MANUAL_PATTERN)
    period: Optional[str] = Field(default=None, pattern=PERIOD_PATTERN)
    # DECIMAL(10,2) 的硬上限；超出会在 MySQL 层炸成 500，这里前置拦截
    amount_due: Decimal = Field(le=Decimal("99999999.99"))
    due_date: date
    remark: Optional[str] = None


class BillUpdateIn(BaseModel):
    amount_due: Optional[Decimal] = Field(default=None, gt=0, le=Decimal("99999999"))
    due_date: Optional[date] = None
    remark: Optional[str] = None


class PayIn(BaseModel):
    amount: Decimal
    pay_method: str = Field(pattern="^(cash|wechat|alipay|bank)$")
    paid_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=64)
    remark: Optional[str] = None


class RefundIn(BaseModel):
    """押金退还登记。"""

    amount: Optional[Decimal] = Field(default=None, gt=0, le=Decimal("99999999.99"))
    pay_method: str = Field(default="cash", pattern="^(cash|wechat|alipay|bank)$")
    paid_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=64)
    remark: Optional[str] = None


# ---------- 报修工单 ----------
class RepairCreateIn(BaseModel):
    room_id: int
    category: str = Field(default="other", pattern="^(water_electric|door_window|appliance|furniture|other)$")
    title: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    images: list[str] = []
    reporter: Optional[str] = Field(default=None, max_length=50)


class RepairUpdateIn(BaseModel):
    status: Optional[str] = Field(default=None, pattern="^(pending|processing|done|cancelled)$")
    handler_id: Optional[int] = None
    handler_name: Optional[str] = Field(default=None, max_length=50)
    cost: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("999999"))
    cost_bearer: Optional[str] = Field(default=None, pattern="^(landlord|tenant)$")
    result: Optional[str] = Field(default=None, max_length=500)
    category: Optional[str] = Field(default=None, pattern="^(water_electric|door_window|appliance|furniture|other)$")
    title: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    images: Optional[list[str]] = None


# ---------- 系统 ----------
class UserCreateIn(BaseModel):
    username: str
    real_name: str
    password: str = Field(min_length=8, max_length=64)
    phone: Optional[str] = None
    role: str = Field(default="staff", pattern="^(admin|staff)$")


class UserUpdateIn(BaseModel):
    real_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = Field(default=None, pattern="^(admin|staff)$")
    status: Optional[int] = Field(default=None, ge=0, le=1)


class ResetPasswordIn(BaseModel):
    new_password: str = Field(min_length=8, max_length=64)


class ConfigUpdateIn(BaseModel):
    items: dict[str, str]


# ---------- 文件 ----------
class SignFileIn(BaseModel):
    """为已上传文件换发短期直链（合同扫描件等，见 POST /uploads/sign）。"""

    url: str
