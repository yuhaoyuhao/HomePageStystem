"""其余枚举的中文标签，一处定义。

改造前这些表散在 bills.py、repairs.py、reports.py、bill_service.py 和前端 format.js 里，
其中「报修分类」在 repairs.py 与 reports.py 各有一份、「账单状态」在 bills.py 与 receipts.py
各有一份。副本一旦漂移就没人发现——账单在收据页显示错标签正是这么来的。

带行为的账单类型见 bill_kind.py；这里只放纯标签映射。
"""

ROOM_STATUS = {
    "vacant": "空置",
    "booked": "已预订",
    "rented": "在租",
    "repairing": "维修中",
    "disabled": "停用",
}

# 合同「还在生效链路上」与「仍占着房间」两组状态。
# 到期未退租的合同不在 LIVE 里（不能再出账），但在 OCCUPYING 里（房间没释放）。
LIVE_LEASE_STATUSES = ["pending", "active", "expiring"]
OCCUPYING_LEASE_STATUSES = ["pending", "active", "expiring", "expired"]

# 报修工单「没办完」的状态：待受理、处理中。工作台、房态看板、报修列表的「未完成」都用它。
OPEN_REPAIR_STATUSES = ["pending", "processing"]

LEASE_STATUS = {
    "pending": "待生效",
    "active": "履行中",
    "expiring": "即将到期",
    # 到期不等于人搬走：房间仍占用，需要办理退租结算才释放
    "expired": "到期待退租",
    "terminated": "已退租",
}

# 已退租合同是怎么结束的：同一个「已退租」状态底下其实有三种情况，页面要分开说，
# 否则续约接续的老合同会被读成「租客退过租、押金结算过」
LEASE_END_REASON = {
    "checked_out": "已退租",
    "cancelled": "已取消",
    "renewed": "已续约",
}

BILL_STATUS = {
    "unpaid": "待收",
    "partial": "部分已收",
    "paid": "已收",
    # 不是存储值：逾期是读接口按应缴日与宽限天数算出来的
    "overdue": "逾期",
    "voided": "已作废",
}

# 存储状态不因资金方向改变；退款展示标签仍由领域层统一提供。
REFUND_STATUS = {
    "unpaid": "待退", "partial": "部分已退", "paid": "已退",
    "overdue": "待退", "voided": "已作废",
}

# deposit = 押金抵扣：退租结算把押金（及多缴）核销到欠缴账单上记的流水，不是租客新付的钱。
# 只由 services/deposit_settlement 写入；收款接口的入参校验不接受它（手工收款选不到）。
PAY_METHOD = {"cash": "现金", "wechat": "微信", "alipay": "支付宝", "bank": "银行转账", "deposit": "押金抵扣"}
# 收款/退款接口可选的支付方式（手工登记的真实资金流）。押金抵扣是结算内部流水，不在此列。
# 前端收款下拉与 schemas 的入参校验应以这份为准，不要直接遍历 PAY_METHOD。
MANUAL_PAY_METHODS: list[str] = [k for k in PAY_METHOD if k != "deposit"]
DEPOSIT_OFFSET_PAY_METHOD = "deposit"

# 平房只有月付（D1）；合同表不存付款周期（迁移 0020 删除该列），这里只给展示用的标签。
PAY_CYCLE = {"monthly": "月付"}

REPAIR_CATEGORY = {
    "water_electric": "水电",
    "door_window": "门窗",
    "appliance": "家电",
    "furniture": "家具",
    "other": "其他",
}

REPAIR_STATUS = {"pending": "待受理", "processing": "处理中", "done": "已完成", "cancelled": "已取消"}

REPAIR_BEARER = {"landlord": "房东承担", "tenant": "租客承担"}

# 性别：0 = 未填（C-26；老数据可能是 NULL，同样按未填显示）。前端从 /meta/enums 取标签，不再写死「男 / 女」（D-22）
GENDER_UNKNOWN = 0
GENDER = {1: "男", 2: "女"}
GENDER_UNKNOWN_LABEL = "未填"


def label(mapping: dict, code: str) -> str:
    return mapping.get(code, code)
