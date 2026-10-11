"""「本月要做的事」与收款前的抄表提醒。

一户一行：抄表缺项、承载单、锁定。缺项口径归 utility_billing（missing_entries），
账单详情的 utility_missing 与它同源：只对未结清的承载单给出提醒。
"""
from datetime import timedelta

from conftest import CUR_MONTH_STR, TODAY, pay_off, travel_to

API = "/api/v1"


def _lease(client, admin, room_id, tenant_id):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room_id, "tenant_id": tenant_id,
        "start_date": (TODAY - timedelta(days=40)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly",
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _tasks(client, headers, period=CUR_MONTH_STR):
    r = client.get(f"{API}/dashboard/monthly-tasks", headers=headers, params={"period": period})
    assert r.status_code == 200, r.text
    return {row["room_id"]: row for row in r.json()["data"]["rows"]}


def _bill_detail(client, admin, bill_id):
    r = client.get(f"{API}/bills/{bill_id}", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_monthly_tasks_track_meter_bill_and_lock(client, admin, base_data):
    room1, room2 = base_data["room1"], base_data["room2"]
    other = client.post(f"{API}/tenants", headers=admin, json={
        "name": "李四", "phone": "13800000002", "id_card_no": "110101199002021235",
    }).json()["data"]["id"]
    lease1 = _lease(client, admin, room1, base_data["tenant_id"])
    _lease(client, admin, room2, other)

    rows = _tasks(client, admin)
    assert set(rows) == {room1, room2}
    assert rows[room1]["missing"] == ["electric", "water"]
    assert rows[room1]["bill"] is None and rows[room1]["locked"] is False

    # 101 录齐电表与水费；102 什么都不录
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={"period": CUR_MONTH_STR, "items": [
        {"room_id": room1, "meter_type": "electric", "reading": "100"},
    ]})
    assert r.status_code == 200 and not r.json()["data"]["errors"], r.text
    r = client.post(f"{API}/water-charges/batch", headers=admin, json={
        "period": CUR_MONTH_STR, "items": [{"lease_id": lease1["id"], "amount": "30"}],
    })
    assert r.status_code == 200, r.text
    rows = _tasks(client, admin)
    assert rows[room1]["missing"] == []
    assert rows[room2]["missing"] == ["electric", "water"]

    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    assert r.status_code == 200, r.text
    rows = _tasks(client, admin)
    bill1, bill2 = rows[room1]["bill"], rows[room2]["bill"]
    assert bill1["status"] == "unpaid" and bill1["remaining"] == bill1["amount_due"] > 0
    assert _bill_detail(client, admin, bill1["id"])["utility_missing"] == []
    assert _bill_detail(client, admin, bill2["id"])["utility_missing"] == ["electric", "water"]

    # 102 收齐：承载单结清即锁定，结清后不再提醒
    pay_off(client, admin, bill2["id"], bill2["remaining"])
    rows = _tasks(client, admin)
    assert rows[room2]["locked"] is True and rows[room2]["bill"]["remaining"] == 0
    assert _bill_detail(client, admin, bill2["id"])["utility_missing"] == []


def test_monthly_tasks_skip_non_carrier_bills(client, admin, base_data):
    """押金单不是承载单：没抄表也不提醒。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    bills = client.get(f"{API}/bills", headers=admin, params={"lease_id": lease["id"], "page_size": 50}).json()["data"]["items"]
    deposit = next(b for b in bills if b["type"] == "deposit")
    assert _bill_detail(client, admin, deposit["id"])["utility_missing"] == []


def test_monthly_tasks_rejects_bad_period(client, admin):
    r = client.get(f"{API}/dashboard/monthly-tasks", headers=admin, params={"period": "1999-13"})
    assert r.status_code == 422


def test_overstay_lease_still_needs_meter_and_rent(client, admin, base_data):
    """到期没退租的人还住着：超期月照样要抄表、出账、收租，收齐前照样提醒。"""
    end = TODAY + timedelta(days=10)
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=200)).isoformat(), "end_date": end.isoformat(),
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly",
    })
    assert r.status_code == 200, r.text
    later = end + timedelta(days=45)
    period = later.strftime("%Y-%m")
    with travel_to(later):
        rows = _tasks(client, admin, period)
        assert rows[base_data["room1"]]["missing"] == ["electric", "water"]
        assert client.post(f"{API}/bills/generate", headers=admin, json={"period": period}).status_code == 200
        bill = _tasks(client, admin, period)[base_data["room1"]]["bill"]
        assert bill and bill["remaining"] > 0
        assert _bill_detail(client, admin, bill["id"])["utility_missing"] == ["electric", "water"]


def test_checked_out_lease_leaves_tasks_and_settlement_is_not_warned(client, admin, base_data):
    """退租后合同不再占用：不在月度待办里，结算单收款也不提醒抄表（终读已在退租时录过）。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    assert client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}).status_code == 200
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
    assert r.status_code == 200, r.text
    assert base_data["room1"] not in _tasks(client, admin)
    bills = client.get(f"{API}/bills", headers=admin, params={"lease_id": lease["id"], "status": "unpaid", "page_size": 50}).json()["data"]["items"]
    for item in bills:
        assert _bill_detail(client, admin, item["id"])["utility_missing"] == []


def test_staff_can_read_tasks_and_bills_carry_tenant(client, admin, base_data):
    """房管员能看月度待办（出账仍只给管理员）；账单带 tenant_id，按房间收租据此分开前后租客。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    client.post(f"{API}/users", headers=admin, json={"username": "mt_staff", "real_name": "小王", "password": "Staff#Mt2026aa", "role": "staff"})
    token = client.post(f"{API}/auth/login", json={"username": "mt_staff", "password": "Staff#Mt2026aa"}).json()["data"]["access_token"]
    staff = {"Authorization": f"Bearer {token}"}
    client.put(f"{API}/auth/password", headers=staff, json={"old_password": "Staff#Mt2026aa", "new_password": "Staff#Mt2026bb"})
    token = client.post(f"{API}/auth/login", json={"username": "mt_staff", "password": "Staff#Mt2026bb"}).json()["data"]["access_token"]
    staff = {"Authorization": f"Bearer {token}"}

    assert base_data["room1"] in _tasks(client, staff)
    assert client.post(f"{API}/bills/generate", headers=staff, json={"period": CUR_MONTH_STR}).status_code == 403
    items = client.get(f"{API}/bills", headers=staff, params={"lease_id": lease["id"]}).json()["data"]["items"]
    assert items and all(item["tenant_id"] == base_data["tenant_id"] for item in items)
