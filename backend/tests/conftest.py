"""测试夹具：每个用例一套干净的数据，互不串数据。

会话开始整库重建一次；之后每个用例前清空全部表（TRUNCATE），表结构不再反复删建。

跑法（在 backend 目录）：
    ../.venv/bin/python -m pytest tests/ -v

测试按**生产同款的 MySQL** 跑，不再用 SQLite——DECIMAL 精度、ENUM、FOR UPDATE
这些行为两者并不一致，用 SQLite 测出来的绿灯说明不了生产没问题。

测试库（默认 rental_test）不存在时会自动创建，不需要手工 CREATE DATABASE。
连接串的取值顺序：环境变量 TEST_DATABASE_URL（CI 用这个）→ backend/.env.test 里的
TEST_DATABASE_URL（本机的固定存放处，不进版本库，建法见 README「测试」一节）→ 内置默认。
临时换实例用环境变量：
    TEST_DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/rental_test ../.venv/bin/python -m pytest tests/

指定业务日期跑全量，用来揪日期脆弱的用例（金额折算/账期边界类）：
    TEST_TODAY=2026-09-30 ../.venv/bin/python -m pytest tests/

同一个测试库一次只允许一个 pytest 进程（文件锁）：并发跑会交错 drop/create 表，
报出和真实改动无关的「table already exists」假 ERROR。要并行就指定不同的库。

不碰数据库的规则单测（tests/test_billing_rules.py）不需要 MySQL 在跑，可以单独执行。
"""
import fcntl
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 用 root：测试要建库/删表，业务账号 rental 只有单库权限
DEFAULT_TEST_DB_URL = "mysql+pymysql://root@127.0.0.1:3306/rental_test?charset=utf8mb4"
# 本机测试账号的连接串放这里（含密码，.gitignore 已忽略）。只取 TEST_DATABASE_URL 一个键，
# 文件里写别的配置不会生效；文件不存在时 dotenv_values 返回空字典
LOCAL_TEST_ENV_FILE = Path(__file__).resolve().parents[1] / ".env.test"
os.environ["DATABASE_URL"] = (
    os.getenv("TEST_DATABASE_URL")
    or dotenv_values(LOCAL_TEST_ENV_FILE).get("TEST_DATABASE_URL")
    or DEFAULT_TEST_DB_URL
)
os.environ.setdefault("JWT_SECRET", "test-secret-only-for-pytest-0123456789")
os.environ.setdefault("AES_KEY", "test-aes-key-only-for-pytest-0123456789")
os.environ.setdefault("TIMEZONE", "Asia/Shanghai")
# 用例之间整库重建，工作台自检结果不能跨用例复用
os.environ.setdefault("INTEGRITY_CACHE_SECONDS", "0")
# 锁序自检（services/locks.py）：同一事务里回头锁前面的层级直接抛错，不等到并发死锁才发现
os.environ.setdefault("LOCK_ORDER_STRICT", "1")
# bcrypt 用最小成本：每个用例的夹具要哈希 5 次，12 轮时单这一项就占全量一半以上的耗时
os.environ.setdefault("BCRYPT_ROUNDS", "4")

from contextlib import contextmanager  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import URL, create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.core.database import engine  # noqa: E402
from app.domain import clock as clock_module  # noqa: E402
from app.domain.clock import FrozenClock  # noqa: E402
from app.main import app  # noqa: E402
from app.utils.timez import system_now  # noqa: E402

ADMIN_INIT_PASSWORD = "admin123"
ADMIN_PASSWORD = "Admin#Test2026"
STAFF_PASSWORD = "Staff#Test2026"

# TEST_TODAY 指定业务日期时，TODAY 与业务时钟都停在那一天——被测代码算折算、
# 账期、逾期用的都是同一个「今天」，只有 JWT/直链签名走真实时间（core/security）。
_TODAY_ENV = os.getenv("TEST_TODAY")
FROZEN_TODAY = date.fromisoformat(_TODAY_ENV) if _TODAY_ENV else None
TODAY = FROZEN_TODAY if FROZEN_TODAY is not None else system_now().date()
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
            f"测试按生产同款数据库跑，账号需要有建库权限。两种办法：\n"
            f"    本机 MySQL：建测试账号，把连接串写进 backend/.env.test（见 README「测试」一节）\n"
            f"    或 ./scripts/dev.sh --mysql        # 用 Docker / Podman 起一个开发库\n"
            f"临时换实例用环境变量（优先于 .env.test）：\n"
            f"    TEST_DATABASE_URL=mysql+pymysql://user:pass@host:port/rental_test\n"
            f"（不碰数据库的规则单测可以直接跑：pytest tests/test_billing_rules.py）\n"
            f"原始错误：{getattr(exc, 'orig', exc)}"
        ) from None


