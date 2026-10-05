"""T3-03 导出 Excel（账单导出、收入导出）与电子收据。

占用：读 SC 数据（不改）；写数据只在 T3 自建的院落/房间（T3-xx）里新建账单、收款、作废、生成收据。
"""
import io
import re
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from conftest import API, invariants, money
from t3_common import D, uk, all_bills, get, new_courtyard, new_lease, new_room, pay, post, raw


def _xlsx(client, headers, path, **params):
    r = client.get(f"{API}{path}", headers=headers, params=params)
    assert r.status_code == 200, r.text[:300]
    wb = load_workbook(io.BytesIO(r.content))        # 不用 data_only：公式单元格会保留 data_type == 'f'
    return r, wb.active


def _esc(v):
    """导出时危险开头的自由文本会加前缀单引号（OWASP 约定），其余原样。"""
    v = "" if v is None else str(v)
    return "'" + v if v.startswith(("=", "+", "-", "@", "\t", "\r")) else v


def _rows(ws):
    return [[c.value for c in row] for row in ws.iter_rows()]


# ======================================================================================
# 账单导出
# ======================================================================================
BILL_HEADER = ["账单编号", "院落", "房间", "租客", "类型", "账期", "应收金额", "已收金额", "状态", "应缴日", "收款时间", "备注"]


@pytest.mark.parametrize("flt", [{}, {"period": "2026-09"}, {"status": "overdue"}, {"courtyard_id": 2},
                                 {"type": "rent", "period": "2026-08"}, {"keyword": "SC-4"}, {"status": "voided"},
                                 {"status": "refund"}], ids=lambda f: "-".join(f"{k}={v}" for k, v in f.items()) or "all")
def test_bill_export_rows_match_list(client, admin, flt):
    r, ws = _xlsx(client, admin, "/bills/export", **flt)
    rows = _rows(ws)
    assert rows[0] == BILL_HEADER
    items = all_bills(client, admin, page_size=200, **flt)
    assert len(rows) - 1 == len(items) == int(r.headers["X-Total-Count"]) == int(r.headers["X-Exported-Count"])
    by_no = {b["bill_no"]: b for b in items}
    for row in rows[1:]:
        b = by_no[row[0]]
        assert D(str(row[6])) == D(str(b["amount_due"])), row[0]
        assert D(str(row[7])) == D(str(b["amount_received"])), row[0]
        assert row[5] == (b["period"] or "")
        assert row[9] == b["due_date"]
        assert row[8] == b["effective_status_label"], f"{row[0]} 状态 {row[8]} vs 列表 {b['effective_status_label']}"
        assert row[4] == b["type_label"]
        assert row[2] == _esc(b["room_no"]) and row[1] == _esc(b["courtyard_name"])
        assert row[3] == _esc(b["tenant_name"]) and row[11] == _esc(b["remark"])
        # 金额单元格必须是数字，不是文本
    for row in ws.iter_rows(min_row=2):
        assert row[6].data_type == "n" and row[7].data_type == "n"


def test_bill_export_refund_status_wording(client, admin):
    """U-25：押金退还单的状态是「待退 / 部分已退 / 已退」，导出与列表同一文案（上一轮 BUG-T3-03 已修）。
    清单里的退还单：已退 23 张、部分已退 2 张（SC-15 / SC-48）、待退 1 张（SC-61 第二张）。"""
    r, ws = _xlsx(client, admin, "/bills/export", status="refund")
    rows = _rows(ws)[1:]
    items = {b["bill_no"]: b for b in all_bills(client, admin, page_size=200, status="refund")}
    assert len(rows) == len(items) == 26
    for row in rows:
        assert row[8] == items[row[0]]["effective_status_label"], f"{row[0]} 导出={row[8]} 列表={items[row[0]]['effective_status_label']}"
        assert row[8] in ("待退", "部分已退", "已退"), f"{row[0]} 退还单状态用了收款文案 {row[8]}"
    from collections import Counter
    assert Counter(x[8] for x in rows) == Counter({"已退": 23, "部分已退": 2, "待退": 1})


