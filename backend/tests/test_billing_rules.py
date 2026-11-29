"""账务规则的直接单测：不起服务、不连数据库、不建夹具。

改造前这些规则只能透过 HTTP 断言，代价有三个：
  · 一分钱的舍入错误断言不到（生产用 ROUND_HALF_UP，测试用 round() 的银行家舍入，
    只能写 abs(...) < 0.02 这样的容差）；
  · 测试被迫把公式抄一遍当期望值，测不出公式写错，只测得出「两处抄得不一样」；
  · 每条用例先花 0.8 秒重建一个世界。

这些函数只碰列属性、不碰 relationship，detached 的 ORM 实例就够——挡路的从来不是技术。
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Query

from app.domain import bill_kind, occupancy, overdue
from app.domain.charges import Charges, q2
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease
from app.domain import periods as rules
from app.services import income, overdue as overdue_sql, utility_billing
from app.services.bill_presentation import charge_lines, serialize_bill


def _compile(clause_or_stmt) -> str:
    """把 clause 或查询语句编译成 SQL 文本。

    断言 SQL 文本而不是条件个数或 SQLAlchemy 内部结构：条件个数会把「加了一个正当的
    条件」变成测试失败，而文本能看出 join 目标、比较方向、有没有漏掉某个列。
    """
    stmt = getattr(clause_or_stmt, "statement", clause_or_stmt)
    if isinstance(clause_or_stmt, (list, tuple)):
        from sqlalchemy import and_
        stmt = and_(*clause_or_stmt)
    return str(stmt.compile(compile_kwargs={"literal_binds": True}))


def lease(**over) -> Lease:
    """一份未入库的合同，只用来喂给纯函数。"""
    data = dict(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        rent_price=Decimal("3000"),
        payment_day=1,
        checkout_date=None,
    )
    data.update(over)
    return Lease(**data)


def bill(**over) -> Bill:
    data = dict(type="rent", status="unpaid", due_date=date(2026, 3, 1), amount_due=Decimal("100"), detail={})
    data.update(over)
    return Bill(**data)


# ---------------- 金额舍入 ----------------
class TestRounding:
    def test_half_up_not_bankers(self):
        """全系统金额舍入的唯一入口。Python 内建 round() 是银行家舍入，两者在 .5 上不一致。"""
        assert q2("0.005") == Decimal("0.01")
        assert q2("0.015") == Decimal("0.02")  # round(0.015, 2) 会给 0.01
        assert q2("2.675") == Decimal("2.68")  # round(2.675, 2) 会给 2.67
        assert q2("1.005") == Decimal("1.01")

    def test_keeps_two_decimals(self):
        assert q2(Decimal("1000") / 3) == Decimal("333.33")
        assert q2(0) == Decimal("0.00")
        assert q2("-10.005") == Decimal("-10.01")


# ---------------- 按天折算 ----------------
class TestProrate:
    def test_full_month_is_not_prorated(self):
        assert rules.prorate("3000", 31, 31) == Decimal("3000.00")
        assert rules.prorate("3000", 40, 31) == Decimal("3000.00")

    def test_partial_month(self):
        assert rules.prorate("3000", 15, 30) == Decimal("1500.00")
        assert rules.prorate("3100", 17, 31) == Decimal("1700.00")

    def test_zero_days(self):
        assert rules.prorate("3000", 0, 31) == Decimal("0")
        assert rules.prorate("3000", -3, 31) == Decimal("0")

    def test_rounds_to_cent(self):
        # 1000 × 17 / 31 = 548.387…，四舍五入到分
        assert rules.prorate("1000", 17, 31) == Decimal("548.39")


class TestMonthRent:
    def test_whole_month(self):
        assert rules.month_rent(lease(), "2026-06") == (Decimal("3000.00"), 30, 30)

    def test_first_month_starts_midway(self):
        l = lease(start_date=date(2026, 1, 15))
        amount, occupied, total = rules.month_rent(l, "2026-01")
        assert (occupied, total) == (17, 31)
        assert amount == Decimal("1645.16")  # 3000 × 17/31

    def test_last_month_uses_checkout_date(self):
        l = lease(checkout_date=date(2026, 6, 10))
        amount, occupied, total = rules.month_rent(l, "2026-06")
        assert (occupied, total) == (10, 30)
        assert amount == Decimal("1000.00")

    def test_period_outside_lease_is_zero(self):
        assert rules.month_rent(lease(), "2025-12")[0] == Decimal("0")
        assert rules.month_rent(lease(), "2027-01")[0] == Decimal("0")

    def test_february_leap_year(self):
        l = lease(start_date=date(2028, 2, 1), end_date=date(2028, 12, 31), rent_price=Decimal("2900"))
        assert rules.month_rent(l, "2028-02") == (Decimal("2900.00"), 29, 29)


# ---------------- 账期与付款周期 ----------------
class TestPeriods:
    def test_month_add_crosses_year(self):
        assert rules.month_add("2026-12", 1) == "2027-01"
        assert rules.month_add("2026-01", -1) == "2025-12"
        assert rules.month_add("2026-06", 12) == "2027-06"

    def test_period_range(self):
        assert rules.period_range("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
        assert rules.period_range("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))

    def test_occupied_days_in(self):
        assert rules.occupied_days_in("2026-03", date(2026, 3, 10), date(2026, 3, 20)) == (11, 31)
        assert rules.occupied_days_in("2026-03", date(2026, 1, 1), date(2026, 12, 31)) == (31, 31)
        assert rules.occupied_days_in("2026-03", date(2026, 5, 1), date(2026, 5, 9)) == (0, 31)


class TestSignableCycles:
    def test_only_monthly_is_signable(self):
        """决定 D1：平房只有月付。周期单代码已移除，入口校验读这一份。"""
        assert rules.SIGNABLE_CYCLES == ("monthly",)


# ---------------- 费用行项目 ----------------
class TestCharges:
    def test_total_is_the_sum(self):
        c = Charges({"rent": 1000, "water": 90, "electric": 60})
        assert c.total() == Decimal("1150.00")
        assert c.utility_total() == Decimal("150.00")

    def test_apply_to_writes_both_fields(self):
        b = bill()
        Charges({"rent": 1000, "water": 90}).apply_to(b)
        assert b.amount_due == Decimal("1090.00")
        assert b.detail == {"rent": 1000.0, "water": 90.0}

    def test_zero_rows_are_dropped(self):
        c = Charges({"rent": 1000, "water": 0})
        assert c.to_detail() == {"rent": 1000.0}

    def test_discount_survives_utility_recalc(self):
        """手工减免记成独立的 discount 行，抄表重算水电时不会被冲掉。"""
        c = Charges({"rent": 1000, "water": 90}).adjust_total_to(1000)
        assert c.get("discount") == Decimal("-90.00")
        c.set("water", 120)  # 重新抄表
        assert c.total() == Decimal("1030.00"), "减免应保留，只有水费变了"
        assert c.get("discount") == Decimal("-90.00")

    def test_adjust_total_up(self):
        # 规则变化（U-05，2026-10）：调高记 surcharge（调增）正数行，不再是正的 discount
        c = Charges({"rent": 1000}).adjust_total_to(1200)
        assert c.get("surcharge") == Decimal("200.00") and c.total() == Decimal("1200.00")
        assert c.get("discount") == Decimal("0")

    def test_floor_protects_received_amount(self):
        b = bill(amount_received=Decimal("500"))
        total = Charges({"rent": 300}).apply_to(b, floor=b.amount_received)
        assert total == Decimal("500.00"), "已收 500 的账单，应收不能降到 500 以下"

    def test_meta_is_not_an_amount(self):
        c = Charges({"rent": 3000}, {"overpaid_out": 120.5, "refund_bill_id": 7})
        assert c.total() == Decimal("3000.00")
        assert c.to_detail()["overpaid_out"] == 120.5

    def test_of_falls_back_for_legacy_bills(self):
        """老账单可能没有明细，不能因此把总额算成 0。"""
        c = Charges.of(bill(type="other", detail=None, amount_due=Decimal("250")))
        assert c.total() == Decimal("250.00")

    def test_describe(self):
        assert Charges({"rent": 1000, "water": 90}).describe("月度账单：") == "月度账单：租金1000.00 + 水费90.00"

    def test_rejects_unknown_row(self):
        with pytest.raises(ValueError):
            Charges().set("不存在的费用", 100)


class TestBillPresentation:
    def test_charge_lines_keep_negative_discount(self):
        b = bill(
            amount_due=Decimal("950"),
            detail={"rent": 1000, "water": 50, "discount": -100},
        )

        assert charge_lines(b) == [
            {"code": "rent", "label": "租金", "amount": 1000.0},
            {"code": "water", "label": "水费", "amount": 50.0},
            {"code": "discount", "label": "减免", "amount": -100.0},
        ]
        assert sum(row["amount"] for row in charge_lines(b)) == 950.0

    def test_no_detail_falls_back_to_bill_kind(self):
        # 历史/手工账单没有明细时，仍显示真实账单类型和 amount_due，不能退化成 other。
        b = bill(type="network", detail=None, amount_due=Decimal("88"))

        assert charge_lines(b) == [{"code": "network", "label": "网费", "amount": 88.0}]

    def test_bill_presentation_contains_direction_and_refund(self):
        b = bill(
            type="deposit_refund",
            detail={"deposit_refund": 300},
            amount_due=Decimal("300"),
            amount_received=Decimal("0"),
        )

        data = serialize_bill(b)
        assert data["direction"] == "out"
        assert data["is_refund"] is True
        assert data["charge_lines"] == [{"code": "deposit_refund", "label": "押金退还", "amount": 300.0}]


# ---------------- 收款拆分 ----------------
class TestSplitPayment:
    def test_partial_payment_splits_proportionally(self):
        rent, utility, other = income.split_payment("rent", {"rent": 1000, "water": 90, "electric": 60}, 1150, 575)
        assert (rent, utility) == (500.0, 75.0)
        assert other == 0.0

    def test_full_payment(self):
        rent, utility, other = income.split_payment("rent", {"rent": 1000, "water": 150}, 1150, 1150)
        assert (rent, utility, other) == (1000.0, 150.0, 0.0)

    def test_no_detail_falls_back_to_type(self):
        assert income.split_payment("rent", None, 1000, 1000) == (1000.0, 0.0, 0.0)
        assert income.split_payment("water", None, 90, 90) == (0.0, 90.0, 0.0)
        assert income.split_payment("compensation", None, 200, 200) == (0.0, 0.0, 200.0)


# ---------------- 账单类型语义 ----------------
class TestBillKind:
    def test_deposit_is_not_income(self):
        assert bill_kind.of("rent").counts_as_income is True
        assert bill_kind.of("water").counts_as_income is True
        assert bill_kind.of("deposit").counts_as_income is False
        assert bill_kind.of("deposit_refund").counts_as_income is False

    def test_refund_direction(self):
        assert bill_kind.is_refund("deposit_refund") is True
        assert bill_kind.is_refund("deposit") is False

    def test_only_rent_carries_utility(self):
        assert set(bill_kind.UTILITY_CARRIER_CODES) == {"rent"}

    def test_manual_whitelist_excludes_generated_kinds(self):
        for code in ("rent", "deposit", "deposit_refund"):
            assert code not in bill_kind.MANUAL_CODES

    def test_label_of_reflects_context(self):
        """同一个 rent 类型两种说法（含不含水电）。改造前这段逻辑有两份副本。"""
        assert bill_kind.label_of(bill(detail={"rent": 1000})) == "租金"
        assert bill_kind.label_of(bill(detail={"rent": 1000, "water": 90})) == "租金+水电"
        assert bill_kind.label_of(bill(type="deposit_refund", detail={})) == "押金退还"

    def test_unknown_code_degrades_gracefully(self):
        k = bill_kind.of("从未见过的类型")
        assert k.label == "从未见过的类型" and k.manually_creatable is False

    def test_meta_covers_every_code(self):
        assert {m["code"] for m in bill_kind.meta()} == set(bill_kind.ALL_CODES)


# ---------------- 逾期谓词 ----------------
class TestOverdue:
    def test_cutoff_applies_grace(self):
        assert overdue.cutoff(date(2026, 3, 10), 0) == date(2026, 3, 10)
        assert overdue.cutoff(date(2026, 3, 10), 5) == date(2026, 3, 5)

    def test_unsettled_and_past_due(self):
        limit = date(2026, 3, 10)
        assert overdue.is_overdue(bill(due_date=date(2026, 3, 1)), limit) is True
        assert overdue.is_overdue(bill(due_date=date(2026, 3, 10)), limit) is False
        assert overdue.is_overdue(bill(status="partial", due_date=date(2026, 3, 1)), limit) is True

    def test_settled_or_voided_is_never_overdue(self):
        limit = date(2026, 3, 10)
        assert overdue.is_overdue(bill(status="paid", due_date=date(2026, 1, 1)), limit) is False
        assert overdue.is_overdue(bill(status="voided", due_date=date(2026, 1, 1)), limit) is False

    def test_refund_bill_is_never_overdue(self):
        """押金退还是房东欠租客，不该出现在催缴列表里。"""
        assert overdue.is_overdue(bill(type="deposit_refund", due_date=date(2026, 1, 1)), date(2026, 3, 10)) is False

    def test_days_overdue_counts_grace_once(self):
        b = bill(due_date=date(2026, 3, 1))
        assert overdue.days_overdue(b, date(2026, 3, 11), 0) == 10
        assert overdue.days_overdue(b, date(2026, 3, 11), 5) == 5

    def test_sql_clause_covers_the_three_conditions(self):
        """三段口径各占一条：未结清、非退款单、已过应缴日加宽限。

        断言编译出来的 SQL 文本而不是条件个数。以前断言 `len(...) == 3`，那是把实现
        细节钉死：往 sql_clause 里再加一个条件就会让它红，而那不是 bug。
        """
        sql = _compile(overdue_sql.sql_clause(date(2026, 3, 10)))
        assert "bill.status IN" in sql
        assert "bill.type NOT IN" in sql
        assert "bill.due_date <" in sql

    def test_overdue_filter_carries_its_own_lease_join(self):
        """「逾期且仍可追缴」必须自带 join Lease。

        以前 join 写在 4 个调用点的查询里，漏掉不报错、只静默少算：Lease 列退化成
        NULL，`not_chased_clause` 的 or_ 恒真，于是「已退租不再追缴」那段形同虚设。
        join 现在归 overdue_filter，所以编译结果里必须有它。
        """
        sql = _compile(overdue_sql.overdue_filter(Query(Bill), date(2026, 3, 10)).statement)
        assert "JOIN lease" in sql
        assert "checkout_date" in sql

    def test_not_chased_and_after_checkout_are_complementary(self):
        """自检第 7 项（退租后残留未收）与「可追缴」必须严格互补，共用同一份定义。"""
        within = " ".join(str(c) for c in overdue_sql.not_chased_clause())
        after = " ".join(str(c) for c in overdue_sql.after_checkout_clause())
        # after 是 within 的取反：同一对 substr 比较，一边 <= 一边 >
        assert "<=" in within and ">" in after
        assert within.count("substr") == after.count("substr")


# ---------------- 时钟 ----------------
class TestClock:
    def test_aware_instant_crosses_business_midnight(self, monkeypatch):
        from app.core.config import settings

        monkeypatch.setattr(settings, "TIMEZONE", "Asia/Shanghai")
        instant = datetime(2026, 9, 30, 16, 30, tzinfo=timezone.utc)
        frozen = FrozenClock(instant)
        assert frozen.today() == date(2026, 10, 1)
        assert frozen.now().hour == 0
        assert frozen.now() == instant

    def test_frozen_clock_stays_put(self):
        c = FrozenClock(date(2026, 3, 15))
        assert c.today() == date(2026, 3, 15)
        assert c.today() == date(2026, 3, 15)

    def test_advance(self):
        c = FrozenClock(date(2026, 3, 15))
        assert c.advance(days=20).today() == date(2026, 4, 4)


# ---------------- 房间占用 ----------------
class TestOccupancy:
    """房态由合同派生。改造前 5 个写入点各自推导，漏改一处就长期错。"""

    def test_no_lease_is_vacant(self):
        assert occupancy.derive([]) == "vacant"
        assert occupancy.derive(["terminated", "terminated"]) == "vacant"

    def test_pending_only_is_booked(self):
        assert occupancy.derive(["pending"]) == "booked"
        assert occupancy.derive(["terminated", "pending"]) == "booked"

    def test_active_is_rented(self):
        assert occupancy.derive(["active"]) == "rented"
        assert occupancy.derive(["expiring"]) == "rented"

    def test_expired_still_occupies(self):
        """合同到期 ≠ 人搬走：没办退租之前房间仍算占用。"""
        assert occupancy.derive(["expired"]) == "rented"
        assert occupancy.derive(["terminated", "expired"]) == "rented"

    def test_live_lease_wins_over_pending(self):
        """在租 + 已签的下一份合同：仍然是在租，不是已预订。"""
        assert occupancy.derive(["active", "pending"]) == "rented"
        assert occupancy.derive(["expired", "pending"]) == "rented"

    def test_manual_statuses_are_not_derived(self):
        """维修中 / 停用是人工意图，不在派生结果里——合同覆盖不了它们。"""
        derived = {"vacant", "booked", "rented"}
        assert derived.isdisjoint(occupancy.MANUAL_STATUSES)
        for statuses in ([], ["pending"], ["active"], ["expired"]):
            assert occupancy.derive(statuses) in derived


# ---------------- 状态机（只需要一个日期，不需要全局时间） ----------------
class TestLeaseAdvance:
    """advance_lease_status 接受显式日期，可以直接喂任意一天。"""

    def test_signature_takes_explicit_date(self):
        from app.services.lease_lifecycle import advance_lease_status
        import inspect

        params = list(inspect.signature(advance_lease_status).parameters)
        assert params[:2] == ["db", "today_"]


def test_split_payment_allocates_discount_to_rent():
    """收款分摊必须把 discount（减免）摊进各桶，三桶之和恒等于这笔收款。

    discount 是 ADR-0002 规定的独立负值行（减免不倒算回 rent），退租折算与手工
    改额都会留下它。只按 `rent × 收款/应收` 分摊会把减免后的租金记成原租金：
    交 500、折算后应收 500、detail={rent:1000, discount:-500} 时收入会记成 1000，
    虚增到账款的 2 倍。
    """
    rent, utility, other = income.split_payment(
        "rent", {"rent": 1000.0, "discount": -500.0}, Decimal("500.00"), Decimal("500.00")
    )
    assert (rent, utility, other) == (500.0, 0.0, 0.0)
    assert q2(rent + utility + other) == Decimal("500.00")

    # 手工改应收：1000 改 800、租客付 800
    assert income.split_payment(
        "rent", {"rent": 1000.0, "discount": -200.0}, Decimal("800.00"), Decimal("800.00")
    ) == (800.0, 0.0, 0.0)

    # 无 discount 时保持原口径；部分收款按比例拆到租金与水电
    assert income.split_payment(
        "rent", {"rent": 1000.0}, Decimal("1000.00"), Decimal("1000.00")
    ) == (1000.0, 0.0, 0.0)
    rent, utility, other = income.split_payment(
        "rent", {"rent": 1000.0, "water": 100.0}, Decimal("1100.00"), Decimal("550.00")
    )
    assert (rent, utility) == (500.0, 50.0)
    assert q2(rent + utility + other) == Decimal("550.00")

    # 减免也摊到水电上（按正额行占比），三桶仍然自洽：综合单 租金 300 + 水费 100、减免 -100
    rent, utility, other = income.split_payment(
        "rent", {"rent": 300.0, "water": 100.0, "discount": -100.0},
        Decimal("300.00"), Decimal("300.00"),
    )
    assert q2(rent + utility + other) == Decimal("300.00")
    assert utility == 75.0  # 减免 100 由正额 400 按占比承担，水电 100 → 75


def test_q2_accepts_float_midpoint_as_half_up():
    """q2 是全项目金额的公共入口：float 入参的中值也要四舍五入，不能掉到下侧。

    2.675 的 double 精确值落在 2.67499999…，直接 Decimal(float) 会 quantize 成 2.67，
    走字符串才是 2.68。金额主路径都是 Decimal，但 detail 读回与调用方计算可能是
    float——公共入口的语义不能随入参类型漂移。
    """
    assert q2(2.675) == q2(Decimal("2.675")) == Decimal("2.68")
    assert q2(0.125) == Decimal("0.13")
    assert q2(4.005) == Decimal("4.01")
    assert q2(Decimal("2.675")) == Decimal("2.68")


def test_unit_price_distinguishes_zero_from_inherit():
    """房间单价 0 是有效值（这间房水电免费），只有 None 才继承院落默认价。

    `room.water_price or courtyard.water_price` 把 0 当成「没填」——房间级免费
    水价永远算不出来，实际按院落价收费，账单和自检都看不出异常。
    """
    room = SimpleNamespace(
        water_price=Decimal("0.00"), electric_price=None,
        courtyard=SimpleNamespace(water_price=Decimal("5.00"), electric_price=Decimal("1.50")),
    )
    assert utility_billing.unit_price(room, "water") == Decimal("0.00"), "0 是有效单价，不能回退到院落价"
    assert utility_billing.unit_price(room, "electric") == Decimal("1.50"), "None 才继承院落默认价"
    room.water_price = Decimal("3.20")
    assert utility_billing.unit_price(room, "water") == Decimal("3.20")
