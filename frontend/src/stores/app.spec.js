import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAppStore } from './app'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.className = ''
  setActivePinia(createPinia())
})

describe('简洁首页开关', () => {
  it('打开时调到最大字号，换回时恢复原来的字号', () => {
    const app = useAppStore()
    app.set('lg')
    app.setSimpleHome(true)
    expect(app.simpleHome).toBe(true)
    expect(document.documentElement.classList.contains('simple-mode')).toBe(true)
    expect(app.font).toBe('max')
    expect(localStorage.getItem('simple-home')).toBe('true')
    app.setSimpleHome(false)
    expect(app.font).toBe('lg')
    expect(document.documentElement.classList.contains('simple-mode')).toBe(false)
    expect(localStorage.getItem('simple-home')).toBe('false')
  })

  it('在简洁首页里自己改过字号，换回时不动', () => {
    const app = useAppStore()
    app.set('sm')
    app.setSimpleHome(true)
    app.set('xl')
    app.setSimpleHome(false)
    expect(app.font).toBe('xl')
  })

  it('重复打开不覆盖记下的原字号', () => {
    const app = useAppStore()
    app.set('sm')
    app.setSimpleHome(true)
    app.setSimpleHome(true)
    app.setSimpleHome(false)
    expect(app.font).toBe('sm')
  })

  it('刷新后保持开关状态', () => {
    useAppStore().setSimpleHome(true)
    setActivePinia(createPinia())
    expect(useAppStore().simpleHome).toBe(true)
    expect(document.documentElement.classList.contains('simple-mode')).toBe(true)
  })
})
