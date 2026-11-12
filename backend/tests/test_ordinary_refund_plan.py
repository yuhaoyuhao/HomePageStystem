from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.domain.charges import Charges
from app.services.income import split_payment
from app.services.lease_checkout import _carried_adjustments, _unpaid_without_payment_history
from app.services.ordinary_refund import plan_refund


def test_restore_due_keeps_charges_and_reopens_receivable():
    original = Charges({"rent": 100, "water": 100})
    plan = plan_refund(original, received=Decimal("150"), original_amount=Decimal("100"),
                       already_refunded=Decimal("20"), amount=Decimal("30"), effect="restore_due")
    assert plan.amount == Decimal("30.00")
    assert plan.received == Decimal("120.00")
    assert plan.charges.total() == Decimal("200.00")
    assert original.total() == Decimal("200.00")


def test_waiver_decreases_due_and_received_without_rewriting_original_lines():
    original = Charges({"rent": 100, "water": 100})
    plan = plan_refund(original, received=Decimal("150"), original_amount=Decimal("100"),
                       already_refunded=Decimal("20"), amount=Decimal("30"), effect="discount")
    assert plan.received == Decimal("120.00")
    assert plan.charges.total() == Decimal("170.00")
    assert plan.charges.get("rent") == Decimal("100.00")
    assert plan.charges.get("water") == Decimal("100.00")
    assert plan.charges.get("refund_discount") == Decimal("-30.00")
    assert original.total() == Decimal("200.00")


def test_refund_waiver_preserves_existing_adjustments_across_repeated_refunds():
    original = Charges({"rent": 100, "surcharge": 30}, {"overpaid_out": 5})
    first = plan_refund(original, received=Decimal("130"), original_amount=Decimal("130"),
                        already_refunded=Decimal("0"), amount=Decimal("20"), effect="discount")
    second = plan_refund(first.charges, received=first.received, original_amount=Decimal("130"),
                         already_refunded=Decimal("20"), amount=Decimal("10"), effect="discount")
    assert original.items() == {"rent": Decimal("100.00"), "surcharge": Decimal("30.00")}
    assert second.charges.get("surcharge") == Decimal("30.00")
    assert second.charges.get("refund_discount") == Decimal("-30.00")
    assert second.charges.meta == {"overpaid_out": 5}
    assert second.charges.total() == Decimal("100.00")


def test_refund_waiver_is_included_in_income_split():
    assert split_payment("rent", {"rent": 100, "water": 100, "refund_discount": -20},
                         180, 180) == (90.0, 90.0, 0.0)


@pytest.mark.parametrize("amount,expected", [
    ("0.01", (0.01, 0.0, 0.0)),
    ("-0.01", (-0.01, 0.0, 0.0)),
])
def test_refund_waiver_does_not_create_opposite_sign_rounding_bucket(amount, expected):
    detail = {"rent": "0.01", "water": "0.01", "refund_discount": "-0.01"}
    before = "0.01" if amount.startswith("-") else "0"
    assert split_payment("rent", detail, "0.01", amount, received_before=before) == expected


def test_small_discounted_allocations_stay_nonnegative_and_conserve_cents():
    for rent in range(1, 7):
        for water in range(1, 7):
            for other in range(0, 4):
                for discount in range(0, rent + water + other):
                    due = rent + water + other - discount
                    detail = {
                        "rent": Decimal(rent) / 100,
                        "water": Decimal(water) / 100,
                        "other": Decimal(other) / 100,
                        "refund_discount": -Decimal(discount) / 100,
                    }
                    for amount in range(1, due + 1):
                        value = Decimal(amount) / 100
                        parts = tuple(Decimal(str(part)) for part in split_payment(
                            "rent", detail, Decimal(due) / 100, value,
                        ))
                        assert min(parts) >= 0, (detail, value, parts)
                        assert sum(parts) == value, (detail, value, parts)


def test_multiple_payments_and_full_reversal_cancel_each_bucket():
    detail = {"rent": "0.01", "water": "0.01"}
    first = split_payment("rent", detail, "0.02", "0.01", received_before="0")
    second = split_payment("rent", detail, "0.02", "0.01", received_before="0.01")
    reversal = split_payment("rent", detail, "0.02", "-0.02", received_before="0.02")
    assert tuple(sum(Decimal(str(row[index])) for row in (first, second, reversal))
                 for index in range(3)) == (Decimal("0"), Decimal("0"), Decimal("0"))


def test_refund_allocations_conserve_each_bucket_across_partial_refunds():
    from app.services.ordinary_refund import allocate_refund_buckets

    remaining = {"rent": Decimal("0.01"), "utility": Decimal("0.01"), "other": Decimal("0.01")}
    returned = {key: Decimal("0") for key in remaining}
    for _ in range(3):
        allocation = allocate_refund_buckets(remaining, Decimal("0.01"))
        assert sum(allocation.values()) == Decimal("0.01")
        assert all(Decimal("0") <= allocation[key] <= remaining[key] for key in remaining)
        for key in remaining:
            remaining[key] -= allocation[key]
            returned[key] += allocation[key]
    assert returned == {key: Decimal("0.01") for key in remaining}
    assert all(value == 0 for value in remaining.values())


def test_refund_allocation_uses_stable_remainders_and_does_not_mutate_source():
    from app.services.ordinary_refund import allocate_refund_buckets

    remaining = {"rent": Decimal("2.00"), "utility": Decimal("1.00"), "other": Decimal("0")}
    assert allocate_refund_buckets(remaining, Decimal("0.02")) == {
        "rent": Decimal("0.01"), "utility": Decimal("0.01"), "other": Decimal("0.00"),
    }
    assert remaining == {"rent": Decimal("2.00"), "utility": Decimal("1.00"), "other": Decimal("0")}


