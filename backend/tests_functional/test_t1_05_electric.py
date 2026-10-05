"""T1-05：电费（抄表）。

占用数据：自建房间 `T1-xxxx` / 院落 `T1-院落-*`；合同落在 `env.next_year()` 分配的 2040~2096 年（待生效、月付、
无固定费用），读数日期、账期都在该年窗口内；不碰任何 SC 场景（SC 的读数口径已在 test_t1_01 逐条核对）。

第二轮变化：读数入参多于两位小数先 HALF_UP 量化到两位再算用量与金额（U-15，原 BUG-06 去掉 xfail 并扩成参数化）；
读数跨度极大 → 400 amount_over_limit（U-16，原 BUG-07 去掉 xfail）；「非月付合同的电费进水电杂费单」用例随 D1 删除。

期望值：电费 = 用量 × 单价，HALF_UP 到分（独立用 Fraction 手算）；首条读数不计费；读数不能小于上次、
不能大于下一条；单价冻结在首次录入的快照上（以后改房间价/院落价不改旧读数）；承载账单结清后读数锁定。
"""
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from t1_helpers import (
    D, assert_invariants_green, env, lines_of, money, ns, per, prorate_ref, round_half_up, settle_pending_bills,
)

pytestmark = pytest.mark.usefixtures("settle_pending_bills")

# 12 个月的用量（含 0、两位小数、中值）与 6 档单价（含 0、0.10 的中值、院落默认 1.50）
USAGES = ["0.5", "1.25", "2.25", "100", "130.5", "0.01", "33.33", "7", "0", "12.5", "0.15", "999.99"]
PRICES = ["1.50", "1.20", "0.00", "0.10", "0.35", "2.00"]


def amount_ref(usage, price) -> Decimal:
    return round_half_up(Fraction(D(usage)) * Fraction(D(price)))


def _year_lease(env, y, rent="1000", price=None, courtyard="A"):
    room = env.room(rent=rent, electric_price=price, courtyard_key=courtyard)
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), rent, room=room)
    return room, lease


# ------------------------------------------------------------------ 12 个月 × 6 档单价：用量×单价
@pytest.fixture(scope="module")
def price_world(env):
    y = env.next_year()
    out = {}
    for price in PRICES:
        override = None if price == "1.50" else price  # 1.50 = 不覆盖，取院落默认价
        room, lease = _year_lease(env, y, price=override)
        r = env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
        assert r.status == 200 and r.data["lease_id"] is None and r.data["amount"] is None, repr(r)
        cum = D("1000")
        for m, u in enumerate(USAGES, start=1):
            cum += D(u)
            rr = env.reading(room["id"], str(cum), f"{y}-{m:02d}-28", period=per(y, m))
            assert rr.status == 200, f"{price} {m}: {rr!r}"
        for m in range(1, 13):
            env.generate_ok(per(y, m))
        out[price] = ns(room=room, lease=lease, readings={r["billing_month"]: r for r in env.readings(room["id"])},
                        bills={b["period"]: b for b in env.bills(lease["id"])})
    return ns(year=y, by_price=out)


@pytest.mark.parametrize("price", PRICES)
@pytest.mark.parametrize("m", range(1, 13))
def test_electric_amount_is_usage_times_price_half_up(price_world, price, m):
    w = price_world.by_price[price]
    y = price_world.year
    u = USAGES[m - 1]
    exp = amount_ref(u, price)
    rd = w.readings[per(y, m)]
    assert money(rd["usage_amount"]) == money(u)
    assert money(rd["unit_price"]) == money(price)
    assert money(rd["amount"]) == exp, f"读数金额 {rd['amount']} ≠ {u}×{price} = {exp}"
    bill = w.bills[per(y, m)]
    lines = lines_of(bill)
    if exp == 0:
        assert "electric" not in lines, f"金额 0 不应出现 electric 行：{lines}"
    else:
        assert lines.get("electric") == exp
    assert money(bill["amount_due"]) == money("1000") + exp
    assert sum(lines.values()) == money(bill["amount_due"])


