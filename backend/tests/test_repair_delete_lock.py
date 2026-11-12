from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.v1.repairs import delete_repair
from app.core.errors import AppError, REPAIR_HAS_BILL


def test_delete_checks_current_locked_repair_before_removing():
    db = MagicMock()
    db.get.return_value = SimpleNamespace(bill_id=None, order_no="old")
    db.query.return_value.filter.return_value.with_for_update.return_value.populate_existing.return_value.first.return_value = (
        SimpleNamespace(bill_id=42, order_no="current")
    )

    with pytest.raises(AppError) as result:
        delete_repair(1, MagicMock(), db, SimpleNamespace(id=1))

    assert result.value.error == REPAIR_HAS_BILL
    db.query.return_value.filter.return_value.with_for_update.assert_called_once()
    db.delete.assert_not_called()
