"""T2-12：D6 补办退租清理——退租日早于该合同已录的后续账期水费/读数时：
退租账期**之后**的水费记录删除、读数解除归属（lease_id 置空，读数链保留），承载账单随「作废未来账期」一起作废；
未来账期已收款的承载单不作废，只在提示里列「预收款项」交人工处理；自检保持全绿。

规则出处：CONTEXT.md「补办退租清理」「退租结算」、清单 SC-39。期望值手算（注释里写公式）。占用：自建房间 T2B-*。
电价 1.50（T2 测试院），水费 1 大人 15 元/月（系统默认单价）。
"""
from datetime import date
from decimal import Decimal as D

from t2_util import api, assert_invariants_green, bills_of, d2, new_lease, new_room, one_bill  # noqa: F401

P = "T2B"


def reading(api, room_id, value, day: date, month: str):
    r = api.post("/meter-readings", {"room_id": room_id, "meter_type": "electric", "reading": str(value),
                                     "reading_date": str(day), "billing_month": month})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def build(api):
    """5/31 基准 100；6/1 起租（月租 1000，押金 1000 已收）；6~9 月水费各 1 大人（15）；
    读数 6/30=160、7/31=220、8/31=300、9/28=330；出 6~9 月账：
      6 月 1000+15+(160−100)×1.5=90 → 1105（已收）；7 月 1000+15+90 = 1105；8 月 1000+15+(300−220)×1.5=120 → 1135；
      9 月 1000+15+(330−300)×1.5=45 → 1060。"""
    room = new_room(api, rent="1000", prefix=P)
    reading(api, room["id"], 100, date(2026, 5, 31), "2026-05")
    L = new_lease(api, rent="1000", start=date(2026, 6, 1), end=date(2027, 5, 31), deposit="1000", electric_deposit="0", room=room, prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    for p in ("2026-06", "2026-07", "2026-08", "2026-09"):
        r = api.post("/water-charges/batch", {"period": p, "items": [{"lease_id": L["id"], "adults": 1}]})
        assert r.status_code == 200 and not r.json()["data"]["errors"], r.text
    reading(api, room["id"], 160, date(2026, 6, 30), "2026-06")
    reading(api, room["id"], 220, date(2026, 7, 31), "2026-07")
    reading(api, room["id"], 300, date(2026, 8, 31), "2026-08")
    reading(api, room["id"], 330, date(2026, 9, 28), "2026-09")
    for p in ("2026-06", "2026-07", "2026-08", "2026-09"):
        api.generate(p)
    amounts = {p: d2(one_bill(api, L["id"], "rent", p)["amount_due"]) for p in ("2026-06", "2026-07", "2026-08", "2026-09")}
    assert amounts == {"2026-06": D("1105.00"), "2026-07": D("1105.00"), "2026-08": D("1135.00"), "2026-09": D("1060.00")}, amounts
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-06")["id"], "1105.00")
    return L, room


def readings_by_month(api, room_id):
    return {r["billing_month"]: r for r in api.data(api.get("/meter-readings", room_id=room_id, page_size=50))["items"]}


def test_backdated_checkout_purges_later_water_detaches_readings_and_voids_carriers(api):
    """9/29 补办退租、退租日 7/20、终读 200：
    - 7 月（退租账期）：原单 1105 未收 → 作废；结算单 = 租金 1000×20÷31 = 645.16 + 水费 15 + 电费 (200−160)×1.5 = 60.00 = 720.16（应缴日 7/20），
      押金抵扣；终读另记一条 200 @ 7/20（本合同），7/31 那条 220（本合同本月、日期在退租日之后）原样保留、改记空置期，
      上次读数接到终读 200 → 用量 20、金额 30.00（BUG-NEW-01 修复后不再覆盖它）；
    - 8、9 月：水费记录删除；8/31、9/28 读数 lease_id 置空（读数链保留）；8/31 那条的上次读数仍是 7/31 的 220 → 用量 80、金额 120.00（不进任何账单）；
      8、9 月承载单（未收）作废；
    - 应退 = 1000 − 720.16 = 279.84；note 提示补办退租清理；自检全绿。"""
    L, room = build(api)
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-07-20", "electric_reading": "200"}))
    assert (d2(res["prorated_rent"]), d2(res["unpaid_total"]), d2(res["refund"]), res["occupied_days"]) == (
        D("645.16"), D("720.16"), D("279.84"), 20), res
    assert "补办退租" in res["note"] and "2026-08、2026-09" in res["note"], res["note"]
    jul = one_bill(api, L["id"], "rent", "2026-07")
    assert (d2(jul["amount_due"]), jul["status"], jul["due_date"]) == (D("720.16"), "paid", "2026-07-20")
    assert {l["code"]: d2(l["amount"]) for l in jul["charge_lines"]} == {"rent": D("645.16"), "water": D("15.00"), "electric": D("60.00")}
    for p in ("2026-08", "2026-09"):
        assert bills_of(api, L["id"], "rent", p) == [], f"{p} 承载单应作废"
        assert [b["status"] for b in bills_of(api, L["id"], "rent", p, include_voided=True)] == ["voided"]
    water = sorted(w["billing_month"] for w in api.data(api.get("/water-charges", lease_id=L["id"])))
    assert water == ["2026-06", "2026-07"], water
    jul_rows = sorted(
        (r["reading_date"], d2(r["reading"]), r["lease_id"], d2(r["previous_reading"]), d2(r["amount"]))
        for r in api.data(api.get("/meter-readings", room_id=room["id"], page_size=50))["items"] if r["billing_month"] == "2026-07"
    )
    assert jul_rows == [("2026-07-20", D("200.00"), L["id"], D("160.00"), D("60.00")),
                        ("2026-07-31", D("220.00"), None, D("200.00"), D("30.00"))], jul_rows
    rd = readings_by_month(api, room["id"])
    assert (rd["2026-08"]["lease_id"], d2(rd["2026-08"]["previous_reading"]), d2(rd["2026-08"]["usage_amount"]), d2(rd["2026-08"]["amount"])) == (
        None, D("220.00"), D("80.00"), D("120.00"))
    assert (rd["2026-09"]["lease_id"], d2(rd["2026-09"]["previous_reading"]), d2(rd["2026-09"]["amount"])) == (None, D("300.00"), D("45.00"))
    assert d2(one_bill(api, L["id"], "deposit_refund")["amount_due"]) == D("279.84")
    assert api.lease(L["id"])["unpaid_amount"] == 0
    assert_invariants_green(api, "补办退租清理")
    # 清理后的读数不再属于本合同：再出 8/9 月账不会给已退租合同补单
    api.generate("2026-08")
    api.generate("2026-09")
    assert bills_of(api, L["id"], "rent", "2026-08") == [] and bills_of(api, L["id"], "rent", "2026-09") == []
    assert_invariants_green(api, "补办退租后再出账")


def test_backdated_checkout_without_final_reading_keeps_checkout_month_reading(api):
    """同样的数据，退租日 7/20 但不带终读：7 月读数（7/31=220，本合同本月）保留并按已录金额回退计入：
    结算 = 645.16 + 15 + 90.00 = 750.16；8、9 月照样清理（水费删、读数解除归属、承载单作废）；8/31 读数的上次读数仍是 220（链不变）。"""
    L, room = build(api)
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-07-20"}))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("750.16"), D("249.84")), res
    rd = readings_by_month(api, room["id"])
    assert (rd["2026-07"]["lease_id"], d2(rd["2026-07"]["reading"])) == (L["id"], D("220.00"))
    assert (rd["2026-08"]["lease_id"], d2(rd["2026-08"]["previous_reading"])) == (None, D("220.00"))
    assert sorted(w["billing_month"] for w in api.data(api.get("/water-charges", lease_id=L["id"]))) == ["2026-06", "2026-07"]
    assert_invariants_green(api, "补办退租（不带终读）")


def test_backdated_checkout_keeps_partly_paid_future_carrier_and_reports_prepaid(api):
    """9 月承载单 1060 已收 300（预收）后再补办 7/20 退租：9 月单不作废（已收的钱不能凭空消失），应收调到已收 300、
    单子结清，不再追缴（周期单在退租账期之后），
    提示「未来账期还有预收款项 300.00，不自动退还，请人工处理」；8 月单（未收）照常作废；8、9 月水费记录照样删除；自检全绿。
    结算与上一个用例相同：720.16，应退 279.84（预收的 300 不并入退款）。"""
    L, room = build(api)
    sep = one_bill(api, L["id"], "rent", "2026-09")
    api.pay_ok(sep["id"], "300.00")
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-07-20", "electric_reading": "200"}))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("720.16"), D("279.84")), res
    assert "未来账期还有预收款项 300.00" in res["note"], res["note"]
    after = api.bill(sep["id"])
    assert (after["status"], d2(after["amount_due"]), d2(after["amount_received"])) == ("paid", D("300.00"), D("300.00"))
    assert after["effective_status"] == "paid", "退租账期之后的周期单不再追缴，不进逾期"
    assert [b["status"] for b in bills_of(api, L["id"], "rent", "2026-08", include_voided=True)] == ["voided"]
    assert sorted(w["billing_month"] for w in api.data(api.get("/water-charges", lease_id=L["id"]))) == ["2026-06", "2026-07"]
    over = api.data(api.get("/bills", status="overdue", lease_id=L["id"], page_size=20))["items"]
    assert over == []
    assert_invariants_green(api, "补办退租（未来账期预收）")


def test_normal_checkout_has_no_cleanup_note(api):
    """退租日之后没有已录水费/读数：note 不出现「补办退租」。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    r = api.post("/water-charges/batch", {"period": "2026-09", "items": [{"lease_id": L["id"], "adults": 1}]})
    assert r.status_code == 200
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    # 9 月未收：结算 666.67 + 水费 15 = 681.67；应退 318.33；本月水费保留
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("681.67"), D("318.33"))
    assert "补办退租" not in res["note"]
    assert [w["billing_month"] for w in api.data(api.get("/water-charges", lease_id=L["id"]))] == ["2026-09"]
    assert_invariants_green(api, "普通退租")
