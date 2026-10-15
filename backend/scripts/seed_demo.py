"""演示数据脚本：生成接近真实的院落/房间/租客/合同/抄表/账单/收款数据。

用法（在 backend 目录）：
    ../.venv/bin/python scripts/seed_demo.py

数据库为空时生效；已有院落数据则跳过。
"""
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import SessionLocal
from app.core.init_db import init_db
from app.core.security import hash_password
from app.models.models import (
    Bill,
    Courtyard,
    Lease,
    MeterReading,
    PaymentRecord,
    RepairOrder,
    Room,
    SysUser,
    Tenant,
)
from app.services.bill_service import create_deposit_bill, generate_bills, q2
from app.services.meter_chain import attribution_date, covering_lease
from app.services.utility_billing import unit_price
from app.services.lease_lifecycle import sync_lease_status
from app.utils.crypto import digest, encrypt_text
from app.utils.timez import today as today_fn

FACILITIES_POOL = ["独立卫浴", "空调", "洗衣机", "床", "衣柜", "暖气", "宽带", "电磁炉"]


def prev_month(d: date, n: int = 1) -> date:
    total = d.year * 12 + d.month - 1 - n
    return date(total // 12, total % 12 + 1, 1)


def add_meter_reading(db, room, mtype, month_start: date, value: Decimal, operator_id: int):
    period = month_start.strftime("%Y-%m")
    reading_date = month_start + timedelta(days=random.randint(0, 3))
    lease = covering_lease(db, room.id, attribution_date(period, reading_date))
    prev = (
        db.query(MeterReading)
        .filter(
            MeterReading.room_id == room.id,
            MeterReading.meter_type == mtype,
            MeterReading.billing_month < period,
        )
        .order_by(MeterReading.billing_month.desc(), MeterReading.id.desc())
        .first()
    )
    prev_value = prev.reading if prev else None
    usage = (Decimal(value) - prev_value) if prev_value is not None else None
    price = unit_price(room, mtype)
    amount = q2(Decimal(usage) * price) if usage is not None else None
    db.add(
        MeterReading(
            room_id=room.id,
            lease_id=lease.id if lease else None,
            meter_type=mtype,
            reading=value,
            previous_reading=prev_value,
            usage_amount=usage,
            unit_price=price,
            amount=amount,
            reading_date=reading_date,
            billing_month=period,
            operator_id=operator_id,
        )
    )
    db.flush()
    return amount


def pay_bill(db, bill: Bill, amount: Decimal, method: str, paid_at: datetime, operator_id: int, seq: int):
    bill.amount_received = Decimal(bill.amount_received) + amount
    bill.status = "paid" if bill.amount_received >= bill.amount_due else "partial"
    if bill.status == "paid":
        bill.paid_at = paid_at
    db.add(
        PaymentRecord(
            bill_id=bill.id,
            amount=amount,
            pay_method=method,
            direction="in",
            paid_at=paid_at,
            operator_id=operator_id,
            voucher_no=f"SJ{paid_at.strftime('%Y%m%d')}{seq:03d}",
        )
    )


def main():
    random.seed(42)
    init_db()
    db = SessionLocal()
    try:
        if db.query(Courtyard).count() > 0:
            print("数据库已有院落数据，跳过演示数据生成（如需重置请先清空数据库）")
            return
        admin = db.query(SysUser).filter(SysUser.username == "admin").first()
        staff = SysUser(
            username="xiaowang",
            password_hash=hash_password("staff123"),
            real_name="房管员小王",
            phone="13900000002",
            role="staff",
            must_change_password=0,
        )
        db.add(staff)
        # 演示环境直接可用，不弹强制改密；生产首次登录仍会要求改掉初始口令
        if admin is not None:
            admin.must_change_password = 0
        db.commit()

        today = today_fn()
        rooms = []

        # ---------- 院落与房间 ----------
        cy1 = Courtyard(
            name="幸福小院",
            address="朝阳区幸福路12号",
            water_price=Decimal("5.00"),
            electric_price=Decimal("1.50"),
            remark="三进平房院，独立水表电表",
        )
        db.add(cy1)
        cy2 = Courtyard(
            name="望江小院",
            address="海淀区望江路88号",
            water_price=Decimal("4.50"),
            electric_price=Decimal("1.20"),
        )
        db.add(cy2)
        db.commit()

        plans = [
            (cy1, ["A101", "A102", "A103", "A104", "A105", "A106", "A107", "A108"], [950, 1100, 1150, 1200, 1350, 1500, 1600, 1800]),
            (cy2, ["B101", "B102", "B103", "B104", "B105", "B106"], [800, 850, 900, 950, 1000, 1100]),
        ]
        for courtyard, numbers, prices in plans:
            for i, room_no in enumerate(numbers):
                fac = random.sample(FACILITIES_POOL, k=random.randint(3, 5))
                room = Room(
                    courtyard_id=courtyard.id,
                    room_no=room_no,
                    area=Decimal(random.choice([15, 18, 20, 22, 25, 28])),
                    rent_price=Decimal(prices[i]),
                    facilities=fac,
                    status="vacant",
                )
                db.add(room)
                rooms.append(room)
        db.commit()

        # ---------- 租客 ----------
        tenant_defs = [
            ("张伟", "1", "13801234567", "公司职员", "58同城"),
            ("刘洋", "1", "13902345678", "外卖骑手", "贴条"),
            ("王芳", "2", "13703456789", "护士", "中介介绍"),
            ("李强", "1", "13604567890", "装修工", "老租客介绍"),
            ("赵敏", "2", "13505678901", "电商客服", "58同城"),
            ("陈刚", "1", "13406789012", "货车司机", "贴条"),
            ("孙丽", "2", "13307890123", "幼师", "中介介绍"),
            ("周杰", "1", "13208901234", "厨师", "老租客介绍"),
            ("吴涛", "1", "13109012345", "快递员", "贴条"),
        ]
        tenants = []
        used_cards = set()
        for name, gender, phone, job, source in tenant_defs:
            while True:
                card = f"1101{'01' if gender == '1' else '02'}19{random.randint(80, 99)}{random.randint(10, 28)}{random.randint(1000, 9999)}"
                if card not in used_cards:
                    used_cards.add(card)
                    break
            t = Tenant(
                name=name,
                gender=int(gender),
                phone=phone,
                id_card_no=encrypt_text(card),
                id_card_hash=digest(card),
                occupation=job,
                source=source,
                emergency_contact=f"{name}家属 13{random.randint(0, 9)}{random.randint(10000000, 99999999)}",
            )
            db.add(t)
            tenants.append(t)
        db.commit()

        # ---------- 合同 ----------
        def make_lease(room, tenant, months_ago, duration_days, status="active"):
            start = prev_month(today, months_ago) + timedelta(days=random.randint(0, 5))
            lease = Lease(
                lease_no=f"HT{start.strftime('%Y%m%d')}{room.id:03d}",
                room_id=room.id,
                tenant_id=tenant.id,
                start_date=start,
                end_date=start + timedelta(days=duration_days),
                rent_price=room.rent_price,
                deposit=room.rent_price,
                payment_cycle="monthly",
                payment_day=1,
                sign_date=start,
                status=status,
                remark="押一付一",
            )
            db.add(lease)
            db.flush()
            room.status = "rented" if status in ("active", "expiring") else "vacant"
            create_deposit_bill(db, lease)
            return lease

        # (几个月前起租, 租期天数)
        active_defs = [(3, 360), (4, 300), (2, 200), (6, 320), (8, 400)]
        live_leases = []
        for idx, (room, tenant) in enumerate(zip(rooms[:5], tenants[:5])):
            months_ago, duration = active_defs[idx]
            live_leases.append(make_lease(room, tenant, months_ago, duration))

        # 即将到期（A106）
        room6, tenant5 = rooms[5], tenants[5]
        lease6 = make_lease(room6, tenant5, 11, 365)
        live_leases.append(lease6)

        # 在租（B106，第9位租客）
        live_leases.append(make_lease(rooms[13], tenants[8], 5, 300))

        # 待生效（A107，下月1号起）
        room7, tenant6 = rooms[6], tenants[6]
        next_month_start = prev_month(today, -1)
        lease7 = Lease(
            lease_no=f"HT{next_month_start.strftime('%Y%m%d')}{room7.id:03d}",
            room_id=room7.id,
            tenant_id=tenant6.id,
            start_date=next_month_start,
            end_date=next_month_start + timedelta(days=365),
            rent_price=room7.rent_price,
            deposit=room7.rent_price,
            payment_cycle="monthly",
            payment_day=1,
            sign_date=today - timedelta(days=5),
            status="pending",
            remark="已收定金",
        )
        db.add(lease7)
        room7.status = "booked"

        # 历史退租（B104，两个月前退租）
        room8, tenant7 = rooms[10], tenants[7]
        hist_start = prev_month(today, 8)
        hist_end = prev_month(today, 2) + timedelta(days=20)
        db.add(
            Lease(
                lease_no=f"HT{hist_start.strftime('%Y%m%d')}{room8.id:03d}",
                room_id=room8.id,
                tenant_id=tenant7.id,
                start_date=hist_start,
                end_date=hist_start + timedelta(days=365),
                rent_price=room8.rent_price,
                deposit=room8.rent_price,
                payment_cycle="monthly",
                payment_day=1,
                sign_date=hist_start,
                checkout_date=hist_end,
                status="terminated",
                remark="工作调动退租",
            )
        )
        db.commit()

        # B105 维修中
        rooms[11].status = "repairing"
        rooms[11].remark = "屋顶防水重做中"
        db.commit()

        # ---------- 抄表（近3个月） ----------
        month_m2, month_m1, month_m0 = prev_month(today, 2), prev_month(today, 1), today.replace(day=1)
        water_state, electric_state = {}, {}
        for room in rooms:
            if room.status not in ("rented", "booked"):
                continue
            water_state[room.id] = Decimal(random.randint(180, 400))
            electric_state[room.id] = Decimal(random.randint(1500, 4200))
        for month in (month_m2, month_m1, month_m0):
            for room in rooms:
                if room.id not in water_state:
                    continue
                water_state[room.id] += Decimal(random.randint(3, 9))
                electric_state[room.id] += Decimal(random.randint(80, 220))
                add_meter_reading(db, room, "water", month, water_state[room.id], admin.id)
                add_meter_reading(db, room, "electric", month, electric_state[room.id], admin.id)
        db.commit()

        # ---------- 账单与收款（近5个月逐月出账、逐月收款） ----------
        sync_lease_status(db)
        months_to_bill = [prev_month(today, 4), prev_month(today, 3), prev_month(today, 2), prev_month(today, 1), today.replace(day=1)]
        seq = 1
        for i, month_start in enumerate(months_to_bill):
            period = month_start.strftime("%Y-%m")
            generate_bills(db, period)
            bills = (
                db.query(Bill)
                .filter(Bill.period == period, Bill.status != "voided", Bill.type != "deposit")
                .order_by(Bill.id)
                .all()
            )  # 押金单独在下面收，别混进按月收租的节奏里
            is_current = i == len(months_to_bill) - 1
            for j, bill in enumerate(bills):
                # 本月故意留两笔未收，演示待收/逾期场景
                if is_current and j >= len(bills) - 2:
                    continue
                pay_day = month_start + timedelta(days=random.randint(0, 7))
                if pay_day > today:
                    pay_day = today
                pay_bill(db, bill, Decimal(bill.amount_due), random.choice(["cash", "wechat", "alipay", "bank"]),
                         datetime.combine(pay_day, datetime.min.time()), admin.id, seq)
                seq += 1

        # 造一笔 31-60 天账龄的逾期
        current_period = months_to_bill[-1].strftime("%Y-%m")
        current_unpaid = [b for b in db.query(Bill).filter(Bill.period == current_period, Bill.status == "unpaid").all()]
        if current_unpaid:
            current_unpaid[0].due_date = today - timedelta(days=35)
        db.commit()

        # ---------- 押金：签约当天即收讫 ----------
        deposit_bills = db.query(Bill).filter(Bill.type == "deposit", Bill.status == "unpaid").all()
        for k, bill in enumerate(deposit_bills):
            pay_day = max(bill.due_date, prev_month(today, 12))
            if pay_day > today:
                continue
            pay_bill(
                db,
                bill,
                Decimal(bill.amount_due),
                random.choice(["cash", "wechat", "bank"]),
                datetime.combine(pay_day, datetime.min.time()),
                admin.id,
                900 + k,
            )
        db.commit()

        # ---------- 报修工单 ----------
        repair_defs = [
            (rooms[0], "water_electric", "厨房水龙头漏水", "pending", Decimal("0"), "landlord", None),
            (rooms[2], "appliance", "空调不制冷", "processing", Decimal("0"), "landlord", "维修师傅老李"),
            (rooms[3], "door_window", "卧室窗户玻璃破裂", "done", Decimal("180.00"), "tenant", "维修师傅老李"),
            (rooms[1], "furniture", "衣柜门脱轨", "done", Decimal("60.00"), "landlord", "房东自修"),
        ]
        for k, (room, category, title, status, cost, bearer, handler) in enumerate(repair_defs):
            lease = (
                db.query(Lease)
                .filter(Lease.room_id == room.id, Lease.status.in_(["pending", "active", "expiring", "expired"]))
                .order_by(Lease.id.desc())
                .first()
            )
            created = today - timedelta(days=20 - k * 4)
            order = RepairOrder(
                order_no=f"BX{created.strftime('%Y%m%d')}{k + 1:03d}",
                room_id=room.id,
                lease_id=lease.id if lease else None,
                category=category,
                title=title,
                description=f"{title}，租客电话报修",
                reporter=lease.tenant.name if lease and lease.tenant else "房东巡检",
                status=status,
                handler_name=handler,
                handler_id=admin.id if handler else None,
                cost=cost,
                cost_bearer=bearer,
                result="已更换配件，恢复正常" if status == "done" else None,
                created_by=admin.id,
                created_at=datetime.combine(created, datetime.min.time()),
                finished_at=datetime.combine(created + timedelta(days=2), datetime.min.time()) if status == "done" else None,
            )
            db.add(order)
        db.commit()

        print("演示数据生成完成：")
        print(f"  院落 2 个，房间 {len(rooms)} 间，租客 {len(tenants)} 人")
        print(f"  合同：在租/即将到期 {len(live_leases)} 份，待生效 1 份，历史退租 1 份")
        print("  抄表 3 个月，账单近 5 个月，本月故意留 2 笔待收 + 1 笔逾期")
        print(f"  押金账单 {len(deposit_bills)} 笔已收讫，报修工单 {len(repair_defs)} 条（含 1 条转租客收费）")
        print("  A106 为即将到期的月付合同（起租 11 个月前、租期 365 天），用于演示续约提醒")
        print("  登录账号：admin（密码 = 部署时生成的随机初始密码）、xiaowang/staff123（房管员）")
    finally:
        db.close()


if __name__ == "__main__":
    main()
