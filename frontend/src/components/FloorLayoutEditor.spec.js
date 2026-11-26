import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nuxtUIStubs } from '../test/nuxtUIStubs'
import FloorLayoutEditor from './FloorLayoutEditor.vue'

const rooms = (n) => Array.from({ length: n }, (_, i) => ({ id: i + 1, room_no: `A${101 + i}` }))
const mountEditor = (props) => mount(FloorLayoutEditor, { props, global: { stubs: nuxtUIStubs() } })

describe('FloorLayoutEditor 平面布局编辑', () => {
  it('按房号排一圈：12 间房排成 4×4，中间 2×2 是天井，顺时针从左上角开始', async () => {
    const wrapper = mountEditor({ layout: null, rooms: rooms(12) })
    wrapper.vm.ring()
    await flushPromises()
    expect(wrapper.vm.value()).toEqual([
      [1, 2, 3, 4],
      [12, 'yard', 'yard', 5],
      [11, 'yard', 'yard', 6],
      [10, 9, 8, 7],
    ])
    expect(wrapper.vm.unplaced).toEqual([])
  })

  it('14 间房排成 5 列 × 4 行，刚好一圈', async () => {
    const wrapper = mountEditor({ layout: null, rooms: rooms(14) })
    wrapper.vm.ring()
    await flushPromises()
    const value = wrapper.vm.value()
    expect(value).toHaveLength(4)
    expect(value[0]).toHaveLength(5)
    expect(value.flat().filter((cell) => typeof cell === 'number')).toHaveLength(14)
  })

  it('用画笔点格子；一格都没摆时保存的是「没有布局」', async () => {
    const wrapper = mountEditor({ layout: null, rooms: rooms(2) })
    expect(wrapper.vm.value()).toBe(null)
    wrapper.vm.brush = 2
    await wrapper.findAll('.layout-cell')[0].trigger('click')
    expect(wrapper.vm.value()[0][0]).toBe(2)
    expect(wrapper.vm.unplaced.map((room) => room.id)).toEqual([1])
  })

  it('已有布局里找不到的房间当空地；改行列数保留已摆的格子', async () => {
    const wrapper = mountEditor({ layout: [[1, 99], ['yard', 'yard']], rooms: rooms(2) })
    expect(wrapper.vm.value()).toEqual([[1, null], ['yard', 'yard']])
    wrapper.vm.cols = 3
    await flushPromises()
    expect(wrapper.vm.value()).toEqual([[1, null, null], ['yard', 'yard', null]])
  })

  it('涂到不相连的格子等于搬家，不留下拼不成矩形的散格；同一格再点一次擦掉', async () => {
    const wrapper = mountEditor({ layout: null, rooms: rooms(2) })
    wrapper.vm.brush = 1
    const cells = () => wrapper.findAll('.layout-cell')
    await cells()[0].trigger('click')
    await cells()[1].trigger('click')
    // 相邻的两格连成矩形：一间房占两格
    expect(wrapper.vm.value()[0].slice(0, 2)).toEqual([1, 1])
    expect(wrapper.vm.dirty).toBe(true)
    // 点到隔开的格子：整间搬过去
    await cells()[3].trigger('click')
    expect(wrapper.vm.value()[0]).toEqual([null, null, null, 1])
    // 同一支画笔再点同一格：擦掉
    await cells()[3].trigger('click')
    expect(wrapper.vm.value()).toBe(null)
  })
})
