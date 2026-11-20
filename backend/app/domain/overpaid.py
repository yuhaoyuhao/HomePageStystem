"""多缴在押金退还单上的记法：从 `Bill.detail` 读出金额。纯函数，不查库。

「多缴」这个概念的所有者仍是 `services/deposit_settlement`（它 re-export 这两个函数，
调用方照旧写 `deposit_settlement.overpaid`）。函数体放在 domain 是因为收入口径
（`services/income`）也要读它，而 `income` 不能依赖 `deposit_settlement`：
押金结算走 `payment_service` 记流水，`payment_service` 又要 `income` 的分桶，会成环。
"""
from decimal import Decimal

from .charges import q2


def overpaid(detail) -> Decimal:
    """退款单里属于「多缴退还」的金额。

    退租结算把它记进 `detail.overpaid`（见 `charges.META_KEYS`）。押金台账与自检都必须
    把它与押金拆开：只比押金会把正常结算报成押金透支，在手押金也会被扣成负数。
    """
    d = detail if isinstance(detail, dict) else {}
    return q2(d.get("overpaid") or 0)


def settled_overpaid(detail) -> Decimal:
    """退租结算时随这张退还单退回的多缴——到账月口径在退租账期冲回的就是它。

    退租后追加扣款（D4）动到多缴时 `overpaid` 会变小，结算时的值另记在 `overpaid_settled`
    （第一次改动前写入）。决定 C（G3）：动到的多缴在**改单当天**计「其他」收入（`ovp-deduct`
    流水），退租账期的冲回不变，已过去月份的报表不被事后改写。没有 `overpaid_settled` 的单
    （没被 D4 动过多缴，或功能上线前按旧口径改过的）就取 `overpaid`。
    """
    d = detail if isinstance(detail, dict) else {}
    if d.get("overpaid_settled") is not None:
        return q2(d.get("overpaid_settled") or 0)
    return overpaid(detail)
