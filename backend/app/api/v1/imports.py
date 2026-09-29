"""Excel 批量导入：模板下载 + 房源/租客/在履合同导入（仅管理员）。

两段式流程：dry_run=true 只做逐行校验返回报告（预览），确认后 dry_run=false
入库有效行、跳过失败行。合同导入会像手动签约一样生成押金账单并同步房态。
"""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.exc import IntegrityError
from openpyxl import Workbook
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.deps import require_admin
from ...core.response import ok
from ...domain.enums import LIVE_LEASE_STATUSES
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


def _commit_with_row_level_fallback(db, rows, validate_fn, insert_fn):
    """首跑提交；撞唯一约束（并发导入同一文件等）时回滚重新校验。

    第二遍校验能看到对方已提交的数据，冲突行自然转为行级错误——
    兑现「重复导入不会产生脏数据，冲突按行报出」的承诺，而不是 500。
    """
    valid, failed = validate_fn(db, rows)
    try:
        insert_fn(valid)
        db.commit()
        return valid, failed
    except IntegrityError:
        db.rollback()
        valid, failed = validate_fn(db, rows)
        insert_fn(valid)
        db.commit()
        return valid, failed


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
        def insert(items):
            for item in items:
                db.add(Room(
                    courtyard_id=item["courtyard_id"], room_no=item["room_no"],
                    rent_price=item["rent"], area=item["area"],
                    water_price=item["water"], electric_price=item["electric"],
                    facilities=item["facilities"], remark=item["remark"], status="vacant",
                ))
        valid, failed = _commit_with_row_level_fallback(db, rows, import_service.validate_rooms, insert)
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
        def insert(items):
            for item in items:
                db.add(Tenant(
                    name=item["name"], phone=item["phone"] or None,
                    id_card_no=encrypt_text(item["id_card"]) if item["id_card"] else None,
                    id_card_hash=digest(item["id_card"]) if item["id_card"] else None,
                    gender=item["gender"], emergency_contact=item["emergency"],
                    occupation=item["occupation"], source=item["source"], remark=item["remark"],
                ))
        valid, failed = _commit_with_row_level_fallback(db, rows, import_service.validate_tenants, insert)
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
    race_failed = []
    today_ = today()
    if not dry_run:
        def insert(items):
            for item in items:
                # 行锁 + 复核：校验阶段只查了 DB，行间重叠已拦；这里是并发维度——
                # 另一个请求（导入或手动签约）可能在我们校验后提交了重叠合同。
                # 锁定房/客行（先房后客，与 create_lease 同序）后在锁内复核。
                db.query(Room).filter(Room.id == item["room_id"]).with_for_update().first()
                db.query(Tenant).filter(Tenant.id == item["tenant_id"]).with_for_update().first()
                room_overlap = db.query(Lease).filter(
                    Lease.room_id == item["room_id"],
                    Lease.status.in_(LIVE_LEASE_STATUSES),
                    Lease.start_date <= item["end"], Lease.end_date >= item["start"],
                ).first()
                tenant_overlap = db.query(Lease).filter(
                    Lease.tenant_id == item["tenant_id"],
                    Lease.status.in_(LIVE_LEASE_STATUSES),
                    Lease.start_date <= item["end"], Lease.end_date >= item["start"],
                ).first()
                if room_overlap or tenant_overlap:
                    race_failed.append({
                        "row": item["row"], "status": "failed",
                        "name": f"{item['start']} 至 {item['end']}",
                        "errors": [{"field": "房间号", "message": f"与现有合同时段重叠（{(room_overlap or tenant_overlap).lease_no}，并发导入期间产生）"}],
                    })
                    continue
                lease = Lease(
                    lease_no=next_no(db, "HT"),
                    room_id=item["room_id"], tenant_id=item["tenant_id"],
                    start_date=item["start"], end_date=item["end"],
                    rent_price=item["rent"], deposit=item["deposit"],
                    payment_cycle=item["cycle"], payment_day=item["pay_day"],
                    sign_date=item["sign_date"],
                    status=("expired" if item["end"] < today_ else "active" if item["start"] <= today_ else "pending"),
                )
                db.add(lease)
                db.flush()
                deposit_bill = create_deposit_bill(db, lease)
                # 历史合同的押金账单 due_date 用导入日，避免立即落入逾期统计
                if deposit_bill is not None and item["start"] < today_:
                    deposit_bill.due_date = today_
                if item["room_id"] not in touched_rooms:
                    touched_rooms.append(item["room_id"])
        def run_import(items):
            insert(items)
            if touched_rooms:
                sync_rooms(db, touched_rooms)
        valid, failed = _commit_with_row_level_fallback(db, rows, import_service.validate_leases, run_import)
    results = ([{"row": v["row"], "status": "imported" if not dry_run else "valid",
                 "name": f"{v['start']} 至 {v['end']}", "errors": []} for v in valid]
               + [{"row": f["row"], "status": "failed", "name": f["name"], "errors": f["errors"]} for f in failed]
               + race_failed)
    results.sort(key=lambda r: r["row"])
    if not dry_run:
        log_op(db, user.id, "数据导入", "批量导入合同",
               {"总行数": len(rows), "导入": len(valid), "失败": len(failed)}, ip=client_ip(request))
        db.commit()
    return ok(_report(len(rows), results, []))
