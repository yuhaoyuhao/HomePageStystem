"""审查修复 A1 的回归用例（TEST_TODAY=2026-09-29）。

覆盖：#1 退租押金抵扣核销欠缴、#2 并发退租、#11 退还多缴不计收入、#12 非月付带读数退租
自检误报、#16 退租保留手工减免、#17 部分收押金退租后不再追缴、#19 退租后补开的赔偿单
照常追缴、#22 逾期两种求值形态一致、#23 空置/入住率不算建档前、#24 已续约不计即将到期、
#49 refund 恰为 0 不提示「另付 0」、#20 续约差额押金与前驱押金合并。
"""
import os
import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from conftest import TODAY, bills_of, deposit_bill_of, pay_off, travel_to
from app.core.errors import AppError
from app.domain import overdue
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease, PaymentRecord
from app.services.bill_service import checkout_settlement

API = "/api/v1"


def _lease(client, admin, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room, "tenant_id": tenant, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


def _gen(client, admin, period):
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _checkout(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _invariants(client, admin):
    data = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c for c in data["checks"]}


def _refund_all(client, admin, lease_id):
    refund = next(b for b in bills_of(client, admin, lease_id) if b["type"] == "deposit_refund")
    r = client.post(f"{API}/bills/{refund['id']}/refund", headers=admin,
                    json={"amount": str(refund["amount_due"]), "pay_method": "cash"})
    assert r.status_code == 200, r.text
    return refund


# ---------------------------------------------------------------- #1 押金抵扣核销欠缴
def test_checkout_offsets_arrears_from_deposit(client, admin, base_data):
    """当月租金未交即退租：欠缴从押金里扣，被扣的账单要核销，不再进逾期/账龄，在手押金归零。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout(client, admin, lease["id"])
    assert s["unpaid_total"] > 0 and 0 < s["refund"] < 1000
    _refund_all(client, admin, lease["id"])

    rent = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided"]
    assert rent and all(b["status"] == "paid" for b in rent), rent
    payments = client.get(f"{API}/bills/{rent[0]['id']}", headers=admin).json()["data"]
    with travel_to(TODAY + timedelta(days=3)):
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
        dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
        checks = _invariants(client, admin)
    assert dash["kpi"]["overdue_count"] == 0 and dash["kpi"]["overdue_amount"] == 0.0
    assert all(b["count"] == 0 for b in dash["aging"])
    assert dep["holding"] == 0.0, dep
    assert dep["applied"] == s["unpaid_total"], dep
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}
    assert payments["amount_received"] == payments["amount_due"]


def test_checkout_offset_records_deposit_pay_method(client, admin, base_data):
    """抵扣落成 pay_method=deposit 的收款流水，金额 = 欠缴，计入收入口径。"""
    from app.core.database import SessionLocal

    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout(client, admin, lease["id"])
    db = SessionLocal()
    try:
        recs = db.query(PaymentRecord).join(Bill).filter(Bill.lease_id == lease["id"], PaymentRecord.pay_method == "deposit").all()
        assert len(recs) == 1 and float(recs[0].amount) == s["unpaid_total"]
        assert recs[0].direction == "in" and recs[0].idempotency_key.startswith("dep-offset:")
    finally:
        db.close()
    inc = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]
    assert inc["total"]["received"] == s["unpaid_total"], "押金转成租金收入，计入收入"


def test_checkout_deposit_insufficient_partial_offset(client, admin, base_data):
    """押金不够扣：押金全部抵扣，剩余欠缴照常追缴；在手押金为 0，自检不报。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300), deposit="300")
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout(client, admin, lease["id"])
    assert s["refund"] < 0 and "另付" in s["note"]
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided")
    assert rent["status"] == "partial" and rent["amount_received"] == 300.0
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0
    checks = _invariants(client, admin)
    assert checks["terminated_unpaid"]["ok"] and checks["received_sum"]["ok"]


