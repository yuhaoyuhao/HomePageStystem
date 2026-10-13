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
from ...core.errors import ROOM_NOT_FOUND, AppError
from ...core.response import ok
from ...domain import limits
from ...models.models import Room, Tenant
from ...utils.timez import today
from ...services import import_service, lease_creation, locks, tenant_registry
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import run_lease_write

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
        "表头带 * 的是必填项，留空会在预览报告里标出「必填」并跳过该行",
        "房源 · 设施：用顿号分隔，如「独立卫浴、空调」",
        "租客 · 身份证号：可选；填了会做格式与查重校验，系统内加密存储",
        "合同 · 付款周期：只支持月付，可留空（留空按月付）；填季付 / 半年付 / 年付会报错。没有固定费用（网费等）列",
        f"合同 · 日期：开始 / 结束 / 签约日期须在 {limits.DATE_RANGE_TEXT} 之间；缴租日：每月 1-28 号",
        "合同 · 履约中时段不能与该房间或该租客的生效中合同重叠；到期未退（expired）不算重叠；"
        "房间上一份合同已退租的，开始日期不能早于其退租日（同日换租可以）",
    ]
    for i, text in enumerate(notes, start=1):
        guide.cell(row=i, column=1, value=text)

    for kind, sheet_name in import_service.SHEET_NAME.items():
        ws = wb.create_sheet(sheet_name)
        columns = import_service.SHEET_COLUMNS[kind]
        # 必填列在表头标 *，说明里给一句解释——表头的必填标记与校验层读的是同一份
        # SHEET_COLUMNS，不会在模板和校验之间漂移
        for pos, (header, _, required) in enumerate(columns, start=1):
            ws.cell(row=1, column=pos, value=f"{header} *" if required else header)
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

    返回 `(可入库行, 失败行, 入库时被判失败的行)`。第三项由 `insert_fn` **返回**
    而不是写进路由作用域的列表：以前 lease 路径靠闭包捕获 `race_failed` / `touched_rooms`
    两个列表，重试时必须手工 `.clear()` 再事后从 valid 里减掉 raced 行，否则第一遍的
    记录会带进第二遍的报告（第二遍明明成功，报告里却挂着失败行）。为此专门养了两个测试。
    现在 `insert_fn` 是纯的：输入 items，输出本轮被判失败的行，没有跨轮状态可泄漏。

    校验只在这里做一次。以前路由先校验一遍给 dry_run 用，非 dry_run 路径的结果
    立刻被这里覆盖——500 行合同表要白跑约 2000 条查询。
    """
    valid, failed = validate_fn(db, rows)
    try:
        raced = insert_fn(valid)
        db.commit()
        return valid, failed, raced
    except IntegrityError:
        db.rollback()
        valid, failed = validate_fn(db, rows)
        raced = insert_fn(valid)
        db.commit()
        return valid, failed, raced


def _report(total: int, results: list[dict], rows_log: list[dict]) -> dict:
    """汇总。`valid` 只在预览时有值（通过了校验但还没入库的行数）。

    分开报而不是把 valid 塞进 imported：预览阶段一行都没写进库，说「成功导入 N 行」
    是假的。但前端预览态要显示的恰恰是这个数——它此前去读 `imported`，而预览时恒为 0，
    于是「确认导入」按钮在一次干净的预览后根本不渲染，用户卡在预览这一步。
    """
    imported = sum(1 for r in results if r["status"] == "imported")
    valid = sum(1 for r in results if r["status"] == "valid")
    failed = sum(1 for r in results if r["status"] == "failed")
    return {"summary": {"total": total, "imported": imported, "valid": valid, "failed": failed},
            "rows": results, "log": rows_log}


def _run_import(db, rows, validate_fn, insert_fn, *, dry_run, user, request, label, name_of):
    """三个 sheet 共用的「校验 → 入库 → 出报告」流程。

    以前这三段（拼 results、排序、写操作日志、commit）在路由里各写一遍，只有
    label 和 name_of 不同。
    """
    if dry_run:
        valid, failed = validate_fn(db, rows)
        raced = []
    else:
        valid, failed, raced = _commit_with_row_level_fallback(db, rows, validate_fn, insert_fn)

    if raced:
        # raced 行已经以 failed 出现在报告里，必须从 valid 里摘除。留着就是同一行
        # 既 imported 又 failed，summary 变成自相矛盾的计数（total=1/imported=1/failed=1），
        # 房东以为合同已录入，实际库里没有。这条以前只在 lease 端点里手写。
        raced_rows = {r["row"] for r in raced}
        valid = [v for v in valid if v["row"] not in raced_rows]

    ok_status = "valid" if dry_run else "imported"
    results = (
        [{"row": v["row"], "status": ok_status, "name": name_of(v), "errors": []} for v in valid]
        + [{"row": f["row"], "status": "failed", "name": f["name"], "errors": f["errors"]} for f in failed]
        + raced
    )
    results.sort(key=lambda r: r["row"])
    if not dry_run:
        log_op(db, user.id, "数据导入", f"批量导入{label}",
               {"总行数": len(rows), "导入": len(valid), "失败": len(failed)}, ip=client_ip(request))
        db.commit()
    return ok(_report(len(rows), results, []))


@router.post("/rooms")
def import_rooms(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                 db: Session = Depends(get_db), user=Depends(require_admin)):
    def insert(items) -> list[dict]:
        for item in items:
            db.add(Room(
                courtyard_id=item["courtyard_id"], room_no=item["room_no"],
                rent_price=item["rent"], area=item["area"],
                water_price=item["water"], electric_price=item["electric"],
                facilities=item["facilities"], remark=item["remark"], status="vacant",
            ))
        return []

    return _run_import(
        db, import_service.read_rows(file.file, "rooms"), import_service.validate_rooms, insert,
        dry_run=dry_run, user=user, request=request, label="房源", name_of=lambda v: v["room_no"],
    )


@router.post("/tenants")
def import_tenants(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                   db: Session = Depends(get_db), user=Depends(require_admin)):
    def insert(items) -> list[dict]:
        for item in items:
            # 证件号查重已在 validate_tenants 整批做过；这里只组档案，加密与摘要同一处实现
            db.add(tenant_registry.build(dict(
                # phone 是 NOT NULL：空电话存空串（与手动建档一致）。转成 None 会撞
                # 约束，回滚重跑用同一份校验照样放行空值、再炸一次，整批 500。
                name=item["name"], phone=item["phone"],
                gender=item["gender"], emergency_contact=item["emergency"],
                occupation=item["occupation"], source=item["source"], remark=item["remark"],
            ), item["id_card"] or None))
        return []

    return _run_import(
        db, import_service.read_rows(file.file, "tenants"), import_service.validate_tenants, insert,
        dry_run=dry_run, user=user, request=request, label="租客", name_of=lambda v: v["name"],
    )


@router.post("/leases")
def import_leases(file: UploadFile = File(...), dry_run: bool = Form(False), request: Request = None,
                  db: Session = Depends(get_db), user=Depends(require_admin)):
    today_ = today()

    def insert(items) -> list[dict]:
        """逐行签约。行级错误收集在这里返回，不抛——一行坏数据不该毁掉整批。

        签约规则本身（可出租判定、行锁、两段重叠查询、初始状态、房态派生、押金账单）
        全在 `lease_creation.create_lease` 里，与页面签约同一个函数。校验阶段已经查过
        重叠，但那是事务外的快照：另一个请求（并发导入或手动签约）可能在我们校验之后
        提交了重叠合同，所以锁内还要再查一次——create_lease 每次调用都做这件事。
        """
        raced = []
        for item in items:
            # 整批在合同写锁里（run_lease_write），逐行签约各自按 房间 → 租客 → 合同 取锁
            locks.new_round(db)
            room = db.get(Room, item["room_id"])
            tenant = db.get(Tenant, item["tenant_id"])
            try:
                if room is None or tenant is None:
                    # 校验之后、插入之前房间或租客被删了。报行级错误而不是让
                    # db.get 返回 None 后面 AttributeError 500 掉整批。
                    raise AppError(400, "房间或租客不存在，请先导入房源与租客", ROOM_NOT_FOUND)
                lease_creation.create_lease(
                    db,
                    room=room,
                    tenant=tenant,
                    start_date=item["start"],
                    end_date=item["end"],
                    rent_price=item["rent"],
                    deposit=item["deposit"],
                    electric_deposit=item["electric_deposit"],
                    electric_deposit_unset=item["electric_deposit"] is None,
                    payment_cycle=item["cycle"],
                    payment_day=item["pay_day"],
                    sign_date=item["sign_date"],
                    today_=today_,
                    # 历史合同的押金账单应缴日用导入日，避免一建出来就落入逾期统计
                    deposit_due_date=today_ if item["start"] < today_ else None,
                )
            except AppError as e:
                # AppError 的文案在 detail（继承自 HTTPException），error 是机器码
                raced.append({
                    "row": item["row"], "status": "failed",
                    "name": f"{item['start']} 至 {item['end']}",
                    "errors": [{"field": "合同", "message": e.detail}],
                })
        return raced

    rows = import_service.read_rows(file.file, "leases")

    def work():
        result = _run_import(
            db, rows, import_service.validate_leases, insert,
            dry_run=dry_run, user=user, request=request, label="合同",
            name_of=lambda v: f"{v['start']} 至 {v['end']}",
        )
        if dry_run:
            # 预览不落库；校验里的加锁读（find_overlaps）随回滚在锁内释放
            db.rollback()
        return result

    # 合同导入整批持合同写入锁（G2 / BUG-NEW-01）：与页面签约、续约、退租、出账串行，
    # 逐行 create_lease 不再与并发签约交叉加锁死锁。预览也进锁：校验阶段的重叠查询是加锁读
    return run_lease_write(db, work)
