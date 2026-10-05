"""T3-05 改动前后差值验证：新建合同 → 出账 → 收款 → 调额 → 作废 → 退租 → 退款，
每一步后工作台 / 收入报表 / 押金台账 / 账单列表汇总的**变化量**与手算一致。

第二轮（2026-10 修复轮后）按新规则改写 / 新增：
- 退租不 floor（E1）：多缴来源单应收降到公平值、已收保持原值，账期口径 least(已收, 应收) 自动扣掉多缴；
- D2 部分收款后改额抹零（新应收 ≥ 已收，= 已收即结清；上调记 surcharge，收入跟单据类型走）；
- D3 退租前手工单从押金扣、计收入，`?dry_run=true` 预览 = 正式结果且不落库；
- D4 押金退还单改低 → 退租后追加扣款单（押金抵扣、计「其他」收入、台账 applied、在手押金同步），改高后进先出撤销；
- D-04 多缴来源单分桶：应收以内按行项目、超出部分记租金桶，冲回后净额 = 真实构成。

占用：只在 T3 自建的院落/房间里操作（院落名 T3-flow-*），不碰任何 SC 合同/账单。
汇总类断言用差值（操作前一次快照、操作后一次快照），绝对值只对「自己的院落」断言。
手算公式写在各用例注释里。
"""
from decimal import ROUND_HALF_UP, Decimal

import pytest

from conftest import TODAY, invariants, money
from t3_common import (D, all_bills, dep_delta, get, income_delta, kpi_delta, new_courtyard, new_lease, new_room, pay,
                       post, put, raw, snapshot, uk)

P = "2026-09"


def q2(x) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _mine(client, admin, cid):
    """自己院落的账单汇总 + 工作台院落行。"""
    s = get(client, admin, "/bills", page_size=1, courtyard_id=cid)["summary"]
    row = next(r for r in get(client, admin, "/dashboard/stats")["courtyard_collection"] if r["id"] == cid)
    return s, row


