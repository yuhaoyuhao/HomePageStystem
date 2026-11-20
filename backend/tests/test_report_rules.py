"""空置与占用天数等报表口径（所有者 `api/v1/reports`、`domain/occupancy`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from conftest import bills_of, deposit_bill_of, pay_off, TODAY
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


def test_vacancy_summary_adds_up_rows(client, admin, base_data):
    """空置摘要由后端汇总（页面不逐行相加）：合计、房天、加权空置率与各行对得上。"""
    _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 3, 1), date(2026, 6, 30))
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    rows, summary = v["rows"], v["summary"]
    assert summary["estimated_loss"] == float(sum(Decimal(str(r["estimated_loss"])) for r in rows))
    assert summary["vacant_days"] == sum(r["vacant_days"] for r in rows)
    assert summary["window_days"] == sum(r["window_days"] for r in rows)
    assert summary["vacancy_rate"] == round(summary["vacant_days"] / summary["window_days"] * 100, 1)
    assert summary["vacant_rooms"] == sum(1 for r in rows if r["vacant_days"] > 0)
    assert summary["room_count"] == len(rows)


def test_vacancy_monthly_days_add_up_to_row_total(client, admin, base_data):
    """热力图的逐月空置天数与该房的空置天数是同一组函数切出来的，逐月相加必须等于整段。"""
    _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 3, 10), date(2026, 6, 20))
    v = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    assert len(v["months"]) == 12
    for row in v["rows"]:
        monthly = row["monthly_vacant_days"]
        assert len(monthly) == 12
        assert sum(d for d in monthly if d is not None) == row["vacant_days"], row
    room1 = next(r for r in v["rows"] if r["room_id"] == base_data["room1"])
    # 起租前的月份这间房还不在统计里：给 None（页面画空格），不是「空置 0 天」
    assert room1["monthly_vacant_days"][v["months"].index("2026-02")] is None
    assert room1["monthly_vacant_days"][v["months"].index("2026-03")] == 0


def _second_courtyard_room(client, admin):
    cid = client.post(f"{API}/courtyards", headers=admin, json={
        "name": "西院", "address": "幸福路2号", "water_price": "4.50", "electric_price": "1.20"}).json()["data"]["id"]
    room = client.post(f"{API}/rooms", headers=admin, json={"courtyard_id": cid, "room_no": "B1", "rent_price": "800"})
    assert room.status_code == 200, room.text
    return cid, room.json()["data"]["id"]


def _pay_period(client, admin, lease_id, period) -> Decimal:
    """把这份合同某个账期的账单全部收齐，返回收了多少。"""
    paid = Decimal("0")
    generated = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert generated.status_code == 200, generated.text
    for bill in bills_of(client, admin, lease_id):
        if bill["period"] == period and Decimal(str(bill["amount_due"])) > 0:
            pay_off(client, admin, bill["id"], bill["amount_due"])
            paid += Decimal(str(bill["amount_due"]))
    assert paid > 0
    return paid


@needs_frozen_today
def test_income_report_by_year_courtyard_and_previous_period(client, admin, base_data):
    other_courtyard, room_b = _second_courtyard_room(client, admin)
    lease_a = _sign(client, admin, base_data["room1"], "2026-09-01", "2027-08-31", "甲")
    lease_b = _sign(client, admin, room_b, "2026-09-01", "2027-08-31", "乙")
    paid_a = _pay_period(client, admin, lease_a, "2026-09")
    paid_b = _pay_period(client, admin, lease_b, "2026-09")

    def report(**params):
        r = client.get(f"{API}/reports/income", headers=admin, params=params)
        assert r.status_code == 200, r.text
        return r.json()["data"]

    year = report(year=2026)
    # 按年：当年只到当月（今天 2026-09-29）
    assert [row["month"] for row in year["rows"]] == [f"2026-{m:02d}" for m in range(1, 10)]
    assert Decimal(str(year["total"]["received"])) == paid_a + paid_b
    assert year["total"]["recovery_rate"] == 100.0, "9 月的应收全部收齐"
    # 上期是去年同几个月，那时还没有数据：不给比较
    assert (year["previous"]["from"], year["previous"]["to"]) == ("2025-01", "2025-09")
    assert year["previous"]["has_data"] is False
    assert year["change"]["received"] == year["total"]["received"]

    # 按院落：两个院落各自的数加起来等于全部
    east = report(year=2026, courtyard_id=base_data["courtyard_id"])
    west = report(year=2026, courtyard_id=other_courtyard)
    assert Decimal(str(east["total"]["received"])) == paid_a
    assert Decimal(str(west["total"]["received"])) == paid_b
    for key in ("due", "period_received", "received", "rent", "net"):
        assert Decimal(str(east["total"][key])) + Decimal(str(west["total"][key])) == Decimal(str(year["total"][key])), key

    # 滚动窗口：上期是紧挨着的前一个等长窗口
    rolling = report(months=3)
    assert (rolling["previous"]["from"], rolling["previous"]["to"]) == ("2026-04", "2026-06")

    # 还没到的年份没有可统计的月份；超出全站日期范围的年份过不了参数校验
    assert client.get(f"{API}/reports/income", headers=admin, params={"year": 2027}).status_code == 400
    assert client.get(f"{API}/reports/income", headers=admin, params={"year": 1999}).status_code == 422


@needs_frozen_today
def test_occupancy_and_vacancy_filter_by_courtyard(client, admin, base_data):
    other_courtyard, room_b = _second_courtyard_room(client, admin)
    _sign(client, admin, room_b, "2026-09-01", "2027-08-31", "乙")
    everything = client.get(f"{API}/reports/vacancy", headers=admin).json()["data"]
    west = client.get(f"{API}/reports/vacancy", headers=admin, params={"courtyard_id": other_courtyard}).json()["data"]
    assert len(everything["rows"]) == 3
    assert [r["room_id"] for r in west["rows"]] == [room_b]
    assert west["summary"]["room_count"] == 1
    occ = client.get(f"{API}/reports/occupancy", headers=admin, params={"courtyard_id": other_courtyard, "year": 2026}).json()["data"]
    assert [r["month"] for r in occ["rows"]][-1] == "2026-09"
    assert occ["rows"][-1]["occupied_room_days"] == 29
