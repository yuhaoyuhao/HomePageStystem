from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier

import pytest

from conftest import STAFF_PASSWORD, TODAY, bills_of, travel_to

API = "/api/v1"


def paid_bill(client, admin, base_data):
    response = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=30)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
    })
    assert response.status_code == 200, response.text
    lease_id = response.json()["data"]["id"]
    response = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease_id, "type": "other", "amount_due": "100", "due_date": TODAY.isoformat(),
    })
    assert response.status_code == 200, response.text
    bill_id = response.json()["data"]["id"]
    response = client.post(f"{API}/bills/{bill_id}/pay", headers=admin, json={
        "amount": "80", "pay_method": "cash", "idempotency_key": "ordinary-refund-source",
    })
    assert response.status_code == 200, response.text
    return bill_id, response.json()["data"]["payment"]["id"]


def staff_headers(client, admin):
    response = client.post(f"{API}/users", headers=admin, json={
        "username": "refund_staff", "real_name": "房管员", "password": STAFF_PASSWORD, "role": "staff",
    })
    assert response.status_code == 200, response.text
    response = client.post(f"{API}/auth/login", json={"username": "refund_staff", "password": STAFF_PASSWORD})
    token = response.json()["data"]["access_token"]
    response = client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"}, json={
        "old_password": STAFF_PASSWORD, "new_password": "Refund#Staff2026",
    })
    assert response.status_code == 200, response.text
    response = client.post(f"{API}/auth/login", json={"username": "refund_staff", "password": "Refund#Staff2026"})
    return {"Authorization": f"Bearer {response.json()['data']['access_token']}"}


@pytest.mark.parametrize("effect, expected_due", [("restore_due", "100"), ("discount", "70")])
def test_ordinary_refund_links_payment_and_updates_bill(client, admin, base_data, effect, expected_due):
    bill_id, payment_id = paid_bill(client, admin, base_data)
    response = client.post(f"{API}/bills/{bill_id}/payments/{payment_id}/refund", headers=admin, json={
        "amount": "30", "pay_method": "cash", "effect": effect, "idempotency_key": f"refund-{effect}",
    })
    assert response.status_code == 200, response.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert Decimal(str(bill["amount_due"])) == Decimal(expected_due)
    assert Decimal(str(bill["amount_received"])) == Decimal("50")
    assert len(bill["payments"]) == 2
    assert sum(Decimal(str(payment["amount"])) for payment in bill["payments"]) == Decimal("50")
    original = next(payment for payment in bill["payments"] if payment["id"] == payment_id)
    assert original["direction"] == "in" and Decimal(str(original["amount"])) == Decimal("80")
    refund = next(payment for payment in bill["payments"] if payment["direction"] == "out")
    assert refund["refund_of_payment_id"] == payment_id
    assert refund["refund_effect"] == effect
    if effect == "discount":
        charges = {line["code"]: Decimal(str(line["amount"])) for line in bill["charge_lines"]}
        assert charges["other"] == Decimal("100")
        assert charges["refund_discount"] == Decimal("-30")


def test_ordinary_refund_is_admin_only_and_idempotent(client, admin, base_data):
    bill_id, payment_id = paid_bill(client, admin, base_data)
    staff = staff_headers(client, admin)
    url = f"{API}/bills/{bill_id}/payments/{payment_id}/refund"
    body = {"amount": "30", "pay_method": "cash", "effect": "restore_due", "idempotency_key": "same-refund"}
    response = client.post(url, headers=staff, json=body)
    assert response.status_code == 403, response.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert Decimal(str(bill["amount_received"])) == Decimal("80") and len(bill["payments"]) == 1
    first = client.post(url, headers=admin, json=body)
    assert first.status_code == 200, first.text
    repeated = client.post(url, headers=admin, json=body)
    assert repeated.status_code == 200, repeated.text
    assert first.json()["data"]["payment"]["id"] == repeated.json()["data"]["payment"]["id"]
    conflict = client.post(url, headers=admin, json={**body, "amount": "31"})
    assert conflict.status_code == 409, conflict.text
    conflict = client.post(url, headers=admin, json={**body, "effect": "discount"})
    assert conflict.status_code == 409, conflict.text
    reserved = client.post(url, headers=admin, json={**body, "idempotency_key": "DEP-OFFSET:reserved"})
    assert reserved.status_code == 400, reserved.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert Decimal(str(bill["amount_received"])) == Decimal("50")
    assert len(bill["payments"]) == 2


