"""统一响应结构：{code, message, data}。"""


def ok(data=None):
    return {"code": 0, "message": "ok", "data": data}
