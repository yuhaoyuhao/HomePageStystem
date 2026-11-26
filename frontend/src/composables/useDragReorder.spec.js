import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useDragReorder } from './useDragReorder'

// jsdom 没有排版：给每一行造一个高 40、从 0 开始往下排的矩形
const listOf = (count) => {
  const rows = Array.from({ length: count }, (_, i) => ({ getBoundingClientRect: () => ({ top: i * 40, bottom: i * 40 + 40 }) }))
  return ref({ children: rows, getBoundingClientRect: () => ({ top: 0, bottom: count * 40 }), scrollTop: 0 })
}
const press = (y = 0) => ({ button: 0, pointerId: 1, clientY: y, preventDefault: vi.fn(), currentTarget: { setPointerCapture: vi.fn() } })

describe('useDragReorder 拖动排序', () => {
  it('按下拖柄、移到别的行、松手：把这一行移到落点那一行', () => {
    const onMove = vi.fn()
    const { drag, start, move, end } = useDragReorder({ listEl: listOf(5), onMove })
    const down = press(20)
    start(down, 0)
    expect(drag).toMatchObject({ from: 0, over: 0 })
    expect(down.currentTarget.setPointerCapture).toHaveBeenCalledWith(1)
    move({ pointerId: 1, clientY: 100 }) // 第三行（80–120）
    expect(drag.over).toBe(2)
    end()
    expect(onMove).toHaveBeenCalledWith(0, 2)
    expect(drag).toMatchObject({ from: -1, over: -1 })
  })

  it('原地松手、被取消、拖出最后一行以外：不移动 / 落在最后一行', () => {
    const onMove = vi.fn()
    const { drag, start, move, end, cancel } = useDragReorder({ listEl: listOf(3), onMove })
    start(press(60), 1)
    end()
    expect(onMove).not.toHaveBeenCalled()

    start(press(60), 1)
    move({ pointerId: 1, clientY: 500 })
    expect(drag.over).toBe(2)
    cancel()
    end()
    expect(onMove).not.toHaveBeenCalled()
  })

  it('第二根手指不能接管或提前结束第一根手指的拖动', () => {
    const onMove = vi.fn()
    const { drag, start, move, end, cancel } = useDragReorder({ listEl: listOf(4), onMove })
    start(press(20), 0)
    start({ ...press(60), pointerId: 2 }, 1)
    move({ pointerId: 2, clientY: 145 })
    cancel({ pointerId: 2 })
    end({ pointerId: 2 })
    expect(drag).toMatchObject({ from: 0, over: 0 })
    move({ pointerId: 1, clientY: 100 })
    end({ pointerId: 1 })
    expect(onMove).toHaveBeenCalledWith(0, 2)
  })

  it('不让拖时（有没保存的改动）：不开始、说明原因；非主键也不开始', () => {
    const onBlocked = vi.fn()
    const onMove = vi.fn()
    const { drag, start, move, end } = useDragReorder({ listEl: listOf(3), canDrag: () => false, onBlocked, onMove })
    start(press(10), 0)
    expect(onBlocked).toHaveBeenCalledTimes(1)
    move({ pointerId: 1, clientY: 100 })
    end()
    expect(drag.from).toBe(-1)
    expect(onMove).not.toHaveBeenCalled()

    const free = useDragReorder({ listEl: listOf(3), onMove })
    free.start({ ...press(10), button: 2 }, 0)
    expect(free.drag.from).toBe(-1)
  })

  it('拖到容器上下边缘附近时顺着滚动', () => {
    const list = listOf(10)
    const { start, move } = useDragReorder({ listEl: list })
    start(press(100), 2)
    move({ pointerId: 1, clientY: 390 }) // 离底边（400）不到 24
    expect(list.value.scrollTop).toBe(8)
    move({ pointerId: 1, clientY: 10 }) // 离顶边不到 24
    expect(list.value.scrollTop).toBe(0)
  })
})
