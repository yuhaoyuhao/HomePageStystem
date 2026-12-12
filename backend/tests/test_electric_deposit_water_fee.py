"""电费押金 + 水费按人计（ADR-0010）的回归测试。

电费押金：签约单独开一张押金类账单（行项目 electric_deposit），不计收入；续约继承、上调开
差额；退租与房屋押金合并抵扣欠缴、合并退还；取消合同同押金处理；老合同由管理员补开。
水费：大人数 × 大人单价 + 小孩数 × 小孩单价（或直接填金额），进承载账单的 water 行；
不再新录水表读数，历史水表读数照常计入。
"""
from datetime import date, timedelta
from decimal import Decimal

from conftest import (
    CUR_MONTH_STR,
    PREV_MONTH,
    PREV_MONTH_STR,
    STAFF_PASSWORD,
    TODAY,
    bills_of,
    deposit_bill_of,
    electric_deposit_bill_of,
    pay_off,
)

API = "/api/v1"


# ---------------------------------------------------------------- 工具
def _sign(client, admin, base_data, *, room="room1", tenant_id=None, start=None, end=None, **extra) -> dict:
    payload = {
        "room_id": base_data[room],
        "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": (start or PREV_MONTH.replace(day=1)).isoformat(),
        "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
        "payment_cycle": "monthly",
        "payment_day": 1,
    }
    payload.update(extra)
    r = client.post(f"{API}/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease(client, admin, lease_id) -> dict:
    return client.get(f"{API}/leases/{lease_id}", headers=admin).json()["data"]


def _new_tenant(client, admin, name="李四", phone="13800000002") -> int:
    r = client.post(f"{API}/tenants", headers=admin, json={"name": name, "phone": phone})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _generate(client, admin, period):
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _carrier(client, admin, lease_id, period) -> dict:
    return next(b for b in bills_of(client, admin, lease_id) if b["type"] == "rent" and b["period"] == period)


def _invariants_ok(client, admin):
    r = client.get(f"{API}/system/invariants", headers=admin)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["ok"], [c for c in data["checks"] if not c["ok"]]


def _staff(client, admin) -> dict:
    client.post(
        f"{API}/users", headers=admin,
        json={"username": "ed_staff", "real_name": "小王", "password": STAFF_PASSWORD, "role": "staff"},
    )
    token = client.post(f"{API}/auth/login", json={"username": "ed_staff", "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    client.put(f"{API}/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Ed2026xx"})
    token = client.post(f"{API}/auth/login", json={"username": "ed_staff", "password": "Staff#Ed2026xx"}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _batch(client, admin, period, items):
    r = client.post(f"{API}/water-charges/batch", headers=admin, json={"period": period, "items": items})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _set_config(client, admin, **items):
    return client.put(f"{API}/config", headers=admin, json={"items": items})


# ---------------------------------------------------------------- 电费押金：签约
def test_sign_opens_default_electric_deposit_bill_separately(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    assert lease["electric_deposit"] == 300.0
    house = deposit_bill_of(client, admin, lease["id"])
    electric = electric_deposit_bill_of(client, admin, lease["id"])
    assert house["amount_due"] == 1000.0
    # 单独一张押金类账单，标签「电费押金」，不计收入（押金是负债，ADR-0005）
    assert electric["id"] != house["id"]
    assert electric["type"] == "deposit" and electric["amount_due"] == 300.0
    assert electric["type_label"] == "电费押金"
    assert electric["counts_as_income"] is False
    assert [l["code"] for l in electric["charge_lines"]] == ["electric_deposit"]

    pay_off(client, admin, electric["id"], 300)
    detail = _lease(client, admin, lease["id"])
    assert detail["electric_deposit_paid"] == 300.0
    assert detail["deposit_paid"] == 0.0  # 语义不变：房屋押金实收
    assert detail["deposit_total_paid"] == 300.0
    ledger = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert ledger["collected"] == 300.0 and ledger["holding"] == 300.0

    enums = client.get(f"{API}/meta/enums", headers=admin).json()["data"]
    assert enums["charge_labels"]["electric_deposit"] == "电费押金"


def test_zero_electric_deposit_opens_no_bill(client, admin, base_data):
    lease = _sign(client, admin, base_data, electric_deposit="0")
    assert lease["electric_deposit"] == 0.0
    assert electric_deposit_bill_of(client, admin, lease["id"]) is None
    # 配置默认值改成 0 后，不传也不开单
    assert _set_config(client, admin, electric_deposit_default="0").status_code == 200
    other = _sign(client, admin, base_data, room="room2", tenant_id=_new_tenant(client, admin))
    assert other["electric_deposit"] == 0.0
    assert electric_deposit_bill_of(client, admin, other["id"]) is None


def test_sign_custom_electric_deposit_amount(client, admin, base_data):
    lease = _sign(client, admin, base_data, electric_deposit="500")
    assert electric_deposit_bill_of(client, admin, lease["id"])["amount_due"] == 500.0


# ---------------------------------------------------------------- 电费押金：续约
def test_renewal_inherits_and_increase_opens_difference(client, admin, base_data):
    a = _sign(client, admin, base_data)
    pay_off(client, admin, electric_deposit_bill_of(client, admin, a["id"])["id"], 300)
    end_a = date.fromisoformat(a["end_date"])

    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": (end_a + timedelta(days=200)).isoformat()})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    # 不传沿用原合同；不重复开单，实收沿接续链继承
    assert b["electric_deposit"] == 300.0
    assert electric_deposit_bill_of(client, admin, b["id"]) is None
    assert b["electric_deposit_paid"] == 300.0
    assert b["adults"] == a["adults"] and b["children"] == a["children"]

    from conftest import travel_to
    with travel_to(end_a + timedelta(days=1)):
        r = client.post(f"{API}/leases/{b['id']}/renew", headers=admin,
                        json={"end_date": (end_a + timedelta(days=400)).isoformat(), "electric_deposit": "500",
                              "deposit": "1000", "adults": 3, "children": 1})
    assert r.status_code == 200, r.text
    c = r.json()["data"]
    assert c["adults"] == 3 and c["children"] == 1
    diff = electric_deposit_bill_of(client, admin, c["id"])
    assert diff["amount_due"] == 200.0 and "续约电费押金差额" in diff["remark"]
    # 房屋押金没变：不开房屋押金差额单
    assert deposit_bill_of(client, admin, c["id"]) is None


def test_renewal_raising_both_deposits_opens_two_difference_bills(client, admin, base_data):
    a = _sign(client, admin, base_data)
    end_a = date.fromisoformat(a["end_date"])
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": (end_a + timedelta(days=200)).isoformat(),
                          "deposit": "1500", "electric_deposit": "400"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    assert deposit_bill_of(client, admin, b["id"])["amount_due"] == 500.0
    assert electric_deposit_bill_of(client, admin, b["id"])["amount_due"] == 100.0


# ---------------------------------------------------------------- 电费押金：退租合并结算
def test_checkout_merges_electric_deposit_into_offsets_and_refund(client, admin, base_data):
    # 押金 200 + 电费押金 300 都收了；上月租金 200 未交，末月按天租金 + 电费 60 也欠着。
    # 欠缴 > 房屋押金 200：必须动用电费押金才扣得完
    lease = _sign(client, admin, base_data, rent_price="200", deposit="200")
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], 200)
    pay_off(client, admin, electric_deposit_bill_of(client, admin, lease["id"])["id"], 300)
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": "100",
        "billing_month": PREV_MONTH_STR, "reading_date": PREV_MONTH.replace(day=1).isoformat(),
    })
    assert r.status_code == 200, r.text
    _generate(client, admin, PREV_MONTH_STR)

    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"electric_reading": "150"})
    assert r.status_code == 200, r.text
    result = r.json()["data"]
    assert result["deposit"] == 500.0
    assert result["electric_deposit"] == 300.0
    unpaid = Decimal(str(result["unpaid_total"]))
    assert unpaid > 200  # 房屋押金不够扣
    refund_expected = Decimal("500") - unpaid
    assert Decimal(str(result["refund"])) == refund_expected

    bills = bills_of(client, admin, lease["id"])
    # 欠缴全部由押金（房屋 + 电费）抵扣结清
    for b in bills:
        if b["type"] == "rent":
            assert b["status"] == "paid", b
    settle = next(b for b in bills if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    assert any(l["code"] == "electric" and l["amount"] == 60.0 for l in settle["charge_lines"])
    refund = next(b for b in bills if b["type"] == "deposit_refund")
    assert Decimal(str(refund["amount_due"])) == refund_expected
    assert "含电费押金300" in refund["remark"]

    r = client.post(f"{API}/bills/{refund['id']}/refund", headers=admin, json={"pay_method": "cash"})
    assert r.status_code == 200, r.text
    ledger = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert ledger["collected"] == 500.0
    assert ledger["holding"] == 0.0
    _invariants_ok(client, admin)


def test_checkout_voids_unpaid_electric_deposit(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], 1000)
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["electric_deposit"] == 0.0
    assert electric_deposit_bill_of(client, admin, lease["id"])["status"] == "voided"
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- 电费押金：取消合同
def test_cancel_pending_lease_handles_electric_deposit(client, admin, base_data):
    lease = _sign(client, admin, base_data, start=TODAY + timedelta(days=10), deposit="500")
    assert lease["status"] == "pending"
    pay_off(client, admin, electric_deposit_bill_of(client, admin, lease["id"])["id"], 300)
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    bills = bills_of(client, admin, lease["id"])
    assert deposit_bill_of(client, admin, lease["id"])["status"] == "voided"  # 未收作废
    assert electric_deposit_bill_of(client, admin, lease["id"])["status"] == "paid"  # 已收退回
    refund = next(b for b in bills if b["type"] == "deposit_refund")
    assert refund["amount_due"] == 300.0
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- 补开电费押金
def _make_legacy(lease_id: int) -> None:
    """模拟功能上线前的老合同：electric_deposit 为 NULL（迁移 0011 给存量合同留的空）。"""
    from app.core.database import SessionLocal
    from app.models.models import Lease

    db = SessionLocal()
    try:
        db.get(Lease, lease_id).electric_deposit = None
        db.commit()
    finally:
        db.close()


