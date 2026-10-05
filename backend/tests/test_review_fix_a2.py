"""审查修复回归（A2）：出账并发、续约、取消合同、超期占用、权限与写接口细节。

业务日期固定在 2026-09-29（autouse 夹具拨钟，不依赖 TEST_TODAY），用例里的日期都是绝对日期。
编号对应审查总清单。
"""
import os
import threading
import time
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from conftest import STAFF_PASSWORD, bills_of, deposit_bill_of, pay_off, travel_to
from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.main import app
from app.models.models import Bill
from app.services.bill_service import generate_bills

API = "/api/v1"
DAY = date(2026, 9, 29)
DB_URL = os.environ["DATABASE_URL"]
_ENGINES = []


@pytest.fixture(autouse=True)
def _frozen_day(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def _session():
    eng = create_engine(DB_URL, pool_pre_ping=True)
    _ENGINES.append(eng)
    return sessionmaker(bind=eng)()


def _tenant(client, h, name, phone):
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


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


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _rent(client, h, lease_id, period=None, live=True):
    return [
        b for b in bills_of(client, h, lease_id)
        if b["type"] == "rent" and (period is None or b["period"] == period) and (not live or b["status"] != "voided")
    ]


def _staff(client, admin):
    client.post(f"{API}/users", headers=admin,
                json={"username": "a2_staff", "real_name": "房管员", "password": STAFF_PASSWORD, "role": "staff"})
    tok = client.post(f"{API}/auth/login", json={"username": "a2_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#A2fix2026"})
    tok = client.post(f"{API}/auth/login", json={"username": "a2_staff", "password": "Staff#A2fix2026"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


# ---------------------------------------------------------------- 4. 并发出账
def test_concurrent_generate_creates_one_rent_bill_per_lease(client, admin, base_data):
    _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    t2 = _tenant(client, admin, "李四", "13800000002")
    _lease(client, admin, base_data["room1"], t2, date(2026, 7, 1), date(2027, 6, 30))

    errors, results = [], []
    barrier = threading.Barrier(2)

    def worker():
        s = _session()
        try:
            barrier.wait(timeout=5)
            results.append(generate_bills(s, "2026-10")["created_count"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{type(e).__name__}: {e}")
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert not errors, errors
    assert sorted(results) == [0, 2], f"一个会话出 2 张，另一个在锁后看到已存在、出 0 张：{results}"
    s = _session()
    rows = s.query(Bill.lease_id).filter(Bill.period == "2026-10", Bill.type == "rent", Bill.status != "voided").all()
    s.close()
    assert len(rows) == 2, f"每份合同只能有一张 10 月租金单，实际 {rows}"
    # 路由层再出一次：幂等跳过
    assert _gen(client, admin, "2026-10")["created_count"] == 0


# ---------------------------------------------------------------- 5. 续约查重叠 + 锁
def test_renew_rejects_overlap_with_other_tenants_booking(client, admin, base_data):
    room, x = base_data["room1"], base_data["tenant_id"]
    y = _tenant(client, admin, "李四", "13800000002")
    _lease(client, admin, room, y, date(2026, 11, 1), date(2027, 10, 31), deposit="0")
    lx = _lease(client, admin, room, x, date(2026, 9, 1), date(2026, 10, 31), deposit="0")
    r = client.post(f"{API}/leases/{lx['id']}/renew", headers=admin, json={"end_date": "2027-03-31"})
    assert r.status_code == 400 and r.json()["error"] == "lease_overlap", r.text
    live = [l for l in client.get(f"{API}/leases", headers=admin, params={"room_id": room}).json()["data"]["items"]
            if l["status"] != "terminated"]
    assert len(live) == 2, "被拒的续约不能留下合同"


def test_concurrent_renew_creates_single_successor(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2026, 12, 31), deposit="0")
    codes = []
    barrier = threading.Barrier(4)

    def worker():
        c = TestClient(app, raise_server_exceptions=False)
        barrier.wait(timeout=5)
        codes.append(c.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-12-31"}).status_code)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    items = client.get(f"{API}/leases", headers=admin, params={"room_id": base_data["room1"]}).json()["data"]["items"]
    successors = [i for i in items if i["start_date"] == "2027-01-01"]
    assert len(successors) == 1, f"并发续约只能成一份：codes={codes}"
    assert sorted(codes) == [200, 400, 400, 400], codes


# ---------------------------------------------------------------- 6. 超期占用按月租逐月出账
def test_overstay_months_billed_full_and_checkout_month_prorated(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 3, 1), date(2026, 6, 30))
    assert lease["status"] == "expired"
    for p in ("2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"):
        _gen(client, admin, p)
    rent = {b["period"]: b["amount_due"] for b in _rent(client, admin, lease["id"])}
    assert rent == {p: 1000.0 for p in ("2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09")}, rent
    jul = _rent(client, admin, lease["id"], "2026-07")[0]
    assert "超期占用" in jul["remark"]

    s = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-15", "compensation": "0"}).json()["data"]
    assert s["prorated_rent"] == 500.0
    sep = _rent(client, admin, lease["id"], "2026-09")
    assert [b["amount_due"] for b in sep] == [500.0], "9 月由退租结算按天收（超期整月单被作废重开）"
    assert {b["period"] for b in _rent(client, admin, lease["id"])} >= {"2026-07", "2026-08"}
    # 退租后再出一遍：不重复
    assert _gen(client, admin, "2026-09")["created_count"] == 0
    assert _gen(client, admin, "2026-08")["created_count"] == 0


# ---------------------------------------------------------------- 7. 退租后补出漏出的历史账期
def test_generate_backfills_missed_period_after_checkout(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen(client, admin, "2026-07")
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0"})
    assert r.status_code == 200, r.text
    g = _gen(client, admin, "2026-08")
    assert g["created_count"] == 1
    assert [b["amount_due"] for b in _rent(client, admin, lease["id"], "2026-08")] == [1000.0]
    # 退租账期已由结算出单：不重复；退租之后的账期不出
    assert _gen(client, admin, "2026-09")["created_count"] == 0
    assert _gen(client, admin, "2026-10")["created_count"] == 0
    assert len(_rent(client, admin, lease["id"], "2026-09")) == 1


def test_generate_backfills_lease_closed_by_renewal(client, admin, base_data):
    old = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2026, 8, 31))
    _gen(client, admin, "2026-07")
    r = client.post(f"{API}/leases/{old['id']}/renew", headers=admin, json={"end_date": "2027-08-31"})
    assert r.status_code == 200, r.text
    new = r.json()["data"]
    old_now = client.get(f"{API}/leases/{old['id']}", headers=admin).json()["data"]
    assert old_now["status"] == "terminated" and old_now["checkout_date"] == "2026-08-31"
    _gen(client, admin, "2026-08")
    assert [b["amount_due"] for b in _rent(client, admin, old["id"], "2026-08")] == [1000.0]
    _gen(client, admin, "2026-09")
    assert _rent(client, admin, old["id"], "2026-09") == []
    assert [b["amount_due"] for b in _rent(client, admin, new["id"], "2026-09")] == [1000.0]


# ---------------------------------------------------------------- 8. 取消待生效合同作废租金单
def test_cancel_pending_voids_rent_bills(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 10, 15), date(2027, 10, 14))
    assert lease["status"] == "pending"
    assert _gen(client, admin, "2026-10")["created_count"] == 1
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    assert all(b["status"] == "voided" for b in _rent(client, admin, lease["id"], live=False))
    with travel_to(date(2026, 11, 5)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]
        assert od["items"] == []
        inv = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
        assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]
    # 押金已收 1000：退款单全额退押金
    refund = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]
    assert [b["amount_due"] for b in refund] == [1000.0]