def test_first_reading_of_price_world_is_not_billed_and_vacant(price_world):
    for price, w in price_world.by_price.items():
        base = w.readings[per(price_world.year - 1, 12)]
        assert base["usage_amount"] is None and base["amount"] is None and base["lease_id"] is None


def test_price_world_invariants(env, price_world):
    assert_invariants_green(env, "电费价格矩阵")


# ------------------------------------------------------------------ 单价优先级与快照
def test_room_price_overrides_courtyard_and_courtyard_default_used_otherwise(env):
    y = env.next_year()
    for key, cprice in (("B", "2.00"),):
        env._courtyards.pop(key, None)
    cid = env.courtyard("B", electric="2.00")
    room_override, l1 = _year_lease(env, y, price="1.20", courtyard="B")
    room_default, l2 = _year_lease(env, y, price=None, courtyard="B")
    for room in (room_override, room_default):
        env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
        assert env.reading(room["id"], "140", f"{y}-01-30", period=per(y, 1)).status == 200
    env.generate_ok(per(y, 1))  # 有金额的读数要有承载账单（自检第 6 项）
    assert money(env.readings(room_override["id"])[-1]["amount"]) == money("48.00")  # 40×1.20
    assert money(env.readings(room_default["id"])[-1]["amount"]) == money("80.00")   # 40×2.00（院落价）
    assert cid


def test_price_snapshot_old_readings_keep_price_when_room_and_courtyard_price_change(env):
    y = env.next_year()
    cid = env.courtyard("SNAP", electric="1.50")
    room = env.room(rent="1000", courtyard_key="SNAP", electric_price="1.20")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    rid = room["id"]
    env.reading(rid, "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    assert env.reading(rid, "150", f"{y}-01-30", period=per(y, 1)).data["amount"] == 60.0  # 50×1.20
    env.generate_ok(per(y, 1))
    # 房间改价 1.20 → 2.00
    body = {"courtyard_id": cid, "room_no": room["room_no"], "rent_price": "1000", "electric_price": "2.00"}
    assert env.put(f"/rooms/{rid}", json=body).status == 200
    # 院落改价 1.50 → 3.00
    assert env.put(f"/courtyards/{cid}", json={"name": "T1-院落-SNAP", "address": "T1", "electric_price": "3.00",
                                              "water_price": "5.00"}).status == 200
    # 新读数用房间新价 2.00
    r2 = env.reading(rid, "170", f"{y}-02-28", period=per(y, 2))
    assert r2.status == 200 and money(r2.data["unit_price"]) == money("2.00") and money(r2.data["amount"]) == money("40.00")
    # 旧读数不变
    rd = {r["billing_month"]: r for r in env.readings(rid)}
    assert money(rd[per(y, 1)]["unit_price"]) == money("1.20") and money(rd[per(y, 1)]["amount"]) == money("60.00")
    # 修改旧读数的数值：沿用首次录入的快照价 1.20（而不是现价 2.00）
    upd = env.put(f"/meter-readings/{rd[per(y, 1)]['id']}", json={"reading": "160"})
    assert upd.status == 200, repr(upd)
    assert money(upd.data["unit_price"]) == money("1.20") and money(upd.data["amount"]) == money("72.00")  # 60×1.20
    # 取消房间覆盖价 → 之后的读数取院落现价 3.00
    body["electric_price"] = None
    assert env.put(f"/rooms/{rid}", json=body).status == 200
    r3 = env.reading(rid, "180", f"{y}-03-28", period=per(y, 3))
    assert money(r3.data["unit_price"]) == money("3.00") and money(r3.data["amount"]) == money("30.00")
    # 2 月读数用量被 1 月的修改牵动：170−160=10 度 ×2.00（2 月自己的快照价）
    rd = {r["billing_month"]: r for r in env.readings(rid)}
    assert money(rd[per(y, 2)]["usage_amount"]) == money("10") and money(rd[per(y, 2)]["amount"]) == money("20.00")
    # 账单同步：1 月 1000+72，2 月（未出账则无）…
    b1 = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b1)["electric"] == money("72.00")
    for p in (per(y, 2), per(y, 3)):
        env.generate_ok(p)
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2)))["electric"] == money("20.00")
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 3)))["electric"] == money("30.00")
    assert_invariants_green(env, "单价快照")


