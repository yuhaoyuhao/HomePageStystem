"""T1-04：只有月付（D1）、没有固定费用（D8）——签约 / 续约 / Excel 导入三个入口。

取代上一轮的 test_t1_04_fixed_fees.py（固定费用整月/折算/多项加总/续约改固定费/非月付水电杂费单等 77 个用例
验证的是已删除的功能，整文件删除，清单见第二轮报告）。

规则来源：CONTEXT.md「付款周期」「固定费用」、README 签约规则、修复轮决定 D1 / D8：
- 签约、续约入参 payment_cycle 只接受 monthly（不传 = 月付）；季付 / 半年付 / 年付及其它值 → 422，中文提示「仅支持月付」，不落库；
- fixed_fees 不传或传空列表照收；非空（哪怕一项）→ 422「不支持固定费用」，不落库；
- Excel 导入的「付款周期」列为兼容旧模板保留：只认「月付」或留空，填季付 / 半年付 / 年付 → 行级错误，其他行照常导入；
  模板没有固定费用列。

占用数据：自建院落 `T1-院落-*`、房间 `T1-xxxx`、租客 `T1*`；合同落在 `env.next_year()` 分配的 2040~2096 年（待生效）。不碰 SC 场景。
"""
import io
import random
from datetime import date

import pytest

from t1_helpers import assert_invariants_green, env, lines_of, money, per

NON_MONTHLY = ["quarterly", "semiyearly", "yearly"]


def _room_leases(env, room_id) -> list[dict]:
    d = env.ok("GET", "/leases", params={"page_size": 100, "room_id": room_id})
    return [x for x in d["items"] if x["room_id"] == room_id]


# ------------------------------------------------------------------ D1：签约只认月付
@pytest.mark.parametrize("cycle", NON_MONTHLY)
def test_sign_non_monthly_cycle_is_422_and_not_persisted(env, cycle):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", cycle=cycle, deposit="1000")
    assert r.status == 422 and r.error == "validation_error", repr(r)
    assert "仅支持月付" in (r.message or ""), r.message
    assert _room_leases(env, room["id"]) == []
    rooms = [x for x in env.ok("GET", "/rooms", params={"keyword": room["room_no"], "page_size": 10})["items"]
             if x["id"] == room["id"]]
    assert rooms and rooms[0]["status"] == "vacant", rooms


@pytest.mark.parametrize("cycle", ["weekly", "", "MONTHLY", "月付", "季付"])
def test_sign_unknown_cycle_value_is_422(env, cycle):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", cycle=cycle)
    assert r.status == 422, f"{cycle!r} -> {r!r}"
    assert _room_leases(env, room["id"]) == []


@pytest.mark.parametrize("explicit", [True, False], ids=["传monthly", "不传"])
def test_sign_monthly_explicit_or_omitted_is_accepted_and_billed_monthly(env, explicit):
    y = env.next_year()
    lease = env.lease(date(y, 1, 16), date(y, 4, 15), "1000", cycle="monthly" if explicit else None)
    assert lease["payment_cycle"] == "monthly"
    for m in (1, 2, 3, 4):
        env.generate_ok(per(y, m))
    got = {b["period"]: money(b["amount_due"]) for b in env.bills(lease["id"]) if b["type"] == "rent"}
    # 1/16~1/31 = 16/31 → 516.13；2、3 月整月；4/1~4/15 = 15/30 → 500.00；每月一张，没有周期单
    assert got == {per(y, 1): money("516.13"), per(y, 2): money("1000"), per(y, 3): money("1000"), per(y, 4): money("500.00")}
    assert all("cycle_months" not in (b["detail"] or {}) for b in env.bills(lease["id"]))


# ------------------------------------------------------------------ D8：签约不收固定费用
@pytest.mark.parametrize("fees", [
    (("网费", "50"),), (("网费", "0.01"),), (("网费", "30"), ("垃圾", "10")), (("网费", "0"),), (("网费", "100000"),),
], ids=["one", "cent", "two", "zero", "over"])
def test_sign_with_nonempty_fixed_fees_is_422_and_not_persisted(env, fees):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", fees=fees)
    assert r.status == 422, repr(r)
    assert _room_leases(env, room["id"]) == []


def test_sign_with_valid_fixed_fee_has_chinese_message(env):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", fees=(("网费", "50"),))
    assert r.status == 422 and "不支持固定费用" in (r.message or ""), repr(r)


@pytest.mark.parametrize("fees", [(), None], ids=["空列表", "不传"])
def test_sign_with_empty_or_omitted_fixed_fees_is_accepted(env, fees):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", fees=fees)
    assert not lease.get("fixed_fees") and money(lease.get("fixed_fee_total") or 0) == 0
    env.generate_ok(per(y, 1))
    assert lines_of(env.bill_of(lease["id"], "rent", per(y, 1))) == {"rent": money("1000")}