def test_invariant_flags_unoffset_arrears_after_refund(client, admin, base_data):
    """押金开出退还单却仍有未核销的欠缴（老数据或绕过结算）：自检第 7 项要报。"""
    from app.core.database import SessionLocal

    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    _checkout(client, admin, lease["id"])
    assert _invariants(client, admin)["terminated_unpaid"]["ok"]
    db = SessionLocal()
    try:  # 模拟修复前的数据：抵扣流水不存在、账单仍未收
        rec = db.query(PaymentRecord).filter(PaymentRecord.pay_method == "deposit").one()
        bill = db.get(Bill, rec.bill_id)
        db.delete(rec)
        bill.amount_received = Decimal("0")
        bill.status = "unpaid"
        db.commit()
    finally:
        db.close()
    check = _invariants(client, admin)["terminated_unpaid"]
    assert not check["ok"] and "未核销" in check["samples"][0]


# ---------------------------------------------------------------- #2 并发退租
def test_concurrent_checkout_creates_one_refund(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"],
                   date(2026, 7, 1), date(2027, 6, 30), deposit="2000")
    _gen(client, admin, "2026-09")
    url = os.environ["DATABASE_URL"]
    engines, errors, results = [], [], []
    barrier = threading.Barrier(2)

    def worker():
        eng = create_engine(url, pool_pre_ping=True)
        engines.append(eng)
        s = sessionmaker(bind=eng)()
        try:
            l = s.get(Lease, lease["id"])
            _ = l.status
            barrier.wait(timeout=5)
            result = checkout_settlement(s, l, None, Decimal("0"), None, 1, clock=FrozenClock(TODAY))
            s.commit()
            results.append(result)
        except AppError as e:
            errors.append(e)
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    for eng in engines:
        eng.dispose()
    refunds = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund" and b["status"] != "voided"]
    assert len(results) == 1 and len(errors) == 1, (results, errors)
    assert len(refunds) == 1


# ---------------------------------------------------------------- #11 退还的多缴不计收入
def test_returned_overpaid_not_income(client, admin, base_data):
    # 整月租金收清后月初（起租日当天）退租：折算到 1 天，多缴退回
    start = TODAY.replace(day=1)
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], start, TODAY + timedelta(days=300))
    _gen(client, admin, lease["start_date"][:7])
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, cycle["id"], str(cycle["amount_due"]))
    s = _checkout(client, admin, lease["id"], checkout_date=start.isoformat())
    assert s["overpaid"] > 0
    _refund_all(client, admin, lease["id"])

    inc = client.get(f"{API}/reports/income", headers=admin).json()["data"]
    dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    kept = round(cycle["amount_due"] - s["overpaid"], 2)
    assert inc["total"]["received"] == kept, inc["total"]
    assert inc["total"]["period_received"] == kept, inc["total"]
    assert inc["total"]["overpaid_returned"] == s["overpaid"]
    trend = sum(dash["income_trend"]["rent"]) + sum(dash["income_trend"]["utility"]) + sum(dash["income_trend"]["other"])
    assert round(trend, 2) == kept
    assert dash["kpi"]["recovery_rate"] is not None and dash["kpi"]["recovery_rate"] <= 100


def test_prepaid_checkout_recovery_not_over_100(client, admin, base_data):
    start = TODAY.replace(day=1)
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], start, TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, cycle["id"], str(cycle["amount_due"]))
    _checkout(client, admin, lease["id"], checkout_date=start.isoformat())  # 退款单尚未登记：多缴也已不是收入
    dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    cur = next(r for r in client.get(f"{API}/reports/income", headers=admin).json()["data"]["rows"]
               if r["month"] == TODAY.strftime("%Y-%m"))
    assert dash["kpi"]["recovery_rate"] <= 100
    assert cur["period_received"] <= cur["due"]