def test_zero_price_is_free_not_inherited(env):
    """房间电价 0 = 免费（有效价），不能当成「没填」回退到院落价 1.50。"""
    y = env.next_year()
    room, lease = _year_lease(env, y, price="0.00")
    env.reading(room["id"], "10", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], "90", f"{y}-01-30", period=per(y, 1))
    assert money(r.data["unit_price"]) == 0 and money(r.data["usage_amount"]) == money("80") and money(r.data["amount"]) == 0
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}


def test_courtyard_zero_price_applies_when_room_not_overridden(env):
    y = env.next_year()
    env.courtyard("FREE", electric="0.00")
    room = env.room(rent="1000", courtyard_key="FREE")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "10", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], "90", f"{y}-01-30", period=per(y, 1))
    assert money(r.data["amount"]) == 0 and money(r.data["unit_price"]) == 0
    assert lease


# ------------------------------------------------------------------ 首条读数 / 回退 / 相等 / 跨月
def test_first_reading_not_billed_even_inside_lease_and_next_one_is(env):
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.generate_ok(per(y, 1))
    r1 = env.reading(room["id"], "888", f"{y}-01-28", period=per(y, 1))
    assert r1.status == 200 and r1.data["usage_amount"] is None and r1.data["amount"] is None
    assert r1.data["lease_id"] == lease["id"]
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}
    r2 = env.reading(room["id"], "900", f"{y}-02-28", period=per(y, 2))
    assert money(r2.data["usage_amount"]) == money("12") and money(r2.data["amount"]) == money("18.00")
    env.generate_ok(per(y, 2))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2)))["electric"] == money("18.00")


def test_reading_below_previous_is_rejected_and_state_unchanged(env):
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "500", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "600", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    r = env.reading(room["id"], "599.99", f"{y}-02-28", period=per(y, 2))
    assert r.status == 400 and r.error == "meter_reading_below_last", repr(r)
    assert [x["billing_month"] for x in env.readings(room["id"])] == [f"{y - 1}-12", per(y, 1)]


def test_equal_reading_gives_zero_usage_zero_amount_and_no_electric_line(env):
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "500", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], "500", f"{y}-01-28", period=per(y, 1))
    assert r.status == 200 and money(r.data["usage_amount"]) == 0 and money(r.data["amount"]) == 0
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}


def test_reading_skips_months_uses_latest_previous_reading(env):
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
    # 1、2、3 月都漏抄，4 月才抄：用量跨 4 个月 = 4 月读数 − 上年 12 月读数
    r = env.reading(room["id"], "1230.40", f"{y}-04-28", period=per(y, 4))
    assert money(r.data["previous_reading"]) == money("1000") and money(r.data["usage_amount"]) == money("230.40")
    assert money(r.data["amount"]) == money("345.60")  # 230.40×1.5
    for m in (1, 2, 3, 4):
        env.generate_ok(per(y, m))
    assert [("electric" in lines_of(env.bill_of(lease["id"], "rent", per(y, m)))) for m in (1, 2, 3, 4)] == [False, False, False, True]


@pytest.mark.parametrize("value", ["-1", "-0.01", "10000000000.00", "abc", "", "1e3x"])
def test_reading_value_validation(env, value):
    y = env.next_year()
    room = env.room()
    r = env.reading(room["id"], value, f"{y}-01-10", period=per(y, 1))
    assert r.status == 422, f"{value!r} -> {r!r}"


