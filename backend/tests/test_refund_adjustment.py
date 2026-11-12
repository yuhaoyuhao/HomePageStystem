"""押金退还单改额、退租后追加扣款与撤销（所有者 `services/refund_adjustment`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from decimal import Decimal, ROUND_HALF_UP

from conftest import bills_of, deposit_bill_of, pay_off, STAFF_PASSWORD
from tests.lease_helpers import _invariants_ok, _room, _sign, _tenant, needs_frozen_today

API = "/api/v1"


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


def bill(client, h, bill_id):
    return client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]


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


def _broken(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants(client, h)["checks"] if not c["ok"]}


def _invariants(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


def _refund_case(client, h, base_data):
    """8/1 起租、押金 2000 已收；8 月 1000 已收；不出 9 月账，9/29 退租：结算 1000×29÷30 = 966.67 押金抵扣，应退 1033.33。"""
    lease = _lease(client, h, base_data["room2"], base_data["tenant_id"], start="2026-08-01", deposit="2000")
    _generate(client, h, "2026-08")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-08")["id"], "1000")
    r = _checkout(client, h, lease["id"], {"checkout_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    ref = _one(client, h, lease["id"], "deposit_refund")
    assert d_g3(ref["amount_due"]) == d_g3("1033.33")
    return lease, ref


def _generate(client, h, period) -> dict:
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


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


def _one(client, h, lease_id, type_, period=None) -> dict:
    found = [b for b in bills_of(client, h, lease_id)
             if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def d_g3(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@needs_frozen_today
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
    assert d_f2(led1["applied"]) - d_f2(led0["applied"]) == Decimal("200.00")
    assert d_f2(led0["holding"]) - d_f2(led1["holding"]) == Decimal("200.00")
    assert d_f2(led0["pending_refund"]) - d_f2(led1["pending_refund"]) == Decimal("200.00")
    # 收入计在当天（9 月到账、9 月账期）的「其他」
    assert d_f2(row1["other_received"]) - d_f2(row0["other_received"]) == Decimal("200.00")
    assert d_f2(row1["period_received"]) - d_f2(row0["period_received"]) == Decimal("200.00")
    invariants_ok(client, h)


@needs_frozen_today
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
    assert d_f2(ledger(client, h)["applied"]) - d_f2(led0["applied"]) == Decimal("150.00")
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


def test_raise_refund_refuses_when_lowering_left_no_deduction(client, admin, base_data):
    """绕过入口把退还单改低（没留下追加扣款单）：改高撤无可撤，拒绝而不是凭空回调。"""
    from app.core.database import SessionLocal
    from app.domain.charges import Charges
    from app.models.models import Bill

    _lease, refund = _checkout_with_refund(client, admin, base_data)
    with SessionLocal() as db:
        row = db.get(Bill, refund["id"])
        Charges.of(row).adjust_total_to(Decimal("933.33")).apply_to(row)
        db.commit()
    r = client.put(f"{API}/bills/{refund['id']}", headers=admin, json={"amount_due": "1033.33"})
    assert r.status_code == 409 and r.json()["error"] == "refund_raise_exceeds_settlement", r.text
    assert d_f2(bill(client, admin, refund["id"])["amount_due"]) == Decimal("933.33")


@needs_frozen_today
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


@needs_frozen_today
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
    assert d_f2(led0["pending_overpaid"]) - d_f2(led1["pending_overpaid"]) == Decimal("100.00")
    invariants_ok(client, h)

    # 撤销：多缴还原
    r = client.put(f"{API}/bills/{refund['id']}", headers=h, json={"amount_due": "666.67"})
    assert r.json()["data"]["detail"]["overpaid"] == 666.67
    assert ledger(client, h)["pending_overpaid"] == led0["pending_overpaid"]
    invariants_ok(client, h)


@needs_frozen_today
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
    assert d_g3(first["amount"]) == d_g3("533.33")
    led0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]

    r = client.put(url, headers=h, json={"amount_due": "1033.34"})
    assert r.status_code == 400 and r.json()["error"] == "refund_raise_exceeds_settlement", r.text
    r = client.put(url, headers=h, json={"amount_due": "499.99"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable", r.text

    r = client.put(url, headers=h, json={"amount_due": "800"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["undone_bills"] == [first["bill_no"]]
    assert d_g3(data["deduction_bill"]["amount"]) == d_g3("233.33")
    assert (d_g3(data["amount_due"]), d_g3(data["amount_received"]), data["status"]) == (d_g3("800.00"), d_g3("500.00"), "partial")
    led1 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    # 押金抵扣净额 533.33 → 233.33：applied −300、在手 +300、待退押金 +300
    assert d_g3(led1["applied"]) - d_g3(led0["applied"]) == d_g3("-300.00")
    assert d_g3(led1["holding"]) - d_g3(led0["holding"]) == d_g3("300.00")
    assert d_g3(led1["pending_refund"]) - d_g3(led0["pending_refund"]) == d_g3("300.00")
    # 剩下的 300 照常可退
    r = client.post(f"{url}/refund", headers=h, json={"amount": "300"})
    assert r.status_code == 200 and r.json()["data"]["bill"]["status"] == "paid", r.text
    assert _broken(client, h) == {}


@needs_frozen_today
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


@needs_frozen_today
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
    assert (d_g3(data["amount_due"]), data["status"], d_g3(data["deduction_bill"]["amount"])) == (d_g3("0"), "paid", d_g3("1033.33"))
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d_g3(s["holding"]) == d_g3("0") and d_g3(s["pending_refund"]) == d_g3("0")
    assert client.post(f"{url}/void", headers=h).json()["error"] == "refund_bill_void_forbidden"
    rent = _one(client, h, lease["id"], "rent", "2026-08")
    r = client.put(f"{API}/bills/{rent['id']}", headers=h, json={"amount_due": "0"})
    assert r.status_code == 400 and r.json()["error"] in ("amount_invalid", "bill_only_unpaid_editable"), r.text
    assert _broken(client, h) == {}


@needs_frozen_today
def test_bill_list_flags_settled_refund_that_can_still_be_raised(client, admin, base_data):
    """押金退还单改成 0（全部扣下）后按 D2 结清；它挂着追加扣款，仍能改高撤销。列表下发
    `can_raise_settled_refund` 让前端放出调整入口，规则不在前端重推。"""
    from conftest import deposit_bill_of, pay_off

    room = _room(client, admin, base_data, "P105")
    a = _sign(client, admin, room, _tenant(client, admin, "扣光押金"), "2026-09-01", "2027-08-31", deposit="1000")
    pay_off(client, admin, deposit_bill_of(client, admin, a["id"])["id"], 1000)
    r = client.post(f"/api/v1/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-29", "compensation": "0"})
    assert r.status_code == 200, r.text

    def refund_row():
        rows = client.get("/api/v1/bills", headers=admin, params={"lease_id": a["id"], "page_size": 100}).json()["data"]["items"]
        return next(x for x in rows if x["type"] == "deposit_refund")

    before = refund_row()
    assert before["status"] != "paid" and before["can_raise_settled_refund"] is False
    r = client.put(f"/api/v1/bills/{before['id']}", headers=admin, json={"amount_due": "0"})
    assert r.status_code == 200, r.text
    after = refund_row()
    assert after["status"] == "paid" and after["can_raise_settled_refund"] is True
    r = client.put(f"/api/v1/bills/{after['id']}", headers=admin, json={"amount_due": str(before["amount_due"])})
    assert r.status_code == 200, r.text  # 后端确实允许：改回结算应退额，撤销追加扣款
    _invariants_ok(client, admin)
