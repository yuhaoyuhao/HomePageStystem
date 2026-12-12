"""Contract cancellation guard and renewal eligibility through the API."""

import pytest

from conftest import bills_of, deposit_bill_of, pay_off
from tests.lease_helpers import _invariants_ok, _sign, needs_frozen_today


pytestmark = needs_frozen_today
API = "/api/v1"


def _pending_contract(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"],
                  "2026-10-01", "2026-10-31", deposit="800")
    assert lease["status"] == "pending"
    bill = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, bill["id"], "600")
    return lease


def _successor(client, admin, base_data, deposit="0"):
    return _sign(client, admin, base_data["room1"], base_data["tenant_id"],
                 "2026-11-01", "2026-11-30", deposit=deposit)


def _room_state(client, admin, room_id):
    data = client.get(f"{API}/rooms/{room_id}/detail", headers=admin).json()["data"]
    return data["room"]["status"], data["leases"]


def _refund_amounts(client, admin, lease_id):
    return [bill["amount_due"] for bill in bills_of(client, admin, lease_id) if bill["type"] == "deposit_refund"]


def test_cancel_pending_with_successor_preserves_contracts_bills_and_room(client, admin, base_data):
    parent = _pending_contract(client, admin, base_data)
    child = _successor(client, admin, base_data)
    assert child["status"] == "pending"
    before_room = _room_state(client, admin, base_data["room1"])
    assert before_room[0] == "booked"
    before_bills = {lease_id: bills_of(client, admin, lease_id) for lease_id in (parent["id"], child["id"])}
    _invariants_ok(client, admin)

    response = client.post(f"{API}/leases/{parent['id']}/cancel", headers=admin)

    assert 400 <= response.status_code < 500, f"取消未拦截，实际 HTTP {response.status_code}"
    message = response.json()["message"]
    assert all(text in message for text in (child["lease_no"], child["start_date"], "请先取消")), message
    assert _room_state(client, admin, base_data["room1"]) == before_room
    assert {lease_id: bills_of(client, admin, lease_id) for lease_id in before_bills} == before_bills
    _invariants_ok(client, admin)


def test_pending_contract_api_cannot_renew_or_create_successor(client, admin, base_data):
    parent = _pending_contract(client, admin, base_data)
    before_room = _room_state(client, admin, base_data["room1"])
    before_bills = bills_of(client, admin, parent["id"])

    response = client.post(f"{API}/leases/{parent['id']}/renew", headers=admin, json={"end_date": "2027-10-31"})

    assert 400 <= response.status_code < 500, f"待生效合同续约未拦截，实际 HTTP {response.status_code}"
    message = response.json()["message"]
    assert "待生效" in message and "不能续约" in message, message
    assert _room_state(client, admin, base_data["room1"]) == before_room
    assert bills_of(client, admin, parent["id"]) == before_bills
    _invariants_ok(client, admin)


@pytest.mark.parametrize("paid", [0, 250])
def test_cancel_successor_then_parent_refunds_only_each_contract_own_receipts(client, admin, base_data, paid):
    parent = _pending_contract(client, admin, base_data)
    child = _successor(client, admin, base_data, deposit="1200" if paid else "0")
    if paid:
        bill = deposit_bill_of(client, admin, child["id"])
        pay_off(client, admin, bill["id"], str(paid))
    _invariants_ok(client, admin)
    before_parent = bills_of(client, admin, parent["id"])

    response = client.post(f"{API}/leases/{child['id']}/cancel", headers=admin)
    assert response.status_code == 200 and response.json()["data"]["status"] == "terminated", response.text
    data = response.json()["data"]
    assert data["room_status"] == "booked" and float(data["refund"]) == paid and float(data["overpaid"]) == 0
    assert _refund_amounts(client, admin, child["id"]) == ([paid] if paid else [])
    assert bills_of(client, admin, parent["id"]) == before_parent
    assert _room_state(client, admin, base_data["room1"])[0] == "booked"
    _invariants_ok(client, admin)

    response = client.post(f"{API}/leases/{parent['id']}/cancel", headers=admin)
    assert response.status_code == 200 and response.json()["data"]["status"] == "terminated", response.text
    assert _refund_amounts(client, admin, parent["id"]) == [600]
    assert _room_state(client, admin, base_data["room1"])[0] == "vacant"
    _invariants_ok(client, admin)
