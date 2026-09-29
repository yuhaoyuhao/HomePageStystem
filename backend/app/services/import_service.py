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

from fastapi import HTTPException
from openpyxl import load_workbook

from ..core.config import settings
from ..domain.enums import LIVE_LEASE_STATUSES
from ..models.models import Courtyard, Lease, Room, Tenant
from ..utils.timez import today
from ..utils.crypto import digest

# 每个 sheet 的列定义：表头 -> 取值键。顺序即模板里的列顺序。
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
               ("付款周期", "cycle", False), ("缴租日(1-28)", "pay_day", False), ("签约日期", "sign_date", False)],
}
SHEET_NAME = {"rooms": "房源", "tenants": "租客", "leases": "合同"}

CYCLE_LABELS = {"月付": "monthly", "季付": "quarterly", "半年付": "semiyearly", "年付": "yearly"}
ID_CARD_RE = re.compile(r"^(\d{15}|\d{17}[\dXx])$")

# ---- 导入护栏：上传面是管理员专用，坏文件也不该把进程内存或 CPU 打满 ----
# xlsx 是 zip：压缩包本身小不代表解压后小——2MB 的包能解出上 GB 的 XML（zip 炸弹），
# 等 openpyxl 解析时才爆内存就晚了，所以体积要连解压后的一起看；
# 结构规模（sheet 数 / 列数 / 行数）也各设上限，挡掉「一亿个空单元格」这类慢解析攻击。
MAX_UNCOMPRESSED_MB = 64
MAX_ZIP_ENTRIES = 200
MAX_SHEETS = 10
MAX_COLUMNS = 30


class ImportFileError(HTTPException):
    """文件本身的问题（打不开/sheet 缺失/超行数），与单行数据错误分开。"""

    def __init__(self, message: str):
        super().__init__(status_code=400, detail=message)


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
    # 模板最宽的 sheet 只有 11 列，MAX_COLUMNS 是留了余量后的硬上限
    max_col = ws.max_column or 0
    if 0 < max_col < len(columns):
        raise ImportFileError(f"「{name}」表列数不足，请使用系统下载的模板填写")
    if max_col > MAX_COLUMNS:
        raise ImportFileError(f"「{name}」表列数异常（{max_col} 列，最多 {MAX_COLUMNS} 列），请使用系统下载的模板填写")

    # 表头必须与模板一致：按列位置取值，列序被打乱会产生错位数据且无任何告警
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if header_row is not None:
        expected = [h for h, _, _ in columns]
        actual = [str(h).strip() if h is not None else "" for h in header_row[: len(expected)]]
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
    if gt_zero and value <= 0:
        errors.append({"field": field, "message": "必须大于 0"})
        return None
    if value < 0:
        errors.append({"field": field, "message": "不能为负数"})
        return None
    if value > Decimal("99999999.99"):
        errors.append({"field": field, "message": "超出金额上限（99999999.99）"})
        return None
    return value


def parse_date_cell(values, key, field: str, errors: list, required: bool = False):
    raw = values.get(key)
    if raw is None or str(raw).strip() == "":
        if required:
            errors.append({"field": field, "message": "必填"})
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    errors.append({"field": field, "message": f"「{text}」不是有效日期，格式应为 2026-01-31"})
    return None


