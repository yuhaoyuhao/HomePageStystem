"""备注文本工具。

流程记录（退租折算、合同取消、续约接续……）会反复追加进 Lease/Bill 的备注，
直接拼接会超过列宽，落库时 DataError → 500。所有追加都走这里。
"""

REMARK_MAX = 500  # Lease.remark / Bill.remark 都是 String(500)


def append_remark(remark: str | None, note: str, limit: int = REMARK_MAX) -> str:
    """在备注末尾追加一条流程记录，总长不超过列宽。

    超长时截掉原备注的前部而不是丢掉新记录：流程记录（如「合同取消（未生效）」）
    有程序在识别，必须完整保留。
    """
    old = remark or ""
    if not old:
        return note[:limit]
    room = limit - len(note) - 1
    if len(old) > room:
        old = old[len(old) - room:] if room > 0 else ""
    return (old + "；" + note).lstrip("；")[-limit:]


# ---------------------------------------------------------------- 关键字搜索
# LIKE 的转义符。不用反斜杠：MySQL 字符串字面量里反斜杠本身也是转义符，
# 「ESCAPE '\'」在不同 sql_mode 下写法不同，换成一个普通字符最省心。
LIKE_ESCAPE = "!"


def like_contains(keyword: str) -> str:
    """把用户输入的关键字变成「包含」匹配的 LIKE 模式，`%` `_` 按字面量匹配（U-27）。

    以前直接拼 `f"%{keyword}%"`：搜「%」命中全部、「SC-0_」把 _ 当单字符通配。
    用法：`column.like(like_contains(kw), escape=LIKE_ESCAPE)`。账单、合同、房间、租客、
    报修列表的 keyword 过滤都走这里。
    """
    text = (keyword or "").strip()
    for ch in (LIKE_ESCAPE, "%", "_"):
        text = text.replace(ch, LIKE_ESCAPE + ch)
    return f"%{text}%"

