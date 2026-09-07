"""合同状态机：待生效→履行中的房态联动、到期不误放房、到期后仍可退租/续约。

时间通过 clock interface 注入，不再从 ORM 后门改数据库来伪造「第二天」。
"""
from datetime import timedelta

from conftest import TODAY, travel_to

from app.core.database import SessionLocal
from app.models.models import Room, SysState


def _room_status(room_id: int) -> str:
    db = SessionLocal()
    try:
        return db.get(Room, room_id).status
    finally:
        db.close()


def _create_lease(client, admin, room_id, tenant_id, start, end, **over):
    payload = {
        "room_id": room_id,
        "tenant_id": tenant_id,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
    }
    payload.update(over)
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_pending_lease_takes_room_when_it_starts(client, admin, base_data):
    """未来起租的合同生效后，房间必须从「已预订」转成「在租」。

    这是原先的断链：状态机只改合同不改房间，房态看板与入住率会长期停在错误值。
    """
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY + timedelta(days=5), TODAY + timedelta(days=300))
    assert lease["status"] == "pending"
    assert _room_status(base_data["room1"]) == "booked"

    with travel_to(TODAY + timedelta(days=6)):
        assert client.get("/api/v1/rooms/board", headers=admin).status_code == 200
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "active"

    assert _room_status(base_data["room1"]) == "rented", "合同生效了，房间还停在已预订"


def test_expired_lease_keeps_room_occupied(client, admin, base_data):
    """合同到期 ≠ 人搬走：房间不能自动变空置，否则会被重复出租、账也对不上。"""
    end = TODAY + timedelta(days=10)
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY - timedelta(days=200), end)
    assert _room_status(base_data["room1"]) == "rented"

    with travel_to(end + timedelta(days=1)):
        client.get("/api/v1/rooms/board", headers=admin)
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expired"
        assert _room_status(base_data["room1"]) == "rented", "到期未退租，房间应保持占用"

        board = client.get("/api/v1/rooms/board", headers=admin).json()["data"]
        room = next(r for cy in board["courtyards"] for r in cy["rooms"] if r["id"] == base_data["room1"])
        assert room["current_lease"]["expired"] is True, "看板要能看出这间是「已到期待退租」"

        assert client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]["expired_pending"] >= 1

        # 有到期未退租的合同时，房态不允许手改，必须走退租
        assert client.put(f"/api/v1/rooms/{base_data['room1']}/status", headers=admin, json={"status": "vacant"}).status_code == 400


def test_expired_lease_can_still_checkout(client, admin, base_data):
    """到期后才来办退租是常态，押金结算与超期租金都得能走系统。"""
    end = TODAY + timedelta(days=10)
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY - timedelta(days=200), end, deposit="1500")
    deposit_bill = next(
        b
        for b in client.get("/api/v1/bills", headers=admin, params={"lease_id": lease["id"]}).json()["data"]["items"]
        if b["type"] == "deposit"
    )
    client.post(f"/api/v1/bills/{deposit_bill['id']}/pay", headers=admin, json={"amount": "1500", "pay_method": "cash"})

    with travel_to(end + timedelta(days=3)):
        client.get("/api/v1/rooms/board", headers=admin)
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expired"

        r = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["deposit"] == 1500.0
    assert _room_status(base_data["room1"]) == "vacant"


def test_expired_lease_can_be_renewed_and_takes_over(client, admin, base_data):
    """到期后补签续约：新合同立刻生效，旧合同收口，房间保持在租。"""
    end = TODAY + timedelta(days=10)
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY - timedelta(days=200), end)

    with travel_to(end + timedelta(days=2)):
        client.get("/api/v1/rooms/board", headers=admin)
        r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": (end + timedelta(days=365)).isoformat()})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["status"] == "active"
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "terminated"
    assert _room_status(base_data["room1"]) == "rented"


def test_reminder_days_config_drives_expiring_status(client, admin, base_data):
    """到期提醒天数是系统参数，不该写死 30 天。"""
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY - timedelta(days=100), TODAY + timedelta(days=45))
    client.get("/api/v1/leases", headers=admin)
    assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "active"

    assert client.put("/api/v1/config", headers=admin, json={"items": {"reminder_days": "60"}}).status_code == 200
    with travel_to(TODAY + timedelta(days=1)):
        client.get("/api/v1/leases", headers=admin)
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expiring"

    # 调小又该退回 active，避免参数改小后状态卡住
    client.put("/api/v1/config", headers=admin, json={"items": {"reminder_days": "15"}})
    with travel_to(TODAY + timedelta(days=2)):
        client.get("/api/v1/leases", headers=admin)
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "active"


def test_sync_runs_once_per_day(client, admin, base_data):
    """读接口推进状态必须按天收敛，否则每次翻页都在写库。"""
    client.get("/api/v1/rooms", headers=admin)
    db = SessionLocal()
    try:
        stamp = db.get(SysState, "last_lease_sync")
        assert stamp is not None and stamp.value == TODAY.isoformat()
    finally:
        db.close()


def test_sync_marker_is_not_a_business_setting(client, admin):
    """调度戳不属于业务参数：既不出现在系统设置里，也不能被接口改坏。"""
    config = client.get("/api/v1/config", headers=admin).json()["data"]
    assert "last_lease_sync" not in config
    r = client.put("/api/v1/config", headers=admin, json={"items": {"last_lease_sync": "1970-01-01"}})
    assert r.status_code == 400