def test_cancel_pending_refunds_prepaid_rent_as_overpaid(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 10, 15), date(2027, 10, 14),
                   deposit="800")
    _gen(client, admin, "2026-10")
    rent = _rent(client, admin, lease["id"], "2026-10")[0]
    pay_off(client, admin, rent["id"], "300")
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    rent_after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert rent_after["amount_due"] == 0.0 and rent_after["status"] == "paid", "合同未生效，已收租金全额退回"
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert refund["amount_due"] == 1100.0 and refund["detail"]["overpaid"] == 300.0
    assert refund["period"] == "2026-09", "退款单账期记在取消当月"
    inv = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
    assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]


# ---------------------------------------------------------------- 9. 押金/退还单改额仅管理员
def test_staff_cannot_edit_refund_or_deposit_amount(client, admin, base_data):
    staff = _staff(client, admin)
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


# ---------------------------------------------------------------- 20. 续约上调押金
def test_renew_deposit_increase_bills_difference(client, admin, base_data):
    a = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 10, 31), deposit="1000")
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-10-31", "deposit": "2000"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    deps = [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    assert [x["amount_due"] for x in deps] == [1000.0], "续约上调押金只就差额开单"
    assert deps[0]["due_date"] == "2026-11-01"
    pay_off(client, admin, deps[0]["id"], "1000")
    # 押金不变时不开单
    a2 = _lease(client, admin, base_data["room1"], _tenant(client, admin, "李四", "13800000002"),
                date(2026, 1, 1), date(2026, 10, 31))
    r = client.post(f"{API}/leases/{a2['id']}/renew", headers=admin, json={"end_date": "2027-10-31"})
    assert [x for x in bills_of(client, admin, r.json()["data"]["id"]) if x["type"] == "deposit"] == []


