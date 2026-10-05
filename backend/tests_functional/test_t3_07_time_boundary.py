"""T3-07 时区 / 跨日 / 跨月边界：收款归属到哪个到账月。

只用「显式 paid_at（业务时区墙上时间，naive 或带 +08:00）」和夹具冻结在 2026-09-29 的时钟，
**不向后拨时钟**（拨过 9/30 会触发合同状态机改 SC 数据，那类用例在 test_t3_99_month_rollover）。
占用：T3 自建院落/房间/合同（T3-time-*）；用差值断言。
"""
from datetime import datetime
from decimal import Decimal

import pytest

from conftest import invariants, money
from t3_common import D, all_bills, get, income_delta, new_courtyard, new_lease, new_room, pay, post, snapshot, uk


@pytest.fixture()
def lease(client, admin):
    """9/1 起租的月付合同（不开押金单），一张空白账户用于造手工单收款。"""
    cid = new_courtyard(client, admin, name=f"T3-time-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    return new_lease(client, admin, room["id"], "2026-08-01", "2027-07-31", rent="1000", deposit="0")


@pytest.fixture()
def early_lease(client, admin):
    """2025-12-01 起租（覆盖 2025-12 ~ 2026-09 的各个月末边界），押金 0。"""
    cid = new_courtyard(client, admin, name=f"T3-time-e-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    return new_lease(client, admin, room["id"], "2025-12-01", "2026-11-30", rent="1000", deposit="0")


def _manual(client, admin, lease, amount="100", due="2026-09-30", period=None):
    body = {"lease_id": lease["id"], "type": "other", "amount_due": amount, "due_date": due}
    if period:
        body["period"] = period
    return post(client, admin, "/bills", body)


def _paid_at(client, admin, bill_id):
    return get(client, admin, f"/bills/{bill_id}")["payments"][-1]["paid_at"]


@pytest.mark.parametrize("last,first,m_last,m_first", [
    ("2026-08-31T23:59:59", "2026-09-01T00:00:00", "2026-08", "2026-09"),     # 月末 → 月初
    ("2026-02-28T23:59:59", "2026-03-01T00:00:00", "2026-02", "2026-03"),     # 2 月（非闰年）末
    ("2025-12-31T23:59:59", "2026-01-01T00:00:00", "2025-12", "2026-01"),     # 跨年
    ("2026-06-30T23:59:59", "2026-07-01T00:00:00", "2026-06", "2026-07"),     # 30 天月
])
def test_last_second_vs_first_second_month_attribution(client, admin, early_lease, last, first, m_last, m_first):
    """月末最后一秒归当月，下月第一秒归下月；两笔各 100，到账月实收增量各自 +100，互不串月。
    （第二轮：paid_at 不得早于起租日（E2），所以用 2025-12-01 起租的合同。）"""
    lease = early_lease
    b1 = _manual(client, admin, lease, "100", due="2026-09-30", period="2026-09")
    b2 = _manual(client, admin, lease, "100", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    pay(client, admin, b1["id"], "100", paid_at=last, key=uk())
    s1 = snapshot(client, admin)
    pay(client, admin, b2["id"], "100", paid_at=first, key=uk())
    s2 = snapshot(client, admin)
    assert _paid_at(client, admin, b1["id"]) == last.replace("T", " ")
    assert income_delta(s0, s1, m_last, "received") == D(100) and income_delta(s0, s1, m_first, "received") == 0
    assert income_delta(s1, s2, m_first, "received") == D(100) and income_delta(s1, s2, m_last, "received") == 0
    # 工作台近 12 月趋势（到账月口径）同样分月
    t0, t1, t2 = (s["stats"]["income_trend"] for s in (s0, s1, s2))
    i_last, i_first = t0["months"].index(m_last), t0["months"].index(m_first)
    assert money(t1["other"][i_last]) - money(t0["other"][i_last]) == D(100)
    assert money(t2["other"][i_first]) - money(t1["other"][i_first]) == D(100)
    # 账期口径不受到账日影响：两笔都记在 2026-09 账期
    assert income_delta(s0, s2, "2026-09", "period_received") == D(200)
    assert invariants(client, admin)["ok"]


def test_period_basis_vs_paid_month_basis_are_independent(client, admin, lease):
    """账期 2026-09 的账单在 8/31 提前收：按账期实收记 9 月、按到账月记 8 月（REPORT-005）。"""
    b = _manual(client, admin, lease, "300", due="2026-09-05", period="2026-09")
    s0 = snapshot(client, admin)
    pay(client, admin, b["id"], "300", paid_at="2026-08-31T20:00:00", key=uk())
    s1 = snapshot(client, admin)
    assert income_delta(s0, s1, "2026-09", "period_received") == D(300)
    assert income_delta(s0, s1, "2026-09", "received") == 0
    assert income_delta(s0, s1, "2026-08", "received") == D(300)
    assert income_delta(s0, s1, "2026-08", "period_received") == 0


def test_offset_aware_paid_at_is_converted_to_business_time(client, admin, lease):
    """带 +08:00 的 ISO 时间：墙上时间就是业务时区时间，9/1 00:30(+08:00) 归 9 月。"""
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    pay(client, admin, b["id"], "50", paid_at="2026-09-01T00:30:00+08:00", key=uk())
    s1 = snapshot(client, admin)
    assert _paid_at(client, admin, b["id"]) == "2026-09-01 00:30:00"
    assert income_delta(s0, s1, "2026-09", "received") == D(50) and income_delta(s0, s1, "2026-08", "received") == 0


def test_utc_paid_at_is_converted_to_shanghai(client, admin, lease):
    """2026-08-31T16:30:00Z 就是上海时间 2026-09-01 00:30，应归 9 月、paid_at 显示 2026-09-01 00:30:00。"""
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    pay(client, admin, b["id"], "50", paid_at="2026-08-31T16:30:00Z", key=uk())
    s1 = snapshot(client, admin)
    assert _paid_at(client, admin, b["id"]) == "2026-09-01 00:30:00"
    assert income_delta(s0, s1, "2026-09", "received") == D(50)
    assert income_delta(s0, s1, "2026-08", "received") == 0


def test_subsecond_rounding_does_not_cross_month(client, admin, lease):
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    pay(client, admin, b["id"], "50", paid_at="2026-08-31T23:59:59.700000", key=uk())
    s1 = snapshot(client, admin)
    assert _paid_at(client, admin, b["id"]) == "2026-08-31 23:59:59", "微秒截断，不四舍五入"
    assert income_delta(s0, s1, "2026-08", "received") == D(50) and income_delta(s0, s1, "2026-09", "received") == 0


def test_default_paid_at_from_clock_at_end_of_day(client, admin, lease):
    from app.domain import clock
    from app.domain.clock import FrozenClock
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    clock.use(FrozenClock(datetime(2026, 9, 29, 23, 59, 59, 700000)))
    pay(client, admin, b["id"], "50", key=uk())
    assert _paid_at(client, admin, b["id"]) == "2026-09-29 23:59:59", _paid_at(client, admin, b["id"])


def test_default_paid_at_uses_business_clock(client, admin, lease):
    """不传 paid_at：取业务时钟（冻结 2026-09-29 18:00:00），不是服务器真实时间。"""
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    pay(client, admin, b["id"], "50", key=uk())
    assert _paid_at(client, admin, b["id"]) == "2026-09-29 18:00:00"
    assert get(client, admin, f"/bills/{b['id']}")["paid_at"] == "2026-09-29 18:00:00"


def test_clock_late_evening_same_day_still_same_month(client, admin, lease):
    from app.domain import clock
    from app.domain.clock import FrozenClock
    b = _manual(client, admin, lease, "50", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    clock.use(FrozenClock(datetime(2026, 9, 29, 23, 59, 59)))
    pay(client, admin, b["id"], "50", key=uk())
    s1 = snapshot(client, admin)
    assert _paid_at(client, admin, b["id"]) == "2026-09-29 23:59:59"
    assert income_delta(s0, s1, "2026-09", "received") == D(50)


@pytest.mark.parametrize("paid_at", [
    "1999-01-01T00:00:00",              # 远早于起租日
    "2026-07-31T23:59:59",              # 起租日（8/1）前 1 秒
    "2026-08-01T00:30:00+09:00",        # 换算后 = 上海 7/31 23:30，早于起租日
    "2026-09-29T18:00:01",              # 晚于此刻（冻结 9/29 18:00:00）1 秒
    "2026-09-29T10:00:01Z",             # 换算后 = 上海 18:00:01，晚于此刻
    "2030-01-01T00:00:00",              # 远未来
])
def test_paid_at_out_of_range_rejected(client, admin, lease, paid_at):
    """E2：paid_at 早于合同起租日、晚于当前业务时间 → 400 paid_at_invalid（先换算时区再判断）；被拒不改任何账。"""
    b = _manual(client, admin, lease, "10", due="2026-09-30", period="2026-09")
    s0 = snapshot(client, admin)
    r = client.post("/api/v1/bills/%d/pay" % b["id"], headers=admin,
                    json={"amount": "1", "pay_method": "cash", "paid_at": paid_at, "idempotency_key": uk()})
    assert r.status_code == 400 and "paid_at_invalid" in r.text, (paid_at, r.status_code, r.text)
    assert snapshot(client, admin)["income"] == s0["income"]
    assert get(client, admin, f"/bills/{b['id']}")["payments"] == []


@pytest.mark.parametrize("paid_at,stored", [
    ("2026-08-01T00:00:00", "2026-08-01 00:00:00"),        # 起租日 0 点：允许
    ("2026-07-31T16:30:00Z", "2026-08-01 00:30:00"),       # UTC 7/31 = 上海 8/1，换算后在起租日当天：允许
    ("2026-09-29T18:00:00", "2026-09-29 18:00:00"),        # 恰好此刻：允许
    ("2026-09-29T18:00:00.900", "2026-09-29 18:00:00"),    # 此刻 + 0.9 秒：截断后 = 此刻，允许
    ("2026-09-29T10:00:00Z", "2026-09-29 18:00:00"),       # UTC = 上海此刻：允许
])
def test_paid_at_boundaries_accepted_after_conversion_and_truncation(client, admin, lease, paid_at, stored):
    b = _manual(client, admin, lease, "10", due="2026-09-30", period="2026-09")
    pay(client, admin, b["id"], "1", paid_at=paid_at, key=uk())
    assert _paid_at(client, admin, b["id"]) == stored


def test_refund_paid_at_is_validated_and_converted(client, admin):
    """E2 对退款同样适用：退款时间带 Z 换算成上海时间；晚于此刻 → 400。"""
    cid = new_courtyard(client, admin, name=f"T3-time-r-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    lease = new_lease(client, admin, room["id"], "2026-09-01", "2027-08-31", rent="1000", deposit="1000")
    dep = next(b for b in all_bills(client, admin, lease_id=lease["id"]) if b["type"] == "deposit")
    pay(client, admin, dep["id"], "1000", key=uk())
    post(client, admin, f"/leases/{lease['id']}/checkout", {"checkout_date": "2026-09-10"})
    ref = next(b for b in all_bills(client, admin, lease_id=lease["id"]) if b["type"] == "deposit_refund")
    r = client.post(f"/api/v1/bills/{ref['id']}/refund", headers=admin,
                    json={"amount": "10", "pay_method": "cash", "paid_at": "2026-09-30T00:00:00", "idempotency_key": uk()})
    assert r.status_code == 400 and "paid_at_invalid" in r.text, r.text
    post(client, admin, f"/bills/{ref['id']}/refund",
         {"amount": "10", "pay_method": "cash", "paid_at": "2026-09-28T16:30:00.999Z", "idempotency_key": uk()})
    pays = get(client, admin, f"/bills/{ref['id']}")["payments"]
    assert [p["paid_at"] for p in pays] == ["2026-09-29 00:30:00"]
    assert invariants(client, admin)["ok"]


def test_sc62_paid_at_flows_readonly(client, admin, sc):
    """SC-62（只读）：8 月租金那笔 2026-08-31T16:30Z → 2026-09-01 00:30:00（计 9 月到账）；9 月那笔 23:59:59.7 → 23:59:59。"""
    L = sc.lease("SC-62")["id"]
    aug, sep = sc.bill(L, "rent", "2026-08"), sc.bill(L, "rent", "2026-09")
    pa = [p["paid_at"] for p in get(client, admin, f"/bills/{aug['id']}")["payments"]]
    ps = [p["paid_at"] for p in get(client, admin, f"/bills/{sep['id']}")["payments"]]
    assert pa == ["2026-09-01 00:30:00"] and ps == ["2026-09-15 23:59:59"]
    assert (money(aug["amount_received"]), money(sep["amount_received"])) == (D("1000.00"), D("500.00"))
