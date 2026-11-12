from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from app.api.v1 import receipts
from app.core.errors import AppError
from app.core.database import get_db
from app.main import app


def test_issue_stores_the_public_snapshot_and_issue_time(monkeypatch):
    bill = SimpleNamespace(id=1, bill_no="ZD1", status="paid")
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    monkeypatch.setattr(receipts, "lock_bill", lambda _db, _bill_id: bill)
    monkeypatch.setattr(receipts, "_new_code", lambda _db: "receipt-code")
    monkeypatch.setattr(receipts, "_receipt_data", lambda _db, _bill, _payment_id: {"bill": {"bill_no": "ZD1"}})
    monkeypatch.setattr(receipts, "now", lambda: datetime(2026, 9, 29, 12, 34, 56))
    monkeypatch.setattr(receipts, "log_op", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(receipts, "client_ip", lambda _request: None)

    result = receipts.create_receipt(1, object(), None, db, SimpleNamespace(id=1))

    saved = db.add.call_args.args[0]
    assert result["data"]["code"] == "receipt-code"
    assert saved.snapshot == {
        "bill": {"bill_no": "ZD1"}, "snapshot_status": "issued",
        "generated_at": "2026-09-29 12:34:56", "today": "2026-09-29",
    }
    db.commit.assert_called_once()


def test_voided_bill_invalidates_even_an_issued_snapshot(monkeypatch):
    receipt = SimpleNamespace(bill_id=1, snapshot={"bill": {"bill_no": "ZD1"}})
    db = MagicMock()
    db.query.return_value.options.return_value.filter.return_value.first.return_value = SimpleNamespace(status="voided")
    monkeypatch.setattr(receipts, "_get_receipt", lambda _db, _code: receipt)

    with pytest.raises(AppError) as error:
        receipts.public_receipt("receipt-code", Response(), db)
    assert error.value.status_code == 404


def test_public_receipt_disables_caching(monkeypatch):
    receipt = SimpleNamespace(bill_id=1, snapshot={"bill": {"bill_no": "ZD1"}})
    db = MagicMock()
    db.query.return_value.options.return_value.filter.return_value.first.return_value = SimpleNamespace(status="paid")
    monkeypatch.setattr(receipts, "_get_receipt", lambda _db, _code: receipt)
    response = Response()

    assert receipts.public_receipt("receipt-code", response, db)["data"] == receipt.snapshot
    assert response.headers["Cache-Control"] == "no-store"


def test_missing_public_receipt_disables_caching(monkeypatch):
    def missing(_db, _code):
        raise AppError(404, "收据不存在或已失效", "receipt_not_found")

    monkeypatch.setattr(receipts, "_get_receipt", missing)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: object())
    response = TestClient(app).get("/api/v1/public/receipts/missing")
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


def test_issued_public_receipt_disables_caching_over_http(monkeypatch):
    db = MagicMock()
    db.query.return_value.options.return_value.filter.return_value.first.return_value = SimpleNamespace(status="paid")
    snapshot = {"bill": {"bill_no": "ZD1"}, "snapshot_status": "issued"}
    monkeypatch.setattr(receipts, "_get_receipt", lambda _db, _code: SimpleNamespace(bill_id=1, snapshot=snapshot))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    response = TestClient(app).get("/api/v1/public/receipts/issued")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["data"] == snapshot


def test_voided_public_receipt_disables_caching(monkeypatch):
    db = MagicMock()
    db.query.return_value.options.return_value.filter.return_value.first.return_value = SimpleNamespace(status="voided")
    monkeypatch.setattr(receipts, "_get_receipt", lambda _db, _code: SimpleNamespace(bill_id=1))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    response = TestClient(app).get("/api/v1/public/receipts/voided")
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


def test_failing_public_receipt_disables_caching(monkeypatch):
    def fail(_db, _code):
        raise RuntimeError("test failure")

    monkeypatch.setattr(receipts, "_get_receipt", fail)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: object())
    response = TestClient(app).get("/api/v1/public/receipts/failing")
    assert response.status_code == 500
    assert response.headers["Cache-Control"] == "no-store"


def test_public_receipt_dependency_failure_disables_caching(monkeypatch):
    def fail():
        raise RuntimeError("dependency failure")

    monkeypatch.setitem(app.dependency_overrides, get_db, fail)
    response = TestClient(app).get("/api/v1/public/receipts/failing")
    assert response.status_code == 500
    assert response.headers["Cache-Control"] == "no-store"
