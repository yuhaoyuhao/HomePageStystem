"""水电写入并发回归。

这些用例故意在真实 MySQL 上让两个事务竞争同一房间。只靠 SQLite 或同一
Session 无法复现行锁、唯一键和 READ COMMITTED 的交互。
"""
from datetime import date
from decimal import Decimal
import threading

import pytest

from conftest import CUR_MONTH_STR, TODAY, month_str

from app.core.database import SessionLocal
from app.models.models import Bill, MeterReading, WaterCharge
from app.services import utility_billing


API = "/api/v1"


def _lease(client, admin, room_id, tenant_id, *, start="2026-08-01", end="2027-07-31", initial="100"):
    response = client.post(
        f"{API}/leases",
        headers=admin,
        json={
            "room_id": room_id,
            "tenant_id": tenant_id,
            "start_date": start,
            "end_date": end,
            "rent_price": "1000",
            "deposit": "0",
            "electric_deposit": "0",
            "payment_cycle": "monthly",
            "payment_day": 1,
            "initial_electric_reading": initial,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _reading(client, admin, room_id, period, value, when, lease_id=None):
    payload = {
        "room_id": room_id,
        "meter_type": "electric",
        "reading": str(value),
        "billing_month": period,
        "reading_date": when.isoformat(),
    }
    if lease_id is not None:
        payload["lease_id"] = lease_id
    response = client.post(f"{API}/meter-readings", headers=admin, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _thread_sessions():
    """每个线程独立 Session；不要在线程间共享 TestClient 的数据库 Session。"""
    return SessionLocal()


def test_adjacent_meter_updates_are_serialized_by_room_lock(client, admin, base_data, monkeypatch):
    """修改相邻月份时，后一个事务必须等前一个级联完成。"""
    _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    september = _reading(client, admin, base_data["room1"], CUR_MONTH_STR, 200, TODAY)
    october_period = month_str(1)
    october_day = date.fromisoformat(f"{october_period}-20")
    october = _reading(client, admin, base_data["room1"], october_period, 300, october_day)

    original_sync = utility_billing._sync_carrier
    first_entered = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()
    state_lock = threading.Lock()
    first_thread = {"id": None}
    errors = []

    def gated_sync(db, room_id, period, lease_id, subject="读数", **kwargs):
        thread_id = threading.get_ident()
        with state_lock:
            if first_thread["id"] is None:
                first_thread["id"] = thread_id
                first_entered.set()
            elif thread_id != first_thread["id"]:
                second_entered.set()
        if thread_id == first_thread["id"] and not release_first.is_set():
            assert release_first.wait(5), "首个抄表事务未被释放"
        return original_sync(db, room_id, period, lease_id, subject, **kwargs)

    monkeypatch.setattr(utility_billing, "_sync_carrier", gated_sync)

    def update(reading_id, value):
        db = _thread_sessions()
        try:
            record = db.get(MeterReading, reading_id)
            utility_billing.update_reading(db, record, Decimal(value))
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            errors.append(exc)
        finally:
            db.close()

    first = threading.Thread(target=update, args=(september["id"], "250"))
    second = threading.Thread(target=update, args=(october["id"], "350"))
    first.start()
    assert first_entered.wait(5), "首个抄表事务没有进入同步阶段"
    second.start()
    # 正确实现持有房间锁时，第二个事务还没有改写相邻读数；旧实现会在这里进入同步。
    assert not second_entered.wait(0.5), "第二个抄表事务越过了房间锁"
    release_first.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert not first.is_alive() and not second.is_alive(), "并发抄表线程未结束"
    assert not errors, errors

    db = _thread_sessions()
    try:
        current = db.get(MeterReading, september["id"])
        following = db.get(MeterReading, october["id"])
        assert following.previous_reading == Decimal("250.00")
        assert following.usage_amount == Decimal("100.00")
        assert following.amount == Decimal("120.00")  # (350 - 250) × 1.20
        assert current.reading == Decimal("250.00")
    finally:
        db.close()


def test_concurrent_first_meter_reading_returns_duplicate_instead_of_500(client, admin, base_data):
    """同段首次抄表的唯一键竞态由业务层转换成一个成功、一个 400。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    barrier = threading.Barrier(2)
    responses = []

    def post_reading():
        barrier.wait(timeout=5)
        responses.append(
            client.post(
                f"{API}/meter-readings",
                headers=admin,
                json={
                    "room_id": base_data["room1"],
                    "meter_type": "electric",
                    "reading": "200",
                    "billing_month": CUR_MONTH_STR,
                    "reading_date": TODAY.isoformat(),
                    "lease_id": lease["id"],
                },
            )
        )

    threads = [threading.Thread(target=post_reading) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert len(responses) == 2
    assert sorted(response.status_code for response in responses) == [200, 400]
    db = _thread_sessions()
    try:
        rows = db.query(MeterReading).filter(
            MeterReading.room_id == base_data["room1"],
            MeterReading.billing_month == CUR_MONTH_STR,
            MeterReading.lease_id == lease["id"],
        ).all()
        assert len(rows) == 1
        assert rows[0].amount == Decimal("120.00")  # (200 - 100) × 1.20
    finally:
        db.close()


def test_concurrent_first_water_charge_upserts_one_record_without_500(client, admin, base_data):
    """同合同同账期首次水费录入在房间锁内收敛为一条 30 元记录。"""
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    response = client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    assert response.status_code == 200, response.text

    barrier = threading.Barrier(2)
    responses = []

    def post_water():
        barrier.wait(timeout=5)
        responses.append(
            client.post(
                f"{API}/water-charges/batch",
                headers=admin,
                json={"period": CUR_MONTH_STR, "items": [{"lease_id": lease["id"], "adults": 2}]},
            )
        )

    threads = [threading.Thread(target=post_water) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert len(responses) == 2
    assert all(response.status_code == 200 for response in responses), [r.text for r in responses]
    db = _thread_sessions()
    try:
        charges = db.query(WaterCharge).filter(
            WaterCharge.lease_id == lease["id"], WaterCharge.billing_month == CUR_MONTH_STR
        ).all()
        assert len(charges) == 1
        assert charges[0].amount == Decimal("30.00")
        bill = db.query(Bill).filter(
            Bill.lease_id == lease["id"], Bill.type == "rent", Bill.period == CUR_MONTH_STR,
            Bill.status != "voided",
        ).one()
        assert bill.detail["water"] == 30.0
    finally:
        db.close()


def test_meter_batch_resolves_auto_segments_before_duplicate_check(client, admin, base_data):
    """同月换租的两个自动归属读数可在同一批提交。"""
    first = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    checkout = client.post(
        f"{API}/leases/{first['id']}/checkout",
        headers=admin,
        json={"checkout_date": "2026-09-10", "compensation": "0"},
    )
    assert checkout.status_code == 200, checkout.text

    second_tenant = client.post(
        f"{API}/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}
    ).json()["data"]["id"]
    second = _lease(
        client,
        admin,
        base_data["room1"],
        second_tenant,
        start="2026-09-10",
        end="2027-09-09",
        initial=None,
    )

    response = client.post(
        f"{API}/meter-readings/batch",
        headers=admin,
        json={
            "period": CUR_MONTH_STR,
            "items": [
                {"room_id": base_data["room1"], "meter_type": "electric", "reading": "110", "reading_date": "2026-09-09"},
                {"room_id": base_data["room1"], "meter_type": "electric", "reading": "130", "reading_date": "2026-09-29"},
            ],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["errors"] == [], response.text

    db = _thread_sessions()
    try:
        rows = db.query(MeterReading).filter(
            MeterReading.room_id == base_data["room1"], MeterReading.billing_month == CUR_MONTH_STR
        ).all()
        by_lease = {row.lease_id: row for row in rows}
        assert by_lease[first["id"]].amount == Decimal("12.00")
        assert by_lease[second["id"]].amount == Decimal("24.00")
    finally:
        db.close()


@pytest.mark.parametrize("kind", ["meter", "water"])
def test_inverse_room_order_batches_are_serialized(client, admin, base_data, kind):
    """两批按相反房间顺序提交时，路由级合同写锁避免 Room 锁互等。"""
    first = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    second_tenant = client.post(
        f"{API}/tenants", headers=admin, json={"name": "王五", "phone": "13800000003"}
    ).json()["data"]["id"]
    second = _lease(client, admin, base_data["room2"], second_tenant)
    generated = client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    assert generated.status_code == 200, generated.text

    if kind == "meter":
        url = f"{API}/meter-readings/batch"
        first_payload = {
            "period": CUR_MONTH_STR,
            "items": [
                {"room_id": base_data["room1"], "meter_type": "electric", "reading": "200", "reading_date": TODAY.isoformat()},
                {"room_id": base_data["room2"], "meter_type": "electric", "reading": "300", "reading_date": TODAY.isoformat()},
            ],
        }
        second_payload = {
            "period": CUR_MONTH_STR,
            "items": [
                {"room_id": base_data["room2"], "meter_type": "electric", "reading": "300", "reading_date": TODAY.isoformat()},
                {"room_id": base_data["room1"], "meter_type": "electric", "reading": "200", "reading_date": TODAY.isoformat()},
            ],
        }
    else:
        url = f"{API}/water-charges/batch"
        first_payload = {
            "period": CUR_MONTH_STR,
            "items": [
                {"lease_id": first["id"], "adults": 2},
                {"lease_id": second["id"], "adults": 3},
            ],
        }
        second_payload = {
            "period": CUR_MONTH_STR,
            "items": [
                {"lease_id": second["id"], "adults": 3},
                {"lease_id": first["id"], "adults": 2},
            ],
        }

    barrier = threading.Barrier(2)
    responses = []

    def submit(payload):
        barrier.wait(timeout=5)
        responses.append(client.post(url, headers=admin, json=payload))

    threads = [
        threading.Thread(target=submit, args=(first_payload,)),
        threading.Thread(target=submit, args=(second_payload,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert len(responses) == 2
    assert all(response.status_code == 200 for response in responses), [r.text for r in responses]
    db = _thread_sessions()
    try:
        if kind == "meter":
            rows = db.query(MeterReading).filter(
                MeterReading.billing_month == CUR_MONTH_STR,
                MeterReading.meter_type == "electric",
                MeterReading.lease_id.in_([first["id"], second["id"]]),
            ).all()
            by_lease = {row.lease_id: row for row in rows}
            assert len(by_lease) == 2
            assert by_lease[first["id"]].amount == Decimal("120.00")
            assert by_lease[second["id"]].amount == Decimal("240.00")
        else:
            rows = db.query(WaterCharge).filter(
                WaterCharge.billing_month == CUR_MONTH_STR,
                WaterCharge.lease_id.in_([first["id"], second["id"]]),
            ).all()
            by_lease = {row.lease_id: row for row in rows}
            assert len(by_lease) == 2
            assert by_lease[first["id"]].amount == Decimal("30.00")
            assert by_lease[second["id"]].amount == Decimal("45.00")
    finally:
        db.close()


@pytest.mark.parametrize("kind", ["water", "electric"])
def test_payment_committed_before_utility_sync_rejects_late_charge(client, admin, base_data, monkeypatch, kind):
    """校验时尚未支付，水电写入后、同步前已收齐。该行必须回滚，不能让费用脱离账单。"""
    from app.services import payment_service

    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"])
    response = client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    assert response.status_code == 200
    with SessionLocal() as db:
        bill = db.query(Bill).filter_by(lease_id=lease["id"], period=CUR_MONTH_STR, type="rent").one()
        bill_id, due = bill.id, bill.amount_due

    sync = utility_billing._sync_carrier

    def pay_then_sync(*args, **kwargs):
        with SessionLocal() as payer:
            payment_service.receive(payer, bill_id=bill_id, amount=due, pay_method="cash",
                                    paid_at=None, operator_id=1, idempotency_key=None)
        return sync(*args, **kwargs)

    monkeypatch.setattr(utility_billing, "_sync_carrier", pay_then_sync)
    if kind == "water":
        endpoint, model = "water-charges", WaterCharge
        item = dict(lease_id=lease["id"], adults=2)
    else:
        endpoint, model = "meter-readings", MeterReading
        item = dict(lease_id=lease["id"], room_id=base_data["room1"], meter_type="electric",
                    reading=160, reading_date=TODAY.isoformat())
    res = client.post(f"{API}/{endpoint}/batch", headers=admin, json={"period": CUR_MONTH_STR, "items": [item]})
    assert res.status_code == 200, res.text
    assert "已结清" in str(res.json()["data"]["errors"])
    with SessionLocal() as db:
        assert db.get(Bill, bill_id).status == "paid"
        assert not db.query(model).filter_by(lease_id=lease["id"], billing_month=CUR_MONTH_STR).count()


def test_paid_period_still_allows_first_baseline_and_zero_water(client, admin, base_data):
    from conftest import bills_of, pay_off

    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], initial=None)
    assert client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}).status_code == 200
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    pay_off(client, admin, bill["id"], bill["amount_due"])
    reading = _reading(client, admin, base_data["room1"], CUR_MONTH_STR, 160, TODAY, lease["id"])
    assert reading["amount"] is None
    response = client.post(f"{API}/water-charges/batch", headers=admin, json={
        "period": CUR_MONTH_STR, "items": [dict(lease_id=lease["id"], amount="0.00")],
    })
    assert response.status_code == 200 and not response.json()["data"]["errors"]
    assert response.json()["data"]["saved"][0]["amount"] == 0
