/** 禁用站点存储时，公开页面仍可用默认会话和外观启动。 */
export const readStorage = (key) => {
  try { return window.localStorage.getItem(key) } catch { return null }
}