def test_reading_at_max_accepted_as_first_reading(env):
    y = env.next_year()
    room = env.room()
    r = env.reading(room["id"], "9999999999.99", f"{y}-01-10", period=per(y, 1))
    assert r.status == 200 and money(r.data["reading"]) == money("9999999999.99")


def test_reading_requires_known_room_and_meter_and_period(env):
    assert env.reading(99999999, "10", "2040-01-10", period="2040-01").status == 404
    assert env.post("/meter-readings", json={"room_id": 1, "meter_type": "gas", "reading": "1"}).status == 422
    assert env.reading(1, "10", "2040-01-10", period="2040-13").status == 422
    assert env.post("/meter-readings", json={"meter_type": "electric", "reading": "1"}).status == 422


def test_water_meter_reading_cannot_be_newly_recorded(env):
    y = env.next_year()
    room = env.room()
    r = env.reading(room["id"], "10", f"{y}-01-10", period=per(y, 1), meter="water")
    assert r.status == 400 and r.error == "water_reading_retired", repr(r)
    b = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": [
        {"room_id": room["id"], "meter_type": "water", "reading": "1", "reading_date": f"{y}-01-10"}]})
    assert b.status == 400 and b.error == "water_reading_retired"


def test_same_month_duplicate_reading_rejected(env):
    y = env.next_year()
    room, _ = _year_lease(env, y)
    assert env.reading(room["id"], "10", f"{y}-01-10", period=per(y, 1)).status == 200
    r = env.reading(room["id"], "20", f"{y}-01-20", period=per(y, 1))
    assert r.status == 400 and r.error == "meter_reading_duplicate"


# ------------------------------------------------------------------ 读数舍入（3 位小数入参，U-15）
@pytest.mark.parametrize("raw,stored", [("100.125", "100.13"), ("100.124", "100.12"), ("100.005", "100.01"),
                                        ("100.135", "100.14"), ("100.9999", "101.00"), ("100.10", "100.10")])
def test_three_decimal_reading_amount_consistent_with_stored_usage(env, raw, stored):
    """读数统一两位小数：入参先 HALF_UP 量化（100.125 → 100.13），再算用量与金额，
    落库读数、用量 × 单价、金额三者恒等。例：上次 100、本次 100.125 → 读数 100.13、用量 0.13、
    金额 0.13×1.5 = 0.195 → 0.20（若按未量化的 0.125×1.5 = 0.1875 → 0.19 就差 1 分，即原 BUG-06）。"""
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], raw, f"{y}-01-28", period=per(y, 1))
    assert r.status == 200, repr(r)
    env.generate_ok(per(y, 1))  # 先出账：读数有金额而无承载账单会让自检第 6 项报红，污染后面的用例
    rd = env.readings(room["id"])[-1]
    usage = D(stored) - D("100")
    exp_amount = amount_ref(usage, "1.50")
    assert money(rd["reading"]) == money(stored) and money(r.data["reading"]) == money(stored)
    assert money(rd["usage_amount"]) == money(usage)
    assert money(rd["amount"]) == exp_amount, (rd["amount"], usage)
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == ({"rent": money("1000"), "electric": exp_amount} if exp_amount else {"rent": money("1000")})
    # 下一条读数以量化后的值为上次读数（整条链同一口径）
    r2 = env.reading(room["id"], "200", f"{y}-02-28", period=per(y, 2))
    assert money(r2.data["previous_reading"]) == money(stored)
    assert money(r2.data["amount"]) == amount_ref(D("200") - D(stored), "1.50")
    env.generate_ok(per(y, 2))


def test_three_decimal_reading_update_is_quantized_too(env):
    """改读数（PUT）同样先量化：1100 → 改成 1100.555 → 落库 1100.56，用量 100.56 × 1.5 = 150.84。"""
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
    rd = env.reading(room["id"], "1100", f"{y}-01-28", period=per(y, 1)).data
    env.generate_ok(per(y, 1))
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "1100.555"})
    assert r.status == 200, repr(r)
    assert money(r.data["reading"]) == money("1100.56") and money(r.data["usage_amount"]) == money("100.56")
    assert money(r.data["amount"]) == money("150.84")  # 100.56 × 1.5 = 150.84
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1)))["electric"] == money("150.84")


