"""账单的费用行项目：amount_due 永远等于行项目之和。

改造前 `Bill.detail`（schemaless dict）和 `Bill.amount_due` 是**并行维护**的两个字段，
四个写入点各自重算，没有一处是权威，「哪些 key 算水电」被独立定义了 4 次。
由此产生过两个真实的金额错误：

  - 季付合同的水费被收两次（水电并进了季度租金单，出账时的幂等检查却只查水电杂费单）
  - utility 账单的手工减免被抄表同步冲回（补丁只覆盖了 rent 类型）

现在 detail 的读写只经过这里，`amount_due` 由 `total()` 派生。手工减免记成一条
discount 行项目而不是去改 rent 行——抄表重算水电时其它行原样保留，减免不会丢。
"""
from decimal import Decimal, ROUND_HALF_UP

# 金额行。顺序即账单备注里的展示顺序。
AMOUNT_KEYS: tuple[str, ...] = (
    "rent",
    "water",
    "electric",
    "gas",
    "fixed",
    "other",
    "compensation",
    "deposit",
    "deposit_refund",
    "discount",
)
UTILITY_KEYS: tuple[str, ...] = ("water", "electric", "gas")
# 非金额，只是账单的说明性信息
META_KEYS: tuple[str, ...] = ("cycle_months", "cycle_end")

LABELS: dict[str, str] = {
    "rent": "租金",
    "water": "水费",
    "electric": "电费",
    "gas": "燃气费",
    "fixed": "固定费用",
    "other": "其他",
    "compensation": "赔偿",
    "deposit": "押金",
    "deposit_refund": "押金退还",
    "discount": "减免",
}


def q2(value) -> Decimal:
    """金额一律量化到分，四舍五入（不是 Python 内建 round 的银行家舍入）。"""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class Charges:
    """一张账单的费用构成。可变，改完调 apply_to 落到账单上。"""

    __slots__ = ("_items", "_meta")

    def __init__(self, items: dict | None = None, meta: dict | None = None):
        self._items: dict[str, Decimal] = {}
        for key, value in (items or {}).items():
            if key in AMOUNT_KEYS:
                amount = q2(value or 0)
                if amount != 0:
                    self._items[key] = amount
        self._meta: dict = dict(meta or {})

    # ---------- 构造 ----------
    @classmethod
    def of(cls, bill) -> "Charges":
        detail = bill.detail if isinstance(bill.detail, dict) else {}
        items = {k: v for k, v in detail.items() if k in AMOUNT_KEYS}
        meta = {k: v for k, v in detail.items() if k in META_KEYS}
        if not items:
            # 历史账单可能没有明细，用应收金额兜底成单行，保证 total() 不会凭空变 0
            items = {bill.type if bill.type in AMOUNT_KEYS else "other": bill.amount_due}
        return cls(items, meta)

    @classmethod
    def single(cls, kind: str, amount) -> "Charges":
        return cls({kind: amount})

    # ---------- 读 ----------
    def get(self, kind: str) -> Decimal:
        return self._items.get(kind, Decimal("0"))

    def utility_total(self) -> Decimal:
        return q2(sum((self._items.get(k, Decimal("0")) for k in UTILITY_KEYS), Decimal("0")))

    def total(self) -> Decimal:
        return q2(sum(self._items.values(), Decimal("0")))

    def has_utility(self) -> bool:
        return any(self._items.get(k, Decimal("0")) > 0 for k in UTILITY_KEYS)

    @property
    def meta(self) -> dict:
        return dict(self._meta)

    # ---------- 写 ----------
    def set(self, kind: str, amount) -> "Charges":
        if kind not in AMOUNT_KEYS:
            raise ValueError(f"未知的费用行项目：{kind}")
        value = q2(amount or 0)
        if value == 0:
            self._items.pop(kind, None)
        else:
            self._items[kind] = value
        return self

    def add(self, kind: str, amount) -> "Charges":
        return self.set(kind, self.get(kind) + q2(amount or 0))

    def drop(self, kind: str) -> "Charges":
        self._items.pop(kind, None)
        return self

    def set_meta(self, **kwargs) -> "Charges":
        self._meta.update({k: v for k, v in kwargs.items() if k in META_KEYS})
        return self

    def adjust_total_to(self, new_total) -> "Charges":
        """把总额调到指定值，差额记成一条 discount 行。

        以前是把差额倒算回 rent 行，于是抄表重算时会被覆盖掉（只有 rent 类型打了补丁，
        utility 类型的减免直接丢失）。记成独立的 discount 行后，重算水电不影响它。
        """
        target = q2(new_total)
        base = q2(sum((v for k, v in self._items.items() if k != "discount"), Decimal("0")))
        return self.set("discount", target - base)

    # ---------- 落盘 ----------
    def to_detail(self) -> dict:
        detail = {k: float(v) for k, v in self._items.items()}
        detail.update(self._meta)
        return detail

    def apply_to(self, bill, floor=None) -> Decimal:
        """写回账单：detail 与 amount_due 一起更新，这是 amount_due 唯一的写入口。

        floor 用于「已部分收款的账单不能把应收降到已收之下」。
        """
        total = self.total()
        if floor is not None:
            total = max(total, q2(floor))
        bill.detail = self.to_detail()
        bill.amount_due = total
        return total

    # ---------- 展示 ----------
    def describe(self, prefix: str = "") -> str:
        parts = [f"{LABELS.get(k, k)}{self._items[k]}" for k in AMOUNT_KEYS if k in self._items]
        return (prefix + " + ".join(parts)) if parts else prefix.rstrip("：")

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Charges({self._items}, meta={self._meta}, total={self.total()})"
