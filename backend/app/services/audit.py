"""操作留痕：谁、在哪个模块、做了什么、从哪个 IP。"""
from sqlalchemy.orm import Session

from ..models.models import OperationLog


def log_op(db: Session, user_id: int, module: str, action: str, detail: dict | None = None, ip: str | None = None):
    db.add(OperationLog(user_id=user_id, module=module, action=action, detail=detail, ip=ip))


def client_ip(request) -> str | None:
    """真实来源 IP：容器内直连拿到的是 nginx 容器地址，优先取代理透传的头。"""
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()[:45]
    return request.client.host if request.client else None
