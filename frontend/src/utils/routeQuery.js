// 路由 query 参数的读取：别的页面带着 room_id / lease_id / courtyard_id 等跳过来时用。
// query 值可能是字符串、数组（同名参数重复）或缺省，三个列表页以前各写一份。

const first = (value) => (Array.isArray(value) ? value[0] : value)

/** 正整数 id；缺省、空串、非数字、0 或负数都返回 null。 */
export const queryId = (value) => {
  const raw = first(value)
  if (raw === undefined || raw === null || raw === '') return null
  const parsed = Number(raw)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
}

/** 文本参数；缺省返回空串。 */
export const queryText = (value) => String(first(value) ?? '')

/** 稳定序列化整组 query，用于识别页面自己刚写回地址栏的状态。 */
export const querySnapshot = (query) => JSON.stringify(
  Object.entries(query || {})
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => [key, Array.isArray(value) ? [...value] : value]),
)
