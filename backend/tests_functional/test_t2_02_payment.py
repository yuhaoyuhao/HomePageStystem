"""T2-02：收款（POST /bills/{id}/pay）功能测试。

不动清单里的场景合同，全部用自己新建的房间 T2-xxxx / 租客 / 合同 + 手工单（type=other/compensation）。
手工单应缴日取 2026-09-29（=今天，不逾期），避免污染逾期汇总。
期望值全部手算：部分/分次/刚好结清/超额/非法金额/幂等/并发/权限。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, conservation_basic, d2, flows, new_lease, race, one_bill, ukey,
)

DUE = date(2026, 9, 29)


@pytest.fixture(scope="module")
def lease(api):
    return new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="0", electric_deposit="0")


@pytest.fixture(scope="module")
def mk(api, lease):
    """造一张手工「其他」单，返回 bill dict。"""
    def make(amount="1000.00", type_="other", due=DUE, period="2026-09"):
        return api.manual_bill(lease["id"], amount, due, type_=type_, period=period)
    return make


def _state(api, bill_id):
    b = api.bill(bill_id)
    return d2(b["amount_due"]), d2(b["amount_received"]), b["status"], b["payments"]


# ---------------------------------------------------------------- 基本：部分 / 分次 / 刚好 / 超额
def test_partial_then_settle_in_two_payments(api, mk):
    b = mk("1000.00")
    r = api.pay_ok(b["id"], "300.00")
    assert d2(r["bill"]["amount_received"]) == D("300.00") and r["bill"]["status"] == "partial"
    assert r["bill"]["paid_at"] is None
    assert d2(r["payment"]["amount"]) == D("300.00")
    assert r["payment"]["voucher_no"].startswith("SJ")
    r2 = api.pay_ok(b["id"], "700.00", "wechat")
    assert d2(r2["bill"]["amount_received"]) == D("1000.00") and r2["bill"]["status"] == "paid"
    assert r2["bill"]["paid_at"] is not None
    due, recv, st, fl = _state(api, b["id"])
    assert (due, recv, st) == (D("1000.00"), D("1000.00"), "paid")
    assert [d2(f["amount"]) for f in fl] == [D("300.00"), D("700.00")] and all(f["direction"] == "in" for f in fl)
    assert len({f["voucher_no"] for f in fl}) == 2, "凭证号不得重复"


def test_exact_settle_one_cent_and_many_small_payments(api, mk):
    """1 分钱 + 999.99 刚好结清；再累计 10 笔 0.01 到刚好（精度不丢）。"""
    b = mk("1000.00")
    api.pay_ok(b["id"], "0.01")
    assert _state(api, b["id"])[:3] == (D("1000.00"), D("0.01"), "partial")
    api.pay_ok(b["id"], "999.99")
    assert _state(api, b["id"])[:3] == (D("1000.00"), D("1000.00"), "paid")
    b2 = mk("0.10")
    for _ in range(10):
        api.pay_ok(b2["id"], "0.01")
    assert _state(api, b2["id"])[:3] == (D("0.10"), D("0.10"), "paid"), "10 笔 0.01 累计应刚好 0.10（float 累加会差 1e-17）"
    # 33.33 + 33.33 + 33.34 = 100.00
    b3 = mk("100.00")
    for amt in ("33.33", "33.33", "33.34"):
        api.pay_ok(b3["id"], amt)
    assert _state(api, b3["id"])[:3] == (D("100.00"), D("100.00"), "paid")


def test_overpay_by_one_cent_rejected_and_nothing_booked(api, mk):
    b = mk("1000.00")
    r = api.pay(b["id"], "1000.01")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining", r.text
    assert "1000.00" in r.json()["message"]
    assert _state(api, b["id"])[1:3] == (D("0.00"), "unpaid") and _state(api, b["id"])[3] == []
    # 先收 600 再收 400.01 → 拒；再收 400.00 → 结清
    api.pay_ok(b["id"], "600.00")
    r = api.pay(b["id"], "400.01")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining"
    assert "400.00" in r.json()["message"]
    assert _state(api, b["id"])[1] == D("600.00")
    api.pay_ok(b["id"], "400.00")
    assert _state(api, b["id"])[2] == "paid"


def test_pay_on_settled_bill_rejected(api, mk):
    b = mk("50.00")
    api.pay_ok(b["id"], "50.00")
    r = api.pay(b["id"], "0.01")
    assert r.status_code == 400 and r.json()["error"] == "bill_settled", r.text
    assert len(_state(api, b["id"])[3]) == 1


def test_pay_on_voided_bill_rejected(api, mk):
    b = mk("80.00")
    assert api.post(f"/bills/{b['id']}/void").status_code == 200
    r = api.pay(b["id"], "10.00")
    assert r.status_code == 400 and r.json()["error"] == "bill_already_voided", r.text
    assert _state(api, b["id"])[1:3] == (D("0.00"), "voided")


def test_pay_on_refund_bill_goes_through_refund_only(api):
    """退款单不能走收款接口（SC-48 的退款单：已退 1000 待退 125，用 pay 必须被拒，且不改已退）。"""
    from conftest import TODAY  # noqa: F401
    leases = api.data(api.get("/leases", keyword="SC-48", page_size=5))["items"]
    lid = [l for l in leases if l["room_no"] == "SC-48"][0]["id"]
    ref = [b for b in api.bills(lid) if b["type"] == "deposit_refund"][0]
    r = api.pay(ref["id"], "10.00")
    assert r.status_code == 400 and r.json()["error"] == "payment_use_refund", r.text
    assert d2(api.bill(ref["id"])["amount_received"]) == D("1000.00")


def test_pay_deposit_bill_allowed(api):
    """押金单走收款接口（收押金）：收完状态 paid，合同 deposit_paid 随之变化。"""
    lease = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="300")
    dep = one_bill(api, lease["id"], "deposit", line="deposit")
    ele = one_bill(api, lease["id"], "deposit", line="electric_deposit")
    assert d2(dep["amount_due"]) == D("1000.00") and d2(ele["amount_due"]) == D("300.00")
    assert api.lease(lease["id"])["deposit_total_paid"] == 0
    api.pay_ok(dep["id"], "400.00")
    d = api.lease(lease["id"])
    assert (d2(d["deposit_paid"]), d2(d["electric_deposit_paid"]), d2(d["deposit_total_paid"])) == (D("400.00"), D("0.00"), D("400.00"))
    api.pay_ok(ele["id"], "300.00")
    api.pay_ok(dep["id"], "600.00")
    d = api.lease(lease["id"])
    assert (d2(d["deposit_paid"]), d2(d["electric_deposit_paid"]), d2(d["deposit_total_paid"])) == (D("1000.00"), D("300.00"), D("1300.00"))
    # 押金不是收入：收款后经营收入类汇总不变（用 bills 列表 summary 的 income_received 过滤本合同）
    s = api.data(api.get("/bills", lease_id=lease["id"], page_size=50))["summary"]
    assert D(str(s["income_received"])) == D("0") and D(str(s["deposit_received"])) == D("1300")
    conservation_basic(api, [lease["id"]])


# ---------------------------------------------------------------- 非法金额
@pytest.mark.parametrize("amount", ["0", "0.00", "-1.00", "-0.01", "0.004", "-100000", "0.0049"])
def test_nonpositive_or_rounds_to_zero_rejected(api, mk, amount):
    b = mk("100.00")
    r = api.pay(b["id"], amount)
    assert r.status_code == 400, f"{amount} → {r.status_code} {r.text}"
    assert r.json()["error"] == "pay_amount_invalid"
    assert _state(api, b["id"])[3] == []


@pytest.mark.parametrize("amount", ["abc", "", "1,000", "NaN", "Infinity", "-Infinity", "1e999", "100000000.00", "1e10", "99999999.995"])
def test_garbage_or_oversize_amount_never_500_and_never_books(api, mk, amount):
    b = mk("100.00")
    r = api.pay(b["id"], amount)
    assert r.status_code != 500, f"{amount!r} 触发 500：{r.text}"
    assert r.status_code in (400, 422), f"{amount!r} → {r.status_code} {r.text}"
    assert _state(api, b["id"])[3] == [], f"{amount!r} 被拒绝后不应有流水"


def test_amount_null_and_missing_rejected(api, mk):
    b = mk("100.00")
    r = api.post(f"/bills/{b['id']}/pay", {"pay_method": "cash"})
    assert r.status_code == 422, r.text
    r = api.post(f"/bills/{b['id']}/pay", {"amount": None, "pay_method": "cash"})
    assert r.status_code == 422, r.text
    r = api.post(f"/bills/{b['id']}/pay", {"amount": "10", "pay_method": "cash", "paid_at": "not-a-date"})
    assert r.status_code == 422, r.text
    assert _state(api, b["id"])[3] == []


def test_max_amount_rejected_when_exceeding_remaining_not_500(api, mk):
    b = mk("100.00")
    r = api.pay(b["id"], "99999999.99")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining", r.text


def test_max_money_bill_can_be_settled_exactly(api, lease):
    """MONEY_MAX（99999999.99）的手工单：差 1 分 → partial；补 0.01 → paid，不丢精度。"""
    b = api.manual_bill(lease["id"], "99999999.99", DUE, type_="other", period="2026-09")
    api.pay_ok(b["id"], "99999999.98")
    assert _state(api, b["id"])[:3] == (D("99999999.99"), D("99999999.98"), "partial")
    r = api.pay(b["id"], "0.02")
    assert r.status_code == 400 and r.json()["error"] == "pay_over_remaining"
    api.pay_ok(b["id"], "0.01")
    assert _state(api, b["id"])[:3] == (D("99999999.99"), D("99999999.99"), "paid")


def test_numeric_json_floats_are_not_corrupted(api, mk):
    """JSON 数字（而不是字符串）：0.1+0.2 这种 float 不能把 0.30000000000000004 记成 0.31，100.1 不能变 100.09。"""
    b = mk("500.00")
    r = api.post(f"/bills/{b['id']}/pay", {"amount": 0.30000000000000004, "pay_method": "cash"})
    assert r.status_code == 200, r.text
    r = api.post(f"/bills/{b['id']}/pay", {"amount": 100.1, "pay_method": "cash"})
    assert r.status_code == 200, r.text
    assert _state(api, b["id"])[1] == D("100.40")
    assert [d2(f["amount"]) for f in _state(api, b["id"])[3]] == [D("0.30"), D("100.10")]


def test_three_decimal_amount_rounds_half_up_documented_behavior(api, mk):
    """口径（黑盒 D-03）：后端不拒绝多位小数，按 ROUND_HALF_UP 到分并回显实际入账值。
    10.005→10.01；10.004→10.00（但 10.00 入账）；0.005→0.01。"""
    b = mk("100.00")
    r = api.pay_ok(b["id"], "10.005")
    assert d2(r["payment"]["amount"]) == D("10.01")
    r = api.pay_ok(b["id"], "10.004")
    assert d2(r["payment"]["amount"]) == D("10.00")
    r = api.pay_ok(b["id"], "0.005")
    assert d2(r["payment"]["amount"]) == D("0.01")
    assert _state(api, b["id"])[1] == D("20.02")


# ---------------------------------------------------------------- 方式 / 备注 / 日期
@pytest.mark.parametrize("method", ["cash", "wechat", "alipay", "bank"])
def test_valid_pay_methods(api, mk, method):
    b = mk("20.00")
    r = api.pay_ok(b["id"], "5.00", method)
    fl = _state(api, b["id"])[3]
    assert fl[0]["pay_method"] == method


@pytest.mark.parametrize("method", ["deposit", "", "paypal", "CASH", "Wechat", "credit", "押金抵扣", "cash "])
def test_invalid_pay_methods_rejected(api, mk, method):
    """pay_method=deposit 是退租结算内部流水，手工不允许（否则可绕过押金核销凭空造「押金抵扣」）。"""
    b = mk("20.00")
    r = api.pay(b["id"], "5.00", method)
    assert r.status_code == 422, f"{method!r} → {r.status_code} {r.text}"
    assert _state(api, b["id"])[3] == []


def test_missing_pay_method_rejected(api, mk):
    b = mk("20.00")
    r = api.post(f"/bills/{b['id']}/pay", {"amount": "5.00"})
    assert r.status_code == 422


def test_remark_is_persisted_trimmed_and_length_limited(api, mk):
    b = mk("300.00")
    r = api.pay_ok(b["id"], "100.00", remark="  房客现金交的，张三代收  ")
    assert r["payment"]["remark"] == "房客现金交的，张三代收"
    r = api.pay_ok(b["id"], "50.00", remark="   ")
    assert r["payment"]["remark"] is None
    r = api.pay_ok(b["id"], "25.00")
    assert r["payment"]["remark"] is None
    fl = _state(api, b["id"])[3]
    assert [f["remark"] for f in fl] == ["房客现金交的，张三代收", None, None]
    r = api.pay(b["id"], "1.00", remark="x" * 256)
    assert r.status_code == 422
    r = api.pay_ok(b["id"], "1.00", remark="x" * 255)
    assert len(r["payment"]["remark"]) == 255


def test_paid_at_is_recorded_per_payment_and_bill_paid_at_is_last(api, mk):
    b = mk("100.00")
    api.pay_ok(b["id"], "40.00", paid_at="2026-09-05T10:30:00")
    api.pay_ok(b["id"], "60.00", paid_at="2026-09-20T08:00:00")
    full = api.bill(b["id"])
    assert [f["paid_at"] for f in full["payments"]] == ["2026-09-05 10:30:00", "2026-09-20 08:00:00"]
    assert full["paid_at"].startswith("2026-09-20 08:00:00")


def test_same_day_multiple_payments_all_recorded(api, mk):
    b = mk("1000.00")
    for amt in ("300.00", "200.00", "100.00", "150.00"):
        api.pay_ok(b["id"], amt, paid_at="2026-09-10T09:00:00")
    due, recv, st, fl = _state(api, b["id"])
    assert (recv, st) == (D("750.00"), "partial") and len(fl) == 4
    assert len({f["voucher_no"] for f in fl}) == 4


# ---------------------------------------------------------------- 幂等
def test_idempotent_replay_same_key_same_amount(api, mk):
    b = mk("1000.00")
    r1 = api.pay_ok(b["id"], "300.00", idempotency_key=ukey("T2-IDEM-A1"))
    assert "duplicated" not in r1
    r2 = api.pay_ok(b["id"], "300.00", idempotency_key=ukey("T2-IDEM-A1"))
    assert r2.get("duplicated") is True
    assert r2["payment"]["voucher_no"] == r1["payment"]["voucher_no"] and r2["payment"]["id"] == r1["payment"]["id"]
    assert d2(r2["bill"]["amount_received"]) == D("300.00")
    for _ in range(5):
        api.pay_ok(b["id"], "300.00", idempotency_key=ukey("T2-IDEM-A1"))
    due, recv, st, fl = _state(api, b["id"])
    assert recv == D("300.00") and len(fl) == 1


def test_idempotent_same_key_different_amount_never_double_books(api, mk):
    """同键不同金额：不得二次入账（黑盒 PAY-008：返回首次结果或 409）。"""
    b = mk("1000.00")
    first = api.pay_ok(b["id"], "300.00", idempotency_key=ukey("T2-IDEM-B1"))
    r = api.pay(b["id"], "700.00", idempotency_key=ukey("T2-IDEM-B1"))
    assert r.status_code in (200, 409), r.text
    due, recv, st, fl = _state(api, b["id"])
    assert recv == D("300.00") and len(fl) == 1, "同键不同金额不得入账第二笔"
    if r.status_code == 200:
        # 若选择「返回首次结果」，响应必须如实回显首次金额 300，让调用方看出金额不一致
        assert d2(r.json()["data"]["payment"]["amount"]) == D("300.00")


def test_idempotent_key_reused_on_other_bill_conflicts(api, mk):
    a, c = mk("100.00"), mk("100.00")
    api.pay_ok(a["id"], "10.00", idempotency_key=ukey("T2-IDEM-C1"))
    r = api.pay(c["id"], "10.00", idempotency_key=ukey("T2-IDEM-C1"))
    assert r.status_code == 409 and r.json()["error"] == "idempotency_key_conflict", r.text
    assert _state(api, c["id"])[1] == D("0.00"), "冲突时 C 单不得入账（否则 A 的结果发给了 C）"
    assert _state(api, a["id"])[1] == D("10.00")


def test_idempotent_replay_after_bill_settled_still_returns_original(api, mk):
    """结清后用同一个幂等键重放（客户端超时重试）：应返回原流水而不是「已结清」报错，也不新增流水。"""
    b = mk("100.00")
    r1 = api.pay_ok(b["id"], "100.00", idempotency_key=ukey("T2-IDEM-D1"))
    r2 = api.pay(b["id"], "100.00", idempotency_key=ukey("T2-IDEM-D1"))
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["payment"]["voucher_no"] == r1["payment"]["voucher_no"]
    assert len(_state(api, b["id"])[3]) == 1


def test_idempotency_key_length_limit(api, mk):
    b = mk("100.00")
    assert api.pay(b["id"], "1.00", idempotency_key=ukey("k" * 27)+"k" * 40).status_code == 422
    assert api.pay(b["id"], "1.00", idempotency_key=(ukey("k") + "k" * 64)[:64]).status_code == 200


@pytest.mark.parametrize("key", ["", "   ", "\t"])
def test_empty_string_idempotency_key_must_behave_like_no_key(api, mk, key):
    """U-21（上一轮 BUG-01，已修）：空串 / 纯空白键 = 没带键（CONTEXT「幂等键」）：两笔相同的收款都入账，不 500、不当重放。"""
    b = mk("100.00")
    r1 = api.pay(b["id"], "2.00", idempotency_key=key)
    r2 = api.pay(b["id"], "2.00", idempotency_key=key)
    assert (r1.status_code, r2.status_code) == (200, 200), (r1.text, r2.text)
    amt, recv, status, flows_ = _state(api, b["id"])
    assert recv == D("4.00") and len(flows_) == 2
    assert r1.json()["data"]["payment"]["voucher_no"] != r2.json()["data"]["payment"]["voucher_no"]


def test_idempotency_key_scope_is_global_across_leases(api, mk):
    """键是全库唯一：不同合同的账单撞同一个键也是冲突（不会悄悄把 B 的收款吞掉）。"""
    lease2 = new_lease(api, rent="500", start=date(2026, 9, 1), end=date(2027, 8, 31))
    other = api.manual_bill(lease2["id"], "100.00", DUE, period="2026-09")
    a = mk("100.00")
    api.pay_ok(a["id"], "10.00", idempotency_key=ukey("T2-IDEM-G1"))
    r = api.pay(other["id"], "10.00", idempotency_key=ukey("T2-IDEM-G1"))
    assert r.status_code == 409
    assert _state(api, other["id"])[1] == D("0.00")


# ---------------------------------------------------------------- 权限
def test_staff_can_pay_but_not_void_or_refund(sapi, api, mk):
    b = mk("100.00")
    r = sapi.pay(b["id"], "30.00")
    assert r.status_code == 200, r.text
    assert sapi.post(f"/bills/{b['id']}/void").status_code == 403
    assert sapi.refund(b["id"], "1.00").status_code == 403
    assert _state(api, b["id"])[1:3] == (D("30.00"), "partial")


def test_unauthenticated_pay_rejected(client, api, mk):
    from conftest import API
    b = mk("100.00")
    r = client.post(f"{API}/bills/{b['id']}/pay", json={"amount": "10", "pay_method": "cash"})
    assert r.status_code in (401, 403)
    assert _state(api, b["id"])[3] == []


def test_pay_nonexistent_bill_404(api):
    r = api.pay(99999999, "10.00")
    assert r.status_code == 404 and r.json()["error"] == "bill_not_found"


# ---------------------------------------------------------------- 改额 / 作废 与收款的互斥
def test_edit_and_void_after_payment(api, mk):
    """D2（推翻上一轮「已收款不能改额」）：部分收款的单可以改额，新应收 ≥ 已收；低于已收 400 bill_amount_below_received；
    等于已收即结清；结清后不能再改额（bill_only_unpaid_editable），但应缴日/备注仍可改；有收款的单不能作废。
    100 收 10 → 改 5 拒 → 改 60（discount −40，仍部分收）→ 改 10（discount −90，结清）。"""
    b = mk("100.00")
    api.pay_ok(b["id"], "10.00")
    r = api.put(f"/bills/{b['id']}", {"amount_due": "5.00"})
    assert r.status_code == 400 and r.json()["error"] == "bill_amount_below_received" and "10.00" in r.json()["message"], r.text
    r = api.put(f"/bills/{b['id']}", {"amount_due": "9.99"})
    assert r.status_code == 400 and r.json()["error"] == "bill_amount_below_received", r.text
    r = api.post(f"/bills/{b['id']}/void")
    assert r.status_code == 400 and r.json()["error"] == "bill_void_has_payments"
    assert _state(api, b["id"])[:3] == (D("100.00"), D("10.00"), "partial")
    assert api.put(f"/bills/{b['id']}", {"amount_due": "60.00"}).status_code == 200
    nb = api.bill(b["id"])
    assert (d2(nb["amount_due"]), nb["status"]) == (D("60.00"), "partial")
    assert {l["code"]: d2(l["amount"]) for l in nb["charge_lines"]} == {"other": D("100.00"), "discount": D("-40.00")}
    assert api.put(f"/bills/{b['id']}", {"amount_due": "10.00"}).status_code == 200
    nb = api.bill(b["id"])
    assert (d2(nb["amount_due"]), d2(nb["amount_received"]), nb["status"]) == (D("10.00"), D("10.00"), "paid")
    r = api.put(f"/bills/{b['id']}", {"amount_due": "20.00"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable", r.text
    assert api.put(f"/bills/{b['id']}", {"due_date": "2026-09-28", "remark": "抹零结清"}).status_code == 200
    nb = api.bill(b["id"])
    assert (nb["due_date"], nb["remark"], d2(nb["amount_due"])) == ("2026-09-28", "抹零结清", D("10.00"))
    r = api.pay(b["id"], "0.01")
    assert r.status_code == 400 and r.json()["error"] == "bill_settled"


def test_edit_amount_of_unpaid_bill_is_discount_line_and_sums(api, mk):
    """改额记成独立 discount 行，应收 = 行项目之和（ADR-0002）；改完仍可按新应收收清。"""
    b = mk("100.00")
    r = api.put(f"/bills/{b['id']}", {"amount_due": "80.00"})
    assert r.status_code == 200, r.text
    nb = api.bill(b["id"])
    assert d2(nb["amount_due"]) == D("80.00")
    assert sum(d2(l["amount"]) for l in nb["charge_lines"]) == D("80.00")
    assert any(l["code"] == "discount" and d2(l["amount"]) == D("-20.00") for l in nb["charge_lines"]), nb["charge_lines"]
    api.pay_ok(b["id"], "80.00")
    assert _state(api, b["id"])[2] == "paid"


@pytest.mark.parametrize("amount", ["0", "-5", "100000000.00", "abc"])
def test_edit_amount_invalid_rejected(api, mk, amount):
    b = mk("100.00")
    r = api.put(f"/bills/{b['id']}", {"amount_due": amount})
    assert r.status_code in (400, 422), r.text
    assert d2(api.bill(b["id"])["amount_due"]) == D("100.00")


def test_manual_bill_creation_validation(api, lease):
    base = {"lease_id": lease["id"], "type": "other", "due_date": str(DUE), "period": "2026-09"}
    for amt, code in (("0", 400), ("-1", 422), ("100000000.00", 422), ("abc", 422)):
        r = api.post("/bills", {**base, "amount_due": amt})
        assert r.status_code == code, f"{amt}: {r.status_code} {r.text}"
    for t in ("rent", "utility", "deposit", "deposit_refund", "bogus"):
        r = api.post("/bills", {**base, "type": t, "amount_due": "10.00"})
        assert r.status_code == 422, f"type={t}: {r.status_code}"
    r = api.post("/bills", {**base, "amount_due": "10.00", "lease_id": 99999999})
    assert r.status_code == 404
    # 手工赔偿 / 水 / 电 / 燃气 / 网费 / 其他 都能开，行项目名与金额对得上
    for t, code in (("compensation", "compensation"), ("water", "water"), ("electric", "electric"), ("gas", "gas"),
                    ("network", "other"), ("other", "other")):
        b = api.manual_bill(lease["id"], "12.34", DUE, type_=t, period="2026-09")
        assert d2(b["amount_due"]) == D("12.34") and b["type"] == t
        assert list((b["detail"] or {}).keys()) == [code], (t, b["detail"])


# ---------------------------------------------------------------- 并发
def test_concurrent_full_payments_different_keys_only_one_wins(api, mk):
    b = mk("1000.00")
    res = race(8, lambda i: api.pay(b["id"], "1000.00", idempotency_key=ukey(f"T2-RACE-A-{b['id']}-{i}")))
    codes = sorted(r.status_code for r in res)
    assert codes == [200] + [400] * 7, codes
    due, recv, st, fl = _state(api, b["id"])
    assert (recv, st) == (D("1000.00"), "paid") and len(fl) == 1, "并发全额收款只能入账一笔，已收不得超过应收"


def test_concurrent_partial_payments_never_exceed_due(api, mk):
    """10 个线程各收 150，应收 1000：恰好 6 笔成功（900），第 7 笔 150>100 被拒；已收=900。"""
    b = mk("1000.00")
    res = race(10, lambda i: api.pay(b["id"], "150.00"))
    ok_n = sum(1 for r in res if r.status_code == 200)
    assert all(r.status_code in (200, 400) for r in res), [r.status_code for r in res]
    assert ok_n == 6, [r.status_code for r in res]
    due, recv, st, fl = _state(api, b["id"])
    assert recv == D("900.00") and len(fl) == 6 and st == "partial"
    assert recv <= due


def test_concurrent_same_idempotency_key_books_once(api, mk):
    b = mk("1000.00")
    res = race(8, lambda i: api.pay(b["id"], "250.00", idempotency_key=ukey(f"T2-RACE-B-{b['id']}")))
    assert all(r.status_code == 200 for r in res), [r.text for r in res if r.status_code != 200]
    vouchers = {r.json()["data"]["payment"]["voucher_no"] for r in res}
    assert len(vouchers) == 1
    due, recv, st, fl = _state(api, b["id"])
    assert recv == D("250.00") and len(fl) == 1


def test_concurrent_pay_and_void_stay_consistent(api, mk):
    """一边收款一边作废：要么「作废成功且没有收款」，要么「收款成功且作废被拒」，不能出现作废单带收款。"""
    for _ in range(3):
        b = mk("100.00")
        res = race(2, lambda i: api.pay(b["id"], "40.00") if i == 0 else api.post(f"/bills/{b['id']}/void"))
        due, recv, st, fl = _state(api, b["id"])
        if st == "voided":
            assert recv == D("0.00") and fl == []
        else:
            assert st == "partial" and recv == D("40.00")
        assert_invariants_green(api, "pay/void 并发")


def test_concurrent_pay_and_edit_amount_keep_received_not_above_due(api, mk):
    for _ in range(3):
        b = mk("100.00")
        race(2, lambda i: api.pay(b["id"], "80.00") if i == 0 else api.put(f"/bills/{b['id']}", {"amount_due": "50.00"}))
        due, recv, st, fl = _state(api, b["id"])
        assert recv <= due, f"已收 {recv} 超过应收 {due}"
        assert_invariants_green(api, "pay/edit 并发")


def test_payment_module_end_state_conservation_and_invariants(api, lease):
    assert_invariants_green(api, "收款用例结束")
    conservation_basic(api, [lease["id"]])
