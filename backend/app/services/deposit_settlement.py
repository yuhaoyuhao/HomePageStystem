"""押金与多缴：一个概念，一个所有者。

退租结算公式是 **押金 − 欠缴 − 赔偿 + 多缴**。这四样里，「押金」和「多缴」是本模块的
职责：它们决定退多少钱、押金台账怎么拆、以及自检的「退款 ≤ 押金实收」怎么判。

这个模块存在的理由是它曾经没有主人。「多缴」（退租时押金里的结余）散在 7 个文件里：
`charges.META_KEYS` 声明它的名字、`bill_service` 算它、`invariants` 判它、`reports` 拆它、
两个 Vue 页面显示它。同一句「多缴不是押金却随退款单一并退」在三个文件里各写一遍注释，
其中两处的写作动机是「否则自检会报红」——检查器的口径反向塑形了生产代码。

三条不变量，都在这里收口：

1. **实收押金按接续链继承。** 续约与接续都不重建押金账单（押金沿用、不重复收取），
   接续合同名下往往一张押金账单都没有。直接回退 `lease.deposit` 字段就是按合同数字
   编造押金：续约填 0 则实收的押金永久丢失，填多了则倒贴。
2. **作废的押金账单仍计入实收。** 退租会把没收到的押金单作废，排除掉就会误以为「这份
   合同根本没有押金账单」而退回合同数字，凭空退钱。
3. **多缴不是押金。** 它随押金退还单一并退给租客，但性质不同：台账要拆开，否则在手押金
   被多缴扣成负数；自检的上限要加上它，否则正常结算被报成押金透支。

4. **从押金里扣掉的欠缴必须核销到账单上。** 退租时欠缴从押金里扣，被扣的账单要记一笔
   「押金抵扣」流水（`pay_method=deposit`，走 `payment_service.register_payment`）。
   只在算术上扣、不落账，账单仍是未收 → 退租后进逾期、账龄、工作台 KPI，押金台账的
   在手押金也一直偏高。抵扣先用押金、押金不够再用多缴；两种来源用幂等键前缀区分
   （`dep-offset:` / `ovp-offset:`），台账与收入口径都靠它区分「押金转收入」与
   「已计过收入的多缴挪去抵欠」。
5. **退给租客的多缴不是收入。** 它曾经作为租金收进来、计过一次收入；退租时退回去，
   收入口径要扣回（`income_adjustments`）。退租折算后「已收 > 应收」的部分同理：
   按账期的口径一律取 `least(已收, 应收)`（`capped_received`）。

6. **电费押金是押金的一种。** 它是一张单独的押金类账单（type=deposit，行项目
   `electric_deposit`，ADR-0010），每月电费照常按读数收、不从它里面扣。退租时与房屋押金
   合并：先一起抵扣欠缴（含末月电费、赔偿），剩余随同一张押金退还单退回。所以本模块的
   「实收押金」、结转、抵扣、台账都按押金类账单整体算，不区分种类；只有 `breakdown()`
   把总额拆成两栏，给合同详情与结算结果展示。

依赖方向：本模块只依赖 `domain/`（charges / bill_kind）、models 与 payment_service，
**不 import bill_service**。建单是 bill_service 的事，取数与算账是这里的事。
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, tuple_
from sqlalchemy.orm import Session

from ..domain import bill_kind, occupancy
from ..domain.charges import Charges, q2
from ..domain.enums import DEPOSIT_OFFSET_PAY_METHOD
from ..domain.limits import MONEY_MAX
from ..models.models import Bill, Lease, PaymentRecord
from ..utils.text import append_remark
from . import payment_service


# ---------------------------------------------------------------- 多缴
def overpaid(detail) -> Decimal:
    """退款单里属于「多缴退还」的金额。

    退租结算把它记进 `detail.overpaid`（见 `charges.META_KEYS`）。押金台账与自检都必须
    把它与押金拆开：只比押金会把正常结算报成押金透支，在手押金也会被扣成负数。
    """
    d = detail if isinstance(detail, dict) else {}
    return q2(d.get("overpaid") or 0)


def settled_overpaid(detail) -> Decimal:
    """退租结算时随这张退还单退回的多缴——到账月口径在退租账期冲回的就是它。

    退租后追加扣款（D4）动到多缴时 `overpaid` 会变小，结算时的值另记在 `overpaid_settled`
    （第一次改动前写入）。决定 C（G3）：动到的多缴在**改单当天**计「其他」收入（`ovp-deduct`
    流水），退租账期的冲回不变，已过去月份的报表不被事后改写。没有 `overpaid_settled` 的单
    （没被 D4 动过多缴，或功能上线前按旧口径改过的）就取 `overpaid`。
    """
    d = detail if isinstance(detail, dict) else {}
    if d.get("overpaid_settled") is not None:
        return q2(d.get("overpaid_settled") or 0)
    return overpaid(detail)


# ---------------------------------------------------------------- 实收押金
# 押金类账单（type=deposit）里有两种押金：房屋押金（行项目 deposit）与电费押金
# （行项目 electric_deposit，ADR-0010）。退租时合并抵扣、合并退还，所以「实收押金」
# 的总额照旧是全部押金类账单之和；分开只为回答「各实收多少」（合同详情、结算结果）。
HOUSE_LINE = bill_kind.HOUSE_DEPOSIT_LINE
ELECTRIC_LINE = bill_kind.ELECTRIC_DEPOSIT_LINE


def _scoped(query, lease_ids: set[int] | None):
    """只取这些合同名下的账单；None = 全库。"""
    return query if lease_ids is None else query.filter(Bill.lease_id.in_(lease_ids))


def _deposit_lines_by_lease(db: Session, lease_ids: set[int] | None = None) -> dict[int, dict[str, Decimal]]:
    """按合同、按押金种类汇总押金类账单的实收。**含作废单**——理由见模块 docstring 第 2 条。

    种类按费用行项目判（`bill_kind.deposit_line`）。外层只含有押金单的合同、内层只含「有这种
    押金单」的种类：「没有这类单」（缺键）与「有单但一分没收」（0）要区分开，接续链查找与
    房屋押金回退合同字段都靠这个区别。
    """
    result: dict[int, dict[str, Decimal]] = {}
    rows = _scoped(
        db.query(Bill.lease_id, Bill.detail, Bill.amount_received)
        .filter(Bill.type == bill_kind.DEPOSIT_CODE),
        lease_ids,
    ).all()
    for lease_id, detail, received in rows:
        line = bill_kind.deposit_line(detail)
        lines = result.setdefault(lease_id, {})
        lines[line] = q2(lines.get(line, Decimal("0")) + q2(received or 0))
    return result


def _net_after_refund(lines: dict[str, Decimal], consumed: Decimal) -> dict[str, Decimal]:
    """前驱的押金扣掉它**已消耗**的部分后剩多少可继承，按种类拆开。

    已消耗 = 退租时押金抵扣欠缴的部分（`dep-offset` 流水）+ 押金退还单里属于押金的部分
    （应退 − 其中的多缴，开出即算，不等房东实际付款）。见 `DepositIndex.consumed_by_lease`。

    退款单是一张合并单（房屋押金 + 电费押金 + 多缴），拆不出「退的是哪种」。约定先冲
    房屋押金、再冲电费押金：两种合计 = max(持有 − 已消耗, 0)，与合并前的口径完全一致，
    只是把同一个总额分到两栏。
    """
    remaining = q2(max(consumed, Decimal("0")))
    out: dict[str, Decimal] = {}
    for line in bill_kind.DEPOSIT_LINES:
        if line not in lines:
            continue
        take = min(lines[line], remaining)
        out[line] = q2(max(lines[line] - take, Decimal("0")))
        remaining = q2(remaining - max(take, Decimal("0")))
    return out


def _consumed_by_lease(db: Session, lease_ids: set[int] | None = None) -> tuple[dict[int, Decimal], set[int]]:
    """({合同: 已消耗的押金}, {有未作废押金退还单的合同})。

    已消耗的押金 = 押金抵扣欠缴（`dep-offset:` 流水，按被抵账单所属合同）
                 + 押金退还单应退中属于押金的部分（应退 − `detail.overpaid`）。

    U-07：以前继承只扣「退款单已退」的金额。续约出了待生效的 B 后 A 先退租，A 的押金
    一部分抵了欠租、其余开退款单退给租客，B 仍按 A 的全额继承，B 退租时再退一遍。
    退款单按**应退**而非已退扣：开出即是欠租客的钱，等房东付完款再扣，中间这段时间
    B 会显示一笔早已许给别人的押金。
    """
    consumed: dict[int, Decimal] = {}
    # 押金抵扣记在**动用押金的那份合同**上（键 `dep-offset:<结算合同>:<账单>`），不是被抵账单所属的
    # 合同：续约链上 B 退租时用 B 的押金抵了前驱 A 的欠款（决定 A），这笔是 B 的押金消耗。按账单
    # 归属算会记到 A 头上，B 继承 A 的押金时再扣一遍（U-07 的继承扣减重复扣）。
    # 限定范围时按被抵账单所属合同筛：动用押金的合同与被抵账单的合同在同一条接续链上（同房同客），
    # 范围按整条链圈定，所以不会漏掉
    applied_rows = _scoped(
        db.query(PaymentRecord.idempotency_key, PaymentRecord.amount, Bill.lease_id)
        .join(Bill, Bill.id == PaymentRecord.bill_id)
        .filter(PaymentRecord.idempotency_key.like(f"{DEPOSIT_OFFSET_PREFIX}:%")),
        lease_ids,
    ).all()
    for key, amount, bill_lease in applied_rows:
        lease_id = offset_key_lease(key) or bill_lease
        consumed[lease_id] = q2(consumed.get(lease_id, Decimal("0")) + q2(amount or 0))
    refunded_leases: set[int] = set()
    for lease_id, amount_due, detail in _scoped(
        db.query(Bill.lease_id, Bill.amount_due, Bill.detail)
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided"),
        lease_ids,
    ).all():
        refunded_leases.add(lease_id)
        part = q2(max(q2(amount_due or 0) - overpaid(detail), Decimal("0")))
        consumed[lease_id] = q2(consumed.get(lease_id, Decimal("0")) + part)
    return consumed, refunded_leases


class DepositIndex:
    """一次查询建索引，批量回答「这份合同实收多少押金」。

    以前 `held()` 每问一份合同就发 2~3 条 SQL（押金单、退款单、前驱查找），自检要遍历
    所有合同，工作台每次加载都调它——那是 N+1。索引把全部答案压成 4 条查询
    （押金明细、押金抵扣流水、退还单、接续关系），之后 `held()` 是纯内存查表。

    口径与逐份查询完全一致，见模块 docstring 的三条不变量。押金按种类（房屋 / 电费）
    分栏记账，`held()` 是两栏之和，`breakdown()` 给分栏。
    """

    __slots__ = (
        "deposit_by_lease", "lines_by_lease", "consumed_by_lease", "refunded_leases", "predecessor_of", "lease_by_id",
        "house_due_by_lease",
    )

    def __init__(
        self,
        lines_by_lease: dict[int, dict[str, Decimal]],
        consumed_by_lease: dict[int, Decimal],
        refunded_leases: set[int],
        predecessor_of: dict[int, int],
        lease_by_id: dict[int, Lease],
        house_due_by_lease: dict[int, Decimal] | None = None,
    ):
        self.lines_by_lease = lines_by_lease
        # 合同 → 房屋押金单的原始本金，含作废单；改额或退租按实收结清不能凭空产生历史押金。
        self.house_due_by_lease = house_due_by_lease or {}
        # 有押金单的合同 → 全部押金类账单实收合计（结转判断只问「有没有押金单」）
        self.deposit_by_lease = {
            lease_id: q2(sum(lines.values(), Decimal("0"))) for lease_id, lines in lines_by_lease.items()
        }
        # 合同 → 已消耗的押金（抵扣欠缴 + 退还单的押金部分），继承时扣掉（U-07）
        self.consumed_by_lease = consumed_by_lease
        # 有未作废押金退还单的合同：押金已经结算过，不再结转它的押金单
        self.refunded_leases = refunded_leases
        self.predecessor_of = predecessor_of
        self.lease_by_id = lease_by_id

    @classmethod
    def build(cls, db: Session, for_leases: list[Lease] | None = None) -> "DepositIndex":
        """for_leases 给定时只为这些合同所在的接续链建索引（合同列表一页 20 份，B-20）。

        接续链一定是同房同客，所以按 (房间, 租客) 把整条链圈进来，答案与全库索引一致。
        """
        if for_leases is None:
            leases = db.query(Lease).all()
            scope = None
        else:
            pairs = {(l.room_id, l.tenant_id) for l in for_leases}
            leases = (
                db.query(Lease).filter(tuple_(Lease.room_id, Lease.tenant_id).in_(pairs)).all() if pairs else []
            )
            scope = {l.id for l in leases}
        lease_by_id = {l.id: l for l in leases}

        # 接续关系：前驱 = 同房同客、结束日正好是本合同开始日前一天。取 id 最大的一条，
        # 与旧的逐份查询（order by id desc 取一条）口径一致。
        by_end: dict[tuple, list[int]] = {}
        for l in leases:
            by_end.setdefault((l.room_id, l.tenant_id, l.end_date), []).append(l.id)
        predecessor_of: dict[int, int] = {}
        for l in leases:
            # 入口已限日期范围（limits.DATE_MIN），但库里若有历史脏数据（起租日 0001-01-01），
            # 减一天会 OverflowError 把合同列表/工作台/自检整页 500 掉——这种合同不可能有前驱
            if l.start_date <= date.min:
                continue
            cands = [c for c in by_end.get((l.room_id, l.tenant_id, l.start_date - timedelta(days=1)), [])
                     if c != l.id]
            if cands:
                predecessor_of[l.id] = max(cands)

        consumed, refunded = _consumed_by_lease(db, scope)
        house_due: dict[int, Decimal] = {}
        for lease_id, detail, due in _scoped(
            db.query(Bill.lease_id, Bill.detail, Bill.amount_due)
            .filter(Bill.type == bill_kind.DEPOSIT_CODE),
            scope,
        ).all():
            if bill_kind.deposit_line(detail) == HOUSE_LINE:
                principal = Charges(detail if isinstance(detail, dict) else {}).get(HOUSE_LINE)
                house_due[lease_id] = q2(house_due.get(lease_id, Decimal("0")) + (principal or q2(due or 0)))
        return cls(
            lines_by_lease=_deposit_lines_by_lease(db, scope),
            consumed_by_lease=consumed,
            refunded_leases=refunded,
            predecessor_of=predecessor_of,
            lease_by_id=lease_by_id,
            house_due_by_lease=house_due,
        )

    def breakdown(self, lease: Lease) -> dict[str, Decimal]:
        """{房屋押金实收, 电费押金实收}，各含接续链继承。两者之和 = `held()`。

        **两者相加，不是二选一。** 续约上调押金（1000→2000）时，新合同名下只开一张差额
        押金单（1000）。以前「本合同有押金单就直接返回自己的实收」，前驱那 1000 就不再
        继承，退租只按 1000 结算。现在：前驱的继承额 = 前驱持有（同样递归）− 前驱已退，
        不小于 0；已退还给租客的、退租时已抵扣欠缴的都不继承（U-07）。

        整条链都没有**房屋**押金单的历史合同，最早一份合同的 `deposit` 作为历史基数，
        在沿链继承之前与账单押金合并、扣除已消耗部分。电费押金没有这个回退：它从一开始就以账单存在
        （老合同靠补开），链上没有电费押金单就是 0。按种类各自判断：老合同补开了电费押金单，
        不能因此让房屋押金失去回退、凭空少退一笔押金。
        """
        ancestors = self.predecessors(lease.id)
        origin = ancestors[-1] if ancestors else lease
        legacy = (origin.id, self._legacy_house_base(lease))
        lines, _src = self._chain(lease.id, {lease.id}, legacy=legacy)
        lines = lines or {}
        return {
            HOUSE_LINE: lines.get(HOUSE_LINE, Decimal("0")),
            ELECTRIC_LINE: lines.get(ELECTRIC_LINE, Decimal("0")),
        }

    def _legacy_house_base(self, lease: Lease) -> Decimal:
        """接续链上没有账单承载的那部分房屋押金：老合同（押金账单出现之前签的）押着的钱。

        老合同续约上调押金：接续合同名下只开一张差额单（1000→1500 开 500），前驱没有任何押金单，
        按单继承什么也拿不到，押着 1500、退租只退 500（A-06）。正常押金单也会结转到接续合同，
        所以不能只看前驱有没有单：用最初约定及后续上调额，扣掉链上押金单原始本金，识别未由账单
        承载的基数。下调约定不退钱；账单改额、作废、按实收收尾也不增加历史基数。
        基数只在链的最老一份进入资金池，然后与有账单的押金一起扣除每个前驱的已消耗部分。
        不能在继承结束后回退当前合同字段，否则前驱已退的历史押金会重新出现，电费押金也会被误扣。
        """
        chain, seen, cur = [lease], {lease.id}, lease.id
        while True:
            prev_id = self.predecessor_of.get(cur)
            if prev_id is None or prev_id in seen or prev_id not in self.lease_by_id:
                break
            seen.add(prev_id)
            chain.append(self.lease_by_id[prev_id])
            cur = prev_id
        if HOUSE_LINE in (self.lines_by_lease.get(chain[-1].id) or {}):
            return Decimal("0")
        if not any(HOUSE_LINE in (self.lines_by_lease.get(l.id) or {}) for l in chain):
            return q2(chain[-1].deposit or 0)
        on_bills = sum((self.house_due_by_lease.get(l.id, Decimal("0")) for l in chain), Decimal("0"))
        original = q2(chain[-1].deposit or 0)
        agreed = original + sum(
            (max(q2(child.deposit or 0) - q2(parent.deposit or 0), Decimal("0"))
             for child, parent in zip(chain, chain[1:])), Decimal("0"),
        )
        return min(original, max(q2(agreed - on_bills), Decimal("0")))

    def has_line(self, lease: Lease, line: str) -> bool:
        """本合同或其接续链前驱有没有这种押金的账单（不论收没收、作废没作废）。"""
        lines, _src = self._chain(lease.id, {lease.id})
        return bool(lines) and line in lines

    def source(self, lease: Lease) -> tuple[Decimal, Lease | None]:
        """(押金净持有, 押金账单所在的合同)。持有 = 房屋押金 + 电费押金（见 `breakdown`）。

        返回的第二项：本合同有自有押金单则是本合同，否则是链上最近一个有押金单的前驱；
        整条链都没有押金单为 None。
        """
        _lines, src = self._chain(lease.id, {lease.id})
        return q2(sum(self.breakdown(lease).values(), Decimal("0"))), src

    def _chain(
        self, lease_id: int, seen: set[int], *, legacy: tuple[int, Decimal] | None = None,
    ) -> tuple[dict[str, Decimal] | None, Lease | None]:
        """递归求按种类的持有；legacy 只在原合同加入，随后与账单资金一起扣除消费。"""
        own = self.lines_by_lease.get(lease_id)
        inherited: dict[str, Decimal] | None = None
        src: Lease | None = None
        prev_id = self.predecessor_of.get(lease_id)
        if prev_id is not None and prev_id not in seen:
            seen.add(prev_id)
            prev_lines, prev_src = self._chain(prev_id, seen, legacy=legacy)
            if prev_lines is not None:
                consumed = self.consumed_by_lease.get(prev_id, Decimal("0"))
                inherited = _net_after_refund(prev_lines, consumed)
                src = prev_src
        legacy_amount = legacy[1] if legacy is not None and legacy[0] == lease_id else Decimal("0")
        if own is None and inherited is None and legacy_amount <= 0:
            return None, None
        lines: dict[str, Decimal] = {HOUSE_LINE: legacy_amount} if legacy_amount > 0 else {}
        for part in (own or {}, inherited or {}):
            for line, amount in part.items():
                lines[line] = q2(lines.get(line, Decimal("0")) + amount)
        return lines, (self.lease_by_id.get(lease_id) if own is not None else src)

    def carry_sources(self, lease: Lease) -> list[Lease]:
        """接续链上应把押金账单结转到本合同的前驱：有押金单、且押金没结算过（遇到结算过的就停）。

        退过的前驱不结转：它会变成「有退款单、没有押金账单」，自检第 5 项正好报它；
        它的净额已经通过 `source()` 的继承算进来了，搬不搬都不影响金额。
        """
        result, seen, cur = [], {lease.id}, lease.id
        while True:
            prev_id = self.predecessor_of.get(cur)
            if prev_id is None or prev_id in seen:
                return result
            seen.add(prev_id)
            if prev_id in self.refunded_leases or self.consumed_by_lease.get(prev_id, Decimal("0")) > 0:
                # 结算过押金（开过退还单或押金抵扣过欠缴）的前驱及其更早的链都不动：
                # 它们的净额已按「持有 − 已消耗」继承
                return result
            if prev_id in self.deposit_by_lease:
                prev = self.lease_by_id.get(prev_id)
                if prev is not None:
                    result.append(prev)
            cur = prev_id

    def held(self, lease: Lease) -> Decimal:
        """实际收到手的押金（房屋 + 电费，含接续链上尚未退还的结转押金）。"""
        return self.source(lease)[0]

    def predecessors(self, lease_id: int) -> list[Lease]:
        """接续链上的全部前驱，由近及远（同房同客、结束日 + 1 = 本合同起租日，逐级向上）。"""
        result, seen, cur = [], {lease_id}, lease_id
        while True:
            prev_id = self.predecessor_of.get(cur)
            if prev_id is None or prev_id in seen:
                return result
            seen.add(prev_id)
            prev = self.lease_by_id.get(prev_id)
            if prev is not None:
                result.append(prev)
            cur = prev_id


def index(db: Session, for_leases: list[Lease] | None = None) -> DepositIndex:
    """建一次索引。批量处理（自检、报表）时先拿索引再逐份问，别在循环里调 held()。
    只问一页合同时传 for_leases，只建这些合同的接续链。"""
    return DepositIndex.build(db, for_leases)


def held(db: Session, lease: Lease) -> Decimal:
    """单份合同口径的实收押金。批量场景（自检、报表）用 `index()` 避免 N+1。"""
    return DepositIndex.build(db).held(lease)


def breakdown(db: Session, lease: Lease) -> dict[str, Decimal]:
    """单份合同口径的 {房屋押金实收, 电费押金实收}。批量场景用 `index().breakdown()`。"""
    return DepositIndex.build(db).breakdown(lease)


def carry_bills(db: Session, src: Lease, dst: Lease) -> None:
    """把前驱合同的押金账单结转到接续合同。

    押金负债只留一份。退租时押金退还单开在接续合同上，押金账单跟过来之后，按合同查押金
    的报表（租客详情、押金台账明细）不必再自己走接续链。

    自检的「退款 ≤ 押金实收」不依赖这一步——`DepositIndex.source()` 会沿链找到前驱的
    押金单。这是一次为了让按合同查询自洽而做的数据归并，不是为了让检查通过。
    """
    for bill in db.query(Bill).filter(Bill.lease_id == src.id, Bill.type == bill_kind.DEPOSIT_CODE).all():
        bill.lease_id = dst.id
        bill.remark = append_remark(bill.remark, f"由合同 {src.lease_no} 接续结转")
    db.flush()


def held_with_carry(db: Session, lease: Lease) -> tuple[Decimal, Decimal, Lease | None]:
    """退租结算用：实收押金，并把接续链上前驱未退的押金账单结转过来。

    返回 `(实收押金合计, 其中电费押金, 来源合同)`。合计 = 房屋押金 + 电费押金：退租时
    两者合并抵扣欠缴、合并退还（ADR-0010），电费押金单独列出只为给结算结果展示。

    **「已退过的不结转」这条不能少。** 前驱若已经把押金退给了租客，把它的押金账单搬到
    本合同名下会让前驱变成「有退款单、没有押金账单」——自检第 5 项正好会把它报成违规。
    押金净持有此时本来就扣掉了前驱已退的部分（`source()`），搬不搬都不影响金额。

    本合同自己有押金单（续约上调押金开的差额单）时**同样要结转**前驱的：否则退款
    包含了继承来的押金，而按合同查询的押金单只有差额那一张。

    结算只调这一个函数：取数与「要不要结转」是同一个判断，拆开写就会漏掉那个条件
    （这正是它此前散在调用点的原因）。
    """
    idx = DepositIndex.build(db)
    held, src = idx.source(lease)
    electric = idx.breakdown(lease)[ELECTRIC_LINE]
    for prev in idx.carry_sources(lease):
        carry_bills(db, prev, lease)
    return held, electric, src


# ---------------------------------------------------------------- 押金抵扣（核销欠缴）
# 抵扣流水的幂等键前缀。键 = 前缀:合同id:账单id，确定且唯一：同一份合同同一张单同一来源
# 只会有一笔，重复结算（理论上已被合同行锁挡住）撞唯一约束而不是重复入账。
DEPOSIT_OFFSET_PREFIX = "dep-offset"
OVERPAID_OFFSET_PREFIX = "ovp-offset"
# 退租后追加扣款（D4）动用的多缴：决定 C（G3）起它在改单当天计「其他」收入，所以与「退租时
# 多缴挪去抵欠」（ovp-offset，已计过收入、不重复计）分开前缀。功能上线前的扣款单上仍是 ovp-offset
OVERPAID_DEDUCT_PREFIX = "ovp-deduct"
# 系统保留的幂等键前缀：客户端收款/退款不得使用（U-22，校验在 payment_service / schemas，
# 前缀本身归这里）。客户端用了同名键，退租抵扣会被当成「已幂等执行」静默跳过。
RESERVED_KEY_PREFIXES: tuple[str, ...] = (DEPOSIT_OFFSET_PREFIX, OVERPAID_OFFSET_PREFIX, OVERPAID_DEDUCT_PREFIX)
# 押金结算里「不从押金扣」的类型：押金本身与退款单（退款单永远不是租客欠款）。
# D3：退租前手工开的赔偿/其他/报修收费等**也从押金扣**（以前赔偿单排除在外、单独追缴，
# 房东以为退租已经扣了，结果押金照退、赔偿成了收不回的逾期）。它们在退租预览与结果里
# 单独列出（`manual_offset_bills`），前端醒目提示。结算参数 compensation 另开的那张赔偿单
# 是本次结算新建的，不会和这里重复：建单发生在取欠缴清单之后。
ARREARS_EXCLUDED_CODES: list[str] = [bill_kind.DEPOSIT_CODE, *bill_kind.REFUND_CODES]
COMPENSATION_REMARK = "退租赔偿"


def offset_key(prefix: str, lease_id: int, bill_id: int) -> str:
    return f"{prefix}:{lease_id}:{bill_id}"


def offset_key_lease(key: str | None) -> int | None:
    """抵扣流水键里的结算合同 id（`前缀:合同:账单[:undo]`）；解析不了返回 None。"""
    parts = (key or "").split(":")
    try:
        return int(parts[1]) if len(parts) >= 3 else None
    except ValueError:
        return None


def arrears_clause(up_to_period) -> list:
    """退租结算从押金里扣的欠缴：未结清、不是押金/退款单、退租时仍可追缴。

    「仍可追缴」与 `overdue.is_chased` 同一条规则：出账周期单（租金）只算账期
    不晚于退租账期的；手工开的单（赔偿/其他/水电费/报修收费等）不论账期都是真实债务，
    一律算（D3）。无账期的单按当期算——宁可多扣，也不能让欠款从押金里漏出去。
    `up_to_period` 可以是字符串，也可以是 SQL 表达式（自检第 7 项按合同的退租账期求值）。
    自检第 7 项用同一段判断「押金够扣却仍未结清」，不另写一份。
    """
    return [
        Bill.status.in_(("unpaid", "partial")),
        Bill.type.notin_(ARREARS_EXCLUDED_CODES),
        or_(
            Bill.period.is_(None),
            Bill.period <= up_to_period,
            Bill.type.notin_(bill_kind.BILLING_CYCLE_CODES),
        ),
    ]


def arrears_period(lease: Lease) -> str:
    """前驱合同的欠缴范围上限账期：它自己的有效期末——退租日（续约收口时 = 原结束日），
    没有退租日取结束日。周期单只算到这里（与 D3 同口径：之后的周期单不追缴）。"""
    end = lease.checkout_date if occupancy.checked_out(lease) else lease.end_date
    return end.strftime("%Y-%m")


def settlement_chain(db: Session, lease: Lease) -> list[tuple[Lease, str]]:
    """退租结算从押金扣欠缴的合同范围：[(前驱, 它的欠缴上限账期)…]，由近及远，不含本合同。

    决定 A（G3）：押金沿续约链继承，欠款也要沿链扣。以前「该合同」只指本合同，续约前 8 月租金
    与手工赔偿没交，续约后的合同退租时押金照退、前驱的欠款变成收不回的逾期——正是 D3 要防的。
    """
    idx = DepositIndex.build(db)
    return [(prev, arrears_period(prev)) for prev in idx.predecessors(lease.id)]


def lock_settlement_bills(db: Session, lease: Lease) -> None:
    """在任何结算计算前锁本合同及前驱账单，包含押金、欠缴和多缴来源。"""
    idx = DepositIndex.build(db, for_leases=[lease])
    ids = [lease.id, *(prev.id for prev in idx.predecessors(lease.id))]
    db.query(Bill).filter(Bill.lease_id.in_(ids)).order_by(Bill.id).with_for_update().populate_existing().all()


def pending_overpaid(db: Session, lease: Lease, exclude_ids: set[int]) -> list[tuple[Bill, Decimal]]:
    """本合同与续约链前驱上记着、还没处理的多缴：[(来源单, 金额)]，金额取 `detail.overpaid_out`。

    这些多缴来自续约降租改额、续约承接拆分到期月等（已收高于新应收，按 ADR-0005 不 floor）。
    系统里没有「退多缴」的单独入口，以前只在备注里写「需人工退还或抵扣」，退租时也不并入退还，
    按系统数据结算这笔钱就丢了（A-05）。退租结算把它们并入多缴：先抵欠缴，余下随押金退还。
    `exclude_ids` 是本次结算刚按公平值重写过的退租账期单（它们的多缴已经算进去了）。调用方加了行锁。
    已办结算的前驱保留的 overpaid_out 是历史追溯，不是可再次分配的钱；退还单或结算抵扣流水
    是已消费的依据。续约转抵带 carry 后缀，不代表该合同已经办理退租。
    """
    idx = DepositIndex.build(db, for_leases=[lease])
    ids = [lease.id, *(prev.id for prev in idx.predecessors(lease.id))]
    settled = idx.refunded_leases | {lid for lid, amount in idx.consumed_by_lease.items() if amount > 0}
    # 押金为 0、多缴全抵欠缴时不生成退还单，也没有 dep-offset 流水。
    for (key,) in (
        db.query(PaymentRecord.idempotency_key)
        .join(Bill, Bill.id == PaymentRecord.bill_id)
        .filter(Bill.lease_id.in_(ids), PaymentRecord.idempotency_key.like(f"{OVERPAID_OFFSET_PREFIX}:%"))
    ):
        if len(key.split(":")) == 3:
            settled.add(offset_key_lease(key))
    rows = (
        db.query(Bill)
        .filter(Bill.lease_id.in_(ids), Bill.status != "voided")
        .order_by(Bill.id)
        .with_for_update()
        .all()
    )
    result = []
    for bill in rows:
        if bill.id in exclude_ids or bill.lease_id in settled:
            continue
        amount = q2((bill.detail or {}).get("overpaid_out") or 0) if isinstance(bill.detail, dict) else Decimal("0")
        if amount > 0:
            result.append((bill, amount))
    return result


def arrears(db: Session, lease: Lease, up_to_period: str) -> list[Bill]:
    """退租结算要从押金扣的全部欠缴，按账期先后排好（核销顺序：先老账、无账期的手工单最后）。

    = 本合同（周期单到退租账期）+ 续约链上每个前驱（周期单到各自有效期末，`arrears_period`）
    的未结清租客应付单；手工单不论账期（`arrears_clause`）。退租结算、预览、`offset_bills` /
    `manual_offset_bills` 都用这一份；自检第 7 项按同样的范围复核。
    """
    scopes = [(lease.id, up_to_period)] + [(prev.id, period) for prev, period in settlement_chain(db, lease)]
    return (
        db.query(Bill)
        .filter(or_(*[and_(Bill.lease_id == lid, *arrears_clause(p)) for lid, p in scopes]))
        .order_by(Bill.period.is_(None), Bill.period, Bill.due_date, Bill.id)
        .all()
    )


def is_manual(bill: Bill) -> bool:
    """欠缴里「手工开的单」：不是出账流程生成的周期单（D3 单独列出、醒目提示的那一类）。

    赔偿、其他、手工水费/电费、报修收费（赔偿类）都是；租金不是。
    """
    return bill.type not in bill_kind.BILLING_CYCLE_CODES


def compensation_charges(compensation: Decimal) -> Charges | None:
    """退租结算参数 compensation 落账成一张赔偿单的费用行项目；0 不开单。

    以前它只在退款算术里减一下：不计收入、不从在手押金扣、押金不够时差额也没有单据可追。
    现在开成一张普通的赔偿单（建单仍由 bill_service.create_bill 做，本模块不 import 它），
    排在欠缴之后一起走 `plan_offsets`：押金够就全额抵扣，不够的部分作为真实债务追缴。
    """
    compensation = q2(compensation or 0)
    if compensation <= 0:
        return None
    return Charges.single(bill_kind.COMPENSATION_CODE, compensation)


@dataclass
class Offset:
    bill: Bill
    amount: Decimal
    prefix: str  # DEPOSIT_OFFSET_PREFIX | OVERPAID_OFFSET_PREFIX


@dataclass
class OffsetPlan:
    offsets: list[Offset] = field(default_factory=list)
    from_deposit: Decimal = Decimal("0")
    from_overpaid: Decimal = Decimal("0")


def plan_offsets(bills: list[Bill], held: Decimal, tenant_overpaid: Decimal) -> OffsetPlan:
    """把押金（先）与多缴（后）按账单顺序分配到欠缴上。纯计算，不写库。

    先用押金：押金是负债，抵欠即转为收入；多缴本来就计过收入，挪去抵欠只是转账。
    这个顺序决定了台账（在手押金扣多少）与收入口径（哪些流水算新收入）。
    """
    plan = OffsetPlan()
    pools = [[DEPOSIT_OFFSET_PREFIX, q2(max(held, Decimal("0")))],
             [OVERPAID_OFFSET_PREFIX, q2(max(tenant_overpaid, Decimal("0")))]]
    for bill in bills:
        remaining = q2(Decimal(bill.amount_due) - Decimal(bill.amount_received))
        for pool in pools:
            if remaining <= 0:
                break
            take = min(remaining, pool[1])
            if take <= 0:
                continue
            plan.offsets.append(Offset(bill, take, pool[0]))
            pool[1] = q2(pool[1] - take)
            remaining = q2(remaining - take)
            if pool[0] == DEPOSIT_OFFSET_PREFIX:
                plan.from_deposit = q2(plan.from_deposit + take)
            else:
                plan.from_overpaid = q2(plan.from_overpaid + take)
    return plan


def apply_offsets(db: Session, lease: Lease, plan: OffsetPlan, operator_id: int, on: date) -> None:
    """把抵扣计划落成收款流水。**不提交**：调用方（退租结算）在同一事务里统一 commit。

    走 register_payment 而不是直接改 amount_received：已收 = 流水之和（自检第 2 项）、
    方向规则、行锁都在那里（ADR-0007）。
    """
    paid_at = datetime.combine(on, time(0, 0))
    for item in plan.offsets:
        label = "押金" if item.prefix == DEPOSIT_OFFSET_PREFIX else "多缴"
        payment_service.register_payment(
            db,
            bill_id=item.bill.id,
            amount=item.amount,
            pay_method=DEPOSIT_OFFSET_PAY_METHOD,
            paid_at=paid_at,
            operator_id=operator_id,
            direction="in",
            idempotency_key=offset_key(item.prefix, lease.id, item.bill.id),
            remark=f"退租结算：{label}抵扣欠缴",
            commit=False,
        )
        item.bill.remark = append_remark(item.bill.remark, f"退租{label}抵扣 {item.amount}")


def carry_overpaid(
    db: Session, *, src: Bill, dst: Bill, dst_lease: Lease, amount: Decimal, operator_id: int | None, remark: str
) -> None:
    """把来源单的多缴转抵到另一张单上（续约承接拆分到期月时用）。**不提交。**

    与退租时「多缴挪去抵欠」是同一种钱：最初收进来时已经计过收入，所以同样记 `ovp-offset`
    前缀的流水，收入口径（`income_flow_clause`）不重复计，账期口径算到被抵的账期。
    幂等键在退租抵扣的键后面加 `carry-来源单`：接续合同以后退租时多缴抵到同一张单，
    键 `ovp-offset:合同:账单` 不能和这一笔撞上，否则那笔抵扣会被当成重复请求静默跳过。
    """
    from ..utils.timez import now

    payment_service.register_payment(
        db,
        bill_id=dst.id,
        amount=amount,
        pay_method=DEPOSIT_OFFSET_PAY_METHOD,
        paid_at=now(),
        operator_id=operator_id,
        direction="in",
        idempotency_key=f"{offset_key(OVERPAID_OFFSET_PREFIX, dst_lease.id, dst.id)}:carry-{src.id}",
        remark=remark,
        commit=False,
    )


def offset_rows(plan: OffsetPlan) -> list[dict]:
    """抵扣计划按账单汇总成展示行：[{bill_id, bill_no, type, type_label, period, amount, manual}]。

    一张单可能先被押金、再被多缴抵扣，展示时合并成一行（amount = 本次抵扣合计）。
    `manual` = `is_manual`：退租预览与结果据此单独列出手工单（D3）。
    """
    rows: dict[int, dict] = {}
    for item in plan.offsets:
        bill = item.bill
        row = rows.get(bill.id)
        if row is None:
            row = rows[bill.id] = {
                "bill_id": bill.id,
                "bill_no": bill.bill_no,
                "type": bill.type,
                "type_label": bill_kind.label_of(bill),
                "period": bill.period,
                "amount": Decimal("0"),
                "manual": is_manual(bill),
            }
        row["amount"] = q2(row["amount"] + item.amount)
    return [{**r, "amount": float(r["amount"])} for r in rows.values()]


def _offset_sum(db: Session, prefix: str) -> Decimal:
    total = (
        db.query(func.coalesce(func.sum(PaymentRecord.amount), 0))
        .filter(PaymentRecord.idempotency_key.like(f"{prefix}:%"))
        .scalar()
    )
    return q2(total or 0)


# ---------------------------------------------------------------- 收入口径的押金修正
def income_flow_clause():
    """收款流水里算「新收入」的那部分：排除「多缴挪去抵欠」的转账流水。

    那笔钱最初收进来时已经计过一次收入（多缴的来源单），抵欠时再计就是同一笔钱算两遍。
    押金抵扣（dep-offset）照常计入：押金转成了租金/水电收入。
    """
    return or_(
        PaymentRecord.idempotency_key.is_(None),
        ~PaymentRecord.idempotency_key.like(f"{OVERPAID_OFFSET_PREFIX}:%"),
    )


def capped_received():
    """按账期统计「实收」时每张单的计入额：`least(已收, 应收)`。

    退租折算后租金单「已收 > 应收」，多出来的是要退给租客的多缴，不是这一期的收入。
    直接 sum(amount_received) 会让该账期回收率超过 100%。

    账期口径冲回多缴（E1）就靠这一个表达式：退租结算把多缴来源单的应收落到公平值、
    已收保持原值（多缴额记在来源单 meta `overpaid_out`），于是
    - 应收 = sum(amount_due) 已是公平值，**不要**再减 overpaid_out（会重复扣）；
    - 实收 = sum(least(已收, 应收)) 自动扣掉「将随押金退还的多缴」与「挪去抵欠的多缴」；
      挪去抵欠的那部分以 ovp-offset 流水记在被抵的单上，按账期算到被抵的账期，不重复计
      （SC-58：9 月 666.67 + 8 月 633.33 = 1300，与现金一致）。
    工作台 KPI / 院落行 / 近 6 月应收 vs 实收、收入报表 due / period_received、
    账单列表 summary 的经营已收都用它，不要再写 sum(amount_received)。
    """
    return func.least(Bill.amount_received, Bill.amount_due)


def overpaid_returned_by_period(db: Session, periods: list[str]) -> dict[str, Decimal]:
    """各账期（= 退租账期）随押金退还单退给租客的多缴合计。

    收付实现制的收入（按到账月）在退租当月把它扣回：钱进来时计过收入，退回去要冲掉。
    退款单开出即确认（不等房东实际付款）：从那一刻起它是欠租客的钱，不再是收入。
    """
    if not periods:
        return {}
    rows = (
        db.query(Bill.period, Bill.detail)
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided", Bill.period.in_(periods))
        .all()
    )
    result: dict[str, Decimal] = {}
    for period, detail in rows:
        over = settled_overpaid(detail)
        if over:
            result[period] = q2(result.get(period, Decimal("0")) + over)
    return result


# ---------------------------------------------------------------- 台账
def uncollected(db: Session) -> Decimal:
    """房屋押金应收未收的合计（押金单未结清部分）。押金口径归本模块，报表不在路由里自己求和（B-11）。"""
    return Decimal(
        db.query(func.coalesce(func.sum(Bill.amount_due - Bill.amount_received), 0))
        .filter(Bill.type == bill_kind.DEPOSIT_CODE, Bill.status.in_(("unpaid", "partial")))
        .scalar()
    )


def ledger(db: Session) -> dict:
    """押金台账：收取 / 退还 / 抵扣欠缴 / 在手，押金与多缴各自「已退 / 待退」。

    退款单是一次性开足的（押金 + 多缴），但允许部分退款，所以多缴要按收/欠比例摊到
    各自的部分。查询与分摊都在这里，调用方只拿结果——以前报表路由要自己拼那个四元组
    查询再喂进来，元组契约没写在任何地方。

    在手押金 = 收取 − 退还的押金部分 − 退租时抵扣欠缴的押金部分。少减最后一项，
    押金抵了欠租之后台账仍显示「押在手里」，工作台和报表都偏高。
    """
    collected = (
        db.query(func.coalesce(func.sum(Bill.amount_received), 0))
        .filter(Bill.type == bill_kind.DEPOSIT_CODE, Bill.status != "voided")
        .scalar()
    )
    rows = (
        db.query(Bill.status, Bill.amount_due, Bill.amount_received, Bill.detail)
        .filter(Bill.type.in_(bill_kind.REFUND_CODES), Bill.status != "voided")
        .all()
    )
    refunded_deposit = refunded_overpaid = Decimal("0")
    pending_deposit = pending_overpaid = Decimal("0")
    for _status, amount_due, amount_received, detail in rows:
        due = q2(amount_due or 0)
        received = q2(amount_received or 0)
        over = overpaid(detail)
        unpaid = q2(max(due - received, Decimal("0")))
        # 部分退款时，多缴按它在单据里的占比摊到已退 / 待退部分。**逐单先舍入到分再求和**
        # （T2u 待确认 7）：以前对全部退款单的未舍入比例先求和再舍入，与「逐单拆、逐单加」
        # 的口径（单据明细、人工对账）差 1 分。押金部分 = 金额 − 多缴部分，逐单精确到分。
        if received > 0:
            over_received = q2(min(over * received / due, over, received)) if due > 0 else Decimal("0")
            refunded_deposit += received - over_received
            refunded_overpaid += over_received
        if unpaid > 0:
            over_pending = q2(min(over * unpaid / due, unpaid)) if due > 0 else Decimal("0")
            pending_overpaid += over_pending
            pending_deposit += unpaid - over_pending
    collected = q2(collected or 0)
    applied = _offset_sum(db, DEPOSIT_OFFSET_PREFIX)
    return {
        "collected": collected,
        "refunded": q2(refunded_deposit),
        "refunded_overpaid": q2(refunded_overpaid),
        "applied": applied,
        # 多缴被抵用的合计：退租时挪去抵欠（ovp-offset）+ 退租后追加扣款动用（ovp-deduct）
        "applied_overpaid": q2(_offset_sum(db, OVERPAID_OFFSET_PREFIX) + _offset_sum(db, OVERPAID_DEDUCT_PREFIX)),
        "holding": q2(collected - q2(refunded_deposit) - applied),
        "pending_refund": q2(pending_deposit),
        "pending_overpaid": q2(pending_overpaid),
    }


# ---------------------------------------------------------------- 结算算术
def refund_chunks(charges: Charges) -> list[Charges]:
    """押金退还单按金额列上限（`limits.MONEY_MAX`）拆成几张（U-23）。

    应退 = 押金 + 多缴，两者各自不超过列宽，相加却可能超过：以前直接开一张单，DataError 500，
    合同永远退不了租。拆单后每张都是普通的押金退还单，台账与自检按合同汇总，口径不变。
    多缴（`detail.overpaid`）从最后一张往前分配，每张不超过该张金额：前面几张先退押金，
    与 `refund_plan` 里「押金先、多缴后」的口径一致。不超限时原样返回一张。
    """
    total = charges.total()
    if total <= MONEY_MAX:
        return [charges]
    amounts: list[Decimal] = []
    rest = total
    while rest > 0:
        part = min(rest, MONEY_MAX)
        amounts.append(part)
        rest = q2(rest - part)
    over_left = overpaid(charges.meta)
    metas: list[Decimal] = [Decimal("0")] * len(amounts)
    for i in range(len(amounts) - 1, -1, -1):
        take = min(amounts[i], over_left)
        metas[i] = take
        over_left = q2(over_left - take)
    chunks = []
    for amount, over in zip(amounts, metas):
        part = Charges.single(bill_kind.DEPOSIT_REFUND_CODE, amount)
        if over > 0:
            part.set_meta(overpaid=over)
        chunks.append(part)
    return chunks



def refund_plan(
    deposit: Decimal,
    unpaid_total: Decimal,
    compensation: Decimal,
    tenant_overpaid: Decimal,
    electric_deposit: Decimal = Decimal("0"),
) -> tuple[Decimal, Charges | None, str]:
    """退租该退多少：`(金额, 费用行项目或 None, 备注公式)`。

    公式是 **押金 − 欠缴 − 赔偿 + 多缴**，为负表示租客还需另付（不开单，写进提示）。

    欠缴（`unpaid_total`）已含退租前手工开的赔偿/其他等未收单（D3，见 `arrears_clause`）；
    `compensation` 只是结算参数里这次新开的那张赔偿单（`compensation_charges`），两者不重叠：
    新单建在取欠缴清单之后。它与欠缴一起按 `plan_offsets` 核销，这里的减项就是那张单的金额。

    多缴记进费用行项目的 meta 而不是倒算回押金：押金台账与自检都按「押金」和「多缴」
    分开取数，混在一行里就都取不到了（`overpaid` 读的就是这个 meta）。meta 记的是
    **这张单里实际退回的多缴**：欠缴与赔偿先扣押金，押金不够才动多缴（与 `plan_offsets`
    同一顺序），被扣掉的那部分多缴没有退给租客，不能算进「退回的多缴」。
    """
    compensation = q2(compensation or 0)
    refund = q2(deposit - unpaid_total - compensation + tenant_overpaid)
    if refund <= 0:
        return refund, None, ""

    # deposit 是押金合计（房屋 + 电费，ADR-0010）；electric_deposit 只用于备注里注明构成
    electric_deposit = q2(electric_deposit or 0)
    head = f"押金{deposit}" + (f"（含电费押金{electric_deposit}）" if electric_deposit > 0 else "")
    formula = f"{head} - 欠缴{unpaid_total} - 赔偿{compensation}"
    charges = Charges.single("deposit_refund", refund)
    if tenant_overpaid > 0:
        formula += f" + 多缴{tenant_overpaid}"
        deposit_part = q2(max(deposit - unpaid_total - compensation, Decimal("0")))
        returned_overpaid = q2(min(max(refund - deposit_part, Decimal("0")), tenant_overpaid))
        if returned_overpaid > 0:
            charges.set_meta(overpaid=returned_overpaid)
    return refund, charges, formula
