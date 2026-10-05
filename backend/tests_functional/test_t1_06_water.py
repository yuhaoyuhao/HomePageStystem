"""T1-06：水费按人计（ADR-0010）。

占用数据：自建房间 `T1-xxxx`；合同落在 `env.next_year()` 分配的 2040~2096 年（月付、无固定费用）；不碰 SC 场景
（SC-21/22/23 的水费记录已在 test_t1_01 对着清单逐条核对）。会改系统参数（水费单价）的用例都在 finally 里
还原成默认的 15 / 5，避免影响别的用例。

期望：水费 = 大人数 × 大人单价 + 小孩数 × 小孩单价（默认 15 / 5，元/人/月，独立手算）；单价在记录上存快照；
也可直接填金额；一份合同一个账期一条（重复录是覆盖）；承载账单已结清 → 锁定；应收低于已收 → 拒绝；
出账后录入/修改/删除同步承载账单；不在合同占用期内的账期不能录。

第二轮变化（D1/D8）：季付 / 半年付「水电杂费单」与固定费用相关的 4 个用例改成月付综合单的等价验证
（出账前录入被出账带上、出账后修改同步、重复出账不重复收水费、水电合并在一张单）；原 BUG-08（非月付水电杂费单删水费
留 0 元单）在月付路径的同类问题由 test_t1_03 的 U-17 用例覆盖，这里删除。
"""
from datetime import date
from decimal import Decimal
from contextlib import contextmanager

import pytest

from t1_helpers import D, assert_invariants_green, env, lines_of, money, per, round_half_up, settle_pending_bills
from fractions import Fraction

pytestmark = pytest.mark.usefixtures("settle_pending_bills")

DEFAULT = ("15", "5")


@contextmanager
def water_prices(env, adult, child):
    r = env.set_config(water_fee_per_adult=adult, water_fee_per_child=child)
    assert r.status == 200, repr(r)
    try:
        yield
    finally:
        env.set_config(water_fee_per_adult=DEFAULT[0], water_fee_per_child=DEFAULT[1])


def _lease(env, y, rent="1000", start=None, end=None, **kw):
    return env.lease(start or date(y, 1, 1), end or date(y, 12, 31), rent, **kw)


def _persons_amount(a, c, pa="15", pc="5") -> Decimal:
    return round_half_up(Fraction(a) * Fraction(D(pa)) + Fraction(c) * Fraction(D(pc)))


# ------------------------------------------------------------------ 人数 × 单价
CASES = [(1, 0), (2, 1), (3, 0), (1, 1), (2, 2), (4, 3), (5, 7), (10, 10), (20, 20), (1, 20), (20, 0)]


@pytest.mark.parametrize("a,c", CASES)
@pytest.mark.parametrize("prices", [DEFAULT, ("12.35", "4.15"), ("0", "0"), ("0.01", "999.99")], ids=["15-5", "12.35-4.15", "0-0", "0.01-999.99"])
def test_persons_amount_formula_and_bill_line(env, a, c, prices):
    y = env.next_year()
    lease = _lease(env, y)
    with water_prices(env, *prices):
        r = env.water(lease["id"], per(y, 1), adults=a, children=c)
    assert r.status == 200 and not r.data["errors"], repr(r)
    rec = r.data["saved"][0]
    exp = _persons_amount(a, c, *prices)
    assert money(rec["amount"]) == exp and rec["mode"] == "persons"
    assert (rec["adults"], rec["children"]) == (a, c)
    assert money(rec["adult_price"]) == money(prices[0]) and money(rec["child_price"]) == money(prices[1])
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    lines = lines_of(b)
    if exp == 0:
        assert "water" not in lines
    else:
        assert lines["water"] == exp
    assert money(b["amount_due"]) == money("1000") + exp


def test_children_omitted_means_zero(env):
    y = env.next_year()
    lease = _lease(env, y)
    r = env.water(lease["id"], per(y, 1), adults=3)
    rec = r.data["saved"][0]
    assert rec["children"] == 0 and money(rec["amount"]) == money("45")


