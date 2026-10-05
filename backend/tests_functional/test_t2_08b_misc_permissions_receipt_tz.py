"""T2-08b：杂项——房管员权限边界（动钱的接口）、收据金额口径、收款时间的时区。

占用：自建 T2M-*；收据只读 SC-36 / SC-38 / SC-31。
2026-10 第二轮：SC-38 换成「月付综合单不 floor」的新场景（收据剩余 −273.33）；BUG-05 已修（xfail 去掉），
更多 paid_at 规则（范围、微秒截断、退款）见 test_t2_13_paid_at_and_keys.py。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, d2, deposit_line, new_lease, one_bill,
)

P = "T2M"


# ---------------------------------------------------------------- 房管员权限（ADR-0007 的边界：收款/退租/续约/取消/手工单可以；退款/作废/改参数/补开押金不行）
def test_staff_can_do_daily_money_work_checkout_renew_cancel_manual_bill(api, sapi):
    A = new_lease(sapi, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    dep = one_bill(api, A["id"], "deposit")
    assert sapi.pay(dep["id"], "1000.00").status_code == 200
    mb = sapi.post("/bills", {"lease_id": A["id"], "type": "other", "amount_due": "50.00", "due_date": "2026-09-29", "period": "2026-09"})
    assert mb.status_code == 200, mb.text
    r = sapi.post(f"/leases/{A['id']}/checkout", {"checkout_date": "2026-09-10"})
    assert r.status_code == 200, r.text
    res = r.json()["data"]
    # 住 10 天 333.33 + 手工其他 50 = 383.33 欠缴由押金抵扣；应退 616.67
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("383.33"), D("616.67"))
    # 取消、续约
    pend = new_lease(sapi, rent="1000", start=date(2026, 9, 30), end=date(2027, 9, 29), deposit="0", electric_deposit="0", prefix=P)
    assert sapi.post(f"/leases/{pend['id']}/cancel").status_code == 200
    old = new_lease(sapi, rent="1000", start=date(2026, 3, 1), end=date(2026, 8, 31), deposit="0", electric_deposit="0", prefix=P)
    assert sapi.post(f"/leases/{old['id']}/renew", {"end_date": "2027-08-31"}).status_code == 200
    assert_invariants_green(api, "房管员日常操作")


def test_staff_cannot_change_config_backfill_or_view_logs(api, sapi):
    for body in ({"overdue_grace_days": "5"}, {"electric_deposit_default": "999"}):
        r = sapi.put("/config", {"items": body})
        assert r.status_code == 403, f"房管员不得改影响金额的系统参数：{body} → {r.status_code}"
    assert api.data(api.get("/config"))["overdue_grace_days"]["value"] == "0"
    assert api.data(api.get("/config"))["electric_deposit_default"]["value"] == "300"
    assert sapi.post("/system/electric-deposit-backfill", dry_run="false").status_code == 403
    assert sapi.get("/system/invariants").status_code == 403
    assert sapi.get("/logs").status_code == 403


def test_staff_cannot_raise_refund_via_deposit_bill_amount(api, sapi):
    """未收的押金单（SC-27 的押金单）房管员也改不了额（押金金额决定退租退多少）。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    dep = one_bill(api, L["id"], "deposit")
    r = sapi.put(f"/bills/{dep['id']}", {"amount_due": "5000.00"})
    assert r.status_code == 403 and r.json()["error"] == "admin_required"
    assert d2(api.bill(dep["id"])["amount_due"]) == D("1000.00")
    # 房管员可以改应缴日（不动钱）
    assert sapi.put(f"/bills/{dep['id']}", {"due_date": "2026-09-30"}).status_code == 200
    # 管理员可以
    assert api.put(f"/bills/{dep['id']}", {"amount_due": "1500.00"}).status_code == 200
    assert d2(api.bill(dep["id"])["amount_due"]) == D("1500.00")


# ---------------------------------------------------------------- 收据（只读）
def _receipt(api, bill_id, payment_id=None):
    body = {"payment_id": payment_id} if payment_id else {}
    code = api.data(api.post(f"/bills/{bill_id}/receipt", body))["code"]
    r = api.c.get(f"/api/v1/public/receipts/{code}")
    assert r.status_code == 200, r.text
    return code, r.json()["data"]


