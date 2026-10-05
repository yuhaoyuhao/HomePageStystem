import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ChargeBreakdown from './ChargeBreakdown.vue'
import { CHARGE_LABEL } from '../../utils/format'

afterEach(() => { for (const key of Object.keys(CHARGE_LABEL)) delete CHARGE_LABEL[key] })

describe('ChargeBreakdown 行项目标签', () => {
  it('优先用行项目自带的 label（电费押金行显示「电费押金」）', () => {
    const wrapper = mount(ChargeBreakdown, { props: { lines: [{ code: 'electric_deposit', label: '电费押金', amount: 300 }] } })
    expect(wrapper.text()).toContain('电费押金')
    expect(wrapper.text()).toContain('¥300.00')
  })

  it('行项目缺 label 时取 /meta/enums 下发的 charge_labels', () => {
    CHARGE_LABEL.electric_deposit = '电费押金'
    const wrapper = mount(ChargeBreakdown, { props: { lines: [{ code: 'electric_deposit', amount: 300 }] } })
    expect(wrapper.text()).toContain('电费押金')
    expect(wrapper.text()).not.toContain('electric_deposit')
  })
})
