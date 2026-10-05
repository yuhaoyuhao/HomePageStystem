"""合同状态机：待生效→履行中的房态联动、到期不误放房、到期后仍可退租/续约。

时间通过 clock interface 注入，不再从 ORM 后门改数据库来伪造「第二天」。
"""
from datetime import timedelta

from conftest import TODAY, travel_to

from app.core.database import SessionLocal
from app.domain.occupancy import MANUAL_STATUSES, derive
from app.models.models import Lease, Room, SysState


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
        if b["type"] == "deposit" and b["type_label"] == "押金"  # 房屋押金单；电费押金另有一张（ADR-0010）
    )
    client.post(f"/api/v1/bills/{deposit_bill['id']}/pay", headers=admin, json={"amount": "1500", "pay_method": "cash"})

    with travel_to(end + timedelta(days=3)):
        client.get("/api/v1/rooms/board", headers=admin)
        assert client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expired"

        r = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["deposit"] == 1500.0
    assert _room_status(base_data["room1"]) == "vacant"


def test_terminated_lease_keeps_room_delete_blocked(client, admin, base_data):
    """退租后的空置房：lease_count 仍计入已退租合同，ROOM_HAS_LEASES 护栏继续拒删。

    前端删除入口读这个字段收起；口径一旦分叉就会出现「点了删除必报错」的死按钮。
    """
    end = TODAY + timedelta(days=10)
    lease = _create_lease(client, admin, base_data["room1"], base_data["tenant_id"], TODAY - timedelta(days=200), end, deposit="1500")
    deposit_bill = next(
        b
        for b in client.get("/api/v1/bills", headers=admin, params={"lease_id": lease["id"]}).json()["data"]["items"]
        if b["type"] == "deposit" and b["type_label"] == "押金"  # 房屋押金单；电费押金另有一张（ADR-0010）
    )
    client.post(f"/api/v1/bills/{deposit_bill['id']}/pay", headers=admin, json={"amount": "1500", "pay_method": "cash"})

    with travel_to(end + timedelta(days=3)):
        r = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
        assert r.status_code == 200, r.text
    assert _room_status(base_data["room1"]) == "vacant"

    board = client.get("/api/v1/rooms/board", headers=admin).json()["data"]
    room = next(r for cy in board["courtyards"] for r in cy["rooms"] if r["id"] == base_data["room1"])
    assert room["lease_count"] == 1, "已退租的合同仍是租约记录"
    assert client.delete(f"/api/v1/rooms/{base_data['room1']}", headers=admin).status_code == 400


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


def _assert_rooms_match_leases():
    """房态必须等于「按该房间全部合同派生出来的状态」——人工状态除外。"""
    db = SessionLocal()
    try:
        by_room: dict[int, list[str]] = {}
        for room_id, status in db.query(Lease.room_id, Lease.status).all():
            by_room.setdefault(room_id, []).append(status)
        for room in db.query(Room).all():
            if room.status in MANUAL_STATUSES:
                continue
            assert room.status == derive(by_room.get(room.id, [])), (
                f"房间 {room.room_no} 状态 {room.status} 与合同不符"
            )
    finally:
        db.close()


def test_room_status_always_matches_leases(client, admin, base_data):
    """走一遍会改房态的全部流程，每步都校验房态与合同一致。

    改造前这条不变量没有任何一处负责，5 个写入点各自推导。
    """
    room = base_data["room1"]
    _assert_rooms_match_leases()

    # 签约（未来起租）→ 已预订
    lease = _create_lease(client, admin, room, base_data["tenant_id"], TODAY + timedelta(days=3), TODAY + timedelta(days=200))
    _assert_rooms_match_leases()

    # 生效 → 在租
    with travel_to(TODAY + timedelta(days=4)):
        client.get("/api/v1/rooms/board", headers=admin)
        _assert_rooms_match_leases()

        # 续约（未生效）→ 仍在租，不因为多了一份 pending 就变已预订
        client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": (TODAY + timedelta(days=500)).isoformat()})
        _assert_rooms_match_leases()

        # 退租 → 有未生效续约，转已预订
        client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={})
        _assert_rooms_match_leases()
        assert _room_status(room) == "booked"


def test_manual_room_status_survives_lease_changes(client, admin, base_data):
    """房东手工标记的维修中，不该因为状态机跑了一遍就被合同覆盖掉。"""
    room = base_data["room2"]
    assert client.put(f"/api/v1/rooms/{room}/status", headers=admin, json={"status": "repairing"}).status_code == 200

    with travel_to(TODAY + timedelta(days=1)):
        client.get("/api/v1/rooms/board", headers=admin)
    assert _room_status(room) == "repairing", "人工状态被合同派生覆盖了"


def test_sync_marker_is_not_a_business_setting(client, admin):
    """调度戳不属于业务参数：既不出现在系统设置里，也不能被接口改坏。"""
    config = client.get("/api/v1/config", headers=admin).json()["data"]
    assert "last_lease_sync" not in config
    r = client.put("/api/v1/config", headers=admin, json={"items": {"last_lease_sync": "1970-01-01"}})
    assert r.status_code == 400