# ------------------------------------------------------------------ 金额上限（U-16，原 BUG-07）
def test_huge_usage_reading_rejected_cleanly_not_500(env):
    """读数跨度极大：用量×单价超过 DECIMAL(10,2) → 400 amount_over_limit（不是 500），读数不落库；
    恰好等于上限的金额可以录（66666666.66 × 1.5 = 99999999.99）。"""
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "0", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], "70000000", f"{y}-01-28", period=per(y, 1))  # 7000 万度 × 1.5 = 1.05 亿 > 9999 万
    assert r.status == 400 and r.error == "amount_over_limit", f"期望 400 amount_over_limit，实际 {r!r}"
    assert "上限" in (r.message or "")
    assert len(env.readings(room["id"])) == 1
    ok = env.reading(room["id"], "66666666.66", f"{y}-01-28", period=per(y, 1))
    assert ok.status == 200 and money(ok.data["amount"]) == money("99999999.99"), repr(ok)
    # 批量录入同样按行拒绝
    b = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": [
        {"room_id": room["id"], "meter_type": "electric", "reading": "80000000", "reading_date": f"{y}-01-28"}]})
    assert b.status == 200 and b.data["updated"] == 0 and len(b.data["errors"]) == 1, repr(b)
    # 收尾：改回小读数并出账，免得「有金额的读数没有承载账单」或亿级金额叠租金超限
    assert env.put(f"/meter-readings/{ok.data['id']}", json={"reading": "100"}).status == 200
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000"), "electric": money("150")}


# ------------------------------------------------------------------ 已结清锁定 / 部分收款 / 联动
def _month_setup(env, y, months=3, base="1000", step=100, price=None):
    """房间 + 全年合同 + 基准读数 + 前 months 个月读数（每月 +step 度）+ 出账。返回 (room, lease, {月: 账单})"""
    room, lease = _year_lease(env, y, price=price)
    env.reading(room["id"], base, f"{y - 1}-12-31", period=f"{y - 1}-12")
    cur = D(base)
    for m in range(1, months + 1):
        cur += step
        r = env.reading(room["id"], str(cur), f"{y}-{m:02d}-28", period=per(y, m))
        assert r.status == 200, repr(r)
    for m in range(1, months + 1):
        env.generate_ok(per(y, m))
    return room, lease


def test_paid_bill_locks_reading_edit(env):
    y = env.next_year()
    room, lease = _month_setup(env, y, months=2)
    b1 = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(b1["amount_due"]) == money("1150")  # 1000 + 100×1.5
    assert env.pay(b1["id"], "1150").status == 200
    rd1 = [r for r in env.readings(room["id"]) if r["billing_month"] == per(y, 1)][0]
    r = env.put(f"/meter-readings/{rd1['id']}", json={"reading": str(D(rd1["reading"]) + 1)})
    assert r.status == 400 and r.error == "meter_reading_locked", repr(r)
    after = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(after["amount_due"]) == money("1150") and after["status"] == "paid"
    assert money([x for x in env.readings(room["id"]) if x["billing_month"] == per(y, 1)][0]["reading"]) == money(rd1["reading"])


def test_editing_reading_whose_next_month_is_paid_is_rejected(env):
    """改 1 月读数会牵动 2 月用量；2 月承载账单已结清 → 拒绝（meter_reading_next_locked）。"""
    y = env.next_year()
    room, lease = _month_setup(env, y, months=2)
    b2 = env.bill_of(lease["id"], "rent", per(y, 2))
    assert env.pay(b2["id"], money(b2["amount_due"])).status == 200
    rd1 = [r for r in env.readings(room["id"]) if r["billing_month"] == per(y, 1)][0]
    r = env.put(f"/meter-readings/{rd1['id']}", json={"reading": "1050"})
    assert r.status == 400 and r.error == "meter_reading_next_locked", repr(r)


