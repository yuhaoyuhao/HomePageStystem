import re
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ...core.config import settings
from ...core.database import get_db
from ...core.deps import bearer, get_current_user, require_admin
from ...core.security import decode_token, hash_password
from ...models.models import OperationLog, SysConfig, SysUser
from ...schemas.schemas import ConfigUpdateIn, ResetPasswordIn, UserCreateIn, UserUpdateIn
from ...services.common import client_ip, log_op, ok, paginate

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
        raise HTTPException(status_code=400, detail="登录名已存在")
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
        raise HTTPException(status_code=404, detail="用户不存在")
    if u.id == user.id and (body.role is not None or body.status is not None):
        raise HTTPException(status_code=400, detail="不能修改自己的角色或状态")
    data = body.model_dump(exclude_none=True)
    if data.get("role") == "staff" and u.role == "admin":
        others = db.query(SysUser).filter(SysUser.role == "admin", SysUser.status == 1, SysUser.id != u.id).count()
        if others == 0:
            raise HTTPException(status_code=400, detail="至少保留一名启用状态的管理员")
    for k, v in data.items():
        setattr(u, k, v)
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
        raise HTTPException(status_code=404, detail="用户不存在")
    u.password_hash = hash_password(body.new_password)
    u.must_change_password = 1
    u.failed_attempts = 0
    u.locked_until = None
    log_op(db, user.id, "用户", "重置密码", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    return ok()


@user_router.put("/{user_id}/unlock")
def unlock_user(user_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u = db.get(SysUser, user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    u.failed_attempts = 0
    u.locked_until = None
    log_op(db, user.id, "用户", "解除锁定", {"id": u.id, "username": u.username}, ip=client_ip(request))
    db.commit()
    return ok(_user_serialize(u))


@user_router.delete("/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    u = db.get(SysUser, user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if u.id == user.id:
        raise HTTPException(status_code=400, detail="不能删除自己")
    if u.role == "admin" and db.query(SysUser).filter(SysUser.role == "admin", SysUser.status == 1).count() <= 1:
        raise HTTPException(status_code=400, detail="至少保留一名管理员")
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
# 只有这些键允许通过接口写入，避免把内部状态键（如 last_lease_sync）改坏
EDITABLE_CONFIG_KEYS = {"company_name", "reminder_days", "overdue_grace_days"}


@config_router.get("")
def get_config(db: Session = Depends(get_db), user=Depends(get_current_user)):
    items = {
        c.key: {"value": c.value, "remark": c.remark}
        for c in db.query(SysConfig).all()
        if c.key in EDITABLE_CONFIG_KEYS
    }
    return ok(items)


@config_router.put("")
def update_config(body: ConfigUpdateIn, request: Request, db: Session = Depends(get_db), user=Depends(require_admin)):
    unknown = set(body.items) - EDITABLE_CONFIG_KEYS
    if unknown:
        raise HTTPException(status_code=400, detail=f"不支持的参数：{', '.join(sorted(unknown))}")
    for key, value in body.items.items():
        c = db.get(SysConfig, key)
        if c is None:
            db.add(SysConfig(key=key, value=value))
        else:
            c.value = value
    log_op(db, user.id, "系统", "修改参数", body.items, ip=client_ip(request))
    db.commit()
    return ok()


# ---------------- 文件上传与受控下载 ----------------
upload_router = APIRouter(prefix="/uploads", tags=["文件"])

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".pdf"}
SUB_PATTERN = re.compile(r"^\d{6}$")
NAME_PATTERN = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|pdf)$")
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
        raise HTTPException(status_code=400, detail=f"不支持的文件类型 {ext}，仅支持 jpg/png/pdf")
    content = await file.read()
    if len(content) > settings.UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"文件不能超过 {settings.UPLOAD_MAX_MB}MB")
    from ...utils.timez import today

    sub = today().strftime("%Y%m")
    target_dir = Path(settings.UPLOAD_DIR) / sub
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (target_dir / name).write_bytes(content)
    # 走鉴权下载接口，不再由 nginx / StaticFiles 裸露目录
    return ok({"url": f"/api/v1/uploads/{sub}/{name}", "filename": file.filename})


@upload_router.get("/{sub}/{name}")
def download_file(
    sub: str,
    name: str,
    token: str | None = Query(default=None, description="<img>/<a> 无法带 Authorization 头时用它传令牌"),
    credentials=Depends(bearer),
    db: Session = Depends(get_db),
):
    """受控下载：合同扫描件里有身份证，必须登录才能看。

    浏览器直接渲染 <img src> 时带不了请求头，因此额外接受 ?token=<access_token>。
    """
    raw = credentials.credentials if credentials else token
    if not raw:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        payload = decode_token(raw)
    except Exception:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="无效令牌")
    account = db.get(SysUser, int(payload["sub"]))
    if account is None or account.status != 1:
        raise HTTPException(status_code=401, detail="账号不可用")

    # 目录与文件名都按生成规则校验，杜绝 ../ 穿越
    if not SUB_PATTERN.match(sub) or not NAME_PATTERN.match(name):
        raise HTTPException(status_code=404, detail="文件不存在")
    path = (Path(settings.UPLOAD_DIR) / sub / name).resolve()
    root = Path(settings.UPLOAD_DIR).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(
        path,
        media_type=CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=300"},
    )
