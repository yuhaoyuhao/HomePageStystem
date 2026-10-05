"""T1-07：手工改账单金额（减免 discount / 调增 surcharge、部分收款后改额 D2）、手工开单、收入归桶（U-05、D-04）。

占用数据：自建房间 `T1-xxxx`；合同落在 `env.next_year()` 分配的 2040~2096 年（月付、无固定费用）。例外：「收入归桶」一组
要让收款落在当前月（报表 2026-09 行），用 2026-09-01 起的在租合同（手工单不触发出账；需要综合单的用例会对 2026-09
全局出账——场景数据 9 月账单已齐、幂等，SC-53 已验证不会补出多余单据）。不碰 SC 场景
（SC-10 部分收款改额、SC-11 调增、SC-24 手工减免、SC-34 手工单的文档数字在 test_t1_01 / 其它代理处核对）。

规则（ADR-0002 及其 2026-10 补充、CONTEXT「减免」「调增」、修复轮 D2 / U-05 / U-18 / D-04）：
- 手工把应收调成 X：低于其余行之和记一条 `discount`（负），高于记一条 `surcharge`（正），两行互斥；租金/水电行不动，
  抄表/水费重算水电时调整保留；
- **已部分收款也能改额**（D2）：新应收 ≥ 已收，否则 400 `bill_amount_below_received`（提示已收金额）；等于已收即结清；
  已结清 / 已作废的单不能改额；应缴日、备注收款后照样能改；押金与押金退还单改额仅管理员；
- 金额先舍入到分再判 > 0（U-18）：0.004 → 400；
- 收入分桶：减免按正额行占比摊回各桶；调增跟账单类型进桶（租金单→租金、水/电/燃气单→水电、其余→其他，U-05）；
  已收 > 应收（退租多缴来源单）时，每笔收款落在应收以内的部分按行项目比例分、超出部分记租金桶（D-04）。

第二轮变化：上一轮「已收 > 0 一律不能改额」「调高记正 discount（观察）」「周期单调整保留 cycle meta」三个用例按新规则
重写 / 删除（周期单随 D1 删除）；BUG-09 两条（0.004）去掉 xfail；「非月付水电杂费单减免不被冲掉」改成月付综合单的调增版。
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from t1_helpers import assert_invariants_green, env, lines_of, money, per, settle_pending_bills

pytestmark = pytest.mark.usefixtures("settle_pending_bills")

CENT = Decimal("0.01")


def _rent_bill(env, y, m=1, rent="1000", **kw):
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), rent, **kw)
    env.generate_ok(per(y, m))
    return lease, env.bill_of(lease["id"], "rent", per(y, m))


# ------------------------------------------------------------------ 调整 = discount / surcharge 行
def test_adjust_down_writes_discount_line_not_rent_line(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    r = env.update_bill(b["id"], amount_due="900.00")
    assert r.status == 200, repr(r)
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("900") and lines_of(nb) == {"rent": money("1000"), "discount": money("-100")}
    assert nb["detail"]["rent"] == 1000.0  # 租金行没被改
    # 再调一次是「相对原始构成」重算，不累加：850 → discount −150
    env.update_bill(b["id"], amount_due="850")
    assert lines_of(env.bill(b["id"])) == {"rent": money("1000"), "discount": money("-150")}
    # 调回原价：discount 行消失
    env.update_bill(b["id"], amount_due="1000")
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000")} and money(nb["amount_due"]) == money("1000")
    assert_invariants_green(env, "调整金额")


def test_adjust_up_writes_surcharge_line_and_lines_are_mutually_exclusive(env):
    """U-05：调高记 surcharge（调增，正数），不是正的 discount；discount / surcharge 同一张单只留其一。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    assert env.update_bill(b["id"], amount_due="1100").status == 200
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("1100") and lines_of(nb) == {"rent": money("1000"), "surcharge": money("100")}
    labels = {ln["code"]: ln.get("label") for ln in nb["charge_lines"]}
    assert labels.get("surcharge") == "调增", labels
    # 调高再调低：surcharge 撤掉、改记 discount
    assert env.update_bill(b["id"], amount_due="950").status == 200
    assert lines_of(env.bill(b["id"])) == {"rent": money("1000"), "discount": money("-50")}
    # 调低再调高：discount 撤掉、改记 surcharge
    assert env.update_bill(b["id"], amount_due="1000.01").status == 200
    assert lines_of(env.bill(b["id"])) == {"rent": money("1000"), "surcharge": money("0.01")}
    assert_invariants_green(env, "调增")


