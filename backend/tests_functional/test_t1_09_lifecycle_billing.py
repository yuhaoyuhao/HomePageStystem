"""T1-09：合同生命周期与出账（过去起租补账期 / 超期占用 / 续约分月 / **超期补续约的账单承接 U-03** / 取消 /
换租月读数 / 抄表页 / 签约入参）。

占用数据：自建房间 `T1-xxxx`。它会造「已到期未退租」的合同与 2026 年已起租的在租合同，之后任何全局出账都会顺带给它们出账；
只对 ≤ 2026-09（今天所在月）的账期出账，避免动到 SC 场景在 10 月以后的状态；续约/换租月读数的用例落在
`env.next_year()` 的未来年份（待生效合同）。不碰 SC 场景（SC-53 的文档数字在 test_t1_01 / T2 处核对）。

第二轮变化：全部月付、无固定费用（D1/D8）；「季付超期后按月出 + 固定费水电杂费单」随 D1 删除；
原 BUG-10（到期未退补续约：旧合同超期单成孤儿、同月租金收两遍）去掉 xfail，并按 CONTEXT「超期占用」的承接规则补用例：
超期单连同读数、水费**改挂**到接续合同、租金按新条款重算、已收的钱跟着单据走、再出账不重复、降租时金额不动只记备注。
"""
from datetime import date

import pytest

from t1_helpers import (
    D, assert_invariants_green, dim, env, lines_of, model_bills, money, month_list, per, settle_pending_bills,
)

pytestmark = pytest.mark.usefixtures("settle_pending_bills")

TODAY_PERIOD = "2026-09"


