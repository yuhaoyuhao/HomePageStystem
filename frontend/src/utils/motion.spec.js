import { afterEach, describe, expect, it, vi } from 'vitest'
import { pinLeaving, sharedElementTransition } from './motion'

// 页面的样子：表格里一行（房号 + 两个金额），抽屉打开后才出现抽屉里的那两处
function page() {
  document.body.innerHTML = `
    <table><tr id="row">
      <td><span data-shared="code">A-106</span></td>
      <td><span data-shared="amount">¥3,450.00</span></td>
      <td><span data-shared="amount">¥0.00</span></td>
    </tr></table>
    <div id="portal"></div>`
  const openDrawer = () => {
    document.querySelector('#portal').innerHTML = '<b data-shared-target="amount">¥3,450.00</b><i data-shared-target="code">A-106</i><u data-shared-target="other">x</u>'
  }
  return { row: document.querySelector('#row'), openDrawer }
}
const named = () => [...document.querySelectorAll('[data-shared],[data-shared-target]')]
  .filter((el) => el.style.viewTransitionName)
  .map((el) => `${el.tagName.toLowerCase()}:${el.style.viewTransitionName}`)

// 假的 startViewTransition：记下拍旧画面时谁有名字，回调跑完后记下新画面里谁有名字
function fakeViewTransitions() {
  const seen = { old: null, fresh: null }
  let settle
  document.startViewTransition = vi.fn((callback) => {
    seen.old = named()
    const done = Promise.resolve().then(callback).then(() => { seen.fresh = named() })
    const finished = new Promise((resolve, reject) => { settle = { resolve, reject } })
    return { ready: done, updateCallbackDone: done, finished }
  })
  return { seen, finish: () => settle.resolve(), skip: () => settle.reject(new DOMException('skipped', 'AbortError')) }
}

afterEach(() => {
  delete document.startViewTransition
  document.documentElement.classList.remove('simple-mode')
  document.body.innerHTML = ''
})

describe('sharedElementTransition 行到抽屉', () => {
  it('浏览器不支持时直接打开抽屉，不留下任何名字', () => {
    const { row, openDrawer } = page()
    const update = vi.fn(openDrawer)
    sharedElementTransition(row, update)
    expect(update).toHaveBeenCalledTimes(1)
    expect(named()).toEqual([])
  })

  it('旧画面里名字在行上，新画面里名字在抽屉上，两边不同时持有同一个名字', async () => {
    const { row, openDrawer } = page()
    const vt = fakeViewTransitions()
    sharedElementTransition(row, openDrawer)
    // 一行里有两个金额：同一个名字只能给一个元素，否则浏览器直接放弃整个过渡
    expect(vt.seen.old).toEqual(['span:shared-code', 'span:shared-amount'])
    await vi.waitFor(() => expect(vt.seen.fresh).not.toBeNull())
    // 抽屉里没人要的名字（other）不起名
    expect(vt.seen.fresh).toEqual(['b:shared-amount', 'i:shared-code'])
    vt.finish()
    await vi.waitFor(() => expect(named()).toEqual([]))
  })

  it('过渡被跳过时抽屉照常打开，名字照常收掉，不抛未捕获的错', async () => {
    const { row, openDrawer } = page()
    const vt = fakeViewTransitions()
    const update = vi.fn(openDrawer)
    sharedElementTransition(row, update)
    await vi.waitFor(() => expect(update).toHaveBeenCalledTimes(1))
    vt.skip()
    await vi.waitFor(() => expect(named()).toEqual([]))
    expect(document.querySelector('[data-shared-target="code"]')).not.toBeNull()
  })

  it('没有来源行（手机卡片、行内按钮）或简洁模式时不做过渡', () => {
    const { row, openDrawer } = page()
    fakeViewTransitions()
    const update = vi.fn(openDrawer)
    sharedElementTransition(undefined, update)
    expect(update).toHaveBeenCalledTimes(1)
    document.documentElement.classList.add('simple-mode')
    sharedElementTransition(row, update)
    expect(update).toHaveBeenCalledTimes(2)
    expect(document.startViewTransition).not.toHaveBeenCalled()
  })
})

describe('pinLeaving 离场行钉在原位', () => {
  it('把当前的位置与宽度写成行内样式：grid 容器里绝对定位的默认位置是容器起点，不是原来那一行', () => {
    const el = document.createElement('li')
    Object.defineProperties(el, { offsetTop: { value: 58 }, offsetLeft: { value: 0 }, offsetWidth: { value: 1034 } })
    pinLeaving(el)
    expect(el.style.top).toBe('58px')
    expect(el.style.left).toBe('0px')
    expect(el.style.width).toBe('1034px')
  })
})