# ---------------------------------------------------------------- #12 带读数退租
def test_checkout_with_readings_not_flagged_as_missing_carrier(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    prev = TODAY.replace(day=1) - timedelta(days=1)
    # 规则变化（ADR-0010）：水表不再新录，只带电表读数
    for mtype, val in (("electric", "100"),):
        r = client.post(f"{API}/meter-readings", headers=admin, json={
            "room_id": base_data["room1"], "meter_type": mtype, "reading": val,
            "reading_date": prev.isoformat(), "billing_month": prev.strftime("%Y-%m")})
        assert r.status_code == 200, r.text
    _gen(client, admin, lease["start_date"][:7])
    _checkout(client, admin, lease["id"], electric_reading="150")
    checks = _invariants(client, admin)
    assert checks["meter_without_bill"]["ok"], checks["meter_without_bill"]["samples"]


# ---------------------------------------------------------------- #16 退租保留手工减免
def test_checkout_keeps_manual_discount(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen(client, admin, "2026-09")
    sep = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    r = client.put(f"{API}/bills/{sep['id']}", headers=admin, json={"amount_due": "800"})
    assert r.status_code == 200, r.text
    s = _checkout(client, admin, lease["id"], checkout_date="2026-09-15")
    rent = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided"]
    assert [b["amount_due"] for b in rent] == [400.0], rent
    assert s["unpaid_total"] == 400.0


def test_checkout_keeps_manual_discount_on_partially_paid_bill(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen(client, admin, "2026-09")
    sep = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    client.put(f"{API}/bills/{sep['id']}", headers=admin, json={"amount_due": "800"})
    pay_off(client, admin, sep["id"], "100")
    s = _checkout(client, admin, lease["id"], checkout_date="2026-09-15")
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 400.0 and s["unpaid_total"] == 300.0


# ---------------------------------------------------------------- #17 部分收押金
def test_partial_deposit_settled_at_checkout(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), pay_deposit=False)
    d = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, d["id"], "400")
    s = _checkout(client, admin, lease["id"], checkout_date="2026-07-31")
    assert s["deposit"] == 400.0
    d2 = deposit_bill_of(client, admin, lease["id"])
    assert d2["status"] == "paid" and d2["amount_due"] == 400.0
    with travel_to(TODAY + timedelta(days=30)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]["items"]
        dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
        checks = _invariants(client, admin)
    assert not any(b["type"] == "deposit" for b in od)
    assert dep["unpaid_deposit"] == 0.0
    assert checks["bill_due"]["ok"]


# ---------------------------------------------------------------- #19 退租后补开的赔偿单
def test_post_checkout_compensation_bill_is_chased(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    _checkout(client, admin, lease["id"], checkout_date="2026-09-10")
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "compensation", "amount_due": "800", "due_date": "2026-10-05", "remark": "验房损坏"})
    assert r.status_code == 200, r.text
    with travel_to(date(2026, 10, 20)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]["items"]
        checks = _invariants(client, admin)
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert any(b["type"] == "compensation" for b in od)
    assert checks["terminated_unpaid"]["ok"], checks["terminated_unpaid"]["samples"]
    assert dash["kpi"]["overdue_amount"] >= 800.0


