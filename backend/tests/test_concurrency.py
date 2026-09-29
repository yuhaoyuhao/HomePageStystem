"""并发安全：单号生成的当日首号竞态（旧实现 1213 死锁）、证件号并发建档。"""
import threading

from conftest import TODAY
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.models import Tenant, SysSequence
from app.utils.crypto import digest
from app.utils.seq import next_no

# 与 conftest 同源：DATABASE_URL 已被 conftest 指到专属测试库
import os
DB_URL = os.environ["DATABASE_URL"]


def _new_session():
    engine = create_engine(DB_URL, pool_pre_ping=True)
    return sessionmaker(bind=engine)()


def test_next_no_concurrent_first_of_day_no_deadlock(client, admin):
    """两个线程同时取「当日首号」：旧实现在 INSERT 撞键上死锁（1213），必现 500。"""
    # 清掉今天的 HT 序列行，强制走「当日首号」路径
    s0 = _new_session()
    s0.query(SysSequence).filter(SysSequence.key == f"HT{TODAY.strftime('%Y%m%d')}").delete()
    s0.commit()
    s0.close()

    results, errors = [], []
    barrier = threading.Barrier(2)

    def worker():
        s = _new_session()
        try:
            barrier.wait(timeout=5)
            results.append(next_no(s, "HT"))
            s.commit()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{type(e).__name__}: {e}")
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads: t.start()
    for t in threads: t.join()

    assert not errors, f"并发取号失败：{errors}"
    assert len(set(results)) == 2, "单号必须唯一"
    # 当日首号从 001 起：INSERT 分支若没设 LAST_INSERT_ID 会读到连接上的陈旧值
    assert sorted(results) == [f"HT{TODAY.strftime('%Y%m%d')}001", f"HT{TODAY.strftime('%Y%m%d')}002"]


def test_concurrent_tenant_create_dedupes(client, admin):
    """并发导入同一证件号：唯一约束兜底后应用层转 400，不再产生重复档案。"""
    payload = {"name": "并发客", "phone": "13800009999", "id_card_no": "110101199505057788"}
    s0 = _new_session()
    existing = s0.query(Tenant).filter(Tenant.id_card_hash == digest(payload["id_card_no"])).first()
    s0.close()
    assert existing is None, "前置：该证件号尚未建档"

    status_codes = []
    barrier = threading.Barrier(2)

    def worker():
        # TestClient 的请求走同一 app，但各自独立事务
        r = client.post("/api/v1/tenants", headers=admin, json=payload)
        barrier.wait(timeout=5)
        status_codes.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads: t.start()
    for t in threads: t.join()

    s1 = _new_session()
    count = s1.query(Tenant).filter(Tenant.id_card_hash == digest(payload["id_card_no"])).count()
    s1.close()
    assert count == 1, f"并发建档只能成功一份，实际 {count} 份"
    assert 400 in status_codes, f"落败方应得 400，实际 {status_codes}"
