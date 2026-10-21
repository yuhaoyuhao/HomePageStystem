import { describe, it, expect, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { useCountUp } from './useCountUp'

/** 把 useCountUp 挂到真实组件作用域里，watch 与卸载钩子才生效 */
const mountCountUp = (source, options) => {
  const state = {}
  mount(defineComponent({
    setup() {
      const { current, stop } = useCountUp(source, options)
      state.current = current
      state.stop = stop
      return () => h('span')
    },
  }))
  return state
}

/**
 * 显式声明系统是否要求减少动效。
 * 不依赖全局 setup.js 的 mock，也不靠 restoreAllMocks 复原——每个用例自说自话。
 */
const setMotion = (reduced) => {
  vi.spyOn(window, 'matchMedia').mockImplementation(query => ({
    matches: reduced && /prefers-reduced-motion:\s*reduce/.test(query),
    media: query, addEventListener() {}, removeEventListener() {},
  }))
}

const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms))

describe('useCountUp', () => {
  it('首次取到的值就是当前值，不做过渡', () => {
    setMotion(false)
    expect(mountCountUp(ref(42)).current.value).toBe(42)
  })

  it('无数据是 null，不是 0', () => {
    setMotion(false)
    expect(mountCountUp(ref(null)).current.value).toBeNull()
    expect(mountCountUp(ref('')).current.value).toBeNull()
    expect(mountCountUp(ref('abc')).current.value).toBeNull()
  })

  it('首次出现（无数据 → 有值）直接给终值，不从 0 滚上来', async () => {
    setMotion(false)
    const source = ref(null)
    const { current } = mountCountUp(source)
    source.value = 900
    await wait(50)
    expect(current.value).toBe(900)
  })

  it('值变化时从旧值过渡到新值', async () => {
    setMotion(false)
    const source = ref(100)
    const { current } = mountCountUp(source)
    source.value = 200
    await wait(80)
    // 还在路上：严格落在两端之间
    expect(current.value).toBeGreaterThan(100)
    expect(current.value).toBeLessThan(200)
    await wait(400)
    expect(current.value).toBe(200)
  })

  it('系统要求减少动效时直接跳到终值', async () => {
    setMotion(true)
    const source = ref(100)
    const { current } = mountCountUp(source)
    source.value = 200
    await wait(50)
    expect(current.value).toBe(200)
  })

  it('新目标到来时从当前值接着走，不跳回起点', async () => {
    setMotion(false)
    const source = ref(100)
    const { current } = mountCountUp(source)
    source.value = 200
    await wait(100)
    const midway = current.value
    source.value = 300
    await wait(30)
    expect(current.value).toBeGreaterThanOrEqual(midway)
    await wait(400)
    expect(current.value).toBe(300)
  })

  it('stop() 能中断动画', async () => {
    setMotion(false)
    const source = ref(100)
    const { current, stop } = mountCountUp(source)
    source.value = 200
    await wait(80)
    stop()
    const frozen = current.value
    await wait(200)
    expect(current.value).toBe(frozen)
  })
})
