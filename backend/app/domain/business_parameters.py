"""可持久化业务参数。首启建行、缺值回退、写入校验和设置表单共用这份定义。"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Parameter:
    kind: Literal["int", "money", "text"]
    label: str
    default: str  # sys_config.value 保存的文本
    remark: str
    bounds: tuple[int, int] | None = None
    max_length: int | None = None


PARAMETERS = {
    "company_name": Parameter("text", "系统名称", "平房租房管理系统", "系统显示名称", max_length=100),
    "reminder_days": Parameter("int", "到期提前提醒天数", "30", "合同到期提前提醒天数", (1, 365)),
    "overdue_grace_days": Parameter("int", "逾期宽限天数", "0", "账单逾期宽限天数", (0, 90)),
    "water_fee_per_adult": Parameter("money", "水费大人单价（元/人/月）", "15", "水费大人单价（元/人/月）", (0, 1000)),
    "water_fee_per_child": Parameter("money", "水费小孩单价（元/人/月）", "5", "水费小孩单价（元/人/月）", (0, 1000)),
    "electric_deposit_default": Parameter("money", "电费押金默认金额", "300", "电费押金默认金额（元）", (0, 100000)),
}


def numeric_ranges() -> dict:
    """GET /config 的数字范围契约。金额边界以 JSON 小数返回。"""
    result = {}
    for key, param in PARAMETERS.items():
        if param.bounds is not None:
            low, high = param.bounds
            result[key] = {
                "label": param.label, "kind": param.kind,
                "min": float(low) if param.kind == "money" else low,
                "max": float(high) if param.kind == "money" else high,
            }
    return result
