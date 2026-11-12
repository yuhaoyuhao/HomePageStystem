from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.v1 import auth, system
from app.core.errors import AppError, LAST_ADMIN, TOKEN_EXPIRED
from app.services import locks


def test_logout_rejects_refreshed_revoked_version(monkeypatch):
    stale = SimpleNamespace(id=3, token_version=1)
    current = SimpleNamespace(id=3, token_version=2, status=1)
    db = MagicMock()
    monkeypatch.setattr(locks, "lock_user", lambda db, user_id: current, raising=False)
    monkeypatch.setattr(auth, "log_op", lambda *args, **kwargs: None)
    monkeypatch.setattr(auth, "client_ip", lambda request: "127.0.0.1")

    with pytest.raises(AppError) as result:
        auth.logout(MagicMock(), stale, db)
    assert result.value.error == TOKEN_EXPIRED
    assert current.token_version == 2
    db.commit.assert_not_called()


def test_disabling_last_enabled_admin_is_rejected(monkeypatch):
    admin = MagicMock(id=1, role="admin", status=1)
    actor = MagicMock(id=2, role="admin", status=1)
    db = MagicMock()
    db.get.return_value = admin
    monkeypatch.setattr(locks, "lock_admins_and_user", lambda db, user_id: (admin, [admin]), raising=False)
    monkeypatch.setattr(system, "log_op", lambda *args, **kwargs: None)
    monkeypatch.setattr(system, "client_ip", lambda request: "127.0.0.1")
    body = SimpleNamespace(role=None, status=0, model_dump=lambda **kwargs: {"status": 0})

    with pytest.raises(AppError) as result:
        system.update_user(1, body, MagicMock(), db, actor)

    assert result.value.error == LAST_ADMIN
    db.commit.assert_not_called()


def test_password_change_rejects_session_revoked_while_waiting(monkeypatch):
    stale = SimpleNamespace(id=3, token_version=1)
    current = SimpleNamespace(id=3, token_version=2, status=1, password_hash="hash", role="staff", real_name="Test")
    db = MagicMock()
    monkeypatch.setattr(locks, "lock_user", lambda db, user_id: current)
    monkeypatch.setattr(auth, "verify_password", lambda *args: True)
    body = SimpleNamespace(old_password="old", new_password="new")

    with pytest.raises(AppError) as result:
        auth.change_password(body, MagicMock(), stale, db)

    assert result.value.error == TOKEN_EXPIRED
    db.commit.assert_not_called()
