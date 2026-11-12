from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.errors import AppError, ROOM_NOT_FOUND, ROOM_NOT_RENTABLE, TENANT_BLACKLISTED, TENANT_NOT_FOUND
from app.services import lease_creation, locks


@pytest.mark.parametrize(
    ("changed_field", "changed_value", "error"),
    [("status", "disabled", ROOM_NOT_RENTABLE), ("is_blacklist", True, TENANT_BLACKLISTED)],
)
def test_signing_checks_current_values_after_lock(monkeypatch, changed_field, changed_value, error):
    room = SimpleNamespace(id=1, status="vacant")
    tenant = SimpleNamespace(id=2, is_blacklist=False)

    def lock_and_refresh(db, room_id, tenant_id):
        target = room if changed_field == "status" else tenant
        setattr(target, changed_field, changed_value)
        return room, tenant

    monkeypatch.setattr(lease_creation, "lock_for_signing", lock_and_refresh)
    monkeypatch.setattr(lease_creation, "find_overlaps", lambda *args: (_ for _ in ()).throw(AssertionError("stale validation")))
    with pytest.raises(AppError) as result:
        lease_creation.create_lease(
            MagicMock(), room=room, tenant=tenant, start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1), rent_price=Decimal("100"),
        )
    assert result.value.error == error


def test_signing_refreshes_tenant_with_row_lock(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(locks, "lock_room", lambda *args: object())
    monkeypatch.setattr(locks, "note", lambda *args: None)

    locks.lock_for_signing(db, 1, 2)

    db.query.return_value.filter.return_value.with_for_update.return_value.populate_existing.assert_called_once()


def test_force_signing_keeps_blacklist_exception_after_refresh(monkeypatch):
    room = SimpleNamespace(id=1, status="vacant")
    tenant = SimpleNamespace(id=2, is_blacklist=False)

    def lock_and_refresh(db, room_id, tenant_id):
        tenant.is_blacklist = True
        return room, tenant

    def reached_overlap_check(*args):
        raise RuntimeError("reached overlap check")

    monkeypatch.setattr(lease_creation, "lock_for_signing", lock_and_refresh)
    monkeypatch.setattr(lease_creation, "find_overlaps", reached_overlap_check)
    with pytest.raises(RuntimeError, match="reached overlap check"):
        lease_creation.create_lease(
            MagicMock(), room=room, tenant=tenant, start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1), rent_price=Decimal("100"), force=True,
        )


@pytest.mark.parametrize(("missing", "error"), [("room", ROOM_NOT_FOUND), ("tenant", TENANT_NOT_FOUND)])
def test_signing_rejects_deleted_objects_after_lock(monkeypatch, missing, error):
    room = SimpleNamespace(id=1, status="vacant")
    tenant = SimpleNamespace(id=2, is_blacklist=False)
    monkeypatch.setattr(
        lease_creation, "lock_for_signing",
        lambda *args: (None if missing == "room" else room, None if missing == "tenant" else tenant),
    )
    with pytest.raises(AppError) as result:
        lease_creation.create_lease(
            MagicMock(), room=room, tenant=tenant, start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1), rent_price=Decimal("100"),
        )
    assert result.value.error == error
