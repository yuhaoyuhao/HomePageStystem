"""T3-04 筛选 / 分页 / 关键字对账单汇总的影响，及入参边界。

只读 SC 数据，不占用任何 SC。
"""
import itertools

import pytest

from conftest import API, money
from t3_common import D, all_bills, expect_summary, get


def _check(client, admin, **flt):
    """某个筛选下：summary 与逐张累加一致、tab 徽标与真实条数一致。"""
    items = all_bills(client, admin, page_size=200, **flt)
    d = get(client, admin, "/bills", page_size=1, **flt)
    assert d["total"] == len(items)
    exp = expect_summary(items)
    for k, v in exp.items():
        assert D(str(d["summary"][k])).quantize(D("0.01")) == v.quantize(D("0.01")), f"{flt} summary.{k}"
    sc = d["summary"]["status_counts"]
    for tab in ("unpaid", "overdue", "partial", "paid", "voided", "refund"):
        assert get(client, admin, "/bills", page_size=1, status=tab, **{k: v for k, v in flt.items() if k != "status"})["total"] == (
            sc[tab] if "status" not in flt else sc[tab]), (flt, tab)
    return d


KEYWORDS = ["SC-1", "SC-4", "租客", "13900000", "ZD202609", "SC-32", "SC-33", "SC-56"]
STATUSES = ["overdue", "unpaid", "paid", "refund", "voided", "partial"]


@pytest.mark.parametrize("kw,st", list(itertools.product(KEYWORDS, STATUSES)))
def test_keyword_x_status(client, admin, kw, st):
    items = all_bills(client, admin, page_size=200, keyword=kw, status=st)
    d = get(client, admin, "/bills", page_size=1, keyword=kw, status=st)
    assert d["total"] == len(items)
    live = [b for b in items if b["status"] != "voided"]
    assert money(d["summary"]["total_due"]) == sum((D(b["amount_due"]) for b in live), D(0)).quantize(D("0.01"))
    assert money(d["summary"]["total_received"]) == sum((D(b["amount_received"]) for b in live), D(0)).quantize(D("0.01"))
    assert d["summary"]["count"] == len(live)
    # 同关键字下 tab 徽标 = 该 tab 真实条数
    base = get(client, admin, "/bills", page_size=1, keyword=kw)["summary"]["status_counts"]
    assert base[st] == d["total"]


@pytest.mark.parametrize("cid,st", list(itertools.product([1, 2, 3], ["overdue", "unpaid", "paid", "refund"])))
def test_courtyard_x_status(client, admin, cid, st):
    items = all_bills(client, admin, page_size=200, courtyard_id=cid, status=st)
    d = get(client, admin, "/bills", page_size=1, courtyard_id=cid, status=st)
    assert d["total"] == len(items)
    live = [b for b in items if b["status"] != "voided"]
    assert money(d["summary"]["total_due"]) == sum((D(b["amount_due"]) for b in live), D(0)).quantize(D("0.01"))
    assert all(b["courtyard_id"] == cid for b in items)


def test_courtyard_overdue_sums_to_dashboard(client, admin):
    """各院落逾期单合计 = 工作台逾期总额（按院落拆开也不丢不重）。"""
    k = get(client, admin, "/dashboard/stats")["kpi"]
    tot_n, tot_a = 0, D(0)
    for cid in [c["id"] for c in get(client, admin, "/courtyards")]:
        items = all_bills(client, admin, page_size=200, courtyard_id=cid, status="overdue")
        tot_n += len(items)
        tot_a += sum((D(b["amount_due"]) - D(b["amount_received"]) for b in items), D(0))
    assert tot_n == k["overdue_count"]
    assert tot_a.quantize(D("0.01")) == money(k["overdue_amount"])


@pytest.mark.parametrize("room_no", ["SC-02", "SC-32", "SC-46", "SC-58", "SC-49"])
def test_room_and_lease_filter(client, admin, room_no):
    leases = [l for l in get(client, admin, "/leases", keyword=room_no, page_size=100)["items"] if l["room_no"] == room_no]
    rid = leases[0]["room_id"]
    by_room = all_bills(client, admin, page_size=200, room_id=rid)
    by_leases = [b for l in leases for b in all_bills(client, admin, page_size=200, lease_id=l["id"])]
    assert sorted(b["id"] for b in by_room) == sorted(b["id"] for b in by_leases)
    d = get(client, admin, "/bills", page_size=1, room_id=rid)
    live = [b for b in by_room if b["status"] != "voided"]
    assert money(d["summary"]["total_due"]) == sum((D(b["amount_due"]) for b in live), D(0)).quantize(D("0.01"))


@pytest.mark.parametrize("kw", ["ZD2026092", "13900000300", "SC-30租客", "SC-30"])
def test_keyword_hits_bill_no_phone_tenant_room(client, admin, kw):
    d = get(client, admin, "/bills", page_size=200, keyword=kw)
    assert d["total"] > 0
    for b in d["items"]:
        hay = " ".join(str(b.get(k) or "") for k in ("bill_no", "room_no", "tenant_name", "tenant_phone"))
        assert kw in hay, (kw, hay)


