"""修复轮 F3：出账、合同、抄表与产品简化（D1 只有月付 / D5 同日换租 / D8 去掉固定费用，
U-03 / U-08 / U-10 / U-11 / U-12 / U-13 / U-14 / U-15 / U-16 / U-17 / U-19 / U-24）。

每条用例断言**正确期望**（不是现状），对应 docs/testing/金额功能测试报告-T1/T2 的 bug 编号。
日期按 TEST_TODAY=2026-09-29 写死的用例在开头用 `_needs_frozen_today` 跳过别的日期。
"""
import threading
from datetime import date
from decimal import Decimal

import pytest

from conftest import FROZEN_TODAY, bills_of
from tests.test_imports import _lease_rows, _room_rows, _tenant_rows, _upload, _xlsx

from app.core.database import SessionLocal
from app.models.models import MeterReading, WaterCharge

needs_frozen_today = pytest.mark.skipif(
    FROZEN_TODAY != date(2026, 9, 29), reason="算例按 TEST_TODAY=2026-09-29 编排"
)


# ---------------------------------------------------------------- helpers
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


# ======================================================== D1 / D8：只有月付、没有固定费用
@pytest.mark.parametrize("cycle", ["quarterly", "semiyearly", "yearly"])
def test_sign_rejects_non_monthly_cycle(client, admin, base_data, cycle):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
        base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31", payment_cycle=cycle))
    assert r.status_code == 422, r.text
    assert "仅支持月付" in r.json()["message"]


def test_sign_rejects_fixed_fees_but_accepts_empty_list(client, admin, base_data):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
        base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31",
        fixed_fees=[{"name": "网费", "amount": "50"}]))
    assert r.status_code == 422, r.text
    assert "不支持固定费用" in r.json()["message"]
    # 旧前端仍会带 fixed_fees: [] 与 payment_cycle: monthly，照常签约
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31",
                  fixed_fees=[], payment_cycle="monthly")
    assert lease["payment_cycle"] == "monthly"


def test_renew_rejects_non_monthly_and_fixed_fees(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2026-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": "2027-12-31", "payment_cycle": "quarterly"})
    assert r.status_code == 422 and "仅支持月付" in r.json()["message"], r.text
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": "2027-12-31", "fixed_fees": [{"name": "网费", "amount": "50"}]})
    assert r.status_code == 422 and "不支持固定费用" in r.json()["message"], r.text


def test_import_cycle_column_accepts_only_monthly_or_blank(client, admin, base_data):
    """导入「付款周期」列保留（兼容旧模板列位），只认「月付」或留空。"""
    rooms = _room_rows("测试小院", [[ "测试小院", f"I{i}", "1000", "", "", "", "", ""] for i in range(3)])
    tenants = _tenant_rows([[f"导入{i}", f"1371111000{i}", "", "男", "", "", "", ""] for i in range(3)])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    rows = _lease_rows([
        ["测试小院", "I0", "导入0", "13711110000", "2026-09-01", "2027-08-31", "1000", "0", "月付", "1", ""],
        ["测试小院", "I1", "导入1", "13711110001", "2026-09-01", "2027-08-31", "1000", "0", "", "1", ""],
        ["测试小院", "I2", "导入2", "13711110002", "2026-09-01", "2027-08-31", "1000", "0", "季付", "1", ""],
    ])
    r = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["summary"]["imported"] == 2 and data["summary"]["failed"] == 1, data["summary"]
    failed = next(row for row in data["rows"] if row["status"] == "failed")
    assert any(e["field"] == "付款周期" and "仅支持月付" in e["message"] for e in failed["errors"]), failed


def test_import_dates_out_of_range_are_row_errors(client, admin, base_data):
    rooms = _room_rows("测试小院", [["测试小院", "J1", "1000", "", "", "", "", ""]])
    tenants = _tenant_rows([["范围", "13722220000", "", "男", "", "", "", ""]])
    _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False)
    _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False)
    rows = _lease_rows([["测试小院", "J1", "范围", "13722220000", "1999-12-31", "2100-01-01", "1000", "0", "月付", "1", ""]])
    r = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=True)
    assert r.status_code == 200, r.text
    errors = r.json()["data"]["rows"][0]["errors"]
    assert {e["field"] for e in errors} >= {"开始日期", "结束日期"}, errors


# ======================================================== U-03：到期未退补办续约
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


