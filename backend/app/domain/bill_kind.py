"""账单类型：一个类型「是什么」的全部行为，在这里定义一次。

改造前这些语义散在 8 个 module 的常量表和条件判断里（52 处判断），加一个类型要在
9 个文件里找齐 46 个触点。副本已经漂移出三种说法——同一张季付账单，账单列表显示
「周期租金」、电子收据显示「租金」、工作台也显示「租金」。

现在：枚举值、中文标签、收入口径、水电归属、手工创建白名单、收付方向，全部在这里。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class BillKind:
    code: str
    label: str
    # 计入经营收入口径。押金是押在手里的负债，不是收入。
    counts_as_income: bool
    # 可以承载当月的水电与固定费用。月付合同用综合租金账单承载，非月付用独立的水电杂费账单。
    carries_utility: bool
    # 允许在合同详情页手工开单。租金/水电由出账流程生成，押金由签约与退租结算生成。
    manually_creatable: bool
    # in = 向租客收钱，out = 退钱给租客
    direction: str


_KINDS: tuple[BillKind, ...] = (
    BillKind("rent", "租金", counts_as_income=True, carries_utility=True, manually_creatable=False, direction="in"),
    BillKind("utility", "水电杂费", counts_as_income=True, carries_utility=True, manually_creatable=False, direction="in"),
    BillKind("water", "水费", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("electric", "电费", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("gas", "燃气费", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("network", "网费", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("other", "其他", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("compensation", "赔偿", counts_as_income=True, carries_utility=False, manually_creatable=True, direction="in"),
    BillKind("deposit", "押金", counts_as_income=False, carries_utility=False, manually_creatable=False, direction="in"),
    BillKind("deposit_refund", "押金退还", counts_as_income=False, carries_utility=False, manually_creatable=False, direction="out"),
)

BY_CODE: dict[str, BillKind] = {k.code: k for k in _KINDS}

ALL_CODES: list[str] = [k.code for k in _KINDS]
INCOME_CODES: list[str] = [k.code for k in _KINDS if k.counts_as_income]
NON_INCOME_CODES: list[str] = [k.code for k in _KINDS if not k.counts_as_income]
UTILITY_CARRIER_CODES: list[str] = [k.code for k in _KINDS if k.carries_utility]
MANUAL_CODES: list[str] = [k.code for k in _KINDS if k.manually_creatable]
REFUND_CODES: list[str] = [k.code for k in _KINDS if k.direction == "out"]

# 供 schemas 的字段校验使用，不再手抄一份类型清单
MANUAL_PATTERN = "^(" + "|".join(MANUAL_CODES) + ")$"


def of(code: str) -> BillKind:
    return BY_CODE.get(code) or BillKind(code, code, True, False, False, "in")


def is_income(code: str) -> bool:
    return of(code).counts_as_income


def is_refund(code: str) -> bool:
    return of(code).direction == "out"


def carries_utility(code: str) -> bool:
    return of(code).carries_utility


def label_of(bill) -> str:
    """带上下文的显示标签。

    同一个 rent 类型，账单里含水电时叫「租金+水电」，覆盖多个月时叫「周期租金」。
    以前这段逻辑在 bills.py 和 receipts.py 各写一遍，副本漏了周期分支。
    """
    detail = bill.detail if isinstance(bill.detail, dict) else None
    kind = of(bill.type)
    if bill.type == "rent" and detail:
        if any(float(detail.get(k) or 0) > 0 for k in ("water", "electric", "gas")):
            return "租金+水电"
        if detail.get("cycle_months"):
            return "周期租金"
    return kind.label


def meta() -> list[dict]:
    """给前端的类型清单，前端不再自己维护一份中文表。"""
    return [
        {
            "code": k.code,
            "label": k.label,
            "counts_as_income": k.counts_as_income,
            "manually_creatable": k.manually_creatable,
            "direction": k.direction,
        }
        for k in _KINDS
    ]
