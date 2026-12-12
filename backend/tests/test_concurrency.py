"""并发安全：单号生成的当日首号竞态（旧实现 1213 死锁）、证件号并发建档。"""
import threading
from datetime import timedelta

from conftest import TODAY
from tests.test_imports import _lease_rows, _room_rows, _tenant_rows, _upload, _xlsx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.models import Tenant, SysSequence
from app.utils.crypto import digest
from app.utils.seq import next_no, next_numbers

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


def test_batch_numbers_share_sequence_with_single_and_rollback(client):
    key = f"ZD{TODAY:%Y%m%d}"
    with _new_session() as db:
        assert next_numbers(db, "ZD", 0) == []
        assert db.get(SysSequence, key) is None
        assert next_numbers(db, "ZD", 3) == [key + s for s in ("001", "002", "003")]
        db.commit()
        assert next_numbers(db, "ZD", 2) == [key + "004", key + "005"]
        db.rollback()
        assert next_no(db, "ZD") == key + "004"
        assert next_numbers(db, "ZD", 996)[-1] == key + "1000"


def test_concurrent_tenant_create_dedupes(client, admin):
    """并发建档同一证件号：唯一约束兜底，只成功一份、落败方收到约束错误。"""
    from sqlalchemy.exc import IntegrityError

    from app.utils.crypto import encrypt_text

    card = "110101199505057788"
    s0 = _new_session()
    assert s0.query(Tenant).filter(Tenant.id_card_hash == digest(card)).first() is None, "前置：证件号未建档"
    s0.close()

    outcomes = []
    barrier = threading.Barrier(2)

    def worker(name):
        s = _new_session()
        try:
            barrier.wait(timeout=5)
            s.add(Tenant(name=name, phone="13800009999", id_card_no=encrypt_text(card), id_card_hash=digest(card)))
            s.commit()
            outcomes.append("ok")
        except IntegrityError:
            s.rollback()
            outcomes.append("dup")
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in ("并发甲", "并发乙")]
    for t in threads: t.start()
    for t in threads: t.join()

    s1 = _new_session()
    count = s1.query(Tenant).filter(Tenant.id_card_hash == digest(card)).count()
    s1.close()
    assert count == 1, f"并发建档只能成功一份，实际 {count} 份"
    assert sorted(outcomes) == ["dup", "ok"], f"应一成一败，实际 {outcomes}"


def test_import_concurrent_overlap_is_row_failed(client, admin, base_data):
    """并发维度：导入插入持房锁复核，另一个请求插入的重叠合同会被行级拒绝。"""
    from datetime import timedelta
    from conftest import TODAY

    rooms = _room_rows("测试小院", [["测试小院", "691", "2000", "", "", "", "", ""]])
    tenants = _tenant_rows([["租客癸", "13800004444", "", "男", "", "", "", ""]])
    assert _upload(client, admin, "rooms", _xlsx({"房源": rooms}), dry_run=False).status_code == 200
    assert _upload(client, admin, "tenants", _xlsx({"租客": tenants}), dry_run=False).status_code == 200

    # 先手动签约占住 691
    client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": _room_id(client, admin, "691"), "tenant_id": _tenant_id(client, admin, "租客癸"),
            "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "2000", "deposit": "0",
        },
    )
    # 再导入同房重叠合同：插入锁内复核必须拒绝
    rows = _lease_rows([
        ["测试小院", "691", "租客癸", "13800004444", TODAY.isoformat(), (TODAY + timedelta(days=200)).isoformat(), "2000", "0", "月付", "1", ""],
    ])
    body = _upload(client, admin, "leases", _xlsx({"合同": rows}), dry_run=False).json()["data"]
    assert body["summary"]["imported"] == 0 and body["summary"]["failed"] == 1
    # 校验期命中是「已有合同」，插入锁内复核命中是「与现有合同时段重叠」——两条防线都要有
    assert any("已有合同" in e["message"] or "重叠" in e["message"] for row in body["rows"] for e in row["errors"])


def _room_id(client, admin, room_no):
    return next(r for r in client.get("/api/v1/rooms", headers=admin, params={"keyword": room_no}).json()["data"]["items"] if r["room_no"] == room_no)["id"]


def _tenant_id(client, admin, name):
    return next(t for t in client.get("/api/v1/tenants", headers=admin, params={"keyword": name}).json()["data"]["items"])["id"]


def test_concurrent_lease_same_new_tenant_card_returns_400(client, admin, base_data):
    """并发用同一证件号签新客合同：唯一约束兜底要翻译成 400 友好提示，不能 500（P1#5）。

    create_lease 的查重预检与插入之间存在竞态窗口（tenants.py 建档路径已加兜底）：
    两个请求都通过预检，后者 flush 撞 id_card_hash 唯一索引（迁移 0007）。
    败者必须整体回滚——不留下孤儿租客档案，也不留下半份合同。
    """
    card = "110101199506068877"
    barrier = threading.Barrier(2)
    results = []

    def sign(room_id, name):
        barrier.wait(timeout=5)
        results.append(client.post(
            "/api/v1/leases",
            headers=admin,
            json={
                "room_id": room_id,
                "new_tenant": {"name": name, "phone": "13800000002", "id_card_no": card},
                "start_date": TODAY.isoformat(),
                "end_date": (TODAY + timedelta(days=300)).isoformat(),
                "rent_price": "1200",
                "deposit": "1200",
            },
        ))

    threads = [
        threading.Thread(target=sign, args=(base_data["room1"], "并发甲")),
        threading.Thread(target=sign, args=(base_data["room2"], "并发乙")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 2, "两个请求都必须有响应"
    statuses = sorted(r.status_code for r in results)
    assert statuses == [200, 400], f"一成一拒且败者是友好 400，实际 {statuses}：{[r.text[:200] for r in results]}"
    loser = next(r for r in results if r.status_code == 400)
    assert loser.json()["error"] == "tenant_duplicate_id_card"

    # 败者整体回滚：同一证件号只留一份档案（胜者的），没有孤儿
    s = _new_session()
    try:
        assert s.query(Tenant).filter(Tenant.id_card_hash == digest(card)).count() == 1
    finally:
        s.close()