def _acquire_db_lock():
    """同一测试库同一时刻只放一个 pytest 进程进来，返回释放锁的回调。

    并发跑同一个库会交错执行 drop_all/create_all，报出「table already exists」
    这种和真实改动毫无关系的 ERROR——错误指向库竞争，比真失败还难查。
    """
    url = make_url(os.environ["DATABASE_URL"])
    lock_path = Path(tempfile.gettempdir()) / (
        f"homepage-system-test-{url.host}-{url.port}-{url.database}.lock"
    )
    fh = open(lock_path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise RuntimeError(
            f"测试库 `{url.database}`（{url.host}:{url.port}）已被另一个 pytest 进程占用，"
            f"并发跑同一个库会互相删表、报出假 ERROR。\n"
            f"等那个进程结束再跑，或给这次跑指定另一个库：\n"
            f"    TEST_DATABASE_URL=mysql+pymysql://user:pass@host:port/{url.database}_2 "
            f"../.venv/bin/python -m pytest tests/"
        ) from None
    fh.write(str(os.getpid()))
    fh.flush()

    def release() -> None:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()

    return release


def _rebuild_database() -> None:
    """session 开始把测试库整个删掉重建，抹掉上一轮中断可能留下的表和约束。"""
    url = make_url(os.environ["DATABASE_URL"])
    name = url.database
    server_url = URL.create(
        url.drivername,
        username=url.username,
        password=url.password,
        host=url.host,
        port=url.port,
        query=url.query,
    )
    engine.dispose()  # 先断池里的旧连接，否则占着导致 DROP 失败
    server = create_engine(server_url, pool_pre_ping=True)
    try:
        with server.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
            conn.execute(text(f"CREATE DATABASE `{name}` DEFAULT CHARACTER SET utf8mb4"))
            conn.commit()
    except SQLAlchemyError as exc:
        raise RuntimeError(
            f"重建测试库 `{name}` 失败（账号需要有建库/删库权限）：{getattr(exc, 'orig', exc)}"
        ) from None
    finally:
        server.dispose()


def _assert_test_database() -> None:
    """护栏：测试会对库执行 DROP DATABASE 再重建，库名不含 test 就拒绝执行。

    测试夹具每个用例都在重建库，一次误设就是整库没了：TEST_DATABASE_URL 若指到
    .env 的 DATABASE_URL（真实库），_rebuild_database 会把业务库 DROP 掉、重建成
    空库——合同、账单、账号全部消失，事后没有任何东西会告诉你这是个测试。
    端口和密码都拦不住这种误设，只有库名能。
    """
    url = make_url(os.environ["DATABASE_URL"])
    name = url.database or ""
    if "test" not in name.lower():
        raise RuntimeError(
            f"拒绝执行：`{name}` 不像测试库（库名必须含 test）。\n"
            f"测试要建库删库，真实库指过来等于删库：\n"
            f"    跑测试：TEST_DATABASE_URL=mysql+pymysql://user:pass@host:port/rental_test \\\n"
            f"              ../.venv/bin/python -m pytest tests/\n"
            f"    真实库是 .env 里的 DATABASE_URL（{name}），只给应用用，不要指给测试。"
        )


@pytest.fixture(scope="session")
def database():
    """只有真正用到库的测试才会触发建库——规则单测不需要 MySQL 在跑。"""
    _assert_test_database()
    _ensure_database()
    release_lock = _acquire_db_lock()
    try:
        _rebuild_database()
        yield os.environ["DATABASE_URL"]
    finally:
        release_lock()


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


def _reset_clock() -> None:
    """回到真实时钟；指定了 TEST_TODAY 就重拨回冻结的那一天。"""
    clock_module.reset()
    if FROZEN_TODAY is not None:
        clock_module.use(FrozenClock(FROZEN_TODAY))


def _truncate_all_tables() -> None:
    """清空测试库里的全部表，表结构保留。

    以前每个用例前后各 drop_all 一次、lifespan 里再 create_all 一次：17 张表三轮 DDL，
    每个用例约 0.5 秒，全量光这一项就是几分钟。表结构整个会话不变（session 开始已整库重建），
    用例之间只需要清数据。TRUNCATE 会把自增 id 归零，和以前删表重建后的起点一致。
    表还没建（会话第一个用例）时查不到表，直接跳过；lifespan 的 create_all 会补齐。
    """
    with engine.begin() as conn:
        tables = conn.execute(text(
            "SELECT TABLE_NAME FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'"
        )).scalars().all()
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        try:
            for name in tables:
                conn.execute(text(f"TRUNCATE TABLE `{name}`"))
        finally:
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


@pytest.fixture()
def client(database):
    _reset_clock()
    _truncate_all_tables()
    with TestClient(app) as c:  # lifespan 里会 create_all（表已在则跳过）+ 建初始管理员
        yield c
    _reset_clock()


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


def _is_electric_deposit(bill: dict) -> bool:
    return any(line["code"] == "electric_deposit" for line in bill.get("charge_lines") or [])


def deposit_bill_of(client, headers, lease_id: int) -> dict | None:
    """房屋押金单。电费押金（ADR-0010）同为 type=deposit 的账单，按行项目区分开。"""
    for b in bills_of(client, headers, lease_id):
        if b["type"] == "deposit" and not _is_electric_deposit(b):
            return b
    return None


def electric_deposit_bill_of(client, headers, lease_id: int) -> dict | None:
    """电费押金单（type=deposit、行项目 electric_deposit）。"""
    for b in bills_of(client, headers, lease_id):
        if b["type"] == "deposit" and _is_electric_deposit(b):
            return b
    return None