def test_backfill_electric_deposit(client, admin, base_data):
    # A（老合同）→ 续约 B（待生效，同样未约定）：链上只给最新的 B
    a = _sign(client, admin, base_data, electric_deposit="0")
    _make_legacy(a["id"])
    end_a = date.fromisoformat(a["end_date"])
    b = client.post(f"{API}/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": (end_a + timedelta(days=200)).isoformat()}).json()["data"]
    assert b["status"] == "pending" and b["electric_deposit"] is None
    # C：另一间房的老合同；D：新签明确填 0（已约定，不补）；E：老合同但已退租（不补）
    t2 = _new_tenant(client, admin)
    c = _sign(client, admin, base_data, room="room2", tenant_id=t2, electric_deposit="0")
    _make_legacy(c["id"])
    room3 = client.post(f"{API}/rooms", headers=admin,
                        json={"courtyard_id": base_data["courtyard_id"], "room_no": "103", "rent_price": "800"}).json()["data"]["id"]
    base_data["room3"] = room3
    d = _sign(client, admin, base_data, room="room3", tenant_id=_new_tenant(client, admin, "王五", "13800000003"),
              electric_deposit="0")
    room4 = client.post(f"{API}/rooms", headers=admin,
                        json={"courtyard_id": base_data["courtyard_id"], "room_no": "104", "rent_price": "800"}).json()["data"]["id"]
    base_data["room4"] = room4
    e = _sign(client, admin, base_data, room="room4", tenant_id=_new_tenant(client, admin, "赵六", "13800000004"),
              electric_deposit="0")
    _make_legacy(e["id"])
    assert client.post(f"{API}/leases/{e['id']}/checkout", headers=admin, json={}).status_code == 200

    staff = _staff(client, admin)
    assert client.post(f"{API}/system/electric-deposit-backfill?dry_run=true", headers=staff).status_code == 403

    r = client.post(f"{API}/system/electric-deposit-backfill?dry_run=true", headers=admin)
    assert r.status_code == 200, r.text
    preview = r.json()["data"]
    assert preview["amount"] == "300.00"
    assert sorted(x["lease_id"] for x in preview["leases"]) == sorted([b["id"], c["id"]])
    assert preview["count"] == 2
    assert {x["room_no"] for x in preview["leases"]} == {"101", "102"}
    assert electric_deposit_bill_of(client, admin, b["id"]) is None  # 预览不开单

    r = client.post(f"{API}/system/electric-deposit-backfill?dry_run=false", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["count"] == 2
    for lid in (b["id"], c["id"]):
        bill = electric_deposit_bill_of(client, admin, lid)
        assert bill["amount_due"] == 300.0 and bill["due_date"] == TODAY.isoformat()
        assert bill["status"] == "unpaid"
        assert _lease(client, admin, lid)["electric_deposit"] == 300.0
    for lid in (a["id"], d["id"], e["id"]):
        assert electric_deposit_bill_of(client, admin, lid) is None
    logs = client.get(f"{API}/logs", headers=admin, params={"module": "合同"}).json()["data"]["items"]
    assert any(log["action"] == "补开电费押金" for log in logs)

    # 幂等：再执行不重复开单
    again = client.post(f"{API}/system/electric-deposit-backfill?dry_run=false", headers=admin).json()["data"]
    assert again["count"] == 0 and again["leases"] == []
    _invariants_ok(client, admin)


def test_backfill_skips_lease_signed_with_zero(client, admin, base_data):
    """新签明确填 0 = 已约定不收，不是补开候选（只有 NULL 的老合同才补）。"""
    _sign(client, admin, base_data, electric_deposit="0")
    data = client.post(f"{API}/system/electric-deposit-backfill?dry_run=true", headers=admin).json()["data"]
    assert data["count"] == 0


# ---------------------------------------------------------------- 水费按人计：录入与出账
def test_water_by_persons_and_amount_into_bill(client, admin, base_data):
    family = _sign(client, admin, base_data, adults=2, children=1)
    assert family["adults"] == 2 and family["children"] == 1
    single = _sign(client, admin, base_data, room="room2", tenant_id=_new_tenant(client, admin))
    assert single["adults"] == 1 and single["children"] == 0  # 只有大人的房间小孩默认 0

    # 抄表页按合同人数与当前单价预填
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR}).json()["data"]
    cell = next(r for r in sheet if r["lease_id"] == family["id"])["water"]
    assert cell["charge_id"] is None and cell["amount"] is None and cell["mode"] is None
    assert (cell["default_adults"], cell["default_children"]) == (2, 1)
    assert (cell["default_adult_price"], cell["default_child_price"]) == (15.0, 5.0)

    data = _batch(client, admin, CUR_MONTH_STR, [
        {"lease_id": family["id"], "adults": 2, "children": 1},  # 2×15 + 1×5 = 35
        {"lease_id": single["id"], "adults": 1},  # 小孩省略 = 0 → 15
    ])
    assert data["errors"] == []
    by_lease = {c["lease_id"]: c for c in data["saved"]}
    fam = by_lease[family["id"]]
    assert fam["amount"] == 35.0 and fam["mode"] == "persons"
    assert (fam["adults"], fam["children"], fam["adult_price"], fam["child_price"]) == (2, 1, 15.0, 5.0)
    assert by_lease[single["id"]]["amount"] == 15.0 and by_lease[single["id"]]["children"] == 0

    # 直接填金额（不满一个月等）：人数与单价为空
    data = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": single["id"], "amount": "8.00"}])
    only = data["saved"][0]
    assert only["mode"] == "amount" and only["amount"] == 8.0
    assert only["adults"] is None and only["adult_price"] is None
    assert only["id"] == by_lease[single["id"]]["id"]  # 同合同同账期：更新而不是新增

    # 调价不影响已录的快照
    assert _set_config(client, admin, water_fee_per_adult="20").status_code == 200
    _generate(client, admin, CUR_MONTH_STR)
    bill = _carrier(client, admin, family["id"], CUR_MONTH_STR)
    water = next(l for l in bill["charge_lines"] if l["code"] == "water")
    assert water["amount"] == 35.0
    assert next(l for l in _carrier(client, admin, single["id"], CUR_MONTH_STR)["charge_lines"]
                if l["code"] == "water")["amount"] == 8.0

    resp = client.get(f"{API}/water-charges", headers=admin, params={"period": CUR_MONTH_STR})
    listed = resp.json()["data"]
    assert resp.headers["X-Total-Count"] == "2"
    assert {c["lease_id"] for c in listed} == {family["id"], single["id"]}
    _invariants_ok(client, admin)


