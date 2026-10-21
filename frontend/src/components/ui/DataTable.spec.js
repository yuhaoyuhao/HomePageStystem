import { describe, expect, it, vi } from 'vitest'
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
    const table = wrapper.get('.data-table-scroll table')
    expect(wrapper.findAll('.data-table-scroll table')).toHaveLength(1)
    expect(table.get('tbody').text()).toContain('A101')
    expect(table.get('tfoot').findAll('th').map(cell => cell.text())).toEqual(['合计', '¥1,234.56'])
    await wrapper.setProps({ footerRow: { room: '合计', due: '¥2,000.00' } })
    expect(table.get('tfoot').text()).toContain('¥2,000.00')
    await wrapper.setProps({ rows: [], footerRow: null })
    expect(table.find('tfoot').exists()).toBe(false)
  })
})

describe('DataTable 分组表头', () => {
  it('水电表头跨列分组，叶子列插槽、金额和行更新保持对应', async () => {
    const wrapper = mount(DataTable, {
      props: {
        columns: [
          { key: 'room', label: '房间' },
          { key: 'waterEdit', label: '人数', class: 'water-column' },
          { key: 'waterAmount', label: '水费', align: 'right', class: 'water-column' },
          { key: 'electricEdit', label: '本次读数' },
          { key: 'electricAmount', label: '电费', align: 'right' },
        ],
        columnGroups: [
          { key: 'water', label: '水费录入', columns: ['waterEdit', 'waterAmount'] },
          { key: 'electric', label: '电费录入', columns: ['electricEdit', 'electricAmount'] },
        ],
        rows: [{ room: 'A101', waterEdit: 2, waterAmount: 30, electricEdit: 120, electricAmount: 18 }],
      },
      slots: { waterAmount: '<template #default="{ row }">水费 {{ row.waterAmount }} 元</template>' },
    })
    await flushPromises()
    const table = wrapper.get('.data-table-scroll table')
    expect(table.findAll('thead th[colspan="2"]').map(cell => cell.text())).toEqual(['水费录入', '电费录入'])
    expect(table.findAll('tbody td').map(cell => cell.text())).toEqual(['A101', '2', '水费 30 元', '120', '18'])
    expect(table.findAll('tbody td.water-column')).toHaveLength(2)
    await wrapper.setProps({ rows: [{ room: 'A102', waterEdit: 3, waterAmount: 45, electricEdit: 150, electricAmount: 24 }] })
    expect(table.findAll('tbody td').map(cell => cell.text())).toEqual(['A102', '3', '水费 45 元', '150', '24'])
  })
})