def test_refund_cannot_spend_another_payments_balance(client, admin, base_data):
    bill_id, payment_id = paid_bill(client, admin, base_data)
    response = client.post(f"{API}/bills/{bill_id}/pay", headers=admin, json={
        "amount": "20", "pay_method": "cash", "idempotency_key": "another-payment",
    })
    assert response.status_code == 200, response.text
    other_payment_id = response.json()["data"]["payment"]["id"]
    url = f"{API}/bills/{bill_id}/payments/{payment_id}/refund"
    body = {"pay_method": "cash", "effect": "restore_due"}
    for amount, key in (("20", "first-refund"), ("60", "second-refund")):
        response = client.post(url, headers=admin, json={**body, "amount": amount, "idempotency_key": key})
        assert response.status_code == 200, response.text
    before = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    other_url = f"{API}/bills/{bill_id}/payments/{other_payment_id}/refund"
    response = client.post(other_url, headers=admin, json={**body, "amount": "20", "idempotency_key": "first-refund"})
    assert response.status_code == 409, response.text
    after_conflict = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    response = client.post(url, headers=admin, json={**body, "amount": "0.01", "idempotency_key": "excess-refund"})
    assert response.status_code == 400, response.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert Decimal(str(bill["amount_received"])) == Decimal("20")
    assert len(bill["payments"]) == 4
    for current in (after_conflict, bill):
        for field in ("amount_due", "amount_received", "status", "charge_lines"):
            assert current[field] == before[field]
        assert sorted(current["payments"], key=lambda payment: payment["id"]) == sorted(
            before["payments"], key=lambda payment: payment["id"]
        )


def test_concurrent_refunds_cannot_exceed_original_receipt(client, admin, base_data):
    bill_id, payment_id = paid_bill(client, admin, base_data)
    start = Barrier(2)

    def refund(key):
        start.wait(timeout=5)
        return client.post(f"{API}/bills/{bill_id}/payments/{payment_id}/refund", headers=admin, json={
            "amount": "50", "pay_method": "cash", "effect": "restore_due", "idempotency_key": key,
        }).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(refund, ("concurrent-refund-a", "concurrent-refund-b")))
    assert sorted(results) == [200, 400]
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert bill["amount_received"] == 30 and len(bill["payments"]) == 2


def test_ordinary_refund_is_cash_out_in_the_refund_month(client, admin, base_data):
    bill_id, payment_id = paid_bill(client, admin, base_data)
    refund_day = TODAY.replace(day=1) + timedelta(days=35)
    with travel_to(refund_day):
        response = client.post(f"{API}/bills/{bill_id}/payments/{payment_id}/refund", headers=admin, json={
            "amount": "30", "pay_method": "cash", "effect": "discount", "idempotency_key": "refund-next-month",
        })
        assert response.status_code == 200, response.text
        rows = client.get(f"{API}/reports/income", headers=admin, params={"months": 2}).json()["data"]["rows"]
        months = {row["month"]: row for row in rows}
        assert months[TODAY.strftime("%Y-%m")]["other_received"] == 80
        assert months[refund_day.strftime("%Y-%m")]["other_received"] == -30


def test_settled_refund_preserves_prior_payout_and_reopens_earned_amount(client, admin, base_data):
    from test_income_rules import _overpaid_source_bill

    bill_id = _overpaid_source_bill(client, admin, base_data)
    original = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    payment = next(row for row in original["payments"] if row["amount"] == 600)
    assert payment["refundable_amount"] == 368.67
    existing_refund = next(row for row in bills_of(client, admin, original["lease_id"]) if row["type"] == "deposit_refund")
    url = f"{API}/bills/{bill_id}/payments/{payment['id']}/refund"
    body = {"pay_method": "cash", "effect": "restore_due"}
    blocked = client.post(url, headers=admin, json={**body, "amount": "368.68", "idempotency_key": "reserved-cash"})
    assert blocked.status_code == 400, blocked.text
    response = client.post(url, headers=admin, json={**body, "amount": "100", "idempotency_key": "earned-cash"})
    assert response.status_code == 200, response.text
    repeat = client.post(url, headers=admin, json={**body, "amount": "100", "idempotency_key": "earned-cash"})
    assert repeat.status_code == 200 and repeat.json()["data"]["duplicated"]
    current = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert (current["amount_due"], current["amount_received"]) == (768.67, 668.67)
    assert len(current["payments"]) == 4
    old_payout = client.get(f"{API}/bills/{existing_refund['id']}", headers=admin).json()["data"]
    for key in ("amount_due", "amount_received", "detail"):
        assert old_payout[key] == existing_refund[key]
    rows = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]["rows"]
    assert rows[-1]["received"] == 668.67
    checks = client.get(f"{API}/system/invariants", headers=admin).json()["data"]["checks"]
    assert all(item["ok"] for item in checks), checks


