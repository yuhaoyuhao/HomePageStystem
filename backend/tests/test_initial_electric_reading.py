"""入住电表读数：新签合同时填的、这间房读数链上的第一条电表读数（基数）。

背景：电表第一次录入只当基数、不算用电量，新房间入住当月的电费因此收不到，抄表页「电表上次」
也是空的。签约时填入住读数，就等于把这个基数提前录好：入住后第一次正式抄表有「上次读数」，
当月电费照常算。

规则（`lease_creation.create_lease` 管该不该记、`meter_chain` 管怎么入链）：

- 基数落在**起租日前一天**的空置段（`lease_id` 为空），账期取那天所在月；起租日是 1 号落上月。
  这样不占租客入住当月的唯一键（月底还要录自己的月度读数），也不需要在链规则里特判
- 它只当基数：用量 / 金额 / 上次读数为空，不计费、不进任何账单、自检第 6 项不报
- 房间读数链上已有任何电表读数 → 400 `initial_reading_not_needed`（沿用，无需填）
- 与合同同事务：任一步失败整体回滚，合同也不留

跑法：
    TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test_h2t?charset=utf8mb4" TEST_TODAY=2026-09-29 \
      ../.venv/bin/python -m pytest tests/test_initial_electric_reading.py -v
"""
import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.core.database import engine
from app.core.errors import AppError
from app.models.models import MeterReading, Tenant
from app.services import lease_creation

from conftest import TODAY

# 电价 1.20 元/度（base_data 院落默认）
PRICE = Decimal("1.20")
START_MID = date(2026, 10, 5)   # 月中起租：基数落在 10/4，账期 2026-10
START_FIRST = date(2026, 10, 1)  # 1 号起租：基数落在 9/30，账期 2026-09
END = date(2027, 9, 30)


def _sign(client, admin, base_data, *, start=START_MID, room="room1", initial=None, tenant_id=None, **extra):
    body = {
        "room_id": base_data[room],
        "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(),
        "end_date": END.isoformat(),
        "rent_price": "1200",
        "deposit": "0",
        "electric_deposit": "0",
    }
    if initial is not None:
        body["initial_electric_reading"] = initial
    body.update(extra)
    return client.post("/api/v1/leases", headers=admin, json=body)


