"""账单的费用行项目：amount_due 永远等于行项目之和。

改造前 `Bill.detail`（schemaless dict）和 `Bill.amount_due` 是**并行维护**的两个字段，
四个写入点各自重算，没有一处是权威，「哪些 key 算水电」被独立定义了 4 次。
由此产生过两个真实的金额错误：

  - 水费被收两次（水电并进了周期租金单，出账时的幂等检查却只查水电杂费单；周期单现已移除）
  - 水电账单的手工减免被抄表同步冲回（补丁只覆盖了 rent 类型）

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
    "other",
    "compensation",
    "deposit",
    # 电费押金（ADR-0010）：与房屋押金同属押金类账单（type=deposit），单独一张单、单独收款。
    # 行项目分开是为了「实收多少电费押金」可以单独回答（deposit_settlement.DepositIndex）
    "electric_deposit",
    "deposit_refund",
    "discount",
    "refund_discount",
    # 调增（U-05）：手工把应收调高时记的正数行。与 discount（减免，负数）相对，二者互斥，
    # 由 adjust_total_to 按差额的正负选一个写。收入分桶跟着账单所属类型走（租金单的调增
    # 归租金、水电单的调增归水电，见 income.split_payment），不进「其他」。
    "surcharge",
)
UTILITY_KEYS: tuple[str, ...] = ("water", "electric", "gas")
# 手工调额留下的两种行：减免（负）与调增（正）。抄表重算、退租折算都不碰它们。
ADJUSTMENT_KEYS: tuple[str, ...] = ("discount", "surcharge")
# 非金额，只是账单的说明性信息。overpaid：押金退还单里属于「多收退还」的金额
# （结算公式 = 押金 - 欠缴 - 赔偿 + 多缴）——多缴不是押金却随这张单一并退，
# 记进构成，自检的「退款 ≤ 押金」才有正确的上限。
#
# overpaid_out：写在**多缴来源单**自己身上——退租结算后这张单「已收 − 公平应收」的全部
# 多缴（含挪去抵欠的部分）。账期口径靠 least(已收, 应收) 自动扣掉它，这里留作追溯与展示。
# refund_bill_id：写在「退租后追加扣款」单上，指向被改低的那张押金退还单（D4）。
# overpaid_settled：写在押金退还单上——退租结算时随单退回的多缴（D4 第一次改动 overpaid 前的值）。
# 追加扣款动到多缴时 overpaid 跟着变小（台账待退、自检上限按它），但退租账期的收入冲回仍按
# 结算时的这个数：动到的多缴在改单当天计「其他」收入，不回头改写退租月（G3，决定 C）。
META_KEYS: tuple[str, ...] = ("overpaid", "overpaid_out", "refund_bill_id", "overpaid_settled")

LABELS: dict[str, str] = {
    "rent": "租金",
    "water": "水费",
    "electric": "电费",
    "gas": "燃气费",
    "other": "其他",
    "compensation": "赔偿",
    "deposit": "押金",
    "electric_deposit": "电费押金",
    "deposit_refund": "押金退还",
    "discount": "减免",
    "refund_discount": "退款减免",
    "surcharge": "调增",
}


def q2(value) -> Decimal:
    """金额一律量化到分，四舍五入（不是 Python 内建 round 的银行家舍入）。

    float 入参先走 str()：2.675 的 double 精确值落在 2.67499999…，直接
    Decimal(float) 会把该舍的 2.68 舍成 2.67。Decimal/int 入参不受影响。
    """
    if isinstance(value, float):
        value = str(value)
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def positive_q2(value) -> Decimal | None:
    """「金额必须大于 0」的唯一口径：**先按分舍入再判 > 0**（U-18 / BUG-NEW-02）。

    返回舍入后的金额；舍入后 ≤ 0（0.004、0.001、1e-999、负数）返回 None，由各入口按自己的
    方式报错（schemas 的 422、手工开单 / 改额的 400、Excel 导入的行级错误、签约所有者的兜底）。
    先判 > 0 再舍入会放行 0.004，落库 DECIMAL(10,2) 成 0.00——签出永远不出账的免费合同、
    建出 0 元待收单。上限（`limits.MONEY_MAX`）由调用方先挡：超大指数（1e999）量化会抛
    InvalidOperation。
    """
    amount = q2(value)
    return amount if amount > 0 else None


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

    def items(self) -> dict[str, Decimal]:
        """只读视图：全部行项目。分摊、对账类计算要看到 discount 这类负值行。"""
        return dict(self._items)

    def utility_total(self) -> Decimal:
        return q2(sum((self._items.get(k, Decimal("0")) for k in UTILITY_KEYS), Decimal("0")))

    def total(self) -> Decimal:
        return q2(sum(self._items.values(), Decimal("0")))

    def limit_waivers(self) -> "Charges":
        """重算后减免至多抵清应收。保留退款流水，只缩减超出本单的新减免额。"""
        for key in ("discount", "refund_discount"):
            if self.total() >= 0:
                break
            if self.get(key) < 0:
                self.set(key, min(Decimal("0"), self.get(key) - self.total()))
        return self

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
        """把总额调到指定值：调低记一条 discount（减免，负数），调高记一条 surcharge（调增，正数）。

        以前是把差额倒算回 rent 行，于是抄表重算时会被覆盖掉（只有 rent 类型打了补丁，
        utility 类型的减免直接丢失）。记成独立的行后，重算水电不影响它。

        调高曾经也写进 discount，成了「减免 +200」：明细读起来是错的，收入分桶还把它
        归进「其他」（U-05）。现在两行互斥：先把旧的 discount / surcharge 都撤掉，按
        「目标 − 其余行之和」的正负只写其中一行。历史数据里的正 discount 也在这里被
        改写成 surcharge。
        """
        target = q2(new_total)
        base = q2(sum((v for k, v in self._items.items() if k not in ADJUSTMENT_KEYS), Decimal("0")))
        diff = q2(target - base)
        self.drop("discount").drop("surcharge")
        if diff < 0:
            self.set("discount", diff)
        elif diff > 0:
            self.set("surcharge", diff)
        return self

    # ---------- 落盘 ----------
    def to_detail(self) -> dict:
        detail = {k: float(v) for k, v in self._items.items()}
        # meta 里也可能带金额（如 overpaid），Decimal 直接进 JSON 列会序列化失败
        detail.update({k: float(v) if isinstance(v, Decimal) else v for k, v in self._meta.items()})
        return detail

    def apply_to(self, bill, floor=None) -> Decimal:
        """写回账单：detail 与 amount_due 一起更新，这是 amount_due 唯一的写入口。

        floor 用于「已部分收款的账单不能把应收降到已收之下」；抬到已收额时必须
        同步行项目——只抬 amount_due 会让它不再等于行项目之和（ADR-0002），
        自检会把这类正常业务产生的账单永久报红。这里用 adjust_total_to 抬额，
        差额落在调整行上（抬额是 surcharge），明细与应收恒等。
        """
        if floor is not None and self.total() < q2(floor):
            self.adjust_total_to(floor)
        total = self.total()
        bill.detail = self.to_detail()
        bill.amount_due = total
        return total

    # ---------- 展示 ----------
    def describe(self, prefix: str = "") -> str:
        parts = [f"{LABELS.get(k, k)}{self._items[k]}" for k in AMOUNT_KEYS if k in self._items]
        return (prefix + " + ".join(parts)) if parts else prefix.rstrip("：")

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Charges({self._items}, meta={self._meta}, total={self.total()})"