def _bill(client, admin, lease_id, type_, period=None):
    return next(b for b in all_bills(client, admin, lease_id=lease_id)
                if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided")


def _bills(client, admin, lease_id, type_):
    return [b for b in all_bills(client, admin, lease_id=lease_id) if b["type"] == type_]


def _lines(b):
    return {x["code"]: D(str(x["amount"])) for x in b["charge_lines"]}


def _setup(client, admin, tag, rent="1000", deposit="500", start="2026-09-01", end="2027-08-31", **kw):
    post(client, admin, "/bills/generate", {"period": P})     # 先把别的（上一轮留下的）合同缺账补齐，免得串进本用例的差值
    cid = new_courtyard(client, admin, name=f"T3-flow-{tag}-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    lease = new_lease(client, admin, room["id"], start, end, rent=rent, deposit=deposit, **kw)
    return cid, room, lease


def _err(r):
    return r.json().get("code") or r.json().get("error_code") or r.text


# ======================================================================================
def test_flow_sign_generate_pay_adjust_void(client, admin, staff):
    cid, room, lease = _setup(client, admin, "A")
    L = lease["id"]

    # ---- 1. 签约：只开一张押金单 500（电费押金 0 不开单），不产生收入口径金额 ----
    s0 = snapshot(client, admin)
    assert [b["type"] for b in all_bills(client, admin, lease_id=L)] == ["deposit"]
    dep = _bill(client, admin, L, "deposit")
    assert money(dep["amount_due"]) == D("500.00") and dep["status"] == "unpaid"
    s1 = snapshot(client, admin)
    dep_overdue = 1 if dep["due_date"] < str(TODAY) else 0
    assert kpi_delta(s0, s1, "month_due") == 0 and kpi_delta(s0, s1, "month_received") == 0
    mine, row = _mine(client, admin, cid)
    assert money(mine["deposit_due"]) == D("500") and money(mine["income_due"]) == 0 and money(mine["income_remaining"]) == 0
    assert money(row["amount_due"]) == 0 and row["recovery_rate"] is None, "没有收入类账单：回收率不应是 0% 或 100%"

    # ---- 2. 出账 2026-09：整月租金 1000（月付，9/1 起租不折算），应缴日 9/1 → 已逾期 28 天 ----
    gen = post(client, admin, "/bills/generate", {"period": P})
    assert gen["created_count"] == 1, gen          # 只有本合同缺账（SC 数据早已出过 9 月账）
    rent = _bill(client, admin, L, "rent", P)
    assert money(rent["amount_due"]) == D("1000.00") and rent["due_date"] == "2026-09-01"
    s2 = snapshot(client, admin)
    assert kpi_delta(s1, s2, "month_due") == D("1000.00")
    assert kpi_delta(s1, s2, "month_received") == 0
    assert kpi_delta(s1, s2, "overdue_count") == 1 and kpi_delta(s1, s2, "overdue_amount") == D("1000.00")
    assert income_delta(s1, s2, P, "due") == D("1000.00") and income_delta(s1, s2, P, "received") == 0
    mine, row = _mine(client, admin, cid)
    assert money(row["amount_due"]) == D("1000.00") and money(row["amount_received"]) == 0 and row["recovery_rate"] == 0.0
    assert post(client, admin, "/bills/generate", {"period": P})["created_count"] == 0
    s2b = snapshot(client, admin)
    assert kpi_delta(s2, s2b, "month_due") == 0

    # ---- 3. 收押金 500：押金台账收取 +500、在手 +500、未收 −500；收入口径一分不动 ----
    pay(client, admin, dep["id"], "500", key=uk())
    s3 = snapshot(client, admin)
    assert dep_delta(s2, s3, "collected") == D("500") and dep_delta(s2, s3, "holding") == D("500")
    assert dep_delta(s2, s3, "unpaid_deposit") == D("-500")
    for k in ("month_due", "month_received"):
        assert kpi_delta(s2, s3, k) == 0, f"押金不是收入：{k}"
    assert income_delta(s2, s3, P, "received") == 0 and income_delta(s2, s3, P, "period_received") == 0
    assert kpi_delta(s2, s3, "overdue_count") == -dep_overdue and kpi_delta(s2, s3, "overdue_amount") == D("-500") * dep_overdue

    # ---- 4. 租金收 400（部分）：实收 +400；租金桶 +400；逾期金额 −400、笔数不变；回收率 40.00 ----
    pay(client, admin, rent["id"], "400", key=uk())
    s4 = snapshot(client, admin)
    assert kpi_delta(s3, s4, "month_received") == D("400") and kpi_delta(s3, s4, "month_due") == 0
    assert income_delta(s3, s4, P, "received") == D("400") and income_delta(s3, s4, P, "period_received") == D("400")
    assert income_delta(s3, s4, P, "rent_received") == D("400")
    assert income_delta(s3, s4, P, "utility_received") == 0 and income_delta(s3, s4, P, "other_received") == 0
    assert kpi_delta(s3, s4, "overdue_amount") == D("-400") and kpi_delta(s3, s4, "overdue_count") == 0
    mine, row = _mine(client, admin, cid)
    assert row["recovery_rate"] == 40.0 and money(row["amount_received"]) == D("400")
    assert money(mine["income_remaining"]) == D("600")

    # ---- 5. 超额收款被拒、不改任何账；再收 600 结清 ----
    pay(client, admin, rent["id"], "600.01", key=uk(), expect=400)
    assert income_delta(s4, snapshot(client, admin), P, "received") == 0
    pay(client, admin, rent["id"], "600", key=uk())
    s5 = snapshot(client, admin)
    assert kpi_delta(s4, s5, "month_received") == D("600")
    assert kpi_delta(s4, s5, "overdue_count") == -1 and kpi_delta(s4, s5, "overdue_amount") == D("-600")
    mine, row = _mine(client, admin, cid)
    assert row["recovery_rate"] == 100.0
    assert (money(mine["income_due"]), money(mine["income_received"]), money(mine["income_remaining"])) == (D(1000), D(1000), D(0))

    # ---- 6. 手工单 120（其他，应缴日 9/10 已逾期）：应收 +120、逾期 +1/+120 ----
    man = post(client, admin, "/bills", {"lease_id": L, "type": "other", "amount_due": "120", "due_date": "2026-09-10", "remark": "T3 手工"})
    s6 = snapshot(client, admin)
    assert kpi_delta(s5, s6, "month_due") == D("120") and kpi_delta(s5, s6, "overdue_count") == 1
    assert kpi_delta(s5, s6, "overdue_amount") == D("120")
    up = put(client, admin, f"/bills/{man['id']}", {"amount_due": "100"})
    assert money(up["amount_due"]) == D("100")
    assert sum((D(str(l["amount"])) for l in up["charge_lines"]), D(0)) == D("100"), "费用行之和必须等于应收"
    assert [l["amount"] for l in up["charge_lines"] if l["code"] == "discount"] == [-20.0]
    s7 = snapshot(client, admin)
    assert kpi_delta(s6, s7, "month_due") == D("-20") and kpi_delta(s6, s7, "overdue_amount") == D("-20")
    pay(client, admin, man["id"], "100", key=uk())
    s8 = snapshot(client, admin)
    assert income_delta(s7, s8, P, "other_received") == D("100") and income_delta(s7, s8, P, "rent_received") == 0
    assert kpi_delta(s7, s8, "month_received") == D("100") and kpi_delta(s7, s8, "overdue_count") == -1

    # ---- 7. 作废：未收单可作废（应收/逾期回退）；已收单不可作废；房管员不可作废 ----
    man2 = post(client, admin, "/bills", {"lease_id": L, "type": "other", "amount_due": "50", "due_date": "2026-09-05"})
    s9 = snapshot(client, admin)
    assert kpi_delta(s8, s9, "month_due") == D("50") and kpi_delta(s8, s9, "overdue_amount") == D("50")
    assert raw(client, staff, "POST", f"/bills/{man2['id']}/void").status_code == 403
    post(client, admin, f"/bills/{man2['id']}/void")
    s10 = snapshot(client, admin)
    assert kpi_delta(s9, s10, "month_due") == D("-50") and kpi_delta(s9, s10, "overdue_amount") == D("-50")
    assert kpi_delta(s9, s10, "overdue_count") == -1
    assert kpi_delta(s8, s10, "month_due") == 0 and kpi_delta(s8, s10, "overdue_amount") == 0
    assert income_delta(s9, s10, P, "due") == D("-50")
    r = raw(client, admin, "POST", f"/bills/{man['id']}/void")
    assert r.status_code == 400, "已收款账单不可作废"
    pay(client, admin, man2["id"], "10", key=uk(), expect=400)
    assert income_delta(s10, snapshot(client, admin), P, "received") == 0
    v = get(client, admin, "/bills", page_size=1, courtyard_id=cid, status="voided")
    assert v["total"] == 1 and money(v["summary"]["total_due"]) == 0

    # ---- 8. 本院落最终绝对值：押金 500 已收；收入类 1000 + 100 全收 ----
    mine, row = _mine(client, admin, cid)
    assert (money(mine["income_due"]), money(mine["income_received"])) == (D("1100"), D("1100"))
    assert (money(mine["deposit_due"]), money(mine["deposit_received"])) == (D("500"), D("500"))
    assert money(mine["total_due"]) == D("1600") and money(mine["total_received"]) == D("1600")
    assert mine["count"] == 3
    assert invariants(client, admin)["ok"]


# ======================================================================================
def test_flow_checkout_and_refund_deltas(client, admin, staff):
    """退租折算 + 多缴 + 押金退还（不 floor，E1）。手算（today=2026-09-29，租 9/1 起，月租 1000，押金 800）：
      9 月已收整月 1000；9/20 退租 → 折算 1000×20÷30 = 666.666… → 666.67；多缴 = 1000 − 666.67 = 333.33
      租金单：应收降到公平值 666.67、已收保持 1000、detail.overpaid_out = 333.33
      应退 = 押金 800 − 欠缴 0 − 赔偿 0 + 多缴 333.33 = 1133.33（其中多缴 333.33）
      账期口径：应收 −333.33；实收 least(1000, 666.67) − 1000 = −333.33
      到账月口径：流水不变，退还单开出即把多缴 333.33 从租金桶冲回
    """
    cid, room, lease = _setup(client, admin, "B", deposit="800")
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    dep, rent = _bill(client, admin, L, "deposit"), _bill(client, admin, L, "rent", P)
    pay(client, admin, dep["id"], "800", key=uk())
    pay(client, admin, rent["id"], "1000", key=uk())
    a = snapshot(client, admin)

    res = post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20"})
    prorated = q2(Decimal(1000) * 20 / 30)
    over = D(1000) - prorated
    refund_total = D(800) + over
    assert (prorated, over, refund_total) == (D("666.67"), D("333.33"), D("1133.33"))
    b = snapshot(client, admin)
    rent_after = _bill(client, admin, L, "rent", P)
    assert rent_after["id"] == rent["id"], "当月已收的单不作废，原单改写"
    assert (money(rent_after["amount_due"]), money(rent_after["amount_received"]), rent_after["status"]) == (prorated, D("1000.00"), "paid")
    assert D(str(rent_after["detail"]["overpaid_out"])) == over
    assert _lines(rent_after) == {"rent": prorated}
    assert money(res["prorated_rent"]) == prorated and money(res["overpaid"]) == over and money(res["refund"]) == refund_total
    # 账期口径（E1）
    assert kpi_delta(a, b, "month_due") == -over and kpi_delta(a, b, "month_received") == -over
    assert income_delta(a, b, P, "due") == -over and income_delta(a, b, P, "period_received") == -over
    # 到账月口径：冲回多缴
    assert income_delta(a, b, P, "overpaid_returned") == over
    assert income_delta(a, b, P, "received") == -over
    assert income_delta(a, b, P, "rent_received") == -over
    assert income_delta(a, b, P, "utility_received") == 0 and income_delta(a, b, P, "other_received") == 0
    # 押金台账：收取/在手不变；待退押金 +800、待退多缴 +333.33
    assert dep_delta(a, b, "collected") == 0 and dep_delta(a, b, "holding") == 0
    assert dep_delta(a, b, "pending_refund") == D("800.00") and dep_delta(a, b, "pending_overpaid") == over
    assert kpi_delta(a, b, "deposit_refund_pending") == D("800.00") and kpi_delta(a, b, "deposit_overpaid_pending") == over
    assert kpi_delta(a, b, "overdue_count") == 0 and kpi_delta(a, b, "overdue_amount") == 0
    refund = _bill(client, admin, L, "deposit_refund")
    assert money(refund["amount_due"]) == refund_total and refund["status"] == "unpaid"
    assert D(str(refund["detail"]["overpaid"])) == over
    assert refund["effective_status"] == "unpaid" and refund["effective_status_label"] == "待退", "退款单不应展示为逾期 / 待收"

    # ---- 房管员不能退款；超额退款被拒；0/负数被拒 ----
    assert raw(client, staff, "POST", f"/bills/{refund['id']}/refund", json={"amount": "1"}).status_code == 403
    assert raw(client, admin, "POST", f"/bills/{refund['id']}/refund", json={"amount": "1133.34"}).status_code == 400
    assert raw(client, admin, "POST", f"/bills/{refund['id']}/refund", json={"amount": "0"}).status_code == 422
    assert raw(client, admin, "POST", f"/bills/{refund['id']}/refund", json={"amount": "-5"}).status_code == 422
    assert raw(client, admin, "POST", f"/bills/{refund['id']}/pay", json={"amount": "5", "pay_method": "cash"}).status_code == 400
    c0 = snapshot(client, admin)
    assert dep_delta(b, c0, "refunded") == 0

    # ---- 部分退款 500：多缴按「已退÷应退」比例拆出 ----
    post(client, admin, f"/bills/{refund['id']}/refund", {"amount": "500", "pay_method": "cash", "idempotency_key": uk()})
    c = snapshot(client, admin)
    over_part = q2(over * 500 / refund_total)
    dep_part = D("500.00") - over_part
    assert dep_delta(b, c, "refunded_overpaid") == over_part
    assert dep_delta(b, c, "refunded") == dep_part
    assert dep_delta(b, c, "holding") == -dep_part
    assert dep_delta(b, c, "pending_refund") + dep_delta(b, c, "pending_overpaid") == D("-500.00")
    for k in ("month_due", "month_received", "overdue_count", "overdue_amount"):
        assert kpi_delta(b, c, k) == 0, k
    assert income_delta(b, c, P, "received") == 0 and income_delta(b, c, P, "period_received") == 0
    mid = _bill(client, admin, L, "deposit_refund")
    assert mid["status"] == "partial" and mid["effective_status_label"] == "部分已退"

    # ---- 退清（默认全额待退 633.33）----
    post(client, admin, f"/bills/{refund['id']}/refund", {"pay_method": "cash", "idempotency_key": uk()})
    d = snapshot(client, admin)
    assert dep_delta(b, d, "refunded") == D("800.00") and dep_delta(b, d, "refunded_overpaid") == over
    assert dep_delta(b, d, "holding") == D("-800.00")
    assert dep_delta(a, d, "holding") == D("-800.00")
    assert dep_delta(b, d, "pending_refund") == D("-800.00") and dep_delta(b, d, "pending_overpaid") == -over
    done = _bill(client, admin, L, "deposit_refund")
    assert done["status"] == "paid" and money(done["amount_received"]) == refund_total and done["effective_status_label"] == "已退"
    assert raw(client, admin, "POST", f"/bills/{refund['id']}/refund", json={"amount": "1"}).status_code == 400
    assert invariants(client, admin)["ok"]
    mine, row = _mine(client, admin, cid)
    assert money(mine["refund_due"]) == refund_total and money(mine["refund_received"]) == refund_total
    assert money(mine["refund_remaining"]) == 0
    # 本院落账期口径：应收 666.67、经营已收 least = 666.67（不是 1000），回收率 100，三个数自洽
    assert (money(row["amount_due"]), money(row["amount_received"]), row["recovery_rate"]) == (prorated, prorated, 100.0)
    assert (money(mine["income_due"]), money(mine["income_received"]), money(mine["income_remaining"])) == (prorated, prorated, D(0))


# ======================================================================================
def test_flow_checkout_with_arrears_deposit_offset_deltas(client, admin):
    """押金抵扣欠缴：租 9/1 起，月租 1000、押金 800（已收），9 月租金一分没收；9/20 退租。
      折算 666.67 → 欠缴 666.67；押金 800 先抵 666.67 → 剩 133.33 退还（无多缴）
      收入：押金抵扣流水计入收入（到账月 = 退租日 9 月），在手押金 −666.67（applied +666.67）
    """
    cid, room, lease = _setup(client, admin, "C", deposit="800")
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    dep = _bill(client, admin, L, "deposit")
    pay(client, admin, dep["id"], "800", key=uk())
    a = snapshot(client, admin)
    post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20"})
    b = snapshot(client, admin)
    owed = q2(Decimal(1000) * 20 / 30)
    rent = _bill(client, admin, L, "rent", P)
    assert (money(rent["amount_due"]), money(rent["amount_received"]), rent["status"]) == (owed, owed, "paid")
    assert income_delta(a, b, P, "due") == owed - D(1000)
    assert income_delta(a, b, P, "period_received") == owed
    assert income_delta(a, b, P, "received") == owed, "押金抵扣的部分转为收入（到账月 = 9 月）"
    assert income_delta(a, b, P, "rent_received") == owed
    assert dep_delta(a, b, "applied") == owed and dep_delta(a, b, "holding") == -owed
    assert dep_delta(a, b, "pending_refund") == D("800") - owed and dep_delta(a, b, "pending_overpaid") == 0
    assert kpi_delta(a, b, "overdue_count") == -1 and kpi_delta(a, b, "overdue_amount") == D("-1000")
    pays = get(client, admin, f"/bills/{rent['id']}")["payments"]
    assert [(p["pay_method"], money(p["amount"])) for p in pays] == [("deposit", owed)]
    assert invariants(client, admin)["ok"]


# ======================================================================================
def test_flow_utility_split_into_rent_and_utility_buckets(client, admin):
    """月付综合账单：租金 1000 + 电费 60 度×1.50 = 90 → 应收 1090。
    收 545（一半）→ 租金桶 500 / 水电桶 45；再收 545 → 租金桶 +500 / 水电桶 +45；合计 1000 / 90。
    """
    cid, room, lease = _setup(client, admin, "D", deposit="0")
    L = lease["id"]
    post(client, admin, "/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "100",
                                    "reading_date": "2026-08-31", "billing_month": "2026-08"})
    post(client, admin, "/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "160",
                                    "reading_date": "2026-09-28", "billing_month": P})
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, L, "rent", P)
    assert money(rent["amount_due"]) == D("1090.00"), rent["charge_lines"]
    a = snapshot(client, admin)
    pay(client, admin, rent["id"], "545", key=uk())
    b = snapshot(client, admin)
    assert income_delta(a, b, P, "received") == D("545")
    assert income_delta(a, b, P, "rent_received") == D("500.00") and income_delta(a, b, P, "utility_received") == D("45.00")
    assert income_delta(a, b, P, "other_received") == 0
    pay(client, admin, rent["id"], "545", key=uk())
    c = snapshot(client, admin)
    assert income_delta(a, c, P, "rent_received") == D("1000.00") and income_delta(a, c, P, "utility_received") == D("90.00")
    assert income_delta(a, c, P, "other_received") == 0
    ta, tc = a["stats"]["income_trend"], c["stats"]["income_trend"]
    assert money(tc["utility"][-1]) - money(ta["utility"][-1]) == D("90.00")
    assert money(tc["rent"][-1]) - money(ta["rent"][-1]) == D("1000.00")
    assert invariants(client, admin)["ok"]