# ------------------------------------------------------------------ 直接填金额
@pytest.mark.parametrize("amount,exp", [("7.50", "7.50"), ("0.01", "0.01"), ("7.505", "7.51"), ("7.504", "7.50"), ("100", "100.00"), ("99999999.99", "99999999.99")])
def test_amount_mode_values(env, amount, exp):
    y = env.next_year()
    # 1/31 起租、月租 0.01：1 月租金折算 0.00，综合单只有水费（U-14），99999999.99 才不会和租金叠加超限
    lease = _lease(env, y, rent="0.01", start=date(y, 1, 31))
    r = env.water(lease["id"], per(y, 1), amount=amount)
    assert r.status == 200 and not r.data["errors"], repr(r)
    rec = r.data["saved"][0]
    assert money(rec["amount"]) == money(exp) and rec["mode"] == "amount"
    assert rec["adults"] is None and rec["children"] is None and rec["adult_price"] is None
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == {"water": money(exp)} and money(b["amount_due"]) == money(exp)


@pytest.mark.parametrize("bad", ["-0.01", "-1", "99999999.995", "100000000"])
def test_amount_mode_rejects_negative_and_over_limit(env, bad):
    y = env.next_year()
    lease = _lease(env, y)
    r = env.water(lease["id"], per(y, 1), amount=bad)
    assert r.status == 200 and not r.data["saved"] and r.data["errors"][0]["code"] == "water_charge_input_invalid", repr(r)
    assert env.water_rec(lease["id"], per(y, 1)) is None


def test_amount_zero_is_allowed_and_adds_no_water_line(env):
    y = env.next_year()
    lease = _lease(env, y)
    r = env.water(lease["id"], per(y, 1), amount="0")
    assert r.status == 200 and money(r.data["saved"][0]["amount"]) == 0
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}


# ------------------------------------------------------------------ 人数边界 / 入参组合
@pytest.mark.parametrize("kw", [
    {"adults": 0}, {"adults": -1}, {"adults": 21}, {"adults": 1, "children": -1}, {"adults": 1, "children": 21},
    {"children": 1}, {"adults": 1, "amount": "5"}, {}, {"adults": 2, "children": 1, "amount": "1"}, {"amount": "5", "children": 0},
], ids=["a0", "a-1", "a21", "c-1", "c21", "child-only", "both", "neither", "all", "amount+children"])
def test_persons_input_validation_per_item(env, kw):
    y = env.next_year()
    lease = _lease(env, y)
    r = env.water(lease["id"], per(y, 1), **kw)
    assert r.status == 200, repr(r)  # 逐条校验：整批仍 200，失败条目进 errors
    assert not r.data["saved"] and len(r.data["errors"]) == 1, r.data
    assert r.data["errors"][0]["code"] == "water_charge_input_invalid", r.data["errors"]
    assert env.water_rec(lease["id"], per(y, 1)) is None


@pytest.mark.parametrize("kw", [{"adults": 1.5}, {"adults": "abc"}, {"amount": "abc"}, {"children": "x"}])
def test_non_numeric_or_fractional_headcount_is_422(env, kw):
    y = env.next_year()
    lease = _lease(env, y)
    r = env.water(lease["id"], per(y, 1), **kw)
    assert r.status == 422, repr(r)


@pytest.mark.parametrize("bad", ["2026-13", "2026-1", "202601", ""])
def test_water_batch_period_validation(env, bad):
    y = env.next_year()
    lease = _lease(env, y)
    assert env.post("/water-charges/batch", json={"period": bad, "items": [{"lease_id": lease["id"], "adults": 1}]}).status == 422


def test_boundary_headcounts_accepted(env):
    y = env.next_year()
    l1, l2 = _lease(env, y), _lease(env, y)
    assert env.water(l1["id"], per(y, 1), adults=1).data["saved"]
    assert money(env.water(l2["id"], per(y, 1), adults=20, children=20).data["saved"][0]["amount"]) == money("400")


