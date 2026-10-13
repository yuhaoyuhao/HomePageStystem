"""水费按人计与水费记录（所有者 `services/water_fee`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date
from decimal import Decimal

from tests.lease_helpers import (
    _generate,
    _invariants_ok,
    _rent_bills,
    _room,
    _sign,
    _tenant,
    needs_frozen_today,
)

from app.core.database import SessionLocal
from app.models.models import WaterCharge

API = "/api/v1"


@needs_frozen_today
def test_monthly_bill_deleting_water_keeps_rent_bill(client, admin, base_data):
    """U-17 月付路径：综合单删掉水费后仍有租金，不会变成 0 元单。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-08-01", "2027-07-31")
    r = client.post("/api/v1/water-charges/batch", headers=admin,
                    json={"period": "2026-08", "items": [{"lease_id": lease["id"], "adults": 1}]})
    charge_id = r.json()["data"]["saved"][0]["id"]
    _generate(client, admin, "2026-08")
    bill = _rent_bills(client, admin, lease["id"])[0]
    assert bill["amount_due"] == 1015.0
    assert client.delete(f"/api/v1/water-charges/{charge_id}", headers=admin).status_code == 200
    after = client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1000.0 and after["status"] == "unpaid"
    db = SessionLocal()
    try:
        assert db.query(WaterCharge).count() == 0
    finally:
        db.close()


@needs_frozen_today
def test_water_update_during_bill_generation_lands_on_the_new_bill(client, admin, base_data):
    """出账进行中（已锁合同、读完水电金额，还没建单）时改已有的水费记录（1 人 15 → 2 人 30）：
    录入要等出账提交后再同步，承载单按 30 计。以前改记录不碰合同行（外键只在新增时检查父行），
    同步找不到承载单就返回，出账按旧金额 15 建单，差的 15 静默漏收。
    新增记录不受影响：插入时的外键检查本来就要等合同行锁（实测 data_lock_waits）。"""
    import threading
    import time

    from sqlalchemy.orm import sessionmaker

    from app.core.database import engine
    from app.domain.charges import Charges
    from app.models.models import Lease
    from app.services import locks, water_fee
    from app.services.bill_service import create_bill

    room = _room(client, admin, base_data, "Q109")
    a = _sign(client, admin, room, _tenant(client, admin, "出账并发"), "2026-08-01", "2027-07-31")
    r = client.post(f"{API}/water-charges/batch", headers=admin,
                    json={"period": "2026-09", "items": [{"lease_id": a["id"], "adults": 1}]})
    assert r.status_code == 200 and r.json()["data"]["errors"] == [], r.text

    generator = sessionmaker(bind=engine)()
    result = {}
    try:
        # 与实际出账相同的锁序：先锁房间，再锁合同、读出水电金额（此刻水费 15）。
        locks.lock_room(generator, room)
        lease = generator.query(Lease).filter(Lease.id == a["id"]).with_for_update().one()
        water = water_fee.utility_amounts(generator, [lease.id], "2026-09")[(lease.id, "water")]
        assert water == Decimal("15.00")

        def update_water():
            r = client.post(f"{API}/water-charges/batch", headers=admin,
                            json={"period": "2026-09", "items": [{"lease_id": a["id"], "adults": 2}]})
            result["status"], result["body"] = r.status_code, r.text

        worker = threading.Thread(target=update_water)
        worker.start()
        time.sleep(1.5)  # 改水费在出账读完金额之后、建单之前进来
        charges = Charges.single("rent", Decimal("1000"))
        charges.set("water", water)
        bill = create_bill(generator, lease, "rent", "2026-09", charges, date(2026, 9, 1), remark="月度账单")
        generator.flush()
        bill_id = bill.id
        generator.commit()
        worker.join(timeout=60)
    finally:
        generator.close()
    assert result.get("status") == 200 and '"errors":[]' in result["body"].replace(" ", ""), result
    bill = client.get(f"{API}/bills/{bill_id}", headers=admin).json()["data"]
    assert bill["detail"].get("water") == 30.0, bill
    _invariants_ok(client, admin)
