/**
 * 主题色的唯一来源。
 *
 * `<meta name="theme-color">` 决定移动端 / PWA 的系统状态栏、地址栏配色。
 * 它不受 CSS 影响，只认自己的 content——所以切换暗色模式时必须手动同步，
 * 否则系统栏会一直停在浅色模式的品牌靛蓝上，和页面割裂。
 *
 * ⚠️ index.html 里的首屏预加载脚本无法 import 本模块（那时 Vite 还没接管），
 * 那边的两份字面量是刻意复制的，改这里必须同步改 index.html。
 * `npm run check-tokens` 不会校验这两处的一致性，改动时请一并核对。
 */
export const THEME_COLOR = {
  // 用深琥珀而不是 --primary：浏览器系统栏会在这块背景上画白字，
  // --primary 在浅色卡片上只有 3.48:1（正文级不合格），--primary-ink 是 6.11:1。
  light: '#8f6410',
  // 暗色下用卡片底色（= --card 暗色值），让系统栏与顶栏毛玻璃无缝衔接
  dark: '#1b1815',
}

/** 把当前主题色写进 <meta name="theme-color">，与 html.dark 保持同步 */
export function applyThemeColor(dark) {
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', dark ? THEME_COLOR.dark : THEME_COLOR.light)
}
