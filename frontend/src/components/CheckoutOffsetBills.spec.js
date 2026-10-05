import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import CheckoutOffsetBills from './CheckoutOffsetBills.vue'

describe('CheckoutOffsetBills', () => {
  it('预览里本次新开的单（bill_id 为 null）不被误标为手工单，且多行不撞 key', () => {
    const manual = { bill_id: 31, bill_no: 'ZD-31', type: 'compensation', type_label: '赔偿', period: '2026-09', amount: 200 }
    const newA = { bill_id: null, bill_no: null, new: true, type: 'compensation', type_label: '赔偿', period: '2026-09', amount: 100 }
    const newB = { bill_id: null, bill_no: null, new: true, type: 'rent', type_label: '租金', period: '2026-09', amount: 50 }
    const w = mount(CheckoutOffsetBills, { props: { offsetBills: [manual, newA, newB], manualBills: [manual] } })
    const rows = w.findAll('[data-test="offset-bills"] li')
    expect(rows).toHaveLength(3)
    expect(rows[0].classes()).toContain('manual')
    expect(rows[1].classes()).not.toContain('manual')
    expect(rows[2].classes()).not.toContain('manual')
    expect(rows[1].text()).toContain('本次新开')
  })

  it('结算完成后手工单提示改为「已从押金中扣除」，不再提示取消退租', () => {
    const manual = { bill_id: 31, bill_no: 'ZD-31', type: 'compensation', type_label: '赔偿', period: '2026-09', amount: 200 }
    const preview = mount(CheckoutOffsetBills, { props: { offsetBills: [manual], manualBills: [manual] } })
    expect(preview.find('[data-test="manual-offset-bills"]').text()).toContain('将从押金中扣除')
    expect(preview.text()).toContain('请先取消退租')
    const settled = mount(CheckoutOffsetBills, { props: { offsetBills: [manual], manualBills: [manual], settled: true } })
    expect(settled.find('[data-test="manual-offset-bills"]').text()).toContain('已从押金中扣除')
    expect(settled.text()).not.toContain('请先取消退租')
  })
})
