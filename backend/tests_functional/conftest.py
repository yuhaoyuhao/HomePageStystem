"""金额功能测试的共用夹具：在「场景数据」上跑，不是每个用例一套空库。

和 tests/ 的区别：
- tests/ 每个用例 DROP DATABASE 重建，造最小数据验证单条规则；
- 这里整个 session 灌一次场景数据（scripts/seed_scenarios.py，62 个场景，期望金额见
  docs/testing/金额场景数据清单.md），用例在这批数据上查账、做操作、查口径一致性。

跑法（在 backend/ 目录；库名必须含 test，且每个 pytest 进程用自己的库，别共用）：
    export FUNC_TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test_func_xxx?charset=utf8mb4"
    ../.venv/bin/python -m pytest tests_functional/ -v
库不存在会自动创建；session 开始时会重灌场景数据（--reset），约 15 秒。
FUNC_SKIP_RESEED=1 跳过重灌（调试用，库里得已经是 --today 2026-09-29 的场景数据）。

**业务日期冻结在 2026-09-29**，与清单文档一致。

写用例的规矩：
- 用例之间可能有先后依赖，所以**会改数据的用例只动自己专属的场景合同**（在用例里用
  `scenario_lease()` 取），并在文件头注释写明占用了哪些 SC；读数据的用例不改任何东西。
- 需要「干净数据」时调 `reseed()`（约 15 秒，慎用）。
- 期望金额写在用例里，来自清单文档或独立手算（Decimal），不要从被测接口反推。
"""
import os
import subprocess
import sys
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

_URL = os.environ.get("FUNC_TEST_DATABASE_URL")
if not _URL:
    raise RuntimeError("请先 export FUNC_TEST_DATABASE_URL（库名必须含 test，建议每个 pytest 进程一个独立库）")

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

_parsed = make_url(_URL)
if "test" not in (_parsed.database or ""):
    raise RuntimeError(f"拒绝运行：库名 `{_parsed.database}` 不含 test，场景数据会整库重灌")
if (_parsed.port, _parsed.host) == (3306, "127.0.0.1") or _parsed.database == "rental_system":
    raise RuntimeError("拒绝运行：这看起来是真实库")

os.environ["DATABASE_URL"] = _URL
os.environ.setdefault("JWT_SECRET", "test-secret-only-for-pytest-0123456789")
os.environ.setdefault("AES_KEY", "test-aes-key-only-for-pytest-0123456789")
os.environ.setdefault("TIMEZONE", "Asia/Shanghai")
os.environ.setdefault("INTEGRITY_CACHE_SECONDS", "0")  # 用例间改数据后立刻看工作台自检
os.environ.setdefault("BCRYPT_ROUNDS", "4")  # 测试用最小成本，生产默认 12
os.environ["ADMIN_INIT_PASSWORD"] = "Init#Func2026"
os.environ["SEED_STAFF_PASSWORD"] = "Staff#Func2026"
ADMIN_INIT_PASSWORD = os.environ["ADMIN_INIT_PASSWORD"]
ADMIN_PASSWORD = "Admin#Func2026"
STAFF_PASSWORD = os.environ["SEED_STAFF_PASSWORD"]

TODAY = date(2026, 9, 29)
API = "/api/v1"

from fastapi.testclient import TestClient  # noqa: E402

from app.domain import clock as clock_module  # noqa: E402
from app.domain.clock import FrozenClock  # noqa: E402


def _ensure_database() -> None:
    root = _parsed._replace(database=None)  # URL.set(database=None) 不会清空库名
    eng = create_engine(root, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text(f"CREATE DATABASE IF NOT EXISTS `{_parsed.database}` CHARACTER SET utf8mb4"))
    eng.dispose()


def reseed() -> None:
    """清空并重灌场景数据（约 15 秒）。"""
    _ensure_database()
    env = dict(os.environ)
    r = subprocess.run(
        [sys.executable, str(BACKEND / "scripts" / "seed_scenarios.py"), "--today", TODAY.isoformat(),
         "--reset", "--confirm-database", _parsed.database],
        cwd=str(BACKEND), env=env, capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"重灌场景数据失败：\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")


def freeze() -> None:
    clock_module.use(FrozenClock(datetime.combine(TODAY, time(18, 0))))


