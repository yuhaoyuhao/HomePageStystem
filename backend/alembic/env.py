import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.models import models  # noqa: E402,F401  导入以注册全部表

config = context.config
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _strip_comment_only_ops(container) -> None:
    """丢掉「只改列注释」的自动生成操作。

    模型里的 comment 是给读代码的人看的，MySQL 里有没有不影响行为。
    留着会让 `alembic check` 每次都报几十条 modify_comment，把真正的结构差异淹没。
    """
    kept = []
    for op in getattr(container, "ops", []):
        if type(op).__name__ == "AlterColumnOp":
            only_comment = (
                op.modify_comment is not False
                and op.modify_type is None
                and op.modify_nullable is None
                and op.modify_server_default is False
            )
            if only_comment:
                continue
        if hasattr(op, "ops"):
            _strip_comment_only_ops(op)
            if not op.ops:
                continue
        kept.append(op)
    container.ops = kept


def process_revision_directives(context_, revision, directives):
    if not directives:
        return
    script = directives[0]
    for container in (script.upgrade_ops, script.downgrade_ops):
        if container is not None:
            _strip_comment_only_ops(container)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        process_revision_directives=process_revision_directives,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            process_revision_directives=process_revision_directives,
            # SQLite 不支持大部分 ALTER，用批量模式重建表
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