def _electric_rows(room_id):
    """直接读库：这间房的全部电表读数，按链顺序。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        return [
            {
                "id": r.id, "lease_id": r.lease_id, "reading": r.reading, "previous": r.previous_reading,
                "usage": r.usage_amount, "amount": r.amount, "date": r.reading_date, "period": r.billing_month,
                "price": r.unit_price,
            }
            for r in db.query(MeterReading)
            .filter(MeterReading.room_id == room_id, MeterReading.meter_type == "electric")
            .order_by(MeterReading.billing_month, MeterReading.reading_date, MeterReading.id)
            .all()
        ]
    finally:
        db.close()


def _sheet_row(client, admin, period, lease_id):
    rows = client.get("/api/v1/meter-readings/sheet", headers=admin, params={"period": period}).json()["data"]
    return next(r for r in rows if r["lease_id"] == lease_id)


def _record(client, admin, room_id, reading, when, period, lease_id=None):
    body = {"room_id": room_id, "meter_type": "electric", "reading": str(reading),
            "reading_date": when.isoformat(), "billing_month": period}
    if lease_id is not None:
        body["lease_id"] = lease_id
    return client.post("/api/v1/meter-readings", headers=admin, json=body)


def _invariants_ok(client, admin):
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"] and not bad, f"自检应全绿，实际：{bad}"


# ---------------------------------------------------------------- 主流程
def test_mid_month_start_baseline_is_previous_reading_and_month_end_bills_usage(client, admin, base_data):
    """起租日 10/5、入住读数 100：基数记在 10/4 空置段；抄表页「上次」= 100；
    10 月底录 130 → 用量 30、金额 30 × 1.20 = 36.00；基数本身不计费。"""
    r = _sign(client, admin, base_data, start=START_MID, initial="100")
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]

    rows = _electric_rows(base_data["room1"])
    assert len(rows) == 1
    base = rows[0]
    assert base["lease_id"] is None, "基数是空置期读数，不归属任何合同"
    assert base["date"] == date(2026, 10, 4) and base["period"] == "2026-10"
    assert base["reading"] == Decimal("100.00")
    assert base["previous"] is None and base["usage"] is None and base["amount"] is None, "基数不计费"
    assert base["price"] == PRICE, "单价快照取当前电价"

    cell = _sheet_row(client, admin, "2026-10", lease_id)["electric"]
    assert cell["previous_reading"] == 100.0, "抄表页「上次读数」就是入住读数（同月内、早于本段起点）"
    assert cell["reading"] is None and cell["amount"] is None

    # 月底录自己的月度读数：唯一键不冲突，上次读数接到基数上
    r = _record(client, admin, base_data["room1"], 130, date(2026, 10, 31), "2026-10")
    assert r.status_code == 200, r.text
    got = r.json()["data"]
    assert got["previous_reading"] == 100.0 and got["usage_amount"] == 30.0 and got["amount"] == 36.0
    assert got["lease_id"] == lease_id

    rows = _electric_rows(base_data["room1"])
    assert len(rows) == 2 and rows[0]["amount"] is None, "基数那条还是基数，没被改成计费读数"
    # 抄表有了金额、出账之后才有承载单（与没有入住读数时一样）：出账后自检全绿
    assert client.post("/api/v1/bills/generate", headers=admin, json={"period": "2026-10"}).status_code == 200
    _invariants_ok(client, admin)


def test_first_day_start_baseline_lands_in_previous_month(client, admin, base_data):
    """起租日 10/1：基数记在 9/30、账期 2026-09；10 月底录 130 → 用量 30、金额 36.00。"""
    r = _sign(client, admin, base_data, start=START_FIRST, initial="100")
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]

    base = _electric_rows(base_data["room1"])[0]
    assert base["date"] == date(2026, 9, 30) and base["period"] == "2026-09"
    assert base["lease_id"] is None and base["amount"] is None

    assert _sheet_row(client, admin, "2026-10", lease_id)["electric"]["previous_reading"] == 100.0
    got = _record(client, admin, base_data["room1"], 130, date(2026, 10, 31), "2026-10").json()["data"]
    assert got["usage_amount"] == 30.0 and got["amount"] == 36.0
    assert client.post("/api/v1/bills/generate", headers=admin, json={"period": "2026-10"}).status_code == 200
    _invariants_ok(client, admin)


def test_january_first_start_baseline_crosses_year(client, admin, base_data):
    """跨年：起租日 1/1，基数记在上年 12/31、账期 2026-12。"""
    r = _sign(client, admin, base_data, start=date(2027, 1, 1), initial="55.5")
    assert r.status_code == 200, r.text
    base = _electric_rows(base_data["room1"])[0]
    assert base["date"] == date(2026, 12, 31) and base["period"] == "2026-12" and base["reading"] == Decimal("55.50")


def test_baseline_not_billed_and_not_counted_in_usage(client, admin, base_data):
    """出账：基数不进任何账单。10 月出账（月底读数录入前后）租金单的电费都只认租客自己那段。"""
    lease_id = _sign(client, admin, base_data, start=START_MID, initial="100").json()["data"]["id"]

    # 还没录月底读数：10 月出账，租金单没有电费（基数不计费，不能把 100 度当成用量）
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": "2026-10"})
    assert r.status_code == 200, r.text
    bills = client.get("/api/v1/bills", headers=admin, params={"lease_id": lease_id, "type": "rent"}).json()["data"]["items"]
    assert len(bills) == 1
    lines = {line["code"]: line["amount"] for line in bills[0]["charge_lines"]}
    assert float(lines.get("electric", 0)) == 0.0
    _invariants_ok(client, admin)

    # 录月底读数：承载单同步，电费 = 30 度 × 1.20 = 36.00，不含基数
    assert _record(client, admin, base_data["room1"], 130, date(2026, 10, 31), "2026-10").status_code == 200
    bills = client.get("/api/v1/bills", headers=admin, params={"lease_id": lease_id, "type": "rent"}).json()["data"]["items"]
    lines = {line["code"]: line["amount"] for line in bills[0]["charge_lines"]}
    assert float(lines["electric"]) == 36.0
    _invariants_ok(client, admin)


def test_baseline_only_keeps_invariants_green(client, admin, base_data):
    """只有基数、还没抄过表：自检第 6 项（读数无承载单）不报红，其余全绿。"""
    assert _sign(client, admin, base_data, start=START_MID, initial="100").status_code == 200
    _invariants_ok(client, admin)
    # 起租日在未来的待生效合同、基数在空置段，出账（含基数所在月）也不受影响
    for period in ("2026-09", "2026-10"):
        assert client.post("/api/v1/bills/generate", headers=admin, json={"period": period}).status_code == 200
    _invariants_ok(client, admin)


def test_pending_future_lease_can_have_initial_reading(client, admin, base_data):
    """起租日在未来的待生效合同也能填。"""
    start = TODAY + timedelta(days=40)
    r = _sign(client, admin, base_data, start=start, initial="88.8")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "pending"
    base = _electric_rows(base_data["room1"])[0]
    assert base["date"] == start - timedelta(days=1) and base["reading"] == Decimal("88.80")
    assert base["period"] == (start - timedelta(days=1)).strftime("%Y-%m")


def test_zero_reading_is_a_valid_baseline(client, admin, base_data):
    """全新的表从 0 度起：0 是合法基数（不能被当成「没填」）。"""
    lease_id = _sign(client, admin, base_data, start=START_MID, initial="0").json()["data"]["id"]
    assert _electric_rows(base_data["room1"])[0]["reading"] == Decimal("0.00")
    assert _sheet_row(client, admin, "2026-10", lease_id)["electric"]["previous_reading"] == 0.0
    got = _record(client, admin, base_data["room1"], 30, date(2026, 10, 31), "2026-10").json()["data"]
    assert got["usage_amount"] == 30.0 and got["amount"] == 36.0


def test_reading_is_quantized_to_two_decimals(client, admin, base_data):
    """读数与抄表同一类型：多于两位先 HALF_UP 量化。"""
    assert _sign(client, admin, base_data, initial="100.125").status_code == 200
    assert _electric_rows(base_data["room1"])[0]["reading"] == Decimal("100.13")


# ---------------------------------------------------------------- 不填 = 与现在完全一致
@pytest.mark.parametrize("payload", [{}, {"initial_electric_reading": None}])
def test_without_initial_reading_behaves_as_before(client, admin, base_data, payload):
    """不传 / 传 null：不写任何读数；第一次抄表只作基数、不收电费；抄表页「上次」为空。"""
    r = _sign(client, admin, base_data, start=START_MID, **payload)
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    assert _electric_rows(base_data["room1"]) == []
    assert _sheet_row(client, admin, "2026-10", lease_id)["electric"]["previous_reading"] is None
    first = _record(client, admin, base_data["room1"], 130, date(2026, 10, 31), "2026-10").json()["data"]
    assert first["previous_reading"] is None and first["usage_amount"] is None and first["amount"] is None
    _invariants_ok(client, admin)


# ---------------------------------------------------------------- 链上已有读数
def test_room_with_existing_reading_rejects_initial_reading(client, admin, base_data):
    """读数链上已有读数（上一任终读或历史读数）：入住读数沿用，传了 400，合同与新租客都不留。"""
    assert _record(client, admin, base_data["room1"], 1180, date(2026, 9, 10), "2026-09").status_code == 200

    tenants_before = client.get("/api/v1/tenants", headers=admin).json()["data"]["total"]
    r = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room1"],
        "new_tenant": {"name": "新来的", "phone": "13900000009"},
        "start_date": START_MID.isoformat(), "end_date": END.isoformat(),
        "rent_price": "1200", "deposit": "0", "initial_electric_reading": "100",
    })
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["error"] == "initial_reading_not_needed"
    assert body["message"] == "该房间已有电表读数 1180（2026-09-10），入住读数沿用，无需填写"

    leases = client.get("/api/v1/leases", headers=admin, params={"room_id": base_data["room1"]}).json()["data"]
    assert leases["total"] == 0, "合同不能建出来"
    assert client.get("/api/v1/tenants", headers=admin).json()["data"]["total"] == tenants_before, "不留孤儿租客"
    assert len(_electric_rows(base_data["room1"])) == 1, "不多写一条读数"

    # 不填照常能签，上次读数沿用链上最新一条
    r = _sign(client, admin, base_data, start=START_MID)
    assert r.status_code == 200, r.text
    assert _sheet_row(client, admin, "2026-10", r.json()["data"]["id"])["electric"]["previous_reading"] == 1180.0


def test_previous_tenant_final_reading_counts_as_existing(client, admin, base_data):
    """上一任退租留下的终读同样算「已有读数」。"""
    first = _sign(client, admin, base_data, start=date(2026, 8, 1), initial="50").json()["data"]
    r = client.post(f"/api/v1/leases/{first['id']}/checkout", headers=admin, json={
        "checkout_date": "2026-09-10", "electric_reading": "120"})
    assert r.status_code == 200, r.text
    tenant2 = client.post("/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    r = _sign(client, admin, base_data, start=date(2026, 9, 10), initial="120", tenant_id=tenant2)
    assert r.status_code == 400 and r.json()["error"] == "initial_reading_not_needed"
    assert "120" in r.json()["message"] and "2026-09-10" in r.json()["message"]


def test_message_keeps_decimals_but_trims_trailing_zeros(client, admin, base_data):
    assert _record(client, admin, base_data["room1"], "1180.5", date(2026, 9, 10), "2026-09").status_code == 200
    r = _sign(client, admin, base_data, initial="100")
    assert r.status_code == 400 and "1180.5（2026-09-10）" in r.json()["message"]


# ---------------------------------------------------------------- 入参校验
@pytest.mark.parametrize("bad", ["10000000000.00", "-1", "abc"])
def test_invalid_initial_reading_is_422(client, admin, base_data, bad):
    r = _sign(client, admin, base_data, initial=bad)
    assert r.status_code == 422, r.text
    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 0


def test_max_reading_is_accepted(client, admin, base_data):
    r = _sign(client, admin, base_data, initial="9999999999.99")
    assert r.status_code == 200, r.text
    assert _electric_rows(base_data["room1"])[0]["reading"] == Decimal("9999999999.99")


def test_earliest_start_date_rejects_baseline_out_of_range(client, admin, base_data):
    """起租日已是日期范围下限时，基数的日期（前一天）会越界：明确拒绝而不是写出越界日期。"""
    r = _sign(client, admin, base_data, start=date(2000, 1, 1), initial="10")
    assert r.status_code == 422 and r.json()["error"] == "date_out_of_range", r.text
    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 0


def test_renewal_and_import_do_not_take_initial_reading(client, admin, base_data):
    """只用于新签：续约入参没有这个字段（多传被忽略，不写读数）。"""
    lease = _sign(client, admin, base_data, start=date(2026, 8, 1), initial="100").json()["data"]
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={
        "end_date": "2028-09-30", "initial_electric_reading": "999"})
    assert r.status_code == 200, r.text
    assert [x["reading"] for x in _electric_rows(base_data["room1"])] == [Decimal("100.00")]


# ---------------------------------------------------------------- 事务与并发
def test_failure_after_baseline_rolls_back_lease_tenant_and_reading(client, admin, base_data, monkeypatch):
    """基数写入后任一步失败：合同、新租客、读数整体回滚。"""
    # 在基数写入之后失败：包一层先真写、再抛
    real = lease_creation.utility_billing.record_baseline

    def write_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise AppError(400, "模拟写入后失败", "boom")

    monkeypatch.setattr(lease_creation.utility_billing, "record_baseline", write_then_fail)
    r = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room1"],
        "new_tenant": {"name": "回滚客", "phone": "13900000008"},
        "start_date": START_MID.isoformat(), "end_date": END.isoformat(),
        "rent_price": "1200", "deposit": "0", "initial_electric_reading": "100",
    })
    assert r.status_code == 400 and r.json()["error"] == "boom"
    monkeypatch.undo()

    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 0
    assert all(t["name"] != "回滚客" for t in client.get("/api/v1/tenants", headers=admin).json()["data"]["items"])
    assert _electric_rows(base_data["room1"]) == []
    assert client.get(f"/api/v1/rooms/{base_data['room1']}/detail", headers=admin).json()["data"]["room"]["status"] == "vacant"
    # 之后能正常签
    assert _sign(client, admin, base_data, initial="100").status_code == 200


def test_concurrent_signing_same_room_writes_only_one_baseline(client, admin, base_data):
    """两个请求同时给同一间房签约、都带入住读数：一成一拒（房间重叠），读数链上只有一条基数。"""
    tenant2 = client.post("/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    barrier = threading.Barrier(2)
    results = []

    def sign(tenant_id, reading):
        barrier.wait(timeout=5)
        results.append(_sign(client, admin, base_data, tenant_id=tenant_id, initial=reading))

    threads = [
        threading.Thread(target=sign, args=(base_data["tenant_id"], "100")),
        threading.Thread(target=sign, args=(tenant2, "200")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(r.status_code for r in results) == [200, 400], [r.text[:200] for r in results]
    assert len(_electric_rows(base_data["room1"])) == 1
    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 1


def test_locking_read_sees_reading_committed_after_snapshot(client, admin, base_data):
    """判「链上有无读数」用加锁读：快照建立之后别处提交的读数也看得见（签约临界区内的读法）。"""
    from app.core.database import SessionLocal
    from app.services import meter_chain

    session = SessionLocal()
    try:
        session.query(Tenant).first()  # 先建立这个事务的一致性快照
        assert _record(client, admin, base_data["room1"], 70, date(2026, 9, 1), "2026-09").status_code == 200
        assert meter_chain.latest(session, base_data["room1"], "electric", lock=True).reading == Decimal("70.00")
        session.rollback()
    finally:
        session.close()


# ---------------------------------------------------------------- 房间读数字段
def test_rooms_expose_last_electric_reading(client, admin, base_data):
    """房间列表 / 详情 / 看板带 last_electric_reading：读数链上最新一条；没有读数 = null。"""
    def from_list():
        items = client.get("/api/v1/rooms", headers=admin, params={"page_size": 50}).json()["data"]["items"]
        return {i["id"]: i["last_electric_reading"] for i in items}

    assert from_list() == {base_data["room1"]: None, base_data["room2"]: None}

    # 链上最新 = 账期最大、同账期日期最大（不是 id 最大，也不是最后录的）
    assert _record(client, admin, base_data["room1"], 300, date(2026, 9, 20), "2026-09").status_code == 200
    assert _record(client, admin, base_data["room1"], 250, date(2026, 8, 15), "2026-08").status_code == 200
    assert _record(client, admin, base_data["room1"], 200, date(2026, 7, 10), "2026-07").status_code == 200
    expect = {"reading": 300.0, "reading_date": "2026-09-20"}
    assert from_list() == {base_data["room1"]: expect, base_data["room2"]: None}

    detail = client.get(f"/api/v1/rooms/{base_data['room1']}/detail", headers=admin).json()["data"]
    assert detail["room"]["last_electric_reading"] == expect
    board = client.get("/api/v1/rooms/board", headers=admin).json()["data"]
    cards = {r["id"]: r for c in board["courtyards"] for r in c["rooms"]}
    assert cards[base_data["room1"]]["last_electric_reading"] == expect
    assert cards[base_data["room2"]]["last_electric_reading"] is None

    # 签约填的基数同样是链上的读数（空置期那条）
    assert _sign(client, admin, base_data, room="room2", initial="42").status_code == 200
    assert from_list()[base_data["room2"]] == {"reading": 42.0, "reading_date": "2026-10-04"}


def test_chain_bounds_and_sheet_preserve_segment_order_and_gaps(client, admin, base_data):
    from app.core.database import SessionLocal
    from app.services import meter_chain

    lease_id = _sign(client, admin, base_data, start=START_MID, initial="0").json()["data"]["id"]
    room_id = base_data["room1"]
    assert _sheet_row(client, admin, "2026-10", lease_id)["electric"]["previous_reading"] == 0
    assert _record(client, admin, room_id, 10, date(2026, 10, 28), "2026-10", lease_id).status_code == 200
    assert _record(client, admin, room_id, 30, date(2027, 1, 25), "2027-01", lease_id).status_code == 200
    assert _sheet_row(client, admin, "2026-12", lease_id)["electric"]["previous_reading"] == 10
    with SessionLocal() as db:
        latest, first = meter_chain.bounds_by_room(db, [room_id], "electric")[room_id]
        assert first == date(2026, 10, 4)
        assert latest.reading == 30


def test_rooms_list_reads_meter_chain_in_one_query(client, admin, base_data):
    """列表页一次分组查询取全部房间的最新读数，不随房间数 N+1。"""
    for no in ("103", "104", "105", "106"):
        client.post("/api/v1/rooms", headers=admin,
                    json={"courtyard_id": base_data["courtyard_id"], "room_no": no, "rent_price": "900"})
    seen = []

    def count(conn, cursor, statement, parameters, context, executemany):
        if "meter_reading" in statement.lower() and statement.lstrip().lower().startswith("select"):
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        r = client.get("/api/v1/rooms", headers=admin, params={"page_size": 50})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert r.status_code == 200 and len(r.json()["data"]["items"]) == 6
    assert len(seen) == 1, f"meter_reading 查询应只有 1 条，实际 {len(seen)} 条"


def test_meter_list_shows_baseline_as_vacant_segment(client, admin, base_data):
    """抄表记录里基数那条没有租客、没有用量与金额，账期 / 日期按规则落位。"""
    _sign(client, admin, base_data, start=START_MID, initial="100")
    items = client.get("/api/v1/meter-readings", headers=admin, params={"room_id": base_data["room1"]}).json()["data"]["items"]
    assert len(items) == 1
    row = items[0]
    assert row["lease_id"] is None and row["tenant_name"] is None
    assert row["reading"] == 100.0 and row["previous_reading"] is None
    assert row["usage_amount"] is None and row["amount"] is None
    assert row["reading_date"] == "2026-10-04" and row["billing_month"] == "2026-10"
