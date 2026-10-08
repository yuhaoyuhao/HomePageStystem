"""入库上限：金额与读数的合法范围，一处定义。

这些数字的真正来源是**列的类型**，不是业务偏好：

- 金额列 `DECIMAL(10,2)`  → 最大 99999999.99
- 面积列 `DECIMAL(6,2)`   → 最大 9999.99
- 抄表读数 `DECIMAL(12,2)` → 最大 9999999999.99

超限时 MySQL 抛 DataError，而 DataError **不是 IntegrityError**，导入的行级回退接不住，
整批 500。以前这件事由三种机制各管一半：schemas.py 手写一遍字面量、import_service.py 再
手写一遍、models.py 的列类型是唯一真相却没人读。字面量与列类型脱节过一次——读数上限写成了
999999999999.99（DECIMAL(14,2) 的量级），校验放行、入库炸 500。

新增 DECIMAL 列或改列宽时，只改 models.py 并让这里的常量跟着对齐；schemas 与导入
路径都从这里取，不要再写字面量。
"""
from datetime import date
from decimal import Decimal

# DECIMAL(10,2)：Bill.amount_due / amount_received、Lease.rent_price / deposit、
# Room.rent_price、RepairOrder.cost、PaymentRecord.amount 等一切金额
MONEY_MAX = Decimal("99999999.99")

# DECIMAL(12,2)：MeterReading.reading / previous_reading / usage_amount
READING_MAX = Decimal("9999999999.99")

# DECIMAL(6,2)：Room.area。全库唯一的 (6,2) 列
AREA_MAX = Decimal("9999.99")

# 入住人数（水费按人计，ADR-0010）：大人至少 1 人，小孩可以没有。签约 / 续约 / 改人数 / 退租水费 /
# 水费录入的校验都读这里，前端经 GET /config 的 `_limits` 取，不各写一份 1-20
ADULTS_MIN, ADULTS_MAX = 1, 20
CHILDREN_MIN, CHILDREN_MAX = 0, 20

# ---- 上传文件与批量入参（B-10 / B-13）----
# 附件 / 图片字段只能存上传接口（POST /uploads）生成的路径：以前接受任意字符串，接口直调就能把
# 外部链接存成合同页上的「租赁合同扫描件」。system.py 的上传与受控下载按同一个形状校验
UPLOAD_SUB_PATTERN = r"^\d{6}$"
UPLOAD_NAME_PATTERN = r"^[0-9a-f]{32}\.(jpg|jpeg|png|pdf)$"
UPLOAD_URL_PATTERN = r"^/api/v1/uploads/\d{6}/[0-9a-f]{32}\.(jpg|jpeg|png|pdf)$"
FILES_MAX = 20
# 抄表 / 水费批量一次提交的条数上限：一页抄表单是全部在租房间，留足余量；没有上限时一个请求能塞几十万条
BATCH_MAX = 2000

# ---- 日期与账期的业务合理范围（修复轮 U-12 / U-13 / U-24）----
# 这不是列宽（DATE 列能存 1000-01-01 ~ 9999-12-31），而是「再往外一定是手滑」的业务边界：
# 起租日 0001-01-01 曾让押金索引算 `起租日 − 1 天` 溢出，合同列表 / 工作台 / 自检永久 500；
# 结束日 9999-12-31 续约算 `结束日 + 1 天` 溢出 500；账期 0000-01 过了格式校验后 date(0,1,1) 500。
# 把入口收紧在这个范围内，库里所有日期 ±1 天、±1 个月的运算都不会越界。
# schemas（合同 / 续约 / 抄表 / 账期）与 Excel 导入都取这里，不要另写字面量。
DATE_MIN = date(2000, 1, 1)
DATE_MAX = date(2099, 12, 31)
# 账期（"YYYY-MM"）与 DATE_MIN / DATE_MAX 同一范围：年份只允许 20xx
PERIOD_MIN = DATE_MIN.strftime("%Y-%m")
PERIOD_MAX = DATE_MAX.strftime("%Y-%m")
PERIOD_PATTERN = r"^20\d{2}-(0[1-9]|1[0-2])$"
DATE_RANGE_TEXT = f"{DATE_MIN.isoformat()} ~ {DATE_MAX.isoformat()}"


def date_in_range(value: date | None) -> bool:
    """日期是否落在业务合理范围内；None 视为未填，由调用方决定是否必填。"""
    return value is None or DATE_MIN <= value <= DATE_MAX