# ======================================================================================
# D2：部分收款后改额（上一轮 BUG-T3-06a/06b 已修：上调记 surcharge、收入跟单据类型）
# ======================================================================================
def test_raise_bill_amount_does_not_create_positive_discount_line(client, admin):
    cid, room, lease = _setup(client, admin, "E", deposit="0")
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, lease["id"], "rent", P)
    up = put(client, admin, f"/bills/{rent['id']}", {"amount_due": "1200"})
    assert money(up["amount_due"]) == D("1200")
    assert all(l["amount"] < 0 for l in up["charge_lines"] if l["code"] == "discount"), f"出现正数「减免」行: {up['charge_lines']}"
    assert _lines(up) == {"rent": D("1000.00"), "surcharge": D("200.00")}


def test_raise_rent_bill_amount_is_classified_as_rent(client, admin):
    """账单应收被手工上调（如补收涨租）后收齐：租金单的钱全部归「租金实收」。"""
    cid, room, lease = _setup(client, admin, "K", deposit="0")
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, lease["id"], "rent", P)
    a = snapshot(client, admin)
    put(client, admin, f"/bills/{rent['id']}", {"amount_due": "1200"})
    pay(client, admin, rent["id"], "1200", key=uk())
    b = snapshot(client, admin)
    assert income_delta(a, b, P, "received") == D("1200")
    assert income_delta(a, b, P, "rent_received") == D("1200")
    assert income_delta(a, b, P, "other_received") == 0


