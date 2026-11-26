"""页面据以「不摆注定被拒的按钮、不自己推断状态」的只读字段。

规则仍各有一个所有者：抄表缺项归 utility_billing.missing_entries，删除护栏归 rooms._delete_blockers
（delete_room 同一份），院落删除护栏归 courtyards，「该跟进续约」归 succession.needs_renewal_follow_up。
这里只验证字段与所有者的结论一致。
"""
from datetime import timedelta

import pytest

from app.domain import floor_plan
from conftest import CUR_MONTH_STR, TODAY

API = "/api/v1"


def _lease(client, admin, room_id, tenant_id, end_days=300):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room_id, "tenant_id": tenant_id,
        "start_date": (TODAY - timedelta(days=40)).isoformat(),
        "end_date": (TODAY + timedelta(days=end_days)).isoformat(),
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly",
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_meter_sheet_rows_carry_missing_entries(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR}).json()["data"]
    row = next(r for r in sheet if r["lease_id"] == lease["id"])
    assert row["missing"] == ["electric", "water"]
    assert row["locked"] is False

    # 只存了水费：电表仍缺。以前页面从格子推断，这种户会显示「已录入」
    r = client.post(f"{API}/water-charges/batch", headers=admin, json={
        "period": CUR_MONTH_STR, "items": [{"lease_id": lease["id"], "amount": "30"}],
    })
    assert r.status_code == 200, r.text
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR}).json()["data"]
    assert next(r for r in sheet if r["lease_id"] == lease["id"])["missing"] == ["electric"]


def test_room_deletable_matches_delete_guard(client, admin, base_data):
    room1, room2 = base_data["room1"], base_data["room2"]
    _lease(client, admin, room1, base_data["tenant_id"])
    items = client.get(f"{API}/rooms", headers=admin, params={"page_size": 100}).json()["data"]["items"]
    flags = {item["id"]: item["deletable"] for item in items}
    assert flags[room1] is False
    detail = client.get(f"{API}/rooms/{room1}/detail", headers=admin).json()["data"]["room"]
    assert detail["deletable"] is False
    r = client.delete(f"{API}/rooms/{room1}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "room_has_leases"
    # 另一间房的删除结果与它的 deletable 一致
    r = client.delete(f"{API}/rooms/{room2}", headers=admin)
    assert (r.status_code == 200) == flags[room2], r.text


def test_courtyard_deletable_follows_room_count(client, admin, base_data):
    courtyards = client.get(f"{API}/courtyards", headers=admin).json()["data"]
    assert all(c["deletable"] is (c["room_count"] == 0) for c in courtyards)
    with_rooms = next(c for c in courtyards if c["room_count"])
    r = client.put(f"{API}/courtyards/{with_rooms['id']}", headers=admin, json={
        "name": with_rooms["name"], "address": with_rooms["address"],
        "water_price": with_rooms["water_price"], "electric_price": with_rooms["electric_price"],
    })
    assert r.status_code == 200, r.text
    assert r.json()["data"]["deletable"] is False


def test_board_needs_renewal_uses_reminder_days(client, admin, base_data):
    soon = _lease(client, admin, base_data["room1"], base_data["tenant_id"], end_days=10)
    board = client.get(f"{API}/rooms/board", headers=admin).json()["data"]
    rooms = {room["id"]: room for c in board["courtyards"] for room in c["rooms"]}
    assert rooms[soon["room_id"]]["board"]["needs_renewal"] is True
    assert rooms[base_data["room2"]]["board"]["needs_renewal"] is False


def test_floor_plan_error_names_the_room():
    with pytest.raises(floor_plan.LayoutError, match="A103"):
        floor_plan.validate([[7, None, 7]], [7], {7: "A103"})


def test_board_collect_only_offers_the_current_lease_bills(client, admin, base_data):
    """看板「收款」只收现任租客的单：前任退租后还在追缴的单另算，不混进 arrears_bill_ids。"""
    from datetime import timedelta
    from conftest import TODAY

    def sign(start, end, tenant_id):
        r = client.post("/api/v1/leases", headers=admin, json={
            "room_id": base_data["room1"], "tenant_id": tenant_id, "start_date": start.isoformat(), "end_date": end.isoformat(),
            "rent_price": "1200", "deposit": "0", "electric_deposit": "0", "payment_cycle": "monthly", "payment_day": 1,
        })
        assert r.status_code == 200, r.text
        return r.json()["data"]

    # 前任：手工开一张赔偿单，退租后照样追缴（押金 0，抵不掉）
    first = sign(TODAY - timedelta(days=90), TODAY + timedelta(days=200), base_data["tenant_id"])
    r = client.post("/api/v1/bills", headers=admin, json={
        "lease_id": first["id"], "type": "compensation", "amount_due": "300", "period": TODAY.strftime("%Y-%m"),
        "due_date": TODAY.isoformat(),
    })
    assert r.status_code == 200, r.text
    old_bill = r.json()["data"]["id"]
    assert client.post(f"/api/v1/leases/{first['id']}/checkout", headers=admin, json={"checkout_date": (TODAY - timedelta(days=5)).isoformat()}).status_code == 200

    other = client.post("/api/v1/tenants", headers=admin, json={"name": "新租客", "phone": "13800000099"}).json()["data"]["id"]
    second = sign(TODAY - timedelta(days=5), TODAY + timedelta(days=300), other)

    board = client.get("/api/v1/rooms/board", headers=admin).json()["data"]
    room = next(r for c in board["courtyards"] for r in c["rooms"] if r["id"] == base_data["room1"])
    assert room["current_lease"]["id"] == second["id"]
    assert old_bill not in room["board"]["arrears_bill_ids"]
    assert room["board"]["arrears_other_count"] >= 1
    assert isinstance(board["reminder_days"], int)