@pytest.mark.parametrize("bad", ["0", "0.00", "-1", "-0.01", "100000000", "99999999.995", "abc", "", "0.004", "0.0049"])
def test_adjust_rejects_zero_negative_over_limit_garbage_and_rounding_to_zero(env, bad):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    r = env.update_bill(b["id"], amount_due=bad)
    assert r.status in (400, 422), f"{bad!r} -> {r!r}"
    nb = env.bill(b["id"])
    assert money(nb["amount_due"]) == money("1000") and lines_of(nb) == {"rent": money("1000")} and nb["status"] == "unpaid"


def test_adjust_rounding_to_zero_must_be_rejected(env):
    """原 BUG-09（U-18）：0.004 先舍入成 0.00 再判 > 0 → 400 amount_invalid；账单不变（不再变成 0 元待收单）。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    r = env.update_bill(b["id"], amount_due="0.004")
    nb = env.bill(b["id"])
    assert r.status == 400 and r.error == "amount_invalid", repr(r)
    assert money(nb["amount_due"]) == money("1000") and nb["status"] == "unpaid"
    r = env.update_bill(b["id"], amount_due="0.005")  # 0.005 → HALF_UP 0.01，合法
    assert r.status == 200 and money(r.data["amount_due"]) == money("0.01")


def test_adjust_at_limit_boundary(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    r = env.update_bill(b["id"], amount_due="99999999.99")
    assert r.status == 200 and money(r.data["amount_due"]) == money("99999999.99")
    assert lines_of(env.bill(b["id"])) == {"rent": money("1000"), "surcharge": money("99998999.99")}
    r = env.update_bill(b["id"], amount_due="0.01")  # 最小合法值
    assert r.status == 200 and money(r.data["amount_due"]) == money("0.01")
    assert lines_of(env.bill(b["id"])) == {"rent": money("1000"), "discount": money("-999.99")}
    assert_invariants_green(env, "调整边界")


def test_adjust_three_decimals_rounds_half_up(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    r = env.update_bill(b["id"], amount_due="900.005")
    assert r.status == 200 and money(r.data["amount_due"]) == money("900.01")
    assert lines_of(env.bill(b["id"]))["discount"] == money("-99.99")


# ------------------------------------------------------------------ D2：部分收款后改额
def test_partial_paid_bill_can_be_lowered_to_at_least_received(env):
    """收 300 后改到 900（≥ 已收）：允许，仍 partial，discount −100，待收 600。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    assert env.pay(b["id"], "300").status == 200
    r = env.update_bill(b["id"], amount_due="900")
    assert r.status == 200, repr(r)
    nb = env.bill(b["id"])
    assert (money(nb["amount_due"]), money(nb["amount_received"]), nb["status"]) == (money("900"), money("300"), "partial")
    assert lines_of(nb) == {"rent": money("1000"), "discount": money("-100")}
    # 剩余 600：再收 600.01 超额被拒、收 600 结清
    assert env.pay(b["id"], "600.01").status == 400
    assert env.pay(b["id"], "600").data["bill"]["status"] == "paid"
    assert_invariants_green(env, "部分收款后改低")


def test_partial_paid_bill_lowered_to_exactly_received_is_settled(env):
    """「收一部分、剩下抹零」：收 980 后改到 980 → 立即结清（status=paid、已收 = 应收、discount −20），清单 SC-10 同口径。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    assert env.pay(b["id"], "980").status == 200
    r = env.update_bill(b["id"], amount_due="980.00")
    assert r.status == 200 and r.data["status"] == "paid", repr(r)
    nb = env.bill(b["id"])
    assert (money(nb["amount_due"]), money(nb["amount_received"]), nb["status"]) == (money("980"), money("980"), "paid")
    assert lines_of(nb) == {"rent": money("1000"), "discount": money("-20")}
    assert nb["effective_status"] == "paid"
    lease_d = env.ok("GET", f"/leases/{lease['id']}")
    assert money(lease_d["unpaid_amount"]) == 0
    assert_invariants_green(env, "改到等于已收即结清")


@pytest.mark.parametrize("target", ["299.99", "0.01", "100"])
def test_partial_paid_bill_cannot_be_lowered_below_received(env, target):
    """新应收低于已收 → 400 bill_amount_below_received，提示里带已收金额 300.00；账单不变。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    assert env.pay(b["id"], "300").status == 200
    r = env.update_bill(b["id"], amount_due=target)
    assert r.status == 400 and r.error == "bill_amount_below_received", repr(r)
    assert "300.00" in (r.message or ""), r.message
    nb = env.bill(b["id"])
    assert (money(nb["amount_due"]), nb["status"], lines_of(nb)) == (money("1000"), "partial", {"rent": money("1000")})