def test_bill_export_is_ordered_like_list(client, admin):
    r, ws = _xlsx(client, admin, "/bills/export", period="2026-09")
    rows = _rows(ws)[1:]
    items = all_bills(client, admin, page_size=200, period="2026-09")
    assert [x[0] for x in rows] == [b["bill_no"] for b in items]


def test_bill_export_sum_equals_summary(client, admin):
    """导出文件里「应收/已收」列的合计（不含作废）= 列表 summary 的 total_due/total_received。"""
    for flt in ({}, {"period": "2026-09"}, {"courtyard_id": 1, "type": "rent"}):
        r, ws = _xlsx(client, admin, "/bills/export", **flt)
        rows = _rows(ws)[1:]
        live = [x for x in rows if x[8] != "已作废"]
        s = get(client, admin, "/bills", page_size=1, **flt)["summary"]
        assert sum((D(str(x[6])) for x in live), D(0)).quantize(D("0.01")) == D(str(s["total_due"])).quantize(D("0.01"))
        assert sum((D(str(x[7])) for x in live), D(0)).quantize(D("0.01")) == D(str(s["total_received"])).quantize(D("0.01"))


def test_bill_export_requires_login(client):
    assert client.get(f"{API}/bills/export").status_code == 401
    assert client.get(f"{API}/reports/income/export").status_code == 401


def test_bill_export_empty_result_has_header_only(client, admin):
    r, ws = _xlsx(client, admin, "/bills/export", keyword="不存在的关键字qq")
    assert _rows(ws) == [BILL_HEADER]
    assert r.headers["X-Total-Count"] == "0"


def test_bill_export_staff_can_export(client, staff):
    r = client.get(f"{API}/bills/export", headers=staff, params={"period": "2026-09"})
    assert r.status_code == 200


INJECT = ["=1+1", "+SUM(1,2)", "-2+3", "@SUM(1)", "=cmd|' /C calc'!A0", "\t=1+1"]


def test_bill_export_free_text_formula_injection_safe(client, admin):
    """院落名 / 房间号 / 租客名 / 备注 以 = + - @ 开头：导出后单元格不能是公式（打开文件即执行）。"""
    cid = post(client, admin, "/courtyards", {"name": "=HYPERLINK(\"http://evil\",\"x\")", "address": "T3 注入测试"})["id"]
    room = post(client, admin, "/rooms", {"courtyard_id": cid, "room_no": "@SUM(1)", "rent_price": "100"})
    lease = new_lease(client, admin, room["id"], "2026-09-01", "2027-08-31", rent="100", tenant_name="=1+1")
    bill = post(client, admin, "/bills", {"lease_id": lease["id"], "type": "other", "amount_due": "10",
                                          "due_date": "2026-09-30", "remark": "+cmd|' /C calc'!A0"})
    r, ws = _xlsx(client, admin, "/bills/export", courtyard_id=cid)
    assert ws.max_row >= 2
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            assert cell.data_type != "f", f"{cell.coordinate} 被写成了公式: {cell.value!r}"
            if isinstance(cell.value, str):
                assert not cell.value.startswith(("=", "+", "-", "@", "\t", "\r")), f"{cell.coordinate}: {cell.value!r}"
    # 文本内容仍然可读（只多了前缀引号）
    flat = [str(c.value) for row in ws.iter_rows(min_row=2) for c in row]
    assert any("SUM(1)" in x for x in flat) and any("HYPERLINK" in x for x in flat)
    assert invariants(client, admin)["ok"]


# ======================================================================================
# 收入报表导出
# ======================================================================================
INCOME_HEADER = ["月份", "应收", "应收账期实收", "实收(到账月)", "租金实收", "水电实收", "其他实收", "维修成本", "净收入"]


