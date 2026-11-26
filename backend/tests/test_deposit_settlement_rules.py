"""押金实收、多缴、欠缴抵扣、押金台账与退款算术（所有者 `services/deposit_settlement`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pytest

from conftest import bills_of, deposit_bill_of, pay_off, TODAY, travel_to
from tests.lease_helpers import (
    _generate,
    _invariants_ok,
    _overstay_partial_then_renew,
    _pay,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.core.database import SessionLocal
from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease, PaymentRecord
from app.services import deposit_settlement

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _broken_f1(client, admin) -> dict:
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}


def _generate_f1(client, admin, period):
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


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


def _lines(bill: dict) -> dict:
    return {line["code"]: line["amount"] for line in bill.get("charge_lines") or []}


def _bill_detail(bill_id: int) -> dict:
    with SessionLocal() as s:
        return dict(s.get(Bill, bill_id).detail or {})


def _bill(client, admin, lease_id, *, type_, period):
    found = [b for b in bills_of(client, admin, lease_id)
             if b["type"] == type_ and b["period"] == period and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _broken_g3(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants_g3(client, h)["checks"] if not c["ok"]}


def _invariants_g3(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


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


def d(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _renewal_with_predecessor_arrears(client, h, base_data):
    """A 8/1~8/31、押金 3000 已收；8 月租金 1000 未收；8/20 手工赔偿 200（账期 2026-08）未收；
    续约出 B（9/1~2027-08-31，押金沿用）；出 9 月账（B 1000，未收）。今天 9/29：A 已按续约收口为已退租（退租日 8/31）。"""
    a = _lease_g3(client, h, base_data["room2"], base_data["tenant_id"], start="2026-08-01", end="2026-08-31", deposit="3000")
    _generate_g3(client, h, "2026-08")
    comp = client.post(f"{API}/bills", headers=h, json={
        "lease_id": a["id"], "type": "compensation", "amount_due": "200", "due_date": "2026-08-20", "period": "2026-08"})
    assert comp.status_code == 200, comp.text
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=h, json={"end_date": "2027-08-31"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    _generate_g3(client, h, "2026-09")
    return a, b, comp.json()["data"]


def _generate_g3(client, h, period) -> dict:
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout_g3(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


def _tenant_g3(client, h, name="李四", phone="13800000002", id_card="110101199002021234") -> int:
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone, "id_card_no": id_card})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _rent_p1(client, admin, lease_id, period):
    return next(b for b in _rent_bills(client, admin, lease_id) if b["period"] == period)


def _overstay_expiry_month(client, admin, base_data, room_no, paid):
    """月租 3100、8/15 到期：8/1 出 8 月单（1500），到期后重算成 3100，再收 `paid`，之后补办续约。"""
    room = _room(client, admin, base_data, room_no, rent="3100")
    tenant = _tenant(client, admin, f"到期后续约{room_no}")
    with travel_to(date(2026, 8, 1)):
        a = _sign(client, admin, room, tenant, "2026-03-01", "2026-08-15", rent_price="3100")
        _generate(client, admin, "2026-08")
    aug = _rent_p1(client, admin, a["id"], "2026-08")
    assert _rent_line(aug) == 3100.0
    if paid:
        _pay(client, admin, aug["id"], paid)
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-08-15"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    return _rent_p1(client, admin, a["id"], "2026-08"), _rent_p1(client, admin, b["id"], "2026-08")


def _rent_line(bill):
    return next(line["amount"] for line in bill["charge_lines"] if line["code"] == "rent")


def test_cancelled_contract_is_not_an_accounting_predecessor(client, admin, base_data):
    """取消合同的已作废押金单不能沿日期连续关系结转到后来的合同。"""
    start = TODAY + timedelta(days=30)
    end = TODAY + timedelta(days=60)
    cancelled = _lease_f1(
        client,
        admin,
        base_data,
        room="room2",
        start=start.isoformat(),
        end=end.isoformat(),
        deposit="1200",
        pay_deposit=False,
    )
    response = client.post(f"{API}/leases/{cancelled['id']}/cancel", headers=admin)
    assert response.status_code == 200, response.text

    successor = _lease_f1(
        client,
        admin,
        base_data,
        room="room2",
        start=(end + timedelta(days=1)).isoformat(),
        end=(end + timedelta(days=60)).isoformat(),
        deposit="0",
        pay_deposit=False,
    )
    with SessionLocal() as db:
        lease = db.get(Lease, successor["id"])
        index = deposit_settlement.index(db, for_leases=[lease])
        assert index.predecessor_of.get(lease.id) is None
        assert index.carry_sources(lease) == []


def _lease_p2(client, admin, lease_id):
    return client.get(f"{API}/leases/{lease_id}", headers=admin).json()["data"]


def _generate_paid_month(client, admin, lease_id):
    """出 9 月账单并交清，退租时没有欠缴，押金全额进退还单。"""
    _generate(client, admin, "2026-09")
    sep = next(x for x in _rent_bills(client, admin, lease_id) if x["period"] == "2026-09")
    _pay(client, admin, sep["id"], sep["amount_due"])


def _sign_p3(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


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


def _comp_bills(client, admin, lease_id):
    return [b for b in bills_of(client, admin, lease_id) if b["type"] == "compensation"]


def _gen_a1(client, admin, period):
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _checkout_a1(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _legacy_refund(deposit, unpaid_total, compensation, overpaid):
    """修改前的退款算术（押金 − 欠缴 − 赔偿 + 多缴），用来对比退款额不变。"""
    return round(deposit - unpaid_total - compensation + overpaid, 2)


def _refund_all(client, admin, lease_id):
    refund = next(b for b in bills_of(client, admin, lease_id) if b["type"] == "deposit_refund")
    r = client.post(f"{API}/bills/{refund['id']}/refund", headers=admin,
                    json={"amount": str(refund["amount_due"]), "pay_method": "cash"})
    assert r.status_code == 200, r.text
    return refund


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


@needs_frozen_today
@pytest.mark.parametrize("type_", ["electric", "water"])
def test_u01_unpaid_manual_utility_bill_is_arrears_offset_by_deposit(client, admin, base_data, type_):
    """手工开的水/电费单是普通欠款：不作废，从押金抵扣。

    月租 1000、押金 1000、9/1 起租，9 月租金单未收；手工电费 120 未收；9/20 退租。
    折算租金 1000×20/30 = 666.67；欠缴 666.67 + 120 = 786.67；应退 1000 − 786.67 = 213.33。
    """
    lease = _lease_f1(client, admin, base_data)
    _generate_f1(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], type_, "120.00")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert s["unpaid_total"] == 786.67
    assert s["overpaid"] == 0.0
    assert s["refund"] == 213.33
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["status"] == "paid" and after["amount_due"] == 120.0 and after["amount_received"] == 120.0
    assert [r["bill_id"] for r in s["manual_offset_bills"]] == [manual["id"]]
    assert _broken_f1(client, admin) == {}


@needs_frozen_today
def test_u01_partially_paid_manual_electric_bill_not_squeezed(client, admin, base_data):
    """手工电费 120 已收 50：应收不被压到 50、不出多缴。欠缴 666.67 + 70 = 736.67，应退 263.33。"""
    lease = _lease_f1(client, admin, base_data)
    _generate_f1(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], "electric", "120.00")
    pay_off(client, admin, manual["id"], "50")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["overpaid"], s["refund"]) == (736.67, 0.0, 263.33)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["amount_due"] == 120.0 and after["status"] == "paid"
    assert _lines(after) == {"electric": 120.0}


@needs_frozen_today
def test_u01_paid_manual_water_bill_is_not_refunded_as_overpaid(client, admin, base_data):
    """手工水费 120 已收清：是租客正当缴纳的钱，不当多缴退回。应退 1000 − 666.67 = 333.33。"""
    lease = _lease_f1(client, admin, base_data)
    _generate_f1(client, admin, "2026-09")
    manual = _manual(client, admin, lease["id"], "water", "120.00")
    pay_off(client, admin, manual["id"], "120")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["overpaid"], s["refund"]) == (666.67, 0.0, 333.33)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == manual["id"])
    assert after["amount_due"] == 120.0 and after["status"] == "paid"


@needs_frozen_today
def test_u04_prepaid_rent_overpaid_is_not_floored(client, admin, base_data):
    """9 月整月 1000 已收，9/10 退租：应收降到 1000×10/30 = 333.33（不 floor），
    多缴 666.67 记在该单 overpaid_out，随押金退还：应退 1000 + 666.67 = 1666.67。"""
    lease = _lease_f1(client, admin, base_data)
    _generate_f1(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "1000")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-10"})
    assert (s["overpaid"], s["refund"]) == (666.67, 1666.67)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert after["amount_due"] == 333.33 and after["amount_received"] == 1000.0 and after["status"] == "paid"
    assert _lines(after) == {"rent": 333.33}
    assert _bill_detail(rent["id"])["overpaid_out"] == 666.67
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert refund["detail"]["overpaid"] == 666.67
    assert _broken_f1(client, admin) == {}


@needs_frozen_today
def test_overpaid_out_written_even_when_no_refund_bill(client, admin, base_data):
    """押金 0，9 月整月已收，另有手工其他费 900 未收；9/10 退租。
    多缴 666.67 全部挪去抵 900 的单（ovp-offset），剩 233.33 仍欠，不开退还单；
    来源单仍写 overpaid_out = 666.67。"""
    lease = _lease_f1(client, admin, base_data, deposit="0")
    _generate_f1(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], "1000")
    other = _manual(client, admin, lease["id"], "other", "900.00")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-10"})
    assert s["refund"] == -233.33 and s["refund_bill_pending"] is False
    assert _bill_detail(rent["id"])["overpaid_out"] == 666.67
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == other["id"])
    assert after["amount_received"] == 666.67 and after["status"] == "partial"
    assert "另付 233.33" in s["note"]


@needs_frozen_today
def test_u07_renewal_does_not_inherit_deposit_consumed_by_predecessor_checkout(client, admin, base_data):
    """A 2026-03-01~2026-12-31，押金 1000 + 电费押金 300 已收；续约得待生效 B；A 9/20 退租，
    9 月租金 1000 未收 → 押金抵扣 666.67、退还单 633.33。B 继承 = 1300 − 666.67 − 633.33 = 0
    （退还单开出即扣，不等实际付款）。B 于 2027-01-05 退租：欠 1000×5/31 = 161.29，应退 −161.29。
    """
    lease = _lease_f1(client, admin, base_data, start="2026-03-01", end="2026-12-31", electric_deposit="300")
    edep = next(b for b in bills_of(client, admin, lease["id"])
                if b["type"] == "deposit" and b["id"] != deposit_bill_of(client, admin, lease["id"])["id"])
    pay_off(client, admin, edep["id"], "300")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-12-31"})
    assert r.status_code == 200, r.text
    b_id = r.json()["data"]["id"]
    _generate_f1(client, admin, "2026-09")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20"})
    assert (s["unpaid_total"], s["refund"]) == (666.67, 633.33)
    assert client.get(f"/api/v1/leases/{b_id}", headers=admin).json()["data"]["deposit_total_paid"] == 0.0
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    rr = client.post(f"/api/v1/bills/{refund['id']}/refund", headers=admin, json={"pay_method": "cash"})
    assert rr.status_code == 200, rr.text
    assert client.get(f"/api/v1/leases/{b_id}", headers=admin).json()["data"]["deposit_total_paid"] == 0.0
    assert _broken_f1(client, admin) == {}

    with travel_to(date(2027, 1, 6)):
        s2 = _checkout_f1(client, admin, b_id, {"checkout_date": "2027-01-05"})
        assert s2["deposit"] == 0.0
        assert s2["refund"] == -161.29 and s2["refund_bill_pending"] is False
        assert _broken_f1(client, admin) == {}


@needs_frozen_today
def test_u23_refund_over_money_max_is_split(client, admin, base_data):
    """月租、押金都是 99999999.99；9 月整月已收；9/15 退租。
    折算 99999999.99×15/30 = 50000000.00（四舍五入），多缴 49999999.99；
    应退 99999999.99 + 49999999.99 = 149999999.98 > 上限 → 拆成 99999999.99 + 49999999.99 两张。"""
    big = "99999999.99"
    lease = _lease_f1(client, admin, base_data, rent=big, deposit=big)
    _generate_f1(client, admin, "2026-09")
    rent = _bill(client, admin, lease["id"], type_="rent", period="2026-09")
    pay_off(client, admin, rent["id"], big)
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-15"})
    assert (s["overpaid"], s["refund"]) == (49999999.99, 149999999.98)
    refunds = sorted((b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"),
                     key=lambda b: b["id"])
    assert [b["amount_due"] for b in refunds] == [99999999.99, 49999999.99]
    assert round(sum(float((b["detail"] or {}).get("overpaid") or 0) for b in refunds), 2) == 49999999.99
    assert _broken_f1(client, admin) == {}


@needs_frozen_today
def test_u26_note_no_longer_claims_compensation_chased_separately(client, admin, base_data):
    """押金 1000，9 月租金未收，退租赔偿 100.50 被押金抵扣结清：提示里不得再说「会继续单独追缴」。"""
    lease = _lease_f1(client, admin, base_data)
    _generate_f1(client, admin, "2026-09")
    s = _checkout_f1(client, admin, lease["id"], {"checkout_date": "2026-09-20", "compensation": "100.50"})
    assert "单独追缴" not in s["note"]
    comp = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "compensation")
    assert comp["status"] == "paid"
    assert s["manual_offset_bills"] == []


@needs_frozen_today
def test_ledger_partial_refund_split_rounds_per_bill(client, admin, base_data):
    """两份 SC-15 形态合同：9/1 起租、押金 1000、9 月 1000 已收，9/10 退租 → 退还单 1666.67（多缴 666.67）。
    各退 100.01：每张多缴部分 666.67×100.01÷1666.67 = 40.00412… → 40.00，两张合计 80.00；
    以前未舍入先求和 80.00824… → 80.01，差 1 分。押金部分每张 100.01 − 40.00 = 60.01，合计 120.02。
    待退 1566.66：多缴 666.67×1566.66÷1666.67 = 626.66588… → 626.67（合计 1253.34），押金 939.99（合计 1879.98）。"""
    h = admin
    second = _tenant_g3(client, h)
    refs = []
    for room, tenant in ((base_data["room1"], base_data["tenant_id"]), (base_data["room2"], second)):
        lease = _lease_g3(client, h, room, tenant)
        _generate_g3(client, h, "2026-09")
        pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
        assert _checkout_g3(client, h, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
        ref = _one(client, h, lease["id"], "deposit_refund")
        assert d(ref["amount_due"]) == d("1666.67") and d(ref["detail"]["overpaid"]) == d("666.67")
        assert client.post(f"{API}/bills/{ref['id']}/refund", headers=h, json={"amount": "100.01"}).status_code == 200
        refs.append(ref)
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["refunded_overpaid"]) == d("80.00")
    assert d(s["refunded"]) == d("120.02")            # 2 × (100.01 − 40.00)
    assert d(s["pending_overpaid"]) == d("1253.34")   # 2 × 626.67
    assert d(s["pending_refund"]) == d("1879.98")     # 2 × (1566.66 − 626.67) = 2 × 939.99
    assert _broken_g3(client, h) == {}


@needs_frozen_today
def test_deposit_report_exposes_applied_overpaid(client, admin, base_data):
    """押金 0；9 月 1000 已收；9/5 手工开「其他」200 未收；9/10 退租：公平 333.33，多缴 666.67；
    押金 0 不够扣，多缴挪 200 抵那张「其他」单（ovp-offset）→ applied_overpaid = 200，applied（押金抵扣）= 0；应退 466.67。"""
    h = admin
    lease = _lease_g3(client, h, base_data["room2"], base_data["tenant_id"], deposit="0")
    _generate_g3(client, h, "2026-09")
    pay_off(client, h, _one(client, h, lease["id"], "rent", "2026-09")["id"], "1000")
    r = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "200", "due_date": "2026-09-05", "period": "2026-09"})
    assert r.status_code == 200, r.text
    s0 = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s0["applied_overpaid"]) == d("0")
    res = _checkout_g3(client, h, lease["id"], {"checkout_date": "2026-09-10"}).json()["data"]
    assert (d(res["overpaid"]), d(res["refund"])) == (d("666.67"), d("466.67"))
    s = client.get(f"{API}/reports/deposit", headers=h).json()["data"]["summary"]
    assert d(s["applied_overpaid"]) == d("200.00") and d(s["applied"]) == d("0")
    with SessionLocal() as db:
        assert d(s["applied_overpaid"]) == deposit_settlement.ledger(db)["applied_overpaid"]


@needs_frozen_today
def test_checkout_offsets_predecessor_arrears_from_deposit(client, admin, base_data):
    """B 9/20 退租：本合同 9 月折算 1000×20÷30 = 666.67；前驱 A 的 8 月租金 1000 + 赔偿 200 一并从押金扣：
    欠缴 1866.67，押金 3000（沿链继承）→ 应退 1133.33。A 的两张单出现在 offset_bills，赔偿单在 manual_offset_bills；
    预览与正式一致；A 的单被押金抵扣结清；押金按「动用它的合同」记消耗，B 的押金实收不被重复扣（仍是 3000）；自检全绿。"""
    h = admin
    a, b, comp = _renewal_with_predecessor_arrears(client, h, base_data)
    a_rent = _one(client, h, a["id"], "rent", "2026-08")
    body = {"checkout_date": "2026-09-20"}
    preview = _checkout_g3(client, h, b["id"], body, dry_run=True).json()["data"]
    res = _checkout_g3(client, h, b["id"], body).json()["data"]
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
    assert _broken_g3(client, h) == {}


@needs_frozen_today
def test_successor_checkout_overpaid_offset_not_swallowed_by_renewal_carry(client, admin, base_data):
    """续约时只转抵了 500 到接续合同 8 月单（还欠 1100）；接续合同 9 月交满后 9/10 退租，退租多缴要再抵这张 8 月单。
    转抵流水的幂等键不能和退租抵扣同键，否则后一笔被当成重复请求静默跳过（独立复核第二轮发现）。"""
    _a_aug, b_aug = _overstay_expiry_month(client, admin, base_data, "P110", paid=2000)
    assert (b_aug["amount_received"], b_aug["status"]) == (500.0, "partial")
    b_id = b_aug["lease_id"]
    _generate(client, admin, "2026-09")
    sep = _rent_p1(client, admin, b_id, "2026-09")
    _pay(client, admin, sep["id"], sep["amount_due"])
    r = client.post(f"/api/v1/leases/{b_id}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0"})
    assert r.status_code == 200, r.text
    aug_after = next(x for x in client.get("/api/v1/bills", headers=admin, params={"lease_id": b_id, "page_size": 100})
                     .json()["data"]["items"] if x["id"] == b_aug["id"])
    assert (aug_after["amount_received"], aug_after["status"]) == (1600.0, "paid"), aug_after
    _invariants_ok(client, admin)


@needs_frozen_today
def test_checkout_merges_renewal_overpaid_into_refund(client, admin, base_data):
    """续约降租留下的多缴（7 月已收 950、新应收 900 → overpaid_out 50）：以前只写「需人工退还」，
    退租时也不并入退还，按系统数据结算这 50 就丢了。现在退租并入多缴（先抵欠缴、余下随押金退）。"""

    _a, b, got = _overstay_partial_then_renew(client, admin, base_data, "950", "900")
    assert got["2026-07"]["detail"]["overpaid_out"] == 50.0
    for period in ("2026-08", "2026-09"):  # 其余账期交清，让多缴只能随押金退还
        _pay(client, admin, got[period]["id"], got[period]["amount_due"])
    preview = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin, params={"dry_run": "true"},
                          json={"checkout_date": "2026-09-29", "compensation": "0"}).json()["data"]
    r = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-29", "compensation": "0"})
    assert r.status_code == 200, r.text
    result = r.json()["data"]
    assert result["overpaid"] == preview["overpaid"]
    assert result["overpaid"] >= 50.0
    jul = next(x for x in _rent_bills(client, admin, b["id"]) if x["period"] == "2026-07")
    assert jul["detail"]["overpaid_out"] == 0.0 and "并入押金退还" in jul["remark"]
    _invariants_ok(client, admin)


@needs_frozen_today
def test_bill_list_refund_pending_filter_matches_ledger(client, admin, base_data):
    """status=refund_pending 只列未退 / 部分已退的押金退还单；已退清的不在里面。计数与工作台「待退押金」同一批单。"""
    rooms = [_room(client, admin, base_data, f"Q11{i}") for i in range(3)]
    leases = []
    for i, room in enumerate(rooms):
        lease = _sign(client, admin, room, _tenant(client, admin, f"待退{i}"), "2026-09-01", "2027-08-31", deposit="1000")
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], 1000)
        _generate_paid_month(client, admin, lease["id"])
        r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-29", "compensation": "0"})
        assert r.status_code == 200, r.text
        leases.append(lease)
    refunds = {}
    for lease in leases:
        rows = client.get(f"{API}/bills", headers=admin, params={"lease_id": lease["id"], "page_size": 100}).json()["data"]["items"]
        refunds[lease["id"]] = next(x for x in rows if x["type"] == "deposit_refund")
    full, part, none = (refunds[lease["id"]] for lease in leases)
    assert client.post(f"{API}/bills/{full['id']}/refund", headers=admin, json={"amount": str(full["amount_due"]), "pay_method": "cash"}).status_code == 200
    assert client.post(f"{API}/bills/{part['id']}/refund", headers=admin, json={"amount": "100", "pay_method": "cash"}).status_code == 200

    data = client.get(f"{API}/bills", headers=admin, params={"status": "refund_pending", "page_size": 100}).json()["data"]
    assert {x["id"] for x in data["items"]} == {part["id"], none["id"]}
    assert data["summary"]["status_counts"]["refund_pending"] == 2
    assert data["summary"]["status_counts"]["refund"] == 3


@pytest.mark.parametrize("by", ["room_id", "tenant_id"])
def test_scoped_deposit_index_matches_full(client, admin, base_data, by):
    """B-20：合同列表只为本页合同的接续链建押金索引，答案必须与全库索引一致。"""
    from app.models.models import Lease
    from app.services import deposit_settlement

    a = _sign_p3(client, admin, base_data, start=TODAY - timedelta(days=60), end=TODAY + timedelta(days=10), deposit="1000")
    client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={
        "end_date": (TODAY + timedelta(days=375)).isoformat(), "rent_price": "1000", "deposit": "1500",
    })
    other = client.post(f"{API}/tenants", headers=admin, json={"name": "李四", "phone": "13800000009"}).json()["data"]["id"]
    _sign_p3(client, admin, base_data, room="room2", tenant_id=other, start=TODAY - timedelta(days=5), deposit="800")
    with SessionLocal() as db:
        leases = db.query(Lease).all()
        full = deposit_settlement.index(db)
        for lease in leases:
            scoped = deposit_settlement.index(db, [lease])
            assert scoped.breakdown(lease) == full.breakdown(lease), lease.id


def test_checkout_offsets_arrears_from_deposit(client, admin, base_data):
    """当月租金未交即退租：欠缴从押金里扣，被扣的账单要核销，不再进逾期/账龄，在手押金归零。"""
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout_a1(client, admin, lease["id"])
    assert s["unpaid_total"] > 0 and 0 < s["refund"] < 1000
    _refund_all(client, admin, lease["id"])

    rent = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided"]
    assert rent and all(b["status"] == "paid" for b in rent), rent
    payments = client.get(f"{API}/bills/{rent[0]['id']}", headers=admin).json()["data"]
    with travel_to(TODAY + timedelta(days=3)):
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
        dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
        checks = _invariants_a1(client, admin)
    assert dash["kpi"]["overdue_count"] == 0 and dash["kpi"]["overdue_amount"] == 0.0
    assert all(b["count"] == 0 for b in dash["aging"])
    assert dep["holding"] == 0.0, dep
    assert dep["applied"] == s["unpaid_total"], dep
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}
    assert payments["amount_received"] == payments["amount_due"]


def test_checkout_offset_records_deposit_pay_method(client, admin, base_data):
    """抵扣落成 pay_method=deposit 的收款流水，金额 = 欠缴，计入收入口径。"""
    from app.core.database import SessionLocal

    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout_a1(client, admin, lease["id"])
    db = SessionLocal()
    try:
        recs = db.query(PaymentRecord).join(Bill, Bill.id == PaymentRecord.bill_id).filter(
            Bill.lease_id == lease["id"], PaymentRecord.pay_method == "deposit",
        ).all()
        assert len(recs) == 1 and float(recs[0].amount) == s["unpaid_total"]
        assert recs[0].direction == "in" and recs[0].idempotency_key.startswith("dep-offset:")
    finally:
        db.close()
    inc = client.get(f"{API}/reports/income", headers=admin, params={"months": 1}).json()["data"]
    assert inc["total"]["received"] == s["unpaid_total"], "押金转成租金收入，计入收入"


def test_checkout_deposit_insufficient_partial_offset(client, admin, base_data):
    """押金不够扣：押金全部抵扣，剩余欠缴照常追缴；在手押金为 0，自检不报。"""
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300), deposit="300")
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout_a1(client, admin, lease["id"])
    assert s["refund"] < 0 and "另付" in s["note"]
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided")
    assert rent["status"] == "partial" and rent["amount_received"] == 300.0
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0
    checks = _invariants_a1(client, admin)
    assert checks["terminated_unpaid"]["ok"] and checks["received_sum"]["ok"]


def test_partial_deposit_settled_at_checkout(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30), pay_deposit=False)
    d = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, d["id"], "400")
    s = _checkout_a1(client, admin, lease["id"], checkout_date="2026-07-31")
    assert s["deposit"] == 400.0
    d2 = deposit_bill_of(client, admin, lease["id"])
    assert d2["status"] == "paid" and d2["amount_due"] == 400.0
    with travel_to(TODAY + timedelta(days=30)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]["items"]
        dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
        checks = _invariants_a1(client, admin)
    assert not any(b["type"] == "deposit" for b in od)
    assert dep["unpaid_deposit"] == 0.0
    assert checks["bill_due"]["ok"]


def test_zero_refund_has_no_pay_more_note(client, admin, base_data):
    lease = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 8, 1), date(2027, 7, 31))
    _gen_a1(client, admin, "2026-08")
    s = _checkout_a1(client, admin, lease["id"], checkout_date="2026-08-31")
    assert s["refund"] == 0.0
    assert "另付" not in s["note"]
    assert not [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["holding"] == 0.0


def test_renew_deposit_increase_offsets_along_chain(client, admin, base_data):
    """续约 1000→2000 补差额后退租，按 2000 结算，抵扣与台账都沿接续链算对。"""
    a = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 9, 15))
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-09-15", "deposit": "2000"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    diff = [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    if diff:
        pay_off(client, admin, diff[0]["id"], str(diff[0]["amount_due"]))
    _gen_a1(client, admin, "2026-09")
    s = _checkout_a1(client, admin, b["id"])
    assert s["deposit"] == 2000.0, s
    dep = client.get(f"{API}/reports/deposit", headers=admin).json()["data"]["summary"]
    assert dep["collected"] == 2000.0
    assert round(dep["holding"], 2) == round(s["refund"], 2), dep  # 剩下的就是待退的那部分
    checks = _invariants_a1(client, admin)
    assert checks["deposit_refund"]["ok"] and checks["terminated_unpaid"]["ok"], checks


def test_checkout_compensation_billed_and_offset_by_deposit(client, admin, base_data):
    """押金够扣：开一张退租赔偿单并全额押金抵扣；退款额与旧算术一致；在手押金归零、收入含赔偿。"""
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout_a1(client, admin, lease["id"], compensation="200")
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
        checks = _invariants_a1(client, admin)
        dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}
    assert dash["kpi"]["overdue_count"] == 0


def test_checkout_compensation_exceeds_deposit_remainder_chased(client, admin, base_data):
    """押金不够扣：押金先抵欠租、再抵赔偿，赔偿单剩余部分照常追缴、进逾期；退款额与旧算术一致。"""
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300), deposit="800")
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    s = _checkout_a1(client, admin, lease["id"], compensation="300")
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
        checks = _invariants_a1(client, admin)
    assert [b["id"] for b in od] == [comp["id"]]
    assert dash["kpi"]["overdue_amount"] == remaining
    assert all(c["ok"] for c in checks.values()), {k: c["samples"] for k, c in checks.items() if not c["ok"]}


def test_checkout_compensation_with_prior_manual_compensation_bill(client, admin, base_data):
    """事先开好的赔偿单与参数赔偿都从押金扣（D3）；退款额 = 押金 − 欠缴（含手工赔偿单）− 参数赔偿 + 多缴。

    规则变化（D3，2026-10）：以前事先开的赔偿单「照旧单独追缴、不从押金扣」，本用例断言它退租后
    仍 unpaid。现在它属于欠缴，押金够就抵扣结清，并列在 manual_offset_bills 里。
    """
    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen_a1(client, admin, TODAY.strftime("%Y-%m"))
    manual = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "compensation", "amount_due": "150", "due_date": TODAY.isoformat()}).json()["data"]
    s = _checkout_a1(client, admin, lease["id"], compensation="200")
    assert s["refund"] == _legacy_refund(1000.0, s["unpaid_total"], 200.0, s["overpaid"])
    assert [r["bill_id"] for r in s["manual_offset_bills"]] == [manual["id"]]
    manual_after = client.get(f"{API}/bills/{manual['id']}", headers=admin).json()["data"]
    assert manual_after["status"] == "paid" and manual_after["amount_received"] == 150.0
    settled = [b for b in _comp_bills(client, admin, lease["id"]) if b["id"] != manual["id"]]
    # 参数赔偿排在欠缴之后，押金剩多少抵多少
    assert len(settled) == 1
    assert settled[0]["amount_received"] == round(min(200.0, max(0.0, 1000.0 - s["unpaid_total"])), 2)


@pytest.mark.usefixtures("frozen_day_0929")
def test_cancel_pending_refunds_prepaid_rent_as_overpaid(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 10, 15), date(2027, 10, 14),
                   deposit="800")
    _gen_a2(client, admin, "2026-10")
    rent = _rent_a2(client, admin, lease["id"], "2026-10")[0]
    pay_off(client, admin, rent["id"], "300")
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    rent_after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert rent_after["amount_due"] == 0.0 and rent_after["status"] == "paid", "合同未生效，已收租金全额退回"
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert refund["amount_due"] == 1100.0 and refund["detail"]["overpaid"] == 300.0
    assert refund["period"] == "2026-09", "退款单账期记在取消当月"
    inv = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
    assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]


@pytest.mark.usefixtures("frozen_day_0929")
def test_renew_deposit_increase_bills_difference(client, admin, base_data):
    a = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 10, 31), deposit="1000")
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-10-31", "deposit": "2000"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    deps = [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    assert [x["amount_due"] for x in deps] == [1000.0], "续约上调押金只就差额开单"
    assert deps[0]["due_date"] == "2026-11-01"
    pay_off(client, admin, deps[0]["id"], "1000")
    # 押金不变时不开单
    a2 = _lease_a2(client, admin, base_data["room1"], _tenant_a2(client, admin, "李四", "13800000002"),
                date(2026, 1, 1), date(2026, 10, 31))
    r = client.post(f"{API}/leases/{a2['id']}/renew", headers=admin, json={"end_date": "2027-10-31"})
    assert [x for x in bills_of(client, admin, r.json()["data"]["id"]) if x["type"] == "deposit"] == []


@pytest.mark.usefixtures("frozen_day_0929")
def test_renew_deposit_increase_settles_full_deposit(client, admin, base_data):
    """押金 1000 续成 2000 并补交差额后退租，应按 2000 结算（押金台账口径在 deposit_settlement）。"""
    a = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 10, 31), deposit="1000")
    b = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-10-31", "deposit": "2000"}).json()["data"]
    diff = next(x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit")
    pay_off(client, admin, diff["id"], "1000")
    detail = client.get(f"{API}/leases/{b['id']}", headers=admin).json()["data"]
    assert detail["deposit_paid"] == 2000.0, detail["deposit_paid"]
    with travel_to(date(2026, 11, 20)):
        s = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]
    assert s["deposit"] == 2000.0, s
