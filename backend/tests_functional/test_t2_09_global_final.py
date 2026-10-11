"""T2-09：收尾——对整个库做一遍「资金守恒」与「口径互相咬合」的全库扫描，外加清单里手工单场景的补充操作。

全库扫描（不信接口汇总，自己从账单/流水重算）：
  1. 每张账单状态与金额对得上：unpaid ⇔ 已收=0；partial ⇔ 0<已收<应收；paid ⇔ 已收≥应收；voided 已收=0；
     应收 = 费用行项目之和；未退租合同已收 ≤ 应收；
  2. 每张账单：已收 == Σ流水(in) − Σ流水(out)；全库 Σin − Σout == Σ非退款单已收 − Σ退款单已退；
  3. 押金台账（/reports/deposit）用账单与流水独立重算：collected / refunded / refunded_overpaid / applied / holding /
     pending_refund / pending_overpaid / unpaid_deposit 逐项一致；
  4. 工作台逾期 KPI == 账龄分桶之和 == 列表 status=overdue 的合计；押金待退两处同值。
2026-10 第二轮：D4 撤销追加扣款会留下**负数**的押金抵扣冲回流水（资金记录只增不删），扫描允许它们只出现在已作废的
扣款单上、且该单流水净额为 0；作废单也取流水核对。BUG-09（导出退款单状态文字）已修，xfail 去掉。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from conftest import TODAY
from t2_util import Api, api, sapi, assert_invariants_green, d2, deposit_line, flows  # noqa: F401


def all_bills(api: Api) -> list[dict]:
    out, page = [], 1
    while True:
        d = api.data(api.get("/bills", page=page, page_size=200))
        out += d["items"]
        if page * 200 >= d["total"]:
            return out
        page += 1


def all_leases(api: Api) -> dict[int, dict]:
    out, page = {}, 1
    while True:
        d = api.data(api.get("/leases", page=page, page_size=200))
        for l in d["items"]:
            out[l["id"]] = l
        if page * 200 >= d["total"]:
            return out
        page += 1


def is_post_checkout_cycle_bill(bill: dict, lease: dict | None) -> bool:
    """独立事实：退租后账期的月租综合单不再追缴。

    手工单（type 不是 rent）即使账期在退租后仍然是可追缴债务；这里不复用生产层
    的 overdue/deposit 过滤函数，只根据接口返回的合同退租日、账单类型和账期判断。
    """
    checkout = lease.get("checkout_date") if lease else None
    return bool(
        lease
        and lease.get("status") == "terminated"
        and bill.get("type") == "rent"
        and bill.get("period")
        and checkout
        and bill["period"] > checkout[:7]
    )


@pytest.fixture(scope="module")
def world(api):
    bills = all_bills(api)
    leases = all_leases(api)
    flows_by_bill = {}
    for b in bills:
        # 作废单也取：D4 撤销的追加扣款单是作废单，名下有一正一负两笔抵扣流水
        if d2(b["amount_received"]) != 0 or b["status"] in ("paid", "partial") or (
                b["status"] == "voided" and b["type"] == "compensation"):
            flows_by_bill[b["id"]] = flows(api, b["id"])
    return {"bills": bills, "leases": leases, "flows": flows_by_bill}


def test_world_is_big_enough(world):
    assert len(world["bills"]) > 800 and len(world["leases"]) > 150


def test_every_bill_status_matches_amounts_and_charge_lines(world):
    bad = []
    for b in world["bills"]:
        due, recv = d2(b["amount_due"]), d2(b["amount_received"])
        lease = world["leases"].get(b["lease_id"])
        terminated = lease is not None and lease["status"] == "terminated"
        st = b["status"]
        if st == "voided":
            if recv != 0:
                bad.append(f"{b['bill_no']} 作废但已收 {recv}")
            continue
        if st == "unpaid" and recv != 0:
            bad.append(f"{b['bill_no']} unpaid 但已收 {recv}")
        if st == "partial" and not (0 < recv < due):
            bad.append(f"{b['bill_no']} partial 但 已收 {recv} 应收 {due}")
        if st == "paid" and recv < due:
            bad.append(f"{b['bill_no']} paid 但 已收 {recv} < 应收 {due}")
        if st in ("unpaid", "partial") and recv >= due and due > 0:
            bad.append(f"{b['bill_no']} {st} 但已收 {recv} ≥ 应收 {due}")
        if recv > due and not terminated:
            bad.append(f"{b['bill_no']} 未退租合同已收 {recv} > 应收 {due}")
        lines = sum((d2(l["amount"]) for l in b["charge_lines"]), D("0"))
        if lines != due:
            bad.append(f"{b['bill_no']} 应收 {due} ≠ 费用行项目之和 {lines}")
        if due < 0 or recv < 0:
            bad.append(f"{b['bill_no']} 负数金额")
    assert not bad, "\n".join(bad[:30])


def test_every_bill_received_equals_its_flows_and_global_cash_conservation(world):
    bad = []
    tot_in = tot_out = bill_in = bill_out = D("0")
    for b in world["bills"]:
        fl = world["flows"].get(b["id"], [])
        i = sum((d2(f["amount"]) for f in fl if f["direction"] == "in"), D("0"))
        o = sum((d2(f["amount"]) for f in fl if f["direction"] == "out"), D("0"))
        tot_in += i
        tot_out += o
        recv = d2(b["amount_received"])
        if b["is_refund"]:
            bill_out += recv
            if i != 0 or o != recv:
                bad.append(f"{b['bill_no']} 退款单 已退 {recv} 流水 in={i} out={o}")
        else:
            bill_in += recv
            if o != 0 or i != recv:
                bad.append(f"{b['bill_no']} 已收 {recv} 流水 in={i} out={o}")
        for f in fl:
            if f["pay_method"] == "deposit" and (f["direction"] != "in" or "抵扣" not in (f["remark"] or "")):
                bad.append(f"{b['bill_no']} 押金抵扣流水异常 {f}")
            if d2(f["amount"]) <= 0 and not (b["status"] == "voided" and f["pay_method"] == "deposit" and "撤销" in (f["remark"] or "")):
                bad.append(f"{b['bill_no']} 流水金额非正 {f['amount']}（只有撤销追加扣款的冲回流水可以为负）")
        if b["status"] == "voided" and fl and sum((d2(f["amount"]) for f in fl), D("0")) != 0:
            bad.append(f"{b['bill_no']} 作废单流水净额不为 0：{[(f['amount'], f['remark']) for f in fl]}")
    assert not bad, "\n".join(bad[:30])
    assert tot_in - tot_out == bill_in - bill_out


def test_deposit_ledger_independently_recomputed(world, api):
    live = [b for b in world["bills"] if b["status"] != "voided"]
    collected = sum((d2(b["amount_received"]) for b in live if b["type"] == "deposit"), D("0"))
    refunded = refunded_over = pending = pending_over = D("0")
    for b in live:
        if not b["is_refund"]:
            continue
        due, recv = d2(b["amount_due"]), d2(b["amount_received"])
        over = d2((b["detail"] or {}).get("overpaid") or 0)
        unpaid = max(due - recv, D("0"))
        if recv > 0 and due > 0:
            over_recv = min(over * recv / due, over, recv)
            refunded += recv - over_recv
            refunded_over += over_recv
        if unpaid > 0 and due > 0:
            over_pend = min(over * unpaid / due, unpaid)
            pending_over += over_pend
            pending += unpaid - over_pend
    applied = D("0")
    for b in world["bills"]:
        if b["status"] == "voided":
            continue  # 撤销的追加扣款：抵扣与冲回一正一负，净额 0（上一个用例已核对）
        for f in world["flows"].get(b["id"], []):
            if f["pay_method"] == "deposit" and "押金抵扣" in (f["remark"] or ""):
                applied += d2(f["amount"])
    unpaid_dep = sum((d2(b["amount_due"]) - d2(b["amount_received"]) for b in live if b["type"] == "deposit" and b["status"] in ("unpaid", "partial")), D("0"))
    s = api.ledger()
    q = lambda x: x.quantize(D("0.01"))
    got = {k: d2(v) for k, v in s.items() if k != "total_count"}
    tol = D("0.01")
    assert got["collected"] == q(collected)
    assert abs(got["refunded"] - q(refunded)) <= tol, (got["refunded"], q(refunded))
    assert abs(got["refunded_overpaid"] - q(refunded_over)) <= tol, (got["refunded_overpaid"], q(refunded_over))
    assert got["applied"] == q(applied)
    assert abs(got["holding"] - q(collected - q(refunded) - applied)) <= tol
    assert abs(got["pending_refund"] - q(pending)) <= tol and abs(got["pending_overpaid"] - q(pending_over)) <= tol
    assert got["unpaid_deposit"] == q(unpaid_dep)
    assert got["holding"] >= 0 and got["pending_refund"] >= 0 and got["pending_overpaid"] >= 0
    k = api.dash()["kpi"]
    assert d2(k["deposit_refund_pending"]) == got["pending_refund"] and d2(k["deposit_overpaid_pending"]) == got["pending_overpaid"]


def test_dashboard_overdue_kpi_equals_aging_and_list(world, api):
    d = api.dash()
    k = d["kpi"]
    r = api.data(api.get("/bills", status="overdue", page_size=200))
    items, page = r["items"], 1
    while len(items) < r["total"]:
        page += 1
        items += api.data(api.get("/bills", status="overdue", page=page, page_size=200))["items"]
    leases = world["leases"]
    expected = [
        b for b in world["bills"]
        if b["status"] in ("unpaid", "partial")
        and not b["is_refund"]
        and date.fromisoformat(b["due_date"]) < TODAY
        and not is_post_checkout_cycle_bill(b, leases.get(b["lease_id"]))
    ]
    assert {b["id"] for b in items} == {b["id"] for b in expected}
    expected_amount = sum((d2(b["amount_due"]) - d2(b["amount_received"]) for b in expected), D("0"))
    assert r["total"] == k["overdue_count"] == len(expected)
    assert sum(b["count"] for b in d["aging"]) == len(expected)
    assert sum(d2(b["amount"]) for b in d["aging"]) == expected_amount == d2(k["overdue_amount"])
    assert sum((d2(b["amount_due"]) - d2(b["amount_received"]) for b in items), D("0")) == expected_amount


def test_lease_level_unpaid_amount_matches_bills(world):
    by_lease: dict[int, D] = {}
    for b in world["bills"]:
        if (
            b["status"] in ("unpaid", "partial")
            and not b["is_refund"]
            and not is_post_checkout_cycle_bill(b, world["leases"].get(b["lease_id"]))
        ):
            by_lease[b["lease_id"]] = by_lease.get(b["lease_id"], D("0")) + d2(b["amount_due"]) - d2(b["amount_received"])
    bad = []
    for lid, l in world["leases"].items():
        want = by_lease.get(lid, D("0"))
        if d2(l["unpaid_amount"]) != want:
            bad.append(f"{l['lease_no']}: 合同未收 {l['unpaid_amount']} ≠ 账单合计 {want}")
    assert not bad, "\n".join(bad[:20])


def test_terminated_leases_have_refund_or_no_deposit_left(world):
    """已退租合同（不含取消）：押金实收 ≥ 其退款单的押金部分；退款单不超过 押金实收 + 多缴（逐合同，独立复算）。"""
    bills_by_lease: dict[int, list] = {}
    for b in world["bills"]:
        bills_by_lease.setdefault(b["lease_id"], []).append(b)
    bad = []
    for lid, bs in bills_by_lease.items():
        refunds = [b for b in bs if b["is_refund"] and b["status"] != "voided"]
        if not refunds:
            continue
        paid_out = sum((d2(b["amount_received"]) for b in refunds), D("0"))
        due_out = sum((d2(b["amount_due"]) for b in refunds), D("0"))
        over = sum((d2((b["detail"] or {}).get("overpaid") or 0) for b in refunds), D("0"))
        dep_in = sum((d2(b["amount_received"]) for b in bs if b["type"] == "deposit"), D("0"))
        if due_out > dep_in + over + D("0.01") + inherited(world, lid):
            bad.append(f"lease {lid}: 退款应退 {due_out} > 本合同押金实收 {dep_in} + 多缴 {over} (+继承)")
        assert paid_out <= due_out
    assert not bad, "\n".join(bad[:20])


def inherited(world, lid) -> D:
    """沿接续链向上找前驱：前驱名下的押金实收（只用来放宽「本合同自己没有押金单」的续约合同）。"""
    leases = world["leases"]
    l = leases[lid]
    total = D("0")
    seen = {lid}
    cur = l
    while True:
        prev = [x for x in leases.values() if x["room_id"] == cur["room_id"] and x["tenant_id"] == cur["tenant_id"]
                and x["end_date"] and date.fromisoformat(x["end_date"]).toordinal() + 1 == date.fromisoformat(cur["start_date"]).toordinal()
                and x["id"] not in seen]
        if not prev:
            return total
        p = max(prev, key=lambda x: x["id"])
        seen.add(p["id"])
        total += sum((d2(b["amount_received"]) for b in world["bills"] if b["lease_id"] == p["id"] and b["type"] == "deposit"), D("0"))
        cur = p


# ====================================================================== 清单里手工单场景的补充（SC-31/33/34/35，本分工专属）
def test_sc31_settle_remaining_999_99_and_replay(api, sc):
    lease = sc.lease("SC-31")
    sep = [b for b in api.bills(lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09"][0]
    if d2(sep["amount_received"]) == D("0.01"):
        r = api.pay_ok(sep["id"], "999.99")
        assert r["bill"]["status"] == "paid" and d2(r["bill"]["amount_received"]) == D("1000.00")
    b = api.bill(sep["id"])
    assert (b["status"], d2(b["amount_received"])) == ("paid", D("1000.00"))
    assert api.pay(sep["id"], "0.01").status_code == 400
    assert sorted(d2(f["amount"]) for f in b["payments"]) == [D("0.01"), D("999.99")]


def test_sc33_void_rules(api, sc):
    lease = sc.lease("SC-33")
    bs = api.bills(lease["id"])
    voided = [b for b in bs if b["status"] == "voided"][0]
    r = api.post(f"/bills/{voided['id']}/void")
    assert r.status_code == 400 and r.json()["error"] == "bill_already_voided"
    paid = [b for b in bs if b["type"] == "other" and b["status"] == "paid"][0]
    r = api.post(f"/bills/{paid['id']}/void")
    assert r.status_code == 400 and r.json()["error"] == "bill_void_has_payments"
    r = api.put(f"/bills/{paid['id']}", {"amount_due": "10.00"})
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable"
    r = api.put(f"/bills/{voided['id']}", {"amount_due": "10.00"})
    assert r.status_code == 400, "已作废账单不能改额"
    assert d2(api.bill(voided["id"])["amount_due"]) == D("200.00")


def test_sc34_paid_manual_bills_are_closed_and_unpaid_one_collectable(api, sc):
    lease = sc.lease("SC-34")
    bs = api.bills(lease["id"])
    comp = [b for b in bs if b["type"] == "compensation"][0]
    assert api.pay(comp["id"], "1.00").status_code == 400
    other = [b for b in bs if b["type"] == "other" and d2(b["amount_due"]) == D("120.00")][0]
    if other["status"] == "unpaid":  # 重跑时这张已被收清过
        r1 = api.pay_ok(other["id"], "20.00")
        assert r1["bill"]["status"] == "partial"
        api.pay_ok(other["id"], "100.00")
    assert api.bill(other["id"])["status"] == "paid"
    # 9 月租金已减到 900 收清：再改额被拒
    rent9 = [b for b in bs if b["type"] == "rent" and b["period"] == "2026-09"][0]
    assert api.put(f"/bills/{rent9['id']}", {"amount_due": "800.00"}).status_code == 400


def test_sc35_repair_bill_with_payment_cannot_be_edited_via_repair_order(api, sc):
    """SC-35：报修转租客收费单 200，已收 100：改工单费用/承担方/取消工单都应被拒，账单金额与已收不变。"""
    lease = sc.lease("SC-35")
    comp = [b for b in api.bills(lease["id"]) if b["type"] == "compensation"][0]
    orders = api.data(api.get("/repairs", keyword="SC-35", page_size=20))["items"]
    orders = [o for o in orders if o["room_no"] == "SC-35"]
    assert len(orders) == 1
    oid = orders[0]["id"]
    if orders[0]["status"] in ("done", "cancelled"):
        # 工单已完成：需要先重新打开才能改
        r = api.put(f"/repairs/{oid}", {"cost": "300.00"})
        assert r.status_code == 400 and r.json()["error"] == "repair_already_closed", r.text
        r = api.put(f"/repairs/{oid}", {"status": "processing"})
        assert r.status_code == 200, r.text
    for body in ({"cost": "300.00"}, {"cost_bearer": "landlord"}, {"status": "cancelled"}):
        r = api.put(f"/repairs/{oid}", body)
        assert r.status_code == 400 and r.json()["error"] == "repair_bill_has_payments", (body, r.text)
    after = api.bill(comp["id"])
    assert (d2(after["amount_due"]), d2(after["amount_received"]), after["status"]) == (D("200.00"), D("100.00"), "partial")
    assert_invariants_green(api, "SC-35 工单改动被拒")


def test_bills_export_matches_list_for_sample_leases(api, sc):
    """导出的 Excel：同一合同的账单，应收/已收/状态文字/应缴日与接口列表一致（含作废、逾期、部分已收、退款单）。"""
    import io
    from openpyxl import load_workbook
    for room in ("SC-36", "SC-58", "SC-48", "SC-33"):
        lease = sc.lease(room)
        r = api.c.get("/api/v1/bills/export", headers=api.h, params={"lease_id": lease["id"]})
        assert r.status_code == 200, r.text[:200]
        ws = load_workbook(io.BytesIO(r.content)).active
        rows = list(ws.iter_rows(values_only=True))
        head, body = rows[0], rows[1:]
        assert head[6:9] == ("应收金额", "已收金额", "状态")
        got = {row[0]: (D(str(row[6])).quantize(D("0.01")), D(str(row[7])).quantize(D("0.01")), row[8], row[9]) for row in body}
        bills = api.bills(lease["id"])
        assert len(got) == len(bills) == int(r.headers["X-Total-Count"])
        for b in bills:
            due, recv, label, due_date = got[b["bill_no"]]
            assert (due, recv) == (d2(b["amount_due"]), d2(b["amount_received"])), b["bill_no"]
            if not b["is_refund"]:
                assert label == b["effective_status_label"], (b["bill_no"], label, b["effective_status_label"])
            assert due_date == b["due_date"]


def test_bills_export_uses_refund_wording_for_refund_bills(api, sc):
    """U-25（上一轮 BUG-09，已修）：导出的退款单状态用「部分已退 / 已退」。"""
    import io
    from openpyxl import load_workbook
    lease = sc.lease("SC-48")  # 退款单：已退 1000 / 应退 1125（部分已退）
    r = api.c.get("/api/v1/bills/export", headers=api.h, params={"lease_id": lease["id"]})
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = {row[0]: row for row in list(ws.iter_rows(values_only=True))[1:]}
    ref = [b for b in api.bills(lease["id"]) if b["is_refund"]][0]
    assert ref["effective_status_label"] == "部分已退"
    assert rows[ref["bill_no"]][8] == ref["effective_status_label"], rows[ref["bill_no"]][8]


def test_final_invariants_green(api):
    assert_invariants_green(api, "T2 全部用例结束")
