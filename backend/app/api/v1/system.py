import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.database import get_db
from ...core.deps import bearer, get_current_user, require_admin, resolve_user
from ...core.errors import (
    AppError,
    BILL_GENERATE_BUSY,
    CONFIG_KEY_UNKNOWN,
    CONFIG_VALUE_INVALID,
    FILE_LINK_EXPIRED,
    FILE_NOT_FOUND,
    LAST_ADMIN,
    ROOM_NOT_FOUND,
    SELF_DELETION_FORBIDDEN,
    SELF_MANAGE_FORBIDDEN,
    UPLOAD_CONTENT_MISMATCH,
    UPLOAD_INVALID_TYPE,
    UPLOAD_TOO_LARGE,
    USER_EXISTS,
    USER_HAS_RECORDS,
    USER_NOT_FOUND,
)
from ...core.security import hash_password, sign_download_path, verify_download_path
from ...models.models import Lease, MeterReading, OperationLog, PaymentRecord, RepairOrder, SysConfig, SysUser, WaterCharge
from ...schemas.schemas import ConfigUpdateIn, ResetPasswordIn, SignFileIn, UserCreateIn, UserUpdateIn
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services import locks
from ...services import occupancy as occupancy_sync
from ...services.invariants import CHECK_GUIDANCE, alert_once, forget_summary, run_checks
from ...services.lease_lifecycle import sync_lease_status
from ...services.lease_write_lock import run_lease_write
from ...services.settings import (
    CONFIG_LABELS,
    INT_CONFIG_RANGES,
    KNOWN_CONFIG_KEYS,
    MONEY_CONFIG_RANGES,
    normalize_config_value,
)
from ...utils.timez import now
from ...domain import enums, limits

router = APIRouter(tags=["系统管理"])

user_router = APIRouter(prefix="/users", tags=["用户管理"])
log_router = APIRouter(prefix="/logs", tags=["操作日志"])
config_router = APIRouter(prefix="/config", tags=["系统参数"])


# ---------------- 用户管理 ----------------
# 操作人只存 ID、没有外键：删掉留过痕的用户，日志与收款流水就查不到是谁做的（ADR-0006 有关联即拒绝）
_USER_TRACES = (
    (OperationLog, OperationLog.user_id),
    (PaymentRecord, PaymentRecord.operator_id),
    (MeterReading, MeterReading.operator_id),
    (WaterCharge, WaterCharge.operator_id),
    (RepairOrder, RepairOrder.created_by),
)


def _has_traces(db: Session, user_id: int) -> bool:
    """删除用户的护栏：留过任何操作记录就不能删。用户列表据此下发 `deletable`，页面不摆注定被拒的删除按钮。"""
    return any(db.query(model.id).filter(column == user_id).first() is not None for model, column in _USER_TRACES)


def _user_serialize(u: SysUser, db: Session | None = None) -> dict:
    data = {
        "id": u.id,
        "username": u.username,
        "real_name": u.real_name,
        "phone": u.phone,
        "role": u.role,
        "status": u.status,
        "must_change_password": bool(u.must_change_password),
        "locked": bool(u.locked_until),
        "last_login_at": str(u.last_login_at) if u.last_login_at else None,
        "created_at": str(u.created_at or ""),
    }
    if db is not None:
        data["deletable"] = not _has_traces(db, u.id)
    return data


@user_router.get("")
def list_users(db: Session = Depends(get_db), user=Depends(require_admin)):
    users = db.query(SysUser).order_by(SysUser.id).all()
    # 用户表很小（几个到十几个账号），逐个查有无操作记录不会慢
    return ok([_user_serialize(u, db) for u in users])


