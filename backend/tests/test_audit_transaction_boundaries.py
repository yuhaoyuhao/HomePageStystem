from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.v1 import bills, imports, repairs
from app.api.router import api_router
from app.core.deps import sync_state
from app.services import bill_service


def test_import_does_not_commit_before_audit():
    db = MagicMock()
    imports._commit_with_row_level_fallback(db, [], lambda db, rows: ([], []), lambda items: [])
    db.commit.assert_not_called()
    db.flush.assert_called_once()


def test_generate_does_not_commit_when_caller_owns_transaction(monkeypatch):
    db = MagicMock()
    db.query.return_value.filter.return_value.with_entities.return_value.distinct.return_value.order_by.return_value = []
    monkeypatch.setattr(bill_service.locks, "lock_rooms", lambda *args: None)
    locked = MagicMock()
    locked.populate_existing.return_value.all.return_value = []
    monkeypatch.setattr(bill_service.locks, "for_update", lambda *args, **kwargs: locked)

    bill_service.generate_bills(db, "2026-09", commit=False)

    db.commit.assert_not_called()


def test_create_repair_does_not_commit_when_audit_fails(monkeypatch):
    db = MagicMock()
    db.get.return_value = SimpleNamespace(id=1, room_no="A1")
    monkeypatch.setattr(repairs.occupancy_service, "current_leases", lambda *args: {})
    monkeypatch.setattr(repairs, "next_no", lambda *args: "BX1")
    monkeypatch.setattr(repairs, "client_ip", lambda request: "127.0.0.1")

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit failed")

    monkeypatch.setattr(repairs, "log_op", fail_audit)
    body = SimpleNamespace(room_id=1, category="other", title="test", description=None, images=[], reporter=None)
    with pytest.raises(RuntimeError, match="audit failed"):
        repairs.create_repair(body, MagicMock(), db, SimpleNamespace(id=1))
    db.commit.assert_not_called()


def test_generate_route_does_not_commit_state_via_router_dependency():
    included = next(route for route in api_router.routes if route.original_router is bills.generate_router)
    assert all(dependency.dependency is not sync_state for dependency in included.include_context.dependencies)
