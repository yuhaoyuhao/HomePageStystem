from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.errors import AppError, BILL_VOID_HAS_PAYMENTS
from app.services import bill_service


def test_void_rejects_zero_balance_bill_with_payment_history(monkeypatch):
    bill = SimpleNamespace(id=1, type="rent", status="unpaid", amount_received=Decimal("0"),
                           amount_due=Decimal("100"), bill_no="ZD1", remark=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = (1,)
    monkeypatch.setattr(bill_service.locks, "lock_bill", lambda *_: bill)
    audit = MagicMock()
    monkeypatch.setattr(bill_service, "log_op", audit)

    with pytest.raises(AppError) as error:
        bill_service.void_bill(db, bill.id, operator_id=1, ip=None)

    assert error.value.error == BILL_VOID_HAS_PAYMENTS
    assert bill.status == "unpaid"
    audit.assert_not_called()


def test_void_allows_zero_balance_bill_without_payment_history(monkeypatch):
    bill = SimpleNamespace(id=2, type="rent", status="unpaid", amount_received=Decimal("0"),
                           amount_due=Decimal("100"), bill_no="ZD2", remark=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    monkeypatch.setattr(bill_service.locks, "lock_bill", lambda *_: bill)
    audit = MagicMock()
    monkeypatch.setattr(bill_service, "log_op", audit)

    result = bill_service.void_bill(db, bill.id, operator_id=1, ip=None)

    assert result is bill
    assert bill.status == "voided"
    audit.assert_called_once()