def validate_rooms(db, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """返回 (可入库行, 失败行)。院内房间号唯一：对库与文件内同时查重。"""
    valid, failed, seen = [], [], set()
    for item in rows:
        values, row_no, errors = item["values"], item["row"], []
        courtyard_name = txt(values, "courtyard")
        room_no = txt_checked(values, "room_no", "房间号", errors, 30)
        remark_text = txt_checked(values, "remark", "备注", errors, 500)
        rent = dec(values, "rent", "月租(元/月)", errors, required=True, gt_zero=True)
        area = dec(values, "area", "面积(m²)", errors)
        water = dec(values, "water", "水价(元/吨)", errors)
        electric = dec(values, "electric", "电价(元/度)", errors)

        courtyard = None
        if not courtyard_name:
            errors.append({"field": "院落名称", "message": "必填"})
        else:
            courtyard = db.query(Courtyard).filter(Courtyard.name == courtyard_name).first()
            if courtyard is None:
                errors.append({"field": "院落名称", "message": f"院落「{courtyard_name}」不存在，请先在系统创建"})

        if not room_no:
            errors.append({"field": "房间号", "message": "必填"})
        elif courtyard is not None:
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


def validate_tenants(db, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    valid, failed, seen = [], [], set()
    for item in rows:
        values, row_no, errors = item["values"], item["row"], []
        name = txt_checked(values, "name", "姓名", errors, 50)
        phone = txt(values, "phone")
        id_card = txt(values, "id_card")
        emergency_text = txt_checked(values, "emergency", "紧急联系人", errors, 100)
        occupation_text = txt_checked(values, "occupation", "职业", errors, 50)
        source_text = txt_checked(values, "source", "来源", errors, 50)
        remark_text = txt_checked(values, "remark", "备注", errors, 500)

        if not name:
            errors.append({"field": "姓名", "message": "必填"})
        if phone and not re.match(r"^1\d{10}$", phone.replace("-", "").replace(" ", "")):
            errors.append({"field": "电话", "message": f"「{phone}」不是有效的手机号"})
            phone = ""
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
        if errors:
            failed.append({"row": row_no, "name": name or "", "errors": errors})
            continue
        gender_txt = txt(values, "gender")
        valid.append({
            "row": row_no, "name": name, "phone": phone,
            "id_card": id_card or None,
            "gender": 2 if gender_txt == "女" else 1,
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
        courtyard_name = txt(values, "courtyard")
        room_no = txt_checked(values, "room_no", "房间号", errors, 30)
        tenant_name = txt_checked(values, "tenant_name", "租客姓名", errors, 50)
        tenant_phone = txt(values, "tenant_phone")
        start = parse_date_cell(values, "start", "开始日期", errors, required=True)
        end = parse_date_cell(values, "end", "结束日期", errors, required=True)
        rent = dec(values, "rent", "月租(元/月)", errors, required=True, gt_zero=True)
        deposit = dec(values, "deposit", "押金(元)", errors)
        cycle_txt = txt(values, "cycle") or "月付"
        pay_day_txt = txt(values, "pay_day")

        if start and end and end <= start:
            errors.append({"field": "结束日期", "message": "必须晚于开始日期"})
        cycle = CYCLE_LABELS.get(cycle_txt)
        if cycle_txt and cycle is None:
            errors.append({"field": "付款周期", "message": f"「{cycle_txt}」应为 月付/季付/半年付/年付"})
        pay_day = 1
        if pay_day_txt:
            try:
                pay_day = int(float(pay_day_txt))
                if not 1 <= pay_day <= 28:
                    raise ValueError
            except (ValueError, TypeError):
                errors.append({"field": "缴租日(1-28)", "message": f"「{pay_day_txt}」应为 1-28 的整数"})

        if tenant_name and not tenant_phone:
            errors.append({"field": "租客电话", "message": "必填（与姓名一起用于匹配租客）"})

        room = tenant = None
        if courtyard_name and room_no:
            room = (
                db.query(Room).join(Courtyard := __import__("app.models.models", fromlist=["Courtyard"]).Courtyard, Room.courtyard_id == Courtyard.id)
                .filter(Courtyard.name == courtyard_name, Room.room_no == room_no)
                .first()
            )
            if room is None:
                errors.append({"field": "房间号", "message": f"房源「{courtyard_name} · {room_no}」不存在，请先导入房源"})
            elif room.status not in ("vacant", "booked"):
                errors.append({"field": "房间号", "message": f"房间当前状态不可出租（{room.status}）"})
        if tenant_name and tenant_phone:
            tenant = (
                db.query(Tenant)
                .filter(Tenant.name == tenant_name, Tenant.phone == tenant_phone)
                .first()
            )
            if tenant is None:
                errors.append({"field": "租客姓名", "message": f"租客「{tenant_name} / {tenant_phone}」不存在，请先导入租客"})
            elif tenant.is_blacklist:
                errors.append({"field": "租客姓名", "message": "该租客在黑名单中，请先解除黑名单或改用页面签约（可强制）"})
        elif not tenant_name:
            errors.append({"field": "租客姓名", "message": "必填"})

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
            room_overlap = (
                db.query(Lease)
                .filter(Lease.room_id == room.id, Lease.status.in_(LIVE_LEASE_STATUSES),
                        Lease.start_date <= end, Lease.end_date >= start)
                .first()
            )
            if room_overlap:
                errors.append({"field": "房间号", "message": f"该房间在所选时间段已有合同（{room_overlap.lease_no}）"})
            tenant_overlap = (
                db.query(Lease)
                .filter(Lease.tenant_id == tenant.id, Lease.status.in_(LIVE_LEASE_STATUSES),
                        Lease.start_date <= end, Lease.end_date >= start)
                .first()
            )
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
            "cycle": cycle or "monthly", "pay_day": pay_day,
            "sign_date": sign_date or today_,
        })
    return valid, failed
