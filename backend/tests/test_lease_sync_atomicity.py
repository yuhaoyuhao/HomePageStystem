from contextlib import nullcontext
from datetime import date
from unittest.mock import MagicMock
from types import SimpleNamespace

import pytest

from app.domain.clock import FrozenClock
from app.services import lease_lifecycle


def test_sync_never_commits_marker_before_interrupted_advance(monkeypatch):
    db = MagicMock()
    db.get.return_value = None
    monkeypatch.setattr(lease_lifecycle, "lease_write_lock", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(lease_lifecycle, "reminder_days", lambda db: 30)

    def interrupted(*args):
        raise SystemExit("worker interrupted")

    monkeypatch.setattr(lease_lifecycle, "_advance", interrupted)
    with pytest.raises(SystemExit):
        lease_lifecycle.sync_lease_status(db, FrozenClock(date(2026, 9, 29)))

    db.commit.assert_not_called()


def test_force_sync_runs_even_after_today_was_marked(monkeypatch):
    db = MagicMock()
    db.get.return_value = SimpleNamespace(value="2026-09-29")
    monkeypatch.setattr(lease_lifecycle, "lease_write_lock", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(lease_lifecycle, "reminder_days", lambda db: 30)
    advance = MagicMock()
    monkeypatch.setattr(lease_lifecycle, "_advance", advance)

    lease_lifecycle.sync_lease_status(db, FrozenClock(date(2026, 9, 29)), force=True)

    advance.assert_called_once()
    db.commit.assert_called_once()
