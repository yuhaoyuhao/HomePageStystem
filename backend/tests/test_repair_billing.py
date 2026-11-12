"""报修工单的维修费账单（所有者 `services/repair_billing`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import timedelta
from decimal import Decimal

from conftest import bills_of, STAFF_PASSWORD, TODAY
from app.core.database import SessionLocal
from app.models.models import Bill, PaymentRecord

API = "/api/v1"


def _logs(client, admin, module, action):
    items = client.get(f"{API}/logs", headers=admin, params={"module": module, "page_size": 100}).json()["data"]["items"]
    return [log for log in items if log["action"] == action]


def _sign(client, admin, base_data, **extra):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=30)).isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1200", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _staff(client, admin, username="p2_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "评审房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P2pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P2pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def sign(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def test_repair_void_goes_through_shared_void_bill(client, admin, base_data):
    """B-04：房管员改成房东承担时作废维修费单，走 bill_service.void_bill（同一份护栏与日志）。"""
    staff_id, staff = _staff(client, admin)
    lease = _sign(client, admin, base_data)
    order = client.post(f"{API}/repairs", headers=staff, json={
        "room_id": base_data["room1"], "category": "door_window", "title": "玻璃破裂",
    }).json()["data"]
    done = client.put(f"{API}/repairs/{order['id']}", headers=staff,
                      json={"status": "processing"}).json()["data"]
    done = client.put(f"{API}/repairs/{order['id']}", headers=staff,
                      json={"status": "done", "cost": "180", "cost_bearer": "tenant"}).json()["data"]
    assert done["bill_id"]

    r = client.put(f"{API}/repairs/{order['id']}", headers=staff, json={"status": "processing", "cost_bearer": "landlord"})
    assert r.status_code == 200, r.text
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == done["bill_id"])
    assert bill["status"] == "voided"
    assert bill["remark"].endswith(f"维修费改为房东承担（工单 {order['order_no']}），账单作废")
    voids = _logs(client, admin, "账单", "作废")
    assert len(voids) == 1 and voids[0]["detail"]["reason"] == f"维修费改为房东承担（工单 {order['order_no']}）"
    assert voids[0]["user_id"] == staff_id


def test_repair_bill_follows_bearer_cost_and_cancel(client, admin, base_data):
    h, room = admin, base_data["room1"]
    sign(client, h, room, base_data["tenant_id"], "2026-09-01", "2027-08-31")
    oid = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "砸坏门"}).json()["data"]["id"]
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "cost": "100", "cost_bearer": "tenant"})
    bill_id = r.json()["data"]["bill_id"]
    assert bill_id

    # 重开并改费用：账单金额跟随，仍是同一张单
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing", "cost": "150"})
    assert r.status_code == 200, r.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]
    assert bill["amount_due"] == 150 and bill["status"] == "unpaid"

    # 改为房东承担 + 300，再完成：租客账单作废，不再重复出单
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"cost_bearer": "landlord", "cost": "300"})
    assert r.status_code == 200, r.text
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["bill_id"] == bill_id
    assert client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]["status"] == "voided"
    summ = client.get(f"{API}/repairs", headers=h).json()["data"]["summary"]
    assert summ["landlord_cost_total"] == 300

    # 再改回租客承担：重新出一张有效账单
    client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "cost_bearer": "tenant"})
    new_bill_id = r.json()["data"]["bill_id"]
    assert new_bill_id and new_bill_id != bill_id
    new_bill = client.get(f"{API}/bills/{new_bill_id}", headers=h).json()["data"]
    assert new_bill["amount_due"] == 300 and new_bill["status"] == "unpaid"
    # 只改处理结果文字不出新单
    client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "result": "已更换门锁"})
    assert r.json()["data"]["bill_id"] == new_bill_id

    # 取消路径：账单作废
    oid2 = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "误报"}).json()["data"]["id"]
    b2 = client.put(f"{API}/repairs/{oid2}", headers=h,
                    json={"status": "done", "cost": "50", "cost_bearer": "tenant"}).json()["data"]["bill_id"]
    client.put(f"{API}/repairs/{oid2}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid2}", headers=h, json={"status": "cancelled"})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/bills/{b2}", headers=h).json()["data"]["status"] == "voided"


def test_repair_bill_with_payment_blocks_changes(client, admin, base_data):
    h, room = admin, base_data["room1"]
    sign(client, h, room, base_data["tenant_id"], "2026-09-01", "2027-08-31")
    oid = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "水管"}).json()["data"]["id"]
    bill_id = client.put(f"{API}/repairs/{oid}", headers=h,
                         json={"status": "done", "cost": "100", "cost_bearer": "tenant"}).json()["data"]["bill_id"]
    r = client.post(f"{API}/bills/{bill_id}/pay", headers=h, json={"amount": "40", "pay_method": "cash"})
    assert r.status_code == 200, r.text

    for body in ({"status": "processing", "cost_bearer": "landlord"},
                 {"status": "processing", "cost": "80"},
                 {"status": "cancelled"}):
        client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
        r = client.put(f"{API}/repairs/{oid}", headers=h, json=body)
        assert r.status_code == 400, (body, r.text)
        assert r.json()["error"] == "repair_bill_has_payments"
        assert "退款" in r.json()["message"]
    bill = client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]
    assert bill["amount_due"] == 100 and bill["status"] != "voided"
    # 不动承担方/费用的编辑照常通过
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "result": "已修好"})
    assert r.status_code == 200, r.text


def test_repair_cannot_void_bill_with_refunded_payment_history(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    response = client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "维修"})
    assert response.status_code == 200, response.text
    order_id = response.json()["data"]["id"]
    response = client.put(f"{API}/repairs/{order_id}", headers=admin,
                          json={"status": "done", "cost": "100", "cost_bearer": "tenant"})
    assert response.status_code == 200, response.text
    bill_id = response.json()["data"]["bill_id"]
    response = client.post(f"{API}/bills/{bill_id}/pay", headers=admin, json={"amount": "100", "pay_method": "cash"})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        bill = db.get(Bill, bill_id)
        payment = db.query(PaymentRecord).filter(PaymentRecord.bill_id == bill_id).one()
        db.add(PaymentRecord(
            bill_id=bill.id, amount=-payment.amount, pay_method=payment.pay_method,
            direction="out", paid_at=payment.paid_at, refund_of_payment_id=payment.id,
            refund_effect="restore_due",
        ))
        bill.amount_received = Decimal("0")
        bill.status = "unpaid"
        bill.paid_at = None
        db.commit()

    response = client.put(f"{API}/repairs/{order_id}", headers=admin,
                          json={"status": "processing", "cost_bearer": "landlord"})
    assert response.status_code == 400, response.text
    order = client.get(f"{API}/repairs/{order_id}", headers=admin).json()["data"]
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert order["status"] == "done" and order["cost_bearer"] == "tenant"
    assert bill["status"] == "unpaid" and bill["amount_due"] == 100
    response = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "25", "due_date": TODAY.isoformat(),
    })
    assert response.status_code == 200, response.text
    other_id = response.json()["data"]["id"]
    response = client.post(f"{API}/bills/{other_id}/void", headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "voided"
