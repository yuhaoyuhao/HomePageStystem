"""Excel 导入的行级错误与护栏（所有者 `services/import_service`，签约走 `lease_creation`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import io

from openpyxl import load_workbook

from tests.test_imports import _lease_rows, _room_rows, _tenant_rows, _upload, _xlsx

from app.core.database import SessionLocal
from app.models.models import Courtyard, Lease, Tenant

API = "/api/v1"


def _second_courtyard_same_name(client, admin, base_data):
    """再建一个同名「测试小院」，里面也有 101。"""
    r = client.post("/api/v1/courtyards", headers=admin, json={"name": "测试小院", "address": "别处"})
    assert r.status_code == 200, r.text
    cid = r.json()["data"]["id"]
    r = client.post("/api/v1/rooms", headers=admin, json={"courtyard_id": cid, "room_no": "101", "rent_price": "900"})
    assert r.status_code == 200, r.text
    return cid


def sign(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _xlsx_b(client, h, sheet, rows):
    tpl = client.get(f"{API}/imports/template", headers=h)
    wb = load_workbook(io.BytesIO(tpl.content))
    ws = wb[sheet]
    ws.delete_rows(2, ws.max_row)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _import(client, h, kind, data, dry_run):
    r = client.post(f"{API}/imports/{kind}", headers=h, files={"file": ("a.xlsx", data)},
                    data={"dry_run": "true" if dry_run else "false"})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_import_cycle_column_accepts_only_monthly_or_blank(client, admin, base_data):
    """导入「付款周期」列保留（兼容旧模板列位），只认「月付」或留空。"""
    rooms = _room_rows("测试小院", [[ "测试小院", f"I{i}", "1000", "", "", "", "", ""] for i in range(3)])
    tenants = _tenant_rows([[f"导入{i}", f"1371111000{i}", "", "男", "", "", "", ""] for i in range(3)])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    rows = _lease_rows([
        ["测试小院", "I0", "导入0", "13711110000", "2026-09-01", "2027-08-31", "1000", "0", "月付", "1", ""],
        ["测试小院", "I1", "导入1", "13711110001", "2026-09-01", "2027-08-31", "1000", "0", "", "1", ""],
        ["测试小院", "I2", "导入2", "13711110002", "2026-09-01", "2027-08-31", "1000", "0", "季付", "1", ""],
    ])
    r = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["summary"]["imported"] == 2 and data["summary"]["failed"] == 1, data["summary"]
    failed = next(row for row in data["rows"] if row["status"] == "failed")
    assert any(e["field"] == "付款周期" and "仅支持月付" in e["message"] for e in failed["errors"]), failed


def test_import_dates_out_of_range_are_row_errors(client, admin, base_data):
    rooms = _room_rows("测试小院", [["测试小院", "J1", "1000", "", "", "", "", ""]])
    tenants = _tenant_rows([["范围", "13722220000", "", "男", "", "", "", ""]])
    _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False)
    _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False)
    rows = _lease_rows([["测试小院", "J1", "范围", "13722220000", "1999-12-31", "2100-01-01", "1000", "0", "月付", "1", ""]])
    r = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=True)
    assert r.status_code == 200, r.text
    errors = r.json()["data"]["rows"][0]["errors"]
    assert {e["field"] for e in errors} >= {"开始日期", "结束日期"}, errors


def test_import_rent_rounding_to_zero_is_row_level_error(client, admin, base_data):
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "0.004", "0", "月付", "1", "", "0"],
    ])})
    report = _upload(client, admin, "leases", buf, dry_run=True).json()["data"]
    row = report["rows"][0]
    assert row["status"] == "failed", report
    assert any(e["field"].startswith("月租") and "大于 0" in e["message"] for e in row["errors"]), row


def test_lease_import_with_duplicate_courtyard_name_is_row_error(client, admin, base_data):
    _second_courtyard_same_name(client, admin, base_data)
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "1000", "0", "月付", "1", "", "0"],
    ])})
    for dry_run in (True, False):
        buf.seek(0)
        report = _upload(client, admin, "leases", buf, dry_run=dry_run).json()["data"]
        row = report["rows"][0]
        assert row["status"] == "failed", report
        assert any(e["field"] == "院落名称" and "重复" in e["message"] and "改名" in e["message"]
                   for e in row["errors"]), row
    db = SessionLocal()
    try:
        assert db.query(Lease).count() == 0  # 没有静默挂到先建的那间 101
    finally:
        db.close()


def test_room_import_with_duplicate_courtyard_name_is_row_error(client, admin, base_data):
    _second_courtyard_same_name(client, admin, base_data)
    buf = _xlsx({"房源": _room_rows("测试小院", [["测试小院", "301", "1000", "", "", "", "", ""]])})
    report = _upload(client, admin, "rooms", buf, dry_run=True).json()["data"]
    row = report["rows"][0]
    assert row["status"] == "failed" and any("重复" in e["message"] for e in row["errors"]), row


def test_lease_import_unique_courtyard_name_still_matches(client, admin, base_data):
    """对照：院落名唯一时照常按「院落名 + 房间号」匹配。"""
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
        assert db.query(Courtyard).filter(Courtyard.name == "测试小院").count() == 1
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "1000", "0", "月付", "1", "", "0"],
    ])})
    report = _upload(client, admin, "leases", buf, dry_run=False).json()["data"]
    assert report["summary"]["imported"] == 1, report
    db = SessionLocal()
    try:
        assert db.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 1
    finally:
        db.close()


def test_import_file_error_has_code(client, admin):
    """B-12：导入文件本身的问题带错误码，前端能和行级错误分开处理。"""
    r = client.post(f"{API}/imports/tenants", headers=admin, data={"dry_run": "true"},
                    files={"file": ("t.xlsx", io.BytesIO(b"not a zip"), "application/octet-stream")})
    assert r.status_code == 400 and r.json()["error"] == "import_file_invalid", r.text


def test_import_nan_inf_row_level(client, admin, base_data):
    h = admin
    data = _xlsx_b(client, h, "房源", [["测试小院", "201", "NaN", "", "", "", "", ""],
                                     ["测试小院", "202", "1000", "inf", "", "", "", ""],
                                     ["测试小院", "203", "1000", "", "", "", "", ""]])
    for dry in (True, False):
        out = _import(client, h, "rooms", data, dry)
        rows = {r["row"]: r for r in out["rows"]}
        assert rows[2]["status"] == "failed" and "不是有效数字" in rows[2]["errors"][0]["message"]
        assert rows[3]["status"] == "failed"
        assert rows[4]["status"] == ("valid" if dry else "imported")

    data = _xlsx_b(client, h, "合同", [["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "inf", ""],
                                     ["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30",
                                      "1000", "nan", "月付", "1", ""]])
    for dry in (True, False):
        out = _import(client, h, "leases", data, dry)
        assert out["summary"]["failed"] == 2, out
        msgs = [e["message"] for r in out["rows"] for e in r["errors"]]
        assert any("1-28" in m for m in msgs) and any("不是有效数字" in m for m in msgs)


def test_tenant_reimport_without_id_card_dedup(client, admin, base_data):
    h = admin
    data = _xlsx_b(client, h, "租客", [["赵六", "139-0000-0006", "", "男", "", "", "", ""],
                                     ["赵六", "13900000006", "", "男", "", "", "", ""]])
    out = _import(client, h, "tenants", data, False)
    assert out["summary"]["imported"] == 1 and out["summary"]["failed"] == 1
    assert "文件内重复" in out["rows"][1]["errors"][0]["message"]
    out = _import(client, h, "tenants", data, False)
    assert out["summary"]["imported"] == 0 and out["summary"]["failed"] == 2
    assert "已存在同名同电话" in out["rows"][0]["errors"][0]["message"]
    items = client.get(f"{API}/tenants", headers=h, params={"keyword": "赵六"}).json()["data"]["items"]
    assert len(items) == 1 and items[0]["phone"] == "13900000006"

    # 合同按「姓名 + 规范化电话」匹配：带连字符的写法也能匹配到这份档案
    data = _xlsx_b(client, h, "合同", [["测试小院", "102", "赵六", "139 0000 0006", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "1", ""]])
    out = _import(client, h, "leases", data, True)
    assert out["summary"]["valid"] == 1, out


def test_lease_import_ambiguous_tenant_reports_error(client, admin, base_data):
    h = admin
    # 手工建档允许无证件号的同名同电话（历史上的重复档案就是这么来的）
    for _ in range(2):
        assert client.post(f"{API}/tenants", headers=h, json={"name": "钱七", "phone": "13900000007"}).status_code == 200
    data = _xlsx_b(client, h, "合同", [["测试小院", "102", "钱七", "13900000007", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "1", ""]])
    out = _import(client, h, "leases", data, False)
    assert out["summary"]["failed"] == 1 and out["summary"]["imported"] == 0
    assert "2 份租客档案" in out["rows"][0]["errors"][0]["message"]


def test_lease_import_uses_signing_rules(client, admin, base_data):
    """不可出租 / 时段重叠走签约所有者的判定（occupancy.is_rentable / find_overlaps）。"""
    h = admin
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "disabled"}).status_code == 200
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    data = _xlsx_b(client, h, "合同", [
        ["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30", "1000", "0", "月付", "1", ""],
        ["测试小院", "101", "张三", "13800000001", "2026-10-01", "2027-09-30", "1000", "0", "月付", "1", ""],
    ])
    out = _import(client, h, "leases", data, True)
    msgs = {r["row"]: " ".join(e["message"] for e in r["errors"]) for r in out["rows"]}
    assert "不可出租" in msgs[2]
    assert "已有合同" in msgs[3] or "生效中的合同" in msgs[3]