# ---------------------------------------------------------------- #22 逾期两种形态一致
def test_effective_status_matches_overdue_tab_for_kept_prepaid_bill(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    cur = TODAY.strftime("%Y-%m")
    nxt = (TODAY.replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    _gen(client, admin, cur)
    cur_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["period"] == cur and b["type"] == "rent")
    pay_off(client, admin, cur_bill["id"], str(cur_bill["amount_due"]))
    _gen(client, admin, nxt)
    future = next(b for b in bills_of(client, admin, lease["id"]) if b["period"] == nxt and b["type"] == "rent")
    pay_off(client, admin, future["id"], "100")
    _checkout(client, admin, lease["id"])
    with travel_to(date.fromisoformat(future["due_date"]) + timedelta(days=10)):
        row = client.get(f"{API}/bills/{future['id']}", headers=admin).json()["data"]
        tab = client.get(f"{API}/bills", headers=admin, params={"status": "overdue"}).json()["data"]
    in_tab = future["id"] in [i["id"] for i in tab["items"]]
    assert (row["effective_status"] == "overdue") == in_tab
    assert row["effective_status"] != "overdue"


def test_is_overdue_python_matches_not_chased_rule():
    """纯规则：已退租合同退租账期之后的周期单不追缴，手工赔偿单照常追缴。"""
    lease = Lease(status="terminated", checkout_date=date(2026, 9, 10))
    limit = date(2026, 12, 1)
    rent = Bill(type="rent", status="partial", period="2026-10", due_date=date(2026, 10, 1))
    comp = Bill(type="compensation", status="unpaid", period="2026-10", due_date=date(2026, 10, 5))
    same = Bill(type="rent", status="unpaid", period="2026-09", due_date=date(2026, 9, 1))
    assert overdue.is_overdue(rent, limit, lease) is False
    assert overdue.is_overdue(comp, limit, lease) is True
    assert overdue.is_overdue(same, limit, lease) is True
    live = Lease(status="active", checkout_date=None)
    assert overdue.is_overdue(rent, limit, live) is True


# ---------------------------------------------------------------- #23 空置不算建档前
def test_vacancy_ignores_days_before_room_existed(client, admin, base_data):
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    row = next(r for r in v["rows"] if r["room_id"] == base_data["room1"])
    assert row["vacant_days"] <= 1, row
    occ = client.get(f"{API}/reports/occupancy", headers=admin).json()["data"]
    assert occ["rows"][0]["total_room_days"] == 0, "窗口第一个月房间还不存在，不该计入分母"


def test_vacancy_counts_from_earliest_lease_start(client, admin, base_data):
    """补录的历史合同起租早于建档：从起租日起算，建档前那段在租不算空置。"""
    _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 3, 1), date(2027, 2, 28))
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    row = next(r for r in v["rows"] if r["room_id"] == base_data["room1"])
    assert row["vacant_days"] == 0 and row["occupied_days"] == (min(TODAY, date(2027, 2, 28)) - date(2026, 3, 1)).days + 1


# ---------------------------------------------------------------- #24 已续约不计即将到期
def test_renewed_lease_not_counted_expiring(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=10))
    before = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert before["kpi"]["expiring_30"] == 1
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": (TODAY + timedelta(days=375)).isoformat()})
    assert r.status_code == 200, r.text
    dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert dash["kpi"]["expiring_30"] == 0
    assert lease["id"] not in [l["id"] for l in dash["expiring_leases"]]


# ---------------------------------------------------------------- #49 refund 恰为 0
def test_zero_refund_has_no_pay_more_note(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 8, 1), date(2027, 7, 31))
    _gen(client, admin, "2026-08")
    s = _checkout(client, admin, lease["id"], checkout_date="2026-08-31")
    assert s["refund"] == 0.0
    assert "另付" not in s["note"]
    assert not [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0


# ---------------------------------------------------------------- #20 续约差额押金
def test_renew_deposit_increase_offsets_along_chain(client, admin, base_data):
    """续约 1000→2000 补差额后退租，按 2000 结算，抵扣与台账都沿接续链算对。"""
    a = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 9, 15))
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-09-15", "deposit": "2000"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    diff = [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    if diff:
        pay_off(client, admin, diff[0]["id"], str(diff[0]["amount_due"]))
    _gen(client, admin, "2026-09")
    s = _checkout(client, admin, b["id"])
    assert s["deposit"] == 2000.0, s
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["collected"] == 2000.0
    assert round(dep["holding"], 2) == round(s["refund"], 2), dep  # 剩下的就是待退的那部分
    checks = _invariants(client, admin)
    assert checks["deposit_refund"]["ok"] and checks["terminated_unpaid"]["ok"], checks