def test_d2_partial_paid_then_round_down_to_received(client, admin, staff):
    """D2「收一部分、剩下抹零」（同 SC-10 的形态，自建房间做差值）：
      9 月租金 1000 收 980 → 改到 990（discount −10，仍部分收）→ 试改 979.99 被拒（400 bill_amount_below_received，提示已收 980）
      → 改到 980（discount −20）= 已收即结清。
      差值：账期应收 −20、实收 0；逾期 −1 张 / −20（剩余 20 → 0）；收入 980 全进租金桶（减免按正额行比例摊回租金）。
    """
    cid, room, lease = _setup(client, admin, "D2", deposit="0")
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, lease["id"], "rent", P)
    s0 = snapshot(client, admin)
    pay(client, admin, rent["id"], "980", key=uk())
    s1 = snapshot(client, admin)
    up = put(client, admin, f"/bills/{rent['id']}", {"amount_due": "990"})
    assert (money(up["amount_due"]), up["status"]) == (D("990"), "partial")
    assert _lines(up) == {"rent": D("1000.00"), "discount": D("-10.00")}
    s2 = snapshot(client, admin)
    assert kpi_delta(s1, s2, "month_due") == D("-10") and kpi_delta(s1, s2, "overdue_amount") == D("-10")
    assert kpi_delta(s1, s2, "overdue_count") == 0
    r = raw(client, admin, "PUT", f"/bills/{rent['id']}", json={"amount_due": "979.99"})
    assert r.status_code == 400 and "bill_amount_below_received" in r.text and "980" in r.json()["message"], r.text
    assert snapshot(client, admin)["stats"]["kpi"] == s2["stats"]["kpi"], "被拒的改额不能改任何账"
    # 房管员也能对普通账单改额（押金类才限管理员）
    up = put(client, staff, f"/bills/{rent['id']}", {"amount_due": "980"})
    assert (money(up["amount_due"]), money(up["amount_received"]), up["status"]) == (D("980"), D("980"), "paid")
    assert _lines(up) == {"rent": D("1000.00"), "discount": D("-20.00")}
    s3 = snapshot(client, admin)
    assert kpi_delta(s0, s3, "month_due") == D("-20") and kpi_delta(s0, s3, "month_received") == D("980")
    assert kpi_delta(s0, s3, "overdue_count") == -1 and kpi_delta(s0, s3, "overdue_amount") == D("-1000")
    assert income_delta(s0, s3, P, "rent_received") == D("980") and income_delta(s0, s3, P, "other_received") == 0
    mine, row = _mine(client, admin, cid)
    assert (money(mine["income_due"]), money(mine["income_received"]), money(mine["income_remaining"])) == (D("980"), D("980"), D("0"))
    assert row["recovery_rate"] == 100.0
    # 已结清的单不能再改额
    r = raw(client, admin, "PUT", f"/bills/{rent['id']}", json={"amount_due": "970"})
    assert r.status_code == 400
    assert invariants(client, admin)["ok"]


def test_d2_partial_paid_then_raise_keeps_partial(client, admin):
    """部分收款 300 后上调到 1200（SC-11 形态）：surcharge +200，仍部分收，待收 900；逾期金额 +200。"""
    cid, room, lease = _setup(client, admin, "D2b", deposit="0")
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, lease["id"], "rent", P)
    pay(client, admin, rent["id"], "300", key=uk())
    a = snapshot(client, admin)
    up = put(client, admin, f"/bills/{rent['id']}", {"amount_due": "1200"})
    assert (money(up["amount_due"]), up["status"]) == (D("1200"), "partial")
    b = snapshot(client, admin)
    assert kpi_delta(a, b, "month_due") == D("200") and kpi_delta(a, b, "overdue_amount") == D("200")
    assert kpi_delta(a, b, "month_received") == 0
    mine, _ = _mine(client, admin, cid)
    assert money(mine["income_remaining"]) == D("900")


