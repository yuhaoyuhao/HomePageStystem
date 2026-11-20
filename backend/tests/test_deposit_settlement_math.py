"""押金结算的纯算术（services/deposit_settlement）：不碰数据库。

以前这些函数只被 HTTP + MySQL 的流程用例间接覆盖；「押金先、多缴后」的顺序在四处各写一份。
现在顺序只在 `deposit_first`，这里直接钉住它和用它的三个函数。
"""
from decimal import Decimal

import pytest

from app.domain.charges import Charges
from app.domain.limits import MONEY_MAX
from app.domain.ledger_keys import DEPOSIT_OFFSET_PREFIX, OVERPAID_OFFSET_PREFIX
from app.models.models import Bill
from app.services import deposit_settlement as ds
from app.services import ledger

D = Decimal


@pytest.mark.parametrize(
    ("amount", "deposit", "expected"),
    [
        ("300", "1000", ("300.00", "0.00")),
        ("1000", "1000", ("1000.00", "0.00")),
        ("1300", "1000", ("1000.00", "300.00")),
        ("200", "0", ("0.00", "200.00")),
        ("200", "-50", ("0.00", "200.00")),  # 押金池不会是负数：按 0 处理
        ("-10", "1000", ("0.00", "0.00")),
    ],
)
def test_deposit_first_takes_deposit_before_overpaid(amount, deposit, expected):
    assert ds.deposit_first(D(amount), D(deposit)) == tuple(map(D, expected))


def _bill(bill_id, due, received="0"):
    return Bill(id=bill_id, amount_due=D(due), amount_received=D(received))


def test_plan_offsets_spends_deposit_then_overpaid_across_bills():
    bills = [_bill(1, "800"), _bill(2, "500", "100"), _bill(3, "300")]
    plan = ds.plan_offsets(bills, held=D("1000"), tenant_overpaid=D("250"))
    got = [(o.bill.id, o.amount, o.kind) for o in plan.offsets]
    assert got == [
        (1, D("800.00"), ledger.DEPOSIT),
        (2, D("200.00"), ledger.DEPOSIT),
        (2, D("200.00"), ledger.OVERPAID),
        (3, D("50.00"), ledger.OVERPAID),
    ]
    # 流水类型 → 幂等键前缀：押金抵扣与多缴挪抵的键不能撞在一起
    assert ledger.key_prefix(ledger.DEPOSIT) == DEPOSIT_OFFSET_PREFIX
    assert ledger.key_prefix(ledger.OVERPAID) == OVERPAID_OFFSET_PREFIX
    assert (plan.from_deposit, plan.from_overpaid) == (D("1000.00"), D("250.00"))


def test_plan_offsets_skips_settled_bills_and_stops_when_pools_run_dry():
    bills = [_bill(1, "500", "500"), _bill(2, "400"), _bill(3, "400")]
    plan = ds.plan_offsets(bills, held=D("300"), tenant_overpaid=D("0"))
    assert [(o.bill.id, o.amount) for o in plan.offsets] == [(2, D("300.00"))]


def test_refund_plan_returns_only_unused_overpaid_in_meta():
    # 押金 1000，欠缴 1200：押金扣光，多缴 500 里动用 200，退回 300
    refund, charges, formula = ds.refund_plan(D("1000"), D("1200"), D("0"), D("500"))
    assert refund == D("300.00")
    assert ds.overpaid(charges.meta) == D("300.00")
    assert formula == "押金1000 - 欠缴1200 - 赔偿0.00 + 多缴500"


def test_refund_plan_keeps_all_overpaid_when_deposit_covers_arrears():
    refund, charges, _ = ds.refund_plan(D("1000"), D("400"), D("100"), D("250"))
    assert refund == D("750.00")
    assert ds.overpaid(charges.meta) == D("250.00")


def test_refund_plan_negative_means_tenant_still_owes():
    refund, charges, formula = ds.refund_plan(D("500"), D("800"), D("0"), D("0"))
    assert (refund, charges, formula) == (D("-300.00"), None, "")


def test_refund_chunks_split_over_money_max_with_overpaid_on_last_chunk():
    total = MONEY_MAX + D("1000")
    charges = Charges.single("deposit_refund", total).set_meta(overpaid=D("1500"))
    chunks = ds.refund_chunks(charges)
    assert [c.total() for c in chunks] == [MONEY_MAX, D("1000.00")]
    assert [ds.overpaid(c.meta) for c in chunks] == [D("500.00"), D("1000.00")]


def test_refund_chunks_under_limit_returns_same_charges():
    charges = Charges.single("deposit_refund", D("800"))
    assert ds.refund_chunks(charges) == [charges]
