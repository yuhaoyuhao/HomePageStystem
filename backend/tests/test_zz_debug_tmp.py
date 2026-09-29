from datetime import date, timedelta
from conftest import TODAY, bills_of
from app.services.bill_service import prorate, occupied_days_in


def test_debug_utility(client, admin, base_data):
    payload_cycles = dict(cycle="quarterly", fixed=[{"name": "网络", "amount": 50}])
    lease = _mk(client, admin, base_data, **payload_cycles)
    cur_period = TODAY.strftime("%Y-%m")
    start = date.fromisoformat(lease["start_date"])
    total = (TODAY.year * 12 + TODAY.month) - (start.year * 12 + start.month)
    for offset in range(total):
        y, m = divmod(start.year * 12 + start.month - 1 + offset, 12)
        period = f"{y:04d}-{m + 1:02d}"
        client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
        for b in bills_of(client, admin, lease["id"]):
            if b["period"] == period and b["type"] not in ("deposit",) and b["status"] in ("unpaid", "partial"):
                client.post(f"/api/v1/bills/{b['id']}/pay", headers=admin,
                            json={"amount": str(b["amount_due"] - b["amount_received"]), "pay_method": "cash"})
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})
    cur_util = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "utility" and b["period"] == cur_period)
    client.post(f"/api/v1/bills/{cur_util['id']}/pay", headers=admin,
                json={"amount": str(cur_util["amount_due"]), "pay_method": "cash"})
    for b in bills_of(client, admin, lease["id"]):
        print("BILL:", b["bill_no"], b["type"], b["period"], b["status"], b["amount_due"], b["amount_received"])
    settlement = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]
    print("SETTLEMENT:", settlement)


def _mk(client, admin, base_data, cycle, fixed):
    payload = {
        "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=65)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "1000", "payment_cycle": cycle,
        "payment_day": 1, "fixed_fees": fixed,
    }
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    deposit = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit")
    client.post(f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "1000", "pay_method": "cash"})
    return lease
