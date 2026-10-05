"""修复轮 F2：账单收款与口径的回归用例。

覆盖 U-02/E1（账期口径冲回多缴）、U-05（上调记 surcharge 并按账单类型归桶）、
U-06/E2（paid_at 时区、微秒截断、范围校验）、U-18（先舍入再判 > 0）、U-21（空幂等键）、
U-22（保留前缀）、U-25（导出退款单状态文案）、U-27（关键字通配符按字面量）、
U-28（汇总无浮点噪声）、U-29（回收率向下取两位）、D2（已部分收款可改额）、
D4（押金退还单改低 → 退租后追加扣款，改高后进先出撤销）。

期望值全部在用例里用 Decimal 手算，不从被测接口反推。TEST_TODAY=2026-09-29。
"""
import io
from datetime import datetime
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.api.v1.dashboard import recovery_rate
from app.domain.charges import Charges
from app.services import bill_service

from conftest import FROZEN_TODAY, STAFF_PASSWORD, bills_of, travel_to

API = "/api/v1"

pytestmark = pytest.mark.skipif(
    FROZEN_TODAY is None or FROZEN_TODAY.isoformat() != "2026-09-29",
    reason="算例冻结在 TEST_TODAY=2026-09-29",
)


# ---------------------------------------------------------------- 工具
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


def rent_bill(client, h, lease_id, period):
    for b in bills_of(client, h, lease_id):
        if b["type"] == "rent" and b["period"] == period and b["status"] != "voided":
            return b
    raise AssertionError(f"没有 {period} 的租金单")


def pay(client, h, bill_id, amount, **kw):
    body = {"amount": str(amount), "pay_method": "cash", **kw}
    return client.post(f"{API}/bills/{bill_id}/pay", headers=h, json=body)


def bill(client, h, bill_id):
    return client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]


def lines(b):
    return {line["code"]: Decimal(str(line["amount"])) for line in b["charge_lines"]}


def income_row(client, h, month):
    rows = client.get(f"{API}/reports/income", headers=h).json()["data"]["rows"]
    return next(r for r in rows if r["month"] == month)


def ledger(client, h):
    return client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]


def invariants_ok(client, h):
    data = client.get(f"{API}/system/invariants", headers=h).json()["data"]
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"], bad


