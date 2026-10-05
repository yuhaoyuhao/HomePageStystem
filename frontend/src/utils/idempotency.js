/**
 * 幂等键的唯一生成入口。
 *
 * 规则（ADR-0007）：一次弹窗会话只生成一次，提交失败重试沿用同一个 key。
 * 后端 `payment_service.register_payment` 靠它去重，重复生成等于把一笔收款记成两笔。
 * 所以调用方在「打开弹窗 / 取到账单」时生成一次，而不是每次点提交都生成。
 *
 * 为什么不用 `crypto.randomUUID()` 裸调：它按规范只在 secure context 可用，
 * 而默认部署就是纯 HTTP（nginx listen 80、证书可选），那里它是 undefined。
 * 没有兜底时 PaymentDrawer 的收款抽屉会在「账单已取到」之后抛错、又被自己的
 * catch 吞成加载失败（点重试再抛，永久死循环），退款弹窗则根本打不开。
 */
export const newIdempotencyKey = (prefix = 'web') => {
  const unique = globalThis.crypto?.randomUUID?.()
    ?? `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `${prefix}-${unique}`
}
