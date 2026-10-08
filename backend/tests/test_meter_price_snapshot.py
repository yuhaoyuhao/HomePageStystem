"""抄表单价快照：已有读数时下发**首次录入时冻结的单价**。

背景（前端 bug 的根因）：`record_reading` / `update_reading`（当时还在 meters.py 里）改读数时算金额用的是
`existing.unit_price`——首次录入那一刻的快照，代码注释明写「单价保持首次录入时的
快照，修改读数不随当前调价变化」。但 `_cell`（抄表页数据源）下发的一直是
`unit_price(room, mtype)` 当前生效价。于是：调价后回抄表页改本月读数，页面预览金额
按当前价算、保存后账单按快照价算，房管按页面数字向租客报价会报错。

一份规则两个所有者（ADR-0008 的典型形态），修法是在后端把下发的价格对齐到落盘
用的那个，前端零改动。

规则变化（ADR-0010）：水表不再新录（水费按人计），本文件的快照价规则改用电表验证——
读数单价快照只剩电表在用，规则本身不变（电价 5 元/度、调价到 7）。

跑法：
    TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test?charset=utf8mb4" \
      ../.venv/bin/python -m pytest tests/test_meter_price_snapshot.py -v
"""
from datetime import timedelta

import pytest

from conftest import TODAY, month_str

CUR = month_str(0)
PREV = month_str(-1)


@pytest.fixture()
def env(client, admin):
    """院落电价 5 元/度（可改）+ 两个房间 101/102 + 两份在租合同。"""
    cy = client.post(
        "/api/v1/courtyards", headers=admin,
        json={"name": "抄表小院", "address": "抄表路 1 号",
              "water_price": "1", "electric_price": "5"},
    ).json()["data"]

    rooms = []
    for no in ("101", "102"):
        room = client.post("/api/v1/rooms", headers=admin,
                           json={"courtyard_id": cy["id"], "room_no": no, "rent_price": "1000"}).json()["data"]
        tenant = client.post("/api/v1/tenants", headers=admin,
                             json={"name": f"租客{no}", "phone": f"1380000{no}"}).json()["data"]
        client.post(
            "/api/v1/leases", headers=admin,
            json={"room_id": room["id"], "tenant_id": tenant["id"],
                  "start_date": (TODAY - timedelta(days=65)).isoformat(),
                  "end_date": (TODAY + timedelta(days=300)).isoformat(),
                  "rent_price": "1000", "deposit": "1000",
                  "payment_cycle": "monthly", "payment_day": 1},
        )
        rooms.append(room)

    return {"client": client, "admin": admin, "cy": cy, "r101": rooms[0], "r102": rooms[1]}


def _sheet(env, room_no):
    data = env["client"].get(
        "/api/v1/meter-readings/sheet", headers=env["admin"],
        params={"period": CUR, "courtyard_id": env["cy"]["id"]},
    ).json()["data"]
    return next(row for row in data if row["room_no"] == room_no)


def _bump_electric_price(env, new_price):
    """改院落电价。

    CourtyardIn 的 name / address 必填（PUT 是全量替换而非 PATCH），只传
    electric_price 会拿到 422 —— 这个坑踩过一次。
    """
    r = env["client"].put(f"/api/v1/courtyards/{env['cy']['id']}", headers=env["admin"],
                          json={"name": env["cy"]["name"], "address": env["cy"]["address"],
                                "water_price": "1", "electric_price": str(new_price)})
    assert r.status_code == 200, r.text
    return r


def test_快照价_首次录入后调价_sheet下发冻结价而非当前价(env):
    """已有读数的房间下发快照价；没有读数的房间下发当前价。"""
    client, admin = env["client"], env["admin"]
    r101 = env["r101"]

    # 上月读数：作为本月 usage 的基数
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": r101["id"], "meter_type": "electric", "reading": "100",
        "reading_date": (TODAY - timedelta(days=35)).isoformat(), "billing_month": PREV})
    # 本月首次录入：此刻电价 5，15 度 → 75
    created = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": r101["id"], "meter_type": "electric", "reading": "115",
        "reading_date": TODAY.isoformat(), "billing_month": CUR}).json()["data"]
    assert created["amount"] == 75.0, created  # 15 × 5

    # 调价：院落电价 5 → 7
    _bump_electric_price(env, 7)

    # 101 已有读数 → 快照价 5；102 本月没录 → 当前价 7
    assert _sheet(env, "101")["electric"]["unit_price"] == 5.0
    assert _sheet(env, "102")["electric"]["unit_price"] == 7.0


def test_快照价_调价后改读数_金额按快照价重算(env):
    """这是用户看得见的那个 bug：改读数后页面金额必须等于保存后的账单金额。

    读数 115 → 120，usage 20。快照价 5 → 100；若误用当前价 7 会算成 140。
    """
    client, admin = env["client"], env["admin"]
    r101 = env["r101"]

    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": r101["id"], "meter_type": "electric", "reading": "100",
        "reading_date": (TODAY - timedelta(days=35)).isoformat(), "billing_month": PREV})
    created = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": r101["id"], "meter_type": "electric", "reading": "115",
        "reading_date": TODAY.isoformat(), "billing_month": CUR}).json()["data"]

    _bump_electric_price(env, 7)

    r = client.put(f"/api/v1/meter-readings/{created['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 200, r.text
    after = r.json()["data"]
    assert after["usage_amount"] == 20.0, after
    assert after["amount"] == 100.0, after          # 20 × 快照价 5，不是 20 × 当前价 7

    # 抄表页读到的也要是同一个数：预览 = 落盘
    cell = _sheet(env, "101")["electric"]
    assert cell["unit_price"] == 5.0
    assert cell["usage"] == 20.0
    assert cell["amount"] == 100.0
