import threading
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.core.errors import AppError
from app.services.lease_write_lock import _ProcessLockGate, lease_write_lock, _process_lock_gate


def test_process_gate_allows_only_one_waiter_and_releases_in_order():
    gate = _ProcessLockGate()
    assert gate.acquire(0)
    entered = threading.Event()
    released = threading.Event()
    result = []

    def waiter():
        entered.set()
        result.append(gate.acquire(1))
        if result[-1]:
            released.set()
            gate.release()

    thread = threading.Thread(target=waiter)
    thread.start()
    assert entered.wait(1)
    time.sleep(0.02)
    assert result == []
    gate.release()
    assert released.wait(1)
    thread.join(1)
    assert result == [True]


def test_process_gate_timeout_does_not_enter_or_need_a_connection():
    gate = _ProcessLockGate()
    assert gate.acquire(0)
    started = time.monotonic()
    assert gate.acquire(0.02) is False
    assert time.monotonic() - started < 0.5
    gate.release()
    assert gate.acquire(0)
    gate.release()


@pytest.mark.parametrize("timeout", [0, 0.01])
def test_process_gate_zero_or_short_timeout_is_bounded(timeout):
    gate = _ProcessLockGate()
    assert gate.acquire(0)
    assert gate.acquire(timeout) is False
    gate.release()


def test_busy_process_gate_rejects_before_borrowing_mysql_connection(monkeypatch):
    class URL:
        drivername = "mysql+pymysql"
        host = "127.0.0.1"
        port = 3306
        database = "gate_unit_test"

    class Bind:
        url = URL()

        def connect(self):
            raise AssertionError("process-gate waiter must not borrow a lock connection")

    class Session:
        def get_bind(self):
            return Bind()

    gate = _process_lock_gate(Bind())
    assert gate.acquire(0)
    try:
        with pytest.raises(AppError):
            with lease_write_lock(Session(), timeout=0, busy_code="lease_write_busy"):
                pass
    finally:
        gate.release()


def test_lock_engine_is_independent_null_pool_with_same_url():
    app_engine = create_engine(
        "mysql+pymysql://user:pass@localhost:3306/gate_engine_test"
        "?unix_socket=/private/tmp/gate_engine_test.sock"
    )
    try:
        lock_engine = __import__("app.services.lease_write_lock", fromlist=["_lock_engine"])._lock_engine(app_engine)
        assert isinstance(lock_engine.pool, NullPool)
        assert lock_engine.url == app_engine.url
        assert lock_engine is not app_engine
    finally:
        app_engine.dispose()
        lock_engine.dispose()


def test_connection_close_failure_still_releases_process_gate(monkeypatch):
    class URL:
        drivername = "mysql+pymysql"
        host = "127.0.0.1"
        port = 3306
        database = "gate_close_test"

    class Result:
        def scalar(self):
            return 1

    class Connection:
        def execute(self, *args, **kwargs):
            return Result()

        def close(self):
            raise RuntimeError("close failed")

    class LockEngine:
        def connect(self):
            return Connection()

    class Bind:
        url = URL()

    class Session:
        def get_bind(self):
            return Bind()

    monkeypatch.setattr(
        "app.services.lease_write_lock._lock_engine",
        lambda bind: LockEngine(),
    )
    with pytest.raises(RuntimeError, match="close failed"):
        with lease_write_lock(Session(), timeout=0):
            pass
    gate = _process_lock_gate(Bind())
    assert gate.acquire(0)
    gate.release()
