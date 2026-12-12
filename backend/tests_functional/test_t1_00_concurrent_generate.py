"""T1-00：并发出账不得 500（U-10，原 BUG-05：MySQL 死锁 1213）。

单独成文件、文件名 00，是为了排在所有 T1 文件**最前面**（紧跟冒烟用例之后）：上一轮在刚灌好场景数据、
库里合同还很少的状态下这个死锁几乎必现（每轮 6 个并发请求里 2~3 个 500）。修复轮把「状态推进 + 出账」
放进合同写入互斥锁并兜了一层死锁重试，本文件验证：并发出账**全部 200**，终态每张账单恰好一张。

第二轮新发现（BUG-NEW-01）：出账本身已不再 500，但**两个签约 / 续约同时提交**（不同房间、不同租客，与出账无关）
仍会撞 InnoDB 死锁 1213 → 500：签约事务里 `find_overlaps` 的加锁读（FOR SHARE）在 `ix_lease_tenant_id` 上拿了间隙锁，
随后 `next_no` 写 `sys_sequence`（INSERT … ON DUPLICATE KEY UPDATE）拿行 X 锁、再插 lease 要插入意向锁——两个签约
互相等待。见下面两个 xfail 用例。

占用数据：自建房间 `T1-xxxx`、合同落在 `env.next_year()` 分配的未来年份（全部月付、无固定费用）；不碰 SC 场景。
"""
import threading
from datetime import date

import pytest

from t1_helpers import env, money, per


def _mk(env, year, rent="1000"):
    return env.lease(date(year, 1, 1), date(year, 12, 31), rent)


def _fire(env, periods: list[str]) -> list:
    out = []
    barrier = threading.Barrier(len(periods))

    def worker(p):
        barrier.wait(timeout=10)
        out.append((p, env.generate(p)))

    ts = [threading.Thread(target=worker, args=(p,)) for p in periods]
    [t.start() for t in ts]
    [t.join(timeout=180) for t in ts]
    assert len(out) == len(periods), "有线程没有返回（卡死？）"
    return out


def test_concurrent_generate_never_returns_500(env):
    """同时点两次/多次「生成账单」（双击、两个管理员）。期望：全部 200（后到者串行等待、created_count=0），不能 500。
    做 20 轮、每轮 6 个并发请求（3 个账期各 2 个），任何一次非 200 即失败（上一轮 BUG-05 每轮 2~3 个 500）。"""
    y = env.next_year()
    leases = [_mk(env, y) for _ in range(3)]
    bad = []
    for rnd in range(20):
        pers = [per(y, 1 + rnd % 12), per(y, 1 + (rnd + 1) % 12), per(y, 1 + (rnd + 2) % 12)] * 2
        bad += [(p, r) for p, r in _fire(env, pers) if r.status != 200]
    assert not bad, f"{len(bad)} 个并发出账请求失败：{[(p, repr(r)[:160]) for p, r in bad[:3]]}"
    # 终态：每份合同 12 个月各一张，金额 1000
    for lease in leases:
        bills = env.bills(lease["id"])
        assert sorted(b["period"] for b in bills) == [per(y, m) for m in range(1, 13)]
        assert all(money(b["amount_due"]) == money("1000") for b in bills)


@pytest.mark.parametrize("threads", [2, 4, 8])
def test_concurrent_generate_same_period_creates_each_bill_once(env, threads):
    """同账期并发出账：全部 200，且所有响应的 created 合起来每份合同恰好一张（不重复、不丢）。"""
    y = env.next_year()
    leases = [_mk(env, y, rent) for rent in ("1000", "1234.56", "999.99", "0.01")]
    rooms = {l["room_id"] for l in leases}
    results = _fire(env, [f"{y}-03"] * threads)
    assert all(r.status == 200 for _p, r in results), [repr(r)[:160] for _p, r in results if r.status != 200]
    made = [b for _p, r in results for b in r.data["created"] if b["room_id"] in rooms]
    # 4 份月付合同 3 月整月：各 1 张 rent（月租 0.01 整月也是 0.01 > 0，照出）
    assert sorted(money(b["amount"]) for b in made) == sorted(money(x) for x in ("1000", "1234.56", "999.99", "0.01")), made
    for l in leases:
        keys = [(b["type"], b["period"]) for b in env.bills(l["id"])]
        assert keys == [("rent", f"{y}-03")], keys


# ------------------------------------------------------------------ BUG-NEW-01：并发签约 / 续约（与出账同族的写路径）
def _concurrent(jobs) -> list:
    out = []
    barrier = threading.Barrier(len(jobs))

    def wrap(name, fn, args):
        barrier.wait(timeout=10)
        out.append((name, fn(*args)))

    ts = [threading.Thread(target=wrap, args=j) for j in jobs]
    [t.start() for t in ts]
    [t.join(timeout=180) for t in ts]
    assert len(out) == len(jobs), "存在未返回的并发请求"
    return out


def test_concurrent_signing_on_different_rooms_never_returns_500(env):
    """两位管理员同时给**不同房间**签约（各自新租客）：彼此没有任何冲突，期望全部 200。
    做 8 轮、每轮 4 个并发签约；实测每轮都有 2~3 个 500（OperationalError 1213，事务回滚、合同没建成）。"""
    bad = []
    for _ in range(8):
        y = env.next_year()
        rooms = [env.room() for _ in range(4)]
        jobs = [("sign", env.lease_req, (r["id"], date(y, 2, 1), date(y, 12, 31), "1000")) for r in rooms]
        bad += [(n, r.status, r.text[:160]) for n, r in _concurrent(jobs) if r.status != 200]
    assert not bad, f"{len(bad)} 个并发签约失败：{bad[:2]}"


def test_concurrent_renewals_with_generate_never_return_500(env):
    """两份不相干合同同时续约，同时还有人在出账：期望全部 200。做 8 轮、每轮 3 个续约 + 2 个出账。"""
    bad = []
    for _ in range(8):
        y = 2030  # 履行中的合同，避免跨入 2035 年无合同的空账期
        base = [env.lease(date(2026, 9, 1), date(y, 12, 31), "1000") for _ in range(3)]
        jobs = [("renew", env.renew, (l["id"], date(y + 1, 6, 30))) for l in base]
        jobs += [("generate", env.generate, (per(y, m),)) for m in (1, 2)]
        results = _concurrent(jobs)
        bad += [(n, r.status, r.text[:160]) for n, r in results if r.status != 200]
        for lease in base:
            keys = [(b["type"], b["period"]) for b in env.bills(lease["id"])]
            assert sorted(keys) == [("rent", per(y, 1)), ("rent", per(y, 2))]
    assert not bad, f"{len(bad)} 个并发请求失败：{bad[:2]}"