def test_water_charge_input_validation(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    data = _batch(client, admin, CUR_MONTH_STR, [
        {"lease_id": lease["id"], "adults": 1, "amount": "5"},
        {"lease_id": 999999, "adults": 1},
    ])
    assert data["saved"] == []
    assert data["errors"][0]["code"] == "water_charge_input_invalid"
    assert data["errors"][1]["code"] == "lease_not_found"
    data = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "children": 2}])
    assert data["errors"][0]["code"] == "water_charge_input_invalid"
    data = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "adults": 21}])
    assert data["errors"][0]["code"] == "water_charge_input_invalid"
    # 起租之前的账期没有水费可录
    before = (PREV_MONTH.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    data = _batch(client, admin, before, [{"lease_id": lease["id"], "adults": 1}])
    assert data["errors"][0]["code"] == "water_charge_period_invalid"


def test_water_change_after_billing_syncs_and_locks(client, admin, base_data):
    lease = _sign(client, admin, base_data, adults=2)
    _generate(client, admin, CUR_MONTH_STR)
    bill = _carrier(client, admin, lease["id"], CUR_MONTH_STR)
    assert not any(l["code"] == "water" for l in bill["charge_lines"])

    # 出账后再录：同步进承载账单
    charge = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "adults": 2}])["saved"][0]
    bill = _carrier(client, admin, lease["id"], CUR_MONTH_STR)
    base_due = Decimal(str(bill["amount_due"])) - Decimal("30")
    assert any(l["code"] == "water" and l["amount"] == 30.0 for l in bill["charge_lines"])

    # 改：2 大 1 小 = 35
    r = client.put(f"{API}/water-charges/{charge['id']}", headers=admin, json={"adults": 2, "children": 1})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["amount"] == 35.0
    bill = _carrier(client, admin, lease["id"], CUR_MONTH_STR)
    assert Decimal(str(bill["amount_due"])) == base_due + 35

    # 部分收款后降到已收之下：拒绝
    pay_off(client, admin, bill["id"], str(base_due + 30))
    r = client.put(f"{API}/water-charges/{charge['id']}", headers=admin, json={"amount": "10"})
    assert r.status_code == 400 and r.json()["error"] == "water_charge_below_received"
    # 已有收款：不能删
    r = client.delete(f"{API}/water-charges/{charge['id']}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "water_charge_locked"

    # 结清后锁定
    pay_off(client, admin, bill["id"], "5")
    r = client.put(f"{API}/water-charges/{charge['id']}", headers=admin, json={"adults": 3})
    assert r.status_code == 400 and r.json()["error"] == "water_charge_locked"
    listed = client.get(f"{API}/water-charges", headers=admin, params={"lease_id": lease["id"]}).json()["data"]
    assert listed[0]["locked"] is True
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR}).json()["data"]
    cell = next(r for r in sheet if r["lease_id"] == lease["id"])["water"]
    assert cell["locked"] is True and cell["amount"] == 35.0 and cell["mode"] == "persons"
    _invariants_ok(client, admin)


