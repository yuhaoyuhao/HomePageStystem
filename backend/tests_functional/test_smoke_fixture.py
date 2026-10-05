"""夹具冒烟：场景数据灌好了、时钟冻结正确、两种账号都能登录、自检全绿。"""
from conftest import API, TODAY, invariants, money


def test_seed_loaded_and_clock_frozen(client, admin, sc):
    lease = sc.lease("SC-01")
    assert lease["status"] in ("active", "expiring")
    assert sc.bills(lease["id"])
    from app.utils.timez import today
    assert today() == TODAY


def test_staff_can_login_and_is_not_admin(client, staff):
    r = client.get(f"{API}/auth/me", headers=staff)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["role"] != "admin"


def test_invariants_green_on_fresh_seed(client, admin):
    data = invariants(client, admin)
    assert data["ok"], [c for c in data["checks"] if not c["ok"]]
