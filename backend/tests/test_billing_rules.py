"""账务规则的直接单测：不起服务、不连数据库、不建夹具。

改造前这些规则只能透过 HTTP 断言，代价有三个：
  · 一分钱的舍入错误断言不到（生产用 ROUND_HALF_UP，测试用 round() 的银行家舍入，
    只能写 abs(...) < 0.02 这样的容差）；
  · 测试被迫把公式抄一遍当期望值，测不出公式写错，只测得出「两处抄得不一样」；
  · 每条用例先花 0.8 秒重建一个世界。

这些函数只碰列属性、不碰 relationship，detached 的 ORM 实例就够——挡路的从来不是技术。
"""
from datetime import date
from decimal import Decimal

import pytest

from app.domain import bill_kind, occupancy, overdue
from app.domain.charges import Charges, q2
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease
from app.services import bill_service as rules


def lease(**over) -> Lease:
    """一份未入库的合同，只用来喂给纯函数。"""
    data = dict(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        rent_price=Decimal("3000"),
        payment_cycle="monthly",
        payment_day=1,
        fixed_fees=[],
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

    def test_month_diff(self):
        assert rules.month_diff("2026-01", "2026-04") == 3
        assert rules.month_diff("2026-12", "2027-01") == 1
        assert rules.month_diff("2026-06", "2026-06") == 0
        assert rules.month_diff("2026-06", "2026-01") == -5

    def test_period_range(self):
        assert rules.period_range("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
        assert rules.period_range("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))

    def test_occupied_days_in(self):
        assert rules.occupied_days_in("2026-03", date(2026, 3, 10), date(2026, 3, 20)) == (11, 31)
        assert rules.occupied_days_in("2026-03", date(2026, 1, 1), date(2026, 12, 31)) == (31, 31)
        assert rules.occupied_days_in("2026-03", date(2026, 5, 1), date(2026, 5, 9)) == (0, 31)


class TestPaymentCycle:
    @pytest.mark.parametrize("period,expected", [("2026-01", True), ("2026-02", False), ("2026-03", False), ("2026-04", True)])
    def test_quarterly_start_months(self, period, expected):
        assert rules.cycle_start_period(lease(payment_cycle="quarterly"), period) is expected

    def test_monthly_is_always_a_cycle_start(self):
        for m in ("2026-01", "2026-02", "2026-07"):
            assert rules.cycle_start_period(lease(), m) is True

    def test_anchor_follows_lease_start(self):
        l = lease(start_date=date(2026, 2, 10), payment_cycle="quarterly")
        assert rules.cycle_start_period(l, "2026-02") is True
        assert rules.cycle_start_period(l, "2026-05") is True
        assert rules.cycle_start_period(l, "2026-04") is False

    def test_before_lease_start_is_never_a_cycle_start(self):
        assert rules.cycle_start_period(lease(payment_cycle="quarterly"), "2025-10") is False

    def test_cycle_periods_truncated_at_lease_end(self):
        l = lease(payment_cycle="quarterly", end_date=date(2026, 11, 15))
        assert rules.cycle_periods(l, "2026-10") == ["2026-10", "2026-11"]

    def test_cycle_periods_full_quarter(self):
        assert rules.cycle_periods(lease(payment_cycle="quarterly"), "2026-04") == ["2026-04", "2026-05", "2026-06"]

    def test_yearly(self):
        l = lease(payment_cycle="yearly", end_date=date(2027, 12, 31))
        assert len(rules.cycle_periods(l, "2026-01")) == 12

    def test_only_monthly_rent_bill_carries_utility(self):
        """季付租金账单不承载水电——否则水费会被并进季度租金单，出账时又开一张。"""
        assert rules.rent_carries_utility(lease()) is True
        assert rules.rent_carries_utility(lease(payment_cycle="quarterly")) is False
        assert rules.rent_carries_utility(lease(payment_cycle="yearly")) is False


class TestFixedFees:
    def test_sums_items(self):
        l = lease(fixed_fees=[{"name": "网费", "amount": 50}, {"name": "垃圾清运", "amount": 10.5}])
        assert rules.fixed_fee_total(l) == Decimal("60.50")

    def test_empty_and_malformed(self):
        assert rules.fixed_fee_total(lease()) == Decimal("0")
        assert rules.fixed_fee_total(lease(fixed_fees=None)) == Decimal("0")
        assert rules.fixed_fee_total(lease(fixed_fees=[{"name": "坏数据"}, "不是字典", {"amount": "abc"}])) == Decimal("0")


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
        c = Charges({"rent": 1000}).adjust_total_to(1200)
        assert c.get("discount") == Decimal("200.00") and c.total() == Decimal("1200.00")

    def test_floor_protects_received_amount(self):
        b = bill(amount_received=Decimal("500"))
        total = Charges({"rent": 300}).apply_to(b, floor=b.amount_received)
        assert total == Decimal("500.00"), "已收 500 的账单，应收不能降到 500 以下"

    def test_meta_is_not_an_amount(self):
        c = Charges({"rent": 3000}, {"cycle_months": 3, "cycle_end": "2026-06"})
        assert c.total() == Decimal("3000.00")
        assert c.to_detail()["cycle_months"] == 3

    def test_of_falls_back_for_legacy_bills(self):
        """老账单可能没有明细，不能因此把总额算成 0。"""
        c = Charges.of(bill(type="other", detail=None, amount_due=Decimal("250")))
        assert c.total() == Decimal("250.00")

    def test_describe(self):
        assert Charges({"rent": 1000, "water": 90}).describe("月度账单：") == "月度账单：租金1000.00 + 水费90.00"

    def test_rejects_unknown_row(self):
        with pytest.raises(ValueError):
            Charges().set("不存在的费用", 100)


# ---------------- 收款拆分 ----------------
class TestSplitPayment:
    def test_partial_payment_splits_proportionally(self):
        rent, utility, other = rules.split_payment("rent", {"rent": 1000, "water": 90, "electric": 60}, 1150, 575)
        assert (rent, utility) == (500.0, 75.0)
        assert other == 0.0

    def test_full_payment(self):
        rent, utility, other = rules.split_payment("rent", {"rent": 1000, "water": 150}, 1150, 1150)
        assert (rent, utility, other) == (1000.0, 150.0, 0.0)

    def test_no_detail_falls_back_to_type(self):
        assert rules.split_payment("rent", None, 1000, 1000) == (1000.0, 0.0, 0.0)
        assert rules.split_payment("utility", None, 90, 90) == (0.0, 90.0, 0.0)
        assert rules.split_payment("compensation", None, 200, 200) == (0.0, 0.0, 200.0)


# ---------------- 账单类型语义 ----------------
class TestBillKind:
    def test_deposit_is_not_income(self):
        assert bill_kind.is_income("rent") is True
        assert bill_kind.is_income("utility") is True
        assert bill_kind.is_income("deposit") is False
        assert bill_kind.is_income("deposit_refund") is False

    def test_refund_direction(self):
        assert bill_kind.is_refund("deposit_refund") is True
        assert bill_kind.is_refund("deposit") is False

    def test_only_rent_and_utility_carry_utility(self):
        assert set(bill_kind.UTILITY_CARRIER_CODES) == {"rent", "utility"}

    def test_manual_whitelist_excludes_generated_kinds(self):
        for code in ("rent", "utility", "deposit", "deposit_refund"):
            assert code not in bill_kind.MANUAL_CODES

    def test_label_of_reflects_context(self):
        """同一个 rent 类型三种说法。改造前这段逻辑有两份副本，其中一份漏了周期分支。"""
        assert bill_kind.label_of(bill(detail={"rent": 1000})) == "租金"
        assert bill_kind.label_of(bill(detail={"rent": 1000, "water": 90})) == "租金+水电"
        assert bill_kind.label_of(bill(detail={"rent": 3000, "cycle_months": 3})) == "周期租金"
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

    def test_sql_clause_has_all_three_conditions(self):
        assert len(overdue.sql_clause(date(2026, 3, 10))) == 3


# ---------------- 时钟 ----------------
class TestClock:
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
        assert set(occupancy.DERIVED_STATUSES).isdisjoint(occupancy.MANUAL_STATUSES)
        for statuses in ([], ["pending"], ["active"], ["expired"]):
            assert occupancy.derive(statuses) in occupancy.DERIVED_STATUSES


# ---------------- 状态机（只需要一个日期，不需要全局时间） ----------------
class TestLeaseAdvance:
    """advance_lease_status 接受显式日期，可以直接喂任意一天。"""

    def test_signature_takes_explicit_date(self):
        from app.services.lease_lifecycle import advance_lease_status
        import inspect

        params = list(inspect.signature(advance_lease_status).parameters)
        assert params[:2] == ["db", "today_"]
