"""审查修复（B 组）的回归用例：报修账单跟随、删除护栏、入参上限、导入 NaN/去重、
房间搜索计数、日志日期参数、管理员删除、提醒天数即时生效、初始口令不进日志。

TEST_TODAY=2026-09-29。
"""
import io
import logging

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import app

API = "/api/v1"


@pytest.fixture()
def raw(client):
    """不把服务端异常抛进测试，500 以真实响应出现。"""
    return TestClient(app, raise_server_exceptions=False)


def sign(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _xlsx(client, h, sheet, rows):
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


# ---------- 13. 报修账单跟随工单 ----------
def test_repair_bill_follows_bearer_cost_and_cancel(client, admin, base_data):
    h, room = admin, base_data["room1"]
    sign(client, h, room, base_data["tenant_id"], "2026-09-01", "2027-08-31")
    oid = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "砸坏门"}).json()["data"]["id"]
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "cost": "100", "cost_bearer": "tenant"})
    bill_id = r.json()["data"]["bill_id"]
    assert bill_id

    # 重开并改费用：账单金额跟随，仍是同一张单
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing", "cost": "150"})
    assert r.status_code == 200, r.text
    bill = client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]
    assert bill["amount_due"] == 150 and bill["status"] == "unpaid"

    # 改为房东承担 + 300，再完成：租客账单作废，不再重复出单
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"cost_bearer": "landlord", "cost": "300"})
    assert r.status_code == 200, r.text
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["bill_id"] == bill_id
    assert client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]["status"] == "voided"
    summ = client.get(f"{API}/repairs", headers=h).json()["data"]["summary"]
    assert summ["landlord_cost_total"] == 300

    # 再改回租客承担：重新出一张有效账单
    client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "cost_bearer": "tenant"})
    new_bill_id = r.json()["data"]["bill_id"]
    assert new_bill_id and new_bill_id != bill_id
    new_bill = client.get(f"{API}/bills/{new_bill_id}", headers=h).json()["data"]
    assert new_bill["amount_due"] == 300 and new_bill["status"] == "unpaid"
    # 只改处理结果文字不出新单
    client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "result": "已更换门锁"})
    assert r.json()["data"]["bill_id"] == new_bill_id

    # 取消路径：账单作废
    oid2 = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "误报"}).json()["data"]["id"]
    b2 = client.put(f"{API}/repairs/{oid2}", headers=h,
                    json={"status": "done", "cost": "50", "cost_bearer": "tenant"}).json()["data"]["bill_id"]
    client.put(f"{API}/repairs/{oid2}", headers=h, json={"status": "processing"})
    r = client.put(f"{API}/repairs/{oid2}", headers=h, json={"status": "cancelled"})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/bills/{b2}", headers=h).json()["data"]["status"] == "voided"


def test_repair_bill_with_payment_blocks_changes(client, admin, base_data):
    h, room = admin, base_data["room1"]
    sign(client, h, room, base_data["tenant_id"], "2026-09-01", "2027-08-31")
    oid = client.post(f"{API}/repairs", headers=h, json={"room_id": room, "title": "水管"}).json()["data"]["id"]
    bill_id = client.put(f"{API}/repairs/{oid}", headers=h,
                         json={"status": "done", "cost": "100", "cost_bearer": "tenant"}).json()["data"]["bill_id"]
    r = client.post(f"{API}/bills/{bill_id}/pay", headers=h, json={"amount": "40", "pay_method": "cash"})
    assert r.status_code == 200, r.text

    for body in ({"status": "processing", "cost_bearer": "landlord"},
                 {"status": "processing", "cost": "80"},
                 {"status": "cancelled"}):
        client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "processing"})
        r = client.put(f"{API}/repairs/{oid}", headers=h, json=body)
        assert r.status_code == 400, (body, r.text)
        assert r.json()["error"] == "repair_bill_has_payments"
        assert "退款" in r.json()["message"]
    bill = client.get(f"{API}/bills/{bill_id}", headers=h).json()["data"]
    assert bill["amount_due"] == 100 and bill["status"] != "voided"
    # 不动承担方/费用的编辑照常通过
    r = client.put(f"{API}/repairs/{oid}", headers=h, json={"status": "done", "result": "已修好"})
    assert r.status_code == 200, r.text


# ---------- 25. 有抄表 / 报修记录的空房删除 ----------
def test_delete_room_with_meter_reading_rejected(client, admin, base_data, raw):
    r = client.post(f"{API}/meter-readings", headers=admin,
                    json={"room_id": base_data["room2"], "meter_type": "electric", "reading": "10", "billing_month": "2026-09"})  # 水表不再新录（ADR-0010），用电表
    assert r.status_code == 200, r.text
    r = raw.delete(f"{API}/rooms/{base_data['room2']}", headers=admin)
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "room_has_records" and "抄表记录" in r.json()["message"]


