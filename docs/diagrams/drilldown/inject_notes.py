#!/usr/bin/env python3
"""在指定图底部追加一段「大白话讲解」说明区。

只用 SeeCode 自己的 CSS 变量（--sc-ink / --sc-muted / --sc-accent / --sc-rule），
所以说明区会跟着图的明暗切换一起变，不需要另写配色。

幂等：重复注入会替换旧块，不会叠加。
用法：python3 inject_notes.py
"""
import pathlib
import re

HERE = pathlib.Path(__file__).parent
MARK = "<!-- sc-notes -->"

CSS = """
<style>
.sc-notes{margin-top:26px;padding-top:22px;border-top:1px solid var(--sc-rule);
  font-family:var(--sc-font-sans);color:var(--sc-ink);max-width:820px;line-height:1.75}
.sc-notes h2{font-family:var(--sc-font-serif);font-size:20px;font-weight:600;
  margin:0 0 6px;color:var(--sc-ink-strong);letter-spacing:.01em}
.sc-notes .sc-notes-lede{margin:0 0 18px;color:var(--sc-muted);font-size:14px}
.sc-notes-item{margin:0 0 16px;padding:14px 16px;border-left:2px solid var(--sc-accent);
  background:var(--sc-accent-tint);border-radius:0 6px 6px 0}
.sc-notes-item h3{margin:0 0 6px;font-size:15px;font-weight:600;color:var(--sc-ink-strong)}
.sc-notes-item p{margin:0 0 6px;font-size:14px}
.sc-notes-item p:last-child{margin:0}
.sc-notes-q{color:var(--sc-muted)}
.sc-notes-a b{color:var(--sc-ink-strong);font-weight:600}
.sc-notes-table{width:100%;border-collapse:collapse;margin:4px 0 0;font-size:13.5px}
.sc-notes-table th,.sc-notes-table td{text-align:left;padding:8px 10px;
  border-bottom:1px solid var(--sc-rule);vertical-align:top}
.sc-notes-table th{color:var(--sc-muted);font-weight:600;font-size:12px;
  letter-spacing:.06em;text-transform:uppercase}
.sc-notes-table td:first-child{font-family:var(--sc-font-mono);font-size:12.5px;
  color:var(--sc-ink-strong);white-space:nowrap}
.sc-notes code{font-family:var(--sc-font-mono);font-size:12.5px;
  background:var(--sc-accent-tint);padding:1px 5px;border-radius:3px;color:var(--sc-ink)}
.sc-notes-foot{margin-top:20px;font-size:13px;color:var(--sc-muted)}
.sc-notes b{color:var(--sc-ink-strong);font-weight:600}
</style>
"""

# ---- ORM 图的大白话讲解 -------------------------------------------------