def test_partial_payment_edit_below_received_rejected_above_ok(env):
    y = env.next_year()
    room, lease = _month_setup(env, y, months=1)
    b = env.bill_of(lease["id"], "rent", per(y, 1))  # 1150
    assert env.pay(b["id"], "1100").status == 200
    rd = env.readings(room["id"])[-1]  # 1100，用量 100
    # 改成 1050：用量 50 → 电费 75 → 应收 1075 < 已收 1100 → 拒绝
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "1050"})
    assert r.status == 400 and r.error == "meter_reading_below_received", repr(r)
    assert money(env.bill(b["id"])["amount_due"]) == money("1150")
    assert money(env.readings(room["id"])[-1]["reading"]) == money("1100")
    # 改成 1120：用量 120 → 电费 180 → 应收 1180，仍 partial，余额 80
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "1120"})
    assert r.status == 200, repr(r)
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("1180") and nb["status"] == "partial" and money(nb["amount_received"]) == money("1100")
    assert_invariants_green(env, "部分收款后改读数")


def test_edit_middle_reading_cascades_to_next_usage_and_both_bills(env):
    y = env.next_year()
    room, lease = _month_setup(env, y, months=3)  # 读数 1100/1200/1300，每月电费 150
    rds = {r["billing_month"]: r for r in env.readings(room["id"])}
    # 2 月读数 1200 → 1230：2 月用量 130、电费 195；3 月用量 70、电费 105
    r = env.put(f"/meter-readings/{rds[per(y, 2)]['id']}", json={"reading": "1230"})
    assert r.status == 200, repr(r)
    rds = {r["billing_month"]: r for r in env.readings(room["id"])}
    assert money(rds[per(y, 2)]["usage_amount"]) == money("130") and money(rds[per(y, 2)]["amount"]) == money("195.00")
    assert money(rds[per(y, 3)]["previous_reading"]) == money("1230") and money(rds[per(y, 3)]["usage_amount"]) == money("70")
    assert money(rds[per(y, 3)]["amount"]) == money("105.00")
    got = {m: lines_of(env.bill_of(lease["id"], "rent", per(y, m))).get("electric") for m in (1, 2, 3)}
    assert got == {1: money("150"), 2: money("195"), 3: money("105")}
    assert money(env.bill_of(lease["id"], "rent", per(y, 3))["amount_due"]) == money("1105")
    # 1 月读数 1100 → 1050：1 月用量 50（75）、2 月用量 180（270）
    assert env.put(f"/meter-readings/{rds[per(y, 1)]['id']}", json={"reading": "1050"}).status == 200
    got = {m: lines_of(env.bill_of(lease["id"], "rent", per(y, m))).get("electric") for m in (1, 2, 3)}
    assert got == {1: money("75"), 2: money("270"), 3: money("105")}
    assert_invariants_green(env, "级联改读数")


def test_edit_reading_above_next_reading_rejected(env):
    y = env.next_year()
    room, lease = _month_setup(env, y, months=3)
    rds = {r["billing_month"]: r for r in env.readings(room["id"])}
    r = env.put(f"/meter-readings/{rds[per(y, 2)]['id']}", json={"reading": "1300.01"})  # 3 月读数是 1300
    assert r.status == 400 and r.error == "meter_reading_above_next", repr(r)
    r = env.put(f"/meter-readings/{rds[per(y, 2)]['id']}", json={"reading": "1099.99"})  # 1 月读数是 1100
    assert r.status == 400 and r.error == "meter_reading_below_last", repr(r)
    # 恰好等于两端是允许的（用量 0 / 下一月用量 0）
    assert env.put(f"/meter-readings/{rds[per(y, 2)]['id']}", json={"reading": "1300"}).status == 200
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 3))) == {"rent": money("1000")}


