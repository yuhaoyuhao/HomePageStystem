/**
 * 命令面板的命中词高亮。
 *
 * 独立成模块而不是放在组件里，是为了能脱离 DOM 直接测。
 * 之前它藏在 CommandPalette.vue 内部，测试只能靠「命令集里恰好有 & 字符」
 * 来触发高亮分支 —— 而命令集全是中文，于是那条「实体不被截断」的回归测试
 * 永远不可能失败，等于没有防护（探针实验实测：把 bug 原样装回去测试照样全绿）。
 */

const ESCAPE_MAP = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}

/** HTML 转义。v-html 的内容 Vue 不再转义，这里是第一道也是唯一一道防线 */
export function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ESCAPE_MAP[c])
}

/**
 * 把 text 里命中 q 的片段包成 <mark>。
 *
 * ⚠️ 顺序必须是「先转义、再在转义结果上定位」。
 * 反过来做（先在原文算下标、再切已转义的串）会错位：
 * '&' 转义成 '&amp;' 后长度从 1 变 5，原文下标切进转义串会把实体拦腰截断，
 * 渲染出 `&a<mark>mp; J</mark>erry` 这种破损 HTML。
 *
 * @returns {string} 已转义、可直接交给 v-html 的 HTML 片段
 */
export function highlightText(text, q) {
  const safe = escapeHtml(text)
  if (!q) return safe
  const needle = escapeHtml(q)
  if (!needle) return safe
  const i = safe.toLowerCase().indexOf(needle.toLowerCase())
  if (i < 0) return safe
  return safe.slice(0, i) + '<mark>' + safe.slice(i, i + needle.length) + '</mark>' + safe.slice(i + needle.length)
}