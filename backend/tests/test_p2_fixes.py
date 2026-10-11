"""2026-10-07 全面评审 P2「金额与业务」的后端部分。"""
from datetime import date
from decimal import Decimal

from conftest import deposit_bill_of, pay_off, travel_to
from tests.test_fix_round_f3 import (
    _generate,
    _invariants_ok,
    _pay,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.core.database import SessionLocal
from app.models.models import Bill, MeterReading

API = "/api/v1"


def _lease(client, admin, lease_id):
    return client.get(f"{API}/leases/{lease_id}", headers=admin).json()["data"]


# ---------------------------------------------------------------- A-06
@needs_frozen_today
def test_legacy_lease_without_deposit_bill_keeps_base_after_renewal_raise(client, admin, base_data):
    """押金账单出现之前签的老合同（押金 1000、名下没有押金单）续约上调到 1500，只开 500 差额单。
    以前前驱没有押金单就什么也不继承，押着 1500、退租只退 500。"""
    room = _room(client, admin, base_data, "Q101")
    a = _sign(client, admin, room, _tenant(client, admin, "老合同押金"), "2026-03-01", "2026-09-30", deposit="1000")
    db = SessionLocal()
    try:
        db.query(Bill).filter(Bill.lease_id == a["id"], Bill.type == "deposit").delete()
        db.commit()
    finally:
        db.close()
    assert _lease(client, admin, a["id"])["deposit_paid"] == 1000.0  # 整条链没有押金单：回退合同字段

    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-09-30", "deposit": "1500"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    diff = deposit_bill_of(client, admin, b["id"])
    assert diff["amount_due"] == 500.0
    pay_off(client, admin, diff["id"], 500)
    assert _lease(client, admin, b["id"])["deposit_paid"] == 1500.0


# ---------------------------------------------------------------- A-07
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


# ---------------------------------------------------------------- A-08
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


# ---------------------------------------------------------------- B-05
@needs_frozen_today
def test_manual_bill_after_checkout_carries_warning(client, admin, base_data):
    """退租结算后再开手工单：放行，但返回提示「不会从押金里扣」，前端据此警告。退租前开的不带提示。"""
    room = _room(client, admin, base_data, "Q104")
    a = _sign(client, admin, room, _tenant(client, admin, "退后开单"), "2026-09-01", "2027-08-31")
    body = {"lease_id": a["id"], "type": "compensation", "amount_due": "200", "due_date": "2026-09-29"}
    r = client.post(f"{API}/bills", headers=admin, json=body)
    assert r.status_code == 200 and "warning" not in r.json()["data"], r.text
    r = client.post(f"{API}/leases/{a['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-29", "compensation": "0"})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/bills", headers=admin, json=body)
    assert r.status_code == 200, r.text
    assert "不会从押金里扣" in r.json()["data"]["warning"]


# ---------------------------------------------------------------- C-10
@needs_frozen_today
def test_meter_sheet_marks_partial_month_segments(client, admin, base_data):
    """抄表页每段标出是否满月：月中入住、本月内到期的段不满月（前端据此不按整月人数预填水费），
    整月在租与到期待退租（人还住着）的段满月。"""
    full = _sign(client, admin, _room(client, admin, base_data, "Q105"), _tenant(client, admin, "满月"), "2026-08-01", "2027-07-31")
    mid = _sign(client, admin, _room(client, admin, base_data, "Q106"), _tenant(client, admin, "月中入住"), "2026-09-15", "2027-09-14")
    ending = _sign(client, admin, _room(client, admin, base_data, "Q107"), _tenant(client, admin, "月内到期"), "2026-03-01", "2026-10-20")
    rows = {r["lease_id"]: r for r in client.get(f"{API}/meter-readings/sheet", headers=admin,
                                                   params={"period": "2026-09"}).json()["data"]}
    assert rows[full["id"]]["water"]["partial_month"] is False
    assert rows[mid["id"]]["water"]["partial_month"] is True
    rows_oct = {r["lease_id"]: r for r in client.get(f"{API}/meter-readings/sheet", headers=admin,
                                                       params={"period": "2026-10"}).json()["data"]}
    assert rows_oct[ending["id"]]["water"]["partial_month"] is True