@needs_frozen_today
def test_renew_after_overstay_hands_bills_to_new_lease(client, admin, base_data):
    room, a, b = _overstay_then_renew(client, admin, base_data, {"end_date": "2027-06-30"})
    assert b["start_date"] == "2026-07-01"
    # 超期期间的周期单改挂到 B：A 只剩到期月及之前的单，没有孤儿
    assert {x["period"] for x in _rent_bills(client, admin, a["id"])} == {f"2026-0{m}" for m in range(3, 7)}
    b_rent = {x["period"]: x for x in _rent_bills(client, admin, b["id"])}
    assert set(b_rent) == {"2026-07", "2026-08", "2026-09"}
    # 已收的 7 月租金跟着单据走：不丢、仍是结清
    assert b_rent["2026-07"]["amount_received"] == 1000.0 and b_rent["2026-07"]["status"] == "paid"
    assert b_rent["2026-08"]["amount_due"] == 1150.0  # 读数一起改挂，电费仍在
    _invariants_ok(client, admin)

    # 给 B 补出 7~9 月：幂等跳过，同一房间每月只有一张租金单
    for m in (7, 8, 9):
        assert _generate(client, admin, f"2026-{m:02d}")["created_count"] == 0
    for m in (7, 8, 9):
        rents = [x for x in client.get("/api/v1/bills", headers=admin,
                                        params={"room_id": room, "page_size": 100}).json()["data"]["items"]
                 if x["type"] == "rent" and x["period"] == f"2026-{m:02d}" and x["status"] != "voided"]
        assert len(rents) == 1, (m, rents)
    db = SessionLocal()
    try:
        owners = {r.lease_id for r in db.query(MeterReading).filter(MeterReading.room_id == room,
                                                                    MeterReading.billing_month > "2026-06")}
        assert owners == {b["id"]}
    finally:
        db.close()
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renew_after_overstay_recomputes_rent_on_new_terms(client, admin, base_data):
    """续约调了月租：改挂过来的超期单按新合同月租重算；已收的 7 月变成部分收款（欠差额）。"""
    _room_id, _a, b = _overstay_then_renew(client, admin, base_data, {"end_date": "2027-06-30", "rent_price": "1200"})
    b_rent = {x["period"]: x for x in _rent_bills(client, admin, b["id"])}
    assert b_rent["2026-07"]["amount_due"] == 1200.0 and b_rent["2026-07"]["status"] == "partial"
    assert b_rent["2026-08"]["amount_due"] == 1350.0  # 1200 + 电费 150
    assert b_rent["2026-09"]["amount_due"] == 1200.0
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renew_after_overstay_rent_cut_below_received_keeps_amount(client, admin, base_data):
    """续约降租且 7 月已收 1000：应收不能降到已收之下，金额保持并备注交人工退差。"""
    _room_id, _a, b = _overstay_then_renew(client, admin, base_data, {"end_date": "2027-06-30", "rent_price": "800"})
    b_rent = {x["period"]: x for x in _rent_bills(client, admin, b["id"])}
    assert b_rent["2026-07"]["amount_due"] == 1000.0 and b_rent["2026-07"]["status"] == "paid"
    assert "人工退还" in (b_rent["2026-07"]["remark"] or "")
    assert b_rent["2026-09"]["amount_due"] == 800.0
    _invariants_ok(client, admin)


# ======================================================== U-08 / D5：退租占用到退租日
@needs_frozen_today
def test_new_lease_cannot_start_before_previous_checkout_but_same_day_ok(client, admin, base_data):
    room = base_data["room1"]
    a = _sign(client, admin, room, base_data["tenant_id"], "2026-07-01", "2027-06-30")
    r = client.post(f"/api/v1/leases/{a['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-10"})
    assert r.status_code == 200, r.text
    other = _tenant(client, admin, "换租")
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(room, other, "2026-09-05", "2027-09-04"))
    assert r.status_code == 400 and r.json()["error"] == "lease_overlap", r.text
    assert "2026-09-10" in r.json()["message"]
    # 同日换租（起租日 = 退租日）允许
    c = _sign(client, admin, room, other, "2026-09-10", "2027-09-09")
    assert c["status"] in ("active", "expiring")


@needs_frozen_today
def test_cancelled_lease_does_not_block_room(client, admin, base_data):
    """取消的合同（退租日 = 起租日前一天，从未入住）不占用房间。"""
    room = base_data["room1"]
    a = _sign(client, admin, room, base_data["tenant_id"], "2026-10-10", "2027-10-09")
    assert client.post(f"/api/v1/leases/{a['id']}/cancel", headers=admin).status_code == 200
    other = _tenant(client, admin, "取消后签")
    _sign(client, admin, room, other, "2026-10-10", "2027-10-09")


# ======================================================== U-10：并发出账不 500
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


# ======================================================== U-11：出账金额超上限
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
def test_reading_that_pushes_carrier_over_limit_is_400(client, admin, base_data):
    room = _room(client, admin, base_data, "BIG2", rent="99999990", electric_price="1.50")
    _sign(client, admin, room, _tenant(client, admin, "大额2"), "2026-08-01", "2027-07-31", rent_price="99999990")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "0", "reading_date": "2026-07-31", "billing_month": "2026-07"})
    assert r.status_code == 200, r.text
    _generate(client, admin, "2026-08")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text
    _invariants_ok(client, admin)