def test_keyword_is_trimmed_and_case_insensitive(client, admin):
    a = get(client, admin, "/bills", page_size=1, keyword="SC-01")["total"]
    assert a > 0
    assert get(client, admin, "/bills", page_size=1, keyword="  SC-01  ")["total"] == a
    assert get(client, admin, "/bills", page_size=1, keyword="sc-01")["total"] == a


WILDCARDS = ["%", "_", "SC-0_", "S%1", "\\", "SC\\-01", "%%", "__"]


@pytest.mark.parametrize("kw", WILDCARDS)
def test_keyword_wildcards_are_literal(client, admin, kw):
    """U-27：% _ \\ 按字面量匹配（上一轮 BUG-T3-05 已修）。库里没有含这些字符的房间/租客/编号 → 0 条，summary 全 0。"""
    d = get(client, admin, "/bills", page_size=1, keyword=kw)
    assert d["total"] == 0, f"关键字 {kw!r} 是字面量，库里没有这样的房间/租客/编号，却命中了 {d['total']} 张"
    assert d["summary"]["total_due"] == 0 and d["summary"]["status_counts"][""] == 0
    # 导出走同一个筛选
    r = client.get(f"{API}/bills/export", headers=admin, params={"keyword": kw})
    assert r.status_code == 200 and r.headers["X-Total-Count"] == "0"


@pytest.mark.parametrize("path", ["/leases", "/rooms", "/tenants", "/repairs"])
@pytest.mark.parametrize("kw", WILDCARDS)
def test_keyword_wildcards_are_literal_in_other_lists(client, admin, path, kw):
    """同一个转义助手（utils/text.like_contains）覆盖合同 / 房间 / 租客 / 报修列表。"""
    d = get(client, admin, path, page_size=1, keyword=kw)
    assert d["total"] == 0, f"{path} 关键字 {kw!r} 命中了 {d['total']} 条"


def test_keyword_literal_still_finds_normal_text(client, admin):
    """转义不影响正常关键字：SC-01 只命中 SC-01 自己（不会被 _ 当通配放大，也不会被转义弄丢）。"""
    items = all_bills(client, admin, page_size=200, keyword="SC-01")
    assert items and {b["room_no"] for b in items} == {"SC-01"}
    assert {x["room_no"] for x in get(client, admin, "/leases", page_size=100, keyword="SC-01")["items"]} == {"SC-01"}


@pytest.mark.parametrize("params", [{"page": 0}, {"page": -1}, {"page_size": 0}, {"page_size": -5}, {"page_size": 100000},
                                    {"page": 1000000}])
def test_paging_bounds_do_not_break_summary(client, admin, params):
    base = get(client, admin, "/bills", page_size=1)["summary"]
    r = client.get(f"{API}/bills", headers=admin, params=params)
    assert r.status_code == 200
    assert r.json()["data"]["summary"] == base
    assert 1 <= r.json()["data"]["page_size"] <= 200


@pytest.mark.parametrize("params", [{"page": "abc"}, {"page_size": "x"}, {"courtyard_id": "a"}, {"room_id": "1.5"}])
def test_non_numeric_params_are_422_not_500(client, admin, params):
    assert client.get(f"{API}/bills", headers=admin, params=params).status_code == 422


def test_unknown_status_value_behaves_like_no_filter(client, admin):
    """未知 status 不报错、等同不筛（记录现状；若产品要求报 422 属于待确认）。"""
    a = get(client, admin, "/bills", page_size=1)
    b = get(client, admin, "/bills", page_size=1, status="nonsense")
    assert a["total"] == b["total"]
    for k, v in a["summary"].items():
        if k != "status_counts":
            assert abs(D(str(v)) - D(str(b["summary"][k]))) < D("0.005"), k   # 两条路径的浮点噪声另见 BUG-T3-07
    assert a["summary"]["status_counts"] == b["summary"]["status_counts"]


def test_period_filter_zero_pad_and_other_formats(client, admin):
    """账期筛选是精确匹配字符串：2026-9 匹配不到（前端会规范化成 2026-09，见 vitest）。"""
    assert get(client, admin, "/bills", page_size=1, period="2026-9")["total"] == 0
    assert get(client, admin, "/bills", page_size=1, period="2026-09")["total"] > 0


def test_summary_stable_between_calls(client, admin):
    a = get(client, admin, "/bills", page_size=5, period="2026-09")
    b = get(client, admin, "/bills", page_size=5, period="2026-09")
    assert a == b


def test_status_counts_overdue_never_exceeds_unpaid(client, admin):
    for flt in ({}, {"period": "2026-09"}, {"courtyard_id": 1}):
        sc = get(client, admin, "/bills", page_size=1, **flt)["summary"]["status_counts"]
        assert sc["overdue"] <= sc["unpaid"]
        assert sc["partial"] <= sc["unpaid"]