def test_partial_paid_bill_can_be_raised_with_surcharge(env):
    """部分收款后上调照样允许（新应收 ≥ 已收）：收 300、改到 1200 → surcharge +200、partial、待收 900（清单 SC-11 同口径）。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.pay(b["id"], "300")
    r = env.update_bill(b["id"], amount_due="1200")
    assert r.status == 200, repr(r)
    nb = env.bill(b["id"])
    assert (money(nb["amount_due"]), nb["status"]) == (money("1200"), "partial")
    assert lines_of(nb) == {"rent": money("1000"), "surcharge": money("200")}
    assert env.pay(b["id"], "900").data["bill"]["status"] == "paid"


@pytest.mark.parametrize("target", ["900", "1100", "999.99"])
def test_paid_bill_amount_cannot_be_changed(env, target):
    """已结清的单不能改额（不论改高改低）→ 400 bill_only_unpaid_editable；账单不变。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.pay(b["id"], "1000")
    r = env.update_bill(b["id"], amount_due=target)
    assert r.status == 400 and r.error == "bill_only_unpaid_editable", repr(r)
    nb = env.bill(b["id"])
    assert (money(nb["amount_due"]), nb["status"], lines_of(nb)) == (money("1000"), "paid", {"rent": money("1000")})


def test_bill_settled_by_adjust_cannot_then_be_adjusted_again(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.pay(b["id"], "500")
    assert env.update_bill(b["id"], amount_due="500").data["status"] == "paid"
    r = env.update_bill(b["id"], amount_due="600")
    assert r.status == 400 and r.error == "bill_only_unpaid_editable", repr(r)


@pytest.mark.parametrize("paid", ["300", "1000"], ids=["部分收款", "已结清"])
def test_due_date_and_remark_editable_after_payment(env, paid):
    """D2：收款后（部分或结清）应缴日、备注照样能改；前端保存总会带上原金额，原值（按分）视为没改额。"""
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.pay(b["id"], paid)
    for body in ({"due_date": f"{y}-01-20"}, {"remark": "延期到 20 号"}, {"amount_due": "1000.00", "remark": "带原金额保存"},
                 {"amount_due": "1000.004", "due_date": f"{y}-01-25"}):
        r = env.update_bill(b["id"], **body)
        assert r.status == 200, f"{body} -> {r!r}"
    nb = env.bill(b["id"])
    assert nb["due_date"] == f"{y}-01-25" and nb["remark"] == "带原金额保存"
    assert money(nb["amount_due"]) == money("1000") and money(nb["amount_received"]) == money(paid)
    assert lines_of(nb) == {"rent": money("1000")}


def test_partial_paid_adjust_also_allowed_for_staff_on_non_deposit_bill(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.pay(b["id"], "400")
    r = env.update_bill(b["id"], headers=env.hs, amount_due="400")
    assert r.status == 200 and r.data["status"] == "paid", repr(r)


def test_adjust_voided_bill_rejected(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.post(f"/bills/{b['id']}/void")
    r = env.update_bill(b["id"], amount_due="900")
    assert r.status == 400 and r.error == "bill_already_voided", repr(r)
    r = env.update_bill(b["id"], remark="作废后改备注")
    assert r.status == 400 and r.error == "bill_already_voided", repr(r)


def test_adjust_nonexistent_bill_404(env):
    assert env.update_bill(99999999, amount_due="1").status == 404


def test_staff_can_adjust_rent_bill_but_not_deposit_amount(env):
    y = env.next_year()
    room = env.room()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room, deposit="2000")
    env.generate_ok(per(y, 1))
    rent = env.bill_of(lease["id"], "rent", per(y, 1))
    r = env.update_bill(rent["id"], headers=env.hs, amount_due="950")
    assert r.status == 200 and money(r.data["amount_due"]) == money("950"), repr(r)
    dep = [b for b in env.bills(lease["id"]) if b["type"] == "deposit"][0]
    r = env.update_bill(dep["id"], headers=env.hs, amount_due="1")
    assert r.status == 403 and r.error == "admin_required", repr(r)
    assert env.update_bill(dep["id"], headers=env.hs, remark="改备注可以").status == 200
    assert env.update_bill(dep["id"], headers=env.hs, amount_due="2000", remark="带原金额").status == 200  # 原值不算改额
    assert money(env.bill(dep["id"])["amount_due"]) == money("2000")
    # 管理员可以改押金单金额；部分收款后改到 = 已收即结清
    env.pay(dep["id"], "1500")
    r = env.update_bill(dep["id"], amount_due="1500")
    assert r.status == 200 and r.data["status"] == "paid", repr(r)


# ------------------------------------------------------------------ 调整不被重算冲掉
def test_discount_survives_electric_reading_edit_and_regenerate_on_monthly_bill(env):
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "1100", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert money(b["amount_due"]) == money("1150")
    env.update_bill(b["id"], amount_due="1050")          # discount −100
    rd = env.readings(room["id"])[-1]
    assert env.put(f"/meter-readings/{rd['id']}", json={"reading": "1120"}).status == 200  # 电费 180
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000"), "electric": money("180"), "discount": money("-100")}
    assert money(nb["amount_due"]) == money("1080")
    env.generate_ok(per(y, 1))
    assert money(env.bill(b["id"])["amount_due"]) == money("1080")
    assert_invariants_green(env, "减免后改读数")


def test_surcharge_survives_reading_and_water_edits_on_monthly_bill(env):
    """调增同样是独立行：1150 → 1200（surcharge +50），之后改读数（电费 150→195）、录水费 35：surcharge 原样保留。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "1100", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    assert env.update_bill(b["id"], amount_due="1200").status == 200
    rd = env.readings(room["id"])[-1]
    assert env.put(f"/meter-readings/{rd['id']}", json={"reading": "1130"}).status == 200   # 130 度 × 1.5 = 195
    env.water(lease["id"], per(y, 1), adults=2, children=1)                                  # 35
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000"), "electric": money("195"), "water": money("35"), "surcharge": money("50")}
    assert money(nb["amount_due"]) == money("1280")
    assert_invariants_green(env, "调增后改读数")


def test_discount_survives_water_record_changes(env):
    y = env.next_year()
    lease, b = _rent_bill(env, y)
    env.update_bill(b["id"], amount_due="950")            # discount −50
    env.water(lease["id"], per(y, 1), adults=2, children=1)             # +35
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000"), "water": money("35"), "discount": money("-50")}
    assert money(nb["amount_due"]) == money("985")
    rec = env.water_rec(lease["id"], per(y, 1))
    assert env.delete(f"/water-charges/{rec['id']}").status == 200
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000"), "discount": money("-50")} and money(nb["amount_due"]) == money("950")


def test_reading_correction_after_partial_payment_and_adjust_respects_received(env):
    """D2 与抄表同步的交叉：1150 收 900 后抹零改到 900（结清）；之后改小读数会让应收 < 已收 → 拒绝；
    改大读数（应收升到 900 + 30 = 930 > 已收）→ 允许，回到 partial。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "1100", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    env.pay(b["id"], "800")
    assert env.update_bill(b["id"], amount_due="900").status == 200            # discount −250，partial
    rd = env.readings(room["id"])[-1]
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "1000"})      # 电费 0 → 应收 750 < 已收 800
    assert r.status == 400 and r.error == "meter_reading_below_received", repr(r)
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "1120"})      # 电费 180 → 应收 930
    assert r.status == 200, repr(r)
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("1000"), "electric": money("180"), "discount": money("-250")}
    assert (money(nb["amount_due"]), nb["status"]) == (money("930"), "partial")