describe('DataTable 整页滚动吸顶表头', () => {
  it('默认启用，带顶部摘要栏时按避让高度触发并在表格结束处退出', async () => {
    const wrapper = mount(DataTable, { props: {
      stickyOffset: 100,
      columns: [{ key: 'room', label: '房间' }], rows: [{ room: 'A101' }],
    } })
    try {
      await flushPromises()
      const table = wrapper.get('.data-table-scroll table').element
      const box = vi.spyOn(table, 'getBoundingClientRect').mockReturnValue({ top: 80, bottom: 500, width: 200 })
      vi.spyOn(table.tHead, 'getBoundingClientRect').mockReturnValue({ top: 80, height: 44 })
      window.dispatchEvent(new Event('scroll'))
      await flushPromises()
      expect(wrapper.get('.table-sticky-header').classes()).toContain('active')
      expect(wrapper.element.style.getPropertyValue('--table-sticky-offset')).toBe('100px')
      box.mockReturnValue({ top: -200, bottom: 80, width: 200 })
      window.dispatchEvent(new Event('scroll'))
      await flushPromises()
      expect(wrapper.get('.table-sticky-header').classes()).not.toContain('active')
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })

  it('显示同步列宽的装饰表头，横向滚动同步，离开表格和关闭功能后不再显示', async () => {
    const wrapper = mount(DataTable, { props: {
      stickyHeader: true,
      columns: [{ key: 'room', label: '房间' }, { key: 'due', label: '应收', align: 'right' }],
      rows: [{ room: 'A101', due: '¥1,234.56' }],
    }, attachTo: document.body })
    try {
      await flushPromises()
      const scroller = wrapper.get('.data-table-scroll')
      const table = scroller.get('table').element
      const tableBox = vi.spyOn(table, 'getBoundingClientRect').mockReturnValue({ top: -80, bottom: 320, width: 360 })
      vi.spyOn(table.tHead, 'getBoundingClientRect').mockReturnValue({ top: -80, bottom: -36, height: 44 })
      const cells = table.tHead.querySelectorAll('th')
      vi.spyOn(cells[0], 'getBoundingClientRect').mockReturnValue({ width: 200 })
      vi.spyOn(cells[1], 'getBoundingClientRect').mockReturnValue({ width: 160 })
      await wrapper.setProps({ rows: [{ room: 'A102', due: '¥2,000.00' }] })
      await flushPromises()
      const sticky = wrapper.get('.table-sticky-header')
      expect(sticky.attributes('aria-hidden')).toBe('true')
      expect(sticky.attributes('inert')).toBeDefined()
      expect(sticky.classes()).toContain('active')
      expect(sticky.findAll('th').map(cell => cell.text())).toEqual(['房间', '应收'])
      expect(sticky.findAll('col').map(column => column.element.style.width)).toEqual(['200px', '160px'])
      expect(scroller.get('tbody').text()).toContain('A102')
      expect(sticky.find('tbody').exists()).toBe(false)
      scroller.element.scrollLeft = 100
      await scroller.trigger('scroll')
      expect(wrapper.get('.table-sticky-viewport').element.scrollLeft).toBe(100)
      tableBox.mockReturnValue({ top: -400, bottom: -40, width: 360 })
      window.dispatchEvent(new Event('scroll'))
      await flushPromises()
      expect(sticky.classes()).not.toContain('active')
      await wrapper.setProps({ stickyHeader: false })
      expect(wrapper.find('.table-sticky-header').exists()).toBe(false)
    } finally {
      wrapper.unmount()
      vi.restoreAllMocks()
    }
  })
})

describe('DataTable 横向滚动边缘渐隐', () => {
  const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve))

  const mountScrollable = async (overflowing = true) => {
    const wrapper = mount(DataTable, { props: {
      columns: [{ key: 'room', label: '房间' }],
      rows: [{ room: 'A101' }],
    } })
    await flushPromises()
    const scroller = wrapper.get('.data-table-scroll')
    if (overflowing) {
      Object.defineProperty(scroller.element, 'scrollWidth', { value: 500, configurable: true })
      Object.defineProperty(scroller.element, 'clientWidth', { value: 300, configurable: true })
    }
    return { wrapper, scroller }
  }

  it('内容不溢出时两侧都不渐隐', async () => {
    const { wrapper, scroller } = await mountScrollable(false)
    scroller.element.scrollLeft = 0
    await scroller.trigger('scroll')
    await nextFrame()
    await flushPromises()
    expect(wrapper.get('.table-fade-left').attributes('style')).toContain('opacity: 0')
    expect(wrapper.get('.table-fade-right').attributes('style')).toContain('opacity: 0')
  })

  it('贴边的一侧不渐隐，另一侧渐隐；滚到头尾再换边', async () => {
    const { wrapper, scroller } = await mountScrollable()
    // 可滚动距离 200px（500 - 300）：在最左时右边还有内容，右边渐隐
    scroller.element.scrollLeft = 0
    await scroller.trigger('scroll')
    await nextFrame()
    await flushPromises()
    expect(wrapper.get('.table-fade-left').attributes('style')).toContain('opacity: 0')
    expect(wrapper.get('.table-fade-right').attributes('style')).toContain('opacity: 1')

    // 滚到最右：左边还有内容，左边渐隐
    scroller.element.scrollLeft = 200
    await scroller.trigger('scroll')
    await nextFrame()
    await flushPromises()
    expect(wrapper.get('.table-fade-left').attributes('style')).toContain('opacity: 1')
    expect(wrapper.get('.table-fade-right').attributes('style')).toContain('opacity: 0')
  })

  it('渐隐层不进无障碍树，也不拦点击', () => {
    const wrapper = mount(DataTable, { props: { columns: [{ key: 'room', label: '房间' }], rows: [] } })
    for (const side of ['left', 'right']) {
      const fade = wrapper.get(`.table-fade-${side}`)
      expect(fade.attributes('aria-hidden')).toBe('true')
    }
  })
})
