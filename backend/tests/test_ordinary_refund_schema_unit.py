import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index

from app.models.models import PaymentRecord


def test_refund_link_is_nullable_indexed_and_shape_constrained():
    table = PaymentRecord.__table__
    assert table.c.refund_of_payment_id.nullable
    assert table.c.refund_effect.nullable
    assert any(
        isinstance(constraint, ForeignKeyConstraint)
        and [element.target_fullname for element in constraint.elements] == ["payment_record.id"]
        for constraint in table.constraints
    )
    assert any(isinstance(index, Index) and [column.name for column in index.columns] == ["refund_of_payment_id"]
               for index in table.indexes)
    shape = next(constraint for constraint in table.constraints
                 if isinstance(constraint, CheckConstraint) and constraint.name == "ck_payment_refund_shape")
    sql = str(shape.sqltext)
    for part in ("refund_of_payment_id", "refund_effect", "restore_due", "discount", "direction", "amount"):
        assert part in sql


def test_migration_refuses_to_remove_existing_refund_links(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0015_ordinary_refund_link.py"
    spec = importlib.util.spec_from_file_location("ordinary_refund_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    operations = MagicMock()
    monkeypatch.setattr(migration, "op", operations)
    with pytest.raises(RuntimeError, match="拒绝丢弃"):
        migration.downgrade()
    operations.get_bind.assert_not_called()
    operations.drop_constraint.assert_not_called()
    operations.drop_column.assert_not_called()


