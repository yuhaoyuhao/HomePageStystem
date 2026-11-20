// 下拉选项的拼法。院落下拉在五个页面各拼一份，这里收成一个。

/**
 * 院落下拉选项。筛选条用 `{ all: true }`，最前面多一项「全部院落」（值 null）；
 * 表单里选院落不传，只有真实院落。
 */
export const courtyardOptions = (courtyards, { all = false } = {}) => {
  const items = (courtyards || []).map((courtyard) => ({ label: courtyard.name, value: courtyard.id }))
  return all ? [{ label: '全部院落', value: null }, ...items] : items
}
