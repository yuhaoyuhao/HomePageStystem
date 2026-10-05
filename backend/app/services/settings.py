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
from ..domain.charges import q2
from ..models.models import SysConfig
from ..utils.timez import today as _today

DEFAULT_REMINDER_DAYS = 30
DEFAULT_GRACE_DAYS = 0
DEFAULT_WATER_FEE_PER_ADULT = Decimal("15")
DEFAULT_WATER_FEE_PER_CHILD = Decimal("5")
DEFAULT_ELECTRIC_DEPOSIT = Decimal("300")

# 整数参数的合法范围：读取时按它钳制，系统设置页保存时按它拒绝非法值——同一份范围
INT_CONFIG_RANGES: dict[str, tuple[int, int]] = {
    "reminder_days": (1, 365),
    "overdue_grace_days": (0, 90),
}
# 金额参数的合法范围（元，最多两位小数）：读取时钳制，保存时拒绝——同一份范围（ADR-0010）
MONEY_CONFIG_RANGES: dict[str, tuple[Decimal, Decimal]] = {
    "water_fee_per_adult": (Decimal("0"), Decimal("1000")),
    "water_fee_per_child": (Decimal("0"), Decimal("1000")),
    "electric_deposit_default": (Decimal("0"), Decimal("100000")),
}
# 文本参数的长度上限（sys_config.value 是 Text，这里是业务上的合理长度）
TEXT_CONFIG_MAX: dict[str, int] = {"company_name": 100}
CONFIG_LABELS = {
    "company_name": "系统名称",
    "reminder_days": "到期提前提醒天数",
    "overdue_grace_days": "逾期宽限天数",
    "water_fee_per_adult": "水费大人单价（元/人/月）",
    "water_fee_per_child": "水费小孩单价（元/人/月）",
    "electric_deposit_default": "电费押金默认金额",
}
# 可在系统设置页修改的键；拼错的键名由它拒绝
KNOWN_CONFIG_KEYS = frozenset(CONFIG_LABELS)


def normalize_config_value(key: str, value: str) -> str:
    """校验并规范化一条待保存的参数值，非法时抛 ValueError（中文原因）。

    以前保存不校验，`reminder_days=abc` 能存进去，读取时悄悄退回默认值——
    设置页显示 abc，系统实际按 30 天跑，房东无从察觉。
    """
    label = CONFIG_LABELS.get(key, key)
    text = (value or "").strip()
    if key in INT_CONFIG_RANGES:
        low, high = INT_CONFIG_RANGES[key]
        try:
            number = int(text)
        except ValueError:
            raise ValueError(f"「{label}」应为整数")
        if not low <= number <= high:
            raise ValueError(f"「{label}」应在 {low}-{high} 之间")
        return str(number)
    if key in MONEY_CONFIG_RANGES:
        low, high = MONEY_CONFIG_RANGES[key]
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
    if key in TEXT_CONFIG_MAX:
        if not text:
            raise ValueError(f"「{label}」不能为空")
        if len(text) > TEXT_CONFIG_MAX[key]:
            raise ValueError(f"「{label}」不能超过 {TEXT_CONFIG_MAX[key]} 个字")
        return text
    return text


def get_config_int(db: Session, key: str, default: int, low: int | None = None, high: int | None = None) -> int:
    row = db.get(SysConfig, key)
    try:
        value = int(str(row.value).strip()) if row and row.value is not None else default
    except (TypeError, ValueError):
        value = default
    if low is not None:
        value = max(value, low)
    if high is not None:
        value = min(value, high)
    return value


def _money_text(value: Decimal) -> str:
    """金额参数的存储文本：整数不带小数（"15"），否则两位小数（"15.50"）。"""
    value = q2(value)
    return str(value.quantize(Decimal("1"))) if value == value.to_integral_value() else str(value)


def get_config_money(db: Session, key: str, default: Decimal) -> Decimal:
    """读金额参数：读不出或非法回退默认值，越界钳到合法范围（与 get_config_int 同一口径）。"""
    row = db.get(SysConfig, key)
    try:
        value = Decimal(str(row.value).strip()) if row and row.value is not None else default
        if not value.is_finite():
            value = default
    except (InvalidOperation, ValueError):
        value = default
    low, high = MONEY_CONFIG_RANGES[key]
    return q2(min(max(value, low), high))


def water_fee_per_adult(db: Session) -> Decimal:
    """水费大人单价（元/人/月）。水费按人计的金额规则在 services/water_fee.py。"""
    return get_config_money(db, "water_fee_per_adult", DEFAULT_WATER_FEE_PER_ADULT)


def water_fee_per_child(db: Session) -> Decimal:
    """水费小孩单价（元/人/月）。"""
    return get_config_money(db, "water_fee_per_child", DEFAULT_WATER_FEE_PER_CHILD)


def electric_deposit_default(db: Session) -> Decimal:
    """签约 / 补开电费押金的默认金额。开单规则在 services/lease_creation.py。"""
    return get_config_money(db, "electric_deposit_default", DEFAULT_ELECTRIC_DEPOSIT)


def reminder_days(db: Session) -> int:
    """合同到期提前提醒天数。"""
    low, high = INT_CONFIG_RANGES["reminder_days"]
    return get_config_int(db, "reminder_days", DEFAULT_REMINDER_DAYS, low=low, high=high)


def grace_days(db: Session) -> int:
    """账单逾期宽限天数：应缴日过后 N 天才算逾期。"""
    low, high = INT_CONFIG_RANGES["overdue_grace_days"]
    return get_config_int(db, "overdue_grace_days", DEFAULT_GRACE_DAYS, low=low, high=high)


def overdue_limit(db: Session, today_: date | None = None) -> date:
    """当前业务参数下的逾期分界日：应缴日早于它才算逾期。

    调用方要的是「今天」与「宽限天数」合成后的那一个日期，而不是这两个来源。
    """
    return overdue.cutoff(today_ or _today(), grace_days(db))
