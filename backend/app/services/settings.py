"""业务参数读取：系统设置页里那几项，带范围钳制与默认值。

也负责把读出来的参数**组合成领域口径**：`overdue_limit` 把「今天」和「宽限天数」
两个来源合成 `domain.overdue` 的分界日。放在这里是因为这个 module 的职责就是
「把存在 sys_config 里的参数变成各处直接可用的值」——以前这组合散在调用点上，
`overdue.cutoff(today(), grace_days(db))` 在两个路由里写了 7 遍。
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from ..domain import overdue
from ..domain.business_parameters import PARAMETERS
from ..domain.charges import q2
from ..models.models import SysConfig
from ..utils.timez import today as _today

def normalize_config_value(key: str, value: str) -> str:
    """校验并规范化一条待保存的参数值，非法时抛 ValueError（中文原因）。

    以前保存不校验，`reminder_days=abc` 能存进去，读取时悄悄退回默认值——
    设置页显示 abc，系统实际按 30 天跑，房东无从察觉。
    """
    parameter = PARAMETERS[key]
    label = parameter.label
    text = (value or "").strip()
    if parameter.kind == "int":
        low, high = parameter.bounds
        try:
            number = int(text)
        except ValueError:
            raise ValueError(f"「{label}」应为整数")
        if not low <= number <= high:
            raise ValueError(f"「{label}」应在 {low}-{high} 之间")
        return str(number)
    if parameter.kind == "money":
        low, high = parameter.bounds
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"「{label}」应为金额")
        if not number.is_finite():
            raise ValueError(f"「{label}」应为金额")
        # 先判范围再判小数位（U-19）：1e999 是有限值，quantize 到分会超出 Decimal 精度抛
        # InvalidOperation（不是 ValueError），以前漏接成 500。范围内的数 quantize 不会越界
        if not low <= number <= high:
            raise ValueError(f"「{label}」应在 {low}-{high} 之间")
        try:
            two_places = number.quantize(Decimal("0.01"))
        except InvalidOperation:
            raise ValueError(f"「{label}」应为金额")
        if number != two_places:
            raise ValueError(f"「{label}」最多两位小数")
        return _money_text(number)
    if parameter.max_length is not None:
        if not text:
            raise ValueError(f"「{label}」不能为空")
        if len(text) > parameter.max_length:
            raise ValueError(f"「{label}」不能超过 {parameter.max_length} 个字")
        return text
    return text


def _read_int(db: Session, key: str) -> int:
    parameter = PARAMETERS[key]
    default = int(parameter.default)
    low, high = parameter.bounds
    row = db.get(SysConfig, key)
    try:
        value = int(str(row.value).strip()) if row and row.value is not None else default
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _money_text(value: Decimal) -> str:
    """金额参数的存储文本：整数不带小数（"15"），否则两位小数（"15.50"）。"""
    value = q2(value)
    return str(value.quantize(Decimal("1"))) if value == value.to_integral_value() else str(value)


def _read_money(db: Session, key: str) -> Decimal:
    """读金额参数：读不出或非法回退默认值，越界钳到合法范围。"""
    parameter = PARAMETERS[key]
    default = Decimal(parameter.default)
    row = db.get(SysConfig, key)
    try:
        value = Decimal(str(row.value).strip()) if row and row.value is not None else default
        if not value.is_finite():
            value = default
    except (InvalidOperation, ValueError):
        value = default
    low, high = parameter.bounds
    return q2(min(max(value, low), high))


def water_fee_per_adult(db: Session) -> Decimal:
    """水费大人单价（元/人/月）。水费按人计的金额规则在 services/water_fee.py。"""
    return _read_money(db, "water_fee_per_adult")


def water_fee_per_child(db: Session) -> Decimal:
    """水费小孩单价（元/人/月）。"""
    return _read_money(db, "water_fee_per_child")


def electric_deposit_default(db: Session) -> Decimal:
    """签约 / 补开电费押金的默认金额。开单规则在 services/lease_creation.py。"""
    return _read_money(db, "electric_deposit_default")


def reminder_days(db: Session) -> int:
    """合同到期提前提醒天数。"""
    return _read_int(db, "reminder_days")


def grace_days(db: Session) -> int:
    """账单逾期宽限天数：应缴日过后 N 天才算逾期。"""
    return _read_int(db, "overdue_grace_days")


def overdue_limit(db: Session, today_: date | None = None) -> date:
    """当前业务参数下的逾期分界日：应缴日早于它才算逾期。

    调用方要的是「今天」与「宽限天数」合成后的那一个日期，而不是这两个来源。
    """
    return overdue.cutoff(today_ or _today(), grace_days(db))