@pytest.fixture(scope="session")
def _seeded():
    if os.environ.get("FUNC_SKIP_RESEED") != "1":
        reseed()
    yield


@pytest.fixture(scope="session")
def client(_seeded):
    from app.main import app
    freeze()
    with TestClient(app) as c:
        yield c
    clock_module.reset()


@pytest.fixture(autouse=True)
def _clock():
    """每个用例开始前把时钟拨回 2026-09-29（别的用例可能挪过）。"""
    freeze()
    yield
    freeze()


def _login(client, username: str, password: str) -> dict:
    r = client.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


@pytest.fixture(scope="session")
def admin(client):
    """admin 首次登录强制改密：用初始口令登录 → 改密 → 重新登录。已改过则直接登录。"""
    r = client.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    if r.status_code == 200:
        return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    headers = _login(client, "admin", ADMIN_INIT_PASSWORD)
    r = client.put(f"{API}/auth/password", headers=headers,
                   json={"old_password": ADMIN_INIT_PASSWORD, "new_password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return _login(client, "admin", ADMIN_PASSWORD)


@pytest.fixture(scope="session")
def staff(client):
    """房管员 xiaowang（权限低于管理员：不能退款、不能改押金金额等）。"""
    return _login(client, "xiaowang", STAFF_PASSWORD)


# ---------- 取数小工具（只读） ----------

def money(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"))


class Scenario:
    """按场景编号（房间号 SC-xx）取合同、账单。"""

    def __init__(self, client, admin):
        self.c, self.h = client, admin

    def leases(self, sc: str) -> list[dict]:
        r = self.c.get(f"{API}/leases", headers=self.h, params={"keyword": sc, "page_size": 100})
        assert r.status_code == 200, r.text
        return [x for x in r.json()["data"]["items"] if x.get("room_no") == sc]

    def lease(self, sc: str, index: int = 0) -> dict:
        items = sorted(self.leases(sc), key=lambda x: x["start_date"])
        assert items, f"没有找到场景 {sc} 的合同"
        return items[index]

    def bills(self, lease_id: int) -> list[dict]:
        r = self.c.get(f"{API}/bills", headers=self.h, params={"lease_id": lease_id, "page_size": 100})
        assert r.status_code == 200, r.text
        return r.json()["data"]["items"]

    def bill(self, lease_id: int, type_: str | None = None, period: str | None = None,
             label: str | None = None) -> dict:
        found = [b for b in self.bills(lease_id)
                 if (type_ is None or b["type"] == type_)
                 and (period is None or b["period"] == period)
                 and (label is None or b.get("type_label") == label)
                 and b["status"] != "voided"]
        assert found, f"lease {lease_id} 没有 type={type_} period={period} label={label} 的账单"
        return found[0]


@pytest.fixture(scope="session")
def sc(client, admin):
    return Scenario(client, admin)


def invariants(client, admin) -> dict:
    r = client.get(f"{API}/system/invariants", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()["data"]


# ---------- 运行顺序 ----------
# 整个目录一起跑时只灌一次场景数据，而 T1/T2/T3 的改动类用例会新建房间、合同、收款，
# 改掉全局汇总（工作台 KPI、收入月报、入住率）。核对「清单绝对值」的只读文件必须排在最前，
# 弄脏库的 *_99_* 文件排在最后（t3_99 结束时还会自己 reseed）。按文件分三组，组内保持原顺序。
_READONLY_FIRST = {
    "test_smoke_fixture.py",
    "test_t1_01_scenarios_readonly.py",
    "test_t2_01_readonly_scenarios.py",
    "test_t3_01_absolute.py",
    # 下面两个按「只有场景数据 + 本文件自建数据」断言绝对条数（账单 310 张、作废 22、押金 83、
    # 导出行数 = 列表条数等），排在别的改动类文件之后就对不上
    "test_t3_02_consistency.py",
    "test_t3_03_export_receipt.py",
    "test_t3_06_rooms_leases.py",
}


def pytest_collection_modifyitems(session, config, items):
    def group(item) -> int:
        name = item.path.name
        if name in _READONLY_FIRST:
            return 0
        if "_99_" in name:
            return 2
        return 1
    items.sort(key=group)  # sort 是稳定的：组内仍按收集顺序
