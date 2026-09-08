"""统一响应结构：{code, message, data}，以及列表接口的分页组装。"""
from sqlalchemy.orm import Query


def ok(data=None):
    return {"code": 0, "message": "ok", "data": data}


def paginate(query: Query, page: int, page_size: int) -> dict:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size}