@pytest.mark.parametrize("amount", ["0", "-1", "0.004", "abc", "100000000.00"])
def test_d2_invalid_amounts_rejected_without_changing_books(client, admin, amount):
    cid, room, lease = _setup(client, admin, f"D2x", deposit="0")
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, lease["id"], "rent", P)
    pay(client, admin, rent["id"], "100", key=uk())
    a = snapshot(client, admin)
    r = raw(client, admin, "PUT", f"/bills/{rent['id']}", json={"amount_due": amount})
    assert r.status_code in (400, 422), (amount, r.status_code, r.text)
    assert snapshot(client, admin)["stats"]["kpi"] == a["stats"]["kpi"]
    assert money(_bill(client, admin, lease["id"], "rent", P)["amount_due"]) == D("1000")


@pytest.mark.parametrize("amount", ["0.10", "0.20"])
def test_bill_list_summary_has_no_float_noise(client, admin, amount):
    """T3 专属院落：两张手工单：0.10 已收（paid 组）与 0.20 未收（unpaid 组）。应收合计应是 0.30（上一轮 BUG-T3-07 已修）。"""
    cid = new_courtyard(client, admin, name=f"T3-flow-F-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    lease = new_lease(client, admin, room["id"], "2026-09-01", "2027-08-31", rent="1000", deposit="0")
    b1 = post(client, admin, "/bills", {"lease_id": lease["id"], "type": "other", "amount_due": "0.10", "due_date": "2026-09-30"})
    pay(client, admin, b1["id"], "0.10", key=uk())
    post(client, admin, "/bills", {"lease_id": lease["id"], "type": "other", "amount_due": "0.20", "due_date": "2026-09-30"})
    s = get(client, admin, "/bills", page_size=1, courtyard_id=cid)["summary"]
    assert D(repr(s["total_due"])) == D("0.30"), f"total_due={s['total_due']!r}"
    assert D(repr(s["total_received"])) == D("0.10")
    assert D(repr(s["income_due"])) == D("0.30") and D(repr(s["income_remaining"])) == D("0.20")


# ======================================================================================
# 退租重算「当月已部分收款」的承载单（上一轮 BUG-T3-12a/12b 已修：U-04 改写行项目）
# ======================================================================================
def _partial_paid_checkout_with_utilities(client, admin, tag):
    """9/1 起租、月租 1000、无押金；基准读数 100；9 月租金先收 400；9/20 退租：终读 160（60 度×1.50=90）+ 水费 30。
    手算：租金 1000×20÷30 = 666.67；水费 30.00；电费 90.00 → 当期单应收 786.67；已收 400 → 欠 386.67。"""
    cid, room, lease = _setup(client, admin, tag, deposit="0")
    L = lease["id"]
    post(client, admin, "/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "100",
                                            "reading_date": "2026-08-31", "billing_month": "2026-08"})
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, L, "rent", P)
    s0 = snapshot(client, admin)
    pay(client, admin, rent["id"], "400", key=uk())
    res = post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30"})
    return cid, L, rent, s0, res


def test_partial_paid_checkout_amounts_are_right(client, admin):
    cid, L, rent, s0, res = _partial_paid_checkout_with_utilities(client, admin, "G")
    b = _bill(client, admin, L, "rent", P)
    assert money(b["amount_due"]) == D("786.67") and money(b["amount_received"]) == D("400.00")
    assert money(res["prorated_rent"]) == D("666.67") and money(res["unpaid_total"]) == D("386.67")
    # 押金 0：应退 = 0 − 386.67 → 租客另付，不开退还单
    assert money(res["refund"]) == D("-386.67") and not _bills(client, admin, L, "deposit_refund")
    assert invariants(client, admin)["ok"]


def test_partial_paid_checkout_bill_lines_reflect_real_charges(client, admin):
    cid, L, rent, s0, res = _partial_paid_checkout_with_utilities(client, admin, "H")
    b = _bill(client, admin, L, "rent", P)
    assert _lines(b) == {"rent": D("666.67"), "water": D("30.00"), "electric": D("90.00")}, b["charge_lines"]


def test_partial_paid_checkout_income_buckets(client, admin):
    cid, L, rent, s0, res = _partial_paid_checkout_with_utilities(client, admin, "J")
    b = _bill(client, admin, L, "rent", P)
    pay(client, admin, b["id"], "386.67", key=uk())
    s1 = snapshot(client, admin)
    assert income_delta(s0, s1, P, "received") == D("786.67")
    assert income_delta(s0, s1, P, "utility_received") == D("120.00"), "水电桶（水费 30 + 电费 90）"
    assert income_delta(s0, s1, P, "rent_received") == D("666.67"), "租金桶"
    assert income_delta(s0, s1, P, "other_received") == 0


def test_checkout_note_about_unpaid_compensation_is_truthful(client, admin):
    """押金 1000 足够抵：欠缴 + 赔偿 100.50 全由押金抵扣；结算提示不应声称还有未收赔偿单（上一轮 BUG-T3-13 已修）。"""
    cid, room, lease = _setup(client, admin, "I", deposit="1000")
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    dep = _bill(client, admin, L, "deposit")
    pay(client, admin, dep["id"], "1000", key=uk())
    res = post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20", "compensation": "100.50"})
    comp = _bill(client, admin, L, "compensation")
    assert comp["status"] == "paid" and money(comp["amount_received"]) == D("100.50")
    assert res["unpaid_total"] > 0 and res["compensation"] == 100.5
    assert "未收的赔偿" not in res["note"] and "继续单独追缴" not in res["note"], res["note"]
    # 退租参数新开的赔偿单不是「退租前手工开的单」
    assert res["manual_offset_bills"] == []


