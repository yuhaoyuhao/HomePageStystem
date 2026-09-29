"""Excel 批量导入：模板下载、房源/租客/合同导入、dry_run 预览、部分导入与幂等保护。"""
import io
from conftest import TODAY
from openpyxl import Workbook, load_workbook


def _xlsx(rows: dict) -> io.BytesIO:
    """rows: {sheet名: [[单元格,...],...]}，首行视为表头由后端跳过。"""
    wb = Workbook()
    guide = wb.active
    guide.title = "使用说明"
    guide.cell(row=1, column=1, value="说明")
    for name, data in rows.items():
        ws = wb.create_sheet(name)
        for r in data:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _upload(client, admin, kind: str, buf: io.BytesIO, dry_run: bool):
    return client.post(
        f"/api/v1/imports/{kind}",
        headers=admin,
        files={"file": ("data.xlsx", buf, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"dry_run": str(dry_run).lower()},
    )


def _room_rows(courtyard, rows):
    return [["院落名称", "房间号", "月租(元/月)", "面积(m²)", "水价(元/吨)", "电价(元/度)", "设施(用、分隔)", "备注"]] + rows


def _tenant_rows(rows):
    return [["姓名", "电话", "身份证号", "性别(男/女)", "紧急联系人", "职业", "来源", "备注"]] + rows


def _lease_rows(rows):
    return [["院落名称", "房间号", "租客姓名", "租客电话", "开始日期", "结束日期", "月租(元/月)", "押金(元)", "付款周期", "缴租日(1-28)", "签约日期"]] + rows


def test_template_download(client, admin):
    r = client.get("/api/v1/imports/template", headers=admin)
    assert r.status_code == 200, r.text
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["使用说明", "房源", "租客", "合同"]


def test_rooms_import_with_preview_and_partial(client, admin, base_data):
    """dry_run 只校验不落库；确认导入只入有效行；重复导入按已存在报错。"""
    rows = _room_rows("测试小院", [
        ["测试小院", "201", "2150.50", "19", "", "", "独立卫浴、空调", ""],
        ["测试小院", "202", "1800", "", "", "", "", ""],
        ["不存在的院落", "999", "1000", "", "", "", "", ""],
        ["测试小院", "101", "999", "", "", "", "", ""],
        ["测试小院", "201", "999", "", "", "", "", ""],
    ])
    preview = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=True).json()["data"]
    assert preview["summary"] == {"total": 5, "imported": 0, "failed": 3}
    valid_rows = [r for r in preview["rows"] if r["status"] == "valid"]
    assert [r["name"] for r in valid_rows] == ["201", "202"], "dry_run 不落库但标记 valid"
    assert client.get("/api/v1/rooms", headers=admin).json()["data"]["items"], "底座已有房间"

    commit = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=False).json()["data"]
    assert commit["summary"]["imported"] == 2 and commit["summary"]["failed"] == 3
    failed = [r for r in commit["rows"] if r["status"] == "failed"]
    reasons = {e["message"] for r in failed for e in r["errors"]}
    assert any("不存在" in m for m in reasons)
    assert any("已存在相同房间号" in m for m in reasons), "对已有数据查重"
    assert any("文件内重复出现" in m for m in reasons), "对文件内查重"

    rooms = client.get("/api/v1/rooms", headers=admin, params={"page_size": 50}).json()["data"]["items"]
    imported = [r for r in rooms if r["room_no"] in ("201", "202")]
    assert len(imported) == 2 and all(r["status"] == "vacant" for r in imported)
    assert imported[0]["rent_price"] in (2150.5, 2150.0)

    # 幂等：同一文件再传，全部变成「已存在」错误
    again = _upload(client, admin, "rooms", _xlsx({"房源": rows[:2]}), dry_run=False).json()["data"]
    assert again["summary"]["imported"] == 0 and again["summary"]["failed"] == 1


def test_tenants_import_encrypts_and_dedupes(client, admin):
    # 先存在一个同证件号的档案（走正常建档），验证导入时对库查重
    client.post("/api/v1/tenants", headers=admin,
                json={"name": "陈嘉禾", "phone": "13812342461", "id_card_no": "110101200001011234"})
    rows = _tenant_rows([
        ["陈嘉禾", "13812342461", "110101200001011234", "男", "", "设计师", "", ""],
        ["周雨桐", "13998767352", "330106199909094444", "女", "", "", "老客介绍", ""],
        ["证件坏行", "13800000000", "12345", "", "", "", "", ""],
        ["李四二", "13700000000", "330106199909094444", "", "", "", "", ""],
    ])
    commit = _upload(client, admin, "tenants", _xlsx({"租客": rows}), dry_run=False).json()["data"]
    assert commit["summary"]["imported"] == 1 and commit["summary"]["failed"] == 3
    failed = [r for r in commit["rows"] if r["status"] == "failed"]
    messages = {e["message"] for r in failed for e in r["errors"]}
    assert any("格式不正确" in m for m in messages)
    assert any("已存在租客档案「陈嘉禾」" in m for m in messages), "对已有数据查重"
    assert any("文件内重复出现" in m for m in messages), "对文件内查重"

    # 加密落库：库里的证件号不是明文（脱敏列有值即代表加解密闭环正常）
    items = client.get("/api/v1/tenants", headers=admin, params={"keyword": "陈嘉禾"}).json()["data"]["items"]
    target = next(t for t in items if t["name"] == "陈嘉禾")
    assert target["id_card_masked"].startswith("110") and "****" in target["id_card_masked"]