def test_discount_larger_than_base_cannot_be_broken_by_later_reading_correction(env):
    """减免把应收压得很低（1150→100，discount −1050）后，把读数改小会让应收变负：必须被拒绝（不是 500）。"""
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    env.reading(room["id"], "100", f"{y - 1}-12-31", period=f"{y - 1}-12")
    env.reading(room["id"], "200", f"{y}-01-28", period=per(y, 1))
    env.generate_ok(per(y, 1))
    b = env.bill_of(lease["id"], "rent", per(y, 1))
    env.update_bill(b["id"], amount_due="100")
    rd = env.readings(room["id"])[-1]
    r = env.put(f"/meter-readings/{rd['id']}", json={"reading": "100"})   # 电费 150→0，应收 −50
    assert r.status == 400, repr(r)
    assert money(env.bill(b["id"])["amount_due"]) == money("100")


# ------------------------------------------------------------------ 手工开单
MANUAL_LINE = {"water": "water", "electric": "electric", "gas": "gas", "compensation": "compensation", "network": "other", "other": "other"}


@pytest.mark.parametrize("typ", list(MANUAL_LINE))
def test_manual_bill_types_and_charge_line(env, typ):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": typ, "amount_due": "123.45", "due_date": f"{y}-03-15", "remark": "手工"})
    assert r.status == 200, repr(r)
    d = r.data
    assert d["type"] == typ and money(d["amount_due"]) == money("123.45") and d["status"] == "unpaid"
    assert d["period"] == per(y, 3)  # 不传账期：取应缴日所在月
    assert lines_of(d) == {MANUAL_LINE[typ]: money("123.45")}
    assert d["counts_as_income"] is True


