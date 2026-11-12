"""账单状态推进（services/bill_state）的纯规则：不碰数据库。"""
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.domain.charges import Charges
from app.models.models import Bill
from app.services import bill_state

T0 = datetime(2026, 9, 1, 10, 0, 0)
T1 = datetime(2026, 9, 20, 9, 30, 0)


def bill(due, received, status="unpaid", paid_at=None) -> Bill:
    b = Bill(type="rent", amount_due=Decimal(str(due)), amount_received=Decimal(str(received)),
             status=status, paid_at=paid_at)
    Charges.single("rent", Decimal(str(due))).apply_to(b)
    b.amount_received = Decimal(str(received))
    return b


@pytest.mark.parametrize(
    ("due", "received", "status"),
    [
        (1000, 1000, "paid"),
        (1000, 1200, "paid"),
        (1000, 300, "partial"),
        (1000, 0, "unpaid"),
        (0, 0, "paid"),  # 押金退还单改到 0：全部扣下，没有要退的钱
    ],
)
def test_settle_status_follows_received_against_due(due, received, status):
    b = bill(due, received)
    bill_state.settle(b, T1)
    assert b.status == status
    assert (b.paid_at is not None) == (status == "paid")


def test_settle_keeps_existing_paid_at_unless_restamped():
    b = bill(1000, 1000, status="paid", paid_at=T0)
    bill_state.settle(b, T1)
    assert b.paid_at == T0
    bill_state.settle(b, T1, restamp=True)
    assert b.paid_at == T1


def test_settle_back_to_partial_clears_paid_at():
    """A-15：从结清退回部分收款，结清时间一并清掉（以前水电改额时漏清）。"""
    b = bill(1000, 1000, status="paid", paid_at=T0)
    b.amount_due = Decimal("1200")
    bill_state.settle(b)
    assert (b.status, b.paid_at) == ("partial", None)


def test_settle_without_time_truncates_microseconds():
    b = bill(500, 500)
    bill_state.settle(b)
    assert b.paid_at.microsecond == 0


def test_reprice_keeping_overpaid_records_excess_and_settles():
    b = bill(1000, 1000, status="paid", paid_at=T0)
    out = bill_state.reprice_keeping_overpaid(b, Charges.single("rent", Decimal("600")), date(2026, 9, 15))
    assert out == Decimal("400.00")
    assert b.amount_due == Decimal("600.00")
    assert Charges.of(b).meta["overpaid_out"] == 400.0
    assert (b.status, b.paid_at) == ("paid", T0)


def test_reprice_keeping_overpaid_without_excess_moves_to_partial():
    b = bill(1000, 300, status="partial")
    out = bill_state.reprice_keeping_overpaid(b, Charges.single("rent", Decimal("800")))
    assert out == Decimal("0")
    assert "overpaid_out" not in Charges.of(b).meta
    assert (b.amount_due, b.status) == (Decimal("800.00"), "partial")


def test_cancel_remaining_keeps_prepaid_bill_settled_at_received():
    b = bill(1000, 300, status="partial")
    assert bill_state.cancel_remaining(None, b, date(2026, 8, 20), has_history=True) is True
    assert (b.amount_due, b.status, b.paid_at) == (Decimal("300.00"), "paid", date(2026, 8, 20))


def test_cancel_remaining_keeps_fully_refunded_bill_with_history():
    """收过又全退的单：已收 0 但有流水，保留原单与资金记录，应收归零结清。"""
    b = bill(1000, 0)
    assert bill_state.cancel_remaining(None, b, has_history=True) is True
    assert (b.amount_due, b.status) == (Decimal("0.00"), "paid")


def test_cancel_remaining_voids_untouched_bill():
    b = bill(1000, 0)
    assert bill_state.cancel_remaining(None, b, has_history=False) is False
    assert b.status == "voided"