def test_delete_water_charge_before_payment(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    _generate(client, admin, CUR_MONTH_STR)
    charge = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "amount": "12"}])["saved"][0]
    assert any(l["code"] == "water" for l in _carrier(client, admin, lease["id"], CUR_MONTH_STR)["charge_lines"])
    r = client.delete(f"{API}/water-charges/{charge['id']}", headers=admin)
    assert r.status_code == 200, r.text
    assert not any(l["code"] == "water" for l in _carrier(client, admin, lease["id"], CUR_MONTH_STR)["charge_lines"])
    assert client.delete(f"{API}/water-charges/{charge['id']}", headers=admin).status_code == 404


def test_water_charge_without_bill_is_reported(client, admin, base_data):
    """自检第 6 项：有水费记录但还没出账 = 漏收信号；出账后转绿。"""
    lease = _sign(client, admin, base_data)
    _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "adults": 1}])
    r = client.get(f"{API}/system/invariants", headers=admin, params={"check_key": "meter_without_bill"})
    check = r.json()["data"]["checks"][0]
    assert check["violations"] == 1 and "水费 15.00 元" in check["samples"][0]
    _generate(client, admin, CUR_MONTH_STR)
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- 水表读数退役
def _legacy_water_readings(room_id: int, lease_id: int) -> int:
    """直接写两条历史水表读数（上线前录的）：上月 100（首条不计费）、本月 110（10 吨 × 4.50）。"""
    from app.core.database import SessionLocal
    from app.models.models import MeterReading

    db = SessionLocal()
    try:
        db.add(MeterReading(room_id=room_id, lease_id=lease_id, meter_type="water", reading=Decimal("100"),
                            unit_price=Decimal("4.50"), reading_date=PREV_MONTH, billing_month=PREV_MONTH_STR))
        cur = MeterReading(room_id=room_id, lease_id=lease_id, meter_type="water", reading=Decimal("110"),
                           previous_reading=Decimal("100"), usage_amount=Decimal("10"), unit_price=Decimal("4.50"),
                           amount=Decimal("45.00"), reading_date=TODAY, billing_month=CUR_MONTH_STR)
        db.add(cur)
        db.commit()
        return cur.id
    finally:
        db.close()


