"""出账、手工单、改额、作废与账单列表（所有者 `services/bill_service`、`domain/charges`、`domain/overdue`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import io
import os
import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from conftest import bills_of, deposit_bill_of, month_str, pay_off, STAFF_PASSWORD, TODAY, travel_to
from tests.lease_helpers import (
    _generate,
    _invariants_ok,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.domain import clock as clock_module, overdue
from app.core.database import engine
from app.domain.charges import Charges
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease
from app.services.bill_service import generate_bills

API = "/api/v1"
DB_URL = os.environ["DATABASE_URL"]
_ENGINES = []
DAY = date(2026, 9, 29)


def pay(client, h, bill_id, amount, **kw):
    body = {"amount": str(amount), "pay_method": "cash", **kw}
    return client.post(f"{API}/bills/{bill_id}/pay", headers=h, json=body)


def rent_bill(client, h, lease_id, period):
    for b in bills_of(client, h, lease_id):
        if b["type"] == "rent" and b["period"] == period and b["status"] != "voided":
            return b
    raise AssertionError(f"没有 {period} 的租金单")


def _checkout_with_refund(client, h, base_data, deposit="2000"):
    """8/1 起租、押金已收；不出 9 月账，9/29 退租：结算单 966.67 由押金抵扣，应退 deposit − 966.67。"""
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01", deposit=deposit)
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], deposit)
    generate(client, h, "2026-08")
    pay(client, h, rent_bill(client, h, lease, "2026-08")["id"], "1000")
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    refund = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit_refund")
    return lease, refund


def sign(client, h, room, tenant, start="2026-09-01", end="2027-08-31", rent="1000", deposit="0", **kw):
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


def lines(b):
    return {line["code"]: Decimal(str(line["amount"])) for line in b["charge_lines"]}


def invariants_ok(client, h):
    data = client.get(f"{API}/system/invariants", headers=h).json()["data"]
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"], bad


def ledger(client, h):
    return client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]


def staff_headers(client, admin):
    client.post(f"{API}/users", headers=admin,
                json={"username": "f2_staff", "real_name": "F2房管", "password": STAFF_PASSWORD, "role": "staff"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#F2pass2026"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": "Staff#F2pass2026"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _sign_p3(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _gen_a1(client, admin, period):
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


def _lease_a1(client, admin, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room, "tenant_id": tenant, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


def _gen_a2(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease_a2(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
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


def _session():
    eng = create_engine(DB_URL, pool_pre_ping=True)
    _ENGINES.append(eng)
    return sessionmaker(bind=eng)()


def _tenant_a2(client, h, name, phone):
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


def _rent(client, h, lease_id, period=None, live=True):
    return [
        b for b in bills_of(client, h, lease_id)
        if b["type"] == "rent" and (period is None or b["period"] == period) and (not live or b["status"] != "voided")
    ]


def _signed_lease(client, admin, base_data):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": "2026-08-01", "end_date": "2027-07-31",
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
        "payment_cycle": "monthly", "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


@needs_frozen_today
def test_lower_then_raise_keeps_single_adjustment_line(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "900"})
    assert lines(r.json()["data"]) == {"rent": Decimal("1000"), "discount": Decimal("-100")}
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "1050"})
    assert lines(r.json()["data"]) == {"rent": Decimal("1000"), "surcharge": Decimal("50")}
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "1000"})
    assert lines(r.json()["data"]) == {"rent": Decimal("1000")}


@needs_frozen_today
def test_adjust_total_to_rewrites_legacy_positive_discount():
    c = Charges({"rent": 1000, "discount": 200}).adjust_total_to(Decimal("1100"))
    assert c.items() == {"rent": Decimal("1000.00"), "surcharge": Decimal("100.00")}


@needs_frozen_today
def test_partially_paid_bill_amount_can_be_edited(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    assert pay(client, h, b["id"], "400").status_code == 200

    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "399.99"})
    assert r.status_code == 400
    assert r.json()["error"] == "bill_amount_below_received"
    assert "400.00" in r.json()["message"]

    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "800"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "partial" and r.json()["data"]["amount_due"] == 800

    # 抹零：改到已收即结清
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "400"})
    data = r.json()["data"]
    assert data["status"] == "paid" and data["paid_at"]
    assert lines(data) == {"rent": Decimal("1000"), "discount": Decimal("-600")}

    # 结清后应缴日、备注仍可改，金额不能改
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"due_date": "2026-09-05", "remark": "抹零"})
    assert r.status_code == 200 and r.json()["data"]["due_date"] == "2026-09-05"
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "500"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable"
    invariants_ok(client, h)


@needs_frozen_today
def test_export_refund_bill_status_wording(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], deposit="1000")
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], "1000")
    assert client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-10"}).status_code == 200
    r = client.get(f"{API}/bills/export", headers=h, params={"status": "refund"})
    ws = load_workbook(io.BytesIO(r.content)).active
    header = [c.value for c in ws[1]]
    statuses = [row[header.index("状态")] for row in ws.iter_rows(min_row=2, values_only=True)]
    assert statuses == ["待退"]
    rid = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit_refund")["id"]
    assert client.post(f"{API}/bills/{rid}/refund", headers=h, json={"amount": "100"}).status_code == 200
    r = client.get(f"{API}/bills/export", headers=h, params={"status": "refund"})
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [row[header.index("状态")] for row in ws.iter_rows(min_row=2, values_only=True)] == ["部分已退"]


@needs_frozen_today
def test_unchanged_amount_is_not_an_amount_edit(client, admin, base_data):
    """前端保存时总带 amount_due（只改日期/备注也带原值）：金额未变不得触发改额规则。"""
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    led0 = ledger(client, h)
    r = client.put(f"{API}/bills/{refund['id']}", headers=h,
                   json={"amount_due": "1033.33", "remark": "只改备注", "due_date": "2026-09-30"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["deduction_bill"] is None and r.json()["data"]["remark"] == "只改备注"
    assert ledger(client, h) == led0
    assert not [b for b in bills_of(client, h, lease) if b["type"] == "compensation"]

    # 已结清的单带原金额改备注；房管员带原金额改押金单应缴日
    paid = rent_bill(client, h, lease, "2026-08")
    r = client.put(f"{API}/bills/{paid['id']}", headers=h, json={"amount_due": "1000.00", "remark": "备注"})
    assert r.status_code == 200, r.text
    staff = staff_headers(client, admin)
    t2 = client.post(f"{API}/tenants", headers=h, json={
        "name": "李四", "phone": "13800000002", "id_card_no": "110101199001011250"}).json()["data"]["id"]
    lease2 = sign(client, h, base_data["room2"], t2, deposit="800")
    dep = next(x for x in bills_of(client, h, lease2) if x["type"] == "deposit")
    pay(client, h, dep["id"], "100")
    r = client.put(f"{API}/bills/{dep['id']}", headers=staff, json={"amount_due": "800", "due_date": "2026-09-15"})
    assert r.status_code == 200, r.text
    invariants_ok(client, h)


def test_concurrent_generate_never_500(client, admin, base_data):
    for i in range(3):
        room = _room(client, admin, base_data, f"C{i}")
        _sign(client, admin, room, _tenant(client, admin, f"并发{i}"), "2026-01-01", "2026-12-31")
    periods = ["2026-03", "2026-03", "2026-04", "2026-04", "2026-05", "2026-05"]
    results = []
    barrier = threading.Barrier(len(periods))

    def worker(period):
        barrier.wait(timeout=10)
        r = client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
        results.append((period, r.status_code, r.json().get("data")))

    threads = [threading.Thread(target=worker, args=(p,)) for p in periods]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert len(results) == len(periods)
    assert all(code == 200 for _, code, _ in results), results
    # 同账期两次：一次建 3 张、一次幂等 0 张
    for period in ("2026-03", "2026-04", "2026-05"):
        counts = sorted(d["created_count"] for p, _, d in results if p == period)
        assert counts == [0, 3], (period, counts)
    _invariants_ok(client, admin)


@needs_frozen_today
def test_generate_skips_over_limit_lease_without_rolling_back_others(client, admin, base_data):
    big_room = _room(client, admin, base_data, "BIG", rent="99999999.99", electric_price="1.50")
    big = _sign(client, admin, big_room, _tenant(client, admin, "大额"), "2026-08-01", "2027-07-31",
                rent_price="99999999.99")
    normal = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-08-01", "2027-07-31")
    for reading, when, period in (("0", "2026-07-31", "2026-07"), ("10", "2026-08-31", "2026-08")):
        r = client.post("/api/v1/meter-readings", headers=admin, json={
            "room_id": big_room, "meter_type": "electric", "reading": reading,
            "reading_date": when, "billing_month": period})
        assert r.status_code == 200, r.text
    data = _generate(client, admin, "2026-08")
    assert data["skipped_count"] == 1 and data["skipped"][0]["lease_id"] == big["id"], data
    assert "金额上限" in data["skipped"][0]["reason"]
    assert len(_rent_bills(client, admin, normal["id"])) == 1, "正常合同的账单不能被整批回滚"
    assert _rent_bills(client, admin, big["id"]) == []


@needs_frozen_today
def test_zero_prorated_rent_still_bills_utilities_then_voids_when_emptied(client, admin, base_data):
    room = _room(client, admin, base_data, "Z1", rent="0.01")
    lease = _sign(client, admin, room, _tenant(client, admin, "零租"), "2026-08-31", "2027-08-30", rent_price="0.01")
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-08", "items": [{"lease_id": lease["id"], "adults": 1}]})
    assert r.status_code == 200 and not r.json()["data"]["errors"], r.text
    charge_id = r.json()["data"]["saved"][0]["id"]
    _generate(client, admin, "2026-08")
    rents = _rent_bills(client, admin, lease["id"])
    assert len(rents) == 1, "租金折算为 0.00 时水费仍要有承载单（U-14）"
    bill = rents[0]
    assert bill["amount_due"] == 15.0
    _invariants_ok(client, admin)

    # 改水费：同步时不能拿整月月租把「缺失的租金行」补回去（只按账期口径 0.00）
    r = client.put(f"/api/v1/water-charges/{charge_id}", headers=admin, json={"adults": 2})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]["amount_due"] == 30.0

    # 删光水费：不留 0 元待收单（U-17），自动作废
    assert client.delete(f"/api/v1/water-charges/{charge_id}", headers=admin).status_code == 200
    after = client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]
    assert after["status"] == "voided", after
    _invariants_ok(client, admin)


@needs_frozen_today
def test_manual_bill_after_checkout_carries_warning(client, admin, base_data):
    """退租结算后再开手工单：放行，但返回提示「不会从押金里扣」，前端据此警告。退租前开的不带提示。"""
    room = _room(client, admin, base_data, "Q104")
    a = _sign(client, admin, room, _tenant(client, admin, "退后开单"), "2026-09-01", "2027-08-31")
    body = {"lease_id": a["id"], "type": "compensation", "amount_due": "200", "due_date": "2026-09-29"}
    r = client.post(f"{API}/bills", headers=admin, json=body)
    assert r.status_code == 200 and "warning" not in r.json()["data"], r.text
    r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-29", "compensation": "0"})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/bills", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert "不会从押金里扣" in r.json()["data"]["warning"]


def test_terminated_lease_unpaid_excludes_future_prepaid_bill(client, admin, base_data):
    """A-13：退租后保留的未来账期预收单不再追缴，合同的「未收合计」不该算它。"""
    lease = _sign_p3(client, admin, base_data, start=TODAY.replace(day=1))
    client.post(f"{API}/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    client.post(f"{API}/bills/generate", headers=admin, json={"period": month_str(1)})
    future = next(b for b in bills_of(client, admin, lease["id"]) if b["period"] == month_str(1) and b["type"] == "rent")
    client.post(f"{API}/bills/{future['id']}/pay", headers=admin, json={"amount": "800", "pay_method": "cash"})
    settled = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]

    detail = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    assert detail["unpaid_amount"] == settled["unpaid_total"], (detail["unpaid_amount"], settled["unpaid_total"])


def test_post_checkout_compensation_bill_is_chased(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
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


def test_effective_status_matches_overdue_tab_for_kept_prepaid_bill(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    cur = TODAY.strftime("%Y-%m")
    nxt = (TODAY.replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    _gen_a1(client, admin, cur)
    cur_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["period"] == cur and b["type"] == "rent")
    pay_off(client, admin, cur_bill["id"], str(cur_bill["amount_due"]))
    _gen_a1(client, admin, nxt)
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


@needs_frozen_today
def test_generate_batches_numbers_and_inserts_only_for_new_bills(client, admin, base_data):
    for i, rid in enumerate((base_data["room1"], base_data["room2"])):
        tenant = base_data["tenant_id"] if not i else _tenant(client, admin, "李四")
        _sign(client, admin, rid, tenant, "2026-09-01", "2027-08-31")
    writes = []

    def observe(conn, cursor, statement, params, context, many):
        if statement.lower().startswith(("insert into sys_sequence ", "insert into bill ")):
            writes.append((statement.split()[2], many))

    event.listen(engine, "before_cursor_execute", observe)
    try:
        batch = _generate(client, admin, "2026-09")
        assert [row["bill_no"] for row in batch["created"]] == ["ZD20260929001", "ZD20260929002"]
        assert _generate(client, admin, "2026-09")["created_count"] == 0
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert writes == [("sys_sequence", False), ("bill", True)]
    _invariants_ok(client, admin)


@pytest.mark.usefixtures("frozen_day_0929")
def test_concurrent_generate_creates_one_rent_bill_per_lease(client, admin, base_data):
    _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    t2 = _tenant_a2(client, admin, "李四", "13800000002")
    _lease_a2(client, admin, base_data["room1"], t2, date(2026, 7, 1), date(2027, 6, 30))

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
    assert _gen_a2(client, admin, "2026-10")["created_count"] == 0


@pytest.mark.usefixtures("frozen_day_0929")
def test_generate_backfills_missed_period_after_checkout(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen_a2(client, admin, "2026-07")
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0"})
    assert r.status_code == 200, r.text
    g = _gen_a2(client, admin, "2026-08")
    assert g["created_count"] == 1
    assert [b["amount_due"] for b in _rent(client, admin, lease["id"], "2026-08")] == [1000.0]
    # 退租账期已由结算出单：不重复；退租之后的账期不出
    assert _gen_a2(client, admin, "2026-09")["created_count"] == 0
    assert _gen_a2(client, admin, "2026-10")["created_count"] == 0
    assert len(_rent(client, admin, lease["id"], "2026-09")) == 1


@pytest.mark.usefixtures("frozen_day_0929")
def test_generate_backfills_lease_closed_by_renewal(client, admin, base_data):
    old = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2026, 8, 31))
    _gen_a2(client, admin, "2026-07")
    r = client.post(f"{API}/leases/{old['id']}/renew", headers=admin, json={"end_date": "2027-08-31"})
    assert r.status_code == 200, r.text
    new = r.json()["data"]
    old_now = client.get(f"{API}/leases/{old['id']}", headers=admin).json()["data"]
    assert old_now["status"] == "terminated" and old_now["checkout_date"] == "2026-08-31"
    _gen_a2(client, admin, "2026-08")
    assert [b["amount_due"] for b in _rent(client, admin, old["id"], "2026-08")] == [1000.0]
    _gen_a2(client, admin, "2026-09")
    assert _rent(client, admin, old["id"], "2026-09") == []
    assert [b["amount_due"] for b in _rent(client, admin, new["id"], "2026-09")] == [1000.0]


@pytest.mark.usefixtures("frozen_day_0929")
def test_mutation_responses_use_grace(client, admin, base_data):
    assert client.put(f"{API}/config", headers=admin, json={"items": {"overdue_grace_days": "5"}}).status_code == 200
    lease = _lease_a2(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31), pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.put(f"{API}/bills/{dep['id']}", headers=admin, json={"due_date": "2026-09-27"})
    got = client.get(f"{API}/bills/{dep['id']}", headers=admin).json()["data"]
    assert r.json()["data"]["effective_status"] == got["effective_status"] == "unpaid"
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": "2026-09-27"})
    assert r.json()["data"]["effective_status"] == "unpaid"


@pytest.mark.usefixtures("frozen_day_0929")
def test_status_counts_have_all_and_refund_keys(client, admin, base_data):
    a = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="3000")
    _lease_a2(client, admin, base_data["room1"], _tenant_a2(client, admin, "李四", "13800000002"), date(2026, 11, 1), date(2027, 10, 31))
    client.post(f"{API}/leases/{a['id']}/checkout", headers=admin, json={"checkout_date": "2026-07-31", "compensation": "0"})
    leases = client.get(f"{API}/leases", headers=admin).json()["data"]
    counts = leases["summary"]["status_counts"]
    assert counts[""] == leases["total"] == 2
    bills = client.get(f"{API}/bills", headers=admin).json()["data"]["summary"]["status_counts"]
    refund_list = client.get(f"{API}/bills", headers=admin, params={"status": "refund"}).json()["data"]
    assert bills["refund"] == refund_list["total"] == 1


def test_manual_bill_due_date_out_of_business_range_is_422(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": "9999-12-31", "period": "2026-09",
    })
    assert r.status_code == 422, r.text