# ------------------------------------------------------------------ 重复录同月 = 覆盖
def test_saving_same_month_twice_overwrites_single_record(env):
    y = env.next_year()
    lease = _lease(env, y)
    r1 = env.water(lease["id"], per(y, 1), adults=2, children=1).data["saved"][0]
    r2 = env.water(lease["id"], per(y, 1), adults=3, children=0).data["saved"][0]
    assert r1["id"] == r2["id"] and money(r2["amount"]) == money("45")
    rows = env.ok("GET", "/water-charges", params={"lease_id": lease["id"]})
    assert len(rows) == 1
    # 再切成直接填金额，还是同一条
    r3 = env.water(lease["id"], per(y, 1), amount="12").data["saved"][0]
    assert r3["id"] == r1["id"] and r3["mode"] == "amount" and money(r3["amount"]) == money("12")
    assert len(env.ok("GET", "/water-charges", params={"lease_id": lease["id"]})) == 1


def test_batch_same_lease_twice_ignores_second_and_other_items_saved(env):
    y = env.next_year()
    l1, l2 = _lease(env, y), _lease(env, y)
    r = env.post("/water-charges/batch", json={"period": per(y, 1), "items": [
        {"lease_id": l1["id"], "adults": 1}, {"lease_id": l1["id"], "adults": 5}, {"lease_id": l2["id"], "adults": 2},
        {"lease_id": 99999999, "adults": 1}]})
    assert r.status == 200
    assert len(r.data["saved"]) == 2
    codes = sorted(e["code"] for e in r.data["errors"])
    assert codes == ["lease_not_found", "water_charge_batch_duplicate"]
    assert money(env.water_rec(l1["id"], per(y, 1))["amount"]) == money("15")  # 第二条被忽略


# ------------------------------------------------------------------ 单价快照与模式切换
def test_price_snapshot_and_mode_switch_rules(env):
    y = env.next_year()
    lease = _lease(env, y)
    lid = lease["id"]
    try:
        r1 = env.water(lid, per(y, 1), adults=2, children=1).data["saved"][0]  # 默认价 15/5 → 35
        assert money(r1["amount"]) == money("35")
        assert env.set_config(water_fee_per_adult="20", water_fee_per_child="8").status == 200
        # 新月份用新价
        r2 = env.water(lid, per(y, 2), adults=2, children=1).data["saved"][0]
        assert money(r2["amount"]) == money("48") and money(r2["adult_price"]) == 20
        # 旧记录不受调价影响
        assert money(env.water_rec(lid, per(y, 1))["amount"]) == money("35")
        # 修改旧记录的人数：沿用首次录入的快照价 15/5（而不是现价 20/8）
        r1b = env.water(lid, per(y, 1), adults=3, children=0).data["saved"][0]
        assert money(r1b["amount"]) == money("45") and money(r1b["adult_price"]) == 15 and money(r1b["child_price"]) == 5
        # 切成直接填金额：快照清空
        r1c = env.water(lid, per(y, 1), amount="10").data["saved"][0]
        assert r1c["adult_price"] is None and r1c["child_price"] is None and money(r1c["amount"]) == money("10")
        # 再切回按人数：按**当前**单价重新取快照（20/8）
        r1d = env.water(lid, per(y, 1), adults=1, children=1).data["saved"][0]
        assert money(r1d["amount"]) == money("28") and money(r1d["adult_price"]) == 20
        # 删除后重录 → 当前价
        rec2 = env.water_rec(lid, per(y, 2))
        assert env.delete(f"/water-charges/{rec2['id']}").status == 200
        r2b = env.water(lid, per(y, 2), adults=1).data["saved"][0]
        assert money(r2b["amount"]) == money("20")
    finally:
        env.set_config(water_fee_per_adult=DEFAULT[0], water_fee_per_child=DEFAULT[1])


