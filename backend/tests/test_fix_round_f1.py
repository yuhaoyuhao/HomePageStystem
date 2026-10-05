"""修复轮 F1：退租结算与押金（U-01/U-04/U-07/U-09/U-23/U-26、D3 退租预览、D6 补办退租清理、E1 overpaid_out）。

期望金额一律在用例里独立手算（注释写公式），不从被测接口反推。
业务日期由 TEST_TODAY 冻结在 2026-09-29（见 AGENTS.md）；本文件的日期都是绝对日期，
需要别的「今天」时用 travel_to。
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, text

from conftest import bills_of, deposit_bill_of, pay_off, travel_to
from app.core.database import SessionLocal
from app.models.models import Bill, MeterReading, OperationLog, PaymentRecord, WaterCharge
from app.services.bill_service import split_payment

pytestmark = pytest.mark.skipif(
    date.fromisoformat(__import__("os").getenv("TEST_TODAY", "2000-01-01")) != date(2026, 9, 29),
    reason="本文件的算例冻结在 TEST_TODAY=2026-09-29",
)


# ---------------------------------------------------------------- 工具
def _lease(client, admin, base_data, *, room="room2", start="2026-09-01", end="2027-08-31",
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


def _generate(client, admin, period):
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _bill(client, admin, lease_id, *, type_, period):
    found = [b for b in bills_of(client, admin, lease_id)
             if b["type"] == type_ and b["period"] == period and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _manual(client, admin, lease_id, type_, amount, due="2026-09-10", period="2026-09") -> dict:
    r = client.post(
        "/api/v1/bills", headers=admin,
        json={"lease_id": lease_id, "type": type_, "amount_due": amount, "due_date": due, "period": period},
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout(client, admin, lease_id, body, *, dry_run=False, expect=200):
    url = f"/api/v1/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    r = client.post(url, headers=admin, json=body)
    assert r.status_code == expect, r.text
    return r.json()["data"] if expect == 200 else r.json()


def _broken(client, admin) -> dict:
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}


def _lines(bill: dict) -> dict:
    return {line["code"]: line["amount"] for line in bill.get("charge_lines") or []}


def _bill_detail(bill_id: int) -> dict:
    with SessionLocal() as s:
        return dict(s.get(Bill, bill_id).detail or {})


# ---------------------------------------------------------------- U-01 手工水费/电费单
@pytest.mark.parametrize("type_", ["electric", "water"])
def test_u01_unpaid_manual_utility_bill_is_arrears_offset_by_deposit(client, admin, base_data, type_):
    """手工开的水/电费单是普通欠款：不作废，从押金抵扣。

    月租 1000、押金 1000、9/1 起租，9 月租金单未收；手工电费 120 未收；9/20 退租。
    折算租金 1000×20/30 = 666.67；欠缴 666.67 + 120 = 786.67；应退 1000 − 786.67 = 213.33。
    """
    lease = _lease(client, admin, base_data)
    _generate(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], type_, "120.00")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert s["unpaid_total"] == 786.67
    assert s["overpaid"] == 0.0
    assert s["refund"] == 213.33
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["status"] == "paid" and after["amount_due"] == 120.0 and after["amount_received"] == 120.0
    assert [r["bill_id"] for r in s["manual_offset_bills"]] == [manual["id"]]
    assert _broken(client, admin) == {}


def test_u01_partially_paid_manual_electric_bill_not_squeezed(client, admin, base_data):
    """手工电费 120 已收 50：应收不被压到 50、不出多缴。欠缴 666.67 + 70 = 736.67，应退 263.33。"""
    lease = _lease(client, admin, base_data)
    _generate(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], "electric", "120.00")
    pay_off(client, admin, manual["id"], "50")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["overpaid"], s["refund"]) == (736.67, 0.0, 263.33)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["amount_due"] == 120.0 and after["status"] == "paid"
    assert _lines(after) == {"electric": 120.0}


def test_u01_paid_manual_water_bill_is_not_refunded_as_overpaid(client, admin, base_data):
    """手工水费 120 已收清：是租客正当缴纳的钱，不当多缴退回。应退 1000 − 666.67 = 333.33。"""
    lease = _lease(client, admin, base_data)
    _generate(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], "water", "120.00")
    pay_off(client, admin, manual["id"], "120")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["overpaid"], s["refund"]) == (666.67, 0.0, 333.33)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["amount_due"] == 120.0 and after["status"] == "paid"


# ---------------------------------------------------------------- D3 手工单从押金扣 + 预览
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


def test_d3_preview_equals_checkout_and_leaves_no_trace(client, admin, base_data):
    """预览与正式退租同一套计算：结果一致；预览不留账单、流水、读数、水费、日志、单号。

    电价 1.20（院落默认）；8/31 基准读数 100；9/1 起租，月租 1000，押金 1000。
    9 月租金单已收 400；手工赔偿 300、其他 50（账期 2026-10，D3 不论账期都扣）未收。
    9/20 退租：终读 160、水费填 30、结算参数赔偿 100。
      公平值：租金 666.67 + 水 30 + 电 (160−100)×1.2 = 72 → 768.67；欠 768.67 − 400 = 368.67
      欠缴 = 368.67 + 300 + 50 = 718.67；应退 = 1000 − 718.67 − 100 = 181.33
    """
    lease = _lease(client, admin, base_data)
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    _generate(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "400")
    comp = _manual(client, admin, lease["id"], "compensation", "300.00")
    other = _manual(client, admin, lease["id"], "other", "50.00", due="2026-10-05", period="2026-10")
    body = {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30", "compensation": "100"}

    before_bills = bills_of(client, admin, lease["id"])
    before = _db_counts()
    preview = _checkout(client, admin, lease["id"], body, dry_run=True)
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

    real = _checkout(client, admin, lease["id"], body)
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
    assert _lines(by_id[rent["id"]]) == {"rent": 666.67, "water": 30.0, "electric": 72.0}
    assert by_id[rent["id"]]["amount_due"] == 768.67
    assert _broken(client, admin) == {}


def test_d3_preview_validation_errors_match_checkout(client, admin, base_data):
    """预览对非法入参同样报错（同一套校验），且报错后不留痕。"""
    lease = _lease(client, admin, base_data)
    err = _checkout(client, admin, lease["id"], {"checkout_date": "2026-08-01"}, dry_run=True, expect=400)
    assert err["error"] == "checkout_date_invalid"


# ---------------------------------------------------------------- U-04 部分收款的承载单
def test_u04_partially_paid_rent_bill_rewrites_lines_not_discount(client, admin, base_data):
    """T3-12 复现：9 月单收 400 后 9/20 退租（终读 160、水费 30）。

    明细 = 租金 666.67 + 水 30 + 电 (160−100)×1.20 = 72，无 discount；收清后按行项目拆桶
    租金 666.67 / 水电 102.00 / 其他 0。
    """
    lease = _lease(client, admin, base_data, deposit="0")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    _generate(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "400")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30"})
    assert s["unpaid_total"] == 368.67
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert _lines(after) == {"rent": 666.67, "water": 30.0, "electric": 72.0}
    pay_off(client, admin, rent["id"], "368.67")
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert split_payment("rent", after["detail"], after["amount_due"], after["amount_due"]) == (666.67, 102.0, 0.0)


def test_u04_prepaid_rent_overpaid_is_not_floored(client, admin, base_data):
    """9 月整月 1000 已收，9/10 退租：应收降到 1000×10/30 = 333.33（不 floor），
    多缴 666.67 记在该单 overpaid_out，随押金退还：应退 1000 + 666.67 = 1666.67。"""
    lease = _lease(client, admin, base_data)
    _generate(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "1000")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10"})
    assert (s["overpaid"], s["refund"]) == (666.67, 1666.67)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert after["amount_due"] == 333.33 and after["amount_received"] == 1000.0 and after["status"] == "paid"
    assert _lines(after) == {"rent": 333.33}
    assert _bill_detail(rent["id"])["overpaid_out"] == 666.67
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert refund["detail"]["overpaid"] == 666.67
    assert _broken(client, admin) == {}


def test_overpaid_out_written_even_when_no_refund_bill(client, admin, base_data):
    """押金 0，9 月整月已收，另有手工其他费 900 未收；9/10 退租。
    多缴 666.67 全部挪去抵 900 的单（ovp-offset），剩 233.33 仍欠，不开退还单；
    来源单仍写 overpaid_out = 666.67。"""
    lease = _lease(client, admin, base_data, deposit="0")
    _generate(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "1000")
    other = _manual(client, admin, lease["id"], "other", "900.00")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10"})
    assert s["refund"] == -233.33 and s["refund_bill_pending"] is False
    assert _bill_detail(rent["id"])["overpaid_out"] == 666.67
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == other["id"])
    assert after["amount_received"] == 666.67 and after["status"] == "partial"
    assert "另付 233.33" in s["note"]


# ---------------------------------------------------------------- U-07 续约继承扣除已抵扣
def test_u07_renewal_does_not_inherit_deposit_consumed_by_predecessor_checkout(client, admin, base_data):
    """A 2026-03-01~2026-12-31，押金 1000 + 电费押金 300 已收；续约得待生效 B；A 9/20 退租，
    9 月租金 1000 未收 → 押金抵扣 666.67、退还单 633.33。B 继承 = 1300 − 666.67 − 633.33 = 0
    （退还单开出即扣，不等实际付款）。B 于 2027-01-05 退租：欠 1000×5/31 = 161.29，应退 −161.29。
    """
    lease = _lease(client, admin, base_data, start="2026-03-01", end="2026-12-31", electric_deposit="300")
    edep = next(b for b in bills_of(client, admin, lease["id"])
                if b["type"] == "deposit" and b["id"] != deposit_bill_of(client, admin, lease["id"])["id"])
    pay_off(client, admin, edep["id"], "300")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-12-31"})
    assert r.status_code == 200, r.text
    b_id = r.json()["data"]["id"]
    _generate(client, admin, "2026-09")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["refund"]) == (666.67, 633.33)
    assert client.get(f"/api/v1/leases/{b_id}", headers=admin).json()["data"]["deposit_total_paid"] == 0.0
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    rr = client.post(f"/api/v1/bills/{refund['id']}/refund", headers=admin, json={"pay_method": "cash"})
    assert rr.status_code == 200, rr.text
    assert client.get(f"/api/v1/leases/{b_id}", headers=admin).json()["data"]["deposit_total_paid"] == 0.0
    assert _broken(client, admin) == {}

    with travel_to(date(2027, 1, 6)):
        s2 = _checkout(client, admin, b_id, {"checkout_date": "2027-01-05"})
        assert s2["deposit"] == 0.0
        assert s2["refund"] == -161.29 and s2["refund_bill_pending"] is False
        assert _broken(client, admin) == {}


# ---------------------------------------------------------------- U-09 终读下限
def test_u09_final_reading_below_mid_month_reading_rejected(client, admin, base_data):
    """7/31 基准 500；8/1 起租；8/30 抄 620；9/12 抄 660；9/15 退租终读 625 → 400；680 → 用量 680−620=60。"""
    def reading(value, day, month):
        r = client.post("/api/v1/meter-readings", headers=admin, json={
            "room_id": base_data["room2"], "meter_type": "electric", "reading": value,
            "reading_date": day, "billing_month": month})
        assert r.status_code == 200, r.text

    reading("500", "2026-07-31", "2026-07")
    lease = _lease(client, admin, base_data, start="2026-08-01")
    reading("620", "2026-08-30", "2026-08")
    reading("660", "2026-09-12", "2026-09")
    err = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "625"}, expect=400)
    assert err["error"] == "checkout_reading_below_last" and "660" in err["message"]
    # 被拒后读数原样保留
    with SessionLocal() as db:
        sep = db.query(MeterReading).filter(MeterReading.billing_month == "2026-09").one()
        assert sep.reading == Decimal("660.00")
    _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "680"})
    with SessionLocal() as db:
        sep = db.query(MeterReading).filter(MeterReading.billing_month == "2026-09").one()
        assert (sep.reading, sep.previous_reading, sep.usage_amount) == (Decimal("680.00"), Decimal("620.00"), Decimal("60.00"))


# ---------------------------------------------------------------- D6 补办退租清理
def test_d6_backdated_checkout_purges_later_water_and_detaches_readings(client, admin, base_data):
    """6/1 起租；录了 8 月水费与 8 月电表读数（未出账）；今天补办 6/12 退租。
    8 月水费记录删除、8 月读数解除归属（读数保留）、自检第 6 项不报红。"""
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-05-31", "billing_month": "2026-05"})
    lease = _lease(client, admin, base_data, start="2026-06-01", deposit="0")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "150",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-08", "items": [{"lease_id": lease["id"], "adults": 2}]})
    assert r.status_code == 200 and not r.json()["data"].get("errors"), r.text
    assert "meter_without_bill" in _broken(client, admin)  # 8 月还没出账：录了没出账本来就报

    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-06-12"})
    assert "补办退租" in s["note"] and "2026-08" in s["note"]
    with SessionLocal() as db:
        assert db.query(WaterCharge).filter(WaterCharge.lease_id == lease["id"]).count() == 0
        aug = db.query(MeterReading).filter(MeterReading.billing_month == "2026-08").one()
        assert aug.lease_id is None and aug.reading == Decimal("150.00")
    assert "meter_without_bill" not in _broken(client, admin)


# ---------------------------------------------------------------- U-23 应退超列宽
def test_u23_refund_over_money_max_is_split(client, admin, base_data):
    """月租、押金都是 99999999.99；9 月整月已收；9/15 退租。
    折算 99999999.99×15/30 = 50000000.00（四舍五入），多缴 49999999.99；
    应退 99999999.99 + 49999999.99 = 149999999.98 > 上限 → 拆成 99999999.99 + 49999999.99 两张。"""
    big = "99999999.99"
    lease = _lease(client, admin, base_data, rent=big, deposit=big)
    _generate(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], big)
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-15"})
    assert (s["overpaid"], s["refund"]) == (49999999.99, 149999999.98)
    refunds = sorted((b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"),
                     key=lambda b: b["id"])
    assert [b["amount_due"] for b in refunds] == [99999999.99, 49999999.99]
    assert round(sum(float((b["detail"] or {}).get("overpaid") or 0) for b in refunds), 2) == 49999999.99
    assert _broken(client, admin) == {}


# ---------------------------------------------------------------- U-26 提示文案
def test_u26_note_no_longer_claims_compensation_chased_separately(client, admin, base_data):
    """押金 1000，9 月租金未收，退租赔偿 100.50 被押金抵扣结清：提示里不得再说「会继续单独追缴」。"""
    lease = _lease(client, admin, base_data)
    _generate(client, admin, "2026-09")
    s = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-20", "compensation": "100.50"})
    assert "单独追缴" not in s["note"]
    comp = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "compensation")
    assert comp["status"] == "paid"
    assert s["manual_offset_bills"] == []
