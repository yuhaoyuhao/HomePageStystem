"""显式运行的 MySQL 接口基准（沿用 conftest 重建测试库，勿指向业务库）。

在 backend 下运行 TEST_TODAY=2026-09-29 LOG_LEVEL=WARNING ../.venv/bin/python -m pytest -qs tests/benchmark_performance.py
每项预热一次，统计接下来五次 TestClient 请求的中位数，含鉴权和序列化。
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from statistics import median
from time import perf_counter

from sqlalchemy import event
from sqlalchemy.engine import Engine

from conftest import TODAY, month_str
from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.domain.charges import Charges
from app.models.models import Bill, Courtyard, Lease, MeterReading, PaymentRecord, Room, Tenant, WaterCharge
from app.services import invariants
from app.services.income import payment_allocation

ROOMS = 1000
MONTHS = 36


def _seed():
    ids = range(1, ROOMS + 1)
    first = date.fromisoformat(month_str(1 - MONTHS) + "-01")
    template = Bill(type="rent")
    Charges.single("rent", 1200).set("water", 15).set("electric", 150).apply_to(template)
    due = template.amount_due
    allocation = payment_allocation(template, due)
    with engine.begin() as conn:
        def add(model, rows):
            conn.execute(model.__table__.insert(), list(rows))

        add(Courtyard, (dict(id=i, name=f"院落{i}", address="测试路") for i in range(1, 21)))
        add(Room, (dict(id=i, courtyard_id=(i - 1) // 50 + 1, room_no=f"{i:04d}",
                        status="rented", rent_price=1200, created_at=first) for i in ids))
        add(Tenant, (dict(id=i, name=f"租客{i}", phone=f"138{i:08d}") for i in ids))
        add(Lease, (dict(id=i, room_id=i, tenant_id=i, lease_no=f"HT{i}", status="active",
                         start_date=first, end_date=date(2028, 12, 31), rent_price=1200) for i in ids))
        add(MeterReading, (dict(room_id=i, meter_type="electric", reading=0, unit_price=1.5,
                                billing_month=month_str(-MONTHS), reading_date=first - timedelta(days=1))
                           for i in ids))
        for n in range(MONTHS):
            period = month_str(n + 1 - MONTHS)
            day = date.fromisoformat(period + "-01")
            paid = ROOMS if n < MONTHS - 1 else ROOMS - 100
            add(MeterReading, (dict(room_id=i, lease_id=i, meter_type="electric", billing_month=period,
                                    reading_date=day, reading=(n+1)*100, previous_reading=n*100, usage_amount=100,
                                    amount=150, unit_price=1.5) for i in ids))
            add(WaterCharge, (dict(room_id=i, lease_id=i, billing_month=period, amount=15) for i in ids))
            add(Bill, (dict(id=n*ROOMS+i, room_id=i, lease_id=i, bill_no=f"B{n}-{i}", type="rent",
                            period=period, due_date=day, detail=template.detail, amount_due=due,
                            amount_received=due if i <= paid else 0, status="paid" if i <= paid else "unpaid",
                            paid_at=day if i <= paid else None) for i in ids))
            add(PaymentRecord, (dict(bill_id=n*ROOMS+i, amount=due, paid_at=day, pay_method="cash",
                                     income_allocation=allocation) for i in range(1, paid+1)))


def _measure(label, request):
    times, counts = [], []

    def count(*args):
        counts[-1] += 1

    event.listen(Engine, "before_cursor_execute", count)
    try:
        for i in range(6):
            counts.append(0)
            start = perf_counter()
            response = request(i)
            times.append((perf_counter() - start) * 1000)
            assert response.status_code == 200, response.text[:300]
            payload = response.json()["data"]
            if "/batch" in label:
                expected = int(label.split()[-1])
                assert not payload["errors"]
                if "saved" in payload:
                    assert len(payload["saved"]) == expected
                else:
                    updated = 1 if "mixed" in label else 0
                    assert (payload["created"], payload["updated"]) == (expected - updated, updated)
            if label == "bills/generate":
                assert payload["created_count"] == ROOMS
            if label.startswith("meter-readings/sheet"):
                assert len(payload) == ROOMS and payload[0]["electric"]["previous_reading"] in (3500, 3600)
            if label.startswith("dashboard/stats"):
                assert payload["integrity"]["ok"]
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    print(f"{label:48s} {median(times[1:]):8.1f} ms  SQL {median(counts[1:]):4d}  "
          f"{len(response.content):8d} bytes  {[round(t, 1) for t in times[1:]]}", flush=True)


def test_api_performance(client, admin, monkeypatch):
    assert TODAY == date(2026, 9, 29)
    _seed()
    client.headers.update(admin)
    api = "/api/v1/"
    for path in (
        "courtyards", "rooms", "rooms/board", "rooms/1/detail", "tenants", "leases", "bills",
        "bills?period=2026-09", "repairs", "dashboard/monthly-tasks",
        "meter-readings/sheet?period=2026-09", "meter-readings/sheet?period=2026-10",
        "reports/deposit", "reports/cost", "reports/occupancy", "reports/vacancy",
        "reports/income", "reports/income?months=36", "dashboard/stats",
    ):
        _measure(path, lambda i: client.get(api + path))
    monkeypatch.setattr(settings, "INTEGRITY_CACHE_SECONDS", 60)
    _measure("dashboard/stats (cached integrity)", lambda i: client.get(api + "dashboard/stats"))
    # 同一进程 10 人同时打开工作台，计整组完成时间。每组前主动失效，验证不会排队重复自检。
    def burst(_):
        with SessionLocal() as db:
            invariants.forget_summary(db)
        responses = list(pool.map(lambda _: client.get(api + "dashboard/stats"), range(10)))
        for response in responses:
            assert response.status_code == 200 and response.json()["data"]["integrity"]["ok"]
        return responses[-1]

    with ThreadPoolExecutor(max_workers=10) as pool:
        _measure("dashboard/stats (10 concurrent, cold)", burst)
    _measure("bills/pay", lambda i: client.post(api + f"bills/{MONTHS*ROOMS-i}/pay",
                                               json={"amount": "1365", "pay_method": "cash"}))
    _measure("bills/generate", lambda i: client.post(api + "bills/generate", json={"period": month_str(i+1)}))

    # 每次请求写入新月份，预热也不复用，避免测成修改旧记录。
    def water(i):
        items = [dict(lease_id=j, adults=2) for j in range(1, size + 1)]
        return client.post(api + "water-charges/batch", json={"period": month_str(offset+i), "items": items})
    def electric(i):
        period = month_str(offset+i)
        items = [dict(lease_id=j, room_id=j, reading=3600+(offset+i)*10, meter_type="electric",
                      reading_date=period+"-10") for j in range(1, size + 1)]
        return client.post(api + "meter-readings/batch", json={"period": period, "items": items})
    for size, offset in ((50, 7), (ROOMS, 13)):
        _measure(f"water-charges/batch {size}", water)
        _measure(f"meter-readings/batch {size}", electric)

    # 混合录入：一户已有当月记录，其余 49 户首次追加。准备数据不计入耗时。
    size, offset = 50, 19
    for i in range(6):
        period = month_str(offset+i)
        for endpoint, item in (
            ("water-charges", dict(lease_id=1, amount=22)),
            ("meter-readings", dict(room_id=1, lease_id=1, meter_type="electric",
                                    reading=3600+(offset+i)*10-1, reading_date=period+"-10")),
        ):
            res = client.post(api + endpoint + "/batch", json={"period": period, "items": [item]})
            assert res.status_code == 200 and not res.json()["data"]["errors"]
    _measure("water-charges/batch mixed 50", water)
    _measure("meter-readings/batch mixed 50", electric)