# ======================================================== U-16：读数跨度极大
@needs_frozen_today
def test_huge_usage_reading_is_400_not_500(client, admin, base_data):
    room = _room(client, admin, base_data, "HUGE", electric_price="1.50")
    _sign(client, admin, room, _tenant(client, admin, "跨度"), "2026-08-01", "2027-07-31")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "0", "reading_date": "2026-08-01", "billing_month": "2026-08"})
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "70000000", "reading_date": "2026-09-28",
        "billing_month": "2026-09"})  # 7000 万度 × 1.5 = 1.05 亿 > 9999 万
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text


# ======================================================== U-12 / U-24：日期范围
@pytest.mark.parametrize("start,end", [("0001-01-01", "0001-12-31"), ("1999-12-31", "2000-12-31"), ("2099-01-01", "2100-01-01")])
def test_sign_dates_out_of_range_422(client, admin, base_data, start, end):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"], start, end))
    assert r.status_code == 422, r.text
    assert "2000-01-01 ~ 2099-12-31" in r.json()["message"]
    # 没有落库，列表 / 工作台 / 自检照常
    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 0
    assert client.get("/api/v1/dashboard/stats", headers=admin).status_code == 200
    assert client.get("/api/v1/system/invariants", headers=admin).status_code == 200


def test_renew_end_date_out_of_range_422(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2026-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "9999-12-31"})
    assert r.status_code == 422, r.text


def test_renew_legacy_lease_ending_at_max_date_is_not_500(client, admin, base_data):
    """存量合同结束日在范围上限：续约起租日 +1 天会越界，拒绝而不是 500。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2099-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2099-12-31"})
    assert r.status_code in (400, 422), r.text


def test_reading_date_out_of_range_422(client, admin, base_data):
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": "1", "reading_date": "0001-01-01"})
    assert r.status_code == 422, r.text


# ======================================================== U-13：账期 0000-01
def test_period_year_0000_is_422_on_all_entries(client, admin, base_data):
    calls = [
        ("post", "/api/v1/bills/generate", {"json": {"period": "0000-01"}}),
        ("post", "/api/v1/meter-readings", {"json": {"room_id": base_data["room1"], "meter_type": "electric",
                                                     "reading": "1", "billing_month": "0000-01"}}),
        ("post", "/api/v1/meter-readings/batch", {"json": {"period": "0000-01", "items": []}}),
        ("post", "/api/v1/water-charges/batch", {"json": {"period": "0000-01", "items": []}}),
        ("get", "/api/v1/meter-readings/sheet", {"params": {"period": "0000-01"}}),
        ("post", "/api/v1/bills/generate", {"json": {"period": "2100-01"}}),
    ]
    for method, url, kwargs in calls:
        r = getattr(client, method)(url, headers=admin, **kwargs)
        assert r.status_code == 422, (url, r.status_code, r.text)


# ======================================================== U-14 / U-17：租金折算 0.00 仍出水电；删光水电作废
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
def test_monthly_bill_deleting_water_keeps_rent_bill(client, admin, base_data):
    """U-17 月付路径：综合单删掉水费后仍有租金，不会变成 0 元单。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-08-01", "2027-07-31")
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-08", "items": [{"lease_id": lease["id"], "adults": 1}]})
    charge_id = r.json()["data"]["saved"][0]["id"]
    _generate(client, admin, "2026-08")
    bill = _rent_bills(client, admin, lease["id"])[0]
    assert bill["amount_due"] == 1015.0
    assert client.delete(f"/api/v1/water-charges/{charge_id}", headers=admin).status_code == 200
    after = client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1000.0 and after["status"] == "unpaid"
    db = SessionLocal()
    try:
        assert db.query(WaterCharge).count() == 0
    finally:
        db.close()


# ======================================================== U-15：读数两位小数
@needs_frozen_today
def test_three_decimal_reading_is_quantized_before_amount(client, admin, base_data):
    room = _room(client, admin, base_data, "Q1", electric_price="1.20")
    _sign(client, admin, room, _tenant(client, admin, "小数"), "2026-08-01", "2027-07-31")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100.125", "reading_date": "2026-09-28", "billing_month": "2026-09"})
    assert r.status_code == 200, r.text
    rd = r.json()["data"]
    assert rd["reading"] == 100.13 and rd["usage_amount"] == 0.13
    # 金额 = 落库用量 × 单价 = 0.13 × 1.2 = 0.156 → 0.16（旧实现按 0.125 × 1.2 = 0.15）
    assert rd["amount"] == 0.16
    assert Decimal(str(rd["amount"])) == (Decimal("0.13") * Decimal("1.20")).quantize(Decimal("0.01"), "ROUND_HALF_UP")


# ======================================================== U-19：配置金额非有限 / 超范围
@pytest.mark.parametrize("value", ["1e999", "-1e999", "NaN", "Infinity", "1e-999"])
def test_config_money_extreme_values_are_400(client, admin, value):
    r = client.put("/api/v1/config", headers=admin, json={"items": {"water_fee_per_adult": value}})
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "config_value_invalid"
