"""T1-08：舍入专项。

占用数据：自建房间 `T1-xxxx`，合同落在 `env.next_year()` 分配的 2040~2096 年（月付、无固定费用）；全库扫描类用例只读。不碰 SC 场景。

规则（ADR-0002 / CONTEXT / 清单 SC-09、SC-20、SC-57）：所有金额 HALF_UP 到分；**逐项舍入**——每个费用行项目各自舍入到分，
`amount_due` = 行项目（已舍入）之和，所以合计与明细之和必然一致（而不是先加总再舍入）；读数先量化到两位再算（U-15）。

第二轮变化：固定费用随 D8 取消，「逐项舍入」改用 租金 + 电费 + 水费 三行验证；周期单「逐月舍入再相加」用例随 D1 删除；
全库读数扫描去掉了原 BUG-06（三位小数读数）的豁免——U-15 修复后每条读数都必须满足 金额 = 落库用量 × 快照单价。
"""
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from t1_helpers import (
    D, assert_invariants_green, env, lines_of, money, per, prorate_ref, round_half_up, settle_pending_bills,
)

pytestmark = pytest.mark.usefixtures("settle_pending_bills")


# ------------------------------------------------------------------ 逐项舍入 vs 合计舍入
def test_rent_electric_water_each_rounded_total_is_sum_of_rounded_lines(env):
    """4/16 起租（30 天月，住 15 天）：租金 1000.01×15÷30 = 500.005 → 500.01；电费 1.25 度 × 0.10 = 0.125 → 0.13；
    水费直接填 7.505 → 7.51。逐项舍入合计 507.65；若先加总再舍入 500.005+0.125+7.505 = 507.635 → 507.64。系统口径是逐项。"""
    y = env.next_year()
    room = env.room(rent="1000.01", electric_price="0.10")
    lease = env.lease(date(y, 4, 16), date(y, 12, 31), "1000.01", room=room)
    env.reading(room["id"], "100", f"{y}-04-10", period=f"{y}-03")        # 起租前的基准读数（空置期）
    env.reading(room["id"], "101.25", f"{y}-04-28", period=per(y, 4))      # 用量 1.25 × 0.10 = 0.125 → 0.13
    env.water(lease["id"], per(y, 4), amount="7.505")                      # → 7.51
    env.generate_ok(per(y, 4))
    b = env.bill_of(lease["id"], "rent", per(y, 4))
    assert lines_of(b) == {"rent": money("500.01"), "electric": money("0.13"), "water": money("7.51")}
    assert money(b["amount_due"]) == money("507.65")
    assert sum(lines_of(b).values()) == money(b["amount_due"])
    assert_invariants_green(env, "逐项舍入")