# ---------------------------------------------------------------- A-05
@needs_frozen_today
def test_checkout_merges_renewal_overpaid_into_refund(client, admin, base_data):
    """续约降租留下的多缴（7 月已收 950、新应收 900 → overpaid_out 50）：以前只写「需人工退还」，
    退租时也不并入退还，按系统数据结算这 50 就丢了。现在退租并入多缴（先抵欠缴、余下随押金退）。"""
    from tests.test_fix_round_g2 import _overstay_partial_then_renew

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


# ---------------------------------------------------------------- A-04
@needs_frozen_today
def test_water_update_during_bill_generation_lands_on_the_new_bill(client, admin, base_data):
    """出账进行中（已锁合同、读完水电金额，还没建单）时改已有的水费记录（1 人 15 → 2 人 30）：
    录入要等出账提交后再同步，承载单按 30 计。以前改记录不碰合同行（外键只在新增时检查父行），
    同步找不到承载单就返回，出账按旧金额 15 建单，差的 15 静默漏收。
    新增记录不受影响：插入时的外键检查本来就要等合同行锁（实测 data_lock_waits）。"""
    import threading
    import time

    from sqlalchemy.orm import sessionmaker

    from app.core.database import engine
    from app.domain.charges import Charges
    from app.models.models import Lease
    from app.services import meter_chain, water_fee
    from app.services.bill_service import create_bill

    room = _room(client, admin, base_data, "Q109")
    a = _sign(client, admin, room, _tenant(client, admin, "出账并发"), "2026-08-01", "2027-07-31")
    r = client.post(f"{API}/water-charges/batch", headers=admin,
                    json={"period": "2026-09", "items": [{"lease_id": a["id"], "adults": 1}]})
    assert r.status_code == 200 and r.json()["data"]["errors"] == [], r.text

    generator = sessionmaker(bind=engine)()
    result = {}
    try:
        # 与实际出账相同的锁序：先锁房间，再锁合同、读出水电金额（此刻水费 15）。
        meter_chain.lock_room(generator, room)
        lease = generator.query(Lease).filter(Lease.id == a["id"]).with_for_update().one()
        water = water_fee.utility_amounts(generator, [lease.id], "2026-09")[(lease.id, "water")]
        assert water == Decimal("15.00")

        def update_water():
            r = client.post(f"{API}/water-charges/batch", headers=admin,
                            json={"period": "2026-09", "items": [{"lease_id": a["id"], "adults": 2}]})
            result["status"], result["body"] = r.status_code, r.text

        worker = threading.Thread(target=update_water)
        worker.start()
        time.sleep(1.5)  # 改水费在出账读完金额之后、建单之前进来
        charges = Charges.single("rent", Decimal("1000"))
        charges.set("water", water)
        bill = create_bill(generator, lease, "rent", "2026-09", charges, date(2026, 9, 1), remark="月度账单")
        generator.flush()
        bill_id = bill.id
        generator.commit()
        worker.join(timeout=60)
    finally:
        generator.close()
    assert result.get("status") == 200 and '"errors":[]' in result["body"].replace(" ", ""), result
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert bill["detail"].get("water") == 30.0, bill
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- C-13（待退押金只看没退完的退还单）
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


def _generate_paid_month(client, admin, lease_id):
    """出 9 月账单并交清，退租时没有欠缴，押金全额进退还单。"""
    _generate(client, admin, "2026-09")
    sep = next(x for x in _rent_bills(client, admin, lease_id) if x["period"] == "2026-09")
    _pay(client, admin, sep["id"], sep["amount_due"])