# ======================================================================================
# D-04：多缴来源单的到账月分桶（应收以内按行项目、超出部分记租金桶），冲回后净额 = 真实构成
# ======================================================================================
def test_overpaid_source_bill_buckets_after_checkout_d04(client, admin):
    """9/1 起租、月租 1000、押金 0；基准读数 100（8/31）。9 月单 1000（无电费）收齐 1000；9/20 带终读 160 退租：
      公平值 = 租金 1000×20÷30 = 666.67 + 电费 60×1.50 = 90.00 = 756.67；已收 1000 → 多缴 243.33（不 floor）
      应退 = 0 − 0 − 0 + 243.33 = 243.33（全部是多缴）
      到账月（收款前 → 退租后）：1000 那笔里 应收以内 756.67 按行项目 = 租金 666.67 / 水电 90；超出 243.33 记租金；
        再冲回多缴 243.33（租金桶）→ 净 租金 666.67、水电 90.00、其他 0、合计 756.67
      账期：应收 1000 → 756.67；实收 least(1000, 756.67) = 756.67
    """
    cid, room, lease = _setup(client, admin, "D04", deposit="0")
    L = lease["id"]
    post(client, admin, "/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "100",
                                            "reading_date": "2026-08-31", "billing_month": "2026-08"})
    post(client, admin, "/bills/generate", {"period": P})
    rent = _bill(client, admin, L, "rent", P)
    assert money(rent["amount_due"]) == D("1000")
    s0 = snapshot(client, admin)
    pay(client, admin, rent["id"], "1000", key=uk())
    res = post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20", "electric_reading": "160"})
    s1 = snapshot(client, admin)
    fair = q2(D(1000) * 20 / 30) + D("90.00")
    over = D(1000) - fair
    assert (fair, over) == (D("756.67"), D("243.33"))
    b = _bill(client, admin, L, "rent", P)
    assert (money(b["amount_due"]), money(b["amount_received"]), b["status"]) == (fair, D("1000"), "paid")
    assert _lines(b) == {"rent": D("666.67"), "electric": D("90.00")}
    assert D(str(b["detail"]["overpaid_out"])) == over
    assert money(res["overpaid"]) == over and money(res["refund"]) == over
    ref = _bill(client, admin, L, "deposit_refund")
    assert money(ref["amount_due"]) == over and D(str(ref["detail"]["overpaid"])) == over
    assert income_delta(s0, s1, P, "rent_received") == D("666.67")
    assert income_delta(s0, s1, P, "utility_received") == D("90.00")
    assert income_delta(s0, s1, P, "other_received") == 0
    assert income_delta(s0, s1, P, "received") == fair
    assert income_delta(s0, s1, P, "overpaid_returned") == over
    assert income_delta(s0, s1, P, "due") == fair - D(1000) and income_delta(s0, s1, P, "period_received") == fair
    ta, tb = s0["stats"]["income_trend"], s1["stats"]["income_trend"]
    assert money(tb["utility"][-1]) - money(ta["utility"][-1]) == D("90.00")
    assert money(tb["rent"][-1]) - money(ta["rent"][-1]) == D("666.67")
    assert invariants(client, admin)["ok"]


# ======================================================================================
# D3：退租前手工单从押金扣、计收入；dry_run 预览 = 正式结果、不落库
# ======================================================================================
def _ledger_fingerprint(client, admin, lease_id):
    bills = all_bills(client, admin, lease_id=lease_id)
    return sorted((b["id"], b["bill_no"], b["type"], b["status"], b["amount_due"], b["amount_received"]) for b in bills)


def test_d3_manual_compensation_offset_by_deposit_and_preview(client, admin):
    """押金 1000（已收）；9 月租金已收整月 1000；9/5 手工赔偿 300（应缴日 9/8，未收 → 逾期）；9/20 退租（不带赔偿）。
      手算：折算 666.67、多缴 333.33；欠缴 = 手工赔偿 300；应退 = 1000 − 300 − 0 + 333.33 = 1033.33（其中多缴 333.33）
      manual_offset_bills = offset_bills = [赔偿 300]
      差值（9 月）：到账月 +300（押金抵扣流水，其他桶）− 333.33（冲回多缴，租金桶）= −33.33
                  账期应收 −333.33（租金降到公平值）；账期实收 −333.33 + 300 = −33.33
                  押金：applied +300、在手 −300、待退押金 +700、待退多缴 +333.33；逾期 −1 张 / −300
    """
    cid, room, lease = _setup(client, admin, "D3", deposit="1000")
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    pay(client, admin, _bill(client, admin, L, "deposit")["id"], "1000", key=uk())
    pay(client, admin, _bill(client, admin, L, "rent", P)["id"], "1000", key=uk())
    comp = post(client, admin, "/bills", {"lease_id": L, "type": "compensation", "amount_due": "300",
                                          "due_date": "2026-09-08", "remark": "T3 墙面污损"})
    a = snapshot(client, admin)
    fp = _ledger_fingerprint(client, admin, L)

    body = {"checkout_date": "2026-09-20"}
    pv = post(client, admin, f"/leases/{L}/checkout?dry_run=true", body)
    # 预览不落库：账单、汇总、合同状态都没变
    assert pv["dry_run"] is True
    assert _ledger_fingerprint(client, admin, L) == fp
    after_pv = snapshot(client, admin)
    for part in ("stats", "income", "deposit"):
        if part == "stats":
            assert after_pv["stats"]["kpi"] == a["stats"]["kpi"]
        else:
            assert after_pv[part] == a[part], part
    assert get(client, admin, f"/leases/{L}")["status"] != "terminated"

    res = post(client, admin, f"/leases/{L}/checkout", body)
    assert res["dry_run"] is False
    over = D(1000) - q2(D(1000) * 20 / 30)
    exp_refund = D(1000) - D(300) + over
    assert (money(res["unpaid_total"]), money(res["overpaid"]), money(res["refund"])) == (D("300"), over, exp_refund)
    rows = lambda xs: [(x["bill_id"], x["type"], money(x["amount"])) for x in xs]
    assert rows(res["manual_offset_bills"]) == [(comp["id"], "compensation", D("300.00"))]
    assert rows(res["offset_bills"]) == [(comp["id"], "compensation", D("300.00"))]
    # 预览 = 正式：金额、抵扣清单、新开单号逐项一致
    for k in ("deposit", "electric_deposit", "unpaid_total", "compensation", "overpaid", "refund", "occupied_days",
              "prorated_rent", "offset_bills", "manual_offset_bills", "bills_created", "refund_bill_pending"):
        assert pv[k] == res[k], f"预览与正式不一致：{k} {pv[k]} vs {res[k]}"
    assert "将从押金中扣除" in pv["note"] and "已从押金中扣除" in res["note"], (pv["note"], res["note"])

    b = snapshot(client, admin)
    c = _bill(client, admin, L, "compensation")
    assert (c["id"], c["status"], money(c["amount_received"])) == (comp["id"], "paid", D("300"))
    assert [(p["pay_method"], money(p["amount"])) for p in get(client, admin, f"/bills/{comp['id']}")["payments"]] == [("deposit", D("300"))]
    assert income_delta(a, b, P, "other_received") == D("300")
    assert income_delta(a, b, P, "rent_received") == -over
    assert income_delta(a, b, P, "received") == D("300") - over
    assert income_delta(a, b, P, "due") == -over and income_delta(a, b, P, "period_received") == D("300") - over
    assert dep_delta(a, b, "applied") == D("300") and dep_delta(a, b, "holding") == D("-300")
    assert dep_delta(a, b, "pending_refund") == D("700") and dep_delta(a, b, "pending_overpaid") == over
    assert kpi_delta(a, b, "overdue_count") == -1 and kpi_delta(a, b, "overdue_amount") == D("-300")
    ref = _bill(client, admin, L, "deposit_refund")
    assert money(ref["amount_due"]) == exp_refund and D(str(ref["detail"]["overpaid"])) == over
    assert invariants(client, admin)["ok"]


