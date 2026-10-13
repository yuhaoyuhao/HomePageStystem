"""金额 / 日期 / 账期 / 文本的入库上限与账期工具（所有者 `domain/limits`、`domain/periods`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from conftest import bills_of, deposit_bill_of, pay_off
from tests.lease_helpers import needs_frozen_today

from app.domain import clock as clock_module, periods
from app.domain.charges import positive_q2
from app.domain.clock import FrozenClock
from app.main import app
from app.utils.text import append_remark, REMARK_MAX

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def rent_bill(client, h, lease_id, period):
    for b in bills_of(client, h, lease_id):
        if b["type"] == "rent" and b["period"] == period and b["status"] != "voided":
            return b
    raise AssertionError(f"没有 {period} 的租金单")


def bill(client, h, bill_id):
    return client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]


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


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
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


@pytest.fixture()
def raw(client):
    """不把服务端异常抛进测试，500 以真实响应出现。"""
    return TestClient(app, raise_server_exceptions=False)


@needs_frozen_today
def test_amount_rounding_to_zero_is_rejected(client, admin, base_data):
    h = admin
    lease = sign(client, h, base_data["room1"], base_data["tenant_id"])
    r = client.post(f"{API}/bills", headers=h, json={
        "lease_id": lease, "type": "other", "amount_due": "0.004", "due_date": "2026-09-20"})
    assert r.status_code == 400 and r.json()["error"] == "amount_invalid"
    generate(client, h, "2026-09")
    b = rent_bill(client, h, lease, "2026-09")
    r = client.put(f"{API}/bills/{b['id']}", headers=h, json={"amount_due": "0.004"})
    assert r.status_code == 400 and r.json()["error"] == "amount_invalid"
    assert bill(client, h, b["id"])["amount_due"] == 1000


def test_period_year_0000_is_422_on_all_entries(client, admin, base_data):
    calls = [
        ("post", "/api/v1/bills/generate", {"json": {"period": "0000-01"}}),
        ("post", "/api/v1/meter-readings", {"json": {"room_id": base_data["room1"], "meter_type": "electric",
                                                     "reading": "1", "billing_month": "0000-01"}}),
        ("post", "/api/v1/meter-readings/batch", {"json": {"period": "0000-01", "items": []}}),
        ("post", "/api/v1/water-charges/batch", {"json": {"period": "0000-01", "items": []}}),
        ("get", "/api/v1/meter-readings/sheet", {"params": {"period": "0000-01"}}),
        ("post", "/api/v1/bills/generate", {"json": {"period": "2100-01"}}),
    ]
    for method, url, kwargs in calls:
        r = getattr(client, method)(url, headers=admin, **kwargs)
        assert r.status_code == 422, (url, r.status_code, r.text)


@pytest.mark.parametrize("value", ["1e999", "-1e999", "NaN", "Infinity", "1e-999"])
def test_config_money_extreme_values_are_400(client, admin, value):
    r = client.put("/api/v1/config", headers=admin, json={"items": {"water_fee_per_adult": value}})
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "config_value_invalid"


@pytest.mark.parametrize("raw, expected", [
    ("0.004", None), ("0.001", None), ("1e-999", None), ("0", None), ("-0.004", None), ("-1", None),
    ("0.005", Decimal("0.01")), ("0.01", Decimal("0.01")), ("1000.004", Decimal("1000.00")),
])
def test_positive_q2_rounds_to_cents_before_checking(raw, expected):
    assert positive_q2(Decimal(raw)) == expected


def test_last_months_crosses_year():
    assert periods.last_months(3, "2026-01") == ["2025-11", "2025-12", "2026-01"]


@pytest.mark.usefixtures("frozen_day_0929")
def test_bill_update_accepts_money_max(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2027, 8, 31))
    _gen(client, admin, "2026-10")
    bill = _rent(client, admin, lease["id"], "2026-10")[0]
    assert client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "99999999.99"}).status_code == 200
    assert client.put(f"{API}/bills/{bill['id']}", headers=admin, json={"amount_due": "100000000"}).status_code == 422


@pytest.mark.usefixtures("frozen_day_0929")
def test_remark_lengths_bounded(client, admin, base_data):
    body = {"room_id": base_data["room1"], "tenant_id": base_data["tenant_id"], "start_date": "2026-10-10",
            "end_date": "2027-10-09", "rent_price": "1000", "deposit": "0"}
    assert client.post(f"{API}/leases", headers=admin, json={**body, "remark": "x" * 501}).status_code == 422
    r = client.post(f"{API}/leases", headers=admin, json={**body, "remark": "x" * 500})
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    assert client.post(f"{API}/leases/{lease['id']}/renew", headers=admin,
                       json={"end_date": "2028-10-09", "remark": "y" * 501}).status_code == 422
    assert client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"remark": "z" * 201}).status_code == 422
    # 原备注已满 500，取消时追加流程记录不得撞列宽
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["remark"].endswith("合同取消（未生效）") and len(r.json()["data"]["remark"]) == 500


@pytest.mark.parametrize("path,body,hint", [
    ("/tenants", {"name": "张" * 51, "phone": "13800000009"}, "长度不能超过 50"),
    ("/tenants", {"name": "   ", "phone": "13800000009"}, "不能为空"),
    ("/tenants", {"name": "王五", "phone": "1" * 21}, "长度不能超过 20"),
    ("/tenants", {"name": "王五", "phone": "13800000009", "gender": 99999}, "取值应为"),
    ("/tenants", {"name": "王五", "phone": "13800000009", "remark": "x" * 501}, "长度不能超过 500"),
    ("/courtyards", {"name": "院" * 101, "address": "a"}, "长度不能超过 100"),
    ("/users", {"username": "u" * 51, "real_name": "x", "password": "Passw0rd!x"}, "长度不能超过 50"),
    ("/rooms", {"courtyard_id": 1, "room_no": "1" * 31, "rent_price": "1"}, "长度不能超过 30"),
])
def test_manual_inputs_bounded(client, admin, base_data, raw, path, body, hint):
    r = raw.post(f"{API}{path}", headers=admin, json=body)
    assert r.status_code == 422, r.text
    assert r.json()["message"].startswith("参数错误") and hint in r.json()["message"], r.json()["message"]


def test_logs_bad_date_is_422(client, admin, base_data, raw):
    r = raw.get(f"{API}/logs", headers=admin, params={"start_date": "2026/09/01"})
    assert r.status_code == 422 and "参数错误" in r.json()["message"], r.text
    r = client.get(f"{API}/logs", headers=admin, params={"start_date": "2026-01-01", "end_date": "2099-12-31"})
    assert r.status_code == 200 and r.json()["data"]["total"] > 0


def test_append_remark_keeps_new_note_within_limit():
    full = "旧" * REMARK_MAX
    merged = append_remark(full, "退租结算 2026-09-29")
    assert len(merged) <= REMARK_MAX
    assert merged.endswith("退租结算 2026-09-29")
    assert append_remark(None, "合同取消（未生效）") == "合同取消（未生效）"
    assert append_remark("原备注", "x") == "原备注；x"


def test_operation_log_end_date_at_max_is_not_500(client, admin):
    r = client.get(f"{API}/logs", headers=admin, params={"end_date": "9999-12-31"})
    assert r.status_code == 200, r.text
