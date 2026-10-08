"""Excel 批量导入：解析、校验、入库（房源 / 租客 / 在履合同）。

设计要点：
- 两段式：前端先以 dry_run=true 上传得到逐行校验报告，确认后 dry_run=false 真正入库
- 部分导入：有效行入库、失败行跳过并在报告里给出行号与原因——换系统迁移时
  修一行补传一行，比全量回滚友好
- 依赖顺序：合同依赖房间与租客，三个 sheet 在同一个模板文件里，按 房源 → 租客 → 合同 顺序导入
- 幂等保护：重复导入同一文件时，唯一性冲突（房间号/证件号/时段重叠）会作为行级错误报出，不会产生脏数据
"""
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook
from sqlalchemy import func

from ..core.config import settings
from ..core.errors import IMPORT_FILE_INVALID, AppError
from ..domain import enums, limits, occupancy, periods
from ..domain.charges import positive_q2
from ..models.models import Courtyard, Room, Tenant
from ..utils.timez import today
from ..utils.crypto import digest
from .lease_creation import find_overlaps

# 每个 sheet 的列定义：(表头, 取值键, 是否必填)。顺序即模板里的列顺序。
# 必填标记是**活的**：`missing_required()` 按它统一报「必填」，模板下载按它标注 *,
# 三处手工 `if not x: errors.append(必填)` 由此消失。以前这个第三元素被三处 `_` 丢掉，
# 必填规则只能手写——审计 P1#6 列了这件事，修法是手写一条一次性规则而不是消费它。
SHEET_COLUMNS = {
    "rooms": [("院落名称", "courtyard", True), ("房间号", "room_no", True), ("月租(元/月)", "rent", True),
              ("面积(m²)", "area", False), ("水价(元/吨)", "water", False), ("电价(元/度)", "electric", False),
              ("设施(用、分隔)", "facilities", False), ("备注", "remark", False)],
    "tenants": [("姓名", "name", True), ("电话", "phone", False), ("身份证号", "id_card", False),
                ("性别(男/女)", "gender", False), ("紧急联系人", "emergency", False),
                ("职业", "occupation", False), ("来源", "source", False), ("备注", "remark", False)],
    "leases": [("院落名称", "courtyard", True), ("房间号", "room_no", True), ("租客姓名", "tenant_name", True),
               ("租客电话", "tenant_phone", True), ("开始日期", "start", True), ("结束日期", "end", True),
               ("月租(元/月)", "rent", True), ("押金(元)", "deposit", False),
               ("付款周期", "cycle", False), ("缴租日(1-28)", "pay_day", False), ("签约日期", "sign_date", False),
               # 追加在末尾：导入按列位置取值，插在中间会让旧列整体错位
               ("电费押金(元)", "electric_deposit", False)],
}
SHEET_NAME = {"rooms": "房源", "tenants": "租客", "leases": "合同"}

# 「月付」中文 → 周期代码。PAY_CYCLE 的反向表，由它取逆而不是手写第四份
# （这个映射此前在 enums / schemas 正则 / models 枚举 / 这里各有一份）。
# D1：只有月付。「付款周期」列为兼容旧模板保留（导入按列位置取值，删列会让后面的列错位），
# 只认「月付」或留空；填季付 / 半年付 / 年付报行级错误。
CYCLE_LABELS: dict[str, str] = {
    label: code for code, label in enums.PAY_CYCLE.items() if code in periods.SIGNABLE_CYCLES
}
ID_CARD_RE = re.compile(r"^(\d{15}|\d{17}[\dXx])$")

# ---- 导入护栏：上传面是管理员专用，坏文件也不该把进程内存或 CPU 打满 ----
# xlsx 是 zip：压缩包本身小不代表解压后小——2MB 的包能解出上 GB 的 XML（zip 炸弹），
# 等 openpyxl 解析时才爆内存就晚了，所以体积要连解压后的一起看；
# 结构规模（sheet 数 / 列数 / 行数）也各设上限，挡掉「一亿个空单元格」这类慢解析攻击。
MAX_UNCOMPRESSED_MB = 64
MAX_ZIP_ENTRIES = 200
MAX_SHEETS = 10
MAX_COLUMNS = 30


