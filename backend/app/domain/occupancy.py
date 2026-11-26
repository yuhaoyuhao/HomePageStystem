"""房间的占用状态：由合同派生，不由各处自行推导。

改造前 Room.status 有 5 个写入点（建房间、手工改、签约、续约、状态机、退租结算），
每一处都在自己重新回答「这间房现在算什么」。阶段 0 的房态断链 bug 正是漏改了其中一处：
待生效合同生效后房间永远停在「已预订」，房态看板与入住率跟着长期错。

现在只有 derive 一处回答这个问题。维修中 / 停用是人工意图，合同覆盖不了它们，
所以这里明确分成「派生」与「人工」两组。
"""
from datetime import timedelta

# 人工设置的状态：合同不会把它改掉，要先手工改回来
MANUAL_STATUSES = ("repairing", "disabled")

# 可以新签合同的房间状态：空置，或已被未生效合同预订。
# 「在租」排除在外（这间房有人住），维修中/停用是人工意图（不能出租）。
# 签约与批量导入都要判这条——以前两处各写一遍 `not in ("vacant", "booked")`。
RENTABLE_STATUSES = ("vacant", "booked")


def is_rentable(room_status: str) -> bool:
    """这个房态能不能新签合同。"""
    return room_status in RENTABLE_STATUSES


# 哪些合同状态算「占着这间房」。到期未退租也算——合同过期不等于人搬走。
LIVE_ON_SITE = ("active", "expiring", "expired")
RESERVED = ("pending",)


def lease_actions(lease_status: str, has_successor: bool = False) -> dict[str, bool]:
    """这份合同在页面上放出哪些操作入口：续约、办理退租、取消。前端按它显示按钮，不自己列状态。

    - 续约、办理退租：人住着的合同（`LIVE_ON_SITE`，含到期待退租）
    - 已经续约出接续合同（`has_successor`，口径归 services/succession）的不再放「续约」：
      再续一次 lease_creation 会拒（该合同已续约），按钮摆着只会让人以为没续上
    - 取消：还没生效的合同（`RESERVED`）。待生效合同不走退租结算，误签了就取消
    这是「入口放不放」的口径；真正执行时的校验仍在 `lease_creation` / `lease_checkout`。
    """
    on_site = lease_status in LIVE_ON_SITE
    return {"can_renew": on_site and not has_successor, "can_checkout": on_site, "can_cancel": lease_status in RESERVED}


def pick_current(leases):
    """一组合同（同一房间或同一租客）里「当前」的那份；没有占用中的返回 None。

    优先人还住着的（LIVE_ON_SITE），其次待生效的；同一类取 id 最大（最新签的）。
    例：到期待退租的旧合同 + 已续约的待生效新合同 → 当前是旧合同（人住在旧合同上）。
    房间卡片、租客档案、报修归属以前各写一份，挑法互相矛盾：房间取 id 最小、租客取 id 最大（B-11）。
    """
    occupying = [lease for lease in leases if lease.status in LIVE_ON_SITE or lease.status in RESERVED]
    if not occupying:
        return None
    return max(occupying, key=lambda lease: (lease.status in LIVE_ON_SITE, lease.id))


def initial_lease_status(start_date, end_date, today_) -> str:
    """新合同的初始状态。签约与批量导入共用这一个答案。

    结束日已经过了 → 到期待退租（`expired`）：导入的用途正是补录在履合同，
    包含「租期已满但人还没搬走」这一种，它从第一天就处于这个状态。页面签约不该
    产生这种合同，但历史上写的是 `active`，由状态机在下次读接口时翻成 `expired`——
    两条路径对「合同一开始就在过去」给出的答案不同，现在统一了。
    """
    if end_date < today_:
        return "expired"
    if start_date <= today_:
        return "active"
    return "pending"


def never_occupied_checkout(start_date):
    """取消（从未生效）的合同记的退租日：起租日前一天。

    退租日 = 起租日 是「住了 1 天就退租」，退租结算允许这样办，也按 1 天收租；取消的
    合同若也记成起租日，入住率/空置与出账都会把它当成住过 1 天。记成前一天，
    `checkout_date < start_date` 就是「从未入住」唯一的判断（lease 表没有对
    checkout_date 的 CHECK 约束，不受 ck_lease_end_after_start 影响）。
    判定一律用下面的 `never_occupied` / `checked_out` / `checked_out_clause`（A-10）。
    """
    return start_date - timedelta(days=1)


def never_occupied(lease) -> bool:
    """取消的合同：记了退租日、但早于起租日——从没入住过。"""
    return lease.checkout_date is not None and lease.checkout_date < lease.start_date


def checked_out(lease) -> bool:
    """真住过并已办退租结算（退租日不早于起租日）。和 `never_occupied` 互斥，都不成立 = 还没退租。"""
    return lease.checkout_date is not None and lease.checkout_date >= lease.start_date


def derive(lease_statuses) -> str:
    """给定一个房间上全部合同的状态，算出房间的占用状态。

    纯函数，不碰数据库——可以直接单测。
    """
    statuses = list(lease_statuses)
    if any(s in LIVE_ON_SITE for s in statuses):
        return "rented"
    if any(s in RESERVED for s in statuses):
        return "booked"
    return "vacant"


def occupied_until(lease, horizon, today_):
    """合同实际占用房间到哪一天（统计口径，纯函数）。

    报表的入住率/空置损失要按天算占用，与 derive 回答的是同一件事——放在这里，
    免得路由里再写一份副本：LIVE_ON_SITE 里「到期未退租也算占用」这条规则一改，
    报表不会跟着变，两个数会长期对不上。

    lease 只需有 status / start_date / end_date / checkout_date 四个属性。

    返回值早于 start_date 表示**从未入住**（取消的待生效合同，见
    `never_occupied_checkout`），调用方按 `[start_date, 返回值]` 求交集自然得 0 天。
    """
    if lease.checkout_date:
        if never_occupied(lease):
            return lease.start_date - timedelta(days=1)
        return lease.checkout_date
    if lease.status in LIVE_ON_SITE:
        # 人还住着：占用到 min(合同结束, 统计窗口, 今天)——没发生的日子不算占用
        return max(lease.end_date, min(horizon, today_))
    return lease.end_date


def occupied_days(leases, window_start, window_end, today_) -> int:
    """一间房在 [window_start, window_end] 里有人住的天数（统计口径，纯函数）。

    每份合同的占用区间 = `[start_date, occupied_until(...)]`，与窗口求交集后**按天取并集**：
    一间房一天要么有人要么没人。同日换租（上一任退租日 = 新合同起租日，D5）那一天两份合同
    都覆盖，计费上两边各收当天租金，但占用只算一天（D-03）——以前逐份合同相加再按窗口封顶，
    当月还有空置日时会把那天算两次，入住率偏高、空置损失偏低。

    leases 是同一间房的合同；入住率（按月）与空置损失（按窗口）都用它，不要在路由里再累加。
    """
    spans = []
    for lease in leases:
        s = max(lease.start_date, window_start)
        e = min(occupied_until(lease, window_end, today_), window_end)
        if e >= s:
            spans.append((s, e))
    total = 0
    cur_s = cur_e = None
    for s, e in sorted(spans):
        if cur_e is not None and s <= cur_e:
            cur_e = max(cur_e, e)
            continue
        if cur_e is not None:
            total += (cur_e - cur_s).days + 1
        cur_s, cur_e = s, e
    if cur_e is not None:
        total += (cur_e - cur_s).days + 1
    return total
