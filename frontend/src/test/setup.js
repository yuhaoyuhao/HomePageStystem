import { vi } from 'vitest'

// 测试环境统一「减少动效」：动画是异步的，同步断言会读到中间值。
// 只有 reduced-motion 这一条查询返回 true，其余查询与 jsdom 原生行为一致（恒 false）。
// 需要验证动画本身的用例自己 spyOn 覆盖。
window.matchMedia = vi.fn(query => ({
  matches: /prefers-reduced-motion:\s*reduce/.test(query),
  media: query,
  addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {},
}))
if (!globalThis.ResizeObserver) globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
if (!globalThis.IntersectionObserver) globalThis.IntersectionObserver = class { observe() {} unobserve() {} disconnect() {} }
if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = function () {}
if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false
if (!Element.prototype.setPointerCapture) Element.prototype.setPointerCapture = function () {}
if (!Element.prototype.releasePointerCapture) Element.prototype.releasePointerCapture = function () {}