class ImportFileError(AppError):
    """文件本身的问题（打不开/sheet 缺失/超行数），与单行数据错误分开；带错误码 import_file_invalid（B-12）。"""

    def __init__(self, message: str):
        super().__init__(400, message, IMPORT_FILE_INVALID)


def _guard_file(file) -> None:
    """护栏一：文件体积。nginx 的 client_max_body_size 是 20MB，这里收窄到导入真正需要的量级。"""
    max_bytes = settings.IMPORT_MAX_MB * 1024 * 1024
    try:
        file.seek(0, 2)  # 移到末尾取体积
        size = file.tell()
        file.seek(0)
    except (AttributeError, OSError, ValueError):
        raise ImportFileError("读取上传文件失败，请重新选择文件")
    if size == 0:
        raise ImportFileError("文件为空，请使用模板原格式填写（.xlsx）")
    if size > max_bytes:
        raise ImportFileError(f"文件不能超过 {settings.IMPORT_MAX_MB}MB，请删除示例行与空白区域后重试")


def _guard_zip(file) -> None:
    """护栏二：解压后体积与条目数。只读 zip 中央目录（不真正解压内容），成本可忽略。"""
    try:
        with zipfile.ZipFile(file) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        raise ImportFileError("无法解析该文件，请使用模板原格式填写（.xlsx）")
    file.seek(0)
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ImportFileError(f"文件结构异常（条目超过 {MAX_ZIP_ENTRIES} 个），请使用系统下载的模板填写")
    total = sum(i.file_size for i in infos)
    if total > MAX_UNCOMPRESSED_MB * 1024 * 1024:
        raise ImportFileError(f"文件解压后超过 {MAX_UNCOMPRESSED_MB}MB，请删除示例行与空白区域后重试")


def read_rows(file, kind: str, max_rows: int = 500) -> list[dict]:
    """读 sheet 并拆成 [{row: excel行号, values: {键: 原始值}}]，整行全空的自动跳过。

    进门先过三道护栏：文件体积 → 解压后体积 → 结构规模（sheet / 列 / 行 / 单行单元格数）。
    """
    _guard_file(file)
    _guard_zip(file)
    try:
        wb = load_workbook(file, data_only=True, read_only=True)
    except Exception:
        raise ImportFileError("无法解析该文件，请使用模板原格式填写（.xlsx）")
    name = SHEET_NAME[kind]
    if name not in wb.sheetnames:
        raise ImportFileError(f"缺少「{name}」工作表，请使用系统下载的模板填写")
    if len(wb.sheetnames) > MAX_SHEETS:
        raise ImportFileError(f"文件工作表过多（最多 {MAX_SHEETS} 个），请只保留模板里的三个表")
    ws = wb[name]
    columns = SHEET_COLUMNS[kind]
    # 列太少说明没用模板；列太多（或声明缺失时实际行超宽）是异常文件——
    # 模板最宽的 sheet 只有 12 列，MAX_COLUMNS 是留了余量后的硬上限
    max_col = ws.max_column or 0
    if 0 < max_col < len(columns):
        raise ImportFileError(f"「{name}」表列数不足，请使用系统下载的模板填写")
    if max_col > MAX_COLUMNS:
        raise ImportFileError(f"「{name}」表列数异常（{max_col} 列，最多 {MAX_COLUMNS} 列），请使用系统下载的模板填写")

    # 表头必须与模板一致：按列位置取值，列序被打乱会产生错位数据且无任何告警。
    # 必填列的表头带 " *" 后缀（模板里标出来的），用户照着打回来也接受。
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if header_row is not None:
        expected = [h for h, _, _ in columns]
        actual = [
            str(h).strip().removesuffix("*").strip() if h is not None else ""
            for h in header_row[: len(expected)]
        ]
        if actual != expected:
            raise ImportFileError(f"「{name}」表头与模板不一致（实际：{'、'.join(actual or ['空'])}），请使用系统下载的模板填写")

    rows = []
    non_empty = 0
    for idx, raw in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        # 实际行宽与声明的 dimension 可能不一致，按真实单元格数再挡一次
        if len(raw) > MAX_COLUMNS:
            raise ImportFileError(f"「{name}」第 {idx} 行列数异常（{len(raw)} 列，最多 {MAX_COLUMNS} 列），请使用系统下载的模板填写")
        values = {key: raw[pos] for pos, (_, key, _) in enumerate(columns) if pos < len(raw)}
        if all(v is None or str(v).strip() == "" for v in values.values()):
            continue  # 整行空白直接跳过，不占行数配额
        non_empty += 1
        if non_empty > max_rows:
            raise ImportFileError(f"单表最多导入 {max_rows} 行，请分批处理")
        rows.append({"row": idx, "values": values})
    wb.close()
    return rows


