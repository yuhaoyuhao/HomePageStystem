"""Excel 批量导入：模板下载 + 房源/租客/在履合同导入（仅管理员）。

两段式流程：dry_run=true 只做逐行校验返回报告（预览），确认后 dry_run=false
入库有效行、跳过失败行。合同导入会像手动签约一样生成押金账单并同步房态。
"""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from openpyxl import Workbook
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.deps import require_admin
from ...core.response import ok
from ...models.models import Lease, Room, Tenant
from ...utils.crypto import digest, encrypt_text
from ...utils.timez import today
from ...services import import_service
from ...services.bill_service import create_deposit_bill
from ...services.occupancy import sync_rooms
from ...utils.seq import next_no
from ...services.audit import client_ip, log_op

router = APIRouter(prefix="/imports", tags=["数据导入"])

EXAMPLES = {
    "rooms": ["幸福小院", "101", "2380.00", "18", "", "", "独立卫浴、空调", "示例行，导入前请删除"],
    "tenants": ["陈嘉禾", "13812342461", "110101200001011234", "男", "陈父 13900001111", "设计师", "58同城", "示例行，导入前请删除"],
    "leases": ["幸福小院", "101", "陈嘉禾", "13812342461", "2026-09-01", "2027-08-31", "2380.00", "2380.00", "月付", "1", "2026-08-25"],
}


@router.get("/template")
def download_template(user=Depends(require_admin)):
    """下载导入模板：使用说明 + 房源 / 租客 / 合同三个待填表。"""
    wb = Workbook()

    guide = wb.active
    guide.title = "使用说明"
    guide.column_dimensions["A"].width = 90
    notes = [
        "填写步骤：",
        "1. 在系统的「房源管理」先创建院落（导入按院落名称匹配，找不到会报错）",
        "2. 按顺序填三个表：房源 → 租客 → 合同（合同要引用前两表的房间和租客）",
        "3. 蓝色示例行导入前请整行删除；整行空白会被自动跳过",
        "4. 在「系统设置 → 数据导入」分别上传同一个文件：先预览校验，确认无误再导入",
        "5. 重复导入同一文件不会产生脏数据：已存在的房间号 / 证件号 / 时段重叠会作为错误报出",
        "",
        "字段说明：",
        "房源 · 设施：用顿号分隔，如「独立卫浴、空调」",
        "租客 · 身份证号：可选；填了会做格式与查重校验，系统内加密存储",
        "合同 · 付款周期：月付 / 季付 / 半年付 / 年付；缴租日：每月 1-28 号",
        "合同 · 履约中时段不能与该房间或该租客的生效中合同重叠；到期未退（expired）不算重叠",
    ]
    for i, text in enumerate(notes, start=1):
        guide.cell(row=i, column=1, value=text)

    for kind, sheet_name in import_service.SHEET_NAME.items():
        ws = wb.create_sheet(sheet_name)
        columns = import_service.SHEET_COLUMNS[kind]
        for pos, (header, _, _) in enumerate(columns, start=1):
            ws.cell(row=1, column=pos, value=header)
            ws.column_dimensions[ws.cell(row=1, column=pos).column_letter].width = max(14, len(header) * 2)
        example = EXAMPLES[kind]
        for pos, value in enumerate(example, start=1):
            cell = ws.cell(row=2, column=pos, value=value)
            cell.font = cell.font.copy(color="4062C4")

    from io import BytesIO
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    from fastapi.responses import StreamingResponse
    from urllib.parse import quote
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('导入模板.xlsx')}"},
    )


def _report(total: int, results: list[dict], rows_log: list[dict]) -> dict:
    imported = sum(1 for r in results if r["status"] == "imported")
    failed = sum(1 for r in results if r["status"] == "failed")
    return {"summary": {"total": total, "imported": imported, "failed": failed},
            "rows": results, "log": rows_log}