def test_income_export_matches_report_and_doc(client, admin):
    r, ws = _xlsx(client, admin, "/reports/income/export", months=12)
    rows = _rows(ws)
    assert rows[0] == INCOME_HEADER
    rep = get(client, admin, "/reports/income", months=12)
    body, total = rows[1:-1], rows[-1]
    assert [x[0] for x in body] == [r_["month"] for r_ in rep["rows"]]
    for x, r_ in zip(body, rep["rows"]):
        assert [D(str(v)) for v in x[1:]] == [D(str(r_[k])) for k in
               ("due", "period_received", "received", "rent_received", "utility_received", "other_received", "cost", "net")]
        # 每行：租金+水电+其他 == 实收(到账月)
        assert D(str(x[4])) + D(str(x[5])) + D(str(x[6])) == D(str(x[3])), x[0]
        assert D(str(x[3])) - D(str(x[7])) == D(str(x[8]))
    assert total[0] == "合计"
    for col in range(1, 9):
        assert sum((D(str(x[col])) for x in body), D(0)).quantize(D("0.01")) == D(str(total[col])).quantize(D("0.01")), (col, INCOME_HEADER[col])
    # 与文档 §0.3 合计的绝对值核对在 test_t3_01_absolute（本文件会新建自己的账单，绝对值不再成立）


@pytest.mark.parametrize("n", [1, 6, 36])
def test_income_export_month_windows(client, admin, n):
    r, ws = _xlsx(client, admin, "/reports/income/export", months=n)
    rows = _rows(ws)
    assert len(rows) == n + 2
    rep = get(client, admin, "/reports/income", months=n)
    assert D(str(rows[-1][1])) == D(str(rep["total"]["due"]))


# ======================================================================================
# 电子收据
# ======================================================================================
@pytest.fixture(scope="module")
def own(client, admin):
    """T3 自建房间：2026-09-01 起租，月租 1000，押金 500，电费押金 0。"""
    cid = new_courtyard(client, admin)
    room = new_room(client, admin, cid)
    lease = new_lease(client, admin, room["id"], "2026-09-01", "2027-08-31", rent="1000", deposit="500",
                      tenant_name="T3收据租客")
    bills = all_bills(client, admin, lease_id=lease["id"])
    dep = next(b for b in bills if b["type"] == "deposit")
    return {"cid": cid, "room": room, "lease": lease, "dep": dep}


def _make_manual(client, admin, own, amount="200", remark=None):
    return post(client, admin, "/bills", {"lease_id": own["lease"]["id"], "type": "other", "amount_due": amount,
                                          "due_date": "2026-09-30", "remark": remark or "T3 收据测试"})


def _receipt(client, admin, bill_id, payment_id=None):
    body = {"payment_id": payment_id} if payment_id else {}
    return post(client, admin, f"/bills/{bill_id}/receipt", body)["code"]


def _public(client, code, expect=200):
    r = client.get(f"{API}/public/receipts/{code}")           # 不带 token
    assert r.status_code == expect, r.text[:300]
    return r.json().get("data")


def test_receipt_amounts_match_bill_and_payments(client, admin, own):
    b = _make_manual(client, admin, own, "300")
    pay(client, admin, b["id"], "100", key=uk())
    pay(client, admin, b["id"], "50.50", key=uk())
    code = _receipt(client, admin, b["id"])
    assert re.fullmatch(r"[0-9a-f]{16}", code)
    assert _receipt(client, admin, b["id"]) == code, "重复请求应返回同一短码"
    d = _public(client, code)
    assert D(str(d["bill"]["amount_due"])) == D("300")
    assert D(str(d["bill"]["amount_received"])) == D("150.50")
    assert D(str(d["bill"]["remaining"])) == D("149.50")
    assert d["bill"]["status_code"] == "partial"
    assert sorted(D(str(p["amount"])) for p in d["payments"]) == [D("50.50"), D("100")]
    assert sum((D(str(p["amount"])) for p in d["payments"]), D(0)) == D(str(d["bill"]["amount_received"]))
    assert sum((D(str(l["amount"])) for l in d["bill"]["charge_lines"]), D(0)) == D("300")
    assert d["is_payment_receipt"] is False


