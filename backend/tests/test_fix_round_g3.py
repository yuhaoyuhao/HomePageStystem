"""修复轮 G3：补办退租终读上限（BUG-NEW-01）、退租带入调增、已结清退还单改高撤销扣款、
paid_at 下限、押金台账逐单舍入、/reports/deposit 的 applied_overpaid、出账跳过的自检说明。

缺陷与待确认项见 docs/testing/金额功能测试报告-T2u-第二轮.md（BUG-NEW-01、待确认 2/3/5/6/7/8）
与 -T3u-第二轮.md（Q3）。期望金额一律在注释里独立手算，不从被测接口反推。
业务日期由 TEST_TODAY 冻结在 2026-09-29（9 月 30 天）；base_data 院落电价 1.20。
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from conftest import bills_of, deposit_bill_of, pay_off
from app.core.database import SessionLocal
from app.models.models import MeterReading
from app.services import deposit_settlement

pytestmark = pytest.mark.skipif(
    date.fromisoformat(__import__("os").getenv("TEST_TODAY", "2000-01-01")) != date(2026, 9, 29),
    reason="本文件的算例冻结在 TEST_TODAY=2026-09-29",
)

API = "/api/v1"


def d(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- 工具
def _tenant(client, h, name="李四", phone="13800000002", id_card="110101199002021234") -> int:
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone, "id_card_no": id_card})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _lease(client, h, room, tenant, *, start="2026-09-01", end="2027-08-31", rent="1000", deposit="1000",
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


def _generate(client, h, period) -> dict:
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _one(client, h, lease_id, type_, period=None) -> dict:
    found = [b for b in bills_of(client, h, lease_id)
             if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _reading(client, h, room, value, day, month):
    r = client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": "electric", "reading": value, "reading_date": day, "billing_month": month})
    assert r.status_code == 200, r.text


def _checkout(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


def _lines(bill: dict) -> dict:
    return {line["code"]: d(line["amount"]) for line in bill.get("charge_lines") or []}


def _invariants(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


def _broken(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants(client, h)["checks"] if not c["ok"]}


def _sep_readings(room_id: int, month: str) -> list[tuple]:
    with SessionLocal() as db:
        rows = db.query(MeterReading).filter(MeterReading.room_id == room_id, MeterReading.billing_month == month).all()
        return sorted(
            (str(r.reading_date), r.reading, r.lease_id, r.previous_reading, r.usage_amount, r.amount) for r in rows
        )


# ================================================================ 1. BUG-NEW-01 终读上限
def _meter_case(client, h, base_data):
    """7/31 基准 500（空置期）；8/1 起租（月租 1000、押金 1000 已收）；8/30 抄 620 → 8 月 1000 + 120×1.2 = 1144 收清；
    出 9 月账；9/12 抄 660（本合同、9 月）。"""
    room = base_data["room2"]
    _reading(client, h, room, "500", "2026-07-31", "2026-07")
    lease = _lease(client, h, room, base_data["tenant_id"], start="2026-08-01")
    _reading(client, h, room, "620", "2026-08-30", "2026-08")
    _generate(client, h, "2026-08")
    aug = _one(client, h, lease["id"], "rent", "2026-08")
    assert d(aug["amount_due"]) == d("1144.00")
    pay_off(client, h, aug["id"], "1144.00")
    _generate(client, h, "2026-09")
    _reading(client, h, room, "660", "2026-09-12", "2026-09")
    return lease, room


def test_backdated_final_reading_above_later_own_reading_rejected(client, admin, base_data):
    """补办 9/10 退租、终读 670 > 9/12 已录 660 → 400 checkout_reading_above_next（预览同样），9/12 读数原样。"""
    lease, room = _meter_case(client, admin, base_data)
    before = _sep_readings(room, "2026-09")
    for dry in (True, False):
        r = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "670"}, dry_run=dry)
        assert r.status_code == 400 and r.json()["error"] == "checkout_reading_above_next", r.text
        assert "660" in r.json()["message"] and "2026-09-12" in r.json()["message"]
    assert _sep_readings(room, "2026-09") == before
    assert len(before) == 1 and before[0][:3] == ("2026-09-12", Decimal("660.00"), lease["id"])


def test_backdated_final_reading_keeps_later_reading_as_vacancy(client, admin, base_data):
    """终读 650（620 ≤ 650 ≤ 660）：电费 (650−620)×1.2 = 36.00；结算 1000×10÷30 = 333.33 + 36.00 = 369.33；
    押金 1000 → 应退 630.67。9/12 的 660 不被覆盖：改记空置期，上次读数接到 650 → 用量 10、金额 12.00（不进账单）。"""
    lease, room = _meter_case(client, admin, base_data)
    preview = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "650"}, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert len(_sep_readings(room, "2026-09")) == 1, "预览不留痕"
    r = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10", "electric_reading": "650"})
    assert r.status_code == 200, r.text
    s = r.json()["data"]
    assert (d(s["unpaid_total"]), d(s["refund"])) == (d("369.33"), d("630.67"))
    assert (d(preview.json()["data"]["unpaid_total"]), d(preview.json()["data"]["refund"])) == (d("369.33"), d("630.67"))
    assert _sep_readings(room, "2026-09") == [
        ("2026-09-10", Decimal("650.00"), lease["id"], Decimal("620.00"), Decimal("30.00"), Decimal("36.00")),
        ("2026-09-12", Decimal("660.00"), None, Decimal("650.00"), Decimal("10.00"), Decimal("12.00")),
    ]
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert _lines(sep) == {"rent": d("333.33"), "electric": d("36.00")}
    assert _broken(client, admin) == {}


def test_final_reading_above_next_month_reading_uses_new_code(client, admin, base_data):
    """后一条在下个账期（补办退租解除归属的那条）时一样是上限，错误码同为 checkout_reading_above_next。
    7/31 基准 500；8/1 起租；8/20 抄 600（8 月）；9/12 抄 660（9 月）。补办 8/25 退租：终读 670 > 660 → 400，读数不动；
    终读 650 → 8 月电费 (650−500)×1.2 = 180.00；9/12 那条解除归属，上次读数接到 650 → 用量 10。"""
    room = base_data["room2"]
    _reading(client, admin, room, "500", "2026-07-31", "2026-07")
    lease = _lease(client, admin, room, base_data["tenant_id"], start="2026-08-01")
    _reading(client, admin, room, "600", "2026-08-20", "2026-08")
    _reading(client, admin, room, "660", "2026-09-12", "2026-09")
    before = _sep_readings(room, "2026-09")
    r = _checkout(client, admin, lease["id"], {"checkout_date": "2026-08-25", "electric_reading": "670"})
    assert r.status_code == 400 and r.json()["error"] == "checkout_reading_above_next", r.text
    assert _sep_readings(room, "2026-09") == before and before[0][2] == lease["id"]
    r = _checkout(client, admin, lease["id"], {"checkout_date": "2026-08-25", "electric_reading": "650"})
    assert r.status_code == 200, r.text
    assert _sep_readings(room, "2026-09") == [
        ("2026-09-12", Decimal("660.00"), None, Decimal("650.00"), Decimal("10.00"), Decimal("12.00"))]
    aug = _one(client, admin, lease["id"], "rent", "2026-08")
    assert _lines(aug)["electric"] == d("180.00")
    assert _broken(client, admin) == {}


def test_backdated_final_reading_conflicts_with_existing_vacancy_reading(client, admin, base_data):
    """9/1 空置期读数 100；9/5 起租；9/20 抄 130（归本合同）。补办 9/15 退租、终读 120：9/20 那条要改记空置期，
    但 9 月已有一条空置期读数 → 400 checkout_reading_conflict，两条读数都不动。"""
    room = base_data["room2"]
    _reading(client, admin, room, "100", "2026-09-01", "2026-09")
    lease = _lease(client, admin, room, base_data["tenant_id"], start="2026-09-05")
    _reading(client, admin, room, "130", "2026-09-20", "2026-09")
    before = _sep_readings(room, "2026-09")
    r = _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-15", "electric_reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "checkout_reading_conflict", r.text
    assert _sep_readings(room, "2026-09") == before


# ================================================================ 2. 退租带入调增
def _surcharge_case(client, h, base_data, paid: str | None):
    """9/1 起租，月租 1000、押金 1000 已收；9 月单 1000 改到 1200（surcharge +200）；按 paid 收款；9/15 退租。"""
    lease = _lease(client, h, base_data["room2"], base_data["tenant_id"])
    _generate(client, h, "2026-09")
    sep = _one(client, h, lease["id"], "rent", "2026-09")
    r = client.put(f"{API}/bills/{sep['id']}", headers=h, json={"amount_due": "1200"})
    assert r.status_code == 200 and _lines(r.json()["data"]) == {"rent": d("1000"), "surcharge": d("200")}, r.text
    if paid:
        pay_off(client, h, sep["id"], paid)
    r = _checkout(client, h, lease["id"], {"checkout_date": "2026-09-15"})
    assert r.status_code == 200, r.text
    return lease, r.json()["data"]


# 用户决定：调增是一次性加收，退租时全额保留、不折算，结算应收与收款进度无关（三种收款情形都结 700）
def test_checkout_keeps_full_surcharge_when_unpaid(client, admin, base_data):
    """未收：折算 1000×15÷30 = 500 + 调增全额 200 → 结算 700；押金 1000 → 应退 300。"""
    lease, s = _surcharge_case(client, admin, base_data, None)
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("700.00"), d("0"), d("300.00"))
    sett = _one(client, admin, lease["id"], "rent", "2026-09")
    assert _lines(sett) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken(client, admin) == {}


def test_checkout_keeps_paid_surcharge_out_of_overpaid(client, admin, base_data):
    """已收清 1200：公平应收 500 + 调增全额 200 = 700，多缴 1200 − 700 = 500；应退 1000 + 500 = 1500。"""
    lease, s = _surcharge_case(client, admin, base_data, "1200")
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("0"), d("500.00"), d("1500.00"))
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert (d(sep["amount_due"]), d(sep["amount_received"])) == (d("700.00"), d("1200.00"))
    assert _lines(sep) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken(client, admin) == {}


def test_checkout_partially_paid_surcharge(client, admin, base_data):
    """已收 300：公平应收 500 + 200 = 700（与收款进度无关），欠 400 由押金抵扣；应退 1000 − 400 = 600。"""
    lease, s = _surcharge_case(client, admin, base_data, "300")
    assert (d(s["unpaid_total"]), d(s["overpaid"]), d(s["refund"])) == (d("400.00"), d("0"), d("600.00"))
    sep = _one(client, admin, lease["id"], "rent", "2026-09")
    assert (d(sep["amount_due"]), d(sep["amount_received"]), sep["status"]) == (d("700.00"), d("700.00"), "paid")
    assert _lines(sep) == {"rent": d("500.00"), "surcharge": d("200.00")}
    assert _broken(client, admin) == {}


# ================================================================ 3. 已结清退还单改高撤销扣款
def _refund_case(client, h, base_data):
    """8/1 起租、押金 2000 已收；8 月 1000 已收；不出 9 月账，9/29 退租：结算 1000×29÷30 = 966.67 押金抵扣，应退 1033.33。"""
    lease = _lease(client, h, base_data["room2"], base_data["tenant_id"], start="2026-08-01", deposit="2000")
    _generate(client, h, "2026-08")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-08")["id"], "1000")
    r = _checkout(client, h, lease["id"], {"checkout_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    ref = _one(client, h, lease["id"], "deposit_refund")
    assert d(ref["amount_due"]) == d("1033.33")
    return lease, ref


def test_settled_refund_with_deduction_can_be_raised(client, admin, base_data):
    """退 500；改到 500 → 追加扣款 533.33、退还单结清；改高到 800 → 撤销那张扣款（应退回到 1033.33）、
    按差额重开 233.33；退还单 部分已退 500 / 800。改高仍不得超过结算应退 1033.33；改低到已退以下仍拒。"""
    h = admin
    _, ref = _refund_case(client, h, base_data)
    url = f"{API}/bills/{ref['id']}"
    assert client.post(f"{url}/refund", headers=h, json={"amount": "500"}).status_code == 200
    r = client.put(url, headers=h, json={"amount_due": "500"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid", r.text
    first = r.json()["data"]["deduction_bill"]
    assert d(first["amount"]) == d("533.33")
    led0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]

    r = client.put(url, headers=h, json={"amount_due": "1033.34"})
    assert r.status_code == 400 and r.json()["error"] == "refund_raise_exceeds_settlement", r.text
    r = client.put(url, headers=h, json={"amount_due": "499.99"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable", r.text

    r = client.put(url, headers=h, json={"amount_due": "800"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["undone_bills"] == [first["bill_no"]]
    assert d(data["deduction_bill"]["amount"]) == d("233.33")
    assert (d(data["amount_due"]), d(data["amount_received"]), data["status"]) == (d("800.00"), d("500.00"), "partial")
    led1 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    # 押金抵扣净额 533.33 → 233.33：applied −300、在手 +300、待退押金 +300
    assert d(led1["applied"]) - d(led0["applied"]) == d("-300.00")
    assert d(led1["holding"]) - d(led0["holding"]) == d("300.00")
    assert d(led1["pending_refund"]) - d(led0["pending_refund"]) == d("300.00")
    # 剩下的 300 照常可退
    r = client.post(f"{url}/refund", headers=h, json={"amount": "300"})
    assert r.status_code == 200 and r.json()["data"]["bill"]["status"] == "paid", r.text
    assert _broken(client, h) == {}


def test_settled_refund_without_deduction_still_locked(client, admin, base_data):
    """全额退清（没有追加扣款）的退还单：改高仍是 400 bill_only_unpaid_editable——钱已全退出去。"""
    h = admin
    _, ref = _refund_case(client, h, base_data)
    url = f"{API}/bills/{ref['id']}"
    assert client.post(f"{url}/refund", headers=h, json={}).status_code == 200
    r = client.put(url, headers=h, json={"amount_due": "1033.33"})
    assert r.status_code == 200  # 金额没变 = 没改额
    r = client.put(url, headers=h, json={"amount_due": "1000"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable", r.text


# ================================================================ 4. paid_at 下限
def test_deposit_paid_on_sign_date_before_start_is_allowed(client, admin, base_data):
    """待生效合同：9/20 签约、10/1 起租。签约当天收押金（显式 paid_at 9/20）→ 200；9/19 → 400「签约日」。"""
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-10-01", end="2027-09-30",
                   pay_deposit=False, sign_date="2026-09-20")
    dep = deposit_bill_of(client, admin, lease["id"])
    url = f"{API}/bills/{dep['id']}/pay"
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-09-19T23:59:59"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid" and "签约日 2026-09-20" in r.json()["message"], r.text
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-09-20T09:00:00"})
    assert r.status_code == 200, r.text


def test_payment_floor_is_start_date_when_signed_after_start(client, admin, base_data):
    """签约日晚于起租日（补录的历史合同）：下限取二者较早的起租日。8/1 起租、签约日默认今天 9/29 → 8/1 可以，7/31 不行。"""
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-08-01", pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    url = f"{API}/bills/{dep['id']}/pay"
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-07-31T12:00:00"})
    assert r.status_code == 400 and "起租日 2026-08-01" in r.json()["message"], r.text
    assert client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-08-01"}).status_code == 200


def test_refund_paid_at_not_before_checkout_date(client, admin, base_data):
    """9/1 起租、押金 1000 已收，9/10 退租：结算 333.33 押金抵扣，应退 666.67。退款 paid_at 9/9 → 400（早于退租日）；9/10 → 200。"""
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"])
    assert _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
    ref = _one(client, admin, lease["id"], "deposit_refund")
    url = f"{API}/bills/{ref['id']}/refund"
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-09T23:59:59"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid", r.text
    assert "退租日" in r.json()["message"] and "2026-09-10" in r.json()["message"]
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-10T00:00:00"})
    assert r.status_code == 200, r.text


def test_refund_paid_at_floor_for_cancelled_lease_is_cancel_day(client, admin, base_data):
    """待生效合同（10/1 起租、9/20 签约、押金 9/20 收）9/29 取消：退还单开在 9/29（应缴日）。
    退款 9/28 → 400；9/29 → 200（不受「起租日」10/1 限制）。"""
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-10-01", end="2027-09-30",
                   pay_deposit=False, sign_date="2026-09-20")
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin,
                    json={"amount": "1000", "pay_method": "cash", "paid_at": "2026-09-20T10:00:00"})
    assert r.status_code == 200, r.text
    assert client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin).status_code == 200
    ref = _one(client, admin, lease["id"], "deposit_refund")
    assert ref["due_date"] == "2026-09-29"
    url = f"{API}/bills/{ref['id']}/refund"
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-28T12:00:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid", r.text
    assert client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-29T00:00:00"}).status_code == 200


# ================================================================ 5. 台账逐单舍入
def test_ledger_partial_refund_split_rounds_per_bill(client, admin, base_data):
    """两份 SC-15 形态合同：9/1 起租、押金 1000、9 月 1000 已收，9/10 退租 → 退还单 1666.67（多缴 666.67）。
    各退 100.01：每张多缴部分 666.67×100.01÷1666.67 = 40.00412… → 40.00，两张合计 80.00；
    以前未舍入先求和 80.00824… → 80.01，差 1 分。押金部分每张 100.01 − 40.00 = 60.01，合计 120.02。
    待退 1566.66：多缴 666.67×1566.66÷1666.67 = 626.66588… → 626.67（合计 1253.34），押金 939.99（合计 1879.98）。"""
    h = admin
    second = _tenant(client, h)
    refs = []
    for room, tenant in ((base_data["room1"], base_data["tenant_id"]), (base_data["room2"], second)):
        lease = _lease(client, h, room, tenant)
        _generate(client, h, "2026-09")
        pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
        assert _checkout(client, h, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
        ref = _one(client, h, lease["id"], "deposit_refund")
        assert d(ref["amount_due"]) == d("1666.67") and d(ref["detail"]["overpaid"]) == d("666.67")
        assert client.post(f"{API}/bills/{ref['id']}/refund", headers=h, json={"amount": "100.01"}).status_code == 200
        refs.append(ref)
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["refunded_overpaid"]) == d("80.00")
    assert d(s["refunded"]) == d("120.02")            # 2 × (100.01 − 40.00)
    assert d(s["pending_overpaid"]) == d("1253.34")   # 2 × 626.67
    assert d(s["pending_refund"]) == d("1879.98")     # 2 × (1566.66 − 626.67) = 2 × 939.99
    assert _broken(client, h) == {}


# ================================================================ 6. /reports/deposit 的 applied_overpaid
def test_deposit_report_exposes_applied_overpaid(client, admin, base_data):
    """押金 0；9 月 1000 已收；9/5 手工开「其他」200 未收；9/10 退租：公平 333.33，多缴 666.67；
    押金 0 不够扣，多缴挪 200 抵那张「其他」单（ovp-offset）→ applied_overpaid = 200，applied（押金抵扣）= 0；应退 466.67。"""
    h = admin
    lease = _lease(client, h, base_data["room2"], base_data["tenant_id"], deposit="0")
    _generate(client, h, "2026-09")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
    r = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "200", "due_date": "2026-09-05", "period": "2026-09"})
    assert r.status_code == 200, r.text
    s0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s0["applied_overpaid"]) == d("0")
    res = _checkout(client, h, lease["id"], {"checkout_date": "2026-09-10"}).json()["data"]
    assert (d(res["overpaid"]), d(res["refund"])) == (d("666.67"), d("466.67"))
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["applied_overpaid"]) == d("200.00") and d(s["applied"]) == d("0")
    with SessionLocal() as db:
        assert d(s["applied_overpaid"]) == deposit_settlement.ledger(db)["applied_overpaid"]


# ================================================================ 7. 出账跳过的自检说明
def test_invariant_sample_explains_over_limit_skip(client, admin, base_data):
    """room1：月租 99999999.99，8/31 基准 100、9/20 抄 110 → 电费 10×1.2 = 12.00；9 月应收 100000011.99 超上限 → 出账跳过。
    room2：8/1 起租，8/31 抄表但 8 月没出账 → 同样「没有承载账单」，但不是出账跳过，不带说明。
    自检第 6 项两条都报（ok 仍为 false），只有 room1 那条追加「被出账跳过」的说明。"""
    h = admin
    room1, room2 = base_data["room1"], base_data["room2"]
    _reading(client, h, room1, "100", "2026-08-31", "2026-08")
    big = _lease(client, h, room1, base_data["tenant_id"], rent="99999999.99", deposit="0")
    _reading(client, h, room1, "110", "2026-09-20", "2026-09")
    _reading(client, h, room2, "500", "2026-07-31", "2026-07")
    _lease(client, h, room2, _tenant(client, h), start="2026-08-01", deposit="0")
    _reading(client, h, room2, "520", "2026-08-31", "2026-08")
    result = _generate(client, h, "2026-09")
    assert [s["lease_id"] for s in result["skipped"]] == [big["id"]]
    inv = _invariants(client, h)
    check = next(c for c in inv["checks"] if c["key"] == "meter_without_bill")
    assert inv["ok"] is False and check["ok"] is False and check["violations"] == 2
    hint = "该合同本账期因应收超过单张账单上限被出账跳过，请核对租金与读数"
    by_room = {("房间 101" in s): s for s in check["samples"]}
    assert hint in by_room[True] and "账期 2026-09" in by_room[True], by_room
    assert hint not in by_room[False] and "账期 2026-08" in by_room[False], by_room


# ================================================================ 决定 A：续约链前驱的欠款从押金扣
def _renewal_with_predecessor_arrears(client, h, base_data):
    """A 8/1~8/31、押金 3000 已收；8 月租金 1000 未收；8/20 手工赔偿 200（账期 2026-08）未收；
    续约出 B（9/1~2027-08-31，押金沿用）；出 9 月账（B 1000，未收）。今天 9/29：A 已按续约收口为已退租（退租日 8/31）。"""
    a = _lease(client, h, base_data["room2"], base_data["tenant_id"], start="2026-08-01", end="2026-08-31", deposit="3000")
    _generate(client, h, "2026-08")
    comp = client.post(f"{API}/bills", headers=h, json={
        "lease_id": a["id"], "type": "compensation", "amount_due": "200", "due_date": "2026-08-20", "period": "2026-08"})
    assert comp.status_code == 200, comp.text
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=h, json={"end_date": "2027-08-31"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    _generate(client, h, "2026-09")
    return a, b, comp.json()["data"]


def test_checkout_offsets_predecessor_arrears_from_deposit(client, admin, base_data):
    """B 9/20 退租：本合同 9 月折算 1000×20÷30 = 666.67；前驱 A 的 8 月租金 1000 + 赔偿 200 一并从押金扣：
    欠缴 1866.67，押金 3000（沿链继承）→ 应退 1133.33。A 的两张单出现在 offset_bills，赔偿单在 manual_offset_bills；
    预览与正式一致；A 的单被押金抵扣结清；押金按「动用它的合同」记消耗，B 的押金实收不被重复扣（仍是 3000）；自检全绿。"""
    h = admin
    a, b, comp = _renewal_with_predecessor_arrears(client, h, base_data)
    a_rent = _one(client, h, a["id"], "rent", "2026-08")
    body = {"checkout_date": "2026-09-20"}
    preview = _checkout(client, h, b["id"], body, dry_run=True).json()["data"]
    res = _checkout(client, h, b["id"], body).json()["data"]
    for s in (preview, res):
        assert (d(s["deposit"]), d(s["unpaid_total"]), d(s["refund"])) == (d("3000"), d("1866.67"), d("1133.33")), s
        offsets = {row["bill_no"]: d(row["amount"]) for row in s["offset_bills"] if row["bill_no"]}
        assert offsets.get(a_rent["bill_no"]) == d("1000.00") and offsets.get(comp["bill_no"]) == d("200.00"), s["offset_bills"]
        assert [row["bill_no"] for row in s["manual_offset_bills"]] == [comp["bill_no"]]
        assert comp["bill_no"] in s["note"]
    for bill_id in (a_rent["id"], comp["id"]):
        got = client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]
        assert got["status"] == "paid" and [p["pay_method"] for p in got["payments"]] == ["deposit"], got
    ref = _one(client, h, b["id"], "deposit_refund")
    assert d(ref["amount_due"]) == d("1133.33")
    detail = client.get(f"{API}/leases/{b['id']}", headers=h).json()["data"]
    assert d(detail["deposit_total_paid"]) == d("3000.00"), detail
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["applied"]) == d("1866.67") and d(s["holding"]) == d("1133.33")
    assert _broken(client, h) == {}


def test_invariant_reports_predecessor_arrears_left_after_refund(client, admin, base_data):
    """自检第 7 项同步：接续合同开了退款单，前驱在那之前的欠缴仍未核销 → 报出（这里退租后直接改库模拟漏核销）。"""
    from sqlalchemy import text
    h = admin
    a, b, comp = _renewal_with_predecessor_arrears(client, h, base_data)
    assert _checkout(client, h, b["id"], {"checkout_date": "2026-09-20"}).status_code == 200
    with SessionLocal() as db:
        db.execute(text("DELETE FROM payment_record WHERE bill_id = :b"), {"b": comp["id"]})
        db.execute(text("UPDATE bill SET status='unpaid', amount_received=0, paid_at=NULL WHERE id = :b"), {"b": comp["id"]})
        db.commit()
    samples = _broken(client, h).get("terminated_unpaid") or []
    assert any("续约前驱" in x and comp["bill_no"] in x for x in samples), samples


# ================================================================ 决定 B：退还单可改 0、不能作废
def test_refund_bill_lowered_to_zero_and_never_voided(client, admin, base_data):
    """应退 1033.33（全是押金）改到 0 → 追加扣款 1033.33 押金抵扣、退还单结清（应退 0）；作废 → 400；
    普通账单改到 0 仍 400 amount_invalid。"""
    h = admin
    lease, ref = _refund_case(client, h, base_data)
    url = f"{API}/bills/{ref['id']}"
    r = client.post(f"{url}/void", headers=h)
    assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden", r.text
    assert "改到 0 即全部扣下" in r.json()["message"]
    r = client.put(url, headers=h, json={"amount_due": "0"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert (d(data["amount_due"]), data["status"], d(data["deduction_bill"]["amount"])) == (d("0"), "paid", d("1033.33"))
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["holding"]) == d("0") and d(s["pending_refund"]) == d("0")
    assert client.post(f"{url}/void", headers=h).json()["error"] == "refund_bill_void_forbidden"
    rent = _one(client, h, lease["id"], "rent", "2026-08")
    r = client.put(f"{API}/bills/{rent['id']}", headers=h, json={"amount_due": "0"})
    assert r.status_code == 400 and r.json()["error"] in ("amount_invalid", "bill_only_unpaid_editable"), r.text
    assert _broken(client, h) == {}


# ================================================================ 决定 C：扣下的多缴记改单当天「其他」
def _income(client, h, month):
    rows = client.get(f"{API}/reports/income", headers=h, params={"months": 12}).json()["data"]["rows"]
    return {k: d(v) for k, v in next(r for r in rows if r["month"] == month).items() if k != "month"}


def test_d4_overpaid_deduction_is_other_income_on_change_day(client, admin, base_data):
    """押金 0，9 月 1000 已收，9/10 退租 → 退还单 666.67（全是多缴）。改到 566.67：扣下 100 记 9 月「其他」+100，
    退租账期的多缴冲回仍 666.67（overpaid_returned 不变）；退还单 overpaid 566.67、overpaid_settled 666.67；
    台账 applied 不变、applied_overpaid +100、待退多缴 −100。改回 666.67 撤销：「其他」回到原值。"""
    h = admin
    lease = _lease(client, h, base_data["room2"], base_data["tenant_id"], deposit="0")
    _generate(client, h, "2026-09")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
    assert _checkout(client, h, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
    ref = _one(client, h, lease["id"], "deposit_refund")
    i0 = _income(client, h, "2026-09")
    s0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    r = client.put(f"{API}/bills/{ref['id']}", headers=h, json={"amount_due": "566.67"})
    assert r.status_code == 200, r.text
    detail = r.json()["data"]["detail"]
    assert (d(detail["overpaid"]), d(detail["overpaid_settled"])) == (d("566.67"), d("666.67"))
    ded = client.get(f"{API}/bills/{r.json()['data']['deduction_bill']['bill_id']}", headers=h).json()["data"]
    assert [p["pay_method"] for p in ded["payments"]] == ["deposit"]
    i1 = _income(client, h, "2026-09")
    assert i1["other_received"] - i0["other_received"] == d("100")
    assert i1["received"] - i0["received"] == d("100")
    assert i1["rent_received"] == i0["rent_received"] and i1["overpaid_returned"] == i0["overpaid_returned"]
    s1 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s1["applied"]) == d(s0["applied"]) and d(s1["applied_overpaid"]) - d(s0["applied_overpaid"]) == d("100")
    assert d(s1["pending_overpaid"]) - d(s0["pending_overpaid"]) == d("-100")
    assert _broken(client, h) == {}
    r = client.put(f"{API}/bills/{ref['id']}", headers=h, json={"amount_due": "666.67"})
    assert r.status_code == 200, r.text
    i2 = _income(client, h, "2026-09")
    assert i2["other_received"] == i0["other_received"] and i2["received"] == i0["received"]
    assert _broken(client, h) == {}
