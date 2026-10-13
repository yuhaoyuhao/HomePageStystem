"""权限、审计、登录与上传安全。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import io
import logging
from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import bills_of, deposit_bill_of, pay_off, STAFF_PASSWORD, TODAY
from tests.lease_helpers import needs_frozen_today

from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.services.audit import client_ip

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def pay(client, h, bill_id, amount, **kw):
    body = {"amount": str(amount), "pay_method": "cash", **kw}
    return client.post(f"{API}/bills/{bill_id}/pay", headers=h, json=body)


def staff_headers(client, admin):
    client.post(f"{API}/users", headers=admin,
                json={"username": "f2_staff", "real_name": "F2房管", "password": STAFF_PASSWORD, "role": "staff"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#F2pass2026"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": "Staff#F2pass2026"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def sign(client, h, room, tenant, start="2026-09-01", end="2027-08-31", rent="1000", deposit="0", **kw):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0",
    }
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


class _Req:
    def __init__(self, headers, host="10.0.0.5"):
        self.headers = headers
        self.client = type("C", (), {"host": host})()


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


def _staff_p2s(client, admin, username="p2_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "评审房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P2pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P2pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def _staff_p3(client, admin, username="p3_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P3pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P3pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def _tenant(client, h, name, phone):
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@pytest.fixture()
def frozen_day_0929(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def _lease(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": str(start), "end_date": str(end),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    }
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


def _staff_a2(client, admin):
    client.post(f"{API}/users", headers=admin,
                json={"username": "a2_staff", "real_name": "房管员", "password": STAFF_PASSWORD, "role": "staff"})
    tok = client.post(f"{API}/auth/login", json={"username": "a2_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#A2fix2026"})
    tok = client.post(f"{API}/auth/login", json={"username": "a2_staff", "password": "Staff#A2fix2026"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@needs_frozen_today
def test_partially_paid_deposit_amount_admin_only(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], deposit="1000")
    dep = next(b for b in bills_of(client, h, lease) if b["type"] == "deposit")
    assert pay(client, h, dep["id"], "300").status_code == 200
    staff = staff_headers(client, admin)
    r = client.put(f"{API}/bills/{dep['id']}", headers=staff, json={"amount_due": "500"})
    assert r.status_code == 403 and r.json()["error"] == "admin_required"
    # 房管员改应缴日不动钱，照常可改
    assert client.put(f"{API}/bills/{dep['id']}", headers=staff, json={"due_date": "2026-09-10"}).status_code == 200
    r = client.put(f"{API}/bills/{dep['id']}", headers=h, json={"amount_due": "300"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid"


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
    staff_id, staff = _staff_p2s(client, admin)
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


def test_password_over_72_bytes_rejected(client, admin):
    """B-09：bcrypt 只取前 72 字节，超出的部分会被静默截断。"""
    r = client.post(f"{API}/users", headers=admin, json={
        "username": "long_pwd", "real_name": "长密码", "password": "密" * 30, "role": "staff",
    })
    assert r.status_code == 422 and "72 字节" in r.json()["message"], r.text


def test_unknown_username_still_runs_bcrypt(client, monkeypatch):
    """B-09：用户名不存在也跑一次 bcrypt，响应时间不再泄露账号是否存在。"""
    from app.api.v1 import auth

    calls = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    assert client.post(f"{API}/auth/login", json={"username": "nobody", "password": "whatever1"}).status_code == 400
    assert calls == [auth._DUMMY_HASH]


def test_attachment_fields_only_accept_upload_paths(client, admin, base_data):
    """B-10：附件 / 图片只认上传接口生成的路径，外部链接不能存成「合同扫描件」。"""
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", "contract_files": ["https://evil.example/scan.pdf"],
    })
    assert r.status_code == 422, r.text
    r = client.post(f"{API}/repairs", headers=admin, json={
        "room_id": base_data["room1"], "title": "漏水", "images": ["javascript:alert(1)"],
    })
    assert r.status_code == 422, r.text


def test_cost_report_open_to_staff(client, admin, base_data):
    """B-18：维修成本对房管员开放（收入报表、工作台本来就开放）；删水费房管员也能删（产品决定）。"""
    _, staff = _staff_p3(client, admin)
    assert client.get(f"{API}/reports/cost", headers=staff).status_code == 200
    assert client.delete(f"{API}/water-charges/999999", headers=staff).status_code == 404


def test_upload_content_must_match_extension(client, admin):
    """B-21：改了扩展名的任意文件不能落盘。"""
    r = client.post(f"{API}/uploads", headers=admin, files={"file": ("scan.pdf", io.BytesIO(b"MZ\x90\x00"), "application/pdf")})
    assert r.status_code == 400 and r.json()["error"] == "upload_content_mismatch", r.text


@pytest.mark.usefixtures("frozen_day_0929")
def test_staff_cannot_edit_refund_or_deposit_amount(client, admin, base_data):
    staff = _staff_a2(client, admin)
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="3000")
    client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"checkout_date": "2026-07-31", "compensation": "0"})
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    r = client.put(f"{API}/bills/{refund['id']}", headers=staff, json={"amount_due": "9999"})
    assert r.status_code == 403 and r.json()["error"] == "admin_required"
    # 不动钱的字段房管员照常可改
    r = client.put(f"{API}/bills/{refund['id']}", headers=staff, json={"remark": "约周五退"})
    assert r.status_code == 200, r.text

    other = _lease(client, admin, base_data["room1"], _tenant(client, admin, "李四", "13800000002"),
                   date(2026, 10, 1), date(2027, 9, 30), pay_deposit=False)
    dep = deposit_bill_of(client, admin, other["id"])
    r = client.put(f"{API}/bills/{dep['id']}", headers=staff, json={"amount_due": "1"})
    assert r.status_code == 403
    r = client.put(f"{API}/bills/{dep['id']}", headers=admin, json={"amount_due": "900"})
    assert r.status_code == 200 and r.json()["data"]["amount_due"] == 900.0


def test_init_admin_password_not_logged(client, caplog):
    from app.core.database import SessionLocal
    from app.core.init_db import init_db
    from app.models.models import SysUser

    db = SessionLocal()
    try:
        db.query(SysUser).delete()
        db.commit()
    finally:
        db.close()
    with caplog.at_level(logging.INFO, logger="app.init"):
        init_db()
    text = caplog.text
    assert "已创建默认管理员" in text
    assert "admin123" not in text