def test_d3_preview_of_lease_with_manual_utility_bills(client, admin):
    """退租前手工水费 / 电费单（U-01，SC-13 形态）：按普通欠款从押金扣，预览里列为手工单；预览前后账不变。
      押金 1000；9 月租金未收；手工电费 80（已收 30）、手工水费 45；9/20 退租：
      欠缴 = 50 + 45 + 666.67 = 761.67；应退 = 1000 − 761.67 = 238.33；manual = [电费 50, 水费 45]
    """
    cid, room, lease = _setup(client, admin, "D3b", deposit="1000")
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    pay(client, admin, _bill(client, admin, L, "deposit")["id"], "1000", key=uk())
    ele = post(client, admin, "/bills", {"lease_id": L, "type": "electric", "amount_due": "80", "due_date": "2026-09-12"})
    pay(client, admin, ele["id"], "30", key=uk())
    wat = post(client, admin, "/bills", {"lease_id": L, "type": "water", "amount_due": "45", "due_date": "2026-09-15"})
    a = snapshot(client, admin)
    pv = post(client, admin, f"/leases/{L}/checkout?dry_run=true", {"checkout_date": "2026-09-20"})
    assert snapshot(client, admin)["deposit"] == a["deposit"]
    exp_unpaid = D("50") + D("45") + q2(D(1000) * 20 / 30)
    assert money(pv["unpaid_total"]) == exp_unpaid == D("761.67")
    assert money(pv["refund"]) == D("1000") - exp_unpaid
    manual = sorted((x["type"], money(x["amount"])) for x in pv["manual_offset_bills"])
    assert manual == [("electric", D("50.00")), ("water", D("45.00"))]
    res = post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20"})
    assert money(res["refund"]) == money(pv["refund"]) and res["manual_offset_bills"] == pv["manual_offset_bills"]
    b = snapshot(client, admin)
    # 手工电费 / 水费单的押金抵扣计「水电」收入：50 + 45；租金 666.67
    assert income_delta(a, b, P, "utility_received") == D("95.00")
    assert income_delta(a, b, P, "rent_received") == D("666.67")
    assert dep_delta(a, b, "applied") == exp_unpaid
    assert invariants(client, admin)["ok"]


# ======================================================================================
# D4：押金退还单改低 → 退租后追加扣款（计「其他」收入、台账 applied、在手押金同步）；改高后进先出撤销
# ======================================================================================
def _checkout_with_refund(client, admin, tag, deposit="800"):
    """9/1 起租、月租 1000、押金 800 已收、9 月租金已收整月；9/20 退租 → 应退 800 + 333.33 = 1133.33（多缴 333.33）。"""
    cid, room, lease = _setup(client, admin, tag, deposit=deposit)
    L = lease["id"]
    post(client, admin, "/bills/generate", {"period": P})
    pay(client, admin, _bill(client, admin, L, "deposit")["id"], deposit, key=uk())
    pay(client, admin, _bill(client, admin, L, "rent", P)["id"], "1000", key=uk())
    post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-09-20"})
    return cid, L, _bill(client, admin, L, "deposit_refund")


def test_d4_lower_refund_creates_deduction_counted_as_other_income(client, admin, staff):
    """退还单 1133.33 → 833.33（扣 300，押金部分 800 够扣）：
      追加扣款单 = 赔偿类 300，账期 2026-09、应缴日今天 9/29，押金抵扣结清（paid_at 今天）
      差值：其他收入 +300（到账月 9 月）；账期应收 +300、实收 +300；applied +300、在手 −300、待退押金 −300、待退多缴 0
      退还单行项目 = deposit_refund 1133.33 + discount −300；改到低于已退 → 400；改高超过结算应退 → 400；房管员改 → 403
    """
    cid, L, ref = _checkout_with_refund(client, admin, "D4a")
    assert money(ref["amount_due"]) == D("1133.33")
    assert raw(client, staff, "PUT", f"/bills/{ref['id']}", json={"amount_due": "833.33"}).status_code == 403
    a = snapshot(client, admin)
    up = put(client, admin, f"/bills/{ref['id']}", {"amount_due": "833.33"})
    assert money(up["amount_due"]) == D("833.33") and up["status"] == "unpaid"
    assert _lines(up) == {"deposit_refund": D("1133.33"), "discount": D("-300.00")}
    assert D(str(up["detail"]["overpaid"])) == D("333.33"), "押金部分够扣，多缴不动"
    ded = up["deduction_bill"]
    assert ded and money(ded["amount"]) == D("300.00")
    k = get(client, admin, f"/bills/{ded['bill_id']}")
    assert (k["type"], k["period"], k["due_date"], k["status"]) == ("compensation", "2026-09", "2026-09-29", "paid")
    assert int(k["detail"]["refund_bill_id"]) == ref["id"]
    assert [(p["pay_method"], money(p["amount"]), p["paid_at"][:10]) for p in k["payments"]] == [("deposit", D("300"), "2026-09-29")]
    b = snapshot(client, admin)
    assert income_delta(a, b, P, "other_received") == D("300") and income_delta(a, b, P, "rent_received") == 0
    assert income_delta(a, b, P, "received") == D("300")
    assert income_delta(a, b, P, "due") == D("300") and income_delta(a, b, P, "period_received") == D("300")
    assert kpi_delta(a, b, "month_due") == D("300") and kpi_delta(a, b, "month_received") == D("300")
    assert dep_delta(a, b, "applied") == D("300") and dep_delta(a, b, "holding") == D("-300")
    assert dep_delta(a, b, "pending_refund") == D("-300") and dep_delta(a, b, "pending_overpaid") == 0
    assert kpi_delta(a, b, "overdue_count") == 0
    # 部分退款 100 后：改到 99.99（低于已退）被拒；改高超过结算应退 1133.33 被拒
    post(client, admin, f"/bills/{ref['id']}/refund", {"amount": "100", "pay_method": "cash", "idempotency_key": uk()})
    r = raw(client, admin, "PUT", f"/bills/{ref['id']}", json={"amount_due": "99.99"})
    assert r.status_code == 400 and "bill_amount_below_received" in r.text, r.text
    r = raw(client, admin, "PUT", f"/bills/{ref['id']}", json={"amount_due": "1133.34"})
    assert r.status_code == 400 and "refund_raise_exceeds_settlement" in r.text, r.text
    assert invariants(client, admin)["ok"]