def test_new_water_reading_is_retired_but_history_still_counts(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "water", "reading": "10", "billing_month": CUR_MONTH_STR,
    })
    assert r.status_code == 400 and r.json()["error"] == "water_reading_retired"
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={"period": CUR_MONTH_STR, "items": [
        {"room_id": base_data["room1"], "meter_type": "water", "reading": "10"},
    ]})
    assert r.status_code == 400 and r.json()["error"] == "water_reading_retired"

    # 历史水表读数照常计入它的账期，与水费记录相加
    reading_id = _legacy_water_readings(base_data["room1"], lease["id"])
    _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "amount": "5"}])
    _generate(client, admin, CUR_MONTH_STR)
    water = lambda: next(l["amount"] for l in _carrier(client, admin, lease["id"], CUR_MONTH_STR)["charge_lines"]
                         if l["code"] == "water")
    assert water() == 50.0
    # 历史水表读数仍可改（PUT），账单跟着同步
    r = client.put(f"{API}/meter-readings/{reading_id}", headers=admin, json={"reading": "120"})
    assert r.status_code == 200, r.text
    assert water() == 95.0
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR}).json()["data"]
    cell = next(r for r in sheet if r["lease_id"] == lease["id"])["water"]
    assert cell["legacy_reading_id"] == reading_id and cell["legacy_amount"] == 90.0
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- 退租录水费
def test_checkout_with_water_persons(client, admin, base_data):
    lease = _sign(client, admin, base_data, adults=2)
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"water_adults": 2, "water_children": 1})
    assert r.status_code == 200, r.text
    settle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    assert next(l["amount"] for l in settle["charge_lines"] if l["code"] == "water") == 35.0
    charge = client.get(f"{API}/water-charges", headers=admin, params={"lease_id": lease["id"]}).json()["data"][0]
    assert (charge["adults"], charge["children"], charge["amount"]) == (2, 1, 35.0)
    _invariants_ok(client, admin)


