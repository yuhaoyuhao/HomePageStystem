"""房间的占用状态：由合同派生，不由各处自行推导。

改造前 Room.status 有 5 个写入点（建房间、手工改、签约、续约、状态机、退租结算），
每一处都在自己重新回答「这间房现在算什么」。阶段 0 的房态断链 bug 正是漏改了其中一处：
待生效合同生效后房间永远停在「已预订」，房态看板与入住率跟着长期错。

现在只有 derive 一处回答这个问题。维修中 / 停用是人工意图，合同覆盖不了它们，
所以这里明确分成「派生」与「人工」两组。
"""

# 由合同推导出来的状态
DERIVED_STATUSES = ("vacant", "booked", "rented")
# 人工设置的状态：合同不会把它改掉，要先手工改回来
MANUAL_STATUSES = ("repairing", "disabled")

# 哪些合同状态算「占着这间房」。到期未退租也算——合同过期不等于人搬走。
LIVE_ON_SITE = ("active", "expiring", "expired")
RESERVED = ("pending",)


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
