"""空置与占用天数等报表口径（所有者 `api/v1/reports`、`domain/occupancy`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from conftest import deposit_bill_of, pay_off, TODAY
from tests.lease_helpers import needs_frozen_today

from app.domain import occupancy

API = "/api/v1"
_phone = iter(range(13700000000, 13799999999))


def _checkout(client, admin, lease_id, body):
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease_g1(start, end, checkout=None, status="active"):
    return SimpleNamespace(start_date=start, end_date=end, checkout_date=checkout, status=status)


def _sign(client, admin, room_id, start, end, name):
    tenant = client.post(f"{API}/tenants", headers=admin, json={"name": name, "phone": str(next(_phone))})
    assert tenant.status_code == 200, tenant.text
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room_id, "tenant_id": tenant.json()["data"]["id"], "start_date": start, "end_date": end,
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _room(client, admin, base_data, room_no, rent="1000"):
    r = client.post(f"{API}/rooms", headers=admin,
                    json={"courtyard_id": base_data["courtyard_id"], "room_no": room_no, "rent_price": rent})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _lease_a1(client, admin, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room, "tenant_id": tenant, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


def test_d03_same_day_handover_counted_once():
    """SC-46：A 7/1 起、9/10 退租（72 天），C 9/10 起仍在住到 9/29（20 天）→ 并集 91 天，不是 92。"""
    a = _lease_g1(date(2026, 7, 1), date(2027, 6, 30), checkout=date(2026, 9, 10), status="terminated")
    c = _lease_g1(date(2026, 9, 10), date(2027, 9, 9))
    today_ = date(2026, 9, 29)
    assert occupancy.occupied_days([a, c], date(2025, 11, 1), today_, today_) == 91
    # 只看 9 月（9/1 ~ 9/29）：A 10 天 + C 20 天 − 重叠 1 天 = 29
    assert occupancy.occupied_days([a, c], date(2026, 9, 1), today_, today_) == 29


def test_d03_non_same_day_and_cancelled_unaffected():
    today_ = date(2026, 9, 29)
    a = _lease_g1(date(2026, 9, 5), date(2027, 9, 4), checkout=date(2026, 9, 10), status="terminated")
    c = _lease_g1(date(2026, 9, 12), date(2027, 9, 11))
    # 9/5 ~ 9/10 = 6 天，9/12 ~ 9/29 = 18 天，中间 9/11 空置 → 24
    assert occupancy.occupied_days([a, c], date(2026, 9, 1), today_, today_) == 24
    # 取消的合同（退租日 = 起租日前一天）不占用
    cancelled = _lease_g1(date(2026, 9, 20), date(2027, 9, 19),
                       checkout=occupancy.never_occupied_checkout(date(2026, 9, 20)), status="terminated")
    assert occupancy.occupied_days([cancelled], date(2026, 9, 1), today_, today_) == 0
    assert occupancy.occupied_days([], date(2026, 9, 1), today_, today_) == 0


@needs_frozen_today
def test_d03_reports_dedupe_same_day_handover(client, admin, base_data):
    """SC-04 型复现：房间 3 月有过一段租期（让统计窗口从 3/1 开始、9 月初有空置日），
    9/5 签 A、9/10 退租、同日签 C（仍在住）。对照房间：A' 9/5 签、9/10 退租、9/12 签 C'。"""
    same = _room(client, admin, base_data, "G1-S")
    x = _sign(client, admin, same, "2026-03-01", "2027-02-28", "早期")
    _checkout(client, admin, x, {"checkout_date": "2026-03-31"})
    a = _sign(client, admin, same, "2026-09-05", "2027-09-04", "换租A")
    _checkout(client, admin, a, {"checkout_date": "2026-09-10"})
    _sign(client, admin, same, "2026-09-10", "2027-09-09", "换租C")

    gap = _room(client, admin, base_data, "G1-G")
    a2 = _sign(client, admin, gap, "2026-09-05", "2027-09-04", "对照A")
    _checkout(client, admin, a2, {"checkout_date": "2026-09-10"})
    _sign(client, admin, gap, "2026-09-12", "2027-09-11", "对照C")

    rows = {r["room_no"]: r for r in client.get(f"{API}/reports/vacancy", headers=admin,
                                                    params={"months": 12}).json()["data"]["rows"]}
    # 同日换租房：窗口 3/1 ~ 9/29 = 31+30+31+30+31+31+29 = 213 天；
    # 占用 = 3 月 31 天 + 9/5 ~ 9/29 并集 25 天 = 56（修复前 57）；空置 157；损失 1000×157÷30 = 5233.33
    s = rows["G1-S"]
    assert (s["window_days"], s["occupied_days"], s["vacant_days"], s["estimated_loss"]) == (213, 56, 157, 5233.33)
    # 对照房：窗口 9/5 ~ 9/29 = 25 天；占用 6 + 18 = 24、空置 1（9/11），损失 33.33——不受影响
    g = rows["G1-G"]
    assert (g["window_days"], g["occupied_days"], g["vacant_days"], g["estimated_loss"]) == (25, 24, 1, 33.33)

    occ = {r["month"]: r for r in client.get(f"{API}/reports/occupancy", headers=admin,
                                                 params={"months": 12}).json()["data"]["rows"]}
    # 9 月在住房日：同日换租房 25（修复前 26）+ 对照房 24 + base_data 两间空房 0 = 49。
    # 总房日不断言：base_data 两间房的建档时间取数据库服务器时钟（不受 TEST_TODAY 冻结），分母随真实日期变
    assert occ["2026-09"]["occupied_room_days"] == 49
    # 3 月：同日换租房 31/31，对照房尚未进入统计
    assert (occ["2026-03"]["occupied_room_days"], occ["2026-03"]["total_room_days"]) == (31, 31)


def test_vacancy_ignores_days_before_room_existed(client, admin, base_data):
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    row = next(r for r in v["rows"] if r["room_id"] == base_data["room1"])
    assert row["vacant_days"] <= 1, row
    occ = client.get(f"{API}/reports/occupancy", headers=admin).json()["data"]
    assert occ["rows"][0]["total_room_days"] == 0, "窗口第一个月房间还不存在，不该计入分母"


def test_vacancy_counts_from_earliest_lease_start(client, admin, base_data):
    """补录的历史合同起租早于建档：从起租日起算，建档前那段在租不算空置。"""
    _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 3, 1), date(2027, 2, 28))
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    row = next(r for r in v["rows"] if r["room_id"] == base_data["room1"])
    assert row["vacant_days"] == 0 and row["occupied_days"] == (min(TODAY, date(2027, 2, 28)) - date(2026, 3, 1)).days + 1