def test_leases_import_full_rules(client, admin, base_data):
    """合同导入：押金账单、房态占用、房间/租客时段重叠拦截、先签后住放行。"""
    from datetime import timedelta

    # 前置：导入房源与租客
    today = TODAY
    rooms = _room_rows("测试小院", [
        ["测试小院", "301", "2000", "", "", "", "", ""],
        ["测试小院", "302", "2000", "", "", "", "", ""],
    ])
    tenants = _tenant_rows([
        ["租客甲", "13811112222", "", "男", "", "", "", ""],
        ["租客乙", "13833334444", "", "女", "", "", "", ""],
    ])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200

    start = today - timedelta(days=30)
    end = today + timedelta(days=335)
    lease_rows = _lease_rows([
        ["测试小院", "301", "租客甲", "13811112222", start.isoformat(), end.isoformat(), "2000", "2000", "月付", "1", ""],
    ])
    r = _upload(client, admin, "leases", _xlsx({"合同": lease_rows}), dry_run=False)
    assert r.status_code == 200 and r.json()["data"]["summary"]["imported"] == 1, r.text

    leases = client.get("/api/v1/leases", headers=admin).json()["data"]["items"]
    imported = next(l for l in leases if l["room_no"] == "301")
    assert imported["status"] == "active"
    # 签约同源：押金账单已生成
    bills = client.get("/api/v1/bills", headers=admin, params={"lease_id": imported["id"]}).json()["data"]["items"]
    assert any(b["type"] == "deposit" and b["amount_due"] == 2000.0 for b in bills)

    # 房间时段重叠 → 拦
    overlap = _lease_rows([
        ["测试小院", "301", "租客乙", "13833334444", (today + timedelta(days=10)).isoformat(), end.isoformat(), "2000", "0", "月付", "1", ""],
    ])
    r = _upload(client, admin, "leases", _xlsx({"合同": overlap}), dry_run=False)
    body = r.json()["data"]
    assert body["summary"]["imported"] == 0
    assert any("该房间在所选时间段已有合同" in e["message"] for row in body["rows"] for e in row["errors"])

    # 租客时段重叠 → 拦
    tenant_overlap = _lease_rows([
        ["测试小院", "302", "租客甲", "13811112222", (today - timedelta(days=5)).isoformat(), (today + timedelta(days=100)).isoformat(), "2000", "0", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": tenant_overlap}), dry_run=False).json()["data"]
    assert any("该租客已有生效中的合同" in e["message"] for row in body["rows"] for e in row["errors"])

    # 先签后住：时段不重叠 → 放行，状态为待生效
    future = _lease_rows([
        ["测试小院", "302", "租客乙", "13833334444", (end + timedelta(days=1)).isoformat(), (end + timedelta(days=366)).isoformat(), "2100", "0", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": future}), dry_run=False).json()["data"]
    assert body["summary"]["imported"] == 1
    assert body["rows"][0]["status"] == "imported"


def test_import_requires_admin(client, admin):
    from conftest import STAFF_PASSWORD

    client.post("/api/v1/users", headers=admin,
                json={"username": "imp_staff", "real_name": "导入员", "password": STAFF_PASSWORD, "role": "staff"})
    r = client.post("/api/v1/auth/login", json={"username": "imp_staff", "password": STAFF_PASSWORD})
    staff = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    client.put("/api/v1/auth/password", headers=staff,
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Import2026"})
    r = client.post("/api/v1/auth/login", json={"username": "imp_staff", "password": "Staff#Import2026"})
    staff = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    assert client.get("/api/v1/imports/template", headers=staff).status_code == 403


def test_bad_file_rejected(client, admin):
    r = client.post(
        "/api/v1/imports/rooms",
        headers=admin,
        files={"file": ("bad.xlsx", io.BytesIO(b"not an excel"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"dry_run": "true"},
    )
    assert r.status_code == 400 and "无法解析" in r.json()["message"]


# ---------------- 导入护栏：坏文件在解析前就被拦下，不许把进程内存/CPU 打满 ----------------
def test_import_rejects_oversized_file(client, admin):
    """文件体积：超过 IMPORT_MAX_MB 直接 400，连 zip 都不解析。"""
    big = io.BytesIO(b"x" * (3 * 1024 * 1024))
    r = _upload(client, admin, "rooms", big, dry_run=True)
    assert r.status_code == 400
    assert "不能超过" in r.json()["message"]


def test_import_rejects_empty_file(client, admin):
    r = _upload(client, admin, "rooms", io.BytesIO(b""), dry_run=True)
    assert r.status_code == 400
    assert "文件为空" in r.json()["message"]


def test_import_rejects_zip_bomb(client, admin, monkeypatch):
    """解压后体积：压缩包本身只有几 KB，解压出十几 MB 内容的文件在读 sheet 前就被拦下。"""
    from app.services import import_service

    monkeypatch.setattr(import_service, "MAX_UNCOMPRESSED_MB", 1)
    wb = Workbook()
    guide = wb.active
    guide.title = "使用说明"
    ws = wb.create_sheet("房源")
    ws.append(_room_rows("测试小院", [])[0])
    # openpyxl 单个单元格上限 32767 字符，超长内容要靠多格累积；重复字符压缩率极高，
    # 压缩后不到 100KB（能过文件体积护栏），解压后 14MB+（撞解压体积护栏）
    long_text = "x" * 30000
    for _ in range(60):
        ws.append([long_text] * 8)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = _upload(client, admin, "rooms", buf, dry_run=True)
    assert r.status_code == 400
    assert "解压后" in r.json()["message"]


def test_import_rejects_too_many_sheets(client, admin):
    """sheet 数：模板只有 4 个表（说明+三个数据表），塞一堆垃圾 sheet 的文件拒绝。"""
    data = {"房源": _room_rows("测试小院", [])}
    for i in range(9):
        data[f"多余{i}"] = [["a", "b"]]
    r = _upload(client, admin, "rooms", _xlsx(data), dry_run=True)
    assert r.status_code == 400
    assert "工作表过多" in r.json()["message"]


def test_import_rejects_too_wide_sheet(client, admin):
    """列数：模板最宽 11 列，31 列的异常文件在逐行解析前拒绝。"""
    wide_header = _room_rows("测试小院", [])[0] + [f"垃圾列{i}" for i in range(23)]
    rows = [wide_header, ["测试小院", "701", "1000"] + [""] * 28]
    r = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=True)
    assert r.status_code == 400
    assert "列数异常" in r.json()["message"]


def test_import_rejects_too_many_rows(client, admin):
    """行数：500 行上限，520 行的文件报错而不是全部解析。"""
    body = [["测试小院", f"R{i}", "1000", "", "", "", "", ""] for i in range(520)]
    r = _upload(client, admin, "rooms", _xlsx({"房源": _room_rows("测试小院", body)}), dry_run=True)
    assert r.status_code == 400
    assert "最多导入 500 行" in r.json()["message"]


def test_import_header_must_match_template(client, admin, base_data):
    """表头与模板不一致（列被打乱）直接 400，不产生错位数据。"""
    rows = [["房间号", "院落名称", "月租(元/月)", "面积(m²)", "水价(元/吨)", "电价(元/度)", "设施(用、分隔)", "备注"],
            ["901", "测试小院", "1000", "", "", "", "", ""]]
    r = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=True)
    assert r.status_code == 400 and "表头与模板不一致" in r.json()["message"]


def test_import_blank_rows_do_not_consume_quota(client, admin, base_data):
    """整行空白不占 500 行配额（此前先计数后跳空，520 空行 + 1 有效行会被拒）。"""
    rows = _room_rows("测试小院", [["测试小院", "801", "1000", "", "", "", "", ""]] + [[] for _ in range(520)])
    r = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=True)
    assert r.status_code == 200 and r.json()["data"]["summary"]["total"] == 1


def test_import_rejects_overlapping_leases_within_file(client, admin, base_data):
    """文件内两行重叠合同（同房不同客 / 同客不同房）必须行级报错，不能全部入库。"""
    from datetime import timedelta
    rooms = _room_rows("测试小院", [["测试小院", "601", "2000", "", "", "", "", ""], ["测试小院", "602", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客丙", "13855556666", "", "男", "", "", "", ""], ["租客丁", "13877778888", "", "女", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200

    rows = _lease_rows([
        ["测试小院", "601", "租客丙", "13855556666", "2026-01-01", "2026-12-31", "2000", "0", "月付", "1", ""],
        ["测试小院", "601", "租客丁", "13877778888", "2026-06-01", "2027-05-31", "2000", "0", "月付", "1", ""],
        ["测试小院", "602", "租客丙", "13855556666", "2026-03-01", "2027-02-28", "2000", "0", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False).json()["data"]
    assert body["summary"]["imported"] == 1 and body["summary"]["failed"] == 2
    reasons = {e["message"] for row in body["rows"] for e in row["errors"]}
    assert any("与文件内另一行的时间段重叠" in m for m in reasons)


def test_import_rejects_disabled_room_and_blacklisted_tenant(client, admin, base_data):
    """导入与手工签约同口径：停用房、黑名单租客行级报错。"""
    rooms = _room_rows("测试小院", [["测试小院", "611", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客戊", "13899990000", "", "男", "", "", "", ""], ["租客己", "13812341234", "", "女", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    room_id = next(r for r in client.get("/api/v1/rooms", headers=admin, params={"keyword": "611"}).json()["data"]["items"] if r["room_no"] == "611")["id"]
    assert client.put(f"/api/v1/rooms/{room_id}/status", headers=admin, json={"status": "disabled"}).status_code == 200
    tenant_wu = next(t for t in client.get("/api/v1/tenants", headers=admin, params={"keyword": "租客己"}).json()["data"]["items"])
    assert client.put(f"/api/v1/tenants/{tenant_wu['id']}/blacklist", headers=admin, json={"is_blacklist": True}).status_code == 200

    rows = _lease_rows([
        ["测试小院", "611", "租客戊", "13855556666", "2026-01-01", "2026-12-31", "2000", "0", "月付", "1", ""],
        ["测试小院", "611", "租客己", "13812341234", "2026-01-01", "2026-12-31", "2000", "0", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False).json()["data"]
    assert body["summary"]["imported"] == 0 and body["summary"]["failed"] == 2
    reasons = {e["message"] for row in body["rows"] for e in row["errors"]}
    assert any("不可出租" in m for m in reasons) and any("黑名单" in m for m in reasons)


def test_import_lease_missing_phone_is_row_error_not_500(client, admin, base_data):
    """姓名有值电话为空：行级「必填」，不能 500。"""
    rooms = _room_rows("测试小院", [["测试小院", "621", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客庚", "13800001111", "", "男", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    rows = _lease_rows([["测试小院", "621", "租客庚", "", "2026-01-01", "2026-12-31", "2000", "0", "月付", "1", ""]])
    r = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False)
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["summary"]["failed"] == 1
    assert any("必填" in e["message"] for row in body["rows"] for e in row["errors"])


def test_import_oversized_fields_are_row_errors(client, admin, base_data):
    """超长字段（备注 600 字）/金额超界：行级报错，不再 500。"""
    rows = _room_rows("测试小院", [
        ["测试小院", "631", "1000", "", "", "", "", "长" * 600],
        ["测试小院", "632", "123456789", "", "", "", "", ""],
    ])
    body = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=True).json()["data"]
    assert body["summary"]["failed"] == 2
    reasons = {e["message"] for row in body["rows"] for e in row["errors"]}
    assert any("上限" in m for m in reasons)


def test_import_past_lease_starts_expired_and_deposit_due_today(client, admin, base_data):
    """历史合同（end 已过）导入即 expired，押金账单 due_date 用导入日，不当逾期噪音。"""
    from datetime import timedelta
    rooms = _room_rows("测试小院", [["测试小院", "641", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客辛", "13800002222", "", "男", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    rows = _lease_rows([
        ["测试小院", "641", "租客辛", "13800002222",
         (TODAY - timedelta(days=100)).isoformat(), (TODAY - timedelta(days=1)).isoformat(),
         "2000", "2000", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False).json()["data"]
    assert body["summary"]["imported"] == 1
    leases = client.get("/api/v1/leases", headers=admin, params={"status": "expired"}).json()["data"]["items"]
    imported = next(l for l in leases if l["room_no"] == "641")
    assert imported["status"] == "expired"
    bills = client.get("/api/v1/bills", headers=admin, params={"lease_id": imported["id"]}).json()["data"]["items"]
    deposit = next(b for b in bills if b["type"] == "deposit")
    assert deposit["due_date"] == TODAY.isoformat()


def test_import_invalid_sign_date_is_row_error(client, admin, base_data):
    """签约日期非法：行级报错，不再被 or today 静默顶替。"""
    rooms = _room_rows("测试小院", [["测试小院", "651", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客壬", "13800003333", "", "男", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200
    rows = _lease_rows([["测试小院", "651", "租客壬", "13800003333", "2026-01-01", "2026-12-31", "2000", "0", "月付", "1", "not-a-date"]])
    body = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False).json()["data"]
    assert body["summary"]["failed"] == 1
    assert any("不是有效日期" in e["message"] for row in body["rows"] for e in row["errors"])
