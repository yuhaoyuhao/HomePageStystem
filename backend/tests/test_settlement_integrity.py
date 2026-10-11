"""续约链资金只能结算一次，结算与并发收款、审计日志保持一致。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Event

import pytest
from sqlalchemy import event

from conftest import bills_of, deposit_bill_of, pay_off, travel_to
from app.core.database import SessionLocal, engine
from app.models.models import Bill, Lease, OperationLog, PaymentRecord
from app.services import deposit_settlement, payment_service

API = "/api/v1"


@pytest.fixture(autouse=True)
def fixed_business_day(client):
    with travel_to(date(2026, 9, 29)):
        yield


def sign(client, headers, base_data, start, end, deposit="1000"):
    r = client.post(f"{API}/leases", headers=headers, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": start, "end_date": end, "rent_price": "1000",
        "deposit": deposit, "electric_deposit": "0", "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def generate(client, headers, period):
    r = client.post(f"{API}/bills/generate", headers=headers, json={"period": period})
    assert r.status_code == 200, r.text


def rent_bill(client, headers, lease_id, period):
    return next(b for b in bills_of(client, headers, lease_id)
                if b["type"] == "rent" and b["period"] == period and b["status"] != "voided")


def renew(client, headers, lease, deposit="1000"):
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=headers,
                    json={"end_date": "2027-09-30", "deposit": deposit})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_checkout_waits_for_predecessor_payment_before_calculating(client, admin, base_data):
    old = sign(client, admin, base_data, "2026-08-01", "2026-08-31")
    pay_off(client, admin, deposit_bill_of(client, admin, old["id"])["id"], "1000")
    generate(client, admin, "2026-08")
    previous = rent_bill(client, admin, old["id"], "2026-08")
    new = renew(client, admin, old)
    generate(client, admin, "2026-09")
    pay_off(client, admin, rent_bill(client, admin, new["id"], "2026-09")["id"], "1000")
    chain_lock = Event()

    def observe_chain_lock(conn, cursor, statement, parameters, context, executemany):
        # 观察覆盖整条链的数据库锁请求：旧实现到 pending_overpaid 才取这把锁，
        # 新实现必须在读欠缴前取锁。付款提交时间固定，不依赖 sleep 或线程速度。
        if "FOR UPDATE" in statement and "bill.lease_id IN" in statement:
            chain_lock.set()

    payment = SessionLocal()
    pool = ThreadPoolExecutor(max_workers=1)
    event.listen(engine, "before_cursor_execute", observe_chain_lock)
    try:
        payment_service.register_payment(
            payment, bill_id=previous["id"], amount=Decimal("1000"), pay_method="cash",
            paid_at=None, operator_id=1, direction="in", idempotency_key="predecessor-race",
            commit=False, client=True,
        )
        future = pool.submit(client.post, f"{API}/leases/{new['id']}/checkout", headers=admin,
                             json={"checkout_date": "2026-09-29", "compensation": "0"})
        assert chain_lock.wait(10), "退租没有请求锁定续约链账单"
        payment.commit()
        response = future.result(timeout=20)
    finally:
        payment.rollback()
        payment.close()
        pool.shutdown(wait=True)
        event.remove(engine, "before_cursor_execute", observe_chain_lock)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["refund"] == 1033.33, response.json()
    with SessionLocal() as db:
        bill = db.get(Bill, previous["id"])
        flows = db.query(PaymentRecord).filter(PaymentRecord.bill_id == bill.id).all()
        assert bill.amount_received == sum((p.amount for p in flows), Decimal("0")) == Decimal("1000")


@pytest.mark.parametrize("settlement", ["refund_pending", "refund_paid", "offset_only"])
def test_successor_never_reuses_settled_overpayment(client, admin, base_data, settlement):
    deposit = "0" if settlement == "offset_only" else "1000"
    old = sign(client, admin, base_data, "2026-09-01", "2026-09-30", deposit)
    if deposit != "0":
        pay_off(client, admin, deposit_bill_of(client, admin, old["id"])["id"], deposit)
    generate(client, admin, "2026-09")
    old_rent = rent_bill(client, admin, old["id"], "2026-09")
    pay_off(client, admin, old_rent["id"], "1000")
    if settlement == "offset_only":
        r = client.post(f"{API}/bills", headers=admin, json={
            "lease_id": old["id"], "type": "other", "amount_due": "100",
            "period": "2026-09", "due_date": "2026-09-29",
        })
        assert r.status_code == 200, r.text
    new = renew(client, admin, old, deposit)
    r = client.post(f"{API}/leases/{old['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    if settlement == "refund_paid":
        refund = next(b for b in bills_of(client, admin, old["id"]) if b["type"] == "deposit_refund")
        r = client.post(f"{API}/bills/{refund['id']}/refund", headers=admin, json={"pay_method": "cash"})
        assert r.status_code == 200, r.text
    # 已结算多缴仍留在来源单上供追溯，不能靠抹掉历史金额来防重。
    assert client.get(f"{API}/bills/{old_rent['id']}", headers=admin).json()["data"]["detail"]["overpaid_out"] == 33.33
    with travel_to(date(2026, 10, 2)):
        generate(client, admin, "2026-10")
        pay_off(client, admin, rent_bill(client, admin, new["id"], "2026-10")["id"], "1000")
        r = client.post(f"{API}/leases/{new['id']}/checkout", headers=admin, json={"checkout_date": "2026-10-02"})
    assert r.status_code == 200, r.text
    result = r.json()["data"]
    assert result["overpaid"] == 935.48, result  # 1000 - HALF_UP(1000 * 2 / 31)
    assert result["refund"] == (868.81 if settlement == "offset_only" else 935.48), result


@pytest.mark.parametrize("increase", [False, True])
def test_legacy_deposit_is_consumed_before_successor_inherits(client, admin, base_data, increase):
    old = sign(client, admin, base_data, "2026-09-01", "2026-09-30")
    with SessionLocal() as db:
        db.query(Bill).filter(Bill.lease_id == old["id"], Bill.type == "deposit").delete()
        db.commit()
    generate(client, admin, "2026-09")
    pay_off(client, admin, rent_bill(client, admin, old["id"], "2026-09")["id"], "966.67")
    new = renew(client, admin, old, "1500" if increase else "1000")
    if increase:
        pay_off(client, admin, deposit_bill_of(client, admin, new["id"])["id"], "500")
    r = client.post(f"{API}/leases/{old['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-29"})
    assert r.status_code == 200 and r.json()["data"]["refund"] == 1000.0, r.text
    detail = client.get(f"{API}/leases/{new['id']}", headers=admin).json()["data"]
    assert detail["deposit_paid"] == (500.0 if increase else 0.0), detail
    with travel_to(date(2026, 10, 2)):
        generate(client, admin, "2026-10")
        pay_off(client, admin, rent_bill(client, admin, new["id"], "2026-10")["id"], "1000")
        r = client.post(f"{API}/leases/{new['id']}/checkout", headers=admin, json={"checkout_date": "2026-10-02"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["refund"] == (1435.48 if increase else 935.48), r.json()


def test_legacy_house_and_electric_share_one_consumption_pool():
    a, b = Lease(id=1, deposit=Decimal("1000")), Lease(id=2, deposit=Decimal("1000"))
    idx = deposit_settlement.DepositIndex(
        {1: {"electric_deposit": Decimal("300")}}, {1: Decimal("500")}, {1}, {2: 1}, {1: a, 2: b},
    )
    assert idx.breakdown(b) == {"deposit": Decimal("500"), "electric_deposit": Decimal("300")}


def test_legacy_deposit_survives_reduction_then_new_difference_bill():
    a = Lease(id=1, deposit=Decimal("1000"))
    b = Lease(id=2, deposit=Decimal("0"))
    c = Lease(id=3, deposit=Decimal("500"))
    idx = deposit_settlement.DepositIndex(
        {3: {"deposit": Decimal("500")}}, {}, set(), {2: 1, 3: 2}, {1: a, 2: b, 3: c},
        house_due_by_lease={3: Decimal("500")},
    )
    # 下调约定不自动退押金；老押金 1000 加后来实际补收 500，不能只看到最后的合同字段。
    assert idx.held(c) == Decimal("1500")


def test_carried_partially_paid_deposit_does_not_become_legacy_money(client, admin, base_data):
    old = sign(client, admin, base_data, "2026-08-01", "2026-08-31")
    pay_off(client, admin, deposit_bill_of(client, admin, old["id"])["id"], "500")
    new = renew(client, admin, old)
    generate(client, admin, "2026-09")
    pay_off(client, admin, rent_bill(client, admin, new["id"], "2026-09")["id"], "966.67")
    r = client.post(f"{API}/leases/{new['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-29"})
    assert r.status_code == 200 and r.json()["data"]["deposit"] == 500.0, r.text
    # 结转后原合同名下无押金单；部分收款单在退租时应收降到 500，不能把差额伪造为老押金。
    detail = client.get(f"{API}/leases/{new['id']}", headers=admin).json()["data"]
    assert detail["deposit_paid"] == 500.0, detail


@pytest.mark.parametrize("action", ["checkout", "renew", "cancel"])
def test_lease_money_and_audit_commit_together(client, admin, base_data, monkeypatch, action):
    from app.api.v1 import leases

    start = "2026-10-01" if action == "cancel" else "2026-09-01"
    old = sign(client, admin, base_data, start, "2027-08-31")
    pay_off(client, admin, deposit_bill_of(client, admin, old["id"])["id"], "1000")
    with SessionLocal() as db:
        before_bills = db.query(Bill).count()
        before_flows = db.query(PaymentRecord).count()
        before_logs = db.query(OperationLog).count()

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit fault injection")

    monkeypatch.setattr(leases, "log_op", fail_audit)
    body = {"end_date": "2028-08-31", "deposit": "1500"} if action == "renew" else {}
    r = client.post(f"{API}/leases/{old['id']}/{action}", headers=admin, json=body)
    assert r.status_code == 500
    with SessionLocal() as db:
        assert db.get(Lease, old["id"]).status != "terminated"
        assert db.query(Lease).count() == 1
        assert db.query(Bill).count() == before_bills
        assert db.query(PaymentRecord).count() == before_flows
        assert db.query(OperationLog).count() == before_logs
