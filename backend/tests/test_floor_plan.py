"""院落平面布局：校验规则（domain/floor_plan）与看板接口带出的数据。"""
from datetime import date, timedelta

import pytest

from app.domain import floor_plan
from conftest import TODAY, bills_of, pay_off
from lease_helpers import _sign


# ---------------------------------------------------------------- 纯规则
def test_ring_around_yard_is_valid():
    layout = [[1, 2, 3], [4, "yard", 5], [6, 7, None]]
    assert floor_plan.validate(layout, [1, 2, 3, 4, 5, 6, 7]) == layout


def test_room_may_span_a_rectangle():
    layout = [[1, 1, 2], [1, 1, "yard"]]
    assert floor_plan.validate(layout, [1, 2]) == layout


@pytest.mark.parametrize("empty", [None, []])
def test_empty_means_no_layout(empty):
    assert floor_plan.validate(empty, [1]) is None


@pytest.mark.parametrize(
    ("layout", "message"),
    [
        ([[1, 2], [3]], "格数必须相同"),
        ([[1, 2, 1]], "矩形"),  # 同一间房被隔开
        ([["yard", 1], [1, "yard"]], "矩形"),  # 天井两块
        ([[1, 2, 9]], "不属于"),
        ([[1, "门"]], "只能是"),
        ([[True]], "只能是"),
        ([[None] * 13], "最多"),
    ],
)
def test_invalid_layouts_are_rejected(layout, message):
    with pytest.raises(floor_plan.LayoutError, match=message):
        floor_plan.validate(layout, [1, 2, 3])


# ---------------------------------------------------------------- 接口
def test_save_layout_and_keep_it_when_courtyard_is_edited(client, admin, base_data):
    cid, r1, r2 = base_data["courtyard_id"], base_data["room1"], base_data["room2"]
    layout = [[r1, r2], ["yard", "yard"]]
    r = client.put(f"/api/v1/courtyards/{cid}/layout", headers=admin, json={"layout": layout})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["layout"] == layout

    # 编辑院落档案不带布局，不能把布局清掉
    r = client.put(f"/api/v1/courtyards/{cid}", headers=admin, json={"name": "改名小院", "address": "幸福路1号"})
    assert r.status_code == 200, r.text
    board = client.get("/api/v1/rooms/board", headers=admin).json()["data"]
    assert board["courtyards"][0]["layout"] == layout

    r = client.put(f"/api/v1/courtyards/{cid}/layout", headers=admin, json={"layout": None})
    assert r.status_code == 200 and r.json()["data"]["layout"] is None


def test_layout_rejects_rooms_of_another_courtyard(client, admin, base_data):
    other = client.post("/api/v1/courtyards", headers=admin, json={"name": "别院", "address": "别处"}).json()["data"]["id"]
    r = client.put(f"/api/v1/courtyards/{other}/layout", headers=admin, json={"layout": [[base_data["room1"]]]})
    assert r.status_code == 400
    assert r.json()["error"] == "courtyard_layout_invalid"


def test_layout_rejects_broken_rectangle(client, admin, base_data):
    r1, r2 = base_data["room1"], base_data["room2"]
    r = client.put(
        f"/api/v1/courtyards/{base_data['courtyard_id']}/layout", headers=admin, json={"layout": [[r1, r2, r1]]}
    )
    assert r.status_code == 400
    assert "矩形" in r.json()["message"]


def test_board_carries_arrears_vacancy_and_repairs(client, admin, base_data):
    r1, r2 = base_data["room1"], base_data["room2"]
    lease = _sign(client, admin, r1, base_data["tenant_id"], TODAY, TODAY + timedelta(days=200), deposit="500")

    next_month = (TODAY.replace(day=1) + timedelta(days=32)).replace(day=1)
    expected = sum(
        b["amount_due"] - b["amount_received"]
        for b in bills_of(client, admin, lease["id"])
        if b["status"] in ("unpaid", "partial") and date.fromisoformat(b["due_date"]) < next_month
    )
    assert expected > 0

    rooms = {r["id"]: r for r in client.get("/api/v1/rooms/board", headers=admin).json()["data"]["courtyards"][0]["rooms"]}
    assert rooms[r1]["board"]["arrears"] == pytest.approx(expected)
    assert rooms[r1]["current_lease"]["deposit"] == 500
    assert rooms[r2]["board"]["arrears"] == 0
    assert rooms[r2]["board"]["vacant_days"] == 0  # 今天建档，从没租出去过
    assert rooms[r1]["board"]["vacant_days"] is None  # 只给空置房算

    # 收齐之后不再显示欠费
    for b in bills_of(client, admin, lease["id"]):
        if b["status"] in ("unpaid", "partial") and date.fromisoformat(b["due_date"]) < next_month:
            pay_off(client, admin, b["id"], round(b["amount_due"] - b["amount_received"], 2))
    rooms = {r["id"]: r for r in client.get("/api/v1/rooms/board", headers=admin).json()["data"]["courtyards"][0]["rooms"]}
    assert rooms[r1]["board"]["arrears"] == 0

    # 没办完的报修单跟着房间走
    r = client.post("/api/v1/repairs", headers=admin, json={"room_id": r2, "title": "下水堵塞"})
    assert r.status_code == 200, r.text
    rooms = {r["id"]: r for r in client.get("/api/v1/rooms/board", headers=admin).json()["data"]["courtyards"][0]["rooms"]}
    assert rooms[r2]["board"]["open_repair"]["title"] == "下水堵塞"
