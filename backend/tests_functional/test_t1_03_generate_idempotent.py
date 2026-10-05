"""T1-03：出账的幂等 / 并发 / 账期边界与范围 / 乱序 / 作废后重出 / 金额上限跳过并报告 / 租金折算为 0 的综合单。

占用数据：自建房间 `T1-xxxx`；合同全部月付、无固定费用（D1/D8），落在 `env.next_year()` 分配的 2040~2096 年
（待生效）；金额上限用例固定用 2097 / 2098 / 2099 年（各自独立，免得亿级合同进入别的用例的账期）。不碰 SC 场景。

第二轮变化：
- 季付周期单相关用例删除（D1，只为验证已删除功能）；BUG-02/03（金额超 DECIMAL(10,2) → 500、整批回滚）按月付等价
  改造：月租上限 + 电费 / 月租 1000 + 水费近上限 → 期望 **200、该合同进 `skipped` 并说明原因、同账期其他合同照出**（U-11）；
- BUG-04（租金折算为 0 时整张单丢失）改成月付等价：月租 0.01 + 水费 → 只收水费的综合单（U-14）；
  并补「删掉唯一的水费后不留 0 元待收单」（U-17 月付路径，原 BUG-08 的同类问题）；
- BUG-01 账期 0000-01 → 422（U-13），并补账期范围 2000-01 ~ 2099-12 的边界。
"""
import threading
from datetime import date

import pytest

from t1_helpers import assert_invariants_green, env, lines_of, model_bills, money, per

PERIOD_BAD = ["2026-13", "2026-00", "2026-1", "202601", "26-01", "2026/01", "2026-01-01", " 2026-01", "abcd-ef", "",
              "20260-1", "0000-01", "1999-12", "1900-01", "2100-01", "2999-06", "9999-12"]


def _mk(env, year, rent="1000", start=None, end=None, pay_day=1, **kw):
    start = start or date(year, 1, 1)
    end = end or date(year, 12, 31)
    return env.lease(start, end, rent, pay_day=pay_day, **kw)


def _mine(resp_data: dict, room_id: int) -> list[dict]:
    return [b for b in resp_data["created"] if b["room_id"] == room_id]


# ------------------------------------------------------------------ 幂等
def test_generate_same_period_twice_creates_nothing_second_time(env):
    y = env.next_year()
    lease = _mk(env, y)
    first = env.generate_ok(f"{y}-03")
    mine1 = _mine(first, lease["room_id"])
    assert [b["type"] for b in mine1] == ["rent"] and money(mine1[0]["amount"]) == money("1000")
    assert first["skipped_count"] == 0 and first["skipped"] == []  # 正常出账没有跳过项
    before = env.bills(lease["id"])
    second = env.generate_ok(f"{y}-03")
    assert not _mine(second, lease["room_id"])
    after = env.bills(lease["id"])
    assert [(b["id"], b["amount_due"]) for b in before] == [(b["id"], b["amount_due"]) for b in after]
    assert_invariants_green(env, "重复出账后")


