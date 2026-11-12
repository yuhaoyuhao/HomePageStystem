from sqlalchemy import (
    DECIMAL,
    CheckConstraint,
    Column,
    Computed,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    BigInteger,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import foreign, relationship

from ..core.database import Base
from ..domain.limits import ADULTS_MAX, ADULTS_MIN, CHILDREN_MAX, CHILDREN_MIN

PK = BigInteger


class SysUser(Base):
    __tablename__ = "sys_user"

    id = Column(PK, primary_key=True, autoincrement=True)
    username = Column(String(50), unique=True, nullable=False, comment="登录名")
    password_hash = Column(String(128), nullable=False)
    real_name = Column(String(50), nullable=False, comment="姓名")
    phone = Column(String(20))
    # server_default 与迁移建出的列一致：测试库用 create_all 建表，少了它们就和生产表结构不一样（B-15，
    # tests/test_schema_parity.py 比对两者）
    role = Column(Enum("admin", "staff", name="user_role"), nullable=False, default="staff", server_default="staff", comment="admin管理员 staff房管员")
    status = Column(SmallInteger, nullable=False, default=1, server_default="1", comment="1启用 0停用")
    must_change_password = Column(SmallInteger, nullable=False, default=0, server_default="0", comment="1需强制修改密码(初始/重置后)")
    failed_attempts = Column(SmallInteger, nullable=False, default=0, server_default="0", comment="连续登录失败次数")
    locked_until = Column(DateTime, comment="锁定到期时间")
    # 令牌版本：改密/重置/停用/登出时递增，payload 里的 ver 不匹配即视为旧令牌失效。
    # 没有它，管理员重置密码后对方手里的旧 access token 还能用满 12 小时。
    token_version = Column(Integer, nullable=False, default=0, server_default="0", comment="令牌版本号")
    last_login_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())


class Courtyard(Base):
    __tablename__ = "courtyard"

    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, comment="院落名称")
    address = Column(String(255), nullable=False)
    images = Column(JSON, comment="院落照片")
    water_price = Column(DECIMAL(10, 2), nullable=False, default=5, server_default="5.00", comment="默认水价 元/吨")
    electric_price = Column(DECIMAL(10, 2), nullable=False, default=1.5, server_default="1.50", comment="默认电价 元/度")
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())

    rooms = relationship("Room", back_populates="courtyard")


