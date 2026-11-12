"""T3-06 房态 / 入住率 / 空置损失 的差值验证，及合同详情金额字段与账单列表的一致性。

占用：T3 自建房间（T3-xx，院落 T3-room-*）；合同详情一致性只读 SC。
"""
from decimal import ROUND_HALF_UP, Decimal

import pytest

from conftest import TODAY, invariants, money
from t3_common import D, all_bills, get, new_courtyard, new_lease, new_room, pay, post, put, raw, snapshot, uk

P = "2026-09"


def q2(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _kpi(client, admin):
    return get(client, admin, "/dashboard/stats")["kpi"]


def _occ_row(client, admin, month=P):
    return next(r for r in get(client, admin, "/reports/occupancy", months=12)["rows"] if r["month"] == month)


def _vac_row(client, admin, room_id):
    return next((r for r in get(client, admin, "/reports/vacancy", months=12)["rows"] if r["room_id"] == room_id), None)


def test_room_status_counts_and_occupancy_rate(client, admin):
    """新房间 +1 空置；标记维修中仍算可租（入住率分母 +1）；停用后分母 −1；签约后在租 +1。
    入住率 = 在租 ÷ (总数 − 停用)，一位小数（手算）。"""
    cid = new_courtyard(client, admin, name=f"T3-room-{uk('c')[-6:]}")
    k0 = _kpi(client, admin)
    rooms0 = get(client, admin, "/dashboard/stats")["room_status"]
    room = new_room(client, admin, cid, rent_price="900")
    k1 = _kpi(client, admin)
    rs1 = get(client, admin, "/dashboard/stats")["room_status"]
    assert k1["total_rooms"] == k0["total_rooms"] + 1 and k1["vacant_rooms"] == k0["vacant_rooms"] + 1
    assert k1["rentable_rooms"] == k0["rentable_rooms"] + 1
    assert rs1.get("vacant", 0) == rooms0.get("vacant", 0) + 1

    put(client, admin, f"/rooms/{room['id']}/status", {"status": "repairing"})
    k2 = _kpi(client, admin)
    assert k2["vacant_rooms"] == k1["vacant_rooms"] - 1 and k2["rentable_rooms"] == k1["rentable_rooms"]

    put(client, admin, f"/rooms/{room['id']}/status", {"status": "disabled"})
    k3 = _kpi(client, admin)
    assert k3["total_rooms"] == k1["total_rooms"] and k3["rentable_rooms"] == k1["rentable_rooms"] - 1
    # 报表按房态历史算（CONTEXT「房态」）：停用房仍列在空置损失表里，停用起的日子不计空置、不计损失
    v = _vac_row(client, admin, room["id"])
    assert v["vacant_days"] == 0 and money(v["estimated_loss"]) == D("0.00")

    put(client, admin, f"/rooms/{room['id']}/status", {"status": "vacant"})
    lease = new_lease(client, admin, room["id"], "2026-09-10", "2027-09-09", rent="900", deposit="0")
    k4 = _kpi(client, admin)
    assert get(client, admin, "/dashboard/stats")["room_status"].get("rented", 0) == rooms0.get("rented", 0) + 1
    rented = get(client, admin, "/dashboard/stats")["room_status"]["rented"]
    assert k4["occupancy_rate"] == round(rented / k4["rentable_rooms"] * 100, 1)
    assert invariants(client, admin)["ok"]


def test_vacancy_and_occupancy_of_own_room_across_checkout(client, admin):
    """自己的房间：月租 900，9/10 起租（建档日 = 真实今天 ≥ 起租日，故统计起点 = 起租日 9/10）。
    今天 9/29：在住 9/10~9/29 = 20 天，窗口 20 天，空置 0、损失 0。
    9/20 退租后：占用 9/10~9/20 = 11 天，空置 9 天，损失 = 900×9÷30 = 270.00。"""
    cid = new_courtyard(client, admin, name=f"T3-room-{uk('c')[-6:]}")
    room = new_room(client, admin, cid, rent_price="900")
    occ0 = _occ_row(client, admin)
    lease = new_lease(client, admin, room["id"], "2026-09-10", "2027-09-09", rent="900", deposit="0")
    v = _vac_row(client, admin, room["id"])
    assert (v["occupied_days"], v["vacant_days"], v["window_days"]) == (20, 0, 20)
    assert money(v["estimated_loss"]) == D("0.00")
    occ1 = _occ_row(client, admin)
    assert occ1["occupied_room_days"] - occ0["occupied_room_days"] == 20
    assert occ1["total_room_days"] - occ0["total_room_days"] == 20
    post(client, admin, f"/leases/{lease['id']}/checkout", {"checkout_date": "2026-09-20"})
    v = _vac_row(client, admin, room["id"])
    assert (v["occupied_days"], v["vacant_days"], v["window_days"]) == (11, 9, 20)
    assert money(v["estimated_loss"]) == q2(Decimal(900) * 9 / 30) == D("270.00")
    assert v["vacancy_rate"] == round(9 / 20 * 100, 1)
    occ2 = _occ_row(client, admin)
    assert occ2["occupied_room_days"] - occ0["occupied_room_days"] == 11
    assert occ2["total_room_days"] - occ0["total_room_days"] == 20
    # 入住率重算：分子分母都是整数，rate 与之一致（一位小数）
    assert occ2["rate"] == round(occ2["occupied_room_days"] / occ2["total_room_days"] * 100, 1)
    assert invariants(client, admin)["ok"]


def test_cancelled_pending_lease_does_not_count_as_occupied(client, admin):
    """未入住就取消的待生效合同（起租日之后）不占用房日。"""
    cid = new_courtyard(client, admin, name=f"T3-room-{uk('c')[-6:]}")
    room = new_room(client, admin, cid, rent_price="800")
    lease = new_lease(client, admin, room["id"], "2026-09-30", "2027-09-29", rent="800", deposit="0")
    occ0 = _occ_row(client, admin)
    post(client, admin, f"/leases/{lease['id']}/cancel", {})
    occ1 = _occ_row(client, admin)
    assert occ1["occupied_room_days"] == occ0["occupied_room_days"]
    assert invariants(client, admin)["ok"]


# ======================================================================================
# 合同详情 / 列表的金额字段与账单一致（只读 SC）
# ======================================================================================
@pytest.fixture(scope="module")
def all_leases(client, admin):
    items, page = [], 1
    while True:
        d = get(client, admin, "/leases", page=page, page_size=100)
        items += d["items"]
        if len(items) >= d["total"]:
            return items
        page += 1


def test_lease_detail_unpaid_and_deposit_fields_match_bills(client, admin, all_leases):
    by_room = {}
    for l in all_leases:
        by_room.setdefault(l["room_id"], []).append(l)
    checked = 0
    for l in all_leases:
        d = get(client, admin, f"/leases/{l['id']}")
        bills = d["bills"]
        live = [b for b in bills if b["status"] != "voided"]
        # 待收 = 未结清非退款单 (应收−已收)
        exp_unpaid = sum((D(b["amount_due"]) - D(b["amount_received"]) for b in live
                          if b["status"] in ("unpaid", "partial") and not b["is_refund"]), D(0))
        assert money(d["unpaid_amount"]) == exp_unpaid.quantize(D("0.01")), l["room_no"]
        assert money(l["unpaid_amount"]) == money(d["unpaid_amount"]), f"{l['room_no']} 列表与详情待收不一致"
        # 押金：房屋/电费分列，合计 = 两者之和
        assert money(d["deposit_total_paid"]) == money(d["deposit_paid"]) + money(d["electric_deposit_paid"]), l["room_no"]
        own_house = sum((D(b["amount_received"]) for b in live if b["type"] == "deposit"
                         and any(x["code"] == "deposit" for x in b["charge_lines"])), D(0))
        own_elec = sum((D(b["amount_received"]) for b in live if b["type"] == "deposit"
                        and any(x["code"] == "electric_deposit" for x in b["charge_lines"])), D(0))
        if len(by_room[l["room_id"]]) == 1:          # 没有接续链的合同：合同详情实收 = 自有押金单实收
            assert money(d["deposit_paid"]) == own_house.quantize(D("0.01")), f"{l['room_no']} 房屋押金实收"
            assert money(d["electric_deposit_paid"]) == own_elec.quantize(D("0.01")), f"{l['room_no']} 电费押金实收"
        else:                                          # 有接续链：实收 = 自有押金单实收 + 前驱「实收−已退」继承额
            assert money(d["deposit_paid"]) >= 0
        # 每张账单：费用行之和 = 应收；已收 ≤ 应收 或 是退租截断多缴（只有 paid）
        for b in bills:
            assert sum((D(str(x["amount"])) for x in b["charge_lines"]), D(0)).quantize(D("0.01")) == D(str(b["amount_due"])).quantize(D("0.01")), (l["room_no"], b["bill_no"])
            assert D(b["amount_received"]) >= 0
        checked += 1
    assert checked >= 60


def test_lease_list_status_filters_do_not_change_amounts(client, admin):
    """合同列表金额字段（月租/押金）不随筛选变化。"""
    a = {l["id"]: l for l in get(client, admin, "/leases", page_size=100)["items"]}
    b = {l["id"]: l for l in get(client, admin, "/leases", page_size=100, keyword="SC-1")["items"]}
    for i, l in b.items():
        if i in a:
            for k in ("rent_price", "deposit", "unpaid_amount", "deposit_paid", "electric_deposit_paid"):
                assert l.get(k) == a[i].get(k), (l["room_no"], k)


def test_lease_unpaid_splits_into_business_and_deposit(client, admin, sc):
    """U-33：合同详情横幅分开显示「经营欠款」与「未收押金」，两者之和 = 接口 unpaid_amount（含押金）。
    SC-26（只读）：押金只收一部分 → 未收押金 = 房屋 2000−800 + 电费 300−100 = 1400.00（清单 §0.2 unpaid_deposit 构成）。
    SC-27：未收押金 1000 + 300 = 1300.00；SC-30：电费押金差额 100.00。"""
    exp_deposit_unpaid = {"SC-26": D("1400.00"), "SC-27": D("1300.00")}
    for no, exp in exp_deposit_unpaid.items():
        d = get(client, admin, f"/leases/{sc.lease(no)['id']}")
        live = [b for b in d["bills"] if b["status"] != "voided" and not b["is_refund"] and b["status"] in ("unpaid", "partial")]
        biz = sum((D(b["amount_due"]) - D(b["amount_received"]) for b in live if b["counts_as_income"]), D(0))
        dep = sum((D(b["amount_due"]) - D(b["amount_received"]) for b in live if not b["counts_as_income"]), D(0))
        assert dep == exp, (no, dep)
        assert money(d["unpaid_amount"]) == (biz + dep).quantize(D("0.01")), no
    # 全库：各合同的未收押金之和 = 押金台账 unpaid_deposit 2800.00
    total = D(0)
    page = 1
    while True:
        lst = get(client, admin, "/leases", page=page, page_size=100)
        for l in lst["items"]:
            if not l["room_no"].startswith("SC-"):
                continue
            for b in get(client, admin, f"/leases/{l['id']}")["bills"]:
                if b["type"] == "deposit" and b["status"] in ("unpaid", "partial"):
                    total += D(b["amount_due"]) - D(b["amount_received"])
        if page * 100 >= lst["total"]:
            break
        page += 1
    assert total == D("2800.00")
