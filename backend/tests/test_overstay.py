"""超期占用：到期月重算、续约承接改挂与拆分到期月（所有者 `services/overstay`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date
from decimal import Decimal

import pytest

from conftest import bills_of, deposit_bill_of, pay_off, travel_to
from tests.lease_helpers import (
    _generate,
    _invariants_ok,
    _overstay_partial_then_renew,
    _overstay_then_renew,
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
from app.models.models import MeterReading

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _rent_line(bill):
    return next(line["amount"] for line in bill["charge_lines"] if line["code"] == "rent")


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


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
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


@needs_frozen_today
def test_overstay_renew_rent_cut_below_partial_received_records_overpaid(client, admin, base_data):
    """7 月原应收 1000、已收 950，续约降到 900：不 floor（ADR-0005）——应收 900、结清，
    多缴 950 − 900 = 50.00 记 overpaid_out，备注写「续约降租后多缴 50.00，退租结算时随押金退还或抵欠缴」（A-05）。"""
    _a, b, got = _overstay_partial_then_renew(client, admin, base_data, "950", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["amount_received"], jul["status"]) == (900.0, 950.0, "paid")
    assert jul["detail"]["rent"] == 900.0 and jul["detail"]["overpaid_out"] == 50.0
    assert "续约降租后多缴 50.00，退租结算时随押金退还或抵欠缴" in jul["remark"]
    assert "低于已收" not in jul["remark"]  # 不再是「金额未改」那条备注
    # 已结清：不进欠缴与逾期
    detail = client.get(f"/api/v1/leases/{b['id']}", headers=admin).json()["data"]
    assert detail["unpaid_amount"] == 900.0 + 900.0  # 只剩 8、9 月各 900
    # 账期口径实收 least(950, 900) = 900，经营已收不超过经营应收
    summary = client.get("/api/v1/bills", headers=admin, params={
        "lease_id": b["id"], "period": "2026-07"}).json()["data"]["summary"]
    assert (summary["income_due"], summary["income_received"], summary["income_remaining"]) == (900.0, 900.0, 0.0)
    # 自检：未退租合同「已收 > 应收」只在超出额 ≤ overpaid_out 时放行
    _invariants_ok(client, admin)


@needs_frozen_today
def test_overstay_renew_rent_cut_not_below_partial_received_just_reprices(client, admin, base_data):
    """7 月已收 850 ≤ 新应收 900：正常改额、仍部分收款（欠 50），不记多缴。"""
    _a, _b, got = _overstay_partial_then_renew(client, admin, base_data, "850", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["amount_received"], jul["status"]) == (900.0, 850.0, "partial")
    assert "overpaid_out" not in (jul["detail"] or {})
    _invariants_ok(client, admin)


@needs_frozen_today
def test_overstay_renew_rent_cut_equal_to_partial_received_settles(client, admin, base_data):
    """已收 900 = 新应收 900：改额后结清，没有多缴。"""
    _a, _b, got = _overstay_partial_then_renew(client, admin, base_data, "900", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["status"]) == (900.0, "paid")
    assert "overpaid_out" not in (jul["detail"] or {})
    _invariants_ok(client, admin)


@needs_frozen_today
def test_expiry_month_rent_does_not_depend_on_when_bills_were_generated(client, admin, base_data):
    """月租 3100、8/15 到期未退：8/1 按时出账是 1500（那时还在租期内），到期之后应补到整月 3100，
    与「退租后才补出」得到的 3100 一致。以前 8/16~8/31 白住。"""
    room = _room(client, admin, base_data, "P101", rent="3100")
    tenant = _tenant(client, admin, "到期月")
    with travel_to(date(2026, 8, 1)):
        a = _sign(client, admin, room, tenant, "2026-03-01", "2026-08-15", rent_price="3100")
        assert a["status"] == "active"
        _generate(client, admin, "2026-08")
        assert _rent_line(_rent_p1(client, admin, a["id"], "2026-08")) == 1500.0  # 8/1~8/15 共 15 天
    # 回到 9/29：合同已到期未退（expired），读时推进把到期月补成整月
    lease = client.get(f"/api/v1/leases/{a['id']}", headers=admin).json()["data"]
    assert lease["status"] == "expired"
    assert _rent_line(_rent_p1(client, admin, a["id"], "2026-08")) == 3100.0
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renewal_after_overstay_splits_expiry_month_between_leases(client, admin, base_data):
    """到期未退后补办续约：接续合同从 8/16 起算。原合同到期月回到按天折算（1500），
    接续合同补出 8/16~8/31（1600），8 月合计仍是整月 3100，不重收也不漏收。"""
    room = _room(client, admin, base_data, "P102", rent="3100")
    tenant = _tenant(client, admin, "到期后续约")
    with travel_to(date(2026, 8, 1)):
        a = _sign(client, admin, room, tenant, "2026-03-01", "2026-08-15", rent_price="3100")
        _generate(client, admin, "2026-08")
    assert client.get(f"/api/v1/leases/{a['id']}", headers=admin).json()["data"]["status"] == "expired"
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-08-15"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    assert b["start_date"] == "2026-08-16"
    assert _rent_line(_rent_p1(client, admin, a["id"], "2026-08")) == 1500.0
    assert _rent_line(_rent_p1(client, admin, b["id"], "2026-08")) == 1600.0  # 16 / 31 × 3100
    assert _generate(client, admin, "2026-08")["created_count"] == 0  # 再出一次也不重复
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renewal_after_paid_expiry_month_does_not_charge_successor_days_twice(client, admin, base_data):
    """到期月已按 3100 交清再续约：原单回到 1500，多收的 1600 转抵接续合同的 8 月单，那张单直接结清。
    以前原单「已结清金额不动」、接续合同又开一张 1600，8/16~8/31 收两次（独立复核发现）。"""
    a_aug, b_aug = _overstay_expiry_month(client, admin, base_data, "P107", paid=3100)
    assert (a_aug["amount_due"], a_aug["amount_received"]) == (1500.0, 3100.0)
    assert a_aug["detail"]["overpaid_out"] == 0.0  # 1600 全部转抵掉了，没有待退的多缴
    assert (b_aug["amount_due"], b_aug["amount_received"], b_aug["status"]) == (1600.0, 1600.0, "paid")
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renewal_after_partially_paid_expiry_month_moves_only_the_excess(client, admin, base_data):
    """到期月只交了 2000 再续约：原合同那一份 1500 收清，超出的 500 转抵接续合同，接续合同还欠 1100。"""
    a_aug, b_aug = _overstay_expiry_month(client, admin, base_data, "P108", paid=2000)
    assert (a_aug["amount_due"], a_aug["amount_received"], a_aug["status"]) == (1500.0, 2000.0, "paid")
    assert (b_aug["amount_due"], b_aug["amount_received"], b_aug["status"]) == (1600.0, 500.0, "partial")
    _invariants_ok(client, admin)


@needs_frozen_today
def test_renewal_after_expiry_month_paid_below_own_share_keeps_both_bills_open(client, admin, base_data):
    """只交了 1000（不到原合同那一份 1500）：没有多缴可转，原单部分收款欠 500，接续合同 1600 未收。"""
    a_aug, b_aug = _overstay_expiry_month(client, admin, base_data, "P109", paid=1000)
    assert (a_aug["amount_due"], a_aug["amount_received"], a_aug["status"]) == (1500.0, 1000.0, "partial")
    assert (b_aug["amount_due"], b_aug["amount_received"], b_aug["status"]) == (1600.0, 0.0, "unpaid")
    _invariants_ok(client, admin)


@needs_frozen_today
def test_successor_checkout_refunds_unused_carry_remainder(client, admin, base_data):
    """到期月按 3100 交清后续约降到月租 2000：接续合同 8/16~8/31 只要 1032.26，转抵后原单还剩
    1600 − 1032.26 = 567.74 多缴。接续合同退租时这笔并入退还，而不是停在已收口的原合同上。"""
    room = _room(client, admin, base_data, "Q108", rent="3100")
    with travel_to(date(2026, 8, 1)):
        a = _sign(client, admin, room, _tenant(client, admin, "转抵余额"), "2026-03-01", "2026-08-15", rent_price="3100")
        _generate(client, admin, "2026-08")
    a_aug = next(x for x in _rent_bills(client, admin, a["id"]) if x["period"] == "2026-08")
    _pay(client, admin, a_aug["id"], 3100)
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-08-15", "rent_price": "2000"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    a_aug = next(x for x in _rent_bills(client, admin, a["id"]) if x["period"] == "2026-08")
    assert a_aug["detail"]["overpaid_out"] == 567.74
    r = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin, params={"dry_run": "true"},
                    json={"checkout_date": "2026-08-31", "compensation": "0"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["overpaid"] >= 567.74

    old_bill = client.get(f"{API}/bills/{a_aug['id']}", headers=admin).json()["data"]
    source = next(payment["id"] for payment in old_bill["payments"] if payment["direction"] == "in")
    refund = client.post(f"{API}/bills/{a_aug['id']}/payments/{source}/refund", headers=admin, json={
        "amount": "100", "pay_method": "cash", "effect": "restore_due", "idempotency_key": "refund-carry-remainder",
    })
    assert refund.status_code == 200, refund.text
    adjusted = client.get(f"{API}/bills/{a_aug['id']}", headers=admin).json()["data"]
    assert adjusted["detail"]["overpaid_out"] == 467.74
    preview = client.post(f"{API}/leases/{b['id']}/checkout", headers=admin, params={"dry_run": "true"},
                          json={"checkout_date": "2026-08-31", "compensation": "0"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["overpaid"] == r.json()["data"]["overpaid"] - 100


@pytest.mark.usefixtures("frozen_day_0929")
def test_overstay_months_billed_full_and_checkout_month_prorated(client, admin, base_data):
    lease = _lease(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 3, 1), date(2026, 6, 30))
    assert lease["status"] == "expired"
    for p in ("2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"):
        _gen(client, admin, p)
    rent = {b["period"]: b["amount_due"] for b in _rent_a2(client, admin, lease["id"])}
    assert rent == {p: 1000.0 for p in ("2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09")}, rent
    jul = _rent_a2(client, admin, lease["id"], "2026-07")[0]
    assert "超期占用" in jul["remark"]

    s = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-15", "compensation": "0"}).json()["data"]
    assert s["prorated_rent"] == 500.0
    sep = _rent_a2(client, admin, lease["id"], "2026-09")
    assert [b["amount_due"] for b in sep] == [500.0], "9 月由退租结算按天收（超期整月单被作废重开）"
    assert {b["period"] for b in _rent_a2(client, admin, lease["id"])} >= {"2026-07", "2026-08"}
    # 退租后再出一遍：不重复
    assert _gen(client, admin, "2026-09")["created_count"] == 0
    assert _gen(client, admin, "2026-08")["created_count"] == 0
