"""收款 / 退款入账：幂等键、paid_at 规则、行锁（所有者 `services/payment_service`，ADR-0007）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import os
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from conftest import bills_of, deposit_bill_of, pay_off, TODAY, travel_to
from tests.lease_helpers import needs_frozen_today

from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.main import app
from app.models.models import Bill

API = "/api/v1"
DB_URL = os.environ["DATABASE_URL"]
_ENGINES = []
DAY = date(2026, 9, 29)


def pay(client, h, bill_id, amount, **kw):
    body = {"amount": str(amount), "pay_method": "cash", **kw}
    return client.post(f"{API}/bills/{bill_id}/pay", headers=h, json=body)


def sign(client, h, room, tenant, start="2026-09-01", end="2027-08-31", rent="1000", deposit="0", **kw):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0",
    }
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def generate(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text


def invariants_ok(client, h):
    data = client.get(f"{API}/system/invariants", headers=h).json()["data"]
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"], bad


def rent_bill(client, h, lease_id, period):
    for b in bills_of(client, h, lease_id):
        if b["type"] == "rent" and b["period"] == period and b["status"] != "voided":
            return b
    raise AssertionError(f"没有 {period} 的租金单")


def bill(client, h, bill_id):
    return client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]


def _checkout_with_refund(client, h, base_data, deposit="2000"):
    """8/1 起租、押金已收；不出 9 月账，9/29 退租：结算单 966.67 由押金抵扣，应退 deposit − 966.67。"""
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01", deposit=deposit)
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], deposit)
    generate(client, h, "2026-08")
    pay(client, h, rent_bill(client, h, lease, "2026-08")["id"], "1000")
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-29"})
    assert r.status_code == 200, r.text
    refund = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit_refund")
    return lease, refund


def _checkout(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


def _lease_g3(client, h, room, tenant, *, start="2026-09-01", end="2027-08-31", rent="1000", deposit="1000",
           pay_deposit=True, **extra) -> dict:
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0", "payment_day": 1, **extra,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


def _one(client, h, lease_id, type_, period=None) -> dict:
    found = [b for b in bills_of(client, h, lease_id)
             if b["type"] == type_ and (period is None or b["period"] == period) and b["status"] != "voided"]
    assert len(found) == 1, found
    return found[0]


def _sign(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _session():
    eng = create_engine(DB_URL, pool_pre_ping=True)
    _ENGINES.append(eng)
    return sessionmaker(bind=eng)()


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease_a2(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": str(start), "end_date": str(end),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    }
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


@pytest.fixture()
def frozen_day_0929(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def _rent(client, h, lease_id, period=None, live=True):
    return [
        b for b in bills_of(client, h, lease_id)
        if b["type"] == "rent" and (period is None or b["period"] == period) and (not live or b["status"] != "voided")
    ]


@needs_frozen_today
def test_empty_idempotency_key_is_treated_as_no_key(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    for _ in range(2):
        r = pay(client, h, b["id"], "2.00", idempotency_key="")
        assert r.status_code == 200, r.text
    r = pay(client, h, b["id"], "2.00", idempotency_key="   ")
    assert r.status_code == 200, r.text
    assert bill(client, h, b["id"])["amount_received"] == 6


@needs_frozen_today
def test_reserved_idempotency_prefix_is_rejected(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], deposit="1000")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    for key in (f"dep-offset:{lease}:{b['id']}", "ovp-offset:1:2", "DEP-OFFSET:x", "  ovp-offset:y"):
        r = pay(client, h, b["id"], "100", idempotency_key=key)
        assert r.status_code == 400, key
        assert r.json()["error"] == "idempotency_key_reserved"
    assert bill(client, h, b["id"])["amount_received"] == 0
    # 退租时押金抵扣照常入账，不会被客户端键「幂等跳过」
    dep = next(x for x in bills_of(client, h, lease) if x["type"] == "deposit")
    pay(client, h, dep["id"], "1000")
    assert pay(client, h, b["id"], "100", idempotency_key="web-ok-1").status_code == 200
    r = client.post(f"{API}/leases/{lease}/checkout", headers=h, json={"checkout_date": "2026-09-20"})
    assert r.status_code == 200, r.text
    assert bill(client, h, b["id"])["status"] == "paid"
    invariants_ok(client, h)


@needs_frozen_today
def test_paid_at_timezone_and_subsecond(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    # UTC 8/31 16:30 = 上海 9/1 00:30
    pay(client, h, b["id"], "10", paid_at="2026-08-31T16:30:00Z")
    # 小数秒截断，不进位到次日
    pay(client, h, b["id"], "10", paid_at="2026-08-31T23:59:59.700000")
    pay(client, h, b["id"], "10", paid_at="2026-09-01T00:30:00+08:00")
    times = sorted(p["paid_at"] for p in bill(client, h, b["id"])["payments"])
    assert times == ["2026-08-31 23:59:59", "2026-09-01 00:30:00", "2026-09-01 00:30:00"]


@needs_frozen_today
def test_paid_at_range_is_validated(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"], start="2026-08-01")
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    r = pay(client, h, b["id"], "10", paid_at="2026-07-31T23:59:59")
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    assert "起租日" in r.json()["message"]
    r = pay(client, h, b["id"], "10", paid_at="2026-09-30T00:00:00")
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    assert "晚于当前时间" in r.json()["message"]
    # 起租日当天 00:00 与「此刻」都允许
    assert pay(client, h, b["id"], "10", paid_at="2026-08-01T00:00:00").status_code == 200
    assert pay(client, h, b["id"], "10", paid_at="2026-09-29T00:00:00").status_code == 200


@needs_frozen_today
def test_default_paid_at_truncates_microseconds(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    with travel_to(datetime(2026, 9, 29, 23, 59, 59, 700000)):
        assert pay(client, h, b["id"], "10").status_code == 200
    assert bill(client, h, b["id"])["payments"][0]["paid_at"] == "2026-09-29 23:59:59"


@needs_frozen_today
def test_refund_paid_at_rules(client, admin, base_data):
    h = admin
    lease, refund = _checkout_with_refund(client, h, base_data)
    url = f"{API}/bills/{refund['id']}/refund"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-09-30T08:00:00+08:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-07-01T00:00:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid"
    r = client.post(url, headers=h, json={"amount": "10", "paid_at": "2026-09-28T16:00:00.999Z"})
    assert r.status_code == 200, r.text
    assert bill(client, h, refund["id"])["payments"][0]["paid_at"] == "2026-09-29 00:00:00"
    r = client.post(url, headers=h, json={"amount": "10", "idempotency_key": "dep-offset:9:9"})
    assert r.status_code == 400 and r.json()["error"] == "idempotency_key_reserved"


@needs_frozen_today
def test_deposit_paid_on_sign_date_before_start_is_allowed(client, admin, base_data):
    """待生效合同：9/20 签约、10/1 起租。签约当天收押金（显式 paid_at 9/20）→ 200；9/19 → 400「签约日」。"""
    lease = _lease_g3(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-10-01", end="2027-09-30",
                   pay_deposit=False, sign_date="2026-09-20")
    dep = deposit_bill_of(client, admin, lease["id"])
    url = f"{API}/bills/{dep['id']}/pay"
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-09-19T23:59:59"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid" and "签约日 2026-09-20" in r.json()["message"], r.text
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-09-20T09:00:00"})
    assert r.status_code == 200, r.text


@needs_frozen_today
def test_payment_floor_is_start_date_when_signed_after_start(client, admin, base_data):
    """签约日晚于起租日（补录的历史合同）：下限取二者较早的起租日。8/1 起租、签约日默认今天 9/29 → 8/1 可以，7/31 不行。"""
    lease = _lease_g3(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-08-01", pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    url = f"{API}/bills/{dep['id']}/pay"
    r = client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-07-31T12:00:00"})
    assert r.status_code == 400 and "起租日 2026-08-01" in r.json()["message"], r.text
    assert client.post(url, headers=admin, json={"amount": "10", "pay_method": "cash", "paid_at": "2026-08-01"}).status_code == 200


@needs_frozen_today
def test_refund_paid_at_not_before_checkout_date(client, admin, base_data):
    """9/1 起租、押金 1000 已收，9/10 退租：结算 333.33 押金抵扣，应退 666.67。退款 paid_at 9/9 → 400（早于退租日）；9/10 → 200。"""
    lease = _lease_g3(client, admin, base_data["room2"], base_data["tenant_id"])
    assert _checkout(client, admin, lease["id"], {"checkout_date": "2026-09-10"}).status_code == 200
    ref = _one(client, admin, lease["id"], "deposit_refund")
    url = f"{API}/bills/{ref['id']}/refund"
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-09T23:59:59"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid", r.text
    assert "退租日" in r.json()["message"] and "2026-09-10" in r.json()["message"]
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-10T00:00:00"})
    assert r.status_code == 200, r.text


@needs_frozen_today
def test_refund_paid_at_floor_for_cancelled_lease_is_cancel_day(client, admin, base_data):
    """待生效合同（10/1 起租、9/20 签约、押金 9/20 收）9/29 取消：退还单开在 9/29（应缴日）。
    退款 9/28 → 400；9/29 → 200（不受「起租日」10/1 限制）。"""
    lease = _lease_g3(client, admin, base_data["room2"], base_data["tenant_id"], start="2026-10-01", end="2027-09-30",
                   pay_deposit=False, sign_date="2026-09-20")
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin,
                    json={"amount": "1000", "pay_method": "cash", "paid_at": "2026-09-20T10:00:00"})
    assert r.status_code == 200, r.text
    assert client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin).status_code == 200
    ref = _one(client, admin, lease["id"], "deposit_refund")
    assert ref["due_date"] == "2026-09-29"
    url = f"{API}/bills/{ref['id']}/refund"
    r = client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-28T12:00:00"})
    assert r.status_code == 400 and r.json()["error"] == "paid_at_invalid", r.text
    assert client.post(url, headers=admin, json={"amount": "10", "paid_at": "2026-09-29T00:00:00"}).status_code == 200


def test_payment_log_in_same_transaction(client, admin, base_data, monkeypatch):
    """B-07：写日志失败时收款一起回滚；重试成功后流水和日志都在（以前重试命中幂等就永远没日志）。"""
    from app.api.v1 import bills as bills_api

    lease = _sign(client, admin, base_data)
    client.post(f"{API}/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    body = {"amount": "100", "pay_method": "cash", "idempotency_key": "p3-b07-retry-0001"}

    def boom(*args, **kwargs):
        raise RuntimeError("日志写入失败")

    monkeypatch.setattr(bills_api, "log_op", boom)
    assert client.post(f"{API}/bills/{bill['id']}/pay", headers=admin, json=body).status_code == 500
    monkeypatch.undo()
    assert next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == bill["id"])["amount_received"] == 0

    r = client.post(f"{API}/bills/{bill['id']}/pay", headers=admin, json=body)
    assert r.status_code == 200 and not r.json()["data"].get("duplicated"), r.text
    logs = client.get(f"{API}/logs", headers=admin, params={"module": "收款"}).json()["data"]["items"]
    assert [log["detail"]["bill_no"] for log in logs if log["action"] == "登记收款"] == [bill["bill_no"]]


@pytest.mark.usefixtures("frozen_day_0929")
def test_void_waits_for_concurrent_payment_lock(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 7, 1), date(2027, 6, 30))
    _gen(client, admin, "2026-10")
    bill_id = _rent(client, admin, lease["id"], "2026-10")[0]["id"]

    s = _session()
    bill = s.query(Bill).filter(Bill.id == bill_id).with_for_update().first()  # 模拟一笔进行中的收款
    result = {}

    def void():
        c = TestClient(app, raise_server_exceptions=False)
        result["resp"] = c.post(f"{API}/bills/{bill_id}/void", headers=admin)

    t = threading.Thread(target=void)
    t.start()
    time.sleep(1)
    assert t.is_alive(), "作废必须等账单行锁"
    bill.amount_received = Decimal("100")
    bill.status = "partial"
    s.commit()
    s.close()
    t.join(timeout=30)
    resp = result["resp"]
    assert resp.status_code == 400 and resp.json()["error"] == "bill_void_has_payments", resp.text


@pytest.mark.usefixtures("frozen_day_0929")
def test_payment_remark_persisted_and_returned(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31), pay_deposit=False)
    dep = deposit_bill_of(client, admin, lease["id"])
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin,
                    json={"amount": "500", "pay_method": "wechat", "remark": "先交一半"})
    assert r.status_code == 200 and r.json()["data"]["payment"]["remark"] == "先交一半"
    detail = client.get(f"{API}/bills/{dep['id']}", headers=admin).json()["data"]
    assert [p["remark"] for p in detail["payments"]] == ["先交一半"]
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "cash", "remark": "x" * 256})
    assert r.status_code == 422
    r = client.post(f"{API}/bills/{dep['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "deposit"})
    assert r.status_code == 422, "押金抵扣只由退租结算生成，手工收款不能选"


@pytest.mark.usefixtures("frozen_day_0929")
def test_meta_exposes_manual_pay_methods(client, admin):
    data = client.get(f"{API}/meta/enums", headers=admin).json()["data"]
    assert data["manual_pay_methods"] == ["cash", "wechat", "alipay", "bank"]
    assert "deposit" in data["pay_method"], "标签表仍含押金抵扣，供流水展示"
