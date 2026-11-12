from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.services import deposit_settlement


@pytest.mark.parametrize(
    ("due", "received", "overpaid", "expected_refunded_overpaid"),
    [
        ("0.02", "0.01", "0.01", "0.01"),
        ("0.03", "0.01", "0.02", "0.01"),
        ("0.03", "0.02", "0.01", "0.01"),
        ("1.00", "0.00", "0.37", "0.00"),
        ("1.00", "1.00", "0.37", "0.37"),
    ],
)
def test_ledger_refund_split_conserves_each_category(due, received, overpaid, expected_refunded_overpaid):
    due = Decimal(due)
    received = Decimal(received)
    overpaid = Decimal(overpaid)
    db = MagicMock()
    query = db.query.return_value.filter.return_value
    query.scalar.return_value = Decimal("0")
    query.all.return_value = [("partial", due, received, {"overpaid": str(overpaid)})]

    result = deposit_settlement.ledger(db)

    assert result["refunded_overpaid"] == Decimal(expected_refunded_overpaid)
    assert result["refunded_overpaid"] + result["pending_overpaid"] == overpaid
    assert result["refunded"] + result["pending_refund"] == due - overpaid
    assert result["refunded"] + result["refunded_overpaid"] == received
    assert result["pending_refund"] + result["pending_overpaid"] == due - received
