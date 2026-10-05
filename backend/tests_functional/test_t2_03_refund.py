"""T2-03：押金退还（POST /bills/{id}/refund）功能测试。

每个用例自己造一份「9/1 起租、押金 1000、9 月租金整月已收 1000、9/10 退租」的合同：
  当月住 10 天：折算 1000×10÷30 = 333.33；多缴 = 1000 − 333.33 = 666.67；
  应退 = 押金 1000 + 多缴 666.67 = 1666.67（退款单 detail.overpaid = 666.67）。
占用：自建房间 T2-*，不动清单场景。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, conservation_basic, d2, flows, new_lease, one_bill, race, ukey, q,
)

REFUND_TOTAL = D("1666.67")
OVERPAID = D("666.67")
DEPOSIT = D("1000.00")


def make_refund_case(api: Api, prefix="T2R"):
    lease = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=prefix)
    lid = lease["id"]
    api.pay_ok(one_bill(api, lid, "deposit")["id"], "1000.00")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, lid, "rent", "2026-09")["id"], "1000.00")
    res = api.checkout_ok(lid, date(2026, 9, 10))
    assert (d2(res["overpaid"]), d2(res["refund"]), d2(res["unpaid_total"]), d2(res["prorated_rent"]), res["occupied_days"]) == (
        OVERPAID, REFUND_TOTAL, D("0"), D("333.33"), 10), res
    ref = one_bill(api, lid, "deposit_refund")
    assert d2(ref["amount_due"]) == REFUND_TOTAL and d2((ref["detail"] or {}).get("overpaid")) == OVERPAID
    return lease, ref


def _split(over, due, amount):
    """独立实现：多缴按 已退÷应退 的比例从已退里拆出（不超过多缴本身与已退额）。"""
    return min(over * amount / due, over, amount)


# ---------------------------------------------------------------- 退款基本流程
def test_full_refund_default_amount_and_status(api):
    lease, ref = make_refund_case(api)
    before = api.ledger()
    r = api.data(api.refund(ref["id"]))
    assert d2(r["payment"]["amount"]) == REFUND_TOTAL and r["payment"]["voucher_no"].startswith("TK")
    assert r["bill"]["status"] == "paid" and d2(r["bill"]["amount_received"]) == REFUND_TOTAL
    fl = flows(api, ref["id"])
    assert [(f["direction"], d2(f["amount"])) for f in fl] == [("out", REFUND_TOTAL)]
    after = api.ledger()
    # 台账：已退(押金部分) +1000.00，已退(多缴) +666.67，待退清零
    assert d2(after["refunded"]) - d2(before["refunded"]) == DEPOSIT
    assert d2(after["refunded_overpaid"]) - d2(before["refunded_overpaid"]) == OVERPAID
    assert d2(after["pending_refund"]) - d2(before["pending_refund"]) == D("-1000.00")
    assert d2(after["pending_overpaid"]) - d2(before["pending_overpaid"]) == D("-666.67")
    # 再退一次：已退还完毕
    r2 = api.refund(ref["id"], "1.00")
    assert r2.status_code == 400 and r2.json()["error"] == "bill_settled" and "已退还完毕" in r2.json()["message"]
    conservation_basic(api, [lease["id"]])
    assert_invariants_green(api, "全额退款后")


def test_partial_refunds_and_ledger_split_by_ratio(api):
    """分 3 次退 500 / 700 / 余额：每次都核对 状态、已收、台账里押金/多缴的拆分（按比例，独立手算）。"""
    lease, ref = make_refund_case(api)
    base = api.ledger()
    paid = D("0")
    for amount in (D("500.00"), D("700.00")):
        r = api.data(api.refund(ref["id"], str(amount)))
        paid += amount
        assert r["bill"]["status"] == "partial" and d2(r["bill"]["amount_received"]) == paid
        led = api.ledger()
        over_recv = q(_split(OVERPAID, REFUND_TOTAL, paid))
        # 台账按单逐单舍入到分再求和（G3，T2u 待确认 7）：全局增量 == 本单按分舍入的拆分，精确相等
        # （以前全部退款单的未舍入比例先求和再舍入，库里别的部分退款单带小数尾巴时差 1 分）
        assert d2(led["refunded_overpaid"]) - d2(base["refunded_overpaid"]) == over_recv, (paid, led)
        assert d2(led["refunded"]) - d2(base["refunded"]) == paid - over_recv, led
        pend = REFUND_TOTAL - paid
        over_pend = q(min(OVERPAID * pend / REFUND_TOTAL, pend))
        assert d2(led["pending_overpaid"]) - d2(base["pending_overpaid"]) == over_pend - OVERPAID, led
        assert d2(led["pending_refund"]) - d2(base["pending_refund"]) == (pend - over_pend) - DEPOSIT, led
    # 超退 1 分
    r = api.refund(ref["id"], "466.68")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining" and "466.67" in r.json()["message"]
    assert d2(api.bill(ref["id"])["amount_received"]) == D("1200.00")
    # 余额一次退清（缺省金额）
    r = api.data(api.refund(ref["id"]))
    assert d2(r["payment"]["amount"]) == D("466.67") and r["bill"]["status"] == "paid"
    led = api.ledger()
    assert d2(led["refunded_overpaid"]) - d2(base["refunded_overpaid"]) == OVERPAID
    assert d2(led["refunded"]) - d2(base["refunded"]) == DEPOSIT
    assert [d2(f["amount"]) for f in flows(api, ref["id"])] == [D("500.00"), D("700.00"), D("466.67")]
    conservation_basic(api, [lease["id"]])
    assert_invariants_green(api, "分次退款后")


def test_cash_conservation_after_full_refund(api):
    """现金守恒：租客付进 押金1000 + 租金1000 = 2000；退回 1666.67；房东净得 333.33 = 住 10 天的折算租金。"""
    lease, ref = make_refund_case(api)
    api.data(api.refund(ref["id"], "1000.00"))
    api.data(api.refund(ref["id"]))
    from t2_util import real_cash
    p, r = real_cash(api, [lease["id"]])
    assert (p, r) == (D("2000.00"), D("1666.67")) and p - r == D("333.33")


def test_refund_replay_after_fully_refunded_returns_original(api):
    """客户端超时重试：全额退完后用同一个幂等键重放，应返回原流水而不是「已退还完毕」，也不再出钱。"""
    lease, ref = make_refund_case(api)
    k = ukey("T2-REF-R")
    r1 = api.data(api.refund(ref["id"], idempotency_key=k))
    r2 = api.refund(ref["id"], idempotency_key=k)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["payment"]["voucher_no"] == r1["payment"]["voucher_no"]
    assert len(flows(api, ref["id"])) == 1


def test_refund_amount_validation(api):
    lease, ref = make_refund_case(api)
    for amt, codes in (("0", (422,)), ("-100.00", (422,)), ("abc", (422,)), ("100000000.00", (422,)), ("1666.68", (400,)), ("99999999.99", (400,))):
        r = api.refund(ref["id"], amt)
        assert r.status_code in codes, f"{amt}: {r.status_code} {r.text}"
        assert r.status_code != 500
    assert d2(api.bill(ref["id"])["amount_received"]) == D("0.00") and flows(api, ref["id"]) == []
    # 方式非法
    for m in ("deposit", "paypal", ""):
        assert api.refund(ref["id"], "10.00", m).status_code == 422
    # 多位小数：按 HALF_UP 到分入账（与收款同口径）
    r = api.data(api.refund(ref["id"], "10.005"))
    assert d2(r["payment"]["amount"]) == D("10.01")
    # 0.004 舍入成 0 → 400
    r = api.refund(ref["id"], "0.004")
    assert r.status_code == 400 and r.json()["error"] == "pay_amount_invalid"


def test_refund_on_non_refund_bills_rejected(api):
    lease, ref = make_refund_case(api)
    rent = one_bill(api, lease["id"], "rent", "2026-09")
    dep = one_bill(api, lease["id"], "deposit")
    for b in (rent, dep):
        r = api.refund(b["id"], "1.00")
        assert r.status_code == 400 and r.json()["error"] == "not_a_refund_bill", (b["type"], r.text)
    assert d2(api.bill(rent["id"])["amount_received"]) == D("1000.00")
    assert d2(api.bill(dep["id"])["amount_received"]) == D("1000.00")


def test_refund_bill_cannot_be_voided(api):
    """决定 B（G3）：押金退还单一律不能作废（BUG-NEW-02）→ 400 refund_bill_void_forbidden；之后照常可退款。"""
    lease, ref = make_refund_case(api)
    r = api.post(f"/bills/{ref['id']}/void")
    assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden", r.text
    assert api.data(api.refund(ref["id"], "10.00"))["bill"]["status"] == "partial"


def test_void_refund_bill_with_payment_rejected(api):
    lease, ref = make_refund_case(api)
    api.data(api.refund(ref["id"], "100.00"))
    r = api.post(f"/bills/{ref['id']}/void")
    assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden"


def test_staff_cannot_refund_nor_edit_refund_amount(api, sapi):
    """ADR-0007：退款与改退款单/押金单金额仅管理员。"""
    lease, ref = make_refund_case(api)
    r = sapi.refund(ref["id"], "100.00")
    assert r.status_code == 403 and r.json()["error"] == "admin_required"
    r = sapi.refund(ref["id"])
    assert r.status_code == 403
    r = sapi.put(f"/bills/{ref['id']}", {"amount_due": "9999.00"})
    assert r.status_code == 403 and r.json()["error"] == "admin_required"
    dep = one_bill(api, lease["id"], "deposit")
    # 已收的押金单先被「只有未收款账单可修改」挡下（400），仍是被拒
    assert sapi.put(f"/bills/{dep['id']}", {"amount_due": "1.00"}).status_code in (400, 403)
    b = api.bill(ref["id"])
    assert d2(b["amount_due"]) == REFUND_TOTAL and d2(b["amount_received"]) == D("0.00")
    # 改应缴日/备注不动钱，房管员可以改
    r = sapi.put(f"/bills/{ref['id']}", {"due_date": "2026-10-05", "remark": "房管员改日期"})
    assert r.status_code == 200, r.text
    b = api.bill(ref["id"])
    assert b["due_date"] == "2026-10-05" and d2(b["amount_due"]) == REFUND_TOTAL


def test_admin_can_lower_unpaid_refund_amount_and_refund_only_new_amount(api):
    """ADR-0007 补充：管理员可以改未退款单金额（退租后发现损坏再扣一笔）。改完只能退新金额。"""
    lease, ref = make_refund_case(api)
    r = api.put(f"/bills/{ref['id']}", {"amount_due": "1500.00"})
    assert r.status_code == 200, r.text
    # D4：改低 166.67 → 开「退租后追加扣款」单 166.67，押金部分（1666.67 − 多缴 666.67 = 1000）够扣，全部押金抵扣
    ded = r.json()["data"]["deduction_bill"]
    assert ded is not None and d2(ded["amount"]) == D("166.67"), r.text
    db_ = api.bill(ded["bill_id"])
    assert (db_["type"], db_["status"], d2(db_["amount_received"]), db_["period"], db_["due_date"]) == (
        "compensation", "paid", D("166.67"), "2026-09", "2026-09-29")
    nb = api.bill(ref["id"])
    assert d2(nb["amount_due"]) == D("1500.00") and d2(nb["detail"]["overpaid"]) == OVERPAID
    assert sum(d2(l["amount"]) for l in nb["charge_lines"]) == D("1500.00")
    r = api.refund(ref["id"], "1500.01")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining"
    api.data(api.refund(ref["id"]))
    assert d2(api.bill(ref["id"])["amount_received"]) == D("1500.00")
    assert_invariants_green(api, "改退款单金额后退款")


def test_refund_idempotency(api):
    lease, ref = make_refund_case(api)
    k = ukey("T2-REF-A")
    r1 = api.data(api.refund(ref["id"], "300.00", idempotency_key=k))
    r2 = api.data(api.refund(ref["id"], "300.00", idempotency_key=k))
    assert r2.get("duplicated") is True and r2["payment"]["voucher_no"] == r1["payment"]["voucher_no"]
    assert d2(api.bill(ref["id"])["amount_received"]) == D("300.00") and len(flows(api, ref["id"])) == 1
    # 同键不同金额：不得二次出钱
    r3 = api.refund(ref["id"], "400.00", idempotency_key=k)
    assert r3.status_code in (200, 409)
    assert d2(api.bill(ref["id"])["amount_received"]) == D("300.00")
    # 同键用在别的退款单 → 409
    lease2, ref2 = make_refund_case(api)
    r4 = api.refund(ref2["id"], "10.00", idempotency_key=k)
    assert r4.status_code == 409 and r4.json()["error"] == "idempotency_key_conflict"
    assert d2(api.bill(ref2["id"])["amount_received"]) == D("0.00")
    # 退款与收款的幂等键空间是同一个：用收款的键去退款也冲突
    rent = one_bill(api, lease2["id"], "rent", "2026-09")
    assert api.refund(rent["id"], "1.00", idempotency_key=ukey("T2-REF-B")).status_code == 400


def test_refund_empty_string_idempotency_key(api):
    """U-21（上一轮 BUG-01，已修）：退款同样「空串 / 纯空白键 = 没带键」：两笔 10 元都出账，不 500。"""
    lease, ref = make_refund_case(api)
    r1 = api.refund(ref["id"], "10.00", idempotency_key="")
    r2 = api.refund(ref["id"], "10.00", idempotency_key="  ")
    assert (r1.status_code, r2.status_code) == (200, 200), (r1.text, r2.text)
    assert d2(api.bill(ref["id"])["amount_received"]) == D("20.00") and len(flows(api, ref["id"])) == 2


def test_concurrent_full_refunds_pay_out_once(api):
    lease, ref = make_refund_case(api)
    res = race(6, lambda i: api.refund(ref["id"], idempotency_key=ukey(f"T2-REFRACE-{ref['id']}-{i}")))
    codes = sorted(r.status_code for r in res)
    assert codes == [200] + [400] * 5, codes
    b = api.bill(ref["id"])
    assert d2(b["amount_received"]) == REFUND_TOTAL and len(b["payments"]) == 1, "并发退款只能出钱一次"
    assert_invariants_green(api, "并发退款")


def test_concurrent_partial_refunds_never_exceed_due(api):
    lease, ref = make_refund_case(api)
    res = race(8, lambda i: api.refund(ref["id"], "500.00"))
    ok_n = sum(r.status_code == 200 for r in res)
    assert ok_n == 3, [r.status_code for r in res]  # 3×500=1500 ≤ 1666.67，第 4 个 500 > 166.67
    b = api.bill(ref["id"])
    assert d2(b["amount_received"]) == D("1500.00")
    assert_invariants_green(api, "并发分次退款")


def test_refund_vs_pay_same_bill_direction_rules(api):
    """方向规则：退款单只能 refund，收款单只能 pay；两条路径互不串。"""
    lease, ref = make_refund_case(api)
    assert api.pay(ref["id"], "1.00").status_code == 400
    assert api.refund(one_bill(api, lease["id"], "rent", "2026-09")["id"], "1.00").status_code == 400
    assert flows(api, ref["id"]) == []


def test_refund_bill_never_overdue_even_if_due_date_in_past(api):
    """退款单是房东欠租客的，不存在「逾期」：应缴日改到很久以前也不进逾期列表与金额。"""
    lease, ref = make_refund_case(api)
    r = api.put(f"/bills/{ref['id']}", {"due_date": "2026-01-01"})
    assert r.status_code == 200
    before = api.dash()["kpi"]["overdue_count"]
    b = api.bill(ref["id"])
    assert b["effective_status"] != "overdue"
    rows = api.data(api.get("/bills", status="overdue", lease_id=lease["id"], page_size=50))["items"]
    assert rows == []
    assert before >= 0


def test_refund_response_matches_bill_and_log(api):
    lease, ref = make_refund_case(api)
    r = api.data(api.refund(ref["id"], "123.45", "bank", remark="退到工行卡", paid_at="2026-09-12T10:00:00"))
    assert r["payment"]["remark"] == "退到工行卡"
    f = flows(api, ref["id"])[0]
    assert f["pay_method"] == "bank" and f["paid_at"] == "2026-09-12 10:00:00" and f["direction"] == "out"


def test_refund_end_state_global(api):
    assert_invariants_green(api, "退款用例结束")
