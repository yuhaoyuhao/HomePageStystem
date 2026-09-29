"""Excel 导出的公式注入防护（纯单测，不碰数据库）。

背景：openpyxl 把以「=」开头的字符串写成真公式（`<f>` 节点），文件被打开时 Excel 执行它。
院落名/房间号/租客姓名/备注都是自由文本，导入功能上线后还会让外部 Excel 的内容直接进库。
"""
import io

from openpyxl import Workbook, load_workbook

from app.utils.excel import safe_excel_text


def test_safe_excel_text_escapes_formula_prefixes():
    assert safe_excel_text("=1+1") == "'=1+1"
    assert safe_excel_text("=cmd|'/C calc'!A1") == "'=cmd|'/C calc'!A1"
    assert safe_excel_text("@SUM(A1)") == "'@SUM(A1)"
    assert safe_excel_text("-2+3") == "'-2+3"
    assert safe_excel_text("+8613800000000") == "'+8613800000000"
    assert safe_excel_text("\t=cmd") == "'\t=cmd"


def test_safe_excel_text_keeps_normal_text():
    assert safe_excel_text("幸福小院") == "幸福小院"
    assert safe_excel_text("101") == "101"
    assert safe_excel_text("上月补收 -50") == "上月补收 -50"
    assert safe_excel_text(None) == ""
    assert safe_excel_text("") == ""
    assert safe_excel_text(1234.5) == "1234.5"


def test_escaped_text_is_not_written_as_formula():
    """回归锁：未转义的 `=1+1` 会被写成 `<f>` 公式，转义后必须是普通字符串。"""
    # 先证明风险真实存在：原样写入确实是公式
    raw = Workbook()
    raw.active.append(["=1+1"])
    buf = io.BytesIO()
    raw.save(buf)
    buf.seek(0)
    assert load_workbook(buf).active["A1"].data_type == "f", "openpyxl 行为变了，这条护栏的前提要重估"

    wb = Workbook()
    ws = wb.active
    ws.append([safe_excel_text("=1+1"), safe_excel_text("=cmd|'/C calc'!A1"), safe_excel_text("正常文本")])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    assert all(c.data_type != "f" for c in load_workbook(buf).active[1])