def test_sign_rejects_cycle_and_fees_together_and_nothing_billed(env):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", cycle="yearly", fees=(("网费", "50"),),
                      deposit="2000", electric_deposit="300")
    assert r.status == 422
    env.generate_ok(per(y, 1))
    assert _room_leases(env, room["id"]) == []
    bills = env.ok("GET", "/bills", params={"room_id": room["id"], "page_size": 10})["items"]
    assert bills == []  # 不留押金单 / 电费押金单


# ------------------------------------------------------------------ 续约
def _base(env, y):
    room = env.room()
    return room, env.lease(date(y, 1, 1), date(y, 6, 30), "1000", room=room)


@pytest.mark.parametrize("cycle", NON_MONTHLY + ["weekly"])
def test_renew_with_non_monthly_cycle_is_422_and_no_successor(env, cycle):
    y = env.next_year()
    room, a = _base(env, y)
    r = env.renew(a["id"], date(y, 12, 31), payment_cycle=cycle)
    assert r.status == 422, repr(r)
    if cycle in NON_MONTHLY:
        assert "仅支持月付" in (r.message or "")
    leases = _room_leases(env, room["id"])
    assert [x["id"] for x in leases] == [a["id"]]
    assert env.ok("GET", f"/leases/{a['id']}")["status"] == a["status"]


@pytest.mark.parametrize("fees", [[{"name": "网费", "amount": "50"}], [{"name": "网费", "amount": "0"}]], ids=["50", "0"])
def test_renew_with_nonempty_fixed_fees_is_422(env, fees):
    y = env.next_year()
    room, a = _base(env, y)
    r = env.renew(a["id"], date(y, 12, 31), fixed_fees=fees)
    assert r.status == 422, repr(r)
    assert [x["id"] for x in _room_leases(env, room["id"])] == [a["id"]]


@pytest.mark.parametrize("kw", [{}, {"payment_cycle": "monthly"}, {"fixed_fees": []}, {"payment_cycle": "monthly", "fixed_fees": []}],
                         ids=["都不传", "monthly", "空固定费", "两个都显式"])
def test_renew_monthly_without_fixed_fees_is_accepted_and_splits_month(env, kw):
    """续约出的新合同一律月付、无固定费用；6/15 到期、6/16 起新约：6 月两份合同各按 15/30 折算，之和 = 整月。"""
    y = env.next_year()
    room = env.room()
    a = env.lease(date(y, 1, 1), date(y, 6, 15), "1000", room=room)
    r = env.renew(a["id"], date(y, 12, 31), rent_price="1200", **kw)
    assert r.status == 200, repr(r)
    b = r.data
    assert b["payment_cycle"] == "monthly" and b["start_date"] == str(date(y, 6, 16))
    assert not b.get("fixed_fees") and money(b.get("fixed_fee_total") or 0) == 0
    env.generate_ok(per(y, 6))
    env.generate_ok(per(y, 7))
    assert lines_of(env.bill_of(a["id"], "rent", per(y, 6))) == {"rent": money("500")}     # 1000×15÷30
    assert lines_of(env.bill_of(b["id"], "rent", per(y, 6))) == {"rent": money("600")}     # 1200×15÷30
    assert lines_of(env.bill_of(b["id"], "rent", per(y, 7))) == {"rent": money("1200")}
    assert_invariants_green(env, "月付续约")


# ------------------------------------------------------------------ Excel 导入
def _template(env) -> bytes:
    r = env.c.get("/api/v1/imports/template", headers=env.h)
    assert r.status_code == 200, r.text[:200]
    return r.content