def test_checkout_with_water_amount_overrides_recorded(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "adults": 1}])
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"water_amount": "7.50"})
    assert r.status_code == 200, r.text
    settle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    assert next(l["amount"] for l in settle["charge_lines"] if l["code"] == "water") == 7.5


def test_checkout_keeps_recorded_water_when_not_given(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    _batch(client, admin, CUR_MONTH_STR, [{"lease_id": lease["id"], "adults": 1}])
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={})
    assert r.status_code == 200, r.text
    settle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    assert next(l["amount"] for l in settle["charge_lines"] if l["code"] == "water") == 15.0


def test_checkout_water_input_validation(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    url = f"{API}/leases/{lease['id']}/checkout"
    assert client.post(url, headers=admin, json={"water_adults": 1, "water_amount": "5"}).status_code == 422
    assert client.post(url, headers=admin, json={"water_children": 1}).status_code == 422
    assert client.post(url, headers=admin, json={"water_reading": "10"}).status_code == 200  # 旧字段已删除，被忽略


# ---------------------------------------------------------------- 合同人数与配置
def test_patch_lease_persons(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    r = client.patch(f"{API}/leases/{lease['id']}", headers=admin, json={"adults": 3, "children": 2})
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["adults"], r.json()["data"]["children"]) == (3, 2)
    r = client.patch(f"{API}/leases/{lease['id']}", headers=admin, json={"children": 0})
    assert (r.json()["data"]["adults"], r.json()["data"]["children"]) == (3, 0)
    assert client.patch(f"{API}/leases/{lease['id']}", headers=admin, json={}).status_code == 422
    assert client.patch(f"{API}/leases/{lease['id']}", headers=admin, json={"adults": 0}).status_code == 422
    assert client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={}).status_code == 200
    r = client.patch(f"{API}/leases/{lease['id']}", headers=admin, json={"adults": 2})
    assert r.status_code == 400 and r.json()["error"] == "lease_terminated_no_edit"


