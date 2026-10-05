"""T3-99 跨月（拨时钟）：2026-09-30 23:59 → 2026-10-01 00:00 前后，应缴日/逾期、工作台默认账期、收款默认入账月、空置窗口。

**必须排在最后**：向后拨过 9/30 会触发合同状态机推进（待生效→履行中、到期→待退租），这些写入是不可逆的，
会改动 SC 数据。本文件结束时自动 reseed() 把库恢复成干净场景数据（之后旧 token 失效，所以不能再跑别的用例）。
占用：T3 自建院落 T3-roll-*；SC 数据只读（但状态机会被推进，见上）。
"""
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import pytest

from app.domain import clock
from app.domain.clock import FrozenClock
from conftest import freeze, invariants, money, reseed
from t3_common import D, all_bills, get, income_delta, new_courtyard, new_lease, new_room, pay, post, snapshot, uk


@pytest.fixture(scope="module", autouse=True)
def _restore_clean_database_afterwards():
    yield
    freeze()
    reseed()


def q2(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _at(y, m, d, hh=0, mm=0, ss=0):
    clock.use(FrozenClock(datetime(y, m, d, hh, mm, ss)))


@pytest.fixture()
def lease(client, admin):
    cid = new_courtyard(client, admin, name=f"T3-roll-{uk('c')[-6:]}")
    room = new_room(client, admin, cid)
    return new_lease(client, admin, room["id"], "2026-08-01", "2027-07-31", rent="1000", deposit="0")


def _manual(client, admin, lease, amount, due, period="2026-09"):
    return post(client, admin, "/bills", {"lease_id": lease["id"], "type": "other", "amount_due": amount,
                                          "due_date": due, "period": period})


def test_due_date_is_overdue_only_after_the_day_ends(client, admin, lease):
    """应缴日 9/30：9/30 当天不逾期（逾期 = 应缴日 < 今天），10/1 00:00 起逾期 1 天，进「1-30天」桶。"""
    b = _manual(client, admin, lease, "123.45", "2026-09-30")
    _at(2026, 9, 30, 23, 59, 59)
    s_before = get(client, admin, "/dashboard/stats")
    eff = next(x for x in all_bills(client, admin, lease_id=lease["id"]) if x["id"] == b["id"])
    assert eff["effective_status"] == "unpaid"
    _at(2026, 10, 1, 0, 0, 0)
    s_after = get(client, admin, "/dashboard/stats")
    eff = next(x for x in all_bills(client, admin, lease_id=lease["id"]) if x["id"] == b["id"])
    assert eff["effective_status"] == "overdue"
    ob = lambda s: next(x for x in s["aging"] if x["label"] == "1-30天")
    # 这张 123.45 恰好在 10/1 进入 1-30 天桶（同时其他应缴日为 9/30 的单也会进来，所以只断言「至少」+ 单张增量下界）
    assert ob(s_after)["count"] >= ob(s_before)["count"] + 1
    assert money(ob(s_after)["amount"]) - money(ob(s_before)["amount"]) >= D("123.45")
    assert s_after["kpi"]["overdue_count"] >= s_before["kpi"]["overdue_count"] + 1
    # 工作台与列表在 10/1 仍同口径
    items = all_bills(client, admin, status="overdue", page_size=200)
    assert s_after["kpi"]["overdue_count"] == len(items)
    assert money(s_after["kpi"]["overdue_amount"]) == sum((money(x["amount_due"]) - money(x["amount_received"]) for x in items), D(0))
    assert sum(b_["count"] for b_ in s_after["aging"]) == len(items)
    assert sum((money(b_["amount"]) for b_ in s_after["aging"]), D(0)) == money(s_after["kpi"]["overdue_amount"])


def test_default_period_and_trend_roll_over_to_october(client, admin, lease):
    _at(2026, 9, 30, 23, 59, 59)
    assert get(client, admin, "/dashboard/stats")["period"] == "2026-09"
    _at(2026, 10, 1, 0, 0, 0)
    st = get(client, admin, "/dashboard/stats")
    assert st["period"] == "2026-10"
    assert st["income_trend"]["months"][-1] == "2026-10" and st["income_trend"]["months"][0] == "2025-11"
    assert st["due_vs_received"]["months"][-1] == "2026-10"
    inc = get(client, admin, "/reports/income", months=12)
    assert inc["rows"][-1]["month"] == "2026-10" and inc["rows"][0]["month"] == "2025-11"
    # 10 月还没出账：本账期应收 0，回收率 None（不是 0%/100%）
    assert money(st["kpi"]["month_due"]) == 0 and st["kpi"]["recovery_rate"] is None
    # 9 月的数字不变
    sep = get(client, admin, "/dashboard/stats", period="2026-09")
    row = next(r for r in inc["rows"] if r["month"] == "2026-09")
    assert money(sep["kpi"]["month_due"]) == money(row["due"])


def test_generate_october_and_kpi_equals_report(client, admin, lease):
    _at(2026, 10, 1, 0, 0, 0)
    gen = post(client, admin, "/bills/generate", {"period": "2026-10"})
    assert gen["created_count"] > 0
    bills = [b for b in all_bills(client, admin, page_size=200, period="2026-10")]
    exp_due = sum((D(b["amount_due"]) for b in bills if b["status"] != "voided" and b["counts_as_income"]), D(0))
    assert money(gen and get(client, admin, "/dashboard/stats")["kpi"]["month_due"]) == exp_due.quantize(D("0.01"))
    inc = get(client, admin, "/reports/income", months=12)
    assert money(inc["rows"][-1]["due"]) == exp_due.quantize(D("0.01"))
    # 重复出账幂等
    assert post(client, admin, "/bills/generate", {"period": "2026-10"})["created_count"] == 0
    inv = invariants(client, admin)
    assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]