def test_edit_nonexistent_reading_404_and_negative_422(env):
    assert env.put("/meter-readings/99999999", json={"reading": "1"}).status == 404
    y = env.next_year()
    room, lease = _month_setup(env, y, months=1)
    rd = env.readings(room["id"])[-1]
    assert env.put(f"/meter-readings/{rd['id']}", json={"reading": "-1"}).status == 422


def test_backfill_earlier_reading_makes_first_reading_billable(env):
    """补录比首条更早的读数：原来的「首条」有了上次读数，用量与金额补算，已出账的单同步。"""
    y = env.next_year()
    room, lease = _year_lease(env, y)
    env.reading(room["id"], "500", f"{y}-02-28", period=per(y, 2))  # 首条，不计费
    env.generate_ok(per(y, 2))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2))) == {"rent": money("1000")}
    r = env.reading(room["id"], "460", f"{y}-01-28", period=per(y, 1))  # 补 1 月（更早）
    assert r.status == 200 and r.data["usage_amount"] is None
    rds = {x["billing_month"]: x for x in env.readings(room["id"])}
    assert money(rds[per(y, 2)]["usage_amount"]) == money("40") and money(rds[per(y, 2)]["amount"]) == money("60.00")
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2)))["electric"] == money("60.00")
    assert_invariants_green(env, "补录更早读数")


def test_reading_outside_lease_is_vacant_not_billed(env):
    y = env.next_year()
    room = env.room()
    lease = env.lease(date(y, 3, 1), date(y, 8, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y}-02-20", period=per(y, 2))        # 起租前 → 空置期
    r = env.reading(room["id"], "150", f"{y}-09-10", period=per(y, 9))    # 到期后 → 空置期
    assert r.data["lease_id"] is None and money(r.data["amount"]) == money("75.00")  # 读数本身算了金额，但不属于任何合同
    for m in range(3, 9):
        env.generate_ok(per(y, m))
    for b in env.bills(lease["id"]):
        assert "electric" not in lines_of(b), b
    # 空置期读数不属于任何合同，自检第 6 项（抄表有金额必须有承载账单）按设计不把它当漏收
    assert_invariants_green(env, "空置期读数")


def test_explicit_lease_id_must_cover_reading_date(env):
    y = env.next_year()
    room = env.room()
    l1 = env.lease(date(y, 1, 1), date(y, 3, 31), "1000", room=room)
    other = env.room()
    l2 = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=other)
    r = env.reading(room["id"], "100", f"{y}-02-10", period=per(y, 2), lease_id=l2["id"])
    assert r.status == 400 and r.error == "meter_reading_lease_mismatch", repr(r)
    r = env.reading(room["id"], "100", f"{y}-06-10", period=per(y, 6), lease_id=l1["id"])
    assert r.status == 400 and r.error == "meter_reading_lease_mismatch", repr(r)


# ------------------------------------------------------------------ 批量录入
def test_batch_partial_failure_saves_good_rows_and_reports_bad_ones(env):
    y = env.next_year()
    good, g_lease = _year_lease(env, y, price="1.50")
    bad, b_lease = _year_lease(env, y, price="1.50")
    for room in (good, bad):
        env.reading(room["id"], "500", f"{y - 1}-12-31", period=f"{y - 1}-12")
    items = [
        {"room_id": good["id"], "meter_type": "electric", "reading": "540", "reading_date": f"{y}-01-28"},
        {"room_id": bad["id"], "meter_type": "electric", "reading": "499", "reading_date": f"{y}-01-28"},   # 小于上次
        {"room_id": 99999999, "meter_type": "electric", "reading": "10", "reading_date": f"{y}-01-28"},    # 房间不存在
    ]
    r = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": items})
    assert r.status == 200, repr(r)
    d = r.data
    assert d["created"] == 1 and d["updated"] == 0 and len(d["errors"]) == 2, d
    assert {e["room_id"] for e in d["errors"]} == {bad["id"], 99999999}
    assert money(env.readings(good["id"])[-1]["amount"]) == money("60.00")
    assert [x["billing_month"] for x in env.readings(bad["id"])] == [f"{y - 1}-12"]  # 失败行没有落库
    # 再提交一次同一批：good 变成更新（读数 540 → 560），仍只有一条
    items[0]["reading"] = "560"
    r2 = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": items})
    assert r2.data["created"] == 0 and r2.data["updated"] == 1
    assert money(env.readings(good["id"])[-1]["amount"]) == money("90.00") and len(env.readings(good["id"])) == 2
    env.generate_ok(per(y, 1))  # 读数有金额就得有承载账单，否则自检第 6 项报漏收
    assert lines_of(env.bill_of(g_lease["id"], "rent", per(y, 1)))["electric"] == money("90.00")
    assert_invariants_green(env, "批量抄表")


