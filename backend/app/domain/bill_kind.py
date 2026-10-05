"""账单类型：一个类型「是什么」的全部行为，在这里定义一次。

改造前这些语义散在 8 个 module 的常量表和条件判断里（52 处判断），加一个类型要在
9 个文件里找齐 46 个触点。副本一旦漂移就会出现同一张账单在不同页面显示不同标签。

现在：枚举值、中文标签、收入口径、水电归属、手工创建白名单、收付方向，全部在这里。
"""
from dataclasses import dataclass

from .charges import Charges


@dataclass(frozen=True)
class BillKind:
    code: str
    label: str
    # 计入经营收入口径。押金是押在手里的负债，不是收入。
    counts_as_income: bool
    # 可以承载当月的水电。月付合同的综合租金账单承载当月水电。
    carries_utility: bool
    # 允许在合同详情页手工开单。租金/水电由出账流程生成，押金由签约与退租结算生成。
    manually_creatable: bool
    # in = 向租客收钱，out = 退钱给租客
    direction: str


_KINDS: tuple[BillKind, ...] = (
    BillKind("rent", "租金", counts_as_income=True, carries_utility=True, manually_creatable=False, direction="in"),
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
# 整张账单都是「水电类」的类型：收款分摊时这类进水电桶，不进租金桶、不进其他桶。
# 与 charges.UTILITY_KEYS 不是同一份东西——那个是费用行项目的名字（水/电/气），
# 这个是账单类型（水费/电费/燃气费）。以前 split_payment 里手写了一遍。
UTILITY_CHARGE_CODES: list[str] = ["water", "electric", "gas"]
# 手工开单时，账单类型直接作为费用行项目的名字；其余类型归到「其他」。
# 抄在 api/v1/bills.py 的路由里，加一种手工类型要记得回去改那个三元表达式。
MANUAL_CHARGE_KEYS: list[str] = ["water", "electric", "gas", "compensation"]
# 押金相关的两个类型：收取押金与押金退还（含多缴）。报表与自检按这份清单取数，
# 不要在路由里手写 "deposit" 字面量——那已经是第几份副本了。
DEPOSIT_CODE: str = "deposit"
DEPOSIT_REFUND_CODE: str = "deposit_refund"
DEPOSIT_CODES: list[str] = [DEPOSIT_CODE, *REFUND_CODES]
# 押金类账单（type=deposit）里的两种押金，按费用行项目区分：房屋押金 / 电费押金（ADR-0010）。
# 二者在退租结算里合并抵扣、合并退还；分开只为回答「各实收多少」。
HOUSE_DEPOSIT_LINE: str = "deposit"
ELECTRIC_DEPOSIT_LINE: str = "electric_deposit"
DEPOSIT_LINES: tuple[str, ...] = (HOUSE_DEPOSIT_LINE, ELECTRIC_DEPOSIT_LINE)


def deposit_line(detail) -> str:
    """一张押金类账单属于哪种押金：明细里有电费押金行即电费押金，否则房屋押金。

    历史押金单没有明细（Charges.of 兜底成 deposit 行），按房屋押金算。
    退租「按实收结清」与管理员改额会追加 discount 行，不影响判定。
    """
    d = detail if isinstance(detail, dict) else {}
    try:
        if float(d.get(ELECTRIC_DEPOSIT_LINE) or 0) != 0:
            return ELECTRIC_DEPOSIT_LINE
    except (TypeError, ValueError):
        pass
    return HOUSE_DEPOSIT_LINE
# 赔偿：手工开单的类型，也是退租结算参数 compensation 落账时开的单（费用行项目同名）。
COMPENSATION_CODE: str = "compensation"
# 出账流程按账期自动生成的周期单：租金（含月付综合账单、退租结算单）。
# 「已退租合同退租账期之后不再追缴」只对这一类成立——那是出账提前开出、人走了就不该收的单。
# 手工开的赔偿/其他/水电费等，哪怕应缴日（进而账期）落在退租之后，也是真实的债务，照常追缴。
# 由属性派生：非手工、收钱方向、且不是押金。加一种出账类型不用回来改这里。
BILLING_CYCLE_CODES: list[str] = [
    k.code for k in _KINDS if not k.manually_creatable and k.direction == "in" and k.code != DEPOSIT_CODE
]

# 供 schemas 的字段校验使用，不再手抄一份类型清单
MANUAL_PATTERN = "^(" + "|".join(MANUAL_CODES) + ")$"


def of(code: str) -> BillKind:
    return BY_CODE.get(code) or BillKind(code, code, True, False, False, "in")


def is_refund(code: str) -> bool:
    return of(code).direction == "out"


def label_of(bill) -> str:
    """带上下文的显示标签。

    同一个 rent 类型，账单里含水电时叫「租金+水电」。
    以前这段逻辑在 bills.py 和 receipts.py 各写一遍，副本一旦漂移就会显示成不同标签。
    「含不含水电」问的是费用行项目，所以答案在 charges（`Charges.has_utility`），
    不在这里再抄一份 key 清单。
    """
    detail = bill.detail if isinstance(bill.detail, dict) else None
    kind = of(bill.type)
    if bill.type == DEPOSIT_CODE and deposit_line(detail) == ELECTRIC_DEPOSIT_LINE:
        # 电费押金单与房屋押金单同为押金类账单，靠费用行项目区分（ADR-0010）
        return "电费押金"
    if bill.type == "rent" and detail:
        if Charges(detail).has_utility():
            return "租金+水电"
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
