"""T2-13：E2 收退款时间 paid_at（范围 / 时区 / 微秒截断）与 U-21 / U-22 客户端幂等键。

规则出处：CONTEXT.md「收款时间」「幂等键」、ADR-0007 补充（客户端入参）、清单 SC-62。
- paid_at：带时区的先换算成 Asia/Shanghai 再去掉时区；微秒**截断**（23:59:59.7 不进位到次日）；
  不晚于当前业务时间（冻结在 2026-09-29 18:00:00）；下限收款 = min(签约日, 起租日)、退款 = 退还单开单日（退租日），
  G3 起分方向（本文件的合同签约日都是今天、晚于起租日，收款下限仍是起租日）→ 否则 400 paid_at_invalid；
- 幂等键：去首尾空白，空串/纯空白 = 没带键；dep-offset / ovp-offset 开头（不区分大小写）→ 400 idempotency_key_reserved。
占用：自建房间 T2E-*。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import api, assert_invariants_green, d2, new_lease, one_bill, ukey  # noqa: F401

P = "T2E"


@pytest.fixture()
def bill(api):
    """8/1 起租的合同 + 一张手工「其他」单 1000（账期 9 月，应缴日 9/29）。"""
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 7, 31), deposit="0", electric_deposit="0", prefix=P)
    return api.manual_bill(L["id"], "1000.00", date(2026, 9, 29), period="2026-09")


def paid_ats(api, bill_id):
    return [f["paid_at"] for f in api.bill(bill_id)["payments"]]


@pytest.mark.parametrize("given,stored", [
    ("2026-09-29T18:00:00", "2026-09-29 18:00:00"),            # 恰好等于当前业务时间：可以
    ("2026-09-29T10:00:00Z", "2026-09-29 18:00:00"),           # UTC 10:00 = 上海 18:00
    ("2026-09-29T11:00:00+01:00", "2026-09-29 18:00:00"),
    ("2026-09-29T18:00:00+08:00", "2026-09-29 18:00:00"),
    ("2026-08-01T00:00:00", "2026-08-01 00:00:00"),            # 恰好起租日 0 点
    ("2026-07-31T16:00:00Z", "2026-08-01 00:00:00"),           # UTC 7/31 16:00 = 上海 8/1 00:00（换算后才判起租日）
    ("2026-08-01", "2026-08-01 00:00:00"),                     # 只给日期
    ("2026-08-31T23:59:59.999999", "2026-08-31 23:59:59"),     # 微秒截断，不进位到 9/1
    ("2026-08-31T15:59:59.7Z", "2026-08-31 23:59:59"),         # 时区 + 截断
    ("2026-09-15T23:59:59.5", "2026-09-15 23:59:59"),
])
def test_paid_at_accepted_and_normalized(api, bill, given, stored):
    r = api.pay(bill["id"], "1.00", paid_at=given)
    assert r.status_code == 200, r.text
    assert paid_ats(api, bill["id"]) == [stored]


@pytest.mark.parametrize("given", [
    "2026-09-29T18:00:01",           # 晚于此刻 1 秒
    "2026-09-29T10:00:01Z",          # 换算后 18:00:01
    "2026-09-30T00:00:00",
    "2027-01-01",
    "2026-07-31T23:59:59",           # 早于起租日
    "2026-07-31T23:59:59.999999",    # 截断后仍是 7/31
    "2026-07-31T15:59:59Z",          # 换算后 7/31 23:59:59
    "2026-08-01T00:00:00+09:00",     # = 上海 7/31 23:00
    "1999-01-01",
])
def test_paid_at_out_of_range_rejected_without_booking(api, bill, given):
    r = api.pay(bill["id"], "1.00", paid_at=given)
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid", (given, r.text)
    assert ("起租日" in r.json()["message"]) or ("当前时间" in r.json()["message"]), r.text
    b = api.bill(bill["id"])
    assert d2(b["amount_received"]) == D("0.00") and b["payments"] == []


def test_paid_at_garbage_is_422(api, bill):
    for given in ("not-a-date", "2026-13-01", "2026-09-31T10:00:00"):
        r = api.pay(bill["id"], "1.00", paid_at=given)
        assert r.status_code == 422, (given, r.text)


def test_timezone_converted_payment_counts_in_converted_month_income(api):
    """UTC 8/31 16:30 收的 8 月租金 = 上海 9/1 00:30 → 到账月 9 月（清单 SC-62 同形态）：9 月 received +1000，8 月 +0。"""
    def inc(month):
        rows = api.data(api.get("/reports/income", months=12))["rows"]
        return d2([r for r in rows if r["month"] == month][0]["received"])

    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 7, 31), deposit="0", electric_deposit="0", prefix=P)
    api.generate("2026-08")
    a8, a9 = inc("2026-08"), inc("2026-09")
    b = one_bill(api, L["id"], "rent", "2026-08")
    api.pay_ok(b["id"], "1000.00", paid_at="2026-08-31T16:30:00Z")
    assert paid_ats(api, b["id"]) == ["2026-09-01 00:30:00"]
    assert (inc("2026-08") - a8, inc("2026-09") - a9) == (D("0.00"), D("1000.00"))


def test_default_paid_at_is_business_now_truncated(api, bill):
    """不传 paid_at：取当前业务时间（冻结 2026-09-29 18:00:00）。"""
    api.pay_ok(bill["id"], "1.00")
    assert paid_ats(api, bill["id"]) == ["2026-09-29 18:00:00"]


# ---------------------------------------------------------------- 退款同一规则
@pytest.fixture()
def refund_bill(api):
    """9/1 起租，押金 1000 已收，9/1 退租（住 1 天 33.33 押金抵扣）→ 退还单 966.67。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    api.checkout_ok(L["id"], date(2026, 9, 1))
    ref = one_bill(api, L["id"], "deposit_refund")
    assert d2(ref["amount_due"]) == D("966.67")
    return ref


