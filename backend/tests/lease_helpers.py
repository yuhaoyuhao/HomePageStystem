"""测试共用的签约 / 出账 / 收款辅助（经 HTTP 接口，与被测代码走同一条路）。

原先放在 test_fix_round_f3.py，被其他测试文件跨文件 import；按所有者重组测试时单独成文件。
`needs_frozen_today`：算例按 TEST_TODAY=2026-09-29 编排的用例在别的日期跳过。
"""
from datetime import date

import pytest

from conftest import bills_of, FROZEN_TODAY


needs_frozen_today = pytest.mark.skipif(
    FROZEN_TODAY != date(2026, 9, 29), reason="算例按 TEST_TODAY=2026-09-29 编排"
)


def _room(client, admin, base_data, room_no, rent="1000", electric_price=None):
    payload = {"courtyard_id": base_data["courtyard_id"], "room_no": room_no, "rent_price": rent}
    if electric_price is not None:
        payload["electric_price"] = electric_price
    r = client.post("/api/v1/rooms", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


_phone_seq = iter(range(13900000000, 13999999999))


def _tenant(client, admin, name):
    r = client.post("/api/v1/tenants", headers=admin, json={"name": name, "phone": str(next(_phone_seq))})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _lease_payload(room_id, tenant_id, start, end, **over):
    payload = {
        "room_id": room_id, "tenant_id": tenant_id,
        "start_date": str(start), "end_date": str(end),
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
    }
    payload.update(over)
    return payload


def _sign(client, admin, room_id, tenant_id, start, end, **over):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(room_id, tenant_id, start, end, **over))
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _generate(client, admin, period):
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _invariants_ok(client, admin):
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}
    assert data["ok"], f"自检不通过：{broken}"


def _rent_bills(client, admin, lease_id):
    return [b for b in bills_of(client, admin, lease_id) if b["type"] == "rent" and b["status"] != "voided"]


def _pay(client, admin, bill_id, amount):
    r = client.post(f"/api/v1/bills/{bill_id}/pay", headers=admin, json={"amount": str(amount), "pay_method": "cash"})
    assert r.status_code == 200, r.text


def _overstay_then_renew(client, admin, base_data, renew_body):
    """A 3/1~6/30 月租 1000 到期未退，出 3~9 月账单（7/8/9 为超期占用单），收 7 月，录 8 月电表，再补办续约。"""
    room = _room(client, admin, base_data, "R03", electric_price="1.50")
    tenant = _tenant(client, admin, "超期续约")
    a = _sign(client, admin, room, tenant, "2026-03-01", "2026-06-30")
    assert a["status"] == "expired"
    # 8 月电表：7/31 基准（归 A，超期占用期间）+ 8/31 读数 → 电费 150
    for reading, when, period in (("100", "2026-07-31", "2026-07"), ("200", "2026-08-31", "2026-08")):
        r = client.post("/api/v1/meter-readings", headers=admin, json={
            "room_id": room, "meter_type": "electric", "reading": reading,
            "reading_date": when, "billing_month": period})
        assert r.status_code == 200, r.text
    for m in range(3, 10):
        _generate(client, admin, f"2026-{m:02d}")
    a_rent = {b["period"]: b for b in _rent_bills(client, admin, a["id"])}
    assert set(a_rent) == {f"2026-{m:02d}" for m in range(3, 10)}
    assert a_rent["2026-08"]["amount_due"] == 1150.0  # 超期租金 1000 + 电费 150
    _pay(client, admin, a_rent["2026-07"]["id"], 1000)

    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin, json=renew_body)
    assert r.status_code == 200, r.text
    return room, a, r.json()["data"]


def _overstay_partial_then_renew(client, admin, base_data, paid, new_rent):
    """A 3/1~6/30 月租 1000 到期未退，出 3~9 月（7/8/9 为超期整月单），7 月只收 `paid`，再续约到 2027-06-30。"""
    room = _room(client, admin, base_data, "G2OV")
    tenant = _tenant(client, admin, "降租承接")
    a = _sign(client, admin, room, tenant, "2026-03-01", "2026-06-30")
    for m in range(3, 10):
        _generate(client, admin, f"2026-{m:02d}")
    a_rent = {b["period"]: b for b in _rent_bills(client, admin, a["id"])}
    _pay(client, admin, a_rent["2026-07"]["id"], paid)
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": "2027-06-30", "rent_price": new_rent})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    return a, b, {x["period"]: x for x in _rent_bills(client, admin, b["id"])}
