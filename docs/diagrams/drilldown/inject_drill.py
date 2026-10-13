#!/usr/bin/env python3
"""给 SeeCode 生成的图注入下钻跳转。

为什么需要它：SeeCode 的节点点击是写死的 setFocus（viewer.client.js:358），
spec 里也没有 url/href 字段，所以「点节点跳到子图」原生做不到。这里在渲染后
给指定节点接管点击，不改 SeeCode 的 JSON 契约，重跑 SC render 后重跑本脚本即可。

用法：python3 inject_drill.py
"""
import pathlib
import re

HERE = pathlib.Path(__file__).parent

# 每张图里，哪些节点可点、点了去哪
LINKS = {
    "01-architecture.html": {
        "views": "11-frontend-request.html",
        "req": "11-frontend-request.html",
        "api": "06-api-router.html",
        "svc": "10-services-map.html",
        "dom": "03-domain-rules.html",
        "lease": "07-lease-signing.html",
        "money": "04-deposit-utility.html",
        "inv": "08-invariant-checks.html",
        "orm": "05-orm-relations.html",
        "util": "12-db-and-utils.html",
        "db": "12-db-and-utils.html",
    },
    # 出账流程 → 展开它的规则来源与结算下游
    "02-bill-generation.html": {
        "calc": "03-domain-rules.html",
        "save": "05-orm-relations.html",
        "done": "10-services-map.html",
    },
    # 领域判断 → 每个 owner 的实现细节
    "03-domain-rules.html": {
        "charges": "05-orm-relations.html",
        "kind": "04-deposit-utility.html",
    },
    # 押金水电 → 收款退款链路
    "04-deposit-utility.html": {
        "dep": "09-payment-refund.html",
        "held": "09-payment-refund.html",
        "exit": "07-lease-signing.html",
        "water": "12-db-and-utils.html",
    },
    # ORM → 回到各业务链路
    "05-orm-relations.html": {
        "bill": "02-bill-generation.html",
        "pay": "09-payment-refund.html",
        "lease": "07-lease-signing.html",
        "room": "01-architecture.html",
    },
    # 服务层全景 → 各服务下钻
    "10-services-map.html": {
        "bill": "02-bill-generation.html",
        "pay": "09-payment-refund.html",
        "lease": "07-lease-signing.html",
        "lifecycle": "07-lease-signing.html",
        "inv": "08-invariant-checks.html",
    },
    # 收退款 → 出账来源 / 签约退租
    "09-payment-refund.html": {
        "in": "06-api-router.html",
        "write": "05-orm-relations.html",
    },
    # 签约 → 房态与押金
    "07-lease-signing.html": {
        "edep": "04-deposit-utility.html",
        "derive": "03-domain-rules.html",
        "terms": "03-domain-rules.html",
    },
}

MARK = "<!-- sc-drill -->"


def inject(html_name: str, links: dict[str, str]) -> bool:
    path = HERE / html_name
    if not path.exists():
        print(f"  跳过（不存在）: {html_name}")
        return False
    html = path.read_text(encoding="utf-8")
    if MARK in html:
        # 重新生成映射，替换旧块
        html = re.sub(
            re.escape(MARK) + r".*?</script>",
            build_block(html_name, links),
            html,
            flags=re.S,
        )
        path.write_text(html, encoding="utf-8")
        print(f"  已更新: {html_name} ({len(links)} 个下钻节点)")
        return True

    block = build_block(html_name, links)
    if "</body>" not in html:
        print(f"  警告（无 </body>）: {html_name}")
        return False
    html = html.replace("</body>", block + "\n</body>", 1)
    path.write_text(html, encoding="utf-8")
    print(f"  已注入: {html_name} ({len(links)} 个下钻节点)")
    return True


def build_block(html_name: str, links: dict[str, str]) -> str:
    import json

    # drill.js 本身是完整 IIFE，原样内联即可（它会读 window.__scDrill.links）
    js_body = (HERE / "drill.js").read_text(encoding="utf-8")
    return (
        f"{MARK}\n<script>\n"
        f"(function(){{window.__scDrill=window.__scDrill||{{links:{{}}}};}})();\n"
        f"Object.assign(window.__scDrill.links, {json.dumps(links, ensure_ascii=False)});\n"
        f"{js_body}\n"
        f"</script>"
    )


def main() -> None:
    print("注入下钻跳转：")
    n = 0
    for name, links in LINKS.items():
        if inject(name, links):
            n += 1
    print(f"共处理 {n} 张图，映射 {sum(len(v) for v in LINKS.values())} 条跳转")


if __name__ == "__main__":
    main()