def test_default_paid_at_attributed_to_clock_month(client, admin, lease):
    """不传 paid_at：9/30 23:59:30 记 9 月；10/1 00:00:00 记 10 月（到账月口径），账期口径不变。"""
    b1 = _manual(client, admin, lease, "100", "2026-09-30")
    b2 = _manual(client, admin, lease, "100", "2026-09-30")
    _at(2026, 9, 30, 23, 59, 30)
    s0 = snapshot(client, admin)
    pay(client, admin, b1["id"], "100", key=uk())
    _at(2026, 10, 1, 0, 0, 0)
    s1 = snapshot(client, admin)          # 10/1 的窗口：2025-11 … 2026-10
    pay(client, admin, b2["id"], "100", key=uk())
    s2 = snapshot(client, admin)
    pays = lambda bid: get(client, admin, f"/bills/{bid}")["payments"][-1]["paid_at"]
    assert pays(b1["id"]) == "2026-09-30 23:59:30" and pays(b2["id"]) == "2026-10-01 00:00:00"
    # b1 在 9 月（窗口前后都能看到 9 月）
    assert income_delta(s0, s1, "2026-09", "received") == D(100)
    assert income_delta(s1, s2, "2026-10", "received") == D(100) and income_delta(s1, s2, "2026-09", "received") == 0
    assert income_delta(s0, s2, "2026-09", "period_received") == D(200), "两笔都是 2026-09 账期的账单"


def test_vacancy_window_grows_with_the_clock(client, admin):
    """10/1：窗口 = 2025-11-01 ~ 2026-10-01 共 335 天；每间 SC 房 占用+空置 = 335；损失 = 标价×空置天数÷30（独立重算）。"""
    _at(2026, 10, 1, 0, 0, 0)
    d = get(client, admin, "/reports/vacancy", months=12)
    # 12 个月窗口 2025-11 … 2026-10：前 11 个整月 + 10 月只算到 1 日
    exp_window = (date(2026, 10, 1) - date(2025, 11, 1)).days + 1
    assert exp_window == 335 and d["window_days"] == 335
    sc_rows = [r for r in d["rows"] if r["room_no"].startswith("SC-")]
    assert len(sc_rows) == 62
    for r in sc_rows:
        assert r["window_days"] == 335, r["room_no"]
        assert r["occupied_days"] + r["vacant_days"] == 335, r["room_no"]
        assert money(r["estimated_loss"]) == q2(Decimal(str(r["rent_price"])) * r["vacant_days"] / 30), r["room_no"]
    occ = get(client, admin, "/reports/occupancy", months=12)["rows"]
    assert occ[-1]["month"] == "2026-10"
    assert occ[-1]["total_room_days"] >= 62              # 10 月只有 1 天：每间 SC 房 1 个房日
    assert occ[-1]["occupied_room_days"] <= occ[-1]["total_room_days"]
