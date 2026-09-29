"""Excel 导出的文本安全：用户自由文本写进单元格前的公式注入转义。

院落名、房间号、租客姓名、备注都是用户输入（导入功能还会让外部 Excel 的内容直接进库）。
openpyxl 把以「=」开头的字符串当成公式写进 xlsx（实测写出的是 `<f>` 节点），
文件被打开时 Excel 会执行它——`=cmd|'/C calc'!A1` 这类 DDE 载荷就是这么打进去的。

按 OWASP 的 Excel 注入建议：以 = + - @ 制表符 回车 开头的文本加单引号前缀。
单引号是 Excel 自己的文本转义约定，正常中文内容不受影响。
"""

# 会被 Excel/Sheets 解析成公式或特殊指令的开头字符（OWASP Excel Injection 全集）
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_excel_text(value) -> str:
    """把任意值转成安全的单元格文本：None → 空串，危险开头加单引号前缀。"""
    text = "" if value is None else str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text