def test_returning_all_settled_earnings_clears_each_income_bucket(client, admin, base_data):
    from test_income_rules import _overpaid_source_bill

    bill_id = _overpaid_source_bill(client, admin, base_data)
    original = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    for payment in original["payments"]:
        response = client.post(f"{API}/bills/{bill_id}/payments/{payment['id']}/refund", headers=admin, json={
            "amount": str(payment["refundable_amount"]), "pay_method": "cash", "effect": "restore_due",
            "idempotency_key": f"entire-earned-{payment['id']}",
        })
        assert response.status_code == 200, response.text
    row = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]["rows"][-1]
    assert [row[key] for key in ("rent_received", "utility_received", "other_received", "received")] == [0, 0, 0, 0]


def test_later_checkout_does_not_reclassify_a_payment_already_refunded_in_full(client, admin, base_data):
    from test_income_rules import generate, pay, rent_bill, sign

    lease_id = sign(client, admin, base_data["room1"], base_data["tenant_id"], rent="1000")
    generate(client, admin, TODAY.strftime("%Y-%m"))
    bill = rent_bill(client, admin, lease_id, TODAY.strftime("%Y-%m"))
    received = pay(client, admin, bill["id"], bill["amount_due"])
    assert received.status_code == 200, received.text
    source = received.json()["data"]["payment"]["id"]
    refund = client.post(f"{API}/bills/{bill['id']}/payments/{source}/refund", headers=admin, json={
        "amount": str(bill["amount_due"]), "pay_method": "cash", "effect": "restore_due",
        "idempotency_key": "full-before-checkout",
    })
    assert refund.status_code == 200, refund.text
    checkout = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json={"water_amount": "100"})
    assert checkout.status_code == 200, checkout.text
    row = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]["rows"][-1]
    assert [row[key] for key in ("rent_received", "utility_received", "other_received", "received")] == [0, 0, 0, 0]


def _row(client, headers, bill_id):
    rows = client.get(f"{API}/bills", headers=headers, params={"page_size": 100}).json()["data"]["items"]
    return next(row for row in rows if row["id"] == bill_id)


def test_list_tells_page_which_void_and_refund_buttons_would_be_refused(client, admin, base_data):
    """列表下发 can_void / can_refund：口径各自只在 bill_service / payment_service，页面不摆必被拒的按钮。"""
    bill_id, payment_id = paid_bill(client, admin, base_data)
    row = _row(client, admin, bill_id)
    assert row["can_refund"] is True
    assert row["can_void"] is False  # 有收款记录不能作废

    # 退回全部收款、账单回到待收：仍有过收款历史，作废照样被拒；没有可退余额，退款也不摆
    response = client.post(f"{API}/bills/{bill_id}/payments/{payment_id}/refund", headers=admin, json={
        "amount": "80", "pay_method": "cash", "effect": "restore_due", "idempotency_key": "refund-all",
    })
    assert response.status_code == 200, response.text
    row = _row(client, admin, bill_id)
    assert row["can_void"] is False and row["can_refund"] is False
    assert client.post(f"{API}/bills/{bill_id}/void", headers=admin).status_code == 400

    # 从没收过钱的手工单可以作废
    lease_id = row["lease_id"]
    fresh = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease_id, "type": "other", "amount_due": "50", "due_date": TODAY.isoformat(),
    }).json()["data"]["id"]
    assert _row(client, admin, fresh)["can_void"] is True

    # 房管员两个都没有（ADR-0007）
    staff = staff_headers(client, admin)
    assert _row(client, staff, fresh)["can_void"] is False
    assert _row(client, staff, bill_id)["can_refund"] is False


def test_whole_bill_receipt_marked_stale_after_more_money_comes_in(client, admin, base_data):
    bill_id, _ = paid_bill(client, admin, base_data)
    code = client.post(f"{API}/bills/{bill_id}/receipt", headers=admin, json={}).json()["data"]["code"]
    status = client.get(f"{API}/bills/{bill_id}/receipts", headers=admin).json()["data"]
    assert [item["stale"] for item in status if item["code"] == code] == [False]

    response = client.post(f"{API}/bills/{bill_id}/pay", headers=admin, json={
        "amount": "20", "pay_method": "cash", "idempotency_key": "stale-top-up",
    })
    assert response.status_code == 200, response.text
    payment_code = client.post(f"{API}/bills/{bill_id}/receipt", headers=admin, json={
        "payment_id": response.json()["data"]["payment"]["id"],
    }).json()["data"]["code"]
    status = {item["code"]: item for item in client.get(f"{API}/bills/{bill_id}/receipts", headers=admin).json()["data"]}
    assert status[code]["stale"] is True  # 整单收据还写着「部分收讫」
    assert status[payment_code]["stale"] is False  # 单笔收据只证明那一笔

    replaced = client.post(f"{API}/bills/{bill_id}/receipt/reissue", headers=admin, json={"code": code}).json()["data"]["code"]
    status = {item["code"]: item for item in client.get(f"{API}/bills/{bill_id}/receipts", headers=admin).json()["data"]}
    assert status[replaced]["stale"] is False and status[replaced]["active"] is True
