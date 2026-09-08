"""业务参数读取：系统设置页里那几项，带范围钳制与默认值。"""
from sqlalchemy.orm import Session

from ..models.models import SysConfig

DEFAULT_REMINDER_DAYS = 30
DEFAULT_GRACE_DAYS = 0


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


def reminder_days(db: Session) -> int:
    """合同到期提前提醒天数。"""
    return get_config_int(db, "reminder_days", DEFAULT_REMINDER_DAYS, low=1, high=365)


def grace_days(db: Session) -> int:
    """账单逾期宽限天数：应缴日过后 N 天才算逾期。"""
    return get_config_int(db, "overdue_grace_days", DEFAULT_GRACE_DAYS, low=0, high=90)
