"""收退款幂等键并发与账单锁刷新回归。"""
import threading
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from conftest import TODAY, bills_of, travel_to
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models.models import Bill, OperationLog, PaymentRecord
from app.services.locks import lock_bill
from app.services.payment_service import register_payment


API = "/api/v1"


def _lease(client, admin, base_data, *, deposit="0"):
    response = client.post(
        f"{API}/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"],
            "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=40)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000",
            "deposit": deposit,
            "electric_deposit": "0",
            "payment_cycle": "monthly",
            "payment_day": 1,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _generate_current(client, admin):
    response = client.post(
        f"{API}/bills/generate",
        headers=admin,
        json={"period": TODAY.strftime("%Y-%m")},
    )
    assert response.status_code == 200, response.text


def _rent_bill(client, admin, lease_id):
    bills = [
        bill
        for bill in bills_of(client, admin, lease_id)
        if bill["type"] == "rent" and bill["period"] == TODAY.strftime("%Y-%m") and bill["status"] != "voided"
    ]
    assert len(bills) == 1, bills
    return bills[0]


def _run_two_requests(worker):
    barrier = threading.Barrier(2)
    outcomes = []
    errors = []

    def run():
        try:
            barrier.wait(timeout=10)
            outcomes.append(worker())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "并发请求未在 60 秒内结束"
    assert not errors, [f"{type(error).__name__}: {error}" for error in errors]
    return outcomes


def test_concurrent_same_key_partial_payment_is_one_record_and_one_audit(client, admin, base_data):
    lease = _lease(client, admin, base_data)
    _generate_current(client, admin)
    bill = _rent_bill(client, admin, lease["id"])
    key = "concurrent-partial-payment-500"

    outcomes = _run_two_requests(
        lambda: client.post(
            f"{API}/bills/{bill['id']}/pay",
            headers=admin,
            json={"amount": "500", "pay_method": "cash", "idempotency_key": key},
        )
    )

    assert sorted(response.status_code for response in outcomes) == [200, 200]
    data = [response.json()["data"] for response in outcomes]
    assert sum(bool(item.get("duplicated")) for item in data) == 1
    assert data[0]["payment"]["id"] == data[1]["payment"]["id"]

    with SessionLocal() as db:
        stored_bill = db.get(Bill, bill["id"])
        records = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == key).all()
        audits = db.query(OperationLog).filter(
            OperationLog.module == "收款",
            OperationLog.action == "登记收款",
            OperationLog.detail["bill_no"].as_string() == bill["bill_no"],
        ).all()
        assert stored_bill.amount_received == Decimal("500.00")
        assert stored_bill.status == "partial"
        assert len(records) == 1 and records[0].amount == Decimal("500.00")
        assert len(audits) == 1


def test_idempotency_key_reuse_across_bills_still_conflicts(client, admin, base_data):
    lease = _lease(client, admin, base_data)
    _generate_current(client, admin)
    rent = _rent_bill(client, admin, lease["id"])
    other_response = client.post(
        f"{API}/bills",
        headers=admin,
        json={
            "lease_id": lease["id"],
            "type": "other",
            "amount_due": "100",
            "due_date": TODAY.isoformat(),
        },
    )
    assert other_response.status_code == 200, other_response.text
    other = other_response.json()["data"]
    key = "cross-bill-idempotency-key"

    first = client.post(
        f"{API}/bills/{rent['id']}/pay",
        headers=admin,
        json={"amount": "500", "pay_method": "cash", "idempotency_key": key},
    )
    assert first.status_code == 200, first.text
    conflict = client.post(
        f"{API}/bills/{other['id']}/pay",
        headers=admin,
        json={"amount": "50", "pay_method": "cash", "idempotency_key": key},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"] == "idempotency_key_conflict"

    with SessionLocal() as db:
        records = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == key).all()
        audits = db.query(OperationLog).filter(
            OperationLog.module == "收款",
            OperationLog.action == "登记收款",
        ).all()
        assert len(records) == 1 and records[0].bill_id == rent["id"]
        assert len(audits) == 1


