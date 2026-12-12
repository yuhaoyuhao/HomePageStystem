"""退租结算流程：预览、折算、终读、补办退租清理、并发（所有者 `services/lease_checkout`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import os
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pytest
from sqlalchemy import create_engine, func, text
from sqlalchemy.orm import sessionmaker

from conftest import bills_of, deposit_bill_of, pay_off, TODAY, travel_to
from tests.lease_helpers import (
    _generate,
    _invariants_ok,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.core.database import engine, SessionLocal
from app.core.errors import AppError
from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease, MeterReading, OperationLog, PaymentRecord, WaterCharge
from app.services.income import split_payment
from app.services.lease_checkout import checkout_settlement
from app.utils.text import REMARK_MAX

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _broken_f1(client, admin) -> dict:
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}


def _generate_f1(client, admin, period):
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _db_counts() -> dict:
    with SessionLocal() as s:
        return {
            "bills": s.query(func.count(Bill.id)).scalar(),
            "payments": s.query(func.count(PaymentRecord.id)).scalar(),
            "readings": [(r.id, r.lease_id, str(r.reading), str(r.amount)) for r in s.query(MeterReading).order_by(MeterReading.id)],
            "water": [(w.id, w.lease_id, w.billing_month, str(w.amount)) for w in s.query(WaterCharge).order_by(WaterCharge.id)],
            "logs": s.query(func.count(OperationLog.id)).filter(OperationLog.action == "退租结算").scalar(),
            "seq": sorted(tuple(r) for r in s.execute(text("SELECT `key`, last_no FROM sys_sequence")).all()),
        }


def _lease_f1(client, admin, base_data, *, room="room2", start="2026-09-01", end="2027-08-31",
           rent="1000", deposit="1000", electric_deposit="0", pay_deposit=True) -> dict:
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data[room], "tenant_id": base_data["tenant_id"],
            "start_date": start, "end_date": end, "rent_price": rent, "deposit": deposit,
            "electric_deposit": electric_deposit, "payment_day": 1,
        },
    )
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


def _manual(client, admin, lease_id, type_, amount, due="2026-09-10", period="2026-09") -> dict:
    r = client.post(
        "/api/v1/bills", headers=admin,
        json={"lease_id": lease_id, "type": type_, "amount_due": amount, "due_date": due, "period": period},
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout_f1(client, admin, lease_id, body, *, dry_run=False, expect=200):
    url = f"/api/v1/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    r = client.post(url, headers=admin, json=body)
    assert r.status_code == expect, r.text
    return r.json()["data"] if expect == 200 else r.json()


def _lines_f1(bill: dict) -> dict:
    return {line["code"]: line["amount"] for line in bill.get("charge_lines") or []}


def _bill(client, admin, lease_id, *, type_, period):
    found = [b for b in bills_of(client, admin, lease_id)
             if b["type"] == type_ and b["period"] == period and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _broken_g3(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants_g3(client, h)["checks"] if not c["ok"]}


def _invariants_g3(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


def _surcharge_case(client, h, base_data, paid: str | None):
    """9/1 起租，月租 1000、押金 1000 已收；9 月单 1000 改到 1200（surcharge +200）；按 paid 收款；9/15 退租。"""
    lease = _lease_g3(client, h, base_data["room2"], base_data["tenant_id"])
    _generate_g3(client, h, "2026-09")
    sep = _one(client, h, lease["id"], "rent", "2026-09")
    r = client.put(f"{API}/bills/{sep['id']}", headers=h, json={"amount_due": "1200"})
    assert r.status_code == 200 and _lines_g3(r.json()["data"]) == {"rent": d("1000"), "surcharge": d("200")}, r.text
    if paid:
        pay_off(client, h, sep["id"], paid)
    r = _checkout_g3(client, h, lease["id"], {"checkout_date": "2026-09-15"})
    assert r.status_code == 200, r.text
    return lease, r.json()["data"]


def _generate_g3(client, h, period) -> dict:
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout_g3(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


def _lease_g3(client, h, room, tenant, *, start="2026-09-01", end="2027-08-31", rent="1000", deposit="1000",
           pay_deposit=True, **extra) -> dict:
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0", "payment_day": 1, **extra,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


def _lines_g3(bill: dict) -> dict:
    return {line["code"]: d(line["amount"]) for line in bill.get("charge_lines") or []}


def d(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _one(client, h, lease_id, type_, period=None) -> dict:
    found = [b for b in bills_of(client, h, lease_id)
             if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _reading(client, h, room, value, day, month):
    r = client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": "electric", "reading": value, "reading_date": day, "billing_month": month})
    assert r.status_code == 200, r.text


def _meter_case(client, h, base_data):
    """7/31 基准 500（空置期）；8/1 起租（月租 1000、押金 1000 已收）；8/30 抄 620 → 8 月 1000 + 120×1.2 = 1144 收清；
    出 9 月账；9/12 抄 660（本合同、9 月）。"""
    room = base_data["room2"]
    _reading(client, h, room, "500", "2026-07-31", "2026-07")
    lease = _lease_g3(client, h, room, base_data["tenant_id"], start="2026-08-01")
    _reading(client, h, room, "620", "2026-08-30", "2026-08")
    _generate_g3(client, h, "2026-08")
    aug = _one(client, h, lease["id"], "rent", "2026-08")
    assert d(aug["amount_due"]) == d("1144.00")
    pay_off(client, h, aug["id"], "1144.00")
    _generate_g3(client, h, "2026-09")
    _reading(client, h, room, "660", "2026-09-12", "2026-09")
    return lease, room


def _sep_readings(room_id: int, month: str) -> list[tuple]:
    with SessionLocal() as db:
        rows = db.query(MeterReading).filter(MeterReading.room_id == room_id, MeterReading.billing_month == month).all()
        return sorted(
            (str(r.reading_date), r.reading, r.lease_id, r.previous_reading, r.usage_amount, r.amount) for r in rows
        )


def _rent_p1(client, admin, lease_id, period):
    return next(b for b in _rent_bills(client, admin, lease_id) if b["period"] == period)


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


def _invariants_a1(client, admin):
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


def _electric_price_as_old_water(client, admin, base_data):
    """规则变化（ADR-0010）：水表不再新录，读数段归属的用例改用电表。院落电价设成原水价
    4.50，各用例的金额数字保持不变。"""
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text


def _readings(client, admin, room):
    return client.get(f"{API}/meter-readings", headers=admin, params={"room_id": room, "page_size": 50}).json()["data"]["items"]


def _second_tenant(client, admin):
    return client.post(f"{API}/tenants", headers=admin, json={
        "name": "李四", "phone": "13800000002", "id_card_no": "110101199002021234"}).json()["data"]["id"]


def _checkout_a1(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _comp_bills(client, admin, lease_id):
    return [b for b in bills_of(client, admin, lease_id) if b["type"] == "compensation"]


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


def _rent_a2(client, h, lease_id, period=None, live=True):
    return [
        b for b in bills_of(client, h, lease_id)
        if b["type"] == "rent" and (period is None or b["period"] == period) and (not live or b["status"] != "voided")
    ]


def _monthly_checkout(client, h, base_data_old_water_price, deposit="0"):
    """月付 7/1 起租，8 月读数 100，9/10 带电表读数 110 退租（9 月租金 333.33 + 电费 45 开成结算单）。"""
    room = base_data_old_water_price["room2"]
    lid = _monthly(client, h, room, base_data_old_water_price["tenant_id"], deposit)
    if deposit != "0":
        dep = deposit_bill_of(client, h, lid)  # 房屋押金单；电费押金另有一张（ADR-0010）
        pay_off(client, h, dep["id"], deposit)
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-07"})
    assert _read(client, h, room, "2026-08", "100").status_code == 200
    s = client.post(f"{API}/leases/{lid}/checkout", headers=h,
                    json={"checkout_date": "2026-09-10", "compensation": "0", "electric_reading": "110"})
    assert s.status_code == 200, s.text
    settle = next(b for b in bills_of(client, h, lid)
                  if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    assert settle["detail"].get("electric") == 45 and settle["detail"].get("rent") == 333.33, settle
    final = next(x for x in _readings_all(client, h, room) if x["billing_month"] == "2026-09")
    return room, lid, settle, final


def _readings_all(client, h, room):
    return client.get(f"{API}/meter-readings", headers=h, params={"room_id": room, "page_size": 100}).json()["data"]["items"]


def _read(client, h, room, month, value, mtype="electric"):
    return client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": mtype, "reading": value,
        "billing_month": month, "reading_date": f"{month}-25",
    })


def _monthly(client, h, room, tenant, deposit="0"):
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": "2026-07-01", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@pytest.fixture()
def base_data_old_water_price(base_data, client, admin):
    """同 conftest.base_data，院落电价改成 4.50（原水价），金额断言沿用原数字。"""
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text
    return base_data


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
def test_d3_preview_equals_checkout_and_leaves_no_trace(client, admin, base_data):
    """预览与正式退租同一套计算：结果一致；预览不留账单、流水、读数、水费、日志、单号。

    电价 1.20（院落默认）；8/31 基准读数 100；9/1 起租，月租 1000，押金 1000。
    9 月租金单已收 400；手工赔偿 300、其他 50（账期 2026-10，D3 不论账期都扣）未收。
    9/20 退租：终读 160、水费填 30、结算参数赔偿 100。
      公平值：租金 666.67 + 水 30 + 电 (160−100)×1.2 = 72 → 768.67；欠 768.67 − 400 = 368.67
      欠缴 = 368.67 + 300 + 50 = 718.67；应退 = 1000 − 718.67 − 100 = 181.33
    """
    lease = _lease_f1(client, admin, base_data)
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    _generate_f1(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "400")
    comp = _manual(client, admin, lease["id"], "compensation", "300.00")
    other = _manual(client, admin, lease["id"], "other", "50.00", due="2026-10-05", period="2026-10")
    body = {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30", "compensation": "100"}

    before_bills = bills_of(client, admin, lease["id"])
    before = _db_counts()
    preview = _checkout_f1(client, admin, lease["id"], body, dry_run=True)
    assert preview["dry_run"] is True
    assert bills_of(client, admin, lease["id"]) == before_bills
    assert _db_counts() == before
    assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] != "terminated"

    assert preview["unpaid_total"] == 718.67
    assert preview["refund"] == 181.33
    assert {r["bill_id"] for r in preview["manual_offset_bills"]} == {comp["id"], other["id"]}
    assert "将从押金中扣除" in preview["note"]
    # 本次新开的赔偿单进 offset_bills（new=true，预览里没有 id），不进 manual_offset_bills
    new_rows = [r for r in preview["offset_bills"] if r["new"]]
    assert [(r["type"], r["amount"], r["bill_id"]) for r in new_rows] == [("compensation", 100.0, None)]

    real = _checkout_f1(client, admin, lease["id"], body)
    assert real["dry_run"] is False

    def comparable(result):
        out = {k: v for k, v in result.items() if k not in ("dry_run", "offset_bills", "note")}
        out["offset_bills"] = [{k: v for k, v in r.items() if not (k == "bill_id" and r["new"])}
                               for r in result["offset_bills"]]
        return out

    assert comparable(preview) == comparable(real)
    assert preview["note"].replace("将从", "已从") == real["note"]
    # 正式退租：手工单全部押金抵扣结清；租金单行项目是真实构成（U-04）
    by_id = {b["id"]: b for b in bills_of(client, admin, lease["id"])}
    assert by_id[comp["id"]]["status"] == "paid" and by_id[other["id"]]["status"] == "paid"
    assert _lines_f1(by_id[rent["id"]]) == {"rent": 666.67, "water": 30.0, "electric": 72.0}
    assert by_id[rent["id"]]["amount_due"] == 768.67
    assert _broken_f1(client, admin) == {}


@needs_frozen_today
def test_d3_preview_validation_errors_match_checkout(client, admin, base_data):
    """预览对非法入参同样报错（同一套校验），且报错后不留痕。"""
    lease = _lease_f1(client, admin, base_data)
    err = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-08-01"}, dry_run=True, expect=400)
    assert err["error"] == "checkout_date_invalid"


@needs_frozen_today
def test_u04_partially_paid_rent_bill_rewrites_lines_not_discount(client, admin, base_data):
    """T3-12 复现：9 月单收 400 后 9/20 退租（终读 160、水费 30）。

    明细 = 租金 666.67 + 水 30 + 电 (160−100)×1.20 = 72，无 discount；收清后按行项目拆桶
    租金 666.67 / 水电 102.00 / 其他 0。
    """
    lease = _lease_f1(client, admin, base_data, deposit="0")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    _generate_f1(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "400")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30"})
    assert s["unpaid_total"] == 368.67
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert _lines_f1(after) == {"rent": 666.67, "water": 30.0, "electric": 72.0}
    pay_off(client, admin, rent["id"], "368.67")
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert split_payment("rent", after["detail"], after["amount_due"], after["amount_due"]) == (666.67, 102.0, 0.0)


@needs_frozen_today
def test_u09_final_reading_below_mid_month_reading_rejected(client, admin, base_data):
    """7/31 基准 500；8/1 起租；8/30 抄 620；9/12 抄 660；9/15 退租终读 625 → 400；680 → 用量 680−620=60。"""
    def reading(value, day, month):
        r = client.post("/api/v1/meter-readings", headers=admin, json={
            "room_id": base_data["room2"], "meter_type": "electric", "reading": value,
            "reading_date": day, "billing_month": month})
        assert r.status_code == 200, r.text

    reading("500", "2026-07-31", "2026-07")
    lease = _lease_f1(client, admin, base_data, start="2026-08-01")
    reading("620", "2026-08-30", "2026-08")
    reading("660", "2026-09-12", "2026-09")
    err = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "625"}, expect=400)
    assert err["error"] == "checkout_reading_below_last" and "660" in err["message"]
    # 被拒后读数原样保留
    with SessionLocal() as db:
        sep = db.query(MeterReading).filter(MeterReading.billing_month == "2026-09").one()
        assert sep.reading == Decimal("660.00")
    _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "680"})
    with SessionLocal() as db:
        sep = db.query(MeterReading).filter(MeterReading.billing_month == "2026-09").one()
        assert (sep.reading, sep.previous_reading, sep.usage_amount) == (Decimal("680.00"), Decimal("620.00"), Decimal("60.00"))


@needs_frozen_today
def test_d6_backdated_checkout_purges_later_water_and_detaches_readings(client, admin, base_data):
    """6/1 起租；录了 8 月水费与 8 月电表读数（未出账）；今天补办 6/12 退租。
    8 月水费记录删除、8 月读数解除归属（读数保留）、自检第 6 项不报红。"""
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-05-31", "billing_month": "2026-05"})
    lease = _lease_f1(client, admin, base_data, start="2026-06-01", deposit="0")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "150",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-08", "items": [{"lease_id": lease["id"], "adults": 2}]})
    assert r.status_code == 200 and not r.json()["data"].get("errors"), r.text
    assert "meter_without_bill" in _broken_f1(client, admin)  # 8 月还没出账：录了没出账本来就报

    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-06-12"})
    assert "补办退租" in s["note"] and "2026-08" in s["note"]
    with SessionLocal() as db:
        assert db.query(WaterCharge).filter(WaterCharge.lease_id == lease["id"]).count() == 0
        aug = db.query(MeterReading).filter(MeterReading.billing_month == "2026-08").one()
        assert aug.lease_id is None and aug.reading == Decimal("150.00")
    assert "meter_without_bill" not in _broken_f1(client, admin)


@needs_frozen_today
def test_backdated_final_reading_above_later_own_reading_rejected(client, admin, base_data):
    """补办 9/10 退租、终读 670 > 9/12 已录 660 → 400 checkout_reading_above_next（预览同样），9/12 读数原样。"""
    lease, room = _meter_case(client, admin, base_data)
    before = _sep_readings(room, "2026-09")
    for dry in (True, False):
        r = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "670"}, dry_run=dry)
        assert r.status_code == 400 and r.json()["error"] == "checkout_reading_above_next", r.text
        assert "660" in r.json()["message"] and "2026-09-12" in r.json()["message"]
    assert _sep_readings(room, "2026-09") == before
    assert len(before) == 1 and before[0][:3] == ("2026-09-12", Decimal("660.00"), lease["id"])


@needs_frozen_today
def test_backdated_final_reading_keeps_later_reading_as_vacancy(client, admin, base_data):
    """终读 650（620 ≤ 650 ≤ 660）：电费 (650−620)×1.2 = 36.00；结算 1000×10÷30 = 333.33 + 36.00 = 369.33；
    押金 1000 → 应退 630.67。9/12 的 660 不被覆盖：改记空置期，上次读数接到 650 → 用量 10、金额 12.00（不进账单）。"""
    lease, room = _meter_case(client, admin, base_data)
    preview = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "650"}, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert len(_sep_readings(room, "2026-09")) == 1, "预览不留痕"
    r = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "650"})
    assert r.status_code == 200, r.text
    s = r.json()["data"]
    assert (d(s["unpaid_total"]), d(s["refund"])) == (d("369.33"), d("630.67"))
    assert (d(preview.json()["data"]["unpaid_total"]), d(preview.json()["data"]["refund"])) == (d("369.33"), d("630.67"))
    assert _sep_readings(room, "2026-09") == [
        ("2026-09-10", Decimal("650.00"), lease["id"], Decimal("620.00"), Decimal("30.00"), Decimal("36.00")),
        ("2026-09-12", Decimal("660.00"), None, Decimal("650.00"), Decimal("10.00"), Decimal("12.00")),
    ]
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert _lines_g3(sep) == {"rent": d("333.33"), "electric": d("36.00")}
    assert _broken_g3(client, admin) == {}


@needs_frozen_today
def test_final_reading_above_next_month_reading_uses_new_code(client, admin, base_data):
    """后一条在下个账期（补办退租解除归属的那条）时一样是上限，错误码同为 checkout_reading_above_next。
    7/31 基准 500；8/1 起租；8/20 抄 600（8 月）；9/12 抄 660（9 月）。补办 8/25 退租：终读 670 > 660 → 400，读数不动；
    终读 650 → 8 月电费 (650−500)×1.2 = 180.00；9/12 那条解除归属，上次读数接到 650 → 用量 10。"""
    room = base_data["room2"]
    _reading(client, admin, room, "500", "2026-07-31", "2026-07")
    lease = _lease_g3(client, admin, room, base_data["tenant_id"], start="2026-08-01")
    _reading(client, admin, room, "600", "2026-08-20", "2026-08")
    _reading(client, admin, room, "660", "2026-09-12", "2026-09")
    before = _sep_readings(room, "2026-09")
    r = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-08-25", "electric_reading": "670"})
    assert r.status_code == 400 and r.json()["error"] == "checkout_reading_above_next", r.text
    assert _sep_readings(room, "2026-09") == before and before[0][2] == lease["id"]
    r = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-08-25", "electric_reading": "650"})
    assert r.status_code == 200, r.text
    assert _sep_readings(room, "2026-09") == [
        ("2026-09-12", Decimal("660.00"), None, Decimal("650.00"), Decimal("10.00"), Decimal("12.00"))]
    aug = _one(client, admin, lease["id"], "rent", "2026-08")
    assert _lines_g3(aug)["electric"] == d("180.00")
    assert _broken_g3(client, admin) == {}


@needs_frozen_today
def test_backdated_final_reading_conflicts_with_existing_vacancy_reading(client, admin, base_data):
    """9/1 空置期读数 100；9/5 起租；9/20 抄 130（归本合同）。补办 9/15 退租、终读 120：9/20 那条要改记空置期，
    但 9 月已有一条空置期读数 → 400 checkout_reading_conflict，两条读数都不动。"""
    room = base_data["room2"]
    _reading(client, admin, room, "100", "2026-09-01", "2026-09")
    lease = _lease_g3(client, admin, room, base_data["tenant_id"], start="2026-09-05")
    _reading(client, admin, room, "130", "2026-09-20", "2026-09")
    before = _sep_readings(room, "2026-09")
    r = _checkout_g3(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "checkout_reading_conflict", r.text
    assert _sep_readings(room, "2026-09") == before


@needs_frozen_today
# 用户决定：调增是一次性加收，退租时全额保留、不折算，结算应收与收款进度无关（三种收款情形都结 700）
def test_checkout_keeps_full_surcharge_when_unpaid(client, admin, base_data):
    """未收：折算 1000×15÷30 = 500 + 调增全额 200 → 结算 700；押金 1000 → 应退 300。"""
    lease, s = _surcharge_case(client, admin, base_data, None)
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("700.00"), d("0"), d("300.00"))
    sett = _one(client, admin, lease["id"], "rent", "2026-09")
    assert _lines_g3(sett) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken_g3(client, admin) == {}


@needs_frozen_today
def test_checkout_keeps_paid_surcharge_out_of_overpaid(client, admin, base_data):
    """已收清 1200：公平应收 500 + 调增全额 200 = 700，多缴 1200 − 700 = 500；应退 1000 + 500 = 1500。"""
    lease, s = _surcharge_case(client, admin, base_data, "1200")
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("0"), d("500.00"), d("1500.00"))
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert (d(sep["amount_due"]), d(sep["amount_received"])) == (d("700.00"), d("1200.00"))
    assert _lines_g3(sep) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken_g3(client, admin) == {}


@needs_frozen_today
def test_checkout_partially_paid_surcharge(client, admin, base_data):
    """已收 300：公平应收 500 + 200 = 700（与收款进度无关），欠 400 由押金抵扣；应退 1000 − 400 = 600。"""
    lease, s = _surcharge_case(client, admin, base_data, "300")
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("400.00"), d("0"), d("600.00"))
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert (d(sep["amount_due"]), d(sep["amount_received"]), sep["status"]) == (d("700.00"), d("700.00"), "paid")
    assert _lines_g3(sep) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken_g3(client, admin) == {}


@needs_frozen_today
def test_checkout_waits_for_concurrent_payment_and_keeps_paid_money(client, admin, base_data):
    """退租结算与收款并发：收款方已锁住当期租金单、记了 500 还没提交。结算必须等它提交后再判断，
    不能按旧的「未收」把这张单作废（钱挂在作废单上），再从押金里重收一遍。"""
    room = _room(client, admin, base_data, "P104")
    a = _sign(client, admin, room, _tenant(client, admin, "并发退租"), "2026-09-01", "2027-08-31")
    _generate(client, admin, "2026-09")
    bill_id = _rent_p1(client, admin, a["id"], "2026-09")["id"]

    payer = sessionmaker(bind=engine)()
    result = {}
    try:
        bill = payer.query(Bill).filter(Bill.id == bill_id).with_for_update().one()
        bill.amount_received = Decimal("500")
        bill.status = "partial"
        bill.paid_at = datetime(2026, 9, 29, 10, 0)
        # 收款入口写流水时同时写入账分桶（自检第 8 项），这里模拟收款也要带上
        from app.services.income import payment_allocation
        payer.add(PaymentRecord(bill_id=bill_id, amount=Decimal("500"), pay_method="cash", direction="in",
                                paid_at=datetime(2026, 9, 29, 10, 0), operator_id=1,
                                income_allocation=payment_allocation(bill, Decimal("500"))))
        payer.flush()

        def checkout():
            r = client.post(f"/api/v1/leases/{a['id']}/checkout", headers=admin,
                            json={"checkout_date": "2026-09-29", "compensation": "0"})
            result["status"], result["body"] = r.status_code, r.text

        worker = threading.Thread(target=checkout)
        worker.start()
        time.sleep(1.5)  # 结算请求已经发出：修复后它卡在账单行锁上
        payer.commit()
        worker.join(timeout=60)
    finally:
        payer.close()
    assert result.get("status") == 200, result
    bills = [x for x in client.get("/api/v1/bills", headers=admin, params={"lease_id": a["id"], "page_size": 100})
             .json()["data"]["items"]]
    lost = [x for x in bills if x["status"] == "voided" and x["amount_received"] > 0]
    assert not lost, f"收到的钱挂在了作废单上：{lost}"
    _invariants_ok(client, admin)


@needs_frozen_today
def test_checkout_preview_reports_water_amount_and_source(client, admin, base_data):
    room = _room(client, admin, base_data, "P106")
    a = _sign(client, admin, room, _tenant(client, admin, "退租水费"), "2026-09-01", "2027-08-31")

    def preview(**water):
        r = client.post(f"/api/v1/leases/{a['id']}/checkout", headers=admin, params={"dry_run": "true"},
                        json={"checkout_date": "2026-09-15", "compensation": "0", **water})
        assert r.status_code == 200, r.text
        return r.json()["data"]

    assert (preview()["water"], preview()["water_source"]) == (0.0, "none")
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-09", "items": [{"lease_id": a["id"], "amount": "7.50"}]})
    assert r.status_code == 200 and r.json()["data"]["errors"] == [], r.text
    data = preview()
    assert (data["water"], data["water_source"]) == (7.5, "recorded")  # 不另录：沿用抄表页已录的
    data = preview(water_adults=2, water_children=0)
    assert (data["water"], data["water_source"]) == (30.0, "input")


@needs_frozen_today
def test_checkout_with_pending_renewal_warns_successor_still_starts(client, admin, base_data):
    """已续约出待生效的接续合同时退租：照常办理（房间转已预订，test_edge_cases 已覆盖），但预览与结果
    写明接续合同仍会按期生效、出账，提醒租客不再续住就去取消它。以前什么也不说。"""
    room = _room(client, admin, base_data, "Q102")
    a = _sign(client, admin, room, _tenant(client, admin, "有续约"), "2026-09-01", "2026-10-31")
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-10-31"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    assert b["status"] == "pending"
    for params in ({"dry_run": "true"}, {}):
        r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin, params=params,
                        json={"checkout_date": "2026-09-29", "compensation": "0"})
        assert r.status_code == 200, r.text
        note = r.json()["data"]["note"]
        assert b["lease_no"] in note and "仍会按期生效" in note, note
    _invariants_ok(client, admin)


@needs_frozen_today
def test_final_reading_overwriting_this_month_keeps_price_snapshot(client, admin, base_data):
    """9/5 按 1.00 录了本月读数，之后调价到 2.00，9/20 退租写终读覆盖它：整段仍按 1.00 计，
    与「改读数沿用首次录入单价」同一口径。以前按当前价 2.00 重算。"""
    room = _room(client, admin, base_data, "Q103", electric_price="1.00")
    a = _sign(client, admin, room, _tenant(client, admin, "终读单价"), "2026-08-01", "2027-07-31")
    for reading, when, period in (("100", "2026-08-31", "2026-08"), ("150", "2026-09-05", "2026-09")):
        r = client.post(f"{API}/meter-readings", headers=admin, json={
            "room_id": room, "meter_type": "electric", "reading": reading, "reading_date": when, "billing_month": period})
        assert r.status_code == 200, r.text
    r = client.put(f"{API}/rooms/{room}", headers=admin, json={
        "courtyard_id": base_data["courtyard_id"], "room_no": "Q103", "rent_price": "1000", "electric_price": "2.00"})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-20", "compensation": "0", "electric_reading": "160"})
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        final = db.query(MeterReading).filter(MeterReading.room_id == room, MeterReading.billing_month == "2026-09").one()
        assert (final.reading, final.unit_price, final.amount) == (Decimal("160.00"), Decimal("1.00"), Decimal("60.00"))
    finally:
        db.close()
    _invariants_ok(client, admin)


def test_checkout_final_reading_over_amount_limit_is_400(client, admin, base_data):
    """A-12：终读输错一位，以前落库 DataError 1264 → 退租 500。"""
    lease = _sign_p3(client, admin, base_data, initial_electric_reading="0")
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"compensation": "0", "electric_reading": "9999999999"})
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text


def test_concurrent_checkout_creates_one_refund(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"],
                   date(2026, 7, 1), date(2027, 6, 30), deposit="2000")
    _gen_a1(client, admin, "2026-09")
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


def test_checkout_with_readings_not_flagged_as_missing_carrier(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    prev = TODAY.replace(day=1) - timedelta(days=1)
    # 规则变化（ADR-0010）：水表不再新录，只带电表读数
    for mtype, val in (("electric", "100"),):
        r = client.post(f"{API}/meter-readings", headers=admin, json={
            "room_id": base_data["room1"], "meter_type": mtype, "reading": val,
            "reading_date": prev.isoformat(), "billing_month": prev.strftime("%Y-%m")})
        assert r.status_code == 200, r.text
    _gen_a1(client, admin, lease["start_date"][:7])
    _checkout_a1(client, admin, lease["id"], electric_reading="150")
    checks = _invariants_a1(client, admin)
    assert checks["meter_without_bill"]["ok"], checks["meter_without_bill"]["samples"]


def test_checkout_keeps_manual_discount(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen_a1(client, admin, "2026-09")
    sep = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    r = client.put(f"{API}/bills/{sep['id']}", headers=admin, json={"amount_due": "800"})
    assert r.status_code == 200, r.text
    s = _checkout_a1(client, admin, lease["id"], checkout_date="2026-09-15")
    rent = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided"]
    assert [b["amount_due"] for b in rent] == [400.0], rent
    assert s["unpaid_total"] == 400.0


def test_checkout_keeps_manual_discount_on_partially_paid_bill(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen_a1(client, admin, "2026-09")
    sep = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    client.put(f"{API}/bills/{sep['id']}", headers=admin, json={"amount_due": "800"})
    pay_off(client, admin, sep["id"], "100")
    s = _checkout_a1(client, admin, lease["id"], checkout_date="2026-09-15")
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 400.0 and s["unpaid_total"] == 300.0


def test_final_reading_belongs_to_checkout_lease(client, admin, base_data):
    """退租终读写在本合同那段（lease_id=本合同），结算单只收这一段；不带读数时的回退也只取本段。"""
    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease_a1(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    with travel_to(date(2026, 9, 10)):
        _checkout_a1(client, admin, a["id"], checkout_date="2026-09-10", electric_reading="110")
    settle = next(b for b in bills_of(client, admin, a["id"]) if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    assert settle["detail"].get("electric") == 45.0, settle  # (110-100) × 4.5
    final = next(x for x in _readings(client, admin, room) if x["billing_month"] == "2026-09")
    assert final.get("lease_id") == a["id"], final
    assert _invariants_a1(client, admin)["meter_without_bill"]["ok"]


def test_checkout_final_reading_before_existing_next_reading(client, admin, base_data):
    """先录了新租客的读数、再写上一任终读（日期更早）：链上下一条的上次读数/用量/金额随之重算。"""
    from app.core.database import SessionLocal
    from app.models.models import MeterReading
    from app.services.utility_billing import record_final_reading

    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease_a1(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout_a1(client, admin, a["id"], checkout_date="2026-09-10")
    c = _lease_a1(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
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
    a = _lease_a1(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout_a1(client, admin, a["id"], checkout_date="2026-09-10")
    c = _lease_a1(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29",
        "billing_month": "2026-09", "lease_id": c["id"]})
    _gen_a1(client, admin, "2026-09")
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
        # 终读与新租客基数完全一致，无需改动已结清的下一段。
        original_amount = c_reading.amount
        assert record_final_reading(db, db.get(Lease, a["id"]), date(2026, 9, 10), "electric", Decimal("100"), 1) == 0
        db.flush()
        db.refresh(c_reading)
        assert c_reading.previous_reading == Decimal("100") and c_reading.amount == original_amount
    finally:
        db.close()


def test_mid_month_turnover_full_flow(client, admin, base_data):
    """A 9/10 退租终读 → C 9/11 入住、月底录读数 → 出账；再改 A 的终读：两边账单各自正确。"""
    _electric_price_as_old_water(client, admin, base_data)
    room = base_data["room2"]
    a = _lease_a1(client, admin, room, base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    with travel_to(date(2026, 9, 10)):
        _checkout_a1(client, admin, a["id"], checkout_date="2026-09-10", electric_reading="110")
    a_settle = next(b for b in bills_of(client, admin, a["id"]) if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    c = _lease_a1(client, admin, room, _second_tenant(client, admin), date(2026, 9, 11), date(2027, 9, 10), deposit="0")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29",
        "billing_month": "2026-09", "lease_id": c["id"]})
    _gen_a1(client, admin, "2026-09")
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
    assert _invariants_a1(client, admin)["meter_without_bill"]["ok"]


def test_checkout_zero_compensation_creates_no_bill(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    _checkout_a1(client, admin, lease["id"], compensation="0")
    assert _comp_bills(client, admin, lease["id"]) == []


def test_checkout_compensation_not_duplicated_on_repeat_or_concurrent(client, admin, base_data):
    """重复提交被合同状态挡下；并发两次退租只开一张赔偿单、一张退款单。"""
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"],
                   date(2026, 7, 1), date(2027, 6, 30), deposit="2000")
    _gen_a1(client, admin, "2026-09")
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


@pytest.mark.usefixtures("frozen_day_0929")
def test_turnover_month_new_tenant_segment_billed(client, admin, base_data):
    """A 9/10 退租（终读归 A），C 9/11 起租、月底读数归 C：出 9 月账时 C 收自己那段水电；
    A 的结算单不受影响。"""
    room = base_data["room2"]
    # 规则变化（ADR-0010）：水表不再新录，两段读数改用电表；院落电价设成原水价 4.50，数字不变
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text
    a = _lease_a2(client, admin, room, base_data["tenant_id"], date(2026, 8, 1), date(2027, 7, 31))
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "billing_month": "2026-08", "reading_date": "2026-08-31"})
    assert r.status_code == 200, r.text
    _gen_a2(client, admin, "2026-09")
    r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0", "electric_reading": "110"})
    assert r.status_code == 200, r.text
    a_bill = _rent_a2(client, admin, a["id"], "2026-09")[0]
    assert a_bill["detail"]["electric"] == 45.0, a_bill["detail"]  # 10 度 × 4.50

    c = _lease_a2(client, admin, room, _tenant_a2(client, admin, "李四", "13800000002"),
               date(2026, 9, 11), date(2027, 9, 10))
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "130", "billing_month": "2026-09", "reading_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    _gen_a2(client, admin, "2026-09")
    cb = _rent_a2(client, admin, c["id"], "2026-09")
    assert len(cb) == 1
    assert cb[0]["detail"]["electric"] == 90.0, cb[0]["detail"]  # 20 度 × 4.50
    assert cb[0]["amount_due"] == 756.67  # 666.67 + 90
    a_after = next(b for b in bills_of(client, admin, a["id"]) if b["id"] == a_bill["id"])
    assert a_after["amount_due"] == a_bill["amount_due"], "A 的结算单不变"


def test_checkout_final_reading_edit_syncs_settlement(client, admin, base_data_old_water_price):
    room, lid, settle, final = _monthly_checkout(client, admin, base_data_old_water_price)
    assert settle["status"] == "unpaid"
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{settle['id']}", headers=admin).json()["data"]
    # 只动电费行：折算过的租金 333.33 不能被补回整月 1000
    assert after["detail"].get("electric") == 90 and after["amount_due"] == 423.33, after
    assert after["detail"].get("rent") == 333.33

    # 已收 400 后下调到 105（应收 333.33 + 22.5 = 355.83）→ 拒绝；已结清后再改 → 锁定
    pay_off(client, admin, settle["id"], "400")
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "105"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_received", r.text
    pay_off(client, admin, settle["id"], "23.33")
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "125"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_locked", r.text


def test_final_reading_locked_or_refund_guarded(client, admin, base_data_old_water_price):
    """押金够抵欠缴：结算单被押金抵扣结清（锁定），并开出押金退还单。

    结算单若因任何原因仍未结清（这里直接改库模拟），改终读会改欠缴而退款单不变——
    必须拒绝；押金退还单不能作废（决定 B），提示改退还单金额。
    """
    room, lid, settle, final = _monthly_checkout(client, admin, base_data_old_water_price, deposit="5000")
    refund = next(b for b in bills_of(client, admin, lid) if b["type"] == "deposit_refund")
    assert settle["status"] == "paid"
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_locked", r.text

    from sqlalchemy import text
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM payment_record WHERE bill_id = :b"), {"b": settle["id"]})
        db.execute(text("UPDATE bill SET status='unpaid', amount_received=0, paid_at=NULL WHERE id = :b"), {"b": settle["id"]})
        db.commit()
    finally:
        db.close()
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_refund_issued", r.text
    assert "修改押金退还单金额" in r.json()["message"]
    assert client.get(f"{API}/bills/{refund['id']}", headers=admin).json()["data"]["amount_due"] == refund["amount_due"]
    # 押金退还单不能作废（决定 B，G3）：终读保持锁定，多扣走退还单改额
    r = client.post(f"{API}/bills/{refund['id']}/void", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden", r.text
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_refund_issued", r.text


def test_checkout_with_full_lease_remark_not_500(client, admin, base_data):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": date(2026, 8, 1).isoformat(), "end_date": date(2027, 7, 31).isoformat(),
        "rent_price": "1000", "deposit": "1000", "payment_cycle": "monthly", "payment_day": 1,
        "remark": "备" * REMARK_MAX,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    for period in ("2026-08", "2026-09"):
        assert client.post(f"{API}/bills/generate", headers=admin, json={"period": period}).status_code == 200

    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-15", "compensation": "0", "remark": "钥匙已交"})
    assert r.status_code == 200, r.text
    detail = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    remark = detail.get("remark") or detail.get("lease", {}).get("remark")
    assert len(remark) <= REMARK_MAX
    assert "退租结算 2026-09-15" in remark


def test_checkout_date_out_of_business_range_is_422(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    for bad in ("0001-01-01", "9999-12-31"):
        r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                        json={"checkout_date": bad, "compensation": "0"})
        assert r.status_code == 422, (bad, r.text)