def _gen_range(env, first, last):
    p = first
    y, m = map(int, p.split("-"))
    while per(y, m) <= last:
        env.generate_ok(per(y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1


def _renew(env, lease_id, end, **kw):
    r = env.post(f"/leases/{lease_id}/renew", json={"end_date": str(end), **kw})
    assert r.status == 200, repr(r)
    return r.data


# ------------------------------------------------------------------ 过去起租的在租合同：补出历史账期
PAST_CASES = [
    (date(2026, 1, 15), date(2026, 12, 31), "1000", 5),
    (date(2026, 1, 15), date(2026, 12, 31), "1234.56", 5),
    (date(2026, 1, 15), date(2026, 12, 31), "999.99", 28),
    (date(2026, 1, 15), date(2026, 12, 31), "1500.50", 1),
    (date(2026, 2, 28), date(2027, 2, 27), "1000", 1),
    (date(2026, 3, 31), date(2027, 3, 30), "1000.01", 15),
    (date(2026, 8, 31), date(2027, 8, 30), "1000", 10),
    (date(2026, 9, 1), date(2027, 8, 31), "1000", 1),
]


@pytest.fixture(scope="module")
def past_world(env):
    leases = [env.lease(c[0], c[1], c[2], pay_day=c[3]) for c in PAST_CASES]
    _gen_range(env, "2026-01", TODAY_PERIOD)
    return leases


@pytest.mark.parametrize("i", range(len(PAST_CASES)), ids=[f"{c[0]}|{c[2]}|d{c[3]}" for c in PAST_CASES])
def test_past_started_lease_backfilled_history_matches_model(env, past_world, i):
    start, end, rent, pay_day = PAST_CASES[i]
    lease = past_world[i]
    assert lease["status"] in ("active", "expiring")
    exp = {(e["type"], e["period"]): e for e in model_bills(start, end, rent, pay_day) if e["period"] <= TODAY_PERIOD}
    got = {(b["type"], b["period"]): b for b in env.bills(lease["id"])}
    assert set(got) == set(exp), f"多 {sorted(set(got) - set(exp))} 缺 {sorted(set(exp) - set(got))}"
    for k, e in exp.items():
        assert money(got[k]["amount_due"]) == e["amount"], k
        assert got[k]["due_date"] == str(e["due"]), k
        assert lines_of(got[k]) == e["lines"], k
        if got[k]["due_date"] < "2026-09-29":
            assert got[k]["effective_status"] == "overdue", (k, got[k]["effective_status"])  # 过了应缴日未收 = 逾期


def test_lease_detail_unpaid_amount_matches_open_bills(env, past_world):
    for lease in past_world:
        d = env.ok("GET", f"/leases/{lease['id']}")
        open_total = sum((money(b["amount_due"]) - money(b["amount_received"]) for b in env.bills(lease["id"])
                          if b["status"] in ("unpaid", "partial")), D(0))
        assert money(d["unpaid_amount"]) == open_total
        assert len(d["bills"]) == len(env.bills(lease["id"], include_voided=True))


def test_past_world_invariants(env, past_world):
    assert_invariants_green(env, "过去起租合同补账期")


# ------------------------------------------------------------------ 超期占用：到期未退，到期月之后按月租整月逐月出
def test_overstay_months_billed_full_month_monthly(env):
    room = env.room(rent="1000")
    lease = env.lease(date(2026, 3, 1), date(2026, 6, 30), "1000", room=room)
    assert env.ok("GET", f"/leases/{lease['id']}")["status"] == "expired"
    _gen_range(env, "2026-03", TODAY_PERIOD)
    got = {b["period"]: b for b in env.bills(lease["id"])}
    assert sorted(got) == [per(2026, m) for m in range(3, 10)]
    for m in range(3, 10):  # 3~6 月租期内整月；7~9 月超期占用整月 —— 每月 1000
        b = got[per(2026, m)]
        assert lines_of(b) == {"rent": money("1000")}, (m, lines_of(b))
        assert b["due_date"] == f"2026-{m:02d}-01"
    for m in (7, 8, 9):
        assert "超期占用" in got[per(2026, m)]["remark"]
    assert "超期占用" not in got[per(2026, 6)]["remark"]


def test_overstay_midmonth_expiry_end_month_prorated_then_full_months(env):
    """6/20 到期：6 月按天折算 20/30，7、8、9 月（人还住着）整月。"""
    room = env.room(rent="1000")
    lease = env.lease(date(2026, 3, 1), date(2026, 6, 20), "1000", room=room)
    _gen_range(env, "2026-06", TODAY_PERIOD)
    got = {b["period"]: money(b["amount_due"]) for b in env.bills(lease["id"])}
    assert got == {"2026-06": money("666.67"), "2026-07": money("1000"), "2026-08": money("1000"), "2026-09": money("1000")}


# ------------------------------------------------------------------ 续约：同月两份合同按天分摊
def test_renewal_with_terminated_predecessor_splits_the_month(env):
    """A 6/1~9/15，9 月办续约 B（9/16 起，月租 1200）：A 收口为已退租；9 月两份合同各按 15/30 折算（500 + 600）。"""
    room = env.room(rent="1000")
    a = env.lease(date(2026, 6, 1), date(2026, 9, 15), "1000", room=room)
    b = _renew(env, a["id"], date(2027, 3, 31), rent_price="1200")
    assert b["start_date"] == "2026-09-16" and b["status"] == "active" and b["payment_cycle"] == "monthly"
    assert env.ok("GET", f"/leases/{a['id']}")["status"] == "terminated"
    _gen_range(env, "2026-06", TODAY_PERIOD)
    for m in (6, 7, 8):
        assert lines_of(env.bill_of(a["id"], "rent", per(2026, m))) == {"rent": money("1000")}
    a9, b9 = env.bill_of(a["id"], "rent", "2026-09"), env.bill_of(b["id"], "rent", "2026-09")
    assert lines_of(a9) == {"rent": money("500")}      # 9/1~9/15 = 15/30
    assert lines_of(b9) == {"rent": money("600")}      # 9/16~9/30 = 15/30 × 1200
    assert b9["due_date"] == "2026-09-16"
    assert_invariants_green(env, "续约分月")


# ------------------------------------------------------------------ U-03：到期未退又补办续约（原 BUG-10 / 清单 D-01，SC-53 同形态）
def _overstay(env, rent="1000"):
    """A 3/1~6/30 月租 rent 到期未退；出 3~9 月账（7、8、9 月是超期占用单），7 月交了。"""
    room = env.room(rent=rent, electric_price="1.50")
    a = env.lease(date(2026, 3, 1), date(2026, 6, 30), rent, room=room)
    _gen_range(env, "2026-03", TODAY_PERIOD)
    for m in (7, 8, 9):
        assert "超期占用" in env.bill_of(a["id"], "rent", per(2026, m))["remark"]
    assert env.pay(env.bill_of(a["id"], "rent", "2026-07")["id"], rent).status == 200
    return room, a


def _room_rent_bills(env, leases, period, include_voided=True):
    return [x for lease in leases for x in env.bills(lease["id"], include_voided=include_voided)
            if x["type"] == "rent" and x["period"] == period]


def test_overstay_then_renew_leaves_no_orphan_unpaid_bills_and_invariants_green(env):
    """补办续约后：A 收口为已退租（退租日 = 原到期日 6/30），A 名下不再有 7~9 月的单据（含作废）——
    全部改挂到 B；自检全绿（修复前 A 的 8、9 月未收单成孤儿，terminated_unpaid 报红 2 条）。"""
    room, a = _overstay(env)
    b = _renew(env, a["id"], date(2027, 6, 30))
    assert b["start_date"] == "2026-07-01" and b["status"] == "active"
    ad = env.ok("GET", f"/leases/{a['id']}")
    assert ad["status"] == "terminated" and ad["checkout_date"] == "2026-06-30"
    assert [x["period"] for x in env.bills(a["id"], include_voided=True) if x["period"] > "2026-06"] == []
    moved = {x["period"]: x for x in env.bills(b["id"], include_voided=True)}
    assert sorted(moved) == ["2026-07", "2026-08", "2026-09"]
    assert {p: (money(x["amount_due"]), money(x["amount_received"]), x["status"]) for p, x in moved.items()} == {
        "2026-07": (money("1000"), money("1000"), "paid"),
        "2026-08": (money("1000"), money("0"), "unpaid"),
        "2026-09": (money("1000"), money("0"), "unpaid"),
    }
    assert all("续约承接" in (x["remark"] or "") for x in moved.values())
    assert_invariants_green(env, "超期补续约")


def test_overstay_then_renew_does_not_bill_the_same_month_twice(env):
    """补办续约后再对 7、8、9 月出账：本房间不新建任何单据（接续合同按「同合同同账期已存在」幂等跳过），
    这间房每个月只有一张租金单、7 月合计 1000（修复前 B 又出一张 1000，同月收两遍）。"""
    room, a = _overstay(env)
    b = _renew(env, a["id"], date(2027, 6, 30))
    for m in (7, 8, 9):
        r = env.generate_ok(per(2026, m))
        assert not [x for x in r["created"] if x["room_id"] == room["id"]], (m, r["created"])
    for m in (7, 8, 9):
        bills = _room_rent_bills(env, (a, b), per(2026, m))
        assert len(bills) == 1 and bills[0]["lease_id"] == b["id"], [(x["lease_no"], x["status"]) for x in bills]
    july = _room_rent_bills(env, (a, b), "2026-07", include_voided=False)
    assert sum((money(x["amount_due"]) for x in july), D(0)) == money("1000")
    assert_invariants_green(env, "超期补续约再出账")


def test_overstay_renew_with_higher_rent_recomputes_moved_bills_and_moves_readings_and_water(env):
    """续约涨租到 1100：改挂的超期单按新月租重算——7 月（已收 1000）→ 应收 1100、partial、余额 100；8 月带电费
    （读数 8/28 1000→1080 × 1.50 = 120）→ 1100 + 120 = 1220；9 月带水费（2 大 1 小 = 35）→ 1135。
    8 月读数与 9 月水费记录随单改挂到 B；6 月及之前的读数仍属 A。之后 B 的单照常收款、读数照常同步。"""
    room = env.room(rent="1000", electric_price="1.50")
    a = env.lease(date(2026, 3, 1), date(2026, 6, 30), "1000", room=room)
    assert env.reading(room["id"], "1000", "2026-06-28", period="2026-06").status == 200     # A 租期内的首条读数（不计费）
    assert env.reading(room["id"], "1080", "2026-08-28", period="2026-08").status == 200
    assert env.water(a["id"], "2026-09", adults=2, children=1).data["saved"]
    _gen_range(env, "2026-03", TODAY_PERIOD)
    assert lines_of(env.bill_of(a["id"], "rent", "2026-08")) == {"rent": money("1000"), "electric": money("120")}
    assert lines_of(env.bill_of(a["id"], "rent", "2026-09")) == {"rent": money("1000"), "water": money("35")}
    assert env.pay(env.bill_of(a["id"], "rent", "2026-07")["id"], "1000").status == 200
    b = _renew(env, a["id"], date(2027, 6, 30), rent_price="1100")
    got = {x["period"]: x for x in env.bills(b["id"])}
    assert {p: (lines_of(x), money(x["amount_received"]), x["status"]) for p, x in got.items()} == {
        "2026-07": ({"rent": money("1100")}, money("1000"), "partial"),
        "2026-08": ({"rent": money("1100"), "electric": money("120")}, money("0"), "unpaid"),
        "2026-09": ({"rent": money("1100"), "water": money("35")}, money("0"), "unpaid"),
    }
    assert money(got["2026-08"]["amount_due"]) == money("1220") and money(got["2026-09"]["amount_due"]) == money("1135")
    rds = {r["billing_month"]: r for r in env.readings(room["id"])}
    assert rds["2026-06"]["lease_id"] == a["id"] and rds["2026-08"]["lease_id"] == b["id"]
    assert env.water_rec(b["id"], "2026-09") is not None and env.water_rec(a["id"], "2026-09") is None
    # 改挂后的单与读数照常工作：改 8 月读数同步到 B 的 8 月单；7 月补收 100 结清
    assert env.put(f"/meter-readings/{rds['2026-08']['id']}", json={"reading": "1100"}).status == 200   # 100 度 → 150
    assert lines_of(env.bill_of(b["id"], "rent", "2026-08")) == {"rent": money("1100"), "electric": money("150")}
    assert env.pay(got["2026-07"]["id"], "100").data["bill"]["status"] == "paid"
    detail = env.ok("GET", f"/leases/{b['id']}")
    assert money(detail["unpaid_amount"]) == money("1250") + money("1135")
    assert_invariants_green(env, "涨租补续约承接")


def test_overstay_renew_with_lower_rent_keeps_prepaid_bill_amount_and_notes_it(env):
    """续约降租到 900：已收 1000 的 7 月单按新条款算应收 900 < 已收 → 金额不动（仍 1000、paid），备注交人工退差；
    未收的 8、9 月单按 900 重算。"""
    room, a = _overstay(env)
    b = _renew(env, a["id"], date(2027, 6, 30), rent_price="900")
    got = {x["period"]: x for x in env.bills(b["id"])}
    assert (money(got["2026-07"]["amount_due"]), got["2026-07"]["status"]) == (money("1000"), "paid")
    assert "低于已收" in got["2026-07"]["remark"]
    assert money(got["2026-08"]["amount_due"]) == money("900") and money(got["2026-09"]["amount_due"]) == money("900")
    assert_invariants_green(env, "降租补续约承接")


# ------------------------------------------------------------------ 取消的合同不再出账
def test_cancelled_pending_lease_is_not_billed_again(env):
    y = env.next_year()
    lease = env.lease(date(y, 5, 1), date(y, 12, 31), "1000", deposit="1000", electric_deposit="0")
    env.generate_ok(per(y, 5))
    assert env.bill_of(lease["id"], "rent", per(y, 5)) is not None
    assert env.post(f"/leases/{lease['id']}/cancel").status == 200
    assert env.bill_of(lease["id"], "rent", per(y, 5)) is None  # 未收款的账单都作废了
    for m in (5, 6, 7):
        r = env.generate_ok(per(y, m))
        assert not [x for x in r["created"] if x["room_id"] == lease["room_id"]], m
    assert_invariants_green(env, "取消后出账")


# ------------------------------------------------------------------ 换租月（续约交界）：两段读数各收各的
def test_meter_readings_split_between_two_leases_in_same_month(env):
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    a = env.lease(date(y, 1, 1), date(y, 6, 15), "1000", room=room)
    b = _renew(env, a["id"], date(y, 12, 31))
    assert b["start_date"] == str(date(y, 6, 16))
    assert env.reading(room["id"], "1000", f"{y}-05-31", period=per(y, 5)).data["lease_id"] == a["id"]   # 首条，不计费
    ra = env.reading(room["id"], "1100", f"{y}-06-15", period=per(y, 6))
    assert ra.data["lease_id"] == a["id"] and money(ra.data["amount"]) == money("150")
    rb = env.reading(room["id"], "1250", f"{y}-06-30", period=per(y, 6))
    assert rb.data["lease_id"] == b["id"] and money(rb.data["previous_reading"]) == money("1100")  # B 这段的上次读数 = A 的终读
    assert money(rb.data["amount"]) == money("225")
    env.generate_ok(per(y, 6))
    ba, bb = env.bill_of(a["id"], "rent", per(y, 6)), env.bill_of(b["id"], "rent", per(y, 6))
    assert lines_of(ba) == {"rent": prorate(1000, 15, 30), "electric": money("150")}
    assert lines_of(bb) == {"rent": prorate(1000, 15, 30), "electric": money("225")}
    # 改 A 的终读 1100 → 1120：A 电费 180，B 用量 130 → 195，两张账单都同步
    rd_a = [r for r in env.readings(room["id"]) if r["lease_id"] == a["id"] and r["billing_month"] == per(y, 6)][0]
    assert env.put(f"/meter-readings/{rd_a['id']}", json={"reading": "1120"}).status == 200
    assert lines_of(env.bill_of(a["id"], "rent", per(y, 6)))["electric"] == money("180")
    assert lines_of(env.bill_of(b["id"], "rent", per(y, 6)))["electric"] == money("195")
    # A 的账单结清后，改 A 的终读被拒（会牵动 B 与 A 自己）；改 B 的读数不受 A 影响
    env.pay(env.bill_of(a["id"], "rent", per(y, 6))["id"], money(env.bill_of(a["id"], "rent", per(y, 6))["amount_due"]))
    r = env.put(f"/meter-readings/{rd_a['id']}", json={"reading": "1130"})
    assert r.status == 400 and r.error == "meter_reading_locked", repr(r)
    rd_b = [r for r in env.readings(room["id"]) if r["lease_id"] == b["id"]][0]
    assert env.put(f"/meter-readings/{rd_b['id']}", json={"reading": "1260"}).status == 200
    assert lines_of(env.bill_of(b["id"], "rent", per(y, 6)))["electric"] == money("210")  # (1260−1120)×1.5
    assert_invariants_green(env, "换租月读数")


def prorate(monthly, occ, days):
    from t1_helpers import prorate_ref
    return prorate_ref(monthly, occ, days)


# ------------------------------------------------------------------ 结清后补录读数 / 抄表页
def test_reading_recorded_after_carrier_bill_paid_is_rejected(env):
    """月度顺序是先录水电、再出账、再收租；租金单结清后补录该月有金额的读数被拒（有意取舍，README「月度操作顺序」）。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    env.pay(b["id"], "1000")
    r = env.reading(room["id"], "150", f"{y}-01-28", period=per(y, 1))
    assert r.status == 400 and r.error == "meter_reading_locked", repr(r)
    assert env.readings(room["id"])[-1]["billing_month"] == f"{y - 1}-12"
    # 没有金额的首条读数不受影响（对照）
    room2 = env.room(rent="1000")
    l2 = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room2)
    env.generate_ok(per(y, 1))
    env.pay(env.bill_of(l2["id"], "rent", per(y, 1))["id"], "1000")
    assert env.reading(room2["id"], "150", f"{y}-01-28", period=per(y, 1)).status == 200


def test_sheet_endpoint_shows_previous_reading_snapshot_price_and_lock(env):
    y = env.next_year()
    cid = env.courtyard("SHEET", electric="1.50")
    room = env.room(rent="1000", courtyard_key="SHEET", electric_price="1.20")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "150", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    body = {"courtyard_id": cid, "room_no": room["room_no"], "rent_price": "1000", "electric_price": "2.00"}
    assert env.put(f"/rooms/{room['id']}", json=body).status == 200

    def cell(period):
        rows = env.ok("GET", "/meter-readings/sheet", params={"period": period, "courtyard_id": cid})
        return [r for r in rows if r["room_id"] == room["id"]][0]["electric"]

    jan, feb = cell(per(y, 1)), cell(per(y, 2))
    assert money(jan["reading"]) == money("150") and money(jan["previous_reading"]) == money("100")
    assert money(jan["unit_price"]) == money("1.20") and money(jan["amount"]) == money("60")   # 已有记录：冻结的快照价，不是现价 2.00
    assert jan["locked"] is False
    assert feb["reading"] is None and money(feb["previous_reading"]) == money("150")           # 本月未录：上次读数取链上最近一条
    assert money(feb["unit_price"]) == money("2.00")                                          # 未录：当前生效价
    env.pay(env.bill_of(lease["id"], "rent", per(y, 1))["id"], "1060")
    assert cell(per(y, 1))["locked"] is True
    water = [r for r in env.ok("GET", "/meter-readings/sheet", params={"period": per(y, 1), "courtyard_id": cid})
             if r["room_id"] == room["id"]][0]["water"]
    assert money(water["default_adult_price"]) == money("15") and money(water["default_child_price"]) == money("5")
    assert water["default_adults"] == lease["adults"] and water["locked"] is True


# ------------------------------------------------------------------ 签约入参（影响出账的几个字段）
@pytest.mark.parametrize("pay_day", [0, -1, 29, 31, 100])
def test_sign_lease_payment_day_must_be_1_to_28(env, pay_day):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", pay_day=pay_day)
    assert r.status == 422, repr(r)


@pytest.mark.parametrize("rent", ["0", "-1", "-0.01", "100000000", "abc", ""])
def test_sign_lease_rent_validation(env, rent):
    y = env.next_year()
    room = env.room()
    assert env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), rent).status == 422, rent


def test_sign_lease_dates_must_be_ordered(env):
    y = env.next_year()
    room = env.room()
    assert env.lease_req(room["id"], date(y, 5, 1), date(y, 5, 1), "1000").status == 400
    assert env.lease_req(room["id"], date(y, 5, 2), date(y, 5, 1), "1000").status == 400
    r = env.lease_req(room["id"], date(y, 5, 1), date(y, 5, 2), "1000")  # 住 2 天，合法
    assert r.status == 200


def test_sign_lease_rent_three_decimals_is_stored_rounded_and_billed_consistently(env):
    y = env.next_year()
    room = env.room()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000.005", room=room)
    assert money(lease["rent_price"]) == money("1000.01")
    env.generate_ok(per(y, 1))
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("1000.01")


def test_sign_lease_payment_cycle_enum(env):
    y = env.next_year()
    room = env.room()
    body = {"room_id": room["id"], "new_tenant": {"name": "T1枚举", "phone": ""}, "start_date": str(date(y, 1, 1)),
            "end_date": str(date(y, 12, 31)), "rent_price": "1000", "payment_cycle": "weekly"}
    assert env.post("/leases", json=body).status == 422


# ------------------------------------------------------------------ BUG-NEW-02：月租在「> 0 校验之后」才舍入（与 U-18 同族）
@pytest.mark.parametrize("rent", ["0.004", "0.001", "1e-999"])
def test_sign_lease_rent_rounding_to_zero_must_be_rejected(env, rent):
    """月租必须 > 0（按分舍入后）。期望 400/422、不落库；现状 200，合同 rent_price=0.00，出账一张单都没有。"""
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), rent)
    leases = [x for x in env.ok("GET", "/leases", params={"room_id": room["id"]})["items"] if x["room_id"] == room["id"]]
    assert r.status in (400, 422) and leases == [], f"{rent} → {r.status}，合同月租 {r.data and r.data.get('rent_price')}"


def test_renew_rent_rounding_to_zero_must_be_rejected(env):
    y = env.next_year()
    a = env.lease(date(y, 1, 1), date(y, 6, 30), "1000")
    r = env.renew(a["id"], date(y, 12, 31), rent_price="0.004")
    assert r.status in (400, 422), f"续约成功，新合同月租 {r.data and r.data.get('rent_price')}"


def test_sign_lease_rent_half_cent_rounds_up_to_one_cent(env):
    """对照：0.005 → HALF_UP 0.01，合法，整月出 0.01。"""
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "0.005")
    assert money(lease["rent_price"]) == money("0.01")
    env.generate_ok(per(y, 1))
    assert money(env.bill_of(lease["id"], "rent", per(y, 1))["amount_due"]) == money("0.01")