def test_changing_lease_headcount_does_not_touch_recorded_water(env):
    y = env.next_year()
    lease = _lease(env, y, adults=2, children=1)
    rec = env.water(lease["id"], per(y, 1), adults=2, children=1).data["saved"][0]
    r = env.call("PATCH", f"/leases/{lease['id']}", json={"adults": 4, "children": 2})
    assert r.status == 200, repr(r)
    assert money(env.water_rec(lease["id"], per(y, 1))["amount"]) == money(rec["amount"]) == money("35")
    # 抄表页预填取合同人数
    sheet = env.ok("GET", "/meter-readings/sheet", params={"period": per(y, 1)})
    row = [x for x in sheet if x["lease_id"] == lease["id"]]
    # 待生效合同不在抄表页（只列占用中的合同）：不强求有行；有的话预填人数要是 4/2
    for x in row:
        assert x["water"]["default_adults"] == 4 and x["water"]["default_children"] == 2


@pytest.mark.parametrize("body", [{"adults": 0}, {"adults": 21}, {"children": -1}, {"children": 21}, {}, {"adults": "x"}])
def test_patch_lease_headcount_validation(env, body):
    y = env.next_year()
    lease = _lease(env, y)
    assert env.call("PATCH", f"/leases/{lease['id']}", json=body).status == 422


@pytest.mark.parametrize("a,c", [(0, 0), (21, 0), (1, -1), (1, 21)])
def test_sign_lease_headcount_validation(env, a, c):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", adults=a, children=c)
    assert r.status == 422, repr(r)


# ------------------------------------------------------------------ 占用期
def test_water_only_for_periods_inside_lease(env):
    y = env.next_year()
    lease = _lease(env, y, start=date(y, 3, 10), end=date(y, 6, 20))
    for p in (per(y, 2), per(y, 7), per(y + 1, 1)):
        r = env.water(lease["id"], p, adults=1)
        assert not r.data["saved"] and r.data["errors"][0]["code"] == "water_charge_period_invalid", (p, r.data)
    for p in (per(y, 3), per(y, 6)):  # 起租月、结束月都在占用期内
        assert env.water(lease["id"], p, adults=1).data["saved"], p


# ------------------------------------------------------------------ 出账前后：同步承载账单
def test_record_after_billing_syncs_monthly_combined_bill_and_delete_reverts(env):
    y = env.next_year()
    lease = _lease(env, y)
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(b["amount_due"]) == money("1000")
    rec = env.water(lease["id"], per(y, 1), adults=2, children=1).data["saved"][0]
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == {"rent": money("1000"), "water": money("35")} and money(b["amount_due"]) == money("1035")
    r = env.put(f"/water-charges/{rec['id']}", json={"adults": 2, "children": 0})
    assert r.status == 200 and money(r.data["amount"]) == money("30")
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("1030")
    r = env.put(f"/water-charges/{rec['id']}", json={"amount": "7.50"})
    assert r.status == 200 and r.data["mode"] == "amount"
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("1007.50")
    assert env.delete(f"/water-charges/{rec['id']}").status == 200
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == {"rent": money("1000")} and money(b["amount_due"]) == money("1000")
    assert b["status"] == "unpaid"  # 租金还在：删水费不会把整张单作废（对照 U-17 的 0 元单）
    assert_invariants_green(env, "水费同步")


def test_record_before_billing_is_included_when_generated(env):
    """出账前先录 2 月水费（1 大 2 小 = 25），出 1、2 月：只有 2 月综合单带水费；之后修改同步到这张单。"""
    y = env.next_year()
    lease = _lease(env, y)
    env.water(lease["id"], per(y, 2), adults=1, children=2)   # 15+10=25
    env.generate_ok(per(y, 1))
    env.generate_ok(per(y, 2))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2))) == {"rent": money("1000"), "water": money("25")}
    rec = env.water_rec(lease["id"], per(y, 2))
    assert env.put(f"/water-charges/{rec['id']}", json={"adults": 2}).status == 200
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2))) == {"rent": money("1000"), "water": money("30")}
    assert_invariants_green(env, "出账前录水费")