def test_delete_room_with_repair_rejected(client, admin, base_data, raw):
    r = client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room2"], "title": "空房漏水"})
    assert r.status_code == 200, r.text
    r = raw.delete(f"{API}/rooms/{base_data['room2']}", headers=admin)
    assert r.status_code == 400, r.text
    assert "报修工单" in r.json()["message"]


def test_delete_clean_room_still_allowed(client, admin, base_data):
    assert client.delete(f"{API}/rooms/{base_data['room2']}", headers=admin).status_code == 200


# ---------- 26. 手工入口字段上限 ----------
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


def test_blacklist_remark_total_and_room_bad_courtyard(client, admin, base_data, raw):
    tid = base_data["tenant_id"]
    r = raw.put(f"{API}/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "欠" * 501})
    assert r.status_code == 422, r.text
    # 单次合规但累加超过 500
    assert client.put(f"{API}/tenants/{tid}/blacklist", headers=admin,
                      json={"is_blacklist": True, "remark": "欠" * 400}).status_code == 200
    r = raw.put(f"{API}/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": False, "remark": "还" * 200})
    assert r.status_code == 400 and r.json()["error"] == "tenant_remark_too_long", r.text
    # 被拒时黑名单状态不变
    t = client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]
    assert t["is_blacklist"] is True and len(t["remark"]) == 400

    r = raw.put(f"{API}/rooms/{base_data['room1']}", headers=admin,
                json={"courtyard_id": 999999, "room_no": "101", "rent_price": "1"})
    assert r.status_code == 404 and r.json()["error"] == "courtyard_not_found", r.text


