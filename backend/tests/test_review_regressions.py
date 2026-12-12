"""跨流程回归。使用项目隔离 MySQL 夹具，业务日期固定在 2026-09-29。"""
from datetime import date

import pytest

from conftest import bills_of, deposit_bill_of, pay_off, travel_to
from tests.lease_helpers import (
    _generate, _invariants_ok, _lease_payload, _rent_bills, _sign, _tenant, needs_frozen_today,
)

pytestmark = needs_frozen_today
API = "/api/v1"


def sign(client, admin, base_data, start, end, **kwargs):
    return _sign(
        client, admin, base_data["room1"], base_data["tenant_id"], start, end, **kwargs
    )["id"]


def rent_id(client, admin, lease_id, period):
    _generate(client, admin, period)
    return next(b["id"] for b in _rent_bills(client, admin, lease_id) if b["period"] == period)


def test_same_room_same_tenant_no_silent_overlapping_rent(client, admin, base_data):
    other = _sign(client, admin, base_data["room2"], _tenant(client, admin, "不受影响"),
                  "2026-11-01", "2027-01-31")
    new = sign(client, admin, base_data, "2026-11-02", "2027-01-31")
    old = sign(client, admin, base_data, "2026-10-01", "2026-10-31")
    with travel_to(date(2026, 11, 5)):
        response = client.post(f"{API}/bills/generate", headers=admin, json={"period": "2026-11"})
        assert response.status_code == 200, response.text
        skipped = response.json()["data"]["skipped"]
        assert {item["lease_id"] for item in skipped if item["code"] == "lease_overlap"} == {new, old}
        assert len(_rent_bills(client, admin, other["id"])) == 1
        charges = [
            (lease, row["amount_due"]) for lease in (new, old)
            for row in _rent_bills(client, admin, lease) if row["period"] == "2026-11"
        ]
        assert charges == []
        url = f"{API}/leases/{old}/checkout"
        assert client.post(url, headers=admin, json={"checkout_date": "2026-11-03"}).status_code == 400
        assert client.post(url, headers=admin, json={"checkout_date": "2026-11-01"}).status_code == 200
        _generate(client, admin, "2026-11")
        assert sum(b["amount_due"] for lid in (new, old) for b in _rent_bills(client, admin, lid)
                   if b["period"] == "2026-11") == 1000
        _invariants_ok(client, admin)


@pytest.mark.parametrize("end_date", ["2026-08-31", "2026-09-10"])
def test_discount_survives_overstay_renewal_without_500(client, admin, base_data, end_date):
    lease = sign(client, admin, base_data, "2026-08-01", end_date)
    bill = rent_id(client, admin, lease, "2026-09")
    url = f"{API}/bills/{bill}"
    edit = client.put(url, headers=admin, json={"amount_due": 200})
    assert edit.status_code == 200, edit.text
    result = client.post(f"{API}/leases/{lease}/renew", headers=admin, json={
        "end_date": "2027-06-30", "rent_price": 500,
    })
    assert result.status_code == 200, result.text
    current = client.get(url, headers=admin).json()["data"]
    assert current["amount_due"] == 0 and current["status"] == "paid"
    _invariants_ok(client, admin)


def test_cancellation_cannot_orphan_water_and_electric(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-10-01", "2027-01-31", initial_electric_reading=100)
    rent_id(client, admin, lease, "2026-10")
    water = client.post(f"{API}/water-charges/batch", headers=admin, json={
        "period": "2026-10", "items": [{"lease_id": lease, "amount": 7.5}],
    })
    assert water.status_code == 200 and len(water.json()["data"]["saved"]) == 1, water.text
    reading = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": 200,
        "reading_date": "2026-10-28", "billing_month": "2026-10",
    })
    assert reading.status_code == 200 and reading.json()["data"]["amount"] == 120, reading.text
    _invariants_ok(client, admin)
    result = client.post(f"{API}/leases/{lease}/cancel", headers=admin)
    assert result.status_code == 200, result.text
    _generate(client, admin, "2026-10")
    _invariants_ok(client, admin)


