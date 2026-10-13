"""院落 / 房间 / 租客 / 报修档案的录入与删除护栏（ADR-0006）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import TODAY
from tests.lease_helpers import needs_frozen_today

from app.core.database import SessionLocal
from app.main import app

API = "/api/v1"


def sign_f2(client, h, room, tenant, start="2026-09-01", end="2027-08-31", rent="1000", deposit="0", **kw):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0",
    }
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def generate(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text


def _sign(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.fixture()
def raw(client):
    """不把服务端异常抛进测试，500 以真实响应出现。"""
    return TestClient(app, raise_server_exceptions=False)


def sign_b(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@needs_frozen_today
def test_keyword_wildcards_are_literal(client, admin, base_data):
    h = admin
    sign_f2(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    client.post(f"{API}/repairs", headers=h, json={"room_id": base_data["room1"], "title": "水龙头漏水"})
    for path in ("bills", "leases", "rooms", "tenants", "repairs"):
        for kw in ("%", "_", "1_1", "!"):
            r = client.get(f"{API}/{path}", headers=h, params={"keyword": kw})
            assert r.status_code == 200, (path, kw, r.text)
            assert r.json()["data"]["total"] == 0, (path, kw)
    # 正常关键字照常命中
    assert client.get(f"{API}/rooms", headers=h, params={"keyword": "10"}).json()["data"]["total"] == 2
    assert client.get(f"{API}/bills", headers=h, params={"keyword": "张"}).json()["data"]["total"] >= 1
    assert client.get(f"{API}/leases", headers=h, params={"keyword": "101"}).json()["data"]["total"] == 1


def test_repair_title_blank_and_tenant_blank_id_card(client, admin, base_data):
    """B-13：报修标题全是空格拒收；编辑租客时证件号填空格 = 不修改，不再把原证件号清掉。"""
    assert client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "   "}).status_code == 422
    tid = base_data["tenant_id"]
    r = client.put(f"{API}/tenants/{tid}", headers=admin, json={"name": "张三", "phone": "13800000001", "id_card_no": "   "})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]["has_id_card"] is True


def test_room_edit_keeps_images_and_cannot_move_courtyard_with_leases(client, admin, base_data):
    """B-14：编辑不传 images 不清空；B-22：有合同的房间不能改到别的院落（历史报表会跟着搬）。"""
    from app.models.models import Room

    with SessionLocal() as db:
        db.get(Room, base_data["room1"]).images = ["/api/v1/uploads/202609/" + "a" * 32 + ".png"]
        db.commit()
    body = {"courtyard_id": base_data["courtyard_id"], "room_no": "101", "rent_price": "1200"}
    assert client.put(f"{API}/rooms/{base_data['room1']}", headers=admin, json=body).status_code == 200
    with SessionLocal() as db:
        assert db.get(Room, base_data["room1"]).images == ["/api/v1/uploads/202609/" + "a" * 32 + ".png"]

    _sign(client, admin, base_data)
    other = client.post(f"{API}/courtyards", headers=admin, json={"name": "二号院", "address": "x"}).json()["data"]["id"]
    r = client.put(f"{API}/rooms/{base_data['room1']}", headers=admin, json={**body, "courtyard_id": other})
    assert r.status_code == 400 and r.json()["error"] == "room_has_leases", r.text


def test_tenant_gender_defaults_to_unknown(client, admin):
    """C-26：不填性别 = 未填（0），不再默认记成男；显式传 null 也一样；标签从 /meta/enums 下发。"""
    tid = client.post(f"{API}/tenants", headers=admin, json={"name": "未填性别", "phone": "13800000077"}).json()["data"]["id"]
    assert client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]["gender"] == 0
    tid2 = client.post(f"{API}/tenants", headers=admin, json={"name": "传空性别", "phone": "13800000078", "gender": None}).json()["data"]["id"]
    assert client.get(f"{API}/tenants/{tid2}", headers=admin).json()["data"]["gender"] == 0
    gender = client.get(f"{API}/meta/enums", headers=admin).json()["data"]["gender"]
    assert gender == {"1": "男", "2": "女", "unknown": "未填"}


def test_delete_room_with_meter_reading_rejected(client, admin, base_data, raw):
    r = client.post(f"{API}/meter-readings", headers=admin,
                    json={"room_id": base_data["room2"], "meter_type": "electric", "reading": "10", "billing_month": "2026-09"})  # 水表不再新录（ADR-0010），用电表
    assert r.status_code == 200, r.text
    r = raw.delete(f"{API}/rooms/{base_data['room2']}", headers=admin)
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "room_has_records" and "抄表记录" in r.json()["message"]


def test_delete_room_with_repair_rejected(client, admin, base_data, raw):
    r = client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room2"], "title": "空房漏水"})
    assert r.status_code == 200, r.text
    r = raw.delete(f"{API}/rooms/{base_data['room2']}", headers=admin)
    assert r.status_code == 400, r.text
    assert "报修工单" in r.json()["message"]


def test_delete_clean_room_still_allowed(client, admin, base_data):
    assert client.delete(f"{API}/rooms/{base_data['room2']}", headers=admin).status_code == 200


def test_blacklist_remark_total_and_room_bad_courtyard(client, admin, base_data, raw):
    tid = base_data["tenant_id"]
    r = raw.put(f"{API}/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "欠" * 501})
    assert r.status_code == 422, r.text
    # 单次合规但累加超过 500
    assert client.put(f"{API}/tenants/{tid}/blacklist", headers=admin,
                      json={"is_blacklist": True, "remark": "欠" * 400}).status_code == 200
    r = raw.put(f"{API}/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": False, "remark": "还" * 200})
    assert r.status_code == 400 and r.json()["error"] == "tenant_remark_too_long", r.text
    # 被拒时黑名单状态不变
    t = client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]
    assert t["is_blacklist"] is True and len(t["remark"]) == 400

    r = raw.put(f"{API}/rooms/{base_data['room1']}", headers=admin,
                json={"courtyard_id": 999999, "room_no": "101", "rent_price": "1"})
    assert r.status_code == 404 and r.json()["error"] == "courtyard_not_found", r.text


def test_room_keyword_total_not_inflated(client, admin, base_data):
    h, room = admin, base_data["room1"]
    lid = sign_b(client, h, room, base_data["tenant_id"], "2026-09-01", "2026-12-31")
    assert client.post(f"{API}/leases/{lid}/renew", headers=h, json={"end_date": "2027-12-31"}).status_code == 200
    kw = client.get(f"{API}/rooms", headers=h, params={"keyword": "张三"}).json()["data"]
    assert kw["total"] == 1 and [i["id"] for i in kw["items"]] == [room]
    by_no = client.get(f"{API}/rooms", headers=h, params={"keyword": "102"}).json()["data"]
    assert by_no["total"] == 1
