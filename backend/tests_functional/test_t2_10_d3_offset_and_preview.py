"""T2-10：D3 退租结算从押金扣全部欠款（含退租前手工单）+ 退租预览 `POST /leases/{id}/checkout?dry_run=true`。

规则出处：CONTEXT.md「押金抵扣」「退租预览」、ADR-0005 补充（D3 / 退租预览）、清单 SC-12 / SC-13。
- 抵扣范围 = 该合同全部仍可追缴的未结清租客应付单：退租账期及之前的租金单 + 退租前手工开的赔偿/其他/手工水电费/燃气/网费/
  报修收费（不论账期）；押金单与退还单除外；
- 抵扣顺序：(账期, 应缴日, 建单先后) 从老到新，结算参数 compensation 开的赔偿单最后；每张先押金、后多缴；
- `offset_bills`：全部被抵扣的单与抵扣额（new = 本次结算新开）；`manual_offset_bills`：其中退租前手工开的（不含本次新开的赔偿单）；
- 预览与正式退租同一套计算，预览不落库：不留账单、流水、读数、水费，不占单号，不写日志；结果另带 dry_run=true，新单 bill_id 为空。
期望值全部手算（注释里写公式），不从接口反推。占用：自建房间 T2P-*。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_checkout import compare_preview, snapshot
from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, d2, flows, new_lease, new_room, one_bill, real_cash,
)

P = "T2P"


def lease_paid_deposit(api, rent="1000", start=date(2026, 9, 1), deposit="1000", e_dep="0", room=None):
    L = new_lease(api, rent=rent, start=start, end=date(2027, 8, 31), deposit=deposit, electric_deposit=e_dep, prefix=P, room=room)
    for b in api.bills(L["id"]):
        if b["type"] == "deposit":
            api.pay_ok(b["id"], str(d2(b["amount_due"])))
    return L


def preview(api, lid, body):
    return api.post(f"/leases/{lid}/checkout", body, dry_run="true")


def op_log_count(api) -> int:
    return api.data(api.get("/logs", module="合同", page_size=1))["total"]


def readings_of(api, room_id):
    return sorted((r["id"], r["billing_month"], r["lease_id"], str(r["reading"]), str(r["previous_reading"]), str(r["amount"]),
                   r["reading_date"]) for r in api.data(api.get("/meter-readings", room_id=room_id, page_size=200))["items"])


def water_of(api, lid):
    return sorted((w["id"], w["billing_month"], w["adults"], w["children"], str(w["amount"]))
                  for w in api.data(api.get("/water-charges", lease_id=lid)))


def repair_charge_bill(api, L, cost="180.00"):
    """报修转租客收费：建工单 → 完成并由租客承担 cost → 自动开一张赔偿类账单（清单 SC-35 的流程）。"""
    r = api.post("/repairs", {"room_id": L["room_id"], "title": "T2P 水龙头漏水", "description": "测试"})
    assert r.status_code == 200, r.text
    oid = r.json()["data"]["id"]
    r = api.put(f"/repairs/{oid}", {"status": "done", "cost": cost, "cost_bearer": "tenant"})
    assert r.status_code == 200, r.text
    found = [b for b in api.bills(L["id"]) if b["type"] == "compensation" and d2(b["amount_due"]) == D(cost)]
    assert len(found) == 1, [(b["type"], b["amount_due"], b["remark"]) for b in api.bills(L["id"])]
    return found[0]


# ====================================================================== D3：全部欠款都从押金扣
def test_all_kinds_of_preexisting_manual_bills_are_deducted_in_period_due_order(api):
    """押金 2000（房屋 1700 + 电费押金 300），8/1 起租，8 月已收，9 月未收；退租前手工单（都未收或部分收）：
      8 月 其他 120（应缴日 8/31）、9 月 赔偿 300（9/5）、9 月 手工电费 80 已收 30（9/12）、9 月 手工水费 45（9/15）、
      9 月 燃气 40（9/3）、9 月 网费 20（9/3，建单晚于燃气）、报修收费 180（赔偿类，账期 9 月，应缴日 = 完成当天 9/29）。
    9/20 退租并赔偿 100：9 月整月单作废，结算单 1000×20÷30 = 666.67（应缴日 9/20）。
    欠缴 = 120 + 300 + 50 + 45 + 40 + 20 + 180 + 666.67 = 1421.67；应退 = 2000 − 1421.67 − 100 = 478.33。
    抵扣顺序（账期, 应缴日, 建单先后）：其他120(8月) → 燃气40(9/3) → 网费20(9/3) → 赔偿300(9/5) → 电费50(9/12) → 水费45(9/15)
      → 结算租金666.67(9/20) → 报修收费180(9/29) → 退租赔偿100（最后）。
    manual_offset_bills = 除结算租金与退租赔偿外的 7 张。"""
    L = lease_paid_deposit(api, start=date(2026, 8, 1), deposit="1700", e_dep="300")
    lid = L["id"]
    api.generate("2026-08")
    api.pay_ok(one_bill(api, lid, "rent", "2026-08")["id"], "1000.00")
    api.generate("2026-09")
    oth = api.manual_bill(lid, "120.00", date(2026, 8, 31), type_="other", period="2026-08")
    comp = api.manual_bill(lid, "300.00", date(2026, 9, 5), type_="compensation", period="2026-09")
    ele = api.manual_bill(lid, "80.00", date(2026, 9, 12), type_="electric", period="2026-09")
    api.pay_ok(ele["id"], "30.00")
    wat = api.manual_bill(lid, "45.00", date(2026, 9, 15), type_="water", period="2026-09")
    gas = api.manual_bill(lid, "40.00", date(2026, 9, 3), type_="gas", period="2026-09")
    net = api.manual_bill(lid, "20.00", date(2026, 9, 3), type_="network", period="2026-09")
    rep = repair_charge_bill(api, L, "180.00")
    assert rep["period"] == "2026-09" and rep["due_date"] == "2026-09-29", (rep["period"], rep["due_date"])
    body = {"checkout_date": "2026-09-20", "compensation": "100"}
    before = snapshot(api, lid)
    logs0 = op_log_count(api)
    pre = api.data(preview(api, lid, body))
    assert snapshot(api, lid) == before and op_log_count(api) == logs0, "预览不得有任何副作用"
    res = api.checkout_ok(lid, date(2026, 9, 20), compensation="100")
    assert not compare_preview(pre, res), compare_preview(pre, res)
    assert (d2(res["deposit"]), d2(res["electric_deposit"]), d2(res["unpaid_total"]), d2(res["compensation"]),
            d2(res["overpaid"]), d2(res["refund"])) == (D("2000.00"), D("300.00"), D("1421.67"), D("100.00"), D("0.00"), D("478.33"))
    sett = one_bill(api, lid, "rent", "2026-09")
    newcomp = [b for b in bills_of(api, lid, "compensation") if b["id"] not in (comp["id"], rep["id"])][0]
    want = [(oth["id"], "120.00", False), (gas["id"], "40.00", False), (net["id"], "20.00", False), (comp["id"], "300.00", False),
            (ele["id"], "50.00", False), (wat["id"], "45.00", False), (sett["id"], "666.67", True), (rep["id"], "180.00", False),
            (newcomp["id"], "100.00", True)]
    assert [(r["bill_id"], str(d2(r["amount"])), r["new"]) for r in res["offset_bills"]] == want, res["offset_bills"]
    manual = [(i, a) for i, a, new in want if not new]
    assert [(r["bill_id"], str(d2(r["amount"]))) for r in res["manual_offset_bills"]] == manual
    assert all(set(r) == {"bill_id", "bill_no", "type", "type_label", "period", "amount"} for r in res["manual_offset_bills"])
    for b in (oth, comp, ele, wat, gas, net, rep):
        after = api.bill(b["id"])
        assert after["status"] == "paid" and d2(after["amount_due"]) == d2(b["amount_due"]), (b["type"], after["status"])
    assert "以下手工账单已从押金中扣除" in res["note"]
    for b in (oth, comp, ele, wat, gas, net, rep):
        assert b["bill_no"] in res["note"], f"提示里应列出 {b['bill_no']}"
    # 押金台账：抵扣全部来自押金（2000 ≥ 1521.67），台账 applied 增量 = 1521.67
    ref = one_bill(api, lid, "deposit_refund")
    assert d2(ref["amount_due"]) == D("478.33") and d2((ref["detail"] or {}).get("overpaid") or 0) == D("0.00")
    assert api.lease(lid)["unpaid_amount"] == 0
    assert_invariants_green(api, "D3 全类型手工单")


def test_offset_bill_rows_and_ledger_delta_when_overpaid_is_used(api):
    """押金 300；8 月租金未收；9 月整月已收 1000；手工其他 50（9/10）；9/20 退租：
    9 月来源单公平值 666.67，多缴 333.33；欠缴 = 8 月 1000 + 其他 50 = 1050；应退 = 300 − 1050 + 333.33 = −416.67。
    抵扣：8 月单 押金 300 + 多缴 333.33（同一张单合并成一行 633.33）；其他 50 一分没抵到（不出现在清单里）。
    台账：applied +300（多缴挪抵 333.33 不是押金，不进 applied）。"""
    L = lease_paid_deposit(api, start=date(2026, 8, 1), deposit="300")
    lid = L["id"]
    api.generate("2026-08")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, lid, "rent", "2026-09")["id"], "1000.00")
    m = api.manual_bill(lid, "50.00", date(2026, 9, 10), type_="other", period="2026-09")
    l0 = api.ledger()
    res = api.checkout_ok(lid, date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"])) == (D("1050.00"), D("333.33"), D("-416.67"))
    aug = one_bill(api, lid, "rent", "2026-08")
    assert [(r["bill_id"], d2(r["amount"])) for r in res["offset_bills"]] == [(aug["id"], D("633.33"))]
    assert res["manual_offset_bills"] == [], "手工单一分没抵到，不列"
    assert api.bill(m["id"])["status"] == "unpaid" and api.bill(m["id"])["effective_status"] == "overdue"
    l1 = api.ledger()
    assert d2(l1["applied"]) - d2(l0["applied"]) == D("300.00")
    # 多缴挪抵不进 applied（不是押金）；流水上能分出来：押金抵扣 300 + 多缴抵扣 333.33
    fl = sorted((d2(f["amount"]), f["pay_method"], "多缴" in (f["remark"] or "")) for f in flows(api, aug["id"]))
    assert fl == [(D("300.00"), "deposit", False), (D("333.33"), "deposit", True)], fl
    assert d2(l1["holding"]) - d2(l0["holding"]) == D("-300.00")
    assert "另付 416.67" in res["note"]
    assert_invariants_green(api, "多缴挪抵 + 未抵到的手工单")


# ====================================================================== 退租预览：无副作用、与正式一致
def test_preview_has_no_side_effects_on_readings_water_numbers_logs_and_room(api):
    """带终读、带水费人数、带赔偿的预览：账单/流水/读数/水费/合同/房态/台账/操作日志全不变；单号不被占用——
    预览之后手工开一张单，拿到的正是预览里第一张新单的单号。随后正式退租结果与预览逐项一致。
    电价 1.50：8/31 读数 1000（空置期基准）；9/20 终读 1100 → 100 度 × 1.5 = 150.00；水费 2 大 = 30.00；
    结算单 = 666.67 + 150 + 30 = 846.67；赔偿 50；押金 1000 → 应退 1000 − 846.67 − 50 = 103.33。"""
    room = new_room(api, rent="1000", prefix=P)
    assert api.post("/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "1000",
                                        "reading_date": "2026-08-31", "billing_month": "2026-08"}).status_code == 200
    L = lease_paid_deposit(api, room=room)
    lid = L["id"]
    api.generate("2026-09")
    body = {"checkout_date": "2026-09-20", "electric_reading": "1100", "water_adults": 2, "compensation": "50"}
    state0 = (snapshot(api, lid), readings_of(api, room["id"]), water_of(api, lid), op_log_count(api),
              api.data(api.get("/rooms", keyword=room["room_no"], page_size=5))["items"][0]["status"])
    pre1 = api.data(preview(api, lid, body))
    pre2 = api.data(preview(api, lid, body))
    state1 = (snapshot(api, lid), readings_of(api, room["id"]), water_of(api, lid), op_log_count(api),
              api.data(api.get("/rooms", keyword=room["room_no"], page_size=5))["items"][0]["status"])
    assert state0 == state1, "预览留下了副作用"
    assert pre1 == pre2, "同一数据上预览两次结果应相同（单号也相同：没被占用）"
    assert pre1["dry_run"] is True and "将从押金中扣除" not in pre1["note"]
    assert (d2(pre1["unpaid_total"]), d2(pre1["compensation"]), d2(pre1["refund"])) == (D("846.67"), D("50.00"), D("103.33"))
    assert all(r["bill_id"] is None for r in pre1["offset_bills"] if r["new"]) and all(r["new"] for r in pre1["offset_bills"])
    # 单号没被占：手工开一张单，拿到预览里的第一个新单号
    probe = api.manual_bill(lid, "1.00", date(2026, 9, 29), type_="other", period="2026-09")
    assert probe["bill_no"] == pre1["bills_created"][0], (probe["bill_no"], pre1["bills_created"])
    assert api.post(f"/bills/{probe['id']}/void").status_code == 200
    res = api.data(api.post(f"/leases/{lid}/checkout", body))
    # 正式退租的单号顺延一个（中间插了 probe），金额与抵扣一致
    for k in ("deposit", "unpaid_total", "compensation", "overpaid", "refund", "occupied_days", "prorated_rent"):
        assert res[k] == pre1[k], k
    assert [(r["type"], r["amount"], r["new"]) for r in res["offset_bills"]] == [(r["type"], r["amount"], r["new"]) for r in pre1["offset_bills"]]
    assert op_log_count(api) == state0[3] + 1, "正式退租写一条日志，预览不写"
    sep = [r for r in api.data(api.get("/meter-readings", room_id=room["id"], page_size=50))["items"] if r["billing_month"] == "2026-09"]
    assert [(d2(r["reading"]), r["lease_id"]) for r in sep] == [(D("1100.00"), lid)]
    assert [(w["billing_month"], w["adults"], d2(w["amount"])) for w in api.data(api.get("/water-charges", lease_id=lid))] == [
        ("2026-09", 2, D("30.00"))]
    assert_invariants_green(api, "预览后正式退租")


def test_preview_equals_formal_for_backdated_checkout_with_cleanup(api):
    """D6 + 预览：8/1 起租，8、9 月水费已录（各 1 大 15）、9/28 抄表；退租日 8/20 的预览不得删水费、不得解除读数归属；
    正式退租后才删 9 月水费、9/28 读数 lease_id 置空。预览与正式的 note 都提示「补办退租」。"""
    room = new_room(api, rent="1000", prefix=P)
    assert api.post("/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "100",
                                        "reading_date": "2026-07-31", "billing_month": "2026-07"}).status_code == 200
    L = lease_paid_deposit(api, start=date(2026, 8, 1), room=room)
    lid = L["id"]
    for p in ("2026-08", "2026-09"):
        assert api.post("/water-charges/batch", {"period": p, "items": [{"lease_id": lid, "adults": 1}]}).status_code == 200
    api.generate("2026-08")
    api.generate("2026-09")
    assert api.post("/meter-readings", {"room_id": room["id"], "meter_type": "electric", "reading": "200",
                                        "reading_date": "2026-09-28", "billing_month": "2026-09"}).status_code == 200
    body = {"checkout_date": "2026-08-20"}
    r0, w0, s0 = readings_of(api, room["id"]), water_of(api, lid), snapshot(api, lid)
    pre = api.data(preview(api, lid, body))
    assert (readings_of(api, room["id"]), water_of(api, lid), snapshot(api, lid)) == (r0, w0, s0)
    assert "补办退租" in pre["note"], pre["note"]
    res = api.data(api.post(f"/leases/{lid}/checkout", body))
    assert not compare_preview(pre, res), compare_preview(pre, res)
    assert [w["billing_month"] for w in api.data(api.get("/water-charges", lease_id=lid))] == ["2026-08"]
    assert_invariants_green(api, "补办退租预览")


def test_preview_validation_errors_match_formal_and_state_machine(api, sapi):
    """预览与正式同一套校验：退租日早于起租日 / 晚于今天 → 400 checkout_date_invalid；终读低于上次 → 400；
    待生效合同 → 400；已退租合同 → 400 lease_not_checkoutable；不存在 → 404。房管员可以预览（也可以办退租）。"""
    L = lease_paid_deposit(api, start=date(2026, 9, 10))
    for body, err in (({"checkout_date": "2026-09-09"}, "checkout_date_invalid"), ({"checkout_date": "2026-09-30"}, "checkout_date_invalid")):
        r = preview(api, L["id"], body)
        assert r.status_code == 400 and r.json()["error"] == err, r.text
    r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-20", "compensation": "-1"}, dry_run="true")
    assert r.status_code == 422
    r = sapi.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-20"}, dry_run="true")
    assert r.status_code == 200 and r.json()["data"]["dry_run"] is True, r.text
    assert api.lease(L["id"])["status"] in ("active", "expiring")
    api.checkout_ok(L["id"], date(2026, 9, 20))
    r = preview(api, L["id"], {"checkout_date": "2026-09-20"})
    assert r.status_code == 400 and r.json()["error"] == "lease_not_checkoutable", r.text
    pend = lease_paid_deposit(api, start=date(2026, 10, 10))
    r = preview(api, pend["id"], {})
    assert r.status_code == 400 and r.json()["error"] == "checkout_date_invalid", r.text
    assert preview(api, 99999999, {}).status_code == 404


def test_preview_then_data_changes_then_formal_reflects_new_data(api):
    """预览只是快照：预览后又收了一笔 9 月租金 400，正式退租按新数据算（不是沿用预览结果）。
    预览：9 月未收 → 结算 666.67 押金抵扣，应退 333.33。收 400 后（原单部分收款，不作废、行项目改写成 666.67）：
    欠缴 266.67，应退 1000 − 266.67 = 733.33。"""
    L = lease_paid_deposit(api)
    api.generate("2026-09")
    pre = api.data(preview(api, L["id"], {"checkout_date": "2026-09-20"}))
    assert d2(pre["refund"]) == D("333.33")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "400.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("266.67"), D("733.33"))
    sep = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(sep["amount_due"]), d2(sep["amount_received"]), sep["status"]) == (D("666.67"), D("666.67"), "paid")
    fl = flows(api, sep["id"])
    assert sorted((f["pay_method"], d2(f["amount"])) for f in fl) == [("cash", D("400.00")), ("deposit", D("266.67"))]


def test_preview_with_renewed_successor_keeps_room_status(api):
    """有待生效的续约 B 时预览 A 的退租：房态不变（预览回滚 sync_rooms），正式退租后房间转「已预订」。"""
    A = lease_paid_deposit(api, start=date(2026, 3, 1))
    r = api.post(f"/leases/{A['id']}/renew", {"end_date": "2028-08-31"})
    assert r.status_code == 200, r.text
    api.generate("2026-09")
    room_no = A["_room"]["room_no"]

    def status():
        return [x["status"] for x in api.data(api.get("/rooms", keyword=room_no, page_size=5))["items"] if x["room_no"] == room_no]

    s0 = status()
    assert s0 == ["rented"]
    api.data(preview(api, A["id"], {"checkout_date": "2026-09-15"}))
    assert status() == s0
    api.checkout_ok(A["id"], date(2026, 9, 15))
    assert status() == ["booked"]
    assert_invariants_green(api, "预览（有续约）")


def test_preview_does_not_consume_voucher_numbers(api):
    """预览里的押金抵扣流水同样回滚：预览前后各收一笔，两张收款凭证号相邻（中间没被预览的抵扣流水占号）。
    预览本身：9 月未收 → 结算单 666.67（9/20）+ 手工其他 100 已收 1 → 余 99（9/29）都由押金抵扣。"""
    L = lease_paid_deposit(api)
    api.generate("2026-09")
    probe = api.manual_bill(L["id"], "100.00", date(2026, 9, 29), type_="other", period="2026-09")
    v1 = api.pay_ok(probe["id"], "1.00")["payment"]["voucher_no"]
    pre = api.data(preview(api, L["id"], {"checkout_date": "2026-09-20"}))
    assert [(r["type"], d2(r["amount"]), r["new"]) for r in pre["offset_bills"]] == [
        ("rent", D("666.67"), True), ("other", D("99.00"), False)]
    v2 = api.pay_ok(probe["id"], "1.00")["payment"]["voucher_no"]
    assert v1[:10] == v2[:10] and int(v2[10:]) == int(v1[10:]) + 1, (v1, v2)
