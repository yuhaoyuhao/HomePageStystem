"""院落平面布局：房间在院子里的真实位置。

布局是一个矩形二维数组，每一格是三种之一：
- 房间 id（int）：这一格属于这间房；一间房可以占多格（如整排的倒座房），但必须拼成一个矩形；
- ``"yard"``：天井，全院只有一块，也必须是矩形；
- ``None``：空地（过道、院门），前端画成空白。

前端把它原样拼成 CSS ``grid-template-areas``，所以「每个名字是一个实心矩形」是硬约束：
不满足时浏览器会整条 grid-template-areas 作废，平面图直接塌掉。

存房间 id 而不是房号：房号可以改，id 不会变。房间被删或换院落后，布局里留下的旧 id
在展示时当空地处理，下一次保存时按当前房间名单重新校验。
"""
from collections.abc import Iterable

YARD = "yard"
MAX_ROWS = 12
MAX_COLS = 12


class LayoutError(ValueError):
    """布局不合法。消息直接给用户看。"""


def validate(layout, room_ids: Iterable[int], names: dict[int, str] | None = None) -> list[list[int | str | None]] | None:
    """校验并规范化布局；``None`` 或空数组表示「没有布局」，返回 ``None``。

    ``names``（房间 id → 房号）只用来写报错：「A103 占的格子不连成矩形」比「同一间房」好找得多。
    """
    if layout is None or layout == []:
        return None
    if not isinstance(layout, list) or not all(isinstance(row, list) for row in layout):
        raise LayoutError("布局必须是二维数组")
    rows = len(layout)
    cols = len(layout[0])
    if not 1 <= rows <= MAX_ROWS or not 1 <= cols <= MAX_COLS:
        raise LayoutError(f"布局最多 {MAX_ROWS} 行 × {MAX_COLS} 列")
    if any(len(row) != cols for row in layout):
        raise LayoutError("布局每一行的格数必须相同")

    allowed = set(room_ids)
    cells: dict[int | str, list[tuple[int, int]]] = {}
    for r, row in enumerate(layout):
        for c, cell in enumerate(row):
            if cell is None:
                continue
            if cell == YARD:
                key = YARD
            elif isinstance(cell, int) and not isinstance(cell, bool):
                if cell not in allowed:
                    raise LayoutError(f"第 {r + 1} 行第 {c + 1} 格的房间不属于这个院落")
                key = cell
            else:
                raise LayoutError(f"第 {r + 1} 行第 {c + 1} 格只能是房间、天井或空地")
            cells.setdefault(key, []).append((r, c))

    for key, spots in cells.items():
        r0, r1 = min(r for r, _ in spots), max(r for r, _ in spots)
        c0, c1 = min(c for _, c in spots), max(c for _, c in spots)
        if (r1 - r0 + 1) * (c1 - c0 + 1) != len(spots):
            what = "天井" if key == YARD else ((names or {}).get(key) or "同一间房")
            where = f"第 {r0 + 1}–{r1 + 1} 行、第 {c0 + 1}–{c1 + 1} 列" if (r0, c0) != (r1, c1) else f"第 {r0 + 1} 行第 {c0 + 1} 格"
            raise LayoutError(f"{what}占的格子必须连成一个矩形（现在散在{where}之间），请把它涂成一整块")
    return [list(row) for row in layout]
