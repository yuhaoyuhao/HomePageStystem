// 页面级「有未保存修改」登记：浏览器刷新 / 关标签页走 beforeunload，版本更新的「立即刷新」
// 不经过页面，需要在这里问一声当前页面有没有没存的东西（C-09）
const checkers = new Set()

/** 登记一个判断函数，返回注销函数。页面卸载时注销。 */
export const registerUnsaved = (hasUnsaved) => {
  checkers.add(hasUnsaved)
  return () => checkers.delete(hasUnsaved)
}

export const hasUnsavedChanges = () => [...checkers].some((check) => {
  try { return !!check() } catch { return false }
})