def test_future_cancelled_baseline_does_not_replace_earlier_move_in(client, admin, base_data):
    old = sign(client, admin, base_data, "2026-12-01", "2027-01-31", initial_electric_reading=500)
    assert client.post(f"{API}/leases/{old}/cancel", headers=admin).status_code == 200
    payload = _lease_payload(
        base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-01-31",
        initial_electric_reading=100,
    )
    result = client.post(f"{API}/leases", headers=admin, json=payload)
    assert result.status_code == 200, result.text
    rent_id(client, admin, result.json()["data"]["id"], "2026-09")
    reading = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": 200,
        "reading_date": "2026-09-29", "billing_month": "2026-09",
    })
    assert reading.status_code == 200 and reading.json()["data"]["amount"] == 120, reading.text


def test_cancellation_refund_floor_independent_of_due_date(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-10-10", "2027-01-31", deposit=500)
    pay_off(client, admin, deposit_bill_of(client, admin, lease)["id"], 500)
    assert client.post(f"{API}/leases/{lease}/cancel", headers=admin).status_code == 200
    bill = next(b for b in bills_of(client, admin, lease) if b["type"] == "deposit_refund")
    url = f"{API}/bills/{bill['id']}"
    data = {"amount": 200, "pay_method": "cash", "paid_at": "2026-08-01T12:00:00"}
    for change_due_date in (False, True):
        if change_due_date:
            edit = client.put(url, headers=admin, json={"due_date": "2026-08-01"})
            assert edit.status_code in (200, 400, 422), edit.text
        result = client.post(f"{url}/refund", headers=admin, json=data)
        assert result.status_code == 400 and result.json()["error"] == "paid_at_invalid", result.text
        assert client.get(url, headers=admin).json()["data"]["amount_received"] == 0
    assert client.put(url, headers=admin, json={"due_date": "2026-10-10"}).status_code == 200
    data["paid_at"] = "2026-09-29T00:00:00"
    assert client.post(f"{url}/refund", headers=admin, json=data).status_code == 200


def test_renewal_preserves_verifiable_cash_on_unrelated_month(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-08-01", "2026-09-10")
    bill = rent_id(client, admin, lease, "2026-08")
    payment = pay_off(client, admin, bill, 1000)["payment"]["id"]
    result = client.post(f"{API}/leases/{lease}/renew", headers=admin, json={
        "end_date": "2027-06-30", "rent_price": 1000,
    })
    assert result.status_code == 200, result.text
    result = client.post(f"{API}/bills/{bill}/payments/{payment}/refund", headers=admin, json={
        "amount": 100, "pay_method": "cash", "effect": "restore_due",
        "idempotency_key": "review-verified-receipt",
    })
    assert result.status_code == 200, result.text
    assert client.get(f"{API}/bills/{bill}", headers=admin).json()["data"]["amount_received"] == 900
    _invariants_ok(client, admin)


def test_checkout_after_discount_refund_keeps_actual_cash(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-09-01", "2027-01-31")
    bill = rent_id(client, admin, lease, "2026-09")
    payment = pay_off(client, admin, bill, 1000)["payment"]["id"]
    refunded = client.post(f"{API}/bills/{bill}/payments/{payment}/refund", headers=admin, json={
        "amount": 800, "effect": "discount", "pay_method": "cash", "idempotency_key": "review-discount",
    })
    assert refunded.status_code == 200, refunded.text
    for preview in (True, False):
        result = client.post(f"{API}/leases/{lease}/checkout", headers=admin, params={"dry_run": preview},
                             json={"checkout_date": "2026-09-15"})
        assert result.status_code == 200, result.text
        assert result.json()["data"]["refund"] == 200
    current = client.get(f"{API}/bills/{bill}", headers=admin).json()["data"]
    assert current["amount_due"] == 0 and sorted(p["amount"] for p in current["payments"]) == [-800, 1000]
    _invariants_ok(client, admin)


@pytest.mark.parametrize("legacy", [False, True])
def test_undo_reverses_only_current_payment_receipt(client, admin, base_data, monkeypatch, legacy):
    from app.services import receipt_service

    lease = sign(client, admin, base_data, "2026-09-01", "2027-01-31")
    bill = rent_id(client, admin, lease, "2026-09")
    url = f"{API}/bills/{bill}"
    payment = pay_off(client, admin, bill, 300)["payment"]
    whole = client.post(f"{url}/receipt", headers=admin, json={}).json()["data"]["code"]
    body = {"payment_id": payment["id"]}
    old = client.post(f"{url}/receipt", headers=admin, json=body).json()["data"]["code"]
    code = client.post(f"{API}/receipts/{old}/reissue", headers=admin, json={}).json()["data"]["code"]
    target = f"{url}/payments/{payment['id']}/refund"
    undo = {"amount": 300, "pay_method": "cash", "effect": "restore_due", "idempotency_key": "review-undo"}
    if legacy:
        monkeypatch.setattr(receipt_service, "revoke_reversed_payment", lambda *a, **k: None)
    else:
        from app.core.errors import AppError, RECEIPT_CODE_FAILED

        def fail(*args, **kwargs):
            raise AppError(409, "模拟收据写入失败", RECEIPT_CODE_FAILED)
        with monkeypatch.context() as patch:
            patch.setattr(receipt_service, "_revoke_locked", fail)
            assert client.post(target, headers=admin, json=undo).status_code == 409
        assert client.get(url, headers=admin).json()["data"]["amount_received"] == 300
        assert client.get(f"{API}/public/receipts/{code}").status_code == 200
    for retry in (False, True):
        result = client.post(target, headers=admin, json=undo)
        assert result.status_code == 200 and result.json()["data"]["duplicated"] is retry, result.text
    if legacy:
        links = bills_of(client, admin, lease)[0]["reversed_receipts"]
        assert links == [{"code": code, "voucher_no": payment["voucher_no"]}]
        assert client.post(f"{API}/receipts/{code}/revoke", headers=admin, json={}).status_code == 200
    assert not bills_of(client, admin, lease)[0]["reversed_receipts"]
    assert client.get(f"{API}/public/receipts/{code}").status_code == 404
    assert client.get(f"{API}/public/receipts/{whole}").status_code == 200
    assert client.post(f"{url}/receipt", headers=admin, json=body).status_code == 409
    assert client.get(url, headers=admin).json()["data"]["amount_received"] == 0
    _invariants_ok(client, admin)


def test_cancel_returns_prepaid_rent_and_deposit(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-10-01", "2027-01-31", deposit=500)
    pay_off(client, admin, deposit_bill_of(client, admin, lease)["id"], 500)
    pay_off(client, admin, rent_id(client, admin, lease, "2026-10"), 300)
    result = client.post(f"{API}/leases/{lease}/cancel", headers=admin).json()["data"]
    assert result["room_status"] == "vacant"
    assert float(result["refund"]) == 800 and float(result["overpaid"]) == 300
    _invariants_ok(client, admin)


def test_independent_check_detects_existing_overlapping_bills(client, admin, base_data, monkeypatch):
    from app.domain import periods

    sign(client, admin, base_data, "2026-11-02", "2027-01-31")
    sign(client, admin, base_data, "2026-10-01", "2026-10-31")
    with travel_to(date(2026, 11, 5)):
        # 模拟旧版已写入的两张单，独立自检不能依赖生成器的判断。
        monkeypatch.setattr(periods, "overstay_conflicts", lambda *_: {})
        assert _generate(client, admin, "2026-11")["created_count"] == 2
        checks = client.get(f"{API}/system/invariants", headers=admin).json()["data"]["checks"]
        broken = next(c for c in checks if c["key"] == "overlapping_rent")
        assert broken["violations"] == 1 and "2026-11" in broken["samples"][0]


def test_expiry_does_not_expand_prebilled_month_until_booking_cancelled(client, admin, base_data):
    new = sign(client, admin, base_data, "2026-11-16", "2027-01-31")
    old = sign(client, admin, base_data, "2026-10-01", "2026-11-10")
    rent_id(client, admin, old, "2026-11")
    with travel_to(date(2026, 11, 12)):
        assert _generate(client, admin, "2026-11")["skipped_count"] == 2
        assert _rent_bills(client, admin, old)[0]["amount_due"] == 333.33
        _invariants_ok(client, admin)
        assert client.post(f"{API}/leases/{new}/cancel", headers=admin).status_code == 200
        assert _rent_bills(client, admin, old)[0]["amount_due"] == 1000
        _invariants_ok(client, admin)


def test_later_renewal_still_allows_refund_of_unspent_payment(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-09-01", "2026-09-30")
    bill = rent_id(client, admin, lease, "2026-09")
    pay_off(client, admin, bill, 1000)
    response = client.post(f"{API}/leases/{lease}/renew", headers=admin, json={"end_date": "2027-06-30"})
    assert response.status_code == 200, response.text
    with travel_to(date(2026, 10, 2)):
        assert client.get(f"{API}/leases/{lease}", headers=admin).json()["data"]["status"] == "terminated"
        detail = client.get(f"{API}/bills/{bill}", headers=admin).json()["data"]
        assert detail["payments"][0]["refundable_amount"] == 1000
        _invariants_ok(client, admin)


@pytest.mark.parametrize("paid,new_rent,due", [(0, 800, 0), (100, 500, 0), (200, 500, 200)])
def test_discount_reprice_respects_cash_and_paid_bill_policy(client, admin, base_data, paid, new_rent, due):
    lease = sign(client, admin, base_data, "2026-08-01", "2026-08-31")
    bill = rent_id(client, admin, lease, "2026-09")
    url = f"{API}/bills/{bill}"
    assert client.put(url, headers=admin, json={"amount_due": 200}).status_code == 200
    if paid:
        pay_off(client, admin, bill, paid)
    result = client.post(f"{API}/leases/{lease}/renew", headers=admin, json={
        "end_date": "2027-06-30", "rent_price": new_rent,
    })
    assert result.status_code == 200, result.text
    current = client.get(url, headers=admin).json()["data"]
    assert current["amount_due"] == due and current["amount_received"] == paid
    assert current["status"] == "paid"
    assert _generate(client, admin, "2026-09")["created_count"] == 0
    _invariants_ok(client, admin)


def test_backdated_baseline_before_retained_readings(client, admin, base_data):
    old = sign(client, admin, base_data, "2026-12-01", "2027-01-31", initial_electric_reading=500)
    meter = {"room_id": base_data["room1"], "meter_type": "electric"}
    reading = client.post(f"{API}/meter-readings", headers=admin, json={
        **meter, "reading": 600, "reading_date": "2026-12-28", "billing_month": "2026-12",
    })
    assert reading.status_code == 200, reading.text
    assert client.post(f"{API}/leases/{old}/cancel", headers=admin).status_code == 200
    detail = client.get(f"{API}/rooms/{base_data['room1']}/detail", headers=admin).json()["data"]["room"]
    assert detail["first_electric_reading_date"] == "2026-11-30"
    assert detail["last_electric_reading"]["reading"] == 600
    payload = _lease_payload(base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-01-31")
    bad = client.post(f"{API}/leases", headers=admin, json={**payload, "initial_electric_reading": 501})
    assert bad.status_code == 400 and bad.json()["error"] == "meter_reading_above_next", bad.text
    lease = sign(client, admin, base_data, "2026-09-01", "2027-01-31", initial_electric_reading=100)
    rent_id(client, admin, lease, "2026-09")
    reading = client.post(f"{API}/meter-readings", headers=admin, json={
        **meter, "reading": 200, "reading_date": "2026-09-29", "billing_month": "2026-09",
    })
    assert reading.status_code == 200 and reading.json()["data"]["amount"] == 120, reading.text
    _invariants_ok(client, admin)


def test_backdated_short_renewal_cannot_overbill_next_tenant(client, admin, base_data):
    new = sign(client, admin, base_data, "2026-11-16", "2027-01-31")
    old = sign(client, admin, base_data, "2026-10-01", "2026-11-10")
    rent_id(client, admin, old, "2026-11")
    with travel_to(date(2026, 11, 20)):
        result = client.post(f"{API}/leases/{old}/renew", headers=admin, json={"end_date": "2026-11-14"})
        assert result.status_code == 400 and result.json()["error"] == "lease_overlap", result.text
        assert _rent_bills(client, admin, new)[0]["amount_due"] == 500
        assert _rent_bills(client, admin, old)[0]["amount_due"] == 333.33
        _invariants_ok(client, admin)


def test_split_expiry_updates_zero_total_details(client, admin, base_data):
    old = sign(client, admin, base_data, "2026-08-01", "2026-09-10")
    bill = rent_id(client, admin, old, "2026-09")
    payment = pay_off(client, admin, bill, 1000)["payment"]["id"]
    result = client.post(f"{API}/bills/{bill}/payments/{payment}/refund", headers=admin, json={
        "amount": 1000, "effect": "discount", "pay_method": "cash", "idempotency_key": "review-all-discount",
    })
    assert result.status_code == 200, result.text
    response = client.post(f"{API}/leases/{old}/renew", headers=admin, json={"end_date": "2027-06-30"})
    assert response.status_code == 200, response.text
    detail = client.get(f"{API}/bills/{bill}", headers=admin).json()["data"]
    assert detail["amount_due"] == 0
    assert {line["code"]: line["amount"] for line in detail["charge_lines"]} == {
        "rent": 333.33, "refund_discount": -333.33,
    }
    _invariants_ok(client, admin)


@pytest.mark.parametrize("effect,amount", [("restore_due", 100), ("discount", 300)])
def test_ordinary_refund_preserves_single_receipt_snapshot(client, admin, base_data, effect, amount):
    lease = sign(client, admin, base_data, "2026-09-01", "2027-01-31")
    bill = rent_id(client, admin, lease, "2026-09")
    url = f"{API}/bills/{bill}"
    payment = pay_off(client, admin, bill, 300)["payment"]["id"]
    issued = client.post(f"{url}/receipt", headers=admin, json={"payment_id": payment})
    public = f"{API}/public/receipts/{issued.json()['data']['code']}"
    original = client.get(public)
    assert original.status_code == 200
    refund = client.post(f"{url}/payments/{payment}/refund", headers=admin, json={
        "amount": amount, "pay_method": "cash", "effect": effect, "idempotency_key": "review-ordinary",
    })
    assert refund.status_code == 200, refund.text
    assert client.get(public).json() == original.json()
    assert not bills_of(client, admin, lease)[0]["reversed_receipts"]


def test_cancel_with_conflicting_vacant_slot_rolls_back_water_and_bills(client, admin, base_data):
    lease = sign(client, admin, base_data, "2026-10-10", "2027-01-31", initial_electric_reading=100)
    rent_id(client, admin, lease, "2026-10")
    water = client.post(f"{API}/water-charges/batch", headers=admin, json={
        "period": "2026-10", "items": [{"lease_id": lease, "amount": 7.5}],
    })
    assert len(water.json()["data"]["saved"]) == 1, water.text
    reading = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": 200,
        "reading_date": "2026-10-28", "billing_month": "2026-10",
    })
    assert reading.status_code == 200 and reading.json()["data"]["amount"] == 120, reading.text
    before = bills_of(client, admin, lease)
    cancelled = client.post(f"{API}/leases/{lease}/cancel", headers=admin)
    assert cancelled.status_code == 409 and cancelled.json()["error"] == "meter_batch_conflict", cancelled.text
    assert bills_of(client, admin, lease) == before
    assert client.get(f"{API}/leases/{lease}", headers=admin).json()["data"]["status"] == "pending"
    rows = client.get(f"{API}/water-charges", headers=admin, params={"lease_id": lease}).json()["data"]
    assert rows[0]["amount"] == 7.5
    _invariants_ok(client, admin)