@pytest.mark.parametrize("deposit", ["1000"])
def test_renew_without_increase_still_inherits(client, admin, base_data, deposit):
    a = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 9, 15), deposit=deposit)
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-09-15"})
    b = r.json()["data"]
    assert not [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    s = _checkout(client, admin, b["id"])
    assert s["deposit"] == 1000.0


# ---------------------------------------------------------------- #10 同月两段读数（配合 A3 的 meter_chain）
def _second_tenant(client, admin):
    return client.post(f"{API}/tenants", headers=admin, json={
        "name": "李四", "phone": "13800000002", "id_card_no": "110101199002021234"}).json()["data"]["id"]


def _readings(client, admin, room):
    return client.get(f"{API}/meter-readings", headers=admin, params={"room_id": room, "page_size": 50}).json()["data"]["items"]


def _electric_price_as_old_water(client, admin, base_data):
    """规则变化（ADR-0010）：水表不再新录，读数段归属的用例改用电表。院落电价设成原水价
    4.50，各用例的金额数字保持不变。"""
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text


def test_final_reading_belongs_to_checkout_lease(client, admin, base_data):
    """退租终读写在本合同那段（lease_id=本合同），结算单只收这一段；不带读数时的回退也只取本段。"""
    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    with travel_to(date(2026, 9, 10)):
        _checkout(client, admin, a["id"], checkout_date="2026-09-10", electric_reading="110")
    settle = next(b for b in bills_of(client, admin, a["id"]) if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    assert settle["detail"].get("electric") == 45.0, settle  # (110-100) × 4.5
    final = next(x for x in _readings(client, admin, room) if x["billing_month"] == "2026-09")
    assert final.get("lease_id") == a["id"], final
    assert _invariants(client, admin)["meter_without_bill"]["ok"]


def test_checkout_final_reading_before_existing_next_reading(client, admin, base_data):
    """先录了新租客的读数、再写上一任终读（日期更早）：链上下一条的上次读数/用量/金额随之重算。"""
    from app.core.database import SessionLocal
    from app.models.models import MeterReading
    from app.services.utility_billing import record_final_reading

    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout(client, admin, a["id"], checkout_date="2026-09-10")
    c = _lease(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29",
        "billing_month": "2026-09", "lease_id": c["id"]})
    assert r.status_code == 200, r.text

    db = SessionLocal()
    try:
        amount = record_final_reading(db, db.get(Lease, a["id"]), date(2026, 9, 10), "electric", Decimal("110"), 1)
        db.commit()
        c_reading = db.query(MeterReading).filter(MeterReading.lease_id == c["id"]).one()
        assert amount == Decimal("45.00")
        assert c_reading.previous_reading == Decimal("110") and c_reading.amount == Decimal("90.00")
        with pytest.raises(AppError):  # 终读不能大于链上之后已录的读数
            record_final_reading(db, db.get(Lease, a["id"]), date(2026, 9, 10), "electric", Decimal("140"), 1)
        db.rollback()
    finally:
        db.close()


def test_checkout_final_reading_rejected_when_next_segment_bill_paid(client, admin, base_data):
    """终读要联动重算的下一条读数，所属段的承载单已结清 → 拒绝（与抄表录入同一条锁规则）。

    以前不查：sync 只找未结清的承载单，下一条读数的金额被改了、已结清的账单不动。
    走 HTTP 到不了这一步（签约挡住重叠占用，新租客的读数不会早于上一任退租），这里直接调。
    """
    from app.core.database import SessionLocal
    from app.core.errors import METER_READING_NEXT_LOCKED
    from app.models.models import MeterReading
    from app.services.utility_billing import record_final_reading

    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout(client, admin, a["id"], checkout_date="2026-09-10")
    c = _lease(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29",
        "billing_month": "2026-09", "lease_id": c["id"]})
    _gen(client, admin, "2026-09")
    c_bill = next(b for b in bills_of(client, admin, c["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    pay_off(client, admin, c_bill["id"], c_bill["amount_due"])

    db = SessionLocal()
    try:
        with pytest.raises(AppError) as exc:
            record_final_reading(db, db.get(Lease, a["id"]), date(2026, 9, 10), "electric", Decimal("110"), 1)
        assert exc.value.error == METER_READING_NEXT_LOCKED
        db.rollback()
        c_reading = db.query(MeterReading).filter(MeterReading.lease_id == c["id"]).one()
        assert c_reading.previous_reading == Decimal("100"), "被拒时下一条读数不能被改"
    finally:
        db.close()


def test_mid_month_turnover_full_flow(client, admin, base_data):
    """A 9/10 退租终读 → C 9/11 入住、月底录读数 → 出账；再改 A 的终读：两边账单各自正确。"""
    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout(client, admin, a["id"], checkout_date="2026-09-10", electric_reading="110")
    a_settle = next(b for b in bills_of(client, admin, a["id"]) if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    c = _lease(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29",
        "billing_month": "2026-09", "lease_id": c["id"]})
    _gen(client, admin, "2026-09")
    c_bill = next(b for b in bills_of(client, admin, c["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    assert c_bill["detail"].get("electric") == 90.0, c_bill  # (130-110) × 4.5，上次读数是 A 的终读
    a_settle = client.get(f"{API}/bills/{a_settle['id']}", headers=admin).json()["data"]
    assert a_settle["detail"].get("electric") == 45.0, "C 的读数不能并进 A 的结算单"

    a_final = next(x for x in _readings(client, admin, room) if x["billing_month"] == "2026-09" and x.get("lease_id") == a["id"])
    r = client.put(f"{API}/meter-readings/{a_final['id']}", headers=admin, json={"reading": "112"})
    assert r.status_code == 200, r.text
    a_settle = client.get(f"{API}/bills/{a_settle['id']}", headers=admin).json()["data"]
    c_bill = client.get(f"{API}/bills/{c_bill['id']}", headers=admin).json()["data"]
    assert a_settle["detail"].get("electric") == 54.0, a_settle
    assert c_bill["detail"].get("electric") == 81.0, c_bill
    assert _invariants(client, admin)["meter_without_bill"]["ok"]


# ---------------------------------------------------------------- 退租参数 compensation 落账
def _comp_bills(client, admin, lease_id):
    return [b for b in bills_of(client, admin, lease_id) if b["type"] == "compensation"]


def _legacy_refund(deposit, unpaid_total, compensation, overpaid):
    """修改前的退款算术（押金 − 欠缴 − 赔偿 + 多缴），用来对比退款额不变。"""
    return round(deposit - unpaid_total - compensation + overpaid, 2)


def test_checkout_compensation_billed_and_offset_by_deposit(client, admin, base_data):
    """押金够扣：开一张退租赔偿单并全额押金抵扣；退款额与旧算术一致；在手押金归零、收入含赔偿。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout(client, admin, lease["id"], compensation="200")
    assert s["compensation"] == 200.0
    assert s["refund"] == _legacy_refund(1000.0, s["unpaid_total"], 200.0, s["overpaid"])

    comp = _comp_bills(client, admin, lease["id"])
    assert len(comp) == 1 and comp[0]["bill_no"] in s["bills_created"]
    assert comp[0]["amount_due"] == 200.0 and comp[0]["status"] == "paid"
    assert comp[0]["period"] == TODAY.strftime("%Y-%m") and comp[0]["due_date"] == TODAY.isoformat()
    assert "退租赔偿" in comp[0]["remark"]
    detail = client.get(f"{API}/bills/{comp[0]['id']}", headers=admin).json()["data"]
    assert [p["pay_method"] for p in detail["payments"]] == ["deposit"]

    _refund_all(client, admin, lease["id"])
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0 and dep["applied"] == round(s["unpaid_total"] + 200.0, 2), dep
    inc = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]
    assert inc["total"]["received"] == round(s["unpaid_total"] + 200.0, 2), inc["total"]
    assert inc["total"]["other"] == 200.0, "赔偿进「其他」桶"
    with travel_to(TODAY + timedelta(days=3)):
        checks = _invariants(client, admin)
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}
    assert dash["kpi"]["overdue_count"] == 0


def test_checkout_compensation_exceeds_deposit_remainder_chased(client, admin, base_data):
    """押金不够扣：押金先抵欠租、再抵赔偿，赔偿单剩余部分照常追缴、进逾期；退款额与旧算术一致。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300), deposit="800")
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout(client, admin, lease["id"], compensation="300")
    assert s["refund"] == _legacy_refund(800.0, s["unpaid_total"], 300.0, s["overpaid"]) < 0
    assert f"另付 {abs(s['refund']):.2f}" in s["note"]
    assert not [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]

    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided")
    comp = _comp_bills(client, admin, lease["id"])[0]
    assert rent["status"] == "paid", "押金先抵欠租"
    assert comp["status"] == "partial" and comp["amount_received"] == round(800.0 - s["unpaid_total"], 2)
    remaining = round(comp["amount_due"] - comp["amount_received"], 2)
    assert remaining == abs(s["refund"])
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0
    with travel_to(TODAY + timedelta(days=3)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]["items"]
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
        checks = _invariants(client, admin)
    assert [b["id"] for b in od] == [comp["id"]]
    assert dash["kpi"]["overdue_amount"] == remaining
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}


def test_checkout_zero_compensation_creates_no_bill(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    _checkout(client, admin, lease["id"], compensation="0")
    assert _comp_bills(client, admin, lease["id"]) == []


def test_checkout_compensation_not_duplicated_on_repeat_or_concurrent(client, admin, base_data):
    """重复提交被合同状态挡下；并发两次退租只开一张赔偿单、一张退款单。"""
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"],
                   date(2026, 7, 1), date(2027, 6, 30), deposit="2000")
    _gen(client, admin, "2026-09")
    url = os.environ["DATABASE_URL"]
    engines, errors, results = [], [], []
    barrier = threading.Barrier(2)

    def worker():
        eng = create_engine(url, pool_pre_ping=True)
        engines.append(eng)
        s = sessionmaker(bind=eng)()
        try:
            l = s.get(Lease, lease["id"])
            _ = l.status
            barrier.wait(timeout=5)
            result = checkout_settlement(s, l, None, Decimal("300"), None, 1, clock=FrozenClock(TODAY))
            s.commit()
            results.append(result)
        except AppError as e:
            errors.append(e)
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    for eng in engines:
        eng.dispose()
    assert len(results) == 1 and len(errors) == 1, (results, errors)
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "300"})
    assert r.status_code == 400
    assert len(_comp_bills(client, admin, lease["id"])) == 1
    assert len([b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]) == 1


def test_checkout_compensation_with_prior_manual_compensation_bill(client, admin, base_data):
    """事先开好的赔偿单与参数赔偿都从押金扣（D3）；退款额 = 押金 − 欠缴（含手工赔偿单）− 参数赔偿 + 多缴。

    规则变化（D3，2026-10）：以前事先开的赔偿单「照旧单独追缴、不从押金扣」，本用例断言它退租后
    仍 unpaid。现在它属于欠缴，押金够就抵扣结清，并列在 manual_offset_bills 里。
    """
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    manual = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "compensation", "amount_due": "150", "due_date": TODAY.isoformat()}).json()["data"]
    s = _checkout(client, admin, lease["id"], compensation="200")
    assert s["refund"] == _legacy_refund(1000.0, s["unpaid_total"], 200.0, s["overpaid"])
    assert [r["bill_id"] for r in s["manual_offset_bills"]] == [manual["id"]]
    manual_after = client.get(f"{API}/bills/{manual['id']}", headers=admin).json()["data"]
    assert manual_after["status"] == "paid" and manual_after["amount_received"] == 150.0
    settled = [b for b in _comp_bills(client, admin, lease["id"]) if b["id"] != manual["id"]]
    # 参数赔偿排在欠缴之后，押金剩多少抵多少
    assert len(settled) == 1
    assert settled[0]["amount_received"] == round(min(200.0, max(0.0, 1000.0 - s["unpaid_total"])), 2)