def staff_headers(client, admin):
    client.post(f"{API}/users", headers=admin,
                json={"username": "f2_staff", "real_name": "F2房管", "password": STAFF_PASSWORD, "role": "staff"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#F2pass2026"})
    tok = client.post(f"{API}/auth/login", json={"username": "f2_staff", "password": "Staff#F2pass2026"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def d(x) -> Decimal:
    return Decimal(str(x))


# ---------------------------------------------------------------- U-05 调增
def test_raise_rent_bill_is_surcharge_and_counts_as_rent(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    before = income_row(client, h, "2026-09")

    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "1200"})
    assert r.status_code == 200, r.text
    got = lines(r.json()["data"])
    assert got == {"rent": Decimal("1000"), "surcharge": Decimal("200")}  # 没有正 discount
    assert {l["code"]: l["label"] for l in r.json()["data"]["charge_lines"]}["surcharge"] == "调增"

    assert pay(client, h, b["id"], "1200").status_code == 200
    after = income_row(client, h, "2026-09")
    assert d(after["rent_received"]) - d(before["rent_received"]) == Decimal("1200.00")
    assert d(after["other_received"]) - d(before["other_received"]) == Decimal("0")
    invariants_ok(client, h)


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


def test_raise_manual_water_bill_goes_to_utility_bucket(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    r = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease, "type": "water", "amount_due": "50", "due_date": "2026-09-20", "period": "2026-09"})
    wid = r.json()["data"]["id"]
    before = income_row(client, h, "2026-09")
    client.put(f"{API}/bills/{wid}", headers=h, json={"amount_due": "80"})
    assert pay(client, h, wid, "80").status_code == 200
    after = income_row(client, h, "2026-09")
    assert d(after["utility_received"]) - d(before["utility_received"]) == Decimal("80.00")
    assert d(after["other_received"]) - d(before["other_received"]) == Decimal("0")


def test_split_payment_surcharge_follows_bill_type():
    # 租金单：租金 1000 + 调增 200，收 1200 → 全进租金
    assert bill_service.split_payment("rent", {"rent": 1000, "surcharge": 200}, 1200, 1200) == (1200.0, 0.0, 0.0)
    # 综合单：租金 1000 + 水 100 + 调增 100，收一半 600 → 租金 (1000+100)/1200*600=550，水电 50
    assert bill_service.split_payment("rent", {"rent": 1000, "water": 100, "surcharge": 100}, 1200, 600) == (550.0, 50.0, 0.0)
    # 赔偿单调增 → 其他
    assert bill_service.split_payment("compensation", {"compensation": 100, "surcharge": 50}, 150, 150) == (0.0, 0.0, 150.0)
    # 历史数据的正 discount 按调增处理：电费单 electric 30 + discount +43.33
    rent, utility, other = bill_service.split_payment("electric", {"electric": 30, "discount": 43.33}, 73.33, 73.33)
    assert (rent, utility, other) == (0.0, 73.33, 0.0)  # 电费 30 + 调增 43.33 都跟着电费单进水电桶


def test_adjust_total_to_rewrites_legacy_positive_discount():
    c = Charges({"rent": 1000, "discount": 200}).adjust_total_to(Decimal("1100"))
    assert c.items() == {"rent": Decimal("1000.00"), "surcharge": Decimal("100.00")}


# ---------------------------------------------------------------- U-18
def test_amount_rounding_to_zero_is_rejected(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    r = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease, "type": "other", "amount_due": "0.004", "due_date": "2026-09-20"})
    assert r.status_code == 400 and r.json()["error"] == "amount_invalid"
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "0.004"})
    assert r.status_code == 400 and r.json()["error"] == "amount_invalid"
    assert bill(client, h, b["id"])["amount_due"] == 1000


# ---------------------------------------------------------------- D2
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


# ---------------------------------------------------------------- U-21 / U-22
def test_empty_idempotency_key_is_treated_as_no_key(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    for _ in range(2):
        r = pay(client, h, b["id"], "2.00", idempotency_key="")
        assert r.status_code == 200, r.text
    r = pay(client, h, b["id"], "2.00", idempotency_key="   ")
    assert r.status_code == 200, r.text
    assert bill(client, h, b["id"])["amount_received"] == 6


def test_reserved_idempotency_prefix_is_rejected(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], deposit="1000")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    for key in (f"dep-offset:{lease}:{b['id']}", "ovp-offset:1:2", "DEP-OFFSET:x", "  ovp-offset:y"):
        r = pay(client, h, b["id"], "100", idempotency_key=key)
        assert r.status_code == 400, key
        assert r.json()["error"] == "idempotency_key_reserved"
    assert bill(client, h, b["id"])["amount_received"] == 0
    # 退租时押金抵扣照常入账，不会被客户端键「幂等跳过」
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], "1000")
    assert pay(client, h, b["id"], "100", idempotency_key="web-ok-1").status_code == 200
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-20"})
    assert r.status_code == 200, r.text
    assert bill(client, h, b["id"])["status"] == "paid"
    invariants_ok(client, h)


