"""到账月 / 账期两种收入口径与收款分桶（所有者 `services/income`，ADR-0005）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from conftest import bills_of, deposit_bill_of, pay_off, TODAY
from tests.lease_helpers import needs_frozen_today

from app.api.v1.dashboard import recovery_rate
from app.core.database import SessionLocal
from app.domain.charges import Charges
from app.models.models import Bill
from app.services import income
from app.services.income import income_payments, split_payment

API = "/api/v1"
SC38 = {"rent": 666.67, "water": 15, "electric": 60}  # 应收 741.67


def pay(client, h, bill_id, amount, **kw):
    body = {"amount": str(amount), "pay_method": "cash", **kw}
    return client.post(f"{API}/bills/{bill_id}/pay", headers=h, json=body)


def rent_bill(client, h, lease_id, period):
    for b in bills_of(client, h, lease_id):
        if b["type"] == "rent" and b["period"] == period and b["status"] != "voided":
            return b
    raise AssertionError(f"没有 {period} 的租金单")


def income_row(client, h, month):
    rows = client.get(f"{API}/reports/income", headers=h).json()["data"]["rows"]
    return next(r for r in rows if r["month"] == month)


def d_f2(x) -> Decimal:
    return Decimal(str(x))


def lines(b):
    return {line["code"]: Decimal(str(line["amount"])) for line in b["charge_lines"]}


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


def invariants_ok(client, h):
    data = client.get(f"{API}/system/invariants", headers=h).json()["data"]
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"], bad


def _period_numbers(client, h, period):
    st = client.get(f"{API}/dashboard/stats", headers=h, params={"period": period}).json()["data"]
    s = client.get(f"{API}/bills", headers=h, params={"period": period}).json()["data"]["summary"]
    row = income_row(client, h, period)
    return st, s, row


def _overpaid_source_bill(client, admin, base_data):
    """9 月单 1000 分两笔收清（9/2 收 400、9/29 收 600），9/20 带终读 160、水费 30 退租：
    单据改写为 租金 1000×20÷30 = 666.67 + 水 30 + 电 (160−100)×1.20 = 72 → 应收 768.67；
    已收 1000，多缴 231.33（随押金退还单退回，退租账期 9 月从租金桶冲回）。"""
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"], "start_date": "2026-09-01",
        "end_date": "2027-08-31", "rent_price": "1000", "deposit": "1000", "electric_deposit": "0", "payment_day": 1})
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert client.post(f"{API}/bills/generate", headers=admin, json={"period": "2026-09"}).status_code == 200
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    r = client.post(f"{API}/bills/{bill['id']}/pay", headers=admin,
                    json={"amount": "400", "pay_method": "cash", "paid_at": "2026-09-02T10:00:00"})
    assert r.status_code == 200, r.text
    pay_off(client, admin, bill["id"], "600")
    s = _checkout_g1(client, admin, lease["id"],
                  {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30"})
    assert s["overpaid"] == 231.33
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == bill["id"])
    assert (after["amount_due"], after["amount_received"]) == (768.67, 1000.0)
    return bill["id"]


def _checkout_g1(client, admin, lease_id, body):
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _broken(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants(client, h)["checks"] if not c["ok"]}


def _invariants(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


def _income(client, h, month):
    rows = client.get(f"{API}/reports/income", headers=h, params={"months": 12}).json()["data"]["rows"]
    return {k: d_g3(v) for k, v in next(r for r in rows if r["month"] == month).items() if k != "month"}


def d_g3(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _generate(client, h, period) -> dict:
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


def _one(client, h, lease_id, type_, period=None) -> dict:
    found = [b for b in bills_of(client, h, lease_id)
             if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _gen(client, admin, period):
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _checkout_a1(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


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


def _refund_all(client, admin, lease_id):
    refund = next(b for b in bills_of(client, admin, lease_id) if b["type"] == "deposit_refund")
    r = client.post(f"{API}/bills/{refund['id']}/refund", headers=admin,
                    json={"amount": str(refund["amount_due"]), "pay_method": "cash"})
    assert r.status_code == 200, r.text
    return refund


@needs_frozen_today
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
    assert d_f2(after["rent_received"]) - d_f2(before["rent_received"]) == Decimal("1200.00")
    assert d_f2(after["other_received"]) - d_f2(before["other_received"]) == Decimal("0")
    invariants_ok(client, h)


@needs_frozen_today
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
    assert d_f2(after["utility_received"]) - d_f2(before["utility_received"]) == Decimal("80.00")
    assert d_f2(after["other_received"]) - d_f2(before["other_received"]) == Decimal("0")


@needs_frozen_today
def test_split_payment_surcharge_follows_bill_type():
    # 租金单：租金 1000 + 调增 200，收 1200 → 全进租金
    assert income.split_payment("rent", {"rent": 1000, "surcharge": 200}, 1200, 1200) == (1200.0, 0.0, 0.0)
    # 综合单：租金 1000 + 水 100 + 调增 100，收一半 600 → 租金 (1000+100)/1200*600=550，水电 50
    assert income.split_payment("rent", {"rent": 1000, "water": 100, "surcharge": 100}, 1200, 600) == (550.0, 50.0, 0.0)
    # 赔偿单调增 → 其他
    assert income.split_payment("compensation", {"compensation": 100, "surcharge": 50}, 150, 150) == (0.0, 0.0, 150.0)
    # 历史数据的正 discount 按调增处理：电费单 electric 30 + discount +43.33
    rent, utility, other = income.split_payment("electric", {"electric": 30, "discount": 43.33}, 73.33, 73.33)
    assert (rent, utility, other) == (0.0, 73.33, 0.0)  # 电费 30 + 调增 43.33 都跟着电费单进水电桶


@needs_frozen_today
def test_later_bill_adjustment_does_not_reallocate_existing_income(client, admin, base_data):
    lease_id = sign(client, admin, base_data["room1"], base_data["tenant_id"], rent="100")
    generate(client, admin, "2026-09")
    bill = rent_bill(client, admin, lease_id, "2026-09")
    with SessionLocal() as db:
        stored = db.get(Bill, bill["id"])
        Charges({"rent": 100, "water": 100}).apply_to(stored)
        db.commit()

    result = pay(client, admin, bill["id"], "100", paid_at="2026-09-02T10:00:00")
    assert result.status_code == 200, result.text
    before = income_row(client, admin, "2026-09")
    assert (before["rent_received"], before["utility_received"]) == (50.0, 50.0)

    result = client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "300"})
    assert result.status_code == 200, result.text
    after = income_row(client, admin, "2026-09")
    assert (after["rent_received"], after["utility_received"]) == (50.0, 50.0)
    assert after["received"] == before["received"]


@needs_frozen_today
def test_cutover_legacy_allocation_ignores_new_backdated_receipts(client, admin, base_data):
    from sqlalchemy import null
    from app.models.models import PaymentRecord

    lease_id = sign(client, admin, base_data["room1"], base_data["tenant_id"], rent="100")
    generate(client, admin, "2026-09")
    bill = rent_bill(client, admin, lease_id, "2026-09")
    with SessionLocal() as db:
        Charges({"rent": 100, "water": 100}).apply_to(db.get(Bill, bill["id"]))
        db.commit()
    receipt = pay(client, admin, bill["id"], "100", paid_at="2026-09-02T10:00:00")
    assert receipt.status_code == 200, receipt.text
    legacy_id = receipt.json()["data"]["payment"]["id"]
    with SessionLocal() as db:
        row = db.get(Bill, bill["id"])
        row.income_basis = {"due": "200", "detail": row.detail, "last_payment_id": legacy_id}
        db.query(PaymentRecord).filter(PaymentRecord.id == legacy_id).update({"income_allocation": null()})
        db.commit()
    adjusted = client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "300"})
    assert adjusted.status_code == 200, adjusted.text
    backdated = pay(client, admin, bill["id"], "200", paid_at="2026-09-01T10:00:00")
    assert backdated.status_code == 200, backdated.text
    with SessionLocal() as db:
        assert income_payments(db, date(2026, 9, 2), date(2026, 9, 2)) == [
            (datetime(2026, 9, 2, 10, 0), 50.0, 50.0, 0.0),
        ]


@needs_frozen_today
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


@needs_frozen_today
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


@needs_frozen_today
def test_recovery_rate_rounds_down():
    """回收率向下取，传输精度六位小数（U-29）。

    「向下取」这条语义不变：99.995% 不会进位成 100%。量化位数从两位提到六位，
    是为了让很小的正数（如 0.0032%）不被抹成 0——显示层（前端 rateText）拿到
    真值后自己决定写 0.00% 还是 <0.01%。
    """
    assert recovery_rate(Decimal("100021129.16"), Decimal("100039906.40")) == 99.98123
    assert recovery_rate(Decimal("99999999.98"), Decimal("99999999.99")) == 99.999999
    assert recovery_rate(Decimal("1000"), Decimal("1000")) == 100.0
    assert recovery_rate(Decimal("1"), Decimal("3")) == 33.333333
    assert recovery_rate(Decimal("2"), Decimal("3")) == 66.666666
    assert recovery_rate(Decimal("0"), Decimal("0")) is None


@needs_frozen_today
def test_recovery_rate_keeps_tiny_positive():
    """很小的正数不能被抹成 0：「已收 3,244 / 应收 1 亿」是 0.0032%，不是 0%。

    量化到两位时它是 0.0，前端分不出「真的是零」和「小到看不见」——
    工作台会写 0.00%，读起来像一分钱没收到。
    """
    assert recovery_rate(Decimal("3244.30"), Decimal("100032898.85")) == 0.003243
    # 现实场景的极小值：应收 10 万、实收 1 元 = 0.001%，同样要留住
    assert recovery_rate(Decimal("1"), Decimal("100000")) == 0.001
    # 真的是零仍然是零（前端据此写 0.00% 而不是 <0.01%）
    assert recovery_rate(Decimal("0"), Decimal("1000")) == 0.0


@needs_frozen_today
def test_dashboard_recovery_rate_below_100(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], rent="9999.99")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    pay(client, h, b["id"], "9999.98")
    kpi = client.get(f"{API}/dashboard/stats", headers=h, params={"period": "2026-09"}).json()["data"]["kpi"]
    # 9999.98 / 9999.99 = 99.999899…% → 六位小数向下取 99.999899（显示层再截成 99.99%）
    assert kpi["recovery_rate"] == 99.999899
    assert kpi["recovery_rate"] < 100


@needs_frozen_today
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
    assert d_f2(r.json()["data"]["overpaid"]) == Decimal("666.67")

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


@needs_frozen_today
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
    assert d_f2(aug["period_received"]) + d_f2(sep["period_received"]) == Decimal("1300.00")
    s_aug = client.get(f"{API}/bills", headers=h, params={"period": "2026-08"}).json()["data"]["summary"]
    assert s_aug["income_received"] == 633.33 and s_aug["income_remaining"] == 366.67
    invariants_ok(client, h)


@needs_frozen_today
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


def test_d04_single_overpaid_payment_excess_goes_to_rent():
    """SC-38：应收 741.67、一笔收 1015。应收以内 741.67 按行项目：租金 666.67 / 水电 75；
    多缴 1015 − 741.67 = 273.33 整笔进租金桶 → (940.00, 75.00, 0)。报表再从租金桶冲回 273.33。"""
    assert split_payment("rent", SC38, "741.67", "1015") == (940.0, 75.0, 0.0)
    assert split_payment("rent", SC38, "741.67", "1015", received_before=0) == (940.0, 75.0, 0.0)


def test_d04_multiple_payments_crossing_due():
    """先收 500（全在应收内）、再收 515（241.67 在应收内、273.33 超出）。
    第 1 笔：租金 666.67×500/741.67 = 449.44，水电 75×500/741.67 = 50.56
    第 2 笔：应收内 241.67 → 租金 217.23、水电 24.44；超出 273.33 进租金 → 490.56
    合计：租金 940.00、水电 75.00，与一次收清相同。"""
    first = split_payment("rent", SC38, "741.67", "500", received_before=0)
    second = split_payment("rent", SC38, "741.67", "515", received_before="500")
    assert first == (449.44, 50.56, 0.0)
    assert second == (490.56, 24.44, 0.0)
    assert round(first[0] + second[0], 2) == 940.0 and round(first[1] + second[1], 2) == 75.0


def test_d04_payment_entirely_after_due_reached_is_all_rent():
    """之前已收满应收，这笔整笔是多缴：全部记租金（哪怕账单是水电类）。"""
    assert split_payment("rent", SC38, "741.67", "100", received_before="741.67") == (100.0, 0.0, 0.0)
    assert split_payment("electric", {"electric": 60}, "60", "40", received_before="60") == (40.0, 0.0, 0.0)


def test_d04_within_due_unchanged_by_received_before():
    """没超过应收时，received_before 不影响结果（与修复前的按比例分摊一致）。"""
    detail = {"rent": 1000, "water": 90, "electric": 60}
    assert split_payment("rent", detail, 1150, 575) == (500.0, 75.0, 0.0)
    assert split_payment("rent", detail, 1150, 575, received_before=575) == (500.0, 75.0, 0.0)


def test_d04_negative_reversal_and_bucket_sum_invariant():
    """负数流水（撤销抵扣）先冲超出部分再冲应收以内部分；三桶之和恒等于这笔金额。"""
    assert split_payment("rent", SC38, "741.67", "-273.33", received_before="1015") == (-273.33, 0.0, 0.0)
    cases = [("1015", 0), ("515", "500"), ("-300", "1015"), ("0.01", "741.66"), ("0.02", "741.66"), ("10", "0")]
    for amount, before in cases:
        parts = split_payment("rent", SC38, "741.67", amount, received_before=before)
        assert Decimal(str(sum(parts))).quantize(Decimal("0.01")) == Decimal(amount), (amount, before, parts)


@needs_frozen_today
def test_d04_income_report_and_dashboard_buckets_follow_real_lines(client, admin, base_data):
    """期望（按真实构成）：9 月到账收入 租金 666.67、水电 102.00、其他 0，合计 768.67。
    逐笔分桶：400 → 租金 346.92 / 水电 53.08；600 → 应收内 368.67 → 租金 319.75 / 水电 48.92，
    超出 231.33 进租金；租金 346.92 + 551.08 − 冲回 231.33 = 666.67，水电 53.08 + 48.92 = 102.00。
    修复前 600 按 600÷768.67 的比例分摊（没截在应收）：水电 132.70、租金 635.97。"""
    _overpaid_source_bill(client, admin, base_data)
    row = next(r for r in client.get(f"{API}/reports/income", headers=admin, params={"months": 1})
               .json()["data"]["rows"] if r["month"] == "2026-09")
    assert row["rent_received"] == 666.67, row
    assert row["utility_received"] == 102.0, row
    assert row["other_received"] == 0.0
    assert row["received"] == 768.67 and row["overpaid_returned"] == 231.33

    trend = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]["income_trend"]
    i = trend["months"].index("2026-09")
    assert (trend["rent"][i], trend["utility"][i], trend["other"][i]) == (
        row["rent_received"], row["utility_received"], row["other_received"])


@needs_frozen_today
def test_d04_received_before_counts_flows_outside_the_window(client, admin, base_data):
    """旧流水只有迁移基准。窗口从 9/10 开始，9/29 那笔的「之前已收」仍是 400：
    应收内 368.67 → 租金 319.75 / 水电 48.92，超出 231.33 进租金 → (551.08, 48.92, 0)。"""
    from sqlalchemy import null
    from app.models.models import PaymentRecord

    bill_id = _overpaid_source_bill(client, admin, base_data)
    with SessionLocal() as db:
        bill = db.get(Bill, bill_id)
        bill.income_basis = {"due": str(bill.amount_due), "detail": bill.detail}
        db.query(PaymentRecord).filter(PaymentRecord.bill_id == bill_id).update({"income_allocation": null()})
        db.commit()
        rows = income_payments(db, date(2026, 9, 10))
    # 9/10 之后的收入流水只有 9/29 收的 600（押金单不是收入）
    assert len(rows) == 1 and rows[0][0] >= datetime(2026, 9, 10)
    _, rent, utility, other = rows[0]
    assert (rent, utility, other) == (551.08, 48.92, 0.0)


@needs_frozen_today
def test_d4_overpaid_deduction_is_other_income_on_change_day(client, admin, base_data):
    """押金 0，9 月 1000 已收，9/10 退租 → 退还单 666.67（全是多缴）。改到 566.67：扣下 100 记 9 月「其他」+100，
    退租账期的多缴冲回仍 666.67（overpaid_returned 不变）；退还单 overpaid 566.67、overpaid_settled 666.67；
    台账 applied 不变、applied_overpaid +100、待退多缴 −100。改回 666.67 撤销：「其他」回到原值。"""
    h = admin
    lease = _lease_g3(client, h, base_data["room2"], base_data["tenant_id"], deposit="0")
    _generate(client, h, "2026-09")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
    assert _checkout_g3(client, h, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
    ref = _one(client, h, lease["id"], "deposit_refund")
    i0 = _income(client, h, "2026-09")
    s0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    r = client.put(f"{API}/bills/{ref['id']}", headers=h, json={"amount_due": "566.67"})
    assert r.status_code == 200, r.text
    detail = r.json()["data"]["detail"]
    assert (d_g3(detail["overpaid"]), d_g3(detail["overpaid_settled"])) == (d_g3("566.67"), d_g3("666.67"))
    ded = client.get(f"{API}/bills/{r.json()['data']['deduction_bill']['bill_id']}", headers=h).json()["data"]
    assert [p["pay_method"] for p in ded["payments"]] == ["deposit"]
    i1 = _income(client, h, "2026-09")
    assert i1["other_received"] - i0["other_received"] == d_g3("100")
    assert i1["received"] - i0["received"] == d_g3("100")
    assert i1["rent_received"] == i0["rent_received"] and i1["overpaid_returned"] == i0["overpaid_returned"]
    s1 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d_g3(s1["applied"]) == d_g3(s0["applied"]) and d_g3(s1["applied_overpaid"]) - d_g3(s0["applied_overpaid"]) == d_g3("100")
    assert d_g3(s1["pending_overpaid"]) - d_g3(s0["pending_overpaid"]) == d_g3("-100")
    assert _broken(client, h) == {}
    r = client.put(f"{API}/bills/{ref['id']}", headers=h, json={"amount_due": "666.67"})
    assert r.status_code == 200, r.text
    i2 = _income(client, h, "2026-09")
    assert i2["other_received"] == i0["other_received"] and i2["received"] == i0["received"]
    assert _broken(client, h) == {}


def test_returned_overpaid_not_income(client, admin, base_data):
    # 整月租金收清后月初（起租日当天）退租：折算到 1 天，多缴退回
    start = TODAY.replace(day=1)
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"], start, TODAY + timedelta(days=300))
    _gen(client, admin, lease["start_date"][:7])
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, cycle["id"], str(cycle["amount_due"]))
    s = _checkout_a1(client, admin, lease["id"], checkout_date=start.isoformat())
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
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"], start, TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, cycle["id"], str(cycle["amount_due"]))
    _checkout_a1(client, admin, lease["id"], checkout_date=start.isoformat())  # 退款单尚未登记：多缴也已不是收入
    dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    cur = next(r for r in client.get(f"{API}/reports/income", headers=admin).json()["data"]["rows"]
               if r["month"] == TODAY.strftime("%Y-%m"))
    assert dash["kpi"]["recovery_rate"] <= 100
    assert cur["period_received"] <= cur["due"]