def test_renew_deposit_increase_settles_full_deposit(client, admin, base_data):
    """押金 1000 续成 2000 并补交差额后退租，应按 2000 结算（押金台账口径在 deposit_settlement）。"""
    a = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 10, 31), deposit="1000")
    b = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-10-31", "deposit": "2000"}).json()["data"]
    diff = next(x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit")
    pay_off(client, admin, diff["id"], "1000")
    detail = client.get(f"{API}/leases/{b['id']}", headers=admin).json()["data"]
    assert detail["deposit_paid"] == 2000.0, detail["deposit_paid"]
    with travel_to(date(2026, 11, 20)):
        s = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]
    assert s["deposit"] == 2000.0, s


# ---------------------------------------------------------------- 21. 作废与收款互斥
def test_void_waits_for_concurrent_payment_lock(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen(client, admin, "2026-10")
    bill_id = _rent(client, admin, lease["id"], "2026-10")[0]["id"]

    s = _session()
    bill = s.query(Bill).filter(Bill.id == bill_id).with_for_update().first()  # 模拟一笔进行中的收款
    result = {}

    def void():
        c = TestClient(app, raise_server_exceptions=False)
        result["resp"] = c.post(f"{API}/bills/{bill_id}/void", headers=admin)

    t = threading.Thread(target=void)
    t.start()
    time.sleep(1)
    assert t.is_alive(), "作废必须等账单行锁"
    bill.amount_received = Decimal("100")
    bill.status = "partial"
    s.commit()
    s.close()
    t.join(timeout=30)
    resp = result["resp"]
    assert resp.status_code == 400 and resp.json()["error"] == "bill_void_has_payments", resp.text


# ---------------------------------------------------------------- 29 / 50. 续约日期校验与初始状态
def test_renew_one_day_after_end_is_400(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2026, 12, 31), deposit="0")
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-01-01"})
    assert r.status_code == 400 and r.json()["error"] == "renew_date_invalid", r.text


def test_renew_into_past_uses_owner_initial_status(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 5, 1), date(2026, 6, 30), deposit="0")
    assert lease["status"] == "expired"
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2026-08-31"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "expired", "续到已过去的日期，新合同一出生就是到期待退租"
    old = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    assert old["status"] == "terminated"


def test_bill_update_accepts_money_max(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31))
    _gen(client, admin, "2026-10")
    bill = _rent(client, admin, lease["id"], "2026-10")[0]
    assert client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "99999999.99"}).status_code == 200
    assert client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "100000000"}).status_code == 422


# ---------------------------------------------------------------- 31. 收款备注
def test_payment_remark_persisted_and_returned(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31), pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin,
                    json={"amount": "500", "pay_method": "wechat", "remark": "先交一半"})
    assert r.status_code == 200 and r.json()["data"]["payment"]["remark"] == "先交一半"
    detail = client.get(f"{API}/bills/{dep['id']}", headers=admin).json()["data"]
    assert [p["remark"] for p in detail["payments"]] == ["先交一半"]
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "cash", "remark": "x" * 256})
    assert r.status_code == 422
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "deposit"})
    assert r.status_code == 422, "押金抵扣只由退租结算生成，手工收款不能选"


# ---------------------------------------------------------------- 41. 取消合同不算占用
def test_cancelled_lease_never_occupied(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 10, 1), date(2027, 4, 30), deposit="0")
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200 and r.json()["data"]["checkout_date"] == "2026-09-30"
    with travel_to(date(2026, 10, 6)):
        occ = client.get(f"{API}/reports/occupancy", headers=admin, params={"months": 1}).json()["data"]
        assert occ["rows"][-1]["occupied_room_days"] == 0
        assert _gen(client, admin, "2026-10")["created_count"] == 0, "从未入住的合同不出账"


# ---------------------------------------------------------------- 42. 写接口 effective_status 扣宽限
def test_mutation_responses_use_grace(client, admin, base_data):
    assert client.put(f"{API}/config", headers=admin, json={"items": {"overdue_grace_days": "5"}}).status_code == 200
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31), pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.put(f"{API}/bills/{dep['id']}", headers=admin, json={"due_date": "2026-09-27"})
    got = client.get(f"{API}/bills/{dep['id']}", headers=admin).json()["data"]
    assert r.json()["data"]["effective_status"] == got["effective_status"] == "unpaid"
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": "2026-09-27"})
    assert r.json()["data"]["effective_status"] == "unpaid"