ORM_NOTES = """
<h2>这张表关系图在说什么</h2>
<p class="sc-notes-lede">
  十四张表看着多，其实只有一条主干，其余都是挂在主干上的旁枝。
  从左到右读一遍就通了：<b>院落 → 房间 → 合同 → 账单 → 收款流水</b>，
  意思是「这套房是谁在住，这个月该交多少钱，实际收到了多少」。
</p>

<div class="sc-notes-item">
  <h3>为什么账单里有两个外键：<code>lease_id</code> 和 <code>room_id</code>？</h3>
  <p class="sc-notes-q">看起来是重复存了一份房间信息。</p>
  <p class="sc-notes-a">
    <b>因为它们回答的是两个不同的问题。</b>
    <code>lease_id</code> 回答「这笔钱该找谁收」——租客换了人，钱还是原来那个人欠。
    <code>room_id</code> 回答「这笔钱发生在哪个房间」——房东查账通常是先看房号，不是先看租客。
  </p>
  <p class="sc-notes-a">
    <b>好处：</b>按房间查账单不用连表join，房东翻「这个月哪几套房没交钱」快得多。
    代价是数据多存一份，所以它只能是个冗余字段：真正的事实来源仍然是合同，
    任何时候都能顺着 <code>lease → room</code> 核对回来。
  </p>
</div>

<div class="sc-notes-item">
  <h3>为什么水电读数要记「属于哪份合同」？</h3>
  <p class="sc-notes-q">水电表装在房间里，为什么不直接挂在房间名下？</p>
  <p class="sc-notes-a">
    <b>因为一个月的用电，得分给住过这间房的两个人。</b>
    假设张三住到月中搬走，李四月中搬进来：这个月的水电费该按用量在两人之间分摊，
    而不是整月都算到某一个人头上。
  </p>
  <p class="sc-notes-a">
    <b>好处：</b>读数带上 <code>lease_id</code>（允许为空，指还没入住的时段），
    就等于给这间房的时间轴切成了若干「段」，每段属于一份合同。
    谁抄的表、谁的钱，交账时按段算，天然不会算错。
    这也是为什么读数的 <code>lease_id</code> 允许为空——那段读数对应的房子是空的。
  </p>
</div>

<div class="sc-notes-item">
  <h3>为什么收款流水不直接改账单上的金额？</h3>
  <p class="sc-notes-q">明明账单上就有「已收」这一栏。</p>
  <p class="sc-notes-a">
    <b>因为收钱这件事会发生很多次，而且可能出错。</b>
    收了又退、退了又补、押金抵扣、微信转错重发——这些都得留下痕迹。
    如果只改一个数字，过两个月谁也说不清「这个月到底实收了多少」。
  </p>
  <p class="sc-notes-a">
    <b>好处：</b>每次收退都写一条流水（<code>payment_record</code>），
    账单上的「已收」是这些流水<em>算出来</em>的，不是手填的。
    系统自检里有一项就是核对「账面已收 = 流水之和」，对不上会报警。
    另外每条流水带一个幂等键（<code>idempotency_key</code>，数据库里唯一）：
    同一个请求重复发两次只会记一次，避免网络重试导致重复收款。
    每条流水还记方向（收 <code>in</code> / 退 <code>out</code>）和收款方式，
    所以押金抵扣也能记成一条 <code>pay_method=deposit</code> 的流水，账目统一。
  </p>
</div>

<div class="sc-notes-item">
  <h3>为什么水费要单独一张表存「几个人」？</h3>
  <p class="sc-notes-q">和电费放一起不行吗？</p>
  <p class="sc-notes-a">
    <b>因为电是按度数、水是按人数。</b>电表能读数，水表不按人头收，
    而是「大人的价 × 大人数 + 小孩的价 × 小孩数」——小孩收便宜，这是水费的规矩。
  </p>
  <p class="sc-notes-a">
    <b>好处：</b>两种录法都留着。填了人数（<code>adults</code> 不为空）就按人算，
    同时把当时的单价快照存下来（<code>adult_price</code> / <code>child_price</code>）；
    没填人数就直接填一个金额。
  </p>
  <p class="sc-notes-a">
    <b>为什么单价要存快照：</b>房东中途调水价，之前月份的水费不能跟着变。
    存下当时的价格，几个月后回头查账，算出来的还是当初那个数。
    另外同一份合同同一个账期只允许一条水费记录（唯一约束），防止重复录入。
  </p>
</div>

<div class="sc-notes-item">
  <h3>为什么删东西这么费劲？</h3>
  <p class="sc-notes-q">删个房间还要检查一堆关联？</p>
  <p class="sc-notes-a">
    <b>因为账不能因为手滑消失。</b>这套系统的核心价值是「钱记得清楚」，
    如果删一个房间就把它的合同、账单、收款流水一起抹掉，那房东对账时就出现了无法解释的空洞。
  </p>
  <p class="sc-notes-a">
    <b>好处：</b>发现关联数据就直接拒绝删除（ADR-0006），而不是偷偷级联删掉。
    代码里的提示写得很直白：房间有租约记录时，
    <b>「建议改为停用而非删除」</b>——把房态标成停用，历史账目完整保留，
    而删掉会让房东对账时出现无法解释的空洞。宁可麻烦一点，也不能让账对不上。
  </p>
</div>

<h3 style="font-size:15px;margin:26px 0 8px;color:var(--sc-ink-strong)">一句话速查</h3>
<table class="sc-notes-table">
  <tr><th>表</th><th>一句话</th></tr>
  <tr><td>courtyard → room</td><td>房子从哪来：院落装着房间</td></tr>
  <tr><td>room → lease</td><td>谁在住：一份合同占一间房</td></tr>
  <tr><td>lease → bill</td><td>该交多少：合同产生账单</td></tr>
  <tr><td>bill → payment_record</td><td>实收多少：一张账单对应多条收退流水</td></tr>
  <tr><td>meter_reading → lease</td><td>水电怎么分：读数按「段」归属合同</td></tr>
  <tr><td>water_charge → lease</td><td>水费怎么算：按人数存，单价留快照</td></tr>
</table>

<p class="sc-notes-foot">
  想看某一处的代码依据，展开图下方 <b>Sources</b>；每条都标了文件与行号。
</p>
"""


def inject(html_name: str, notes: str) -> bool:
    path = HERE / html_name
    if not path.exists():
        print(f"  跳过（不存在）: {html_name}")
        return False
    if not notes:
        print(f"  跳过（无内容）: {html_name}")
        return False
    html = path.read_text(encoding="utf-8")

    # 必须挂在 <main> 之后、</main> 之前，否则说明区会被 .sc-full 等规则藏起来
    if MARK in html:
        # 连 CSS 一起替换，避免内容变了样式没跟着变
        html = re.sub(
            re.escape(MARK) + r".*?</section>",
            MARK + "\n" + CSS + '<section class="sc-notes">\n' + notes + "</section>",
            html,
            flags=re.S,
        )
        path.write_text(html, encoding="utf-8")
        print(f"  已更新: {html_name}")
        return True

    if "</main>" not in html:
        print(f"  警告（无 </main>）: {html_name}")
        return False

    block = (
        f"{MARK}\n"
        + CSS
        + '<section class="sc-notes">\n'
        + notes
        + "</section>\n"
    )
    html = html.replace("</main>", block + "</main>", 1)
    path.write_text(html, encoding="utf-8")
    print(f"  已注入: {html_name}")
    return True


def main() -> None:
    # ORM 的讲解保留在本文件（最早写的、已实测过配色），
    # 其余 11 张放在 notes_content.py 里分开维护。
    from notes_content import NOTES

    all_notes = dict(NOTES)
    all_notes["05-orm-relations.html"] = ORM_NOTES

    print(f"注入大白话讲解（共 {len(all_notes)} 张图）：")
    done = sum(1 for name, notes in all_notes.items() if inject(name, notes))
    print(f"完成 {done} 张")


if __name__ == "__main__":
    main()