@router.post("/rooms")
def import_rooms(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                 db: Session = Depends(get_db), user=Depends(require_admin)):
    rows = import_service.read_rows(file.file, "rooms")
    valid, failed = import_service.validate_rooms(db, rows)
    if not dry_run:
        for item in valid:
            db.add(Room(
                courtyard_id=item["courtyard_id"], room_no=item["room_no"],
                rent_price=item["rent"], area=item["area"],
                water_price=item["water"], electric_price=item["electric"],
                facilities=item["facilities"], remark=item["remark"], status="vacant",
            ))
        db.commit()
    results = ([{"row": v["row"], "status": "imported" if not dry_run else "valid", "name": v["room_no"], "errors": []} for v in valid]
               + [{"row": f["row"], "status": "failed", "name": f["name"], "errors": f["errors"]} for f in failed])
    results.sort(key=lambda r: r["row"])
    if not dry_run:
        log_op(db, user.id, "数据导入", "批量导入房源",
               {"总行数": len(rows), "导入": len(valid), "失败": len(failed)}, ip=client_ip(request))
        db.commit()
    return ok(_report(len(rows), results, []))


@router.post("/tenants")
def import_tenants(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                   db: Session = Depends(get_db), user=Depends(require_admin)):
    rows = import_service.read_rows(file.file, "tenants")
    valid, failed = import_service.validate_tenants(db, rows)
    if not dry_run:
        for item in valid:
            db.add(Tenant(
                name=item["name"], phone=item["phone"] or None,
                id_card_no=encrypt_text(item["id_card"]) if item["id_card"] else None,
                id_card_hash=digest(item["id_card"]) if item["id_card"] else None,
                gender=item["gender"], emergency_contact=item["emergency"],
                occupation=item["occupation"], source=item["source"], remark=item["remark"],
            ))
        db.commit()
    results = ([{"row": v["row"], "status": "imported" if not dry_run else "valid", "name": v["name"], "errors": []} for v in valid]
               + [{"row": f["row"], "status": "failed", "name": f["name"], "errors": f["errors"]} for f in failed])
    results.sort(key=lambda r: r["row"])
    if not dry_run:
        log_op(db, user.id, "数据导入", "批量导入租客",
               {"总行数": len(rows), "导入": len(valid), "失败": len(failed)}, ip=client_ip(request))
        db.commit()
    return ok(_report(len(rows), results, []))


@router.post("/leases")
def import_leases(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                  db: Session = Depends(get_db), user=Depends(require_admin)):
    rows = import_service.read_rows(file.file, "leases")
    valid, failed = import_service.validate_leases(db, rows)
    touched_rooms = []
    today_ = today()
    if not dry_run:
        for item in valid:
            lease = Lease(
                lease_no=next_no(db, "HT"),
                room_id=item["room_id"], tenant_id=item["tenant_id"],
                start_date=item["start"], end_date=item["end"],
                rent_price=item["rent"], deposit=item["deposit"],
                payment_cycle=item["cycle"], payment_day=item["pay_day"],
                sign_date=item["sign_date"],
                status="active" if item["start"] <= today_ else "pending",
            )
            db.add(lease)
            db.flush()
            create_deposit_bill(db, lease)
            if item["room_id"] not in touched_rooms:
                touched_rooms.append(item["room_id"])
        if touched_rooms:
            sync_rooms(db, touched_rooms)
        db.commit()
    results = ([{"row": v["row"], "status": "imported" if not dry_run else "valid",
                 "name": f"{v['start']} 至 {v['end']}", "errors": []} for v in valid]
               + [{"row": f["row"], "status": "failed", "name": f["name"], "errors": f["errors"]} for f in failed])
    results.sort(key=lambda r: r["row"])
    if not dry_run:
        log_op(db, user.id, "数据导入", "批量导入合同",
               {"总行数": len(rows), "导入": len(valid), "失败": len(failed)}, ip=client_ip(request))
        db.commit()
    return ok(_report(len(rows), results, []))