def test_generate_again_does_not_change_existing_bill_amount_even_after_synced_reading(env):
    """已有账单后抄表同步改了应收；再出账同一账期不得把金额改回出账时的值，也不得多开一张。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = _mk(env, y, room=room)
    assert env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12").status == 200
    env.generate_ok(f"{y}-01")
    b0 = env.bill_of(lease["id"], "rent", f"{y}-01")
    assert money(b0["amount_due"]) == money("1000")
    assert env.reading(room["id"], "180", f"{y}-01-30", period=f"{y}-01").status == 200  # 用量 80 × 1.5 = 120
    b1 = env.bill_of(lease["id"], "rent", f"{y}-01")
    assert money(b1["amount_due"]) == money("1120")
    r = env.generate_ok(f"{y}-01")
    assert not _mine(r, room["id"])
    b2 = env.bill_of(lease["id"], "rent", f"{y}-01")
    assert b2["id"] == b0["id"] and money(b2["amount_due"]) == money("1120")
    assert len(env.bills(lease["id"])) == 1
    assert_invariants_green(env, "抄表后再出账")


def test_generate_after_manual_adjust_keeps_adjusted_amount(env):
    y = env.next_year()
    lease = _mk(env, y)
    env.generate_ok(f"{y}-02")
    b = env.bill_of(lease["id"], "rent", f"{y}-02")
    r = env.update_bill(b["id"], amount_due="900.00")
    assert r.status == 200 and money(r.data["amount_due"]) == money("900")
    env.generate_ok(f"{y}-02")
    again = env.bill_of(lease["id"], "rent", f"{y}-02")
    assert again["id"] == b["id"] and money(again["amount_due"]) == money("900")
    assert lines_of(again) == {"rent": money("1000"), "discount": money("-100")}


def test_generate_after_raise_keeps_surcharge(env):
    """U-05：上调记 surcharge；再出账不改回原额、不多开单。"""
    y = env.next_year()
    lease = _mk(env, y)
    env.generate_ok(f"{y}-02")
    b = env.bill_of(lease["id"], "rent", f"{y}-02")
    assert env.update_bill(b["id"], amount_due="1200").status == 200
    env.generate_ok(f"{y}-02")
    again = env.bill_of(lease["id"], "rent", f"{y}-02")
    assert again["id"] == b["id"] and lines_of(again) == {"rent": money("1000"), "surcharge": money("200")}


# ------------------------------------------------------------------ 乱序出账
@pytest.mark.parametrize("rent,pay_day", [("1234.56", 15), ("999.99", 28), ("1000.01", 1)])
def test_generate_in_reverse_order_gives_same_bills_as_model(env, rent, pay_day):
    y = env.next_year()
    start, end = date(y, 1, 20), date(y, 8, 10)
    lease = env.lease(start, end, rent, pay_day=pay_day)
    for m in range(8, 0, -1):  # 8 月 → 1 月倒着出
        env.generate_ok(per(y, m))
    got = {(b["type"], b["period"]): b for b in env.bills(lease["id"])}
    exp = {(e["type"], e["period"]): e for e in model_bills(start, end, rent, pay_day)}
    assert set(got) == set(exp)
    for k, e in exp.items():
        assert money(got[k]["amount_due"]) == e["amount"], k
        assert got[k]["due_date"] == str(e["due"])
        assert lines_of(got[k]) == e["lines"]


# ------------------------------------------------------------------ 并发（U-10：不再 500）
def test_concurrent_generate_different_periods_all_200_and_end_state_correct(env):
    """并发出 6 个不同账期：全部 200（修复前偶发死锁 500）；每个账期恰好一张、金额正确（不重复、不丢）。"""
    y = env.next_year()
    lease = _mk(env, y)
    pers = [per(y, m) for m in range(1, 7)]
    out = {}

    def worker(p):
        out[p] = env.generate(p)

    ts = [threading.Thread(target=worker, args=(p,)) for p in pers]
    [t.start() for t in ts]
    [t.join(timeout=180) for t in ts]
    assert {p: r.status for p, r in out.items()} == {p: 200 for p in pers}, {p: repr(r)[:160] for p, r in out.items()}
    bs = env.bills(lease["id"])
    assert sorted(b["period"] for b in bs) == pers
    assert all(money(b["amount_due"]) == money("1000") for b in bs)


# ------------------------------------------------------------------ 账期格式与范围（U-13：年份只允许 2000~2099）
@pytest.mark.parametrize("bad", PERIOD_BAD)
def test_generate_rejects_malformed_or_out_of_range_period(env, bad):
    r = env.generate(bad)
    assert r.status == 422, f"{bad!r} -> {r!r}"


def test_generate_missing_period_is_422(env):
    assert env.post("/bills/generate", json={}).status == 422


def test_generate_period_year_0000_is_client_error_not_500(env):
    """原 BUG-01（U-13）：`0000-01` 过了格式校验进 date(0,1,1) → 500；现在 422。"""
    r = env.generate("0000-01")
    assert r.status == 422, f"期望 422，实际 {r.status} {r.error} {r.text[:120]}"


@pytest.mark.parametrize("p", ["2000-01", "2010-06", "2035-12"])
def test_generate_in_range_periods_without_leases_are_harmless(env, p):
    """范围内但没有合同的账期（T1 合同在 2026~2032、2040~2099；场景数据在 2025~2029）：200、不出任何账。"""
    before = env.ok("GET", "/bills", params={"page_size": 1})["summary"]["count"]
    r = env.generate(p)
    assert r.status == 200, repr(r)
    assert r.data["created_count"] == 0 and r.data["created"] == [] and r.data["skipped"] == []
    after = env.ok("GET", "/bills", params={"page_size": 1})["summary"]["count"]
    assert after == before


def test_generate_at_period_range_upper_bound_2099_12(env):
    """范围上界：合同到 2099-12-31，出 2099-12 账正常。"""
    lease = env.lease(date(2099, 11, 16), date(2099, 12, 31), "1000")
    env.generate_ok("2099-11")
    env.generate_ok("2099-12")
    got = {b["period"]: money(b["amount_due"]) for b in env.bills(lease["id"])}
    assert got == {"2099-11": money("500.00"), "2099-12": money("1000")}  # 11/16~11/30 = 15/30


def test_generate_before_lease_start_and_after_end_creates_nothing(env):
    y = env.next_year()
    lease = env.lease(date(y, 3, 10), date(y, 5, 20), "1000")
    for p in (f"{y}-01", f"{y}-02", f"{y}-06", f"{y}-07"):
        r = env.generate_ok(p)
        assert not _mine(r, lease["room_id"]), p
    assert env.bills(lease["id"]) == []
    for p in (f"{y}-03", f"{y}-05"):  # 首末月都出：首月 22/31，末月 20/31
        env.generate_ok(p)
    got = {b["period"]: money(b["amount_due"]) for b in env.bills(lease["id"])}
    assert got == {f"{y}-03": money("709.68"), f"{y}-05": money("645.16")}  # 1000×22÷31=709.677…，1000×20÷31=645.161…


def test_generate_requires_admin_and_login(env):
    r = env.call("POST", "/bills/generate", headers=env.hs, json={"period": "2040-01"})
    assert r.status == 403, repr(r)
    r = env.call("POST", "/bills/generate", headers={}, json={"period": "2040-01"})
    assert r.status in (401, 403), repr(r)


# ------------------------------------------------------------------ 作废后再生成
def test_void_unpaid_bill_then_generate_recreates_same_amount(env):
    y = env.next_year()
    lease = _mk(env, y)
    env.generate_ok(f"{y}-04")
    b = env.bill_of(lease["id"], "rent", f"{y}-04")
    assert env.post(f"/bills/{b['id']}/void").status == 200
    assert env.bills(lease["id"]) == []
    r = env.generate_ok(f"{y}-04")
    assert _mine(r, lease["room_id"]), "作废后应能重新出账"
    nb = env.bill_of(lease["id"], "rent", f"{y}-04")
    assert nb["id"] != b["id"] and money(nb["amount_due"]) == money("1000")
    voided = [x for x in env.bills(lease["id"], include_voided=True) if x["status"] == "voided"]
    assert len(voided) == 1
    assert_invariants_green(env, "作废重出后")


def test_cannot_void_paid_or_partial_bill_and_staff_cannot_void(env):
    y = env.next_year()
    lease = _mk(env, y)
    env.generate_ok(f"{y}-05")
    b = env.bill_of(lease["id"], "rent", f"{y}-05")
    assert env.call("POST", f"/bills/{b['id']}/void", headers=env.hs).status == 403
    assert env.pay(b["id"], "100").status == 200
    r = env.post(f"/bills/{b['id']}/void")
    assert r.status == 400 and r.error == "bill_void_has_payments", repr(r)
    b2 = env.bill_of(lease["id"], "rent", f"{y}-05")
    assert money(b2["amount_received"]) == money("100") and b2["status"] == "partial"


def test_void_twice_is_rejected(env):
    y = env.next_year()
    lease = _mk(env, y)
    env.generate_ok(f"{y}-06")
    b = env.bill_of(lease["id"], "rent", f"{y}-06")
    assert env.post(f"/bills/{b['id']}/void").status == 200
    r = env.post(f"/bills/{b['id']}/void")
    assert r.status == 400 and r.error == "bill_already_voided"


# ------------------------------------------------------------------ 金额上限：跳过并报告（U-11，原 BUG-02/03）
def _skipped_for(data: dict, lease_id: int) -> list[dict]:
    return [s for s in data.get("skipped") or [] if s["lease_id"] == lease_id]


def test_monthly_rent_at_max_plus_electric_is_skipped_and_reported_not_500(env):
    """月租 99999999.99（上限）+ 当月电费 1 度 × 1.50：综合单 100000001.49 > DECIMAL(10,2) 上限。
    期望：出账 200；这份合同进 `skipped`（lease_id / type=rent / 金额 / 原因写明超上限）、不建单；
    同账期另一份普通合同照常出账（修复前整批回滚、500）。把读数更正到用量 0 后再出账即可补出 99999999.99。"""
    y = 2097
    room = env.room(rent="1000", electric_price="1.50")
    big = env.lease(date(y, 1, 1), date(y, 12, 31), "99999999.99", room=room)
    good = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    assert env.reading(room["id"], "0", f"{y - 1}-12-31", period=f"{y - 1}-12").status == 200
    rd = env.reading(room["id"], "1", f"{y}-01-28", period=per(y, 1))
    assert rd.status == 200 and money(rd.data["amount"]) == money("1.50")
    r = env.generate(per(y, 1))
    assert r.status == 200, f"出账 {r.status} {r.error} {r.text[:160]}"
    sk = _skipped_for(r.data, big["id"])
    assert len(sk) == 1 and sk[0]["type"] == "rent", r.data["skipped"]
    assert money(sk[0]["amount"]) == money("100000001.49")          # 99999999.99 + 1.50（手算）
    assert sk[0]["room_id"] == room["id"] and "上限" in sk[0]["reason"]
    assert r.data["skipped_count"] == len(r.data["skipped"])
    assert env.bill_of(big["id"], "rent", per(y, 1)) is None
    assert not _mine(r.data, room["id"])
    gb = env.bill_of(good["id"], "rent", per(y, 1))
    assert gb is not None and money(gb["amount_due"]) == money("1000"), "一份合同超限不应连累同账期其他合同"
    # 更正读数（用量 0）→ 再出账补出整月租金
    assert env.put(f"/meter-readings/{rd.data['id']}", json={"reading": "0"}).status == 200
    r2 = env.generate_ok(per(y, 1))
    assert not _skipped_for(r2, big["id"])
    b = env.bill_of(big["id"], "rent", per(y, 1))
    assert money(b["amount_due"]) == money("99999999.99") and lines_of(b) == {"rent": money("99999999.99")}
    assert_invariants_green(env, "超限跳过后更正读数补出账")


def test_water_near_max_on_monthly_bill_is_skipped_and_other_leases_still_billed(env):
    """月租 1000 + 当月水费 99999999.99（直接填金额，单项合法）→ 综合单 100000999.99 超上限：跳过并报告；
    同账期两份普通合同照出。删掉这条水费后再出账，补出 1000 的租金单。"""
    y = 2098
    big = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    goods = [env.lease(date(y, 1, 1), date(y, 12, 31), r) for r in ("1500", "800")]
    w = env.water(big["id"], per(y, 2), amount="99999999.99")
    assert w.status == 200 and w.data["saved"], repr(w)
    r = env.generate(per(y, 2))
    assert r.status == 200, repr(r)
    sk = _skipped_for(r.data, big["id"])
    assert len(sk) == 1 and money(sk[0]["amount"]) == money("100000999.99"), r.data["skipped"]
    assert env.bill_of(big["id"], "rent", per(y, 2)) is None
    assert [money(env.bill_of(g["id"], "rent", per(y, 2))["amount_due"]) for g in goods] == [money("1500"), money("800")]
    rec = env.water_rec(big["id"], per(y, 2))
    assert env.delete(f"/water-charges/{rec['id']}").status == 200
    r2 = env.generate_ok(per(y, 2))
    assert [b["amount"] for b in _mine(r2, big["room_id"])] == [1000.0]
    assert_invariants_green(env, "水费超限跳过后删水费补出账")


def test_monthly_rent_at_exactly_max_is_billed_and_later_utility_over_max_is_400(env):
    """对照：月租恰为上限、无其他费用，合法、能出账（SC-49 同口径）。之后再录有金额的读数/水费会让这张单超限：
    同步时拒绝（400 amount_over_limit / 行级错误），不 500，读数与水费都不落库、账单不变（U-16）。"""
    y = 2099
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "99999999.99", room=room)
    assert env.reading(room["id"], "0", f"{y - 1}-12-31", period=f"{y - 1}-12").status == 200
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(b["amount_due"]) == money("99999999.99")
    r = env.reading(room["id"], "10", f"{y}-01-28", period=per(y, 1))
    assert r.status == 400 and r.error == "amount_over_limit", repr(r)
    assert [x["billing_month"] for x in env.readings(room["id"])] == [f"{y - 1}-12"]
    w = env.water(lease["id"], per(y, 1), adults=1)
    assert w.status == 200 and not w.data["saved"], repr(w)
    assert w.data["errors"][0]["code"] == "amount_over_limit", w.data["errors"]
    assert env.water_rec(lease["id"], per(y, 1)) is None
    assert money(env.bill(b["id"])["amount_due"]) == money("99999999.99")
    assert_invariants_green(env, "上限账单拒绝同步")


# ------------------------------------------------------------------ 租金折算为 0.00 的综合单（U-14 / U-17）
def test_monthly_prorated_rent_rounds_to_zero_still_bills_water(env):
    """原 BUG-04 的月付等价（U-14）：月租 0.01、3/31 起租（3 月只住 1 天：0.01×1÷31 = 0.0003 → 0.00），
    当月水费 1 大人 15.00。规则：月付综合单 = 租金 + 水电，租金为 0 也要出——应收 15.00、只有 water 行。"""
    y = env.next_year()
    lease = env.lease(date(y, 3, 31), date(y, 5, 31), "0.01")
    assert env.water(lease["id"], per(y, 3), adults=1).data["saved"]
    env.generate_ok(per(y, 3))
    b = env.bill_of(lease["id"], "rent", per(y, 3))
    assert b is not None, "3 月（住 1 天）水费 15.00 没有出账"
    assert money(b["amount_due"]) == money("15.00") and lines_of(b) == {"water": money("15.00")}
    assert b["due_date"] == f"{y}-03-31"
    # 4 月整月：0.01 + 水费
    env.water(lease["id"], per(y, 4), adults=2)
    env.generate_ok(per(y, 4))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 4))) == {"rent": money("0.01"), "water": money("30")}
    assert_invariants_green(env, "租金折算 0 的综合单")


def test_monthly_prorated_rent_zero_electric_only_bill(env):
    """同上，承载的是电费：月租 0.01、1/31 起租，读数 100→110 × 1.50 = 15.00 → 只有 electric 行的综合单。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 31), date(y, 3, 31), "0.01", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")  # 起租前的基准读数（空置期）
    rd = env.reading(room["id"], "110", f"{y}-01-31", period=per(y, 1))
    assert rd.status == 200 and rd.data["lease_id"] == lease["id"] and money(rd.data["amount"]) == money("15.00"), repr(rd)
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert b is not None and lines_of(b) == {"electric": money("15.00")}
    assert_invariants_green(env, "租金折算 0 的电费综合单")


