"""抄表页同时提交电费与水费：水费请求不能把刚同步进账单的电费覆盖掉。

事故（SC-16 的 10 月账单）：抄表页用 Promise.allSettled 并发发出 `/meter-readings/batch` 与
`/water-charges/batch`。MySQL 默认 REPEATABLE READ：水费请求在读到租约时就固定了快照，等电费
请求提交后才拿到账单行锁，再读水电金额读的仍是**快照**（用的是应用同款 engine，隔离级别就在 `core/database.py`）——看不到刚提交的电费读数，于是把
`electric` 行算成 0 写回，电费被静默覆盖（读数在、账单里没有）。

锁了账单行却读旧快照，是「加锁读 + 快照读」混用的经典丢失更新；修在 engine 的隔离级别：READ COMMITTED，
拿到锁之后的读看得见别人刚提交的数据。
"""
from decimal import Decimal

from conftest import CUR_MONTH_STR, PREV_MONTH, TODAY, bills_of
from sqlalchemy.orm import sessionmaker

from app.core.database import engine
from app.models.models import Lease
from app.services import utility_billing

API = "/api/v1"


def test_water_sync_with_stale_snapshot_keeps_committed_electric(client, admin, base_data):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": PREV_MONTH.replace(day=1).isoformat(),
        "end_date": (TODAY.replace(year=TODAY.year + 1)).isoformat(),
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
        "payment_cycle": "monthly", "payment_day": 1,
        "initial_electric_reading": "100",
    })
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    assert r.status_code == 200, r.text

    # 水费请求：先读租约，固定它的事务快照（相当于请求刚开始处理）
    water_session = sessionmaker(bind=engine)()
    try:
        lease = water_session.get(Lease, lease_id)
        assert lease is not None

        # 电费请求在水费请求拿到锁之前提交：读数 180（用量 80 度）同步进账单
        r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
            "period": CUR_MONTH_STR,
            "items": [{"room_id": base_data["room1"], "meter_type": "electric",
                       "reading": "180", "reading_date": TODAY.isoformat()}],
        })
        assert r.status_code == 200 and r.json()["data"]["errors"] == [], r.text

        utility_billing.save_water(water_session, lease, CUR_MONTH_STR, adults=1)
        water_session.commit()
    finally:
        water_session.close()

    bill = next(b for b in bills_of(client, admin, lease_id) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    lines = {line["code"]: Decimal(str(line["amount"])) for line in bill["charge_lines"]}
    assert lines["water"] == Decimal("15.00")
    assert lines.get("electric") == Decimal("96.00"), f"电费被水费同步覆盖了：{lines}"  # 80 度 × 1.20