@pytest.mark.parametrize("raw,stored,amount", [("101.245", "101.25", "0.13"), ("101.244", "101.24", "0.12"), ("101.255", "101.26", "0.13")])
def test_reading_quantized_before_amount_so_cents_never_drift(env, raw, stored, amount):
    """读数先 HALF_UP 到两位、再按落库用量算金额（U-15）：101.245 → 101.25、用量 1.25 × 0.10 = 0.125 → 0.13；
    101.244 → 101.24、用量 1.24 × 0.10 = 0.124 → 0.12；101.255 → 101.26、1.26 × 0.10 = 0.126 → 0.13。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="0.10")
    env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    r = env.reading(room["id"], raw, f"{y}-01-28", period=per(y, 1))
    assert r.status == 200, repr(r)
    assert (money(r.data["reading"]), money(r.data["usage_amount"]), money(r.data["amount"])) == (
        money(stored), money(stored) - money("100"), money(amount))
    env.generate_ok(per(y, 1))


# ------------------------------------------------------------------ 落库两位小数 / 行项目之和（全库扫描，只读）
def _all_bills(env):
    page, out = 1, []
    while True:
        d = env.ok("GET", "/bills", params={"page": page, "page_size": 200})
        out += d["items"]
        if len(out) >= d["total"] or not d["items"]:
            return out
        page += 1


def test_every_bill_in_db_is_two_decimals_and_equals_sum_of_lines(env):
    bills = _all_bills(env)
    assert len(bills) > 250  # 场景数据本身约 300 张；T1 性质测试之后有 1000+
    bad = []
    for b in bills:
        for k in ("amount_due", "amount_received"):
            if D(b[k]) != money(b[k]):
                bad.append((b["bill_no"], k, b[k]))
        total = sum((money(ln["amount"]) for ln in b["charge_lines"]), Decimal("0"))
        if total != money(b["amount_due"]):
            bad.append((b["bill_no"], "lines_sum", str(total), b["amount_due"]))
        if money(b["amount_due"]) < 0 or money(b["amount_received"]) < 0:
            bad.append((b["bill_no"], "negative"))
        for ln in b["charge_lines"]:
            if D(ln["amount"]) != money(ln["amount"]):
                bad.append((b["bill_no"], "line", ln))
        for k, v in (b["detail"] or {}).items():  # 落库的明细 JSON：金额键的值也必须是两位小数
            if isinstance(v, (int, float)) and D(v) != money(v):
                bad.append((b["bill_no"], "detail", k, v))
    assert not bad, bad[:10]


def test_every_meter_reading_and_water_record_is_two_decimals(env):
    page, bad, n = 1, [], 0
    while True:
        d = env.ok("GET", "/meter-readings", params={"page": page, "page_size": 200})
        for r in d["items"]:
            n += 1
            for k in ("reading", "previous_reading", "usage_amount", "unit_price", "amount"):
                if r[k] is not None and D(r[k]) != money(r[k]):
                    bad.append((r["id"], k, r[k]))
        if page * 200 >= d["total"]:
            break
        page += 1
    assert n > 30 and not bad, bad[:10]
    for w in env.ok("GET", "/water-charges"):
        assert D(w["amount"]) == money(w["amount"])


def test_reading_amount_equals_stored_usage_times_snapshot_price_for_every_reading(env):
    """全库读数（含三位小数入参、空置期读数、补办退租解除归属的读数）：金额 = 落库用量 × 快照单价（HALF_UP），
    落库用量 = 本次读数 − 上次读数。U-15 之后不再有例外。"""
    page, bad, n = 1, [], 0
    while True:
        d = env.ok("GET", "/meter-readings", params={"page": page, "page_size": 200})
        for r in d["items"]:
            if r["usage_amount"] is None or r["amount"] is None:
                continue
            n += 1
            exp = round_half_up(Fraction(D(r["usage_amount"])) * Fraction(D(r["unit_price"])))
            if money(r["amount"]) != exp or (r["previous_reading"] is not None and
                                             money(r["usage_amount"]) != money(r["reading"]) - money(r["previous_reading"])):
                bad.append((r["id"], r["room_no"], r["usage_amount"], r["unit_price"], r["amount"], str(exp)))
        if page * 200 >= d["total"]:
            break
        page += 1
    assert n > 20 and not bad, bad[:10]


# ------------------------------------------------------------------ 列表汇总 = 明细之和
@pytest.mark.parametrize("period", ["2031-01", "2031-02", "2031-03", "2031-07", "2031-12", "2032-02"])
def test_list_summary_equals_sum_of_items_for_period(env, period):
    """每个参数自己造一张目标账单，不能依赖前面性质测试的执行顺序或共享场景数据。"""
    start = date.fromisoformat(f"{period}-01")
    env.lease(start, start + timedelta(days=27), "1000")
    env.generate_ok(period)
    page, items = 1, []
    while True:
        d = env.ok("GET", "/bills", params={"period": period, "page": page, "page_size": 200})
        items += d["items"]
        summary = d["summary"]
        if len(items) >= d["total"] or not d["items"]:
            break
        page += 1
    assert items, f"测试本身应为 {period} 造出一张账单"
    live = [b for b in items if b["status"] != "voided"]
    assert len(items) == d["total"]
    due = sum((money(b["amount_due"]) for b in live), Decimal("0"))
    rec = sum((money(b["amount_received"]) for b in live), Decimal("0"))
    assert money(summary["total_due"]) == due and money(summary["total_received"]) == rec
    assert summary["count"] == len(live) and summary["status_counts"][""] == len(items)
    income = [b for b in live if b["counts_as_income"]]
    assert money(summary["income_due"]) == sum((money(b["amount_due"]) for b in income), Decimal("0"))
    remaining = sum((max(money(b["amount_due"]) - money(b["amount_received"]), Decimal("0")) for b in income), Decimal("0"))
    assert money(summary["income_remaining"]) == remaining


def test_list_filters_by_type_and_status_consistent(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 3, 31), "1000")
    for m in (1, 2, 3):
        env.generate_ok(per(y, m))
    env.manual_bill(lease["id"], "water", "60", f"{y}-02-10")
    env.pay(env.bill_of(lease["id"], "rent", per(y, 1))["id"], "1000")
    env.pay(env.bill_of(lease["id"], "rent", per(y, 2))["id"], "400.10")
    allb = env.bills(lease["id"])
    assert len(allb) == 4  # 3 张月租 + 1 张手工水费
    water = env.ok("GET", "/bills", params={"lease_id": lease["id"], "type": "water"})
    assert len(water["items"]) == 1 and money(water["summary"]["total_due"]) == money("60")
    paid = env.ok("GET", "/bills", params={"lease_id": lease["id"], "status": "paid"})
    assert [b["period"] for b in paid["items"]] == [per(y, 1)] and money(paid["summary"]["total_received"]) == money("1000")
    unpaid = env.ok("GET", "/bills", params={"lease_id": lease["id"], "status": "unpaid"})  # 未结清 = 待收 + 部分收款
    assert len(unpaid["items"]) == 3 and money(unpaid["summary"]["total_due"]) == money("2060")
    assert money(unpaid["summary"]["total_received"]) == money("400.10")
    assert money(unpaid["summary"]["income_remaining"]) == money("1659.90")   # 2060 − 400.10
    partial = env.ok("GET", "/bills", params={"lease_id": lease["id"], "status": "partial"})
    assert [b["period"] for b in partial["items"]] == [per(y, 2)]


def test_invariants_green_at_end_of_rounding_checks(env):
    assert_invariants_green(env, "舍入专项")


def test_export_rows_match_list_for_period(env):
    """账单导出 Excel：某账期的行数、应收合计与列表接口一致（导出的金额也是两位小数）。"""
    import io
    from openpyxl import load_workbook

    from app.api.v1 import bills as bills_module  # noqa: F401  （只为确认导出路由存在）

    period = "2031-05"
    d = env.ok("GET", "/bills", params={"period": period, "page_size": 200})
    r = env.c.get("/api/v1/bills/export", headers=env.h, params={"period": period})
    assert r.status_code == 200, r.text[:200]
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    assert len(rows) == d["total"] == int(r.headers["X-Total-Count"])
    assert sum((money(x[6]) for x in rows), Decimal("0")) == sum((money(b["amount_due"]) for b in d["items"]), Decimal("0"))
    assert all(D(x[6]) == money(x[6]) and D(x[7]) == money(x[7]) for x in rows)