class Room(Base):
    __tablename__ = "room"
    __table_args__ = (
        UniqueConstraint("courtyard_id", "room_no", name="uk_courtyard_room"),
        # 数据库层兜底：定价不能为负（应用层校验之外的最后防线，防绕过接口直连改库）
        CheckConstraint("rent_price >= 0", name="ck_room_rent_nonneg"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    courtyard_id = Column(BigInteger, ForeignKey("courtyard.id"), nullable=False, index=True)
    room_no = Column(String(30), nullable=False, comment="房间号")
    area = Column(DECIMAL(6, 2), comment="面积 m²")
    rent_price = Column(DECIMAL(10, 2), nullable=False, comment="月租定价")
    facilities = Column(JSON, comment="设施清单")
    images = Column(JSON, comment="房间图片")
    status = Column(
        Enum("vacant", "booked", "rented", "repairing", "disabled", name="room_status"),
        nullable=False,
        default="vacant",
        server_default="vacant",
        comment="空置/已预订/在租/维修中/停用",
    )
    water_price = Column(DECIMAL(10, 2), comment="覆盖院落默认水价")
    electric_price = Column(DECIMAL(10, 2), comment="覆盖院落默认电价")
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())

    courtyard = relationship("Courtyard", back_populates="rooms")
    leases = relationship("Lease", back_populates="room")
    status_history = relationship(
        "RoomStatusHistory",
        back_populates="room",
        order_by="RoomStatusHistory.effective_from, RoomStatusHistory.id",
        passive_deletes=True,
    )


class RoomStatusHistory(Base):
    """房间人工可用状态的生效记录。

    合同派生出的 vacant/booked/rented 不写入这里，只有房主明确设置的
    状态才形成事件。迁移为既有房间写一条 legacy_baseline，生效日是迁移日；
    在此之前历史未知，统计按可用处理，不用今天的 status 回写过去。
    """

    __tablename__ = "room_status_history"
    __table_args__ = (
        Index("idx_room_status_history_room_date", "room_id", "effective_from", "id"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("room.id", name="fk_room_status_history_room"), nullable=False, index=True)
    status = Column(String(20), nullable=False, comment="人工状态或迁移基准")
    effective_from = Column(Date, nullable=False, index=True, comment="业务时区生效日")
    source = Column(String(30), nullable=False, server_default="manual", comment="manual/legacy_baseline")
    operator_id = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    room = relationship("Room", back_populates="status_history")


class Tenant(Base):
    __tablename__ = "tenant"
    __table_args__ = (Index("uk_tenant_id_card", "id_card_hash", unique=True),)

    id = Column(PK, primary_key=True, autoincrement=True)
    name = Column(String(50), nullable=False)
    # 0 = 未填（C-26，入口在 schemas.TenantIn）；列注释沿用迁移里的写法，改它要出迁移
    gender = Column(SmallInteger, default=1, server_default="1", comment="1男 2女")
    phone = Column(String(20), nullable=False, index=True)
    id_card_no = Column(Text, comment="身份证号 AES 加密存储")
    # 加密带随机 IV 无法比较，另存 HMAC 摘要用于查重（不可逆，不能反推证件号）
    # 唯一索引兜底并发建档/并发导入的查重击穿（迁移 0007，命名见 __table_args__）
    id_card_hash = Column(String(64), comment="身份证号 HMAC-SHA256 摘要，用于查重")
    emergency_contact = Column(String(100), comment="紧急联系人")
    occupation = Column(String(50))
    source = Column(String(50), comment="来源渠道")
    is_blacklist = Column(SmallInteger, nullable=False, default=0, server_default="0", comment="1黑名单")
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())

    leases = relationship("Lease", back_populates="tenant")


class Lease(Base):
    __tablename__ = "lease"
    __table_args__ = (
        Index("idx_lease_status_end", "status", "end_date"),
        # 合同期限与金额的 schema 约束（迁移 0006 会先校验存量数据再加）
        CheckConstraint("end_date > start_date", name="ck_lease_end_after_start"),
        CheckConstraint("deposit >= 0", name="ck_lease_deposit_nonneg"),
        CheckConstraint("rent_price >= 0", name="ck_lease_rent_nonneg"),
        # 迁移 0011：电费押金非负、大人 1-20、小孩 0-20
        CheckConstraint("electric_deposit IS NULL OR electric_deposit >= 0", name="ck_lease_electric_deposit_nonneg"),
        # 人数上下限取 domain/limits（B-11）。库里的 CHECK 由迁移 0011 建：改 limits 必须同时写一个
        # 迁移改 CHECK，否则接口放行、入库被 3819 拒成 500（tests/test_schema_parity 比对迁移库与模型的 CHECK）
        CheckConstraint(f"adults BETWEEN {ADULTS_MIN} AND {ADULTS_MAX}", name="ck_lease_adults_range"),
        CheckConstraint(f"children BETWEEN {CHILDREN_MIN} AND {CHILDREN_MAX}", name="ck_lease_children_range"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    lease_no = Column(String(32), unique=True, nullable=False, comment="合同编号")
    room_id = Column(BigInteger, ForeignKey("room.id"), nullable=False, index=True)
    tenant_id = Column(BigInteger, ForeignKey("tenant.id"), nullable=False, index=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    rent_price = Column(DECIMAL(10, 2), nullable=False, comment="签约月租")
    deposit = Column(DECIMAL(10, 2), nullable=False, default=0, server_default="0.00", comment="押金")
    # 电费押金约定金额（ADR-0010）：签约单独开一张押金类账单，退租与房屋押金合并结算。
    # 实收看账单（deposit_settlement），不看这个字段。
    # NULL = 功能上线前的老合同、尚未约定（补开电费押金的候选）；数值（含 0）= 已明确约定
    electric_deposit = Column(DECIMAL(10, 2), nullable=True, comment="电费押金(约定)；NULL=老合同未约定")
    # 入住人数（大人 / 小孩分开）：水费按人计时抄表页按它预填（services/water_fee.py）。
    # 小孩由录入人判断，系统不按年龄自动算
    adults = Column(SmallInteger, nullable=False, default=1, server_default="1", comment="入住大人数")
    children = Column(SmallInteger, nullable=False, default=0, server_default="0", comment="入住小孩数")
    payment_cycle = Column(
        Enum("monthly", "quarterly", "semiyearly", "yearly", name="pay_cycle"),
        nullable=False,
        default="monthly",
        server_default="monthly",
        comment="付款周期",
    )
    payment_day = Column(SmallInteger, nullable=False, default=1, server_default="1", comment="每期交租日")
    # 每月固定收取的杂费，如 [{"name":"网费","amount":50}]
    fixed_fees = Column(JSON, comment="固定费用项(每月)")
    status = Column(
        Enum("pending", "active", "expiring", "expired", "terminated", name="lease_status"),
        nullable=False,
        default="pending",
        server_default="pending",
        comment="待生效/履行中/即将到期/已到期/已退租",
    )
    sign_date = Column(Date, comment="签约日期")
    checkout_date = Column(Date, comment="实际退租日期")
    contract_files = Column(JSON, comment="合同扫描件")
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())

    room = relationship("Room", back_populates="leases")
    tenant = relationship("Tenant", back_populates="leases")
    bills = relationship("Bill", back_populates="lease")


class Bill(Base):
    __tablename__ = "bill"
    __table_args__ = (
        Index("idx_bill_status_due", "status", "due_date"),
        Index("idx_bill_period", "period"),
        Index("idx_bill_type", "type"),
        # 抄表同步 / 锁定判定 / 退租重算都按 (房间, 账期, 类型) 定位账单
        Index("idx_bill_room_period_type", "room_id", "period", "type"),
        # 金额非负是数据库层兜底；已收 ≤ 应收这类跨字段关系涉及作废/部分收款口径，
        # 放在 services/invariants.py 的自检里报告，不进 schema 约束
        CheckConstraint("amount_due >= 0", name="ck_bill_amount_due_nonneg"),
        CheckConstraint("amount_received >= 0", name="ck_bill_amount_received_nonneg"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    bill_no = Column(String(32), unique=True, nullable=False, comment="账单编号")
    lease_id = Column(BigInteger, ForeignKey("lease.id"), nullable=False, index=True)
    room_id = Column(BigInteger, ForeignKey("room.id"), nullable=False, index=True)
    type = Column(
        Enum(
            "rent",
            "utility",
            "water",
            "electric",
            "gas",
            "network",
            "other",
            "deposit",
            "deposit_refund",
            "compensation",
            name="bill_type",
        ),
        nullable=False,
        comment="租金/水电合并/水/电/燃气/网费/其他/押金/押金退还/赔偿",
    )
    period = Column(String(7), comment="账期 YYYY-MM")
    detail = Column(JSON, comment="费用明细 {rent,water,electric,fixed}，综合账单使用")
    income_basis = Column(JSON, comment="迁移时历史收款分摊估算基准")
    refund_source_bill_id = Column(BigInteger, ForeignKey("bill.id", name="fk_bill_refund_source"), index=True)
    amount_due = Column(DECIMAL(10, 2), nullable=False, comment="应收金额")
    amount_received = Column(DECIMAL(10, 2), nullable=False, default=0, server_default="0.00", comment="已收金额")
    due_date = Column(Date, nullable=False, comment="应缴日期")
    paid_at = Column(DateTime, comment="结清时间")
    status = Column(
        Enum("unpaid", "partial", "paid", "overdue", "voided", name="bill_status"),
        nullable=False,
        default="unpaid",
        server_default="unpaid",
        comment="待收/部分已收/已收/逾期/作废",
    )
    remark = Column(String(500))
    created_at = Column(DateTime, server_default=func.now())

    lease = relationship("Lease", back_populates="bills")
    room = relationship("Room")
    payments = relationship("PaymentRecord", back_populates="bill", foreign_keys="PaymentRecord.bill_id")


class MeterReading(Base):
    """一条抄表读数 = 某房某表某月里**某份合同的一段**。

    月中换租时同月有两段：上一任的退租终读（lease_id=A）与新租客的月底读数
    （lease_id=C），各由自己合同的承载账单收费。以前唯一键是 (房, 表, 月)，
    新租客的读数录不进来，只能改上一任的终读，用量记进了已退租的结算单。
    没有合同占用时（空置期）lease_id 为空。归属与读数链顺序见 services/meter_chain.py。
    """

    __tablename__ = "meter_reading"
    __table_args__ = (
        # lease_key = COALESCE(lease_id, 0)：MySQL 唯一索引里 NULL 互不相等，
        # 直接用 lease_id 会让空置期读数失去唯一性保护
        UniqueConstraint("room_id", "meter_type", "billing_month", "lease_key", name="uk_room_type_month_lease"),
        # 抄表历史按账期筛；唯一索引左前缀是 room_id 用不上
        Index("idx_meter_billing_month", "billing_month"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("room.id"), nullable=False, index=True)
    lease_id = Column(BigInteger, ForeignKey("lease.id", name="fk_meter_reading_lease"), nullable=True, index=True, comment="读数归属合同（段）")
    lease_key = Column(BigInteger, Computed("coalesce(`lease_id`,0)", persisted=True), comment="唯一键用：lease_id 空记 0")
    meter_type = Column(Enum("water", "electric", name="meter_type"), nullable=False, comment="水/电表")
    reading = Column(DECIMAL(12, 2), nullable=False, comment="本次读数")
    previous_reading = Column(DECIMAL(12, 2), comment="上次读数")
    usage_amount = Column(DECIMAL(12, 2), comment="用量 = 本次 - 上次")
    unit_price = Column(DECIMAL(10, 2), nullable=False, comment="抄表时单价")
    amount = Column(DECIMAL(10, 2), comment="金额 = 用量 × 单价")
    reading_date = Column(Date, nullable=False)
    billing_month = Column(String(7), nullable=False, comment="账期 YYYY-MM")
    operator_id = Column(BigInteger)
    created_at = Column(DateTime, server_default=func.now())

    room = relationship("Room")


class WaterCharge(Base):
    """某合同某账期的水费（按人计，ADR-0010）。

    两种录法二选一：填人数（金额 = 大人数 × 大人单价 + 小孩数 × 小孩单价，两个单价都存
    快照，以后调价不影响历史），或直接填金额（人数与单价为空）。一份合同一个账期一条。
    金额进该合同该账期承载账单的 `water` 行（与历史水表读数金额相加），规则与取数
    都在 services/water_fee.py。
    """

    __tablename__ = "water_charge"
    __table_args__ = (
        UniqueConstraint("lease_id", "billing_month", name="uk_water_charge_lease_month"),
        Index("idx_water_charge_month", "billing_month"),
        CheckConstraint("amount >= 0", name="ck_water_charge_amount_nonneg"),
        CheckConstraint(f"adults IS NULL OR adults BETWEEN {ADULTS_MIN} AND {ADULTS_MAX}", name="ck_water_charge_adults_range"),
        CheckConstraint(f"children IS NULL OR children BETWEEN {CHILDREN_MIN} AND {CHILDREN_MAX}", name="ck_water_charge_children_range"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    room_id = Column(BigInteger, ForeignKey("room.id"), nullable=False, index=True)
    lease_id = Column(BigInteger, ForeignKey("lease.id"), nullable=False)
    billing_month = Column(String(7), nullable=False, comment="账期 YYYY-MM")
    adults = Column(SmallInteger, comment="大人数；直接填金额时为空")
    children = Column(SmallInteger, comment="小孩数；直接填金额时为空")
    adult_price = Column(DECIMAL(10, 2), comment="录入时大人单价快照(元/人/月)；直接填金额时为空")
    child_price = Column(DECIMAL(10, 2), comment="录入时小孩单价快照(元/人/月)；直接填金额时为空")
    amount = Column(DECIMAL(10, 2), nullable=False, comment="水费金额")
    remark = Column(String(200))
    operator_id = Column(BigInteger)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    room = relationship("Room")
    lease = relationship("Lease")


class PaymentRecord(Base):
    __tablename__ = "payment_record"
    __table_args__ = (
        Index("idx_payment_paid_at", "paid_at"),
        CheckConstraint(
            "(refund_of_payment_id IS NULL AND refund_effect IS NULL) OR "
            "(refund_of_payment_id IS NOT NULL AND refund_effect IS NOT NULL AND "
            "refund_effect IN ('restore_due', 'discount') AND direction = 'out' AND amount < 0)",
            name="ck_payment_refund_shape",
        ),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    bill_id = Column(BigInteger, ForeignKey("bill.id"), nullable=False, index=True)
    amount = Column(DECIMAL(10, 2), nullable=False)
    pay_method = Column(
        Enum("cash", "wechat", "alipay", "bank", "deposit", name="pay_method"),
        nullable=False,
        # deposit = 押金抵扣：退租结算用实收押金冲抵欠缴时记的流水，只由结算生成，
        # 手工收款的 schema 不放行这个值
        comment="现金/微信/支付宝/银行转账/押金抵扣",
    )
    direction = Column(
        Enum("in", "out", name="pay_direction"),
        nullable=False,
        default="in",
        server_default="in",
        comment="in收款 out退款(押金退还)",
    )
    paid_at = Column(DateTime, nullable=False)
    operator_id = Column(BigInteger)
    voucher_no = Column(String(32), comment="收据编号")
    idempotency_key = Column(String(64), unique=True, comment="幂等键")
    refund_of_payment_id = Column(BigInteger, ForeignKey("payment_record.id", name="fk_payment_refund_source"), index=True)
    refund_effect = Column(String(20))
    income_allocation = Column(JSON, comment="不可变的逐笔到账分摊")
    settlement_reserved = Column(DECIMAL(10, 2), comment="结算已占用的本笔款项；NULL 表示尚未核实")
    flow_kind = Column(String(24), index=True)
    # 合同不硬删。这里保留可查询的来源合同编号，不用外键在账单锁之后隐式锁合同。
    settlement_lease_id = Column(BigInteger, index=True)
    carry_source_bill_id = Column(BigInteger, ForeignKey("bill.id", name="fk_payment_carry_source"), index=True)
    remark = Column(String(255), comment="收款/退款备注")
    created_at = Column(DateTime, server_default=func.now())

    bill = relationship("Bill", back_populates="payments", foreign_keys=[bill_id])


class IncomeAdjustment(Base):
    __tablename__ = "income_adjustment"

    id = Column(PK, primary_key=True, autoincrement=True)
    bill_id = Column(BigInteger, ForeignKey("bill.id"), nullable=False, index=True)
    recognized_on = Column(Date, nullable=False, index=True)
    rent = Column(DECIMAL(14, 2), nullable=False)
    utility = Column(DECIMAL(14, 2), nullable=False)
    other = Column(DECIMAL(14, 2), nullable=False)


class RepairOrder(Base):
    """报修工单：登记 → 处理中 → 已完成，维修费用计入成本报表。"""

    __tablename__ = "repair_order"
    __table_args__ = (
        Index("idx_repair_status_created", "status", "created_at"),
        Index("idx_repair_category", "category"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    order_no = Column(String(32), unique=True, nullable=False, comment="工单编号")
    room_id = Column(BigInteger, ForeignKey("room.id"), nullable=False, index=True)
    lease_id = Column(BigInteger, ForeignKey("lease.id"), comment="报修时在租合同(可空)")
    category = Column(
        Enum("water_electric", "door_window", "appliance", "furniture", "other", name="repair_category"),
        nullable=False,
        default="other",
        server_default="other",
        comment="水电/门窗/家电/家具/其他",
    )
    title = Column(String(100), nullable=False, comment="问题摘要")
    description = Column(String(1000), comment="问题描述")
    images = Column(JSON, comment="报修图片")
    reporter = Column(String(50), comment="报修人(租客姓名/电话)")
    status = Column(
        Enum("pending", "processing", "done", "cancelled", name="repair_status"),
        nullable=False,
        default="pending",
        server_default="pending",
        comment="待受理/处理中/已完成/已取消",
    )
    handler_id = Column(BigInteger, comment="处理人(系统用户)")
    handler_name = Column(String(50), comment="处理人姓名/维修师傅")
    cost = Column(DECIMAL(10, 2), nullable=False, default=0, server_default="0.00", comment="维修费用")
    cost_bearer = Column(
        Enum("landlord", "tenant", name="repair_bearer"),
        nullable=False,
        default="landlord",
        server_default="landlord",
        comment="费用承担方：房东(计入成本)/租客(生成账单)",
    )
    bill_id = Column(BigInteger, index=True, comment="向租客收费时生成的账单")
    result = Column(String(500), comment="处理结果")
    created_by = Column(BigInteger)
    created_at = Column(DateTime, server_default=func.now())
    finished_at = Column(DateTime, comment="完成时间")

    room = relationship("Room")


class OperationLog(Base):
    __tablename__ = "operation_log"
    __table_args__ = (
        Index("idx_log_user_time", "user_id", "created_at"),
        # 系统设置页按模块筛日志；没有它就是全表扫
        Index("idx_log_module_time", "module", "created_at"),
        Index("idx_log_created_at", "created_at"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False)
    module = Column(String(50), nullable=False, comment="模块")
    action = Column(String(50), nullable=False, comment="动作")
    detail = Column(JSON, comment="操作详情")
    ip = Column(String(45))
    created_at = Column(DateTime, server_default=func.now())


class SysConfig(Base):
    """业务参数：房东在系统设置页里改的东西。系统内部状态不放这里，见 SysState。"""

    __tablename__ = "sys_config"

    key = Column(String(50), primary_key=True)
    value = Column(Text)
    remark = Column(String(200))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class SysState(Base):
    """系统内部状态（合同状态机的推进日期等），不对外暴露也不允许人工编辑。

    以前它和业务参数挤在 sys_config 里，于是系统设置接口必须维护一条白名单挡住自己的
    内部键，读取时还要再过滤一次。分开之后那两处补丁都不需要了。
    """

    __tablename__ = "sys_state"

    key = Column(String(50), primary_key=True)
    value = Column(String(100))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class SysSequence(Base):
    """单据编号序列：按「前缀+日期」原子递增，替代并发不安全的 COUNT(*)+1。"""

    __tablename__ = "sys_sequence"

    key = Column(String(40), primary_key=True, comment="前缀+日期，如 ZD20260907")
    last_no = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class Receipt(Base):
    """收据/账单分享码:免登录只读收据页的防伪短码。"""

    __tablename__ = "receipt"
    __table_args__ = (
        Index("idx_receipt_bill_payment", "bill_id", "payment_id"),
        Index("idx_receipt_payment", "payment_id"),
        UniqueConstraint("bill_id", "receipt_target_key", name="uk_receipt_current_target"),
    )

    id = Column(PK, primary_key=True, autoincrement=True)
    code = Column(String(24), unique=True, index=True, nullable=False, comment="防伪短码(随机,不可枚举)")
    bill_id = Column(BigInteger, ForeignKey("bill.id"), nullable=False)
    payment_id = Column(BigInteger, comment="为空表示整张账单的收据")
    snapshot = Column(JSON, nullable=True)
    revoked_at = Column(DateTime, comment="撤销时间；为空表示当前有效")
    revoked_by = Column(BigInteger, comment="撤销操作人")
    revoke_reason = Column(String(255), comment="撤销原因")
    replacement_id = Column(BigInteger, ForeignKey("receipt.id", name="fk_receipt_replacement"), comment="重签后替代收据")
    # 当前收据按 (账单, 目标流水) 唯一；撤销后变为 NULL，MySQL 唯一索引允许历史行共存。
    receipt_target_key = Column(
        BigInteger,
        Computed("CASE WHEN revoked_at IS NULL THEN COALESCE(payment_id, 0) ELSE NULL END", persisted=True),
        nullable=True,
    )
    created_at = Column(DateTime, server_default=func.now())