def test_water_not_billed_twice_on_repeated_generate(env):
    """水费只进当月综合单一次：出账两遍、再补录别的月份，合计水费仍是 35（历史上「水费收两次」的判定点）。"""
    y = env.next_year()
    lease = _lease(env, y, rent="900")
    env.water(lease["id"], per(y, 1), adults=2, children=1)
    env.generate_ok(per(y, 1))
    env.generate_ok(per(y, 1))
    bills = env.bills(lease["id"])
    assert len(bills) == 1
    assert sum(lines_of(b).get("water", Decimal("0")) for b in bills) == money("35"), [(b["type"], b["period"], lines_of(b)) for b in bills]
    assert money(bills[0]["amount_due"]) == money("935")


# ------------------------------------------------------------------ 结清锁定 / 部分收款
def test_paid_carrier_locks_water_edit_and_delete(env):
    y = env.next_year()
    lease = _lease(env, y)
    env.water(lease["id"], per(y, 1), adults=2, children=1)
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(b["amount_due"]) == money("1035")
    assert env.pay(b["id"], "1035").status == 200
    rec = env.water_rec(lease["id"], per(y, 1))
    assert rec["locked"] is True
    r = env.water(lease["id"], per(y, 1), adults=1)
    assert r.status == 200 and r.data["errors"][0]["code"] == "water_charge_locked", repr(r)
    r = env.put(f"/water-charges/{rec['id']}", json={"adults": 1})
    assert r.status == 400 and r.error == "water_charge_locked"
    r = env.delete(f"/water-charges/{rec['id']}")
    assert r.status == 400 and r.error == "water_charge_locked"
    after = env.bill(b["id"])
    assert money(after["amount_due"]) == money("1035") and after["status"] == "paid"
    assert money(env.water_rec(lease["id"], per(y, 1))["amount"]) == money("35")


def test_partial_payment_water_edit_rules(env):
    y = env.next_year()
    lease = _lease(env, y)
    env.water(lease["id"], per(y, 1), adults=2, children=1)  # 35
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))          # 1035
    assert env.pay(b["id"], "1020").status == 200
    rec = env.water_rec(lease["id"], per(y, 1))
    # 改成 2 大人（30）→ 应收 1030 ≥ 已收 1020 → 允许
    assert env.put(f"/water-charges/{rec['id']}", json={"adults": 2}).status == 200
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("1030") and nb["status"] == "partial"
    # 改成 5 元 → 应收 1005 < 已收 1020 → 拒绝，记录与账单都不变
    r = env.put(f"/water-charges/{rec['id']}", json={"amount": "5"})
    assert r.status == 400 and r.error == "water_charge_below_received", repr(r)
    assert money(env.water_rec(lease["id"], per(y, 1))["amount"]) == money("30")
    assert money(env.bill(b["id"])["amount_due"]) == money("1030")
    # 有收款时不能删水费
    r = env.delete(f"/water-charges/{rec['id']}")
    assert r.status == 400 and r.error == "water_charge_locked"
    # 恰好改到应收 = 已收：租金 1000 + 水费 20 → 结清
    assert env.put(f"/water-charges/{rec['id']}", json={"amount": "20"}).status == 200
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("1020") and nb["status"] == "paid", (nb["amount_due"], nb["status"])
    assert_invariants_green(env, "部分收款后改水费")


def test_batch_reports_locked_and_below_received_per_item_without_partial_save(env):
    y = env.next_year()
    l1, l2 = _lease(env, y), _lease(env, y)
    for l in (l1, l2):
        env.water(l["id"], per(y, 1), adults=2, children=1)
    env.generate_ok(per(y, 1))
    b1 = env.bill_of(l1["id"], "rent", per(y, 1))
    env.pay(b1["id"], "1035")
    b2 = env.bill_of(l2["id"], "rent", per(y, 1))
    env.pay(b2["id"], "1030")
    r = env.post("/water-charges/batch", json={"period": per(y, 1), "items": [
        {"lease_id": l1["id"], "adults": 1}, {"lease_id": l2["id"], "amount": "1"}]})
    assert r.status == 200 and not r.data["saved"], repr(r)
    assert sorted(e["code"] for e in r.data["errors"]) == ["water_charge_below_received", "water_charge_locked"]
    assert money(env.water_rec(l1["id"], per(y, 1))["amount"]) == money("35")
    assert money(env.water_rec(l2["id"], per(y, 1))["amount"]) == money("35")  # 失败条目的写入被 savepoint 回滚
    assert money(env.bill(b2["id"])["amount_due"]) == money("1035")