def test_batch_same_room_twice_rejected_as_whole(env):
    y = env.next_year()
    room, _ = _year_lease(env, y)
    it = {"room_id": room["id"], "meter_type": "electric", "reading": "10", "reading_date": f"{y}-01-28"}
    r = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": [it, dict(it, reading="20")]})
    assert r.status == 400 and r.error == "meter_batch_conflict", repr(r)
    assert env.readings(room["id"]) == []


def test_batch_row_rejected_after_edit_does_not_leave_half_saved_reading(env):
    """行级 savepoint：1 月读数改小会让 2 月（已结清）被牵动 → 该行被拒，读数不变、账单不变。"""
    y = env.next_year()
    room, lease = _month_setup(env, y, months=2)
    b2 = env.bill_of(lease["id"], "rent", per(y, 2))
    assert env.pay(b2["id"], money(b2["amount_due"])).status == 200
    before = [(r["billing_month"], r["reading"], r["amount"]) for r in env.readings(room["id"])]
    r = env.post("/meter-readings/batch", json={"period": per(y, 1), "items": [
        {"room_id": room["id"], "meter_type": "electric", "reading": "1050", "reading_date": f"{y}-01-28"}]})
    assert r.status == 200 and len(r.data["errors"]) == 1 and r.data["updated"] == 0, repr(r)
    assert before == [(x["billing_month"], x["reading"], x["amount"]) for x in env.readings(room["id"])]
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("1150")


def test_staff_can_record_readings(env):
    y = env.next_year()
    room, _ = _year_lease(env, y)
    r = env.call("POST", "/meter-readings", headers=env.hs, json={
        "room_id": room["id"], "meter_type": "electric", "reading": "10", "reading_date": f"{y}-01-28", "billing_month": per(y, 1)})
    assert r.status == 200, repr(r)


def test_reading_list_filters_and_money_two_decimals(env):
    y = env.next_year()
    room, _ = _month_setup(env, y, months=2)
    rows = env.readings(room["id"])
    assert len(rows) == 3
    for r in rows:
        for k in ("reading", "previous_reading", "usage_amount", "unit_price", "amount"):
            if r[k] is not None:
                assert D(r[k]) == money(r[k]), (k, r[k])
    assert env.ok("GET", "/meter-readings", params={"room_id": room["id"], "period": per(y, 1)})["total"] == 1


def test_reading_sent_as_json_number_is_quantized_like_string(env):
    """读数以 JSON 数字（非字符串）提交：150.005 在二进制浮点里略小于 150.005，仍应落 150.01（与字符串入参同口径），
    院落价 2.00 × 用量 20.01 = 40.02（清单 SC-57 同一组数字）。"""
    y = env.next_year()
    env.courtyard("P2", electric="2.00")
    room = env.room(rent="800", courtyard_key="P2")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "800", room=room)
    env.reading(room["id"], "130", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.post("/meter-readings", json={"room_id": room["id"], "meter_type": "electric", "reading": 150.005,
                                         "reading_date": f"{y}-01-28", "billing_month": per(y, 1)})
    assert r.status == 200, repr(r)
    assert (money(r.data["reading"]), money(r.data["usage_amount"]), money(r.data["amount"])) == (
        money("150.01"), money("20.01"), money("40.02"))
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("800"), "electric": money("40.02")}
