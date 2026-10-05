"""审查修复收尾的回归用例（TEST_TODAY=2026-09-29）。

覆盖：流程记录追加进合同/账单备注时不超列宽（原备注已满 500 字时退租不能 500）。
"""
from datetime import date

from conftest import deposit_bill_of, pay_off
from app.utils.text import REMARK_MAX, append_remark

API = "/api/v1"


def test_append_remark_keeps_new_note_within_limit():
    full = "旧" * REMARK_MAX
    merged = append_remark(full, "退租结算 2026-09-29")
    assert len(merged) <= REMARK_MAX
    assert merged.endswith("退租结算 2026-09-29")
    assert append_remark(None, "合同取消（未生效）") == "合同取消（未生效）"
    assert append_remark("原备注", "x") == "原备注；x"


def test_checkout_with_full_lease_remark_not_500(client, admin, base_data):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": date(2026, 8, 1).isoformat(), "end_date": date(2027, 7, 31).isoformat(),
        "rent_price": "1000", "deposit": "1000", "payment_cycle": "monthly", "payment_day": 1,
        "remark": "备" * REMARK_MAX,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    for period in ("2026-08", "2026-09"):
        assert client.post(f"{API}/bills/generate", headers=admin, json={"period": period}).status_code == 200

    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"checkout_date": "2026-09-15", "compensation": "0", "remark": "钥匙已交"})
    assert r.status_code == 200, r.text
    detail = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    remark = detail.get("remark") or detail.get("lease", {}).get("remark")
    assert len(remark) <= REMARK_MAX
    assert "退租结算 2026-09-15" in remark


# ---------------------------------------------------------------- 修复轮收尾：入口日期/读数口径统一
def _signed_lease(client, admin, base_data):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": "2026-08-01", "end_date": "2027-07-31",
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
        "payment_cycle": "monthly", "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_checkout_date_out_of_business_range_is_422(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    for bad in ("0001-01-01", "9999-12-31"):
        r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                        json={"checkout_date": bad, "compensation": "0"})
        assert r.status_code == 422, (bad, r.text)


def test_manual_bill_due_date_out_of_business_range_is_422(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    r = client.post(f"{API}/bills", headers=admin, json={
        "lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": "9999-12-31", "period": "2026-09",
    })
    assert r.status_code == 422, r.text


def test_operation_log_end_date_at_max_is_not_500(client, admin):
    r = client.get(f"{API}/logs", headers=admin, params={"end_date": "9999-12-31"})
    assert r.status_code == 200, r.text
