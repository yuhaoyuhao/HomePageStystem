"""测试夹具：每个用例一套干净的库，互不串数据。

跑法（在 backend 目录）：
    ../.venv/bin/python -m pytest tests/ -v

测试按**生产同款的 MySQL** 跑，不再用 SQLite——DECIMAL 精度、ENUM、FOR UPDATE
这些行为两者并不一致，用 SQLite 测出来的绿灯说明不了生产没问题。

测试库（默认 rental_test）不存在时会自动创建，不需要手工 CREATE DATABASE。
换实例用 TEST_DATABASE_URL 指定：
    TEST_DATABASE_URL=mysql+pymysql://root:pass@127.0.0.1:3306/rental_test ../.venv/bin/python -m pytest tests/

不碰数据库的规则单测（tests/test_billing_rules.py）不需要 MySQL 在跑，可以单独执行。
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 用 root：测试要建库/删表，业务账号 rental 只有单库权限
DEFAULT_TEST_DB_URL = "mysql+pymysql://root@127.0.0.1:3307/rental_test?charset=utf8mb4"
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", DEFAULT_TEST_DB_URL)
os.environ.setdefault("JWT_SECRET", "test-secret-only-for-pytest-0123456789")
os.environ.setdefault("AES_KEY", "test-aes-key-only-for-pytest-0123456789")
os.environ.setdefault("TIMEZONE", "Asia/Shanghai")

from contextlib import contextmanager  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import URL, create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.domain import clock as clock_module  # noqa: E402
from app.domain.clock import FrozenClock  # noqa: E402
from app.main import app  # noqa: E402
from app.utils.timez import system_now  # noqa: E402

ADMIN_INIT_PASSWORD = "admin123"
ADMIN_PASSWORD = "Admin#Test2026"
STAFF_PASSWORD = "Staff#Test2026"

TODAY = system_now().date()
PREV_MONTH = TODAY.replace(day=1) - timedelta(days=1)
PREV_MONTH_STR = PREV_MONTH.strftime("%Y-%m")
CUR_MONTH_STR = TODAY.strftime("%Y-%m")
_next_first = date(TODAY.year + (1 if TODAY.month == 12 else 0), 1 if TODAY.month == 12 else TODAY.month + 1, 1)
NEXT_MONTH_STR = _next_first.strftime("%Y-%m")
DAYS_IN_CUR_MONTH = (_next_first - TODAY.replace(day=1)).days


def month_str(offset: int) -> str:
    """相对当前账期偏移 offset 个月的账期字符串。"""
    total = TODAY.year * 12 + (TODAY.month - 1) + offset
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _ensure_database() -> None:
    """测试库不存在就建一个，免得为了跑测试还要先手工 CREATE DATABASE。"""
    url = make_url(os.environ["DATABASE_URL"])
    name = url.database
    # 注意：URL.set(database=None) 表示「不修改」，要连到 server 本身必须重建 URL
    server_url = URL.create(
        url.drivername,
        username=url.username,
        password=url.password,
        host=url.host,
        port=url.port,
        query=url.query,
    )
    try:
        server = create_engine(server_url, pool_pre_ping=True)
        with server.connect() as conn:
            conn.execute(text(f"CREATE DATABASE IF NOT EXISTS `{name}` DEFAULT CHARACTER SET utf8mb4"))
            conn.commit()
        server.dispose()
    except SQLAlchemyError as exc:
        raise RuntimeError(
            f"连不上 MySQL 或建不了测试库 `{name}`（{url.host}:{url.port}，用户 {url.username}）。\n"
            f"测试按生产同款数据库跑，需要先起一个：\n"
            f"    ./scripts/dev.sh --mysql        # 用 Docker 起一个开发库\n"
            f"    或启动本机 MySQL，见 README「测试」一节\n"
            f"账号需要有建库权限；换实例用：\n"
            f"    TEST_DATABASE_URL=mysql+pymysql://user:pass@host:port/rental_test\n"
            f"（不碰数据库的规则单测可以直接跑：pytest tests/test_billing_rules.py）\n"
            f"原始错误：{getattr(exc, 'orig', exc)}"
        ) from None


@pytest.fixture(scope="session")
def database():
    """只有真正用到库的测试才会触发建库——规则单测不需要 MySQL 在跑。"""
    _ensure_database()
    return os.environ["DATABASE_URL"]


@contextmanager
def travel_to(when):
    """把系统时间挪到某一天，退出时还原。

    以前测试想模拟「第二天再打开系统」只能直接改数据库里的合同日期并清掉同步标记——
    连测试都得绕过 interface。现在换掉时钟即可，被测代码走的还是生产那条路径。
    """
    previous = clock_module.use(FrozenClock(when))
    try:
        yield
    finally:
        clock_module.use(previous)


@pytest.fixture()
def client(database):
    clock_module.reset()
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:  # lifespan 里会 create_all + 建初始管理员
        yield c
    clock_module.reset()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def admin(client):
    """已完成首次强制改密的管理员请求头。"""
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_INIT_PASSWORD})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    r = client.put(
        "/api/v1/auth/password",
        headers=headers,
        json={"old_password": ADMIN_INIT_PASSWORD, "new_password": ADMIN_PASSWORD},
    )
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


@pytest.fixture()
def base_data(client, admin):
    """一个院落 + 两间房 + 一位租客。"""
    cid = client.post(
        "/api/v1/courtyards",
        json={"name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "1.20"},
        headers=admin,
    ).json()["data"]["id"]
    room1 = client.post(
        "/api/v1/rooms",
        json={"courtyard_id": cid, "room_no": "101", "rent_price": "1200", "area": "20", "facilities": ["独立卫浴", "空调"]},
        headers=admin,
    ).json()["data"]["id"]
    room2 = client.post(
        "/api/v1/rooms", json={"courtyard_id": cid, "room_no": "102", "rent_price": "1000"}, headers=admin
    ).json()["data"]["id"]
    tenant = client.post(
        "/api/v1/tenants",
        json={"name": "张三", "phone": "13800000001", "id_card_no": "110101199001011234"},
        headers=admin,
    ).json()["data"]["id"]
    return {"courtyard_id": cid, "room1": room1, "room2": room2, "tenant_id": tenant}


def pay_off(client, headers, bill_id: int, amount) -> dict:
    """把一张账单收到结清。"""
    r = client.post(f"/api/v1/bills/{bill_id}/pay", headers=headers, json={"amount": str(amount), "pay_method": "cash"})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def bills_of(client, headers, lease_id: int) -> list[dict]:
    return client.get(
        "/api/v1/bills", headers=headers, params={"lease_id": lease_id, "page_size": 100}
    ).json()["data"]["items"]


def deposit_bill_of(client, headers, lease_id: int) -> dict | None:
    for b in bills_of(client, headers, lease_id):
        if b["type"] == "deposit":
            return b
    return None
