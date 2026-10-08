"""清理没有被任何记录引用的上传文件（B-21）。

上传接口先落盘、签约时才把路径写进合同：上传后放弃签约、换了一张图重传，旧文件就成了孤儿，
以前没有任何机制清理，会无限累积。

引用来源：合同扫描件 lease.contract_files、院落 / 房间 / 报修的 images。只看比 --min-age-days
更早的文件，正在签约的人刚传上来的附件不会被误删。

默认只列出（dry run），加 --apply 才删除：
    ../.venv/bin/python scripts/cleanup_uploads.py                 # 预览
    ../.venv/bin/python scripts/cleanup_uploads.py --apply         # 删除
连接的是 .env 的 DATABASE_URL，也就是真实库；UPLOAD_DIR 同理取配置。
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models.models import Courtyard, Lease, RepairOrder, Room  # noqa: E402

UPLOAD_PREFIX = "/api/v1/uploads/"


def referenced(db) -> set[str]:
    urls: set[str] = set()
    for model, column in ((Lease, Lease.contract_files), (Courtyard, Courtyard.images), (Room, Room.images), (RepairOrder, RepairOrder.images)):
        for (value,) in db.query(column).filter(column.isnot(None)).all():
            urls.update(v for v in (value or []) if isinstance(v, str))
    return {u[len(UPLOAD_PREFIX):] for u in urls if u.startswith(UPLOAD_PREFIX)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="真正删除（默认只列出）")
    parser.add_argument("--min-age-days", type=int, default=7, help="只处理早于这么多天的文件")
    args = parser.parse_args()

    root = Path(settings.UPLOAD_DIR)
    if not root.is_dir():
        print(f"上传目录不存在：{root}")
        return 0
    db = SessionLocal()
    try:
        keep = referenced(db)
    finally:
        db.close()

    cutoff = time.time() - args.min_age_days * 86400
    orphans = [
        path for path in sorted(root.glob("*/*"))
        if path.is_file() and path.relative_to(root).as_posix() not in keep and path.stat().st_mtime < cutoff
    ]
    total = sum(p.stat().st_size for p in orphans)
    for path in orphans:
        print(("删除 " if args.apply else "孤儿 ") + path.relative_to(root).as_posix())
        if args.apply:
            path.unlink()
    print(f"共 {len(orphans)} 个文件，{total / 1024 / 1024:.1f}MB" + ("，已删除" if args.apply else "；加 --apply 删除"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