def test_receipt_shows_signed_remaining_and_flows(api, sc):
    # SC-36 8 月：应收 1000 已收 500（押金抵扣），余 500
    lease = sc.lease("SC-36")
    b = [x for x in api.bills(lease["id"]) if x["type"] == "rent" and x["period"] == "2026-08"][0]
    code, rc = _receipt(api, b["id"])
    assert (D(str(rc["bill"]["amount_due"])), D(str(rc["bill"]["amount_received"])), D(str(rc["bill"]["remaining"]))) == (
        D("1000.0"), D("500.0"), D("500.0"))
    assert [(p["method"], D(str(p["amount"]))) for p in rc["payments"]] == [("押金抵扣", D("500.0"))]
    # 重复请求同一码
    assert api.data(api.post(f"/bills/{b['id']}/receipt"))["code"] == code
    # SC-38（新版，清单「不 floor」）：9 月综合单应收 741.67、已收 1015（多缴来源单）→ remaining = −273.33（带符号，不压成 0）
    lease = sc.lease("SC-38")
    b = [x for x in api.bills(lease["id"]) if x["type"] == "rent" and x["period"] == "2026-09"][0]
    _, rc = _receipt(api, b["id"])
    assert (D(str(rc["bill"]["amount_due"])), D(str(rc["bill"]["amount_received"])), D(str(rc["bill"]["remaining"]))) == (
        D("741.67"), D("1015.0"), D("-273.33"))
    assert rc["bill"]["is_refund"] is False
    # 退款单收据：方向 out，已退 1273.33 = 两笔流水 1000 + 273.33
    ref = [x for x in api.bills(lease["id"]) if x["type"] == "deposit_refund"][0]
    _, rc = _receipt(api, ref["id"])
    assert rc["bill"]["direction"] == "out" and rc["bill"]["is_refund"] is True
    assert D(str(rc["bill"]["amount_received"])) == D("1273.33") and all(p["direction"] == "out" for p in rc["payments"])
    assert sorted(D(str(p["amount"])) for p in rc["payments"]) == [D("273.33"), D("1000.0")]


def test_receipt_per_payment_and_voided_bill_rejected(api, sc):
    lease = sc.lease("SC-31")
    aug = [x for x in api.bills(lease["id"]) if x["type"] == "rent" and x["period"] == "2026-08"][0]
    fl = api.bill(aug["id"])["payments"]
    p200 = [f for f in fl if d2(f["amount"]) == D("200.00")][0]
    _, rc = _receipt(api, aug["id"], p200["id"])
    assert rc["is_payment_receipt"] is True and [D(str(p["amount"])) for p in rc["payments"]] == [D("200.0")]
    # 作废单不可开收据
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), prefix=P)
    mb = api.manual_bill(L["id"], "10.00", date(2026, 9, 29))
    api.post(f"/bills/{mb['id']}/void")
    r = api.post(f"/bills/{mb['id']}/receipt")
    assert r.status_code == 400 and r.json()["error"] == "receipt_voided_bill"
    # 别的账单的收款 id → 404
    other = api.manual_bill(L["id"], "10.00", date(2026, 9, 29))
    assert api.post(f"/bills/{other['id']}/receipt", {"payment_id": p200["id"]}).status_code == 404


# ---------------------------------------------------------------- 收款时间
def test_paid_at_timezone_aware_values_are_converted_to_business_timezone(api):
    """E2 / U-06（上一轮 BUG-05，已修）：带时区的 paid_at 先换算成 Asia/Shanghai 再去掉时区。"""
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 8, 31), prefix=P)
    b = api.manual_bill(L["id"], "100.00", date(2026, 9, 29), period="2026-09")
    r = api.pay(b["id"], "10.00", paid_at="2026-08-31T20:00:00Z")
    assert r.status_code == 200, r.text
    f = api.bill(b["id"])["payments"][0]
    assert f["paid_at"] == "2026-09-01 04:00:00", f"UTC 20:00 = 上海次日 04:00，实际记成 {f['paid_at']}"


def test_paid_at_naive_and_offset_forms_are_accepted_as_local_wall_clock(api):
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 8, 31), prefix=P)
    b = api.manual_bill(L["id"], "100.00", date(2026, 9, 29), period="2026-09")
    for pa, want in (("2026-09-05T10:30:00", "2026-09-05 10:30:00"), ("2026-09-05T10:30:00+08:00", "2026-09-05 10:30:00"),
                     ("2026-09-06", "2026-09-06 00:00:00")):
        assert api.pay(b["id"], "1.00", paid_at=pa).status_code == 200
    got = [f["paid_at"] for f in api.bill(b["id"])["payments"]]
    assert got == ["2026-09-05 10:30:00", "2026-09-05 10:30:00", "2026-09-06 00:00:00"]
