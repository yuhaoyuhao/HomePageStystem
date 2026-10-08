"""全面评审 P2「安全与架构」后端部分的回归用例（TEST_TODAY=2026-09-29）。

B-01 审计 IP 不认客户端自填的 X-Forwarded-For；B-02 查看合同扫描件留痕；
B-03 公开收据不带账单备注；B-04 报修作废走唯一的 void_bill；B-06 留过痕的用户不能删。
"""
import io
from datetime import timedelta

from conftest import STAFF_PASSWORD, TODAY, bills_of
from app.services.audit import client_ip

API = "/api/v1"


def _staff(client, admin, username="p2_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "评审房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P2pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P2pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def _sign(client, admin, base_data, **extra):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=30)).isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1200", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _logs(client, admin, module, action):
    items = client.get(f"{API}/logs", headers=admin, params={"module": module, "page_size": 100}).json()["data"]["items"]
    return [log for log in items if log["action"] == action]


class _Req:
    def __init__(self, headers, host="10.0.0.5"):
        self.headers = headers
        self.client = type("C", (), {"host": host})()


def test_client_ip_ignores_client_supplied_forwarded_for():
    """B-01：最左段 XFF 是客户端自己填的；nginx 用 $remote_addr 覆盖的 X-Real-IP 才可信。"""
    forged = {"x-forwarded-for": "1.2.3.4, 203.0.113.9", "x-real-ip": "203.0.113.9"}
    assert client_ip(_Req(forged)) == "203.0.113.9"
    assert client_ip(_Req({"x-forwarded-for": "1.2.3.4"})) == "10.0.0.5", "没有 X-Real-IP 时取直连地址，不信 XFF"


def test_public_receipt_omits_bill_remark(client, admin, base_data):
    """B-03：备注里有内部手记，公开收据不能下发。"""
    lease = _sign(client, admin, base_data)
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "50", "due_date": TODAY.isoformat(),
        "remark": "内部手记：租客难缠",
    })
    assert r.status_code == 200, r.text
    bill = r.json()["data"]
    code = client.post(f"{API}/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
    resp = client.get(f"{API}/public/receipts/{code}")
    assert resp.status_code == 200
    assert "内部手记" not in resp.text and "remark" not in resp.json()["data"]["bill"]


def test_viewing_contract_scan_is_logged(client, admin, base_data):
    """B-02：扫描件含身份证，换发签名直链与带令牌下载都写操作日志，记到具体合同。"""
    staff_id, staff = _staff(client, admin)
    admin_id = client.get(f"{API}/auth/me", headers=admin).json()["data"]["id"]
    url = client.post(f"{API}/uploads", headers=admin, files={
        "file": ("contract.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 64), "image/png"),
    }).json()["data"]["url"]
    lease = _sign(client, admin, base_data, contract_files=[url])

    assert client.post(f"{API}/uploads/sign", headers=staff, json={"url": url}).status_code == 200
    assert client.get(url, headers=admin).status_code == 200

    logs = _logs(client, admin, "合同", "查看合同扫描件")
    assert len(logs) == 2
    assert {log["user_id"] for log in logs} == {staff_id, admin_id}
    assert all(log["detail"] == {"url": url, "lease_id": lease["id"]} for log in logs)


def test_delete_user_with_traces_is_refused(client, admin, base_data):
    """B-06：登录过的用户至少有一条日志；删掉后日志与流水查不到操作人，只能停用。"""
    uid, _ = _staff(client, admin)
    r = client.delete(f"{API}/users/{uid}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "user_has_records", r.text
    assert client.put(f"{API}/users/{uid}", headers=admin, json={"status": 0}).status_code == 200

    fresh = client.post(f"{API}/users", headers=admin, json={
        "username": "never_used", "real_name": "没用过", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    assert client.delete(f"{API}/users/{fresh}", headers=admin).status_code == 200, "从没留过痕的用户仍可删"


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


def test_tenant_moved_out_distinguishes_never_lived(client, admin, base_data):
    """D-04：没有占用合同时，退租过的是 moved_out，新建档或只有被取消合同的不是。"""
    lived = _sign(client, admin, base_data)
    assert client.post(f"{API}/leases/{lived['id']}/checkout", headers=admin, json={"compensation": "0"}).status_code == 200

    other = client.post(f"{API}/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    pending = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room2"], "tenant_id": other,
        "start_date": (TODAY + timedelta(days=10)).isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0",
    }).json()["data"]
    assert client.post(f"{API}/leases/{pending['id']}/cancel", headers=admin).status_code == 200
    fresh = client.post(f"{API}/tenants", headers=admin, json={"name": "王五", "phone": "13800000003"}).json()["data"]["id"]

    items = {t["id"]: t for t in client.get(f"{API}/tenants", headers=admin).json()["data"]["items"]}
    assert items[base_data["tenant_id"]]["moved_out"] is True
    assert items[other]["moved_out"] is False, "被取消的合同从没入住过"
    assert items[fresh]["moved_out"] is False
    assert client.get(f"{API}/tenants/{base_data['tenant_id']}", headers=admin).json()["data"]["moved_out"] is True
    assert client.get(f"{API}/tenants/{other}", headers=admin).json()["data"]["moved_out"] is False