def txt(values, key) -> str:
    v = values.get(key)
    return str(v).strip() if v is not None and str(v).strip() != "" else ""


def missing_required(values, kind: str, errors: list, skip=()) -> set[str]:
    """按 SHEET_COLUMNS 的必填标记统一报「必填」，返回缺填的键集合。

    `skip` 里的键由调用方给更具体的提示（例如租客电话要说明「用于匹配租客」）。
    有了它，各 validator 里那几条手写的 `if not x: errors.append(必填)` 就不必存在了——
    必填规则只写在 SHEET_COLUMNS 一处。
    """
    missing = set()
    for header, key, required in SHEET_COLUMNS[kind]:
        if required and key not in skip and not txt(values, key):
            errors.append({"field": header, "message": "必填"})
            missing.add(key)
    return missing


def txt_checked(values, key, field: str, errors: list, max_len: int) -> str:
    """读取 + 长度校验：超长是行级错误，不做静默截断（截断是无告知的数据丢失）。"""
    out = txt(values, key)
    if len(out) > max_len:
        errors.append({"field": field, "message": f"超过最大长度 {max_len} 字"})
        return out
    return out


def dec(values, key, field: str, errors: list, required: bool = False, gt_zero: bool = False):
    raw = values.get(key)
    if raw is None or str(raw).strip() == "":
        if required:
            errors.append({"field": field, "message": "必填"})
        return None
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        errors.append({"field": field, "message": f"「{raw}」不是有效数字"})
        return None
    if not value.is_finite():
        # Decimal("NaN") / Decimal("inf") 能构造成功，但 NaN 一比较就抛 InvalidOperation，
        # 整批 500（dry_run 预览也炸）。非有限值一律按无效数字报行级错误
        errors.append({"field": field, "message": f"「{raw}」不是有效数字"})
        return None
    if value > limits.MONEY_MAX:
        # 上限来自 domain/limits，源头是列的 DECIMAL(10,2)。超限是 DataError 而非
        # IntegrityError，行级回退接不住，1 行坏数据会毁掉整批。先于 > 0 判断：
        # 1e999 这类超大指数按分量化会抛 InvalidOperation
        errors.append({"field": field, "message": f"超出金额上限（{limits.MONEY_MAX}）"})
        return None
    if gt_zero:
        # 先舍入到分再判 > 0（BUG-NEW-02，口径在 charges.positive_q2）：0.004 过了「> 0」
        # 落库成 0.00，导入出一份月租 0 元、永远不出账的合同
        amount = positive_q2(value)
        if amount is None:
            errors.append({"field": field, "message": "必须大于 0（按分舍入后）"})
        return amount
    if value < 0:
        errors.append({"field": field, "message": "不能为负数"})
        return None
    return value


def parse_date_cell(values, key, field: str, errors: list, required: bool = False):
    raw = values.get(key)
    if raw is None or str(raw).strip() == "":
        if required:
            errors.append({"field": field, "message": "必填"})
        return None
    if isinstance(raw, datetime):
        return _in_range(raw.date(), field, errors)
    if isinstance(raw, date):
        return _in_range(raw, field, errors)
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return _in_range(datetime.strptime(text, fmt).date(), field, errors)
        except ValueError:
            continue
    errors.append({"field": field, "message": f"「{text}」不是有效日期，格式应为 2026-01-31"})
    return None


def _in_range(value: date, field: str, errors: list):
    """日期须在业务合理范围（limits.DATE_MIN ~ DATE_MAX）：超范围是行级错误（U-12）。"""
    if not limits.date_in_range(value):
        errors.append({"field": field, "message": f"「{value}」超出合理范围（{limits.DATE_RANGE_TEXT}）"})
        return None
    return value