# ---------------------------------------------------------------- U-06 / E2
def test_paid_at_timezone_and_subsecond(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    # UTC 8/31 16:30 = 上海 9/1 00:30
    pay(client, h, b["id"], "10", paid_at="2026-08-31T16:30:00Z")
    # 小数秒截断，不进位到次日
    pay(client, h, b["id"], "10", paid_at="2026-08-31T23:59:59.700000")
    pay(client, h, b["id"], "10", paid_at="2026-09-01T00:30:00+08:00")
    times = sorted(p["paid_at"] for p in bill(client, h, b["id"])["payments"])
    assert times == ["2026-08-31 23:59:59", "2026-09-01 00:30:00", "2026-09-01 00:30:00"]


def test_paid_at_range_is_validated(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    r = pay(client, h, b["id"], "10", paid_at="2026-07-31T23:59:59")
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    assert "起租日" in r.json()["message"]
    r = pay(client, h, b["id"], "10", paid_at="2026-09-30T00:00:00")
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    assert "晚于当前时间" in r.json()["message"]
    # 起租日当天 00:00 与「此刻」都允许
    assert pay(client, h, b["id"], "10", paid_at="2026-08-01T00:00:00").status_code == 200
    assert pay(client, h, b["id"], "10", paid_at="2026-09-29T00:00:00").status_code == 200


def test_default_paid_at_truncates_microseconds(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    with travel_to(datetime(2026, 9, 29, 23, 59, 59, 700000)):
        assert pay(client, h, b["id"], "10").status_code == 200
    assert bill(client, h, b["id"])["payments"][0]["paid_at"] == "2026-09-29 23:59:59"


def test_refund_paid_at_rules(client, admin, base_data):
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    url = f"{API}/bills/{refund['id']}/refund"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-09-30T08:00:00+08:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-07-01T00:00:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-09-28T16:00:00.999Z"})
    assert r.status_code == 200, r.text
    assert bill(client, h, refund["id"])["payments"][0]["paid_at"] == "2026-09-29 00:00:00"
    r = client.post(url, headers=h, json={"amount": "10", "idempotency_key": "dep-offset:9:9"})
    assert r.status_code == 400 and r.json()["error"] == "idempotency_key_reserved"


# ---------------------------------------------------------------- U-25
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


# ---------------------------------------------------------------- U-27
def test_keyword_wildcards_are_literal(client, admin, base_data):
    h = admin
    sign(client, h, base_data["room1"], base_data["tenant_id"])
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


# ---------------------------------------------------------------- U-28
def test_bill_summary_has_no_float_noise(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    a = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease, "type": "other", "amount_due": "0.10", "due_date": "2026-09-20"}).json()["data"]["id"]
    client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease, "type": "other", "amount_due": "0.20", "due_date": "2026-09-21"})
    pay(client, h, a, "0.10")
    s = client.get(f"{API}/bills", headers=h, params={"lease_id": lease}).json()["data"]["summary"]
    assert s["total_due"] == 0.3 and s["income_due"] == 0.3
    assert s["total_received"] == 0.1


def test_dashboard_trend_has_no_float_noise(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    ids = []
    for amt in ("0.10", "0.20", "809.22"):
        ids.append(client.post(f"{API}/bills", headers=h, json={
            "lease_id": lease, "type": "other", "amount_due": amt, "due_date": "2026-09-20"}).json()["data"]["id"])
    for bid, amt in zip(ids, ("0.10", "0.20", "809.22")):
        pay(client, h, bid, amt)
    st = client.get(f"{API}/dashboard/stats", headers=h).json()["data"]
    assert st["income_trend"]["other"][-1] == 809.52
    assert income_row(client, h, "2026-09")["other_received"] == 809.52


# ---------------------------------------------------------------- U-29
def test_recovery_rate_rounds_down():
    assert recovery_rate(Decimal("100021129.16"), Decimal("100039906.40")) == 99.98
    assert recovery_rate(Decimal("99999999.98"), Decimal("99999999.99")) == 99.99
    assert recovery_rate(Decimal("1000"), Decimal("1000")) == 100.0
    assert recovery_rate(Decimal("1"), Decimal("3")) == 33.33
    assert recovery_rate(Decimal("2"), Decimal("3")) == 66.66
    assert recovery_rate(Decimal("0"), Decimal("0")) is None


def test_dashboard_recovery_rate_below_100(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], rent="9999.99")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    pay(client, h, b["id"], "9999.98")
    kpi = client.get(f"{API}/dashboard/stats", headers=h, params={"period": "2026-09"}).json()["data"]["kpi"]
    assert kpi["recovery_rate"] == 99.99


