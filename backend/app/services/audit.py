"""操作留痕：谁、在哪个模块、做了什么、从哪个 IP。"""
from sqlalchemy.orm import Session

from ..models.models import OperationLog
from ..utils.timez import now


def log_op(db: Session, user_id: int, module: str, action: str, detail: dict | None = None, ip: str | None = None):
    # created_at 显式走业务时钟（utils/timez），不用列上的 DB server_default：
    # 系统自检的「一天只写一条告警」拿业务时钟的当日零点去比这个时间戳，两个时间源
    # 不一致（DB 时区/冻结时钟）时去重会在当天第二次调用时失效。
    db.add(OperationLog(user_id=user_id, module=module, action=action, detail=detail, ip=ip, created_at=now()))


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
