import re
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.database import get_db
from ...core.deps import bearer, get_current_user, require_admin, resolve_user
from ...core.errors import (
    AppError,
    CONFIG_KEY_UNKNOWN,
    FILE_LINK_EXPIRED,
    FILE_NOT_FOUND,
    LAST_ADMIN,
    SELF_DELETION_FORBIDDEN,
    SELF_MANAGE_FORBIDDEN,
    UPLOAD_INVALID_TYPE,
    UPLOAD_TOO_LARGE,
    USER_EXISTS,
    USER_NOT_FOUND,
)
from ...core.security import hash_password, sign_download_path, verify_download_path
from ...models.models import OperationLog, SysConfig, SysUser
from ...schemas.schemas import ConfigUpdateIn, ResetPasswordIn, SignFileIn, UserCreateIn, UserUpdateIn
from ...core.response import ok, paginate
from ...services.audit import client_ip, log_op
from ...services.invariants import alert_once, run_checks

router = APIRouter(tags=["系统管理"])

user_router = APIRouter(prefix="/users", tags=["用户管理"])
log_router = APIRouter(prefix="/logs", tags=["操作日志"])
config_router = APIRouter(prefix="/config", tags=["系统参数"])


# ---------------- 用户管理 ----------------
def _user_serialize(u: SysUser) -> dict:
    return {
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


@user_router.get("")
def list_users(db: Session = Depends(get_db), user=Depends(require_admin)):
    users = db.query(SysUser).order_by(SysUser.id).all()
    return ok([_user_serialize(u) for u in users])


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
    db.commit()
    db.refresh(u)
    log_op(db, user.id, "用户", "新建用户", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    return ok(_user_serialize(u))


@user_router.put("/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u = db.get(SysUser, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    if u.id == user.id and (body.role is not None or body.status is not None):
        raise AppError(400, "不能修改自己的角色或状态", SELF_MANAGE_FORBIDDEN)
    data = body.model_dump(exclude_none=True)
    if data.get("role") == "staff" and u.role == "admin":
        others = db.query(SysUser).filter(SysUser.role == "admin", SysUser.status == 1, SysUser.id != u.id).count()
        if others == 0:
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
    u = db.get(SysUser, user_id)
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
    u = db.get(SysUser, user_id)
    if u is None:
        raise AppError(404, "用户不存在", USER_NOT_FOUND)
    if u.id == user.id:
        raise AppError(400, "不能删除自己", SELF_DELETION_FORBIDDEN)
    if u.role == "admin" and db.query(SysUser).filter(SysUser.role == "admin", SysUser.status == 1).count() <= 1:
        raise AppError(400, "至少保留一名管理员", LAST_ADMIN)
    log_op(db, user.id, "用户", "删除用户", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.delete(u)
    db.commit()
    return ok()


# ---------------- 操作日志 ----------------
@log_router.get("")
def list_logs(
    page: int = 1,
    page_size: int = 20,
    module: str | None = None,
    user_id: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    from datetime import date as _date

    query = db.query(OperationLog)
    if module:
        query = query.filter(OperationLog.module == module)
    if user_id:
        query = query.filter(OperationLog.user_id == user_id)
    if start_date:
        query = query.filter(OperationLog.created_at >= _date.fromisoformat(start_date))
    if end_date:
        query = query.filter(OperationLog.created_at < _date.fromisoformat(end_date) + timedelta(days=1))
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
# sys_config 现在只装业务参数（系统内部状态在 sys_state），所以这里不再需要
# 「挡住自己内部键」的白名单和读取时的二次过滤。这份清单只用于拒绝拼错的键名。
KNOWN_CONFIG_KEYS = {"company_name", "reminder_days", "overdue_grace_days"}


@config_router.get("")
def get_config(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return ok({c.key: {"value": c.value, "remark": c.remark} for c in db.query(SysConfig).all()})


@config_router.put("")
def update_config(body: ConfigUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    unknown = set(body.items) - KNOWN_CONFIG_KEYS
    if unknown:
        raise AppError(400, f"不支持的参数：{', '.join(sorted(unknown))}", CONFIG_KEY_UNKNOWN)
    for key, value in body.items.items():
        c = db.get(SysConfig, key)
        if c is None:
            db.add(SysConfig(key=key, value=value))
        else:
            c.value = value
    log_op(db, user.id, "系统", "修改参数", body.items, ip=client_ip(request))
    db.commit()
    return ok()


# ---------------- 数据不变量自检 ----------------
check_router = APIRouter(prefix="/system", tags=["系统自检"])


@check_router.get("/invariants")
def check_invariants(request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    """账务与房态不变量自检：只报告不修数，发现违规每天记一条操作日志告警。"""
    result = run_checks(db)
    if not result["ok"]:
        alert_once(db, user.id, result, ip=client_ip(request))
    return ok(result)


# ---------------- 文件上传与受控下载 ----------------
upload_router = APIRouter(prefix="/uploads", tags=["文件"])

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".pdf"}
SUB_PATTERN = re.compile(r"^\d{6}$")
NAME_PATTERN = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|pdf)$")
UPLOAD_PREFIX = "/api/v1/uploads/"
CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}


@upload_router.post("")
async def upload_file(file: UploadFile, user=Depends(get_current_user)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise AppError(400, f"不支持的文件类型 {ext}，仅支持 jpg/png/pdf", UPLOAD_INVALID_TYPE)
    content = await file.read()
    if len(content) > settings.UPLOAD_MAX_MB * 1024 * 1024:
        raise AppError(400, f"文件不能超过 {settings.UPLOAD_MAX_MB}MB", UPLOAD_TOO_LARGE)
    from ...utils.timez import today

    sub = today().strftime("%Y%m")
    target_dir = Path(settings.UPLOAD_DIR) / sub
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (target_dir / name).write_bytes(content)
    # 走鉴权下载接口，不再由 nginx / StaticFiles 裸露目录
    return ok({"url": f"/api/v1/uploads/{sub}/{name}", "filename": file.filename})


def _resolve_upload_rel(url: str) -> tuple[str, str] | None:
    """把 /api/v1/uploads/{sub}/{name} 拆出来并按生成规则校验；非法返回 None。"""
    if not url.startswith(UPLOAD_PREFIX):
        return None
    parts = url[len(UPLOAD_PREFIX):].split("/")
    if len(parts) != 2 or not SUB_PATTERN.match(parts[0]) or not NAME_PATTERN.match(parts[1]):
        return None
    return parts[0], parts[1]


@upload_router.post("/sign")
def sign_upload_url(body: SignFileIn, user=Depends(get_current_user)):
    """为已上传文件签发短期直链（默认 10 分钟）。

    合同扫描件里有身份证，<img>/<a> 带不了请求头，以前把 access token 拼进
    ?token= 会落进 nginx 日志与浏览器历史；现在只暴露一个短期签名。
    """
    rel = _resolve_upload_rel(body.url)
    if rel is None or not (Path(settings.UPLOAD_DIR) / rel[0] / rel[1]).is_file():
        # 不存在的文件不签：签了只能换来一个 404 JSON 页，还平白多发一个可用直链
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    sig, exp = sign_download_path(body.url, settings.FILE_SIGN_TTL_SECONDS)
    return ok({"url": f"{body.url}?exp={exp}&sig={sig}", "expires_in": settings.FILE_SIGN_TTL_SECONDS})


@upload_router.get("/{sub}/{name}")
def download_file(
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
    if credentials is not None:
        resolve_user(credentials.credentials, db)
    else:
        url = f"{UPLOAD_PREFIX}{sub}/{name}"
        if not sig or exp is None or not verify_download_path(url, sig, exp):
            raise AppError(401, "下载链接无效或已过期，请刷新页面重试", FILE_LINK_EXPIRED)

    if not SUB_PATTERN.match(sub) or not NAME_PATTERN.match(name):
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    path = (Path(settings.UPLOAD_DIR) / sub / name).resolve()
    root = Path(settings.UPLOAD_DIR).resolve()
    if root not in path.parents or not path.is_file():
        raise AppError(404, "文件不存在", FILE_NOT_FOUND)
    return FileResponse(
        path,
        media_type=CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=300"},
    )