# ---------------------------------------------------------------- 44 / 52. 列表参数与 Tab 计数
def test_expiring_within_bounded(client, admin, base_data):
    assert client.get(f"{API}/leases", headers=admin, params={"expiring_within": 5000000}).status_code == 422
    assert client.get(f"{API}/leases", headers=admin, params={"expiring_within": 30}).status_code == 200


def test_status_counts_have_all_and_refund_keys(client, admin, base_data):
    a = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="3000")
    _lease(client, admin, base_data["room1"], _tenant(client, admin, "李四", "13800000002"), date(2026, 11, 1), date(2027, 10, 31))
    client.post(f"{API}/leases/{a['id']}/checkout", headers=admin, json={"checkout_date": "2026-07-31", "compensation": "0"})
    leases = client.get(f"{API}/leases", headers=admin).json()["data"]
    counts = leases["summary"]["status_counts"]
    assert counts[""] == leases["total"] == 2
    bills = client.get(f"{API}/bills", headers=admin).json()["data"]["summary"]["status_counts"]
    refund_list = client.get(f"{API}/bills", headers=admin, params={"status": "refund"}).json()["data"]
    assert bills["refund"] == refund_list["total"] == 1


# ---------------------------------------------------------------- 10（配合 A3）. 月中换租两段读数各收各的
def test_turnover_month_new_tenant_segment_billed(client, admin, base_data):
    """A 9/10 退租（终读归 A），C 9/11 起租、月底读数归 C：出 9 月账时 C 收自己那段水电；
    A 的结算单不受影响。"""
    room = base_data["room2"]
    # 规则变化（ADR-0010）：水表不再新录，两段读数改用电表；院落电价设成原水价 4.50，数字不变
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text
    a = _lease(client, admin, room, base_data["tenant_id"], date(2026, 8, 1), date(2027, 7, 31))
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "billing_month": "2026-08", "reading_date": "2026-08-31"})
    assert r.status_code == 200, r.text
    _gen(client, admin, "2026-09")
    r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0", "electric_reading": "110"})
    assert r.status_code == 200, r.text
    a_bill = _rent(client, admin, a["id"], "2026-09")[0]
    assert a_bill["detail"]["electric"] == 45.0, a_bill["detail"]  # 10 度 × 4.50

    c = _lease(client, admin, room, _tenant(client, admin, "李四", "13800000002"),
               date(2026, 9, 11), date(2027, 9, 10))
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "billing_month": "2026-09", "reading_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    _gen(client, admin, "2026-09")
    cb = _rent(client, admin, c["id"], "2026-09")
    assert len(cb) == 1
    assert cb[0]["detail"]["electric"] == 90.0, cb[0]["detail"]  # 20 度 × 4.50
    assert cb[0]["amount_due"] == 756.67  # 666.67 + 90
    a_after = next(b for b in bills_of(client, admin, a["id"]) if b["id"] == a_bill["id"])
    assert a_after["amount_due"] == a_bill["amount_due"], "A 的结算单不变"


# ---------------------------------------------------------------- B 组收口：备注长度上限
def test_remark_lengths_bounded(client, admin, base_data):
    body = {"room_id": base_data["room1"], "tenant_id": base_data["tenant_id"], "start_date": "2026-10-10",
            "end_date": "2027-10-09", "rent_price": "1000", "deposit": "0"}
    assert client.post(f"{API}/leases", headers=admin, json={**body, "remark": "x" * 501}).status_code == 422
    r = client.post(f"{API}/leases", headers=admin, json={**body, "remark": "x" * 500})
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    assert client.post(f"{API}/leases/{lease['id']}/renew", headers=admin,
                       json={"end_date": "2028-10-09", "remark": "y" * 501}).status_code == 422
    assert client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"remark": "z" * 201}).status_code == 422
    # 原备注已满 500，取消时追加流程记录不得撞列宽
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["remark"].endswith("合同取消（未生效）") and len(r.json()["data"]["remark"]) == 500


def test_meta_exposes_manual_pay_methods(client, admin):
    data = client.get(f"{API}/meta/enums", headers=admin).json()["data"]
    assert data["manual_pay_methods"] == ["cash", "wechat", "alipay", "bank"]
    assert "deposit" in data["pay_method"], "标签表仍含押金抵扣，供流水展示"