def test_pending_lease_can_be_cancelled(client, admin, base_data):
    """误签的待生效合同可取消：押金单作废/退款、房间释放；这是此前的功能死路。"""
    from datetime import timedelta
    from conftest import TODAY

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY + timedelta(days=5)).isoformat(),
            "end_date": (TODAY + timedelta(days=370)).isoformat(),
            "rent_price": "1000", "deposit": "1000",
        },
    ).json()["data"]
    assert lease["status"] == "pending"

    r = client.post(f"/api/v1/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "terminated"

    bills = client.get("/api/v1/bills", headers=admin, params={"lease_id": lease["id"]}).json()["data"]["items"]
    assert all(b["status"] == "voided" for b in bills if b["type"] == "deposit"), "未收押金单应作废"
    room = next(rm for rm in client.get("/api/v1/rooms", headers=admin).json()["data"]["items"] if rm["id"] == base_data["room2"])
    assert room["status"] == "vacant", "取消后房间应释放"

    # 已生效合同不能走取消
    active = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000", "deposit": "0",
        },
    ).json()["data"]
    r = client.post(f"/api/v1/leases/{active['id']}/cancel", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "lease_not_pending"


def test_pending_lease_cancel_with_prepaid_deposit(client, admin, base_data):
    """已预收押金的待生效合同：取消时生成全额退款单，钱走正常退款流程。"""
    from datetime import timedelta
    from conftest import TODAY, bills_of, pay_off

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY + timedelta(days=5)).isoformat(),
            "end_date": (TODAY + timedelta(days=370)).isoformat(),
            "rent_price": "1000", "deposit": "800",
        },
    ).json()["data"]
    deposit = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit" and b["type_label"] == "押金")  # 房屋押金单；电费押金另有一张（ADR-0010）
    pay_off(client, admin, deposit["id"], "800")

    r = client.post(f"/api/v1/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    bills = bills_of(client, admin, lease["id"])
    refund = next(b for b in bills if b["type"] == "deposit_refund")
    assert refund["amount_due"] == 800.0 and refund["status"] == "unpaid", "应生成 800 元退款单"


def test_renew_is_idempotent(client, admin, base_data):
    """同一合同不能连续续约出多份并行新约（此前的双押金/双租金 bug）。"""
    from datetime import timedelta
    from conftest import TODAY

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=30)).isoformat(),
            "rent_price": "1000", "deposit": "0",
        },
    ).json()["data"]

    body = {"end_date": (lease["end_date"] and (TODAY + timedelta(days=400))).isoformat()}
    first = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json=body)
    assert first.status_code == 200, first.text
    second = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json=body)
    assert second.status_code == 400 and second.json()["error"] == "renew_duplicate"


def test_renewed_lease_settles_deposit_by_actual_receipt(client, admin, base_data):
    """续约断链：押金账单留在旧合同名下，新合同退租时押金必须按实收，不是按合同字段编。

    构造：旧合同收押金 1000，续约时显式 deposit=0。
    修复前新合同 deposit_paid 回退到字段 0——旧合同收的 1000 永久丢失，
    退租结算还会倒要租客补缴。
    """
    from datetime import timedelta

    from conftest import TODAY, bills_of, deposit_bill_of, pay_off

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=40)).isoformat(),
            "end_date": (TODAY - timedelta(days=1)).isoformat(),
            "rent_price": "1000", "deposit": "1000",
        },
    ).json()["data"]
    deposit = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, deposit["id"], "1000")

    r = client.post(
        f"/api/v1/leases/{lease['id']}/renew", headers=admin,
        json={"end_date": (TODAY + timedelta(days=300)).isoformat(), "deposit": "0"},
    )
    assert r.status_code == 200, r.text
    renewed = r.json()["data"]

    # 展示口径：押金是链上实收，不是字段 0
    detail = client.get(f"/api/v1/leases/{renewed['id']}", headers=admin).json()["data"]
    assert detail["deposit_paid"] == 1000.0, f"押金应为旧合同实收 1000，实际 {detail['deposit_paid']}"

    # 退租结算：押金按实收进结算；押金账单结转到接续合同，退款单与押金单同合同
    r = client.post(f"/api/v1/leases/{renewed['id']}/checkout", headers=admin, json={"compensation": "0"})
    assert r.status_code == 200, r.text
    settlement = r.json()["data"]
    assert settlement["deposit"] == 1000.0, f"结算押金应为实收 1000，实际 {settlement['deposit']}"
    assert settlement["refund"] > 0
    new_bills = bills_of(client, admin, renewed["id"])
    assert any(b["type"] == "deposit" for b in new_bills), "押金账单应结转到接续合同"

    inv = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c["samples"] for c in inv["checks"] if not c["ok"]}
    assert not broken, f"接续退租不应触发自检：{broken}"


def test_renewed_lease_closes_out_on_expiry(client, admin, base_data):
    """到期前续约：原合同到期次日应收口为 terminated，而不是挂在「到期待退租」。"""
    from datetime import timedelta
    from conftest import TODAY, travel_to

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=30)).isoformat(),
            "rent_price": "1000", "deposit": "0",
        },
    ).json()["data"]
    r = client.post(
        f"/api/v1/leases/{lease['id']}/renew", headers=admin,
        json={"end_date": (TODAY + timedelta(days=400)).isoformat()},
    )
    assert r.status_code == 200, r.text

    with travel_to(TODAY + timedelta(days=40)):
        client.get("/api/v1/leases", headers=admin)  # 触发状态机推进
        renewed = client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]
        assert renewed["status"] == "terminated", "有接续合同的到期合同应收口"
        assert renewed["checkout_date"] == lease["end_date"]