@pytest.mark.parametrize("typ", ["rent", "utility", "deposit", "deposit_refund", "xxx", "", "RENT"])
def test_manual_bill_rejects_system_generated_and_unknown_types(env, typ):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": typ, "amount_due": "10", "due_date": f"{y}-03-15"})
    assert r.status == 422, f"{typ!r} -> {r!r}"


@pytest.mark.parametrize("amount,status", [("0", 400), ("0.00", 400), ("0.004", 400), ("0.0049", 400), ("-1", 422),
                                           ("-0.01", 422), ("100000000", 422), ("abc", 422), ("", 422)])
def test_manual_bill_amount_validation(env, amount, status):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": amount, "due_date": f"{y}-03-15"})
    assert r.status == status, f"{amount!r} -> {r!r}"
    assert [b for b in env.bills(lease["id"]) if b["type"] == "other"] == []


def test_manual_bill_rounding_to_zero_must_be_rejected(env):
    """原 BUG-09（U-18）：手工开单 0.004 先舍入到 0.00 再判 > 0 → 400 amount_invalid，不建 0 元账单。"""
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": "0.004", "due_date": f"{y}-03-15"})
    assert r.status == 400 and r.error == "amount_invalid", repr(r)
    assert env.bills(lease["id"]) == []
    r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": "0.005", "due_date": f"{y}-03-15"})
    assert r.status == 200 and money(r.data["amount_due"]) == money("0.01")


def test_manual_bill_amount_limit_and_cent(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    for amt in ("99999999.99", "0.01"):
        r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": amt, "due_date": f"{y}-03-15"})
        assert r.status == 200 and money(r.data["amount_due"]) == money(amt), (amt, repr(r))


def test_manual_bill_three_decimals_rounds_half_up_and_echoes(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": "2.675", "due_date": f"{y}-03-15"})
    assert r.status == 200 and money(r.data["amount_due"]) == money("2.68")
    assert lines_of(r.data) == {"other": money("2.68")}


@pytest.mark.parametrize("body,status", [
    ({"type": "other", "amount_due": "10"}, 422),                                                   # 缺 due_date
    ({"type": "other", "amount_due": "10", "due_date": "2040-13-40"}, 422),
    ({"type": "other", "amount_due": "10", "due_date": "2040-03-15", "period": "2040-13"}, 422),
    ({"type": "other", "amount_due": "10", "due_date": "2040-03-15", "remark": "x" * 501}, 422),
    ({"type": "other", "amount_due": "10", "due_date": "1999-12-31"}, 422),                        # 日期范围（U-12）
    ({"type": "other", "amount_due": "10", "due_date": "2100-01-01"}, 422),
    ({"type": "other", "amount_due": "10", "due_date": "2040-03-15", "period": "1999-12"}, 422),   # 账期范围（U-13）
    ({"type": "other", "amount_due": "10", "due_date": "2040-03-15", "period": "2100-01"}, 422),
    ({"type": "other", "amount_due": "10", "due_date": "2040-03-15", "period": "0000-01"}, 422),
])
def test_manual_bill_other_validation(env, body, status):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], **body})
    assert r.status == status, repr(r)


def test_manual_bill_unknown_lease_404_and_explicit_period(env):
    assert env.post("/bills", json={"lease_id": 99999999, "type": "other", "amount_due": "10", "due_date": "2040-03-15"}).status == 404
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": f"{y}-03-15", "period": per(y, 5)})
    assert r.status == 200 and r.data["period"] == per(y, 5)