def test_deleting_only_water_on_zero_rent_monthly_bill_does_not_leave_zero_unpaid_bill(env):
    """U-17 月付路径（原 BUG-08 同类问题）：租金折算为 0 的综合单只有水费 15，删掉这条水费后应收变 0——
    不能留一张 0 元、收不了也不会消失的「待收」单（期望：作废或删除）。之后重新录水费、再出账，按当时的水费重建。"""
    y = env.next_year()
    lease = env.lease(date(y, 3, 31), date(y, 5, 31), "0.01")
    env.water(lease["id"], per(y, 3), adults=1)
    env.generate_ok(per(y, 3))
    b = env.bill_of(lease["id"], "rent", per(y, 3))
    assert money(b["amount_due"]) == money("15")
    rec = env.water_rec(lease["id"], per(y, 3))
    assert env.delete(f"/water-charges/{rec['id']}").status == 200
    left = env.bill_of(lease["id"], "rent", per(y, 3))
    assert left is None, f"留下 0 元待收单：{left and (left['amount_due'], left['status'])}"
    assert env.bill(b["id"])["status"] == "voided"
    env.water(lease["id"], per(y, 3), amount="7.50")
    env.generate_ok(per(y, 3))
    nb = env.bill_of(lease["id"], "rent", per(y, 3))
    assert nb is not None and nb["id"] != b["id"] and lines_of(nb) == {"water": money("7.50")}
    assert_invariants_green(env, "0 元综合单删水费")


def test_tiny_rent_zero_proration_without_utility_creates_no_bill(env):
    """对照：同样的 0.01 月租只住 1 天、没有水电 → 折算 0.00 → 不出账（PRORATE-005：0 元不建单）。"""
    y = env.next_year()
    lease = env.lease(date(y, 3, 31), date(y, 4, 30), "0.01")
    env.generate_ok(f"{y}-03")
    assert env.bill_of(lease["id"], "rent", f"{y}-03") is None
    env.generate_ok(f"{y}-04")
    assert money(env.bill_of(lease["id"], "rent", f"{y}-04")["amount_due"]) == money("0.01")