def test_config_validation(client, admin):
    config = client.get(f"{API}/config", headers=admin).json()["data"]
    assert config["water_fee_per_adult"]["value"] == "15"
    assert config["water_fee_per_child"]["value"] == "5"
    assert config["electric_deposit_default"]["value"] == "300"
    for key, value in (
        ("water_fee_per_adult", "abc"), ("water_fee_per_adult", "1000.01"), ("water_fee_per_child", "-1"),
        ("water_fee_per_child", "1.234"), ("electric_deposit_default", "100000.01"),
        ("electric_deposit_default", "NaN"),
    ):
        r = _set_config(client, admin, **{key: value})
        assert r.status_code == 400 and r.json()["error"] == "config_value_invalid", (key, value, r.text)
    assert _set_config(client, admin, water_fee_per_adult="12.5", electric_deposit_default="100000").status_code == 200
    config = client.get(f"{API}/config", headers=admin).json()["data"]
    assert config["water_fee_per_adult"]["value"] == "12.50"
    assert config["electric_deposit_default"]["value"] == "100000"


def test_headcount_limits_and_live_statuses_are_published(client, admin):
    """前端不再手抄人数上下限与「生效中」状态集合：分别经 GET /config 的 `_limits` 与 /meta/enums 下发，
    值来自唯一所有者（domain/limits.py、enums.LIVE_LEASE_STATUSES）。"""
    from app.domain import enums, limits

    published = client.get(f"{API}/config", headers=admin).json()["data"]["_limits"]
    assert (published["adults_min"], published["adults_max"]) == (limits.ADULTS_MIN, limits.ADULTS_MAX)
    assert (published["children_min"], published["children_max"]) == (limits.CHILDREN_MIN, limits.CHILDREN_MAX)
    statuses = client.get(f"{API}/meta/enums", headers=admin).json()["data"]["live_lease_statuses"]
    assert statuses == list(enums.LIVE_LEASE_STATUSES)


def test_water_batch_order_mixed_modes_and_billed_update(client, admin, base_data):
    a = _sign(client, admin, base_data)["id"]
    b = _sign(client, admin, base_data, room="room2", tenant_id=_new_tenant(client, admin))["id"]
    old = _batch(client, admin, CUR_MONTH_STR, [{"lease_id": a, "adults": 1}])["saved"][0]
    entries = [{"lease_id": b, "amount": "7.20"}, {"lease_id": a, "adults": 1, "children": 1}]
    first = _batch(client, admin, CUR_MONTH_STR, entries)["saved"]
    assert [(row["lease_id"], row["amount"]) for row in first] == [(b, 7.2), (a, 20)]
    assert first[1]["id"] == old["id"]
    _generate(client, admin, CUR_MONTH_STR)
    entries[1]["adults"] = 2
    updated = _batch(client, admin, CUR_MONTH_STR, entries)["saved"]
    assert [row["id"] for row in updated] == [row["id"] for row in first]
    carrier = _carrier(client, admin, a, CUR_MONTH_STR)
    assert next(line["amount"] for line in carrier["charge_lines"] if line["code"] == "water") == 35
    _invariants_ok(client, admin)