def courtyard_by_name(db, name: str, errors: list):
    """按名称找院落。院落名称不唯一（库里没有唯一约束，页面可以建同名院落）：
    同名的有多个时报行级错误、返回 None，不静默挂到先建的那个（`.first()` 曾把合同 /
    房源导进错误的院落）。找不到返回 None、不报错，文案由调用方按场景给。
    """
    matches = db.query(Courtyard).filter(Courtyard.name == name).order_by(Courtyard.id).limit(2).all()
    if len(matches) > 1:
        errors.append({
            "field": "院落名称",
            "message": f"院落名称「{name}」重复（系统里有多个同名院落），无法确定是哪一个，请先改名",
        })
        return None
    return matches[0] if matches else None


def errors_mention(errors: list, field: str) -> bool:
    return any(e["field"] == field for e in errors)


def validate_rooms(db, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """返回 (可入库行, 失败行)。院内房间号唯一：对库与文件内同时查重。"""
    valid, failed, seen = [], [], set()
    for item in rows:
        values, row_no, errors = item["values"], item["row"], []
        missing = missing_required(values, "rooms", errors)
        courtyard_name = txt(values, "courtyard")
        room_no = txt_checked(values, "room_no", "房间号", errors, 30)
        remark_text = txt_checked(values, "remark", "备注", errors, 500)
        rent = dec(values, "rent", "月租(元/月)", errors, required=True, gt_zero=True)
        area = dec(values, "area", "面积(m²)", errors)
        if area is not None and area > limits.AREA_MAX:
            # area 是全库唯一的 DECIMAL(6,2) 列，dec() 的通用金额上限（DECIMAL(10,2)）
            # 会放行到 99999999.99，入库直接 DataError。上限取自 domain/limits。
            errors.append({"field": "面积(m²)", "message": f"超出面积上限（{limits.AREA_MAX}）"})
            area = None
        water = dec(values, "water", "水价(元/吨)", errors)
        electric = dec(values, "electric", "电价(元/度)", errors)

        courtyard = None
        if "courtyard" in missing:
            pass  # 必填已由 missing_required 报过
        else:
            courtyard = courtyard_by_name(db, courtyard_name, errors)
            if courtyard is None and not errors_mention(errors, "院落名称"):
                errors.append({"field": "院落名称", "message": f"院落「{courtyard_name}」不存在，请先在系统创建"})

        if "room_no" not in missing and courtyard is not None:
            dup_db = db.query(Room).filter(Room.courtyard_id == courtyard.id, Room.room_no == room_no).first()
            if dup_db:
                errors.append({"field": "房间号", "message": "该院内已存在相同房间号"})
            if (courtyard.id, room_no) in seen:
                errors.append({"field": "房间号", "message": "文件内重复出现"})
            else:
                seen.add((courtyard.id, room_no))

        if errors:
            failed.append({"row": row_no, "name": room_no or courtyard_name or "", "errors": errors})
            continue
        facilities = [f.strip() for f in re.split(r"[、,，/]", txt(values, "facilities")) if f.strip()]
        valid.append({
            "row": row_no, "courtyard_id": courtyard.id, "room_no": room_no, "rent": rent,
            "area": area, "water": water, "electric": electric,
            "facilities": facilities, "remark": remark_text or None,
        })
    return valid, failed


def normalize_phone(phone: str) -> str:
    """电话的比对口径：去掉空格与连字符。导入入库与合同匹配都用它，避免 138-0000-0000 与
    13800000000 被当成两个人。"""
    return (phone or "").replace("-", "").replace(" ", "")


def _phone_column_normalized():
    return func.replace(func.replace(Tenant.phone, "-", ""), " ", "")


def tenants_by_name_phone(db, name: str, phone: str):
    """按「姓名 + 规范化电话」查租客档案（可能多份：历史上无证件号的重复导入）。"""
    return (
        db.query(Tenant)
        .filter(Tenant.name == name, _phone_column_normalized() == normalize_phone(phone))
        .order_by(Tenant.id)
        .all()
    )


def validate_tenants(db, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    valid, failed, seen = [], [], set()
    seen_name_phone = set()
    for item in rows:
        values, row_no, errors = item["values"], item["row"], []
        missing_required(values, "tenants", errors)
        name = txt_checked(values, "name", "姓名", errors, 50)
        phone = txt(values, "phone")
        id_card = txt(values, "id_card")
        emergency_text = txt_checked(values, "emergency", "紧急联系人", errors, 100)
        occupation_text = txt_checked(values, "occupation", "职业", errors, 50)
        source_text = txt_checked(values, "source", "来源", errors, 50)
        remark_text = txt_checked(values, "remark", "备注", errors, 500)

        if phone and not re.match(r"^1\d{10}$", normalize_phone(phone)):
            errors.append({"field": "电话", "message": f"「{phone}」不是有效的手机号"})
            phone = ""
        else:
            phone = normalize_phone(phone)
        if id_card:
            if not ID_CARD_RE.match(id_card):
                errors.append({"field": "身份证号", "message": "格式不正确（15 或 18 位）"})
            else:
                card_hash = digest(id_card)
                dup_db = db.query(Tenant).filter(Tenant.id_card_hash == card_hash).first()
                if dup_db:
                    errors.append({"field": "身份证号", "message": f"已存在租客档案「{dup_db.name}」"})
                elif card_hash in seen:
                    errors.append({"field": "身份证号", "message": "文件内重复出现"})
                else:
                    seen.add(card_hash)
        elif name and not errors:
            # 无证件号时没有唯一键可依：按「姓名 + 规范化电话」对库与文件内查重，
            # 与有证件号时的行为对齐（已存在即报行级错误，不重复建档）。
            # 重复导入同一文件曾因此生出两份档案，合同导入随后只能静默挑一份
            key = (name, phone)
            if tenants_by_name_phone(db, name, phone):
                errors.append({"field": "姓名", "message": f"已存在同名同电话的租客档案「{name} / {phone or '无电话'}」"})
            elif key in seen_name_phone:
                errors.append({"field": "姓名", "message": "文件内重复出现（姓名与电话相同）"})
            else:
                seen_name_phone.add(key)
        if errors:
            failed.append({"row": row_no, "name": name or "", "errors": errors})
            continue
        gender_txt = txt(values, "gender")
        valid.append({
            "row": row_no, "name": name, "phone": phone,
            "id_card": id_card or None,
            # 留空 = 未填，不再默认记成男（C-26）；性别标签只在 domain/enums
            "gender": {label: code for code, label in enums.GENDER.items()}.get(gender_txt, enums.GENDER_UNKNOWN),
            "emergency": emergency_text or None,
            "occupation": occupation_text or None,
            "source": source_text or None,
            "remark": remark_text or None,
        })
    return valid, failed


def validate_leases(db, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    valid, failed, seen = [], [], set()
    accepted: list[tuple[int, int, date, date]] = []
    today_ = today()
    for item in rows:
        values, row_no, errors = item["values"], item["row"], []
        # 租客电话的必填提示更具体（要说明它用于匹配租客），所以跳过通用报法
        missing = missing_required(values, "leases", errors, skip=("tenant_phone",))
        courtyard_name = txt(values, "courtyard")
        room_no = txt_checked(values, "room_no", "房间号", errors, 30)
        tenant_name = txt_checked(values, "tenant_name", "租客姓名", errors, 50)
        tenant_phone = txt(values, "tenant_phone")
        start = parse_date_cell(values, "start", "开始日期", errors, required="start" in missing)
        end = parse_date_cell(values, "end", "结束日期", errors, required="end" in missing)
        rent = dec(values, "rent", "月租(元/月)", errors, required="rent" in missing, gt_zero=True)
        deposit = dec(values, "deposit", "押金(元)", errors)
        # 留空 = 未设定（NULL），之后走「补开电费押金」；填 0 = 明确不收
        electric_deposit = dec(values, "electric_deposit", "电费押金(元)", errors)
        cycle_txt = txt(values, "cycle") or "月付"
        pay_day_txt = txt(values, "pay_day")

        if start and end and end <= start:
            errors.append({"field": "结束日期", "message": "必须晚于开始日期"})
        cycle = CYCLE_LABELS.get(cycle_txt)
        if cycle_txt and cycle is None:
            errors.append({"field": "付款周期", "message": f"「{cycle_txt}」不支持：仅支持月付（可留空）"})
        pay_day = 1
        if pay_day_txt:
            try:
                pay_day = int(float(pay_day_txt))
                if not 1 <= pay_day <= 28:
                    raise ValueError
            except (ValueError, TypeError, OverflowError):
                # int(float("inf")) 抛的是 OverflowError，漏接会让整批 500
                errors.append({"field": "缴租日(1-28)", "message": f"「{pay_day_txt}」应为 1-28 的整数"})

        if tenant_name and not tenant_phone:
            errors.append({"field": "租客电话", "message": "必填（与姓名一起用于匹配租客）"})

        room = tenant = None
        if courtyard_name and room_no and "courtyard" not in missing and "room_no" not in missing:
            courtyard = courtyard_by_name(db, courtyard_name, errors)
            if courtyard is not None:
                room = db.query(Room).filter(Room.courtyard_id == courtyard.id, Room.room_no == room_no).first()
            if room is None:
                if not errors_mention(errors, "院落名称"):  # 院落重名已报过，不再叠一条「不存在」
                    errors.append({"field": "房间号", "message": f"房源「{courtyard_name} · {room_no}」不存在，请先导入房源"})
            elif not occupancy.is_rentable(room.status):
                errors.append({"field": "房间号", "message": f"房间当前状态不可出租（{room.status}）"})
        if tenant_name and tenant_phone:
            matches = tenants_by_name_phone(db, tenant_name, tenant_phone)
            if len(matches) > 1:
                # 多份同名同电话档案时静默挑第一份，合同可能挂到错误的档案上
                errors.append({
                    "field": "租客姓名",
                    "message": f"「{tenant_name} / {tenant_phone}」匹配到 {len(matches)} 份租客档案，请先合并重复档案或改用页面签约",
                })
            tenant = matches[0] if len(matches) == 1 else None
            if not matches:
                errors.append({"field": "租客姓名", "message": f"租客「{tenant_name} / {tenant_phone}」不存在，请先导入租客"})
            elif tenant is not None and tenant.is_blacklist:
                errors.append({"field": "租客姓名", "message": "该租客在黑名单中，请先解除黑名单或改用页面签约（可强制）"})

        if room is not None and tenant is not None and start and end and end > start:
            key = (room.id, tenant.id, start.isoformat())
            if key in seen:
                errors.append({"field": "房间号", "message": "文件内重复出现"})
            else:
                seen.add(key)
            # 文件内行间重叠：校验阶段所有行都还没入库，只查 DB 看不见彼此——
            # 两行引用同一房间/同一租客且时段重叠时必须在这里拦下
            for taken_room, taken_tenant, taken_start, taken_end in accepted:
                if taken_room == room.id and taken_start <= end and taken_end >= start:
                    errors.append({"field": "房间号", "message": "与文件内另一行的时间段重叠"})
                    break
                if taken_tenant == tenant.id and taken_start <= end and taken_end >= start:
                    errors.append({"field": "租客姓名", "message": "与文件内另一行的时间段重叠"})
                    break
            # 重叠口径归签约所有者（lease_creation.find_overlaps），这里只翻译成行级错误
            room_overlap, tenant_overlap = find_overlaps(db, room.id, tenant.id, start, end)
            if room_overlap:
                errors.append({"field": "房间号", "message": f"该房间在所选时间段已有合同（{room_overlap.lease_no}）"})
            if tenant_overlap:
                errors.append({"field": "租客姓名", "message": f"该租客已有生效中的合同（{tenant_overlap.lease_no}）"})

        sign_date = None
        if not errors and txt(values, "sign_date"):
            sign_date = parse_date_cell(values, "sign_date", "签约日期", errors)
        if errors:
            failed.append({"row": row_no, "name": f"{room_no or ''} {tenant_name or ''}".strip(), "errors": errors})
            continue
        # 通过全部校验的行登记进 accepted，供后续行做文件内重叠判定
        accepted.append((room.id, tenant.id, start, end))
        valid.append({
            "row": row_no, "room_id": room.id, "tenant_id": tenant.id,
            "start": start, "end": end, "rent": rent, "deposit": deposit or Decimal("0"),
            "electric_deposit": electric_deposit,
            "cycle": cycle or "monthly", "pay_day": pay_day,
            "sign_date": sign_date or today_,
        })
    return valid, failed
