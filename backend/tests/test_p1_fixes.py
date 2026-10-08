"""2026-10-07 全面评审的后端 P1（.audit/full-review-2026-10-07/final.md）。

- A-01 到期月的租金不能取决于什么时候出账：到期待退租（expired、未退租）的合同人还住着，
  到期月也住到月底；续约收口后原合同回到按天折算，接续合同补出到期月剩下的天数
- A-02 抄表页要列出到期待退租的合同：超期占用的月份照样要录水费与电表
- A-03 退租结算读写账单要加行锁：与并发收款互斥，刚收到钱的单不能被作废
"""
import threading
import time
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import sessionmaker

from conftest import travel_to
from tests.test_fix_round_f3 import (
    _generate,
    _pay,
    _invariants_ok,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.core.database import engine
from app.models.models import Bill, PaymentRecord


def _rent(client, admin, lease_id, period):
    return next(b for b in _rent_bills(client, admin, lease_id) if b["period"] == period)


def _rent_line(bill):
    return next(line["amount"] for line in bill["charge_lines"] if line["code"] == "rent")


# ---------------------------------------------------------------- A-01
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
        assert _rent_line(_rent(client, admin, a["id"], "2026-08")) == 1500.0  # 8/1~8/15 共 15 天
    # 回到 9/29：合同已到期未退（expired），读时推进把到期月补成整月
    lease = client.get(f"/api/v1/leases/{a['id']}", headers=admin).json()["data"]
    assert lease["status"] == "expired"
    assert _rent_line(_rent(client, admin, a["id"], "2026-08")) == 3100.0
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
    assert _rent_line(_rent(client, admin, a["id"], "2026-08")) == 1500.0
    assert _rent_line(_rent(client, admin, b["id"], "2026-08")) == 1600.0  # 16 / 31 × 3100
    assert _generate(client, admin, "2026-08")["created_count"] == 0  # 再出一次也不重复
    _invariants_ok(client, admin)


def _overstay_expiry_month(client, admin, base_data, room_no, paid):
    """月租 3100、8/15 到期：8/1 出 8 月单（1500），到期后重算成 3100，再收 `paid`，之后补办续约。"""
    room = _room(client, admin, base_data, room_no, rent="3100")
    tenant = _tenant(client, admin, f"到期后续约{room_no}")
    with travel_to(date(2026, 8, 1)):
        a = _sign(client, admin, room, tenant, "2026-03-01", "2026-08-15", rent_price="3100")
        _generate(client, admin, "2026-08")
    aug = _rent(client, admin, a["id"], "2026-08")
    assert _rent_line(aug) == 3100.0
    if paid:
        _pay(client, admin, aug["id"], paid)
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-08-15"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    return _rent(client, admin, a["id"], "2026-08"), _rent(client, admin, b["id"], "2026-08")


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
def test_successor_checkout_overpaid_offset_not_swallowed_by_renewal_carry(client, admin, base_data):
    """续约时只转抵了 500 到接续合同 8 月单（还欠 1100）；接续合同 9 月交满后 9/10 退租，退租多缴要再抵这张 8 月单。
    转抵流水的幂等键不能和退租抵扣同键，否则后一笔被当成重复请求静默跳过（独立复核第二轮发现）。"""
    _a_aug, b_aug = _overstay_expiry_month(client, admin, base_data, "P110", paid=2000)
    assert (b_aug["amount_received"], b_aug["status"]) == (500.0, "partial")
    b_id = b_aug["lease_id"]
    _generate(client, admin, "2026-09")
    sep = _rent(client, admin, b_id, "2026-09")
    _pay(client, admin, sep["id"], sep["amount_due"])
    r = client.post(f"/api/v1/leases/{b_id}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-10", "compensation": "0"})
    assert r.status_code == 200, r.text
    aug_after = next(x for x in client.get("/api/v1/bills", headers=admin, params={"lease_id": b_id, "page_size": 100})
                     .json()["data"]["items"] if x["id"] == b_aug["id"])
    assert (aug_after["amount_received"], aug_after["status"]) == (1600.0, "paid"), aug_after
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- A-02
@needs_frozen_today
def test_meter_sheet_lists_expired_overstay_lease(client, admin, base_data):
    """8/15 到期未退的合同在 9 月、10 月仍占用房间：抄表页要有这一行，否则超期月的水费永远漏收。"""
    room = _room(client, admin, base_data, "P103")
    a = _sign(client, admin, room, _tenant(client, admin, "超期抄表"), "2026-03-01", "2026-08-15")
    assert a["status"] == "expired"
    for period in ("2026-09", "2026-10"):
        rows = client.get("/api/v1/meter-readings/sheet", headers=admin, params={"period": period}).json()["data"]
        assert a["id"] in {row["lease_id"] for row in rows}, period


# ---------------------------------------------------------------- A-03
@needs_frozen_today
def test_checkout_waits_for_concurrent_payment_and_keeps_paid_money(client, admin, base_data):
    """退租结算与收款并发：收款方已锁住当期租金单、记了 500 还没提交。结算必须等它提交后再判断，
    不能按旧的「未收」把这张单作废（钱挂在作废单上），再从押金里重收一遍。"""
    room = _room(client, admin, base_data, "P104")
    a = _sign(client, admin, room, _tenant(client, admin, "并发退租"), "2026-09-01", "2027-08-31")
    _generate(client, admin, "2026-09")
    bill_id = _rent(client, admin, a["id"], "2026-09")["id"]

    payer = sessionmaker(bind=engine)()
    result = {}
    try:
        bill = payer.query(Bill).filter(Bill.id == bill_id).with_for_update().one()
        bill.amount_received = Decimal("500")
        bill.status = "partial"
        bill.paid_at = datetime(2026, 9, 29, 10, 0)
        payer.add(PaymentRecord(bill_id=bill_id, amount=Decimal("500"), pay_method="cash", direction="in",
                                paid_at=datetime(2026, 9, 29, 10, 0), operator_id=1))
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


# ---------------------------------------------------------------- C-02（后端下发的可调标记）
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


# ---------------------------------------------------------------- C-03（预览带出本月水费与来源）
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