def test_receipt_for_single_payment_only_shows_that_payment(client, admin, own):
    b = _make_manual(client, admin, own, "100")
    p1 = pay(client, admin, b["id"], "30", key=uk())["payment"]
    pay(client, admin, b["id"], "20", key=uk())
    code = _receipt(client, admin, b["id"], p1["id"])
    d = _public(client, code)
    assert d["is_payment_receipt"] is True
    assert [D(str(p["amount"])) for p in d["payments"]] == [D("30")]
    assert d["payments"][0]["voucher_no"] == p1["voucher_no"]
    # 整单收据是另一个码
    assert _receipt(client, admin, b["id"]) != code


def test_receipt_payment_of_other_bill_rejected(client, admin, own):
    b1, b2 = _make_manual(client, admin, own, "10"), _make_manual(client, admin, own, "10")
    p = pay(client, admin, b1["id"], "5", key=uk())["payment"]
    r = raw(client, admin, "POST", f"/bills/{b2['id']}/receipt", json={"payment_id": p["id"]})
    assert r.status_code == 404


def test_receipt_voided_bill_cannot_create_and_old_code_invalid(client, admin, own):
    b = _make_manual(client, admin, own, "88")
    code = _receipt(client, admin, b["id"])
    assert _public(client, code)["bill"]["amount_due"] == 88.0
    post(client, admin, f"/bills/{b['id']}/void")
    _public(client, code, expect=404)                                 # 作废后失效
    r = raw(client, admin, "POST", f"/bills/{b['id']}/receipt", json={})
    assert r.status_code == 400


@pytest.mark.parametrize("code", ["0" * 16, "abc", "' OR 1=1 --", "../../etc/passwd", "%", "A" * 300])
def test_receipt_unknown_code_is_404_not_500(client, code):
    r = client.get(f"{API}/public/receipts/{code}")
    assert r.status_code == 404, (code, r.status_code)


def test_receipt_public_page_does_not_leak_privacy(client, admin, own):
    """公开页不含电话、证件号、租客内部 id、合同号、操作员等。"""
    b = _make_manual(client, admin, own, "60")
    pay(client, admin, b["id"], "60", key=uk())
    d = _public(client, _receipt(client, admin, b["id"]))
    text = str(d)
    assert "13800000000" not in text, "租客电话泄露"
    for bad in ("phone", "id_card", "tenant_id", "lease_no", "operator", "idempotency", "tenant_phone", "lease_id", "bill_id"):
        assert bad not in text, f"公开收据数据里出现 {bad}"
    assert d["bill"]["tenant_name"] == "T3收据租客"


def test_receipt_refund_bill_shows_outgoing(client, admin):
    """押金退还单收据：方向 out、是退款、金额与流水一致（用场景里已存在的 SC-05 退款单；只读 + 建码）。"""
    refunds = all_bills(client, admin, status="refund", keyword="SC-05")
    b = next(x for x in refunds if x["is_refund"])
    code = _receipt(client, admin, b["id"])
    d = _public(client, code)
    assert d["bill"]["is_refund"] is True and d["bill"]["direction"] == "out"
    assert D(str(d["bill"]["amount_due"])) == D("1642.86")
    assert sum((D(str(p["amount"])) for p in d["payments"]), D(0)) == D(str(b["amount_received"]))
    assert all(p["direction"] == "out" for p in d["payments"])


def test_receipt_unpaid_bill_remaining_equals_due(client, admin, own):
    b = _make_manual(client, admin, own, "77.77")
    d = _public(client, _receipt(client, admin, b["id"]))
    assert D(str(d["bill"]["remaining"])) == D("77.77") and d["payments"] == []


def test_receipt_needs_login_to_create(client, own):
    assert client.post(f"{API}/bills/{own['dep']['id']}/receipt", json={}).status_code == 401


def test_receipt_after_invariants(client, admin):
    assert invariants(client, admin)["ok"]