# ---------- 27. 导入 NaN / inf ----------
def test_import_nan_inf_row_level(client, admin, base_data):
    h = admin
    data = _xlsx(client, h, "房源", [["测试小院", "201", "NaN", "", "", "", "", ""],
                                     ["测试小院", "202", "1000", "inf", "", "", "", ""],
                                     ["测试小院", "203", "1000", "", "", "", "", ""]])
    for dry in (True, False):
        out = _import(client, h, "rooms", data, dry)
        rows = {r["row"]: r for r in out["rows"]}
        assert rows[2]["status"] == "failed" and "不是有效数字" in rows[2]["errors"][0]["message"]
        assert rows[3]["status"] == "failed"
        assert rows[4]["status"] == ("valid" if dry else "imported")

    data = _xlsx(client, h, "合同", [["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "inf", ""],
                                     ["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30",
                                      "1000", "nan", "月付", "1", ""]])
    for dry in (True, False):
        out = _import(client, h, "leases", data, dry)
        assert out["summary"]["failed"] == 2, out
        msgs = [e["message"] for r in out["rows"] for e in r["errors"]]
        assert any("1-28" in m for m in msgs) and any("不是有效数字" in m for m in msgs)


# ---------- 28. 无证件号租客重复导入 / 合同匹配多份档案 ----------
def test_tenant_reimport_without_id_card_dedup(client, admin, base_data):
    h = admin
    data = _xlsx(client, h, "租客", [["赵六", "139-0000-0006", "", "男", "", "", "", ""],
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
    data = _xlsx(client, h, "合同", [["测试小院", "102", "赵六", "139 0000 0006", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "1", ""]])
    out = _import(client, h, "leases", data, True)
    assert out["summary"]["valid"] == 1, out


def test_lease_import_ambiguous_tenant_reports_error(client, admin, base_data):
    h = admin
    # 手工建档允许无证件号的同名同电话（历史上的重复档案就是这么来的）
    for _ in range(2):
        assert client.post(f"{API}/tenants", headers=h, json={"name": "钱七", "phone": "13900000007"}).status_code == 200
    data = _xlsx(client, h, "合同", [["测试小院", "102", "钱七", "13900000007", "2026-10-01", "2027-09-30",
                                      "1000", "0", "月付", "1", ""]])
    out = _import(client, h, "leases", data, False)
    assert out["summary"]["failed"] == 1 and out["summary"]["imported"] == 0
    assert "2 份租客档案" in out["rows"][0]["errors"][0]["message"]


def test_lease_import_uses_signing_rules(client, admin, base_data):
    """不可出租 / 时段重叠走签约所有者的判定（occupancy.is_rentable / find_overlaps）。"""
    h = admin
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "disabled"}).status_code == 200
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    data = _xlsx(client, h, "合同", [
        ["测试小院", "102", "张三", "13800000001", "2026-10-01", "2027-09-30", "1000", "0", "月付", "1", ""],
        ["测试小院", "101", "张三", "13800000001", "2026-10-01", "2027-09-30", "1000", "0", "月付", "1", ""],
    ])
    out = _import(client, h, "leases", data, True)
    msgs = {r["row"]: " ".join(e["message"] for e in r["errors"]) for r in out["rows"]}
    assert "不可出租" in msgs[2]
    assert "已有合同" in msgs[3] or "生效中的合同" in msgs[3]


# ---------- 43. 房间关键字搜索 total ----------
def test_room_keyword_total_not_inflated(client, admin, base_data):
    h, room = admin, base_data["room1"]
    lid = sign(client, h, room, base_data["tenant_id"], "2026-09-01", "2026-12-31")
    assert client.post(f"{API}/leases/{lid}/renew", headers=h, json={"end_date": "2027-12-31"}).status_code == 200
    kw = client.get(f"{API}/rooms", headers=h, params={"keyword": "张三"}).json()["data"]
    assert kw["total"] == 1 and [i["id"] for i in kw["items"]] == [room]
    by_no = client.get(f"{API}/rooms", headers=h, params={"keyword": "102"}).json()["data"]
    assert by_no["total"] == 1


# ---------- 44. 日志日期参数 ----------
def test_logs_bad_date_is_422(client, admin, base_data, raw):
    r = raw.get(f"{API}/logs", headers=admin, params={"start_date": "2026/09/01"})
    assert r.status_code == 422 and "参数错误" in r.json()["message"], r.text
    r = client.get(f"{API}/logs", headers=admin, params={"start_date": "2026-01-01", "end_date": "2099-12-31"})
    assert r.status_code == 200 and r.json()["data"]["total"] > 0


# ---------- 45. 删除已停用的管理员 ----------
def test_delete_disabled_admin_allowed(client, admin, base_data):
    r = client.post(f"{API}/users", headers=admin,
                    json={"username": "admin2", "real_name": "二号", "password": "Passw0rd!x", "role": "admin"})
    uid = r.json()["data"]["id"]
    assert client.put(f"{API}/users/{uid}", headers=admin, json={"status": 0}).status_code == 200
    r = client.delete(f"{API}/users/{uid}", headers=admin)
    assert r.status_code == 200, r.text


# ---------- 46. 提醒天数当天生效 + 值校验 ----------
def test_reminder_days_applies_today_and_validated(client, admin, base_data):
    h = admin
    lid = sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2026-11-15")
    assert client.get(f"{API}/leases/{lid}", headers=h).json()["data"]["status"] == "active"
    assert client.put(f"{API}/config", headers=h, json={"items": {"reminder_days": "60"}}).status_code == 200
    assert client.get(f"{API}/leases/{lid}", headers=h).json()["data"]["status"] == "expiring"

    for bad in ("abc", "0", "366", ""):
        r = client.put(f"{API}/config", headers=h, json={"items": {"reminder_days": bad}})
        assert r.status_code == 400 and r.json()["error"] == "config_value_invalid", (bad, r.text)
    r = client.put(f"{API}/config", headers=h, json={"items": {"overdue_grace_days": "91"}})
    assert r.status_code == 400
    r = client.put(f"{API}/config", headers=h, json={"items": {"company_name": "  "}})
    assert r.status_code == 400
    cfg = client.get(f"{API}/config", headers=h).json()["data"]
    assert cfg["reminder_days"]["value"] == "60"


# ---------- 47. 初始管理员口令不进日志 ----------
def test_init_admin_password_not_logged(client, caplog):
    from app.core.database import SessionLocal
    from app.core.init_db import init_db
    from app.models.models import SysUser

    db = SessionLocal()
    try:
        db.query(SysUser).delete()
        db.commit()
    finally:
        db.close()
    with caplog.at_level(logging.INFO, logger="app.init"):
        init_db()
    text = caplog.text
    assert "已创建默认管理员" in text
    assert "admin123" not in text


# ---------- 48. 手工改房态 ----------
def test_room_status_change_respects_leases(client, admin, base_data):
    h = admin
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "repairing"}).status_code == 200
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "vacant"}).status_code == 200
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    r = client.put(f"{API}/rooms/{base_data['room1']}/status", headers=h, json={"status": "disabled"})
    assert r.status_code == 400 and r.json()["error"] == "room_occupied"


# ---------- 追加：房间详情 rentable ----------
def test_room_detail_rentable_flag(client, admin, base_data):
    h = admin
    d = client.get(f"{API}/rooms/{base_data['room2']}/detail", headers=h).json()["data"]
    assert d["rentable"] is True and d["room"]["rentable"] is True
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "disabled"}).status_code == 200
    assert client.get(f"{API}/rooms/{base_data['room2']}/detail", headers=h).json()["data"]["rentable"] is False
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    assert client.get(f"{API}/rooms/{base_data['room1']}/detail", headers=h).json()["data"]["rentable"] is False

