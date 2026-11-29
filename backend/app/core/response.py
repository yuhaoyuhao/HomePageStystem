"""统一响应结构、分页组装和文件下载响应。"""
from io import BytesIO
from urllib.parse import quote

from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Query

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def ok(data=None):
    return {"code": 0, "message": "ok", "data": data}


def paginate(query: Query, page: int, page_size: int) -> dict:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def xlsx_response(workbook, filename: str, headers: dict[str, str] | None = None) -> StreamingResponse:
    """把已组装的工作簿编码成统一的 XLSX 下载响应。

    工作簿内容仍由调用方负责，这里只拥有 BytesIO、媒体类型和文件名编码。
    ``headers`` 用于账单导出这类需要额外分页信息的下载，不改变默认传输契约。
    """

    buf = BytesIO()
    workbook.save(buf)
    buf.seek(0)
    response_headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        **(headers or {}),
    }
    return StreamingResponse(buf, media_type=XLSX_MEDIA_TYPE, headers=response_headers)