# ---------------------------------------------------------------- U-02 / E1
def _period_numbers(client, h, period):
    st = client.get(f"{API}/dashboard/stats", headers=h, params={"period": period}).json()["data"]
    s = client.get(f"{API}/bills", headers=h, params={"period": period}).json()["data"]["summary"]
    row = income_row(client, h, period)
    return st, s, row


def test_period_caliber_excludes_returned_overpaid(client, admin, base_data):
    """月租 1000，9/1 已收整月，9/10 退租折算 333.33，多缴 666.67 随押金退还：
    9 月账期应收 333.33、已收 333.33（工作台 / 院落行 / 报表 / 账单列表 summary 一致）。"""
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    pay(client, h, b["id"], "1000")
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-10"})
    assert r.status_code == 200, r.text
    assert d(r.json()["data"]["overpaid"]) == Decimal("666.67")

    st, s, row = _period_numbers(client, h, "2026-09")
    expect = 333.33
    assert st["kpi"]["month_due"] == expect and st["kpi"]["month_received"] == expect
    assert st["kpi"]["recovery_rate"] == 100.0
    court = next(c for c in st["courtyard_collection"] if c["id"] == base_data["courtyard_id"])
    assert court["amount_due"] == expect and court["amount_received"] == expect
    assert st["due_vs_received"]["due"][-1] == expect and st["due_vs_received"]["received"][-1] == expect
    assert row["due"] == expect and row["period_received"] == expect
    assert s["income_due"] == expect and s["income_received"] == expect and s["income_remaining"] == 0
    # 到账月口径保持现状：9 月收 1000、退租开退还单冲回 666.67
    assert row["received"] == 333.33 and row["overpaid_returned"] == 666.67
    invariants_ok(client, h)


def test_overpaid_moved_to_arrears_not_double_counted(client, admin, base_data):
    """SC-58 型：押金 300；8 月欠 1000，9 月已收整月，9/20 退租折算 666.67、多缴 333.33：
    押金先抵 300、多缴再抵 333.33。按账期 8 月 633.33 + 9 月 666.67 = 现金 1300。"""
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01", deposit="300")
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], "300")
    generate(client, h, "2026-08")
    generate(client, h, "2026-09")
    pay(client, h, rent_bill(client, h, lease, "2026-09")["id"], "1000")
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-20"})
    assert r.status_code == 200, r.text

    aug = income_row(client, h, "2026-08")
    sep = income_row(client, h, "2026-09")
    assert aug["period_received"] == 633.33
    assert sep["period_received"] == 666.67 and sep["due"] == 666.67
    assert d(aug["period_received"]) + d(sep["period_received"]) == Decimal("1300.00")
    s_aug = client.get(f"{API}/bills", headers=h, params={"period": "2026-08"}).json()["data"]["summary"]
    assert s_aug["income_received"] == 633.33 and s_aug["income_remaining"] == 366.67
    invariants_ok(client, h)