def test_refund_allocation_conserves_all_small_bucket_combinations():
    from app.services.ordinary_refund import allocate_refund_buckets

    for rent in range(6):
        for utility in range(6):
            for other in range(6):
                remaining = {"rent": Decimal(rent) / 100, "utility": Decimal(utility) / 100,
                             "other": Decimal(other) / 100}
                for cents in range(1, rent + utility + other + 1):
                    amount = Decimal(cents) / 100
                    allocation = allocate_refund_buckets(remaining, amount)
                    assert sum(allocation.values()) == amount
                    assert all(0 <= allocation[key] <= remaining[key] for key in remaining)


def test_refund_allocation_is_exact_with_low_decimal_precision():
    from decimal import localcontext
    from app.services.ordinary_refund import allocate_refund_buckets

    with localcontext() as context:
        context.prec = 2
        assert allocate_refund_buckets(
            {"rent": Decimal("9.99"), "utility": Decimal("0"), "other": Decimal("0")},
            Decimal("9.99"),
        ) == {"rent": Decimal("9.99"), "utility": Decimal("0"), "other": Decimal("0")}


def test_refund_allocation_ties_follow_bucket_order():
    from app.services.ordinary_refund import allocate_refund_buckets

    assert allocate_refund_buckets(
        {"rent": Decimal("0.01"), "utility": Decimal("0.01"), "other": Decimal("0.01")},
        Decimal("0.01"),
    ) == {"rent": Decimal("0.01"), "utility": Decimal("0"), "other": Decimal("0")}


@pytest.mark.parametrize("remaining, amount", [
    ({"rent": Decimal("0.01"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0.02")),
    ({"rent": Decimal("-0.01"), "utility": Decimal("0.02"), "other": Decimal("0")}, Decimal("0.01")),
    ({"rent": Decimal("0.01"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0")),
    ({"rent": Decimal("0.015"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0.01")),
    ({"rent": Decimal("0.010000000000000000000000000001"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0.01")),
    ({"rent": Decimal("NaN"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0.01")),
    ({"rent": Decimal("0.01"), "utility": Decimal("0"), "other": Decimal("0")}, Decimal("0.001")),
    ({"rent": Decimal("0.01"), "utility": Decimal("0")}, Decimal("0.01")),
])
def test_refund_allocation_rejects_unverifiable_balances(remaining, amount):
    from app.services.ordinary_refund import allocate_refund_buckets

    with pytest.raises(ValueError):
        allocate_refund_buckets(remaining, amount)


def test_checkout_keeps_full_refund_discount_when_rebuilding_rent_lines():
    original = Charges({"rent": 100, "refund_discount": -20})
    carried = _carried_adjustments(original, Decimal("50"), Decimal("80"))
    assert carried["refund_discount"] == Decimal("-20.00")


def test_fully_refunded_unpaid_bill_with_history_must_not_be_replaced():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = (1,)
    bill = SimpleNamespace(id=2, status="unpaid", amount_received=Decimal("0.00"))
    assert not _unpaid_without_payment_history(db, bill)


def test_existing_waiver_and_later_manual_adjustment_keep_refund_waiver():
    original = Charges({"rent": 100, "discount": -10})
    plan = plan_refund(original, received=Decimal("90"), original_amount=Decimal("90"),
                       already_refunded=Decimal("0"), amount=Decimal("20"), effect="discount")
    assert plan.charges.get("discount") == Decimal("-10.00")
    assert plan.charges.get("refund_discount") == Decimal("-20.00")
    plan.charges.adjust_total_to(80)
    assert plan.charges.get("refund_discount") == Decimal("-20.00")
    assert plan.charges.total() == Decimal("80.00")


def test_restore_due_distinguishes_returned_overpayment_from_reopened_debt():
    plan = plan_refund(Charges({"rent": 100}), received=Decimal("130"),
                       original_amount=Decimal("130"), already_refunded=Decimal("0"),
                       amount=Decimal("50"), effect="restore_due")
    assert plan.overpayment_reduction == Decimal("30.00")
    assert plan.receivable_increase == Decimal("20.00")
    assert plan.received == Decimal("80.00")


def test_discount_refund_does_not_create_debt_or_consume_overpayment():
    plan = plan_refund(Charges({"rent": 100}), received=Decimal("130"),
                       original_amount=Decimal("130"), already_refunded=Decimal("0"),
                       amount=Decimal("50"), effect="discount")
    assert plan.overpayment_reduction == Decimal("0.00")
    assert plan.receivable_increase == Decimal("0.00")
    assert plan.received == Decimal("80.00")
    assert plan.charges.total() == Decimal("50.00")


@pytest.mark.parametrize("amount,already_refunded,received,effect", [
    ("0", "0", "100", "restore_due"),
    ("80.01", "20", "100", "restore_due"),
    ("40", "0", "30", "restore_due"),
    ("1", "0", "100", "unknown"),
])
def test_refund_rejects_invalid_amount_or_effect(amount, already_refunded, received, effect):
    with pytest.raises(ValueError):
        plan_refund(Charges({"rent": 100}), received=Decimal(received), original_amount=Decimal("100"),
                    already_refunded=Decimal(already_refunded), amount=Decimal(amount), effect=effect)