def test_concurrent_same_key_partial_refund_is_one_record_and_one_audit(client, admin, base_data):
    # 退租第 5 天，押金 1000 减去当月折算租金后仍有足够的待退余额。
    with travel_to(TODAY.replace(day=5)):
        lease = _lease(client, admin, base_data, deposit="1000")
        deposit = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit")
        paid = client.post(
            f"{API}/bills/{deposit['id']}/pay",
            headers=admin,
            json={"amount": "1000", "pay_method": "cash"},
        )
        assert paid.status_code == 200, paid.text
        checkout = client.post(
            f"{API}/leases/{lease['id']}/checkout",
            headers=admin,
            json={"checkout_date": TODAY.replace(day=5).isoformat(), "compensation": "0"},
        )
        assert checkout.status_code == 200, checkout.text
        refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
        assert refund["amount_due"] > 500

        key = "concurrent-partial-refund-500"
        outcomes = _run_two_requests(
            lambda: client.post(
                f"{API}/bills/{refund['id']}/refund",
                headers=admin,
                json={"amount": "500", "pay_method": "cash", "idempotency_key": key},
            )
        )

    assert sorted(response.status_code for response in outcomes) == [200, 200]
    data = [response.json()["data"] for response in outcomes]
    assert sum(bool(item.get("duplicated")) for item in data) == 1
    assert data[0]["payment"]["id"] == data[1]["payment"]["id"]

    with SessionLocal() as db:
        stored_bill = db.get(Bill, refund["id"])
        records = db.query(PaymentRecord).filter(PaymentRecord.idempotency_key == key).all()
        audits = db.query(OperationLog).filter(
            OperationLog.module == "收款",
            OperationLog.action == "登记退款",
            OperationLog.detail["bill_no"].as_string() == refund["bill_no"],
        ).all()
        assert stored_bill.amount_received == Decimal("500.00")
        assert stored_bill.status == "partial"
        assert len(records) == 1 and records[0].amount == Decimal("500.00")
        assert len(audits) == 1


def test_lock_bill_refreshes_latest_received_without_losing_pending_bill_edits(client, admin, base_data):
    lease = _lease(client, admin, base_data)
    _generate_current(client, admin)
    bill = _rent_bill(client, admin, lease["id"])
    db = SessionLocal()
    try:
        loaded = db.get(Bill, bill["id"])
        loaded.amount_due = Decimal("900.00")
        loaded.detail = {"rent": 900.0}

        paid = client.post(
            f"{API}/bills/{bill['id']}/pay",
            headers=admin,
            json={"amount": "100", "pay_method": "cash", "idempotency_key": "lock-refresh-payment"},
        )
        assert paid.status_code == 200, paid.text

        locked = lock_bill(db, bill["id"])
        assert locked.amount_received == Decimal("100.00")
        assert locked.amount_due == Decimal("900.00")
        assert locked.detail == {"rent": 900.0}
    finally:
        db.rollback()
        db.close()


def test_commit_false_integrity_error_does_not_rollback_outer_transaction(client, admin, base_data):
    lease = _lease(client, admin, base_data)
    _generate_current(client, admin)
    bill = _rent_bill(client, admin, lease["id"])
    db = SessionLocal()
    original_rollback = db.rollback
    try:
        rollback = Mock(wraps=db.rollback)
        db.rollback = rollback

        def fail_after_flush(_bill, _record):
            raise IntegrityError("simulated duplicate", {}, RuntimeError("simulated duplicate"))

        with pytest.raises(IntegrityError, match="simulated duplicate"):
            register_payment(
                db,
                bill_id=bill["id"],
                amount=Decimal("100"),
                pay_method="cash",
                paid_at=None,
                operator_id=1,
                direction="in",
                idempotency_key="commit-false-integrity",
                commit=False,
                before_commit=fail_after_flush,
            )
        assert rollback.call_count == 0
    finally:
        db.rollback = original_rollback
        original_rollback()
        db.close()