def _make_import_file(env, rows: list[list]) -> bytes:
    """用系统下载的模板：删掉「合同」表的示例行，按表头顺序填入 rows。"""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(_template(env)))
    ws = wb["合同"]
    ws.delete_rows(2, ws.max_row)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _upload(env, content: bytes, dry_run: bool) -> dict:
    r = env.c.post("/api/v1/imports/leases", headers=env.h, data={"dry_run": "true" if dry_run else "false"},
                   files={"file": ("t1u_leases.xlsx", content,
                                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text[:300]
    return r.json()["data"]


def test_import_template_has_cycle_column_but_no_fixed_fee_column(env):
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(_template(env)))
    header = [str(c.value or "") for c in wb["合同"][1]]
    assert any("付款周期" in h for h in header), header
    assert not any("固定" in h or "网费" in h for h in header), header
    guide = " ".join(str(c.value or "") for row in wb["使用说明"].iter_rows() for c in row)
    assert "只支持月付" in guide or "仅支持月付" in guide


@pytest.fixture(scope="module")
def import_world(env):
    """6 间房、6 位租客（互不重叠，免得行间冲突掩盖周期错误），按行填不同的付款周期。"""
    y = env.next_year()
    cy_name = "T1-院落-IMP"
    env.courtyard("IMP")
    rooms, tenants = [], []
    for i in range(8):
        rooms.append(env.room(rent="1000", courtyard_key="IMP"))
        tag = random.randint(10**7, 10**8 - 1)   # 不重灌复跑时避免与上一轮的同名同电话档案撞车
        t = {"name": f"T1导入租客{tag}-{i}", "phone": f"139{tag}", "gender": 1}
        env.ok("POST", "/tenants", json=t)
        tenants.append(t)
    cycles = ["月付", "季付", "半年付", "年付", "", "quarterly", "月付", "月付"]
    starts = [date(y, 1, 1)] * 6 + [date(1999, 12, 31), date(y, 1, 1)]
    ends = [date(y, 12, 31)] * 7 + [date(2100, 1, 1)]
    rows = []
    for i in range(8):
        rows.append([cy_name, rooms[i]["room_no"], tenants[i]["name"], tenants[i]["phone"], starts[i].isoformat(),
                     ends[i].isoformat(), "1000", "0", cycles[i], "1", "", "0"])
    content = _make_import_file(env, rows)
    preview = _upload(env, content, dry_run=True)
    after_preview = [_room_leases(env, r["id"]) for r in rooms]
    result = _upload(env, content, dry_run=False)
    return dict(y=y, rooms=rooms, cycles=cycles, preview=preview, result=result, after_preview=after_preview)


def _row(report: dict, excel_row: int) -> dict:
    found = [r for r in report["rows"] if r["row"] == excel_row]
    assert len(found) == 1, report
    return found[0]


@pytest.mark.parametrize("i", [1, 2, 3, 5], ids=["季付", "半年付", "年付", "quarterly"])
def test_import_non_monthly_cycle_is_row_level_error(import_world, i):
    for report in (import_world["preview"], import_world["result"]):
        row = _row(report, i + 2)
        assert row["status"] == "failed", row
        msgs = [e for e in row["errors"] if e["field"] == "付款周期"]
        assert msgs and "仅支持月付" in msgs[0]["message"], row["errors"]


@pytest.mark.parametrize("i", [0, 4], ids=["月付", "留空"])
def test_import_monthly_or_blank_cycle_rows_are_imported_as_monthly(env, import_world, i):
    assert _row(import_world["preview"], i + 2)["status"] == "valid"
    assert _row(import_world["result"], i + 2)["status"] == "imported"
    leases = _room_leases(env, import_world["rooms"][i]["id"])
    assert len(leases) == 1
    detail = env.ok("GET", f"/leases/{leases[0]['id']}")
    assert detail["payment_cycle"] == "monthly" and money(detail["rent_price"]) == money("1000")
    assert not detail.get("fixed_fees")


@pytest.mark.parametrize("i,field", [(6, "开始日期"), (7, "结束日期")])
def test_import_date_out_of_range_is_row_level_error(import_world, i, field):
    """U-12：导入的日期须在 2000-01-01 ~ 2099-12-31，超范围是行级错误（不是 500、不落库）。"""
    row = _row(import_world["result"], i + 2)
    assert row["status"] == "failed"
    assert any(e["field"] == field and "超出合理范围" in e["message"] for e in row["errors"]), row["errors"]


def test_import_summary_and_failed_rows_not_persisted(env, import_world):
    assert import_world["preview"]["summary"] == {"total": 8, "imported": 0, "valid": 2, "failed": 6}
    assert import_world["result"]["summary"] == {"total": 8, "imported": 2, "valid": 0, "failed": 6}
    assert all(x == [] for x in import_world["after_preview"]), "预览不应落库"
    for i in (1, 2, 3, 5, 6, 7):
        assert _room_leases(env, import_world["rooms"][i]["id"]) == [], i
    assert_invariants_green(env, "导入之后")


def test_import_rent_rounding_to_zero_is_row_level_error(env):
    y = env.next_year()
    env.courtyard("IMP")
    room = env.room(rent="1000", courtyard_key="IMP")
    tag = random.randint(10**7, 10**8 - 1)
    t = {"name": f"T1导入零租{tag}", "phone": f"137{tag}", "gender": 1}
    env.ok("POST", "/tenants", json=t)
    content = _make_import_file(env, [["T1-院落-IMP", room["room_no"], t["name"], t["phone"], f"{y}-01-01", f"{y}-12-31",
                                       "0.004", "0", "月付", "1", "", "0"]])
    report = _upload(env, content, dry_run=True)
    row = _row(report, 2)
    assert row["status"] == "failed" and any(e["field"].startswith("月租") for e in row["errors"]), row