def test_water_amount_zero_on_existing_bill_removes_line(env):
    y = env.next_year()
    lease = _lease(env, y)
    env.generate_ok(per(y, 1))
    env.water(lease["id"], per(y, 1), adults=1)
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("1015")
    env.water(lease["id"], per(y, 1), amount="0")
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == {"rent": money("1000")} and money(b["amount_due"]) == money("1000")


def test_water_with_electric_sum_in_one_bill(env):
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.20")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "150", f"{y}-01-28", period=per(y, 1))
    env.water(lease["id"], per(y, 1), adults=1, children=1)
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert lines_of(b) == {"rent": money("1000"), "water": money("20"), "electric": money("60")}   # 50 度 × 1.20
    assert money(b["amount_due"]) == money("1080")
    assert_invariants_green(env, "水电合并")


# ------------------------------------------------------------------ 系统参数：水费单价
@pytest.mark.parametrize("value", ["-1", "-0.01", "1000.01", "12.345", "abc", "", "NaN"])
def test_config_water_price_validation(env, value):
    r = env.set_config(water_fee_per_adult=value)
    assert r.status == 400, f"{value!r} -> {r!r}"
    r = env.set_config(water_fee_per_child=value)
    assert r.status == 400, f"{value!r} -> {r!r}"


@pytest.mark.parametrize("value", ["0", "0.01", "1000", "15.5", "999.99"])
def test_config_water_price_valid_values_roundtrip(env, value):
    try:
        assert env.set_config(water_fee_per_adult=value).status == 200
        cfg = env.ok("GET", "/config")
        assert D(cfg["water_fee_per_adult"]["value"]) == D(value)
    finally:
        env.set_config(water_fee_per_adult=DEFAULT[0], water_fee_per_child=DEFAULT[1])


def test_config_water_price_staff_forbidden_and_unknown_key(env):
    r = env.call("PUT", "/config", headers=env.hs, json={"items": {"water_fee_per_adult": "99"}})
    assert r.status == 403, repr(r)
    assert env.put("/config", json={"items": {"water_fee_per_adlt": "9"}}).status == 400


def test_water_price_zero_gives_zero_amount_and_no_line(env):
    y = env.next_year()
    lease = _lease(env, y)
    with water_prices(env, "0", "0"):
        rec = env.water(lease["id"], per(y, 1), adults=3, children=2).data["saved"][0]
    assert money(rec["amount"]) == 0
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}


# ------------------------------------------------------------------ 列表 / 权限 / 不存在
def test_list_filters_and_locked_flag(env):
    y = env.next_year()
    lease = _lease(env, y)
    env.water(lease["id"], per(y, 1), adults=1)
    env.water(lease["id"], per(y, 2), adults=2)
    rows = env.ok("GET", "/water-charges", params={"lease_id": lease["id"]})
    assert [r["billing_month"] for r in rows] == [per(y, 2), per(y, 1)] and not any(r["locked"] for r in rows)
    assert len(env.ok("GET", "/water-charges", params={"lease_id": lease["id"], "period": per(y, 1)})) == 1
    assert env.get("/water-charges", params={"period": "2026-13"}).status == 422


def test_update_delete_nonexistent_and_staff_allowed(env):
    assert env.put("/water-charges/99999999", json={"adults": 1}).status == 404
    assert env.delete("/water-charges/99999999").status == 404
    y = env.next_year()
    lease = _lease(env, y)
    r = env.call("POST", "/water-charges/batch", headers=env.hs, json={"period": per(y, 1), "items": [{"lease_id": lease["id"], "adults": 1}]})
    assert r.status == 200 and r.data["saved"], repr(r)


