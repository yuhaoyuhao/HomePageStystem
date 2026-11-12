import logging
import os
from pathlib import Path

from sqlalchemy import text

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import Base, engine, SessionLocal
from .config import settings
from .security import hash_password
from ..models.models import SysConfig, SysUser

DEFAULT_CONFIGS = {
    "company_name": {"value": "平房租房管理系统", "remark": "系统显示名称"},
    "reminder_days": {"value": "30", "remark": "合同到期提前提醒天数"},
    "overdue_grace_days": {"value": "0", "remark": "账单逾期宽限天数"},
    # ADR-0010：水费按人计的大人/小孩单价、签约电费押金默认金额。迁移 0011 插入同样三行（已存在不覆盖）
    "water_fee_per_adult": {"value": "15", "remark": "水费大人单价（元/人/月）"},
    "water_fee_per_child": {"value": "5", "remark": "水费小孩单价（元/人/月）"},
    "electric_deposit_default": {"value": "300", "remark": "电费押金默认金额（元）"},
}


def _migration_heads() -> set[str]:
    """读取仓库里的 Alembic head，不执行迁移。"""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = Path(__file__).resolve().parents[2]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    return set(ScriptDirectory.from_config(config).get_heads())


def _assert_migration_head(conn) -> None:
    """生产启动只校验 schema 版本，绝不在应用进程里建表或迁移。"""
    try:
        versions = {
            str(version)
            for (version,) in conn.execute(text("SELECT version_num FROM alembic_version")).all()
        }
    except Exception as exc:
        raise RuntimeError(
            "生产数据库缺少 alembic_version，拒绝启动；请先由部署入口完成数据库迁移"
        ) from exc
    expected = _migration_heads()
    if not expected or versions != expected:
        raise RuntimeError(
            f"生产数据库迁移版本不匹配，当前={sorted(versions)!r}，期望={sorted(expected)!r}；"
            "请先执行部署入口的 alembic upgrade head"
        )


def init_db():
    """建表 + 首次启动初始化管理员与默认参数。

    表结构变更由 Alembic 管理（见 backend/alembic）。开发/测试空库仍由
    ``create_all`` 建表；生产只校验 ``alembic_version``，不在应用启动时建表。

    多 worker 下每个进程都会执行一次，所以插入要能容忍「别人抢先建好了」。
    """
    if settings.is_prod:
        # 生产表结构只由 docker-entrypoint.sh 的 Alembic 管理。这里再次校验，
        # 防止绕过入口直接启动旧 schema；不会 create_all，也不会执行 upgrade。
        with engine.connect() as conn:
            _assert_migration_head(conn)
    else:
        _init_dev_schema()

    _init_defaults()


def _init_dev_schema() -> None:
    """开发/测试环境的空库建表入口；生产永远不调用。"""
    # 多 worker 同时首启空库时，create_all 的 checkfirst DESCRIBE 会撞并发 DDL
    #（1684 definition is being modified）直接崩。MySQL 命名锁串行化：抢到锁的建表，
    # 没抢到的等锁释放后再走一遍 checkfirst（此时表已齐，秒过）。
    with engine.connect() as conn:
        got = conn.execute(text("SELECT GET_LOCK('rental_init_db', 60)")).scalar()
        if got != 1:
            raise RuntimeError("等待建表锁超时（60 秒），可能有其他实例正在初始化")
        try:
            # 必须建在持锁的这个连接上：命名锁是连接级的，bind=engine 会从池里另取
            # 连接跑 DDL（实测持锁连接 113 / DDL 连接 114），锁根本罩不住建表，
            # 并发首启照撞 1684。CREATE TABLE 是隐式提交，conn 上此时没有别的待提交数据。
            Base.metadata.create_all(bind=conn)
        finally:
            conn.execute(text("SELECT RELEASE_LOCK('rental_init_db')"))


def _init_defaults() -> None:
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
            # 口令不进日志：日志会被收集、转发、长期留存，明文口令在那里就是泄露
            logging.getLogger("app.init").info(
                "已创建默认管理员 admin（初始密码%s），首次登录会强制要求修改密码",
                "取自 ADMIN_INIT_PASSWORD" if os.getenv("ADMIN_INIT_PASSWORD") else "为内置默认值，见部署文档",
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
