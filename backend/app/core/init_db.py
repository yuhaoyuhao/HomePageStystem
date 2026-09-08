import logging
import os

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import Base, engine, SessionLocal
from .security import hash_password
from ..models.models import SysConfig, SysUser

DEFAULT_CONFIGS = {
    "company_name": {"value": "平房租房管理系统", "remark": "系统显示名称"},
    "reminder_days": {"value": "30", "remark": "合同到期提前提醒天数"},
    "overdue_grace_days": {"value": "0", "remark": "账单逾期宽限天数"},
}


def init_db():
    """建表 + 首次启动初始化管理员与默认参数。

    表结构变更由 Alembic 管理（见 backend/alembic）；这里的 create_all 只负责
    全新空库与测试环境的首次建表，不会修改已存在的表。

    多 worker 下每个进程都会执行一次，所以插入要能容忍「别人抢先建好了」。
    """
    Base.metadata.create_all(bind=engine)
    db: Session = SessionLocal()
    try:
        if db.query(SysUser).count() == 0:
            password = os.getenv("ADMIN_INIT_PASSWORD", "admin123")
            db.add(
                SysUser(
                    username="admin",
                    password_hash=hash_password(password),
                    real_name="系统管理员",
                    role="admin",
                    status=1,
                    # 初始口令是公开的，登录后必须先改密才能使用其它功能
                    must_change_password=1,
                )
            )
            logging.getLogger("app.init").info(
                "已创建默认管理员 admin / %s，首次登录会强制要求修改密码", password
            )
        for key, item in DEFAULT_CONFIGS.items():
            if db.get(SysConfig, key) is None:
                db.add(SysConfig(key=key, value=item["value"], remark=item["remark"]))
        try:
            db.commit()
        except IntegrityError:
            # 另一个 worker 抢先初始化完了，这不是错误
            db.rollback()
    finally:
        db.close()