@pytest.mark.parametrize("body", [{"adults": 0}, {"adults": 21}, {"children": 1}, {"adults": 1, "amount": "5"}, {}, {"amount": "-1"}, {"adults": 1, "children": 21}])
def test_put_water_charge_validation(env, body):
    y = env.next_year()
    lease = _lease(env, y)
    env.water(lease["id"], per(y, 1), adults=1)
    rec = env.water_rec(lease["id"], per(y, 1))
    r = env.put(f"/water-charges/{rec['id']}", json=body)
    assert r.status in (400, 422), f"{body} -> {r!r}"
    assert money(env.water_rec(lease["id"], per(y, 1))["amount"]) == money("15")


# ------------------------------------------------------------------ 历史水表读数（上线前录的）仍计入老账期
def _insert_legacy_water_readings(room_id: int, lease_id: int, y: int):
    """水表读数接口已退役，历史读数只能按「上线前就存在的数据」直接写库（清单 SC-23 同法）：
    基准 100（空置期）→ 1 月 110（用量 10 × 4.50 = 45.00）→ 2 月 130（用量 20 × 4.50 = 90.00）。"""
    from app.core.database import SessionLocal
    from app.models.models import MeterReading

    db = SessionLocal()
    try:
        common = dict(room_id=room_id, meter_type="water", unit_price=D("4.50"))
        db.add(MeterReading(lease_id=None, reading=D("100"), previous_reading=None, usage_amount=None, amount=None,
                            reading_date=date(y - 1, 12, 31), billing_month=per(y - 1, 12), **common))
        db.add(MeterReading(lease_id=lease_id, reading=D("110"), previous_reading=D("100"), usage_amount=D("10"),
                            amount=D("45.00"), reading_date=date(y, 1, 28), billing_month=per(y, 1), **common))
        db.add(MeterReading(lease_id=lease_id, reading=D("130"), previous_reading=D("110"), usage_amount=D("20"),
                            amount=D("90.00"), reading_date=date(y, 2, 28), billing_month=per(y, 2), **common))
        db.commit()
    finally:
        db.close()


def test_legacy_water_meter_readings_add_to_water_records_and_stay_editable(env):
    y = env.next_year()
    room = env.room(rent="800", water_price="4.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "800", room=room)
    _insert_legacy_water_readings(room["id"], lease["id"], y)
    assert env.water(lease["id"], per(y, 1), amount="5").status == 200       # 1 月另有水费记录 5.00
    env.generate_ok(per(y, 1))
    env.generate_ok(per(y, 2))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("800"), "water": money("50")}   # 45 + 5
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2))) == {"rent": money("800"), "water": money("90")}
    wr = {r["billing_month"]: r for r in env.readings(room["id"], meter="water")}
    # 改 1 月历史读数 110 → 120：1 月用量 20（90）+ 记录 5 = 95；2 月用量被牵动 130−120 = 10（45）
    r = env.put(f"/meter-readings/{wr[per(y, 1)]['id']}", json={"reading": "120"})
    assert r.status == 200, repr(r)
    assert money(r.data["unit_price"]) == money("4.50") and money(r.data["amount"]) == money("90")
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1)))["water"] == money("95")
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 2)))["water"] == money("45")
    # 仍然不能新录水表读数
    r = env.reading(room["id"], "140", f"{y}-03-28", period=per(y, 3), meter="water")
    assert r.status == 400 and r.error == "water_reading_retired"
    # 1 月结清后，历史读数与水费记录都锁定
    b1 = env.bill_of(lease["id"], "rent", per(y, 1))
    env.pay(b1["id"], money(b1["amount_due"]))
    r = env.put(f"/meter-readings/{wr[per(y, 1)]['id']}", json={"reading": "125"})
    assert r.status == 400 and r.error in ("meter_reading_locked", "meter_reading_next_locked"), repr(r)
    rec = env.water_rec(lease["id"], per(y, 1))
    assert env.put(f"/water-charges/{rec['id']}", json={"amount": "1"}).status == 400
    assert_invariants_green(env, "历史水表读数")
