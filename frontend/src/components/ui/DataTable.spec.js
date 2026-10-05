import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import DataTable from './DataTable.vue'

describe('DataTable 原生表尾', () => {
  it('合计与明细共用同一张表，按列键对应且随结果更新', async () => {
    const wrapper = mount(DataTable, { props: {
      columns: [{ key: 'room', label: '房间' }, { key: 'due', label: '应收', align: 'right' }],
      rows: [{ room: 'A101', due: '¥1,234.56' }],
      footerRow: { room: '合计', due: '¥1,234.56' },
    } })
    await flushPromises()
    const table = wrapper.get('table')
    expect(wrapper.findAll('table')).toHaveLength(1)
    expect(table.get('tbody').text()).toContain('A101')
    expect(table.get('tfoot').findAll('th').map(cell => cell.text())).toEqual(['合计', '¥1,234.56'])
    await wrapper.setProps({ footerRow: { room: '合计', due: '¥2,000.00' } })
    expect(table.get('tfoot').text()).toContain('¥2,000.00')
    await wrapper.setProps({ rows: [], footerRow: null })
    expect(wrapper.find('tfoot').exists()).toBe(false)
  })
})