def test_bill_summary_income_received_never_exceeds_due(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    pay(client, h, rent_bill(client, h, lease, "2026-09")["id"], "1000")
    client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-10"})
    s = client.get(f"{API}/bills", headers=h, params={"period": "2026-09"}).json()["data"]["summary"]
    st = client.get(f"{API}/dashboard/stats", headers=h, params={"period": "2026-09"}).json()["data"]["kpi"]
    assert s["income_received"] <= s["income_due"]
    assert s["income_received"] == st["month_received"] and s["income_due"] == st["month_due"]


# ---------------------------------------------------------------- D4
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


def test_lower_refund_creates_deduction_offset_by_deposit(client, admin, base_data):
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    assert refund["amount_due"] == 1033.33  # 2000 − 966.67
    led0, row0 = ledger(client, h), income_row(client, h, "2026-09")

    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "833.33"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["amount_due"] == 833.33
    ded = data["deduction_bill"]
    assert ded["amount"] == 200.0 and ded["bill_no"]

    dbill = bill(client, h, ded["bill_id"])
    assert dbill["type"] == "compensation" and dbill["status"] == "paid"
    assert dbill["period"] == "2026-09" and dbill["due_date"] == "2026-09-29"
    assert dbill["detail"]["refund_bill_id"] == refund["id"]
    assert [p["pay_method"] for p in dbill["payments"]] == ["deposit"]

    led1, row1 = ledger(client, h), income_row(client, h, "2026-09")
    assert d(led1["applied"]) - d(led0["applied"]) == Decimal("200.00")
    assert d(led0["holding"]) - d(led1["holding"]) == Decimal("200.00")
    assert d(led0["pending_refund"]) - d(led1["pending_refund"]) == Decimal("200.00")
    # 收入计在当天（9 月到账、9 月账期）的「其他」
    assert d(row1["other_received"]) - d(row0["other_received"]) == Decimal("200.00")
    assert d(row1["period_received"]) - d(row0["period_received"]) == Decimal("200.00")
    invariants_ok(client, h)


def test_raise_refund_undoes_deductions_lifo(client, admin, base_data):
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    led0 = ledger(client, h)
    first = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "933.33"}).json()["data"]["deduction_bill"]
    second = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "833.33"}).json()["data"]["deduction_bill"]
    assert first["amount"] == 100 and second["amount"] == 100

    # 改高 50：撤掉最近那张（100），再按差额重开一张 50
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "883.33"})
    data = r.json()["data"]
    assert data["undone_bills"] == [second["bill_no"]]
    assert data["deduction_bill"]["amount"] == 50
    assert bill(client, h, second["bill_id"])["status"] == "voided"
    assert bill(client, h, second["bill_id"])["amount_received"] == 0
    assert bill(client, h, first["bill_id"])["status"] == "paid"
    assert d(ledger(client, h)["applied"]) - d(led0["applied"]) == Decimal("150.00")
    invariants_ok(client, h)

    # 改回结算应退：全部撤销，在手押金恢复
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "1033.33"})
    assert r.json()["data"]["deduction_bill"] is None
    led2 = ledger(client, h)
    assert led2["applied"] == led0["applied"] and led2["holding"] == led0["holding"]
    assert lines(bill(client, h, refund["id"])) == {"deposit_refund": Decimal("1033.33")}
    invariants_ok(client, h)

    # 不能超过结算算出的应退额
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "1033.34"})
    assert r.status_code == 400 and r.json()["error"] == "refund_raise_exceeds_settlement"


def test_lower_refund_rules(client, admin, base_data):
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    staff = staff_headers(client, admin)
    r = client.put(f"{API}/bills/{refund['id']}", headers=staff, json={"amount_due": "500"})
    assert r.status_code == 403
    assert client.post(f"{API}/bills/{refund['id']}/refund", headers=h, json={"amount": "500"}).status_code == 200
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "499.99"})
    assert r.status_code == 400 and r.json()["error"] == "bill_amount_below_received"
    assert "已退" in r.json()["message"]
    # 改到已退即结清
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "500"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid"
    assert r.json()["data"]["deduction_bill"]["amount"] == 533.33
    invariants_ok(client, h)


def test_lower_refund_into_overpaid_part(client, admin, base_data):
    """押金 0、9 月已交整月、9/10 退租：退还单全是多缴 666.67。改低 100 → 多缴抵扣，
    不动押金台账的「押金抵扣」，退还单的多缴 meta 同步减少。"""
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    pay(client, h, rent_bill(client, h, lease, "2026-09")["id"], "1000")
    client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-10"})
    refund = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit_refund")
    assert refund["amount_due"] == 666.67 and refund["detail"]["overpaid"] == 666.67
    led0 = ledger(client, h)

    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "566.67"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["detail"]["overpaid"] == 566.67
    led1 = ledger(client, h)
    assert led1["applied"] == led0["applied"] and led1["holding"] == led0["holding"]
    assert d(led0["pending_overpaid"]) - d(led1["pending_overpaid"]) == Decimal("100.00")
    invariants_ok(client, h)

    # 撤销：多缴还原
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "666.67"})
    assert r.json()["data"]["detail"]["overpaid"] == 666.67
    assert ledger(client, h)["pending_overpaid"] == led0["pending_overpaid"]
    invariants_ok(client, h)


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
