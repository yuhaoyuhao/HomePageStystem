from types import SimpleNamespace

import pytest

from app.core import init_db


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class FakeConn:
    def __init__(self, versions):
        self.versions = versions

    def execute(self, statement):
        return FakeResult([(version,) for version in self.versions])


def test_production_schema_version_must_equal_repository_heads(monkeypatch):
    monkeypatch.setattr(init_db, "_migration_heads", lambda: {"0018"})
    init_db._assert_migration_head(FakeConn({"0018"}))
    with pytest.raises(RuntimeError, match="迁移版本不匹配"):
        init_db._assert_migration_head(FakeConn({"0017"}))


def test_production_init_does_not_create_tables(monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(init_db, "settings", SimpleNamespace(is_prod=True))
    monkeypatch.setattr(init_db.engine, "connect", lambda: Connection())
    monkeypatch.setattr(init_db, "_assert_migration_head", lambda conn: None)
    monkeypatch.setattr(init_db, "_init_defaults", lambda: None)
    monkeypatch.setattr(init_db.Base.metadata, "create_all", lambda **kwargs: (_ for _ in ()).throw(AssertionError()))
    init_db.init_db()