@pytest.mark.parametrize("given,code,stored", [
    ("2026-09-12T02:00:00Z", 200, "2026-09-12 10:00:00"),
    ("2026-09-20T23:59:59.9", 200, "2026-09-20 23:59:59"),
    ("2026-08-31T23:59:59", 400, None),     # 早于起租日 9/1
    ("2026-09-29T18:00:01", 400, None),     # 晚于此刻
    ("2026-09-30", 400, None),
])
def test_refund_paid_at_same_rules(api, refund_bill, given, code, stored):
    r = api.refund(refund_bill["id"], "10.00", paid_at=given)
    assert r.status_code == code, (given, r.text)
    if code == 200:
        f = api.bill(refund_bill["id"])["payments"]
        assert [(x["paid_at"], x["direction"]) for x in f] == [(stored, "out")]
    else:
        assert r.json()["error"] == "paid_at_invalid"
        assert d2(api.bill(refund_bill["id"])["amount_received"]) == D("0.00")


# ---------------------------------------------------------------- 幂等键（U-21 / U-22）
def test_idempotency_key_is_trimmed_before_dedup(api, bill):
    """键先去首尾空白：「 k 」与「k」是同一个键 → 第二次是幂等重放，不重复入账。"""
    k = ukey("T2E-TRIM")
    r1 = api.pay_ok(bill["id"], "5.00", idempotency_key=k)
    r2 = api.pay(bill["id"], "5.00", idempotency_key=f"  {k}  ")
    assert r2.status_code == 200 and r2.json()["data"].get("duplicated") is True, r2.text
    assert r2.json()["data"]["payment"]["voucher_no"] == r1["payment"]["voucher_no"]
    b = api.bill(bill["id"])
    assert d2(b["amount_received"]) == D("5.00") and len(b["payments"]) == 1


@pytest.mark.parametrize("key", ["dep-offset:1:2", "ovp-offset:1:2", "Dep-Offset:x", "OVP-OFFSET", "  dep-offset:9"])
def test_reserved_prefix_rejected_on_pay(api, bill, key):
    r = api.pay(bill["id"], "5.00", idempotency_key=key)
    assert r.status_code == 400 and r.json()["error"] == "idempotency_key_reserved", r.text
    assert api.bill(bill["id"])["payments"] == []


def test_lookalike_keys_are_ordinary(api, bill):
    """前缀不在开头、或只是相似（dep_offset / depoffset）的键是普通键。"""
    for k in ("x-dep-offset:1", "dep_offset:1", "depoffset:1"):
        r = api.pay(bill["id"], "1.00", idempotency_key=ukey(k))
        assert r.status_code == 200, (k, r.text)
    assert d2(api.bill(bill["id"])["amount_received"]) == D("3.00")
    assert_invariants_green(api, "幂等键")
