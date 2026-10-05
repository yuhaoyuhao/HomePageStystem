"""T3（汇总口径 + 界面金额显示）测试的共用小工具。

只读取数 + 在「自己的院落」里新建房间/租客/合同的帮手。所有改数据的帮手都只碰
`T3-` 前缀的房间和 `T3院落` 院落，不碰 SC-xx 场景的合同/账单。
"""
from __future__ import annotations

import itertools
import uuid
from datetime import date, datetime
from decimal import Decimal

from conftest import API, money

_seq = itertools.count(1)


def get(client, headers, path, **params):
    r = client.get(f"{API}{path}", headers=headers, params={k: v for k, v in params.items() if v is not None})
    assert r.status_code == 200, f"GET {path} {params} -> {r.status_code} {r.text[:500]}"
    return r.json()["data"]


def post(client, headers, path, body=None, expect=200, **kw):
    r = client.post(f"{API}{path}", headers=headers, json=body if body is not None else {}, **kw)
    assert r.status_code == expect, f"POST {path} {body} -> {r.status_code} {r.text[:600]}"
    return r.json().get("data")


def put(client, headers, path, body, expect=200):
    r = client.put(f"{API}{path}", headers=headers, json=body)
    assert r.status_code == expect, f"PUT {path} {body} -> {r.status_code} {r.text[:600]}"
    return r.json().get("data")


def raw(client, headers, method, path, **kw):
    return client.request(method, f"{API}{path}", headers=headers, **kw)


def all_bills(client, headers, page_size=100, **params) -> list[dict]:
    """把某个筛选下的账单一页页取全。"""
    items, page = [], 1
    while True:
        d = get(client, headers, "/bills", page=page, page_size=page_size, **params)
        items += d["items"]
        if len(items) >= d["total"] or not d["items"]:
            return items
        page += 1


def uk(tag="k") -> str:
    """每次运行唯一的幂等键（库不重灌时避免撞旧键）。"""
    return f"t3-{tag}-{uuid.uuid4().hex[:16]}"


def D(v) -> Decimal:
    return Decimal(str(v))


def new_courtyard(client, headers, name="T3院落", electric_price="1.50") -> int:
    cs = get(client, headers, "/courtyards")
    items = cs["items"] if isinstance(cs, dict) else cs
    for c in items:
        if c["name"] == name:
            return c["id"]
    d = post(client, headers, "/courtyards", {"name": name, "address": "T3 测试路 1 号", "electric_price": electric_price})
    return d["id"]


def new_room(client, headers, courtyard_id: int, rent_price="1000.00", prefix="T3") -> dict:
    n = next(_seq)
    no = f"{prefix}-{datetime.now().strftime('%H%M%S')}-{n:03d}"
    return post(client, headers, "/rooms", {"courtyard_id": courtyard_id, "room_no": no, "rent_price": rent_price})


def new_lease(client, headers, room_id: int, start: str, end: str, rent="1000.00", deposit="0",
              cycle="monthly", electric_deposit="0", payment_day=1, tenant_name=None,
              adults=1, children=0) -> dict:
    """签约（第二轮：只有月付、没有固定费用，D1/D8）。"""
    n = next(_seq)
    body = {
        "room_id": room_id,
        "new_tenant": {"name": tenant_name or f"T3租客{n}", "phone": "13800000000"},
        "start_date": start, "end_date": end, "rent_price": rent, "deposit": deposit,
        "payment_cycle": cycle, "payment_day": payment_day, "electric_deposit": electric_deposit,
        "adults": adults, "children": children,
    }
    return post(client, headers, "/leases", body)


def pay(client, headers, bill_id: int, amount, paid_at=None, key=None, method="cash", expect=200, remark=None):
    body = {"amount": str(amount), "pay_method": method}
    if paid_at:
        body["paid_at"] = paid_at
    if key:
        body["idempotency_key"] = key
    if remark:
        body["remark"] = remark
    return post(client, headers, f"/bills/{bill_id}/pay", body, expect=expect)


def snapshot(client, headers) -> dict:
    """某一刻的全局汇总快照（用来做前后差值）。"""
    st = get(client, headers, "/dashboard/stats")
    inc = get(client, headers, "/reports/income", months=12)
    dep = get(client, headers, "/reports/deposit")
    return {"stats": st, "income": inc, "deposit": dep}


def kpi_delta(a: dict, b: dict, key: str) -> Decimal:
    return money(b["stats"]["kpi"][key]) - money(a["stats"]["kpi"][key])


def income_row(snap: dict, month: str) -> dict:
    return next(r for r in snap["income"]["rows"] if r["month"] == month)


def income_delta(a: dict, b: dict, month: str, key: str) -> Decimal:
    return money(income_row(b, month)[key]) - money(income_row(a, month)[key])


def dep_delta(a: dict, b: dict, key: str) -> Decimal:
    return money(b["deposit"]["summary"][key]) - money(a["deposit"]["summary"][key])


def expect_summary(items):
    live = [b for b in items if b["status"] != "voided"]
    inc = [b for b in live if b["counts_as_income"]]
    dep = [b for b in live if b["type"] == "deposit"]
    ref = [b for b in live if b["is_refund"]]
    rem = lambda b: max(D(b["amount_due"]) - D(b["amount_received"]), D(0))
    return {
        "income_due": sum((D(b["amount_due"]) for b in inc), D(0)),
        # 经营已收 = Σ least(已收, 应收)（E1/U-02：退租后已收 > 应收的多缴不是收入）
        "income_received": sum((min(D(b["amount_received"]), D(b["amount_due"])) for b in inc), D(0)),
        "income_remaining": sum((rem(b) for b in inc), D(0)),
        "deposit_due": sum((D(b["amount_due"]) for b in dep), D(0)),
        "deposit_received": sum((D(b["amount_received"]) for b in dep), D(0)),
        "refund_due": sum((D(b["amount_due"]) for b in ref), D(0)),
        "refund_received": sum((D(b["amount_received"]) for b in ref), D(0)),
        "refund_remaining": sum((rem(b) for b in ref), D(0)),
        "total_due": sum((D(b["amount_due"]) for b in live), D(0)),
        "total_received": sum((D(b["amount_received"]) for b in live), D(0)),
        "count": D(len(live)),
    }