def test_d4_raise_back_undoes_deduction_lifo(client, admin):
    """1133.33 → 1033.33（K1 100）→ 933.33（K2 100）→ 改高到 1083.33：后进先出撤 K2（→1033.33）、再撤 K1（→1133.33），
      超出目标 50 → 重开 K3 50。最终相对改额前：追加扣款净额 50（其他收入 +50、applied +50、在手 −50）；
      K1、K2 作废，作废单上的抵扣流水各有一笔等额负数冲回（资金记录只增不删）。
    """
    cid, L, ref = _checkout_with_refund(client, admin, "D4b")
    a = snapshot(client, admin)
    k1 = put(client, admin, f"/bills/{ref['id']}", {"amount_due": "1033.33"})["deduction_bill"]
    k2 = put(client, admin, f"/bills/{ref['id']}", {"amount_due": "933.33"})["deduction_bill"]
    mid = snapshot(client, admin)
    assert dep_delta(a, mid, "applied") == D("200") and income_delta(a, mid, P, "other_received") == D("200")
    up = put(client, admin, f"/bills/{ref['id']}", {"amount_due": "1083.33"})
    assert up["undone_bills"] == [k2["bill_no"], k1["bill_no"]], up["undone_bills"]
    k3 = up["deduction_bill"]
    assert k3 and money(k3["amount"]) == D("50.00")
    assert money(up["amount_due"]) == D("1083.33")
    b = snapshot(client, admin)
    assert dep_delta(a, b, "applied") == D("50") and dep_delta(a, b, "holding") == D("-50")
    assert income_delta(a, b, P, "other_received") == D("50") and income_delta(a, b, P, "received") == D("50")
    assert income_delta(a, b, P, "due") == D("50") and kpi_delta(a, b, "month_received") == D("50")
    assert dep_delta(a, b, "pending_refund") == D("-50") and dep_delta(a, b, "pending_overpaid") == 0
    for kb in (k1, k2):
        d = get(client, admin, f"/bills/{kb['bill_id']}")
        assert d["status"] == "voided"
        amts = sorted(money(p["amount"]) for p in d["payments"])
        assert amts == [-money(kb["amount"]), money(kb["amount"])], d["payments"]
    assert invariants(client, admin)["ok"]


def test_d4_lower_into_overpaid_same_month_total(client, admin):
    """押金部分不够扣时动多缴（同月）：退还单 1133.33（押金 800 + 多缴 333.33）改到 233.33，扣 900 = 押金 800 + 多缴 100。
      到账月 9 月合计 +900（押金 800 与扣下的多缴 100 都计改单当天「其他」；退租账期冲回不变，决定 C）；
      applied 只 +800（多缴不是押金）；待退押金 −800、待退多缴 −100；退还单 detail.overpaid 333.33 → 233.33。
    """
    cid, L, ref = _checkout_with_refund(client, admin, "D4c")
    a = snapshot(client, admin)
    up = put(client, admin, f"/bills/{ref['id']}", {"amount_due": "233.33"})
    assert money(up["deduction_bill"]["amount"]) == D("900")
    assert D(str(up["detail"]["overpaid"])) == D("233.33")
    b = snapshot(client, admin)
    assert income_delta(a, b, P, "received") == D("900")
    assert income_delta(a, b, P, "overpaid_returned") == 0
    assert income_delta(a, b, P, "due") == D("900") and income_delta(a, b, P, "period_received") == D("900")
    assert dep_delta(a, b, "applied") == D("800") and dep_delta(a, b, "holding") == D("-800")
    assert dep_delta(a, b, "pending_refund") == D("-800") and dep_delta(a, b, "pending_overpaid") == D("-100")
    assert invariants(client, admin)["ok"]


def test_d4_lower_into_overpaid_all_counts_as_other_income(client, admin):
    """决定 C（G3，ADR-0005 补充）：退租后追加扣款整笔计改单当天的「其他」收入——押金部分 800 与动到的多缴 100 都是；
    退租账期的多缴冲回不变（不再「少冲回」进租金桶）。上例 900 全在「其他」。"""
    cid, L, ref = _checkout_with_refund(client, admin, "D4d")
    a = snapshot(client, admin)
    put(client, admin, f"/bills/{ref['id']}", {"amount_due": "233.33"})
    b = snapshot(client, admin)
    assert income_delta(a, b, P, "other_received") == D("900")
    assert income_delta(a, b, P, "rent_received") == 0
    assert income_delta(a, b, P, "utility_received") == 0
    assert income_delta(a, b, P, "overpaid_returned") == 0


def _late_checkout_with_overpaid_refund(client, admin, tag):
    """7/1 起租、月租 1000、押金 0；7、8 月租金按时收齐（paid_at 7/3、8/3）；今天 9/29 补办退租，退租日 8/20：
      8 月折算 1000×20÷31 = 645.16，多缴 354.84 → 退还单 354.84（全部是多缴），退租账期 2026-08。"""
    cid, room, lease = _setup(client, admin, tag, deposit="0", start="2026-07-01", end="2027-06-30")
    L = lease["id"]
    for per, paid in (("2026-07", "2026-07-03T10:00:00"), ("2026-08", "2026-08-03T10:00:00")):
        post(client, admin, "/bills/generate", {"period": per})
        pay(client, admin, _bill(client, admin, L, "rent", per)["id"], "1000", paid_at=paid, key=uk())
    post(client, admin, f"/leases/{L}/checkout", {"checkout_date": "2026-08-20"})
    ref = _bill(client, admin, L, "deposit_refund")
    over = D(1000) - q2(D(1000) * 20 / 31)
    assert over == D("354.84") and money(ref["amount_due"]) == over and D(str(ref["detail"]["overpaid"])) == over
    return L, ref


def test_d4_cross_month_total_is_preserved(client, admin):
    """跨月：8 月退租的退还单（多缴 354.84）9/29 改低 100（全动多缴）。不论记在哪个月，全窗口到账月合计 +100、
    账期口径 9 月 +100（追加扣款单账期 2026-09），台账 applied 不变（没动押金），待退多缴 −100。"""
    L, ref = _late_checkout_with_overpaid_refund(client, admin, "D4e")
    a = snapshot(client, admin)
    put(client, admin, f"/bills/{ref['id']}", {"amount_due": "254.84"})
    b = snapshot(client, admin)
    assert money(b["income"]["total"]["received"]) - money(a["income"]["total"]["received"]) == D("100")
    assert income_delta(a, b, P, "due") == D("100") and income_delta(a, b, P, "period_received") == D("100")
    assert dep_delta(a, b, "applied") == 0 and dep_delta(a, b, "pending_overpaid") == D("-100")
    assert invariants(client, admin)["ok"]


def test_d4_cross_month_overpaid_part_lands_on_change_day(client, admin):
    """决定 C（G3）：9/29 改低 8 月退租的退还单 100（全动多缴）：到账月记改单当天 9 月「其他」+100，8 月不动
    （已过去月份的报表不被事后改写）；账期口径记在扣款单的账期 9 月 +100。两个口径同在 9 月。"""
    L, ref = _late_checkout_with_overpaid_refund(client, admin, "D4f")
    a = snapshot(client, admin)
    put(client, admin, f"/bills/{ref['id']}", {"amount_due": "254.84"})
    b = snapshot(client, admin)
    assert income_delta(a, b, "2026-08", "received") == 0
    assert income_delta(a, b, "2026-08", "rent_received") == 0
    assert income_delta(a, b, P, "received") == D("100") and income_delta(a, b, P, "other_received") == D("100")
    assert income_delta(a, b, P, "period_received") == D("100") and income_delta(a, b, "2026-08", "period_received") == 0