@user_router.post("")
def create_user(body: UserCreateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    if db.query(SysUser).filter(SysUser.username == body.username.strip()).first():
        raise AppError(400, "登录名已存在", USER_EXISTS)
    u = SysUser(
        username=body.username.strip(),
        password_hash=hash_password(body.password),
        real_name=body.real_name,
        phone=body.phone,
        role=body.role,
        status=1,
        # 管理员设的初始密码只用于第一次登录，登录后必须自己改掉
        must_change_password=1,
    )
    db.add(u)
    try:
        db.flush()  # 拿 id 写日志，同一次提交（B-07）
    except IntegrityError:
        # 并发建同名用户撞 username 唯一键：查重在事务外，这里兜底（B-13）
        db.rollback()
        raise AppError(400, "登录名已存在", USER_EXISTS)
    log_op(db, user.id, "用户", "新建用户", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    db.refresh(u)
    return ok(_user_serialize(u))


@user_router.put("/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u, admins = locks.lock_admins_and_user(db, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    if u.id == user.id and (body.role is not None or body.status is not None):
        raise AppError(400, "不能修改自己的角色或状态", SELF_MANAGE_FORBIDDEN)
    data = body.model_dump(exclude_none=True)
    if u.role == "admin" and u.status == 1 and (data.get("role") == "staff" or data.get("status") == 0):
        if not any(other.id != u.id and other.role == "admin" and other.status == 1 for other in admins):
            raise AppError(400, "至少保留一名启用状态的管理员", LAST_ADMIN)
    for k, v in data.items():
        setattr(u, k, v)
    if "status" in data:
        # 启停都递增令牌版本：停用立刻踢下线；重新启用也不会让停用前的旧令牌复活
        u.token_version += 1
    if data.get("status") == 1:
        u.locked_until = None
        u.failed_attempts = 0
    log_op(db, user.id, "用户", "编辑用户", {"id": u.id, "username": u.username, "changes": list(data.keys())}, ip=client_ip(request))
    db.commit()
    db.refresh(u)
    return ok(_user_serialize(u))


@user_router.put("/{user_id}/reset-password")
def reset_password(user_id: int, body: ResetPasswordIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u = locks.lock_user(db, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    u.password_hash = hash_password(body.new_password)
    u.must_change_password = 1
    u.failed_attempts = 0
    u.locked_until = None
    # 递增令牌版本：被重置者手里的旧 access/refresh 令牌立即失效，
    # 否则重置密码挡不住已经拿到令牌的人
    u.token_version += 1
    log_op(db, user.id, "用户", "重置密码", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    return ok()


@user_router.put("/{user_id}/unlock")
def unlock_user(user_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u = db.get(SysUser, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    u.failed_attempts = 0
    u.locked_until = None
    log_op(db, user.id, "用户", "解除锁定", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    return ok(_user_serialize(u))


@user_router.delete("/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u, admins = locks.lock_admins_and_user(db, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    if u.id == user.id:
        raise AppError(400, "不能删除自己", SELF_DELETION_FORBIDDEN)
    # 只有删掉的是「启用中的管理员」才会减少可用管理员；删已停用的管理员不影响
    if (
        u.role == "admin"
        and u.status == 1
        and not any(other.id != u.id and other.role == "admin" and other.status == 1 for other in admins)
    ):
        raise AppError(400, "至少保留一名启用状态的管理员", LAST_ADMIN)
    if _has_traces(db, u.id):
        raise AppError(400, "该用户已有操作记录（日志、收款、抄表等），删除后无法追溯操作人，请改为停用", USER_HAS_RECORDS)
    log_op(db, user.id, "用户", "删除用户", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.delete(u)
    db.commit()
    return ok()


# ---------------- 操作日志 ----------------
# 日志明细是写日志时的原样字典；给房东看的时候翻成一句中文。键名与状态的中文都从这里 / domain 取，
# 认不出的键原样跳过（id、url 这类只对排查有用），不影响 `detail` 原文继续下发
_DETAIL_LABELS = {
    "name": "名称", "room_no": "房间", "lease_no": "合同", "lease_nos": "合同", "username": "登录名",
    "period": "账期", "bill_no": "账单", "order_no": "工单", "title": "问题", "tenant": "租客",
    "new_tenant": "新租客", "amount": "金额", "amount_due": "应收", "old_amount": "原金额",
    "new_amount": "新金额", "cost": "费用", "refund": "应退", "overpaid": "多缴", "due_date": "应缴日",
    "end_date": "结束日", "reason": "原因", "remark": "备注", "status": "状态", "from": "原状态",
    "to": "新状态", "before": "改前", "after": "改后", "old": "原值", "new": "新值", "count": "数量",
    "created": "新增", "updated": "更新", "saved": "保存", "reading": "读数", "new_reading": "新读数",
    "initial_electric_reading": "入住电表读数", "adults": "大人", "children": "小孩", "minutes": "分钟",
    "filename": "文件", "code": "收据", "old_code": "原收据", "new_code": "新收据", "errors": "错误",
    "meter_type": "表",
}
_DETAIL_SKIP = {"id", "room_id", "lease_id", "payment_id", "url", "bytes", "changes", "deduction_bill", "undone_bills"}
_STATUS_BY_MODULE = {"报修": enums.REPAIR_STATUS, "房间": enums.ROOM_STATUS, "合同": enums.LEASE_STATUS, "账单": enums.BILL_STATUS}
_METER_TYPES = {"electric": "电表", "water": "水表"}


def _detail_text(module: str, detail) -> str:
    """把日志明细翻成「工单：BX… · 原状态：待受理 · 新状态：已完成」这样一行；不是字典的原样转成文字。"""
    if not isinstance(detail, dict):
        return "" if detail in (None, "") else str(detail)
    statuses = _STATUS_BY_MODULE.get(module, {})

    def show(key, value):
        if isinstance(value, bool):
            return "是" if value else "否"
        if isinstance(value, (list, tuple)):
            return "、".join(show(key, v) for v in value)
        if isinstance(value, dict):
            return _detail_text(module, value)
        if key in {"status", "from", "to"} and isinstance(value, str) and value in statuses:
            return statuses[value]
        if key == "meter_type":
            return _METER_TYPES.get(value, str(value))
        return str(value)

    parts = []
    for key, value in detail.items():
        if key in _DETAIL_SKIP or key not in _DETAIL_LABELS or value in (None, "", [], {}):
            continue
        parts.append(f"{_DETAIL_LABELS[key]}：{show(key, value)}")
    return " · ".join(parts)


@log_router.get("")
def list_logs(
    page: int = 1,
    page_size: int = 20,
    module: str | None = None,
    user_id: int | None = None,
    # date 类型让 FastAPI 直接把 2026/09/01 这类格式拦成 422，而不是 fromisoformat 抛 500
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    query = db.query(OperationLog)
    if module:
        query = query.filter(OperationLog.module == module)
    if user_id:
        query = query.filter(OperationLog.user_id == user_id)
    if start_date:
        query = query.filter(OperationLog.created_at >= start_date)
    if end_date:
        # 9999-12-31 加一天会 OverflowError → 500；上界取「当天结束」用 < 次日，最大日期时退化为 <=
        if end_date >= date.max:
            query = query.filter(OperationLog.created_at <= datetime.combine(end_date, time.max))
        else:
            query = query.filter(OperationLog.created_at < end_date + timedelta(days=1))
    query = query.order_by(OperationLog.id.desc())
    result = paginate(query, page, page_size)
    users = {u.id: u.real_name for u in db.query(SysUser).all()}
    result["items"] = [
        {
            "id": log.id,
            "user_id": log.user_id,
            "user_name": users.get(log.user_id, str(log.user_id)),
            "module": log.module,
            "action": log.action,
            "detail": log.detail,
            "detail_text": _detail_text(log.module, log.detail),
            "ip": log.ip,
            "created_at": str(log.created_at),
        }
        for log in result["items"]
    ]
    return ok(result)


@log_router.get("/modules")
def log_modules(db: Session = Depends(get_db), user=Depends(require_admin)):
    rows = db.query(OperationLog.module).distinct().all()
    return ok([r[0] for r in rows])


# ---------------- 系统参数 ----------------
# 可改的键名与各键的合法值由 services/settings.py 一处定义（KNOWN_CONFIG_KEYS / normalize_config_value）


@config_router.get("")
def get_config(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """业务参数 + **入库上限**。

    `_limits` 是给前端的上限下发通道：导入文件大小来自环境变量 `IMPORT_MAX_MB`、
    金额/面积/读数上限来自 `domain/limits.py`（唯一所有者，见该文件里
    「字面量与列类型脱节过一次」那段历史）。这些值以前只存在于后端，
    前端要么不校验、要么自己抄一份字面量——两种都会随改配置而漂移。
    下发后前端只读这里，PUT 侧仍由 KNOWN_CONFIG_KEYS 挡住（`_limits` 是只读的）。
    """
    return ok({
        **{c.key: {"value": c.value, "remark": c.remark} for c in db.query(SysConfig).all()},
        "_limits": {
            "import_max_mb": settings.IMPORT_MAX_MB,
            "money_max": float(limits.MONEY_MAX),
            "area_max": float(limits.AREA_MAX),
            "reading_max": float(limits.READING_MAX),
            "adults_min": limits.ADULTS_MIN,
            "adults_max": limits.ADULTS_MAX,
            "children_min": limits.CHILDREN_MIN,
            "children_max": limits.CHILDREN_MAX,
            # 系统设置页的参数范围：以前前端照抄一份 CONFIG_RANGES / MONEY_CONFIG（C-12）
            "config_ranges": {
                **{k: {"label": CONFIG_LABELS[k], "min": lo, "max": hi, "kind": "int"} for k, (lo, hi) in INT_CONFIG_RANGES.items()},
                **{k: {"label": CONFIG_LABELS[k], "min": float(lo), "max": float(hi), "kind": "money"} for k, (lo, hi) in MONEY_CONFIG_RANGES.items()},
            },
        },
        # 业务时钟（Asia/Shanghai，含 TEST_TODAY 模拟）：前端默认账期、签约日、退租日、剩余天数
        # 都按它换算，不再取浏览器本地时钟（C-17）
        "_now": now().strftime("%Y-%m-%dT%H:%M:%S"),
    })


@config_router.put("")
def update_config(body: ConfigUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    unknown = set(body.items) - KNOWN_CONFIG_KEYS
    if unknown:
        raise AppError(400, f"不支持的参数：{', '.join(sorted(unknown))}", CONFIG_KEY_UNKNOWN)
    cleaned = {}
    for key, value in body.items.items():
        try:
            cleaned[key] = normalize_config_value(key, value)
        except ValueError as e:
            raise AppError(400, str(e), CONFIG_VALUE_INVALID)
    for key, value in cleaned.items():
        c = db.get(SysConfig, key)
        if c is None:
            db.add(SysConfig(key=key, value=value))
        else:
            c.value = value
    log_op(db, user.id, "系统", "修改参数", cleaned, ip=client_ip(request))
    db.commit()
    if "reminder_days" in cleaned:
        # 提醒天数决定 active/expiring 的分界。状态机按天收敛，不强制推进的话
        # 今天已经推进过，改完要等明天才生效
        try:
            sync_lease_status(db, force=True)
        except AppError as exc:
            if exc.error != BILL_GENERATE_BUSY:
                raise
            # 参数上面已经提交：写入锁忙时不能回 409，用户会以为没保存（B-19）。sync_lease_status
            # 失败时已把当天标记回退，下一个业务请求会按新参数重新推进
            return ok({"warning": "参数已保存；合同到期提醒状态将在稍后自动更新"})
    return ok()


# ---------------- 数据不变量自检 ----------------
check_router = APIRouter(prefix="/system", tags=["系统自检"])


@check_router.get("/invariants")
def check_invariants(
    request: Request, db: Session = Depends(get_db), user=Depends(require_admin),
    check_key: str | None = Query(default=None, pattern="^(" + "|".join(CHECK_GUIDANCE) + ")$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """账务与房态不变量自检：只报告不修数，发现违规每天记一条操作日志告警。"""
    result = run_checks(db, sample_limit=page_size, sample_offset=(page - 1) * page_size, check_key=check_key)
    result.update({"page": page, "page_size": page_size})
    if check_key is None:
        forget_summary(db)  # 「重新检查」之后工作台立刻反映新结论，不等缓存过期（B-20）
    # 单项查询只看到被查那一项，告警只认全量结论，否则当天额度被不完整清单占掉
    if check_key is None and not result["ok"]:
        alert_once(db, user.id, result, ip=client_ip(request))
    return ok(result)


@check_router.post("/invariants/room-status/fix")
def fix_room_status(
    request: Request,
    room_id: int = Query(ge=1),
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """自检「房态与合同记录不一致」的直接处理：把这间房的状态按它的合同重算一遍。

    自检本身仍然只报告、不修数；这是管理员看过那一条之后自己点的。能直接处理的只有这一项：
    房态本来就是从合同派生的（ADR-0003），重算没有需要人判断的地方。其余各项都涉及钱或
    收退款流水，只给跳转，不在这里改。重算走所有者 `occupancy.sync_rooms`
    （维修中 / 停用是人工意图，不覆盖），不在路由里推导房态。
    """
    return ok(run_lease_write(db, lambda: _fix_room_status(request, room_id, db, user)))


def _fix_room_status(request: Request, room_id: int, db: Session, user) -> dict:
    # 系统路由不挂 sync_state：先把合同状态推进到今天，再按它派生房态
    sync_lease_status(db)
    room = locks.lock_room(db, room_id)
    if room is None:
        raise AppError(404, "房间不存在", ROOM_NOT_FOUND)
    before = room.status
    occupancy_sync.sync_rooms(db, [room_id])
    changed = room.status != before
    if changed:
        # 模块记「房间」而不是「系统自检」：后者是自检告警的每日限额标记（alert_once），占了就不再告警
        log_op(db, user.id, "房间", "按合同重算房态",
               {"room_id": room.id, "room_no": room.room_no, "from": before, "to": room.status},
               ip=client_ip(request))
    db.commit()
    forget_summary(db)  # 工作台的自检摘要跟着刷新
    return {"room_id": room.id, "room_no": room.room_no, "from": before, "to": room.status, "changed": changed}


# ---------------- 补开电费押金（ADR-0010）----------------
@check_router.post("/electric-deposit-backfill")
def electric_deposit_backfill(
    request: Request,
    dry_run: bool = Query(default=True),
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """给仍占用房间的老合同补开电费押金单（金额取 electric_deposit_default，应缴日 = 今天）。

    幂等：已约定电费押金或链上已有电费押金单的跳过；续约链只给最新那份。
    dry_run=true 只预览名单。规则在 services/lease_creation.backfill_electric_deposits。
    """
    # 补开改合同（electric_deposit）并开押金单，与签约 / 续约同在合同写入锁里（G2）
    return ok(run_lease_write(db, lambda: _backfill(request, dry_run, db, user)))


def _backfill(request: Request, dry_run: bool, db: Session, user) -> dict:
    from ...services.lease_creation import backfill_electric_deposits

    # 系统路由不挂 sync_state：候选按合同状态筛，先推进一次状态机
    sync_lease_status(db)
    amount, leases = backfill_electric_deposits(db, dry_run=dry_run)
    items = [
        {
            "lease_id": l.id,
            "lease_no": l.lease_no,
            "room_no": l.room.room_no if l.room else None,
            "tenant_name": l.tenant.name if l.tenant else None,
        }
        for l in leases
    ]
    result = {"amount": f"{amount:.2f}", "count": len(items), "leases": items, "dry_run": dry_run}
    if dry_run:
        db.rollback()
    else:
        log_op(db, user.id, "合同", "补开电费押金",
               {"amount": result["amount"], "count": len(items), "lease_nos": [i["lease_no"] for i in items]},
               ip=client_ip(request))
        db.commit()
    return result


# ---------------- 文件上传与受控下载 ----------------
upload_router = APIRouter(prefix="/uploads", tags=["文件"])

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".pdf"}
MAGIC_BYTES = {".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".png": b"\x89PNG\r\n\x1a\n", ".pdf": b"%PDF-"}
# 路径形状只在 domain/limits 定义一份：schemas 校验附件字段（B-10）与这里的受控下载用同一个
SUB_PATTERN = re.compile(limits.UPLOAD_SUB_PATTERN)
NAME_PATTERN = re.compile(limits.UPLOAD_NAME_PATTERN)
UPLOAD_PREFIX = "/api/v1/uploads/"
CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}


@upload_router.post("")
async def upload_file(file: UploadFile, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise AppError(400, f"不支持的文件类型 {ext}，仅支持 jpg/png/pdf", UPLOAD_INVALID_TYPE)
    # 边读边判体积：以前整个读进内存再比大小（B-21）
    limit = settings.UPLOAD_MAX_MB * 1024 * 1024
    chunks, size = [], 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise AppError(400, f"文件不能超过 {settings.UPLOAD_MAX_MB}MB", UPLOAD_TOO_LARGE)
        chunks.append(chunk)
    content = b"".join(chunks)
    # 文件头要和扩展名对得上：以前只看扩展名，任意内容改个 .pdf 就能落盘（B-21）
    if not content.startswith(MAGIC_BYTES[ext]):
        raise AppError(400, f"文件内容不是 {ext.lstrip('.')} 格式，请上传原始图片或 PDF", UPLOAD_CONTENT_MISMATCH)
    from ...utils.timez import today

    sub = today().strftime("%Y%m")
    target_dir = Path(settings.UPLOAD_DIR) / sub
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (target_dir / name).write_bytes(content)
    url = f"/api/v1/uploads/{sub}/{name}"
    log_op(db, user.id, "合同", "上传文件", {"url": url, "filename": (file.filename or "")[:100], "bytes": size}, ip=client_ip(request))
    db.commit()
    # 走鉴权下载接口，不再由 nginx / StaticFiles 裸露目录。没被合同引用的文件由 scripts/cleanup_uploads.py 清理
    return ok({"url": url, "filename": file.filename})


def _resolve_upload_rel(url: str) -> tuple[str, str] | None:
    """把 /api/v1/uploads/{sub}/{name} 拆出来并按生成规则校验；非法返回 None。"""
    if not url.startswith(UPLOAD_PREFIX):
        return None
    parts = url[len(UPLOAD_PREFIX):].split("/")
    if len(parts) != 2 or not SUB_PATTERN.match(parts[0]) or not NAME_PATTERN.match(parts[1]):
        return None
    return parts[0], parts[1]


def _log_file_view(db: Session, user, url: str, request: Request) -> None:
    """查看上传文件留痕：合同扫描件里有身份证，和「查看证件号」同一条审计口径。"""
    lease = db.query(Lease.id).filter(func.json_contains(Lease.contract_files, json.dumps(url))).first()
    log_op(db, user.id, "合同", "查看合同扫描件", {"url": url, "lease_id": lease.id if lease else None}, ip=client_ip(request))
    db.commit()


@upload_router.post("/sign")
def sign_upload_url(body: SignFileIn, request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """为已上传文件签发短期直链（默认 10 分钟）。

    合同扫描件里有身份证，<img>/<a> 带不了请求头，以前把 access token 拼进
    ?token= 会落进 nginx 日志与浏览器历史；现在只暴露一个短期签名。
    签名只在用户点「查看」时才换发，每次换发写一条操作日志（谁、哪份、从哪个 IP）。
    """
    rel = _resolve_upload_rel(body.url)
    if rel is None or not (Path(settings.UPLOAD_DIR) / rel[0] / rel[1]).is_file():
        # 不存在的文件不签：签了只能换来一个 404 JSON 页，还平白多发一个可用直链
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    _log_file_view(db, user, body.url, request)
    sig, exp = sign_download_path(body.url, settings.FILE_SIGN_TTL_SECONDS)
    return ok({"url": f"{body.url}?exp={exp}&sig={sig}", "expires_in": settings.FILE_SIGN_TTL_SECONDS})


@upload_router.get("/{sub}/{name}")
def download_file(
    request: Request,
    sub: str,
    name: str,
    sig: str | None = Query(default=None, description="短期签名，见 POST /uploads/sign"),
    exp: int | None = Query(default=None, description="签名到期时间(unix 秒)"),
    credentials=Depends(bearer),
    db: Session = Depends(get_db),
):
    """受控下载：合同扫描件里有身份证，必须登录或持有效签名直链才能看。

    带请求头的直接走登录解析；<img>/<a> 场景没有请求头，校验 ?exp=&sig= 短期签名。
    以前接受的 ?token=<access_token> 已移除——长效令牌进 URL 会被日志和历史记录留痕。
    """
    url = f"{UPLOAD_PREFIX}{sub}/{name}"
    viewer = None
    if credentials is not None:
        viewer = resolve_user(credentials.credentials, db)
    else:
        # 签名直链的留痕在换发签名时已经写过（sign_upload_url）
        if not sig or exp is None or not verify_download_path(url, sig, exp):
            raise AppError(401, "下载链接无效或已过期，请刷新页面重试", FILE_LINK_EXPIRED)

    if not SUB_PATTERN.match(sub) or not NAME_PATTERN.match(name):
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    path = (Path(settings.UPLOAD_DIR) / sub / name).resolve()
    root = Path(settings.UPLOAD_DIR).resolve()
    if root not in path.parents or not path.is_file():
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    if viewer is not None:
        _log_file_view(db, viewer, url, request)
    return FileResponse(
        path,
        media_type=CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=300"},
    )