def test_manual_bill_does_not_block_or_change_regular_billing(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    env.post("/bills", json={"lease_id": lease["id"], "type": "other", "amount_due": "50", "due_date": f"{y}-01-10"})
    env.post("/bills", json={"lease_id": lease["id"], "type": "electric", "amount_due": "30", "due_date": f"{y}-01-10"})
    env.generate_ok(per(y, 1))
    bills = env.bills(lease["id"])
    assert sorted((b["type"], money(b["amount_due"])) for b in bills) == sorted([("other", money("50")), ("electric", money("30")), ("rent", money("1000"))])
    env.generate_ok(per(y, 1))
    assert len(env.bills(lease["id"])) == 3


def test_manual_bill_can_be_adjusted_partially_paid_and_settled(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    b = env.manual_bill(lease["id"], "compensation", "300", f"{y}-02-10")
    assert env.update_bill(b["id"], amount_due="250").status == 200
    assert lines_of(env.bill(b["id"])) == {"compensation": money("300"), "discount": money("-50")}
    env.pay(b["id"], "100")
    assert env.update_bill(b["id"], amount_due="99.99").error == "bill_amount_below_received"
    r = env.update_bill(b["id"], amount_due="100")
    assert r.status == 200 and r.data["status"] == "paid"
    assert lines_of(env.bill(b["id"])) == {"compensation": money("300"), "discount": money("-200")}
    assert env.post(f"/bills/{b['id']}/void").status == 400
    b2 = env.manual_bill(lease["id"], "other", "80", f"{y}-02-10")
    assert env.post(f"/bills/{b2['id']}/void").status == 200
    assert_invariants_green(env, "手工单")


# ------------------------------------------------------------------ 收入归桶（报表 2026-09 行的前后差值）
def _income_delta(env, before: dict, keys=("rent_received", "utility_received", "other_received", "received")) -> dict:
    after = env.income_row("2026-09")
    return {k: money(after[k]) - money(before[k]) for k in keys}


def _lease_2026(env, rent="1000"):
    room = env.room(rent=rent)
    return env.lease(date(2026, 9, 1), date(2027, 8, 31), rent, room=room)


def test_manual_bill_types_income_buckets_in_report(env):
    """水/电/燃气 → 水电桶；网费/其他/赔偿 → 其他桶；租金桶不变。以 2026-09（今天所在月）收款前后的报表差值核对。"""
    lease = _lease_2026(env)
    before = env.income_row("2026-09")
    amounts = {"water": "10", "electric": "20", "gas": "30", "network": "40", "other": "50", "compensation": "60"}
    for typ, amt in amounts.items():
        b = env.manual_bill(lease["id"], typ, amt, "2026-09-15")
        r = env.pay(b["id"], amt, paid_at="2026-09-29T10:00:00")
        assert r.status == 200, repr(r)
    d = _income_delta(env, before, keys=("rent_received", "utility_received", "other_received", "received", "due", "period_received"))
    assert d["utility_received"] == money("60")      # 10+20+30
    assert d["other_received"] == money("150")       # 40+50+60
    assert d["rent_received"] == money("0")
    assert d["received"] == money("210")
    assert d["due"] == money("210") and d["period_received"] == money("210")
    assert_invariants_green(env, "手工单归桶")


@pytest.mark.parametrize("typ,orig,raised,bucket", [
    ("water", "45", "60", "utility_received"),
    ("electric", "80", "100", "utility_received"),
    ("gas", "30", "31.5", "utility_received"),
    ("network", "50", "70", "other_received"),
    ("other", "50", "70", "other_received"),
    ("compensation", "200", "260", "other_received"),
])
def test_raised_manual_bill_surcharge_goes_to_bucket_of_bill_type(env, typ, orig, raised, bucket):
    """U-05：手工单上调（surcharge）后收清，整笔进**账单类型**所属的桶（水/电/燃气 → 水电，其余 → 其他），
    不再因为「正 discount」被兜底扔进其他。分两笔收（先收一部分、上调、再收余额）。"""
    lease = _lease_2026(env)
    b = env.manual_bill(lease["id"], typ, orig, "2026-09-20")
    before = env.income_row("2026-09")
    first = (Decimal(orig) / 2).quantize(CENT)
    assert env.pay(b["id"], first).status == 200
    r = env.update_bill(b["id"], amount_due=raised)
    assert r.status == 200 and r.data["status"] == "partial", repr(r)
    line = MANUAL_LINE[typ]
    assert lines_of(env.bill(b["id"])) == {line: money(orig), "surcharge": money(raised) - money(orig)}
    assert env.pay(b["id"], money(raised) - first).data["bill"]["status"] == "paid"
    d = _income_delta(env, before)
    want = {"rent_received": Decimal("0"), "utility_received": Decimal("0"), "other_received": Decimal("0")}
    want[bucket] = money(raised)
    want["received"] = money(raised)
    assert d == {k: money(v) for k, v in want.items()}, f"{typ} 上调 {orig}→{raised}：分桶 {d}"


@pytest.fixture(scope="module")
def sept_billed(env):
    """给 2026-09 起租的几份合同出 9 月综合单（全局出账；场景数据 9 月账单已齐，幂等）。"""
    leases = [_lease_2026(env) for _ in range(4)]
    for l in leases[2:]:
        assert env.water(l["id"], "2026-09", amount="30").data["saved"]
    env.generate_ok("2026-09")
    return leases


def test_raised_rent_bill_surcharge_goes_to_rent_bucket(env, sept_billed):
    """U-05：租金单 1000 上调到 1200（surcharge +200），收清 → 租金桶 +1200、水电 0、其他 0（清单 SC-11 同口径）。"""
    lease = sept_billed[0]
    b = env.bill_of(lease["id"], "rent", "2026-09")
    before = env.income_row("2026-09")
    env.pay(b["id"], "300")
    assert env.update_bill(b["id"], amount_due="1200").status == 200
    env.pay(b["id"], "900")
    d = _income_delta(env, before)
    assert d == {"rent_received": money("1200"), "utility_received": 0, "other_received": 0, "received": money("1200")}, d


def test_lowered_rent_bill_to_received_counts_only_received_as_rent(env, sept_billed):
    """D2 抹零：1000 收 980 后改到 980 结清 → 租金桶 +980（清单 SC-10 同口径），没有其它桶。"""
    lease = sept_billed[1]
    b = env.bill_of(lease["id"], "rent", "2026-09")
    before = env.income_row("2026-09")
    env.pay(b["id"], "980")
    assert env.update_bill(b["id"], amount_due="980").data["status"] == "paid"
    d = _income_delta(env, before)
    assert d == {"rent_received": money("980"), "utility_received": 0, "other_received": 0, "received": money("980")}, d


def test_raised_combined_bill_surcharge_goes_to_rent_bucket_utility_unchanged(env, sept_billed):
    """月付综合单 1000 + 水费 30 = 1030 上调到 1100（surcharge +70）：调增跟账单类型（租金单）进租金桶——
    收清后 租金 1000 + 70 = 1070、水电 30。"""
    lease = sept_billed[2]
    b = env.bill_of(lease["id"], "rent", "2026-09")
    assert lines_of(b) == {"rent": money("1000"), "water": money("30")}
    before = env.income_row("2026-09")
    assert env.update_bill(b["id"], amount_due="1100").status == 200
    env.pay(b["id"], "1100")
    d = _income_delta(env, before)
    assert d == {"rent_received": money("1070"), "utility_received": money("30"), "other_received": 0, "received": money("1100")}, d


def test_discounted_combined_bill_discount_spread_over_positive_lines(env, sept_billed):
    """综合单 1030 减免到 1000（discount −30），收清：减免按正额行占比摊回各桶（ADR-0002）——
    租金 = 1000 × 1000/1030 = 970.873… → 970.87，水电 = 30 × 1000/1030 = 29.126… → 29.13，合计 1000。"""
    lease = sept_billed[3]
    b = env.bill_of(lease["id"], "rent", "2026-09")
    before = env.income_row("2026-09")
    assert env.update_bill(b["id"], amount_due="1000").status == 200
    env.pay(b["id"], "1000")
    d = _income_delta(env, before)
    rent = (Decimal("1000") * Decimal("1000") / Decimal("1030")).quantize(CENT, ROUND_HALF_UP)
    util = (Decimal("30") * Decimal("1000") / Decimal("1030")).quantize(CENT, ROUND_HALF_UP)
    assert (rent, util) == (Decimal("970.87"), Decimal("29.13"))
    assert d == {"rent_received": rent, "utility_received": util, "other_received": 0, "received": money("1000")}, d


# ------------------------------------------------------------------ D-04：多笔收款跨过应收（退租多缴来源单）的分桶
def _split_ref(lines: dict[str, Decimal], due: Decimal, amount: Decimal, before: Decimal) -> tuple[Decimal, Decimal]:
    """独立手算（ADR-0002 / ADR-0005 补充、清单 D-04 修法）：这笔收款落在应收以内的部分按行项目比例
    （逐笔 HALF_UP 到分）分到租金 / 水电，超出应收的部分（多缴）整笔记租金。返回 (租金, 水电)。"""
    within = min(max(before + amount, Decimal(0)), due) - min(max(before, Decimal(0)), due)
    excess = amount - within
    rent = (lines.get("rent", Decimal(0)) * within / due).quantize(CENT, ROUND_HALF_UP)
    util = (sum((v for k, v in lines.items() if k in ("water", "electric", "gas")), Decimal(0)) * within / due).quantize(CENT, ROUND_HALF_UP)
    return rent + excess, util


@pytest.mark.parametrize("pays", [("500", "515"), ("1015",), ("15", "1000"), ("700", "300", "15")],
                         ids=["500+515", "一笔", "15+1000", "三笔"])
def test_overpaid_source_bill_income_buckets_with_multiple_payments(env, pays):
    """D-04：综合单 租金 1000 + 水费 15 = 1015 分几笔收清；9/15 退租（当月只住 15 天）→ 应收降到 租金 500 + 水费 15 = 515
    （不 floor），已收 1015 不变，多缴 500 记在来源单 overpaid_out、随押金退还单退回。
    到账月（2026-09）收入的真实构成：租金 500、水电 15、合计 515（= 1015 收进来 − 500 退回冲减）。
    修复前按「收款 ÷ 应收」等比放大每一行：水电记成 15 × 1015/515 = 29.56，租金少记 14.56。"""
    lease = _lease_2026(env)
    assert env.water(lease["id"], "2026-09", adults=1).data["saved"]
    env.generate_ok("2026-09")
    b = env.bill_of(lease["id"], "rent", "2026-09")
    assert lines_of(b) == {"rent": money("1000"), "water": money("15")}
    before = env.income_row("2026-09")
    for amt in pays:
        assert env.pay(b["id"], amt).status == 200
    assert env.bill(b["id"])["status"] == "paid"
    r = env.post(f"/leases/{lease['id']}/checkout", json={"checkout_date": "2026-09-15"})
    assert r.status == 200, repr(r)
    assert money(r.data["overpaid"]) == money("500") and money(r.data["refund"]) == money("500")
    nb = env.bill(b["id"])
    assert lines_of(nb) == {"rent": money("500"), "water": money("15")}                 # 1000×15÷30 = 500
    assert (money(nb["amount_due"]), money(nb["amount_received"]), nb["status"]) == (money("515"), money("1015"), "paid")
    assert money(nb["detail"]["overpaid_out"]) == money("500")
    # 独立手算逐笔分桶
    lines, due, before_amt = {"rent": Decimal("500"), "water": Decimal("15")}, Decimal("515"), Decimal("0")
    exp_rent = exp_util = Decimal("0")
    for amt in pays:
        r_, u_ = _split_ref(lines, due, Decimal(amt), before_amt)
        exp_rent, exp_util, before_amt = exp_rent + r_, exp_util + u_, before_amt + Decimal(amt)
    exp_rent -= Decimal("500")                                                              # 退回的多缴在退租账期从租金桶冲回
    d = _income_delta(env, before, keys=("rent_received", "utility_received", "other_received", "received", "overpaid_returned"))
    assert exp_rent + exp_util == Decimal("515.00")
    assert d["utility_received"] == exp_util and d["rent_received"] == exp_rent, d
    assert d["utility_received"] == money("15.00") and d["rent_received"] == money("500.00"), f"真实构成 租金 500 / 水电 15，实际 {d}"
    assert d["other_received"] == 0 and d["received"] == money("515") and d["overpaid_returned"] == money("500")
    assert_invariants_green(env, "多缴来源单分桶")


# ------------------------------------------------------------------ D2 × 并发：改额与收款同时提交
def test_concurrent_adjust_and_payment_never_leave_received_above_due(env):
    """已收 500 的 1000 元单：同时「再收 300」与「改额到 700」。两者都在账单行锁内校验，无论谁先：
    先收后改 → 已收 800 > 700 改额被拒（bill_amount_below_received）；先改后收 → 余额 200 < 300 收款被拒。
    10 轮都不能出现 已收 > 应收、状态与金额不符或 500。"""
    import threading

    issues = []
    for _ in range(10):
        y = env.next_year()
        lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
        env.generate_ok(per(y, 1))
        b = env.bill_of(lease["id"], "rent", per(y, 1))
        env.pay(b["id"], "500")
        out, bar = {}, threading.Barrier(2)

        def pay():
            bar.wait(timeout=10)
            out["pay"] = env.pay(b["id"], "300")

        def adj():
            bar.wait(timeout=10)
            out["adj"] = env.update_bill(b["id"], amount_due="700")

        ts = [threading.Thread(target=pay), threading.Thread(target=adj)]
        [t.start() for t in ts]
        [t.join(timeout=60) for t in ts]
        nb = env.bill(b["id"])
        rec, due, st = money(nb["amount_received"]), money(nb["amount_due"]), nb["status"]
        consistent = rec <= due and ((rec == due and st == "paid") or (rec < due and st == "partial"))
        exactly_one = (out["pay"].status == 200) != (out["adj"].status == 200)
        if not consistent or not exactly_one or any(r.status >= 500 for r in out.values()):
            issues.append((out["pay"].status, out["adj"].status, str(rec), str(due), st))
    assert not issues, issues
    assert_invariants_green(env, "改额与收款并发")
